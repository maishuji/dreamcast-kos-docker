"""Toolkit-neutral desktop logic: form state, validation, discovery and settings.

Nothing here imports Qt, so it is tested without a display and could serve
another toolkit (ADR-0001). The Qt window only displays this state and
forwards user actions.
"""

from dataclasses import asdict, dataclass, fields, replace
import json
import os
from pathlib import Path

from dcdocker import commits, defaults, service, sources
from dcdocker.desktop import themes


TOOLCHAIN = "dc-chain"
FULL_IMAGE = "kos-image"
BUILD_TYPES = ((TOOLCHAIN, "Compiler toolchain"), (FULL_IMAGE, "Complete KOS image"))
SNAPSHOT_SOURCES = (("kos", "KOS ref"), ("kos-ports", "kos-ports ref"), ("gldc", "GLdc ref"))
SETTINGS_VERSION = 1


@dataclass(frozen=True)
class FormState:  # pylint: disable=too-many-instance-attributes
    """Everything the build form holds; empty strings mean "not set"."""

    build_type: str = TOOLCHAIN
    namespace: str = ""
    gdb: bool = False
    profile: str = defaults.DEFAULT_DC_CHAIN_PROFILE
    kos_path: str = ""
    kos_ref: str = "master"
    kos_ports_ref: str = "master"
    gldc_ref: str = "master"
    base_image: str = ""


def visible_fields(build_type):
    """Return the form fields that apply to ``build_type``."""
    common = ("build_type", "namespace", "gdb", "profile")
    if build_type == TOOLCHAIN:
        return common + ("kos_path",)
    return common + ("kos_ref", "kos_ports_ref", "gldc_ref", "base_image")


def payload(state):
    """Return the service request for ``state``, like the browser GUI sends."""
    request = {
        "build_type": state.build_type,
        "namespace": state.namespace.strip(),
        "profile": state.profile.strip(),
        "gdb": state.gdb,
    }
    names = ("kos_path",) if state.build_type == TOOLCHAIN else (
        "kos_ref", "kos_ports_ref", "gldc_ref", "base_image")
    for name in names:
        value = getattr(state, name).strip()
        if value:
            request[name] = value
    return request


@dataclass(frozen=True)
class Preview:
    """A plan preview ready for display."""

    image: str
    base: str
    command: str
    sources: tuple = ()

    def as_text(self):
        """Return the preview as plain text."""
        text = f"Image\n  {self.image}\n\nBase or source\n  {self.base}\n\n"
        if self.sources:
            text += "Sources\n" + "".join(f"  {line}\n" for line in self.sources) + "\n"
        return text + f"Docker command\n  {self.command}\n"


def preview(state):
    """Plan the build without Git, Docker or network; raises ServiceInputError."""
    result = service.plan_build(payload(state))
    base = result.get("base_image") or result.get("source", {}).get("path", "")
    labels = {"kos": "KOS", "kos_ports": "kos-ports", "gldc": "GLdc"}
    lines = tuple(f"{labels[name]}: {source['ref']} from {source['repository']}"
                  for name, source in result.get("sources", {}).items())
    return Preview(result["plan"]["image"], base, result["plan"]["display_command"], lines)


def check_compatibility(state):
    """Return the KOS / kos-ports check for a kos-image form, else None (network).

    Call it off the UI thread. The result dict has ``status`` (ok, warning or
    unknown) and ``message``; it never blocks a build (PRD C1).
    """
    if state.build_type != FULL_IMAGE:
        return None
    return service.check_compatibility(payload(state))


@dataclass(frozen=True)
class Discovery:
    """Discovered choices; ``offline`` holds the fetch error when they came from the cache."""
    choices: list
    offline: str = ""

    @property
    def count(self):
        """Number of selectable choices (headings excluded)."""
        return sum(1 for choice in self.choices
                   if not (isinstance(choice, tuple) and choice[1] is None))


def _live_or_cached(live, cached):
    """Fetch live so new tags appear at once, else fall back to a fresh cache entry.

    Clicking Discover is an explicit request for current data, so the one-hour
    catalog cache must not hide a tag pushed minutes ago.  When the fetch fails,
    a cache entry younger than the TTL is shown, labeled as offline.  The
    fallback only reads the cache: it never makes a second network request.
    """
    try:
        return live(), ""
    except service.ServiceInputError as error:
        values = cached()
        if not values:
            raise
        return values, str(error)


