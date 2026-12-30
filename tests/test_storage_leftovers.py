"""Storage manager leftovers and free space: shared rules, synthetic folders only."""

import os
import subprocess
import time
import types

import pytest

import update_temp_sweep
from core.storage_manager import leftovers, volumes
from core.storage_manager.clipboard_state import ClipboardAnswers
from core.storage_manager.references import References
from core.storage_manager.service import StorageService
from core.storage_manager.store import StorageStore
from core.transcription import temp_sweep
from update_package import EXTRACT_PREFIX

DAY = 24 * 3600
NOW = 1_800_000_000.0


def _make(path, size=10, age_days=30, folder=False, files=1):
    if folder:
        os.makedirs(path)
        for number in range(files):
            inner = os.path.join(path, f"payload{number}.bin")
            with open(inner, "wb") as handle:
                handle.write(b"x" * size)
            os.utime(inner, (NOW - age_days * DAY,) * 2)
        os.utime(path, (NOW - age_days * DAY,) * 2)
    else:
        with open(path, "wb") as handle:
            handle.write(b"x" * size)
        os.utime(path, (NOW - age_days * DAY,) * 2)


@pytest.fixture
def temp(tmp_path):
    root = tmp_path / "temp"
    root.mkdir()
    return str(root)


def review(temp, **kwargs):
    kwargs.setdefault("clipboard_paths", set())
    return leftovers.collect(temp_dir=temp, now=NOW, **kwargs)


def execute(items, **kwargs):
    kwargs.setdefault("clipboard_paths", set())
    kwargs.setdefault("now", NOW)
    return leftovers.execute(items, **kwargs)


class TestSharedRules:
    def test_review_lists_exactly_what_the_sweeps_would_remove(self, temp):
        _make(os.path.join(temp, EXTRACT_PREFIX + "old"), 100, 30, folder=True)
        _make(os.path.join(temp, EXTRACT_PREFIX + "new"), 100, 0, folder=True)
        _make(os.path.join(temp, "winzapp-audio-old"), 40, 3)
        _make(os.path.join(temp, "winzapp-audio-new"), 40, 0)
        _make(os.path.join(temp, "somebody-elses.tmp"), 999, 90)
        report = review(temp)
        assert (report.updates, report.update_bytes) == (1, 100)
        assert (report.temporaries, report.temporary_bytes) == (1, 40)
        assert report.complete and not report.cancelled and report.unreviewed == 0

    def test_listing_a_folder_during_the_review_does_not_keep_it(self, temp):
        folder = os.path.join(temp, "winzapp-open-old")
        _make(folder, 40, 30, folder=True)
        report = review(temp)
        # What listing does where last-access times are kept.
        os.utime(folder, (NOW, NOW - 30 * DAY))
        outcome = execute(report.items)
        assert (outcome.removed, outcome.skipped) == (1, 0)
        assert os.listdir(temp) == []

    def test_execute_removes_the_reviewed_items_and_leaves_the_rest(self, temp):
        _make(os.path.join(temp, EXTRACT_PREFIX + "old"), 100, 30, folder=True, files=3)
        _make(os.path.join(temp, "winzapp-audio-old"), 40, 3)
        _make(os.path.join(temp, "winzapp-audio-new"), 40, 0)
        _make(os.path.join(temp, "somebody-elses.tmp"), 999, 90)
        report = review(temp)
        outcome = execute(report.items)
        assert (outcome.removed, outcome.skipped, outcome.remaining) == (2, 0, 0)
        assert outcome.freed == 340
        assert sorted(os.listdir(temp)) == ["somebody-elses.tmp", "winzapp-audio-new"]
        assert review(temp).count == 0
        assert execute(report.items).skipped == 2          # repeating is harmless

    def test_unknown_clipboard_keeps_every_copy_folder(self, temp):
        _make(os.path.join(temp, "winzapp-copy-a"), 5, 30, folder=True)
        assert review(temp, clipboard_paths=None).count == 0

    def test_a_package_an_installer_holds_is_skipped_at_review_and_at_removal(self, temp, monkeypatch):
        path = os.path.join(temp, EXTRACT_PREFIX + "busy")
        _make(path, 7, 30, folder=True)
        report = review(temp)
        assert report.count == 1
        monkeypatch.setattr(update_temp_sweep, "package_busy", lambda p: True)   # an update starts now
        assert review(temp).count == 0
        assert execute(report.items).skipped == 1 and os.path.isdir(path)

    def test_the_finders_are_what_the_sweeps_use(self, temp):
        _make(os.path.join(temp, "winzapp-open-x"), 1, 3)
        found = list(temp_sweep.stale_temporaries(temp, NOW, clipboard_paths=set()))
        assert [os.path.basename(p) for p in found] == ["winzapp-open-x"]
        assert temp_sweep.sweep_stale_temporaries(temp, NOW, clipboard_paths=set()) == 1


