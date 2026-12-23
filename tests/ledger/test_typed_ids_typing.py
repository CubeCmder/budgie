"""What mypy --strict says of the ledger's typed ids: the wrong kind of id is an error, the right one is not.

The test runs mypy on a small file whose lines marked ``# ERROR`` must be the only lines with an error. It is skipped
when mypy is not installed (run it with ``uv run --with mypy pytest tests/ledger/test_typed_ids_typing.py``). At run
time the same mistakes are refused by the kernel (``test_typed_ids.py``); this is the earlier warning, in the editor.
"""
import importlib.util
import subprocess
import sys
import tempfile
import textwrap
from pathlib import Path
from unittest import TestCase, skipIf

ROOT = Path(__file__).resolve().parents[2]

SOURCE = textwrap.dedent(
    """
    from datetime import datetime
    from decimal import Decimal
    from uuid import UUID, uuid4

    from budgie.ledger.ids import AccountId, CategoryId, Id, PersonId, TransactionId
    from budgie.ledger.records.account import AccountRecord, AccountType
    from budgie.ledger.records.categorization import Categorization
    from budgie.ledger.records.categories import CategoryRecord
    from budgie.ledger.records.groups import GroupRecord, MembershipRecord
    from budgie.ledger.records.person import PersonRecord
    from budgie.ledger.records.transaction import TransactionRecord
    from budgie.ledger.state import LedgerState

    person_id: PersonId = Id.new(PersonRecord)
    account_id: AccountId = Id.new(AccountRecord)
    txn_id: TransactionId = Id.new(TransactionRecord)
    state = LedgerState()
    now = datetime(2026, 1, 1)


    def owned_by(owner: PersonId) -> PersonId:
        return owner


    owned_by(person_id)
    owned_by(account_id)                                                              # ERROR
    plain: AccountId = uuid4()                                                        # ERROR
    same: AccountId = Id(UUID(int=1), AccountRecord)
    state.accounts[account_id]
    state.accounts[txn_id]                                                            # ERROR
    state.persons[person_id]
    state.persons.get(account_id)                                                     # ERROR
    AccountRecord(account_id, "Main", AccountType.CASH, owner_id=person_id)
    AccountRecord(account_id, "Main", AccountType.CASH, owner_id=account_id)          # ERROR
    AccountRecord(person_id, "Main", AccountType.CASH)                                # ERROR
    TransactionRecord(txn_id, account_id, now, Decimal(1), "x")
    TransactionRecord(txn_id, person_id, now, Decimal(1), "x")                        # ERROR
    category_id: CategoryId = Id.new(AccountRecord)                                   # ERROR
    state.with_categorizations({txn_id: Categorization(Id.new(CategoryRecord))})
    state.with_categorizations({account_id: Categorization(Id.new(CategoryRecord))})  # ERROR
    state.with_categorizations({txn_id: Categorization(account_id)})                  # ERROR
    MembershipRecord(Id.new(GroupRecord), txn_id)
    MembershipRecord(Id.new(GroupRecord), account_id)                                 # ERROR
    account = AccountRecord(account_id, "Main", AccountType.CASH)
    state.with_(account, Categorization(Id.new(CategoryRecord)).for_transaction(txn_id))
    state.with_(uuid4())                                                              # ERROR
    state.with_(account.id)                                                           # ERROR
    state.without(account_id, txn_id, *state.categorizations.ids_of([txn_id]))
    state.without(uuid4())                                                            # ERROR
    state.without(account)                                                            # ERROR
    state.without(Id.new(int))                                                        # ERROR
    state.edit(put=[account], delete=[account_id])
    state.edit(delete=[uuid4()])                                                      # ERROR
    state.edit(put=[account_id])                                                      # ERROR
    """
)


@skipIf(importlib.util.find_spec("mypy") is None, "mypy is not installed")
class TestMypyDistinguishesTheKindsOfLedgerIds(TestCase):
    def run_mypy(self) -> list[str]:
        with tempfile.TemporaryDirectory() as folder:
            probe = Path(folder) / "probe.py"
            probe.write_text(SOURCE, encoding="utf-8")
            done = subprocess.run(
                [sys.executable, "-m", "mypy", "--strict", "--no-incremental", "--show-error-codes", str(probe)],
                cwd=ROOT, capture_output=True, text=True, env={"MYPYPATH": str(ROOT), "PATH": "/usr/bin:/bin"},
            )
        return [line.split("probe.py:", 1)[1] for line in done.stdout.splitlines() if "probe.py:" in line]

    def test_only_the_wrong_kinds_are_errors(self):
        lines = self.run_mypy()
        errors = sorted({int(line.split(":")[0]) for line in lines if " error:" in line})
        marked = [n for n, line in enumerate(SOURCE.splitlines(), start=1) if line.rstrip().endswith("# ERROR")]
        self.assertGreaterEqual(len(marked), 10)
        self.assertEqual(errors, marked, lines)
