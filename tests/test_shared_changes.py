"""An older held change never replaces a newer one, and a removed key or a
withdrawn consent survives the process (core/shared_changes.py)."""

import json
import time

import pytest

from app_settings import AppSettings
from core import shared_changes, write_behind
from core.ai_credentials import CredentialError, CredentialStore


@pytest.fixture
def window(monkeypatch):
    """Writes are held, as on the wx thread of a running window, and the writer
    thread is kept from writing: each test says when the write happens."""
    state = {"running": True}
    monkeypatch.setattr(write_behind, "on_wx_thread", lambda: state["running"])
    monkeypatch.setattr(write_behind, "_queues", {})
    monkeypatch.setattr(write_behind.WriteQueue, "_run", lambda self: None)
    return state


def as_other_account(window, action):
    """*action* written at once, as another process would, seeing only files."""
    mine, write_behind._queues = write_behind._queues, {}
    window["running"] = False
    try:
        return action()
    finally:
        window["running"] = True
        write_behind._queues = mine


def restart(window):
    """The process ended with nothing written: all it held in memory is gone."""
    write_behind._queues = {}


def on_disk(app):
    return app._read_unlocked()


def vault(directory):
    store = CredentialStore(directory)
    return store._read()


def journal(directory, target="app.json"):
    return shared_changes.pending_removals(directory, target)


# ── merge ────────────────────────────────────────────────────────────────────

def test_a_newer_value_stays_and_the_rest_of_the_change_lands():
    stamps = {json.dumps(["k", "a"]): 200.0}
    merged = shared_changes.merge({"a": "theirs", "b": 1}, {"a": "mine", "b": 2},
                                  stamps, 100.0, ("k",))
    assert merged == {"a": "theirs", "b": 2}


def test_set_members_are_stamped_one_by_one():
    path = ("ai_media", "consented")
    stamps = {}
    shared_changes.merge(["x"], ["x", "theirs"], stamps, 200.0, path)
    merged = shared_changes.merge(["x", "theirs"], ["mine"], stamps, 100.0, path)
    assert sorted(merged) == ["mine", "theirs"]


def test_a_newer_order_is_kept():
    path = ("ai_media", "order")
    stamps = {}
    shared_changes.merge(["a", "b"], ["b", "a"], stamps, 200.0, path)
    assert shared_changes.merge(["b", "a"], ["a", "b"], stamps, 100.0, path) == ["b", "a"]


@pytest.mark.parametrize("key,start,newer,older", [
    ("keyboard_shortcuts", [2, 65], [2, 66], [2, 67]),
    ("keyboard_shortcuts", [2, 65], [2, 66], None),
    ("virtual_buffer_hotkeys", {"vk": 65, "mod": 2}, {"vk": 66, "mod": 2},
     {"vk": 65, "mod": 3}),
])
def test_a_key_binding_is_one_value(tmp_path, window, key, start, newer, older):
    app = AppSettings(str(tmp_path))
    window["running"] = False
    app.set(key, {"cmd": start})
    window["running"] = True
    app.set(key, {"cmd": older})
    other = AppSettings(str(tmp_path))
    as_other_account(window, lambda: other.set(key, {"cmd": newer}))

    app.commit()

    assert on_disk(app)[key] == {"cmd": newer}


def test_a_newer_reset_of_a_shortcut_is_kept(tmp_path, window):
    app = AppSettings(str(tmp_path))
    window["running"] = False
    app.set("keyboard_shortcuts", {"cmd": [2, 65]})
    window["running"] = True
    app.set("keyboard_shortcuts", {"cmd": [2, 67]})
    other = AppSettings(str(tmp_path))
    as_other_account(window, lambda: other.set("keyboard_shortcuts", {}))

    app.commit()

    assert on_disk(app)["keyboard_shortcuts"] == {}


def test_a_stamp_from_a_clock_set_back_holds_nothing_back():
    stamps = {json.dumps([]): time.time() + 5}
    assert shared_changes.merge(1, 2, stamps, time.time()) == 2


# ── an older held write against a newer one ──────────────────────────────────

def test_a_held_setting_does_not_replace_a_newer_one(tmp_path, window):
    app = AppSettings(str(tmp_path))
    app.set("switch_behavior", "keep_open")
    other = AppSettings(str(tmp_path))
    as_other_account(window, lambda: other.set("switch_behavior", "newer"))
    assert app.get("switch_behavior") == "newer"
    app.commit()
    assert on_disk(app)["switch_behavior"] == "newer"
    assert not write_behind.anything_held()


def test_a_retry_after_a_failed_write_keeps_the_newer_value(tmp_path, window, monkeypatch):
    app = AppSettings(str(tmp_path))
    app.set("ai_media", {"profile": "old-choice", "enabled": True})

    def disk_full(data):
        raise OSError(28, "full")

    with monkeypatch.context() as failing:  # undo() would drop the fixture too
        failing.setattr(app, "_write", disk_full)
        with pytest.raises(OSError):
            app.commit()
    other = AppSettings(str(tmp_path))
    as_other_account(window, lambda: other.set("ai_media", {"profile": "newer"}))

    app.commit()

    assert on_disk(app)["ai_media"] == {"profile": "newer", "enabled": True}


