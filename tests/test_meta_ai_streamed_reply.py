"""Meta AI streams its reply (issue #1122): fuller text wins, never "edited"."""

from core.meta_ai import fuller_reply, shows_edited_marker
from main_window.meta_ai_replies import MetaAiRepliesMixin

META = "13135550002@c.us"


def _msg(jid, text, edited=True):
    return {"key": {"remoteJid": jid, "id": "A1"}, "_edited": edited,
            "messageType": "conversation", "message": {"conversation": text}}


def test_meta_ai_chat_never_reads_edited():
    assert not shows_edited_marker(_msg(META, "hola"))
    assert not shows_edited_marker(_msg("867051314767696@bot", "hola"))


def test_other_chats_still_read_edited():
    assert shows_edited_marker(_msg("5511999999999@s.whatsapp.net", "oi"))
    assert not shows_edited_marker(_msg("5511999999999@s.whatsapp.net", "oi", edited=False))


def test_fuller_reply():
    assert fuller_reply("Lo dejé", "Lo dejé a las 3")
    assert not fuller_reply("Lo dejé", "Lo dejé")
    assert not fuller_reply("Lo dejé", "")
    assert not fuller_reply("Lo dejé", None)


def test_take_fuller_text_keeps_edited_unset():
    existing = _msg(META, "Lo dejé a las 3, que es la hora que", edited=False)
    fetched = _msg(META, "Lo dejé a las 3, que es la hora que me dijiste.", edited=False)
    assert MetaAiRepliesMixin._meta_ai_take_fuller_text(existing, fetched)
    assert existing["message"]["conversation"].endswith("me dijiste.")
    assert not existing.get("_edited")


def test_take_fuller_text_ignores_same_or_non_text():
    same = _msg(META, "hola", edited=False)
    assert not MetaAiRepliesMixin._meta_ai_take_fuller_text(same, _msg(META, "hola"))
    image = {"key": {"id": "B"}, "message": {"imageMessage": {}}}
    assert not MetaAiRepliesMixin._meta_ai_take_fuller_text(image, _msg(META, "x"))


def test_a_flagged_reply_never_reads_edited_in_any_chat():
    msg = _msg("999111@lid", "hola")
    msg["_rich_reply"] = True
    assert not shows_edited_marker(msg)


class _Stub:
    pass


def test_watch_skips_an_ordinary_chat_and_sees_a_flagged_persona(monkeypatch):
    started = []
    monkeypatch.setattr("main_window.meta_ai_replies.threading.Thread",
                        lambda **kw: type("T", (), {"start": lambda self: started.append(kw)})())
    stub = _Stub()
    plain = _msg("5511999999999@s.whatsapp.net", "oi")
    plain["key"]["fromMe"] = False
    MetaAiRepliesMixin._watch_meta_ai_reply(stub, "5511999999999@s.whatsapp.net", plain)
    assert started == []
    persona = _msg("999111@lid", "hola")
    persona["key"]["fromMe"] = False
    persona["_rich_reply"] = True
    MetaAiRepliesMixin._watch_meta_ai_reply(stub, "999111@lid", persona)
    assert len(started) == 1


def test_textless_rich_replies_are_listed_for_a_second_read():
    empty = {"key": {"id": "R1", "fromMe": False}, "messageType": "rich_response", "message": {}}
    filled = {"key": {"id": "R2"}, "messageType": "conversation", "message": {"conversation": "x"}}
    assert MetaAiRepliesMixin._textless_rich_reply_ids([empty, filled, None]) == [("R1", False)]


def test_a_textless_rich_reply_takes_the_text_read_by_id():
    existing = {"key": {"id": "R1"}, "messageType": "rich_response", "message": {}}
    fetched = _msg("999111@lid", "Sí, tiene pinta de que va a estar bien.", edited=False)
    assert MetaAiRepliesMixin._meta_ai_take_fuller_text(existing, fetched)
    assert existing["messageType"] == "conversation"
    assert existing["message"] == {"conversation": "Sí, tiene pinta de que va a estar bien."}
    assert existing["_rich_reply"] is True


class _Syncer:
    def __init__(self, lid=None):
        self._phone_to_lid = {"5511@s.whatsapp.net": lid} if lid else {}
        self.fetched = []

    def _fetch_meta_ai_reply(self, serialized):
        self.fetched.append(serialized)
        return None


def _empty(i, from_me=False):
    return {"key": {"id": i, "fromMe": from_me}, "messageType": "rich_response", "message": {}}


def _run_refresh(monkeypatch, syncer, jid, records):
    ran = []

    class _Now:
        def __init__(self, target=None, **kw):
            self.target = target

        def start(self):
            ran.append(1)
            self.target()

    monkeypatch.setattr("main_window.meta_ai_replies.threading.Thread", _Now)
    MetaAiRepliesMixin._refresh_textless_meta_replies(syncer, jid, records)
    return ran


def test_refresh_skips_groups(monkeypatch):
    s = _Syncer()
    assert _run_refresh(monkeypatch, s, "123@g.us", [_empty("A")]) == []


def test_refresh_reads_each_reply_once_and_tries_the_lid(monkeypatch):
    s = _Syncer(lid="9@lid")
    jid = "5511@s.whatsapp.net"
    _run_refresh(monkeypatch, s, jid, [_empty("A")])
    assert s.fetched == [f"false_{jid}_A", "false_9@lid_A"]
    s.fetched.clear()
    assert _run_refresh(monkeypatch, s, jid, [_empty("A")]) == []
    assert s.fetched == []


def test_refresh_keeps_the_newest_forty(monkeypatch):
    s = _Syncer()
    _run_refresh(monkeypatch, s, "5511@s.whatsapp.net", [_empty(f"I{n}") for n in range(50)])
    assert len(s.fetched) == 40 and s.fetched[0].endswith("I10")
