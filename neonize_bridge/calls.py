"""Calls in the bridge: what whatsmeow can do with a call.

It receives the offer and the end of a call (CallOffer, CallTerminate) and knows
how to reject a call that is ringing (RejectCall). With WinZapp's neonize build a
session also has `call_media` (call_media.py, meowcaller): then `call/offer`,
`call/group/offer`, `call/upgrade-video`, `call/accept`, `call/end`,
`call/ensure-ended`, `call/status`, `call/mute` and `call/audio/enable` place, answer and
carry voice and video calls, one-to-one or to a group. Without it (an older
build) they answer 501, and so do video (without ffmpeg, or a DLL without
neonize 0006) and group calls (a DLL without 0007), instead of pretending to
have worked. `call/diagnostics` answers what the
bridge knows of its call layer (`diagnostics`): WPPConnect's version reads the
page's VoIP stack, which does not exist here.

The formats of the events are the ones the client reads in core/websocket_client.py
(`incomingcall` and `callstate`); those of the refusal, the ones in
main_window/calls.py (`/call/reject` with {"callId"} or {} and a response with
`via`/`call.state`).

The pure functions are at the top (tested in test_calls.py); `register_routes`
wires the routes and `register_events` wires neonize's events to a session.
"""
import asyncio
import logging
import threading
import time

from aiohttp import web

import system_messages
import msgmap
import call_log_sync
import call_trace
import ongoing_calls
from call_end import end_reason, end_state
from redaction import redact
from call_placement_errors import placement_failure
from inputs import body_of
from loop_threads import in_thread
from responses import connected

log = logging.getLogger("bridge")

# A ring lasts about 2 minutes at most; what is far past that is no longer
# ringing and would only take memory.
RING_TTL = 600
# A call's offer is kept for as long as an answered call may still go on: its
# end (<terminate>) says neither the group nor whether it was a video call.
OFFER_TTL = 6 * 3600
# How long a call another device answered keeps new calls from ringing here when
# its end never reaches us. Short on purpose: a call that rings here while the
# phone is busy harms nothing (an unanswered ring is never refused), while one
# that stays silent is missed.
REMOTE_BUSY_TTL = 10 * 60
# How many calls that are over are remembered, for a late signal about them.
ENDED_KEPT = 200
# Past this many seconds from the offer's own time, an incoming call nobody
# answered is surely over on the caller's side. The call layer keeps such a
# call open forever when its end never reaches us (an offer delivered from
# the offline queue whose caller gave up meanwhile: one stayed "awaiting
# Answer/Reject" for 9 minutes), so the bridge stops ringing it then.
RING_LIMIT = 150
# How long after the phone's CallAccept the end of the ring is waited for: both
# notices of it can be lost, and it rang here until RING_LIMIT.
ACCEPT_SETTLE = 3

NO_VIDEO_REASON = "video calls are not available through this bridge"
NO_GROUP_REASON = "group calls are not available through this bridge"
NO_MUTE_REASON = "this neonize build cannot tell that the microphone is muted"
# What needs the call layer (call_media.py); without it, 501.
MEDIA_ROUTES = ("call/offer", "call/group/offer", "call/upgrade-video", "call/accept",
                "call/end", "call/ensure-ended", "call/status", "call/audio/enable",
                "call/mute")
NO_MEDIA_REASON = "this neonize build cannot place, answer or carry calls"


def attribute(node, name) -> str:
    """The first attribute `name` of the node or of any descendant ('' if none).
    `node` is a neonize Node (Tag, Attrs[name/text], Nodes)."""
    for a in node.Attrs:
        if a.name == name and a.text:
            return a.text
    for child in node.Nodes:
        found = attribute(child, name)
        if found:
            return found
    return ""


def has_tag(node, tag) -> bool:
    """Whether the node or any descendant has the tag (a video offer brings <video/>)."""
    if node.Tag == tag:
        return True
    return any(has_tag(child, tag) for child in node.Nodes)


def _jid_text(jid) -> str:
    if jid is None or not getattr(jid, "User", ""):
        return ""
    return msgmap.jid_wpp(f"{jid.User}@{jid.Server}")


def caller(meta) -> str:
    """The id of whoever called, in WPPConnect's format. Prefers the number (@c.us)
    over the @lid when whatsmeow delivers both; the client knows how to resolve both."""
    creator = _jid_text(meta.callCreator)
    alternative = _jid_text(meta.callCreatorAlt)
    if creator.endswith("@lid") and alternative and not alternative.endswith("@lid"):
        return alternative
    return creator or alternative


