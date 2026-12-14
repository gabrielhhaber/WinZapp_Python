"""The virtual buffer's Open link key, background announcements and speech mode.

core/virtual_buffer_speech.py is called directly; the mixins run on plain
stubs (the link list's factory returns a recorder), so no window is created,
no key registered and nothing touches the real foreground.
"""

import time
import types

import pytest
import wx

import main_window.virtual_buffer_compose as compose
import main_window.virtual_buffer_links as links_module
from core import virtual_buffer_speech as vbs
from core.notification_manager import NotificationManager, SILENT_SOUND_EVENT
from main_window.backfill import BackfillMixin
from main_window.virtual_buffer import VirtualBufferMixin
from main_window.virtual_buffer_accounts import VirtualBufferAccountsMixin
from main_window.virtual_buffer_compose import VirtualBufferComposeMixin
from main_window.virtual_buffer_links import VirtualBufferLinksMixin
from main_window.virtual_buffer_speech import VirtualBufferSpeechMixin
from tests.test_archived_chat_sound_tts import _StubMainWindow

GROUP = "120363000000000001@g.us"
PERSON = "5511911112222@s.whatsapp.net"


# ── the speech mode ──────────────────────────────────────────────────────────

def test_the_saved_mode_and_an_unknown_one():
    assert vbs.speech_mode({}) == vbs.ALL
    assert vbs.speech_mode({vbs.SETTING_KEY: "muted"}) == vbs.MUTED
    assert vbs.speech_mode({vbs.SETTING_KEY: "loud"}) == vbs.ALL
    assert vbs.speech_mode(None) == vbs.ALL


def test_cycling_wraps_round():
    assert vbs.next_speech_mode(vbs.ALL) == vbs.IMPORTANT
    assert vbs.next_speech_mode(vbs.IMPORTANT) == vbs.MUTED
    assert vbs.next_speech_mode(vbs.MUTED) == vbs.ALL
    assert vbs.next_speech_mode("loud") == vbs.IMPORTANT


def _never():
    raise AssertionError("asked only for a group's message in the important mode")


@pytest.mark.parametrize("mode, is_group, mentioned, allowed", [
    (vbs.ALL, True, _never, True),
    (vbs.ALL, False, _never, True),
    (vbs.IMPORTANT, False, _never, True),
    (vbs.IMPORTANT, True, lambda: True, True),
    (vbs.IMPORTANT, True, lambda: False, False),
    (vbs.MUTED, False, _never, False),
    (vbs.MUTED, True, _never, False),
])
def test_mode_allows(mode, is_group, mentioned, allowed):
    assert vbs.mode_allows(mode, is_group, mentioned) is allowed


def test_every_mode_has_a_name():
    assert set(vbs.MODE_NAME_KEYS) == set(vbs.SPEECH_MODES)


# ── fakes shared by the mixin tests ──────────────────────────────────────────

class _I18n:
    def t(self, key):
        return f"<{key}>"


class _Speech:
    def __init__(self):
        self.said = []

    def output(self, text, **options):
        self.said.append((text, options))


# ── Open link ────────────────────────────────────────────────────────────────

class _Panel:
    def __init__(self, messages=({"key": {"id": "A"}},), links=(), conversation=True):
        self._sorted_messages = list(messages)
        self._links = list(links)
        self.conversation = {"remoteJid": PERSON} if conversation else None
        self.activated = []
        self.calls = []

    def _no_conversation_open_announced(self):
        if self.conversation is None:
            self.calls.append("no_chat_open")
            return True
        return False

    def _message_own_links(self, msg):
        return list(self._links)

    def _activate_link(self, url):
        self.activated.append(url)


class _Chooser:
    def __init__(self, links, before_cancel, answer=wx.ID_OK, pick=1, on_show=None,
                 on_close=None):
        self.links, self.answer, self.pick, self.on_show = links, answer, pick, on_show
        self.before_cancel, self.on_close = before_cancel, on_close
        self.destroyed = False

    def ShowModal(self):
        if self.on_show:
            self.on_show(self)
        # Escape: the real list runs it before EndModal.
        if self.answer == wx.ID_CANCEL:
            self.before_cancel()
        if self.on_close:
            self.on_close(self)
        return self.answer

    def url(self):
        return self.links[self.pick]

    def Destroy(self):
        self.destroyed = True


