"""Qt main window: displays the controller's state and forwards user actions."""

import platform
import sys
import threading
import time

from PySide6.QtCore import QByteArray, QObject, Qt, QTimer, Signal
from PySide6.QtGui import (
    QAction, QActionGroup, QBrush, QColor, QFont, QFontDatabase, QKeySequence, QPalette,
)
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QFileDialog, QFormLayout, QGroupBox, QHBoxLayout,
    QLabel, QLineEdit, QMainWindow, QMessageBox, QPlainTextEdit, QProgressBar, QPushButton,
    QScrollArea, QSizePolicy, QSplitter, QSystemTrayIcon, QTabWidget, QVBoxLayout, QWidget,
)

from dcdocker import buildlog, commits, jobs, service
from dcdocker.desktop import (
    appearance, controller, panels, session, sources_tab, themes,
)

POLL_INTERVAL_MS = 500
LOG_TAB_TITLES = {
    "idle": "Build log",
    "running": "Build log • running",
    "succeeded": "Build log ✓",
    "failed": "Build log ✕",
}


def error_message(error):
    """Return a short, user-facing message for an exception."""
    if isinstance(error, (service.ServiceInputError, commits.CommitError)):
        return str(error)
    return f"{type(error).__name__}: {error}" if str(error) else type(error).__name__


class _TaskSignals(QObject):
    done = Signal(object)
    failed = Signal(str)


# Item data role marking a group heading row in a ref list (PRD R3).
HEADING_ROLE = Qt.ItemDataRole.UserRole + 1


def _run_task(function, signals):
    """Thread body: run ``function`` and report through ``signals``.

    The thread is a daemon, so a slow network request never keeps the app
    alive after its window closes. If the window (and the signals object) is
    already gone, the result is dropped.
    """
    try:
        result = function()
    except Exception as error:  # pylint: disable=broad-exception-caught
        outcome = (signals.failed, error_message(error))
    else:
        outcome = (signals.done, result)
    try:
        outcome[0].emit(outcome[1])
    except RuntimeError:
        pass


