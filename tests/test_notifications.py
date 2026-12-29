"""Tests for toast notification behaviour.

Covers the "pile of notifications appears at once" bug: Windows queues toasts it
cannot display (screen off, Focus Assist) and pops them in sequence on wake, so
WinZapp must keep at most one notification alive and collapse any backlog of its
own instead of handing Windows a burst of banners.

Also covers the "sound plays well before the banner appears" complaint:
_dispatch() used to run a blocking WinRT/COM remove_toast_group() call in
front of EVERY show_toast(), and queued the sound only after show_toast()
returned — both added latency between "message arrived" and the sound/
banner actually happening that had nothing to do with Windows' own
(uncontrollable) toast-rendering pipeline.

NotificationManager starts a worker thread and touches the registry in
__init__, so the logic under test is exercised against a stub carrying only the
attributes those methods use.
"""

import queue
from types import SimpleNamespace
import time

import pytest
import wx

from core.notification_ledger import NotificationLedger
from core.notification_manager import (
    NotificationManager,
    format_locked_notification,
    packaged_process_aumid,
    toaster_aumid_candidates,
)


class _FakeToaster:
    """Records the toast calls a real WinRT toaster would receive."""

    def __init__(self, fail_group_removal=False):
        self.removed_groups = []
        self.removed_toasts = []
        self.shown_toasts = []
        self.fail_group_removal = fail_group_removal

    def remove_toast_group(self, group):
        if self.fail_group_removal:
            raise RuntimeError("not supported by this toaster")
        self.removed_groups.append(group)

    def remove_toast(self, toast):
        self.removed_toasts.append(toast)

    def show_toast(self, toast):
        self.shown_toasts.append(toast)


class _FakeI18n:
    def get_language(self):
        pass

    def t(self, key):
        if key == "unread_sep_plural":
            return "{count} [unread_sep_plural]"
        if key == "chat_lock_notification_plural":
            return "{count} [chat_lock_notification_plural]"
        return f"[{key}]"


class _FakeMessageQueue:
    def __init__(self):
        self.enqueued = []

    def enqueue(self, pm):
        self.enqueued.append(pm)


class _FakeMainWindow:
    def __init__(self, chats=None, locked_jids=None):
        self.chats = chats if chats is not None else {}
        self.message_queue = _FakeMessageQueue()
        self.locked_jids = set(locked_jids or ())
        self.app_name = "WinZapp"

    def is_chat_locked(self, jid):
        return jid in self.locked_jids


def _chat(unread=0, records=1):
    return {
        "unreadCount": unread,
        "messages": {"messages": {"records": [{"key": {"id": f"M{i}"}}
                                              for i in range(records)]}},
    }


class _Stub:
    """Minimal stand-in for NotificationManager."""

    TOAST_GRP = NotificationManager.TOAST_GRP
    _TOAST_LIKELY_GONE_SECONDS = NotificationManager._TOAST_LIKELY_GONE_SECONDS
    _TOAST_REACTIONS = NotificationManager._TOAST_REACTIONS
    # 0 by default so every existing test below (none of which care about the
    # near-simultaneous-arrival settle window) stays instant; TestCoalesce
    # SettleWindow overrides this per-instance to actually exercise it.
    _COALESCE_SETTLE_SECONDS = 0

    _coalesce_pending     = NotificationManager._coalesce_pending
    _chat_key             = NotificationManager._chat_key
    _hide_active_banners = NotificationManager._hide_active_banners
    _toast_tag = NotificationManager._toast_tag
    _toast_group = NotificationManager._toast_group
    _toast_tags = NotificationManager._toast_tags
    _history_items = lambda self: []
    _dispatch             = NotificationManager._dispatch
    _do_reply             = NotificationManager._do_reply

    def _play_sound(self, remote_jid="", sound_event=None, tid="-"):
        pass

    def __init__(self, toaster=None, interactable=False, chats=None, locked_jids=None):
        self._queue = queue.Queue()
        self._ledger = NotificationLedger()
        self._secret = b"test-secret-0123456789abcdef"
        self._toaster = toaster
        self._last_shown_at = None
        self._interactable = interactable
        self.i18n = _FakeI18n()
        self.main_window = _FakeMainWindow(chats, locked_jids)


def test_locked_notification_format_contains_only_app_and_count():
    title, body = format_locked_notification(7, _FakeI18n(), "WinZapp")
    assert title == "WinZapp"
    assert body == "7 [chat_lock_notification_plural]"


class TestCoalescePending:
    def test_empty_queue_keeps_the_current_item(self):
        mgr = _Stub()
        item, dropped = mgr._coalesce_pending(("Ana", "oi", "j@g.us"))
        assert item == ("Ana", "oi", "j@g.us")
        assert dropped == 0

    def test_burst_collapses_to_the_newest(self):
        """The exact screen-off scenario: 30 messages must not become 30 banners."""
        mgr = _Stub()
        for i in range(29):
            mgr._queue.put((f"Sender {i}", f"body {i}", "j@g.us"))
        mgr._queue.put(("Newest", "last body", "j@g.us"))

        item, dropped = mgr._coalesce_pending(("Oldest", "first body", "j@g.us"))

        assert item == ("Newest", "last body", "j@g.us")
        assert dropped == 30
        assert mgr._queue.empty()

    def test_shutdown_signal_wins_over_pending_items(self):
        mgr = _Stub()
        mgr._queue.put(("Ana", "oi", "j@g.us"))
        mgr._queue.put(None)
        item, _ = mgr._coalesce_pending(("Bruno", "ola", "j@g.us"))
        assert item is None

    def test_items_after_a_shutdown_signal_are_left_alone(self):
        mgr = _Stub()
        mgr._queue.put(None)
        mgr._queue.put(("Ana", "oi", "j@g.us"))
        item, _ = mgr._coalesce_pending(("Bruno", "ola", "j@g.us"))
        assert item is None
        assert not mgr._queue.empty()