class TestConfirmedSetOnly:
    def test_a_file_made_after_the_review_is_not_removed(self, temp):
        _make(os.path.join(temp, "winzapp-audio-old"), 4, 3)
        report = review(temp)
        _make(os.path.join(temp, "winzapp-audio-later"), 4, 3)      # made after the confirmation
        outcome = execute(report.items)
        assert outcome.removed == 1
        assert os.listdir(temp) == ["winzapp-audio-later"]

    def test_a_new_file_inside_a_reviewed_folder_stays_and_so_does_the_folder(self, temp):
        folder = os.path.join(temp, EXTRACT_PREFIX + "x")
        _make(folder, 5, 30, folder=True, files=2)
        report = review(temp)
        late = os.path.join(folder, "late.bin")
        with open(late, "wb") as handle:
            handle.write(b"new")
        os.utime(folder, (NOW - 30 * DAY,) * 2)                    # even with an old folder time
        outcome = execute(report.items)
        assert outcome.removed == 0 and outcome.skipped == 1
        assert os.listdir(folder) == ["late.bin"]

    def test_a_file_changed_after_the_review_is_kept(self, temp):
        folder = os.path.join(temp, EXTRACT_PREFIX + "x")
        _make(folder, 5, 30, folder=True, files=2)
        report = review(temp)
        changed = os.path.join(folder, "payload0.bin")
        with open(changed, "ab") as handle:
            handle.write(b"more")
        os.utime(changed, (NOW - 30 * DAY,) * 2)
        os.utime(folder, (NOW - 30 * DAY,) * 2)
        execute(report.items)
        assert os.listdir(folder) == ["payload0.bin"]

    def test_an_item_replaced_after_the_review_is_not_removed(self, temp):
        path = os.path.join(temp, "winzapp-audio-a")
        _make(path, 4, 3)
        report = review(temp)
        os.remove(path)
        _make(path, 4, 3)                                          # another file, same name
        outcome = execute(report.items)
        assert outcome.skipped == 1 and os.path.exists(path)

    def test_an_item_used_after_the_review_is_not_removed(self, temp):
        path = os.path.join(temp, "winzapp-audio-late")
        _make(path, 3, 3)
        report = review(temp)
        os.utime(path, (NOW, NOW))                                 # played or written just now
        assert execute(report.items).skipped == 1 and os.path.exists(path)

    def test_a_vanished_item_is_not_an_error(self, temp):
        path = os.path.join(temp, "winzapp-audio-gone")
        _make(path, 3, 3)
        report = review(temp)
        os.remove(path)
        assert execute(report.items).skipped == 1

    def test_a_link_is_never_followed_or_listed(self, tmp_path, temp):
        target = tmp_path / "precious"
        target.mkdir()
        (target / "mine.txt").write_bytes(b"x" * 500)
        link = os.path.join(temp, EXTRACT_PREFIX + "link")
        try:
            os.symlink(str(target), link, target_is_directory=True)
        except (OSError, NotImplementedError):
            pytest.skip("symlinks need a privilege here")
        later = time.time() + 30 * DAY
        report = leftovers.collect(temp_dir=temp, now=later, clipboard_paths=set())
        assert report.count == 0 and report.unreviewed == 1
        assert (target / "mine.txt").exists()

    def test_unicode_and_long_names(self, temp):
        name = EXTRACT_PREFIX + "čšž" + "d" * 120
        _make(os.path.join(temp, name), 12, 30, folder=True)
        report = review(temp)
        assert (report.updates, report.update_bytes) == (1, 12)
        assert execute(report.items).removed == 1


class TestHowManyItems:
    @pytest.fixture(autouse=True)
    def small_cap(self, monkeypatch):
        monkeypatch.setattr(leftovers, "MAX_ENTRIES", 2000)

    @pytest.mark.parametrize("count,reviewed,unreviewed", [
        (1999, 1999, 0), (2000, 2000, 0), (2001, 2000, 1), (10000, 2000, 8000)])
    def test_the_confirmation_covers_exactly_what_is_removed(self, temp, count, reviewed, unreviewed):
        for index in range(count):
            _make(os.path.join(temp, f"winzapp-audio-{index}"), 1, 3)
        report = review(temp)
        assert report.count == reviewed and report.unreviewed == unreviewed
        assert report.complete is (unreviewed == 0)
        outcome = execute(report.items)
        assert outcome.removed == reviewed
        assert len(os.listdir(temp)) == unreviewed          # the unreviewed ones were not touched

    def test_a_second_round_takes_the_next_batch(self, temp):
        for index in range(2001):
            _make(os.path.join(temp, f"winzapp-audio-{index}"), 1, 3)
        execute(review(temp).items)
        again = review(temp)
        assert again.count == 1 and again.complete
        execute(again.items)
        assert os.listdir(temp) == []

    def test_a_folder_too_large_to_list_is_unreviewed_and_untouched(self, temp, monkeypatch):
        monkeypatch.setattr(leftovers, "MAX_NODES_PER_ENTRY", 5)
        folder = os.path.join(temp, EXTRACT_PREFIX + "big")
        _make(folder, 1, 30, folder=True, files=9)
        report = review(temp)
        assert report.count == 0 and report.unreviewed == 1 and not report.complete
        assert len(os.listdir(folder)) == 9

    def test_the_total_memory_bound_leaves_the_rest_unreviewed(self, temp, monkeypatch):
        monkeypatch.setattr(leftovers, "MAX_TOTAL_NODES", 10)
        for index in range(4):
            _make(os.path.join(temp, EXTRACT_PREFIX + str(index)), 1, 30, folder=True, files=4)
        report = review(temp)
        assert report.count + report.unreviewed == 4 and report.unreviewed >= 1
        execute(report.items)
        assert len(os.listdir(temp)) == report.unreviewed


