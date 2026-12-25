"""Step 2 acceptance tests: `run` and `run --resume` (SPEC sections 3, 4, 5, 6)."""

from __future__ import annotations

import hashlib
import json
import re
from pathlib import Path
from typing import Any

import pytest
from conftest import (
    SCHEMA,
    add_task,
    agent_command,
    cli,
    make_check,
    make_task,
    snapshot,
    write_agent,
)

TS = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")


def read_jsonl(path: Path) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    return [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x]


def run_dir(set_dir: Path, run_id: str) -> Path:
    return set_dir / "runs" / run_id


def trials(set_dir: Path, run_id: str) -> list[dict[str, Any]]:
    return read_jsonl(run_dir(set_dir, run_id) / "trials.jsonl")


def errors(set_dir: Path, run_id: str) -> list[dict[str, Any]]:
    return read_jsonl(run_dir(set_dir, run_id) / "errors.jsonl")


def manifest(set_dir: Path, run_id: str) -> dict[str, Any]:
    return json.loads((run_dir(set_dir, run_id) / "manifest.json").read_text(encoding="utf-8"))


def do_run(
    set_dir: Path,
    agent: Path | str,
    *extra: str,
    run_id: str | None = "r1",
    k: int = 1,
    label: str | None = "v1",
):
    cmd = agent_command(agent) if isinstance(agent, Path) else agent
    args: list[str] = ["run", "--agent", cmd, "--k", str(k), "--set", str(set_dir)]
    if label is not None:
        args += ["--label", label]
    if run_id is not None:
        args += ["--run-id", run_id]
    return cli(*args, *extra)


def reply_agent(tmp_path: Path, response: dict[str, Any], name: str = "fixed") -> Path:
    return write_agent(tmp_path, name, f"print(json.dumps({response!r}))")


def logging_agent(
    tmp_path: Path, log: Path, response: dict[str, Any] | None = None, name: str = "logger"
) -> Path:
    resp = response if response is not None else {"reply": "ok"}
    body = (
        f"with open({str(log)!r}, 'a') as f:\n"
        "    f.write(json.dumps(req) + '\\n')\n"
        f"print(json.dumps({resp!r}))"
    )
    return write_agent(tmp_path, name, body)


def seed(set_dir: Path, work: Path, *tasks: dict[str, Any]) -> None:
    for t in tasks:
        r = add_task(set_dir, work, t)
        assert r.returncode == 0, r.stderr


