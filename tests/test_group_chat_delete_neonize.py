"""Deleting a group chat on the desktop reaches the phone on Neonize (#1185).

WPPConnect's delete exits the group first, so there a group stays local-only.
On Neonize the delete is an app-state notice that only removes the chat."""
from types import SimpleNamespace as N

import pytest

from main_window import chat_actions
from main_window.chat_actions import ChatActionsMixin

GROUP = "120363@g.us"
PERSON = "5511@s.whatsapp.net"


def window(neonize):
    mw = N(wpp_server="http://x", wpp_port=1, token="t", _uses_neonize=lambda: neonize,
           delete_chat_local=lambda jid: None)
    mw.deletes_group_on_phone = lambda: ChatActionsMixin.deletes_group_on_phone(mw)
    return mw


@pytest.fixture
def posts(monkeypatch):
    sent = []
    monkeypatch.setattr(chat_actions, "api_post", lambda url, **kw: sent.append((url, kw["json"])) or N(ok=True))

    class Now:  # runs the request in the calling thread
        def __init__(self, target, daemon=None, name=None):
            self.target = target

        def start(self):
            self.target()

    monkeypatch.setattr(chat_actions.threading, "Thread", Now)
    return sent


def test_a_group_is_sent_to_the_phone_on_neonize(posts):
    ChatActionsMixin.delete_chat(window(True), GROUP)
    assert len(posts) == 1
    assert posts[0][0].endswith("/delete-chat")
    assert posts[0][1] == {"phone": [GROUP], "isGroup": True}


def test_a_group_stays_local_only_on_wppconnect(posts):
    ChatActionsMixin.delete_chat(window(False), GROUP)
    assert posts == []


@pytest.mark.parametrize("neonize", [True, False])
def test_a_person_is_always_sent(posts, neonize):
    ChatActionsMixin.delete_chat(window(neonize), PERSON)
    assert len(posts) == 1 and posts[0][1]["isGroup"] is False


@pytest.mark.parametrize("jid, on_phone, key", [
    (GROUP, True, "delete_confirm_msg"),
    (GROUP, False, "delete_group_confirm_msg"),
    (PERSON, True, "delete_confirm_msg"),
    (PERSON, False, "delete_confirm_msg"),
])
def test_the_group_confirmation_text_depends_on_where_the_delete_goes(jid, on_phone, key):
    from ui.dialogs.delete_chat_confirm import delete_confirm_key
    assert delete_confirm_key(jid, on_phone) == key
