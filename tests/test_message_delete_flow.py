"""The common delete flow, end to end without a window.

The dialog is answered by the test, the bridge is a recorder, and the panel is
the real one: what is checked is which dialog is built, which request leaves,
what stays in the list and what the user is told, for every way of starting a
delete.
"""

import itertools

import pytest

from core.revoke_outcome import RevokeOutcome

from tests.delete_flow_stub import CHAT, GROUP, SELF_JID, FlowPanel, message, run_delete
from ui.conversation_panel.delete_dialog import DeleteDecision

@pytest.fixture(autouse=True)
def _no_request_thread_outlives_its_test(monkeypatch):
    """A request thread reports through wx.CallAfter; it must be done while
    the test's patches are still in place."""
    import threading
    yield
    for thread in threading.enumerate():
        if thread.name == "delete_flow-requests":
            thread.join(5)


EVERYONE = DeleteDecision(True, True, True)
ME = DeleteDecision(True, False, True)

REVOKED = {"messageType": "protocolMessage",
           "message": {"protocolMessage": {"type": 3, "key": "x"}}}


def _case(kind, mine, admin, age):
    """(panel, message) for one cell of the matrix."""
    jid = {"private": CHAT, "group": GROUP, "self": SELF_JID}[kind]
    m = message("m1", mine=mine, jid=jid, age_seconds=age)
    return FlowPanel(jid, messages=[m], self_chat=kind == "self", admin=admin), m


class TestWhatTheDialogOffersEverywhere:
    @pytest.mark.parametrize("kind, mine, admin, age, offered", [
        ("private", True, False, 60, True),
        ("private", True, False, 5 * 365 * 86400, True),
        ("private", False, True, 60, False),
        ("group", True, False, 60, True),
        ("group", True, False, 5 * 365 * 86400, True),
        ("group", False, False, 60, False),
        ("group", False, True, 60, True),
        ("group", False, True, 5 * 365 * 86400, True),
        ("self", True, False, 60, False),
        ("self", False, False, 60, False),
    ])
    def test_one_message(self, monkeypatch, kind, mine, admin, age, offered):
        panel, _ = _case(kind, mine, admin, age)
        _, shown = run_delete(panel, monkeypatch, lambda: panel._on_menu_delete_message(0),
                              answer=ME)
        assert shown[0].can_choose_scope is offered

    @pytest.mark.parametrize("starter", ["menu", "keyboard", "selection"])
    def test_every_way_of_starting_a_delete_asks_the_same_question(self, monkeypatch, starter):
        m = message("m1", mine=True)
        panel = FlowPanel(CHAT, messages=[m])
        panel.selected_messages = {"m1"}
        panel._bulk_shortcuts_enabled = lambda: True
        panel.messages_list = type("L", (), {"GetFirstSelected": lambda self: 0})()
        panel._on_accel_delete_message = (
            __import__("ui.conversations", fromlist=["ConversationsPanel"])
            .ConversationsPanel._on_accel_delete_message.__get__(panel))
        starts = {
            "menu": lambda: panel._on_menu_delete_message(0),
            "keyboard": lambda: (panel.selected_messages.clear(),
                                 panel._on_accel_delete_message(None)),
            "selection": lambda: panel._on_mass_delete_messages(None),
        }
        _, shown = run_delete(panel, monkeypatch, starts[starter], answer=ME)
        assert len(shown) == 1 and shown[0].can_choose_scope and shown[0].count == 1

    def test_a_mass_selection_shows_one_dialog_not_one_per_message(self, monkeypatch):
        msgs = [message(f"m{i}") for i in range(8)]
        panel = FlowPanel(CHAT, messages=msgs)
        panel.selected_messages = {m["key"]["id"] for m in msgs}
        _, shown = run_delete(panel, monkeypatch,
                              lambda: panel._on_mass_delete_messages(None), answer=EVERYONE)
        assert len(shown) == 1 and shown[0].count == 8
        assert len(panel.main_window.everyone) == 8


