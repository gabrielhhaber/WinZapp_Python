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
                 mentions=([], {}), on_show=None, on_close=None):
        self.label, self.answer, self._text = label, answer, text
        self._mentions = mentions
        self.on_show = on_show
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
        return self._mentions

    def Destroy(self):
        self.destroyed = True


class _Panel:
    _build_mention_payload = ConversationsPanel._build_mention_payload

    def __init__(self, conversation=CHAT, messages=()):
        self.conversation = conversation
        self._sorted_messages = list(messages)
        self._group_participants_cache = []
        self._pending_mentions = []
        self._pending_mention_display_names = {}
        self.main_window = types.SimpleNamespace(
            _normalize_jid=lambda j: j,
            _lid_to_phone={},
            _canonical_mention_jids=lambda jids: list(jids),
        )
        self.queued = []
        self.queued_full = []
        self.calls = []
        self.refuse = False
        self._is_recording = False
        self._recording_paused = False
        self.fetched_groups = []

    def _fetch_group_participants(self, jid):
        self.fetched_groups.append(jid)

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

    def _queue_text_message(self, text, jid, *, quoted=None, **kwargs):
        self.queued.append((text, jid, quoted))
        self.queued_full.append((text, jid, {"quoted": quoted, **kwargs}))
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

    def output(self, text, interrupt=False):
        self.speak_output.output(text, interrupt=interrupt)

    def _quick_composer_factory(self, label, i18n, before_close, spelling, mentions=None):
        assert spelling == "spelling"
        self.last_mentions_source = mentions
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


# ── Spelling in the composer ────────────────────────────────────────────────

from ui.dialogs.quick_composer import MentionSource, QuickComposerDialog  # noqa: E402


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
        self.focused = 0

    def GetValue(self):
        return self.text

    def ChangeValue(self, value):
        self.text = value

    def GetInsertionPoint(self):
        return self.caret

    def SetInsertionPoint(self, pos):
        self.caret = pos

    def SetSelection(self, start, end):
        self.selection = (start, end)

    def WriteText(self, text):
        self.written.append((self.selection, text))

    def SetFocus(self):
        self.focused += 1


class _Event:
    def __init__(self, key=None, at=wx.DefaultPosition, unicode_key=wx.WXK_NONE):
        self.key, self.at, self.unicode_key = key, at, unicode_key
        self.skipped = False

    def GetPosition(self):
        return self.at  # the Applications key carries none

    def GetKeyCode(self):
        return self.key

    def GetUnicodeKey(self):
        return self.unicode_key

    def GetModifiers(self):
        return 0

    def Skip(self, skip=True):
        self.skipped = bool(skip)


class _MentionList:
    def __init__(self):
        self.items = []
        self.selection = -1
        self.focused = 0
        self.frozen = 0

    def Freeze(self):
        self.frozen += 1

    def Thaw(self):
        self.frozen -= 1

    def Clear(self):
        self.items.clear()
        self.selection = -1

    def Append(self, label):
        self.items.append(label)

    def GetCount(self):
        return len(self.items)

    def SetSelection(self, index):
        self.selection = index

    def GetSelection(self):
        return self.selection

    def SetFocus(self):
        self.focused += 1


class _MentionPanel:
    def __init__(self):
        self.shown = False
        self.layouts = 0

    def IsShown(self):
        return self.shown

    def Show(self):
        self.shown = True

    def Hide(self):
        self.shown = False

    def Layout(self):
        self.layouts += 1


def _composer(enabled=True, suggestions=None, text="helo"):
    return types.SimpleNamespace(
        field=_Field(text), _checker=_Checker(suggestions), _spelling_on=lambda: enabled,
        _index=QuickComposerDialog._index.__get__(object()),
    )


