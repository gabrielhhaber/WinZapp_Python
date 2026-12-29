"""Play a voice message from a given second.

What the transcription window's "Listen from here" uses (the `[mm:ss]` list of
a long transcription, core/transcription/segment_list.py). Functions over the
panel and not mixin methods: they read the playback that `audio_playback.py`
owns and add nothing to the panel's own surface.

A message that is loaded in the player is moved. Any other one is started the
way Enter starts it (download, decrypt, tempo, device recovery: nothing of that
is repeated here), and the second is left on the panel until the stream exists:
positions are in bytes, which cannot be computed before. The request lives only
until the next playback is asked for. Videos are left alone: their player is
another object.
"""

from __future__ import annotations

import logging

MOVED = "moved"         # it was loaded: it is now playing from that second
STARTING = "starting"   # playback was asked for and starts at that second
FAILED = "failed"


def _status_bar_changed(panel):
    # Imported here: audio_playback imports this module.
    from ui.conversation_panel.audio_playback import status_bar_changed
    status_bar_changed(panel)


def _byte_position(ctrl, seconds):
    """The position of `seconds` in this stream, or None when it has no length."""
    total = ctrl.get_length()
    if total <= 0:
        return None
    # One byte short of the end, as seek_active_playback_by() does: landing
    # on the reported length is what BASS rejects for a decoded stream.
    return max(0, min(total - 1, ctrl.seconds_to_bytes(max(0.0, float(seconds)))))


def _is_loaded(panel, msg_id) -> bool:
    return (bool(msg_id) and getattr(panel, "_audio_stream", None) is not None
            and getattr(panel, "_current_audio_id", None) == msg_id)


def seek_message_audio(panel, msg_id, seconds) -> bool:
    """Move the playback of `msg_id` to `seconds` and make sure it is playing.

    False — and nothing touched — when that message is not the one loaded in
    the player, or the position cannot be set.
    """
    if not _is_loaded(panel, msg_id):
        return False
    ctrl = getattr(panel, "_audio_tempo_ctrl", None) or panel._audio_stream
    try:
        position = _byte_position(ctrl, seconds)
        if position is None:
            return False
        ctrl.set_position(position)
        if not getattr(panel, "_is_audio_playing", False):
            ctrl.play()
            panel._is_audio_playing = True
            panel._audio_timer.Start(30)
            _status_bar_changed(panel)
        return True
    except Exception as exc:
        logging.info("[transcription] could not move the playback: %s", type(exc).__name__)
        return False


def listen_from(panel, msg, seconds) -> str:
    """Play the audio message `msg` from `seconds`, whether or not it is loaded;
    MOVED, STARTING or FAILED."""
    msg_id = (msg.get("key") or {}).get("id", "")
    if seek_message_audio(panel, msg_id, seconds):
        return MOVED
    if not msg_id:
        return FAILED
    # Loaded but not movable (a dead stream after the output device went):
    # toggling it would only pause it, so it is dropped and opened again.
    if _is_loaded(panel, msg_id):
        panel._stop_audio()
    panel._toggle_audio_message_playback(msg)
    # After the call: asking for any playback drops an earlier request.
    panel._audio_start_at = (msg_id, seconds)
    return STARTING


def take_start_position(panel, msg_id, ctrl):
    """The byte position `listen_from()` asked this new stream of `msg_id` to
    start at, or None. The request is used up."""
    wanted = getattr(panel, "_audio_start_at", None)
    if not wanted or wanted[0] != msg_id:
        return None
    panel._audio_start_at = None
    try:
        return _byte_position(ctrl, wanted[1])
    except Exception as exc:
        logging.info("[transcription] could not start at the moment asked: %s", type(exc).__name__)
        return None
