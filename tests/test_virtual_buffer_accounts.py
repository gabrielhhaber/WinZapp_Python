"""The virtual buffer with several accounts (issue #1037): who holds the keys
(core/virtual_buffer_accounts.py) and the Accounts buffer with its handoff
(main_window/virtual_buffer_accounts.py).

Each account is a stub window in this one process. The IPC call that hands
the keys over is replaced by a direct call to the other stub's IPC handler,
threads run at once and wx.CallAfter calls straight through. The hotkey
manager is the recorder of test_virtual_buffer_window: no key is registered
with Windows and no window is created.
"""

import json
import os
import types

import pytest
import wx

import ipc
import main_window.virtual_buffer_accounts as accounts_module
from core import virtual_buffer as vb
from core import virtual_buffer_accounts as vba
from core.virtual_buffer import HOTKEY_SETTING_KEYS
from core import virtual_buffer_speech as vbs
from tests import test_virtual_buffer_window as window_tests
from tests.test_virtual_buffer_window import _Manager, _Panel, _Window, _no_real_windows  # noqa: F401

ALICE = "a" * 32
BOB = "b" * 32
CARL = "c" * 32
NAMES = {ALICE: "Alice", BOB: "Bob", CARL: "Carl"}
NEXT_BUFFER = (0x27, 3)
NEXT_ITEM = (0x28, 3)


# ── core: the keys file ──────────────────────────────────────────────────────

def _owner(global_dir):
    path = os.path.join(global_dir, vba.OWNER_FILE)
    if not os.path.exists(path):
        return None
    with open(path, encoding="utf-8") as f:
        return json.load(f)["account_id"]


class TestKeysFile:
    def test_the_first_account_claims_free_keys(self, tmp_path):
        assert vba.claim_keys(str(tmp_path), ALICE, (10, 1.0), lambda p, t: True)
        assert _owner(str(tmp_path)) == ALICE

    def test_a_running_holder_keeps_them(self, tmp_path):
        vba.claim_keys(str(tmp_path), ALICE, (10, 1.0), lambda p, t: True)
        assert not vba.claim_keys(str(tmp_path), BOB, (20, 2.0), lambda p, t: True)
        assert _owner(str(tmp_path)) == ALICE

    def test_a_crashed_holder_leaves_them_to_the_next_account(self, tmp_path):
        vba.claim_keys(str(tmp_path), ALICE, (10, 1.0), lambda p, t: True)
        seen = []

        def alive(pid, create_time):
            seen.append((pid, create_time))
            return False

        assert vba.claim_keys(str(tmp_path), BOB, (20, 2.0), alive)
        assert seen == [(10, 1.0)]
        assert _owner(str(tmp_path)) == BOB

    def test_the_holder_claims_again_after_a_restart(self, tmp_path):
        vba.claim_keys(str(tmp_path), ALICE, (10, 1.0), lambda p, t: True)
        assert vba.claim_keys(str(tmp_path), ALICE, (11, 3.0), lambda p, t: True)

    def test_a_damaged_file_frees_the_keys(self, tmp_path):
        (tmp_path / vba.OWNER_FILE).write_text("{not json", encoding="utf-8")
        assert vba.claim_keys(str(tmp_path), BOB, (20, 2.0), lambda p, t: True)

    def test_take_overrides_a_running_holder(self, tmp_path):
        vba.claim_keys(str(tmp_path), ALICE, (10, 1.0), lambda p, t: True)
        vba.take_keys(str(tmp_path), BOB, (20, 2.0))
        assert _owner(str(tmp_path)) == BOB

    def test_release_empties_only_this_accounts_file(self, tmp_path):
        vba.claim_keys(str(tmp_path), ALICE, (10, 1.0), lambda p, t: True)
        vba.release_keys(str(tmp_path), BOB)
        assert _owner(str(tmp_path)) == ALICE
        vba.release_keys(str(tmp_path), ALICE)
        assert _owner(str(tmp_path)) is None


