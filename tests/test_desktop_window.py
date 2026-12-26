"""Qt desktop window, run offscreen (PRD M3); skipped without the desktop extra."""

# pylint: disable=missing-function-docstring

import os
from pathlib import Path
from tempfile import TemporaryDirectory
import sys
import threading
import time
import unittest
from unittest.mock import patch

from dcdocker import service
from dcdocker.desktop import app, controller, session

try:
    from PySide6.QtCore import QObject, Qt, QTimer
    from PySide6.QtGui import QKeySequence
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QMenu
except ImportError:  # pragma: no cover - the desktop extra is optional
    QApplication = None
    QObject = object

# Before the QApplication exists: run headless unless a platform was chosen.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
_STATE = TemporaryDirectory(prefix="dcdocker-test-state-")  # pylint: disable=consider-using-with
_STATE_PATCH = patch.dict(os.environ, {"XDG_STATE_HOME": _STATE.name})


def setUpModule():  # pylint: disable=invalid-name
    """Keep history reads and logs out of the real user state directory."""
    _STATE_PATCH.start()


def tearDownModule():  # pylint: disable=invalid-name
    _STATE_PATCH.stop()
    _STATE.cleanup()


def wait_until(condition, timeout=5):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        QApplication.processEvents()
        if condition():
            return True
        time.sleep(0.01)
    return False


@unittest.skipIf(QApplication is None, "PySide6 is not installed (desktop extra)")
class WindowTests(unittest.TestCase):  # pylint: disable=too-many-public-methods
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

    def test_runtime_check_passes_offscreen(self):
        with patch("sys.stdout") as stdout:
            self.assertEqual(app.main(["dcdocker-desktop", "--check"]), 0)
        written = "".join(call.args[0] for call in stdout.write.call_args_list)
        self.assertIn("loads", written)
        self.assertIsInstance(app.missing_platform_libraries(), list)

    def test_runtime_check_forces_offscreen(self):
        """--check ignores a user platform so it works without a display."""
        with (patch.dict("os.environ", {"QT_QPA_PLATFORM": "xcb"}),
              patch("sys.stdout")):
            self.assertEqual(app.main(["dcdocker-desktop", "--check"]), 0)
            self.assertEqual(os.environ["QT_QPA_PLATFORM"], "offscreen")

    def test_missing_platform_libraries_reports_ldd_misses(self):
        output = "\tlibxcb-cursor.so.0 => not found\n\tlibc.so.6 => /lib/libc.so.6\n"
        with patch("dcdocker.desktop.app.subprocess.run") as run:
            run.return_value.stdout = output
            self.assertEqual(app.missing_platform_libraries(), ["libxcb-cursor.so.0"])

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

        def discover(_state):
            threads.append(threading.current_thread())
            release.wait(2)
            return controller.Discovery(["16.2.0", "15.1.0"])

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
                          return_value=controller.Discovery([("v2.1.0 (tag)", "v2.1.0")])):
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

    def test_cached_fallback_is_labeled_offline(self):
        found = controller.Discovery([("20DEC26 (tag)", "20DEC26")], "Could not fetch refs.")
        with patch.object(controller, "discover_refs", return_value=found):
            self.window.discover_refs("kos")
            self.assertTrue(wait_until(lambda: self.window.refs["kos"].count() == 1))
        self.assertIn("could not be fetched", self.window.status.text())
        self.assertIn("Could not fetch refs.", self.window.status.toolTip())
        self.assertEqual(self.window.status.property("severity"), "error")


    def test_group_headings_cannot_be_selected(self):
        found = controller.Discovery([("master (original)", "master"),
                                      ("Original releases", None), ("v2.2.2 (release)", "v2.2.2"),
                                      ("Fork snapshots", None), ("25DEC26 (snapshot)", "25DEC26")])
        with patch.object(controller, "discover_refs", return_value=found):
            self.window.discover_refs("kos")
            self.assertTrue(wait_until(lambda: self.window.refs["kos"].count() == 5))
        combo = self.window.refs["kos"]
        model = combo.model()
        self.assertEqual([model.item(row).isEnabled() for row in range(5)],
                         [True, False, True, False, True])
        self.assertFalse(model.item(1).isSelectable())
        self.assertIn("Found 3 kos refs", self.window.status.text())
        combo.activated.emit(2)
        self.assertEqual(combo.currentText(), "v2.2.2")


    def test_preview_adds_the_compatibility_check_to_its_plan(self):
        self.window.set_state(controller.FormState(
            build_type=controller.FULL_IMAGE, namespace="me", kos_ref="v2.2.2",
            kos_ports_ref="25DEC26"))
        warning = {"status": "warning", "message": "needs KallistiOS v2.2.3"}
        with patch.object(controller, "check_compatibility", return_value=warning):
            self.window.preview()
            self.assertTrue(wait_until(
                lambda: "Compatibility" in self.window.plan.toPlainText()))
        self.assertIn("needs KallistiOS v2.2.3", self.window.plan.toPlainText())
        self.assertIn("Warning: needs KallistiOS v2.2.3", self.window.status.text())

    def test_a_late_check_never_lands_on_a_newer_plan(self):
        self.window.set_state(controller.FormState(build_type=controller.FULL_IMAGE,
                                                   namespace="me"))
        release = threading.Event()

        def slow(_state):
            release.wait(2)
            return {"status": "ok", "message": "first check"}

        with patch.object(controller, "check_compatibility", side_effect=slow):
            self.window.preview()
            self.window.plan.setPlainText("a newer plan")
            release.set()
            time.sleep(0.2)
            QApplication.processEvents()
        self.assertEqual(self.window.plan.toPlainText(), "a newer plan")

    def test_a_failed_check_says_so_in_the_plan(self):
        self.window.set_state(controller.FormState(build_type=controller.FULL_IMAGE,
                                                   namespace="me"))
        with patch.object(controller, "check_compatibility",
                          side_effect=service.ServiceInputError("bad input")):
            self.window.preview()
            self.assertTrue(wait_until(
                lambda: "Compatibility" in self.window.plan.toPlainText()))
        self.assertIn("Could not check KOS / kos-ports compatibility: bad input",
                      self.window.plan.toPlainText())

    def test_toolchain_previews_make_no_check(self):
        with patch.object(controller, "check_compatibility") as check:
            self.window.preview()
            time.sleep(0.1)
            QApplication.processEvents()
        check.assert_not_called()
        self.assertNotIn("Compatibility", self.window.plan.toPlainText())


