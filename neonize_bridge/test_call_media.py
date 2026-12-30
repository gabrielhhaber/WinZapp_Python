"""Voice calls through the call layer: the audio conversion, the states the
client reads and the call/* routes, against a fake neonize.calls.Calls; the
real bindings only where they need no network."""
import array
import asyncio
import base64
import threading
from types import SimpleNamespace as N

import pytest
from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

import call_media as cm
import calls


def pcm(*samples):
    return array.array("h", samples).tobytes()


# ------------------------------------------------------------------ pure
def test_the_assembler_makes_60_ms_frames_at_16_khz_from_20_ms_at_48_khz():
    assembler = cm.FrameAssembler()
    twenty_ms = pcm(*([300] * 960))                 # what the client sends
    assert assembler.push(twenty_ms) == []
    assert assembler.push(twenty_ms) == []
    frames = assembler.push(twenty_ms)
    assert len(frames) == 1 and len(frames[0]) == cm.FRAME_BYTES
    # The causal anti-alias FIR has 1 ms of initial history, not an invented
    # full-level prefix. Constant speech level is unchanged after that delay.
    assert set(array.array("h", frames[0])[32:]) == {300}
    assembler.push(twenty_ms)
    assembler.clear()
    assert assembler.push(twenty_ms) == []


@pytest.mark.parametrize("reason, expected", [
    ("rejected", ("ended", "REJECTED")), ("timeout", ("timeout", "NOT_ANSWERED")),
    ("accepted_elsewhere", ("ended", "HANDLED_REMOTELY")), ("hangup", ("ended", "ENDED")),
    ("", ("ended", "ENDED")), ("server:503", ("ended", "FAILED")),
    ("offer_failed", ("ended", "FAILED")), ("relay_no_media", ("ended", "FAILED")),
    ("relay_silent", ("ended", "FAILED")), ("waiting_room_heartbeat_failed", ("ended", "FAILED")),
    ("media_failed", ("ended", "FAILED")), ("busy", ("ended", "REJECTED")),
])
def test_end_reasons_become_the_clients_terminal_states(reason, expected):
    assert cm.end_state(reason) == expected


@pytest.mark.parametrize("reason, said", [("busy", "busy"), ("rejected", None), ("timeout", None)])
def test_the_end_of_a_call_says_when_the_person_was_busy(reason, said):
    m, sent = media()
    m.handle({"ev": "end", "call": m.dial("5511999990000@c.us"), "reason": reason})
    assert sent[-1][1]["data"].get("endReason") == said


@pytest.mark.parametrize("ringing, answered, state", [
    (True, True, "HANDLED_REMOTELY"), (True, False, "ENDED"), (False, True, "ENDED")])
def test_a_ring_that_ends_after_the_phone_answered_is_not_a_missed_call(ringing, answered, state):
    m, sent = media()
    m.answered_elsewhere = lambda call_id: answered
    m.handle({"ev": "incoming", "call": "IN1", "peer": "5511999990000@s.whatsapp.net"})
    if not ringing:
        m.answer("IN1")
    m.handle({"ev": "end", "call": "IN1", "reason": ""})
    assert states(sent)[-1] == state


def test_the_microphone_state_goes_out_only_in_a_connected_call():
    m, _sent = media()
    assert not m.mute_available()               # an older neonize build
    told = []
    m.calls.set_muted = lambda call_id, muted: told.append((call_id, muted)) or True
    assert m.mute_available()
    m.handle({"ev": "incoming", "call": "IN1", "peer": "5511999990000@s.whatsapp.net"})
    for call_id in ("IN1", "gone", ""):
        with pytest.raises(LookupError):
            m.set_muted(call_id, True)
    m.answer("IN1")
    assert m.set_muted("IN1", True) and m.set_muted("IN1", False)
    assert told == [("IN1", True), ("IN1", False)]


def test_dial_target():
    assert cm.dial_target("5511999990000@c.us") == "5511999990000"
    assert cm.dial_target("5511999990000:3@s.whatsapp.net") == "5511999990000"
    assert cm.dial_target("123@lid", lambda lid: "5511999990000@s.whatsapp.net") == "5511999990000"
    assert cm.dial_target("123@lid", lambda lid: "") == "123@lid"
    for unreachable in ("120363@g.us", "x@newsletter", "", "abc@c.us"):
        with pytest.raises(ValueError):
            cm.dial_target(unreachable)


# ------------------------------------------------------------- CallMedia
class FakeCalls:
    def __init__(self, remote=()):
        self.dialed, self.answered, self.hung, self.written = [], [], [], []
        self.remote = list(remote)          # frames the other side "sends"
        self.events = []
        self.enabled_flag = True

    def enabled(self):
        return self.enabled_flag

    def dial(self, target):
        self.dialed.append(target)
        return {"call": "OUT1", "peer": "123@lid"}

    def answer(self, call_id):
        self.answered.append(call_id)
        return True

    def hangup(self, call_id):
        self.hung.append(call_id)
        return True

    def read_audio(self, call_id, timeout_ms):
        return self.remote.pop(0) if self.remote else None

    def write_audio(self, call_id, frame):
        self.written.append((call_id, frame))
        return True

    def next_event(self, timeout_ms):
        if self.events:
            return self.events.pop(0)
        raise cm.layer_error()("stopped")


def media(fake=None):
    sent = []
    m = cm.CallMedia("s1", fake or FakeCalls(), lambda event, data: sent.append((event, data)))
    m._start_audio = lambda call_id, claim: m._pump_audio(call_id, claim)    # no thread in a test
    return m, sent


