"""The words of the undo history are written once, in ``budgie.app.commands``: no page passes a label.

Every label of a command is pinned, character for character, in ``tests/app/test_commands.py`` (each test applies the
command and reads the history). This file guards the other side: nothing in ``budgie/gui/`` words an edit, so the two
cannot drift apart. The money and unit words that a goal label shares with the goal editor's notes are compared too.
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

#: The calls that send an edit to the project: a second positional argument that is text would be its label.
EDIT_CALLS = frozenset({"apply", "preview", "run", "apply_or_warn", "warn_if_refused", "verdict"})


def labels_passed(source: str) -> list[str]:
    """The places where a source text gives an edit a label.

    A label is passed by a keyword argument named ``label`` (to any call), or by a second positional argument that is a
    string or an f-string to one of ``EDIT_CALLS`` (``projects.apply(change, "Add person Cy")``).

    Parameters
    ----------
    source : str
        The Python source.

    Returns
    -------
    list[str]
        One description for each place, empty when the source words no edit.
    """
    found: list[str] = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.Call):
            continue
        name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
        if any(keyword.arg == "label" for keyword in node.keywords):
            found.append(f"{name}(label=...)")
        if name in EDIT_CALLS:
            for argument in node.args[1:]:
                if isinstance(argument, ast.JoinedStr) or (isinstance(argument, ast.Constant) and isinstance(argument.value, str)):
                    found.append(f"{name}(..., text)")
    return found


class TestNoPageWordsALabel(TestCase):
    def test_the_detector_sees_every_way_to_pass_a_label(self):
        for source in ("projects.apply(change, 'Add person')", "projects.apply(change, f'Add {name}')",
                       "categorize(state, label='Auto')", "plan.verdict(verdict, f'Import {name}')",
                       "apply_or_warn(self, change, f'Delete {x}')", "x.run(change, 'Seed')"):
            with self.subTest(source=source):
                self.assertTrue(labels_passed(source))
        for source in ("projects.apply(command)", "apply_or_warn(self, lambda: commands.add_person(name, color))",
                       "QLabel('text')", "box.setText(f'Add {name}')", "x.run(change, other)", "plan.verdict(verdict)"):
            with self.subTest(source=source):
                self.assertEqual([], labels_passed(source))

    def test_no_file_of_the_interface_passes_a_label(self):
        checked = 0
        for path in GUI.rglob("*.py"):
            checked += 1
            with self.subTest(file=str(path.relative_to(GUI))):
                self.assertEqual([], labels_passed(path.read_text(encoding="utf-8")))
        self.assertGreater(checked, 50)       # the walk found the interface


class TestTheWordsOfAGoalLabel(TestCase):
    def test_the_money_and_unit_words_of_the_goal_labels_are_the_editors(self):
        for amount in (Decimal(500), Decimal("12.50"), Decimal("1200"), Decimal("0.05"), Decimal("1234567.89")):
            with self.subTest(amount=amount):
                self.assertEqual(format_amount(amount), commands._money(amount))
        for unit in GoalUnit:
            with self.subTest(unit=unit):
                self.assertEqual(unit_phrase(unit), commands._UNIT_PHRASE[unit])