class FakeSession:  # pylint: disable=too-many-instance-attributes
    """Scripted stand-in for session.BuildSession."""

    def __init__(self, updates=(), history=()):
        self.updates = list(updates)
        self.records = list(history)
        self.active = False
        self.started = []
        self.cancelled = False
        self.shutdown_calls = 0
        self.shutdown_result = True

    def start(self, state):
        self.started.append(state)
        self.active = True
        return {"job_id": "job", "image": "me/dc-chain:16.2.0"}

    def poll(self):
        if not self.updates:
            return session.Update({"state": "running"}, [], 0, False)
        update = self.updates.pop(0)
        if update.finished:
            self.active = False
        return update

    def cancel(self):
        self.cancelled = True

    def history(self, limit=50):  # pylint: disable=unused-argument
        return self.records

    def shutdown(self, timeout=15):  # pylint: disable=unused-argument
        self.shutdown_calls += 1
        self.active = False
        return self.shutdown_result


FAILED = {"state": "failed", "image": "me/dc-chain:16.2.0", "exit_code": 2,
          "error": "Toolchain Docker build failed (exit code 2).",
          "log_path": "/logs/build.log", "log_error": None,
          "summary": {"headline": "main.c:1:1: error: boom", "step": "#7 [4/6] RUN make",
                      "exit_code": 2, "excerpt": ["main.c:1:1: error: boom"], "tail": []}}


