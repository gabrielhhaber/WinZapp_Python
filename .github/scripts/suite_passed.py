"""Whether a job's recorded pass still counts, from GitHub's own history of runs.

    python suite_passed.py "<record>" "<job name>" <workflow file>

prints `passed=true` or `passed=false` for $GITHUB_OUTPUT. The record is the name of
the cache entry a job saves as its last step, and ends in `-<run>-<attempt>-passed`.
It only says that some run passed with these inputs. What happened since is asked of
GitHub, which knows how every attempt ended without that attempt having to save
anything: a failure, a cancellation and a lost runner are all there, also when the
cache was down (.github/actions/suite-result/action.yml).

The pass counts when that attempt of the job did succeed and no execution of the same
job in this branch's pull request runs ended any other way afterwards. An execution
with other inputs that failed counts against it too: the job runs once more than it
had to. Whatever cannot be found out is a "no", and the job runs.
"""
import json
import os
import re
import subprocess
import sys
from datetime import datetime, timedelta
from urllib.parse import quote

#: Runs whose jobs are looked at, one question each. A pass that needs more than
#: this to be confirmed is old enough to be earned again.
MOST_RUNS = 60
PAGE = 100
#: Between a job's end and its run's `updated_at`.
SLACK = timedelta(minutes=5)


class Unknown(Exception):
    """GitHub did not answer everything that was asked."""


def _time(text):
    if not text:
        raise Unknown("a finished execution without its time")
    return datetime.fromisoformat(text.replace("Z", "+00:00"))


def _all(ask, path, name):
    """Every item of a listing; Unknown when some are missing."""
    found = {}
    for page in range(1, 11):
        answer = ask(f"{path}&per_page={PAGE}&page={page}")
        found.update((item["id"], item) for item in answer[name])
        if len(answer[name]) < PAGE:
            break
    if len(found) < answer["total_count"]:
        raise Unknown(f"{len(found)} of {answer['total_count']} {name}")
    return list(found.values())


def _executions(ask, run, job):
    return [item for item in _all(ask, f"runs/{run}/jobs?filter=all", "jobs") if item["name"] == job]


def still_passed(ask, record, job, workflow, branch, this_run) -> bool:
    """*ask*: a path under .../actions/ to its decoded answer."""
    match = re.search(r"-(\d+)-(\d+)-passed$", record)
    if not match:
        return False
    run, attempt = map(int, match.groups())
    passes = [item for item in _executions(ask, run, job)
              if item["run_attempt"] == attempt and item["conclusion"] == "success"]
    if len(passes) != 1:
        return False
    since = _time(passes[0]["completed_at"])

    runs = _all(ask, f"workflows/{workflow}/runs?branch={quote(branch, safe='')}&event=pull_request",
                "workflow_runs")
    if run not in {item["id"] for item in runs}:
        raise Unknown("the run that passed is not listed")
    # A run that succeeded at its first attempt has no failed job in it.
    asked = [item["id"] for item in runs if item["id"] != this_run
             and (item["status"] != "completed" or _time(item["updated_at"]) >= since - SLACK)
             and (item["conclusion"] != "success" or item["run_attempt"] > 1)]
    if len(asked) > MOST_RUNS:
        return False
    return not any(
        item["conclusion"] not in ("success", "skipped")
        and (item["status"] != "completed" or _time(item["completed_at"]) >= since)
        for other in asked for item in _executions(ask, other, job))


def _ask(path):
    answer = subprocess.run(["gh", "api", f"repos/{os.environ['GITHUB_REPOSITORY']}/actions/{path}"],
                            capture_output=True, check=True, timeout=60).stdout
    return json.loads(answer)


def main(record, job, workflow) -> bool:
    try:
        return still_passed(_ask, record, job, workflow, os.environ["GITHUB_HEAD_REF"],
                            int(os.environ["GITHUB_RUN_ID"]))
    except Exception as error:      # in doubt the job runs
        print(f"Not confirmed ({type(error).__name__}): {error}", file=sys.stderr)
        return False


if __name__ == "__main__":
    print(f"passed={str(main(*sys.argv[1:4])).lower()}")
