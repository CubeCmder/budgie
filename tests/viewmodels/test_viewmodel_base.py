"""``ViewModel``: laziness, notification, the end of a subscription, refusals and faults."""
from __future__ import annotations

import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Optional

from budgie.app import commands
from budgie.app.workspace import ListenersFailed
from budgie.viewmodels.base import LEDGER_EVENTS, ViewModel
from budgie.viewmodels.groups import GroupsViewModel
from budgie.viewmodels.prompts import FAULT_AFTER_TEXT, FAULT_TEXT, Notice, Prompt, REFUSED_TITLE, fault_notice
from tests.viewmodels.support import COLORS, Ledger

ROOT = Path(__file__).resolve().parents[2]


@dataclass(frozen=True)
class Count:
    groups: int
    prompt: Optional[Prompt] = None


class Counting(ViewModel[Count]):
    WATCHES = LEDGER_EVENTS
    builds = 0

    def _build(self) -> Count:
        Counting.builds += 1
        state = self._workspace.state
        return Count(len(state.groups) if state is not None else 0, self._prompt)

    def add(self, name: str) -> bool:
        return self._attempt(lambda: self._workspace.run(commands.add_group(name, None)))


class TestTheSnapshot(Ledger):
    def setUp(self) -> None:
        super().setUp()
        Counting.builds = 0
        self.vm = Counting(self.workspace)

    def test_it_is_built_when_read_and_kept_until_the_next_change(self):
        self.assertEqual(0, Counting.builds)
        first = self.vm.state
        self.assertIs(first, self.vm.state)
        self.assertEqual(1, Counting.builds)

    def test_a_viewmodel_with_a_subscriber_that_does_not_read_builds_nothing(self):
        told = []
        self.vm.subscribe(lambda: told.append(1))
        self.vm.add("A")
        self.vm.add("B")
        self.assertEqual((2, 0), (len(told), Counting.builds))

    def test_it_is_told_only_of_what_it_watches(self):
        told = []
        self.vm.subscribe(lambda: told.append(1))
        self.workspace.set_autosave(False)                   # an event that is not the ledger's
        self.assertEqual([], told)
        self.vm.add("A")
        self.assertEqual(1, len(told))
        self.assertEqual(1, self.vm.state.groups)

    def test_the_workspace_is_listened_to_only_while_somebody_is_subscribed(self):
        before = len(self.workspace._listeners)
        end = self.vm.subscribe(lambda: None)
        self.assertEqual(before + 1, len(self.workspace._listeners))
        end()
        end()                                                # twice is harmless
        self.assertEqual(before, len(self.workspace._listeners))

    def test_a_viewmodel_nobody_follows_does_not_listen_at_all(self):
        before = len(self.workspace._listeners)
        GroupsViewModel(self.workspace, COLORS, lambda key: None)
        self.assertEqual(before, len(self.workspace._listeners))


class TestNobodyIsSubscribed(Ledger):
    def test_the_snapshot_is_never_of_an_older_ledger(self):
        vm = GroupsViewModel(self.workspace, COLORS, lambda key: None)
        self.assertEqual((), vm.state.groups)
        self.make_group("Condo")
        self.assertEqual(["Condo"], [group.name for group in vm.state.groups])
        self.workspace.close()
        self.assertFalse(vm.state.is_open)


class TestRefusalsAndFaults(Ledger):
    def setUp(self) -> None:
        super().setUp()
        self.vm = Counting(self.workspace)

    def test_a_refusal_becomes_a_notice_and_dismiss_takes_it_away(self):
        self.assertTrue(self.vm.add("A"))
        self.assertFalse(self.vm.add("a "))
        prompt = self.vm.state.prompt
        self.assertEqual(REFUSED_TITLE, prompt.title)
        self.assertIn("There is already a group called", prompt.text)
        self.vm.dismiss()
        self.assertIsNone(self.vm.state.prompt)

    def test_anything_else_goes_through_and_the_fault_says_nothing_changed(self):
        with self.assertRaises(ZeroDivisionError):
            self.vm._attempt(lambda: 1 / 0)
        self.assertIsNone(self.vm.state.prompt)
        self.assertEqual(FAULT_TEXT, fault_notice(ZeroDivisionError()).text)

    def test_a_fault_after_the_change_says_that_it_stands(self):
        """What breaks once the change is made reaches the view as ``ListenersFailed``, whatever it was."""
        def broken(_event: object) -> None:
            raise RuntimeError("a listener broke")

        self.addCleanup(self.workspace.subscribe(broken))
        with self.assertRaises(ListenersFailed) as caught:
            self.vm.add("A")
        self.assertEqual(1, len(self.workspace.state.groups))
        self.assertEqual(FAULT_AFTER_TEXT, fault_notice(caught.exception).text)


class TestNoQt(Ledger):
    def test_importing_every_viewmodel_module_loads_no_qt(self):
        """In a process of its own: under pytest PyQt5 may already be loaded by another test."""
        code = (
            "import pkgutil, importlib, sys, budgie.viewmodels as p\n"
            "for m in pkgutil.walk_packages(p.__path__, 'budgie.viewmodels.'): importlib.import_module(m.name)\n"
            "loaded = sorted(n for n in sys.modules if n.split('.')[0] in ('PyQt5', 'PyQt6', 'PySide2', 'PySide6'))\n"
            "assert not loaded, loaded\n"
            "assert not [n for n in sys.modules if n.startswith('budgie.gui')]\n"
        )
        done = subprocess.run([sys.executable, "-I", "-c", code], cwd=ROOT, capture_output=True, text=True,
                              env={"PYTHONPATH": str(ROOT)})
        self.assertEqual(0, done.returncode, done.stderr)