@unittest.skipIf(QApplication is None, "PySide6 is not installed (desktop extra)")
class BuildWindowTests(unittest.TestCase):  # pylint: disable=too-many-public-methods
    """Builds, failures, notifications, history and closing (PRD M4)."""
    @classmethod
    def setUpClass(cls):
        cls.application = QApplication.instance() or app.create_application(["test"])

    def make_window(self, fake):
        # pylint: disable-next=import-outside-toplevel
        from dcdocker.desktop.window import MainWindow
        directory = TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(directory.cleanup)
        window = MainWindow(settings_path=Path(directory.name) / "desktop.json",
                            build_session=fake)
        window.notifications = []
        window.notifier = lambda *args: window.notifications.append(args)
        window.set_state(controller.FormState(namespace="me"))
        self.addCleanup(window.deleteLater)
        return window

    def test_build_streams_output_and_reports_failure(self):
        fake = FakeSession(updates=[
            session.Update({"state": "running"}, ["step 1", "step 2"], 0, False),
            session.Update(FAILED, ["main.c:1:1: error: boom"], 3, True),
        ])
        window = self.make_window(fake)
        window.start_build()
        self.assertFalse(window.build_button.isEnabled())
        self.assertFalse(window.cancel_button.isHidden())
        self.assertIn("building", window.windowTitle())
        window.poll_build()
        window.poll_build()
        text = window.build_panel.log.toPlainText()
        self.assertIn("step 1\nstep 2", text)
        self.assertIn("3 lines skipped", text)
        self.assertTrue(window.build_button.isEnabled())
        self.assertTrue(window.cancel_button.isHidden())
        self.assertFalse(window.build_panel.failure.isHidden())
        self.assertIn("error: boom", window.build_panel.failure.headline.text())
        self.assertIn("Exit code: 2", window.build_panel.failure.details.text())
        self.assertFalse(window.poll_timer.isActive())

    def test_inactive_window_is_notified(self):
        fake = FakeSession(updates=[session.Update(FAILED, [], 0, True)])
        window = self.make_window(fake)
        window.start_build()
        with patch.object(window, "isActiveWindow", return_value=False):
            window.poll_build()
        self.assertEqual(window.notifications,
                         [("Build failed", "me/dc-chain:16.2.0\nmain.c:1:1: error: boom", True)])

    def test_active_window_is_not_notified(self):
        done = {"state": "succeeded", "image": "me/dc-chain:16.2.0"}
        fake = FakeSession(updates=[session.Update(done, [], 0, True)])
        window = self.make_window(fake)
        window.start_build()
        with patch.object(window, "isActiveWindow", return_value=True):
            window.poll_build()
        self.assertEqual(window.notifications, [])
        self.assertIn("Build succeeded", window.status.text())

    def test_invalid_form_does_not_start(self):
        fake = FakeSession()
        window = self.make_window(fake)
        window.set_state(controller.FormState(namespace=""))
        error = service.ServiceInputError("namespace is required")
        with patch.object(fake, "start", side_effect=error):
            self.assertIsNone(window.start_build())
        self.assertIn("namespace", window.status.text())
        self.assertTrue(window.build_button.isEnabled())

    def kos_image_window(self, result):
        fake = FakeSession()
        window = self.make_window(fake)
        window.set_state(controller.FormState(build_type=controller.FULL_IMAGE, namespace="me",
                                              kos_ref="v2.2.1", kos_ports_ref="25DEC26"))
        window.asked = []
        patcher = patch.object(controller, "check_compatibility", return_value=result)
        patcher.start()
        self.addCleanup(patcher.stop)
        return fake, window

    def test_incompatible_refs_ask_before_building_and_can_be_refused(self):
        fake, window = self.kos_image_window({"status": "warning", "message": "needs v2.2.3"})
        window.confirm_incompatible = lambda message: window.asked.append(message) or False
        self.assertIsNone(window.start_build())
        self.assertIn("Checking KOS / kos-ports compatibility", window.status.text())
        self.assertIsNone(window.start_build())  # A second click waits for the check.
        self.assertTrue(wait_until(lambda: window.asked))
        self.assertEqual(window.asked, ["needs v2.2.3"])
        self.assertEqual(fake.started, [])
        self.assertIn("Build not started. needs v2.2.3", window.status.text())
        self.assertTrue(window.build_button.isEnabled())
        self.assertTrue(window.build_action.isEnabled())

    def test_incompatible_refs_can_be_built_anyway(self):
        fake, window = self.kos_image_window({"status": "warning", "message": "needs v2.2.3"})
        window.confirm_incompatible = lambda message: True
        window.start_build()
        self.assertTrue(wait_until(lambda: fake.started))
        self.assertIn("Warning: needs v2.2.3", window.status.text())
        self.assertFalse(window.build_button.isEnabled())

    def test_quitting_while_the_dialog_is_open_starts_no_build(self):
        fake, window = self.kos_image_window({"status": "warning", "message": "needs v2.2.3"})
        window.show()

        def quit_then_try_to_accept():
            box = window._confirm_box  # pylint: disable=protected-access
            window.request_quit(confirm=False)  # As on SIGTERM.
            self.assertFalse(box.isVisible())

        QTimer.singleShot(100, quit_then_try_to_accept)
        window.start_build()
        self.assertTrue(wait_until(lambda: window._closed))  # pylint: disable=protected-access
        wait_until(lambda: False, timeout=0.3)
        self.assertEqual(fake.started, [])
        self.assertFalse(window.poll_timer.isActive())

    def test_compatible_or_unchecked_refs_build_without_asking(self):
        for result in ({"status": "ok", "message": "fine"},
                       {"status": "unknown", "message": "could not check"}):
            with self.subTest(status=result["status"]):
                fake, window = self.kos_image_window(result)
                window.confirm_incompatible = lambda message: self.fail("asked")
                window.start_build()
                self.assertTrue(wait_until(lambda fake=fake: fake.started))

    def test_a_failed_check_still_builds(self):
        fake, window = self.kos_image_window(None)
        with patch.object(controller, "check_compatibility",
                          side_effect=service.ServiceInputError("offline")):
            window.start_build()
            self.assertTrue(wait_until(lambda: fake.started))

    def test_invalid_kos_image_input_is_reported_before_any_check(self):
        fake, window = self.kos_image_window({"status": "ok", "message": "fine"})
        window.namespace.setText("")
        with patch.object(controller, "check_compatibility") as check:
            self.assertIsNone(window.start_build())
        check.assert_not_called()
        self.assertEqual(fake.started, [])
        self.assertTrue(window.build_button.isEnabled())

    def test_cancel_button_cancels(self):
        fake = FakeSession()
        window = self.make_window(fake)
        window.start_build()
        window.cancel_button.click()
        self.assertTrue(fake.cancelled)
        self.assertFalse(window.cancel_button.isEnabled())

    def test_copy_error_puts_a_report_on_the_clipboard(self):
        window = self.make_window(FakeSession())
        window.build_panel.failure.show_failure(FAILED)
        window.build_panel.failure.copy_button.click()
        clipboard = QApplication.clipboard().text()
        self.assertIn("Failing step: #7 [4/6] RUN make", clipboard)
        self.assertIn("Full log: /logs/build.log", clipboard)

    def test_history_is_shown(self):
        records = [{"finished_at": 1766200000, "build_type": "dc-chain", "image": "me/x:1",
                    "state": "failed", "duration": 185, "headline": "boom",
                    "log_path": "/logs/a.log"}]
        window = self.make_window(FakeSession(history=records))
        self.assertEqual(window.history.rowCount(), 1)
        self.assertEqual(window.history.item(0, 3).text(), "Failed")
        self.assertEqual(window.history.item(0, 4).text(), "3 min 05 s")

    def test_odd_history_values_never_stop_the_app(self):
        records = [
            {"state": "failed", "duration": "12", "headline": 5},
            {"state": ["x"], "duration": float("nan"), "finished_at": 1e20},
            {"finished_at": float("nan"), "log_path": 3, "image": None, "build_type": {}},
            "not a record",
            {"state": "succeeded", "duration": True, "finished_at": -5},
        ]
        window = self.make_window(FakeSession(history=records))
        self.assertEqual(window.history.rowCount(), 4)
        self.assertEqual(window.history.item(0, 3).text(), "Failed")
        self.assertEqual(window.history.item(0, 4).text(), "")
        odd = records + [{"build_type": ["x"], "inputs": [1], "image": {}, "exit_code": "1",
                          "job_id": {"a": 1}, "started_at": "x", "log_path": "a\0b"}]
        window.history_panel.set_records(odd)
        details = window.history_panel.details
        for row in range(window.history.rowCount()):
            details.show_record(window.history.record(row))  # Raises on a bad value.
            window.history_panel.menu_for(row).deleteLater()
            details.use_settings()
            details.copy_image_tag()
            details.copy_error()
            self.assertFalse(details.use_button.isEnabled())

    def test_signal_during_confirm_dialog_closes_it(self):
        window = self.make_window(FakeSession())
        window.start_build()
        box = unittest.mock.Mock()
        window._confirm_box = box  # pylint: disable=protected-access
        window.request_quit(confirm=False)
        box.reject.assert_called_once()

    def test_no_notification_while_quitting(self):
        done = {"state": "cancelled", "image": "me/dc-chain:16.2.0"}
        fake = FakeSession(updates=[session.Update(done, [], 0, True)])
        window = self.make_window(fake)
        window.start_build()
        window._shutting_down = True  # pylint: disable=protected-access
        with patch.object(window, "isActiveWindow", return_value=False):
            window.poll_build()
        self.assertEqual(window.notifications, [])

    def test_exception_hook_shows_one_dialog_at_a_time(self):
        window = self.make_window(FakeSession())
        shown = []
        previous = sys.excepthook
        self.addCleanup(setattr, sys, "excepthook", previous)
        hook = app.install_exception_hook(window)

        def exec_dialog(_box):
            shown.append(True)
            hook(RuntimeError, RuntimeError("again"), None)

        with patch("PySide6.QtWidgets.QMessageBox.exec", exec_dialog):
            hook(RuntimeError, RuntimeError("first"), None)
            hook(RuntimeError, RuntimeError("later"), None)
        self.assertEqual(len(shown), 2)

    def test_close_while_building_can_be_declined(self):
        fake = FakeSession()
        window = self.make_window(fake)
        window.show()
        window.start_build()
        with patch.object(window, "confirm_quit", return_value=False):
            window.close()
        self.assertTrue(window.isVisible())
        self.assertEqual(fake.shutdown_calls, 0)
        window.hide()

    def test_close_while_building_cancels_then_quits(self):
        fake = FakeSession()
        window = self.make_window(fake)
        window.show()
        window.start_build()
        with patch.object(window, "confirm_quit", return_value=True):
            window.close()
        self.assertTrue(wait_until(lambda: not window.isVisible()))
        self.assertEqual(fake.shutdown_calls, 1)

    def test_signal_quit_skips_the_dialog(self):
        fake = FakeSession()
        window = self.make_window(fake)
        window.show()
        window.start_build()
        with patch.object(window, "confirm_quit") as confirm:
            window.request_quit(confirm=False)
            self.assertFalse(window.menuBar().isEnabled())  # No F5 while stopping.
            self.assertTrue(wait_until(lambda: not window.isVisible()))
        confirm.assert_not_called()
        self.assertEqual(fake.shutdown_calls, 1)

    def test_shutdown_timeout_warns(self):
        fake = FakeSession()
        fake.shutdown_result = False
        window = self.make_window(fake)
        window.show()
        window.start_build()
        with patch("dcdocker.desktop.window.QMessageBox.warning") as warning:
            window.request_quit(confirm=False)
            self.assertTrue(wait_until(lambda: not window.isVisible()))
        warning.assert_called_once()


