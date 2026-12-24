"""People WhatsApp answered it has no name for, remembered for a while.

Naming the people a message mentions asks the server about each one still
without a name (main_window/identity.py). Nothing recorded an answer that
carried no name, so the next message mentioning the same person asked again:
in one 43-minute WPPConnect session 217 numbers were asked for up to three
times. Such an answer is now kept, in memory only, for as long as Settings >
Advanced says (10 minutes by default, what the Neonize bridge gives a refused
"about": FAILURE_TTL in neonize_bridge/about_cache.py).

Only a real answer counts. A request that failed, or one made while WhatsApp
was disconnected (WPPConnect answers those 404, the Neonize bridge answers from
its own database and says so: ``answered``), says nothing about the person and
is asked again. A name that arrives by any other way (the contact list,
the person's own message) is read from the contacts before this cache is.

Pure, with the clock passed in.
"""

import threading
import time

from core.utils import is_phone_like

SECTION = "advanced"
ENABLED_KEY = "unnamed_contacts_cache_enabled"
MINUTES_KEY = "unnamed_contacts_cache_minutes"

DEFAULT_MINUTES = 10
MIN_MINUTES = 1
MAX_MINUTES = 1440      # a day
MAX_ENTRIES = 5000


def cache_enabled(settings) -> bool:
    section = (settings or {}).get(SECTION)
    return bool(section.get(ENABLED_KEY, True)) if isinstance(section, dict) else True


def cache_minutes(settings) -> int:
    """The stored time inside its range; the default for one that is not a
    number (a hand-edited settings.json)."""
    section = (settings or {}).get(SECTION)
    value = section.get(MINUTES_KEY) if isinstance(section, dict) else None
    if isinstance(value, bool) or not isinstance(value, int):
        return DEFAULT_MINUTES
    return max(MIN_MINUTES, min(value, MAX_MINUTES))


def answered(profile) -> bool:
    """Whether a /contact answer is WhatsApp's: not a request that failed (an
    empty one), nor what the Neonize bridge had stored while disconnected."""
    return bool(profile) and profile.get("connected") is not False


def name_in_profile(profile) -> str:
    """The name a /contact answer carries, or "" (a bare number is no name)."""
    return name_of(profile.get("response") if isinstance(profile, dict) else None)


def name_candidate(contact):
    """The first name a contact record carries, usable or not."""
    if not isinstance(contact, dict):
        return ""
    return (contact.get("name") or contact.get("pushname") or contact.get("pushName")
            or contact.get("displayName") or "")


def name_of(contact) -> str:
    """The name to show for a contact record, or ""."""
    name = name_candidate(contact)
    if not isinstance(name, str) or name == "Contato sem nome" or is_phone_like(name):
        return ""
    return name


class UnnamedContacts:
    """When each person was last answered with no name. Thread-safe: the scan
    and each message's own lookup run on different threads."""

    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._lock = threading.Lock()
        self._answered_at = {}      # jid -> clock reading, oldest first
        #: Counts the clears: a lookup that began before one is not remembered.
        self.epoch = 0

    def remember(self, jid, epoch=None):
        with self._lock:
            if epoch is not None and epoch != self.epoch:
                return
            self._answered_at.pop(jid, None)
            self._answered_at[jid] = self._clock()
            while len(self._answered_at) > MAX_ENTRIES:
                del self._answered_at[next(iter(self._answered_at))]

    def is_recent(self, jid, settings) -> bool:
        """Whether asking about *jid* again should wait. The time is compared
        with the setting of this moment, so a change applies at once."""
        if not cache_enabled(settings):
            return False
        with self._lock:
            answered = self._answered_at.get(jid)
        return answered is not None and self._clock() - answered < cache_minutes(settings) * 60

    def clear(self):
        with self._lock:
            self.epoch += 1
            self._answered_at.clear()
