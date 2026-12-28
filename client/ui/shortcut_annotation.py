"""Tells a screen reader a control's keyboard shortcut without a wx.Accessible.

A control with a ``wx.Accessible`` answers every question of the screen reader
itself, each one a call from the reader's process into this one. Measured with
NVDA on Tab, in a WinZapp just opened: 43-46 ms to speech for a button that
had one, 21-24 ms for the same kind of button annotated instead. After five
hours open the first had grown to 126-174 ms. The classes concerned only
supplied the shortcut.

wxWidgets 3.4 brought an object of its own back for every button; Windows is put
in charge again by ui/system_accessible.py, without which annotating a button
would save nothing.

Windows' direct annotation (``IAccPropServices``) replaces one property and
leaves the control its standard accessibility object, which the screen reader
reads on its own side. The text still comes from the control's
``wx.Accessible`` class (ui.accessible), which is asked but never installed:
the binding the user configured, in the app's language, written again
whenever shortcuts are refreshed.

The messages list is named the same way (``annotate_name``): its class only
named it, and a screen reader asks a list its role and name again for every
row the user moves to.
"""
import logging
import sys
import weakref

from ui.shortcut_bindings import main_window_for

_OBJID_CLIENT = 0xFFFFFFFC
_CLSID_ACC_PROP_SERVICES = "{B5F8350B-0548-48B1-A6EE-88BD00B4A5E7}"
_IID_ACC_PROP_SERVICES = "{6E26E776-04F0-495D-80E4-3330352E3169}"
_PROPID_ACC_KEYBOARDSHORTCUT = "{7D9BCEEE-7D1E-4979-9382-5180F4172C34}"
_PROPID_ACC_NAME = "{608D3DF8-8128-4AA7-A428-F55E49267291}"
_PROPID_ACC_DESCRIPTION = "{4D48DFE4-BD3F-491F-A648-492D6F20C588}"
#: On a control that has the shortcut of a command.
_OWN_SHORTCUT_ATTR = "_winzapp_own_shortcut"

_services = None
_unavailable = False


def _acc_prop_services():
    """The process-wide annotation service, or None where there is none."""
    global _services, _unavailable
    if _services is not None or _unavailable:
        return _services
    if sys.platform != "win32":
        _unavailable = True
        return None
    try:
        import ctypes
        from ctypes import wintypes
        from comtypes import COMMETHOD, GUID, HRESULT, CoCreateInstance, IUnknown
        from comtypes.automation import VARIANT

        class IAccPropServices(IUnknown):
            _iid_ = GUID(_IID_ACC_PROP_SERVICES)
            # Only the first five slots of the vtable, in its order; the
            # three before SetHwndPropStr are declared to keep its position.
            _methods_ = [
                COMMETHOD([], HRESULT, "SetPropValue",
                          (["in"], ctypes.c_void_p, "id_string"), (["in"], wintypes.DWORD, "length"),
                          (["in"], GUID, "prop"), (["in"], VARIANT, "value")),
                COMMETHOD([], HRESULT, "SetPropServer",
                          (["in"], ctypes.c_void_p, "id_string"), (["in"], wintypes.DWORD, "length"),
                          (["in"], ctypes.c_void_p, "props"), (["in"], ctypes.c_int, "count"),
                          (["in"], ctypes.c_void_p, "server"), (["in"], ctypes.c_int, "scope")),
                COMMETHOD([], HRESULT, "ClearProps",
                          (["in"], ctypes.c_void_p, "id_string"), (["in"], wintypes.DWORD, "length"),
                          (["in"], ctypes.c_void_p, "props"), (["in"], ctypes.c_int, "count")),
                COMMETHOD([], HRESULT, "SetHwndProp",
                          (["in"], wintypes.HWND, "hwnd"), (["in"], wintypes.DWORD, "object_id"),
                          (["in"], wintypes.DWORD, "child_id"), (["in"], GUID, "prop"),
                          (["in"], VARIANT, "value")),
                COMMETHOD([], HRESULT, "SetHwndPropStr",
                          (["in"], wintypes.HWND, "hwnd"), (["in"], wintypes.DWORD, "object_id"),
                          (["in"], wintypes.DWORD, "child_id"), (["in"], GUID, "prop"),
                          (["in"], wintypes.LPCWSTR, "text")),
            ]

        _services = CoCreateInstance(GUID(_CLSID_ACC_PROP_SERVICES), IAccPropServices)
    except Exception:
        _unavailable = True
        logging.warning("[shortcut-annotation] Windows annotation service unavailable; "
                        "controls keep their wx.Accessible.", exc_info=True)
    return _services


