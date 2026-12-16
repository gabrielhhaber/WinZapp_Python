"""The file, audio and menu actions of a starred row (ui/dialogs/
starred_row_actions.py), on stubs: no wx window, no list control. The panel
stub records which of the message list's handlers were called."""

from contextlib import contextmanager
from types import SimpleNamespace

import pytest
import wx

import ui.dialogs.starred_row_actions as rows
from core.starred_list import StarredEntry
from ui.dialogs.starred_row_actions import StarredRowActions

JID = "5511999990000@s.whatsapp.net"
OTHER = "5511888880000@s.whatsapp.net"


def message(kind, mid="M1", starred=True):
    return {"key": {"id": mid, "remoteJid": JID}, "messageType": kind, "starred": starred,
            "message": {kind: {}}}


def entry(kind="audioMessage", mid="M1", jid=JID):
    return StarredEntry(jid, message(kind, mid), "row")


class Panel:
    """What the actions call on ConversationsPanel."""

    def __init__(self, open_jid=JID, records=()):
        self.conversation = {"remoteJid": open_jid,
                             "messages": {"messages": {"records": list(records)}}} if open_jid else None
        self.calls = []
        self.selected_messages = {"outside", "M1"}
        self.main_window = SimpleNamespace()        # no settings: Enter never transcribes

    def _record(name):
        def method(self, *args, **kwargs):
            self.calls.append((name, args, kwargs))
        return method

    _toggle_audio_message_playback = _record("toggle_audio")
    open_media_viewer_for_message = _record("viewer")
    open_media_message = _record("open")
    activate_message = _record("activate")
    save_media_message = _record("save")
    show_message_in_folder = _record("folder")
    _on_menu_copy_message = _record("copy_text")
    _on_menu_copy_file = _record("copy_file")
    _resident_message_index = _record("resident")
    _refresh_message_rows_by_ids = _record("refresh")
    run_message_command = _record("command")
    forward_message_menu_event = _record("menu_event")

    def names(self):
        return [c[0] for c in self.calls]


class Harness:
    def __init__(self, panel=None, selected=None, forms=None):
        self.panel = panel if panel is not None else Panel()
        self.selected = selected
        self.unstarred, self.dropped, self.left, self.spoken = [], [], [], []
        mw = SimpleNamespace(
            conversations_panel=self.panel,
            _jid_address_forms=lambda jid: forms or (jid,),
            i18n=SimpleNamespace(t=lambda key: key),
            output=lambda text, interrupt=False: self.spoken.append(text),
        )
        self.owner = SimpleNamespace()
        self.actions = StarredRowActions(
            mw, self.owner, SimpleNamespace(),
            selected=lambda: self.selected,
            unstar=lambda: self.unstarred.append(1),
            drop=self.dropped.append,
            leave=lambda e, then: self.left.append((e, then)))


def key_event(code, ctrl=False, shift=False, alt=False):
    return SimpleNamespace(
        GetKeyCode=lambda: code, ControlDown=lambda: ctrl, ShiftDown=lambda: shift,
        AltDown=lambda: alt, MetaDown=lambda: False,
        HasAnyModifiers=lambda: ctrl or shift or alt)


@pytest.fixture(autouse=True)
def plain_selection(monkeypatch):
    """selection_within needs only a holder with selected_messages."""
    seen = []

    @contextmanager
    def within(holder, ids):
        seen.append(list(ids))
        outside = set(holder.selected_messages) - set(ids)
        yield outside
    monkeypatch.setattr(rows, "selection_within", within)
    return seen


class TestActivate:
    @pytest.mark.parametrize("kind,call", [
        ("audioMessage", "toggle_audio"), ("imageMessage", "viewer"), ("videoMessage", "viewer"),
        ("documentMessage", "open"), ("conversation", "activate")])
    def test_ctrl_enter_calls_the_list_handler_for_the_kind(self, kind, call):
        h = Harness(selected=entry(kind))
        h.actions.activate()
        assert h.panel.names() == [call]

    def test_a_row_of_another_chat_plays_too(self):
        h = Harness(Panel(open_jid=OTHER), selected=entry("audioMessage"))
        h.actions.activate()
        assert h.panel.names() == ["toggle_audio"]

    def test_nothing_selected_does_nothing(self):
        h = Harness(selected=None)
        h.actions.activate()
        assert h.panel.calls == []

    def test_a_failing_handler_is_logged_not_raised(self, caplog):
        h = Harness(selected=entry("audioMessage"))

        def boom(self, msg):
            raise RuntimeError("player")
        h.panel._toggle_audio_message_playback = lambda msg: boom(h.panel, msg)
        h.actions.activate()                # must not raise inside the modal loop
        assert "row action failed" in caplog.text


