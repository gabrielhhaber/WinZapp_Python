"""A received message, through the real handler, to what the user hears and sees.

The real `MainWindow.on_new_message` and `NotificationManager.send` /
`_handle_item` / `_dispatch` / `_play_sound` /
`MainWindow.play_background_notification_sound` run end to end. Only the edges
are fake: the toast system, the audio engine and the speech output. Nothing
here opens a window, plays a sound or touches Windows.
"""

import logging
import queue
import time

import pytest
import wx

from core.notification_manager import NotificationManager, _ClearRequest
from main import MainWindow
from tests.test_archived_chat_sound_tts import _StubMainWindow
from tests.test_background_notification_not_duplicated import _Stub as _ManagerStub, _Toaster

PRIVATE = "5511911112222@s.whatsapp.net"
OTHER = "5511933334444@s.whatsapp.net"
GROUP = "120363000000000001@g.us"
SOUND_FILE = "message_background.ogg"


class _Audio:
    """The audio engine: records what it was asked to play."""

    def __init__(self, plays, refuse=False):
        self._plays, self._refuse = plays, refuse

    def play(self):
        self._plays.append("background")
        return not self._refuse


class _Window(_StubMainWindow):
    play_background_notification_sound = MainWindow.play_background_notification_sound
    app_name = "WinZapp"

    def __init__(self, *, state="background", chat=PRIVATE, sound_on=True, **kwargs):
        active = state in ("front_open_chat", "front_other_chat")
        open_jid = {"front_open_chat": chat, "front_other_chat": OTHER,
                    "background_open_chat": chat}.get(state, "")
        super().__init__(open_jid=open_jid, window_active=active, **kwargs)
        self.plays = []
        self.audio = _Audio(self.plays)
        self._notification_sound_cache = {SOUND_FILE: self.audio}
        self.sound_system = object()
        self._sound_on = sound_on
        self.get_chat = lambda jid: self.chats.get(jid)
        self.is_chat_locked = lambda jid: jid in self._locked_chats
        self.conversations_panel.refresh_active_conversation_messages = lambda: None

    # The real edit/placeholder handling a message found stored goes through.
    _apply_possible_edit = MainWindow._apply_possible_edit
    _apply_remote_revoke = MainWindow._apply_remote_revoke
    _fill_stored_placeholder = MainWindow._fill_stored_placeholder

    def _resolve_group_name_async(self, jid):
        pass

    def _get_contact_tolerant(self, *a, **k):
        return {}

    def _group_name_from_chat_dict(self, chat):
        return "Grupo"

    def _persist_and_repaint_edit(self, *a, **k):
        pass

    def _persist_and_repaint_star(self, *a, **k):
        pass

    def _maybe_notify_edit(self, *a, **k):
        pass

    def _resolve_background_sound_path(self, remote_jid):
        return SOUND_FILE if self._sound_on else ""


class _Manager(_ManagerStub):
    send = NotificationManager.send
    _coalesce_pending = NotificationManager._coalesce_pending
    _play_sound = NotificationManager._play_sound
    _COALESCE_SETTLE_SECONDS = 0

    def __init__(self, window, toaster):
        super().__init__(toaster)
        self.main_window = window
        self._skip_jids = set()

    def pump(self):
        """Run what the worker thread would, on this thread."""
        while True:
            try:
                item = self._queue.get_nowait()
            except queue.Empty:
                return
            try:
                if isinstance(item, _ClearRequest):     # the worker loop runs these itself
                    NotificationManager._run_request(self, item)
                    continue
                NotificationManager._handle_item(self, item)
            except Exception:       # the worker loop's guard, which has its own test
                logging.exception("[NotificationManager] a notification failed")


def build(monkeypatch, *, toaster="ok", dnd=False, **kwargs):
    monkeypatch.setattr(wx, "CallAfter", lambda fn, *a, **kw: fn(*a, **kw))
    monkeypatch.setattr("core.quiet_hours.is_quiet_hours_active", lambda: dnd)
    monkeypatch.setattr("main_window.settings.is_quiet_hours_active", lambda: dnd)
    window = _Window(**kwargs)
    fake_toaster = _Toaster(fail_show=toaster == "fails") if toaster != "none" else None
    manager = _Manager(window, fake_toaster)
    manager.i18n.t = lambda key: {"fg_new_msg": "Nova mensagem de {name}"}.get(key, f"[{key}]")
    window.notification_manager = manager
    return window, manager, fake_toaster


