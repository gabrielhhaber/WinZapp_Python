"""The Neonize bridge's port can be chosen (Settings > Advanced), like WPPConnect's.

Until now the client forced 6300: another program on it, or two copies of
WinZapp side by side (portable and installed), left the bridge unable to bind and
the app offline with nothing said. The bridge always took --port; only the
client pinned it. The port is the same per-account fixed-port box as the
WPPConnect one and applies the next time WinZapp starts.

The risk of a movable port is a second bridge on the same data: a bridge that
is still running (another account keeps it up) on the old port while the new
port is closed. start() refuses that (FAIL_OTHER_PORT) instead of spawning.
"""

import os

from core import connection_engine as engines
from core import neonize_bridge_process as nb


class _Proc:
    def __init__(self, pid=900, exits=None):
        self.pid, self._exits, self.returncode = pid, exits, exits

    def poll(self):
        return self._exits


def _bridge(tmp_path):
    root = tmp_path / "neonize_bridge"
    python = nb.venv_python(str(root))
    os.makedirs(os.path.dirname(python))
    with open(python, "w") as stream:
        stream.write("")
    (root / "server.py").write_text("")
    return str(root)


def _says(pid=900, ppid=1):
    return lambda port: {"installation_id": "", "instance_id": "",
                         "protocol_version": 1, "pid": pid, "ppid": ppid}


def _handle(bridge, port, *, is_open, alive=lambda pid: False, spawned=None,
            proc=None, identity=None, my_pid=100):
    spawned = [] if spawned is None else spawned

    def start_process(cmd, env, cwd, output=None):
        spawned.append(cmd)
        if callable(getattr(is_open, "opened_by_spawn", None)):
            is_open.opened_by_spawn()
        return proc or _Proc()

    clock = iter(range(0, 10_000))
    return nb.NeonizeBridge(
        bridge, port, is_open=lambda p: is_open(), alive=alive,
        created=lambda pid: f"t{pid}", rotate=lambda path: False,
        start_process=start_process, kill=lambda pid: None, sleep=lambda s: None,
        clock=lambda: next(clock), my_pid=my_pid, identity=identity or _says(),
        shutdown=lambda port, secret: False,
        node_listeners=lambda port: [], node_users=lambda pid: [])


class _OpensWhenSpawned:
    """A port that is closed until the bridge is spawned."""

    def __init__(self):
        self.up = False

    def __call__(self):
        return self.up

    def opened_by_spawn(self):
        self.up = True


def _write_running_bridge(bridge, port=None):
    """What a running bridge left behind: bridge.pid for pid 900 and, when it
    knows its port, bridge.port."""
    run = nb.run_dir(bridge)
    os.makedirs(run, exist_ok=True)
    with open(os.path.join(run, nb.BRIDGE_PID_FILE), "w", encoding="utf-8") as stream:
        stream.write("900\nt900")
    if port is not None:
        with open(os.path.join(run, nb.BRIDGE_PORT_FILE), "w", encoding="utf-8") as stream:
            stream.write(str(port))


