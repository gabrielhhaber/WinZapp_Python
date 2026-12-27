"""Searching inside an open chat finds every stored message, not only the rows loaded.

core/history_search.py scan_chat()/merge_chat_results() are pure; the panel's
_add_stored_search_hits() and the page reader run against stubs / the real
in-memory database. Nothing here opens a window.
"""
import asyncio
import threading
import types

from core import history_search as hs
from core.history_search_store import message_rows_page
from ui.conversation_panel.message_search import MessageSearchMixin


def msg(mid, text, ts):
    return {"key": {"id": mid, "fromMe": False}, "messageTimestamp": ts,
            "messageType": "conversation", "message": {"conversation": text}}


def pager(rows):
    """read_page over [(rowid, jid, message)], newest rowid first."""
    ordered = sorted(rows, key=lambda r: -r[0])

    def read_page(before, size):
        page = [r for r in ordered if before is None or r[0] < before][:size]
        return [(rid, jid, m) for rid, jid, m in page]
    return read_page


class TestScanChat:
    def test_finds_everything_oldest_first_beyond_the_result_limit(self):
        rows = [(i, "a@s.whatsapp.net", msg(f"m{i}", "pix key", i)) for i in range(1, 450)]
        hits = hs.scan_chat(pager(rows), lambda m: m, ["pix"], batch_size=50)
        assert len(hits) == 449 > hs.RESULT_LIMIT
        assert [h.timestamp for h in hits] == sorted(h.timestamp for h in hits)

    def test_non_matching_rows_are_left_out(self):
        rows = [(1, "a", msg("x", "hello", 1)), (2, "a", msg("y", "bye", 2))]
        hits = hs.scan_chat(pager(rows), lambda m: m, ["bye"])
        assert [h.message["key"]["id"] for h in hits] == ["y"]

    def test_cancelled_scan_stops(self):
        rows = [(i, "a", msg(f"m{i}", "pix", i)) for i in range(1, 100)]
        assert hs.scan_chat(pager(rows), lambda m: m, ["pix"], cancelled=lambda: True) == []


class TestMergeChatResults:
    def test_time_order_and_no_duplicates(self):
        merged = hs.merge_chat_results([("b", 20), ("c", 30)], [("a", 10), ("b", 20)])
        assert merged == ["a", "b", "c"]

    def test_ids_without_value_are_dropped(self):
        assert hs.merge_chat_results([("", 1)], []) == []


class TestMessageTimestamp:
    def test_reads_both_keys_and_defaults_to_zero(self):
        assert hs.message_timestamp({"messageTimestamp": "5"}) == 5
        assert hs.message_timestamp({"timestamp": 7}) == 7
        assert hs.message_timestamp(None) == 0


class TestOnlyThatChat:
    def test_rows_page_is_narrowed_to_the_chats_addresses(self):
        executed = {}

        class Cur:
            async def fetchall(self):
                return []

        class Conn:
            async def execute(self, sql, params):
                executed["sql"], executed["params"] = sql, params
                return Cur()

        class Manager:
            async def _ensure_conn(self):
                return Conn()

        asyncio.run(message_rows_page(Manager(), None, 10, ["a@s.whatsapp.net", "a@c.us"]))
        assert "remote_jid IN (?,?)" in executed["sql"]
        assert "a@c.us" in executed["params"]
        asyncio.run(message_rows_page(Manager(), None, 10))
        assert "remote_jid IN" not in executed["sql"]


class TestPanelMerge:
    def stub(self, results, idx=-1):
        cancel = threading.Event()
        return types.SimpleNamespace(
            _stored_search_cancel=cancel, conversation={"remoteJid": "a"},
            _search_results=results, _search_result_idx=idx,
            _search_loaded_hits=[("new", 50)], _search_stored_messages={},
            _is_displayable_message=lambda m: True), cancel

    def test_old_matches_join_and_the_current_result_keeps_its_place(self):
        panel, cancel = self.stub(["new"], 0)
        hits = [hs.Hit("a", msg("old", "pix", 5), 5, "pix")]
        MessageSearchMixin._add_stored_search_hits(panel, cancel, "a", hits)
        assert panel._search_results == ["old", "new"]
        assert panel._search_result_idx == 1
        assert "old" in panel._search_stored_messages

    def test_a_stale_scan_is_ignored(self):
        panel, cancel = self.stub(["new"])
        hits = [hs.Hit("a", msg("old", "pix", 5), 5, "pix")]
        MessageSearchMixin._add_stored_search_hits(panel, threading.Event(), "a", hits)
        MessageSearchMixin._add_stored_search_hits(panel, cancel, "other", hits)
        assert panel._search_results == ["new"]

    async def test_get_message_rows_page_accepts_multiple_chat_alias_jids(self, in_memory_db):
        db = in_memory_db
        phone = "5511999990001@s.whatsapp.net"
        lid = "123456@lid"
        await db.insert_message(phone, msg("m-2021", "amiga antiga", 100))
        await db.insert_message(lid, msg("m-2024", "amiga recente", 200))
        await db.insert_message("9999999@s.whatsapp.net", msg("other", "amiga outra", 300))

        rows = await db.get_message_rows_page(None, 20, (lid, phone))
        ids = {db._decrypt_json(r[2])["key"]["id"] for r in rows}
        assert ids == {"m-2021", "m-2024"}