class TestAccountList:
    @pytest.mark.parametrize("content, expected", [
        ({"accessibility": {"virtual_buffer_enabled": True}}, True),
        ({"accessibility": {"virtual_buffer_enabled": False}}, False),
        ({"accessibility": {}}, False),
        ({"accessibility": None}, False),
        ("[]", False),
        ("{damaged", False),
    ])
    def test_another_accounts_saved_setting(self, tmp_path, content, expected):
        path = tmp_path / "settings.json"
        path.write_text(content if isinstance(content, str) else json.dumps(content),
                        encoding="utf-8")
        assert vba.settings_enable_buffer(str(path)) is expected

    def test_a_missing_settings_file_is_off(self, tmp_path):
        assert vba.settings_enable_buffer(str(tmp_path / "none.json")) is False

    def test_items_follow_the_accounts_menu_order(self):
        paired = [{"id": CARL, "name": "Carl"}, {"id": BOB, "name": "Bob"},
                  {"id": ALICE, "name": "Alice"}, {"id": "d" * 32, "name": "Dora"}]
        assert vba.buffer_accounts(paired, ALICE, [BOB, CARL]) == [
            (CARL, "Carl"), (BOB, "Bob"), (ALICE, "Alice")]


# ── the window side: several stub accounts ───────────────────────────────────

class _Registry:
    def __init__(self, root):
        self.root = root

    def data_dir_for(self, account_id):
        return os.path.join(self.root, account_id)

    def list_paired(self):
        return [{"id": a, "name": NAMES[a]} for a in (ALICE, BOB, CARL)]


class _World:
    """The running accounts, their shared folder and their settings files."""

    def __init__(self, root):
        self.root = str(root)
        self.global_dir = os.path.join(self.root, "global")
        os.makedirs(self.global_dir)
        self.windows = {}
        self.holder_alive = True

    def account(self, account_id, enabled=True, keys=None):
        if keys is None:
            keys = {"next_buffer": NEXT_BUFFER, "next_item": NEXT_ITEM}
        w = _AccountWindow(self, account_id, enabled, keys)
        self.windows[account_id] = w
        self.save(w)
        return w

    def save(self, w):
        folder = os.path.join(self.root, w.account_id)
        os.makedirs(folder, exist_ok=True)
        with open(os.path.join(folder, "settings.json"), "w", encoding="utf-8") as f:
            json.dump(w.settings, f)

    def close(self, w):
        w._shutting_down = True
        w._release_virtual_buffer_hotkeys()
        del self.windows[w.account_id]

    def owner(self):
        return _owner(self.global_dir)


class _AccountWindow(_Window):
    def __init__(self, world, account_id, enabled, keys):
        super().__init__(enabled=enabled, keys=keys)
        self.world = world
        self.global_dir = world.global_dir
        self.account_id = account_id
        self.account_name = NAMES[account_id]
        self.registry = _Registry(world.root)

    def _schedule_save_settings(self, delay=2.0):
        self.save_settings()  # written later, same outcome

    def save_settings(self):
        super().save_settings()
        self.world.save(self)

    def _other_running_account_ids(self):
        return [a for a in self.world.windows if a != self.account_id]

    def registered(self):
        """The keys this account's process holds with Windows."""
        return sorted(key for _manager, key in self._virtual_buffer_hotkey_managers.values())

    def press(self, action):
        self._on_virtual_buffer_key(action)


@pytest.fixture
def world(tmp_path, monkeypatch):
    w = _World(tmp_path)
    monkeypatch.setattr(accounts_module, "_own_identity", lambda: (os.getpid(), 1.0))
    monkeypatch.setattr(accounts_module, "_holder_alive", lambda pid, t: w.holder_alive)
    asked = w.asked = []

    def take(global_dir, account_id, buffer, timeout=1.0):
        asked.append((account_id, buffer))
        target = w.windows.get(account_id)
        return bool(target and target._ipc_virtual_buffer_take(buffer))

    monkeypatch.setattr(ipc, "request_virtual_buffer_take", take)

    class _Thread:
        def __init__(self, target, daemon=None, name=None):
            self.target = target

        def start(self):
            self.target()

    monkeypatch.setattr(accounts_module, "threading", types.SimpleNamespace(Thread=_Thread))
    monkeypatch.setattr(wx, "CallAfter", lambda fn, *args, **kwargs: fn(*args, **kwargs))
    for key, text in {"virtual_buffer_accounts": "Accounts",
                      "virtual_buffer_account_unavailable": "Could not switch to {account}"}.items():
        monkeypatch.setitem(window_tests._EN, key, text)
    return w


