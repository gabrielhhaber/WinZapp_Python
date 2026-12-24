"""Issue #921: a newer toast hides the banner before it, and coming back to the
window removes the toast of the conversation that is already open."""

from types import SimpleNamespace

from core.notification_manager import hide_banners_with_tag
from main_window.window_lifecycle import clear_open_conversation_toast


class _Notifier:
    def __init__(self, fail_on=None):
        self.hidden = []
        self.fail_on = fail_on

    def hide(self, item):
        if item is self.fail_on:
            raise RuntimeError("gone already")
        self.hidden.append(item)


def test_only_banners_of_the_group_are_hidden():
    ours = SimpleNamespace(group="winzapp_msgs")
    other = SimpleNamespace(group="other")
    notifier = _Notifier()
    assert hide_banners_with_tag([ours, other], notifier, "winzapp_msgs") == 1
    assert notifier.hidden == [ours]


def test_a_failing_banner_does_not_stop_the_rest():
    a = SimpleNamespace(group="g")
    b = SimpleNamespace(group="g")
    notifier = _Notifier(fail_on=a)
    assert hide_banners_with_tag([a, b], notifier, "g") == 1
    assert notifier.hidden == [b]


def test_no_history_hides_nothing():
    assert hide_banners_with_tag(None, _Notifier(), "g") == 0


class _Manager:
    def __init__(self):
        self.cleared = []

    def clear_for_chat(self, jid, seq=0, force=False):
        self.cleared.append(jid)


def _window(conversation, manager):
    panel = SimpleNamespace(conversation=conversation)
    return SimpleNamespace(conversations_panel=panel, notification_manager=manager)


def test_activation_clears_the_toast_of_the_open_conversation():
    manager = _Manager()
    clear_open_conversation_toast(_window({"remoteJid": "a@s.whatsapp.net"}, manager))
    assert manager.cleared == ["a@s.whatsapp.net"]


def test_activation_without_an_open_conversation_clears_nothing():
    manager = _Manager()
    clear_open_conversation_toast(_window(None, manager))
    assert manager.cleared == []


def test_activation_without_a_notification_manager_is_harmless():
    clear_open_conversation_toast(SimpleNamespace(conversations_panel=None))
