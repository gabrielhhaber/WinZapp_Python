"""The ids of messages this WinZapp sent, bounded and evicted oldest first.

A fromMe echo whose id is here is WinZapp's own send and is skipped; any other
fromMe message came from another device. The set used to be a plain ``set``
trimmed with ``discard(next(iter(set)))``, which removes the first element in
hash order, not the oldest: in a simulation of 600 sends one of the 10 newest
ids was already gone in 1,660 of 2,000 runs. This keeps insertion order.

Callers keep taking ``main_window._own_sent_ids_lock`` around every use, as
before; the structure itself holds no lock.
"""
from collections import OrderedDict

LIMIT = 500


class OwnSentIds:
    def __init__(self, limit: int = LIMIT):
        self._limit = limit
        self._ids = OrderedDict()

    def add(self, message_id) -> None:
        """Remember *message_id*. A repeat keeps its place (the echo of an id
        seen twice must not make it look newer than its neighbours)."""
        if message_id in self._ids:
            return
        self._ids[message_id] = None
        while len(self._ids) > self._limit:
            self._ids.popitem(last=False)

    def discard(self, message_id) -> None:
        self._ids.pop(message_id, None)

    def __contains__(self, message_id) -> bool:
        return message_id in self._ids

    def __len__(self) -> int:
        return len(self._ids)

    def __iter__(self):
        return iter(self._ids)


def known_sent_ids(window) -> set:
    """The ids *window* holds now, copied under its lock."""
    lock = getattr(window, "_own_sent_ids_lock", None)
    if lock is None:
        return set()
    with lock:
        return set(window._own_sent_ids)
