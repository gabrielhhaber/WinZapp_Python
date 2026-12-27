"""The virtual buffer's quick composer and voice keys.

core/virtual_buffer_compose.py is called directly; the mixin
(main_window/virtual_buffer_compose.py) runs on a plain stub whose dialog
factory returns a recorder, so no window is created and no key registered.
"""

import types

import pytest
import wx

import main_window.virtual_buffer_compose as compose
from core import virtual_buffer_compose as vbc
from core.virtual_buffer_compose import VoiceState
from main_window.shortcuts import ShortcutsMixin
from main_window.virtual_buffer import VirtualBufferMixin
from main_window.virtual_buffer_compose import VirtualBufferComposeMixin
from ui.conversations import ConversationsPanel

CHAT = {"remoteJid": "1@s.whatsapp.net", "name": "Ana"}


def _state(recording=False, paused=False, previewing=False, transition=False):
    return VoiceState(recording, paused, previewing, transition)


# ── voice_state / voice_status ───────────────────────────────────────────────

def test_voice_state_reads_the_panel():
    panel = types.SimpleNamespace(_is_recording=False, _recording_starting=True,
                                  _recording_paused=True, _recorded_audio_sound=object(),
                                  _system_audio_session={"transition": True})
    assert vbc.voice_state(panel) == _state(True, True, True, True)
    assert vbc.voice_state(types.SimpleNamespace()) == _state()


@pytest.mark.parametrize("before, after, key", [
    (_state(), _state(recording=True), "virtual_buffer_voice_recording"),
    (_state(), _state(), None),  # refused (no microphone, a channel): the panel said why
    (_state(recording=True), _state(recording=True), "virtual_buffer_voice_already_recording"),
])
def test_start(before, after, key):
    assert vbc.voice_status("start_recording", before, after) == key


@pytest.mark.parametrize("action", [
    "pause_recording", "play_preview", "discard_recording", "send_voice"])
def test_every_other_key_says_nothing_is_recording(action):
    assert vbc.voice_status(action, _state(), _state()) == "virtual_buffer_voice_not_recording"


@pytest.mark.parametrize("before, after, key", [
    (_state(True), _state(True, paused=True), "virtual_buffer_voice_paused"),
    (_state(True, paused=True), _state(True), "virtual_buffer_voice_resumed"),
    # A system-audio pause settles later: say where it is heading.
    (_state(True), _state(True, transition=True), "virtual_buffer_voice_paused"),
    (_state(True, paused=True), _state(True, paused=True, transition=True),
     "virtual_buffer_voice_resumed"),
    # Mid-transition, the panel ignores the key.
    (_state(True, transition=True), _state(True, transition=True), None),
])
def test_pause(before, after, key):
    assert vbc.voice_status("pause_recording", before, after) == key


@pytest.mark.parametrize("before, after, key", [
    (_state(True), _state(True), "virtual_buffer_voice_pause_first"),
    (_state(True, True), _state(True, True, previewing=True), "virtual_buffer_voice_preview_playing"),
    (_state(True, True, previewing=True), _state(True, True), "virtual_buffer_voice_preview_stopped"),
    (_state(True, True), _state(True, True), None),  # nothing recorded yet
])
def test_preview(before, after, key):
    assert vbc.voice_status("play_preview", before, after) == key


def test_discard_and_send():
    assert vbc.voice_status("discard_recording", _state(True), _state()) == "virtual_buffer_voice_discarded"
    assert vbc.voice_status("send_voice", _state(True), _state()) is None  # its sound says it


# ── the mixin on a stub ──────────────────────────────────────────────────────

class _I18n:
    def t(self, key):
        return f"<{key}>"


class _Speech:
    def __init__(self):
        self.said = []

    def output(self, text, **options):
        self.said.append((text, options))


class _Sound:
    def __init__(self):
        self.plays = 0

    def play(self):
        self.plays += 1


class _Dialog:
    def __init__(self, label, before_close, answer=wx.ID_OK, text="hello",
                 on_show=None, on_close=None, picked=None):
        self.label, self.answer, self._text, self.on_show = label, answer, text, on_show
        self.picked = picked or ([], {})
        self.before_close, self.on_close = before_close, on_close
        self.destroyed = False

    def ShowModal(self):
        if self.on_show:
            self.on_show(self)
        # Enter and Escape alike: the real dialog runs it before EndModal.
        self.before_close()
        if self.on_close:
            self.on_close(self)
        return self.answer

    def text(self):
        return self._text

    def mentions(self):
        return self.picked

    def Destroy(self):
        self.destroyed = True


