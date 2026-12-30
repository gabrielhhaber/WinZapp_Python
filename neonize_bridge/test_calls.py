"""Calls: offer/end events in the client's format and the refusal."""
import asyncio
import threading
from types import SimpleNamespace as N

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

import pytest

import calls


def jid(user, server="s.whatsapp.net"):
    return N(User=user, Server=server)


def node(tag="", attrs=None, children=()):
    return N(Tag=tag, Attrs=[N(name=k, text=v) for k, v in (attrs or {}).items()],
             Nodes=list(children))


def meta(call_id="C1", creator=None, alternative=None, ts=1700000000):
    return N(callID=call_id, timestamp=ts, callCreator=creator or jid("5511999"),
             callCreatorAlt=alternative or jid(""))


def offer(data=None, **kw):
    return N(basicCallMeta=meta(**kw), data=data or node("offer", children=[node("audio")]))


def test_attribute_and_tag_search_the_descendant_nodes():
    root = node("call", {"t": "1"}, [node("offer", {"group-jid": "123@g.us"}, [node("video")])])
    assert calls.attribute(root, "group-jid") == "123@g.us"
    assert calls.attribute(root, "nothing") == ""
    assert calls.has_tag(root, "video")
    assert not calls.has_tag(node("offer", children=[node("audio")]), "video")


def test_voice_offer_becomes_the_event_the_client_reads():
    data = calls.offer_event(offer(), 1700000005.7)
    assert data == {
        "event": "offer", "state": "INCOMING_RING", "peerJid": "5511999@c.us",
        "id": "C1", "isVideo": False, "isGroup": False, "groupJid": "", "isMultiparty": False,
        "timestamp": 1700000000, "observedAt": 1700000005,
        "offerReceivedWhileOffline": False}


def test_group_video_offer_from_the_queue():
    offer_node = node("offer", {"group-jid": "123-456@g.us", "offline": "1"}, [node("video")])
    data = calls.offer_event(offer(offer_node), 1700000005)
    assert data["isVideo"] and data["isGroup"]
    assert data["groupJid"] == "123-456@g.us"
    assert data["offerReceivedWhileOffline"]


def test_caller_prefers_the_number_over_the_lid():
    lid = jid("999", "lid")
    phone = jid("5511999")
    assert calls.caller(meta(creator=lid, alternative=phone)) == "5511999@c.us"
    assert calls.caller(meta(creator=lid)) == "999@lid"
    assert calls.caller(meta(creator=phone, alternative=jid("888", "lid"))) == "5511999@c.us"


@pytest.mark.parametrize("reason, state, why", [
    ("timeout", "NOT_ANSWERED", None), ("Rejected", "REJECTED", None), ("declined", "REJECTED", None),
    ("busy", "REJECTED", "busy"), ("accepted_elsewhere", "HANDLED_REMOTELY", None), ("", "ENDED", None)])
def test_the_reason_of_a_terminate_becomes_the_state_the_client_speaks_from(reason, state, why):
    data = calls.end_event(N(basicCallMeta=meta(), reason=reason, data=node()), 1700000060)
    assert (data["state"], data.get("endReason")) == (state, why)
    assert data["event"] == ("timeout" if reason == "timeout" else "ended")


def test_end_carries_the_call_id_and_a_state_outside_the_ring():
    end = N(basicCallMeta=meta("C9"), reason="timeout", data=node("terminate"))
    data = calls.end_event(end, 1700000010)
    assert data["id"] == "C9" and data["state"] == "NOT_ANSWERED"
    assert data["state"] not in {"", "3", "8", "OFFER", "INCOMING_RING", "RINGING"}


def test_pending_refuses_the_requested_one_or_all():
    p = calls.Pending()
    p.remember("A", "creator-a", 100)
    p.remember("B", "creator-b", 101)
    assert p.to_refuse({"callId": "B"}) == ["B"]
    assert p.to_refuse({"callId": "Z"}) == []
    assert p.to_refuse({}) == ["A", "B"]
    assert p.to_refuse(None) == ["A", "B"]
    assert p.creator_of("A") == "creator-a"
    p.forget("A")
    assert p.creator_of("A") is None and p.to_refuse({}) == ["B"]


def test_pending_forgets_an_old_ring():
    p = calls.Pending()
    p.remember("old", "x", 0)
    p.remember("new", "y", calls.RING_TTL + 1)
    assert p.to_refuse({}) == ["new"]


def test_refusal_response_has_what_the_client_reads():
    response = calls.refusal_response(["A"])
    assert response["via"] == "neonize" and response["call"]["state"] == "REJECTED"


# ----------------------------------------------------------- the routes, without neonize
class FakeClient:
    def __init__(self, failure=None):
        self.rejected = []
        self.failure = failure

    def reject_call(self, source, call_id):
        if self.failure:
            raise self.failure
        self.rejected.append((source, call_id))


def run(s, requests):
    """Starts an aiohttp server with only the call routes and makes the requests."""
    async def main():
        app = web.Application()
        calls.register_routes(
            app.router, session=lambda req: s,
            ok=lambda **kw: web.json_response(kw))
        async with TestClient(TestServer(app)) as http:
            outputs = []
            for method, path, body in requests:
                response = await http.request(method, "/api/tok" + path, json=body)
                outputs.append((response.status, await response.json()))
            return outputs
    return asyncio.run(main())


def session_with_ring(failure=None):
    s = N(client=FakeClient(failure), status="CONNECTED",
          ringing_calls=calls.Pending())
    s.ringing_calls.remember("C1", "creator-1", 100)
    return s


def test_reject_calls_reject_call_with_the_creator_of_the_offer():
    s = session_with_ring()
    (status, body), = run(s, [("POST", "/call/reject", {"callId": "C1"})])
    assert status == 200 and body["status"] == "success"
    assert body["response"]["call"]["state"] == "REJECTED"
    assert s.client.rejected == [("creator-1", "C1")]
    assert s.ringing_calls.creator_of("C1") is None


def test_reject_with_an_empty_body_refuses_the_ringing_one_and_reject_call_is_the_same():
    s = session_with_ring()
    (status, _), = run(s, [("POST", "/reject-call", {})])
    assert status == 200 and s.client.rejected == [("creator-1", "C1")]