def _two_accounts(world, **bob):
    alice = world.account(ALICE)
    alice._sync_virtual_buffer_hotkeys()
    bob_window = world.account(BOB, **bob)
    bob_window._sync_virtual_buffer_hotkeys()
    return alice, bob_window


class TestWhoHoldsTheKeys:
    def test_one_account_holds_every_key_the_other_none(self, world):
        alice, bob = _two_accounts(world)
        assert alice.registered() == [NEXT_BUFFER, NEXT_ITEM]
        assert bob.registered() == []
        assert world.owner() == ALICE

    def test_without_a_shared_folder_the_account_holds_its_keys(self, world):
        single = _Window(keys={"next_buffer": NEXT_BUFFER})
        single._sync_virtual_buffer_hotkeys()
        assert [m.key for m in _Manager.created] == [NEXT_BUFFER]

    def test_an_account_with_no_key_bound_claims_nothing(self, world):
        alice = world.account(ALICE, keys={})
        alice._sync_virtual_buffer_hotkeys()
        bob = world.account(BOB)
        bob._sync_virtual_buffer_hotkeys()
        assert world.owner() == BOB
        assert bob.registered() == [NEXT_BUFFER, NEXT_ITEM]

    def test_a_crashed_holders_keys_go_to_the_next_account_that_syncs(self, world):
        alice, bob = _two_accounts(world)
        del world.windows[ALICE]          # killed: no shutdown ran
        world.holder_alive = False
        bob._sync_virtual_buffer_hotkeys()
        assert world.owner() == BOB
        assert bob.registered() == [NEXT_BUFFER, NEXT_ITEM]


class TestPassingTheKeysOn:
    def test_closing_the_holder_hands_them_to_another_account_silently(self, world):
        alice, bob = _two_accounts(world)
        alice_managers = [m for m, _key in alice._virtual_buffer_hotkey_managers.values()]
        world.close(alice)
        assert all(m.waited for m in alice_managers)   # free before Bob registers them
        assert alice.registered() == []
        assert bob.registered() == [NEXT_BUFFER, NEXT_ITEM]
        assert world.owner() == BOB
        assert world.asked == [(BOB, None)]
        assert bob.said == []

    def test_turning_the_buffer_off_in_the_holder_hands_them_over(self, world):
        alice, bob = _two_accounts(world)
        alice.settings["accessibility"]["virtual_buffer_enabled"] = False
        alice._sync_virtual_buffer_hotkeys()
        assert alice.registered() == []
        assert bob.registered() == [NEXT_BUFFER, NEXT_ITEM]
        assert world.owner() == BOB
        assert bob.said == []

    def test_turning_it_back_on_does_not_take_the_keys_back(self, world):
        alice, bob = _two_accounts(world)
        alice.settings["accessibility"]["virtual_buffer_enabled"] = False
        alice._sync_virtual_buffer_hotkeys()
        alice.settings["accessibility"]["virtual_buffer_enabled"] = True
        alice._sync_virtual_buffer_hotkeys()
        assert alice.registered() == []
        assert world.owner() == BOB

    def test_an_account_with_the_buffer_off_refuses_them_and_takes_them_later(self, world):
        alice, bob = _two_accounts(world, enabled=False)
        world.close(alice)
        assert world.asked == [(BOB, None)]
        assert bob.registered() == []
        assert world.owner() is None      # free for the next account to turn it on
        bob.settings["accessibility"]["virtual_buffer_enabled"] = True
        bob._sync_virtual_buffer_hotkeys()
        assert bob.registered() == [NEXT_BUFFER, NEXT_ITEM]

    def test_an_account_that_never_held_them_offers_nothing(self, world):
        alice, bob = _two_accounts(world)
        world.close(bob)
        assert world.asked == []
        assert world.owner() == ALICE


