"""Build jobs shared by the GUIs: streamed output, cancellation, logs and history."""

from contextlib import redirect_stdout
from dataclasses import dataclass, field
from io import TextIOBase
from pathlib import Path
import sys
import threading
import time
import uuid

from dcdocker import buildlog, builds, docker, processes, service, sources


MAX_LOG_LINES = 2000
MAX_LOG_LINE_LENGTH = 16 * 1024
MAX_FINISHED_JOBS = 20
TERMINAL_STATES = frozenset(("succeeded", "failed", "cancelled"))
# Plain BuildKit output has numbered steps that failure summaries rely on.
DOCKER_ENV = {"BUILDKIT_PROGRESS": "plain"}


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
    log_start: int = 0
    error: str | None = None
    started_at: float | None = None
    finished_at: float | None = None
    cancel_requested: bool = False
    cancel_event: threading.Event = field(default_factory=threading.Event)
    lock: threading.Lock = field(default_factory=threading.Lock)
    build_type: str = ""
    header: dict = field(default_factory=dict)
    inputs: dict = field(default_factory=dict)
    exit_code: int | None = None
    summary: dict | None = None
    log: buildlog.BuildLog | None = None
    tracker: buildlog.FailureTracker = field(default_factory=buildlog.FailureTracker)

    def append_log(self, line):
        """Append bounded, text-only output from Docker or the build orchestration."""
        value = str(line).rstrip("\r\n")
        if not value:
            return
        if self.log is not None:
            self.log.write(value)
        self.tracker.feed(value)
        value = value[:MAX_LOG_LINE_LENGTH]
        with self.lock:
            self.logs.append(value)
            if len(self.logs) > MAX_LOG_LINES:
                dropped = len(self.logs) - MAX_LOG_LINES
                del self.logs[:dropped]
                self.log_start += dropped

    def set_plan(self, image, command):
        """Replace a placeholder plan with the live build-context plan."""
        with self.lock:
            self.image = image
            self.command = tuple(command)

    def begin(self):
        """Enter running state unless cancellation arrived before the worker ran."""
        with self.lock:
            if self.cancel_requested:
                return False
            self.state = "running"
            self.started_at = time.time()
            return True

    def set_state(self, state, error=None):
        """Update lifecycle state and timestamps atomically."""
        with self.lock:
            self.state = state
            self.error = error
            if state == "running":
                self.started_at = time.time()
            if state in TERMINAL_STATES:
                self.finished_at = time.time()

    def snapshot(self, since=None):
        """Return a JSON-safe copy of the current job state.

        Log lines have absolute numbers; ``since`` returns only lines from that
        number on, and ``log_end`` is the number to request next.
        """
        with self.lock:
            first = self.log_start if since is None else max(since, self.log_start)
            return {
                "job_id": self.job_id,
                "state": self.state,
                "image": self.image,
                "command": list(self.command),
                "logs": self.logs[first - self.log_start:],
                "log_start": first,
                "log_end": self.log_start + len(self.logs),
                "error": self.error,
                "started_at": self.started_at,
                "finished_at": self.finished_at,
                "cancel_requested": self.cancel_requested,
                "build_type": self.build_type,
                "exit_code": self.exit_code,
                "summary": self.summary,
                "log_path": None if self.log is None or self.log.path is None
                            else str(self.log.path),
                "log_error": None if self.log is None else self.log.error,
            }


class _JobOutput(TextIOBase):
    """Text stream adapter for build functions that still use print().

    redirect_stdout() is process-wide, so output from other threads (HTTP
    handlers, the shutdown message) is forwarded to the original stream.
    """

    def __init__(self, job):
        super().__init__()
        self.job = job
        self.owner = threading.current_thread()
        self.fallback = sys.stdout

    def write(self, text):
        if threading.current_thread() is not self.owner:
            return self.fallback.write(text)
        for line in text.splitlines():
            self.job.append_log(line)
        return len(text)

    def flush(self):
        if threading.current_thread() is not self.owner:
            self.fallback.flush()