def test_rejecting_an_unknown_call_is_404_and_disconnected_is_400():
    s = session_with_ring()
    (status, body), = run(s, [("POST", "/call/reject", {"callId": "no"})])
    assert status == 404 and body["status"] == "error" and not s.client.rejected
    s.status = "CLOSED"
    (status, _), = run(s, [("POST", "/call/reject", {})])
    assert status == 400


def test_whatsmeow_error_on_refusal_is_500_and_the_call_stays_pending():
    s = session_with_ring(failure=RuntimeError("boom"))
    (status, body), = run(s, [("POST", "/call/reject", {"callId": "C1"})])
    assert status == 500 and body["status"] == "error"
    assert s.ringing_calls.creator_of("C1") == "creator-1"


def test_impossible_routes_answer_501_in_the_error_format():
    # a session without the call layer (an older neonize build): every call
    # route but reject and diagnostics answers 501
    s = session_with_ring()
    routes = calls.MEDIA_ROUTES
    outputs = run(s, [("POST", "/" + route, {}) for route in routes])
    assert len(outputs) == 9
    for status, body in outputs:
        assert status == 501 and body["status"] == "error" and body["message"]
    # a call that is still ringing is not touched by them
    assert s.ringing_calls.creator_of("C1") == "creator-1"
    # the text is not confused with a failure to initialize Chrome's VoIP
    for reason in (calls.NO_MEDIA_REASON, calls.NO_VIDEO_REASON, calls.NO_GROUP_REASON):
        assert "voip" not in reason.lower()


# ---------------------------------------- call answered on another device
def end_of(reason="", ts=1700000060, call_id="C1"):
    return N(basicCallMeta=meta(call_id, ts=ts), reason=reason, data=node("terminate"))


def test_end_without_a_reason_after_an_accept_is_answered_on_another_device():
    p = calls.Pending()
    p.remember("C1", "creator-1", 1700000000)
    p.accept("C1", 1700000010, 1700000011)          # the phone answered
    data = calls.refine_end(calls.end_event(end_of(), 1700000061), p.accepted("C1"))
    assert data["state"] == "HANDLED_REMOTELY"
    assert data["callDuration"] == 50               # 1700000060 - 1700000010


def test_end_without_a_reason_and_without_an_accept_is_still_just_an_end():
    data = calls.end_event(end_of(), 1700000061)
    assert calls.refine_end(data, None) is data
    assert data["state"] == "ENDED"


def test_the_reason_for_the_end_outweighs_the_accept():
    for reason, state in (("timeout", "NOT_ANSWERED"), ("reject", "REJECTED")):
        data = calls.end_event(end_of(reason), 1700000061)
        assert calls.refine_end(data, (1700000010, 1700000011)) is data
        assert data["state"] == state


def test_duration_uses_the_servers_clock_and_is_never_negative():
    assert calls.call_duration((100, 5000), 130, 9999) == 30
    assert calls.call_duration((0, 5000), 130, 5042) == 42      # without the server's time
    assert calls.call_duration((100, 5000), 90, 9999) == 0
    assert calls.call_duration((0, 5000), 0, 4000) == 0


def test_pending_keeps_the_accept_until_the_call_rings_again_or_it_is_old():
    p = calls.Pending()
    p.remember("A", "creator", 100)
    p.accept("A", 1, 100)
    p.forget("A")
    assert p.accepted("A") == (1, 100)      # the call layer has not told the end yet
    p.remember("A", "creator", 200)
    assert p.accepted("A") is None          # it answered the ring before this one
    p.accept("old", 1, 0)
    p.accept("new", 2, calls.RING_TTL + 1)
    assert p.accepted("old") is None and p.accepted("new") is not None


def test_diagnostics_say_what_the_call_layer_is():
    s = session_with_ring()
    (status, body), = run(s, [("GET", "/call/diagnostics", None)])
    assert status == 200
    assert body["response"] == {"engine": "neonize", "callLayer": False, "connected": True,
                                "voice": False, "video": False, "groupCalls": False,
                                "liveCall": False, "ringing": 1}


def test_diagnostics_with_a_live_call():
    media = N(live_call=lambda: "CALL1")
    assert calls.diagnostics(media, True, 0)["liveCall"] is True
    assert calls.diagnostics(media, True, 0)["voice"] is True


def test_ring_left_counts_from_the_offer_s_own_time():
    assert calls.ring_left(1000, 1000) == calls.RING_LIMIT
    assert calls.ring_left(1000, 1100) == calls.RING_LIMIT - 100
    assert calls.ring_left(1000, 1000 + 9 * 60) == 0.0       # the 9-minute ghost
    assert calls.ring_left(0, 500) == calls.RING_LIMIT          # no offer time
    assert calls.ring_left(2000, 1000) == calls.RING_LIMIT      # a clock ahead of ours


class Media:
    """No hangup(): the end of a ring must send nothing to WhatsApp."""

    def __init__(self, state):
        self.state, self.over = state, []

    def ring_over(self, call_id):
        if self.state != "INCOMING_RING":
            return False
        self.over.append(call_id)
        return True


def test_only_a_call_still_ringing_unanswered_stops_ringing():
    ringing, pending = Media("INCOMING_RING"), calls.Pending()
    pending.remember("C1", "creator", 1000)
    assert calls.drop_if_unanswered(ringing, "C1", pending) and ringing.over == ["C1"]
    assert pending.to_refuse({}) == []              # a blank refusal no longer reaches it
    for state in ("ACTIVE", "CONNECTING", "ENDED"):
        media = Media(state)
        assert not calls.drop_if_unanswered(media, "C1") and media.over == []
    assert not calls.drop_if_unanswered(None, "C1")


def ended(state="ENDED", video=False, observed=1000):
    return {"state": state, "isVideo": video, "observedAt": observed, "id": "C1",
            "peerJid": "5511@c.us", "groupJid": "", "timestamp": observed}