class _Panel:
    def __init__(self, conversation=CHAT, messages=()):
        self.conversation = conversation
        self._sorted_messages = list(messages)
        self.queued = []
        self.calls = []
        self.refuse = False
        self._is_recording = False
        self._recording_paused = False

    def _no_conversation_open_announced(self):
        if self.conversation is None:
            self.calls.append("no_chat_open")
            return True
        return False

    def _reply_refused(self, msg):
        return self.refuse

    def _reply_label(self, msg):
        return f"Re&ply to {msg['key']['id']}"

    def _compose_label(self):
        return "Ty&pe a message to Ana"

    def _channel_admin(self, jid):
        return False

    def _text_with_trailing_emoticon(self, text):
        return text + "!"

    def _fetch_group_participants(self, jid):
        pass

    def _build_mention_payload(self, text, pending, names):
        self.payloads = getattr(self, "payloads", []) + [(text, list(pending), dict(names))]
        if not pending:
            return text, None
        return text.replace("@Ana", "@5511"), ["5511@s.whatsapp.net"]

    def _queue_text_message(self, text, jid, *, quoted=None, api_text=None, mentioned=None):
        self.queued.append((text, jid, quoted))
        self.sent_as = (api_text, mentioned)
        return f"local-{len(self.queued)}"

    def _start_voice_recording(self, report=None):
        self.calls.append("start")
        self.report = report
        self._is_recording = True

    def _toggle_pause_recording(self, event):
        self.calls.append(("pause", event))
        self._recording_paused = not self._recording_paused

    def _toggle_play_recorded_audio(self, event):
        self.calls.append(("preview", event))

    def _discard_voice_message(self, event):
        self.calls.append(("discard", event))
        self._is_recording = False

    def _send_voice_message(self, event):
        self.calls.append(("send", event))
        self._is_recording = False


class _Window(VirtualBufferComposeMixin):
    _virtual_buffer_speak = VirtualBufferMixin._virtual_buffer_speak

    def __init__(self, panel=None, dialog=None, cursor_row=None, terms=True):
        self.conversations_panel = panel or _Panel()
        self.i18n = _I18n()
        self.speak_output = _Speech()
        self.message_sent_sound = _Sound()
        self.dialogs = []
        self._dialog_kwargs = dialog or {}
        self._cursor_row = cursor_row
        self._terms = terms

    def _quick_composer_spelling(self):
        return "spelling"

    def _normalize_jid(self, jid):
        return jid

    def _chat_jids_equivalent(self, left, right):
        return left == right

    def _quick_composer_factory(self, label, i18n, before_close, spelling, mentions=None):
        assert spelling == "spelling"
        self.mention_source = mentions
        dialog = _Dialog(label, before_close, **self._dialog_kwargs)
        self.dialogs.append(dialog)
        return dialog

    def _virtual_buffer_cursor(self, buffer_id):
        assert buffer_id == "messages"
        return [], self._cursor_row

    def ensure_meta_ai_terms(self, jid):
        return self._terms

    def _is_group_send_restricted(self, chat):
        return bool(chat.get("admins_only"))

    def _is_group_left(self, jid):
        return jid in getattr(self, "left_groups", ())

    def said(self):
        return [text for text, _ in self.speak_output.said]


@pytest.fixture(autouse=True)
def _no_desktop(monkeypatch):
    """Nothing here may touch the real foreground or start a timer."""
    focus = []
    monkeypatch.setattr(compose, "foreground_window", lambda: 4242)
    monkeypatch.setattr(compose, "force_foreground", lambda hwnd: focus.append(hwnd))
    def front(window, topmost=False):
        assert topmost, "the composer opens over another program's window"
        focus.append(window)

    monkeypatch.setattr(compose, "bring_modal_to_front", front)
    # The calls run at once, so their arguments are checked as well.
    monkeypatch.setattr(compose.wx, "CallAfter", lambda func, *a, **kw: front(*a, **kw))
    monkeypatch.setattr(compose.wx, "CallLater", lambda delay, func, *a, **kw: func(*a, **kw))
    monkeypatch.setattr(compose, "renotify_focus", lambda window: focus.append(("focus", window)))
    return focus


def test_send_message_queues_the_text_and_gives_the_focus_back(_no_desktop):
    mw = _Window()
    mw._virtual_buffer_compose("send_message")
    assert mw.dialogs[0].label == "Ty&pe a message to Ana"
    assert mw.dialogs[0].destroyed
    assert mw.conversations_panel.queued == [("hello!", CHAT["remoteJid"], None)]
    assert mw._virtual_buffer_sends == {"local-1"}
    assert _no_desktop[-1] == 4242
    assert mw._virtual_buffer_dialog is None


