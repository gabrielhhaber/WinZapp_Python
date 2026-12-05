"""The Media tab says "loading" and "nothing here" instead of staying silent."""
from types import SimpleNamespace as NS

from core.media_tab_status import (
    EMPTY_DOWNLOADED_KEY, EMPTY_KEY, EMPTY_NOT_DOWNLOADED_KEY, LOADING_KEY,
    is_repeat, media_status_key,
)
from ui.dialogs.conversation_data_dialog import ConversationDataDialog


def test_not_loaded_says_loading_even_with_no_rows():
    assert media_status_key(False, 0, "all") == LOADING_KEY


def test_rows_need_no_sentence():
    assert media_status_key(True, 3, "downloaded") is None


def test_each_empty_filter_has_its_own_sentence():
    assert media_status_key(True, 0, "all") == EMPTY_KEY
    assert media_status_key(True, 0, "downloaded") == EMPTY_DOWNLOADED_KEY
    assert media_status_key(True, 0, "not_downloaded") == EMPTY_NOT_DOWNLOADED_KEY


def test_an_empty_search_uses_the_generic_sentence():
    assert media_status_key(True, 0, "downloaded", searching=True) == EMPTY_KEY


def test_a_repeat_is_the_same_text_within_the_window():
    assert is_repeat(("a", 10.0), "a", now=10.2)
    assert not is_repeat(("a", 10.0), "a", now=11.0)
    assert not is_repeat(("a", 10.0), "b", now=10.1)
    assert not is_repeat(None, "a", now=10.1)


def _dialog(loaded, messages, media_filter="all"):
    spoken = []
    dialog = NS(
        _media_loaded=loaded, _media_messages=messages, _media_filter=media_filter,
        _media_query="", _i18n=NS(t=lambda key: key),
        _mw=NS(speak_output=NS(output=spoken.append)),
    )
    dialog._media_status_key = lambda: ConversationDataDialog._media_status_key(dialog)
    return dialog, spoken


def test_loading_is_spoken():
    dialog, spoken = _dialog(False, [])
    ConversationDataDialog._announce_media_status(dialog)
    assert spoken == [LOADING_KEY]


def test_an_empty_category_is_spoken_once_for_a_double_event():
    dialog, spoken = _dialog(True, [], "downloaded")
    ConversationDataDialog._announce_media_status(dialog)
    ConversationDataDialog._announce_media_status(dialog)
    assert spoken == [EMPTY_DOWNLOADED_KEY]


def test_a_list_with_rows_is_never_announced():
    dialog, spoken = _dialog(True, [{}])
    ConversationDataDialog._announce_media_status(dialog)
    assert spoken == []


def test_the_history_landing_marks_it_loaded_and_speaks_only_while_shown():
    for shown in (True, False):
        dialog, spoken = _dialog(False, [])
        dialog._refresh_media_list = lambda: None
        dialog._media_tab_is_shown = lambda s=shown: s
        dialog._announce_media_status = lambda s=shown, sp=spoken: sp.append("announced")
        ConversationDataDialog._on_media_history_loaded(dialog)
        assert dialog._media_loaded is True
        assert spoken == (["announced"] if shown else [])


def test_opening_the_tab_announces_status():
    dialog, spoken = _dialog(False, [])
    dialog._media_tab_is_shown = lambda: True
    dialog._announce_media_status = lambda: spoken.append("announced")
    ConversationDataDialog._on_notebook_page_changed(dialog, NS(Skip=lambda: None))
    assert spoken == ["announced"]
