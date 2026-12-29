"""Bring a modal dialog in front when its parent window is hidden in the tray.

A dialog owned by a hidden top-level window (autostart with --background, or a
window closed to the tray) opens without anything telling Windows to activate
it: the process is not the foreground one, so foreground-stealing prevention
turns the activation into a flashing taskbar button at best, and the dialog
sits unseen behind other windows with no keyboard focus. For a blind user that
is the same as no dialog. The update prompts hit exactly that.

``restore_window`` has the working recipe (attach our input queue to the
foreground thread's, then SetForegroundWindow); it is reused here for a dialog
instead of the main window, which stays hidden.

The prompt is spoken BEFORE the raise, whatever the raise achieves: whether a
dialog really came to the front cannot be known from here, and a blind user must
never be left with a modal nobody announced. (A screen reader that then reads the
focused dialog as well repeats it once; silence is the worse failure.)

Message boxes are real ``wx.Dialog``s in the hidden case, not
``wx.MessageDialog``: on Windows that one is the native message box, which has
no wx handle to raise and reports ``IsShown()`` False.
"""

import ctypes
import logging
import sys
from ctypes import wintypes

import wx

# Long enough for ShowModal() to have shown the dialog (the timer is armed
# before ShowModal() and fires inside its event loop), short enough that the
# user does not sit in silence.
_FRONT_DELAY_MS = 200


def parent_is_hidden(main_window) -> bool:
    """True when the main window is not on screen: tray-hidden or never shown."""
    return bool(getattr(main_window, "_window_hidden", False)
                or getattr(main_window, "background_mode", False))


def foreground_window() -> int:
    """The handle of the window in front (any program's), 0 off Windows or
    when none is: what a global-hotkey dialog hands focus back to."""
    if sys.platform != "win32":
        return 0
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.GetForegroundWindow.restype = wintypes.HWND
    return user32.GetForegroundWindow() or 0


def force_foreground(hwnd, *, topmost: bool = False) -> bool:
    """SetForegroundWindow that survives the foreground lock; True if *hwnd*
    really is the foreground window afterwards. False for a null handle and off
    Windows.

    ``topmost`` first lifts the window above whatever program is in front
    (HWND_TOPMOST, then HWND_NOTOPMOST straight after so it is not pinned
    there and Alt+Tab still works): the incoming-call popup and the call
    window, which have to come up over another program's window."""
    if not hwnd or sys.platform != "win32":
        return False
    # A private WinDLL: argtypes/restype set on ctypes.windll.user32 would
    # change every other caller in the process (restore_window uses defaults).
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
    user32.AttachThreadInput.argtypes = [wintypes.DWORD, wintypes.DWORD, wintypes.BOOL]
    user32.AttachThreadInput.restype = wintypes.BOOL
    for name in ("BringWindowToTop", "SetForegroundWindow", "SetActiveWindow"):
        func = getattr(user32, name)
        func.argtypes = [wintypes.HWND]
        func.restype = wintypes.BOOL if name != "SetActiveWindow" else wintypes.HWND
    user32.SetWindowPos.argtypes = [
        wintypes.HWND, wintypes.HWND, ctypes.c_int, ctypes.c_int,
        ctypes.c_int, ctypes.c_int, wintypes.UINT]
    user32.SetWindowPos.restype = wintypes.BOOL
    kernel32.GetCurrentThreadId.restype = wintypes.DWORD

    target = wintypes.HWND(hwnd)
    attached = False
    fg_thread = cur_thread = 0
    try:
        fg_hwnd = user32.GetForegroundWindow()
        fg_thread = user32.GetWindowThreadProcessId(fg_hwnd, None) if fg_hwnd else 0
        cur_thread = kernel32.GetCurrentThreadId()
        if fg_thread and fg_thread != cur_thread:
            attached = bool(user32.AttachThreadInput(fg_thread, cur_thread, True))
        if topmost:
            flags = 0x0001 | 0x0002 | 0x0040  # SWP_NOSIZE | SWP_NOMOVE | SWP_SHOWWINDOW
            user32.SetWindowPos(target, wintypes.HWND(-1), 0, 0, 0, 0, flags)
            user32.SetWindowPos(target, wintypes.HWND(-2), 0, 0, 0, 0, flags)
        user32.BringWindowToTop(target)
        user32.SetForegroundWindow(target)
        user32.SetActiveWindow(target)
    finally:
        if attached:
            user32.AttachThreadInput(fg_thread, cur_thread, False)
    return user32.GetForegroundWindow() == hwnd


