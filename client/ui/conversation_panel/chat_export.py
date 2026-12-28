"""ChatExportMixin — part of ConversationsPanel (see ui/conversation_panel/__init__.py).

"Export chat…" in the context menu of a chat, as on WhatsApp: its messages as a
text file. The rules and the writing are in core/chat_export.py, the window in
ui/dialogs/chat_export_dialog.py; here are the names and texts of the lines,
the same the messages list shows.

Methods run with ``self`` bound to the ConversationsPanel instance.
"""
import logging

import wx

from core import chat_export
from core.call_log import is_call_log
from core.pending_delete_reads import PendingDeleteGuard
from core.quote_recovery import RECOVERED_FROM_QUOTE
from core.utils import has_binary_signature
from main_window.contact_details import fetch_contact_details


class ChatExportMixin:
    def _append_chat_export_item(self, menu, chat):
        mw = self.main_window
        jid = chat.get("remoteJid", "")
        if not chat_export.offered_for(jid) or getattr(mw, "db", None) is None:
            return
        item = menu.Append(wx.ID_ANY, mw.i18n.t("chat_export_menu"))
        self.Bind(wx.EVT_MENU, lambda event, c=chat: self._on_export_chat(c), item)

    def _on_export_chat(self, chat):
        from ui.dialogs.chat_export_dialog import ChatExportDialog
        mw = self.main_window
        if mw.is_chat_hidden_by_vault(chat.get("remoteJid", "")):
            return
        dialog = ChatExportDialog(self, mw, mw.chat_display_name(chat),
                                  lambda *args, **more: self._export_chat(chat, *args, **more))
        try:
            dialog.ShowModal()
        finally:
            dialog.Destroy()

    def _export_chat(self, chat, title, path, days, stopped, progress):
        """The whole export, on a worker thread: what to say when it cannot be
        done, as a key, or the ExportResult. Raises what write_export() does."""
        mw = self.main_window
        jid = chat.get("remoteJid", "")
        # Asked now: another device can turn the setting on at any moment.
        problem = chat_export.privacy_problem(fetch_contact_details(mw, jid), jid.endswith("@g.us"))
        if problem:
            return problem
        guard = PendingDeleteGuard(mw)
        start, end = days or (0, None)
        messages = chat_export.stored_messages(
            guard.reading(mw.db.get_export_page), mw.db.decrypt_message_json, guard.hides,
            self._history_storage_jids(jid), start, end)
        header = mw.i18n.t("chat_export_header").format(name=title, app_name=mw.app_name)
        return chat_export.write_export(
            path, header, messages, self._chat_export_lines(chat), exported=self._is_chat_export_row,
            temporary_from=chat_export.temporary_since(chat),
            # The vault can close, or WinZapp end, in the middle.
            stopped=lambda: (stopped() or getattr(mw, "_shutting_down", False)
                             or mw.is_chat_hidden_by_vault(jid)),
            progress=progress)

    def _chat_export_lines(self, chat):
        """The function that writes each line. It keeps the names it finds: a
        chat of a hundred thousand messages has few people in it."""
        senders, people = {}, {}
        unknown = self.main_window.i18n.t("unknown_contact")

        def sender_of(message):
            key = message.get("key") or {}
            # Everything _summary_sender() reads of a message: an imported one has
            # no participant, only the name it came with.
            who = (bool(key.get("fromMe")), key.get("participant") or "",
                   message.get("pushName") or "", key.get("remoteJidAlt") or "")
            if who not in senders:
                senders[who] = self._summary_sender(message, chat) or unknown
            return senders[who]

        def name_of(jid, source=None):
            """Somebody mentioned, or in a notice. Nobody is asked about: this
            goes through the whole history, not the rows of a screen."""
            who = (jid, (source or {}).get("pushName") or "")
            if who not in people:
                name = self._get_participant_name(jid, source, resolve_missing=False)
                # The digits of an @lid are no name, nor a number.
                nameless = jid.endswith("@lid") and name == jid.rsplit("@", 1)[0]
                people[who] = unknown if nameless else name or unknown
            return people[who]

        def line(message):
            text = self._chat_export_text(message, name_of)
            if not text:
                return ""
            try:
                # A notice says who did it; a call does not (_render_message_line).
                notice = self._is_system_event(message) and not is_call_log(message)
                sender = "" if notice else sender_of(message)
            except Exception as error:
                logging.warning("[chat_export] a sender was not readable: %s", type(error).__name__)
                sender = unknown
            return chat_export.export_line(message, sender, text)

        return line

    def _is_chat_export_row(self, message) -> bool:
        """A row of the messages list that the file may hold."""
        try:
            return self._is_displayable_message(message) and chat_export.is_exported(message)
        except Exception as error:
            logging.warning("[chat_export] a record was not readable: %s", type(error).__name__)
            return False

    def _chat_export_text(self, message, name_of) -> str:
        """What the row of *message* says, without the preview of its links."""
        try:
            plain = ("" if message.get(RECOVERED_FROM_QUOTE)
                     else self._message_text_with_names(message, name_of))
            if has_binary_signature(plain):
                plain = ""          # a picture sent as text: the row names it instead
            return (plain or self._get_message_content(message, name_of) or "").strip()
        except Exception as error:
            # One record that cannot be read does not cost the whole chat.
            logging.warning("[chat_export] a message was not readable: %s", type(error).__name__)
            return self.main_window.i18n.t("unsupported_message").format(
                app_name=self.main_window.app_name)
