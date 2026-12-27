"""The drawn parts of the WhatsApp-style layout, without wx: what a row and a
bubble say, their colours, wrapping and scrolling (client/ui/wa_views/)."""
import datetime
from types import SimpleNamespace

import pytest

from tests.test_theme import contrast
from ui.wa_views import bubble_layout as bl
from ui.wa_views import colours, message_content, row_data

ANA = "5511900000001@s.whatsapp.net"


# ── Colours ──────────────────────────────────────────────────────────────────

@pytest.mark.parametrize("c", [colours.DARK, colours.LIGHT], ids=["dark", "light"])
class TestContrast:
    def test_text(self, c):
        for text, background in [
                (c.text, c.panel), (c.secondary, c.panel), (c.text, c.hover), (c.secondary, c.hover),
                (c.secondary, c.rail), (c.accent_text, c.panel), (c.accent_text, c.hover),
                (c.missed, c.panel), (c.missed, c.hover), (c.badge_text, c.accent),
                (c.selected_text, c.selected), (c.selected_secondary, c.selected),
                (c.out_text, c.out_bubble), (c.out_meta, c.out_bubble),
                (c.in_text, c.in_bubble), (c.in_meta, c.in_bubble), (c.pill_text, c.pill)]:
            assert contrast(text, background) >= 4.5, (text, background)

    def test_names_in_a_group_and_initials(self, c):
        for colour in colours.SENDER_COLOURS[c.dark]:
            assert contrast(colour, c.in_bubble) >= 4.5, colour
        for colour in colours.AVATAR_COLOURS:
            assert contrast("#FFFFFF", colour) >= 4.5, colour

    def test_ticks_and_rings(self, c):
        for ink, background in [(c.read, c.out_bubble), (c.failed, c.out_bubble), (c.read, c.panel),
                                (c.accent, c.panel), (c.accent, c.selected), (c.accent, c.chat),
                                (c.accent, c.rail)]:
            assert contrast(ink, background) >= 3, (ink, background)


def test_windows_colours_are_only_used_in_windows_pairs():
    c = colours.system_colours("W", "WT", "F", "FT", "H", "HT")
    assert {(c.text, c.panel), (c.secondary, c.panel), (c.in_text, c.in_bubble),
            (c.in_meta, c.in_bubble), (c.pill_text, c.pill), (c.badge_text, c.accent)[::-1]} == {("WT", "W")}
    assert (c.out_text, c.out_bubble) == (c.read, c.out_bubble) == ("FT", "F")
    assert (c.selected_text, c.selected) == (c.selected_secondary, c.selected) == ("HT", "H")
    assert c.outline == "WT" and colours.sender_colour("Ana", None) is None


# ── Rows ─────────────────────────────────────────────────────────────────────

class _I18n:
    @staticmethod
    def t(key):
        return {"time_fmt": "%H:%M", "date_fmt": "%d.%m.%Y"}.get(key, key)


@pytest.fixture(autouse=True)
def windows_formats(monkeypatch):
    """A short date with spaces in it, as Windows has it in Czech."""
    monkeypatch.setattr(row_data, "get_time_format", lambda fallback: "%H:%M")
    monkeypatch.setattr(row_data, "get_date_format", lambda fallback: "%d. %m. %Y")


def test_initials():
    assert row_data.initials("Ana Silva") == "AS"
    assert row_data.initials("~Walker") == "W"
    assert row_data.initials("") == row_data.initials("👍") == ""
    assert row_data.initials("e\u0301lise") == "É"        # an accent of its own is not a letter
    assert row_data.initials("\u0939\u093f\u0928\u094d\u0926\u0940") == "\u0939"     # one Hindi word


