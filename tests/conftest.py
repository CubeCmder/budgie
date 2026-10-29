"""Keep the tests away from the user's real settings.

The app keeps its recent projects and options in Qt's settings (the registry on Windows). Some tests clear or write
them, so without this a run of the suite would wipe the recent list of whoever runs it. Here ``app_settings()`` is
pointed at a file in a folder that is deleted at the end of the run. (Qt cannot redirect the registry itself:
``QSettings.setDefaultFormat`` does not apply to ``QSettings("Budgie", "Budgie")``.)
"""
import os
import shutil
import tempfile
from pathlib import Path

_folder = tempfile.mkdtemp(prefix="budgie-test-settings-")
os.environ["BUDGIE_SETTINGS_FILE"] = str(Path(_folder) / "settings.ini")


def pytest_sessionfinish(session, exitstatus):
    """Delete the folder of the redirected settings."""
    shutil.rmtree(_folder, ignore_errors=True)
