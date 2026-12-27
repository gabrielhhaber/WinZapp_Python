"""A channel's conversation (ui/conversation_panel/channel_conversation.py):
who pins there, and which loaded updates are pinned."""

from types import SimpleNamespace

from core import channels as ch
from core.websocket_client import WebSocketClient
from ui.conversation_panel.channel_conversation import (
    ChannelConversationMixin,
    fetch_channel_updates,
    remember_channel_roles,
)
from ui.conversation_panel.message_actions import MessageActionsMixin

CHANNEL = "120363000000000001@newsletter"


class _Normalizer:
    _normalize_wpp_message = WebSocketClient._normalize_wpp_message
    _clean_jid = WebSocketClient._clean_jid


def raw_update(jid=CHANNEL, server_id=4977):
    return {"id": f"false_{jid}_3EB0BBBBBBBBBBBBBBBB", "type": "chat", "t": 1790000200, "from": jid,
            "to": jid, "fromMe": False, "body": "Novidade", "serverId": server_id}


def test_a_channel_update_keeps_its_server_id_and_nothing_else_gets_one():
    assert _Normalizer()._normalize_wpp_message(raw_update())["serverId"] == 4977
    assert "serverId" not in _Normalizer()._normalize_wpp_message(raw_update(server_id=True))
    assert "serverId" not in _Normalizer()._normalize_wpp_message(raw_update("777@lid"))


def channel(role="admin", pinned=(8,)):
    return ch.Channel(jid=CHANNEL, name="", description="", followers=None, verified=False,
                      role=role, muted=None, invite="", created=0, pinned=pinned)


class Panel(ChannelConversationMixin):
    def __init__(self, role=""):
        self.main_window = SimpleNamespace(_channel_roles={CHANNEL: role} if role else {})
        self.refreshed = []
        self.conversation = {"remoteJid": CHANNEL, "messages": {"messages": {"records": [
            {"key": {"id": "A"}, "serverId": 7}, {"key": {"id": "B"}, "serverId": 8}]}}}

    def refresh_composer_permissions(self, jid, transition=True):
        self.refreshed.append(jid)


def test_only_an_admin_pins_and_only_an_update_with_a_server_id():
    assert Panel("admin")._can_pin_channel_update({"serverId": 7})
    assert not Panel("admin")._can_pin_channel_update({})
    assert not Panel("subscriber")._can_pin_channel_update({"serverId": 7})
    assert not Panel()._can_pin_channel_update({"serverId": 7})


def test_the_read_remembers_the_role_and_gives_the_pinned_updates():
    panel = Panel()
    pins = panel._channel_pins_from(CHANNEL, channel("owner"))
    assert [m["key"]["id"] for m in pins] == ["B"] and pins[0]["pinInChat"]
    assert panel.main_window._channel_roles == {CHANNEL: "owner"}
    assert panel.refreshed == [CHANNEL]                   # the composer follows the role
    assert panel._channel_pins_from(CHANNEL, None) is None


def test_the_channels_window_fills_the_roles_it_read():
    window = SimpleNamespace()
    remember_channel_roles(window, [channel("admin"), channel("")])
    assert window._channel_roles == {CHANNEL: "admin"}


class PinPanel(Panel):
    _on_menu_pin_message = MessageActionsMixin._on_menu_pin_message

    def __init__(self, role):
        super().__init__(role)
        self.said = []
        self.main_window.output = self.said.append
        self.main_window.i18n = SimpleNamespace(t=lambda key: key)

    def _reject_system_event_action(self, msg):
        return False


def test_a_follower_pressing_pin_hears_why_and_nothing_changes():
    panel = PinPanel("subscriber")
    msg = {"key": {"id": "A"}, "serverId": 7}
    panel._on_menu_pin_message(msg)
    assert panel.said == ["channel_pin_admins_only"]
    assert "pinInChat" not in msg


def test_a_channel_update_goes_out_with_its_link_card_to_the_channel(monkeypatch):
    from tests.test_reply_with_mention_keeps_quote import _OK, QUOTED, _Response, _Stub, _answer
    calls = _answer(monkeypatch, _Response(201, _OK))
    _Stub().send_text_message(CHANNEL, "Novidade", quoted=QUOTED,
                              mentioned_jids=["5511888888888@s.whatsapp.net"],
                              link_preview={"title": "x"})
    (route, payload), = calls
    assert route == "send-message"
    assert payload["phone"] == [CHANNEL] and payload["isNewsletter"] is True
    assert "messageId" not in payload and "mentioned" not in payload
    assert payload["options"]["linkPreview"]["title"] == "x"


class SendPanel(Panel):
    from ui.conversation_panel.text_sending import TextSendingMixin
    on_send_message = TextSendingMixin.on_send_message

    def __init__(self, role):
        super().__init__(role)
        self.message_field = SimpleNamespace(GetValue=lambda: "Novidade")
        self._editing_message_id = None
        self.sent = []
        self.main_window.ensure_meta_ai_terms = lambda jid: True

    def _text_with_trailing_emoticon(self, text):
        return text

    def _send_new_text_message(self, text, jid):
        self.sent.append((text, jid))


