"""Qt main window: displays the controller's state and forwards user actions."""

import threading

from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QFontDatabase
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFileDialog, QFormLayout, QGroupBox, QHBoxLayout, QLabel,
    QLineEdit, QMainWindow, QPlainTextEdit, QPushButton, QScrollArea, QSplitter,
    QTabWidget, QVBoxLayout, QWidget,
)

from dcdocker import service
from dcdocker.desktop import controller


def error_message(error):
    """Return a short, user-facing message for an exception."""
    if isinstance(error, service.ServiceInputError):
        return str(error)
    return f"{type(error).__name__}: {error}" if str(error) else type(error).__name__


class _TaskSignals(QObject):
    done = Signal(object)
    failed = Signal(str)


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


class MainWindow(QMainWindow):  # pylint: disable=too-many-instance-attributes
    """Build form, discovery and plan preview (PRD F1-F3, F12)."""

    def __init__(self, settings_path=None):
        super().__init__()
        self.settings_path = settings_path
        self._tasks = set()
        self._closed = False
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
        self.preview_button = QPushButton("Preview build plan")
        self.preview_button.setDefault(True)
        self.status = QLabel(wordWrap=True)
        self.status.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.plan = QPlainTextEdit(readOnly=True)
        self.plan.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
        self.plan.setPlaceholderText("Preview a build plan to see the image and Docker command.")
        self.tabs = QTabWidget()
        self.tabs.addTab(self.plan, "Plan")

        self._layout()
        self._connect()
        self.set_state(controller.load_settings(settings_path))
        self.set_status("Fill in the build inputs, then preview the plan.")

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
        column.addWidget(self.preview_button)
        column.addWidget(self.status)
        column.addStretch(1)
        scroll = QScrollArea(widgetResizable=True)
        scroll.setWidget(form)
        # The form only scrolls vertically; the pane is never narrower than it.
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setMinimumWidth(form.sizeHint().width()
                               + scroll.verticalScrollBar().sizeHint().width() + 4)

        splitter = QSplitter()
        splitter.addWidget(scroll)
        splitter.addWidget(self.tabs)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([430, 670])
        self.setCentralWidget(splitter)

    def _connect(self):
        self.build_type.currentIndexChanged.connect(self._update_visibility)
        self.discover_profiles_button.clicked.connect(self.discover_profiles)
        self.browse_button.clicked.connect(self._browse_kos_path)
        for source, button in self.discover_ref_buttons.items():
            button.clicked.connect(lambda _checked=False, s=source: self.discover_refs(s))
        self.preview_button.clicked.connect(self.preview)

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
        """Show ``state`` in the form."""
        self.build_type.setCurrentIndex(max(0, self.build_type.findData(state.build_type)))
        self.namespace.setText(state.namespace)
        self.gdb.setChecked(state.gdb)
        self.profile.setCurrentText(state.profile)
        self.kos_path.setText(state.kos_path)
        self.refs["kos"].setCurrentText(state.kos_ref)
        self.refs["kos-ports"].setCurrentText(state.kos_ports_ref)
        self.refs["gldc"].setCurrentText(state.gldc_ref)
        self.base_image.setText(state.base_image)
        self._update_visibility()

    def save_settings(self):
        """Remember the form for the next session."""
        return controller.save_settings(self.state(), self.settings_path)

    def set_status(self, message, error=False):
        """Show a status line; errors are highlighted."""
        self.status.setText(message)
        self.status.setStyleSheet("color: palette(highlight);" if not error
                                  else "color: #c62828; font-weight: bold;")

    def _update_visibility(self):
        visible = controller.visible_fields(self.build_type.currentData())
        self.inputs_form.setRowVisible(self.kos_path_row, "kos_path" in visible)
        for source, name in (("kos", "kos_ref"), ("kos-ports", "kos_ports_ref"),
                             ("gldc", "gldc_ref")):
            self.inputs_form.setRowVisible(self.ref_rows[source], name in visible)
        self.inputs_form.setRowVisible(self.base_image, "base_image" in visible)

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

        def deliver(callback, value):
            if self._closed:  # The user closed the window; drop late results.
                return
            finish()
            callback(value)

        signals.done.connect(lambda result: deliver(on_done, result))
        signals.failed.connect(lambda message: deliver(on_failed, message))
        if button is not None:
            button.setEnabled(False)
        threading.Thread(target=_run_task, args=(function, signals), daemon=True).start()

    def discover_profiles(self):
        """Fill the profile choices from the checkout or the remote catalog."""
        state = self.state()
        self.set_status("Discovering profiles…")

        def done(names):
            self._fill(self.profile, [(name, name) for name in names])
            self.set_status(f"Found {len(names)} profiles. Choose one or type a value.")

        self.run_task(lambda: controller.discover_profiles(state), done,
                      lambda message: self.set_status(message, error=True),
                      self.discover_profiles_button)

    def discover_refs(self, source):
        """Fill a source's ref choices from its snapshot catalog."""
        self.set_status(f"Discovering {source} refs…")

        def done(choices):
            self._fill(self.refs[source], choices)
            self.set_status(f"Found {len(choices)} {source} refs.")

        self.run_task(lambda: controller.discover_refs(source), done,
                      lambda message: self.set_status(message, error=True),
                      self.discover_ref_buttons[source])

    @staticmethod
    def _fill(combo, choices):
        current = combo.currentText()
        combo.clear()
        for label, value in choices:
            combo.addItem(label, value)
        combo.setCurrentText(current)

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
        return result

    def _browse_kos_path(self):
        directory = QFileDialog.getExistingDirectory(
            self, "Choose a KallistiOS checkout", self.kos_path.text())
        if directory:
            self.kos_path.setText(directory)

    def closeEvent(self, event):  # pylint: disable=invalid-name
        """Save the form when the window closes; ignore later task results."""
        self._closed = True
        self.save_settings()
        super().closeEvent(event)
