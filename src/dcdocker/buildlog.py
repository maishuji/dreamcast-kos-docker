"""Build log files, failure summaries and build history (ADR-0004)."""

from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timezone
from importlib import metadata
import json
import os
from pathlib import Path
import re
import threading
from typing import TextIO


MAX_LOG_FILES = 50
MAX_LOG_BYTES = 200 * 1024 * 1024
MAX_HISTORY_RECORDS = 200
EXCERPT_LINES = 40
CONTEXT_LINES = 3
TAIL_LINES = 20
HISTORY_FILE = "history.jsonl"

STEP = re.compile(r"^#(\d+) \[")
STEP_ERROR = re.compile(r"^#(\d+) ERROR\b")
# Case-sensitive on purpose: compiler output is full of lower-case "error"
# words (strerror, -Werror, "0 errors") that are not failures.
ERROR_LINE = re.compile(
    r"^(#\d+ )?ERROR\b|\b[Ee]rror:|^fatal:|make(\[\d+\])?: \*\*\*|failed to solve"
)


def default_directory():
    """Return ``$XDG_STATE_HOME/dcdocker/builds`` (default ``~/.local/state``)."""
    state = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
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
        self._skipped = False

    def feed(self, line):
        """Record one output line."""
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
        if ERROR_LINE.search(line):
            if self._headline is None:
                self._headline = line.strip()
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
        """Return the failure summary of everything fed so far."""
        headline = self._headline or (str(error) if error else None)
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
            temporary = path.with_suffix(".tmp")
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


def prune(directory, keep=(), max_files=MAX_LOG_FILES, max_bytes=MAX_LOG_BYTES):
    """Delete the oldest logs beyond the count and size limits, except ``keep``."""
    keep = {Path(path).resolve() for path in keep if path}
    try:
        logs = sorted(Path(directory).glob("*.log"), reverse=True)
    except OSError:
        return []
    removed, total = [], 0
    for index, path in enumerate(logs):
        try:
            size = path.stat().st_size
        except OSError:
            continue
        total += size
        if path.resolve() in keep:
            continue
        if index >= max_files or total > max_bytes:
            try:
                path.unlink()
                removed.append(path)
            except OSError:
                pass
    return removed
