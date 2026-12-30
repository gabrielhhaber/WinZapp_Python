"""A call that comes in during another one (main_window/call_waiting.py): it beeps and
is announced without touching the call in progress, and can be answered in its place."""
import threading
from types import SimpleNamespace
from unittest.mock import MagicMock

import pytest

from core import call_tone_player as ctp
from core import silenced_calls
from main import MainWindow
from main_window import call_waiting
from tests.locales import load_strings, registered_locale_codes
from tests.test_incoming_call_alert import _MainStub, _offer
from ui.accessible import split_mnemonic
from ui.dialogs.incoming_call import IncomingCallDialog, first_focus

MARIA = "5511999999999@s.whatsapp.net"


class _Popup:
    def __init__(self, waiting):
        self.waiting, self.closed = waiting, False

    def set_waiting(self, waiting):
        self.waiting = waiting

    def close_from_call_lifecycle(self):
        self.closed = True


class _Window(_MainStub):
    """A window in the call "current", whose requests are answered at once."""
    accept_incoming_call = MainWindow.accept_incoming_call
    silence_incoming_call = MainWindow.silence_incoming_call
    _on_stop_incoming_call_bar = MainWindow._on_stop_incoming_call_bar
    stop_all_incoming_call_alerts = MainWindow.stop_all_incoming_call_alerts
    end_active_call = MainWindow.end_active_call
    _stop_voice_call_audio = MainWindow._stop_voice_call_audio
    _sync_voice_call_bar = MainWindow._sync_voice_call_bar
    _raise_for_call_response = lambda self, response, action: response
    _uses_neonize = lambda self: True
    _start_call_camera = lambda self, **kw: self.cameras.append(True)
    _probe_call_camera = lambda self, **kw: self.cameras.append(False)
    _stop_call_camera = lambda self, **kw: None
    _is_self_jid = lambda self, jid: False
    is_chat_locked = lambda self, jid: False

    def __init__(self):
        super().__init__()
        self._neonize_calls = self._wa_connected = True
        self._call_action_lock = threading.Lock()
        self.posted, self.beeps, self.cameras = [], [], []
        self.voice_call_window, self.call_video_image = MagicMock(), MagicMock()
        self._active_voice_call = {"identity": "current", "call_id": "current",
                                   "peer_jid": "5511777777777@s.whatsapp.net",
                                   "media_epoch": "a" * 32, "outgoing": False}

    def _post_call_control(self, endpoint, payload, *, timeout=15):
        self.posted.append((endpoint, payload))

    def _ensure_page_call_ended(self, call_id, *, delay=0):
        super()._ensure_page_call_ended(call_id)

    def _start_voice_call_audio(self, identity, details, *, expected_call=None):
        return True

    def _show_incoming_call_dialog(self, identity, message):
        super()._show_incoming_call_dialog(identity, message)
        self._incoming_call_dialogs[identity] = _Popup(
            bool(self._incoming_call_details[identity].get("waiting")))

    def ring(self, call_id="second", **more):
        self.on_incoming_call_event({**_offer(call_id), **more})


class _Later:
    """wx.CallAfter with the event loop under the test's control."""

    def __init__(self):
        self.queue = []

    def __call__(self, fn, *args, **kw):
        self.queue.append(lambda: fn(*args, **kw))

    def run(self):
        while self.queue:
            self.queue.pop(0)()


@pytest.fixture(autouse=True)
def later(monkeypatch):
    later = _Later()
    monkeypatch.setattr("main.wx.CallAfter", later)
    monkeypatch.setattr("main.threading.Thread", lambda target=None, args=(), **kw:
                        SimpleNamespace(start=lambda: target(*args)))
    # what else the call window follows is not what these tests are about
    monkeypatch.setattr("main_window.calls.refresh_call_controls", lambda window: None)
    monkeypatch.setattr("main_window.calls.stop_typing_for_capture", lambda window: None)
    monkeypatch.setattr(call_waiting, "play_waiting_tone", lambda window: window.beeps.append(1))
    return later


def _end(call_id, **more):
    return {"event": "ended", "state": "ENDED", "id": call_id, "peerJid": MARIA, **more}


