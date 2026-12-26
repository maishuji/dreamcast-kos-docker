"""Sources tab, run offscreen with a fake fetcher (PRD L1-L6, B1-B8)."""

# pylint: disable=missing-function-docstring

import os
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

from dcdocker import commits
from dcdocker.desktop import app, controller, themes

try:
    from PySide6.QtCore import Qt
    from PySide6.QtGui import QFontDatabase, QGuiApplication, QPalette
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
except ImportError:  # pragma: no cover - the desktop extra is optional
    QApplication = None

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
NOW = 1_798_200_000.0


def make_commit(index, merge=False):
    sha = f"{index:040x}"
    parents = ("1" * 40, "2" * 40) if merge else ("1" * 40,)
    day = 25 - index % 20
    return commits.Commit(sha, f"2026-12-{day:02d}T10:00:00+00:00",
                          f"2026-12-{day:02d}T09:00:00+00:00", f"Author {index}",
                          parents, f"Subject {index}", "Body")


def make_list(source, ref, count, total=None, offline=""):
    found = tuple(make_commit(index, merge=index == 1) for index in range(total or 3))
    return commits.CommitList(source, ref, "fork", "https://github.com/maishuji/KallistiOS.git",
                              count, found, NOW, offline)


class FakeFetch:  # pylint: disable=too-few-public-methods
    """Records calls; answers with a list, or raises for refs in ``missing``."""

    def __init__(self, total=3):
        self.calls = []
        self.total = total
        self.missing = set()

    def __call__(self, source, ref, count, refresh):
        self.calls.append((source, ref, count, refresh))
        if ref in self.missing:
            raise commits.CommitError(f"No branch, tag or commit named “{ref}”.", missing=True)
        return make_list(source, ref, count, self.total)


class DeferredTasks:
    """A run_task that delivers only when ``finish`` is called (results in flight)."""

    def __init__(self):
        self.pending = []

    def __call__(self, function, on_done, on_failed):
        self.pending.append((function, on_done, on_failed))

    def finish(self, index=0):
        function, on_done, on_failed = self.pending.pop(index)
        try:
            result = function()
        except commits.CommitError as error:
            on_failed(str(error))
        else:
            on_done(result)


def run_now(function, on_done, on_failed):
    """A run_task that runs on the spot."""
    try:
        result = function()
    except commits.CommitError as error:
        on_failed(str(error))
    else:
        on_done(result)


def wait(milliseconds):
    deadline = time.monotonic() + milliseconds / 1000
    while time.monotonic() < deadline:
        QApplication.processEvents()
        time.sleep(0.01)