class TestCoalesceSettleWindow:
    """Reported live: two messages arriving within the same instant (e.g. two
    chats each getting a message in the same live burst) raced past the old
    _coalesce_pending(), which only ever looked at whatever was ALREADY
    sitting in the queue at that exact moment — a window measured in
    microseconds. The first one nearly always won that race, started its
    (occasionally slow, several-second) WinRT round-trip, and the second sat
    queued behind it for the whole duration instead of super­seding it. A
    short, bounded settle window closes that race: _coalesce_pending() now
    also waits briefly for an imminent arrival before committing.
    """

    def test_an_item_arriving_during_the_settle_window_supersedes_the_first(self):
        mgr = _Stub()
        mgr._COALESCE_SETTLE_SECONDS = 2.0

        def _deliver_second_soon():
            time.sleep(0.05)
            mgr._queue.put(("Bruno", "quase junto", "j1@g.us"))

        import threading
        threading.Thread(target=_deliver_second_soon, daemon=True).start()

        item, dropped = mgr._coalesce_pending(("Ana", "primeira", "j1@g.us"))

        assert item == ("Bruno", "quase junto", "j1@g.us")
        assert dropped == 1

    def test_a_notification_of_another_chat_is_not_thrown_away(self):
        """Five chats at once: only a newer one of the SAME chat supersedes."""
        mgr = _Stub()
        mgr._COALESCE_SETTLE_SECONDS = 0.01
        for name, jid in (("B", "j2@g.us"), ("C", "j3@g.us"), ("A2", "j1@g.us"), ("D", "j4@g.us")):
            mgr._queue.put((name, "x", jid))

        item, dropped = mgr._coalesce_pending(("A1", "x", "j1@g.us"))

        assert item[0] == "B" and dropped == 1          # the oldest waiting goes first; A1 was replaced by A2
        left = []
        while not mgr._queue.empty():
            left.append(mgr._queue.get_nowait()[0])
        assert left == ["C", "A2", "D"]                  # still waiting, in order of arrival

    def test_other_chats_wait_in_order_of_arrival_without_a_new_settle_wait(self):
        mgr = _Stub()
        mgr._COALESCE_SETTLE_SECONDS = 5.0       # a wait would show as a slow test
        for name, jid in (("B", "j2@g.us"), ("C", "j3@g.us")):
            mgr._queue.put((name, "x", jid))
        started = time.monotonic()
        item, dropped = mgr._coalesce_pending(("A", "x", "j1@g.us"))
        assert time.monotonic() - started < 1.0
        assert item[0] == "A" and dropped == 0
        assert [mgr._queue.get_nowait()[0], mgr._queue.get_nowait()[0]] == ["B", "C"]

    def test_a_chat_read_while_its_notification_waits_behind_another_is_not_shown(self):
        from core.notification_manager import _ClearRequest
        mgr = _Stub()
        mgr._COALESCE_SETTLE_SECONDS = 0.01
        mgr._note_clear = lambda held, request: None
        mgr._is_message_item = lambda item: True
        mgr._queue.put(("B", "x", "j2@g.us"))
        mgr._queue.put(_ClearRequest(jid="j2@g.us"))
        item, _ = mgr._coalesce_pending(("A", "x", "j1@g.us"))
        assert item[0] == "A" and mgr._queue.empty()

    def test_an_error_while_coalescing_gives_every_waiting_item_back(self):
        mgr = _Stub()
        mgr._note_clear = lambda *a: (_ for _ in ()).throw(RuntimeError("boom"))
        from core.notification_manager import _ClearRequest
        mgr._queue.put(("B", "x", "j2@g.us"))
        mgr._queue.put(_ClearRequest.__new__(_ClearRequest))
        with pytest.raises(RuntimeError):
            mgr._coalesce_pending(("A", "x", "j1@g.us"))
        assert sorted([mgr._queue.get_nowait()[0], mgr._queue.get_nowait()[0]]) == ["A", "B"]

    def test_nothing_arriving_returns_the_original_item_after_the_window(self):
        mgr = _Stub()
        mgr._COALESCE_SETTLE_SECONDS = 0.05

        started = time.monotonic()
        item, dropped = mgr._coalesce_pending(("Ana", "sozinha", "j@g.us"))
        elapsed = time.monotonic() - started

        assert item == ("Ana", "sozinha", "j@g.us")
        assert dropped == 0
        assert elapsed >= 0.05

    def test_a_shutdown_signal_during_the_settle_window_is_honoured(self):
        mgr = _Stub()
        mgr._COALESCE_SETTLE_SECONDS = 2.0

        def _shutdown_soon():
            time.sleep(0.05)
            mgr._queue.put(None)

        import threading
        threading.Thread(target=_shutdown_soon, daemon=True).start()

        item, _ = mgr._coalesce_pending(("Ana", "oi", "j@g.us"))
        assert item is None

    def test_total_wait_is_bounded_to_one_window_even_with_multiple_arrivals(self):
        """Two messages several settle-windows apart in wall-clock terms must
        not each restart the clock — otherwise a steady trickle could delay
        the toast indefinitely."""
        mgr = _Stub()
        mgr._COALESCE_SETTLE_SECONDS = 2.0

        def _deliver_two():
            time.sleep(0.04)
            mgr._queue.put(("Bruno", "segunda", "j1@g.us"))
            time.sleep(1.2)
            mgr._queue.put(("Carla", "terceira", "j1@g.us"))

        import threading
        threading.Thread(target=_deliver_two, daemon=True).start()

        started = time.monotonic()
        item, dropped = mgr._coalesce_pending(("Ana", "primeira", "j1@g.us"))
        elapsed = time.monotonic() - started

        assert item == ("Carla", "terceira", "j1@g.us")
        assert dropped == 2
        # Bounded by the single deadline set at call time, not extended by
        # each arrival — well under 2x the settle window.
        assert elapsed < 3.0


