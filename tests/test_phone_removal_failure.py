"""A chat deleted or cleared here that the phone did not accept is said aloud
(core/phone_removal_failure.py); only the log knew before."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from core.phone_removal_failure import QUIET_SECONDS, announce_phone_removal_failed
from main import MainWindow
from main_window import chat_actions


def _window():
    return SimpleNamespace(
        i18n=SimpleNamespace(t=lambda key: key), output=Mock(), token="t",
        wpp_server="http://x", wpp_port=1, delete_chat_local=lambda jid: None,
        clear_chat_messages_local=lambda jid, keep_starred: 1, _uses_neonize=lambda: True)


def test_many_failures_at_once_are_said_once():
    window = _window()
    for now in (100, 101, 100 + QUIET_SECONDS - 1):
        announce_phone_removal_failed(window, now)
    window.output.assert_called_once_with("phone_removal_failed", interrupt=False)
    announce_phone_removal_failed(window, 100 + QUIET_SECONDS)
    assert window.output.call_count == 2


@pytest.mark.parametrize("action", ["delete_chat", "clear_chat"])
@pytest.mark.parametrize("answer, said", [
    (SimpleNamespace(ok=True), 0),
    (SimpleNamespace(ok=False, status_code=500, text=""), 1),
    (ConnectionError("down"), 1),
])
def test_a_failed_request_is_said(monkeypatch, action, answer, said):
    class _Now:
        def __init__(self, target, **_):
            self.start = target

    post = Mock(side_effect=[answer])
    monkeypatch.setattr(chat_actions, "api_post", post)
    monkeypatch.setattr(chat_actions, "threading", SimpleNamespace(Thread=_Now))
    monkeypatch.setattr(chat_actions, "wx", SimpleNamespace(CallAfter=lambda fn, *a: fn(*a)))
    window = _window()
    getattr(MainWindow, action)(window, "1@s.whatsapp.net")
    assert post.call_count == 1 and window.output.call_count == said