def _mention_composer(text="hi @", caret=4, participants=None, checker=None):
    spoken = []
    cache = list(participants if participants is not None else [
        ("Ana", "111@lid"),
        ("Bruno", "222@lid"),
    ])
    fetched = []
    subscribed = []
    source = MentionSource(
        participants=lambda: cache,
        fetch_if_empty=lambda: fetched.append(True),
        normalize_jid=lambda j: j,
        speak=lambda msg, interrupt=False: spoken.append((msg, interrupt)),
        main_window=None,
        subscribe=lambda cb: subscribed.append(cb),
    )
    strings = {
        "mention_all_keyword": "all",
        "mention_all_label": "@all — Mention everyone",
        "mention_suggestions_available": "Mention suggestions available",
        "mention_no_suggestions": "No mention suggestions",
    }

    class _DialogStub:
        _index = QuickComposerDialog._index
        _mention_panel_shown = QuickComposerDialog._mention_panel_shown
        _focus_is_list = QuickComposerDialog._focus_is_list
        _get_mention_query = QuickComposerDialog._get_mention_query
        _check_mentions = QuickComposerDialog._check_mentions
        _refresh_mention_suggestions = QuickComposerDialog._refresh_mention_suggestions
        _update_mention_suggestions = QuickComposerDialog._update_mention_suggestions
        _hide_mention_suggestions = QuickComposerDialog._hide_mention_suggestions
        _insert_selected_mention = QuickComposerDialog._insert_selected_mention
        _insert_mention = QuickComposerDialog._insert_mention
        _on_text = QuickComposerDialog._on_text
        _on_key = QuickComposerDialog._on_key
        _on_char_hook = QuickComposerDialog._on_char_hook
        _on_mention_list_key_down = QuickComposerDialog._on_mention_list_key_down
        _on_mention_list_char = QuickComposerDialog._on_mention_list_char
        _on_mention_list_after_char = QuickComposerDialog._on_mention_list_after_char
        _close = QuickComposerDialog._close
        text = QuickComposerDialog.text
        mentions = QuickComposerDialog.mentions

        def __init__(self):
            self.field = _Field(text, caret)
            self._checker = checker
            self._spelling_on = lambda: checker is not None
            self._mentions = source
            self._main_window = None
            self._t = lambda key: strings[key]
            self._mention_panel = _MentionPanel()
            self._mention_list = _MentionList()
            self._mention_suggestions = []
            self._mention_active = False
            self._mention_start_pos = -1
            self._mention_query = ""
            self._pending_mentions = []
            self._pending_mention_display_names = {}
            self._all_mentioned_jids = set()
            self._before_close = None
            self.layouts = 0
            self.fits = 0
            self.ended = None

        def Layout(self):
            self.layouts += 1

        def Fit(self):
            self.fits += 1

        def EndModal(self, answer):
            self.ended = answer

    stub = _DialogStub()
    return stub, spoken, fetched, cache, subscribed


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


# ── @mentions in the quick composer ──────────────────────────────────────────

def test_mentions_source_is_only_built_for_groups_and_fetches_once(monkeypatch):
    import threading
    started = []

    class _FakeThread:
        def __init__(self, target=None, args=(), daemon=False):
            started.append((target, args, daemon))

        def start(self):
            started.append("started")

    monkeypatch.setattr(threading, "Thread", _FakeThread)
    mw = _Window(panel=_Panel(conversation={"remoteJid": "1@s.whatsapp.net"}))
    assert mw._quick_composer_mentions(mw.conversations_panel.conversation) is None

    group_panel = _Panel(conversation={"remoteJid": "g1@g.us"})
    mw = _Window(panel=group_panel)
    src = mw._quick_composer_mentions(group_panel.conversation)
    assert src is not None
    src.fetch_if_empty()
    src.fetch_if_empty()
    assert started == [(group_panel._fetch_group_participants, ("g1@g.us",), True), "started"]
    cb = lambda: None
    src.subscribe(cb)
    assert group_panel._on_group_participants_updated is cb
    src.subscribe(None)
    assert group_panel._on_group_participants_updated is None


