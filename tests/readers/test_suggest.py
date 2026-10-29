"""Guessing the column mapping from header names."""
from unittest import TestCase

from budgie.readers.suggest import suggest_column_mapping


class TestSuggest(TestCase):
    def test_the_amex_layout(self):
        guess = suggest_column_mapping(["Date", "Date Processed", "Description", "Amount", "Merchant"])
        self.assertEqual({"date": "Date", "amount": "Amount", "description": "Description", "merchant": "Merchant"}, guess)

    def test_the_rbc_layout(self):
        headers = ["Compte", "Date de l'opération", "Description 1", "Description 2", "CAD$"]
        guess = suggest_column_mapping(headers)
        self.assertEqual({"date": "Date de l'opération", "amount": "CAD$", "description": "Description 1"}, guess)

    def test_a_more_specific_word_wins_over_a_general_one(self):
        guess = suggest_column_mapping(["Date", "Transaction Date", "Amount", "Memo"])
        self.assertEqual("Transaction Date", guess["date"])

    def test_a_column_is_suggested_for_one_field_only(self):
        guess = suggest_column_mapping(["Transaction Date", "Amount", "Description"])
        self.assertEqual(3, len(set(guess.values())))

    def test_the_bank_reference_is_found_by_whole_word(self):
        self.assertEqual("Reference", suggest_column_mapping(["Date", "Amount", "Description", "Reference"])["ext_id"])
        self.assertEqual("ID", suggest_column_mapping(["Date", "Amount", "Description", "ID"])["ext_id"])
        # "id" inside another word is not a reference column.
        self.assertNotIn("ext_id", suggest_column_mapping(["Date", "Amount", "Description", "Paid by", "Valid"]))

    def test_case_is_ignored(self):
        self.assertEqual("DATE", suggest_column_mapping(["DATE", "AMOUNT", "DESCRIPTION"])["date"])

    def test_nothing_to_suggest(self):
        self.assertEqual({}, suggest_column_mapping(["A", "B", "C"]))
        self.assertEqual({}, suggest_column_mapping([]))

    def test_the_strongest_word_wins_even_when_it_comes_later_in_the_header(self):
        guess = suggest_column_mapping(["Name", "Payee", "Amount", "Date", "Details"])
        self.assertEqual(("Payee", "Details"), (guess["merchant"], guess["description"]))

    def test_one_header_never_serves_two_fields(self):
        # "Description Name" fits both the description and the merchant words; the earlier field takes it.
        guess = suggest_column_mapping(["Date", "Amount", "Description Name"])
        self.assertEqual("Description Name", guess["description"])
        self.assertNotIn("merchant", guess)