def test_escape_sends_nothing_and_still_gives_the_focus_back(_no_desktop):
    mw = _Window(dialog={"answer": wx.ID_CANCEL})
    mw._virtual_buffer_compose("send_message")
    assert mw.conversations_panel.queued == []
    assert mw.dialogs[0].destroyed
    assert _no_desktop[-1] == 4242


def test_the_focus_goes_back_while_the_composer_is_still_in_front(_no_desktop):
    """Hidden as the active window, the composer handed the activation to the
    main window, and NVDA announced WinZapp before the focus came back."""
    seen = []
    mw = _Window(dialog={"on_close": lambda d: seen.append(list(_no_desktop))})
    mw._virtual_buffer_compose("send_message")
    assert seen[0][-1] == 4242


def test_no_chat_open_opens_nothing():
    mw = _Window(panel=_Panel(conversation=None))
    mw._virtual_buffer_compose("send_message")
    mw._virtual_buffer_voice("start_recording")
    assert mw.dialogs == []
    assert mw.conversations_panel.calls == ["no_chat_open", "no_chat_open"]


def test_the_composer_takes_the_foreground_at_once(monkeypatch):
    # A raise only after a delay left it behind the program in front.
    soon = []
    monkeypatch.setattr(compose.wx, "CallAfter", lambda func, *a, **kw: soon.append((func, a, kw)))
    mw = _Window()
    mw._virtual_buffer_compose("send_message")
    assert soon == [(compose.bring_modal_to_front, (mw.dialogs[0],), {"topmost": True})]


def test_the_later_raise_says_the_field_again(_no_desktop):
    """Its field took the focus before the composer had the foreground: NVDA
    dropped that event and stayed silent on about half the opens (VM)."""
    seen = []
    mw = _Window(dialog={"on_show": lambda d: seen.extend(_no_desktop)})
    mw._virtual_buffer_compose("send_message")
    dialog = mw.dialogs[0]
    assert seen == [dialog, dialog, ("focus", dialog)]


def test_a_second_press_brings_the_open_composer_forward(_no_desktop):
    def press_again(dialog):
        mw._virtual_buffer_compose("reply")

    mw = _Window(dialog={"on_show": press_again})
    mw._virtual_buffer_compose("send_message")
    assert len(mw.dialogs) == 1
    assert mw.dialogs[0] in _no_desktop


def test_reply_quotes_the_message_under_the_cursor():
    msg = {"key": {"id": "M1"}, "text": "hi"}
    mw = _Window(panel=_Panel(messages=[{"_type": "separator"}, msg]), cursor_row=1)
    mw._virtual_buffer_compose("reply")
    assert mw.dialogs[0].label == "Re&ply to M1"
    assert mw.conversations_panel.queued == [("hello!", CHAT["remoteJid"], msg)]


@pytest.mark.parametrize("messages, row", [
    ([], None),
    ([{"_type": "separator"}], 0),
    ([{"key": {"id": "L"}, "_local_pending": True}], 0),
    ([{"key": {"id": "L"}, "_send_failed": True}], 0),
    ([{"key": {"id": "L"}, "_send_unconfirmed": True}], 0),
])
def test_reply_without_a_quotable_message_says_so(messages, row):
    mw = _Window(panel=_Panel(messages=messages), cursor_row=row)
    mw._virtual_buffer_compose("reply")
    assert mw.dialogs == []
    assert mw.said() == ["<virtual_buffer_no_message>"]


def test_reply_to_a_refused_message_opens_nothing():
    panel = _Panel(messages=[{"key": {"id": "M1"}}])
    panel.refuse = True
    mw = _Window(panel=panel, cursor_row=0)
    mw._virtual_buffer_compose("reply")
    assert mw.dialogs == []


def test_the_chat_changing_while_open_is_not_sent():
    def switch_chat(dialog):
        mw.conversations_panel.conversation = {"remoteJid": "2@s.whatsapp.net"}

    mw = _Window(dialog={"on_show": switch_chat})
    mw._virtual_buffer_compose("send_message")
    assert mw.conversations_panel.queued == []
    assert mw.said() == ["<virtual_buffer_message_not_sent>"]


