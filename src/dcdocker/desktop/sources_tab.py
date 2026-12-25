"""Sources tab: newest commits of the selected KOS, kos-ports and GLdc refs.

PRD: docs/prd/desktop-sources-tab.md (L1-L6, B1-B8); decisions in ADR-0007.
"""

import html
import time

from PySide6.QtCore import QSortFilterProxyModel, QUrl, Qt, QTimer, Signal
from PySide6.QtGui import (
    QBrush, QColor, QDesktopServices, QFont, QFontDatabase, QGuiApplication, QKeySequence,
    QPalette, QStandardItem, QStandardItemModel,
)
from PySide6.QtWidgets import (
    QAbstractItemView, QApplication, QComboBox, QFrame, QHBoxLayout, QHeaderView, QLabel,
    QLineEdit, QMenu, QProgressBar, QScrollBar, QSplitter, QToolButton, QTreeView,
    QVBoxLayout, QWidget,
)

from dcdocker import commits
from dcdocker.desktop import themes

TITLE = "Sources"
TOOLTIP = "Latest commits inside the selected KOS, kos-ports and GLdc refs"
TOOLCHAIN_NOTE = "Commit lists apply to Complete KOS image builds."
SOURCES = (("kos", "KOS"), ("kos-ports", "kos-ports"), ("gldc", "GLdc"))
COLUMNS = ("Date", "SHA", "Subject", "Author")
COMMIT_ROLE = Qt.ItemDataRole.UserRole + 2
DEBOUNCE_MS = 600


def muted_color(*background_roles):
    """The theme's placeholder grey, kept at 4.5:1 contrast on every given background.

    Defaults to the list's two row colours, Base and AlternateBase.
    """
    palette = QApplication.palette()
    roles = QPalette.ColorRole
    backgrounds = [palette.color(role).name()
                   for role in background_roles or (roles.Base, roles.AlternateBase)]
    placeholder = palette.color(roles.PlaceholderText)
    muted = themes.mix(backgrounds[0], placeholder.name(), placeholder.alphaF())
    text = palette.color(roles.Text).name()
    # Each step only moves toward the text colour, so it never undoes the previous one.
    for background in backgrounds:
        muted = themes.readable_muted(muted, text, background)
    return QColor(muted)


def tooltip(commit):
    """Full message with both dates (PRD L5)."""
    lines = [commit.subject]
    if commit.body:
        lines += ["", commit.body]
    lines += ["", f"{commit.sha}",
              f"Author: {commit.author}, {commits.local_time(commit.authored)}",
              f"Committed: {commits.local_time(commit.committed)}"]
    if commit.merge:
        lines.append("Merge commit")
    return "\n".join(lines)


class CommitView(QTreeView):
    """Commit rows with open and copy actions (PRD B7)."""

    open_requested = Signal(object)
    geometry_updated = Signal()

    def __init__(self):
        super().__init__()
        self.setRootIsDecorated(False)
        self.setUniformRowHeights(True)
        self.setAlternatingRowColors(True)
        self.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)  # On the left.
        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._menu)
        self.doubleClicked.connect(lambda index: self._open(self.commit_at(index)))

    def updateGeometries(self):  # pylint: disable=invalid-name
        """Also announce page-step changes, which come without a range change."""
        super().updateGeometries()
        self.geometry_updated.emit()

    def commit_at(self, index):
        """The Commit shown on ``index``'s row, or None."""
        return index.siblingAtColumn(0).data(COMMIT_ROLE) if index.isValid() else None

    def current_commit(self):
        """The commit on the current row, or None."""
        return self.commit_at(self.currentIndex())

    def _open(self, commit):
        if commit is not None:
            self.open_requested.emit(commit)

    @staticmethod
    def copy(text):
        """Put ``text`` on the clipboard."""
        QGuiApplication.clipboard().setText(text)

    def keyPressEvent(self, event):  # pylint: disable=invalid-name
        """Enter opens the commit; Ctrl+C copies its full SHA."""
        commit = self.current_commit()
        if commit is not None and event.key() in (Qt.Key.Key_Return, Qt.Key.Key_Enter):
            self._open(commit)
            return
        if commit is not None and event.matches(QKeySequence.StandardKey.Copy):
            self.copy(commit.sha)
            return
        super().keyPressEvent(event)

    def menu_for(self, commit):
        """The context menu for ``commit``."""
        menu = QMenu(self)
        menu.addAction("Copy SHA", lambda: self.copy(commit.sha))
        menu.addAction("Copy short SHA", lambda: self.copy(commit.short))
        menu.addAction("Copy subject", lambda: self.copy(commit.subject))
        menu.addSeparator()
        menu.addAction("Open in browser", lambda: self._open(commit))
        return menu

    def _menu(self, position):
        commit = self.commit_at(self.indexAt(position))
        if commit is not None:
            self.menu_for(commit).popup(self.viewport().mapToGlobal(position))


