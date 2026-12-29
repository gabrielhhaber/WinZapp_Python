"""Chat and message routes on the real server (create_app) against a fake neonize
client: the format of the answers the WinZapp client reads, without WhatsApp.

Nothing here talks to a real account: the fake only keeps what the bridge asked of it."""
import json
from types import SimpleNamespace as N

import pytest
from aiohttp import FormData
from aiohttp.test_utils import TestClient, TestServer
from neonize.proto.waE2E.WAWebProtobufsE2E_pb2 import Message

import authentication as auth
import read_receipts
import server

PN = "5511999990000@s.whatsapp.net"
LID = "111222333@lid"
ME = "5500000000@s.whatsapp.net"


class _Jid:
    def __init__(self, user, server):
        self.User, self.Server = user, server


class Fake:
    """What the bridge asks of neonize, recorded."""

    def __init__(self):
        self.sent, self.presences, self.revoked, self.edited = [], [], [], []
        self.receipts = []
        self.read, self.send_error = [], None
        self.downloads, self.uploads, self.download_error = [], [], None

    def download_any(self, message):
        """Distinct bytes per media field, named by its directPath."""
        if self.download_error:
            raise RuntimeError(self.download_error)
        for field in ("stickerMessage", "imageMessage", "videoMessage",
                      "audioMessage", "documentMessage"):
            if message.HasField(field):
                path = getattr(message, field).directPath
                self.downloads.append(path)
                return b"bytes:" + path.encode()
        raise AssertionError("download of a message with no media")

    def upload(self, binary, media_type=None):
        self.uploads.append((binary, media_type))
        n = len(self.uploads)
        return N(url=f"https://mmg/upload/{n}", DirectPath=f"/v/upload/{n}",
                 MediaKey=b"k" * 32, FileEncSHA256=b"e" * 32,
                 FileSHA256=b"s" * 32, FileLength=len(binary))

    def build_image_message(self, file, caption=None):
        from neonize.proto.waE2E.WAWebProtobufsE2E_pb2 import ImageMessage
        upload = self.upload(file)
        return Message(imageMessage=ImageMessage(
            URL=upload.url, directPath=upload.DirectPath, caption=caption,
            mediaKey=upload.MediaKey, fileEncSHA256=upload.FileEncSHA256,
            fileSHA256=upload.FileSHA256, fileLength=upload.FileLength))

    def build_document_message(self, file, caption=None, title=None,
                               filename=None, mimetype=None):
        from neonize.proto.waE2E.WAWebProtobufsE2E_pb2 import DocumentMessage
        upload = self.upload(file)
        return Message(documentMessage=DocumentMessage(
            URL=upload.url, directPath=upload.DirectPath, caption=caption,
            fileName=filename, mimetype=mimetype, mediaKey=upload.MediaKey,
            fileEncSHA256=upload.FileEncSHA256, fileSHA256=upload.FileSHA256,
            fileLength=upload.FileLength))

    def _parse_mention(self, text):
        return []

    def _parse_group_mention(self, text):
        return []

    def send_message(self, destination, message):
        if self.send_error:
            raise RuntimeError(self.send_error)
        self.sent.append((f"{destination.User}@{destination.Server}", message))
        if isinstance(message, str):
            message = Message(conversation=message)
        return N(ID="NEW1", Timestamp=1_700_000_000, Message=message)

    def get_lid_from_pn(self, jid):
        return _Jid("111222333", "lid") if jid.User == "5511999990000" else _Jid("", "")

    def get_pn_from_lid(self, jid):
        return _Jid("5511999990000", "s.whatsapp.net") if jid.User == "111222333" else _Jid("", "")

    def send_chat_presence(self, jid, presence, media):
        self.presences.append((f"{jid.User}@{jid.Server}", presence.name, media.name))

    def mark_read(self, *ids, chat, sender, receipt):
        if self.read_error:
            raise RuntimeError("failed")
        self.read.append((ids, f"{chat.User}@{chat.Server}"))
        self.receipts.append((sender.Server, receipt.name))

    read_error = False

    def revoke_message(self, chat, sender, mid):
        self.revoked.append((f"{chat.User}@{chat.Server}", f"{sender.User}@{sender.Server}", mid))

    def edit_message(self, chat, mid, new):
        self.edited.append((f"{chat.User}@{chat.Server}", mid))


@pytest.fixture
def sessions(monkeypatch):
    created = []

    class Registered(server.Session):
        def __init__(self, *args, **kw):
            super().__init__(*args, **kw)
            created.append(self)
    monkeypatch.setattr(server, "Session", Registered)
    return created


class Bridge:
    def __init__(self, http, token, s, fake):
        self.http, self.token, self.s, self.fake = http, token, s, fake

    def url(self, route):
        return f"/api/{self.token}/{route}"

    async def post(self, route, body=None, **kw):
        response = await self.http.post(self.url(route), json=body or {}, **kw)
        return response.status, await response.json()

    async def get(self, route):
        response = await self.http.get(self.url(route))
        return response.status, await response.json()


async def _open(tmp_path, sessions, connected=True):
    http = TestClient(TestServer(server.create_app(str(tmp_path))))
    await http.start_server()
    secret = (tmp_path / auth.SECRET_FILE).read_text(encoding="utf-8")
    token = f"account1:{auth.session_token(secret, 'account1')}"
    await http.get(f"/api/{token}/status-session")          # creates the Session
    s = sessions[0]
    fake = Fake()
    if connected:
        s.client, s.status, s.me = fake, "CONNECTED", ME
    return Bridge(http, token, s, fake)


def _msg(mid, ts, chat, from_me=False, **extra):
    w = {"id": {"id": mid, "fromMe": from_me, "remote": chat,
                "_serialized": f"{'true' if from_me else 'false'}_{chat}_{mid}"},
         "fromMe": from_me, "t": ts, "timestamp": ts, "type": "chat", "body": mid,
         "from": "" if from_me else chat, "to": chat}
    w.update(extra)
    return w


ROUTES_NEEDING_CONNECTION = [
    ("send-message", {"phone": "5511@c.us", "message": "oi"}),
    ("send-reply", {"phone": "5511@c.us", "message": "oi", "messageId": "false_5511@c.us_X"}),
    ("send-mentioned", {"phone": "5511@c.us", "message": "oi"}),
    ("send-voice-base64", {"phone": "5511@c.us", "base64Ptt": "eA=="}),
    ("send-poll-message", {"phone": "5511@c.us", "name": "p", "choices": ["a", "b"]}),
    ("vote-poll", {"messageId": "true_5511@c.us_X", "localIds": [0]}),
    ("react-message", {"msgId": "true_5511@c.us_X", "reaction": "x"}),
    ("forward-messages", {"phone": "5511@c.us", "messageId": ["true_5511@c.us_X"]}),
    ("edit-message", {"id": "true_5511@c.us_X", "newText": "new"}),
    ("delete-message", {"messageId": "true_5511@c.us_X"}),
    ("send-seen", {"phone": "5511@c.us"}),
    ("mark-played", {"messageId": "false_5511@c.us_X"}),
    ("star-message", {"messageId": "true_5511@c.us_X"}),
    ("pin-message", {"messageId": "true_5511@c.us_X"}),
    ("pin-chat", {"phone": "5511@c.us"}),
    ("archive-chat", {"phone": "5511@c.us"}),
    ("send-mute", {"phone": "5511@c.us", "time": 1, "type": "hours"}),
    ("typing", {"phone": "5511@c.us", "value": True}),
    ("recording", {"phone": "5511@c.us", "value": True}),
    ("chat-state", {"phone": "5511@c.us", "chatstate": 0}),
    ("clear-chat", {"phone": ["5511@c.us"]}),
]


