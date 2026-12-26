"""Build log files, failure summaries and build history (ADR-0004)."""

from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from importlib import metadata
import json
import os
from pathlib import Path
import re
import stat
import threading
import time
from typing import TextIO


MAX_LOG_FILES = 50
MAX_LOG_BYTES = 200 * 1024 * 1024
MAX_HISTORY_RECORDS = 200
EXCERPT_LINES = 40
CONTEXT_LINES = 3
TAIL_LINES = 20
HISTORY_FILE = "history.jsonl"
LOG_FIELD = re.compile(r"^# ([^:\n]+): (.*)$")
FIELD_BYTES = 64 * 1024
FOOTER_BYTES = 1024 * 1024
VIEW_BYTES = 4 * 1024 * 1024

STEP = re.compile(r"^#(\d+) \[")
STEP_ERROR = re.compile(r"^#(\d+) ERROR\b")
# Plain BuildKit prefixes command output with "#<step> <seconds> ".
STEP_OUTPUT = re.compile(r"^#(\d+) \d+\.\d+ ")
PROTECT_RECENT_SECONDS = 3600
# Case-sensitive on purpose: compiler output is full of lower-case "error"
# words (strerror, -Werror, "0 errors") that are not failures.
ERROR_LINE = re.compile(
    r"^(#\d+ )?ERROR\b|\b[Ee]rror:|^fatal:|make(\[\d+\])?: \*\*\*|failed to solve"
)


def default_directory():
    """Return ``$XDG_STATE_HOME/dcdocker/builds`` (default ``~/.local/state``).

    A relative ``XDG_STATE_HOME`` is ignored, as the XDG specification requires.
    """
    state = os.environ.get("XDG_STATE_HOME", "")
    if not os.path.isabs(state):
        state = str(Path.home() / ".local" / "state")
    return Path(state) / "dcdocker" / "builds"


def package_version():
    """Return the installed dcdocker version, or ``unknown`` from a bare checkout."""
    try:
        return metadata.version("dreamcast-kos-docker")
    except metadata.PackageNotFoundError:
        return "unknown"


def _slug(text):
    return re.sub(r"[^A-Za-z0-9._-]+", "_", text).strip("_")[:80] or "build"


class FailureTracker:  # pylint: disable=too-many-instance-attributes
    """Follow build output and keep what a failure summary needs, in bounded memory."""

    def __init__(self):
        self._steps = {}
        self._last_step = None
        self._failed_step = None
        self._before = deque(maxlen=CONTEXT_LINES)
        self._after = 0
        self._excerpt = deque(maxlen=EXCERPT_LINES)
        self._tail = deque(maxlen=TAIL_LINES)
        self._headline = None
        self._step_headlines = {}
        self._failed_number = None
        self._step_error_line = None
        self._skipped = False
        self._lock = threading.Lock()

    def feed(self, line):
        """Record one output line; safe to call from several threads."""
        with self._lock:
            self._feed(line)

    def _feed(self, line):
        self._tail.append(line)
        step = STEP.match(line)
        if step:
            self._steps[step.group(1)] = line
            self._last_step = line
            if len(self._steps) > 500:
                self._steps.pop(next(iter(self._steps)))
        failed = STEP_ERROR.match(line)
        if failed and self._failed_step is None:
            self._failed_step = self._steps.get(failed.group(1))
            self._failed_number = failed.group(1)
            self._step_error_line = line.strip()
        output = STEP_OUTPUT.match(line)
        text = line[output.end():] if output else line
        if ERROR_LINE.search(text):
            if self._headline is None:
                self._headline = text.strip()
            if output and output.group(1) not in self._step_headlines:
                self._step_headlines[output.group(1)] = text.strip()
                if len(self._step_headlines) > 500:
                    self._step_headlines.pop(next(iter(self._step_headlines)))
            if self._excerpt and self._skipped:
                self._excerpt.append("...")
            self._excerpt.extend(self._before)
            self._before.clear()
            self._skipped = False
            self._excerpt.append(line)
            self._after = CONTEXT_LINES
        elif self._after:
            self._excerpt.append(line)
            self._after -= 1
        else:
            if len(self._before) == self._before.maxlen:
                self._skipped = True
            self._before.append(line)

    def summary(self, exit_code=None, error=None):
        """Return the failure summary of everything fed so far.

        The headline prefers the first error printed by the failing BuildKit
        step, then that step's ERROR line, so an earlier harmless error line
        in another step does not hide the real failure.
        """
        with self._lock:
            return self._summary(exit_code, error)

    def _summary(self, exit_code, error):
        headline = (self._step_headlines.get(self._failed_number)
                    or self._step_error_line or self._headline
                    or (str(error) if error else None))
        if headline is None and self._tail:
            headline = self._tail[-1]
        return {
            "exit_code": exit_code,
            "step": self._failed_step or self._last_step,
            "headline": headline,
            "excerpt": list(self._excerpt),
            "tail": list(self._tail),
            "error": str(error) if error else None,
        }


