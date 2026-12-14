"""The Previous / Next chat keys' custom announcement for one chat (core/vb_chat_announcement.py).

Built from what WinZapp already knows: no request is made, nothing is opened
or marked as read. Only the checked parts are computed (the preview walks the
chat's messages).
"""
from core.chat_row_text import unread_badge
from core.unsaved_contact_marker import marked_chat_name
from core.utils import append_selected_marker, effective_unread_count
from core.vb_chat_announcement import CUSTOM, announcement_mode, compose, fields_from_settings


def custom_chat_text(owner, panel, row: int):
    """The custom announcement of *panel*'s chat at *row*, or None when the
    chat list's row is read as shown."""
    if announcement_mode(owner.settings) != CUSTOM:
        return None
    chats, names = panel.chats_list, panel.chat_names
    total = min(len(chats), len(names))
    if not 0 <= row < total:
        return None
    chat, name = chats[row], names[row]
    fields = fields_from_settings(owner.settings)
    i18n = owner.i18n
    jid = chat.get("remoteJid", "")
    norm = owner._normalize_jid(jid) if jid else ""
    wanted = set(fields)
    parts = {"name": marked_chat_name(owner, chat, name)}
    if "position" in wanted:
        # Its place in the list as shown, said as the Messages buffer says a message's.
        parts["position"] = f"{row + 1} {i18n.t('of')} {total}"
    if "unread" in wanted:
        parts["unread"] = unread_badge(effective_unread_count(chat), i18n)
    if "activity" in wanted and norm:
        # Typing state is keyed by the phone JID (on_presence_update).
        presence_jid = getattr(owner, "_lid_to_phone", {}).get(norm, norm) if norm.endswith("@lid") else norm
        parts["activity"] = owner._presence_label_for_chat(
            presence_jid, norm.endswith("@g.us"), resolve_missing=False)
    if "preview" in wanted:
        parts["preview"] = owner._last_msg_preview(chat)
    if "archived" in wanted and jid in getattr(
            panel, "_search_archived_jids", ()):
        parts["archived"] = i18n.t("archived_suffix")
    if norm:
        for field, is_on, key in (("pinned", owner.is_chat_pinned, "pinned_suffix"),
                                  ("muted", owner.is_chat_muted, "muted"),
                                  ("blocked", owner.is_contact_blocked, "blocked")):
            if field in wanted and is_on(norm):
                parts[field] = i18n.t(key)
    # A multi-selection stays audible whatever the user chose to hear.
    is_selected = bool(jid) and jid in getattr(panel, "selected_chats", ())
    position = owner.settings.get("user_interface", {}).get("selected_announcement_position", "end")
    return append_selected_marker(compose(fields, parts), i18n.t("selected_suffix"), position, is_selected)
