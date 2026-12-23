"""The rules that decide what deleting messages can mean.

A matrix of conversation, owner, admin, send state, age and earlier deletion,
for one message and for a selection, checked without a window.
"""

import itertools

import pytest

from core.revoked_record import is_revoked_record
from core.message_delete_policy import (
    DeleteContext, DeleteKind, DialogKind, classify_message,
    plan_delete, still_valid_for)
from core.message_delete_texts import delete_texts

NOW = 1_800_000_000


def ctx(*, self_chat=False, group=False, admin=False):
    return DeleteContext(is_self_chat=self_chat, is_group=group, am_admin=admin)


def msg(*, mine=True, age=60, **extra):
    m = {"key": {"id": "ID1", "fromMe": mine, "remoteJid": "x@s.whatsapp.net"},
         "messageType": "conversation",
         "messageTimestamp": NOW - age if age is not None else None}
    m.update(extra)
    return m


class TestOneMessage:
    @pytest.mark.parametrize("group", [False, True])
    def test_my_recent_message_can_go_to_everyone(self, group):
        assert classify_message(msg(), ctx(group=group)) is DeleteKind.EVERYONE

    def test_the_chat_with_myself_never_offers_everyone(self):
        # Not because the message is mine: WhatsApp's revoke does nothing there.
        assert classify_message(msg(mine=True), ctx(self_chat=True)) is DeleteKind.LOCAL
        assert classify_message(msg(mine=False), ctx(self_chat=True)) is DeleteKind.LOCAL

    def test_a_message_of_mine_in_a_chat_with_someone_else_is_not_the_self_chat(self):
        assert classify_message(msg(mine=True), ctx(self_chat=False)) is DeleteKind.EVERYONE

    def test_someone_elses_message_in_a_private_chat_is_local_only(self):
        assert classify_message(msg(mine=False), ctx()) is DeleteKind.LOCAL
        assert classify_message(msg(mine=False), ctx(admin=True)) is DeleteKind.LOCAL

    @pytest.mark.parametrize("admin, kind", [
        (False, DeleteKind.LOCAL), (True, DeleteKind.EVERYONE)])
    def test_someone_elses_message_in_a_group_needs_an_admin(self, admin, kind):
        assert classify_message(msg(mine=False), ctx(group=True, admin=admin)) is kind

    def test_a_send_that_failed_has_nothing_to_take_back(self):
        failed = msg(mine=True, _local_id="loc", _send_failed=True, _local_pending=False)
        failed["key"]["id"] = "loc"
        assert classify_message(failed, ctx()) is DeleteKind.DISCARD_UNSENT

    AGES = [0, 60, 86400, 48 * 3600, 60 * 3600, 7 * 86400, 31536000, 5 * 31536000, None]

    @pytest.mark.parametrize("age", AGES)
    @pytest.mark.parametrize("group", [False, True])
    def test_the_age_of_my_message_never_removes_delete_for_everyone(self, age, group):
        assert classify_message(msg(age=age), ctx(group=group)) is DeleteKind.EVERYONE

    @pytest.mark.parametrize("age", AGES)
    def test_nor_does_it_for_an_admin_removing_someone_elses(self, age):
        assert classify_message(msg(mine=False, age=age), ctx(group=True, admin=True)) \
            is DeleteKind.EVERYONE

    @pytest.mark.parametrize("age", AGES)
    def test_old_messages_in_the_exceptions_stay_plain(self, age):
        assert classify_message(msg(age=age), ctx(self_chat=True)) is DeleteKind.LOCAL
        assert classify_message(msg(mine=False, age=age), ctx(group=True)) is DeleteKind.LOCAL

    def test_a_sent_message_without_a_server_id_has_nothing_to_take_back(self):
        m = msg()
        m["key"]["id"] = ""
        assert classify_message(m, ctx()) is DeleteKind.LOCAL

    def test_a_mixed_selection_offers_everyone_for_the_messages_that_allow_it(self):
        plan = plan_delete([msg(), msg(mine=False)], ctx())
        assert plan.dialog is DialogKind.CHOOSE_SCOPE
        assert plan.partial_everyone and plan.everyone_count == 1

    def test_hundred_of_my_messages_of_every_age_keep_both_options(self):
        msgs = [msg(age=i * 40 * 86400) for i in range(100)]
        plan = plan_delete(msgs, ctx(group=True))
        assert plan.can_choose_scope and plan.everyone_count == 100

    def test_unsent_messages_alone_are_a_cancel_sending_question(self):
        plan = plan_delete([msg(_local_id="a", _local_pending=True)], ctx())
        assert plan.dialog is DialogKind.CANCEL_SENDING and plan.sending_count == 1

    def test_unsent_and_sent_together_are_one_plain_question_that_says_so(self):
        plan = plan_delete([msg(_local_id="a", _local_pending=True), msg()], ctx())
        assert plan.can_choose_scope and plan.sending_count == 1
        assert plan.partial_everyone

    def test_a_chat_with_myself_never_has_two_choices(self):
        plan = plan_delete([msg(), msg(mine=False)], ctx(self_chat=True))
        assert plan.dialog is DialogKind.CONFIRM and not plan.partial_everyone

    def test_already_taken_back_and_active_messages_together(self):
        left = msg(messageType="protocolMessage",
                   message={"protocolMessage": {"type": 3}})
        plan = plan_delete([left, msg()], ctx())
        assert plan.can_choose_scope and plan.partial_everyone

    def test_every_combination_has_one_dialog_and_never_two_scopes(self):
        pool = [msg(), msg(mine=False), msg(mine=False),
                msg(_local_id="u", _local_pending=True),
                msg(_local_id="v", _send_unconfirmed=True)]
        for size in (1, 2, 3):
            for combo in itertools.product(pool, repeat=size):
                plan = plan_delete(list(combo), ctx(group=True))
                if plan.can_choose_scope:
                    assert plan.everyone_count >= 1
                assert plan.count == size and len(plan.kinds) == size

    def test_an_empty_selection_has_nothing_to_choose(self):
        assert plan_delete([], ctx()).dialog is DialogKind.CONFIRM


