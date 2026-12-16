"""The composer's \"you cannot send here\" notice: text a screen reader reaches.

When a group refuses the user's messages (they left it, or only admins may
send) the message field is hidden and its label becomes the reason. Static
text is not keyboard-focusable on its own, so a screen-reader user tabbing
through the conversation would never reach it. This is the label with focus
switched on for as long as it carries a notice: Tab and the "focus the field"
shortcut land on it and it is read as text, never as an edit field, and it
has no mouse handler, so clicking it does nothing.

Off (the normal state) it is a plain label: not focusable, and its
accessible object answers ``ACC_NOT_IMPLEMENTED`` so wx supplies the standard
one. Modelled on ``transfer_gauge._FocusedTransferGauge``.
"""

import re

import wx


class _SendNoticeAccessible(wx.Accessible):
    def __init__(self, notice):
        super().__init__(notice)
        self._notice = notice

    def _on(self, child_id) -> bool:
        return child_id == 0 and self._notice.notice_active

    def GetRole(self, childId):
        if not self._on(childId):
            return (wx.ACC_NOT_IMPLEMENTED, 0)
        return (wx.ACC_OK, wx.ROLE_SYSTEM_STATICTEXT)

    def GetName(self, childId):
        if not self._on(childId):
            return (wx.ACC_NOT_IMPLEMENTED, "")
        return (wx.ACC_OK, re.sub(r"&(?=.)", "", self._notice.GetLabel()))

    def GetState(self, childId):
        if not self._on(childId):
            return (wx.ACC_NOT_IMPLEMENTED, 0)
        state = wx.ACC_STATE_SYSTEM_FOCUSABLE | wx.ACC_STATE_SYSTEM_READONLY
        if self._notice.HasFocus():
            state |= wx.ACC_STATE_SYSTEM_FOCUSED
        return (wx.ACC_OK, state)


class SendNotice(wx.StaticText):
    """A label that can take keyboard focus while ``notice_active`` is True."""

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.notice_active = False
        # Installed once and reused: SetAccessible() hands ownership to C++.
        self.SetAccessible(_SendNoticeAccessible(self))

    def set_notice_active(self, active: bool) -> None:
        self.notice_active = bool(active)

    def AcceptsFocus(self):
        return self.notice_active

    def AcceptsFocusFromKeyboard(self):
        return self.notice_active
