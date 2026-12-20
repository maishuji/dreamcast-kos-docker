"""Toolkit-neutral build session, notification texts and diagnostics (PRD M4)."""

# pylint: disable=missing-function-docstring,duplicate-code

import logging
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import time
import unittest
from unittest.mock import patch

from dcdocker import docker, jobs
from dcdocker.desktop import controller, session


STATE = controller.FormState(namespace="me", kos_path="/srv/kos")


def wait(update_source, timeout=5):
    deadline = time.time() + timeout
    updates = []
    while time.time() < deadline:
        update = update_source()
        updates.append(update)
        if update.finished:
            return updates
        time.sleep(0.01)
    raise AssertionError(f"build did not finish: {updates[-1]}")


class BuildSessionTests(unittest.TestCase):
    """Start, poll, cancel and history through the real job manager."""
    def setUp(self):
        self.directory = TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(self.directory.cleanup)
        self.session = session.BuildSession(jobs.JobManager(log_directory=self.directory.name))

    def run_build(self, stream):
        def build(_spec, _kos_path, *, runner, **_kwargs):
            runner(("docker", "build"), "Toolchain Docker build")

        with (patch("dcdocker.jobs.builds.build_toolchain", side_effect=build),
              patch("dcdocker.jobs.docker.execute_build_streaming", side_effect=stream)):
            self.session.start(STATE)
            self.assertTrue(self.session.active)
            updates = wait(self.session.poll)
            self.session.shutdown(5)
        return updates

    def test_poll_returns_each_line_once_and_finishes_once(self):
        def stream(_command, on_output, **_kwargs):
            for number in range(5):
                on_output(f"line {number}")

        updates = self.run_build(stream)
        lines = [line for update in updates for line in update.lines]
        self.assertEqual(lines, [f"line {number}" for number in range(5)])
        self.assertEqual(sum(update.finished for update in updates), 1)
        self.assertFalse(self.session.active)
        self.assertFalse(self.session.poll().finished)
        self.assertEqual(self.session.history()[0]["state"], "succeeded")

    def test_failed_build_carries_summary(self):
        def stream(_command, on_output, **_kwargs):
            on_output("main.c:1:1: error: boom")
            raise docker.CommandFailed("Toolchain Docker build failed (exit code 2).", 2)

        snapshot = self.run_build(stream)[-1].snapshot
        self.assertEqual(snapshot["state"], "failed")
        self.assertEqual(snapshot["summary"]["headline"], "main.c:1:1: error: boom")

    def test_cancel_stops_the_build(self):
        started = threading.Event()

        def stream(_command, on_output, cancel_event, **_kwargs):
            on_output("working")
            started.set()
            cancel_event.wait(5)
            raise docker.BuildCancelled()

        def build(_spec, _kos_path, *, runner, **_kwargs):
            runner(("docker", "build"), "Toolchain Docker build")

        with (patch("dcdocker.jobs.builds.build_toolchain", side_effect=build),
              patch("dcdocker.jobs.docker.execute_build_streaming", side_effect=stream)):
            self.session.start(STATE)
            self.assertTrue(started.wait(5))
            self.session.cancel()
            snapshot = wait(self.session.poll)[-1].snapshot
        self.assertEqual(snapshot["state"], "cancelled")

    def test_poll_without_build_returns_none(self):
        self.assertIsNone(self.session.poll())
        self.assertFalse(self.session.active)


class TextTests(unittest.TestCase):
    """Notification, failure report and duration texts."""
    FAILED = {"state": "failed", "image": "me/dc-chain:16.2.0", "exit_code": 2,
              "error": "Toolchain Docker build failed (exit code 2).",
              "log_path": "/logs/build.log",
              "summary": {"headline": "error: boom", "step": "#7 [4/6] RUN make",
                          "exit_code": 2, "excerpt": ["make: *** Error 2"], "tail": []}}

    def test_notifications(self):
        self.assertEqual(session.notification({"state": "succeeded", "image": "i"}),
                         ("Build succeeded", "i", False))
        self.assertEqual(session.notification({"state": "cancelled", "image": "i"}),
                         ("Build cancelled", "i", False))
        self.assertEqual(session.notification(self.FAILED),
                         ("Build failed", "me/dc-chain:16.2.0\nerror: boom", True))

    def test_failure_report_is_shareable(self):
        report = session.failure_report(self.FAILED)
        for expected in ("me/dc-chain:16.2.0", "Failing step: #7 [4/6] RUN make",
                         "Exit code: 2", "Error: error: boom", "make: *** Error 2",
                         "Full log: /logs/build.log"):
            self.assertIn(expected, report)

    def test_format_duration(self):
        self.assertEqual(session.format_duration(None), "")
        self.assertEqual(session.format_duration(12.4), "12 s")
        self.assertEqual(session.format_duration(185), "3 min 05 s")
        self.assertEqual(session.format_duration(3720), "1 h 02 min")


class DiagnosticsTests(unittest.TestCase):
    """Diagnostics go to a rotating file, not a terminal (PRD N3)."""
    def test_setup_logging_writes_to_the_file(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "state" / "desktop.log"
            self.assertEqual(session.setup_logging(path), path)
            try:
                logging.getLogger("dcdocker.desktop").info("hello diagnostics")
                for handler in session.LOGGER.handlers:
                    handler.flush()
                self.assertIn("hello diagnostics", path.read_text(encoding="utf-8"))
            finally:
                for handler in list(session.LOGGER.handlers):
                    session.LOGGER.removeHandler(handler)
                    handler.close()

    def test_unwritable_location_is_tolerated(self):
        with TemporaryDirectory() as directory:
            blocker = Path(directory) / "file"
            blocker.write_text("", encoding="utf-8")
            self.assertIsNone(session.setup_logging(blocker / "desktop.log"))


if __name__ == "__main__":
    unittest.main()
