"""Bridge WinZapp's screen-reader metadata to Orca (ATK).

On wxGTK wx.Accessible cannot be constructed (NotImplementedError), and WinZapp
builds its accessible classes while creating the main window, so without this
module the app never starts. GTK also does not tie a static text to the field
after it, as Windows screen readers do.

This module, after macos/winzapp_mac/accessibility_mac.py:
  * replaces wx.Accessible with an instantiable base class;
  * makes SetAccessible() remember the object and push its GetName /
    GetDescription / GetKeyboardShortcut into the widget's AtkObject;
  * labels a still-unlabelled control from the wx.StaticText before it;
  * refreshes those on focus, so names that depend on state are current.

wx.ListCtrl is made readable by listctrl_linux.py.
"""

import ctypes
import logging

import wx

_accessibles = {}  # id(window) -> accessible, dropped when the window is destroyed
_atk_functions = None
_scrolled_child = None


class LinuxAccessible:
    """Instantiable stand-in for wx.Accessible (MSAA-shaped API)."""

    def __init__(self, win=None):
        self._win = win

    def GetWindow(self):
        return self._win

    def SetWindow(self, win):
        self._win = win

    def GetName(self, childId):
        return (wx.ACC_NOT_IMPLEMENTED, "")

    def GetDescription(self, childId):
        return (wx.ACC_NOT_IMPLEMENTED, "")

    def GetHelpText(self, childId):
        return (wx.ACC_NOT_IMPLEMENTED, "")

    def GetKeyboardShortcut(self, childId):
        return (wx.ACC_NOT_IMPLEMENTED, "")

    def GetValue(self, childId):
        return (wx.ACC_NOT_IMPLEMENTED, "")

    def GetRole(self, childId):
        return (wx.ACC_NOT_IMPLEMENTED, 0)

    def GetState(self, childId):
        return (wx.ACC_NOT_IMPLEMENTED, 0)

    @staticmethod
    def NotifyEvent(*args, **kwargs):
        pass


def _load_atk():
    """(widget -> AtkObject, set_name, set_description) from the system GTK 3."""
    global _atk_functions
    if _atk_functions is None:
        gtk = ctypes.CDLL("libgtk-3.so.0")
        atk = ctypes.CDLL("libatk-1.0.so.0")
        get = gtk.gtk_widget_get_accessible
        get.argtypes, get.restype = [ctypes.c_void_p], ctypes.c_void_p
        setters = []
        for fn in (atk.atk_object_set_name, atk.atk_object_set_description):
            fn.argtypes, fn.restype = [ctypes.c_void_p, ctypes.c_char_p], None
            setters.append(fn)
        _atk_functions = (get, *setters)
    return _atk_functions


def _inner_widget(handle):
    """The child of a GtkScrolledWindow, else None. wx's handle for a list box
    or a multi-line field is the scroller, while focus is on the widget inside."""
    global _scrolled_child
    if _scrolled_child is None:
        gtk = ctypes.CDLL("libgtk-3.so.0")
        gobject = ctypes.CDLL("libgobject-2.0.so.0")
        scrolled_type = gtk.gtk_scrolled_window_get_type
        scrolled_type.argtypes, scrolled_type.restype = [], ctypes.c_size_t
        is_a = gobject.g_type_check_instance_is_a
        is_a.argtypes, is_a.restype = [ctypes.c_void_p, ctypes.c_size_t], ctypes.c_int
        get_child = gtk.gtk_bin_get_child
        get_child.argtypes, get_child.restype = [ctypes.c_void_p], ctypes.c_void_p
        _scrolled_child = lambda widget: (
            get_child(widget) if is_a(widget, scrolled_type()) else None)
    return _scrolled_child(handle)


def gtk_widget(win):
    """The GtkWidget* behind *win*, or 0. GetHandle() is not it: on wxGTK
    wxPython answers that with the X11 window id (0 until realized), and GTK
    crashes when handed one as a pointer."""
    widget = win.GetGtkWidget()
    return int(widget) if widget else 0