def test_a_background_sync_replacing_the_chats_dict_still_sends():
    def refresh_chat(dialog):
        mw.conversations_panel.conversation = dict(CHAT)

    mw = _Window(dialog={"on_show": refresh_chat})
    mw._virtual_buffer_compose("send_message")
    assert mw.conversations_panel.queued == [("hello!", CHAT["remoteJid"], None)]
    assert mw.said() == []


@pytest.mark.parametrize("conversation, key", [
    ({"remoteJid": "9@newsletter"}, "channel_read_only"),
    ({"remoteJid": "9@g.us", "admins_only": True}, "group_admins_only"),
])
@pytest.mark.parametrize("action", ["send_message", "start_recording"])
def test_a_chat_that_takes_nothing_from_the_user_says_so_up_front(conversation, key, action):
    mw = _Window(panel=_Panel(conversation=conversation))
    if action == "send_message":
        mw._virtual_buffer_compose(action)
    else:
        mw._virtual_buffer_voice(action)
    assert mw.dialogs == [] and mw.conversations_panel.calls == []
    assert mw.said() == [f"<{key}>"]


def test_a_group_the_user_left_says_so_up_front_and_wins_over_admins_only():
    mw = _Window(panel=_Panel(conversation={"remoteJid": "9@g.us", "admins_only": True}))
    mw.left_groups = {"9@g.us"}
    mw._virtual_buffer_compose("send_message")
    assert mw.dialogs == [] and mw.said() == ["<group_send_blocked_left>"]


def test_the_refusal_is_spoken_without_its_alt_letter():
    mw = _Window(panel=_Panel(conversation={"remoteJid": "9@g.us", "admins_only": True}))
    mw.i18n.t = lambda key: "Only admins can send messages in this grou&p"
    mw._virtual_buffer_compose("send_message")
    assert mw.said() == ["Only admins can send messages in this group"]


def test_the_refusal_reads_the_latest_group_metadata():
    # a sync replaced the chat's dict; the open conversation still holds the old one
    mw = _Window(panel=_Panel(conversation={"remoteJid": "9@g.us"}))
    mw.chats = {"9@g.us": {"remoteJid": "9@g.us", "admins_only": True}}
    mw._virtual_buffer_compose("send_message")
    assert mw.dialogs == [] and mw.said() == ["<group_admins_only>"]


def test_a_right_to_post_lost_while_the_composer_is_open_is_not_sent():
    chat = {"remoteJid": "9@g.us"}
    def restrict(dialog):
        chat["admins_only"] = True
    mw = _Window(panel=_Panel(conversation=chat), dialog={"on_show": restrict})
    mw._virtual_buffer_compose("send_message")
    assert mw.conversations_panel.queued == []
    assert mw.said() == ["<virtual_buffer_message_not_sent>"]


def test_declined_meta_ai_terms_send_nothing():
    mw = _Window(terms=False)
    mw._virtual_buffer_compose("send_message")
    assert mw.conversations_panel.queued == []


def test_speech_is_flagged_off_while_the_composer_is_open():
    seen = []
    mw = _Window(dialog={"on_show": lambda d: seen.append(mw._virtual_buffer_answering)})
    mw._virtual_buffer_answering = True
    mw._virtual_buffer_compose("send_message")
    assert seen == [False]


# ── a composer send's outcome ────────────────────────────────────────────────

def test_other_messages_are_not_the_composers():
    mw = _Window()
    assert mw._virtual_buffer_send_settled("x", "failed") is False
    assert mw.said() == []


def test_delivered_off_screen_plays_the_sent_sound_once():
    mw = _Window()
    mw._virtual_buffer_sends = {"local-1"}
    assert mw._virtual_buffer_send_settled("local-1", "sent") is False
    assert mw._virtual_buffer_send_settled("local-1", "sent") is False
    assert mw.message_sent_sound.plays == 1


def test_delivered_after_the_panel_played_it_plays_nothing_more():
    # the echo marked it sent on screen, then the user switched chats
    panel = _Panel()
    panel._played_sent_local_ids = {"local-1"}
    mw = _Window(panel=panel)
    mw._virtual_buffer_sends = {"local-1"}
    mw._virtual_buffer_send_settled("local-1", "sent")
    assert mw.message_sent_sound.plays == 0


def test_delivered_on_screen_leaves_the_sound_to_the_panel():
    mw = _Window(panel=_Panel(messages=[{"_local_id": "local-1"}]))
    mw._virtual_buffer_sends = {"local-1"}
    mw._virtual_buffer_send_settled("local-1", "sent")
    assert mw.message_sent_sound.plays == 0


