"""
WinZapp Notification Manager
-----------------------------
Sends native Windows 11 toast notifications for incoming messages.

Design decisions:
  - Uses windows-toasts (WinRT-based) for proper Win11 notifications.
  - Sets toast.audio = silent=True and plays message_background.ogg manually
    so the default Windows notification sound is suppressed.
  - Uses InteractableWindowsToaster so the quick-reply TextBox works and
    activations (click / reply) call back into the running Python process.
  - Only ever ONE WinZapp toast exists at a time: every notification uses the
    same tag/group and the previous one is explicitly removed before the new
    one is shown.  Windows otherwise *queues* banners it could not display —
    with the screen off or during Focus Assist they all pop in sequence the
    moment the machine wakes, which is what users hit as "a pile of
    notifications appears at once when I touch the keyboard".  The worker also
    coalesces anything still waiting in its own queue, so a burst of messages
    produces one current banner rather than a backlog to sit through.
  - SetCurrentProcessExplicitAppUserModelID("WinZapp") (called in main.py)
    ensures that Windows displays "WinZapp" — not the exe filename — as the
    sender inside the notification.
  - The toast is the ONLY announcement a backgrounded message gets: every
    screen reader reads the banner itself, so also speaking it through
    accessible_output2 delivers the message twice.  AO2 is a strict fallback
    for when no banner will appear — see should_speak_background_message()
    and announce_background_message() below.
  - A single long-lived worker thread owns the Toaster object so that WinRT
    COM objects are always created and used on the same thread, avoiding the
    [WinError -2147417842] RPC_E_WRONG_THREAD error that occurs when the
    toaster is created in one thread and show_toast() called in another.
"""

import ctypes
import logging
import os
import queue
import sys
import threading
import time
import uuid
import wx
from app_paths import _is_frozen
from core.i18n import I18n
from core.mention_all import says_everyone
from core.view_once import VIEW_ONCE_UNAVAILABLE_TYPE
from core.sticker_sound import label_key
from core.commerce import message_label as commerce_message_label
from core.message_queue import PendingMessage
from core.utils import has_binary_signature, link_preview_text, is_voice_message, video_label


def _notif_duration(seconds) -> str:
    """Format seconds as M:SS or H:MM:SS for notification body."""
    try:
        s = int(seconds or 0)
    except (TypeError, ValueError):
        return "0:00"
    h   = s // 3600
    m   = (s % 3600) // 60
    sec = s % 60
    if h > 0:
        return f"{h}:{m:02d}:{sec:02d}"
    return f"{m}:{sec:02d}"


def _notif_filesize(size_bytes, decimal_separator=".") -> str:
    """Format bytes as human-readable size."""
    try:
        size = int(size_bytes or 0)
    except (TypeError, ValueError):
        return ""
    sep = decimal_separator
    if size < 1024:
        return f"{size} B"
    elif size < 1024 ** 2:
        return f"{size / 1024:.1f}".replace(".", sep) + " KB"
    else:
        return f"{size / (1024 ** 2):.2f}".replace(".", sep) + " MB"


def _extract_context_info(msg: dict) -> dict:
    """Return the first non-empty contextInfo found anywhere in the message."""
    ctx = msg.get("contextInfo")
    if ctx and isinstance(ctx, dict):
        return ctx
    msg_obj = msg.get("message") or {}
    for sub_key in ("extendedTextMessage", "audioMessage", "imageMessage",
                    "videoMessage", "documentMessage", "stickerMessage",
                    "contactMessage", "locationMessage"):
        sub = msg_obj.get(sub_key)
        if sub and isinstance(sub, dict):
            ctx = sub.get("contextInfo")
            if ctx and isinstance(ctx, dict):
                return ctx
    return {}


def _extract_msg_text(msg: dict) -> str:
    """Return the plain text body of a message (used for @all pattern detection)."""
    msg_obj = msg.get("message") or {}
    text = msg_obj.get("conversation") or ""
    if not text:
        text = (msg_obj.get("extendedTextMessage") or {}).get("text") or ""
    if has_binary_signature(text):
        return ""
    return text


def _build_notif_prefix(msg: dict, main_window, i18n) -> str:
    """
    Return the appropriate context prefix for a toast notification title:
      notif_replied_to_you  — this message quotes one of the user's own messages
      notif_mentioned_you   — the user is directly @mentioned
      notif_mentioned_all   — @all / @todos / @everyone was used
      ''                    — no special context
    Only the first matching condition is returned (reply takes priority).
    """
    ctx = _extract_context_info(msg)
    if not ctx:
        return ""

    my_jid   = getattr(main_window, "my_jid", "")
    my_phone = my_jid.split("@")[0] if my_jid else ""

    # ── Reply to me? ──────────────────────────────────────────────────────────
    stanza_id = ctx.get("stanzaId", "")
    if stanza_id:
        # participant = JID of whoever sent the quoted message
        participant = (ctx.get("participant") or ctx.get("quotedParticipant") or "")
        remote_jid  = msg.get("key", {}).get("remoteJid", "")
        is_group    = remote_jid.endswith("@g.us")

        if my_jid:
            p_phone = participant.split("@")[0] if participant else ""
            replied_to_me = (
                participant == my_jid               # exact JID match
                or (p_phone and p_phone == my_phone)  # phone prefix match
                # In a private chat, participant may be absent — any reply comes from them to us
                or (not participant and not is_group)
            )
            if replied_to_me:
                return i18n.t("notif_replied_to_you")

    # ── Mentions ──────────────────────────────────────────────────────────────
    mentioned = ctx.get("mentionedJid") or []
    if not mentioned:
        return ""

    # @all / @todos / @everyone — check text for the keyword
    text = _extract_msg_text(msg)
    if says_everyone(text, i18n.t("mention_all_keyword")):
        return i18n.t("notif_mentioned_all")

    # Direct @mention of the user
    if my_jid and my_phone:
        for m_jid in mentioned:
            if m_jid == my_jid or m_jid.split("@")[0] == my_phone:
                return i18n.t("notif_mentioned_you")

    return ""