def from_this_account(meta, me, lid) -> bool:
    """True when the call's creator is this account itself: its phone (or
    another linked device) started the call, and adding someone to it sends
    this device the group invite too. It is never a call to ring here, nor one
    to refuse: a refusal from here carries this account as the creator and
    takes the phone out of its own call (reported 2026-11-13: the call rang
    here "as if she were calling herself", and 2.5 min later the unanswered
    ring was refused and she dropped while the others stayed). `me`/`lid`:
    the session's own JIDs."""
    mine = {_user(me), _user(lid)} - {""}
    return bool(mine) and any(
        _user(getattr(j, "User", "") or "") in mine
        for j in (getattr(meta, "callCreator", None), getattr(meta, "callCreatorAlt", None))
        if j is not None)


def _user(text) -> str:
    return str(text or "").split("@")[0].split(":")[0]


def offer_event(e, now) -> dict:
    """neonize CallOffer -> the `data` of `incomingcall` (and of `callstate`)."""
    meta = e.basicCallMeta
    group = msgmap.jid_wpp(attribute(e.data, "group-jid"))
    return {
        "event": "offer", "state": "INCOMING_RING",
        "peerJid": caller(meta), "id": meta.callID,
        "isVideo": has_tag(e.data, "video"),
        "isGroup": bool(group), "groupJid": group,
        # a group call filed under the caller's chat (no group-jid) is still
        # one people can join later
        "isMultiparty": has_tag(e.data, "group_info"),
        "timestamp": msgmap.seconds(meta.timestamp), "observedAt": int(now),
        # an offer that stayed queued while the app was away: the client ignores it
        "offerReceivedWhileOffline": bool(attribute(e.data, "offline")),
    }


def lobby_group(lobby) -> str:
    """The group the lobby answer names ('' if it names none): an invitation to
    a group call can come without `group-jid`, and then the call looked like a
    private call from its creator."""
    group = msgmap.jid_wpp(str((lobby or {}).get("groupJid") or ""))
    return group if group.endswith("@g.us") else ""


def resolve_multiparty_group(s, media, data, creator):
    """Asks the server which group an invitation without `group-jid` belongs to
    and tells everything that remembers the call (the ongoing calls of the
    group's chat, its later states, its end). Blocks on the network: run it on
    its own thread."""
    try:
        group = lobby_group(media.lobby(data["id"], ongoing_calls.device_jid(creator)))
    except Exception as e:
        log.info("multiparty call: lobby not answered (%s)", type(e).__name__)
        return ""
    if not group:
        log.info("multiparty call: the lobby named no group")
        return ""
    if not s.ringing_calls.set_group(data["id"], group):
        return ""                       # it ended while the lobby answered
    media.set_call_group(data["id"], group)
    ongoing_calls.known(media).remember(
        data["id"], ongoing_calls.device_jid(creator), group, data.get("isVideo"))
    log.info("multiparty call: the lobby named its group")
    # The client rang it as the caller's private call: this renames that ring
    # (main_window/call_late_group.py), and only a ring still on screen.
    s.emit("incomingcall", {"session": s.name, "data": {
        **data, "event": "group_named", "groupJid": group, "isGroup": True}})
    return group


def own_device_offer(s, data, creator):
    """The invite to a call this account started on another device
    (`from_this_account`): nothing rings, no timer refuses it, and the call
    stays one the user can join from here (Calls tab)."""
    log.info("call from another device of this account: not ringing here (multiparty=%s)",
             data["isMultiparty"])
    media = getattr(s, "call_media", None)
    if media is None:
        return
    media.elsewhere(data["id"])
    ongoing_calls.remember_offer(media, data["id"], creator, data)


def ring_left(offer_ts, now, limit=RING_LIMIT) -> float:
    """Seconds until an unanswered incoming call is surely over (0 when it
    already is). A missing offer time counts from now."""
    started = offer_ts if offer_ts and offer_ts <= now else now
    return max(0.0, started + limit - now)


def is_live_signal(server_ts, now) -> bool:
    """Whether a stanza of this server time is about a call that can still be ringing,
    and not one replayed later. One that seems to come from the future only says that
    the clock here is behind."""
    return server_ts > 0 and now - server_ts < RING_LIMIT


def drop_if_unanswered(media, call_id, pending=None, ring=None) -> bool:
    """Stops ringing `call_id` when it still rings unanswered; True when it did.
    Only here: nothing is sent to WhatsApp. The notice that the phone answered
    can be lost or late, and a refusal would then take the phone out of a call
    that is going on. `ring` (Pending.ring_of) is the only one to stop: the call may
    have been offered again since, and that ring has its own limit."""
    if ring is not None and pending.ring_of(call_id) is not ring:
        return False
    if media is None or not media.ring_over(call_id):
        return False
    if pending is not None:
        pending.over(call_id)
    log.info("call not answered and over: no longer ringing here")
    return True


def with_offer(data, offer) -> dict:
    """The end of a call completed with what its offer said: <terminate> has
    no group-jid nor <video>, so a group call's end used to look like the
    caller's private call (its call record landed in the caller's chat as a
    missed private call)."""
    if not offer:
        return data
    group = data["groupJid"] or offer.get("groupJid") or ""
    return {**data, "groupJid": group, "isGroup": bool(group),
            "isVideo": bool(data["isVideo"] or offer.get("isVideo"))}


