"""BASS's own word that a channel played to its end.

A stopped channel near its end is not proof that it finished: a device that
failed, a stop of the whole output or an exit leaves it stopped just as close
(measured: a stop 10 to 200 ms before the end looks the same as the end by
position and by state). BASS_SYNC_END is raised only when the channel really
runs out of data, so it is what separates the end from a cut-off. Measured at
the app's speeds (tempo 0, 50, 100), for 0.2 s and 2 s clips, plain, paused
several times and after a seek next to the end: it fired exactly once in all
cases, and never when the channel was stopped from outside.

The callback runs on a BASS thread and only sets a flag.
"""
import atexit
import itertools
import logging
import threading

# How the native callback's life is made safe (BASS documentation: SYNCPROC,
# BASS_ChannelSetSync, BASS_ChannelRemoveSync, BASS_StreamFree):
#
# - A non-mixtime sync such as BASS_SYNC_END runs on BASS's single dedicated
#   sync thread, not on ours, so it can run while we close or free anything.
#   The documentation does not say whether BASS_ChannelRemoveSync waits for a
#   callback that is already running, and it says nothing about a callback after
#   the channel was freed.
# - So no guess about "how long is long enough" is made. There is ONE native
#   callback for the whole process (_CALLBACK), created once and never released,
#   so BASS can never call freed code, whatever the timing, a failed
#   RemoveSync, a reused channel handle, BASS_Free and re-initialisation.
# - What changes per registration is only its identity: the `user` value given to
#   BASS_ChannelSetSync is a number from a counter that is never reused. The
#   callback looks the number up and sets that registration's Event; a number
#   that is no longer registered (closed, or from a channel that was replaced)
#   is ignored. A late call from a previous playback therefore cannot touch the
#   next one.
# - The callback does nothing but a lookup and Event.set(): no Python object of
#   the playback is referenced from the native side.
# - At interpreter exit the registrations are removed (best effort); the process
#   normally ends with os._exit, which runs no Python at all.
_EVENTS: dict = {}
_KEYS = itertools.count(1)
_LOCK = threading.Lock()
_CALLBACK = None
_CALLBACK_LOCK = threading.Lock()
_LIVE: dict = {}                # key -> (channel handle, sync handle)
_GENERATION = 0                 # raised when BASS frees every channel at once


def channels_freed() -> None:
    """BASS_Free is about to end every channel, and the syncs with them (BASS
    frees a channel's syncs with it). Registrations made before this are
    forgotten and never removed: RemoveSync is only ever called for a channel
    this module has not seen freed, so no handle of a freed channel is used."""
    global _GENERATION
    with _LOCK:
        _GENERATION += 1
        _LIVE.clear()
        _EVENTS.clear()


def _on_end(_sync, _channel, _data, user):
    try:
        with _LOCK:
            event = _EVENTS.get(user or 0)
        if event is not None:
            event.set()
    except Exception:
        pass                    # never let an exception cross into BASS


def _callback(bass):
    global _CALLBACK
    with _CALLBACK_LOCK:
        if _CALLBACK is None:
            _CALLBACK = bass.SYNCPROC(_on_end)       # lives as long as the process
        return _CALLBACK


class EndSignal:
    def __init__(self, handle):
        self.fired = threading.Event()
        self.installed = False
        self._handle = handle
        self._sync = 0
        self._key = 0
        self._generation = _GENERATION
        key = 0
        try:
            from sound_lib.external import pybass as bass
            key = next(_KEYS)
            with _LOCK:
                _EVENTS[key] = self.fired
            sync = bass.BASS_ChannelSetSync(handle, bass.BASS_SYNC_END, 0, _callback(bass), key)
            if sync:
                # Not BASS_SYNC_ONETIME: measured with it, 4 of 600 natural ends
                # were never reported (0 of 600 without it).
                self._sync, self._key, self.installed = sync, key, True
                with _LOCK:
                    _LIVE[key] = (handle, sync)
            else:
                with _LOCK:
                    _EVENTS.pop(key, None)
        except Exception as exc:
            logging.debug("[end_signal] no end sync: %s", exc)
            if key:
                with _LOCK:
                    _EVENTS.pop(key, None)

    def is_set(self) -> bool:
        return self.fired.is_set()

    def close(self) -> None:
        """Forget the registration and remove the sync from the channel (a
        no-op when the channel is already freed, which took it along).
        Idempotent. The callback itself is not touched: it is permanent.

        Order that keeps this safe: close the signal BEFORE the stream is
        stopped and dropped (a stream freed first would take its sync with it,
        and the handle may be reused), and channels_freed() before BASS_Free."""
        key, sync = self._key, self._sync
        self._key, self._sync, self.installed = 0, 0, False
        if not key:
            return
        with _LOCK:
            _EVENTS.pop(key, None)
            _LIVE.pop(key, None)
            gone = self._generation != _GENERATION
        if gone:
            return          # the channel was freed with BASS; its sync went with it
        try:
            from sound_lib.external import pybass as bass
            bass.BASS_ChannelRemoveSync(self._handle, sync)
        except Exception as exc:
            logging.debug("[end_signal] removing the sync failed: %s", exc)


def close_signal(signal) -> None:
    """Close an EndSignal that may be None. Never raises."""
    if signal is None:
        return
    try:
        signal.close()
    except Exception:
        logging.debug("[end_signal] close failed", exc_info=True)


def live_count() -> int:
    with _LOCK:
        return len(_EVENTS)


def _remove_all_at_exit() -> None:
    with _LOCK:
        live = list(_LIVE.items())
        _LIVE.clear()
        _EVENTS.clear()
    try:
        from sound_lib.external import pybass as bass
        for _key, (handle, sync) in live:
            bass.BASS_ChannelRemoveSync(handle, sync)
    except Exception:
        pass


atexit.register(_remove_all_at_exit)
