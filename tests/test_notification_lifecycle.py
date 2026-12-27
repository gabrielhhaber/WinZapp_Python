"""A notification follows the chat's unread state, whoever changes it."""

import queue
import tracemalloc
from types import SimpleNamespace

import pytest
import wx

from core.notification_ledger import NotificationLedger
from core.notification_manager import NotificationManager, _ClearRequest
from core.notification_sync import (
    reconcile_notifications, retire_message_notifications, sweep_system_notifications)

A, B, C = "1@s.whatsapp.net", "2@s.whatsapp.net", "3@s.whatsapp.net"
SECRET = b"account-one-secret-0123456789"


class Manager:
    """The real methods on a plain object; the system calls are recorded."""

    _is_message_item = staticmethod(NotificationManager._is_message_item)
    send = NotificationManager.send
    clear_for_chat = NotificationManager.clear_for_chat
    retire_stale = NotificationManager.retire_stale
    retire_message = NotificationManager.retire_message
    clear_all = NotificationManager.clear_all
    sweep_system_notifications = NotificationManager.sweep_system_notifications
    _run_request = NotificationManager._run_request
    _toast_tag = NotificationManager._toast_tag
    _toast_group = NotificationManager._toast_group
    _toast_tags = NotificationManager._toast_tags
    chat_renamed = NotificationManager.chat_renamed
    _chat_key = staticmethod(lambda jid: jid)
    TOAST_GRP = NotificationManager.TOAST_GRP

    def __init__(self, secret=SECRET, max_entries=None):
        self._queue = queue.Queue()
        self._ledger = NotificationLedger(max_entries) if max_entries else NotificationLedger()
        self._secret = secret
        # every chat has an unread message when its notification is made
        self.main_window = SimpleNamespace(get_chat=lambda jid: {"unreadCount": 1})
        self.calls = []
        self._sweep_lock = __import__("threading").Lock()
        self._sweep_pending = False

    # what the platform adapter would do
    def _remove_toast_for_chat(self, jid):
        self.calls.append(("remove", jid))

    def _remove_all_toasts(self):
        self.calls.append(("remove_all",))

    def _sweep_system_notifications(self, read, nothing_unread):
        self.calls.append(("sweep", frozenset(read), nothing_unread))

    def _update_unread_text(self, jid, count):
        self.calls.append(("update", jid, count))

    def run_queue(self):
        """What the worker thread does with what was queued, in order."""
        while not self._queue.empty():
            item = self._queue.get_nowait()
            if isinstance(item, _ClearRequest):
                self._run_request(item)
        calls, self.calls = self.calls, []
        return calls

    def removed(self):
        return [call[1] for call in self.run_queue() if call[0] == "remove"]


def window(chats, manager=None):
    return SimpleNamespace(chats=chats, notification_manager=manager)


def key(i):
    return {"id": f"m{i}", "fromMe": False}


def unread(n):
    return {"unreadCount": n}


class TestReadElsewhereRemovesTheNotification:
    def test_read_on_the_phone(self):
        m = Manager()
        m.send("A", "hi", A, key(1))
        m._queue.get_nowait()
        assert reconcile_notifications(window({A: unread(0)}, m)) == 1
        assert m.removed() == [A] and not m._ledger.is_active(A)

    def test_unread_chats_keep_theirs(self):
        m = Manager()
        m.send("A", "hi", A, key(1))
        m.send("B", "yo", B, key(2))
        reconcile_notifications(window({A: unread(0), B: unread(3)}, m))
        assert m._ledger.is_active(B) and not m._ledger.is_active(A)

    def test_a_late_duplicate_event_changes_nothing(self):
        m = Manager()
        m.send("A", "hi", A, key(1))
        w = window({A: unread(0)}, m)
        assert reconcile_notifications(w) == 1
        assert reconcile_notifications(w) == 0
        assert m.removed().count(A) == 1

    def test_a_deleted_or_cleared_chat(self):
        m = Manager()
        m.send("A", "hi", A, key(1))
        assert reconcile_notifications(window({}, m)) == 1

    def test_an_unsynced_count_is_not_a_read(self):
        m = Manager()
        m.send("A", "hi", A, key(1))
        reconcile_notifications(window({A: {"unreadCount": 0, "_unread_count_unsynced": True}}, m))
        assert m._ledger.is_active(A)

    def test_nothing_is_queued_when_no_notification_exists(self):
        m = Manager()
        assert reconcile_notifications(window({A: unread(0)}, m)) == 0
        assert m._queue.empty()

    def test_a_window_without_a_manager(self):
        assert reconcile_notifications(window({}, None)) == 0

    def test_a_failing_adapter_never_reaches_the_caller(self):
        class Broken:
            def retire_stale(self, chats):
                raise OSError("notification platform unavailable")
        assert reconcile_notifications(window({}, Broken())) == 0


