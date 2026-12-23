"""A message whose delete is still waiting for the database is not brought back.

The delete leaves memory at once and the database later, or not at all in this
session if the database refuses it. Every reader below used to find the row
still stored and show it, or merge it back into the conversation.
"""
import threading
from types import SimpleNamespace

import pytest
from cryptography.fernet import Fernet

from core import pending_delete_reads as reads
from core.database_bridge import DatabaseBridge
from core.ordered_db_writes import OrderedDbWrites
from core.server_event_journal import op_clear, op_delete_messages

JID = "5511900000001@s.whatsapp.net"
OTHER = "5511900000002@s.whatsapp.net"


def _msg(mid, ts=1000, jid=JID, **extra):
    return {"key": {"id": mid, "remoteJid": jid, "fromMe": False}, "messageTimestamp": ts,
            "messageType": "conversation", "message": {"conversation": f"pix {mid}"}, **extra}


def _ids(messages):
    return [m["key"]["id"] for m in messages]


class _Inline:
    """threading.Thread that runs its target in start()."""

    def __init__(self, target=None, args=(), **_kwargs):
        self._run = lambda: target(*args)

    def start(self):
        self._run()


@pytest.fixture
def mw(tmp_path):
    """A window over a real database that holds M0..M4 and refuses the delete
    of M1 and M3."""
    db = DatabaseBridge(str(tmp_path / "t.db"), Fernet.generate_key())
    for jid in (JID, OTHER):
        db.upsert_chat(jid, {"remoteJid": jid, "t": 1, "lastMessage": _msg("M4", 1004, jid)})
        db.insert_messages_batch(jid, [_msg(f"M{i}", 1000 + i, jid) for i in range(5)])
    writer = OrderedDbWrites(get_db=lambda: None)
    writer.submit_op(op_delete_messages([JID], ["M1", "M3"]))
    assert writer.wait_for_pending(10) and writer.unfinished() == 1
    yield SimpleNamespace(db=db, _server_event_writes=writer, settings={}, chats={})
    db.close()


@pytest.fixture
def inline(monkeypatch):
    import wx
    monkeypatch.setattr(threading, "Thread", _Inline)
    monkeypatch.setattr(wx, "CallAfter", lambda fn, *a, **k: fn(*a, **k))


class TestTheRule:
    def test_one_message_by_id(self, mw):
        assert reads.stored_message(mw, JID, "M1") is None
        assert reads.stored_message(mw, JID, "M2")["key"]["id"] == "M2"
        assert reads.stored_message(mw, OTHER, "M1")["key"]["id"] == "M1"
        assert reads.stored_message(mw, JID, "nope") is None

    def test_the_extra_rows_count_only_that_chat_and_are_bounded(self):
        writer = OrderedDbWrites(get_db=lambda: None)
        writer.submit_op(op_delete_messages([JID], ["a", "b"]))
        writer.submit_op(op_delete_messages([OTHER], ["c"]))
        assert reads.extra_rows(writer.snapshot(), JID) == 2
        writer.submit_op(op_delete_messages([JID], [str(i) for i in range(5000)]))
        assert reads.extra_rows(writer.snapshot(), JID) == reads.MAX_EXTRA_ROWS
        assert reads.extra_rows((), JID) == 0

    def test_an_older_page_drops_the_hidden_and_the_loaded_and_keeps_its_size(self, mw):
        snap = mw._server_event_writes.snapshot()
        page = [_msg(f"M{i}") for i in (4, 3, 2, 1, 0)]
        assert _ids(reads.older_page(snap, JID, page, [_msg("M4"), {"_type": "sep"}], 10)) == ["M2", "M0"]
        assert _ids(reads.older_page(snap, JID, page, [_msg("M4")], 1)) == ["M2"]
        assert reads.older_page((), JID, page, [_msg("M4")], 1) is page, "nothing waiting: untouched"
        assert reads.older_page(snap, JID, None, [], 1) == []


