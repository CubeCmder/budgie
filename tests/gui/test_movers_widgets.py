"""The "Biggest movers" card, its lists and the two-part options menu."""
from datetime import date, datetime
from decimal import Decimal
from uuid import uuid4

import pytest

from budgie.analysis.entries import CategoryView, build_entries
from budgie.gui.logic.stat_changes import Tone
from budgie.ledger.records.account import AccountRecord, AccountType
from budgie.ledger.records.categories import CategoryLevel, CategoryRecord
from budgie.ledger.records.categorization import Categorization, CategorizationSource
from budgie.ledger.records.transaction import TransactionRecord
from budgie.ledger.state import LedgerState
from budgie.utils.timeutil import as_utc
from tests.gui.test_gui_smoke import HAVE_QT, GuiCase
from tests.gui.test_movers_card import AFTER, DATA, LINES, MARCH, world

pytestmark = pytest.mark.integration

if HAVE_QT:
    from PyQt5.QtWidgets import QAction, QLabel

    from budgie.gui.app import BudgieApp
    from budgie.gui.logic.movers_card import MoverRow
    from budgie.gui.logic.period_choice import Choice
    from budgie.gui.widgets.dashboard_charts import ClickableRow, ProportionBar
    from budgie.gui.widgets.mover_list import MoverList
    from budgie.gui.widgets.overview_card import CardContext, OverviewCard, choice_menu
    from budgie.gui.widgets.overview_cards import MoversCard
    from budgie.gui.widgets.tone import tone_color


def context(lines=LINES, span=MARCH, as_of=AFTER, data=DATA):
    entries, view = world(lines)
    return CardContext([e for e in entries if span is not None and span.contains(e.txn.date.date())], view, entries,
                       span, data, as_of)


def rows_of(mover_list):
    """``(name, change, detail)`` of every row of a list, in order."""
    found = []
    for row in mover_list.findChildren(ClickableRow):
        name, change, detail = row.findChildren(QLabel)
        found.append((name.toolTip(), change.text(), detail.text()))
    return found


def checked(widget):
    return sorted(a.text() for a in widget.findChildren(QAction) if a.isChecked())


def pick(card, text):
    actions = [a for a in card.findChildren(QAction) if a.text() == text]
    assert len(actions) == 1, text
    actions[0].trigger()


class TestTheCard(GuiCase):
    def setUp(self):
        super().setUp()
        self.card = MoversCard()
        self.addCleanup(self.card.deleteLater)

    def heads(self):
        return [head.text() for head in self.card._heads]

    def test_it_lists_what_grew_on_the_left_and_what_shrank_on_the_right(self):
        self.card.refresh(context())
        self.assertEqual(["SPENDING ROSE", "SPENDING FELL"], self.heads())
        self.assertEqual([("Food", "+$200", "$300 vs $100 · +200%"), ("Fun", "+$40", "$40 · new")],
                         rows_of(self.card._lists[0]))
        self.assertEqual([("Home", "-$200", "$50 vs $250 · -80%")], rows_of(self.card._lists[1]))

    def test_it_says_what_it_is_compared_with(self):
        self.card.refresh(context())
        self.assertFalse(self.card._caption.isHidden())
        self.assertEqual("Compared with February 2026", self.card._caption.text())
        self.card.refresh(context(as_of=date(2026, 3, 7)))
        self.assertEqual("Compared with the first 7 days of February 2026", self.card._caption.text())

    def test_it_counts_the_month_before_though_the_entries_of_the_card_are_the_month_alone(self):
        ctx = context()
        self.assertTrue(all(e.txn.date.month == 3 for e in ctx.entries))
        self.card.refresh(ctx)
        self.assertEqual("Food", rows_of(self.card._lists[0])[0][0])

    def test_a_list_with_no_row_says_so(self):
        self.card.refresh(context([(2, 5, "-100", LINES[0][3]), (3, 5, "-300", LINES[0][3])]))
        self.assertEqual("Nothing fell", self.card._lists[1].findChildren(QLabel)[0].text())
        self.assertEqual("Food", rows_of(self.card._lists[0])[0][0])

    def test_a_list_with_no_row_says_what_did_not_happen(self):
        self.card.refresh(context([(2, 5, "-300", LINES[0][3]), (3, 5, "-100", LINES[0][3])]))
        self.assertEqual("Nothing rose", self.card._lists[0].findChildren(QLabel)[0].text())
        self.assertEqual("Food", rows_of(self.card._lists[1])[0][0])

    def test_nothing_moved(self):
        self.card.refresh(context([(2, 5, "-100", LINES[0][3]), (3, 5, "-100", LINES[0][3])]))
        self.assertEqual("Nothing moved between the two periods.", self.card._message.text())
        self.assertFalse(self.card._message.isHidden())
        self.assertTrue(self.card._lists[0].isHidden())

    def test_the_whole_data_asks_for_a_period(self):
        from budgie.analysis.span import Span
        self.card.refresh(context(span=Span.between(*DATA)))
        self.assertIn("Pick a week, month, quarter or year", self.card._message.text())
        self.assertFalse(self.card._message.isHidden())
        self.assertTrue(self.card._caption.isHidden())
        self.assertTrue(all(w.isHidden() for w in (*self.card._heads, *self.card._lists)))

    def test_no_project_says_the_same_and_the_lists_come_back_with_data(self):
        self.card.refresh(CardContext([], None))
        self.assertFalse(self.card._message.isHidden())
        self.card.refresh(context())
        self.assertTrue(self.card._message.isHidden())
        self.assertFalse(self.card._caption.isHidden())
        self.assertFalse(self.card._lists[0].isHidden())
        self.assertFalse(self.card._lists[1].isHidden())

    def test_the_card_takes_the_width_of_the_grid(self):
        self.assertEqual(2, self.card.columns)
        self.assertIsInstance(self.card, OverviewCard)

    def test_a_click_on_a_row_asks_for_the_transactions_of_its_category(self):
        asked = []
        self.card.showCategories.connect(asked.append)
        ctx = context()
        self.card.refresh(ctx)
        food = next(e for e in ctx.undated if e.txn.amount == Decimal(-300))
        self.card._lists[0].findChildren(ClickableRow)[0].clicked.emit()
        self.assertEqual([frozenset({food.category_key})], asked)


