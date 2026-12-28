"""Viewers of one of the account's own posted statuses, on either engine.

Both WPPConnect's own GET .../status/:id/viewers (statusViewersController.ts)
and the Neonize bridge's own route (neonize_bridge/status_viewers.py) answer
the same shape; core/status_viewers.py is the one Python call used for
either. status_tab/status_viewers.py resolves each viewer's jid to a name
(never a raw jid) and formats the row text. No window is opened: the dialog's
load/finish methods run on a plain stub, as test_status_delete.py does for
MyStatusDialog.
"""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import wx

from core import status_viewers as core_status_viewers
from status_tab import status_viewers
from status_tab.status_viewers import StatusViewersDialog, _format_viewer_rows

CONNECTION = ("http://localhost", 6300, "token")


class TestTheCall:
    def test_one_get_to_the_route(self, monkeypatch):
        get = Mock(return_value=SimpleNamespace(
            status_code=200,
            json=lambda: {"status": "success", "response": [{"jid": "5511@c.us", "t": 100}]}))
        monkeypatch.setattr(core_status_viewers, "api_get", get)
        result = core_status_viewers.get_status_viewers(CONNECTION, "3EB0ABC")
        assert result == [{"jid": "5511@c.us", "t": 100}]
        get.assert_called_once()
        assert get.call_args.args[0] == "http://localhost:6300/api/token/status/3EB0ABC/viewers"

    def test_a_serialized_key_id_is_sent_as_its_id(self, monkeypatch):
        get = Mock(return_value=SimpleNamespace(
            status_code=200, json=lambda: {"status": "success", "response": []}))
        monkeypatch.setattr(core_status_viewers, "api_get", get)
        core_status_viewers.get_status_viewers(
            CONNECTION, "true_status@broadcast_3EB0ABC")
        assert get.call_args.args[0].endswith("/status/3EB0ABC/viewers")

    @pytest.mark.parametrize("reply, code", [
        (SimpleNamespace(status_code=404, json=lambda: {"status": "error", "code": "not_found"}), "not_found"),
        (SimpleNamespace(status_code=502, json=lambda: {}), "unavailable"),
    ])
    def test_a_failure_is_its_code_and_never_retried(self, monkeypatch, reply, code):
        get = Mock(return_value=reply)
        monkeypatch.setattr(core_status_viewers, "api_get", get)
        with pytest.raises(ValueError, match=code):
            core_status_viewers.get_status_viewers(CONNECTION, "3EB0ABC")
        get.assert_called_once()

    def test_a_non_list_response_is_unavailable_never_nobody_saw_it(self, monkeypatch):
        get = Mock(return_value=SimpleNamespace(
            status_code=200, json=lambda: {"status": "success", "response": None}))
        monkeypatch.setattr(core_status_viewers, "api_get", get)
        with pytest.raises(ValueError, match="^unavailable$"):
            core_status_viewers.get_status_viewers(CONNECTION, "3EB0ABC")

    def test_a_timeout_is_unavailable(self, monkeypatch):
        monkeypatch.setattr(core_status_viewers, "api_get", Mock(side_effect=TimeoutError("private")))
        with pytest.raises(ValueError, match="^unavailable$"):
            core_status_viewers.get_status_viewers(CONNECTION, "3EB0ABC")


