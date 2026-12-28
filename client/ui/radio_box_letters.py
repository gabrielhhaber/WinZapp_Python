"""The Alt+letter in the caption of a wx.RadioBox: makes it work, and be read.

Neither comes by itself, in any version of wxWidgets (measured on 3.2.8 and
3.4.0). Details and limits: docs/reference/radio-box-letters.md.

* The key. Windows looks for the letter among the controls of the window
  (``IsDialogMessage``), but a window marked as a container of controls
  (``WS_EX_CONTROLPARENT``) is only looked into, never read, and wx marks the
  frame of every group box. The mark has to stay: without it Tab does not
  enter the options. So the letter is looked up here, when Windows found no
  owner for it and hands the character to the focused window. Accelerators and
  the letters of other controls therefore come first, as they always do.
* The speech. A screen reader is told the letter by the control that has it.
  NVDA leaves the shortcut of a group out when the focus enters it, and Windows
  knows of none for an option, so the letter is annotated on the options
  (ui.shortcut_annotation).
"""
import ctypes
import logging
import sys

import wx

from ui.accessible import split_mnemonic
from ui.shortcut_annotation import set_spoken_shortcut
from ui.system_accessible import controls_in, load_code, subclass_functions

WM_SYSCHAR = 0x106
_UDM_GETBUDDY = 0x46A
_SUBCLASS_ID = 0x57AF
#: On a window whose boxes were all looked at once.
_PREPARED_ATTR = "_winzapp_radio_letters_prepared"
#: On a box: the shortcut its options were last given.
_SPOKEN_ATTR = "_winzapp_spoken_letter"

#: Sends WM_SYSCHAR of a number field to its wx window; False when this
#: process cannot have it.
_forward = None


# ── The key ──────────────────────────────────────────────────────────────────

def caption_letter(box):
    """The letter of *box*'s caption as split_mnemonic() gives it, or None."""
    return split_mnemonic(box.GetLabel())[1]


def boxes_on_screen(window):
    """The radio boxes a person can go to in *window*: not those of a hidden
    page, a disabled part, or another window it owns."""
    found = []
    for child in window.GetChildren():
        if isinstance(child, wx.TopLevelWindow) or not child.IsShown() or not child.IsEnabled():
            continue
        found.extend([child] if isinstance(child, wx.RadioBox) else boxes_on_screen(child))
    return found


def box_for_letter(window, letter, focused=None):
    """The radio box of *window* that *letter* leads to, or None. Pressed again
    in a box that shares its letter, it goes on to the next one, as with any
    other control."""
    letter = split_mnemonic("&" + letter)[1]
    matching = [box for box in boxes_on_screen(window) if letter and caption_letter(box) == letter]
    if not matching:
        return None
    current = next((i for i, box in enumerate(matching)
                    if focused is not None and box in (focused, focused.GetParent())), -1)
    return matching[(current + 1) % len(matching)]


def _on_char(event):
    """Runs for a character nothing else took, the application being the last
    to be asked. With Alt that is a letter Windows found no control for."""
    try:
        if event.AltDown() and not event.ControlDown() and event.GetUnicodeKey() != wx.WXK_NONE:
            focused = event.GetEventObject()
            box = box_for_letter(
                wx.GetTopLevelParent(focused), chr(event.GetUnicodeKey()), focused)
            if box is not None:
                box.SetFocus()      # lands on the chosen option and changes nothing
                return
    except Exception:
        logging.exception("[radio-box] the letter of a group was not handled")
    event.Skip()


# ── A number field keeps the key to itself ───────────────────────────────────

