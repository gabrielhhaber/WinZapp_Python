"""Comparing the security code and reporting a contact, from the contact
information window: the rules, the two requests and what the window does."""
import threading
from types import SimpleNamespace

import pytest
import requests

from core import contact_safety as rules
from main_window import contact_safety as requests_
from ui.dialogs import contact_safety as ui

PHONE = "5511900000001@s.whatsapp.net"
CODE = "".join(f"{n:05d}" for n in range(12))
OLDER = "9" * 60
LINES = ["00000 00001 00002 00003", "00004 00005 00006 00007", "00008 00009 00010 00011"]


class _I18n:
    TEXTS = {"security_code_explanation": "Compare with {name}.", "security_code_alternate": "Or:",
             "contact_report_message": "Report {name}?"}

    def t(self, key):
        return self.TEXTS.get(key, key)


# ── the rules ────────────────────────────────────────────────────────────────
@pytest.mark.parametrize("jid, is_self, expected", [
    (PHONE, False, True), ("777@lid", False, True), (PHONE, True, False),
    ("1-2@g.us", False, False), ("1@newsletter", False, False), ("", False, False), (None, False, False)])
def test_only_another_person_has_them(jid, is_self, expected):
    assert rules.applies_to(jid, is_self) is expected


def test_the_code_is_read_in_groups_of_five():
    assert rules.codes_of({"code": CODE, "alternate": ""}) == [LINES]
    assert rules.codes_of({"code": CODE, "alternate": OLDER}) == [LINES, [" ".join(["99999"] * 4)] * 3]


@pytest.mark.parametrize("answer", [
    None, {}, {"code": None}, {"code": CODE[:-1]}, {"code": "x" * 60}, {"code": "\u0661" * 60}, "text"])
def test_an_odd_code_is_never_shown(answer):
    assert rules.codes_of(answer) == []


def test_the_text_says_how_to_compare_before_the_digits():
    text = rules.security_code_text([LINES], "Ana", _I18n())
    assert text == "Compare with Ana.\n\n" + "\n".join(LINES)
    assert "Or:\n\n99999" in rules.security_code_text([LINES, ["99999"]], "Ana", _I18n())
    assert rules.copied_text([LINES, ["99999"]]) == "\n".join(LINES) + "\n\n99999"


# ── the requests ─────────────────────────────────────────────────────────────
def _owner(**more):
    return SimpleNamespace(wpp_server="http://h", wpp_port=1, token="tok", _lid_to_phone={"777@lid": PHONE}, **more)


def _answer(status, body=None):
    return SimpleNamespace(status_code=status, json=lambda: body)


@pytest.mark.parametrize("answer, expected", [
    (_answer(200, {"response": {"code": CODE}}), ({"code": CODE}, "")),
    (_answer(200, {"response": None}), ({}, "failed")), (_answer(409, {"code": "no_keys"}), ({}, "no_keys")),
    (_answer(409), ({}, "failed")), (_answer(500, {"code": "failed"}), ({}, "failed")),
    (_answer(404), ({}, "failed")), (_answer(503), ({}, "failed"))])
def test_the_code_is_asked_for_the_number_s_address(monkeypatch, answer, expected):
    asked = []
    monkeypatch.setattr(requests_, "api_get", lambda url, **_kw: asked.append(url) or answer)
    assert requests_.fetch_security_code(_owner(), "777@lid") == expected
    assert asked == [f"http://h:1/api/tok/security-code/{PHONE}"]


def test_a_report_is_sent_once_whatever_happens(monkeypatch, caplog):
    sent = []

    outcomes = [_answer(200), _answer(404), _answer(502), _answer(503), _answer(500), _answer(504),
                requests.exceptions.ReadTimeout(PHONE), requests.exceptions.ConnectTimeout(PHONE)]

    def post(url, json, **_kw):
        sent.append((url, json))
        outcome = outcomes[len(sent) - 1]
        if isinstance(outcome, Exception):
            raise outcome
        return outcome

    monkeypatch.setattr(requests_, "api_post", post)
    no, unknown = requests_.NOT_REPORTED, requests_.UNCONFIRMED
    assert [requests_.report_contact(_owner(), PHONE) for _ in outcomes] == [
        requests_.REPORTED, no, no, no, unknown, unknown, unknown, no]
    assert sent == [("http://h:1/api/tok/report-contact", {"contactId": PHONE})] * 8
    assert "5511900000001" not in caplog.text


# ── the window ───────────────────────────────────────────────────────────────
class _Window(ui.ContactSafetyMixin):
    """The mixin on a plain stub; its "threads" run when the test says so."""

    def __init__(self, blocked=False, block_accepted=True):
        self.said, self.errors, self.blocks = [], [], []
        self._jid, self._name, self._i18n = PHONE, "Ana", _I18n()
        self._closed = threading.Event()
        self._mw = SimpleNamespace(
            i18n=self._i18n, output=lambda text, interrupt=False: self.said.append(text),
            is_contact_blocked=lambda _jid: blocked,
            block_contact=lambda jid: self.blocks.append(jid) or block_accepted)

    def _show_group_action_error(self, text):
        self.errors.append(text)


