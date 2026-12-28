"""What the two AI answer windows do alike: speak, time out, copy and close.

AIResultDialog (media and chat summaries) and TextAIResultDialog (writing
help) keep their own _valid(), _busy(), _cancel(), _show_error() and
_dispose(), which differ.
"""

import wx

from core.ai_media.diagnostics import record
from ui.clipboard_text import copy_text


class AIResultWindowMixin:
    def _speak(self, text):
        if self._valid() and self.main_window.IsShown():
            self.main_window.output(text)

    def _timeout(self, generation):
        record("ui_watchdog", generation=generation)
        if self._valid() and generation == self.session.generation:
            self._cancel()
            self._show_error("ai_error_timeout")

    def _copy(self, event):
        if self._latest:
            if not copy_text(self._latest):
                self._speak(self.main_window.i18n.t("msg_copy_error"))

    def _finish_close(self):
        if self.IsModal():
            record("ui_close_finished")
            self.EndModal(wx.ID_CANCEL)

    def _destroyed(self, event):
        if event.GetEventObject() is self:
            self._dispose()
        event.Skip()
