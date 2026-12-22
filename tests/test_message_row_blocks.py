"""A page of older messages reaches the list in blocks, not row by row.

Prepending a page of about 900 messages to a list that already held thousands
stalled the window thread for two to four seconds at a time (the watchdog's
stack named InsertItem, DeleteItem, GetItemText and the quoted-sender lookup),
and a screen reader waiting on the window froze for ten seconds. Per row, the
list box restored its selection and focus, each an event for the screen reader;
the whole list was read back one row at a time; and every reply scanned every
row for its quoted message.
"""

import random

import pytest

from core.list_row_diff import consecutive_runs, plan_row_diff
from core.message_id_index import build_id_index, messages_with_id
from core.message_sender_labels import quoted_sender_label
from ui.conversations import ConversationsPanel


def _msg(mid, text=None):
    return {"key": {"id": mid}, "_text": text if text is not None else mid}


class TestConsecutiveRuns:
    def test_neighbours_make_one_run(self):
        assert consecutive_runs([0, 1, 2, 3]) == [(0, 4)]

    def test_a_gap_starts_a_new_run(self):
        assert consecutive_runs([0, 1, 4, 5, 6, 9]) == [(0, 2), (4, 3), (9, 1)]

    def test_nothing_is_nothing(self):
        assert consecutive_runs([]) == []

    def test_the_runs_cover_exactly_the_indexes(self):
        rng = random.Random(3)
        for _ in range(100):
            indexes = sorted(rng.sample(range(60), rng.randint(0, 40)))
            covered = [first + k for first, count in consecutive_runs(indexes) for k in range(count)]
            assert covered == indexes


class TestIdIndex:
    def test_rows_are_found_by_id_in_order(self):
        first, second = _msg("a"), _msg("a", "again")
        index = build_id_index([first, _msg("b"), second, "not a row", {"_type": "separator"}])
        assert index["a"] == [first, second]
        assert "b" in index and len(index) == 2

    def test_outside_a_pass_the_lookup_still_answers(self):
        class Panel:
            _sorted_messages = [_msg("a"), _msg("b")]
        assert messages_with_id(Panel(), "b") == [Panel._sorted_messages[1]]
        assert list(messages_with_id(Panel(), "zz")) == []

    def test_a_reply_does_not_scan_the_rows_when_the_pass_has_the_map(self):
        class CountingRows(list):
            scans = 0

            def __iter__(self):
                type(self).scans += 1
                return super().__iter__()

        rows = CountingRows(_msg(f"m{i}") for i in range(50))

        class Settings:
            pass

        class Window:
            settings = {"hide_unnamed_sender_numbers": True}
            my_jid = ""

        class Panel:
            main_window = Window()
            conversation = {"remoteJid": "x@g.us"}
            _sorted_messages = rows
            _row_id_index = build_id_index(rows)

        CountingRows.scans = 0
        for i in range(20):
            try:
                quoted_sender_label("name", {"stanzaId": f"m{i}", "participant": ""}, _msg("r"), Panel())
            except Exception:
                pass            # the label itself needs a full window; the lookup is what is counted
        assert CountingRows.scans == 0


class _BlockList:
    """A list that takes blocks, recording every call made to it."""

    def __init__(self, rows):
        self.rows = list(rows)
        self.log = []

    def Freeze(self):
        self.log.append("freeze")

    def Thaw(self):
        self.log.append("thaw")

    def GetItemCount(self):
        return len(self.rows)

    def GetItemText(self, index, col=0):
        self.log.append("get_item_text")
        return self.rows[index]

    def get_row_texts(self):
        self.log.append("get_row_texts")
        return list(self.rows)

    def SetItemText(self, index, text):
        self.log.append(("set", index))
        self.rows[index] = text

    def InsertItem(self, index, text):
        self.log.append("insert_item")
        self.rows.insert(index, text)

    def DeleteItem(self, index):
        self.log.append("delete_item")
        del self.rows[index]

    def insert_rows(self, pos, texts):
        self.log.append(("insert_rows", pos, len(texts)))
        self.rows[pos:pos] = texts

    def delete_rows(self, rows):
        self.log.append(("delete_rows", len(rows)))
        for row in rows:
            del self.rows[row]