@pytest.mark.asyncio
@pytest.mark.parametrize("route,body", ROUTES_NEEDING_CONNECTION)
async def test_without_a_connection_every_route_answers_the_real_servers_404_disconnected(
        tmp_path, sessions, route, body):
    bridge = await _open(tmp_path, sessions, connected=False)
    try:
        status, response = await bridge.post(route, body)
        assert status == 404, route
        assert response["status"] == "Disconnected" and response["response"] is None
    finally:
        await bridge.http.close()


@pytest.mark.asyncio
async def test_send_file_without_a_connection_answers_disconnected(tmp_path, sessions):
    bridge = await _open(tmp_path, sessions, connected=False)
    try:
        form = FormData()
        form.add_field("file", b"x", filename="a.bin", content_type="application/octet-stream")
        response = await bridge.http.post(bridge.url("send-file"), data=form)
        assert response.status == 404 and (await response.json())["status"] == "Disconnected"
    finally:
        await bridge.http.close()


# ------------------------------------------------------------ get-messages
@pytest.mark.asyncio
async def test_get_messages_finds_the_chat_stored_by_lid_when_asked_by_number(
        tmp_path, sessions):
    bridge = await _open(tmp_path, sessions)
    try:
        bridge.s.db.chat(LID, name="Ana")
        bridge.s.db.message(LID, _msg("M1", 100, LID))
        bridge.s.db.message(LID, _msg("M2", 101, LID))
        status, body = await bridge.get("get-messages/5511999990000@c.us?count=10")
        assert status == 200
        assert [m["id"]["id"] for m in body["response"]] == ["M1", "M2"]
    finally:
        await bridge.http.close()


@pytest.mark.asyncio
async def test_get_messages_joins_the_rows_of_both_addresses(tmp_path, sessions):
    bridge = await _open(tmp_path, sessions)
    try:
        bridge.s.db.chat(LID)
        bridge.s.db.chat(PN)
        bridge.s.db.message(PN, _msg("M1", 100, PN))
        bridge.s.db.message(LID, _msg("M2", 101, LID))
        _, body = await bridge.get(f"get-messages/{LID}?count=10")
        assert [m["id"]["id"] for m in body["response"]] == ["M1", "M2"]
    finally:
        await bridge.http.close()


@pytest.mark.asyncio
async def test_get_messages_before_with_an_unknown_anchor_returns_empty(tmp_path, sessions):
    bridge = await _open(tmp_path, sessions)
    try:
        bridge.s.db.chat(LID)
        for n in range(1, 5):
            bridge.s.db.message(LID, _msg(f"M{n}", 100 + n, LID))
        _, body = await bridge.get(f"get-messages/{LID}?count=3&direction=before&id=false_{LID}_ZZZ")
        assert body["response"] == []
        _, body = await bridge.get(f"get-messages/{LID}?count=3&direction=before&id=false_{LID}_M3")
        assert [m["id"]["id"] for m in body["response"]] == ["M1", "M2"]
    finally:
        await bridge.http.close()


@pytest.mark.asyncio
async def test_get_messages_carries_ack_on_mine_and_star_always(tmp_path, sessions):
    bridge = await _open(tmp_path, sessions)
    try:
        bridge.s.db.chat(PN)
        bridge.s.db.message(PN, _msg("M1", 100, PN, from_me=True))
        bridge.s.db.message(PN, _msg("M2", 101, PN, from_me=True))
        bridge.s.db.message(PN, _msg("M3", 102, PN))
        bridge.s.db.receipt("M1", PN, "read", 110)
        _, body = await bridge.get(f"get-messages/{PN}?count=10")
        by_id = {m["id"]["id"]: m for m in body["response"]}
        assert by_id["M1"]["ack"] == 3 and by_id["M2"]["ack"] == 1
        assert "ack" not in by_id["M3"]
        assert all(m["star"] is False for m in by_id.values())
    finally:
        await bridge.http.close()


@pytest.mark.asyncio
async def test_message_by_id_answers_data_like_the_real_server(tmp_path, sessions):
    bridge = await _open(tmp_path, sessions)
    try:
        bridge.s.db.message(PN, _msg("M1", 100, PN, from_me=True))
        bridge.s.db.receipt("M1", PN, "delivered", 110)
        status, body = await bridge.get(f"message-by-id/true_{PN}_M1")
        assert status == 200
        data = body["response"]["data"]
        assert data["id"]["id"] == "M1" and data["ack"] == 2 and data["star"] is False
    finally:
        await bridge.http.close()


# --------------------------------------------------------------- send-seen
@pytest.mark.asyncio
async def test_send_seen_of_an_unknown_chat_confirms_false(tmp_path, sessions):
    bridge = await _open(tmp_path, sessions)
    try:
        status, body = await bridge.post("send-seen", {"phone": "9999@c.us"})
        assert status == 200 and body["response"]["data"] == [False]
        assert not bridge.s.db.chat_exists("9999@s.whatsapp.net")      # no new row
    finally:
        await bridge.http.close()


@pytest.mark.asyncio
async def test_send_seen_finds_the_chat_by_the_other_address_and_confirms(tmp_path, sessions):
    bridge = await _open(tmp_path, sessions)
    try:
        bridge.s.db.chat(LID, unread=1)
        bridge.s.db.message(LID, _msg("M1", 100, LID))
        bridge.s.state_read = lambda chat, read: True
        status, body = await bridge.post("send-seen", {"phone": "5511999990000@c.us"})
        assert body["response"]["data"] == [True]
        assert bridge.s.db.unread(LID) == 0
        assert bridge.fake.read == [(("M1",), LID)]
    finally:
        await bridge.http.close()


@pytest.mark.asyncio
async def test_coming_back_into_focus_reads_nothing_on_its_own(tmp_path, sessions):
    """Reported: messages marked read with nobody inside the conversation. The
    bridge kept the last chat read as "open" for good and read whatever arrived
    there, past the app's own rule (open, on screen, window focused for 5 s)."""
    bridge = await _open(tmp_path, sessions)
    try:
        bridge.s.db.chat(PN, unread=0)
        bridge.s.state_read = lambda chat, read: True
        await bridge.post("send-seen", {"phone": PN})
        bridge.s.db.chat(PN, unread=1)
        bridge.s.db.message(PN, _msg("M2", 200, PN))
        await bridge.post("set-online-presence", {"isOnline": False})
        await bridge.post("set-online-presence", {"isOnline": True})
        assert bridge.fake.read == []
        assert bridge.s.db.unread(PN) == 1
    finally:
        await bridge.http.close()


def test_a_message_arriving_is_never_read_by_the_bridge():
    import pathlib
    source = (pathlib.Path(__file__).parent / "server.py").read_text(encoding="utf-8")
    assert source.count("read_and_confirm") == 2       # its definition and send-seen
    assert "run_in_executor(marking, s.read_and_confirm, key)" in source


def _notices(bridge):
    sent = []
    bridge.s.state_read = lambda chat, read: sent.append((chat, read)) or True
    return sent


@pytest.mark.asyncio
async def test_reading_a_chat_goes_by_the_receipts_alone(tmp_path, sessions):
    """As on WhatsApp's own clients: a state notice per chat opened left WhatsApp
    Web seven minutes of patches behind the messages it had just counted."""
    bridge = await _open(tmp_path, sessions)
    try:
        bridge.s.db.chat(PN, unread=1)
        bridge.s.db.message(PN, _msg("M1", 100, PN))
        sent = _notices(bridge)
        _, body = await bridge.post("send-seen", {"phone": PN})
        assert body["response"]["data"] == [True]
        assert bridge.fake.read == [(("M1",), PN)]
        assert sent == []
    finally:
        await bridge.http.close()


