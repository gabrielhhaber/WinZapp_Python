"""Pinned messages include old history, never steal open focus, and reject stale reads.

All widgets and dialogs are plain recording stubs; no wx window is created.
"""

from pathlib import Path
import shutil
import subprocess
from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import wx

from main_window.message_pins import MessagePinsMixin
from ui.conversation_panel.pinned_messages import PinnedMessagesMixin
from ui.conversation_panel.history_loading import HistoryLoadingMixin
from ui.conversation_panel.message_list import MessageListMixin
from tests.test_forwarded_prefix_setting import _Stub as RenderStub

JID = "123@s.whatsapp.net"


def message(mid, pinned=True, timestamp=10):
    return {"key": {"id": mid, "remoteJid": JID}, "pinInChat": pinned,
            "messageTimestamp": timestamp, "messageType": "conversation",
            "message": {"conversation": f"Content {mid}"}}


class Button:
    """What the panel does to the pinned messages button, recorded."""

    def __init__(self):
        self.shown, self.focused, self.enabled = False, False, True
        self.label, self.labels, self.shows = "Pinned messages", [], []

    def IsShown(self):
        return self.shown

    def Show(self, flag=True):
        self.shows.append(bool(flag))
        self.shown = bool(flag)

    def HasFocus(self):
        return self.focused and self.shown

    def GetLabel(self):
        return self.label

    def SetLabel(self, label):
        self.label = label
        self.labels.append(label)

    def Enable(self, flag):
        self.enabled = bool(flag)


class Panel(PinnedMessagesMixin):
    _find_index_by_msg_id = MessageListMixin._find_index_by_msg_id
    _history_window_for_rebuild = HistoryLoadingMixin._history_window_for_rebuild
    _load_older_messages = HistoryLoadingMixin._load_older_messages
    _history_storage_jid = HistoryLoadingMixin._history_storage_jid

    def __init__(self, records=()):
        self.main_window = SimpleNamespace(
            i18n=SimpleNamespace(t=lambda key: {
                "pinned_messages_count": "Pinned messages ({count})",
                "pinned_messages_notice": "Pinned messages: {count}",
            }.get(key, key)),
            output=Mock(), get_pinned_messages=Mock(return_value=[]),
            _msg_bg_executor=SimpleNamespace(submit=lambda fn: self.work.append(fn)),
        )
        self.conversation = {"remoteJid": JID, "messages": {"messages": {"records": list(records)}}}
        self.conversation_panel = SimpleNamespace(Layout=Mock(), IsShown=lambda: self.visible)
        self._pinned_messages_btn = Button()
        self.focus_calls = []
        self._pinned_writes = set()
        self.work = []
        self.visible = True
        self._sorted_messages = list(records)
        self._all_sorted_messages = list(records)
        self._unread_sep_idx = -1
        self._expanded_oldest_msg_id = ""
        self._expanded_visible_count = 0
        self._focus_message_row = Mock()
        self._repaint_or_repopulate = Mock()
        self._begin_pinned_messages_visit()

    def _focus_composer(self):
        self.focus_calls.append("composer")
        self._pinned_messages_btn.focused = False

    def _is_separator(self, msg):
        return not (msg.get("key") or {}).get("id")

    def _render_message_line(self, msg, **_kw):
        return "Author: " + msg["message"]["conversation"]

    def _merge_history_into_records(self, messages):
        self.conversation["messages"]["messages"]["records"].extend(messages)

    def populate_messages(self, preserve_focus=False):
        self._apply_pinned_message_flags()
        rows = sorted(self.conversation["messages"]["messages"]["records"],
                      key=lambda m: m["messageTimestamp"])
        self._all_sorted_messages = rows
        offset, _ = self._history_window_for_rebuild(rows, 2)
        self._sorted_messages = rows[offset:]


@pytest.fixture(autouse=True)
def inline_callbacks(monkeypatch):
    monkeypatch.setattr(wx, "CallAfter", lambda fn, *args, **kwargs: fn(*args, **kwargs))


