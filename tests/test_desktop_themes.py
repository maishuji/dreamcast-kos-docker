"""Themes, preferences and UX polish (PRD desktop-themes-and-ux, ADR-0005)."""

# pylint: disable=missing-function-docstring

import json
import os
import platform
import sys
import time
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from dcdocker.desktop import controller, session, themes

try:
    from PySide6.QtGui import QPalette
    from PySide6.QtWidgets import QApplication
except ImportError:  # pragma: no cover - the desktop extra is optional
    QApplication = None

# Before the QApplication exists: run headless unless a platform was chosen.
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


class ThemeDataTests(unittest.TestCase):
    """Plain theme data, tested without Qt (PRD TN1, TN2)."""

    def test_choices_and_normalize(self):
        self.assertEqual([name for name, _ in themes.CHOICES],
                         ["system", "light", "dark", "cherry"])
        for value in (None, "", "neon", 3, ["dark"]):
            self.assertEqual(themes.normalize(value), themes.SYSTEM)
        self.assertEqual(themes.normalize("cherry"), "cherry")
        self.assertIsNone(themes.get("system"))
        self.assertEqual(themes.get("dark").name, "dark")

    def test_contrast_formula(self):
        self.assertAlmostEqual(themes.contrast("#000000", "#ffffff"), 21, places=3)
        self.assertAlmostEqual(themes.contrast("#777777", "#777777"), 1)

    def test_faint_desktop_greys_are_made_readable(self):
        self.assertEqual(themes.mix("#000000", "#ffffff", 0.5), "#808080")
        faint = themes.readable_muted("#797979", "#000000", "#efefef")
        self.assertGreaterEqual(themes.contrast(faint, "#efefef"), 4.5)
        self.assertEqual(themes.readable_muted("#57606a", "#1f2328", "#f3f4f6"), "#57606a")

    def test_every_theme_meets_wcag_aa(self):
        for theme in themes.THEMES.values():
            accents = theme.accents
            text_pairs = {
                "text/window": (theme.text, theme.window),
                "text/base": (theme.text, theme.base),
                "text/button": (theme.text, theme.button),
                "muted/base": (theme.muted, theme.base),
                "muted/window": (theme.muted, theme.window),  # ref list headings
                "highlighted/highlight": (theme.highlighted_text, theme.highlight),
                "accent text/accent": (accents.accent_text, accents.accent),
                "error/window": (accents.error, theme.window),
                "error/base": (accents.error, theme.base),
                "success/window": (accents.success, theme.window),
                "success/base": (accents.success, theme.base),
            }
            for pair, (foreground, background) in text_pairs.items():
                with self.subTest(theme=theme.name, pair=pair):
                    self.assertGreaterEqual(themes.contrast(foreground, background), 4.5)
            with self.subTest(theme=theme.name, pair="accent/window"):
                self.assertGreaterEqual(themes.contrast(accents.accent, theme.window), 3)

    def test_dark_flag_matches_the_window_colour(self):
        for theme in themes.THEMES.values():
            with self.subTest(theme=theme.name):
                self.assertEqual(themes.is_dark(theme.window), theme.dark)

    def test_system_accents_follow_the_desktop_lightness(self):
        light = themes.system_accents("#eff0f1", "#3daee9", "#ffffff")
        dark = themes.system_accents("#232629", "#3daee9", "#ffffff")
        self.assertEqual(light.error, themes.SYSTEM_LIGHT.error)
        self.assertEqual(dark.error, themes.SYSTEM_DARK.error)
        self.assertEqual(light.accent, "#3daee9")
        self.assertGreaterEqual(themes.contrast(light.error, "#eff0f1"), 4.5)
        self.assertGreaterEqual(themes.contrast(dark.error, "#232629"), 4.5)

    def test_style_sheet_uses_the_accents(self):
        sheet = themes.style_sheet(themes.THEMES["cherry"].accents)
        self.assertIn("QPushButton#primary", sheet)
        self.assertIn("#b5173f", sheet)
        self.assertIn('QLabel[severity="error"]', sheet)
        no_accent = themes.style_sheet(themes.SYSTEM_LIGHT)
        self.assertNotIn("QPushButton#primary", no_accent)

    def test_format_elapsed(self):
        self.assertEqual(session.format_elapsed(0), "0:00")
        self.assertEqual(session.format_elapsed(65.9), "1:05")
        self.assertEqual(session.format_elapsed(3725), "1:02:05")
        self.assertEqual(session.format_elapsed(-3), "0:00")


