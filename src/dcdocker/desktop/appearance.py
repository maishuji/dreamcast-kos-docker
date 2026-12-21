"""Apply a theme from :mod:`dcdocker.desktop.themes` to the Qt application (ADR-0005)."""

from PySide6.QtGui import QColor, QPalette
from PySide6.QtWidgets import QApplication

from dcdocker.desktop import themes

Role = QPalette.ColorRole
Group = QPalette.ColorGroup


def build_palette(theme):
    """Return a full QPalette for a Theme, including Fusion's bevel shades."""
    palette = QPalette()
    button = QColor(theme.button)
    shade = (lambda colour, factor: colour.lighter(factor)) if theme.dark else (
        lambda colour, factor: colour.darker(factor))
    roles = {
        Role.Window: theme.window, Role.WindowText: theme.text,
        Role.Base: theme.base, Role.AlternateBase: theme.alternate_base,
        Role.Text: theme.text, Role.Button: theme.button, Role.ButtonText: theme.text,
        Role.BrightText: theme.accents.error, Role.Highlight: theme.highlight,
        Role.HighlightedText: theme.highlighted_text, Role.Link: theme.link,
        Role.LinkVisited: theme.link, Role.ToolTipBase: theme.base,
        Role.ToolTipText: theme.text, Role.PlaceholderText: theme.muted,
        Role.Accent: theme.accents.accent,
    }
    for role, colour in roles.items():
        palette.setColor(role, QColor(colour))
    palette.setColor(Role.Light, button.lighter(130))
    palette.setColor(Role.Midlight, button.lighter(110))
    palette.setColor(Role.Mid, QColor(theme.accents.border))
    palette.setColor(Role.Dark, shade(button, 150))
    palette.setColor(Role.Shadow, QColor("#000000"))
    for role in (Role.WindowText, Role.Text, Role.ButtonText):
        palette.setColor(Group.Disabled, role, QColor(theme.muted))
    palette.setColor(Group.Disabled, Role.Highlight, QColor(theme.accents.border))
    return palette


class Appearance:  # pylint: disable=too-few-public-methods
    """Switch themes at runtime; remembers the desktop palette for *System*."""

    _desktop_palette = None

    def __init__(self, application=None):
        self.application = application or QApplication.instance()
        # Recorded once, before any theme changes the application palette.
        if Appearance._desktop_palette is None:
            Appearance._desktop_palette = QPalette(self.application.palette())
        self.desktop_palette = Appearance._desktop_palette
        self.name = themes.SYSTEM
        self.accents = None

    def apply(self, name):
        """Apply a theme by name and return its Accents (unknown names mean System)."""
        name = themes.normalize(name)
        theme = themes.get(name)
        # setStyle resets the palette, so it comes first (ADR-0005).
        QApplication.setStyle("Fusion")
        palette = QPalette(self.desktop_palette) if theme is None else build_palette(theme)
        QApplication.setPalette(palette)
        if theme is None:
            accents = themes.system_accents(
                palette.color(Role.Window).name(), palette.color(Role.Highlight).name(),
                palette.color(Role.HighlightedText).name())
        else:
            accents = theme.accents
        self.application.setStyleSheet(themes.style_sheet(accents))
        self.name, self.accents = name, accents
        return accents
