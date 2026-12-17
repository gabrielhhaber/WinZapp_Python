"""VoiceOver's reading of the audio position slider in a conversation.

On Windows AccessibleAudioSlider gives NVDA the position as the slider's name,
"1:23 of 4:56", and NVDA asks for it again every time it reads. VoiceOver
reads a name once, so on the Mac the position is the slider's value instead
(accessibility_mac.refresh_slider_value), with "Audio progress" as its name.
"""


def position_text(accessible, slider_value, slider_max):
    """"1:23 of 4:56" for *slider_value* out of *slider_max*, or "" when no
    audio is loaded (a video, or nothing playing: Windows says nothing then)."""
    panel = accessible._panel
    duration = getattr(panel, "_audio_stream_duration", 0) or 0
    if getattr(panel, "_audio_stream", None) is None or duration <= 0 or slider_max <= 0:
        return ""
    current = int(min(max(slider_value, 0), slider_max) / slider_max * duration)
    of = panel.main_window.i18n.t("of")
    return f"{panel._format_duration(current)} {of} {panel._format_duration(duration)}"


def install():
    from ui.accessible import AccessibleAudioSlider
    AccessibleAudioSlider.mac_slider_value_text = (
        lambda self, value, maximum: position_text(self, value, maximum))
