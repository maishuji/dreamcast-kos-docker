"""Toolkit-neutral build session for the desktop app: one build at a time.

Wraps :class:`dcdocker.jobs.JobManager` with incremental log polling, the
texts used by notifications and *Copy error*, and the diagnostics log file
(PRD F4, F8, F10, F11, N3). Nothing here imports Qt.
"""

from dataclasses import dataclass
import logging
from logging.handlers import RotatingFileHandler
import os
from pathlib import Path

from dcdocker import jobs
from dcdocker.desktop import controller


LOGGER = logging.getLogger("dcdocker.desktop")
TERMINAL_STATES = jobs.TERMINAL_STATES
STATE_LABELS = {
    "created": "Starting",
    "running": "Running",
    "cancelling": "Cancelling",
    "succeeded": "Succeeded",
    "failed": "Failed",
    "cancelled": "Cancelled",
}


@dataclass(frozen=True)
class Update:
    """What changed since the previous poll."""

    snapshot: dict
    lines: list
    skipped: int
    finished: bool


class BuildSession:
    """Start, follow and cancel the current build."""

    def __init__(self, manager=None):
        self.manager = manager or jobs.JobManager()
        self.job_id = None
        self._next_line = 0
        self._finished = True

    @property
    def active(self):
        """True while the current build has not reached a final state."""
        return self.job_id is not None and not self._finished

    def start(self, state):
        """Start a build of ``state``; raises ServiceInputError or JobError."""
        snapshot = self.manager.start(controller.payload(state))
        self.job_id = snapshot["job_id"]
        self._next_line = 0
        self._finished = False
        LOGGER.info("build %s started: %s", self.job_id, snapshot["image"])
        return snapshot

    def poll(self):
        """Return new log lines and the current state, or None without a build."""
        if self.job_id is None:
            return None
        snapshot = self.manager.get(self.job_id, since=self._next_line)
        skipped = max(0, snapshot["log_start"] - self._next_line)
        self._next_line = snapshot["log_end"]
        finished = snapshot["state"] in TERMINAL_STATES and not self._finished
        if finished:
            self._finished = True
            LOGGER.info("build %s %s (exit code %s, log %s)", self.job_id,
                        snapshot["state"], snapshot["exit_code"], snapshot["log_path"])
        return Update(snapshot, snapshot["logs"], skipped, finished)

    def cancel(self):
        """Ask the current build to stop."""
        if self.active:
            LOGGER.info("build %s cancel requested", self.job_id)
            self.manager.cancel(self.job_id)

    def history(self, limit=50):
        """Return finished builds, newest first."""
        return self.manager.history(limit)

    def shutdown(self, timeout=15):
        """Cancel the active build and wait; return False if it did not stop."""
        stopped = self.manager.shutdown(timeout)
        LOGGER.info("shutdown %s", "complete" if stopped else "timed out")
        return stopped


def notification(snapshot):
    """Return ``(title, body, is_failure)`` for a finished build (PRD F8)."""
    state = snapshot["state"]
    image = snapshot["image"]
    if state == "succeeded":
        return "Build succeeded", image, False
    if state == "cancelled":
        return "Build cancelled", image, False
    summary = snapshot.get("summary") or {}
    headline = summary.get("headline") or snapshot.get("error") or "See the build log."
    return "Build failed", f"{image}\n{headline}", True


def failure_report(snapshot):
    """Return the text copied by *Copy error* (PRD F10)."""
    summary = snapshot.get("summary") or {}
    lines = [f"dcdocker build failed: {snapshot['image']}"]
    if summary.get("step"):
        lines.append(f"Failing step: {summary['step']}")
    if summary.get("exit_code") is not None:
        lines.append(f"Exit code: {summary['exit_code']}")
    if summary.get("headline"):
        lines.append(f"Error: {summary['headline']}")
    excerpt = summary.get("excerpt") or summary.get("tail") or []
    if excerpt:
        lines += ["", *excerpt]
    if snapshot.get("log_path"):
        lines += ["", f"Full log: {snapshot['log_path']}"]
    return "\n".join(lines) + "\n"


def format_duration(seconds):
    """Return ``1 h 02 min``, ``3 min 05 s`` or ``12 s``."""
    if seconds is None:
        return ""
    seconds = int(round(seconds))
    hours, rest = divmod(seconds, 3600)
    minutes, seconds = divmod(rest, 60)
    if hours:
        return f"{hours} h {minutes:02d} min"
    if minutes:
        return f"{minutes} min {seconds:02d} s"
    return f"{seconds} s"


def format_elapsed(seconds):
    """Return a running clock: ``m:ss``, or ``h:mm:ss`` after an hour (PRD U3)."""
    seconds = max(0, int(seconds))
    hours, rest = divmod(seconds, 3600)
    minutes, seconds = divmod(rest, 60)
    return f"{hours}:{minutes:02d}:{seconds:02d}" if hours else f"{minutes}:{seconds:02d}"


def diagnostics_path():
    """Return ``$XDG_STATE_HOME/dcdocker/desktop.log`` (default ``~/.local/state``)."""
    state = os.environ.get("XDG_STATE_HOME", "")
    if not os.path.isabs(state):
        state = str(Path.home() / ".local" / "state")
    return Path(state) / "dcdocker" / "desktop.log"


def setup_logging(path=None):
    """Send desktop diagnostics to a rotating file (ADR-0002); return its path."""
    path = diagnostics_path() if path is None else Path(path)
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        handler = RotatingFileHandler(path, maxBytes=1024 * 1024, backupCount=3,
                                      encoding="utf-8")
    except OSError:
        return None
    handler.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    LOGGER.addHandler(handler)
    LOGGER.setLevel(logging.INFO)
    return path
