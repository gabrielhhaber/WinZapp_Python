"""The status bar (issue #1162): the item rules, the fields they produce, the
transfer tracker, the values the main window and the open conversation hand
over, and the saved configuration. No window is created: the mixins are called
unbound on plain stubs."""
import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest

from core import status_bar as sb
from core.message_queue import MessageQueue, PendingMessage
from core.utils import DEFAULT_SETTINGS
from tests.regional_format import pin_regional_format

ROOT = Path(__file__).resolve().parents[1] / "client"


class I18n:
    TEXT = {
        "time_fmt": "%H:%M", "date_fmt": "%d.%m.%Y", "datetime_fmt": "%d.%m.%Y %H:%M",
        "status_bar_connected": "Connected", "status_bar_disconnected": "Disconnected",
        "status_bar_offline_mode": "Offline mode", "status_bar_syncing": "Syncing",
        "status_bar_last_sync": "Last synchronization: {time}",
        "status_bar_account": "Account: {name}", "status_bar_chats": "Chats: {count}",
        "status_bar_unread": "Unread messages: {messages}. Unread chats: {chats}",
        "status_bar_pending": "Waiting to send: {count}",
        "status_bar_failed": "Failed to send: {count}",
        "status_bar_transfers": "Uploads: {uploads}. Downloads: {downloads}",
        "status_bar_transfer_progress": "Transfer progress: {percent}%",
        "status_bar_chat_loaded": "Messages loaded: {count}",
        "status_bar_chat_unread": "Unread in this chat: {count}",
        "status_bar_chat_selected": "Selected messages: {count}",
        "status_bar_chat_selected_one": "One message selected",
        "status_bar_participants": "Participants: {count}",
        "status_bar_search_results": "Search results: {count}",
        "status_bar_recording": "Recording: {time}",
        "status_bar_playback": "Playing: {elapsed} of {total}",
    }

    def t(self, key):
        return self.TEXT[key]


def only(*ids):
    return [{"id": i, "on": True} for i in ids]


# ── configuration ───────────────────────────────────────────────────────────

def test_default_items_cover_every_item_once_in_order():
    items = sb.default_items()
    assert [e["id"] for e in items] == list(sb.ITEM_IDS)
    assert len(set(sb.ITEM_IDS)) == len(sb.ITEM_IDS)


def test_every_item_has_a_renderer_and_a_label():
    for item_id in sb.ITEM_IDS:
        assert item_id in sb._RENDER
        assert sb.label_key(item_id).startswith("status_bar_item_")


def test_normalize_drops_unknown_and_duplicates_and_appends_missing():
    saved = [{"id": "failed", "on": False}, {"id": "bogus", "on": True},
             {"id": "failed", "on": True}, "junk", {"id": "connection"}]
    items = sb.normalize_items(saved)
    assert [e["id"] for e in items[:2]] == ["failed", "connection"]
    assert items[0]["on"] is False
    assert items[1]["on"] is True            # no "on": the default
    assert {e["id"] for e in items} == set(sb.ITEM_IDS)
    assert len(items) == len(sb.ITEM_IDS)


@pytest.mark.parametrize("saved", [None, [], "x", 3, {}])
def test_normalize_of_nothing_is_the_default(saved):
    assert sb.normalize_items(saved) == sb.default_items()


def test_enabled_by_default_and_when_unusable():
    assert sb.is_enabled({}) is True
    assert sb.is_enabled({"status_bar": {"enabled": "no"}}) is True
    assert sb.is_enabled({"status_bar": {"enabled": False}}) is False
    assert DEFAULT_SETTINGS["status_bar"] == {"enabled": True, "items": []}


# ── formatting ──────────────────────────────────────────────────────────────

def test_duration_formats():
    assert sb.format_duration(65) == "1:05"
    assert sb.format_duration(3725) == "1:02:05"
    assert sb.format_duration(0) == "0:00"
    assert sb.format_duration(-1) == ""
    assert sb.format_duration("x") == ""


