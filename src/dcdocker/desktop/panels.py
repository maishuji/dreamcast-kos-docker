"""Build log, failure summary and history widgets (PRD F4, F10, F11)."""

from datetime import datetime
import math
from pathlib import Path

from PySide6.QtCore import QSignalBlocker, QUrl, Qt, Signal
from PySide6.QtGui import (
    QColor, QDesktopServices, QFontDatabase, QGuiApplication, QKeySequence, QPainter,
    QPalette,
)
from PySide6.QtWidgets import (
    QAbstractItemView, QFrame, QHBoxLayout, QHeaderView, QLabel, QMenu, QPlainTextEdit,
    QPushButton, QSizePolicy, QSplitter, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from dcdocker import buildlog, jobs
from dcdocker.desktop import controller, session


def open_path(path):
    """Open a file or folder with the desktop's default application."""
    return QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))


def _number(value):
    """Return a finite, plausible number from a history field, else None."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if not math.isfinite(value) or not 0 <= value < 10 ** 11:
        return None
    return value


def _text(value):
    return value if isinstance(value, str) else ""


def history_row(record):
    """Return display values for a history record; tolerate any JSON types.

    ``history.jsonl`` is a user-writable file: a bad value must never stop
    the app from starting.
    """
    finished = _number(record.get("finished_at"))
    try:
        when = datetime.fromtimestamp(finished).strftime("%Y-%m-%d %H:%M") if finished else ""
    except (OverflowError, OSError, ValueError):
        when = ""
    state = _text(record.get("state"))
    return {
        "values": (when, _text(record.get("build_type")), _text(record.get("image")),
                   session.STATE_LABELS.get(state, state),
                   session.format_duration(_number(record.get("duration")))),
        "failed": state == "failed",
        "headline": _text(record.get("headline")),
        "log_path": _text(record.get("log_path")) or None,
    }


def _monospace(widget):
    widget.setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
    return widget


class FailurePanel(QFrame):
    """Failing step, error excerpt and exit code, with log actions (PRD F10)."""

    def __init__(self):
        super().__init__()
        self.setFrameShape(QFrame.Shape.StyledPanel)
        # Colours come from the theme's application style sheet (ADR-0005).
        self.setObjectName("failurePanel")
        self.snapshot = None
        self.headline = QLabel(wordWrap=True)
        self.headline.setObjectName("failureHeadline")
        self.headline.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.details = QLabel(wordWrap=True)
        self.details.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.excerpt = _monospace(QPlainTextEdit(readOnly=True))
        self.excerpt.setMaximumHeight(160)
        self.open_log_button = QPushButton("Open log")
        self.copy_button = QPushButton("Copy error")
        self.folder_button = QPushButton("Show in folder")
        buttons = QHBoxLayout()
        for button in (self.open_log_button, self.copy_button, self.folder_button):
            buttons.addWidget(button)
        buttons.addStretch(1)
        layout = QVBoxLayout(self)
        layout.addWidget(self.headline)
        layout.addWidget(self.details)
        layout.addWidget(self.excerpt)
        layout.addLayout(buttons)
        self.open_log_button.clicked.connect(self.open_log)
        self.copy_button.clicked.connect(self.copy_error)
        self.folder_button.clicked.connect(self.show_folder)
        self.hide()

    def show_failure(self, snapshot):
        """Fill the panel from a failed job snapshot."""
        self.snapshot = snapshot
        summary = snapshot.get("summary") or {}
        self.headline.setText(summary.get("headline") or snapshot.get("error")
                              or "The build failed.")
        details = []
        if summary.get("step"):
            details.append(f"Failing step: {summary['step']}")
        if snapshot.get("exit_code") is not None:
            details.append(f"Exit code: {snapshot['exit_code']}")
        if snapshot.get("log_path"):
            details.append(f"Full log: {snapshot['log_path']}")
        elif snapshot.get("log_error"):
            details.append(snapshot["log_error"])
        self.details.setText("\n".join(details))
        self.excerpt.setPlainText("\n".join(summary.get("excerpt") or summary.get("tail")
                                            or []))
        has_log = bool(snapshot.get("log_path"))
        self.open_log_button.setEnabled(has_log)
        self.folder_button.setEnabled(has_log)
        self.show()

    def open_log(self):
        """Open the full build log."""
        if self.snapshot and self.snapshot.get("log_path"):
            open_path(self.snapshot["log_path"])

    def show_folder(self):
        """Open the folder that holds the build logs."""
        if self.snapshot and self.snapshot.get("log_path"):
            open_path(Path(self.snapshot["log_path"]).parent)

    def copy_error(self):
        """Copy a shareable failure report to the clipboard."""
        if self.snapshot:
            QGuiApplication.clipboard().setText(session.failure_report(self.snapshot))


class BuildPanel(QWidget):
    """Live build output with the failure summary above it (PRD F4)."""

    def __init__(self):
        super().__init__()
        self.failure = FailurePanel()
        self.log = _monospace(QPlainTextEdit(readOnly=True))
        self.log.setMaximumBlockCount(jobs.MAX_LOG_LINES)
        self.log.setPlaceholderText("Build output appears here.")
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self.failure)
        layout.addWidget(self.log, 1)

    def clear(self):
        """Prepare for a new build."""
        self.failure.hide()
        self.log.clear()

    def append(self, lines, skipped=0):
        """Append new output, following the end unless the user scrolled up."""
        scrollbar = self.log.verticalScrollBar()
        follow = scrollbar.value() >= scrollbar.maximum() - 2
        if skipped:
            self.log.appendPlainText(f"… {skipped} lines skipped …")
        if lines:
            self.log.appendPlainText("\n".join(lines))
        if follow:
            scrollbar.setValue(scrollbar.maximum())


class HistoryTable(QTableWidget):
    """Finished builds, newest first; double-click or Enter shows details (PRD F11)."""

    COLUMNS = ("Finished", "Type", "Image", "Result", "Duration")
    EMPTY_HINT = "No builds yet. Finished builds appear here."
    record_activated = Signal(object)  # The record itself, not a QVariantMap copy.
    copy_requested = Signal()

    def __init__(self):
        super().__init__(0, len(self.COLUMNS))
        self.error_color = "#b42318"
        self._records = []
        self.setHorizontalHeaderLabels(self.COLUMNS)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        # Tab leaves the table for the details buttons instead of moving between cells.
        self.setTabKeyNavigation(False)
        self.verticalHeader().hide()
        header = self.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.setToolTip("Select a build to see its details; right-click for more actions.")
        self.cellDoubleClicked.connect(self._activate)

    def set_error_color(self, color):
        """Use the theme's error colour for failed builds (PRD T4)."""
        self.error_color = color
        self.set_records(self._records)

    def set_records(self, records):
        """Show history records (newest first); keep the selected build selected."""
        selected = self.current_record()
        self._records = [record for record in records if isinstance(record, dict)]
        rows = [history_row(record) for record in self._records]
        with QSignalBlocker(self):
            self.clearSelection()
            self.setRowCount(len(rows))
            for row, data in enumerate(rows):
                for column, value in enumerate(data["values"]):
                    item = QTableWidgetItem(value)
                    if column == 3 and data["failed"]:
                        item.setForeground(QColor(self.error_color))
                        item.setToolTip(data["headline"])
                    self.setItem(row, column, item)
        row = self._find(selected)
        if row is not None:
            with QSignalBlocker(self):
                self.selectRow(row)
        elif selected is not None:
            self.setCurrentCell(-1, -1)
            self.itemSelectionChanged.emit()

    @staticmethod
    def key(record):
        """Return what identifies a history record across reloads."""
        if record.get("job_id"):
            return ("job_id", repr(record["job_id"]))
        return ("record", repr([record.get(name) for name in (
            "log_path", "finished_at", "started_at", "image", "build_type")]))

    def _find(self, record):
        if record is None:
            return None
        key = self.key(record)
        for row, candidate in enumerate(self._records):
            if candidate is record or self.key(candidate) == key:
                return row
        return None

    def record(self, row):
        """Return the history record shown in ``row``, or None."""
        return self._records[row] if 0 <= row < len(self._records) else None

    def current_record(self):
        """Return the selected history record, or None."""
        rows = self.selectionModel().selectedRows() if self.selectionModel() else []
        return self.record(rows[0].row()) if rows else None

    def paintEvent(self, event):  # pylint: disable=invalid-name
        """Draw a hint over the empty table (PRD U7)."""
        super().paintEvent(event)
        if self.rowCount():
            return
        painter = QPainter(self.viewport())
        painter.setPen(self.palette().color(QPalette.ColorRole.PlaceholderText))
        painter.drawText(self.viewport().rect(), Qt.AlignmentFlag.AlignCenter, self.EMPTY_HINT)
        painter.end()

    def keyPressEvent(self, event):  # pylint: disable=invalid-name
        """Enter shows the details; Ctrl+C copies the image tag."""
        if event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter) and self.current_record():
            self.record_activated.emit(self.current_record())
            return
        if event.matches(QKeySequence.StandardKey.Copy) and self.current_record():
            self.copy_requested.emit()
            return
        super().keyPressEvent(event)

    def _activate(self, row, _column=0):
        record = self.record(row)
        if record is not None:
            self.record_activated.emit(record)