def states(sent):
    return [d["data"]["state"] for e, d in sent if e == "callstate"]


def test_an_outgoing_call_is_active_only_once_the_other_person_answers():
    fake = FakeCalls(remote=[b"\x01\x00" * 960, b"", None])
    m, sent = media(fake)
    assert m.dial("5511999990000@c.us") == "OUT1" and fake.dialed == ["5511999990000"]
    m.handle({"ev": "state", "call": "OUT1", "phase": 2})
    m.handle({"ev": "state", "call": "OUT1", "phase": 4})     # the relay, not the answer
    assert states(sent) == ["CALLING", "RINGING"]
    m.handle({"ev": "accepted", "call": "OUT1"})
    assert states(sent) == ["CALLING", "RINGING", "ACTIVE"]
    first = [d for e, d in sent if e == "callstate"][0]["data"]
    assert first["outgoing"] is True and first["peerJid"] == "5511999990000@c.us"
    audio = [d for e, d in sent if e == "call:audio:remote"]
    assert len(audio) == 1 and audio[0]["sampleRate"] == 16000
    assert base64.b64decode(audio[0]["pcm"]) == b"\x01\x00" * 960
    m.handle({"ev": "end", "call": "OUT1", "reason": "hangup"})
    end = [d for e, d in sent if e == "callstate"][-1]["data"]
    assert (end["state"], end["event"]) == ("ENDED", "ended")
    assert m.status("OUT1") == {"id": "OUT1", "state": "ENDED", "live": False,
                                "isVideo": False, "engine": "meowcaller"}


def test_the_microphone_reaches_only_a_connected_call():
    fake = FakeCalls(remote=[None])
    m, _ = media(fake)
    sixty_ms = {"pcm": base64.b64encode(pcm(*([5] * 2880))).decode(), "sampleRate": 48000}
    m.dial("5511999990000@c.us")
    m.microphone(sixty_ms)                       # still ringing: dropped
    assert fake.written == []
    m.handle({"ev": "accepted", "call": "OUT1"})
    m.microphone(sixty_ms)
    assert len(fake.written) == 1 and fake.written[0][0] == "OUT1"
    assert len(fake.written[0][1]) == cm.FRAME_BYTES
    m.microphone({"pcm": "not base64!", "sampleRate": 48000})
    m.microphone({"pcm": sixty_ms["pcm"], "sampleRate": 16000})     # not what the client sends
    assert len(fake.written) == 1


def test_an_incoming_call_answered_here_and_hung_up():
    fake = FakeCalls(remote=[None])
    m, sent = media(fake)
    m.remember_offer({"id": "IN1", "peerJid": "5511999990000@c.us"})
    m.handle({"ev": "incoming", "call": "IN1", "peer": "123@lid"})    # the offer's peer stays
    assert m.answer("") and fake.answered == ["IN1"]
    active = [d for e, d in sent if e == "callstate"][-1]["data"]
    assert (active["state"], active["peerJid"], active["outgoing"]) == (
        "ACTIVE", "5511999990000@c.us", False)
    assert m.status("IN1")["live"] is True
    assert m.hangup("") and fake.hung == ["IN1"]


@pytest.mark.parametrize("events", [(4,), (4, "ready"), (3, 4, "ready")])
def test_native_media_events_before_answer_returns_cannot_lose_audio_reader(events):
    fake = FakeCalls()
    m, _ = media(fake)
    started = []
    m._start_audio = lambda cid, claim: started.append(cid)
    m.remember_offer({"id": "IN-RACE", "peerJid": "1@c.us"})

    def answer(call_id):
        for event in events:
            m.handle({"ev": "ready" if event == "ready" else "state",
                      "call": call_id, "phase": event if event != "ready" else 0})
        return True

    fake.answer = answer
    assert m.answer("IN-RACE")
    for event in ("ready", "accepted", "ready"):
        m.handle({"ev": event, "call": "IN-RACE"})
    assert m.status("IN-RACE")["state"] == "ACTIVE"
    assert started == ["IN-RACE"]


def test_relay_ready_does_not_authorize_microphone_before_peer_or_local_answer():
    m, _ = media()
    started = []
    m._start_audio = lambda cid, claim: started.append(cid)
    m.remember_offer({"id": "IN", "peerJid": "1@c.us"})
    m.handle({"ev": "state", "call": "IN", "phase": 4})
    m.handle({"ev": "ready", "call": "IN"})
    assert m.status("IN")["state"] == "INCOMING_RING"
    m._placed("OUT", "2@c.us", False, "")
    m.handle({"ev": "ready", "call": "OUT"})
    assert m.status("OUT")["state"] == "CALLING" and started == []
    m.handle({"ev": "accepted", "call": "OUT"})
    assert started == ["OUT"]


def test_reader_start_failure_releases_claim_for_readiness_retry():
    m, _ = media()
    m.remember_offer({"id": "IN", "peerJid": "1@c.us"})
    def broken(_, claim):
        raise RuntimeError("synthetic thread startup failure")
    m._start_audio = broken
    with pytest.raises(RuntimeError):
        m.answer("IN")
    starts = []
    m._start_audio = lambda cid, claim: starts.append(cid)
    m.handle({"ev": "ready", "call": "IN"})
    assert starts == ["IN"]