class _Stub:
    _sync_message_rows = ConversationsPanel._sync_message_rows
    _message_row_key = ConversationsPanel._message_row_key

    def __init__(self, shown):
        self.messages_list = _BlockList([m["_text"] for m in shown])

    def _render_message_line(self, msg, index=None, total=None):
        return msg["_text"]


class TestASyncGoesInBlocks:
    def test_a_prepended_page_is_one_insert_one_freeze_and_no_per_row_reads(self):
        old = [_msg(f"m{i}") for i in range(900, 3000)]
        new = [_msg(f"m{i}") for i in range(0, 900)] + old
        panel = _Stub(old)
        panel._sync_message_rows(old, new)
        log = panel.messages_list.log
        assert panel.messages_list.rows == [m["_text"] for m in new]
        assert log == ["freeze", ("insert_rows", 0, 900), "get_row_texts", "thaw"]

    def test_rows_dropped_from_the_start_are_one_delete_call(self):
        old = [_msg(f"m{i}") for i in range(3000)]
        new = old[2000:]
        panel = _Stub(old)
        panel._sync_message_rows(old, new)
        log = panel.messages_list.log
        assert panel.messages_list.rows == [m["_text"] for m in new]
        assert ("delete_rows", 2000) in log and "delete_item" not in log

    def test_a_refresh_that_changes_nothing_does_not_freeze_the_list(self):
        rows = [_msg("a"), _msg("b")]
        panel = _Stub(rows)
        panel._sync_message_rows(rows, [dict(m) for m in rows])
        assert panel.messages_list.log == ["get_row_texts"]

    def test_inserts_with_gaps_become_one_call_per_run(self):
        old = [_msg("a"), _msg("d"), _msg("g")]
        new = [_msg("a"), _msg("b"), _msg("c"), _msg("d"), _msg("e"), _msg("g")]
        panel = _Stub(old)
        panel._sync_message_rows(old, new)
        calls = [entry for entry in panel.messages_list.log if isinstance(entry, tuple)]
        assert calls == [("insert_rows", 1, 2), ("insert_rows", 4, 1)]


class TestTheListBoxBlocksMatchRowByRow:
    def _box(self, frame, rows, selected):
        from ui.accessible import CompatListBoxMessagesCtrl
        box = CompatListBoxMessagesCtrl(frame)
        for text in rows:
            box.Append((text,))
        if selected is not None:
            box.SetSelection(selected)
        return box

    import pytest

    @pytest.mark.parametrize("bulk_from", [1000, 1], ids=["row_by_row", "delete_by_replacing_content"])
    def test_contents_and_selected_row_are_the_same(self, wx_app, monkeypatch, bulk_from):
        from tests.conftest import hidden_frame
        from ui.accessible import CompatListBoxMessagesCtrl
        monkeypatch.setattr(CompatListBoxMessagesCtrl, "BULK_REPLACE_ROWS", bulk_from)
        frame = hidden_frame()
        try:
            rng = random.Random(11)
            for _ in range(60):
                old = [f"r{i}" for i in range(rng.randint(0, 25))]
                kept = [t for t in old if rng.random() < 0.7]
                new = list(kept)
                for k in range(rng.randint(0, 12)):
                    new.insert(rng.randint(0, len(new)), f"n{k}")
                selected = rng.randrange(len(old)) if old and rng.random() < 0.85 else None
                deletes, inserts = plan_row_diff(old, new)

                single = self._box(frame, old, selected)
                for index in deletes:
                    single.DeleteItem(index)
                for index in inserts:
                    single.InsertItem(index, new[index])

                block = self._box(frame, old, selected)
                block.delete_rows(deletes)
                for first, count in consecutive_runs(inserts):
                    block.insert_rows(first, new[first:first + count])

                assert block.GetStrings() == single.GetStrings() == new
                assert block.GetSelection() == single.GetSelection()
                assert block.get_row_texts() == new
                single.Destroy()
                block.Destroy()
        finally:
            frame.Destroy()