@dataclass
class BuildLog:
    """One build's complete log file; writing never interrupts the build."""

    path: Path | None
    error: str | None = None
    _file: TextIO | None = field(default=None, repr=False)
    _lock: threading.Lock = field(default_factory=threading.Lock, repr=False)

    @classmethod
    def create(cls, directory, build_type, image, header):
        """Open a new log under ``directory``; return a disabled log on failure."""
        stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
        path = Path(directory) / f"{stamp}-{_slug(build_type)}-{_slug(image)}.log"
        try:
            Path(directory).mkdir(parents=True, exist_ok=True)
            handle = path.open("x", encoding="utf-8", errors="replace")
        except OSError as error:
            return cls(None, f"Cannot write the build log: {error}")
        log = cls(path, _file=handle)
        for key, value in header.items():
            log.write(f"# {key}: {value}")
        log.write("")
        return log

    def write(self, line):
        """Append one line and flush it, so the file is useful while running."""
        with self._lock:
            if self._file is None:
                return
            try:
                self._file.write(line + "\n")
                self._file.flush()
            except OSError as error:
                self.error = f"Cannot write the build log: {error}"
                self._close()

    def close(self, footer):
        """Write the footer and close the file."""
        self.write("")
        for key, value in footer.items():
            self.write(f"# {key}: {value}")
        with self._lock:
            self._close()

    def _close(self):
        if self._file is not None:
            try:
                self._file.close()
            except OSError:
                pass
            self._file = None


def footer_lines(record, summary):
    """Return the footer fields of a finished build."""
    footer = {"result": record["state"], "exit code": record.get("exit_code"),
              "duration seconds": record.get("duration")}
    if summary:
        footer["failing step"] = summary.get("step")
        footer["headline"] = summary.get("headline")
        for number, line in enumerate(summary.get("excerpt") or (), start=1):
            footer[f"excerpt {number:02d}"] = line
    return footer


def append_history(directory, record):
    """Append one finished build to ``history.jsonl``; trim old records."""
    path = Path(directory) / HISTORY_FILE
    line = json.dumps(record, sort_keys=True) + "\n"
    try:
        Path(directory).mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as handle:
            handle.write(line)
        records = read_history(directory, limit=None)
        if len(records) > 2 * MAX_HISTORY_RECORDS:
            keep = records[:MAX_HISTORY_RECORDS]
            # Trimming is not atomic across processes: a record appended by
            # another dcdocker process during this rewrite can be lost.
            temporary = path.with_name(f"{HISTORY_FILE}.{os.getpid()}.tmp")
            temporary.write_text("".join(json.dumps(item, sort_keys=True) + "\n"
                                         for item in reversed(keep)), encoding="utf-8")
            temporary.replace(path)
    except OSError:
        return False
    return True


def read_history(directory, limit=MAX_HISTORY_RECORDS):
    """Return finished builds, newest first; corrupt lines are skipped."""
    path = Path(directory) / HISTORY_FILE
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError:
        return []
    records = []
    for line in reversed(lines):
        try:
            record = json.loads(line)
        except json.JSONDecodeError:
            continue
        if isinstance(record, dict):
            records.append(record)
        if limit is not None and len(records) >= limit:
            break
    return records


def prune(directory, keep=(), max_files=MAX_LOG_FILES, max_bytes=MAX_LOG_BYTES,
          now=None):
    """Delete the oldest logs beyond the count and size limits.

    Never deletes ``keep`` or a log modified in the last hour, which may belong
    to a build running in another dcdocker process.
    """
    now = time.time() if now is None else now
    keep = {Path(path).resolve() for path in keep if path}
    try:
        logs = sorted(Path(directory).glob("*.log"), reverse=True)
    except OSError:
        return []
    removed, total = [], 0
    for index, path in enumerate(logs):
        try:
            status = path.stat()
            size, modified = status.st_size, status.st_mtime
        except OSError:
            continue
        total += size
        if path.resolve() in keep or now - modified < PROTECT_RECENT_SECONDS:
            continue
        if index >= max_files or total > max_bytes:
            try:
                path.unlink()
                removed.append(path)
            except OSError:
                pass
    return removed


