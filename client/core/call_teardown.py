"""The local end of a call that lost its connection."""

import logging


def end_call_without_connection(window, why: str) -> bool:
    """A call cannot outlive its signaling. No terminal `callstate` can reach us
    over a dead socket, so without this the call window stayed up and
    CallAudioSession went on reading the microphone until the app was restarted.

    Every place that gives up the connection calls it, before it drops the
    socket or the token: going offline (`_set_wa_connected`), disconnecting the
    account (`_on_disconnect`) and an account unlinked elsewhere
    (`WebSocketClient._reset_credentials_and_show_pairing`)."""
    if not getattr(window, "_active_voice_call", None):
        return False
    logging.info("[call] ending the active call: %s", why)
    try:
        window._stop_voice_call_audio()
    except Exception:
        logging.exception("[call] could not stop call audio without a connection")
    return True
