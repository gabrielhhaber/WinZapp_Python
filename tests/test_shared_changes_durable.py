"""Nothing the person chose is lost with the process, and the order of two
choices does not depend on the wall clock (core/shared_changes.py)."""

import json
import threading
import time

import pytest

from app_settings import AppSettings
from coord_locks import app_settings_lock
from core import shared_changes, write_behind
from core.ai_credentials import CredentialStore
from tests.test_settings_persistence import Host
from tests.test_shared_changes import as_other_account, on_disk, restart, window  # noqa: F401


def test_a_held_setting_survives_the_process(tmp_path, window):
    AppSettings(str(tmp_path)).set("switch_behavior", "keep_open")
    restart(window)
    app = AppSettings(str(tmp_path))
    assert app.get("switch_behavior") == "keep_open"
    app.resume_pending()
    app.commit()
    assert on_disk(app)["switch_behavior"] == "keep_open"


def test_a_new_key_survives_the_process_and_is_not_readable_on_disk(tmp_path, window):
    CredentialStore(tmp_path).apply({"openai": "secret-key"})
    for found in tmp_path.rglob("*"):
        if found.is_file():
            assert b"secret-key" not in found.read_bytes(), found.name
    restart(window)
    store = CredentialStore(tmp_path)
    assert store.get("openai") == "secret-key"
    store.resume_pending()
    store.commit()
    assert store._read() == {"openai": "secret-key"}


def test_a_choice_not_written_by_exit_is_kept_for_the_next_start(tmp_path, monkeypatch):
    monkeypatch.setattr(write_behind, "EXIT_FLUSH_SECONDS", 0.3)
    host = Host()
    directory = str(tmp_path / "global")
    host._app_settings = AppSettings(directory)
    host._app_settings.set("switch_behavior", "single")
    host._global_settings_snapshot = {"switch_behavior": "single"}
    host._compose_shortcuts = lambda: None
    host._shared_shortcut_mirror = lambda: {}
    host.settings.setdefault("general", {})["switch_behavior"] = "keep_open"
    with host._choices_lock:
        host._mark_global_choices(["switch_behavior"])
    held, release = threading.Event(), threading.Event()

    def other():
        with app_settings_lock(directory):
            held.set()
            release.wait(20)

    thread = threading.Thread(target=other, daemon=True)
    thread.start()
    assert held.wait(5)
    try:
        host._flush_global_settings()
    finally:
        release.set()
        thread.join(5)

    assert AppSettings(directory).get("switch_behavior") == "keep_open"


def test_one_choice_that_cannot_be_kept_does_not_cost_the_others(tmp_path):
    host = Host()
    host._app_settings = app = AppSettings(str(tmp_path))
    host._global_settings_snapshot = {}
    host._shared_shortcut_mirror = lambda: {}
    host.settings.setdefault("general", {}).update(
        {"switch_behavior": "keep_open", "show_tray_icon": False})
    with host._choices_lock:
        host._mark_global_choices(["switch_behavior", "show_tray_icon"])
    kept = []

    def keep(key, value, at=None):
        if not kept:
            kept.append(None)
            raise PermissionError("held open")
        kept.append(key)

    app.keep = keep

    host._keep_unwritten_choices()

    assert len(kept) == 2 and kept[1] in ("switch_behavior", "show_tray_icon")


def test_a_clock_set_back_does_not_reorder_two_choices(tmp_path, window, monkeypatch):
    app = AppSettings(str(tmp_path))
    app.set("switch_behavior", "first")
    real = time.time
    monkeypatch.setattr(time, "time", lambda: real() - 3600)
    other = AppSettings(str(tmp_path))
    as_other_account(window, lambda: other.set("switch_behavior", "second"))

    app.commit()

    assert on_disk(app)["switch_behavior"] == "second"


