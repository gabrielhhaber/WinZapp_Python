"""core/recording_silence.py, and the three places that ask it."""

from types import SimpleNamespace

import pytest

from core.recording_silence import silences_all_speech, suppresses_button_focus
from status_tab.status_voice import StatusVoiceMixin
from ui.conversation_panel.voice_recording import VoiceRecordingMixin

CASES = [
    (None, False, False),
    ({}, False, False),
    ({"speech_content": {"silence_while_recording": True}}, True, True),
    ({"accessibility": {"extended_sr_compat_enabled": False}}, False, True),
    ({"accessibility": {"extended_sr_compat_enabled": True}}, False, False),
]


@pytest.mark.parametrize("settings, silent, focus", CASES)
def test_the_rule(settings, silent, focus):
    assert silences_all_speech(settings) is silent
    assert suppresses_button_focus(settings) is focus


@pytest.mark.parametrize("mixin", [VoiceRecordingMixin, StatusVoiceMixin])
@pytest.mark.parametrize("settings, silent, focus", CASES)
def test_both_recorders_ask_it(mixin, settings, silent, focus):
    panel = SimpleNamespace(main_window=SimpleNamespace(settings=settings))
    assert mixin._voice_recording_silence_enabled(panel) is silent
    assert mixin._voice_recording_focus_suppression_enabled(panel) is focus


def test_the_conversation_recorder_speaks_while_it_records_the_computer():
    panel = SimpleNamespace(
        _recording_system_audio=True,
        main_window=SimpleNamespace(settings={"speech_content": {"silence_while_recording": True}}))
    assert VoiceRecordingMixin._voice_recording_silence_enabled(panel) is False
