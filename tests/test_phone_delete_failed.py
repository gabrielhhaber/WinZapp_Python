"""Issue #1185: "Delete for me" removes the row before WhatsApp answers, so a
request that failed left the message on the phone and nobody was told."""

import threading
from types import SimpleNamespace

import pytest
import wx

from core.phone_delete import has_phone_copy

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


def _panel(*, accepted):
    from tests.delete_flow_stub import FlowPanel
    panel = FlowPanel(JID, messages=[_msg()], accept_local=accepted)
    panel.main_window.i18n = SimpleNamespace(
        t=lambda key: key + " {count}" if key.endswith("bulk_failed") else key)
    return panel


def _delete(panel, monkeypatch, message):
    from tests.delete_flow_stub import run_delete
    panel._sorted_messages = [message]
    # Not mine, in a private chat: only "for me" exists, as in the original report.
    message["key"]["fromMe"] = False
    run_delete(panel, monkeypatch, lambda: panel._on_menu_delete_message(0))


def test_a_failed_delete_is_spoken_and_the_row_still_goes(monkeypatch):
    panel = _panel(accepted=False)
    _delete(panel, monkeypatch, _msg())
    assert panel.removed == [{"3EB0AA"}]
    assert panel.main_window.spoken == ["delete_for_me_failed"]


def test_an_accepted_single_delete_says_nothing(monkeypatch):
    panel = _panel(accepted=True)
    _delete(panel, monkeypatch, _msg())
    assert panel.removed == [{"3EB0AA"}]
    assert panel.main_window.spoken == []


def test_a_group_notice_is_not_reported_as_failed(monkeypatch):
    panel = _panel(accepted=False)
    _delete(panel, monkeypatch, _msg(messageType="groupNotification"))
    assert "delete_for_me_failed" not in panel.main_window.spoken


@pytest.mark.parametrize("sent, refused, unknown, failed_for_me, spoken, box", [
    (0, 0, 0, 0, ["success_delete"], []),
    (0, 0, 0, 1, ["delete_for_me_failed"], []),
    (0, 0, 0, 3, ["delete_for_me_bulk_failed 3"], []),
    (1, 0, 0, 0, ["delete_request_sent"], []),
    (3, 0, 0, 0, ["delete_requests_sent 3"], []),
    (0, 1, 0, 0, [], ["delete_for_everyone_failed"]),
    (0, 0, 1, 0, ["delete_request_unknown"], []),
    (0, 2, 0, 0, [], ["delete_everyone_summary 0 2 0"]),
    (0, 2, 0, 3, ["delete_for_me_bulk_failed 3"], ["delete_everyone_summary 0 2 0"]),
    (3, 2, 1, 0, [], ["delete_everyone_summary 3 2 1"]),
])
def test_the_outcome_says_what_really_happened(sent, refused, unknown, failed_for_me, spoken,
                                               box, monkeypatch):
    boxes = []
    monkeypatch.setattr(wx, "MessageBox", lambda *args: boxes.append(args[0]))
    panel = _panel(accepted=True)
    panel.main_window.i18n = SimpleNamespace(t=lambda key: (
        key + " {count}" if key.endswith(("bulk_failed", "requests_sent"))
        else key + " {sent} {refused} {unknown}" if key.endswith("summary") else key))
    panel._report_delete_outcome(sent, refused, failed_for_me, True, unknown)
    assert panel.main_window.spoken == spoken
    assert boxes == box
