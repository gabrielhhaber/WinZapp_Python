"""One vocabulary and one record for why a message did or did not notify.

A message that arrives can end in a sound, a banner and a spoken line, each of
which is decided on its own and each of which can be silenced for a reason of
its own (a muted chat, Windows Do Not Disturb, the burst limit, a failed audio
device). Before this module a silenced channel left no trace in log.log, so a
report of "my phone sounded and WinZapp did not" could not be told apart from
a message that never arrived.

Every line written here has the shape

    [notif] EVENT id=<correlation> reason=<REASON> key=value ...

so one search finds a decision (`NOTIFICATION_SUPPRESSED`, `SOUND_SKIPPED`,
`SOUND_PLAYBACK_FAILED`) and one more finds everything that happened to the
same message (`id=`). The correlation id is a checksum of the message id: the
stage that decides (main_window/incoming_notification.py) and the stage that
shows and plays (core/notification_manager.py) compute the same one without
passing anything along, and a message seen twice (a live event and a sync) gets
the same one. It is not the message id and cannot be turned back into it.

Fields are fixed words and numbers. Never a JID, a name, a text or a token.
"""

import logging
import zlib
from collections import OrderedDict

# Events.
RECEIVED = "NOTIFICATION_RECEIVED"
SUPPRESSED = "NOTIFICATION_SUPPRESSED"
DISPATCHED = "NOTIFICATION_DISPATCHED"
SOUND_REQUESTED = "SOUND_REQUESTED"
SOUND_SKIPPED = "SOUND_SKIPPED"
SOUND_STARTED = "SOUND_PLAYBACK_STARTED"
SOUND_FAILED = "SOUND_PLAYBACK_FAILED"
SPEECH_REQUESTED = "SPEECH_REQUESTED"
SPEECH_SKIPPED = "SPEECH_SKIPPED"
TOAST_FAILED = "TOAST_FAILED"
MARKED_READ = "MESSAGE_MARKED_READ"

# Reasons a message did not notify (or one channel stayed silent).
NOT_LIVE_YET = "NOT_LIVE_YET"
STALE = "STALE_MESSAGE"
ALREADY_NOTIFIED = "ALREADY_NOTIFIED"
MUTED = "MUTED_CHAT"
ARCHIVED = "ARCHIVED_CHAT"
LOCKED = "LOCKED_CHAT"
ALWAYS_SILENT = "MUTED_CHAT_KEPT_SILENT"
NOTIFICATIONS_OFF = "BACKGROUND_NOTIFICATIONS_OFF"
BURST_LIMIT = "BURST_LIMIT"
DO_NOT_DISTURB = "WINDOWS_DO_NOT_DISTURB"
NO_TOASTER = "NO_TOAST_SYSTEM"
SILENT_EVENT = "SILENT_SOUND_EVENT"
NO_SOUND_FILE = "NO_SOUND_FILE"
SPEECH_OFF = "SPEECH_SETTING_OFF"
READ_BEFORE_SHOWN = "READ_BEFORE_SHOWN"
SILENCED_WHILE_QUEUED = "SILENCED_WHILE_QUEUED"
STAY_ONLINE_ACTIVE = "STAY_ONLINE_COMPUTER_ACTIVE"

#: How long after a message was sent it still counts as news. A message older
#: than the connection (minus this) is a replay of something already seen.
STALE_AFTER_SECONDS = 60

_MAX_REMEMBERED = 512

#: Set on a stored incoming message once its notification was decided. It is
#: part of the record, so it survives a restart without any list of its own.
DECIDED_FLAG = "_notice_decided"


def correlation_id(message_key) -> str:
    """A short id shared by every log line about one message ("-" when unknown)."""
    message_id = ""
    if isinstance(message_key, dict):
        message_id = str(message_key.get("id") or "")
    elif isinstance(message_key, str):
        message_id = message_key
    if not message_id:
        return "-"
    return format(zlib.crc32(message_id.encode("utf-8", "replace")), "08x")[:6]


def log_decision(event: str, tid: str, reason: str = "", *, level=logging.INFO,
                 **fields) -> None:
    """Write one `[notif]` line. *fields* are fixed words or numbers only."""
    if not logging.getLogger().isEnabledFor(level):
        return
    parts = [f"[notif] {event} id={tid or '-'}"]
    if reason:
        parts.append(f"reason={reason}")
    parts.extend(f"{name}={value}" for name, value in fields.items())
    logging.log(level, " ".join(parts))


def is_stale(timestamp, connected_at: float, now: float) -> bool:
    """Whether a message sent at *timestamp* (epoch seconds) is a replay.

    Older than a minute before the current connection began. A message with no
    usable timestamp is taken as new: the guard only ever silences what it can
    prove old.
    """
    try:
        return bool(timestamp) and int(timestamp) < (connected_at or now) - STALE_AFTER_SECONDS
    except (TypeError, ValueError):
        return False


