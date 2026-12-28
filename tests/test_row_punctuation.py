"""The punctuation WinZapp adds when it puts a message row together
(ui/conversation_panel/row_punctuation.py, used by row_reading.py).

Presentation only: the tests also prove the message itself is never touched.
Nothing here opens a window: the real row renderer runs on the stub panel of
test_hide_unnamed_sender_numbers.
"""
import json
import pathlib
import re
import time

import pytest

from ui.conversation_panel import row_punctuation as rp
from ui.conversation_panel.row_punctuation import close_sentence, ends_with_pause

ROOT = pathlib.Path(__file__).resolve().parents[1]

# (what the user wrote, what stands before the time)
ENDINGS = [
    # plain text and the marks that already pause
    ("Znam", "Znam."), ("Znam.", "Znam."), ("Znam,", "Znam,"), ("Znam?", "Znam?"),
    ("Znam!", "Znam!"), ("Evo:", "Evo:"), ("Znam;", "Znam;"), ("Znam...", "Znam..."),
    ("Znam\u2026", "Znam\u2026"), ("Znam?!", "Znam?!"), ("Znam!?", "Znam!?"),
    ("Znam!!!", "Znam!!!"), ("Znam???", "Znam???"), ("Znam\u2025", "Znam\u2025"),
    # quotes and brackets
    ('Rekla sam "da"', 'Rekla sam "da".'), ('Rekla sam "da!"', 'Rekla sam "da!"'),
    ("Rekla sam \u201eda\u201c", "Rekla sam \u201eda\u201c."), ("Rekla sam \u201eda!\u201c", "Rekla sam \u201eda!\u201c"),
    ("Rekla sam \u00abda\u00bb", "Rekla sam \u00abda\u00bb."), ("Rekla sam \u00abda?\u00bb", "Rekla sam \u00abda?\u00bb"),
    ("Vidimo se (valjda)", "Vidimo se (valjda)."), ("Vidimo se (valjda!)", "Vidimo se (valjda!)"),
    ("Vidimo se [valjda]", "Vidimo se [valjda]."), ("Vidimo se {valjda?}", "Vidimo se {valjda?}"),
    ("Znam.)", "Znam.)"), ("(Znam.)", "(Znam.)"),
    # blanks
    ("Znam  ", "Znam."), ("Znam\t", "Znam."), ("Znam\n\n", "Znam."), ("Znam. \n ", "Znam."),
    ("Znam\u00a0", "Znam."), ("Znam\u3000", "Znam."), ("Znam!\u2003", "Znam!"),
    # multi line: only the end matters
    ("Prvi red.\nDrugi red", "Prvi red.\nDrugi red."), ("Prvi red\nDrugi red!", "Prvi red\nDrugi red!"),
    # emoji
    ("Vidimo se sutra \U0001F60A", "Vidimo se sutra \U0001F60A."),
    ("Vidimo se sutra! \U0001F60A", "Vidimo se sutra! \U0001F60A"),
    ("Stvarno? \U0001F602", "Stvarno? \U0001F602"),
    ("Ne zna\u0161 da odmori\u0161\U0001F643", "Ne zna\u0161 da odmori\u0161\U0001F643."),
    ("Super \U0001F44D\U0001F3FD", "Super \U0001F44D\U0001F3FD."),
    ("Super! \U0001F44D\U0001F3FD", "Super! \U0001F44D\U0001F3FD"),
    ("Porodica \U0001F468\u200d\U0001F469\u200d\U0001F467", "Porodica \U0001F468\u200d\U0001F469\u200d\U0001F467."),
    ("Dolazim \U0001F1E7\U0001F1E6", "Dolazim \U0001F1E7\U0001F1E6."),
    ("Dolazim. \U0001F1E7\U0001F1E6", "Dolazim. \U0001F1E7\U0001F1E6"),
    ("Hvala \u2764\ufe0f", "Hvala \u2764\ufe0f."), ("Hvala! \u2764\ufe0f", "Hvala! \u2764\ufe0f"),
    ("\U0001F642", "\U0001F642."),
    # text faces are not a colon
    ("Hvala :)", "Hvala :)."), ("Hvala ;)", "Hvala ;)."), ("Hvala :(", "Hvala :(."), ("Hvala :D", "Hvala :D."),
    # marks that are not pauses
    ("Pogledaj https://primjer.ba/a_b/c", "Pogledaj https://primjer.ba/a_b/c."),
    ("Pi\u0161i na ana@primjer.ba", "Pi\u0161i na ana@primjer.ba."), ("Zovi +387 61 123 456", "Zovi +387 61 123 456."),
    ("Cijena 3.5", "Cijena 3.5."), ("Sastanak u 10:30", "Sastanak u 10:30."), ("Do 12.12.2026", "Do 12.12.2026."),
    ("Dr", "Dr."), ("rock'n'roll'", "rock'n'roll'."), ("a/b", "a/b."), ("a_b", "a_b."), ("a-b-", "a-b-."),
    ("50%", "50%."),
    # other scripts
    ("\u0645\u0631\u062d\u0628\u0627\u061f", "\u0645\u0631\u062d\u0628\u0627\u061f"),
    ("\u0646\u0639\u0645\u060c", "\u0646\u0639\u0645\u060c"), ("\u0646\u0639\u0645\u061b", "\u0646\u0639\u0645\u061b"),
    ("\u0645\u0631\u062d\u0628\u0627", "\u0645\u0631\u062d\u0628\u0627."),
    ("\u0645\u0631\u062d\u0628\u0627\u061f\u200f", "\u0645\u0631\u062d\u0628\u0627\u061f\u200f"),
    ("\u0645\u0631\u062d\u0628\u0627\u200f", "\u0645\u0631\u062d\u0628\u0627\u200f."),
    ("\u4f60\u597d\u3002", "\u4f60\u597d\u3002"), ("\u4f60\u597d", "\u4f60\u597d."),
    ("\u4f60\u597d\uff01", "\u4f60\u597d\uff01"), ("\u300c\u4f60\u597d\u3002\u300d", "\u300c\u4f60\u597d\u3002\u300d"),
    ("\u3053\u3093\u306b\u3061\u306f\u3001", "\u3053\u3093\u306b\u3061\u306f\u3001"),
    ("\uff21\uff22\uff23\uff0e", "\uff21\uff22\uff23\uff0e"), ("\uff21\uff22\uff23", "\uff21\uff22\uff23."),
    ("\u0417\u043d\u0430\u043c", "\u0417\u043d\u0430\u043c."), ("\u0417\u043d\u0430\u043c!", "\u0417\u043d\u0430\u043c!"),
    ("\u0106ao, \u0161to ima\u0161", "\u0106ao, \u0161to ima\u0161."), ("\u0110ur\u0111ica?", "\u0110ur\u0111ica?"),
    ("e\u0301", "e\u0301."), ("\u0391\u03b3\u03c1\u03af\u03bf\u03bd\u037e", "\u0391\u03b3\u03c1\u03af\u03bf\u03bd\u037e"),
    # nothing to close
    ("", ""), ("   ", "   "),
]