def _footer_value(text):
    return None if text in (None, "None") else text


def history_failure(record, footer):
    """Return a failure snapshot of a past build for the failure texts (PRD F10)."""
    footer = footer or {}
    excerpt = [footer[key] for key in sorted(footer) if key.startswith("excerpt ")]
    exit_code = record.get("exit_code")
    return {
        "image": _text(record.get("image")) or "(unknown image)",
        "log_path": _text(record.get("log_path")) or None,
        "summary": {
            "step": _footer_value(footer.get("failing step")),
            "exit_code": exit_code if isinstance(exit_code, int)
            and not isinstance(exit_code, bool) else None,
            "headline": _footer_value(footer.get("headline")) or _text(record.get("headline"))
            or None,
            "excerpt": excerpt,
        },
    }


SETTING_LABELS = (
    ("namespace", "Output namespace"), ("profile", "Profile or toolchain tag"),
    ("gdb", "GDB"), ("kos_path", "Local KallistiOS path"), ("kos_ref", "KOS ref"),
    ("kos_ports_ref", "kos-ports ref"), ("gldc_ref", "GLdc ref"),
    ("base_image", "Base image"), ("image_tag", "Image tag"),
    ("kos_origin", "KOS source"), ("kos_ports_origin", "kos-ports source"),
    ("gldc_origin", "GLdc source"),
)


