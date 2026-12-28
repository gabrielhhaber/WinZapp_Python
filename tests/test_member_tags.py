"""Member tags in the group information window: the rules, the two requests,
the participants' rows and the change of one's own tag. No window is built: the
mixin's methods run on a plain stand-in."""
from types import SimpleNamespace as NS

import pytest
import requests

from core import member_tags as rules
from main_window import member_tags as requests_of
from tests.locales import registered_locale_codes
from tests.mnemonics import load_strings
from ui.dialogs import member_tags_tab as tab
from ui.dialogs.conversation_data_dialog import ConversationDataDialog

GROUP = "120363000000000000@g.us"
LID, PHONE = "100000000000001@lid", "5511999990000@s.whatsapp.net"
ANSWER = {"mine": "Host", "tags": [
    {"id": LID, "phone": "5511999990000@c.us", "tag": " Coach "},
    {"id": "100000000000002@lid", "phone": "", "tag": "Player"},
    {"id": "100000000000003@lid", "phone": "", "tag": "  "}, "noise", {"tag": 3}]}


# ── The rules ───────────────────────────────────────────────────────────────

def test_a_member_is_found_by_either_address():
    tags = rules.tags_by_address(ANSWER)
    assert rules.tag_of(tags, LID, {}) == rules.tag_of(tags, PHONE, {}) == "Coach"
    assert rules.tag_of(tags, "5511999990000@c.us", {}) == "Coach"
    assert rules.tag_of(tags, "100000000000003@lid", {}) == ""
    # A participant told by a @lid the answer did not have, whose number it had.
    other = "100000000000009@lid"
    assert rules.tag_of(tags, other, {}) == ""
    assert rules.tag_of(tags, other, {other: PHONE}) == "Coach"


@pytest.mark.parametrize("answer", [None, {}, {"tags": None}, [], "x"])
def test_an_answer_without_tags_is_no_tags(answer):
    assert rules.tags_by_address(answer) == {}


def test_what_is_typed_is_sent_as_one_clean_line():
    assert rules.typed_tag("  Team \n lead ") == "Team lead"
    assert rules.typed_tag("Jose\u0301") == "Jos\u00e9"      # one letter, as WhatsApp wants
    assert rules.typed_tag(None) == ""


def test_ones_own_new_tag_replaces_the_old_under_both_addresses():
    tags = rules.tags_by_address(ANSWER)
    for jid in (LID, PHONE):
        known = {LID: PHONE}
        assert rules.tag_of(rules.with_tag(tags, LID, "New", known), jid, known) == "New"
        assert rules.tag_of(rules.with_tag(tags, LID, "", known), jid, known) == ""
    assert rules.tags_by_address(ANSWER) == tags      # the answer itself is not changed


def test_each_outcome_has_words():
    assert [rules.outcome_key(*pair) for pair in (("a", "a"), ("a", "b"), ("a", ""), ("", ""))] == [
        "member_tag_unchanged", "member_tag_saved", "member_tag_removed", "member_tag_unchanged"]
    strings = load_strings("en-US")
    for reason in ("invalid_tag", "not_in_group", "unconfirmed", "failed", "group_unavailable", ""):
        assert strings[rules.failure_key(reason)]


@pytest.mark.parametrize("code", registered_locale_codes())
def test_every_locale_keeps_the_placeholder(code):
    assert "{tag}" in load_strings(code)["member_tag_clause"]


# ── The requests ────────────────────────────────────────────────────────────

OWNER = NS(wpp_server="http://127.0.0.1", wpp_port=1, token="s:t")


def answering(status, body):
    calls = []

    def call(url, **more):
        calls.append((url, more))
        if isinstance(body, Exception):
            raise body
        return NS(status_code=status, json=lambda: body)
    return call, calls


def test_the_tags_are_read_from_their_route(monkeypatch):
    call, calls = answering(200, {"response": ANSWER})
    monkeypatch.setattr(requests_of, "api_get", call)
    assert requests_of.fetch_member_tags(OWNER, GROUP) == ANSWER
    url, more = calls[0]
    assert url.endswith(f"/api/s:t/member-tags/{GROUP}")
    assert more["timeout"] == requests_of.READ_TIMEOUT


@pytest.mark.parametrize("status,body", [
    (404, {}), (503, {"code": "unavailable"}), (200, {"response": []}), (200, None),
    (200, requests.exceptions.ReadTimeout())])
