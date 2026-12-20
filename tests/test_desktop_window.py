"""Qt desktop window, run offscreen (PRD M3); skipped without the desktop extra."""

# pylint: disable=missing-function-docstring

import os
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
import time
import unittest
from unittest.mock import patch

from dcdocker.desktop import app, controller

try:
    from PySide6.QtWidgets import QApplication
except ImportError:  # pragma: no cover - the desktop extra is optional
    QApplication = None

# Before the QApplication exists: run headless unless a platform was chosen.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


def wait_until(condition, timeout=5):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        QApplication.processEvents()
        if condition():
            return True
        time.sleep(0.01)
    return False


@unittest.skipIf(QApplication is None, "PySide6 is not installed (desktop extra)")
class WindowTests(unittest.TestCase):
    """Form, visibility, preview, discovery and settings."""
    @classmethod
    def setUpClass(cls):
        cls.application = QApplication.instance() or app.create_application(["test"])

    def setUp(self):
        # pylint: disable-next=import-outside-toplevel
        from dcdocker.desktop.window import MainWindow
        self.directory = TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(self.directory.cleanup)
        self.settings = Path(self.directory.name) / "desktop.json"
        self.window = MainWindow(settings_path=self.settings)
        self.addCleanup(self.window.deleteLater)

    def test_application_identity_and_icon(self):
        self.assertEqual(self.application.desktopFileName(), "dcdocker")
        self.assertFalse(self.application.windowIcon().isNull())

    def test_form_round_trips_state(self):
        state = controller.FormState(build_type="kos-image", namespace="me", gdb=True,
                                     profile="15.1.0", kos_ref="v2.1", kos_ports_ref="p",
                                     gldc_ref="g", base_image="me/dc-chain:15")
        self.window.set_state(state)
        self.assertEqual(self.window.state(), state)

    def test_rows_follow_build_type(self):
        form = self.window.inputs_form
        self.window.set_state(controller.FormState(build_type="dc-chain"))
        self.assertTrue(form.isRowVisible(self.window.kos_path_row))
        self.assertFalse(form.isRowVisible(self.window.ref_rows["kos"]))
        self.window.set_state(controller.FormState(build_type="kos-image"))
        self.assertFalse(form.isRowVisible(self.window.kos_path_row))
        self.assertTrue(form.isRowVisible(self.window.base_image))

    def test_preview_shows_plan_and_saves_settings(self):
        self.window.set_state(controller.FormState(namespace="me"))
        result = self.window.preview()
        self.assertEqual(result.image, "me/dc-chain:16.2.0")
        self.assertIn("me/dc-chain:16.2.0", self.window.plan.toPlainText())
        self.assertEqual(controller.load_settings(self.settings).namespace, "me")

    def test_preview_error_is_shown_without_raising(self):
        self.window.set_state(controller.FormState(namespace=""))
        self.assertIsNone(self.window.preview())
        self.assertIn("namespace", self.window.status.text())

    def test_settings_are_loaded_on_start(self):
        # pylint: disable-next=import-outside-toplevel
        from dcdocker.desktop.window import MainWindow
        controller.save_settings(controller.FormState(namespace="saved"), self.settings)
        window = MainWindow(settings_path=self.settings)
        self.addCleanup(window.deleteLater)
        self.assertEqual(window.state().namespace, "saved")

    def test_discovery_runs_off_the_ui_thread(self):
        threads = []
        release = threading.Event()

        def discover(_state, refresh=False):  # pylint: disable=unused-argument
            threads.append(threading.current_thread())
            release.wait(2)
            return ["16.2.0", "15.1.0"]

        with patch.object(controller, "discover_profiles", side_effect=discover):
            self.window.discover_profiles()
            self.assertTrue(wait_until(lambda: threads))
            self.assertFalse(self.window.discover_profiles_button.isEnabled())
            release.set()
            self.assertTrue(wait_until(self.window.discover_profiles_button.isEnabled))
        self.assertIsNot(threads[0], threading.main_thread())
        self.assertEqual(self.window.profile.count(), 2)
        self.assertIn("Found 2 profiles", self.window.status.text())

    def test_results_are_delivered_on_the_ui_thread(self):
        delivered = []
        self.window.run_task(lambda: 42, lambda result: delivered.append(
            (result, threading.current_thread())), lambda _message: None)
        self.assertTrue(wait_until(lambda: delivered))
        self.assertEqual(delivered[0], (42, threading.main_thread()))

    def test_closing_during_discovery_drops_the_late_result(self):
        # pylint: disable-next=import-outside-toplevel
        from dcdocker.desktop.window import MainWindow
        window = MainWindow(settings_path=self.settings)
        release = threading.Event()
        finished = threading.Event()

        def slow():
            release.wait(2)
            finished.set()
            return ["late"]

        window.run_task(slow, lambda _result: self.fail("late result delivered"),
                        lambda _message: self.fail("late error delivered"))
        self.addCleanup(window.deleteLater)
        window.close()
        release.set()
        self.assertTrue(finished.wait(2))
        time.sleep(0.05)
        QApplication.processEvents()

    def test_ref_choice_puts_the_ref_in_the_field(self):
        with patch.object(controller, "discover_refs",
                          return_value=[("v2.1.0 (tag)", "v2.1.0")]):
            self.window.discover_refs("kos")
            self.assertTrue(wait_until(lambda: self.window.refs["kos"].count() == 1))
        combo = self.window.refs["kos"]
        combo.activated.emit(0)
        self.assertEqual(combo.currentText(), "v2.1.0")

    def test_discovery_error_is_shown(self):
        with patch.object(controller, "discover_refs", side_effect=RuntimeError("offline")):
            self.window.discover_refs("gldc")
            self.assertTrue(wait_until(lambda: "offline" in self.window.status.text()))
        self.assertTrue(self.window.discover_ref_buttons["gldc"].isEnabled())


if __name__ == "__main__":
    unittest.main()
