"""Step 9 acceptance tests: the check time limit (SPEC section 13.3).

The catastrophic pattern `(a+)+$` on thirty `a` and a `b` takes minutes without a limit. Tests pass
`--check-timeout 1` to stay fast, except one that relies on the default of 5 seconds.

Spec readings chosen: a `run` check error shows as an error row with reason `check_error` whose
detail names the check id and `check_timeout` (the existing rule for check errors); `--check-timeout`
takes a decimal number of seconds; "within the limit plus a small margin" is tested as under 15
seconds for a limit of 1 or 5 (process start-up counts).
"""

from __future__ import annotations

import time
from pathlib import Path

import pytest
from conftest import (
    agent_command,
    cli,
    error_rows,
    make_check,
    make_message,
    make_task,
    make_trace,
    seed_tasks,
    snapshot,
    trial_rows,
    write_agent,
    write_json,
)

BAD_REPLY = "a" * 30 + "b"
CATASTROPHIC = make_check("rx", "regex", pattern="(a+)+$")
J = {"id": "j1", "kind": "judge", "scope": "reply", "question": "Is it fine?"}
BAD_VALUES = ["0", "-1", "-0.5", "abc", ""]


def agent_replying(tmp_path: Path, text: str) -> str:
    body = f"print(json.dumps({{'reply': {text!r}}}))"
    return agent_command(write_agent(tmp_path, "agent", body))


def judge_logging(tmp_path: Path, log: Path) -> str:
    body = (
        f"open({str(log)!r}, 'a').write('called\\n')\n"
        "print(json.dumps({'grade': 'pass', 'reason': 'ok'}))"
    )
    return agent_command(write_agent(tmp_path, "judge", body))


# ------------------------------------------------------------ run


def test_run_times_out_a_catastrophic_pattern_and_goes_on(
    tmp_path: Path, set_dir: Path, work: Path
) -> None:
    seed_tasks(
        set_dir,
        work,
        make_task("a-bad", checks=[CATASTROPHIC]),
        make_task("b-ok"),
    )
    agent = agent_replying(tmp_path, BAD_REPLY + " sorry")
    start = time.monotonic()
    r = cli(
        "run", "--agent", agent, "--k", "1", "--label", "v1", "--run-id", "r1",
        "--check-timeout", "1", "--set", set_dir,
    )  # fmt: skip
    elapsed = time.monotonic() - start
    assert r.returncode == 0, r.stderr
    assert elapsed < 15
    errs = error_rows(set_dir, "r1")
    assert [(e["task_id"], e["reason"]) for e in errs] == [("a-bad", "check_error")]
    assert "rx" in errs[0]["detail"]
    assert "check_timeout" in errs[0]["detail"]
    # An error is unknown, never a pass or a fail: no trial row for it. The next task still ran.
    assert [(t["task_id"], t["grade"]) for t in trial_rows(set_dir, "r1")] == [("b-ok", "pass")]


def test_run_next_check_in_the_same_task_still_runs(
    tmp_path: Path, set_dir: Path, work: Path
) -> None:
    seed_tasks(set_dir, work, make_task("t", checks=[CATASTROPHIC, J]))
    log = tmp_path / "judge.log"
    r = cli(
        "run", "--agent", agent_replying(tmp_path, BAD_REPLY), "--judge", judge_logging(tmp_path, log),
        "--k", "1", "--label", "v1", "--run-id", "r1", "--check-timeout", "1", "--set", set_dir,
    )  # fmt: skip
    assert r.returncode == 0, r.stderr
    assert log.read_text(encoding="utf-8").count("called") == 1
    assert [e["reason"] for e in error_rows(set_dir, "r1")] == ["check_error"]


def test_run_default_limit_is_five_seconds(tmp_path: Path, set_dir: Path, work: Path) -> None:
    seed_tasks(set_dir, work, make_task("t", checks=[CATASTROPHIC]))
    start = time.monotonic()
    r = cli(
        "run", "--agent", agent_replying(tmp_path, BAD_REPLY), "--k", "1", "--label", "v1",
        "--run-id", "r1", "--set", set_dir,
    )  # fmt: skip
    elapsed = time.monotonic() - start
    assert r.returncode == 0, r.stderr
    assert 4 <= elapsed < 20  # the limit is about 5 seconds: not shorter, and it does return
    errs = error_rows(set_dir, "r1")
    assert [e["reason"] for e in errs] == ["check_error"]
    assert "check_timeout" in errs[0]["detail"]


def test_a_normal_pattern_is_unaffected_by_a_small_limit(
    tmp_path: Path, set_dir: Path, work: Path
) -> None:
    seed_tasks(set_dir, work, make_task("t", checks=[make_check("rx", "regex", pattern="so+rry")]))
    r = cli(
        "run", "--agent", agent_replying(tmp_path, "sorry"), "--k", "1", "--label", "v1",
        "--run-id", "r1", "--check-timeout", "0.5", "--set", set_dir,
    )  # fmt: skip
    assert r.returncode == 0, r.stderr
    assert [t["grade"] for t in trial_rows(set_dir, "r1")] == ["pass"]
    assert error_rows(set_dir, "r1") == []