class _LinkWindow(VirtualBufferLinksMixin, VirtualBufferComposeMixin):
    _virtual_buffer_speak = VirtualBufferMixin._virtual_buffer_speak

    def __init__(self, panel=None, row=0, chooser=None):
        self.conversations_panel = panel or _Panel()
        self.i18n = _I18n()
        self.speak_output = _Speech()
        self._row = row
        self._chooser_kwargs = chooser or {}
        self.choosers = []
        self.restored = 0

    def restore_window(self):
        self.restored += 1

    def _link_chooser_factory(self, links, i18n, before_cancel):
        chooser = _Chooser(links, before_cancel, **self._chooser_kwargs)
        self.choosers.append(chooser)
        return chooser

    def _virtual_buffer_cursor(self, buffer_id):
        assert buffer_id == "messages"
        return [], self._row

    def said(self):
        return [text for text, _ in self.speak_output.said]


@pytest.fixture(autouse=True)
def _no_desktop(monkeypatch):
    """Nothing here may touch the real foreground or start a timer."""
    focus = []
    monkeypatch.setattr(compose, "foreground_window", lambda: 4242)
    monkeypatch.setattr(compose, "force_foreground", lambda hwnd: focus.append(hwnd))
    monkeypatch.setattr(links_module, "force_foreground", lambda hwnd: focus.append(hwnd))
    monkeypatch.setattr(compose, "bring_modal_to_front",
                        lambda window, topmost=False: focus.append(window))
    monkeypatch.setattr(compose.wx, "CallAfter", lambda func, *a, **kw: None)
    monkeypatch.setattr(compose.wx, "CallLater", lambda delay, func, *a, **kw: None)
    return focus


def test_no_links_is_said():
    mw = _LinkWindow()
    mw._virtual_buffer_open_link()
    assert mw.said() == ["<virtual_buffer_no_links>"]
    assert mw.choosers == []


def test_one_link_opens_at_once(_no_desktop):
    mw = _LinkWindow(panel=_Panel(links=["https://a.example"]))
    mw._virtual_buffer_open_link()
    assert mw.said() == ["<virtual_buffer_opening_link>"]
    assert mw.conversations_panel.activated == ["https://a.example"]
    assert mw.choosers == []
    assert _no_desktop == []


@pytest.mark.parametrize("url, restored", [
    ("https://a.example", 0),
    ("https://chat.whatsapp.com/AbCdEfGhIjKlMnOpQrStUv", 1),
    ("https://call.whatsapp.com/voice/AbCdEfGhIjKlMnOpQrStUv", 1),
])
def test_a_link_answered_in_winzapp_brings_the_window_forward(_no_desktop, url, restored):
    # The join and call dialogs belong to the main window; a hidden one
    # would open them behind the program in use. The browser needs nothing.
    mw = _LinkWindow(panel=_Panel(links=[url]))
    mw._virtual_buffer_open_link()
    assert mw.restored == restored
    assert mw.conversations_panel.activated == [url]


def test_several_links_open_the_chosen_one(_no_desktop):
    links = ["https://a.example", "https://chat.whatsapp.com/abc"]
    mw = _LinkWindow(panel=_Panel(links=links))
    mw._virtual_buffer_open_link()
    assert mw.choosers[0].links == links
    assert mw.choosers[0].destroyed
    # Opened as in the window: the panel decides invite, call link or browser.
    assert mw.conversations_panel.activated == ["https://chat.whatsapp.com/abc"]
    assert mw.said() == ["<virtual_buffer_opening_link>"]
    assert 4242 not in _no_desktop  # the opened link keeps the focus it takes
    assert mw._virtual_buffer_dialog is None


def test_escape_opens_nothing_and_gives_the_focus_back(_no_desktop):
    mw = _LinkWindow(panel=_Panel(links=["https://a.example", "https://b.example"]),
                     chooser={"answer": wx.ID_CANCEL})
    mw._virtual_buffer_open_link()
    assert mw.conversations_panel.activated == []
    assert mw.said() == []
    assert mw.choosers[0].destroyed
    assert _no_desktop[-1] == 4242


