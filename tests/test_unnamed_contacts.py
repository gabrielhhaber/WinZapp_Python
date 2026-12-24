"""A mentioned person WhatsApp has no name for is not asked about again for a
while, and naming one never asks for the "about".

WPPConnect slowed the whole window down: each of the thousands of numbers the
mention scan looks up also cost a /profile-status query of about 5 s that
nobody read, and a person with no name was asked for again by every message
mentioning them (core/unnamed_contacts.py).
"""

import importlib.util
import threading
import types
from pathlib import Path

import pytest

import main
from core import unnamed_contacts as uc
from core.utils import DEFAULT_SETTINGS
from main_window import identity
from main_window.identity import IdentityMixin, lookup_mentioned_name, recently_unnamed
from ui.dialogs import unnamed_contacts_options
from ui.dialogs.unnamed_contacts_options import UnnamedContactsOptionsMixin

PHONE = "5511999999999@s.whatsapp.net"


class _Clock:
    now = 1000.0

    def __call__(self):
        return self.now


def _settings(enabled=True, minutes=10):
    return {"advanced": {uc.ENABLED_KEY: enabled, uc.MINUTES_KEY: minutes}}


# ── The setting ───────────────────────────────────────────────────────────────

def test_on_by_default_for_as_long_as_the_neonize_bridge_keeps_a_refusal():
    path = Path(__file__).resolve().parents[1] / "neonize_bridge" / "about_cache.py"
    spec = importlib.util.spec_from_file_location("bridge_about_cache", path)
    about_cache = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(about_cache)
    assert about_cache.FAILURE_TTL == uc.DEFAULT_MINUTES * 60
    assert DEFAULT_SETTINGS["advanced"][uc.ENABLED_KEY] is True
    assert DEFAULT_SETTINGS["advanced"][uc.MINUTES_KEY] == uc.DEFAULT_MINUTES
    for settings in ({}, None, {"advanced": None}):
        assert uc.cache_enabled(settings) and uc.cache_minutes(settings) == uc.DEFAULT_MINUTES


@pytest.mark.parametrize("stored,minutes", [
    (0, uc.MIN_MINUTES), (99_999, uc.MAX_MINUTES), ("30", uc.DEFAULT_MINUTES),
    (True, uc.DEFAULT_MINUTES), (None, uc.DEFAULT_MINUTES), (45, 45)])
def test_a_hand_edited_time_stays_usable(stored, minutes):
    assert uc.cache_minutes(_settings(minutes=stored)) == minutes


# ── The cache ─────────────────────────────────────────────────────────────────

def test_an_answer_is_kept_for_the_time_chosen_and_no_longer():
    clock = _Clock()
    known = uc.UnnamedContacts(clock)
    assert not known.is_recent(PHONE, _settings())
    known.remember(PHONE)
    clock.now += 10 * 60 - 1
    assert known.is_recent(PHONE, _settings())
    clock.now += 1
    assert not known.is_recent(PHONE, _settings())


def test_a_changed_setting_applies_to_answers_already_kept():
    clock = _Clock()
    known = uc.UnnamedContacts(clock)
    known.remember(PHONE)
    clock.now += 20 * 60
    assert known.is_recent(PHONE, _settings(minutes=30))
    assert not known.is_recent(PHONE, _settings(minutes=10))
    assert not known.is_recent(PHONE, _settings(enabled=False, minutes=30))


def test_the_oldest_answers_go_first_and_clear_forgets_all(monkeypatch):
    monkeypatch.setattr(uc, "MAX_ENTRIES", 2)
    known = uc.UnnamedContacts(_Clock())
    for jid in ("a", "b", "a", "c"):
        known.remember(jid)
    assert [known.is_recent(j, _settings()) for j in "abc"] == [True, False, True]
    known.clear()
    assert not known.is_recent("a", _settings())