class TestNotificationsThatAreNotMessages:
    def test_a_reaction_or_edit_is_not_tied_to_the_unread_count(self):
        m = Manager()
        m.send("A", "reacted", A, key(1), sound_event="reaction_received")
        assert not m._ledger.is_active(A)
        assert reconcile_notifications(window({A: unread(0)}, m)) == 0

    def test_a_sound_only_item_registers_nothing(self):
        m = Manager()
        m.send(None, None, A)
        assert len(m._ledger) == 0


class TestQueuedBeforeItIsShown:
    def _worker(self, m, shown):
        m._setup_toaster = lambda: None
        m._coalesce_pending = lambda item: (item, 0)
        m._dispatch = lambda *a, **k: shown.append(a)
        m._remove_toast_for_chat = lambda jid: None

    def test_read_before_it_is_shown_it_is_never_shown(self):
        m, shown = Manager(), []
        self._worker(m, shown)
        m.send("A", "hi", A, key(1))
        m.clear_for_chat(A)                      # read on the phone meanwhile
        m._queue.put(None)
        NotificationManager._worker_loop(m)
        assert shown == []

    def test_unread_it_is_shown(self):
        m, shown = Manager(), []
        self._worker(m, shown)
        m.send("A", "hi", A, key(1))
        m._queue.put(None)
        NotificationManager._worker_loop(m)
        assert len(shown) == 1

    def test_a_chat_that_gets_a_message_while_another_toast_is_being_shown(self):
        m, shown = Manager(), []
        m._setup_toaster = lambda: None
        m._coalesce_pending = lambda item: (item, 0)
        m._remove_toast_for_chat = lambda jid: None

        def dispatch(title, body, jid, key_=None, **kw):
            shown.append(jid)
            if jid == A:                               # B arrives during A's display
                m.send("B", "yo", B, key(2))
                m._queue.put(None)

        m._dispatch = dispatch
        m.send("A", "hi", A, key(1))
        NotificationManager._worker_loop(m)
        m._queue.put(None)
        NotificationManager._worker_loop(m)
        assert shown == [A, B]


class TestTwoAccountsAreIsolated:
    def test_each_manager_has_its_own_ledger_and_identifiers(self):
        one, two = Manager(), Manager(secret=b"account-two-secret-0123456789")
        one.send("A", "hi", A, key(1))
        assert not two._ledger.is_active(A)
        assert one._toast_group() != two._toast_group()
        assert one._toast_tag(A) != two._toast_tag(A)
        reconcile_notifications(window({A: unread(0)}, two))
        assert one._ledger.is_active(A)


class TestLeavingAndStarting:
    def test_logout_clears_everything_of_the_account(self):
        m = Manager()
        m.send("A", "hi", A, key(1))
        m.clear_all()
        assert len(m._ledger) == 0 and m.run_queue() == [("remove_all",)]

    def test_the_sweep_is_asked_with_the_read_chats_whatever_the_others_are(self):
        m = Manager()
        chats = {A: unread(0), B: unread(2), C: unread(0)}
        assert sweep_system_notifications(window(chats, m)) is True
        assert m.run_queue() == [("sweep", frozenset({A, C}), False)]

    def test_nothing_unread_is_said_so_for_the_legacy_toast(self):
        m = Manager()
        sweep_system_notifications(window({A: unread(0)}, m))
        assert m.run_queue() == [("sweep", frozenset({A}), True)]

    def test_an_unsynced_chat_is_never_in_the_read_set(self):
        m = Manager()
        sweep_system_notifications(window({A: {"unreadCount": 0, "_unread_count_unsynced": True}}, m))
        assert m.run_queue() == [("sweep", frozenset(), False)]


# ── the platform adapter, with a fake notification area ──────────────────────

