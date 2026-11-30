"""The model download that does not come from the Audio tab's button.

`run_noise_model_download` is the same flow minus the confirmation and the
controls: in the background when Settings > General says so, behind the
progress dialog otherwise. The window, the job and the main window are fakes.
"""

import sys
from types import SimpleNamespace as N

import pytest
import wx  # noqa: F401  (the module under test imports it)

from ui.dialogs import noise_model_section as section


class _I18n:
    def t(self, key):
        return key


class _MainWindow:
    def __init__(self, accepts=True):
        self.i18n = _I18n()
        self.settings = {}
        self.spoken = []
        self.speak_output = N(output=self.spoken.append)
        self.accepts = accepts
        self.started = []

    def start_transcription_background_job(self, make_job, status):
        self.started.append((make_job, status))
        return self.accepts


@pytest.fixture
def flow(monkeypatch):
    def background(enabled):
        monkeypatch.setitem(
            sys.modules, "update_background",
            N(background_downloads_enabled=lambda settings: enabled))

    return background


def test_in_the_background_it_hands_the_job_to_the_main_window(flow):
    flow(True)
    window = _MainWindow()

    section.run_noise_model_download("dialog", window)

    assert [status for _make, status in window.started] == ["noise_model_progress"]
    assert window.spoken == []          # the main window says the start and the end


def test_a_background_run_already_going_is_refused_out_loud(flow):
    flow(True)
    window = _MainWindow(accepts=False)

    section.run_noise_model_download("dialog", window)

    assert window.spoken == ["noise_reducer_background_busy"]


def test_in_the_foreground_the_progress_dialog_runs_and_the_outcome_is_spoken(flow, monkeypatch):
    flow(False)
    window = _MainWindow()
    created = []

    class Dialog:
        def __init__(self, parent, i18n, speak, make_job, status, title):
            created.append((parent, status, title))
            self.result, self.error, self.destroyed = "done", None, False

        def run(self):
            created.append("ran")

        def Destroy(self):
            created.append("destroyed")

    monkeypatch.setattr(section, "TranscriptionProgressDialog", Dialog)
    monkeypatch.setattr(section, "outcome_text", lambda i18n, result, error: f"outcome:{result}")

    section.run_noise_model_download("dialog", window)

    assert created[0][:2] == ("dialog", "noise_model_progress")
    assert created[1:] == ["ran", "destroyed"]
    assert window.spoken == ["outcome:done"]
    assert window.started == []


def test_the_dialog_is_destroyed_even_when_the_run_raises(flow, monkeypatch):
    flow(False)
    window = _MainWindow()
    destroyed = []

    class Dialog:
        result = error = None

        def __init__(self, *args, **kwargs):
            pass

        def run(self):
            raise RuntimeError("boom")

        def Destroy(self):
            destroyed.append(True)

    monkeypatch.setattr(section, "TranscriptionProgressDialog", Dialog)

    with pytest.raises(RuntimeError):
        section.run_noise_model_download("dialog", window)

    assert destroyed == [True]
