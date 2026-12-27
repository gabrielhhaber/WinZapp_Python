"""core/engine_census.py: the engine's processes, measured every census.

Node (WPPConnect) and its Chrome run at normal priority with a heap of up to
4 GB; on a small machine they can push Windows into paging or take the CPU
from the UI. Lowering their priority would also slow calls, whose media run
in that Chrome, so the census measures them first.
"""

import os

from core import engine_census, ui_census

ROOT = os.path.abspath(os.path.join(os.sep, "apps", "WinZapp"))


def _image(table):
    return lambda pid: table.get(pid)


class TestWhichProcessesAreTheEngine:
    rows = [
        (10, 1),     # WinZapp itself
        (11, 10),    # Node it started (its folder)
        (12, 11),    # Chrome under Node (elsewhere)
        (13, 12),    # a Chrome renderer
        (20, 10),    # the Neonize bridge from its own virtual environment
        (21, 20),    # the bridge's real Python
        (30, 1),     # an unrelated program
        (40, 1),     # a Node shared from another account's WinZapp
        (41, 40),    # its Chrome
    ]
    images = {
        10: os.path.join(ROOT, "WinZapp.exe"),
        11: os.path.join(ROOT, "node", "node.exe"),
        12: os.path.join(os.sep, "cache", "chrome.exe"),
        13: os.path.join(os.sep, "cache", "chrome.exe"),
        20: os.path.join(os.sep, "src", "bridge", "python.exe"),
        21: os.path.join(os.sep, "py", "python.exe"),
        30: os.path.join(os.sep, "Programs", "editor.exe"),
        40: os.path.join(ROOT, "node", "node.exe"),
        41: os.path.join(os.sep, "cache", "chrome.exe"),
    }

    def test_children_and_folder_processes_count_winzapp_and_others_do_not(self):
        pids = engine_census.engine_pids(self.rows, _image(self.images), ROOT, {10})
        assert pids == {11, 12, 13, 20, 21, 40, 41}

    def test_a_parent_loop_from_reused_pids_ends(self):
        rows = [(1, 2), (2, 1)]
        assert engine_census.engine_pids(rows, _image({}), ROOT, {99}) == set()

    def test_a_folder_name_prefix_is_not_inside(self):
        rows = [(5, 1)]
        images = {5: ROOT + "Old" + os.sep + "node.exe"}
        assert engine_census.engine_pids(rows, _image(images), ROOT, set()) == set()


class TestCpuSinceTheLastLine:
    def test_first_call_has_no_rate(self):
        assert engine_census.cores_since_last(5.0, 100.0, None) is None

    def test_cores_are_cpu_seconds_over_wall_seconds(self):
        assert engine_census.cores_since_last(70.0, 700.0, (10.0, 100.0)) == 0.1

    def test_processes_that_left_make_the_rate_unknown(self):
        assert engine_census.cores_since_last(5.0, 700.0, (10.0, 100.0)) is None


class TestTheLine:
    def test_all_fields(self):
        assert engine_census.engine_line((14, 1830, 2100, 0.35), (812, 88)) == (
            "[ui-census] engine processes: n=14 working_set=1830MB private=2100MB "
            "cpu=0.35 cores since the last line; system ram_free=812MB ram_load=88%")

    def test_unknowns(self):
        assert engine_census.engine_line(None, None) == (
            "[ui-census] engine processes: unknown; system ram_free=? ram_load=?")
        assert "cpu=?" in engine_census.engine_line((1, 2, 3, None), (1, 2))

    def test_measuring_this_machine_never_raises(self, tmp_path):
        numbers = engine_census.measure(str(tmp_path))
        assert numbers is None or numbers[0] >= 0


def test_the_census_writes_it_when_given_the_folder():
    import inspect

    from main import MainWindow
    assert "engine_root" in inspect.signature(ui_census.start_census).parameters
    assert "engine_root=resource_path()" in inspect.getsource(MainWindow.start_ui_watchdog)