def test_pcm_returning_after_end_and_same_id_rejoin_cannot_reach_new_call():
    fake = FakeCalls()
    m, sent = media(fake)
    m._start_audio = lambda _, claim: None
    m.remember_offer({"id": "IN", "peerJid": "1@c.us"})
    m.answer("IN")
    old_claim = m._audio_readers["IN"]

    def read(call_id, timeout):
        m.handle({"ev": "end", "call": call_id})
        m.remember_offer({"id": call_id, "peerJid": "2@c.us"})
        m.answer(call_id)
        return pcm(*([123] * 960))

    fake.read_audio = read
    m._pump_audio("IN", old_claim)
    assert not any(event == "call:audio:remote" for event, _ in sent)
    assert m._audio_readers["IN"] is not old_claim


def test_microphone_filter_and_partial_frame_do_not_cross_call_owners():
    fake = FakeCalls()
    m, _ = media(fake)
    m._start_audio = lambda _, claim: None
    m._placed("OUT1", "1@c.us", False, "")
    m.handle({"ev": "accepted", "call": "OUT1"})
    m.microphone({"pcm": base64.b64encode(pcm(*([20000] * 960))).decode()})
    m.handle({"ev": "end", "call": "OUT1"})
    m._placed("OUT2", "2@c.us", False, "")
    m.handle({"ev": "accepted", "call": "OUT2"})
    silence = {"pcm": base64.b64encode(pcm(*([0] * 960))).decode()}
    for _ in range(3):
        m.microphone(silence)
    assert fake.written == [("OUT2", b"\0" * 1920)]


def test_answer_returning_after_end_cannot_answer_a_new_offer_with_same_id():
    fake = FakeCalls()
    m, sent = media(fake)
    m.remember_offer({"id": "IN", "peerJid": "1@c.us"})
    def answer(cid):
        m.handle({"ev": "end", "call": cid})
        m.remember_offer({"id": cid, "peerJid": "2@c.us"})
        return True
    fake.answer = answer
    assert m.answer("IN") is False
    assert m.status("IN")["state"] == "INCOMING_RING"
    assert "IN" not in m._audio_readers and m.answered_here("IN") is None


def test_terminal_emit_can_rejoin_same_id_without_removing_replacement():
    m, sent = media()
    m._start_audio = lambda cid, claim: None
    m.remember_offer({"id": "IN", "peerJid": "1@c.us"})
    m.answer("IN")
    original_emit = m.emit
    def emit(event, data):
        original_emit(event, data)
        if event == "callstate" and data["data"]["state"] == "ENDED":
            m.join_ongoing("IN", "2@lid", "1203@g.us")
    m.calls.join_ongoing = lambda *a, **kw: {"call": "IN"}
    m.emit = emit
    m.handle({"ev": "end", "call": "IN"})
    assert m.status("IN")["state"] == "ACTIVE" and "IN" in m._audio_readers


def test_replacement_after_answer_identity_validation_is_never_activated(monkeypatch):
    m, _ = media()
    m.remember_offer({"id": "IN", "peerJid": "1@c.us"})
    original = m._note_answered
    def note(cid):
        original(cid)
        m.handle({"ev": "end", "call": cid})
        m.remember_offer({"id": cid, "peerJid": "2@c.us"})
    monkeypatch.setattr(m, "_note_answered", note)
    m.answer("IN")
    assert m.status("IN")["state"] == "INCOMING_RING" and not m._audio_readers


def test_microphone_decode_cannot_retarget_old_pcm_to_replacement(monkeypatch):
    fake = FakeCalls()
    m, _ = media(fake)
    m._start_audio = lambda cid, claim: None
    m._placed("IN", "1@c.us", False, "")
    m.handle({"ev": "accepted", "call": "IN"})
    original = base64.b64decode
    def decode(*args, **kw):
        m.handle({"ev": "end", "call": "IN"})
        m.remember_offer({"id": "IN", "peerJid": "2@c.us"})
        return original(*args, **kw)
    monkeypatch.setattr(base64, "b64decode", decode)
    m.microphone({"pcm": base64.b64encode(pcm(*([123] * 2880))).decode()})
    assert fake.written == [] and m._mic_owner is None
    assert m._mic._pending == b""


def test_a_ringing_call_rejected_and_unknown_ids():
    m, sent = media()
    m.remember_offer({"id": "IN2", "peerJid": "5511@c.us"})
    assert m.knows("IN2") and not m.knows("nope")
    m.handle({"ev": "end", "call": "IN2", "reason": "rejected"})
    assert states(sent) == ["REJECTED"] and not m.knows("IN2")
    m.handle({"ev": "end", "call": "IN2", "reason": "rejected"})    # once only
    assert states(sent) == ["REJECTED"]
    m.handle({"ev": "state", "call": "", "phase": 4})              # no id: nothing
    assert m.answer("") is False


def test_one_event_pump_per_session(monkeypatch):
    monkeypatch.setattr(cm, "layer_error", lambda: LookupError)
    fake = FakeCalls()
    fake.events = [{"ev": "incoming", "call": "IN3", "peer": "1@lid"}]
    m, _ = media(fake)
    started = []
    # only call_media's view of threading: the pump runs right here
    monkeypatch.setattr(cm, "threading", N(Lock=threading.Lock, Thread=lambda target, args, **kw: N(
        start=lambda: started.append(target(*args)))))
    assert m.start_pump(lambda: True) is True
    assert m.knows("IN3") and not m._running        # the fake stopped: the pump ended
    m._running = True
    assert m.start_pump(lambda: True) is False


# ------------------------------------------------------------- the routes
def run(s, requests):
    async def main():
        app = web.Application()
        calls.register_routes(app.router, session=lambda req: s,
                              ok=lambda **kw: web.json_response(kw))
        async with TestClient(TestServer(app)) as http:
            out = []
            for path, body in requests:
                response = await http.post("/api/tok" + path, json=body)
                out.append((response.status, await response.json()))
            return out
    return asyncio.run(main())


