"""The virtual buffer's quick composer and voice keys (issue #1037).

Every key here acts on the Messages buffer's chat, which is the open chat
(``conversations_panel.conversation``), from whatever program has the focus:

* Send message / Reply open a small dialog of their own; Enter sends through
  the panel's text-send path (``_queue_text_message``), Escape closes, and
  either way the focus goes back to the program that had it.
* The voice keys call the recording panel's own methods and say what
  happened (``core/virtual_buffer_compose.py``); the panel's sounds stay.

A message sent from the composer is followed to its end: delivered, it plays
the sent sound even when its row is not on screen to play it; refused, it
says "Message not sent", which the panel would otherwise only show on a row.
"""

import threading
import wx

from core import virtual_buffer_compose as vbc
from core.dialog_foreground import (
    _FRONT_DELAY_MS, bring_modal_to_front, force_foreground, foreground_window,
    renotify_focus,
)
from ui.accessible import split_mnemonic


def _quick_composer(label: str, i18n, before_close, spelling, mentions=None):
    from ui.dialogs.quick_composer import QuickComposerDialog
    return QuickComposerDialog(label, i18n, before_close, spelling, mentions)


def _front_again(dialog):
    bring_modal_to_front(dialog, topmost=True)
    renotify_focus(dialog)


class VirtualBufferComposeMixin:
    # The dialog's maker, a seam for tests (none may open a window).
    _quick_composer_factory = staticmethod(_quick_composer)

    # ── Quick composer ───────────────────────────────────────────────────────

    def _virtual_buffer_compose(self, action: str):
        panel = self.conversations_panel
        if self._virtual_buffer_dialog_forward():
            return
        if panel._no_conversation_open_announced() or self._virtual_buffer_send_refused():
            return
        quoted = None
        if action == "reply":
            quoted = self._virtual_buffer_reply_target()
            if quoted is None:
                self._virtual_buffer_speak(self.i18n.t("virtual_buffer_no_message"))
                return
            if panel._reply_refused(quoted):
                return
            label = panel._reply_label(quoted)
        else:
            label = panel._compose_label()
        self._virtual_buffer_show_composer(label, panel.conversation, quoted)

    def _virtual_buffer_send_refusal(self):
        """Why the open chat takes nothing from this user (the i18n key the
        chat's own label shows), or None: a channel they do not run, a group
        where only admins send."""
        panel = self.conversations_panel
        conversation = panel.conversation or {}
        jid = conversation.get("remoteJid", "")
        if jid.endswith("@newsletter") and not panel._channel_admin(jid):
            return "channel_read_only"
        # The chats map holds the latest metadata (a sync replaces the dict),
        # as the composer's own permission refresh reads it.
        latest = getattr(self, "chats", {}).get(jid) or conversation
        if jid.endswith("@g.us") and self._is_group_send_restricted(latest):
            return "group_admins_only"
        return None

    def _virtual_buffer_send_refused(self) -> bool:
        """True (and says why) before a composer opens or a recording
        starts in a chat that would refuse what they make."""
        key = self._virtual_buffer_send_refusal()
        if key:  # a field label: its Alt letter is not spoken
            self._virtual_buffer_speak(split_mnemonic(self.i18n.t(key))[0])
        return bool(key)

    def _virtual_buffer_reply_target(self):
        """The message under the Messages buffer's cursor, or None when it is
        not one a reply can quote (a separator, a message still sending)."""
        panel = self.conversations_panel
        _rows, row = self._virtual_buffer_cursor("messages")
        if row is None or row >= len(panel._sorted_messages):
            return None
        msg = panel._sorted_messages[row]
        if (not isinstance(msg, dict) or not msg.get("key") or msg.get("_local_pending")
                or msg.get("_send_failed") or msg.get("_send_unconfirmed")):
            return None  # its id is still a local one WhatsApp cannot quote
        return msg

    def _virtual_buffer_dialog_forward(self) -> bool:
        """A dialog of the buffer's keys is open (the composer, the link
        list): a second press hands it the focus again. True when one is."""
        open_dialog = getattr(self, "_virtual_buffer_dialog", None)
        if open_dialog is None:
            return False
        bring_modal_to_front(open_dialog, topmost=True)
        return True

    def _virtual_buffer_show_dialog(self, make, read):
        """Show the dialog ``make(give_back)`` builds modally in front of the
        program in use; *give_back* hands that program the focus again, for
        the dialog to call as it closes. Returns (``read(dialog)`` after OK,
        else None; the window that had the foreground)."""
        previous = foreground_window()
        # What the dialog's own controls say is read by the screen reader;
        # nothing said while it is open is an answer to the key any more.
        self._virtual_buffer_answering = False
        # The focus goes back while the dialog is still in front: hidden as
        # the active window, it would hand the activation to the main
        # window, which NVDA then announced.
        dialog = make(lambda: previous and force_foreground(previous))
        self._virtual_buffer_dialog = dialog
        value = None
        try:
            # Opened over another program's window, it has to take the
            # foreground at once, while the hotkey's right to it lasts: a
            # raise only 200 ms later left it behind Notepad (VM, NVDA). The
            # later one is for a dialog not yet shown at the first, and says
            # the field again: its focus came before the foreground.
            wx.CallAfter(bring_modal_to_front, dialog, topmost=True)
            wx.CallLater(_FRONT_DELAY_MS, _front_again, dialog)
            if dialog.ShowModal() == wx.ID_OK:
                value = read(dialog)
        finally:
            self._virtual_buffer_dialog = None
            dialog.Destroy()
        # Back to answering the key: what follows is said from the program.
        self._virtual_buffer_answering = True
        return value, previous

    def _virtual_buffer_show_composer(self, label: str, conversation, quoted):
        mentions_source = self._quick_composer_mentions(conversation)
        try:
            result, previous = self._virtual_buffer_show_dialog(
                lambda give_back: self._quick_composer_factory(
                    label, self.i18n, give_back, self._quick_composer_spelling(),
                    mentions_source),
                lambda d: (
                    d.text(),
                    *(d.mentions() if callable(getattr(d, "mentions", None)) else ([], {})),
                ))
        finally:
            if mentions_source is not None and mentions_source.subscribe is not None:
                mentions_source.subscribe(None)
        if result:
            text, mentions, mention_names = result
            if text:
                self._virtual_buffer_send_text(
                    text, conversation, quoted,
                    mentions=mentions, mention_names=mention_names)
        if previous:
            force_foreground(previous)

    def _quick_composer_mentions(self, conversation):
        """Participant source for group @mention suggestions in the quick
        composer, or None when the open chat is not a group."""
        jid = (conversation or {}).get("remoteJid", "")
        if not jid.endswith("@g.us"):
            return None
        from ui.dialogs.quick_composer import MentionSource
        panel = self.conversations_panel
        fetched = False

        def fetch_if_empty():
            nonlocal fetched
            if fetched or getattr(panel, "_group_participants_cache", None):
                return
            fetched = True
            threading.Thread(
                target=panel._fetch_group_participants,
                args=(jid,),
                daemon=True,
            ).start()

        def subscribe(callback):
            panel._on_group_participants_updated = callback

        return MentionSource(
            participants=lambda: list(getattr(panel, "_group_participants_cache", None) or ()),
            fetch_if_empty=fetch_if_empty,
            normalize_jid=getattr(self, "_normalize_jid", lambda item: item),
            speak=getattr(self, "output", self._virtual_buffer_speak),
            main_window=self,
            subscribe=subscribe,
        )

    def _quick_composer_spelling(self):
        """(checker, enabled) for the composer: spelling as in the message
        field, in the interface language, following the same setting."""
        from core.spell_checker import WindowsSpellChecker
        checker = WindowsSpellChecker(
            language=self.settings.get("general", {}).get("language"),
            on_error=self.spelling_error_sound.play)
        return checker, self.conversations_panel._spell_check_enabled

    def _virtual_buffer_send_text(self, text: str, conversation, quoted,
                                  mentions=(), mention_names=None):
        panel = self.conversations_panel
        jid = (conversation or {}).get("remoteJid", "")
        current_jid = (panel.conversation or {}).get("remoteJid", "")
        # Background sync (_refresh_open_conversation_after_sync) replaces
        # panel.conversation with a fresh dict for the same chat; compare JIDs
        # rather than dict identity so a routine sync doesn't abort the send.
        same_chat = panel.conversation is conversation or (
            bool(jid) and bool(current_jid) and (
                current_jid == jid
                or (hasattr(self, "_chat_jids_equivalent")
                    and self._chat_jids_equivalent(current_jid, jid))
            )
        )
        if not jid or not same_chat or self._virtual_buffer_send_refusal():
            # The chat closed or changed while the composer was open, or the
            # user lost the right to post in it meanwhile.
            self._virtual_buffer_speak(self.i18n.t("virtual_buffer_message_not_sent"))
            return
        target_jid = current_jid or jid
        if not self.ensure_meta_ai_terms(target_jid):
            return
        text = panel._text_with_trailing_emoticon(text)
        if mentions:
            api_text, mentioned = panel._build_mention_payload(
                text, mentions=mentions, display_names=mention_names)
            local_id = panel._queue_text_message(
                text, target_jid, api_text=api_text, mentioned=mentioned,
                quoted=quoted, draft_mentions=list(mentions),
                draft_mention_names=dict(mention_names or {}))
        else:
            local_id = panel._queue_text_message(text, target_jid, quoted=quoted)
        if not hasattr(self, "_virtual_buffer_sends"):
            self._virtual_buffer_sends = set()
        self._virtual_buffer_sends.add(local_id)

    def _virtual_buffer_send_settled(self, local_id: str, outcome: str) -> bool:
        """A send's outcome ("sent", "failed", "unconfirmed") for the
        composer's messages; True when it said so itself and the caller's own
        announcement is to be skipped. False for any other message."""
        sends = getattr(self, "_virtual_buffer_sends", None)
        if not sends or local_id not in sends:
            return False
        sends.discard(local_id)
        if outcome == "sent":
            panel = self.conversations_panel
            on_screen = any(isinstance(m, dict) and m.get("_local_id") == local_id
                            for m in panel._sorted_messages)
            # The panel plays it only for a row it shows; the played set says
            # it did (the echo found the row, then the user switched chats).
            played = local_id in (getattr(panel, "_played_sent_local_ids", None) or ())
            if not on_screen and not played:
                self.message_sent_sound.play()
            return False
        key = ("virtual_buffer_message_not_sent" if outcome == "failed"
               else "message_send_unconfirmed")
        self._virtual_buffer_speak(self.i18n.t(key))
        return True

    # ── Voice message ────────────────────────────────────────────────────────

    def _virtual_buffer_voice(self, action: str):
        panel = self.conversations_panel
        if panel._no_conversation_open_announced():
            return
        before = vbc.voice_state(panel)
        if (action == "start_recording" and not before.recording
                and self._virtual_buffer_send_refused()):
            return
        if action == "start_recording":
            if not before.recording:
                # A failure is said: a message box would take the focus
                # from the program in use and leave it in WinZapp.
                panel._start_voice_recording(report=self._virtual_buffer_speak)
        elif before.recording:
            {
                "pause_recording": panel._toggle_pause_recording,
                "play_preview": panel._toggle_play_recorded_audio,
                "discard_recording": panel._discard_voice_message,
                "send_voice": panel._send_voice_message,
            }[action](None)
        key = vbc.voice_status(action, before, vbc.voice_state(panel))
        if key:
            self._virtual_buffer_speak(self.i18n.t(key))
