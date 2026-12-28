"""Exporting a chat to a text file, as WhatsApp's "Export chat": the rules and
the writing, with no window (ui/conversation_panel/chat_export.py gives the
names and texts, ui/dialogs/chat_export_dialog.py asks what to export).

Everything comes from the local database, so it is the same on both engines.
The file is written a page at a time, so a chat of any size takes the same
memory, and under a temporary name beside the chosen one: the chosen file
only appears, or is replaced, once the whole chat is in it.

The lines are the ones of WhatsApp's own export on Android, with the date
always day/month/year, because core/local_history_import/txt_export_reader.py
reads them back. As on WhatsApp Web, view once and disappearing messages stay
out of the file, and a chat with advanced privacy on is not exported at all.
Nothing here logs a name, an address or a text.
"""
import datetime
import heapq
import itertools
import os
import re
import tempfile
from typing import NamedTuple

from core.ai_media.config import _view_once
from core.chat_settings import disappearing_duration
from core.expired_group_messages import seconds
from core.external_open import safe_file_name
from core.message_time import message_seconds
from core.sync_progress import ProgressThrottle
from core.transcription.stored import is_unsent

PAGE_SIZE = 500
_STAMP = "%d/%m/%Y, %H:%M"

#: Records the messages list may show that are not a message of the chat, or
#: whose content is not here. What the list hides stays out before this is asked
#: (ConversationsPanel._is_displayable_message).
_NOT_EXPORTED = frozenset({"reactionMessage", "pollUpdateMessage", "ciphertext"})


class ExportStopped(Exception):
    """The user closed the window, or the chat may no longer be shown, or it was
    erased from this computer while it was being read."""


class ExportResult(NamedTuple):
    #: Messages in the file.
    written: int
    #: Disappearing messages left out of it.
    temporary: int


def offered_for(jid: str) -> bool:
    """A conversation or a group; WhatsApp exports neither channels nor statuses."""
    return str(jid or "").endswith(("@s.whatsapp.net", "@c.us", "@lid", "@g.us"))


def privacy_problem(details, is_group: bool) -> str:
    """Why the chat cannot be exported, as the key of what to say, or "".

    *details* is the contact-details answer. None for the setting means "not
    known", and a doubt refuses. The exception is an engine that knows a
    person's setting only from the messages that carry it, and says so: there
    None is "no message ever brought it" (neonize_bridge/contact_details.py)."""
    if not details:
        return "chat_export_unchecked"
    setting = details.get("advancedPrivacy")
    if setting is True:
        return "chat_export_private"
    if setting is None and (is_group or details.get("advancedPrivacySource") != "messages"):
        return "chat_export_unchecked"
    return ""


def period(first: str, last: str, date_format: str):
    """(start, end) in seconds of the two typed days, both included, or None
    when one does not read or they are in the wrong order."""
    try:
        start = datetime.datetime.strptime(str(first).strip(), date_format)
        end = datetime.datetime.strptime(str(last).strip(), date_format)
        if start > end:
            return None
        # A calendar day later, not 24 hours: a day of a clock change is not that long.
        return int(start.timestamp()), int((end + datetime.timedelta(days=1)).timestamp())
    except (ValueError, OverflowError, OSError):
        return None


def temporary_since(chat):
    """From when on this chat's messages disappear, or None when its timer is
    off. 0 (all of them) when the timer is on and its start is not known: the
    doubt keeps a message out of the file, never in it."""
    if not disappearing_duration(chat):
        return None
    return max(0, seconds(chat.get("ephemeralSettingTimestamp")))


def disappears(message, since) -> bool:
    """Whether *message* is one of the disappearing ones. A notice of the group
    ("Ana left") stays in the chat."""
    return (since is not None and message.get("messageType") != "groupNotification"
            and (message_seconds(message) or 0) >= since)


def is_exported(message) -> bool:
    """Whether a stored record is a message the file may hold."""
    if not isinstance(message, dict):
        return False
    kind = str(message.get("messageType") or "")
    return (kind not in _NOT_EXPORTED
            # Kept on the phone (core/view_once.py), or still in its wrapper.
            and not kind.startswith("viewOnce")
            and not _view_once(message)
            and not message.get("_send_failed")
            and not message.get("_cancelled_awaiting_id")
            and not is_unsent(message))


