"""Settings options that do not apply are hidden, not dimmed, on the Mac.

On Windows, Tab skips a disabled control, so an option that does not apply
(the typing sound's repeat interval while the typing notification is "Screen
reader only", for example) is simply not there for a keyboard user. VoiceOver
visits dimmed controls, so on the Mac they were in the way, read without a
label as "3" or a bare percentage. Here a control disabled on a Settings page
or in one of its sub-page windows is hidden, together with the label written
before it, and shown again when it is enabled.

Only what this module hid is ever shown again: a control the code itself
shows or hides is the code's again (its Show/Hide clears the mark). A
control that has the keyboard focus when it is disabled (a button that
disables itself while it works) stays where it is, dimmed, and is hidden
only once the focus has left it. The dialog's own OK / Cancel / Apply
buttons are not on a page and keep their dimming.
"""

import wx

_HIDDEN = "_wz_hidden_while_disabled"

_WAITING = "_wz_hide_when_focus_leaves"

_orig_enable = wx.Window.Enable
_orig_disable = wx.Window.Disable
_orig_show = wx.Window.Show
_orig_hide = wx.Window.Hide
_pending_layout = set()
_containers = None   # (ScrollingPage, SubPageDialog), imported once


def _container_classes():
    global _containers
    if _containers is None:
        from ui.dialogs.settings_pages import ScrollingPage, SubPageDialog
        _containers = (ScrollingPage, SubPageDialog)
    return _containers


def _settings_container(win):
    """The Settings page (or sub-page window) *win* sits on, or None."""
    classes = _container_classes()
    parent = win.GetParent()
    while parent is not None:
        if isinstance(parent, classes):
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
            _orig_hide(win)
            setattr(win, _HIDDEN, True)
            return True
    elif getattr(win, _HIDDEN, False):
        setattr(win, _HIDDEN, False)
        if not win.IsShown():
            _orig_show(win, True)
            return True
    return False


def _holds_focus(win):
    focus = wx.Window.FindFocus()
    while focus is not None:
        if focus is win:
            return True
        if focus.IsTopLevel():
            return False
        focus = focus.GetParent()
    return False


def _hide_when_focus_leaves(win):
    """Hide *win* once the focus has left it, if it is still disabled."""
    if getattr(win, _WAITING, False):
        return
    setattr(win, _WAITING, True)

    def on_kill_focus(evt):
        evt.Skip()
        win.Unbind(wx.EVT_KILL_FOCUS, handler=on_kill_focus)
        setattr(win, _WAITING, False)
        # After the focus has landed elsewhere, never while it moves.
        wx.CallAfter(lambda: bool(win) and not win.IsEnabled()
                     and follow_enabled(win, False))
    win.Bind(wx.EVT_KILL_FOCUS, on_kill_focus)


def follow_enabled(win, enabled):
    """Hide or show *win* and its label to match *enabled*, if it is on a
    Settings page; True when anything changed."""
    if win.IsTopLevel():
        return False
    container = _settings_container(win)
    if container is None:
        return False
    if not enabled and win.IsShown() and _holds_focus(win):
        # Hiding the control the user is on would leave VoiceOver nowhere.
        _hide_when_focus_leaves(win)
        return False
    changed = _set_hidden(win, not enabled)
    label = _label_of(win)
    if label is not None and (not enabled or getattr(label, _HIDDEN, False)):
        changed = _set_hidden(label, not enabled) or changed
    if changed:
        _relayout(container)
    return changed


def _show(self, show=True):
    # The code shows or hides the control itself: it is the code's again.
    if getattr(self, _HIDDEN, False):
        setattr(self, _HIDDEN, False)
    return _orig_show(self, show)


def _hide(self):
    if getattr(self, _HIDDEN, False):
        setattr(self, _HIDDEN, False)
    return _orig_hide(self)


def _enable(self, enable=True):
    result = _orig_enable(self, enable)
    if self.IsTopLevel():
        return result
    try:
        follow_enabled(self, bool(enable))
    except Exception:
        pass
    return result


def _disable(self):
    result = _orig_disable(self)
    if self.IsTopLevel():
        return result
    try:
        follow_enabled(self, False)
    except Exception:
        pass
    return result


def install():
    wx.Window.Enable = _enable
    wx.Window.Disable = _disable
    wx.Window.Show = _show
    wx.Window.Hide = _hide