class TestTheOptions(GuiCase):
    def setUp(self):
        super().setUp()
        self.card = MoversCard()
        self.addCleanup(self.card.deleteLater)
        self.card.refresh(context())

    def test_the_menu_has_two_groups_and_checks_one_of_each(self):
        self.assertEqual(["Expenses", "Top 5"], checked(self.card))
        pick(self.card, "Income")
        self.assertEqual(["Income", "Top 5"], checked(self.card))
        pick(self.card, "Top 3")
        self.assertEqual(["Income", "Top 3"], checked(self.card))

    def test_a_separator_stands_between_the_groups(self):
        menu = self.card.findChildren(QAction)[0].menu() or self.card.options_button().menu()
        self.assertEqual([False, False, True, False, False, False], [a.isSeparator() for a in menu.actions()])

    def test_income_shows_the_income_movers_with_their_own_headings_and_tone(self):
        pick(self.card, "Income")
        self.assertEqual(["INCOME ROSE", "INCOME FELL"], [h.text() for h in self.card._heads])
        self.assertEqual([("Pay", "+$200", "$1,200 vs $1,000 · +20%"), ("Gig", "+$100", "$100 · new")],
                         rows_of(self.card._lists[0]))
        self.assertEqual([], rows_of(self.card._lists[1]))

    def test_the_number_of_rows_follows_the_choice_and_stays_when_the_set_changes(self):
        cats = [CategoryRecord(uuid4(), name, CategoryLevel.Two, None) for name in "ABCDEFG"]
        expense = CategoryRecord(uuid4(), "Expense", CategoryLevel.One)
        cats = [CategoryRecord(c.id, c.name, CategoryLevel.Two, expense.id) for c in cats]
        account = AccountRecord(uuid4(), "Main", AccountType.CHECKING)
        txns = [TransactionRecord(uuid4(), account.id, as_utc(datetime(2026, 3, 1 + i)), Decimal(-10 * (i + 1)), "X")
                for i in range(len(cats))]
        state = (LedgerState().with_categories([expense, *cats]).with_accounts([account]).with_transactions(txns)
                 .with_categorizations({t.id: Categorization(c.id, CategorizationSource.MANUAL)
                                        for t, c in zip(txns, cats)}))
        entries = build_entries(state)
        ctx = CardContext(entries, CategoryView(state), entries, MARCH, (date(2026, 2, 1), date(2026, 3, 25)), AFTER)
        self.card.refresh(ctx)
        self.assertEqual(5, len(rows_of(self.card._lists[0])))
        pick(self.card, "Top 3")
        self.assertEqual(3, len(rows_of(self.card._lists[0])))
        self.card.refresh(ctx)
        self.assertEqual(3, len(rows_of(self.card._lists[0])))
        pick(self.card, "Top 8")
        self.assertEqual(7, len(rows_of(self.card._lists[0])))

    def test_the_bucket_stays_when_the_set_changes(self):
        pick(self.card, "Income")
        self.card.refresh(context())
        self.assertEqual("INCOME ROSE", self.card._heads[0].text())