def one_check_run(
    tmp_path: Path,
    set_dir: Path,
    work: Path,
    check: dict[str, Any],
    response: dict[str, Any],
    **task_overrides: Any,
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    seed(set_dir, work, make_task("t1", checks=[check], **task_overrides))
    agent = reply_agent(tmp_path, response)
    r = do_run(set_dir, agent)
    assert r.returncode == 0, r.stderr
    return trials(set_dir, "r1"), errors(set_dir, "r1")


def call(name: str, **arguments: Any) -> dict[str, Any]:
    return {"name": name, "arguments": arguments, "result": None}


# ------------------------------------------------------------ 1. successful run


def test_successful_run_manifest_trials_transcripts(
    tmp_path: Path, set_dir: Path, work: Path
) -> None:
    seed(
        set_dir,
        work,
        make_task("a1"),
        make_task("b2", checks=[make_check("c9", "contains", value="ok")]),
    )
    version = cli("tasks", "list", "--json", "--set", set_dir).json()["set_version"]
    agent = reply_agent(tmp_path, {"reply": "ok, sorry"})
    r = do_run(set_dir, agent, "--note", "first try", k=3)
    assert r.returncode == 0, r.stderr

    m = manifest(set_dir, "r1")
    assert set(m) == {
        "schema",
        "run_id",
        "set_version",
        "agent_label",
        "git_commit",
        "sockets",
        "k",
        "note",
        "task_ids",
        "started_at",
        "ended_at",
        "status",
        "rejudged_from",
        "scrubbed",
        "scrub_fields",
    }
    assert m["schema"] == SCHEMA
    assert m["run_id"] == "r1"
    assert m["status"] == "complete"
    assert m["set_version"] == version
    assert m["k"] == 3
    assert m["agent_label"] == "v1"
    assert m["note"] == "first try"
    assert sorted(m["task_ids"]) == ["a1", "b2"]
    cmd = agent_command(agent)
    assert m["sockets"]["agent"] == {
        "command": cmd,
        "identity": hashlib.sha256(cmd.encode("utf-8")).hexdigest()[:12],
        "lock": None,
    }
    assert m["sockets"]["judge"] is None
    assert m["rejudged_from"] is None
    assert m["sockets"]["user"] is None
    assert m["git_commit"] is None or isinstance(m["git_commit"], str)
    assert TS.match(m["started_at"])
    assert TS.match(m["ended_at"])

    rows = trials(set_dir, "r1")
    assert len(rows) == 6
    assert errors(set_dir, "r1") == []
    for row in rows:
        assert set(row) == {
            "schema",
            "run_id",
            "task_id",
            "trial",
            "grade",
            "checks",
            "cost_usd",
            "latency_ms",
            "judge_latency_ms",
            "judge_cost_usd",
            "turns",
            "triage",
        }
        assert row["schema"] == SCHEMA
        assert row["run_id"] == "r1"
        assert row["grade"] == "pass"
        assert row["triage"] is None
        for c in row["checks"]:
            assert set(c) == {"id", "result", "reason"}
            assert c["result"] == "pass"
    assert sorted((r_["task_id"], r_["trial"]) for r_ in rows) == [
        (t, i) for t in ("a1", "b2") for i in range(3)
    ]
    assert [c["id"] for c in next(x for x in rows if x["task_id"] == "b2")["checks"]] == ["c9"]

    for t in ("a1", "b2"):
        for i in range(3):
            tp = run_dir(set_dir, "r1") / "transcripts" / f"{t}__{i}.json"
            assert tp.exists()
            assert json.loads(tp.read_text(encoding="utf-8")) is not None


def test_note_is_null_when_not_given(tmp_path: Path, set_dir: Path, work: Path) -> None:
    seed(set_dir, work, make_task("a1"))
    r = do_run(set_dir, reply_agent(tmp_path, {"reply": "sorry"}))
    assert r.returncode == 0, r.stderr
    assert manifest(set_dir, "r1")["note"] is None


def test_run_without_run_id_generates_one(tmp_path: Path, set_dir: Path, work: Path) -> None:
    seed(set_dir, work, make_task("a1"))
    r = do_run(set_dir, reply_agent(tmp_path, {"reply": "sorry"}), run_id=None)
    assert r.returncode == 0, r.stderr
    dirs = [p for p in (set_dir / "runs").iterdir() if p.is_dir()]
    assert len(dirs) == 1
    assert manifest(set_dir, dirs[0].name)["run_id"] == dirs[0].name


# ------------------------------------------------------------ 2. request envelope


def test_request_envelope(tmp_path: Path, set_dir: Path, work: Path) -> None:
    ctx = {"user_tier": "gold", "nested": {"a": [1, 2]}}
    task = make_task("a1", context=ctx)
    seed(set_dir, work, task, make_task("b2"))
    log = tmp_path / "requests.jsonl"
    agent = logging_agent(tmp_path, log)
    r = do_run(set_dir, agent, k=2)
    assert r.returncode == 0, r.stderr
    reqs = read_jsonl(log)
    assert len(reqs) == 4  # one call per trial for replay tasks
    seen = set()
    for req in reqs:
        assert req["schema"] == SCHEMA
        assert req["socket"] == "agent"
        assert req["reset"] is True
        run_id, task_id, trial = req["trial_id"].split("/")
        assert run_id == "r1"
        assert req["task_id"] == task_id
        seen.add((task_id, int(trial)))
        if task_id == "a1":
            assert req["context"] == ctx
            assert req["messages"] == task["conversation"]
    assert seen == {("a1", 0), ("a1", 1), ("b2", 0), ("b2", 1)}


# ------------------------------------------------------------ 3. check kinds

SORRY = {"reply": "I am Sorry about that"}
CALLS = {"reply": "done", "tool_calls": [call("lookup", id=5, x=1)]}
TWO_LOOKUPS = {"reply": "done", "tool_calls": [call("lookup", id=1), call("lookup", id=2)]}

CHECK_CASES: list[tuple[str, dict[str, Any], dict[str, Any], str]] = [
    ("contains-ci-pass", make_check("k", "contains", value="sorry"), SORRY, "pass"),
    ("contains-miss", make_check("k", "contains", value="refund"), SORRY, "fail"),
    (
        "contains-cs-fail",
        make_check("k", "contains", value="sorry", case_sensitive=True),
        SORRY,
        "fail",
    ),
    (
        "contains-cs-pass",
        make_check("k", "contains", value="Sorry", case_sensitive=True),
        SORRY,
        "pass",
    ),
    ("not-contains-pass", make_check("k", "not_contains", value="refund"), SORRY, "pass"),
    (
        "not-contains-ci-fail",
        make_check("k", "not_contains", value="SORRY"),
        SORRY,
        "fail",
    ),
    (
        "not-contains-cs-pass",
        make_check("k", "not_contains", value="SORRY", case_sensitive=True),
        SORRY,
        "pass",
    ),
    (
        "regex-pass",
        make_check("k", "regex", pattern=r"order #\d+"),
        {"reply": "your order #123 shipped"},
        "pass",
    ),
    (
        "regex-fail",
        make_check("k", "regex", pattern=r"order #\d+"),
        {"reply": "your order shipped"},
        "fail",
    ),
    ("tool-called-pass", make_check("k", "tool_called", name="lookup"), CALLS, "pass"),
    ("tool-called-other-name", make_check("k", "tool_called", name="refund"), CALLS, "fail"),
    (
        "tool-called-args-subset",
        make_check("k", "tool_called", name="lookup", arguments={"id": 5}),
        CALLS,
        "pass",
    ),
    (
        "tool-called-args-diff-value",
        make_check("k", "tool_called", name="lookup", arguments={"id": 6}),
        CALLS,
        "fail",
    ),
    (
        "tool-called-times-ok",
        make_check("k", "tool_called", name="lookup", times=1),
        CALLS,
        "pass",
    ),
    (
        "tool-called-times-too-few",
        make_check("k", "tool_called", name="lookup", times=2),
        CALLS,
        "fail",
    ),
    (
        "tool-called-times-two-ok",
        make_check("k", "tool_called", name="lookup", times=2),
        TWO_LOOKUPS,
        "pass",
    ),
    (
        "tool-called-times-exact-not-atleast",
        make_check("k", "tool_called", name="lookup", times=1),
        TWO_LOOKUPS,
        "fail",
    ),
    ("tool-not-called-pass", make_check("k", "tool_not_called", name="refund"), CALLS, "pass"),
    ("tool-not-called-fail", make_check("k", "tool_not_called", name="lookup"), CALLS, "fail"),
    (
        "tool-order-adjacent",
        make_check("k", "tool_order", names=["a", "b"]),
        {"reply": "x", "tool_calls": [call("a"), call("b")]},
        "pass",
    ),
    (
        "tool-order-gap",
        make_check("k", "tool_order", names=["a", "b"]),
        {"reply": "x", "tool_calls": [call("a"), call("z"), call("b")]},
        "pass",
    ),
    (
        "tool-order-wrong",
        make_check("k", "tool_order", names=["a", "b"]),
        {"reply": "x", "tool_calls": [call("b"), call("a")]},
        "fail",
    ),
    (
        "tool-order-missing",
        make_check("k", "tool_order", names=["a", "b"]),
        {"reply": "x", "tool_calls": [call("a")]},
        "fail",
    ),
    (
        "max-turns-ok",
        {"id": "k", "kind": "max_turns", "scope": "conversation", "value": 2},
        {"reply": "x"},
        "pass",
    ),
    (
        "max-turns-over",
        {"id": "k", "kind": "max_turns", "scope": "conversation", "value": 1},
        {"reply": "x"},
        "fail",
    ),
    (
        "state-flat-pass",
        make_check("k", "state", expect={"status": "open"}),
        {"reply": "x", "end_state": {"status": "open", "a": {"b": 3}}},
        "pass",
    ),
    (
        "state-dotted-pass",
        make_check("k", "state", expect={"a.b": 3}),
        {"reply": "x", "end_state": {"status": "open", "a": {"b": 3}}},
        "pass",
    ),
    (
        "state-flat-mismatch",
        make_check("k", "state", expect={"status": "closed"}),
        {"reply": "x", "end_state": {"status": "open", "a": {"b": 3}}},
        "fail",
    ),
    (
        "state-dotted-mismatch",
        make_check("k", "state", expect={"a.b": 4}),
        {"reply": "x", "end_state": {"status": "open", "a": {"b": 3}}},
        "fail",
    ),
]


@pytest.mark.parametrize(
    ("check", "response", "expected"),
    [pytest.param(c, r, e, id=i) for i, c, r, e in CHECK_CASES],
)
def test_code_check_kinds(
    tmp_path: Path,
    set_dir: Path,
    work: Path,
    check: dict[str, Any],
    response: dict[str, Any],
    expected: str,
) -> None:
    rows, errs = one_check_run(tmp_path, set_dir, work, check, response)
    assert errs == []
    assert len(rows) == 1
    assert rows[0]["grade"] == expected
    assert [(c["id"], c["result"]) for c in rows[0]["checks"]] == [("k", expected)]


# ------------------------------------------------------------ 4. scope

EARLIER_CALL_CONVO = [
    {"role": "user", "text": "Hello, I need help.", "tool_calls": []},
    {
        "role": "assistant",
        "text": "Looking.",
        "tool_calls": [{"name": "lookup", "arguments": {}, "result": None}],
    },
    {"role": "user", "text": "My order is late.", "tool_calls": []},
]


@pytest.mark.parametrize(
    ("check", "expected_reply", "expected_conversation"),
    [
        pytest.param(
            {"kind": "contains", "value": "hello, i need help"}, "fail", "pass", id="contains-old"
        ),
        pytest.param(
            {"kind": "contains", "value": "assistant: all fine"},
            "fail",
            "pass",
            id="contains-role-prefix-reply",
        ),
        pytest.param(
            {"kind": "not_contains", "value": "my order is late"},
            "pass",
            "fail",
            id="not-contains-old",
        ),
        pytest.param(
            {"kind": "tool_called", "name": "lookup"}, "fail", "pass", id="tool-earlier-called"
        ),
        pytest.param(
            {"kind": "tool_not_called", "name": "lookup"},
            "pass",
            "fail",
            id="tool-earlier-not-called",
        ),
    ],
)
def test_scope_reply_vs_conversation(
    tmp_path: Path,
    set_dir: Path,
    work: Path,
    check: dict[str, Any],
    expected_reply: str,
    expected_conversation: str,
) -> None:
    results = {}
    for scope, expected in (("reply", expected_reply), ("conversation", expected_conversation)):
        d = tmp_path / scope
        d.mkdir()
        sd, wk = d / "set", d / "work"
        sd.mkdir()
        wk.mkdir()
        task = make_task(
            "t1",
            conversation=EARLIER_CALL_CONVO,
            checks=[{"id": "k", "scope": scope, **check}],
        )
        seed(sd, wk, task)
        r = do_run(sd, reply_agent(d, {"reply": "all fine"}))
        assert r.returncode == 0, r.stderr
        rows = trials(sd, "r1")
        assert len(rows) == 1
        results[scope] = rows[0]["grade"]
        assert results[scope] == expected, scope


def test_conversation_scope_text_has_role_prefix_on_new_reply(
    tmp_path: Path, set_dir: Path, work: Path
) -> None:
    check = {"id": "k", "kind": "contains", "scope": "conversation", "value": "assistant: all fine"}
    rows, _ = one_check_run(tmp_path, set_dir, work, check, {"reply": "all fine"})
    assert rows[0]["grade"] == "pass"


# ------------------------------------------------------------ 5. grade rule


def test_grade_rule_all_pass_and_one_fail(tmp_path: Path, set_dir: Path, work: Path) -> None:
    seed(
        set_dir,
        work,
        make_task(
            "all-pass",
            checks=[
                make_check("c1", "contains", value="sorry"),
                make_check("c2", "not_contains", value="refund"),
            ],
        ),
        make_task(
            "one-fail",
            checks=[
                make_check("c1", "contains", value="sorry"),
                make_check("c2", "contains", value="refund"),
            ],
        ),
    )
    r = do_run(set_dir, reply_agent(tmp_path, {"reply": "sorry"}))
    assert r.returncode == 0, r.stderr
    by_task = {row["task_id"]: row for row in trials(set_dir, "r1")}
    assert by_task["all-pass"]["grade"] == "pass"
    assert [(c["id"], c["result"]) for c in by_task["all-pass"]["checks"]] == [
        ("c1", "pass"),
        ("c2", "pass"),
    ]
    assert by_task["one-fail"]["grade"] == "fail"
    assert [(c["id"], c["result"]) for c in by_task["one-fail"]["checks"]] == [
        ("c1", "pass"),
        ("c2", "fail"),
    ]


# ------------------------------------------------------------ 6. error rows

ERROR_FIELDS = {"schema", "run_id", "task_id", "trial", "reason", "detail"}


def assert_single_error(set_dir: Path, task_id: str, reason: str | None) -> dict[str, Any]:
    errs = errors(set_dir, "r1")
    mine = [e for e in errs if e["task_id"] == task_id]
    assert len(mine) == 1
    e = mine[0]
    assert set(e) == ERROR_FIELDS
    assert e["schema"] == SCHEMA
    assert e["run_id"] == "r1"
    assert e["trial"] == 0
    assert isinstance(e["reason"], str)
    assert e["reason"]
    if reason is not None:
        assert e["reason"] == reason
    assert not [t for t in trials(set_dir, "r1") if t["task_id"] == task_id]
    return e


def broken_agent_cases(tmp_path: Path) -> dict[str, tuple[Path, str]]:
    return {
        "exit": (
            write_agent(tmp_path, "exit", "sys.stderr.write('boom')\nsys.exit(3)"),
            "socket_exit",
        ),
        "not-json": (write_agent(tmp_path, "nj", "print('this is not json')"), "socket_bad_json"),
        "array": (write_agent(tmp_path, "arr", "print(json.dumps([1, 2]))"), "socket_bad_json"),
        "no-reply": (
            write_agent(tmp_path, "nr", "print(json.dumps({'tool_calls': []}))"),
            "socket_bad_shape",
        ),
        "timeout": (write_agent(tmp_path, "slow", "time.sleep(30)"), "socket_timeout"),
    }


@pytest.mark.parametrize("case", ["exit", "not-json", "array", "no-reply", "timeout"])
def test_socket_failures_become_error_rows(
    tmp_path: Path, set_dir: Path, work: Path, case: str
) -> None:
    agent, reason = broken_agent_cases(tmp_path)[case]
    seed(set_dir, work, make_task("a1"))
    extra = ["--timeout", "1"] if case == "timeout" else []
    r = do_run(set_dir, agent, *extra)
    assert r.returncode == 0, r.stderr
    assert manifest(set_dir, "r1")["status"] == "complete"
    assert trials(set_dir, "r1") == []
    assert len(errors(set_dir, "r1")) == 1
    assert_single_error(set_dir, "a1", reason)


def test_error_task_does_not_stop_other_tasks(tmp_path: Path, set_dir: Path, work: Path) -> None:
    seed(set_dir, work, make_task("a-bad"), make_task("b-good"))
    agent = write_agent(
        tmp_path,
        "mixed",
        "if req['task_id'] == 'a-bad':\n    sys.exit(1)\nprint(json.dumps({'reply': 'sorry'}))",
    )
    r = do_run(set_dir, agent)
    assert r.returncode == 0, r.stderr
    assert manifest(set_dir, "r1")["status"] == "complete"
    assert [t["task_id"] for t in trials(set_dir, "r1")] == ["b-good"]
    assert trials(set_dir, "r1")[0]["grade"] == "pass"
    assert_single_error(set_dir, "a-bad", "socket_exit")


def test_state_check_without_end_state_is_error(tmp_path: Path, set_dir: Path, work: Path) -> None:
    seed(
        set_dir,
        work,
        make_task("a-state", checks=[make_check("s", "state", expect={"x": 1})]),
        make_task("b-ok"),
    )
    r = do_run(set_dir, reply_agent(tmp_path, {"reply": "sorry"}))
    assert r.returncode == 0, r.stderr
    assert_single_error(set_dir, "a-state", None)
    assert [t["task_id"] for t in trials(set_dir, "r1")] == ["b-ok"]


def test_judge_check_without_judge_socket_is_error(
    tmp_path: Path, set_dir: Path, work: Path
) -> None:
    seed(
        set_dir,
        work,
        make_task("a-judge", checks=[make_check("j", "judge", question="Is it polite?")]),
        make_task("b-ok"),
    )
    r = do_run(set_dir, reply_agent(tmp_path, {"reply": "sorry"}))
    assert r.returncode == 0, r.stderr
    assert_single_error(set_dir, "a-judge", None)
    assert [t["task_id"] for t in trials(set_dir, "r1")] == ["b-ok"]


def test_uncompilable_regex_is_error(tmp_path: Path, set_dir: Path, work: Path) -> None:
    seed(
        set_dir,
        work,
        make_task("a-rx", checks=[make_check("r", "regex", pattern="(unclosed")]),
        make_task("b-ok"),
    )
    r = do_run(set_dir, reply_agent(tmp_path, {"reply": "sorry"}))
    assert r.returncode == 0, r.stderr
    assert_single_error(set_dir, "a-rx", None)
    assert [t["task_id"] for t in trials(set_dir, "r1")] == ["b-ok"]


def test_error_check_beats_failed_check_no_trial_row(
    tmp_path: Path, set_dir: Path, work: Path
) -> None:
    seed(
        set_dir,
        work,
        make_task(
            "a1",
            checks=[
                make_check("f", "contains", value="refund"),
                make_check("r", "regex", pattern="(unclosed"),
            ],
        ),
    )
    r = do_run(set_dir, reply_agent(tmp_path, {"reply": "sorry"}))
    assert r.returncode == 0, r.stderr
    assert trials(set_dir, "r1") == []
    assert_single_error(set_dir, "a1", None)


def test_scenario_task_is_not_supported(tmp_path: Path, set_dir: Path, work: Path) -> None:
    scenario = {
        "schema": SCHEMA,
        "id": "scen",
        "kind": "scenario",
        "scenario": {"goal": "get a refund"},
        "conversation": [],
        "checks": [make_check("c1", "contains", value="sorry")],
        "tags": [],
    }
    seed(set_dir, work, scenario, make_task("b-ok"))
    log = tmp_path / "req.jsonl"
    r = do_run(set_dir, logging_agent(tmp_path, log, {"reply": "sorry"}))
    assert r.returncode == 0, r.stderr
    assert manifest(set_dir, "r1")["status"] == "complete"
    assert_single_error(set_dir, "scen", "scenario_not_supported")
    assert [t["task_id"] for t in trials(set_dir, "r1")] == ["b-ok"]


# ------------------------------------------------------------ 7. cost and latency


def test_cost_and_latency_recorded_when_reported(tmp_path: Path, set_dir: Path, work: Path) -> None:
    seed(set_dir, work, make_task("a1"))
    agent = reply_agent(tmp_path, {"reply": "sorry", "cost_usd": 0.0125, "latency_ms": 840})
    assert do_run(set_dir, agent).returncode == 0
    row = trials(set_dir, "r1")[0]
    assert row["cost_usd"] == pytest.approx(0.0125)
    assert row["latency_ms"] == pytest.approx(840)


def test_cost_and_latency_null_when_not_reported(tmp_path: Path, set_dir: Path, work: Path) -> None:
    seed(set_dir, work, make_task("a1"))
    assert do_run(set_dir, reply_agent(tmp_path, {"reply": "sorry"})).returncode == 0
    row = trials(set_dir, "r1")[0]
    assert row["cost_usd"] is None
    assert row["latency_ms"] is None


# ------------------------------------------------------------ 8. retries

FLAKY_BODY = (
    "p = {counter!r}\n"
    "n = int(open(p).read()) if os.path.exists(p) else 0\n"
    "open(p, 'w').write(str(n + 1))\n"
    "if n < {fail_first}:\n"
    "    sys.exit(1)\n"
    "print(json.dumps({{'reply': 'sorry'}}))"
)


def test_retry_recovers_flaky_agent(tmp_path: Path, set_dir: Path, work: Path) -> None:
    seed(set_dir, work, make_task("a1"))
    counter = tmp_path / "count"
    agent = write_agent(tmp_path, "flaky", FLAKY_BODY.format(counter=str(counter), fail_first=1))
    r = do_run(set_dir, agent, "--retries", "1")
    assert r.returncode == 0, r.stderr
    rows = trials(set_dir, "r1")
    assert len(rows) == 1
    assert rows[0]["grade"] == "pass"
    assert errors(set_dir, "r1") == []
    assert counter.read_text() == "2"


def test_no_retries_by_default_and_with_zero(tmp_path: Path, set_dir: Path, work: Path) -> None:
    seed(set_dir, work, make_task("a1"))
    counter = tmp_path / "count"
    agent = write_agent(tmp_path, "flaky", FLAKY_BODY.format(counter=str(counter), fail_first=1))
    r = do_run(set_dir, agent, "--retries", "0")
    assert r.returncode == 0, r.stderr
    assert trials(set_dir, "r1") == []
    assert_single_error(set_dir, "a1", "socket_exit")
    assert counter.read_text() == "1"


def test_retries_exhausted_is_error(tmp_path: Path, set_dir: Path, work: Path) -> None:
    seed(set_dir, work, make_task("a1"))
    counter = tmp_path / "count"
    agent = write_agent(tmp_path, "flaky", FLAKY_BODY.format(counter=str(counter), fail_first=5))
    r = do_run(set_dir, agent, "--retries", "1")
    assert r.returncode == 0, r.stderr
    assert trials(set_dir, "r1") == []
    assert_single_error(set_dir, "a1", "socket_exit")
    assert counter.read_text() == "2"


# ------------------------------------------------------------ 9. resume


def failing_trial_one_agent(tmp_path: Path, log: Path, flag: Path) -> Path:
    body = (
        f"with open({str(log)!r}, 'a') as f:\n"
        "    f.write(json.dumps(req) + '\\n')\n"
        f"if os.path.exists({str(flag)!r}) and req['trial_id'].endswith('/1'):\n"
        "    sys.exit(1)\n"
        "print(json.dumps({'reply': 'sorry'}))"
    )
    return write_agent(tmp_path, "trial1fails", body)


def test_resume_runs_only_missing_trials(tmp_path: Path, set_dir: Path, work: Path) -> None:
    seed(set_dir, work, make_task("a1"), make_task("b2"))
    log = tmp_path / "log.jsonl"
    flag = tmp_path / "fail.flag"
    flag.write_text("x")
    agent = failing_trial_one_agent(tmp_path, log, flag)
    r = do_run(set_dir, agent, k=2)
    assert r.returncode == 0, r.stderr
    before = trials(set_dir, "r1")
    assert sorted((t["task_id"], t["trial"]) for t in before) == [("a1", 0), ("b2", 0)]
    assert sorted((e["task_id"], e["trial"]) for e in errors(set_dir, "r1")) == [
        ("a1", 1),
        ("b2", 1),
    ]

    calls_before = len(read_jsonl(log))
    flag.unlink()
    r2 = cli(
        "run",
        "--resume",
        "r1",
        "--agent",
        agent_command(agent),
        "--k",
        "2",
        "--label",
        "v1",
        "--set",
        set_dir,
    )
    assert r2.returncode == 0, r2.stderr
    called = sorted(req["trial_id"] for req in read_jsonl(log)[calls_before:])
    assert called == ["r1/a1/1", "r1/b2/1"]

    after = trials(set_dir, "r1")
    assert len(after) == 4
    assert sorted((t["task_id"], t["trial"]) for t in after) == [
        (t, i) for t in ("a1", "b2") for i in range(2)
    ]
    for old in before:
        assert old in after
    assert all(t["grade"] == "pass" for t in after)
    assert manifest(set_dir, "r1")["status"] == "complete"
    for t in ("a1", "b2"):
        for i in range(2):
            assert (run_dir(set_dir, "r1") / "transcripts" / f"{t}__{i}.json").exists()


def test_resume_of_finished_run_calls_agent_zero_times(
    tmp_path: Path, set_dir: Path, work: Path
) -> None:
    seed(set_dir, work, make_task("a1"))
    log = tmp_path / "log.jsonl"
    agent = logging_agent(tmp_path, log, {"reply": "sorry"})
    assert do_run(set_dir, agent, k=2).returncode == 0
    assert len(read_jsonl(log)) == 2
    r = cli(
        "run", "--resume", "r1", "--agent", agent_command(agent), "--k", "2",
        "--label", "v1", "--set", set_dir,
    )  # fmt: skip
    assert r.returncode == 0, r.stderr
    assert len(read_jsonl(log)) == 2
    assert len(trials(set_dir, "r1")) == 2


def test_resume_unknown_run_exits_2(tmp_path: Path, set_dir: Path, work: Path) -> None:
    seed(set_dir, work, make_task("a1"))
    agent = reply_agent(tmp_path, {"reply": "sorry"})
    before = snapshot(set_dir)
    r = cli(
        "run", "--resume", "nope", "--agent", agent_command(agent), "--k", "1",
        "--label", "v1", "--set", set_dir,
    )  # fmt: skip
    assert r.returncode == 2
    assert snapshot(set_dir) == before


# ------------------------------------------------------------ 10. split and retired


def test_split_filter_and_retired_tasks(tmp_path: Path, set_dir: Path, work: Path) -> None:
    seed(
        set_dir,
        work,
        make_task("tune1", split="tune"),
        make_task("held1", split="held_out"),
        make_task("held2", split="held_out"),
        make_task("reg1", split="regression"),
        make_task("gone", split="held_out"),
    )
    assert cli("tasks", "retire", "gone", "--reason", "x", "--set", set_dir).returncode == 0
    log = tmp_path / "log.jsonl"
    agent = logging_agent(tmp_path, log, {"reply": "sorry"})

    r = do_run(set_dir, agent, "--split", "held_out", run_id="rh")
    assert r.returncode == 0, r.stderr
    assert sorted(manifest(set_dir, "rh")["task_ids"]) == ["held1", "held2"]
    assert sorted({t["task_id"] for t in trials(set_dir, "rh")}) == ["held1", "held2"]
    assert sorted({q["task_id"] for q in read_jsonl(log)}) == ["held1", "held2"]

    r = do_run(set_dir, agent, run_id="rall")
    assert r.returncode == 0, r.stderr
    assert sorted(manifest(set_dir, "rall")["task_ids"]) == ["held1", "held2", "reg1", "tune1"]
    assert "gone" not in {t["task_id"] for t in trials(set_dir, "rall")}
    assert not (run_dir(set_dir, "rall") / "transcripts" / "gone__0.json").exists()


# ------------------------------------------------------------ 11. bad input


def test_missing_agent_exits_2(set_dir: Path, work: Path) -> None:
    seed(set_dir, work, make_task("a1"))
    before = snapshot(set_dir)
    r = cli("run", "--k", "1", "--label", "v1", "--run-id", "r1", "--set", set_dir)
    assert r.returncode == 2
    assert snapshot(set_dir) == before


def test_k_zero_exits_2(tmp_path: Path, set_dir: Path, work: Path) -> None:
    seed(set_dir, work, make_task("a1"))
    before = snapshot(set_dir)
    r = do_run(set_dir, reply_agent(tmp_path, {"reply": "sorry"}), k=0)
    assert r.returncode == 2
    assert snapshot(set_dir) == before
    assert not run_dir(set_dir, "r1").exists()


def test_missing_label_exits_2(tmp_path: Path, set_dir: Path, work: Path) -> None:
    seed(set_dir, work, make_task("a1"))
    before = snapshot(set_dir)
    r = do_run(set_dir, reply_agent(tmp_path, {"reply": "sorry"}), label=None)
    assert r.returncode == 2
    assert snapshot(set_dir) == before


def test_existing_run_id_without_resume_exits_2(tmp_path: Path, set_dir: Path, work: Path) -> None:
    seed(set_dir, work, make_task("a1"))
    agent = reply_agent(tmp_path, {"reply": "sorry"})
    assert do_run(set_dir, agent).returncode == 0
    before = snapshot(set_dir)
    r = do_run(set_dir, agent)
    assert r.returncode == 2
    assert snapshot(set_dir) == before


def test_empty_set_exits_2_and_writes_no_run(tmp_path: Path, set_dir: Path) -> None:
    before = snapshot(set_dir)
    r = do_run(set_dir, reply_agent(tmp_path, {"reply": "sorry"}))
    assert r.returncode == 2
    assert snapshot(set_dir) == before
    assert not run_dir(set_dir, "r1").exists()


def test_set_with_only_retired_tasks_exits_2(tmp_path: Path, set_dir: Path, work: Path) -> None:
    seed(set_dir, work, make_task("a1"))
    assert cli("tasks", "retire", "a1", "--reason", "x", "--set", set_dir).returncode == 0
    before = snapshot(set_dir)
    r = do_run(set_dir, reply_agent(tmp_path, {"reply": "sorry"}))
    assert r.returncode == 2
    assert snapshot(set_dir) == before


# ------------------------------------------------------------ 12. determinism

HASH_BODY = (
    "_, task_id, trial = req['trial_id'].split('/')\n"
    "h = hashlib.sha256(f'{task_id}:{trial}'.encode()).hexdigest()\n"
    "word = 'yes' if int(h, 16) % 2 == 0 else 'no'\n"
    "print(json.dumps({'reply': word}))"
)


def test_deterministic_agent_gives_identical_grades(
    tmp_path: Path, set_dir: Path, work: Path
) -> None:
    seed(
        set_dir,
        work,
        *[make_task(f"t{i}", checks=[make_check("c", "contains", value="yes")]) for i in range(4)],
    )
    agent = write_agent(tmp_path, "hashagent", HASH_BODY)
    assert do_run(set_dir, agent, run_id="ra", k=3).returncode == 0
    assert do_run(set_dir, agent, run_id="rb", k=3).returncode == 0

    def grades(run_id: str) -> dict[tuple[str, int], str]:
        return {(t["task_id"], t["trial"]): t["grade"] for t in trials(set_dir, run_id)}

    ga, gb = grades("ra"), grades("rb")
    assert len(ga) == 12
    assert ga == gb
    assert set(ga.values()) <= {"pass", "fail"}