def test_escape_gives_the_focus_back_while_the_list_is_still_in_front(_no_desktop):
    # Hidden as the active window, it would hand the activation to WinZapp.
    seen = []
    mw = _LinkWindow(panel=_Panel(links=["https://a.example", "https://b.example"]),
                     chooser={"answer": wx.ID_CANCEL,
                              "on_close": lambda c: seen.append(list(_no_desktop))})
    mw._virtual_buffer_open_link()
    assert seen[0][-1] == 4242


def test_the_list_runs_its_give_back_on_escape():
    from ui.dialogs.link_chooser import LinkChooserDialog
    calls = []
    stub = types.SimpleNamespace(_before_cancel=lambda: calls.append("back"),
                                 EndModal=lambda answer: calls.append(answer))
    LinkChooserDialog._on_cancel(stub, None)
    assert calls == ["back", wx.ID_CANCEL]


def test_a_second_press_brings_the_open_list_forward(_no_desktop):
    mw = _LinkWindow(panel=_Panel(links=["https://a.example", "https://b.example"]))

    def press_again(chooser):
        mw._virtual_buffer_open_link()
        assert len(mw.choosers) == 1
        assert _no_desktop[-1] is chooser

    mw._chooser_kwargs = {"on_show": press_again}
    mw._virtual_buffer_open_link()
    assert len(mw.choosers) == 1


def test_no_chat_open_and_no_message():
    mw = _LinkWindow(panel=_Panel(conversation=False))
    mw._virtual_buffer_open_link()
    assert mw.conversations_panel.calls == ["no_chat_open"]
    assert mw.said() == []

    # An empty chat has no links either (not the Reply key's "no message").
    mw = _LinkWindow(panel=_Panel(messages=[]), row=None)
    mw._virtual_buffer_open_link()
    assert mw.said() == ["<virtual_buffer_no_links>"]


# ── the keys reach their handlers ────────────────────────────────────────────

class _Dispatch(VirtualBufferMixin, VirtualBufferAccountsMixin):
    def __init__(self):
        self.settings = {"accessibility": {"virtual_buffer_enabled": True}}
        self.calls = []

    def _virtual_buffer_open_link(self):
        self.calls.append("open_link")

    def _virtual_buffer_cycle_speech_mode(self):
        self.calls.append("cycle_speech_mode")


def test_the_new_keys_are_dispatched():
    mw = _Dispatch()
    mw._on_virtual_buffer_key("open_link")
    mw._on_virtual_buffer_key("cycle_speech_mode")
    assert mw.calls == ["open_link", "cycle_speech_mode"]


# ── Cycle speech mode ────────────────────────────────────────────────────────

class _ModeWindow(VirtualBufferSpeechMixin):
    _virtual_buffer_speak = VirtualBufferMixin._virtual_buffer_speak

    def __init__(self, mode=None):
        self.settings = {"accessibility": {}}
        if mode:
            self.settings["accessibility"][vbs.SETTING_KEY] = mode
        self.i18n = _I18n()
        self.speak_output = _Speech()
        self.saves = 0

    def _schedule_save_settings(self, delay=2.0):
        self.save_settings()  # written later, same outcome

    def save_settings(self):
        self.saves += 1


def test_cycling_saves_and_says_the_new_mode():
    mw = _ModeWindow()
    mw._virtual_buffer_cycle_speech_mode()
    assert mw.settings["accessibility"][vbs.SETTING_KEY] == vbs.IMPORTANT
    assert mw.saves == 1
    mw._virtual_buffer_cycle_speech_mode()
    assert [t for t, _ in mw.speak_output.said] == [
        "<virtual_buffer_speech_important>", "<virtual_buffer_speech_muted>"]


def test_muted_never_silences_the_keys_own_answer():
    mw = _ModeWindow(mode=vbs.IMPORTANT)
    mw._virtual_buffer_cycle_speech_mode()
    text, options = mw.speak_output.said[-1]
    assert text == "<virtual_buffer_speech_muted>"
    assert options.get("even_in_background") is True


# ── background announcements, through on_new_message ────────────────────────

class _ToastRecorder:
    def __init__(self):
        self.sent = []
        self.sound_only = []

    def send(self, title, body, remote_jid, msg_key=None, *, sound_event=None):
        self.sent.append((remote_jid, sound_event))

    def send_sound_only(self, remote_jid, *, sound_event=None):
        self.sound_only.append(remote_jid)


