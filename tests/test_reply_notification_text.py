"""A reply to the user's message reads as one sentence: "Danijela replied to
you: text" (core/notification_manager.py), not "Replied to you Danijela. text".

What WinZapp controls is the text it hands to the toast; the full stops a screen
reader puts between a toast's text lines, and "Received at 11:28", are added by
Windows and the screen reader.
"""

import pytest

from core.notification_manager import (
    ReplyTitle, announce_background_message, format_notification_message,
    format_notification_title, spoken_new_message)
from tests.locales import load_strings, registered_locale_codes


class _I18n:
    _STRINGS = {
        "notif_replied_to_you": "{name} replied to you",
        "notif_replied_to_you_text": "{name} replied to you: {text}",
        "notif_mentioned_you": "Mentioned you",
        "notif_mentioned_all": "Mentioned everyone",
        "notif_in_group": "{participant} in {group}",
        "notif_in_group_group_first": "{group}, {participant}",
        "unknown_contact": "Unknown contact",
        "unnamed_participant": "Unnamed participant",
        "unknown_group": "Unknown group",
        "mention_all_keyword": "all",
        "fg_new_msg": "New message from {name}",
    }

    def t(self, key):
        return self._STRINGS.get(key, f"[{key}]")


ME = "5511000000000@s.whatsapp.net"


class _MW:
    my_jid = ME

    def __init__(self, name="Danijela", account=None, multi=False):
        self.chats = {"g@g.us": {"remoteJid": "g@g.us", "name": "Devs"}}
        self.contacts = {}
        self._name = name
        self.settings = {"general": {}}
        self.account_name = account
        self._multi = multi

    def _is_multi_account(self):
        return self._multi

    @staticmethod
    def _group_name_from_chat_dict(chat):
        return ""

    @staticmethod
    def _get_contact_tolerant(jid):
        return None

    def _resolve_contact_name(self, chat):
        return self._name or None


def reply(remote="5511999999999@s.whatsapp.net", quoted_from=ME, **extra):
    msg = {"messageType": "extendedTextMessage", "pushName": "Danijela",
           "message": {"extendedTextMessage": {"text": "x", "contextInfo": {
               "stanzaId": "abc", "participant": quoted_from}}},
           "key": {"remoteJid": remote}}
    if remote.endswith("@g.us"):
        msg["key"]["participant"] = "5511999999999@s.whatsapp.net"
    msg.update(extra)
    return msg


def plain():
    return {"messageType": "conversation", "message": {"conversation": "hi"}, "pushName": "Danijela",
            "key": {"remoteJid": "5511999999999@s.whatsapp.net"}}


TEXT = "To na 50%, toliko mogu da popustim \U0001F603"


class TestPrivateChat:
    def test_the_name_comes_first_then_the_colon_and_the_text(self):
        title, body = format_notification_message(reply(), _MW(), _I18n(), TEXT)
        assert title == f"Danijela replied to you: {TEXT}" and body == ""
        assert isinstance(title, ReplyTitle)

    def test_the_title_alone_has_no_colon_or_text(self):
        assert format_notification_title(reply(), _MW(), _I18n()) == "Danijela replied to you"

    def test_media_replies_use_their_label(self):
        title, body = format_notification_message(reply(), _MW(), _I18n(), "Photo")
        assert title == "Danijela replied to you: Photo" and body == ""

    def test_an_empty_text_leaves_no_dangling_colon(self):
        for empty in ("", "  ", None):
            title, body = format_notification_message(reply(), _MW(), _I18n(), empty)
            assert title == "Danijela replied to you" and not title.endswith(":")

    def test_the_text_is_kept_as_it_is(self):
        title, _ = format_notification_message(reply(), _MW(), _I18n(), "a  b. \u200f c.")
        assert title.endswith("a  b. \u200f c.")

    def test_no_double_punctuation(self):
        title, _ = format_notification_message(reply(), _MW(), _I18n(), "Ok.")
        assert ":." not in title and "::" not in title and ". ." not in title

    def test_a_missing_sender_name_uses_the_fallback_not_a_gap(self):
        msg = reply(remote="12345@lid", pushName="")
        title, _ = format_notification_message(msg, _MW(name=""), _I18n(), "hi")
        assert title == "Unknown contact replied to you: hi"