def test_the_clock_follows_windows_and_a_bad_time_is_empty(monkeypatch):
    moment = datetime.datetime(2026, 3, 4, 17, 5).timestamp()
    pin_regional_format(monkeypatch, date="%m/%d/%Y", time="%I:%M %p")
    assert sb.format_clock(moment, I18n()) == "05:05 PM"
    pin_regional_format(monkeypatch, date="%m/%d/%Y", time="%H:%M")
    assert sb.format_clock(moment, I18n()) == "17:05"
    assert sb.format_clock(None, I18n()) == ""


# ── fields ──────────────────────────────────────────────────────────────────

def fields(items, values):
    return sb.compose_fields(I18n(), items, values)


def test_unknown_values_leave_their_item_out():
    everything = only(*sb.ITEM_IDS)
    assert fields(everything, {}) == []


def test_disabled_items_are_skipped_and_order_is_kept():
    items = [{"id": "chats", "on": True}, {"id": "account", "on": False},
             {"id": "connection", "on": True}]
    values = {"chats": 4, "account": "Ana", "connection": "online"}
    assert fields(items, values) == ["Chats: 4.", "Connected."]


def test_connection_states():
    for state, text in (("online", "Connected"), ("offline", "Disconnected"),
                        ("offline_mode", "Offline mode")):
        assert fields(only("connection"), {"connection": state}) == [text + "."]


def test_sync_says_syncing_while_it_runs_else_the_last_time():
    assert fields(only("sync"), {"syncing": True, "last_sync": 1_700_000_000}) == ["Syncing."]
    out = fields(only("sync"), {"syncing": False, "last_sync": 1_700_000_000})
    assert out and out[0].startswith("Last synchronization: ")
    assert fields(only("sync"), {"syncing": False}) == []


def test_unread_needs_both_numbers():
    assert fields(only("unread"), {"unread_messages": 3}) == []
    assert fields(only("unread"), {"unread_messages": 3, "unread_chats": 2}) == [
        "Unread messages: 3. Unread chats: 2."]


def test_zero_pending_and_failed_say_nothing():
    assert fields(only("pending", "failed"), {"pending": 0, "failed": 0}) == []
    assert fields(only("pending", "failed"), {"pending": 2, "failed": 1}) == [
        "Waiting to send: 2.", "Failed to send: 1."]


def test_transfers_and_progress():
    assert fields(only("transfers"), {"uploads": 0, "downloads": 0}) == []
    assert fields(only("transfers"), {"uploads": 1, "downloads": 2}) == [
        "Uploads: 1. Downloads: 2."]
    assert fields(only("transfer_progress"), {}) == []
    assert fields(only("transfer_progress"), {"transfer_percent": 40}) == [
        "Transfer progress: 40%."]


def test_context_items():
    values = {"chat_loaded": 30, "chat_unread": 0, "chat_selected": 2,
              "participants": 12, "search_results": 5, "recording_seconds": 7,
              "playback": (65, 130)}
    assert fields(only("chat_loaded", "chat_unread", "chat_selected", "participants",
                       "search_results", "recording", "playback"), values) == [
        "Messages loaded: 30.", "Unread in this chat: 0.", "Selected messages: 2.",
        "Participants: 12.", "Search results: 5.", "Recording: 0:07.",
        "Playing: 1:05 of 2:10."]


def test_a_bool_is_not_a_count():
    assert fields(only("chats"), {"chats": True}) == []
    assert fields(only("chats"), {"chats": -1}) == []


def test_background_is_the_status_text():
    assert fields(only("background"), {"background": "downloading media"}) == ["downloading media."]


# ── transfers ───────────────────────────────────────────────────────────────

class Clock:
    now = 0.0

    def __call__(self):
        return self.now


def test_tracker_keeps_the_highest_fraction_and_drops_finished_ones():
    clock = Clock()
    tracker = sb.TransferTracker(clock)
    tracker.note("download", "a", 0.5)
    tracker.note("download", "a", 0.2)
    tracker.note("download", "b", 0.1)
    assert sorted(tracker.download_fractions()) == [0.1, 0.5]
    tracker.note("download", "a", 1.0)
    assert tracker.download_count() == 1


