"""core/quoted_fields.py: what the quoted message fills in."""

from core.quoted_fields import fill_quote


def clean(jid):
    if isinstance(jid, dict):
        jid = jid["_serialized"]
    return jid.replace("@c.us", "@s.whatsapp.net")


def test_what_the_top_level_said_is_kept():
    quoted = {"id": "false_1@c.us_OTHER", "body": "outro", "author": "2@c.us"}
    assert fill_quote(quoted, "ID", "1@s.whatsapp.net", "texto", clean) == (
        "ID", "1@s.whatsapp.net", "texto")


def test_the_rest_comes_from_the_quoted_message():
    quoted = {"id": {"_serialized": "false_1@c.us_3EB0"}, "caption": "foto", "author": "2@c.us"}
    assert fill_quote(quoted, "", "", "", clean) == ("3EB0", "2@s.whatsapp.net", "foto")


def test_an_author_that_is_a_raw_wid_object():
    quoted = {"sender": {"id": {"server": "c.us", "user": "2", "_serialized": "2@c.us"}}}
    assert fill_quote(quoted, "", "", "", clean) == ("", "2@s.whatsapp.net", "")


def test_the_body_in_each_of_its_places():
    for quoted in ({"body": "x"}, {"caption": "x"}, {"conversation": "x"},
                   {"extendedTextMessage": {"text": "x"}}):
        assert fill_quote(quoted, "", "", "", clean)[2] == "x"
    assert fill_quote({"extendedTextMessage": None}, "", "", "", clean) == ("", "", "")