@pytest.mark.parametrize("text,expected", ENDINGS, ids=[repr(t)[:30] for t, _ in ENDINGS])
def test_the_end_of_the_message_is_closed_only_when_it_does_not_pause_already(text, expected):
    assert close_sentence(text) == expected


@pytest.mark.parametrize("text,expected", ENDINGS, ids=[repr(t)[:30] for t, _ in ENDINGS])
def test_closing_twice_changes_nothing(text, expected):
    assert close_sentence(close_sentence(text)) == close_sentence(text)


def test_the_automatic_marks_never_stack_up():
    for text, _ in ENDINGS:
        closed = close_sentence(text)
        assert not re.search(r"\.\.(?!\.)|\.,|\?\.|!\.|,\.|:\.|;\.| \.", closed[len(text.rstrip()) - 1:] if text.strip() else ""), (text, closed)


def test_a_face_made_of_a_colon_is_not_a_pause_but_a_real_colon_is():
    assert not ends_with_pause("Hvala :)") and ends_with_pause("Evo:")


@pytest.mark.parametrize("tail", ["\U0001F600", ")", "\u200b", "\u200f"])
def test_a_message_ending_in_thousands_of_marks_costs_the_same_as_any_other(tail):
    text = "x" + tail * 30000
    started = time.perf_counter()
    for _ in range(100):
        close_sentence(text)
    assert (time.perf_counter() - started) / 100 < 0.0005
    assert close_sentence("Znam!" + tail * 30) == "Znam!" + tail * 30
    assert close_sentence(text).endswith(".")


def test_only_the_end_is_looked_at_so_a_long_message_costs_nothing_extra():
    long = "rije\u010d " * 20000
    started = time.perf_counter()
    for _ in range(200):
        close_sentence(long)
    assert time.perf_counter() - started < 1.0