def test_virtual_buffer_send_text_with_mentions_resolves_payload_and_keeps_quote():
    panel = _Panel(conversation={"remoteJid": "g1@g.us"})
    panel.main_window._lid_to_phone = {"111@lid": "5511111111111@s.whatsapp.net"}
    panel.main_window._canonical_mention_jids = lambda jids: [
        panel.main_window._lid_to_phone.get(j, j) for j in jids
    ]
    quoted = {"key": {"id": "Q1"}}
    mw = _Window(
        panel=panel,
        dialog={
            "text": "hi @Ana",
            "mentions": (["111@lid"], {"111@lid": "Ana"}),
        },
        cursor_row=0,
    )
    panel._sorted_messages = [quoted]
    mw._virtual_buffer_compose("reply")
    assert len(panel.queued_full) == 1
    text, jid, kwargs = panel.queued_full[0]
    assert text == "hi @Ana!"
    assert jid == "g1@g.us"
    assert kwargs["api_text"] == "hi @5511111111111!"
    assert kwargs["mentioned"] == ["5511111111111@s.whatsapp.net"]
    assert kwargs["quoted"] is quoted
    assert kwargs["draft_mentions"] == ["111@lid"]
    assert kwargs["draft_mention_names"] == {"111@lid": "Ana"}
    assert panel._pending_mentions == []
    assert panel._on_group_participants_updated is None


def test_quick_composer_typing_at_populates_and_filters_suggestions():
    stub, spoken, _, _, _ = _mention_composer(text="hi @", caret=4)
    event = _Event()
    stub._on_text(event)
    assert event.skipped
    assert stub._mention_panel.IsShown()
    assert stub._mention_list.frozen == 0
    assert stub._mention_list.items == ["@all — Mention everyone", "@Ana", "@Bruno"]
    assert stub._mention_list.GetSelection() == 0
    assert spoken == [("Mention suggestions available", False)]

    # Narrowing to 0 matches hides the panel and announces no suggestions.
    stub.field.ChangeValue("hi @zzz")
    stub.field.SetInsertionPoint(7)
    stub._on_text(_Event())
    assert not stub._mention_panel.IsShown()
    assert spoken[-1] == ("No mention suggestions", True)


def test_quick_composer_down_enters_list_and_enter_inserts_without_sending(monkeypatch):
    checker = _Checker()
    stub, _, _, _, _ = _mention_composer(text="hi @a", caret=5, checker=checker)
    stub._on_text(_Event())
    assert stub._mention_list.items == ["@all — Mention everyone", "@Ana"]

    # Down moves focus into the list without running spelling caret cue.
    down = _Event(wx.WXK_DOWN)
    stub._on_key(down)
    assert not down.skipped
    assert stub._mention_list.focused == 1
    assert stub._mention_list.GetSelection() == 0

    # Select @Ana (index 1).
    stub._mention_list.SetSelection(1)

    # Enter while list has focus inserts @Ana and consumes the hook event.
    monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: stub._mention_list))
    enter = _Event(wx.WXK_RETURN)
    stub._on_char_hook(enter)
    assert not enter.skipped
    assert stub.field.GetValue() == "hi @Ana "
    assert stub.field.GetInsertionPoint() == len("hi @Ana ")
    assert not stub._mention_panel.IsShown()
    assert stub.field.focused >= 1
    assert ("reset", "hi @Ana ") in checker.calls
    assert stub.mentions() == (["111@lid"], {"111@lid": "Ana"})


def test_quick_composer_enter_in_field_passes_to_send_even_if_suggestions_open(monkeypatch):
    stub, _, _, _, _ = _mention_composer(text="hi @", caret=4)
    stub._on_text(_Event())
    monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: stub.field))
    enter = _Event(wx.WXK_RETURN)
    stub._on_char_hook(enter)
    assert enter.skipped


def test_quick_composer_escape_closes_suggestions_first_not_dialog(monkeypatch):
    stub, _, _, _, subscribed = _mention_composer(text="hi @", caret=4)
    stub._on_text(_Event())
    monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: stub._mention_list))
    esc = _Event(wx.WXK_ESCAPE)
    stub._on_char_hook(esc)
    assert not esc.skipped
    assert not stub._mention_panel.IsShown()
    assert stub.field.focused >= 1
    assert stub.ended is None

    # Second Escape skips to dialog's Esc handling.
    esc2 = _Event(wx.WXK_ESCAPE)
    stub._on_char_hook(esc2)
    assert esc2.skipped

    stub._close(wx.ID_CANCEL)
    assert subscribed[-1] is None


