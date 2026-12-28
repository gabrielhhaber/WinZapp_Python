"""Events that happen while no WinZapp is listening, kept for when one is.

WhatsApp hands over what a device missed once: the bridge acknowledges it and
it is gone from the server. The bridge can be connected to WhatsApp with nobody
on its Socket.IO side: it resumes by itself the accounts that were on when it
last died (Windows shut down, a crash), the window that used it may have
crashed, or the local socket may be reconnecting. Every event of that time was
sent to an empty room. Seen in a bridge.log: 1,000 messages and 1,801 items
announced, 6 seconds before the client's socket connected.

A new message is fetched again by the client's sync. What an event *changes* is
not: a message or status deleted, an edit, a reaction, a star, a renamed group.

So those events wait here, in order, and go out when a client joins the room.
Only events that state a fact that still holds later are kept: a call ringing,
"typing", a call's audio or a login notice would be a lie by then.

Everything but `clear()` runs on the aiohttp loop, so there is no lock.
"""
import asyncio
import logging
from collections import deque

log = logging.getLogger("bridge")

#: Oldest events go first past this. A long absence was measured at 2,460 items.
LIMIT = 4000
#: The room is joined inside the connect handler, before the client has been
#: told it is connected; a moment later it can take events.
SETTLE_SECONDS = 0.2
#: The loop serves everything else between two batches this long.
BATCH = 25

KEPT = frozenset({
    "announcement-replies", "block-state-changed", "channels-changed",
    "chat-cleared", "chat-deleted", "chat-settings-changed",
    "chat-timer-changed", "chats-update", "contact-state-changed",
    "contacts.update", "event-changed", "groups.update",
    "message-deleted-for-me", "message-pin-changed", "message-star-changed",
    "offline-sync", "onack", "onpollresponse", "onreactionmessage",
    "onrevokedmessage", "onupdatelabel", "privacy-settings-changed",
    "profile-picture-changed", "received-message", "status-viewed",
})


def someone_listens(sio, room):
    manager = getattr(sio, "manager", None)
    if manager is None:
        return True
    return next(iter(manager.get_participants("/", room)), None) is not None


class PendingEvents:
    """The events of one session that nobody was there to receive."""

    def __init__(self, limit=LIMIT):
        self._kept = deque(maxlen=limit)
        self._dropped = 0
        self._releasing = False

    def __len__(self):
        return len(self._kept)

    def clear(self):
        """The account left: what is kept belongs to nobody now."""
        self._kept.clear()
        self._dropped = 0

    async def send(self, sio, room, event, data):
        """Emits to the room, or keeps the event if it would be lost. While
        older events are still waiting a new one queues behind them."""
        if event not in KEPT or (not self._kept and someone_listens(sio, room)):
            await sio.emit(event, data, room=room)
            return
        if len(self._kept) == self._kept.maxlen:
            self._dropped += 1
        self._kept.append((event, data))
        if someone_listens(sio, room):
            await self.release(sio, room)

    async def release(self, sio, room):
        """A client joined the room: hands it what is waiting, in order. Stops,
        keeping the rest, if it leaves meanwhile."""
        if self._releasing or not self._kept:
            return
        self._releasing = True
        sent = 0
        try:
            await asyncio.sleep(SETTLE_SECONDS)
            while self._kept and someone_listens(sio, room):
                event, data = self._kept.popleft()
                try:
                    await sio.emit(event, data, room=room)
                except Exception as exc:
                    log.warning("kept event %s not delivered: %s", event, type(exc).__name__)
                sent += 1
                if sent % BATCH == 0:
                    await asyncio.sleep(0)
        finally:
            self._releasing = False
            log.info("kept events delivered: %d, still waiting %d, dropped %d",
                     sent, len(self._kept), self._dropped)
            self._dropped = 0
