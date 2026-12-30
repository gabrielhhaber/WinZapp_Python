"""Tells WhatsApp whether this microphone is muted, so the others see it (Neonize
engine; the page of WPPConnect does not know that WinZapp's microphone is muted).

``tell_mute_state`` runs at every change of the call or of the microphone and sends only
what the others do not know yet. One request at a time, always the newest state: two
quick presses cannot arrive in the wrong order. It is only what they are shown, so a
failure is logged and tried again at the next change, never spoken.
"""
import logging
import threading

from core.call_matching import end_call_payload
from core.call_tone_player import call_was_connected

_LOCK = threading.Lock()


def shown_as_muted(session) -> bool:
    """Not while the sound of the computer is shared: that goes on being heard."""
    return bool(session.microphone_muted) and getattr(session, "desktop_audio", None) is None


def tell_mute_state(window) -> None:
    """On the GUI thread."""
    active = getattr(window, "_active_voice_call", None)
    session = getattr(window, "_call_audio_session", None)
    if (not active or session is None or getattr(window, "_mute_state_unsupported", False)
            or not getattr(window, "_uses_neonize", lambda: False)()
            or not call_was_connected(window)):
        return
    call = end_call_payload(active.get("call_id"))      # {} while the call has no id
    if not call:
        return
    with _LOCK:
        state = active.setdefault("mute_state", {"told": False, "sending": False})
        state["wanted"] = shown_as_muted(session)
        if state["sending"] or state["wanted"] == state["told"]:
            return
        state["sending"] = True
    threading.Thread(target=_send, args=(window, call, state), daemon=True,
                     name="call-mute-state").start()


def _send(window, call: dict, state: dict) -> None:
    while True:
        wanted = state["wanted"]
        told = _post(window, {**call, "muted": wanted})
        with _LOCK:
            if told:
                state["told"] = wanted
            if not told or state["wanted"] == wanted:
                state["sending"] = False
                return


def _post(window, body: dict) -> bool:
    try:
        status = window._post_call_control("mute", body, timeout=10).status_code
    except Exception as error:
        logging.info("[call] the microphone state was not sent (%s)", type(error).__name__)
        return False
    if status in (404, 501):
        window._mute_state_unsupported = True       # an older engine: do not ask again
    if status >= 400:
        logging.info("[call] the microphone state was not sent (HTTP %s)", status)
    return status < 400
