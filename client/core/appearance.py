"""Appearance: follow Windows, light or dark (issue #1063).

Light is the default and means "never touched": until the person picks dark
(or "follow the system" while Windows is dark) nothing in this module changes
a control, so the app looks and reads exactly as before. Dark sets plain
background and text colours on every native control and asks Windows for its
own dark control theme (``core/appearance_windows.py``); no control is drawn by
hand. With the Windows high-contrast theme on, the app always stays light, so
that theme keeps applying by itself.

The walk is duck-typed (GetChildren/SetBackgroundColour/SetForegroundColour),
so it is tested with plain stubs and never needs a window.
"""

SECTION = "user_interface"
SETTING = "appearance"
#: The WhatsApp-style arrangement of the main window (ui/whatsapp_layout.py).
VISUAL_LAYOUT_SETTING = "visual_layout"

SYSTEM = "system"
LIGHT = "light"
DARK = "dark"
#: In the order of the drop-down in Settings > Interface.
MODES = (SYSTEM, LIGHT, DARK)
DEFAULT = LIGHT

#: (red, green, blue) of the dark theme: the window, a field the person types
#: in or picks from, and the text on both.
WINDOW_BACKGROUND = (32, 32, 32)
FIELD_BACKGROUND = (43, 43, 43)
TEXT = (255, 255, 255)

#: Controls drawn on the "field" background, by wx class name (a subclass
#: counts: the walk reads the class's whole MRO).
FIELD_CLASSES = frozenset({
    "TextCtrl", "ListCtrl", "ListBox", "CheckListBox", "TreeCtrl", "ComboBox",
    "Choice", "SpinCtrl", "SearchCtrl", "StyledTextCtrl", "DataViewCtrl",
})

#: Controls whose text colour is left to Windows' own dark control theme. In
#: wxMSW a foreground colour on a check box or radio button turns it into an
#: owner-drawn button, which a screen reader announces as a plain button
#: (issue #1178); the dark theme (``native.control``) already draws their text
#: light, so only the background is set, and a colour inherited from the window
#: the control was created in is taken off again.
NATIVE_TEXT_CLASSES = frozenset({"CheckBox", "RadioButton"})

#: Attribute that remembers a window was painted dark, so going back to light
#: resets exactly the windows that were changed and no others.
_PAINTED_ATTR = "_winzapp_dark_painted"


def normalize(value) -> str:
    """The stored value as one of MODES; anything unusable is the default."""
    return value if isinstance(value, str) and value in MODES else DEFAULT


def mode_of(settings) -> str:
    """The mode saved in *settings* (the whole settings dict)."""
    section = settings.get(SECTION) if isinstance(settings, dict) else None
    if not isinstance(section, dict):
        return DEFAULT
    return normalize(section.get(SETTING, DEFAULT))


def wants_dark(mode, system_is_dark=False, high_contrast=False) -> bool:
    """Whether the windows are dark for *mode*, given what Windows says.

    High contrast always wins: the person chose those colours."""
    if high_contrast:
        return False
    mode = normalize(mode)
    if mode == DARK:
        return True
    return mode == SYSTEM and bool(system_is_dark)


def wants_visual_layout(settings) -> bool:
    """Whether the WhatsApp-style layout is ticked in *settings*; off unless
    the stored value is exactly True."""
    section = settings.get(SECTION) if isinstance(settings, dict) else None
    return isinstance(section, dict) and section.get(VISUAL_LAYOUT_SETTING) is True


def visual_theme(dark, high_contrast=False) -> str:
    """The colour theme (ui/theme.py) the WhatsApp-style layout is drawn in.
    With high contrast on it keeps Windows' own colours."""
    if high_contrast:
        return SYSTEM
    return DARK if dark else LIGHT


def _has_native_text(window) -> bool:
    return any(cls.__name__ in NATIVE_TEXT_CLASSES for cls in type(window).__mro__)


def is_radio_box(window) -> bool:
    return any(cls.__name__ == "RadioBox" for cls in type(window).__mro__)


def set_radio_box_text(box, text, null_colour) -> None:
    """Give the caption of a wx.RadioBox the colour *text*, and only it.

    wxWidgets 3.4 hands the colour on to the box's radio buttons, and any colour
    makes a wxMSW radio button owner-drawn (NATIVE_TEXT_CLASSES says what that
    costs). wxWidgets 3.2 has no such children on Windows."""
    box.SetForegroundColour(text)
    for button in box.GetChildren():
        button.SetForegroundColour(null_colour)


def _is_field(window) -> bool:
    return any(cls.__name__ in FIELD_CLASSES for cls in type(window).__mro__)


class NoNative:
    """What the walk asks of the platform when there is none (tests, macOS)."""

    def control(self, window, dark):
        pass

    def top_level(self, window, dark):
        pass


def _light_colours(window, native):
    """(background, text) for a control the null colour does not reset, or
    None (core/appearance_windows.py)."""
    getter = getattr(native, "light_colours", None)
    return getter(window) if getter is not None else None


def _paint(window, dark, colour, null_colour, native, box_painted=False) -> None:
    """*box_painted*: the window is a button of a wx.RadioBox that was painted. wxWidgets
    3.4 hands such a button a new Python wrapper each time, so the mark stored on it is
    lost; the box's own mark stands for it."""
    try:
        children = list(window.GetChildren())
    except RuntimeError:        # destroyed while being walked
        return
    radio_box = is_radio_box(window)
    from_box = radio_box and getattr(window, _PAINTED_ATTR, False)
    for child in children:
        _paint(child, dark, colour, null_colour, native, from_box)
    try:
        if dark:
            background = FIELD_BACKGROUND if _is_field(window) else WINDOW_BACKGROUND
            window.SetBackgroundColour(colour(*background))
            text = colour(*TEXT)
        elif box_painted or getattr(window, _PAINTED_ATTR, False):
            background, text = _light_colours(window, native) or (null_colour, null_colour)
            window.SetBackgroundColour(background)
        else:
            return              # never painted: leave it alone
        if radio_box:
            set_radio_box_text(window, text, null_colour)
        else:
            window.SetForegroundColour(null_colour if _has_native_text(window) else text)
        setattr(window, _PAINTED_ATTR, dark)
        native.control(window, dark)
        window.Refresh()
    except (RuntimeError, AttributeError):
        pass


def apply_appearance(window, dark, colour, null_colour, native=None) -> None:
    """Give *window* and everything inside it the dark or the default colours.

    *colour* builds a colour from (r, g, b) (wx.Colour) and *null_colour* is
    wx.NullColour, which resets a control to the system's own; both are
    parameters so a stub can stand in. A window that was never painted is not
    touched when *dark* is False."""
    native = native or NoNative()
    if not dark and not _anything_painted(window):
        return
    window.Freeze()
    try:
        _paint(window, dark, colour, null_colour, native)
        try:
            native.top_level(window, dark)
        except Exception:
            pass
    finally:
        window.Thaw()


def _anything_painted(window) -> bool:
    if getattr(window, _PAINTED_ATTR, False):
        return True
    try:
        return any(_anything_painted(child) for child in list(window.GetChildren()))
    except RuntimeError:
        return False
