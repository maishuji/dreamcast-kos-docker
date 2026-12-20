"""Asynchronous GUI job and streamed Docker execution contracts."""

# pylint: disable=missing-function-docstring,duplicate-code

import io
import os
from tempfile import TemporaryDirectory
import threading
import time
import unittest
from unittest.mock import patch

from dcdocker import docker
from dcdocker import jobs


PAYLOAD = {
    "build_type": "dc-chain",
    "namespace": "test",
    "profile": "16.2.0",
    "gdb": False,
}


_STATE = TemporaryDirectory(prefix="dcdocker-test-state-")  # pylint: disable=consider-using-with
_STATE_PATCH = patch.dict(os.environ, {"XDG_STATE_HOME": _STATE.name})


def setUpModule():  # pylint: disable=invalid-name
    """Keep build logs and history out of the real user state directory."""
    _STATE_PATCH.start()


def tearDownModule():  # pylint: disable=invalid-name
    _STATE_PATCH.stop()
    _STATE.cleanup()


def wait_for(manager, job_id, state):
    deadline = time.time() + 3
    while time.time() < deadline:
        snapshot = manager.get(job_id)
        if snapshot["state"] == state:
            return snapshot
        time.sleep(0.01)
    raise AssertionError(f"job did not reach {state}: {snapshot}")


def fake_build(_spec, _kos_path, *, runner, **_kwargs):
    runner(("docker", "build"), "Toolchain Docker build")