@pytest.mark.parametrize("outcome, key", [
    ("failed", "<virtual_buffer_message_not_sent>"),
    ("unconfirmed", "<message_send_unconfirmed>"),
])
def test_a_refused_send_is_spoken_from_any_program(outcome, key):
    mw = _Window()
    mw._virtual_buffer_sends = {"local-1"}
    assert mw._virtual_buffer_send_settled("local-1", outcome) is True
    assert mw.speak_output.said == [(key, {"interrupt": True, "even_in_background": True})]


# ── voice keys ───────────────────────────────────────────────────────────────

def test_start_then_pause_then_send():
    mw = _Window()
    panel = mw.conversations_panel
    mw._virtual_buffer_voice("start_recording")
    mw._virtual_buffer_voice("start_recording")
    mw._virtual_buffer_voice("pause_recording")
    mw._virtual_buffer_voice("send_voice")
    assert panel.calls == ["start", ("pause", None), ("send", None)]
    assert mw.said() == ["<virtual_buffer_voice_recording>",
                         "<virtual_buffer_voice_already_recording>",
                         "<virtual_buffer_voice_paused>"]


def test_a_microphone_failure_is_said_not_shown_in_a_box():
    """A message box would leave the focus in WinZapp, away from the program
    the record key was pressed in."""
    mw = _Window()
    mw._virtual_buffer_voice("start_recording")
    mw.conversations_panel.report("<voice_recording_device_failed>")
    assert mw.said()[-1] == "<voice_recording_device_failed>"


def test_keys_while_nothing_records_call_nothing():
    mw = _Window()
    mw._virtual_buffer_voice("discard_recording")
    assert mw.conversations_panel.calls == []
    assert mw.said() == ["<virtual_buffer_voice_not_recording>"]


VOICE = {"key": {"id": "V1"}, "messageType": "audioMessage"}
TEXT = {"key": {"id": "T1"}, "messageType": "conversation"}


class _PlayPanel(_Panel):
    def _toggle_audio_message_playback(self, msg):
        self.calls.append(("play", msg["key"]["id"]))


class _PlayWindow(_Window):
    def _virtual_buffer_open_pending(self):
        self.conversations_panel.calls.append("open_pending")


def test_is_playable():
    assert vbc.is_playable(VOICE)
    assert not vbc.is_playable(TEXT)
    assert not vbc.is_playable(None)


def test_play_key_plays_the_voice_message_under_the_cursor():
    panel = _PlayPanel(messages=[TEXT, VOICE])
    mw = _PlayWindow(panel=panel, cursor_row=1)
    mw._virtual_buffer_play()
    assert panel.calls == ["open_pending", ("play", "V1")]
    assert mw.said() == []  # the audio itself answers


@pytest.mark.parametrize("row", [0, None, 5])
def test_play_key_on_anything_else_says_so(row):
    panel = _PlayPanel(messages=[TEXT, VOICE])
    mw = _PlayWindow(panel=panel, cursor_row=row)
    mw._virtual_buffer_play()
    assert panel.calls == ["open_pending"]
    assert mw.said() == ["<virtual_buffer_not_voice_message>"]


def test_play_key_with_no_chat_open():
    panel = _PlayPanel(conversation=None)
    mw = _PlayWindow(panel=panel)
    mw._virtual_buffer_play()
    assert panel.calls == ["open_pending", "no_chat_open"]
    assert mw.said() == []


def test_play_key_while_recording_plays_back_the_recording():
    panel = _PlayPanel(messages=[VOICE])
    panel._is_recording = panel._recording_paused = True
    mw = _PlayWindow(panel=panel, cursor_row=0)
    mw._virtual_buffer_play()
    # No chat is switched mid-recording and no message is played.
    assert panel.calls == [("preview", None)]


def test_discard():
    panel = _Panel()
    panel._is_recording = True
    mw = _Window(panel=panel)
    mw._virtual_buffer_voice("discard_recording")
    assert mw.said() == ["<virtual_buffer_voice_discarded>"]


# ── wiring ───────────────────────────────────────────────────────────────────

def test_main_window_output_reaches_the_background_while_a_key_answers():
    mw = types.SimpleNamespace(speak_output=_Speech(), _virtual_buffer_answering=True)
    ShortcutsMixin.output(mw, "x")
    mw._virtual_buffer_answering = False
    ShortcutsMixin.output(mw, "y", interrupt=True)
    assert mw.speak_output.said == [("x", {"interrupt": False, "even_in_background": True}),
                                    ("y", {"interrupt": True})]