@pytest.mark.asyncio
async def test_opening_a_chat_with_nothing_to_read_writes_nothing(tmp_path, sessions):
    bridge = await _open(tmp_path, sessions)
    try:
        bridge.s.db.chat(PN, unread=0)
        sent = _notices(bridge)
        _, body = await bridge.post("send-seen", {"phone": PN})
        assert body["response"]["data"] == [True]
        assert sent == []
    finally:
        await bridge.http.close()


@pytest.mark.asyncio
async def test_a_chat_marked_unread_is_undone_by_the_notice(tmp_path, sessions):
    """A receipt says nothing to a chat marked unread by hand: the message
    behind it was already read."""
    bridge = await _open(tmp_path, sessions)
    try:
        bridge.s.db.chat(PN, unread=0)
        bridge.s.db.message(PN, _msg("M1", 100, PN))
        sent = _notices(bridge)
        await bridge.post("send-seen", {"phone": PN, "unread": True})
        assert sent == [(PN, False)]
        await bridge.post("send-seen", {"phone": PN})
        assert sent == [(PN, False), (PN, True)]
        assert not bridge.s.db.marked_unread(PN)
    finally:
        await bridge.http.close()


@pytest.mark.asyncio
async def test_a_second_read_of_a_chat_once_marked_unread_writes_nothing(tmp_path, sessions):
    bridge = await _open(tmp_path, sessions)
    try:
        bridge.s.db.chat(PN, unread=1, marked_unread=1)
        bridge.s.db.message(PN, _msg("M1", 100, PN))
        sent = _notices(bridge)
        await bridge.post("send-seen", {"phone": PN})
        await bridge.post("send-seen", {"phone": PN})
        assert sent == [(PN, True)]
    finally:
        await bridge.http.close()


@pytest.mark.asyncio
async def test_unread_no_receipt_can_name_still_gets_the_notice(tmp_path, sessions):
    """History the store does not hold: the phone counts three, one receipt goes."""
    bridge = await _open(tmp_path, sessions)
    try:
        bridge.s.db.chat(PN, unread=3)
        bridge.s.db.message(PN, _msg("M1", 100, PN))
        sent = _notices(bridge)
        await bridge.post("send-seen", {"phone": PN})
        assert sent == [(PN, True)]
    finally:
        await bridge.http.close()


def test_a_chat_marked_unread_on_the_phone_is_remembered_too():
    fields, count = read_receipts.phone_read_change(False, 0, None, 0)
    assert fields == {"unread": 1, "marked_unread": 1} and count == -1
    fields, _ = read_receipts.phone_read_change(False, 0, None, 4)
    assert fields["unread"] == 4


def test_a_chat_read_on_the_phone_forgets_the_mark():
    assert read_receipts.phone_read_change(True, 100, 100, 3) == (
        {"unread": 0, "marked_unread": 0}, 0)
    assert read_receipts.phone_read_change(True, 0, None, 3)[0]["unread"] == 0


def test_a_read_on_the_phone_older_than_a_stored_message_keeps_it_unread():
    assert read_receipts.phone_read_change(True, 100, 106, 1) is None
    assert read_receipts.phone_read_change(True, 100, 105, 1) is not None


def test_the_phone_handler_uses_the_decision():
    import pathlib
    source = (pathlib.Path(__file__).parent / "server.py").read_text(encoding="utf-8")
    assert "read_receipts.phone_read_change(" in source


@pytest.mark.parametrize("unread, receipts, marked, needed", [
    (1, 1, False, False), (0, 0, False, False), (3, 1, False, True),
    (0, 0, True, True), (1, 1, True, True)])
def test_when_a_read_needs_the_notice(unread, receipts, marked, needed):
    assert read_receipts.needs_read_notice(unread, receipts, marked) is needed


@pytest.mark.asyncio
async def test_send_seen_with_a_receipt_that_did_not_go_out_does_not_confirm(tmp_path, sessions):
    bridge = await _open(tmp_path, sessions)
    try:
        bridge.s.db.chat(PN, unread=1)
        bridge.s.db.message(PN, _msg("M1", 100, PN))
        bridge.s.state_read = lambda chat, read: True
        bridge.fake.read_error = True
        _, body = await bridge.post("send-seen", {"phone": PN})
        assert body["response"]["data"] == [False]
        assert bridge.s.db.unread(PN) == 1
        # the client tries again: the receipt goes out this time
        bridge.fake.read_error = False
        _, body = await bridge.post("send-seen", {"phone": PN})
        assert body["response"]["data"] == [True]
        assert [ids for ids, _chat in bridge.fake.read] == [("M1",)]
        assert bridge.s.db.unread(PN) == 0
    finally:
        await bridge.http.close()


@pytest.mark.asyncio
async def test_send_seen_with_nothing_to_read_confirms(tmp_path, sessions):
    bridge = await _open(tmp_path, sessions)
    try:
        bridge.s.db.chat(PN, unread=0)
        bridge.s.state_read = lambda chat, read: True
        _, body = await bridge.post("send-seen", {"phone": PN})
        assert body["response"]["data"] == [True]
    finally:
        await bridge.http.close()


# ------------------------------------------- archive / pin / mute
@pytest.mark.asyncio
async def test_archive_chat_acts_on_the_real_row_under_the_other_address(tmp_path, sessions):
    bridge = await _open(tmp_path, sessions)
    try:
        bridge.s.db.chat(LID, name="Ana")
        bridge.s.send_state = lambda *a, **k: True
        status, _ = await bridge.post("archive-chat", {"phone": "5511999990000@c.us", "value": True})
        assert status == 200
        rows = {c["jid"]: c for c in bridge.s.db.chats()}
        assert set(rows) == {LID}                       # no new empty row
        assert rows[LID]["archived"] == 1
    finally:
        await bridge.http.close()


@pytest.mark.asyncio
async def test_pin_and_mute_follow_the_two_rows_of_the_chat(tmp_path, sessions):
    bridge = await _open(tmp_path, sessions)
    try:
        bridge.s.db.chat(LID)
        bridge.s.db.chat(PN)
        bridge.s.send_state = lambda *a, **k: True
        assert (await bridge.post("pin-chat", {"phone": LID, "state": "true"}))[0] == 200
        assert (await bridge.post("send-mute", {"phone": LID, "time": 1, "type": "hours"}))[0] == 200
        rows = {c["jid"]: c for c in bridge.s.db.chats()}
        assert rows[LID]["pinned"] > 0 and rows[PN]["pinned"] == rows[LID]["pinned"]
        assert rows[LID]["muted"] > 0 and rows[PN]["muted"] == rows[LID]["muted"]
    finally:
        await bridge.http.close()


@pytest.mark.asyncio
async def test_clear_chat_acts_on_the_chat_stored_by_lid(tmp_path, sessions, monkeypatch):
    import chat_actions
    bridge = await _open(tmp_path, sessions)
    try:
        bridge.s.db.chat(LID)
        bridge.s.db.message(LID, _msg("M1", 100, LID))
        calls = []
        monkeypatch.setattr(chat_actions, "clear_on_phone",
                            lambda s, jid, keep: calls.append(jid) or True)
        status, _ = await bridge.post("clear-chat", {"phone": ["5511999990000@c.us"]})
        assert status == 200 and calls == [LID]
    finally:
        await bridge.http.close()


