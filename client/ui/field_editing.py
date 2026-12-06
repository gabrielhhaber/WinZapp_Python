"""What the message field and the quick composer share for spell checking:
the keys that move the caret, and the edit commands of their spelling menu."""

import wx

# Keys that move the caret in a text field; each may land on a misspelled
# word.
CARET_KEYS = frozenset((
    wx.WXK_LEFT, wx.WXK_RIGHT, wx.WXK_UP, wx.WXK_DOWN, wx.WXK_HOME,
    wx.WXK_END, wx.WXK_PAGEUP, wx.WXK_PAGEDOWN,
))


def edit_commands(field, t):
    """(id, label, enabled, action) for the standard edit commands, kept next
    to the spelling suggestions. The labels come from the locale files: wx
    stock labels would be English, as the client never creates a wx.Locale."""
    return (
        (wx.ID_UNDO, t("spell_menu_undo"), field.CanUndo(), field.Undo),
        (wx.ID_CUT, t("spell_menu_cut"), field.CanCut(), field.Cut),
        (wx.ID_COPY, t("spell_menu_copy"), field.CanCopy(), field.Copy),
        (wx.ID_PASTE, t("spell_menu_paste"), field.CanPaste(), field.Paste),
        (wx.ID_DELETE, t("spell_menu_delete"), field.CanCut(),
         lambda: field.Remove(*field.GetSelection())),
        (wx.ID_SELECTALL, t("spell_menu_select_all"), True, field.SelectAll),
    )
