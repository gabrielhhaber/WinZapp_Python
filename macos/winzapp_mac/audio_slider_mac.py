"""VoiceOver's reading of the media position sliders.

On Windows AccessibleAudioSlider gives NVDA the position as the slider's name,
"1:23 of 4:56", and NVDA asks for it again every time it reads. VoiceOver
reads a name once, so on the Mac the position is the slider's value instead
(accessibility_mac.refresh_slider_value), with the visible label as its name.

Two sliders: the conversation's progress slider, which serves a voice message
and a video playing in the conversation, and the media viewer's Position
slider, whose time is otherwise only a separate text beside it. Mac only:
on Windows a video's slider still reads as a percentage.
"""


def _fraction(slider_value, slider_max):
    return min(max(slider_value, 0), slider_max) / slider_max


def position_text(accessible, slider_value, slider_max):
    """"1:23 of 4:56" for *slider_value* out of *slider_max* on the
    conversation's slider, or "" when nothing is loaded."""
    panel = accessible._panel
    if slider_max <= 0:
        return ""
    video = getattr(panel, "_video_player", None)
    if getattr(panel, "_current_video_msg_id", None) is not None and video is not None \
            and video.is_playing:
        try:
            duration = int(video.get_length_seconds())
        except Exception:
            duration = 0
    elif getattr(panel, "_audio_stream", None) is not None:
        duration = getattr(panel, "_audio_stream_duration", 0) or 0
    else:
        return ""
    if duration <= 0:
        return ""
    current = int(_fraction(slider_value, slider_max) * duration)
    of = panel.main_window.i18n.t("of")
    return f"{panel._format_duration(current)} {of} {panel._format_duration(duration)}"


def viewer_position_text(viewer, slider_value, slider_max):
    """The media viewer's Position slider: "01:23 of 04:56", in the viewer's
    own time format (the one its visible time text uses)."""
    if slider_max <= 0:
        return ""
    try:
        duration = viewer._player.get_length_seconds()
    except Exception:
        return ""
    if not duration or duration <= 0:
        return ""
    current = _fraction(slider_value, slider_max) * duration
    of = viewer.i18n.t("of")
    return f"{viewer._format_time(current)} {of} {viewer._format_time(duration)}"


def viewer_accessible(viewer):
    """The accessible of the media viewer's Position slider: no name of its
    own (the visible "Position" label stays the name), the time as value."""
    import wx  # wx.Accessible is accessibility_mac's MacAccessible by now

    class ViewerPositionAccessible(wx.Accessible):
        def mac_slider_value_text(self, value, maximum):
            return viewer_position_text(viewer, value, maximum)

    return ViewerPositionAccessible()


def install():
    from ui.accessible import AccessibleAudioSlider
    from ui import media_viewer

    AccessibleAudioSlider.mac_slider_value_text = (
        lambda self, value, maximum: position_text(self, value, maximum))

    cls = media_viewer.MediaViewerDialog
    orig_init = cls.__init__

    def __init__(self, *a, **k):
        orig_init(self, *a, **k)
        slider = getattr(self, "_position_slider", None)
        if slider is not None:
            slider.SetAccessible(viewer_accessible(self))

    cls.__init__ = __init__
