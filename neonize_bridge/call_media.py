"""Calls carried by the bridge: WinZapp's neonize build places, answers and
hangs up calls through meowcaller (neonize/calls.py,
neonize_patches/neonize/0003, 0005 and 0008), and the audio crosses here.
Voice and video calls, one-to-one or to a group; the video itself is
call_video.py (`video`, None without ffmpeg or on an older build, when video
stays refused).

The client talks to the bridge as it talks to WPPConnect (main_window/calls.py,
core/websocket_client.py):

- routes `call/offer` (`isVideo`), `call/group/offer` {groupJid, isVideo},
  `call/upgrade-video`, `call/accept`, `call/end`, `call/ensure-ended`,
  `call/status`, `call/audio/enable` (calls.py wires them here when a session
  has calls);
- a voice call the other side turns into a video call is accepted at once,
  as WhatsApp Web does (this side's camera stays off until the user turns it
  on), and its `callstate` then says `isVideo`;
- `callstate` events for the call's life (`ACTIVE` makes the client attach its
  audio and say "connected"; ENDED, REJECTED, NOT_ANSWERED, HANDLED_REMOTELY
  and FAILED end it). The offer of an incoming call still comes from
  whatsmeow's CallOfferEv (calls.py), which carries more than meowcaller's;
- audio: the client sends `call:audio:mic` (base64 PCM s16le mono 48 kHz,
  20 ms) and plays `call:audio:remote` (PCM with its `sampleRate`). meowcaller
  works at 16 kHz in 60 ms frames: the microphone is brought down to 16 kHz
  through a streaming anti-alias filter and regrouped here; the other side goes out at 16 kHz and the client
  resamples it.

The pure functions are at the top (tested in test_call_media.py); `CallMedia`
holds a session's calls and the threads that pump events and audio.
"""
import base64
import functools
import logging
import sys
import threading
import time
import uuid

import msgmap
import ongoing_calls
from call_audio_pcm import PCM48To16
from call_placement_state import PlacementReplacedError, PlacementStateError, placement_state
from call_audio_delivery import AudioDelivery, counters
from call_video import VIDEO_ACCEPT, VIDEO_REQUEST
from call_media_ingress import MediaIngress
from call_media_ownership import CallIngressMixin, hang_up_before_closing  # noqa: F401 (server.py)
from call_audio_native import CallNativeAudioMixin

log = logging.getLogger("bridge")

CLIENT_RATE = 48000          # what the client's microphone frames are
CALL_RATE = 16000            # what meowcaller carries
FRAME_BYTES = 1920           # one meowcaller frame: 960 samples, 60 ms

STATE_OF_PHASE = {1: "CALLING", 2: "RINGING", 3: "CONNECTING", 4: "ACTIVE"}
LIVE_STATES = ("CALLING", "RINGING", "CONNECTING", "ACTIVE")
# how many answered calls answered_here remembers
ANSWERED_KEPT = 50
# how many calls held elsewhere are remembered: the end of one can be lost
ELSEWHERE_KEPT = 200
# How long an outgoing one-to-one call rings before this side gives up. WhatsApp
# does not always end it for the caller (a callee whose phone is off keeps the
# offer queued for minutes and no <terminate> ever arrives), and WhatsApp Web
# ends the call itself, so the window would otherwise ring until hung up.
OUTGOING_RING_LIMIT = 60
# How long a call placed here is remembered after its placement (its end can come later).
PLACED_GROUP_KEEP = 6 * 3600


class FrameAssembler:
    """Regroups 48 kHz capture into 60 ms frames at the selected PCM rate."""

    def __init__(self, sample_rate=CALL_RATE, *, native_resample=None):
        if sample_rate not in (16000, 48000):
            raise ValueError("unsupported call PCM rate")
        self.sample_rate = sample_rate
        self.frame_bytes = sample_rate * 60 // 1000 * 2
        self._pending = b""
        self._resampler = PCM48To16(native_resample)

    def push(self, pcm48: bytes) -> list:
        pcm16 = self._resampler.push(pcm48) if self.sample_rate == CALL_RATE else pcm48
        self._pending += pcm16
        frames = []
        while len(self._pending) >= self.frame_bytes:
            frames.append(self._pending[:self.frame_bytes])
            self._pending = self._pending[self.frame_bytes:]
        return frames

    def clear(self):
        self._pending = b""
        self._resampler.clear()


def end_state(reason) -> tuple:
    """meowcaller's end reason -> (event, state) of `callstate`."""
    text = str(reason or "").lower()
    if text.startswith("server:") or text == "offer_failed":
        return "ended", "FAILED"
    # no relay brought any media; the media could not start or broke off; the relay
    # went quiet; a call link's waiting room out of the server's reach
    if text in ("relay_no_media", "media_failed", "relay_silent", "waiting_room_heartbeat_failed"):
        return "ended", "FAILED"
    if "timeout" in text:
        return "timeout", "NOT_ANSWERED"
    if "reject" in text or text == "busy":
        return "ended", "REJECTED"
    if "accept" in text:            # accepted_elsewhere: answered on another device
        return "ended", "HANDLED_REMOTELY"
    return "ended", "ENDED"


def end_reason(reason) -> str:
    """What `endReason` of the last `callstate` says when the state alone would
    mislead: "busy" is a call the person did not decline (meowcaller 0076)."""
    return "busy" if str(reason or "").lower() == "busy" else ""


def dial_target(to: str, phone_of_lid=None) -> str:
    """What CallDial takes: the number's digits, or a LID address when no number
    is known for it. ValueError for what cannot be called (a group, a channel)."""
    jid = msgmap.jid_whatsmeow(str(to or "").strip())
    user, _, server = jid.partition("@")
    user = user.split(":")[0]
    if server == "lid" and phone_of_lid is not None:
        number = phone_of_lid(f"{user}@lid")
        if number:
            return number.split("@")[0].split(":")[0]
        return f"{user}@lid"
    if server in ("s.whatsapp.net", "") and user.isdigit():
        return user
    raise ValueError("only a person can be called")