def test_row_time_follows_windows():
    moment = datetime.datetime(2026, 11, 16, 20, 13)
    seconds = moment.timestamp()
    assert row_data.row_time(seconds, _I18n, today=moment.date()) == "20:13"
    assert row_data.row_time(seconds, _I18n, today=datetime.date(2026, 11, 17)) == "16. 11. 2026"
    assert row_data.row_time(0, _I18n) == row_data.row_time(10 ** 20, _I18n) == ""


def test_seconds_of():
    assert row_data.seconds_of({"messageTimestamp": "1700000000"}) == 1700000000
    assert row_data.seconds_of({"messageTimestamp": 1700000000000}) == 1700000000
    assert row_data.seconds_of({"messageTimestamp": "x"}) == row_data.seconds_of(None) == 0


class _Window:
    """What a chat row reads of the main window."""
    i18n = _I18n
    settings = {}

    def __init__(self, preview="Hi 20:13", pieces=None, presence="", states=()):
        self._preview, self._pieces, self._presence, self._states = preview, pieces or {}, presence, states
        self.asked = 0
        self.conversations_panel = SimpleNamespace(_receipts_are_meaningless=lambda jid: False)

    def _last_msg_preview(self, chat, pieces=None):
        self.asked += 1
        pieces.update(self._pieces)
        return self._preview

    def _normalize_jid(self, jid):
        return jid.replace("@c.us", "@s.whatsapp.net")

    def _presence_label_for_chat(self, jid, group, resolve_missing):
        return self._presence

    def is_chat_pinned(self, jid):
        return "pinned" in self._states

    def is_chat_muted(self, jid):
        return "muted" in self._states

    def is_contact_blocked(self, jid):
        return "blocked" in self._states


def _sent(**fields):
    return {"key": {"id": "A", "fromMe": True}, "messageTimestamp": 0, **fields}


class TestChatRow:
    def test_the_parts_of_the_last_message(self):
        window = _Window(pieces={"text": "Me: hi\nthere", "message": _sent(status="READ")})
        row = row_data.chat_row(window, SimpleNamespace(), {
            "remoteJid": ANA, "unreadCount": 2, "messages": {"messages": {"records": [{}]}}}, "Ana")
        assert (row.title, row.subtitle, row.stage, row.unread) == ("Ana", "Me: hi there", "read", 2)

    @pytest.mark.parametrize("fields,stage", [
        ({"_local_pending": True}, "pending"), ({"_send_failed": True}, "failed"),
        ({"_send_unconfirmed": True}, "unconfirmed"), ({"status": -1}, "failed"),
        ({"status": "SERVER_ACK"}, "sent"), ({"status": "DELIVERY_ACK"}, "delivered"), ({}, "")])
    def test_the_real_state_of_a_sent_message(self, fields, stage):
        window = _Window(pieces={"text": "x", "message": _sent(**fields)})
        assert row_data.chat_row(window, None, {"remoteJid": ANA}, "Ana").stage == stage

    def test_a_reaction_is_shown_as_the_native_row_says_it(self):
        row = row_data.chat_row(_Window(preview="Reacted 👍 to hi 20:13"), None, {"remoteJid": ANA}, "Ana")
        assert row.subtitle == "Reacted 👍 to hi 20:13" and row.stage == row.time == ""

    def test_a_chat_without_messages_shows_nothing_old(self):
        assert row_data.chat_row(_Window(preview=""), None, {"remoteJid": ANA}, "Ana").subtitle == ""

    def test_typing_is_shown_before_the_message(self):
        window = _Window(pieces={"text": "hi"}, presence="typing…")
        assert row_data.chat_row(window, None, {"remoteJid": ANA}, "Ana").subtitle == "typing… · hi"

    def test_every_state_said_in_the_native_row_is_drawn(self):
        window = _Window(states=("pinned", "muted", "blocked"))
        panel = _chat_panel([{"remoteJid": ANA}], ["Ana"], 1)
        panel._search_archived_jids, panel.selected_chats = {ANA}, {ANA}
        row = row_data.ChatRows(window, panel)(0, "Ana")
        assert row.marks == ("archived", "pinned", "muted", "blocked") and row.chosen

    def test_every_mark_has_its_icon(self):
        from ui.wa_views.drawing import MARK_GLYPHS
        assert set(MARK_GLYPHS) == set(row_data.MARKS)