class _Area:
    """What Action Center would hold, keyed like Windows keys it: (group, tag)."""

    def __init__(self):
        self.items = {}
        self.hidden = []
        self.toastNotifier = self

    def add(self, group, tag):
        self.items[(group, tag)] = SimpleNamespace(group=group, tag=tag)

    def hide(self, item):
        self.hidden.append(item)


class RealWindowsSide(Manager):
    """Manager with the real Windows removal and sweep over a fake area."""

    _remove_toast_for_chat = NotificationManager._remove_toast_for_chat
    _sweep_system_notifications = NotificationManager._sweep_system_notifications

    def __init__(self, area, secret=SECRET):
        super().__init__(secret)
        self._toaster = SimpleNamespace(toastNotifier=area, _AUMID="WinZapp",
                                        remove_toast_group=lambda group: self.groups.append(group))
        self._area = area
        self.groups = []

    def _history_items(self):
        return list(self._area.items.values())

    def _remove_tag(self, tag, group):
        self._area.items.pop((group, tag), None)

    def removed(self):
        self.run_queue()
        return None


def show(manager, area, jid):
    """What _dispatch does to the area for one toast: tag per chat, group per
    account (same key replaces)."""
    area.add(manager._toast_group(), manager._toast_tag(jid))


class TestWindowsIdentifiersAcrossARestart:
    def test_a_b_and_c_are_notified_a_and_b_are_read_while_closed_c_stays(self):
        area = _Area()
        before = RealWindowsSide(area)
        for jid in (A, B, C):
            show(before, area, jid)
        assert len(area.items) == 3                       # side by side
        # WinZapp is closed; the phone reads A and B. A new process starts:
        after = RealWindowsSide(area)                     # same secret from the account folder
        chats = {A: unread(0), B: unread(0), C: unread(4)}
        sweep_system_notifications(window(chats, after))
        after.run_queue()
        left = {tag for (_g, tag) in area.items}
        assert left == {after._toast_tag(C)}

    def test_it_does_not_depend_on_the_other_chats_being_read(self):
        area = _Area()
        m = RealWindowsSide(area)
        show(m, area, A)
        show(m, area, B)
        sweep_system_notifications(window({A: unread(0), B: unread(9)}, m))
        m.run_queue()
        assert len(area.items) == 1 and (m._toast_group(), m._toast_tag(B)) in area.items

    def test_another_accounts_toasts_are_never_touched(self):
        area = _Area()
        mine = RealWindowsSide(area)
        other = RealWindowsSide(area, secret=b"account-two-secret-0123456789")
        show(mine, area, A)
        show(other, area, A)
        sweep_system_notifications(window({A: unread(0)}, mine))
        mine.run_queue()
        assert list(area.items) == [(other._toast_group(), other._toast_tag(A))]

    def test_an_unknown_tag_is_left_alone(self):
        area = _Area()
        m = RealWindowsSide(area)
        area.add(m._toast_group(), "wz-not-from-a-loaded-chat")
        sweep_system_notifications(window({A: unread(0)}, m))
        m.run_queue()
        assert len(area.items) == 1

    def test_the_toast_of_an_old_version_goes_only_when_nothing_is_unread(self):
        area = _Area()
        m = RealWindowsSide(area)
        area.add(NotificationManager.TOAST_GRP, "winzapp_active")
        sweep_system_notifications(window({A: unread(0), B: unread(2)}, m))
        m.run_queue()
        assert m.groups == []
        sweep_system_notifications(window({A: unread(0), B: unread(0)}, m))
        m.run_queue()
        assert m.groups == [NotificationManager.TOAST_GRP]

    def test_a_chat_is_removed_by_its_tag_in_a_fresh_process(self):
        area = _Area()
        show(RealWindowsSide(area), area, A)
        show(RealWindowsSide(area), area, B)
        fresh = RealWindowsSide(area)
        fresh._remove_toast_for_chat(A)
        assert [t for (_g, t) in area.items] == [fresh._toast_tag(B)]

    def test_removal_hides_the_banner_too_but_only_that_chats(self):
        area = _Area()
        m = RealWindowsSide(area)
        show(m, area, A)
        show(m, area, B)
        m._remove_toast_for_chat(A)
        assert [i.tag for i in area.hidden] == [m._toast_tag(A)]


