"""What the welcome window says about recent projects: ages, missing files, dropped files."""
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from unittest import TestCase

from budgie.gui.logic.recent_projects import age_text, describe_recent, line_text, project_in_drop

NOW = datetime(2026, 3, 10, 15, 0)


class TestAge(TestCase):
    def test_wording_by_distance(self):
        cases = [
            (timedelta(seconds=20), "just now"),
            (timedelta(minutes=1), "1 minute ago"),
            (timedelta(minutes=45), "45 minutes ago"),
            (timedelta(hours=1, minutes=5), "1 hour ago"),
            (timedelta(hours=5), "5 hours ago"),
            (timedelta(hours=-2), "just now"),
        ]
        for delta, text in cases:
            with self.subTest(text=text):
                self.assertEqual(text, age_text(NOW - delta, NOW))

    def test_days_count_calendar_days(self):
        self.assertEqual("yesterday", age_text(datetime(2026, 3, 9, 8, 0), datetime(2026, 3, 10, 18, 0)))
        self.assertEqual("2 days ago", age_text(datetime(2026, 3, 8, 23, 0), datetime(2026, 3, 10, 1, 0)))
        self.assertEqual("19 hours ago", age_text(datetime(2026, 3, 9, 23, 0), datetime(2026, 3, 10, 18, 0)))
        self.assertEqual("4 days ago", age_text(NOW - timedelta(days=4), NOW))

    def test_an_old_file_gets_its_date(self):
        self.assertEqual("2026-01-05", age_text(datetime(2026, 1, 5, 8, 0), NOW))
        self.assertEqual("29 days ago", age_text(NOW - timedelta(days=29), NOW))


class TestDescribe(TestCase):
    def test_a_file_has_a_name_a_folder_and_a_time_and_a_gone_file_has_no_time(self):
        with tempfile.TemporaryDirectory() as folder:
            there = Path(folder) / "Home.budgie"
            there.write_bytes(b"")
            gone = Path(folder) / "Old.budgie"
            found, missing = describe_recent([there, gone])
        self.assertEqual(("Home", folder, True), (found.name, found.folder, found.exists))
        self.assertEqual(("Old", False), (missing.name, missing.exists))
        self.assertEqual(f"File not found \u00b7 {folder}", line_text(missing, NOW))
        self.assertTrue(line_text(found, datetime.now() + timedelta(seconds=5)).startswith("Saved just now"))

    def test_the_order_is_kept(self):
        paths = [Path("b.budgie"), Path("a.budgie"), Path("c.budgie")]
        self.assertEqual(paths, [project.path for project in describe_recent(paths)])


class TestDrop(TestCase):
    def test_the_first_project_file_wins_whatever_its_case(self):
        urls = ["C:/x/notes.txt", "C:/x/A.BUDGIE", "C:/x/b.budgie"]
        self.assertEqual(Path("C:/x/A.BUDGIE"), project_in_drop(urls, ".budgie"))

    def test_nothing_to_open(self):
        self.assertIsNone(project_in_drop(["C:/x/notes.txt"], ".budgie"))
        self.assertIsNone(project_in_drop([], ".budgie"))