def _chat_panel(chats, names, rows):
    return SimpleNamespace(chats_list=chats, chat_names=names,
                           conversations_list=SimpleNamespace(GetItemCount=lambda: rows))


def test_a_row_is_read_again_only_when_its_native_text_changes():
    window = _Window()
    rows = row_data.ChatRows(window, _chat_panel([{"remoteJid": ANA}], ["Ana"], 1))
    rows(0, "Ana Hi 20:13")
    rows(0, "Ana Hi 20:13")
    assert window.asked == 1
    rows(0, "Ana Bye 20:14")
    assert window.asked == 2


def test_a_mark_the_native_text_does_not_have_is_followed():
    """The archived and locked lists say nothing of a muted chat."""
    window = _Window()
    rows = row_data.ChatRows(window, _chat_panel([{"remoteJid": ANA}], ["Ana"], 1), typing=False)
    assert rows(0, "Ana Hi 20:13").marks == ()
    window._states = ("muted",)
    assert rows(0, "Ana Hi 20:13").marks == ("muted",)


def test_typing_only_shows_where_the_native_row_says_it():
    window = _Window(presence="typing…", pieces={"text": "hi"})
    panel = _chat_panel([{"remoteJid": ANA}], ["Ana"], 1)
    assert row_data.ChatRows(window, panel)(0, "Ana").subtitle == "typing… · hi"
    assert row_data.ChatRows(window, panel, typing=False)(0, "Ana").subtitle == "hi"


def test_no_ticks_when_the_chat_list_says_no_delivery_status():
    """The native text does not change with them, so they would stay old."""
    window = _Window(pieces={"text": "hi", "message": _sent(_local_pending=True)})
    assert row_data.chat_row(window, None, {"remoteJid": ANA}, "Ana").stage == "pending"
    window.settings = {"user_interface": {"show_delivery_status_in_chat_list": False}}
    assert row_data.chat_row(window, None, {"remoteJid": ANA}, "Ana").stage == ""


def test_a_placeholder_is_text_only():
    rows = row_data.ChatRows(_Window(), _chat_panel([], [], 1))
    assert rows(0, "No conversations") == row_data.Row(caption="No conversations")


def test_a_row_that_cannot_be_read_shows_the_native_text():
    def broken(index, text):
        raise KeyError("x")
    assert row_data.safe_row(broken, 0, "Ana Hi") == row_data.Row(title="Ana Hi")


def test_status_rows():
    panel = SimpleNamespace(
        main_window=SimpleNamespace(i18n=_I18n, my_jid="me@s.whatsapp.net"),
        _status_row_contact={0: -1, 1: -1, 2: -1, 3: 0}, _status_row_unsent={1: "p"},
        _status_contacts=[{"name": "Bo: b", "jid": ANA, "statuses": [{}], "viewed_all": False}])
    rows = row_data.StatusRows(panel)
    mine = rows(0, "My status: tap to add")
    assert (mine.mine, mine.title, mine.subtitle, mine.jid) == (
        True, "My status", "tap to add", "me@s.whatsapp.net")
    assert rows(1, "Not sent: photo") == row_data.Row(title="Not sent: photo")
    assert rows(2, "— Recent updates —").caption == "Recent updates"
    row = rows(3, "Bo: b: photo, status 1 of 2")
    assert (row.title, row.subtitle, row.ring) == ("Bo: b", "photo, status 1 of 2", "unseen")
    assert rows(9, "Loading").caption == "Loading"


