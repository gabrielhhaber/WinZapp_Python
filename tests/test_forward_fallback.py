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


def test_the_forward_request_carries_it():
    from pathlib import Path
    source = (Path(__file__).resolve().parent.parent
              / "client" / "main_window" / "message_actions.py").read_text(encoding="utf-8")
    assert 'payload["fallback"] = described' in source
    assert "forward_fallback(source_msg)" in source