def message(msg_id, jid=PRIVATE, text="oi", sent=None, kind="conversation"):
    msg = {
        "key": {"remoteJid": jid, "id": msg_id, "fromMe": False},
        "messageType": kind,
        "message": {kind: text} if kind == "conversation" else {kind: {}},
        "pushName": "Contato",
        "messageTimestamp": int(sent if sent is not None else time.time()),
    }
    if jid.endswith("@g.us"):
        msg["key"]["participant"] = "5511955556666@s.whatsapp.net"
    return msg


def heard(window):
    return {
        "background": window.plays.count("background"),
        "current": window.message_current_sound.play_count,
        "foreground": window.message_foreground_sound.play_count,
    }


# ── The reported problem ─────────────────────────────────────────────────────


def test_background_private_message_makes_its_sound_and_shows_one_banner(monkeypatch):
    """WinZapp in the background, the chat not open, sounds on, nothing muted."""
    window, manager, toaster = build(monkeypatch, state="background")
    window.on_new_message(message("M1"))
    manager.pump()
    assert heard(window) == {"background": 1, "current": 0, "foreground": 0}
    assert len(toaster.shown) == 1


def test_the_same_in_a_minimized_window_after_a_long_idle(monkeypatch):
    window, manager, toaster = build(monkeypatch, state="background")
    window.ws._connect_time = time.time() - 6 * 3600     # connected hours ago
    window.on_new_message(message("M1"))
    manager.pump()
    assert heard(window)["background"] == 1 and len(toaster.shown) == 1


@pytest.mark.parametrize("failure", ["no_toaster", "toast_fails"])
def test_a_banner_that_cannot_be_shown_does_not_take_the_sound_with_it(monkeypatch, failure):
    """The sound and the banner are separate channels; the spoken fallback fills in."""
    window, manager, toaster = build(
        monkeypatch, toaster="none" if failure == "no_toaster" else "fails")
    window.on_new_message(message("M1"))
    manager.pump()
    assert heard(window)["background"] == 1
    assert len(window.spoken) == 1


def test_a_chat_lookup_that_raises_does_not_take_the_sound_with_it(monkeypatch):
    window, manager, toaster = build(monkeypatch)
    window.on_new_message(message("M1"))
    window.get_chat = lambda jid: (_ for _ in ()).throw(RuntimeError("lookup"))
    manager.pump()
    assert heard(window)["background"] == 1


def test_the_worker_survives_a_notification_it_cannot_build(monkeypatch):
    window, manager, toaster = build(monkeypatch)
    manager.TOAST_GRP = None            # makes the dispatch raise before the sound
    broken = {"n": 0}
    real = NotificationManager._dispatch

    def dispatch(self, *args, **kwargs):
        broken["n"] += 1
        if broken["n"] == 1:
            raise RuntimeError("cannot build")
        return real(self, *args, **kwargs)

    manager._dispatch = lambda *a, **k: dispatch(manager, *a, **k)
    manager._queue.put(("A", "b", PRIVATE, {"id": "X1"}, time.monotonic()))
    manager._queue.put(("A", "b", OTHER, {"id": "X2"}, time.monotonic()))
    manager._queue.put(None)
    manager._setup_toaster = lambda: None
    manager._coalesce_pending = lambda item: (item, 0)
    manager._ledger.register(manager._chat_key(PRIVATE), "X1", True)
    manager._ledger.register(manager._chat_key(OTHER), "X2", True)
    NotificationManager._worker_loop(manager)
    assert broken["n"] == 2        # the second one was still handled


# ── The decision, state by state ─────────────────────────────────────────────


@pytest.mark.parametrize("state, expected", [
    ("front_open_chat", {"background": 0, "current": 1, "foreground": 0}),
    ("front_other_chat", {"background": 0, "current": 0, "foreground": 1}),
    ("background", {"background": 1, "current": 0, "foreground": 0}),
    ("background_open_chat", {"background": 1, "current": 0, "foreground": 0}),
])
def test_what_is_heard_in_each_window_state(monkeypatch, state, expected):
    window, manager, toaster = build(monkeypatch, state=state)
    window.on_new_message(message("M1"))
    manager.pump()
    assert heard(window) == expected
    assert len(toaster.shown) == (1 if state.startswith("background") else 0)