def test_call_rows(monkeypatch):
    import calls_panel
    monkeypatch.setattr(calls_panel, "call_row_parts", lambda panel, entry: ("A: b", "Missed call", "w", 0))
    panel = SimpleNamespace(main_window=SimpleNamespace(i18n=_I18n), _rows={"all": [{"jid": "1@g.us", "msg": {}}]},
                            _lists={"all": SimpleNamespace(GetItemCount=lambda: 1)})
    row = row_data.CallRows(panel, "all")(0, "A: b: Missed call, w")
    assert (row.title, row.subtitle, row.group, row.call) == ("A: b", "Missed call", True, True)
    panel._rows["all"] = []
    assert row_data.CallRows(panel, "all")(0, "No calls.").caption == "No calls."


def test_the_badges_count_what_the_title_and_the_archived_entry_count():
    window = SimpleNamespace(_title_unread_count=3, get_archived_unread_count=lambda: 120)
    assert [row_data.nav_badge(window, key) for key in ("conversations", "archived", "calls")] == [3, 120, 0]
    assert row_data.badge_text(99) == "99" and row_data.badge_text(120) == "99+"
    assert row_data.nav_badge(SimpleNamespace(), "conversations") == 0


def test_active_nav_key_follows_the_shown_panel():
    assert row_data.active_nav_key(lambda a: a == "calls_panel") == "calls"
    assert row_data.active_nav_key(lambda a: False) == "conversations"


# ── Bubbles: what they say ───────────────────────────────────────────────────

class TestContent:
    PARTS = {"body": "Hello", "sender": "Ana", "time": "16/11/2026 20:13", "status": "Failed"}

    def content(self, kind="in", stage="", group=True, **parts):
        return message_content.content_from_parts({**self.PARTS, **parts}, kind, stage, group)

    def test_the_sender_only_shows_in_a_group_and_when_the_row_says_it(self):
        assert self.content().sender == "Ana"
        assert self.content(group=False).sender == self.content(kind="out").sender == ""
        assert self.content(hide_sender=True).sender == ""

    def test_everything_the_row_says_is_there(self):
        content = self.content(
            replying_to="Replying to Bo", quoted_text="how?", pinned="📌 Pinned", forwarded_suffix="Forwarded",
            comments="2 comments", label="Label: work", upload=", 40%", edited="Edited",
            starred_suffix="Starred", reaction_counts={"👍": 2, "❤": 1})
        assert content.quote == "Replying to Bo\nhow?"
        assert content.lead == "📌 Pinned · Forwarded"
        assert content.notes == "2 comments · Label: work · 40%"
        assert content.meta == "Edited · ★ · 16/11/2026 20:13"
        assert content.reactions == "👍 2 ❤"

    def test_a_send_that_went_wrong_says_so_in_words(self):
        assert self.content(kind="out", stage="failed").meta.endswith("Failed")
        assert "Failed" not in self.content(kind="out", stage="sent").meta
        assert self.content(kind="in", stage="played").stage == ""


def _panel(messages, rows, typing=False):
    lst = SimpleNamespace(GetItemCount=lambda: rows)
    return SimpleNamespace(
        _sorted_messages=messages, messages_list=lst, _typing_row_list=lst if typing else None,
        _is_separator=lambda m: m.get("_type") == "unread_separator", _is_system_event=lambda m: False,
        _render_message_line=lambda m, index, standalone: "5 unread", _receipts_are_meaningless=lambda j: False)


def test_the_typing_row_does_not_turn_the_messages_into_notices():
    first = {"key": {"id": "1"}}
    panel = _panel([first], 2, typing=True)
    assert message_content.message_at(panel, 0) is first
    assert message_content.message_at(panel, 1) is None
    assert message_content.row_content(panel, 1, "Ana is typing...") == bl.Content("pill", body="Ana is typing...")


def test_while_the_list_changes_the_native_text_is_shown():
    assert message_content.message_at(_panel([{}, {}], 1), 0) is None