def with_placed_group(data, placed) -> dict:
    """The end of a group call placed from here, completed with what the
    placement knew. WhatsApp's <terminate> names neither the group nor that the
    call was ours, and its creator is whichever member ended it, so the end
    looked like a private call from that member: the client never matched it
    to the call it was making and the call record landed in that member's
    chat. `placed` is CallMedia.placed_group."""
    if not placed or not placed.get("groupJid"):
        return data
    group = placed["groupJid"]
    return {**data, "peerJid": group, "groupJid": group, "isGroup": True, "outgoing": True,
            "isVideo": bool(data["isVideo"] or placed.get("isVideo"))}


def with_own_call(data, mine, placed_peer):
    """The end of a call this account placed, told as one: outgoing, with the
    person called as its peer. WhatsApp's <terminate> names the call's creator,
    which for a call placed here (or from another device of this account) is
    this account itself. Told as a received call, the client wrote the call
    over its own peer and the record landed in the user's own chat, "as if
    they had called themselves" (reported 2026-11-09). `mine` holds this
    account's JIDs (number and LID, WPPConnect format); `placed_peer` is
    CallMedia.placed_peer for the call ("" when not placed here: then no peer
    at all, never this account)."""
    if data.get("isGroup") or data.get("outgoing") or data.get("peerJid") not in mine:
        return data
    return {**data, "outgoing": True, "peerJid": msgmap.jid_wpp(placed_peer) if placed_peer else ""}


def ended_offer_reason(e) -> str:
    """Why the call of an offer is already over, or "" for an offer that rings.
    WhatsApp tells a device that the call was answered or declined on another
    one with a notice shaped like an offer (`is_call_ended="1"`,
    `terminate_reason="accepted_elsewhere"`). It is the end of that call, never
    one to ring."""
    return (attribute(e.data, "terminate_reason")
            or ("ended" if attribute(e.data, "is_call_ended") == "1" else ""))


def end_event(e, now, reason=None) -> dict:
    """neonize CallTerminate (or an ended offer, with its `reason`) -> the `data`
    of `incomingcall` and `callstate`."""
    meta = e.basicCallMeta
    reason = e.reason if reason is None else reason
    event, state = end_state(reason)
    why = end_reason(reason)
    group = msgmap.jid_wpp(attribute(e.data, "group-jid"))
    return {
        "event": event, "state": state,
        "peerJid": caller(meta), "id": meta.callID,
        "isVideo": has_tag(e.data, "video"),
        "isGroup": bool(group), "groupJid": group,
        "outgoing": False,
        "timestamp": msgmap.seconds(meta.timestamp), "observedAt": int(now),
        **({"endReason": why} if why else {}),
    }


def refine_end(data, accepted) -> dict:
    """An end with no reason ("ENDED") of a call that SOMEONE ANSWERED before is a
    call answered on another device (the phone): it is not the call the author
    canceled, and the client counts that one as missed. `accepted` is what
    `Pending` kept from the CallAccept: (server instant, local instant) or None.
    Returns `data` with the state and the duration (seconds of the call) fixed;
    any other end, including the one that brings a reason, stays as it came."""
    if data["state"] != "ENDED" or not accepted:
        return data
    return {**data, "state": "HANDLED_REMOTELY",
            "callDuration": call_duration(accepted, data["timestamp"], data["observedAt"])}


def call_duration(accepted, server_ended, local_ended) -> int:
    """Seconds between the CallAccept and the CallTerminate: by the server's
    instants when both exist (the clock here may be wrong), otherwise by the
    local ones. Never negative."""
    server, local = accepted
    if server and server_ended:
        return max(0, int(server_ended) - int(server))
    return max(0, int(local_ended) - int(local))


def call_chat(db, meta, group) -> str:
    """The key (whatsmeow format) of the chat where the call record goes: the
    group, or the peer. The peer may be stored by number or by LID; the form
    that already has a chat is used, and in its absence the number."""
    if group:
        return msgmap.jid_whatsmeow(group)
    forms = [msgmap.jid_whatsmeow(j) for j in (_jid_text(meta.callCreator),
                                               _jid_text(meta.callCreatorAlt)) if j]
    forms.sort(key=lambda j: j.endswith("@lid"))          # the number first
    for form in forms:
        if db.chat_exists(form):
            return form
    return forms[0] if forms else ""


def answered_outcome(data, answered):
    """(outcome, duration, video) of a received call this client answered
    (`answered`: CallMedia.answered_here), or None. The server sends us no
    CallAccept for our own answer, so without this the end of an answered call
    looked like the caller giving up ("Canceled", shown as missed). A call
    that turned into a video call is recorded as one."""
    if not answered or data["state"] not in ("ENDED", "HANDLED_REMOTELY"):
        return None
    duration = max(0, int(round(data["observedAt"] - answered["at"])))
    return "Completed", duration, bool(data["isVideo"] or answered.get("video"))