def test_a_call_answered_here_is_completed_not_canceled():
    answered = {"at": 640.0, "video": True}
    assert calls.answered_outcome(ended(), answered) == ("Completed", 360, True)
    assert calls.answered_outcome(ended(video=True), {"at": 990.0, "video": False}) == (
        "Completed", 10, True)
    assert calls.answered_outcome(ended(), None) is None
    # a call rejected or missed was not answered here, whatever is remembered
    assert calls.answered_outcome(ended("REJECTED"), answered) is None
    assert calls.answered_outcome(ended("NOT_ANSWERED"), answered) is None


def test_record_end_writes_the_answered_call_as_completed(monkeypatch):
    stored = []
    monkeypatch.setattr(calls, "call_chat", lambda db, meta, group: "5511@s.whatsapp.net")
    monkeypatch.setattr(calls.system_messages, "store_and_emit",
                        lambda s, chat, w, now: stored.append(w) or True)
    s = N(me="5599@s.whatsapp.net", lid="", db=None)
    e = N(basicCallMeta=None)
    assert calls.record_end(s, e, ended(), True, 1000, {"at": 640.0, "video": True})
    w = stored[0]
    assert (w["callOutcome"], w["callDuration"], w["isVideoCall"]) == ("Completed", 360, True)
    # without the answer it stays what it was: the caller gave up
    assert calls.record_end(s, e, ended(), True, 1000)
    assert stored[1]["callOutcome"] == "Canceled"


def test_a_group_call_without_a_group_is_still_multiparty():
    offer_node = node("offer", {}, [node("group_info", {}, [node("user")])])
    data = calls.offer_event(offer(offer_node), 1700000005)
    assert data["isMultiparty"] and not data["isGroup"]


def group_offer_data():
    offer_node = node("offer", {"group-jid": "1203@g.us"}, [node("video"), node("group_info")])
    return calls.offer_event(offer(offer_node), 1700000005)


def test_the_end_of_a_group_call_keeps_the_group_of_its_offer():
    ended = calls.end_event(end_of(), 1700000100)
    assert ended["groupJid"] == "" and not ended["isVideo"]     # what <terminate> says
    fixed = calls.with_offer(ended, {"groupJid": "1203@g.us", "isVideo": True})
    assert fixed["groupJid"] == "1203@g.us" and fixed["isGroup"] and fixed["isVideo"]
    assert calls.with_offer(ended, None) is ended
    private = calls.with_offer(ended, {"groupJid": "", "isVideo": False})
    assert private["groupJid"] == "" and not private["isGroup"]


def test_the_offer_outlives_the_ring_for_a_long_group_call():
    p = calls.Pending()
    p.remember("C1", "creator-1", 1700000000, group_offer_data())
    p.remember("C2", "creator-2", 1700000000 + calls.RING_TTL + 1)    # sweeps old rings
    assert p.creator_of("C1") is None
    assert p.offer_of("C1") == {"groupJid": "1203@g.us", "isVideo": True, "isMultiparty": True}
    p.forget("C1")
    assert p.offer_of("C1") is None
    p.remember("C3", "creator-3", 1700000000)
    assert p.offer_of("C3") is None                                    # no offer given


def test_a_missed_group_call_is_recorded_in_the_group_not_with_the_caller(monkeypatch):
    stored = []
    monkeypatch.setattr(calls.system_messages, "store_and_emit",
                        lambda s, chat, w, now: stored.append((chat, w)) or True)
    db = N(chat_exists=lambda jid: True)
    s = N(me="5599@s.whatsapp.net", lid="", db=db)
    p = calls.Pending()
    p.remember("C1", "creator-1", 1700000000, group_offer_data())
    e = end_of(reason="timeout")
    data = calls.with_offer(calls.end_event(e, 1700000060), p.offer_of("C1"))
    assert calls.record_end(s, e, data, True, 1700000060)
    chat, w = stored[0]
    assert chat == "1203@g.us"
    assert w["callOutcome"] == "Missed" and w["isVideoCall"] is True


class FakeMedia:
    def __init__(self, failure=None):
        self.hung_up = []
        self.failure = failure

    def hangup(self, call_id=""):
        if self.failure:
            raise self.failure
        self.hung_up.append(call_id)
        return True


def test_ending_a_call_works_while_the_socket_is_down():
    # a network drop in the middle of a call used to answer 400 "Disconnected"
    # to call/end and call/ensure-ended, and the call could not be ended
    s = N(client=None, status="CLOSED", ringing_calls=calls.Pending(), call_media=FakeMedia())
    outputs = run(s, [("POST", "/call/end", {"callId": "C1"}),
                      ("POST", "/call/ensure-ended", {"callId": "C1"})])
    assert [status for status, _ in outputs] == [200, 200]
    assert s.call_media.hung_up == ["C1", "C1"]
    assert outputs[0][1]["response"]["ended"] is True


def test_a_local_hangup_failure_while_disconnected_is_not_an_error():
    s = N(client=None, status="CLOSED", ringing_calls=calls.Pending(),
          call_media=FakeMedia(RuntimeError("no socket")))
    (status, body), = run(s, [("POST", "/call/end", {"callId": "C1"})])
    assert status == 200 and body["response"]["ended"] is False


@pytest.mark.parametrize("available, told, body, status", [
    (True, True, {"callId": "C1", "muted": True}, 200),
    (True, False, {"callId": "C1", "muted": True}, 500),            # WhatsApp did not take it
    (True, LookupError("over"), {"callId": "C1", "muted": True}, 409),
    (False, True, {"callId": "C1", "muted": True}, 501),
    (True, True, {"callId": "C1", "muted": "yes"}, 400),
])
def test_the_route_that_tells_the_microphone_state(available, told, body, status):
    def set_muted(call_id, muted):
        if isinstance(told, Exception):
            raise told
        return told
    s = N(client=N(connected=True), status="CONNECTED", ringing_calls=calls.Pending(),
          call_media=N(mute_available=lambda: available, set_muted=set_muted))
    (answer, _), = run(s, [("POST", "/call/mute", body)])
    assert answer == status


def test_the_other_call_routes_still_need_the_connection():
    s = N(client=None, status="CLOSED", ringing_calls=calls.Pending(), call_media=FakeMedia())
    (status, _), = run(s, [("POST", "/call/accept", {"callId": "C1"})])
    assert status == 400