class TestHowManyToastsLiveAtOnce:
    """Through the real _dispatch: N chats leave N toasts, one per chat."""

    @pytest.mark.parametrize("chats", [3, 10, 50])
    def test_each_chat_keeps_its_own_toast(self, chats, monkeypatch):
        from tests.test_notifications import _FakeToaster, _Stub
        monkeypatch.setattr(wx, "CallAfter", lambda fn, *a, **kw: None)
        toaster = _FakeToaster()
        mgr = _Stub(toaster)
        for n in range(chats):
            mgr._dispatch("t", "b", f"{n}@s.whatsapp.net")
        mgr._dispatch("t", "again", "0@s.whatsapp.net")           # a second message of chat 0
        area = {(t.group, t.tag) for t in toaster.shown_toasts}
        assert len(toaster.shown_toasts) == chats + 1
        assert len(area) == chats                                  # the repeat replaces chat 0's
        assert len({g for g, _t in area}) == 1                     # one group for the account

    def test_the_old_single_toast_identity_is_gone(self, monkeypatch):
        from tests.test_notifications import _FakeToaster, _Stub
        monkeypatch.setattr(wx, "CallAfter", lambda fn, *a, **kw: None)
        toaster = _FakeToaster()
        _Stub(toaster)._dispatch("t", "b", "0@s.whatsapp.net")
        toast = toaster.shown_toasts[0]
        assert toast.tag != "winzapp_active" and toast.group != NotificationManager.TOAST_GRP


class TestPartlyReadChats:
    def test_fourteen_of_fifteen_read_refreshes_the_count(self):
        m = Manager()
        m.send("A", "hi", A, key(15))
        m._ledger.note_shown_unread(A, 15)
        m._queue.get_nowait()
        reconcile_notifications(window({A: unread(1)}, m))
        assert m.run_queue() == [("update", A, 1)]
        assert m._ledger.is_active(A)

    def test_the_same_count_is_not_sent_again(self):
        m = Manager()
        m.send("A", "hi", A, key(15))
        m._ledger.note_shown_unread(A, 15)
        w = window({A: unread(6)}, m)
        reconcile_notifications(w)
        reconcile_notifications(w)
        assert [c for c in m.run_queue() if c[0] == "update"] == [("update", A, 6)]

    def test_a_count_that_grew_is_a_new_message_not_an_update(self):
        m = Manager()
        m.send("A", "hi", A, key(1))
        m._ledger.note_shown_unread(A, 2)
        reconcile_notifications(window({A: unread(5)}, m))
        assert [c for c in m.run_queue() if c[0] == "update"] == []

    def test_an_unsynced_count_is_not_used(self):
        m = Manager()
        m.send("A", "hi", A, key(1))
        m._ledger.note_shown_unread(A, 9)
        reconcile_notifications(window({A: {"unreadCount": 3, "_unread_count_unsynced": True}}, m))
        assert [c for c in m.run_queue() if c[0] == "update"] == []


class TestWithdrawnMessages:
    def test_a_revoked_message_takes_its_notification_away_though_others_are_unread(self):
        m = Manager()
        m.send("A", "secret text", A, key(7))
        w = window({A: unread(5)}, m)
        assert retire_message_notifications(w, A, "m7") == 1
        assert m.removed() == [A] and not m._ledger.is_active(A)

    def test_a_message_that_is_not_the_one_shown_leaves_it(self):
        m = Manager()
        m.send("A", "hi", A, key(7))
        assert retire_message_notifications(window({A: unread(5)}, m), A, "m3") == 0
        assert m._ledger.is_active(A)

    def test_several_messages_at_once(self):
        m = Manager()
        m.send("A", "x", A, key(7))
        m.send("B", "y", B, key(8))
        assert retire_message_notifications(window({}, m), A, {"m7", "m8"}) == 1
        assert m._ledger.is_active(B)

    def test_another_chat_with_the_same_message_id_is_not_touched(self):
        m = Manager()
        m.send("A", "x", A, key(7))
        m.send("B", "y", B, key(7))
        retire_message_notifications(window({}, m), A, {"m7"})
        assert not m._ledger.is_active(A) and m._ledger.is_active(B)

    def test_no_manager_or_no_ids(self):
        assert retire_message_notifications(window({}, None), A, {"m1"}) == 0
        assert retire_message_notifications(window({}, Manager()), A, set()) == 0