class TestAccountsBuffer:
    def test_hidden_while_only_one_account_has_the_buffer_on(self, world):
        alice, bob = _two_accounts(world, enabled=False)
        alice.press("next_buffer")
        assert alice._virtual_buffer_order() == ["messages"]
        assert alice.said == ["Messages, 3 items. m3"]

    def test_shown_first_with_two_accounts(self, world):
        alice, bob = _two_accounts(world)
        alice.press("next_item")
        assert alice._virtual_buffer_order() == ["accounts", "messages"]
        # The cursor starts on this account; the next item is Bob.
        assert alice.said == ["Bob"]

    def test_the_cursor_walks_the_accounts(self, world):
        alice, bob = _two_accounts(world)
        alice.press("next_item")
        alice.press("next_item")
        alice.press("previous_item")
        alice.press("first_item")
        assert alice.said == ["Bob", "Bottom. Bob", "Alice", "Top. Alice"]

    def test_it_takes_part_in_reordering(self, world):
        alice, bob = _two_accounts(world)
        alice.press("move_later")
        assert alice.settings["accessibility"]["virtual_buffer_order"][:2] == ["messages", "accounts"]
        assert alice.said == ["Accounts moved to position 2 of 2"]

    def test_leaving_it_on_this_account_stays_here(self, world):
        alice, bob = _two_accounts(world)
        alice.press("next_buffer")
        assert alice.said == ["Messages, 3 items. m3"]
        assert world.asked == []
        assert alice.registered() == [NEXT_BUFFER, NEXT_ITEM]


class TestHandoff:
    def test_leaving_accounts_on_another_account_moves_every_key_there(self, world):
        alice, bob = _two_accounts(world)
        alice.press("next_item")              # Bob
        alice.press("next_buffer")            # to Messages, in Bob's process
        assert world.asked == [(BOB, "messages")]
        assert alice.registered() == []
        assert bob.registered() == [NEXT_BUFFER, NEXT_ITEM]
        assert world.owner() == BOB
        assert alice.said == ["Bob"]
        assert bob.said == ["Bob. Messages, 3 items. m3"]
        assert bob._virtual_buffer_active_id() == "messages"

    def test_the_next_key_is_answered_by_the_new_account(self, world):
        alice, bob = _two_accounts(world)
        alice.press("next_item")
        alice.press("next_buffer")
        _Manager.created[-1].callback()       # Bob's next_item key, in Bob's Messages
        assert bob.said[-1] == "Bottom. m3"
        assert alice.said == ["Bob"]

    def test_a_press_queued_before_the_handoff_does_nothing_here(self, world):
        alice, bob = _two_accounts(world)
        alice.press("next_item")
        alice.press("next_buffer")
        alice.press("next_buffer")            # reached Alice's queue before her keys went
        assert alice.said == ["Bob"]
        assert world.asked == [(BOB, "messages")]

    def test_the_new_accounts_accounts_cursor_starts_on_itself(self, world):
        alice, bob = _two_accounts(world)
        alice.press("next_item")
        alice.press("next_buffer")
        bob.press("next_buffer")              # back to Accounts
        assert bob.said[-1] == "Accounts, 2 items. Bob"

    def test_leaving_toward_messages_lands_on_messages(self, world):
        alice, bob = _two_accounts(world)
        alice.press("next_item")
        alice.press("previous_buffer")        # wraps to Messages
        assert world.asked == [(BOB, "messages")]
        assert bob.said[-1].startswith("Bob. Messages, ")

    def test_the_answer_is_spoken_even_in_muted_mode(self, world):
        alice, bob = _two_accounts(world)
        bob.settings["accessibility"][vbs.SETTING_KEY] = vbs.MUTED
        alice.press("next_item")
        alice.press("next_buffer")
        assert bob.said == ["Bob. Messages, 3 items. m3"]
        assert bob.speak_output.options[-1] == {"interrupt": True, "even_in_background": True}

    def test_a_target_that_refuses_leaves_the_keys_here_and_says_so(self, world):
        alice, bob = _two_accounts(world)
        alice.press("next_item")
        bob.settings["general"] = {}          # Bob unbound its keys after the list was read
        alice.press("next_buffer")
        assert alice.said[-1] == "Could not switch to Bob"
        assert alice.registered() == [NEXT_BUFFER, NEXT_ITEM]
        assert world.owner() == ALICE
        assert bob.registered() == []

    def test_a_target_that_closed_leaves_the_keys_here(self, world):
        alice, bob = _two_accounts(world)
        alice.press("next_item")
        del world.windows[BOB]                # gone before the key reached it
        alice._virtual_buffer_refresh_accounts = lambda: None   # the list still shows Bob
        alice.press("next_buffer")
        assert alice.said[-1] == "Could not switch to Bob"
        assert alice.registered() == [NEXT_BUFFER, NEXT_ITEM]