class TestStop:
    def test_stop_between_items_reports_removed_skipped_and_left(self, temp):
        for index in range(6):
            _make(os.path.join(temp, f"winzapp-audio-{index}"), 3, 3)
        report = review(temp)
        calls = []

        def cancel():
            calls.append(1)
            return len(calls) > 3
        outcome = execute(report.items, cancel=cancel)
        assert outcome.cancelled and outcome.removed + outcome.skipped + outcome.remaining == 6
        assert outcome.remaining > 0
        assert len(os.listdir(temp)) == 6 - outcome.removed

    def test_stop_inside_a_large_folder_ends_before_the_next_file(self, temp):
        folder = os.path.join(temp, EXTRACT_PREFIX + "x")
        _make(folder, 1, 30, folder=True, files=200)
        report = review(temp)
        removed_files = []

        def slow_remove(path):
            removed_files.append(path)
            os.remove(path)
        flag = {"stop": False}

        def cancel():
            return flag["stop"] or (flag.__setitem__("stop", len(removed_files) >= 10) or flag["stop"])
        outcome = execute(report.items, cancel=cancel, remove_file=slow_remove)
        assert outcome.cancelled and outcome.skipped == 1 and outcome.remaining == 0
        assert len(removed_files) == 10 and len(os.listdir(folder)) == 190

    def test_stop_latency_with_a_slowed_removal_is_one_file(self, temp):
        folder = os.path.join(temp, EXTRACT_PREFIX + "x")
        _make(folder, 1, 30, folder=True, files=300)
        report = review(temp)
        mark = {}

        def slow_remove(path):
            time.sleep(0.005)
            os.remove(path)

        def cancel():
            if "t" not in mark and mark.get("n", 0) >= 20:
                mark["t"] = time.perf_counter()
            mark["n"] = mark.get("n", 0) + 1
            return "t" in mark
        outcome = execute(report.items, cancel=cancel, remove_file=slow_remove)
        assert outcome.cancelled
        assert time.perf_counter() - mark["t"] < 0.5          # one 5 ms file plus slack, not 300


class TestClipboard:
    def test_a_copy_taken_after_the_review_is_kept(self, temp):
        folder = os.path.join(temp, "winzapp-copy-b")
        _make(folder, 3, 30, folder=True)
        report = review(temp)
        assert report.count == 1
        held = {os.path.normcase(os.path.normpath(os.path.join(folder, "payload0.bin")))}
        outcome = execute(report.items, clipboard_paths=held)
        assert outcome.skipped == 1 and os.path.isdir(folder)

    def test_the_clipboard_is_asked_per_copy_folder_at_its_turn(self, temp):
        folders = [os.path.join(temp, f"winzapp-copy-{n}") for n in range(2)]
        for folder in folders:
            _make(folder, 3, 30, folder=True)
        report = review(temp)
        asked = []

        def clipboard():
            asked.append(1)
            if len(asked) >= 3:              # the person copies the second folder meanwhile
                return {os.path.normcase(os.path.normpath(os.path.join(folders[1], "payload0.bin"))),
                        os.path.normcase(os.path.normpath(os.path.join(folders[0], "payload0.bin")))}
            return set()
        outcome = execute(report.items, clipboard_paths=clipboard)
        assert len(asked) == 3 and outcome.skipped == 1 and outcome.removed == 1

    def test_an_unobtainable_clipboard_keeps_the_copy(self, temp):
        folder = os.path.join(temp, "winzapp-copy-c")
        _make(folder, 3, 30, folder=True)
        report = review(temp)
        assert execute(report.items, clipboard_paths=lambda: None).skipped == 1

    def test_the_answer_is_reused_only_while_the_system_counter_is_unchanged(self):
        reads, counter = [], [1]

        def read():
            reads.append(1)
            return {"a"}
        answers = ClipboardAnswers(read, sequence=lambda: counter[0])
        assert answers() == {"a"} and answers() == {"a"} and len(reads) == 1
        counter[0] = 2
        answers()
        assert len(reads) == 2

    def test_without_a_counter_the_state_is_unknown_so_the_copy_is_kept(self):
        reads = []
        answers = ClipboardAnswers(lambda: reads.append(1) or set(), sequence=lambda: None)
        assert answers() is None and answers() is None
        assert reads == []                 # no change counter: no way to know, nothing read

    def test_a_change_between_two_files_is_seen_before_the_second(self):
        counter = iter([1, 1, 2])
        held = iter([set(), {"b"}])
        answers = ClipboardAnswers(lambda: next(held), sequence=lambda: next(counter))
        assert answers() == set() and answers() == set() and answers() == {"b"}

    def test_a_failed_read_is_not_repeated_until_the_clipboard_changes(self):
        reads = []
        counter = {"n": 5}

        def read():
            reads.append(1)
            return None if len(reads) == 1 else {"a"}
        answers = ClipboardAnswers(read, sequence=lambda: counter["n"])
        assert answers() is None and answers() is None and len(reads) == 1
        counter["n"] = 6
        assert answers() == {"a"}


