"""ScheduledMessagesMixin — part of ConversationsPanel (see ui/conversation_panel/__init__.py).

WhatsApp's "schedule message": a text, photo or video sent to the open conversation later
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
from ui.shortcut_bindings import make_shortcut_table


class ScheduledMessagesMixin:
    """Scheduling, listing and unscheduling messages of the open conversation."""

    #: (chat, token) of the list request still in flight, and the last token used.
    _scheduled_list_pending = None
    _scheduled_list_token = 0

    def _install_schedule_shortcuts(self) -> None:
        """Ctrl+Shift+S schedules and Ctrl+Alt+Shift+S lists, from the message
        field only (configurable in Settings). The field's own table wins over
        the conversation's, so elsewhere those keys keep saving media."""
        self.ID_SCHEDULE_MESSAGE = wx.NewIdRef()
        self.ID_SCHEDULED_LIST = wx.NewIdRef()
        self.message_field.SetAcceleratorTable(make_shortcut_table(self, "composer", [
            (wx.ACCEL_CTRL | wx.ACCEL_SHIFT, ord("S"), self.ID_SCHEDULE_MESSAGE),
            (wx.ACCEL_CTRL | wx.ACCEL_ALT | wx.ACCEL_SHIFT, ord("S"), self.ID_SCHEDULED_LIST),
        ], target=self.message_field))
        self.Bind(wx.EVT_MENU, self._on_attach_schedule, id=self.ID_SCHEDULE_MESSAGE)
        self.Bind(wx.EVT_MENU, self._on_attach_scheduled_list, id=self.ID_SCHEDULED_LIST)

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
        current = (remote_jid, self._scheduling_chat_name(remote_jid))
        dlg = ScheduleMessageDialog(self.main_window, draft, target=current,
                                    pick_chats=self._scheduling_target_chats)
        try:
            if dlg.ShowModal() != wx.ID_OK:
                return
            text, when, targets = dlg.text, dlg.when, list(dlg.targets) or [current]
            attachment = dlg.attachment
        finally:
            dlg.Destroy()
        if len(targets) > 1:
            self._schedule_to_many(targets, text, when, draft, attachment)
            return
        self._run_schedule_action(lambda c: sm.schedule(c, targets[0][0], text, when, attachment),
                                  "schedule_done", "schedule_failed",
                                  on_done=lambda: self._clear_scheduled_draft(draft, text))

    def _scheduling_chat_name(self, remote_jid) -> str:
        """The open chat's name for the destination list (never its raw id)."""
        name = (self.conversation or {}).get("name") or ""
        if name:
            return name
        chats, names = self._scheduling_target_chats()
        return dict(zip((c.get("remoteJid", "") for c in chats), names)).get(
            remote_jid, self.main_window.i18n.t("schedule_chats_this_chat"))

    def _scheduling_target_chats(self):
        """(chats, names) a message can be scheduled to: the forward targets
        without channels, which cannot hold scheduled messages."""
        chats, names = self._forward_target_chats(self.main_window)
        pairs = [(c, n) for c, n in zip(chats, names)
                 if not is_channel(c.get("remoteJid", ""))]
        return [c for c, _n in pairs], [n for _c, n in pairs]

    def _schedule_to_many(self, targets, text, when, draft, attachment="") -> None:
        """The same message in up to five chats, then one sentence on how it went."""
        mw = self.main_window
        connection = connection_identity(mw)

        def run():
            try:
                done, failed = sm.schedule_many(connection, targets, text, when,
                                             attachment=attachment or None)
            except Exception as exc:
                logging.warning("[scheduled] several chats failed: %s", exc)
                done, failed = 0, [(name, str(exc)) for _jid, name in targets]
            wx.CallAfter(finished, done, failed)

        def finished(done, failed):
            t = mw.i18n.t
            if not failed:
                mw.output(t("schedule_done_many").format(count=done), interrupt=True)
            elif done:
                mw.output(t("schedule_partly_done").format(
                    done=done, total=len(targets), names=", ".join(n for n, _r in failed)),
                    interrupt=True)
            else:
                mw.output(t(sm.error_key(failed[0][1], "schedule_failed")), interrupt=True)
            if done:
                self._clear_scheduled_draft(draft, text)

        threading.Thread(target=run, name="scheduled-many", daemon=True).start()

    def _on_attach_scheduled_list(self, event=None):
        remote_jid = self._scheduling_jid()
        pending = self._scheduled_list_pending
        if not remote_jid or (pending and pending[0] == remote_jid):
            return  # a repeated key press must not stack a second list
        self._scheduled_list_token += 1
        token = self._scheduled_list_token  # a newer request supersedes this one
        self._scheduled_list_pending = (remote_jid, token)
        mw = self.main_window
        connection = connection_identity(mw)

        def run():
            try:
                items = sm.list_pending(connection, remote_jid)
                error = ""
            except Exception as exc:
                logging.warning("[scheduled] list failed: %s", exc)
                items, error = [], str(exc)
            wx.CallAfter(self._show_scheduled_list, remote_jid, items, error, token)

        threading.Thread(target=run, name="scheduled-list", daemon=True).start()

    def _show_scheduled_list(self, remote_jid, items, error="", token=0) -> None:
        if token != self._scheduled_list_token:
            return  # superseded by a newer request
        self._scheduled_list_pending = None
        if (self.conversation or {}).get("remoteJid", "") != remote_jid:
            return  # the user moved on while it loaded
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
