"""A taken port does not leave the Neonize engine offline.

A second copy of WinZapp, set up from scratch beside one that was running, tried
to start its bridge on 6300, found the other copy's bridge there and gave up with
"WinZapp could not start the Neonize bridge". The bridge now starts on the next
free port, and everything that talks to it follows.
"""

import inspect
import os
from types import SimpleNamespace

import pytest

from core import connection_engine as engines
from core import neonize_bridge_process as nb
from main_window import neonize_bridge as mixin_module
from main_window.connection import ConnectionMixin
from main_window.neonize_bridge import NeonizeBridgeMixin


class _Machine:
    """Which ports have a listener, and what each one is."""

    def __init__(self, tmp_path, listeners=None, secret=False):
        root = tmp_path / "neonize_bridge"
        python = nb.venv_python(str(root))
        os.makedirs(os.path.dirname(python))
        open(python, "w").close()
        (root / "server.py").write_text("")
        self.bridge = str(root)
        if secret:
            os.makedirs(nb.data_dir(self.bridge))
            with open(os.path.join(nb.data_dir(self.bridge), nb.SECRET_FILE), "w") as stream:
                stream.write("mine")
        #: port -> pid of the bridge listening there
        self.listeners = dict(listeners or {})
        self.alive, self.spawned, self.answers = set(), [], {}
        self.on_lock, self.shutdowns, self.killed = None, [], []
        self.spawn_exits = False

    def running_bridge(self, pid, port):
        os.makedirs(nb.run_dir(self.bridge), exist_ok=True)
        for name, text in ((nb.BRIDGE_PID_FILE, f"{pid}\nt{pid}"), (nb.BRIDGE_PORT_FILE, str(port))):
            with open(os.path.join(nb.run_dir(self.bridge), name), "w") as stream:
                stream.write(text)
        self.alive.add(pid)

    def handle(self, port=6300, my_pid=100):
        def start_process(cmd, env, cwd, output=None):
            chosen = int(cmd[cmd.index("--port") + 1])
            self.spawned.append(chosen)
            if not self.spawn_exits:
                self.listeners[chosen] = 900
                self.alive.add(900)
            code = 1 if self.spawn_exits else None
            return SimpleNamespace(pid=900, returncode=code, poll=lambda: code)

        machine = self

        class Lock:
            def __init__(self, run):
                pass

            def __enter__(self):
                if machine.on_lock:            # the holder finishes while we wait
                    machine.on_lock()

            def __exit__(self, *exc):
                return False

        def shutdown(port, secret):
            self.shutdowns.append(port)
            self.alive.clear()
            return True

        clock = iter(range(0, 10_000))
        return nb.NeonizeBridge(
            self.bridge, port, is_open=lambda p: p in self.listeners,
            alive=lambda pid: pid in self.alive, created=lambda pid: f"t{pid}",
            rotate=lambda path: False, start_process=start_process, kill=self.killed.append,
            lock=Lock,
            sleep=lambda s: None, clock=lambda: next(clock), my_pid=my_pid,
            identity=lambda p: {"protocol_version": 1, "pid": self.listeners.get(p, 0),
                                "ppid": 1, "installation_id": ""},
            shutdown=shutdown, node_listeners=lambda p: [],
            node_users=lambda pid: [], is_free=lambda p: p not in self.listeners,
            accepted=lambda p, secret: self.answers.get(p, True))


def test_another_installs_bridge_on_the_port_moves_ours_to_the_next_one(tmp_path):
    machine = _Machine(tmp_path, listeners={6300: 555})
    handle = machine.handle()
    assert handle.start() is True
    assert handle.port == 6301 and handle.moved_from == 6300
    assert machine.spawned == [6301] and handle.failure == ""
    assert nb._read_port_file(handle._port_file) == 6301


def test_a_free_port_is_used_as_it_is(tmp_path):
    machine = _Machine(tmp_path)
    handle = machine.handle()
    assert handle.start() is True
    assert handle.port == 6300 and handle.moved_from == 0


