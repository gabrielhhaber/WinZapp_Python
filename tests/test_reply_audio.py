"""A spoken reply from Muse keeps its text, says it has audio and plays it."""
import importlib.util
import json
import logging
from pathlib import Path
from types import SimpleNamespace

import pytest

from core.connection_engine import NEONIZE, WPPCONNECT
from core.reply_audio import (
    replace_message, reply_audio_from_wpp, reply_as_audio_message, take_reply_audio)
from core.websocket_client import WebSocketClient
from main_window.meta_ai_replies import MetaAiRepliesMixin
from ui.conversation_panel.message_list import MessageListMixin
from ui.conversation_panel.message_rendering import MessageRenderingMixin

AUDIO = {"mimetype": "audio/mpeg", "seconds": 12, "fileLength": 4096}


MEDIA = {"media_type": "audio", "mime_type": "audio/mpeg", "direct_path": "/v/t62/x",
         "file_length": 4096, "seconds": 12, "media_key_b64": "a2V5",
         "file_sha256_b64": "c2hh", "file_enc_sha256_b64": "ZW5j"}


def _wpp(kind="audio", files=None, **extra):
    files = [{**MEDIA, "media_type": kind}] if files is None else files
    return {"id": {"fromMe": False, "remote": "1@bot", "id": "A1",
                   "_serialized": "false_1@bot_A1"},
            "from": "1@bot", "to": "2@c.us", "t": 1798114612, "type": "rich_response", "body": "",
            "richResponse": {"fragments": [{"type": "Text", "text": "hello"}]},
            "unifiedResponse": {"passthrough_payload": {"jarvis_envelope": json.dumps(
                {"file_metadata": {str(n): {"encrypted_media": media}
                                   for n, media in enumerate(files)}})}}, **extra}


def _row(audio=True, text="see https://exemplo.com"):
    message = {"conversation": text}
    if audio:
        message["replyAudio"] = dict(AUDIO)
    return {"key": {"id": "A1", "remoteJid": "1@bot", "fromMe": False},
            "messageType": "conversation", "message": message}


class _Normalizer:
    main_window = SimpleNamespace()
    _normalize_wpp_message = WebSocketClient._normalize_wpp_message
    _clean_jid = WebSocketClient._clean_jid


def test_the_text_and_the_audio_are_both_kept():
    row = _Normalizer()._normalize_wpp_message(_wpp())
    assert row["messageType"] == "conversation"
    assert row["message"] == {"conversation": "hello", "replyAudio": AUDIO}


@pytest.mark.parametrize("wpp", [
    None, {}, {"unifiedResponse": {}}, _wpp("image"),
    {"unifiedResponse": {"passthrough_payload": {"jarvis_envelope": "not json"}}}])
def test_a_reply_without_audio_gains_nothing(wpp):
    assert reply_audio_from_wpp(wpp) == {}


def test_the_audio_plays_under_the_replys_own_id_and_the_row_is_untouched():
    row = _row()
    audio = reply_as_audio_message(row)
    assert audio["key"] == row["key"] and audio["message"] == {"audioMessage": AUDIO}
    assert row["messageType"] == "conversation"
    assert reply_as_audio_message(_row(audio=False)) == {}


class _Panel(MessageListMixin):
    def __init__(self, engine=NEONIZE):
        self.main_window = SimpleNamespace(wpp_engine=engine)
        self.played, self.shown = [], []

    def _is_separator(self, msg):
        return False

    def _toggle_audio_message_playback(self, msg):
        self.played.append(msg["message"]["audioMessage"]["seconds"])

    def _message_own_links(self, msg):
        return []

    def _show_message_text_popup(self, msg, say_why=True):
        self.shown.append(msg)


def test_enter_and_space_play_a_spoken_reply_and_leave_other_texts_alone():
    panel = _Panel()
    panel.activate_message(_row())
    assert panel._space_toggles_playback(_row()) is True
    assert panel.played == [12, 12] and panel.shown == []
    panel.activate_message(_row(audio=False))
    assert panel._space_toggles_playback(_row(audio=False)) is False
    assert panel.played == [12, 12] and len(panel.shown) == 1


def test_on_wppconnect_the_reply_is_an_ordinary_text():
    """Nothing there is known to download the file, so nothing offers it."""
    panel = _Panel(WPPCONNECT)
    panel.activate_message(_row())
    assert panel._space_toggles_playback(_row()) is False
    assert panel.played == [] and len(panel.shown) == 1
    assert _content(_row(text="hello"), WPPCONNECT) == "hello"


def _content(row, engine):
    panel = MessageRenderingMixin.__new__(MessageRenderingMixin)
    panel.main_window = SimpleNamespace(i18n=SimpleNamespace(t=lambda key: key), settings={},
                                        app_name="WinZapp", wpp_engine=engine)
    panel._format_duration = lambda seconds: "0:12"
    return panel._get_message_content(row)