def test_quick_composer_typing_and_backspace_in_list_updates_field_and_handles_surrogates(monkeypatch):
    stub, spoken, _, _, _ = _mention_composer(text="hi @", caret=4)
    stub._on_text(_Event())
    later = []
    monkeypatch.setattr(wx, "CallAfter", lambda fn, *a: later.append((fn, a)))

    # Typing an emoji as a UTF-16 surrogate pair in the list inserts one character.
    stub._on_mention_list_char(_Event(unicode_key=0xD83D))
    assert later == []
    stub._on_mention_list_char(_Event(unicode_key=0xDE00))
    assert stub.field.GetValue() == "hi @😀"
    assert len(later) == 1
    later.pop(0)[0]()

    # Backspace deletes the whole emoji (2 native units), returning to "hi @".
    stub._on_mention_list_key_down(_Event(wx.WXK_BACK))
    assert stub.field.GetValue() == "hi @"
    assert stub.field.GetInsertionPoint() == 4
    later.pop(0)[0]()
    assert stub._mention_list.items == ["@all — Mention everyone", "@Ana", "@Bruno"]

    # Another Backspace removes '@' -> closes suggestions and returns focus to field.
    stub._on_mention_list_key_down(_Event(wx.WXK_BACK))
    assert stub.field.GetValue() == "hi "
    focused_before = stub.field.focused
    later.pop(0)[0]()
    assert not stub._mention_panel.IsShown()
    assert stub.field.focused == focused_before + 1
    assert spoken[-1] == ("No mention suggestions", True)


def test_quick_composer_late_participants_and_text_deletion_pruning():
    stub, _, fetched, cache, _ = _mention_composer(text="hi @", caret=4, participants=[])
    stub._on_text(_Event())
    assert fetched == [True]
    assert stub._mention_list.items == ["@all — Mention everyone"]

    cache.append(("Carla", "333@lid"))
    stub._refresh_mention_suggestions()
    assert stub._mention_list.items == ["@all — Mention everyone", "@Carla"]

    stub._mention_list.SetSelection(1)
    stub._insert_selected_mention()
    assert stub.mentions() == (["333@lid"], {"333@lid": "Carla"})

    # Deleting @Carla from the field before send drops the stale mention.
    stub.field.ChangeValue("hi there")
    assert stub.mentions() == ([], {})


def test_quick_composer_late_participants_wake_zero_match_query():
    stub, _, fetched, cache, _ = _mention_composer(text="hi @ca", caret=6, participants=[])
    stub._on_text(_Event())
    assert fetched == [True]
    assert not stub._mention_panel.IsShown()

    cache.append(("Carla", "333@lid"))
    stub._refresh_mention_suggestions()
    assert stub._mention_panel.IsShown()
    assert stub._mention_list.items == ["@Carla"]


def test_quick_composer_hiding_focused_list_on_no_match_moves_focus_before_hide(monkeypatch):
    stub, spoken, _, _, _ = _mention_composer(text="hi @a", caret=5)
    stub._on_text(_Event())
    events = []
    orig_focus = stub.field.SetFocus
    orig_hide = stub._mention_panel.Hide
    stub.field.SetFocus = lambda: (events.append("focus"), orig_focus())[1]
    stub._mention_panel.Hide = lambda: (events.append("hide"), orig_hide())[1]

    monkeypatch.setattr(wx.Window, "FindFocus", staticmethod(lambda: stub._mention_list))
    monkeypatch.setattr(wx, "CallAfter", lambda fn, *a: fn(*a))
    stub._on_mention_list_char(_Event(unicode_key=ord("z")))
    assert events[:2] == ["focus", "hide"]
    assert not stub._mention_panel.IsShown()
    assert spoken[-1] == ("No mention suggestions", True)
