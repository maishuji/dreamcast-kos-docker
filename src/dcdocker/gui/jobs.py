"""In-memory GUI build jobs with streamed output and cancellation."""

from contextlib import redirect_stdout
from dataclasses import dataclass, field
from io import TextIOBase
import threading
import time
import uuid

from dcdocker import builds, docker, service


MAX_LOG_LINES = 2000
MAX_LOG_LINE_LENGTH = 16 * 1024
TERMINAL_STATES = frozenset(("succeeded", "failed", "cancelled"))


class JobError(ValueError):
    """A client-visible job request or state error."""


class JobNotFound(JobError):
    """The requested job does not exist in this GUI process."""


@dataclass
class _Job:  # pylint: disable=too-many-instance-attributes
    job_id: str
    image: str
    command: tuple[str, ...]
    state: str = "created"
    logs: list[str] = field(default_factory=list)
    error: str | None = None
    started_at: float | None = None
    finished_at: float | None = None
    cancel_requested: bool = False
    cancel_event: threading.Event = field(default_factory=threading.Event)
    lock: threading.Lock = field(default_factory=threading.Lock)

    def append_log(self, line):
        """Append bounded, text-only output from Docker or the build orchestration."""
        value = str(line).rstrip("\r\n")
        if not value:
            return
        value = value[:MAX_LOG_LINE_LENGTH]
        with self.lock:
            self.logs.append(value)
            if len(self.logs) > MAX_LOG_LINES:
                del self.logs[:-MAX_LOG_LINES]

    def set_state(self, state, error=None):
        """Update lifecycle state and timestamps atomically."""
        with self.lock:
            self.state = state
            self.error = error
            if state == "running":
                self.started_at = time.time()
            if state in TERMINAL_STATES:
                self.finished_at = time.time()

    def snapshot(self):
        """Return a JSON-safe copy of the current job state."""
        with self.lock:
            return {
                "job_id": self.job_id,
                "state": self.state,
                "image": self.image,
                "command": list(self.command),
                "logs": list(self.logs),
                "error": self.error,
                "started_at": self.started_at,
                "finished_at": self.finished_at,
                "cancel_requested": self.cancel_requested,
            }


class _JobOutput(TextIOBase):
    """Text stream adapter for build functions that still use print()."""

    def __init__(self, job):
        super().__init__()
        self.job = job

    def write(self, text):
        for line in text.splitlines():
            self.job.append_log(line)
        return len(text)

    def flush(self):
        return None


class JobManager:
    """Own at most one active build while retaining completed job summaries."""

    def __init__(self):
        self._jobs = {}
        self._active = None
        self._lock = threading.Lock()

    def start(self, payload):
        """Validate and start a toolchain job without blocking the HTTP request."""
        if not isinstance(payload, dict) or payload.get("build_type") != "dc-chain":
            raise JobError("Only dc-chain jobs are available in this milestone")
        plan = service.plan_build(payload)
        spec, kos_path, kos_ref = service.toolchain_inputs(payload)
        with self._lock:
            if self._active is not None:
                active = self._jobs[self._active]
                if active.state not in TERMINAL_STATES:
                    raise JobError("Another build is already running")
            job = _Job(
                uuid.uuid4().hex,
                plan["plan"]["image"],
                tuple(plan["plan"]["command"]),
            )
            self._jobs[job.job_id] = job
            self._active = job.job_id
        thread = threading.Thread(
            target=self._run_toolchain,
            args=(job, spec, kos_path, kos_ref),
            daemon=True,
        )
        thread.start()
        return job.snapshot()

    def get(self, job_id):
        """Return a job snapshot or a stable not-found error."""
        with self._lock:
            job = self._jobs.get(job_id)
        if job is None:
            raise JobNotFound(f"Unknown job: {job_id}")
        return job.snapshot()

    def cancel(self, job_id):
        """Request cancellation; the worker performs process cleanup."""
        with self._lock:
            job = self._jobs.get(job_id)
        if job is None:
            raise JobNotFound(f"Unknown job: {job_id}")
        with job.lock:
            terminal = job.state in TERMINAL_STATES
            if not terminal:
                job.cancel_requested = True
                job.state = "cancelling"
                job.cancel_event.set()
        return job.snapshot()

    def _run_toolchain(self, job, spec, kos_path, kos_ref):
        job.set_state("running")
        def runner(command, description):
            return docker.execute_build_streaming(
                command,
                on_output=job.append_log,
                cancel_event=job.cancel_event,
                description=description,
            )
        try:
            with redirect_stdout(_JobOutput(job)):
                builds.build_toolchain(
                    spec,
                    kos_path,
                    kos_ref=kos_ref,
                    runner=runner,
                )
        except docker.BuildCancelled:
            job.set_state("cancelled")
        except Exception as error:  # pylint: disable=broad-exception-caught
            job.set_state("failed", str(error))
        else:
            job.set_state("succeeded")
        finally:
            with self._lock:
                if self._active == job.job_id:
                    self._active = None
