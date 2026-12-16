"""A group the account left refuses the message instead of sending it.

Reported 2026-12-15: after leaving "Arranjo de apoio à VTM (13/12)" the
message field stayed writable; the send came back HTTP 401 from the bridge and
the row showed "Envio não confirmado". The rules live in core/group_membership
and the state in GroupMembershipMixin; the composer side is pinned in
tests/test_composer_permissions.py.
"""

import pytest

from core.group_membership import (
    BLOCK_ADMINS_ONLY,
    BLOCK_LEFT,
    left_groups_from_metadata,
    left_groups_to_metadata,
    membership_from_notification,
    send_block_reason,
)
from main_window import group_membership as gm
from main_window.group_membership import GroupMembershipMixin

GROUP = "123456-group@g.us"
OTHER = "999999-group@g.us"
ME = "5511999990000@s.whatsapp.net"


class TestRules:
    @pytest.mark.parametrize("subtype, expected", [
        ("remove", "left"), ("leave", "left"), ("LEAVE", "left"),
        ("add", "joined"), ("invite", "joined"),
        ("subject", None), ("promote", None), ("announce", None), (None, None), ("", None),
    ])
    def test_which_notifications_change_membership(self, subtype, expected):
        assert membership_from_notification(subtype) == expected

    def test_leaving_wins_over_admins_only(self):
        assert send_block_reason(True, True) == BLOCK_LEFT
        assert send_block_reason(True, False) == BLOCK_LEFT
        assert send_block_reason(False, True) == BLOCK_ADMINS_ONLY
        assert send_block_reason(False, False) is None

    def test_the_saved_list_round_trips_sorted(self):
        assert left_groups_to_metadata({OTHER, GROUP}) == sorted([OTHER, GROUP])
        assert left_groups_from_metadata([GROUP, OTHER]) == {GROUP, OTHER}

    @pytest.mark.parametrize("raw", [None, "x", 5, {"a": 1}])
    def test_an_unreadable_list_is_empty_so_the_composer_fails_open(self, raw):
        assert left_groups_from_metadata(raw) == set()

    def test_only_group_jids_are_kept(self):
        assert left_groups_from_metadata([GROUP, "5511@s.whatsapp.net", 7]) == {GROUP}
        assert left_groups_to_metadata([GROUP, "5511@s.whatsapp.net"]) == [GROUP]


class _Db:
    def __init__(self, stored=None):
        self.stored = {} if stored is None else stored

    def get_metadata_json(self, key, default):
        return self.stored.get(key, default)

    def set_metadata_json(self, key, value):
        self.stored[key] = value


class _Panel:
    def __init__(self):
        self.refreshed = []

    def refresh_composer_permissions(self, jid):
        self.refreshed.append(jid)


class _Window(GroupMembershipMixin):
    my_jid = ME
    my_lid = ""

    def __init__(self, targets_me=True):
        self.db = _Db()
        self.conversations_panel = _Panel()
        self._targets_me = targets_me

    def _phone_digits_equivalent(self, a, b):
        return a == b

    def _is_self_jid(self, jid):
        return jid == ME

    def _group_admin_notif_targets_me(self, notif):
        return self._targets_me


@pytest.fixture(autouse=True)
def _immediate_call_after(monkeypatch):
    class _Wx:
        @staticmethod
        def CallAfter(fn, *args):
            fn(*args)
    monkeypatch.setattr(gm, "wx", _Wx)


def _notice(subtype):
    return {"messageType": "groupNotification",
            "message": {"groupNotification": {"subtype": subtype, "recipients": [ME]}}}


class TestState:
    def test_nothing_is_left_until_something_says_so(self):
        assert _Window()._is_group_left(GROUP) is False

    def test_marking_saves_it_and_refreshes_the_open_composer(self):
        window = _Window()
        assert window._set_group_left(GROUP, True) is True
        assert window._is_group_left(GROUP) is True
        assert window.db.stored["left_groups"] == [GROUP]
        assert window.conversations_panel.refreshed == [GROUP]

    def test_saying_it_twice_changes_nothing(self):
        window = _Window()
        window._set_group_left(GROUP, True)
        assert window._set_group_left(GROUP, True) is False
        assert window.conversations_panel.refreshed == [GROUP]

    def test_a_private_chat_is_never_marked(self):
        window = _Window()
        assert window._set_group_left("5511@s.whatsapp.net", True) is False
        assert window._is_group_left("5511@s.whatsapp.net") is False

    def test_it_survives_a_restart(self):
        window = _Window()
        window._set_group_left(GROUP, True)
        again = _Window()
        again.db = window.db
        again._load_left_groups()
        assert again._is_group_left(GROUP) is True

    def test_one_group_does_not_mark_another(self):
        window = _Window()
        window._set_group_left(GROUP, True)
        assert window._is_group_left(OTHER) is False


