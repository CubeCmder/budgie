"""The labels of the commands are the words the pages write today (the undo history must read the same).

Until the pages move onto the commands, every label a page writes for an edit is found here: each template (the text with
every placeholder replaced by ``{}``) of the pages must be a template of a command, and each command's must be written by
a page. A page that words an edit another way, or a command that drifts, fails this.
"""
from __future__ import annotations

import ast
from decimal import Decimal
from pathlib import Path
from unittest import TestCase

from budgie.app import commands
from budgie.gui.logic.goal_form import format_amount, unit_phrase
from budgie.ledger.records.goals import GoalUnit

GUI = Path(__file__).resolve().parents[2] / "budgie" / "gui"

#: The call that sends an edit to the project from a page, a widget or a dialog.
EDIT_CALLS = frozenset({"_edit", "_apply", "apply_or_warn"})

#: The label of every command, with its placeholders as ``{}``; written out once, here.
COMMAND_TEMPLATES = frozenset({
    "Add person {}", "Rename {} to {}", "Delete person {}",
    "Add account {}", "Edit account {}", "Assign {} to {}", "Delete account {}",
    "Add transaction {}", "Edit transaction {}", "Delete {} transaction(s)", "Categorize {} transaction(s) as {}",
    "Clear category of {} transaction(s)",
    "Add category {}", "Add subcategory {}", "Move {} to {}", "Delete {} {}",
    "Add rule {} to {}", "Remove rule {}",
    "New group {}", "New group {} with {} transaction(s)", "Edit group {}", "Delete group {}",
    "Add {} transaction(s) to {}", "Remove {} transaction(s) from {}",
    "Set a {} of {} {} on {}", "Change the {} of {} to {} {}", "Remove the {} of {} {} on {}",
    "Remove {} duplicate line(s) from {}", "Remove {} repeated line(s) from {}",
})

#: The labels of the pages that have moved onto a viewmodel: no page words them any more, the command is the only place
#: (a viewmodel runs ``commands.edit_group(...)`` and never writes a label). The list grows as pages move.
WORDED_BY_COMMANDS_ONLY = frozenset({"New group {}", "New group {} with {} transaction(s)", "Edit group {}", "Delete group {}"})


def template(node: ast.JoinedStr) -> str:
    """An f-string with each placeholder replaced by ``{}``."""
    return "".join(part.value if isinstance(part, ast.Constant) else "{}" for part in node.values)  # type: ignore[misc]


def page_templates() -> set[str]:
    """The f-string labels that the pages pass to the calls that edit the project (or assign to ``label`` first)."""
    found: set[str] = set()
    for path in GUI.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        labels = {target.id: node.value for node in ast.walk(tree) if isinstance(node, ast.Assign)
                  and isinstance(node.value, ast.JoinedStr) for target in node.targets if isinstance(target, ast.Name)}
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call):
                continue
            name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
            if name not in EDIT_CALLS:
                continue
            for arg in node.args:
                if isinstance(arg, ast.JoinedStr):
                    found.add(template(arg))
                elif isinstance(arg, ast.Name) and arg.id == "label" and "label" in labels:
                    found.add(template(labels["label"]))
    return found


class TestLabelsAreThePagesWords(TestCase):
    def test_the_detector_finds_the_labels(self):
        self.assertGreaterEqual(len(page_templates()), 25)

    def test_every_label_a_page_writes_is_the_label_of_a_command(self):
        pages = page_templates()
        # A page words the delete of a category with its noun, "Delete {noun} {name}": the same shape as the command's.
        self.assertEqual(set(), pages - COMMAND_TEMPLATES)

    def test_every_command_label_is_written_by_a_page(self):
        self.assertEqual(set(), COMMAND_TEMPLATES - WORDED_BY_COMMANDS_ONLY - page_templates())

    def test_a_label_that_moved_is_written_by_no_page(self):
        self.assertEqual(set(), WORDED_BY_COMMANDS_ONLY & page_templates())

    def test_the_money_and_unit_words_of_the_goal_labels_are_the_editors(self):
        for amount in (Decimal(500), Decimal("12.50"), Decimal("1200"), Decimal("0.05"), Decimal("1234567.89")):
            with self.subTest(amount=amount):
                self.assertEqual(format_amount(amount), commands._money(amount))
        for unit in GoalUnit:
            with self.subTest(unit=unit):
                self.assertEqual(unit_phrase(unit), commands._UNIT_PHRASE[unit])