def test_a_separator_and_a_message_that_fails():
    panel = _panel([{"_type": "unread_separator"}, {"key": {"id": "1"}}], 2)
    assert message_content.row_content(panel, 0, "cut").body == "5 unread"
    assert message_content.row_content(panel, 1, "native") == bl.Content("pill", body="native")


# ── Wrapping ─────────────────────────────────────────────────────────────────

def test_wrap_text():
    assert bl.wrap_text("aa bb cc", 5, len) == ["aa bb", "cc"]
    assert bl.wrap_text("abcdefgh", 3, len) == ["abc", "def", "gh"]
    assert bl.wrap_text("a\r\nb\n\nc", 9, len) == ["a", "b", "", "c"]
    assert bl.wrap_text("", 5, len) == [""]
    assert bl.wrap_text("go abcdefgh to", 4, len) == ["go", "abcd", "efgh", "to"]
    assert bl.wrap_text("x" * 450, 100, len) == ["x" * 100] * 4 + ["x" * 50]


def test_a_long_unbroken_text_is_not_measured_over_and_over():
    """4,000 characters took close to a second, on the window's thread."""
    measured = []

    def measure(text):
        measured.append(len(text))
        return len(text)
    lines = bl.wrap_text("x" * 4000, 60, measure)
    assert "".join(lines) == "x" * 4000 and max(map(len, lines)) == 60
    assert sum(measured) < 4000 * 40 and max(measured) <= 200


@pytest.mark.parametrize("text,cut,place", [
    ("ae\u0301b", 2, 1), ("a👍🏽b", 2, 1), ("a👩\u200d💻b", 2, 1), ("a👩\u200d💻b", 3, 1),
    ("🇧🇷🇵🇹", 1, 1), ("🇧🇷🇵🇹", 3, 2), ("🇧🇷🇵🇹", 2, 2), ("abc", 2, 2), ("abc", 3, 3)])
def test_a_character_of_several_parts_is_not_cut(text, cut, place):
    assert bl.safe_cut(text, cut) == place


def test_direction():
    assert bl.reads_right_to_left("123 مرحبا hi") and bl.reads_right_to_left("שלום")
    assert not bl.reads_right_to_left("hi مرحبا") and not bl.reads_right_to_left("123")


# ── One bubble ───────────────────────────────────────────────────────────────

MEASURE = {name: lambda text: 6 * len(text) for name in ("body", "meta", "sender")}
LINE = {"body": 18, "meta": 14, "sender": 16}


def layout(**fields):
    return bl.layout_bubble(bl.Content(**{"kind": "out", "body": "hi", "meta": "20:13", **fields}), 600, MEASURE, LINE)


def test_the_time_never_covers_the_last_line():
    limit = min(int(600 * 0.72), 720) - 16
    for body in ("hi", "word " * 30, "x" * 200, "a\n" + "b" * 60, "\n".join("c" * n for n in range(60, 70))):
        for stage in ("", "read"):
            bubble = layout(body=body, stage=stage)
            _what, lines, top = bubble.blocks[-1]
            meta = 30 + bl.tick_space(stage, 14)
            last_line_bottom = top + 18 * len(lines)
            free = bubble.width - 16 - 6 * len(lines[-1])
            assert free >= meta or bubble.height - 7 - 14 >= last_line_bottom - 1, body
            assert bubble.width - 16 <= limit


@pytest.mark.parametrize("width", [160, 330, 430])
def test_a_long_state_never_makes_a_bubble_wider_than_the_view(width):
    """With a large font, one's own text started left of the window."""
    wide = {name: lambda text: 14 * len(text) for name in MEASURE}
    content = bl.Content("out", body="hello there", meta="Editada · ★ · 20:13 · Envio não confirmado", stage="unconfirmed")
    bubble = bl.layout_bubble(content, width, wide, LINE)
    assert bubble.width <= width - 5 * 4 - 5 * 4
    assert "".join(bubble.meta).replace(" ", "") == content.meta.replace(" ", "")
    _what, lines, top = bubble.blocks[-1]
    assert bubble.height - len(bubble.meta) * 14 - 4 >= top + 18 * len(lines) - 1


