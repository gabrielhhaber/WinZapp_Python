"""Issue #1185: "Delete for me" removes the row before WhatsApp answers, so a
request that failed left the message on the phone and nobody was told."""

import threading
from types import SimpleNamespace

import pytest
import wx

from core.phone_delete import has_phone_copy
from ui.conversations import ConversationsPanel

JID = "5511999999999@s.whatsapp.net"


def _msg(message_id="3EB0AA", **extra):
    return {"key": {"id": message_id, "remoteJid": JID, "fromMe": True},
            "messageType": "conversation", **extra}


@pytest.mark.parametrize("message, expected", [
    (_msg(), True),
    (_msg(_send_unconfirmed=False), True),
    (_msg(messageType="groupNotification"), False),
    (_msg(messageType="call_log"), True),
    (_msg(messageType="callLogMessage"), True),
    (_msg(_send_failed=True), False),
    (_msg(_imported_local=True), False),
    (_msg("0b0f1c52-7f5e-4a43-9d0f-0a1b2c3d4e5f"), False),
    (_msg(""), False),
    (None, False),
])
def test_only_a_real_whatsapp_message_has_a_phone_copy(message, expected):
    assert has_phone_copy(message) is expected


class _Panel:
    _delete_message_for_me_only = ConversationsPanel._delete_message_for_me_only
    _announce_phone_delete_failed = ConversationsPanel._announce_phone_delete_failed
    _on_bulk_delete_for_everyone_done = ConversationsPanel._on_bulk_delete_for_everyone_done
    _delete_target_jid = ConversationsPanel._delete_target_jid

    def __init__(self, accepted):
        self.spoken, self.removed = [], []
        self.conversation = {"remoteJid": JID}
        self.main_window = SimpleNamespace(
            i18n=SimpleNamespace(
                t=lambda key: key + " {count}" if key.endswith("bulk_failed") else key),
            _is_self_jid=lambda jid: False,
            delete_message_for_me=lambda jid, key, delete_media=True: accepted,
            output=lambda text, interrupt=False: self.spoken.append(text))

    def remove_messages_by_id(self, ids, focus_previous=False):
        self.removed.append(ids)


@pytest.fixture(autouse=True)
def _call_after_runs_now(monkeypatch):
    monkeypatch.setattr(wx, "CallAfter", lambda fn, *args: fn(*args))


def _delete(panel, message):
    before = set(threading.enumerate())
    panel._delete_message_for_me_only(message, message["key"]["id"], 0)
    for thread in set(threading.enumerate()) - before:
        thread.join(timeout=2)


def test_a_failed_delete_is_spoken_and_the_row_still_goes():
    panel = _Panel(accepted=False)
    _delete(panel, _msg())
    assert panel.removed == [{"3EB0AA"}]
    assert panel.spoken == ["delete_for_me_failed"]


def test_an_accepted_delete_says_nothing():
    panel = _Panel(accepted=True)
    _delete(panel, _msg())
    assert panel.removed == [{"3EB0AA"}]
    assert panel.spoken == []


def test_a_group_notice_is_not_reported():
    panel = _Panel(accepted=False)
    _delete(panel, _msg(messageType="groupNotification"))
    assert panel.spoken == []


def test_the_batch_does_not_claim_success_for_what_stayed_on_the_phone(monkeypatch):
    boxes = []
    monkeypatch.setattr(wx, "MessageBox", lambda *args: boxes.append(args[0]))
    for failed, failed_for_me, spoken, box in (
            (0, 0, ["success_delete"], []),
            (0, 1, ["delete_for_me_failed"], []),
            (0, 3, ["delete_for_me_bulk_failed 3"], []),
            (2, 0, [], ["delete_for_everyone_bulk_failed 2"]),
            (2, 3, ["delete_for_me_bulk_failed 3"], ["delete_for_everyone_bulk_failed 2"])):
        panel = _Panel(accepted=True)
        boxes.clear()
        panel._on_bulk_delete_for_everyone_done(failed, failed_for_me)
        assert (panel.spoken, boxes) == (spoken, box)