def test_choosing_the_stored_value_again_beats_an_older_pending_one(tmp_path, window):
    app = AppSettings(str(tmp_path))
    window["running"] = False
    app.set("switch_behavior", "keep_open")
    window["running"] = True
    app.set("switch_behavior", "older")
    other = AppSettings(str(tmp_path))
    as_other_account(window, lambda: other.set("switch_behavior", "keep_open"))

    app.commit()

    assert on_disk(app)["switch_behavior"] == "keep_open"


def test_a_write_by_a_build_that_records_no_times_is_not_undone(tmp_path, window):
    app = AppSettings(str(tmp_path))
    app.set("switch_behavior", "older")
    with open(app._path, "w", encoding="utf-8") as stream:
        json.dump({"switch_behavior": "theirs"}, stream)

    app.commit()

    assert on_disk(app)["switch_behavior"] == "theirs"


def test_the_time_of_a_choice_waits_for_no_lock(tmp_path):
    """It is taken under _choices_lock, which the window also needs."""
    app = AppSettings(str(tmp_path))
    held, release = threading.Event(), threading.Event()

    def other():
        with app_settings_lock(str(tmp_path)):
            held.set()
            release.wait(20)

    thread = threading.Thread(target=other, daemon=True)
    thread.start()
    assert held.wait(5)
    taken = []
    asker = threading.Thread(target=lambda: taken.append(app.now()), daemon=True)
    try:
        asker.start()
        asker.join(2)
        assert taken
    finally:
        release.set()
        thread.join(5)


def test_a_change_that_cannot_be_decoded_right_now_is_not_set_aside(tmp_path):
    shared_changes.record(tmp_path, "app.json", b"entry", 1.0, durable=False)

    def busy(content):
        raise PermissionError(13, "the key file is open elsewhere")

    assert shared_changes.recorded(tmp_path, "app.json", busy) == []
    assert [c for _p, c in shared_changes.recorded(tmp_path, "app.json", bytes)] == [b"entry"]


def test_the_journal_key_is_made_once_and_whole(tmp_path):
    path = str(tmp_path / "key")
    shared_changes.create_once(path, b"first")
    shared_changes.create_once(path, b"second")
    assert open(path, "rb").read() == b"first"
    assert [p.name for p in tmp_path.iterdir()] == ["key"]


def test_a_key_binding_is_recorded_as_one_change():
    """Two accounts changing it at the same moment, neither seeing the other,
    must end with one of the two combinations, not a mixture."""
    for key in ("virtual_buffer_hotkeys", "keyboard_shortcuts"):
        operations = shared_changes.diff(
            {"cmd": {"vk": 65, "mod": 2}}, {"cmd": {"vk": 65, "mod": 3}}, [key])
        assert [(op[0], op[1]) for op in operations] == [("set", [key, "cmd"])]


def test_a_withdrawal_holds_off_a_grant_made_before_it_that_it_never_saw(tmp_path):
    app = AppSettings(str(tmp_path))
    before = time.time() - 100
    app.revoke("ai_media", drop_consents=["gemini"])   # nothing granted here
    entry = {"at": before,
             "operations": [["add", ["ai_media", "consented"], "gemini", False]]}
    shared_changes.record(app.global_dir, "app.json", json.dumps(entry).encode(),
                          before, durable=True)

    assert app.get("ai_media")["consented"] == []


def test_exit_retries_a_change_whose_reconciliation_had_failed(tmp_path, monkeypatch):
    """Not every change is a marked choice: after a failed write nothing was
    "owed" any more, and the flush skipped it."""
    host = Host()
    directory = str(tmp_path / "global")
    host._app_settings = AppSettings(directory)
    host._app_settings.set("switch_behavior", "single")
    host._global_settings_snapshot = {"switch_behavior": "single"}
    host._compose_shortcuts = lambda: None
    host._shared_shortcut_mirror = lambda: {}
    host.settings.setdefault("general", {})["switch_behavior"] = "keep_open"

    host._flush_global_settings()

    assert AppSettings(directory).get("switch_behavior") == "keep_open"