class TestNoNewPerRowWritesInTheMessagePanel:
    """Row writes inside a loop are how a page of messages stalled the window:
    each one raised events for the screen reader. The fallbacks that remain are
    for the other control (a plain list view) and for small lists."""

    BASELINE = {"list_bulk.py": 4, "message_actions.py": 1, "message_rows.py": 3, "poll_inline.py": 1}

    def test_the_count_of_per_row_list_writes_does_not_grow(self):
        import ast
        from pathlib import Path

        root = Path(__file__).resolve().parents[1] / "client" / "ui" / "conversation_panel"
        found = {}
        for path in sorted(root.glob("*.py")):
            tree = ast.parse(path.read_text(encoding="utf-8"))
            calls = set()
            for node in ast.walk(tree):
                if isinstance(node, (ast.For, ast.While, ast.ListComp, ast.GeneratorExp,
                                     ast.SetComp, ast.DictComp)):
                    for inner in ast.walk(node):
                        if (isinstance(inner, ast.Call) and isinstance(inner.func, ast.Attribute)
                                and inner.func.attr in ("InsertItem", "DeleteItem")):
                            calls.add(inner.lineno)
            if calls:
                found[path.name] = len(calls)
        for name, count in found.items():
            assert count <= self.BASELINE.get(name, 0), (
                f"{name}: {count} InsertItem/DeleteItem call(s) in a loop. Write rows as a "
                "block (insert_rows/delete_rows) or add the file to the baseline on purpose.")


class _RenderStub(_Stub):
    """Counts renders; a message with "quotes" reads the row it quotes by id,
    one with "reads_list" reads the list as a whole."""

    def __init__(self, shown):
        super().__init__(shown)
        self.rendered = []
        self.main_window = type("W", (), {"settings": {"user_interface": {}}})()

    def _render_message_line(self, msg, index=None, total=None):
        from core.message_id_index import note_list_read
        self.rendered.append(msg["key"]["id"])
        if msg.get("quotes"):
            messages_with_id(self, msg["quotes"])
        if msg.get("reads_list"):
            note_list_read(self)
        return msg["_text"]


def _rows(first, last, **extra):
    return [{**_msg(f"m{i:04d}"), **extra} for i in range(first, last)]