class TestWhatChangedWhileTheDialogWasOpen:
    def test_everyone_is_refused_when_one_message_no_longer_allows_it(self):
        before = plan_delete([msg(), msg()], ctx(group=True))
        after = plan_delete([msg(), msg(mine=False)], ctx(group=True))
        assert not still_valid_for(True, before, after)
        assert still_valid_for(False, before, after)    # "for me" is unaffected

    def test_a_message_that_gained_everyone_is_never_revoked_unasked(self):
        msgs = [msg(), msg(mine=False)]
        before = plan_delete(msgs, ctx(group=True))
        after = plan_delete(msgs, ctx(group=True, admin=True))
        assert not still_valid_for(True, before, after)
        assert still_valid_for(False, before, after)

    def test_a_mixed_selection_with_an_unconfirmed_send_has_the_note(self):
        plan = plan_delete([msg(), msg(_local_id="v", _send_unconfirmed=True)], ctx())
        assert delete_texts(plan, _T()).note == "delete_not_everyone_note"

    def test_a_lost_admin_role_stops_the_everyone_answer(self):
        theirs = msg(mine=False)
        before = plan_delete([theirs], ctx(group=True, admin=True))
        after = plan_delete([theirs], ctx(group=True, admin=False))
        assert not still_valid_for(True, before, after)

    def test_a_message_sent_meanwhile_is_not_silently_deleted_locally(self):
        m = msg(_local_id="a", _local_pending=True)
        before = plan_delete([m], ctx())
        m["_local_pending"] = False                       # the server confirmed it
        after = plan_delete([m], ctx())
        assert not still_valid_for(False, before, after)

    def test_nothing_changed_is_valid(self):
        m = msg()
        plan = plan_delete([m], ctx())
        assert still_valid_for(True, plan, plan_delete([m], ctx()))


class _T:
    """A catalog that returns the key, so the choice of key is what is tested."""
    def __call__(self, key):
        return key + " {count}" if key.endswith(("_bulk", "_mixed_sending_confirm")) or key == "delete_msg_confirm_bulk" else key


class TestTheWordsFollowThePlan:
    def test_one_message_uses_the_singular_question(self):
        texts = delete_texts(plan_delete([msg()], ctx()), _T())
        assert texts.title == "delete_message" and texts.question == "delete_msg_confirm"
        assert texts.note == ""

    def test_a_selection_says_how_many(self):
        texts = delete_texts(plan_delete([msg(), msg()], ctx()), _T())
        assert texts.title == "delete_messages_bulk_title"
        assert texts.question == "delete_msg_confirm_bulk 2"

    def test_cancelling_a_send_has_its_own_question(self):
        one = delete_texts(plan_delete([msg(_local_id="a", _local_pending=True)], ctx()), _T())
        assert one.question == "delete_cancel_sending_confirm"
        two = delete_texts(plan_delete(
            [msg(_local_id="a", _local_pending=True), msg(_local_id="b", _local_pending=True)],
            ctx()), _T())
        assert two.question == "delete_cancel_sending_confirm_bulk 2"

    def test_a_mixed_selection_explains_it(self):
        plan = plan_delete([msg(_local_id="a", _local_pending=True), msg(mine=False)], ctx())
        texts = delete_texts(plan, _T())
        assert texts.question == "delete_mixed_sending_confirm 2"
        partial = delete_texts(plan_delete([msg(), msg(mine=False)], ctx()), _T())
        assert partial.note == "delete_not_everyone_note"
        unsent = delete_texts(
            plan_delete([msg(), msg(_local_id="a", _local_pending=True)], ctx()), _T())
        assert unsent.note == "delete_unsent_note"
        assert unsent.question == "delete_msg_confirm_bulk 2"

    def test_the_buttons_keep_their_accelerator_labels(self):
        texts = delete_texts(plan_delete([msg()], ctx()), _T())
        assert (texts.delete_label, texts.cancel_label) == ("delete_msg_confirm_yes", "cancel")
