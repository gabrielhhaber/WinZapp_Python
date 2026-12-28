"""Whether something is being recorded, and in which panel.

The rule shared by the background work that stands down during a recording
(main_window/calls.py) and the question before an exit
(main_window/close_action.py). Other modules still read the flags of one panel
themselves, for narrower questions of their own. No wx here.
"""

#: Every panel that records a voice message: the three conversation panels and
#: the Status tab (a voice status).
RECORDING_PANELS = ("conversations_panel", "archived_conversations_panel",
                    "locked_conversations_panel", "status_panel")


def panel_is_recording(panel) -> bool:
    """A recording going on in *panel*: also paused, still opening its
    microphone, or with the computer's audio. A panel that cannot answer counts
    as not recording: nothing may be held back by a question without an answer.
    The flags are plain bools and the session is a dict, so exactly those count."""
    try:
        session = getattr(panel, "_system_audio_session", None)
        return (getattr(panel, "_is_recording", False) is True
                or getattr(panel, "_recording_starting", False) is True
                or getattr(panel, "_recording_system_audio", False) is True
                or (isinstance(session, dict) and not session.get("stopped")))
    except Exception:
        return False


def recording_panels(window) -> list:
    """The panels of *window* with a recording going on."""
    panels = (getattr(window, name, None) for name in RECORDING_PANELS)
    return [panel for panel in panels if panel is not None and panel_is_recording(panel)]