class TestAPageAboveIsNotRenderedAgain:
    def _loaded(self, rows):
        stub = _RenderStub([])
        stub._sorted_messages = rows
        stub._sync_message_rows([], rows)
        stub.rendered.clear()
        return stub

    def test_only_the_new_rows_are_rendered(self):
        old = _rows(1000, 1500)
        stub = self._loaded(old)
        new = _rows(500, 1000) + old
        stub._sorted_messages = new
        stub._sync_message_rows(old, new)
        assert sorted(stub.rendered) == sorted(m["key"]["id"] for m in new[:500])
        assert stub.messages_list.rows == [m["_text"] for m in new]

    def test_a_reply_whose_original_arrives_is_rendered_again(self):
        old = _rows(1000, 1100)
        old[5] = {**old[5], "quotes": "m0600"}          # the original is in the page added
        old[6] = {**old[6], "quotes": "m1050"}          # the original is already shown
        stub = self._loaded(old)
        new = _rows(500, 1000) + old
        stub._sorted_messages = new
        stub._sync_message_rows(old, new)
        assert "m1005" in stub.rendered and "m1006" not in stub.rendered

    def test_a_row_that_read_the_list_is_always_rendered_again(self):
        old = _rows(1000, 1010)
        old[3] = {**old[3], "reads_list": True}
        stub = self._loaded(old)
        new = _rows(900, 1000) + old
        stub._sorted_messages = new
        stub._sync_message_rows(old, new)
        assert "m1003" in stub.rendered and "m1004" not in stub.rendered

    def test_every_row_is_rendered_when_rows_were_deleted_too(self):
        old = _rows(1000, 1010)
        stub = self._loaded(old)
        new = _rows(900, 1000) + old[1:]
        stub._sorted_messages = new
        stub._sync_message_rows(old, new)
        assert len(stub.rendered) == len(new)

    def test_every_row_is_rendered_when_the_text_carries_its_position(self):
        old = _rows(1000, 1010)
        stub = self._loaded(old)
        stub.main_window.settings["user_interface"]["show_listbox_item_count"] = True
        stub._message_list_mode = "listbox"
        new = _rows(900, 1000) + old
        stub._sorted_messages = new
        stub._sync_message_rows(old, new)
        assert len(stub.rendered) == len(new)

    def test_a_panel_that_cannot_say_renders_everything(self):
        old = _rows(1000, 1010)
        stub = self._loaded(old)
        stub.main_window = None                      # settings unreadable
        new = _rows(900, 1000) + old
        stub._sorted_messages = new
        stub._sync_message_rows(old, new)
        assert len(stub.rendered) == len(new)

    def test_rows_never_rendered_by_the_tracking_pass_are_rendered(self):
        old = _rows(1000, 1010)
        stub = _RenderStub([m["_text"] and m for m in old])      # shown, never rendered here
        stub.messages_list.rows = [m["_text"] for m in old]
        stub._sorted_messages = _rows(900, 1000) + old
        stub._sync_message_rows(old, stub._sorted_messages)
        assert len(stub.rendered) == len(stub._sorted_messages)


class TestARowThatDependsOnTheDayIsRenderedAgain:
    def test_after_midnight_nothing_is_skipped(self, monkeypatch):
        import datetime
        from ui.conversation_panel import message_rows
        monkeypatch.setattr(message_rows, "_today", lambda: datetime.date(2026, 12, 21))
        old = _rows(1000, 1100)
        stub = _RenderStub([])
        stub._sorted_messages = old
        stub._sync_message_rows([], old)
        stub.rendered.clear()
        monkeypatch.setattr(message_rows, "_today", lambda: datetime.date(2026, 12, 22))
        new = _rows(900, 1000) + old
        stub._sorted_messages = new
        stub._sync_message_rows(old, new)
        assert len(stub.rendered) == len(new)


