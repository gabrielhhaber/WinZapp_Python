"""The one delete dialog, built for real (CI only: it creates a top-level dialog).

What a screen-reader user depends on: the question is the first thing read,
the controls are in Tab order, "for me" is what the radio group starts on,
Escape cancels, and Delete has its Alt letter.
"""

import pytest
import wx

from core.message_delete_policy import DeleteContext, plan_delete
from tests.conftest import hidden_frame
from ui.conversation_panel.delete_dialog import build_delete_dialog

pytestmark = pytest.mark.wxgui

NOW = 1_800_000_000


class _I18n:
    LABELS = {"delete_msg_confirm_yes": "&Delete", "cancel": "&Cancel",
              "delete_for_me": "Delete for me", "delete_for_everyone": "Delete for everyone",
              "delete_media_from_phone": "Also delete the &media from your phone"}

    def t(self, key):
        return self.LABELS.get(key, key + " {count}")


def _msg(**extra):
    return {"key": {"id": "m", "fromMe": True}, "messageType": "conversation",
            "messageTimestamp": NOW - 5, **extra}


def _build(msgs, *, self_chat=False):
    frame = hidden_frame()
    plan = plan_delete(msgs, DeleteContext(self_chat, False, False))
    return frame, build_delete_dialog(frame, _I18n(), plan, msgs, True)


def _children(parts):
    return [c for c in parts.dialog.GetChildren()[0].GetChildren()]


def test_a_choice_has_the_question_two_radios_and_two_buttons_in_order(wx_app):
    frame, parts = _build([_msg()])
    try:
        kinds = [type(c) for c in _children(parts)]
        assert kinds == [wx.StaticText, wx.RadioButton, wx.RadioButton, wx.Button, wx.Button]
        assert parts.scope_me.GetValue() and not parts.scope_everyone.GetValue()
        assert parts.ok_button.GetLabel() == "&Delete"
        assert parts.dialog.GetEscapeId() == wx.ID_CANCEL
    finally:
        parts.dialog.Destroy()
        frame.Destroy()


def test_the_chat_with_myself_has_no_radio_group_at_all(wx_app):
    frame, parts = _build([_msg()], self_chat=True)
    try:
        assert parts.scope_me is None and parts.scope_everyone is None
        assert not any(isinstance(c, wx.RadioButton) for c in _children(parts))
        assert parts.dialog.GetDefaultItem().GetId() == wx.ID_CANCEL
    finally:
        parts.dialog.Destroy()
        frame.Destroy()


def test_the_media_box_sits_between_the_scope_and_the_buttons(wx_app):
    frame, parts = _build([_msg(messageType="imageMessage")])
    try:
        kinds = [type(c) for c in _children(parts)]
        assert kinds.index(wx.CheckBox) > kinds.index(wx.RadioButton)
        assert kinds.index(wx.CheckBox) < kinds.index(wx.Button)
        assert parts.media_box.GetValue() is True
    finally:
        parts.dialog.Destroy()
        frame.Destroy()


def _handles():
    """(GDI, USER) objects of this process on Windows, else None."""
    import ctypes
    import sys
    if sys.platform != "win32":
        return None
    process = ctypes.windll.kernel32.GetCurrentProcess()
    return (ctypes.windll.user32.GetGuiResources(process, 0),
            ctypes.windll.user32.GetGuiResources(process, 1))


def test_a_hundred_dialogs_built_and_destroyed_leave_no_handles_or_windows(wx_app):
    import gc
    import threading
    frame = hidden_frame()
    msgs = [_msg(messageType="imageMessage")]
    try:
        for _ in range(10):                      # warm up
            _destroy(build_delete_dialog(frame, _I18n(), _plan(msgs), msgs, True))
        gc.collect()
        before, threads = _handles(), threading.active_count()
        children = len(frame.GetChildren())
        for i in range(100):
            plan = _plan(msgs if i % 2 else [_msg()], self_chat=i % 3 == 0)
            _destroy(build_delete_dialog(frame, _I18n(), plan, msgs, True))
        gc.collect()
        assert len(frame.GetChildren()) == children
        assert threading.active_count() == threads
        after = _handles()
        if before is not None:
            assert after[0] - before[0] <= 5 and after[1] - before[1] <= 5, (before, after)
    finally:
        frame.Destroy()


def _plan(msgs, self_chat=False):
    return plan_delete(msgs, DeleteContext(self_chat, False, False))


def _destroy(parts):
    """A dialog is freed on the next idle cycle, which wx.Yield() runs."""
    parts.dialog.Destroy()
    wx.Yield()


@pytest.mark.parametrize("self_chat", [False, True])
def test_alt_d_is_wired_in_the_dialog_with_and_without_radio_buttons(wx_app, self_chat):
    frame, parts = _build([_msg()], self_chat=self_chat)
    try:
        assert parts.dialog.GetAcceleratorTable().IsOk()
        assert parts.dialog._alt_d_command.GetId() != wx.ID_ANY
        # the command ends the dialog with OK, once
        ended = []
        parts.dialog.EndModal = lambda code: ended.append(code)
        event = wx.CommandEvent(wx.EVT_MENU.typeId, parts.dialog._alt_d_command.GetId())
        parts.dialog.ProcessEvent(event)
        parts.dialog.ProcessEvent(event)
        assert ended == [wx.ID_OK]
    finally:
        parts.dialog.Destroy()
        frame.Destroy()
