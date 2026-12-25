"""Settings > Notifications > "Archived chat notifications"
(core/archived_notifications.py): the rule, and what it takes from the window.
"""

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from core import archived_notifications as an

ARCHIVED = "5511911112222@s.whatsapp.net"
PLAIN = "5511933334444@s.whatsapp.net"


def silences(mode, *, current=False, panel=False, last=False):
    return an.silences_archived(mode, is_current_chat=current, archived_panel_shown=panel,
                                last_opened_archived=last)


@pytest.mark.parametrize("panel", [False, True])
@pytest.mark.parametrize("last", [False, True])
def test_the_default_never_silences(panel, last):
    assert not silences(an.UNMUTED, panel=panel, last=last)


def test_when_in_use_needs_the_archived_panel_or_an_archived_last_chat():
    assert silences(an.WHEN_IN_USE)
    assert not silences(an.WHEN_IN_USE, panel=True)
    assert not silences(an.WHEN_IN_USE, last=True)


def test_never_silences_whatever_is_on_screen():
    assert silences(an.NEVER, panel=True, last=True)


@pytest.mark.parametrize("mode", an.MODES)
def test_the_conversation_being_read_is_never_silenced(mode):
    assert not silences(mode, current=True)


@pytest.mark.parametrize("settings", [None, {}, {"general": {}},
                                      {"general": {an.SETTING_KEY: "sometimes"}}])
def test_an_unset_or_unknown_value_is_the_default(settings):
    assert an.archived_notifications_mode(settings) == an.UNMUTED


def test_the_shipped_default_is_to_notify_unless_muted():
    shipped = json.loads((Path(__file__).parent.parent / "client" / "data"
                          / "settings_default.json").read_text(encoding="utf-8"))
    assert shipped["general"][an.SETTING_KEY] == an.UNMUTED


def window(mode, *, panel=False, last="", locked=()):
    return SimpleNamespace(
        settings={"general": {an.SETTING_KEY: mode}},
        archived_conversations_panel=SimpleNamespace(IsShown=lambda: panel),
        conversations_panel=SimpleNamespace(_last_open_jid=last),
        is_chat_archived=lambda jid: jid == ARCHIVED,
        is_chat_locked=lambda jid: jid in locked,
    )


def test_a_chat_that_is_not_archived_is_left_alone():
    assert not an.archived_chat_silenced(window(an.NEVER), PLAIN)


def test_a_locked_chat_follows_the_vault_instead():
    assert not an.archived_chat_silenced(window(an.NEVER, locked=(ARCHIVED,)), ARCHIVED)


def test_when_in_use_reads_the_panel_and_the_last_opened_chat():
    assert an.archived_chat_silenced(window(an.WHEN_IN_USE, last=PLAIN), ARCHIVED)
    assert not an.archived_chat_silenced(window(an.WHEN_IN_USE, panel=True), ARCHIVED)
    assert not an.archived_chat_silenced(window(an.WHEN_IN_USE, last=ARCHIVED), ARCHIVED)


def test_a_locked_last_opened_chat_does_not_count_as_archived_use():
    other = "5511955556666@s.whatsapp.net"
    win = window(an.WHEN_IN_USE, last=other, locked=(other,))
    win.is_chat_archived = lambda jid: True
    assert an.archived_chat_silenced(win, ARCHIVED)


def test_a_window_without_the_predicates_silences_nothing():
    assert not an.archived_chat_silenced(None, ARCHIVED)
    assert not an.archived_chat_silenced(SimpleNamespace(), ARCHIVED)