class TestWhatLeaves:
    def test_everyone_sends_a_revoke_and_keeps_the_row(self, monkeypatch):
        panel, m = _case("private", True, False, 60)
        run_delete(panel, monkeypatch, lambda: panel._on_menu_delete_message(0), answer=EVERYONE)
        assert [i for _, i, _ in panel.main_window.everyone] == ["m1"]
        assert panel.main_window.local == [] and panel.removed == []
        assert m["messageType"] == "conversation" and m["_delete_requested"] == "sent"

    def test_for_me_sends_a_local_delete_and_removes_the_row(self, monkeypatch):
        panel, _ = _case("private", True, False, 60)
        run_delete(panel, monkeypatch, lambda: panel._on_menu_delete_message(0), answer=ME)
        assert panel.main_window.everyone == []
        assert [i for _, i, _ in panel.main_window.local] == ["m1"]
        assert panel.removed == [{"m1"}]

    def test_what_is_left_of_a_taken_back_message_is_never_taken_back_again(self, monkeypatch):
        left = message("m1", mine=True, **REVOKED)
        panel = FlowPanel(CHAT, messages=[left])
        _, shown = run_delete(panel, monkeypatch, lambda: panel._on_menu_delete_message(0),
                              answer=EVERYONE)
        assert not shown[0].can_choose_scope
        assert panel.main_window.everyone == []
        assert [i for _, i, _ in panel.main_window.local] == ["m1"]

    def test_the_media_choice_reaches_every_request(self, monkeypatch):
        msgs = [message("a"), message("b")]
        panel = FlowPanel(CHAT, messages=msgs)
        run_delete(panel, monkeypatch, lambda: panel._delete_messages(msgs),
                   answer=DeleteDecision(True, True, False))
        assert [c[2] for c in panel.main_window.everyone] == [False, False]


class TestAFailureIsNeverHidden:
    def test_a_refused_revoke_is_not_turned_into_a_local_delete(self, monkeypatch):
        panel, m = _case("private", True, False, 60)
        panel.main_window.accept_everyone = False
        run_delete(panel, monkeypatch, lambda: panel._on_menu_delete_message(0), answer=EVERYONE)
        assert panel.main_window.local == [] and panel.removed == []
        assert m["messageType"] == "conversation"
        assert panel.asked == ["delete_for_everyone_failed"]
        assert "success_delete" not in panel.main_window.spoken

    def test_a_partial_failure_reports_every_number(self, monkeypatch):
        from core.revoke_outcome import RevokeOutcome
        msgs = [message(str(i)) for i in range(6)]
        panel = FlowPanel(CHAT, messages=msgs)
        answers = iter([RevokeOutcome.ACCEPTED, RevokeOutcome.REFUSED, RevokeOutcome.ACCEPTED,
                        RevokeOutcome.UNKNOWN, RevokeOutcome.ACCEPTED, RevokeOutcome.REFUSED])
        panel.main_window.delete_message_for_everyone = lambda *a, **k: next(answers)
        panel.main_window.i18n.t = lambda key: (
            key + " {sent} {refused} {unknown}" if key.endswith("summary") else key)
        run_delete(panel, monkeypatch, lambda: panel._delete_messages(msgs), answer=EVERYONE)
        assert panel.asked == ["delete_everyone_summary 3 2 1"]
        # only the accepted ones say a delete was requested; the others are untouched
        assert [m.get("_delete_requested") for m in msgs] == [
            "sent", None, "sent", None, "sent", None]

    def test_an_unanswered_request_is_not_called_a_failure(self, monkeypatch):
        from core.revoke_outcome import RevokeOutcome
        panel, m = _case("private", True, False, 60)
        panel.main_window.delete_message_for_everyone = lambda *a, **k: RevokeOutcome.UNKNOWN
        run_delete(panel, monkeypatch, lambda: panel._on_menu_delete_message(0), answer=EVERYONE)
        assert panel.asked == []                       # no warning box
        assert panel.main_window.spoken == ["delete_request_unknown"]
        assert "_delete_requested" not in m and m["messageType"] == "conversation"

    def test_a_delete_for_everyone_already_on_its_way_is_not_sent_twice(self, monkeypatch):
        m = message("m1")
        panel = FlowPanel(CHAT, messages=[m])
        panel._pending_revokes().add("m1")
        _, shown = run_delete(panel, monkeypatch, lambda: panel._delete_messages([m]), answer=ME)
        assert not shown[0].can_choose_scope and panel.main_window.everyone == []

    def test_a_failed_local_delete_of_a_phone_message_is_announced(self, monkeypatch):
        panel, _ = _case("private", False, False, 60)
        panel.main_window.accept_local = False
        run_delete(panel, monkeypatch, lambda: panel._on_menu_delete_message(0), answer=ME)
        assert panel.main_window.spoken == ["delete_for_me_failed"]


