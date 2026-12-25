"""At most a few message notifications per second.

A reconnect on a slow link can hand over hundreds of recent messages inside a
few seconds. Each one is new enough to notify, so each one played its sound:
reported as the notification sound repeating more than ten times in a row
(log of 2026-11-13: 212 notifications in 13 s, 89 of them in one second).

The limiter counts every *attempt*, refused ones included. So a burst gets its
first ``limit`` notifications and then stays quiet until the arrivals slow
down to under ``limit`` per ``window`` seconds, instead of clicking three
times a second for as long as the burst lasts. Nothing else is lost: the
messages are stored, counted as unread and shown in the chat list.
"""

import logging
import time
from collections import OrderedDict, deque

#: Notifications let through per window, unless Settings > General >
#: Notifications says otherwise (`general.notification_burst_limit`).
BURST_LIMIT = 3
BURST_LIMIT_MIN = 1
BURST_LIMIT_MAX = 20
SETTINGS_KEY = "notification_burst_limit"
#: Length of the window, in seconds.
BURST_WINDOW_SECONDS = 1.0

_ATTR = "_notification_burst_limiter"


#: Most chats whose recent attempts are remembered at once (oldest dropped).
MAX_TRACKED_CHATS = 256
#: All the second and later notifications of every chat together may be this
#: many times the per-chat limit in one window.
GLOBAL_FACTOR = 3
#: Chats allowed to notify for the first time in a window, whatever the rest do,
#: as a multiple of the per-chat limit: a reconnect handing over messages of a
#: hundred chats still stays a handful of banners.
FIRST_NOTICE_FACTOR = 2


FULL = "full"
BANNER_ONLY = "banner_only"
REFUSED = "refused"
#: Silent banners (no sound, no speech) per window and per kind of chat once
#: the sound ceiling is reached: a reconnect handing over a hundred chats still
#: stays a score of banners, and the rest are in the list as unread.
BANNER_ONLY_CEILING = BURST_LIMIT_MAX