def test_tracker_ignores_nonsense_and_forgets_stale_transfers():
    clock = Clock()
    tracker = sb.TransferTracker(clock)
    tracker.note("download", "a", float("nan"))
    tracker.note("download", "a", "x")
    tracker.note("download", "", 0.5)
    assert tracker.download_count() == 0
    tracker.note("upload", "u", 0.3)
    clock.now = sb.TRANSFER_STALE_SECONDS + 1
    assert tracker.upload_fractions() == []
    tracker.note("upload", "u2", 0.3)
    tracker.finish("upload", "u2")
    assert tracker.upload_fractions() == []


def test_failed_sends_are_counted_over_every_chat():
    chats = {
        "a": {"messages": {"messages": {"records": [{"_send_failed": True}, {}]}}},
        "b": {"messages": {"messages": {"records": [{"_send_failed": True}]}}},
        "c": {"messages": None},
        "d": "not a chat",
    }
    assert sb.count_failed_sends(chats) == 2


# ── the message queue's counts ──────────────────────────────────────────────

def test_queue_counts_pending_and_media(monkeypatch):
    queue = MessageQueue.__new__(MessageQueue)
    import threading
    queue._lock = threading.Lock()
    queue._pending = {
        "1": SimpleNamespace(media_path=None),
        "2": SimpleNamespace(media_path="/tmp/x.jpg"),
    }
    assert queue.pending_count() == 2
    assert queue.media_count() == 1


# ── the main window's values ────────────────────────────────────────────────

def window(**kw):
    from main_window.status_bar import StatusBarMixin
    base = dict(
        offline_mode=False, _wa_connected=True, _initial_sync_running=False,
        _last_sync_state={"completed_at": 1_700_000_000}, account_name="Ana",
        _tray_status="", chats={}, _deleted_chats=set(),
        message_queue=SimpleNamespace(pending_count=lambda: 2, media_count=lambda: 1),
        status_bar_transfers=sb.TransferTracker(),
        _status_bar_dirty=True,
        _status_bar_scan={"at": 0.0, "unread_messages": 0, "unread_chats": 0, "chats": None},
        _status_bar_failed={"at": float("inf"), "count": 4, "running": False},
        settings={}, is_chat_locked=lambda jid: False,
        conversations_panel=None, archived_conversations_panel=None,
    )
    base.update(kw)
    stub = SimpleNamespace(**base)
    for name in ("_status_bar_values", "_status_bar_chat_values", "_status_bar_failed_count"):
        setattr(stub, name, getattr(StatusBarMixin, name).__get__(stub))
    return stub


def test_window_values_report_what_the_app_knows():
    win = window(chats={"a@s.whatsapp.net": {"unreadCount": 0}})
    values = win._status_bar_values()
    assert values["connection"] == "online"
    assert values["pending"] == 2 and values["uploads"] == 1 and values["downloads"] == 0
    assert values["failed"] == 4
    assert values["account"] == "Ana" and values["last_sync"] == 1_700_000_000
    assert "chats" not in values              # no list to count yet: left out
    assert "transfer_percent" not in values   # nothing reported a fraction


def test_offline_mode_wins_over_the_connection_flag():
    assert window(offline_mode=True)._status_bar_values()["connection"] == "offline_mode"
    assert window(_wa_connected=False)._status_bar_values()["connection"] == "offline"


def test_transfer_percent_is_the_mean_of_the_reported_fractions():
    win = window()
    win.status_bar_transfers.note("download", "a", 0.5)
    win.status_bar_transfers.note("upload", "b", 0.3)
    assert win._status_bar_values()["transfer_percent"] == 40


def test_unread_counts_skip_deleted_and_locked_chats():
    chats = {"a": {"unreadCount": 2, "messages": {"messages": {"records": [{}]}}},
             "b": {"unreadCount": 5, "messages": {"messages": {"records": [{}]}}},
             "c": {"unreadCount": 1, "messages": {"messages": {"records": [{}]}}}}
    win = window(chats=chats, _deleted_chats={"b"}, is_chat_locked=lambda jid: jid == "c")
    values = win._status_bar_values()
    assert (values["unread_messages"], values["unread_chats"]) == (2, 1)


def test_chat_total_counts_both_lists():
    win = window(conversations_panel=SimpleNamespace(
        _all_chats_list=[1, 2, 3], IsShown=lambda: False, status_bar_context=lambda: {}),
        archived_conversations_panel=SimpleNamespace(_all_chats_list=[4]))
    assert win._status_bar_values()["chats"] == 4