def test_busy_ports_are_skipped(tmp_path):
    machine = _Machine(tmp_path, listeners={6300: 555, 6301: 556})
    handle = machine.handle()
    assert handle.start() is True and handle.port == 6302


def test_the_other_accounts_join_the_bridge_where_it_moved(tmp_path):
    machine = _Machine(tmp_path, listeners={6300: 555})
    assert machine.handle(my_pid=100).start() is True
    second = machine.handle(my_pid=101)
    assert second.start() is True
    assert second.port == 6301 and second.moved_from == 0
    assert machine.spawned == [6301]                      # one bridge for the install


def test_a_bridge_left_on_another_port_is_joined_when_the_default_is_free(tmp_path):
    machine = _Machine(tmp_path, listeners={6301: 900})
    machine.running_bridge(900, 6301)
    handle = machine.handle()
    assert handle.start() is True
    assert handle.port == 6301 and machine.spawned == []


def test_our_own_bridge_that_does_not_answer_is_never_duplicated(tmp_path):
    machine = _Machine(tmp_path, listeners={6300: 555})
    machine.running_bridge(900, 6300)       # alive, but the listener is not it
    handle = machine.handle()
    assert handle.start() is False
    assert machine.spawned == [] and handle.failure == nb.FAIL_PORT_BUSY


def test_a_stranger_that_refuses_our_secret_is_not_taken_for_our_bridge(tmp_path):
    """A second install that ran once has a secret of its own: the other
    install's bridge on 6300 has the right shape but answers 401 to it."""
    machine = _Machine(tmp_path, listeners={6300: 555}, secret=True)
    machine.answers[6300] = False
    handle = machine.handle()
    assert handle.start() is True and handle.port == 6301


def test_a_bridge_started_by_hand_that_takes_our_secret_is_used(tmp_path):
    machine = _Machine(tmp_path, listeners={6300: 555}, secret=True)
    handle = machine.handle()
    assert handle.start() is True
    assert handle.port == 6300 and machine.spawned == []


def test_a_failed_start_on_the_free_port_reports_the_taken_one(tmp_path):
    machine = _Machine(tmp_path, listeners={6300: 555})
    machine.spawn_exits = True
    handle = machine.handle()
    assert handle.start() is False
    assert handle.port == 6300 and handle.failure == ""   # not the port's fault
    assert machine.spawned == [6301]                      # one try, not fifty


def test_a_bridge_that_gives_no_answer_about_the_secret_is_left_alone(tmp_path):
    machine = _Machine(tmp_path, listeners={6300: 555}, secret=True)
    machine.answers[6300] = None
    handle = machine.handle()
    assert handle.start() is False
    assert machine.spawned == []          # no second bridge on what may be our data


@pytest.mark.parametrize("default_port_still_taken", [True, False])
def test_an_account_waits_for_the_bridge_another_one_is_starting(tmp_path,
                                                                 default_port_still_taken):
    """bridge.pid and bridge.port are written, the port is not open yet."""
    machine = _Machine(tmp_path, listeners={6300: 555} if default_port_still_taken else {})
    machine.running_bridge(900, 6301)
    machine.on_lock = lambda: machine.listeners.update({6301: 900})
    handle = machine.handle(my_pid=101)
    assert handle.start() is True
    assert handle.port == 6301 and machine.spawned == []


def test_a_bridge_started_elsewhere_while_waiting_for_the_lock_is_joined(tmp_path):
    """The other account was about to spawn on 6301, with nothing written yet,
    and whatever held 6300 closed: no second bridge on the free 6300."""
    machine = _Machine(tmp_path)

    def other_account_finishes():
        machine.running_bridge(900, 6301)
        machine.listeners[6301] = 900

    machine.on_lock = other_account_finishes
    handle = machine.handle(my_pid=101)
    assert handle.start() is True
    assert handle.port == 6301 and machine.spawned == []