@pytest.mark.parametrize("chat", [PRIVATE, GROUP])
def test_private_and_group_chats_notify_the_same_way(monkeypatch, chat):
    window, manager, toaster = build(monkeypatch, chat=chat)
    window.on_new_message(message("M1", jid=chat))
    manager.pump()
    assert heard(window)["background"] == 1 and len(toaster.shown) == 1


@pytest.mark.parametrize("chat, window_kwargs", [
    ("muted", {"muted_jids": [PRIVATE]}),
    ("archived", {"archived_jids": [PRIVATE]}),
])
def test_a_muted_or_archived_chat_stays_silent_in_the_background(monkeypatch, caplog, chat, window_kwargs):
    window, manager, toaster = build(monkeypatch, **window_kwargs)
    if chat == "archived":            # by default it would notify
        window.settings["general"]["archived_notifications"] = "never"
    with caplog.at_level(logging.INFO):
        window.on_new_message(message("M1"))
        manager.pump()
    assert heard(window)["background"] == 0 and toaster.shown == []
    assert "NOTIFICATION_SUPPRESSED" in caplog.text
    assert ("MUTED_CHAT" if chat == "muted" else "ARCHIVED_CHAT") in caplog.text


def test_an_archived_chat_notifies_by_default_like_on_the_phone(monkeypatch):
    window, manager, toaster = build(monkeypatch, archived_jids=[PRIVATE])
    window.on_new_message(message("M1"))
    manager.pump()
    assert heard(window)["background"] == 1


def test_notifications_switched_off_in_settings_say_so(monkeypatch, caplog):
    window, manager, toaster = build(monkeypatch)
    window.settings["general"]["notifications_enabled"] = False
    with caplog.at_level(logging.INFO):
        window.on_new_message(message("M1"))
        manager.pump()
    assert heard(window)["background"] == 0
    assert "reason=BACKGROUND_NOTIFICATIONS_OFF" in caplog.text


def test_windows_do_not_disturb_silences_sound_and_speech_hands_the_banner_to_windows(monkeypatch, caplog):
    window, manager, toaster = build(monkeypatch, dnd=True)
    with caplog.at_level(logging.INFO):
        window.on_new_message(message("M1"))
        manager.pump()
    assert heard(window)["background"] == 0 and window.spoken == []
    assert len(toaster.shown) == 1      # Windows shows or holds it in the notification centre
    assert "reason=WINDOWS_DO_NOT_DISTURB" in caplog.text


def test_a_sound_event_switched_off_still_shows_the_banner(monkeypatch, caplog):
    window, manager, toaster = build(monkeypatch, sound_on=False)
    with caplog.at_level(logging.INFO):
        window.on_new_message(message("M1"))
        manager.pump()
    assert heard(window)["background"] == 0 and len(toaster.shown) == 1
    assert "SOUND_SKIPPED" in caplog.text


def test_an_audio_engine_that_refuses_is_logged_as_a_failure(monkeypatch, caplog):
    window, manager, toaster = build(monkeypatch)
    window.audio._refuse = True
    with caplog.at_level(logging.INFO):
        window.on_new_message(message("M1"))
        manager.pump()
    assert "SOUND_PLAYBACK_FAILED" in caplog.text and "SOUND_PLAYBACK_STARTED" not in caplog.text


def test_one_message_leaves_one_correlated_trail(monkeypatch, caplog):
    window, manager, toaster = build(monkeypatch)
    with caplog.at_level(logging.INFO):
        window.on_new_message(message("M1"))
        manager.pump()
    ids = {part.split("=", 1)[1] for line in caplog.text.splitlines() if "[notif]" in line
           for part in line.split() if part.startswith("id=")}
    assert len(ids) == 1 and "-" not in ids
    for event in ("NOTIFICATION_DISPATCHED", "SOUND_PLAYBACK_STARTED"):
        assert event in caplog.text


def test_the_log_never_carries_a_chat_a_name_or_a_text(monkeypatch, caplog):
    window, manager, toaster = build(monkeypatch)
    with caplog.at_level(logging.DEBUG):
        window.on_new_message(message("M1", text="segredo absoluto"))
        manager.pump()
    notif = "\n".join(line for line in caplog.text.splitlines() if "[notif" in line)
    for private in ("segredo", "Contato", "5511911112222", "s.whatsapp.net", "M1"):
        assert private not in notif


def test_a_message_before_the_first_sync_is_dropped_with_its_reason(monkeypatch, caplog):
    window, manager, toaster = build(monkeypatch)
    window._live_events_ready = lambda: False
    with caplog.at_level(logging.INFO):
        window.on_new_message(message("M1"))
        manager.pump()
    assert heard(window)["background"] == 0
    assert "reason=NOT_LIVE_YET" in caplog.text


