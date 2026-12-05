"""Ticking voice noise reduction offers the neural model when it is missing."""

import sys
from types import SimpleNamespace as N

import pytest
import wx

from core import noise_model, noise_model_text
from ui import voice_nr_model_offer as offer


class _I18n:
    def t(self, key):
        return key


@pytest.mark.parametrize("checked,engine,installed,expected", [
    (True, "neural", False, True),
    (True, "neural", True, False),
    (True, "basic", False, False),
    (False, "neural", False, False),
])
def test_should_offer_model(checked, engine, installed, expected):
    assert offer.should_offer_model(checked, engine, installed) is expected


@pytest.fixture
def env(monkeypatch):
    shown, downloads = [], []
    answer = {"value": wx.YES}
    monkeypatch.setattr(offer.wx, "MessageBox",
                        lambda m, c, s, p: shown.append((m, c, s, p)) or answer["value"])
    monkeypatch.setattr(noise_model_text, "confirmation_text", lambda i18n: "CONFIRMATION")
    monkeypatch.setattr(noise_model, "is_installed", lambda root=None: False)
    monkeypatch.setitem(
        sys.modules, "ui.dialogs.noise_model_section",
        N(run_noise_model_download=lambda parent, mw: downloads.append((parent, mw))))
    return N(shown=shown, downloads=downloads, answer=answer, mw=N(i18n=_I18n()))


def test_yes_starts_the_download(env):
    assert offer.offer_voice_neural_model("dlg", env.mw, True, "neural") is True
    message = env.shown[0][0]
    assert message.startswith("voice_neural_noise_download_prompt")
    assert message.endswith("CONFIRMATION")
    assert env.downloads == [("dlg", env.mw)]


def test_no_downloads_nothing(env):
    env.answer["value"] = wx.NO
    assert offer.offer_voice_neural_model("dlg", env.mw, True, "neural") is False
    assert len(env.shown) == 1 and env.downloads == []


def test_basic_engine_or_unticking_or_installed_model_asks_nothing(env, monkeypatch):
    offer.offer_voice_neural_model("dlg", env.mw, True, "basic")
    offer.offer_voice_neural_model("dlg", env.mw, False, "neural")
    monkeypatch.setattr(noise_model, "is_installed", lambda root=None: True)
    offer.offer_voice_neural_model("dlg", env.mw, True, "neural")
    assert env.shown == [] and env.downloads == []
