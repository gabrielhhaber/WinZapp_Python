"""One explicitly selected private chat per connection, with no presence history."""
from core.contact_presence import aliases, cached, is_subscribed


def watching(owner, jid):
    selected = getattr(owner, "_presence_watch_jid", "")
    return bool(selected and selected in aliases(owner, jid))


def toggle_watch(owner, jid):
    if watching(owner, jid):
        owner._presence_watch_jid = ""
        owner._presence_watch_state = None
        return
    if (not jid.endswith(("@s.whatsapp.net", "@c.us", "@lid"))
            or not owner._wa_connected or owner.is_chat_locked(jid) or owner._is_self_jid(jid)):
        return
    if cached(owner, jid, fresh=False).get("restricted"):
        owner.speak_output.output(owner.i18n.t("presence_unavailable"))
        return
    owner._presence_watch_jid = aliases(owner, jid)[0]
    owner._presence_watch_state = None
    if not is_subscribed(owner, jid):
        owner.subscribe_presence(jid)
    entry = cached(owner, jid)
    canonical = owner._presence_watch_jid
    observe_watch(owner, canonical, canonical, entry, entry)


def observe_watch(owner, chat, participant, data, entry):
    if not watching(owner, chat) or participant not in aliases(owner, chat):
        return
    if (owner.is_chat_locked(chat) or entry.get("restricted") or data.get("invalidated")
            or not owner._wa_connected):
        owner._presence_watch_state = None
        return
    state = data.get("lastKnownPresence")
    if state not in ("available", "unavailable"):
        return
    online = entry.get("isOnline")
    if online is not (state == "available") or online is getattr(owner, "_presence_watch_state", None):
        return
    owner._presence_watch_state = online
    name = owner.chat_display_name(chat)
    if name and not name.endswith(("@s.whatsapp.net", "@c.us", "@lid")):
        key = "watch_contact_online" if online else "watch_contact_offline"
        owner.speak_output.output(owner.i18n.t(key).format(name=name))
