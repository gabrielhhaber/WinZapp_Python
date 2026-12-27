"""VirtualBufferSpeechMixin — part of MainWindow (see main_window/__init__.py).

The virtual buffer's background announcements (issue #1037). While it is on
and WinZapp is in the background, an incoming message is spoken and sounded
as it would be with the window in front (open chat vs other chat, Settings >
Speech honoured), instead of leaving it to a Windows toast. It keeps the
rules of a toast: no sound or speech during Windows Do Not Disturb (the toast,
when asked for, is left to Windows), and only as much as
Settings > General > Notifications > Background
notification content allows ("New message from X"
without the text, or the sound alone). Key answers are always spoken. The Cycle speech
mode key picks which messages that covers (``core/virtual_buffer_speech.py``).

The toast is shown too only when Settings > Accessibility asks for it, and
then silently: its sound and its words would repeat what was just heard.
What is silent anyway stays silent before this is reached: a chat muted in
WhatsApp (bar a reply or a mention), an archived one the Settings choice keeps
quiet, an old message.
"""

import core.quiet_hours as quiet_hours
from core import virtual_buffer_speech as vbs
from core.notification_manager import notification_content_level
from core.notification_burst import log_background_skip, notification_allowed
from core.notification_decision import BURST_LIMIT, DO_NOT_DISTURB, correlation_id


class VirtualBufferSpeechMixin:
    def _virtual_buffer_incoming(self, msg: dict, remote_jid: str, chat, body: str,
                                 locked: bool):
        """A message arriving with the window in the background. None while
        the buffer is off (the toast path carries on as ever); "done" when it
        is handled; "toast" when it was spoken and a silent toast is wanted."""
        if not self._virtual_buffer_enabled():
            return None
        tid = correlation_id(msg.get("key"))
        accessibility = self.settings.get("accessibility", {})
        mode = vbs.speech_mode(accessibility)
        if not vbs.mode_allows(mode, remote_jid.endswith("@g.us"),
                               lambda: self._is_reply_or_mention_of_me(msg, remote_jid)):
            log_background_skip(f"VIRTUAL_BUFFER_MODE_{str(mode).upper()}", tid)
            return "done"
        # Same burst limit as everywhere: sound, speech and toast alike.
        if not notification_allowed(self, remote_jid):
            log_background_skip(BURST_LIMIT, tid)
            return "done"
        level = notification_content_level(self.settings)
        banner = "toast" if accessibility.get("virtual_buffer_show_toasts", False) else "done"
        # Do Not Disturb silences WinZapp's own sound and speech only; the
        # banner, when asked for, is left to Windows as everywhere else.
        if quiet_hours.is_quiet_hours_active():
            log_background_skip(DO_NOT_DISTURB, tid)
            return "done" if level == "sound" else banner
        self._sound_and_speak_incoming(
            msg, remote_jid, chat, body, locked=locked,
            is_current_conv=self._is_open_conversation(remote_jid),
            speak=(lambda _text: None) if level == "sound" else self._virtual_buffer_say_incoming,
            show_body=level == "full")
        if level == "sound":
            return "done"  # sound only: no banner either
        return banner

    def _virtual_buffer_say_incoming(self, text: str):
        # Queued, not interrupting: the answer to a key the user just pressed
        # is not cut off by a message arriving.
        self.speak_output.output(text, interrupt=False, even_in_background=True)

    def _virtual_buffer_cycle_speech_mode(self):
        """The next speech mode, saved and said. Muted mutes incoming
        messages only: this answer, like every key's, is always spoken."""
        accessibility = self.settings.setdefault("accessibility", {})
        mode = vbs.next_speech_mode(vbs.speech_mode(accessibility))
        accessibility[vbs.SETTING_KEY] = mode
        self._schedule_save_settings(delay=0.5)
        self._virtual_buffer_speak(self.i18n.t(vbs.MODE_NAME_KEYS[mode]))