def test_a_held_key_does_not_replace_a_newer_one(tmp_path, window):
    CredentialStore(tmp_path).apply({"openai": "older"})
    other = CredentialStore(tmp_path)
    as_other_account(window, lambda: other.apply({"openai": "newer"}))
    store = CredentialStore(tmp_path)
    assert store.get("openai") == "newer"
    store.commit()
    assert vault(tmp_path) == {"openai": "newer"}


@pytest.mark.parametrize("reset", [False, True])
def test_an_older_removal_spares_a_key_entered_after_it(tmp_path, window, reset):
    window["running"] = False
    CredentialStore(tmp_path).apply({"openai": "first"})
    window["running"] = True
    CredentialStore(tmp_path).apply({} if reset else {"openai": None}, reset=reset)
    other = CredentialStore(tmp_path)
    as_other_account(window, lambda: other.apply({"openai": "second"}))

    CredentialStore(tmp_path).commit()

    assert vault(tmp_path) == {"openai": "second"}
    assert not journal(tmp_path, "ai_credentials.enc")


# ── removals across a quit ───────────────────────────────────────────────────

@pytest.mark.parametrize("reset", [False, True])
def test_a_removed_key_is_not_lost_with_the_process(tmp_path, window, reset):
    window["running"] = False
    CredentialStore(tmp_path).apply({"openai": "secret-key"})
    window["running"] = True
    CredentialStore(tmp_path).apply({} if reset else {"openai": None}, reset=reset)
    path, _entry = journal(tmp_path, "ai_credentials.enc")[0]
    assert "secret-key" not in open(path, encoding="utf-8").read()

    restart(window)
    store = CredentialStore(tmp_path)

    assert store.get("openai") == ""  # applied to reads before any write
    store.resume_pending()
    store.commit()
    assert "openai" not in (vault(tmp_path) if store.data_path.exists() else {})
    assert not journal(tmp_path, "ai_credentials.enc")


def test_a_removal_outlives_a_write_that_failed(tmp_path, window, monkeypatch):
    window["running"] = False
    CredentialStore(tmp_path).apply({"openai": "secret-key"})
    window["running"] = True
    store = CredentialStore(tmp_path)
    store.delete("openai")

    def refused(path, data):
        raise PermissionError(13, "locked")

    with monkeypatch.context() as failing:
        failing.setattr(store, "_atomic", refused)
        with pytest.raises(PermissionError):
            store.commit()
    assert journal(tmp_path, "ai_credentials.enc")
    restart(window)
    CredentialStore(tmp_path).commit()
    assert vault(tmp_path) == {}


def test_a_withdrawn_consent_is_not_lost_with_the_process(tmp_path, window):
    app = AppSettings(str(tmp_path))
    window["running"] = False
    app.set("ai_media", {"consented": ["gemini", "openai"], "consented_text": ["gemini"]})
    app.set("message_translation", {"automatic": True, "all_accounts_confirmed": True})
    window["running"] = True

    app.revoke("ai_media", drop_consents=["gemini"])
    app.revoke("message_translation", values={"automatic": False})
    restart(window)
    app = AppSettings(str(tmp_path))

    assert app.get("ai_media")["consented"] == ["openai"]
    assert app.get_snapshot("ai_media")["consented_text"] == []
    assert app.get("message_translation")["automatic"] is False
    app.resume_pending()
    app.commit()
    assert on_disk(app)["ai_media"]["consented"] == ["openai"]
    assert on_disk(app)["message_translation"]["automatic"] is False
    assert not journal(tmp_path)


def test_a_consent_given_after_a_pending_withdrawal_is_kept(tmp_path, window):
    app = AppSettings(str(tmp_path))
    window["running"] = False
    app.set("ai_media", {"consented": ["gemini"]}, at=time.time())
    shared_changes.record_removal(
        app.global_dir, "app.json",
        {"key": "ai_media", "drop_consents": ["gemini"], "values": {}}, time.time() - 100)

    app.update("language", lambda old: old)  # any write takes it along

    assert on_disk(app)["ai_media"]["consented"] == ["gemini"]
    assert not journal(tmp_path)


def test_a_grant_older_than_a_withdrawal_does_not_land_after_it(tmp_path, window):
    app = AppSettings(str(tmp_path))
    app.update("ai_media", lambda old: {**old, "consented": ["gemini"]})  # held
    app.update("message_translation", lambda old: {**old, "automatic": True})
    other = AppSettings(str(tmp_path))

    def withdraw():
        other.revoke("ai_media", drop_consents=["gemini"])
        other.revoke("message_translation", values={"automatic": False})

    as_other_account(window, withdraw)
    app.commit()

    assert on_disk(app)["ai_media"].get("consented", []) == []
    assert on_disk(app)["message_translation"]["automatic"] is False


def test_a_removal_that_cannot_be_written_down_is_said_at_once(tmp_path, window, monkeypatch):
    def full(*args):
        raise OSError(28, "full")

    monkeypatch.setattr(shared_changes, "record_removal", full)
    with pytest.raises(CredentialError):
        CredentialStore(tmp_path).delete("openai")
    with pytest.raises(OSError):
        AppSettings(str(tmp_path)).revoke("ai_media", drop_consents=["gemini"])
    assert not write_behind.anything_held()