class TestPinnedOverview:
    def test_open_window_follows_unpin_and_delayed_rollback(self):
        pin = message("old")
        panel = Panel([pin])
        panel._pinned_messages = [pin]
        snapshots = []
        panel._pinned_window = (SimpleNamespace(pins_changed=lambda: snapshots.append(
            [m["key"]["id"] for m in panel._pinned_messages])), JID)
        pin["pinInChat"] = False
        panel._pinned_message_state_changed(pin, JID)
        pin["pinInChat"] = True  # the background write was refused
        panel._pinned_message_state_changed(pin, JID)
        assert snapshots == [[], ["old"]]

    @pytest.mark.parametrize("same_chat", [True, False])
    def test_authoritative_read_refreshes_only_its_own_open_window(self, same_chat):
        panel = Panel()
        dialog = SimpleNamespace(pins_changed=Mock())
        panel._pinned_window = (dialog, JID if same_chat else "other@g.us")
        panel.main_window.get_pinned_messages.return_value = [message("old")]
        panel._load_pinned_messages()
        panel.work.pop()()
        assert dialog.pins_changed.call_count == int(same_chat)

    def test_open_updates_count_and_announces_without_moving_focus(self):
        old = message("old", False)
        removed = message("removed")
        panel = Panel([old, removed])
        panel.main_window.settings = {"speech_content": {"announce_pinned_messages": True}}
        panel.main_window.get_pinned_messages.return_value = [message("old"), message("ancient")]
        panel._load_pinned_messages(announce=True)
        assert not panel.main_window.get_pinned_messages.called  # worker-only I/O
        panel.work.pop()()
        assert panel._pinned_messages_btn.label == "Pinned messages (2)"
        assert panel._pinned_messages_btn.shown
        panel.main_window.output.assert_called_once_with("Pinned messages: 2")
        assert old["pinInChat"] is True
        assert removed["pinInChat"] is False
        panel._focus_message_row.assert_not_called()

    def test_empty_chat_has_no_button_and_stays_silent_on_open(self):
        panel = Panel()
        panel.main_window.settings = {"speech_content": {"announce_pinned_messages": True}}
        panel._load_pinned_messages(announce=True)
        panel.work.pop()()
        assert not panel._pinned_messages_btn.shown
        assert panel._pinned_messages_btn.labels == []   # never named "(0)"
        panel.main_window.output.assert_not_called()

    def test_the_count_is_not_announced_when_the_setting_is_off(self):
        """The person's own choice (Settings > Accessibility > Spoken content)
        is kept: the button still carries the count, nothing is said."""
        panel = Panel()
        panel.main_window.settings = {"speech_content": {"announce_pinned_messages": False}}
        panel.main_window.get_pinned_messages.return_value = [message("old")]
        panel._load_pinned_messages(announce=True)
        panel.work.pop()()
        assert panel._pinned_messages_btn.label == "Pinned messages (1)"
        panel.main_window.output.assert_not_called()

    @pytest.mark.parametrize("settings", [None, {}, {"speech_content": {}}])
    def test_without_a_saved_choice_the_original_default_announces_once(self, settings):
        panel = Panel()
        if settings is not None:
            panel.main_window.settings = settings
        panel.main_window.get_pinned_messages.return_value = [message("old")]
        panel._load_pinned_messages(announce=True)
        panel.work.pop()()
        assert panel._pinned_messages_btn.label == "Pinned messages (1)"
        assert panel.main_window.output.call_count == 1

    def test_background_open_can_suppress_the_notice(self):
        panel = Panel()
        panel.main_window.get_pinned_messages.return_value = [message("old")]
        panel._load_pinned_messages()
        panel.work.pop()()
        panel.main_window.output.assert_not_called()

    @pytest.mark.parametrize("transition", ["switch", "revisit", "close", "shutdown", "newer_read"])
    def test_stale_reads_do_not_update_or_announce(self, transition):
        panel = Panel()
        panel.main_window.get_pinned_messages.return_value = [message("old")]
        panel._load_pinned_messages(announce=True, show=True)
        if transition == "switch":
            panel.conversation = {"remoteJid": "456@s.whatsapp.net"}
        elif transition == "revisit":
            panel._begin_pinned_messages_visit()
        elif transition == "close":
            panel.conversation = None
        elif transition == "shutdown":
            panel.main_window._shutting_down = True
        else:
            panel._pinned_request = None         # what a pin event does to the running read
        panel.work[0]()
        assert panel._pinned_messages == []
        panel.main_window.output.assert_not_called()

    def test_hidden_chat_neither_announces_nor_opens_a_picker(self):
        panel = Panel()
        panel.visible = False
        panel._show_pinned_messages_picker = Mock()
        panel.main_window.get_pinned_messages.return_value = [message("old")]
        panel._load_pinned_messages(announce=True, show=True)
        panel.work.pop()()
        panel.main_window.output.assert_not_called()
        panel._show_pinned_messages_picker.assert_not_called()

    def test_failure_keeps_previous_list_and_reports_only_explicit_requests(self):
        panel = Panel()
        panel._pinned_messages = [message("old")]
        panel.main_window.get_pinned_messages.side_effect = ValueError("bad response")
        panel._load_pinned_messages(announce=True)
        panel.work.pop()()
        panel.main_window.output.assert_not_called()
        panel._load_pinned_messages(show=True)
        panel.work.pop()()
        assert len(panel._pinned_messages) == 1
        panel.main_window.output.assert_called_once_with("pinned_messages_failed")

    def test_pending_writes_defer_reads_until_the_last_write_finishes(self):
        panel = Panel()
        panel._load_pinned_messages()
        old_worker = panel.work.pop()
        panel.main_window.get_pinned_messages.return_value = [message("stale")]
        first = panel._begin_pinned_message_write(JID)
        second = panel._begin_pinned_message_write(JID)
        old_worker()
        assert panel._pinned_messages == []
        panel._load_pinned_messages(announce=True)
        assert panel.work == []
        panel._finish_pinned_message_write(first)
        assert panel.work == []
        panel._finish_pinned_message_write(second)
        assert len(panel.work) == 1
        assert panel._pinned_messages_btn.enabled is True
        panel.main_window.settings = {"speech_content": {"announce_pinned_messages": True}}
        panel.work.pop()()
        panel.main_window.output.assert_called_once_with("Pinned messages: 1")

    def test_local_toggle_and_rollback_update_the_overview(self):
        panel = Panel()
        panel._pinned_snapshot_known = True
        msg = message("new")
        panel._pinned_message_state_changed(msg)
        assert panel._pinned_messages == [msg]
        msg["pinInChat"] = False
        panel._pinned_message_state_changed(msg)
        assert panel._pinned_messages == []

    def test_bulk_toggle_updates_the_button_once(self):
        panel = Panel()
        panel._update_pinned_messages_button = Mock()
        panel._pinned_messages_state_changed([message("a"), message("b")], JID)
        assert len(panel._pinned_messages) == 2
        panel._update_pinned_messages_button.assert_called_once()

    def test_rollback_in_another_chat_does_not_change_current_pins(self):
        panel = Panel()
        panel._pinned_messages = [message("current")]
        panel._pinned_message_state_changed(message("other"), "other@g.us")
        assert panel._pinned_messages[0]["key"]["id"] == "current"

    def test_refresh_reapplies_snapshot_to_replaced_record_and_materialized_row(self):
        panel = Panel([message("old", False)])
        panel._pinned_snapshot_known = True
        panel._pinned_messages = [message("old")]
        replacement = message("old", False)
        panel.conversation["messages"]["messages"]["records"] = [replacement]
        assert panel._apply_pinned_message_flags() == ["old"]
        assert replacement["pinInChat"] is True
        assert panel._sorted_messages[0]["pinInChat"] is True


