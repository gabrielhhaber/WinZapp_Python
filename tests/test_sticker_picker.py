"""Sending and favouriting stickers: what the picker shows (core/sticker_picker),
the /stickers/ calls (main_window/sticker_api) and the conversation's sticker
actions (ui/conversation_panel/sticker_sending). No wx window is created."""

import base64
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

import main_window.sticker_api as sticker_api
import ui.conversation_panel.sticker_sending as sticker_sending
from core.sticker_picker import (
    FAVORITES, RECENT, answer_list, error_key, favorite_hashes, is_favorite, pack_label,
    source_at, source_key, source_labels, sticker_rows, with_favorite, without,
)
from main_window.sticker_api import StickerApiMixin, StickerError
from ui.conversation_panel.sticker_sending import StickerSendingMixin, sticker_menu_keys

I18N = SimpleNamespace(t=lambda key: {
    "sticker_pack_by": "by {publisher}", "sticker_numbered": "sticker {number}",
}.get(key, key))


def _hash(letter):
    return base64.b64encode(letter.encode() * 32).decode()


def _sticker(letter="a", **extra):
    out = {"id": _hash(letter), "filehash": _hash(letter), "mediaKey": _hash("k"),
           "directPath": "/v/t62/" + letter, "mimetype": "image/webp"}
    out.update(extra)
    return out


PACKS = [{"id": "p1", "name": "Cats", "publisher": "WhatsApp", "animated": True},
         {"id": "p2", "name": ""}]


def test_the_sources_are_favorites_recent_then_each_pack():
    assert source_labels(PACKS, I18N) == [
        "sticker_favorites", "sticker_recent",
        "Cats, by WhatsApp, sticker_part_animated", "sticker_pack"]
    assert source_at(0, PACKS) == FAVORITES
    assert source_at(1, PACKS) == RECENT
    assert source_at(2, PACKS) is PACKS[0]
    assert source_at(4, PACKS) is None
    assert source_at(-1, PACKS) is None
    assert source_key(PACKS[0]) == "pack:p1" and source_key(RECENT) == "recent"
    assert pack_label({"name": "Dogs"}, I18N) == "Dogs"


def test_rows_say_the_emojis_or_the_number():
    rows = sticker_rows([_sticker(emojis=["😀"]), _sticker("b")], I18N)
    assert rows[0].startswith("😀")
    assert rows[1].startswith("sticker 2")


def test_favorites_follow_each_change():
    first, second = _sticker("a"), _sticker("b")
    hashes = favorite_hashes([first])
    assert is_favorite(first, hashes) and not is_favorite(second, hashes)
    assert with_favorite([first], second, True) == [second, first]
    assert with_favorite([first, second], first, False) == [second]
    assert with_favorite([first], first, True) == [first]
    assert without([first, second], first["filehash"]) == [second]


def test_an_answer_that_is_not_a_success_is_refused():
    assert answer_list({"status": "success", "response": [_sticker(), {"bad": 1}]}) == [_sticker()]
    for body in (None, {"status": "error"}, {"status": "success", "response": {}}):
        with pytest.raises(ValueError):
            answer_list(body)


def test_route_codes_become_messages():
    assert error_key("sticker_not_sendable", "x") == "sticker_error_not_sendable"
    assert error_key("", "sticker_error_send") == "sticker_error_send"
    assert error_key("sticker_unconfirmed", "x") == "send_not_confirmed_error"
    assert error_key("quoted_message_not_found", "x") == "sticker_error_quote_missing"
    assert error_key(None, "y") == "y"


# ── main_window/sticker_api ─────────────────────────────────────────────────

class _Response:
    def __init__(self, status, body):
        self.status_code, self._body = status, body

    def json(self):
        if isinstance(self._body, Exception):
            raise self._body
        return self._body


class Window(StickerApiMixin):
    wpp_server, wpp_port, token = "http://127.0.0.1", 6300, "tok"

    def _resolve_jid_for_send(self, jid):
        return jid.replace("@s.whatsapp.net", "@c.us")

    def _serialize_msg_id(self, chat, key, full=None):
        return f"{str(key.get('fromMe', False)).lower()}_{chat}_{key['id']}"


class _Calls(list):
    answer = None


