"""Tests for ConversationsPanel._apply_composer_permissions().

Opening a channel, or a group with "only admins can send messages" on while
the user is not an admin, disables the composer's send/record/attach buttons.
The emoji button was left out of that switch: it stayed clickable in a group
the user cannot post in, opening the picker and inserting text into a field
that had just been made read-only.

The switch also only ever ran when a conversation was *opened*, and
navigate_to_conversation() early-returns for the one already on screen — so a
group switched to announcement-only while the user sat in it kept a writable
message field, with nothing spoken. refresh_composer_permissions() is the
re-entry point for that, and its tests live here too.

What it says when it does is a third defect pinned here: it announced "Agora
somente admins podem enviar mensagens neste grupo" for every writable →
read-only move, including the first time a verdict ever landed for a group
that had been announcement-only for months. Nothing had changed there except
what WinZapp knew, so "agora" was simply false.

ConversationsPanel is a wx.Panel and cannot be instantiated without a running
wx.App, so the method under test is bound to a small stub carrying only the
widgets it touches — same approach as tests/test_conversation_name_update.py.
"""

import pytest

from ui.conversations import ConversationsPanel


class _FakeButton:
    def __init__(self):
        self.enabled = None

    def Enable(self):
        self.enabled = True

    def Disable(self):
        self.enabled = False


class _FakeTextField(_FakeButton):
    def __init__(self):
        super().__init__()
        self.editable = None
        self.shown = True
        self.focused = False

    def Show(self):
        self.shown = True

    def Hide(self):
        self.shown = False

    def HasFocus(self):
        return self.focused

    def SetFocus(self):
        self.focused = True

    def SetEditable(self, value):
        self.editable = value

    def IsEditable(self):
        return bool(self.editable)


class _FakeLabel:
    def __init__(self):
        self.label = None
        self.notice_active = False
        self.focused = False

    def SetLabel(self, text):
        self.label = text

    def GetLabel(self):
        return self.label

    def set_notice_active(self, active):
        self.notice_active = active

    def SetFocus(self):
        self.focused = True


class _FakePanel:
    def __init__(self):
        self.layouts = 0

    def Layout(self):
        self.layouts += 1


class _FakeI18n:
    def t(self, key):
        return key


class _FakeMainWindow:
    def __init__(self, restricted=(), chats=None, left=()):
        self._restricted = set(restricted)
        self._left = set(left)
        self.i18n = _FakeI18n()
        self.chats = chats if chats is not None else {}
        self.spoken = []

    def _is_group_send_restricted(self, chat):
        return chat.get("remoteJid", "") in self._restricted

    def _is_group_left(self, jid):
        return jid in self._left

    def output(self, text, interrupt=False):
        self.spoken.append(text)


class _Panel:
    _channel_role = ConversationsPanel._channel_role
    _channel_admin = ConversationsPanel._channel_admin
    _apply_composer_permissions = ConversationsPanel._apply_composer_permissions
    _message_label_text = ConversationsPanel._message_label_text
    _send_block_reason = ConversationsPanel._send_block_reason
    _set_send_notice = ConversationsPanel._set_send_notice
    _focus_composer = ConversationsPanel._focus_composer
    _refuse_when_send_blocked = ConversationsPanel._refuse_when_send_blocked
    refresh_composer_permissions = ConversationsPanel.refresh_composer_permissions

    def __init__(self, restricted=(), open_jid=None, chats=None, left=()):
        self.main_window = _FakeMainWindow(restricted, chats, left)
        self.message_field = _FakeTextField()
        self.send_message_btn = _FakeButton()
        self.record_voice_message_btn = _FakeButton()
        self._add_attachment_btn = _FakeButton()
        self._emoji_btn = _FakeButton()
        self.message_label = _FakeLabel()
        self.conversation_panel = _FakePanel()
        self.conversation = {"remoteJid": open_jid} if open_jid else None
        self.conversation_name = "Grupo de teste"


_GROUP = "123456-group@g.us"


class TestRestrictedGroup:
    def test_emoji_button_is_disabled_with_the_other_send_controls(self):
        panel = _Panel(restricted=[_GROUP])
        panel._apply_composer_permissions(_GROUP, {"remoteJid": _GROUP})
        assert panel._emoji_btn.enabled is False
        assert panel.send_message_btn.enabled is False
        assert panel.record_voice_message_btn.enabled is False
        assert panel._add_attachment_btn.enabled is False

    def test_the_field_gives_way_to_a_focusable_notice(self):
        # Not a read-only edit box: the label carries the reason and takes focus.
        panel = _Panel(restricted=[_GROUP])
        panel._apply_composer_permissions(_GROUP, {"remoteJid": _GROUP})
        assert panel.message_field.shown is False
        assert panel.message_field.enabled is False
        assert panel.message_label.notice_active is True


class TestChannel:
    def test_emoji_button_is_disabled(self):
        panel = _Panel()
        jid = "123456@newsletter"
        panel._apply_composer_permissions(jid, {"remoteJid": jid})
        assert panel._emoji_btn.enabled is False
        assert panel.message_field.enabled is False