class TestTheMenuHelper(GuiCase):
    def test_a_second_call_adds_to_the_menu_of_the_first_and_each_group_is_exclusive(self):
        from PyQt5.QtWidgets import QToolButton
        button = QToolButton()
        self.addCleanup(button.deleteLater)
        picked = []
        menu = choice_menu(button, [("a", "A"), ("b", "B")], "a", picked.append)
        again = choice_menu(button, [(1, "One"), (2, "Two")], 2, picked.append, menu=menu)
        self.assertIs(menu, again)
        self.assertIs(menu, button.menu())
        self.assertEqual(["A", "Two"], sorted(a.text() for a in menu.actions() if a.isChecked()))
        next(a for a in menu.actions() if a.text() == "B").trigger()
        self.assertEqual(["B", "Two"], sorted(a.text() for a in menu.actions() if a.isChecked()))
        self.assertEqual(["b"], picked)


class TestTheList(GuiCase):
    def test_a_row_shows_the_name_the_change_and_the_figures_in_the_color_of_its_tone(self):
        palette = BudgieApp.instance().palette
        widget = MoverList()
        self.addCleanup(widget.deleteLater)
        widget.set_rows([MoverRow("Food", 1.0, "+$200", "$300 vs $100 · +200%", frozenset({"k"}), Tone.BAD),
                         MoverRow("Home", 0.5, "-$100", "$50 vs $150 · -67%", frozenset({"j"}), Tone.GOOD)], "none")
        self.assertEqual([("Food", "+$200", "$300 vs $100 · +200%"), ("Home", "-$100", "$50 vs $150 · -67%")],
                         rows_of(widget))
        first, second = widget.findChildren(ClickableRow)
        self.assertEqual([1.0, 0.5], [bar._fraction for bar in widget.findChildren(ProportionBar)])
        self.assertIn(palette.expense, first.findChildren(QLabel)[1].styleSheet())
        self.assertIn(palette.income, second.findChildren(QLabel)[1].styleSheet())

    def test_a_click_sends_the_keys_of_the_row(self):
        widget = MoverList()
        self.addCleanup(widget.deleteLater)
        widget.set_rows([MoverRow("Food", 1.0, "+$1", "d", frozenset({"k"}), Tone.BAD)], "none")
        got = []
        widget.rowClicked.connect(got.append)
        widget.findChildren(ClickableRow)[0].clicked.emit()
        self.assertEqual([frozenset({"k"})], got)

    def test_rows_are_replaced_and_no_row_shows_the_empty_text(self):
        widget = MoverList()
        self.addCleanup(widget.deleteLater)
        widget.set_rows([MoverRow("Food", 1.0, "+$1", "d", frozenset(), Tone.BAD)], "none")
        widget.set_rows([], "Nothing rose")
        self.assertEqual([], widget.findChildren(ClickableRow))
        self.assertEqual(["Nothing rose"], [label.text() for label in widget.findChildren(QLabel)])


class TestToneColor(GuiCase):
    def test_good_is_green_bad_is_coral_a_warning_is_amber_and_no_change_is_muted(self):
        p = BudgieApp.instance().palette
        self.assertEqual((p.income, p.expense, p.amber, p.text_muted),
                         (tone_color(Tone.GOOD), tone_color(Tone.BAD), tone_color(Tone.WARN), tone_color(Tone.NEUTRAL)))


class TestOnThePage(GuiCase):
    """February: 100 in and 50 out. March: 300 in and 120 out. Nothing is filed."""

    def setUp(self):
        super().setUp()
        self.seed()
        extra = [TransactionRecord(uuid4(), self.account.id, as_utc(datetime(2026, m, 10)), Decimal(amount), "X")
                 for m, amount in ((2, "100"), (3, "300"), (2, "-50"), (3, "-120"))]
        self.projects.apply(lambda s: s.with_transactions(extra), "Add data")
        self.dash = self.page("Dashboard")
        self.card = next(c for c in self.dash._cards if isinstance(c, MoversCard))

    def test_all_the_data_asks_for_a_period(self):
        self.assertIn("Pick a week, month, quarter or year", self.card._message.text())

    def test_a_month_lists_what_moved_against_the_month_before(self):
        self.dash._panel._period._chips[Choice.MONTH].click()                         # March 2026: the latest month
        self.assertEqual("Compared with February 2026", self.card._caption.text())
        self.assertEqual([("Uncategorized", "+$70", "$120 vs $50 · +140%")], rows_of(self.card._lists[0]))
        self.assertEqual([], rows_of(self.card._lists[1]))

    def test_a_click_shows_the_transactions_of_the_category(self):
        self.dash._panel._period._chips[Choice.MONTH].click()
        shown = []
        self.card.showCategories.connect(shown.append)
        self.card._lists[0].findChildren(ClickableRow)[0].clicked.emit()
        self.assertEqual(1, len(shown))
        self.assertEqual(frozenset({"uncat"}), shown[0])
