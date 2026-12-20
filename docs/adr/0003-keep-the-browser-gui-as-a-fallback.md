# ADR-0003: Keep the browser GUI as a frozen fallback

- **Status:** Accepted
- **Date:** 2026-12-20
- **Context document:** [Desktop application PRD](../prd/desktop-app.md)

## Context

After ADR-0001, the project has two GUIs that do the same job. The browser GUI
has its own attack surface (loopback HTTP server, token, static assets, CSP)
and its own JavaScript, CSS and HTTP tests. It is still the only GUI that
works without Qt: for example on a machine without the desktop extra, or over
SSH port forwarding to a build host. The maintainer wants to keep it as a
backup while development focuses on the desktop app.

## Options

1. Remove it one minor release after the desktop app ships.
2. **Keep it as a frozen fallback.**
3. Keep developing both.

## Decision

Option 2.

- **Frozen:** the browser GUI gets bug fixes, security fixes and changes needed
  to keep working with the shared job layer. New features go to the desktop
  app only.
- **Shared core:** `JobManager` moves from `dcdocker.gui.jobs` to a UI-neutral
  `dcdocker.jobs` module, with a compatibility import left in place. Build
  logs, failure summaries and history (ADR-0004) live there, so the browser
  GUI gets them without extra work.
- **Commands:**
  - `dcdocker-desktop` starts the desktop app.
  - `dcdocker gui` starts the desktop app when the `desktop` extra is
    installed, and the browser GUI otherwise, with a one-line hint about the
    extra.
  - `dcdocker gui --web` always starts the browser GUI.
  - `make gui` runs `dcdocker gui --web`, and `make desktop` starts the
    desktop app, so each target starts one known GUI.
- **Install:** `make install` installs the desktop launcher only. The browser
  GUI stays reachable through `dcdocker gui --web`.
- **Review point:** if the browser GUI needs significant work to keep up with
  the job layer, or nobody uses it, propose its removal in a new ADR.

## Consequences

- The HTTP server and its tests stay in the codebase and in CI.
- Users without Qt still have a GUI, and existing `make gui` habits keep
  working.
- Documentation describes the desktop app as the GUI and the browser GUI as a
  fallback.