def test_the_end_of_a_group_call_placed_here_keeps_the_group_and_is_ours():
    data = {**ended(), "peerJid": "75db@lid", "isGroup": False, "outgoing": False}
    done = calls.with_placed_group(data, {"groupJid": "1203@g.us", "isVideo": True})
    assert (done["peerJid"], done["groupJid"], done["isGroup"]) == ("1203@g.us", "1203@g.us", True)
    assert done["outgoing"] is True and done["isVideo"] is True
    # not a group call placed here: the end stays what the native layer said
    assert calls.with_placed_group(data, None) is data
    assert calls.with_placed_group(data, {"groupJid": ""}) is data


def test_record_end_does_not_file_the_call_this_client_placed(monkeypatch):
    stored = []
    monkeypatch.setattr(calls, "call_chat", lambda db, meta, group: "75db@lid")
    monkeypatch.setattr(calls.system_messages, "store_and_emit",
                        lambda s, chat, w, now: stored.append(w) or True)
    s = N(me="5599@s.whatsapp.net", lid="", db=None)
    mine = calls.with_placed_group(ended(), {"groupJid": "1203@g.us"})
    assert not calls.record_end(s, N(basicCallMeta=None), mine, False, 1000)
    assert stored == []


def test_the_lobby_names_the_group_of_an_invitation_that_came_without_one():
    assert calls.lobby_group({"groupJid": "1203@g.us"}) == "1203@g.us"
    assert calls.lobby_group({"groupJid": ""}) == ""
    assert calls.lobby_group({"groupJid": "5511@s.whatsapp.net"}) == ""
    assert calls.lobby_group(None) == ""


def test_the_group_found_by_the_lobby_reaches_every_place_that_remembers_the_call():
    pending = calls.Pending()
    pending.remember("C1", "100:2@lid", 1000, {"groupJid": "", "isVideo": False})
    seen = []

    class Media:
        ongoing_calls = None

        def lobby(self, call_id, creator):
            seen.append((call_id, creator))
            return {"groupJid": "1203@g.us"}

        def set_call_group(self, call_id, group):
            seen.append(("group", call_id, group))

    media = Media()
    creator = N(User="100", Device=2, Server="lid")
    emitted = []
    s = N(ringing_calls=pending, name="main", emit=lambda e, p: emitted.append((e, p["data"])))
    assert calls.resolve_multiparty_group(s, media, {"id": "C1", "isVideo": False}, creator) == "1203@g.us"
    assert emitted == [("incomingcall", {"id": "C1", "isVideo": False, "event": "group_named",
                                         "groupJid": "1203@g.us", "isGroup": True})]
    assert seen == [("C1", "100:2@lid"), ("group", "C1", "1203@g.us")]
    assert pending.offer_of("C1")["groupJid"] == "1203@g.us"
    assert media.ongoing_calls.get("C1")["chat"] == "1203@g.us"


def test_a_lobby_that_fails_leaves_the_call_as_it_was():
    pending = calls.Pending()
    pending.remember("C1", "100@lid", 1000, {"groupJid": ""})

    class Media:
        def lobby(self, call_id, creator):
            raise OSError("down")

    s = N(ringing_calls=pending)
    assert calls.resolve_multiparty_group(
        s, Media(), {"id": "C1"}, N(User="100", Device=0, Server="lid")) == ""
    assert pending.offer_of("C1")["groupJid"] == ""


def test_a_lobby_answer_that_comes_after_the_call_ended_registers_nothing():
    pending = calls.Pending()                      # the end already forgot the call

    class Media:
        ongoing_calls = None

        def lobby(self, call_id, creator):
            return {"groupJid": "1203@g.us"}

        def set_call_group(self, call_id, group):
            raise AssertionError("a dead call must not be touched")

    media = Media()
    s = N(ringing_calls=pending)
    assert calls.resolve_multiparty_group(
        s, media, {"id": "C1"}, N(User="100", Device=0, Server="lid")) == ""
    assert media.ongoing_calls is None


def finished(**over):
    info = {"id": "C1", "peer": "5511@s.whatsapp.net", "outgoing": False, "video": False,
            "group": "", "state": "ENDED", "activeAt": None, "endedAt": 1000.0}
    info.update(over)
    return info


def test_a_call_that_became_active_is_completed_with_its_duration():
    assert calls.finished_outcome(finished(activeAt=640.0)) == ("Completed", 360)
    assert calls.finished_outcome(finished(activeAt=640.0, outgoing=True)) == ("Completed", 360)


def test_a_call_placed_here_and_not_answered_says_how_it_ended():
    placed = {"outgoing": True}
    assert calls.finished_outcome(finished(state="NOT_ANSWERED", **placed)) == ("Missed", 0)
    assert calls.finished_outcome(finished(state="REJECTED", **placed)) == ("Rejected", 0)
    assert calls.finished_outcome(finished(state="ENDED", **placed)) == ("Canceled", 0)
    assert calls.finished_outcome(finished(state="FAILED", **placed)) is None


def test_a_received_call_never_answered_here_is_left_to_record_end():
    assert calls.finished_outcome(finished(state="ENDED")) is None
    assert calls.finished_outcome(finished(state="NOT_ANSWERED")) is None


def test_the_peer_chat_is_the_one_that_exists_and_the_number_first():
    class Db:
        def __init__(self, *chats):
            self.chats = chats

        def chat_exists(self, jid):
            return jid in self.chats

    phone = lambda lid: "5511@s.whatsapp.net"
    assert calls.peer_chat(Db("75db@lid"), "75db@lid", phone) == "75db@lid"
    assert calls.peer_chat(Db(), "75db@lid", phone) == "5511@s.whatsapp.net"
    assert calls.peer_chat(Db(), "5511@s.whatsapp.net", None) == "5511@s.whatsapp.net"


def test_record_finished_files_the_call_placed_here_as_mine(monkeypatch):
    stored = []
    monkeypatch.setattr(calls.system_messages, "store_and_emit",
                        lambda s, chat, w, now: stored.append((chat, w)) or True)
    s = N(me="5599@s.whatsapp.net", lid="", db=N(chat_exists=lambda jid: True))
    assert calls.record_finished(s, finished(outgoing=True, activeAt=900.0, video=True), 1000)
    chat, w = stored[0]
    assert chat == "5511@s.whatsapp.net" and w["fromMe"] and w["id"]["fromMe"]
    assert w["id"]["_serialized"].startswith("true_")
    assert (w["callOutcome"], w["callDuration"], w["isVideoCall"]) == ("Completed", 100, True)