class TestFreeSpace:
    def usage(self, free, total=1000):
        return lambda path: types.SimpleNamespace(free=free, total=total, used=total - free)

    def test_one_line_per_disk(self, tmp_path):
        places = [("data", str(tmp_path)), ("program", str(tmp_path)), ("temp", str(tmp_path))]
        report = volumes.volume_report(places, usage=self.usage(300))
        assert [(v.place, v.free, v.total) for v in report] == [("data", 300, 1000)]

    def test_unreadable_places_are_left_out(self, tmp_path):
        def usage(path):
            raise OSError("no")
        assert volumes.volume_report([("data", str(tmp_path)), ("temp", "")], usage=usage) == ()

    def test_places_come_from_the_roots(self):
        roots = [types.SimpleNamespace(key="account", path="A"),
                 types.SimpleNamespace(key="program", path="P")]
        assert volumes.places_from_roots(roots, "T") == [("data", "A"), ("program", "P"), ("temp", "T")]

    def test_free_space_lines_use_the_translated_templates(self):
        from ui.dialogs.storage_presentation import VOLUME_KEYS, size_text
        i18n = types.SimpleNamespace(t=lambda key: "{free}|{total}" if key.startswith("storage_free_") else ".")
        assert set(VOLUME_KEYS) == {"data", "program", "temp"}
        assert size_text(2_000_000, i18n) == "2.00 MB"
        volume = volumes.Volume("temp", 1_000_000, 4_000_000)
        line = i18n.t(VOLUME_KEYS[volume.place]).format(
            free=size_text(volume.free, i18n), total=size_text(volume.total, i18n))
        assert line == "1.00 MB|4.00 MB"


class TestServiceJobs:
    def make(self, tmp_path):
        queue = []
        service = StorageService(StorageStore(str(tmp_path)), None, lambda p: [],
                                 lambda cancel: References({}), lambda call: call(),
                                 launch=lambda work: queue.append(work))
        return service, queue

    def test_measure_runs_in_the_job_slot_and_reports(self, monkeypatch, tmp_path):
        service, queue = self.make(tmp_path)
        monkeypatch.setattr(leftovers, "collect", lambda cancel=None, clipboard_paths=None: "R")
        got = []
        assert service.measure_leftovers(lambda value, error: got.append((value, error)), set())
        assert service.jobs.busy
        queue.pop()()
        assert got == [("R", None)] and not service.jobs.busy

    def test_a_second_job_is_refused_while_one_runs(self, tmp_path):
        service, queue = self.make(tmp_path)
        assert service.measure_leftovers(lambda *a: None, set())
        assert not service.remove_leftovers((), lambda *a: None, set())

    def test_removal_gets_exactly_the_confirmed_items_and_the_stop_signal(self, monkeypatch, tmp_path):
        service, queue = self.make(tmp_path)
        seen = {}

        def execute_stub(items, cancel, clipboard_paths):
            seen.update(items=items, cancel=cancel, clipboard=clipboard_paths)
            return leftovers.Outcome(removed=1)
        monkeypatch.setattr(leftovers, "execute", execute_stub)
        got = []
        service.remove_leftovers(("only", "these"), lambda value, error: got.append(value), "clip")
        queue.pop()()
        assert seen["items"] == ("only", "these") and seen["clipboard"] == "clip"
        assert callable(seen["cancel"]) and got[0].removed == 1