@pytest.mark.parametrize("profile,name", [
    ({"response": {"name": "Ana"}}, "Ana"),
    ({"response": {"name": "", "pushname": "Bia"}}, "Bia"),
    ({"response": {"name": "+55 11 99999-9999"}}, ""),
    ({"response": {"name": "Contato sem nome"}}, ""),
    ({"response": None}, ""), ({"response": []}, ""), ({}, ""), (None, "")])
def test_the_name_an_answer_carries(profile, name):
    assert uc.name_in_profile(profile) == name


# ── Asking the server ─────────────────────────────────────────────────────────

def _owner(answer, settings=None):
    owner = types.SimpleNamespace(
        _unnamed_contacts=uc.UnnamedContacts(_Clock()), asked=[],
        settings=settings or _settings(), _normalize_jid=IdentityMixin._normalize_jid)

    def get_contact_profile(jid, with_about=True):
        owner.asked.append((jid, with_about))
        return answer
    owner.get_contact_profile = get_contact_profile
    return owner


def test_a_person_without_a_name_is_asked_about_once_in_either_address_form():
    owner = _owner({"status": "success", "response": None})
    assert lookup_mentioned_name(owner, PHONE) == ""
    assert lookup_mentioned_name(owner, "5511999999999@c.us") == ""
    assert owner.asked == [(PHONE, False)]
    assert recently_unnamed(owner, PHONE)


def test_switched_off_every_message_asks_again():
    owner = _owner({"status": "success", "response": None}, _settings(enabled=False))
    lookup_mentioned_name(owner, PHONE)
    lookup_mentioned_name(owner, PHONE)
    assert len(owner.asked) == 2


def test_a_failed_or_disconnected_request_is_not_an_answer():
    owner = _owner({})      # what get_contact_profile() returns for a 404 or a timeout
    lookup_mentioned_name(owner, PHONE)
    assert not recently_unnamed(owner, PHONE)


@pytest.mark.parametrize("connected", [True, False])
def test_what_the_neonize_bridge_had_stored_while_disconnected_is_not_an_answer(connected):
    owner = _owner({"status": "success", "connected": connected, "response": {"name": None}})
    lookup_mentioned_name(owner, PHONE)
    assert recently_unnamed(owner, PHONE) is connected


def test_a_name_the_disconnected_bridge_had_stored_is_used():
    owner = _owner({"connected": False, "response": {"name": "Ana"}})
    assert lookup_mentioned_name(owner, PHONE) == "Ana"


def test_an_answer_that_arrives_after_the_account_changed_is_not_remembered():
    owner = _owner({"status": "success", "response": None})
    ask = owner.get_contact_profile

    def account_changes_meanwhile(jid, with_about=True):
        owner._unnamed_contacts.clear()
        return ask(jid, with_about)
    owner.get_contact_profile = account_changes_meanwhile
    lookup_mentioned_name(owner, PHONE)
    assert not recently_unnamed(owner, PHONE)
    owner.get_contact_profile = ask
    lookup_mentioned_name(owner, PHONE)
    assert recently_unnamed(owner, PHONE)


def test_a_person_with_a_name_is_not_remembered():
    owner = _owner({"response": {"name": "Ana"}})
    assert lookup_mentioned_name(owner, PHONE) == "Ana"
    assert not recently_unnamed(owner, PHONE)


def test_only_the_data_window_asks_for_the_about(monkeypatch):
    urls = []

    def api_get(url, **kwargs):
        urls.append(url)
        body = {"response": {"status": "Hi"}} if "/profile-status/" in url else {
            "status": "success", "response": {"name": "Ana"}}
        return types.SimpleNamespace(status_code=200, json=lambda: body)
    monkeypatch.setattr(identity, "api_get", api_get)
    owner = types.SimpleNamespace(wpp_server="http://x", wpp_port=1, token="t",
                                  _contact_presence_cache={})
    owner.get_profile_about = lambda jid: IdentityMixin.get_profile_about(owner, jid)
    monkeypatch.setattr("core.contact_presence.cached", lambda mw, jid: {})

    profile = IdentityMixin.get_contact_profile(owner, PHONE, with_about=False)
    assert profile["response"]["name"] == "Ana" and "aboutText" not in profile
    assert len(urls) == 1 and "/contact/" in urls[0]

    assert IdentityMixin.get_contact_profile(owner, PHONE)["aboutText"] == "Hi"


