"""Which chats have a system notification on screen, and when it is stale.

One shared rule for every platform adapter (the Windows toaster, the macOS
Notification Center): a chat's notification shows its newest unread message,
so it stays while the chat still has unread messages and goes when the app
knows the chat has none left (read here, read on the phone or another linked
device, deleted, cleared). The adapters only know how to remove one chat's
notification; this module decides which ones.

The ledger holds the least that decision needs: the chat key, the id of the
message the notification was made for and a sequence number. No message text,
no phone number beyond the chat key the app already uses as a dictionary key,
and no entry outlives its notification: it is dropped when the notification
is retired, replaced, or pushed out by the size cap.
"""

import threading
from collections import OrderedDict

#: More chats than this with a notification at once is not a real situation
#: (one notification per chat, the newest shown); the oldest are forgotten
#: first so the ledger can never grow without bound.
MAX_ENTRIES = 512
MAX_EVICTED = 2048     # evicted chats remembered (each is only a key)


def chat_is_read(chat) -> bool:
    """True only when the chat is known to have no unread message.

    A chat whose count is not yet synced is unknown, never read: removing a
    notification for it would risk hiding an unread message. The raw reported
    count is used, not the one capped by the locally stored messages
    (core.utils.effective_unread_count): a chat whose history is not loaded yet
    has no local messages and would look read while the phone still counts it
    unread.
    """
    if not isinstance(chat, dict):
        return False
    if chat.get("_unread_count_unsynced"):
        return False
    try:
        return int(chat.get("unreadCount") or 0) == 0
    except (TypeError, ValueError):
        return False


class NotificationLedger:
    """Chats with a live notification, newest last. Safe to call from any
    thread (the toast worker and the window's thread both touch it).

    Each entry: the message id the notification was made for, whether the chat
    had unread messages then ("tracked", see register), the unread count shown
    in it, and a sequence number that changes with every registration, so a
    removal decided for an older notification can never hit a newer one.
    """

    def __init__(self, max_entries: int = MAX_ENTRIES):
        self._max = max_entries
        self._entries: "OrderedDict[str, list]" = OrderedDict()
        self._lock = threading.Lock()
        self._seq = 0
        # An entry was pushed out by the cap: the operating system may still
        # show a notification the ledger no longer knows. The owner then
        # rebuilds from the system's own identifiers (see take_overflow).
        self._overflowed = False
        # Chats the cap pushed out (bounded): the system may still show their
        # notification, so a read of one of them is carried out although the
        # ledger no longer knows it, until a sweep by identifiers has covered it.
        self._evicted: "OrderedDict[str, None]" = OrderedDict()

    def __len__(self):
        return len(self._entries)

    def register(self, chat_key: str, message_id: str = "", tracked: bool = True) -> int:
        """A notification is (about to be) shown for this chat, replacing the
        one it already had. Returns its sequence number.

        "tracked" says the chat had unread messages when it was made: only
        those are retired because the count reads zero (a message that arrives
        in an open chat the user has not looked at counts zero by the app's own
        rules and must not be taken away by the next rebuild).
        """
        if not chat_key:
            return 0
        with self._lock:
            self._seq += 1
            self._entries.pop(chat_key, None)
            self._entries[chat_key] = [message_id or "", bool(tracked), 0, self._seq, 3]
            while len(self._entries) > self._max:
                dropped, _ = self._entries.popitem(last=False)
                self._overflowed = True
                self._evicted[dropped] = None
                while len(self._evicted) > MAX_EVICTED:
                    self._evicted.popitem(last=False)
            return self._seq

    def rename(self, old_key: str, new_key: str, merged: bool = False) -> None:
        """The chat moved to another key (@lid to phone). The newer of the two
        notifications is kept. *merged*: it joined a chat that already existed,
        whose count does not include this message, so a zero there says nothing
        and only an explicit read retires it."""
        with self._lock:
            entry = self._entries.pop(old_key, None)
            if entry is None:
                return
            if merged:
                entry[1] = False
            held = self._entries.get(new_key)
            if held is None or held[3] < entry[3]:
                self._entries[new_key] = entry

    def is_active(self, chat_key: str) -> bool:
        return chat_key in self._entries

    def note_shown_unread(self, chat_key: str, count: int, field: int = 0) -> None:
        """The count a notification shows and the number of its text element
        that holds the count line (3 when the message has a body, 2 without;
        0 keeps the one already noted)."""
        with self._lock:
            entry = self._entries.get(chat_key)
            if entry is not None:
                entry[2] = int(count or 0)
                if field:
                    entry[4] = int(field)

    def suffix_field(self, chat_key: str) -> int:
        entry = self._entries.get(chat_key)
        return entry[4] if entry is not None else 3

    def untracked_keys(self) -> set:
        """Chats whose notification was made while the chat counted zero."""
        with self._lock:
            return {k for k, e in self._entries.items() if not e[1]}

    def discard(self, chat_key: str, seq: int = 0, only_tracked: bool = False) -> bool:
        """Forget a chat; True when it had an entry. With *seq*, only that very
        registration: a newer notification for the chat is kept. With
        *only_tracked*, an entry made while the chat counted zero stays."""
        with self._lock:
            entry = self._entries.get(chat_key)
            if entry is None or (seq and entry[3] != seq) or (only_tracked and not entry[1]):
                return False
            del self._entries[chat_key]
            return True

    def was_evicted(self, chat_key: str) -> bool:
        """True once for a chat the cap pushed out: its read is then carried out."""
        with self._lock:
            return self._evicted.pop(chat_key, 0) is None

    def forget_evicted(self, chat_keys) -> None:
        """A sweep by identifiers has covered these chats."""
        with self._lock:
            for key in chat_keys:
                self._evicted.pop(key, None)

    def clear(self) -> list:
        with self._lock:
            keys = list(self._entries)
            self._entries.clear()
        return keys

    def take_overflow(self) -> bool:
        """True once after the cap dropped an entry."""
        with self._lock:
            flag, self._overflowed = self._overflowed, False
            return flag

    def with_message(self, message_id: str, chat_key: str = "") -> list:
        """(chat key, seq) of the notifications made for this message."""
        if not message_id:
            return []
        with self._lock:
            return [(key, entry[3]) for key, entry in self._entries.items()
                    if entry[0] == message_id and (not chat_key or key == chat_key)]

    def stale(self, chat_for) -> list:
        """(chat key, seq) of the notifications that no longer apply.

        *chat_for* maps a chat key to the chat record (None when the chat is
        gone: deleted, cleared away or left). Costs one lookup per live
        notification, never a scan of all chats.
        """
        with self._lock:
            items = [(k, e[3]) for k, e in self._entries.items() if e[1]]
        out = []
        for key, seq in items:
            chat = chat_for(key)
            if chat is None or chat_is_read(chat):
                out.append((key, seq))
        return out

    def shrunk(self, chat_for) -> list:
        """(chat key, new count) of tracked notifications whose chat still has
        unread messages but fewer than the notification shows (a partial read
        on the phone). The text can be refreshed quietly."""
        with self._lock:
            items = [(k, e[2]) for k, e in self._entries.items() if e[1] and e[2] > 1]
        out = []
        for key, shown in items:
            chat = chat_for(key)
            if not isinstance(chat, dict) or chat.get("_unread_count_unsynced"):
                continue
            try:
                now = int(chat.get("unreadCount") or 0)
            except (TypeError, ValueError):
                continue
            if 0 < now < shown:
                out.append((key, now))
        return out
