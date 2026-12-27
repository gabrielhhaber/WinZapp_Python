"""Tests for the Unicode normalization choice in searches.

Settings > Geral > "Normalização Unicode nas pesquisas" — a three-way radio
group, "off" by default:

    off   searching matches exactly what was typed (what the app always did)
    nfd   accents ignored: "reuniao" finds "reunião"
    nfkd  accents AND compatibility forms: "fi" also finds the "ﬁ" ligature

The two folding levels are separate choices rather than one checkbox because
they are different trades, not degrees of the same one: NFKD rewrites
characters that have nothing to do with accents, which is not something a user
asking to ignore accents should get by surprise.

Both searches the user can type into read the same setting: the conversation
list (Ctrl+F, MainWindow.add_chats_to_ui) and messages inside a conversation
(Ctrl+Shift+F, ConversationsPanel._on_search_text_changed). The panel is a
wx.Panel and cannot be instantiated without a running wx.App, so the search
runs against a stub — same approach as
tests/test_conversation_search_ignores_decorations.py.
"""

import pytest

from core.utils import (
    SEARCH_NORMALIZATION_MODES,
    normalize_for_search,
    search_normalization_mode,
)
from ui.conversations import ConversationsPanel


class TestModeCanonicalization:
    def test_the_three_modes_are_ordered_as_the_radio_group_shows_them(self):
        # settings store the string; the dialog stores/reads the index.
        assert SEARCH_NORMALIZATION_MODES == ("off", "nfd", "nfkd")

    @pytest.mark.parametrize("raw,expected", [
        ("off", "off"), ("nfd", "nfd"), ("nfkd", "nfkd"),
        ("NFD", "nfd"), ("  NFKD  ", "nfkd"),
    ])
    def test_accepts_the_stored_strings(self, raw, expected):
        assert search_normalization_mode(raw) == expected

    @pytest.mark.parametrize("raw", ["", "nfc", "yes", "1", 7, [], {}, True, False, None])
    def test_anything_unrecognised_falls_back_to_off(self, raw):
        """A missing key, a typo or a hand-edited settings.json must not
        silently turn folding on — "off" is the only mode that cannot
        surprise anyone. Booleans are in here deliberately: they are not a
        supported value, just one more thing that reads as off."""
        assert search_normalization_mode(raw) == "off"


class TestOff:
    def test_is_plain_lowercase(self):
        assert normalize_for_search("Reunião", "off") == "reunião"

    def test_does_not_fold_accents(self):
        # The default must not silently change what searching matches.
        assert normalize_for_search("reuniao", "off") not in normalize_for_search("Reunião", "off")

    def test_is_the_default(self):
        assert normalize_for_search("Reunião") == normalize_for_search("Reunião", "off")


class TestNfd:
    @pytest.mark.parametrize("typed,real", [
        ("reuniao", "reunião"),
        ("acao", "ação"),
        ("nao", "não"),
        ("reunion", "reunión"),
        ("wiadomosc", "wiadomość"),
        ("uber", "über"),
        ("ines", "Inês"),
    ])
    def test_folds_accents(self, typed, real):
        assert normalize_for_search(typed, "nfd") in normalize_for_search(real, "nfd")

    def test_leaves_compatibility_characters_alone(self):
        """The whole reason NFKD is a separate choice: asking to ignore
        accents must not also rewrite "½" or the "ﬁ" ligature."""
        assert normalize_for_search("½", "nfd") == "½"
        assert normalize_for_search("ﬁ", "nfd") == "ﬁ"


