"""ScheduledMessagesMixin — part of ConversationsPanel (see ui/conversation_panel/__init__.py).

WhatsApp's "schedule message": a text sent to the open conversation later
(attachment menu -> ScheduleMessageDialog), the list of what is pending there
and unscheduling one (-> ScheduledMessagesDialog). The message arrives at the
time as an ordinary one. The rules are core/scheduled_messages.py; only the
WPPConnect engine has the routes.
"""

import logging
import threading
import time

import wx

from core import scheduled_messages as sm
from core.group_invitation import connection_identity
from ui.conversation_panel.channel_conversation import is_channel


class ScheduledMessagesMixin:
    """Scheduling, listing and unscheduling messages of the open conversation."""

    def _scheduling_jid(self) -> str:
        """The open conversation's id, or "" when nothing can be scheduled
        there (no conversation, a channel)."""
        remote_jid = (self.conversation or {}).get("remoteJid", "")
        mw = self.main_window
        if remote_jid and is_channel(remote_jid):
            mw.output(mw.i18n.t("schedule_error_unavailable"), interrupt=True)
            return ""
        return remote_jid

    def _on_attach_schedule(self, event=None):
        remote_jid = self._scheduling_jid()
        if not remote_jid:
            return
        from ui.dialogs.schedule_dialog import ScheduleMessageDialog
        draft = self.message_field.GetValue()
        dlg = ScheduleMessageDialog(self.main_window, draft)
        try:
            if dlg.ShowModal() != wx.ID_OK:
                return
            text, when = dlg.text, dlg.when
        finally:
            dlg.Destroy()
        self._run_schedule_action(lambda c: sm.schedule(c, remote_jid, text, when),
                                  "schedule_done", "schedule_failed",
                                  on_done=lambda: self._clear_scheduled_draft(draft, text))

    def _on_attach_scheduled_list(self, event=None):
        remote_jid = self._scheduling_jid()
        if not remote_jid:
            return
        mw = self.main_window
        connection = connection_identity(mw)

        def run():
            try:
                items = sm.list_pending(connection, remote_jid)
                error = ""
            except Exception as exc:
                logging.warning("[scheduled] list failed: %s", exc)
                items, error = [], str(exc)
            wx.CallAfter(self._show_scheduled_list, remote_jid, items, error)

        threading.Thread(target=run, name="scheduled-list", daemon=True).start()

    def _show_scheduled_list(self, remote_jid, items, error="") -> None:
        mw = self.main_window
        t = mw.i18n.t
        if error:
            mw.output(t(sm.error_key(error, "schedule_list_failed")), interrupt=True)
            return
        if not items:
            mw.output(t("schedule_list_empty"), interrupt=True)
            return
        from ui.dialogs.schedule_dialog import ScheduledMessagesDialog
        dlg = ScheduledMessagesDialog(mw, items)
        try:
            answer = dlg.ShowModal()
            chosen, action, item = dlg.chosen, dlg.action, dlg.item
        finally:
            dlg.Destroy()
        if answer != wx.ID_OK or not chosen:
            return
        if action == "edit":
            self._edit_scheduled(remote_jid, chosen, item)
            return
        if wx.MessageBox(t("schedule_unschedule_confirm"), t("schedule_list_title"),
                         wx.YES_NO | wx.NO_DEFAULT | wx.ICON_QUESTION, self) != wx.YES:
            return
        self._run_schedule_action(lambda c: sm.unschedule(c, remote_jid, chosen),
                                  "schedule_unscheduled", "schedule_unschedule_failed")

    def _edit_scheduled(self, remote_jid, scheduled_id, item) -> None:
        """WhatsApp cannot change a scheduled message: unschedule it, then
        schedule the edited one (the same two requests the person could make)."""
        from ui.dialogs.schedule_dialog import ScheduleMessageDialog
        dlg = ScheduleMessageDialog(self.main_window, item.get("text", ""),
                                    item.get("scheduledTime"))
        try:
            if dlg.ShowModal() != wx.ID_OK:
                return
            text, when = dlg.text, dlg.when
        finally:
            dlg.Destroy()

        old_text, old_when = item.get("text", ""), item.get("scheduledTime") or 0

        def work(connection):
            sm.unschedule(connection, remote_jid, scheduled_id)
            try:
                sm.schedule(connection, remote_jid, text, when)
            except Exception:
                # the old one is already gone: put it back if its time is still ahead
                if old_text and old_when - time.time() >= sm.MIN_SECONDS + 5:
                    try:
                        sm.schedule(connection, remote_jid, old_text, old_when)
                    except Exception:
                        logging.warning("[scheduled] could not restore the old message")
                raise
        self._run_schedule_action(work, "schedule_edited", "schedule_edit_failed")

    def _clear_scheduled_draft(self, draft, text) -> None:
        """The message the composer held is now scheduled: do not leave it to
        be sent again (only if the person did not type on meanwhile)."""
        if draft.strip() and draft.strip() == text and self.message_field.GetValue() == draft:
            self.message_field.SetValue("")

    def _run_schedule_action(self, work, done_key, failed_key, on_done=None) -> None:
        """Run one request off the wx thread and say how it went."""
        mw = self.main_window
        connection = connection_identity(mw)

        def run():
            reason = ""
            try:
                work(connection)
                ok = True
            except Exception as exc:
                logging.warning("[scheduled] %s failed: %s", done_key, exc)
                ok, reason = False, str(exc)
            wx.CallAfter(finished, ok, reason)

        def finished(ok, reason=""):
            mw.output(mw.i18n.t(done_key if ok else sm.error_key(reason, failed_key)),
                      interrupt=True)
            if ok and on_done is not None:
                on_done()

        threading.Thread(target=run, name="scheduled-action", daemon=True).start()