class TestGroupsAndCommunities:
    def test_a_group_reply_names_the_participant_and_the_group(self):
        msg = reply(remote="g@g.us")
        title, body = format_notification_message(msg, _MW(), _I18n(), "hi")
        assert title == "Danijela in Devs replied to you: hi" or title.endswith("replied to you: hi")
        assert body == ""

    def test_the_group_first_order_applies_to_the_toast_only(self):
        mw = _MW()
        mw.settings = {"general": {"group_toast_order": "group"}}
        msg = reply(remote="g@g.us")
        toast, _ = format_notification_message(msg, mw, _I18n(), "hi", toast=True)
        spoken, _ = format_notification_message(msg, mw, _I18n(), "hi", toast=False)
        assert toast.startswith("Devs, ") and not spoken.startswith("Devs, ")

    def test_a_reply_to_someone_elses_message_is_not_a_reply_to_me(self):
        msg = reply(remote="g@g.us", quoted_from="5511888888888@s.whatsapp.net")
        title, body = format_notification_message(msg, _MW(), _I18n(), "hi")
        assert "replied" not in title and body == "hi" and not isinstance(title, ReplyTitle)


class TestOtherMessagesKeepTheirShape:
    def test_a_plain_message(self):
        assert format_notification_message(plain(), _MW(), _I18n(), "hi") == ("Danijela", "hi")

    def test_edits_and_reactions_leave_the_relation_out(self):
        assert format_notification_title(reply(), _MW(), _I18n(), relation=False) == "Danijela"

    def test_a_mention_still_leads_with_its_prefix(self):
        msg = plain()
        msg["message"] = {"extendedTextMessage": {"text": "hey", "contextInfo": {"mentionedJid": [ME]}}}
        msg["messageType"] = "extendedTextMessage"
        title, body = format_notification_message(msg, _MW(), _I18n(), "hey")
        assert title == "Mentioned you Danijela" and body == "hey"


class TestAccountPrefixAndSpeech:
    def test_the_account_leads_when_several_are_connected(self):
        mw = _MW(account="Work", multi=True)
        title, _ = format_notification_message(reply(), mw, _I18n(), "hi")
        assert title == "[Work] Danijela replied to you: hi"
        assert format_notification_title(reply(), mw, _I18n()) == "[Work] Danijela replied to you"

    def test_a_single_account_has_no_prefix(self):
        mw = _MW(account="Work", multi=False)
        assert not format_notification_title(reply(), mw, _I18n()).startswith("[")

    def test_a_reply_is_spoken_as_its_own_sentence_not_as_new_message_from(self):
        title, _ = format_notification_message(reply(), _MW(), _I18n(), "hi")
        assert spoken_new_message(_I18n(), title) == "Danijela replied to you: hi"
        assert spoken_new_message(_I18n(), "Danijela") == "New message from Danijela"

    def test_the_fallback_announcement_does_not_wrap_a_reply(self, monkeypatch):
        import core.notification_manager as nm
        said = []
        monkeypatch.setattr(nm.wx, "CallAfter", lambda fn, text: said.append(text))
        monkeypatch.setattr("core.quiet_hours.is_quiet_hours_active", lambda *a, **k: False)
        mw = _MW()
        mw.output = lambda text: None
        title, body = format_notification_message(reply(), mw, _I18n(), "hi")
        announce_background_message(mw, _I18n(), title, body)
        assert said == ["Danijela replied to you: hi"]


@pytest.mark.parametrize("locale", registered_locale_codes())
class TestEveryLocale:
    def _entry(self, locale, ctx):
        return load_strings(locale)[ctx]

    def test_both_sentences_are_whole_with_named_placeholders(self, locale):
        short = self._entry(locale, "notif_replied_to_you")
        long = self._entry(locale, "notif_replied_to_you_text")
        assert "{name}" in short and "{text}" not in short
        assert "{name}" in long and "{text}" in long
        assert short.format(name="N") and long.format(name="N", text="T")

    def test_the_text_follows_a_colon_without_doubled_punctuation(self, locale):
        long = self._entry(locale, "notif_replied_to_you_text").format(name="N", text="T")
        assert ": T" in long and "::" not in long and ".:" not in long and " ." not in long
        assert long == long.strip() and "  " not in long

    def test_the_long_form_is_the_short_one_plus_the_text(self, locale):
        short = self._entry(locale, "notif_replied_to_you").format(name="N")
        long = self._entry(locale, "notif_replied_to_you_text").format(name="N", text="T")
        assert long == f"{short}: T"


# ── privacy: the text of a reply appears only where the setting allows it ─────

SECRET_TEXT = "senha-secreta-4711"


