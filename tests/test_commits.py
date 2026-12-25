"""Commit lists from a shallow Git fetch (ADR-0007); Git is faked, no network."""

# pylint: disable=missing-function-docstring

from datetime import datetime, timezone
import os
from pathlib import Path
import subprocess
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from dcdocker import commits

SHA_A = "a" * 40
SHA_B = "b" * 40
SHA_C = "c" * 40


def record(sha, committed, subject, parents=(), body=""):
    fields = (sha, committed, committed, "Ada", " ".join(parents), subject, body)
    return "\x1f".join(fields) + "\x1e\n"


LOG = (record(SHA_A, "2026-12-25T07:07:00+00:00", "utils: drop | old “tools”, 100%",
              parents=(SHA_B,), body="Longer\nbody\n")
       + record(SHA_B, "2026-12-24T20:31:00+01:00", "Merge branch 'x'",
                parents=(SHA_C, "d" * 40))
       + record(SHA_C, "2026-12-20T18:14:00+00:00", "init"))


class FakeGit:
    """Answers ``init``, ``fetch`` and ``log`` like Git; records each call."""

    def __init__(self, log=LOG, fetch_error="", raises=None):
        self.calls = []
        self.log, self.fetch_error, self.raises = log, fetch_error, raises

    def __call__(self, args, cwd=None):
        self.calls.append(list(args))
        if self.raises is not None:
            raise self.raises
        if args[0] == "fetch" and self.fetch_error:
            return subprocess.CompletedProcess(args, 128, "", self.fetch_error)
        output = self.log if args[0] == "log" else ""
        return subprocess.CompletedProcess(args, 0, output, "")

    @property
    def fetches(self):
        return [call for call in self.calls if call[0] == "fetch"]


class Clock:  # pylint: disable=too-few-public-methods
    """A settable time.time()."""

    def __init__(self, now=1_798_200_000.0):
        self.now = now

    def __call__(self):
        return self.now


