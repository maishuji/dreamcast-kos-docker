# ADR-0005: Desktop themes with the Fusion style and palettes

- **Status:** Accepted
- **Date:** 2026-12-21
- **Context document:** [Desktop themes and UX PRD](../prd/desktop-themes-and-ux.md)

## Context

The desktop app (ADR-0001) uses the platform style and palette, so on KDE it
looks like Breeze in the desktop's colours. Users want to choose a Dark or a
Cherry look whatever the desktop uses. A few widgets hard-code light-theme
reds, which are hard to read on dark backgrounds.

Qt offers three ways to recolour an application:

1. **A full Qt style sheet (QSS)** for every widget. It gives total control,
   but it replaces the native rendering piece by piece. Combo boxes, scroll
   bars and spin boxes need many rules, and missed widgets look broken.
2. **The platform style with a custom `QPalette`.** Styles such as Breeze or
   the GTK style ignore parts of the palette, so the result depends on the
   desktop.
3. **The built-in Fusion style with a custom `QPalette`**, plus a short style
   sheet for the few accents a palette cannot express (the primary and
   destructive buttons, the failure panel border).

## Decision

- Use option 3 for the *Light*, *Dark* and *Cherry* themes. Fusion ships with
  Qt, honours every palette role, and renders the same on any desktop and in
  offscreen tests.
- *System* (the default) keeps the platform style and palette exactly as
  before. Its semantic colours (error, success) are chosen from the palette's
  lightness, so they stay readable on dark desktops too.
- Themes are plain data in `dcdocker.desktop.themes`: palette colours plus
  semantic colours (accent, error, success). The module imports no Qt, and a
  unit test checks WCAG contrast for every theme. A small Qt function turns a
  theme into a palette and style sheet.
- Switching applies at once: the application style, palette and style sheet
  change, and widgets that use semantic colours are refreshed. The choice is
  saved as `"theme"` in `desktop.json` next to the form; the settings version
  stays 1 because the key is additive and older files simply lack it.

## Consequences

- Choosing *Light*, *Dark* or *Cherry* switches from Breeze to Fusion widget
  shapes. Going back to *System* restores the platform style.
- Adding a theme means adding one data entry and passing the contrast test.
- The browser GUI is not themed (out of scope in the PRD).
