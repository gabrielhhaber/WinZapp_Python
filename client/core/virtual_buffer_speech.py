"""The virtual buffer's speech mode: which incoming messages it says (issue #1037).

While the virtual buffer is on and WinZapp is in the background, incoming
messages are spoken and sounded as in the foreground
(``main_window/virtual_buffer_speech.py``). The Cycle speech mode key narrows
that down:

* All: every message (a chat muted in WhatsApp stays silent, as everywhere);
* Mentions, replies and one-to-one chats: a group's message only when it
  mentions the user or replies to them;
* Muted: none. The answers to the user's own keys are never muted.

Pure: the caller says whether the chat is a group and, only when asked,
whether the message mentions or replies to the user.
"""

ALL = "all"
IMPORTANT = "important"
MUTED = "muted"
SPEECH_MODES = (ALL, IMPORTANT, MUTED)

SETTING_KEY = "virtual_buffer_speech_mode"

#: What Cycle speech mode says on reaching each mode.
MODE_NAME_KEYS = {
    ALL: "virtual_buffer_speech_all",
    IMPORTANT: "virtual_buffer_speech_important",
    MUTED: "virtual_buffer_speech_muted",
}


def speech_mode(accessibility) -> str:
    """The saved mode; anything unknown is All."""
    saved = accessibility.get(SETTING_KEY) if isinstance(accessibility, dict) else None
    return saved if saved in SPEECH_MODES else ALL


def next_speech_mode(mode: str) -> str:
    """The mode after *mode*, wrapping; an unknown one counts as All."""
    index = SPEECH_MODES.index(mode) if mode in SPEECH_MODES else 0
    return SPEECH_MODES[(index + 1) % len(SPEECH_MODES)]


def mode_allows(mode: str, is_group: bool, reply_or_mention) -> bool:
    """Whether a message may be spoken and sounded in *mode*.
    *reply_or_mention* is a callable, asked only for a group's message in the
    Mentions, replies and one-to-one chats mode."""
    if mode == MUTED:
        return False
    if mode == IMPORTANT and is_group:
        return bool(reply_or_mention())
    return True