# ------------------------------------------------------- typing / recording
@pytest.mark.asyncio
async def test_typing_and_recording_send_the_presence_to_whatsapp(tmp_path, sessions):
    bridge = await _open(tmp_path, sessions)
    try:
        assert (await bridge.post("typing", {"phone": PN, "value": True, "isGroup": False}))[0] == 200
        await bridge.post("typing", {"phone": PN, "value": False})
        await bridge.post("recording", {"phone": PN, "duration": 0, "value": True})
        await bridge.post("recording", {"phone": "1203@g.us", "value": False, "isGroup": True})
        assert bridge.fake.presences == [
            (PN, "CHAT_PRESENCE_COMPOSING", "CHAT_PRESENCE_MEDIA_TEXT"),
            (PN, "CHAT_PRESENCE_PAUSED", "CHAT_PRESENCE_MEDIA_TEXT"),
            (PN, "CHAT_PRESENCE_COMPOSING", "CHAT_PRESENCE_MEDIA_AUDIO"),
            ("1203@g.us", "CHAT_PRESENCE_PAUSED", "CHAT_PRESENCE_MEDIA_TEXT")]
    finally:
        await bridge.http.close()


# ---------------------------------------------------- history-sync-status
@pytest.mark.asyncio
async def test_history_status_of_a_new_account_says_the_history_is_still_arriving(tmp_path, sessions):
    bridge = await _open(tmp_path, sessions)
    try:
        _, body = await bridge.get("history-sync-status")
        r = body["response"]
        assert r["recentCompleted"] is False and r["initialSyncComplete"] is False
        bridge.s.db.chat(PN)                    # there are already stored chats
        _, body = await bridge.get("history-sync-status")
        assert body["response"]["recentCompleted"] is True
        assert body["response"]["storeCounts"]["chat"] == 1
    finally:
        await bridge.http.close()


@pytest.mark.asyncio
async def test_history_status_follows_the_progress_of_the_chunks(tmp_path, sessions):
    import history_progress as hp
    bridge = await _open(tmp_path, sessions)
    try:
        progress = hp.progress_of(bridge.s, 0)
        progress.started(0)
        _, body = await bridge.get("history-sync-status")
        assert body["response"]["unprocessedChunks"] == 1
        assert body["response"]["recentCompleted"] is False
        progress.finished(0, percent=100)
        _, body = await bridge.post("unblock-history-sync")
        assert body["response"]["unprocessedChunks"] == 0
        assert body["response"]["recentCompleted"] is True
    finally:
        await bridge.http.close()


# -------------------------------------------------------------- edit-message
@pytest.mark.asyncio
async def test_edit_message_refused_before_sending_says_cannot_edit(tmp_path, sessions):
    import time
    bridge = await _open(tmp_path, sessions)
    try:
        now = int(time.time())
        bridge.s.db.message(PN, _msg("OLD", now - 3600, PN, from_me=True))
        bridge.s.db.message(PN, _msg("THEIRS", now, PN))
        # a broadcast list copy: refused the same way, so the text is undone
        bridge.s.db.message(PN, {**_msg("LISTCOPY", now, PN, from_me=True),
                                 "broadcastRecipient": [PN.replace("s.whatsapp.net", "c.us")]})
        cases = [f"true_{PN}_OLD", f"false_{PN}_THEIRS", f"true_{PN}_UNKNOWN",
                 f"true_{PN}_LISTCOPY"]
        for serial in cases:
            response = await bridge.http.post(
                bridge.url("edit-message"), json={"id": serial, "newText": "new"})
            assert response.status == 400 and "Cannot edit this message" in await response.text()
        assert bridge.fake.edited == []                 # nothing reached WhatsApp
    finally:
        await bridge.http.close()


@pytest.mark.asyncio
async def test_edit_message_within_the_window_edits(tmp_path, sessions):
    import time
    bridge = await _open(tmp_path, sessions)
    try:
        bridge.s.db.message(PN, _msg("FRESH", int(time.time()) - 60, PN, from_me=True))
        status, body = await bridge.post("edit-message", {"id": f"true_{PN}_FRESH", "newText": "x"})
        assert status == 200 and body["response"] == {"edited": True}
        assert bridge.fake.edited == [(PN, "FRESH")]
    finally:
        await bridge.http.close()


# ------------------------------------------------------------ missing quote
@pytest.mark.asyncio
@pytest.mark.parametrize("route", ["send-reply", "send-mentioned"])
async def test_unknown_quote_is_the_500_refusal_the_client_understands(
        tmp_path, sessions, route):
    bridge = await _open(tmp_path, sessions)
    try:
        status, body = await bridge.post(
            route, {"phone": PN, "message": "oi", "messageId": f"false_{PN}_DOESNOTEXIST"})
        assert status == 500
        assert body == {"status": "error", "code": "quoted_message_not_found",
                        "stage": "quote_resolution", "sendAttempted": False}
        assert bridge.fake.sent == []
    finally:
        await bridge.http.close()


@pytest.mark.asyncio
async def test_send_file_with_an_unknown_quote_does_not_send_without_quoting(tmp_path, sessions):
    bridge = await _open(tmp_path, sessions)
    try:
        form = FormData()
        form.add_field("phone", PN)
        form.add_field("quotedMessageId", f"false_{PN}_DOESNOTEXIST")
        form.add_field("file", b"x", filename="a.bin", content_type="application/octet-stream")
        response = await bridge.http.post(bridge.url("send-file"), data=form)
        body = await response.json()
        assert response.status == 500 and body["code"] == "quoted_message_not_found"
        assert body["sendAttempted"] is False and bridge.fake.sent == []
    finally:
        await bridge.http.close()


# ---------------------------------------------------------- link preview and errors
@pytest.mark.asyncio
async def test_send_message_carries_the_link_card_the_client_built(tmp_path, sessions):
    bridge = await _open(tmp_path, sessions)
    try:
        preview = {"title": "Title", "description": "Description",
                   "canonicalUrl": "https://example.org/a", "matchedText": "https://example.org/a"}
        status, _ = await bridge.post("send-message", {
            "phone": [PN], "message": "see https://example.org/a",
            "options": {"linkPreview": preview}})
        assert status == 200
        _, sent = bridge.fake.sent[0]
        e = sent.extendedTextMessage
        assert (e.text, e.title, e.description, e.matchedText) == (
            "see https://example.org/a", "Title", "Description", "https://example.org/a")
    finally:
        await bridge.http.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("route, body", [
    ("send-message", {"phone": ["1@bot"], "message": "oi"}),
    ("send-mentioned", {"phone": "1@bot", "message": "oi", "mentioned": []}),
    ("send-reply", {"phone": "1@bot", "message": "oi", "messageId": "false_1@bot_Q",
                    "quotedMessage": {"type": "chat", "body": "q", "from": "1@bot"}}),
    ("send-voice-base64", {"phone": "1@bot", "base64Ptt": "eA=="}),
    ("send-poll-message", {"phone": "1@bot", "name": "p", "choices": ["a", "b"]}),
    ("forward-messages", {"phone": "1@bot", "messageId": ["true_5511@c.us_X"]}),
])
async def test_a_message_muse_cannot_take_yet_reads_as_not_sent(
        tmp_path, sessions, monkeypatch, route, body):
    bridge = await _open(tmp_path, sessions)
    monkeypatch.setattr(bridge.s, "message_to_forward", lambda *a: Message(conversation="x"))
    monkeypatch.setattr(server.audio_message, "build", lambda *a, **kw: Message())
    monkeypatch.setattr(bridge.s.client, "build_poll_vote_creation",
                        lambda *a: Message(), raising=False)
    monkeypatch.setattr(bridge.s.db, "wpp_message", lambda mid: _msg("Q", 1, "1@bot"))
    try:
        for text, expected in (("no active WASA root secret for 1@bot", 409), ("timed out", 500)):
            def refuse(*args, _text=text, **kwargs):
                raise RuntimeError(_text)
            monkeypatch.setattr(bridge.s.client, "send_message", refuse)
            status, _ = await bridge.post(route, body)
            assert status == expected
    finally:
        await bridge.http.close()