def _set_text_property(hwnd, prop, text) -> bool:
    services = _acc_prop_services()
    if services is None or not hwnd:
        return False
    try:
        from comtypes import GUID
        services.SetHwndPropStr(hwnd, _OBJID_CLIENT, 0, GUID(prop), text)
    except Exception:
        logging.warning("[shortcut-annotation] could not annotate a control.", exc_info=True)
        return False
    return True


def set_keyboard_shortcut(hwnd, text) -> bool:
    """Annotate window *hwnd* with *text* as its keyboard shortcut. False when
    Windows refuses or there is no annotation service."""
    return _set_text_property(hwnd, _PROPID_ACC_KEYBOARDSHORTCUT, text)


def set_description(hwnd, text) -> bool:
    """Annotate window *hwnd* with *text* as its description."""
    return _set_text_property(hwnd, _PROPID_ACC_DESCRIPTION, text)


def set_spoken_shortcut(control, text, setter=None) -> bool:
    """Annotate *control* with *text* wherever its shortcut is read from. For a
    group of options (wx.RadioBox) that is the description as well: NVDA never
    reads the shortcut of a group the focus enters, and reads the description
    right after its name ("Filter chats grouping Alt+Shift+F"). False when
    Windows refuses."""
    import wx
    hwnd = control.GetHandle()
    written = (setter or set_keyboard_shortcut)(hwnd, text)
    if written and isinstance(control, wx.RadioBox):
        written = (setter or set_description)(hwnd, text)
    return written


def has_own_shortcut(control) -> bool:
    """Whether `annotate_shortcut` speaks for *control*: a command's shortcut,
    which the letter of its label must not replace."""
    return getattr(control, _OWN_SHORTCUT_ATTR, False)


def set_name(hwnd, text) -> bool:
    """Annotate window *hwnd* with *text* as the name of the control itself;
    its rows keep theirs. False when Windows refuses or there is no
    annotation service."""
    return _set_text_property(hwnd, _PROPID_ACC_NAME, text)


class _Annotation:
    __slots__ = ("control", "accessible", "text")

    def __init__(self, control, accessible):
        self.control = weakref.ref(control)
        self.accessible = accessible
        self.text = None


def _apply(annotation, setter) -> bool:
    """Write the control's current shortcut. False once the control is gone
    or Windows refused it."""
    control = annotation.control()
    if not control:  # collected, or a wx window already destroyed
        return False
    text = annotation.accessible.GetKeyboardShortcut(0)[1] or ""
    if text == annotation.text:
        return True
    if not set_spoken_shortcut(control, text, setter):
        return False
    annotation.text = text
    return True


def annotate_shortcut(control, accessible, setter=None) -> bool:
    """Announce on *control* the shortcut *accessible* reports, by annotation,
    and keep it current.

    *accessible* is an instance of the ``wx.Accessible`` class that used to be
    passed to ``SetAccessible()``; it must answer ``GetKeyboardShortcut()``
    and nothing else, since nothing else is carried over. It is installed
    after all when the annotation cannot be written, so the shortcut is never
    lost. Returns True when the annotation is in place."""
    setter = setter or set_keyboard_shortcut
    accessible._annotated_control = weakref.ref(control)
    setattr(control, _OWN_SHORTCUT_ATTR, True)
    annotation = _Annotation(control, accessible)
    if not _apply(annotation, setter):
        del accessible._annotated_control
        control.SetAccessible(accessible)
        return False
    window = main_window_for(control)
    if window is not None:
        annotations = getattr(window, "_shortcut_annotations", None)
        if annotations is None:
            annotations = window._shortcut_annotations = []
        annotations.append(annotation)
    return True


def annotate_name(control, accessible, setter=None) -> bool:
    """Name *control* what *accessible* reports for the control itself, by
    annotation. Call it again once that name changed (another language).

    *accessible* is an instance of the ``wx.Accessible`` class that used to be
    passed to ``SetAccessible()``. Only its name is carried over, so it must
    answer nothing else that differs from the plain control. It is installed
    after all when the annotation cannot be written, and from then on answers
    for itself. Returns True when the annotation is in place."""
    if getattr(accessible, "_installed_on_control", False):
        return False
    setter = setter or set_name
    if setter(control.GetHandle(), accessible.GetName(0)[1] or ""):
        return True
    accessible._installed_on_control = True
    control.SetAccessible(accessible)
    return False


def refresh_shortcut_annotations(window, setter=None):
    """Rewrite every annotation whose shortcut changed (a new binding, another
    language, an accelerator table built after the control)."""
    annotations = getattr(window, "_shortcut_annotations", None)
    if not annotations:
        return
    setter = setter or set_keyboard_shortcut
    annotations[:] = [a for a in annotations if _apply(a, setter)]