def layer_error():
    """What neonize.calls raises once a client has no call layer (stopped)."""
    try:
        from neonize.calls import CallError
    except ImportError:             # a build without the layer never gets this far
        return LookupError
    return CallError


def state_event(call, *, state, event="state", now=None) -> dict:
    """The `data` of `callstate` for one of our calls (`call`: a dict with
    id, peer, outgoing, and video and group when it has them)."""
    group = call.get("group") or ""
    epoch = call.setdefault("media_epoch", uuid.uuid4().hex)
    return {"id": call["id"], "peerJid": call["peer"], "state": state, "event": event,
            "mediaEpoch": epoch,
            "outgoing": call["outgoing"], "isVideo": bool(call.get("video")),
            # a call-link call is a group call with no group and no peer
            "isGroup": bool(group) or bool(call.get("link")), "groupJid": group,
            "isCallLink": bool(call.get("link")),
            "observedAt": int(now if now is not None else time.time())}


def finished_info(call, state, now, participants=()) -> dict:
    """What the session needs to write the record of a call that ended: who and
    which way it went, the state it ended in, and when it became active (the
    answer), so its duration is known, and when a call placed here was placed
    (the start the phone's call history shows). `participants` are the people
    its group roster ever listed (CallMedia.participants_of): a one-to-one call
    that became a group call is named after them, as on the phone."""
    return {"id": call["id"], "peer": call.get("peer", ""), "outgoing": bool(call.get("outgoing")),
            "video": bool(call.get("video")), "group": call.get("group") or "",
            "state": state, "activeAt": call.get("active_at"), "endedAt": now,
            "placedAt": call.get("placed_at"), "participants": list(participants or ()),
            "link": bool(call.get("link"))}


def roster_people(participants, known=()) -> list:
    """`known` plus every person on a roster ([{jid, pn, state}]) it did not
    have yet, in the order they appeared: everyone who was on the call's list,
    whatever their state, as WhatsApp's own record keeps them."""
    out = list(known or ())
    for p in participants or ():
        if not isinstance(p, dict):
            continue
        jid = ongoing_calls.person_jid(p)
        if jid and jid not in out:
            out.append(jid)
    return out


def roster_connected(participants, mine) -> tuple:
    """The people other than this account connected to a group call, from
    its roster, in the form call/participants answers (a person's number
    where the roster has it, the LID otherwise), sorted."""
    rows = ongoing_calls.connected_rows(participants, mine, lambda jid, lid: "")
    return tuple(sorted(row["jid"] for row in rows if not row["isSelf"]))


def roster_states(participants) -> tuple:
    """Everyone on a group call's roster with their state, sorted: what has to
    change for the participants window to be refreshed (someone who declines
    or stops ringing changes no connected list, yet changes the window)."""
    return tuple(sorted((str(p.get("jid") or ""), str(p.get("state") or ""))
                        for p in participants or () if isinstance(p, dict)))


def remote_members_connected(participants, mine) -> int:
    """How many people other than this account are connected to a group call,
    from the roster's participants ([{jid, pn, state}]). `mine` are the
    account's own users (number and LID digits)."""
    rows = ongoing_calls.connected_rows(participants, mine, lambda jid, lid: "")
    return sum(1 for row in rows if not row["isSelf"])


def group_target(group_jid) -> str:
    """The group's address as CallGroupDial takes it; ValueError when it is
    not a group."""
    jid = msgmap.jid_whatsmeow(str(group_jid or "").strip())
    user, _, server = jid.partition("@")
    if server != "g.us" or not user.replace("-", "").isdigit():
        raise ValueError("groupJid is not a group")
    return jid


def _serialized(method):
    """Fence lifecycle, PCM writes and emissions across native blocking reads.

    The model mutex stays short-lived; this reentrant gate also orders callbacks
    outside it. Native event callbacks enqueue JSON, never wait for this gate.
    """
    @functools.wraps(method)
    def run(self, *args, **kwargs):
        with self._lifecycle:
            return method(self, *args, **kwargs)
    return run