def test_the_routes_with_the_call_layer():
    fake = FakeCalls(remote=[None])
    m, _ = media(fake)
    s = N(client=object(), status="CONNECTED", call_media=m, ringing_calls=calls.Pending())
    (st, offer), (st2, status), (st3, end), (st4, video), (st5, group), (st6, bad) = run(s, [
        ("/call/offer", {"to": "5511999990000@c.us", "isVideo": False}),
        ("/call/status", {"callId": "OUT1"}),
        ("/call/end", {"callId": "OUT1"}),
        ("/call/offer", {"to": "5511999990000@c.us", "isVideo": True}),
        ("/call/group/offer", {"groupJid": "1@g.us"}),
        ("/call/offer", {"to": "120363@g.us"}),
    ])
    assert st == 200 and offer["response"]["id"] == "OUT1"
    assert st2 == 200 and status["response"]["live"] is True
    assert st3 == 200 and fake.hung == ["OUT1"]
    assert (st4, st5, st6) == (501, 501, 400)
    s.status = "CLOSED"
    (st7, _), = run(s, [("/call/accept", {"callId": "X"})])
    assert st7 == 400


def test_reject_goes_through_the_call_layer_when_it_holds_the_call():
    fake = FakeCalls()
    m, _ = media(fake)
    rejected = []
    s = N(client=N(reject_call=lambda who, call_id: rejected.append(call_id)),
          status="CONNECTED", call_media=m, ringing_calls=calls.Pending())
    s.ringing_calls.remember("IN4", "creator", 100)
    s.ringing_calls.remember("IN5", "creator", 100)
    m.remember_offer({"id": "IN4", "peerJid": "5511@c.us"})
    (status, _), = run(s, [("/call/reject", {})])
    assert status == 200 and fake.hung == ["IN4"] and rejected == ["IN5"]


# ------------------------------------------------------------- real bindings
def test_the_real_bindings_answer_without_a_connected_client():
    layer = pytest.importorskip("neonize.calls")
    if not layer.available():
        pytest.skip("neonize without WinZapp's call layer (build_neonize.py builds it)")
    calls_of_nobody = layer.Calls(b"no-such-client")
    assert calls_of_nobody.enabled() is False
    with pytest.raises(layer.CallError):
        calls_of_nobody.next_event(10)
    with pytest.raises(layer.CallError):
        calls_of_nobody.dial("5511999990000")
    assert calls_of_nobody.read_audio("x", 10) is None
    assert calls_of_nobody.write_audio("x", b"\0" * layer.FRAME_BYTES) is False
    with pytest.raises(ValueError):
        calls_of_nobody.write_audio("x", b"\0")


def test_a_call_answered_here_is_remembered_past_its_end_with_its_video():
    m, _sent = media()
    m.remember_offer({"id": "IN1", "peerJid": "5511999990000@c.us"})
    assert m.answered_here("IN1") is None
    assert m.answer("IN1")
    answered = m.answered_here("IN1")
    assert answered["video"] is False and answered["at"] > 0
    m._mark_video("IN1")                                    # upgraded to video mid-call
    m.handle({"ev": "end", "call": "IN1", "reason": ""})
    assert m.knows("IN1") is False
    assert m.answered_here("IN1")["video"] is True


def test_only_the_latest_answered_calls_are_kept():
    m, _sent = media()
    for n in range(cm.ANSWERED_KEPT + 5):
        m.remember_offer({"id": f"C{n}", "peerJid": "1@c.us"})
        m.answer(f"C{n}")
    assert m.answered_here("C0") is None and m.answered_here(f"C{cm.ANSWERED_KEPT + 4}")


class OngoingCalls(FakeCalls):
    """A call layer that also finds and joins group calls going on."""

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.joined = []

    def lobby(self, call_id, creator):
        return {"call": call_id, "participants": [{"jid": "1@lid", "state": "connected"}]}

    def join_ongoing(self, call_id, creator, video=False):
        self.joined.append((call_id, creator, video))
        return {"call": call_id}

    def roster(self, call_id):
        return {"group": True, "participants": []}


def test_joining_an_ongoing_call_makes_it_live_and_answered_here():
    fake = OngoingCalls(remote=[None])
    m, sent = media(fake)
    assert not media(FakeCalls())[0].ongoing_available() and m.ongoing_available()
    assert m.join_ongoing("G1", "100:27@lid", "1203@g.us") == "G1"
    assert fake.joined == [("G1", "100:27@lid", False)]
    assert states(sent)[-1] == "ACTIVE" and m.in_call("G1")
    assert m.live_call() == "G1" and m.answered_here("G1") is not None
    assert m.status("G1")["live"] is True


class LinkCalls(FakeCalls):
    """A call layer that also joins call links."""

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.links = []

    def join_link(self, link, video=False):
        self.links.append((link, video))
        return {"call": "L1", "waiting": False, "admin": True}


def test_joining_a_call_link_makes_a_live_group_call_with_no_chat():
    fake = LinkCalls(remote=[None])
    m, sent = media(fake)
    assert not media(FakeCalls())[0].call_links_available() and m.call_links_available()
    joined, answer = m.join_link("https://call.whatsapp.com/voice/T", False)
    assert (joined, answer["admin"]) == ("L1", True)
    # meowcaller refuses WhatsApp's /voice/ URL (it reads /audio/), so only the token goes down
    assert fake.links == [("T", False)]
    assert states(sent)[-1] == "ACTIVE" and m.live_call() == "L1"
    event = [e for e in sent if e[0] == "callstate"][-1][1]["data"]
    assert event["isCallLink"] is True and event["isGroup"] is True and event["peerJid"] == ""
    assert m.answered_here("L1")["link"] is True
    # the answer hands the client the epoch its media binds to: the event's own
    assert answer["mediaEpoch"] == event["mediaEpoch"] == m._calls["L1"]["media_epoch"]