def test_a_call_during_another_beeps_and_leaves_the_current_one_alone():
    window = _Window()
    current = dict(window._active_voice_call)
    window.ring()
    window.on_voice_call_state_event(_offer("second"))      # the bridge tells both

    assert window.announcements == [("Fulano está te ligando.", True)]
    assert (window.beeps, window.call_incoming_sound.play_calls) == ([1], 0)
    assert window.ring_monitor_starts == []
    assert window._active_voice_call == current
    assert window._incoming_call_dialogs["second"].waiting is True
    assert window.posted == []


def test_without_the_popup_the_bar_offers_the_exchange():
    window = _Window()
    window.settings["calls"]["popup_enabled"] = False
    window.ring()
    assert window.incoming_call_bar.shown
    assert window.incoming_call_answer_button.text == "incoming_call_swap_button"
    # coming back to WinZapp does not put the focus on it (_on_window_activate)
    assert call_waiting.any_waiting(window)
    window._active_voice_call = None
    call_waiting.call_is_over(window)
    assert not call_waiting.any_waiting(window)


@pytest.mark.parametrize("change", [
    lambda window: setattr(window, "_uses_neonize", lambda: False),
    lambda window: window.settings["calls"].update(alerts_enabled=False),
    lambda window: window._active_voice_call.update(call_id="second"),     # offered again
])
def test_what_does_not_wait(change):
    window = _Window()
    change(window)
    window.ring()
    assert (window._active_incoming_calls, window.announcements, window.beeps) == ({}, [], [])


def _with_wppconnect():
    """Its server keeps the second call out of an engine that holds one, and says so
    in the event (api_patches/src/util/callWaiting.ts)."""
    window = _Window()
    window._uses_neonize = lambda: False
    window.ring(waiting=True)
    return window


def test_with_wppconnect_it_waits_when_the_server_keeps_it():
    window = _with_wppconnect()
    assert (window.beeps, window.call_incoming_sound.play_calls) == ([1], 0)
    assert window._incoming_call_dialogs["second"].waiting is True
    assert window._active_voice_call["call_id"] == "current"


def test_with_wppconnect_the_exchange_ends_one_call_and_then_answers_the_other(later):
    window = _with_wppconnect()
    window.accept_incoming_call("second")
    later.run()
    assert [post for post in window.posted if post[0] in ("end", "accept")] == [
        ("end", {"callId": "current"}), ("accept", {"callId": "second"})]
    # the page reports it once more when its engine gets the call: already answered
    window.on_incoming_call_event(_offer("second"))
    assert window._active_incoming_calls == {}


def test_with_wppconnect_it_rings_once_when_the_current_call_ends_by_itself(later):
    window = _with_wppconnect()
    window._stop_voice_call_audio()
    later.run()
    window.on_incoming_call_event(_offer("second"))         # now from the engine
    assert window.call_incoming_sound.play_calls == 1
    assert len(window.announcements) == 1


@pytest.mark.parametrize("silence", [
    lambda window: window.silence_incoming_call("second"),
    lambda window: window._on_stop_incoming_call_bar(),
])
def test_with_wppconnect_one_silenced_while_it_waited_does_not_ring_again(later, silence):
    window = _with_wppconnect()
    silence(window)
    said = list(window.announcements)
    window._stop_voice_call_audio()
    later.run()
    window.on_incoming_call_event(_offer("second"))         # now from the engine
    assert (window._active_incoming_calls, window.announcements) == ({}, said)
    window.on_incoming_call_event(_end("second"))           # over: a group may call again
    window.on_incoming_call_event(_offer("second"))
    assert window.call_incoming_sound.play_calls == 1