class PreferencesTests(unittest.TestCase):
    """Theme and window state in desktop.json (PRD T2, U6)."""

    def setUp(self):
        directory = TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "desktop.json"

    def test_round_trip(self):
        preferences = controller.Preferences(theme="dark", geometry="AAAA", splitter=(400, 700))
        self.assertTrue(controller.save_settings(controller.FormState(), self.path, preferences))
        self.assertEqual(controller.load_preferences(self.path), preferences)

    def test_saving_the_form_keeps_the_theme(self):
        controller.save_settings(controller.FormState(), self.path,
                                 controller.Preferences(theme="cherry"))
        controller.save_settings(controller.FormState(namespace="me"), self.path)
        self.assertEqual(controller.load_preferences(self.path).theme, "cherry")
        self.assertEqual(controller.load_settings(self.path).namespace, "me")

    def test_missing_or_invalid_values_fall_back(self):
        self.assertEqual(controller.load_preferences(self.path), controller.Preferences())
        self.path.write_text(json.dumps({
            "theme": "neon", "window": {"geometry": 5, "splitter": [1, "x"]}}), "utf-8")
        self.assertEqual(controller.load_preferences(self.path), controller.Preferences())
        self.path.write_text(json.dumps({"window": {"splitter": [True, 3]}}), "utf-8")
        self.assertEqual(controller.load_preferences(self.path).splitter, ())
        self.path.write_text("[]", "utf-8")
        self.assertEqual(controller.load_preferences(self.path), controller.Preferences())


class _Session:  # pylint: disable=too-few-public-methods
    """Minimal build session for UX tests."""

    def __init__(self, log_directory):
        self.manager = SimpleNamespace(log_directory=Path(log_directory))
        self.active = False

    def history(self, limit=50):  # pylint: disable=unused-argument
        return []