def test_a_rejected_key_also_revives_the_bridge():
    """Another install's bridge on the port ours left answers 401, not an error."""
    source = inspect.getsource(ConnectionMixin.check_wa_connection_http)
    branch = source[source.index("(401, 403)"):source.index("_handle_local_auth_rejected")]
    assert "_revive_neonize_bridge" in branch


def test_the_last_one_out_asks_the_bridge_where_it_is(tmp_path):
    """A handle left on the old port must not send the shutdown there and then
    kill the bridge."""
    machine = _Machine(tmp_path, listeners={6300: 555}, secret=True)
    machine.running_bridge(900, 6301)
    assert machine.handle(port=6300).stop() is True
    assert machine.shutdowns == [6301] and machine.killed == []


def test_the_running_port_is_the_recorded_one_only_while_our_bridge_lives(tmp_path, monkeypatch):
    machine = _Machine(tmp_path)
    machine.running_bridge(900, 6301)
    monkeypatch.setattr(nb, "recorded_bridge_pid", lambda *a, **k: 900)
    assert nb.running_port(6300, machine.bridge) == 6301
    monkeypatch.setattr(nb, "recorded_bridge_pid", lambda *a, **k: 0)
    assert nb.running_port(6300, machine.bridge) == 6300


# ── the client following the bridge ──────────────────────────────────────────

def _window(saved=6300, wpp_port=6300, ws=None):
    window = SimpleNamespace(wpp_port=wpp_port, ws=ws,
                             settings={"connection": {"wpp_port": saved}}, saves=[])
    window.save_settings = lambda: window.saves.append(1)
    window.connect_websocket = lambda: None
    return window


def test_a_move_from_a_port_nobody_chose_is_silent(monkeypatch):
    """A bridge already moved to 6301 that has to move again."""
    assert _follow(_window(saved=6301, wpp_port=6301), 6302, 6301, monkeypatch) == []


def _follow(window, port, moved_from, monkeypatch):
    notices = []
    monkeypatch.setattr(mixin_module, "port_notice",
                        lambda w, key, **values: notices.append((key, values)))
    NeonizeBridgeMixin._follow_bridge_port(
        window, SimpleNamespace(port=port, moved_from=moved_from))
    return notices


def test_the_client_uses_and_saves_the_bridges_port(monkeypatch):
    window = _window()
    assert _follow(window, 6301, 6300, monkeypatch) == []      # the default moved: silent
    assert window.wpp_port == 6301
    assert window.settings["connection"]["wpp_port"] == 6301 and window.saves == [1]


def test_a_chosen_port_that_was_taken_is_said(monkeypatch):
    window = _window(saved=7100, wpp_port=7100)
    window.settings["connection"]["neonize_port"] = 7100
    assert _follow(window, 7101, 7100, monkeypatch) == [
        ("wpp_fixed_port_busy_message", {"port": 7100})]


def test_a_port_saved_by_an_earlier_run_is_put_back(monkeypatch):
    window = _window(saved=6301)
    _follow(window, 6300, 0, monkeypatch)
    assert window.settings["connection"]["wpp_port"] == 6300


def test_nothing_is_saved_when_nothing_moved(monkeypatch):
    window = _window()
    _follow(window, 6300, 0, monkeypatch)
    assert window.saves == []


def test_the_settings_dialog_keeps_the_port_in_use():
    window = SimpleNamespace(wpp_engine=engines.NEONIZE,
                             neonize_bridge=SimpleNamespace(port=6301))
    assert engines.port_in_use(window, 6300) == 6301
    window.neonize_bridge = None
    assert engines.port_in_use(window, 6300) == 6300
    other = SimpleNamespace(wpp_engine=engines.WPPCONNECT,
                            neonize_bridge=SimpleNamespace(port=6301))
    assert engines.port_in_use(other, 6300) == 6300