class TestTheEngineAddress:
    def test_default_port_is_6300(self):
        assert engines.fixed_address(engines.NEONIZE)[2] == 6300
        assert engines.NEONIZE_PORT == 6300

    def test_a_chosen_port_replaces_it(self):
        assert engines.fixed_address(engines.NEONIZE, 7100) == (
            engines.NEONIZE_SERVER, engines.NEONIZE_WS_SERVER, 7100)

    def test_other_engines_stay_with_their_own_port(self):
        assert engines.fixed_address(engines.WPPCONNECT, 7100) is None
        assert engines.fixed_address(engines.CUSTOM, 7100) is None

    def test_neonize_port_reads_the_install_wide_key(self):
        assert engines.neonize_port({"connection": {"neonize_port": 7100}}) == 7100

    def test_neonize_port_without_a_choice_is_the_default(self):
        assert engines.neonize_port({}) == 6300
        assert engines.neonize_port({"connection": {}}) == 6300
        assert engines.neonize_port({"connection": {"neonize_port": 0}}) == 6300

    def test_neonize_port_ignores_a_port_that_is_not_valid(self):
        assert engines.neonize_port({"connection": {"neonize_port": 80}}) == 6300
        assert engines.neonize_port({"connection": {"neonize_port": "x"}}) == 6300
        assert engines.neonize_port({"connection": {"neonize_port": True}}) == 6300
        assert engines.neonize_port({"connection": "rubbish"}) == 6300

    def test_the_per_account_wpp_port_does_not_move_the_bridge(self):
        """The bridge is one process for every account: advanced.local_api_port
        is each account's own Node port and says nothing about it."""
        assert engines.neonize_port({"advanced": {"local_api_port": 7100}}) == 6300

    def test_two_accounts_with_different_node_ports_share_the_bridge_port(self):
        first = {"advanced": {"local_api_port": 7100}, "connection": {"neonize_port": 7300}}
        second = {"advanced": {"local_api_port": 7200}, "connection": {"neonize_port": 7300}}
        assert engines.neonize_port(first) == engines.neonize_port(second) == 7300

    def test_the_key_is_install_wide_and_has_a_default(self):
        from app_settings import _CONNECTION_GLOBAL, _DEFAULTS
        from core.utils import DEFAULT_SETTINGS
        assert engines.NEONIZE_PORT_KEY in _CONNECTION_GLOBAL
        assert _DEFAULTS[engines.NEONIZE_PORT_KEY] == 0
        assert DEFAULT_SETTINGS["connection"][engines.NEONIZE_PORT_KEY] == 0

    def test_the_key_is_not_carried_by_a_settings_export(self):
        from core import settings_transfer
        assert ("connection", engines.NEONIZE_PORT_KEY) in settings_transfer.EXCLUDED_KEYS


class TestTheStartupDeleterUsesTheInstallPort:
    def _deleter(self, tmp_path, monkeypatch, port):
        import app_settings
        from core import neonize_bridge_process as bridge
        from core import neonize_session_data as data
        app = app_settings.AppSettings(str(tmp_path))
        app.set("wpp_engine", engines.NEONIZE)
        if port is not None:
            app.set("neonize_port", port)
        seen = {}
        monkeypatch.setattr(bridge, "read_secret", lambda directory: "secret")
        monkeypatch.setattr(bridge, "bridge_dir", lambda: str(tmp_path))
        monkeypatch.setattr(bridge, "port_open", lambda p, *a, **k: seen.setdefault("port", p) or True)
        monkeypatch.setattr(data, "bridge_deleter",
                            lambda url, secret: seen.setdefault("url", url) or (lambda name: True))
        assert data.startup_deleter(str(tmp_path)) is not None
        return seen

    def test_the_chosen_port(self, tmp_path, monkeypatch):
        seen = self._deleter(tmp_path, monkeypatch, 7300)
        assert seen["port"] == 7300 and seen["url"].endswith(":7300")

    def test_the_default_port_when_none_was_chosen(self, tmp_path, monkeypatch):
        seen = self._deleter(tmp_path, monkeypatch, None)
        assert seen["port"] == 6300 and seen["url"].endswith(":6300")


class TestTheBridgeStartsOnTheChosenPort:
    def test_the_command_gets_the_port(self, tmp_path):
        cmd = nb.command(_bridge(tmp_path), 7100)
        assert cmd[cmd.index("--port") + 1] == "7100"

    def test_the_port_is_recorded_for_the_next_client(self, tmp_path):
        bridge = _bridge(tmp_path)
        port_open = _OpensWhenSpawned()
        handle = _handle(bridge, 7100, is_open=port_open, proc=_Proc(900),
                         alive=lambda pid: pid == 900)
        assert handle.start() is True
        assert nb._read_port_file(handle._port_file) == 7100

    def test_without_a_port_file_a_bridge_is_on_the_default_port(self, tmp_path):
        assert nb._read_port_file(str(tmp_path / "missing")) == nb.PORT

    def test_a_port_file_with_rubbish_is_the_default_port(self, tmp_path):
        path = tmp_path / "bridge.port"
        path.write_text("not a port")
        assert nb._read_port_file(str(path)) == nb.PORT
        path.write_text("99999")
        assert nb._read_port_file(str(path)) == nb.PORT