def test_the_row_says_it_has_audio_before_the_text():
    assert _content(_row(text="hello"), NEONIZE) == "message_type_audio, duration: 0:12, hello"
    assert _content(_row(audio=False, text="hello"), NEONIZE) == "hello"


def test_an_audio_that_arrives_after_the_text_is_taken_once():
    stored, fetched = _row(audio=False), _row()
    assert MetaAiRepliesMixin._meta_ai_take_fuller_text(stored, fetched) is True
    assert stored["message"]["replyAudio"] == AUDIO
    assert MetaAiRepliesMixin._meta_ai_take_fuller_text(stored, fetched) is False
    # a copy without it never takes it away
    assert take_reply_audio(stored, _row(audio=False)) is False
    assert stored["message"]["replyAudio"] == AUDIO


def test_a_fuller_text_or_an_edit_without_the_audio_keeps_it():
    stored = _row(text="hel")
    assert MetaAiRepliesMixin._meta_ai_take_fuller_text(stored, _row(audio=False, text="hello"))
    assert stored["message"] == {"conversation": "hello", "replyAudio": AUDIO}
    replace_message(stored, {"conversation": "bye"})
    assert stored["message"] == {"conversation": "bye", "replyAudio": AUDIO}
    plain = _row(audio=False)
    replace_message(plain, {"conversation": "bye"})
    assert plain["message"] == {"conversation": "bye"}