class TestPinnedNavigation:
    def test_old_pin_is_revealed_outside_configured_page_without_losing_newer_rows(self):
        panel = Panel([message(str(i), False, i) for i in range(10, 14)])
        panel._pinned_messages = [message("ancient", timestamp=1)]
        panel._pinned_snapshot_known = True
        panel._jump_to_pinned_message(panel._pinned_messages[0])
        assert [m["key"]["id"] for m in panel._sorted_messages] == ["ancient", "10", "11", "12", "13"]
        panel._focus_message_row.assert_called_once_with(0)
        assert panel._pinned_jump_id == ""

    def test_jump_uses_current_message_identity_after_rows_move(self):
        panel = Panel([message("new"), message("old")])
        panel._jump_to_pinned_message(message("old"))
        panel._focus_message_row.assert_called_once_with(1)

    def test_loading_more_after_an_old_pin_does_not_skip_a_db_row_or_prepend_out_of_order(self):
        panel = Panel([message(str(i), False, i) for i in range(10, 14)])
        pin = message("ancient", timestamp=1)
        panel._pinned_messages = [pin]
        panel._pinned_snapshot_known = True
        panel._jump_to_pinned_message(pin)
        panel.main_window.settings = {"user_interface": {"messages_page_size": 2}}
        panel.main_window.db = SimpleNamespace(get_messages=Mock(return_value=[
            message("9", False, 9), message("8", False, 8)]))
        panel._is_displayable_message = lambda msg: True
        panel._remember_expanded_window = Mock()
        panel._load_older_messages()
        panel.main_window.db.get_messages.assert_called_once_with(JID, limit=2, offset=4)
        assert [m["key"]["id"] for m in panel._all_sorted_messages] == ["ancient", "8", "9", "10", "11", "12", "13"]
        assert panel._is_loading_more is False

    def test_reopening_the_same_chat_retains_detached_pin_pagination(self):
        panel = Panel()
        panel._pinned_extra_history_ids.add("ancient")
        panel._begin_pinned_messages_visit(reset_history=False)
        assert panel._pinned_extra_history_ids == {"ancient"}
        panel._begin_pinned_messages_visit()
        assert not panel._pinned_extra_history_ids

    @staticmethod
    def fake_dialog(monkeypatch, result, target=None, then=None):
        import ui.dialogs.pinned_messages_dialog as module
        made = []

        class Dialog:
            def __init__(self, panel, main_window):
                made.append(self)
                self.target, self.then = target, then
                self.Destroy = Mock()

            def ShowModal(self):
                return result

        monkeypatch.setattr(module, "PinnedMessagesDialog", Dialog)
        return made

    @pytest.mark.parametrize("result", [wx.ID_OK, wx.ID_CANCEL])
    def test_window_enter_jumps_and_escape_preserves_focus(self, monkeypatch, result):
        panel = Panel([message("old")])
        panel._pinned_messages = [message("old")]
        made = self.fake_dialog(monkeypatch, result, target=message("old"))
        panel._show_pinned_messages_picker()
        made[0].Destroy.assert_called_once()
        assert panel._focus_message_row.called == (result == wx.ID_OK)

    def test_an_action_of_the_conversation_runs_after_the_jump(self, monkeypatch):
        """Reply, edit...: the window closes on the message, the panel
        focuses it and only then runs the action there."""
        panel = Panel([message("old")])
        panel._pinned_messages = [message("old")]
        order = []
        panel._focus_message_row = lambda index: order.append(("focus", index))
        self.fake_dialog(monkeypatch, wx.ID_OK, target=message("old"),
                         then=lambda: order.append("reply"))
        panel._show_pinned_messages_picker()
        assert order == [("focus", 0), "reply"]

    def test_a_window_closed_after_the_visit_changed_does_nothing(self, monkeypatch):
        panel = Panel([message("old")])
        panel._pinned_messages = [message("old")]
        then = Mock()
        import ui.dialogs.pinned_messages_dialog as module

        class Dialog:
            def __init__(self, panel_, main_window):
                self.target, self.then = message("old"), then
                self.Destroy = Mock()

            def ShowModal(self):
                panel._begin_pinned_messages_visit()
                return wx.ID_OK

        monkeypatch.setattr(module, "PinnedMessagesDialog", Dialog)
        panel._show_pinned_messages_picker()
        panel._focus_message_row.assert_not_called()
        then.assert_not_called()

    def test_empty_picker_does_not_create_a_dialog(self, monkeypatch):
        panel = Panel()
        made = self.fake_dialog(monkeypatch, wx.ID_OK)
        panel._show_pinned_messages_picker()
        assert made == []
        panel.main_window.output.assert_called_once_with("pinned_messages_empty")

    def test_resident_index_adds_an_old_pin_without_moving_focus(self):
        panel = Panel([message(str(i), False, i) for i in range(10, 14)])
        assert panel._resident_message_index(message("ancient", timestamp=1)) == 0
        panel._focus_message_row.assert_not_called()
        assert panel._resident_message_index({"key": {}}) == -1

    def test_the_window_rows_leave_out_the_pin_marker(self):
        panel = RenderStub()
        panel.main_window.i18n._STRINGS = {**panel.main_window.i18n._STRINGS, "message_pinned": "Fixada"}
        line = panel._render_message_line(message("old"), pin_marker=False)
        assert "Fixada" not in line and line.startswith("Fulano:")

    @pytest.mark.parametrize("mode", ["classic", "listbox"])
    def test_history_has_a_readable_pin_label_in_both_list_modes(self, mode):
        panel = RenderStub()
        panel._message_list_mode = mode
        panel.main_window.i18n._STRINGS = {**panel.main_window.i18n._STRINGS, "message_pinned": "Fixada"}
        assert panel._render_message_line(message("old")).startswith("📌 Fixada, Fulano:")


