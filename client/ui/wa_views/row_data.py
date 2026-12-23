"""What the drawn rows say, read from the same data as the native row. No wx.

The native row's text is what a screen reader reads and it is never changed
here. A drawn row shows the same things apart: name, what happened, when, and
the states the text has as words (pinned, muted, blocked, archived, selected).
Anything not understood falls back to the native text itself, so a sighted
user never sees less than what is read out.
"""

from __future__ import annotations

import datetime as _dt
import logging
import unicodedata
from dataclasses import dataclass

from core.locale_format import get_date_format, get_time_format
from core.message_stage import message_stage

#: Marks drawn at the end of a row's second line, in this order.
MARKS = ("archived", "pinned", "muted", "blocked")


@dataclass(frozen=True)
class Row:
    title: str = ""
    subtitle: str = ""
    time: str = ""
    jid: str = ""
    group: bool = False
    unread: int = 0
    stage: str = ""             # core/message_stage.py, of a message one sent
    marks: tuple = ()
    chosen: bool = False        # selected for an action on several chats
    missed: bool = False
    call: bool = False
    ring: str = ""              # status: "unseen" / "seen"
    mine: bool = False          # one's own status, with a "+"
    caption: str = ""           # a section caption or a placeholder: text only


def initials(name: str) -> str:
    """Up to two letters for an avatar: 'Ana Silva' -> 'AS'."""
    words = "".join(c if c.isalnum() or unicodedata.category(c)[0] == "M" else " "
                    for c in unicodedata.normalize("NFC", name or "")).split()
    letters = [word[0].upper() for word in words if word[0].isalnum()]
    return "".join(letters[:2])


def one_line(text: str) -> str:
    return " ".join((text or "").split())


def seconds_of(message) -> int:
    if not isinstance(message, dict):
        return 0
    try:
        value = int(message.get("messageTimestamp") or message.get("timestamp") or message.get("t") or 0)
    except (TypeError, ValueError):
        return 0
    return value // 1000 if value > 1_000_000_000_000 else value


def row_time(seconds, i18n, today=None) -> str:
    """The hour for today, the date before that, as WhatsApp's own list; both
    in the format chosen in Windows."""
    if not seconds:
        return ""
    try:
        moment = _dt.datetime.fromtimestamp(seconds)
    except (ValueError, OSError, OverflowError, TypeError):
        return ""
    if moment.date() == (today or _dt.date.today()):
        return moment.strftime(get_time_format(i18n.t("time_fmt")))
    return moment.strftime(get_date_format(i18n.t("date_fmt")))


def after_name(text: str, name: str) -> str:
    """The rest of a native row "Name: what happened"."""
    if name and text.startswith(name):
        return text[len(name):].lstrip(": ").strip()
    return text


# ── Conversations, archived, locked ──────────────────────────────────────────

def _chat_marks(mw, panel, jid, norm) -> tuple:
    found = {
        "archived": jid in getattr(panel, "_search_archived_jids", ()),
        "pinned": mw.is_chat_pinned(norm),
        "muted": mw.is_chat_muted(norm),
        "blocked": mw.is_contact_blocked(norm),
    }
    return tuple(mark for mark in MARKS if found[mark])


def chat_row(mw, panel, chat, name, marks=(), locked=False, typing=True) -> Row:
    from core.unsaved_contact_marker import marked_chat_name
    from core.utils import effective_unread_count
    jid = chat.get("remoteJid", "") or ""
    norm = mw._normalize_jid(jid) if jid else ""
    group = jid.endswith("@g.us")
    pieces = {}
    preview = mw._last_msg_preview(chat, pieces)
    text = one_line(pieces.get("text") or preview)
    presence = mw._presence_label_for_chat(norm, group, resolve_missing=False) if norm and typing else ""
    message = pieces.get("message") or {}
    stage = ""
    shown = (getattr(mw, "settings", None) or {}).get("user_interface", {}).get(
        "show_delivery_status_in_chat_list", True)
    if shown and (message.get("key") or {}).get("fromMe"):
        meaningless = mw.conversations_panel._receipts_are_meaningless
        stage = message_stage(message, lambda: meaningless(jid))
    return Row(
        title=name if locked else marked_chat_name(mw, chat, name),
        subtitle=" · ".join(part for part in (one_line(presence), text) if part),
        time=row_time(seconds_of(message), mw.i18n), jid=norm, group=group,
        unread=effective_unread_count(chat), stage=stage,
        marks=marks, chosen=bool(jid) and jid in getattr(panel, "selected_chats", ()))