@pytest.fixture
def calls(monkeypatch):
    seen = _Calls()

    def fake(method):
        def call(url, **kwargs):
            seen.append((method, url.rsplit("/stickers/", 1)[1], kwargs.get("json")))
            return seen.answer
        return call
    seen.answer = _Response(200, {"status": "success", "response": []})
    monkeypatch.setattr(sticker_api, "api_get", fake("GET"))
    monkeypatch.setattr(sticker_api, "api_post", fake("POST"))
    return seen


def test_lists_are_read_with_a_get(calls):
    calls.answer = _Response(200, {"status": "success", "response": [_sticker()]})
    assert Window().list_favorite_stickers() == [_sticker()]
    assert Window().list_recent_stickers() == [_sticker()]
    assert [(m, p) for m, p, _ in calls] == [("GET", "favorites"), ("GET", "recent")]


def test_a_descriptor_is_sent_quoting_the_reply(calls):
    quoted = {"key": {"id": "Q1", "fromMe": True}}
    Window().send_sticker("1@s.whatsapp.net", sticker=_sticker(), quoted=quoted)
    method, path, payload = calls[0]
    assert (method, path) == ("POST", "send")
    assert payload == {"phone": "1@c.us", "isGroup": False, "isNewsletter": False,
                       "sticker": _sticker(), "quotedMessageId": "true_1@c.us_Q1"}


def test_a_received_sticker_is_sent_again_by_its_message(calls):
    Window().send_sticker("1@s.whatsapp.net", source_jid="2@s.whatsapp.net",
                          msg_key={"id": "M1", "fromMe": False})
    assert calls[0][2] == {"phone": "1@c.us", "isGroup": False, "isNewsletter": False,
                           "messageId": "false_2@c.us_M1"}


def test_a_group_is_flagged_so_the_server_does_not_check_it_as_a_number(calls):
    Window().send_sticker("1203@g.us", sticker=_sticker())
    assert calls[0][2]["phone"] == "1203@g.us"
    assert calls[0][2]["isGroup"] is True


def test_favorite_and_recent_calls(calls):
    window = Window()
    window.set_sticker_favorite(True, sticker=_sticker())
    calls.answer = _Response(200, {"status": "success", "response": {"favorite": True}})
    assert window.sticker_is_favorite("2@s.whatsapp.net", {"id": "M1"}) is True
    calls.answer = _Response(200, {"status": "success", "response": {"removed": True}})
    assert window.forget_recent_sticker(_hash("a")) is True
    assert [(p, body) for _, p, body in calls] == [
        ("favorite", {"favorite": True, "sticker": _sticker()}),
        ("favorite-state", {"messageId": "false_2@c.us_M1"}),
        ("recent/remove", {"id": _hash("a")})]


@pytest.mark.parametrize("answer,code", [
    (_Response(422, {"status": "error", "code": "sticker_not_sendable"}), "sticker_not_sendable"),
    (_Response(500, ValueError("not json")), "sticker_unconfirmed"),
    (_Response(404, ValueError("an engine without the route")), ""),
    (_Response(500, {"status": "error", "code": "quoted_message_not_found"}),
     "quoted_message_not_found"),
    (_Response(200, {"status": "error"}), ""),
])
def test_a_refusal_raises_with_its_code(calls, answer, code):
    calls.answer = answer
    with pytest.raises(StickerError) as raised:
        Window().send_sticker("1@s.whatsapp.net", sticker=_sticker())
    assert raised.value.code == code


# ── ui/conversation_panel/sticker_sending ───────────────────────────────────

def test_the_menu_items_of_sticker_messages():
    assert sticker_menu_keys({"messageType": "stickerMessage"}) == [
        "sticker_send_again", "sticker_favorite_toggle"]
    assert sticker_menu_keys({"messageType": "stickerPackMessage"}) == ["sticker_pack_show"]
    assert sticker_menu_keys({"messageType": "stickerMessage", "_local_pending": True}) == []
    assert sticker_menu_keys({"messageType": "conversation"}) == []


class _Inline:
    """threading.Thread and wx.CallAfter, run where they are called."""

    def __init__(self, target, **_kwargs):
        self._target = target

    def start(self):
        self._target()


@pytest.fixture
def inline(monkeypatch):
    monkeypatch.setattr(sticker_sending.threading, "Thread", _Inline)
    monkeypatch.setattr(sticker_sending.wx, "CallAfter", lambda fn, *a: fn(*a))