@pytest.mark.asyncio
async def test_send_message_without_a_preview_goes_as_plain_text(tmp_path, sessions):
    bridge = await _open(tmp_path, sessions)
    try:
        await bridge.post("send-message", {"phone": [PN], "message": "oi",
                                           "options": {"linkPreview": False}})
        assert bridge.fake.sent[0][1] == "oi"
    finally:
        await bridge.http.close()


@pytest.mark.asyncio
async def test_send_reply_carries_the_quote_and_the_link_card(tmp_path, sessions):
    bridge = await _open(tmp_path, sessions)
    try:
        bridge.s.db.message(PN, _msg("ORIG", 100, PN))
        await bridge.post("send-reply", {
            "phone": PN, "message": "https://example.org/b", "messageId": f"false_{PN}_ORIG",
            "options": {"linkPreview": {"title": "T", "canonicalUrl": "https://example.org/b"}}})
        e = bridge.fake.sent[0][1].extendedTextMessage
        assert e.contextInfo.stanzaID == "ORIG" and e.title == "T"
        assert e.matchedText == "https://example.org/b"
    finally:
        await bridge.http.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("route,body", [
    ("send-message", {"phone": PN, "message": "oi"}),
    ("send-poll-message", {"phone": PN, "name": "p", "choices": ["a", "b"]}),
])
async def test_neonize_error_becomes_error_json_and_not_plain_text(
        tmp_path, sessions, route, body):
    bridge = await _open(tmp_path, sessions)
    try:
        bridge.fake.send_error = "boom"
        bridge.fake.build_poll_vote_creation = lambda *a: object()
        response = await bridge.http.post(bridge.url(route), json=body)
        assert response.status == 500
        assert response.content_type == "application/json"
        assert (await response.json())["status"] == "error"
    finally:
        await bridge.http.close()


# ------------------------------------------------------- delete for everyone
@pytest.mark.asyncio
async def test_admin_revokes_another_persons_message_in_a_group(tmp_path, sessions):
    bridge = await _open(tmp_path, sessions)
    try:
        group = "1203@g.us"
        bridge.s.db.message(group, _msg("THEIRS", 100, group, author="5551@c.us"))
        status, body = await bridge.post(
            "delete-message", {"messageId": f"false_{group}_THEIRS_5551@c.us"})
        assert status == 200
        assert bridge.fake.revoked == [(group, "5551@s.whatsapp.net", "THEIRS")]
    finally:
        await bridge.http.close()


@pytest.mark.asyncio
async def test_revoking_another_persons_message_in_a_private_chat_is_still_refused(tmp_path, sessions):
    bridge = await _open(tmp_path, sessions)
    try:
        bridge.s.db.message(PN, _msg("THEIRS", 100, PN))
        status, _ = await bridge.post("delete-message", {"messageId": f"false_{PN}_THEIRS"})
        assert status == 500 and bridge.fake.revoked == []
    finally:
        await bridge.http.close()


@pytest.mark.asyncio
async def test_revoking_my_own_message_is_still_signed_by_me(tmp_path, sessions):
    bridge = await _open(tmp_path, sessions)
    try:
        bridge.s.db.message(PN, _msg("MINE", 100, PN, from_me=True))
        status, _ = await bridge.post("delete-message", {"messageId": f"true_{PN}_MINE"})
        assert status == 200
        assert bridge.fake.revoked == [(PN, ME, "MINE")]
    finally:
        await bridge.http.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("body,delete_media", [
    ({}, True), ({"deleteMediaInDevice": True}, True), ({"deleteMediaInDevice": False}, False)])
async def test_delete_for_me_carries_the_keep_on_phone_choice(tmp_path, sessions, body, delete_media):
    bridge = await _open(tmp_path, sessions)
    try:
        bridge.s.db.message(PN, _msg("PHOTO", 100, PN))
        sent = []
        bridge.s.send_state = lambda name, version, patch, value, *a, **k: sent.append(value) or True
        status, _ = await bridge.post("delete-message", dict(
            body, messageId=f"false_{PN}_PHOTO", onlyLocal=True))
        assert status == 200
        assert sent[0].deleteMessageForMeAction.deleteMedia is delete_media
        assert sent[0].deleteMessageForMeAction.messageTimestamp == 100
    finally:
        await bridge.http.close()


# -------------------------------------------------------------- forward
@pytest.mark.asyncio
async def test_forward_messages_returns_the_new_ids_and_stores_the_copy_in_the_destination(
        tmp_path, sessions):
    """The copy is stored in the destination chat, the ids go in the answer and
    the copy is announced through received-message (issue #656: without it the
    client only showed a forwarded file after a manual refresh)."""
    bridge = await _open(tmp_path, sessions)
    try:
        bridge.s.db.message(PN, _msg("ORIG", 100, PN))
        destination = "5522888880000@s.whatsapp.net"
        events = []
        bridge.s.emit = lambda event, data: events.append((event, data))
        status, body = await bridge.post("forward-messages", {
            "phone": ["5522888880000@c.us"], "messageId": [f"false_{PN}_ORIG"]})
        assert status == 200
        assert body["response"] == [{"forwarded": 1, "messageIds": ["NEW1"]}]
        assert bridge.fake.sent[0][1].extendedTextMessage.contextInfo.isForwarded
        assert bridge.s.db.chat_exists(destination)
        assert bridge.s.db.wpp_message("NEW1") is not None
        assert [(e, d["response"]["id"]["id"]) for e, d in events] == [
            ("received-message", "NEW1")]
    finally:
        await bridge.http.close()


@pytest.mark.asyncio
async def test_forward_messages_uses_the_clients_text_when_the_store_misses(tmp_path, sessions):
    """A message the store never received (it arrived on another engine, or could
    not be decrypted) was refused with 501 while its neighbours were forwarded."""
    bridge = await _open(tmp_path, sessions)
    try:
        destination = {"phone": ["5522888880000@c.us"], "messageId": [f"false_{PN}_GONE"]}
        status, _ = await bridge.post("forward-messages", destination)
        assert status == 501 and not bridge.fake.sent
        status, body = await bridge.post("forward-messages", {
            **destination, "fallback": {"type": "chat", "body": "so o cliente tem"}})
        assert status == 200 and body["response"][0]["forwarded"] == 1
        sent = bridge.fake.sent[0][1].extendedTextMessage
        assert sent.text == "so o cliente tem" and sent.contextInfo.isForwarded
        # a stored message still wins over the description
        bridge.s.db.message(PN, _msg("HERE", 100, PN))
        await bridge.post("forward-messages", {
            "phone": ["5522888880000@c.us"], "messageId": [f"false_{PN}_HERE"],
            "fallback": {"type": "chat", "body": "outro texto"}})
        assert bridge.fake.sent[-1][1].extendedTextMessage.text == "HERE"
    finally:
        await bridge.http.close()


def _old_photo(bridge, mid):
    photo = Message()
    photo.imageMessage.directPath, photo.imageMessage.mediaKey = "/v/old.enc", b"o" * 32
    bridge.s.db.message(PN, _msg(mid, 100, PN, type="image", caption="praia"),
                        photo.SerializeToString())
    return {"phone": ["5522888880000@c.us"], "messageId": [f"false_{PN}_{mid}"]}


