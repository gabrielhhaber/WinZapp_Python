"""Optional separate rows for received reactions (issue 1196)."""

from core.reaction_rows import (
    is_reaction_row,
    reaction_row_text,
    reaction_rows_enabled,
)
from ui.conversations import ConversationsPanel


def _reaction(emoji="❤️", from_me=False, target_jid="5511@s.whatsapp.net",
              target_id="ABC"):
    return {
        "messageType": "reactionMessage",
        "key": {"remoteJid": "5511@s.whatsapp.net", "fromMe": from_me,
                "id": "_rxn_ABC_x"},
        "message": {"reactionMessage": {
            "key": {"remoteJid": target_jid, "id": target_id}, "text": emoji}},
    }


class _I18n:
    _S = {
        "reaction_row_text": "reacted with {emoji} to: {preview}",
        "reaction_row_text_no_preview": "reacted with {emoji}",
    }

    def t(self, key):
        return self._S.get(key, key)


class TestSetting:
    def test_off_by_default(self):
        assert reaction_rows_enabled({}) is False
        assert reaction_rows_enabled({"user_interface": {}}) is False

    def test_on(self):
        assert reaction_rows_enabled(
            {"user_interface": {"reaction_rows_enabled": True}}) is True


class TestIsReactionRow:
    def test_received_reaction_when_enabled(self):
        assert is_reaction_row(_reaction(), True)

    def test_disabled(self):
        assert not is_reaction_row(_reaction(), False)

    def test_own_reaction_is_not_a_row(self):
        assert not is_reaction_row(_reaction(from_me=True), True)

    def test_removal_is_not_a_row(self):
        assert not is_reaction_row(_reaction(emoji=""), True)
        assert not is_reaction_row(_reaction(emoji="  "), True)

    def test_status_reaction_is_decided_elsewhere(self):
        assert not is_reaction_row(_reaction(target_jid="status@broadcast"), True)

    def test_other_types_and_junk(self):
        assert not is_reaction_row({"messageType": "conversation"}, True)
        assert not is_reaction_row(None, True)
        assert not is_reaction_row(_reaction(target_id=""), True)


class TestRowText:
    def test_with_preview(self):
        assert reaction_row_text(_I18n(), "❤️", "hello\nworld") == \
            "reacted with ❤️ to: hello world"

    def test_without_preview(self):
        assert reaction_row_text(_I18n(), "👍", "") == "reacted with 👍"


class _Stub:
    _is_displayable_message = ConversationsPanel._is_displayable_message
    _get_message_content = ConversationsPanel._get_message_content

    def __init__(self, enabled):
        class MW:
            settings = {"user_interface": {"reaction_rows_enabled": enabled}}
            i18n = _I18n()
            app_name = "WinZapp"

            @staticmethod
            def _reacted_message_preview(jid, orig_id):
                return "original" if orig_id == "ABC" else ""
        self.main_window = MW()
        self.conversation = {"remoteJid": "5511@s.whatsapp.net"}


class TestPanel:
    def test_row_displayed_only_when_enabled(self):
        assert _Stub(True)._is_displayable_message(_reaction())
        assert not _Stub(False)._is_displayable_message(_reaction())

    def test_own_reaction_never_displayed(self):
        assert not _Stub(True)._is_displayable_message(_reaction(from_me=True))

    def test_content_has_emoji_and_preview(self):
        assert _Stub(True)._get_message_content(_reaction()) == \
            "reacted with ❤️ to: original"


class _LiveStub:
    on_incoming_message = ConversationsPanel.on_incoming_message

    def __init__(self, enabled, record, rows=()):
        self.refreshes = 0
        outer = self

        class MW:
            settings = {"user_interface": {"reaction_rows_enabled": enabled}}

            @staticmethod
            def _schedule_refresh_messages():
                outer.refreshes += 1
        self.main_window = MW()
        self.conversation = {"remoteJid": "5511@s.whatsapp.net"}
        self._sorted_messages = list(rows)
        self._record = record

    def apply_incoming_reaction(self, remote_jid, msg):
        return self._record

    def _matches_open_conversation(self, remote_jid):
        return True

    def _is_separator(self, msg):
        return False


class TestLiveReaction:
    def test_off_never_touches_the_list(self):
        stub = _LiveStub(False, _reaction(), rows=[_reaction()])
        stub.on_incoming_message("5511@s.whatsapp.net", _reaction())
        assert stub.refreshes == 0 and len(stub._sorted_messages) == 1

    def test_existing_row_is_repainted_when_the_sender_changes_it(self):
        row = _reaction()
        stub = _LiveStub(True, row, rows=[row])
        stub.on_incoming_message("5511@s.whatsapp.net", _reaction("👍"))
        assert stub.refreshes == 1 and len(stub._sorted_messages) == 1

    def test_a_removal_without_a_row_adds_nothing(self):
        stub = _LiveStub(True, _reaction(emoji=""))
        stub.on_incoming_message("5511@s.whatsapp.net", _reaction(emoji=""))
        assert stub.refreshes == 0 and not stub._sorted_messages