def write_log(directory, footer=True):
    path = Path(directory) / "build.log"
    lines = ["# image: me/dc-kos-image:1", "# input namespace: me", "# input gdb: True",
             "# input kos_ref: 25DEC26", "# input kos_ports_ref: 25DEC26",
             "# input gldc_ref: release/25DEC26", "# input base_image: None", "",
             *(f"output {number}" for number in range(3000))]
    if footer:
        lines += ["", "# result: failed", "# exit code: 1", "# failing step: #18 [12/23] RUN ports",
                  "# headline: ValueError: needs KOS v2.2.3", "# excerpt 01: #18 0.4 Traceback",
                  "# excerpt 02: #18 0.4 ValueError: needs KOS v2.2.3"]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return str(path)


@unittest.skipIf(QApplication is None, "PySide6 is not installed (desktop extra)")
class HistoryWindowTests(unittest.TestCase):  # pylint: disable=too-many-public-methods
    """History details, actions and Use these settings (PRD F11)."""
    @classmethod
    def setUpClass(cls):
        cls.application = QApplication.instance() or app.create_application(["test"])

    def setUp(self):
        directory = TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(directory.cleanup)
        self.directory = directory.name
        opener = patch("dcdocker.desktop.panels.open_path")
        self.opened = opener.start()
        self.addCleanup(opener.stop)

    def make_window(self, records):
        # pylint: disable-next=import-outside-toplevel
        from dcdocker.desktop.window import MainWindow
        window = MainWindow(settings_path=Path(self.directory) / "desktop.json",
                            build_session=FakeSession(history=records))
        window.set_state(controller.FormState(namespace="me", kos_path="/keep"))
        self.addCleanup(window.deleteLater)
        return window

    def failed_record(self, footer=True):
        return {"job_id": "a", "build_type": "kos-image", "image": "me/dc-kos-image:1",
                "state": "failed", "exit_code": 1, "duration": 88.3,
                "started_at": 1798281197, "finished_at": 1798281285,
                "headline": "short headline", "log_path": write_log(self.directory, footer)}

    def test_double_click_shows_details_instead_of_opening_the_log(self):
        window = self.make_window([self.failed_record()])
        details = window.history_panel.details
        self.assertTrue(details.placeholder.isVisibleTo(window.history_panel))
        window.history.cellDoubleClicked.emit(0, 1)
        self.assertEqual(details.record["job_id"], "a")
        self.opened.assert_not_called()
        self.assertEqual(details.title.text(), "me/dc-kos-image:1")
        self.assertIn("Exit code: 1", details.facts.text())
        self.assertIn("KOS ref: 25DEC26", details.settings.text())
        self.assertIn("GDB: yes", details.settings.text())
        self.assertNotIn("Base image", details.settings.text())
        self.assertTrue(details.excerpt.isVisibleTo(details))
        self.assertIn("needs KOS v2.2.3", details.excerpt.toPlainText())
        self.assertEqual(details.result.property("severity"), "error")

    def test_selecting_a_row_shows_it_and_a_refresh_keeps_it(self):
        records = [self.failed_record(),
                   {"job_id": "b", "build_type": "dc-chain", "image": "me/dc-chain:1",
                    "state": "succeeded", "log_path": None}]
        window = self.make_window(records)
        details = window.history_panel.details
        window.history.selectRow(1)
        self.assertEqual(details.record["job_id"], "b")
        self.assertIn("No log was written", details.facts.text())
        self.assertFalse(details.copy_error_button.isVisibleTo(details))
        self.assertFalse(details.log_button.isEnabled())
        self.assertIn("were not saved", details.settings.text())
        self.assertFalse(details.use_button.isEnabled())
        window.history_panel.set_records([dict(record) for record in reversed(records)])
        self.assertEqual(window.history.current_record()["job_id"], "b")
        self.assertEqual(window.history.currentRow(), 0)
        window.history_panel.set_records(records[:1])
        self.assertIsNone(details.record)

    def test_a_refresh_keeps_a_selected_record_without_a_job_id(self):
        record = {"build_type": "dc-chain", "image": "me/old:1", "state": "succeeded",
                  "finished_at": 1798281285}
        window = self.make_window([record])
        window.history.selectRow(0)
        window.history_panel.set_records([{"job_id": "new", "image": "me/new:1"},
                                          dict(record)])
        self.assertEqual(window.history.current_record()["image"], "me/old:1")
        self.assertEqual(window.history_panel.details.record["image"], "me/old:1")

    def test_history_text_is_never_rendered_as_html(self):
        window = self.make_window([{"image": "<b>x</b>", "state": "succeeded"}])
        window.history.selectRow(0)
        details = window.history_panel.details
        for label in (details.title, details.result, details.facts, details.settings):
            self.assertEqual(label.textFormat(), Qt.TextFormat.PlainText)

    def test_use_these_settings_reports_what_the_form_cannot_repeat(self):
        record = dict(self.failed_record(), inputs={"namespace": "me", "kos_ref": "master",
                                                    "image_tag": "custom"})
        window = self.make_window([record])
        window.history.selectRow(0)
        window.history_panel.details.use_button.click()
        self.assertIn("not repeated: image_tag=custom", window.status.text())

    def test_activating_the_shown_row_keeps_the_open_log(self):
        window = self.make_window([self.failed_record()])
        window.history.selectRow(0)
        details = window.history_panel.details
        details.log_button.click()
        window.history.cellDoubleClicked.emit(0, 2)
        self.assertFalse(details.log.isHidden())
        self.assertEqual(window.history_panel.menu_for(0).actions()[1].text(), "Hide log")
        window.history.selectRow(0)
        self.assertFalse(details.log.isHidden())

    def test_tab_moves_from_the_table_to_the_buttons(self):
        records = [self.failed_record(), dict(self.failed_record(), job_id="b")]
        window = self.make_window(records)
        window.show()
        window.tabs.setCurrentWidget(window.history_panel)
        window.activateWindow()
        QTest.qWaitForWindowActive(window)
        window.history.selectRow(0)
        window.history.setFocus()
        details = window.history_panel.details
        QTest.keyClick(window.history, Qt.Key.Key_Tab)
        self.assertIs(QApplication.focusWidget(), details.excerpt)
        QTest.keyClick(details.excerpt, Qt.Key.Key_Tab)
        self.assertIs(QApplication.focusWidget(), details.use_button)
        self.assertEqual(window.history.current_record()["job_id"], "a")
        window.hide()

    def test_a_long_image_name_does_not_widen_the_window(self):
        window = self.make_window([dict(self.failed_record(), image="me/" + "x" * 300)])
        before = window.minimumSizeHint().width()
        window.history.selectRow(0)
        self.assertLessEqual(window.minimumSizeHint().width(), before + 10)
        self.assertEqual(window.history_panel.details.title.toolTip(), "me/" + "x" * 300)

    def test_an_empty_history_shows_one_hint(self):
        window = self.make_window([])
        self.assertEqual(window.history_panel.details.placeholder.text(), "")
        window.history_panel.set_records([self.failed_record()])
        self.assertIn("Select a build", window.history_panel.details.placeholder.text())

    def test_copy_actions_report_in_the_status_bar(self):
        window = self.make_window([self.failed_record()])
        window.history.selectRow(0)
        window.history_panel.details.copy_tag_button.click()
        self.assertEqual(window.status.text(), "Copied me/dc-kos-image:1 to the clipboard.")
        window.history_panel.details.copy_error_button.click()
        self.assertIn("error report", window.status.text())

    def test_right_click_opens_the_menu_of_the_row_under_the_pointer(self):
        window = self.make_window([self.failed_record(), dict(self.failed_record(), job_id="b")])
        window.show()
        window.tabs.setCurrentWidget(window.history_panel)
        shown = []

        class Menu(QMenu):  # pylint: disable=too-few-public-methods
            """A menu that records its actions instead of opening."""

            def exec(self, *_args):  # pylint: disable=arguments-differ
                shown.append([action.text() for action in self.actions()])

        with patch("dcdocker.desktop.panels.QMenu", Menu):
            point = window.history.visualRect(window.history.model().index(1, 0)).center()
            window.history.customContextMenuRequested.emit(point)
            window.history.customContextMenuRequested.emit(
                window.history.viewport().rect().bottomLeft())
        self.assertEqual(len(shown), 1)
        self.assertEqual(window.history.current_record()["job_id"], "b")
        window.hide()

    def test_the_split_is_remembered(self):
        window = self.make_window([])
        window.history_panel.setSizes([120, 480])
        self.assertTrue(window.save_settings())
        loaded = controller.load_preferences(Path(self.directory) / "desktop.json")
        self.assertEqual(len(loaded.history_splitter), 2)

    def test_a_refresh_then_enter_keeps_the_open_log(self):
        record = self.failed_record()
        window = self.make_window([record])
        window.history.selectRow(0)
        details = window.history_panel.details
        details.log_button.click()
        window.history_panel.set_records([dict(record)])
        self.assertIsNot(details.record, record)
        QTest.keyClick(window.history, Qt.Key.Key_Return)
        self.assertFalse(details.log.isHidden())

    def test_use_these_settings_reads_older_records_from_the_log(self):
        record = self.failed_record()
        self.assertNotIn("inputs", record)
        window = self.make_window([record])
        window.history.selectRow(0)
        window.history_panel.details.use_button.click()
        state = window.state()
        self.assertEqual((state.build_type, state.kos_ports_ref, state.gdb),
                         ("kos-image", "25DEC26", True))

    def test_enter_and_ctrl_c_on_the_table(self):
        window = self.make_window([self.failed_record()])
        QApplication.clipboard().setText("before")
        window.history.setCurrentCell(0, 0)
        QTest.keyClick(window.history, Qt.Key.Key_Return)
        self.assertEqual(window.history_panel.details.record["job_id"], "a")
        QTest.keySequence(window.history, QKeySequence.StandardKey.Copy)
        self.assertEqual(QApplication.clipboard().text(), "me/dc-kos-image:1")

    def test_use_these_settings_fills_the_form(self):
        window = self.make_window([self.failed_record()])
        window.history.selectRow(0)
        window.history_panel.details.use_button.click()
        state = window.state()
        self.assertEqual((state.build_type, state.kos_ref, state.gldc_ref, state.gdb,
                          state.kos_path), ("kos-image", "25DEC26", "release/25DEC26", True,
                                            "/keep"))
        self.assertIn("Loaded the settings of me/dc-kos-image:1", window.status.text())

    def test_log_and_copy_actions(self):
        window = self.make_window([self.failed_record()])
        window.history.selectRow(0)
        details = window.history_panel.details
        details.log_button.click()
        self.assertTrue(details.log.isVisibleTo(details))
        text = details.log.toPlainText()
        self.assertTrue(text.startswith("… earlier lines are left out"))
        self.assertIn("# excerpt 02:", text)
        self.assertEqual(details.log_button.text(), "Hide log")
        details.log_button.click()
        self.assertFalse(details.log.isVisibleTo(details))
        details.copy_error_button.click()
        report = QApplication.clipboard().text()
        self.assertIn("Failing step: #18 [12/23] RUN ports", report)
        self.assertIn("Error: ValueError: needs KOS v2.2.3", report)
        self.assertIn("#18 0.4 Traceback", report)
        details.editor_button.click()
        details.folder_button.click()
        log_path = details.record["log_path"]
        self.assertEqual([call.args[0] for call in self.opened.call_args_list],
                         [log_path, Path(log_path).parent])

    def test_missing_log_and_unfinished_log(self):
        record = self.failed_record(footer=False)
        window = self.make_window([record, dict(record, job_id="gone",
                                                log_path=self.directory + "/gone.log")])
        details = window.history_panel.details
        window.history.selectRow(0)
        self.assertIn("short headline", details.excerpt.toPlainText())
        window.history_panel.details.copy_error_button.click()
        self.assertIn("Error: short headline", QApplication.clipboard().text())
        window.history.selectRow(1)
        self.assertIn("no longer available", details.facts.text())
        for button in (details.log_button, details.editor_button, details.folder_button):
            self.assertFalse(button.isEnabled())
        self.assertIn("were not saved", details.settings.text())

    def test_context_menu_matches_the_build(self):
        records = [self.failed_record(),
                   {"job_id": "b", "build_type": "dc-chain", "image": "me/dc-chain:1",
                    "state": "succeeded", "inputs": {"namespace": "me"}}]
        window = self.make_window(records)
        menu = window.history_panel.menu_for(0)
        self.assertEqual([action.text() for action in menu.actions()],
                         ["Use these settings", "Show log", "Copy image tag", "Copy error",
                          "Open log in editor", "Show in folder"])
        menu = window.history_panel.menu_for(1)
        self.assertEqual(window.history_panel.details.record["job_id"], "b")
        enabled = {action.text(): action.isEnabled() for action in menu.actions()}
        self.assertEqual(enabled, {"Use these settings": True, "Show log": False,
                                   "Copy image tag": True, "Open log in editor": False,
                                   "Show in folder": False})


