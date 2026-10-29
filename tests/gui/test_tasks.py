"""The task manager: threads, progress, errors, cancellation, and the line the sidebar shows.

Workers run on real pool threads; the tests wait for them by running Qt's event loop until a condition holds.
"""
import os
import threading
import time
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

try:
    from PyQt5.QtCore import QObject, pyqtSignal
    from PyQt5.QtWidgets import QApplication
    HAVE_QT = True
except ImportError:   # pragma: no cover
    HAVE_QT = False

from budgie.utils.progress import Cancelled

if HAVE_QT:
    from budgie.gui.tasks import PROGRESS_INTERVAL, TaskBusy, TaskManager, TaskSpec, TaskStatus, summarize


class FakeTask:
    """Just enough of a ``Task`` for ``summarize``."""

    def __init__(self, title, fraction=None):
        self.title, self.fraction = title, fraction


@unittest.skipUnless(HAVE_QT, "PyQt5 is not installed")
class TaskCase(unittest.TestCase):
    app = None

    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.manager = TaskManager()
        self.addCleanup(self.manager.shutdown)
        self.done_values = []
        self.done_threads = []

    def wait_for(self, condition, timeout=5.0):
        end = time.monotonic() + timeout
        while not condition():
            self.app.processEvents()
            if time.monotonic() > end:
                self.fail("timed out waiting for the task")
            time.sleep(0.002)

    def spec(self, work, **kw):
        def done(value):
            self.done_values.append(value)
            self.done_threads.append(threading.current_thread())
        return TaskSpec(kw.pop("title", "Work"), work, kw.pop("on_done", done), **kw)

    def run_to_end(self, spec):
        task = self.manager.submit(spec)
        self.wait_for(lambda: not task.status.active)
        return task


class TestRunning(TaskCase):
    def test_the_work_runs_off_the_interface_thread_and_on_done_runs_on_it(self):
        threads = []

        def work(context):
            threads.append(threading.current_thread())
            return 42

        task = self.run_to_end(self.spec(work))
        self.assertEqual(TaskStatus.DONE, task.status)
        self.assertEqual([42], self.done_values)
        self.assertIsNot(threading.main_thread(), threads[0])
        self.assertIs(threading.main_thread(), self.done_threads[0])

    def test_a_task_waits_as_queued_until_a_thread_takes_it(self):
        release = threading.Event()
        manager = TaskManager(max_threads=1)
        self.addCleanup(manager.shutdown)
        first = manager.submit(TaskSpec("First", lambda c: release.wait(5), lambda r: None))
        second = manager.submit(TaskSpec("Second", lambda c: 1, lambda r: None))
        self.wait_for(lambda: first.status is TaskStatus.RUNNING)
        self.assertEqual(TaskStatus.QUEUED, second.status)
        release.set()
        self.wait_for(lambda: second.status is TaskStatus.DONE)

    def test_progress_reaches_the_task(self):
        gate = threading.Event()

        def work(context):
            context.progress(3, 10, "three of ten")
            gate.wait(5)
            return None

        task = self.manager.submit(self.spec(work))
        self.wait_for(lambda: task.done == 3)
        self.assertEqual((3, 10, "three of ten", 0.3), (task.done, task.total, task.message, task.fraction))
        gate.set()
        self.wait_for(lambda: not task.status.active)
        self.assertEqual(1.0, task.fraction)

    def test_progress_signals_are_throttled_but_the_last_one_always_arrives(self):
        seen = []

        def work(context):
            for i in range(1, 201):
                context.progress(i, 200)
            return None

        task = self.manager.submit(self.spec(work))
        task.changed.connect(lambda: seen.append(task.done))
        self.wait_for(lambda: not task.status.active)
        self.assertEqual(200, task.done)
        self.assertLess(len(seen), 200)       # 200 reports in a few ms: most were dropped
        self.assertGreater(PROGRESS_INTERVAL, 0)

    def test_the_manager_lists_active_tasks_first_then_finished_newest_first(self):
        release = threading.Event()
        self.run_to_end(self.spec(lambda c: 1, title="A"))
        self.run_to_end(self.spec(lambda c: 1, title="B"))
        c = self.manager.submit(self.spec(lambda c: release.wait(5), title="C"))
        self.assertEqual(["C", "B", "A"], [t.title for t in self.manager.tasks])
        self.assertEqual([c], self.manager.active)
        release.set()
        self.wait_for(lambda: not c.status.active)


