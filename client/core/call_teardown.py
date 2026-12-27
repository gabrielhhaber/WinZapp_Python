"""The local end of a call that lost its connection."""

import logging


def end_call_without_connection(window, why: str) -> bool:
    """A call cannot outlive its signaling. No terminal `callstate` can reach us
    over a dead socket, so without this the call window stayed up and
    CallAudioSession went on reading the microphone until the app was restarted.

    Going offline (`_set_wa_connected`) calls it, and so does drop_calls()."""
    if not getattr(window, "_active_voice_call", None):
        return False
    logging.info("[call] ending the active call: %s", why)
    try:
        window._stop_voice_call_audio()
    except Exception:
        logging.exception("[call] could not stop call audio without a connection")
    return True


def drop_calls(window, why: str) -> None:
    """The account is leaving: the call in progress ends here, and one that rings
    stops ringing (the event that would stop it cannot arrive any more, and the
    pairing dialog is about to cover its buttons).

    On the GUI thread, before the socket and the token go: disconnecting the
    account (`_on_disconnect`) and an account unlinked elsewhere
    (`WebSocketClient._reset_credentials_and_show_pairing`). Not when the
    connection only drops: a ring outlives a short drop."""
    end_call_without_connection(window, why)
    if not getattr(window, "_active_incoming_calls", None):
        return
    try:
        window.stop_all_incoming_call_alerts()
    except Exception:
        logging.exception("[call] could not stop an incoming call alert")