def _open_regular(path):
    """Open a regular file for reading; raise OSError for anything else.

    ``history.jsonl`` is user-writable: a FIFO or device as a log path must
    not block the UI thread, so the file is opened without blocking first.
    """
    if not stat.S_ISREG(os.stat(path).st_mode):
        raise OSError(f"Not a regular file: {path}")
    # Windows has no O_NONBLOCK or O_NOCTTY; the stat check above still applies.
    flags = os.O_RDONLY | sum(getattr(os, name, 0) for name in (
        "O_NONBLOCK", "O_NOCTTY", "O_CLOEXEC", "O_BINARY"))
    descriptor = os.open(path, flags)
    try:
        if not stat.S_ISREG(os.fstat(descriptor).st_mode):
            raise OSError(f"Not a regular file: {path}")
        return os.fdopen(descriptor, "rb")
    except BaseException:
        os.close(descriptor)
        raise


def _read_ends(path, chunk, tail_chunk):
    """Return ``(head, tail, size)`` bytes of a file; raise OSError."""
    with _open_regular(path) as handle:
        head = handle.read(chunk)
        size = handle.seek(0, os.SEEK_END)
        handle.seek(max(0, size - tail_chunk))
        tail = handle.read(tail_chunk)
    return head, tail, size


def _field_block(lines):
    fields = {}
    for line in lines:
        match = LOG_FIELD.match(line)
        if match:
            fields[match.group(1)] = match.group(2)
    return fields


def read_log_fields(path, chunk=FIELD_BYTES, footer_chunk=FOOTER_BYTES):
    """Return the ``(header, footer)`` fields of a build log, or None if unreadable.

    The header is the ``# key: value`` block before the first blank line.
    The footer is the block a finished build appends after a blank line; a
    log of a build that never finished has an empty footer. The end of the
    file is read again, up to ``footer_chunk``, when a long footer does not
    fit in ``chunk``.
    """
    try:
        head, tail, size = _read_ends(path, chunk, chunk)
    except (OSError, TypeError, ValueError):
        return None
    header = _header_fields(head, chunk, size)
    footer, complete = _footer_fields(tail, chunk, size)
    if not complete and size > chunk and footer_chunk > chunk:
        try:
            _head, tail, size = _read_ends(path, 0, footer_chunk)
        except (OSError, TypeError, ValueError):
            return header, footer
        footer, _complete = _footer_fields(tail, footer_chunk, size)
    return header, footer


def _header_fields(head, chunk, size):
    head_lines = head.decode("utf-8", "replace").split("\n")
    if len(head) == chunk and size > chunk:
        head_lines.pop()  # The last line may be cut.
    header_lines = []
    for line in head_lines:
        if not line:
            break
        header_lines.append(line)
    return _field_block(header_lines)


def _footer_fields(tail, chunk, size):
    """Return ``(footer, complete)``; complete is False when the block may be cut."""
    tail_lines = tail.decode("utf-8", "replace").split("\n")
    if size > chunk:
        tail_lines.pop(0)  # The first line may be cut.
    while tail_lines and not tail_lines[-1]:
        tail_lines.pop()
    start = len(tail_lines)
    while start and LOG_FIELD.match(tail_lines[start - 1]):
        start -= 1
    if start < len(tail_lines) and start and not tail_lines[start - 1]:
        return _field_block(tail_lines[start:]), True
    return {}, start > 0 or start == len(tail_lines)


def read_log_tail(path, max_lines, max_bytes=VIEW_BYTES):
    """Return ``(lines, skipped)``: the end of a log for display; raise OSError.

    ``skipped`` is True when earlier lines were left out.
    """
    with _open_regular(path) as handle:
        size = handle.seek(0, os.SEEK_END)
        handle.seek(max(0, size - max_bytes))
        data = handle.read(max_bytes)
    lines = data.decode("utf-8", "replace").splitlines()
    skipped = size > max_bytes
    if skipped and lines:
        lines.pop(0)  # The first line may be cut.
    if len(lines) > max_lines:
        lines = lines[-max_lines:]
        skipped = True
    return lines, skipped