class TestWhatChangesWhileTheDialogIsOpen:
    def _answer_after(self, monkeypatch, panel, change, decision):
        def show(parent, i18n, plan, msgs, media_default):
            change()
            return decision
        monkeypatch.setattr("ui.conversation_panel.delete_flow.show_delete_dialog", show)
        monkeypatch.setattr("wx.CallAfter", lambda f, *a: f(*a))

    def test_a_lost_admin_role_stops_a_delete_for_everyone(self, monkeypatch):
        panel, m = _case("group", False, True, 60)
        self._answer_after(monkeypatch, panel,
                           lambda: setattr(panel.main_window, "_admin", False), EVERYONE)
        panel._on_menu_delete_message(0)
        assert panel.main_window.everyone == [] and panel.main_window.local == []
        assert panel.main_window.spoken == ["delete_changed_meanwhile"]
        assert m in panel._sorted_messages

    def test_the_message_deleted_meanwhile_is_not_requested_again(self, monkeypatch):
        panel, m = _case("private", True, False, 60)
        self._answer_after(monkeypatch, panel,
                           lambda: panel._sorted_messages.clear(), EVERYONE)
        panel._on_menu_delete_message(0)
        assert panel.main_window.everyone == [] and panel.main_window.local == []

    def test_a_message_taken_back_meanwhile_is_not_taken_back_twice(self, monkeypatch):
        panel, m = _case("private", True, False, 60)
        self._answer_after(monkeypatch, panel, lambda: m.update(REVOKED), EVERYONE)
        panel._on_menu_delete_message(0)
        assert panel.main_window.everyone == []

    def test_a_second_keystroke_while_the_dialog_is_open_does_nothing(self, monkeypatch):
        panel, _ = _case("private", True, False, 60)
        inner = []

        def show(parent, i18n, plan, msgs, media_default):
            inner.append(panel._delete_messages(list(panel._sorted_messages)))
            return ME

        monkeypatch.setattr("ui.conversation_panel.delete_flow.show_delete_dialog", show)
        monkeypatch.setattr("wx.CallAfter", lambda f, *a: f(*a))
        panel._on_menu_delete_message(0)
        assert inner == [False]
        assert len(panel.main_window.local) == 1