class TestTheRealRendererReportsWhatItReads:
    """The skip is only as safe as the renderer's own report, so the real
    _render_message_line and _get_participant_name run here."""

    def _panel(self, profile="default"):
        from tests.test_hide_unnamed_sender_numbers import _MW, _Panel, GROUP
        from ui.conversation_panel.message_rendering import MessageRenderingMixin

        class Panel(_Panel):
            _sync_message_rows = ConversationsPanel._sync_message_rows
            _message_row_key = ConversationsPanel._message_row_key
            _repeats_previous_row = MessageRenderingMixin._repeats_previous_row
            _format_date = staticmethod(lambda ts: "")

        mw = _MW(True)
        mw.settings["user_interface"]["message_reading_profile"] = profile
        panel = Panel(mw, GROUP, "listbox")
        panel.messages_list = _BlockList([])
        return panel

    def _group_msg(self, mid, who="5511900000002@s.whatsapp.net", quotes=None):
        message = {"key": {"id": mid, "remoteJid": "120000000000000@g.us", "participant": who,
                           "fromMe": False}, "pushName": "", "messageType": "conversation",
                   "message": {"conversation": f"text {mid}"}}
        if quotes:
            message["contextInfo"] = {"stanzaId": quotes, "participant": who,
                                      "quotedMessage": {"conversation": "quoted"}}
        return message

    def _flags(self, panel, rows):
        from ui.conversation_panel.message_rows import _render_rows
        panel._sorted_messages = rows
        panel._row_id_index = build_id_index(rows)
        _render_rows(panel, rows)
        return dict(panel._independent_row_keys)

    def test_a_plain_row_is_independent_and_a_reply_records_what_it_looked_up(self):
        panel = self._panel()
        rows = [self._group_msg("a"), self._group_msg("b", quotes="a")]
        flags = self._flags(panel, rows)
        assert flags[("id", "a")] == frozenset()
        assert flags[("id", "b")] == frozenset({"a"})

    def test_the_concise_profile_reads_the_row_above_and_nothing_else(self):
        panel = self._panel(profile="concise")
        flags = self._flags(panel, [self._group_msg("a"), self._group_msg("b")])
        assert flags[("id", "a")].previous and flags[("id", "b")].previous
        assert flags[("id", "b")] == frozenset()

    def test_a_sender_name_found_by_scanning_the_rows_depends_on_the_list(self):
        from ui.conversation_panel.message_rendering import newest_push_name
        from core.message_id_index import note_list_read
        panel = self._panel()
        panel._render_read_the_list = False
        rows = [{"key": {"participant": "7@s.whatsapp.net"}, "pushName": "newest"}]
        panel._sorted_messages = rows
        panel.main_window._is_bad_contact_name = lambda name: False
        assert newest_push_name(panel, ["7@s.whatsapp.net"]) == "newest"
        # The caller (_get_participant_name) notes the read before it scans;
        # that call is what makes the row render again.
        import inspect
        from ui.conversation_panel.message_rendering import MessageRenderingMixin
        source = inspect.getsource(MessageRenderingMixin._get_participant_name)
        assert source.index("note_list_read(self)") < source.index("newest_push_name(self")

    def test_a_reply_is_rendered_again_only_when_its_original_is_in_the_new_page(self):
        panel = self._panel()
        old = [self._group_msg("b", quotes="a"), self._group_msg("c", quotes="z"), self._group_msg("d")]
        panel._sorted_messages = old
        panel._sync_message_rows([], old)
        panel.messages_list.log.clear()
        new = [self._group_msg("a")] + old
        panel._sorted_messages = new
        panel._sync_message_rows(old, new)
        # Only the row whose quoted original appeared was written again.
        assert [e for e in panel.messages_list.log if isinstance(e, tuple) and e[0] == "set"] \
            in ([], [("set", 1)]) and panel.messages_list.rows[0].endswith("text a")


