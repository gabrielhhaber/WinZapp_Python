"""Keyboard and prompt rules of the delete-message scope dialog.

Pure functions plus one small wx binding, so the rules are testable without a
window (issue #1045)."""

import wx


def enter_confirms_delete(key_code: int, focus_is_button: bool) -> bool:
    """True when Enter should delete straight from the dialog.

    Enter on a radio button or the "delete the media" box deletes, so a user
    who pressed Delete on a message does not have to Tab to the Delete button.
    On a button Enter keeps its own meaning (Cancel stays Cancel)."""
    return key_code in (wx.WXK_RETURN, wx.WXK_NUMPAD_ENTER) and not focus_is_button


def bind_enter_confirms_delete(dlg) -> None:
    """Make Enter inside *dlg*'s radio buttons and check box end it with OK."""

    def _on_char_hook(event):
        focus = dlg.FindFocus()
        if enter_confirms_delete(event.GetKeyCode(), isinstance(focus, wx.Button)):
            dlg.EndModal(wx.ID_OK)
            return
        event.Skip()

    dlg.Bind(wx.EVT_CHAR_HOOK, _on_char_hook)


def delete_needs_dialog(can_choose_scope: bool, confirm_enabled: bool) -> bool:
    """Whether a delete shows the scope dialog at all.

    The dialog is shown when there is a scope to choose (the message can also
    be deleted for everyone) or when the user wants the confirmation. With the
    confirmation off and "for me" the only scope, nothing is left to ask and
    the message is deleted at once."""
    return can_choose_scope or confirm_enabled