def test_record_finished_tells_the_phone_after_filing_the_call(monkeypatch):
    order = []
    monkeypatch.setattr(calls.system_messages, "store_and_emit",
                        lambda s, chat, w, now: order.append("chat") or True)
    monkeypatch.setattr(calls.call_log_sync, "publish",
                        lambda s, info, outcome, duration: order.append(
                            ("phone", outcome, duration)) or False)
    s = N(me="5599@s.whatsapp.net", lid="7@lid", db=N(chat_exists=lambda jid: True))
    assert calls.record_finished(s, finished(outgoing=True, activeAt=900.0), 1000)
    assert order == ["chat", ("phone", "Completed", 100)]
    # nothing filed in a chat (a broadcast peer): the phone still gets its record
    order.clear()
    assert not calls.record_finished(
        s, finished(outgoing=True, activeAt=900.0, peer="status@broadcast"), 1000)
    assert order == [("phone", "Completed", 100)]


def test_record_finished_files_a_group_call_in_the_group(monkeypatch):
    stored = []
    monkeypatch.setattr(calls.system_messages, "store_and_emit",
                        lambda s, chat, w, now: stored.append((chat, w)) or True)
    s = N(me="5599@s.whatsapp.net", lid="", db=N(chat_exists=lambda jid: False))
    info = finished(outgoing=True, activeAt=900.0, group="1203@g.us", peer="1203@g.us")
    assert calls.record_finished(s, info, 1000)
    assert stored[0][0] == "1203@g.us"


def test_record_finished_ignores_what_has_no_record():
    s = N(me="5599@s.whatsapp.net", lid="", db=None)
    assert not calls.record_finished(s, finished(state="ENDED"), 1000)
    assert not calls.record_finished(s, finished(id="", activeAt=1.0), 1000)


def test_record_finished_does_not_name_the_group_as_the_caller(monkeypatch):
    stored = []
    monkeypatch.setattr(calls.system_messages, "store_and_emit",
                        lambda s, chat, w, now: stored.append(w) or True)
    s = N(me="5599@s.whatsapp.net", lid="9@lid", db=N(chat_exists=lambda jid: False))
    info = finished(activeAt=900.0, group="1203@g.us", peer="1203@g.us")
    assert calls.record_finished(s, info, 1000)
    assert stored[0]["callCreator"] == ""


def test_record_finished_leaves_out_a_call_of_this_account_seen_as_received():
    s = N(me="5599@s.whatsapp.net", lid="9@lid", db=N(chat_exists=lambda jid: True))
    assert not calls.record_finished(s, finished(activeAt=900.0, peer="5599@s.whatsapp.net"), 1000)


def test_peer_chat_drops_the_device_of_the_peer():
    db = N(chat_exists=lambda jid: False)
    assert calls.peer_chat(db, "5511:12@s.whatsapp.net", None) == "5511@s.whatsapp.net"


def test_the_end_of_a_call_placed_here_is_ours_and_names_who_was_called():
    """WhatsApp's <terminate> names the creator: for a call placed here, this
    account. Told as a received call, the client wrote it over the call's
    peer and the record landed in the user's own chat."""
    mine = {"5599@c.us", "81@lid"}
    data = {**ended(), "peerJid": "81@lid", "isGroup": False, "outgoing": False}
    done = calls.with_own_call(data, mine, "5511999990000@s.whatsapp.net")
    assert done["outgoing"] is True and done["peerJid"] == "5511999990000@c.us"
    # placed from another device of this account: no peer, never this account
    assert calls.with_own_call(data, mine, "")["peerJid"] == ""
    # someone else's call, a group's, one already ours: as it came
    other = {**data, "peerJid": "69@lid"}
    assert calls.with_own_call(other, mine, "x@c.us") is other
    group = {**data, "isGroup": True}
    assert calls.with_own_call(group, mine, "x@c.us") is group


def test_an_offer_created_by_this_account_is_from_another_of_its_devices():
    own = meta(creator=jid("21", "lid"), alternative=jid("5511888"))
    assert calls.from_this_account(own, "5511888@s.whatsapp.net", "21@lid")
    assert calls.from_this_account(meta(creator=jid("21", "lid")), "", "21:3@lid")
    assert calls.from_this_account(meta(creator=jid("5", "lid"), alternative=jid("5511888")),
                                   "5511888@s.whatsapp.net", "")
    assert not calls.from_this_account(meta(), "5511888@s.whatsapp.net", "21@lid")
    assert not calls.from_this_account(meta(creator=jid("")), "", "")      # not known yet


def test_the_offer_of_another_device_only_becomes_a_call_to_join():
    import ongoing_calls

    class Media:
        def __init__(self):
            self.away = []

        def elsewhere(self, call_id):
            self.away.append(call_id)

    media = Media()
    s = N(call_media=media)
    data = {"id": "OWN", "peerJid": "5511888@c.us", "groupJid": "", "isGroup": False,
            "isMultiparty": True, "isVideo": False}
    calls.own_device_offer(s, data, jid("21", "lid"))
    assert media.away == ["OWN"]
    assert ongoing_calls.known(media).get("OWN")["chat"] == "5511888@c.us"
    calls.own_device_offer(N(call_media=None), data, jid("21", "lid"))     # no call layer


