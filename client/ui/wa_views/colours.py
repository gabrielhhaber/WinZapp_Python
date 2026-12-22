"""Colours of the drawn lists and message bubbles, no wx.

Text pairs are 4.5:1 or better and ticks, rings and outlines 3:1 or better
(tests/test_wa_views_colours.py). With Windows' own colours (a high-contrast
theme) only system pairs are used, and outlines tell the parts apart.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

#: White initials are written on these.
AVATAR_COLOURS = ("#54656F", "#00705C", "#0369A1", "#8F5300", "#5C6700",
                  "#B0267E", "#5B3FD6", "#1B7A3D", "#A93F18", "#B4235A")

#: Names of the people in a group, on Colours.in_bubble; {dark: colours}.
SENDER_COLOURS = {
    True: ("#25D366", "#53BDEB", "#FFB02E", "#C5D34B", "#F08CC9",
           "#B3A5FF", "#06CF9C", "#FC9775", "#8AD8FF", "#FF9EC4"),
    False: AVATAR_COLOURS[1:],
}


@dataclass(frozen=True)
class Colours:
    dark: "bool | None"       # None: Windows' own colours
    rail: str
    panel: str
    chat: str                 # behind the bubbles
    hover: str
    selected: str
    text: str
    secondary: str
    selected_text: str
    selected_secondary: str
    accent: str               # rings, badge
    accent_text: str          # captions, the time of an unread chat
    badge_text: str
    missed: str
    divider: str
    out_bubble: str
    out_text: str
    out_meta: str
    in_bubble: str
    in_text: str
    in_meta: str
    pill: str
    pill_text: str
    read: str
    failed: str
    outline: "str | None"     # around bubbles and pills, when fills do not tell


DARK = Colours(
    dark=True, rail="#202C33", panel="#111B21", chat="#0B141A",
    hover="#202C33", selected="#2A3942", text="#E9EDEF", secondary="#AEBAC1",
    selected_text="#E9EDEF", selected_secondary="#C7D2D8",
    accent="#00A884", accent_text="#25D366", badge_text="#0B141A",
    missed="#FF8A96", divider="#222D34",
    out_bubble="#005C4B", out_text="#E9EDEF", out_meta="#C7D2D8",
    in_bubble="#202C33", in_text="#E9EDEF", in_meta="#AEBAC1",
    pill="#182229", pill_text="#C7D2D8", read="#53BDEB", failed="#FFB4BC", outline=None)

LIGHT = Colours(
    dark=False, rail="#F0F2F5", panel="#FFFFFF", chat="#EFEAE2",
    hover="#F5F6F6", selected="#E9EDEF", text="#111B21", secondary="#54656F",
    selected_text="#111B21", selected_secondary="#465661",
    accent="#008069", accent_text="#00664F", badge_text="#FFFFFF",
    missed="#B3261E", divider="#D1D7DB",
    out_bubble="#D9FDD3", out_text="#111B21", out_meta="#54656F",
    in_bubble="#FFFFFF", in_text="#111B21", in_meta="#54656F",
    pill="#FFFFFF", pill_text="#54656F", read="#0269A8", failed="#B3261E", outline=None)


def system_colours(window, text, face, face_text, highlight, highlight_text) -> Colours:
    """Windows' own colours, always in the pairs Windows defines."""
    return Colours(
        dark=None, rail=window, panel=window, chat=window, hover=window,
        selected=highlight, text=text, secondary=text,
        selected_text=highlight_text, selected_secondary=highlight_text,
        accent=text, accent_text=text, badge_text=window, missed=text, divider=text,
        out_bubble=face, out_text=face_text, out_meta=face_text,
        in_bubble=window, in_text=text, in_meta=text,
        pill=window, pill_text=text, read=face_text, failed=face_text, outline=text)


def _pick(colours, key: str) -> str:
    digest = hashlib.md5((key or "").encode("utf-8", "replace")).digest()
    return colours[digest[0] % len(colours)]


def avatar_colour(key: str) -> str:
    return _pick(AVATAR_COLOURS, key)


def sender_colour(key: str, dark: "bool | None") -> "str | None":
    """The colour of a name in a group; None to use the bubble's own text."""
    return None if dark is None else _pick(SENDER_COLOURS[dark], key)
