"""Call-bound ingress and media controls, separate from native lifecycle."""

import logging
import threading
import time

log = logging.getLogger("bridge")


def hang_up_before_closing(session):
    """`session`'s calls end while there is still a connection to say so. Never
    raises: the session closes whatever its calls do."""
    media = getattr(session, "call_media", None)
    if media is not None:
        try:
            media.hang_up_ours()
        except Exception:
            log.exception("hang up before closing")


class _Hangup:
    """One call ended by a closing session."""

    #: how long the end event is waited for after a refused hang-up, in seconds:
    #: it comes when only the sending failed (the network is down), and it is
    #: what writes the call's record; it does not when the call is unknown
    REFUSED_WAIT = 0.3

    def __init__(self, calls, call):
        self.calls, self.call = calls, call
        self.ended = threading.Event()      # its end was handled (CallMedia._call_ended)
        self._refused = False
        self._thread = threading.Thread(target=self._run, daemon=True, name="call-hangup")

    def start(self):
        self._thread.start()

    def _run(self):
        try:
            asked = self.calls.hangup(self.call["id"])
        except Exception as error:
            log.warning("call not hung up while closing (%s)", type(error).__name__)
            asked = False
        self._refused = not asked

    def wait(self, deadline):
        # The call layer reports the end before it sends the hang-up to the
        # others, so the event alone does not say it went out: the thread does.
        def left():
            return max(0.0, deadline - time.monotonic())
        self._thread.join(left())
        self.ended.wait(min(left(), self.REFUSED_WAIT) if self._refused else left())
        recording = self.call.get("recording")
        if recording is not None:
            recording.join(left())


