"""What the open conversation tells the main window's status bar (issue #1162).

One read-only method, ``status_bar_context()``, that returns only what is
known right now. A value that is not known (no group size yet, no search, no
recording) is absent from the dict, so the bar leaves its item out instead of
guessing.
"""
from core.utils import effective_unread_count


class StatusBarContextMixin:
    def status_bar_context(self) -> dict:
        conversation = getattr(self, "conversation", None)
        if not conversation:
            return {}
        values = {}
        jid = conversation.get("remoteJid") or ""
        messages = [m for m in (getattr(self, "_sorted_messages", None) or [])
                    if not self._is_separator(m)]
        values["chat_loaded"] = len(messages)
        chat = self.main_window.chats.get(jid) if jid else None
        if isinstance(chat, dict):
            values["chat_unread"] = effective_unread_count(chat)
        # The explicit selection the group actions work on, not the row the
        # list control highlights under the focus (GetSelectedItemCount() is 1
        # for any focused row): only messages still in the list count.
        chosen = getattr(self, "selected_messages", None)
        if chosen:
            loaded = {(m.get("key") or {}).get("id") for m in messages}
            values["chat_selected"] = len(chosen & loaded)
        group = getattr(self, "_group_size_known", None)
        if jid.endswith("@g.us") and group and group[0] == jid:
            values["participants"] = group[1]
        try:
            if self._search_panel.IsShown() and self._search_field.GetValue().strip():
                values["search_results"] = len(self._search_results)
        except Exception:
            pass
        seconds = self.recording_seconds()
        if seconds is not None:
            values["recording_seconds"] = seconds
        try:
            progress = self.audio_progress_seconds()
        except Exception:
            progress = None
        if progress:
            values["playback"] = progress
            values["playback_state"] = self.audio_playback_status()
        return values

    def recording_seconds(self):
        """Seconds of audio captured by the voice message being recorded, or
        None when none is (or when the mixed system-audio recording, whose
        frames are not a plain microphone stream, is the one running)."""
        if not getattr(self, "_is_recording", False):
            return None
        if getattr(self, "_recording_system_audio", False):
            return None
        rate = getattr(self, "_recording_actual_rate", 0) or 0
        channels = getattr(self, "_recording_actual_ch", 0) or 0
        if rate <= 0 or channels <= 0:
            return None
        # Both capture paths record 16-bit samples (paInt16 / dtype int16): 2 bytes.
        frames = list(getattr(self, "_recording_frames", None) or [])
        return int(sum(len(frame) for frame in frames) / (rate * channels * 2))
