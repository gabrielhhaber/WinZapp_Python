"""Forget old picture URLs; the next view queries the current picture."""
import logging
import wx

from core.chat_contact_names import find_contact_key
from core.remote_message_state import chat_target, chat_aliases
from core.sync_lifecycle import capture_sync_context, sync_context_is_current


def apply_picture_changed(mw, jid, context=None):
    if getattr(mw, "_shutting_down", False):
        return
    if context is not None and not sync_context_is_current(mw, context):
        return
    avatars = getattr(mw, "_wa_avatars", None)      # the WhatsApp-style layout's
    if avatars is not None:
        avatars.forget(jid)
    changed, previous = {}, {}
    contacts = mw.contacts
    for alias in chat_aliases(mw, jid):
        key = find_contact_key(contacts, alias)
        if key and contacts[key].get("profilePicUrl"):
            previous[key] = contacts[key]
            record = dict(contacts[key], profilePicUrl="")
            contacts[key] = changed[key] = record
        chat = getattr(mw, "chats", {}).get(alias)
        if isinstance(chat, dict):
            removed = False
            for field in ("profilePicUrl", "profilePicThumbObj"):
                if field in chat:
                    chat.pop(field)
                    removed = True
            if removed:
                mw._schedule_save(dirty_jid=alias)
    db = getattr(mw, "db", None)
    if changed and db is not None:
        # Not a write from this thread: the bridge's contact queue keeps the
        # observed "before", so a newer edit of the same contact is never
        # overwritten by this one (core/event_write_storage.apply_contact_batch).
        try:
            if hasattr(db, "queue_contacts"):
                db.queue_contacts(changed, previous)
            else:
                db.upsert_contacts_batch(changed)
        except Exception as exc:
            logging.warning("[profile-picture-changed] could not invalidate stored URLs: %s",
                            type(exc).__name__)
    if getattr(mw, "_is_self_jid", lambda _jid: False)(jid):
        from core.remote_own_profile import photo_changed
        photo_changed(mw, jid)


def on_picture_changed(client, data):
    if not isinstance(data, dict) or not client._belongs_to_this_session(data):
        return
    jid = chat_target(data.get("chatId"))
    if jid is not None:
        mw = client.main_window
        wx.CallAfter(apply_picture_changed, mw, jid, capture_sync_context(mw))
