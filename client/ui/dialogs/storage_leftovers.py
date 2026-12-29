"""Leftovers tab: what WinZapp left in the temporary folder, measured and removed.

The list comes from the same sweeps WinZapp runs at start-up (update packages,
transcription and clipboard copies), so a number shown here is a number those
sweeps would remove, with their waiting times and their refusals. Nothing is
chosen per file: there is nothing of yours in it.
"""
import logging
import threading

import wx

from core import clipboard_files
from core.storage_manager.clipboard_state import ClipboardAnswers
from .storage_layout import note
from .storage_presentation import size_text


CLIPBOARD_WAIT_SECONDS = 5


class StorageLeftoversPanel(wx.Panel):
    def __init__(self, parent, owner):
        super().__init__(parent)
        self.owner, self.report = owner, None
        t = owner.i18n.t
        box = wx.BoxSizer(wx.VERTICAL)
        box.Add(note(self, t("storage_leftovers_note")), 0, wx.EXPAND | wx.ALL, 8)
        self.result = wx.TextCtrl(self, style=wx.TE_MULTILINE | wx.TE_READONLY,
                                  size=(-1, 90), name=t("storage_leftovers_tab"))
        self.result.ChangeValue(t("storage_leftovers_not_measured"))
        box.Add(self.result, 0, wx.EXPAND | wx.ALL, 8)
        row = wx.WrapSizer(wx.HORIZONTAL)
        from .storage_manager_views import button
        self.measure_button = button(self, row, owner, "storage_leftovers_measure", self.measure)
        self.remove_button = button(self, row, owner, "storage_leftovers_remove", self.remove)
        self.remove_button.Disable()
        box.Add(row, 0, wx.EXPAND | wx.ALL, 4)
        self.SetSizer(box)

    def sync(self, busy):
        """Called by the dialog's timer: nothing starts while a job runs."""
        self.measure_button.Enable(not busy)
        self.remove_button.Enable(not busy and self.report is not None and self.report.count > 0)

    def lines(self, report):
        t, i18n = self.owner.i18n.t, self.owner.i18n
        if report.blocked:
            return [t("storage_leftovers_identity")]
        # "Remove these, then measure again" is only said while there is
        # something here to remove (the Remove button is off otherwise).
        unreviewed = "storage_leftovers_unreviewed"
        if report.count == 0:
            lines = [t("storage_leftovers_none")]
            unreviewed = "storage_leftovers_unreviewed_kept"
        else:
            lines = [t("storage_leftovers_updates").format(
                         count=report.updates, size=size_text(report.update_bytes, i18n)),
                     t("storage_leftovers_temporary").format(
                         count=report.temporaries, size=size_text(report.temporary_bytes, i18n))]
        if report.unreviewed:
            lines.append(t(unreviewed).format(count=report.unreviewed))
        return lines

    def show(self, report):
        self.report = report
        if report.count == 0 and self.remove_button.HasFocus():
            self.result.SetFocus()
        self.result.ChangeValue("\n".join(self.lines(report)))
        self.remove_button.Enable(report.count > 0 and not self.owner.service.jobs.busy)

    def clipboard(self):
        """The clipboard for the worker. It is read on the interface thread, and
        only when a copy folder is about to be judged (reading can wait on the
        program that owns it); the worker waits at most a few seconds, and no
        answer means that copy is kept. The answer is reused only while the
        system's clipboard change counter has not moved."""
        def read():
            answer = []
            done = threading.Event()
            abandoned = threading.Event()

            def on_interface_thread():
                if abandoned.is_set():
                    return              # the worker gave up: no read for nobody
                try:
                    answer.append(clipboard_files.files_on_clipboard())
                except Exception as exc:
                    # No answer: the worker keeps the copy. Only the kind of
                    # error is logged, never what the clipboard holds.
                    logging.warning("[storage-leftovers] clipboard not read: %s", type(exc).__name__)
                finally:
                    done.set()
            wx.CallAfter(on_interface_thread)
            try:
                return answer[0] if done.wait(CLIPBOARD_WAIT_SECONDS) and answer else None
            finally:
                abandoned.set()
        return ClipboardAnswers(read)

    def stopped(self):
        """A job ended by Stop: what is on screen no longer describes the
        folder, so it is dropped (Remove waits for a new measurement) and the
        stop is said and shown, never an empty or partial list as if complete."""
        self.report = None
        text = self.owner.i18n.t("storage_scan_cancelled")
        self.result.ChangeValue(text)
        self.remove_button.Disable()
        self.owner.say(text)

    def measure(self, event=None):
        if not self.owner.available():
            return
        self.owner.say(self.owner.i18n.t("storage_leftovers_measuring"))
        self.owner.service.measure_leftovers(self.measured, self.clipboard())

    def measured(self, report, error):
        if not self.owner._alive:
            return
        self.owner.poll()
        if error or report is None:
            self.report = None              # what was shown before no longer holds
            self.remove_button.Disable()
            self.owner.error("storage_operation_failed")
            return
        if report.cancelled:
            self.stopped()
            return
        self.show(report)
        self.owner.say(" ".join(self.lines(report)))

    def remove(self, event=None):
        report = self.report
        if report is None or report.count == 0 or not self.owner.available():
            return
        if not self.owner.confirm("storage_leftovers_confirm", count=report.count,
                                  size=size_text(report.total_bytes, self.owner.i18n)):
            return
        self.owner.say(self.owner.i18n.t("storage_leftovers_removing"))
        # Exactly the reviewed items: nothing made since is in this list.
        self.owner.service.remove_leftovers(report.items, self.removed, self.clipboard())

    def removed(self, outcome, error):
        if not self.owner._alive:
            return
        self.owner.poll()
        if error or outcome is None:
            self.report = None              # some of it may be gone: measure again
            self.remove_button.Disable()
            self.owner.error("storage_operation_failed")
            return
        # What was on screen is spent: another measurement shows what is left.
        unreviewed = self.report.unreviewed if self.report is not None else 0
        self.report = None
        t = self.owner.i18n.t
        text = t("storage_leftovers_done").format(
            removed=outcome.removed, size=size_text(outcome.freed, self.owner.i18n),
            skipped=outcome.skipped, left=outcome.remaining)
        if outcome.cancelled:
            text = t("storage_scan_cancelled") + " " + text
        if outcome.skipped:
            text += " " + t("storage_leftovers_skipped_note")
        if unreviewed:
            text += " " + t("storage_leftovers_unreviewed_kept").format(count=unreviewed)
        if self.remove_button.HasFocus():
            self.result.SetFocus()
        self.result.ChangeValue(text)
        self.remove_button.Disable()
        self.owner.say(text)