def test_what_is_kept_of_the_silenced_calls_is_bounded(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(silenced_calls.time, "monotonic", lambda: now[0])
    window = SimpleNamespace(_silenced_calls={})
    for number in range(silenced_calls.KEPT + 5):
        silenced_calls.silence(window, f"C{number}")
    assert len(window._silenced_calls) == silenced_calls.KEPT
    assert silenced_calls.is_silenced(window, "C24") and not silenced_calls.is_silenced(window, "C0")
    now[0] += silenced_calls.RING_SECONDS
    assert not silenced_calls.is_silenced(window, "C24")


@pytest.mark.parametrize("waiting", [True, False])
def test_coming_back_to_winzapp_goes_to_answer_only_when_nothing_would_end(later, waiting):
    window = _Window()
    window.incoming_call_answer_button.SetFocus = MagicMock()
    window.settings["calls"]["popup_enabled"] = False
    window.ring()
    window._incoming_call_details["second"]["waiting"] = waiting
    window.background_mode = True
    window._retry_pending_language_switch = lambda: None
    window._set_bookmark_zero_hotkey = window._pull_shared_shortcuts = lambda *args: None
    MainWindow._on_window_activate(window, MagicMock(GetActive=lambda: True))
    later.run()
    assert window.incoming_call_answer_button.SetFocus.called is not waiting


@pytest.mark.parametrize("enabled, beeps", [(True, 1), (False, 0)])
def test_the_beep_follows_the_sound_of_a_received_call(enabled, beeps):
    window = _Window()
    window.call_incoming_sound.pack_id = "default"
    window.settings["sound_events"] = {"default": {"call_incoming": {"enabled": enabled}}}
    window.ring()
    assert len(window.beeps) == beeps and len(window.announcements) == 1


@pytest.mark.parametrize("with_video, camera", [(None, True), (False, False)])
def test_answering_it_hangs_up_the_current_call_first(later, with_video, camera):
    window = _Window()
    window.ring(isVideo=True)
    popup = window._incoming_call_dialogs["second"]
    window.accept_incoming_call("second", with_video=with_video)
    window.accept_incoming_call("second", with_video=with_video)        # an impatient user
    later.run()

    assert [post for post in window.posted if post[0] in ("end", "accept")] == [
        ("end", {"callId": "current"}), ("accept", {"callId": "second"})]
    assert window._active_voice_call["call_id"] == "second"
    assert popup.closed and window._active_incoming_calls == {}
    assert window.cameras == [camera]
    assert window.announcements[-1] == ("Ligação atendida.", True)
    assert window.call_incoming_sound.play_calls == 0


def test_the_current_call_is_kept_when_the_answer_could_not_leave():
    window = _Window()
    window.ring()
    window._wa_connected = False
    window.accept_incoming_call("second")
    assert window.posted == [] and window._active_voice_call["call_id"] == "current"
    assert window.announcements[-1][0].startswith("Falha ao atender")
    assert "second" in window._active_incoming_calls


def test_a_caller_who_gives_up_during_the_exchange_is_not_answered(later):
    window = _Window()
    window.ring()
    window.accept_incoming_call("second")
    window.on_incoming_call_event(_end("second"))
    later.run()
    assert "accept" not in [post[0] for post in window.posted]
    assert window._active_voice_call is None


@pytest.mark.parametrize("popup", [True, False])
def test_it_rings_like_any_other_once_the_current_call_is_over(later, popup):
    window = _Window()
    window.settings["calls"]["popup_enabled"] = popup
    window.ring()
    window._stop_voice_call_audio()
    later.run()
    assert window.call_incoming_sound.play_calls == 1
    assert window.ring_monitor_starts == ["second"]
    if popup:
        assert window._incoming_call_dialogs["second"].waiting is False
    else:
        assert window.incoming_call_bar.shown
        assert window.incoming_call_answer_button.text == "Atender"
    window.accept_incoming_call("second")
    assert window.posted == [("accept", {"callId": "second"})]


@pytest.mark.parametrize("notice", ["on_incoming_call_event", "on_voice_call_state_event"])
def test_its_end_is_told_and_does_not_end_the_current_call(notice):
    # a ring that lasted too long is told by callstate alone, with an epoch of its own
    window = _Window()
    window.ring()
    getattr(window, notice)(_end("second", mediaEpoch="b" * 32))
    assert window._active_incoming_calls == {}
    assert window.announcements[-1] == ("Ligação perdida de Fulano.", True)
    assert window._active_voice_call["call_id"] == "current"


def test_the_person_being_called_can_call_at_the_same_time():
    # the call placed here has no id yet and is matched by its peer
    window = _Window()
    window._active_voice_call = {"identity": f"outgoing:{MARIA}", "call_id": f"outgoing:{MARIA}",
                                 "peer_jid": MARIA, "outgoing": True, "phase": "CALLING"}
    window.ring()
    window.on_voice_call_state_event(_offer("second"))
    assert window._active_voice_call["call_id"] == f"outgoing:{MARIA}"
    window.on_voice_call_state_event(_end("second"))
    assert window._active_voice_call is not None and window._active_incoming_calls == {}


def test_a_call_that_rang_beside_the_one_answered_stops_ringing_and_waits(later):
    window = _Window()
    window._active_voice_call = None
    window.ring("first")
    window.ring("second")
    window.accept_incoming_call("first")
    later.run()
    assert window.call_incoming_sound.stop_calls == 1
    assert window._incoming_call_dialogs["second"].waiting is True


def test_the_beep_sounds_once_and_does_not_stop_the_ringback(tmp_path):
    played, stopped = [], []
    window = SimpleNamespace(sound_system=None)
    for name in ("_call_tone_player", "_call_waiting_tone_player"):
        setattr(window, name, ctp.CallTonePlayer(
            None, str(tmp_path), lambda _system, path, looping: SimpleNamespace(
                play=lambda: played.append((path, looping)), stop=lambda: stopped.append(path))))
    window._call_tone_player.play(ctp.CONNECTING)
    ctp.play_waiting_tone(window)
    ctp.play_waiting_tone(window)       # a third person calls: it beeps again
    assert [looping for _path, looping in played] == [True, False, False]
    assert played[0][0] not in stopped


# -- the buttons -----------------------------------------------------------------

def test_the_buttons_that_swap_keep_the_letters_of_the_ones_they_replace():
    for locale in registered_locale_codes():
        strings = load_strings(locale)
        for key, swap in call_waiting.SWAP_LABELS.items():
            label, letter = split_mnemonic(strings[swap])
            assert letter and letter.lower() == split_mnemonic(strings[key])[1].lower(), (locale, swap)
            assert "&" not in label


def test_the_popup_says_what_the_button_does_and_keeps_its_shortcut(monkeypatch):
    from ui.dialogs import incoming_call as module
    labels, letters = [], []
    button = SimpleNamespace(SetLabel=labels.append, SetAccessible=letters.append)
    monkeypatch.setattr(module, "AccessibleAltShortcutButton", lambda letter, name: letter)
    monkeypatch.setattr(module, "shortcut_name", lambda *args: "")
    monkeypatch.setattr(module.wx, "AcceleratorTable", lambda entries: entries)
    monkeypatch.setattr(module.wx, "AcceleratorEntry", lambda *args: args)
    monkeypatch.setattr(module.wx, "NewIdRef", lambda: SimpleNamespace(GetId=lambda: 1))
    strings = {"incoming_call_answer_button": "&Answer", "incoming_call_swap_button": "End and &answer"}
    popup = SimpleNamespace(
        _i18n=SimpleNamespace(t=lambda key: strings.get(key, key)), _waiting=True, _closing=False,
        main_window=SimpleNamespace(settings={}), SetAcceleratorTable=lambda table: None,
        _label_specs=lambda: [(button, "incoming_call_answer_button", None)])
    popup.refresh_labels = lambda: IncomingCallDialog._apply_labels(popup)
    popup.refresh_labels()
    IncomingCallDialog.set_waiting(popup, False)
    IncomingCallDialog.set_waiting(popup, False)
    assert labels == ["End and answer", "Answer"]
    assert [letter.lower() for letter in letters] == ["a", "a"]


@pytest.mark.parametrize("can_answer, waiting, button", [
    (True, True, "close"), (False, True, "close"), (True, False, "answer"), (False, False, "reject")])
def test_the_popup_of_a_call_that_waits_never_opens_on_a_button_that_ends_one(can_answer, waiting, button):
    assert first_focus(can_answer, waiting) == button