def test_an_unknown_answer_is_none(monkeypatch, status, body):
    monkeypatch.setattr(requests_of, "api_get", answering(status, body)[0])
    assert requests_of.fetch_member_tags(OWNER, GROUP) is None


@pytest.mark.parametrize("status,body,expected", [
    (200, {}, ""),
    (400, {"code": "invalid_tag"}, "invalid_tag"),
    (504, {"code": "unconfirmed"}, "unconfirmed"),
    (404, {}, "failed"), (500, None, "failed"),
    (0, requests.exceptions.ConnectTimeout(), "failed"),
    # The request left: it may have been done, so it is not told as a failure.
    (0, requests.exceptions.ReadTimeout(), "unconfirmed")])
def test_the_change_says_why_it_failed(monkeypatch, status, body, expected):
    call, calls = answering(status, body)
    monkeypatch.setattr(requests_of, "api_post", call)
    assert requests_of.change_member_tag(OWNER, GROUP, "Coach") == expected
    assert len(calls) == 1 and calls[0][1]["json"] == {"tag": "Coach"}
    assert calls[0][0].endswith(f"/member-tags/{GROUP}/mine")


# ── The window ──────────────────────────────────────────────────────────────

class Button:
    def __init__(self):
        self.shown = False

    def Show(self, shown=True):
        self.shown = shown

    def IsShown(self):
        return self.shown

    def GetParent(self):
        return NS(Layout=lambda: None)


class Window(tab.MemberTagsMixin):
    """What the mixin uses of ConversationDataDialog."""
    _participant_row = ConversationDataDialog._participant_row

    def __init__(self, typed=()):
        self.said, self.errors, self.refreshed, self.prompts = [], [], 0, []
        self._i18n = NS(t=lambda key: "tag: {tag}" if key == "member_tag_clause" else key)
        self._mw = NS(output=lambda text, interrupt=False: self.said.append(text), _lid_to_phone={},
                      _resolve_jid_name=lambda jid, resolve_missing: "Ana")
        self._jid, self._closed = GROUP, NS(is_set=lambda: False)
        self._participant_raw_jids, self._participant_is_own = ["100000000000002@lid", LID], [False, True]
        self._participant_jids = ["100000000000002@lid", PHONE]       # resolved, as the window keeps them
        self._member_tag_btn, self._typed = Button(), list(typed)
        self._keep_member_tags(ANSWER)

    def _ask_member_tag(self, text):
        self.prompts.append(text)
        return self._typed.pop(0)

    def _refresh_participant_rows(self):
        self.refreshed += 1

    def _show_group_action_error(self, message):
        self.errors.append(message)


@pytest.fixture
def engine(monkeypatch):
    """Runs the worker inline; .reasons are the answers to each change."""
    state = NS(reasons=[""], sent=[], response={**ANSWER, "mine": "Coach"}, reads=0)

    def change(mw, group, tag):
        state.sent.append((group, tag))
        return state.reasons.pop(0)

    def fetch(mw, group):
        state.reads += 1
        return state.response
    monkeypatch.setattr(tab, "change_member_tag", change)
    monkeypatch.setattr(tab, "fetch_member_tags", fetch)
    monkeypatch.setattr(tab.threading, "Thread",
                        lambda target, **more: NS(start=target))
    monkeypatch.setattr(tab.wx, "CallAfter", lambda function, *args: function(*args))
    return state


@pytest.mark.parametrize("jid,is_admin,expected", [
    (LID, False, "Ana, tag: Coach"), (LID, True, "Ana, group_admin_suffix, tag: Coach"),
    ("100000000000003@lid", False, "Ana")])
def test_the_row_tells_the_tag_after_the_name(jid, is_admin, expected):
    assert Window()._participant_row(jid, is_admin)[0] == expected


@pytest.mark.parametrize("response,member,shown", [
    (ANSWER, True, True), ({"mine": "", "tags": []}, True, True), (ANSWER, False, False), (None, True, False)])
def test_the_button_needs_a_member_and_an_engine_that_answers(response, member, shown):
    window = Window()
    window._show_member_tag_button(response, member)
    assert window._member_tag_btn.shown is shown


def test_a_saved_tag_is_read_back_and_told(engine):
    window = Window(["Coach"])
    window._on_my_member_tag(None)
    assert engine.sent == [(GROUP, "Coach")] and window.prompts == ["Host"]
    assert window._my_member_tag == "Coach" and window.refreshed == 1
    assert window.said == ["member_tag_saving", "member_tag_saved"] and not window.errors
    assert window._member_tag_busy is False