class TestFailure(TaskCase):
    def test_an_exception_in_the_work_fails_the_task_and_keeps_the_traceback(self):
        def work(context):
            raise ValueError("bad row 7")

        task = self.run_to_end(self.spec(work))
        self.assertEqual(TaskStatus.FAILED, task.status)
        self.assertEqual("ValueError: bad row 7", task.error)
        self.assertIn("Traceback", task.details)
        self.assertEqual([], self.done_values)           # on_done is not called
        self.assertEqual(1, self.manager.unseen_failures)

    def test_an_exception_in_on_done_fails_the_task(self):
        def done(value):
            raise RuntimeError("the ledger changed")

        task = self.run_to_end(self.spec(lambda c: 1, on_done=done))
        self.assertEqual((TaskStatus.FAILED, "RuntimeError: the ledger changed"), (task.status, task.error))

    def test_a_failure_is_announced_once(self):
        finished = []
        self.manager.taskFinished.connect(finished.append)

        def done(value):
            raise RuntimeError("x")

        self.run_to_end(self.spec(lambda c: 1, on_done=done))
        self.app.processEvents()
        self.assertEqual(1, len(finished))

    def test_marking_failures_seen_clears_the_alert(self):
        self.run_to_end(self.spec(lambda c: 1 / 0))
        self.manager.mark_failures_seen()
        self.assertEqual(0, self.manager.unseen_failures)


class TestCancel(TaskCase):
    def test_cancelling_stops_the_work_at_its_next_report_and_skips_on_done(self):
        started = threading.Event()

        def work(context):
            started.set()
            while True:
                context.progress(0, 0)
                time.sleep(0.005)

        task = self.manager.submit(self.spec(work))
        started.wait(5)
        self.manager.cancel(task)
        self.wait_for(lambda: not task.status.active)
        self.assertEqual(TaskStatus.CANCELLED, task.status)
        self.assertEqual([], self.done_values)

    def test_work_that_ignores_cancellation_has_its_result_dropped(self):
        started, release = threading.Event(), threading.Event()

        def work(context):
            started.set()
            release.wait(5)
            return "late"

        task = self.manager.submit(self.spec(work))
        started.wait(5)
        self.manager.cancel(task)
        release.set()
        self.wait_for(lambda: not task.status.active)
        self.assertEqual((TaskStatus.CANCELLED, []), (task.status, self.done_values))

    def test_a_queued_task_cancelled_never_runs(self):
        release, ran = threading.Event(), []
        manager = TaskManager(max_threads=1)
        self.addCleanup(manager.shutdown)
        first = manager.submit(TaskSpec("First", lambda c: release.wait(5), lambda r: None))
        second = manager.submit(TaskSpec("Second", lambda c: ran.append(1), lambda r: None))
        self.wait_for(lambda: first.status is TaskStatus.RUNNING)
        manager.cancel(second)
        release.set()
        self.wait_for(lambda: second.status is TaskStatus.CANCELLED)
        self.assertEqual([], ran)

    def test_cancelling_a_finished_task_changes_nothing(self):
        task = self.run_to_end(self.spec(lambda c: 1))
        self.manager.cancel(task)
        self.assertEqual(TaskStatus.DONE, task.status)

    def test_a_cancelled_exception_raised_by_the_work_is_a_cancellation_not_a_failure(self):
        def work(context):
            raise Cancelled()

        task = self.run_to_end(self.spec(work))
        self.assertEqual(TaskStatus.CANCELLED, task.status)

    def test_scoped_tasks_are_cancelled_when_the_project_changes_and_others_are_not(self):
        class Projects(QObject):
            projectChanged = pyqtSignal(object)

        projects = Projects()
        manager = TaskManager(projects)
        self.addCleanup(manager.shutdown)
        started = threading.Event()

        def loop(context):
            started.set()
            while True:
                context.progress(0, 0)
                time.sleep(0.005)

        scoped = manager.submit(TaskSpec("Scoped", loop, lambda r: None))
        started.wait(5)
        unscoped_release = threading.Event()
        unscoped = manager.submit(TaskSpec("Free", lambda c: unscoped_release.wait(5), lambda r: None, scoped=False))
        projects.projectChanged.emit(None)
        self.wait_for(lambda: scoped.status is TaskStatus.CANCELLED)
        self.assertTrue(unscoped.status.active)
        unscoped_release.set()
        self.wait_for(lambda: not unscoped.status.active)