# pylint: disable-next=too-many-instance-attributes
class SourcePanel(QFrame):
    """One source: header, then its commits with the scrollbar on the left (PRD L3-L5)."""

    changed = Signal()

    def __init__(self, source, label, fetch, run_task, clock=time.time):
        super().__init__()
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self.source, self.label = source, label
        self._fetch, self._run_task, self._clock = fetch, run_task, clock
        self.ref, self.count = "", commits.DEFAULT_COUNT
        self.error = ""
        self.result = None
        self.loading = False
        self._inflight = None
        self._pending_refresh = False
        self._create_widgets()
        self._layout()
        self.show_message(commits.EMPTY_HINT)

    def _create_widgets(self):
        self.title = QLabel()
        bold = QFont(self.title.font())
        bold.setBold(True)
        self.title.setFont(bold)
        self.badge = QLabel()
        self.badge.setObjectName("originBadge")  # A pill drawn by the theme style sheet.
        self.repository = QLabel(openExternalLinks=True)
        self.repository.setTextInteractionFlags(Qt.TextInteractionFlag.TextBrowserInteraction)
        self.reload = QToolButton(text="⟳", autoRaise=True)
        self.reload.setToolTip("Reload, bypassing the cache")
        self.reload.clicked.connect(lambda: self.load(self.ref, self.count, refresh=True))
        self.newest = QLabel()
        self.newest.setFont(bold)
        self.shown = QLabel()
        self.progress = QProgressBar(maximumHeight=3, textVisible=False)
        self.progress.setRange(0, 0)  # Indeterminate.
        self.progress.hide()
        self.message = QLabel(wordWrap=True)
        self.message.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.model = QStandardItemModel(0, len(COLUMNS))
        self.model.setHorizontalHeaderLabels(list(COLUMNS))
        self.proxy = QSortFilterProxyModel()
        self.proxy.setSourceModel(self.model)
        self.proxy.setFilterKeyColumn(-1)
        self.proxy.setFilterCaseSensitivity(Qt.CaseSensitivity.CaseInsensitive)
        self.view = CommitView()
        self.view.setModel(self.proxy)
        self.view.open_requested.connect(self.open_commit)
        header = self.view.header()
        header.setStretchLastSection(False)
        for column, mode in enumerate((QHeaderView.ResizeMode.ResizeToContents,
                                       QHeaderView.ResizeMode.ResizeToContents,
                                       QHeaderView.ResizeMode.Stretch,
                                       QHeaderView.ResizeMode.ResizeToContents)):
            header.setSectionResizeMode(column, mode)
        self.scrollbar = QScrollBar(Qt.Orientation.Vertical)
        inner = self.view.verticalScrollBar()
        inner.rangeChanged.connect(self._sync_range)
        self.view.geometry_updated.connect(self._sync_page)
        # setValue emits only on change, so the two bars cannot loop.
        inner.valueChanged.connect(self.scrollbar.setValue)
        self.scrollbar.valueChanged.connect(inner.setValue)
        self._sync_range(inner.minimum(), inner.maximum())

    def _layout(self):
        identity = QHBoxLayout()
        identity.setSpacing(8)
        for widget in (self.title, self.badge, self.repository):
            identity.addWidget(widget)
        identity.addStretch(1)
        identity.addWidget(self.reload)
        summary = QHBoxLayout()
        summary.addWidget(self.newest)
        summary.addStretch(1)
        summary.addWidget(self.shown)
        body = QHBoxLayout()
        body.setSpacing(0)
        body.addWidget(self.scrollbar)
        body.addWidget(self.view, 1)
        column = QVBoxLayout(self)
        column.setContentsMargins(6, 4, 6, 4)
        column.setSpacing(2)
        column.addLayout(identity)
        column.addLayout(summary)
        column.addWidget(self.progress)
        column.addWidget(self.message)
        column.addLayout(body, 1)
        # About four rows stay visible however the splitter is dragged (PRD L2).
        self.view.setMinimumHeight(self.view.fontMetrics().height() * 6)

    def _sync_page(self):
        inner = self.view.verticalScrollBar()
        self._sync_range(inner.minimum(), inner.maximum())

    def _sync_range(self, minimum, maximum):
        inner = self.view.verticalScrollBar()
        self.scrollbar.setRange(minimum, maximum)
        self.scrollbar.setPageStep(inner.pageStep())
        self.scrollbar.setSingleStep(inner.singleStep())
        self.scrollbar.setEnabled(maximum > minimum)

    # Header --------------------------------------------------------------

    def show_identity(self, ref):
        """Name the ref, its origin and repository from local data only (PRD L4)."""
        self.title.setText(f"{self.label} · {ref}" if ref else self.label)
        if commits.check_ref(ref)[0]:
            self.badge.hide()
            self.repository.clear()
            return
        origin, repository = commits.repository_for(self.source, ref)
        self.badge.setText(origin)
        self.badge.setToolTip("Original repository" if origin == "original"
                              else "Maintainer's fork (dated snapshots)")
        self.badge.show()
        self.repository.setText(f'<a href="{html.escape(commits.web_url(repository))}">'
                                f"{html.escape(commits.repository_label(repository))}</a>")

    def show_message(self, text, error=False):
        """Show a hint (muted) or an error (theme error colour) above the rows."""
        self.message.setText(text)
        self.message.setVisible(bool(text))
        palette = self.message.palette()
        palette.setColor(QPalette.ColorRole.WindowText, muted_color(QPalette.ColorRole.Window))
        self.message.setPalette(palette)
        # The theme style sheet colours QLabel[severity="error"] (ADR-0005).
        self.message.setProperty("severity", "error" if error else "")
        self.message.style().unpolish(self.message)
        self.message.style().polish(self.message)
        self._set_error(text if error else "")

    def _set_error(self, error):
        if error != self.error:
            self.error = error
            self.changed.emit()

    def _clear_rows(self):
        self.model.removeRows(0, self.model.rowCount())
        self.result = None
        self.newest.clear()
        self.shown.clear()

    # Loading (PRD B1-B5) -------------------------------------------------

    def load(self, ref, count, refresh=False):
        """Show ``ref``'s newest ``count`` commits; one fetch at a time, latest wins."""
        self.ref, self.count = ref.strip(), count
        self.show_identity(self.ref)
        message, is_error = commits.check_ref(self.ref)
        if message:
            self._pending_refresh = False
            self._clear_rows()
            self.show_message(message, error=is_error)
            return
        self._pending_refresh = self._pending_refresh or refresh
        if self._inflight is None:
            self._start()

    def _start(self):
        key, refresh = (self.ref, self.count), self._pending_refresh
        self._pending_refresh = False
        self._inflight = key
        self._set_loading(True)
        source, ref, count = self.source, *key
        self._run_task(lambda: self._fetch(source, ref, count, refresh),
                       lambda result: self._finished(key, result, ""),
                       lambda message: self._finished(key, None, message))

    def _set_loading(self, loading):
        self.loading = loading
        self.progress.setVisible(loading)
        self.view.setEnabled(not loading)  # Old rows are greyed meanwhile.
        self.reload.setEnabled(not loading)
        if loading and self.result is None:
            self.show_message("Loading…")

    def _finished(self, key, result, error):
        self._inflight = None
        current = (self.ref, self.count)
        if commits.check_ref(self.ref)[0]:  # The field became empty or invalid meanwhile.
            self._set_loading(False)
            return
        if key != current or self._pending_refresh:
            self._start()  # The answer is for an older selection: drop it.
            return
        self._set_loading(False)
        if error:
            self._clear_rows()
            self.show_message(error, error=True)
        else:
            self.show_result(result)

    def show_result(self, result):
        """Fill the rows and the summary from a commits.CommitList."""
        self._clear_rows()
        self.result = result
        newest = result.newest
        for commit in result.commits:
            items = [QStandardItem(value) for value in (
                commits.local_time(commit.committed), commit.short, commit.subject,
                commit.author)]
            items[0].setData(commit, COMMIT_ROLE)
            items[1].setFont(QFontDatabase.systemFont(QFontDatabase.SystemFont.FixedFont))
            for item in items:
                item.setToolTip(tooltip(commit))
                item.setEditable(False)
            self.model.appendRow(items)
        self.restyle()
        self.newest.setText(commits.newest_text(result, self._clock())
                            + (f" · @{newest.short}" if newest else ""))
        self.shown.setText(f"{len(result.commits)} shown")
        self.show_message(result.offline, error=bool(result.offline))

    def restyle(self):
        """Bold the newest commit and mute merges with the active theme (PRD L5, N2)."""
        newest = self.result.newest if self.result else None
        grey = QBrush(muted_color())
        for row in range(self.model.rowCount()):
            commit = self.model.item(row, 0).data(COMMIT_ROLE)
            for column in range(len(COLUMNS)):
                item = self.model.item(row, column)
                font = item.font()
                font.setBold(commit is newest)
                item.setFont(font)
                # No foreground data means the palette's text colour; an empty
                # QBrush would paint black text instead.
                item.setData(grey if commit.merge else None, Qt.ItemDataRole.ForegroundRole)
        self.show_message(self.message.text(), error=bool(self.error))

    def open_commit(self, commit):
        """Open the commit's web page (PRD B7)."""
        if self.result is not None:
            QDesktopServices.openUrl(QUrl(commits.commit_url(self.result.repository,
                                                             commit.sha)))

    def set_filter(self, text):
        """Show only rows whose date, SHA, subject or author contains ``text``."""
        self.proxy.setFilterFixedString(text)


