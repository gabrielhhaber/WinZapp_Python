"""What the settings keep silent while a voice message is recorded.

One rule for the conversation's recorder, the Status tab's and MainWindow's
speech gate.
"""


def silences_all_speech(settings) -> bool:
    """Settings > Spoken content: everything WinZapp speaks is muted."""
    return bool((settings or {}).get("speech_content", {}).get("silence_while_recording", False))


def suppresses_button_focus(settings) -> bool:
    """Whether the automatic focus of the recording button stays silent.

    The dedicated silence setting always enables this. Disabling extended
    screen-reader compatibility also suppresses only this native focus
    announcement, without muting unrelated screen-reader speech.
    """
    extended_enabled = (settings or {}).get("accessibility", {}).get(
        "extended_sr_compat_enabled", True
    )
    return bool(silences_all_speech(settings) or not extended_enabled)