@pytest.mark.asyncio
async def test_forwarding_a_photo_whose_file_is_gone_uploads_the_phones_copy(
        tmp_path, sessions, monkeypatch):
    """It used to go out pointing to the dead link, and was told as forwarded."""
    import media_links
    import media_retry
    monkeypatch.setattr(media_links, "served", lambda *a: False)

    async def from_phone(*_):
        return b"from the phone"
    monkeypatch.setattr(media_retry, "recover_async", from_phone)
    bridge = await _open(tmp_path, sessions)
    try:
        bridge.fake.download_error = "download failed with status code 403"
        status, _ = await bridge.post("forward-messages", _old_photo(bridge, "OLD"))
        assert status == 200 and bridge.fake.uploads[0][0] == b"from the phone"
        sent = bridge.fake.sent[0][1].imageMessage
        assert (sent.directPath, sent.caption) == ("/v/upload/1", "praia")
        assert sent.contextInfo.isForwarded
        # the original keeps the key the phone would answer a later request with
        assert Message.FromString(bridge.s.db.media_record("OLD")).imageMessage.mediaKey == b"o" * 32
    finally:
        await bridge.http.close()


@pytest.mark.asyncio
async def test_forwarding_a_file_that_is_gone_takes_the_copy_the_client_offered(
        tmp_path, sessions, monkeypatch):
    import base64
    import hashlib

    import media_links
    monkeypatch.setattr(media_links, "served", lambda *a: False)
    bridge = await _open(tmp_path, sessions)
    try:
        body = _old_photo(bridge, "OLD")
        photo = Message.FromString(bridge.s.db.media_record("OLD"))
        photo.imageMessage.fileSHA256 = hashlib.sha256(b"kept here").digest()
        bridge.s.db.set_media_record("OLD", photo.SerializeToString())
        status, answer = await bridge.post("forward-messages", {**body, "localCopy": True})
        assert (status, answer["code"]) == (409, "media_copy_wanted")
        assert bridge.fake.sent == []
        status, _ = await bridge.post("forward-messages", {
            **body, "copy": base64.b64encode(b"kept here").decode()})
        assert status == 200 and bridge.fake.uploads[0][0] == b"kept here"
        assert bridge.fake.sent[0][1].imageMessage.directPath == "/v/upload/1"
        assert bridge.fake.downloads == []
    finally:
        await bridge.http.close()


@pytest.mark.asyncio
@pytest.mark.parametrize("name,answer", [("MediaGone", (410, "media_gone_from_phone")),
                                         ("PhoneDidNotAnswer", (504, "media_retry_no_answer"))])
async def test_forwarding_a_file_nobody_has_sends_nothing_and_says_why(
        tmp_path, sessions, monkeypatch, name, answer):
    import media_links
    import media_retry
    monkeypatch.setattr(media_links, "served", lambda *a: False)

    async def refuses(*_):
        raise getattr(media_retry, name)("404 not found")
    monkeypatch.setattr(media_retry, "recover_async", refuses)
    bridge = await _open(tmp_path, sessions)
    try:
        bridge.fake.download_error = "download failed with status code 403"
        status, body = await bridge.post("forward-messages", _old_photo(bridge, "OLD"))
        assert (status, body["code"]) == answer and bridge.fake.sent == []
    finally:
        await bridge.http.close()


@pytest.mark.asyncio
async def test_get_messages_reads_the_store_off_the_event_loop(tmp_path, sessions):
    """A page of messages, each with its group ack, once held the loop for a
    minute on a large store and dropped the client's socket."""
    import threading
    bridge = await _open(tmp_path, sessions)
    try:
        bridge.s.db.message(PN, _msg("M1", 100, PN, from_me=True))
        loop_thread = threading.get_ident()
        seen = []
        real = bridge.s.db.for_response
        bridge.s.db.for_response = lambda *a, **k: seen.append(threading.get_ident()) or real(*a, **k)
        status, body = await bridge.get(f"get-messages/{PN}?count=20")
        assert status == 200 and [m["id"]["id"] for m in body["response"]] == ["M1"]
        assert seen and seen[0] != loop_thread
    finally:
        await bridge.http.close()


@pytest.mark.asyncio
async def test_forward_messages_keeps_the_link_preview_when_asked(tmp_path, sessions):
    bridge = await _open(tmp_path, sessions)
    try:
        bridge.s.db.message(PN, _msg(
            "LNK", 100, PN, body="https://example.com/a", title="Example",
            description="A page", canonicalUrl="https://example.com/a"))
        for asked in (True, False):
            body = {"phone": ["5522888880000@c.us"], "messageId": [f"false_{PN}_LNK"]}
            if asked:
                body["linkPreview"] = {"title": "Example"}
            status, _ = await bridge.post("forward-messages", body)
            assert status == 200
        kept, dropped = (sent[1].extendedTextMessage for sent in bridge.fake.sent[-2:])
        assert (kept.title, kept.matchedText) == ("Example", "https://example.com/a")
        assert (dropped.title, dropped.matchedText) == ("", "")
    finally:
        await bridge.http.close()


def _cache_channel_post(bridge, mid, kind, raw=None, **extra):
    """A channel post as reading the channel caches it: the WPP record and
    the media record in channel_posts, never a row in msgs."""
    channel = "120363000000000001@newsletter"
    w = _msg(mid, 100, channel, type=kind, **extra)
    bridge.s.db.channel_posts_save(channel, [(w, 7, raw, 7)])
    return f"false_{channel}_{mid}"


@pytest.mark.asyncio
async def test_forward_messages_forwards_a_cached_channel_sticker(tmp_path, sessions):
    """Forwarding a channel sticker was refused with 501: the post lives in
    channel_posts, and the forward only looked in msgs. Re-sending the
    plaintext proto as it was then acked and never delivered, so the media
    is downloaded and re-uploaded encrypted."""
    bridge = await _open(tmp_path, sessions)
    try:
        sticker = Message()
        sticker.stickerMessage.directPath = "/v/t62/sticker"
        sticker.stickerMessage.mimetype = "image/webp"
        serial = _cache_channel_post(bridge, "STK", "sticker",
                                     sticker.SerializeToString())
        status, body = await bridge.post("forward-messages", {
            "phone": ["5522888880000@c.us"], "messageId": [serial]})
        assert status == 200 and body["response"][0]["forwarded"] == 1
        sent = bridge.fake.sent[0][1].stickerMessage
        assert bridge.fake.downloads == ["/v/t62/sticker"]
        assert sent.directPath == "/v/upload/1" and sent.mediaKey == b"k" * 32
        assert sent.mimetype == "image/webp"
        assert sent.contextInfo.isForwarded and sent.contextInfo.forwardingScore == 1
    finally:
        await bridge.http.close()


@pytest.mark.asyncio
async def test_forward_messages_forwards_a_cached_channel_audio(tmp_path, sessions):
    bridge = await _open(tmp_path, sessions)
    try:
        audio = Message()
        audio.audioMessage.directPath = "/v/t62/audio"
        audio.audioMessage.mimetype = "audio/ogg; codecs=opus"
        audio.audioMessage.PTT = True
        serial = _cache_channel_post(bridge, "AUD", "ptt",
                                     audio.SerializeToString())
        for keep_voice in (False, True):
            body = {"phone": ["5522888880000@c.us"], "messageId": [serial]}
            if keep_voice:
                body["keepVoice"] = True
            status, _ = await bridge.post("forward-messages", body)
            assert status == 200
        plain, kept = (sent[1].audioMessage for sent in bridge.fake.sent[-2:])
        assert plain.PTT is False and kept.PTT is True
        assert plain.contextInfo.isForwarded and kept.contextInfo.isForwarded
        # re-uploaded encrypted, never the channel's plaintext path
        assert plain.directPath != "/v/t62/audio" and plain.mediaKey
        assert kept.directPath != "/v/t62/audio" and kept.mediaKey
        assert bridge.fake.downloads == ["/v/t62/audio", "/v/t62/audio"]
    finally:
        await bridge.http.close()


