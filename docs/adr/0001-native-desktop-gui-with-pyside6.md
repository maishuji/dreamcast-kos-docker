# ADR-0001: Native desktop GUI with PySide6 (Qt 6)

- **Status:** Proposed
- **Date:** 2026-12-20
- **Context document:** [Desktop application PRD](../prd/desktop-app.md)

## Context

The browser GUI is a loopback HTTP server, a per-process token, and about 480
lines of HTML, JavaScript and CSS. Its launcher opens a terminal plus a browser
tab (see the PRD). The build logic underneath is UI-independent:
`dcdocker.service` validates input and plans builds, and
`dcdocker.gui.jobs.JobManager` runs one build at a time with incremental logs
and cancellation. A native UI can call both directly, in-process.

The reference desktop is KDE Plasma 5.27 on X11 (Debian 12, system Python
3.11). Measured on that machine:

- `python3-gi` and WebKitGTK 4.1 introspection data are installed system-wide.
  Tk is not.
- `PySide6-Essentials 6.12.1` installs from a `manylinux_2_34` wheel into a
  venv using `/usr/bin/python3`: 84.6 MB download, 245 MB installed. Its xcb
  platform plugin finds all its libraries, and a `QMainWindow` runs offscreen.

## Options

| Option | For | Against |
| --- | --- | --- |
| **A. PySide6 widgets, in-process** | Native window, taskbar entry, dialogs and notifications. Qt is the Plasma toolkit. No HTTP server or token. Installs as a wheel, with no system packages to add. LGPL. Testable offscreen. | Large dependency. On Plasma 5 it uses Fusion rather than Breeze. The UI is written again (about 500 lines). |
| B. pywebview around the existing web UI | Reuses the HTML, JS and CSS. | The GTK backend needs PyGObject in the venv: system site packages, or a build from source with dev headers. The Qt backend needs QtWebEngine (Essentials plus Addons, about 145 MB). The HTTP server, token and two-process design remain. |
| C. Keep the browser, improve the launcher | Smallest change: `Terminal=false`, browser app mode, server stops when the page stops polling. | Still a browser window and a background server. Stopping on a heartbeat is guesswork while a build runs. The browser's own app-mode flag differs by browser. |
| D. GTK 4 via PyGObject | Native on GNOME, and the system already has the libraries. | Not the toolkit of the reference desktop. PyGObject in a venv has the same problems as B. |
| E. Tkinter | Standard library, small. | Not installed on the reference system (`python3-tk`). Dated look and weak dark-mode and HiDPI support. |
| F. Tauri, Electron or another language | Polished results. | A second language or runtime and a separate packaging chain for about 500 lines of UI. |

## Decision (proposed)

Use **option A**: a PySide6 Widgets application that runs `dcdocker.service`
and `JobManager` in-process.

- The package `dcdocker.desktop` is installed by the optional extra
  `dreamcast-kos-docker[desktop]` and started by a `dcdocker-desktop` GUI
  script.
- Dependency: `PySide6-Essentials` only (Widgets, Gui, Core, Network for the
  single-instance socket). No WebEngine.
- Work runs off the UI thread through `QThreadPool` for discovery. Builds run
  on the existing `JobManager` threads and the UI polls
  `JobManager.get(since=…)` with a `QTimer`, the same contract the browser GUI
  uses.
- Pin the exact version in `uv.lock` like the other dependencies.

## Consequences

- The CLI and its tests stay free of Qt (PRD N1). A test asserts that
  `import dcdocker.cli` does not load `PySide6`.
- `make install-bundle` gets the extra, so the system-wide install grows by
  about 245 MB.
- CI installs the extra and runs UI tests with `QT_QPA_PLATFORM=offscreen`.
- The browser GUI's HTTP server and token are not needed by the desktop app;
  ADR-0003 decides when they go.
- Revisit if Breeze integration matters. Plasma 6 ships Qt 6, so a Qt 6 Breeze
  style there could be picked up with the system Qt in the future.
