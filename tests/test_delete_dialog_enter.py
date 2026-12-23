"""Issue #1045: Enter deletes from the scope dialog's radio buttons, and a
delete that can only be "for me" needs no dialog when the confirmation is off."""

import json
from pathlib import Path

import pytest
import wx

from core.utils import DEFAULT_SETTINGS
from ui.conversation_panel.delete_dialog_keys import (
    bind_delete_dialog_keys, delete_needs_dialog, enter_confirms_delete, is_alt_d)

JID = "5511999999999@s.whatsapp.net"


@pytest.mark.parametrize("key", [wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER])
def test_enter_on_a_radio_button_or_box_deletes(key):
    assert enter_confirms_delete(key, focus_is_button=False) is True


@pytest.mark.parametrize("key", [wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER])
def test_enter_on_a_button_keeps_its_own_meaning(key):
    assert enter_confirms_delete(key, focus_is_button=True) is False


@pytest.mark.parametrize("key", [wx.WXK_TAB, wx.WXK_SPACE, wx.WXK_ESCAPE, ord("A")])
def test_other_keys_are_left_alone(key):
    assert enter_confirms_delete(key, focus_is_button=False) is False


@pytest.mark.parametrize("can_choose,confirm,shown", [
    (True, True, True),
    (True, False, True),    # a real choice is never skipped
    (False, True, True),
    (False, False, False),  # only "for me", no confirmation: delete at once
])
def test_the_dialog_is_skipped_only_with_no_choice_and_no_confirmation(can_choose, confirm, shown):
    assert delete_needs_dialog(can_choose, confirm) is shown


def _image():
    return {"key": {"id": "m", "fromMe": True, "remoteJid": JID}, "messageType": "imageMessage"}


@pytest.mark.parametrize("keep_media", [True, False])
def test_a_local_delete_needs_no_dialog_when_confirmation_is_off(keep_media, monkeypatch):
    """The media choice follows the Settings default, not a dialog."""
    from tests.delete_flow_stub import FlowPanel, run_delete
    panel = FlowPanel(JID, messages=[_image()], self_chat=True,
                      ui={"confirm_delete_message": False, "delete_media_from_phone": keep_media})
    _, shown = run_delete(panel, monkeypatch, lambda: panel._on_menu_delete_message(0))
    assert shown == []
    assert panel.main_window.local[0][2] is keep_media


def test_the_setting_is_shipped_on():
    assert DEFAULT_SETTINGS["user_interface"]["confirm_delete_message"] is True
    shipped = json.loads((Path(__file__).resolve().parents[1] / "client" / "data"
                          / "settings_default.json").read_text(encoding="utf-8"))
    assert shipped["user_interface"]["confirm_delete_message"] is True


class _Event:
    def __init__(self, key, alt=False, ctrl=False, shift=False, repeat=False):
        self.key, self.alt, self.ctrl, self.shift, self.repeat = key, alt, ctrl, shift, repeat
        self.skipped = False

    GetKeyCode = lambda self: self.key
    AltDown = lambda self: self.alt
    ControlDown = lambda self: self.ctrl
    ShiftDown = lambda self: self.shift
    IsAutoRepeat = lambda self: self.repeat

    def Skip(self):
        self.skipped = True


class _Dialog:
    def __init__(self, focus=None):
        self.ended, self.hook, self.focus = [], None, focus
        self.menu, self.table = None, None

    def Bind(self, kind, handler, id=None):
        if kind == wx.EVT_MENU:
            self.menu = handler
        else:
            self.hook = handler

    def SetAcceleratorTable(self, table):
        self.table = table

    def FindFocus(self):
        return self.focus

    def EndModal(self, code):
        self.ended.append(code)


@pytest.mark.parametrize("key", [ord("D"), ord("d")])
def test_alt_d_is_the_delete_button_in_every_language(key):
    assert is_alt_d(key, alt=True, ctrl=False, shift=False)


@pytest.mark.parametrize("args", [
    dict(key_code=ord("D"), alt=False, ctrl=False, shift=False),
    dict(key_code=ord("D"), alt=True, ctrl=True, shift=False),
    dict(key_code=ord("D"), alt=True, ctrl=False, shift=True),
    dict(key_code=ord("D"), alt=True, ctrl=False, shift=False, auto_repeat=True),
    dict(key_code=ord("A"), alt=True, ctrl=False, shift=False),
])
def test_other_chords_and_a_held_key_are_not_alt_d(args):
    assert not is_alt_d(**args)


@pytest.mark.parametrize("enter_confirms", [True, False])
def test_alt_d_deletes_in_the_dialog_with_and_without_radio_buttons(enter_confirms):
    dlg = _Dialog()
    bind_delete_dialog_keys(dlg, enter_confirms)
    dlg.hook(_Event(ord("D"), alt=True))
    assert dlg.ended == [wx.ID_OK]


def test_one_press_is_one_operation_even_when_repeated_or_doubled():
    dlg = _Dialog()
    bind_delete_dialog_keys(dlg, True)
    for _ in range(5):
        dlg.hook(_Event(ord("D"), alt=True))
    dlg.hook(_Event(wx.WXK_RETURN))
    assert dlg.ended == [wx.ID_OK]


def test_a_held_alt_d_does_nothing_and_does_not_leak_to_other_controls():
    dlg = _Dialog()
    bind_delete_dialog_keys(dlg, True)
    event = _Event(ord("D"), alt=True, repeat=True)
    dlg.hook(event)
    assert dlg.ended == [] and not event.skipped


def test_enter_deletes_only_where_the_dialog_says_so():
    radios, plain = _Dialog(), _Dialog()
    bind_delete_dialog_keys(radios, True)
    bind_delete_dialog_keys(plain, False)
    radios.hook(_Event(wx.WXK_RETURN))
    plain.hook(_Event(wx.WXK_RETURN))
    assert radios.ended == [wx.ID_OK] and plain.ended == []


def test_the_accelerator_table_route_ends_the_dialog_once_alongside_the_key_hook(wx_app=None):
    dlg = _Dialog()
    bind_delete_dialog_keys(dlg, True)
    assert dlg.table is not None and dlg.menu is not None
    dlg.menu(None)                                  # the accelerator fires
    dlg.hook(_Event(ord("D"), alt=True))            # and the hook sees the same key
    dlg.menu(None)
    assert dlg.ended == [wx.ID_OK]