class CommitTests(unittest.TestCase):  # pylint: disable=too-many-public-methods
    """Parsing, wording, repositories and the cache."""

    def setUp(self):
        directory = TemporaryDirectory()  # pylint: disable=consider-using-with
        self.addCleanup(directory.cleanup)
        self.cache = Path(directory.name)
        patcher = patch.dict(os.environ, {"XDG_CACHE_HOME": directory.name})
        patcher.start()
        self.addCleanup(patcher.stop)
        commits.clear_memory_cache()
        self.addCleanup(commits.clear_memory_cache)
        self.clock = Clock()

    def fetch(self, source="kos", ref="25DEC26", git=None, **options):
        git = git or FakeGit()
        return commits.fetch_commits(source, ref, runner=git, clock=self.clock,
                                     **options), git

    def test_parse_log_keeps_any_subject_and_detects_merges(self):
        parsed = commits.parse_log(LOG)
        self.assertEqual([commit.sha for commit in parsed], [SHA_A, SHA_B, SHA_C])
        self.assertEqual(parsed[0].subject, "utils: drop | old “tools”, 100%")
        self.assertEqual(parsed[0].body, "Longer\nbody")
        self.assertEqual(parsed[0].short, "aaaaaaa")
        self.assertFalse(parsed[0].merge)
        self.assertTrue(parsed[1].merge)
        self.assertEqual(parsed[2].parents, ())

    def test_parse_log_rejects_garbage(self):
        with self.assertRaises(commits.CommitError):
            commits.parse_log("not a commit\x1e")

    def test_fetch_is_shallow_treeless_and_uses_the_resolved_repository(self):
        result, git = self.fetch()
        self.assertEqual(git.calls[0][:3], ["init", "-q", "--bare"])
        fetch = git.fetches[0]
        self.assertIn("--depth=25", fetch)
        self.assertIn("--filter=tree:0", fetch)
        self.assertIn("--no-tags", fetch)
        self.assertEqual(fetch[-2:], ["https://github.com/maishuji/KallistiOS.git", "25DEC26"])
        self.assertEqual(git.calls[-1][-1], "FETCH_HEAD")
        self.assertEqual((result.origin, result.count, len(result.commits)), ("fork", 25, 3))

    def test_master_and_releases_come_from_the_original_repositories(self):
        cases = {("kos", "master"): "https://github.com/KallistiOS/KallistiOS.git",
                 ("kos-ports", "v2.2.2"): "https://github.com/KallistiOS/kos-ports.git",
                 ("gldc", "release/25DEC26"): "https://gitlab.com/quentin.cartier.dev/GLdc.git"}
        for (source, ref), repository in cases.items():
            with self.subTest(source=source, ref=ref):
                _result, git = self.fetch(source, ref, count=50)
                self.assertEqual(git.fetches[0][-2], repository)
                self.assertIn("--depth=50", git.fetches[0])

    def test_newest_is_the_latest_committer_date(self):
        result, _git = self.fetch()
        self.assertEqual(result.newest.sha, SHA_A)
        self.assertTrue(commits.newest_text(result, self.clock.now).startswith("Newest: "))

    def test_memory_and_disk_cache_serve_repeats(self):
        self.fetch()
        _result, git = self.fetch()
        self.assertEqual(git.calls, [])
        commits.clear_memory_cache()
        result, git = self.fetch()
        self.assertEqual(git.calls, [])  # From the disk copy.
        self.assertEqual(result.newest.sha, SHA_A)
        self.assertEqual(len(list(self.cache.glob("dcdocker/commits-*.json"))), 1)

    def test_refresh_bypasses_the_cache(self):
        self.fetch()
        _result, git = self.fetch(refresh=True)
        self.assertEqual(len(git.fetches), 1)

    def test_ttl_depends_on_the_kind_of_ref(self):
        cases = (("master", commits.BRANCH_TTL), ("25DEC26", commits.STABLE_TTL),
                 ("v2.2.2", commits.STABLE_TTL))
        for ref, ttl in cases:
            with self.subTest(ref=ref):
                commits.clear_memory_cache()
                start = self.clock.now
                self.fetch(ref=ref)
                self.clock.now = start + ttl - 1
                self.assertEqual(self.fetch(ref=ref)[1].calls, [])
                self.clock.now = start + ttl + 1
                self.assertEqual(len(self.fetch(ref=ref)[1].fetches), 1)
        self.assertIsNone(commits.ref_ttl(SHA_A))
        self.assertEqual(commits.ref_ttl("release/25DEC26"), commits.STABLE_TTL)
        self.assertEqual(commits.ref_ttl("feature/x"), commits.BRANCH_TTL)

    def test_full_commit_ids_are_cached_forever(self):
        self.fetch(ref=SHA_A)
        self.clock.now += 10 * 365 * 86400
        self.assertEqual(self.fetch(ref=SHA_A)[1].calls, [])

    def test_unknown_ref_wording_and_one_minute_memory(self):
        missing = FakeGit(fetch_error="fatal: couldn't find remote ref NOPE99\n")
        with self.assertRaises(commits.CommitError) as caught:
            self.fetch(ref="NOPE99", git=missing)
        self.assertEqual(str(caught.exception),
                         "No branch, tag or commit named “NOPE99” in maishuji/KallistiOS. "
                         "Check the spelling or use Discover.")
        self.assertTrue(caught.exception.missing)
        self.clock.now += commits.MISSING_TTL - 1
        again = FakeGit()
        with self.assertRaises(commits.CommitError):
            self.fetch(ref="NOPE99", git=again)
        self.assertEqual(again.calls, [])
        self.clock.now += 2
        self.assertEqual(len(self.fetch(ref="NOPE99", git=again)[1].fetches), 1)

    def test_unknown_commit_id_is_reported_as_unknown(self):
        git = FakeGit(fetch_error="fatal: remote error: upload-pack: not our ref " + SHA_A)
        with self.assertRaises(commits.CommitError) as caught:
            self.fetch(ref=SHA_A, git=git)
        self.assertTrue(caught.exception.missing)

    def test_network_errors_name_the_host(self):
        cases = {
            "fatal: unable to access 'x': Could not resolve host: github.com":
                "Could not reach github.com. Check your connection and try again.",
            "fatal: could not read Username for 'https://github.com': terminal prompts disabled":
                "The repository maishuji/KallistiOS was not found, or it is private.",
            "fatal: something else\n": "Git could not fetch “25DEC26” from "
                                       "maishuji/KallistiOS: something else",
        }
        for stderr, message in cases.items():
            with self.subTest(stderr=stderr), self.assertRaises(commits.CommitError) as caught:
                self.fetch(git=FakeGit(fetch_error=stderr), refresh=True)
            self.assertEqual(str(caught.exception), message)

    def test_failed_fetch_falls_back_to_an_older_copy(self):
        self.fetch(ref="master")
        commits.clear_memory_cache()
        self.clock.now += 2 * 3600
        offline = FakeGit(fetch_error="fatal: unable to access: Could not resolve host: x")
        result, _git = self.fetch(ref="master", git=offline)
        self.assertEqual(result.newest.sha, SHA_A)
        self.assertIn("Could not reach github.com", result.offline)
        self.assertIn("Showing the copy fetched 2 hours ago.", result.offline)

    def test_timeout_and_missing_git(self):
        timeout = FakeGit(raises=subprocess.TimeoutExpired(["git"], 30))
        with self.assertRaises(commits.CommitError) as caught:
            self.fetch(git=timeout)
        self.assertIn("timed out after 30 seconds", str(caught.exception))
        with self.assertRaises(commits.CommitError) as caught:
            self.fetch(git=FakeGit(raises=FileNotFoundError("git")))
        self.assertEqual(str(caught.exception),
                         "Git is not installed, so commits cannot be listed.")

    def test_refs_are_checked_before_any_request(self):
        self.assertEqual(commits.check_ref(""), (commits.EMPTY_HINT, False))
        self.assertEqual(commits.check_ref("5975ede"), (commits.SHORT_SHA_HINT, False))
        self.assertTrue(commits.check_ref("bad..ref")[1])
        self.assertEqual(commits.check_ref("25DEC26"), ("", False))
        self.assertEqual(commits.check_ref(SHA_A), ("", False))
        git = FakeGit()
        for ref in ("", "5975ede", "bad..ref"):
            with self.subTest(ref=ref), self.assertRaises(commits.CommitError):
                self.fetch(ref=ref, git=git)
        self.assertEqual(git.calls, [])

    def test_corrupt_disk_cache_is_ignored(self):
        self.fetch()
        commits.clear_memory_cache()
        for path in self.cache.glob("dcdocker/commits-*.json"):
            path.write_text("{not json", encoding="utf-8")
        self.assertEqual(len(self.fetch()[1].fetches), 1)

    def test_git_never_prompts_for_credentials(self):
        with patch("dcdocker.commits.subprocess.run") as run:
            commits.run_git(["fetch", "x"])
        options = run.call_args.kwargs
        self.assertEqual(options["env"]["GIT_TERMINAL_PROMPT"], "0")
        self.assertEqual(options["env"]["GIT_ASKPASS"], "true")
        self.assertEqual(options["env"]["SSH_ASKPASS"], "true")
        self.assertIn("BatchMode=yes", options["env"]["GIT_SSH_COMMAND"])
        self.assertIs(options["stdin"], subprocess.DEVNULL)
        self.assertIn("core.askPass=true", run.call_args.args[0])

    def test_http_errors_are_not_connection_errors(self):
        stderr = "fatal: unable to access 'x': The requested URL returned error: 429\n"
        with self.assertRaises(commits.CommitError) as caught:
            self.fetch(git=FakeGit(fetch_error=stderr))
        self.assertEqual(str(caught.exception),
                         "github.com refused the request (HTTP 429). Try again later.")

    def test_short_hex_names_are_fetched_like_branches(self):
        self.assertEqual(commits.check_ref("cafe"), ("", False))
        self.assertEqual(len(self.fetch(ref="cafe")[1].fetches), 1)

    def test_cached_unknown_ref_raises_a_fresh_error(self):
        missing = FakeGit(fetch_error="fatal: couldn't find remote ref NOPE99\n")
        with self.assertRaises(commits.CommitError):
            self.fetch(ref="NOPE99", git=missing)
        raised = []
        for _attempt in range(2):
            with self.assertRaises(commits.CommitError) as caught:
                self.fetch(ref="NOPE99", git=FakeGit())
            raised.append(caught.exception)
        self.assertIsNot(raised[0], raised[1])
        self.assertTrue(raised[1].missing)

    def test_failed_reload_falls_back_to_the_memory_copy(self):
        with patch("dcdocker.commits._write_disk"):  # A read-only cache directory.
            self.fetch(ref="master")
        offline = FakeGit(fetch_error="fatal: unable to access: Could not resolve host: x")
        result, _git = self.fetch(ref="master", git=offline, refresh=True)
        self.assertEqual(result.newest.sha, SHA_A)
        self.assertIn("Showing the copy fetched just now.", result.offline)

    def test_disk_copy_with_bad_dates_is_ignored(self):
        self.fetch()
        commits.clear_memory_cache()
        for path in self.cache.glob("dcdocker/commits-*.json"):
            path.write_text(path.read_text(encoding="utf-8").replace(
                "2026-12-25T07:07:00+00:00", "yesterday"), encoding="utf-8")
        self.assertEqual(len(self.fetch()[1].fetches), 1)

    def test_web_links(self):
        self.assertEqual(commits.commit_url("https://github.com/o/r.git", SHA_A),
                         f"https://github.com/o/r/commit/{SHA_A}")
        self.assertEqual(commits.commit_url("https://gitlab.com/o/r.git", SHA_A),
                         f"https://gitlab.com/o/r/-/commit/{SHA_A}")
        self.assertEqual(commits.web_url("https://github.com/maishuji/kos-ports"),
                         "https://github.com/maishuji/kos-ports")
        self.assertEqual(commits.repository_label("https://gitlab.com/simulant/GLdc.git"),
                         "simulant/GLdc")

    def test_relative_age(self):
        now = 1_798_200_000.0
        cases = ((30, "just now"), (60, "1 minute ago"), (7200, "2 hours ago"),
                 (86400, "yesterday"), (5 * 86400, "5 days ago"), (65 * 86400, "2 months ago"),
                 (800 * 86400, "2 years ago"), (-100, "just now"))
        for seconds, text in cases:
            with self.subTest(seconds=seconds):
                when = datetime.fromtimestamp(now - seconds, timezone.utc).isoformat()
                self.assertEqual(commits.relative_age(when, now), text)


if __name__ == "__main__":
    unittest.main()
