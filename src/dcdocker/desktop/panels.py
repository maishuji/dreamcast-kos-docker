"""Build log, failure summary and history widgets (PRD F4, F10, F11)."""

from datetime import datetime
import math
from pathlib import Path

from PySide6.QtCore import QUrl, Qt, Signal
from PySide6.QtGui import (
    QColor, QDesktopServices, QFontDatabase, QGuiApplication, QPainter, QPalette,
)
from PySide6.QtWidgets import (
    QAbstractItemView, QFrame, QHBoxLayout, QHeaderView, QLabel, QPlainTextEdit,
    QPushButton, QTableWidget, QTableWidgetItem, QVBoxLayout, QWidget,
)

from dcdocker import jobs
from dcdocker.desktop import session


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
    """Finished builds, newest first; double-click opens the log (PRD F11)."""

    COLUMNS = ("Finished", "Type", "Image", "Result", "Duration")
    EMPTY_HINT = "No builds yet. Finished builds appear here."
    log_requested = Signal(str)

    def __init__(self):
        super().__init__(0, len(self.COLUMNS))
        self.error_color = "#b42318"
        self._records = []
        self.setHorizontalHeaderLabels(self.COLUMNS)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.verticalHeader().hide()
        header = self.horizontalHeader()
        header.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        header.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        self.setToolTip("Double-click a build to open its log.")
        self.cellDoubleClicked.connect(self._open)

    def set_error_color(self, color):
        """Use the theme's error colour for failed builds (PRD T4)."""
        self.error_color = color
        self.set_records(self._records)

    def set_records(self, records):
        """Show history records (newest first)."""
        self._records = list(records)
        rows = [history_row(record) for record in self._records if isinstance(record, dict)]
        self.setRowCount(len(rows))
        for row, data in enumerate(rows):
            for column, value in enumerate(data["values"]):
                item = QTableWidgetItem(value)
                item.setData(Qt.ItemDataRole.UserRole, data["log_path"])
                if column == 3 and data["failed"]:
                    item.setForeground(QColor(self.error_color))
                    item.setToolTip(data["headline"])
                self.setItem(row, column, item)

    def paintEvent(self, event):  # pylint: disable=invalid-name
        """Draw a hint over the empty table (PRD U7)."""
        super().paintEvent(event)
        if self.rowCount():
            return
        painter = QPainter(self.viewport())
        painter.setPen(self.palette().color(QPalette.ColorRole.PlaceholderText))
        painter.drawText(self.viewport().rect(), Qt.AlignmentFlag.AlignCenter, self.EMPTY_HINT)
        painter.end()

    def _open(self, row, _column):
        item = self.item(row, 0)
        path = item.data(Qt.ItemDataRole.UserRole) if item else None
        if path:
            self.log_requested.emit(path)
