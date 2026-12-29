"""Whether a CI job's recorded pass still counts (.github/scripts/suite_passed.py)."""
import importlib.util
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
JOB = "Engine tests"


@pytest.fixture(scope="module")
def script():
    spec = importlib.util.spec_from_file_location(
        "_suite_passed", ROOT / ".github" / "scripts" / "suite_passed.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _at(minute):
    return f"2026-01-01T10:{minute:02}:00Z"


class _GitHub:
    """Runs as (id, [executions]); an execution as (attempt, conclusion, minute it
    ended); a conclusion of None is one still running."""

    def __init__(self, *runs):
        self.runs, self.asked = runs, []

    def _run(self, number, jobs):
        last = [job for job in jobs if job[0] == max(j[0] for j in jobs)]
        ends = [end for _, end, _ in last]
        return {"id": number, "run_attempt": last[0][0],
                "status": "in_progress" if None in ends else "completed",
                "conclusion": None if None in ends else
                next((end for end in ends if end not in ("success", "skipped")), "success"),
                "updated_at": _at(max(minute for _, _, minute in jobs))}

    def __call__(self, path):
        self.asked.append(path)
        if path.startswith("workflows/engine.yml/runs?branch=claude%2Fx&event=pull_request&"):
            return self._page(path, "workflow_runs", [self._run(*run) for run in self.runs])
        number = int(path.split("/")[1])
        jobs = dict(self.runs)[number]
        assert path.startswith(f"runs/{number}/jobs?filter=all&")
        return self._page(path, "jobs", [
            {"id": index, "name": name, "run_attempt": attempt, "conclusion": conclusion,
             "status": "completed" if conclusion else "in_progress",
             "completed_at": _at(minute) if conclusion else None}
            for index, (attempt, conclusion, minute, name) in enumerate(
                [(*job, JOB) for job in jobs] + [(1, "failure", 59, "Another job")])])

    @staticmethod
    def _page(path, name, items):
        page = int(path.rpartition("page=")[2])
        return {"total_count": len(items), name: items[(page - 1) * 100:page * 100]}


def _counts(script, github, record="suite-engine-abc-1-1-passed", this_run=99):
    return script.still_passed(github, record, JOB, "engine.yml", "claude/x", this_run)


PASS = (1, [(1, "success", 10)])


@pytest.mark.parametrize("later", [
    [],
    [(2, [(1, "skipped", 20)])],
    [(2, [(1, "success", 20)])],
    [(99, [(1, None, 20)])],                                    # the run that asks
], ids=["nothing", "skipped", "passed-again", "itself"])
def test_a_pass_counts_while_nothing_contradicts_it(script, later):
    assert _counts(script, _GitHub(PASS, *later))


@pytest.mark.parametrize("end", ["failure", "cancelled", "timed_out", "startup_failure", None])
@pytest.mark.parametrize("where", ["same-run", "another-run", "older-run-repeated"])
def test_any_later_execution_that_did_not_succeed_takes_it_back(script, end, where):
    """None of them had to save anything: with the cache down the pass used to
    survive the failure."""
    if where == "same-run":
        github = _GitHub((1, [(1, "success", 10), (2, end, 30)]))
    elif where == "another-run":
        github = _GitHub(PASS, (2, [(1, end, 30)]))
    else:
        github = _GitHub((0, [(1, "cancelled", 5), (2, end, 30)]), PASS)
    assert not _counts(script, github)


def test_a_failure_hidden_by_a_later_success_still_counts_against_it(script):
    """Its own success left a record of its own, with whatever inputs it had."""
    assert not _counts(script, _GitHub(PASS, (2, [(1, "failure", 20), (2, "success", 30)])))


def test_a_failure_before_the_pass_does_not(script):
    assert _counts(script, _GitHub((0, [(1, "failure", 5)]), PASS))
    github = _GitHub((1, [(1, "failure", 5), (2, "success", 10)]))
    assert _counts(script, github, "suite-engine-abc-1-2-passed")


@pytest.mark.parametrize("record", [
    "suite-engine-abc-1-2-passed",          # an attempt that never was
    "suite-engine-abc-1-1-started", "suite-engine-abc-1-1-passed-x", ""])
def test_a_record_that_names_no_pass_is_a_no(script, record):
    assert not _counts(script, _GitHub(PASS), record)


def test_a_job_that_failed_after_recording_its_pass_did_not_pass(script):
    assert not _counts(script, _GitHub((1, [(1, "failure", 10)])))


def test_only_runs_that_could_contradict_it_are_asked_about(script):
    github = _GitHub(*[(n, [(1, "success", 20)]) for n in range(100, 350)], PASS)
    assert _counts(script, github)
    assert sum("jobs?" in path for path in github.asked) == 1       # the pass itself
    assert sum("runs?" in path for path in github.asked) == 3       # every page


def test_a_pass_that_takes_too_many_questions_is_earned_again(script):
    many = [(n, [(1, "success", 9), (2, "skipped", 20)]) for n in range(100, 101 + script.MOST_RUNS)]
    assert not _counts(script, _GitHub(PASS, *many))
    assert _counts(script, _GitHub(PASS, *many[1:]))


def test_an_incomplete_answer_is_never_a_yes(script):
    class Short(_GitHub):
        def _page(self, path, name, items):
            answer = _GitHub._page(path, name, items)
            return {**answer, "total_count": answer["total_count"] + (name == "workflow_runs")}
    with pytest.raises(script.Unknown):
        _counts(script, Short(PASS))
    with pytest.raises(script.Unknown):
        _counts(script, type("Gone", (_GitHub,), {"_run": lambda self, n, jobs: {
            **_GitHub._run(self, n, jobs), "id": n + 1000}})(PASS))


@pytest.mark.parametrize("trouble", [OSError("down"), KeyError("jobs"), TimeoutError()])
def test_when_github_does_not_answer_the_job_runs(script, monkeypatch, capsys, trouble):
    def ask(path):
        raise trouble
    monkeypatch.setattr(script, "_ask", ask)
    monkeypatch.setenv("GITHUB_HEAD_REF", "claude/x")
    monkeypatch.setenv("GITHUB_RUN_ID", "99")
    assert script.main("suite-engine-abc-1-1-passed", JOB, "engine.yml") is False
    assert "Not confirmed" in capsys.readouterr().err
    monkeypatch.delenv("GITHUB_RUN_ID")
    assert script.main("suite-engine-abc-1-1-passed", JOB, "engine.yml") is False