class TestTheLedgerCap:
    def test_a_thousand_chats_can_all_still_be_cleaned(self):
        m = Manager(max_entries=512)
        chats = {}
        for n in range(1000):
            jid = f"{n}@s.whatsapp.net"
            m.send("t", "b", jid, key(n))
            chats[jid] = unread(0)
        assert len(m._ledger) == 512
        reconcile_notifications(window(chats, m))
        calls = m.run_queue()
        # the ledger knew 512; for the rest the system's own identifiers are read
        sweeps = [c for c in calls if c[0] == "sweep"]
        assert len(sweeps) == 1 and len(sweeps[0][1]) == 1000

    def test_513_chats_trigger_one_sweep_and_not_more(self):
        m = Manager(max_entries=512)
        chats = {f"{n}@s.whatsapp.net": unread(0) for n in range(513)}
        for jid in chats:
            m.send("t", "b", jid, key(1))
        w = window(chats, m)
        reconcile_notifications(w)
        reconcile_notifications(w)
        assert len([c for c in m.run_queue() if c[0] == "sweep"]) == 1

    def test_under_the_cap_no_sweep_is_needed(self):
        m = Manager()
        m.send("t", "b", A, key(1))
        reconcile_notifications(window({A: unread(0)}, m))
        assert [c for c in m.run_queue() if c[0] == "sweep"] == []


class TestOrderAndConcurrency:
    def test_a_newer_message_registered_meanwhile_is_not_removed_by_an_older_decision(self):
        m = Manager()
        m.send("old", "x", A, key(1))
        decided = m._ledger.stale(lambda k: unread(0))          # decided: A is read ...
        m.send("new", "y", A, key(2))                            # ... a newer message arrives
        for chat_key, seq in decided:
            m.clear_for_chat(chat_key, seq)
        assert m._ledger.with_message("m2", A) and not m._ledger.with_message("m1", A)

    def test_read_event_then_new_message_in_queue_order(self):
        m = Manager()
        m.send("old", "x", A, key(1))
        m.clear_for_chat(A)
        m.send("new", "y", A, key(2))
        kinds = [type(i).__name__ if isinstance(i, _ClearRequest) else i[1] for i in list(m._queue.queue)]
        assert kinds == ["x", "_ClearRequest", "y"]
        assert m._ledger.is_active(A)

    def test_a_notification_the_user_dismissed_by_hand_is_replaced_by_the_next_message(self):
        m = Manager()
        m.send("t", "first", A, key(1))
        # the user swipes it away; WinZapp is not told, nothing is marked read
        m.send("t", "second", A, key(2))
        assert m._ledger.with_message("m2", A) and m._ledger.is_active(A)

    def test_a_sweep_after_waking_with_more_arrivals_keeps_new_unread(self):
        m = Manager()
        for jid in (A, B):
            m.send("t", "x", jid, key(1))
        chats = {A: unread(0), B: unread(0)}
        reconcile_notifications(window(chats, m))
        m.send("t", "new", B, key(9))                            # arrives right after
        assert m._ledger.is_active(B) and not m._ledger.is_active(A)


class TestWhatIsTrackedAtSendTime:
    def test_a_message_in_an_open_but_unfocused_chat_survives_the_rebuild(self):
        m = Manager()
        m.main_window = SimpleNamespace(get_chat=lambda jid: {"unreadCount": 0})
        m.send("A", "hi", A, key(1))                   # count is 0: the chat is open
        assert m._ledger.is_active(A)                  # still shown, not skipped
        assert reconcile_notifications(window({A: unread(0)}, m)) == 0
        assert m.removed() == []

    def test_an_explicit_read_on_another_device_still_removes_it(self):
        m = Manager()
        m.main_window = SimpleNamespace(get_chat=lambda jid: {"unreadCount": 0})
        m.send("A", "hi", A, key(1))
        m.clear_for_chat(A)
        assert not m._ledger.is_active(A)

    def test_the_silent_toast_of_the_virtual_buffer_is_a_message_toast(self):
        from core.notification_manager import SILENT_SOUND_EVENT
        m = Manager()
        m.send("A", "hi", A, key(1), sound_event=SILENT_SOUND_EVENT)
        assert reconcile_notifications(window({A: unread(0)}, m)) == 1