class TestFiles:
    def test_save_is_parented_to_the_window(self):
        """A Save dialog owned by the main window (disabled behind this modal
        window) hands the activation back to a disabled window."""
        h = Harness(selected=entry("documentMessage"))
        h.actions.save()
        name, args, kwargs = h.panel.calls[0]
        assert name == "save" and kwargs == {"parent": h.owner}

    def test_a_text_message_has_nothing_to_save_or_open(self):
        h = Harness(selected=entry("conversation"))
        h.actions.save()
        h.actions.open_file()
        assert h.panel.calls == []
        assert h.spoken == ["save_as_nothing_to_save"]      # the key is not silent

    def test_open_hands_the_message_over(self):
        h = Harness(selected=entry("imageMessage"))
        h.actions.open_file()
        assert h.panel.names() == ["open"] and h.panel.calls[0][1] == (h.selected.message,)

    def test_copy_text_or_file_like_ctrl_c_in_the_list(self):
        text = Harness(selected=entry("conversation"))
        text.actions.copy()
        assert text.panel.names() == ["copy_text"]
        file = Harness(selected=entry("documentMessage"))
        file.actions.copy()
        assert file.panel.names() == ["copy_file"]

    def test_show_in_folder_only_for_a_file(self):
        h = Harness(selected=entry("audioMessage"))
        h.actions.show_in_folder()
        assert h.panel.names() == ["folder"]
        text = Harness(selected=entry("conversation"))
        text.actions.show_in_folder()
        assert text.panel.calls == []


class TestChatOpen:
    def test_the_open_conversation(self):
        assert Harness(selected=entry()).actions.chat_open(entry())

    def test_another_address_of_the_same_chat(self):
        h = Harness(Panel(open_jid="123@lid"), forms=(JID, "123@lid"))
        assert h.actions.chat_open(entry())

    def test_another_conversation_or_none(self):
        assert not Harness(Panel(open_jid=OTHER)).actions.chat_open(entry())
        assert not Harness(Panel(open_jid=None)).actions.chat_open(entry())


class TestKeys:
    def test_ctrl_enter_plays(self):
        h = Harness(selected=entry("audioMessage"))
        assert h.actions.on_key(key_event(wx.WXK_RETURN, ctrl=True)) is True
        assert h.panel.names() == ["toggle_audio"]

    def test_plain_enter_is_not_taken(self):
        """Enter goes to the message in the conversation: the window's own."""
        h = Harness(selected=entry("audioMessage"))
        assert h.actions.on_key(key_event(wx.WXK_RETURN)) is False
        assert h.panel.calls == [] and h.left == []

    def test_delete_removes_the_star_even_without_a_panel(self):
        h = Harness(selected=entry())
        assert h.actions.on_key(key_event(wx.WXK_DELETE)) is True
        assert h.unstarred == [1]

    def test_ctrl_s_saves_and_ctrl_shift_s_too(self):
        for shift in (False, True):
            h = Harness(selected=entry("audioMessage"))
            assert h.actions.on_key(key_event(ord("S"), ctrl=True, shift=shift)) is True
            assert h.panel.names() == ["save"]

    def test_ctrl_c_copies(self):
        h = Harness(selected=entry("conversation"))
        assert h.actions.on_key(key_event(ord("C"), ctrl=True)) is True
        assert h.panel.names() == ["copy_text"]

    def test_the_star_key_removes_the_star(self):
        h = Harness(selected=entry())
        assert h.actions.on_key(key_event(ord("O"), ctrl=True, shift=True)) is True
        assert h.unstarred == [1]

    def test_reply_leaves_for_the_conversation(self):
        h = Harness(selected=entry("conversation"))
        assert h.actions.on_key(key_event(ord("R"), alt=True)) is True
        (left, then), = h.left
        assert left is h.selected
        then()
        assert h.panel.calls[-1] == ("command", (h.selected.message, "ID_ALT_R"), {})

    def test_forward_runs_in_place_in_the_open_chat(self):
        h = Harness(selected=entry("conversation"))
        assert h.actions.on_key(key_event(ord("E"), ctrl=True, shift=True)) is True
        assert h.left == []
        assert h.panel.names()[:2] == ["resident", "command"]
        assert h.panel.calls[1][1] == (h.selected.message, "ID_CTRL_SHIFT_E")

    def test_forward_leaves_when_the_chat_is_not_open(self):
        h = Harness(Panel(open_jid=OTHER), selected=entry("conversation"))
        assert h.actions.on_key(key_event(ord("E"), ctrl=True, shift=True)) is True
        assert len(h.left) == 1 and h.panel.calls == []

    def test_an_unrelated_key_passes(self):
        h = Harness(selected=entry())
        assert h.actions.on_key(key_event(ord("Q"))) is False

    def test_nothing_selected_takes_nothing(self):
        assert Harness(selected=None).actions.on_key(key_event(wx.WXK_DELETE)) is False