def settings_text(inputs):
    """Return one ``Label: value`` line per input a build set."""
    lines = []
    for name, label in SETTING_LABELS:
        value = inputs.get(name)
        if value is None or value == "" or (name.endswith("_origin") and value == "auto"):
            continue
        if isinstance(value, bool):
            value = "yes" if value else "no"
        lines.append(f"{label}: {value}")
    return "\n".join(lines)


def _when(value):
    value = _number(value)
    try:
        return datetime.fromtimestamp(value).strftime("%Y-%m-%d %H:%M:%S") if value else ""
    except (OverflowError, OSError, ValueError):
        return ""


class HistoryDetails(QFrame):  # pylint: disable=too-many-instance-attributes
    """The selected past build: result, settings, failure and log (PRD F11)."""

    PLACEHOLDER = "Select a build to see its details."
    settings_requested = Signal(object, object)
    copied = Signal(str)

    def __init__(self):
        super().__init__()
        self.record = None
        self.header = {}
        self.footer = {}
        self.log_available = False
        self._has_excerpt = False
        self.placeholder = QLabel(self.PLACEHOLDER, alignment=Qt.AlignmentFlag.AlignCenter)
        self.title = QLabel(wordWrap=True)
        font = self.title.font()
        font.setBold(True)
        self.title.setFont(font)
        # An image name has no spaces to wrap at: never let it widen the window.
        self.title.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.result = QLabel(wordWrap=True)
        self.facts = QLabel(wordWrap=True)
        self.settings = QLabel(wordWrap=True)
        for label in (self.title, self.result, self.facts, self.settings):
            # Log and history text is user data: never render it as HTML.
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse
                                          | Qt.TextInteractionFlag.TextSelectableByKeyboard)
        self.excerpt = _monospace(QPlainTextEdit(readOnly=True))
        self.excerpt.setMaximumHeight(160)
        self.use_button = QPushButton("Use these settings")
        self.use_button.setToolTip("Fill the build form with this build's settings.")
        self.log_button = QPushButton("Show log")
        self.copy_tag_button = QPushButton("Copy image tag")
        self.copy_error_button = QPushButton("Copy error")
        self.editor_button = QPushButton("Open log in editor")
        self.editor_button.setToolTip("Open the full log with the desktop's default application.")
        self.folder_button = QPushButton("Show in folder")
        self.log = _monospace(QPlainTextEdit(readOnly=True))
        self.log.setPlaceholderText("The log is empty.")
        for view in (self.excerpt, self.log):
            view.setTabChangesFocus(True)  # Tab moves on instead of being swallowed.
        self.body = QWidget()
        self._layout()
        self.use_button.clicked.connect(self.use_settings)
        self.log_button.clicked.connect(self.toggle_log)
        self.copy_tag_button.clicked.connect(self.copy_image_tag)
        self.copy_error_button.clicked.connect(self.copy_error)
        self.editor_button.clicked.connect(self.open_in_editor)
        self.folder_button.clicked.connect(self.show_folder)
        self.show_record(None)

    def _layout(self):
        buttons = QHBoxLayout()
        for button in self.buttons():
            buttons.addWidget(button)
        buttons.addStretch(1)
        body = QVBoxLayout(self.body)
        body.setContentsMargins(0, 0, 0, 0)
        body.addWidget(self.title)
        body.addWidget(self.result)
        columns = QHBoxLayout()
        for label in (self.facts, self.settings):
            label.setAlignment(Qt.AlignmentFlag.AlignTop | Qt.AlignmentFlag.AlignLeft)
            columns.addWidget(label, 1)
        body.addLayout(columns)
        body.addWidget(self.excerpt)
        body.addLayout(buttons)
        body.addWidget(self.log, 100)
        body.addStretch(1)  # Keeps the labels together while the log is hidden.
        layout = QVBoxLayout(self)
        layout.addWidget(self.placeholder)
        layout.addWidget(self.body, 1)

    def buttons(self):
        """Return the action buttons, in display order."""
        return (self.use_button, self.log_button, self.copy_tag_button,
                self.copy_error_button, self.editor_button, self.folder_button)

    @property
    def failed(self):
        """True when the shown build failed."""
        return bool(self.record) and self.record.get("state") == "failed"

    def log_path(self):
        """Return the shown build's log path, or None."""
        return _text(self.record.get("log_path")) or None if self.record else None

    def show_record(self, record):
        """Show a history record, or the placeholder for None."""
        self.record = record if isinstance(record, dict) else None
        self.placeholder.setVisible(self.record is None)
        self.body.setVisible(self.record is not None)
        self.log.clear()
        self.log.hide()
        self.log_button.setText("Show log")
        if self.record is None:
            self.header, self.footer, self.log_available = {}, {}, False
            return
        path = self.log_path()
        fields = buildlog.read_log_fields(path) if path else None
        self.log_available = fields is not None
        self.header, self.footer = fields or ({}, {})
        row = history_row(self.record)
        self.title.setText(row["values"][2] or "(unknown image)")
        self.title.setToolTip(self.title.text())
        self.result.setText(" · ".join(value for value in (row["values"][3], row["values"][1])
                                       if value))
        # The theme style sheet colours QLabel[severity="error"] (ADR-0005).
        self.result.setProperty("severity", "error" if self.failed else "")
        self.result.style().unpolish(self.result)
        self.result.style().polish(self.result)
        self.facts.setText(self._facts(row, path))
        inputs = controller.history_inputs(self.record, self.header)
        self.settings.setText(settings_text(inputs) or "The settings of this build were not saved.")
        failure = history_failure(self.record, self.footer)["summary"]
        self.excerpt.setPlainText("\n".join(filter(None, [failure["headline"] or "",
                                                          *failure["excerpt"]])))
        self._has_excerpt = self.failed and bool(failure["headline"] or failure["excerpt"])
        self.excerpt.setVisible(self._has_excerpt)
        self.use_button.setEnabled(controller.form_from_history(
            self.record, controller.FormState(), self.header) is not None)
        self.copy_tag_button.setEnabled(bool(_text(self.record.get("image"))))
        self.copy_error_button.setVisible(self.failed)
        for button in (self.log_button, self.editor_button, self.folder_button):
            button.setEnabled(self.log_available)

    def _facts(self, row, path):
        facts = []
        started, finished = _when(self.record.get("started_at")), _when(
            self.record.get("finished_at"))
        if started:
            facts.append(f"Started: {started}")
        if finished:
            facts.append(f"Finished: {finished}")
        if row["values"][4]:
            facts.append(f"Duration: {row['values'][4]}")
        exit_code = self.record.get("exit_code")
        if isinstance(exit_code, int) and not isinstance(exit_code, bool):
            facts.append(f"Exit code: {exit_code}")
        if path and self.log_available:
            facts.append(f"Log: {path}")
        elif path:
            facts.append(f"Log: {path} (no longer available)")
        else:
            facts.append("No log was written for this build.")
        return "\n".join(facts)

    def use_settings(self):
        """Ask the window to fill the form with this build's settings."""
        if self.record is not None and self.use_button.isEnabled():
            self.settings_requested.emit(self.record, self.header)

    def toggle_log(self):
        """Show the end of the log in the panel, or hide it again."""
        if not self.log.isHidden():
            self.log.hide()
            self.log_button.setText("Show log")
            self.excerpt.setVisible(self._has_excerpt)
            return
        self.load_log()

    def load_log(self):
        """Read the end of the log into the panel."""
        path = self.log_path()
        if not path:
            return
        try:
            lines, skipped = buildlog.read_log_tail(path, jobs.MAX_LOG_LINES)
        except OSError as error:
            lines, skipped = [f"Cannot read the log: {error}"], False
        if skipped:
            lines.insert(0, "… earlier lines are left out; use Open log in editor for the "
                            "whole log …")
        self.log.setPlainText("\n".join(lines))
        self.excerpt.hide()  # The end of the log holds the same lines.
        self.log.show()
        self.log_button.setText("Hide log")
        scrollbar = self.log.verticalScrollBar()
        scrollbar.setValue(scrollbar.maximum())

    def copy_image_tag(self):
        """Copy the image tag of the shown build."""
        image = _text(self.record.get("image")) if self.record else ""
        if image:
            QGuiApplication.clipboard().setText(image)
            self.copied.emit(f"Copied {image} to the clipboard.")

    def copy_error(self):
        """Copy a shareable failure report of the shown build (PRD F10)."""
        if self.failed:
            QGuiApplication.clipboard().setText(
                session.failure_report(history_failure(self.record, self.footer)))
            self.copied.emit("Copied the error report to the clipboard.")

    def open_in_editor(self):
        """Open the full log with the desktop's default application."""
        if self.log_available:
            open_path(self.log_path())

    def show_folder(self):
        """Open the folder that holds the log."""
        if self.log_available:
            open_path(Path(self.log_path()).parent)