def test_an_empty_text_removes_it(engine):
    engine.response = {"mine": "", "tags": []}
    window = Window([""])
    window._on_my_member_tag(None)
    assert engine.sent == [(GROUP, "")] and window.said[-1] == "member_tag_removed"
    assert window._member_tag_clause(LID) == ""


def test_nothing_is_sent_when_cancelled_or_unchanged(engine):
    Window([None])._on_my_member_tag(None)
    same = Window(["Host"])
    same._on_my_member_tag(None)
    assert not engine.sent and same.said == ["member_tag_unchanged"]


def test_a_refused_text_is_offered_again_to_correct(engine):
    engine.reasons = ["invalid_tag", ""]
    window = Window(["a", "Coach"])
    window._on_my_member_tag(None)
    assert window.errors == ["member_tag_invalid"]
    assert window.prompts == ["Host", "a"] and engine.sent[-1] == (GROUP, "Coach")


@pytest.mark.parametrize("known", [{}, {LID: PHONE}])
@pytest.mark.parametrize("new, row", [("Captain", "Ana, tag: Captain"), ("", "Ana")])
@pytest.mark.parametrize("read_after", [None, ANSWER])
def test_ones_own_row_never_keeps_the_replaced_tag(engine, read_after, new, row, known):
    """The read after the change failed, or still had the old tag."""
    engine.response = read_after
    window = Window([new])
    window._mw._lid_to_phone = known
    window._on_my_member_tag(None)
    assert window._my_member_tag == new and window.refreshed == 1
    assert window._participant_row(LID, False)[0] == row
    assert window._member_tag_clause("100000000000002@lid") == "tag: Player"


def test_an_unconfirmed_change_is_read_back(engine):
    engine.reasons = ["unconfirmed"]
    window = Window(["Coach"])
    window._on_my_member_tag(None)
    assert engine.reads == 1 and window._my_member_tag == "Coach"
    assert window.errors == ["member_tag_unconfirmed"]


def test_a_second_change_waits_for_the_first(engine):
    window = Window(["Coach"])
    window._member_tag_busy = True
    window._on_my_member_tag(None)
    assert not window.prompts and not engine.sent
    assert window.said == ["member_tag_saving"]       # the button is never silent


def test_the_outcome_is_told_after_the_window_closed(engine):
    window = Window(["Coach"])
    window._closed = NS(is_set=lambda: True)
    window._on_my_member_tag(None)
    assert window.said[-1] == "member_tag_saved" and window.refreshed == 0


# ── The participant's menu ──────────────────────────────────────────────────

class Menu:
    def __init__(self):
        self.items = []

    def Append(self, _id, label):
        self.items.append(label)
        return label

    def GetMenuItemCount(self):
        return len(self.items)

    def Destroy(self):
        pass


@pytest.mark.parametrize("own,admin,offered", [
    (True, False, ["member_tag_button"]),
    (True, True, ["member_tag_button", "remove_member", "promote_to_admin"]),
    (False, True, ["remove_member", "promote_to_admin"]),
    (False, False, [])])
def test_ones_own_row_offers_the_tag_to_whoever_is_not_an_admin_too(monkeypatch, own, admin, offered):
    from ui.dialogs import conversation_data_dialog as module
    menu, popped = Menu(), []
    monkeypatch.setattr(module.wx, "Menu", lambda: menu)
    monkeypatch.setattr(module, "refresh_popup_shortcuts", lambda *args: None)
    window = Window()
    window._member_tag_btn.shown = True
    window._participant_jids, window._participant_names = [LID], ["Ana"]
    window._participant_is_admin, window._participant_is_own = [False], [own]
    window._user_is_admin = admin
    window._part_list = NS(GetFirstSelected=lambda: 0)
    window.Bind = lambda *args: None
    window.PopupMenu = popped.append
    window._append_admin_items = ConversationDataDialog._append_admin_items.__get__(window)
    ConversationDataDialog._on_participant_context_menu(window, None)
    assert menu.items == offered and bool(popped) is bool(offered)


def test_an_engine_without_tags_offers_nothing_on_the_row():
    menu = Menu()
    Window()._append_member_tag_item(menu, True)
    assert not menu.items
