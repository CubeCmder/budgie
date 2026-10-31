"""``plural``: a count with its noun."""
from unittest import TestCase

from budgie.gui.logic.text import plural


class TestPlural(TestCase):
    def test_one_is_singular_and_the_rest_plural(self):
        self.assertEqual("1 line", plural(1, "line"))
        self.assertEqual("0 lines", plural(0, "line"))
        self.assertEqual("2 lines", plural(2, "line"))

    def test_an_irregular_plural_is_given(self):
        self.assertEqual("1 copy", plural(1, "copy", "copies"))
        self.assertEqual("3 copies", plural(3, "copy", "copies"))

    def test_the_count_can_be_written_another_way_and_the_noun_still_follows_the_number(self):
        self.assertEqual("1,204 transactions", plural(1204, "transaction", text="1,204"))
        self.assertEqual("1 of 5 transactions", plural(5, "transaction", text="1 of 5"))
        self.assertEqual("1 transaction", plural(1, "transaction"))