class TestWhatTheServerSays:
    @pytest.mark.parametrize("code", ["not_in_group", "group_not_found"])
    def test_a_definite_refusal_marks_the_group(self, code):
        window = _Window()
        window._note_group_info_refused(GROUP, {"code": code})
        assert window._is_group_left(GROUP) is True

    @pytest.mark.parametrize("body", [None, {}, {"code": "timeout"}, {"status": "error"}, "x"])
    def test_anything_else_leaves_the_composer_open(self, body):
        window = _Window()
        window._note_group_info_refused(GROUP, body)
        assert window._is_group_left(GROUP) is False

    def test_being_listed_again_unmarks_it(self):
        window = _Window()
        window._set_group_left(GROUP, True)
        window._note_group_info_participants(GROUP, {"participants": [{"id": ME}]})
        assert window._is_group_left(GROUP) is False

    def test_a_list_without_the_account_proves_nothing(self):
        # an id that cannot be matched (a @lid) must not flip the state either way
        window = _Window()
        window._set_group_left(GROUP, True)
        window._note_group_info_participants(GROUP, {"participants": [{"id": "5511111@s.whatsapp.net"}]})
        assert window._is_group_left(GROUP) is True


class TestWhatTheUserDoes:
    def test_removing_oneself_is_leaving(self):
        window = _Window()
        window._note_own_removal(GROUP, [ME])
        assert window._is_group_left(GROUP) is True

    def test_removing_someone_else_is_not(self):
        window = _Window()
        window._note_own_removal(GROUP, ["5511111@s.whatsapp.net"])
        assert window._is_group_left(GROUP) is False


class TestLiveNotifications:
    def test_being_removed_marks_the_group(self):
        window = _Window()
        window._apply_group_membership_change(GROUP, _notice("remove"))
        assert window._is_group_left(GROUP) is True

    def test_being_added_again_unmarks_it(self):
        window = _Window()
        window._set_group_left(GROUP, True)
        window._apply_group_membership_change(GROUP, _notice("add"))
        assert window._is_group_left(GROUP) is False

    def test_someone_else_leaving_changes_nothing(self):
        window = _Window(targets_me=False)
        window._apply_group_membership_change(GROUP, _notice("leave"))
        assert window._is_group_left(GROUP) is False

    def test_a_notice_naming_nobody_we_can_match_changes_nothing(self):
        window = _Window(targets_me=None)
        window._apply_group_membership_change(GROUP, _notice("remove"))
        assert window._is_group_left(GROUP) is False

    @pytest.mark.parametrize("subtype", ["subject", "promote", "announce"])
    def test_other_notifications_are_ignored(self, subtype):
        window = _Window()
        window._apply_group_membership_change(GROUP, _notice(subtype))
        assert window._is_group_left(GROUP) is False

    def test_a_plain_message_is_ignored(self):
        window = _Window()
        window._apply_group_membership_change(GROUP, {"messageType": "conversation"})
        assert window._is_group_left(GROUP) is False


class TestSettingsChangeFunnel:
    """The live funnel reaches the membership rules through
    _apply_group_settings_change (the one hook every stub window already has)."""

    def test_a_remove_notification_marks_the_group(self):
        from main_window.groups import GroupsMixin

        class _Funnel(_Window):
            _GROUP_ADMIN_NOTIF_SUBTYPES = GroupsMixin._GROUP_ADMIN_NOTIF_SUBTYPES
            _apply_group_settings_change = GroupsMixin._apply_group_settings_change

        window = _Funnel()
        window._apply_group_settings_change(GROUP, {}, _notice("remove"))
        assert window._is_group_left(GROUP) is True
