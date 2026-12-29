"""The contact information WhatsApp Web shows and WinZapp did not (#258)."""

from datetime import date
from types import SimpleNamespace

import pytest

from core import contact_details as cd
from core.chat_notices import encryption_lines
from main_window import contact_details as request_module
from ui.dialogs.conversation_data_dialog import ConversationDataDialog
from tests.test_contact_presence_freshness import Owner, PN
from tests.test_contact_presence_views import views
from tests.regional_format import pin_regional_format


class _I18n:
    TEXT = {"business_hours_range": "{open} to {close}", "business_member_since": "since {date}"}

    def t(self, key):
        return self.TEXT.get(key, key)


I18N = _I18n()


@pytest.fixture(autouse=True)
def _clock_format(monkeypatch):
    pin_regional_format(monkeypatch, date="%d/%m/%Y", time="%H:%M")


def test_a_person_with_a_username():
    assert cd.contact_details_lines(
        {"username": "some.one", "verified": False, "business": None}, I18N) == [
        "contact_username_label: @some.one"]


def test_a_business_is_told_in_whatsapps_order():
    lines = cd.contact_details_lines({"verified": True, "business": {
        "categories": ["Bakery", "Cafe"], "description": "Bread\r\nand\u202e cakes ", "address": "Street 1",
        "email": "a@b.c", "websites": ["https://a.b", "", 3, "https://c.d"],
        "memberSince": "Joined in March, 2019",
        "hours": [{"day": "mon", "mode": "specific_hours", "ranges": [[480, 720], [780, 1080]]}]}}, I18N)
    assert lines == [
        "contact_verified_badge", "business_category_label: Bakery, Cafe",
        "business_description_label: Bread\nand cakes",
        "business_hours_label:", "weekday_mon: 08:00 to 12:00, 13:00 to 18:00",
        *[f"weekday_{d}: business_hours_closed" for d in ("tue", "wed", "thu", "fri", "sat", "sun")],
        "business_address_label: Street 1", "business_email_label: a@b.c",
        "business_website_label: https://a.b", "business_website_label: https://c.d", "since 03/2019"]


def test_the_kinds_of_day():
    lines = cd.hours_lines([
        {"day": "sun", "mode": "specific_hours", "ranges": [[600, 1200], [600, 1200]]},
        {"day": "mon", "mode": "open_24h"}, {"day": "tue", "mode": "appointment_only"},
        {"day": "wed", "mode": "specific_hours", "ranges": [[1, "x"], [5000, 1], 7]},
        {"day": "thu", "mode": "specific_hours", "ranges": [[1080, 1440]]}], I18N)
    assert lines == ["business_hours_label:", "weekday_mon: business_hours_open_24h",
                     "weekday_tue: business_hours_appointment", "weekday_thu: 18:00 to 00:00",
                     "weekday_fri: business_hours_closed", "weekday_sat: business_hours_closed",
                     "weekday_sun: 10:00 to 20:00"]


@pytest.mark.parametrize("details", [
    None, [], "x", {}, {"username": None, "verified": "true", "business": []},
    {"business": {"categories": "x", "hours": {}, "websites": None, "memberSince": 5}},
    {"business": {"hours": [{"day": "someday"}, None]}}])
def test_what_cannot_be_read_says_nothing(details):
    assert cd.contact_details_lines(details, I18N) == []
    assert cd.advanced_privacy_lines(details, I18N) == []


@pytest.mark.parametrize("text, expected", [
    ("Joined in March, 2019", date(2019, 3, 1)), ("Joined in December 2024", date(2024, 12, 1)),
    ("Entrou em 03/2019", None), ("", None), (None, None), ("May 0000", None)])
def test_when_a_business_joined(text, expected):
    assert cd.member_since(text) == expected


@pytest.mark.parametrize("managed_by, expected", [
    ("meta", ["chat_managed_by_meta"]), ("partner", ["chat_managed_by_partner"]),
    (None, ["chat_encryption_label: chat_encryption_notice"])])
def test_a_chat_handled_by_a_service_is_not_told_as_private(managed_by, expected):
    assert encryption_lines(PN, I18N, managed_by) == expected
    assert encryption_lines("1@g.us", I18N, managed_by) == []


def test_the_window_shows_them_between_the_about_and_the_settings():
    owner = Owner()
    _panel, dialog, _button, text, _layouts = views(owner)
    dialog._i18n = I18N
    ConversationDataDialog._populate_personal_unsafe(dialog, {
        "aboutText": "Hi", "details": {"username": "u", "advancedPrivacy": True, "managedBy": "meta"}})
    lines = text.text.splitlines()
    assert lines.index("about_label: Hi") + 1 == lines.index("contact_username_label: @u")
    assert lines[-2:] == ["contact_advanced_privacy_on", "chat_managed_by_meta"]


# ── the request ──────────────────────────────────────────────────────────────