class TestNoSecondBridgeOnTheSameData:
    def test_a_bridge_on_another_port_is_not_duplicated(self, tmp_path):
        bridge, spawned = _bridge(tmp_path), []
        _write_running_bridge(bridge, port=6300)
        handle = _handle(bridge, 7100, is_open=lambda: False, spawned=spawned,
                         alive=lambda pid: pid == 900)
        assert handle.start() is False
        assert spawned == []
        assert handle.failure == nb.FAIL_OTHER_PORT
        assert handle.running_port == 6300

    def test_an_older_bridge_with_no_port_file_counts_as_the_default_port(self, tmp_path):
        bridge, spawned = _bridge(tmp_path), []
        _write_running_bridge(bridge)               # started before the port could change
        handle = _handle(bridge, 7100, is_open=lambda: False, spawned=spawned,
                         alive=lambda pid: pid == 900)
        assert handle.start() is False and spawned == []
        assert handle.running_port == nb.PORT

    def test_a_dead_bridge_is_replaced_on_the_new_port(self, tmp_path):
        bridge, spawned = _bridge(tmp_path), []
        _write_running_bridge(bridge, port=6300)    # stale: the process is gone
        port_open = _OpensWhenSpawned()
        handle = _handle(bridge, 7100, is_open=port_open, spawned=spawned,
                         proc=_Proc(901), alive=lambda pid: pid == 901,
                         identity=_says(pid=901))
        assert handle.start() is True
        assert len(spawned) == 1 and handle.failure == ""

    def test_a_pid_that_is_another_process_now_is_not_our_bridge(self, tmp_path):
        bridge, spawned = _bridge(tmp_path), []
        _write_running_bridge(bridge, port=6300)
        port_open = _OpensWhenSpawned()
        handle = _handle(bridge, 7100, is_open=port_open, spawned=spawned,
                         proc=_Proc(901), alive=lambda pid: pid in (900, 901),
                         identity=_says(pid=901))
        handle._created = lambda pid: "recycled" if pid == 900 else f"t{pid}"
        assert handle.start() is True and len(spawned) == 1

    def test_the_same_port_is_not_a_conflict(self, tmp_path):
        bridge = _bridge(tmp_path)
        _write_running_bridge(bridge, port=7100)
        up = {"open": True}
        handle = _handle(bridge, 7100, is_open=lambda: up["open"],
                         alive=lambda pid: pid == 900)
        assert handle.start() is True and handle.failure == ""


class TestAPortTakenByAnotherProgram:
    def test_a_stranger_on_the_port_is_reported_as_busy(self, tmp_path):
        bridge = _bridge(tmp_path)
        handle = _handle(bridge, 7100, is_open=lambda: True, identity=lambda port: None)
        assert handle.start() is False
        assert handle.failure == nb.FAIL_PORT_BUSY

    def test_losing_the_bind_to_a_stranger_is_reported_as_busy(self, tmp_path):
        bridge = _bridge(tmp_path)
        port_open = _OpensWhenSpawned()
        handle = _handle(bridge, 7100, is_open=port_open, proc=_Proc(900, exits=1))
        assert handle.start() is False
        assert handle.failure == nb.FAIL_PORT_BUSY

    def test_another_cause_leaves_no_port_failure(self, tmp_path):
        handle = _handle(str(tmp_path / "no_bridge_here"), 7100, is_open=lambda: False)
        assert handle.start() is False
        assert handle.failure == ""