# ── A message the sync stored first ──────────────────────────────────────────


def _store_first(window, msg):
    """What a sync running beside the live events does: the record is there."""
    chat = window.chats[msg["key"]["remoteJid"]]
    chat["messages"]["messages"]["records"].append(dict(msg))


def test_a_message_stored_by_a_sync_a_moment_earlier_still_notifies_once(monkeypatch):
    window, manager, toaster = build(monkeypatch)
    window.on_new_message(message("M0"))
    manager.pump()
    window.plays.clear()
    toaster.shown.clear()
    msg = message("M1")
    _store_first(window, msg)
    window.on_new_message(msg)
    manager.pump()
    assert heard(window)["background"] == 1 and len(toaster.shown) == 1


def test_the_same_event_delivered_twice_makes_one_sound(monkeypatch):
    window, manager, toaster = build(monkeypatch)
    window.on_new_message(message("M0"))
    manager.pump()
    window.plays.clear()
    msg = message("M1")
    _store_first(window, msg)
    window.on_new_message(dict(msg))
    window.on_new_message(dict(msg))
    manager.pump()
    assert heard(window)["background"] == 1


def test_a_live_message_then_its_sync_copy_makes_one_sound(monkeypatch):
    window, manager, toaster = build(monkeypatch)
    window.on_new_message(message("M1"))
    manager.pump()
    window.on_new_message(message("M1"))        # the sync's copy arrives as an event
    manager.pump()
    assert heard(window)["background"] == 1


def test_a_message_announced_before_a_restart_is_not_announced_again(monkeypatch):
    window, manager, toaster = build(monkeypatch)
    window.on_new_message(message("M1"))
    manager.pump()
    assert heard(window)["background"] == 1
    # The process restarts: nothing in memory, the stored record is all there is.
    window.__dict__.pop("_recently_notified")
    window.plays.clear()
    window.on_new_message(message("M1"))
    manager.pump()
    assert heard(window)["background"] == 0


def test_a_message_the_sync_stored_and_that_was_then_announced_is_not_announced_twice(monkeypatch):
    window, manager, toaster = build(monkeypatch)
    window.on_new_message(message("M0"))
    manager.pump()
    window.plays.clear()
    msg = message("M1")
    _store_first(window, msg)
    window.on_new_message(dict(msg))
    window.__dict__.pop("_recently_notified")        # a restart in between
    window.on_new_message(dict(msg))
    manager.pump()
    assert heard(window)["background"] == 1


def test_an_edit_of_a_stored_message_is_not_a_new_sound(monkeypatch):
    window, manager, toaster = build(monkeypatch)
    window.on_new_message(message("M0"))
    manager.pump()
    window.plays.clear()
    original = message("M1", text="oi")
    _store_first(window, original)
    window.on_new_message(message("M1", text="oi, corrigido"))
    manager.pump()
    assert heard(window)["background"] == 0


def test_an_old_message_found_stored_stays_silent(monkeypatch):
    window, manager, toaster = build(monkeypatch)
    window.on_new_message(message("M0"))
    manager.pump()
    window.plays.clear()
    old = message("M1", sent=time.time() - 3600)
    _store_first(window, old)
    window.on_new_message(dict(old))
    manager.pump()
    assert heard(window)["background"] == 0


def test_two_different_messages_with_the_same_text_both_notify(monkeypatch):
    window, manager, toaster = build(monkeypatch)
    window.settings["general"]["notification_burst_limit"] = 20
    now = int(time.time())
    window.on_new_message(message("M1", text="ok", sent=now))
    window.on_new_message(message("M2", text="ok", sent=now))
    manager.pump()
    # Coalescing shows the newest banner and plays one sound for the pair, but
    # both messages were counted and both reached the manager.
    assert window.chats[PRIVATE]["unreadCount"] == 2
    assert heard(window)["background"] >= 1


def test_messages_of_different_chats_are_not_taken_for_each_other(monkeypatch):
    window, manager, toaster = build(monkeypatch)
    window.on_new_message(message("SAME", jid=PRIVATE))
    manager.pump()
    window.on_new_message(message("SAME", jid=OTHER))
    manager.pump()
    assert heard(window)["background"] == 2


# ── Closing a conversation (#1360) ───────────────────────────────────────────