class _BufferWindow(VirtualBufferSpeechMixin, _StubMainWindow):
    """The real on_new_message with the window in the background."""

    _virtual_buffer_enabled = VirtualBufferMixin._virtual_buffer_enabled
    _chat_jids_equivalent = BackfillMixin._chat_jids_equivalent
    _jid_address_forms = BackfillMixin._jid_address_forms

    def __init__(self, *, buffer=True, mode=None, toasts=False, open_jid="", **kwargs):
        super().__init__(window_active=False, open_jid=open_jid, **kwargs)
        self.settings["accessibility"] = {
            "virtual_buffer_enabled": buffer,
            "virtual_buffer_show_toasts": toasts,
        }
        if mode:
            self.settings["accessibility"][vbs.SETTING_KEY] = mode
        self.speak_output = _Speech()
        self.notification_manager = _ToastRecorder()
        self.mentioned = False

    def _is_reply_or_mention_of_me(self, msg, remote_jid):
        return self.mentioned

    def _resolve_group_name_async(self, *a, **k):
        pass

    def _group_name_from_chat_dict(self, chat):
        return "Grupo"

    def _get_contact_tolerant(self, jid):
        return None

    def heard(self):
        return [text for text, _ in self.speak_output.said]


def _msg(jid, text="Oi", msg_id="M1"):
    key = {"remoteJid": jid, "id": msg_id, "fromMe": False}
    if jid.endswith("@g.us"):
        key["participant"] = PERSON
    return {"key": key, "messageType": "conversation",
            "message": {"conversation": text}, "pushName": "Ana",
            "messageTimestamp": int(time.time())}


def test_buffer_off_leaves_the_toast_as_ever():
    mw = _BufferWindow(buffer=False)
    mw.on_new_message(_msg(PERSON))
    assert mw.heard() == []
    assert mw.notification_manager.sent == [(PERSON, None)]


def test_another_chat_is_spoken_with_its_sound_and_no_toast():
    mw = _BufferWindow()
    mw.on_new_message(_msg(PERSON, "Bom dia"))
    assert mw.heard() == ["Nova mensagem de Ana: Bom dia"]
    assert mw.message_foreground_sound.play_count == 1
    assert mw.message_current_sound.play_count == 0
    assert mw.notification_manager.sent == []
    # Queued behind a key's answer, never cutting it off; heard from the background.
    assert mw.speak_output.said[0][1] == {"interrupt": False, "even_in_background": True}


def test_the_open_chat_gets_its_own_sound_and_wording():
    mw = _BufferWindow(open_jid=PERSON)
    mw.on_new_message(_msg(PERSON, "Bom dia"))
    assert mw.message_current_sound.play_count == 1
    assert mw.message_foreground_sound.play_count == 0
    assert len(mw.heard()) == 1 and "Bom dia" in mw.heard()[0]
    assert not mw.heard()[0].startswith("Nova mensagem")


def test_the_chat_the_chat_keys_chose_sounds_as_the_open_one():
    # Not opened yet (that waits for a key on its messages): never heard.
    mw = _BufferWindow(open_jid=GROUP)
    mw._virtual_buffer_chosen_chat = (PERSON, GROUP)
    mw.on_new_message(_msg(PERSON, "Bom dia"))
    assert mw.message_current_sound.play_count == 1
    assert mw.message_foreground_sound.play_count == 0
    assert not mw.heard()[0].startswith("Nova mensagem")
    assert mw.read_marked == []                     # read when it opens


def test_the_chosen_chat_is_matched_across_its_lid_and_phone():
    lid = "98765@lid"
    mw = _BufferWindow(open_jid=GROUP)
    mw._lid_to_phone[lid] = PERSON
    mw._phone_to_lid[PERSON] = lid
    mw._virtual_buffer_chosen_chat = (lid, GROUP)
    # The message merged the chat into its phone JID on the way in.
    assert mw._virtual_buffer_on_chat(PERSON, {"remoteJid": PERSON}, False)
    assert not mw._virtual_buffer_on_chat(GROUP, {"remoteJid": GROUP}, False)


def test_the_chat_left_open_behind_the_chosen_one_is_another_chat():
    mw = _BufferWindow(open_jid=GROUP)
    mw._virtual_buffer_chosen_chat = (PERSON, GROUP)
    mw.on_new_message(_msg(GROUP, "Oi"))
    assert mw.message_foreground_sound.play_count == 1
    assert mw.message_current_sound.play_count == 0
    assert mw.heard()[0].startswith("Nova mensagem")
    assert mw.read_marked == []                     # the user is not on it
    assert mw.chats[GROUP]["unreadCount"] == 1


