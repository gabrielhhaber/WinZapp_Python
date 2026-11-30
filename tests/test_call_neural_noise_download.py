"""Ticking the neural noise option offers the model's download when it is missing.

One question that says what happens meanwhile and asks the Audio tab's own
download confirmation; "Yes" starts the download, "No" leaves everything as it
is. Either way the option stays ticked. wx.MessageBox and the download are
replaced, so no window is opened and nothing is downloaded.
"""

import sys
from types import SimpleNamespace as N

import pytest
import wx

from core import call_neural_denoise, noise_model_text
from ui import call_audio_options
from ui.call_audio_options import offer_neural_noise_model_download


class _I18n:
    def t(self, key):
        return key


class _Event:
    def __init__(self, checked):
        self._checked = checked
        self.skipped = False

    def IsChecked(self):
        return self._checked

    def Skip(self):
        self.skipped = True


@pytest.fixture
def env(monkeypatch):
    shown, downloads = [], []
    answer = {"value": wx.YES}

    def fake_box(message, caption, style, parent):
        shown.append((message, caption, style, parent))
        return answer["value"]

    monkeypatch.setattr(call_audio_options.wx, "MessageBox", fake_box)
    monkeypatch.setattr(noise_model_text, "confirmation_text", lambda i18n: "CONFIRMATION")
    monkeypatch.setitem(
        sys.modules, "ui.dialogs.noise_model_section",
        N(run_noise_model_download=lambda parent, mw: downloads.append((parent, mw))))
    window = N(i18n=_I18n())
    return N(shown=shown, downloads=downloads, answer=answer, window=window,
             missing=lambda: monkeypatch.setattr(call_neural_denoise, "is_available", lambda: False),
             present=lambda: monkeypatch.setattr(call_neural_denoise, "is_available", lambda: True))


def test_yes_starts_the_download_after_one_question_that_says_what_happens_meanwhile(env):
    env.missing()
    event = _Event(checked=True)

    offer_neural_noise_model_download("dialog", env.window, event)

    message, caption, style, parent = env.shown[0]
    assert message.startswith("calls_neural_noise_download_prompt")
    assert message.endswith("CONFIRMATION")            # the Audio tab's own question
    assert caption == "transcription_download_confirm_title" and parent == "dialog"
    assert style & wx.YES_NO
    assert env.downloads == [("dialog", env.window)]
    assert event.skipped is True


def test_no_downloads_nothing_and_never_unticks(env):
    env.missing()
    env.answer["value"] = wx.NO
    event = _Event(checked=True)

    offer_neural_noise_model_download("dialog", env.window, event)

    assert len(env.shown) == 1 and env.downloads == []
    assert event.skipped is True                        # Skip keeps the tick


def test_ticking_with_the_model_there_says_and_does_nothing(env):
    env.present()
    event = _Event(checked=True)

    offer_neural_noise_model_download("dialog", env.window, event)

    assert env.shown == [] and env.downloads == [] and event.skipped is True


def test_unticking_asks_nothing(env):
    env.missing()
    event = _Event(checked=False)

    offer_neural_noise_model_download("dialog", env.window, event)

    assert env.shown == [] and env.downloads == [] and event.skipped is True