def finished_outcome(info):
    """(outcome, duration) of the call_log of a call that ended here, from
    call_media.finished_info, or None when the end says nothing the other layer
    (record_end, for a call that rang here) does not. A call that became active
    is "Completed" whoever placed it; one placed here and not answered is
    "Missed", "Rejected" or "Canceled" (I hung up first)."""
    active = info.get("activeAt")
    if active:
        return "Completed", max(0, int(round(info["endedAt"] - active)))
    if not info.get("outgoing"):
        return None
    return {"NOT_ANSWERED": ("Missed", 0), "REJECTED": ("Rejected", 0),
            "ENDED": ("Canceled", 0)}.get(info.get("state"))


def peer_chat(db, peer, phone_of_lid):
    """The key (whatsmeow format) of the chat of a call's peer: the form that
    already has a chat (number or LID), else the number."""
    peer = peer.split(":")[0] + "@" + peer.partition("@")[2] if ":" in peer.split("@")[0] else peer
    forms = [msgmap.jid_whatsmeow(peer)]
    other = phone_of_lid(peer) if peer.endswith("@lid") and phone_of_lid else ""
    if other:
        forms.append(msgmap.jid_whatsmeow(other))
    forms.sort(key=lambda j: j.endswith("@lid"))          # the number first
    for form in forms:
        if db.chat_exists(form):
            return form
    return forms[0] if forms else ""


def record_finished(s, info, now):
    """The record of a call that ended here, for what WhatsApp Web would have
    written had it run the call: the calls this client placed, and the ones it
    answered and hung up itself. record_end writes the ones that rang; a call
    already stored (same id) is left as it is. False if nothing was recorded."""
    outcome = finished_outcome(info)
    if outcome is None or not info.get("id") or info.get("link"):
        # a call-link call has no chat to file it in (call_links.py)
        return False
    outcome, duration = outcome
    recorded = _file_finished(s, info, outcome, duration, now)
    # after the local record: the phone's call history (call_log_sync) waits
    # for WhatsApp's answer, the chat's record does not
    call_log_sync.publish(s, info, outcome, duration)
    return recorded


def _file_finished(s, info, outcome, duration, now):
    """record_finished's record in the chat: False if nothing was stored."""
    chat = msgmap.jid_whatsmeow(info["group"]) if info.get("group") else peer_chat(
        s.db, info.get("peer") or "", getattr(s, "_phone_of_lid", None))
    if not chat or chat.endswith("@broadcast"):
        return False
    outgoing = bool(info.get("outgoing"))
    mine = {msgmap.jid_wpp(getattr(s, "me", "") or ""), msgmap.jid_wpp(getattr(s, "lid", "") or "")} - {""}
    peer = info.get("peer", "")
    if outgoing:
        creator = msgmap.jid_wpp(getattr(s, "me", "") or "")
    elif msgmap.jid_wpp(peer) in mine:
        return False                    # a call of this account from another device
    else:
        # a group call joined here names the group as its peer, not who started it
        creator = "" if peer == info.get("group") else peer
    w = system_messages.call_record(
        call_id=info["id"], chat_w=msgmap.jid_wpp(chat), creator_w=creator,
        outcome=outcome, video=info.get("video"), ts=int(info["endedAt"] - duration),
        duration=duration, from_me=outgoing, participants=info.get("participants") or ())
    return system_messages.store_and_emit(s, chat, w, now)


def group_unknown(offer, data) -> bool:
    """A multiparty call (its offer carried <group_info>) whose group was never
    named, neither by the offer nor by the lobby: it can be a call of any group
    the caller shares with this account, and filed in the caller's chat it reads
    as a private call. Reported 2026-12-01: a developers' group call, replayed
    after the app had been closed, showed up in a private chat. `offer` is
    Pending.offer_of, `data` the end of the call."""
    return bool(offer and offer.get("isMultiparty") and not data.get("groupJid"))


