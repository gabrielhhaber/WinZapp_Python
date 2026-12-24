"""A spoken reply from Muse keeps its text, says it has audio and plays it."""
import json
from types import SimpleNamespace

import pytest

from core.reply_audio import reply_audio_from_wpp, reply_as_audio_message, take_reply_audio
from core.websocket_client import WebSocketClient
from main_window.meta_ai_replies import MetaAiRepliesMixin
from ui.conversation_panel.message_list import MessageListMixin
from ui.conversation_panel.message_rendering import MessageRenderingMixin

AUDIO = {"mimetype": "audio/mpeg", "seconds": 12, "fileLength": 4096}


def _wpp(kind="audio", **extra):
    media = {"media_type": kind, "mime_type": "audio/mpeg", "direct_path": "/v/t62/x",
             "file_length": 4096, "seconds": 12}
    return {"id": {"fromMe": False, "remote": "1@bot", "id": "A1",
                   "_serialized": "false_1@bot_A1"},
            "from": "1@bot", "to": "2@c.us", "t": 1798114612, "type": "rich_response", "body": "",
            "richResponse": {"fragments": [{"type": "Text", "text": "hello"}]},
            "unifiedResponse": {"passthrough_payload": {"jarvis_envelope": json.dumps(
                {"file_metadata": {"f": {"encrypted_media": media}}})}}, **extra}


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
    def __init__(self):
        self.played, self.shown = [], []

    def _is_separator(self, msg):
        return False

    def _toggle_audio_message_playback(self, msg):
        self.played.append(msg["message"]["audioMessage"]["seconds"])

    def _message_own_links(self, msg):
        return []

    def _show_message_text_popup(self, msg):
        self.shown.append(msg)


def test_enter_and_space_play_a_spoken_reply_and_leave_other_texts_alone():
    panel = _Panel()
    panel.activate_message(_row())
    assert panel._space_toggles_playback(_row()) is True
    assert panel.played == [12, 12] and panel.shown == []
    panel.activate_message(_row(audio=False))
    assert panel._space_toggles_playback(_row(audio=False)) is False
    assert panel.played == [12, 12] and len(panel.shown) == 1


def test_the_row_says_it_has_audio_before_the_text():
    panel = MessageRenderingMixin.__new__(MessageRenderingMixin)
    panel.main_window = SimpleNamespace(i18n=SimpleNamespace(t=lambda key: key), settings={},
                                        app_name="WinZapp")
    panel._format_duration = lambda seconds: "0:12"
    assert panel._get_message_content(_row(text="hello")) == \
        "message_type_audio, duration: 0:12, hello"
    assert panel._get_message_content(_row(audio=False, text="hello")) == "hello"


def test_an_audio_that_arrives_after_the_text_is_taken_once():
    stored, fetched = _row(audio=False), _row()
    assert MetaAiRepliesMixin._meta_ai_take_fuller_text(stored, fetched) is True
    assert stored["message"]["replyAudio"] == AUDIO
    assert MetaAiRepliesMixin._meta_ai_take_fuller_text(stored, fetched) is False
    # a copy without it never takes it away
    assert take_reply_audio(stored, _row(audio=False)) is False
    assert stored["message"]["replyAudio"] == AUDIO


def test_old_replies_get_their_audio_when_the_chat_opens_with_one_repaint(monkeypatch):
    monkeypatch.setattr("main_window.meta_ai_replies.wx.CallAfter", lambda f, *a: f(*a))
    monkeypatch.setattr("main_window.meta_ai_replies.threading.Thread", lambda target, **kw:
                        SimpleNamespace(start=target))
    rows = []
    for number in range(3):
        row = _row(audio=False)
        row["key"]["id"] = f"R{number}"
        row["_rich_reply"] = True
        rows.append(row)
    asked, saved, painted = [], [], []

    class _Window(MetaAiRepliesMixin):
        chats = {"1@bot": {"messages": {"messages": {"records": rows}}}}
        ws = SimpleNamespace(_normalize_wpp_message=lambda raw: raw)
        db = SimpleNamespace(insert_messages_batch=lambda jid, batch: saved.append(len(batch)))
        _msg_bg_executor = SimpleNamespace(submit=lambda f, *a: f(*a))
        conversations_panel = SimpleNamespace(
            refresh_active_conversation_messages=lambda: painted.append(1))

        def _fetch_meta_ai_reply(self, serialized):
            asked.append(serialized)
            return {"R0": _row(), "R1": _row(audio=False), "R2": _row()}[serialized[-2:]]

    window = _Window()
    window._refresh_spoken_replies("1@bot")
    assert [bool(row["message"].get("replyAudio")) for row in rows] == [True, False, True]
    assert saved == [2] and painted == [1]
    window._refresh_spoken_replies("1@bot")         # nothing is asked for twice
    assert len(asked) == 3
