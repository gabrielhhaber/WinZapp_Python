"""What the status bar says, as a screen reader reads it (NVDA+End joins the
fields with a space): every piece is its own sentence, and the selected-messages
piece comes from the explicit selection, not from the row the list highlights."""
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from core import status_bar as sb
from core.sentence_end import close_sentence
from tests.test_status_bar import I18n, only, panel, window

ROOT = Path(__file__).resolve().parents[1]
LOCALES = ("ar", "cs", "en-US", "es-ES", "it", "pl", "pt-BR", "pt-PT", "ro", "tr-TR")


def fields(items, values):
    return sb.compose_fields(I18n(), items, values)


def spoken(items, values):
    return " ".join(fields(items, values))


class TestSentences:
    def test_the_examples_of_the_request(self):
        items = only("connection", "sync", "unread")
        values = {"connection": "online", "last_sync": 1_700_000_000, "unread_messages": 1,
                  "unread_chats": 1}
        text = spoken(items, values)
        assert re.fullmatch(r"Connected\. Last synchronization: [^.]+\. Unread messages: 1\. "
                            r"Unread chats: 1\.", text), text
        assert spoken(only("connection", "chat_selected"),
                      {"connection": "online", "chat_selected": 2}) == "Connected. Selected messages: 2."
        assert spoken(only("connection"), {"connection": "offline"}) == "Disconnected."

    def test_every_field_ends_in_a_pause_once(self):
        values = {"connection": "online", "unread_messages": 15, "unread_chats": 3, "chats": 4,
                  "recording_seconds": 7, "playback": (83, 225), "transfer_percent": 12,
                  "account": "ana.", "background": "Syncing", "search_results": 0}
        for field in fields(only(*sb.ITEM_IDS), values):
            assert field == field.strip() and not field.endswith("..")
            assert not re.search(r"\s[.,;:]|[.,]{2}", field), field
            assert close_sentence(field) == field            # idempotent: closing twice changes nothing

    def test_an_ellipsis_already_pauses_and_is_not_followed_by_a_dot(self):
        assert fields(only("background"), {"background": "Syncing..."}) == ["Syncing..."]

    def test_values_that_carry_marks_are_kept(self):
        out = fields(only("sync", "playback", "account", "transfer_progress"),
                     {"syncing": False, "last_sync": 1_700_000_000, "playback": (83, 225),
                      "account": "Ana Maria Jr.", "transfer_percent": 45})
        assert any("Last synchronization: " in f and ":" in f.split(": ", 1)[1] for f in out)
        assert "Playing: 1:23 of 3:45." in out
        assert "Account: Ana Maria Jr." in out and "Account: Ana Maria Jr.." not in out
        assert "Transfer progress: 45%." in out

    def test_unicode_and_file_names_stay(self):
        assert fields(only("background"), {"background": "Preuzimanje: izvještaj.pdf"}) == \
            ["Preuzimanje: izvještaj.pdf."]
        assert fields(only("account"), {"account": "Çağrı 😊"}) == ["Account: Çağrı 😊."]

    def test_missing_information_leaves_no_empty_sentence(self):
        assert fields(only(*sb.ITEM_IDS), {}) == []
        assert spoken(only("connection", "sync", "unread"), {"connection": "online"}) == "Connected."

    @pytest.mark.parametrize("flags", range(16))
    def test_any_combination_of_available_items(self, flags):
        available = {"connection": "online", "chats": 3, "failed": 1, "pending": 2}
        keys = list(available)
        values = {k: v for i, (k, v) in enumerate(available.items()) if flags >> i & 1}
        out = fields(only("connection", "chats", "failed", "pending"), values)
        assert len(out) == len(values)
        assert all(f.endswith(".") and f == f.strip() and ".." not in f for f in out)
        assert keys                                              # (all four items are known)