@pytest.mark.parametrize("value", BAD_VALUES)
def test_run_refuses_a_bad_check_timeout(
    value: str, tmp_path: Path, set_dir: Path, work: Path
) -> None:
    seed_tasks(set_dir, work, make_task("t"))
    before = snapshot(set_dir)
    r = cli(
        "run", "--agent", agent_replying(tmp_path, "sorry"), "--k", "1", "--label", "v1",
        "--run-id", "r1", "--check-timeout", value, "--set", set_dir,
    )  # fmt: skip
    assert r.returncode == 2
    assert "unrecognized arguments" not in r.stderr  # the flag must exist and refuse the value
    assert "Traceback" not in r.stderr
    assert snapshot(set_dir) == before


# ------------------------------------------------------------ rejudge


@pytest.fixture
def source_run(tmp_path: Path, set_dir: Path, work: Path) -> str:
    """A finished run `src` (made with a small limit) whose task has a catastrophic regex check."""
    seed_tasks(set_dir, work, make_task("t", checks=[CATASTROPHIC]), make_task("ok"))
    r = cli(
        "run", "--agent", agent_replying(tmp_path, BAD_REPLY + " sorry"), "--k", "1",
        "--label", "v1", "--run-id", "src", "--check-timeout", "1", "--set", set_dir,
    )  # fmt: skip
    assert r.returncode == 0, r.stderr
    return agent_command(write_agent(tmp_path, "rj-judge", "print(json.dumps({'grade': 'pass'}))"))


def test_rejudge_times_out_a_catastrophic_pattern_and_goes_on(
    source_run: str, set_dir: Path
) -> None:
    start = time.monotonic()
    r = cli(
        "rejudge", "src", "--run-id", "rj", "--judge", source_run, "--check-timeout", "1",
        "--set", set_dir,
    )  # fmt: skip
    elapsed = time.monotonic() - start
    assert r.returncode == 0, r.stderr
    assert elapsed < 15
    errs = error_rows(set_dir, "rj")
    assert [(e["task_id"], e["reason"]) for e in errs] == [("t", "check_error")]
    assert "check_timeout" in errs[0]["detail"]
    assert [(t["task_id"], t["grade"]) for t in trial_rows(set_dir, "rj")] == [("ok", "pass")]


@pytest.mark.parametrize("value", BAD_VALUES)
def test_rejudge_refuses_a_bad_check_timeout(source_run: str, set_dir: Path, value: str) -> None:
    before = snapshot(set_dir)
    r = cli(
        "rejudge", "src", "--run-id", "rj", "--judge", source_run, "--check-timeout", value,
        "--set", set_dir,
    )  # fmt: skip
    assert r.returncode == 2
    assert "unrecognized arguments" not in r.stderr  # the flag must exist and refuse the value
    assert "Traceback" not in r.stderr
    assert snapshot(set_dir) == before


# ------------------------------------------------------------ grade-traces


@pytest.fixture
def traces_dir(tmp_path: Path) -> Path:
    d = tmp_path / "traces"
    trace = make_trace("tr1", [make_message("user", "hi"), make_message("assistant", BAD_REPLY)])
    write_json(d / "tr1.json", trace)
    return d


def conv_check(check_id: str, kind: str, **args: object) -> dict[str, object]:
    return {"id": check_id, "kind": kind, "scope": "conversation", **args}


def test_grade_traces_times_out_and_goes_on(tmp_path: Path, traces_dir: Path) -> None:
    checks = write_json(
        tmp_path / "checks.json",
        [
            conv_check("rx", "regex", pattern="(a+)+$"),
            conv_check("has-b", "contains", value="b"),
            conv_check("has-z", "contains", value="zzz"),
        ],
    )
    start = time.monotonic()
    r = cli(
        "grade-traces", "--traces", traces_dir, "--checks", checks, "--check-timeout", "1",
        "--json",
    )  # fmt: skip
    elapsed = time.monotonic() - start
    assert r.returncode == 0, r.stderr
    assert elapsed < 15
    by_id = {c["id"]: c for c in r.json()["checks"]}
    assert (by_id["rx"]["errors"], by_id["rx"]["failed"]) == (1, 0)
    assert by_id["rx"]["failed_traces"] == []
    assert (by_id["has-b"]["failed"], by_id["has-b"]["errors"]) == (0, 0)
    assert (by_id["has-z"]["failed"], by_id["has-z"]["errors"]) == (1, 0)
    assert by_id["has-z"]["failed_traces"] == ["tr1"]


@pytest.mark.parametrize("value", BAD_VALUES)
def test_grade_traces_refuses_a_bad_check_timeout(
    tmp_path: Path, traces_dir: Path, value: str
) -> None:
    checks = write_json(tmp_path / "checks.json", [conv_check("c", "contains", value="b")])
    out = tmp_path / "graded.json"
    r = cli(
        "grade-traces", "--traces", traces_dir, "--checks", checks, "--check-timeout", value,
        "--out", out,
    )  # fmt: skip
    assert r.returncode == 2
    assert "unrecognized arguments" not in r.stderr  # the flag must exist and refuse the value
    assert "Traceback" not in r.stderr
    assert not out.exists()
