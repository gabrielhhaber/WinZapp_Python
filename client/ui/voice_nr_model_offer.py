"""Ticking the voice message noise reduction offers the neural model.

The engine defaults to neural, but its model is not in the installer: until it
is downloaded every note silently fell back to the basic reducer, and the only
place to download it was a button inside a window that only shows once the
option is ticked. On the way ON, with the neural engine chosen and the model
missing, one question says what happens meanwhile and asks the same download
confirmation as the Audio tab. Either way the option stays ticked.
"""

import wx


def should_offer_model(checked, engine, installed) -> bool:
    return bool(checked) and engine == "neural" and not installed


def offer_voice_neural_model(parent, main_window, checked, engine) -> bool:
    """Ask and, on "Yes", start the download. True when it was started."""
    from core import noise_model
    try:
        installed = noise_model.is_installed()
    except Exception:
        installed = False
    if not should_offer_model(checked, engine, installed):
        return False
    from core.noise_model_text import confirmation_text
    i18n = main_window.i18n
    question = f"{i18n.t('voice_neural_noise_download_prompt')}\n\n{confirmation_text(i18n)}"
    if wx.MessageBox(question, i18n.t("transcription_download_confirm_title"),
                     wx.YES_NO | wx.ICON_QUESTION, parent) != wx.YES:
        return False
    from ui.dialogs.noise_model_section import run_noise_model_download
    run_noise_model_download(parent, main_window)
    return True