def discover_profiles(state):
    """Return profile names from the local checkout (toolchain) or the catalog.

    Runs network or filesystem access; call it off the UI thread.
    """
    kos_path = state.kos_path.strip() if state.build_type == TOOLCHAIN else ""
    if kos_path:
        names = [entry["name"] for entry in service.discover_profiles(kos_path=kos_path)]
        return Discovery(names)
    names, offline = _live_or_cached(
        lambda: [entry["name"] for entry in service.discover_profiles(refresh=True)],
        sources.cached_toolchain_profiles)
    return Discovery(list(names), offline)


RELEASES_HEADING = "Original releases"
SNAPSHOTS_HEADING = "Fork snapshots"


def ref_choices(entries):
    """Turn ordered ``(kind, ref)`` entries into labelled choices with group headings.

    A heading is a ``(text, None)`` choice; the window shows it as a
    non-selectable row (PRD R3).
    """
    choices, headed = [], set()
    for kind, ref in entries:
        if ref == "master":
            choices.append(("master (original)", ref))
            continue
        heading = RELEASES_HEADING if kind == "release" else SNAPSHOTS_HEADING
        if heading not in headed:
            headed.add(heading)
            choices.append((heading, None))
        label = "release" if kind == "release" else "snapshot"
        choices.append((f"{ref} ({label})", ref))
    return choices


def discover_refs(source):
    """Return labelled ref choices for a source; call it off the UI thread.

    Every group is fetched live. A group that fails is filled from its fresh
    cache entry, if any, and its error is reported in ``offline`` (PRD R5).
    """
    try:
        result = service.discover_snapshots(source, refresh=True)
    except service.ServiceInputError as error:
        cached = sources.cached_snapshot_entries(source)
        if not cached:
            raise
        return Discovery(ref_choices(cached), str(error))
    entries = [(entry["kind"], entry["ref"]) for entry in result["entries"]]
    failed = [(group, message) for group, message in result["errors"].items() if message]
    for group, _message in failed:
        entries += sources.cached_group_entries(source, group)
    names = {"releases": RELEASES_HEADING, "snapshots": SNAPSHOTS_HEADING}
    return Discovery(ref_choices(sources.newest_first(entries)),
                     " ".join(f"{names[group]}: {message}" for group, message in failed))


def load_commits(source, ref, count=commits.DEFAULT_COUNT, refresh=False):
    """Return a commits.CommitList for the Sources tab (network; ADR-0007).

    Call it off the UI thread; raises commits.CommitError with a user-facing message.
    """
    return commits.fetch_commits(source, ref, count, refresh=refresh)


def _header_value(text):
    return {"None": None, "True": True, "False": False}.get(text, text)


def history_inputs(record, header=None):
    """Return the inputs of a past build: the history record, else its log header.

    Records written before the history saved inputs fall back to the log's
    ``# input …`` lines (PRD F11).
    """
    inputs = record.get("inputs") if isinstance(record, dict) else None
    if isinstance(inputs, dict) and inputs:
        return dict(inputs)
    header = header or {}
    found = {key[len("input "):]: _header_value(value)
             for key, value in header.items() if key.startswith("input ")}
    if "kos source" in header:
        path = header["kos source"]
        found["kos_path"] = None if path.startswith("<") else path
    if "kos ref" in header:
        found["kos_ref"] = _header_value(header["kos ref"])
    return found


def form_from_history(record, current, header=None):
    """Return ``current`` with a past build's settings, or None when unknown.

    Only the fields of that build's type change; an input the build left
    unset (``None``) clears a text field.
    """
    build_type = record.get("build_type") if isinstance(record, dict) else None
    if not isinstance(build_type, str) or build_type not in dict(BUILD_TYPES):
        return None
    inputs = history_inputs(record, header)
    if not inputs:
        return None
    state = replace(current, build_type=build_type)
    applied = False
    for name in visible_fields(build_type)[1:]:
        if name not in inputs:
            continue
        value = inputs[name]
        default = getattr(FormState(), name)
        if value is None and isinstance(default, str):
            value = ""
        if isinstance(value, type(default)):
            state = replace(state, **{name: value})
            applied = True
    return state if applied else None