class TestPinnedApi:
    def make_window(self):
        class Window(MessagePinsMixin):
            _normalize_jid = staticmethod(lambda jid: jid.replace("@c.us", "@s.whatsapp.net"))
            _normalize_fetched_messages = staticmethod(lambda raw, jid: [message(m["id"]) for m in raw])
            _chat_jids_equivalent = staticmethod(lambda a, b: a == b)
        window = Window()
        window.wpp_server, window.wpp_port, window.token = "http://127.0.0.1", 6300, "test-token"
        window._phone_to_lid = {JID: "999@lid"}
        window._lid_to_phone = {"999@lid": JID}
        return window

    def test_phone_and_lid_aliases_are_sent_and_old_messages_are_normalized(self, monkeypatch):
        response = Mock()
        response.json.return_value = {"status": "success", "response": [{"id": "ancient"}]}
        post = Mock(return_value=response)
        monkeypatch.setattr("main_window.message_pins.api_post", post)
        window = self.make_window()
        pins = window.get_pinned_messages(JID)
        assert post.call_args.kwargs["json"] == {"chatIds": ["123@c.us", "999@lid"]}
        assert pins[0]["key"]["id"] == "ancient"
        assert pins[0]["pinInChat"] is True

    @pytest.mark.parametrize("body", [{"status": "success"}, {"status": "error", "response": []},
                                      {"status": "success", "response": {}}, [], None])
    def test_malformed_response_is_an_error_not_an_empty_pin_list(self, monkeypatch, body):
        response = Mock()
        response.json.return_value = body
        monkeypatch.setattr("main_window.message_pins.api_post", Mock(return_value=response))
        with pytest.raises(ValueError):
            self.make_window().get_pinned_messages(JID)

    def test_message_from_another_chat_is_rejected(self, monkeypatch):
        response = Mock()
        response.json.return_value = {"status": "success", "response": [{"id": "other"}]}
        monkeypatch.setattr("main_window.message_pins.api_post", Mock(return_value=response))
        window = self.make_window()
        window._chat_jids_equivalent = lambda a, b: False
        with pytest.raises(ValueError, match="Incomplete"):
            window.get_pinned_messages(JID)


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is not available")
@pytest.mark.parametrize("store_shape", ["array", "collection"])
def test_native_pin_store_reads_parent_keys_filters_expired_and_unpinned_and_deduplicates(store_shape):
    runtime = Path(__file__).resolve().parents[1] / "client/api_patches/src/util/pinnedMessagesRuntime.ts"
    script = r"""
const fs = require('fs'), vm = require('vm'), assert = require('assert');
const entries = [
  {pinType:1, parentMsgKey:{_serialized:'old'}, msgKey:{_serialized:'notification'}},
  {pinType:1, parentMsgKey:{_serialized:'expired'}, t:1, pinExpiryDuration:86400},
  {pinType:2, parentMsgKey:{_serialized:'unpin'}},
  {pinType:1, parentMsgKey:'old'},
  {pinType:1, parentMsgKey:'new', t:Date.now()/1000, pinExpiryDuration:86400}
];
const collection = process.argv[2] === 'collection' ? {getModelsArray:()=>entries} : entries;
const wpp = {whatsapp:{enums:{PIN_STATE:{PIN:1}}, PinInChatStore:{byChatId:id=>collection}},
  chat:{get:id=>id==='absent'?null:{id}}};
const ctx = vm.createContext({WPP:wpp});
vm.runInContext(fs.readFileSync(process.argv[1],'utf8').replaceAll('export ',''),ctx);
(async()=>{
assert.deepStrictEqual(Array.from(await ctx.readPinnedMessageIds(['phone','lid'])),['old','new']);
await assert.rejects(()=>ctx.readPinnedMessageIds(['absent']),/pinned_chat_not_found/);
wpp.whatsapp.PinInChatStore.byChatId = () => ({length:0});
await assert.rejects(()=>ctx.readPinnedMessageIds(['phone']),/pinned_messages_invalid/);
wpp.whatsapp.PinInChatStore.byChatId = () => ({getModelsArray:()=>[]});
assert.deepStrictEqual(Array.from(await ctx.readPinnedMessageIds(['phone'])),[]);
wpp.whatsapp.PinInChatStore = null;
await assert.rejects(()=>ctx.readPinnedMessageIds(['phone']),/pinned_messages_unavailable/);
})().catch(e=>{console.error(e);process.exitCode=1;});
"""
    result = subprocess.run(["node", "-e", script, str(runtime), store_shape], capture_output=True,
                            text=True, timeout=20)
    assert result.returncode == 0, result.stderr


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is not available")
def test_meta_pin_store_reads_persisted_pins_when_memory_collection_is_empty():
    runtime = Path(__file__).resolve().parents[1] / "client/api_patches/src/util/pinnedMessagesRuntime.ts"
    script = r"""
const fs = require('fs'), vm = require('vm'), assert = require('assert');
const queries = [];
let rows = [
  {pinType:1, parentMsgKey:'old', valid:true},
  {pinType:1, parentMsgKey:'expired', valid:false},
  {pinType:2, parentMsgKey:'unpin', valid:false},
];
const table = {anyOf:async(index,ids)=>{queries.push([index,ids]);return rows;}};
const modules = {
  WAWebModelStorageUtils:{getStorage:()=>({table:name=>{
    assert.strictEqual(name,'pinned-messages');return table;
  }})},
  WAWebPinsDbSerialization:{deserializePinInChat:row=>({
    ...row,parentMsgKey:{toString:()=>row.parentMsgKey}
  })},
  WAWebPinInChatCollection:{isPinValid:entry=>entry.valid},
};
const wpp = {
  whatsapp:{enums:{PIN_STATE:{PIN:1}},PinInChatStore:{byChatId:()=>{
    throw new Error('Memory snapshot must not be used for Meta');
  }}},
  loader:{loaderType:'meta',loadModule:name=>modules[name]},
  chat:{get:id=>({id:{toString:()=>id}})},
};
const ctx = vm.createContext({WPP:wpp});
vm.runInContext(fs.readFileSync(process.argv[1],'utf8').replaceAll('export ',''),ctx);
(async()=>{
assert.deepStrictEqual(Array.from(await ctx.readPinnedMessageIds(['phone','lid'])),['old']);
assert.deepStrictEqual(JSON.parse(JSON.stringify(queries)),[
  [['chatId'],['phone']],[['chatId'],['lid']]
]);
rows=[];
assert.deepStrictEqual(Array.from(await ctx.readPinnedMessageIds(['phone'])),[]);
table.anyOf=async()=>{throw new Error('Database read failed');};
await assert.rejects(()=>ctx.readPinnedMessageIds(['phone']),/Database read failed/);
table.anyOf=async()=>({});
await assert.rejects(()=>ctx.readPinnedMessageIds(['phone']),/pinned_messages_invalid/);
delete modules.WAWebPinsDbSerialization;
await assert.rejects(()=>ctx.readPinnedMessageIds(['phone']),/pinned_messages_unavailable/);
})().catch(e=>{console.error(e);process.exitCode=1;});
"""
    result = subprocess.run(["node", "-e", script, str(runtime)], capture_output=True,
                            text=True, timeout=20)
    assert result.returncode == 0, result.stderr


@pytest.mark.skipif(shutil.which("node") is None, reason="Node is not available")
def test_pin_write_rejects_resolved_failure_and_accepts_only_requested_state():
    runtime = Path(__file__).resolve().parents[1] / "client/api_patches/src/util/pinnedMessagesRuntime.ts"
    script = r"""
const fs = require('fs'), vm = require('vm'), assert = require('assert');
let result;
const calls=[];
const wpp={chat:{pinMsg:async(...args)=>{calls.push(args);return result;}}};
const ctx=vm.createContext({WPP:wpp});
vm.runInContext(fs.readFileSync(process.argv[1],'utf8').replaceAll('export ',''),ctx);
(async()=>{
for(const pin of [true,false]) {
  for(const rejected of [null,{}, {pinned:!pin}]) {
    result=rejected;
    const r=await ctx.writePinnedMessage({messageId:'target',pin});
    assert.strictEqual(r.ok,false);
    assert.strictEqual(r.error,'pin_message_unconfirmed');
  }
  result={pinned:pin};
  const r=await ctx.writePinnedMessage({messageId:'target',pin});
  assert.strictEqual(r.ok,true);
  assert.strictEqual(r.pinned,pin);
  assert.deepStrictEqual(calls.at(-1),['target',pin]);
}
const before=calls.length;
assert.strictEqual((await ctx.writePinnedMessage({messageId:'target',pin:'true'})).ok,false);
assert.strictEqual(calls.length,before);
wpp.chat.pinMsg=async()=>{throw new Error('private contact and message');};
assert.strictEqual((await ctx.writePinnedMessage({messageId:'target',pin:true})).error,'pin_message_failed');
})().catch(e=>{console.error(e);process.exitCode=1;});
"""
    result = subprocess.run(["node", "-e", script, str(runtime)], capture_output=True,
                            text=True, timeout=20)
    assert result.returncode == 0, result.stderr