class TestStartup:
    def test_the_loaded_chats_lose_the_rows_and_name_the_stale_previews(self, mw):
        mw._server_event_writes.submit_op(op_clear(OTHER, 2000, [], []))
        snap = mw._server_event_writes.snapshot()
        chats = mw.db.get_chats()
        assert reads.hide_pending_in_chats(snap, chats) == [OTHER]
        assert sorted(_ids(chats[JID]["messages"]["messages"]["records"])) == ["M0", "M2", "M4"]
        assert chats[OTHER]["messages"]["messages"]["records"] == []

    def test_a_chat_with_no_messages_does_not_break_it(self, mw):
        snap = mw._server_event_writes.snapshot()
        assert reads.hide_pending_in_chats(snap, {JID: {"messages": None}, OTHER: {}}) == []

    def test_prepare_sync_filters_what_it_loads(self):
        import inspect
        from main_window import sync
        text = inspect.getsource(sync)
        order = [text.index(part) for part in (
            "adopt_journal()", "= pending_snapshot(self)", "self.chats = self.get_chats()",
            "in hide_pending_in_chats(", "misfiled_group_repair.refresh_after_return")]
        assert order == sorted(order)


class TestTheReaders:
    def test_search_in_every_conversation(self, mw):
        from ui.dialogs import history_search as dialog
        hits = []
        dialog.run_scan(mw, ["pix"], "nfd", {}, "Eu", lambda: False, hits.extend)
        found = {(h.jid, h.message["key"]["id"]) for h in hits}
        assert (JID, "M1") not in found and (JID, "M3") not in found
        assert (OTHER, "M1") in found and (JID, "M2") in found

    def test_search_in_the_open_conversation(self, mw, inline):
        from ui.conversation_panel.message_search import MessageSearchMixin
        found = []
        panel = SimpleNamespace(
            main_window=mw, conversation={"remoteJid": JID},
            _history_storage_jids=lambda jid: [jid],
            _add_stored_search_hits=lambda cancel, jid, hits: found.extend(hits))
        MessageSearchMixin._start_stored_search(panel, "pix", "nfd")
        assert _ids(h.message for h in found) == ["M0", "M2", "M4"]

    def test_a_bookmark_is_reported_gone(self, mw, inline):
        from ui.conversation_panel.bookmarks import BookmarksMixin
        said = []
        mw.output = lambda text, interrupt=False: said.append(text)
        panel = SimpleNamespace(
            main_window=mw, conversation={"remoteJid": JID}, _msg_bookmarks={1: (JID, "M1")},
            _find_index_by_msg_id=lambda mid: -1,
            _resident_message_index=lambda m: pytest.fail("merged a deleted message back"))
        panel._select_bookmarked_message = (
            lambda *a, **k: BookmarksMixin._select_bookmarked_message(panel, *a, **k))
        i18n = SimpleNamespace(t=lambda key: key)
        panel._select_bookmarked_message(1, JID, "M1", i18n, False)
        assert said == ["bookmark_not_found"] and panel._msg_bookmarks == {}

    def test_the_starred_lists(self, mw):
        from ui.dialogs import conversation_starred_tab as tab, starred_messages as window
        for mid in ("M1", "M2"):
            mw.db.insert_message(JID, _msg(mid, starred=True))
        stored = [m["key"]["id"] for _j, m in mw.db.get_starred_messages(10)]
        assert sorted(stored) == ["M1", "M2"], "the row is still in the database"
        assert [m["key"]["id"] for _j, m in window.read_starred(mw, 10)] == ["M2"]
        assert [m["key"]["id"] for _j, m in window.read_starred(mw, 10, [JID])] == ["M2"]
        assert tab.read_starred is window.read_starred

    def test_the_starred_tab_reads_through_it(self, mw, inline):
        from ui.dialogs.conversation_starred_tab import ConversationStarredTabMixin as Tab
        mw.db.insert_message(JID, _msg("M1", starred=True))
        got = []
        dialog = SimpleNamespace(
            _mw=mw, _jid=JID, _closed=threading.Event(), _i18n=SimpleNamespace(t=lambda k: k),
            _starred_status=SimpleNamespace(SetLabel=lambda text: None),
            _finish_starred_load=got.append)
        Tab._load_starred(dialog)
        assert got == [[]]

    def test_the_calls_tab(self, mw, monkeypatch, inline):
        import calls_panel
        mw.db = SimpleNamespace(get_call_logs=lambda limit: [(JID, _msg("M1")), (JID, _msg("M2"))])
        seen = []
        monkeypatch.setattr(calls_panel, "collect_call_logs",
                            lambda stored, chats: seen.extend(stored) or [])
        calls_panel.CallsPanel._load(
            SimpleNamespace(main_window=mw, _apply_entries=lambda entries: None))
        assert [m["key"]["id"] for _j, m in seen] == ["M2"]

    def test_the_expired_sweep_does_not_queue_it_again(self, mw):
        """A database that keeps refusing would gain one change per sweep."""
        from main_window.expired_messages import ExpiredMessagesMixin
        group = "1@g.us"
        day = 86400
        rows = [_msg("M1", 100 * day, group), _msg("M2", 100 * day, group)]
        window = SimpleNamespace(
            db=SimpleNamespace(get_messages=lambda jid, limit, offset: rows[offset:offset + limit]),
            _server_event_writes=OrderedDbWrites(get_db=lambda: None))
        chat = {"remoteJid": group, "_ephemeral": None}
        import main_window.expired_messages as module
        real = module.group_timer, module.expired_messages
        module.group_timer, module.expired_messages = (
            lambda chat: (day, 1), lambda chat, page, now: list(page))
        try:
            sweep = lambda: _ids(ExpiredMessagesMixin._expired_group_records(
                window, group, chat, 200 * day))
            assert sweep() == ["M1", "M2"]
            window._server_event_writes.submit_op(op_delete_messages([group], ["M1"]))
            assert sweep() == ["M2"]
        finally:
            module.group_timer, module.expired_messages = real

    def test_the_local_stars_scan(self, mw, inline):
        from ui.conversation_panel.message_stars import StarActionsMixin
        import ui.conversation_panel.message_stars as module
        got = []
        panel = SimpleNamespace(
            main_window=mw, _star_job_valid=lambda jid, job: True, _is_system_event=lambda m: False,
            _confirm_local_stars=lambda jid, job, messages: got.extend(messages),
            _local_star_scan_failed=lambda *a: pytest.fail("scan failed"))
        real, module.is_local_star = module.is_local_star, lambda m: True
        try:
            StarActionsMixin._collect_local_stars(panel, JID, {})
        finally:
            module.is_local_star = real
        assert sorted(_ids(got)) == ["M0", "M2", "M4"]

    def test_the_summary_of_a_closed_chat(self, mw):
        from ui.conversation_panel.summary_actions import SummaryActionsMixin
        mw.is_chat_hidden_by_vault = lambda jid: False
        got = []
        panel = SimpleNamespace(
            main_window=mw, _on_summarize_messages=lambda rows, jid, chat: got.extend(rows))
        SummaryActionsMixin._on_summarize_unread_chat(panel, {"remoteJid": JID, "unreadCount": 5})
        assert "M1" not in _ids(got) and "M3" not in _ids(got) and "M4" in _ids(got)

    def test_a_quote_never_writes_a_deleted_message_back(self, mw, monkeypatch):
        import main
        from main_window import message_events
        inserted = []
        real = mw.db
        mw.db = SimpleNamespace(get_message_by_id=real.get_message_by_id,
                                insert_message=lambda jid, m: inserted.append(m["key"]["id"]))
        monkeypatch.setattr(message_events, "reply_context", lambda reply: {"stanzaId": reply})
        monkeypatch.setattr(message_events, "fill_placeholders_from_replies", lambda *a: True)
        monkeypatch.setattr(message_events, "awaits_real_copy", lambda m: True)
        mw._chat_jids_equivalent = lambda a, b: a == b
        mw._run_quote_recovery_write = lambda work: work()
        main.MainWindow._recover_quoted_placeholder(mw, JID, [], "M1")
        main.MainWindow._recover_quoted_placeholder(mw, JID, [], "M2")
        assert inserted == ["M2"]


class TestAPageIsNotLeftEmpty:
    def _panel(self, mw, limit, monkeypatch):
        from ui.conversation_panel import conversation_navigation as nav
        monkeypatch.setattr(nav, "messages_page_size", lambda settings: limit)
        monkeypatch.setattr(nav, "db_fetch_limit", lambda size, unread: size)
        panel = SimpleNamespace(main_window=mw,
                                _reading_resume_fetch_limit=lambda size, unread: size)
        return lambda chat: nav.ConversationNavigationMixin._load_conversation_page_from_db(panel, chat)

    def test_opening_reads_past_the_rows_waiting_to_go(self, mw, monkeypatch):
        mw._server_event_writes.submit_op(op_delete_messages([JID], ["M4", "M2"]))
        chat = {"remoteJid": JID}
        self._panel(mw, 2, monkeypatch)(chat)
        assert _ids(chat["messages"]["messages"]["records"]) == ["M0"], "M4..M1 are waiting to go"

    def test_a_page_is_no_longer_than_asked(self, mw, monkeypatch):
        chat = {"remoteJid": JID}
        self._panel(mw, 2, monkeypatch)(chat)
        assert _ids(chat["messages"]["messages"]["records"]) == ["M2", "M4"]