@pytest.mark.parametrize("action, method", [
    ("send_message", "_virtual_buffer_compose"),
    ("reply", "_virtual_buffer_compose"),
    ("start_recording", "_virtual_buffer_voice"),
    ("send_voice", "_virtual_buffer_voice"),
])
def test_the_key_dispatch_raises_and_drops_the_answering_flag(action, method):
    seen = []

    class _Stub:
        _on_virtual_buffer_key = VirtualBufferMixin._on_virtual_buffer_key

        def _virtual_buffer_enabled(self):
            return True

        def _virtual_buffer_refresh_accounts(self):
            pass

        def _virtual_buffer_open_pending(self):
            pass

        def _virtual_buffer_holds_keys(self):
            return True

    stub = _Stub()
    setattr(stub, method, lambda a: seen.append((a, stub._virtual_buffer_answering)))
    stub._on_virtual_buffer_key(action)
    assert seen == [(action, True)]
    assert stub._virtual_buffer_answering is False


def test_main_window_has_the_mixin():
    from main import MainWindow
    assert issubclass(MainWindow, VirtualBufferComposeMixin)


# ── the panel helpers the Reply key shares with Alt+R ────────────────────────

class _ReplyPanel:
    _reply_refused = ConversationsPanel._reply_refused
    _reply_label = ConversationsPanel._reply_label
    _compose_label = ConversationsPanel._compose_label
    _refuse_when_send_blocked = ConversationsPanel._refuse_when_send_blocked

    def __init__(self, jid="1@g.us"):
        self.conversation = {"remoteJid": jid}
        self.conversation_name = "Team"
        self.said = []
        self.main_window = types.SimpleNamespace(
            i18n=types.SimpleNamespace(t=lambda k: {
                "reply_to": "Reply to {name}", "reply_to_group": "Reply to {name} in {group}",
                "type_message": "Type to", "type_message_group": "Type in",
                "reply_quote_lost": "lost"}[k]),
            output=lambda text, **kw: self.said.append(text))

    def _sender_label(self, msg):
        return "Bia"

    def _is_system_event(self, msg):
        return msg.get("system", False)

    def _reject_system_event_action(self, msg):
        self.said.append("call")


def test_reply_label_names_the_group_for_someone_elses_message():
    panel = _ReplyPanel()
    assert panel._reply_label({"key": {"fromMe": False}}) == "Reply to Bia in Team"
    assert panel._reply_label({"key": {"fromMe": True}}) == "Reply to Bia"
    assert panel._compose_label() == "Type in Team"
    assert _ReplyPanel("1@s.whatsapp.net")._compose_label() == "Type to Team"


def test_reply_refused_for_a_system_event(monkeypatch):
    import ui.conversation_panel.message_menu as menu
    monkeypatch.setattr(menu, "refuse_in_channel", lambda panel: False)
    monkeypatch.setattr(menu, "is_call_log", lambda msg: False)
    panel = _ReplyPanel()
    assert panel._reply_refused({"system": True}) is True
    assert panel.said == ["lost"]
    assert panel._reply_refused({}) is False


# ── Pasting and spelling in the composer ────────────────────────────────────

from ui.dialogs.quick_composer import QuickComposerDialog  # noqa: E402


@pytest.mark.wxgui
def test_quick_composer_pastes_both_paragraphs(wx_app):
    from tests.conftest import set_clipboard_text

    dialog = QuickComposerDialog("Send", types.SimpleNamespace(t=str))
    try:
        if not set_clipboard_text("First paragraph\n\nSecond paragraph BANANA 12345"):
            pytest.skip("clipboard unavailable")
        dialog.field.Paste()
        assert dialog.field.GetNumberOfLines() == 3
        assert dialog.text() == "First paragraph\n\nSecond paragraph BANANA 12345"
    finally:
        dialog.Destroy()


class _Checker:
    def __init__(self, suggestions=None):
        self.calls = []
        self._suggestions = suggestions

    def text_changed(self, text):
        self.calls.append(("text_changed", text))

    def reset(self, text=""):
        self.calls.append(("reset", text))

    def caret_moved(self, text, index):
        self.calls.append(("caret_moved", text, index))

    def suggestions_at(self, text, index, limit=5):
        return self._suggestions


class _Field:
    def __init__(self, text="helo", caret=4):
        self.text, self.caret, self.written = text, caret, []

    def GetValue(self):
        return self.text

    def GetInsertionPoint(self):
        return self.caret

    def SetSelection(self, start, end):
        self.selection = (start, end)

    def WriteText(self, text):
        self.written.append((self.selection, text))

    def SetFocus(self):
        pass


