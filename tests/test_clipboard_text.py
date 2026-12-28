"""ui/clipboard_text.py: text on the clipboard, always closed again."""

from types import SimpleNamespace

import pytest

from ui import clipboard_text


class Clipboard:
    def __init__(self, opens=True, takes=True, fails=False):
        self.opens, self.takes, self.fails = opens, takes, fails
        self.calls, self.text = [], None

    def Open(self):
        self.calls.append("open")
        return self.opens

    def SetData(self, data):
        self.calls.append("set")
        if self.fails:
            raise RuntimeError("clipboard")
        self.text = data.GetText()
        return self.takes

    def Flush(self):
        self.calls.append("flush")

    def Close(self):
        self.calls.append("close")


def _use(monkeypatch, **kw):
    board = Clipboard(**kw)
    monkeypatch.setattr(clipboard_text.wx, "TheClipboard", board)
    return board


def test_the_text_is_copied_kept_after_exit_and_the_clipboard_closed(monkeypatch):
    board = _use(monkeypatch)
    assert clipboard_text.copy_text("olá") is True
    assert board.text == "olá" and board.calls == ["open", "set", "flush", "close"]


def test_a_clipboard_held_by_another_program(monkeypatch):
    board = _use(monkeypatch, opens=False)
    assert clipboard_text.copy_text("a") is False
    assert board.calls == ["open"]


def test_refused_text_is_not_a_copy(monkeypatch):
    _use(monkeypatch, takes=False)
    assert clipboard_text.copy_text("a") is False


def test_a_failure_still_closes_it(monkeypatch):
    board = _use(monkeypatch, fails=True)
    with pytest.raises(RuntimeError):
        clipboard_text.copy_text("a")
    assert board.calls[-1] == "close"


def _spoken(monkeypatch, module, owner_call, accepted):
    """What a copy announces when the clipboard takes the text or refuses it."""
    asked, said = [], []
    monkeypatch.setattr(module, "copy_text", lambda text: asked.append(text) or accepted)
    window = SimpleNamespace(i18n=SimpleNamespace(t=lambda key: key),
                             output=lambda text, **kw: said.append(text))
    owner_call(window, said)
    assert asked == ["text"]
    return said


@pytest.mark.parametrize("accepted", [True, False])
def test_every_copy_says_copied_only_when_it_was(monkeypatch, accepted):
    from ui.conversation_panel import business_buttons, contact_messages
    from ui.conversation_panel import translation_actions
    from ui.dialogs import ai_result_window, channels, group_invitation_dialog

    def business(window, said):
        business_buttons.BusinessButtonsMixin._copy_business_text(
            SimpleNamespace(main_window=window), "text")

    def contact(window, said):
        contact_messages.ContactMessagesMixin._on_contact_copy_number(
            SimpleNamespace(main_window=window, _pick_contact_number=lambda msg: "text"), {})

    def channel(window, said):
        channels.ChannelsPanel._on_copy(SimpleNamespace(
            _i18n=window.i18n, _announce=said.append,
            _selected=lambda: SimpleNamespace(link="text")))

    def invitation(window, said):
        group_invitation_dialog.GroupInvitationDialog._on_copy(SimpleNamespace(
            _link="text", _i18n=window.i18n,
            _mw=SimpleNamespace(speak_output=window)), None)

    def translation(window, said):
        translation_actions.TranslationActionsMixin._copy_translation(
            SimpleNamespace(main_window=window), "text")

    def ai_answer(window, said):
        ai_result_window.AIResultWindowMixin._copy(
            SimpleNamespace(_latest="text", main_window=window, _speak=said.append), None)

    for module, call, copied in ((business_buttons, business, "business_button_copied"),
                                 (contact_messages, contact, "contact_number_copied"),
                                 (channels, channel, "channels_link_copied"),
                                 (group_invitation_dialog, invitation, "group_invitation_copied"),
                                 (translation_actions, translation, "msg_copied"),
                                 (ai_result_window, ai_answer, None)):   # the AI windows say only a failure
        said = _spoken(monkeypatch, module, call, accepted)
        assert said == ([copied] if copied else []) if accepted else ["msg_copy_error"]
