"""How the pages word an entry: the category pill and the source badge."""
from unittest import TestCase

from budgie.gui.logic.presentation import pill_text, source_badge
from budgie.ledger.records.categorization import CategorizationSource
from tests.analysis.test_entries import EMPLOYMENT, EXPENSE, FOOD, GROCERIES, only_entry


class TestPresentation(TestCase):
    def test_the_pill_drops_the_type_which_the_bubble_shows(self):
        self.assertEqual(("Food › Groceries", "Food", "Expense"),
                         tuple(pill_text(only_entry(target)) for target in (GROCERIES, FOOD, EXPENSE)))
        self.assertEqual("Uncategorized", pill_text(only_entry()))

    def test_the_badge_follows_the_source(self):
        self.assertEqual(("badge-review", "REVIEW"), source_badge(only_entry()))
        for source in (CategorizationSource.MANUAL, CategorizationSource.IMPORTED):
            self.assertEqual(("badge-manual", "MANUAL"), source_badge(only_entry(GROCERIES, source)))
        self.assertEqual(("badge-auto", "AUTO"), source_badge(only_entry(EMPLOYMENT, CategorizationSource.AUTO_REGEX, 90.0)))