def test_the_chat_left_open_counts_unread_with_the_window_visible_behind():
    # Visible behind another app: only the chat keys' choice makes it unread.
    mw = _BufferWindow(open_jid=GROUP)
    mw._window_hidden = False
    mw.IsShown = lambda: True
    mw.IsIconized = lambda: False
    mw._virtual_buffer_chosen_chat = (PERSON, GROUP)
    mw.on_new_message(_msg(GROUP, "Oi"))
    assert mw.chats[GROUP]["unreadCount"] == 1
    assert mw.read_marked == []


def test_the_chosen_chat_is_matched_across_its_brazilian_9th_digit():
    eight, nine = "551188887777@s.whatsapp.net", "5511988887777@s.whatsapp.net"
    mw = _BufferWindow(open_jid=GROUP)
    mw._virtual_buffer_chosen_chat = (eight, GROUP)
    assert mw._virtual_buffer_on_chat(nine, {"remoteJid": nine}, False)


def test_a_choice_never_counts_with_winzapp_in_front():
    # A recording or a ringing call kept it unopened: the open chat stays current.
    mw = _BufferWindow(open_jid=GROUP)
    mw._virtual_buffer_window_in_front = lambda: True
    mw._virtual_buffer_chosen_chat = (PERSON, GROUP)
    assert not mw._virtual_buffer_left_open()
    assert mw._virtual_buffer_on_chat(GROUP, {"remoteJid": GROUP}, False)


def test_a_choice_never_counts_with_the_buffer_off():
    mw = _BufferWindow(open_jid=GROUP, buffer=False)
    mw._virtual_buffer_chosen_chat = (PERSON, GROUP)
    assert not mw._virtual_buffer_left_open()


def test_a_choice_never_counts_once_the_keys_pass_to_another_account():
    mw = _BufferWindow(open_jid=GROUP)
    mw._virtual_buffer_holds_keys = lambda: False
    mw._virtual_buffer_chosen_chat = (PERSON, GROUP)
    assert not mw._virtual_buffer_left_open()
    assert not mw._virtual_buffer_on_chat(PERSON, {"remoteJid": PERSON}, False)


def test_a_chosen_chat_locked_since_keeps_its_privacy():
    mw = _BufferWindow(open_jid=GROUP, locked_jids=[PERSON])
    mw.app_name = "WinZapp"
    mw._virtual_buffer_chosen_chat = (PERSON, GROUP)
    mw.on_new_message(_msg(PERSON, "Segredo"))
    assert mw.message_current_sound.play_count == 0
    assert all("Segredo" not in text for text in mw.heard())


def test_a_choice_made_with_no_chat_open_counts():
    mw = _BufferWindow()
    mw._virtual_buffer_chosen_chat = (PERSON, None)
    mw.on_new_message(_msg(PERSON, "Bom dia"))
    assert mw.message_current_sound.play_count == 1


def test_a_choice_dropped_by_another_open_chat_leaves_the_open_one_current():
    mw = _BufferWindow(open_jid=GROUP)
    mw._virtual_buffer_chosen_chat = (PERSON, "someone-else@s.whatsapp.net")
    mw.on_new_message(_msg(PERSON, "Bom dia"))
    assert mw.message_foreground_sound.play_count == 1
    mw.on_new_message(_msg(GROUP, "Oi", msg_id="M2"))
    assert mw.message_current_sound.play_count == 1


def test_the_toast_box_adds_a_silent_toast():
    mw = _BufferWindow(toasts=True)
    mw.on_new_message(_msg(PERSON))
    assert len(mw.heard()) == 1
    assert mw.notification_manager.sent == [(PERSON, SILENT_SOUND_EVENT)]


def test_the_toast_box_shows_nothing_with_the_tray_icon_off():
    # The tray icon off switches toasts off everywhere; the box cannot undo it.
    mw = _BufferWindow(toasts=True)
    mw.settings.setdefault("general", {})["show_tray_icon"] = False
    mw.on_new_message(_msg(PERSON))
    assert len(mw.heard()) == 1
    assert mw.notification_manager.sent == []


