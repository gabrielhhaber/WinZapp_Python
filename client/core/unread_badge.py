"""Which conversations count toward the unread tally of the window title and
the tray icon, and whether the tray tooltip shows that tally at all.

Only conversations the conversation list itself would render can count
(listed_chat_entries): a channel or status entry, or the hidden copy of a
@lid/phone pair, carrying a stuck unread count used to leave the title
claiming unread conversations that were visible nowhere.

Two options of Settings > Notifications decide which conversations count:
archived and muted conversations can each be left out of that tally. Both
default to left out. A third option hides the unread count from the tray
tooltip entirely, so the tray shows only the app name.
"""

from core.listed_chats import channels_listed, is_listed_chat

DISCOUNT_ARCHIVED_KEY = "discount_archived_from_unread_badge"
DISCOUNT_MUTED_KEY = "discount_muted_from_unread_badge"
HIDE_TRAY_UNREAD_KEY = "hide_tray_unread_count"


def tray_unread_hidden(settings) -> bool:
    """True when the tray tooltip must show only the app name, with no unread count."""
    general = (settings or {}).get("general", {}) or {}
    return bool(general.get(HIDE_TRAY_UNREAD_KEY, False))


def badge_discount_flags(settings) -> tuple[bool, bool]:
    """(discount_archived, discount_muted) from the settings, both True when unset."""
    general = (settings or {}).get("general", {}) or {}
    return (
        bool(general.get(DISCOUNT_ARCHIVED_KEY, True)),
        bool(general.get(DISCOUNT_MUTED_KEY, True)),
    )


def counts_toward_badge(settings, *, archived: bool, muted: bool) -> bool:
    """False when the conversation is archived/muted and that kind is discounted."""
    discount_archived, discount_muted = badge_discount_flags(settings)
    if archived and discount_archived:
        return False
    if muted and discount_muted:
        return False
    return True


def _record_count(chat) -> int:
    try:
        return len(chat.get("messages", {}).get("messages", {}).get("records", []) or [])
    except AttributeError:
        return 0


def covered_by_lid(chats, lid_to_phone) -> set:
    """Chat keys the list hides because the other address of the same person
    is shown instead: when both a @lid key and its phone key exist, only the
    one with more messages renders (usually the @lid, the active chat)."""
    chats = chats or {}
    covered = set()
    # Snapshot, not the live dict: callers walk this while a sync can be
    # adding pairs on another thread, and iterating the live dict raises
    # "dictionary changed size during iteration".
    for lid_jid, phone_jid in dict(lid_to_phone or {}).items():
        if lid_jid in chats and phone_jid in chats:
            if _record_count(chats[lid_jid]) >= _record_count(chats[phone_jid]):
                covered.add(phone_jid)
            else:
                covered.add(lid_jid)
    return covered


def listed_chat_entries(chats, settings, *, deleted=(), lid_to_phone=None):
    """The (jid, chat) pairs the conversation list would render, in order.

    The one filter every unread tally shares with the list: deleted chats
    out, the covered copy of a @lid/phone pair out, each remoteJid once,
    and statuses (@broadcast) always out while channels (@newsletter) are
    in only when the user asked for them in the list. Archived, muted and
    locked are the callers' own rules on top of this.
    """
    # One snapshot for the whole walk: this runs from the title and the
    # tray while a sync can merge a @lid key into its phone key on another
    # thread, and a key that passed an "in" check must still be there when
    # it is read (covered_by_lid indexes it).
    chats = dict(chats or {})
    deleted = deleted or ()
    covered = covered_by_lid(chats, lid_to_phone)
    show_channels = channels_listed(settings)
    seen_render_jids = set()
    entries = []
    for jid, chat in chats.items():
        if jid in deleted or jid in covered:
            continue
        # Rows are identified by remoteJid, which is not always the key the
        # chat is stored under; two keys resolving to it render once.
        render_jid = (chat.get("remoteJid") if isinstance(chat, dict) else None) or jid
        if render_jid in seen_render_jids:
            continue
        if not is_listed_chat(render_jid, show_channels):
            continue
        seen_render_jids.add(render_jid)
        entries.append((jid, chat))
    return entries


TITLE_POSITION_KEY = "window_title_unread_position"
TITLE_UNIT_KEY = "window_title_unread_unit"
TITLE_POSITIONS = ("after", "before")
TITLE_UNITS = ("chats", "messages")


def _title_choice(settings, key, allowed):
    value = ((settings or {}).get("general", {}) or {}).get(key)
    return value if value in allowed else allowed[0]


def title_unread_first(settings) -> bool:
    """True when the window title puts the count first ("1) WinZapp")."""
    return _title_choice(settings, TITLE_POSITION_KEY, TITLE_POSITIONS) == "before"


def title_counts_messages(settings) -> bool:
    """True when the window title counts unread messages, not unread chats."""
    return _title_choice(settings, TITLE_UNIT_KEY, TITLE_UNITS) == "messages"


def title_unread_total(settings, unread_counts) -> int:
    """The number the window title shows, from the unread count of each
    chat that counts toward the badge (zeros and negatives are skipped)."""
    counts = [n for n in unread_counts if n and n > 0]
    return sum(counts) if title_counts_messages(settings) else len(counts)