class _History:
    """The toast history WinRT would return, with a notifier that records hides."""

    def __init__(self, items):
        self.items = items
        self.hidden = []
        self.toastNotifier = self

    def hide(self, item):
        self.hidden.append(item)


class _Item:
    def __init__(self, tag, group):
        self.tag, self.group = tag, group


class TestHideActiveBanners:
    def test_the_banner_is_dismissed_but_nothing_leaves_the_notification_area(self):
        toaster = _FakeToaster()
        mgr = _Stub(toaster)
        mine = _Item("t1", mgr._toast_group())
        other = _Item("x", "someone else's group")
        history = _History([mine, other])
        toaster.toastNotifier = history
        mgr._history_items = lambda: history.items
        mgr._banner = ("1@s.whatsapp.net", SimpleNamespace(tag="t1"))
        mgr._hide_active_banners()
        assert history.hidden == [mine]
        assert toaster.removed_groups == [] and toaster.removed_toasts == []

    def test_no_toaster_is_a_no_op(self):
        _Stub(None)._hide_active_banners()      # must not raise

    def test_a_failing_history_never_propagates(self):
        mgr = _Stub(_FakeToaster())

        def boom():
            raise RuntimeError("winrt unavailable")

        mgr._history_items = boom
        mgr._banner = ("1@s.whatsapp.net", SimpleNamespace(tag="t1"))
        mgr._hide_active_banners()              # must not raise


class TestToastIdentity:
    def test_each_chat_has_its_own_tag_and_the_account_one_group(self):
        mgr = _Stub(_FakeToaster())
        a, b = mgr._toast_tag("1@s.whatsapp.net"), mgr._toast_tag("2@s.whatsapp.net")
        assert a != b and a == mgr._toast_tag("1@s.whatsapp.net")
        assert len(a) <= 64 and len(mgr._toast_group()) <= 64

    def test_the_identifiers_carry_no_chat_data(self):
        mgr = _Stub(_FakeToaster())
        tag = mgr._toast_tag("5511999999999@s.whatsapp.net")
        assert "5511999999999" not in tag and "whatsapp" not in tag

    def test_another_account_has_other_identifiers(self):
        one, two = _Stub(_FakeToaster()), _Stub(_FakeToaster())
        two._secret = b"another-account-secret-0123456789"
        assert one._toast_group() != two._toast_group()
        assert one._toast_tag("1@s.whatsapp.net") != two._toast_tag("1@s.whatsapp.net")

    def test_the_old_versions_group_remains_only_to_find_its_toast(self):
        assert NotificationManager.TOAST_GRP