class _Event:
    def __init__(self, key=None, at=wx.DefaultPosition):
        self.key, self.at, self.skipped = key, at, False

    def GetPosition(self):
        return self.at  # the Applications key carries none

    def GetKeyCode(self):
        return self.key

    def Skip(self):
        self.skipped = True


def _composer(enabled=True, suggestions=None, text="helo"):
    return types.SimpleNamespace(
        field=_Field(text), _checker=_Checker(suggestions), _spelling_on=lambda: enabled,
        _mentions=None, _mention_shown=lambda: False,
        _index=QuickComposerDialog._index.__get__(object()),
    )


@pytest.mark.parametrize("enabled, call", [(True, "text_changed"), (False, "reset")])
def test_typing_in_the_composer_is_spell_checked_only_when_on(enabled, call):
    dialog, event = _composer(enabled), _Event()
    QuickComposerDialog._on_text(dialog, event)
    assert dialog._checker.calls == [(call, "helo")]
    assert event.skipped


@pytest.mark.parametrize("key, cued", [(wx.WXK_LEFT, True), (ord("A"), False)])
def test_a_caret_key_cues_the_word_it_lands_on(monkeypatch, key, cued):
    later = []
    monkeypatch.setattr(wx, "CallAfter", lambda fn, *a: later.append(fn))
    dialog, event = _composer(), _Event(key)
    dialog._cue_at_caret = "cue"
    QuickComposerDialog._on_key(dialog, event)
    assert later == (["cue"] if cued else [])
    assert event.skipped


def test_the_cue_reads_the_word_at_the_caret():
    dialog = _composer()
    QuickComposerDialog._cue_at_caret(dialog)
    assert dialog._checker.calls == [("caret_moved", "helo", 4)]


def test_no_misspelled_word_keeps_the_fields_own_menu():
    dialog, event = _composer(suggestions=None), _Event()
    QuickComposerDialog._on_context_menu(dialog, event)
    assert event.skipped


def test_a_right_click_checks_the_word_clicked_not_the_one_at_the_caret():
    dialog, asked = _composer(text="say helo"), []
    dialog._checker.suggestions_at = lambda text, index: asked.append(index)
    dialog.field.ScreenToClient = lambda point: point
    dialog.field.HitTestPos = lambda point: (0, 1)
    QuickComposerDialog._on_context_menu(dialog, _Event(at=wx.Point(10, 20)))
    assert asked == [1]


def test_a_suggestion_replaces_the_word():
    dialog = _composer(text="say helo")
    QuickComposerDialog._replace(dialog, 4, 8, "hello")
    assert dialog.field.written == [((4, 8), "hello")]


def test_the_composer_spells_in_the_interface_language(monkeypatch):
    import core.spell_checker as spell
    made = {}
    monkeypatch.setattr(spell, "WindowsSpellChecker",
                        lambda **kwargs: made.update(kwargs) or "checker")
    window = types.SimpleNamespace(
        settings={"general": {"language": "pt-BR"}},
        spelling_error_sound=types.SimpleNamespace(play="play"),
        conversations_panel=types.SimpleNamespace(_spell_check_enabled="enabled"),
    )
    spelling = VirtualBufferComposeMixin._quick_composer_spelling(window)
    assert spelling == ("checker", "enabled")
    assert made == {"language": "pt-BR", "on_error": "play"}


# ── @mentions in a group (issue #1130) ──────────────────────────────────────

GROUP = {"remoteJid": "120363@g.us", "name": "Team"}
PEOPLE = [("Ana", "5511@s.whatsapp.net"), ("Bia", "5522@s.whatsapp.net")]


def test_a_group_composer_gets_the_participants_as_its_mention_source():
    panel = _Panel(conversation=GROUP)
    panel._group_participants_cache = PEOPLE
    mw = _Window(panel=panel)
    mw._virtual_buffer_compose("send_message")
    assert mw.mention_source.participants() == PEOPLE


def test_a_private_chat_gets_no_mention_source():
    mw = _Window()
    mw._virtual_buffer_compose("send_message")
    assert mw.mention_source is None


def test_an_empty_participant_cache_is_fetched_in_the_background(monkeypatch):
    started = []

    class _Thread:
        def __init__(self, target, args, daemon, name=None):
            started.append((target, args, daemon))

        def start(self):
            started.append("start")

    monkeypatch.setattr(compose.threading, "Thread", _Thread)
    panel = _Panel(conversation=GROUP)
    panel._group_participants_cache = []
    panel._fetch_group_participants = "fetch"
    _Window(panel=panel)._virtual_buffer_compose("send_message")
    assert started == [("fetch", (GROUP["remoteJid"],), True), "start"]


