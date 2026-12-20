# ADR-0002: Desktop launch and build lifecycle

- **Status:** Accepted
- **Date:** 2026-12-20
- **Context document:** [Desktop application PRD](../prd/desktop-app.md)

## Context

Today the menu entry runs `dcdocker gui` with `Terminal=true`. The terminal
exists only so the user can stop the server, and it is also where Git output
ends up. Since #23, stopping the server (Ctrl+C, SIGTERM or SIGHUP) cancels the
active build and waits up to 15 seconds for cleanup. Git clones in
`sources.toolchain_checkout` and `sources.checkout_ref` use
`subprocess.run` without capturing output and without a cancel hook.

## Decision

1. **No terminal.** The desktop entry runs `dcdocker-desktop` with
   `Terminal=false`, `StartupWMClass=dcdocker` and `Icon=dcdocker`. The app
   sets the same desktop file name and application name, so the taskbar groups
   it under its own icon.
2. **The window owns the lifecycle.** Closing the window with no active build
   quits. With an active build, a dialog offers *Cancel build and quit* or
   *Keep running*. Quitting calls `JobManager.shutdown()` and shows a
   "Stopping build..." state until it returns. If shutdown times out, the app
   tells the user to check `docker ps`. SIGTERM and SIGINT follow the same path
   as closing the window, without the dialog.
3. **Single instance.** On startup the app connects to a per-user
   `QLocalServer` socket (`$XDG_RUNTIME_DIR/dcdocker-desktop.sock` when
   available). If another instance answers, it asks it to raise its window and
   exits. Otherwise it listens, replacing a socket left by a crash. Qt's
   `listen()` replaces an existing socket when access options are set, so the
   app asks before it listens.
4. **All output goes to the job.** Git commands run through a shared
   streaming runner, like Docker: output is piped into the job log and a
   cancel event stops the process group. The CLI keeps printing the same lines
   to its terminal. This lands in M1, before any UI work, and fixes the
   clone limitation documented for the browser GUI too.
5. **Diagnostics in a file.** Python logging writes to
   `$XDG_STATE_HOME/dcdocker/desktop.log`, rotated at 1 MB with 3 files kept.
   Unhandled exceptions are logged and shown in an error dialog instead of
   being lost.
6. **Notifications.** When a build succeeds, fails or is cancelled while the
   window is inactive, the app shows a desktop notification through its tray
   icon (`QSystemTrayIcon.showMessage`). On Plasma and other StatusNotifierItem
   desktops, Qt delivers it through the freedesktop notification service. The
   notification has the result, the image and, on failure, the headline from
   ADR-0004. Failures stay until dismissed and also call `QApplication.alert`
   to highlight the taskbar entry. Clicking the notification or the tray icon
   raises the window on the build log, where the failure panel offers *Open
   log*, *Copy error* and *Show in folder*. No notification is sent while the
   app is quitting.

   *Amended during M4.* The first plan called `org.freedesktop.Notifications`
   directly over QtDBus to get an *Open log* action. On the reference machine
   Plasma rejected the call: `Notify` requires an unsigned `replaces_id`, and
   PySide6 6.12 marshals Python integers as signed (`sisssasa{sv}i` instead of
   `susssasa{sv}i`). It has no public API to force the type. Tray
   notifications were tested on the same machine and work, so they became
   the primary path. The *Open log* action moved into the window.

## Consequences

- No user-visible terminal; diagnostics have a stable location.
- `sources` gains an optional output and cancel hook. The CLI default keeps
  today's behaviour, and existing tests continue to pass.
- A "Stopping build..." state can last up to the shutdown timeout (15 s), plus
  Docker's own stop time.
- A crash of the app still leaves Docker builds running, because they run in
  their own session. Documented as a known limit; startup could detect
  orphaned dcdocker builds later.