class TestChatKeysInAccounts:
    def test_a_chat_key_on_another_account_hands_the_keys_to_it(self, world):
        alice, bob = _two_accounts(world)
        alice.press("next_item")              # Bob
        alice.press("next_chat")
        assert world.asked == [(BOB, "messages")]
        assert world.owner() == BOB
        assert bob.said == ["Bob. Messages, 3 items. m3"]
        assert alice.said == ["Bob"]          # Alice's chats did not move
        assert alice._virtual_buffer_pending_jid is None
        assert alice.conversations_panel.conversations_list.focused == 0

    def test_on_this_account_it_walks_this_accounts_chats(self, world):
        alice, bob = _two_accounts(world)
        alice.press("next_item")              # Bob
        alice.press("previous_item")          # back on Alice
        alice.press("next_chat")
        assert world.asked == []
        assert alice.said[-1] == "Bia, 1 unread"
        assert alice._virtual_buffer_pending_jid == "Bia@s.whatsapp.net"


# ── the keys follow "use the same shortcuts in every account" ───────────────

NB = vb.hotkey_setting_key("next_buffer")
NI = vb.hotkey_setting_key("next_item")
SHARED_NEXT_BUFFER = (0x22, 3)
SHARED_NEXT_ITEM = (0x23, 3)
OWN_NEXT_BUFFER = (0x24, 3)


def _key(pair):
    return {"vk": pair[0], "mod": pair[1]}


class TestKeyHome:
    def test_shared_keys_are_only_the_installs(self):
        general = {NB: _key(OWN_NEXT_BUFFER), NI: _key(NEXT_ITEM), "global_hotkey": 1}
        install = {NB: _key(SHARED_NEXT_BUFFER), "language": "pt-BR"}
        effective = vba.effective_general(general, install, True)
        assert effective[NB] == _key(SHARED_NEXT_BUFFER)
        assert effective[NI] == vba.UNBOUND         # never set in the install: unbound
        assert effective["global_hotkey"] == 1
        assert "language" not in effective

    def test_unshared_keys_are_the_accounts(self):
        general = {NB: _key(OWN_NEXT_BUFFER)}
        assert vba.effective_general(general, {NB: _key(SHARED_NEXT_BUFFER)}, False) is general

    @pytest.mark.parametrize("before, after, expected", [
        (True, True, ({NI: "new"}, {})),                     # only the change, to the install
        (False, True, ({NI: "new"}, {})),                    # checking: the install's from now on
        (False, False, ({}, {NI: "new"})),
        (True, False, ({}, {**dict.fromkeys(HOTKEY_SETTING_KEYS, vba.UNBOUND),
                            NB: "install", NI: "new"})),     # unchecking keeps what it answered to
    ])
    def test_where_keys_set_in_settings_go(self, before, after, expected):
        install = {NB: "install", NI: "install", "language": "pt-BR"}
        assert vba.route_keys({NI: "new"}, install, before, after) == expected


@pytest.fixture
def shared_world(world, monkeypatch):
    """Both accounts reading the install's keys from a real app.json."""
    from app_settings import AppSettings
    app = AppSettings(world.global_dir)
    app.set(vba.INSTALL_KEY, {NB: _key(SHARED_NEXT_BUFFER), NI: _key(SHARED_NEXT_ITEM)})
    world.app = app
    real_account = world.account

    def account(account_id, **kwargs):
        w = real_account(account_id, **kwargs)
        w._app_settings = app
        return w

    world.account = account
    resynced = world.resynced = []

    def resync(global_dir, account_id, timeout=1.0):
        resynced.append(account_id)
        target = world.windows.get(account_id)
        if target:
            target._ipc_virtual_buffer_resync()
        return bool(target)

    monkeypatch.setattr(ipc, "request_virtual_buffer_resync", resync)
    return world


