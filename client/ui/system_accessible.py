"""Lets Windows answer screen readers for buttons, check boxes and radio buttons.

Since wxWidgets 3.3.4 (check boxes and radio buttons since 3.3.2) wx creates a
C++ accessibility object for each of them the first time a screen reader asks,
and every question then travels to this process as a COM call. Windows answered
for them before, from the reader's own side. What the object adds is not used
here: the role and state of owner-drawn boxes, which WinZapp never has
(core/appearance.py), and a tooltip as the name of a button without a label.

wxPython cannot turn it off: the ``CreateAccessible`` override is left out of
the official wheels. So the question itself (``WM_GETOBJECT`` for the control)
is answered "no object of my own" before wx sees it, by a window subclass.

The subclass is a few machine instructions and not a Python callback: a callback
runs for EVERY message of the control and waits for the interpreter lock each
time. The numbers, the limits and what to try with a screen reader are in
docs/reference/native-accessible-objects.md. Where the code cannot be used
(anything but 64-bit x86) wx's object simply stays, slower and just as correct.

The same way of answering repairs Alt+letter on a wx.RadioBox. Windows takes its
frame for a fixed text and gives the focus to the control after it. Since
wxWidgets 3.3 the options are inside the frame and no longer after it, so the
focus landed on the next field. Told that the frame is not a fixed text, Windows
gives it the focus, and `_on_frame_focus` hands it to the selected option.
"""
import ctypes
import logging
import sys

import wx

WM_GETOBJECT = 0x3D
OBJID_CLIENT = -4
WM_GETDLGCODE = 0x87
_SUBCLASS_ID = 0x57AE
#: On a window whose controls were all looked at once.
_PREPARED_ATTR = "_winzapp_answers_prepared"

#: (install, remove, install_frame) once built, False when it cannot be had.
_hooks = None


def _machine_code(next_procedure: int) -> bytes:
    """A SUBCLASSPROC that returns 0 to WM_GETOBJECT for OBJID_CLIENT, what
    Windows' own DefWindowProc answers, and jumps to *next_procedure*
    (DefSubclassProc, which takes the same first four arguments) for the rest."""
    return (b"\x83\xFA\x3D"         # cmp edx, WM_GETOBJECT
            b"\x75\x09"             # jne pass_on
            b"\x41\x83\xF9\xFC"     # cmp r9d, OBJID_CLIENT
            b"\x75\x03"             # jne pass_on
            b"\x31\xC0"             # xor eax, eax
            b"\xC3"                 # ret
            b"\x48\xB8" + next_procedure.to_bytes(8, "little")  # pass_on: mov rax, next
            + b"\xFF\xE0")          # jmp rax


def _frame_machine_code(next_procedure: int) -> bytes:
    """The same with 0, "nothing in particular", for WM_GETDLGCODE."""
    return (b"\x81\xFA\x87\x00\x00\x00"  # cmp edx, WM_GETDLGCODE
            b"\x75\x03"             # jne pass_on
            b"\x31\xC0"             # xor eax, eax
            b"\xC3"                 # ret
            b"\x48\xB8" + next_procedure.to_bytes(8, "little")  # pass_on: mov rax, next
            + b"\xFF\xE0")          # jmp rax


