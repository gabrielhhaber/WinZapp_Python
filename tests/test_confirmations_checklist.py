"""The Confirmations checklist of Settings > Interface: the switches it
reads and writes, with no window."""

from ui.dialogs.confirmations_checklist import (
    CONFIRMATIONS, apply_checked, checked_settings, row_label)


class _I18n:
    def t(self, key):
        return {"k": "Ask &before"}[key]


def test_every_switch_starts_on():
    assert checked_settings({}) == [key for key, _ in CONFIRMATIONS]


def test_a_switch_set_off_is_unchecked():
    assert "confirm_clear_chat" not in checked_settings({"confirm_clear_chat": False})


def test_apply_writes_every_key_and_keeps_others():
    ui = {"other": 5}
    apply_checked(ui, ["confirm_delete_chat"])
    assert ui["confirm_delete_chat"] is True
    assert ui["confirm_clear_chat"] is False
    assert ui["other"] == 5
    assert set(ui) == {key for key, _ in CONFIRMATIONS} | {"other"}


def test_row_label_has_no_alt_letter():
    assert row_label(_I18n(), "k") == "Ask before"


def test_keys_are_unique():
    keys = [key for key, _ in CONFIRMATIONS]
    assert len(keys) == len(set(keys)) == 10
