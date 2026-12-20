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
- The GTK stack is old: GLib 2.74, GTK 4.8, libadwaita 1.2. The current
  PyGObject (3.58) ships no wheel and its build requires GLib 2.84 or newer.
  In a venv, GTK would therefore need an older PyGObject compiled from source
  (with `libgirepository1.0-dev` and `libcairo2-dev`), or the system
  `python3-gi` through `--system-site-packages`.
- `PySide6-Essentials 6.12.1` installs from a `manylinux_2_34` wheel into a
  venv using `/usr/bin/python3`: 84.6 MB download, 245 MB installed. Its xcb
  platform plugin finds all its libraries, and a `QMainWindow` runs offscreen.

## Options

| Option | For | Against |
| --- | --- | --- |
| **A. PySide6 widgets, in-process** | Native window, taskbar entry, dialogs and notifications. Qt is the Plasma toolkit. No HTTP server or token. Installs as a wheel, with no system packages to add. LGPL. Testable offscreen. | Large dependency. On Plasma 5 it uses Fusion rather than Breeze. The UI is written again (about 500 lines). |
| B. pywebview around the existing web UI | Reuses the HTML, JS and CSS. | The GTK backend needs PyGObject in the venv: system site packages, or a build from source with dev headers. The Qt backend needs QtWebEngine (Essentials plus Addons, about 145 MB). The HTTP server, token and two-process design remain. |
| C. Keep the browser, improve the launcher | Smallest change: `Terminal=false`, browser app mode, server stops when the page stops polling. | Still a browser window and a background server. Stopping on a heartbeat is guesswork while a build runs. The browser's own app-mode flag differs by browser. |
| D. GTK 4 + libadwaita via PyGObject | The best fit on GNOME, where libadwaita gives a modern native look. The libraries are already on the system. | On Plasma it looks foreign: libadwaita ignores the KDE theme and window decorations. PyGObject cannot be installed from a wheel here (see Context), which breaks the self-contained install. Old libadwaita 1.2 on Debian 12 lacks newer widgets. |
| D2. Toga (BeeWare) | One Python API for GTK, macOS and Windows. | Uses GTK on Linux, so it has the same PyGObject problem as D, plus fewer widgets. |
| D3. wxPython | Wheels exist; native widgets. | Uses GTK 3 on Linux, so it looks foreign on Plasma; pulls in numpy; smaller community. |
| D4. Slint (Python bindings) | Modern declarative UI and small runtime. | The Python bindings are still beta (1.19.1b1). |
| D5. Flet (Flutter) | Good-looking modern UI. | Downloads a Flutter client runtime, which does not look native; another stack to package. |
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

GTK 4 with libadwaita is the better choice for a GNOME-first app, but not for
this reference desktop, and it cannot be installed self-contained on Debian 12.
Qt is KDE's own toolkit and the only option here that is both native-looking
and installable from wheels.

To keep a later toolkit change cheap, the window code stays thin. Form state,
validation, discovery calls and job polling live in a toolkit-neutral
controller (`dcdocker.desktop.controller`) that is tested without Qt. The Qt
widgets only display and forward events.

## Consequences

- The CLI and its tests stay free of Qt (PRD N1). A test asserts that
  `import dcdocker.cli` does not load `PySide6`.
- `make install-bundle` gets the extra, so the system-wide install grows by
  about 245 MB.
- CI installs the extra and runs UI tests with `QT_QPA_PLATFORM=offscreen`.
- The desktop app does not use the browser GUI's HTTP server or token. That
  GUI stays as a frozen fallback (ADR-0003).
- Revisit if Breeze integration matters. Plasma 6 ships Qt 6, so a Qt 6 Breeze
  style there could be picked up with the system Qt in the future.