class TestPinnedButtonVisibility:
    """The button exists only for a chat known to have pins, and nothing is
    said aloud by the app when it comes or goes."""

    @staticmethod
    def _read(panel, pins):
        panel.main_window.get_pinned_messages.return_value = pins
        panel._load_pinned_messages()
        panel.work.pop()()

    @staticmethod
    def _spoken(panel):
        return [call.args[0] for call in panel.main_window.output.call_args_list]

    @pytest.mark.parametrize("count", [0, 1, 2, 5])
    def test_the_button_follows_the_count_and_names_it_exactly(self, count):
        panel = Panel()
        self._read(panel, [message(f"p{i}") for i in range(count)])
        button = panel._pinned_messages_btn
        assert button.shown is (count > 0)
        if count:
            assert button.label == f"Pinned messages ({count})"
        else:
            assert button.labels == []
        assert self._spoken(panel) == []

    def test_a_chat_not_read_yet_is_not_a_chat_without_pins_and_shows_no_button(self):
        panel = Panel()
        assert panel._pinned_snapshot_known is False
        assert panel._pinned_messages_btn.shown is False
        assert panel._pinned_messages_btn.labels == []

    def test_a_failed_read_leaves_the_button_out_and_says_nothing(self):
        panel = Panel()
        panel.main_window.get_pinned_messages.side_effect = ValueError("bad response")
        panel._load_pinned_messages(announce=True)
        panel.work.pop()()
        assert panel._pinned_messages_btn.shown is False
        assert self._spoken(panel) == []

    def test_from_a_chat_with_pins_to_one_without_and_back(self):
        panel = Panel()
        self._read(panel, [message("a"), message("b")])
        assert panel._pinned_messages_btn.label == "Pinned messages (2)"
        panel._begin_pinned_messages_visit()          # another chat opens
        assert panel._pinned_messages_btn.shown is False   # the old count is gone at once
        self._read(panel, [])
        assert panel._pinned_messages_btn.shown is False
        panel._begin_pinned_messages_visit()          # and back to the first one
        self._read(panel, [message("a"), message("b")])
        assert panel._pinned_messages_btn.shown is True
        assert panel._pinned_messages_btn.label == "Pinned messages (2)"
        assert self._spoken(panel) == []

    def test_fast_switching_never_shows_the_count_of_a_chat_that_was_left(self):
        panel = Panel()
        panel.main_window.get_pinned_messages.return_value = [message("a")]
        panel._load_pinned_messages()
        first = panel.work.pop()
        panel._begin_pinned_messages_visit()
        panel._load_pinned_messages()
        second = panel.work.pop()
        panel._begin_pinned_messages_visit()
        first()
        second()                                      # both answers belong to visits that ended
        assert panel._pinned_messages_btn.shown is False
        assert panel._pinned_messages == []
        assert panel._pinned_messages_btn.shows.count(True) == 0

    def test_late_data_shows_the_button_without_focus_or_speech(self):
        panel = Panel()
        panel._pinned_messages_btn.focused = False
        self._read(panel, [message("a")])
        assert panel._pinned_messages_btn.shown is True
        assert panel.focus_calls == [] and panel._focus_message_row.call_count == 0
        assert self._spoken(panel) == []

    def test_the_first_pin_makes_the_button_appear_quietly(self):
        panel = Panel()
        self._read(panel, [])
        assert panel._pinned_messages_btn.shown is False
        first = message("new")
        panel._pinned_message_state_changed(first)    # the person pinned it here
        assert panel._pinned_messages_btn.shown is True
        assert panel._pinned_messages_btn.label == "Pinned messages (1)"
        assert panel.focus_calls == [] and self._spoken(panel) == []
        panel.conversation_panel.Layout.assert_called()

    def test_removing_the_last_pin_hides_the_button(self):
        panel = Panel()
        pin = message("a")
        self._read(panel, [pin])
        pin["pinInChat"] = False
        panel._pinned_message_state_changed(pin)
        assert panel._pinned_messages_btn.shown is False
        assert panel.focus_calls == []                # it had no focus: nothing moves

    def test_removing_the_last_pin_with_the_button_focused_moves_focus_to_the_message_field(self):
        panel = Panel()
        pin = message("a")
        self._read(panel, [pin])
        panel._pinned_messages_btn.focused = True
        pin["pinInChat"] = False
        panel._pinned_message_state_changed(pin)
        assert panel.focus_calls == ["composer"]
        assert panel._pinned_messages_btn.shown is False

    def test_a_changed_count_changes_the_name_and_not_the_focus(self):
        panel = Panel()
        self._read(panel, [message("a"), message("b")])
        panel._pinned_messages_btn.focused = True
        other = message("b")
        other["pinInChat"] = False
        panel._pinned_message_state_changed(other)
        assert panel._pinned_messages_btn.label == "Pinned messages (1)"
        assert panel._pinned_messages_btn.focused is True and panel.focus_calls == []

    def test_after_the_window_closes_without_its_button_the_message_field_gets_the_focus(self):
        panel = Panel()
        pin = message("a")
        self._read(panel, [pin])
        pin["pinInChat"] = False
        panel._pinned_message_state_changed(pin)      # unpinned inside the window
        panel._refocus_after_pinned_window(panel._pinned_visit)
        assert panel.focus_calls == ["composer"]

    @pytest.mark.parametrize("closed_by", ["other_chat", "shutdown", "hidden"])
    def test_a_window_closed_by_a_lock_or_the_end_of_the_app_moves_no_focus(self, closed_by):
        panel = Panel()
        pin = message("a")
        self._read(panel, [pin])
        visit = panel._pinned_visit
        pin["pinInChat"] = False
        panel._pinned_message_state_changed(pin)
        if closed_by == "other_chat":
            panel._begin_pinned_messages_visit()
        elif closed_by == "shutdown":
            panel.main_window._shutting_down = True
        else:
            panel.visible = False
        panel._refocus_after_pinned_window(visit)
        assert panel.focus_calls == []

    def test_choosing_the_open_chat_again_keeps_its_button_in_place(self):
        panel = Panel()
        self._read(panel, [message("a"), message("b")])
        panel._pinned_messages_btn.focused = True
        shows = list(panel._pinned_messages_btn.shows)
        panel._begin_pinned_messages_visit(reset_history=False)
        assert panel._pinned_messages_btn.shown and panel._pinned_messages_btn.focused
        assert panel._pinned_messages_btn.shows == shows and panel.focus_calls == []
        self._read(panel, [message("a")])             # and the new answer still applies
        assert panel._pinned_messages_btn.label == "Pinned messages (1)"

    def test_an_answer_from_before_choosing_the_open_chat_again_is_dropped(self):
        panel = Panel()
        panel.main_window.get_pinned_messages.return_value = [message("old")]
        panel._load_pinned_messages()
        stale = panel.work.pop()
        panel._begin_pinned_messages_visit(reset_history=False)
        stale()
        assert panel._pinned_messages == [] and panel._pinned_messages_btn.shown is False

    def test_after_the_window_closes_with_its_button_the_focus_is_left_to_it(self):
        panel = Panel()
        self._read(panel, [message("a")])
        panel._refocus_after_pinned_window(panel._pinned_visit)
        assert panel.focus_calls == []

    @pytest.mark.parametrize("count", [0, 1, 2, 5])
    def test_with_the_setting_off_no_count_is_ever_spoken(self, count):
        panel = Panel()
        panel.main_window.settings = {"speech_content": {"announce_pinned_messages": False}}
        panel.main_window.get_pinned_messages.return_value = [message(f"p{i}") for i in range(count)]
        panel._load_pinned_messages(announce=True)
        panel.work.pop()()
        panel._load_pinned_messages()
        panel.work.pop()()
        assert self._spoken(panel) == []

    @pytest.mark.parametrize("count", [0, 3])
    def test_with_the_setting_on_only_the_opening_notice_speaks_and_never_for_zero(self, count):
        panel = Panel()
        panel.main_window.settings = {"speech_content": {"announce_pinned_messages": True}}
        panel.main_window.get_pinned_messages.return_value = [message(f"p{i}") for i in range(count)]
        panel._load_pinned_messages(announce=True)
        panel.work.pop()()
        panel._load_pinned_messages()         # a refresh: button text changes, no speech
        panel.work.pop()()
        assert len(self._spoken(panel)) == (1 if count else 0)

    def test_a_write_in_progress_disables_the_button_without_hiding_it(self):
        panel = Panel()
        self._read(panel, [message("a")])
        job = panel._begin_pinned_message_write(JID)
        assert panel._pinned_messages_btn.enabled is False
        assert panel._pinned_messages_btn.shown is True
        panel._finish_pinned_message_write(job)
        assert panel._pinned_messages_btn.enabled is True