class TestSetupToasterAumid:
    """_setup_toaster() builds the AUMID candidate list show_toast() calls
    live under. Dev mode used to skip straight to sys.executable (the
    venv's own python.exe — an AUMID shared by every unrelated script run
    from that same venv, with no registered DisplayName/icon of its own)
    instead of trying the registered "WinZapp" identity first like a frozen
    build does. Windows can silently decline to show a banner for an AUMID
    it has no real registered app identity for — reported live running
    from source: the custom sound played, but the toast never appeared on
    screen at all, with no exception anywhere to explain why."""

    class _ToasterStub:
        _setup_toaster  = NotificationManager._setup_toaster
        _outer_exe_path = staticmethod(NotificationManager._outer_exe_path)
        APP_ID          = NotificationManager.APP_ID

        def __init__(self):
            self._toaster      = None
            self._interactable = False

        def _register_aumid_registry(self):
            pass  # touches the real Windows registry — irrelevant here

    @pytest.fixture(autouse=True)
    def _unpackaged(self, monkeypatch):
        """These tests describe an unpackaged interpreter. Running them under
        Python from the Microsoft Store would otherwise put that package's
        AUMID first (see TestPackagedInterpreter)."""
        monkeypatch.setattr("core.notification_manager.packaged_process_aumid", lambda: "")

    def test_dev_mode_tries_the_registered_app_id_first(self, monkeypatch):
        monkeypatch.setattr("core.notification_manager._is_frozen", lambda: False)
        attempts = []

        class FakeInteractable:
            def __init__(self, app_id, notifierAUMID=None):
                attempts.append(app_id)

        monkeypatch.setattr("windows_toasts.InteractableWindowsToaster", FakeInteractable)

        stub = self._ToasterStub()
        stub._setup_toaster()

        assert attempts == ["WinZapp"]
        assert isinstance(stub._toaster, FakeInteractable)
        assert stub._interactable is True

    def test_dev_mode_falls_back_to_the_interpreter_path_if_app_id_fails(self, monkeypatch):
        monkeypatch.setattr("core.notification_manager._is_frozen", lambda: False)
        monkeypatch.setattr("core.notification_manager.sys.executable", "C:\\venv\\Scripts\\python.exe")
        attempts = []

        class AlwaysFails:
            def __init__(self, app_id, notifierAUMID=None):
                attempts.append(app_id)
                raise RuntimeError("simulated: no registered app identity for this AUMID")

        monkeypatch.setattr("windows_toasts.InteractableWindowsToaster", AlwaysFails)
        monkeypatch.setattr("windows_toasts.WindowsToaster", AlwaysFails)

        stub = self._ToasterStub()
        stub._setup_toaster()

        assert attempts == [
            "WinZapp", "WinZapp",
            "C:\\venv\\Scripts\\python.exe", "C:\\venv\\Scripts\\python.exe",
        ]
        assert stub._toaster is None

    def test_frozen_mode_also_tries_app_id_before_the_outer_exe(self, monkeypatch):
        monkeypatch.setattr("core.notification_manager._is_frozen", lambda: True)
        attempts = []

        class FakeInteractable:
            def __init__(self, app_id, notifierAUMID=None):
                attempts.append(app_id)

        monkeypatch.setattr("windows_toasts.InteractableWindowsToaster", FakeInteractable)

        stub = self._ToasterStub()
        stub._outer_exe_path = lambda: "C:\\Program Files\\WinZapp\\WinZapp.exe"
        stub._setup_toaster()

        assert attempts == ["WinZapp"]


class TestPackagedInterpreter:
    """Python from the Microsoft Store is an MSIX package, and so is every venv
    made from it. Reported 2026-09-23 running from source: sound, no banner,
    no error. "WinZapp" became "<package>!WinZapp", an app the package does not
    declare, so Windows accepted every toast and displayed none. Creating that
    notifier does not fail, so the candidate list cannot count on falling
    through: the package's own AUMID has to come first."""

    PACKAGED = "PythonSoftwareFoundation.Python.3.13_qbz5n2kfra8p0!Python"

    def test_a_packaged_process_starts_with_its_own_aumid(self):
        assert toaster_aumid_candidates("WinZapp", "python.exe", self.PACKAGED) == [
            self.PACKAGED, "WinZapp", "python.exe"]

    def test_an_unpackaged_process_keeps_the_registered_id_first(self):
        assert toaster_aumid_candidates("WinZapp", "python.exe", "") == [
            "WinZapp", "python.exe"]

    def test_no_candidate_is_tried_twice(self):
        assert toaster_aumid_candidates("WinZapp", "WinZapp", "") == ["WinZapp"]

    def test_setup_builds_the_toaster_on_the_package_aumid(self, monkeypatch):
        monkeypatch.setattr("core.notification_manager._is_frozen", lambda: False)
        monkeypatch.setattr("core.notification_manager.packaged_process_aumid",
                            lambda: self.PACKAGED)
        attempts = []

        class FakeInteractable:
            def __init__(self, app_id, notifierAUMID=None):
                attempts.append(notifierAUMID)

        monkeypatch.setattr("windows_toasts.InteractableWindowsToaster", FakeInteractable)
        stub = TestSetupToasterAumid._ToasterStub()

        stub._setup_toaster()

        assert attempts == [self.PACKAGED]

    def test_an_unpackaged_process_reports_no_package_aumid(self):
        """kernel32 answers APPMODEL_ERROR_NO_APPLICATION outside a package."""

        class _Kernel32:
            def GetCurrentApplicationUserModelId(self, length, buffer):
                return 15703

        assert packaged_process_aumid(_Kernel32()) == ""

    def test_a_packaged_process_reports_its_aumid(self):
        aumid = self.PACKAGED

        class _Kernel32:
            def GetCurrentApplicationUserModelId(self, length, buffer):
                if buffer is None:
                    length._obj.value = len(aumid) + 1
                    return 122  # ERROR_INSUFFICIENT_BUFFER: here is the size
                buffer.value = aumid
                return 0

        assert packaged_process_aumid(_Kernel32()) == aumid

    def test_a_missing_api_is_not_an_error(self):
        assert packaged_process_aumid(object()) == ""

    def test_the_real_call_answers_a_string(self):
        """Whatever interpreter runs the suite: "" or "<family>!<app>"."""
        aumid = packaged_process_aumid()
        assert isinstance(aumid, str)
        assert aumid == "" or "!" in aumid


