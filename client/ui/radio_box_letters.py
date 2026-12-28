"""The Alt+letter in the caption of a wx.RadioBox: makes it work, and be read.

Neither comes by itself, in any version of wxWidgets (measured on 3.2.8 and
3.4.0). Details, measurements and limits: docs/reference/radio-box-letters.md.

* The key. Windows looks for the letter among the controls of the window
  (``IsDialogMessage``), but a window marked as a container of controls
  (``WS_EX_CONTROLPARENT``) is only looked into, never read, and wx marks the
  frame of every group box. The mark has to stay: without it Tab does not
  enter the options. A letter without an owner is not given back to the focused
  control: Windows asks the window for a menu with it (``SC_KEYMENU``), and that
  question is where the letter is looked up here. Accelerators and the letters
  of other controls therefore come first, as they always do.
* The speech. NVDA leaves the shortcut of a group out when the focus enters it,
  but reads its description, so the letter is annotated as that too
  (ui.shortcut_annotation).
"""
import ctypes
import logging
import sys

import wx

from ui.accessible import split_mnemonic
from ui.shortcut_annotation import has_own_shortcut, set_spoken_shortcut
from ui.system_accessible import controls_in, load_code, subclass_functions

WM_SYSCOMMAND = 0x112
SC_KEYMENU = 0xF100
_SUBCLASS_ID = 0x57AF
#: On a window whose boxes were all looked at once.
_PREPARED_ATTR = "_winzapp_radio_letters_prepared"
#: On a box: the shortcut it was last given.
_SPOKEN_ATTR = "_winzapp_spoken_letter"

#: Watches a window for a letter without an owner; False when this process
#: cannot have it.
_watch = None


# ── Which box a letter leads to ──────────────────────────────────────────────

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


def _opens_a_menu(window, letter):
    bar = window.GetMenuBar() if isinstance(window, wx.Frame) else None
    return bar is not None and any(
        split_mnemonic(bar.GetMenuLabel(i))[1] == letter for i in range(bar.GetMenuCount()))


def box_for_letter(window, letter, focused=None):
    """The radio box of *window* that *letter* leads to, or None, also when it
    opens a menu of the window. Pressed again in a box that shares its letter,
    it goes on to the next one, as with any other control."""
    letter = split_mnemonic("&" + letter)[1]
    if not letter:
        return None
    matching = [box for box in boxes_on_screen(window) if caption_letter(box) == letter]
    if not matching or _opens_a_menu(window, letter):
        return None
    current = next((i for i, box in enumerate(matching)
                    if focused is not None and box in (focused, focused.GetParent())), -1)
    return matching[(current + 1) % len(matching)]


def go_to_letter(letter) -> bool:
    """Focus the box *letter* leads to in the window that has the keyboard: on
    its chosen option, changing nothing."""
    try:
        focused = wx.Window.FindFocus()
        box = focused and box_for_letter(wx.GetTopLevelParent(focused), letter, focused)
        if box:
            box.SetFocus()
            return True
    except Exception:
        logging.exception("[radio-box] the letter of a group was not handled")
    return False


# ── Where a letter without an owner arrives ──────────────────────────────────

def _filter_code(callback: int, next_procedure: int) -> bytes:
    """A SUBCLASSPROC that passes to *callback* only the question for a menu
    with a letter (not Alt alone, 0, nor Alt+Space), and everything else to
    *next_procedure*. In machine code because it sees every message of the
    window, and a Python callback waits for the interpreter lock each time."""
    return (b"\x81\xFA" + WM_SYSCOMMAND.to_bytes(4, "little")   # cmp edx, WM_SYSCOMMAND
            + b"\x75\x21"                                       # jne pass_on
            b"\x44\x89\xC0"                                     # mov eax, r8d
            b"\x25\xF0\xFF\x00\x00"                             # and eax, 0FFF0h
            b"\x3D" + SC_KEYMENU.to_bytes(4, "little")          # cmp eax, SC_KEYMENU
            + b"\x75\x12"                                       # jne pass_on
            b"\x49\x83\xF9\x20"                                 # cmp r9, 20h
            b"\x76\x0C"                                         # jbe pass_on
            b"\x48\xB8" + callback.to_bytes(8, "little")
            + b"\xFF\xE0"                                       # jmp callback
            b"\x48\xB8" + next_procedure.to_bytes(8, "little")  # pass_on:
            + b"\xFF\xE0")                                      # jmp DefSubclassProc


def _build_watch():
    install, _remove, following = subclass_functions()
    result = ctypes.c_ssize_t
    message = (result, ctypes.c_void_p, ctypes.c_uint, ctypes.c_size_t, result)
    pass_on = ctypes.WINFUNCTYPE(*message)(following)

    @ctypes.WINFUNCTYPE(*message, ctypes.c_size_t, ctypes.c_size_t)
    def asked(hwnd, number, wparam, lparam, _identity, _data):
        if 0 < lparam <= 0xFFFF and go_to_letter(chr(lparam)):
            return 0
        return pass_on(hwnd, number, wparam, lparam)

    procedure = load_code(_filter_code(ctypes.cast(asked, ctypes.c_void_p).value, following))

    def watch(hwnd):
        # Asked again for the same window, it does nothing.
        return install(hwnd, procedure, _SUBCLASS_ID, 0)
    watch.callback = asked      # kept alive as long as the code that calls it
    return watch


def _get_watch():
    global _watch
    if _watch is None:
        _watch = False
        import sysconfig
        if sysconfig.get_platform() == "win-amd64":
            try:
                _watch = _build_watch()
            except Exception:
                logging.warning("[radio-box] the letters of groups do not work", exc_info=True)
    return _watch


def watch_letters_from(control) -> None:
    """Watch *control* and every window around it. Which of them Windows asks
    depends on the control (a multi-line field is asked itself) and on the kind
    of window (a dialog, or the outermost panel of a frame)."""
    watch = _get_watch()
    while watch and control:
        watch(control.GetHandle())
        control = None if control.IsTopLevel() else control.GetParent()


# ── The speech ───────────────────────────────────────────────────────────────

def announce_letter(box, setter=None) -> None:
    """Give *box* its letter as the shortcut a screen reader reads. Written
    only when it changed (another language), and never over the shortcut of a
    command (the chat filter's)."""
    if has_own_shortcut(box):
        return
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
    """The control may be newer than its window, and a box have a new caption."""
    event.Skip()
    try:
        control = event.GetWindow()
        if not control:
            return
        watch_letters_from(control)
        box = control if isinstance(control, wx.RadioBox) else control.GetParent()
        if isinstance(box, wx.RadioBox):
            announce_letter(box)
    except Exception:
        logging.exception("[radio-box] the focused control was not prepared")


def install(app) -> bool:
    """Once, as soon as there is an application, so before any window. Windows
    only: a Mac has no Alt letters."""
    if app is None or sys.platform != "win32":
        return False
    app.Bind(wx.EVT_SHOW, _on_show)
    app.Bind(wx.EVT_CHILD_FOCUS, _on_child_focus)
    return True