class TestInPlaceCommand:
    def test_the_window_acts_on_its_own_row_and_the_conversations_selection_returns(
            self, plain_selection):
        h = Harness(selected=entry("conversation"))
        h.actions.run_command(h.selected, "ID_CTRL_SHIFT_E")
        assert plain_selection == [["M1"]]
        # the conversation's own selection is redrawn after the action
        assert h.panel.calls[-1] == ("refresh", (["outside"],), {})

    def test_a_deleted_message_leaves_the_list(self):
        h = Harness(Panel(records=[]), selected=entry("conversation"))
        h.actions.run_command(h.selected, "ID_DELETE_MSG")
        assert h.dropped == [h.selected]

    def test_a_message_that_lost_its_star_leaves_the_list(self):
        h = Harness(Panel(records=[message("conversation", starred=False)]),
                    selected=entry("conversation"))
        h.actions.run_command(h.selected, "ID_CTRL_SHIFT_O")
        assert h.dropped == [h.selected]

    def test_a_message_that_could_not_be_loaded_is_not_dropped(self):
        h = Harness(Panel(records=[]), selected=entry("conversation"))
        h.panel._resident_message_index = lambda m: -1
        h.actions.run_command(h.selected, "ID_ALT_SHIFT_D")
        assert h.dropped == []

    def test_a_message_still_starred_stays(self):
        h = Harness(Panel(records=[message("conversation")]), selected=entry("conversation"))
        h.actions.run_command(h.selected, "ID_ALT_SHIFT_D")
        assert h.dropped == []

    def test_another_chat_goes_through_the_conversation(self):
        h = Harness(Panel(open_jid=OTHER), selected=entry("conversation"))
        h.actions.run_command(h.selected, "ID_DELETE_MSG")
        (_, then), = h.left
        assert h.panel.calls == []
        then()
        assert h.panel.calls == [("command", (h.selected.message, "ID_DELETE_MSG"), {})]


class _Menu:
    def __init__(self, ids):
        self.ids = ids

    def GetMenuItems(self):
        return [SimpleNamespace(GetId=lambda i=i: i, GetSubMenu=lambda: None) for i in self.ids]


class TestMenu:
    def event(self, ident, checked=0):
        return SimpleNamespace(GetId=lambda: ident, GetInt=lambda: checked)

    def prepared(self, h, ids, targets):
        h.actions._menu_entry = h.selected
        h.actions._item_ids = rows._item_ids(_Menu(ids))
        h.actions._ids = targets

    def test_an_item_of_the_open_conversations_menu_is_handed_to_the_panel(self):
        h = Harness(Panel(records=[message("conversation")]), selected=entry("conversation"))
        self.prepared(h, [10, 11], {})
        assert h.actions.on_menu(self.event(10, checked=1)) is True
        assert ("menu_event", (h.selected.message, 10, 1), {}) in h.panel.calls

    def test_go_to_the_message_leaves_without_a_command(self):
        h = Harness(selected=entry("conversation"))
        self.prepared(h, [10], {10: "go"})
        assert h.actions.on_menu(self.event(10)) is True
        assert h.left == [(h.selected, None)]

    def test_the_star_item_removes_the_star_here(self):
        h = Harness(selected=entry("conversation"))
        self.prepared(h, [10], {10: "unstar"})
        assert h.actions.on_menu(self.event(10)) is True
        assert h.unstarred == [1] and h.panel.calls == []

    def test_an_item_of_the_short_menu_runs_its_action_on_the_row(self):
        h = Harness(Panel(open_jid=OTHER), selected=entry("audioMessage"))
        h.actions.save = lambda e: h.dropped.append(("saved", e))
        self.prepared(h, [10], {10: h.actions.save})
        assert h.actions.on_menu(self.event(10)) is True
        assert h.dropped == [("saved", h.selected)]

    def test_an_id_that_was_not_in_the_menu_is_left_to_the_window(self):
        """The search field's own pop-up menu reaches the same handler."""
        h = Harness(selected=entry("conversation"))
        self.prepared(h, [10], {})
        assert h.actions.on_menu(self.event(999)) is False
        assert h.panel.calls == []

    def test_the_popup_state_is_cleared_after_the_menu(self):
        h = Harness(Panel(open_jid=OTHER), selected=entry("audioMessage"))
        h.actions._list = SimpleNamespace(PopupMenu=lambda menu: None)
        h.actions._short_menu = lambda e: SimpleNamespace(
            GetMenuItems=lambda: [], Destroy=lambda: None)
        h.actions.on_context_menu(None)
        assert h.actions.on_menu(self.event(10)) is False

    def test_no_menu_popped_up_takes_nothing(self):
        h = Harness(selected=entry("conversation"))
        assert h.actions.on_menu(self.event(10)) is False
