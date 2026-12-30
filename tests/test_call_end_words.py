"""Why a call ended is spoken (core/call_end_words.py), whichever place ends it."""
import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from core import call_teardown
from core.call_end_words import call_end_key, call_end_message, forget_call_end, note_call_end
from main import MainWindow

PEER = "5511999999999@s.whatsapp.net"


@pytest.mark.parametrize("call, connected, key", [
    # a call this user placed, before anybody answered
    ({"outgoing": True, "end_state": "REJECTED"}, False, "call_end_declined"),
    ({"outgoing": True, "end_state": "REJECTED", "end_reason": "busy"}, False, "call_end_busy"),
    ({"outgoing": True, "end_state": "NOT_ANSWERED"}, False, "call_end_no_answer"),
    ({"outgoing": True, "end_state": "FAILED"}, False, "call_end_failed"),
    ({"outgoing": True, "end_state": "ENDED"}, False, "voice_call_ended"),
    ({"outgoing": True}, False, "voice_call_ended"),
    ({"outgoing": True, "is_group": True, "end_state": "REJECTED"}, False, "call_end_group_no_answer"),
    ({"outgoing": True, "is_group": True, "end_state": "NOT_ANSWERED"}, False, "call_end_group_no_answer"),
    # once somebody was talking, only the connection is worth a word
    ({"outgoing": True, "end_state": "REJECTED"}, True, "voice_call_ended"),
    ({"outgoing": True, "end_state": "ENDED"}, True, "voice_call_ended"),
    ({"outgoing": False, "end_state": "FAILED"}, True, "call_end_connection_lost"),
    ({"outgoing": False, "end_state": "CONNECTION_LOST"}, False, "call_end_connection_lost"),
    # answered here and not connected yet
    ({"outgoing": False, "end_state": "FAILED"}, False, "call_end_failed"),
    ({"outgoing": False, "end_state": "REJECTED"}, False, "voice_call_ended"),
    ({"outgoing": False, "end_state": "HANDLED_REMOTELY"}, False, "call_ring_answered_elsewhere"),
    # a call link has nobody who declines
    ({"is_group": True, "call_link": "x", "end_state": "REJECTED"}, False, "voice_call_ended"),
    # the user hung up: whatever the engine calls it
    ({"outgoing": True, "hung_up": True, "end_state": "NOT_ANSWERED"}, False, "voice_call_ended"),
    ({"outgoing": True, "hung_up": True, "end_state": "FAILED"}, True, "voice_call_ended"),
])
def test_what_each_end_says(call, connected, key):
    assert call_end_key(call, connected) == key


def test_the_plain_end_never_hides_the_reason_whichever_comes_first():
    for order in (("ENDED", "REJECTED"), ("REJECTED", "ENDED")):
        call = {"outgoing": True}
        for state in order:
            note_call_end(call, state, "busy" if state == "REJECTED" else "")
        assert call_end_key(call, False) == "call_end_busy"
    forget_call_end(call)           # the page said that the call goes on
    note_call_end(call, "NOT_ANSWERED")
    assert call_end_key(call, False) == "call_end_no_answer"


def test_every_word_exists_in_the_catalog():
    keys = json.loads(Path("client/languages/winzapp.keys").read_text(encoding="utf-8"))
    source = Path("client/core/call_end_words.py").read_text(encoding="utf-8")
    said = set(re.findall(r'"((?:call_end|call_ring|voice_call)_[a-z_]+)"', source))
    assert len(said) > 5 and said <= set(keys)


def test_a_jid_is_never_spoken_as_the_name():
    i18n = SimpleNamespace(t=lambda key: key + " {name}")
    said = call_end_message(i18n, {"outgoing": True, "end_state": "REJECTED", "name": PEER}, False)
    assert PEER not in said and "unknown_contact" in said


# ------------------------------------------- the places that end a call
class _Window:
    on_voice_call_state_event = MainWindow.on_voice_call_state_event
    _end_ringing_calls_from_state_event = MainWindow._end_ringing_calls_from_state_event
    _end_active_call_locally = MainWindow._end_active_call_locally
    _normalize_jid = staticmethod(MainWindow._normalize_jid)
    _chat_jids_equivalent = MainWindow._chat_jids_equivalent
    _jid_address_forms = MainWindow._jid_address_forms
    end_active_call = MainWindow.end_active_call

    def __init__(self, connected=False, **call):
        self._active_voice_call = {"call_id": "C1", "peer_jid": PEER, "name": "Maria", **call}
        self._voice_call_last_announced_state = "ACTIVE" if connected else ""
        self._lid_to_phone = self._phone_to_lid = {}
        self.i18n = SimpleNamespace(t=lambda key: key)
        self.said = []

    def output(self, text, interrupt=False):
        self.said.append(text)

    def _confirm_call_ended(self, active, call_id, peer_jid, **_kw):
        self._end_active_call_locally(active, call_id, peer_jid)      # the engine said "gone"

    def _stop_voice_call_audio(self, grace_seconds=0.0, **_kw):
        self._active_voice_call = None
        self._voice_call_last_announced_state = ""

    def _sync_voice_call_bar(self):
        pass

    _watch_ended_call_log = _ensure_page_call_ended = lambda self, *a, **k: None


def _end(state, **more):
    return {"event": "ended", "state": state, "id": "C1", "peerJid": PEER, **more}


@pytest.mark.parametrize("event, connected, key", [
    (_end("REJECTED"), False, "call_end_declined"),
    (_end("REJECTED", endReason="busy"), False, "call_end_busy"),
    (_end("NOT_ANSWERED"), False, "call_end_no_answer"),
    (_end("FAILED"), True, "call_end_connection_lost"),
    (_end("ENDED"), True, "voice_call_ended"),
])
def test_the_end_of_the_call_in_progress(event, connected, key):
    window = _Window(connected, outgoing=True)
    window.on_voice_call_state_event(event)
    assert window.said == [key]


def test_hanging_up_does_not_say_that_the_other_person_did_not_answer(monkeypatch):
    monkeypatch.setattr("main_window.calls.threading.Thread",
                        lambda **kw: SimpleNamespace(start=lambda: None))
    window = _Window(outgoing=True)
    window.end_active_call(source="a test")
    window.on_voice_call_state_event(_end("NOT_ANSWERED"))
    assert window.said == ["voice_call_ended"]


@pytest.mark.parametrize("answers, key", [
    ((True,), "call_end_connection_lost"), ((None,), "call_end_connection_lost"),
    ((False,), "voice_call_ended"),
])
def test_a_call_that_outlived_the_connection_does_not_end_in_silence(monkeypatch, answers, key):
    monkeypatch.setattr(call_teardown.wx, "CallAfter", lambda function: function())
    window = _Window(True)
    window.now = 0.0

    def pause(seconds):
        window.now += seconds

    monkeypatch.setattr(call_teardown, "_bridge_call_live", lambda *_a: answers[0])
    call_teardown._hold_call(window, window._active_voice_call, pause, lambda: window.now)
    assert window.said == [key] and window._active_voice_call is None


def test_a_call_ended_with_the_connection_says_so_but_leaving_the_account_does_not(monkeypatch):
    monkeypatch.setattr(call_teardown.wx, "CallAfter", lambda function: function())
    lost, leaving = _Window(True), _Window(True)
    call_teardown.connection_lost(lost, "a drop")
    call_teardown.drop_calls(leaving, "the user left")
    assert lost.said == ["call_end_connection_lost"] and leaving.said == []
