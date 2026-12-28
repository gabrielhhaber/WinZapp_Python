"""voice_recording.py: what a dead drain left behind is taken back once."""

from ui.conversation_panel import voice_recording as vr


class Worker:
    def __init__(self, fails=False):
        self.aborts, self.fails = 0, fails

    def abort(self):
        self.aborts += 1
        if self.fails:
            raise RuntimeError("gone")


class Controller:
    def __init__(self):
        self.released = []

    def release_slot(self, local_id):
        self.released.append(local_id)


class Thread:
    joined = False

    def join(self):
        self.joined = True


def _session(tmp_path, **extra):
    spool = tmp_path / "spool.raw"
    spool.write_bytes(b"x")
    return {"worker": Worker(), "spool": str(spool), **extra}, spool


def test_the_worker_the_file_and_the_slot_go_once(tmp_path):
    session, spool = _session(tmp_path)
    worker, controller = session["worker"], Controller()
    vr._reclaim_drain_remnant(session, controller, "id1")
    vr._reclaim_drain_remnant(session, controller, "id1")
    assert worker.aborts == 1 and session["worker"] is None
    assert not spool.exists()
    assert controller.released == ["id1"]


def test_a_failing_abort_and_a_missing_file_still_free_the_slot(tmp_path):
    session = {"worker": Worker(fails=True), "spool": str(tmp_path / "none")}
    controller = Controller()
    vr._reclaim_drain_remnant(session, controller, "id1")
    assert controller.released == ["id1"] and session["worker"] is None
    session["worker"] = Worker()
    vr._reclaim_drain_remnant(session, None, "id1")  # no controller: no slot to free


def test_the_reaper_waits_and_leaves_what_the_drain_cleaned(tmp_path):
    session, spool = _session(tmp_path, drain_cleaned=True)
    thread, controller = Thread(), Controller()
    vr._reap_drain(session, thread, controller, "id1")
    assert thread.joined and spool.exists() and not controller.released
    session["drain_cleaned"] = False
    vr._reap_drain(session, thread, controller, "id1")
    assert not spool.exists() and controller.released == ["id1"]