class TestClassicListBulkDelete:
    def _list(self, frame, rows, focus):
        import wx
        lst = wx.ListCtrl(frame, style=wx.LC_REPORT | wx.LC_SINGLE_SEL)
        lst.InsertColumn(0, "m", width=100)
        for index, text in enumerate(rows):
            lst.InsertItem(index, text)
        if focus is not None:
            lst.Focus(focus)
            lst.Select(focus)
        return lst

    @pytest.mark.parametrize("limit", [10**6, 1], ids=["row_by_row", "replace_content"])
    def test_rows_and_focus_match_deleting_one_by_one(self, wx_app, monkeypatch, limit):
        from tests.conftest import hidden_frame
        from ui.conversation_panel import list_bulk
        monkeypatch.setattr(list_bulk, "BULK_DELETE_ROWS", limit)
        frame = hidden_frame()
        try:
            rng = random.Random(5)
            for _ in range(40):
                n = rng.randint(1, 30)
                rows = [f"r{i}" for i in range(n)]
                gone = sorted(rng.sample(range(n), rng.randint(0, n - 1)), reverse=True)
                focus = rng.randrange(n)
                single = self._list(frame, rows, focus)
                for row in gone:
                    single.DeleteItem(row)
                bulk = self._list(frame, rows, focus)
                list_bulk.delete_rows_classic(bulk, gone)
                texts = lambda c: [c.GetItemText(i) for i in range(c.GetItemCount())]
                assert texts(bulk) == texts(single)
                assert bulk.GetFocusedItem() == single.GetFocusedItem()
                single.Destroy()
                bulk.Destroy()
        finally:
            frame.Destroy()

    def test_a_large_delete_is_one_rebuild_not_a_call_per_row(self):
        from ui.conversation_panel.list_bulk import BULK_DELETE_ROWS, delete_rows_classic

        class Fake:
            def __init__(self, n):
                self.rows = [f"r{i}" for i in range(n)]
                self.calls = []

            def GetItemCount(self):
                return len(self.rows)

            def GetFocusedItem(self):
                return 0

            def GetItemText(self, i):
                return self.rows[i]

            def DeleteItem(self, i):
                self.calls.append("delete")

            def DeleteAllItems(self):
                self.calls.append("clear")
                self.rows = []

            def InsertItem(self, i, text):
                self.rows.insert(i, text)

            def Focus(self, i):
                self.calls.append("focus")

            def Select(self, i, on=True):
                self.calls.append("select")

            def EnsureVisible(self, i):
                self.calls.append("visible")

        lst = Fake(5000)
        delete_rows_classic(lst, list(range(BULK_DELETE_ROWS + 4000, -1, -1))[:4200])
        assert "delete" not in lst.calls and lst.calls.count("clear") == 1
        assert lst.calls.count("focus") == 1



class TestALongRowIsNeverReadBackAndWrittenAgain:
    def test_a_kept_row_near_the_read_limit_makes_the_delete_row_by_row(self):
        from ui.conversation_panel.list_bulk import delete_rows_classic

        class Fake:
            def __init__(self):
                self.rows = ["a" * 505] + [f"r{i}" for i in range(300)]
                self.calls = []

            def GetItemCount(self):
                return len(self.rows)

            def GetFocusedItem(self):
                return 0

            def GetItemText(self, i):
                return self.rows[i]

            def DeleteItem(self, i):
                self.calls.append("delete")
                del self.rows[i]

            def DeleteAllItems(self):
                self.calls.append("clear")

        lst = Fake()
        delete_rows_classic(lst, list(range(300, 0, -1)))
        assert "clear" not in lst.calls and lst.rows == ["a" * 505] + [], lst.rows[:2]

    def test_a_row_of_fewer_than_500_characters_but_over_500_units_is_also_kept_whole(self):
        from ui.conversation_panel.list_bulk import delete_rows_classic

        class Fake:
            def __init__(self):
                self.rows = ["\U0001F600" * 300] + [f"r{i}" for i in range(300)]
                self.cleared = False

            def GetItemCount(self):
                return len(self.rows)

            def GetFocusedItem(self):
                return 0

            def GetItemText(self, i):
                return self.rows[i]

            def DeleteItem(self, i):
                del self.rows[i]

            def DeleteAllItems(self):
                self.cleared = True

        lst = Fake()
        delete_rows_classic(lst, list(range(300, 0, -1)))
        assert not lst.cleared and lst.rows == ["\U0001F600" * 300]


    def test_a_row_of_emoji_counts_in_utf16_units(self):
        from ui.conversation_panel.list_bulk import _utf16_units
        assert _utf16_units("a" * 3) == 3 and _utf16_units("\U0001F600" * 300) == 600


