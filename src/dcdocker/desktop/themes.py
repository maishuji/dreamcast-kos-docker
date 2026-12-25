"""Desktop themes as plain data (ADR-0005); no Qt import, tested without a display.

Every theme uses Qt's Fusion style. *System* keeps the desktop palette
recorded at startup; the others use the palettes below. A short style sheet
adds the accents a palette cannot express.
"""

from dataclasses import dataclass

SYSTEM = "system"
CHOICES = ((SYSTEM, "System"), ("light", "Light"), ("dark", "Dark"), ("cherry", "Cherry"))


@dataclass(frozen=True)
class Accents:
    """Semantic colours used by the style sheet and status messages."""

    accent: str
    accent_text: str
    error: str
    success: str
    border: str


@dataclass(frozen=True)
class Theme:  # pylint: disable=too-many-instance-attributes
    """A full palette (Qt colour roles) plus semantic accents."""

    name: str
    dark: bool
    window: str
    base: str
    alternate_base: str
    text: str
    muted: str
    button: str
    highlight: str
    highlighted_text: str
    link: str
    accents: Accents


THEMES = {
    "light": Theme(
        name="light", dark=False,
        window="#f3f4f6", base="#ffffff", alternate_base="#f6f8fa",
        text="#1f2328", muted="#57606a", button="#e9ecef",
        highlight="#0969da", highlighted_text="#ffffff", link="#0969da",
        accents=Accents(accent="#0969da", accent_text="#ffffff",
                        error="#b42318", success="#1a7f37", border="#c9d1d9"),
    ),
    "dark": Theme(
        name="dark", dark=True,
        window="#202225", base="#121316", alternate_base="#1a1c1f",
        text="#e6e6e6", muted="#a0a6ad", button="#2b2d31",
        highlight="#2f6feb", highlighted_text="#ffffff", link="#79b8ff",
        accents=Accents(accent="#79b8ff", accent_text="#0d1117",
                        error="#ff7b72", success="#56d364", border="#3d4148"),
    ),
    "cherry": Theme(
        name="cherry", dark=False,
        window="#fdf2f5", base="#ffffff", alternate_base="#fdf0f4",
        text="#2b1218", muted="#7a4552", button="#f8dde5",
        highlight="#b5173f", highlighted_text="#ffffff", link="#a3143a",
        accents=Accents(accent="#b5173f", accent_text="#ffffff",
                        error="#8f1d1d", success="#1d7a46", border="#ecc2cf"),
    ),
}

# Semantic colours for *System*, chosen from the platform palette's lightness.
SYSTEM_LIGHT = Accents(accent="", accent_text="", error="#b42318", success="#1a7f37",
                       border="#c9d1d9")
SYSTEM_DARK = Accents(accent="", accent_text="", error="#ff7b72", success="#56d364",
                      border="#3d4148")


def normalize(name):
    """Return a known theme name; anything else means *System* (PRD T2)."""
    return name if isinstance(name, str) and name in dict(CHOICES) else SYSTEM


def get(name):
    """Return the Theme for ``name``, or None for *System*."""
    return THEMES.get(normalize(name))


def system_accents(window_hex, highlight_hex, highlighted_text_hex):
    """Accents for *System*: palette highlight as accent, readable error colours."""
    base = SYSTEM_DARK if is_dark(window_hex) else SYSTEM_LIGHT
    return Accents(accent=highlight_hex, accent_text=highlighted_text_hex,
                   error=base.error, success=base.success, border=base.border)


def _channels(hex_colour):
    value = hex_colour.lstrip("#")
    return tuple(int(value[index:index + 2], 16) / 255 for index in (0, 2, 4))


def luminance(hex_colour):
    """WCAG relative luminance of ``#rrggbb``."""
    def linear(channel):
        return channel / 12.92 if channel <= 0.03928 else ((channel + 0.055) / 1.055) ** 2.4
    red, green, blue = (linear(channel) for channel in _channels(hex_colour))
    return 0.2126 * red + 0.7152 * green + 0.0722 * blue


def contrast(first, second):
    """WCAG contrast ratio between two ``#rrggbb`` colours (1 to 21)."""
    lighter, darker = sorted((luminance(first), luminance(second)), reverse=True)
    return (lighter + 0.05) / (darker + 0.05)


def mix(first, second, amount):
    """Blend ``#rrggbb`` colours: ``amount`` 0 gives ``first``, 1 gives ``second``."""
    channels = (round(255 * (a + (b - a) * amount))
                for a, b in zip(_channels(first), _channels(second), strict=True))
    return "#" + "".join(f"{channel:02x}" for channel in channels)


def readable_muted(muted, text, background, minimum=4.5):
    """Return ``muted``, moved toward ``text`` until it reaches ``minimum`` contrast.

    Desktop palettes (the System theme) may define a placeholder colour too
    faint for small text, such as half-transparent text.
    """
    for step in range(11):
        colour = mix(muted, text, step / 10)
        if contrast(colour, background) >= minimum:
            return colour
    return text


def is_dark(hex_colour):
    """True when text on this background should be light."""
    return luminance(hex_colour) < 0.18


def style_sheet(accents):
    """Application style sheet for the accents a palette cannot express."""
    rules = [
        f"QFrame#failurePanel {{ border: 1px solid {accents.error}; border-radius: 6px; }}",
        f"QLabel#failureHeadline {{ color: {accents.error}; font-weight: bold; }}",
        f"QPushButton#danger {{ color: {accents.error}; }}",
        f'QLabel[severity="error"] {{ color: {accents.error}; font-weight: bold; }}',
        f'QLabel[severity="success"] {{ color: {accents.success}; }}',
        "QLabel#originBadge { border: 1px solid palette(placeholder-text); "
        "border-radius: 8px; padding: 0px 6px; }",
    ]
    if accents.accent:
        rules.append(
            f"QPushButton#primary {{ background-color: {accents.accent};"
            f" color: {accents.accent_text}; border: 1px solid {accents.accent};"
            " border-radius: 4px; padding: 6px 18px; font-weight: bold; }"
            "QPushButton#primary:disabled { background-color: palette(button);"
            " color: palette(placeholder-text); border-color: palette(mid); }"
        )
    return "\n".join(rules)