class TestPanelAfterStop:
    def stub(self):
        from ui.dialogs.storage_leftovers import StorageLeftoversPanel
        said, texts = [], []
        owner = types.SimpleNamespace(
            _alive=True, poll=lambda: None, say=said.append, error=lambda key: said.append(key),
            i18n=types.SimpleNamespace(t=lambda key: {
                "storage_leftovers_done": "done {removed} {size} {skipped} {left}",
                "decimal_separator": "."}.get(key, key)))
        result = types.SimpleNamespace(ChangeValue=texts.append)
        button = types.SimpleNamespace(enabled=True, Disable=lambda: setattr(button, "enabled", False),
                                       HasFocus=lambda: False)
        stub = types.SimpleNamespace(owner=owner, result=result, remove_button=button,
                                     report=leftovers.Report(1, 1, 0, 0, False, unreviewed=2))
        stub.stopped = lambda: StorageLeftoversPanel.stopped(stub)
        return StorageLeftoversPanel, stub, said, texts, button

    def test_removal_result_names_removed_skipped_and_left(self):
        panel, stub, said, texts, button = self.stub()
        panel.removed(stub, leftovers.Outcome(removed=3, skipped=2, remaining=4, freed=2_000_000, cancelled=True), None)
        assert stub.report is None and button.enabled is False
        assert "done 3 2.00 MB 2 4" in texts[0] and texts[0].startswith("storage_scan_cancelled")
        # They are gone by now: nothing says to remove them first.
        assert texts[0].endswith("storage_leftovers_unreviewed_kept")
        assert said == texts

    @pytest.mark.parametrize("report, last", [
        (leftovers.Report(0, 0, 0, 0, False, unreviewed=3), "storage_leftovers_unreviewed_kept"),
        (leftovers.Report(1, 1, 0, 0, False, unreviewed=3), "storage_leftovers_unreviewed"),
        (leftovers.Report(0, 0, 0, 0, True), "storage_leftovers_none"),
    ])
    def test_removing_these_first_is_only_said_when_there_are_some(self, report, last):
        panel, stub, said, texts, button = self.stub()
        assert panel.lines(stub, report)[-1] == last

    def test_stop_during_measuring_does_not_show_an_empty_list(self):
        panel, stub, said, texts, button = self.stub()
        panel.measured(stub, leftovers.Report(0, 0, 0, 0, False, cancelled=True), None)
        assert stub.report is None and texts == ["storage_scan_cancelled"]


def _junction(link, target):
    if os.name != "nt":
        pytest.skip("junctions are a Windows thing")
    done = subprocess.run(["cmd", "/c", "mklink", "/J", link, target], capture_output=True)
    if done.returncode:
        pytest.skip("could not make a junction here")


class TestRedirectsAndMidFolderChanges:
    def test_a_junction_at_the_top_is_never_reviewed_or_followed(self, tmp_path, temp):
        target = tmp_path / "precious"
        target.mkdir()
        (target / "mine.txt").write_bytes(b"x" * 500)
        _junction(os.path.join(temp, EXTRACT_PREFIX + "junction"), str(target))
        later = time.time() + 30 * DAY
        report = leftovers.collect(temp_dir=temp, now=later, clipboard_paths=set())
        assert report.count == 0
        assert (target / "mine.txt").exists()

    def test_a_subfolder_replaced_by_a_junction_after_the_review_is_not_followed(self, tmp_path, temp):
        folder = os.path.join(temp, EXTRACT_PREFIX + "deep")
        os.makedirs(os.path.join(folder, "sub"))
        for name in ("a.bin",):
            path = os.path.join(folder, "sub", name)
            with open(path, "wb") as handle:
                handle.write(b"x" * 5)
            os.utime(path, (NOW - 30 * DAY,) * 2)
        os.utime(os.path.join(folder, "sub"), (NOW - 30 * DAY,) * 2)
        os.utime(folder, (NOW - 30 * DAY,) * 2)
        report = review(temp)
        assert report.count == 1
        victim = tmp_path / "victim"
        victim.mkdir()
        copy = victim / "a.bin"
        copy.write_bytes(b"x" * 5)
        os.utime(copy, (NOW - 30 * DAY,) * 2)      # same name, size and time as the reviewed file
        os.remove(os.path.join(folder, "sub", "a.bin"))
        os.rmdir(os.path.join(folder, "sub"))
        _junction(os.path.join(folder, "sub"), str(victim))
        os.utime(folder, (NOW - 30 * DAY,) * 2)
        outcome = execute(report.items)
        assert copy.exists() and outcome.removed == 0

    def test_the_clipboard_is_asked_again_in_the_middle_of_a_folder(self, temp, monkeypatch):
        monkeypatch.setattr(leftovers, "RECHECK_EVERY", 5)
        folder = os.path.join(temp, "winzapp-copy-big")
        _make(folder, 1, 30, folder=True, files=40)
        report = review(temp)
        state = {"calls": 0}
        removed_files = []

        def clipboard():
            state["calls"] += 1
            if state["calls"] >= 3:                # the person copies from it meanwhile
                return {os.path.normcase(os.path.normpath(os.path.join(folder, "payload0.bin")))}
            return set()

        def remove(path):
            removed_files.append(path)
            os.remove(path)
        outcome = execute(report.items, clipboard_paths=clipboard, remove_file=remove)
        assert outcome.skipped == 1 and 0 < len(removed_files) < 40
        assert len(os.listdir(folder)) == 40 - len(removed_files)

    def test_an_installer_lease_taken_in_the_middle_of_a_folder_stops_the_removal(self, temp, monkeypatch):
        monkeypatch.setattr(leftovers, "RECHECK_EVERY", 5)
        folder = os.path.join(temp, EXTRACT_PREFIX + "busy-later")
        _make(folder, 1, 30, folder=True, files=30)
        report = review(temp)
        removed_files = []
        monkeypatch.setattr(update_temp_sweep, "package_busy", lambda p: len(removed_files) >= 10)

        def remove(path):
            removed_files.append(path)
            os.remove(path)
        outcome = execute(report.items, remove_file=remove)
        assert outcome.skipped == 1 and len(removed_files) < 30

    def test_a_small_copy_folder_is_checked_again_right_before_its_first_file(self, temp):
        folder = os.path.join(temp, "winzapp-copy-small")
        _make(folder, 1, 30, folder=True, files=3)
        report = review(temp)
        answers = iter([set(), {os.path.normcase(os.path.normpath(os.path.join(folder, "payload0.bin")))}])
        outcome = execute(report.items, clipboard_paths=lambda: next(answers))
        assert outcome.skipped == 1 and len(os.listdir(folder)) == 3

    def test_stop_is_honoured_before_the_folder_cleanup_starts_and_before_each_folder_removal(self, temp):
        folder = os.path.join(temp, EXTRACT_PREFIX + "tree")
        os.makedirs(os.path.join(folder, "a", "b"))
        for rel in ("x", os.path.join("a", "y"), os.path.join("a", "b", "z")):
            path = os.path.join(folder, rel)
            open(path, "wb").write(b"1")
            os.utime(path, (NOW - 30 * DAY,) * 2)
        for rel in ("a", os.path.join("a", "b"), ""):
            os.utime(os.path.join(folder, rel), (NOW - 30 * DAY,) * 2)
        report = review(temp)
        asked = []

        def cancel():
            asked.append(1)
            return len(asked) > 5           # item, 2 folder checks, then inside the work
        outcome = execute(report.items, cancel=cancel)
        assert outcome.cancelled and outcome.skipped == 1