def test_the_pinned_button_wanted_rule():
    from ui.conversation_panel.pinned_messages import pinned_button_wanted
    assert pinned_button_wanted(True, 1) and pinned_button_wanted(True, 7)
    assert not pinned_button_wanted(True, 0)
    assert not pinned_button_wanted(False, 3)        # not read yet: unknown, not "3"


def test_the_pinned_announcement_keeps_its_original_default_everywhere_it_is_defined():
    import json
    from core.utils import DEFAULT_SETTINGS
    from app_paths import resource_path
    assert DEFAULT_SETTINGS["speech_content"]["announce_pinned_messages"] is True
    with open(resource_path("data/settings_default.json"), encoding="utf-8") as handle:
        assert json.load(handle)["speech_content"]["announce_pinned_messages"] is True


def test_the_button_is_created_hidden_so_it_is_not_in_the_tab_order_before_pins_are_known(monkeypatch):
    from ui.conversation_panel import pinned_messages as module
    made = []

    class Created:
        def __init__(self, *args, **kwargs):
            self.shown, self.events = True, []
            made.append(self)

        def Bind(self, *args):
            self.events.append("bind")

        def Hide(self):
            self.shown = False

    monkeypatch.setattr(module, "OptionalButton", Created)
    panel = Panel()
    panel.conversation_panel = object()
    panel.main_window.i18n = SimpleNamespace(t=lambda key: key)
    sizer = SimpleNamespace(Add=lambda *args: None)
    PinnedMessagesMixin._init_pinned_messages_button(panel, sizer)
    assert made[0].shown is False


class TestRecoveryAfterAFailedRead:
    def _fail(self, panel):
        panel.main_window.get_pinned_messages.side_effect = RuntimeError("down")
        panel._load_pinned_messages(announce=True)
        panel.work.pop()()
        panel.main_window.get_pinned_messages.side_effect = None

    def test_a_refresh_of_the_open_chat_asks_again_once_and_shows_the_button_quietly(self):
        panel = Panel()
        self._fail(panel)
        assert panel._pinned_messages_btn.shown is False
        panel.main_window.get_pinned_messages.return_value = [message("a")]
        panel.retry_failed_pinned_read()
        panel.retry_failed_pinned_read()           # the same failure is not retried twice
        assert len(panel.work) == 1
        panel.work.pop()()
        assert panel._pinned_messages_btn.shown is True
        assert panel._pinned_messages_btn.label == "Pinned messages (1)"
        assert panel.focus_calls == []

    def test_a_second_failure_waits_for_the_next_event_without_a_loop(self):
        panel = Panel()
        self._fail(panel)
        panel.main_window.get_pinned_messages.side_effect = RuntimeError("still down")
        panel.retry_failed_pinned_read()
        panel.work.pop()()
        assert panel.work == [] and panel._pinned_messages_btn.shown is False
        panel.main_window.get_pinned_messages.side_effect = None
        panel.retry_failed_pinned_read()
        assert len(panel.work) == 1

    def test_a_remote_pin_while_unknown_reads_the_overview_again(self):
        panel = Panel()
        self._fail(panel)
        panel.main_window.get_pinned_messages.return_value = [message("a"), message("b")]
        panel._pinned_messages_state_changed([message("a")], JID)
        panel.work.pop()()
        assert panel._pinned_messages_btn.label == "Pinned messages (2)"

    def test_nothing_is_retried_while_the_first_read_is_still_running_or_known(self):
        panel = Panel()
        panel._load_pinned_messages()
        panel.retry_failed_pinned_read()
        assert len(panel.work) == 1
        panel.work.pop()()
        panel.retry_failed_pinned_read()
        assert panel.work == []

    def test_a_retry_for_a_chat_left_meanwhile_is_dropped(self):
        panel = Panel()
        self._fail(panel)
        panel.retry_failed_pinned_read()
        stale = panel.work.pop()
        panel._begin_pinned_messages_visit()
        panel.main_window.get_pinned_messages.return_value = [message("a")]
        stale()
        assert panel._pinned_messages_btn.shown is False


