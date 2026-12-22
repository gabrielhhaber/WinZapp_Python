"""One bridge.log line per call event, with the real neonize messages: which
event came, of which call, and nothing that identifies anyone."""
import logging

import pytest

pb = pytest.importorskip("neonize.proto.Neonize_pb2")
import neonize.events as nev  # noqa: E402

import call_trace  # noqa: E402
import calls  # noqa: E402

CALL_ID = "0123456789ABCDEF0123456789ABCDEF"
PHONE = "5511987654321"
GROUP = "120363000000000001"
SECRET = b"\x01key-and-address-10.20.30.40"
ALL_EVENTS = {"CallOfferEv", "CallAcceptEv", "CallPreAcceptEv", "CallTransportEv",
              "CallOfferNoticeEv", "CallRelayLatencyEV", "CallTerminateEv",
              "UnknownCallEventEV", "CallRejectEv", "FBCallEventEv"}


def jid(user=PHONE, server="s.whatsapp.net", device=0):
    return pb.JID(User=user, Server=server, Device=device, RawAgent=0, Integrator=0,
                  IsEmpty=False)


def node(tag, children=(), data=None, **attrs):
    listed = []
    for name, value in attrs.items():
        name = name.replace("_", "-")
        listed.append(pb.NodeAttrs(name=name, jid=value) if isinstance(value, pb.JID)
                      else pb.NodeAttrs(name=name, text=value))
    n = pb.Node(Tag=tag, Attrs=listed, Nodes=list(children))
    if data is not None:
        n.Bytes = data
    return n


def meta(user=PHONE, server="s.whatsapp.net", device=0):
    m = pb.BasicCallMeta(timestamp=1700000000, callCreator=jid(user, server),
                         callCreatorAlt=jid(""), callID=CALL_ID)
    getattr(m, "from").CopyFrom(jid(user, server, device))
    return m


def remote():
    return pb.CallRemoteMeta(remotePlatform="android", remoteVersion="2.26.40.7")


def test_a_preaccept_says_the_call_the_device_and_the_shape():
    data = node("preaccept", [node("audio", enc="opus"), node("te", data=SECRET)],
                call_id=CALL_ID, call_creator=jid())
    line = call_trace.describe("CallPreAccept", pb.CallPreAccept(
        basicCallMeta=meta(server="lid", device=3), callRemoteMeta=remote(), data=data))
    assert line == ("call event CallPreAccept: id=...ABCDEF from=...21@lid device=3 "
                    "platform=android/2.26.40.7 video=no group=no "
                    f"<preaccept call-creator call-id>[<audio enc=opus> <te {len(SECRET)}B>]")


def test_an_offer_notice_of_a_group_video_call():
    """A JID comes in the attribute's `jid` field: `text` is empty."""
    data = node("offer_notice", media="video", type="group", group_jid=jid(GROUP, "g.us"))
    line = call_trace.describe("CallOfferNotice", pb.CallOfferNotice(
        basicCallMeta=meta(), media="video", type="group", data=data))
    assert "video=yes group=yes" in line
    assert "<offer_notice group-jid media=video type=group>" in line


def test_an_unknown_stanza_takes_its_call_and_sender_from_the_node():
    root = node("call", [node("brand_new", [node("user", jid=jid())], call_id=CALL_ID)],
                **{"from": jid()})
    line = call_trace.describe("UnknownCallEvent", pb.UnknownCallEvent(node=root))
    assert "id=...ABCDEF from=...21@s.whatsapp.net" in line
    assert "<call from>[<brand_new call-id>[<user jid>]]" in line


def test_the_end_says_its_reason():
    line = call_trace.describe("CallTerminate", pb.CallTerminate(
        basicCallMeta=meta(), reason="accepted_elsewhere", data=node("terminate")))
    assert "reason=accepted_elsewhere" in line


def test_a_refusal_and_a_messenger_call_have_no_stanza():
    line = call_trace.describe("CallReject", pb.CallReject(CallMeta=meta(device=2)))
    assert line == ("call event CallReject: id=...ABCDEF "
                    "from=...21@s.whatsapp.net device=2")
    line = call_trace.describe("FBCallEvent", pb.FBCallEvent(
        ID=CALL_ID, From=jid(), Chat=jid(), Actor=jid(), Timestamp=1, CallType="audio",
        EventType="missed", Duration=0, ParentID="", ServerInfoData="private"))
    assert "type=audio event=missed" in line and "private" not in line


def test_no_line_carries_a_number_an_id_or_content():
    data = node("transport", [node("p2p", data=SECRET), node(PHONE)],
                type=PHONE, reason=f"see {PHONE}", call_id=CALL_ID, peer=jid(),
                group_jid=jid(GROUP, "g.us"), name="Maria")
    for kind, e in (
            ("CallTransport", pb.CallTransport(basicCallMeta=meta(), callRemoteMeta=pb.CallRemoteMeta(
                remotePlatform=f"x {PHONE}", remoteVersion="1"), data=data)),
            ("UnknownCallEvent", pb.UnknownCallEvent(node=data))):
        line = call_trace.describe(kind, e)
        for private in (PHONE, GROUP, CALL_ID, "Maria", "10.20.30.40"):
            assert private not in line


def test_a_huge_or_very_deep_stanza_is_cut():
    many = node("group_update", [node("device", jid=jid()) for _ in range(500)])
    assert len(call_trace.structure(many)) == call_trace.MAX_STRUCTURE + 3
    deep = node("leaf")
    for _ in range(20):
        deep = node("n", [deep])
    assert "[...]" in call_trace.structure(deep) and "leaf" not in call_trace.structure(deep)


def test_a_stanza_that_cannot_be_read_does_not_disturb_the_call(caplog):
    with caplog.at_level(logging.INFO, logger="bridge"):
        call_trace.trace("CallTransport", object.__new__(type("Broken", (), {
            "basicCallMeta": property(lambda self: 1 / 0)})))
    assert "could not be described (ZeroDivisionError)" in caplog.text


class Client:
    def __init__(self):
        self.handlers = {}

    def event(self, kind):
        def keep(callback):
            assert kind not in self.handlers, "neonize keeps one handler per event type"
            self.handlers[kind] = callback
        return keep


class Session:
    name, me, lid, call_media, db = "test", "5511888@s.whatsapp.net", "", None, None

    def emit(self, *args):
        pass


def test_the_ten_call_events_are_registered_and_each_writes_its_line(caplog):
    available = {name for name in vars(nev) if "Call" in name and name.lower().endswith("ev")}
    assert available == ALL_EVENTS      # a new one in neonize needs a line too
    client = Client()
    calls.register_events(client, Session())
    call_trace.register_events(client)
    assert set(client.handlers) == {getattr(nev, name) for name in ALL_EVENTS}
    for kind, handler in client.handlers.items():
        caplog.clear()
        with caplog.at_level(logging.INFO, logger="bridge"):
            handler(client, kind())
        assert f"call event {kind.DESCRIPTOR.name}: " in caplog.text


def test_the_session_registers_them():
    import pathlib
    source = (pathlib.Path(__file__).parent / "server.py").read_text(encoding="utf-8")
    assert "call_trace.register_events(cli)" in source