class TestClipboardChangesDuringRemoval:
    """The clipboard is asked before every file of a copy folder, so a change
    at any moment keeps every file not yet removed."""

    FILES = 10

    def _run(self, temp, answer_at):
        folder = os.path.join(temp, "winzapp-copy-live")
        _make(folder, 1, 30, folder=True, files=self.FILES)
        report = review(temp)
        asked = {"n": 0}
        gone = []

        def clipboard():
            asked["n"] += 1
            return answer_at(asked["n"], folder)

        def remove(path):
            gone.append(path)
            os.remove(path)
        outcome = leftovers.execute(report.items, clipboard_paths=clipboard, now=NOW, remove_file=remove)
        return folder, gone, outcome

    @staticmethod
    def _holding(folder):
        return {os.path.normcase(os.path.normpath(os.path.join(folder, f"payload{n}.bin")))
                for n in range(TestClipboardChangesDuringRemoval.FILES)}

    # call 1 is the item check, call 2 precedes the first file, call 3 the second
    @pytest.mark.parametrize("changes_at,expected", [(1, 0), (2, 0), (3, 1), (7, 5), (11, 9), (12, 10)])
    def test_a_change_at_any_moment_keeps_what_was_not_yet_removed(self, temp, changes_at, expected):
        folder, gone, outcome = self._run(
            temp, lambda n, f: self._holding(f) if n >= changes_at else set())
        assert len(gone) == expected
        remaining = len(os.listdir(folder)) if os.path.isdir(folder) else 0
        assert remaining == self.FILES - expected

    def test_a_clipboard_that_becomes_unavailable_keeps_the_rest(self, temp):
        folder, gone, outcome = self._run(temp, lambda n, f: None if n >= 5 else set())
        assert len(gone) == 3 and len(os.listdir(folder)) == self.FILES - 3

    def test_a_clipboard_that_changes_several_times_never_loses_a_held_file(self, temp):
        def answer(n, folder):
            held = self._holding(folder)
            return held if n % 3 == 0 else set()
        folder, gone, outcome = self._run(temp, answer)
        assert len(gone) == 1                 # the first holding stops the folder for good
        assert outcome.skipped == 1


