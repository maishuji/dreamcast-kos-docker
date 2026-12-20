"""Toolkit-neutral desktop logic: form state, validation, discovery and settings.

Nothing here imports Qt, so it is tested without a display and could serve
another toolkit (ADR-0001). The Qt window only displays this state and
forwards user actions.
"""

from dataclasses import asdict, dataclass, fields, replace
import json
import os
from pathlib import Path

from dcdocker import defaults, service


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

    def as_text(self):
        """Return the preview as plain text."""
        return (f"Image\n  {self.image}\n\nBase or source\n  {self.base}\n\n"
                f"Docker command\n  {self.command}\n")


def preview(state):
    """Plan the build without Git, Docker or network; raises ServiceInputError."""
    result = service.plan_build(payload(state))
    base = result.get("base_image") or result.get("source", {}).get("path", "")
    return Preview(result["plan"]["image"], base, result["plan"]["display_command"])


def discover_profiles(state, refresh=False):
    """Return profile names from the local checkout (toolchain) or the catalog.

    Runs network or filesystem access; call it off the UI thread.
    """
    kos_path = state.kos_path.strip() if state.build_type == TOOLCHAIN else ""
    entries = service.discover_profiles(kos_path=kos_path or None, refresh=refresh)
    return [entry["name"] for entry in entries]


def discover_refs(source, refresh=False):
    """Return ``(label, ref)`` choices for a source; call it off the UI thread."""
    entries = service.discover_snapshots(source, refresh=refresh)
    return [(f"{entry['ref']} ({entry['kind']})", entry["ref"]) for entry in entries]


def config_path():
    """Return ``$XDG_CONFIG_HOME/dcdocker/desktop.json`` (default ``~/.config``)."""
    config = os.environ.get("XDG_CONFIG_HOME", "")
    if not os.path.isabs(config):
        config = str(Path.home() / ".config")
    return Path(config) / "dcdocker" / "desktop.json"


def load_settings(path=None):
    """Return the saved form, or defaults when missing or unreadable (F12)."""
    path = config_path() if path is None else Path(path)
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return FormState()
    form = data.get("form") if isinstance(data, dict) else None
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


def save_settings(state, path=None):
    """Save the form atomically; return False when the file cannot be written."""
    path = config_path() if path is None else Path(path)
    data = {"version": SETTINGS_VERSION, "form": asdict(state)}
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