def format_notification_body(msg: dict, main_window, i18n) -> str:
    """
    Build a compact notification body for any supported message type.
    Mirrors the display logic in ConversationsPanel._get_message_content
    but uses compact duration (M:SS) and avoids i18n verbose duration strings.
    """
    msg_type = msg.get("messageType", "conversation")
    msg_obj  = msg.get("message") or {}
    sep      = i18n.t("decimal_separator")
    from core.business_message_content import TYPES, business_message_text
    if msg_type in TYPES:
        return business_message_text(msg, i18n)

    if not isinstance(msg_obj, dict):
        return i18n.t("notif_unsupported")

    # ── Order, or a seller's follow-up to one (core/commerce.py) ──────────────
    commerce_text = commerce_message_label(msg, i18n)
    if commerce_text is not None:
        return commerce_text

    # ── Text ──────────────────────────────────────────────────────────────────
    if msg_type == "conversation":
        text = msg_obj.get("conversation") or ""
        return i18n.t("notif_unsupported") if has_binary_signature(text) else text

    if msg_type == "extendedTextMessage":
        ext  = msg_obj.get("extendedTextMessage") or {}
        text = ext.get("text") or ""
        if has_binary_signature(text):
            return i18n.t("notif_unsupported")
        mentioned = (
            (msg.get("contextInfo") or {}).get("mentionedJid")
            or (msg_obj.get("contextInfo") or {}).get("mentionedJid")
            or ext.get("contextInfo", {}).get("mentionedJid")
            or []
        )
        for jid in mentioned:
            if main_window and main_window._is_self_jid(jid):
                # "Como se referir a mim?": the same word the message list
                # shows, not a fixed "eu" that ignored the setting.
                name = main_window.self_reference_label()
            else:
                name = _resolve_participant_name(jid, "", main_window)
            
            lid_local = jid.rsplit("@", 1)[0]
            _lid_map = getattr(main_window, "_lid_to_phone", {})
            phone_jid = _lid_map.get(jid, "") if jid.endswith("@lid") else ""
            phone = phone_jid.split("@")[0] if phone_jid else jid.split("@")[0]
            
            placeholder = None
            if f"@{lid_local}" in text:
                placeholder = lid_local
            elif phone and f"@{phone}" in text:
                placeholder = phone
                
            if not placeholder:
                continue
                
            if name and name != placeholder and name != jid:
                text = text.replace(f"@{placeholder}", f"@{name}", 1)

        # Link preview (title/description WhatsApp itself generated for the
        # URL): the exact same rendering ConversationsPanel._get_message_content()
        # uses for the message list, shared through link_preview_text() so a
        # link reads the same whether it shows up in the list or in the toast
        # banner. Without it the toast only ever showed the raw pasted URL,
        # never what it was a preview of.
        return link_preview_text(ext, text, main_window)

    # ── Audio ─────────────────────────────────────────────────────────────────
    if msg_type == "audioMessage":
        audio = msg_obj.get("audioMessage") or {}
        dur   = _notif_duration(audio.get("seconds"))
        # user_interface.voice_message_mode, the same setting the message list,
        # the chat-list preview and the quoted-message preview already read.
        # This branch used to answer "voice message" for every audioMessage
        # unconditionally, so a plain audio file was announced as a voice note
        # in the toast while the conversation itself called it an audio file,
        # and nothing the user could pick in Settings changed it. A toast is
        # often the ONLY announcement a backgrounded message gets (see this
        # module's header: speaking it through AO2 as well would deliver the
        # message twice), which makes it the worst place for that label to be
        # the one that disagrees.
        #
        # main_window is None in tests and reachable as None here, so the read
        # is defensive; the fallback matches DEFAULT_SETTINGS deliberately, and
        # test_voice_vs_audio_distinction scans for a fallback that drifts.
        settings = getattr(main_window, "settings", None) if main_window else None
        ui = settings.get("user_interface", {}) if isinstance(settings, dict) else {}
        if not isinstance(ui, dict):
            ui = {}
        vm_mode = ui.get("voice_message_mode", "voice_message")
        if vm_mode == "voice_message" and not is_voice_message(msg):
            return f"{i18n.t('notif_audio')} ({dur})"
        return f"{i18n.t('notif_voice_message')} ({dur})"

    # ── Video ─────────────────────────────────────────────────────────────────
    if msg_type == "videoMessage":
        video = msg_obj.get("videoMessage") or {}
        if video.get("gifPlayback"):
            return i18n.t("sticker")
        dur = _notif_duration(video.get("seconds"))
        vlabel = video_label(video, i18n)
        if dur and dur != "0:00":
            return f"{vlabel} ({dur})"
        return vlabel

    # ── Image ─────────────────────────────────────────────────────────────────
    if msg_type == "imageMessage":
        img     = msg_obj.get("imageMessage") or {}
        caption = (img.get("caption") or "").strip()
        if caption:
            return f"{i18n.t('photo')}: {caption}"
        return i18n.t("photo_no_caption")

    # ── Document ──────────────────────────────────────────────────────────────
    if msg_type == "documentMessage":
        doc      = msg_obj.get("documentMessage") or {}
        filename = doc.get("fileName") or doc.get("title") or i18n.t("document")
        size_str = _notif_filesize(doc.get("fileLength"), sep)
        if size_str:
            return f"{i18n.t('document')}: {filename}, {size_str}"
        return f"{i18n.t('document')}: {filename}"

    # ── Sticker ───────────────────────────────────────────────────────────────
    if msg_type == "stickerMessage":
        return i18n.t(label_key(msg_obj.get("stickerMessage")))

    # ── Sticker pack shared in the chat ───────────────────────────────────────
    if msg_type == "stickerPackMessage":
        from core.stickers import sticker_pack_line
        return sticker_pack_line(msg_obj.get("stickerPackMessage"), i18n)

    # ── View once (only on the phone — core/view_once.py) ─────────────────────
    if msg_type == VIEW_ONCE_UNAVAILABLE_TYPE:
        return i18n.t("view_once_message")

    # ── Channel invitation ────────────────────────────────────────────────────
    from core import channel_invites, group_invites
    if msg_type in channel_invites.INVITE_TYPES:
        return channel_invites.row_text(i18n, msg)
    if msg_type in group_invites.INVITE_TYPES:
        return group_invites.row_text(i18n, msg)

    # ── Contact ───────────────────────────────────────────────────────────────
    if msg_type == "contactMessage":
        contact = msg_obj.get("contactMessage") or {}
        name = contact.get("displayName") or ""
        vcard = contact.get("vcard") or ""

        if not name or "BEGIN:VCARD" in name:
            vcard_to_parse = name if "BEGIN:VCARD" in name else vcard
            parsed_name = ""
            for line in vcard_to_parse.splitlines():
                if line.startswith("FN:"):
                    parsed_name = line[3:].strip()
                    break
            if parsed_name:
                name = parsed_name
            else:
                name = i18n.t("unknown_contact")

        return i18n.t("contact_message").format(name=name)

    if msg_type == "contactsArrayMessage":
        arr = msg_obj.get("contactsArrayMessage") or {}
        contacts = arr.get("contacts") or []
        return i18n.t("contacts_count").format(count=len(contacts))

    # ── Location ──────────────────────────────────────────────────────────────
    if msg_type in ("locationMessage", "liveLocationMessage"):
        return i18n.t("notif_location")

    # ── Event (core/events.py) ─────────────────────────────────────────────────
    if msg_type == "eventMessage":
        name = ((msg_obj.get("eventMessage") or {}).get("name") or "").strip()
        return i18n.t("notif_event").format(name=name) if name else i18n.t("event_label")

    # ── Poll ──────────────────────────────────────────────────────────────────
    if msg_type in ("pollCreationMessage", "pollCreationMessageV2", "pollCreationMessageV3", "pollUpdateMessage"):
        poll = (
            msg_obj.get("pollCreationMessage")
            or msg_obj.get("pollCreationMessageV2")
            or msg_obj.get("pollCreationMessageV3")
            or {}
        )
        name = (poll.get("name") or "").strip()
        return i18n.t("notif_poll").format(name=name) if name else i18n.t("notif_poll_no_name")

    # ── Replies to business messages ──────────────────────────────────────────
    if msg_type == "buttonsResponseMessage":
        btn = msg_obj.get("buttonsResponseMessage") or {}
        return btn.get("selectedDisplayText") or i18n.t("interactive_reply")

    if msg_type == "listResponseMessage":
        lst = msg_obj.get("listResponseMessage") or {}
        return (
            lst.get("title")
            or (lst.get("singleSelectReply") or {}).get("selectedRowId")
            or i18n.t("list_reply")
        )

    # ── Reaction ──────────────────────────────────────────────────────────────
    if msg_type == "reactionMessage":
        reaction = msg_obj.get("reactionMessage") or {}
        emoji    = reaction.get("text") or ""
        return i18n.t("notif_reaction").format(emoji=emoji)

    # ── Fallback ──────────────────────────────────────────────────────────────
    # Logged so a future report of a raw, untranslated messageType showing
    # up in a notification (e.g. a view-once/ephemeral audio wrapper, which
    # arrives under a DIFFERENT outer messageType than "audioMessage"
    # itself and isn't unwrapped by any branch above) can be traced to the
    # exact type instead of only reproducing "some notification looks wrong".
    logging.info("[format_notification_body] unhandled messageType=%r", msg_type)
    return i18n.t("notif_unsupported")