@pytest.mark.asyncio
async def test_forward_messages_keeps_a_cached_channel_photos_caption(tmp_path, sessions):
    bridge = await _open(tmp_path, sessions)
    try:
        photo = Message()
        photo.imageMessage.directPath = "/v/t62/photo"
        photo.imageMessage.mimetype = "image/jpeg"
        # the cached media record carries no caption (msgmap.media_record_of
        # drops it); the caption lives on the cached WPP record
        serial = _cache_channel_post(bridge, "PIC", "image",
                                     photo.SerializeToString(), caption="legenda")
        status, _ = await bridge.post("forward-messages", {
            "phone": ["5522888880000@c.us"], "messageId": [serial]})
        assert status == 200
        sent = bridge.fake.sent[0][1].imageMessage
        assert sent.caption == "legenda" and sent.contextInfo.isForwarded
        assert sent.directPath != "/v/t62/photo" and sent.mediaKey
    finally:
        await bridge.http.close()


@pytest.mark.asyncio
async def test_forward_messages_forwards_cached_channel_text_without_a_fallback(
        tmp_path, sessions):
    bridge = await _open(tmp_path, sessions)
    try:
        serial = _cache_channel_post(bridge, "TXT", "chat", body="post do canal")
        status, _ = await bridge.post("forward-messages", {
            "phone": ["5522888880000@c.us"], "messageId": [serial]})
        assert status == 200
        sent = bridge.fake.sent[0][1].extendedTextMessage
        assert sent.text == "post do canal" and sent.contextInfo.isForwarded
    finally:
        await bridge.http.close()


@pytest.mark.asyncio
async def test_forward_messages_still_refuses_a_channel_post_it_never_cached(
        tmp_path, sessions):
    bridge = await _open(tmp_path, sessions)
    try:
        status, _ = await bridge.post("forward-messages", {
            "phone": ["5522888880000@c.us"],
            "messageId": ["false_120363000000000001@newsletter_GONE"]})
        assert status == 501 and not bridge.fake.sent
    finally:
        await bridge.http.close()


@pytest.mark.asyncio
async def test_forward_messages_reuploads_a_channel_sticker_with_its_sound(
        tmp_path, sessions):
    """A sticker that talks: both blobs go up encrypted and the copy keeps
    the audioStickerMessage wrapper, or it would arrive mute -- if at all."""
    from neonize.utils.enum import MediaType
    bridge = await _open(tmp_path, sessions)
    try:
        sticker = Message()
        sticker.stickerMessage.directPath = "/v/t62/sticker"
        sticker.stickerMessage.mimetype = "image/webp"
        sticker.stickerMessage.isAnimated = True
        sticker.stickerMessage.emojis = "😂"
        sound = sticker.stickerMessage.audioMessage
        sound.directPath = "/v/t62/sound"
        sound.mimetype = "audio/ogg; codecs=opus"
        sound.seconds = 10
        serial = _cache_channel_post(bridge, "SND", "sticker",
                                     sticker.SerializeToString())
        status, _ = await bridge.post("forward-messages", {
            "phone": ["5522888880000@c.us"], "messageId": [serial]})
        assert status == 200
        assert bridge.fake.downloads == ["/v/t62/sticker", "/v/t62/sound"]
        assert [kind for _data, kind in bridge.fake.uploads] == [
            MediaType.MediaImage, MediaType.MediaAudio]
        sent = bridge.fake.sent[0][1].audioStickerMessage.message.stickerMessage
        assert sent.directPath == "/v/upload/1" and sent.mediaKey
        assert sent.isAnimated and sent.contextInfo.isForwarded
        assert sent.emojis == "😂"
        assert sent.contextInfo.forwardingScore == 1
        audio = sent.audioMessage
        assert audio.directPath == "/v/upload/2" and audio.mediaKey
        assert audio.seconds == 10 and audio.mimetype == "audio/ogg; codecs=opus"
        assert audio.PTT is False
    finally:
        await bridge.http.close()


@pytest.mark.asyncio
async def test_forward_messages_reuploads_a_channel_video(tmp_path, sessions, monkeypatch):
    import media_probe
    probed = []
    monkeypatch.setattr(media_probe, "thumbnail_and_seconds",
                        lambda file: probed.append(file) or (b"jpeg", 7))
    bridge = await _open(tmp_path, sessions)
    try:
        video = Message()
        video.videoMessage.directPath = "/v/t62/video"
        video.videoMessage.mimetype = "video/mp4"
        serial = _cache_channel_post(bridge, "VID", "video",
                                     video.SerializeToString(), caption="trailer")
        status, _ = await bridge.post("forward-messages", {
            "phone": ["5522888880000@c.us"], "messageId": [serial]})
        assert status == 200
        assert bridge.fake.downloads == ["/v/t62/video"] and len(probed) == 1
        sent = bridge.fake.sent[0][1].videoMessage
        assert sent.directPath == "/v/upload/1" and sent.mediaKey == b"k" * 32
        assert sent.caption == "trailer" and sent.JPEGThumbnail == b"jpeg"
        assert sent.contextInfo.isForwarded and sent.contextInfo.forwardingScore == 1
    finally:
        await bridge.http.close()


@pytest.mark.asyncio
async def test_a_retry_overlapping_a_slow_reupload_does_not_send_twice(
        tmp_path, sessions, monkeypatch):
    """The client posts the forward again after 20 s; aiohttp keeps the first
    request running, so a slow channel re-upload used to send two copies."""
    import asyncio
    import threading
    bridge = await _open(tmp_path, sessions)
    try:
        sticker = Message()
        sticker.stickerMessage.directPath = "/v/t62/sticker"
        sticker.stickerMessage.mimetype = "image/webp"
        serial = _cache_channel_post(bridge, "SLOW", "sticker",
                                     sticker.SerializeToString())
        # The first download holds until the retry has reached the route
        # (its connection check is the last step before the in-flight guard,
        # with no await in between): the overlap never depends on timing.
        retry_arrived, checks = threading.Event(), []
        connection_check = server.responses.without_connection

        def counting_check(s):
            checks.append(s)
            if len(checks) == 2:
                retry_arrived.set()
            return connection_check(s)
        monkeypatch.setattr(server.responses, "without_connection", counting_check)
        download = bridge.fake.download_any

        def slow_download(message):
            assert retry_arrived.wait(10), "the retry never reached the route"
            return download(message)
        bridge.fake.download_any = slow_download
        body = {"phone": ["5522888880000@c.us"], "messageId": [serial]}
        first, retry = await asyncio.gather(
            bridge.post("forward-messages", body), bridge.post("forward-messages", body))
        assert first == retry and first[0] == 200
        assert len(bridge.fake.sent) == 1 and len(bridge.fake.downloads) == 1
        # once answered, forwarding it again on purpose is a new send
        bridge.fake.download_any = download
        status, _ = await bridge.post("forward-messages", body)
        assert status == 200 and len(bridge.fake.sent) == 2
    finally:
        await bridge.http.close()


@pytest.mark.asyncio
async def test_a_forwarded_channel_sticker_carries_only_the_fields_it_had(
        tmp_path, sessions):
    bridge = await _open(tmp_path, sessions)
    try:
        sticker = Message()
        sticker.stickerMessage.directPath = "/v/t62/sticker"
        sticker.stickerMessage.mimetype = "image/webp"
        serial = _cache_channel_post(bridge, "BARE", "sticker",
                                     sticker.SerializeToString())
        status, _ = await bridge.post("forward-messages", {
            "phone": ["5522888880000@c.us"], "messageId": [serial]})
        assert status == 200
        sent = bridge.fake.sent[0][1].stickerMessage
        for name in ("premium", "isLottie", "firstFrameLength", "emojis",
                     "accessibilityLabel", "isAnimated"):
            assert not sent.HasField(name), name
    finally:
        await bridge.http.close()


