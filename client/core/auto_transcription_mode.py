"""The three ways received voice messages are transcribed on their own:
nothing, with the local Whisper models, or with the online AI providers.

Settings keeps two stored switches (``transcription.auto_transcribe_received``
and the AI ``auto_transcribe`` preference) that must never both be on; this
module maps the pair to the single choice the Transcription tab shows.
"""

MODE_NONE = "none"
MODE_LOCAL = "local"
MODE_ONLINE = "online"

#: The order of the choice's entries.
MODES = (MODE_NONE, MODE_LOCAL, MODE_ONLINE)


def mode_of(local: bool, online: bool) -> str:
    """The mode a pair of stored switches stands for. Both on (an old file)
    shows the local one: saving still refuses the pair until one is turned off."""
    if local:
        return MODE_LOCAL
    return MODE_ONLINE if online else MODE_NONE


def index_of(local: bool, online: bool) -> int:
    return MODES.index(mode_of(local, online))


def switches_of(index: int) -> tuple:
    """(local on, online on) for the choice's entry `index`."""
    mode = MODES[index]
    return mode == MODE_LOCAL, mode == MODE_ONLINE