def record_end(s, e, data, was_ringing, now, answered=None, offer=None):
    """The end of a received call becomes the `call_log` record in the chat (what
    WhatsApp Web shows as "Missed voice call"). `data` is the `end_event`;
    `was_ringing` says whether the offer was still ringing here; `answered` is
    CallMedia.answered_here for the call. Does not record the call I made
    myself (from another device): it cannot be known who it was with just
    from the event. False if nothing was recorded."""
    if data.get("outgoing"):
        return False                    # the client records the calls it placed
    if group_unknown(offer, data):
        log.info("multiparty call without a known group: no call record in the caller's chat")
        return False
    if answered and answered.get("link"):
        return False                    # a call link's call has no chat (call_links.py)
    here = answered_outcome(data, answered)
    if here is not None:
        outcome, duration, video = here
        data = {**data, "callDuration": duration, "isVideo": video}
    else:
        outcome = system_messages.call_outcome(data["state"], was_ringing)
    creator = data["peerJid"]
    mine = {msgmap.jid_wpp(getattr(s, "me", "")), msgmap.jid_wpp(getattr(s, "lid", ""))} - {""}
    if outcome is None or not data["id"] or not creator or creator in mine:
        return False
    chat = call_chat(s.db, e.basicCallMeta, data["groupJid"])
    if not chat:
        return False
    media = getattr(s, "call_media", None)
    w = system_messages.call_record(
        call_id=data["id"], chat_w=msgmap.jid_wpp(chat), creator_w=creator,
        outcome=outcome, video=data["isVideo"],
        ts=data["timestamp"] or int(now), duration=data.get("callDuration", 0),
        participants=media.participants_of(data["id"]) if media is not None else ())
    return system_messages.store_and_emit(s, chat, w, now)


class Pending:
    """Calls that are ringing: id -> the JID of whoever called, EXACTLY as it came
    in the offer (RejectCall requires that). The event thread, the timers and the
    HTTP routes all use it: every access holds the lock."""

    def __init__(self):
        self._rings = {}
        self._accepted = {}
        self._offers = {}       # id -> ({"groupJid", "isVideo", "isMultiparty"}, when)
        self._remote_busy = {}
        self._ended = {}        # id -> its offer or None, the oldest first
        self._lock = threading.RLock()

    def remember_remote_call(self, call_id, now, lifetime=REMOTE_BUSY_TTL):
        """A live signal from another device using this account. The CallAccept
        of a call answered on the phone can come after its CallTerminate
        ("accepted elsewhere"): that call is over here, no end will follow, and
        it must not keep the next calls from ringing."""
        with self._lock:
            if call_id in self._ended:
                return
            self._remote_busy[call_id] = max(self._remote_busy.get(call_id, 0), now + lifetime)

    def is_busy_elsewhere(self, call_id, now):
        with self._lock:
            self._remote_busy = {key: until for key, until in self._remote_busy.items()
                                 if until > now}
            return any(key != call_id for key in self._remote_busy)

    def over(self, call_id):
        """`call_id` no longer rings here, whatever happens to it elsewhere."""
        with self._lock:
            self._remote_busy.pop(call_id, None)
            told_before = self._ended.pop(call_id, None)
            self._ended[call_id] = self.offer_of(call_id) or told_before
            while len(self._ended) > ENDED_KEPT:
                self._ended.pop(next(iter(self._ended)))

    def ended_offer(self, call_id):
        """What the offer of a call that is over said (as offer_of), or None. WhatsApp can
        tell an end twice, and the second must not take a group call for the caller's
        private one (group_unknown)."""
        with self._lock:
            return self._ended.get(call_id)

    def accept(self, call_id, server_ts, now):
        """The CallAccept: someone answered on another device. Our own answer
        brings none (CallMedia.answered_here says that one)."""
        with self._lock:
            self._accepted = {i: t for i, t in self._accepted.items()
                              if now - t[1] < RING_TTL}
            self._accepted[call_id] = (server_ts, now)

    def accepted(self, call_id):
        """(server instant, local instant) of the CallAccept, or None."""
        with self._lock:
            return self._accepted.get(call_id)

    def remember(self, call_id, creator, now, offer=None):
        with self._lock:
            self._rings = {i: t for i, t in self._rings.items()
                           if now - t[1] < RING_TTL}
            self._rings[call_id] = (creator, now)
            if call_id in self._ended:          # offered again: it rings again, and the
                self._ended.pop(call_id)        # answer to its first ring says nothing
                self._accepted.pop(call_id, None)
            if offer:
                self._offers = {i: t for i, t in self._offers.items() if now - t[1] < OFFER_TTL}
                self._offers[call_id] = ({"groupJid": offer.get("groupJid") or "",
                                          "isVideo": bool(offer.get("isVideo")),
                                          "isMultiparty": bool(offer.get("isMultiparty"))}, now)

    def set_group(self, call_id, group):
        """The group of a call whose offer did not name it."""
        with self._lock:
            found = self._offers.get(call_id)
            if not found:
                return False                # the call is over: nothing to update
            self._offers[call_id] = ({**found[0], "groupJid": group}, found[1])
            return True

    def offer_of(self, call_id):
        """{"groupJid", "isVideo", "isMultiparty"} of the call's offer, or None."""
        with self._lock:
            found = self._offers.get(call_id)
        return found[0] if found else None

    def forget(self, call_id):
        """The call is over. Its CallAccept is kept (`accept` drops the old ones): the
        call layer tells this same end from another thread, and has to say the same."""
        with self._lock:
            self.over(call_id)
            self._rings.pop(call_id, None)
            self._offers.pop(call_id, None)

    def ring_of(self, call_id):
        """What stands for this very ring of `call_id`, or None: another one after
        the call was offered again."""
        with self._lock:
            return self._rings.get(call_id)

    def creator_of(self, call_id):
        found = self.ring_of(call_id)
        return found[0] if found else None

    def to_refuse(self, body) -> list:
        """The ids to refuse for the `call/reject` body: the requested `callId`, or
        (empty body, the app only knows a call is ringing) all that ring. Empty
        list if the request matches none."""
        requested = str((body or {}).get("callId") or "")
        with self._lock:
            if requested:
                return [requested] if requested in self._rings else []
            return [i for i in self._rings if i not in self._ended]