class WaitingLinkCalls(LinkCalls):
    """A call link whose admin has to let this account in."""

    def join_link(self, link, video=False):
        super().join_link(link, video)
        return {"call": "L1", "waiting": True, "admin": False}


def test_waiting_for_the_admin_is_not_active_until_the_call_admits_us():
    m, sent = media(WaitingLinkCalls(remote=[None]))
    m.join_link("https://call.whatsapp.com/voice/T", False)
    assert states(sent)[-1] == "CONNECTING" and "active_at" not in m._calls["L1"]
    m.handle({"ev": "state", "call": "L1", "phase": 4})        # admitted
    assert states(sent)[-1] == "ACTIVE" and m._calls["L1"]["active_at"] > 0


def test_a_group_call_placed_here_can_be_found_again():
    import ongoing_calls
    fake = OngoingCalls()
    fake.group_dial = lambda target, video=False: {"call": "GP1"}
    m, _sent = media(fake)
    m.group_calls = True
    m.own_creator = lambda: "100:27@lid"
    assert m.group_dial("1203@g.us") == "GP1"
    found = ongoing_calls.known(m).get("GP1")
    assert (found["creator"], found["chat"]) == ("100:27@lid", "1203@g.us")


# ------------------------------------------------- an outgoing call nobody answers
def test_an_unanswered_dial_is_hung_up_and_reported_as_not_answered():
    fake = FakeCalls()
    m, sent = media(fake)
    m.ring_limit = 0                              # the test fires the timer itself
    m.dial("5511999990000@c.us")
    m.handle({"ev": "state", "call": "OUT1", "phase": 2})
    m._ring_expired("OUT1", m._calls["OUT1"])
    assert fake.hung == ["OUT1"]
    # the call layer answers a hangup with its own end event
    m.handle({"ev": "end", "call": "OUT1", "reason": "hangup"})
    end = [d for e, d in sent if e == "callstate"][-1]["data"]
    assert (end["state"], end["event"]) == ("NOT_ANSWERED", "timeout")
    assert m.status("OUT1")["live"] is False


def test_an_unanswered_dial_ends_even_when_the_call_layer_cannot_hang_up():
    fake = FakeCalls()
    fake.hangup = lambda call_id: False
    m, sent = media(fake)
    m.ring_limit = 0
    m.dial("5511999990000@c.us")
    m._ring_expired("OUT1", m._calls["OUT1"])
    assert states(sent)[-1] == "NOT_ANSWERED" and m.status("OUT1")["live"] is False


def test_the_ring_limit_leaves_an_answered_call_alone():
    fake = FakeCalls(remote=[None])
    m, sent = media(fake)
    m.ring_limit = 0
    m.dial("5511999990000@c.us")
    m.handle({"ev": "accepted", "call": "OUT1"})
    m._ring_expired("OUT1", m._calls["OUT1"])
    assert fake.hung == [] and m.status("OUT1")["state"] == "ACTIVE"


def test_the_ring_limit_does_not_touch_a_later_call_with_the_same_id():
    fake = FakeCalls()
    m, _ = media(fake)
    m.ring_limit = 0
    m.dial("5511999990000@c.us")
    old = m._calls["OUT1"]
    m.handle({"ev": "end", "call": "OUT1", "reason": "hangup"})
    m.dial("5511999990000@c.us")
    m._ring_expired("OUT1", old)
    assert fake.hung == []


def test_dialing_arms_a_timer_that_ends_with_the_call():
    m, _ = media()
    m.dial("5511999990000@c.us")
    assert "OUT1" in m._ring_timers
    m.handle({"ev": "end", "call": "OUT1", "reason": "hangup"})
    assert "OUT1" not in m._ring_timers


def test_reader_stopping_while_call_is_live_is_logged(caplog):
    fake = FakeCalls()
    m, _ = media(fake)
    m.remember_offer({"id": "IN-LOG", "peerJid": "1@c.us"})
    with caplog.at_level("WARNING", logger="bridge"):
        assert m.answer("IN-LOG")          # fake.remote is empty: native says over
    assert "reader stopped while the call is live" in caplog.text


def test_dropped_frames_are_logged_once_in_a_while(caplog):
    m, _ = media()
    m.remember_offer({"id": "IN-DROP", "peerJid": "1@c.us"})
    m._start_audio = lambda cid, claim: None
    assert m.answer("IN-DROP")
    claim = m._audio_readers["IN-DROP"]
    with caplog.at_level("WARNING", logger="bridge"):
        for _ in range(3):
            m._emit_audio("IN-DROP", claim, b"\0\0", 48000, 0)
    assert caplog.text.count("call audio frame dropped") == 1


class GroupRoster(FakeCalls):
    def __init__(self, people):
        super().__init__()
        self.people = people

    def group_dial(self, group, video=False):
        return {"call": "GP1"}

    def roster(self, call_id):
        return {"group": True, "participants": self.people}


def group_member(jid, state="connected"):
    return {"jid": jid, "pn": "", "state": state}