# ── through the real renderer ─────────────────────────────────────────────

from tests.test_hide_unnamed_sender_numbers import _MW, _Panel, PHONE  # noqa: E402


class Panel(_Panel):
    """These rows are the ones with every optional pause checked; the default
    rows are in tests/test_row_pauses.py."""
    status = ""
    when = ""
    reactions = None
    placement = None

    def __init__(self, mw, *args, **kwargs):
        mw.settings["user_interface"]["message_row_pauses"] = list(rp.PAUSE_OPTIONS)
        super().__init__(mw, *args, **kwargs)

    def _extract_timestamp(self, msg):
        return 1 if self.when else 0

    def _format_date(self, ts):
        return self.when

    def _map_status(self, msg):
        return self.status

    def _reaction_counts(self, msg_id):
        return dict(self.reactions or {})


class _English:
    _words = {"replying_to": "replying to {name}", "quoted_message_label": "quoted message",
              "reactions_label": "Reactions", "total_label": "total", "of": "of"}

    def t(self, key):
        return self._words.get(key, key)


def _msg(body, **context):
    msg = {"key": {"id": "m1", "remoteJid": PHONE, "fromMe": False}, "pushName": "Kristina",
           "messageType": "conversation", "message": {"conversation": body}}
    if context:
        msg["contextInfo"] = context
    return msg


def _row(body, *, status="", when="13:27", reactions=None, quoted=None, mode="classic", sender="Kristina"):
    mw = _MW(False)
    mw.i18n = _English()
    mw.contacts[PHONE] = {"name": sender}
    panel = Panel(mw, PHONE, mode)
    panel.status, panel.when, panel.reactions = status, when, reactions
    context = {"participant": PHONE, "quotedMessage": {"conversation": quoted}} if quoted else {}
    return panel._render_message_line(_msg(body, **context))


class TestRowsAsTheUserHearsThem:
    def test_the_message_then_the_time(self):
        assert _row("Mislim da nisi") == "Kristina: Mislim da nisi. 13:27"

    def test_a_question_keeps_its_own_mark(self):
        assert _row("Znam?") == "Kristina: Znam? 13:27"

    def test_a_status_ends_the_row_with_a_full_stop(self):
        assert _row("Dobro jutro", status="Sent", when="08:15") == "Kristina: Dobro jutro. 08:15, Sent."
        assert _row("Dobro jutro!", status="Delivered", when="08:15") == "Kristina: Dobro jutro! 08:15, Delivered."

    def test_a_message_with_neither_time_nor_status_gets_nothing_added(self):
        assert _row("Znam", when="") == "Kristina: Znam"

    def test_the_quoted_message_follows_as_a_sentence_with_a_capital(self):
        mw = _MW(False)
        assert "quoted message" in mw.i18n.t("quoted_message_label")
        line = _row("Naravno da znam!", quoted="Jesi li sigurna?", when="13:39")
        assert line == "Kristina, replying to Kristina: Naravno da znam! 13:39.\nQuoted message: Jesi li sigurna?"

    def test_the_example_of_the_report(self):
        line = _row("Itekako znam. Ali ti mo\u017eda nisam pri\u010dao o tome. \U0001F642", status="Delivered",
                    when="13:38", quoted="Ne zna\u0161 da odmori\u0161\U0001F643")
        assert line == ("Kristina, replying to Kristina: Itekako znam. Ali ti mo\u017eda nisam pri\u010dao o tome. "
                        "\U0001F642 13:38, Delivered.\nQuoted message: Ne zna\u0161 da odmori\u0161\U0001F643.")

    def test_reactions_are_a_sentence_after_the_quote(self):
        line = _row("Znam!", status="Delivered", when="13:38", quoted="Jesi li sigurna?",
                    reactions={"\U0001F44D": 1})
        assert line.endswith("Quoted message: Jesi li sigurna?\nReactions: \U0001F44D, 1 total.")

    def test_a_quote_that_does_not_end_in_a_mark_is_closed_before_the_reactions(self):
        line = _row("Znam", quoted="Ne znam", reactions={"\U0001F44D": 2})
        assert line.endswith("Quoted message: Ne znam.\nReactions: \U0001F44D, 2 total.")

    def test_no_quote_no_reactions_no_label(self):
        line = _row("Znam", status="Read")
        assert "Quoted" not in line and "Reactions" not in line

    def test_the_status_change_in_place_never_brings_the_old_marks_back(self):
        sent = _row("Znam", status="Sent")
        read = _row("Znam", status="Read")
        assert sent == "Kristina: Znam. 13:27, Sent." and read == "Kristina: Znam. 13:27, Read."

    def test_one_message_is_one_line_in_both_list_controls(self):
        for mode in ("classic", "listbox"):
            line = _row("Znam", quoted="Citat", status="Read", reactions={"\U0001F44D": 1}, mode=mode)
            assert "\u2028" not in line and "\r" not in line
            assert line.count("\n") == 2

    def test_the_body_with_its_own_lines_keeps_them(self):
        line = _row("Prvi\nDrugi", status="Read")
        assert line.startswith("Kristina: Prvi\nDrugi. 13:27")

    @pytest.mark.parametrize("body", [t for t, _ in ENDINGS if t.strip()])
    def test_no_row_has_a_stray_mark_or_a_double_space_we_added(self, body):
        line = _row(body, status="Delivered", quoted="Citat", reactions={"\U0001F44D": 1})
        tail = line[line.index(body.rstrip()) + len(body.rstrip()):]
        assert not re.search(r" [,.]|\.\.(?!\.)|\.,|,,|:\.|;\.|\?\.|!\.|  ", tail), (body, tail)
        assert body.rstrip() in line


