"""Ticking the neural noise option says so when its model is not downloaded.

An OK-only box, and the option stays ticked: nothing is lost, the call uses
WebRTC's noise suppression until the model is there. wx.MessageBox is replaced,
so no window is opened.
"""

import pytest
import wx

from core import call_neural_denoise
from ui import call_audio_options
from ui.call_audio_options import warn_neural_noise_model_missing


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
def boxes(monkeypatch):
    shown = []

    def fake_box(message, caption, style, parent):
        shown.append((message, caption, style, parent))
        return wx.OK

    monkeypatch.setattr(call_audio_options.wx, "MessageBox", fake_box)
    return shown


def test_ticking_without_the_model_explains_what_happens(boxes, monkeypatch):
    monkeypatch.setattr(call_neural_denoise, "is_available", lambda: False)
    event = _Event(checked=True)

    warn_neural_noise_model_missing("dialog", _I18n(), event)

    message, caption, style, parent = boxes[0]
    assert message == "calls_neural_noise_model_missing"
    assert caption == "tab_calls" and parent == "dialog"
    assert style & wx.OK and not style & wx.YES_NO   # informs; never unticks
    assert event.skipped is True


def test_ticking_with_the_model_says_nothing(boxes, monkeypatch):
    monkeypatch.setattr(call_neural_denoise, "is_available", lambda: True)
    event = _Event(checked=True)

    warn_neural_noise_model_missing("dialog", _I18n(), event)

    assert boxes == [] and event.skipped is True


def test_unticking_asks_nothing(boxes, monkeypatch):
    monkeypatch.setattr(call_neural_denoise, "is_available", lambda: False)
    event = _Event(checked=False)

    warn_neural_noise_model_missing("dialog", _I18n(), event)

    assert boxes == [] and event.skipped is True