def _resolve_participant_name(p_jid: str, push_name: str, main_window) -> str:
    """
    Return the best display name for a group participant.
    Priority: saved contact/chat name → WhatsApp pushName → phone number.
    """
    from core.utils import format_number, is_phone_like
    if p_jid:
        candidates = [p_jid]
        local = p_jid.rsplit("@", 1)[0]
        lid_to_phone = getattr(main_window, "_lid_to_phone", {})
        if p_jid.endswith("@lid"):
            phone = lid_to_phone.get(p_jid, "")
            if phone:
                candidates.append(phone)
                candidates.append(phone.rsplit("@", 1)[0] + "@c.us")
        elif p_jid.endswith("@s.whatsapp.net"):
            candidates.append(local + "@c.us")
            lid = getattr(main_window, "_phone_to_lid", {}).get(p_jid, "")
            if lid:
                candidates.append(lid)
        elif p_jid.endswith("@c.us"):
            candidates.append(local + "@s.whatsapp.net")

        for cjid in candidates:
            p_chat = (
                main_window.chats.get(cjid)
                or main_window.contacts.get(cjid)
                # Falls back to the Brazilian 8/9-digit interchangeable form
                # (e.g. a contact saved as 551199999999 while the message
                # arrives as 5511999999999) — a plain dict lookup above
                # misses that and used to show the raw number instead of the
                # saved contact name for these participants.
                or main_window._get_contact_tolerant(cjid)
                or {"remoteJid": cjid}
            )
            saved = main_window._resolve_contact_name(p_chat)
            if saved:
                return saved

    if push_name and not is_phone_like(push_name):
        return push_name

    ppm = getattr(main_window, "_presence_pushname_map", {})
    if p_jid:
        for cjid in candidates:
            pname = (ppm.get(cjid) or "").strip()
            if pname and not pname.isdigit() and not is_phone_like(pname):
                return pname

    if p_jid:
        if not p_jid.endswith("@lid"):
            return format_number(p_jid)
        phone = lid_to_phone.get(p_jid, "")
        if phone:
            return format_number(phone)
    return ""


def format_foreground_sender(msg: dict, main_window, i18n) -> str:
    """
    Sender label for foreground (scenario 1 — active conversation).
    Private chat  → sender name only.
    Group message → participant name only (no group name).
    """
    from core.utils import format_number
    from core.message_sender_labels import message_sender_label
    key        = msg.get("key", {})
    remote_jid = key.get("remoteJid", "")
    push_name  = msg.get("pushName", "")

    if remote_jid.endswith("@g.us"):
        p_jid = key.get("participant") or msg.get("participant") or ""
        if (not p_jid or p_jid.endswith("@g.us")) and push_name and push_name.isdigit():
            p_jid = f"{push_name}@s.whatsapp.net"
        label = _resolve_participant_name(p_jid, push_name, main_window) or i18n.t("unnamed_participant") or "Participante sem nome"
        return message_sender_label(label, msg, main_window, i18n)

    chat = main_window.chats.get(remote_jid) or {"remoteJid": remote_jid}
    label = (
        main_window._resolve_contact_name(chat)
        or _resolve_participant_name(remote_jid, push_name, main_window)
        or format_number(remote_jid)
    )
    return message_sender_label(label, msg, main_window, i18n)


def format_foreground_message(msg: dict, main_window, i18n, body: str) -> str:
    """Open-chat announcement, without punctuation for a hidden sender."""
    sender = format_foreground_sender(msg, main_window, i18n)
    from core.message_sender_labels import hide_unnamed_sender_numbers_enabled
    hidden = not sender and hide_unnamed_sender_numbers_enabled(
        getattr(main_window, "settings", None)
    )
    return body if hidden else f"{sender}: {body}"


def format_toast_unread_suffix(unread_count: int, i18n) -> str:
    """Return the '✉️ N mensagens não lidas' line WhatsApp appends to the end
    of its own toast notifications, for the conversation the message arrived
    in. Toast-only — never shown in the foreground sound/AO2 announcements.

    Returns "" for a genuinely-zero count — callers treat an empty string as
    "omit this line" (see _dispatch()'s `if unread_suffix else` check).
    `count <= 1` used to fold 0 into the same "1 unread" singular branch as
    a real single unread message, so this line showed up on every toast
    that had a synced (but possibly zero) unread count — reported live as
    a reaction to your own already-read message still announcing "1 não
    lida" with no unread message actually behind it.
    """
    count = int(unread_count or 0)
    if count <= 0:
        return ""
    if count == 1:
        text = i18n.t("unread_sep_singular")
    else:
        text = i18n.t("unread_sep_plural").format(count=count)
    return f"✉️ {text}"


def format_locked_notification(unread_count: int, i18n, app_name="WinZapp") -> tuple[str, str]:
    """Privacy-preserving title/body for a locked conversation.

    The count belongs to the originating chat, not the account-wide total.
    Contact/group names and message content deliberately never enter either
    returned string.
    """
    count = max(1, int(unread_count or 0))
    if count == 1:
        body = i18n.t("chat_lock_notification_singular")
    else:
        body = i18n.t("chat_lock_notification_plural").format(count=count)
    return app_name or "WinZapp", body


# The SOUND_EVENTS key a reaction to one of your messages queues with.
REACTION_SOUND_EVENT = "reaction_received"
# ... and someone else's edit of a message (main_window/edit_alerts.py).
EDIT_SOUND_EVENT = "message_edited_background"
# A banner only: the virtual buffer has already played the message's sound and
# said it (main_window/virtual_buffer_speech.py), so no sound and no spoken
# stand-in for a banner Windows could not show.
SILENT_SOUND_EVENT = "silent"


def reaction_notifications_enabled(settings) -> bool:
    """Settings > Notifications > "Notify reactions to your messages" (on by
    default, issue #922). Off, a reaction to one of your messages is neither
    spoken, played nor shown in a notification; it still appears on the
    message and in the chat list."""
    return ((settings or {}).get("general") or {}).get("notify_reactions", True) is not False


def reaction_silenced_now(main_window, remote_jid: str) -> bool:
    """Whether a queued reaction's chat was locked, muted or archived while
    it waited. The predicates only read dicts, so this runs off the wx thread
    too; Windows' and the Mac's _dispatch share it so they cannot drift."""
    return any(
        getattr(main_window, check, lambda _jid: False)(remote_jid)
        for check in ("is_chat_locked", "is_chat_muted", "is_chat_archived")
    )


#: Which name a group toast leads with (Settings > General > Notifications):
#: "participant" — "Gustavo in WinZapp Developers" (what WinZapp always did);
#: "group" — "WinZapp Developers, Gustavo" (the official WhatsApp Desktop
#: order). It shapes the text of a toast only, never what the screen reader
#: announces while the window is active.
GROUP_TOAST_ORDERS = ("participant", "group")
DEFAULT_GROUP_TOAST_ORDER = "participant"


def group_toast_order(settings) -> str:
    """The configured order; anything unknown reads as the default."""
    value = ((settings or {}).get("general") or {}).get("group_toast_order")
    return value if value in GROUP_TOAST_ORDERS else DEFAULT_GROUP_TOAST_ORDER


def format_group_notification_base(participant: str, group: str, order: str,
                                   i18n) -> str:
    """'Participant in Group', or 'Group, Participant' for order "group"."""
    template = (i18n.t("notif_in_group_group_first") if order == "group"
                else i18n.t("notif_in_group"))
    return template.format(participant=participant, group=group)


