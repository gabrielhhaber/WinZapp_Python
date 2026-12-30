"""Why a call ended, in the words of the client.

One end reaches the client twice, from two threads: from whatsmeow (calls.py) and from
the call layer (call_media.py). The first of the two is spoken, so both read the reason
here.
"""


def end_state(reason) -> tuple:
    """The reason of an end (CallTerminate's or meowcaller's) -> (event, state) of
    `incomingcall` and `callstate`. Any state outside ringing already makes the client
    silence the alert; the refinement changes what it says and records."""
    text = str(reason or "").lower()
    if text.startswith("server:") or text == "offer_failed":
        return "ended", "FAILED"
    # no relay brought any media; the media could not start or broke off; the relay
    # went quiet; a call link's waiting room out of the server's reach
    if text in ("relay_no_media", "media_failed", "relay_silent", "waiting_room_heartbeat_failed"):
        return "ended", "FAILED"
    if "timeout" in text:
        return "timeout", "NOT_ANSWERED"
    if "reject" in text or "decline" in text or text == "busy":
        return "ended", "REJECTED"
    if "accept" in text:            # accepted_elsewhere: answered on another device
        return "ended", "HANDLED_REMOTELY"
    return "ended", "ENDED"


def end_reason(reason) -> str:
    """What `endReason` of an end says when the state alone would mislead: "busy" is a
    call the person did not decline (meowcaller 0076)."""
    return "busy" if str(reason or "").lower() == "busy" else ""
