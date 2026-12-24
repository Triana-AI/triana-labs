"""Step 5 acceptance tests: the `judge` check kind in `run` (SPEC sections 4, 5, 10)."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

import pytest
from conftest import (
    SCHEMA,
    agent_command,
    cli,
    error_rows,
    make_check,
    make_task,
    read_jsonl,
    scripted_agent,
    seed_tasks,
    trial_rows,
    write_agent,
)

JUDGE_OK_BODY = (
    "text = req['text']\n"
    "print(json.dumps({'grade': 'pass' if 'GOOD' in text else 'fail',"
    " 'reason': 'q=' + req['question'] + ';n=' + str(len(text))}))"
)


def judge_ok(tmp_path: Path, name: str = "judge") -> Path:
    return write_agent(tmp_path, name, JUDGE_OK_BODY)


def logging_judge(tmp_path: Path, log: Path, name: str = "judge-log") -> Path:
    body = f"open({str(log)!r}, 'a').write(json.dumps(req) + '\\n')\n" + JUDGE_OK_BODY
    return write_agent(tmp_path, name, body)


def do_run(
    set_dir: Path,
    agent: Path,
    judge: Path | None,
    *extra: str,
    k: int = 1,
) -> Any:
    args = [
        "run", "--agent", agent_command(agent), "--k", str(k), "--label", "v1",
        "--run-id", "r1", "--set", str(set_dir),
    ]  # fmt: skip
    if judge is not None:
        args += ["--judge", agent_command(judge)]
    return cli(*args, *extra)


def judge_task(task_id: str = "t1", **overrides: Any) -> dict[str, Any]:
    checks = [make_check("j-polite", "judge", question="Is it polite?")]
    return make_task(task_id, checks=checks, **overrides)


# ------------------------------------------------------------ grade and reason recorded


def test_judge_grade_and_reason_land_in_trial_rows(
    tmp_path: Path, set_dir: Path, work: Path
) -> None:
    seed_tasks(set_dir, work, judge_task())
    agent = scripted_agent(tmp_path, "agent", {"t1/0": "GOOD answer", "t1/1": "bad answer"})
    r = do_run(set_dir, agent, judge_ok(tmp_path), k=2)
    assert r.returncode == 0, r.stderr
    rows = {t["trial"]: t for t in trial_rows(set_dir, "r1")}
    assert set(rows) == {0, 1}
    assert error_rows(set_dir, "r1") == []
    assert rows[0]["grade"] == "pass"
    assert rows[1]["grade"] == "fail"
    for trial, reply, result in ((0, "GOOD answer", "pass"), (1, "bad answer", "fail")):
        checks = rows[trial]["checks"]
        assert len(checks) == 1
        assert set(checks[0]) == {"id", "result", "reason"}
        assert checks[0]["id"] == "j-polite"
        assert checks[0]["result"] == result
        # The stub builds its reason from the question and the text length it was sent.
        assert checks[0]["reason"] == f"q=Is it polite?;n={len(reply)}"


def test_judge_combined_with_code_check(tmp_path: Path, set_dir: Path, work: Path) -> None:
    checks = [
        make_check("c1", "contains", value="sorry"),
        make_check("j-polite", "judge", question="Is it polite?"),
    ]
    seed_tasks(set_dir, work, make_task("t1", checks=checks))
    replies = {"t1/0": "sorry GOOD", "t1/1": "GOOD only", "t1/2": "sorry only"}
    agent = scripted_agent(tmp_path, "agent", replies)
    r = do_run(set_dir, agent, judge_ok(tmp_path), k=3)
    assert r.returncode == 0, r.stderr
    rows = {t["trial"]: t for t in trial_rows(set_dir, "r1")}
    outcome = {i: {c["id"]: c["result"] for c in rows[i]["checks"]} for i in rows}
    assert outcome == {
        0: {"c1": "pass", "j-polite": "pass"},
        1: {"c1": "fail", "j-polite": "pass"},
        2: {"c1": "pass", "j-polite": "fail"},
    }
    assert [rows[i]["grade"] for i in (0, 1, 2)] == ["pass", "fail", "fail"]


# ------------------------------------------------------------ request envelope


def test_judge_request_envelope_and_text_by_scope(
    tmp_path: Path, set_dir: Path, work: Path
) -> None:
    checks = [
        make_check("j-reply", "judge", question="Q-reply?"),
        {"id": "j-conv", "kind": "judge", "scope": "conversation", "question": "Q-conv?"},
    ]
    task = make_task("t1", checks=checks)
    seed_tasks(set_dir, work, task)
    log = tmp_path / "judge.log"
    agent = scripted_agent(tmp_path, "agent", {}, default="GOOD reply")
    r = do_run(set_dir, agent, logging_judge(tmp_path, log), k=3)
    assert r.returncode == 0, r.stderr
    reqs = read_jsonl(log)
    # One judge call per judge check per trial.
    assert len(reqs) == 3 * 2
    by_question: dict[str, list[dict[str, Any]]] = {}
    for q in reqs:
        by_question.setdefault(q["question"], []).append(q)
    assert set(by_question) == {"Q-reply?", "Q-conv?"}
    for q in reqs:
        assert set(q) == {"schema", "socket", "question", "text"}
        assert q["schema"] == SCHEMA
        assert q["socket"] == "judge"
    assert all(q["text"] == "GOOD reply" for q in by_question["Q-reply?"])
    conv = (
        "user: Hello, I need help.\nassistant: Sure, what is wrong?\n"
        "user: My order is late.\nassistant: GOOD reply"
    )
    assert all(q["text"] == conv for q in by_question["Q-conv?"])


# ------------------------------------------------------------ identity in the manifest


def test_manifest_records_judge_identity(tmp_path: Path, set_dir: Path, work: Path) -> None:
    seed_tasks(set_dir, work, judge_task())
    judge = judge_ok(tmp_path)
    agent = scripted_agent(tmp_path, "agent", {}, default="GOOD")
    r = do_run(set_dir, agent, judge)
    assert r.returncode == 0, r.stderr
    manifest = json.loads((set_dir / "runs" / "r1" / "manifest.json").read_text(encoding="utf-8"))
    cmd = agent_command(judge)
    assert manifest["sockets"]["judge"] == {
        "command": cmd,
        "identity": hashlib.sha256(cmd.encode("utf-8")).hexdigest()[:12],
        "lock": None,
    }
    assert manifest["sockets"]["agent"]["command"] == agent_command(agent)
    assert manifest["sockets"]["user"] is None


def test_manifest_judge_is_null_without_judge_flag(
    tmp_path: Path, set_dir: Path, work: Path
) -> None:
    seed_tasks(set_dir, work, make_task("t1"))
    r = do_run(set_dir, scripted_agent(tmp_path, "agent", {}), None)
    assert r.returncode == 0, r.stderr
    manifest = json.loads((set_dir / "runs" / "r1" / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["sockets"]["judge"] is None


# ------------------------------------------------------------ judge failures are errors


def broken_judges(tmp_path: Path) -> dict[str, Path]:
    return {
        "exit": write_agent(tmp_path, "j-exit", "sys.stderr.write('boom')\nsys.exit(3)"),
        "not-json": write_agent(tmp_path, "j-nj", "print('this is not json')"),
        "array": write_agent(tmp_path, "j-arr", "print(json.dumps(['pass']))"),
        "no-grade": write_agent(tmp_path, "j-ng", "print(json.dumps({'reason': 'x'}))"),
        "bad-grade-value": write_agent(
            tmp_path, "j-bg", "print(json.dumps({'grade': 'maybe', 'reason': 'x'}))"
        ),
        "grade-not-string": write_agent(
            tmp_path, "j-gn", "print(json.dumps({'grade': True, 'reason': 'x'}))"
        ),
        "timeout": write_agent(tmp_path, "j-slow", "time.sleep(30)"),
    }


@pytest.mark.parametrize(
    "case",
    ["exit", "not-json", "array", "no-grade", "bad-grade-value", "grade-not-string", "timeout"],
)
def test_judge_failure_is_error_never_pass_or_fail(
    tmp_path: Path, set_dir: Path, work: Path, case: str
) -> None:
    seed_tasks(set_dir, work, judge_task("a-judge"), make_task("b-plain"))
    agent = scripted_agent(tmp_path, "agent", {})
    extra = ["--timeout", "1"] if case == "timeout" else []
    r = do_run(set_dir, agent, broken_judges(tmp_path)[case], *extra)
    assert r.returncode == 0, r.stderr
    manifest = json.loads((set_dir / "runs" / "r1" / "manifest.json").read_text(encoding="utf-8"))
    assert manifest["status"] == "complete"
    # No trial row for the judged task; the plain task still runs and passes.
    assert [t["task_id"] for t in trial_rows(set_dir, "r1")] == ["b-plain"]
    errs = error_rows(set_dir, "r1")
    assert len(errs) == 1
    e = errs[0]
    assert e["task_id"] == "a-judge"
    assert e["trial"] == 0
    assert e["reason"] == "check_error"
    detail = json.dumps(e["detail"])
    assert "j-polite" in detail
    assert "judge_socket_failed" in detail


def test_judge_error_beats_failed_code_check(tmp_path: Path, set_dir: Path, work: Path) -> None:
    checks = [
        make_check("c1", "contains", value="refund"),
        make_check("j-polite", "judge", question="Is it polite?"),
    ]
    seed_tasks(set_dir, work, make_task("t1", checks=checks))
    judge = write_agent(tmp_path, "j-exit", "sys.exit(1)")
    r = do_run(set_dir, scripted_agent(tmp_path, "agent", {}), judge)
    assert r.returncode == 0, r.stderr
    assert trial_rows(set_dir, "r1") == []
    errs = error_rows(set_dir, "r1")
    assert [e["reason"] for e in errs] == ["check_error"]


def test_judge_check_without_judge_flag_names_the_check(
    tmp_path: Path, set_dir: Path, work: Path
) -> None:
    seed_tasks(set_dir, work, judge_task("a-judge"), make_task("b-plain"))
    r = do_run(set_dir, scripted_agent(tmp_path, "agent", {}), None)
    assert r.returncode == 0, r.stderr
    assert [t["task_id"] for t in trial_rows(set_dir, "r1")] == ["b-plain"]
    errs = error_rows(set_dir, "r1")
    assert len(errs) == 1
    assert errs[0]["task_id"] == "a-judge"
    assert errs[0]["reason"] == "check_error"
    detail = json.dumps(errs[0]["detail"])
    assert "j-polite" in detail
    assert "judge_socket_missing" in detail


# ------------------------------------------------------------ retries apply to the judge


def flaky_judge(tmp_path: Path, log: Path, flag: Path) -> Path:
    body = (
        f"open({str(log)!r}, 'a').write('call\\n')\n"
        f"if not os.path.exists({str(flag)!r}):\n"
        f"    open({str(flag)!r}, 'w').write('x')\n"
        "    sys.exit(1)\n" + JUDGE_OK_BODY
    )
    return write_agent(tmp_path, "j-flaky", body)


def test_judge_retry_recovers_and_leaves_no_error_row(
    tmp_path: Path, set_dir: Path, work: Path
) -> None:
    seed_tasks(set_dir, work, judge_task())
    log, flag = tmp_path / "calls.log", tmp_path / "flag"
    agent = scripted_agent(tmp_path, "agent", {}, default="GOOD")
    r = do_run(set_dir, agent, flaky_judge(tmp_path, log, flag), "--retries", "1")
    assert r.returncode == 0, r.stderr
    assert len(log.read_text(encoding="utf-8").splitlines()) == 2
    rows = trial_rows(set_dir, "r1")
    assert [t["grade"] for t in rows] == ["pass"]
    assert error_rows(set_dir, "r1") == []


def test_judge_failure_is_not_retried_by_default(tmp_path: Path, set_dir: Path, work: Path) -> None:
    seed_tasks(set_dir, work, judge_task())
    log, flag = tmp_path / "calls.log", tmp_path / "flag"
    agent = scripted_agent(tmp_path, "agent", {}, default="GOOD")
    r = do_run(set_dir, agent, flaky_judge(tmp_path, log, flag))
    assert r.returncode == 0, r.stderr
    assert len(log.read_text(encoding="utf-8").splitlines()) == 1
    assert trial_rows(set_dir, "r1") == []
    assert [e["reason"] for e in error_rows(set_dir, "r1")] == ["check_error"]
