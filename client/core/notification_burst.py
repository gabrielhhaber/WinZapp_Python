"""At most a few message notifications per second.

A reconnect on a slow link can hand over hundreds of recent messages inside a
few seconds. Each one is new enough to notify, so each one played its sound:
reported as the notification sound repeating more than ten times in a row
(log of 2026-11-13: 212 notifications in 13 s, 89 of them in one second).

The limiter counts every *attempt*, refused ones included. So one chat's burst
gets its first ``limit`` notifications and then stays quiet until its arrivals
slow down, instead of clicking three times a second for as long as it lasts.
A burst spread over several chats is stopped by how many messages of one kind
of chat keep arriving (the crowd, below). Nothing else is lost: the messages are stored, counted as
unread and shown in the chat list.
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
#: A kind of chat is crowded while more messages of it than this arrived within
#: CROWD_WINDOW_SECONDS without a quiet window between them: the larger of
#: CROWD_MIN and CROWD_FACTOR times the limit, from CROWD_CHATS chats or more:
#: one or two busy conversations are never a crowd (each already has its own
#: limit). Only messages within their chat's limit are counted. A per-second window cannot see this: 8 or 60 chats at 16 messages a second
#: each stay under their own limit.
CROWD_WINDOW_SECONDS = 10.0
CROWD_MIN = 15
CROWD_FACTOR = 5
CROWD_CHATS = 3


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
      all for one kind of chat in one window (15 with the default of 3, counted
      apart for groups and private chats); a first notice refused at the ceiling
      still counts as an attempt of its chat;
    - the second and later ones of any chat also share ``GLOBAL_FACTOR`` times the
      limit in all, counted for the ones let through only;
    - while a kind of chat is crowded (see CROWD_WINDOW_SECONDS) nothing of
      that kind sounds or speaks; chats still get a silent banner, one each, up
      to BANNER_ONLY_CEILING in CROWD_WINDOW_SECONDS. It ends once a whole
      window passes with no message of that kind, or they arrive slowly enough.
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
        self._banner_only = {}           # chat -> when it was given only a silent banner
        self._crowd = {}                 # kind -> deque of recent (time, chat)
        self._crowd_banners = {}         # kind -> deque of (time, chat)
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
            self._banner_only.pop(oldest, None)

    def _crowded(self, kind: str, chat: str, counted: bool, now: float) -> bool:
        arrivals = self._crowd.setdefault(kind, deque())
        if arrivals and now - arrivals[-1][0] >= self.window:
            arrivals.clear()                     # it went quiet: the crowd ended
            self._crowd_banners.pop(kind, None)
        if counted:
            arrivals.append((now, chat))
        threshold = max(CROWD_MIN, self.limit * CROWD_FACTOR)
        while arrivals and (now - arrivals[0][0] >= CROWD_WINDOW_SECONDS
                            or len(arrivals) > threshold + 1):
            arrivals.popleft()
        return (len(arrivals) > threshold
                and len({who for _, who in arrivals}) >= CROWD_CHATS)

    def _silent_banners(self, kind: str, now: float) -> deque:
        """(time, chat) of the kind's silent banners of the last crowd window."""
        banners = self._crowd_banners.setdefault(kind, deque(maxlen=BANNER_ONLY_CEILING))
        while banners and now - banners[0][0] >= CROWD_WINDOW_SECONDS:
            banners.popleft()
        return banners

    def _crowd_verdict(self, kind: str, chat: str, now: float) -> str:
        banners = self._silent_banners(kind, now)
        if len(banners) >= BANNER_ONLY_CEILING or any(shown == chat for _, shown in banners):
            return REFUSED
        return BANNER_ONLY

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
        crowded = self._crowded(kind, chat, within_chat, now)
        since = self._banner_only.get(chat)
        if since is not None and now - since >= self.window:
            del self._banner_only[chat]          # the mark lasts its window only
            since = None
        verdict = REFUSED
        if not within_chat:
            pass
        elif crowded:
            verdict = self._crowd_verdict(kind, chat, now)
        elif since is not None:
            # Announced without a sound a moment ago: it stays so, and these
            # banners count against the ceiling like the first one.
            if len(pool["banners"]) < BANNER_ONLY_CEILING:
                verdict = BANNER_ONLY
                pool["banners"].append(now)
        elif first:
            if (len(pool["firsts"]) < self.limit * FIRST_NOTICE_FACTOR
                    and len(pool["granted"]) < self.limit * (GLOBAL_FACTOR + FIRST_NOTICE_FACTOR)):
                verdict = FULL
                pool["firsts"].append(now)
            elif len(pool["banners"]) < BANNER_ONLY_CEILING:
                verdict = BANNER_ONLY
                pool["banners"].append(now)
        elif len(pool["granted"]) < self.limit * GLOBAL_FACTOR:
            verdict = FULL
        if verdict == BANNER_ONLY:
            self._silent_banners(kind, now).append((now, chat))
            self._banner_only.setdefault(chat, now)
        else:
            self._banner_only.pop(chat, None)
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