class TestTheOriginalIsNeverTouched:
    def test_what_is_copied_is_the_message_not_the_row(self):
        from ui.conversation_panel.message_rendering import MessageRenderingMixin
        message = _msg("Znam")
        assert MessageRenderingMixin._message_text_with_names(Panel(_MW(False)), message) == "Znam"
        _row("Znam")
        assert message["message"]["conversation"] == "Znam"

    def test_the_record_is_not_changed_by_rendering(self):
        message = _msg("Znam", participant=PHONE, quotedMessage={"conversation": "Citat"})
        before = json.dumps(message, sort_keys=True)
        mw = _MW(False)
        Panel(mw, PHONE)._render_message_line(message)
        assert json.dumps(message, sort_keys=True) == before


def test_the_quoted_label_has_a_capital_in_every_language():
    po = sorted((ROOT / "translations").glob("*/LC_MESSAGES/winzapp.po"))
    assert len(po) == 10
    for path in po:
        text = path.read_text(encoding="utf-8")
        match = re.search(r'msgctxt "quoted_message_label"\nmsgid ".*"\nmsgstr "(.*)"', text)
        assert match and match.group(1), path
        label = match.group(1)
        shown = label[:1].upper() + label[1:]
        assert shown and not shown.startswith(" ")


class TestRowsWithNothingBeforeTheMetadata:
    @pytest.mark.parametrize("profile", ["default", "content_first", "concise"])
    def test_an_empty_lead_leaves_no_leading_blank(self, profile):
        from ui.conversation_panel.row_reading import compose_row_line
        parts = {"body": "", "sender": "", "replying_to": "", "hide_sender": True, "system": True,
                 "time": "10:30", "status": "Read", "quoted": "Quoted message: hi"}
        line = compose_row_line(parts, profile, pauses=frozenset(rp.PAUSE_OPTIONS))
        assert line == line.strip() and "  " not in line and line.startswith(("10:30", "Quoted"))

    def test_a_blank_message_part_is_left_out_of_a_custom_order(self):
        from ui.conversation_panel import row_order as ro
        assert ro.compose_row((ro.MESSAGE, ro.TIME, ro.SENDER, ro.REPLY, ro.STATUS),
                              "  ", "Bob", "", "10:30", "Read", True) == "10:30, Bob, Read."

    def test_the_custom_order_keeps_the_message_and_its_metadata_on_one_line_by_default(self):
        from ui.conversation_panel import row_order as ro
        assert ro.compose_row(ro.MESSAGE_FIRST, "hi", "Bob", "", "", "", True) == "hi. Bob"


def test_a_body_that_contains_the_position_text_is_still_shown_whole():
    from tests.test_hide_unnamed_sender_numbers import _MW
    panel = Panel(_MW(False), PHONE, "listbox")
    panel.main_window.settings["user_interface"]["show_listbox_item_count"] = True
    panel.main_window.i18n = _English()
    msg = _msg("chapter 4 of 9")
    line = panel._render_message_line(msg, index=3, total=9)
    assert "chapter 4 of 9. 4 of 9" in line


