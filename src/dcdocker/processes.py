"""Run external commands with streamed output, cancellation and timeouts."""

import os
import signal
import subprocess
import threading
import time


READER_GRACE_SECONDS = 5


class BuildCancelled(Exception):
    """The caller requested cancellation of a running build step."""


def terminate(process):
    """Interrupt a process group, escalating only when it does not exit."""
    if os.name == "nt":
        process.terminate()
    else:
        try:
            os.killpg(os.getpgid(process.pid), signal.SIGINT)
        except ProcessLookupError:
            return
    try:
        process.wait(timeout=5)
    except subprocess.TimeoutExpired:
        if os.name == "nt":
            process.kill()
        else:
            try:
                os.killpg(os.getpgid(process.pid), signal.SIGKILL)
            except ProcessLookupError:
                return
        process.wait(timeout=5)


def _watch(process, reader, cancel_event, deadline):
    """Wait for the process and its output; return why it must stop, if it must.

    Watch the process, not only the pipe: a child may close its output and
    keep running, and must still honour cancellation and timeouts.
    """
    while process.poll() is None or reader.is_alive():
        if cancel_event is not None and cancel_event.is_set():
            return "cancelled"
        if deadline is not None and time.monotonic() > deadline:
            return "timeout"
        if reader.is_alive():
            reader.join(0.05)
        else:
            time.sleep(0.05)
    return None


def stream(command, on_output=None, cancel_event=None, timeout=None, env=None):
    """Run ``command``, forward each output line, and return its exit code.

    Stdout and stderr are merged. The child runs in its own session so that
    cancellation reaches its whole process group. Raises ``FileNotFoundError``
    when the program is missing, ``BuildCancelled`` when ``cancel_event`` is
    set, ``subprocess.TimeoutExpired`` after ``timeout`` seconds, and
    ``OSError`` when reading the output fails.
    """
    options = {
        "stdout": subprocess.PIPE,
        "stderr": subprocess.STDOUT,
        "text": True,
        "errors": "replace",
        "bufsize": 1,
    }
    if os.name != "nt":
        options["start_new_session"] = True
    if env:
        options["env"] = {**os.environ, **env}
    process = subprocess.Popen(  # pylint: disable=consider-using-with
        list(command), shell=False, **options
    )
    reader_error = []

    def read_output():
        try:
            for line in process.stdout:
                if on_output is not None:
                    on_output(line.rstrip("\r\n"))
        except (OSError, ValueError) as error:
            reader_error.append(error)

    reader = threading.Thread(target=read_output, daemon=True)
    reader.start()
    deadline = None if timeout is None else time.monotonic() + timeout
    try:
        stopped = _watch(process, reader, cancel_event, deadline)
        if stopped:
            terminate(process)
        return_code = process.wait()
    except KeyboardInterrupt:
        terminate(process)
        raise
    finally:
        # A grandchild outside the process group may keep the pipe open; do
        # not wait for it forever. Closing while the reader still blocks on
        # the pipe would deadlock on the buffer lock, so leave it to the
        # daemon reader in that case.
        reader.join(READER_GRACE_SECONDS)
        if not reader.is_alive():
            process.stdout.close()

    if stopped == "cancelled" or (cancel_event is not None and cancel_event.is_set()):
        raise BuildCancelled()
    if stopped == "timeout":
        raise subprocess.TimeoutExpired(list(command), timeout)
    if reader_error:
        raise reader_error[0]
    return return_code


def run_checked(command, *, on_output=None, cancel_event=None, timeout=None):
    """Like ``subprocess.run(check=True)``, but streamed and cancellable."""
    return_code = stream(command, on_output, cancel_event, timeout)
    if return_code != 0:
        raise subprocess.CalledProcessError(return_code, list(command))
