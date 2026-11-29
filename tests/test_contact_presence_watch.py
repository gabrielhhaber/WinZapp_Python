"""Watch announcements use only current private-contact visibility."""
from types import SimpleNamespace
from unittest.mock import Mock

from core.contact_presence import merge
from main_window.presence_watch import observe_watch, toggle_watch, watching


def test_watch_follows_private_updates_across_aliases_and_forgets_denied_state():
    phone, lid = "one@s.whatsapp.net", "two@lid"
    owner = SimpleNamespace(
        _normalize_jid=lambda jid: jid, _lid_to_phone={lid: phone}, _phone_to_lid={phone: lid},
        _wa_connected=True, is_chat_locked=lambda jid: False, _is_self_jid=lambda jid: False,
        chat_display_name=lambda jid: "Friend", i18n=SimpleNamespace(t=lambda key: key + " {name}"),
        subscribe_presence=Mock(), speak_output=Mock())
    toggle_watch(owner, lid)
    owner.subscribe_presence.assert_called_once_with(lid)
    assert watching(owner, phone)

    def update(chat, state, **fields):
        data = dict(lastKnownPresence=state, **fields)
        entry = merge(owner, phone, data, chat=chat if chat.endswith("@g.us") else None)
        observe_watch(owner, chat, phone, data, entry)

    update("group@g.us", "available")
    update(lid, "composing", isOnline=True)
    update(lid, "", isOnline=False)
    update(lid, "available", isOnline=False)
    assert not owner.speak_output.output.called
    update(phone, "available")
    update(lid, "available")
    update(lid, "unavailable")
    update(lid, "unavailable", restricted=True)
    update(lid, "available")
    update(lid, "available", restricted=False)
    toggle_watch(owner, phone)
    update(phone, "unavailable")
    assert [c.args[0] for c in owner.speak_output.output.call_args_list] == [
        "watch_contact_online Friend", "watch_contact_offline Friend", "watch_contact_online Friend"]
