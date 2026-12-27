"""Tests for core/hotkey_sync.py — the bookkeeping that holds exactly a wanted
set of system-wide keys. A recording stand-in replaces ``_HotkeyManager``, so
no real key is ever registered."""

from core.hotkey_sync import release_hotkey_managers, sync_hotkey_managers


class _Manager:
    def __init__(self, key, callback):
        self.key = key
        self.callback = callback
        self.stops = []

    def stop(self, wait=False):
        self.stops.append(wait)


def _start(started):
    def start(key, callback):
        manager = _Manager(key, callback)
        started.append(manager)
        return manager
    return start


def _cb():
    pass


def test_starts_every_wanted_key():
    managers, started = {}, []
    sync_hotkey_managers(managers, {"a": ((65, 1), _cb), "b": ((66, 2), _cb)},
                         _start(started), "test")
    assert {name: key for name, (_m, key) in managers.items()} == {
        "a": (65, 1), "b": (66, 2)}
    assert len(started) == 2


def test_an_unchanged_key_is_kept_not_restarted():
    managers, started = {}, []
    wanted = {"a": ((65, 1), _cb)}
    sync_hotkey_managers(managers, wanted, _start(started), "test")
    first = managers["a"][0]
    sync_hotkey_managers(managers, wanted, _start(started), "test")
    assert managers["a"][0] is first
    assert len(started) == 1
    assert first.stops == []


def test_a_key_no_longer_wanted_is_released_and_waited_for():
    managers, started = {}, []
    sync_hotkey_managers(managers, {"a": ((65, 1), _cb)}, _start(started), "test")
    old = managers["a"][0]
    sync_hotkey_managers(managers, {}, _start(started), "test")
    assert managers == {}
    assert old.stops == [True]


def test_a_rebound_key_is_released_before_the_new_one_starts():
    managers, started = {}, []
    sync_hotkey_managers(managers, {"a": ((65, 1), _cb)}, _start(started), "test")
    old = managers["a"][0]
    sync_hotkey_managers(managers, {"a": ((66, 1), _cb)}, _start(started), "test")
    assert old.stops == [True]
    assert managers["a"][1] == (66, 1)
    assert managers["a"][0] is started[-1]


def test_one_key_failing_to_start_never_blocks_the_others(caplog):
    managers = {}

    def start(key, callback):
        if key == (65, 1):
            raise OSError("taken")
        return _Manager(key, callback)

    sync_hotkey_managers(managers, {"a": ((65, 1), _cb), "b": ((66, 1), _cb)},
                         start, "test")
    assert list(managers) == ["b"]
    assert "could not register the a key" in caplog.text


def test_release_empties_and_stops_everything():
    managers, started = {}, []
    sync_hotkey_managers(managers, {"a": ((65, 1), _cb), "b": ((66, 1), _cb)},
                         _start(started), "test")
    release_hotkey_managers(managers, "test")
    assert managers == {}
    assert [m.stops for m in started] == [[False], [False]]


def test_release_survives_a_manager_that_fails_to_stop(caplog):
    class _Broken(_Manager):
        def stop(self, wait=False):
            raise RuntimeError("gone")

    ok = _Manager((66, 1), _cb)
    managers = {"a": (_Broken((65, 1), _cb), (65, 1)), "b": (ok, (66, 1))}
    release_hotkey_managers(managers, "test")
    assert managers == {}
    assert ok.stops == [False]
    assert "could not release a key" in caplog.text