def test_a_call_offered_during_one_held_here_rings_and_leaves_that_one_alone(monkeypatch):
    from neonize import events
    from call_media import CallMedia

    now = 1700000001
    handlers, emitted, ended = {}, [], []
    client = N(event=lambda event: lambda callback: handlers.setdefault(event, callback))
    media = CallMedia("test", N(answer=lambda _: True, hangup=lambda i: ended.append(i) or True,
                                read_audio=lambda *_: None), lambda key, value: None, lambda lid: "")
    media.handle({"ev": "incoming", "call": "first", "peer": "5511777@s.whatsapp.net"})
    assert media.answer("first")
    session = N(name="test", emit=lambda key, value: emitted.append((key, value["data"]["id"])),
                me="5511888@s.whatsapp.net", lid="", call_media=media)
    monkeypatch.setattr(calls.time, "time", lambda: now)
    monkeypatch.setattr(calls.threading, "Timer", lambda *args: N(start=lambda: None))
    calls.register_events(client, session)
    media.handle({"ev": "incoming", "call": "waiting", "peer": "5511999@s.whatsapp.net"})
    handlers[events.CallOfferEv](client, offer(call_id="waiting"))

    assert emitted == [("incomingcall", "waiting"), ("callstate", "waiting")]
    assert media.live_call() == "first"
    assert media.hangup() and ended == ["first"]        # never the one that waits
    media.handle({"ev": "end", "call": "first", "reason": ""})
    assert media.answer("waiting") and media.live_call() == "waiting"
    media.close()


def test_a_call_on_another_device_keeps_a_second_offer_quiet(monkeypatch):
    from neonize import events

    now = 1700000001
    handlers, emitted, ignored = {}, [], []
    client = N(event=lambda event: lambda callback: handlers.setdefault(event, callback))
    media = N(live_call=lambda: "", answered_here=lambda _: None, elsewhere=ignored.append)
    session = N(name="test", emit=lambda key, value: emitted.append(key),
                me="5511888@s.whatsapp.net", lid="", call_media=media)
    monkeypatch.setattr(calls.time, "time", lambda: now)
    timers = []
    monkeypatch.setattr(calls.threading, "Timer", lambda *args: timers.append(args))
    calls.register_events(client, session)
    answered = meta("phone-call", creator=jid("5511999"))
    setattr(answered, "from", jid("5511888"))
    handlers[events.CallAcceptEv](client, N(basicCallMeta=answered))
    handlers[events.CallOfferEv](client, offer(call_id="waiting"))

    assert emitted == []
    assert ignored == ["waiting"]
    assert timers == []
    assert session.ringing_calls.to_refuse({"callId": "waiting"}) == []
    session.ringing_calls.forget("phone-call")
    assert not session.ringing_calls.is_busy_elsewhere("waiting", now)


@pytest.mark.parametrize("accept_first", [True, False])
def test_a_call_answered_and_over_on_the_phone_lets_the_next_one_ring(monkeypatch, accept_first):
    """The CallAccept can come 100 ms after the "accepted_elsewhere" end: it
    marked the account busy with a call whose end had already passed, and
    nothing rang here for 2 hours (2026-12-28)."""
    from neonize import events

    now = 1700000001
    handlers, emitted = {}, []
    client = N(event=lambda event: lambda callback: handlers.setdefault(event, callback))
    media = N(live_call=lambda: "", answered_here=lambda _: None, elsewhere=lambda _: None,
              placed_peer=lambda _: "", placed_group=lambda _: None,
              remember_offer=lambda data, creator="": None)
    session = N(name="test", emit=lambda key, value: emitted.append((key, value["data"]["id"])),
                me="5511888@s.whatsapp.net", lid="", call_media=media)
    monkeypatch.setattr(calls.time, "time", lambda: now)
    monkeypatch.setattr(calls.threading, "Timer", lambda *args: N(daemon=False, start=lambda: None))
    monkeypatch.setattr(calls.ongoing_calls, "remember_offer", lambda *args: None)
    monkeypatch.setattr(calls, "record_end", lambda *args: None)
    calls.register_events(client, session)
    handlers[events.CallOfferEv](client, offer(call_id="first", ts=now))
    answered = meta("first", creator=jid("5511999"))
    setattr(answered, "from", jid("5511888"))
    order = [
        lambda: handlers[events.CallAcceptEv](client, N(basicCallMeta=answered)),
        lambda: handlers[events.CallTerminateEv](
            client, N(basicCallMeta=meta("first"), reason="accepted_elsewhere", data=node())),
    ]
    for step in order if accept_first else reversed(order):
        step()
    handlers[events.CallOfferEv](client, offer(call_id="second", ts=now))
    assert ("incomingcall", "second") in emitted


@pytest.mark.parametrize("answered_here, rings_first, ends", [
    (False, True, True),        # answered on the phone while it rang here
    (True, True, False),        # the call this client is in
    (False, False, False),      # a call that never rang here must not start ringing
])
def test_an_offer_of_a_call_that_is_over_ends_the_ring(monkeypatch, answered_here, rings_first, ends):
    """The notice that another device answered can come shaped as an offer: it
    rang the call again instead of ending it."""
    from neonize import events

    now = 1700000001
    handlers, emitted, recorded = {}, [], []
    client = N(event=lambda event: lambda callback: handlers.setdefault(event, callback))
    over = []
    # the media of a call can start while it still rings: live_call names it
    media = N(live_call=lambda: "C1" if rings_first else "",
              ring_over=lambda call_id, reason: over.append((call_id, reason)) or True,
              elsewhere=lambda _: None, placed_peer=lambda _: "",
              answered_here=lambda _: {"at": now, "video": False} if answered_here else None,
              placed_group=lambda _: None, remember_offer=lambda data, creator="": None)
    session = N(name="test", me="5511888@s.whatsapp.net", lid="", call_media=media,
                emit=lambda key, value: emitted.append((key, value["data"]["state"])))
    monkeypatch.setattr(calls.time, "time", lambda: now)
    monkeypatch.setattr(calls.threading, "Timer", lambda *args: N(daemon=False, start=lambda: None))
    monkeypatch.setattr(calls.ongoing_calls, "remember_offer", lambda *args: None)
    monkeypatch.setattr(calls, "record_end", lambda s, e, data, was_ringing, *a: recorded.append(
        (data["state"], was_ringing)))
    calls.register_events(client, session)
    if rings_first:
        handlers[events.CallOfferEv](client, offer(ts=now))
        emitted.clear()
    notice = node("offer", {"is_call_ended": "1", "terminate_reason": "accepted_elsewhere"})
    handlers[events.CallOfferEv](client, offer(notice, ts=now))
    assert emitted == ([("incomingcall", "HANDLED_REMOTELY"), ("callstate", "HANDLED_REMOTELY")]
                       if ends else [])
    assert recorded == ([("HANDLED_REMOTELY", True)] if ends else [])
    assert over == ([("C1", "accepted_elsewhere")] if ends else [])
    if ends:
        assert session.ringing_calls.creator_of("C1") is None


