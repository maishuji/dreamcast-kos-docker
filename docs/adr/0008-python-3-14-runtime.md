# ADR-0008: Python 3.14 for development and the installed app, 3.11 as the minimum

- **Status:** Accepted
- **Date:** 2026-12-26

## Context

The project runs on Python 3.11 everywhere today, without anyone choosing it:

- **Development environment (`.venv`):** uses the build machine's `/usr/bin/python3`. On Debian 12 that is 3.11.2.
- **System-wide install (`/usr/local/lib/dcdocker`):** uses `INSTALL_PYTHON ?= /usr/bin/python3`. The installed interpreter must be readable by every user, so the Makefile asks for a path rather than a version. With a version request, uv could pick a Python under someone's home directory.
- **CI:** lint and tests run on 3.11; the package job runs 3.11 and 3.13.
- **Package metadata:** `requires-python = ">=3.11"`.
- **Docker images:** run `source_build.py` with Alpine's own `python3`. They are unaffected by this decision.

Python 3.14 is the current release. The full suite passes on CPython 3.14.2 with `DeprecationWarning` treated as an error (359 tests), and pylint rates the code 10/10. Every dependency supports 3.14: PySide6 ships `cp310-abi3` wheels, and click, requests, pylint and ruff are current. No code change is needed.

Debian 12 has no Python 3.14 package. Options for the installed app:

1. **Keep `/usr/bin/python3`.** The install stays on whatever the distribution ships (3.11 on Debian 12).
2. **Require a system-wide 3.14** (built from source, or installed by the user under `/usr/local`). This is an extra manual step, and its result differs from one machine to the next.
3. **Bundle a standalone CPython 3.14** (the python-build-standalone build that uv installs, about 111 MB) inside `/usr/local/lib/dcdocker/python`. The venv is pointed at it after it is copied into place. The installed app then depends on neither the distribution's Python nor anything under `$HOME`.

For the minimum version:

1. **Raise `requires-python` to `>=3.14`.** This drops Debian 12 and Ubuntu 22.04/24.04 users who install from source. Nothing in the code needs a feature newer than 3.11.
2. **Keep `>=3.11`.** Test the minimum in CI and keep ruff's `target-version = "py311"`, so code that needs a newer Python fails lint.

## Decision

- **Development:** `.python-version` pins 3.14. uv provides it when the system does not.
- **CI:** lint and the main test job run on 3.14. A 3.11 job keeps the minimum tested. The package job covers 3.11 and 3.14.
- **Installed app:** option 3. `make install-bundle` stages a standalone CPython 3.14 next to the environment, and `make install` copies both and relinks the environment to the copied interpreter. `INSTALL_PYTHON=/usr/bin/python3` (or any other path) still selects an existing interpreter instead. Help ▸ About shows the Python version.
- **Minimum:** `requires-python` stays `>=3.11`, and ruff stays at `py311`. Raising it is a separate, later decision.

## Consequences

- The installed app grows by about 110 MB (from about 254 MB to about 365 MB). A CLI-only bundle (`INSTALL_EXTRAS=`) still works.
- Distribution security updates to `/usr/bin/python3` no longer reach the installed app. Updating it means rebuilding the bundle with a newer uv-managed 3.14 patch release, then `sudo make install`.
- The bundle check and `make test-package` must prove that the installed environment points at the copied interpreter, not at the staging directory or `~/.local/share/uv`.
- Contributors without 3.14 get it from uv automatically (`uv sync` downloads it).
- Code must still run on 3.11: CI fails if 3.12+ syntax or library features slip in.
