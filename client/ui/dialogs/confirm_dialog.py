"""A yes/no question over a window, where No is what a stray Enter answers."""

import wx


def confirm(parent, text: str, title: str, icon: int = wx.ICON_QUESTION) -> bool:
    """True only for Yes."""
    dialog = wx.MessageDialog(parent, text, title, wx.YES_NO | wx.NO_DEFAULT | icon)
    try:
        return dialog.ShowModal() == wx.ID_YES
    finally:
        dialog.Destroy()
