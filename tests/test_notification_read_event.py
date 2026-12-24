"""A read on the phone, through the real on_chat_unread_update handler, with the
chat open in WinZapp but WinZapp without focus; the platform is a fake adapter
that only records (tests/test_notification_lifecycle.Manager)."""

from types import SimpleNamespace

from core.notification_manager import _ClearRequest
from main import MainWindow
from tests.test_notification_lifecycle import Manager

JID = "5511900000001@s.whatsapp.net"


class _Window:
    on_chat_unread_update = MainWindow.on_chat_unread_update
    _normalize_jid = staticmethod(MainWindow._normalize_jid)
    _note_server_unread = MainWindow._note_server_unread
    _pop_server_unread = MainWindow._pop_server_unread
    _remote_read_confirmed = staticmethod(MainWindow._remote_read_confirmed)
    _resolve_chat_for_event = MainWindow._resolve_chat_for_event
    _persist_locally_read_at = MainWindow._persist_locally_read_at
    _unread_anchored_to_local_read = MainWindow._unread_anchored_to_local_read

    def __init__(self, manager, unread=0):
        self.chats = {JID: {"remoteJid": JID, "t": 1700000000, "unreadCount": unread}}
        self._initial_sync_running = False
        self._sync_completed = True
        # the chat is open (on screen, read: anchored) while another program has focus
        self.conversations_panel = SimpleNamespace(conversation={"remoteJid": JID})
        self._locally_read_at = {}
        self._new_since_read = {}
        self._unread_read_anchors = {JID}
        self.notification_manager = manager

    def _schedule_save(self, dirty_jid=None):
        pass

    def _schedule_set_chats(self):
        pass


def _notified_open_chat():
    """A message arrived in the open chat: the app does not count it (count 0),
    so its notification is made untracked."""
    manager = Manager()
    manager.main_window = SimpleNamespace(get_chat=lambda jid: {"unreadCount": 0})
    manager.send("Danijela", "hi", JID, {"id": "m1", "fromMe": False})
    manager.run_queue()
    return manager


def test_a_read_on_the_phone_removes_the_notification_though_the_window_has_no_focus():
    manager = _notified_open_chat()
    window = _Window(manager, unread=1)
    window.on_chat_unread_update(JID, 0, previous_unread=1)       # fell from 1 to 0 elsewhere
    assert not manager._ledger.is_active(JID)
    assert ("remove", JID) in manager.run_queue()


def test_a_zero_that_carries_no_information_keeps_it():
    manager = _notified_open_chat()
    window = _Window(manager, unread=0)
    window.on_chat_unread_update(JID, 0, previous_unread=None)    # a load-time zero
    assert manager._ledger.is_active(JID)
    assert ("remove", JID) not in manager.run_queue()


def test_a_message_that_arrives_right_after_the_read_event_keeps_its_notification():
    """The read event queues the removal of the old notification; the new
    message registers after it, so the queue order is old toast, removal, new
    toast and the new one is never removed by the old decision."""
    manager = _notified_open_chat()
    manager.send("Danijela", "old", JID, {"id": "m1", "fromMe": False})    # still queued, unshown
    window = _Window(manager, unread=1)
    window.on_chat_unread_update(JID, 0, previous_unread=1)
    manager.send("Danijela", "new", JID, {"id": "m2", "fromMe": False})
    queued = list(manager._queue.queue)
    kinds = ["clear" if isinstance(item, _ClearRequest) else item[1] for item in queued]
    assert kinds == ["old", "clear", "new"]
    assert manager._ledger.is_active(JID)
    assert manager._ledger.with_message("m2", JID) and not manager._ledger.with_message("m1", JID)