def test_a_group_call_placed_here_is_answered_once_another_member_connects():
    fake = GroupRoster([group_member("111@lid")])            # only this account so far
    m, sent = media(fake)
    m.group_calls = True
    m.own_users = lambda: {"111"}
    assert m.group_dial("1203@g.us") == "GP1"
    m.handle({"ev": "group", "call": "GP1", "participants": 1})
    assert states(sent)[-1] == "CALLING" and not m._known("GP1").get("connected")
    fake.people = [group_member("111@lid"), group_member("222@lid", "invited")]
    m.handle({"ev": "group", "call": "GP1", "participants": 2})
    assert states(sent)[-1] == "CALLING"
    fake.people = [group_member("111@lid"), group_member("222@lid")]
    m.handle({"ev": "group", "call": "GP1", "participants": 2})
    assert states(sent)[-1] == "ACTIVE" and m._known("GP1")["connected"]


def test_a_roster_event_does_not_answer_a_call_that_is_not_an_outgoing_group_call():
    fake = GroupRoster([group_member("222@lid")])
    m, sent = media(fake)
    m.own_users = lambda: {"111"}
    m.handle({"ev": "group", "call": "NOPE", "participants": 1})
    assert sent == []
    assert m.dial("5511999990000@c.us") == "OUT1"
    m.handle({"ev": "group", "call": "OUT1", "participants": 1})
    assert states(sent) == ["CALLING"]


def test_the_group_of_a_call_placed_here_is_remembered_for_its_end():
    m, _ = media(GroupRoster([]))
    m.group_calls = True
    m.group_dial("1203@g.us", video=False)
    assert m.placed_group("GP1") == {"groupJid": "1203@g.us", "isVideo": False}
    assert m.placed_group("OTHER") is None


def test_a_call_that_learns_its_group_later_carries_it_in_its_states():
    m, sent = media()
    m.remember_offer({"id": "IN1", "peerJid": "5511@s.whatsapp.net", "isVideo": False, "groupJid": ""})
    assert m.set_call_group("IN1", "1203@g.us") and not m.set_call_group("GONE", "1203@g.us")
    m._set_state("IN1", "ACTIVE")
    assert sent[-1][1]["data"]["groupJid"] == "1203@g.us" and sent[-1][1]["data"]["isGroup"]


def test_a_call_that_ends_tells_the_session_whether_it_was_answered():
    fake = FakeCalls(remote=[b"", None])
    m, sent = media(fake)
    seen = []
    m.on_finished = seen.append
    m.dial("5511999990000@c.us")
    m.handle({"ev": "accepted", "call": "OUT1"})
    m.handle({"ev": "end", "call": "OUT1", "reason": "hangup"})
    info = seen[0]
    assert (info["id"], info["outgoing"], info["state"]) == ("OUT1", True, "ENDED")
    assert info["activeAt"] and info["endedAt"] >= info["activeAt"]


def test_a_call_never_answered_ends_without_an_active_time():
    fake = FakeCalls(remote=[None])
    m, sent = media(fake)
    seen = []
    m.on_finished = seen.append
    m.dial("5511999990000@c.us")
    m.handle({"ev": "end", "call": "OUT1", "reason": "timeout"})
    assert seen[0]["activeAt"] is None and seen[0]["state"] == "NOT_ANSWERED"


def test_a_failing_finish_hook_does_not_break_the_end_of_the_call():
    fake = FakeCalls(remote=[None])
    m, sent = media(fake)

    def boom(info):
        raise RuntimeError("store")

    m.on_finished = boom
    m.dial("5511999990000@c.us")
    m.handle({"ev": "end", "call": "OUT1", "reason": "hangup"})
    assert states(sent)[-1] == "ENDED"


# ------------------------------------------------- call-participants
class RosterCalls(FakeCalls):
    def __init__(self):
        super().__init__()
        self.people = []

    def roster(self, call_id):
        return {"group": True, "participants": self.people}


def _live_group(m, call_id="G1"):
    m._calls[call_id] = {"id": call_id, "group": True, "state": "ACTIVE", "outgoing": False}


def test_a_group_call_reports_who_is_connected_when_it_changes():
    fake = RosterCalls()
    m, sent = media(fake)
    m.own_users = lambda: {"555"}
    _live_group(m)
    fake.people = [{"jid": "1@lid", "pn": "5511@s.whatsapp.net", "state": "connected"},
                   {"jid": "555@lid", "state": "connected"},
                   {"jid": "2@lid", "state": "ringing"}]
    m.report_rosters()
    m.report_rosters()                              # unchanged: nothing more
    fake.people.append({"jid": "3@lid", "state": "connected"})
    m.report_rosters()
    reports = [d for e, d in sent if e == "call-participants"]
    assert reports == [{"session": "s1", "callId": "G1", "connected": ["5511@s.whatsapp.net"]},
                       {"session": "s1", "callId": "G1",
                        "connected": ["3@lid", "5511@s.whatsapp.net"]}]


def test_a_private_call_that_became_a_group_call_can_be_joined_again():
    """Someone added people to a one-to-one call: from then on it is a group
    call, and the one who leaves it finds it to join again (Calls tab and
    chat), filed under the chat it was placed in, with its creator for the
    lobby query."""
    fake = RosterCalls()
    m, _sent = media(fake)
    m.own_creator = lambda: "555:27@lid"
    m.remember_offer({"id": "IN", "peerJid": "5511@s.whatsapp.net"}, "100:3@lid")
    m._calls["IN"]["state"] = "ACTIVE"
    m._calls["OUT"] = {"id": "OUT", "peer": "5522@s.whatsapp.net", "outgoing": True,
                       "state": "ACTIVE", "video": True, "group": ""}
    fake.people = [{"jid": "1@lid", "state": "connected"}]
    m.report_rosters()
    known = cm.ongoing_calls.known(m)
    assert (known.get("IN")["creator"], known.get("IN")["chat"]) == ("100:3@lid", "5511@c.us")
    assert (known.get("OUT")["creator"], known.get("OUT")["chat"], known.get("OUT")["video"]) == (
        "555:27@lid", "5522@c.us", True)