class TestDispatchLatency:
    """_dispatch() is called on the worker thread for every notification.
    These cover the two latency fixes: skipping the blocking clear when
    nothing is likely still showing, and firing the sound before (not
    after) the WinRT/COM work."""

    def test_sound_is_queued_before_the_toast_is_shown(self, monkeypatch):
        """The whole point of the reorder: by the time show_toast() has even
        been called, the sound must already be queued."""
        calls = []
        monkeypatch.setattr("core.quiet_hours.is_quiet_hours_active", lambda: False)
        monkeypatch.setattr(wx, "CallAfter", lambda fn, *a, **kw: calls.append("sound"))
        toaster = _FakeToaster()
        real_show = toaster.show_toast
        toaster.show_toast = lambda t: (calls.append("toast"), real_show(t))[1]
        mgr = _Stub(toaster)

        mgr._dispatch("title", "body", "j@g.us")

        assert calls == ["sound", "toast"]

    def test_first_ever_notification_still_clears(self, monkeypatch):
        """_last_shown_at is None (nothing shown yet this session) — must
        still attempt the clear, same as before this change."""
        monkeypatch.setattr(wx, "CallAfter", lambda fn, *a, **kw: None)
        toaster = _FakeToaster()
        mgr = _Stub(toaster)
        hidden = []
        mgr._hide_active_banners = lambda new_tag="": hidden.append(1)
        assert mgr._last_shown_at is None

        mgr._dispatch("title", "body", "j@g.us")

        assert hidden == [1]
        assert mgr._last_shown_at is not None  # recorded after showing

    def test_recent_toast_still_clears(self, monkeypatch):
        """A burst arriving within the "likely still visible" window must
        keep clearing — this is the actual case the clear exists to fix."""
        monkeypatch.setattr(wx, "CallAfter", lambda fn, *a, **kw: None)
        toaster = _FakeToaster()
        mgr = _Stub(toaster)
        mgr._last_shown_at = time.monotonic()  # "just shown"
        hidden = []
        mgr._hide_active_banners = lambda new_tag="": hidden.append(1)

        mgr._dispatch("title", "body", "j@g.us")

        assert hidden == [1]

    def test_stale_toast_skips_the_clear(self, monkeypatch):
        """Once the previous toast has almost certainly auto-dismissed,
        skip the blocking clear — this is the actual latency fix."""
        monkeypatch.setattr(wx, "CallAfter", lambda fn, *a, **kw: None)
        toaster = _FakeToaster()
        mgr = _Stub(toaster)
        mgr._last_shown_at = time.monotonic() - (mgr._TOAST_LIKELY_GONE_SECONDS + 1)
        hidden = []
        mgr._hide_active_banners = lambda new_tag="": hidden.append(1)

        mgr._dispatch("title", "body", "j@g.us")

        assert hidden == []
        assert len(toaster.shown_toasts) == 1  # the new toast is still shown

    def test_last_shown_at_updates_after_each_dispatch(self, monkeypatch):
        monkeypatch.setattr(wx, "CallAfter", lambda fn, *a, **kw: None)
        mgr = _Stub(_FakeToaster())
        before = time.monotonic()

        mgr._dispatch("title", "body", "j@g.us")

        assert mgr._last_shown_at >= before


