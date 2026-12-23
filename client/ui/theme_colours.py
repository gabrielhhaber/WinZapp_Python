"""Colours of the WhatsApp-style layout: palettes and their arithmetic, no wx.

Every pair written here is checked for contrast by tests/test_theme.py: text
at 4.5:1 or better, outlines and rings at 3:1 or better (WCAG 2.1).
"""

from __future__ import annotations

from dataclasses import dataclass

@dataclass(frozen=True)
class Palette:
    """Colours of one theme, as #RRGGBB strings."""

    dark: bool
    window: str        # dialogs, panels, the frame itself
    surface: str       # lists and trees (WhatsApp's chat list)
    field: str         # edit fields and combo boxes (WhatsApp's input box)
    text: str          # every label and item
    caption: str       # title bar and menu bar (Windows 11 only for the title bar)
    caption_text: str
    menu_hot: str      # menu bar item under the mouse / opened


# WhatsApp Web / Desktop colours.
LIGHT = Palette(
    dark=False,
    window="#F0F2F5",
    surface="#FFFFFF",
    field="#FFFFFF",
    text="#111B21",
    caption="#008069",
    caption_text="#FFFFFF",
    menu_hot="#D9FDD3",
)

DARK = Palette(
    dark=True,
    window="#202C33",
    surface="#111B21",
    field="#2A3942",
    text="#E9EDEF",
    caption="#202C33",
    caption_text="#E9EDEF",
    menu_hot="#2A3942",
)


def hex_to_colorref(value: str) -> int:
    """'#RRGGBB' -> Win32 COLORREF (0x00BBGGRR)."""
    value = value.lstrip("#")
    r, g, b = int(value[0:2], 16), int(value[2:4], 16), int(value[4:6], 16)
    return r | (g << 8) | (b << 16)


#: Outline of an unticked box, a field or a button: all that shows them.
OUTLINE = {True: "#8696A0", False: "#667781"}

BUTTON_COLOURS = {
    # dark: (face, hover, pressed, border, text, disabled text, focus ring)
    True: ("#2A3942", "#364A55", "#1F2C33", OUTLINE[True], "#E9EDEF", "#8696A0", "#00A884"),
    False: ("#FFFFFF", "#F5F6F6", "#E9EDEF", OUTLINE[False], "#111B21", "#8696A0", "#008069"),
}

CHIP_COLOURS = {
    # dark: ((fill, text, outline) of a filter not chosen, of the chosen one)
    True: (("#202C33", "#D1D7DB", "#667781"), ("#0A332C", "#25D366", "#25D366")),
    False: (("#F0F2F5", "#54656F", "#8696A0"), ("#D9FDD3", "#005C4B", "#008069")),
}

# Hints and disabled fields on DARK.field: 4.5:1 or better.
HINT_COLOUR = "#AEBAC1"


def check_geometry(width, height, text_width, wanted=18):
    """(box, gap) of a painted check box or radio button that fits the size
    Windows gives the control: its own 13-pixel box, one character of space
    and the label. The size is never enlarged, since a size set by hand would
    stay behind when the font or the label changes and cut the label off."""
    room = width - text_width - 1
    box = max(12, min(wanted, height - 2, room - 4))
    return box, max(3, min(8, room - box))
