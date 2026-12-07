"""Tests for the shared pure @mention suggestion helpers (core/mention_suggestions.py)."""

from core.mention_suggestions import (
    active_mentions_in_text,
    apply_mention_insertion,
    filter_mention_suggestions,
    mention_query_at,
)

PARTICIPANTS = [
    ("Bruno", "222@lid"),
    ("Ana Maria", "111@lid"),
    ("Mariana", "333@c.us"),
]


class TestMentionQueryAt:
    def test_empty_and_no_at_sign(self):
        assert mention_query_at("", 0) == (None, None)
        assert mention_query_at("hello world", 11) == (None, None)

    def test_at_start_and_after_space(self):
        assert mention_query_at("@", 1) == (0, "")
        assert mention_query_at("hi @an", 6) == (3, "an")
        assert mention_query_at("line1\n@br", 9) == (6, "br")
        assert mention_query_at("col\t@m", 6) == (4, "m")

    def test_stops_at_whitespace(self):
        assert mention_query_at("@ana ", 5) == (None, None)
        assert mention_query_at("hi @ana there", 13) == (None, None)

    def test_caret_mid_text_reads_up_to_caret(self):
        assert mention_query_at("hi @ana later", 6) == (3, "an")


class TestFilterMentionSuggestions:
    def test_empty_query_returns_all_plus_sorted_participants(self):
        matches = filter_mention_suggestions(PARTICIPANTS, "", "all")
        assert matches[0] == ("__ALL__", "@all")
        assert set(matches[1:]) == set(PARTICIPANTS)

    def test_prefix_matches_sort_before_substring_matches(self):
        matches = filter_mention_suggestions(PARTICIPANTS, "ma", "all")
        assert [name for name, _ in matches] == ["Mariana", "Ana Maria"]

    def test_matches_normalized_jid(self):
        matches = filter_mention_suggestions(
            PARTICIPANTS,
            "s.whatsapp.net",
            "all",
            normalize_jid=lambda j: j[:-5] + "@s.whatsapp.net" if j.endswith("@c.us") else j,
        )
        assert matches == [("Mariana", "333@c.us")]

    def test_locale_keyword_matches_at_all(self):
        assert filter_mention_suggestions(PARTICIPANTS, "wsz", "wszyscy") == [("__ALL__", "@all")]
        assert filter_mention_suggestions(PARTICIPANTS, "tod", "all") == [("__ALL__", "@all")]
        assert filter_mention_suggestions(PARTICIPANTS, "zzz", "all") == []


class TestApplyMentionInsertion:
    def test_individual_mention_replaces_query_and_tracks_jid(self):
        text, caret, added = apply_mention_insertion(
            "hi @an there", 3, "an", "Ana Maria", "111@lid", PARTICIPANTS, "all",
        )
        assert text == "hi @Ana Maria  there"
        assert caret == 3 + len("@Ana Maria ")
        assert added == [("111@lid", "Ana Maria")]

    def test_all_mention_uses_locale_keyword_and_adds_every_participant(self):
        text, caret, added = apply_mention_insertion(
            "oi @to", 3, "to", "__ALL__", "@all", PARTICIPANTS, "todos",
        )
        assert text == "oi @todos "
        assert caret == len("oi @todos ")
        assert added == [
            ("222@lid", "Bruno"),
            ("111@lid", "Ana Maria"),
            ("333@c.us", "Mariana"),
        ]

    def test_unicode_before_mention_keeps_string_offsets(self):
        text, caret, added = apply_mention_insertion(
            "😀 @br", 2, "br", "Bruno", "222@lid", PARTICIPANTS, "all",
        )
        assert text == "😀 @Bruno "
        assert caret == len("😀 @Bruno ")
        assert added == [("222@lid", "Bruno")]


class TestActiveMentionsInText:
    def test_keeps_present_individual_and_drops_deleted_one(self):
        kept, names = active_mentions_in_text(
            "hi @Ana Maria only",
            ["111@lid", "222@lid"],
            {"111@lid": "Ana Maria", "222@lid": "Bruno"},
        )
        assert kept == ["111@lid"]
        assert names == {"111@lid": "Ana Maria"}

    def test_keeps_all_participants_while_at_all_remains_and_drops_when_removed(self):
        all_jids = {"111@lid", "222@lid"}
        pending = ["111@lid", "222@lid"]
        pending_names = {"111@lid": "Ana Maria", "222@lid": "Bruno"}

        kept, _ = active_mentions_in_text(
            "@todos bom dia", pending, pending_names, all_keyword="todos", all_jids=all_jids,
        )
        assert kept == ["111@lid", "222@lid"]

        kept_after_delete, names_after_delete = active_mentions_in_text(
            "bom dia @Bruno", pending, pending_names, all_keyword="todos", all_jids=all_jids,
        )
        assert kept_after_delete == ["222@lid"]
        assert names_after_delete == {"222@lid": "Bruno"}
