"""MessageLabelsMixin — part of ConversationsPanel (see ui/conversation_panel/__init__.py).

The user's own label on a message (issue 1125): set, edit and remove it from
the message's context menu. The label is stored locally with the message
(core/message_labels.py) and read on the row.
"""

import logging

import wx

from account_ui import relabel_stock_buttons
from core.message_labels import LABEL_FIELD, apply_label, message_label, normalize_label


def label_outcome_key(old: str, new: str) -> str:
    """The i18n key of the confirmation for a label change."""
    if not new:
        return "message_label_removed" if old else "message_label_unchanged"
    return "message_label_unchanged" if new == old else "message_label_saved"


class MessageLabelsMixin:
    def _ask_message_label(self, current: str):
        """The new label typed by the user, None when cancelled."""
        i18n = self.main_window.i18n
        dialog = wx.TextEntryDialog(
            self, i18n.t("message_label_prompt"), i18n.t("message_label_title"), value=current)
        try:
            relabel_stock_buttons(dialog, i18n)
            if dialog.ShowModal() != wx.ID_OK:
                return None
            return normalize_label(dialog.GetValue())
        finally:
            dialog.Destroy()

    def _on_menu_message_label(self, msg: dict):
        """Add or edit the label of *msg*; an empty text removes it."""
        if self._reject_system_event_action(msg):
            return
        new = self._ask_message_label(message_label(msg))
        if new is not None:
            self._set_message_label(msg, new)

    def _on_menu_remove_message_label(self, msg: dict):
        if self._reject_system_event_action(msg):
            return
        self._set_message_label(msg, "")

    def _set_message_label(self, msg: dict, label: str):
        mw = self.main_window
        jid = (self.conversation or {}).get("remoteJid", "")
        mid = (msg.get("key") or {}).get("id")
        if not jid or not mid:
            return
        old = message_label(msg)
        outcome = label_outcome_key(old, label)
        if outcome != "message_label_unchanged":
            apply_label(msg, label)

            def persist():
                try:
                    # Only the label changes, even if an edit or sync replaced the row.
                    mw.db.update_message_star_state(jid, mid, {LABEL_FIELD: label})
                except Exception:
                    logging.exception("[label] could not save a message label")

            mw._msg_bg_executor.submit(persist)
            self._repaint_or_repopulate([mid])
        mw.output(mw.i18n.t(outcome), interrupt=True)
