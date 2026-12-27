"""One announcement per continuous typing/recording session (both engines)."""
import pytest
import wx

from core import activity_session as sessions_mod
from core.activity_session import SESSION_SECONDS, end_activity, note_activity
from tests.test_presence_speech_gating import (
    ANA, GROUP_JID, PARTICIPANT_JID, _Stub, _Timer, _group_stub,
)


def test_repeat_inside_a_session_is_not_a_start():
    s = {}
    assert note_activity(s, "k", "recording", now=100) is True
    # The phone's ~10 s repeat (17.4 s, 27.5 s, 37.9 s in a real log).
    assert note_activity(s, "k", "recording", now=110.1) is False
    assert note_activity(s, "k", "recording", now=120.4) is False


def test_new_session_after_stop_kind_change_or_silence():
    s = {}
    note_activity(s, "k", "composing", now=100)
    assert note_activity(s, "k", "recording", now=105) is True
    end_activity(s, "k")
    assert note_activity(s, "k", "recording", now=106) is True
    assert note_activity(s, "k", "recording", now=106 + SESSION_SECONDS) is True


@pytest.fixture(autouse=True)
def _timers(monkeypatch):
    monkeypatch.setattr(wx, "CallLater", lambda *a, **k: _Timer())


@pytest.fixture
def clock(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(sessions_mod.time, "monotonic", lambda: now[0])
    from core import contact_presence
    monkeypatch.setattr(contact_presence.time, "monotonic", lambda: now[0])
    import main_window.group_activity as ga
    monkeypatch.setattr(ga.time, "monotonic", lambda: now[0])
    return now


def _private(stub, state):
    stub.on_presence_update(PARTICIPANT_JID, {
        PARTICIPANT_JID: {"lastKnownPresence": state, "lastSeen": None}})


def test_private_recording_repeated_every_ten_seconds_is_spoken_once(clock):
    stub = _Stub(conversation_jid=PARTICIPANT_JID)
    for _ in range(4):  # 0, 10.1, 20.2, 30.3 s
        _private(stub, "recording")
        clock[0] += 10.1
    assert stub.speak_output.outputs == ["Fulano está gravando áudio..."]


def test_private_paused_then_typing_again_is_spoken_again(clock):
    stub = _Stub(conversation_jid=PARTICIPANT_JID)
    _private(stub, "composing")
    clock[0] += 1
    _private(stub, "paused")
    clock[0] += 1
    _private(stub, "composing")
    assert len(stub.speak_output.outputs) == 2


def test_private_online_flag_between_repeats_does_not_end_the_session(clock):
    stub = _Stub(conversation_jid=PARTICIPANT_JID)
    _private(stub, "composing")
    clock[0] += 10.2
    _private(stub, "available")  # Neonize interleaves online presence
    _private(stub, "composing")
    assert len(stub.speak_output.outputs) == 1


def test_group_repeat_after_the_indicator_expiry_is_spoken_once(clock):
    timers = []
    stub = _group_stub()
    wx.CallLater = lambda ms, fn, *a, **k: timers.append(fn) or _Timer()
    stub._refresh_chat_row_in_list = lambda *a, **k: None
    for _ in range(3):
        stub.on_presence_update(GROUP_JID, {ANA: {"lastKnownPresence": "recording", "lastSeen": None}},
                                refresh_offline=False)
        clock[0] += 10  # the indicator expires, then the repeat arrives
        timers[-1]()
        clock[0] += 0.1
    assert stub.speak_output.outputs == ["Ana está gravando áudio..."]


def test_group_paused_then_recording_again_is_spoken_again(clock):
    stub = _group_stub()
    stub.on_presence_update(GROUP_JID, {ANA: {"lastKnownPresence": "recording", "lastSeen": None}})
    stub.on_presence_update(GROUP_JID, {ANA: {"lastKnownPresence": "paused", "lastSeen": None}})
    stub.on_presence_update(GROUP_JID, {ANA: {"lastKnownPresence": "recording", "lastSeen": None}})
    assert stub.speak_output.outputs == ["Ana está gravando áudio...", "Ana está gravando áudio..."]