def _bridge_reader():
    path = Path(__file__).resolve().parent.parent / "neonize_bridge" / "muse.py"
    spec = importlib.util.spec_from_file_location("bridge_muse", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _without(name):
    return {key: value for key, value in MEDIA.items() if key != name}


@pytest.mark.parametrize("files, seconds", [
    ([MEDIA], 12),
    ([_without("direct_path"), {**MEDIA, "seconds": 7}], 7),
    ([{**MEDIA, "media_type": "image"}, {**MEDIA, "seconds": 7}], 7),
    ([{**MEDIA, "seconds": "soon"}, {**MEDIA, "seconds": 7}], 7),
    ([_without("media_key_b64")], None),
    ([{**MEDIA, "media_key_b64": ""}], None),
    ([{**MEDIA, "file_sha256_b64": "*"}], None),
    ([{**MEDIA, "media_key_timestamp_ms": "x"}], None),
    ([], None),
])
def test_the_client_and_the_bridge_choose_the_same_audio(files, seconds, monkeypatch):
    """They run in two processes; a row that offers an audio must be playable."""
    muse = _bridge_reader()
    # the engine's own message classes are not installed here
    monkeypatch.setattr(muse, "_audio_message", _parts_of(muse), raising=True)
    record = muse.audio_record(_wpp(files=files))
    assert (record or {}).get("seconds") == seconds
    assert reply_audio_from_wpp(_wpp(files=files)).get("seconds") == seconds


def _parts_of(muse):
    """`_audio_message` as it is, over a stand-in for neonize's classes."""
    import sys
    import types
    real = muse._audio_message

    class _Audio(dict):
        def SerializeToString(self):
            return self["audioMessage"]

    def build(media):
        name = "neonize.proto.waE2E.WAWebProtobufsE2E_pb2"
        parts = name.split(".")
        names = [".".join(parts[:n]) for n in range(1, len(parts) + 1)]
        saved = {n: sys.modules.get(n) for n in names}
        for n in names:
            sys.modules[n] = types.ModuleType(n)
            sys.modules[n].__path__ = []
        sys.modules[name].AudioMessage, sys.modules[name].Message = dict, _Audio
        try:
            return real(media)
        finally:
            for n, module in saved.items():
                if module is None:
                    sys.modules.pop(n, None)
                else:
                    sys.modules[n] = module
    return build


class _Window(MetaAiRepliesMixin):
    """Opens Muse's chat with *count* stored replies whose audio is missing."""
    wpp_engine = NEONIZE
    ws = SimpleNamespace(_normalize_wpp_message=lambda raw: raw)

    def __init__(self, answers, on_screen="1@bot"):
        self.rows = []
        for name in answers:
            row = _row(audio=False)
            row["key"]["id"], row["_rich_reply"] = name, True
            self.rows.append(row)
        self.answers, self.asked, self.saved = answers, [], []
        self.painted, self.rebuilt = [], []
        self.chats = {"1@bot": {"messages": {"messages": {"records": self.rows}}}}
        self.db = SimpleNamespace(
            insert_messages_batch=lambda jid, batch: self.saved.append(len(batch)))
        self._msg_bg_executor = SimpleNamespace(submit=lambda f, *a: f(*a))
        self.conversations_panel = SimpleNamespace(
            _matches_open_conversation=lambda jid: jid == on_screen,
            conversation=self.chats["1@bot"], _sorted_messages=self.rows,
            _repaint_message_rows=lambda ids: self.painted.append(ids) or True,
            refresh_active_conversation_messages=lambda: self.rebuilt.append(1))

    def _fetch_message_by_id(self, serialized):
        self.asked.append(serialized.rsplit("_", 1)[-1])
        return self.answers[self.asked[-1]]


@pytest.fixture
def workers(monkeypatch):
    """The passes started and not run yet."""
    started = []
    monkeypatch.setattr("main_window.meta_ai_replies.wx.CallAfter", lambda f, *a: f(*a))
    monkeypatch.setattr("main_window.meta_ai_replies.threading.Thread", lambda target, **kw:
                        SimpleNamespace(start=lambda: started.append(target)))
    return started


def test_old_replies_get_their_audio_when_the_chat_opens_and_only_their_rows_change(workers):
    window = _Window({"R0": _row(), "R1": _row(audio=False), "R2": _row()})
    window._refresh_spoken_replies("1@bot")
    workers.pop()()
    assert [bool(row["message"].get("replyAudio")) for row in window.rows] == [True, False, True]
    assert window.saved == [2] and window.painted == [{"R0", "R2"}] and window.rebuilt == []
    window._refresh_spoken_replies("1@bot")         # nothing is asked for twice
    assert workers == [] and len(window.asked) == 3


def test_opening_the_chat_again_starts_no_second_worker(workers):
    window = _Window({"R0": _row(), "R1": _row()})
    for _ in range(4):
        window._refresh_spoken_replies("1@bot")
    assert len(workers) == 1
    workers.pop()()
    assert workers == [] and window.asked == ["R0", "R1"]


def test_only_a_reply_that_got_no_answer_is_asked_for_again(workers):
    """{} is the server saying that it has none; None is no answer."""
    window = _Window({"R0": {}, "R1": None})
    for _ in range(3):
        window._refresh_spoken_replies("1@bot")
        workers.pop()()
    assert window.asked == ["R0", "R1", "R1", "R1"]


def test_older_pages_asked_for_meanwhile_come_next_and_the_oldest_are_reached(workers):
    window = _Window({f"R{n}": {} for n in range(5)})
    window._SPOKEN_REPLY_REFRESH_MAX = 2
    window._refresh_spoken_replies("1@bot")
    window._refresh_spoken_replies("1@bot")
    workers.pop(0)()
    assert window.asked == ["R3", "R4"] and len(workers) == 1
    workers.pop(0)()
    assert window.asked == ["R3", "R4", "R1", "R2"] and workers == []


def test_another_open_conversation_is_not_repainted(workers):
    window = _Window({"R0": _row()}, on_screen="2@s.whatsapp.net")
    window._refresh_spoken_replies("1@bot")
    workers.pop()()
    assert window.saved == [1] and window.painted == [] and window.rebuilt == []


def test_a_failed_save_is_logged_without_ids(workers, caplog):
    window = _Window({"R0": _row()})
    window.db.insert_messages_batch = lambda jid, batch: 1 / 0
    window._refresh_spoken_replies("1@bot")
    with caplog.at_level(logging.ERROR):
        workers.pop()()
    assert "ZeroDivisionError" in caplog.text and "@bot" not in caplog.text


def test_wppconnect_is_not_asked(workers):
    window = _Window({"R0": _row()})
    window.wpp_engine = WPPCONNECT
    window._refresh_spoken_replies("1@bot")
    assert workers == []


@pytest.mark.parametrize("status, expected", [(404, {}), (410, {}), (500, None), (401, None)])
def test_only_a_definite_answer_counts_as_one(monkeypatch, status, expected):
    monkeypatch.setattr("main_window.meta_ai_replies.api_get",
                        lambda *a, **kw: SimpleNamespace(status_code=status))
    window = SimpleNamespace(wpp_server="http://x", wpp_port=1, token="t")
    window._request_message_by_id = lambda s: MetaAiRepliesMixin._request_message_by_id(window, s)
    assert MetaAiRepliesMixin._fetch_message_by_id(window, "false_1@bot_A") == expected


def test_no_answer_is_told_from_an_empty_one(monkeypatch):
    def refuse(*a, **kw):
        raise TimeoutError()
    monkeypatch.setattr("main_window.meta_ai_replies.api_get", refuse)
    window = SimpleNamespace(wpp_server="http://x", wpp_port=1, token="t")
    window._request_message_by_id = lambda s: MetaAiRepliesMixin._request_message_by_id(window, s)
    assert MetaAiRepliesMixin._fetch_message_by_id(window, "false_1@bot_A") is None
    with pytest.raises(TimeoutError):
        window._request_message_by_id("false_1@bot_A")