class HistoryPanel(QSplitter):
    """The History tab: the build list above the selected build's details."""

    def __init__(self):
        super().__init__(Qt.Orientation.Vertical)
        self.table = HistoryTable()
        self.details = HistoryDetails()
        self.addWidget(self.table)
        self.addWidget(self.details)
        self.setStretchFactor(1, 1)
        self.setChildrenCollapsible(False)
        self.setSizes([180, 420])
        self.set_records([])
        self.table.itemSelectionChanged.connect(
            lambda: self.details.show_record(self.table.current_record()))
        self.table.record_activated.connect(self._activated)
        self.table.copy_requested.connect(self.details.copy_image_tag)
        self.table.customContextMenuRequested.connect(self._menu)

    def set_records(self, records):
        """Show history records (newest first); the shown build stays open."""
        self.table.set_records(records)
        # The table's own hint covers an empty history.
        self.details.placeholder.setText(
            HistoryDetails.PLACEHOLDER if self.table.rowCount() else "")
        current = self.table.current_record()
        if current is not None and self.details.record is not None:
            # The same build, re-read: keep the panel (and an open log) as it is.
            self.details.record = current

    def set_error_color(self, color):
        """Use the theme's error colour for failed builds (PRD T4)."""
        self.table.set_error_color(color)

    def _activated(self, record):
        shown = self.details.record
        if shown is None or HistoryTable.key(shown) != HistoryTable.key(record):
            self.details.show_record(record)

    def menu_for(self, row):
        """Return the context menu of a row, after selecting it."""
        self.table.selectRow(row)
        details = self.details
        menu = QMenu(self)
        entries = (
            ("Use these settings", details.use_settings, details.use_button),
            ("Show log" if details.log.isHidden() else "Hide log", details.toggle_log,
             details.log_button),
            ("Copy image tag", details.copy_image_tag, details.copy_tag_button),
            ("Copy error", details.copy_error, details.copy_error_button),
            ("Open log in editor", details.open_in_editor, details.editor_button),
            ("Show in folder", details.show_folder, details.folder_button),
        )
        for text, slot, button in entries:
            if button is details.copy_error_button and not details.failed:
                continue
            action = menu.addAction(text, slot)
            action.setEnabled(button.isEnabled())
        return menu

    def _menu(self, position):
        row = self.table.rowAt(position.y())
        if row < 0:
            return
        menu = self.menu_for(row)
        menu.exec(self.table.viewport().mapToGlobal(position))
        menu.deleteLater()