# ── A message mentioning someone ──────────────────────────────────────────────

def test_a_message_mentioning_only_known_unnamed_people_starts_no_lookup(monkeypatch):
    monkeypatch.setattr(main.wx, "CallAfter", lambda fn, *a, **kw: fn(*a, **kw))
    monkeypatch.setattr(main.threading, "Thread", lambda target=None, **kw:
                        types.SimpleNamespace(start=target))
    owner = _owner({"status": "success", "response": None})
    owner.contacts = {}
    owner._lid_to_phone = {}
    owner._phone_to_lid = {}
    owner._lid_mapping_lock = threading.Lock()
    owner._ui_ready_event = threading.Event()
    owner._ui_ready_event.set()
    owner._contact_resolution_lock = threading.Lock()
    owner._contact_resolution_inflight = set()
    owner._needs_sender_resolution = lambda jid: False
    owner._is_self_jid = lambda jid: False
    message = {"key": {"id": "1", "remoteJid": "1@g.us"},
               "contextInfo": {"mentionedJid": [PHONE]}}
    resolve = IdentityMixin._extract_lid_mapping
    resolve(owner, message)
    resolve(owner, message)
    assert owner.asked == [(PHONE, False)]
    assert owner._contact_resolution_inflight == set()


# ── The page ──────────────────────────────────────────────────────────────────

class _Control:
    def __init__(self, value=None):
        self.value, self.shown = value, True

    def GetValue(self):
        return self.value

    def SetValue(self, value):
        self.value = value

    def Show(self, on=True):
        self.shown = on


def _page(settings):
    page = types.SimpleNamespace(
        main_window=types.SimpleNamespace(settings=settings),
        _unnamed_cache_check=_Control(), _unnamed_cache_label=_Control(),
        _unnamed_cache_spin=_Control(), _advanced_page=types.SimpleNamespace(Layout=lambda: None))
    for name in ("_load_unnamed_contacts_options", "_save_unnamed_contacts_options",
                 "_show_unnamed_contacts_minutes"):
        setattr(page, name, getattr(UnnamedContactsOptionsMixin, name).__get__(page))
    return page


def test_the_page_opens_on_the_defaults_with_the_time_shown():
    page = _page({})
    page._load_unnamed_contacts_options()
    assert page._unnamed_cache_check.value is True
    assert page._unnamed_cache_spin.value == uc.DEFAULT_MINUTES
    assert page._unnamed_cache_label.shown and page._unnamed_cache_spin.shown


def test_unticking_hides_the_time_and_keeps_it_for_later():
    settings = _settings(minutes=45)
    page = _page(settings)
    page._load_unnamed_contacts_options()
    page._unnamed_cache_check.value = False
    page._show_unnamed_contacts_minutes()
    assert not page._unnamed_cache_label.shown and not page._unnamed_cache_spin.shown
    page._save_unnamed_contacts_options()
    assert settings["advanced"] == {uc.ENABLED_KEY: False, uc.MINUTES_KEY: 45}


def test_a_time_out_of_range_is_saved_inside_it():
    settings = {}
    page = _page(settings)
    page._load_unnamed_contacts_options()
    page._unnamed_cache_spin.value = 999_999
    page._save_unnamed_contacts_options()
    assert settings["advanced"][uc.MINUTES_KEY] == uc.MAX_MINUTES
    assert unnamed_contacts_options._RANGE == (uc.MIN_MINUTES, uc.MAX_MINUTES)