class Panel(StickerSendingMixin):
    def __init__(self, jid="1@s.whatsapp.net"):
        self.conversation = {"remoteJid": jid}
        self._quoted_message = {"key": {"id": "Q"}}
        self._on_cancel_reply = Mock()
        self.main_window = SimpleNamespace(i18n=I18N, output=Mock(), send_sticker=Mock(),
                                           sticker_is_favorite=Mock(return_value=False),
                                           set_sticker_favorite=Mock())


def test_sending_quotes_the_reply_and_says_it_was_sent(inline):
    panel = Panel()
    panel._send_sticker(sticker=_sticker())
    panel.main_window.send_sticker.assert_called_once_with(
        "1@s.whatsapp.net", sticker=_sticker(), source_jid="", msg_key=None,
        quoted={"key": {"id": "Q"}})
    panel._on_cancel_reply.assert_called_once()
    panel.main_window.output.assert_called_once_with("sticker_sent")


def test_a_refused_send_says_why(inline):
    panel = Panel()
    panel.main_window.send_sticker.side_effect = StickerError("sticker_not_sendable")
    panel._send_sticker(source_msg={"key": {"id": "M", "remoteJid": "2@s.whatsapp.net"}})
    assert panel.main_window.send_sticker.call_args.kwargs["msg_key"] == {
        "id": "M", "remoteJid": "2@s.whatsapp.net"}
    panel.main_window.output.assert_called_once_with("sticker_error_not_sendable")


def test_no_sticker_goes_to_a_channel(inline):
    panel = Panel("123@newsletter")
    panel.main_window._channel_post_kinds = ()
    panel._send_sticker(sticker=_sticker())
    panel.main_window.send_sticker.assert_not_called()


def test_toggling_a_favorite_turns_the_state_around(inline):
    panel = Panel()
    key = {"id": "M", "remoteJid": "2@s.whatsapp.net"}
    panel._toggle_sticker_favorite({"key": key})
    panel.main_window.set_sticker_favorite.assert_called_once_with(
        True, source_jid="2@s.whatsapp.net", msg_key=key)
    panel.main_window.output.assert_called_once_with("sticker_favorite_added")
    panel.main_window.sticker_is_favorite.return_value = True
    panel._toggle_sticker_favorite({"key": key})
    assert panel.main_window.set_sticker_favorite.call_args.args == (False,)
    assert panel.main_window.output.call_args.args == ("sticker_favorite_removed",)


def test_a_send_outlasts_the_engine_asking_the_phone_for_the_file():
    """Giving up first would say "not sent" of a sticker that then goes out."""
    import re
    from pathlib import Path

    from main_window.sticker_api import SEND_TIMEOUT
    source = (Path(__file__).resolve().parents[1] / "neonize_bridge" / "media_retry.py"
              ).read_text(encoding="utf-8")
    budget = float(re.search(r"^BUDGET = ([\d.]+)", source, re.M)[1])
    assert SEND_TIMEOUT >= budget + 30


def test_an_answer_that_never_came_is_not_a_sticker_that_was_not_sent(monkeypatch):
    """Said to have failed, it is sent again, and the chat gets two."""
    import requests
    from urllib3.exceptions import NewConnectionError

    def fails(error):
        def post(*args, **kwargs):
            raise error
        monkeypatch.setattr(sticker_api, "api_post", post)

    for lost in (requests.ReadTimeout(), requests.ConnectionError("aborted")):
        fails(lost)
        with pytest.raises(StickerError) as raised:
            Window().send_sticker("1@s.whatsapp.net", sticker=_sticker())
        assert raised.value.code == "sticker_unconfirmed"
    fails(requests.ConnectionError(NewConnectionError(None, "refused")))
    with pytest.raises(requests.ConnectionError):       # it never left
        Window().send_sticker("1@s.whatsapp.net", sticker=_sticker())


def test_the_quoted_message_goes_described_for_an_engine_that_lacks_it(calls):
    quoted = {"key": {"id": "Q1", "fromMe": True, "remoteJid": "1@s.whatsapp.net"},
              "message": {"conversation": "oi"}}
    Window().send_sticker("1@s.whatsapp.net", sticker=_sticker(), quoted=quoted)
    described = calls[0][2]["quotedMessage"]
    assert (described["type"], described["body"], described["fromMe"]) == ("chat", "oi", True)
