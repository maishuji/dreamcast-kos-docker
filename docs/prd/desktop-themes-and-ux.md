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
- The app always follows the desktop colours. Users cannot pick a dark theme
  on a light desktop, or a theme of their own.

## Goal

Make the window clearer to use and let users choose its look: the desktop's
own theme, Light, Dark or Cherry.

## Requirements

### Functional

| ID | Requirement |
| --- | --- |
| T1 | A **View ▸ Theme** menu offers *System* (default), *Light*, *Dark* and *Cherry*. The change applies at once, without a restart. |
| T2 | The chosen theme is saved in `desktop.json` and restored at the next start. An unknown or invalid value falls back to *System*. |
| T3 | *Cherry* is a light theme with cherry-red accents and soft pink surfaces. |
| T4 | Errors, success and the failure panel use colours from the active theme, so they stay readable in every theme, *System* included. |
| U1 | A menu bar: **Build** (*Preview plan* Ctrl+P, *Build* Ctrl+B, *Cancel build*, *Open build logs folder*, *Quit* Ctrl+Q), **View** (*Theme*) and **Help** (*About dcdocker*). |
| U2 | *Build* is the primary, accent-coloured button. *Preview plan* sits next to it as a secondary button. *Cancel build* is shown as a destructive action. |
| U3 | A status bar holds the status message. A busy indicator shows during discovery and builds, and a running build shows its elapsed time. |
| U4 | The *Build log* tab title shows the build state: running, succeeded or failed. |
| U5 | After a successful *Discover*, the choice list opens so the user can pick a value straight away. |
| U6 | Window size, position and the split between the form and the tabs are restored at the next start. |
| U7 | The empty history shows a short hint instead of a blank table. |

### Non-functional

| ID | Requirement |
| --- | --- |
| TN1 | Text and accent colours in Light, Dark and Cherry meet WCAG AA contrast (4.5:1 for text, 3:1 for the accent). A unit test checks it. |
| TN2 | Theme definitions are plain data with no Qt import, tested without a display (ADR-0001 split). |
| TN3 | All existing offscreen UI tests keep passing; new behaviour gets offscreen tests. |

## Out of scope

- Theming the browser GUI.
- User-defined themes or a colour editor.
- Following a desktop light/dark switch while *Light*, *Dark* or *Cherry* is
  selected (only *System* follows the desktop).

## Milestones

One pull request after this document:

| ID | Scope | Done when |
| --- | --- | --- |
| UX1 | Themes (T1–T4) and UX polish (U1–U7) | Requirements met, tests pass offscreen in CI, README updated with screenshots of the themes. |