class JobManager:
    """Own at most one active build while retaining completed job summaries."""

    def __init__(self, log_directory=None):
        self._log_directory = log_directory
        self._jobs = {}
        self._active = None
        self._thread = None
        self._lock = threading.Lock()

    def start(self, payload):
        """Validate and start a build job without blocking the HTTP request."""
        if not isinstance(payload, dict):
            raise JobError("Build request must be a JSON object")
        build_type = payload.get("build_type")
        if build_type not in ("dc-chain", "kos-image"):
            raise JobError("build_type must be 'dc-chain' or 'kos-image'")
        plan = service.plan_build(payload)
        if build_type == "dc-chain":
            spec, kos_path, kos_ref = service.toolchain_inputs(payload)
            target = self._run_toolchain
            arguments = (spec, kos_path, kos_ref)
        else:
            spec = service.full_image_inputs(payload)
            target = self._run_full_image
            arguments = (spec,)
        with self._lock:
            if self._active is not None:
                active = self._jobs[self._active]
                if active.state not in TERMINAL_STATES:
                    raise JobError("Another build is already running")
            job = _Job(
                uuid.uuid4().hex,
                plan["plan"]["image"],
                tuple(plan["plan"]["command"]),
                build_type=build_type,
                header=_header(plan),
                inputs=_inputs(plan),
            )
            self._jobs[job.job_id] = job
            self._active = job.job_id
            self._thread = threading.Thread(
                target=target,
                args=(job, *arguments),
                daemon=True,
            )
            self._thread.start()
        return job.snapshot()

    @property
    def log_directory(self):
        """Directory of build logs and history (ADR-0004)."""
        if self._log_directory is None:
            return buildlog.default_directory()
        return Path(self._log_directory)

    def history(self, limit=buildlog.MAX_HISTORY_RECORDS):
        """Return finished builds from previous and current sessions, newest first."""
        return buildlog.read_history(self.log_directory, limit)

    def get(self, job_id, since=None):
        """Return a job snapshot or a stable not-found error."""
        with self._lock:
            job = self._jobs.get(job_id)
        if job is None:
            raise JobNotFound(f"Unknown job: {job_id}")
        return job.snapshot(since)

    def _prune_finished(self):
        """Keep only the newest finished jobs; callers hold ``self._lock``."""
        finished = [job_id for job_id, job in self._jobs.items()
                    if job.state in TERMINAL_STATES]
        for job_id in finished[:max(0, len(finished) - MAX_FINISHED_JOBS)]:
            del self._jobs[job_id]

    def cancel(self, job_id):
        """Request cancellation; the worker performs process cleanup."""
        with self._lock:
            job = self._jobs.get(job_id)
        if job is None:
            raise JobNotFound(f"Unknown job: {job_id}")
        with job.lock:
            if job.state not in TERMINAL_STATES:
                job.cancel_requested = True
                job.state = "cancelling"
                job.cancel_event.set()
        return job.snapshot()

    def shutdown(self, timeout=15):
        """Cancel the active build and wait for its cleanup; return True when it ended."""
        with self._lock:
            job_id, thread = self._active, self._thread
        if job_id is not None:
            self.cancel(job_id)
        if thread is None:
            return True
        thread.join(timeout)
        return not thread.is_alive()

    def _runner(self, job):
        def runner(command, description):
            if job.cancel_event.is_set():
                raise docker.BuildCancelled()
            return docker.execute_build_streaming(
                command,
                on_output=job.append_log,
                cancel_event=job.cancel_event,
                description=description,
                env=DOCKER_ENV,
            )
        return runner

    @staticmethod
    def _git_runner(job):
        def run(command, timeout=None):
            job.append_log("$ " + docker.display_command(command))
            processes.run_checked(command, on_output=job.append_log,
                                  cancel_event=job.cancel_event, timeout=timeout)
        return run

    def _run_toolchain(self, job, spec, kos_path, kos_ref):
        def build():
            builds.build_toolchain(
                spec,
                kos_path,
                kos_ref=kos_ref,
                runner=self._runner(job),
                git_runner=self._git_runner(job),
            )
        self._run(job, build)

    def _run_full_image(self, job, spec):
        def build():
            with sources.ready_context() as build_context:
                plan = builds.plan_full_image(spec, build_context)
                job.set_plan(plan.image, plan.command)
                builds.build_full_image(spec, plan, runner=self._runner(job))
        self._run(job, build)

    def _run(self, job, build):
        if not job.begin():
            job.set_state("cancelled")
            with self._lock:
                if self._active == job.job_id:
                    self._active = None
            return
        try:
            self._open_log(job)
        except Exception as error:  # pylint: disable=broad-exception-caught
            job.log = buildlog.BuildLog(None, f"Cannot write the build log: {error}")
            job.append_log(f"Warning: {job.log.error}")
        state, failure = "succeeded", None
        try:
            with redirect_stdout(_JobOutput(job)):
                build()
        except docker.BuildCancelled:
            state = "cancelled"
        except Exception as error:  # pylint: disable=broad-exception-caught
            state, failure = "failed", error
        try:
            self._finish_log(job, state, failure)
        except Exception as error:  # pylint: disable=broad-exception-caught
            job.append_log(f"Warning: cannot finish the build log: {error}")
            job.log.close({})
        finally:
            job.set_state(state, None if failure is None else str(failure))
            with self._lock:
                if self._active == job.job_id:
                    self._active = None
                self._prune_finished()

    def _open_log(self, job):
        directory = self.log_directory
        job.log = buildlog.BuildLog.create(directory, job.build_type, job.image, job.header)
        with self._lock:
            shown = [other.log.path for other in self._jobs.values() if other.log is not None]
        buildlog.prune(directory, keep=[job.log.path, *shown])
        if job.log.error:
            job.append_log(f"Warning: {job.log.error}")

    def _finish_log(self, job, state, failure):
        exit_code = _exit_code(failure)
        summary = None if state != "failed" else job.tracker.summary(exit_code, failure)
        with job.lock:
            job.exit_code = exit_code
            job.summary = summary
            started = job.started_at
        finished = time.time()
        record = {
            "job_id": job.job_id,
            "build_type": job.build_type,
            "image": job.image,
            "state": state,
            "exit_code": exit_code,
            "started_at": started,
            "finished_at": finished,
            "duration": None if started is None else round(finished - started, 1),
            "headline": None if summary is None else summary["headline"],
            "log_path": None if job.log.path is None else str(job.log.path),
            "inputs": job.inputs,
        }
        job.log.close(buildlog.footer_lines(record, summary))
        buildlog.append_history(self.log_directory, record)