def test_endless_marks_on_one_letter_are_cut():
    assert bl.tame("a" + "\u0301" * 5000 + "b") == "a" + "\u0301" * bl.MAX_MARKS + "b"
    for text in ("plain", "e\u0301", "\U0001F468\u200d\U0001F469\u200d\U0001F467",
                 "\U0001F3F4\U000E0067\U000E0062\U000E0065\U000E006E\U000E0067\U000E007F"):
        assert bl.tame(text) == text


def test_the_content_of_a_bubble_is_tame():
    panel = SimpleNamespace(_sorted_messages=[])
    assert len(message_content.row_content(panel, 0, "a" + "\u0301" * 5000).body) == 1 + bl.MAX_MARKS


@pytest.mark.parametrize("top,expected", [
    (0, range(0, 6)), (-1000, range(100, 106)), (60, range(0, 0)), (45, range(0, 1)), (-99_999, range(1000, 1000))])
def test_only_the_lines_on_screen_are_drawn(top, expected):
    assert list(bl.lines_in_view(1000, top, 10, 50)) == list(expected)


def test_the_time_goes_below_a_text_that_reads_from_the_right():
    assert layout(body="שלום").height == layout(body="hi").height + 14


def test_blocks_do_not_overlap():
    bubble = layout(kind="in", lead="Forwarded", sender="Ana", quote="Replying\nquoted", body="one\ntwo",
                    notes="2 comments", reactions="👍")
    font = bl.FONT_OF
    for (what, lines, top), (_next, _lines, below) in zip(bubble.blocks, bubble.blocks[1:]):
        assert top + len(lines) * LINE[font[what]] <= below
    assert [what for what, *_rest in bubble.blocks] == ["lead", "sender", "quote", "body", "notes"]
    assert bubble.total > bubble.height


def test_a_notice_is_as_wide_as_its_text():
    bubble = layout(kind="pill", body="Today", meta="")
    assert bubble.width == 30 + 24 and bubble.blocks[0][0] == "pill"


# ── Scrolling ────────────────────────────────────────────────────────────────

def scroller(heights, view=100):
    asked = []

    def height_of(index):
        asked.append(index)
        return heights[index]
    s = bl.RowScroller(height_of)
    s.reset(len(heights))
    s.view = view
    s.asked = asked
    return s


class TestRowScroller:
    def test_only_the_rows_on_screen_are_measured(self):
        s = scroller([20] * 10_000)
        s.to_bottom()
        s.rows()
        assert min(s.asked) >= 9_993 and s.at_bottom()

    def test_the_ends_stop_the_view(self):
        s = scroller([30] * 10)
        s.scroll(-50)
        assert s.rows()[0][:2] == (0, 0)
        s.scroll(10_000)
        assert s.rows()[-1] == (9, 70, 30) and s.at_bottom()

    def test_few_rows_start_at_the_top(self):
        s = scroller([20, 20])
        s.to_bottom()
        assert s.rows() == [(0, 0, 20), (1, 20, 20)] and s.thumb() == (0.0, 1.0)

    def test_showing_a_row_moves_as_little_as_possible(self):
        s = scroller([30] * 20)
        s.show(1)
        assert s.rows()[0][:2] == (0, 0)            # it was in view already
        s.show(5)
        assert (5, 70, 30) in s.rows()
        s.show(4)
        assert (5, 70, 30) in s.rows()
        s.show(0)
        assert s.rows()[0][:2] == (0, 0)

    def test_a_row_taller_than_the_view_shows_its_start(self):
        heights = [30] * 5 + [500] + [30] * 5
        s = scroller(heights)
        s.to_bottom()
        s.show(5)
        assert s.rows() == [(5, 0, 500)]
        s.scroll(400)
        assert s.rows()[0] == (5, -400, 500)        # and its end can be reached

    def test_a_shown_row_covers_where_the_native_list_has_it(self):
        s = scroller([20] * 40)
        s.show(20, over=50)
        y = dict((i, y) for i, y, _h in s.rows())[20]
        assert y <= 50 <= y + 20

    def test_the_reading_position_survives_changes_elsewhere(self):
        heights = [30] * 20
        s = scroller(heights)
        s.scroll(200)
        before = s.rows()
        heights.append(30)
        s.inserted(20)
        assert s.rows() == before                   # one arrived below
        heights.insert(0, 90)
        s.inserted(0)
        assert [(i - 1, y, h) for i, y, h in s.rows()] == before    # older ones above
        del heights[0]
        s.deleted(0)
        assert s.rows() == before

    def test_deleting_everything(self):
        s = scroller([30])
        s.deleted(0)
        assert s.rows() == [] and s.at_bottom() and s.thumb() == (0.0, 1.0)

    def test_the_thumb_reaches_both_ends(self):
        s = scroller([30, 200, 10, 90, 40, 70])
        assert s.thumb()[0] == 0
        s.to_bottom()
        start, length = s.thumb()
        assert start + length == pytest.approx(1) and 0 < length < 1


