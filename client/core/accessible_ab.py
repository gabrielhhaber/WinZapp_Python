"""A/B switch for the Tab delay (issue #992): run without WinZapp's Python
``wx.Accessible`` objects.

NVDA debug logs show the extra time on conversation-panel controls is spent
answering NVDA's MSAA queries, although the Python overrides measure ~0.1 ms
and the GIL is not contended. If the delay is gone with no Python
accessible object attached to any control, the cost is in the native glue
wxWidgets builds around them.

Set ``WINZAPP_DIAG_NO_ACCESSIBLE=1`` in the environment before starting
WinZapp. ``wx.Window.SetAccessible`` then does nothing, so controls keep
their standard accessibility: shortcuts such as Ctrl+. are no longer
announced by NVDA's shortcut-key report and some names differ.

There used to be a Settings > Interface option for it; since the Windows
annotations replaced the accessible classes (issue #1340) it no longer changed
anything, so only the environment variable is left.
"""

import logging
import os

ENVIRONMENT_VARIABLE = "WINZAPP_DIAG_NO_ACCESSIBLE"


def is_requested(environ=None):
    """True when the environment asks for the switch."""
    value = (os.environ if environ is None else environ).get(ENVIRONMENT_VARIABLE, "")
    return value.strip() == "1"


def apply(wx_module, environ=None):
    """Turn ``SetAccessible`` into a no-op when the environment asks.
    Returns whether it did."""
    if not is_requested(environ):
        return False
    wx_module.Window.SetAccessible = lambda self, accessible: None
    logging.warning("[a11y] wx.Accessible objects are disabled for this run (%s).",
                    ENVIRONMENT_VARIABLE)
    return True

