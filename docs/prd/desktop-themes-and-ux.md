# PRD: Desktop App Themes and UX Polish

- **Status:** Accepted
- **Builds on:** [desktop-app.md](desktop-app.md), ADR-0001, ADR-0002
- **Decision record:** [ADR-0005](../adr/0005-desktop-themes.md)

## Problem

The desktop app works, but it is plain and some feedback is easy to miss:

- *Preview build plan* and *Build* look identical, so the main action does
  not stand out.
- Status messages are one small coloured line under the buttons. During a
  build nothing shows that work is happening or how long it has run.
- There is no menu bar and no keyboard shortcut.
- Error colours are fixed light-theme reds (`#c62828`), which have poor
  contrast on a dark desktop.
- The app always uses the desktop colours. Users cannot pick a dark theme on a
  light desktop, or a more personal look.

## Goal

Make the window clearer to use and let users choose its colours: the
desktop's own (*System*), Light, Dark or Cherry.

## Requirements

### Functional

| ID | Requirement |
| --- | --- |
| T1 | A **View ▸ Theme** menu offers *System* (default), *Light*, *Dark* and *Cherry* as exclusive choices. The change applies at once, without a restart. |
| T2 | The chosen theme is saved as `"theme"` in `desktop.json` and restored at the next start. A missing, unknown or non-string value means *System*. Saving the form keeps the theme and the window state. |
| T3 | *Cherry* is a light theme with cherry-red accents and soft pink surfaces. |
| T4 | Error and success text, the failure panel and failed history rows use colours from the active theme, so they stay readable in every theme, *System* included. |
| U1 | A menu bar: **Build** (*Preview plan* F5, *Build* Ctrl+B, *Cancel build* without a shortcut, *Open build logs folder*, *Quit* with the platform Quit shortcut, Ctrl+Q on Linux), **View** (*Theme*) and **Help** (*About dcdocker*: version, log and settings paths). |
| U2 | *Preview plan* and *Build* sit side by side. *Build* is the primary button: accent background, accent text, bold. *Cancel build* replaces nothing: it appears next to them during a build, with error-coloured text. |
| U3 | A status bar holds the status message. An indeterminate progress bar shows while discovery or a build runs. A running build shows its elapsed time as `m:ss` (or `h:mm:ss`), updated on every poll. Error messages use the theme's error colour. |
| U4 | The *Build log* tab title shows the build state: `Build log` (idle), `Build log • running`, `Build log ✓` (succeeded), `Build log ✕` (failed or cancelled). |
| U5 | After a *Discover* that found choices, the choice list opens, but only if the window is still active and the field is enabled. |
| U6 | Window geometry (Qt `saveGeometry`, base64) and the form/tabs split sizes are saved under `"window"` in `desktop.json` on close and restored at start. Invalid values are ignored. |
| U7 | An empty history shows the hint "No builds yet. Finished builds appear here." in the table. |

### Non-functional

| ID | Requirement |
| --- | --- |
| TN1 | WCAG AA contrast in Light, Dark and Cherry, checked by a unit test: 4.5:1 for text on window, base and button, muted text on base, highlighted text on highlight, accent text on accent, and error and success on window and base; 3:1 for the accent against the window. |
| TN2 | Theme definitions and the *System* accent picker are plain data and pure functions with no Qt import, tested without a display (ADR-0001 split). |
| TN3 | All existing offscreen UI tests keep passing; new behaviour gets offscreen tests (theme switch and restore, menu actions, tab titles, status bar, geometry round trip). |

## Out of scope

- Theming the browser GUI.
- User-defined themes or a colour editor.
- Following a live desktop light/dark switch (best-effort only; a restart
  always picks it up).
- Breeze integration (see ADR-0001).

## Milestones

One pull request after this document:

| ID | Scope | Done when |
| --- | --- | --- |
| UX1 | Themes (T1–T4) and UX polish (U1–U7) | Requirements met, tests pass offscreen in CI, README updated with screenshots of the themes. |