@pytest.mark.asyncio
async def test_forward_messages_reuploads_a_channel_document(tmp_path, sessions):
    bridge = await _open(tmp_path, sessions)
    try:
        doc = Message()
        doc.documentMessage.directPath = "/v/t62/doc"
        doc.documentMessage.fileName = "relatorio.pdf"
        doc.documentMessage.mimetype = "application/pdf"
        serial = _cache_channel_post(bridge, "DOC", "document",
                                     doc.SerializeToString(), caption="segue")
        status, _ = await bridge.post("forward-messages", {
            "phone": ["5522888880000@c.us"], "messageId": [serial]})
        assert status == 200
        sent = bridge.fake.sent[0][1].documentMessage
        assert sent.fileName == "relatorio.pdf"
        assert sent.mimetype == "application/pdf" and sent.caption == "segue"
        assert sent.directPath != "/v/t62/doc" and sent.mediaKey
        assert sent.contextInfo.isForwarded
    finally:
        await bridge.http.close()


@pytest.mark.asyncio
async def test_forward_messages_leaves_encrypted_media_alone(tmp_path, sessions, monkeypatch):
    """A normal chat's media already carries its key: the stored proto goes
    out as it is, with no download and no upload."""
    import media_links
    monkeypatch.setattr(media_links, "served", lambda *a: True)
    bridge = await _open(tmp_path, sessions)
    try:
        photo = Message()
        photo.imageMessage.directPath = "/v/t62/chat-photo"
        photo.imageMessage.mimetype = "image/jpeg"
        photo.imageMessage.mediaKey = b"k" * 32
        bridge.s.db.message(PN, _msg("PIC", 100, PN, type="image"),
                            photo.SerializeToString())
        status, _ = await bridge.post("forward-messages", {
            "phone": ["5522888880000@c.us"], "messageId": [f"false_{PN}_PIC"]})
        assert status == 200
        sent = bridge.fake.sent[0][1].imageMessage
        assert sent.directPath == "/v/t62/chat-photo"
        assert sent.contextInfo.isForwarded
        assert bridge.fake.downloads == [] and bridge.fake.uploads == []
    finally:
        await bridge.http.close()


@pytest.mark.asyncio
async def test_forward_messages_answers_a_failed_download(tmp_path, sessions):
    """Plaintext media that cannot be downloaded is an HTTP error with the
    download's status, never a 501 and never a silent send."""
    bridge = await _open(tmp_path, sessions)
    try:
        sticker = Message()
        sticker.stickerMessage.directPath = "/v/t62/gone"
        sticker.stickerMessage.mimetype = "image/webp"
        serial = _cache_channel_post(bridge, "GONE", "sticker",
                                     sticker.SerializeToString())
        bridge.fake.download_error = "download failed: 404 not found"
        status, body = await bridge.post("forward-messages", {
            "phone": ["5522888880000@c.us"], "messageId": [serial]})
        assert status == 410 and body["status"] == "error"
        assert not bridge.fake.sent
    finally:
        await bridge.http.close()


# ------------------------------------------------- edit-message in a channel
CHANNEL = "120363000000000001@newsletter"


def _remember_update(s, mid, t, from_me=True, kind="chat"):
    import channel_updates
    channel_updates.server_ids_of(s).remember(
        [({"id": {"id": mid}, "type": kind, "t": t, "fromMe": from_me}, 7)])


@pytest.mark.asyncio
async def test_an_own_channel_update_is_edited_without_being_stored(tmp_path, sessions):
    """A channel post is never stored; what the bridge remembered from reading
    the channel is enough, and whatsmeow edits it by its original id."""
    import time
    bridge = await _open(tmp_path, sessions)
    try:
        _remember_update(bridge.s, "POST", int(time.time()) - 60)
        status, body = await bridge.post("edit-message", {"id": f"true_{CHANNEL}_POST",
                                                          "newText": "corrigido"})
        assert status == 200 and body["response"] == {"edited": True}
        assert bridge.fake.edited == [(CHANNEL, "POST")]
    finally:
        await bridge.http.close()


@pytest.mark.asyncio
async def test_a_channel_update_that_cannot_be_edited_is_refused_first(tmp_path, sessions):
    import time
    bridge = await _open(tmp_path, sessions)
    try:
        now = int(time.time())
        _remember_update(bridge.s, "OLD", now - 3600)
        _remember_update(bridge.s, "THEIRS", now, from_me=False)
        _remember_update(bridge.s, "PHOTO", now, kind="image")
        for mid in ("OLD", "THEIRS", "PHOTO", "NEVER_READ"):
            response = await bridge.http.post(
                bridge.url("edit-message"), json={"id": f"true_{CHANNEL}_{mid}", "newText": "x"})
            assert response.status == 400 and "Cannot edit this message" in await response.text()
        assert bridge.fake.edited == []
    finally:
        await bridge.http.close()


CHANNEL = "120363000000000001@newsletter"


def _cache(bridge):
    bridge.s.db.channel_posts_save(CHANNEL, [
        (_msg("C1", 100, CHANNEL), 1, None, 3),
        (_msg("C2", 200, CHANNEL), 2, None, 3),
        (_msg("MINE", 300, CHANNEL, from_me=True), 3, None, 3)])


@pytest.mark.asyncio
async def test_send_seen_of_a_channel_sends_the_receipt_of_its_updates(tmp_path, sessions):
    """Reported: channels read in WinZapp stayed unread on the phone. A channel
    has no chat row, so send-seen answered [false] and sent nothing."""
    bridge = await _open(tmp_path, sessions)
    try:
        _cache(bridge)          # WhatsApp unreachable in the fake: the cache answers
        status, body = await bridge.post("send-seen", {"phone": CHANNEL})
        assert status == 200 and body["response"]["data"] == [True]
        assert bridge.fake.read == [(("C1", "C2"), CHANNEL)]
        assert bridge.fake.receipts == [("", "READ_SELF")]
        assert not bridge.s.db.chat_exists(CHANNEL)
    finally:
        await bridge.http.close()


@pytest.mark.asyncio
async def test_send_seen_of_a_channel_not_yet_cached_asks_whatsapp_first(
        tmp_path, sessions, monkeypatch):
    """The app opens a channel and marks it read at the same time."""
    bridge = await _open(tmp_path, sessions)
    try:
        monkeypatch.setattr(server.channel_updates, "read",
                            lambda s, channel, *a, **kw: [_msg("NEW", 400, channel)])
        _, body = await bridge.post("send-seen", {"phone": CHANNEL})
        assert body["response"]["data"] == [True]
        assert bridge.fake.read == [(("NEW",), CHANNEL)]
    finally:
        await bridge.http.close()


@pytest.mark.asyncio
async def test_send_seen_of_a_channel_whose_receipt_fails_does_not_confirm(tmp_path, sessions):
    bridge = await _open(tmp_path, sessions)
    try:
        _cache(bridge)
        bridge.fake.read_error = True
        _, body = await bridge.post("send-seen", {"phone": CHANNEL})
        assert body["response"]["data"] == [False]
    finally:
        await bridge.http.close()


@pytest.mark.asyncio
async def test_send_seen_of_a_channel_with_no_known_update_does_not_confirm(tmp_path, sessions):
    bridge = await _open(tmp_path, sessions)
    try:
        _, body = await bridge.post("send-seen", {"phone": CHANNEL})
        assert body["response"]["data"] == [False]
        assert bridge.fake.read == []
    finally:
        await bridge.http.close()