def refusal_response(ids) -> dict:
    """The `response` of `call/reject`: the client only reads `via` and `call.state`."""
    return {"via": "neonize", "call": {"state": "REJECTED"}, "rejected": len(ids)}


def register_events(cli, s):
    """Wires the call offer and end of the neonize client `cli` to the session `s`
    (needs `s.name` and `s.emit`). Called on neonize's thread."""
    import neonize.events as nev

    s.ringing_calls = Pending()
    call_media = getattr(s, "call_media", None)
    if call_media is not None:
        call_media.answered_elsewhere = lambda call_id: s.ringing_calls.accepted(call_id) is not None

    def notify(data):
        # incomingcall opens/closes the alert; callstate follows the call in progress
        # (WPPConnect emits both for each change, see createSessionUtil.ts)
        s.emit("incomingcall", {"session": s.name, "data": data})
        s.emit("callstate", {"session": s.name, "data": data})

    @cli.event(nev.CallOfferEv)
    def _offer(c, e):
        call_trace.trace("CallOffer", e)
        try:
            now = time.time()
            data = offer_event(e, now)
            call_id = data["id"]
            if not call_id:
                return
            media = getattr(s, "call_media", None)
            over = ended_offer_reason(e)
            if over:
                ringing = end_ring(e, call_id, over)
                log.info("notice of a call that is over (ringing here=%s)", ringing)
                if not ringing and not (media is not None and media.answered_here(call_id)):
                    # left to the phone: its CallAccept must not keep the next calls quiet
                    s.ringing_calls.over(call_id)
                return
            local_call = media.live_call() if media is not None else ""
            recent = (not data["offerReceivedWhileOffline"]
                      and is_live_signal(data["timestamp"], now))
            if from_this_account(e.basicCallMeta, getattr(s, "me", ""), getattr(s, "lid", "")):
                if local_call != call_id and recent:
                    s.ringing_calls.remember_remote_call(call_id, now, RING_LIMIT)
                own_device_offer(s, data, e.basicCallMeta.callCreator)
                return
            # During a call held here it is offered all the same: the client lets it
            # wait (client/main_window/call_waiting.py).
            if not local_call and s.ringing_calls.is_busy_elsewhere(call_id, now):
                # Leave the offer on the phone.
                log.info("call received during a call on another device: not ringing here")
                if media is not None:
                    media.elsewhere(call_id)
                return
            s.ringing_calls.remember(call_id, e.basicCallMeta.callCreator, now, data)
            if media is not None:
                media.remember_offer(
                    data, ongoing_calls.device_jid(e.basicCallMeta.callCreator))
                ongoing_calls.remember_offer(media, data["id"], e.basicCallMeta.callCreator, data)
            log.info("call received (video=%s group=%s multiparty=%s)",
                     data["isVideo"], data["isGroup"], data["isMultiparty"])
            notify(data)
            if media is not None and data["isMultiparty"] and not data["groupJid"]:
                threading.Thread(target=resolve_multiparty_group,
                                 args=(s, media, data, e.basicCallMeta.callCreator),
                                 daemon=True, name="call-group").start()
            if media is not None:
                timer = threading.Timer(ring_left(data["timestamp"], time.time()),
                                        drop_if_unanswered,
                                        (media, data["id"], s.ringing_calls,
                                         s.ringing_calls.ring_of(data["id"])))
                timer.daemon = True
                timer.start()
        except Exception:
            log.exception("call offer")

    @cli.event(nev.CallAcceptEv)
    def _answered(c, e):
        call_trace.trace("CallAccept", e)
        try:
            meta = e.basicCallMeta
            call_id = meta.callID
            if not call_id:
                return
            now = time.time()
            timestamp = msgmap.seconds(meta.timestamp)
            s.ringing_calls.accept(call_id, timestamp, now)
            media = getattr(s, "call_media", None)
            if media is not None and (media.live_call() == call_id or media.answered_here(call_id)):
                return
            sender = _user(getattr(getattr(meta, "from", None), "User", ""))
            me, lid = getattr(s, "me", ""), getattr(s, "lid", "")
            own_users = {_user(me), _user(lid)} - {""}
            if sender in own_users or from_this_account(meta, me, lid):
                if is_live_signal(timestamp, now):
                    s.ringing_calls.remember_remote_call(call_id, now)
                    ring = s.ringing_calls.ring_of(call_id)
                    if ring is not None:
                        timer = threading.Timer(ACCEPT_SETTLE, end_ring,
                                                (e, call_id, "accepted_elsewhere", ring))
                        timer.daemon = True
                        timer.start()
        except Exception:
            log.exception("call answered")

    def end_ring(e, call_id, reason, ring=None):
        """Ends the ring of `call_id` here, over for `reason` on another device; False
        when it does not ring or was answered here. `ring` (Pending.ring_of) is the only
        one to end, for a timer that can find the call offered again."""
        media = getattr(s, "call_media", None)
        now_ringing = s.ringing_calls.ring_of(call_id)
        # not live_call: the media of a call can start while it still rings
        if (now_ringing is None or (ring is not None and now_ringing is not ring)
                or (media is not None and media.answered_here(call_id))):
            return False
        if media is not None and not media.ring_over(call_id, reason) and media.knows(call_id):
            return False            # it was being answered here: ring_over waited for that
        finish(e, reason)
        return True

    @cli.event(nev.CallTerminateEv)
    def _end(c, e):
        call_trace.trace("CallTerminate", e)
        finish(e)

    def finish(e, reason=None):
        """The end of a call: a CallTerminate, or an ended offer with its `reason`."""
        try:
            data = end_event(e, time.time(), reason)
            offer = s.ringing_calls.offer_of(data["id"]) or s.ringing_calls.ended_offer(data["id"])
            data = with_offer(data, offer)
            placed_media = getattr(s, "call_media", None)
            mine = {msgmap.jid_wpp(getattr(s, "me", "") or ""),
                    msgmap.jid_wpp(getattr(s, "lid", "") or "")} - {""}
            data = with_own_call(data, mine, placed_media.placed_peer(data["id"])
                                 if placed_media is not None else "")
            if not data["outgoing"]:
                # "answered on another device" is about a call received here;
                # the CallAccept of a call placed here is the person answering
                data = refine_end(data, s.ringing_calls.accepted(data["id"]))
            if placed_media is not None:
                data = with_placed_group(data, placed_media.placed_group(data["id"]))
            was_ringing = s.ringing_calls.creator_of(data["id"]) is not None
            s.ringing_calls.forget(data["id"])
            media = getattr(s, "call_media", None)
            answered = media.answered_here(data["id"]) if media is not None else None
            log.info("call ended (%s%s)", data["state"], ", answered here" if answered else "")
            notify(data)
        except Exception:
            log.exception("call end")
            return
        try:
            record_end(s, e, data, was_ringing, time.time(), answered, offer)
        except Exception:
            log.exception("call record %s", redact(data["id"]))