class TestMessagesNotSentYet:
    def _pending(self, message_id="loc", **extra):
        return message(message_id, _local_id=message_id, _local_pending=True, **extra)

    def test_a_queued_message_is_cancelled_with_its_own_question(self, monkeypatch):
        m = self._pending()
        panel = FlowPanel(CHAT, messages=[m])
        _, shown = run_delete(panel, monkeypatch, lambda: panel._on_menu_delete_message(0),
                              answer=ME)
        assert shown[0].dialog.value == "cancel_sending" and not shown[0].can_choose_scope
        assert panel.cancelled == [("loc", True)]
        assert panel.main_window.everyone == [] and panel.main_window.local == []

    def test_an_unconfirmed_send_drops_only_its_record(self, monkeypatch):
        m = message("loc", _local_id="loc", _send_unconfirmed=True)
        panel = FlowPanel(CHAT, messages=[m])
        run_delete(panel, monkeypatch, lambda: panel._on_menu_delete_message(0), answer=ME)
        assert panel.cancelled == [("loc", False)]
        assert panel.main_window.local == [] and panel.main_window.everyone == []

    def test_a_selection_of_sent_and_unsent_messages_is_one_safe_action(self, monkeypatch):
        sent = message("real", mine=True)
        panel = FlowPanel(CHAT, messages=[self._pending(), sent])
        _, shown = run_delete(panel, monkeypatch,
                              lambda: panel._delete_messages(list(panel._sorted_messages)),
                              answer=EVERYONE)
        assert not shown[0].can_choose_scope and shown[0].sending_count == 1
        assert panel.cancelled == [("loc", True)]
        assert [i for _, i, _ in panel.main_window.local] == ["real"]
        assert panel.main_window.everyone == []

    def test_a_message_sent_while_the_dialog_was_open_is_not_deleted_locally(self, monkeypatch):
        m = self._pending()
        panel = FlowPanel(CHAT, messages=[m])

        def show(parent, i18n, plan, msgs, media_default):
            m["_local_pending"] = False
            return ME

        monkeypatch.setattr("ui.conversation_panel.delete_flow.show_delete_dialog", show)
        panel._on_menu_delete_message(0)
        assert panel.cancelled == [] and panel.main_window.local == []
        assert panel.main_window.spoken == ["delete_changed_meanwhile"]


class TestEveryCombinationHasOneActionPerMessage:
    def test_nothing_is_both_revoked_and_deleted_locally(self, monkeypatch):
        pool = [("a", dict(mine=True)), ("b", dict(mine=False)),
                ("c", dict(mine=True, age_seconds=400 * 86400)),
                ("d", dict(mine=True, **REVOKED))]
        for size in (2, 3):
            for combo in itertools.combinations(pool, size):
                msgs = [message(name, **extra) for name, extra in combo]
                panel = FlowPanel(GROUP, messages=msgs, admin=False)
                run_delete(panel, monkeypatch, lambda: panel._delete_messages(list(msgs)),
                           answer=EVERYONE)
                revoked = {i for _, i, _ in panel.main_window.everyone}
                local = {i for _, i, _ in panel.main_window.local}
                assert revoked.isdisjoint(local)
                assert revoked in (set(), {m["key"]["id"] for m in msgs})


class TestARevokeStillOnItsWayWhenTheUserDeletesForMe:
    def test_the_late_confirmation_does_not_write_the_message_back(self, monkeypatch):
        m = message("m1")
        panel = FlowPanel(CHAT, messages=[m])
        calls = []
        monkeypatch.setattr("wx.CallAfter", lambda f, *a: calls.append((f, a)))
        monkeypatch.setattr("ui.conversation_panel.delete_flow.show_delete_dialog",
                            lambda *a, **k: EVERYONE)
        panel._delete_messages([m])
        for t in __import__("threading").enumerate():
            if t.name == "delete_flow-requests":
                t.join(5)
        # ... the user chooses "for me" for the same message before the answer
        monkeypatch.setattr("ui.conversation_panel.delete_flow.show_delete_dialog",
                            lambda *a, **k: ME)
        panel._delete_messages([m])
        for f, a in list(calls):
            if getattr(f, "__name__", "") == "_finish_revoke":
                f(*a)
        assert panel.main_window.applied == []


class TestARecordTheListNoLongerHas:
    def test_a_menu_opened_before_the_list_changed_deletes_nothing_wrong(self, monkeypatch):
        gone = message("old")
        panel = FlowPanel(CHAT, messages=[message("other")])
        shown = []
        monkeypatch.setattr("ui.conversation_panel.delete_flow.show_delete_dialog",
                            lambda *a, **k: shown.append(1) or EVERYONE)
        assert panel._delete_messages([gone]) is False
        assert shown == [] and panel.main_window.everyone == []

    def test_a_row_without_an_id_leaves_the_list_and_sends_nothing(self, monkeypatch):
        keyless = message("x")
        keyless["key"].pop("id")
        panel = FlowPanel(CHAT, messages=[keyless, message("m2")])
        panel._all_sorted_messages = list(panel._sorted_messages)
        run_delete(panel, monkeypatch, lambda: panel._delete_messages([keyless]), answer=ME)
        assert panel._sorted_messages[0]["key"]["id"] == "m2"
        assert keyless not in panel._all_sorted_messages
        assert panel.main_window.local == [] and panel.main_window.everyone == []