class TestFormattingRows:
    def _main_window(self, names=None):
        i18n = SimpleNamespace(t=lambda key: {"status_viewer_row": "{name} — {when}"}.get(key, key))
        names = names or {}
        return SimpleNamespace(
            i18n=i18n,
            _normalize_jid=lambda jid: jid.replace("@c.us", "@s.whatsapp.net"),
            _is_self_jid=lambda jid: jid == "5511900000000@s.whatsapp.net",
            # as the real one: an unknown number is formatted, an unknown @lid
            # comes back as it is
            _resolve_jid_name=lambda jid, resolve_missing: names.get(jid) or (
                jid if jid.endswith("@lid") else "+" + jid.split("@")[0]),
        )

    def test_a_known_contact_is_shown_by_name_never_the_jid(self):
        mw = self._main_window({"5511911110001@s.whatsapp.net": "Ana"})
        rows = _format_viewer_rows(mw, [{"jid": "5511911110001@c.us", "t": 0}])
        assert rows == ["Ana"]
        assert "5511911110001" not in rows[0]

    def test_an_unknown_contact_falls_back_to_a_formatted_number(self):
        mw = self._main_window({})
        rows = _format_viewer_rows(mw, [{"jid": "5511911110001@c.us", "t": 0}])
        assert rows == ["+5511911110001"]

    def test_a_lid_with_no_known_number_is_never_read_as_digits(self):
        rows = _format_viewer_rows(self._main_window(), [{"jid": "123456789012345@lid", "t": 0}])
        assert rows == ["unnamed_participant"]

    def test_oldest_first_each_person_once_and_never_this_account(self):
        mw = self._main_window({"1@s.whatsapp.net": "Ana", "2@s.whatsapp.net": "Bia", "3@s.whatsapp.net": "Caio"})
        mw._lid_to_phone = {"77@lid": "1@s.whatsapp.net"}
        rows = _format_viewer_rows(mw, [
            {"jid": "3@c.us", "t": 0}, {"jid": "2@c.us", "t": 1700000200}, {"jid": "77@lid", "t": 1700000300},
            {"jid": "1@c.us", "t": 1700000100}, {"jid": "5511900000000@c.us", "t": 1700000050}])
        assert [row.split(" — ")[0] for row in rows] == ["Ana", "Bia", "Caio"]

    def test_a_lid_viewer_is_bridged_to_the_phone_before_the_name_lookup(self):
        mw = self._main_window({"5511911110001@s.whatsapp.net": "Ana"})
        mw._lid_to_phone = {"123456789012345@lid": "5511911110001@s.whatsapp.net"}
        rows = _format_viewer_rows(mw, [{"jid": "123456789012345@lid", "t": 0}])
        assert rows == ["Ana"]

    def test_entries_with_no_jid_are_skipped(self):
        mw = self._main_window({"5511@s.whatsapp.net": "Ana"})
        rows = _format_viewer_rows(mw, [{"jid": ""}, {"jid": "5511@c.us", "t": 0}, None])
        assert rows == ["Ana"]


class _Dialog:
    def __init__(self, status_id="3EB0ABC"):
        self._status_id = status_id
        self._is_closed = False
        self._mw = SimpleNamespace(
            i18n=SimpleNamespace(t=lambda key: key),
            wpp_server="http://localhost", wpp_port=6300, token="token",
            _normalize_jid=lambda jid: jid,
            _is_self_jid=lambda jid: False,
            _resolve_jid_name=lambda jid, resolve_missing: "Ana",
        )
        self._list = Mock()
        self._list.GetItemCount.return_value = 0

    _load_viewers = StatusViewersDialog._load_viewers
    _finish_load = StatusViewersDialog._finish_load

    def __bool__(self):
        return True


@pytest.fixture
def run_inline(monkeypatch):
    class _Thread:
        def __init__(self, target, daemon=True, name=None):
            self._target = target

        def start(self):
            self._target()

    monkeypatch.setattr(status_viewers.threading, "Thread", _Thread)
    monkeypatch.setattr(wx, "CallAfter", lambda fn, *args: fn(*args))


class TestTheDialog:
    def test_the_list_is_rebuilt_from_what_the_call_answers(self, monkeypatch, run_inline):
        monkeypatch.setattr(status_viewers, "get_status_viewers",
                            Mock(return_value=[{"jid": "5511@c.us", "t": 0}]))
        dialog = _Dialog()
        dialog._load_viewers()
        appended = [call.args[0][0] for call in dialog._list.Append.call_args_list]
        assert appended[-1] == "Ana"

    def test_no_viewers_shows_the_empty_state(self, monkeypatch, run_inline):
        monkeypatch.setattr(status_viewers, "get_status_viewers", Mock(return_value=[]))
        dialog = _Dialog()
        dialog._load_viewers()
        appended = [call.args[0][0] for call in dialog._list.Append.call_args_list]
        assert appended[-1] == "status_no_viewers"

    def test_a_failure_is_logged_and_shown_as_unavailable(self, monkeypatch, run_inline, caplog):
        monkeypatch.setattr(status_viewers, "get_status_viewers",
                            Mock(side_effect=ValueError("unavailable")))
        dialog = _Dialog()
        dialog._load_viewers()
        appended = [call.args[0][0] for call in dialog._list.Append.call_args_list]
        assert appended[-1] == "status_viewers_unavailable"
        assert caplog.messages == ["[status] viewers_failed code=unavailable"]

    def test_a_closed_dialog_does_not_touch_the_list(self, run_inline):
        dialog = _Dialog()
        dialog._is_closed = True
        dialog._finish_load([{"jid": "5511@c.us", "t": 0}], None)
        dialog._list.Append.assert_not_called()