class TestSelection:
    def test_a_focused_row_without_a_selection_says_nothing(self):
        values = panel(selected_messages=set()).status_bar_context()     # GetSelectedItemCount() is 1
        assert "chat_selected" not in values
        assert fields(only("chat_selected"), values) == []

    def test_one_selected_message_has_its_own_sentence(self):
        values = panel(selected_messages={"A"}).status_bar_context()
        assert values["chat_selected"] == 1
        assert fields(only("chat_selected"), values) == ["One message selected."]

    def test_two_or_more_give_the_real_count(self):
        values = panel(selected_messages={"A", "B"}).status_bar_context()
        assert fields(only("chat_selected"), values) == ["Selected messages: 2."]

    def test_undoing_the_last_selection_removes_it_at_once(self):
        stub = panel(selected_messages={"A"})
        assert stub.status_bar_context()["chat_selected"] == 1
        stub.selected_messages.clear()
        assert "chat_selected" not in stub.status_bar_context()

    def test_a_selected_message_that_left_the_list_is_not_counted(self):
        stub = panel(selected_messages={"A", "GONE"})          # revoked or deleted meanwhile
        assert stub.status_bar_context()["chat_selected"] == 1

    def test_a_zero_count_is_never_shown(self):
        assert fields(only("chat_selected"), {"chat_selected": 0}) == []


class TestWhatTheBarReallyGets:
    def test_the_text_given_to_the_status_bar_and_an_unchanged_text_is_not_set_again(self):
        win = window()
        win.settings = {"status_bar_items": [{"id": "connection", "on": True},
                                             {"id": "unread", "on": True}]}
        shown = []
        win.status_bar = SimpleNamespace(
            IsShown=lambda: True, SetFieldsCount=lambda n: None, SetStatusWidths=lambda w: None,
            SetStatusText=lambda text, i: shown.append((i, text)))
        win.i18n = I18n()
        win._status_bar_fields = None
        win._status_bar_dirty = True
        win._status_bar_values = lambda: {"connection": "online", "unread_messages": 1,
                                          "unread_chats": 1}
        from main_window.status_bar import StatusBarMixin
        import main_window.status_bar as module
        module_items = module.sb.items_of
        module.sb.items_of = lambda s: only("connection", "unread")
        try:
            StatusBarMixin._paint_status_bar(win)
            first = list(shown)
            StatusBarMixin._paint_status_bar(win)
        finally:
            module.sb.items_of = module_items
        assert first == [(0, "Connected."), (1, "Unread messages: 1. Unread chats: 1.")]
        assert shown == first


class TestTranslations:
    def _entries(self, locale):
        import polib
        po = polib.pofile(str(ROOT / "translations" / locale / "LC_MESSAGES" / "winzapp.po"))
        return {e.msgctxt: e.msgstr for e in po}

    @pytest.mark.parametrize("locale", LOCALES)
    def test_two_facts_are_two_sentences_with_their_placeholders(self, locale):
        entries = self._entries(locale)
        for key, first, second in (("status_bar_unread", "{messages}", "{chats}"),
                                   ("status_bar_transfers", "{uploads}", "{downloads}")):
            text = entries[key]
            assert text.count(first) == 1 and text.count(second) == 1, (locale, key)
            between = text[text.index(first) + len(first):text.index(second)]
            assert between.lstrip().startswith("."), (locale, key, between)
            assert not re.search(r"[,\u060c]", between), (locale, key)
        assert entries["status_bar_chat_selected_one"].strip()
        assert "{count}" in entries["status_bar_chat_selected"]
        assert "{" not in entries["status_bar_chat_selected_one"]

    def test_changing_the_language_changes_the_bar_at_once(self):
        class Switchable:
            def __init__(self):
                self.table = {"status_bar_connected": "Connected"}

            def t(self, key):
                return self.table[key]
        i18n = Switchable()
        assert sb.compose_fields(i18n, only("connection"), {"connection": "online"}) == ["Connected."]
        i18n.table["status_bar_connected"] = "Conectado"
        assert sb.compose_fields(i18n, only("connection"), {"connection": "online"}) == ["Conectado."]
