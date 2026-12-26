# PRD: dcdocker desktop application

- **Status:** Accepted
- **Date:** 2026-12-20
- **Decisions:** [ADR-0001](../adr/0001-native-desktop-gui-with-pyside6.md),
  [ADR-0002](../adr/0002-desktop-launch-and-build-lifecycle.md),
  [ADR-0003](../adr/0003-keep-the-browser-gui-as-a-fallback.md),
  [ADR-0004](../adr/0004-build-logs-and-failure-reporting.md)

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
- When a build fails, the only evidence is the last 2000 lines in the page. It
  is lost when the GUI stops, and nothing points at the failing step.

## Goal

Make the GUI behave like an installed desktop application: one window, its own
icon in the taskbar, no terminal, and a window close that does the expected
thing to a running build. Make build failures easy to notice, understand and
share.

## Users and scenarios

The primary user is a Dreamcast homebrew developer on Linux who wants a
Docker image with KallistiOS without learning the CLI flags.

1. Choose **dcdocker** in the application menu. One window opens within
   about 2 seconds, with no terminal.
2. Fill in the build form, discover profiles or source refs, and preview the
   Docker plan. The window stays responsive while discovery uses the network.
3. Start a build and follow the full output in the window, including the KOS
   clone. Cancel it at any point, including during the clone.
4. Switch to another application during a long build. A desktop notification
   reports when it succeeds, fails or is cancelled. Clicking it raises the
   window.
5. When a build fails, the window shows a failure summary: the failing build
   step, the error lines, and the exit code. *Open log*, *Copy error* and
   *Show in folder* give the full log, which is kept on disk after the app
   closes.
6. Reopen the app the next day and find the last builds, with their result
   and log, in a history list.
7. Close the window during a build. The app asks whether to cancel the build.
   Confirming cancels it and the app exits after Docker stops. Declining keeps
   the window open.
8. Choose **dcdocker** again while it is open. The existing window is raised;
   no second instance starts.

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
| F8 | Desktop notification when a build succeeds, fails or is cancelled while the window is inactive. A failure also highlights the taskbar entry. Clicking the notification raises the window on that build. |
| F9 | Every build writes a complete, untrimmed log file with a header (inputs, image, command, dcdocker version) and a footer (result, exit code, duration). See ADR-0004. |
| F10 | On failure, show a summary: failing step, error excerpt and exit code, with *Open log*, *Copy error* and *Show in folder*. |
| F11 | Build history: the most recent builds with result, image, duration and log link. It persists across restarts. Selecting a build, double-clicking it or pressing Enter shows its details under the list: times, exit code, settings and, for a failure, the error excerpt. The details and the right-click menu offer *Use these settings* (fill the form), *Show log* (the end of the log, in the app), *Copy image tag*, *Copy error* (failed builds only), *Open log in editor* and *Show in folder*. Amended 2026-12-26: double-click used to open the log in an external editor. |
| F12 | Remember the last form values between sessions, not including tokens or secrets. |
| F13 | `dcdocker-desktop` command and a `.desktop` entry with `Terminal=false`, installed by `make install`. `dcdocker gui` starts the desktop app when it is installed (ADR-0003). |

### Non-functional

| ID | Requirement |
| --- | --- |
| N1 | The CLI keeps its current dependencies. The desktop toolkit is an optional extra (`dreamcast-kos-docker[desktop]`); `dcdocker` commands never import it. |
| N2 | Builds and discovery never run on the UI thread. |
| N3 | App diagnostics go to `$XDG_STATE_HOME/dcdocker/desktop.log`; build logs go to `$XDG_STATE_HOME/dcdocker/builds/`. Nothing goes to a terminal. |
| N4 | No network listener: the desktop app calls the build code in-process. |
| N5 | UI tests run headless in CI (`QT_QPA_PLATFORM=offscreen`). |
| N6 | Linux first (X11 and Wayland). No code may rule out macOS or Windows later, but they are not tested. |
| N7 | Build logs, failure summaries and history live in the UI-neutral job layer, so the CLI and the browser GUI can use them too. |

## Out of scope

- Remote use or several users sharing one GUI.
- Managing images or containers after the build (list, run, delete).
- Packaging as Flatpak, AppImage or `.deb`.
- Matching the KDE Breeze theme exactly (see ADR-0001).
- New features in the browser GUI (ADR-0003).

## Milestones

Each milestone is one PR, merged after review.

| Milestone | Content | Acceptance |
| --- | --- | --- |
| M0 | This PRD and ADRs 0001–0004 | Reviewed and merged; ADR statuses set to Accepted or changed. |
| M1 | Git output and cancellation (UI-independent) | Git clone and checkout output appear in the job log; cancelling during a clone stops Git and removes the temporary checkout. The CLI still shows Git output in the terminal. Tests cover both. |
| M2 | Build logs, failure summary and history (UI-independent, ADR-0004) | Each job writes its log file with header and footer; a failed fixture build produces the expected step, excerpt and exit code; history survives a restart; retention limits apply. |
| M3 | Desktop window: form, discovery, preview | `dcdocker-desktop` opens the form; F1–F3, F12 and N2 pass; offscreen UI tests in CI; the optional extra keeps the base package unchanged. |
| M4 | Builds, failures and notifications in the window | F4, F6–F8, F10, F11 and N3. A manual test on KDE X11 with a real toolchain build: a success, a forced failure, a cancel during the clone, and a window close during Docker. |
| M5 | Install and docs | `make install-bundle` includes the extra; the desktop entry runs `dcdocker-desktop` with `Terminal=false` and `StartupWMClass`; `dcdocker gui` switches as in ADR-0003; README with screenshots; F13. |

## Risks

| Risk | Mitigation |
| --- | --- |
| The PySide6 wheel adds about 85 MB to download and 245 MB on disk. | Optional extra; only the system-wide desktop install pulls it in. |
| The Qt wheel needs `libxcb-cursor0` on X11. | Checked as present on the reference machine. `make install-bundle` checks that the Qt platform plugin loads and names the missing library. |
| The app uses Qt's Fusion style instead of Breeze on Plasma 5, because the wheel bundles its own Qt 6. | Accepted for now (ADR-0001). It follows the system dark or light palette. |
| Error-line detection misses an unusual failure. | The summary always includes the last lines and the exit code; patterns are only a highlight (ADR-0004). |
| Build logs fill the disk. | Retention by count and size (ADR-0004). |
| The browser GUI drifts. | It shares the job layer and stays covered by its existing tests (ADR-0003). |

## Resolved questions

1. **Browser GUI:** kept as a frozen fallback; development goes to the
   desktop app (ADR-0003).
2. **Notifications:** wanted for every build result, together with
   persistent build logs and failure summaries (F8–F11, ADR-0004).
3. **Command name:** `dcdocker-desktop`, and `dcdocker gui` starts it when it
   is installed (ADR-0003).
4. **Toolkit:** Qt; GTK and the other alternatives were compared in ADR-0001.
