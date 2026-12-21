"""Type-ahead for the conversation lists, ignoring the "~" of an unsaved contact.

The native wx.ListCtrl (SysListView32) matches what is typed against the start
of each row, so with the "~" mark in front of unsaved contacts' names the
letters only reached the saved ones. The mark stays in the row; the search
skips it (core/unsaved_contact_marker.py).
"""
import time

import wx

from core.combo_search import SEARCH_TIMEOUT_SECONDS, _typed_char, next_search_buffer, search_step
from core.unsaved_contact_marker import MARK


def searchable_row_text(text: str) -> str:
    """*text* without the unsaved-contact mark at its start."""
    text = text or ""
    return text[len(MARK):].lstrip() if text.startswith(MARK) else text


def type_ahead_target(texts, current: int, buffer: str):
    """(row to move to or None, buffer to keep) for the typed *buffer*."""
    return search_step([searchable_row_text(t) for t in texts], current, buffer)


def handle_list_ctrl_char(control, state: dict, event) -> None:
    """EVT_CHAR handler; *state* holds "buffer" and "last_time"."""
    char = _typed_char(event)
    if not char:
        event.Skip()
        return
    now = time.monotonic()
    elapsed = now - state["last_time"]
    if char == " " and (not state["buffer"] or elapsed > SEARCH_TIMEOUT_SECONDS):
        event.Skip()
        return
    state["last_time"] = now
    buffer = next_search_buffer(state["buffer"], char, elapsed)
    texts = [control.GetItemText(i) for i in range(control.GetItemCount())]
    current = control.GetFocusedItem()
    idx, state["buffer"] = type_ahead_target(texts, current, buffer)
    if idx is None or idx == current:
        return
    flags = wx.LIST_STATE_SELECTED | wx.LIST_STATE_FOCUSED
    selected = control.GetFirstSelected()
    if selected >= 0:
        control.SetItemState(selected, 0, wx.LIST_STATE_SELECTED)
    control.SetItemState(idx, flags, flags)
    control.EnsureVisible(idx)


def bind_list_ctrl_type_ahead(control) -> None:
    """Replace the native single-letter jump of *control* with this search."""
    state = {"buffer": "", "last_time": 0.0}
    control.Bind(wx.EVT_CHAR, lambda event: handle_list_ctrl_char(control, state, event))
