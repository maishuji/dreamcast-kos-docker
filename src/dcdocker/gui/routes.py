"""Request parsing and service dispatch for the local GUI API."""

from urllib.parse import parse_qs

from dcdocker import service


def _one(params, name, default=None):
    values = params.get(name, [])
    if len(values) > 1:
        raise service.ServiceInputError(f"{name} may be provided only once")
    return values[0] if values else default


def _boolean(params, name, default=False):
    value = _one(params, name)
    if value is None:
        return default
    if value.lower() in ("1", "true", "yes"):
        return True
    if value.lower() in ("0", "false", "no"):
        return False
    raise service.ServiceInputError(f"{name} must be a boolean")


def profile_query(query):
    """Resolve a profile catalog request from a URL query string."""
    params = parse_qs(query, keep_blank_values=True)
    return service.discover_profiles(
        kos_path=_one(params, "kos_path"),
        kos_ref=_one(params, "kos_ref"),
        refresh=_boolean(params, "refresh"),
    )


def snapshot_query(source, query):
    """Resolve a typed source-ref catalog request from a URL query string."""
    params = parse_qs(query, keep_blank_values=True)
    year = _one(params, "year")
    if year is not None:
        try:
            year = int(year)
        except ValueError as error:
            raise service.ServiceInputError("year must be an integer") from error
    return service.discover_snapshots(
        source, year=year, refresh=_boolean(params, "refresh")
    )


def plan_payload(payload):
    """Resolve an offline plan request."""
    return service.plan_build(payload)
