"""MessageSearchMixin — part of ConversationsPanel (see ui/conversation_panel/__init__.py).

Moved verbatim out of ui/conversations.py. Methods run with ``self`` bound to
the ConversationsPanel instance, so every attribute set in
ConversationsPanel.__init__/init_UI is available here.
"""

from ui.shortcut_bindings import command_key_event
import logging
import threading

import wx
from core import history_search
from core.debounce import SEARCH_DEBOUNCE_MS, Debouncer
from core.call_log import is_call_log
from core.message_labels import message_label
from core.pending_delete_reads import PendingDeleteGuard
from core.utils import normalize_for_search
from ui.conversation_panel.chat_list_selection import is_inside


class MessageSearchMixin:
    """Searching inside the open conversation (Ctrl+Shift+F).
    """

    # ── Ctrl+Shift+F: search in conversation ───────────────────────────────

    def _on_accel_open_search(self, event):
        self._on_open_search(event)

    def _on_open_search(self, event):
        self._search_panel.Show()
        self._search_open_btn.Hide()
        self.conversation_panel.Layout()
        self._search_field.SetFocus()

    def _on_close_search(self, event):
        self._search_panel.Hide()
        self._search_open_btn.Show()
        self._search_results = []
        self._search_result_idx = -1
        self._cancel_stored_search()
        self._search_field.SetValue("")
        self.conversation_panel.Layout()
        self.messages_list.SetFocus()

    def _escape_clears_message_search_enabled(self) -> bool:
        """Settings > User Interface > Chats, "Esc clears the search in the
        active chat" (default on)."""
        return bool(self.main_window.settings.get("user_interface", {}).get(
            "escape_clears_message_search", True
        ))

    def _clear_message_search_on_escape(self) -> bool:
        """Esc inside an open conversation while the message search bar is up:
        clear the search and close the bar instead of closing the chat.
        Returns False, doing nothing, when the option is off or no search is
        open, so Esc closes the conversation as before. Focus stays where it
        was (composer, a button...) unless it was inside the bar itself, which
        is about to disappear: then it goes back to the messages list."""
        if not self._escape_clears_message_search_enabled():
            return False
        if not (hasattr(self, "_search_panel") and self._search_panel.IsShown()):
            return False
        focus = wx.Window.FindFocus()
        in_bar = is_inside(focus, self._search_panel)
        self._on_close_search(None)
        if not in_bar and focus is not None:
            focus.SetFocus()
        self.main_window.output(
            self.main_window.i18n.t("message_search_cleared"), interrupt=True)
        return True

    def _message_search_text(self, msg) -> str:
        """The part of a message row that searching should actually look at.

        Not the rendered row: _render_message_line() also appends delivery
        status, the timestamp, "Editada"/"Encaminhada", and the reaction
        summary. Searching that string made every decoration a false match —
        reported live for "reproduz", which hit every played voice message
        through its "Reproduzida" status, but "editada", "encaminhada", a
        date, or a reaction label would all have done the same.

        What stays is what a user would call content: who wrote it, the text
        or media description itself, and — when the message is a reply — who
        was quoted and what the quote says. That last part is deliberate: a
        reply can quote a message that scrolled out of the loaded history, so
        the quote is sometimes the only copy of those words in the list.
        """
        parts = []
        if not self._is_system_event(msg) or is_call_log(msg):
            parts.append(self._sender_label(msg))
        parts.append(self._get_message_content(msg) or "")
        parts.append(message_label(msg))
        ctx = self._get_context_info(msg)
        if ctx:
            # The bare name, never the "respondendo a {name}" phrasing around
            # it — that wording is decoration and would match on its own.
            parts.append(self._get_quoted_sender(ctx, msg) or "")
            parts.append(self._get_quoted_preview(ctx.get("quotedMessage") or {}) or "")
        return " ".join(p for p in parts if p)

    def _on_search_text_changed(self, event):
        # Scanning every loaded message on each keystroke blocked the UI
        # thread (and the screen reader): run once typing pauses. Enter
        # (next/previous) flushes a pending scan first.
        query = self._search_field.GetValue()
        self._cancel_stored_search()
        if not query.strip():
            self._message_search_debouncer().cancel()
            self._run_message_search()
            return
        self._message_search_debouncer().call()

    def _message_search_debouncer(self):
        debouncer = getattr(self, "_message_search_debounce", None)
        if debouncer is None:
            debouncer = Debouncer(SEARCH_DEBOUNCE_MS, self._run_message_search, wx.CallLater)
            self._message_search_debounce = debouncer
        return debouncer

    def _flush_message_search(self):
        debouncer = getattr(self, "_message_search_debounce", None)
        if debouncer is not None:
            debouncer.flush()

    def _run_message_search(self):
        try:
            query = self._search_field.GetValue()
        except RuntimeError:  # the panel was destroyed with a timer pending
            return
        self._cancel_stored_search()
        self._search_stored_messages = {}
        if not query.strip():
            self._search_results = []
            self._search_result_idx = -1
            return
        # Read the setting per search, not once at startup: changing it in
        # Settings takes effect on the very next keystroke.
        fold = self.main_window._search_normalization_mode()
        qlow = normalize_for_search(query, fold)
        # Store message IDs, not raw row indices: _sorted_messages can be
        # mutated (a new message arrives, more history is paginated in, a
        # message is deleted) between when the query runs and when the user
        # actually jumps to a result, which silently sent "next result" to
        # whatever unrelated row now sits at that same index. Messages with
        # no id (essentially never, in practice) are skipped rather than
        # matched by an ambiguous empty key.
        loaded = [
            (msg.get("key", {}).get("id", ""), history_search.message_timestamp(msg))
            for msg in self._sorted_messages
            if not self._is_separator(msg)
            and msg.get("key", {}).get("id")
            and qlow in normalize_for_search(self._message_search_text(msg), fold)
        ]
        self._search_loaded_hits = loaded
        self._search_results = history_search.merge_chat_results(loaded, [])
        self._start_stored_search(query, fold)
        self._search_result_idx = -1

    # ── the rest of the chat, straight from the database ───────────────────

    def _cancel_stored_search(self):
        """Stop the scan of the stored history that the last query started."""
        event = getattr(self, "_stored_search_cancel", None)
        if event is not None:
            event.set()
        self._stored_search_cancel = None

    def _start_stored_search(self, query, fold):
        """Search the chat's stored messages too, not only the rows on screen:
        a long chat loads a page at a time, and the person expects every
        match, however old, as WhatsApp gives. Runs off the window's thread;
        _add_stored_search_hits() merges what it finds."""
        db = getattr(self.main_window, "db", None)
        remote_jid = (self.conversation or {}).get("remoteJid", "")
        words = history_search.query_words(query, fold)
        if db is None or not remote_jid or not words:
            return
        if hasattr(self, "_history_storage_jids"):
            storage_jids = self._history_storage_jids(remote_jid)
        else:
            storage_jid_single = self._history_storage_jid(remote_jid)
            storage_jids = [storage_jid_single] if storage_jid_single else []
        if not storage_jids:
            return
        storage_target = storage_jids[0] if len(storage_jids) == 1 else tuple(storage_jids)
        cancel = threading.Event()
        self._stored_search_cancel = cancel

        guard = PendingDeleteGuard(self.main_window)

        @guard.reading
        def read_page(before, size):
            return db.get_message_rows_page(before, size, storage_target)

        def work():
            try:
                hits = history_search.scan_chat(
                    read_page, db.decrypt_message_json, words, mode=fold,
                    cancelled=cancel.is_set, is_deleted=guard.hides)
            except Exception as exc:
                logging.warning("[message_search] stored scan failed: %s", type(exc).__name__)
                return
            if not cancel.is_set():
                wx.CallAfter(self._add_stored_search_hits, cancel, remote_jid, hits)

        try:
            threading.Thread(target=work, daemon=True, name="winzapp-chat-search").start()
        except Exception:
            self._stored_search_cancel = None

    def _add_stored_search_hits(self, cancel, remote_jid, hits):
        """On the window's thread: add the stored matches to the results, unless
        the query changed or the conversation closed meanwhile. The result being
        read keeps its place."""
        if (cancel.is_set() or cancel is not getattr(self, "_stored_search_cancel", None)
                or (self.conversation or {}).get("remoteJid", "") != remote_jid):
            return
        stored, self._search_stored_messages = [], {}
        for hit in hits:
            msg = hit.message
            mid = (msg.get("key") or {}).get("id")
            if mid and self._is_displayable_message(msg):
                stored.append((mid, hit.timestamp))
                self._search_stored_messages[mid] = msg
        current = (self._search_results[self._search_result_idx]
                   if 0 <= self._search_result_idx < len(self._search_results) else None)
        self._search_results = history_search.merge_chat_results(
            getattr(self, "_search_loaded_hits", []), stored)
        self._search_result_idx = (
            self._search_results.index(current) if current in self._search_results else -1)

    def _on_search_key_down(self, event):
        event = command_key_event(self, 'search', event)
        key   = event.GetKeyCode()
        shift = event.ShiftDown()
        if key in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER):
            if shift:
                self._on_search_prev(None)
            else:
                self._on_search_next(None)
        else:
            event.Skip()

    def _on_search_next(self, event):
        self._flush_message_search()
        i18n = self.main_window.i18n
        if not self._search_results:
            self.main_window.output(i18n.t("search_no_results"), interrupt=True)
            return
        self._search_result_idx = (self._search_result_idx + 1) % len(self._search_results)
        self._jump_to_search_result()

    def _on_search_prev(self, event):
        self._flush_message_search()
        i18n = self.main_window.i18n
        if not self._search_results:
            self.main_window.output(i18n.t("search_no_results"), interrupt=True)
            return
        self._search_result_idx = (self._search_result_idx - 1) % len(self._search_results)
        self._jump_to_search_result()

    def _jump_to_search_result(self):
        i18n = self.main_window.i18n
        idx = -1
        # Resolve the stored message ID to its CURRENT row. Drop any result
        # whose message is no longer present (paginated out, deleted) instead
        # of silently focusing whatever unrelated row now sits at a stale
        # index.
        while self._search_results:
            if not (0 <= self._search_result_idx < len(self._search_results)):
                self._search_result_idx = 0
            msg_id = self._search_results[self._search_result_idx]
            idx = next(
                (i for i, m in enumerate(self._sorted_messages)
                 if m.get("key", {}).get("id") == msg_id),
                -1,
            )
            if idx < 0:
                stored = getattr(self, "_search_stored_messages", {}).get(msg_id)
                if stored is not None:
                    # Older than the loaded history: bring it in, as a pinned
                    # message that far back is brought in.
                    idx = self._resident_message_index(stored)
            if idx >= 0:
                break
            del self._search_results[self._search_result_idx]
            idx = -1

        if idx < 0:
            self.main_window.output(i18n.t("search_no_results"), interrupt=True)
            return

        total = len(self._search_results)
        self.messages_list.Focus(idx)
        self.messages_list.Select(idx, True)
        self.messages_list.EnsureVisible(idx)
        ann = i18n.t("search_result").format(
            current=self._search_result_idx + 1,
            total=total,
        )
        self.main_window.output(ann, interrupt=True)