class CallIngressMixin:
    # the hang-ups of a closing session (hang_up_ours), None until it closes
    _hangups = None
    _hangup_deadline = 0.0

    def _publish_ingress_owner_locked(self):
        """Publish one record reference while the model lock is held. Readers
        never wait for that lock; workers revalidate all mutable state."""
        active = [c for c in self._calls.values() if c['state'] == 'ACTIVE' and c.get('connected')]
        self._ingress_owner = active[-1] if active and not self._closed else None

    def enqueue_media(self, kind, data=None):
        """Capture the record on arrival, never take the native lifecycle gate
        on aiohttp's thread. Work queues cannot retarget A's packet to B."""
        if (self._closed or kind not in ('mic', 'audio_stop', 'camera', 'camera_stop', 'camera_start')
                or not isinstance(data, (dict, type(None)))):
            return False
        data = {k: v for k, v in (data or {}).items() if k in (
            'pcm', 'jpeg', 'sampleRate', 'encoding', 'mediaProtocol', 'mediaEpoch',
            'streamEpoch', 'epoch', 'native')}
        key = 'pcm' if kind == 'mic' else 'jpeg' if kind == 'camera' else None
        raw = data.get(key, '') if key else ''
        limit = 12800 if kind == 'mic' else 341336
        if key and (not isinstance(raw, (str, bytes, bytearray)) or len(raw) > limit):
            return False
        if isinstance(raw, bytearray):
            raw = data[key] = bytes(raw)
        owner = self._ingress_owner
        if owner is None or not self._matches_epoch(owner, data):
            return False
        # Encoded length is a safe upper bound on decoded bytes, rounded up.
        weight = (len(raw) + 3) // 4 * 3 if isinstance(raw, str) else len(raw)
        epoch = data.get('streamEpoch') if kind in ('mic', 'audio_stop') else data.get('epoch')
        if epoch is not None and (type(epoch) is not int or not 0 < epoch < 2**53):
            return False
        if kind in ('mic', 'audio_stop') and data.get('mediaProtocol') == 1 and epoch is None:
            return False
        if kind == 'camera_start' and data.get('mediaProtocol') == 1 and epoch is None:
            return False
        expires = time.monotonic() + .2 if kind in ('mic', 'camera') else None
        return self._ingress.submit(kind, lambda: self._dispatch_media(kind, data, owner, expires),
                                    weight=weight, owner=owner, epoch=epoch)

    def _matches_epoch(self, call, data):
        if not isinstance(data, dict):
            return False
        if 'mediaProtocol' not in data and 'mediaEpoch' not in data:
            return call.get('media_protocol') != 1  # Explicit legacy compatibility until bound.
        return (type(data.get('mediaProtocol')) is int and data['mediaProtocol'] == 1
                and isinstance(data.get('mediaEpoch'), str)
                and data['mediaEpoch'] == call.get('media_epoch'))

    def _current_owner(self, owner, expires=None):
        with self._lock:
            return (not self._closed and self._calls.get(owner['id']) is owner
                    and owner['state'] == 'ACTIVE' and owner.get('connected')
                    and (expires is None or time.monotonic() <= expires))

    def _dispatch_media(self, kind, data, owner, expires=None):
        if kind in ('mic', 'audio_stop'):
            with self._lifecycle:
                if not self._current_owner(owner, expires):
                    return False
                if kind == 'mic':
                    self.microphone(data)
                else:
                    self.stop_microphone(data)
            return True
        if not self._current_owner(owner, expires):
            return False
        # Never hold the audio lifecycle gate across ffmpeg construction.
        if kind == 'camera':
            self.camera_frame(data, expected=owner)
        elif kind == 'camera_stop':
            self.camera_stop(data, expected=owner)
        elif kind == 'camera_start':
            self.camera_start(data, expected=owner)
        return True

    #: how long closing a session waits for its hang-ups, in seconds
    HANGUP_LIMIT = 2.0

    def hang_up_ours(self, limit=None):
        """Ends the calls this client placed or is in, before the session
        disconnects: otherwise the others stay in a call with somebody who is
        gone. One that only rings here is left to the account's other devices.

        Waits until each hang-up went out and its record was written (the
        phone's call history needs the connection too), all together for `limit`
        seconds from the first close: a connection that does not answer holds
        nothing. A second close asks nothing again and waits for the same ones.
        """
        with self._lock:
            if self._closed:
                return
            if self._hangups is None:
                self._hangups = {}
                self._hangup_deadline = time.monotonic() + (
                    self.HANGUP_LIMIT if limit is None else limit)
            started = []
            for call in self._calls.values():
                if (call.get("outgoing") or call.get("connected")) and call["id"] not in self._hangups:
                    hangup = _Hangup(self.calls, call)
                    self._hangups[call["id"]] = hangup
                    started.append(hangup)
            hangups, deadline = list(self._hangups.values()), self._hangup_deadline
        for hangup in started:
            hangup.start()
        for hangup in hangups:
            hangup.wait(deadline)

    def _placed_while_closing(self, call_id):
        """A call whose offer went out while the session was closing: nobody
        else is left to end it. True if it was hung up here."""
        if self._hangups is None:
            return False
        try:
            return bool(self.calls.hangup(call_id))
        except Exception as error:
            log.warning("call not hung up while closing (%s)", type(error).__name__)
            return False

    def _call_ended(self, call, recording):
        """The end of `call` was handled; `recording` is the thread writing its
        record, if any."""
        call["recording"] = recording if isinstance(recording, threading.Thread) else None
        with self._lock:
            hangup = (self._hangups or {}).get(call["id"])
        if hangup is not None and hangup.call is call:
            hangup.ended.set()

    def close(self):
        self._closed = True
        self._ingress_owner = None
        self._ingress.close()
        with self._lock:
            calls = list(self._calls)
            self._audio_readers.clear()
        if self.video is not None:
            for call_id in calls:
                self.video.end(call_id)

    def camera_frame(self, data, *, expected=None):
        if self.video is not None:
            call = self._media_call(data, expected)
            if call is not None:
                epoch = data.get('epoch') if isinstance(data, dict) else None
                if epoch is not None:
                    if type(epoch) is not int or epoch < call.get('camera_epoch', 0) or epoch <= call.get('camera_stopped_epoch', 0):
                        return
                    if epoch > call.get('camera_epoch', 0):
                        kwargs = {'expected_epoch': call['media_epoch']} if expected is not None else {}
                        self.video.camera_stop(call['id'], False, **kwargs)
                    call['camera_epoch'] = epoch
                kwargs = {'expected_epoch': call['media_epoch']} if expected is not None else {}
                self.video.camera_frame(call['id'], data, **kwargs)

    def camera_stop(self, data=None, *, expected=None):
        if self.video is not None:
            call = self._media_call(data, expected)
            if call is None:
                return
            epoch = data.get('epoch') if isinstance(data, dict) else None
            if epoch is not None:
                if type(epoch) is not int or epoch < call.get('camera_epoch', 0):
                    return
                call['camera_stopped_epoch'] = max(epoch, call.get('camera_stopped_epoch', 0))
            native = isinstance(data, dict) and data.get("native") is True
            kwargs = {'expected_epoch': call['media_epoch']} if expected is not None else {}
            self.video.camera_stop(call['id'], native, **kwargs)

    def camera_start(self, data=None, *, expected=None):
        if self.video is not None:
            call = self._media_call(data, expected)
            if call is not None:
                kwargs = {'expected_epoch': call['media_epoch']} if expected is not None else {}
                epoch = data.get('epoch') if isinstance(data, dict) else None
                if isinstance(data, dict) and data.get('mediaProtocol') == 1 and epoch is None:
                    return False
                if epoch is not None:
                    if (type(epoch) is not int or not 0 < epoch < 2**53
                            or epoch < call.get('camera_epoch', 0)
                            or epoch <= call.get('camera_stopped_epoch', 0)):
                        return False
                    if epoch > call.get('camera_epoch', 0):
                        self.video.camera_stop(call['id'], False, **kwargs)
                        call['camera_epoch'] = epoch
                self.video.camera_start(call['id'], **kwargs)

    def _media_call(self, data, expected=None):
        with self._lock:
            active = [c for c in self._calls.values() if c['state'] == 'ACTIVE' and c.get('connected')]
            call = active[-1] if active else None
        return call if (call is not None and (expected is None or call is expected)
                        and self._matches_epoch(call, data or {}) and not self._closed) else None
