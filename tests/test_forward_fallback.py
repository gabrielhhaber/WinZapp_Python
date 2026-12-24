"""A forward carries the text it forwards, for a store that does not hold it.

The Neonize bridge forwards from its own store, which only has what it received
and decrypted itself. A message that arrived while the account was on another
engine, or that this device could not decrypt, is shown by WinZapp but missing
there: its forward was refused (501) while the messages around it went through,
so forwarding a selection often delivered only some of it. The bridge builds the
text from the client's description only when its store misses
(neonize_bridge/forwarding.py, described()).
"""

import pytest

from core.forward_fallback import forward_fallback


def _msg(message):
    return {"key": {"id": "X", "remoteJid": "5511@s.whatsapp.net"}, "message": message}


def test_a_text_message_is_described_whole():
    long_text = "a" * 5000
    assert forward_fallback(_msg({"conversation": "oi"})) == {"type": "chat", "body": "oi"}
    assert forward_fallback(_msg({"extendedTextMessage": {"text": long_text}}))["body"] == long_text


def test_a_wrapped_text_is_found():
    wrapped = {"ephemeralMessage": {"message": {"extendedTextMessage": {"text": "oi"}}}}
    assert forward_fallback(_msg(wrapped)) == {"type": "chat", "body": "oi"}


@pytest.mark.parametrize("msg", [
    None, {}, _msg({}), _msg({"conversation": "  "}),
    _msg({"imageMessage": {"caption": "foto"}}),
    _msg({"audioMessage": {"ptt": True}}),
])
def test_what_is_not_text_is_not_described(msg):
    assert forward_fallback(msg) is None


def test_the_forward_request_carries_it(monkeypatch):
    from tests.god_modules import patch_main_global
    from tests.test_forward_keep_link_preview import (
        SOURCE, TARGET, _plain, _Response, _Window)
    posted = []

    def _post(url, json=None, headers=None, timeout=None):
        posted.append(json)
        return _Response()

    patch_main_global(monkeypatch, "api_post", _post)
    msg = _plain()
    assert _Window().forward_message(SOURCE, msg["key"], TARGET, source_msg=msg) is True
    assert posted[0]["fallback"] == {"type": "chat", "body": "hi"}
    media = {"key": {"id": "IMG1", "remoteJid": SOURCE, "fromMe": False},
             "message": {"imageMessage": {"caption": "foto"}}}
    _Window().forward_message(SOURCE, media["key"], TARGET, source_msg=media)
    assert "fallback" not in posted[1]


def _forward_photo(monkeypatch, answers, neonize=True):
    """Forwards a photo against `answers` (the engine's replies, in order)."""
    from tests.god_modules import patch_main_global
    from tests.test_forward_keep_link_preview import SOURCE, TARGET, _Window
    monkeypatch.setattr("time.sleep", lambda _s: None)
    timeouts, left = [], list(answers)

    def _post(url, json=None, headers=None, timeout=None):
        timeouts.append(timeout)
        answer = left.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return answer

    patch_main_global(monkeypatch, "api_post", _post)
    media = {"key": {"id": "IMG1", "remoteJid": SOURCE, "fromMe": False},
             "message": {"imageMessage": {}}}
    done = _Window(neonize).forward_message(SOURCE, media["key"], TARGET, source_msg=media)
    return done, timeouts, media


def _refusal(status, text):
    from types import SimpleNamespace
    return SimpleNamespace(status_code=status, text=text)


def test_a_media_gives_the_engine_time_to_ask_the_phone(monkeypatch):
    done, timeouts, _ = _forward_photo(monkeypatch, [_refusal(200, "{}")])
    assert done and timeouts[0] > 55


def test_wppconnect_never_asks_the_phone_and_is_not_waited_for(monkeypatch):
    done, timeouts, _ = _forward_photo(monkeypatch, [_refusal(200, "{}")], neonize=False)
    assert done and timeouts == [20]


def test_a_file_that_cannot_be_had_is_asked_once_and_the_reason_kept(monkeypatch):
    from core import media_failure
    done, timeouts, media = _forward_photo(
        monkeypatch, [_refusal(504, '{"code": "media_retry_no_answer"}')])
    assert not done and len(timeouts) == 1
    assert media_failure.failure_key(media) == "media_download_phone_no_answer"


def test_any_other_failure_is_still_tried_again_and_drops_an_old_reason(monkeypatch):
    from core import media_failure
    media_failure.note("IMG1", '{"code": "media_gone_from_phone"}')
    done, timeouts, media = _forward_photo(
        monkeypatch, [_refusal(500, "{}"), OSError("reset")])
    assert not done and len(timeouts) == 2
    assert media_failure.failure_key(media) == media_failure.GENERIC_KEY
