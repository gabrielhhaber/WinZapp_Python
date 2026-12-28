"""The optional pauses of a message row (Settings > Accessibility > Spoken
content, ``user_interface.message_row_pauses``), all off by default.

With none checked the row is the one WinZapp read before the pauses existed:
``plain_line()`` is that assembly (without the space it left before a comma),
compared over every combination of the pieces.
"""

import itertools
import json
import pathlib

import pytest

from core.utils import DEFAULT_SETTINGS
from ui.conversation_panel import row_order as ro
from ui.conversation_panel import row_punctuation as rp
from ui.conversation_panel import row_reading as rr
from ui.conversation_panel.own_sender import row_lead

ROOT = pathlib.Path(__file__).resolve().parents[1]


def plain_line(p):
    """The row of before the pauses, step for step."""
    if p.get("system"):
        line = p["body"]
    else:
        line = row_lead(p["sender"], p["replying_to"], p["body"], p["hide_sender"])
    for key in ("pinned", "starred_prefix", "forwarded_prefix"):
        if p.get(key):
            line = f"{p[key]}, {line}"
    if p.get("comments"):
        line += f", {p['comments']}"
    for key in ("time", "status", "edited", "forwarded_suffix", "starred_suffix"):
        if p.get(key):
            line += f", {p[key]}"
    if p.get("quoted"):
        line += f", {p['quoted']}"
    if p.get("reactions"):
        line += f" {p['reactions']}" if line.endswith(".") else f". {p['reactions']}"
    for key in ("position", "upload"):
        if p.get(key):
            line += f"{'' if line.endswith('.') else ','} {p[key].lstrip(', ')}"
    return line


BASE = {"body": "See you at six", "sender": "Ana", "replying_to": "", "hide_sender": False,
        "system": False, "time": "10:30", "status": "Read"}
OPTIONAL = {
    "replying_to": "replying to Bob", "pinned": "Pinned", "starred_prefix": "Starred",
    "forwarded_prefix": "Forwarded", "comments": "3 comments", "edited": "Edited",
    "forwarded_suffix": "Forwarded", "starred_suffix": "Starred",
    "quoted": "quoted message: Hello", "reactions": "Reactions \U0001F44D, 1 total.",
    "position": "4 of 9", "upload": ", uploading 50%",
}


def all_variants():
    names = list(OPTIONAL)
    subsets = [()] + [(n,) for n in names] + list(itertools.combinations(names, 2)) + [tuple(names)]
    for subset in subsets:
        for hide, system, time, status in itertools.product(
                (False, True), (False, True), ("10:30", ""), ("Read", "")):
            parts = dict(BASE, hide_sender=hide, system=system, time=time, status=status)
            parts.update({n: OPTIONAL[n] for n in subset})
            yield parts


def test_with_no_pause_checked_the_row_is_the_plain_one_in_every_combination():
    count = 0
    for parts in all_variants():
        assert rr.compose_row_line(parts) == plain_line(parts), parts
        assert "\n" not in rr.compose_row_line(parts)
        count += 1
    assert count > 400


def test_the_example_by_default():
    parts = dict(BASE, quoted="quoted message: Hello", reactions="Reactions \U0001F44D, 1 total.")
    assert rr.compose_row_line(parts) == (
        "Ana: See you at six, 10:30, Read, quoted message: Hello. Reactions \U0001F44D, 1 total.")


@pytest.mark.parametrize("pause, expected", [
    (rp.AFTER_MESSAGE,
     "Ana: Hi. 10:30, Read. quoted message: Hello. Reactions 1."),
    (rp.QUOTED_LINE,
     "Ana: Hi, 10:30, Read.\nQuoted message: Hello. Reactions 1."),
    (rp.REACTIONS_LINE,
     "Ana: Hi, 10:30, Read, quoted message: Hello.\nReactions 1."),
])
def test_each_pause_changes_only_its_own_join(pause, expected):
    parts = dict(BASE, body="Hi", quoted="quoted message: Hello", reactions="Reactions 1.")
    assert rr.compose_row_line(parts, pauses=frozenset({pause})) == expected


def test_content_first_without_the_pause_still_closes_the_message_before_the_sender():
    assert rr.compose_row_line(BASE, rr.CONTENT_FIRST) == "See you at six. Ana, 10:30, Read"


def test_a_custom_order_is_all_commas_until_the_pause_is_checked():
    order = ro.MESSAGE_FIRST
    plain = rr.compose_row_line(BASE, custom_order=order)
    assert plain == ro.compose_row(order, "See you at six", "Ana", "", "10:30", "Read")
    assert ". " not in plain and not plain.endswith(".")
    paused = rr.compose_row_line(BASE, custom_order=order, pauses=frozenset({rp.AFTER_MESSAGE}))
    assert paused.startswith("See you at six. ")


@pytest.mark.parametrize("settings", [
    None, {}, {"user_interface": None}, {"user_interface": {}},
    {"user_interface": {rp.SETTING: "quoted_line"}},
    {"user_interface": {rp.SETTING: ["nonsense"]}},
])
def test_anything_missing_or_unknown_is_off(settings):
    assert rp.row_pauses(settings) == frozenset()


def test_the_checked_pauses_are_read():
    chosen = [rp.QUOTED_LINE, rp.REACTIONS_COLON]
    assert rp.row_pauses({"user_interface": {rp.SETTING: chosen}}) == frozenset(chosen)


def test_every_pause_is_off_by_default():
    assert DEFAULT_SETTINGS["user_interface"][rp.SETTING] == []
    shipped = json.loads((ROOT / "client" / "data" / "settings_default.json").read_text(encoding="utf-8"))
    assert shipped["user_interface"][rp.SETTING] == []


# ── through the real renderer ────────────────────────────────────────────

from tests.test_row_punctuation import Panel, _English, _msg  # noqa: E402
from tests.test_hide_unnamed_sender_numbers import _MW, PHONE  # noqa: E402


def _rendered(pauses):
    mw = _MW(False)
    mw.i18n = _English()
    panel = Panel(mw, PHONE)
    mw.settings["user_interface"][rp.SETTING] = pauses
    panel.when, panel.reactions = "13:27", {"\U0001F44D": 1}
    return panel._render_message_line(_msg("Hi"))


def test_the_word_reactions_has_a_colon_only_when_asked():
    assert _rendered([]).endswith("13:27. Reactions \U0001F44D, 1 total.")
    assert _rendered([rp.REACTIONS_COLON]).endswith("13:27. Reactions: \U0001F44D, 1 total.")


def test_rows_recorded_under_other_pauses_are_not_reused():
    from types import SimpleNamespace
    from ui.conversation_panel.message_rows import _render_mode
    settings = {"user_interface": {}}
    panel = SimpleNamespace(main_window=SimpleNamespace(settings=settings))
    before = _render_mode(panel)
    settings["user_interface"][rp.SETTING] = [rp.QUOTED_LINE]
    assert _render_mode(panel) != before


@pytest.mark.parametrize("body", ["Hi ", "Hi\n", "Hi \n "])
def test_trailing_blanks_of_the_message_leave_no_space_before_the_comma(body):
    assert rr.compose_row_line(dict(BASE, body=body)) == "Ana: Hi, 10:30, Read"