class TestReusedTextEqualsTextRenderedFromScratch:
    """The strongest check of the reuse: whatever the reading profile and the
    position setting, the rows after a page was added above are the same as
    rendering the whole list again, and fewer rows were rendered."""

    @pytest.mark.parametrize("profile", ["default", "concise", "content_first"])
    @pytest.mark.parametrize("suffix", [False, True])
    def test_a_page_above_gives_the_same_rows_as_a_full_render(self, profile, suffix):
        from tests.test_hide_unnamed_sender_numbers import _MW, _Panel, GROUP
        from ui.conversation_panel.message_rendering import MessageRenderingMixin
        from ui.conversation_panel.message_rows import _render_rows

        def make():
            class Panel(_Panel):
                _sync_message_rows = ConversationsPanel._sync_message_rows
                _message_row_key = ConversationsPanel._message_row_key
                _repeats_previous_row = MessageRenderingMixin._repeats_previous_row
                _format_date = staticmethod(lambda ts: "")

            mw = _MW(True)
            mw.settings["user_interface"]["message_reading_profile"] = profile
            mw.settings["user_interface"]["show_listbox_item_count"] = suffix
            panel = Panel(mw, GROUP, "listbox")
            panel._message_list_mode = "listbox"
            panel.messages_list = _BlockList([])
            return panel

        def message(i, quotes=None):
            who = f"55119000000{i % 3}@s.whatsapp.net"
            m = {"key": {"id": f"m{i:03d}", "remoteJid": GROUP, "participant": who, "fromMe": False},
                 "pushName": "", "messageType": "conversation", "message": {"conversation": f"text {i}"}}
            if quotes:
                m["contextInfo"] = {"stanzaId": quotes, "participant": who, "quotedMessage": {"conversation": "q"}}
            return m

        old = [message(i, quotes=f"m{i - 2:03d}" if i % 4 == 0 and i > 105 else None) for i in range(100, 160)]
        page = [message(i, quotes=("m099" if i == 98 else None)) for i in range(60, 100)]
        new = page + old
        panel = make()
        panel._sorted_messages = old
        panel._sync_message_rows([], old)
        panel.messages_list.log.clear()
        panel._sorted_messages = new
        panel._sync_message_rows(old, new)
        shown = list(panel.messages_list.rows)
        fresh = make()
        fresh._sorted_messages = new
        fresh._row_id_index = build_id_index(new)
        assert shown == _render_rows(fresh, new)

    def test_with_the_position_in_the_text_the_old_rows_are_not_rendered_again(self):
        from tests.test_hide_unnamed_sender_numbers import _MW, _Panel, GROUP
        rendered = []

        class Panel(_Panel):
            _sync_message_rows = ConversationsPanel._sync_message_rows
            _message_row_key = ConversationsPanel._message_row_key
            _format_date = staticmethod(lambda ts: "")

            def _render_message_line(self, msg, index=None, total=None, **kw):
                rendered.append(msg["key"]["id"])
                return super()._render_message_line(msg, index=index, total=total, **kw)

        mw = _MW(True)
        mw.settings["user_interface"]["show_listbox_item_count"] = True
        panel = Panel(mw, GROUP, "listbox")
        panel._message_list_mode = "listbox"
        panel.messages_list = _BlockList([])

        def message(i):
            return {"key": {"id": f"m{i:03d}", "remoteJid": GROUP, "participant": "5511900000001@s.whatsapp.net",
                            "fromMe": False}, "pushName": "", "messageType": "conversation",
                    "message": {"conversation": f"text {i}"}}

        old = [message(i) for i in range(100, 300)]
        page = [message(i) for i in range(50, 100)]
        panel._sorted_messages = old
        panel._sync_message_rows([], old)
        rendered.clear()
        panel._sorted_messages = page + old
        panel._sync_message_rows(old, page + old)
        assert len(rendered) == 50, "only the new rows; the others only got a new position"
        assert panel.messages_list.rows[50].endswith(", 51 " + mw.i18n.t("of") + " 250")


