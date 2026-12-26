# ADR-0008: Python 3.15 for development and the installed app, 3.11 as the minimum

- **Status:** Accepted
- **Date:** 2026-12-26

## Context

The project ran on Python 3.11 everywhere, without anyone choosing it:

- **Development environment (`.venv`):** created with the build machine's `/usr/bin/python3`. That was 3.11.2 on Debian 12. Nothing pinned it.
- **System-wide install (`/usr/local/lib/dcdocker`):** `INSTALL_PYTHON ?= /usr/bin/python3`. The installed interpreter must be readable by every user, so the Makefile gives a path, not a version: with a version, uv could pick a Python under someone's home directory.
- **CI:** lint and tests on 3.11; the package job on 3.11 and 3.13. uv 0.12.11 is pinned in CI and in both Dockerfiles.
- **Package metadata:** `requires-python = ">=3.11"`.
- **Docker images:** run `source_build.py` with Alpine's own `python3`. They are unaffected, apart from the pinned uv binary they copy.

Python 3.15 is the current stable line (3.15.3 on python.org at the time of writing); 3.14 is at 3.14.11. uv 0.12.11 only offers 3.14.7 and a 3.15 release candidate, so it cannot fetch either current release. uv 0.14.0, the latest, offers both and accepts the existing `uv.lock` unchanged.

The full suite passes with no code change:

| Python | Run with | Tests | pylint |
|---|---|---|---|
| 3.15.3 | uv 0.14.0 | 359 OK | 10/10 |
| 3.15.0rc2 | uv 0.12.11, `DeprecationWarning` as error | 359 OK | 10/10 |
| 3.14.2 | `DeprecationWarning` as error | 359 OK | 10/10 |

Every dependency supports it: PySide6 and shiboken6 ship `cp310-abi3` wheels, and click, requests, pylint and ruff are pure Python or have current wheels.

Debian 12 has no Python 3.15 package. Options for the installed app:

1. **Keep `/usr/bin/python3`.** The install stays on whatever the distribution ships (3.11 on Debian 12).
2. **Require a system-wide 3.15** (built from source, or installed by the user under `/usr/local`). This is an extra manual step, and its result differs from one machine to the next.
3. **Bundle a standalone CPython 3.15** (the python-build-standalone build that uv installs, about 112 MB). The interpreter is relocatable: its RPATH is `$ORIGIN/../lib` and it links only against glibc, so no `ldconfig` is needed. The installed app then depends on neither the distribution's Python nor anything under `$HOME`.

For the minimum version:

1. **Raise `requires-python` to `>=3.15`.** This drops Debian 12, Debian 13 and Ubuntu 22.04/24.04 users who install from source. Nothing in the code needs a feature newer than 3.11.
2. **Keep `>=3.11`, and test it in CI.**

## Decision

- **uv:** 0.14.0 in CI and in both Dockerfiles.
- **Development:** `.python-version` pins `3.15`. uv downloads it when the system has none.
- **CI:**
  - pylint runs on 3.15.
  - The tests and package jobs run on 3.11 and 3.15. Each of these matrix jobs checks the Python it runs, because `.python-version` would otherwise win over the job's version.
- **Minimum:** `requires-python` stays `>=3.11`.
  - Ruff's `target-version = "py311"` and pylint's `py-version = "3.11"` reject syntax newer than 3.11.
  - Newer standard-library functions or arguments are caught only by the 3.11 test job, and only in code the tests run.
  - Raising the minimum is a separate, later decision.
- **Installed app:** option 3, as follows.
  - `make install-bundle` stages an exact patch release, e.g. `uv python install 3.15.3 --install-dir build/install/python-download --no-bin`, then moves it into the environment as `python/`. `--no-bin` keeps uv from adding a `python3.15` to `~/.local/bin`. The version is pinned in the Makefile and raised on purpose.
  - The environment's `bin/python` is a relative symlink to `../python/bin/python3.15`, so it works both in the stage and once installed.
  - `make install` copies the environment and the interpreter to `$(APPDIR)`. It then rewrites `pyvenv.cfg`'s absolute `home` to `$(APPDIR)/python/bin`, never to a `$(DESTDIR)` path.
  - Tcl/Tk, `tkinter`, `idlelib`, `ensurepip`, pip, `include/` and `share/man` are left out, about 27 MB; `share/terminfo` stays for curses and readline. The GUI uses Qt.
  - `INSTALL_PYTHON` defaults to empty, which means "bundle". Setting it to a path (`INSTALL_PYTHON=/usr/bin/python3`) uses that interpreter instead, as before.
  - Help ▸ About will show the Python version, so users can check which interpreter the app runs.
- **Checks:** the bundle check and `make test-package` prove that the installed environment's `bin/python` and `pyvenv.cfg` `home` point at `$(APPDIR)/python`, not at the staging directory, `$(DESTDIR)` or `~/.local/share/uv`. They check this for a `DESTDIR` install and a `PREFIX=$HOME/.local` install too.

## Consequences

- **Size:** the installed app grows by about 90 MB, from about 254 MB to about 345 MB. A CLI-only bundle (`INSTALL_EXTRAS=`) is about 95 MB instead of 5 MB.
- **Security updates:** distribution updates to `/usr/bin/python3` and OpenSSL no longer reach the installed app, and nothing updates or warns automatically. The maintainer follows CPython and OpenSSL advisories and raises the pinned patch release; users then rebuild the bundle and run `sudo make install`.
  - Downloads come from python-build-standalone through uv, which checks their SHA-256 digests.
  - TLS trust is unchanged: the bundled OpenSSL reads the system certificate store, and `requests` uses certifi.
- **Licences:** packages built with `DESTDIR` and shipped to others redistribute CPython and the libraries linked into it (OpenSSL, SQLite, libffi, xz, zlib, bzip2, mpdecimal, ncurses). They must include those licences. A local `sudo make install` is not redistribution.
- **Contributors:** those without 3.15 get it from uv automatically. They need uv 0.14.0 or newer to fetch 3.15.3.
- **Compatibility:** code must still run on 3.11. CI fails on newer syntax, and on newer library use in tested code.