def open_modal_dialog(windows):
    """The modal dialog on screen, newest first, among *windows*
    (wx.GetTopLevelWindows()), or None.

    While one is open the main window is disabled: the global hotkey brought
    the window forward and nothing in it answered, the dialog (an update
    prompt left waiting in the tray) staying behind it. Reported as WinZapp
    "unavailable" after the hotkey with the updater open."""
    for window in reversed(list(windows or ())):
        try:
            # only a dialog has IsModal (a frame never disables the window)
            is_modal = getattr(window, "IsModal", None)
            if callable(is_modal) and window.IsShown() and is_modal():
                return window
        except RuntimeError:        # destroyed while being walked
            continue
    return None


def bring_modal_to_front(window, *, topmost: bool = False) -> bool:
    """Raise *window* and give it the foreground; False when Windows kept it.
    ``topmost`` as in ``force_foreground``: for a dialog opened over another
    program's window (the virtual buffer's composer)."""
    try:
        if not window.IsShown():
            return False
        window.Raise()
        return force_foreground(window.GetHandle(), topmost=topmost)
    except RuntimeError:
        return False


def bring_open_question_to_front(main_window) -> bool:
    """Raise the question already open over *main_window*, whichever kind it is.

    With the window hidden, or with a "don't show again" box, it is a real wx
    dialog; otherwise the native message box, which wx does not know (see above)
    but Windows does: it is the last active popup of its owner. Windows is asked first: with Settings open under
    the question, wx would only know of Settings."""
    owner = main_window.GetHandle()
    popup = _last_active_popup(owner)
    if popup and popup != owner:
        return force_foreground(popup)
    modal = open_modal_dialog(wx.GetTopLevelWindows())
    return modal is not None and bring_modal_to_front(modal)


def _last_active_popup(hwnd) -> int:
    if not hwnd or sys.platform != "win32":
        return 0
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.GetLastActivePopup.argtypes = [wintypes.HWND]
    user32.GetLastActivePopup.restype = wintypes.HWND
    return user32.GetLastActivePopup(hwnd) or 0


def renotify_focus(window) -> bool:
    """Fire the focus event again for the control focused in *window*, once
    *window* really is in front; False when it is not.

    A dialog a global hotkey opens over another program focuses its field
    before Windows hands it the foreground. NVDA drops that focus event and
    stays on the other program, saying nothing (about half the opens of the
    virtual buffer's composer, VM). A screen reader ignores a repeat for the
    object it already has, so an open it did announce is not read twice."""
    try:
        if not window.IsShown() or foreground_window() != window.GetHandle():
            return False
        focused = window.FindFocus()
        hwnd = focused.GetHandle() if focused else window.GetHandle()
    except RuntimeError:
        return False
    _notify_focus(hwnd)
    return True


def _notify_focus(hwnd) -> None:
    if sys.platform != "win32":
        return
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.NotifyWinEvent.argtypes = [wintypes.DWORD, wintypes.HWND, wintypes.LONG, wintypes.LONG]
    user32.NotifyWinEvent.restype = None
    # EVENT_OBJECT_FOCUS on the control's client area, as Windows fires it.
    user32.NotifyWinEvent(0x8005, wintypes.HWND(hwnd), -4, 0)


def _speak(announce) -> None:
    if announce is None:
        return
    try:
        announce()
    except Exception:
        logging.exception("[dialog_foreground] announcing the dialog failed")


def bring_to_front_if_hidden(main_window, dialog, announce=None) -> None:
    """Call right before ``dialog.ShowModal()``. With the main window visible it
    does nothing (normal ownership already behaves). With it hidden, calls
    *announce* now and brings the dialog to the front shortly after it shows."""
    if not parent_is_hidden(main_window):
        return
    _speak(announce)

    def _front():
        try:
            if not dialog.IsShown():
                return  # answered or closed before the timer fired
            dialog.Raise()
            if not force_foreground(dialog.GetHandle()):
                logging.info("[dialog_foreground] Windows kept the foreground; the "
                             "dialog is open but was only announced")
        except RuntimeError:
            return  # the C++ dialog is already gone
        except Exception:
            logging.exception("[dialog_foreground] bringing the dialog to the front failed")

    wx.CallLater(_FRONT_DELAY_MS, _front)


def message_box_buttons(style: int):
    """(button ids, default id, escape id) for a wx.MessageBox style: the
    buttons and the default the native box would have had."""
    if style & wx.YES_NO:
        default = wx.ID_NO if style & wx.NO_DEFAULT else wx.ID_YES
        return [wx.ID_YES, wx.ID_NO], default, wx.ID_NO
    return [wx.ID_OK], wx.ID_OK, wx.ID_OK