class TestVerifiedRemoval:
    def test_a_replaced_file_is_not_removed(self, tmp_path):
        from core.storage_manager import safe_remove
        path = tmp_path / "a.bin"
        path.write_bytes(b"abc")
        info = os.lstat(path)
        assert not safe_remove.remove_file(str(path), info.st_ino + 1, 3, info.st_mtime_ns)
        assert not safe_remove.remove_file(str(path), info.st_ino, 4, info.st_mtime_ns)
        assert not safe_remove.remove_file(str(path), info.st_ino, 3, info.st_mtime_ns + 1)
        assert path.exists()

    def test_the_reviewed_file_is_removed(self, tmp_path):
        from core.storage_manager import safe_remove
        path = tmp_path / "a.bin"
        path.write_bytes(b"abc")
        info = os.lstat(path)
        assert safe_remove.remove_file(str(path), info.st_ino, 3, info.st_mtime_ns)
        assert not path.exists()

    @pytest.mark.skipif(os.name != "nt", reason="the open-handle check is Windows only")
    def test_a_file_another_program_holds_open_is_left_alone(self, tmp_path):
        from core.storage_manager import safe_remove
        path = tmp_path / "a.bin"
        path.write_bytes(b"abc")
        info = os.lstat(path)
        with open(path, "rb"):
            assert not safe_remove.remove_file(str(path), info.st_ino, 3, info.st_mtime_ns)
        assert path.exists()

    def test_the_whole_id_is_compared_and_nothing_is_cut_off(self):
        from core.storage_manager.safe_remove import same_file_id
        low = 0x3400000012CD43
        wide = (7 << 64) | low                      # a 128-bit id (ReFS): same low half
        assert same_file_id(wide, wide, low)
        assert not same_file_id(wide, (8 << 64) | low, low)     # only the upper half differs
        assert not same_file_id(low, wide, low)
        assert same_file_id(low, None, low)                      # no full id: exact 64-bit
        assert not same_file_id(wide, None, low)                 # and never for a wider inode
        assert not same_file_id(low, None, low + 1)

    @pytest.mark.skipif(os.name != "nt", reason="the handle id is Windows only")
    def test_the_id_read_from_the_handle_is_what_python_reports(self, tmp_path):
        import ctypes
        from core.storage_manager import safe_remove
        path = tmp_path / "a.bin"
        path.write_bytes(b"abc")
        _api, kernel = safe_remove._windows_api()
        handle = kernel.CreateFileW(str(path), 0x80, 3, None, 3, 0x02000000 | 0x00200000, None)
        try:
            assert safe_remove._full_file_id(kernel, handle) == os.lstat(path).st_ino
        finally:
            kernel.CloseHandle(handle)

    @pytest.mark.skipif(os.name != "nt", reason="handles are Windows only")
    @pytest.mark.parametrize("failing", ["same_file_id", "_full_file_id"])
    def test_an_exception_while_checking_releases_the_handle(self, tmp_path, monkeypatch, failing):
        from core.storage_manager import safe_remove
        path = tmp_path / "a.bin"
        path.write_bytes(b"abc")
        info = os.lstat(path)

        def boom(*args, **kwargs):
            raise RuntimeError("unexpected")
        monkeypatch.setattr(safe_remove, failing, boom)
        for _ in range(50):
            with pytest.raises(RuntimeError):
                safe_remove.remove_file(str(path), info.st_ino, 3, info.st_mtime_ns)
        monkeypatch.undo()
        os.remove(path)          # a handle left open without delete sharing would refuse this
        assert not path.exists()

    def test_a_missing_file_is_simply_not_removed(self, tmp_path):
        from core.storage_manager import safe_remove
        assert not safe_remove.remove_file(str(tmp_path / "gone"), 1, 1, 1)


class TestJobLifecycle:
    """Close, reopen, repeated Stop, an exception and a late result."""

    def make(self, tmp_path):
        return TestServiceJobs().make(tmp_path)

    def test_an_exception_in_the_worker_is_delivered_as_an_error_and_frees_the_slot(self, monkeypatch, tmp_path):
        service, queue = self.make(tmp_path)

        def boom(cancel=None, clipboard_paths=None):
            raise RuntimeError("disk gone")
        monkeypatch.setattr(leftovers, "collect", boom)
        got = []
        service.measure_leftovers(lambda value, error: got.append((value, error)), set())
        queue.pop()()
        assert got[0][0] is None and got[0][1] is not None
        assert not service.jobs.busy
        assert service.measure_leftovers(lambda *a: None, set())      # a new job can start

    def test_stop_pressed_many_times_cancels_once_and_never_starts_anything(self, monkeypatch, tmp_path):
        service, queue = self.make(tmp_path)
        seen = {}

        def collect(cancel=None, clipboard_paths=None):
            seen["cancel"] = cancel
            return leftovers.Report(0, 0, 0, 0, False, cancelled=bool(cancel()))
        monkeypatch.setattr(leftovers, "collect", collect)
        service.measure_leftovers(lambda *a: None, set())
        for _ in range(5):
            service.jobs.cancel()
        queue.pop()()
        assert seen["cancel"]() is True and not service.jobs.busy and queue == []

    def test_a_result_after_the_dialog_is_destroyed_touches_nothing(self):
        panel, stub, said, texts, button = TestPanelAfterStop().stub()
        stub.owner._alive = False
        stub.owner.poll = lambda: (_ for _ in ()).throw(AssertionError("touched a destroyed dialog"))
        panel.measured(stub, leftovers.Report(1, 1, 0, 0, True), None)
        panel.removed(stub, leftovers.Outcome(1, 0, 0, 1, False), None)
        assert said == [] and texts == []

    def test_a_failed_job_drops_the_old_report_and_disables_remove(self):
        panel, stub, said, texts, button = TestPanelAfterStop().stub()
        panel.measured(stub, None, RuntimeError("x"))
        assert stub.report is None and button.enabled is False and said == ["storage_operation_failed"]
        stub.report = leftovers.Report(1, 1, 0, 0, True)
        button.enabled = True
        panel.removed(stub, None, RuntimeError("x"))
        assert stub.report is None and button.enabled is False

    def test_a_new_dialog_gets_its_own_slot_state(self, tmp_path):
        first, queue1 = self.make(tmp_path)
        second, queue2 = self.make(tmp_path)
        first.measure_leftovers(lambda *a: None, set())
        assert first.jobs.busy and not second.jobs.busy


