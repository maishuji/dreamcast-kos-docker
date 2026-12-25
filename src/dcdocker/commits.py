"""Newest commits of a source ref, from a shallow Git fetch (ADR-0007).

The Git protocol has no API quota and needs no credentials for public
repositories, so the desktop Sources tab can load a list on every ref choice.
Nothing here imports Qt; the fetcher is tested with a fake Git runner.
"""

from contextlib import suppress
from dataclasses import asdict, dataclass, replace
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
import threading
import time
from urllib.parse import urlsplit

import click

from dcdocker import defaults, sources, validation

SOURCE_KEYS = {"kos": "kos", "kos-ports": "kos_ports", "gldc": "gldc"}
COUNTS = (25, 50, 100)
DEFAULT_COUNT = 25
# How long a cached list stays fresh, by how fast the ref can move (PRD D3).
STABLE_TTL = 24 * 60 * 60  # Releases and dated snapshots.
BRANCH_TTL = 5 * 60  # master and other branches.
MISSING_TTL = 60  # Unknown refs, kept in memory only.
CACHE_VERSION = 1
FULL_SHA = re.compile(r"[0-9a-f]{40}")
SHORT_SHA = re.compile(r"[0-9a-f]{7,39}")
# Unit/record separators keep any subject or body parseable.
LOG_FORMAT = "%H%x1f%cI%x1f%aI%x1f%an%x1f%P%x1f%s%x1f%b%x1e"
EMPTY_HINT = "Choose or type a ref above to see its newest commits."
SHORT_SHA_HINT = ("Type the full 40-character commit ID: Git cannot fetch a commit "
                  "by a short ID.")


class CommitError(Exception):
    """A commit list could not be loaded; the message is shown as is."""

    def __init__(self, message, missing=False):
        super().__init__(message)
        self.missing = missing
        self.expires_at = 0.0  # Set when an unknown ref is cached (PRD D3).


@dataclass(frozen=True)
class Commit:
    """One commit as shown in a Sources panel."""

    sha: str
    committed: str  # ISO 8601 committer date.
    authored: str  # ISO 8601 author date.
    author: str
    parents: tuple
    subject: str
    body: str = ""

    @property
    def short(self):
        """The 7-character abbreviation."""
        return self.sha[:7]

    @property
    def merge(self):
        """True for a merge commit (more than one parent)."""
        return len(self.parents) > 1


@dataclass(frozen=True)
class CommitList:  # pylint: disable=too-many-instance-attributes
    """The newest commits of ``ref``; ``offline`` explains a fallback copy."""

    source: str
    ref: str
    origin: str
    repository: str
    count: int
    commits: tuple
    fetched_at: float
    offline: str = ""

    @property
    def newest(self):
        """The commit with the latest committer date, or None."""
        if not self.commits:
            return None
        return max(self.commits, key=lambda commit: _parse_date(commit.committed))


def check_ref(ref):
    """Return ``(message, is_error)`` when ``ref`` must not be fetched, else ``("", False)``.

    Runs before any request (PRD B3): an empty field and a short commit ID are
    hints; an invalid name is an error.
    """
    if not ref:
        return EMPTY_HINT, False
    if SHORT_SHA.fullmatch(ref):
        return SHORT_SHA_HINT, False
    try:
        validation.source_ref(ref, "ref")
    except click.BadParameter:
        return f"“{ref}” is not a valid branch, tag or commit name.", True
    return "", False


def ref_ttl(ref):
    """Seconds a cached list of ``ref`` stays fresh; None means forever."""
    if FULL_SHA.fullmatch(ref):
        return None
    if sources.RELEASE_TAG.fullmatch(ref) or sources.snapshot_date(ref):
        return STABLE_TTL
    return BRANCH_TTL


def repository_for(source, ref):
    """Return ``(origin, repository URL)`` a build of ``ref`` uses (ADR-0006)."""
    origin = sources.resolve_origin(ref)
    return origin, defaults.REPOSITORIES[SOURCE_KEYS[source]][origin]


def repository_label(repository):
    """``owner/name`` of a repository URL."""
    return urlsplit(repository).path.strip("/").removesuffix(".git")


def web_url(repository):
    """The repository's web page."""
    return repository.removesuffix(".git")


def commit_url(repository, sha):
    """The commit's web page on GitHub or GitLab."""
    separator = "/-/commit/" if urlsplit(repository).hostname == "gitlab.com" else "/commit/"
    return f"{web_url(repository)}{separator}{sha}"


def _parse_date(value):
    return datetime.fromisoformat(value)


