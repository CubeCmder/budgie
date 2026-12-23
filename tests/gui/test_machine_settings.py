"""``QtMachineSettings``: the stored keys and the defaults a person's file already has, and the manager that uses them."""
from pathlib import Path
from unittest import TestCase

import pytest

pytest.importorskip("PyQt5")

from PyQt5.QtCore import QSettings

from budgie.gui.settings import QtMachineSettings


class TestQtMachineSettings(TestCase):
    def setUp(self):
        import tempfile
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.file = str(Path(folder.name) / "s.ini")
        self.settings = QtMachineSettings(QSettings(self.file, QSettings.IniFormat))

    def test_a_first_run_has_the_old_defaults(self):
        s = self.settings
        self.assertEqual((True, True, False, ()), (s.autosave, s.reopen_last, s.remember_filter, s.recent_projects))

    def test_the_keys_are_the_ones_the_app_always_wrote(self):
        s = self.settings
        s.autosave, s.reopen_last, s.remember_filter = False, False, True
        s.recent_projects = (Path("/a/one.budgie"), Path("/b/two.budgie"))
        s.store.sync()
        raw = QSettings(self.file, QSettings.IniFormat)
        self.assertEqual(
            (False, False, True, ["/a/one.budgie", "/b/two.budgie"]),
            (raw.value("autosave", type=bool), raw.value("reopen_last", type=bool), raw.value("remember_filter", type=bool),
             raw.value("recent_projects", type=list)))

    def test_one_recent_project_reads_back_as_a_list_of_one(self):
        self.settings.recent_projects = (Path("/a/one.budgie"),)
        self.settings.store.sync()
        again = QtMachineSettings(QSettings(self.file, QSettings.IniFormat))
        self.assertEqual((Path("/a/one.budgie"),), again.recent_projects)