def test_open_conversation_context_is_merged_when_the_panel_is_shown():
    panel = SimpleNamespace(IsShown=lambda: True, _all_chats_list=[],
                            status_bar_context=lambda: {"chat_loaded": 9})
    assert window(conversations_panel=panel)._status_bar_values()["chat_loaded"] == 9


# ── the open conversation's context ─────────────────────────────────────────

def panel(**kw):
    from ui.conversation_panel.status_bar_context import StatusBarContextMixin
    base = dict(
        conversation={"remoteJid": "120@g.us"},
        _sorted_messages=[{"id": 1, "key": {"id": "A"}}, {"sep": True}, {"id": 2, "key": {"id": "B"}}],
        selected_messages={"A", "B"},
        _is_separator=lambda m: bool(m.get("sep")),
        main_window=SimpleNamespace(chats={"120@g.us": {"unreadCount": 0}}),
        messages_list=SimpleNamespace(GetSelectedItemCount=lambda: 1),   # the highlighted row: never the source
        _group_size_known=("120@g.us", 8),
        _search_panel=SimpleNamespace(IsShown=lambda: False),
        _search_field=SimpleNamespace(GetValue=lambda: ""), _search_results=[],
        _is_recording=False, _recording_system_audio=False,
        _recording_actual_rate=48000, _recording_actual_ch=1, _recording_frames=[],
        audio_progress_seconds=lambda: None,
    )
    base.update(kw)
    stub = SimpleNamespace(**base)
    for name in ("status_bar_context", "recording_seconds"):
        setattr(stub, name, getattr(StatusBarContextMixin, name).__get__(stub))
    return stub


def test_context_of_no_open_conversation_is_empty():
    assert panel(conversation=None).status_bar_context() == {}


def test_context_counts_messages_without_separators():
    values = panel().status_bar_context()
    assert values["chat_loaded"] == 2 and values["chat_selected"] == 2
    assert values["participants"] == 8
    assert "search_results" not in values and "recording_seconds" not in values
    assert "playback" not in values


def test_participants_only_for_the_open_group_and_known_size():
    assert "participants" not in panel(_group_size_known=("other@g.us", 3)).status_bar_context()
    assert "participants" not in panel(conversation={"remoteJid": "1@s.whatsapp.net"},
                                       main_window=SimpleNamespace(chats={})).status_bar_context()


def test_search_results_only_while_a_query_is_typed():
    shown = dict(_search_panel=SimpleNamespace(IsShown=lambda: True),
                 _search_field=SimpleNamespace(GetValue=lambda: " cat "),
                 _search_results=[1, 2, 3])
    assert panel(**shown).status_bar_context()["search_results"] == 3
    shown["_search_field"] = SimpleNamespace(GetValue=lambda: "  ")
    assert "search_results" not in panel(**shown).status_bar_context()


def test_recording_seconds_come_from_the_captured_frames():
    one_second = b"\0" * (48000 * 2)
    rec = panel(_is_recording=True, _recording_frames=[one_second, one_second[:48000]])
    assert rec.recording_seconds() == 1            # 1.5 s, whole seconds
    assert panel(_is_recording=True, _recording_system_audio=True).recording_seconds() is None
    assert panel(_is_recording=True, _recording_actual_rate=0).recording_seconds() is None


def test_playback_is_the_players_own_position():
    values = panel(audio_progress_seconds=lambda: (5, 20),
                   audio_playback_status=lambda: "playing").status_bar_context()
    assert values["playback"] == (5, 20) and values["playback_state"] == "playing"


# ── wiring ──────────────────────────────────────────────────────────────────

def test_title_refresh_repaints_the_bar_and_progress_feeds_the_tracker():
    chrome = (ROOT / "main_window" / "window_chrome.py").read_text(encoding="utf-8")
    assert "refresh_status_bar" in chrome
    sending = (ROOT / "main_window" / "sending.py").read_text(encoding="utf-8")
    assert 'tracker.note("download"' in sending and 'tracker.note("upload"' in sending
    main = (ROOT / "main.py").read_text(encoding="utf-8")
    assert "self.install_status_bar()" in main and "StatusBarMixin" in main
