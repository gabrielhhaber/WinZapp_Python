"""What the two message list controls keep of a line separator in a row.

Measured in a hidden window (tests/conftest.py hidden_frame), so nothing is shown
or focused. It proves the control STORES the row whole, that it is still ONE item,
and that the MSAA name of the item (what a screen reader's IAccessible client
gets) carries the same text. It does not prove how NVDA, JAWS or a braille display
speak or show it: that takes a listening test (see docs/reference/message-pipeline.md).
"""
import ctypes
import sys
from ctypes import wintypes

import pytest

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="Win32 list controls")

SEPARATORS = {"space": ". ", "LF": "\n", "CRLF": "\r\n", "CR": "\r", "LS": "\u2028", "PS": "\u2029"}
IID_IACCESSIBLE = b"\xe0\x36\x87\x61\x3d\x3c\xcf\x11\x81\x0c\x00\xaa\x00\x38\x9b\x71"
OBJID_CLIENT = 0xFFFFFFFC


class _Variant(ctypes.Structure):
    _fields_ = [("vt", ctypes.c_ushort), ("r1", ctypes.c_ushort), ("r2", ctypes.c_ushort),
                ("r3", ctypes.c_ushort), ("val", ctypes.c_longlong), ("pad", ctypes.c_longlong)]


def _msaa_name(hwnd, child_id):
    """The IAccessible name of child *child_id* of window *hwnd*, or None."""
    oleacc = ctypes.WinDLL("oleacc")
    iid = (ctypes.c_byte * 16)(*IID_IACCESSIBLE)
    pointer = ctypes.c_void_p()
    if oleacc.AccessibleObjectFromWindow(wintypes.HWND(hwnd), OBJID_CLIENT, ctypes.byref(iid),
                                         ctypes.byref(pointer)) != 0 or not pointer.value:
        return None
    vtable = ctypes.cast(ctypes.cast(pointer, ctypes.POINTER(ctypes.c_void_p))[0],
                         ctypes.POINTER(ctypes.c_void_p))
    get_name = ctypes.WINFUNCTYPE(ctypes.HRESULT, ctypes.c_void_p, _Variant,
                                  ctypes.POINTER(ctypes.c_void_p))(vtable[10])
    release = ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(vtable[2])
    out = ctypes.c_void_p()
    try:
        get_name(pointer, _Variant(3, 0, 0, 0, child_id, 0), ctypes.byref(out))
        return ctypes.wstring_at(out.value) if out.value else None
    except OSError:
        return None
    finally:
        if out.value:
            ctypes.WinDLL("oleaut32").SysFreeString(out)
        release(pointer)


def _row(separator):
    return f"Kristina: Mislim da nisi. 13:27.{separator}Quoted message: Jesam li ti pri\u010dao?"


@pytest.fixture
def frame(wx_app):
    from tests.conftest import hidden_frame
    window = hidden_frame()
    yield window
    window.Destroy()


def _controls(frame):
    import wx
    from ui.accessible import CompatListBoxMessagesCtrl
    box = CompatListBoxMessagesCtrl(frame)
    classic = wx.ListCtrl(frame, style=wx.LC_REPORT | wx.LC_SINGLE_SEL)
    classic.InsertColumn(0, "Messages", width=360)
    return {"listbox": box, "classic": classic}


def _fill(control, kind, texts):  # noqa: ARG001
    for index, text in enumerate(texts):
        control.InsertItem(index, text)         # the call the messages list code makes


def _stored(control, kind, index):
    return control.GetItemText(index) if kind == "classic" else control.GetString(index)


def _count(control, kind):
    return control.GetItemCount() if kind == "classic" else control.GetCount()


@pytest.mark.parametrize("name", SEPARATORS)
@pytest.mark.parametrize("kind", ["listbox", "classic"])
def test_a_separator_keeps_one_message_one_item_and_reaches_the_accessible_name(frame, kind, name):
    control = _controls(frame)[kind]
    texts = ["Before", _row(SEPARATORS[name]), "After"]
    _fill(control, kind, texts)
    assert _count(control, kind) == 3                       # one message, one item
    assert [_stored(control, kind, i) for i in range(3)] == texts
    control.SetSize((420, 220))
    names = [_msaa_name(control.GetHandle(), child) for child in (1, 2, 3)]
    assert names[1] == texts[1], (kind, name, names[1])
    assert names[0] == "Before" and names[2] == "After"
