"""Build log files, failure summaries, history and retention (ADR-0004)."""

# pylint: disable=missing-function-docstring,duplicate-code

import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch

from dcdocker import buildlog, docker, jobs


FIXTURES = Path(__file__).resolve().parent / "fixtures" / "build-logs"
PAYLOAD = {"build_type": "dc-chain", "namespace": "test", "profile": "16.2.0",
           "gdb": False, "kos_path": "/srv/kos"}


def fixture_lines(name):
    return (FIXTURES / name).read_text(encoding="utf-8").splitlines()

def feed(lines):
    tracker = buildlog.FailureTracker()
    for line in lines:
        tracker.feed(line)
    return tracker


def wait_for(manager, job_id, state, timeout=5):
    deadline = time.time() + timeout
    snapshot = None
    while time.time() < deadline:
        snapshot = manager.get(job_id)
        if snapshot["state"] == state:
            return snapshot
        time.sleep(0.01)
    raise AssertionError(f"job did not reach {state}: {snapshot}")


class FailureTrackerTests(unittest.TestCase):
    """Failure summaries from real-shaped BuildKit output."""
    def test_buildkit_compile_failure(self):
        lines = fixture_lines("toolchain-compile-failure.log")
        summary = feed(lines).summary(exit_code=1)

        self.assertEqual(summary["exit_code"], 1)
        self.assertEqual(summary["step"],
                         "#7 [4/6] RUN make -C /opt/toolchains/dc/kos/utils/kos-chain build")
        self.assertIn("error: 'foo' was not declared", summary["headline"])
        self.assertTrue(any("make: ***" in line for line in summary["excerpt"]))
        self.assertTrue(any("failed to solve" in line for line in summary["excerpt"]))
        self.assertLessEqual(len(summary["excerpt"]), buildlog.EXCERPT_LINES)

    def test_headline_comes_from_the_failing_step(self):
        summary = feed([
            "#3 [1/4] RUN git clone https://example.org/ports",
            "#3 1.200 fatal: unable to access a mirror; retrying",
            "#3 DONE 4.0s",
            "#4 [2/4] RUN make",
            "#4 9.100 main.c:3:1: error: expected ';'",
            "#4 ERROR: process \"/bin/sh -c make\" did not complete successfully: exit code: 2",
        ]).summary(exit_code=1)
        self.assertEqual(summary["headline"], "main.c:3:1: error: expected ';'")
        self.assertEqual(summary["step"], "#4 [2/4] RUN make")

    def test_git_fatal_inside_a_buildkit_step_is_an_error(self):
        summary = feed([
            "#5 [3/6] RUN git fetch origin release",
            "#5 0.812 fatal: couldn't find remote ref release",
            "#5 ERROR: process \"/bin/sh -c git fetch\" did not complete successfully: "
            "exit code: 128",
        ]).summary(exit_code=1)
        self.assertEqual(summary["headline"], "fatal: couldn't find remote ref release")

    def test_step_error_line_is_used_when_the_step_printed_no_error(self):
        summary = feed([
            "#6 [4/6] RUN ./configure",
            "#6 2.000 checking build system type... x86_64",
            "#6 ERROR: process \"/bin/sh -c ./configure\" did not complete successfully: "
            "exit code: 1",
        ]).summary(exit_code=1)
        self.assertTrue(summary["headline"].startswith("#6 ERROR: process"))

    def test_lowercase_error_words_are_not_failures(self):
        summary = feed(["checking for strerror_r... yes", "gcc -Werror=format -c a.c",
                        "0 errors, 2 warnings", "done"]).summary(exit_code=3)
        self.assertEqual(summary["excerpt"], [])
        self.assertEqual(summary["headline"], "done")
        self.assertEqual(summary["tail"][-1], "done")

    def test_unknown_failure_uses_error_message_then_tail(self):
        summary = feed(["step one", "step two"]).summary(exit_code=None,
                                                         error=RuntimeError("boom"))
        self.assertEqual(summary["headline"], "boom")
        self.assertEqual(summary["tail"], ["step one", "step two"])
        self.assertIsNone(summary["step"])

    def test_distant_errors_are_separated_by_a_gap_marker(self):
        lines = ["fatal: first"] + [f"noise {n}" for n in range(20)] + ["fatal: second"]
        excerpt = feed(lines).summary()["excerpt"]
        self.assertEqual(excerpt[0], "fatal: first")
        self.assertIn("...", excerpt)
        self.assertEqual(excerpt[-1], "fatal: second")

    def test_memory_is_bounded(self):
        lines = []
        for number in range(5000):
            lines += [f"#{number} [x] RUN step {number}", f"fatal: e{number}"]
        tracker = feed(lines)
        self.assertLessEqual(len(tracker.summary()["excerpt"]), buildlog.EXCERPT_LINES)
        self.assertLessEqual(len(tracker.summary()["tail"]), buildlog.TAIL_LINES)


