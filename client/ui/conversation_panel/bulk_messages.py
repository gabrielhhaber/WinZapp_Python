"""BulkMessagesMixin — part of ConversationsPanel (see ui/conversation_panel/__init__.py).

Moved verbatim out of ui/conversations.py. Methods run with ``self`` bound to
the ConversationsPanel instance, so every attribute set in
ConversationsPanel.__init__/init_UI is available here.
"""

import logging
import os
import pyperclip
import threading
import wx
from ui.conversation_panel.bulk_copy_plan import split_copy_selection
from ui.conversation_panel.media_paths import _SAVEABLE_MESSAGE_TYPES
from core.message_content_feedback import has_text
from core.locale_format import get_datetime_format
from core.message_copy_format import (
    copy_asks_first, copy_fields_from_settings,
    format_copy_line)
from core.call_log import is_call_log
from core.copied_count import copied_messages_text
from core.save_location import resolve_save_dialog_folder


class BulkMessagesMixin:
    """Bulk actions on selected messages.
    """

    def _on_mass_copy_messages(self, event):
        """Copy every selected message to the clipboard.

        Text messages become one block, one line per message. Which fields a
        line holds and in what order is the user's copy format (Settings >
        Messages; asked first when "ask before copying" is on), by default
        "<date> <time> - <sender>: <text>". The date and time follow the
        Windows regional format, the active language's datetime_fmt being
        only the fallback when Windows cannot say.

        Documents, photos, videos and audio are copied as files (CF_HDROP), so
        one paste in Windows Explorer drops them all. A selection of both puts
        the text block and the files on the clipboard together: Explorer
        pastes the files, a text field pastes the text. Other message types
        (location, contact cards, polls, ...) are silently skipped, also those
        whose row a single Ctrl+C copies (bulk_copy_plan.py). Order follows
        _sorted_messages, not set iteration order, same as the other mass
        message actions."""
        if not self.selected_messages: return
        i18n = self.main_window.i18n
        selected = [
            m for m in self._sorted_messages
            if not self._is_separator(m)
            and m.get("key", {}).get("id") in self.selected_messages
        ]
        text_msgs, file_msgs = split_copy_selection(selected)
        fields = copy_fields_from_settings(self.main_window.settings)
        if text_msgs and copy_asks_first(self.main_window.settings):
            from ui.dialogs.copy_format_dialog import edit_copy_format
            fields = edit_copy_format(self, self.main_window)
            if fields is None:
                return
        datetime_format = get_datetime_format(i18n.t("datetime_fmt"))
        lines = []
        for m in text_msgs:
            text = self._message_text_with_names(m)
            if not has_text(text):
                continue
            sender = self._sender_label(m)
            ts = self._extract_timestamp(m)
            lines.append(format_copy_line(
                ts, sender, text, fields, datetime_format))

        if not lines and not file_msgs:
            self.main_window.output(i18n.t("copy_selected_nothing_to_copy"), interrupt=True)
            return

        copied_ids = list(self.selected_messages)
        if file_msgs:
            # Staging decrypts (and may download) files, so it runs off the
            # main thread and announces its own outcome.
            self.selected_messages.clear()
            self._refresh_message_rows_by_ids(copied_ids)
            self._start_bulk_copy_with_files("\n".join(lines), file_msgs)
            return

        try:
            pyperclip.copy("\n".join(lines))
        except Exception:
            self.main_window.output(i18n.t("msg_copy_error"), interrupt=True)
            return

        self.selected_messages.clear()
        self._refresh_message_rows_by_ids(copied_ids)
        self.main_window.output(
            copied_messages_text(len(lines), i18n.t, i18n.language), interrupt=True)

    def _mass_message_targets(self, flag: str, carrying: bool = False) -> "tuple[list, list]":
        """(messages to act on, all selected ids) for a mass message action.

        Targets are real messages in the current selection that don't already
        carry *flag* (or, with *carrying*, that do: the ones to undo it on).
        System events are filtered here rather than left to
        each single-message handler's own _reject_system_event_action guard,
        so a mixed selection doesn't announce "unavailable" once per system
        event. Order follows _sorted_messages, not set iteration order, same
        as every other mass message action.
        """
        targets = [
            m for m in self._sorted_messages
            if not self._is_separator(m)
            and not self._is_system_event(m)
            and m.get("key", {}).get("id") in self.selected_messages
            and bool(m.get(flag)) is carrying
        ]
        return targets, list(self.selected_messages)

    def _on_mass_star_messages(self, event):
        """Star selected unstarred messages in one sequential, verified job."""
        if not self.selected_messages: return
        i18n = self.main_window.i18n
        if getattr(self.main_window, "_star_sync_job", None) is not None:
            self.main_window.output(i18n.t("star_sync_running"), interrupt=True)
            return
        to_star, ids = self._mass_message_targets("starred")
        self.selected_messages.clear()
        if not to_star:
            # Everything selected was already starred (or was a system event).
            # Announcing success here told screen-reader users the action had
            # been applied when nothing happened at all.
            self._refresh_message_rows_by_ids(ids)
            self.main_window.output(i18n.t("mass_nothing_to_do"), interrupt=True)
            return

        jid = self.conversation.get("remoteJid", "") if self.conversation else ""
        # The whole selection, not just to_star: clearing selected_messages
        # above dropped the " selecionado" marker from every row in it.
        self._repaint_or_repopulate(ids)
        self._sync_message_stars(jid, to_star, True)

    def _on_mass_pin_messages(self, event):
        """Pin every not-yet-pinned selected message (see _mass_set_pinned)."""
        self._mass_set_pinned(True)

    def _on_mass_unpin_messages(self, event):
        """Unpin every pinned selected message (see _mass_set_pinned)."""
        self._mass_set_pinned(False)

    def _selection_all_pinned(self) -> bool:
        """True when there is a selection and every real message in it is
        pinned: Ctrl+Shift+P then unpins them instead of pinning."""
        to_pin, _ids = self._mass_message_targets("pinInChat")
        pinned, _ids = self._mass_message_targets("pinInChat", carrying=True)
        return bool(self.selected_messages) and bool(pinned) and not to_pin

    def _mass_set_pinned(self, pin: bool):
        """Pin (or unpin) the selected messages via WhatsApp's own
        message-pin feature (visible to everyone in the chat, unlike star).

        Applies the optimistic update to the whole batch and repaints once.
        The server calls additionally run on
        ONE background thread, sequentially, and their failures are collected
        into a single rollback + a single dialog reporting the count —
        _on_menu_pin_message() starts a thread per message and pops its own
        blocking wx.MessageBox per rejection, so pinning a selection the
        server refuses used to fire N concurrent requests at the local
        WPPConnect server and then stack N modal dialogs, one per message.
        (Same failure mode c518cce fixed for posting several files as status.)
        """
        if not self.selected_messages: return
        i18n = self.main_window.i18n
        to_pin, ids = self._mass_message_targets("pinInChat", carrying=not pin)
        jid = self.conversation.get("remoteJid", "") if self.conversation else ""
        channel = jid.endswith("@newsletter")
        if channel:
            # Only a channel's owner and admins pin its updates, through the
            # channel's own write (channel_conversation.py).
            to_pin = [m for m in to_pin if self._can_pin_channel_update(m)]
        self.selected_messages.clear()
        if not to_pin:
            self._refresh_message_rows_by_ids(ids)
            self.main_window.output(i18n.t("mass_nothing_to_do"), interrupt=True)
            return

        if not jid:
            self._refresh_message_rows_by_ids(ids)
            return

        for m in to_pin:
            m["pinInChat"] = pin
        self._pinned_messages_state_changed(to_pin, jid)
        self._persist_message_local_flags(jid, to_pin)
        self.main_window._schedule_save()
        self._repaint_or_repopulate(ids)   # see _on_mass_star_messages on `ids`
        self.main_window.output(
            i18n.t("success_pin_bulk") if pin else i18n.t("success_unpin_bulk"),
            interrupt=True)

        # Keys are copied now: the message dicts can be replaced underneath us
        # by a resync while the requests are still in flight.
        pending = [(m, dict(m.get("key", {}))) for m in to_pin]
        total   = len(pending)
        job = self._begin_pinned_message_write(jid)

        def _do(j=jid, items=pending, n=total):
            failed = []
            for m, k in items:
                try:
                    ok = (self._write_channel_pin(j, m, pin) if channel
                          else self.main_window.pin_message(j, k, pin))
                except Exception as exc:
                    logging.warning("[_mass_set_pinned] pin=%s raised for %s: %s", pin,
                                    k.get("id", ""), exc)
                    ok = False
                if not ok:
                    failed.append(m)
            if failed:
                wx.CallAfter(self._on_mass_pin_failed, failed, j, n, pin)
            wx.CallAfter(self._finish_pinned_message_write, job)

        threading.Thread(target=_do, daemon=True, name="bulk_messages-mass_set_pinned").start()

    def _on_mass_pin_failed(self, failed: list, jid: str, total: int, attempted_pin=True):
        """Roll back the optimistic pins the server rejected, all at once
        (main thread) — one repaint and one dialog carrying the count, rather
        than _on_pin_message_failed()'s per-message repaint + modal."""
        for m in failed:
            m["pinInChat"] = not attempted_pin
        self._pinned_messages_state_changed(failed, jid)
        self._persist_message_local_flags(jid, failed)
        self.main_window._schedule_save()
        if (self.conversation or {}).get("remoteJid") == jid:
            self._repaint_or_repopulate([m.get("key", {}).get("id", "") for m in failed])
        i18n = self.main_window.i18n
        wx.MessageBox(
            (i18n.t("pin_message_failed") if attempted_pin
             else i18n.t("unpin_message_failed")) + f" ({len(failed)}/{total})",
            i18n.t("pin_message" if attempted_pin else "unpin_message").replace("&", ""),
            wx.OK | wx.ICON_WARNING,
        )

    def _on_mass_forward_messages(self, event):
        if not self.selected_messages: return
        msgs_to_forward = []
        for m in self._sorted_messages:
            if not self._is_separator(m) and m.get("key", {}).get("id") in self.selected_messages:
                msgs_to_forward.append(m)
        if msgs_to_forward:
            self._on_menu_forward(msgs_to_forward[0], msgs_list=msgs_to_forward)
        forwarded_ids = list(self.selected_messages)
        self.selected_messages.clear()
        self._refresh_message_rows_by_ids(forwarded_ids)
        self.main_window.output(self.main_window.i18n.t("unselected"), interrupt=True)

    def _on_mass_save_messages(self, event):
        if not self.selected_messages: return
        i18n = self.main_window.i18n
        msgs = []
        for msg_id in list(self.selected_messages):
            msg = next((m for m in self._sorted_messages if not self._is_separator(m) and m.get("key", {}).get("id") == msg_id), None)
            if msg and not self._is_separator(msg) and msg.get("messageType", "") in _SAVEABLE_MESSAGE_TYPES:
                msgs.append(msg)

        if not msgs:
            self.main_window.output(i18n.t("save_as_nothing_to_save_bulk"), interrupt=True)
            return

        with wx.DirDialog(
            self,
            i18n.t("select_folder_dialog_title"),
            defaultPath=resolve_save_dialog_folder(self.main_window.settings),
            style=wx.DD_DEFAULT_STYLE,
        ) as dlg:
            if dlg.ShowModal() != wx.ID_OK:
                return
            target_dir = dlg.GetPath()
        # A folder, not a file — join a name so dirname() lands on the folder
        # the user actually picked rather than on its parent.
        self.main_window.remember_save_folder(os.path.join(target_dir, "x"))

        # Resolve filenames up front and dedupe within this batch so two
        # messages that would otherwise collide (e.g. same original name)
        # don't clobber each other on disk.
        used_names = set()
        for msg in msgs:
            default_file = self._resolve_media_filename(msg)
            base, ext = os.path.splitext(default_file)
            candidate = default_file
            n = 1
            while candidate.lower() in used_names or os.path.isfile(os.path.join(target_dir, candidate)):
                candidate = f"{base}_{n}{ext}"
                n += 1
            used_names.add(candidate.lower())
            save_path = os.path.join(target_dir, candidate)
            threading.Thread(target=self._save_message_media, args=(msg, save_path), daemon=True, name="bulk_messages-save_message_media").start()

        saved_ids = list(self.selected_messages)
        self.selected_messages.clear()
        self._refresh_message_rows_by_ids(saved_ids)

    def _on_mass_delete_messages(self, event):
        """Delete the selected messages with the common flow (delete_flow.py):
        one dialog for the whole selection."""
        i18n = self.main_window.i18n
        if not self.selected_messages:
            return
        by_id = {m.get("key", {}).get("id"): m for m in self._sorted_messages
                 if not self._is_separator(m)}
        msgs = [by_id[i] for i in self.selected_messages if i in by_id]
        # A selected call record takes no part in a mass action (it can still
        # be deleted on its own from its context menu).
        skipped_calls = sum(1 for m in msgs if is_call_log(m))
        msgs = [m for m in msgs if not is_call_log(m)]
        if not msgs:
            self.selected_messages.clear()
            if skipped_calls:
                # Never a silent no-op for a screen-reader user.
                self.main_window.output(i18n.t("call_log_action_unavailable"), interrupt=True)
            return
        if not self._delete_messages(msgs):
            return
        # The whole selection, not just the rows that went away: the ", selected"
        # suffix lives in the ROW TEXT (append_selected_marker()), and clearing
        # selected_messages does not rewrite it. A row that stayed (its revoke
        # is pending or failed) would otherwise read ", selected" forever while
        # every mass-action shortcut answered "nothing selected".
        still_marked = list(self.selected_messages)
        self.selected_messages.clear()
        if still_marked:
            self._refresh_message_rows_by_ids(still_marked)
