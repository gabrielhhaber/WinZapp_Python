"""A taken local API port is said to the user (spoken and in a box), once.

WinZapp used to start offline (the Neonize bridge could not bind) or on another
port than the one chosen in Settings > Advanced (WPPConnect swapped a taken
fixed port for an automatic one), with the reason only in the log. No window is
opened here: wx.CallAfter runs the call at once and wx.MessageBox is recorded.
"""

import inspect

import pytest
import wx

from main_window import neonize_bridge, port_notice as notice_module
from main_window.neonize_bridge import NeonizeBridgeMixin
from main_window.port_notice import port_notice
from main_window.wpp_server import WppServerMixin


class _I18n:
    def t(self, key):
        return {
            "port_notice_title": "Port in use",
            "neonize_port_busy_message": "busy {port}",
            "neonize_port_other_message": "other {port} {running}",
            "wpp_fixed_port_busy_message": "fixed {port}",
        }[key]


class _Window:
    def __init__(self):
        self.i18n = _I18n()
        self.spoken = []

    def output(self, text, interrupt=False):
        self.spoken.append((text, interrupt))


@pytest.fixture(autouse=True)
def _boxes(monkeypatch):
    shown = []
    monkeypatch.setattr(wx, "CallAfter", lambda fn, *a, **k: fn(*a, **k))
    monkeypatch.setattr(wx, "MessageBox", lambda *a, **k: shown.append(a) or 0)
    return shown


def test_it_is_spoken_and_shown_in_a_box(_boxes):
    window = _Window()
    assert port_notice(window, "neonize_port_busy_message", port=6300) is True
    assert window.spoken == [("busy 6300", True)]
    assert _boxes[0][0] == "busy 6300" and _boxes[0][1] == "Port in use"


def test_the_box_is_a_warning(_boxes, monkeypatch):
    kwargs = []
    monkeypatch.setattr(wx, "MessageBox", lambda *a, **k: kwargs.append(a) or 0)
    port_notice(_Window(), "wpp_fixed_port_busy_message", port=7000)
    assert kwargs[0][2] == (wx.OK | wx.ICON_WARNING)


def test_the_same_notice_is_said_once(_boxes):
    window = _Window()
    assert port_notice(window, "wpp_fixed_port_busy_message", port=7000) is True
    assert port_notice(window, "wpp_fixed_port_busy_message", port=7000) is False
    assert len(_boxes) == 1


def test_another_port_is_a_new_notice(_boxes):
    window = _Window()
    port_notice(window, "wpp_fixed_port_busy_message", port=7000)
    assert port_notice(window, "wpp_fixed_port_busy_message", port=7001) is True
    assert len(_boxes) == 2


def test_a_window_with_no_speech_still_gets_the_box(_boxes):
    window = _Window()
    window.output = None
    port_notice(window, "neonize_port_busy_message", port=6300)
    assert len(_boxes) == 1


class _Bridge:
    def __init__(self, failure="", port=7100, running=6300):
        self.failure, self.port, self.running_port = failure, port, running


class _Main(NeonizeBridgeMixin):
    def __init__(self):
        self.i18n = _I18n()
        self.output = lambda text, interrupt=False: None


def test_a_busy_port_is_reported_by_the_bridge_start(_boxes):
    from core import neonize_bridge_process as process
    assert _Main()._warn_bridge_port_problem(_Bridge(process.FAIL_PORT_BUSY)) is True
    assert _boxes[0][0] == "busy 7100"


def test_a_bridge_on_another_port_names_both(_boxes):
    from core import neonize_bridge_process as process
    assert _Main()._warn_bridge_port_problem(_Bridge(process.FAIL_OTHER_PORT)) is True
    assert _boxes[0][0] == "other 7100 6300"


def test_any_other_failure_is_left_to_the_generic_message(_boxes):
    assert _Main()._warn_bridge_port_problem(_Bridge("")) is False
    assert _boxes == []


def test_the_failed_start_and_the_revival_both_warn():
    start = inspect.getsource(NeonizeBridgeMixin._start_neonize_bridge_if_needed)
    revive = inspect.getsource(NeonizeBridgeMixin._revive_neonize_bridge)
    assert "_warn_bridge_port_problem(self.neonize_bridge)" in start
    assert "_warn_bridge_port_problem(bridge)" in revive


def test_a_taken_fixed_port_warns_in_both_places_wpp_drops_it():
    resolve = inspect.getsource(WppServerMixin._resolve_wpp_port)
    again = inspect.getsource(WppServerMixin._ensure_wpp_port_still_free)
    assert 'wpp_fixed_port_busy_message' in resolve
    assert 'wpp_fixed_port_busy_message' in again


def test_the_neonize_port_follows_the_fixed_port_setting():
    resolve = inspect.getsource(WppServerMixin._resolve_wpp_port)
    assert "connection_engine.neonize_port(self.settings))" in resolve
    from main_window.settings import SettingsMixin
    assert "engines.neonize_port(self.settings)" in inspect.getsource(
        SettingsMixin._apply_engine_choice)
