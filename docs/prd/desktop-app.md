# PRD: dcdocker desktop application

- **Status:** Draft, for review
- **Date:** 2026-12-20
- **Decisions:** [ADR-0001](../adr/0001-native-desktop-gui-with-pyside6.md),
  [ADR-0002](../adr/0002-desktop-launch-and-build-lifecycle.md),
  [ADR-0003](../adr/0003-retire-the-browser-gui.md)

## Problem

The GUI added in #23 is a local web app. Starting it from the application menu
opens two windows: a terminal that only prints a URL with a token, and a new tab
in the user's existing browser. Observed on KDE Plasma 5.27 (X11, Debian 12):

- The terminal window has no purpose for the user, but closing it stops the
  GUI and cancels a running build. It looks like a leftover.
- The GUI is one tab among unrelated tabs and browser sidebars. It has no
  taskbar entry or icon of its own, and closing the tab does not stop the
  server.
- Output from the KallistiOS `git clone` goes to that terminal instead of the
  GUI log, because Git inherits the process's stdout and stderr. A clone
  cannot be cancelled either.
- Opening the menu entry twice starts a second server and a second tab.

## Goal

Make the GUI behave like an installed desktop application: one window, its own
icon in the taskbar, no terminal, and a window close that does the expected
thing to a running build.

## Users and scenarios

The primary user is a Dreamcast homebrew developer on Linux who wants a
Docker image with KallistiOS without learning the CLI flags.

1. Choose **dcdocker** in the application menu. One window opens within
   about 2 seconds, with no terminal.
2. Fill in the build form, discover profiles or source refs, and preview the
   Docker plan. The window stays responsive while discovery uses the network.
3. Start a build and follow the full output in the window, including the KOS
   clone. Cancel it at any point, including during the clone.
4. Close the window during a build. The app asks whether to cancel the build.
   Confirming cancels it and the app exits after Docker stops. Declining keeps
   the window open.
5. Choose **dcdocker** again while it is open. The existing window is raised;
   no second instance starts.
6. When a long build finishes while the window is in the background, a desktop
   notification says whether it succeeded.

## Requirements

### Functional

| ID | Requirement |
| --- | --- |
| F1 | Native window with the same inputs as the current GUI: build type, namespace, GDB, profile or tag, local KOS path (toolchain only), KOS, kos-ports and GLdc refs, and base image (full image only). |
| F2 | Discover profiles and snapshot refs, and offer the results as editable choices. |
| F3 | Preview the plan (image, base or source, Docker command) without starting Git or Docker. |
| F4 | Start one build at a time, stream its output, show its state, and cancel it. |
| F5 | Capture all build output in the log, including Git. Cancellation also stops a running clone. |
| F6 | Confirm before closing while a build is running, then cancel and wait for cleanup. |
| F7 | Single instance per user session; launching again raises the existing window. |
| F8 | Desktop notification when a build ends while the window is inactive. |
| F9 | Remember the last form values between sessions, not including tokens or secrets. |
| F10 | `dcdocker-desktop` command and a `.desktop` entry with `Terminal=false`, installed by `make install`. |

### Non-functional

| ID | Requirement |
| --- | --- |
| N1 | The CLI keeps its current dependencies. The desktop toolkit is an optional extra (`dreamcast-kos-docker[desktop]`); `dcdocker` commands never import it. |
| N2 | Builds and discovery never run on the UI thread. |
| N3 | Diagnostics go to `$XDG_STATE_HOME/dcdocker/desktop.log` (default `~/.local/state/dcdocker/desktop.log`), not to a terminal. |
| N4 | No network listener: the desktop app calls the build code in-process. |
| N5 | UI tests run headless in CI (`QT_QPA_PLATFORM=offscreen`). |
| N6 | Linux first (X11 and Wayland). No code may rule out macOS or Windows later, but they are not tested. |

## Out of scope

- Remote use or several users sharing one GUI.
- Managing images or containers after the build (list, run, delete).
- Packaging as Flatpak, AppImage or `.deb`.
- Matching the KDE Breeze theme exactly (see ADR-0001).

## Milestones

Each milestone is one PR, merged after review.

| Milestone | Content | Acceptance |
| --- | --- | --- |
| M0 | This PRD and ADRs 0001–0003 | Reviewed and merged; ADR statuses set to Accepted or changed. |
| M1 | Build output and cancellation (UI-independent) | Git clone and checkout output appear in the job log; cancelling during a clone stops Git and removes the temporary checkout. The CLI still shows Git output in the terminal. Tests cover both. |
| M2 | Desktop window: form, discovery, preview | `dcdocker-desktop` opens the form; F1–F3 and N2 pass; offscreen UI tests in CI; the optional extra keeps the base package unchanged. |
| M3 | Builds in the window | F4, F6, F7, F8 and N3. A manual test on KDE X11 with a real toolchain build, including a cancel during the clone and a window close during Docker. |
| M4 | Install and docs | `make install-bundle` includes the extra; the desktop entry runs `dcdocker-desktop` with `Terminal=false` and `StartupWMClass`; README and screenshots updated; F9 and F10. |
| M5 | Retire the browser GUI (per ADR-0003) | Done in a later minor release after M4 ships, as ADR-0003 describes. |

## Risks

| Risk | Mitigation |
| --- | --- |
| The PySide6 wheel adds about 85 MB to download and 245 MB on disk. | Optional extra; only the system-wide desktop install pulls it in. |
| The Qt wheel needs `libxcb-cursor0` on X11. | Checked as present on the reference machine. `make install-bundle` checks that the Qt platform plugin loads and names the missing library. |
| The app uses Qt's Fusion style instead of Breeze on Plasma 5, because the wheel bundles its own Qt 6. | Accepted for now (ADR-0001). It follows the system dark or light palette. |
| Two GUIs during the transition. | Time-boxed by ADR-0003. |

## Open questions

1. ADR-0003: should the browser GUI be removed after one release, or kept for
   headless machines?
2. Is a desktop notification on completion (F8) wanted, or is the window
   title enough?
3. Should `dcdocker gui` start the desktop app when the extra is installed,
   or keep a separate `dcdocker-desktop` command only?