def background_silence(*, muted: bool, priority: bool, archived_silenced: bool):
    """Why a message, with the window not in front, stays silent for its chat.

    A muted chat is never "open" from here, and a reply or mention still gets
    through the mute. The setting that turns background notifications off and
    the burst limit are decided later, once the virtual buffer has had its turn
    (it speaks even with the toast off).
    """
    if muted and not priority:
        return MUTED
    if archived_silenced:
        return ARCHIVED
    return None


def foreground_silence(*, muted: bool, priority: bool, is_current_chat: bool,
                       archived_silenced: bool):
    """Why a message stays silent while the window is in front, or None."""
    if muted and not priority and not is_current_chat:
        return MUTED
    if archived_silenced:
        return ARCHIVED
    return None


def _plain_text(record):
    """The text of a plain text message, "" when it has none, None when the
    record is not a text message."""
    inner = (record or {}).get("message")
    if not isinstance(inner, dict):
        return None
    if "conversation" in inner:
        return inner.get("conversation") or ""
    if "extendedTextMessage" in inner:
        return (inner.get("extendedTextMessage") or {}).get("text") or ""
    return None


def redelivery_is_news(existing: dict, incoming: dict, now: float) -> bool:
    """Whether the live event of a message that is already stored is still news.

    A sync running beside the live events (waking from sleep, a reconnect) can
    store a message a moment before its event is handled. The event then finds
    it stored and used to stop there, so the message never made a sound. It is
    news when it is recent, is the same message and not an edit, a deletion or
    the finishing of a placeholder, and its stored record does not say it was
    already announced (that mark lives in the record, so a replay after a restart
    is told apart too).
    """
    from core.revoked_record import is_revoked_record
    if is_revoked_record(existing) or is_revoked_record(incoming):
        return False
    if existing.get("_edited") or incoming.get("_edited"):
        return False
    if existing.get(DECIDED_FLAG):
        return False
    if existing.get("messageType") != incoming.get("messageType"):
        return False
    if _plain_text(existing) != _plain_text(incoming):
        return False
    try:
        timestamp = int(incoming.get("messageTimestamp") or 0)
    except (TypeError, ValueError):
        return False
    return bool(timestamp) and now - timestamp <= STALE_AFTER_SECONDS


def alert_silence(*, window_active: bool, muted: bool, locked: bool,
                  is_current_chat: bool, archived_silenced: bool,
                  keep_muted_silent: bool):
    """Why an edit or a reaction stays silent for its chat, or None.

    One rule for both: they are about something that is already in a chat the
    user has, so a muted chat stays silent (when "keep muted chats silent" is
    on, wherever it is), a locked chat says nothing unless it is the open one
    (nothing about it may leak), and an archived one follows the Settings
    choice (core/archived_notifications.py).
    Unlike a new message there is no reply or mention that breaks through.
    """
    if muted and keep_muted_silent:
        return ALWAYS_SILENT
    if window_active:
        if muted and not is_current_chat:
            return MUTED
        if locked and not is_current_chat:
            return LOCKED
        return ARCHIVED if archived_silenced else None
    if muted:
        return MUTED
    if locked:
        return LOCKED
    return ARCHIVED if archived_silenced else None


def carry_over_decided(new_msgs, old_msgs) -> int:
    """Copy the announced mark onto the server's copy of the same message.

    A sync replaces a chat's records with the server's copies, which never carry
    this local mark; without it a message announced a moment ago would count as
    news again when its event is replayed (same shape as
    message_edit.carry_over_edited_marker()). Returns how many were carried.
    """
    marked = {(m.get("key") or {}).get("id")
              for m in (old_msgs or ()) if isinstance(m, dict) and m.get(DECIDED_FLAG)}
    marked.discard(None)
    marked.discard("")
    if not marked:
        return 0
    carried = 0
    for m in new_msgs or ():
        if (isinstance(m, dict) and not m.get(DECIDED_FLAG)
                and (m.get("key") or {}).get("id") in marked):
            m[DECIDED_FLAG] = True
            carried += 1
    return carried


class RecentlyNotified:
    """The ids of the last messages a decision was taken for (bounded).

    A message can reach the decision twice: its live event, and the sync that
    stored it a moment earlier or later. The first one decides; the second must
    neither repeat the sound nor, when the sync won the race, lose it.
    """

    def __init__(self, limit: int = _MAX_REMEMBERED):
        self._limit = limit
        self._ids = OrderedDict()

    def add(self, message_id) -> None:
        if not message_id:
            return
        self._ids[message_id] = None
        self._ids.move_to_end(message_id)
        while len(self._ids) > self._limit:
            self._ids.popitem(last=False)

    def discard(self, message_id) -> None:
        """Forget a decision that failed before anything was announced."""
        self._ids.pop(message_id, None)

    def __contains__(self, message_id) -> bool:
        return bool(message_id) and message_id in self._ids

    def __len__(self) -> int:
        return len(self._ids)