class _Clock:
    """A scheduler for the release timer that runs when the test says so."""

    def __init__(self):
        self.now = 0.0
        self.pending = []

    def __call__(self, delay_ms, callback):
        self.pending.append((self.now + delay_ms / 1000, callback))

        class _Timer:
            def Stop(timer):
                pass
        return _Timer()

    def advance_to(self, seconds):
        self.now = seconds
        for due, callback in [p for p in self.pending if p[0] <= seconds]:
            self.pending.remove((due, callback))
            callback()


@pytest.mark.parametrize("seconds", [1, 10, 30, 59, 60, 61])
def test_a_message_after_a_chat_was_closed_still_notifies(monkeypatch, seconds):
    """The rows of a large closed chat are kept for 60 seconds and then let go.
    Neither keeping nor releasing them makes the chat "open" again."""
    from ui.conversation_panel.closed_release import schedule_release_of_closed_messages

    window, manager, toaster = build(monkeypatch, state="front_open_chat")
    panel = window.conversations_panel
    panel.conversation = None                               # the chat was just closed
    panel._sorted_messages = [{"key": {"id": f"R{n}"}} for n in range(3000)]
    panel._all_sorted_messages = list(panel._sorted_messages)
    panel._closed_release_timer = None
    panel.main_window = window
    panel.messages_list = type("List", (), {"DeleteAllItems": lambda self: None})()
    panel._messages_signature_cache = None
    clock = _Clock()
    schedule_release_of_closed_messages(panel, PRIVATE, schedule=clock)
    clock.advance_to(seconds)
    assert (len(panel._sorted_messages) == 0) == (seconds >= 60)   # the release happened

    window._window_active = False                            # and the user went elsewhere
    window._window_hidden = True
    window.on_new_message(message(f"AFTER{seconds}"))
    manager.pump()
    assert heard(window)["background"] == 1 and len(toaster.shown) == 1


# ── Many messages ────────────────────────────────────────────────────────────


@pytest.mark.parametrize("count", [1, 10, 50, 100, 500, 1000])
@pytest.mark.parametrize("chats", [1, 7])
def test_a_burst_is_bounded_and_loses_nothing_it_should_keep(monkeypatch, count, chats):
    window, manager, toaster = build(monkeypatch)
    jids = [f"55119{n:08d}@s.whatsapp.net" for n in range(chats)]
    started = time.perf_counter()
    for number in range(count):
        window.on_new_message(message(f"B{number}", jid=jids[number % chats]))
    handled = time.perf_counter() - started
    manager.pump()
    # Every message was stored and counted: nothing is lost, whatever the sound did.
    assert sum(int(window.chats[j]["unreadCount"]) for j in jids if j in window.chats) == count
    # The burst limit lets the first few through and then stays quiet.
    assert 1 <= heard(window)["background"] <= max(6, 3 * (handled + 1))
    assert len(toaster.shown) <= 3 * chats + 6
    assert handled < 30
    assert len(window.__dict__["_recently_notified"]) <= 512
    assert manager._queue.empty()


def test_messages_of_three_chats_at_once_each_get_their_banner_and_sound(monkeypatch):
    """The burst limiter lets three through; coalescing no longer merges chats."""
    window, manager, toaster = build(monkeypatch)
    for number in range(3):
        window.on_new_message(message(f"C{number}", jid=f"55119{number:08d}@s.whatsapp.net"))
    manager.pump()
    assert len(toaster.shown) == 3
    assert heard(window)["background"] == 3


def test_a_second_message_of_the_same_chat_replaces_its_waiting_banner(monkeypatch):
    window, manager, toaster = build(monkeypatch)
    window.on_new_message(message("S1"))
    window.on_new_message(message("S2"))
    manager.pump()
    assert len(toaster.shown) == 1
    assert heard(window)["background"] == 1


@pytest.mark.parametrize("per_group", [1, 3, 4, 10, 50, 100, 1000])
def test_very_busy_groups_do_not_silence_a_private_message(monkeypatch, per_group):
    window, manager, toaster = build(monkeypatch)
    groups = [f"1203630{n:06d}@g.us" for n in range(3)]
    for number in range(per_group):
        for group in groups:
            window.on_new_message(message(f"G{number}{group[:12]}", jid=group))
    manager.pump()
    before, sounds = len(toaster.shown), heard(window)["background"]
    window.on_new_message(message("PRIVATE-1", jid=PRIVATE))
    manager.pump()
    assert len(toaster.shown) == before + 1          # its banner
    assert heard(window)["background"] == sounds + 1  # and its sound
    assert int(window.chats[PRIVATE]["unreadCount"]) == 1