class JobManagerTests(unittest.TestCase):
    """Exercise asynchronous success, failure, and cancellation."""
    def test_successful_job_streams_output_and_reports_image(self):
        def stream(_command, on_output, **_kwargs):
            on_output("docker output")

        with (patch("dcdocker.jobs.builds.build_toolchain", side_effect=fake_build),
              patch("dcdocker.jobs.docker.execute_build_streaming", side_effect=stream)):
            manager = jobs.JobManager()
            started = manager.start(PAYLOAD)
            result = wait_for(manager, started["job_id"], "succeeded")

        self.assertEqual(result["image"], "test/dc-chain:16.2.0")
        self.assertEqual(result["logs"], ["docker output"])
        self.assertIsNotNone(result["started_at"])
        self.assertIsNotNone(result["finished_at"])

    def test_failed_job_preserves_error(self):
        with patch("dcdocker.jobs.builds.build_toolchain",
                   side_effect=RuntimeError("source failed")):
            manager = jobs.JobManager()
            started = manager.start(PAYLOAD)
            result = wait_for(manager, started["job_id"], "failed")

        self.assertEqual(result["error"], "source failed")

    def test_cancelled_job_sets_event_and_terminal_state(self):
        running = threading.Event()

        def stream(_command, on_output, cancel_event, **_kwargs):
            on_output("starting")
            running.set()
            cancel_event.wait(2)
            raise docker.BuildCancelled()

        with (patch("dcdocker.jobs.builds.build_toolchain", side_effect=fake_build),
              patch("dcdocker.jobs.docker.execute_build_streaming", side_effect=stream)):
            manager = jobs.JobManager()
            started = manager.start(PAYLOAD)
            self.assertTrue(running.wait(1))
            cancelled = manager.cancel(started["job_id"])
            result = wait_for(manager, started["job_id"], "cancelled")

        self.assertTrue(cancelled["cancel_requested"])
        self.assertTrue(result["cancel_requested"])
        self.assertEqual(result["logs"], ["starting"])

    def test_shutdown_cancels_active_job_and_waits_for_cleanup(self):
        running = threading.Event()
        cleaned = threading.Event()

        def stream(_command, cancel_event, **_kwargs):
            running.set()
            cancel_event.wait(2)
            cleaned.set()
            raise docker.BuildCancelled()

        with (patch("dcdocker.jobs.builds.build_toolchain", side_effect=fake_build),
              patch("dcdocker.jobs.docker.execute_build_streaming", side_effect=stream)):
            manager = jobs.JobManager()
            started = manager.start(PAYLOAD)
            self.assertTrue(running.wait(1))
            self.assertTrue(manager.shutdown(timeout=3))

        self.assertTrue(cleaned.is_set())
        self.assertEqual(manager.get(started["job_id"])["state"], "cancelled")

    def test_shutdown_without_jobs_returns_immediately(self):
        self.assertTrue(jobs.JobManager().shutdown(timeout=0))

    def test_output_from_other_threads_stays_out_of_job_log(self):
        running = threading.Event()
        release = threading.Event()

        def build(_spec, _kos_path, **_kwargs):
            print("job line")
            running.set()
            release.wait(2)

        with (patch("dcdocker.jobs.builds.build_toolchain", side_effect=build),
              patch("sys.stdout", new_callable=io.StringIO) as terminal):
            manager = jobs.JobManager()
            started = manager.start(PAYLOAD)
            self.assertTrue(running.wait(1))
            print("terminal line")
            release.set()
            result = wait_for(manager, started["job_id"], "succeeded")

        self.assertEqual(result["logs"], ["job line"])
        self.assertIn("terminal line", terminal.getvalue())

    def test_snapshot_returns_log_lines_since_offset(self):
        job = jobs._Job("id", "image", ())  # pylint: disable=protected-access
        for line in ("one", "two", "three"):
            job.append_log(line)
        snapshot = job.snapshot(since=1)
        self.assertEqual(snapshot["logs"], ["two", "three"])
        self.assertEqual((snapshot["log_start"], snapshot["log_end"]), (1, 3))
        self.assertEqual(job.snapshot(since=3)["logs"], [])

    def test_trimmed_log_keeps_absolute_line_numbers(self):
        job = jobs._Job("id", "image", ())  # pylint: disable=protected-access
        with patch.object(jobs, "MAX_LOG_LINES", 2):
            for line in ("one", "two", "three"):
                job.append_log(line)
        snapshot = job.snapshot(since=0)
        self.assertEqual(snapshot["logs"], ["two", "three"])
        self.assertEqual((snapshot["log_start"], snapshot["log_end"]), (1, 3))

    def test_old_finished_jobs_are_pruned(self):
        with (patch.object(jobs, "MAX_FINISHED_JOBS", 2),
              patch("dcdocker.jobs.builds.build_toolchain")):
            manager = jobs.JobManager()
            job_ids = []
            for _ in range(4):
                job_ids.append(manager.start(PAYLOAD)["job_id"])
                wait_for(manager, job_ids[-1], "succeeded")
            self.assertTrue(manager.shutdown(timeout=3))

        for job_id in job_ids[:2]:
            with self.assertRaises(jobs.JobNotFound):
                manager.get(job_id)
        for job_id in job_ids[2:]:
            self.assertEqual(manager.get(job_id)["state"], "succeeded")

    def test_cancel_before_docker_starts_skips_docker(self):
        cloning = threading.Event()
        release = threading.Event()

        def build(_spec, _kos_path, *, runner, **_kwargs):
            cloning.set()
            release.wait(2)
            runner(("docker", "build"), "Toolchain Docker build")

        with (patch("dcdocker.jobs.builds.build_toolchain", side_effect=build),
              patch("dcdocker.jobs.docker.execute_build_streaming") as stream):
            manager = jobs.JobManager()
            started = manager.start(PAYLOAD)
            self.assertTrue(cloning.wait(1))
            manager.cancel(started["job_id"])
            release.set()
            wait_for(manager, started["job_id"], "cancelled")

        stream.assert_not_called()

    def test_only_one_nonterminal_job_is_allowed(self):
        running = threading.Event()
        release = threading.Event()

        def stream(_command, **_kwargs):
            running.set()
            release.wait(2)

        with (patch("dcdocker.jobs.builds.build_toolchain", side_effect=fake_build),
              patch("dcdocker.jobs.docker.execute_build_streaming", side_effect=stream)):
            manager = jobs.JobManager()
            started = manager.start(PAYLOAD)
            self.assertTrue(running.wait(1))
            with self.assertRaises(jobs.JobError):
                manager.start(PAYLOAD)
            release.set()
            wait_for(manager, started["job_id"], "succeeded")


    def test_full_image_job_uses_temporary_context(self):
        context = unittest.mock.MagicMock()
        context.__enter__.return_value = "/tmp/gui-context"
        context.__exit__.return_value = False

        def fake_full(_spec, _plan, *, runner=None, **_kwargs):
            runner(("docker", "build"), "Docker build")

        def stream(_command, on_output, **_kwargs):
            on_output("full image output")

        payload = {
            "build_type": "kos-image",
            "namespace": "test",
            "profile": "16.2.0",
            "kos_ref": "master",
            "kos_ports_ref": "master",
            "gldc_ref": "master",
        }
        with (patch("dcdocker.jobs.sources.ready_context", return_value=context),
              patch("dcdocker.jobs.builds.build_full_image", side_effect=fake_full),
              patch("dcdocker.jobs.docker.execute_build_streaming", side_effect=stream)):
            manager = jobs.JobManager()
            started = manager.start(payload)
            result = wait_for(manager, started["job_id"], "succeeded")

        context.__enter__.assert_called_once()
        context.__exit__.assert_called_once()
        self.assertEqual(result["image"], "test/dc-kos-image:16.2.0-latest")
        self.assertEqual(result["logs"], ["full image output"])

class StreamingDockerTests(unittest.TestCase):
    """Verify Docker output is forwarded without shell interpretation."""
    def test_streaming_runner_forwards_combined_output(self):
        process = unittest.mock.Mock()
        process.pid = 123
        process.stdout = io.StringIO("first\nsecond\n")
        process.wait.return_value = 0
        with patch("dcdocker.docker.subprocess.Popen", return_value=process) as popen:
            output = []
            docker.execute_build_streaming(("docker", "build"), output.append)
        self.assertEqual(output, ["first", "second"])
        popen.assert_called_once()
        self.assertEqual(popen.call_args.kwargs["stderr"], docker.subprocess.STDOUT)
        self.assertFalse(popen.call_args.kwargs["shell"])


if __name__ == "__main__":
    unittest.main()