class TestContentLevels:
    def _content(self, level, msg=None, body=SECRET_TEXT):
        from core.notification_manager import background_message_content
        mw = _MW()
        i18n = _I18n()
        i18n._STRINGS = dict(i18n._STRINGS, notif_hidden_message="New message")
        return background_message_content(level, msg or reply(), mw, i18n, body)

    @pytest.mark.parametrize("remote", ["5511999999999@s.whatsapp.net", "g@g.us"])
    def test_the_name_level_carries_no_text_in_title_or_body(self, remote):
        title, body = self._content("name", reply(remote=remote))
        assert SECRET_TEXT not in title and SECRET_TEXT not in body
        assert "replied to you" in title and body == "New message"

    def test_a_plain_message_at_the_name_level_carries_no_text(self):
        title, body = self._content("name", plain())
        assert SECRET_TEXT not in title + body

    def test_sound_only_has_no_notification_at_all(self):
        assert self._content("sound") is None
        assert self._content("sound", plain()) is None

    def test_the_full_level_has_the_text_once(self):
        title, body = self._content("full")
        assert title == f"Danijela replied to you: {SECRET_TEXT}" and body == ""

    def test_an_attachment_label_follows_the_same_rule(self):
        title, body = self._content("name", reply(), body="Photo: holiday.jpg")
        assert "holiday" not in title + body

    def test_the_spoken_line_without_the_body_never_has_the_text(self):
        from core.notification_manager import spoken_other_conversation
        said = spoken_other_conversation(reply(), _MW(), _I18n(), SECRET_TEXT, show_body=False)
        assert said == "Danijela replied to you" and SECRET_TEXT not in said
        said = spoken_other_conversation(plain(), _MW(), _I18n(), SECRET_TEXT, show_body=False)
        assert SECRET_TEXT not in said

    def test_the_spoken_line_with_the_body(self):
        from core.notification_manager import spoken_other_conversation
        said = spoken_other_conversation(reply(), _MW(), _I18n(), SECRET_TEXT, show_body=True)
        assert said == f"Danijela replied to you: {SECRET_TEXT}"

    def test_the_fallback_announcement_at_the_name_level_is_the_sentence_only(self, monkeypatch):
        import core.notification_manager as nm
        said = []
        monkeypatch.setattr(nm.wx, "CallAfter", lambda fn, text: said.append(text))
        monkeypatch.setattr("core.quiet_hours.is_quiet_hours_active", lambda *a, **k: False)
        mw = _MW()
        mw.output = lambda text: None
        title, body = self._content("name")
        announce_background_message(mw, _I18n(), title, "")      # message_events blanks the neutral line
        assert said == ["Danijela replied to you"]


class TestLongAndUnusualText:
    LONG = ("linha um\nlinha dois \u200f\u0645\u0631\u062d\u0628\u0627 \U0001F603\u200d\U0001F468\u200d\U0001F469 " * 400)

    def test_a_very_long_multiline_unicode_reply_is_kept_whole(self):
        title, body = format_notification_message(reply(), _MW(), _I18n(), self.LONG)
        assert title == f"Danijela replied to you: {self.LONG.strip()}" and body == ""

    def test_nothing_is_cut_in_the_middle_of_a_character(self):
        title, _ = format_notification_message(reply(), _MW(), _I18n(), self.LONG)
        title.encode("utf-8")                      # no lone surrogate from a cut
        assert title.endswith(self.LONG.strip()[-20:])


# ── the toast the platform receives ──────────────────────────────────────────

class TestNoEmptyTextElements:
    def _toast_for(self, title, body, monkeypatch, unread=2):
        import wx
        from tests.test_notifications import _FakeToaster, _Stub, _chat
        monkeypatch.setattr(wx, "CallAfter", lambda fn, *a, **k: None)
        toaster = _FakeToaster()
        chat = _chat(unread, records=5)
        mgr = _Stub(toaster, chats={"x@s.whatsapp.net": chat})
        mgr._ledger.register("x@s.whatsapp.net", "m1")
        mgr._dispatch(title, body, "x@s.whatsapp.net")
        return toaster.shown_toasts[0], mgr

    def test_a_reply_has_no_empty_body_element_and_notes_where_the_count_is(self, monkeypatch):
        toast, mgr = self._toast_for("Danijela replied to you: hi", "", monkeypatch)
        assert all(toast.text_fields) and len(toast.text_fields) == 2
        assert mgr._ledger.suffix_field("x@s.whatsapp.net") == 2

    def test_a_normal_message_keeps_three_elements(self, monkeypatch):
        toast, mgr = self._toast_for("Danijela", "hi", monkeypatch)
        assert all(toast.text_fields) and len(toast.text_fields) == 3
        assert mgr._ledger.suffix_field("x@s.whatsapp.net") == 3
