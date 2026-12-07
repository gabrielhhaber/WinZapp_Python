"""What the message field and the quick composer share for spell checking:
the keys that move the caret, the word a context menu is for, and the edit
commands of their spelling menu."""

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


def menu_position(field, event) -> int:
    """Native position the context menu was asked for.

    A right-click carries a screen point, which may be on another word than
    the caret; the Applications key carries none, so the caret is the target.
    """
    screen = event.GetPosition()
    if screen != wx.DefaultPosition:
        try:
            result, position = field.HitTestPos(field.ScreenToClient(screen))
        except Exception:
            result = wx.TE_HT_UNKNOWN
        if result != wx.TE_HT_UNKNOWN:
            return position
    return field.GetInsertionPoint()


def show_menu(field, event, menu):
    """Pop *menu* up where it was asked for (the click, else the caret), then
    destroy it."""
    screen = event.GetPosition()
    if screen != wx.DefaultPosition:
        popup_at = field.ScreenToClient(screen)
    else:
        popup_at = field.PositionToCoords(field.GetInsertionPoint())
    try:
        if popup_at == wx.DefaultPosition:
            field.PopupMenu(menu)
        else:
            field.PopupMenu(menu, popup_at)
    finally:
        menu.Destroy()