def format_notification_title(msg: dict, main_window, i18n,
                              toast: bool = False) -> str:
    """
    Build the notification title for a toast notification.

    Private chat  → [prefix] sender name
    Group message → [prefix] 'Participant em GroupName' (or 'GroupName,
    Participant' when *toast* is True and the user picked group first; the
    spoken announcement of a message never changes order).

    prefix is one of notif_replied_to_you / notif_mentioned_you /
    notif_mentioned_all, or absent when none of those conditions apply.
    """
    from core.utils import format_number

    key        = msg.get("key", {})
    remote_jid = key.get("remoteJid", "")
    push_name  = msg.get("pushName", "")

    if remote_jid.endswith("@g.us"):
        chat = main_window.chats.get(remote_jid) or {"remoteJid": remote_jid}
        # _resolve_contact_name() always returns None for a group (its own
        # docstring: "Groups are skipped") — calling it here was dead code.
        # chat.get("name", "") alone also misses WPPConnect's raw chat shape,
        # which nests a group's real name under groupMetadata.subject rather
        # than a flat "name"/"subject" key (see _group_name_from_chat_dict()'s
        # own docstring) — routine right after a fresh pairing, before
        # WhatsApp Web finishes hydrating group metadata. Without this, a
        # notification could say "Grupo sem nome" for a group whose name the
        # chat list itself already displays correctly via the same fallback.
        group_name = (
            chat.get("name", "")
            or main_window._group_name_from_chat_dict(chat)
            or chat.get("pushName", "")
        )
        if not group_name or not group_name.strip():
            group_name = i18n.t("unknown_group") or "Grupo sem nome"

        # Resolve participant name — saved name takes priority over pushName
        p_jid = key.get("participant") or msg.get("participant") or ""
        if (not p_jid or p_jid.endswith("@g.us")) and push_name and push_name.isdigit():
            p_jid = f"{push_name}@s.whatsapp.net"
        participant_name = _resolve_participant_name(p_jid, push_name, main_window)
        if not participant_name:
            participant_name = i18n.t("unnamed_participant") or "Participante sem nome"
        order = (group_toast_order(getattr(main_window, "settings", None))
                 if toast else DEFAULT_GROUP_TOAST_ORDER)
        base = format_group_notification_base(
            participant_name, group_name, order, i18n)
    else:
        chat = main_window.chats.get(remote_jid) or {"remoteJid": remote_jid}
        # format_number(remote_jid) must NEVER run on a bare, unresolved
        # @lid: a LID's digits are an internal WhatsApp identifier, not a
        # phone number, and formatting them as one produced notifications
        # reading "Nova mensagem de 133041125077153" — meaningless to the
        # user and not even a real phone number they could recognize.
        # _resolve_participant_name() already refuses to do this (an
        # unresolved @lid makes it return "" rather than format the raw
        # digits), so only fall through to format_number() for a JID that
        # is actually phone-shaped; otherwise show "Contato sem nome",
        # exactly like the chat list already does when it can't name a chat.
        can_format_as_phone = (
            remote_jid.endswith(("@s.whatsapp.net", "@c.us"))
            or remote_jid in getattr(main_window, "_lid_to_phone", {})
        )
        base = (
            main_window._resolve_contact_name(chat)
            or _resolve_participant_name(remote_jid, push_name, main_window)
            or (format_number(remote_jid) if can_format_as_phone else "")
            or i18n.t("unknown_contact")
        )

    prefix = _build_notif_prefix(msg, main_window, i18n)
    title = f"{prefix} {base}" if prefix else base

    # Multi-account: a toast is an ASYNC alert whose source (which account) is
    # otherwise ambiguous, so lead with the account name (plan Zad 4.4 / GPT r4
    # #10 — prefix async alerts, NOT every message). Single/legacy account has
    # account_name == "WinZapp" (or unset) → no prefix. With a single connected
    # account the name is redundant → no prefix either.
    acc_name = getattr(main_window, "account_name", None)
    if (acc_name and acc_name != "WinZapp"
            and getattr(main_window, "_is_multi_account", lambda: False)()):
        title = f"[{acc_name}] {title}"
    return title


#: How much a background notification says (Settings > General, issue #258):
#: "full" — chat or group name and the message (what WinZapp always did);
#: "name" — the name only, the text replaced by a neutral line;
#: "sound" — the sound alone, no banner and nothing spoken.
NOTIFICATION_CONTENT_LEVELS = ("full", "name", "sound")
DEFAULT_NOTIFICATION_CONTENT = "full"


def notification_content_level(settings) -> str:
    """The configured level; anything unknown reads as the default, so a
    hand-edited or future value never silences notifications by accident."""
    value = ((settings or {}).get("general") or {}).get("notification_content")
    return value if value in NOTIFICATION_CONTENT_LEVELS else DEFAULT_NOTIFICATION_CONTENT


def background_notification_content(level: str, title: str, body: str,
                                    hidden_body: str):
    """The (title, body) a background notification carries at *level*, or
    None when it is sound only. *hidden_body* is the neutral line ("New
    message", "New reaction") that stands in for the text at "name"."""
    if level == "sound":
        return None
    if level == "name":
        return title, hidden_body
    return title, body


def should_speak_background_message(settings, has_notification_manager: bool) -> bool:
    """Whether a backgrounded message needs its own AO2 announcement.

    True only when no Windows toast will even be *attempted* for it: the user
    turned the tray icon off (which switches toasts off with it), or there is
    no NotificationManager on the window at all.

    Whenever a toast is attempted the banner IS the announcement — every
    screen reader reads it — so speaking the same text through AO2 as well
    delivers the message twice.  The remaining case, "a toast was attempted
    but no banner ever reached the screen", is decided where the outcome is
    actually known rather than guessed at here: see
    NotificationManager._dispatch(), which falls back to speaking it itself.
    """
    if not settings.get("general", {}).get("show_tray_icon", True):
        return True
    return not has_notification_manager


def announce_background_message(main_window, i18n, title: str, body: str) -> None:
    """Speak an incoming background message through accessible_output2.

    This is a FALLBACK, never a companion to the Windows toast.  Every screen
    reader (NVDA, JAWS, Narrator) reads the toast banner itself, so speaking
    the same text through AO2 as well makes a backgrounded message arrive
    twice: once as "Nova mensagem de X: ..." straight from AO2 and again as
    the reader works through the banner Windows just put on screen.  Reported
    live as exactly that double announcement.

    So this is only called when no banner will be shown at all — the toast
    system failed to initialise, ``show_toast()`` itself raised, or the user
    turned the tray icon off (which switches toasts off with it).  Without it
    a blind user with WinZapp in the background would be left with nothing
    but the sound cue and no way to learn who wrote what.

    Honours the same ``speak_other_conv_messages`` setting as the
    window-active/different-conversation announcement in
    ``MainWindow.on_new_message()`` — a backgrounded window is that same
    "not what the user is looking at right now" case, just more so.

    Safe to call from any thread: the AO2 call is marshalled onto the wx main
    thread.
    """
    # Do Not Disturb silences the spoken announcement as well as the sound.
    # For a user on a screen reader this announcement *is* the notification —
    # honouring DND for the sound alone would have left the app talking over a
    # Do Not Disturb the user had deliberately turned on. Both halves are
    # gated, and only here, on the background path: main.py returns before
    # reaching any of this while the window is active, so a message in the open
    # conversation still speaks under DND.
    from core.quiet_hours import is_quiet_hours_active
    if is_quiet_hours_active():
        return
    try:
        speech = getattr(main_window, "settings", {}).get("speech_content", {})
        if not speech.get("speak_other_conv_messages", True):
            return
        spoken = i18n.t("fg_new_msg").format(name=title)
        if body:
            spoken += f": {body}"
        wx.CallAfter(main_window.output, spoken)
    except Exception as e:
        print(f"[NotificationManager] fallback announcement failed: {e}")