class BuildLogFileTests(unittest.TestCase):
    """Log files, history and pruning."""
    def test_log_has_header_lines_and_footer(self):
        with TemporaryDirectory() as directory:
            log = buildlog.BuildLog.create(directory, "dc-chain", "me/dc-chain:1",
                                           {"image": "me/dc-chain:1"})
            log.write("hello")
            log.close({"result": "succeeded"})
            text = log.path.read_text(encoding="utf-8")
        self.assertTrue(log.path.name.endswith("-dc-chain-me_dc-chain_1.log"))
        self.assertEqual(text.splitlines(), ["# image: me/dc-chain:1", "", "hello", "",
                                             "# result: succeeded"])

    def test_log_fields_read_back_the_header_and_footer(self):
        with TemporaryDirectory() as directory:
            log = buildlog.BuildLog.create(directory, "kos-image", "me/x:1",
                                           {"image": "me/x:1", "input gdb": True})
            log.write("# not: a footer")
            log.write("")
            log.write("output")
            log.close({"result": "failed", "excerpt 02": "b", "excerpt 01": "a: x"})
            header, footer = buildlog.read_log_fields(log.path)
        self.assertEqual(header, {"image": "me/x:1", "input gdb": "True"})
        self.assertEqual(footer, {"result": "failed", "excerpt 01": "a: x", "excerpt 02": "b"})

    def test_log_fields_survive_cut_lines_and_missing_footers(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "a.log"
            path.write_text("# image: me/x:1\n\n" + "x" * 500 + "\n# note: hi\n",
                            encoding="utf-8")
            self.assertEqual(buildlog.read_log_fields(path, chunk=40),
                             ({"image": "me/x:1"}, {}))
            path.write_text("# image: me/x:1\n\n" + "y" * 500 + "\n\n# result: ok\n",
                            encoding="utf-8")
            self.assertEqual(buildlog.read_log_fields(path, chunk=40)[1], {"result": "ok"})
            path.write_text("# image: me/x:1\n", encoding="utf-8")
            self.assertEqual(buildlog.read_log_fields(path), ({"image": "me/x:1"}, {}))
            self.assertIsNone(buildlog.read_log_fields(Path(directory) / "missing.log"))

    def test_a_long_footer_is_read_again_from_further_back(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "a.log"
            footer = "".join(f"# excerpt {number:02d}: {'z' * 100}\n" for number in range(40))
            path.write_text("# image: me/x:1\n\noutput\n\n# result: failed\n" + footer,
                            encoding="utf-8")
            _header, found = buildlog.read_log_fields(path, chunk=400)
            self.assertEqual(found["result"], "failed")
            self.assertEqual(len(found), 41)
            self.assertEqual(buildlog.read_log_fields(path, chunk=400, footer_chunk=400)[1], {})

    def test_systems_without_non_blocking_opens_still_read_logs(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "a.log"
            path.write_text("# image: me/x:1\n\nout\n", encoding="utf-8")
            # Only around the read: tempfile cleanup itself uses O_NONBLOCK on 3.11.
            saved = os.O_NONBLOCK
            del os.O_NONBLOCK
            try:
                fields = buildlog.read_log_fields(path)
            finally:
                os.O_NONBLOCK = saved
        self.assertEqual(fields, ({"image": "me/x:1"}, {}))

    def test_footer_blank_line_on_the_chunk_boundary(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "a.log"
            footer = "# result: failed\n# exit code: 1\n"
            path.write_text("# image: me/x:1\n\n" + "o" * 300 + "\n\n" + footer,
                            encoding="utf-8")
            chunk = len(footer) + 1  # The blank line is the first, cut, line of the tail.
            fields = buildlog.read_log_fields(path, chunk=chunk, footer_chunk=4096)
            self.assertEqual(fields[1], {"result": "failed", "exit code": "1"})

    def test_special_files_are_never_read(self):
        with TemporaryDirectory() as directory:
            fifo = Path(directory) / "pipe.log"
            os.mkfifo(fifo)
            self.assertIsNone(buildlog.read_log_fields(fifo))
            with self.assertRaises(OSError):
                buildlog.read_log_tail(fifo, 10)
            self.assertIsNone(buildlog.read_log_fields(directory))

    def test_log_tail_keeps_the_end(self):
        with TemporaryDirectory() as directory:
            path = Path(directory) / "a.log"
            path.write_text("".join(f"line {number}\n" for number in range(100)),
                            encoding="utf-8")
            self.assertEqual(buildlog.read_log_tail(path, 3), (["line 97", "line 98", "line 99"],
                                                               True))
            lines, skipped = buildlog.read_log_tail(path, 1000, max_bytes=20)
            self.assertEqual((lines, skipped), (["line 98", "line 99"], True))
            self.assertEqual(len(buildlog.read_log_tail(path, 1000)[0]), 100)
            self.assertFalse(buildlog.read_log_tail(path, 1000)[1])
            with self.assertRaises(OSError):
                buildlog.read_log_tail(Path(directory) / "missing.log", 10)

    def test_unwritable_directory_disables_the_log(self):
        with TemporaryDirectory() as directory:
            blocker = Path(directory) / "file"
            blocker.write_text("", encoding="utf-8")
            log = buildlog.BuildLog.create(blocker / "sub", "dc-chain", "x", {})
            log.write("ignored")
            log.close({})
        self.assertIsNone(log.path)
        self.assertIn("Cannot write the build log", log.error)

    def test_prune_never_deletes_recently_written_logs(self):
        with TemporaryDirectory() as directory:
            for number in range(1, 4):
                (Path(directory) / f"2026010{number}T000000Z-x.log").write_text(
                    "x", encoding="utf-8")
            removed = buildlog.prune(directory, max_files=1)
        self.assertEqual(removed, [])

    def test_relative_xdg_state_home_is_ignored(self):
        with patch.dict(os.environ, {"XDG_STATE_HOME": "relative/state"}):
            directory = buildlog.default_directory()
        self.assertTrue(directory.is_absolute())
        self.assertEqual(directory.parts[-3:], ("state", "dcdocker", "builds"))

    def test_history_is_newest_first_and_skips_corrupt_lines(self):
        with TemporaryDirectory() as directory:
            buildlog.append_history(directory, {"job_id": "a"})
            with (Path(directory) / buildlog.HISTORY_FILE).open("a", encoding="utf-8") as handle:
                handle.write("{not json\n")
            buildlog.append_history(directory, {"job_id": "b"})
            records = buildlog.read_history(directory)
        self.assertEqual([record["job_id"] for record in records], ["b", "a"])

    def test_history_is_trimmed(self):
        with (TemporaryDirectory() as directory,
              patch.object(buildlog, "MAX_HISTORY_RECORDS", 2)):
            for number in range(5):
                buildlog.append_history(directory, {"n": number})
            records = buildlog.read_history(directory, limit=None)
        self.assertEqual([record["n"] for record in records], [4, 3])

    def test_prune_keeps_newest_and_protected_logs(self):
        with TemporaryDirectory() as directory:
            paths = [Path(directory) / f"2026010{n}T000000Z-x.log" for n in range(1, 6)]
            for path in paths:
                path.write_text("x", encoding="utf-8")
            later = time.time() + 2 * buildlog.PROTECT_RECENT_SECONDS
            removed = buildlog.prune(directory, keep=[paths[0]], max_files=2, now=later)
            remaining = sorted(path.name for path in Path(directory).glob("*.log"))
        self.assertEqual(sorted(path.name for path in removed),
                         [paths[1].name, paths[2].name])
        self.assertEqual(remaining, [paths[0].name, paths[3].name, paths[4].name])


class JobLogTests(unittest.TestCase):
    """Jobs write full logs, summaries and history records."""
    def setUp(self):
        self.directory = TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(self.directory.cleanup)
        self.manager = jobs.JobManager(log_directory=self.directory.name)

    def run_job(self, stream, state):
        def build(_spec, _kos_path, *, runner, **_kwargs):
            runner(("docker", "build"), "Toolchain Docker build")

        with (patch("dcdocker.jobs.builds.build_toolchain", side_effect=build),
              patch("dcdocker.jobs.docker.execute_build_streaming", side_effect=stream),
              patch.dict(os.environ, {"DCDOCKER_TEST_SECRET": "hunter2"})):
            started = self.manager.start(PAYLOAD)
            return wait_for(self.manager, started["job_id"], state)

    def test_failed_job_writes_untrimmed_log_summary_and_history(self):
        lines = fixture_lines("toolchain-compile-failure.log")
        calls = []

        def stream(_command, on_output, **kwargs):
            calls.append(kwargs)
            for number in range(jobs.MAX_LOG_LINES + 10):
                on_output(f"filler {number}")
            for line in lines:
                on_output(line)
            raise docker.CommandFailed("Toolchain Docker build failed (exit code 1).", 1)

        result = self.run_job(stream, "failed")
        self.manager.shutdown(timeout=5)

        self.assertEqual(calls[0]["env"], {"BUILDKIT_PROGRESS": "plain"})
        self.assertEqual(result["exit_code"], 1)
        self.assertIn("error: 'foo'", result["summary"]["headline"])
        text = Path(result["log_path"]).read_text(encoding="utf-8")
        self.assertIn("filler 0\n", text)
        self.assertIn("# input namespace: test", text)
        self.assertIn("# result: failed", text)
        self.assertIn("# failing step: #7 [4/6] RUN make", text)
        self.assertNotIn("hunter2", text)
        history = self.manager.history()
        self.assertEqual(history[0]["job_id"], result["job_id"])
        self.assertEqual(history[0]["state"], "failed")
        self.assertEqual(history[0]["log_path"], result["log_path"])
        self.assertEqual(json.loads(json.dumps(history[0])), history[0])
        self.assertEqual(history[0]["inputs"], {
            "namespace": "test", "profile": "16.2.0", "gdb": False, "image_tag": None,
            "kos_path": "/srv/kos", "kos_ref": None})
        header, footer = buildlog.read_log_fields(result["log_path"])
        self.assertEqual(header["input namespace"], "test")
        self.assertTrue(footer["failing step"].startswith("#7 [4/6] RUN make"))

    def test_log_setup_failure_does_not_block_later_builds(self):
        with patch.object(buildlog.BuildLog, "create", side_effect=RuntimeError("no home")):
            result = self.run_job(lambda _command, on_output, **_kwargs: on_output("ok"),
                                  "succeeded")
        self.assertIsNone(result["log_path"])
        self.assertIn("no home", result["log_error"])
        second = self.run_job(lambda _command, on_output, **_kwargs: None, "succeeded")
        self.manager.shutdown(timeout=5)
        self.assertIsNotNone(second["log_path"])

    def test_successful_job_has_no_summary(self):
        result = self.run_job(lambda _command, on_output, **_kwargs: on_output("ok"),
                              "succeeded")
        self.manager.shutdown(timeout=5)
        self.assertIsNone(result["summary"])
        self.assertIsNone(result["exit_code"])
        self.assertIn("# result: succeeded", Path(result["log_path"]).read_text(encoding="utf-8"))
        self.assertEqual(self.manager.history()[0]["state"], "succeeded")


if __name__ == "__main__":
    unittest.main()