class TestUnreadSuffix:
    """The unread line is appended at display time, from the live chat map.

    It must land as its OWN text_fields entry (a real second line in the
    toast), not concatenated with "\\n" onto the body — Windows' toast
    renderer does not honour an embedded newline inside a single <text>
    element, so the "\\n"-joined version used to visually run the "✉️ N não
    lidas" line straight into the message body instead of showing it below.
    """

    def _body_of(self, toaster):
        assert len(toaster.shown_toasts) == 1
        return toaster.shown_toasts[0].text_fields[1]

    def _suffix_of(self, toaster):
        fields = toaster.shown_toasts[0].text_fields
        return fields[2] if len(fields) > 2 else ""

    def test_suffix_is_appended_from_the_live_chat(self, monkeypatch):
        monkeypatch.setattr(wx, "CallAfter", lambda fn, *a, **kw: None)
        toaster = _FakeToaster()
        mgr = _Stub(toaster, chats={"j@g.us": _chat(unread=7, records=20)})

        mgr._dispatch("title", "body", "j@g.us")

        assert self._body_of(toaster) == "body."
        assert "7" in self._suffix_of(toaster)

    def test_the_message_ends_with_a_full_stop_before_the_unread_line(self, monkeypatch):
        """A screen reader joins the elements with a space only."""
        monkeypatch.setattr(wx, "CallAfter", lambda fn, *a, **kw: None)
        toaster = _FakeToaster()
        mgr = _Stub(toaster, chats={"j@g.us": _chat(unread=3, records=5)})

        mgr._dispatch("title", "body", "j@g.us")

        assert toaster.shown_toasts[0].text_fields[:2] == ["title", "body."]
        assert self._suffix_of(toaster).startswith("✉️ ")

    def test_singular_and_plural_take_different_strings(self, monkeypatch):
        monkeypatch.setattr(wx, "CallAfter", lambda fn, *a, **kw: None)
        toaster = _FakeToaster()
        mgr = _Stub(toaster, chats={"j@g.us": _chat(unread=1, records=5)})

        mgr._dispatch("title", "body", "j@g.us")

        assert "unread_sep_singular" in self._suffix_of(toaster)

    def test_a_chat_we_do_not_know_yet_still_notifies(self, monkeypatch):
        monkeypatch.setattr(wx, "CallAfter", lambda fn, *a, **kw: None)
        toaster = _FakeToaster()
        mgr = _Stub(toaster, chats={})

        mgr._dispatch("title", "body", "j@g.us")

        assert self._body_of(toaster) == "body"
        assert self._suffix_of(toaster) == ""

    def test_a_count_over_an_empty_chat_is_suppressed(self, monkeypatch):
        monkeypatch.setattr(wx, "CallAfter", lambda fn, *a, **kw: None)
        toaster = _FakeToaster()
        mgr = _Stub(toaster, chats={"j@g.us": _chat(unread=9, records=0)})

        mgr._dispatch("title", "body", "j@g.us")

        assert "9" not in self._suffix_of(toaster)

    def test_a_freshly_discovered_chats_low_count_is_suppressed(self, monkeypatch):
        """on_new_message() creates a brand-new chat entry with unreadCount=0
        and counts up from there live — that assumed 0 can be badly wrong if
        the phone already had a real backlog (e.g. 230 unread) this session
        just hasn't synced yet. A toast announcing "1 unread"/"2 unread" for
        that chat is actively misleading, not just imprecise, until a real
        chat-list sync backs the number (clears _unread_count_unsynced — see
        get_remote_chats())."""
        monkeypatch.setattr(wx, "CallAfter", lambda fn, *a, **kw: None)
        toaster = _FakeToaster()
        chat = _chat(unread=2, records=2)
        chat["_unread_count_unsynced"] = True
        mgr = _Stub(toaster, chats={"j@g.us": chat})

        mgr._dispatch("title", "body", "j@g.us")

        assert self._body_of(toaster) == "body"
        assert self._suffix_of(toaster) == ""

    def test_the_count_reappears_once_a_real_sync_clears_the_flag(self, monkeypatch):
        monkeypatch.setattr(wx, "CallAfter", lambda fn, *a, **kw: None)
        toaster = _FakeToaster()
        chat = _chat(unread=230, records=200)
        mgr = _Stub(toaster, chats={"j@g.us": chat})

        mgr._dispatch("title", "body", "j@g.us")

        assert "230" in self._suffix_of(toaster)

    def test_locked_chat_refreshes_private_count_and_has_no_quick_actions(self, monkeypatch):
        monkeypatch.setattr(wx, "CallAfter", lambda fn, *a, **kw: None)
        toaster = _FakeToaster()
        mgr = _Stub(
            toaster, interactable=True,
            chats={"j@g.us": _chat(unread=7, records=20)},
            locked_jids={"j@g.us"},
        )

        mgr._dispatch("Contact name", "private message body", "j@g.us", {"id": "M1"})

        toast = toaster.shown_toasts[0]
        assert toast.text_fields == ["WinZapp", "7 [chat_lock_notification_plural]"]
        assert toast.inputs == []
        assert toast.actions == []

    def test_locked_chat_count_uses_mapped_jid_chat(self, monkeypatch):
        monkeypatch.setattr(wx, "CallAfter", lambda fn, *a, **kw: None)
        toaster = _FakeToaster()
        lid = "1234567890@lid"
        phone_chat = _chat(unread=9, records=20)
        mgr = _Stub(toaster, chats={"1234567890@s.whatsapp.net": phone_chat})
        mgr.main_window.is_chat_locked = lambda jid: jid == lid
        mgr.main_window.get_chat = lambda jid: phone_chat if jid == lid else None

        mgr._dispatch("Contact name", "private message body", lid, {"id": "M1"})

        toast = toaster.shown_toasts[0]
        assert toast.text_fields == ["WinZapp", "9 [chat_lock_notification_plural]"]


