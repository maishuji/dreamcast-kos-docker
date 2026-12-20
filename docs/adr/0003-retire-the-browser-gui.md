# ADR-0003: Retire the browser GUI after the desktop app ships

- **Status:** Proposed (open question for the maintainer)
- **Date:** 2026-12-20
- **Context document:** [Desktop application PRD](../prd/desktop-app.md)

## Context

After ADR-0001, the project would have two GUIs that do the same job. The
browser GUI carries its own attack surface (loopback HTTP server, token,
static assets, CSP) and its own JavaScript, CSS and HTTP tests. The only thing
it offers that the desktop app does not is that it can run without Qt.

## Options

1. **Remove it one minor release after the desktop app ships.** `dcdocker gui`
   starts the desktop app when the extra is installed. Otherwise it prints how
   to install it.
2. Keep both indefinitely.
3. Remove it in the same release as the desktop app.

## Decision (proposed)

Option 1. During the overlap release, `dcdocker gui` shows a deprecation
notice and the README describes the desktop app as the GUI. Then remove:

- `src/dcdocker/gui/server.py`, `routes.py` and `static/`
- the HTTP tests
- the `gui` Makefile target

Keep `JobManager`, moved under a UI-neutral module such as `dcdocker.jobs`,
because the desktop app uses it.

## Consequences

- One GUI to maintain, and no local network listener.
- Users without a desktop session use the CLI, which already covers every
  build option.
- If someone needs the browser GUI, it can be restored from history. The
  service and job layers stay compatible with it.
