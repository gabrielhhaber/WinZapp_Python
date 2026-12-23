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


def is_alt_d(key_code: int, alt: bool, ctrl: bool, shift: bool, auto_repeat: bool = False) -> bool:
    """Alt+D, the same in every language: the Delete button of the dialog.

    The button's own Alt letter comes from the translation and differs between
    languages; this one is fixed and works as well. A held key (auto repeat)
    never counts, so one press is one operation."""
    return (alt and not ctrl and not shift and not auto_repeat
            and key_code in (ord("D"), ord("d")))


def bind_delete_dialog_keys(dlg, enter_confirms: bool) -> None:
    """Keys of the delete dialog: Alt+D always ends it with OK, and Enter on a
    radio button or the check box does too when *enter_confirms*. The hook lives
    on the dialog, so Alt+D means nothing while it is closed. The dialog ends
    once: a second key before it has gone is ignored."""
    state = {"ended": False}

    def _end():
        if not state["ended"]:
            state["ended"] = True
            dlg.EndModal(wx.ID_OK)

    def _on_char_hook(event):
        if state["ended"]:
            return
        if is_alt_d(event.GetKeyCode(), event.AltDown(), event.ControlDown(),
                    event.ShiftDown(), _is_repeat(event)):
            _end()
            return
        if event.GetKeyCode() in (ord("D"), ord("d")) and event.AltDown() and _is_repeat(event):
            return
        focus = dlg.FindFocus()
        if enter_confirms and enter_confirms_delete(
                event.GetKeyCode(), isinstance(focus, wx.Button)):
            _end()
            return
        event.Skip()

    def _on_accelerator(_event):
        _end()

    # Two ways to the same single end. The accelerator table is wx's own route
    # for an Alt chord (what the incoming call dialog uses); the key hook also
    # sees it and carries Enter. Whichever fires first ends the dialog, and the
    # other finds it ended.
    command_id = wx.NewIdRef()
    dlg._alt_d_command = command_id             # kept alive with the dialog
    dlg.Bind(wx.EVT_MENU, _on_accelerator, id=command_id.GetId())
    dlg.SetAcceleratorTable(wx.AcceleratorTable(
        [wx.AcceleratorEntry(wx.ACCEL_ALT, ord("D"), command_id.GetId())]))
    dlg.Bind(wx.EVT_CHAR_HOOK, _on_char_hook)


def _is_repeat(event) -> bool:
    check = getattr(event, "IsAutoRepeat", None)
    return bool(check()) if check else False


def delete_needs_dialog(can_choose_scope: bool, confirm_enabled: bool) -> bool:
    """Whether a delete shows the scope dialog at all.

    The dialog is shown when there is a scope to choose (the message can also
    be deleted for everyone) or when the user wants the confirmation. With the
    confirmation off and "for me" the only scope, nothing is left to ask and
    the message is deleted at once."""
    return can_choose_scope or confirm_enabled
