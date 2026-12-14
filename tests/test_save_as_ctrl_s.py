"""Save as is Ctrl+S, and the old Ctrl+Shift+S still works.

Every "Save as" button (a message's media, the status viewer, the media
viewer, "Save contact") shares one command per scope. Slot 0 is Ctrl+S; slot 1
keeps Ctrl+Shift+S for whoever is used to it. Pure catalog checks: no window.
"""
import pytest

from core.keyboard_shortcuts import (
    CTRL, SHIFT, binding_for, conflicts, scopes_overlap,
)
from core.shortcut_catalog import SHORTCUTS

SAVE_SCOPES = ("messages", "status", "media")
KEY_S = ord("S")


def _t(key):
    return key


def _by_id(shortcut_id):
    return next(s for s in SHORTCUTS if s.id == shortcut_id)


@pytest.mark.parametrize("scope", SAVE_SCOPES)
def test_save_as_default_is_ctrl_s(scope):
    shortcut = _by_id(f"{scope}.ID_CTRL_SHIFT_S")
    assert shortcut.slot == 0
    assert binding_for(shortcut, {}, _t) == (CTRL, KEY_S)


@pytest.mark.parametrize("scope", SAVE_SCOPES)
def test_ctrl_shift_s_stays_as_the_second_slot(scope):
    shortcut = _by_id(f"{scope}.ID_CTRL_SHIFT_S.1")
    assert shortcut.slot == 1
    assert shortcut.command == "ID_CTRL_SHIFT_S"
    assert binding_for(shortcut, {}, _t) == (CTRL | SHIFT, KEY_S)


@pytest.mark.parametrize("scope", SAVE_SCOPES)
def test_ctrl_s_is_free_in_every_overlapping_scope(scope):
    """No other command a Save-as scope shares a window with uses Ctrl+S."""
    own = {f"{scope}.ID_CTRL_SHIFT_S", f"{scope}.ID_CTRL_SHIFT_S.1"}
    for other in SHORTCUTS:
        if other.id in own or not scopes_overlap(scope, other.scope):
            continue
        assert binding_for(other, {}, _t) != (CTRL, KEY_S), other.id


@pytest.mark.parametrize("scope", SAVE_SCOPES)
def test_both_slots_are_free_of_conflicts(scope):
    for suffix in ("", ".1"):
        shortcut = _by_id(f"{scope}.ID_CTRL_SHIFT_S{suffix}")
        binding = binding_for(shortcut, {}, _t)
        assert conflicts(shortcut, binding, {}, SHORTCUTS, _t) == []


def test_a_key_the_user_chose_before_stays():
    """The preference id is unchanged, so an earlier custom key is kept."""
    shortcut = _by_id("messages.ID_CTRL_SHIFT_S")
    overrides = {"messages.ID_CTRL_SHIFT_S": [CTRL | SHIFT, ord("K")]}
    assert binding_for(shortcut, overrides, _t) == (CTRL | SHIFT, ord("K"))
