# Development guide

This document contains repository-maintainer instructions. Normal users only
need the [README Quick Start](../README.md#quick-start).

## Development environment

Install [uv](https://docs.astral.sh/uv/getting-started/installation/) and the
repository dependencies. Development uses Python 3.15, pinned in
`.python-version`; uv downloads it when the system has no 3.15. The code must
still run on Python 3.11, the supported minimum (ADR-0008). Ruff and pylint
reject syntax newer than 3.11; newer standard-library functions are caught only
by the 3.11 test job in CI, so cover new code with tests. pylint's
`py-version = "3.11"` also means it does not report APIs deprecated in 3.12 or
later; run the tests with `-W error::DeprecationWarning` on 3.15 when touching
standard-library calls. uv 0.14.0 or newer is required (`required-version` in
`pyproject.toml`): older releases cannot fetch the final 3.15.

```sh
make create-dev-env
```

This runs `uv sync --locked --extra desktop` and installs the pinned
development tools and the optional desktop GUI dependency (PySide6). Start the
desktop app from the checkout with:

```sh
make desktop
```

The desktop code keeps Qt out of `dcdocker.desktop.controller`, which holds
form state, validation, discovery and settings and is tested without a
display. `make test` runs the Qt window tests offscreen
(`QT_QPA_PLATFORM=offscreen`); they are skipped when PySide6 is not
installed. See the [desktop PRD](prd/desktop-app.md) and its ADRs.

## Checks

Run the ordinary local checks with:

```sh
make lint
make test
```

`make lint` runs Ruff's focused correctness checks and Pylint over
`src/dcdocker`, both compatibility scripts, and `tests`. Run `make ruff` for
Ruff alone. `make test` discovers the unit tests; Docker calls are mocked, so
these checks do not need Docker or a KallistiOS checkout.

The opt-in package check builds wheel and source archives, installs them into
isolated environments, and invokes the installed executable outside the
checkout:

```sh
make test-package
```

Provisioning this check may require package-index access. Its runtime checks
use fake Git/Docker commands and controlled discovery responses.

## CI

Pull requests run the same lint and unit-test targets. They also run cheap
Dockerfile parser checks for both image recipes. The [Docker Smoke Checks
workflow](../.github/workflows/docker-smoke.yml) is manual-only: choose one normal or GDB variant,
and optionally rebuild its toolchain from upstream sources. It uses the
published base by default, verifies the expected compiler/tools, compiles the
KOS `examples/dreamcast/hello` target, and uploads only inspection data and
logs. See the [CI validation decision](ci-validation.md) for the rationale.

The smoke workflow is intentionally separate from pull-request checks because
full image builds can take a long time and require substantial network and
Docker storage.

## Project structure

The package separates CLI prompts (`src/dcdocker/cli.py`), build specifications
and planning (`builds.py`), source discovery and checkout ownership
(`sources.py`), Docker commands (`docker.py`), source observations and metadata
(`provenance.py`), and Python defaults (`defaults.py`). The local browser interface lives in
[`src/dcdocker/gui/`](../src/dcdocker/gui/), with its HTTP API and job lifecycle
covered by the GUI-focused tests in `tests/`.

The canonical ready-image recipe and helpers live in
[`src/dcdocker/assets/kos-ready/`](../src/dcdocker/assets/kos-ready/). They are
included in the package and copied to a temporary context for each full-image
invocation. That context remains available during Docker execution and is
removed after success, failure, cancellation, or interruption.

Dependencies are declared in `pyproject.toml`, and `uv.lock` pins their
resolved versions. Use `uv add <package>` or `uv add --dev <package>` to add
dependencies, and commit both files together. The `--locked` flag makes setup
fail if the lockfile needs updating.