def test_only_an_admin_posts_from_the_field():
    follower, admin = SendPanel("subscriber"), SendPanel("admin")
    follower.on_send_message(None)
    admin.on_send_message(None)
    assert follower.sent == [] and admin.sent == [("Novidade", CHANNEL)]


class GuardPanel(Panel):
    from ui.conversation_panel.composer import ComposerMixin
    from ui.conversation_panel.voice_recording import VoiceRecordingMixin
    _paste_clipboard_as_attachment = ComposerMixin._paste_clipboard_as_attachment
    _start_voice_recording = VoiceRecordingMixin._start_voice_recording

    def __init__(self, jid=CHANNEL):
        super().__init__("admin")
        self.conversation["remoteJid"] = jid
        self.said = []
        self.main_window.output = self.said.append
        self.main_window.i18n = SimpleNamespace(t=lambda key: key)


def test_a_voice_note_in_a_channel_is_refused_with_the_reason():
    # a pasted file or image: tests/test_paste_non_text_as_attachment.py
    panel = GuardPanel()
    assert panel._start_voice_recording() is None
    # the engine posts photos, videos and polls (WPPConnect): the reason names them
    assert panel.said == ["channel_post_kinds"]
    panel = GuardPanel()
    panel.main_window._channel_post_kinds = set()      # an engine that posts text only
    assert panel._start_voice_recording() is None
    assert panel.said == ["channel_text_only"]
    from ui.conversation_panel.channel_conversation import refuse_in_channel
    assert refuse_in_channel(GuardPanel("5511999998888@s.whatsapp.net")) is False


class ReadPanel(Panel):
    from ui.conversation_panel.pinned_messages import PinnedMessagesMixin
    _load_pinned_messages = PinnedMessagesMixin._load_pinned_messages
    _submit_pinned_read = PinnedMessagesMixin._submit_pinned_read

    def _finish_channel_pins_read(self, *args):
        pass

    def __init__(self):
        super().__init__()
        self._pinned_writes, self._pinned_visit = set(), object()
        self._pinned_inflight = self._pinned_followup = None
        self._pinned_announce_pending = self._pinned_announce_done = False
        self.submitted = []
        self.main_window._msg_bg_executor = SimpleNamespace(submit=self.submitted.append)
        self.main_window.get_pinned_messages = lambda jid: (_ for _ in ()).throw(AssertionError)


def test_opening_a_channel_reads_the_channel_itself_for_its_role_and_pins(monkeypatch):
    # navigate_to_conversation() calls _load_pinned_messages on every open.
    panel = ReadPanel()
    asked = []
    monkeypatch.setattr(panel, "_read_channel_state", lambda jid: asked.append(jid) or None, raising=False)
    import wx
    monkeypatch.setattr(wx, "CallAfter", lambda *a, **k: None)
    panel._load_pinned_messages()
    (read,) = panel.submitted
    read()
    assert asked == [CHANNEL]


# ---------------------------------------- a channel opened reads its updates
def test_an_opened_channel_reads_its_updates_at_once():
    # report of 2026-11-11: a recommended channel opened on "no updates in
    # this channel yet"; the sync round read its 101 updates 47 s later
    chat = {"remoteJid": CHANNEL}
    asked = []
    mw = SimpleNamespace(chats={CHANNEL: chat},
                         sync_chat_messages=lambda c, sync_mode: asked.append((c, sync_mode)))
    fetch_channel_updates(mw, CHANNEL).join(5)
    assert asked == [(chat, "full")]


def test_only_a_known_channel_is_read():
    def never(*a, **k):
        raise AssertionError("asked")
    group = "1203630000@g.us"
    mw = SimpleNamespace(chats={group: {"remoteJid": group}}, sync_chat_messages=never)
    assert fetch_channel_updates(mw, group) is None
    assert fetch_channel_updates(mw, CHANNEL) is None


def test_a_failed_read_is_only_logged():
    def fails(chat, sync_mode):
        raise OSError("down")
    mw = SimpleNamespace(chats={CHANNEL: {"remoteJid": CHANNEL}}, sync_chat_messages=fails)
    fetch_channel_updates(mw, CHANNEL).join(5)


def test_a_failure_in_the_channel_finish_still_ends_the_running_read(monkeypatch):
    from ui.conversation_panel.pinned_messages import PinnedMessagesMixin
    panel = ReadPanel()
    ended = []

    def boom(jid, channel):
        raise RuntimeError("bad channel data")
    monkeypatch.setattr(panel, "_channel_pins_from", boom, raising=False)
    monkeypatch.setattr(panel, "_finish_pinned_messages_read",
                        lambda jid, visit, request, messages, show: ended.append(messages), raising=False)
    PinnedMessagesMixin._finish_channel_pins_read(panel, CHANNEL, panel._pinned_visit, object(), None, False)
    assert ended == [None]