def test_an_entry_with_an_id_is_changed_where_it_stands():
    """Re-checking a referenced model must not move it behind the other copy,
    which would then be the one used."""
    key = "transcription_external_models"
    first, second = {"id": "a", "path": "x"}, {"id": "b", "path": "y"}
    refreshed = {"id": "a", "path": "x", "verified": True}
    data, stamps = {key: [first, second]}, {}

    shared_changes.apply_operations(
        data, shared_changes.diff([first, second], [refreshed, second], [key]),
        stamps, 100.0)

    assert data[key] == [refreshed, second]
    # And an older removal of it is still refused.
    shared_changes.apply_operations(
        data, shared_changes.diff([first], [], [key]), stamps, 50.0)
    assert data[key] == [refreshed, second]


def test_only_a_removal_makes_the_window_wait_for_the_disk(tmp_path, window, monkeypatch):
    asked = []
    real = shared_changes.record

    def record(*args, durable):
        asked.append(durable)
        return real(*args, durable=durable)

    monkeypatch.setattr(shared_changes, "record", record)
    store, app = CredentialStore(tmp_path), AppSettings(str(tmp_path))
    store.apply({"openai": "new-key"})
    app.set("switch_behavior", "keep_open")
    store.delete("openai")
    app.revoke("ai_media", drop_consents=["gemini"])
    assert asked == [False, False, True, True]


def _left_by_the_previous_build(tmp_path, target, at, **entry):
    """A removal exactly as the previous build wrote it down."""
    folder = tmp_path / "pending_removals"
    folder.mkdir(exist_ok=True)
    path = folder / f"{target}--{int(at * 1000):016d}-0123abcd.json"
    path.write_text(json.dumps({"at": at, **entry}), encoding="utf-8")
    return path


def test_a_withdrawal_the_previous_build_wrote_down_is_still_applied(tmp_path):
    app = AppSettings(str(tmp_path))
    app.set("ai_media", {"consented": ["gemini", "openai"], "automatic": True})
    path = _left_by_the_previous_build(
        tmp_path, "app.json", time.time() + 1, key="ai_media",
        drop_consents=["gemini"], values={"automatic": False})

    def granted():
        value = app.get("ai_media")
        return value["consented"], value["automatic"]

    assert granted() == (["openai"], False)
    app.resume_pending()
    app.commit()

    assert not path.exists()
    assert granted() == (["openai"], False)


def test_a_grant_newer_than_the_previous_builds_withdrawal_stays(tmp_path):
    app = AppSettings(str(tmp_path))
    before = time.time() - 60
    app.set("ai_media", {"consented": ["gemini"]})
    path = _left_by_the_previous_build(
        tmp_path, "app.json", before, key="ai_media", drop_consents=["gemini"], values=None)

    app.commit()

    assert app.get("ai_media")["consented"] == ["gemini"]
    assert not path.exists()


@pytest.mark.parametrize("delete, wipe, left", [
    (["openai"], None, {"gemini"}),
    ([], "delete", set()),
])
def test_a_key_removal_the_previous_build_wrote_down_is_still_applied(
        tmp_path, delete, wipe, left):
    store = CredentialStore(tmp_path)
    store.apply({"openai": "a-key", "gemini": "b-key"})
    path = _left_by_the_previous_build(
        tmp_path, "ai_credentials.enc", time.time() + 1, delete=delete, wipe=wipe)

    assert store.saved() == left
    store.resume_pending()
    store.commit()

    assert not path.exists()
    assert store.saved() == left


@pytest.mark.parametrize("damaged", [b"", b"not-a-key"])
def test_a_damaged_journal_key_does_not_block_removals_for_good(tmp_path, window, damaged):
    store = CredentialStore(tmp_path)
    store.apply({"openai": "old-key"})
    pending = tmp_path / "pending_changes"
    pending.mkdir(exist_ok=True)
    (pending / "ai_credentials.journal-key").write_bytes(damaged)

    store.delete("openai")

    assert store.saved() == frozenset()
    # And the removal is on disk for a process that starts now.
    restart(window)
    assert CredentialStore(tmp_path).saved() == frozenset()
