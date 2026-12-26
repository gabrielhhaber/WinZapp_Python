"""Putting text on the clipboard with wx."""

import wx


def copy_text(text: str) -> bool:
    """Put *text* on the clipboard; False when another program holds it or it
    was refused. Flush() hands the text over to Windows, which otherwise loses
    it when WinZapp closes."""
    if not wx.TheClipboard.Open():
        return False
    try:
        copied = wx.TheClipboard.SetData(wx.TextDataObject(text))
        wx.TheClipboard.Flush()
    finally:
        wx.TheClipboard.Close()
    return bool(copied)