class TestChannelAdmin:
    """The owner and admins of a channel post text in it, as on WhatsApp Web."""

    def _panel(self, role):
        panel = _Panel(open_jid=_CHANNEL, chats={_CHANNEL: {"remoteJid": _CHANNEL}})
        panel.main_window._channel_roles = {_CHANNEL: role}
        panel._apply_composer_permissions(_CHANNEL, {"remoteJid": _CHANNEL})
        return panel

    @pytest.mark.parametrize("role", ["owner", "admin"])
    def test_an_admin_types_and_sends_text_only(self, role):
        panel = self._panel(role)
        assert panel.message_field.enabled is True and panel.message_field.editable is True
        assert panel.send_message_btn.enabled is True and panel._emoji_btn.enabled is True
        assert panel.record_voice_message_btn.enabled is False
        assert panel._add_attachment_btn.enabled is False
        assert panel._message_label_text(_CHANNEL, {}, "Canal") == "type_message Canal"

    def test_a_follower_still_reads_only(self):
        panel = self._panel("subscriber")
        assert panel.message_field.enabled is False
        assert panel._message_label_text(_CHANNEL, {}, "Canal") == "channel_read_only"

    def test_learning_the_role_while_the_channel_is_open_opens_the_field(self):
        panel = self._panel("")
        assert panel.send_message_btn.enabled is False
        panel.main_window._channel_roles[_CHANNEL] = "admin"
        panel.refresh_composer_permissions(_CHANNEL, transition=False)
        assert panel.send_message_btn.enabled is True
        assert panel.main_window.spoken == []


_CHANNEL = "123456@newsletter"


class TestWritableConversations:
    def test_unrestricted_group_keeps_every_control_enabled(self):
        panel = _Panel()
        panel._apply_composer_permissions(_GROUP, {"remoteJid": _GROUP})
        assert panel._emoji_btn.enabled is True
        assert panel.send_message_btn.enabled is True
        assert panel.message_field.editable is True

    def test_private_chat_keeps_every_control_enabled(self):
        panel = _Panel(restricted=[_GROUP])
        jid = "5511988888888@s.whatsapp.net"
        panel._apply_composer_permissions(jid, {"remoteJid": jid})
        assert panel._emoji_btn.enabled is True
        assert panel.send_message_btn.enabled is True
        assert panel.message_field.editable is True

    def test_reopening_a_writable_chat_reenables_after_a_restricted_one(self):
        # The switch has to re-enable, not just skip disabling: the panel is
        # reused across conversations, so a disabled emoji button would stick.
        panel = _Panel(restricted=[_GROUP])
        panel._apply_composer_permissions(_GROUP, {"remoteJid": _GROUP})
        jid = "5511988888888@s.whatsapp.net"
        panel._apply_composer_permissions(jid, {"remoteJid": jid})
        assert panel._emoji_btn.enabled is True


class TestLiveReapply:
    """refresh_composer_permissions(): the announce flag flipping while the
    group is on screen.

    _apply_composer_permissions() only ever ran from
    navigate_to_conversation(), which early-returns for the conversation
    already open — so a group switched to "only admins can send messages"
    while the user sat in it kept a writable message field, and re-selecting
    the chat did not help either.
    """

    def _open_panel(self, restricted=(), jid=_GROUP):
        panel = _Panel(restricted=restricted, open_jid=jid,
                       chats={jid: {"remoteJid": jid}})
        panel._apply_composer_permissions(jid, {"remoteJid": jid})
        return panel

    def test_becoming_restricted_makes_the_field_read_only(self):
        panel = self._open_panel()
        assert panel.message_field.editable is True
        panel.main_window._restricted.add(_GROUP)
        panel.refresh_composer_permissions(_GROUP)
        assert panel.message_field.shown is False
        assert panel._emoji_btn.enabled is False
        assert panel.message_label.label == "group_admins_only"

    def test_the_live_change_says_the_notice_and_nothing_else(self):
        # A message field that silently stops accepting text is precisely the
        # reported failure — a screen-reader user gets no other signal. The
        # one thing said is the notice that replaces the field.
        panel = self._open_panel()
        panel.main_window._restricted.add(_GROUP)
        panel.refresh_composer_permissions(_GROUP)
        assert panel.main_window.spoken == ["group_admins_only"]

    def test_with_the_focus_on_the_field_the_focus_moves_and_nothing_is_said(self):
        panel = self._open_panel()
        panel.message_field.focused = True
        panel.main_window._restricted.add(_GROUP)
        panel.refresh_composer_permissions(_GROUP)
        assert panel.message_label.focused is True
        assert panel.main_window.spoken == []

    def test_a_first_ever_verdict_says_nothing(self):
        # get_remote_chats() passes transition=False when it had no previous
        # verdict for the group: the composer was writable only because
        # nothing had answered yet, so the group did not just become
        # announcement-only — it may have been for months.
        panel = self._open_panel()
        panel.main_window._restricted.add(_GROUP)
        panel.refresh_composer_permissions(_GROUP, False)
        assert panel.message_field.shown is False
        assert panel.main_window.spoken == []

    def test_a_refresh_that_changes_nothing_says_nothing(self):
        panel = self._open_panel(restricted=[_GROUP])
        panel.refresh_composer_permissions(_GROUP)
        assert panel.message_field.shown is False
        assert panel.main_window.spoken == []

    def test_becoming_writable_again_reenables_without_announcing(self):
        panel = self._open_panel(restricted=[_GROUP])
        panel.main_window._restricted.discard(_GROUP)
        panel.refresh_composer_permissions(_GROUP)
        assert panel.message_field.shown is True
        assert panel.message_field.editable is True
        assert panel.message_label.notice_active is False
        assert panel.send_message_btn.enabled is True
        assert panel.main_window.spoken == []

    def test_another_groups_change_leaves_the_open_composer_alone(self):
        panel = self._open_panel()
        other = "999999-group@g.us"
        panel.main_window._restricted.add(other)
        panel.refresh_composer_permissions(other)
        assert panel.message_field.editable is True
        assert panel.conversation_panel.layouts == 0

    def test_no_open_conversation_is_a_no_op(self):
        panel = _Panel(restricted=[_GROUP])
        panel.refresh_composer_permissions(_GROUP)
        assert panel.message_field.editable is None


