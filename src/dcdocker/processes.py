"""Run external commands with streamed output, cancellation and timeouts."""

import os
import signal
import subprocess
import threading
import time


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


def stream(command, on_output=None, cancel_event=None, timeout=None):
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
    process = subprocess.Popen(  # pylint: disable=consider-using-with
        list(command), shell=False, **options
    )
    reader_error = []

    def read_output():
        try:
            for line in process.stdout:
                if on_output is not None:
                    on_output(line.rstrip("\r\n"))
        except OSError as error:
            reader_error.append(error)

    reader = threading.Thread(target=read_output, daemon=True)
    reader.start()
    deadline = None if timeout is None else time.monotonic() + timeout
    stopped = None
    try:
        while reader.is_alive():
            if cancel_event is not None and cancel_event.is_set():
                stopped = "cancelled"
            elif deadline is not None and time.monotonic() > deadline:
                stopped = "timeout"
            if stopped:
                terminate(process)
                break
            reader.join(0.05)
        reader.join()
        return_code = process.wait()
    except KeyboardInterrupt:
        terminate(process)
        reader.join()
        raise
    finally:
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