class TestNfkd:
    def test_folds_accents_too(self):
        assert normalize_for_search("reuniao", "nfkd") in normalize_for_search("reunião", "nfkd")

    @pytest.mark.parametrize("typed,real", [
        ("fi", "ﬁ"),            # ligature
        ("1", "①"),             # enclosed digit
        ("2", "²"),             # superscript
        ("abc", "ａｂｃ"),        # full-width
    ])
    def test_folds_compatibility_forms(self, typed, real):
        assert normalize_for_search(typed, "nfkd") in normalize_for_search(real, "nfkd")

    def test_half_becomes_its_spelled_out_form(self):
        # "½" decomposes to "1⁄2" (with U+2044 FRACTION SLASH), not "1/2".
        assert normalize_for_search("½", "nfkd") == "1⁄2"


class TestLimitsOfBothFoldingModes:
    @pytest.mark.parametrize("mode", ["nfd", "nfkd"])
    def test_stroked_letters_are_not_folded(self, mode):
        """Documents a real limit rather than pretending it works: "ł", "ø"
        and "đ" are single codepoints with no decomposition, so they survive
        folding. Anything promising otherwise needs a transliteration table."""
        assert normalize_for_search("lodka", mode) not in normalize_for_search("łódka", mode)

    @pytest.mark.parametrize("mode", SEARCH_NORMALIZATION_MODES)
    def test_empty_and_none_are_safe(self, mode):
        assert normalize_for_search("", mode) == ""
        assert normalize_for_search(None, mode) == ""


class _FakeSearchField:
    def __init__(self, value=""):
        self._value = value

    def GetValue(self):
        return self._value


class _FakeMainWindow:
    def __init__(self, mode):
        self._mode = mode

    def _search_normalization_mode(self):
        return self._mode


class _Stub:
    _is_separator = ConversationsPanel._is_separator
    _message_search_text = ConversationsPanel._message_search_text
    _run_message_search = ConversationsPanel._run_message_search
    _cancel_stored_search = ConversationsPanel._cancel_stored_search
    _start_stored_search = lambda self, query, fold: None  # database part: test_chat_search_stored_history.py

    def __init__(self, messages, mode):
        self._sorted_messages = messages
        self._search_field = _FakeSearchField("")
        self._search_results = []
        self._search_result_idx = -1
        self.main_window = _FakeMainWindow(mode)

    def _is_system_event(self, msg):
        return False

    def _sender_label(self, msg):
        return msg.get("_sender", "")

    def _get_message_content(self, msg):
        return msg.get("_body", "")

    def _get_context_info(self, msg):
        return None

    def search(self, query):
        self._search_field = _FakeSearchField(query)
        self._run_message_search()
        return self._search_results


def _msg(msg_id, body, sender="Fulano"):
    return {
        "key": {"id": msg_id, "fromMe": False},
        "messageType": "conversation",
        "_sender": sender,
        "_body": body,
    }


class TestConversationSearchHonoursTheSetting:
    def test_accentless_query_misses_when_off(self):
        panel = _Stub([_msg("T1", "a reunião é amanhã")], mode="off")

        assert panel.search("reuniao") == []

    @pytest.mark.parametrize("mode", ["nfd", "nfkd"])
    def test_accentless_query_matches_when_folding(self, mode):
        panel = _Stub([_msg("T1", "a reunião é amanhã")], mode=mode)

        assert panel.search("reuniao") == ["T1"]

    @pytest.mark.parametrize("mode", SEARCH_NORMALIZATION_MODES)
    def test_accented_query_matches_in_every_mode(self, mode):
        panel = _Stub([_msg("T1", "a reunião é amanhã")], mode=mode)

        assert panel.search("reunião") == ["T1"]

    def test_only_nfkd_matches_a_ligature(self):
        panel_nfd = _Stub([_msg("T1", "o arquivo ﬁnal")], mode="nfd")
        panel_nfkd = _Stub([_msg("T1", "o arquivo ﬁnal")], mode="nfkd")

        assert panel_nfd.search("final") == []
        assert panel_nfkd.search("final") == ["T1"]

    def test_folding_also_applies_to_the_sender_name(self):
        panel = _Stub([_msg("T1", "oi", sender="Inês")], mode="nfd")

        assert panel.search("ines") == ["T1"]

    def test_unrelated_messages_still_do_not_match(self):
        """Folding must widen what counts as equal, not what counts as a
        match — a query that shares no letters stays a miss."""
        panel = _Stub([_msg("T1", "a reunião é amanhã")], mode="nfkd")

        assert panel.search("orçamento") == []


