"""The static inventory of threads, waits and locks (winzapp_tools/thread_inventory.py),
run on small synthetic sources: no module of client/ is imported and nothing runs."""

import textwrap

from winzapp_tools import thread_inventory as ti


def _scan(tmp_path, **files):
    paths = []
    for name, source in files.items():
        path = tmp_path / "client" / "main_window" / f"{name}.py"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(textwrap.dedent(source), encoding="utf-8")
        paths.append(path)
    return ti.scan(root=tmp_path, files=paths)


WINDOW = """
    import threading
    import time
    import wx
    from core.api_client import api_get

    class WindowMixin:
        def build(self):
            self.button.Bind(wx.EVT_BUTTON, self.on_click)
            self.Bind(wx.EVT_MENU, lambda e: self.on_menu(e))
            threading.Thread(target=self.worker, daemon=True).start()
            threading.Thread(target=self.worker, name="named", daemon=True).start()
            wx.CallAfter(self.refresh)
            wx.CallLater(250, self.tick)

        def on_click(self, event):
            self.load()

        def on_menu(self, event):
            ", ".join(["a", "b"])
            self.done.wait()

        def load(self):
            rows = self.db.get_messages("jid")
            api_get("http://127.0.0.1/x", timeout=5)
            self.cache.get("key")
            self.session.get("key")

        def refresh(self):
            time.sleep(0.5)

        def tick(self):
            pass

        def worker(self):
            with self._state_lock:
                self.db.set_metadata_json("k", 1)
                self.publish()
            self.label.SetLabel("done")

        def publish(self):
            with self._other_lock:
                pass

        def reverse(self):
            with self._other_lock:
                with self._state_lock:
                    pass
"""


def test_sites_are_counted_by_kind(tmp_path):
    inv = _scan(tmp_path, window=WINDOW)
    kinds = {}
    for site in inv.sites:
        kinds[site.kind] = kinds.get(site.kind, 0) + 1
    assert kinds["thread"] == 2
    assert kinds["call_after"] == 1
    assert kinds["call_later"] == 1
    assert kinds["sleep"] == 1
    assert kinds["db"] == 2
    assert kinds["http"] == 1, "a dict's get() is not an HTTP request"


def test_thread_detail_says_whether_it_has_a_name(tmp_path):
    inv = _scan(tmp_path, window=WINDOW)
    details = sorted(s.detail for s in inv.sites if s.kind == "thread")
    assert details == ["target=worker name=no daemon=True",
                       "target=worker name=yes daemon=True"]


def test_a_string_join_is_not_a_thread_wait(tmp_path):
    inv = _scan(tmp_path, window=WINDOW)
    waits = [s for s in inv.sites if s.kind == "wait"]
    assert [(s.detail, s.timeout) for s in waits] == [("self.done.wait", "no")]


def test_ui_paths_follow_bind_handlers_to_blocking_calls(tmp_path):
    inv = _scan(tmp_path, window=WINDOW)
    rows = ti.ui_paths(inv, depth=3)
    found = {(r["entry"], r["sink"], r["path"][-1].split(" ")[1]) for r in rows}
    assert ("bind:EVT_BUTTON", "db", "WindowMixin.load") in found
    assert ("bind:EVT_BUTTON", "http", "WindowMixin.load") in found
    assert ("bind:EVT_MENU", "wait", "WindowMixin.on_menu") in found, "a lambda handler is followed"
    assert ("call_after", "sleep", "WindowMixin.refresh") in found


def test_a_thread_target_is_not_a_ui_entry(tmp_path):
    inv = _scan(tmp_path, window=WINDOW)
    entries = {r["path"][0].split(" ")[1] for r in ti.ui_paths(inv, depth=3)}
    assert "WindowMixin.worker" not in entries


def test_worker_ui_finds_a_wx_call_made_off_the_main_thread(tmp_path):
    inv = _scan(tmp_path, window=WINDOW)
    rows = ti.worker_ui(inv, depth=1)
    assert [(r["call"], r["path"][-1].split(" ")[1]) for r in rows] == [
        ("self.label.SetLabel", "WindowMixin.worker")]


def test_lock_report_finds_the_inversion_and_the_write_under_a_lock(tmp_path):
    inv = _scan(tmp_path, window=WINDOW)
    report = ti.lock_report(inv, depth=2)
    assert ("MainWindow._state_lock", "MainWindow._other_lock") in report["edges"], \
        "taken through a call made while the first is held"
    assert ("MainWindow._other_lock", "MainWindow._state_lock") in report["edges"]
    assert set(report["cycles"]) == {
        ("MainWindow._state_lock", "MainWindow._other_lock"),
        ("MainWindow._other_lock", "MainWindow._state_lock")}
    assert ("MainWindow._state_lock", "db", "db.set_metadata_json") in report["blocking"]


def test_a_nested_def_does_not_inherit_the_locks_around_it(tmp_path):
    inv = _scan(tmp_path, window="""
        import threading

        class Thing:
            def start(self):
                with self._lock:
                    def later():
                        self.db.get_chats()
                    threading.Thread(target=later).start()
    """)
    report = ti.lock_report(inv, depth=2)
    assert report["blocking"] == {}


FILE_LOCKS = """
    from core.wa_version_refresh import exclusive_lock
    from core.wa_version_lifecycle import tree_lock

    def check(state, api):
        with exclusive_lock(state + "/fetch.lock"):
            with tree_lock(api):
                pass

    def apply(state, api):
        with tree_lock(api):
            with exclusive_lock(state + "/apply.lock"):
                pass

    def inverted(state, api):
        with tree_lock(api):
            with exclusive_lock(state + "/fetch.lock"):
                pass
"""


def test_two_lock_files_are_two_locks(tmp_path):
    """check() and apply() take different lock files: no cycle between them.
    inverted() takes the same file as check() in the other order: a cycle."""
    rep = ti.lock_report(_scan(tmp_path, locks=FILE_LOCKS))
    pairs = {frozenset((a.split(":")[-1], b.split(":")[-1])) for a, b in rep["cycles"]}
    assert pairs == {frozenset(("core.wa_version_lifecycle.tree_lock",
                                "core.wa_version_refresh.exclusive_lock(state + '/fetch.lock')"))}


REENTRANT = """
    from core.wa_version_lifecycle import tree_lock

    def outer(api):
        with tree_lock(api):
            inner(api)

    def inner(api):
        with tree_lock(api):
            pass
"""


def test_a_documented_reentrant_helper_is_not_a_reentry(tmp_path):
    rep = ti.lock_report(_scan(tmp_path, reentrant=REENTRANT))
    assert rep["reentry"] == []
