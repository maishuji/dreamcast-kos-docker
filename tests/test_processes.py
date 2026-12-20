"""Streamed, cancellable and time-limited external commands."""

# pylint: disable=missing-function-docstring

import subprocess
import sys
import threading
import time
import unittest

from dcdocker import processes


def python(code):
    return (sys.executable, "-c", code)


class StreamTests(unittest.TestCase):
    """processes.stream and processes.run_checked contracts."""
    def test_stream_forwards_stdout_and_stderr_lines(self):
        output = []
        code = processes.stream(
            python("import sys; print('out'); print('err', file=sys.stderr)"),
            output.append,
        )
        self.assertEqual(code, 0)
        self.assertEqual(sorted(output), ["err", "out"])

    def test_stream_returns_nonzero_exit_code(self):
        self.assertEqual(processes.stream(python("raise SystemExit(3)")), 3)

    def test_run_checked_raises_called_process_error(self):
        with self.assertRaises(subprocess.CalledProcessError) as caught:
            processes.run_checked(python("raise SystemExit(4)"))
        self.assertEqual(caught.exception.returncode, 4)

    def test_missing_program_raises_file_not_found(self):
        with self.assertRaises(FileNotFoundError):
            processes.stream(("dcdocker-no-such-program",))

    def test_cancel_stops_the_process_quickly(self):
        cancel = threading.Event()
        threading.Timer(0.3, cancel.set).start()
        started = time.monotonic()
        with self.assertRaises(processes.BuildCancelled):
            processes.stream(python("import time; print('go', flush=True); time.sleep(30)"),
                             cancel_event=cancel)
        self.assertLess(time.monotonic() - started, 10)

    def test_timeout_applies_after_the_child_closes_its_output(self):
        started = time.monotonic()
        with self.assertRaises(subprocess.TimeoutExpired):
            processes.stream(python("import os, time; os.close(1); os.close(2); time.sleep(30)"),
                             timeout=0.3)
        self.assertLess(time.monotonic() - started, 10)

    def test_cancel_applies_after_the_child_closes_its_output(self):
        cancel = threading.Event()
        timer = threading.Timer(0.3, cancel.set)
        timer.start()
        self.addCleanup(timer.cancel)
        with self.assertRaises(processes.BuildCancelled):
            processes.stream(python("import os, time; os.close(1); os.close(2); time.sleep(30)"),
                             cancel_event=cancel)

    def test_timeout_raises_timeout_expired(self):
        started = time.monotonic()
        with self.assertRaises(subprocess.TimeoutExpired):
            processes.stream(python("import time; time.sleep(30)"), timeout=0.3)
        self.assertLess(time.monotonic() - started, 10)


if __name__ == "__main__":
    unittest.main()