class TestWhatCountsAsAnEmoji:
    """Only emoji are skipped when looking for a pause before them. Symbols that
    are not emoji (copyright, degree, math) end a sentence like any letter."""

    @pytest.mark.parametrize("text", ["Gotovo.\u00a9", "Gotovo. \u00ae", "Gotovo. \u2122", "Gotovo. 25\u00b0",
                                      "Gotovo. \u2211", "Gotovo. \u00b1", "Gotovo. \u00d7", "Gotovo. \u2192",
                                      "Gotovo. \u2260", "Gotovo. \u221e"])
    def test_a_symbol_that_is_no_emoji_is_not_skipped(self, text):
        assert not ends_with_pause(text)
        assert close_sentence(text) == text + "."

    @pytest.mark.parametrize("text", ["Gotovo! \u00a9\ufe0f", "Gotovo! \u00ae\ufe0f", "Gotovo! \u2122\ufe0f",
                                      "Gotovo! \u2194\ufe0f", "Gotovo! \u2764\ufe0f", "Gotovo! \u2705",
                                      "Gotovo! \U0001F1E7\U0001F1E6", "Gotovo! \U0001F3F4\U000E0067\U000E007F",
                                      "Gotovo! 1\ufe0f\u20e3", "Gotovo! \U0001F468\U0001F3FB\u200d\U0001F4BB"])
    def test_a_real_emoji_after_a_pause_is_skipped(self, text):
        assert ends_with_pause(text)
        assert close_sentence(text) == text

    @pytest.mark.parametrize("text", ["Hi! \u2139\ufe0f", "Hi! \u2328\ufe0f", "Hi! \u23cf\ufe0f"])
    def test_an_emoji_that_python_calls_a_letter_or_that_needs_the_selector(self, text):
        assert close_sentence(text) == text
        assert close_sentence("Hi \u2139") == "Hi \u2139."          # without the selector it is text

    @pytest.mark.parametrize("closer", ['"', "\u201d", "\u00bb", ")", "]", "\u300d", "\uff09"])
    def test_a_pause_inside_closing_marks_is_found(self, closer):
        assert close_sentence("Rekla je: da!" + closer) == "Rekla je: da!" + closer
        assert close_sentence("Rekla je: da" + closer) == "Rekla je: da" + closer + "."

    @pytest.mark.parametrize("emoji_count,closed", [(62, False), (63, False), (64, True), (65, True)])
    def test_the_look_back_edge(self, emoji_count, closed):
        """The pause is the 64th character from the end at 63 emoji, and only
        the last 64 characters are looked at."""
        text = "Znam!" + "\U0001F600" * emoji_count
        assert (close_sentence(text) != text) is closed
        assert close_sentence(text) == (text + "." if closed else text)


class TestEveryKindOfConversation:
    @staticmethod
    def _rows(body="Mislim da nisi", **kw):
        return _row(body, **kw)

    def test_no_status_with_a_quote_separates_the_time_from_it(self):
        assert self._rows(quoted="Jesam li ti pričao?") == (
            "Kristina, replying to Kristina: Mislim da nisi. 13:27.\nQuoted message: Jesam li ti pričao?")

    def test_no_status_with_reactions_separates_the_time_from_them(self):
        assert self._rows(reactions={"\U0001F44D": 1}) == (
            "Kristina: Mislim da nisi. 13:27.\nReactions: \U0001F44D, 1 total.")

    def test_a_status_with_a_quote_and_reactions(self):
        assert self._rows(status="Delivered", quoted="Jesi li sigurna?", reactions={"\U0001F44D": 2}) == (
            "Kristina, replying to Kristina: Mislim da nisi. 13:27, Delivered.\n"
            "Quoted message: Jesi li sigurna?\nReactions: \U0001F44D, 2 total.")

    def test_my_own_message_and_a_reply_to_someone(self):
        mw = _MW(False)
        mw.i18n = _English()
        panel = Panel(mw, PHONE)
        panel.status, panel.when = "Read", "13:38"
        msg = _msg("Itekako znam", participant="5511900000002@s.whatsapp.net",
                   quotedMessage={"conversation": "Ne znaš"})
        msg["key"]["fromMe"] = True
        line = panel._render_message_line(msg)
        assert line.endswith("Itekako znam. 13:38, Read.\nQuoted message: Ne znaš.")
        assert " ," not in line and ". ." not in line

    def test_a_reply_in_a_group(self):
        mw = _MW(False)
        mw.i18n = _English()
        from tests.test_hide_unnamed_sender_numbers import GROUP
        panel = Panel(mw, GROUP)
        panel.when = "09:00"
        msg = _msg("Slazem se!", participant=PHONE, quotedMessage={"conversation": "Idemo?"})
        msg["key"].update(remoteJid=GROUP, participant=PHONE)
        line = panel._render_message_line(msg)
        assert line.endswith("Slazem se! 09:00.\nQuoted message: Idemo?")


