"""core/mention_suggestions.py: the pure side of @mention suggestions."""

from core.mention_suggestions import (
    ALL_ENTRY, build_payload, insert_suggestion, mention_matches, mention_query,
    prune_mentions,
)

ANA = ("Ana", "5511@s.whatsapp.net")
BIA = ("Bia", "5522@s.whatsapp.net")


def test_query_is_the_word_after_the_at_before_the_caret():
    assert mention_query("hi @an", 6) == (3, "an")
    assert mention_query("hi @an there", 6) == (3, "an")
    assert mention_query("hi there", 8) == (None, None)
    assert mention_query("", 0) == (None, None)


def test_matches_put_all_first_and_names_starting_with_the_query_before_the_rest():
    people = [("Joana", "1@s.whatsapp.net"), ("Ana", "2@s.whatsapp.net")]
    assert mention_matches(people, "an", "all") == [
        ("Ana", "2@s.whatsapp.net"), ("Joana", "1@s.whatsapp.net")]
    assert mention_matches(people, "", "all")[0] == ALL_ENTRY
    assert mention_matches(people, "tod", "todos")[0] == ALL_ENTRY


def test_matches_by_number():
    assert mention_matches([ANA, BIA], "5522", "all") == [BIA]


def test_inserting_a_person_replaces_the_query():
    pending, names = [], {}
    text, caret = insert_suggestion("hi @an x", 3, "an", "Ana", ANA[1], [ANA], "all", pending, names)
    assert (text, caret) == ("hi @Ana  x", 8)
    assert pending == [ANA[1]] and names == {ANA[1]: "Ana"}


def test_inserting_all_mentions_every_participant():
    pending, names = [], {}
    text, _ = insert_suggestion("@", 0, "", "__ALL__", "@all", [ANA, BIA], "all", pending, names)
    assert text == "@all "
    assert pending == [ANA[1], BIA[1]]


def test_payload_swaps_the_name_for_the_phone():
    api, mentioned = build_payload(
        "hi @Ana", [ANA[1]], {ANA[1]: "Ana"}, canonical=lambda jids: list(jids))
    assert (api, mentioned) == ("hi @5511", [ANA[1]])


def test_payload_without_mentions_is_the_plain_text():
    assert build_payload("hi", [], {}) == ("hi", None)


def test_payload_resolves_a_lid_through_the_phone_map():
    api, _ = build_payload("@Ana", ["99@lid"], {"99@lid": "Ana"},
                           lid_to_phone={"99@lid": "5511@s.whatsapp.net"})
    assert api == "@5511"


def test_prune_drops_a_name_no_longer_written_and_keeps_all():
    pending = [ANA[1], BIA[1]]
    names = {ANA[1]: "Ana", BIA[1]: "Bia"}
    assert prune_mentions("hi @Ana", pending, names, set(), "all") == (
        [ANA[1]], {ANA[1]: "Ana"})
    assert prune_mentions("@all hi", pending, names, set(pending), "all")[0] == pending
    assert prune_mentions("hi", pending, names, set(pending), "all")[0] == []