@unittest.skipIf(QApplication is None, "PySide6 is not installed (desktop extra)")
class SingleInstanceTests(unittest.TestCase):
    """A second launch raises the first window (PRD F7)."""
    @classmethod
    def setUpClass(cls):
        cls.application = QApplication.instance() or app.create_application(["test"])

    def test_simultaneous_launch_does_not_steal_the_socket(self):
        name = f"dcdocker-test-{os.getpid()}-{time.monotonic_ns()}"
        first = app.claim_instance(name)
        self.addCleanup(first.close)
        raised = []
        first.newConnection.connect(lambda: raised.append(first.nextPendingConnection()))
        answered = []
        thread = threading.Thread(target=lambda: answered.append(app.claim_instance(name)))
        thread.start()
        self.assertTrue(wait_until(lambda: raised))
        thread.join(5)
        self.assertEqual(answered, [None])
        self.assertTrue(first.isListening())

    def test_stale_socket_file_is_replaced(self):
        with TemporaryDirectory() as directory:
            path = str(Path(directory) / "stale.sock")
            Path(path).write_text("", encoding="utf-8")
            server = app.claim_instance(path)
            self.addCleanup(server.close)
            self.assertTrue(server.isListening())

    def test_second_launch_raises_the_window(self):
        name = f"dcdocker-test-{os.getpid()}-{time.monotonic_ns()}"
        self.assertFalse(app.raise_existing_instance(name, timeout_ms=100))

        class Window(QObject):  # pylint: disable=too-few-public-methods
            """Records raise requests."""
            raised = 0

            def bring_to_front(self):
                self.raised += 1

        window = Window()
        server = app.listen_for_instances(window, name)
        self.addCleanup(server.close)
        answered = []
        thread = threading.Thread(
            target=lambda: answered.append(app.raise_existing_instance(name, 2000)))
        thread.start()
        self.assertTrue(wait_until(lambda: window.raised == 1))
        thread.join(5)
        self.assertEqual(answered, [True])


if __name__ == "__main__":
    unittest.main()