class TestLeftGroup:
    """A group the account left takes no message: it was typed, sent, refused
    by WhatsApp (HTTP 401) and shown as "Envio não confirmado"."""

    def _open_panel(self, left=(), restricted=(), jid=_GROUP):
        panel = _Panel(restricted=restricted, left=left, open_jid=jid,
                       chats={jid: {"remoteJid": jid}})
        panel._apply_composer_permissions(jid, {"remoteJid": jid})
        return panel

    def test_every_send_control_is_off_and_the_field_is_hidden(self):
        panel = self._open_panel(left=[_GROUP])
        assert panel.message_field.shown is False
        assert panel.message_label.notice_active is True
        assert panel.send_message_btn.enabled is False
        assert panel.record_voice_message_btn.enabled is False
        assert panel._add_attachment_btn.enabled is False
        assert panel._emoji_btn.enabled is False

    def test_the_label_is_the_reason(self):
        panel = _Panel(left=[_GROUP])
        assert panel._message_label_text(_GROUP, {"remoteJid": _GROUP}, "Grupo") == "group_send_blocked_left"

    def test_leaving_wins_over_admins_only(self):
        panel = _Panel(left=[_GROUP], restricted=[_GROUP])
        assert panel._message_label_text(_GROUP, {"remoteJid": _GROUP}, "Grupo") == "group_send_blocked_left"

    def test_a_private_chat_is_not_affected(self):
        jid = "5511988888888@s.whatsapp.net"
        panel = self._open_panel(left=[_GROUP], jid=jid)
        assert panel.message_field.shown is True
        assert panel.send_message_btn.enabled is True

    def test_leaving_while_the_group_is_open_moves_focus_to_the_notice(self):
        panel = self._open_panel()
        panel.message_field.focused = True
        panel.main_window._left.add(_GROUP)
        panel.refresh_composer_permissions(_GROUP)
        assert panel.message_label.focused is True
        assert panel.message_label.label == "group_send_blocked_left"
        assert panel.main_window.spoken == []

    def test_leaving_elsewhere_says_the_notice_once(self):
        panel = self._open_panel()
        panel.main_window._left.add(_GROUP)
        panel.refresh_composer_permissions(_GROUP)
        assert panel.main_window.spoken == ["group_send_blocked_left"]

    def test_no_focus_is_taken_when_the_field_did_not_have_it(self):
        panel = self._open_panel()
        panel.main_window._left.add(_GROUP)
        panel.refresh_composer_permissions(_GROUP)
        assert panel.message_label.focused is False

    def test_joining_again_gives_the_field_back_silently(self):
        panel = self._open_panel(left=[_GROUP])
        panel.main_window._left.discard(_GROUP)
        panel.refresh_composer_permissions(_GROUP)
        assert panel.message_field.shown is True
        assert panel.message_field.enabled is True
        assert panel.message_label.notice_active is False
        assert panel.send_message_btn.enabled is True
        assert panel.main_window.spoken == []

    def test_focus_goes_to_the_notice_while_blocked_and_to_the_field_otherwise(self):
        blocked = self._open_panel(left=[_GROUP])
        blocked._focus_composer()
        assert blocked.message_label.focused is True and blocked.message_field.focused is False
        free = self._open_panel()
        free._focus_composer()
        assert free.message_field.focused is True and free.message_label.focused is False

    def test_a_reply_or_quote_is_refused_with_the_reason(self):
        panel = self._open_panel(left=[_GROUP])
        panel.conversation_name = "Grupo"
        assert panel._refuse_when_send_blocked() is True
        assert panel.main_window.spoken == ["group_send_blocked_left"]

    def test_nothing_is_refused_in_a_writable_chat(self):
        panel = self._open_panel()
        assert panel._refuse_when_send_blocked() is False
        assert panel.main_window.spoken == []