def test_a_promoted_call_filed_first_by_the_native_event_keeps_its_creator():
    """The native "incoming" event files the call before whatsmeow's offer
    does; the offer's creator must still reach it, or the call that became a
    group call is not offered to join again after leaving it (live 2026-12-04)."""
    fake = RosterCalls()
    m, _sent = media(fake)
    m.handle({"ev": "incoming", "call": "IN", "peer": "5511@s.whatsapp.net"})
    m.remember_offer({"id": "IN", "peerJid": "5511@s.whatsapp.net"}, "100:3@lid")
    m._calls["IN"]["state"] = "ACTIVE"
    fake.people = [{"jid": "1@lid", "state": "connected"}]
    m.report_rosters()
    assert cm.ongoing_calls.known(m).get("IN")["creator"] == "100:3@lid"


def test_a_private_call_or_a_known_group_call_is_not_filed_again():
    fake = RosterCalls()
    m, _sent = media(fake)
    m.remember_offer({"id": "IN", "peerJid": "5511@c.us"}, "100:3@lid")
    m._calls["IN"]["state"] = "ACTIVE"
    fake.roster = lambda call_id: {"group": False, "participants": []}
    m.report_rosters()
    assert cm.ongoing_calls.known(m).get("IN") is None
    cm.ongoing_calls.known(m).remember("IN", "100:3@lid", "1203@g.us", False)
    fake.roster = lambda call_id: {"group": True, "participants": []}
    m.report_rosters()
    assert cm.ongoing_calls.known(m).get("IN")["chat"] == "1203@g.us"


def test_a_state_change_alone_is_reported_for_the_participants_window():
    """Someone stops ringing and declines: nobody joined or left, yet an open
    participants window has to show it, and it refreshes on this event."""
    fake = RosterCalls()
    m, sent = media(fake)
    _live_group(m)
    fake.people = [{"jid": "1@lid", "state": "connected"}, {"jid": "2@lid", "state": "ringing"}]
    m.report_rosters()
    fake.people = [{"jid": "1@lid", "state": "connected"}, {"jid": "2@lid", "state": "declined"}]
    m.report_rosters()
    m.report_rosters()                              # unchanged: nothing more
    reports = [d["connected"] for e, d in sent if e == "call-participants"]
    assert reports == [["1@lid"], ["1@lid"]]


def test_a_roster_gone_with_the_call_is_not_an_empty_one():
    """The call ended natively before its end event was handled: roster()
    answers None, and nobody is said to have left."""
    fake = RosterCalls()
    m, sent = media(fake)
    _live_group(m)
    fake.people = [{"jid": "1@lid", "state": "connected"}]
    m.report_rosters()
    fake.roster = lambda call_id: None
    m.report_rosters()
    reports = [d["connected"] for e, d in sent if e == "call-participants"]
    assert reports == [["1@lid"]]


def test_a_call_that_is_not_a_live_group_call_reports_nothing():
    fake = RosterCalls()
    fake.roster = lambda call_id: {"group": call_id != "P1",
                                   "participants": [{"jid": "1@lid", "state": "connected"}]}
    m, sent = media(fake)
    m._calls["P1"] = {"id": "P1", "group": "", "state": "ACTIVE"}       # a private call
    m._calls["G2"] = {"id": "G2", "group": True, "state": "RINGING"}
    m.report_rosters()
    assert [e for e, _d in sent if e == "call-participants"] == []


def test_a_private_call_someone_was_added_to_reports_its_roster():
    """No group of its own (the lobby names none), yet a group call: its open
    participants window follows these events, so "calling" turns into
    "connected" when the person answers (reported 2026-11-13)."""
    fake = RosterCalls()
    m, sent = media(fake)
    m._calls["P1"] = {"id": "P1", "group": "", "state": "ACTIVE"}
    fake.people = [{"jid": "1@lid", "state": "connected"}, {"jid": "2@lid", "state": "ringing"}]
    m.report_rosters()
    fake.people = [{"jid": "1@lid", "state": "connected"}, {"jid": "2@lid", "state": "connected"}]
    m.report_rosters()
    reports = [d["connected"] for e, d in sent if e == "call-participants"]
    assert reports == [["1@lid"], ["1@lid", "2@lid"]]


def test_who_a_one_to_one_call_placed_here_called_is_remembered_for_its_end():
    m, _ = media(GroupRoster([]))
    assert m.dial("5511999990000@c.us") == "OUT1"
    assert m.placed_peer("OUT1") == "5511999990000@c.us"
    assert m.placed_group("OUT1") is None
    assert m.placed_peer("OTHER") == ""


def test_a_call_another_device_of_this_account_holds_never_rings_nor_is_refused_here():
    # reported 2026-11-13: her phone added someone to its call, the invite
    # rang here and the unanswered ring was refused, dropping her phone
    fake = OngoingCalls()
    m, sent = media(fake)
    m.handle({"ev": "incoming", "call": "OWN", "peer": "21@lid"})     # meowcaller's own event
    m.elsewhere("OWN")
    m.handle({"ev": "incoming", "call": "OWN", "peer": "21@lid"})     # or one after it
    assert not m.knows("OWN") and m._ringing() == ""
    assert m.hangup() is False and fake.hung == []
    assert states(sent) == []


