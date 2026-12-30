"""A call that comes in while another one is in progress.

It is kept where every received call is (``_active_incoming_calls``), so its end, the
popup, the bar and the global keys treat it as the others, with ``waiting`` in its
details. While it waits it beeps once instead of ringing and does not touch the speaker
of the call in progress; answering it hangs that one up first (``hang_up_and_answer``),
and it rings like any other once that one is over by itself (``call_is_over``).
Everything here runs on the GUI thread.

The Neonize engine holds several calls. WhatsApp Web's holds one: with WPPConnect the
server keeps the offer of the second out of it until the first is over
(``api_patches/src/util/callWaiting.ts``) and marks its event ``waiting``.
"""
import logging

from core.call_tone_player import play_waiting_tone
from main_window.exit_silence import calls_closed

#: What the answer buttons say while the call waits: they also end the current one.
SWAP_LABELS = {
    "incoming_call_answer_button": "incoming_call_swap_button",
    "incoming_call_answer_with_video_button": "incoming_call_swap_with_video_button",
    "incoming_call_answer_without_video_button": "incoming_call_swap_without_video_button",
}


def button_label_key(key: str, waiting: bool) -> str:
    """The catalog key of the label of a button of the incoming call. The shortcut of
    the button stays the one of *key*."""
    return SWAP_LABELS.get(key, key) if waiting else key


def can_wait(window, active: dict, event: dict) -> bool:
    """Whether the call of *event*, offered during the call *active*, is announced:
    another call, which the engine can hold or the server keeps for it."""
    call_id = event.get("id")
    if not call_id or call_id in (active.get("call_id"), active.get("identity")):
        return False
    return (event.get("waiting") is True
            or bool(getattr(window, "_uses_neonize", lambda: False)()))


def any_waiting(window) -> bool:
    return any(details.get("waiting") for _identity, details in _received(window))


def announce_beep(window) -> None:
    """The short beep, unless the user turned the sound of a received call off."""
    from core.sound_system import sound_event_enabled
    ring = getattr(window, "call_incoming_sound", None)
    pack = getattr(window, "settings", {}).get("sound_events", {}).get(
        getattr(ring, "pack_id", None)) or {}
    if sound_event_enabled(pack.get("call_incoming"), "call_incoming"):
        play_waiting_tone(window)


def hang_up_and_answer(window, identity: str, with_video) -> bool:
    """The user answers the call *identity* during another one. False when that call
    does not wait. The answer goes out in ``call_is_over``, once the current is over."""
    details = getattr(window, "_incoming_call_details", {}).get(identity) or {}
    if not details.get("waiting"):
        return False
    if "answer_next" in details:
        return True             # asked already: the current one is ending
    if getattr(window, "_wa_connected", True) is False:
        # the answer could not leave: do not lose the current call for nothing
        t = window.i18n.t
        window.output(t("incoming_call_answer_failed").format(
            error=t("voice_call_error_no_connection")), interrupt=True)
        return True
    details["answer_next"] = {"with_video": with_video}
    window._close_incoming_call_dialog(identity)
    window.end_active_call(source="the answer to the call that waits", grace_seconds=0)
    return True


def call_in_progress(window) -> None:
    """Another call was answered while these rang: they wait from now on. Not with
    WPPConnect, which has no second call to answer later (see above)."""
    if not getattr(window, "_uses_neonize", lambda: False)():
        return
    ringing = [identity for identity, details in _received(window)
               if not details.get("waiting")]
    if not ringing:
        return
    for identity in ringing:
        _set_waiting(window, identity, True)
    window.call_incoming_sound.stop()
    window._sync_incoming_call_bar()


def call_is_over(window) -> None:
    """No call in progress any more: answers the one the user chose, or lets those
    that waited ring."""
    waiting = [(identity, details) for identity, details in _received(window)
               if details.get("waiting")]
    if not waiting or calls_closed(window):
        return
    chosen = None
    for identity, details in waiting:
        answer = details.pop("answer_next", None)
        _set_waiting(window, identity, False)
        if answer is not None and chosen is None:
            chosen = (identity, answer["with_video"])
    if chosen is not None:
        logging.info("[call] the other call is over: answering the one that waited")
        window.accept_incoming_call(chosen[0], with_video=chosen[1])
        return                  # any other one waits again: call_in_progress
    window._start_incoming_call_audio_monitor(waiting[0][0])
    window.call_incoming_sound.play()
    window._sync_incoming_call_bar()


def _received(window) -> list:
    details = getattr(window, "_incoming_call_details", {})
    return [(identity, details.get(identity) or {})
            for identity in getattr(window, "_active_incoming_calls", {})]


def _set_waiting(window, identity: str, waiting: bool) -> None:
    details = window._incoming_call_details[identity]
    if waiting:
        details["waiting"] = True
    else:
        details.pop("waiting", None)
    dialog = getattr(window, "_incoming_call_dialogs", {}).get(identity)
    if dialog is not None:
        dialog.set_waiting(waiting)