_ERROR_INSUFFICIENT_BUFFER = 122


def packaged_process_aumid(kernel32=None) -> str:
    """The AUMID Windows gave this process when it runs inside a package, or "".

    Python from the Microsoft Store is an MSIX package, and so is every venv
    created from it: the process carries the package's identity. A toast
    notifier created for "WinZapp" there becomes "<package>!WinZapp", an app
    the package's manifest does not declare -- Windows accepts every toast
    and shows none. Measured 2026-09-23 running from source: the sound played,
    show_toast() returned in ~15 ms with no error, no banner ever appeared, and
    the notification settings held a "PythonSoftwareFoundation.Python.3.13_
    qbz5n2kfra8p0!WinZapp" entry. The process's own AUMID ("...!Python") is a
    declared app, so its toasts are shown.
    """
    try:
        from ctypes import wintypes
        get_aumid = (kernel32 or ctypes.WinDLL("kernel32")).GetCurrentApplicationUserModelId
        length = wintypes.UINT(0)
        # Unpackaged processes answer APPMODEL_ERROR_NO_APPLICATION (15703).
        if get_aumid(ctypes.byref(length), None) != _ERROR_INSUFFICIENT_BUFFER:
            return ""
        buffer = ctypes.create_unicode_buffer(length.value)
        if get_aumid(ctypes.byref(length), buffer) != 0:
            return ""
        return buffer.value
    except Exception:
        return ""


def toaster_aumid_candidates(app_id: str, fallback: str, packaged_aumid: str = "") -> list:
    """AUMIDs to build the toaster with, in order of preference.

    Creating a notifier for an AUMID Windows will never display succeeds just
    the same, so the list cannot rely on failures to fall through: a packaged
    process has to START with its own AUMID (see packaged_process_aumid()).
    """
    candidates = [packaged_aumid] if packaged_aumid else []
    for aumid in (app_id, fallback):
        if aumid and aumid not in candidates:
            candidates.append(aumid)
    return candidates


def hide_group_banners(history_items, notifier, group: str) -> int:
    """Dismiss the on-screen banner of every toast of ``group``.

    Removing a toast from the notification history takes it out of the
    notification area but does not reliably dismiss a banner still showing:
    the next toast then waited, queued behind that banner, until it timed
    out (several seconds). ``ToastNotifier.hide`` is what dismisses it.
    Best effort: a failure on one toast never stops the others. Returns how
    many were hidden.
    """
    hidden = 0
    for item in list(history_items or ()):
        try:
            if getattr(item, "group", None) != group:
                continue
            notifier.hide(item)
            hidden += 1
        except Exception:
            continue
    return hidden


class _ClearRequest:
    """Queue item: remove the toast shown for ``jid`` (its chat was read)."""

    __slots__ = ("jid",)

    def __init__(self, jid: str):
        self.jid = jid