# pylint: disable-next=too-many-instance-attributes,too-many-public-methods
class MainWindow(QMainWindow):
    """Build form, discovery, preview, builds and history (PRD F1-F12)."""

    def __init__(self, settings_path=None, build_session=None):
        super().__init__()
        self.settings_path = settings_path
        self.session = build_session or session.BuildSession()
        self._tasks = set()
        self._closed = False
        self._shutting_down = False
        self._force_close = False
        self._confirm_box = None
        self._checking_build = False
        self.setWindowTitle("dcdocker")
        self.resize(1100, 720)

        self.build_type = QComboBox()
        for value, label in controller.BUILD_TYPES:
            self.build_type.addItem(label, value)
        self.namespace = QLineEdit(placeholderText="yourname")
        self.gdb = QCheckBox("Include GDB support")
        self.profile = self._editable_combo()
        self.discover_profiles_button = QPushButton("Discover")
        self.kos_path = QLineEdit(placeholderText="Optional: /path/to/KallistiOS")
        self.browse_button = QPushButton("Browse…")
        self.refs = {source: self._editable_combo() for source, _ in controller.SNAPSHOT_SOURCES}
        self.discover_ref_buttons = {
            source: QPushButton("Discover") for source, _ in controller.SNAPSHOT_SOURCES}
        self.base_image = QLineEdit(placeholderText="Optional: default published toolchain")
        self._busy = 0
        self._build_started = None
        self._status_severity = ""
        self._create_action_widgets()
        self.plan = QPlainTextEdit(readOnly=True)
        self.plan.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        self.plan.setPlaceholderText("Preview a build plan to see the image and Docker command.")
        self._create_tabs()
        self.poll_timer = QTimer(self, interval=POLL_INTERVAL_MS)
        self.tray = self._create_tray()
        self.notifier = self._tray_notify
        self.appearance = appearance.Appearance()
        self.accents = None
        self.theme_actions = {}

        self._layout()
        self._menus()
        self._connect()
        self.set_state(controller.load_settings(settings_path))
        preferences = controller.load_preferences(settings_path)
        self.apply_theme(preferences.theme, save=False)
        self._restore_window(preferences)
        self.set_status("Fill in the build inputs, then preview the plan.")
        self.refresh_history()

    def _create_action_widgets(self):
        """Action buttons (PRD U2) and status bar widgets (PRD U3)."""
        self.preview_button = QPushButton("Preview plan")
        self.preview_button.setToolTip("Show the image and Docker command without building (F5).")
        self.build_button = QPushButton("Build")
        self.build_button.setObjectName("primary")  # Accent style (PRD U2).
        self.build_button.setToolTip("Start the Docker build (Ctrl+B).")
        self.cancel_button = QPushButton("Cancel build")
        self.cancel_button.setObjectName("danger")
        self.cancel_button.hide()
        # One line in the status bar: a long error must not widen the window or
        # grow the bar; the full text stays available as a tooltip.
        self.status = QLabel()
        self.status.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.busy_bar = QProgressBar(maximumWidth=120, maximumHeight=14, textVisible=False)
        self.busy_bar.setRange(0, 0)  # Indeterminate.
        self.busy_bar.hide()
        self.elapsed = QLabel()
        self.elapsed.hide()

    def _create_tabs(self):
        """Plan, Build log, History and Sources (PRD F3, F4, F11; Sources tab PRD L1)."""
        self.build_panel = panels.BuildPanel()
        self.history_panel = panels.HistoryPanel()
        self.history = self.history_panel.table
        self.tabs = QTabWidget()
        self.tabs.addTab(self.plan, "Plan")
        self.tabs.addTab(self.build_panel, "Build log")
        self.tabs.addTab(self.history_panel, "History")
        self.sources_tab = sources_tab.SourcesTab(controller.load_commits, self.run_task)
        self.tabs.addTab(self.sources_tab, sources_tab.TITLE)
        self.tabs.setTabToolTip(self.tabs.indexOf(self.sources_tab), sources_tab.TOOLTIP)

    @staticmethod
    def _editable_combo():
        combo = QComboBox(editable=True)
        combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        combo.setMinimumContentsLength(18)
        # Choices are labelled "ref (kind)"; the field must hold the ref itself.
        combo.activated.connect(
            lambda index: combo.setEditText(combo.itemData(index) or combo.itemText(index)))
        return combo

    @staticmethod
    def _row(*widgets):
        row = QWidget()
        layout = QHBoxLayout(row)
        layout.setContentsMargins(0, 0, 0, 0)
        for index, widget in enumerate(widgets):
            layout.addWidget(widget, 1 if index == 0 else 0)
        return row

    def _layout(self):
        build = QGroupBox("Build")
        build_form = QFormLayout(build)
        build_form.addRow("Image type", self.build_type)
        build_form.addRow("Output namespace", self.namespace)
        build_form.addRow("", self.gdb)

        inputs = QGroupBox("Inputs")
        self.inputs_form = QFormLayout(inputs)
        self.inputs_form.addRow("Profile or toolchain tag",
                                self._row(self.profile, self.discover_profiles_button))
        self.kos_path_row = self._row(self.kos_path, self.browse_button)
        self.inputs_form.addRow("Local KallistiOS path", self.kos_path_row)
        self.ref_rows = {}
        for source, label in controller.SNAPSHOT_SOURCES:
            row = self._row(self.refs[source], self.discover_ref_buttons[source])
            self.ref_rows[source] = row
            self.inputs_form.addRow(label, row)
        self.inputs_form.addRow("Base image", self.base_image)

        form = QWidget()
        column = QVBoxLayout(form)
        column.addWidget(build)
        column.addWidget(inputs)
        actions = QHBoxLayout()
        actions.addStretch(1)
        for button in (self.cancel_button, self.preview_button, self.build_button):
            actions.addWidget(button)
        column.addLayout(actions)
        column.addStretch(1)
        scroll = QScrollArea(widgetResizable=True)
        scroll.setWidget(form)
        # The form only scrolls vertically; the pane is never narrower than it.
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setMinimumWidth(form.sizeHint().width()
                               + scroll.verticalScrollBar().sizeHint().width() + 4)

        self.splitter = QSplitter()
        self.splitter.addWidget(scroll)
        self.splitter.addWidget(self.tabs)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setSizes([430, 670])
        self.setCentralWidget(self.splitter)

        status_bar = self.statusBar()
        status_bar.addWidget(self.status, 1)
        status_bar.addPermanentWidget(self.elapsed)
        status_bar.addPermanentWidget(self.busy_bar)

    def _action(self, menu, text, slot, shortcut=None):
        action = QAction(text, self)
        if shortcut is not None:
            action.setShortcut(QKeySequence(shortcut))
        action.triggered.connect(lambda _checked=False: slot())
        menu.addAction(action)
        return action

    def _menus(self):
        """Build, View and Help menus with shortcuts (PRD U1, T1)."""
        menu_bar = self.menuBar()
        build = menu_bar.addMenu("&Build")
        self.preview_action = self._action(build, "&Preview plan", self.preview, "F5")
        self.build_action = self._action(build, "&Build", self.start_build, "Ctrl+B")
        self.cancel_action = self._action(build, "&Cancel build", self.cancel_build)
        self.cancel_action.setEnabled(False)
        build.addSeparator()
        self._action(build, "Open build &logs folder", self.open_logs_folder)
        build.addSeparator()
        self._action(build, "&Quit", self.request_quit, QKeySequence.StandardKey.Quit)

        view = menu_bar.addMenu("&View")
        theme_menu = view.addMenu("&Theme")
        group = QActionGroup(self, exclusive=True)
        for name, label in themes.CHOICES:
            action = QAction(label, self, checkable=True)
            action.triggered.connect(lambda _checked=False, n=name: self.apply_theme(n))
            group.addAction(action)
            theme_menu.addAction(action)
            self.theme_actions[name] = action
        view.addSeparator()
        self._action(view, "Refresh &sources", self.refresh_sources, "Ctrl+R")

        help_menu = menu_bar.addMenu("&Help")
        self._action(help_menu, "&About dcdocker", self.show_about)

    def _connect(self):
        self.build_type.currentIndexChanged.connect(self._update_visibility)
        self.discover_profiles_button.clicked.connect(self.discover_profiles)
        self.browse_button.clicked.connect(self._browse_kos_path)
        for source, button in self.discover_ref_buttons.items():
            button.clicked.connect(lambda _checked=False, s=source: self.discover_refs(s))
        self.preview_button.clicked.connect(self.preview)
        self.build_button.clicked.connect(self.start_build)
        self.cancel_button.clicked.connect(self.cancel_build)
        self.poll_timer.timeout.connect(self.poll_build)
        self.history_panel.details.settings_requested.connect(self.use_history_settings)
        self.history_panel.details.copied.connect(self.set_status)
        self.sources_tab.title_changed.connect(
            lambda title: self.tabs.setTabText(self.tabs.indexOf(self.sources_tab), title))
        for source, combo in self.refs.items():
            self._connect_ref(source, combo)

    def _connect_ref(self, source, combo):
        """Choosing a ref loads its commits at once; typing waits for a pause (PRD B1)."""
        combo.activated.connect(lambda _index: self.sources_tab.set_ref(
            source, combo.currentText(), immediate=True))
        combo.editTextChanged.connect(lambda text: self.sources_tab.set_ref(source, text))
        combo.lineEdit().editingFinished.connect(lambda: self.sources_tab.set_ref(
            source, combo.currentText(), immediate=True))

    # State ---------------------------------------------------------------

    def state(self):
        """Return the form as a controller.FormState."""
        return controller.FormState(
            build_type=self.build_type.currentData(),
            namespace=self.namespace.text(),
            gdb=self.gdb.isChecked(),
            profile=self.profile.currentText(),
            kos_path=self.kos_path.text(),
            kos_ref=self.refs["kos"].currentText(),
            kos_ports_ref=self.refs["kos-ports"].currentText(),
            gldc_ref=self.refs["gldc"].currentText(),
            base_image=self.base_image.text(),
        )

    def set_state(self, state):
        """Show ``state`` in the form.

        The build type is set last: switching it reloads the Sources tab,
        which must see the new refs, not the previous ones.
        """
        self.namespace.setText(state.namespace)
        self.gdb.setChecked(state.gdb)
        self.profile.setCurrentText(state.profile)
        self.kos_path.setText(state.kos_path)
        self.refs["kos"].setCurrentText(state.kos_ref)
        self.refs["kos-ports"].setCurrentText(state.kos_ports_ref)
        self.refs["gldc"].setCurrentText(state.gldc_ref)
        self.base_image.setText(state.base_image)
        self.build_type.setCurrentIndex(max(0, self.build_type.findData(state.build_type)))
        self._update_visibility()

    def preferences(self):
        """Return the theme and window state to save (PRD T2, U6)."""
        return controller.Preferences(
            theme=self.appearance.name,
            geometry=bytes(self.saveGeometry().toBase64()).decode("ascii"),
            splitter=tuple(self.splitter.sizes()),
            sources_splitter=tuple(self.sources_tab.splitter.sizes()),
            history_splitter=tuple(self.history_panel.sizes()),
            commit_count=self.sources_tab.count(),
        )

    def save_settings(self):
        """Remember the form, theme and window state for the next session."""
        return controller.save_settings(self.state(), self.settings_path, self.preferences())

    def _restore_window(self, preferences):
        if preferences.geometry:
            self.restoreGeometry(QByteArray.fromBase64(preferences.geometry.encode("ascii")))
        if preferences.splitter and all(preferences.splitter):
            self.splitter.setSizes(list(preferences.splitter))
        if preferences.sources_splitter and all(preferences.sources_splitter):
            self.sources_tab.splitter.setSizes(list(preferences.sources_splitter))
        if preferences.history_splitter and all(preferences.history_splitter):
            self.history_panel.setSizes(list(preferences.history_splitter))
        self.sources_tab.set_count(preferences.commit_count)

    def apply_theme(self, name, save=True):
        """Switch the theme at once and remember it (PRD T1, T2, T4)."""
        self.accents = self.appearance.apply(name)
        for theme_name, action in self.theme_actions.items():
            action.setChecked(theme_name == self.appearance.name)
        self.history_panel.set_error_color(self.accents.error)
        for combo in self.refs.values():
            self._style_headings(combo)  # Their colours come from the active theme.
        self.sources_tab.restyle()
        self._repolish(self.status)
        if save:
            self.save_settings()

    @staticmethod
    def _repolish(widget):
        widget.style().unpolish(widget)
        widget.style().polish(widget)

    def set_status(self, message, error=False, success=False):
        """Show a status message; the theme colours errors and successes."""
        # One line keeps the status bar height fixed; errors with stderr can
        # span several lines, so the full text stays in the tooltip.
        lines = message.splitlines() or [""]
        self.status.setText(lines[0] + (" …" if len(lines) > 1 else ""))
        self.status.setToolTip(message)
        self._status_severity = "error" if error else "success" if success else ""
        self.status.setProperty("severity", self._status_severity)
        self._repolish(self.status)

    def _set_busy(self, delta):
        self._busy = max(0, self._busy + delta)
        self.busy_bar.setVisible(self._busy > 0)

    def _set_log_tab(self, state):
        self.tabs.setTabText(self.tabs.indexOf(self.build_panel), LOG_TAB_TITLES[state])

    def _update_visibility(self):
        visible = controller.visible_fields(self.build_type.currentData())
        self.inputs_form.setRowVisible(self.kos_path_row, "kos_path" in visible)
        for source, name in (("kos", "kos_ref"), ("kos-ports", "kos_ports_ref"),
                             ("gldc", "gldc_ref")):
            self.inputs_form.setRowVisible(self.ref_rows[source], name in visible)
        self.inputs_form.setRowVisible(self.base_image, "base_image" in visible)
        self.sources_tab.set_enabled(self.build_type.currentData() == controller.FULL_IMAGE)

    # Actions -------------------------------------------------------------

    def run_task(self, function, on_done, on_failed, button=None):
        """Run ``function`` off the UI thread (PRD N2)."""
        signals = _TaskSignals(self)
        self._tasks.add(signals)

        def finish():
            self._tasks.discard(signals)
            signals.deleteLater()
            if button is not None:
                button.setEnabled(True)
                self._set_busy(-1)

        def deliver(callback, value):
            finish()  # Always, so the busy count stays balanced.
            if self._closed:  # The user closed the window; drop late results.
                return
            callback(value)

        signals.done.connect(lambda result: deliver(on_done, result))
        signals.failed.connect(lambda message: deliver(on_failed, message))
        if button is not None:
            button.setEnabled(False)
            self._set_busy(1)
        threading.Thread(target=_run_task, args=(function, signals), daemon=True).start()

    def discover_profiles(self):
        """Fill the profile choices from the checkout or the remote catalog."""
        state = self.state()
        self.set_status("Discovering profiles…")

        def done(found):
            self._fill(self.profile, [(name, name) for name in found.choices])
            self._report_discovery(found, f"Found {found.count} profiles. "
                                          "Choose one or type a value.")
            self._open_choices(self.profile)

        self.run_task(lambda: controller.discover_profiles(state), done,
                      lambda message: self.set_status(message, error=True),
                      self.discover_profiles_button)

    def discover_refs(self, source):
        """Fill a source's ref choices from its snapshot catalog."""
        self.set_status(f"Discovering {source} refs…")

        def done(found):
            self._fill(self.refs[source], found.choices)
            self._report_discovery(found, f"Found {found.count} {source} refs, "
                                          "grouped by repository, newest first.")
            self._open_choices(self.refs[source])

        self.run_task(lambda: controller.discover_refs(source), done,
                      lambda message: self.set_status(message, error=True),
                      self.discover_ref_buttons[source])

    def _report_discovery(self, found, message):
        """Say when the list is a cached copy because the live fetch failed."""
        if found.offline:
            self.set_status(f"Some refs could not be fetched; their cached list (up to an "
                            f"hour old) is shown if there is one. {message}\n{found.offline}",
                            error=True)
        else:
            self.set_status(message)

    def _open_choices(self, combo):
        """Open a freshly filled list, unless the user moved on (PRD U5)."""
        if combo.count() and combo.isEnabled() and combo.isVisible() and self.isActiveWindow():
            combo.showPopup()

    @staticmethod
    def _fill(combo, choices):
        current = combo.currentText()
        combo.clear()
        for label, value in choices:
            combo.addItem(label, value)
            if value is None:  # A group heading (PRD R3): shown, never selected.
                item = combo.model().item(combo.count() - 1)
                item.setEnabled(False)
                item.setSelectable(False)
                item.setData(True, HEADING_ROLE)
        MainWindow._style_headings(combo)
        combo.setCurrentText(current)
        # Let the list be wider than the field, so labels are never cut off.
        view = combo.view()
        view.setMinimumWidth(view.sizeHintForColumn(0) + 2 * view.frameWidth() + 24)

    @staticmethod
    def _style_headings(combo):
        """Draw group headings as muted section labels on a band, unlike the choices.

        Grey small capitals on the window colour set them apart from the
        selectable rows in every theme; called again after a theme change.
        """
        palette = QApplication.palette()
        roles = QPalette.ColorRole
        window = palette.color(roles.Window).name()
        # PlaceholderText may be half-transparent text: compose it over the band,
        # then keep it readable (WCAG 4.5:1) whatever the desktop palette is.
        placeholder = palette.color(roles.PlaceholderText)
        muted = themes.mix(window, placeholder.name(), placeholder.alphaF())
        grey = QColor(themes.readable_muted(muted, palette.color(roles.Text).name(), window))
        model = combo.model()
        for row in range(combo.count()):
            item = model.item(row)
            if not item.data(HEADING_ROLE):
                continue
            font = QFont(combo.font())
            font.setCapitalization(QFont.Capitalization.SmallCaps)
            font.setLetterSpacing(QFont.SpacingType.PercentageSpacing, 108)
            item.setFont(font)
            item.setForeground(QBrush(grey))
            item.setBackground(QBrush(QColor(window)))

    def preview(self):
        """Plan the build offline and show it (PRD F3)."""
        state = self.state()
        try:
            result = controller.preview(state)
        except service.ServiceInputError as error:
            self.set_status(str(error), error=True)
            return None
        self.plan.setPlainText(result.as_text())
        self.tabs.setCurrentWidget(self.plan)
        self.save_settings()
        self.set_status("Plan ready. No Docker build has started.")
        shown = self.plan.toPlainText()
        self._check_compatibility(
            state, lambda found: self._show_plan_compatibility(found, shown))
        return result

    def _check_compatibility(self, state, on_result, button=None):
        """Run the KOS / kos-ports check in the background (PRD C1).

        A failed check reports ``unknown`` and never stops a build.
        """
        if state.build_type != controller.FULL_IMAGE:
            return
        self.run_task(lambda: controller.check_compatibility(state), on_result,
                      lambda message: on_result({
                          "status": "unknown",
                          "message": f"Could not check KOS / kos-ports compatibility: "
                                     f"{message}"}), button)

    def _show_plan_compatibility(self, result, shown):
        """Add the check to the plan it was run for and, when it warns, to the status bar."""
        if self.plan.toPlainText() != shown:
            return  # A newer preview or form change replaced that plan.
        self.plan.appendPlainText(f"\nCompatibility\n  {result['message']}")
        if result["status"] == "warning":
            self.set_status(f"Warning: {result['message']}", error=True)

    def refresh_sources(self):
        """Show the Sources tab and reload all three lists, bypassing the cache (PRD B6)."""
        self.sources_tab.stale.clear()  # Showing the tab must not load them a first time.
        self.tabs.setCurrentWidget(self.sources_tab)
        self.sources_tab.reload_all(refresh=True)

    def _browse_kos_path(self):
        directory = QFileDialog.getExistingDirectory(
            self, "Choose a KallistiOS checkout", self.kos_path.text())
        if directory:
            self.kos_path.setText(directory)

    # Builds --------------------------------------------------------------

    def start_build(self):
        """Start a build of the current form (PRD F4).

        A Complete KOS image is checked first (PRD C1): when KOS and kos-ports
        do not fit together, the build would fail after compiling KOS, so the
        user is asked before Docker starts. Returns the job snapshot when the
        build started now, else None.
        """
        if self.session.active or self._checking_build:
            return None
        state = self.state()
        if state.build_type != controller.FULL_IMAGE:
            return self._start_build(state)
        try:
            controller.preview(state)  # Offline input check before any network request.
        except service.ServiceInputError as error:
            self.set_status(str(error), error=True)
            return None
        self._checking_build = True
        self.build_action.setEnabled(False)
        self.set_status("Checking KOS / kos-ports compatibility…")
        self._check_compatibility(state, lambda found: self._build_checked(state, found),
                                  self.build_button)
        return None

    def _build_checked(self, state, result):
        self._checking_build = False
        self.build_action.setEnabled(True)
        warning = result["message"] if result["status"] == "warning" else ""
        if warning and not self.confirm_incompatible(warning):
            if not self._closed:
                self.set_status(f"Build not started. {warning}", error=True)
            return
        if self._closed or self._shutting_down:  # Quit while the dialog was open.
            return
        snapshot = self._start_build(state)
        if snapshot is not None and warning:
            self.set_status(f"Building {snapshot['image']}… Warning: {warning}", error=True)

    def confirm_incompatible(self, message):
        """Ask whether to build a combination the check says will fail."""
        box = QMessageBox(QMessageBox.Icon.Warning, "KOS and kos-ports do not match",
                          f"{message}\n\nBuild anyway?", parent=self)
        build = box.addButton("Build anyway", QMessageBox.ButtonRole.AcceptRole)
        box.setDefaultButton(box.addButton(QMessageBox.StandardButton.Cancel))
        self._confirm_box = box  # Closing the window rejects it (closeEvent).
        try:
            box.exec()
        finally:
            self._confirm_box = None
        return box.clickedButton() is build

    def _start_build(self, state):
        try:
            snapshot = self.session.start(state)
        except (service.ServiceInputError, jobs.JobError) as error:
            self.set_status(str(error), error=True)
            return None
        self.save_settings()
        self.build_panel.clear()
        self.tabs.setCurrentWidget(self.build_panel)
        self._set_building(True, snapshot["image"])
        self.set_status(f"Building {snapshot['image']}…")
        self.poll_timer.start()
        return snapshot

    def cancel_build(self):
        """Ask the running build to stop."""
        if not self.session.active:
            return
        self.session.cancel()
        self.cancel_button.setEnabled(False)
        self.cancel_action.setEnabled(False)
        self.set_status("Cancelling build…")

    def _update_elapsed(self):
        if self._build_started is not None:
            self.elapsed.setText(session.format_elapsed(time.monotonic() - self._build_started))

    def poll_build(self):
        """Show new output; finish up when the build ends."""
        update = self.session.poll()
        if update is None:
            self.poll_timer.stop()
            return
        self._update_elapsed()
        self.build_panel.append(update.lines, update.skipped)
        if update.finished:
            self.poll_timer.stop()
            self._set_building(False)
            self._build_finished(update.snapshot)

    def _set_building(self, building, image=None):
        self.build_button.setEnabled(not building)
        self.build_action.setEnabled(not building)
        self.cancel_button.setVisible(building)
        self.cancel_button.setEnabled(building)
        self.cancel_action.setEnabled(building)
        if building:
            self._build_started = time.monotonic()
            self.elapsed.setText(session.format_elapsed(0))
            self._set_log_tab("running")
        self.elapsed.setVisible(building)
        self._set_busy(1 if building else -1)
        self.setWindowTitle(f"dcdocker — building {image}" if building else "dcdocker")
        if self.tray is not None:
            self.tray.setToolTip(f"dcdocker: building {image}" if building else "dcdocker")

    def _build_finished(self, snapshot):
        title, body, failed = session.notification(snapshot)
        took = session.format_duration(time.monotonic() - self._build_started) \
            if self._build_started is not None else ""
        self._build_started = None
        succeeded = snapshot.get("state") == "succeeded"
        self._set_log_tab("succeeded" if succeeded else "failed")
        if failed:
            self.build_panel.failure.show_failure(snapshot)
            self.set_status(f"{title}: {body.splitlines()[-1]}", error=True)
        else:
            suffix = f" in {took}" if succeeded and took else ""
            self.set_status(f"{title}: {snapshot['image']}{suffix}", success=succeeded)
        self.refresh_history()
        if not self.isActiveWindow() and not self._shutting_down:
            self.notifier(title, body, failed)
            if failed:
                QApplication.alert(self)

    def refresh_history(self):
        """Reload the build history."""
        self.history_panel.set_records(self.session.history())

    def use_history_settings(self, record, header):
        """Fill the form with a past build's settings (PRD F11)."""
        state = controller.form_from_history(record, self.state(), header)
        if state is None:
            self.set_status("The settings of this build were not saved.", error=True)
            return
        self.set_state(state)
        for source, ref in (("kos", state.kos_ref), ("kos-ports", state.kos_ports_ref),
                            ("gldc", state.gldc_ref)):
            self.sources_tab.set_ref(source, ref, immediate=True)
        image = record.get("image") if isinstance(record.get("image"), str) else ""
        message = f"Loaded the settings of {image or 'this build'}. Check them, then Build."
        skipped = controller.unapplied_inputs(record, header)
        if skipped:
            message += f" Not in the form, so not repeated: {', '.join(skipped)}."
        self.set_status(message)

    def logs_folder(self):
        """Return the build logs folder, created so it can be opened."""
        folder = self.session.manager.log_directory
        try:
            folder.mkdir(parents=True, exist_ok=True)
        except OSError:
            pass
        return folder

    def open_logs_folder(self):
        """Open the build logs folder in the file manager (PRD U1)."""
        panels.open_path(self.logs_folder())

    def about_text(self):
        """Version and file locations shown by Help ▸ About."""
        settings = self.settings_path or controller.config_path()
        return (f"dcdocker {buildlog.package_version()}\n"
                "Build Dreamcast KallistiOS Docker images.\n\n"
                f"Build logs: {self.session.manager.log_directory}\n"
                f"Diagnostics: {session.diagnostics_path()}\n"
                f"Settings: {settings}\n"
                f"Python {platform.python_version()}: {sys.base_prefix}")

    def show_about(self):
        """Show the About box."""
        QMessageBox.about(self, "About dcdocker", self.about_text())

    # Notifications -------------------------------------------------------

    def _create_tray(self):
        if not QSystemTrayIcon.isSystemTrayAvailable():
            return None
        tray = QSystemTrayIcon(QApplication.windowIcon(), self)
        tray.setToolTip("dcdocker")
        tray.messageClicked.connect(self.bring_to_front)
        tray.activated.connect(lambda _reason: self.bring_to_front())
        tray.show()
        return tray

    def _tray_notify(self, title, body, failed):
        """Desktop notification through the tray icon (ADR-0002)."""
        if self.tray is None or not QSystemTrayIcon.supportsMessages():
            return False
        icon = (QSystemTrayIcon.MessageIcon.Critical if failed
                else QSystemTrayIcon.MessageIcon.Information)
        # Failures stay until dismissed; other results time out.
        self.tray.showMessage(title, body, icon, 0 if failed else 10000)
        return True

    def bring_to_front(self):
        """Show the window, on the build log when a failure is displayed."""
        self.showNormal()
        self.raise_()
        self.activateWindow()
        if self.build_panel.failure.isVisible():
            self.tabs.setCurrentWidget(self.build_panel)

    # Closing -------------------------------------------------------------

    def confirm_quit(self):
        """Ask whether to cancel the running build and quit (PRD F6)."""
        box = QMessageBox(QMessageBox.Icon.Question, "Build running",
                          "A build is still running. Cancel it and quit?", parent=self)
        quit_button = box.addButton("Cancel build and quit",
                                    QMessageBox.ButtonRole.DestructiveRole)
        box.addButton("Keep running", QMessageBox.ButtonRole.RejectRole)
        self._confirm_box = box
        try:
            box.exec()
        finally:
            self._confirm_box = None
        return box.clickedButton() is quit_button

    def request_quit(self, confirm=True):
        """Quit; with a running build, cancel it first (SIGTERM uses confirm=False)."""
        if self.session.active and not self._force_close:
            if self._shutting_down or (confirm and not self.confirm_quit()):
                return
            self._begin_shutdown()
            return
        self._force_close = True
        self.close()

    def _begin_shutdown(self):
        self._shutting_down = True
        if self._confirm_box is not None:  # A signal arrived during the dialog.
            self._confirm_box.reject()
        self.centralWidget().setEnabled(False)
        self.menuBar().setEnabled(False)  # No F5 or theme changes while stopping.
        self.set_status("Stopping the build before quitting…")
        self.setWindowTitle("dcdocker — stopping build")
        self.run_task(self.session.shutdown, self._shutdown_done,
                      lambda _message: self._shutdown_done(False))

    def _shutdown_done(self, stopped):
        if not stopped:
            QMessageBox.warning(
                self, "Build still stopping",
                "The build did not stop in time. Check `docker ps` for a leftover build.")
        self._force_close = True
        self.close()

    def closeEvent(self, event):  # pylint: disable=invalid-name
        """Confirm and stop a running build; save the form (PRD F6, F12)."""
        if self.session.active and not self._force_close:
            event.ignore()
            self.request_quit()
            return
        self._closed = True
        if self._confirm_box is not None:  # A quit signal arrived during a dialog.
            self._confirm_box.reject()
        self.poll_timer.stop()
        self.save_settings()
        if self.tray is not None:
            self.tray.hide()
        super().closeEvent(event)
