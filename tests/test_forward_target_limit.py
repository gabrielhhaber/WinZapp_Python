"""Forwarding is capped at five chats at a time, like WhatsApp.

Reported live: a user pressed Ctrl+Shift+Space ("select all") in the forward
dialog by mistake and a video went to every contact; WhatsApp blocked the
account for mass messaging. WhatsApp's own app refuses a sixth chat
(https://faq.whatsapp.com/1053543185312573); WinZapp had no limit at all.

The rules are pure (ui/conversation_panel/forward_limit.py); the dialog itself
is a closure inside a modal wx.Dialog and is pinned by source inspection, like
tests/test_forward_dialog_single_selection.py. No window is opened here.
"""

import inspect

import pytest

from ui.conversation_panel.forward_limit import (
    FORWARD_MAX_TARGETS,
    can_select_all,
    can_toggle,
    targets_within_limit,
)
from ui.conversations import ConversationsPanel


def _jids(n, start=0):
    return {f"{i}@s.whatsapp.net" for i in range(start, start + n)}


class TestTheLimit:
    def test_it_is_whatsapps_five(self):
        assert FORWARD_MAX_TARGETS == 5


class TestToggle:
    def test_selecting_is_allowed_while_there_is_room(self):
        assert can_toggle(_jids(4), "new@s.whatsapp.net")

    def test_the_sixth_chat_is_refused(self):
        assert not can_toggle(_jids(5), "new@s.whatsapp.net")

    def test_deselecting_is_allowed_at_the_limit(self):
        selected = _jids(5)
        assert can_toggle(selected, next(iter(selected)))

    def test_selecting_works_again_after_one_is_deselected(self):
        selected = _jids(5)
        selected.discard(next(iter(selected)))
        assert can_toggle(selected, "new@s.whatsapp.net")


class TestSelectAll:
    def test_five_rows_fit(self):
        assert can_select_all(set(), _jids(5))

    def test_six_rows_select_nothing(self):
        assert not can_select_all(set(), _jids(6))

    def test_rows_already_selected_do_not_count_twice(self):
        assert can_select_all(_jids(3), _jids(5))

    def test_a_range_on_top_of_a_selection_that_overflows_is_refused(self):
        assert not can_select_all(_jids(3), _jids(3, start=10))

    def test_rows_without_a_jid_are_ignored(self):
        assert can_select_all(set(), list(_jids(5)) + ["", None])

    def test_a_generator_is_accepted(self):
        assert can_select_all(set(), (j for j in _jids(5)))


class TestTargetsWithinLimit:
    def test_five_targets_go(self):
        assert targets_within_limit([(j, "x") for j in _jids(5)])

    def test_six_targets_do_not(self):
        assert not targets_within_limit([(j, "x") for j in _jids(6)])

    def test_a_zip_is_accepted(self):
        assert targets_within_limit(zip(_jids(2), ["a", "b"]))

    def test_the_same_chat_twice_counts_once(self):
        targets = [(j, "x") for j in _jids(5)] + [(next(iter(_jids(1))), "again")]
        assert targets_within_limit(targets)


class TestForwardBatchRefusesAWideSend:
    """_forward_batch is the lock nothing can bypass: more than five targets
    sends nothing at all, not even to the first five."""

    class _MW:
        def __init__(self):
            self.spoken = []
            self.error_sound = type("S", (), {"play": lambda self_: None})()
            self.i18n = type("I", (), {
                "t": lambda self_, key: "limit {count}" if key == "forward_limit_reached" else key,
            })()

        def output(self, text, interrupt=False):
            self.spoken.append(text)

    class _Stub:
        _forward_batch = ConversationsPanel._forward_batch
        _forward_each = ConversationsPanel._forward_each
        _FORWARD_GAP_SECONDS = 0
        _FORWARD_SLOW_SECONDS = 60

        def __init__(self, mw):
            self.main_window = mw
            self.conversation = {"remoteJid": "src@g.us"}
            self.sent = []

        def _forward_message_to_targets(self, *args, **kwargs):
            self.sent.append((args, kwargs))
            return []

    @pytest.fixture(autouse=True)
    def _sync_call_after(self, monkeypatch):
        import wx
        monkeypatch.setattr(wx, "CallAfter", lambda fn, *a, **k: fn(*a, **k))

    def _msg(self):
        return {"key": {"id": "ABC", "remoteJid": "src@g.us"}, "message": {}}

    def test_six_targets_send_nothing(self):
        stub = self._Stub(self._MW())
        stub._forward_batch([self._msg()], [(j, "n") for j in _jids(6)], False)
        assert stub.sent == []
        assert stub.main_window.spoken == ["limit 5"]

    def test_five_targets_still_go(self):
        stub = self._Stub(self._MW())
        stub._forward_batch([self._msg()], [(j, "n") for j in _jids(5)], False)
        assert len(stub.sent) == 1


class TestTheDialogUsesTheLimit:
    """The picker is a closure in a modal dialog; pin that every way of
    selecting goes through the limit and that a refusal is an alert."""

    @staticmethod
    def _src():
        return inspect.getsource(ConversationsPanel._on_menu_forward)

    def test_single_toggle_checks_the_limit(self):
        assert "can_toggle(selected_jids, jid)" in self._src()

    def test_shift_down_checks_the_limit_before_moving(self):
        src = self._src()
        assert src.index("can_toggle(selected_jids, jid)") < src.index("lst.SetSelection(target)")

    def test_ranges_and_select_all_check_the_limit(self):
        assert self._src().count("can_select_all(") == 2

    def test_a_refusal_is_a_dialog_not_just_speech(self):
        src = self._src()
        assert "wx.MessageBox(" in src
        assert "forward_limit_reached" in src

    def test_the_result_is_checked_again_before_sending(self):
        assert "targets_within_limit(" in self._src()