def test_a_ring_that_lasted_too_long_stops_here_without_refusing_the_call():
    """The phone may have answered it, with the notice lost: a refusal from here
    would take the phone out of its call."""
    fake = OngoingCalls(remote=[None])
    m, sent = media(fake)
    m.remember_offer({"id": "IN1", "peerJid": "5511@c.us"})
    assert m.ring_over("IN1") and fake.hung == []
    assert states(sent) == ["NOT_ANSWERED"]             # the client stops its alert
    assert "IN1" in m._elsewhere                        # and it can still be joined
    assert not m.knows("IN1") and not m.ring_over("IN1")
    m.handle({"ev": "end", "call": "IN1", "reason": "hangup"})      # the real end, later
    assert states(sent) == ["NOT_ANSWERED"]
    m.remember_offer({"id": "IN2", "peerJid": "5511@c.us"})
    assert m.answer("IN2") and not m.ring_over("IN2") and m.in_call("IN2")


def test_a_ringing_call_whose_media_started_still_rings():
    """The relay data of the caller starts the media before the answer."""
    m, sent = media(OngoingCalls(remote=[None]))
    m.remember_offer({"id": "IN1", "peerJid": "5511@c.us"})
    m.handle({"ev": "state", "call": "IN1", "phase": 3})
    assert states(sent) == [] and m.live_call() == ""       # not busy, not silenced
    assert m.ring_over("IN1", "accepted_elsewhere")
    assert states(sent) == ["HANDLED_REMOTELY"]
    m.remember_offer({"id": "IN2", "peerJid": "5511@c.us"})
    m.handle({"ev": "state", "call": "IN2", "phase": 3})
    assert m.answer("IN2") and m.live_call() == "IN2"


def test_calls_held_elsewhere_are_remembered_within_a_bound():
    m, _ = media(FakeCalls())
    for number in range(cm.ELSEWHERE_KEPT + 3):
        m.elsewhere(f"C{number}")
    assert len(m._elsewhere) == cm.ELSEWHERE_KEPT
    assert "C2" not in m._elsewhere and "C3" in m._elsewhere


def test_hanging_up_a_call_that_just_ended_never_refuses_the_one_that_rings():
    fake = FakeCalls()
    m, _ = media(fake)
    m.remember_offer({"id": "IN1", "peerJid": "5511@c.us"})
    assert not m.hangup("") and fake.hung == []
    assert m.hangup("IN1") and fake.hung == ["IN1"]     # refused by its id, as before


def test_the_call_state_can_be_asked_while_whatsapp_reconnects():
    m, _ = media(FakeCalls())
    m.dial("5511999990000@c.us")
    s = N(client=object(), status="INITIALIZING", call_media=m, ringing_calls=calls.Pending())
    (status, body), = run(s, [("/call/status", {"callId": "OUT1"})])
    assert status == 200 and body["response"]["live"] is True


def test_joining_a_call_this_account_holds_elsewhere_answers_the_invite_held_here():
    fake = OngoingCalls(remote=[None])
    m, sent = media(fake)
    m.elsewhere("OWN")
    assert m.join_ongoing("OWN", "21@lid", "5511@c.us") == "OWN"
    assert fake.answered == ["OWN"] and fake.joined == []    # no "already in this call"
    assert states(sent)[-1] == "ACTIVE" and m.in_call("OWN")
    m.handle({"ev": "end", "call": "OWN", "reason": "hangup"})
    assert m.join_ongoing("OTHER", "2@lid", "1203@g.us") == "OTHER" and fake.joined


def test_an_invite_no_longer_held_falls_back_to_a_fresh_join():
    fake = OngoingCalls(remote=[None])
    fake.answer = lambda call_id: False
    m, _sent = media(fake)
    m.elsewhere("OWN")
    assert m.join_ongoing("OWN", "21@lid", "1203@g.us") == "OWN"
    assert fake.joined == [("OWN", "21@lid", False)] and m.in_call("OWN")


def test_everyone_a_call_that_became_a_group_call_listed_is_kept_for_its_record():
    """A private call someone was added to: its record names the people its
    roster listed (whatever their state), as WhatsApp's own call_log keeps
    them, and that list outlives the call, for whichever layer files it."""
    fake = RosterCalls()
    m, _sent = media(fake)
    m._calls["P1"] = {"id": "P1", "group": "", "state": "ACTIVE"}
    fake.people = [{"jid": "1@lid", "pn": "5511@s.whatsapp.net", "state": "connected"},
                   {"jid": "2@lid", "state": "ringing"}]
    m.report_rosters()
    fake.people = [{"jid": "1@lid", "pn": "5511@s.whatsapp.net", "state": "connected"},
                   {"jid": "3@lid", "state": "connected"}]
    m.report_rosters()
    m._calls.pop("P1")
    assert m.participants_of("P1") == ["5511@s.whatsapp.net", "2@lid", "3@lid"]
    assert m.participants_of("other") == []


def test_the_facts_of_a_finished_call_carry_its_people():
    call = {"id": "C1", "peer": "1@lid", "outgoing": True, "state": "ACTIVE"}
    assert cm.finished_info(call, "ENDED", 10.0)["participants"] == []
    assert cm.finished_info(call, "ENDED", 10.0, ["1@lid", "2@lid"])["participants"] == [
        "1@lid", "2@lid"]
    assert cm.roster_people([{"jid": "9:3@lid"}, {"state": "connected"}, "x"], ["1@lid"]) == [
        "1@lid", "9@lid"]