class ChatRows:
    """Row *index* of a chat list panel. A row is worked out once and kept
    while its native text is the same and so are its marks, which only the main
    list writes in that text. Someone typing is shown in the main list alone:
    nothing tells the others when it ends."""

    def __init__(self, main_window, panel, locked=False, typing=True):
        self.main_window = main_window
        self.panel = panel
        self.locked = locked
        self.typing = typing
        self._known = {}

    def __call__(self, index, text) -> Row:
        chats = getattr(self.panel, "chats_list", None) or []
        names = getattr(self.panel, "chat_names", None) or []
        count = self.panel.conversations_list.GetItemCount()
        if not (len(chats) == len(names) == count and index < count):
            return Row(caption=text)        # "no conversations", or a rebuild going on
        chat, name = chats[index], names[index]
        jid = chat.get("remoteJid", "") or ""
        marks = _chat_marks(self.main_window, self.panel, jid, self.main_window._normalize_jid(jid)) if jid else ()
        key = (jid, name, text, marks, _dt.date.today())
        row = self._known.get(key)
        if row is None:
            if len(self._known) > 400:
                self._known.clear()
            row = self._known[key] = chat_row(
                self.main_window, self.panel, chat, name, marks, self.locked, self.typing)
        return row

    def forget(self):
        self._known.clear()


# ── Calls ────────────────────────────────────────────────────────────────────

class CallRows:
    def __init__(self, calls_panel, tab):
        self.panel = calls_panel
        self.tab = tab

    def __call__(self, index, text) -> Row:
        from calls_panel import call_row_parts
        from core.call_log import TAB_MISSED, call_log_in_tab
        entries = self.panel._rows.get(self.tab) or []
        if index >= len(entries) or len(entries) != self.panel._lists[self.tab].GetItemCount():
            return Row(caption=text)        # "No calls."
        entry = entries[index]
        name, label, _when, seconds = call_row_parts(self.panel, entry)
        jid = entry.get("jid") or ""
        missed = call_log_in_tab(entry.get("msg") or {}, TAB_MISSED)
        return Row(title=name or label, subtitle=label if name else "", jid=jid,
                   time=row_time(seconds, self.panel.main_window.i18n),
                   group=jid.endswith("@g.us"), missed=missed, call=True)

    def forget(self):
        pass


# ── Status ───────────────────────────────────────────────────────────────────

class StatusRows:
    def __init__(self, status_panel):
        self.panel = status_panel

    def __call__(self, index, text) -> Row:
        panel = self.panel
        contacts = getattr(panel, "_status_contacts", None) or []
        contact = (getattr(panel, "_status_row_contact", None) or {}).get(index)
        if contact is None:
            return Row(caption=text)        # still loading
        if 0 <= contact < len(contacts):
            entry = contacts[contact]
            name = entry.get("name") or ""
            statuses = entry.get("statuses") or []
            return Row(title=name or text, subtitle=one_line(after_name(text, name)) if name else "",
                       time=row_time(seconds_of(statuses[0]) if statuses else 0, panel.main_window.i18n),
                       jid=entry.get("jid") or entry.get("remoteJid") or "",
                       ring="seen" if entry.get("viewed_all") else "unseen")
        if index == 0:
            title, _colon, rest = text.partition(": ")
            own = getattr(panel.main_window, "my_jid", "")
            return Row(title=title, subtitle=rest, mine=True, jid=own if isinstance(own, str) else "")
        if index in (getattr(panel, "_status_row_unsent", None) or {}):
            return Row(title=text)
        return Row(caption=text.strip("— "))

    def forget(self):
        pass


def safe_row(source, index, text) -> Row:
    """`source(index, text)`, or the native text alone when it cannot tell."""
    try:
        return source(index, text)
    except Exception as exc:
        logging.debug("[wa_views] row not read: %s", type(exc).__name__)
        return Row(title=text)


# ── Navigation ───────────────────────────────────────────────────────────────

#: Which navigation entry a shown panel belongs to: Alt+number switches the
#: panel without moving the navigation list's own selection.
PANEL_KEYS = (
    ("communities_panel", "communities"),
    ("channels_panel", "channels"),
    ("contacts_panel", "contacts"),
    ("calls_panel", "calls"),
    ("status_panel", "status"),
    ("locked_conversations_panel", "locked"),
    ("archived_conversations_panel", "archived"),
)


def active_nav_key(shown) -> str:
    """`shown(attribute) -> bool`; 'conversations' when no other panel is."""
    return next((key for attribute, key in PANEL_KEYS if shown(attribute)), "conversations")


def nav_badge(main_window, key) -> int:
    """Chats with unread messages, as the window title and the archived entry
    of the navigation list count them."""
    if key == "conversations":
        count = getattr(main_window, "_title_unread_count", 0)
    elif key == "archived":
        count = main_window.get_archived_unread_count()
    else:
        count = 0
    return count if isinstance(count, int) and count > 0 else 0


def badge_text(count: int) -> str:
    return str(count) if count < 100 else "99+"
