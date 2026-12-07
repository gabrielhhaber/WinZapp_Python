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
        _lid_to_phone=lambda jid: None, _phone_to_lid=lambda jid: None)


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