def test_muted_mode_says_nothing_and_shows_nothing():
    mw = _BufferWindow(mode=vbs.MUTED, toasts=True)
    mw.on_new_message(_msg(PERSON))
    assert mw.heard() == []
    assert mw.message_foreground_sound.play_count == 0
    assert mw.notification_manager.sent == []


def test_the_important_mode_keeps_one_to_one_chats_and_mentions():
    mw = _BufferWindow(mode=vbs.IMPORTANT)
    mw.on_new_message(_msg(GROUP, msg_id="G1"))
    assert mw.heard() == []
    mw.mentioned = True
    mw.on_new_message(_msg(GROUP, msg_id="G2"))
    mw.on_new_message(_msg(PERSON, msg_id="P1"))
    assert len(mw.heard()) == 2


def test_a_chat_muted_in_whatsapp_stays_silent():
    mw = _BufferWindow(muted_jids=[PERSON])
    mw.on_new_message(_msg(PERSON))
    assert mw.heard() == []
    assert mw.message_foreground_sound.play_count == 0


def test_the_burst_limit_still_applies_and_counts_once():
    mw = _BufferWindow(toasts=True)
    for n in range(10):
        mw.on_new_message(_msg(PERSON, msg_id=f"B{n}"))
    # The default limit lets three through; a fourth would mean a second count.
    assert len(mw.heard()) == 3
    assert len(mw.notification_manager.sent) == 3


def test_do_not_disturb_silences_messages_but_not_the_keys(monkeypatch):
    import core.quiet_hours as quiet_hours
    monkeypatch.setattr(quiet_hours, "is_quiet_hours_active", lambda: True)
    mw = _BufferWindow(toasts=True)
    mw.on_new_message(_msg(PERSON, "Bom dia"))
    assert mw.heard() == []
    assert mw.message_foreground_sound.play_count == 0
    assert mw.notification_manager.sent == []
    assert mw.notification_manager.sound_only == []
    # A key's own answer is still spoken.
    keys = _ModeWindow()
    keys._virtual_buffer_cycle_speech_mode()
    assert keys.speak_output.said


@pytest.mark.parametrize("open_jid", ["", PERSON])
def test_name_only_content_drops_the_text(open_jid):
    mw = _BufferWindow(toasts=True, open_jid=open_jid)
    mw.settings["general"] = {"notification_content": "name"}
    mw.on_new_message(_msg(PERSON, "Bom dia"))
    assert mw.heard() == ["Nova mensagem de Ana"]
    # The silent toast follows the same setting on its own path.
    assert mw.notification_manager.sent == [(PERSON, SILENT_SOUND_EVENT)]


def test_sound_only_content_plays_the_sound_and_says_nothing():
    mw = _BufferWindow(toasts=True)
    mw.settings["general"] = {"notification_content": "sound"}
    mw.on_new_message(_msg(PERSON, "Bom dia"))
    assert mw.heard() == []
    assert mw.message_foreground_sound.play_count == 1
    assert mw.notification_manager.sent == []
    assert mw.notification_manager.sound_only == []

# ── the silent toast ─────────────────────────────────────────────────────────

class _Manager:
    _dispatch = NotificationManager._dispatch
    _play_sound = NotificationManager._play_sound

    def __init__(self):
        self._toaster = None
        self.i18n = _I18n()
        self.main_window = types.SimpleNamespace(
            chats={}, app_name="WinZapp", is_chat_locked=lambda jid: False,
            message_background_sound=types.SimpleNamespace(play=self._fail))
        self.announced = []

    def _fail(self):
        raise AssertionError("a silent toast plays no sound")

    def _announce_unshown(self, title, body):
        self.announced.append((title, body))


def test_a_silent_toast_with_no_banner_is_not_spoken_again(monkeypatch):
    monkeypatch.setattr(wx, "CallAfter", lambda fn, *a, **kw: fn(*a, **kw))
    mgr = _Manager()
    mgr._dispatch("Ana", "Oi", PERSON, sound_event=SILENT_SOUND_EVENT)
    assert mgr.announced == []
    mgr._dispatch("Ana", "Oi", PERSON)
    assert mgr.announced == [("Ana", "Oi")]


def test_the_silent_sound_event_plays_nothing():
    _Manager()._play_sound(PERSON, SILENT_SOUND_EVENT)