def set_atk_text(handle, name, description):
    """Give the GtkWidget at *handle* an accessible name and description."""
    if not handle:
        return
    get, set_name, set_description = _load_atk()
    for widget in (handle, _inner_widget(handle)):
        obj = get(widget) if widget else None
        if not obj:
            continue
        if name:
            set_name(obj, name.encode("utf-8"))
        if description:
            set_description(obj, description.encode("utf-8"))


def result_text(result):
    if isinstance(result, tuple) and len(result) == 2 and result[0] == wx.ACC_OK:
        return str(result[1] or "")
    return ""


def accessible_texts(accessible):
    """(name, description) an accessible offers for its own control; the
    shortcut is read as part of the description."""
    name = result_text(accessible.GetName(0))
    description = result_text(accessible.GetDescription(0))
    shortcut = result_text(accessible.GetKeyboardShortcut(0))
    return name, f"{description} {shortcut}".strip()


def clean_label(text):
    return text.replace("&&", "\0").replace("&", "").replace("\0", "&").strip().rstrip(":").strip()


def _static_label_for(win):
    """The wx.StaticText directly before *win* among its siblings."""
    needs_label = (wx.TextCtrl, wx.ListBox, wx.Choice, wx.ComboBox, wx.Slider,
                   wx.SpinCtrl, wx.SpinCtrlDouble, wx.Gauge, wx.TreeCtrl)
    parent = win.GetParent() if isinstance(win, needs_label) else None
    if parent is None:
        return ""
    previous = None
    for sibling in parent.GetChildren():
        if sibling is win:
            break
        if isinstance(sibling, wx.StaticText):
            previous = sibling
        elif sibling.AcceptsFocus() or isinstance(sibling, needs_label):
            previous = None
    return clean_label(previous.GetLabel()) if previous is not None else ""


def _apply(win):
    try:
        accessible = _accessibles.get(id(win))
        name, description = accessible_texts(accessible) if accessible is not None else ("", "")
        name = name or _static_label_for(win)
        if name or description:
            set_atk_text(gtk_widget(win), name, description)
    except Exception:
        logging.debug("[linux-a11y] could not label a control", exc_info=True)


def _label_tree(top):
    try:
        stack = [top]
        while stack:
            win = stack.pop()
            _apply(win)
            stack.extend(win.GetChildren())
    except Exception:
        logging.debug("[linux-a11y] label pass failed", exc_info=True)


def _set_accessible(self, accessible):
    if accessible is None:
        _accessibles.pop(id(self), None)
        return
    accessible.SetWindow(self)
    _accessibles[id(self)] = accessible
    _apply(self)


def _get_accessible(self):
    return _accessibles.get(id(self))


def filter_event(event):
    """App-wide filter; always lets the event through."""
    kind = event.GetEventType()
    if kind == wx.wxEVT_SET_FOCUS:
        win = event.GetEventObject()
        if isinstance(win, wx.Window):
            _apply(win)
    elif kind == wx.wxEVT_DESTROY:
        _accessibles.pop(id(event.GetEventObject()), None)
    elif kind == wx.wxEVT_SHOW and getattr(event, "IsShown", lambda: False)():
        win = event.GetEventObject()
        if isinstance(win, wx.TopLevelWindow):
            wx.CallAfter(_label_tree, win)
    return -1


def _install_filter():
    def FilterEvent(self, event):
        try:
            return filter_event(event)
        except Exception:
            return -1

    wx.App.FilterEvent = FilterEvent
    original = getattr(wx.App, "OnPreInit", None)

    def OnPreInit(self):
        if original:
            original(self)
        self.SetCallFilterEvent(True)

    wx.App.OnPreInit = OnPreInit


def install():
    wx.Accessible = LinuxAccessible
    wx.Window.SetAccessible = _set_accessible
    wx.Window.GetAccessible = _get_accessible
    _install_filter()