def diagnostics(media, connected, ringing) -> dict:
    """The body of `call/diagnostics`: the call layer as the bridge sees it."""
    return {"engine": "neonize", "callLayer": media is not None, "connected": bool(connected),
            "voice": media is not None, "video": capabilities(media)["video"],
            "groupCalls": capabilities(media)["groupCalls"],
            "liveCall": bool(media is not None and media.live_call()),
            "ringing": int(ringing)}


def capabilities(media) -> dict:
    """What this session's calls can do (send-capabilities, diagnostics)."""
    links = getattr(media, "call_links_available", None)
    return {"video": media is not None and getattr(media, "video", None) is not None,
            "groupCalls": media is not None and bool(getattr(media, "group_calls", False)),
            "callLinks": callable(links) and bool(links())}


def register_routes(r, *, session, ok):
    """Wire the call routes to the aiohttp router `r`."""

    def error(message, status=500, reason=None):
        body = {"status": "error", "message": str(message)}
        if reason is not None:
            body["reasonCode"] = reason
        return web.json_response(body, status=status)

    async def reject(req):
        s = session(req)
        try:
            body = await req.json()
        except Exception:
            body = {}
        if not connected(s):
            return error("Disconnected", 400)
        ringing = getattr(s, "ringing_calls", None)
        ids = ringing.to_refuse(body) if ringing is not None else []
        if not ids:
            return error("call not found", 404)
        loop = asyncio.get_running_loop()
        media = getattr(s, "call_media", None)
        try:
            for call_id in ids:
                # the call layer holds the call too: its Reject also ends its own record
                if media is not None and media.knows(call_id):
                    await loop.run_in_executor(None, media.hangup, call_id)
                else:
                    await loop.run_in_executor(
                        None, s.client.reject_call, ringing.creator_of(call_id), call_id)
                ringing.forget(call_id)
        except Exception as e:
            log.exception("reject call")
            return error(e)
        return ok(status="success", response=refusal_response(ids))

    def media_route(action, needs_connection=True):
        """A call/* route that needs the session's call layer."""
        async def route(req):
            s = session(req)
            body = await body_of(req)
            media = getattr(s, "call_media", None)
            if media is None:
                return error(NO_MEDIA_REASON, 501)
            if needs_connection and not connected(s):
                return error("Disconnected", 400)
            return await action(media, body)
        return route

    async def placed(place, *args):
        try:
            call_id = await in_thread(place, *args)
        except ValueError as e:
            return error(e, 400)
        except Exception as e:
            # the text can carry the number: only its kind goes to the log and back
            log.warning("call not placed: %s", type(e).__name__)
            status, reason = placement_failure(e)
            return error("the call could not be placed", status, reason)
        state = place.__self__.status(call_id)["state"]
        return ok(status="success", response={"id": call_id, "via": "neonize",
                                              "call": {"state": state}})

    async def offer(media, body):
        video = body.get("isVideo") is True
        if video and not capabilities(media)["video"]:
            return error(NO_VIDEO_REASON, 501)
        return await placed(media.dial, str(body.get("to") or ""), video)

    async def group_offer(media, body):
        video = body.get("isVideo") is True
        if not capabilities(media)["groupCalls"]:
            return error(NO_GROUP_REASON, 501)
        if video and not capabilities(media)["video"]:
            return error(NO_VIDEO_REASON, 501)
        if not body.get("groupJid"):
            return error("Parameter groupJid is required!", 400)
        return await placed(media.group_dial, str(body["groupJid"]), video)

    async def upgrade_video(media, body):
        if not capabilities(media)["video"]:
            return error(NO_VIDEO_REASON, 501)
        try:
            done, already = await in_thread(media.upgrade_video, str(body.get("callId") or ""))
        except LookupError as e:
            return error(e, 409)
        if not done:
            return error("the call could not be upgraded to video")
        return ok(status="success", response={"handled": True, "via": "neonize",
                                              "alreadyVideo": already,
                                              "call": {"state": "ACTIVE", "isVideo": True}})

    async def accept(media, body):
        if not await in_thread(media.answer, str(body.get("callId") or "")):
            return error("call not found", 404)
        return ok(status="success", response={"via": "neonize", "call": {"state": "ACTIVE"}})

    async def end(media, body):
        # Also reachable while the socket is down (a network drop in the middle
        # of a call): ending is then local, never a "Disconnected" the user
        # cannot act on.
        try:
            ended = await in_thread(media.hangup, str(body.get("callId") or ""))
        except Exception:
            log.warning("call end failed locally", exc_info=True)
            ended = False
        return ok(status="success", response={"via": "neonize", "ended": bool(ended),
                                              "call": {"state": "ENDED"}})

    async def status(media, body):
        # Reachable while the socket is down too: the client asks whether the
        # call survived the drop (core/call_teardown.py).
        return ok(status="success", response=media.status(str(body.get("callId") or "")))

    async def mute(media, body):
        if type(body.get("muted")) is not bool:
            return error("Parameter muted is required!", 400)
        if not media.mute_available():
            return error(NO_MUTE_REASON, 501)
        try:
            told = await in_thread(media.set_muted, str(body.get("callId") or ""), body["muted"])
        except LookupError as e:
            return error(e, 409)
        return (ok(status="success", response={"muted": body["muted"]}) if told
                else error("the microphone state was not sent"))

    async def audio_transport(media, body):
        try:
            descriptor = await in_thread(media.open_audio_transport, body)
        except LookupError:
            return error("audio owner not connected", 409)
        except (ValueError, TypeError):
            return error("invalid audio owner", 400)
        except Exception:
            log.warning("native audio transport unavailable")
            return error("native audio unavailable", 503)
        if descriptor is None:
            return error("native audio unsupported", 501)
        return ok(status="success", response=descriptor)

    async def audio_enable(media, body):
        return ok(status="success", response={"enabled": True})

    async def call_diagnostics(req):
        s = session(req)
        ringing = getattr(s, "ringing_calls", None)
        count = len(ringing.to_refuse({})) if ringing is not None else 0
        return ok(status="success", response=diagnostics(
            getattr(s, "call_media", None), connected(s),
            count))

    r.add_get("/api/{tok}/call/diagnostics", call_diagnostics)
    r.add_post("/api/{tok}/call/reject", reject)
    r.add_post("/api/{tok}/reject-call", reject)
    for route, action in (("call/offer", offer), ("call/group/offer", group_offer),
                          ("call/upgrade-video", upgrade_video), ("call/accept", accept),
                          ("call/end", end), ("call/ensure-ended", end),
                          ("call/status", status), ("call/audio/enable", audio_enable),
                          ("call/mute", mute),
                          ("call/audio/transport", audio_transport)):
        r.add_post("/api/{tok}/" + route, media_route(
            action, needs_connection=action not in (end, status)))