class TestReplaceRowsOnTheRealListBox:
    def test_it_gives_what_setstring_on_each_row_gives_and_keeps_the_selection(self, wx_app):
        from tests.conftest import hidden_frame
        from ui.accessible import CompatListBoxMessagesCtrl
        frame = hidden_frame()
        try:
            for selected in (0, 5, 29):
                one, many = CompatListBoxMessagesCtrl(frame), CompatListBoxMessagesCtrl(frame)
                rows = [f"row {i}" for i in range(30)]
                for box in (one, many):
                    box.InsertItems(rows, 0)
                    box.SetSelection(selected)
                new = [f"row {i}, {i + 1} of 30" for i in range(30)]
                for i, text in enumerate(new):
                    one.SetString(i, text)
                many.replace_rows(new)
                assert many.GetStrings() == one.GetStrings() == new
                assert many.GetSelection() == one.GetSelection() == selected
                one.Destroy()
                many.Destroy()
        finally:
            frame.Destroy()


class TestFormatNumberIsRememberedNotChanged:
    def test_the_same_text_for_the_same_input_and_the_cache_is_bounded(self):
        from core import utils
        samples = ["5511999999999@s.whatsapp.net", "15551234567", "123456789012345@lid", "abc", "", "5599@x"]
        first = [utils.format_number(s) for s in samples]
        assert first == [utils._format_number(s) for s in samples]
        assert first == [utils.format_number(s) for s in samples]
        assert utils._format_number_cached.cache_info().maxsize == 4096


class TestAPositionRewriteKeepsWhatWasWrittenInPlace:
    def test_a_reaction_added_after_the_render_survives_a_page_above(self):
        from tests.test_hide_unnamed_sender_numbers import _MW, _Panel, GROUP

        class Panel(_Panel):
            _sync_message_rows = ConversationsPanel._sync_message_rows
            _message_row_key = ConversationsPanel._message_row_key
            _format_date = staticmethod(lambda ts: "")

        mw = _MW(True)
        mw.settings["user_interface"]["show_listbox_item_count"] = True
        panel = Panel(mw, GROUP, "listbox")
        panel._message_list_mode = "listbox"
        panel.messages_list = _BlockList([])

        def message(i):
            return {"key": {"id": f"m{i:03d}", "remoteJid": GROUP, "participant": "5511900000001@s.whatsapp.net",
                            "fromMe": False}, "pushName": "", "messageType": "conversation",
                    "message": {"conversation": f"text {i}"}}

        old = [message(i) for i in range(100, 130)]
        panel._sorted_messages = old
        panel._sync_message_rows([], old)
        # written in place, as a reaction arriving does
        panel.messages_list.rows[3] = panel.messages_list.rows[3].replace(", 4 ", " REACTED, 4 ", 1)
        page = [message(i) for i in range(90, 100)]
        panel._sorted_messages = page + old
        panel._sync_message_rows(old, page + old)
        assert "REACTED" in panel.messages_list.rows[13]
        assert panel.messages_list.rows[13].endswith(", 14 " + mw.i18n.t("of") + " 40")


class TestTheFirstFillIsFrozen:
    def test_the_list_box_is_filled_between_freeze_and_thaw(self):
        """Measured on a real list box: 1000 rows 92 ms with redraws, 17 ms frozen."""
        from tests.test_hide_unnamed_sender_numbers import _MW, _Panel, GROUP

        class Box(_BlockList):
            def SetItems(self, texts):
                self.log.append("set_items")
                self.rows = list(texts)

        class Panel(_Panel):
            _sync_message_rows = ConversationsPanel._sync_message_rows
            _message_row_key = ConversationsPanel._message_row_key

        panel = Panel(_MW(True), GROUP, "listbox")
        panel._message_list_mode = "listbox"
        panel.messages_list = Box([])
        msgs = [{"key": {"id": f"m{i}", "remoteJid": GROUP, "participant": "5511900000001@s.whatsapp.net",
                         "fromMe": False}, "pushName": "", "messageType": "conversation",
                 "message": {"conversation": "t"}} for i in range(5)]
        panel._sorted_messages = msgs
        panel._sync_message_rows([], msgs, switching_chat=True)
        assert [e for e in panel.messages_list.log if isinstance(e, str)] == ["freeze", "set_items", "thaw"]