class TestWhereTheAppLearnsAboutAReadChat:
    """The entry points that change a chat's unread state all reach the one
    service (wiring guard: each of them is heavy to run, so the source of the
    method is checked for the call, and the service itself is tested above)."""

    def test_the_sync_round_that_settles_reconciles_and_sweeps(self):
        from main_window.sync import SyncMixin
        m = Manager()
        m.send("A", "hi", A, key(1))
        w = SimpleNamespace(chats={A: unread(0)}, notification_manager=m)
        SyncMixin._after_sync_notifications(w)
        calls = m.run_queue()
        assert ("remove", A) in calls and any(c[0] == "sweep" for c in calls)

    @pytest.mark.parametrize("method,needle", [
        ("on_chat_unread_update", "clear_for_chat"),
        ("_apply_chat_lists", "reconcile_notifications"),
        ("mark_conversation_as_read", "clear_for_chat"),
        ("_on_disconnect", "clear_all"),
        ("_run_sync", "_after_sync_notifications"),
        ("_apply_remote_revoke", "retire_message_notifications"),
        ("_remove_expired_group_messages", "retire_message_notifications"),
    ])
    def test_each_entry_point_reaches_the_service(self, method, needle):
        from tests.god_modules import main_window_method_source
        assert needle in main_window_method_source(method)

    def test_a_local_delete_reaches_it_too(self):
        import inspect
        from ui.conversations import ConversationsPanel
        assert "retire_message_notifications" in inspect.getsource(ConversationsPanel.remove_messages_by_id)


class TestResourcesAndSpeed:
    def test_a_hundred_cycles_leave_nothing_behind(self):
        m = Manager()
        chats = {}
        tracemalloc.start()
        for i in range(100):
            for n in range(20):
                jid = f"{n}@s.whatsapp.net"
                m.send("T", "b", jid, key(i))
                chats[jid] = unread(0)
            reconcile_notifications(window(chats, m))
            m.run_queue()
        before = tracemalloc.get_traced_memory()[0]
        for i in range(100):
            for n in range(20):
                m.send("T", "b", f"{n}@s.whatsapp.net", key(i))
            reconcile_notifications(window(chats, m))
            m.run_queue()
        grown = tracemalloc.get_traced_memory()[0] - before
        tracemalloc.stop()
        assert len(m._ledger) == 0 and grown < 256 * 1024

    @pytest.mark.parametrize("count", [1, 10, 100, 500, 1000])
    def test_retiring_many_costs_one_pass(self, count):
        """Counted, not timed: a wall-clock limit failed on a slow CI runner."""

        class Chats(dict):
            lookups = 0

            def get(self, key, default=None):
                self.lookups += 1
                return super().get(key, default)

            def __iter__(self):
                raise AssertionError("retiring must not scan the chats")

            def items(self):
                raise AssertionError("retiring must not scan the chats")

            keys = values = items

        m = Manager()
        chats = Chats()
        for n in range(count):
            jid = f"{n}@s.whatsapp.net"
            m.send("T", "b", jid, key(n))
            chats[jid] = unread(0)
        live = min(count, 512)                  # the ledger's own cap
        while not m._queue.empty():             # the notifications themselves
            m._queue.get_nowait()
        if count > live:
            m._ledger.take_overflow()           # the sweep after an overflow scans, by design
        assert reconcile_notifications(window(chats, m)) == live
        assert chats.lookups == live            # one per live notification
        assert m._queue.qsize() == live         # one removal each


class TestNoWastedSystemCalls:
    def test_a_zero_count_event_for_an_unknown_chat_queues_nothing(self):
        m = Manager()
        m.clear_for_chat(A)
        assert m._queue.empty()

    def test_a_read_done_here_is_always_carried_out(self):
        m = Manager()
        m.clear_for_chat(A, force=True)
        assert m.run_queue() == [("remove", A)]

    def test_a_known_chat_is_removed(self):
        m = Manager()
        m.send("t", "b", A, key(1))
        m.clear_for_chat(A)
        assert A in m.removed()

    def test_repeated_sweeps_queue_one_until_it_has_run(self):
        m = Manager()
        w = window({A: unread(0)}, m)
        for _ in range(20):
            sweep_system_notifications(w)
        assert len([c for c in m.run_queue() if c[0] == "sweep"]) == 1
        sweep_system_notifications(w)               # after it ran, the next one is allowed
        assert len([c for c in m.run_queue() if c[0] == "sweep"]) == 1

    def test_an_overflowing_ledger_does_not_pile_up_sweeps(self):
        m = Manager(max_entries=4)
        chats = {f"{n}@s.whatsapp.net": unread(0) for n in range(50)}
        for jid in chats:
            m.send("t", "b", jid, key(1))
        for _ in range(5):
            reconcile_notifications(window(chats, m))
        assert len([c for c in m.run_queue() if c[0] == "sweep"]) == 1


