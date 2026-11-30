"""The noise reduction model of the Audio tab: its state, and its download.

The pure functions say what the section tells the user and are checked without
a window. `NoiseModelSectionMixin` is the part of `SettingsDialog` that owns the
controls; the download runs behind the same progress dialog the Transcription
tab uses, so the bar is throttled and the reader is not flooded.

The state is a read-only text field with its own label, not a bare StaticText:
a field can be reached with Tab and read by a screen reader, a StaticText
nobody has focus on stays silent.
"""

import logging

import wx

from core.noise_model_job import NoiseModelDownloadJob
from core.noise_model_text import (
    confirmation_text, download_enabled, installation_state, outcome_text, state_text,
)
from core.transcription import model_store
from ui.dialogs.transcription_progress import TranscriptionProgressDialog

def run_noise_model_download(parent, main_window) -> None:
    """Download the noise reduction model from somewhere other than its tab.

    The flow of the Audio tab's button, minus what only that window has: no
    confirmation (the caller has already asked, with confirmation_text) and no
    controls to refresh. In the background when Settings > General says so
    (the main window then says the start and the outcome), otherwise behind
    the progress dialog, with the outcome spoken once it is over.
    """
    i18n = main_window.i18n

    def make_job(on_progress, on_finished):
        return NoiseModelDownloadJob(on_progress=on_progress, on_finished=on_finished)

    from update_background import background_downloads_enabled
    if background_downloads_enabled(main_window.settings):
        if not main_window.start_transcription_background_job(
                make_job, i18n.t("noise_model_progress")):
            main_window.speak_output.output(i18n.t("noise_reducer_background_busy"))
        return
    dialog = TranscriptionProgressDialog(
        parent, i18n, main_window.speak_output, make_job,
        i18n.t("noise_model_progress"),
        title=i18n.t("noise_model_label").replace("&", ""),
    )
    try:
        dialog.run()
        result, error = dialog.result, dialog.error
    finally:
        dialog.Destroy()
    main_window.speak_output.output(outcome_text(i18n, result, error))


class NoiseModelSectionMixin:
    def _build_noise_model_section(self, parent, sizer):
        i18n = self.main_window.i18n
        self._noise_model_running = False
        self._noise_model_label = wx.StaticText(parent, label=i18n.t("noise_model_label"))
        sizer.Add(self._noise_model_label, 0, wx.LEFT | wx.TOP | wx.RIGHT, 8)
        self._noise_model_field = wx.TextCtrl(
            parent, style=wx.TE_READONLY | wx.TE_MULTILINE | wx.TE_NO_VSCROLL,
            size=(-1, 60),
        )
        sizer.Add(self._noise_model_field, 0, wx.EXPAND | wx.ALL, 8)
        self._noise_model_download_btn = wx.Button(
            parent, label=i18n.t("noise_model_download_btn")
        )
        self._noise_model_download_btn.Bind(wx.EVT_BUTTON, self._on_noise_model_download)
        sizer.Add(self._noise_model_download_btn, 0, wx.LEFT | wx.BOTTOM, 8)
        self._refresh_noise_model_section()

    def _relabel_noise_model_section(self):
        i18n = self.main_window.i18n
        self._noise_model_label.SetLabel(i18n.t("noise_model_label"))
        self._noise_model_download_btn.SetLabel(i18n.t("noise_model_download_btn"))
        self._refresh_noise_model_section()

    def _start_in_background(self, make_job, status, button, field):
        """Hand a download to the main window (Settings > General's "download
        in the background"). It says the start and the end itself; this window
        only refreshes once the run is over. Refused out loud while another
        background run is going (it used to say nothing, the button off)."""
        mw = self.main_window
        if not mw.start_transcription_background_job(make_job, status):
            mw.speak_output.output(mw.i18n.t("noise_reducer_background_busy"))
            return False
        mw.watch_transcription_background(self._background_ended)
        button.Disable()
        field.SetFocus()
        return True

    def _background_ended(self, job, result, error, last):
        """watch_transcription_background's listener: once the run is over,
        what is installed now is shown (the field still listed the
        components as missing). The main window says the outcome."""
        if not self or not last:
            return False
        refresh = getattr(self, "_refresh_components", None)
        if refresh is not None:
            refresh()
        self._refresh_noise_model_section()
        return False

    def _background_busy(self) -> bool:
        """True (and says so) while a background download runs: removing
        what it installs, or starting another, waits for it to end."""
        mw = self.main_window
        if not mw.transcription_background_running():
            return False
        mw.speak_output.output(mw.i18n.t("noise_reducer_background_busy"))
        return True

    def _refresh_noise_model_section(self):
        i18n = self.main_window.i18n
        try:
            state = installation_state()
        except Exception as exc:
            logging.warning("[noise_model] could not read the install state: %s", exc)
            state = model_store.STATE_ABSENT
        self._noise_model_field.SetValue(state_text(i18n, state))
        self._noise_model_download_btn.Enable(
            download_enabled(state, self._noise_model_running)
        )

    def _on_noise_model_download(self, _event):
        i18n = self.main_window.i18n
        if wx.MessageBox(
            confirmation_text(i18n), i18n.t("transcription_download_confirm_title"),
            wx.YES_NO | wx.ICON_QUESTION, self,
        ) != wx.YES:
            return
        def make_job(on_progress, on_finished):
            return NoiseModelDownloadJob(on_progress=on_progress, on_finished=on_finished)

        from update_background import background_downloads_enabled
        if background_downloads_enabled(self.main_window.settings):
            # Settings > General's "download in the background": the main
            # window runs it and says the outcome, as for the transcription
            # downloads; this window stays usable.
            self._start_in_background(make_job, i18n.t("noise_model_progress"),
                                      self._noise_model_download_btn, self._noise_model_field)
            return
        dialog = TranscriptionProgressDialog(
            self, i18n, self.main_window.speak_output, make_job,
            i18n.t("noise_model_progress"),
            title=i18n.t("noise_model_label").replace("&", ""),
        )
        self._noise_model_running = True
        try:
            dialog.run()
            result, error = dialog.result, dialog.error
        finally:
            dialog.Destroy()
            self._noise_model_running = False
        self.main_window.speak_output.output(outcome_text(i18n, result, error))
        self._refresh_noise_model_section()
        # Never leave the focus on the button that just switched itself off.
        target = (self._noise_model_download_btn
                  if self._noise_model_download_btn.IsEnabled() else self._noise_model_field)
        target.SetFocus()
