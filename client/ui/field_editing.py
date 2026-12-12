"""Editing commands, spelling and paste shared by the message field and quick composer."""

import wx

from core.utils import normalize_line_separators, to_editor_line_endings

# Keys that move the caret in a text field; each may land on a misspelled
# word.
CARET_KEYS = frozenset((
    wx.WXK_LEFT, wx.WXK_RIGHT, wx.WXK_UP, wx.WXK_DOWN, wx.WXK_HOME,
    wx.WXK_END, wx.WXK_PAGEUP, wx.WXK_PAGEDOWN,
))


def paste_message_text(event, paste_attachment=None):
    """Offer the open clipboard to the chat's attachment handler first, if any."""
    if not wx.TheClipboard.Open():
        event.Skip()
        return
    try:
        if paste_attachment is not None and paste_attachment():
            return
        if not wx.TheClipboard.IsSupported(wx.DataFormat(wx.DF_UNICODETEXT)):
            event.Skip()
            return
        data = wx.TextDataObject()
        if not wx.TheClipboard.GetData(data):
            event.Skip()
            return
        text = data.GetText()
    finally:
        wx.TheClipboard.Close()
    target = event.GetEventObject()
    # Screen readers navigate multiline fields by CRLF. Keep native paste
    # when the clipboard is already in the right form.
    if getattr(target, "IsMultiLine", None) and target.IsMultiLine():
        normalized = to_editor_line_endings(text)
    else:
        normalized = normalize_line_separators(text)
    if normalized != text and target is not None:
        # WriteText() replaces the current selection and fires EVT_TEXT,
        # keeping the mention check / send-button logic in sync.
        target.WriteText(normalized)
        return  # consume — the native paste must not run on top of this
    event.Skip()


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
