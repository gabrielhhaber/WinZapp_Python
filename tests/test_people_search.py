"""Chats and contacts found from the all-conversations window (core/people_search.py).

No window and no database: the account is a stub holding the chats and the
contacts cache, the way test_new_contact_dedup.py does it.
"""
import types

from core import people_search as ps
from main_window.contacts import ContactsMixin
from ui.dialogs.history_search import person_row

I18N = {"history_search_person_chat": "{name} — chat",
        "history_search_person_group": "{name} — group",
        "history_search_person_contact": "{name} — contact"}


def account(chats=None, contacts=None):
    chats = chats or {}
    return types.SimpleNamespace(
        chats=chats, contacts=contacts or {},
        chat_display_name=lambda chat: chat.get("name", ""),
        _is_bad_contact_name=ContactsMixin._is_bad_contact_name,
        _lid_to_phone={}, _phone_to_lid={})


def names(found):
    return [p.name for p in found]


def test_a_saved_contact_with_no_chat_is_found():
    mw = account(contacts={"1@s.whatsapp.net": {"name": "Raju Kumar", "isMyContact": True}})
    found = ps.find_people(mw, "raju")
    assert names(found) == ["Raju Kumar"] and found[0].chat is None


def test_a_name_learned_in_passing_is_not_a_contact():
    mw = account(contacts={"1@s.whatsapp.net": {"name": "Raju", "pushName": "Raju"}})
    assert ps.find_people(mw, "raju") == []


def test_groups_and_chats_are_listed_before_bare_contacts():
    mw = account(
        chats={"g@g.us": {"remoteJid": "g@g.us", "name": "Raju fans"},
               "2@s.whatsapp.net": {"remoteJid": "2@s.whatsapp.net", "name": "Raju Dev"}},
        contacts={"1@s.whatsapp.net": {"name": "Raju Abe", "isMyContact": True}})
    found = ps.find_people(mw, "RAJU")
    assert names(found) == ["Raju Dev", "Raju fans", "Raju Abe"]
    assert [p.is_group for p in found] == [False, True, False]


def test_every_word_has_to_match_and_accents_are_folded():
    mw = account(contacts={"1@s.whatsapp.net": {"name": "José Álvaro", "isMyContact": True}})
    assert names(ps.find_people(mw, "jose alvaro")) == ["José Álvaro"]
    assert ps.find_people(mw, "jose pedro") == []
    assert ps.find_people(mw, "   ") == []


def test_a_hidden_chat_is_left_out_and_a_person_appears_once():
    jid = "1@s.whatsapp.net"
    mw = account(chats={jid: {"remoteJid": jid, "name": "Raju"}},
                 contacts={jid: {"name": "Raju", "isMyContact": True}})
    assert len(ps.find_people(mw, "raju")) == 1
    assert ps.find_people(mw, "raju", is_hidden=lambda j: True) == []


def test_the_row_says_what_it_is():
    chat = ps.Person("a", "Ana", {"x": 1}, False)
    group = ps.Person("g@g.us", "Time", {"x": 1}, True)
    bare = ps.Person("b", "Bia", None, False)
    i18n = types.SimpleNamespace(t=lambda key: I18N[key])
    assert person_row(i18n, chat) == "Ana — chat"
    assert person_row(i18n, group) == "Time — group"
    assert person_row(i18n, bare) == "Bia — contact"


def test_a_contact_that_is_a_hidden_chat_under_another_address_is_left_out():
    chats = {"5511999999999@s.whatsapp.net": {"remoteJid": "5511999999999@s.whatsapp.net", "name": "Raju"}}
    contacts = {"551199999999@s.whatsapp.net": {"name": "Raju", "isMyContact": True}}
    mw = account(chats=chats, contacts=contacts)
    hidden = lambda jid: jid == "5511999999999@s.whatsapp.net"
    assert ps.find_people(mw, "raju", is_hidden=hidden) == []
    assert len(ps.find_people(mw, "raju")) == 1


def test_a_lid_is_not_matched_by_its_digits():
    mw = account(contacts={"123456789012@lid": {"name": "Ana", "isMyContact": True}})
    assert ps.find_people(mw, "123456") == []


class TestOpenPerson:
    def stub(self, chats):
        calls = []
        mw = types.SimpleNamespace(
            chats=chats, contacts={}, navigate_to_conversation_jid=lambda jid, name: calls.append(jid),
            _normalize_jid=lambda jid: jid, get_chat=lambda jid: chats.get(jid),
            _lid_to_phone={}, _phone_to_lid={}, _schedule_set_chats=lambda: None,
            conversations_panel=types.SimpleNamespace(navigate_to_conversation=lambda c: calls.append(("nav", c)),
                                                       message_field=types.SimpleNamespace(SetFocus=lambda: None)))
        return mw, calls

    def test_an_existing_chat_goes_through_the_pin_aware_navigation(self):
        from ui.dialogs.history_search import open_person
        jid = "5511999999999@s.whatsapp.net"
        mw, calls = self.stub({jid: {"remoteJid": jid}})
        open_person(mw, ps.Person("551199999999@s.whatsapp.net", "Raju", None, False))
        assert calls == [jid]

    def test_a_contact_without_a_chat_gets_one(self, monkeypatch):
        import wx
        from ui.dialogs import history_search
        monkeypatch.setattr(wx, "CallAfter", lambda fn, *a: fn(*a), raising=False)
        mw, calls = self.stub({})
        history_search.open_person(mw, ps.Person("1@s.whatsapp.net", "Raju", None, False))
        assert "1@s.whatsapp.net" in mw.chats and calls[-1][0] == "nav"