class TestExclusive(TaskCase):
    def test_a_second_task_with_the_same_key_is_refused_while_the_first_is_active(self):
        release = threading.Event()
        first = self.manager.submit(self.spec(lambda c: release.wait(5), exclusive="categorize"))
        self.assertTrue(self.manager.is_busy("categorize"))
        with self.assertRaises(TaskBusy):
            self.manager.submit(self.spec(lambda c: 1, exclusive="categorize"))
        self.manager.submit(self.spec(lambda c: 1, exclusive="other"))     # another key is fine
        release.set()
        self.wait_for(lambda: not first.status.active)
        self.assertFalse(self.manager.is_busy("categorize"))
        self.run_to_end(self.spec(lambda c: 1, exclusive="categorize"))     # free again


class TestHistory(TaskCase):
    def test_only_the_newest_finished_tasks_are_kept(self):
        manager = TaskManager(history=3)
        self.addCleanup(manager.shutdown)
        for i in range(5):
            task = manager.submit(TaskSpec(f"T{i}", lambda c: 1, lambda r: None))
            self.wait_for(lambda: not task.status.active)
        self.assertEqual(["T4", "T3", "T2"], [t.title for t in manager.tasks])

    def test_clear_finished_keeps_the_active_ones(self):
        release = threading.Event()
        self.run_to_end(self.spec(lambda c: 1))
        active = self.manager.submit(self.spec(lambda c: release.wait(5)))
        self.manager.clear_finished()
        self.assertEqual([active], self.manager.tasks)
        release.set()
        self.wait_for(lambda: not active.status.active)

    def test_the_active_count_signal(self):
        counts = []
        self.manager.activeChanged.connect(counts.append)
        self.run_to_end(self.spec(lambda c: 1))
        self.app.processEvents()
        self.assertEqual([1, 0], counts)


@unittest.skipUnless(HAVE_QT, "PyQt5 is not installed")
class TestSummary(unittest.TestCase):
    def test_lines(self):
        one = summarize([FakeTask("Categorize", 0.41)], 0, 0)
        self.assertEqual(("41%  Categorize", "1", 0.41, False), (one.text, one.short, one.fraction, one.alert))
        self.assertEqual("Import", summarize([FakeTask("Import")], 0, 0).text)          # unknown fraction: no percent
        two = summarize([FakeTask("A", 0.5), FakeTask("B")], 4, 0)
        self.assertEqual(("2 tasks running", "2", 0.5), (two.text, two.short, two.fraction))
        failed = summarize([], 3, 2)
        self.assertEqual(("2 tasks failed", "!", True), (failed.text, failed.short, failed.alert))
        self.assertEqual("1 task failed", summarize([], 1, 1).text)
        idle = summarize([], 3, 0)
        self.assertEqual(("Tasks · 3 finished", "✓", False), (idle.text, idle.short, idle.alert))
        self.assertEqual("", summarize([], 0, 0).text)

    def test_running_work_with_an_unseen_failure_keeps_the_alert(self):
        self.assertTrue(summarize([FakeTask("A")], 1, 1).alert)