class TestOpeningAnnouncementOrdering:
    """The opening announcement belongs to the visit, not to one read, and only
    one read per chat runs at a time: events during it are answered by a single
    follow-up read, and the announcement says the latest count once."""

    @staticmethod
    def _spoken(panel):
        return [call.args[0] for call in panel.main_window.output.call_args_list]

    def _open(self, panel, pins):
        panel.main_window.get_pinned_messages.return_value = pins
        panel._load_pinned_messages(announce=True)
        return panel.work.pop()

    def test_an_event_before_the_answer_still_gives_one_announcement_of_the_latest_count(self):
        panel = Panel()
        first = self._open(panel, [message("a")])
        panel.main_window.get_pinned_messages.return_value = [message("a"), message("b")]
        panel._pinned_messages_state_changed([message("b")], JID)     # makes `first` stale
        assert panel.work == []                                       # no second read in parallel
        first()                                                       # the stale answer arrives
        assert self._spoken(panel) == [] and panel._pinned_messages_btn.shown is False
        panel.work.pop()()                                            # the one follow-up read
        assert self._spoken(panel) == ["Pinned messages: 2"]
        assert panel._pinned_messages_btn.label == "Pinned messages (2)"

    def test_a_burst_of_events_costs_one_running_read_and_one_follow_up(self):
        panel = Panel()
        first = self._open(panel, [message("a")])
        three = [message("a"), message("b"), message("c")]
        panel.main_window.get_pinned_messages.return_value = three
        for mid in "bcbcbc":
            panel._pinned_messages_state_changed([message(mid)], JID)
        assert panel.work == []
        first()
        assert len(panel.work) == 1
        panel.work.pop()()
        assert panel.work == [] and self._spoken(panel) == ["Pinned messages: 3"]
        assert panel.main_window.get_pinned_messages.call_count == 2

    def test_it_is_said_once_per_visit_even_if_asked_for_again(self):
        panel = Panel()
        self._open(panel, [message("a")])()
        panel._load_pinned_messages(announce=True)
        panel.work.pop()()
        assert self._spoken(panel) == ["Pinned messages: 1"]

    def test_when_the_event_leaves_no_pins_there_is_no_button_and_no_announcement(self):
        panel = Panel()
        first = self._open(panel, [message("a")])
        panel.main_window.get_pinned_messages.return_value = []
        panel._pinned_messages_state_changed([], JID)
        first()
        panel.work.pop()()
        assert self._spoken(panel) == [] and panel._pinned_messages_btn.shown is False

    def test_the_setting_off_means_no_announcement_however_the_reads_finish(self):
        panel = Panel()
        panel.main_window.settings = {"speech_content": {"announce_pinned_messages": False}}
        first = self._open(panel, [message("a")])
        panel._pinned_messages_state_changed([message("b")], JID)
        first()
        panel.work.pop()()
        assert self._spoken(panel) == [] and panel._pinned_messages_btn.shown is True

    def test_a_late_answer_of_the_chat_left_speaks_nothing_and_leaves_the_button_alone(self):
        panel = Panel()
        late = self._open(panel, [message("a")])
        panel.conversation = {"remoteJid": "other@s.whatsapp.net", "messages": {"messages": {"records": []}}}
        panel._begin_pinned_messages_visit()
        late()
        assert self._spoken(panel) == [] and panel._pinned_messages_btn.shown is False

    def test_the_other_chats_visit_announces_its_own_count_only(self):
        panel = Panel()
        late = self._open(panel, [message("a")])                      # chat A, never answered in time
        panel.conversation = {"remoteJid": "other@s.whatsapp.net", "messages": {"messages": {"records": []}}}
        panel._begin_pinned_messages_visit()
        panel.main_window.get_pinned_messages.return_value = [message("x"), message("y")]
        panel._load_pinned_messages(announce=True)
        current = panel.work.pop()
        late()
        current()
        assert self._spoken(panel) == ["Pinned messages: 2"]

    def test_close_and_reopen_the_same_chat_quickly_announces_once_from_the_new_read(self):
        panel = Panel()
        old = self._open(panel, [message("a")])
        panel._begin_pinned_messages_visit()                          # closed and opened again
        new = self._open(panel, [message("a"), message("b")])
        new()
        old()                                                         # answers in reverse order
        assert self._spoken(panel) == ["Pinned messages: 2"]

    def test_a_failed_opening_read_is_not_announced_by_a_later_retry(self):
        panel = Panel()
        panel.main_window.get_pinned_messages.side_effect = RuntimeError("down")
        panel._load_pinned_messages(announce=True)
        panel.work.pop()()
        panel.main_window.get_pinned_messages.side_effect = None
        panel.main_window.get_pinned_messages.return_value = [message("a")]
        panel.retry_failed_pinned_read()
        panel.work.pop()()
        assert self._spoken(panel) == [] and panel._pinned_messages_btn.shown is True

    def test_an_event_after_the_opening_does_not_announce_again(self):
        panel = Panel()
        self._open(panel, [message("a")])()
        panel._pinned_messages_state_changed([message("b")], JID)
        assert self._spoken(panel) == ["Pinned messages: 1"]

    def test_an_event_during_the_opening_read_of_an_already_known_chat_still_announces_once(self):
        panel = Panel()
        self._open(panel, [message("a")])()
        panel.main_window.output.reset_mock()
        panel._begin_pinned_messages_visit(reset_history=False)       # the same chat chosen again
        first = self._open(panel, [message("a")])
        panel.main_window.get_pinned_messages.return_value = [message("a"), message("b")]
        panel._pinned_messages_state_changed([message("b")], JID)
        first()
        panel.work.pop()()
        assert self._spoken(panel) == ["Pinned messages: 2"]

    def test_the_flag_never_waits_to_speak_at_a_later_unrelated_refresh(self):
        panel = Panel()
        self._open(panel, [message("a")])()
        panel.main_window.output.reset_mock()
        panel._load_pinned_messages(announce=False)
        panel.work.pop()()
        panel.retry_failed_pinned_read()
        assert self._spoken(panel) == []

    def test_opening_the_picker_while_the_opening_read_runs_is_one_read_and_no_announcement(self):
        panel = Panel()
        panel._show_pinned_messages_picker = Mock()
        panel.main_window.get_pinned_messages.return_value = [message("a")]
        panel._load_pinned_messages(announce=True)
        opening = panel.work.pop()
        panel._load_pinned_messages(show=True)                        # joins the running read
        assert panel.work == []
        opening()
        panel._show_pinned_messages_picker.assert_called_once()
        assert self._spoken(panel) == [] and panel.work == []

    def test_a_plain_reload_asked_during_the_running_read_makes_it_stale_and_runs_once_more(self):
        """A pin from the phone outside the loaded page asks for a plain reload
        while the opening read runs: that read may not have seen it."""
        panel = Panel()
        first = self._open(panel, [message("a")])
        panel.main_window.get_pinned_messages.return_value = [message("a"), message("b")]
        panel._load_pinned_messages(announce=False)
        assert panel.work == []
        first()                                           # the old answer is not accepted
        assert panel._pinned_messages_btn.shown is False and self._spoken(panel) == []
        panel.work.pop()()                                # the one read that follows
        assert self._spoken(panel) == ["Pinned messages: 2"]
        assert panel._pinned_messages_btn.label == "Pinned messages (2)"

    def test_a_plain_reload_during_the_pickers_read_keeps_the_picker(self):
        panel = Panel()
        panel.main_window.get_pinned_messages.return_value = [message("a")]
        panel._show_pinned_messages_picker = Mock()
        panel._load_pinned_messages(show=True)
        panel._load_pinned_messages(announce=False)      # a remote pin event
        panel.work.pop(0)()                               # the stale answer
        assert len(panel.work) == 1
        panel.work.pop()()
        panel._show_pinned_messages_picker.assert_called_once()

    def test_a_read_that_ends_while_the_panel_is_hidden_says_nothing_now_or_later(self):
        panel = Panel()
        panel.visible = False
        self._open(panel, [message("a")])()
        panel.visible = True
        panel._load_pinned_messages(announce=False)
        panel.work.pop()()
        assert self._spoken(panel) == []

    def test_a_closed_executor_does_not_leave_the_chat_waiting_for_an_answer(self):
        panel = Panel()
        panel.main_window._msg_bg_executor = SimpleNamespace(
            submit=lambda fn: (_ for _ in ()).throw(RuntimeError("closed")))
        panel._load_pinned_messages(announce=True)
        assert panel._pinned_inflight is None

    def test_a_failed_running_read_still_answers_what_was_asked_meanwhile(self):
        panel = Panel()
        panel.main_window.get_pinned_messages.side_effect = RuntimeError("down")
        panel._load_pinned_messages(announce=True)
        failing = panel.work.pop()
        panel._pinned_messages_state_changed([message("b")], JID)
        panel.main_window.get_pinned_messages.side_effect = None
        panel.main_window.get_pinned_messages.return_value = [message("b")]
        panel._pinned_request = None
        failing()
        panel.work.pop()()
        assert panel._pinned_messages_btn.shown is True