class TestWithARealLineBreak:
    """LINE_BREAK is the one place that decides how the quoted message and the
    reactions are separated. These rows are what the rule gives with a line
    feed, so that switching it later changes nothing else."""

    @pytest.fixture(autouse=True)
    def _line_feed(self, monkeypatch):
        monkeypatch.setattr(rp, "LINE_BREAK", "\n")

    def test_the_example_of_the_report(self):
        line = _row("Itekako znam. Ali ti mo\u017eda nisam pri\u010dao o tome. \U0001F642", status="Delivered",
                    when="13:38", quoted="Ne zna\u0161 da odmori\u0161\U0001F643")
        assert line == ("Kristina, replying to Kristina: Itekako znam. Ali ti mo\u017eda nisam pri\u010dao o tome. "
                        "\U0001F642 13:38, Delivered.\nQuoted message: Ne zna\u0161 da odmori\u0161\U0001F643.")

    def test_no_status_still_ends_the_first_line_with_a_full_stop(self):
        assert _row("Mislim da nisi", quoted="Jesam li ti pri\u010dao?", when="13:27") == (
            "Kristina, replying to Kristina: Mislim da nisi. 13:27.\nQuoted message: Jesam li ti pri\u010dao?")

    def test_reactions_follow_on_their_own_line(self):
        line = _row("Znam!", status="Delivered", when="13:38", quoted="Jesi li sigurna?", reactions={"\U0001F44D": 1})
        assert line.endswith("Quoted message: Jesi li sigurna?\nReactions: \U0001F44D, 1 total.")

    def test_a_custom_order_keeps_the_message_and_its_metadata_on_one_line(self):
        from ui.conversation_panel import row_order as ro
        assert ro.compose_row(ro.MESSAGE_FIRST, "hi", "Bob", "", "", "", True) == "hi. Bob"   # one line

    @pytest.mark.parametrize("body", [t for t, _ in ENDINGS if t.strip()])
    def test_no_stray_mark_or_blank_next_to_the_break(self, body):
        line = _row(body, status="Delivered", quoted="Citat", reactions={"\U0001F44D": 1})
        assert not re.search(r"[ \t]\n|\n[ \t]|\n\n|^\n|\n$", line)

    def test_position_and_upload_stay_on_the_line_they_follow(self):
        from ui.conversation_panel import row_reading as rr
        line = rr._with_tail("Ana: Ola.", {"quoted": "Q: x", "position": ", 14 of 40", "upload": ", Uploading"}, frozenset(rp.PAUSE_OPTIONS))
        assert line == "Ana: Ola.\nQ: x. 14 of 40. Uploading"


class TestTheQuotedMessageIsClosedLikeTheMessage:
    @pytest.mark.parametrize("quoted, expected", [
        ("Vidimo se sutra", "Vidimo se sutra."),
        ("Jesam li ti pričao?", "Jesam li ti pričao?"),
        ("Dobro!", "Dobro!"),
        ("Ne znaš da odmoriš\U0001F643", "Ne znaš da odmoriš\U0001F643."),
        ("Rekao je \u201cdobro\u201d", "Rekao je \u201cdobro\u201d."),
        ("Pogledaj (sutra)", "Pogledaj (sutra)."),
        ("Cekaj...", "Cekaj..."),
        ("Ok   ", "Ok."),
        ("\u0645\u0631\u062d\u0628\u0627\u061f", "\u0645\u0631\u062d\u0628\u0627\u061f"),
    ])
    def test_with_and_without_reactions(self, quoted, expected):
        alone = _row("Znam", status="Read", quoted=quoted)
        assert alone.endswith("\nQuoted message: " + expected)
        with_reactions = _row("Znam", status="Read", quoted=quoted, reactions={"\U0001F44D": 1})
        assert with_reactions.endswith("\nQuoted message: " + expected + "\nReactions: \U0001F44D, 1 total.")
        assert "\n\n" not in with_reactions and "Quoted message:." not in with_reactions
