"""A downloaded WinZapp update that waits is replaced by a newer release, and
what a background download does when it finishes is the user's choice
(client/update_replace.py, issue #832).

The checker's methods are bound onto plain stubs; nothing is downloaded and no
window is made (wx.CallAfter runs inline).
"""

import types

import pytest

import pending_install
import update_background
import update_replace
import updater
from app_settings import _DEFAULTS, _GENERAL_GLOBAL
from core.utils import DEFAULT_SETTINGS
from update_background import BackgroundDownloadMixin
from update_on_exit import UpdateOnExitMixin
from update_replace import ReplaceReadyUpdateMixin, is_replacement, ready_action


def test_the_ready_action_defaults_to_ask_and_ignores_garbage():
    assert ready_action({"general": {"update_ready_action": "notify"}}) == "notify"
    assert ready_action({"general": {"update_ready_action": "ask"}}) == "ask"
    for settings in ({}, None, {"general": {"update_ready_action": "x"}},
                     {"general": {"update_ready_action": None}}):
        assert ready_action(settings) == "ask"


def test_the_choice_is_install_wide_and_asks_by_default():
    assert _DEFAULTS["update_ready_action"] == "ask"
    assert "update_ready_action" in _GENERAL_GLOBAL
    assert DEFAULT_SETTINGS["general"]["update_ready_action"] == "ask"


def test_only_a_newer_release_replaces_the_one_that_waits():
    assert is_replacement("3.1.0.2", "3.1.0.1", updater.is_newer) is True
    assert is_replacement("3.1.0.1", "3.1.0.1", updater.is_newer) is False
    assert is_replacement("3.0.0.0", "3.1.0.1", updater.is_newer) is False
    assert is_replacement("", "3.1.0.1", updater.is_newer) is False
    assert is_replacement("3.1.0.2", "", updater.is_newer) is False


class _Window:
    def __init__(self, settings=None):
        self.settings = settings or {"general": {}}
        self.spoken = []
        self._shutting_down = False
        self._update_checker = None
        # Keys whose text has a {version} placeholder come back with it filled
        # in, so a test can tell which version a message names.
        self.i18n = types.SimpleNamespace(
            t=lambda key: key + ":{version}" if key == "update_replacing_notice" else key)

    def output(self, text, interrupt=False):
        self.spoken.append(text)


class _Checker(ReplaceReadyUpdateMixin, BackgroundDownloadMixin, UpdateOnExitMixin):
    _check_once = updater.UpdateChecker._check_once

    def __init__(self, staged=None, pending=None):
        self._mw = _Window()
        self._mw._update_checker = self
        self._staged_update = staged
        self._pending_install = pending
        held = staged or pending
        self._background_version = held[0][0] if held else ""
        self._install_pending = False
        self._force = False
        self.retries = 0
        self.claims = []
        self.started = []

    def _schedule_retry(self, *a):
        self.retries += 1

    def _claim_prompt(self, version):
        self.claims.append(version)
        return True

    def _replace_ready_update(self, *args):
        self.started.append(args)


@pytest.fixture(autouse=True)
def discarded(monkeypatch):
    dropped = []
    monkeypatch.setattr(update_replace, "discard_package", dropped.append)
    monkeypatch.setattr(update_replace.wx, "CallAfter", lambda fn, *a, **k: fn(*a, **k),
                        raising=False)
    monkeypatch.setattr(pending_install, "refresh_menu", lambda mw: None)
    return dropped


OLD = (("3.1.0.1", "u", "", "", False), "old_dir")
NEW = ("3.1.0.2", "u2", "", "", False)


class TestFinishReplace:
    def test_the_verified_package_takes_the_staged_one_s_place(self, discarded):
        checker = _Checker(staged=OLD)
        checker._replacing_version = "3.1.0.2"
        checker._finish_replace(NEW, "new_dir")
        assert checker._staged_update == (NEW, "new_dir")
        assert checker._background_version == "3.1.0.2"
        assert checker._replacing_version == ""
        assert discarded == ["old_dir"]
        assert checker.claims == ["3.1.0.2"]
        assert checker._mw.spoken == ["update_on_exit_ready"]

    def test_a_package_left_for_later_is_replaced_in_its_own_slot(self, discarded):
        checker = _Checker(pending=OLD)
        checker._finish_replace(NEW, "new_dir")
        assert checker._pending_install == (NEW, "new_dir")
        assert checker._staged_update is None
        assert discarded == ["old_dir"]
        assert checker._mw.spoken == ["update_ready_notify"]

    def test_nothing_waiting_any_more_discards_the_new_one(self, discarded):
        checker = _Checker()
        checker._finish_replace(NEW, "new_dir")
        assert discarded == ["new_dir"] and checker._staged_update is None

    def test_an_install_that_started_meanwhile_keeps_the_old_one(self, discarded):
        checker = _Checker(staged=OLD)
        checker._install_pending = True
        checker._finish_replace(NEW, "new_dir")
        assert checker._staged_update == OLD and discarded == ["new_dir"]