class NotificationManager:
    """Manages Windows 11 toast notifications for incoming WinZapp messages."""

    APP_ID    = "WinZapp"
    TOAST_TAG = "winzapp_active"
    TOAST_GRP = "winzapp_msgs"
    # ToastDuration.Short keeps a banner on screen for ~5s. A little safety
    # margin past that (Windows' own dismiss timing isn't perfectly exact)
    # before we stop bothering to clear it first — see _last_shown_at.
    _TOAST_LIKELY_GONE_SECONDS = 8
    # How long _coalesce_pending() waits for a near-simultaneous second
    # notification before committing to dispatch the one it already has.
    # Reported live: two messages arriving within the same instant (e.g. two
    # chats both getting a message in the same live burst) raced past
    # _coalesce_pending() as it stood — it only ever looked at whatever was
    # ALREADY sitting in the queue at that exact moment, a window measured in
    # microseconds. The first one nearly always won that race, started its
    # show_toast()/remove_toast_group() WinRT/COM round-trip (occasionally
    # slow for reasons outside this app's control — the Windows notification
    # platform itself can stall for seconds under load), and the second sat
    # queued behind it the whole time instead of super­seding it — the exact
    # opposite of the "newest wins" behaviour this coalescing exists for.
    # This settle window is deliberately short: it only has to outlast the
    # gap between two calls to send() that both trace back to the same live
    # event burst, not create a perceptible delay for a single message.
    _COALESCE_SETTLE_SECONDS = 0.2

    def __init__(self, main_window):
        self.main_window = main_window
        self.i18n = I18n(main_window)
        self.i18n.get_language()
        self._toaster      = None
        self._interactable = False
        # Last toast handed to Windows, kept so it can be removed before the
        # next one is shown (see _clear_active_toasts).  Touched only by the
        # worker thread.
        self._last_toast   = None
        # Chat the toast above was shown for, so reading that chat in the app
        # can take its banner out of the notification area (clear_for_chat).
        self._last_toast_jid = None
        # Chats read while their toast still waited in the queue (worker only).
        self._skip_jids = set()
        # monotonic() timestamp of the last show_toast() call, or None.  Lets
        # _dispatch() skip _clear_active_toasts()'s blocking WinRT/COM
        # round-trip when the previous toast has almost certainly already
        # auto-dismissed on its own (see _TOAST_LIKELY_GONE_SECONDS) — that
        # round-trip was sitting in front of every single show_toast() call
        # even when there was nothing to clear, which is real, measurable
        # latency between "message arrived" and the banner actually
        # appearing on screen. Touched only by the worker thread.
        self._last_shown_at = None
        # Register the AUMID on the main thread before starting the worker so
        # the registry key exists before any WinRT notifier is created.
        self._register_aumid_registry()
        # Queue consumed by a single long-lived worker thread so that the
        # WinRT/COM toaster object is always created and used in the same
        # thread (avoids [WinError -2147417842] RPC_E_WRONG_THREAD).
        self._queue  = queue.Queue()
        self._thread = threading.Thread(target=self._worker_loop, daemon=True, name="notification_manager-worker_loop")
        self._thread.start()

    # ── Worker thread (owns the toaster for its whole lifetime) ───────────────

    def _worker_loop(self):
        """Long-lived thread: creates the toaster once, then drains the queue."""
        self._setup_toaster()
        while True:
            item = self._queue.get()
            if item is None:
                break
            if isinstance(item, _ClearRequest):
                self._remove_toast_for_chat(item.jid)
                continue
            self._skip_jids = set()
            item, dropped = self._coalesce_pending(item)
            if item is None:
                break
            if self._chat_key(item[2]) in self._skip_jids:
                # Its chat was read while it waited in the queue.
                continue
            if dropped:
                print(f"[NotificationManager] coalesced {dropped} queued toast(s)")
            title, body, remote_jid, msg_key, queued_at, *sound_events = item
            waited = time.monotonic() - queued_at
            started = time.monotonic()
            self._dispatch(title, body, remote_jid, msg_key,
                           sound_event=sound_events[0] if sound_events else None)
            logging.info(
                "[notif-timing] %s: %.0fms queued + %.0fms dispatch = %.0fms "
                "from send() to on screen.",
                remote_jid, waited * 1000, (time.monotonic() - started) * 1000,
                (time.monotonic() - queued_at) * 1000,
            )

    def _coalesce_pending(self, item):
        """Collapse everything already queued (plus anything that arrives in
        the next _COALESCE_SETTLE_SECONDS) down to the newest notification.

        If more notifications piled up while the toaster was busy (a reconnect
        delivering a burst of messages, say), only the most recent one is worth
        showing — the rest would queue up behind it and be displayed one after
        another, which is the behaviour being fixed.  Anything dropped here is
        still reflected in the app's unread state and chat list.

        Two phases: first drain whatever is ALREADY queued with no wait at all
        (a real backlog deserves no artificial delay — it's already there to
        be found). Only once that's empty do we wait, and only up to the one
        bounded settle window from the moment this method was called — not
        reset by each arrival — so two messages seconds apart still only cost
        a single _COALESCE_SETTLE_SECONDS, not one per message.

        Returns ``(item, dropped_count)``; item is None when a shutdown signal
        was found in the queue.
        """
        dropped = 0
        while True:
            try:
                newer = self._queue.get_nowait()
            except queue.Empty:
                break
            if newer is None:
                # Shutdown signal arrived mid-burst: honour it.
                return None, dropped
            if isinstance(newer, _ClearRequest):
                self._note_clear(item, newer)
                continue
            item = newer
            # A toast queued after the read is a genuinely new message.
            getattr(self, "_skip_jids", set()).discard(self._chat_key(item[2]))
            dropped += 1

        deadline = time.monotonic() + self._COALESCE_SETTLE_SECONDS
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return item, dropped
            try:
                newer = self._queue.get(timeout=remaining)
            except queue.Empty:
                return item, dropped
            if newer is None:
                return None, dropped
            if isinstance(newer, _ClearRequest):
                self._note_clear(item, newer)
                continue
            item = newer
            # A toast queued after the read is a genuinely new message.
            getattr(self, "_skip_jids", set()).discard(self._chat_key(item[2]))
            dropped += 1

    @staticmethod
    def _outer_exe_path() -> str:
        """Return the user-facing exe path (outer exe, not the Nuitka temp extraction)."""
        if sys.argv and sys.argv[0]:
            return os.path.abspath(sys.argv[0])
        return sys.executable

    @staticmethod
    def _register_aumid_registry():
        """Write HKCU\\SOFTWARE\\Classes\\AppUserModelId\\WinZapp to the registry.

        The windows-toasts library (and WinRT in general) requires the AUMID to be
        registered in the user-hive registry before a toast can be sent from an
        unpackaged app.  Installed builds have this key written by the NSIS
        installer; portable/zip builds have no installer, so we register it here
        at runtime.  Writing the same values twice is harmless.

        We use sys.argv[0] (not sys.executable) for the IconUri because in Nuitka
        onefile mode sys.executable points to the inner extracted exe in a temp
        directory, while sys.argv[0] always points to the user-visible outer exe.
        """
        try:
            import winreg
            key_path = r"SOFTWARE\Classes\AppUserModelId\WinZapp"
            with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, key_path,
                                    0, winreg.KEY_WRITE) as key:
                winreg.SetValueEx(key, "DisplayName", 0, winreg.REG_SZ, "WinZapp")
                if _is_frozen():
                    exe = sys.argv[0] if sys.argv and sys.argv[0] else sys.executable
                    winreg.SetValueEx(key, "IconUri", 0, winreg.REG_SZ,
                                      os.path.abspath(exe))
        except Exception as e:
            print(f"[NotificationManager] AUMID registry write failed: {e}")

    def _setup_toaster(self):
        # Ensure the AUMID is registered in the current-user registry so that
        # portable builds (which have no NSIS installer) can send toasts.
        self._register_aumid_registry()

        # Build a prioritised list of AUMID candidates to try.
        # _is_frozen() handles both PyInstaller (sys.frozen) and Nuitka (__compiled__).
        # Use sys.argv[0] as the exe fallback — in Nuitka onefile sys.executable
        # points to a temp-dir extraction; sys.argv[0] is the user-visible path.
        #
        # Both frozen and dev mode try the registered "WinZapp" AUMID first —
        # _register_aumid_registry() just above always writes that key's
        # DisplayName, regardless of frozen state. Dev mode used to skip
        # straight to sys.executable (the venv's own python.exe) instead,
        # an AUMID shared by every unrelated Python script run from that
        # same venv, with no registered DisplayName/icon of its own — the
        # "WinZapp" registry entry was simply never used. Reported live:
        # running from source, only the custom sound played and the toast
        # never appeared on screen at all (no exception anywhere) — Windows
        # can silently decline to show a banner for an AUMID it has no real
        # app identity for. The exe path stays as the fallback for whichever
        # step fails, same as frozen mode.
        if _is_frozen():
            fallback = self._outer_exe_path()
        else:
            fallback = sys.executable
        packaged = packaged_process_aumid()
        if packaged:
            logging.info("[NotificationManager] running inside a package; toasts "
                         "use its AUMID %s", packaged)
        candidates = toaster_aumid_candidates(self.APP_ID, fallback, packaged)

        for app_id in candidates:
            # Try interactable first (supports inline reply text box).
            try:
                from windows_toasts import InteractableWindowsToaster
                # Pass notifierAUMID explicitly — without it the library defaults
                # to cmd.exe's AUMID, which causes Windows to label the
                # notification as "Prompt de Comando" / "Command Prompt".
                self._toaster      = InteractableWindowsToaster(app_id, notifierAUMID=app_id)
                self._interactable = True
                print(f"[NotificationManager] interactable toaster ready (app_id={app_id!r})")
                return
            except Exception as e:
                print(f"[NotificationManager] InteractableWindowsToaster({app_id!r}) failed: {e}")
            # Fall back to basic toaster (no inline reply).
            try:
                from windows_toasts import WindowsToaster
                self._toaster = WindowsToaster(app_id)
                print(f"[NotificationManager] basic toaster ready (app_id={app_id!r})")
                return
            except Exception as e:
                print(f"[NotificationManager] WindowsToaster({app_id!r}) failed: {e}")

        print("[NotificationManager] toast system unavailable — all candidates failed")

    def _chat_key(self, jid) -> str:
        normalize = getattr(self.main_window, "_normalize_jid", None)
        try:
            return normalize(jid) if normalize and jid else (jid or "")
        except Exception:
            return jid or ""

    def _note_clear(self, held_item, request: "_ClearRequest"):
        """A chat was read while ``held_item`` is still waiting to be shown:
        remove what is on screen for it now and drop the held toast if it is
        for that same chat (called from _coalesce_pending, worker thread)."""
        self._remove_toast_for_chat(request.jid)
        skip = getattr(self, "_skip_jids", None)
        if skip is None:
            skip = self._skip_jids = set()
        key = self._chat_key(request.jid)
        if self._chat_key(held_item[2]) == key:
            skip.add(key)

    def _remove_toast_for_chat(self, jid: str):
        """Take the banner shown for ``jid`` out of the notification area.

        Worker thread only. Does nothing when the last toast belongs to another
        chat, so reading one chat never discards a different chat's alert.
        """
        last_jid = self._last_toast_jid
        if last_jid is None or self._chat_key(last_jid) != self._chat_key(jid):
            return
        self._clear_active_toasts()
        self._last_toast = None
        self._last_toast_jid = None

    def _clear_active_toasts(self):
        """Remove any WinZapp toast currently displayed or pending.

        Called from the worker thread only, right before showing a new toast,
        so exactly one notification of ours exists at any moment.  Every step is
        best-effort: the WinRT history calls raise when there is nothing to
        remove (or when the notification platform is unavailable), and that must
        never stop the new notification from being shown.
        """
        toaster = self._toaster
        if toaster is None:
            return
        # Dismiss a banner that is still on screen first; see hide_group_banners.
        try:
            from winrt.windows.ui.notifications import ToastNotificationManager
            hide_group_banners(
                ToastNotificationManager.history.get_history_with_id(toaster._AUMID),
                toaster.toastNotifier, self.TOAST_GRP,
            )
        except Exception:
            logging.debug("[NotificationManager] hiding the banner failed", exc_info=True)
        try:
            toaster.remove_toast_group(self.TOAST_GRP)
            return
        except Exception:
            pass
        # Older/basic toasters may not expose group removal — fall back to
        # removing the single tag we always reuse.
        try:
            last = self._last_toast
            if last is not None:
                toaster.remove_toast(last)
        except Exception:
            pass

    # Curated quick-reaction set for the toast's "Reagir" action — mirrors
    # the emojis WhatsApp's own official client offers from a notification
    # (a subset of the fuller picker in ConversationsPanel._on_menu_react,
    # which doesn't fit/isn't needed in a one-line toast dropdown).
    # Windows toasts realistically support ~5 actions total (buttons +
    # inputs combined) before the shell starts clipping/misbehaving — kept
    # to 2 so "1 reply input + 1 send button + N reaction buttons" has
    # comfortable margin.
    _TOAST_REACTIONS = ["👍", "❤️"]

    def _announce_unshown(self, title: str, body: str):
        """Speak a notification this dispatch produced no banner for.

        See announce_background_message() for why AO2 only ever speaks
        *instead of* the toast, never alongside it.
        """
        self.i18n.get_language()
        # At the "name" level the body is only the neutral line, and the
        # announcement already starts "New message from <name>". Only the
        # message line: a hidden reaction keeps "New reaction", or it would
        # be announced as a message that is not there.
        if body == self.i18n.t("notif_hidden_message"):
            body = ""
        announce_background_message(self.main_window, self.i18n, title, body)

    def _dispatch(self, title: str, body: str, remote_jid: str, msg_key: dict = None,
                  *, sound_event: str = None):
        # Do Not Disturb suppresses the whole background notification — banner,
        # sound and spoken announcement alike. Gating only the sound left the
        # banner popping up during a Do Not Disturb the user had deliberately
        # turned on, which is the one thing that setting exists to stop.
        #
        # Returning here rather than further down is what makes that true of
        # all three: _announce_unshown() below speaks whenever no banner was
        # produced, so an early return that skipped only show_toast() would
        # have traded the banner for speech instead of silence.
        from core.quiet_hours import is_quiet_hours_active
        if is_quiet_hours_active():
            logging.info(
                "[notify] %s suppressed entirely — Windows is in a "
                "do-not-disturb state.", remote_jid,
            )
            return

        main_window = getattr(self, "main_window", None)
        if (sound_event in (REACTION_SOUND_EVENT, EDIT_SOUND_EVENT)
                and reaction_silenced_now(main_window, remote_jid)):
            # Preferences or the vault can change while the reaction is queued.
            return
        sound_args = (remote_jid,) if sound_event is None else (remote_jid, sound_event)
        if title is None:
            # send_sound_only(): the "sound only" notification level. No
            # banner, so nothing for _announce_unshown() to stand in for.
            wx.CallAfter(self._play_sound, *sound_args)
            return

        get_chat = getattr(main_window, "get_chat", None)
        if callable(get_chat):
            chat = get_chat(remote_jid)
        else:
            chat = getattr(main_window, "chats", {}).get(remote_jid)
        locked = bool(
            getattr(main_window, "is_chat_locked", lambda _jid: False)(remote_jid)
        )
        if locked:
            from core.utils import effective_unread_count
            title, body = format_locked_notification(
                effective_unread_count(chat or {}), self.i18n,
                getattr(main_window, "app_name", "WinZapp"),
            )

        if not self._toaster:
            # _setup_toaster() exhausted every AUMID candidate (or
            # windows_toasts is not importable at all): there will be no
            # banner for the screen reader to read, so announce it ourselves.
            # A reaction keeps its own sound here: speech alone would not
            # tell it apart from an ordinary message.
            if sound_event in (REACTION_SOUND_EVENT, EDIT_SOUND_EVENT):
                wx.CallAfter(self._play_sound, *sound_args)
            if sound_event != SILENT_SOUND_EVENT:
                self._announce_unshown(title, body)
            return
        try:
            from windows_toasts import (
                Toast, ToastInputTextBox, ToastButton, ToastAudio, ToastDuration,
            )
            from core.utils import effective_unread_count

            self.i18n.get_language()
            reply_hint = self.i18n.t("notif_reply_hint")

            # A chat WinZapp just discovered via this very live message (see
            # on_new_message()) starts its local unreadCount at an assumed 0
            # and counts up from there — the phone may already have a much
            # larger real backlog for it that no chat-list sync has fetched
            # yet. Showing that assumed-low count ("1 unread"/"2 unread") is
            # actively misleading, not just imprecise, so the badge is
            # omitted entirely until a real sync backs the number (see
            # get_remote_chats(), which clears this flag). It's still only a
            # snapshot taken right before this toast is shown — a burst still
            # arriving after that (each message bumping the real count
            # further) can leave the toast reporting fewer unread than what
            # Alt+3/the chat itself shows moments later; there is no single
            # later point to re-sample from once the banner is already up.
            unread_suffix = ""
            if (not locked and chat is not None
                    and not chat.get("_unread_count_unsynced")):
                unread_suffix = format_toast_unread_suffix(effective_unread_count(chat), self.i18n)

            # Fire the custom sound BEFORE any of the WinRT/COM work below
            # (clearing the previous toast, show_toast() itself). Both of
            # those are genuine round-trips into the Windows notification
            # platform with their own, mostly-uncontrollable rendering
            # latency (Action Center staging, banner animation) — queuing the
            # sound after them used to add that latency on top of whatever
            # the audio engine itself needs, widening the gap users noticed
            # between hearing the notification and seeing the banner. Not
            # perfect — Windows' own toast pipeline still isn't instant — but
            # this removes the part of the delay that was our own doing.
            wx.CallAfter(self._play_sound, *sound_args)

            # Clear whatever WinZapp notification is currently on screen (or
            # waiting to be shown) before posting the new one.  This is what
            # makes a new message *replace* the current banner instead of
            # lining up behind it: Windows holds undisplayed toasts and pops
            # them in sequence once it can, so with the screen off a burst of
            # messages turned into a burst of banners on wake.
            #
            # It also restores the fresh-banner behaviour that a shared tag
            # alone does not give: reusing a tag while the toast is still
            # visible makes Windows treat show_toast() as an in-place update,
            # which neither resets the on-screen timer nor re-raises the
            # banner.  Removing first, then showing, always pops.
            #
            # BUT: remove_toast_group() is a blocking WinRT/COM round-trip,
            # and it used to run before EVERY show_toast() call regardless of
            # whether anything was actually still showing — sitting directly
            # in front of the call that puts the banner on screen, on every
            # single notification, for no benefit the vast majority of the
            # time (messages usually arrive more than 5s apart). Skip it once
            # the previous toast has almost certainly auto-dismissed on its
            # own; still run it for the case it actually exists to fix — a
            # burst of messages arriving within the same few seconds.
            since_last = (
                None if self._last_shown_at is None
                else time.monotonic() - self._last_shown_at
            )
            if since_last is None or since_last < self._TOAST_LIKELY_GONE_SECONDS:
                self._clear_active_toasts()

            toast          = Toast()
            toast.tag      = self.TOAST_TAG
            toast.group    = self.TOAST_GRP
            toast.duration = ToastDuration.Short   # ~5 seconds on screen
            # Each toast.text_fields entry becomes its own <text> element in
            # the notification's XML — an embedded "\n" inside a single entry
            # does NOT force a line break (Windows' toast renderer collapses
            # it), which is why the "✉️ N não lidas" line used to run
            # straight into the message body instead of appearing below it.
            # A separate list entry is a real second line.
            toast.text_fields = [title, body, unread_suffix] if unread_suffix else [title, body]
            toast.audio    = ToastAudio(silent=True)  # suppress Windows sound

            jid_snapshot = remote_jid
            msg_key_snapshot = msg_key

            if self._interactable and not locked:
                # `caption` (-> the toast XML's `title` attribute) renders as
                # its own visible line ABOVE the field — setting it to the
                # same text as `placeholder` (-> `placeHolderContent`, the
                # text shown inside the empty box, and what Windows' toast/
                # Action Center accessibility tree exposes as the edit
                # control's accessible Name) doubled up "Responder..." on
                # screen once the real accessibility fix — a non-empty
                # placeholder — was in place. Leave caption unset; the
                # "Enviar resposta" button right next to it already gives
                # sighted users a visible label for what the field is for.
                reply_box = ToastInputTextBox("reply_box", "", reply_hint)
                toast.AddInput(reply_box)
                # Without an explicit action tied to it (relatedInput), the
                # reply box had no real button in the toast's XML at all —
                # nothing for Tab to land on, just whatever bare Enter-to-
                # submit behaviour Windows happens to give a lone input.
                toast.AddAction(ToastButton(
                    content=self.i18n.t("notif_send_reply"),
                    arguments="do_reply",
                    relatedInput=reply_box,
                    tooltip=self.i18n.t("notif_send_reply"),
                ))

                # One button per emoji rather than a second input (a
                # selection dropdown) alongside the reply text box: combining
                # two different input controls in the same toast was the
                # prime suspect for a live regression reported right after
                # this shipped — notifications came back with no accessible
                # content at all (NVDA fell back to reading the generic "New
                # notification" wrapper) and Windows' own default sound
                # instead of the app's, i.e. the whole custom toast getting
                # rejected/replaced wholesale rather than one control simply
                # rendering oddly. A row of plain ToastButtons is the
                # standard, widely-supported "quick react" shape (same idea
                # as the reply button above) and keeps the action count (1
                # input + 1 button + N reaction buttons) comfortably under
                # the ~5 actions a toast can show.
                if msg_key_snapshot:
                    for emoji in self._TOAST_REACTIONS:
                        toast.AddAction(ToastButton(
                            content=emoji,
                            arguments=f"do_react:{emoji}",
                            tooltip=self.i18n.t("notif_react_with").format(emoji=emoji),
                        ))

                def on_activated(event):
                    args   = getattr(event, "arguments", "") or ""
                    inputs = getattr(event, "inputs", {}) or {}
                    if args.startswith("do_react:"):
                        emoji = args.split(":", 1)[1]
                        if emoji and msg_key_snapshot:
                            wx.CallAfter(self._do_react, jid_snapshot, msg_key_snapshot, emoji)
                        return
                    reply_text = (inputs.get("reply_box") or "").strip()
                    if reply_text:
                        wx.CallAfter(self._do_reply, jid_snapshot, reply_text, msg_key_snapshot)
                    else:
                        wx.CallAfter(self._do_open, jid_snapshot)

                toast.on_activated = on_activated
            else:
                def on_activated(event):
                    wx.CallAfter(self._do_open, jid_snapshot)

                toast.on_activated = on_activated

            self._toaster.show_toast(toast)
            self._last_toast    = toast
            self._last_toast_jid = remote_jid
            self._last_shown_at = time.monotonic()

        except Exception as e:
            # Anything raised here happened at or before show_toast() (only
            # two plain assignments follow it), so no banner reached the
            # screen — fall back to speaking it.
            print(f"[NotificationManager] send_worker error: {e}")
            if sound_event != SILENT_SOUND_EVENT:
                self._announce_unshown(title, body)

    # ── Public API ────────────────────────────────────────────────────────────

    def send(self, title: str, body: str, remote_jid: str, msg_key: dict = None,
             *, sound_event: str = None):
        """Enqueue a toast notification (non-blocking).

        msg_key: the triggering message's `key` dict, if available — lets the
        toast's "Reagir" action react to that specific message instead of
        needing to look one up later.
        sound_event: a reaction carries its own Sound Events choice through
        coalescing; None keeps the usual per-conversation message tone.
        """
        # Stamped here so _dispatch() can say how long the toast waited behind
        # the worker versus how long Windows itself took to put it on screen.
        # Reported live: "ao chegar uma mensagem demora uns 3 segundos pra
        # ler". Nothing on this path measured anything, so there was no way to
        # tell our own queue from the Windows notification pipeline from the
        # screen reader's own queue — three suspects, no evidence.
        item = (title, body, remote_jid, msg_key, time.monotonic())
        if sound_event is not None:
            item += (sound_event,)
        self._queue.put(item)

    def clear_for_chat(self, remote_jid: str):
        """Remove this chat's toast from the notification area (non-blocking).

        Called when the chat is read inside WinZapp, so a notification the user
        no longer needs does not linger, as in the official WhatsApp.
        """
        if remote_jid:
            self._queue.put(_ClearRequest(remote_jid))

    def send_sound_only(self, remote_jid: str, *, sound_event: str = None):
        """The "sound only" notification level: the background sound, and no
        banner or speech. Queued like a toast, so it is coalesced with a burst
        and waits behind any toast still being shown, and _dispatch() applies
        Do Not Disturb to it exactly as to the sound of a full notification."""
        item = (None, None, remote_jid, None, time.monotonic())
        if sound_event is not None:
            item += (sound_event,)
        self._queue.put(item)

    # ── Callbacks (called on wx main thread via CallAfter) ────────────────────

    def _play_sound(self, remote_jid: str = "", sound_event: str = None):
        # WinZapp plays this itself, outside the Windows toast audio pipeline,
        # so nothing else honours Do Not Disturb for it. Single decision point
        # for the sound half of a background notification — see
        # announce_background_message() for the spoken half.
        from core.quiet_hours import is_quiet_hours_active
        if is_quiet_hours_active() or sound_event == SILENT_SOUND_EVENT:
            return
        if sound_event == REACTION_SOUND_EVENT:
            self.main_window.reaction_received_sound.play()
            return
        if sound_event == EDIT_SOUND_EVENT:
            play = getattr(self.main_window, "play_edited_background_sound", None)
            if play is not None:
                play(remote_jid)
            return
        if hasattr(self.main_window, "play_background_notification_sound"):
            self.main_window.play_background_notification_sound(remote_jid)
        elif hasattr(self.main_window, "message_background_sound"):
            self.main_window.message_background_sound.play()

    def _do_reply(self, jid: str, text: str, msg_key: dict = None):
        if not text:
            return
        local_id = str(uuid.uuid4())
        # quoted needs a "message"-shaped dict wrapping the key — matches
        # what _serialize_quoted_id()/send_text_message() (main.py) expect;
        # msg_key alone (a bare key.id/remoteJid/fromMe dict) previously went
        # straight into PendingMessage with no "quoted" at all, so replying
        # from a toast always sent a brand new message instead of an actual
        # WhatsApp reply.
        quoted = {"key": msg_key} if msg_key else None
        pm = PendingMessage(local_id=local_id, jid=jid, text=text, quoted=quoted)
        self.main_window.message_queue.enqueue(pm)

    def _do_react(self, jid: str, msg_key: dict, emoji: str):
        threading.Thread(
            target=self.main_window.send_reaction,
            args=(jid, msg_key, emoji),
            daemon=True, name="notification_manager-send_reaction",
        ).start()

    def _do_open(self, jid: str):
        # A click wins over a chat the virtual buffer's chat keys chose.
        getattr(self.main_window, "_virtual_buffer_forget_pending", lambda: None)()
        self.main_window.restore_window()
        # navigate_to_conversation captures unreadCount BEFORE starting its own
        # mark-as-read thread, so we must not start a competing thread here —
        # that race condition would zero unreadCount before the snapshot is taken
        # and suppress the unread separator.
        wx.CallAfter(self.main_window.navigate_to_conversation_jid, jid)

    def refresh_language(self):
        self.i18n.get_language()
