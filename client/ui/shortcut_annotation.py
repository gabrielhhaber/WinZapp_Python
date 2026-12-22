"""Tells a screen reader a control's keyboard shortcut without a wx.Accessible.

A control with a ``wx.Accessible`` answers every question of the screen reader
itself, each one a call from the reader's process into this one. Measured with
NVDA, a button that had one spoke about 100 ms later on Tab than a button
without (130 ms against 30 ms), although its class only supplied the shortcut.

Windows' direct annotation (``IAccPropServices``) replaces one property and
leaves the control its standard accessibility object, which the screen reader
reads on its own side. The shortcut is the one the user configured, named in
the app's language, so it is written again whenever shortcuts are refreshed.
"""
import logging
import sys
import weakref

from ui.shortcut_bindings import control_shortcut, main_window_for

_OBJID_CLIENT = 0xFFFFFFFC
_CLSID_ACC_PROP_SERVICES = "{B5F8350B-0548-48B1-A6EE-88BD00B4A5E7}"
_IID_ACC_PROP_SERVICES = "{6E26E776-04F0-495D-80E4-3330352E3169}"
_PROPID_ACC_KEYBOARDSHORTCUT = "{7D9BCEEE-7D1E-4979-9382-5180F4172C34}"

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


def set_keyboard_shortcut(hwnd, text) -> bool:
    """Annotate window *hwnd* with *text* as its keyboard shortcut. False when
    Windows refuses or there is no annotation service."""
    services = _acc_prop_services()
    if services is None or not hwnd:
        return False
    try:
        from comtypes import GUID
        services.SetHwndPropStr(hwnd, _OBJID_CLIENT, 0, GUID(_PROPID_ACC_KEYBOARDSHORTCUT), text)
    except Exception:
        logging.warning("[shortcut-annotation] could not annotate a control.", exc_info=True)
        return False
    return True


class _Annotation:
    __slots__ = ("control", "fallback", "candidates", "text")

    def __init__(self, control, fallback, candidates):
        self.control = weakref.ref(control)
        self.fallback = fallback
        self.candidates = tuple(candidates)
        self.text = None


def _apply(annotation, window, setter) -> bool:
    """Write the control's current shortcut. False once the control is gone
    or Windows refused it."""
    control = annotation.control()
    if not control:  # collected, or a wx window already destroyed
        return False
    text = control_shortcut(control, annotation.fallback, annotation.candidates, window)
    if text == annotation.text:
        return True
    if not setter(control.GetHandle(), text):
        return False
    annotation.text = text
    return True


def annotate_shortcut(control, fallback, candidates, accessible=None, setter=None) -> bool:
    """Announce *control*'s shortcut (the binding of the first of *candidates*
    in scope, else *fallback*) by annotation, and keep it current.

    *accessible* builds the ``wx.Accessible`` that did this job before; it is
    installed only when the annotation cannot be written, so the shortcut is
    never lost. Returns True when the annotation is in place."""
    setter = setter or set_keyboard_shortcut
    window = main_window_for(control)
    annotation = _Annotation(control, fallback, candidates)
    if not _apply(annotation, window, setter):
        if accessible is not None:
            control.SetAccessible(accessible())
        return False
    if window is not None:
        annotations = getattr(window, "_shortcut_annotations", None)
        if annotations is None:
            annotations = window._shortcut_annotations = []
        annotations.append(annotation)
    return True


def refresh_shortcut_annotations(window, setter=None):
    """Rewrite every annotation whose shortcut changed (a new binding, another
    language, an accelerator table built after the control)."""
    annotations = getattr(window, "_shortcut_annotations", None)
    if not annotations:
        return
    setter = setter or set_keyboard_shortcut
    annotations[:] = [a for a in annotations if _apply(a, window, setter)]
