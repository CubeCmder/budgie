"""A test run must never read or write the settings of the person who runs it."""
import tempfile
from pathlib import Path
from unittest import TestCase, mock

import pytest

pytest.importorskip("PyQt5")

from budgie.gui.settings import OVERRIDE_VARIABLE, app_settings


class TestSettingsAreIsolated(TestCase):
    def test_the_settings_of_a_test_run_are_a_temporary_file(self):
        settings = app_settings()
        self.assertEqual(settings.IniFormat, settings.format())
        self.assertTrue(Path(settings.fileName()).is_relative_to(Path(tempfile.gettempdir())))

    def test_without_the_override_they_are_the_native_store(self):
        with mock.patch.dict("os.environ", clear=False) as env:
            env.pop(OVERRIDE_VARIABLE, None)
            self.assertEqual(app_settings().NativeFormat, app_settings().format())