class NotificationBurstLimiter:
    """Sliding window over notification attempts. Main thread only.

    The limit is per chat. A chat that sends a flood of messages used up the one
    shared allowance of every other chat for as long as the flood lasted (the
    refused attempts counted too), so a private message that arrived beside two
    busy groups could stay silent. Now:

    - a chat gets ``limit`` notifications per window, its refused attempts
      counted, as before for the flood this exists for (reports of 212
      notifications in 13 s);
    - the first notification of a chat in a window is never held back by what
      other chats did, up to ``FIRST_NOTICE_FACTOR`` times the limit of such chats in that window, so a
      chat that rarely writes is never starved;
    - nothing exceeds ``GLOBAL_FACTOR + FIRST_NOTICE_FACTOR`` times the limit in
      all for one kind of chat (15 a second with the default of 3, counted
      apart for groups and private chats), the most a flood over many chats
      can make; a first notice refused at the ceiling still counts as an
      attempt of its chat;
    - the second and later ones of any chat also share ``GLOBAL_FACTOR`` times the
      limit in all, counted for the ones let through only.
    """

    def __init__(self, limit: int = BURST_LIMIT,
                 window: float = BURST_WINDOW_SECONDS, clock=time.monotonic):
        self.window = window
        self._clock = clock
        self._chats = OrderedDict()      # chat -> deque of attempt times
        # Per kind of chat (groups and everything else), so a hundred groups
        # never use up what a private message is owed.
        self._pools = {}                 # kind -> {"granted", "firsts", "banners"} deques
        self._refusing = set()
        self._banner_only = set()        # chats given only a silent banner this window
        self.set_limit(limit)

    def set_limit(self, limit: int) -> None:
        """Change the limit, keeping the attempts already counted."""
        self.limit = limit
        for chat, attempts in self._chats.items():
            # Only the newest `limit` attempts can decide the next answer.
            self._chats[chat] = deque(attempts, maxlen=limit)

    def _prune(self, now: float) -> None:
        window = self.window
        for pool in self._pools.values():
            for times in pool.values():
                while times and now - times[0] >= window:
                    times.popleft()
        while self._chats:
            oldest = next(iter(self._chats))
            attempts = self._chats[oldest]
            while attempts and now - attempts[0] >= window:
                attempts.popleft()
            if attempts and len(self._chats) < MAX_TRACKED_CHATS:
                break
            del self._chats[oldest]       # idle for a window, or over the bound
            self._refusing.discard(oldest)
            self._banner_only.discard(oldest)

    def allow(self, chat: str = "") -> bool:
        """Record one attempt of *chat* and say whether it may make a sound and
        a spoken line (and a banner). See decide() for the middle answer."""
        return self.decide(chat) == FULL

    def decide(self, chat: str = "") -> str:
        """Record one attempt of *chat*: FULL (sound, speech and banner),
        BANNER_ONLY (a silent banner: the sound ceiling is reached but the
        chat is new in this window, so it is not left unannounced) or REFUSED."""
        now = self._clock()
        self._prune(now)
        attempts = self._chats.get(chat)
        if attempts is None:
            attempts = self._chats[chat] = deque(maxlen=self.limit)
        else:
            self._chats.move_to_end(chat)
        while attempts and now - attempts[0] >= self.window:
            attempts.popleft()
        first = not attempts
        within_chat = len(attempts) < self.limit
        attempts.append(now)
        kind = "group" if str(chat).endswith("@g.us") else "direct"
        pool = self._pools.setdefault(
            kind, {"granted": deque(), "firsts": deque(), "banners": deque()})
        verdict = REFUSED
        if within_chat and first:
            if (len(pool["firsts"]) < self.limit * FIRST_NOTICE_FACTOR
                    and len(pool["granted"]) < self.limit * (GLOBAL_FACTOR + FIRST_NOTICE_FACTOR)):
                verdict = FULL
                pool["firsts"].append(now)
            elif len(pool["banners"]) < BANNER_ONLY_CEILING:
                verdict = BANNER_ONLY
                pool["banners"].append(now)
        elif within_chat:
            if chat in self._banner_only:
                verdict = BANNER_ONLY            # announced without a sound: it stays so
            elif len(pool["granted"]) < self.limit * GLOBAL_FACTOR:
                verdict = FULL
        if verdict == BANNER_ONLY:
            self._banner_only.add(chat)
        else:
            self._banner_only.discard(chat)
        if verdict == FULL:
            pool["granted"].append(now)
        if verdict == REFUSED and chat not in self._refusing:
            self._refusing.add(chat)
            logging.info(
                "[notif-burst] more than %s notifications in %.1fs from one chat "
                "(or too many chats at once); staying quiet until it ends.",
                self.limit, self.window)
        elif verdict != REFUSED:
            self._refusing.discard(chat)
        return verdict


def burst_limit(settings) -> int:
    """The saved limit, kept within its bounds; anything else is the default."""
    general = settings.get("general") if isinstance(settings, dict) else None
    value = general.get(SETTINGS_KEY) if isinstance(general, dict) else None
    if isinstance(value, bool) or not isinstance(value, int):
        return BURST_LIMIT
    return max(BURST_LIMIT_MIN, min(BURST_LIMIT_MAX, value))


def notification_allowed(window, chat: str = "") -> bool:
    """Whether *window* (a MainWindow or a test stub) may make a sound and a
    spoken line for *chat* now. *chat* is any stable key of the conversation
    (its JID); callers that have none share one."""
    return notification_verdict(window, chat) == FULL


def notification_verdict(window, chat: str = "") -> str:
    """FULL, BANNER_ONLY or REFUSED for *chat* now (see NotificationBurstLimiter)."""
    limit = burst_limit(getattr(window, "settings", None))
    limiter = getattr(window, _ATTR, None)
    if not isinstance(limiter, NotificationBurstLimiter):
        limiter = NotificationBurstLimiter(limit)
        try:
            setattr(window, _ATTR, limiter)
        except Exception:
            return FULL
    elif limiter.limit != limit:
        limiter.set_limit(limit)
    return limiter.decide(chat)


def log_background_skip(reason: str, tid: str = "-") -> None:
    """Say in log.log why a message got no background notification.

    Without this line a notification dropped on purpose (muted or archived
    chat, the setting off, the burst limit) left no trace, and a report of
    "no notifications outside WinZapp" (#795) could not be told apart from a
    toast that never reached Windows. *reason* is one of the fixed codes of
    core/notification_decision.py, never a JID, a name or message text.
    """
    from core.notification_decision import SUPPRESSED, log_decision
    log_decision(SUPPRESSED, tid, reason, channel="background")