#: What wx.MessageBox answers, which callers compare against.
_ANSWER = {wx.ID_YES: wx.YES, wx.ID_NO: wx.NO, wx.ID_OK: wx.OK}

#: Locale key of each button's label. wx's stock labels come from a catalogue
#: that is English here (the client never creates a wx.Locale), so the app's
#: own i18n names them.
_LABEL_KEY = {wx.ID_YES: "button_yes", wx.ID_NO: "button_no", wx.ID_OK: "ok"}

#: Longest message shown in full; a longer one (an npm error dump) would make a
#: dialog taller than the screen, with the buttons out of reach.
MAX_MESSAGE_CHARS = 1200


def cap_message(message: str, limit: int = MAX_MESSAGE_CHARS):
    """(text to show, whether it was cut). The caller logs the full text."""
    if len(message) <= limit:
        return message, False
    return message[:limit].rstrip() + "…", True


class _HiddenParentMessage(wx.Dialog):
    """Plain message with stock buttons: the same labels, default and Escape
    behaviour as the message box it stands in for."""

    def __init__(self, parent, message, title, style, labels=None):
        super().__init__(parent, title=title, style=wx.DEFAULT_DIALOG_STYLE)
        ids, default, escape = message_box_buttons(style)
        shown, cut = cap_message(message)
        if cut:
            logging.info("[dialog_foreground] message cut for display; full text: %s", message)
        margin = self.FromDIP(12)
        sizer = wx.BoxSizer(wx.VERTICAL)
        label = wx.StaticText(self, label=shown)
        label.Wrap(self.FromDIP(420))
        sizer.Add(label, 0, wx.ALL, margin)
        row = wx.BoxSizer(wx.HORIZONTAL)
        buttons = {}
        i18n = getattr(parent, "i18n", None)
        for ident in ids:
            text = (labels or {}).get(ident) or (i18n.t(_LABEL_KEY[ident]) if i18n else "")
            btn = wx.Button(self, ident, label=text)
            btn.Bind(wx.EVT_BUTTON, lambda event, i=ident: self.EndModal(i))
            row.Add(btn, 0, wx.RIGHT, self.FromDIP(4))
            buttons[ident] = btn
        sizer.Add(row, 0, wx.ALIGN_CENTER | wx.LEFT | wx.RIGHT | wx.BOTTOM, margin)
        self.SetSizerAndFit(sizer)
        self.SetEscapeId(escape)
        buttons[default].SetDefault()
        buttons[default].SetFocus()
        self.CentreOnScreen()


def choice_box(main_window, message, title, yes_label, no_label, announce=None,
               hidden_dialog=None, visible_dialog=None) -> bool:
    """A question with two custom-labelled buttons; True for the first. "No" is
    the default and what Escape or closing answers. With the main window hidden
    (autostart, tray) it is a real dialog that is announced and brought to the
    front, like message_box(); visible, the native box.

    ``hidden_dialog`` / ``visible_dialog`` are the dialog classes, a parameter
    so the rules are tested without opening a window."""
    style = wx.YES_NO | wx.NO_DEFAULT | wx.ICON_INFORMATION
    if parent_is_hidden(main_window):
        dialog = (hidden_dialog or _HiddenParentMessage)(
            main_window, message, title, style, {wx.ID_YES: yes_label, wx.ID_NO: no_label})
        try:
            bring_to_front_if_hidden(main_window, dialog, announce)
            return dialog.ShowModal() == wx.ID_YES
        finally:
            dialog.Destroy()
    dialog = (visible_dialog or wx.MessageDialog)(main_window, message, title, style)
    dialog.SetYesNoLabels(yes_label, no_label)
    try:
        return dialog.ShowModal() == wx.ID_YES
    finally:
        dialog.Destroy()


def message_box(main_window, message, title, style, announce=None):
    """``wx.MessageBox`` that comes to the front when the main window is hidden.

    With the main window visible it is exactly ``wx.MessageBox``; hidden, it is
    a ``_HiddenParentMessage`` so there is a handle to bring forward.
    """
    if not parent_is_hidden(main_window):
        return wx.MessageBox(message, title, style, main_window)
    dlg = _HiddenParentMessage(main_window, message, title, style)
    try:
        bring_to_front_if_hidden(main_window, dlg, announce)
        return _ANSWER.get(dlg.ShowModal(), wx.NO)
    finally:
        dlg.Destroy()