class TestWorker:
    def _run(self, monkeypatch, result):
        def fake(*args, **kw):
            if isinstance(result, Exception):
                raise result
            return result
        monkeypatch.setattr(update_replace, "download_update_package", fake)
        checker = _Checker(staged=OLD)
        checker._replacing_version = "3.1.0.2"
        checker._replace_worker(NEW)
        return checker

    @pytest.mark.parametrize("result", [
        RuntimeError("boom"),
        types.SimpleNamespace(cancelled=False, error="bad checksum", extract_dir="x"),
        types.SimpleNamespace(cancelled=True, error="", extract_dir="x"),
    ])
    def test_a_failed_download_keeps_the_last_verified_package(self, monkeypatch, result,
                                                              discarded):
        checker = self._run(monkeypatch, result)
        assert checker._staged_update == OLD
        assert checker._background_version == "3.1.0.1"
        assert checker._replacing_version == "" and discarded == []

    def test_a_good_download_swaps(self, monkeypatch, discarded):
        checker = self._run(monkeypatch, types.SimpleNamespace(
            cancelled=False, error="", extract_dir="new_dir"))
        assert checker._staged_update == (NEW, "new_dir")


@pytest.fixture
def release(monkeypatch):
    """A channel whose newest release is the one in `box["tag"]`."""
    box = {"tag": "v3.1.0.2"}
    monkeypatch.setattr(updater, "select_release",
                        lambda releases, alpha: {"tag_name": box["tag"], "assets": []})
    monkeypatch.setattr(updater, "newer_excluded_alpha", lambda *a: None)
    monkeypatch.setattr(updater, "find_zip_asset", lambda assets: "zip")
    monkeypatch.setattr(updater, "_find_sha256sums_asset", lambda assets: "")
    monkeypatch.setattr(updater, "_find_signature_asset", lambda assets: "")
    monkeypatch.setattr(updater, "is_alpha_release", lambda data: False)
    monkeypatch.setattr(updater, "whats_new_text", lambda *a, **k: "")
    monkeypatch.setattr(updater, "__version__", "3.0.0.0")
    monkeypatch.setattr(updater.wx, "CallAfter", lambda fn, *a, **k: fn(*a, **k),
                        raising=False)
    return box


class TestCheck:
    def _checker(self, **kw):
        checker = _Checker(**kw)
        checker._fetch_releases = lambda: [{}]
        checker._alpha_enabled = lambda: False
        checker._translate = lambda key: key
        return checker

    @pytest.mark.parametrize("slot", ["staged", "pending"])
    def test_a_newer_release_replaces_the_waiting_one_without_a_prompt(self, release, slot):
        checker = self._checker(**{slot: OLD})
        checker._check_once()
        assert checker.started == [("3.1.0.2", "zip", "", "", False)]
        assert checker.claims == [] and checker.retries == 1

    def test_the_same_release_changes_nothing(self, release):
        release["tag"] = "v3.1.0.1"
        checker = self._checker(staged=OLD)
        checker._check_once()
        assert checker.started == [] and checker.retries == 1

    def test_a_forced_check_says_the_package_is_ready(self, release):
        release["tag"] = "v3.1.0.1"
        checker = self._checker(pending=OLD)
        checker._force = True
        checker._check_once()
        assert checker._mw.spoken == ["update_ready_notify"]

    def test_a_replacement_already_downloading_is_not_started_twice(self, release):
        checker = self._checker(staged=OLD)
        checker._replacing_version = "3.1.0.2"
        checker._check_once()
        assert checker.started == [] and checker.retries == 1

    def test_an_automatic_replacement_is_silent(self, release):
        checker = self._checker(staged=OLD)
        checker._check_once()
        assert checker.started and checker._mw.spoken == []

    def test_a_forced_check_says_the_newer_release_is_replacing_the_waiting_one(self, release):
        checker = self._checker(pending=OLD)
        checker._force = True
        checker._check_once()
        assert checker.started == [("3.1.0.2", "zip", "", "", False)]
        assert checker._mw.spoken == ["update_replacing_notice:3.1.0.2"]

    def test_a_forced_check_during_a_replacement_names_the_incoming_version(self, release):
        checker = self._checker(staged=OLD)
        checker._replacing_version = "3.1.0.2"
        checker._force = True
        checker._check_once()
        assert checker.started == []
        assert checker._mw.spoken == ["update_replacing_notice:3.1.0.2"]

    def test_a_first_download_still_under_way_is_not_checked_again(self, release):
        checker = self._checker()
        checker._background_version = "3.1.0.1"      # downloading, nothing ready yet
        fetched = []
        checker._fetch_releases = lambda: fetched.append(1) or [{}]
        checker._check_once()
        assert fetched == [] and checker.retries == 1


class TestNotifyOnly:
    @pytest.fixture
    def checker(self, monkeypatch):
        monkeypatch.setattr(update_background, "may_interrupt_now", lambda mw: True)
        asked = []
        monkeypatch.setattr(pending_install, "ask_install_now",
                            lambda *a: asked.append(1) or False)

        class C(_Checker):
            install_pending_update = BackgroundDownloadMixin.install_pending_update
            _install_extracted = BackgroundDownloadMixin._install_extracted

            def _do_install(self, *a, **k):
                self.installed = (a, k)

        checker = C()
        checker.asked = asked
        return checker

    def test_notify_asks_nothing_and_leaves_the_package_for_the_menu(self, checker):
        checker._mw.settings = {"general": {"update_ready_action": "notify"}}
        checker._install_downloaded_update(("3.1.0.1", "u"), "dir")
        assert checker.asked == []
        assert checker._pending_install == (("3.1.0.1", "u"), "dir")
        assert checker._mw.spoken == ["update_ready_notify"]
        assert checker.install_pending_update() is True

    def test_ask_keeps_the_question(self, checker):
        checker._mw.settings = {"general": {"update_ready_action": "ask"}}
        checker._install_downloaded_update(("3.1.0.1", "u"), "dir")
        assert checker.asked == [1]