class TestFileSystemSupport:
    """Which file systems prove a file's identity. The Windows call is replaced
    by its answers: no other volume, share or drive was available to try."""

    @staticmethod
    def support(fs, drive=3, path="C:\\Temp", system="nt"):
        from core.storage_manager.identity_support import identity_support
        return identity_support(path, query=lambda p: (fs, drive), system=system)

    @pytest.mark.parametrize("fs", ["NTFS", "ntfs", "ReFS", "REFS"])
    def test_ntfs_and_refs_are_reliable(self, fs):
        assert self.support(fs) == "reliable"

    @pytest.mark.parametrize("fs", ["FAT", "FAT32", "exFAT", "CDFS", "UDF", "", None, "NFS", "Dokan"])
    def test_everything_else_is_not(self, fs):
        assert self.support(fs) == "unreliable"

    def test_a_network_drive_is_not_even_on_ntfs(self):
        assert self.support("NTFS", drive=4) == "unreliable"

    @pytest.mark.parametrize("path", ["\\\\server\\share\\Temp", "//server/share/Temp"])
    def test_a_unc_path_is_not(self, path):
        assert self.support("NTFS", path=path) == "unreliable"

    def test_an_extended_local_path_is(self):
        assert self.support("NTFS", path="\\\\?\\C:\\Temp") == "reliable"

    def test_a_failed_query_is_not(self):
        from core.storage_manager.identity_support import identity_support

        def broken(path):
            raise OSError("no")
        assert identity_support("C:\\Temp", query=broken, system="nt") == "unreliable"

    def test_other_systems_keep_the_inode_rule_they_had(self):
        assert self.support("anything", system="posix") == "reliable"

    @pytest.mark.skipif(os.name != "nt", reason="the real volume call is Windows only")
    def test_the_real_call_answers_for_a_temp_folder(self, tmp_path):
        from core.storage_manager import identity_support as module
        name, drive = module._windows_volume(str(tmp_path))
        assert name and drive in (2, 3, 4, 5, 6)

    def test_an_unreliable_folder_measures_nothing_and_says_why(self, monkeypatch, temp):
        _make(os.path.join(temp, EXTRACT_PREFIX + "old"), 100, 30, folder=True)
        monkeypatch.setattr(leftovers, "identity_support", lambda path: "unreliable")
        report = review(temp)
        assert report.blocked and report.count == 0 and report.items == ()
        assert os.path.isdir(os.path.join(temp, EXTRACT_PREFIX + "old"))

    def test_a_reliable_folder_is_measured_as_before(self, monkeypatch, temp):
        _make(os.path.join(temp, EXTRACT_PREFIX + "old"), 100, 30, folder=True)
        monkeypatch.setattr(leftovers, "identity_support", lambda path: "reliable")
        assert not review(temp).blocked and review(temp).count == 1

    def test_the_panel_says_why_and_nothing_else(self):
        panel, stub, said, texts, button = TestPanelAfterStop().stub()
        from ui.dialogs.storage_leftovers import StorageLeftoversPanel
        report = leftovers.Report(0, 0, 0, 0, True, blocked=True)
        assert StorageLeftoversPanel.lines(stub, report) == ["storage_leftovers_identity"]

    def test_skipped_items_come_with_the_reason(self):
        panel, stub, said, texts, button = TestPanelAfterStop().stub()
        panel.removed(stub, leftovers.Outcome(removed=1, skipped=2, remaining=0, freed=10, cancelled=False), None)
        assert "storage_leftovers_skipped_note" in texts[0]
        panel.removed(stub, leftovers.Outcome(removed=3, skipped=0, remaining=0, freed=10, cancelled=False), None)
        assert "storage_leftovers_skipped_note" not in texts[1]

    def test_the_volume_is_asked_about_the_resolved_path(self):
        from core.storage_manager.identity_support import identity_support
        seen = []
        identity_support("C:\\Temp", query=lambda p: seen.append(p) or ("NTFS", 3), system="nt")
        assert seen == [os.path.realpath("C:\\Temp")]