@pytest.fixture
def workers(monkeypatch):
    started = []
    monkeypatch.setattr(ui.threading, "Thread", lambda target, **_kw: SimpleNamespace(
        start=lambda: started.append(target)))
    monkeypatch.setattr(ui.wx, "CallAfter", lambda function, *args: function(*args))
    return started


def _confirming(monkeypatch, confirmed, block):
    asked = []
    monkeypatch.setattr(ui, "confirm_with_checkbox", lambda _p, message, *_a, **options: asked.append(
        (message, options["checked"], options["default_yes"])) or (confirmed, block))
    return asked


def test_a_report_asks_first_and_starts_on_cancel(monkeypatch, workers):
    window = _Window()
    asked = _confirming(monkeypatch, False, True)
    window._on_report_contact(None)
    assert asked == [("Report Ana?", False, False)] and workers == []


@pytest.mark.parametrize("outcome, block, block_accepted, said, errors, blocks", [
    ("reported", False, True, ["contact_report_done"], [], []),
    ("reported", True, True, ["contact_report_done_blocked"], [], [PHONE]),
    ("reported", True, False, ["contact_report_done"], [], [PHONE]),
    ("not_reported", False, True, [], ["contact_report_failed"], []),
    ("not_reported", True, True, [], ["contact_report_failed contact_report_not_blocked"], []),
    ("unconfirmed", False, True, [], ["contact_report_unconfirmed"], []),
    ("unconfirmed", True, True, [], ["contact_report_unconfirmed contact_report_not_blocked"], [])])
def test_the_block_only_follows_an_accepted_report(
        monkeypatch, workers, outcome, block, block_accepted, said, errors, blocks):
    window = _Window(block_accepted=block_accepted)
    _confirming(monkeypatch, True, block)
    monkeypatch.setattr(ui, "report_contact", lambda _mw, _jid: outcome)
    window._on_report_contact(None)
    window._on_report_contact(None)         # a second press while it runs
    (work,) = workers
    work()
    assert (window.said, window.errors, window.blocks) == (said, errors, blocks)
    window._on_report_contact(None)
    assert len(workers) == 2


def test_a_contact_already_blocked_is_not_asked_about_blocking(monkeypatch, workers):
    window = _Window(blocked=True)
    monkeypatch.setattr(ui, "confirm_plainly", lambda *_a: True)
    monkeypatch.setattr(ui, "report_contact", lambda _mw, _jid: requests_.REPORTED)
    window._on_report_contact(None)
    workers[0]()
    assert window.said == ["contact_report_done"] and window.blocks == []


def test_a_report_is_told_even_after_the_window_is_closed(monkeypatch, workers):
    window = _Window()
    _confirming(monkeypatch, True, False)
    monkeypatch.setattr(ui, "report_contact", lambda _mw, _jid: requests_.NOT_REPORTED)
    window._on_report_contact(None)
    window._closed.set()
    workers[0]()
    assert window.said == ["contact_report_failed"] and window.errors == []


class _Dialog:
    shown = []

    def __init__(self, _parent, _mw, name, codes):
        self.shown.append((name, codes))

    def ShowModal(self):
        pass

    def Destroy(self):
        self.shown.append("destroyed")


@pytest.mark.parametrize("result, errors, shown", [
    (({"code": CODE}, ""), [], [("Ana", [LINES]), "destroyed"]),
    (({}, "no_keys"), ["security_code_no_keys"], []),
    (({}, "failed"), ["security_code_failed"], []),
    (({"code": "12"}, ""), ["security_code_failed"], [])])
def test_the_security_code_opens_or_says_why_not(monkeypatch, workers, result, errors, shown):
    monkeypatch.setattr(_Dialog, "shown", [])
    monkeypatch.setattr(ui, "SecurityCodeDialog", _Dialog)
    monkeypatch.setattr(ui, "fetch_security_code", lambda _mw, _jid: result)
    window = _Window()
    window._on_security_code(None)
    assert window.said == ["loading"]
    workers[0]()
    assert (window.errors, _Dialog.shown) == (errors, shown)


def test_a_code_that_arrives_after_the_window_closed_is_dropped(monkeypatch, workers):
    monkeypatch.setattr(_Dialog, "shown", [])
    monkeypatch.setattr(ui, "SecurityCodeDialog", _Dialog)
    monkeypatch.setattr(ui, "fetch_security_code", lambda _mw, _jid: ({"code": CODE}, ""))
    window = _Window()
    window._on_security_code(None)
    window._closed.set()
    workers[0]()
    assert _Dialog.shown == [] and window.errors == []
