"""GroupMembershipMixin — part of MainWindow (see main_window/__init__.py).

Whether this account is still in each group, so the composer of a group it
left refuses the message instead of letting it be sent and fail
(core/group_membership.py has the rules). A group is marked as left when:

- the server says the account is not in it or it does not exist
  (group-info answers ``not_in_group`` / ``group_not_found``, Neonize bridge);
- the account leaves, or removes itself from it, through WinZapp;
- a live notification says the account was removed or left.

It is unmarked when group-info lists the account again, or a live
notification says it was added or joined. Only definite answers mark it, so a
timeout or a bridge that names no code (WPPConnect) leaves the composer open
as before.
"""

import logging

import wx

from core.group_membership import (
    left_groups_from_metadata,
    left_groups_to_metadata,
    membership_from_notification,
)
from main_window.identity_rules import group_participant_is_me, participant_digits


class GroupMembershipMixin:

    def _is_group_left(self, jid: str) -> bool:
        return jid in getattr(self, "_left_groups", ())

    def _load_left_groups(self) -> None:
        self._left_groups = left_groups_from_metadata(
            self.db.get_metadata_json("left_groups", []))

    def _persist_left_groups(self) -> None:
        db = getattr(self, "db", None)
        if db is None:
            return
        try:
            db.set_metadata_json(
                "left_groups", left_groups_to_metadata(getattr(self, "_left_groups", ())))
        except Exception as exc:
            logging.warning("[group_membership] could not save the left groups: %s", exc)

    def _set_group_left(self, jid: str, left: bool) -> bool:
        """Mark/unmark `jid`; True when that changed what is known. Callable
        from any thread: the composer is refreshed on the UI thread."""
        if not isinstance(jid, str) or not jid.endswith("@g.us"):
            return False
        groups = self.__dict__.setdefault("_left_groups", set())
        if left == (jid in groups):
            return False
        if left:
            groups.add(jid)
        else:
            groups.discard(jid)
        self._persist_left_groups()
        logging.info("[group_membership] a group is now known as %s",
                     "left" if left else "joined again")
        cp = getattr(self, "conversations_panel", None)
        if cp is not None:
            wx.CallAfter(cp.refresh_composer_permissions, jid)
        return True

    def _note_group_info_refused(self, jid: str, body) -> None:
        from main_window.groups import group_info_refused
        if group_info_refused(body):
            self._set_group_left(jid, True)

    def _note_group_info_participants(self, jid: str, info: dict) -> None:
        """group-info answered: the account being listed means it is a member."""
        participants = info.get("participants")
        if not isinstance(participants, list) or not self._is_group_left(jid):
            return
        phone = participant_digits(getattr(self, "my_jid", ""))
        lid = participant_digits(getattr(self, "my_lid", ""))
        if any(group_participant_is_me(p, phone, lid, self._phone_digits_equivalent)
               for p in participants):
            self._set_group_left(jid, False)

    def _note_own_removal(self, group_jid: str, participant_jids) -> None:
        """The account removed itself (the participants window, not the menu's
        \"Sair do grupo\"): it left, as leave_group() does."""
        if any(self._is_self_jid(j) for j in participant_jids or ()):
            self._set_group_left(group_jid, True)

    def _apply_group_membership_change(self, remote_jid: str, msg: dict) -> None:
        """A live groupNotification that removes or adds this account. A
        notification naming nobody this account can be matched against is
        left alone: group-info settles it when the group is opened."""
        if not remote_jid.endswith("@g.us"):
            return
        if msg.get("messageType") != "groupNotification":
            return
        notif = (msg.get("message") or {}).get("groupNotification") or {}
        change = membership_from_notification(notif.get("subtype"))
        if change is None:
            return
        if self._group_admin_notif_targets_me(notif) is not True:
            return
        self._set_group_left(remote_jid, change == "left")