def test_stay_online_reading_a_closed_chat_is_logged_with_its_reason(monkeypatch, caplog):
    from core.away_mode import STAY_ONLINE_KEY
    window, manager, toaster = build(monkeypatch)
    window.settings.setdefault("user_interface", {})[STAY_ONLINE_KEY] = True
    reads = []
    window.mark_conversation_as_read = lambda jid, force=False: reads.append(jid)
    monkeypatch.setattr("main_window.incoming_notification.system_idle_seconds", lambda: 3)
    with caplog.at_level(logging.INFO):
        window.on_new_message(message("SO1"))
    assert reads == [PRIVATE]
    assert any("MESSAGE_MARKED_READ" in r.getMessage() and "STAY_ONLINE_COMPUTER_ACTIVE" in r.getMessage()
               for r in caplog.records)


def test_stay_online_reading_at_arrival_still_notifies(monkeypatch, caplog):
    """#1159 reads every chat while the computer is used, and the issue asked for
    the sound, speech and toast rules to stay unchanged. The read is made before
    the notification is queued, so the ledger (#1370) sees a new notification
    after it and the banner and the sound still happen."""
    from core.away_mode import STAY_ONLINE_KEY
    window, manager, toaster = build(monkeypatch)
    window.settings.setdefault("user_interface", {})[STAY_ONLINE_KEY] = True
    window.mark_conversation_as_read = lambda jid, force=False: NotificationManager.clear_for_chat(manager, jid, force=True)
    monkeypatch.setattr("main_window.incoming_notification.system_idle_seconds", lambda: 3)
    with caplog.at_level(logging.INFO):
        window.on_new_message(message("SO2"))
        manager.pump()
    assert len(toaster.shown) == 1 and heard(window)["background"] == 1
    assert not any("READ_BEFORE_SHOWN" in r.getMessage() for r in caplog.records)


def test_the_seventh_chat_in_a_second_gets_a_banner_without_a_sound(monkeypatch):
    window, manager, toaster = build(monkeypatch)
    for number in range(8):
        window.on_new_message(message(f"X{number}", jid=f"55119{number:08d}@s.whatsapp.net"))
        manager.pump()
    assert len(toaster.shown) == 8                       # nobody is left without a banner
    assert heard(window)["background"] == 6              # the sound ceiling of six chats


# ── A decision that fails with an exception ──────────────────────────────────


def _fail_the_body_once(monkeypatch):
    from core import notification_manager
    real = notification_manager.format_notification_body
    calls = []

    def flaky(*args, **kwargs):
        calls.append(1)
        if len(calls) == 1:
            raise RuntimeError("cannot build the text")
        return real(*args, **kwargs)

    monkeypatch.setattr(notification_manager, "format_notification_body", flaky)


def test_a_decision_that_fails_before_anything_started_leaves_the_message_announceable(
        monkeypatch, caplog):
    window, manager, toaster = build(monkeypatch)
    _fail_the_body_once(monkeypatch)
    with caplog.at_level(logging.INFO):
        window.on_new_message(message("M1"))
    manager.pump()
    assert heard(window)["background"] == 0
    assert "decision failed with RuntimeError (handed over: False)" in caplog.text
    stored = window.chats[PRIVATE]["messages"]["messages"]["records"][-1]
    assert "_notice_decided" not in stored
    window.on_new_message(message("M1"))          # the sync's copy, or a replay
    manager.pump()
    assert heard(window)["background"] == 1 and len(toaster.shown) == 1
    window.on_new_message(message("M1"))          # and only once
    manager.pump()
    assert heard(window)["background"] == 1


def test_a_failure_after_the_hand_over_is_never_repeated(monkeypatch):
    window, manager, toaster = build(monkeypatch)
    real_send = window.notification_manager.send
    attempts = []

    def send_then_fail(*args, **kwargs):
        attempts.append(1)
        real_send(*args, **kwargs)
        raise RuntimeError("after the hand-over")

    monkeypatch.setattr(window.notification_manager, "send", send_then_fail)
    window.on_new_message(message("M1"))
    manager.pump()
    window.on_new_message(message("M1"))
    manager.pump()
    assert len(attempts) == 1 and heard(window)["background"] == 1
    stored = window.chats[PRIVATE]["messages"]["messages"]["records"][-1]
    assert stored.get("_notice_decided") is True
