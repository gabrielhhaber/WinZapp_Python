"""Stable, private identifiers of toasts (core/notification_ids.py)."""

import os

from core.notification_ids import (
    GROUP_PREFIX, TAG_PREFIX, account_group, chat_tag, load_secret, stale_tags, tag_index)

SECRET = b"s" * 32


def test_the_same_chat_has_the_same_tag_every_time():
    assert chat_tag(SECRET, "1@s.whatsapp.net") == chat_tag(SECRET, "1@s.whatsapp.net")


def test_different_chats_have_different_tags_and_fit_the_windows_limit():
    tags = {chat_tag(SECRET, f"{n}@s.whatsapp.net") for n in range(2000)}
    assert len(tags) == 2000
    assert all(t.startswith(TAG_PREFIX) and len(t) <= 64 for t in tags)
    assert account_group(SECRET).startswith(GROUP_PREFIX) and len(account_group(SECRET)) <= 64


def test_nothing_of_the_chat_is_readable_in_an_identifier():
    tag = chat_tag(SECRET, "5511999999999@s.whatsapp.net")
    assert "5511999999999" not in tag and "whatsapp" not in tag and "@" not in tag


def test_another_secret_gives_other_identifiers():
    other = b"o" * 32
    assert chat_tag(SECRET, "1@s.whatsapp.net") != chat_tag(other, "1@s.whatsapp.net")
    assert account_group(SECRET) != account_group(other)


def test_the_secret_is_made_once_and_read_back(tmp_path):
    path = str(tmp_path / "data" / "notification_secret")
    first = load_secret(path)
    assert len(first) >= 16 and load_secret(path) == first


def test_a_damaged_secret_file_is_replaced_not_trusted(tmp_path):
    path = tmp_path / "notification_secret"
    path.write_bytes(b"x")
    assert len(load_secret(str(path))) >= 16


def test_an_unwritable_place_still_gives_a_secret_for_this_run(tmp_path):
    blocker = tmp_path / "file"
    blocker.write_text("not a folder")
    secret = load_secret(str(blocker / "sub" / "notification_secret"))
    assert len(secret) >= 16


def test_stale_tags_are_those_of_read_chats_found_in_the_history():
    read = {"1@s.whatsapp.net", "2@s.whatsapp.net"}
    history = [chat_tag(SECRET, "1@s.whatsapp.net"), chat_tag(SECRET, "9@s.whatsapp.net"), "other"]
    assert stale_tags(history, SECRET, read) == [chat_tag(SECRET, "1@s.whatsapp.net")]


def test_no_history_costs_nothing():
    assert stale_tags([], SECRET, {"1@s.whatsapp.net"}) == []
    assert tag_index(SECRET, []) == {}


def test_a_replaced_secret_makes_the_old_toasts_unrelated_and_they_are_left_alone(tmp_path):
    """A damaged secret file is replaced by a new secret: the toasts made with
    the old one carry another group and other tags, so nothing links them to a
    chat any more, and nothing may remove them (they are not this secret's)."""
    old = load_secret(str(tmp_path / "a" / "s"))
    path = tmp_path / "b" / "notification_secret"
    path.parent.mkdir()
    path.write_bytes(b"short")                                   # damaged
    new = load_secret(str(path))
    assert new != old
    assert account_group(new) != account_group(old)
    history = [chat_tag(old, "1@s.whatsapp.net")]
    assert stale_tags(history, new, {"1@s.whatsapp.net"}) == []
