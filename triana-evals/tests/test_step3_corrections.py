"""Step 3 acceptance tests: the four corrections after step 2 (SPEC section 10)."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
from conftest import add_task, agent_command, cli, make_check, make_task, snapshot, write_agent


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x]


def seed(set_dir: Path, work: Path, *tasks: dict[str, Any]) -> None:
    for t in tasks:
        r = add_task(set_dir, work, t)
        assert r.returncode == 0, r.stderr


def run_cmd(set_dir: Path, cmd: str, *extra: str, run_id: str = "r1", k: int = 1):
    return cli(
        "run", "--agent", cmd, "--k", str(k), "--label", "v1", "--run-id", run_id,
        "--set", set_dir, *extra,
    )  # fmt: skip


# ------------------------------------------------------------ state is type-strict


@pytest.mark.parametrize(
    ("expect", "end_state", "grade"),
    [
        ({"n": True}, {"n": 1}, "fail"),
        ({"n": 1}, {"n": True}, "fail"),
        ({"n": 0}, {"n": False}, "fail"),
        ({"n": 1}, {"n": "1"}, "fail"),
        ({"n": 1}, {"n": 1.0}, "pass"),
        ({"n": True}, {"n": True}, "pass"),
        ({"a.b": 1}, {"a": {}}, "fail"),
        ({"a.b": 1}, {"a": {"b": 1}}, "pass"),
        ({"a": {"b": 1}}, {"a": {"b": True}}, "fail"),
    ],
)
def test_state_check_is_type_strict(
    tmp_path: Path,
    set_dir: Path,
    work: Path,
    expect: dict[str, Any],
    end_state: dict[str, Any],
    grade: str,
) -> None:
    seed(set_dir, work, make_task("t1", checks=[make_check("s", "state", expect=expect)]))
    agent = write_agent(
        tmp_path, "st", f"print(json.dumps({{'reply': 'x', 'end_state': {end_state!r}}}))"
    )
    r = run_cmd(set_dir, agent_command(agent))
    assert r.returncode == 0, r.stderr
    run = set_dir / "runs" / "r1"
    rows = read_jsonl(run / "trials.jsonl")
    assert read_jsonl(run / "errors.jsonl") == []
    assert len(rows) == 1
    assert rows[0]["grade"] == grade


# ------------------------------------------------------------ default run id


def test_default_run_id_lowercases_label(tmp_path: Path, set_dir: Path, work: Path) -> None:
    seed(set_dir, work, make_task("t1"))
    agent = write_agent(tmp_path, "ok", "print(json.dumps({'reply': 'sorry'}))")
    r = cli(
        "run", "--agent", agent_command(agent), "--k", "1", "--label", "My Label",
        "--set", set_dir, "--json",
    )  # fmt: skip
    assert r.returncode == 0, r.stderr
    dirs = [p.name for p in (set_dir / "runs").iterdir()]
    assert len(dirs) == 1
    assert re.fullmatch(r"\d{8}-\d{6}-my-label", dirs[0])
    assert r.json()["run_id"] == dirs[0]


# ------------------------------------------------------------ resume identity


def flaky_agent(tmp_path: Path, name: str, log: Path, flag: Path) -> Path:
    """Logs every call; task `b` fails while the flag file exists."""
    body = (
        f"open({str(log)!r}, 'a').write(req['trial_id'] + '\\n')\n"
        f"if req['task_id'] == 'b' and os.path.exists({str(flag)!r}):\n"
        "    sys.exit(4)\n"
        "print(json.dumps({'reply': 'sorry'}))"
    )
    return write_agent(tmp_path, name, body)


def logging_judge(tmp_path: Path, log: Path) -> Path:
    body = (
        f"open({str(log)!r}, 'a').write('called\\n')\n"
        "print(json.dumps({'grade': 'pass', 'reason': 'ok'}))"
    )
    return write_agent(tmp_path, "judge", body)


def partial_run(tmp_path: Path, set_dir: Path, work: Path, *extra: str):
    """A run where task `b` errored, so a resume would have real work to do."""
    seed(set_dir, work, make_task("a"), make_task("b"))
    flag = tmp_path / "fail.flag"
    flag.write_text("x")
    log_x = tmp_path / "x.log"
    agent_x = flaky_agent(tmp_path, "agent_x", log_x, flag)
    r = run_cmd(set_dir, agent_command(agent_x), *extra)
    assert (set_dir / "runs" / "r1" / "manifest.json").exists(), r.stderr
    assert len(read_jsonl(set_dir / "runs" / "r1" / "errors.jsonl")) == 1
    return agent_x, log_x, flag


def test_resume_with_different_agent_exits_2_and_changes_nothing(
    tmp_path: Path, set_dir: Path, work: Path
) -> None:
    _, _, flag = partial_run(tmp_path, set_dir, work)
    flag.unlink()
    log_y = tmp_path / "y.log"
    agent_y = flaky_agent(tmp_path, "agent_y", log_y, flag)
    before = snapshot(set_dir / "runs" / "r1")
    r = cli("run", "--resume", "r1", "--agent", agent_command(agent_y), "--set", set_dir)
    assert r.returncode == 2
    assert not log_y.exists()
    assert snapshot(set_dir / "runs" / "r1") == before


def test_resume_adding_a_judge_exits_2_and_changes_nothing(
    tmp_path: Path, set_dir: Path, work: Path
) -> None:
    agent_x, log_x, flag = partial_run(tmp_path, set_dir, work)
    flag.unlink()
    calls_before = log_x.read_text(encoding="utf-8")
    judge_log = tmp_path / "judge.log"
    judge = logging_judge(tmp_path, judge_log)
    before = snapshot(set_dir / "runs" / "r1")
    r = cli(
        "run", "--resume", "r1", "--agent", agent_command(agent_x),
        "--judge", agent_command(judge), "--set", set_dir,
    )  # fmt: skip
    assert r.returncode == 2
    assert not judge_log.exists()
    assert log_x.read_text(encoding="utf-8") == calls_before
    assert snapshot(set_dir / "runs" / "r1") == before


def test_resume_dropping_the_judge_exits_2(tmp_path: Path, set_dir: Path, work: Path) -> None:
    judge = logging_judge(tmp_path, tmp_path / "judge.log")
    agent_x, _, flag = partial_run(tmp_path, set_dir, work, "--judge", agent_command(judge))
    flag.unlink()
    before = snapshot(set_dir / "runs" / "r1")
    r = cli("run", "--resume", "r1", "--agent", agent_command(agent_x), "--set", set_dir)
    assert r.returncode == 2
    assert snapshot(set_dir / "runs" / "r1") == before


def test_resume_with_identical_command_still_works(
    tmp_path: Path, set_dir: Path, work: Path
) -> None:
    agent_x, log_x, flag = partial_run(tmp_path, set_dir, work)
    flag.unlink()
    r = cli("run", "--resume", "r1", "--agent", agent_command(agent_x), "--set", set_dir)
    assert r.returncode == 0, r.stderr
    rows = read_jsonl(set_dir / "runs" / "r1" / "trials.jsonl")
    assert sorted(x["task_id"] for x in rows) == ["a", "b"]
    assert len(log_x.read_text(encoding="utf-8").splitlines()) == 3  # a, b (failed), b again


# ------------------------------------------------------------ socket response fields


def test_unknown_top_level_response_fields_are_ignored(
    tmp_path: Path, set_dir: Path, work: Path
) -> None:
    seed(set_dir, work, make_task("t1"))
    agent = write_agent(
        tmp_path,
        "extra",
        "print(json.dumps({'reply': 'sorry', 'usage': {'tokens': 5}, 'debug': 1}))",
    )
    r = run_cmd(set_dir, agent_command(agent))
    assert r.returncode == 0, r.stderr
    run = set_dir / "runs" / "r1"
    rows = read_jsonl(run / "trials.jsonl")
    assert [x["grade"] for x in rows] == ["pass"]
    assert read_jsonl(run / "errors.jsonl") == []


@pytest.mark.parametrize(
    "response",
    [
        {"reply": 5},
        {"reply": "sorry", "cost_usd": "free"},
        {"reply": "sorry", "latency_ms": "slow"},
        {"reply": "sorry", "tool_calls": "nope"},
    ],
)
def test_wrong_type_for_known_field_is_bad_shape(
    tmp_path: Path, set_dir: Path, work: Path, response: dict[str, Any]
) -> None:
    seed(set_dir, work, make_task("t1"))
    agent = write_agent(tmp_path, "bad", f"print(json.dumps({response!r}))")
    run_cmd(set_dir, agent_command(agent))
    run = set_dir / "runs" / "r1"
    assert read_jsonl(run / "trials.jsonl") == []
    errs = read_jsonl(run / "errors.jsonl")
    assert [e["reason"] for e in errs] == ["socket_bad_shape"]
