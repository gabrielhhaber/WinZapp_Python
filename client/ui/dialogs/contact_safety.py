""""Security code..." and "Report contact..." in the contact information
window (core/contact_safety.py has the rules).

The report asks once, with blocking as a checkbox, and starts on Cancel: it
sends the last messages to WhatsApp and cannot be taken back. The block comes
after an accepted report, through the same code as the chat's menu.
"""
import threading

import wx

from core.contact_safety import applies_to, codes_of, copied_text, security_code_text
from main_window.contact_safety import NOT_REPORTED, REPORTED, fetch_security_code, report_contact
from ui.clipboard_text import copy_text
from ui.dialogs.checkbox_confirm import confirm_with_checkbox
from ui.optional_button import OptionalButton


class ContactSafetyMixin:
    """The two buttons and their work, for ConversationDataDialog."""

    _safety_busy = False

    def _add_contact_safety_buttons(self, page, sizer):
        if not applies_to(self._jid, self._mw._is_self_jid(self._jid)):
            return
        code = OptionalButton(page, self._mw, "chat_info", "security_code_button",
                              label=self._i18n.t("security_code_button"))
        code.Bind(wx.EVT_BUTTON, self._on_security_code)
        sizer.Add(code, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)
        report = OptionalButton(page, self._mw, "chat_info", "contact_report_button",
                                label=self._i18n.t("contact_report_button"))
        report.Bind(wx.EVT_BUTTON, self._on_report_contact)
        sizer.Add(report, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)

    def _start_safety_work(self, work, done, closed=None):
        """`work()` on a thread, then `done(result)` here, or `closed(result)`
        when the window was closed meanwhile. One at a time: a second press
        while it runs does nothing."""
        self._safety_busy = True

        def finish(result):
            if self._closed.is_set() or not self:
                if closed is not None:
                    closed(result)
                return
            self._safety_busy = False
            done(result)

        def run():
            result = work()
            wx.CallAfter(finish, result)

        threading.Thread(target=run, daemon=True, name="conversation_data_dialog-contact_safety").start()

    # ── Security code ────────────────────────────────────────────────────────
    def _on_security_code(self, _event):
        if self._safety_busy:
            return
        self._mw.output(self._i18n.t("loading"), interrupt=True)
        self._start_safety_work(lambda: fetch_security_code(self._mw, self._jid), self._show_security_code)

    def _show_security_code(self, result):
        answer, reason = result
        codes = codes_of(answer)
        if not codes:
            self._show_group_action_error(self._i18n.t(
                "security_code_no_keys" if reason == "no_keys" else "security_code_failed"))
            return
        dialog = SecurityCodeDialog(self, self._mw, self._name, codes)
        try:
            dialog.ShowModal()
        finally:
            dialog.Destroy()

    # ── Report ───────────────────────────────────────────────────────────────
    def _on_report_contact(self, _event):
        if self._safety_busy:
            return
        i18n, mw, jid = self._i18n, self._mw, self._jid
        blocked = mw.is_contact_blocked(jid)
        message = i18n.t("contact_report_message").format(name=self._name)
        title = i18n.t("contact_report_title")
        confirm, cancel = i18n.t("contact_report_confirm"), i18n.t("cancel")
        if blocked:
            confirmed, block = confirm_plainly(self, message, title, confirm, cancel), False
        else:
            confirmed, block = confirm_with_checkbox(
                self, message, title, i18n.t("contact_report_block"),
                yes_label=confirm, no_label=cancel, checked=False, default_yes=False)
        if not confirmed:
            return

        def work():
            outcome = report_contact(mw, jid)
            if outcome != REPORTED:
                text = (i18n.t("contact_report_failed") if outcome == NOT_REPORTED
                        else i18n.t("contact_report_unconfirmed"))
                if block:       # the ticked box is not carried out: say it
                    text = f"{text} {i18n.t('contact_report_not_blocked')}"
                return text, False
            if block and mw.block_contact(jid):
                return i18n.t("contact_report_done_blocked"), True
            return i18n.t("contact_report_done"), True      # a refused block tells it by itself

        def told(result):
            text, reported = result
            if reported:
                mw.output(text, interrupt=True)
            else:
                self._show_group_action_error(text)

        # What cannot be taken back is told even after the window is closed.
        self._start_safety_work(work, told, closed=lambda result: mw.output(result[0]))


def confirm_plainly(parent, message, title, yes_label, no_label) -> bool:
    """The same question without the checkbox, for a contact already blocked."""
    dialog = wx.MessageDialog(parent, message, title, wx.YES_NO | wx.NO_DEFAULT | wx.ICON_WARNING)
    dialog.SetYesNoLabels(yes_label, no_label)
    try:
        return dialog.ShowModal() == wx.ID_YES
    finally:
        dialog.Destroy()


class SecurityCodeDialog(wx.Dialog):
    """One read-only text, so the digits can be read group by group."""

    def __init__(self, parent, main_window, name, codes):
        i18n = main_window.i18n
        title = i18n.t("security_code_title").format(name=name)
        super().__init__(parent, title=title, size=(520, 340),
                         style=wx.DEFAULT_DIALOG_STYLE | wx.RESIZE_BORDER)
        self._mw, self._codes = main_window, codes
        sizer = wx.BoxSizer(wx.VERTICAL)
        self._text = wx.TextCtrl(self, value=security_code_text(codes, name, i18n), name=title,
                                 style=wx.TE_MULTILINE | wx.TE_READONLY)
        sizer.Add(self._text, 1, wx.EXPAND | wx.ALL, 8)
        buttons = wx.BoxSizer(wx.HORIZONTAL)
        copy = wx.Button(self, label=i18n.t("security_code_copy"))
        copy.Bind(wx.EVT_BUTTON, self._on_copy)
        close = wx.Button(self, wx.ID_CANCEL, label=i18n.t("close"))
        buttons.Add(copy, 0, wx.RIGHT, 8)
        buttons.Add(close, 0)
        sizer.Add(buttons, 0, wx.LEFT | wx.RIGHT | wx.BOTTOM, 8)
        self.SetSizer(sizer)
        self._text.SetFocus()

    def _on_copy(self, _event):
        i18n = self._mw.i18n
        copied = copy_text(copied_text(self._codes))
        self._mw.output(i18n.t("security_code_copied") if copied else i18n.t("security_code_copy_failed"), interrupt=True)
