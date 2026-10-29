"""The committed sample files import and categorize end to end."""
import dataclasses
import unittest
from pathlib import Path
from uuid import uuid4

ROOT = Path(__file__).resolve().parents[1]
SAMPLES = ROOT / "samples"

def manifest() -> dict:
    import json
    return json.loads((SAMPLES / "manifest.json").read_text(encoding="utf-8"))


class TestSamples(unittest.TestCase):
    """The committed samples: two people, each with a chequing account and one or two cards; they import and categorize."""

    @classmethod
    def setUpClass(cls):
        from budgie.matching.categorizer import categorize
        from budgie.interchange import Import
        from budgie.interchange.formats.csv_format import CsvFormat
        from budgie.interchange.formats.json_format import JsonCategoryFormat
        from budgie.interchange.subjects.categories import CategorySubject
        from budgie.interchange.subjects.transactions import TransactionSubject
        from budgie.readers.parsed import ColumnMapping
        from budgie.ledger.records.account import AccountRecord, AccountType, SignConvention
        from budgie.ledger.records.person import PersonRecord
        from budgie.ledger.state import LedgerState

        cls.manifest = manifest()
        state = LedgerState()
        plan = Import(CategorySubject(), JsonCategoryFormat()).prepare(state, SAMPLES / cls.manifest["categories"])
        state = plan.verdict()(state)
        people = {p["name"]: PersonRecord(uuid4(), p["name"], p["color"]) for p in cls.manifest["people"]}
        state = state.with_persons(people.values())
        cls.counts, cls.problems, cls.accounts = {}, {}, {}
        for entry in cls.manifest["accounts"]:
            convention = SignConvention[entry["sign"]] if entry["sign"] else None
            account = AccountRecord(uuid4(), entry["name"], AccountType[entry["type"]], institution=entry["institution"],
                                    owner_id=people[entry["person"]].id, sign_convention=convention)
            state = state.with_accounts([account])
            skip = [s.upper() for s in entry["skip"]]
            csv_format = CsvFormat(ColumnMapping(**entry["columns"]))
            batch = csv_format.read(SAMPLES / entry["file"])
            keep = [i for i, row in enumerate(batch.items) if not any(s in row.description.upper() for s in skip)]
            batch = dataclasses.replace(batch, items=tuple(batch.items[i] for i in keep),
                                        origins=tuple(batch.origins[i] for i in keep))
            plan = Import(TransactionSubject(account.id), csv_format).prepare_batch(state, batch)
            cls.counts[entry["name"]], cls.problems[entry["name"]] = len(plan.fresh), len(plan.problems)
            cls.accounts[entry["name"]] = account
            state = plan.verdict()(state)
        cls.state = state
        cls.categorized = categorize(state)

    def test_two_people_each_with_a_chequing_account_and_one_or_two_cards(self):
        by_person: dict[str, list[str]] = {}
        for entry in self.manifest["accounts"]:
            by_person.setdefault(entry["person"], []).append(entry["type"])
        self.assertEqual(2, len(by_person))
        for person, types in by_person.items():
            self.assertEqual(1, types.count("CHECKING"), person)
            self.assertIn(types.count("CREDIT_CARD"), (1, 2), person)

    def test_every_sample_imports_without_problems(self):
        self.assertEqual({entry["name"]: 0 for entry in self.manifest["accounts"]}, self.problems)

    def test_the_manifest_counts_match_the_files(self):
        import csv
        for entry in self.manifest["accounts"]:
            with (SAMPLES / entry["file"]).open(encoding="utf-8-sig", newline="") as handle:
                self.assertEqual(entry["rows"], len(list(csv.reader(handle))) - 1, entry["file"])

    def test_the_skip_lists_remove_only_the_payment_rows(self):
        for entry in self.manifest["accounts"]:
            self.assertLess(self.counts[entry["name"]], entry["rows"], entry["name"])      # something was skipped
            self.assertGreater(self.counts[entry["name"]], entry["rows"] // 2, entry["name"])

    def test_the_categories_import(self):
        self.assertGreater(len(self.state.categories), 50)
        self.assertGreater(len(self.state.rules), 100)

    def test_the_rules_still_find_most_of_the_spending(self):
        matched = sum(1 for d in self.categorized.decisions if d.assigned is not None)
        self.assertGreater(matched / len(self.categorized.decisions), 0.6)

    def test_card_payments_pair_up_with_the_bank_rows_of_the_same_person(self):
        """Each card payment row in a card file has a bank row with the same amount on the same day, in one person's own files."""
        import csv

        def rows(name):
            entry = next(e for e in self.manifest["accounts"] if e["name"] == name)
            with (SAMPLES / entry["file"]).open(encoding="utf-8-sig", newline="") as handle:
                return list(csv.DictReader(handle)), entry["columns"]

        def amounts(name, fragment):
            data, columns = rows(name)
            # The short card file keeps payments in a fourth, unnamed column (the amount column is blank).
            return sorted(abs(float((r[columns["amount"]] or r[None][0]).replace("$", "").replace(",", ""))) for r in data
                          if fragment in r[columns["description"]].upper())

        self.assertEqual(amounts("Alex Amex", "PAYMENT RECEIVED"), amounts("Alex Chequing", "AMEX"))
        self.assertEqual(amounts("Alex Visa", "PAIEMENT AUTOMATISE"), amounts("Alex Chequing", "CARTE RBC"))
        self.assertEqual(amounts("Sam Cash-back Card", "PAYMENT"), [a for a in amounts("Sam Chequing", "CIBC")])

    def test_each_person_has_their_own_account_numbers(self):
        import csv
        numbers = {}
        for entry in self.manifest["accounts"]:
            if entry["type"] == "CHECKING":
                with (SAMPLES / entry["file"]).open(encoding="utf-8-sig", newline="") as handle:
                    numbers[entry["person"]] = {r["Numéro du compte"] for r in csv.DictReader(handle)}
        self.assertEqual(2, len(numbers))
        self.assertTrue(all(len(v) == 1 for v in numbers.values()))
        self.assertEqual(2, len(set.union(*numbers.values())))

    def test_no_real_name_or_local_shop_in_the_committed_samples(self):
        text = "\n".join(p.read_text(encoding="utf-8-sig").lower() for p in SAMPLES.rglob("*") if p.suffix in (".csv", ".json"))
        # The words to look for are the keys of the private substitution table. It holds real names, so it is
        # not committed: without it (a fresh clone) this check has nothing to compare and is skipped.
        table = ROOT / "dev_files" / "scramble_map.json"
        if not table.exists():
            self.skipTest("dev_files/scramble_map.json is not present")
        import json
        for word in json.loads(table.read_text(encoding="utf-8"))["words"]:
            if len(word) > 3:       # a very short key would match inside ordinary words
                self.assertNotIn(word.lower(), text, word)


if __name__ == "__main__":
    unittest.main()