@unittest.skipIf(QApplication is None, "PySide6 is not installed (desktop extra)")
class SourcesTabTests(unittest.TestCase):  # pylint: disable=too-many-public-methods
    """Loading policy, display and actions of the three panels."""

    @classmethod
    def setUpClass(cls):
        cls.application = QApplication.instance() or app.create_application(["test"])

    def setUp(self):
        self.fetch = FakeFetch()

    def make_tab(self, run_task=run_now, total=3):
        # pylint: disable-next=import-outside-toplevel
        from dcdocker.desktop.sources_tab import SourcesTab
        self.fetch = FakeFetch(total)
        tab = SourcesTab(self.fetch, run_task, clock=lambda: NOW)
        tab.resize(900, 700)
        tab.show()
        self.addCleanup(tab.deleteLater)
        return tab

    def test_choosing_a_ref_loads_at_once_with_the_selected_count(self):
        tab = self.make_tab()
        tab.set_count(50)
        tab.set_ref("kos", " 25DEC26 ", immediate=True)
        self.assertEqual(self.fetch.calls, [("kos", "25DEC26", 50, False)])
        panel = tab.panels["kos"]
        self.assertEqual(panel.model.rowCount(), 3)
        self.assertEqual(panel.title.text(), "KOS · 25DEC26")
        self.assertEqual(panel.badge.text(), "fork")
        self.assertIn("maishuji/KallistiOS", panel.repository.text())
        self.assertTrue(panel.newest.text().startswith("Newest: "))
        self.assertIn("@0000000", panel.newest.text())
        self.assertEqual(panel.shown.text(), "3 shown")

    def test_typing_waits_for_a_pause(self):
        tab = self.make_tab()
        for text in ("2", "25", "25DEC", "25DEC26"):
            tab.set_ref("kos", text)
        self.assertEqual(self.fetch.calls, [])
        wait(900)
        self.assertEqual(self.fetch.calls, [("kos", "25DEC26", 25, False)])

    def test_hidden_tab_marks_stale_and_loads_when_shown(self):
        tab = self.make_tab()
        tab.hide()
        tab.set_ref("gldc", "release/25DEC26", immediate=True)
        self.assertEqual(self.fetch.calls, [])
        self.assertEqual(tab.stale, {"gldc"})
        tab.show()
        self.assertEqual(self.fetch.calls, [("gldc", "release/25DEC26", 25, False)])
        self.assertEqual(tab.stale, set())

    def test_one_fetch_in_flight_and_stale_results_are_dropped(self):
        tasks = DeferredTasks()
        tab = self.make_tab(tasks)
        panel = tab.panels["kos"]
        tab.set_ref("kos", "master", immediate=True)
        self.assertTrue(panel.loading)
        self.assertTrue(panel.progress.isVisible())
        self.assertEqual(panel.message.text(), "Loading…")
        tab.set_ref("kos", "v2.2.2", immediate=True)
        tab.set_ref("kos", "25DEC26", immediate=True)
        self.assertEqual(len(tasks.pending), 1)  # Still only the master fetch.
        tasks.finish()
        self.assertIsNone(panel.result)  # master's answer was dropped...
        self.assertEqual(len(tasks.pending), 1)  # ...and the latest choice started.
        tasks.finish()
        self.assertEqual(panel.result.ref, "25DEC26")
        self.assertFalse(panel.loading)
        self.assertEqual([call[1] for call in self.fetch.calls], ["master", "25DEC26"])

    def test_previous_rows_are_greyed_while_reloading(self):
        tasks = DeferredTasks()
        tab = self.make_tab(tasks)
        panel = tab.panels["kos"]
        tab.set_ref("kos", "master", immediate=True)
        tasks.finish()
        panel.reload.click()
        self.assertFalse(panel.view.isEnabled())
        self.assertEqual(panel.model.rowCount(), 3)
        self.assertFalse(panel.message.isVisible())
        tasks.finish()
        self.assertTrue(panel.view.isEnabled())
        self.assertEqual(self.fetch.calls[-1], ("kos", "master", 25, True))

    def test_clearing_the_field_drops_a_pending_reload(self):
        tasks = DeferredTasks()
        tab = self.make_tab(tasks)
        tab.set_ref("kos", "master", immediate=True)
        tab.reload_all(refresh=True)  # Queued behind the running fetch.
        tab.set_ref("kos", "", immediate=True)
        tasks.finish()
        tab.set_ref("kos", "25DEC26", immediate=True)
        tasks.finish()
        self.assertEqual(self.fetch.calls[-1], ("kos", "25DEC26", 25, False))

    def test_destroying_a_panel_prints_no_errors(self):
        """Signals fired during destruction must not touch deleted scrollbars."""
        code = ("import os; os.environ['QT_QPA_PLATFORM'] = 'offscreen'\n"
                "from PySide6.QtCore import QCoreApplication, QEvent\n"
                "from PySide6.QtWidgets import QApplication\n"
                "application = QApplication([])\n"
                "from dcdocker.desktop import sources_tab\n"
                "tab = sources_tab.SourcesTab(lambda *a: None, lambda *a: None)\n"
                "tab.show(); application.processEvents(); tab.deleteLater()\n"
                "QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)\n")
        result = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                                check=True, timeout=60)
        self.assertNotIn("Error", result.stderr)

    def test_errors_show_in_the_panel_and_the_tab_title(self):
        tab = self.make_tab()
        titles = []
        tab.title_changed.connect(titles.append)
        self.fetch.missing.add("NOPE99")
        tab.set_ref("gldc", "NOPE99", immediate=True)
        panel = tab.panels["gldc"]
        self.assertIn("NOPE99", panel.message.text())
        self.assertEqual(panel.message.property("severity"), "error")
        self.assertEqual(panel.model.rowCount(), 0)
        self.assertEqual(titles[-1], "Sources ⚠")
        tab.set_ref("gldc", "release/25DEC26", immediate=True)
        self.assertEqual(titles[-1], "Sources")

    def test_refs_are_checked_locally_first(self):
        tab = self.make_tab()
        panel = tab.panels["kos"]
        tab.set_ref("kos", "", immediate=True)
        self.assertEqual(panel.message.text(), commits.EMPTY_HINT)
        tab.set_ref("kos", "5975ede", immediate=True)
        self.assertEqual(panel.message.text(), commits.SHORT_SHA_HINT)
        self.assertEqual(tab.title(), "Sources")
        tab.set_ref("kos", "bad..ref", immediate=True)
        self.assertEqual(panel.message.property("severity"), "error")
        self.assertTrue(panel.badge.isHidden())
        self.assertEqual(self.fetch.calls, [])

    def test_toolchain_builds_show_a_note_and_fetch_nothing(self):
        tab = self.make_tab()
        tab.set_enabled(False)
        tab.set_ref("kos", "master", immediate=True)
        self.assertTrue(tab.note.isVisible())
        self.assertFalse(tab.splitter.isVisible())
        self.assertEqual(self.fetch.calls, [])
        tab.set_enabled(True)
        self.assertEqual(self.fetch.calls[0][:2], ("kos", "master"))

    def test_refresh_all_bypasses_the_cache_and_count_reloads(self):
        tab = self.make_tab()
        for source in tab.panels:
            tab.set_ref(source, "master", immediate=True)
        tab.reload_all(refresh=True)
        self.assertEqual([call[3] for call in self.fetch.calls[-3:]], [True] * 3)
        tab.count_box.setCurrentIndex(tab.count_box.findData(100))
        self.assertEqual([call[2] for call in self.fetch.calls[-3:]], [100] * 3)

    def test_newest_is_bold_and_merges_are_muted_and_readable(self):
        tab = self.make_tab()
        tab.set_ref("kos", "25DEC26", immediate=True)
        model = tab.panels["kos"].model
        self.assertTrue(model.item(0, 2).font().bold())
        self.assertFalse(model.item(2, 2).font().bold())
        self.assertIsNone(model.item(0, 2).data(Qt.ItemDataRole.ForegroundRole))
        grey = model.item(1, 2).foreground().color().name()
        for role in (QPalette.ColorRole.Base, QPalette.ColorRole.AlternateBase):
            background = QApplication.palette().color(role).name()
            self.assertGreaterEqual(themes.contrast(grey, background), 4.5)
        self.assertIn("Merge commit", model.item(1, 2).toolTip())
        fixed = QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont).family()
        self.assertEqual(model.item(0, 1).font().family(), fixed)

    def test_left_scrollbar_follows_the_list(self):
        tab = self.make_tab(total=100)
        tab.set_ref("kos", "master", immediate=True)
        panel = tab.panels["kos"]
        wait(50)
        inner = panel.view.verticalScrollBar()
        self.assertLess(panel.scrollbar.x(), panel.view.x())
        self.assertGreater(inner.maximum(), 0)
        self.assertEqual(panel.scrollbar.maximum(), inner.maximum())
        self.assertEqual(panel.scrollbar.pageStep(), inner.pageStep())
        panel.scrollbar.setValue(5)
        self.assertEqual(inner.value(), 5)
        inner.setValue(9)
        self.assertEqual(panel.scrollbar.value(), 9)

    def test_filter_applies_to_every_panel(self):
        tab = self.make_tab()
        for source in tab.panels:
            tab.set_ref(source, "master", immediate=True)
        tab.filter.setText("subject 2")
        for panel in tab.panels.values():
            self.assertEqual(panel.proxy.rowCount(), 1)

    def test_copy_and_open_actions(self):
        tab = self.make_tab()
        tab.set_ref("kos", "master", immediate=True)
        view = tab.panels["kos"].view
        view.setCurrentIndex(view.model().index(0, 2))
        view.setFocus()
        QTest.keySequence(view, "Ctrl+C")
        self.assertEqual(QGuiApplication.clipboard().text(), "0" * 40)
        commit = view.current_commit()
        labels = [action.text() for action in view.menu_for(commit).actions() if action.text()]
        self.assertEqual(labels, ["Copy SHA", "Copy short SHA", "Copy subject",
                                  "Open in browser"])
        opened = []
        view.open_requested.connect(opened.append)
        with patch("dcdocker.desktop.sources_tab.QDesktopServices.openUrl") as open_url:
            QTest.keyClick(view, Qt.Key.Key_Return)
        self.assertEqual(opened, [commit])
        self.assertEqual(open_url.call_args.args[0].toString(),
                         "https://github.com/maishuji/KallistiOS/commit/" + "0" * 40)

    def test_offline_copy_is_shown_with_a_note(self):
        tab = self.make_tab()
        panel = tab.panels["kos"]
        panel.show_result(make_list("kos", "master", 25, offline="Could not reach github.com."))
        self.assertEqual(panel.model.rowCount(), 3)
        self.assertIn("Could not reach", panel.message.text())


