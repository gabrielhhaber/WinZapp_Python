"""What the virtual buffer's voice keys say, from the recording panel's state.

The keys reuse the panel's own methods (start, pause, preview, discard,
send); those already play their sounds but say nothing, and some of them do
nothing at all in a state they refuse (a preview while recording, a pause
mid-way through a system-audio transition). Reading the state before and
after the call tells which happened, so the key can say it. Pure: the panel
is read through attributes only.
"""

from typing import NamedTuple


class VoiceState(NamedTuple):
    recording: bool
    paused: bool
    previewing: bool
    transition: bool


def voice_state(panel) -> VoiceState:
    """The recording panel's state, as far as the voice keys care."""
    session = getattr(panel, "_system_audio_session", None)
    return VoiceState(
        recording=bool(getattr(panel, "_is_recording", False)
                       or getattr(panel, "_recording_starting", False)),
        paused=bool(getattr(panel, "_recording_paused", False)),
        previewing=getattr(panel, "_recorded_audio_sound", None) is not None,
        transition=bool(session and session.get("transition")),
    )


def is_playable(msg) -> bool:
    """Whether the play key can play *msg*: a voice message or audio file."""
    return isinstance(msg, dict) and msg.get("messageType") == "audioMessage"


def voice_status(action: str, before: VoiceState, after: VoiceState):
    """The i18n key the *action* key speaks, or None to stay silent (the
    panel's sound already answered, or nothing changed and nothing is owed)."""
    if action == "start_recording":
        if before.recording:
            return "virtual_buffer_voice_already_recording"
        return "virtual_buffer_voice_recording" if after.recording else None
    if not before.recording:
        return "virtual_buffer_voice_not_recording"
    if action == "pause_recording":
        if after.transition and not before.transition:
            # A system-audio pause settles later; say where it is heading.
            paused = not before.paused
        elif after.paused != before.paused:
            paused = after.paused
        else:
            return None
        return "virtual_buffer_voice_paused" if paused else "virtual_buffer_voice_resumed"
    if action == "play_preview":
        if not before.paused:
            return "virtual_buffer_voice_pause_first"
        if after.previewing != before.previewing:
            return ("virtual_buffer_voice_preview_playing" if after.previewing
                    else "virtual_buffer_voice_preview_stopped")
        return None
    if action == "discard_recording":
        return None if after.recording else "virtual_buffer_voice_discarded"
    return None  # send_voice: voicemsg_send_sound says it
