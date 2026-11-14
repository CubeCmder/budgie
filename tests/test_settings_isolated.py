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


class TestAScriptCannotWipeTheRealSettings(TestCase):
    """``GuiCase`` clears the settings, so it refuses to run where they are the real ones (a script outside pytest)."""

    def test_without_the_override_the_guard_stops_before_anything_is_cleared(self):
        from tests.gui.test_gui_smoke import GuiCase, require_isolated_settings
        with mock.patch.dict("os.environ", clear=False) as env:
            env.pop(OVERRIDE_VARIABLE, None)
            with self.assertRaises(RuntimeError) as caught:
                require_isolated_settings()
            self.assertIn(OVERRIDE_VARIABLE, str(caught.exception))
            with mock.patch("tests.gui.test_gui_smoke.app_settings") as settings:
                with self.assertRaises(RuntimeError):
                    GuiCase.setUpClass()
                settings.assert_not_called()                  # not even a ``clear()`` on a store

    def test_with_the_override_it_goes_on(self):
        from tests.gui.test_gui_smoke import require_isolated_settings
        require_isolated_settings()                           # the test run has it from conftest