def phone_session(monkeypatch, now, **media):
    """(handlers by event, emitted, timers) of a session wired with stubs."""
    from neonize import events

    handlers, emitted, timers = {}, [], []
    client = N(event=lambda event: lambda callback: handlers.setdefault(event, callback))
    session = N(name="test", me="5511888@s.whatsapp.net", lid="",
                emit=lambda key, value: emitted.append((key, value["data"]["id"], value["data"]["state"])),
                call_media=N(**{"live_call": lambda: "", "answered_here": lambda _: None,
                                "elsewhere": lambda _: None, "placed_peer": lambda _: "",
                                "placed_group": lambda _: None, "ring_over": lambda *_: True,
                                "knows": lambda _: False,
                                "remember_offer": lambda data, creator="": None, **media}))
    monkeypatch.setattr(calls.time, "time", lambda: now)
    monkeypatch.setattr(calls.threading, "Timer", lambda *args: timers.append(args) or N(start=lambda: None))
    monkeypatch.setattr(calls.ongoing_calls, "remember_offer", lambda *args: None)
    monkeypatch.setattr(calls, "record_end", lambda *args: None)
    calls.register_events(client, session)
    return N(offer=lambda e: handlers[events.CallOfferEv](client, e),
             accept=lambda e: handlers[events.CallAcceptEv](client, e)), emitted, timers


def phone_accept(call_id):
    answered = meta(call_id, creator=jid("5511999"))
    setattr(answered, "from", jid("5511888"))
    return N(basicCallMeta=answered, data=node("accept"))


@pytest.mark.parametrize("accept_first", [True, False])
def test_a_call_left_to_the_phone_and_over_lets_the_next_one_ring(monkeypatch, accept_first):
    """It arrived during a call of the phone, so it never rang here: its notice was
    ignored, and the phone's CallAccept kept the next calls quiet for 10 minutes."""
    now, kept = 1700000001, []
    send, emitted, _ = phone_session(monkeypatch, now, elsewhere=kept.append)
    send.accept(phone_accept("phone"))
    send.offer(offer(call_id="left", ts=now))
    assert kept == ["left"] and emitted == []
    send.offer(offer(node("offer", {"is_call_ended": "1"}), call_id="phone", ts=now))
    notice = node("offer", {"is_call_ended": "1", "terminate_reason": "accepted_elsewhere"})
    steps = [lambda: send.accept(phone_accept("left")),
             lambda: send.offer(offer(notice, call_id="left", ts=now))]
    for step in steps if accept_first else reversed(steps):
        step()
    send.offer(offer(call_id="next", ts=now))
    assert ("incomingcall", "next", "INCOMING_RING") in emitted


@pytest.mark.parametrize("answered_here", [False, True])
def test_the_ring_ends_when_only_the_phones_answer_arrives(monkeypatch, answered_here):
    now, answered, over = 1700000001, [None], []
    send, emitted, timers = phone_session(
        monkeypatch, now, answered_here=lambda _: answered[0],
        ring_over=lambda *args: over.append(args))
    send.offer(offer(ts=now))
    timers.clear()
    emitted.clear()
    send.accept(phone_accept("C1"))
    (wait, end_ring, args), = timers
    assert wait == calls.ACCEPT_SETTLE and emitted == []    # its end may still come by itself
    if answered_here:
        answered[0] = {"at": now, "video": False}
    end_ring(*args)
    assert over == ([] if answered_here else [("C1", "accepted_elsewhere")])
    assert emitted == ([] if answered_here else [("incomingcall", "C1", "HANDLED_REMOTELY"),
                                                 ("callstate", "C1", "HANDLED_REMOTELY")])
    emitted.clear()
    end_ring(*args)
    assert emitted == []                                    # said once


@pytest.mark.parametrize("known, ends", [
    (True, False),      # Answer was pressed here a moment before: the call runs here
    (False, True),      # the call layer never held it: the client still has to be told
])
def test_a_ring_the_call_layer_does_not_end_is_over_only_if_it_does_not_run_here(
        monkeypatch, known, ends):
    now = 1700000001
    send, emitted, timers = phone_session(
        monkeypatch, now, ring_over=lambda *_: False, knows=lambda _: known)
    send.offer(offer(ts=now))
    timers.clear()
    emitted.clear()
    send.accept(phone_accept("C1"))
    (_, end_ring, args), = timers
    assert end_ring(*args) is ends
    assert bool(emitted) is ends


def test_the_phones_answer_does_not_end_the_ring_of_a_call_offered_again(monkeypatch):
    now = 1700000001
    send, emitted, timers = phone_session(monkeypatch, now)
    send.offer(offer(ts=now))
    timers.clear()
    send.accept(phone_accept("C1"))
    (_, end_ring, args), = timers
    send.offer(offer(ts=now))       # left on the phone and invited again
    emitted.clear()
    assert end_ring(*args) is False
    assert emitted == []


def test_the_ringing_calls_survive_two_threads():
    """A timer ends rings while offers arrive: a dict changed during the loop that
    prunes it raised, and that call did not ring."""
    pending, errors, stop = calls.Pending(), [], threading.Event()

    def end_rings():
        while not stop.is_set():
            for i in range(50):
                pending.accept(f"C{i}", 0, 1)
                pending.forget(f"C{i}")

    def offers():
        try:
            for n in range(4000):
                pending.remember(f"C{n % 50}", "caller", 1, {"groupJid": ""})
                pending.to_refuse({})
        except RuntimeError as e:
            errors.append(e)

    ender = threading.Thread(target=end_rings)
    ender.start()
    try:
        offers()
    finally:
        stop.set()
        ender.join()
    assert errors == []


def test_the_phones_answer_to_a_call_that_does_not_ring_here_waits_for_nothing(monkeypatch):
    send, _, timers = phone_session(monkeypatch, 1700000001)
    send.accept(phone_accept("C1"))
    assert timers == []