def test_a_picked_mention_is_sent_as_a_real_mention():
    panel = _Panel(conversation=GROUP)
    panel._group_participants_cache = PEOPLE
    mw = _Window(panel=panel, dialog={
        "text": "hi @Ana", "picked": (["5511@s.whatsapp.net"], {"5511@s.whatsapp.net": "Ana"})})
    mw._virtual_buffer_compose("send_message")
    assert panel.payloads == [
        ("hi @Ana!", ["5511@s.whatsapp.net"], {"5511@s.whatsapp.net": "Ana"})]
    assert panel.sent_as == ("hi @5511!", ["5511@s.whatsapp.net"])


def test_a_message_without_mentions_goes_out_as_plain_text():
    mw = _Window()
    mw._virtual_buffer_compose("send_message")
    assert mw.conversations_panel.sent_as == ("hello!", None)


class _List:
    def __init__(self):
        self.items, self.selection = [], -1

    def Freeze(self): pass
    def Thaw(self): pass

    def Clear(self):
        self.items = []

    def Append(self, label):
        self.items.append(label)

    def SetSelection(self, index):
        self.selection = index

    def GetSelection(self):
        return self.selection

    def GetCount(self):
        return len(self.items)


class _MField(_Field):
    def ChangeValue(self, text):
        self.text = text

    def SetInsertionPoint(self, caret):
        self.caret = caret


def _mention_dialog(text, caret=None, participants=PEOPLE):
    said = []
    shown = []
    dialog = types.SimpleNamespace(
        field=_MField(text, len(text) if caret is None else caret),
        _t=lambda key: f"<{key}>",
        _mentions=types.SimpleNamespace(
            participants=lambda: participants, normalize=lambda j: j,
            speak=said.append),
        _mention_list=_List(), _pending=[], _names={}, _everyone=set(),
        _suggestions=[], _mention_start=-1, _mention_query="",
        _shown=shown, said=said,
    )
    dialog._index = QuickComposerDialog._index.__get__(object())
    dialog._mention_shown = lambda: bool(shown and shown[-1])
    dialog._show_suggestions = lambda show: shown.append(show)
    dialog._hide_suggestions = lambda: shown.append(False)
    dialog._all_keyword = lambda: "all"
    return dialog


def test_typing_an_at_lists_the_participants_and_says_so():
    dialog = _mention_dialog("hi @")
    QuickComposerDialog._update_suggestions(dialog)
    assert dialog._mention_list.items == [
        "<mention_all_label>", "@Ana", "@Bia"]
    assert dialog.said == ["<mention_suggestions_available>"]


def test_the_list_filters_by_what_follows_the_at():
    dialog = _mention_dialog("hi @bi")
    QuickComposerDialog._update_suggestions(dialog)
    assert dialog._mention_list.items == ["@Bia"]


def test_no_at_word_hides_the_list():
    dialog = _mention_dialog("hi there")
    QuickComposerDialog._update_suggestions(dialog)
    assert dialog._shown == [False]


def test_picking_a_participant_inserts_it_and_remembers_the_jid():
    dialog = _mention_dialog("hi @a")
    QuickComposerDialog._update_suggestions(dialog)
    dialog._mention_list.SetSelection(1)
    dialog.field.SetFocus = lambda: None
    QuickComposerDialog._pick(dialog)
    assert dialog.field.text == "hi @Ana "
    assert dialog._pending == ["5511@s.whatsapp.net"]
    assert dialog._names == {"5511@s.whatsapp.net": "Ana"}


def test_picking_all_mentions_every_participant():
    dialog = _mention_dialog("@")
    QuickComposerDialog._update_suggestions(dialog)
    dialog._mention_list.SetSelection(0)
    dialog.field.SetFocus = lambda: None
    QuickComposerDialog._pick(dialog)
    assert dialog.field.text == "@all "
    assert dialog._pending == [jid for _, jid in PEOPLE]
    assert dialog._everyone == {jid for _, jid in PEOPLE}


def test_a_mention_deleted_by_hand_is_not_sent():
    dialog = _mention_dialog("hi")
    dialog._pending = ["5511@s.whatsapp.net"]
    dialog._names = {"5511@s.whatsapp.net": "Ana"}
    assert QuickComposerDialog.mentions(dialog) == ([], {})