def _hand_to_bob(alice):
    alice.press("next_item")              # Bob
    alice.press("next_buffer")            # to Messages, in Bob's process


class TestSharedKeys:
    def test_every_sharing_account_answers_to_the_installs_keys(self, shared_world):
        alice, bob = _two_accounts(shared_world, keys={"next_buffer": OWN_NEXT_BUFFER,
                                                        "next_item": NEXT_ITEM})
        assert alice.registered() == [SHARED_NEXT_BUFFER, SHARED_NEXT_ITEM]
        _hand_to_bob(alice)
        assert bob.registered() == [SHARED_NEXT_BUFFER, SHARED_NEXT_ITEM]

    def test_an_account_that_does_not_share_keeps_its_own(self, shared_world):
        from core.shared_shortcuts import SHARED_FLAG
        alice, bob = _two_accounts(shared_world, keys={"next_buffer": OWN_NEXT_BUFFER,
                                                        "next_item": NEXT_ITEM})
        bob.settings["general"][SHARED_FLAG] = False
        _hand_to_bob(alice)
        assert bob.registered() == [OWN_NEXT_BUFFER, NEXT_ITEM]

    def test_a_key_set_in_another_account_reaches_the_holder(self, shared_world):
        alice, bob = _two_accounts(shared_world)
        bob.save_virtual_buffer_keys({NB: _key(OWN_NEXT_BUFFER)}, True)
        assert shared_world.resynced == [ALICE]
        assert alice.registered() == [SHARED_NEXT_ITEM, OWN_NEXT_BUFFER]
        assert shared_world.app.get(vba.INSTALL_KEY)[NI] == _key(SHARED_NEXT_ITEM)
        assert bob.settings["general"][NB] == _key(NEXT_BUFFER)   # its own untouched

    def test_the_holder_setting_a_key_tells_the_others(self, shared_world):
        alice, bob = _two_accounts(shared_world)
        alice.save_virtual_buffer_keys({NB: _key(OWN_NEXT_BUFFER)}, True)
        assert shared_world.resynced == [BOB]    # its own settings apply syncs it

    def test_an_account_with_no_key_yet_claims_a_new_install_key(self, shared_world):
        shared_world.app.set(vba.INSTALL_KEY, {})
        alice, bob = _two_accounts(shared_world)
        assert alice.registered() == [] and bob.registered() == []
        bob.save_virtual_buffer_keys({NB: _key(OWN_NEXT_BUFFER)}, True)
        assert shared_world.resynced == [ALICE]
        assert alice.registered() == [OWN_NEXT_BUFFER]

    def test_an_unbound_shared_key_stays_unbound(self, shared_world):
        alice, bob = _two_accounts(shared_world)
        bob.save_virtual_buffer_keys({NI: {"vk": 0, "mod": 0}}, True)
        assert alice.registered() == [SHARED_NEXT_BUFFER]

    def test_unchecking_keeps_the_keys_it_answered_to(self, shared_world):
        from core.shared_shortcuts import SHARED_FLAG
        alice, bob = _two_accounts(shared_world)
        bob.settings["general"][SHARED_FLAG] = False
        bob.save_virtual_buffer_keys({}, True)
        assert bob.settings["general"][NB] == _key(SHARED_NEXT_BUFFER)
        assert bob.settings["general"][NI] == _key(SHARED_NEXT_ITEM)
        assert shared_world.resynced == []

    def test_an_unreadable_install_falls_back_to_the_accounts_own(self, shared_world):
        alice = shared_world.account(ALICE)
        with open(os.path.join(shared_world.global_dir, "app.json"), "w", encoding="utf-8") as f:
            f.write("{not json")
        alice._sync_virtual_buffer_hotkeys()
        assert alice.registered() == [NEXT_BUFFER, NEXT_ITEM]

    def test_a_locked_install_keeps_the_last_keys_read(self, shared_world):
        from coord_locks import LockTimeout
        alice = shared_world.account(ALICE)
        alice._sync_virtual_buffer_hotkeys()
        real = alice._app_settings

        def locked(key, strict=False):
            raise LockTimeout("busy")

        alice._app_settings = types.SimpleNamespace(
            get_strict=locked, get_snapshot=locked, update=real.update)
        alice._sync_virtual_buffer_hotkeys()
        assert alice.registered() == [SHARED_NEXT_BUFFER, SHARED_NEXT_ITEM]

    def test_the_ipc_thread_never_waits_on_the_lock(self, shared_world):
        alice = shared_world.account(ALICE)
        asked = []
        real = alice._app_settings

        def snapshot(key, strict=False):
            asked.append(strict)
            return real.get_strict(key)

        def blocking(key):
            raise AssertionError("the IPC thread waited on app.json")

        alice._app_settings = types.SimpleNamespace(get_strict=blocking, get_snapshot=snapshot)
        assert alice._virtual_buffer_bound_keys(wait=False)
        assert asked == [True]

    def test_the_saver_answers_to_what_it_wrote_even_while_locked(self, shared_world):
        from coord_locks import LockTimeout
        alice, bob = _two_accounts(shared_world)
        real = bob._app_settings

        def locked(key, strict=False):
            raise LockTimeout("busy")

        bob._app_settings = types.SimpleNamespace(
            get_strict=locked, get_snapshot=locked, update=real.update)
        bob.save_virtual_buffer_keys({NB: _key(OWN_NEXT_BUFFER)}, True)
        assert bob._virtual_buffer_key_settings()[NB] == _key(OWN_NEXT_BUFFER)

    def test_unchecking_with_an_unreadable_install_saves_nothing_and_says_so(self, shared_world):
        from core.shared_shortcuts import SHARED_FLAG
        bob = shared_world.account(BOB)
        said = []
        bob.output = lambda text, interrupt=False: said.append(text)
        bob.i18n = types.SimpleNamespace(t=lambda key: key)
        with open(os.path.join(shared_world.global_dir, "app.json"), "w", encoding="utf-8") as f:
            f.write("{not json")
        bob.settings["general"][SHARED_FLAG] = False
        assert bob.save_virtual_buffer_keys({NI: _key(OWN_NEXT_BUFFER)}, True) is False
        assert bob.settings["general"][NI] == _key(NEXT_ITEM)
        assert said == ["shortcuts_shared_save_failed"]

    def test_imported_keys_go_to_the_install_while_shared(self, shared_world):
        alice, bob = _two_accounts(shared_world)
        bob._route_imported_virtual_buffer_keys(
            {"general": {NB: _key(OWN_NEXT_BUFFER)}}, [], True, {NB: _key(OWN_NEXT_BUFFER)})
        assert shared_world.app.get(vba.INSTALL_KEY)[NB] == _key(OWN_NEXT_BUFFER)
        assert alice.registered() == [SHARED_NEXT_ITEM, OWN_NEXT_BUFFER]
        assert bob.settings["general"][NB] == _key(NEXT_BUFFER)   # its own untouched

    def test_an_import_is_merged_against_the_keys_answered_to(self, shared_world):
        bob = shared_world.account(BOB)
        view = bob._virtual_buffer_import_view()
        assert view["general"][NB] == _key(SHARED_NEXT_BUFFER)
        merged = {"general": {**view["general"], NI: _key(OWN_NEXT_BUFFER)}}
        answered = bob._split_imported_virtual_buffer_keys(merged)
        assert answered[NI] == _key(OWN_NEXT_BUFFER)
        assert answered[NB] == _key(SHARED_NEXT_BUFFER)
        assert merged["general"][NB] == _key(NEXT_BUFFER)          # back to its own
        assert merged["general"][NI] == _key(NEXT_ITEM)

    def test_an_import_with_no_buffer_key_changes_nothing(self, shared_world):
        alice, bob = _two_accounts(shared_world)
        bob._route_imported_virtual_buffer_keys({"general": {"language": "en-US"}}, [], True, {})
        assert shared_world.resynced == []
        assert shared_world.app.get(vba.INSTALL_KEY)[NB] == _key(SHARED_NEXT_BUFFER)