def test_only_an_ended_offer_has_an_end_reason():
    assert calls.ended_offer_reason(offer()) == ""
    assert calls.ended_offer_reason(offer(node("offer", {"is_call_ended": "0"}))) == ""
    assert calls.ended_offer_reason(offer(node("offer", {"is_call_ended": "1"}))) == "ended"
    assert calls.ended_offer_reason(
        offer(node("offer", {"terminate_reason": "timeout"}))) == "timeout"


def test_calls_that_are_over_are_remembered_within_a_bound_and_until_offered_again():
    pending = calls.Pending()
    for number in range(calls.ENDED_KEPT + 5):
        pending.over(f"C{number}")
    assert len(pending._ended) == calls.ENDED_KEPT and "C0" not in pending._ended
    last = f"C{calls.ENDED_KEPT + 4}"
    pending.remember(last, "creator", 1000)         # the same call offered again
    assert pending.to_refuse({}) == [last]
    pending.remember_remote_call(last, 1000)
    assert pending.is_busy_elsewhere("other", 1001)


def test_a_received_offer_hands_its_creator_to_both_call_layers(monkeypatch):
    """The lobby query of a call that later becomes a group call names its
    creator's device exactly as the offer did: the handler must pass it on."""
    from neonize import events

    now = 1700000001
    handlers, offers, filed = {}, [], []
    client = N(event=lambda event: lambda callback: handlers.setdefault(event, callback))
    media = N(live_call=lambda: "", elsewhere=lambda _: None,
              remember_offer=lambda data, creator="": offers.append((data["id"], creator)))
    session = N(name="test", emit=lambda key, value: None,
                me="5511888@s.whatsapp.net", lid="", call_media=media)
    monkeypatch.setattr(calls.time, "time", lambda: now)
    monkeypatch.setattr(calls.threading, "Timer", lambda *args: N(daemon=False, start=lambda: None))
    monkeypatch.setattr(calls.ongoing_calls, "remember_offer",
                        lambda m, call_id, creator, data: filed.append((call_id, creator)))
    calls.register_events(client, session)
    creator = N(User="77", Server="lid", Device=3)
    handlers[events.CallOfferEv](client, offer(call_id="IN", creator=creator, ts=now))

    assert offers == [("IN", "77:3@lid")]
    assert filed == [("IN", creator)]


def test_an_unconfirmed_outgoing_phone_call_expires_if_no_end_arrives():
    pending = calls.Pending()
    pending.remember_remote_call("phone", 1000, calls.RING_LIMIT)
    assert not pending.is_busy_elsewhere("phone", 1001)
    assert pending.is_busy_elsewhere("second", 1001)
    assert not pending.is_busy_elsewhere("second", 1000 + calls.RING_LIMIT)


def test_a_duplicate_offer_does_not_shorten_a_confirmed_remote_call():
    pending = calls.Pending()
    pending.remember_remote_call("phone", 1000)
    pending.remember_remote_call("phone", 1001, calls.RING_LIMIT)
    assert pending.is_busy_elsewhere("second", 1001 + calls.RING_LIMIT)
def test_a_call_that_became_a_group_call_is_filed_with_its_people(monkeypatch):
    """Both layers that file a call record name the people a group roster of
    the call listed, as WhatsApp Web's callParticipants ([{participant}])."""
    stored = []
    monkeypatch.setattr(calls.system_messages, "store_and_emit",
                        lambda s, chat, w, now: stored.append(w) or True)
    monkeypatch.setattr(calls.call_log_sync, "publish", lambda *a: False)
    s = N(me="5599@s.whatsapp.net", lid="", db=N(chat_exists=lambda jid: True))
    people = ["5599@s.whatsapp.net", "5511@s.whatsapp.net", "7@lid"]
    assert calls.record_finished(
        s, finished(outgoing=True, activeAt=900.0, participants=people), 1000)
    assert stored[0]["callParticipants"] == [
        {"participant": "5599@c.us"}, {"participant": "5511@c.us"}, {"participant": "7@lid"}]

    monkeypatch.setattr(calls, "call_chat", lambda db, meta, group: "5511@s.whatsapp.net")
    s.call_media = N(participants_of=lambda call_id: people if call_id == "C1" else [])
    assert calls.record_end(s, N(basicCallMeta=None), ended(), True, 1000,
                            {"at": 640.0, "video": False})
    assert [p["participant"] for p in stored[1]["callParticipants"]] == [
        "5599@c.us", "5511@c.us", "7@lid"]


def test_a_plain_call_record_lists_no_participants():
    w = calls.system_messages.call_record(
        call_id="C1", chat_w="5511@c.us", creator_w="5511@c.us", outcome="Missed",
        video=False, ts=1)
    assert "callParticipants" not in w


def test_a_multiparty_call_without_a_known_group_is_not_filed_as_a_private_call(monkeypatch):
    """A developers' group call, replayed after the app had been closed, was
    recorded as a missed call in the caller's private chat (2026-12-01)."""
    stored = []
    monkeypatch.setattr(calls.system_messages, "store_and_emit",
                        lambda s, chat, w, now: stored.append((chat, w)) or True)
    s = N(me="5599@s.whatsapp.net", lid="", db=N(chat_exists=lambda jid: True))
    e = end_of(reason="timeout")
    p = calls.Pending()
    offer_node = node("offer", {}, [node("group_info", {}, [node("user")])])
    p.remember("C1", "creator-1", 1700000000, calls.offer_event(offer(offer_node), 1700000005))
    offer_data = p.offer_of("C1")
    assert offer_data["isMultiparty"]
    data = calls.with_offer(calls.end_event(e, 1700000060), offer_data)
    assert calls.group_unknown(offer_data, data)
    assert not calls.record_end(s, e, data, True, 1700000060, offer=offer_data)
    assert stored == []
    # once the lobby named the group, the call goes to the group as before
    assert p.set_group("C1", "1203@g.us")
    named = calls.with_offer(calls.end_event(e, 1700000060), p.offer_of("C1"))
    assert not calls.group_unknown(p.offer_of("C1"), named)
    assert calls.record_end(s, e, named, True, 1700000060, offer=p.offer_of("C1"))
    assert stored[0][0] == "1203@g.us"
    # a one-to-one call, or a call nobody remembers, is filed as before
    assert not calls.group_unknown(None, data)
    assert not calls.group_unknown({"groupJid": "", "isVideo": False, "isMultiparty": False}, data)
