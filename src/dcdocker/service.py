"""Structured build and discovery services shared by interactive clients."""

from dataclasses import asdict
from pathlib import Path

import click

from dcdocker import builds, docker, sources


class ServiceInputError(ValueError):
    """An input or upstream error suitable for presentation by a client."""


def _object(payload):
    if not isinstance(payload, dict):
        raise ServiceInputError("Request must be a JSON object")
    return payload


def _required_text(payload, name):
    value = payload.get(name)
    if not isinstance(value, str) or not value:
        raise ServiceInputError(f"{name} must be a non-empty string")
    return value


def _optional_text(payload, name, default=None):
    value = payload.get(name, default)
    if value is not None and (not isinstance(value, str) or not value):
        raise ServiceInputError(f"{name} must be a non-empty string or null")
    return value


def _boolean(payload, name, default=False):
    value = payload.get(name, default)
    if not isinstance(value, bool):
        raise ServiceInputError(f"{name} must be a boolean")
    return value


def _path(payload, name):
    value = _optional_text(payload, name)
    return None if value is None else Path(value).expanduser().resolve()


def _toolchain_spec(payload):
    return builds.ToolchainBuild(
        namespace=_required_text(payload, "namespace"),
        profile=_optional_text(payload, "profile", builds.defaults.DEFAULT_DC_CHAIN_PROFILE),
        gdb=_boolean(payload, "gdb"),
        image_tag=_optional_text(payload, "image_tag"),
    )


def toolchain_inputs(payload):
    """Return a validated toolchain spec and source selection for execution."""
    payload = _object(payload)
    spec = _toolchain_spec(payload)
    kos_path = _path(payload, "kos_path")
    kos_ref = _optional_text(payload, "kos_ref")
    if kos_path is not None and kos_ref is not None:
        raise ServiceInputError("kos_path conflicts with kos_ref")
    return spec, kos_path, kos_ref


def _full_image_spec(payload):
    return builds.FullImageBuild(
        namespace=_required_text(payload, "namespace"),
        profile=_optional_text(payload, "profile", builds.defaults.DEFAULT_DC_CHAIN_PROFILE),
        kos_ref=_optional_text(payload, "kos_ref", "master"),
        kos_ports_ref=_optional_text(payload, "kos_ports_ref", "master"),
        gldc_ref=_optional_text(payload, "gldc_ref", "master"),
        gdb=_boolean(payload, "gdb"),
        base_image=_optional_text(payload, "base_image"),
        image_tag=_optional_text(payload, "image_tag"),
        kos_origin=_optional_text(payload, "kos_origin", "auto"),
        kos_ports_origin=_optional_text(payload, "kos_ports_origin", "auto"),
        gldc_origin=_optional_text(payload, "gldc_origin", "auto"),
    )


def _full_image_sources(spec):
    origins, repositories = spec.resolved_origins(), spec.repositories()
    return {name: {"ref": ref, "origin": origins[name], "repository": repositories[name]}
            for name, ref, _origin in spec.selections()}


def full_image_inputs(payload):
    """Return a validated full-image specification for execution."""
    return _full_image_spec(_object(payload))


def _plan_payload(plan):
    return {
        "image": plan.image,
        "command": list(plan.command),
        "display_command": docker.display_command(plan.command),
    }


def _service_error(error):
    if isinstance(error, click.ClickException):
        return ServiceInputError(error.format_message())
    return error


def plan_build(payload):
    """Validate a client request and return a JSON-safe offline build plan.

    The placeholder paths deliberately avoid resource extraction, source access,
    network discovery, Git, and Docker. A caller can therefore use this function
    for a preview before it starts any external operation.
    """
    payload = _object(payload)
    build_type = payload.get("build_type")
    try:
        if build_type == "dc-chain":
            spec, local_path, kos_ref = toolchain_inputs(payload)
            source_path = local_path or Path("<fresh-kos>")
            plan = builds.plan_toolchain(spec, source_path)
            return {
                "build_type": build_type,
                "spec": asdict(spec),
                "source": {
                    "mode": "local" if local_path is not None else "fresh",
                    "path": str(source_path),
                    "requested_ref": kos_ref,
                },
                "plan": _plan_payload(plan),
            }
        if build_type == "kos-image":
            spec = _full_image_spec(payload)
            plan = builds.plan_full_image(spec, Path("<packaged-context>"))
            return {
                "build_type": build_type,
                "spec": asdict(spec),
                "base_image": builds.full_image_base(spec),
                "sources": _full_image_sources(spec),
                "plan": _plan_payload(plan),
            }
        raise ServiceInputError("build_type must be 'dc-chain' or 'kos-image'")
    except click.ClickException as error:
        raise _service_error(error) from error


def check_compatibility(payload):
    """Return ``{"status", "message"}`` for a kos-image request (network, PRD C1).

    ``status`` is ``ok``, ``warning`` or ``unknown``; it never blocks a build.
    """
    spec = full_image_inputs(payload)
    try:
        builds.plan_full_image(spec, Path("<packaged-context>"))
    except click.ClickException as error:
        raise _service_error(error) from error
    result = builds.check_compatibility(spec)
    return {"status": result.status, "message": result.message}


def discover_profiles(*, kos_path=None, kos_ref=None, refresh=False):
    """Return profile names from a local checkout or the remote catalog."""
    if kos_path is not None and kos_ref is not None:
        raise ServiceInputError("kos_path conflicts with kos_ref")
    if not isinstance(refresh, bool):
        raise ServiceInputError("refresh must be a boolean")
    try:
        if kos_path is not None:
            values = sources.list_toolchain_profiles(Path(kos_path).expanduser().resolve())
        else:
            values = sources.fetch_toolchain_profiles(kos_ref, refresh)
    except click.ClickException as error:
        raise _service_error(error) from error
    return [{"name": value} for value in values]


def discover_snapshots(source, *, year=None, refresh=False):
    """Return ``{"entries": [...], "errors": {...}}`` without presenting CLI menus.

    Entries are ``master``, the original releases and the fork snapshots, each
    with ``kind`` and ``origin``. ``errors`` names the group that failed, if one
    did; when every group fails, this raises (PRD R5).
    """
    if not isinstance(source, str) or source.lower() not in ("kos", "kos-ports", "gldc"):
        raise ServiceInputError("source must be 'kos', 'kos-ports', or 'gldc'")
    if year is not None and (not isinstance(year, int) or isinstance(year, bool)):
        raise ServiceInputError("year must be an integer or null")
    if not isinstance(refresh, bool):
        raise ServiceInputError("refresh must be a boolean")
    try:
        entries, errors = sources.discover_entries(
            source.lower(), year, use_cache=True, refresh=refresh
        )
    except click.ClickException as error:
        raise _service_error(error) from error
    return {"entries": [entry_payload(source.lower(), kind, ref) for kind, ref in entries],
            "errors": errors}


def entry_payload(source, kind, ref):
    """Describe one discovered ref, including the repository group it belongs to."""
    return {"source": source, "kind": kind, "ref": ref, "origin": sources.resolve_origin(ref)}