def _load_code(code: bytes) -> int:
    """Address of *code* in memory of its own: written first, then executable
    and never writable again. Kept for the life of the process, as one page for
    every control: a window may call it at any time."""
    from ctypes import wintypes
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.VirtualAlloc.argtypes = [
        ctypes.c_void_p, ctypes.c_size_t, wintypes.DWORD, wintypes.DWORD]
    kernel32.VirtualAlloc.restype = ctypes.c_void_p
    kernel32.VirtualProtect.argtypes = [
        ctypes.c_void_p, ctypes.c_size_t, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
    kernel32.VirtualFree.argtypes = [ctypes.c_void_p, ctypes.c_size_t, wintypes.DWORD]
    address = kernel32.VirtualAlloc(None, len(code), 0x3000, 0x04)  # commit, read and write
    if not address:
        raise ctypes.WinError(ctypes.get_last_error())
    ctypes.memmove(address, code, len(code))
    before = wintypes.DWORD()
    if not kernel32.VirtualProtect(address, len(code), 0x20, ctypes.byref(before)):  # execute, read
        error = ctypes.WinError(ctypes.get_last_error())
        kernel32.VirtualFree(address, 0, 0x8000)
        raise error
    return address


def _build_hooks():
    from ctypes import wintypes
    comctl32 = ctypes.WinDLL("comctl32")
    install, remove = comctl32.SetWindowSubclass, comctl32.RemoveWindowSubclass
    install.argtypes = [wintypes.HWND, ctypes.c_void_p, ctypes.c_size_t, ctypes.c_size_t]
    remove.argtypes = [wintypes.HWND, ctypes.c_void_p, ctypes.c_size_t]
    install.restype = remove.restype = wintypes.BOOL
    following = ctypes.cast(comctl32.DefSubclassProc, ctypes.c_void_p).value
    code = _machine_code(following).ljust(32, b"\xCC")
    procedure = _load_code(code + _frame_machine_code(following))
    frame_procedure = procedure + len(code)
    # Asked again for the same window, both do nothing.
    return (lambda hwnd: install(hwnd, procedure, _SUBCLASS_ID, 0),
            lambda hwnd: remove(hwnd, procedure, _SUBCLASS_ID),
            lambda hwnd: install(hwnd, frame_procedure, _SUBCLASS_ID, 0))


def _get_hooks():
    global _hooks
    if _hooks is None:
        _hooks = False
        import sysconfig
        if sysconfig.get_platform() == "win-amd64":
            try:
                _hooks = _build_hooks()
            except Exception:
                logging.warning("[accessibility] wx answers for the buttons itself", exc_info=True)
    return _hooks


def needed() -> bool:
    """Whether this wx makes objects of its own for these controls."""
    return sys.platform == "win32" and tuple(wx.VERSION[:2]) >= (4, 3)


def _is_owner_drawn(control) -> bool:
    return ctypes.windll.user32.GetWindowLongW(ctypes.c_void_p(control.GetHandle()), -16) & 0xF == 0xB


def windows_should_answer(control) -> bool:
    """False for a control with an accessibility class of WinZapp's, which has
    something to say, and for a check box or radio button that became owner-drawn:
    Windows calls that a button, and wx's object knows what it is."""
    accessible = control.GetAccessible()
    if accessible is not None and not type(accessible).__module__.startswith("wx."):
        return False
    return not (isinstance(control, (wx.CheckBox, wx.RadioButton)) and _is_owner_drawn(control))


def _on_frame_focus(event):
    """The frame of a radio box took the focus itself, which only Alt+letter
    does: wx sends this event for its options too."""
    event.Skip()
    box = event.GetEventObject()
    user32 = ctypes.windll.user32
    user32.GetFocus.restype = ctypes.c_void_p
    if box and user32.GetFocus() == box.GetHandle():
        box.SetFocus()


def _update_frame(box) -> None:
    hooks = _get_hooks()
    if hooks and not getattr(box, _PREPARED_ATTR, False):
        setattr(box, _PREPARED_ATTR, True)
        box.Bind(wx.EVT_SET_FOCUS, _on_frame_focus)
        hooks[2](box.GetHandle())


def update_control(control) -> None:
    """Put Windows, or wx, in charge of answering for *control*, and make the
    letter of a radio box work. Nothing for any other kind of control."""
    if isinstance(control, wx.RadioBox):
        _update_frame(control)
        return
    if not isinstance(control, (wx.AnyButton, wx.CheckBox, wx.RadioButton)):
        return
    hooks = _get_hooks()
    if hooks:
        install, remove = hooks[:2]
        (install if windows_should_answer(control) else remove)(control.GetHandle())


def update_window(window) -> None:
    """`update_control` for everything inside *window*, the buttons of a
    wx.RadioBox included."""
    pending = [window]
    while pending:
        current = pending.pop()
        try:
            update_control(current)
            pending.extend(c for c in current.GetChildren() if not isinstance(c, wx.TopLevelWindow))
        except RuntimeError:        # destroyed while being walked
            continue


def update_new_controls(window) -> None:
    """The same for controls added to a window that is already on screen. Never
    raises: the page they are on works without it."""
    if not needed():
        return
    try:
        update_window(window)
    except Exception:
        logging.exception("[accessibility] new controls were not prepared")


def _on_show(event):
    """Only the first time: the main window comes back from the tray again and
    again, and what was added since is prepared when it takes the focus."""
    event.Skip()
    try:
        window = event.GetEventObject()
        if (event.IsShown() and window is not None and window.IsTopLevel()
                and not getattr(window, _PREPARED_ATTR, False)):
            setattr(window, _PREPARED_ATTR, True)
            update_window(window)
    except Exception:
        logging.exception("[accessibility] a window that was just shown was not prepared")


def _on_child_focus(event):
    """The control may be newer than its window, or have got or lost an
    accessibility class since: looked at again each time it takes the focus."""
    event.Skip()
    try:
        control = event.GetWindow()
        if control:
            update_control(control)
    except Exception:
        logging.exception("[accessibility] the focused control was not prepared")


def install(app) -> bool:
    """Once, as soon as there is an application, so before any window: each one
    is prepared when it is shown, and a control again when it takes the focus.
    Returns whether there was anything to do."""
    if app is None or not needed() or not _get_hooks():
        return False
    app.Bind(wx.EVT_SHOW, _on_show)
    app.Bind(wx.EVT_CHILD_FOCUS, _on_child_focus)
    return True