class TestTheViewFollowsBlocksOfRows:
    """The list box writes a page of rows in one call. The bubbles over it have
    to hear about them, or they stay on other messages than the one read."""

    class _Box:
        def __init__(self, n):
            self.rows = [f"r{i}" for i in range(n)]

        def GetItemCount(self):
            return len(self.rows)

        def Append(self, entry):
            self.rows.append(entry[0])

        def InsertItem(self, index, text):
            self.rows.insert(index, text)

        def DeleteItem(self, index):
            del self.rows[index]

        def DeleteAllItems(self):
            self.rows = []

        def SetItems(self, texts):
            self.rows = list(texts)

        def insert_rows(self, pos, texts, quiet=False):
            self.rows[pos:pos] = texts

        def delete_rows(self, rows):
            self.SetItems([t for i, t in enumerate(self.rows) if i not in set(rows)])

        def replace_rows(self, texts):
            self.SetItems(texts)

    def _followed(self, n=100, at=600):
        from ui.wa_views.messages import follow_list
        box, heights = self._Box(n), [20] * 2000
        s = scroller(heights)
        s.reset(n)
        s.scroll(at)
        cleared, changed = [], []
        follow_list(box, s.inserted, s.deleted, lambda: cleared.append(1), lambda: changed.append(1))
        return box, s, cleared, changed

    def _top(self, box, s):
        return box.rows[s.rows()[0][0]]

    def test_a_page_above_leaves_the_same_messages_on_screen(self):
        box, s, cleared, changed = self._followed()
        assert self._top(box, s) == "r30"
        box.insert_rows(0, [f"o{i}" for i in range(400)], quiet=True)
        assert s.count == 500 and self._top(box, s) == "r30"
        assert changed and not cleared

    def test_rows_deleted_above_leave_the_same_messages_on_screen(self):
        box, s, cleared, _changed = self._followed()
        box.delete_rows([99, 12, 11, 3])
        assert s.count == 96 and self._top(box, s) == "r30"
        assert not cleared, "SetItems inside the block is not another chat"

    def test_new_texts_for_the_same_rows_move_nothing(self):
        box, s, cleared, changed = self._followed()
        box.replace_rows([t + "!" for t in box.rows])
        assert self._top(box, s) == "r30!" and changed and not cleared

    def test_another_number_of_rows_starts_over(self):
        box, _s, cleared, _changed = self._followed()
        box.replace_rows(["only"])
        assert cleared
        box.SetItems(["another", "chat"])       # outside a block, as before
        assert len(cleared) == 2