class TestARowWithoutAnIdLeavesEveryList:
    def test_the_separator_the_offset_and_the_records_follow(self, monkeypatch):
        keyless = message("x")
        keyless["key"].pop("id")
        rows = [message("a"), keyless, message("b"), message("c")]
        panel = FlowPanel(CHAT, messages=rows)
        panel._all_sorted_messages = [message("older")] + list(rows)
        panel._messages_offset = 3          # the keyless row sits before it
        panel._unread_sep_idx = 3
        panel.conversation["messages"] = {"messages": {"records": list(rows)}}
        run_delete(panel, monkeypatch, lambda: panel._delete_messages([keyless]), answer=ME)
        assert [r["key"].get("id") for r in panel._sorted_messages] == ["a", "b", "c"]
        assert keyless not in panel._all_sorted_messages
        assert panel._unread_sep_idx == 2 and panel._messages_offset == 2
        assert keyless not in panel.conversation["messages"]["messages"]["records"]
        assert panel.focused == [0]         # focus moves to the row before it


class TestFinishRevokeAndEmptyJid:
    def test_a_stale_copy_is_never_written_back_over_the_stored_row(self):
        live = message("m1")
        stale = message("m1")
        panel = FlowPanel(CHAT, messages=[live])
        panel._pending_revokes().add("m1")
        panel._finish_revoke(stale, CHAT, RevokeOutcome.ACCEPTED)
        assert getattr(panel, "persisted", []) == []

    def test_the_live_record_is_persisted_once(self):
        live = message("m1")
        panel = FlowPanel(CHAT, messages=[live])
        panel._pending_revokes().add("m1")
        panel._finish_revoke(live, CHAT, RevokeOutcome.ACCEPTED)
        assert len(panel.persisted) == 1 and live["_delete_requested"] == "sent"

    def test_a_revoke_without_a_chat_is_counted_as_refused(self):
        panel = FlowPanel(CHAT, messages=[message("m1")])
        seen = []
        panel._report_delete_outcome = lambda *a: seen.append(a)
        m = panel._sorted_messages[0]
        import wx as _wx
        _wx_call = _wx.CallAfter
        _wx.CallAfter = lambda f, *a: f(*a)
        try:
            panel._send_delete_requests([(m, {"id": "m1"}, "")], {id(m)}, {}, True)
        finally:
            _wx.CallAfter = _wx_call
        assert seen[0][:3] == (0, 1, 0)


class TestARequestThatStaysUnconfirmed:
    """Whatever the length of the silence, the message stays the user's: it can
    be deleted for me, and for everyone can be asked again by hand."""

    def _sent(self):
        m = message("m1")
        m["_delete_requested"] = "sent"
        return m

    def test_delete_for_me_still_works(self, monkeypatch):
        m = self._sent()
        panel = FlowPanel(CHAT, messages=[m])
        run_delete(panel, monkeypatch, lambda: panel._delete_messages([m]), answer=ME)
        assert [i for _j, i, _d in panel.main_window.local] == ["m1"]
        assert panel.main_window.everyone == []

    def test_a_second_request_for_everyone_is_offered_and_sent_only_when_chosen(self, monkeypatch):
        m = self._sent()
        panel = FlowPanel(CHAT, messages=[m])
        _, shown = run_delete(panel, monkeypatch, lambda: panel._delete_messages([m]), answer=EVERYONE)
        assert shown[0].can_choose_scope
        assert [i for _j, i, _d in panel.main_window.everyone] == ["m1"]

    def test_an_unknown_outcome_leaves_a_message_that_can_be_asked_again(self):
        m = message("m1")
        panel = FlowPanel(CHAT, messages=[m])
        panel._pending_revokes().add("m1")
        panel._finish_revoke(m, CHAT, RevokeOutcome.UNKNOWN)
        assert "_delete_requested" not in m and "m1" not in panel._pending_revokes()
