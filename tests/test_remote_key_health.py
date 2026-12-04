from types import SimpleNamespace as N
from unittest.mock import MagicMock

from core import remote_key_health


def test_announce_speaks_the_translated_notice():
    mw = N(speak_output=MagicMock(), i18n=N(t=lambda key: f"<{key}>"))
    remote_key_health.announce(mw)
    mw.speak_output.output.assert_called_once_with("<key_store_health_warning>")


def test_announce_is_silent_while_closing():
    mw = N(_shutting_down=True, speak_output=MagicMock(), i18n=N(t=lambda k: k))
    remote_key_health.announce(mw)
    mw.speak_output.output.assert_not_called()


def test_other_sessions_notice_is_ignored(monkeypatch):
    calls = []
    monkeypatch.setattr(remote_key_health.wx, "CallAfter", lambda *a: calls.append(a))
    client = N(_belongs_to_this_session=lambda d: False, main_window=object())
    remote_key_health.on_key_store_health(client, {"counts": {"mac": 8}})
    assert calls == []
    client = N(_belongs_to_this_session=lambda d: True, main_window="mw")
    remote_key_health.on_key_store_health(client, {"counts": {"mac": 8}})
    assert calls == [(remote_key_health.announce, "mw")]
    remote_key_health.on_key_store_health(client, "junk")
    assert len(calls) == 1