# -- the table-driven fold must equal the character scan it replaced ----------

def _reference(text, mode):
    """The implementation before the lookup table: the specification."""
    import unicodedata
    text = (text or "").lower()
    mode = search_normalization_mode(mode)
    if mode == "off":
        return text
    form = "NFD" if mode == "nfd" else "NFKD"
    return "".join(ch for ch in unicodedata.normalize(form, text)
                   if not unicodedata.combining(ch))


@pytest.mark.parametrize("mode", ["off", "nfd", "nfkd"])
def test_every_single_code_point_folds_as_before(mode):
    # Planes 0-3 hold every assigned character that decomposes; surrogates are
    # included on purpose (a lone one can reach a message body).
    for code in range(0x40000):
        ch = chr(code)
        assert normalize_for_search(ch, mode) == _reference(ch, mode), hex(code)


EXAMPLES = [
    "čevapi", "ćevapi", "cevapi", "Šećer", "šećer", "secer", "Đorđe", "đorđe",
    "Djordje", "dorde", "Hadžirović", "hadzirovic", "Željezničar", "zeljeznicar",
    "SARAJEVO", "São Paulo", "Sao Paulo", "Straße", "Strasse", "Привет", "привет",
    "łódka", "İstanbul", "ıı", "ﬁ ½ ① Ａ", "e\u0301 é", "a\u0323\u0301",
    "😀 👨‍👩‍👧 ❤️ 🇧🇦 👍🏽", "tab\tnew\nline  double\u00a0nbsp\u2003em", "\x00\x1f\x7f",
    "한글 漢字 かな ｶﾅ", "",
]


@pytest.mark.parametrize("mode", ["off", "nfd", "nfkd"])
def test_the_documented_examples_fold_as_before(mode):
    for text in EXAMPLES:
        assert normalize_for_search(text, mode) == _reference(text, mode), text


@pytest.mark.parametrize("mode", ["nfd", "nfkd"])
def test_random_texts_fold_as_before(mode):
    import random
    rng = random.Random(20260101)
    pools = [
        "abcdefgh ABCDEFGH 0123 .,!?",
        "čćšžđČĆŠŽĐ áéíóúãõçñüöäß łøæœİı",
        "абвгдеёжзийклмнопрстуфхцчшщъыьэюя АБВГД",
        "😀👍🏽❤️\u200d\u200f\ufe0f\u0301\u0323",
        "ﬁ½①Ａｶ한漢",
    ]
    alphabet = "".join(pools)
    for _ in range(3000):
        pool = rng.choice(pools + [alphabet])
        text = "".join(rng.choice(pool) for _ in range(rng.randint(0, 60)))
        assert normalize_for_search(text, mode) == _reference(text, mode), repr(text)
        # mostly ASCII with the odd accent: the case the lookup is for
        mixed = "".join(rng.choice("abc def ") if rng.random() < 0.9 else rng.choice(alphabet)
                        for _ in range(rng.randint(0, 80)))
        assert normalize_for_search(mixed, mode) == _reference(mixed, mode), repr(mixed)


def test_the_fold_table_does_not_grow_without_bound():
    from core import utils
    table = utils._FOLD_TABLES["nfd"]
    before = len(table)
    for code in range(0x100, 0x100 + utils._FOLD_TABLE_LIMIT + 500):
        chr_text = chr(code)
        if not (0xD800 <= code <= 0xDFFF):
            normalize_for_search(chr_text, "nfd")
    assert len(table) <= utils._FOLD_TABLE_LIMIT
    assert before <= len(table)