class TestInteractableAccessibility:
    """The reply box had no accessible label (empty placeholder, the field
    NVDA actually reads) and no real "Enviar" button (no explicit
    ToastButton at all, so nothing for Tab to land on). Also covers the new
    "Reagir" quick-action, added beside it when a msg_key is available."""

    def test_reply_box_placeholder_is_set_and_caption_is_not(self, monkeypatch):
        """placeholder is what Windows exposes as the field's accessible
        Name — that's the actual NVDA fix. caption renders as a separate
        visible line above the field; setting it to the same text doubled
        up "Responder..." on screen once placeholder was no longer empty."""
        monkeypatch.setattr(wx, "CallAfter", lambda fn, *a, **kw: None)
        toaster = _FakeToaster()
        mgr = _Stub(toaster, interactable=True)

        mgr._dispatch("title", "body", "j@g.us")

        toast = toaster.shown_toasts[0]
        reply_inputs = [i for i in toast.inputs if i.input_id == "reply_box"]
        assert len(reply_inputs) == 1
        assert reply_inputs[0].placeholder
        assert not reply_inputs[0].caption

    def test_reply_box_has_a_related_send_button(self, monkeypatch):
        monkeypatch.setattr(wx, "CallAfter", lambda fn, *a, **kw: None)
        toaster = _FakeToaster()
        mgr = _Stub(toaster, interactable=True)

        mgr._dispatch("title", "body", "j@g.us")

        toast = toaster.shown_toasts[0]
        send_buttons = [a for a in toast.actions if a.arguments == "do_reply"]
        assert len(send_buttons) == 1
        reply_box = next(i for i in toast.inputs if i.input_id == "reply_box")
        assert send_buttons[0].relatedInput is reply_box

    def test_no_react_buttons_without_a_message_key(self, monkeypatch):
        """_maybe_notify_reaction() (reacting to your own message) has no
        message to quick-react to — msg_key stays None there."""
        monkeypatch.setattr(wx, "CallAfter", lambda fn, *a, **kw: None)
        toaster = _FakeToaster()
        mgr = _Stub(toaster, interactable=True)

        mgr._dispatch("title", "body", "j@g.us", None)

        toast = toaster.shown_toasts[0]
        assert not any(a.arguments.startswith("do_react:") for a in toast.actions)

    def test_react_buttons_present_with_a_message_key(self, monkeypatch):
        """One plain ToastButton per emoji — not a second input control
        (a selection dropdown) alongside the reply text box. Combining two
        different input types in one toast was the prime suspect for a live
        regression (notifications losing all accessible content and playing
        Windows' default sound instead of the app's), so reactions are kept
        to independent buttons, same shape as the reply button."""
        monkeypatch.setattr(wx, "CallAfter", lambda fn, *a, **kw: None)
        toaster = _FakeToaster()
        mgr = _Stub(toaster, interactable=True)

        mgr._dispatch("title", "body", "j@g.us", {"id": "ABC123", "fromMe": False})

        toast = toaster.shown_toasts[0]
        assert not any(i.input_id == "react_box" for i in toast.inputs)
        react_buttons = [a for a in toast.actions if a.arguments.startswith("do_react:")]
        assert len(react_buttons) == len(NotificationManager._TOAST_REACTIONS)
        assert {a.arguments.split(":", 1)[1] for a in react_buttons} == set(NotificationManager._TOAST_REACTIONS)

    def test_total_action_count_stays_within_the_toast_budget(self, monkeypatch):
        """Windows toasts realistically render at most ~5 actions (buttons +
        inputs combined) reliably — 1 reply input + 1 send button + the
        reaction buttons must stay comfortably under that."""
        monkeypatch.setattr(wx, "CallAfter", lambda fn, *a, **kw: None)
        toaster = _FakeToaster()
        mgr = _Stub(toaster, interactable=True)

        mgr._dispatch("title", "body", "j@g.us", {"id": "ABC123"})

        toast = toaster.shown_toasts[0]
        assert len(toast.inputs) + len(toast.actions) <= 5

    def test_activating_with_do_react_arguments_sends_the_chosen_emoji(self, monkeypatch):
        monkeypatch.setattr(wx, "CallAfter", lambda fn, *a, **kw: fn(*a, **kw))
        toaster = _FakeToaster()
        mgr = _Stub(toaster, interactable=True)
        reacted = []
        mgr._do_react = lambda jid, msg_key, emoji: reacted.append((jid, msg_key, emoji))

        mgr._dispatch("title", "body", "j@g.us", {"id": "ABC123"})

        toast = toaster.shown_toasts[0]

        class _Event:
            arguments = "do_react:👍"
            inputs = {}

        toast.on_activated(_Event())
        assert reacted == [("j@g.us", {"id": "ABC123"}, "👍")]

    def test_activating_with_reply_text_quotes_the_triggering_message(self, monkeypatch):
        """A reply from the toast used to always send as a brand new
        message — msg_key never made it into the enqueued PendingMessage's
        "quoted" field, so WhatsApp had nothing to attach the reply to."""
        monkeypatch.setattr(wx, "CallAfter", lambda fn, *a, **kw: fn(*a, **kw))
        toaster = _FakeToaster()
        mgr = _Stub(toaster, interactable=True)

        mgr._dispatch("title", "body", "j@g.us", {"id": "ABC123", "fromMe": False})

        toast = toaster.shown_toasts[0]

        class _Event:
            arguments = "do_reply"
            inputs = {"reply_box": "valeu!"}

        toast.on_activated(_Event())

        [pm] = mgr.main_window.message_queue.enqueued
        assert pm.text == "valeu!"
        assert pm.quoted == {"key": {"id": "ABC123", "fromMe": False}}


class TestDoReply:
    def test_quotes_the_message_key_when_given(self):
        mgr = _Stub()
        mgr._do_reply("j@g.us", "oi", {"id": "M1", "fromMe": False})

        [pm] = mgr.main_window.message_queue.enqueued
        assert pm.jid == "j@g.us"
        assert pm.text == "oi"
        assert pm.quoted == {"key": {"id": "M1", "fromMe": False}}

    def test_sends_plain_when_no_message_key(self):
        """_maybe_notify_reaction() notifications carry no msg_key — a
        reply from one of those has nothing to quote."""
        mgr = _Stub()
        mgr._do_reply("j@g.us", "oi")

        [pm] = mgr.main_window.message_queue.enqueued
        assert pm.quoted is None

    def test_empty_text_is_a_no_op(self):
        mgr = _Stub()
        mgr._do_reply("j@g.us", "", {"id": "M1"})
        assert mgr.main_window.message_queue.enqueued == []


