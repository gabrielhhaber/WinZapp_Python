"""Issue 1202: nothing leaves the computer until the person chooses what to do."""
from types import SimpleNamespace as NS

from core.ai_media import modes
from core.ai_media.config import MENU_KEY, TITLE_KEY
from core.ai_media import local_text
from ui.dialogs.ai_local_actions import AILocalActionsMixin
from ui.dialogs.ai_media_modes import AIMediaModesMixin


def test_the_choice_lists_free_local_options_first_then_the_requests():
    assert modes.choice_ids("image", True) == (
        "local", "describe", "text_only", "receipt", "table", "custom")
    assert modes.choice_ids("pdf", False)[0] == "describe"
    assert modes.choice_ids("audio", True) == ("describe",)
    assert modes.choice_ids("text", True) == ("describe",)


def test_every_entry_has_a_label_key():
    for kind in ("image", "sticker", "video", "pdf", "audio", "text"):
        for mode in modes.choice_ids(kind, True):
            assert modes.choice_label_key(mode, kind)
    assert modes.choice_label_key("describe", "pdf") == MENU_KEY["pdf"]
    assert modes.choice_label_key("describe", "text") == TITLE_KEY["text"]
    assert modes.choice_label_key("local", "pdf") == "ai_read_text_offline"


def _pdf_message():
    return {"messageType": "documentMessage", "key": {"id": "A"},
            "message": {"documentMessage": {"mimetype": "application/pdf"}}}


def test_a_pdf_can_always_be_read_on_this_computer(monkeypatch):
    monkeypatch.setattr(local_text, "ocr_available", lambda: False)
    assert local_text.offline_read_kind(_pdf_message()) == "pdf"
    audio = {"messageType": "audioMessage", "key": {"id": "B"}, "message": {"audioMessage": {}}}
    assert local_text.offline_read_kind(audio) is None


def _modes_dialog(ids, selection, instruction="", kind="image"):
    calls = []
    dialog = NS(
        kind=kind, _mode_ids=ids, mode=NS(GetSelection=lambda: selection),
        mode_instruction=NS(GetValue=lambda: instruction, SetFocus=lambda: None),
        _read_local=lambda: calls.append("local"), _regenerate=lambda: calls.append("describe"),
        _start=lambda *args, **kw: calls.append(("start", args, kw)),
        _start_pdf_local=lambda fallback=None: calls.append(("pdf", fallback)),
        _show_error=lambda key: calls.append(key))
    return dialog, calls


def test_the_chosen_entry_decides_what_runs():
    ids = modes.choice_ids("image", True)
    dialog, calls = _modes_dialog(ids, 0)
    AIMediaModesMixin._run_mode(dialog)
    dialog, calls2 = _modes_dialog(ids, 1)
    AIMediaModesMixin._run_mode(dialog)
    assert calls == ["local"] and calls2 == ["describe"]


def test_extract_only_text_of_a_pdf_tries_the_text_layer_first():
    ids = modes.choice_ids("pdf", True)
    dialog, calls = _modes_dialog(ids, ids.index("text_only"), kind="pdf")
    AIMediaModesMixin._run_mode(dialog)
    assert calls == [("pdf", modes.mode_question("text_only"))]
    picture, calls = _modes_dialog(modes.choice_ids("image", True), 2)
    AIMediaModesMixin._run_mode(picture)
    assert calls[0][0] == "start"


def _pdf_done_dialog(fallback):
    calls = []
    dialog = NS(
        _pdf_fallback=fallback, i18n=NS(t=lambda key: key),
        _local_finish=lambda generation: True, _busy=lambda busy: None,
        session=NS(accept=lambda *a: None, media=None),
        status=NS(ChangeValue=lambda text: calls.append(("status", text))),
        _speak=lambda text: None,
        _show_error=lambda error: calls.append(("error", error)),
        _start=lambda *args, **kw: calls.append(("start", args)),
        _regenerate=lambda: calls.append("regenerate"))
    return dialog, calls


def test_a_scanned_pdf_stops_after_the_local_read_and_sends_nothing():
    dialog, calls = _pdf_done_dialog(None)
    result = (object(), NS(usable=False))
    AILocalActionsMixin._pdf_local_done(dialog, 1, result, None)
    assert calls == [("status", "ai_pdf_scanned_stop")]


def test_a_scanned_pdf_goes_on_only_with_the_request_the_person_chose():
    dialog, calls = _pdf_done_dialog("question")
    AILocalActionsMixin._pdf_local_done(dialog, 1, (object(), NS(usable=False)), None)
    assert calls == [("status", "ai_pdf_scanned"), ("start", ("question",))]


def test_a_failed_local_read_no_longer_falls_back_by_itself():
    dialog, calls = _pdf_done_dialog(None)
    AILocalActionsMixin._pdf_local_done(dialog, 1, None, "ai_error_response")
    assert calls == [("error", "ai_error_response")]
    dialog, calls = _pdf_done_dialog("question")
    AILocalActionsMixin._pdf_local_done(dialog, 1, None, "ai_error_response")
    assert calls == [("start", ("question",))]
