"""Opening a contact's status tells WhatsApp it was seen (core/status_seen.py),
so the phone stops showing it as unread. The panel's own send runs on a plain
stub; no window is opened."""

from types import SimpleNamespace
from unittest.mock import Mock

from core import status_seen
from status_panel import StatusPanel

CONNECTION = ("http://localhost", 6300, "token")


def _reply(code=200, body=None):
    return SimpleNamespace(status_code=code, json=lambda: body if body is not None else {"status": "success"})


def test_one_post_to_the_seen_route_with_the_poster(monkeypatch):
    post = Mock(return_value=_reply())
    monkeypatch.setattr(status_seen, "api_post", post)
    assert status_seen.mark_status_seen(CONNECTION, "3EB0ABC", "5511@c.us") is True
    assert post.call_args.args[0] == "http://localhost:6300/api/token/status/3EB0ABC/seen"
    assert post.call_args.kwargs["json"] == {"author": "5511@c.us"}


def test_a_serialized_id_is_sent_as_its_id(monkeypatch):
    post = Mock(return_value=_reply())
    monkeypatch.setattr(status_seen, "api_post", post)
    status_seen.mark_status_seen(CONNECTION, "false_status@broadcast_3EB0ABC_5511@c.us", None)
    assert post.call_args.args[0].endswith("/status/3EB0ABC/seen")


def test_a_failure_is_false_and_never_raises(monkeypatch):
    monkeypatch.setattr(status_seen, "api_post", Mock(return_value=_reply(404, {"status": "error"})))
    assert status_seen.mark_status_seen(CONNECTION, "S1", "a@c.us") is False
    monkeypatch.setattr(status_seen, "api_post", Mock(side_effect=OSError("down")))
    assert status_seen.mark_status_seen(CONNECTION, "S1", "a@c.us") is False
    assert status_seen.mark_status_seen(CONNECTION, "", "a@c.us") is False


def test_the_panel_sends_the_seen_receipt_in_the_background(monkeypatch):
    import status_tab.status_viewer as viewer
    started = []

    class FakeThread:
        def __init__(self, target, args, daemon, name):
            started.append((target, args))

        def start(self):
            pass

    monkeypatch.setattr(viewer.threading, "Thread", FakeThread)
    stub = SimpleNamespace(
        main_window=SimpleNamespace(wpp_server="http://localhost", wpp_port=6300, token="t"),
        _current_status_entry={"jid": "5511@c.us"})
    StatusPanel._send_status_seen(stub, "S1")
    assert started == [(viewer.mark_status_seen,
                        (("http://localhost", 6300, "t"), "S1", "5511@c.us"))]
