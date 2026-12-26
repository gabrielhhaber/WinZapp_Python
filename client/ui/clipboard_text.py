"""Putting text on the clipboard with wx."""

import wx


def copy_text(text: str, *, keep_after_exit: bool = False) -> bool:
    """Put *text* on the clipboard; False when another program holds it or it
    was refused. Without *keep_after_exit* Windows loses the text when WinZapp
    closes, so a copy the user asked for passes it (or uses pyperclip, as the
    message menus do)."""
    if not wx.TheClipboard.Open():
        return False
    try:
        copied = wx.TheClipboard.SetData(wx.TextDataObject(text))
        if keep_after_exit:
            wx.TheClipboard.Flush()
    finally:
        wx.TheClipboard.Close()
    return bool(copied)