def _rows_of(read_page, decode, hidden, jid, jids, start, end):
    """Every record kept under one address, oldest first, as (time, id, jid, message).

    Each page starts with the last record of the one before. When it is no
    longer there the chat is being erased (a logout from the phone, F5, "clear
    chat"), and the end that comes next is not the end of the chat."""
    place, repeated = (start, ""), 0
    while True:
        page = read_page(jid, place, end, PAGE_SIZE + repeated, jids)
        if repeated and (not page or tuple(page[0][:2]) != place):
            raise ExportStopped
        rows = [(stamp, message_id, jid, decode(stored))
                for stamp, message_id, stored, superseded in page[repeated:] if not superseded]
        # Asked here, with the page just read: what was waiting to be deleted
        # then may be gone from the queue by the next page, of any address.
        yield from [row for row in rows if row[3] and not hidden(jid, row[3])]
        if len(page) < PAGE_SIZE + repeated:
            return
        place, repeated = tuple(page[-1][:2]), 1


def stored_messages(read_page, decode, hidden, jids, start=0, end=None):
    """The chat's records in order, once each, from every address it is kept
    under. *read_page(jid, place, end, limit, jids)* gives (time, id, stored,
    superseded) rows, the last one true when another address has the copy that
    counts (chat_export_store.py)."""
    sources = [_rows_of(read_page, decode, hidden, jid, jids, start, end) for jid in jids]
    firsts = [next(source, None) for source in sources]
    # Erased between the first pages of two addresses, the chat would end with
    # the first of them. From here on each address watches itself.
    for first in firsts:
        if first is not None:
            stamp, message_id, jid, _message = first
            found = read_page(jid, (stamp, message_id), None, 1, ())
            if not found or tuple(found[0][:2]) != (stamp, message_id):
                raise ExportStopped
    rows = [itertools.chain([first], source) for first, source in zip(firsts, sources) if first is not None]
    for *_place, message in heapq.merge(*rows, key=lambda row: row[:2]):
        yield message


def export_line(message, sender: str, text: str) -> str:
    """One message as WhatsApp writes it. Without a *sender* it is a notice of
    the chat, which has none."""
    try:
        moment = datetime.datetime.fromtimestamp(message_seconds(message) or 0)
    except (OverflowError, OSError, ValueError):
        moment = datetime.datetime.fromtimestamp(0)     # an impossible date
    # The colon ends the name for whoever reads the file back.
    name = " ".join(re.sub(r"[:\s]+", " ", sender or "").split())
    return f"{moment.strftime(_STAMP)} - {f'{name}: ' if name else ''}{text}"


def file_name(title: str) -> str:
    """*title* as the name of the text file (a "/" in it is not a folder)."""
    return safe_file_name(re.sub(r"[/\\]+", "-", title) + ".txt", "chat.txt")


def write_export(path, header, messages, line_of, *, exported=is_exported, temporary_from=None,
                 stopped=lambda: False, progress=lambda count: None) -> ExportResult:
    """Write the chat to *path*. *line_of(message)* gives a message's line, ""
    for one with nothing to write. *progress(count)* is called every few
    seconds, not every so many messages: it is spoken. Raises ExportStopped once *stopped()*, and
    whatever the disk or the database raises; neither leaves a file behind, nor
    changes one that was already there. No file is made for an empty chat."""
    folder, name = os.path.split(os.path.abspath(path))
    handle, partial = tempfile.mkstemp(".part", f"{name}.", folder)
    written = temporary = 0
    pace = ProgressThrottle(None)
    # utf-8-sig: without the mark some Windows programs take it for the old code page.
    try:
        with open(handle, "w", encoding="utf-8-sig") as output:
            output.write(f"{header}\n")
            for message in messages:
                if stopped():
                    raise ExportStopped
                if not exported(message):
                    continue
                if disappears(message, temporary_from):
                    temporary += 1
                    continue
                line = line_of(message)
                if not line:
                    continue
                output.write(f"{line}\n")
                written += 1
                if pace.step():
                    progress(written)
        if stopped():
            raise ExportStopped
        if written:
            os.replace(partial, path)
    finally:
        if os.path.exists(partial):
            os.remove(partial)
    return ExportResult(written, temporary)