def _forwarding_code(send_message: int, next_procedure: int) -> bytes:
    """A SUBCLASSPROC that sends WM_SYSCHAR to the window given as its
    reference data and passes every other message to *next_procedure*."""
    return (b"\x81\xFA" + WM_SYSCHAR.to_bytes(4, "little")  # cmp edx, WM_SYSCHAR
            + b"\x75\x11"                                   # jne pass_on
            b"\x48\x8B\x4C\x24\x30"                         # mov rcx, [rsp+30h] (reference data)
            b"\x48\xB8" + send_message.to_bytes(8, "little")
            + b"\xFF\xE0"                                   # jmp SendMessageW
            b"\x48\xB8" + next_procedure.to_bytes(8, "little")  # pass_on:
            + b"\xFF\xE0")                                  # jmp DefSubclassProc


def _build_forward():
    install, _remove, following = subclass_functions()
    send = ctypes.cast(ctypes.WinDLL("user32").SendMessageW, ctypes.c_void_p).value
    procedure = load_code(_forwarding_code(send, following))
    # Asked again for the same window, it does nothing.
    return lambda hwnd, owner: install(hwnd, procedure, _SUBCLASS_ID, owner)


def _get_forward():
    global _forward
    if _forward is None:
        _forward = False
        import sysconfig
        if sysconfig.get_platform() == "win-amd64":
            try:
                _forward = _build_forward()
            except Exception:
                logging.warning("[radio-box] letters do not work from a number field", exc_info=True)
    return _forward


def let_letters_out_of(spin) -> None:
    """The text field of a wx.SpinCtrl is a plain Windows one. wx forwards what
    is typed there to the control, except a character with Alt, which then
    never becomes an event (wxBuddyTextWndProc)."""
    forward = _get_forward()
    if not forward:
        return
    send = ctypes.WinDLL("user32").SendMessageW
    send.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, ctypes.c_ssize_t]
    send.restype = ctypes.c_void_p
    field = send(spin.GetHandle(), _UDM_GETBUDDY, 0, 0)
    if field:
        forward(field, spin.GetHandle())


# ── The speech ───────────────────────────────────────────────────────────────

def announce_letter(box, setter=None) -> None:
    """Give the options of *box* its letter as their keyboard shortcut. Written
    only when it changed (another language)."""
    letter = caption_letter(box)
    text = f"Alt+{letter}" if letter else ""
    if text != getattr(box, _SPOKEN_ATTR, "") and set_spoken_shortcut(box, text, setter):
        setattr(box, _SPOKEN_ATTR, text)


def announce_letters(window) -> None:
    """`announce_letter` for every box in *window*. Never raises: the page they
    are on works without it."""
    if sys.platform != "win32":
        return
    try:
        for control in controls_in(window):
            if isinstance(control, wx.RadioBox):
                announce_letter(control)
    except Exception:
        logging.exception("[radio-box] the letters of a window were not announced")


# ── For the whole program ────────────────────────────────────────────────────

def _on_show(event):
    """Only the first time: the main window comes back from the tray often."""
    event.Skip()
    window = event.GetEventObject()
    if (event.IsShown() and window is not None and window.IsTopLevel()
            and not getattr(window, _PREPARED_ATTR, False)):
        setattr(window, _PREPARED_ATTR, True)
        announce_letters(window)


def _on_child_focus(event):
    """The box may be newer than its window or have a new caption."""
    event.Skip()
    try:
        control = event.GetWindow()
        if isinstance(control, wx.SpinCtrl):
            let_letters_out_of(control)
            return
        box = control if isinstance(control, wx.RadioBox) else control and control.GetParent()
        if isinstance(box, wx.RadioBox):
            announce_letter(box)
    except Exception:
        logging.exception("[radio-box] the focused control was not prepared")


def install(app) -> bool:
    """Once, as soon as there is an application, so before any window. Windows
    only: a Mac has no Alt letters."""
    if app is None or sys.platform != "win32":
        return False
    app.Bind(wx.EVT_CHAR, _on_char)
    app.Bind(wx.EVT_SHOW, _on_show)
    app.Bind(wx.EVT_CHILD_FOCUS, _on_child_focus)
    return True
