"""The local end of a call that lost its connection."""

import logging
import threading
import time

from core.call_matching import end_call_payload

# How long a Neonize call outlives its signaling, and how often the bridge is
# asked about it meanwhile. The audio goes through the call's own relay, so a
# WhatsApp reconnection (usually a second or two) does not touch it. Bounded
# because the other person's hang-up cannot reach us before the reconnection.
HOLD_LIMIT = 90.0
HOLD_EVERY = 5.0
# Answers in a row the bridge may fail to give before it counts as gone.
HOLD_MISSES = 3


def end_call_without_connection(window, why: str) -> bool:
    """A call cannot outlive its signaling. No terminal `callstate` can reach us
    over a dead socket, so without this the call window stayed up and
    CallAudioSession went on reading the microphone until the app was restarted.

    connection_lost() and drop_calls() call it."""
    if not getattr(window, "_active_voice_call", None):
        return False
    logging.info("[call] ending the active call: %s", why)
    try:
        window._stop_voice_call_audio()
    except Exception:
        logging.exception("[call] could not stop call audio without a connection")
    return True


def connection_lost(window, why: str, confirmed: bool = False) -> None:
    """WhatsApp went offline (`_set_wa_connected`). With Neonize the call is held
    for a while (`_hold_call`); with WPPConnect, whose call lives in the page that
    just lost its connection, or when the account is known to be unlinked
    (`confirmed`), it ends at once."""
    active = getattr(window, "_active_voice_call", None)
    if not active:
        return
    if confirmed or not getattr(window, "_uses_neonize", lambda: False)():
        end_call_without_connection(window, why)
        return
    if getattr(window, "_held_call", None) is active:
        return                          # already being watched
    window._held_call = active
    logging.info("[call] holding the active call: %s", why)
    threading.Thread(target=_hold_call, args=(window, active), daemon=True,
                     name="call-hold").start()


def _bridge_call_live(window, active):
    """Whether the bridge still has this call; None when it did not answer.
    A call that has no id yet is still being placed: it counts as live."""
    payload = end_call_payload(active.get("call_id"))
    if not payload:
        return True
    try:
        response = window._post_call_control("status", payload, timeout=4)
        if response.status_code >= 400:
            return None
        status = (response.json() or {}).get("response")
        # ringing: the answer the user gave is still on its way
        return status["live"] is True or status.get("state") == "INCOMING_RING"
    except Exception as error:
        logging.info("[call] the bridge did not say whether the call goes on (%s)",
                     type(error).__name__)
        return None


def _hold_call(window, active, pause=time.sleep, clock=time.monotonic) -> None:
    """On its own thread: keeps `active` through a drop, until WhatsApp is back,
    the bridge no longer has the call or HOLD_LIMIT passes."""
    deadline = clock() + HOLD_LIMIT
    misses = 0
    try:
        while True:
            pause(HOLD_EVERY)
            live = _bridge_call_live(window, active)
            misses = misses + 1 if live is None else 0
            if (getattr(window, "_shutting_down", False)
                    or getattr(window, "_active_voice_call", None) is not active):
                return                  # it ended, or another call replaced it
            if live is False or misses >= HOLD_MISSES:
                why = "the bridge no longer has it"
            elif getattr(window, "_wa_connected", False):
                logging.info("[call] connection back; the call goes on")
                return
            elif clock() >= deadline:
                why = "WhatsApp stayed offline"
            else:
                continue
            _end_held_call(window, active, why)
            return
    finally:
        if getattr(window, "_held_call", None) is active:
            window._held_call = None


def _end_held_call(window, active, why: str) -> None:
    """Ends it on both sides: ended only here, the other person would stay in a
    silent call and the bridge would keep the next calls from ringing. With
    WhatsApp still offline the hang-up is not delivered: the bridge lets go of
    the call, and the other side ends it when it misses our media."""
    call_id = str(active.get("call_id") or "")
    attempt = getattr(window, "_outgoing_call_attempt", None)
    if attempt is not None and not end_call_payload(call_id):
        attempt["cancelled"] = True     # its worker ends the call it is placing
    end_call_without_connection(window, why)
    if end_call_payload(call_id):
        window._ensure_page_call_ended(call_id, delay=0)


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
