"""What the starred messages windows do with a row's file, audio and keys
(core/starred_actions.py): pure decisions, no wx."""

import pytest

from core import starred_actions as sa
from core.shortcut_catalog import SHORTCUTS

PERSON = "5511999990000@s.whatsapp.net"


def msg(kind, mid="M1", starred=True):
    return {"key": {"id": mid}, "messageType": kind, "starred": starred}


class TestCatalog:
    def test_the_activate_key_is_ctrl_enter_in_its_own_scope(self):
        row = next(s for s in SHORTCUTS if s.id == sa.ACTIVATE)
        assert (row.scope, row.mod, row.key) == ("starred", 2, 13)

    def test_every_key_the_rows_read_is_in_the_catalog(self):
        ids = {s.id for s in SHORTCUTS}
        wanted = {sa.ACTIVATE, sa.UNSTAR, *sa.DIRECT}
        assert wanted <= ids

    def test_enter_is_not_taken_by_the_message_list_show_folder_key(self):
        """Ctrl+Enter is "Show in folder" in the message list: the starred
        windows read their own key first."""
        folder = next(s for s in SHORTCUTS if s.id == "message_list.show_folder")
        activate = next(s for s in SHORTCUTS if s.id == sa.ACTIVATE)
        assert (folder.mod, folder.key) == (activate.mod, activate.key)
        assert sa.row_key(lambda sid: sid in (sa.ACTIVATE, "message_list.show_folder"), True) == (
            "activate", sa.ACTIVATE)


class TestMessageKinds:
    @pytest.mark.parametrize("kind", ["audioMessage", "imageMessage", "videoMessage", "documentMessage"])
    def test_a_file_can_be_saved_and_opened(self, kind):
        assert sa.can_save(msg(kind)) and sa.can_open(msg(kind))

    def test_a_location_opens_in_the_map_but_has_no_file_to_save(self):
        assert sa.can_open(msg("locationMessage")) and not sa.can_save(msg("locationMessage"))

    def test_a_text_message_has_no_file_but_still_activates(self):
        text = msg("conversation")
        assert not sa.can_save(text) and not sa.can_open(text) and sa.can_activate(text)

    def test_nothing_without_a_type(self):
        assert not sa.can_activate({"key": {"id": "x"}}) and not sa.can_save(None)

    def test_audio(self):
        assert sa.is_audio(msg("audioMessage")) and not sa.is_audio(msg("imageMessage"))


class TestChatIsOpen:
    def test_the_same_jid(self):
        assert sa.chat_is_open(PERSON, PERSON, ())

    def test_another_address_of_the_same_chat(self):
        assert sa.chat_is_open("123@lid", PERSON, (PERSON, "123@lid"))

    def test_another_chat_or_none_open(self):
        assert not sa.chat_is_open("999@g.us", PERSON, (PERSON, "123@lid"))
        assert not sa.chat_is_open("", PERSON, (PERSON,))
        assert not sa.chat_is_open(None, PERSON, None)


class TestActivationRoute:
    def test_a_voice_message_plays_or_pauses(self):
        assert sa.activation_route(msg("audioMessage"), False, False) == "toggle_audio"
        assert sa.activation_route(msg("audioMessage"), True, False) == "toggle_audio"

    def test_a_photo_or_video_opens_the_viewer_window(self):
        for kind in ("imageMessage", "videoMessage"):
            assert sa.activation_route(msg(kind), False, False) == "viewer"

    def test_a_document_opens(self):
        assert sa.activation_route(msg("documentMessage"), False, False) == "open"

    def test_anything_else_is_the_message_lists_own_enter(self):
        assert sa.activation_route(msg("conversation"), False, False) == "activate"
        assert sa.activation_route(msg("stickerMessage"), True, False) == "activate"

    def test_transcribing_goes_to_the_list_only_for_the_open_chat(self):
        """Enter transcribing writes into the message's line, which only the
        open conversation holds: another chat's voice message just plays."""
        assert sa.activation_route(msg("audioMessage"), True, True) == "activate"
        assert sa.activation_route(msg("audioMessage"), False, True) == "toggle_audio"


class TestRowKey:
    @staticmethod
    def only(*ids):
        return lambda sid: sid in ids

    def test_ctrl_enter_activates_whatever_the_chat(self):
        for chat_open in (True, False):
            assert sa.row_key(self.only(sa.ACTIVATE), chat_open) == ("activate", sa.ACTIVATE)

    def test_the_star_key_removes_the_star(self):
        assert sa.row_key(self.only(sa.UNSTAR), True) == ("unstar", sa.UNSTAR)

    @pytest.mark.parametrize("sid", ["messages.ID_CTRL_SHIFT_S", "messages.ID_CTRL_SHIFT_S.1"])
    def test_save_as_answers_to_both_keys_in_any_chat(self, sid):
        for chat_open in (True, False):
            assert sa.row_key(self.only(sid), chat_open) == ("save", sid)

    def test_copy_reads_only_the_message(self):
        assert sa.row_key(self.only("messages.ID_CTRL_C"), False) == ("copy", "messages.ID_CTRL_C")

    def test_a_command_runs_in_place_only_in_the_open_chat(self):
        assert sa.row_key(self.only("messages.ID_CTRL_SHIFT_E"), True) == (
            "run", "messages.ID_CTRL_SHIFT_E")
        assert sa.row_key(self.only("messages.ID_CTRL_SHIFT_E"), False) == (
            "leave", "messages.ID_CTRL_SHIFT_E")

    def test_the_commands_of_the_conversation_always_leave(self):
        for chat_open in (True, False):
            assert sa.row_key(self.only("messages.ID_ALT_R"), chat_open) == (
                "leave", "messages.ID_ALT_R")

    def test_show_in_folder_is_the_only_selection_key_kept(self):
        assert sa.row_key(self.only("message_list.show_folder"), True) == (
            "folder", "message_list.show_folder")
        assert sa.row_key(self.only("message_list.select"), True) is None

    def test_the_ai_action_and_unknown_keys_are_left_alone(self):
        assert sa.row_key(self.only("messages.ID_AI_ACTION"), True) is None
        assert sa.row_key(lambda sid: False, True) is None

    def test_a_second_slot_has_the_same_command(self):
        assert sa.command_for("messages.ID_CTRL_SHIFT_S.1") == "ID_CTRL_SHIFT_S"
        assert sa.command_for("messages.ID_ALT_R") == "ID_ALT_R"


class TestGoneAfterAction:
    def test_a_message_the_conversation_no_longer_holds_is_gone(self):
        assert sa.gone_after_action([msg("conversation", "A")], "B")
        assert sa.gone_after_action([], "B")

    def test_a_message_that_lost_its_star_is_gone(self):
        assert sa.gone_after_action([msg("conversation", "A", starred=False)], "A")

    def test_a_starred_message_stays(self):
        assert not sa.gone_after_action([msg("conversation", "A")], "A")
        assert not sa.gone_after_action([{"key": {"id": "A"}}], "A")
