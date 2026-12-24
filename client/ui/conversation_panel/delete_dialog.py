"""The one dialog every way of deleting messages shows.

What it contains comes from the plan (`core.message_delete_policy`) and its
words from `core.message_delete_texts`: a question, the two radio buttons only
when "for everyone" applies to at least one message, the "also delete the media from
your phone" box only when a message has media, then Delete and Cancel.
"""

from dataclasses import dataclass

import wx

from core.message_delete_policy import DeletePlan
from core.message_delete_texts import delete_texts
from ui.conversation_panel.delete_dialog_keys import bind_delete_dialog_keys
from ui.conversation_panel.media_paths import any_phone_media


@dataclass(frozen=True)
class DeleteDecision:
    confirmed: bool
    for_everyone: bool = False
    delete_media: bool = True


@dataclass
class DeleteDialogParts:
    dialog: wx.Dialog
    scope_me: "wx.RadioButton | None"
    scope_everyone: "wx.RadioButton | None"
    media_box: "wx.CheckBox | None"
    ok_button: wx.Button
    cancel_button: wx.Button


def build_delete_dialog(parent, i18n, plan: DeletePlan, msgs, media_default: bool
                        ) -> DeleteDialogParts:
    """The dialog for *plan*, built but not shown.

    A plain question keeps Cancel as the default button, so Enter does not
    carry straight from the list into a delete. With the two radio buttons
    Enter on a radio button deletes (issue #1045) and "for me" is the answer
    the dialog starts on, never the more destructive one. The controls are
    created in Tab order: question, scope, media box, Delete, Cancel."""
    texts = delete_texts(plan, i18n.t)
    dlg = wx.Dialog(parent, title=texts.title, style=wx.DEFAULT_DIALOG_STYLE)
    panel = wx.Panel(dlg)
    sizer = wx.BoxSizer(wx.VERTICAL)
    sizer.Add(wx.StaticText(panel, label=texts.question), 0, wx.ALL, 8)
    if texts.note:
        sizer.Add(wx.StaticText(panel, label=texts.note), 0,
                  wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)

    rb_all = rb_me = None
    if plan.can_choose_scope:
        rb_me = wx.RadioButton(panel, label=i18n.t("delete_for_me"), style=wx.RB_GROUP)
        rb_me.SetValue(True)
        rb_all = wx.RadioButton(panel, label=i18n.t("delete_for_everyone"))
        sizer.Add(rb_me, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)
        sizer.Add(rb_all, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)

    media_box = None
    if any_phone_media(msgs):
        media_box = wx.CheckBox(panel, label=i18n.t("delete_media_from_phone"))
        media_box.SetValue(media_default)
        sizer.Add(media_box, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)

    buttons = wx.StdDialogButtonSizer()
    ok_btn = wx.Button(panel, wx.ID_OK, label=texts.delete_label)
    cancel_btn = wx.Button(panel, wx.ID_CANCEL, label=texts.cancel_label)
    buttons.AddButton(ok_btn)
    buttons.AddButton(cancel_btn)
    buttons.Realize()
    sizer.Add(buttons, 0, wx.EXPAND | wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)

    panel.SetSizer(sizer)
    outer = wx.BoxSizer(wx.VERTICAL)
    outer.Add(panel, 1, wx.EXPAND)
    dlg.SetSizer(outer)
    dlg.Fit()
    dlg.CentreOnParent()
    dlg.SetEscapeId(wx.ID_CANCEL)
    bind_delete_dialog_keys(dlg, enter_confirms=rb_me is not None)
    if rb_me is not None:
        rb_me.SetFocus()
    else:
        cancel_btn.SetDefault()
        cancel_btn.SetFocus()
    return DeleteDialogParts(dlg, rb_me, rb_all, media_box, ok_btn, cancel_btn)


def show_delete_dialog(parent, i18n, plan: DeletePlan, msgs, media_default: bool
                       ) -> DeleteDecision:
    """Ask the user about deleting *msgs*; the answer says what was chosen."""
    parts = build_delete_dialog(parent, i18n, plan, msgs, media_default)
    try:
        result = parts.dialog.ShowModal()
        everyone = bool(parts.scope_everyone and parts.scope_everyone.GetValue())
        delete_media = parts.media_box.GetValue() if parts.media_box else True
    finally:
        parts.dialog.Destroy()
    if result != wx.ID_OK:
        return DeleteDecision(False)
    return DeleteDecision(True, everyone, delete_media)