class TestEveryCombinationOfSettingAndCount:
    """What is spoken and shown for each setting and each state of knowledge."""

    @staticmethod
    def _run(setting, pins, *, fail=False):
        panel = Panel()
        if setting is not None:
            panel.main_window.settings = {"speech_content": {"announce_pinned_messages": setting}}
        if fail:
            panel.main_window.get_pinned_messages.side_effect = RuntimeError("down")
        else:
            panel.main_window.get_pinned_messages.return_value = [message(f"p{i}") for i in range(pins)]
        panel._load_pinned_messages(announce=True)
        return panel

    @pytest.mark.parametrize("setting", [True, None])
    @pytest.mark.parametrize("pins,said", [(1, ["Pinned messages: 1"]), (4, ["Pinned messages: 4"])])
    def test_on_with_pins_one_announcement_and_a_named_button(self, setting, pins, said):
        panel = self._run(setting, pins)
        panel.work.pop()()
        assert [c.args[0] for c in panel.main_window.output.call_args_list] == said
        assert panel._pinned_messages_btn.shown and panel._pinned_messages_btn.label == f"Pinned messages ({pins})"

    @pytest.mark.parametrize("setting", [True, False, None])
    def test_zero_pins_never_a_button_a_label_or_speech(self, setting):
        panel = self._run(setting, 0)
        panel.work.pop()()
        assert not panel._pinned_messages_btn.shown
        assert panel._pinned_messages_btn.labels == []
        panel.main_window.output.assert_not_called()

    @pytest.mark.parametrize("pins", [1, 3])
    def test_off_with_pins_a_button_and_no_speech(self, pins):
        panel = self._run(False, pins)
        panel.work.pop()()
        assert panel._pinned_messages_btn.shown and panel._pinned_messages_btn.label == f"Pinned messages ({pins})"
        panel.main_window.output.assert_not_called()

    @pytest.mark.parametrize("setting", [True, False, None])
    def test_not_known_yet_no_false_zero_and_no_speech(self, setting):
        panel = self._run(setting, 2)               # the read has not answered
        assert not panel._pinned_messages_btn.shown and panel._pinned_messages_btn.labels == []
        panel.main_window.output.assert_not_called()

    @pytest.mark.parametrize("setting", [True, False, None])
    def test_a_failed_read_no_false_zero_and_no_speech(self, setting):
        panel = self._run(setting, 0, fail=True)
        panel.work.pop()()
        assert not panel._pinned_messages_btn.shown and panel._pinned_messages_btn.labels == []
        panel.main_window.output.assert_not_called()

    @pytest.mark.parametrize("setting", [True, False])
    def test_the_label_never_says_zero_even_after_the_last_unpin(self, setting):
        panel = self._run(setting, 1)
        panel.work.pop()()
        panel._pinned_messages_state_changed([dict(message("p0"), pinInChat=False)], JID)
        assert not panel._pinned_messages_btn.shown
        assert all("(0)" not in label for label in panel._pinned_messages_btn.labels)
