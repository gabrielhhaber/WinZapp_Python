"""Settings options that do not apply are hidden, not dimmed, on the Mac.

On Windows, Tab skips a disabled control, so an option that does not apply
(the typing sound's repeat interval while the typing notification is "Screen
reader only", for example) is simply not there for a keyboard user. VoiceOver
visits dimmed controls, so on the Mac they were in the way, read without a
label as "3" or a bare percentage. Here a control disabled on a Settings page
or in one of its sub-page windows is hidden, together with the label written
before it, and shown again when it is enabled.

Only what this module hid is ever shown again: a control the code itself
hid stays hidden. The dialog's own OK / Cancel / Apply buttons are not on a
page and keep their dimming.
"""

import wx

_HIDDEN = "_wz_hidden_while_disabled"

_orig_enable = wx.Window.Enable
_orig_disable = wx.Window.Disable
_pending_layout = set()


def _settings_container(win):
    """The Settings page (or sub-page window) *win* sits on, or None."""
    from ui.dialogs.settings_pages import ScrollingPage, SubPageDialog
    parent = win.GetParent()
    while parent is not None:
        if isinstance(parent, (ScrollingPage, SubPageDialog)):
            return parent
        if parent.IsTopLevel():
            return None
        parent = parent.GetParent()
    return None


def _label_of(win):
    from .accessibility_mac import _static_label_widget
    return _static_label_widget(win)


def _relayout(container):
    key = id(container)
    if key in _pending_layout:
        return
    _pending_layout.add(key)

    def run():
        _pending_layout.discard(key)
        try:
            container.Layout()
            if hasattr(container, "FitInside"):
                container.FitInside()
        except RuntimeError:  # destroyed meanwhile
            pass
    wx.CallAfter(run)


def _set_hidden(win, hidden):
    """Hide *win* (when shown), or show it again (when this module hid it)."""
    if hidden:
        if win.IsShown():
            win.Hide()
            setattr(win, _HIDDEN, True)
            return True
    elif getattr(win, _HIDDEN, False):
        setattr(win, _HIDDEN, False)
        win.Show()
        return True
    return False


def follow_enabled(win, enabled):
    """Hide or show *win* and its label to match *enabled*, if it is on a
    Settings page; True when anything changed."""
    if win.IsTopLevel():
        return False
    container = _settings_container(win)
    if container is None:
        return False
    changed = _set_hidden(win, not enabled)
    label = _label_of(win)
    if label is not None and (not enabled or getattr(label, _HIDDEN, False)):
        changed = _set_hidden(label, not enabled) or changed
    if changed:
        _relayout(container)
    return changed


def _enable(self, enable=True):
    result = _orig_enable(self, enable)
    try:
        follow_enabled(self, bool(enable))
    except Exception:
        pass
    return result


def _disable(self):
    result = _orig_disable(self)
    try:
        follow_enabled(self, False)
    except Exception:
        pass
    return result


def install():
    wx.Window.Enable = _enable
    wx.Window.Disable = _disable
