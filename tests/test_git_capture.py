"""Git output capture and cancellation for GUI build jobs (desktop plan, M1)."""

# pylint: disable=missing-function-docstring,duplicate-code

import io
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

from dcdocker import defaults, processes, sources
from dcdocker import jobs


FAKE_GIT = """#!/bin/sh
echo "fake git $*"
echo $$ > "$DCDOCKER_FAKE_GIT_PID"
exec sleep 30
"""


def git(path, *arguments):
    return subprocess.run(
        ["git", "-c", "user.name=Fixture", "-c", "user.email=fixture@example.invalid",
         "-c", "core.hooksPath=/dev/null", "-c", "commit.gpgsign=false",
         "-C", str(path), *arguments],
        check=True, capture_output=True, text=True, timeout=20,
    )


_STATE = TemporaryDirectory(prefix="dcdocker-test-state-")  # pylint: disable=consider-using-with
_STATE_PATCH = patch.dict(os.environ, {"XDG_STATE_HOME": _STATE.name})


def setUpModule():  # pylint: disable=invalid-name
    """Keep build logs and history out of the real user state directory."""
    _STATE_PATCH.start()


def tearDownModule():  # pylint: disable=invalid-name
    _STATE_PATCH.stop()
    _STATE.cleanup()


def wait_for(manager, job_id, state, timeout=10):
    deadline = time.time() + timeout
    snapshot = None
    while time.time() < deadline:
        snapshot = manager.get(job_id)
        if snapshot["state"] == state:
            return snapshot
        time.sleep(0.02)
    raise AssertionError(f"job did not reach {state}: {snapshot}")


def process_alive(pid):
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


@patch("sys.stdout", new=io.StringIO())
class CheckoutRunnerTests(unittest.TestCase):
    """sources.toolchain_checkout delegates Git to the given runner."""
    def test_default_runner_inherits_the_terminal(self):
        with patch.object(sources.subprocess, "run") as run:
            with sources.toolchain_checkout():
                pass
        run.assert_called_once()
        self.assertEqual(run.call_args.args[0][:2], ["git", "clone"])
        self.assertTrue(run.call_args.kwargs["check"])
        self.assertNotIn("stdout", run.call_args.kwargs)

    def test_streaming_runner_captures_real_clone_output(self):
        with TemporaryDirectory() as directory:
            repository = Path(directory) / "kos"
            repository.mkdir()
            git(repository, "init", "-q")
            (repository / "README").write_text("kos\n")
            git(repository, "add", "README")
            git(repository, "commit", "-q", "-m", "init")
            output = []

            def run(command, timeout=None):
                processes.run_checked(command, on_output=output.append, timeout=timeout)

            with patch.object(defaults, "KOS_REPOSITORY", repository.as_uri()):
                with sources.toolchain_checkout(run=run) as checkout:
                    self.assertTrue((checkout / "README").is_file())
        self.assertTrue(any("Cloning into" in line for line in output), output)


class JobGitCaptureTests(unittest.TestCase):
    """A GUI job shows Git output and can cancel a running clone."""
    def test_cancel_during_clone_stops_git_and_removes_checkout(self):
        with TemporaryDirectory() as directory:
            root = Path(directory)
            bin_dir = root / "bin"
            bin_dir.mkdir()
            fake = bin_dir / "git"
            fake.write_text(FAKE_GIT)
            fake.chmod(0o755)
            pid_file = root / "git.pid"
            temp_root = root / "tmp"
            temp_root.mkdir()
            environment = {"PATH": f"{bin_dir}{os.pathsep}{os.environ['PATH']}",
                           "DCDOCKER_FAKE_GIT_PID": str(pid_file), "TMPDIR": str(temp_root)}
            with (patch.dict(os.environ, environment),
                  patch("tempfile.tempdir", None),
                  patch("dcdocker.jobs.docker.execute_build_streaming") as docker_build):
                manager = jobs.JobManager()
                started = manager.start({"build_type": "dc-chain", "namespace": "test",
                                         "profile": "16.2.0", "gdb": False})
                deadline = time.time() + 10
                while not pid_file.exists() and time.time() < deadline:
                    time.sleep(0.02)
                self.assertTrue(pid_file.exists(), manager.get(started["job_id"]))
                git_pid = int(pid_file.read_text(encoding="utf-8"))
                manager.cancel(started["job_id"])
                result = wait_for(manager, started["job_id"], "cancelled")
                self.assertTrue(manager.shutdown(timeout=10))

            docker_build.assert_not_called()
            self.assertTrue(any(line.startswith("$ git clone --depth 1 ")
                                for line in result["logs"]), result["logs"])
            self.assertTrue(any(line.startswith("fake git clone") for line in result["logs"]))
            self.assertFalse(process_alive(git_pid))
            self.assertEqual(list(temp_root.glob("dc-chain-kos-*")), [])


if __name__ == "__main__":
    unittest.main()