# Inputs the form cannot hold, with the value the form always builds with.
FORM_DEFAULTS = {"image_tag": None, "kos_origin": "auto", "kos_ports_origin": "auto",
                 "gldc_origin": "auto"}


def unapplied_inputs(record, header=None):
    """Return ``name=value`` texts of a past build's inputs the form cannot repeat."""
    inputs = history_inputs(record, header)
    skipped = [f"{name}={inputs[name]}" for name, default in FORM_DEFAULTS.items()
               if inputs.get(name) not in (default, None, "")]
    # The desktop toolchain build uses a local KOS path or a fresh master clone.
    if record.get("build_type") == TOOLCHAIN and inputs.get("kos_ref"):
        skipped.append(f"kos_ref={inputs['kos_ref']}")
    return skipped


def config_path():
    """Return ``$XDG_CONFIG_HOME/dcdocker/desktop.json`` (default ``~/.config``)."""
    config = os.environ.get("XDG_CONFIG_HOME", "")
    if not os.path.isabs(config):
        config = str(Path.home() / ".config")
    return Path(config) / "dcdocker" / "desktop.json"


def _read_settings(path):
    """Return the settings file as a dict; {} when missing or unreadable."""
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def load_settings(path=None):
    """Return the saved form, or defaults when missing or unreadable (F12)."""
    path = config_path() if path is None else Path(path)
    form = _read_settings(path).get("form")
    if not isinstance(form, dict):
        return FormState()
    state = FormState()
    for item in fields(FormState):
        value = form.get(item.name)
        if isinstance(value, type(getattr(state, item.name))):
            state = replace(state, **{item.name: value})
    if state.build_type not in dict(BUILD_TYPES):
        state = replace(state, build_type=TOOLCHAIN)
    return state


@dataclass(frozen=True)
class Preferences:
    """Theme and window state saved next to the form (PRD T2, U6)."""

    theme: str = themes.SYSTEM
    geometry: str = ""
    splitter: tuple = ()
    sources_splitter: tuple = ()
    history_splitter: tuple = ()
    commit_count: int = commits.DEFAULT_COUNT


def _splitter_sizes(value, panes=2):
    if (isinstance(value, list) and len(value) == panes
            and all(isinstance(size, int) and not isinstance(size, bool)
                    and 0 <= size < 100_000 for size in value)):
        return tuple(value)
    return ()


def _commit_count(value):
    if type(value) is int and value in commits.COUNTS:  # pylint: disable=unidiomatic-typecheck
        return value  # Not a bool or a float.
    return commits.DEFAULT_COUNT


def load_preferences(path=None):
    """Return saved preferences; invalid values fall back to defaults."""
    path = config_path() if path is None else Path(path)
    data = _read_settings(path)
    window = data.get("window") if isinstance(data.get("window"), dict) else {}
    geometry = window.get("geometry")
    return Preferences(
        theme=themes.normalize(data.get("theme")),
        geometry=geometry if isinstance(geometry, str) else "",
        splitter=_splitter_sizes(window.get("splitter")),
        sources_splitter=_splitter_sizes(window.get("sources_splitter"), 3),
        history_splitter=_splitter_sizes(window.get("history_splitter")),
        commit_count=_commit_count(data.get("commit_count")),
    )


def save_settings(state, path=None, preferences=None):
    """Save the form (and preferences, if given) atomically.

    Other top-level keys already in the file are kept, so saving the form
    never drops the theme or window state. Returns False when the file cannot
    be written.
    """
    path = config_path() if path is None else Path(path)
    data = _read_settings(path)
    data.update({"version": SETTINGS_VERSION, "form": asdict(state)})
    if preferences is not None:
        data["theme"] = themes.normalize(preferences.theme)
        data["window"] = {"geometry": preferences.geometry,
                          "splitter": list(preferences.splitter),
                          "sources_splitter": list(preferences.sources_splitter),
                          "history_splitter": list(preferences.history_splitter)}
        data["commit_count"] = preferences.commit_count
    temporary = path.with_name(f"{path.name}.{os.getpid()}.tmp")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n",
                             encoding="utf-8")
        temporary.replace(path)
    except OSError:
        try:
            temporary.unlink(missing_ok=True)
        except OSError:
            pass
        return False
    return True