class TestDoNotDisturbSilencesWinZappsOwnChannels:
    """Under Do Not Disturb the sound and the spoken line stay silent: they are
    WinZapp's own, so nothing else honours the setting for them. The banner is
    handed to Windows, which decides what to show and keeps the notification in
    the notification centre.

    A banner that was not shown must not be traded for speech, so the spoken
    fallback is silent as well.
    """

    class _Manager:
        from core.notification_manager import NotificationManager as _NM
        _dispatch = _NM._dispatch

        def __init__(self):
            self._toaster = None
            self.announced = []
            self.sounds = []

        def _announce_unshown(self, title, body):
            self.announced.append((title, body))

        def _play_sound(self, remote_jid="", sound_event=None, tid="-"):
            self.sounds.append(remote_jid)

    def _dispatch(self, monkeypatch, quiet):
        monkeypatch.setattr(
            "core.quiet_hours.is_quiet_hours_active", lambda: quiet
        )
        mgr = self._Manager()
        mgr._dispatch("Fulano", "oi", "5511@s.whatsapp.net")
        return mgr

    def test_nothing_is_announced_under_do_not_disturb(self, monkeypatch):
        mgr = self._dispatch(monkeypatch, quiet=True)
        assert mgr.announced == []

    def test_the_banner_is_still_handed_to_windows(self, monkeypatch):
        monkeypatch.setattr(wx, "CallAfter", lambda fn, *a, **kw: fn(*a, **kw))
        from tests.test_background_notification_not_duplicated import _Toaster
        monkeypatch.setattr("core.quiet_hours.is_quiet_hours_active", lambda: True)
        toaster = _Toaster()
        mgr = self._Manager()
        mgr._toaster = toaster
        mgr.i18n = _FakeI18n()
        mgr.main_window = SimpleNamespace(settings={}, output=lambda *a, **k: None)
        mgr._interactable = False
        mgr._last_shown_at = None
        mgr._toast_tag = lambda jid: "t"
        mgr._toast_group = lambda: "g"
        mgr._toast_tags = lambda jid: ["t"]
        mgr._hide_active_banners = lambda tag: None
        mgr._ledger = NotificationLedger()
        mgr._chat_key = lambda jid: jid
        mgr._dispatch("Fulano", "oi", "5511@s.whatsapp.net")
        assert len(toaster.shown) == 1 and mgr.sounds == [] and mgr.announced == []

    def test_no_sound_is_played_under_do_not_disturb(self, monkeypatch):
        mgr = self._dispatch(monkeypatch, quiet=True)
        assert mgr.sounds == []

    def test_the_fallback_announcement_still_happens_normally(self, monkeypatch):
        """With no toaster and DND off, the spoken fallback is the only
        notification there is — it must not be lost."""
        mgr = self._dispatch(monkeypatch, quiet=False)
        assert mgr.announced == [("Fulano", "oi")]


class TestClearForChat:
    """Reading a chat inside the app removes its toast from the notification area."""

    class _Mgr(_Stub):
        _chat_key = NotificationManager._chat_key
        _note_clear = NotificationManager._note_clear
        _run_request = NotificationManager._run_request
        _remove_toast_for_chat = NotificationManager._remove_toast_for_chat
        _remove_tag = lambda self, tag, group: self.removed.append((tag, group))
        clear_for_chat = NotificationManager.clear_for_chat

        def __init__(self):
            super().__init__(toaster=_FakeToaster())
            self._toaster.toastNotifier = _History([])
            self.removed = []

    def test_removes_only_the_tag_of_the_read_chat(self):
        mgr = self._Mgr()
        mgr._remove_toast_for_chat("a@s.whatsapp.net")
        assert mgr.removed == [(mgr._toast_tag("a@s.whatsapp.net"), mgr._toast_group())]

    def test_it_works_without_any_toast_shown_in_this_run(self):
        """After a restart nothing was shown yet; the tag is still found."""
        mgr = self._Mgr()
        mgr._remove_toast_for_chat("b@s.whatsapp.net")
        assert len(mgr.removed) == 1

    def test_another_chats_toast_is_not_touched(self):
        mgr = self._Mgr()
        mgr._remove_toast_for_chat("a@s.whatsapp.net")
        assert mgr._toast_tag("b@s.whatsapp.net") not in [t for t, _g in mgr.removed]

    def test_clear_request_is_queued_and_never_replaces_a_toast(self):
        mgr = self._Mgr()
        mgr.clear_for_chat("a@s.whatsapp.net")
        item, dropped = mgr._coalesce_pending(("Bia", "oi", "b@s.whatsapp.net"))
        assert item == ("Bia", "oi", "b@s.whatsapp.net")
        assert dropped == 0

    def test_pending_toast_of_the_read_chat_is_skipped(self):
        mgr = self._Mgr()
        mgr._skip_jids = set()
        mgr._ledger.register("a@s.whatsapp.net")      # its toast is queued, so the ledger knows it
        mgr.clear_for_chat("a@s.whatsapp.net")
        mgr._coalesce_pending(("Ana", "oi", "a@s.whatsapp.net"))
        assert "a@s.whatsapp.net" in mgr._skip_jids

    def test_toast_queued_after_the_read_is_not_skipped(self):
        from core.notification_manager import _ClearRequest
        mgr = self._Mgr()
        mgr._skip_jids = set()
        mgr._queue.put(_ClearRequest("a@s.whatsapp.net"))
        mgr._queue.put(("Ana", "m2", "a@s.whatsapp.net"))
        item, _ = mgr._coalesce_pending(("Ana", "m1", "a@s.whatsapp.net"))
        assert item[1] == "m2"
        assert "a@s.whatsapp.net" not in mgr._skip_jids