@unittest.skipIf(QApplication is None, "PySide6 is not installed (desktop extra)")
class ThemeWindowTests(unittest.TestCase):
    """Theme switching, menus, status bar and window state, offscreen (PRD TN3)."""

    @classmethod
    def setUpClass(cls):
        # pylint: disable-next=import-outside-toplevel
        from dcdocker.desktop import app
        cls.application = QApplication.instance() or app.create_application(["test"])
        # Keep diagnostics and logs out of the real user state directory.
        cls.state = TemporaryDirectory(prefix="dcdocker-test-state-")  # pylint: disable=consider-using-with
        cls.state_patch = patch.dict(os.environ, {"XDG_STATE_HOME": cls.state.name})
        cls.state_patch.start()

    @classmethod
    def tearDownClass(cls):
        cls.state_patch.stop()
        cls.state.cleanup()

    def setUp(self):
        directory = TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.settings = self.directory / "desktop.json"

    def make_window(self):
        # pylint: disable-next=import-outside-toplevel
        from dcdocker.desktop.window import MainWindow
        window = MainWindow(settings_path=self.settings,
                            build_session=_Session(self.directory / "builds"))
        self.addCleanup(window.deleteLater)
        self.addCleanup(window.apply_theme, "system", False)
        return window

    def window_colour(self):
        return self.application.palette().color(QPalette.ColorRole.Window).name()

    def test_theme_switches_at_once_and_is_saved(self):
        window = self.make_window()
        desktop = self.window_colour()
        window.apply_theme("dark")
        self.assertEqual(self.window_colour(), themes.THEMES["dark"].window)
        self.assertTrue(window.theme_actions["dark"].isChecked())
        self.assertFalse(window.theme_actions["system"].isChecked())
        self.assertIn(themes.THEMES["dark"].accents.error, self.application.styleSheet())
        self.assertEqual(controller.load_preferences(self.settings).theme, "dark")
        window.apply_theme("system")
        self.assertEqual(self.window_colour(), desktop)

    def test_saved_theme_is_restored_at_start(self):
        controller.save_settings(controller.FormState(), self.settings,
                                 controller.Preferences(theme="cherry"))
        window = self.make_window()
        self.assertEqual(window.appearance.name, "cherry")
        self.assertEqual(self.window_colour(), themes.THEMES["cherry"].window)
        self.assertTrue(window.theme_actions["cherry"].isChecked())

    def test_theme_menu_action_applies_the_theme(self):
        window = self.make_window()
        window.theme_actions["light"].trigger()
        self.assertEqual(window.appearance.name, "light")
        self.assertEqual(window.history.error_color, themes.THEMES["light"].accents.error)

    def test_status_severity_and_tooltip(self):
        window = self.make_window()
        window.set_status("boom", error=True)
        self.assertEqual(window.status.property("severity"), "error")
        self.assertEqual(window.status.toolTip(), "boom")
        window.set_status("done", success=True)
        self.assertEqual(window.status.property("severity"), "success")
        window.set_status("plain")
        self.assertEqual(window.status.property("severity"), "")
        window.set_status("fatal: clone failed\nstderr line 2", error=True)
        self.assertEqual(window.status.text(), "fatal: clone failed …")
        self.assertIn("stderr line 2", window.status.toolTip())
        self.assertIs(window.status.parent(), window.statusBar())

    def test_menu_shortcuts(self):
        window = self.make_window()
        self.assertEqual(window.preview_action.shortcut().toString(), "F5")
        self.assertEqual(window.build_action.shortcut().toString(), "Ctrl+B")
        self.assertTrue(window.cancel_action.shortcut().isEmpty())
        self.assertFalse(window.cancel_action.isEnabled())
        menus = [action.text() for action in window.menuBar().actions()]
        self.assertEqual(menus, ["&Build", "&View", "&Help"])

    def test_build_lifecycle_updates_tab_elapsed_and_busy(self):
        window = self.make_window()
        index = window.tabs.indexOf(window.build_panel)
        self.assertEqual(window.tabs.tabText(index), "Build log")
        window._set_building(True, "me/dc-chain:16.2.0")  # pylint: disable=protected-access
        self.assertEqual(window.tabs.tabText(index), "Build log • running")
        self.assertFalse(window.busy_bar.isHidden())
        self.assertEqual(window.elapsed.text(), "0:00")
        self.assertTrue(window.cancel_action.isEnabled())
        self.assertFalse(window.build_action.isEnabled())
        window._set_building(False)  # pylint: disable=protected-access
        window._build_finished({"state": "succeeded",  # pylint: disable=protected-access
                                "image": "me/dc-chain:16.2.0"})
        self.assertEqual(window.tabs.tabText(index), "Build log ✓")
        self.assertTrue(window.busy_bar.isHidden())
        self.assertTrue(window.elapsed.isHidden())
        self.assertEqual(window.status.property("severity"), "success")
        self.assertIn(" in ", window.status.text())

    def test_failed_build_marks_the_tab(self):
        window = self.make_window()
        window._set_building(True, "me/x")  # pylint: disable=protected-access
        window._set_building(False)  # pylint: disable=protected-access
        window._build_finished({"state": "failed", "image": "me/x"})  # pylint: disable=protected-access
        self.assertEqual(window.tabs.tabText(window.tabs.indexOf(window.build_panel)),
                         "Build log ✕")

    def test_ref_list_headings_are_muted_and_follow_the_theme(self):
        # pylint: disable-next=import-outside-toplevel
        from PySide6.QtGui import QFont
        from PySide6.QtCore import Qt  # pylint: disable=import-outside-toplevel
        window = self.make_window()
        combo = window.refs["kos"]
        window._fill(combo, [("master (original)", "master"),  # pylint: disable=protected-access
                             ("Original releases", None), ("v2.2.2 (release)", "v2.2.2")])
        for name in ("dark", "cherry", "system"):
            window.apply_theme(name, save=False)
            band = QApplication.palette().color(QPalette.ColorRole.Window)
            heading, choice = combo.model().item(1), combo.model().item(2)
            self.assertEqual(heading.background().color(), band)
            if name != "system":  # Custom themes already meet 4.5:1 with their muted grey.
                self.assertEqual(heading.foreground().color().name(), themes.get(name).muted)
            self.assertGreaterEqual(
                themes.contrast(heading.foreground().color().name(), band.name()), 4.5)
            self.assertEqual(heading.font().capitalization(), QFont.Capitalization.SmallCaps)
            # Choices keep the default text colour.
            self.assertEqual(choice.foreground().style(), Qt.BrushStyle.NoBrush)

    def test_discovery_shows_busy_and_opens_the_list(self):
        window = self.make_window()
        window.set_state(controller.FormState(build_type=controller.FULL_IMAGE))
        window.show()
        choices = controller.Discovery([("master (branch)", "master")])
        with (patch.object(controller, "discover_refs", return_value=choices),
              patch.object(window, "isActiveWindow", return_value=True),
              patch.object(window.refs["kos"], "showPopup") as popup):
            window.discover_refs("kos")
            self.assertFalse(window.busy_bar.isHidden())
            deadline = time.monotonic() + 5
            while not popup.called and time.monotonic() < deadline:
                QApplication.processEvents()
                time.sleep(0.01)
        popup.assert_called_once()
        self.assertTrue(window.busy_bar.isHidden())

    def test_list_stays_closed_when_the_window_is_inactive(self):
        window = self.make_window()
        window.show()
        window.refs["kos"].addItem("master (branch)", "master")
        with (patch.object(window, "isActiveWindow", return_value=False),
              patch.object(window.refs["kos"], "showPopup") as popup):
            window._open_choices(window.refs["kos"])  # pylint: disable=protected-access
        popup.assert_not_called()

    def test_window_state_round_trips(self):
        window = self.make_window()
        window.resize(700, 500)  # The offscreen screen is 800x600.
        window.splitter.setSizes([300, 600])
        window.save_settings()
        saved = controller.load_preferences(self.settings)
        self.assertTrue(saved.geometry)
        self.assertEqual(len(saved.splitter), 2)
        restored = self.make_window()
        self.assertEqual(restored.size().width(), 700)

    def test_about_and_logs_folder(self):
        window = self.make_window()
        text = window.about_text()
        self.assertIn("dcdocker ", text)
        self.assertIn(str(self.directory / "builds"), text)
        self.assertIn(str(self.settings), text)
        self.assertIn(f"Python {platform.python_version()}: {sys.base_prefix}", text)
        with patch("dcdocker.desktop.panels.open_path") as open_path:
            window.open_logs_folder()
        open_path.assert_called_once_with(self.directory / "builds")
        self.assertTrue((self.directory / "builds").is_dir())

    def test_empty_history_has_a_hint(self):
        window = self.make_window()
        self.assertEqual(window.history.rowCount(), 0)
        self.assertIn("No builds yet", window.history.EMPTY_HINT)
        window.history.viewport().repaint()  # paintEvent must not raise.