# pylint: disable-next=too-many-instance-attributes
class SourcesTab(QWidget):
    """Three stacked panels, a count selector and a filter (PRD L1-L6, B1-B8)."""

    title_changed = Signal(str)

    def __init__(self, fetch, run_task, clock=time.time):
        super().__init__()
        self.count_box = QComboBox()
        for count in commits.COUNTS:
            self.count_box.addItem(str(count), count)
        self.filter = QLineEdit(placeholderText="Filter by subject, author or SHA",
                                clearButtonEnabled=True)
        self.note = QLabel(TOOLCHAIN_NOTE, wordWrap=True)
        self.note.hide()
        self.panels = {source: SourcePanel(source, label, fetch, run_task, clock)
                       for source, label in SOURCES}
        self.splitter = QSplitter(Qt.Orientation.Vertical)
        self.splitter.setChildrenCollapsible(False)
        for index, panel in enumerate(self.panels.values()):
            self.splitter.addWidget(panel)
            self.splitter.setStretchFactor(index, 1)
            panel.changed.connect(self._update_title)
        self.refs = dict.fromkeys(self.panels, "")
        self.stale = set()
        self.enabled = True
        self.timers = {}
        for source in self.panels:
            timer = QTimer(self, singleShot=True, interval=DEBOUNCE_MS)
            timer.timeout.connect(lambda s=source: self.request(s))
            self.timers[source] = timer
        self._layout()
        self.count_box.currentIndexChanged.connect(lambda _index: self.reload_all())
        self.filter.textChanged.connect(self._apply_filter)

    def _layout(self):
        controls = QHBoxLayout()
        controls.addWidget(QLabel("Show"))
        controls.addWidget(self.count_box)
        controls.addWidget(QLabel("commits"))
        controls.addSpacing(12)
        controls.addWidget(self.filter, 1)
        column = QVBoxLayout(self)
        column.addLayout(controls)
        column.addWidget(self.note)
        column.addWidget(self.splitter, 1)

    def count(self):
        """How many commits each panel lists."""
        return self.count_box.currentData()

    def set_count(self, count):
        """Select ``count`` without reloading (restoring preferences)."""
        index = self.count_box.findData(count)
        self.count_box.blockSignals(True)
        self.count_box.setCurrentIndex(max(0, index))
        self.count_box.blockSignals(False)

    def set_ref(self, source, ref, immediate=False):
        """Note a new ref for ``source``; load it now or after typing pauses (PRD B1)."""
        self.refs[source] = ref.strip()
        if not self.enabled:
            return
        self.panels[source].show_identity(self.refs[source])
        self.timers[source].stop()
        if immediate:
            self.request(source)
        else:
            self.timers[source].start()

    def request(self, source, refresh=False):
        """Load ``source`` now if the tab is visible, else when it is shown (PRD B2)."""
        self.timers[source].stop()
        if not self.enabled:
            return
        if not self.isVisible():
            self.stale.add(source)
            return
        self.stale.discard(source)
        self.panels[source].load(self.refs[source], self.count(), refresh)

    def reload_all(self, refresh=False):
        """Load every panel; ``refresh`` bypasses the cache (PRD B6)."""
        for source in self.panels:
            self.request(source, refresh)

    def set_enabled(self, enabled):
        """Commit lists only apply to kos-image builds (PRD B8)."""
        if enabled == self.enabled:
            return
        self.enabled = enabled
        self.note.setVisible(not enabled)
        self.splitter.setVisible(enabled)
        if enabled:
            for source, ref in self.refs.items():
                self.panels[source].show_identity(ref)
            self.reload_all()
        else:
            for timer in self.timers.values():
                timer.stop()
        self._update_title()

    def showEvent(self, event):  # pylint: disable=invalid-name
        """Load the panels whose ref changed while the tab was hidden."""
        super().showEvent(event)
        for source in sorted(self.stale):
            self.request(source)

    def restyle(self):
        """Re-apply theme colours after a theme change."""
        for panel in self.panels.values():
            panel.restyle()

    def _apply_filter(self, text):
        for panel in self.panels.values():
            panel.set_filter(text)

    def title(self):
        """``Sources``, with ⚠ when a panel shows an error (PRD L1)."""
        failed = self.enabled and any(panel.error for panel in self.panels.values())
        return f"{TITLE} ⚠" if failed else TITLE

    def _update_title(self):
        self.title_changed.emit(self.title())