class TestResilience:
    def test_a_sweep_that_failed_to_start_does_not_disable_the_next(self):
        m = Manager()

        class Flaky(dict):
            calls = 0

            def items(self):
                Flaky.calls += 1
                if Flaky.calls == 1:
                    raise RuntimeError("dictionary changed size during iteration")
                return super().items()

        with pytest.raises(RuntimeError):
            m.sweep_system_notifications(Flaky({A: unread(0)}))
        m.sweep_system_notifications(Flaky({A: unread(0)}))
        assert len([c for c in m.run_queue() if c[0] == "sweep"]) == 1

    def test_after_an_eviction_a_read_of_an_unknown_chat_is_still_carried_out(self):
        m = Manager(max_entries=2)
        for n in range(5):
            m.send("t", "b", f"{n}@s.whatsapp.net", key(n))
        m.run_queue()
        m.clear_for_chat("0@s.whatsapp.net")                # evicted from the ledger
        assert m.run_queue() == [("remove", "0@s.whatsapp.net")]

    def test_a_failing_request_does_not_stop_the_worker(self):
        m, shown = Manager(), []
        m._setup_toaster = lambda: None
        m._coalesce_pending = lambda item: (item, 0)
        m._dispatch = lambda *a, **k: shown.append(a)

        def boom(jid):
            raise OSError("platform down")

        m._remove_toast_for_chat = boom
        m.send("A", "hi", A, key(1))
        m.clear_for_chat(A, force=True)
        m.send("B", "yo", B, key(2))
        m._queue.put(None)
        NotificationManager._worker_loop(m)
        assert [a[2] for a in shown] == [B]


class TestOpenButUnfocusedChat:
    def _open_chat_toast(self):
        m = Manager()
        m.main_window = SimpleNamespace(get_chat=lambda jid: {"unreadCount": 0})
        m.send("A", "hi", A, key(1))
        return m

    def test_a_count_of_zero_event_keeps_it(self):
        m = self._open_chat_toast()
        m.clear_for_chat(A, only_tracked=True)
        assert m._ledger.is_active(A) and m._queue.qsize() == 1      # only the toast itself

    def test_the_sweep_leaves_it(self):
        m = self._open_chat_toast()
        m.run_queue()
        sweep_system_notifications(window({A: unread(0), B: unread(0)}, m))
        assert m.run_queue() == [("sweep", frozenset({B}), False)]

    def test_a_count_of_zero_event_removes_a_tracked_one(self):
        m = Manager()
        m.send("A", "hi", A, key(1))
        m.clear_for_chat(A, only_tracked=True)
        assert A in m.removed()


class TestEvictedChats:
    def test_an_evicted_chat_is_cleaned_once_and_then_costs_nothing(self):
        m = Manager(max_entries=2)
        for n in range(5):
            m.send("t", "b", f"{n}@s.whatsapp.net", key(n))
        m.run_queue()
        m.clear_for_chat("0@s.whatsapp.net")
        assert m.run_queue() == [("remove", "0@s.whatsapp.net")]
        m.clear_for_chat("0@s.whatsapp.net")                       # known as handled: nothing queued
        assert m._queue.empty()

    def test_a_chat_that_was_never_evicted_is_not_cleaned_by_a_zero_event(self):
        m = Manager(max_entries=2)
        for n in range(5):
            m.send("t", "b", f"{n}@s.whatsapp.net", key(n))
        m.run_queue()
        m.clear_for_chat("99@s.whatsapp.net")
        assert m._queue.empty()

    def test_a_sweep_covers_the_evicted_chats_it_saw_read(self):
        m = Manager(max_entries=2)
        for n in range(5):
            m.send("t", "b", f"{n}@s.whatsapp.net", key(n))
        m.run_queue()
        chats = {f"{n}@s.whatsapp.net": unread(0) for n in range(5)}
        sweep_system_notifications(window(chats, m))
        m.run_queue()
        m.clear_for_chat("0@s.whatsapp.net")
        assert m._queue.empty()


