"""Issue #73: "Delete for everyone" in the self-chat ("Me", messages to
yourself) only ever removed the message locally, because WhatsApp's revoke is
a no-op there. Issue #95: that delete used to need no confirmation at all.

The chat with myself is now one case of the common delete flow
(core/message_delete_policy.py): a plain Delete/Cancel question, never two
scopes, and the request goes to the chat, not to a stale artifact key.
"""

import pytest

from tests.delete_flow_stub import FlowPanel, SELF_JID, message, run_delete
from ui.conversation_panel.delete_dialog import DeleteDecision

ARTIFACT_JID = "5511999999999@g.us"


def _panel(*msgs, self_chat=True, jid=SELF_JID):
    return FlowPanel(jid, messages=msgs, self_chat=self_chat)


class TestTheChatWithMyself:
    def test_a_message_of_mine_is_only_deleted_here_after_a_plain_question(self, monkeypatch):
        panel = _panel(message("m1", jid=SELF_JID))
        _, shown = run_delete(panel, monkeypatch, lambda: panel._on_menu_delete_message(0))

        assert not shown[0].can_choose_scope
        assert panel.main_window.everyone == []
        assert [(j, i) for j, i, _ in panel.main_window.local] == [(SELF_JID, "m1")]
        assert panel.removed == [{"m1"}]

    def test_the_choice_is_never_offered_even_for_a_message_that_is_not_mine(self, monkeypatch):
        panel = _panel(message("m1", mine=False, jid=SELF_JID))
        _, shown = run_delete(panel, monkeypatch, lambda: panel._on_menu_delete_message(0))
        assert not shown[0].can_choose_scope

    def test_a_chat_with_another_person_is_not_taken_for_the_self_chat(self, monkeypatch):
        panel = _panel(message("m1"), self_chat=False, jid="5511777777777@s.whatsapp.net")
        _, shown = run_delete(panel, monkeypatch, lambda: panel._on_menu_delete_message(0))
        assert shown[0].can_choose_scope

    def test_declining_deletes_nothing(self, monkeypatch):
        panel = _panel(message("m1"))
        run_delete(panel, monkeypatch, lambda: panel._on_menu_delete_message(0),
                   answer=DeleteDecision(False))
        assert panel.main_window.local == [] and panel.removed == []

    def test_no_question_when_the_confirmation_is_off(self, monkeypatch):
        panel = FlowPanel(SELF_JID, messages=[message("m1")], self_chat=True,
                          ui={"confirm_delete_message": False})
        _, shown = run_delete(panel, monkeypatch, lambda: panel._on_menu_delete_message(0))
        assert shown == [] and panel.removed == [{"m1"}]


class TestTheDeleteIsAddressedAtTheChat:
    """A self-chat record can still carry the raw "<my digits>@g.us" artifact
    JID in its key (_redirect_self_chat_artifact() files it under my_jid and
    neither the merge nor the filing rewrites the key). Deleting against that
    key addresses a chat that does not exist, so the message came back on the
    next resync, the original symptom of issue #73."""

    def test_an_unrewritten_artifact_key_is_deleted_against_the_chat(self, monkeypatch):
        panel = _panel(message("m1", jid=ARTIFACT_JID))
        run_delete(panel, monkeypatch, lambda: panel._on_menu_delete_message(0))
        assert panel.main_window.local[0][0] == SELF_JID

    def test_an_ordinary_chat_still_resolves_from_the_message_key(self, monkeypatch):
        panel = FlowPanel("other@g.us", messages=[message("m1", jid="other@g.us")])
        panel.answer = DeleteDecision(True, False, True)
        run_delete(panel, monkeypatch, lambda: panel._on_menu_delete_message(0))
        assert panel.main_window.local[0][0] == "other@g.us"


class TestDeleteForEveryoneKeepsTheRow:
    def test_an_accepted_request_keeps_the_content_and_says_it_was_requested(self, monkeypatch):
        m = message("m1")
        panel = _panel(m, self_chat=False, jid=m["key"]["remoteJid"])
        run_delete(panel, monkeypatch, lambda: panel._on_menu_delete_message(0),
                   answer=DeleteDecision(True, True, True))

        assert [i for _, i, _ in panel.main_window.everyone] == ["m1"]
        assert panel.main_window.local == [] and panel.removed == []
        assert m["messageType"] == "conversation"        # content kept
        assert m["_delete_requested"] == "sent"
        assert panel.main_window.spoken == ["delete_request_sent"]
        assert panel.main_window.applied == []          # nothing claims it is deleted

    def test_the_revoke_coming_back_is_what_confirms_it(self, monkeypatch):
        from core.message_stage import message_stage
        m = message("m1", jid="group@g.us")
        panel = FlowPanel("group@g.us", messages=[m])
        run_delete(panel, monkeypatch, lambda: panel._on_menu_delete_message(0),
                   answer=DeleteDecision(True, True, True))
        assert message_stage(m) == "delete_requested"
        incoming = {"key": dict(m["key"]), "messageType": "protocolMessage",
                    "message": {"protocolMessage": {"type": 3, "key": "m1"}}}
        panel.main_window._apply_remote_revoke(m, incoming, "group@g.us")
        assert "_delete_requested" not in m
        assert message_stage(m) != "delete_requested"