def _inputs(plan):
    """Build inputs saved in the history, so a build can be repeated (PRD F11)."""
    inputs = {key: value for key, value in plan.get("spec", {}).items()
              if value is None or isinstance(value, (str, bool, int, float))}
    source = plan.get("source")
    if source:
        inputs["kos_path"] = source.get("path") if source.get("mode") == "local" else None
        inputs["kos_ref"] = source.get("requested_ref")
    return inputs


def _header(plan):
    """Log-file header: build inputs only, never the environment (ADR-0004)."""
    header = {
        "dcdocker version": buildlog.package_version(),
        "build type": plan["build_type"],
        "image": plan["plan"]["image"],
        "command": plan["plan"]["display_command"],
        "started (UTC)": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
    }
    for key, value in sorted(plan.get("spec", {}).items()):
        header[f"input {key}"] = value
    source = plan.get("source")
    if source:
        header["kos source"] = source.get("path")
        header["kos ref"] = source.get("requested_ref")
    if plan.get("base_image"):
        header["base image"] = plan["base_image"]
    return header


def _exit_code(error):
    """Return the exit code carried by a failed command, if any."""
    for candidate in (error, getattr(error, "__cause__", None)):
        code = getattr(candidate, "returncode", None)
        if isinstance(code, int):
            return code
    return None