class TestARemoteReadOfAnOpenChat:
    def test_a_confirmed_read_elsewhere_removes_an_untracked_toast(self):
        m = Manager()
        m.main_window = SimpleNamespace(get_chat=lambda jid: {"unreadCount": 0})
        m.send("A", "hi", A, key(1))
        m.clear_for_chat(A, only_tracked=False)          # chat_events passes this for a confirmed remote read
        assert m._queue.qsize() == 2 and not m._ledger.is_active(A)

    def test_the_event_handler_asks_for_the_right_mode(self):
        from tests.god_modules import main_window_method_source
        source = main_window_method_source("on_chat_unread_update")
        assert source.count("only_tracked=not _remote_read") == 2


class TestLateCallbacks:
    def test_a_click_after_the_app_is_gone_does_not_raise(self):
        from core.notification_manager import _after_shutdown_safe

        def handler(event):
            raise RuntimeError("no wx application")

        _after_shutdown_safe(handler)(object())

    def test_a_click_still_reaches_the_handler(self):
        from core.notification_manager import _after_shutdown_safe
        seen = []
        _after_shutdown_safe(seen.append)("event")
        assert seen == ["event"]


def test_an_empty_chat_dictionary_does_not_count_as_nothing_unread():
    m = Manager()
    sweep_system_notifications(window({}, m))
    assert m.run_queue() == [("sweep", frozenset(), False)]


# ── a chat that moves to another key, and the banner before the next toast ────

LID = "999@lid"


class _Renamable(RealWindowsSide):
    _chat_key = NotificationManager._chat_key


def _made_under_lid(area):
    manager = _Renamable(area)
    manager.send("t", "b", LID, {"id": "M1"})
    show(manager, area, LID)
    manager.run_queue()
    return manager


class TestAChatMovedFromLidToPhone:
    def test_an_unread_notification_is_not_retired_as_a_deleted_chat(self):
        area = _Area()
        m = _made_under_lid(area)
        m.chat_renamed(LID, A)
        assert m.retire_stale({A: unread(1)}) == 0
        m.run_queue()
        assert len(area.items) == 1 and m._ledger.is_active(A)

    def test_a_chat_that_moves_back_keeps_its_notification(self):
        area = _Area()
        m = _made_under_lid(area)
        m.chat_renamed(LID, A)
        m.chat_renamed(A, LID)
        assert m.retire_stale({LID: unread(1)}) == 0
        assert m._ledger.is_active(LID)

    def test_reading_the_phone_chat_removes_the_toast_made_under_the_lid(self):
        area = _Area()
        m = _made_under_lid(area)
        m.chat_renamed(LID, A)
        m.clear_for_chat(A)
        m.run_queue()
        assert area.items == {}

    def test_merged_into_a_chat_counting_zero_only_an_explicit_read_removes_it(self):
        area = _Area()
        m = _made_under_lid(area)
        m.chat_renamed(LID, A, merged=True)
        assert m.retire_stale({A: unread(0)}) == 0


class _Toaster:
    def __init__(self, area):
        self.toastNotifier = area
        self.shown = []

    def show_toast(self, toast):
        self.shown.append(toast)


class _Banner(_Renamable):
    _hide_active_banners = NotificationManager._hide_active_banners


def _banner_over_history(area, chat=A):
    m = _Banner(area)
    m._toaster = _Toaster(area)
    m.send("t", "b", chat, {"id": "M1"})
    show(m, area, B)                                  # an older toast, no banner
    show(m, area, chat)
    toast = SimpleNamespace(tag=m._toast_tag(chat), suppress_popup=False)
    m._banner = (chat, toast)
    return m, toast


class TestTheBannerBeforeTheNextToast:
    def test_only_the_last_banner_is_hidden_and_it_stays_in_the_area(self):
        area = _Area()
        m, toast = _banner_over_history(area)
        m._hide_active_banners(m._toast_tag(C))
        assert [item.tag for item in area.hidden] == [toast.tag]
        assert m._toaster.shown == [toast] and toast.suppress_popup

    def test_the_same_chat_is_not_shown_again(self):
        area = _Area()
        m, toast = _banner_over_history(area)
        m._hide_active_banners(toast.tag)
        assert m._toaster.shown == []

    def test_a_chat_read_meanwhile_is_not_brought_back(self):
        area = _Area()
        m, _toast = _banner_over_history(area)
        m.clear_for_chat(A)
        m._hide_active_banners(m._toast_tag(C))
        assert m._toaster.shown == []