def _owner():
    return SimpleNamespace(wpp_server="http://127.0.0.1", wpp_port=6300, token="tok",
                           _lid_to_phone={"9@lid": "5511@s.whatsapp.net"})


@pytest.mark.parametrize("status, body, expected", [
    (200, {"response": {"username": "u"}}, {"username": "u"}), (200, {"response": "x"}, {}),
    (200, None, {}), (404, {"response": {"username": "u"}}, {}), (503, {}, {})])
def test_the_answer_of_the_route(monkeypatch, status, body, expected):
    asked = []
    monkeypatch.setattr(request_module, "api_get", lambda url, **kw: asked.append((url, kw["timeout"]))
                        or SimpleNamespace(status_code=status, json=lambda: body))
    assert request_module.fetch_contact_details(_owner(), "9@lid") == expected
    assert asked == [("http://127.0.0.1:6300/api/tok/contact-details/5511@s.whatsapp.net", 6)]


def test_a_failure_leaves_the_lines_out_and_names_nobody(monkeypatch, caplog):
    def refuse(url, **_kw):
        raise ConnectionError(url)
    monkeypatch.setattr(request_module, "api_get", refuse)
    with caplog.at_level("INFO"):
        assert request_module.fetch_contact_details(_owner(), "9@lid") == {}
    assert "5511" not in caplog.text and "tok" not in caplog.text
    assert request_module.fetch_contact_details(_owner(), "1@newsletter") == {}


def test_a_group_is_asked_with_a_shorter_wait(monkeypatch):
    asked = []
    monkeypatch.setattr(request_module, "api_get", lambda url, **kw: asked.append((url, kw["timeout"]))
                        or SimpleNamespace(status_code=200, json=lambda: {"response": {"advancedPrivacy": True}}))
    assert request_module.fetch_contact_details(_owner(), "1-2@g.us") == {"advancedPrivacy": True}
    assert asked == [("http://127.0.0.1:6300/api/tok/contact-details/1-2@g.us", 3)]


@pytest.mark.parametrize("details, told", [
    ({"advancedPrivacy": True}, True), ({"advancedPrivacy": None}, False), (None, False)])
def test_a_group_s_overview_ends_with_its_advanced_privacy(details, told):
    class Filled(Exception):
        pass

    def stop(_subject):
        raise Filled

    text = []
    i18n = _I18n()
    stub = SimpleNamespace(_i18n=i18n, _name="G", _overview_ctrl=SimpleNamespace(SetValue=text.append),
                           _apply_subject_to_title=stop)
    with pytest.raises(Filled):
        ConversationDataDialog._populate_group_unsafe(stub, {"subject": "G", "details": details})
    assert text[0].endswith("contact_advanced_privacy_on") is told


@pytest.mark.parametrize("info, filled", [
    ({"subject": "G"}, {"subject": "G", "details": {"advancedPrivacy": True}, "memberTags": {"tags": []}}), ({}, {})])
def test_a_group_s_window_gets_them_with_its_information(monkeypatch, info, filled):
    from ui.dialogs import conversation_data_dialog as module
    monkeypatch.setattr(module, "fetch_contact_details", lambda _mw, _jid: {"advancedPrivacy": True})
    monkeypatch.setattr(module, "fetch_member_tags", lambda _mw, _jid: {"tags": []})
    monkeypatch.setattr(module.wx, "CallAfter", lambda func, *args: func(*args))
    shown = []
    stub = SimpleNamespace(
        _is_group=True, _jid="1-2@g.us", _load_media_history=lambda: None,
        _mw=SimpleNamespace(get_group_info=lambda _jid: info),
        _populate_group=shown.append, _resolve_participant_lids=lambda _data: None)
    ConversationDataDialog._fetch_data(stub)
    assert shown == [filled]


@pytest.mark.parametrize("fails", [False, True])
def test_the_window_waits_for_them_before_it_is_filled(monkeypatch, fails):
    from ui.dialogs import conversation_data_dialog as module
    order = []
    monkeypatch.setattr(module, "fetch_contact_details", lambda _mw, _jid: order.append("details") or {"username": "u"})
    monkeypatch.setattr(module, "refresh_dialog_presence", lambda _d: order.append("presence"))
    monkeypatch.setattr(module.wx, "CallAfter", lambda func, *args: func(*args))
    stub = SimpleNamespace(
        _is_group=False, _jid=PN, _load_media_history=lambda: None, _load_common_groups=lambda: None,
        _mw=SimpleNamespace(get_contact_profile=lambda _jid: {} if fails else {"aboutText": "Hi"}),
        _populate_personal=lambda data: order.append(data), _populate_common_groups=lambda _x: None)
    ConversationDataDialog._fetch_data(stub)
    filled = {"details": {"username": "u"}} if fails else {"aboutText": "Hi", "details": {"username": "u"}}
    assert order == ["details", filled, "presence"]
