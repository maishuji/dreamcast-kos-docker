# ADR-0005: Desktop themes as Fusion palettes

- **Status:** Accepted
- **Date:** 2026-12-21
- **Context document:** [Desktop themes and UX PRD](../prd/desktop-themes-and-ux.md)

## Context

The desktop app (ADR-0001) bundles its own Qt 6, so on Plasma 5 it already
uses Qt's **Fusion** style with the desktop's colour palette, not Breeze. Users
want a Dark or a Cherry look whatever the desktop uses. A few widgets
hard-code light-theme reds (`#c62828`), which are hard to read on dark
backgrounds, and one status label uses a per-widget `palette(highlight)` style
sheet, which keeps the old colour after a palette change.

Options considered:

1. **A full Qt style sheet (QSS) for every widget.** Total control, but combo
   boxes, scroll bars and item views need many rules, and any missed widget
   looks broken.
2. **`QStyleHints.setColorScheme` (Qt 6.8+).** It only asks the platform for
   light or dark; it cannot express a Cherry theme, and on Plasma 5 with the
   bundled Qt the result depends on the platform theme plugin.
3. **Keep Fusion and set a full `QPalette` per theme**, plus one short
   application style sheet for what a palette cannot express (primary and
   destructive buttons, the failure panel).

## Decision

Use option 3.

- **Data:** themes are plain data in `dcdocker.desktop.themes` (no Qt): palette
  colours plus semantic accents (accent, accent text, error, success, border).
  *System* has no palette of its own; its accents come from a pure function of
  the desktop palette's window lightness, tested for both branches.
- **Applying:** at startup the app records the desktop palette. Choosing a
  theme sets the style to Fusion first (`setStyle` resets the palette), then
  the theme palette (or the recorded desktop palette for *System*), then one
  application-wide style sheet built from the accents. Widgets select rules
  through object names and a `severity` dynamic property, and are
  unpolished/polished after a change, so no per-widget colour goes stale.
- **Saving:** the choice is stored as `"theme"` in `desktop.json`. Saving the
  form keeps the other top-level keys (theme, window geometry), so one does
  not erase the other. The settings version stays 1 because the keys are
  additive and older files simply lack them.
- **Contrast:** a unit test checks WCAG ratios for every theme: text on window,
  base and button, muted text, highlighted text on highlight, accent text on
  accent, and error and success on window and base (4.5:1); accent against
  window (3:1).

## Consequences

- All themes share Fusion's widget shapes, so switching never changes layout.
- *System* uses the desktop palette recorded at startup. Following a live
  light/dark switch of the desktop is best-effort and not tested; restarting
  the app always picks it up.
- Adding a theme means adding one data entry that passes the contrast test.
- The browser GUI is not themed (out of scope in the PRD).
