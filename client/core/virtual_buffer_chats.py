"""The virtual buffer's Previous / Next chat keys (issue #1214), pure part.

The keys walk the main chat list from any program. With WinZapp in front
they open the chat at once; in the background they only *choose* it, and the
chat opens (and is read) on the first key that acts on its messages, or when
the window comes back (``main_window/virtual_buffer_chats.py``). These are the
rules that need no wx.
"""

from core import virtual_buffer as vb
from core.phone_variants import other_brazilian_mobile_jid

#: The item key each chat key steps like: the chat list has no wrap-around, so
#: its ends say "Top" and "Bottom" as the messages do.
_STEP_ACTION = {"previous_chat": "previous_item", "next_chat": "next_item"}


def step_chat(rows, focused_row, action: str):
    """Where Previous / Next chat moves the chat list's cursor: ``(row,
    edge)``, as ``virtual_buffer.step_row`` (``"empty"`` with no chats)."""
    if action not in _STEP_ACTION:
        raise ValueError(f"not a chat action: {action!r}")
    return vb.step_row(rows, focused_row, _STEP_ACTION[action])


def chat_announcement(edge, row_text: str, translate) -> str:
    """What a chat key says: the row as the list shows it (unread count
    included), after "Top" / "Bottom" at an end; "No chats" when empty."""
    if edge == "empty":
        return translate("virtual_buffer_no_chats")
    return vb.item_announcement(edge, row_text, translate)


def same_chat(jid_a: str, jid_b: str, normalize) -> bool:
    """Whether two JIDs address one chat (a live event may carry either
    form, and a Brazilian mobile number either its 8- or 9-digit form;
    *normalize* is the window's ``_normalize_jid``)."""
    if not jid_a or not jid_b:
        return False
    if jid_a == jid_b:
        return True
    a, b = normalize(jid_a), normalize(jid_b)
    return (a == b or other_brazilian_mobile_jid(a) == b
            or other_brazilian_mobile_jid(b) == a)


def activation_blocker(recording: bool, dialog_open: bool, call_ringing: bool):
    """Why coming back to the window must not open the chosen chat, or None:
    a recording would be cancelled by the switch, a dialog or a ringing call
    has the user's attention. Only a dialog keeps it waiting
    (``activation_waits``)."""
    if recording:
        return "recording"
    if dialog_open:
        return "dialog"
    if call_ringing:
        return "call"
    return None


def activation_waits(blocker) -> bool:
    """Whether *blocker* keeps the chosen chat waiting for the next return.
    A dialog does; a recording or a ringing call drops it, so a return much
    later, after the user moved on (the call, the locked chats), does not
    pull them away."""
    return blocker == "dialog"
