"""A forward offers this computer's copy of a media and sends it when asked
(core/forward_copy.py): the phone can often no longer give the file back."""

import base64
import json
import os
from types import SimpleNamespace

import pytest
from cryptography.fernet import Fernet

from core import forward_copy

KEY = Fernet.generate_key()
WANTED = SimpleNamespace(status_code=409, text=json.dumps({"code": forward_copy.WANTED}))
DONE = SimpleNamespace(status_code=200, text="{}")


def _msg(**message):
    return {"key": {"id": "true_1@g.us_MID_2@lid"}, "message": message}


@pytest.fixture
def stored(tmp_path, monkeypatch):
    """Writes the encrypted copy of a media, where the downloads put it."""
    monkeypatch.setattr(forward_copy, "stored_path", lambda msg, kind: real(
        msg, kind, lambda *parts: str(tmp_path.joinpath(*parts))))

    def write(folder, name, data=b"the file"):
        os.makedirs(tmp_path / folder, exist_ok=True)
        (tmp_path / folder / name).write_bytes(Fernet(KEY).encrypt(data))
    return write


real = forward_copy.stored_path


class _Engine:
    def __init__(self, *answers):
        self.answers, self.posted = list(answers), []

    def __call__(self, url, json=None, **options):
        self.posted.append(json)
        self.options = options
        return self.answers.pop(0)


def _forward(engine, msg, key=KEY):
    return forward_copy.post_forward(engine, "url", {"phone": "x"}, msg, key, timeout=5)


@pytest.mark.parametrize("folder,name,message", [
    ("voice_messages", "MID.msv", {"audioMessage": {"ptt": True}}),
    ("media", "MID.wzmedia", {"imageMessage": {"caption": "a"}}),
    ("media", "MID.wzmedia",
     {"documentWithCaptionMessage": {"message": {"documentMessage": {"fileName": "a.pdf"}}}}),
])
def test_the_copy_goes_only_after_the_engine_asks_for_it(stored, folder, name, message):
    stored(folder, name)
    engine = _Engine(WANTED, DONE)
    assert _forward(engine, _msg(**message)) is DONE
    first, second = engine.posted
    assert first == {"phone": "x", "localCopy": True}
    assert second == {"phone": "x", "copy": base64.b64encode(b"the file").decode()}
    assert engine.options == {"timeout": 5}


def test_an_engine_that_has_the_file_is_not_sent_the_copy(stored, monkeypatch):
    stored("media", "MID.wzmedia")
    monkeypatch.setattr(forward_copy, "_read", lambda *a: 1 / 0)
    engine = _Engine(DONE)
    assert _forward(engine, _msg(videoMessage={"seconds": 1})) is DONE


@pytest.mark.parametrize("msg", [
    None, _msg(), _msg(conversation="oi"), _msg(stickerMessage={"a": 1}),
    _msg(imageMessage={"a": 1})])
def test_without_a_copy_the_request_is_what_it_always_was(stored, msg):
    engine = _Engine(DONE)
    _forward(engine, msg)
    assert engine.posted == [{"phone": "x"}]


def test_a_copy_that_cannot_be_read_leaves_the_engine_to_ask_the_phone(stored):
    stored("media", "MID.wzmedia")
    engine = _Engine(WANTED, DONE)
    _forward(engine, _msg(imageMessage={"a": 1}), key=Fernet.generate_key())
    assert engine.posted[1] == {"phone": "x"}


def test_a_file_too_large_for_a_request_is_not_offered(stored, monkeypatch):
    monkeypatch.setattr(forward_copy, "MAX_BYTES", 10)
    stored("media", "MID.wzmedia", b"x" * 5000)
    engine = _Engine(DONE)
    _forward(engine, _msg(imageMessage={"a": 1}))
    assert engine.posted == [{"phone": "x"}]


def test_another_failure_is_handed_back_as_it_is(stored):
    stored("media", "MID.wzmedia")
    failed = SimpleNamespace(status_code=500, text="{}")
    engine = _Engine(failed)
    assert _forward(engine, _msg(imageMessage={"a": 1})) is failed