def local_time(value):
    """An ISO date as ``YYYY-MM-DD HH:MM`` in local time."""
    return _parse_date(value).astimezone().strftime("%Y-%m-%d %H:%M")


def _plural(number, unit):
    return f"{number} {unit}{'' if number == 1 else 's'} ago"


def relative_age(value, now):
    """How long before ``now`` (a timestamp) the ISO date ``value`` is."""
    seconds = now - _parse_date(value).timestamp()
    if seconds < 60:
        return "just now"
    steps = ((3600, 60, "minute"), (86400, 3600, "hour"))
    for limit, size, unit in steps:
        if seconds < limit:
            return _plural(int(seconds // size), unit)
    days = int(seconds // 86400)
    if days == 1:
        return "yesterday"
    if days < 30:
        return _plural(days, "day")
    if days < 365:
        return _plural(days // 30, "month")
    return _plural(days // 365, "year")


def newest_text(commit_list, now):
    """Header text for the newest commit, e.g. ``Newest: 2026-12-25 14:02 (yesterday)``."""
    newest = commit_list.newest
    if newest is None:
        return "No commits"
    return (f"Newest: {local_time(newest.committed)} "
            f"({relative_age(newest.committed, now)})")


def parse_log(text):
    """Parse ``git log --format=LOG_FORMAT`` output."""
    found = []
    for record in text.split("\x1e"):
        record = record.lstrip("\n")
        if not record:
            continue
        fields = record.split("\x1f", 6)
        if len(fields) != 7 or not FULL_SHA.fullmatch(fields[0]):
            raise CommitError("Git returned an unexpected commit list.")
        sha, committed, authored, author, parents, subject, body = fields
        found.append(Commit(sha, committed, authored, author, tuple(parents.split()),
                            subject, body.strip()))
    return tuple(found)


def run_git(args, cwd=None):
    """Run Git without prompts, in English, bounded by the request timeout."""
    # GIT_TERMINAL_PROMPT alone still lets an askpass program open a dialog.
    environment = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_ASKPASS": "true",
                   "SSH_ASKPASS": "true", "GIT_SSH_COMMAND": "ssh -oBatchMode=yes",
                   "LC_ALL": "C"}
    return subprocess.run(["git", "-c", "credential.helper=", "-c", "core.askPass=true",
                           *args], cwd=cwd, env=environment, stdin=subprocess.DEVNULL,
                          capture_output=True, text=True, check=False,
                          timeout=defaults.REQUEST_TIMEOUT)


def _fetch_error(stderr, repository, ref):
    """Turn Git's stderr into the panel's wording (PRD D2)."""
    label = repository_label(repository)
    if "couldn't find remote ref" in stderr or "not our ref" in stderr:
        return CommitError(f"No branch, tag or commit named “{ref}” in {label}. "
                           "Check the spelling or use Discover.", missing=True)
    if "could not read Username" in stderr or "Repository not found" in stderr:
        return CommitError(f"The repository {label} was not found, or it is private.")
    if match := re.search(r"The requested URL returned error: (\d+)", stderr):
        return CommitError(f"{urlsplit(repository).hostname} refused the request "
                           f"(HTTP {match[1]}). Try again later.")
    if any(text in stderr for text in ("Could not resolve host", "unable to access",
                                       "Failed to connect")):
        return CommitError(f"Could not reach {urlsplit(repository).hostname}. "
                           "Check your connection and try again.")
    lines = [line.removeprefix("fatal: ") for line in stderr.splitlines() if line.strip()]
    detail = f": {lines[-1]}" if lines else "."
    return CommitError(f"Git could not fetch “{ref}” from {label}{detail}")


def fetch_live(repository, ref, count, runner=run_git):
    """Fetch the newest ``count`` commits of ``ref`` into a throwaway bare repository."""
    label = repository_label(repository)
    try:
        with TemporaryDirectory(prefix="dcdocker-commits-") as directory:
            runner(["init", "-q", "--bare", directory])
            fetched = runner(["fetch", "-q", f"--depth={count}", "--filter=tree:0",
                              "--no-tags", repository, ref], cwd=directory)
            if fetched.returncode != 0:
                raise _fetch_error(fetched.stderr or "", repository, ref)
            log = runner(["log", f"-n{count}", f"--format={LOG_FORMAT}", "FETCH_HEAD"],
                         cwd=directory)
            if log.returncode != 0:
                raise CommitError(f"Git could not list the commits of “{ref}” in {label}.")
            return parse_log(log.stdout)
    except FileNotFoundError as error:
        raise CommitError("Git is not installed, so commits cannot be listed.") from error
    except subprocess.TimeoutExpired as error:
        raise CommitError(f"Fetching “{ref}” from {label} timed out after "
                          f"{defaults.REQUEST_TIMEOUT} seconds. Try again later.") from error


# Cache ---------------------------------------------------------------------

_MEMORY = {}
_LOCK = threading.Lock()


def _key(repository, ref, count):
    return f"{repository}\n{ref}\n{count}"


def _disk_path(key):
    digest = hashlib.sha256(key.encode("utf-8")).hexdigest()
    return Path(sources.cache_directory()) / f"commits-{digest}.json"


def _fresh(fetched_at, ttl, now):
    return ttl is None or 0 <= now - fetched_at < ttl


def _read_disk(key, source):
    """Return the cached list for ``key``, whatever its age, or None."""
    try:
        data = json.loads(_disk_path(key).read_text(encoding="utf-8"))
        if data["version"] != CACHE_VERSION or data["key"] != key:
            return None
        if any(not isinstance(item.get("parents"), list) for item in data["commits"]):
            return None
        found = tuple(Commit(**{**item, "parents": tuple(item["parents"])})
                      for item in data["commits"])
        if any(not isinstance(value, str) for commit in found
               for value in (commit.sha, commit.committed, commit.authored, commit.author,
                             commit.subject, commit.body, *commit.parents)):
            return None
        for commit in found:  # Bad dates would fail later, on the UI thread.
            _parse_date(commit.committed)
            _parse_date(commit.authored)
        return CommitList(source, data["ref"], data["origin"], data["repository"],
                          int(data["count"]), found, float(data["fetched_at"]))
    except (OSError, TypeError, ValueError, KeyError):
        return None


def _write_disk(key, result):
    path = _disk_path(key)
    temporary = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    data = {"version": CACHE_VERSION, "key": key, "ref": result.ref, "origin": result.origin,
            "repository": result.repository, "count": result.count,
            "fetched_at": result.fetched_at,
            "commits": [asdict(commit) for commit in result.commits]}
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary.write_text(json.dumps(data, sort_keys=True) + "\n", encoding="utf-8")
        os.replace(temporary, path)
    except OSError:  # A read-only cache must not stop the list from showing.
        with suppress(OSError):
            temporary.unlink(missing_ok=True)


def clear_memory_cache():
    """Forget in-memory results (tests and a fresh session)."""
    with _LOCK:
        _MEMORY.clear()


def _cached(key, source, ttl, now):
    with _LOCK:
        entry = _MEMORY.get(key)
    if entry is not None:
        if isinstance(entry, CommitError):
            if now < entry.expires_at:
                raise CommitError(str(entry), missing=True)
        elif _fresh(entry.fetched_at, ttl, now):
            return entry
    stored = _read_disk(key, source)
    if stored is not None and _fresh(stored.fetched_at, ttl, now):
        with _LOCK:
            _MEMORY[key] = stored
        return stored
    return None


def _fallback(error, key, source, now):
    """After a failed fetch: remember an unknown ref, or return an older copy."""
    if error.missing:
        error.expires_at = now + MISSING_TTL
        with _LOCK:
            _MEMORY[key] = error
        raise error
    with _LOCK:
        remembered = _MEMORY.get(key)
    stored = remembered if isinstance(remembered, CommitList) else _read_disk(key, source)
    if stored is None:
        raise error
    fetched = datetime.fromtimestamp(stored.fetched_at).astimezone().isoformat()
    return replace(stored, offline=f"{error} Showing the copy fetched "
                                   f"{relative_age(fetched, now)}.")


# pylint: disable-next=too-many-arguments
def fetch_commits(source, ref, count=DEFAULT_COUNT, *, refresh=False, runner=run_git,
                  clock=time.time):
    """Return the newest ``count`` commits of ``ref`` for ``source``; raises CommitError.

    Runs Git over the network unless a fresh cached copy exists; call it off
    the UI thread. ``refresh`` bypasses the cache (PRD B6). When the fetch
    fails for any reason but an unknown ref, an older copy is returned with
    ``offline`` set (PRD D3).
    """
    if check_ref(ref)[0]:
        raise CommitError(check_ref(ref)[0])
    origin, repository = repository_for(source, ref)
    key, now = _key(repository, ref, count), clock()
    if not refresh:
        cached = _cached(key, source, ref_ttl(ref), now)
        if cached is not None:
            return cached
    try:
        found = fetch_live(repository, ref, count, runner)
    except CommitError as error:
        return _fallback(error, key, source, now)
    result = CommitList(source, ref, origin, repository, count, found, now)
    with _LOCK:
        _MEMORY[key] = result
    _write_disk(key, result)
    return result