@unittest.skipIf(QApplication is None, "PySide6 is not installed (desktop extra)")
class WindowSourcesTests(unittest.TestCase):
    """The tab inside the main window."""

    @classmethod
    def setUpClass(cls):
        cls.application = QApplication.instance() or app.create_application(["test"])

    def setUp(self):
        # pylint: disable-next=import-outside-toplevel
        from dcdocker.desktop.window import MainWindow
        directory = TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(directory.cleanup)
        self.settings = Path(directory.name) / "desktop.json"
        self.fetch = FakeFetch()
        patcher = patch.object(controller, "load_commits", self.fetch)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.window = MainWindow(settings_path=self.settings)
        self.window.set_state(controller.FormState(build_type="kos-image"))
        self.addCleanup(self.window.deleteLater)

    def test_tab_sits_after_history_with_a_tooltip(self):
        tabs = self.window.tabs
        index = tabs.indexOf(self.window.sources_tab)
        self.assertEqual(index, tabs.indexOf(self.window.history_panel) + 1)
        self.assertEqual(tabs.tabText(index), "Sources")
        self.assertIn("Latest commits", tabs.tabToolTip(index))

    def test_choosing_a_ref_in_the_form_loads_its_panel(self):
        self.window.show()
        self.window.tabs.setCurrentWidget(self.window.sources_tab)
        combo = self.window.refs["kos"]
        combo.clear()
        combo.addItem("25DEC26 (snapshot)", "25DEC26")
        self.fetch.calls.clear()
        combo.activated.emit(0)
        wait(100)
        self.assertIn(("kos", "25DEC26", 25, False), self.fetch.calls)
        self.window.hide()

    def test_use_these_settings_loads_only_the_new_refs(self):
        self.window.set_state(controller.FormState(build_type="dc-chain", kos_ref="oldref"))
        self.window.show()
        self.window.tabs.setCurrentWidget(self.window.sources_tab)
        wait(50)
        self.fetch.calls.clear()
        record = {"build_type": "kos-image", "image": "me/x:1",
                  "inputs": {"namespace": "me", "kos_ref": "25DEC26",
                             "kos_ports_ref": "25DEC26", "gldc_ref": "release/25DEC26"}}
        self.window.use_history_settings(record, {})
        wait(300)
        refs = [call[1] for call in self.fetch.calls]
        self.assertNotIn("oldref", refs)
        self.assertIn("release/25DEC26", refs)
        self.window.hide()

    def test_nothing_is_fetched_while_another_tab_is_shown(self):
        self.window.show()
        self.window.tabs.setCurrentWidget(self.window.plan)
        self.window.refs["gldc"].setCurrentText("release/25DEC26")
        wait(800)
        self.assertEqual(self.fetch.calls, [])
        self.window.refresh_sources()
        wait(100)
        self.assertIs(self.window.tabs.currentWidget(), self.window.sources_tab)
        self.assertEqual(len(self.fetch.calls), 3)
        self.assertTrue(all(call[3] for call in self.fetch.calls))
        self.window.hide()

    def test_toolchain_type_disables_the_tab(self):
        self.window.set_state(controller.FormState(build_type="dc-chain"))
        self.assertFalse(self.window.sources_tab.enabled)
        self.window.set_state(controller.FormState(build_type="kos-image"))
        self.assertTrue(self.window.sources_tab.enabled)

    def test_count_and_splitter_are_saved(self):
        self.window.sources_tab.set_count(100)
        self.window.save_settings()
        preferences = controller.load_preferences(self.settings)
        self.assertEqual(preferences.commit_count, 100)
        self.assertEqual(len(preferences.sources_splitter), 3)

    def test_refresh_shortcut_is_in_the_view_menu(self):
        actions = {action.text(): action for menu in self.window.menuBar().findChildren(
            type(self.window.menuBar().actions()[0].menu())) for action in menu.actions()}
        self.assertEqual(actions["Refresh &sources"].shortcut().toString(), "Ctrl+R")


if __name__ == "__main__":
    unittest.main()