class CallMedia(CallIngressMixin, CallNativeAudioMixin):
    """The calls of one session. `calls` is a neonize.calls.Calls (or a fake);
    `emit(event, data)` sends to the session's clients."""

    def __init__(self, name, calls, emit, phone_of_lid=None, video=None, group_calls=False):
        self.name, self.calls, self.emit = name, calls, emit
        self.phone_of_lid = phone_of_lid
        self.video = video                # call_video.CallVideo, or None
        self.group_calls = group_calls
        self._lock = threading.Lock()
        self._lifecycle = threading.RLock()
        self._calls = {}              # id -> {"id", "peer", "outgoing", "state"}
        # id -> {"at": when this client answered, "video": whether it had
        # video}: outlives the call, so its call_log says it was answered
        # (calls.record_end) whatever order the end reaches the two layers
        self._answered = {}
        self._mic = FrameAssembler()
        self._mic_lock = threading.Lock()
        self._mic_owner = None
        self._running = False
        self._dropped_frames = 0
        self._audio_readers = {}       # call id -> (unique claim, call record)
        self.ring_limit = OUTGOING_RING_LIMIT
        self._ring_timers = {}         # call id -> the timer that ends an unanswered dial
        self._unowned_audio = AudioDelivery()
        self._ingress = MediaIngress()
        self._closed = False
        self._ingress_owner = None
        # the account's own users (number and LID digits), set by the session
        # once it knows them: a roster lists this account too
        self.own_users = lambda: set()
        # call id -> the connected people last reported (report_rosters)
        self._reported_rosters = {}
        # call id -> everyone a group roster of the call ever listed: outlives
        # the call, so its call_log names them (calls.record_end and
        # record_finished) whatever order the end reaches the two layers
        self._participants = {}
        # called with the facts of each call that ended (finished_info), for
        # the session to write its call_log: WhatsApp Web writes no record of
        # a call this engine placed or hung up itself. It may return the thread
        # that writes it, which a closing session waits for (hang_up_ours)
        self.on_finished = lambda info: None
        # whether another device of the account answered a call that rings here;
        # the session wires it to what CallAccept told (calls.Pending)
        self.answered_elsewhere = lambda call_id: False
        # id -> {"groupJid", "isVideo", "at"} of the group calls placed here,
        # for the end event the native layer sends without the group
        self._placed_groups = {}
        # ids of calls another device of this account holds (calls.own_device_offer):
        # never a ring here, so never what a hangup without an id refuses
        # (id -> None, the oldest first)
        self._elsewhere = {}

    # ---------------------------------------------------------------- state
    def elsewhere(self, call_id):
        """`call_id` belongs to another device of this account: forget its ring
        (meowcaller's offer event may already have recorded one) and ignore
        the ones that come later."""
        with self._lock:
            self._elsewhere.pop(call_id, None)
            self._elsewhere[call_id] = None
            while len(self._elsewhere) > ELSEWHERE_KEPT:
                self._elsewhere.pop(next(iter(self._elsewhere)))
            call = self._calls.get(call_id)
            if call is not None and call["state"] == "INCOMING_RING":
                self._calls.pop(call_id, None)
                self._publish_ingress_owner_locked()

    def _known(self, call_id):
        with self._lock:
            return dict(self._calls[call_id]) if call_id in self._calls else None

    @_serialized
    def _set_state(self, call_id, state, event="state", expected=None):
        """Records the call's state and tells the client, once per change."""
        with self._lock:
            call = self._calls.get(call_id)
            if call is None or (expected is not None and call is not expected) or call["state"] == state:
                return False
            call["state"] = state
            if state == "ACTIVE":
                call.setdefault("active_at", time.time())
            data = state_event(call, state=state, event=event)
            self._publish_ingress_owner_locked()
        self.emit("callstate", {"session": self.name, "data": data})
        return True

    @_serialized
    def remember_offer(self, data, creator=""):
        """calls.py hands over each incoming offer (whatsmeow's view of it: the
        peer by number), so this call's later states carry the same peer.
        `creator`: the creator's device JID (ongoing_calls.device_jid), which
        the lobby query of a call that becomes a group call names.

        The native "incoming" event usually files the call a moment before
        this offer, without a creator: what it left out is filled in here, or
        a one-to-one call that became a group call could not be joined again
        after leaving it (_remember_promoted needs the creator; seen live
        2026-12-04)."""
        with self._lock:
            call = self._calls.setdefault(data["id"], {
                "id": data["id"], "peer": data.get("peerJid", ""), "outgoing": False,
                "state": "INCOMING_RING", "video": bool(data.get("isVideo")),
                "group": data.get("groupJid") or "", "creator": creator or ""})
            if creator and not call.get("creator"):
                call["creator"] = creator
            if data.get("groupJid") and not call.get("group"):
                call["group"] = data["groupJid"]

    def set_call_group(self, call_id, group):
        """A multiparty call that came without its group learned it (the lobby
        names it): later states and the end carry the group. False if the call
        is gone."""
        with self._lock:
            call = self._calls.get(call_id)
            if call is None:
                return False
            call["group"] = group
            return True

    def live_call(self):
        """The id of the call whose audio flows (the newest live one)."""
        with self._lock:
            live = [c for c in self._calls.values() if c["state"] in LIVE_STATES]
        return live[-1]["id"] if live else ""

    # ---------------------------------------------------------------- events
    @_serialized
    def handle(self, ev):
        """One event of the call layer."""
        if self._closed:
            return
        kind, call_id = ev.get("ev"), str(ev.get("call") or "")
        if not call_id:
            return
        generation = ev.get("generation")
        if generation is not None and kind != "incoming":
            with self._lock:
                current = self._calls.get(call_id)
            if current is not None:
                expected = current.get("native_generation")
                if expected is None:
                    self._format_for(current)
                    expected = current.get("native_generation")
                if expected is not None and generation != expected:
                    return
        if kind == "incoming":
            with self._lock:
                if call_id in self._elsewhere:
                    return
                previous = self._calls.get(call_id)
                if generation is not None and previous is not None and previous.get("native_generation") not in (None, generation):
                    self._calls.pop(call_id, None)
                    self._audio_readers.pop(call_id, None)
                    if self.video is not None:
                        self.video.end(call_id)
                call = self._calls.setdefault(call_id, {
                    "id": call_id, "peer": msgmap.jid_wpp(str(ev.get("peer") or "")),
                    "outgoing": False, "state": "INCOMING_RING", "group": ""})
                call["video"] = bool(call.get("video") or ev.get("video"))
                if generation is not None:
                    call["native_generation"] = generation
                self._publish_ingress_owner_locked()
            return
        if kind == "video":
            self._peer_video(call_id, ev)
            return
        if kind == "orientation":
            if self.video is not None:
                self.video.orientation(call_id, ev.get("orientation"))
            return
        if kind == "state":
            state = STATE_OF_PHASE.get(int(ev.get("phase") or 0))
            call = self._known(call_id)
            # an outgoing call is only ACTIVE once the other person answered
            # ("accepted"); meowcaller's Active can come with the relay alone
            # and a received one keeps ringing until it is answered: its media can
            # start before that, and any other state silences the client's alert
            if state and not (call and (
                    (state == "ACTIVE" and not call.get("connected"))
                    or (state == "CONNECTING" and call["state"] == "INCOMING_RING")
                    or (call.get("connected") and state in ("CALLING", "RINGING", "CONNECTING")))):
                self._set_state(call_id, state)
            return
        if kind == "group":
            self._group_member_joined(call_id)
            return
        if kind in ("accepted", "ready"):
            with self._lock:
                call = self._calls.get(call_id)
                if call is None:
                    return
                if kind == "accepted" and call["outgoing"]:
                    call["connected"] = True
                if not call.get("connected"):
                    return             # relay media is not the user's answer
            self._set_state(call_id, "ACTIVE", expected=call)
            self._ensure_audio(call_id, call)
            return
        if kind == "end":
            event, state = end_state(ev.get("reason"))
            # as calls.refine_end does for the other notice of this same end: the
            # client speaks from the first of the two
            answered_elsewhere = state == "ENDED" and self.answered_elsewhere(call_id)
            self._stop_ring_timer(call_id)
            with self._lock:
                self._elsewhere.pop(call_id, None)
                call = self._calls.pop(call_id, None)
                if call and call.get("unanswered"):
                    event, state = "timeout", "NOT_ANSWERED"
                elif answered_elsewhere and call and call["state"] == "INCOMING_RING":
                    state = "HANDLED_REMOTELY"
                self._audio_readers.pop(call_id, None)
                data = state_event(call, state=state, event=event) if call else None
                if data and end_reason(ev.get("reason")):
                    data["endReason"] = end_reason(ev.get("reason"))
                self._publish_ingress_owner_locked()
            if self.video is not None:
                self.video.end(call_id)
            with self._mic_lock:
                if self._mic_owner is call:
                    self._mic.clear()
                    self._mic_owner = None
            if data:
                if "audio_delivery" in call:
                    counters(call).report(force=True)
                self._unowned_audio.report(force=True)
                self.emit("callstate", {"session": self.name, "data": data})
                recording = None
                try:
                    recording = self.on_finished(finished_info(
                        call, state, time.time(), self.participants_of(call_id)))
                except Exception:
                    log.exception("call finished")
                self._call_ended(call, recording)

    def _group_member_joined(self, call_id):
        """A group call placed here has no answer to wait for (nobody sends us
        a CallAccept: the members join the call): it is answered once the
        roster shows another person connected. Without this the call stayed
        "calling", its audio never started and the microphone was dropped."""
        with self._lock:
            call = self._calls.get(call_id)
            if call is None or not call["outgoing"] or not call.get("group") or call.get("connected"):
                return
        try:
            participants = (self.calls.roster(call_id) or {}).get("participants")
        except Exception:
            log.exception("group call roster")
            return
        if not remote_members_connected(participants, self.own_users()):
            return
        with self._lock:
            if self._calls.get(call_id) is not call:
                return
            call["connected"] = True
        self._set_state(call_id, "ACTIVE", expected=call)
        self._ensure_audio(call_id, call)

    #: how often the group calls' rosters are compared, in seconds
    ROSTER_EVERY = 2.0

    def report_rosters(self):
        """`call-participants` for each live group call whose roster changed
        since the last report (who is in it, or anyone's state): the whole
        connected list, as WPPConnect's callParticipantsBridge.ts sends it on
        every change of the participants' states. The client says who joined
        or left and refreshes an open participants window from it. The call
        layer has no roster event, so the roster it keeps is compared here,
        from the event pump.

        Every live call is asked, not only a group's: a private call becomes a
        group call when someone is added to it, and it has no group of its own
        (the lobby names none). Its roster says so ("group"), and its open
        participants window, which follows these events, was never refreshed
        (reported 2026-11-13: someone ringing stayed "calling" after answering)."""
        with self._lock:
            live = [(call_id, call) for call_id, call in self._calls.items()
                    if call.get("state") == "ACTIVE"]
            reported = self._reported_rosters
            for gone in set(reported) - {call_id for call_id, _call in live}:
                reported.pop(gone, None)
        mine = self.own_users()
        for call_id, _call in live:
            try:
                roster = self.calls.roster(call_id)
            except Exception:
                log.exception("group call roster")
                continue
            if roster is None:
                # the call ended natively before its end event was handled:
                # no roster is not an empty one, or the client would say
                # that everyone left just as the call ends
                continue
            if not roster.get("group"):
                continue                    # a private call: no roster to follow
            self._remember_promoted(call_id, _call)
            participants = roster.get("participants")
            self._note_participants(call_id, participants)
            connected = roster_connected(participants, mine)
            seen = (connected, roster_states(participants))
            with self._lock:
                if reported.get(call_id) == seen:
                    continue
                reported[call_id] = seen
            self.emit("call-participants", {"session": self.name, "callId": call_id,
                                            "connected": list(connected)})

    def _remember_promoted(self, call_id, call):
        """A one-to-one call someone added people to is a group call from then
        on: like one that rang as a group call, it can be left and joined again,
        so the Calls tab and its chat offer it (ongoing_calls.py). It is filed
        where WhatsApp files it, under the chat it was placed in: the caller's
        for a call that rang here, the person called for one placed here."""
        registry = ongoing_calls.known(self)
        if call.get("link") or registry.get(call_id) is not None:
            return
        creator = call.get("creator") or ""
        if not creator and call.get("outgoing"):
            own = getattr(self, "own_creator", None)
            creator = own() if callable(own) else ""
        group = call.get("group")
        chat = group if isinstance(group, str) and group else msgmap.jid_wpp(call.get("peer") or "")
        registry.remember(call_id, creator, chat, call.get("video"))

    def placed_group(self, call_id):
        """{"groupJid", "isVideo"} of a group call placed here, or None."""
        with self._lock:
            found = self._placed_groups.get(call_id)
        if not found or not found.get("groupJid"):
            return None
        return {"groupJid": found["groupJid"], "isVideo": found["isVideo"]}

    def placed_peer(self, call_id):
        """Who a one-to-one call placed here called (the JID as placed), or
        "" when the call was not placed here."""
        with self._lock:
            found = self._placed_groups.get(call_id)
        return (found.get("peer") or "") if found and not found.get("groupJid") else ""

    def start_pump(self, keep_going):
        """Starts pump_events on its own thread, unless it is already going (a
        reconnection starts no second one). True if it started one."""
        with self._lock:
            if self._running:
                return False
            self._running = True
        threading.Thread(target=self.pump_events, args=(keep_going,), daemon=True,
                         name="call-events").start()
        return True

    def pump_events(self, keep_going):
        """The call layer's events, while `keep_going()` (start_pump runs it)."""
        stopped = layer_error()
        try:
            rosters_at = 0.0
            while keep_going():
                try:
                    ev = self.calls.next_event(500)
                except stopped:
                    return                  # the client stopped
                if ev:
                    try:
                        self.handle(ev)
                    except Exception:
                        log.exception("call event")
                if time.monotonic() - rosters_at >= self.ROSTER_EVERY:
                    rosters_at = time.monotonic()
                    try:
                        self.report_rosters()
                    except Exception:
                        log.exception("call rosters")
        finally:
            self._running = False
            self.close()

    # ---------------------------------------------------------------- audio
    def _format_for(self, call):
        """Bind one immutable native format to this bridge record."""
        with self._lock:
            if self._calls.get(call["id"]) is not call:
                return None
            cached = call.get("pcm_format")
        if cached is not None:
            return cached
        getter = getattr(self.calls, "audio_format", None)
        value = getter(call["id"]) if callable(getter) else {"sampleRate": CALL_RATE, "generation": 0}
        if value is None:
            return None
        if (not isinstance(value, dict) or type(value.get("sampleRate")) is not int
                or value["sampleRate"] not in (16000, 48000)
                or type(value.get("generation")) is not int or not 0 <= value["generation"] < 2**64):
            raise ValueError("invalid native call PCM format")
        result = {"sampleRate": value["sampleRate"], "generation": value["generation"]}
        with self._lock:
            if self._calls.get(call["id"]) is not call:
                return None
            expected = call.get("native_generation")
            if expected is not None and expected != result["generation"]:
                return None
            call["pcm_format"] = result
            if result["generation"]:
                call["native_generation"] = result["generation"]
        return result

    @_serialized
    def _ensure_audio(self, call_id, expected=None):
        """Claim once independently of state changes; answer/ready may race."""
        with self._lock:
            call = self._calls.get(call_id)
            if (call is None or (expected is not None and call is not expected)
                    or call["state"] != "ACTIVE" or call_id in self._audio_readers):
                return
            claim = (object(), call)
            self._audio_readers[call_id] = claim
        try:
            self._start_audio(call_id, claim)
        except Exception:
            with self._lock:
                if self._audio_readers.get(call_id) is claim:
                    self._audio_readers.pop(call_id, None)
            raise

    def _start_audio(self, call_id, claim):
        threading.Thread(target=self._pump_audio, args=(call_id, claim), daemon=True,
                         name="call-audio").start()
        if self.video is not None:
            try:
                bind = getattr(self.video, "bind_call", None)
                if callable(bind):
                    bind(call_id, claim[1].setdefault("media_epoch", uuid.uuid4().hex))
                self.video.start_receiving(call_id)
            except Exception:
                # The audio thread already owns the queue; a camera failure
                # must not release its claim and create a second reader.
                log.exception("call video receive startup")

    def _pump_audio(self, call_id, claim=None):
        """The other side's frames, to the client, until the call ends."""
        with self._lock:
            claim = claim or self._audio_readers.get(call_id)
        try:
            while self._owns_audio(call_id, claim):
                reader = getattr(self.calls, "read_audio_frame", None)
                packet = reader(call_id, 200) if callable(reader) else None
                if callable(reader):
                    if packet is None:
                        self._note_reader_exit(call_id, claim, "native call over")
                        return
                    frame = packet["pcm"]
                else:
                    frame = self.calls.read_audio(call_id, 200)
                if frame is None:
                    self._note_reader_exit(call_id, claim, "native call over")
                    return
                # Native reads may return after end/rejoin of the same id.
                if frame:
                    try:
                        if callable(reader):
                            self._emit_audio(call_id, claim, frame, packet["sampleRate"], packet["generation"])
                        else:
                            self._emit_audio(call_id, claim, frame)
                    except (ValueError, layer_error()):
                        raise
                    except Exception:
                        # Do not lose the only reader for a transient emit
                        # failure. This frame is dropped, never replayed.
                        if self._owns_audio(call_id, claim):
                            stats = counters(claim[1])
                            stats.add('remote_emit_errors')
                            failures = stats.summary()['remote_emit_errors']
                            if failures in (1, 50, 500):
                                log.warning('call audio remote emission failed; frame dropped count=%d', failures)
        except (ValueError, layer_error()):
            log.warning("native call audio format rejected; reader released")
            self._note_reader_exit(call_id, claim, "format rejected")
        except Exception:
            self._note_reader_exit(call_id, claim, 'unexpected native reader failure')
        finally:
            with self._lock:
                if self._audio_readers.get(call_id) is claim:
                    self._audio_readers.pop(call_id, None)

    def _note_reader_exit(self, call_id, claim, reason):
        """Logs a reader that stops while its call is still ours: from then on
        the client hears nothing from the other side (issue #654)."""
        with self._lock:
            live = claim is not None and self._calls.get(call_id) is claim[1]
        if live:
            log.warning("call audio reader stopped while the call is live: %s", reason)

    def _owns_audio(self, call_id, claim):
        with self._lock:
            return (not self._closed and claim is not None and self._audio_readers.get(call_id) is claim
                    and self._calls.get(call_id) is claim[1])

    @_serialized
    def _emit_audio(self, call_id, claim, frame, sample_rate=CALL_RATE, generation=0):
        if self._owns_audio(call_id, claim):
            pcm_format = self._format_for(claim[1])
            if (pcm_format is None or sample_rate != pcm_format["sampleRate"]
                    or generation != pcm_format["generation"] or len(frame) % 2):
                counters(claim[1]).add("remote_rejected")
                self._dropped_frames += 1
                if self._dropped_frames in (1, 50, 500):
                    log.warning(
                        "call audio frame dropped (%d so far): rate=%s generation=%s, expected %s",
                        self._dropped_frames, sample_rate, generation, pcm_format)
                return
            counters(claim[1]).add("remote_emit_attempts")
            counters(claim[1]).add("remote_bytes", len(frame))
            counters(claim[1]).observe("remote_native_pcm", frame, sample_rate)
            counters(claim[1]).report()
            self.emit("call:audio:remote", {
                "session": self.name, "encoding": "base64", "sampleRate": sample_rate,
                "mediaEpoch": claim[1].setdefault("media_epoch", uuid.uuid4().hex),
                "pcm": base64.b64encode(frame).decode("ascii")})





    def _connected_call(self):
        with self._lock:
            active = [c["id"] for c in self._calls.values() if c["state"] == "ACTIVE"]
        return active[-1] if active else ""

    @_serialized
    def microphone(self, data):
        """A `call:audio:mic` from the client, to the connected call. The client
        opens its microphone when it dials; what it says before the answer is
        dropped, or meowcaller's 3 s queue would send it late."""
        with self._lock:
            active = [c for c in self._calls.values() if c["state"] == "ACTIVE" and c.get("connected")]
            call = active[-1] if active else None
        if call is None:
            self._unowned_audio.add("mic_not_connected")
            return
        if self._closed:
            return
        stats = counters(call)
        stats.add("mic_packets")
        if not isinstance(data, dict):
            stats.add("mic_invalid_payload")
            return
        if not self._matches_epoch(call, data):
            stats.add('mic_owner_rejected')
            return
        call_id = call["id"]
        encoded = data.get("pcm") or ""
        if not isinstance(encoded, (str, bytes)) or len(encoded) > 12800:
            stats.add("mic_invalid_payload")
            return                      # at most 100 ms, before allocating decoded PCM
        try:
            pcm = base64.b64decode(encoded, validate=True)
        except (ValueError, TypeError):
            stats.add("mic_invalid_payload")
            return
        stats.add("mic_bytes", len(pcm))
        try:
            source_rate = int(data.get("sampleRate") or CLIENT_RATE)
        except (TypeError, ValueError, OverflowError):
            stats.add("mic_invalid_format")
            return
        if source_rate != CLIENT_RATE or len(pcm) > CLIENT_RATE // 5 or len(pcm) % 2:
            stats.add("mic_invalid_format")
            return                      # the client always sends 48 kHz
        with self._lock:
            if self._calls.get(call_id) is not call or call["state"] != "ACTIVE" or not call.get("connected"):
                return
        with self._mic_lock:
            if data.get('mediaProtocol') == 1:
                epoch = data.get('streamEpoch')
                if type(epoch) is not int or not 0 < epoch < 2**53:
                    return
                previous = call.get('mic_stream_epoch', 0)
                if epoch < previous or epoch <= call.get('mic_stopped_epoch', 0):
                    stats.add('mic_stale_stream')
                    return
                call['media_protocol'] = 1
                if epoch > previous:
                    self._mic.clear()
                    call['mic_stream_epoch'] = epoch
            pcm_format = self._format_for(call)
            if pcm_format is None:
                stats.add("mic_format_unavailable")
                stats.report()
                return
            if self._mic_owner is not call:
                self._mic = FrameAssembler(pcm_format["sampleRate"], native_resample=
                                           getattr(self.calls, "resample_pcm48_to16", None))
                self._mic_owner = call
            if call is not None:
                for frame in self._mic.push(pcm):
                    writer = getattr(self.calls, "write_audio_frame", None)
                    if callable(writer):
                        written = writer(call_id, frame, pcm_format["sampleRate"], pcm_format["generation"])
                    else:
                        written = self.calls.write_audio(call_id, frame)
                    if not written:
                        stats.add("mic_native_rejected")
                        self._mic.clear()
                        break
                    stats.add("mic_native_write_ok")
                    stats.add("mic_native_bytes", len(frame))
                    stats.observe("mic_native_accepted", frame, pcm_format["sampleRate"])
            stats.report()

    @_serialized
    def stop_microphone(self, data=None):
        data = data if isinstance(data, dict) else {}
        with self._lock:
            active = [c for c in self._calls.values() if c['state'] == 'ACTIVE' and c.get('connected')]
            call = active[-1] if active else None
        if call is None or not self._matches_epoch(call, data):
            return
        if data.get('mediaProtocol') == 1:
            epoch = data.get('streamEpoch')
            if type(epoch) is not int or not 0 < epoch < 2**53 or epoch < call.get('mic_stream_epoch', 0):
                return
            call['mic_stopped_epoch'] = max(epoch, call.get('mic_stopped_epoch', 0))
        closer = getattr(self.calls, 'close_audio_transport', None)
        if callable(closer) and data.get('mediaProtocol') == 1:
            pcm_format = self._format_for(call)
            if pcm_format is not None:
                closer(call['id'], pcm_format['generation'], data['streamEpoch'])
        with self._mic_lock:
            self._mic.clear()
            self._mic_owner = None

    # ---------------------------------------------------------------- video
    @_serialized
    def _mark_video(self, call_id):
        """The call became a video call: the client is told once."""
        with self._lock:
            call = self._calls.get(call_id)
            if call is None or call.get("video"):
                return False
            call["video"] = True
            if call_id in self._answered:
                self._answered[call_id]["video"] = True
            data = state_event(call, state=call["state"] or "CALLING")
        self.emit("callstate", {"session": self.name, "data": data})
        return True

    def _peer_video(self, call_id, ev):
        """A <video> of the other side: an upgrade is accepted at once (the
        camera here stays off), and an active camera makes it a video call."""
        if ev.get("upgrade"):
            if self.video is None or not self.calls.video(call_id, VIDEO_ACCEPT):
                log.warning("call video: the other side's upgrade was not accepted")
                return
        if ev.get("upgrade") or ev.get("active"):
            self._mark_video(call_id)
        elif ev.get("active") is False and self.video is not None:
            self.video.remote_stopped(call_id)

    def upgrade_video(self, call_id=""):
        """Asks the other side to turn the connected call into a video call.
        Returns (ok, already_video); LookupError when no call is connected."""
        call_id = call_id or self._connected_call()
        call = self._known(call_id) if call_id else None
        if call is None or call["state"] != "ACTIVE":
            raise LookupError("there is no ongoing call to upgrade to video")
        if call.get("video"):
            return True, True
        if self.video is None or not self.calls.video(call_id, VIDEO_REQUEST):
            return False, False
        self._mark_video(call_id)
        return True, False





    # ---------------------------------------------------------------- actions
    def dial(self, to, video=False):
        """Places a call; returns its id (CallError / ValueError on failure)."""
        if video and self.video is None:
            raise ValueError("video calls are not available here")
        target = dial_target(to, self.phone_of_lid)
        result = self.calls.dial(target, video=True) if video else self.calls.dial(target)
        peer = msgmap.jid_wpp(msgmap.jid_whatsmeow(to))
        call_id = self._placed(str(result["call"]), peer, video, "", placement=result)
        self._arm_ring_timer(call_id)
        return call_id

    def group_dial(self, group_jid, video=False):
        """Calls every member of the group; returns the call's id."""
        if not self.group_calls or (video and self.video is None):
            raise ValueError("group calls are not available here")
        target = group_target(group_jid)
        result = self.calls.group_dial(target, video=video)
        group = msgmap.jid_wpp(target)
        call_id = self._placed(str(result["call"]), group, video, group, placement=result)
        # left later, the call can still be found and joined again
        creator = getattr(self, "own_creator", None)
        if self.in_call(call_id):
            ongoing_calls.known(self).remember(call_id, creator() if creator else "", group, video)
        return call_id

    def _arm_ring_timer(self, call_id):
        """Ends the dialed call if nobody has answered after `ring_limit`."""
        with self._lock:
            expected = self._calls.get(call_id)
            if (expected is None or not self.ring_limit or expected.get("connected")
                    or expected["state"] not in LIVE_STATES):
                return
            timer = threading.Timer(self.ring_limit, self._ring_expired, (call_id, expected))
            timer.daemon = True
            self._ring_timers[call_id] = timer
        timer.start()

    def _stop_ring_timer(self, call_id):
        with self._lock:
            timer = self._ring_timers.pop(call_id, None)
        if timer is not None:
            timer.cancel()

    @_serialized
    def _ring_expired(self, call_id, expected):
        """Nobody answered: hangs up the call and tells the client nobody did.
        A call that was answered, or ended meanwhile, is left alone."""
        with self._lock:
            call = self._calls.get(call_id)
            if call is None or call is not expected:
                return
            self._ring_timers.pop(call_id, None)
            if call.get("connected"):
                return
            call["unanswered"] = True
        log.info("outgoing call not answered after %ss; ending it", self.ring_limit)
        try:
            hung = self.calls.hangup(call_id)
        except Exception:
            log.exception("hang up an unanswered call")
            hung = False
        if hung:
            return            # the call layer's end event tells the client
        self.handle({"ev": "end", "call": call_id, "reason": "timeout"})

    @_serialized
    def _placed(self, call_id, peer, video, group, *, placement=None):
        # The native wait stays OUTSIDE this gate. Once here, establish the
        # record and authoritative snapshot before queued callbacks can run.
        try:
            recovered = placement_state(self.calls, call_id, placement)
        except PlacementReplacedError:
            raise
        except PlacementStateError:
            # the native call is dialing but we cannot own it: do not leave it ringing
            try:
                self.calls.hangup(call_id)
            except Exception:
                log.exception("hang up a call that could not be registered")
            raise
        if recovered is not None:
            generation, snapshot = recovered
            with self._lock:
                previous = self._calls.get(call_id)
                if ((snapshot is None or snapshot["ended"]) and previous is not None
                        and previous.get("native_generation") != generation):
                    raise PlacementReplacedError("native placement was replaced")
        else:
            generation, snapshot = None, None
        self._stop_ring_timer(call_id)
        with self._lock:
            self._audio_readers.pop(call_id, None)
            call = {"id": call_id, "peer": peer, "outgoing": True, "state": "",
                    "video": bool(video), "group": group, "placed_at": time.time()}
            if generation is not None:
                call["native_generation"] = generation
            self._calls[call_id] = call
            # every call placed here, not only group ones: the <terminate> of
            # a one-to-one call names this account as its creator, not the
            # person called (calls.with_own_call)
            now = time.time()
            self._placed_groups = {i: g for i, g in self._placed_groups.items()
                                   if now - g["at"] < PLACED_GROUP_KEEP}
            self._placed_groups[call_id] = {"groupJid": group or "", "peer": peer or "",
                                            "isVideo": bool(video), "at": now}
        if recovered is not None and (snapshot is None or snapshot["ended"]):
            self.handle({"ev": "end", "call": call_id, "generation": generation,
                         "reason": "ended_before_registration"})
            return call_id
        state = "CALLING"
        if recovered is not None:
            if snapshot["peerAccepted"]:
                call["connected"] = True
                state = "ACTIVE"
            else:
                state = STATE_OF_PHASE.get(snapshot["phase"], "CALLING")
                if state == "ACTIVE":
                    state = "CONNECTING"  # relay readiness is not peer consent
        self._set_state(call_id, state, expected=call)
        if self._placed_while_closing(call_id):
            return call_id
        if call.get("connected"):
            self._ensure_audio(call_id, call)
        return call_id

    @_serialized
    def answer(self, call_id):
        call_id = call_id or self._ringing()
        with self._lock:
            expected = self._calls.get(call_id)
        if expected is None or not self.calls.answer(call_id):
            return False
        with self._lock:
            call = self._calls.get(call_id)
            if call is not expected:
                return False
            call["connected"] = True
        self._note_answered(call_id)
        self._set_state(call_id, "ACTIVE", expected=expected)
        if not self._placed_while_closing(call_id):
            self._ensure_audio(call_id, expected)
        return True

    # ---------------------------------------------------------- ongoing calls
    def _build_has(self, method, probe):
        """Whether the call layer has `method` and its module's `probe` says the DLL
        serves it (an older DLL can run under newer bindings)."""
        if not callable(getattr(self.calls, method, None)):
            return False
        built = getattr(sys.modules.get(type(self.calls).__module__), probe, None)
        return built() if callable(built) else True

    def ongoing_available(self):
        """Whether this build finds and joins group calls already going on."""
        return self._build_has("lobby", "ongoing_available")

    def lobby(self, call_id, creator):
        return self.calls.lobby(call_id, creator)

    def roster(self, call_id):
        return self.calls.roster(call_id)

    def in_call(self, call_id):
        call = self._known(call_id)
        return bool(call) and call["state"] in LIVE_STATES

    @_serialized
    def join_ongoing(self, call_id, creator, chat, video=False):
        """Joins a group call already going on (ongoing_calls.py); its id.
        Like an answer: the call counts as answered here and its audio starts
        at once, flowing when the relay's media arrives."""
        if self.in_call(call_id):
            return call_id
        if self._answer_held_invite(call_id, chat, video):
            return call_id
        joined = str(self.calls.join_ongoing(call_id, creator, video=video)["call"])
        with self._lock:
            self._elsewhere.pop(call_id, None)
            self._elsewhere.pop(joined, None)
            self._calls[joined] = {"id": joined, "peer": chat, "outgoing": False, "state": "",
                                   "video": bool(video), "connected": True,
                                   "group": chat if chat.endswith("@g.us") else ""}
        self._note_answered(joined)
        self._set_state(joined, "ACTIVE")
        if not self._placed_while_closing(joined):
            self._ensure_audio(joined)
        return joined

    # ------------------------------------------------------------ call links
    def call_links_available(self):
        """Whether this build creates call links and joins them (call_links.py)."""
        return self._build_has("join_link", "call_links_available")

    def create_link(self, video=False):
        """{"link", "video"} of a new call link."""
        return self.calls.create_link(video=video)

    @_serialized
    def join_link(self, link, video=False):
        """Joins the call behind a call link: (its id, the layer's answer with
        "waiting" and "admin"). Like joining an ongoing group call: the call
        counts as answered here and its audio starts at once. It has no peer
        and no group (call_links.py), and no chat records it."""
        # meowcaller reads a link URL only as /audio/<token> or /video/<token>:
        # WhatsApp's own /voice/<token> would be refused, so it gets the token
        token = str(link).split("?")[0].rstrip("/").rsplit("/", 1)[-1]
        answer = self.calls.join_link(token, video=video)
        joined = str(answer["call"])
        # The client binds its microphone and speaker to this epoch. The
        # callstate event below can reach it before the join answer has
        # given the call its id, and is then dropped as another call's, so the
        # answer carries the epoch too (a call link joined that way heard
        # nothing and was heard by no one).
        epoch = uuid.uuid4().hex
        answer = dict(answer, mediaEpoch=epoch)
        with self._lock:
            self._elsewhere.pop(joined, None)
            self._calls[joined] = {"id": joined, "peer": "", "outgoing": False, "state": "",
                                   "video": bool(video), "connected": True, "group": "",
                                   "link": True, "media_epoch": epoch}
        self._note_answered(joined)
        # someone waiting for an admin is not in the call yet: meowcaller's
        # phase 4 brings ACTIVE (and the start of its duration) on admission
        self._set_state(joined, "CONNECTING" if answer.get("waiting") else "ACTIVE")
        if not self._placed_while_closing(joined):
            self._ensure_audio(joined)
        return joined, answer

    def waiting_room(self, call_id):
        return self.calls.waiting_room(call_id)

    def decide_waiting(self, call_id, user, admit):
        return self.calls.decide_waiting(call_id, user, admit)

    def _answer_held_invite(self, call_id, chat, video):
        """A call another device of this account started is still held by
        meowcaller as the invite it received (calls.own_device_offer): a fresh
        join is refused there ("already in this call"), so joining it answers
        that invite. False when there is none (the join goes on as usual)."""
        with self._lock:
            if call_id not in self._elsewhere:
                return False
            self._elsewhere.pop(call_id, None)
            self._calls[call_id] = {"id": call_id, "peer": chat, "outgoing": False,
                                    "state": "INCOMING_RING", "video": bool(video),
                                    "group": chat if chat.endswith("@g.us") else ""}
        if self.answer(call_id):
            return True
        with self._lock:
            call = self._calls.get(call_id)
            if call is not None and call["state"] == "INCOMING_RING":
                self._calls.pop(call_id, None)
        return False

    def answered_here(self, call_id):
        """{"at", "video", "link"} of a call this client answered, or None
        ("link": joined through a call link, which no chat records)."""
        with self._lock:
            found = self._answered.get(call_id)
            return dict(found) if found else None

    def participants_of(self, call_id):
        """Everyone the call's group roster listed while it ran (this account
        included), or [] for a call that never had one."""
        with self._lock:
            return list(self._participants.get(call_id) or ())

    def _note_participants(self, call_id, participants):
        with self._lock:
            known = self._participants.pop(call_id, ())
            self._participants[call_id] = roster_people(participants, known)
            while len(self._participants) > ANSWERED_KEPT:
                self._participants.pop(next(iter(self._participants)))

    def _note_answered(self, call_id):
        with self._lock:
            call = self._calls.get(call_id) or {}
            self._answered[call_id] = {"at": time.time(), "video": bool(call.get("video")),
                                       "link": bool(call.get("link"))}
            while len(self._answered) > ANSWERED_KEPT:
                self._answered.pop(next(iter(self._answered)))

    def _ringing(self):
        with self._lock:
            ringing = [c["id"] for c in self._calls.values() if c["state"] == "INCOMING_RING"]
        return ringing[-1] if ringing else ""

    @_serialized
    def ring_over(self, call_id, reason="timeout"):
        """`call_id` rang long enough (or is over for `reason`): it stops ringing here and nothing goes out
        to WhatsApp (calls.drop_if_unanswered). It stays one that can be joined
        (`elsewhere`). False when it no longer rings."""
        call = self._known(call_id)
        if call is None or call["state"] != "INCOMING_RING":
            return False
        self.handle({"ev": "end", "call": call_id, "reason": reason})
        self.elsewhere(call_id)
        return True

    def hangup(self, call_id=""):
        """Ends (or rejects while ringing) the call; with no id, the live one.
        Never a ringing one nobody named: it can be somebody else's call,
        arriving just as the user hangs up."""
        call_id = call_id or self.live_call()
        return bool(call_id) and self.calls.hangup(call_id)

    def mute_available(self):
        """Whether this build can tell the others that this microphone is muted."""
        return self._build_has("set_muted", "mute_available")

    def set_muted(self, call_id, muted):
        """Tells the others whether the microphone is muted; it silences nothing.
        LookupError when the call is not connected."""
        call = self._known(call_id)
        if call is None or call["state"] != "ACTIVE":
            raise LookupError("there is no connected call")
        return bool(self.calls.set_muted(call_id, muted))

    def status(self, call_id):
        call = self._known(call_id)
        state = call["state"] if call else "ENDED"
        return {"id": call_id, "state": state, "live": state in LIVE_STATES,
                "isVideo": bool(call and call.get("video")), "engine": "meowcaller"}

    def knows(self, call_id):
        return self._known(call_id) is not None
