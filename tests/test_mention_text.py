"""core/mention_text.py: a mention's digits turned into a name."""

from core.mention_text import replace_mention

LID = "111222@lid"
PHONE = "5511999990000@s.whatsapp.net"
MAP = {LID: PHONE}


def test_the_digits_of_the_jid_itself():
    assert replace_mention("oi @111222!", LID, "Ana", MAP) == "oi @Ana!"
    assert replace_mention("oi @5511999990000", PHONE, "Ana", {}) == "oi @Ana"


def test_a_lid_mentioned_by_its_phone_number():
    assert replace_mention("oi @5511999990000", LID, "Ana", MAP) == "oi @Ana"


def test_a_lid_with_no_known_phone_and_other_digits_in_the_text():
    assert replace_mention("oi @5511999990000", LID, "Ana", {}) == "oi @5511999990000"


def test_once_unless_asked_for_every_one():
    text = "@111222 e @111222"
    assert replace_mention(text, LID, "Ana", MAP) == "@Ana e @111222"
    assert replace_mention(text, LID, "Ana", MAP, count=-1) == "@Ana e @Ana"


def test_a_name_that_names_nobody_leaves_the_text_alone():
    for name in ("", None, "111222", LID):
        assert replace_mention("oi @111222", LID, name, MAP) == "oi @111222"
