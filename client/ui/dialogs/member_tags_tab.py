"""The member tags in the group information window: each participant's row
tells theirs, and "My tag in this group" changes this account's own
(core/member_tags.py has the rules).

There is no way to change someone else's, on WhatsApp either.
"""
import threading

import wx

from account_ui import relabel_stock_buttons
from core.member_tags import (MAX_LENGTH, failure_key, outcome_key, tag_of, tags_by_address, typed_tag,
                              with_tag)
from main_window.member_tags import change_member_tag, fetch_member_tags
from ui.accessible import split_mnemonic
from ui.optional_button import OptionalButton, action_available


class MemberTagsMixin:
    """For ConversationDataDialog."""

    _member_tags: dict = {}
    _my_member_tag = ""
    _member_tag_busy = False

    def _add_member_tag_button(self, page, sizer):
        self._member_tag_btn = OptionalButton(page, self._mw, "chat_info", "member_tag_button",
                                              label=self._i18n.t("member_tag_button"))
        # Shown once the group says this account is in it and the engine
        # answered with the tags (_keep_member_tags).
        self._member_tag_btn.Hide()
        self._member_tag_btn.Bind(wx.EVT_BUTTON, self._on_my_member_tag)
        sizer.Add(self._member_tag_btn, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)

    def _keep_member_tags(self, response):
        """Keep the engine's answer; the rows are written after this."""
        self._member_tags = tags_by_address(response)
        self._my_member_tag = str((response or {}).get("mine") or "")

    def _show_member_tag_button(self, response, user_is_member):
        self._member_tag_btn.Show(bool(user_is_member) and response is not None)
        self._member_tag_btn.GetParent().Layout()

    def _member_tag_clause(self, jid) -> str:
        """What a participant's row says of their tag, "" without one."""
        tag = tag_of(self._member_tags, jid, getattr(self._mw, "_lid_to_phone", {}))
        return self._i18n.t("member_tag_clause").format(tag=tag) if tag else ""

    def _append_member_tag_item(self, menu, is_own_row):
        """The same command on this account's own row."""
        if not is_own_row or not action_available(self._member_tag_btn):
            return
        item = menu.Append(wx.ID_ANY, split_mnemonic(self._i18n.t("member_tag_button"))[0])
        self.Bind(wx.EVT_MENU, self._on_my_member_tag, item)

    def _ask_member_tag(self, text):
        """The tag typed by the user, None when cancelled."""
        dialog = wx.TextEntryDialog(self, self._i18n.t("member_tag_prompt"),
                                    self._i18n.t("member_tag_title"), value=text)
        try:
            relabel_stock_buttons(dialog, self._i18n)
            dialog.SetMaxLength(MAX_LENGTH)
            return typed_tag(dialog.GetValue()) if dialog.ShowModal() == wx.ID_OK else None
        finally:
            dialog.Destroy()

    def _on_my_member_tag(self, _event):
        if self._member_tag_busy:
            self._mw.output(self._i18n.t("member_tag_saving"), interrupt=True)
            return
        self._edit_member_tag(self._my_member_tag)

    def _edit_member_tag(self, text):
        old = self._my_member_tag
        new = self._ask_member_tag(text)
        if new is None:
            return
        if new == old:
            self._mw.output(self._i18n.t(outcome_key(old, new)), interrupt=True)
            return
        self._member_tag_busy = True
        self._mw.output(self._i18n.t("member_tag_saving"), interrupt=True)

        def run():
            reason = change_member_tag(self._mw, self._jid, new)
            # Read again also when it was not confirmed: it may have changed.
            response = fetch_member_tags(self._mw, self._jid) if reason in ("", "unconfirmed") else None
            wx.CallAfter(self._member_tag_changed, old, new, reason, response)

        threading.Thread(target=run, daemon=True, name="conversation_data_dialog-member_tag").start()

    def _member_tag_changed(self, old, new, reason, response):
        if self._closed.is_set() or not self:
            # The window is gone, what came of the change is still told.
            self._mw.output(self._i18n.t(failure_key(reason) if reason else outcome_key(old, new)))
            return
        self._member_tag_busy = False
        if response is not None:
            self._keep_member_tags(response)
        if not reason:
            # The engine said it is done: what was read after it, or not read,
            # must not leave one's own row with the tag it replaced.
            self._my_member_tag = new
            # By the address the row is written from, not the resolved number.
            for jid, own in zip(self._participant_raw_jids, self._participant_is_own):
                if own:
                    self._member_tags = with_tag(self._member_tags, jid, new,
                                                 getattr(self._mw, "_lid_to_phone", {}))
        if response is not None or not reason:
            self._refresh_participant_rows()
        if not reason:
            self._mw.output(self._i18n.t(outcome_key(old, new)), interrupt=True)
            return
        self._show_group_action_error(self._i18n.t(failure_key(reason)))
        if reason == "invalid_tag":
            self._edit_member_tag(new)      # with what was typed, to correct it
