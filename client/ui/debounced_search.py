"""Bind a search field so its search runs once typing pauses.

One mechanism for every search box (see core/debounce.py): clearing the
field takes effect at once, anything else waits for a short pause, and the
returned Debouncer lets the Enter / Down handlers flush a pending search
before they read its results.
"""

import wx

from core.debounce import SEARCH_DEBOUNCE_MS, Debouncer


def bind_debounced_search(field, search, delay_ms=SEARCH_DEBOUNCE_MS):
    """Run ``search()`` after the text of *field* stops changing.

    Returns the Debouncer; call ``.flush()`` on it before acting on results.
    """
    def run():
        try:
            if not field:
                return
        except RuntimeError:
            return
        search()

    debouncer = Debouncer(delay_ms, run, wx.CallLater)

    def on_text(event):
        if not field.GetValue().strip():
            debouncer.cancel()
            run()
        else:
            debouncer.call()
        event.Skip()

    def on_kill_focus(event):
        # Tab to the list (or a button) must not act on the previous results.
        debouncer.flush()
        event.Skip()

    field.Bind(wx.EVT_TEXT, on_text)
    field.Bind(wx.EVT_KILL_FOCUS, on_kill_focus)
    return debouncer
