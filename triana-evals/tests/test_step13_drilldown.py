"""Step 13 acceptance tests: trial drill-down routes and the judge record (SPEC section 17).

One suite (see `step13_support.build_drill`) and one server are built once per module and shared.
Expected values come from the files on disk or from the planned stub outcomes, never from the
code under test.

Spec readings chosen (the SPEC.md 17.7 section lists the ones that needed a decision):
- `judge.jsonl` lines are checked for their exact key set and their order as lines; the order of
  keys inside a line is not tested (other `.jsonl` files are written with sorted keys).
- Page ids are checked as the literal text `id="..."`, once, as the step 12 tests do.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any
from urllib.parse import quote

import pytest
from conftest import cli, read_jsonl, stored_tasks, without_data_uris
from step7_support import sha12
from step12_support import App, Reply, http
from step13_support import (
    HELD_NAMES,
    JQ,
    OTHER,
    SENTINELS,
    SUITE,
    Drill,
    build_drill,
    query,
    raw_request,
    run_path,
    snapshot_dir,
    trial_path,
)

RUN_KEYS = {
    "suite", "run_id", "status", "agent_label", "note", "k", "set_version", "git_commit",
    "started_at", "ended_at", "rejudged_from", "judge", "tasks", "held_out",
}  # fmt: skip
TASK_KEYS = {"task_id", "split", "tags", "trials"}
RUN_TRIAL_KEYS = {
    "trial", "grade", "failed_checks", "cost_usd", "latency_ms", "turns", "error_reason",
}  # fmt: skip
HELD_KEYS = {"tasks", "trials", "passed", "failed", "no_verdict"}
TRIAL_KEYS = {
    "suite", "run_id", "task_id", "trial", "grade", "cost_usd", "latency_ms", "turns", "task",
    "transcript", "checks", "error",
}  # fmt: skip
CHECK_KEYS = {"id", "kind", "result", "reason", "judge"}
JUDGE_LINE_KEYS = {
    "schema", "run_id", "task_id", "trial", "check_id", "question", "scope", "grade", "reason",
    "raw", "cost_usd",
}  # fmt: skip
ROW_KEYS = {
    "schema", "run_id", "task_id", "trial", "grade", "checks", "cost_usd", "latency_ms",
    "judge_latency_ms", "judge_cost_usd", "turns", "triage",
}  # fmt: skip
ERROR_ROW_KEYS = {"schema", "run_id", "task_id", "trial", "reason", "detail"}
TRANSCRIPT_KEYS = {"schema", "run_id", "task_id", "trial", "messages", "end_state"}

RUNS = ["base", "jr", "rj", "gap"]
SHOWN = ["ta", "tb", "te", "ted", "tgone", "tj", "tn", "tret", "tx"]  # not held-out, task order
HELD = ["zzheld13", "zzheld14"]
PAGE_IDS = [
    "run-detail", "run-tasks", "run-tasks-filter", "trial-detail", "trial-task",
    "trial-transcript", "trial-graders", "trial-picker", "trial-other", "drill-unavailable",
]  # fmt: skip


# ------------------------------------------------------------ fixtures and helpers


@pytest.fixture(scope="module")
def drill(tmp_path_factory: pytest.TempPathFactory) -> Drill:
    return build_drill(tmp_path_factory.mktemp("drill"))


@pytest.fixture(scope="module")
def app(drill: Drill) -> Any:
    with App(*drill.set_args()) as running:
        yield running


def fetch(app: App, path: str) -> Reply:
    return app.get(path)


def ok(app: App, path: str) -> Any:
    reply = fetch(app, path)
    assert reply.status == 200, f"{path}: {reply.status} {reply.text}"
    return reply.json()


def row(drill: Drill, run: str, task: str, trial: int) -> dict[str, Any] | None:
    found = [
        r for r in drill.rows(run, "trials.jsonl") if (r["task_id"], r["trial"]) == (task, trial)
    ]
    return found[-1] if found else None


def error_row(drill: Drill, run: str, task: str, trial: int) -> dict[str, Any] | None:
    found = [
        r for r in drill.rows(run, "errors.jsonl") if (r["task_id"], r["trial"]) == (task, trial)
    ]
    return found[-1] if found else None


def transcript(drill: Drill, run: str, task: str, trial: int) -> dict[str, Any] | None:
    path = drill.run_dir(run) / "transcripts" / f"{task}__{trial}.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else None


def judge_lines(drill: Drill, run: str) -> list[dict[str, Any]]:
    return drill.rows(run, "judge.jsonl")


# ------------------------------------------------------------ 17.2 the judge record


def test_jr_judge_file_has_one_line_per_returned_judge_call_in_graded_order(drill: Drill) -> None:
    lines = judge_lines(drill, "jr")
    assert [(x["task_id"], x["trial"]) for x in lines] == [
        ("tb", 1), ("tj", 0), ("tj", 1), ("tn", 0), ("tn", 1),
    ]  # fmt: skip


def test_jr_judge_lines_have_exactly_the_documented_keys_and_values(drill: Drill) -> None:
    lines = {(x["task_id"], x["trial"]): x for x in judge_lines(drill, "jr")}
    for line in lines.values():
        assert set(line) == JUDGE_LINE_KEYS
        assert line["schema"] == "triana-evals/1"
        assert line["run_id"] == "jr"
        assert line["check_id"] in ("jq",)
        assert line["question"] == JQ
        assert line["scope"] == "reply"
    passed = lines[("tj", 0)]
    assert (passed["grade"], passed["reason"]) == ("pass", "zzreason-A-pass")
    assert passed["raw"] == f"zzrawA:pass:{JQ}"
    failed = lines[("tj", 1)]
    assert (failed["grade"], failed["reason"]) == ("fail", "zzreason-A-fail")
    assert failed["raw"] == f"zzrawA:fail:{JQ}"


def test_raw_is_null_when_the_socket_gave_none(drill: Drill) -> None:
    lines = {(x["task_id"], x["trial"]): x for x in judge_lines(drill, "jr")}
    assert lines[("tn", 0)]["raw"] is None
    assert lines[("tn", 1)]["raw"] is None
    assert "raw" in lines[("tn", 0)]


def test_a_failed_judge_call_writes_no_line(drill: Drill) -> None:
    assert judge_lines(drill, "jr")
    assert ("tb", 0) not in {(x["task_id"], x["trial"]) for x in judge_lines(drill, "jr")}
    assert error_row(drill, "jr", "tb", 0) is not None


def test_judge_file_is_absent_when_there_was_no_judge(drill: Drill) -> None:
    assert not (drill.run_dir("base") / "judge.jsonl").exists()


def test_judge_file_is_absent_when_every_judge_call_failed(drill: Drill) -> None:
    other_run = drill.other_dir / "runs" / "odead"
    assert error_row_in(other_run)
    assert not (other_run / "judge.jsonl").exists()


def error_row_in(run_dir: Path) -> list[dict[str, Any]]:
    return read_jsonl(run_dir / "errors.jsonl")


def test_judge_file_is_written_for_a_run_with_one_judge_call(drill: Drill) -> None:
    lines = read_jsonl(drill.other_dir / "runs" / "ook" / "judge.jsonl")
    assert len(lines) == 1
    assert set(lines[0]) == JUDGE_LINE_KEYS
    assert (lines[0]["run_id"], lines[0]["task_id"], lines[0]["trial"]) == ("ook", "o1", 0)


def test_rejudge_writes_its_own_judge_file_in_sorted_task_order(drill: Drill) -> None:
    lines = judge_lines(drill, "rj")
    assert [(x["task_id"], x["trial"]) for x in lines] == [
        ("tb", 0), ("tb", 1), ("tj", 0), ("tj", 1), ("tn", 0), ("tn", 1),
    ]  # fmt: skip
    assert {x["run_id"] for x in lines} == {"rj"}
    assert all(set(x) == JUDGE_LINE_KEYS for x in lines)
    first = lines[0]
    assert (first["grade"], first["reason"]) == ("fail", "zzreason-B-fail")
    assert first["raw"] == f"zzrawB:fail:{JQ}"
    assert lines[4]["raw"] is None


def test_rejudge_leaves_the_source_run_unchanged(drill: Drill) -> None:
    now = snapshot_dir(drill.run_dir("jr"))
    before = {k: v for k, v in drill.jr_before_rejudge.items() if k != "manifest.json"}
    after = {k: v for k, v in now.items() if k != "manifest.json"}
    assert after == before
    assert "judge.jsonl" in before


def test_trial_rows_error_rows_and_transcripts_keep_their_keys(drill: Drill) -> None:
    for run in ("jr", "rj"):
        assert drill.rows(run, "trials.jsonl")
        for r in drill.rows(run, "trials.jsonl"):
            assert set(r) == ROW_KEYS
        for r in drill.rows(run, "errors.jsonl"):
            assert set(r) == ERROR_ROW_KEYS
        for path in (drill.run_dir(run) / "transcripts").glob("*.json"):
            assert set(json.loads(path.read_text(encoding="utf-8"))) == TRANSCRIPT_KEYS


def test_non_string_raw_is_socket_bad_shape(drill: Drill) -> None:
    run = drill.other_dir / "runs" / "obad"
    errors = read_jsonl(run / "errors.jsonl")
    assert [e["reason"] for e in errors] == ["check_error"]
    assert "socket_bad_shape" in errors[0]["detail"]
    assert read_jsonl(run / "trials.jsonl") == []
    assert not (run / "judge.jsonl").exists()


# ------------------------------------------------------------ 17.1 privacy and Host


def test_data_holds_no_text_reasons_commands_or_held_out_names(drill: Drill, app: App) -> None:
    served = fetch(app, "/api/data").text
    snapshot = drill.base / "snapshot.html"
    r = cli("dashboard", *drill.set_args(), "--out", snapshot)
    assert r.returncode == 0, r.stderr
    for raw in (served, snapshot.read_text(encoding="utf-8"), fetch(app, "/").text):
        text = without_data_uris(raw)
        for word in (*SENTINELS, *HELD_NAMES):
            assert word not in text, word
        for command in (drill.agent, drill.judge_a, drill.judge_b):
            assert command not in text
        for script in ("judge-a.py", "judge-b.py", "agent.py"):
            assert script not in text


@pytest.mark.parametrize("method", ["GET", "POST"])
@pytest.mark.parametrize("path_kind", ["page", "data", "run", "trial", "unknown"])
@pytest.mark.parametrize(
    "host",
    ["evil.example", "evil.example:{port}", "127.0.0.1", "127.0.0.1:1", "localhost",
     "127.0.0.1.evil.example:{port}", "localhost.evil.example:{port}", "", None],
)  # fmt: skip
def test_foreign_host_is_refused_first_on_every_route(
    app: App, method: str, path_kind: str, host: str | None
) -> None:
    path = {
        "page": "/",
        "data": "/api/data",
        "run": run_path("jr"),
        "trial": trial_path("jr", "ta", 0),
        "unknown": "/nope",
    }[path_kind]
    shown = None if host is None else host.format(port=app.port)
    reply = raw_request(app.port, method, path, shown)
    assert reply.status == 403
    assert reply.json() == {"error": "bad host"}


@pytest.mark.parametrize("path", ["/api/run", "/api/trial", "/api/run?run=jr&run=jr"])
def test_host_check_comes_before_parameter_checks(app: App, path: str) -> None:
    reply = raw_request(app.port, "GET", path, "evil.example")
    assert reply.status == 403
    assert reply.json() == {"error": "bad host"}


@pytest.mark.parametrize("name", ["127.0.0.1", "localhost"])
@pytest.mark.parametrize("path_kind", ["page", "data", "run", "trial"])
def test_loopback_host_with_the_served_port_is_accepted(
    app: App, name: str, path_kind: str
) -> None:
    path = {
        "page": "/",
        "data": "/api/data",
        "run": run_path("jr"),
        "trial": trial_path("jr", "ta", 0),
    }[path_kind]
    reply = raw_request(app.port, "GET", path, f"{name}:{app.port}")
    assert reply.status == 200


def test_no_socket_command_is_served_and_held_out_ids_never_appear(drill: Drill, app: App) -> None:
    for run in RUNS:
        replies = [fetch(app, run_path(run))]
        for task in SHOWN:
            replies += [fetch(app, trial_path(run, task, t)) for t in (0, 1)]
        assert {r.status for r in replies} == {200}
        for text in (r.text for r in replies):
            for command in (drill.agent, drill.judge_a, drill.judge_b):
                assert command not in text
            for script in ("judge-a.py", "judge-b.py", "agent.py", "zzdead"):
                assert script not in text
            for word in HELD_NAMES:
                assert word not in text, (run, word)


# ------------------------------------------------------------ 17.3 /api/run


def expected_trial(drill: Drill, run: str, task: str, trial: int) -> dict[str, Any]:
    data = row(drill, run, task, trial)
    err = error_row(drill, run, task, trial)
    if data is None:
        return {
            "trial": trial, "grade": "no_verdict", "failed_checks": [], "cost_usd": None,
            "latency_ms": None, "turns": None,
            "error_reason": None if err is None else err["reason"],
        }  # fmt: skip
    return {
        "trial": trial,
        "grade": data["grade"],
        "failed_checks": [c["id"] for c in data["checks"] if c["result"] == "fail"],
        "cost_usd": data["cost_usd"],
        "latency_ms": data["latency_ms"],
        "turns": data["turns"],
        "error_reason": None,
    }


@pytest.mark.parametrize("run", RUNS)
def test_run_reply_has_the_documented_shape_and_manifest_values(
    drill: Drill, app: App, run: str
) -> None:
    reply = fetch(app, run_path(run))
    assert reply.status == 200
    assert "json" in reply.headers["Content-Type"]
    data = reply.json()
    manifest = drill.manifest(run)
    assert set(data) == RUN_KEYS
    assert data["suite"] == SUITE
    for key in (
        "run_id", "status", "agent_label", "note", "k", "set_version", "git_commit",
        "started_at", "ended_at",
    ):  # fmt: skip
        assert data[key] == manifest[key], key
    assert data["rejudged_from"] == manifest.get("rejudged_from")
    for task in data["tasks"]:
        assert set(task) == TASK_KEYS
        for entry in task["trials"]:
            assert set(entry) == RUN_TRIAL_KEYS
    assert set(data["held_out"]) == HELD_KEYS


def test_run_reply_settings_for_each_kind_of_run(drill: Drill, app: App) -> None:
    jr, base, rj, gap = (ok(app, run_path(r)) for r in ("jr", "base", "rj", "gap"))
    assert jr["note"] == "zznote first run"
    assert (jr["agent_label"], jr["k"], jr["status"], jr["rejudged_from"]) == (
        "v1",
        2,
        "complete",
        None,
    )
    assert jr["judge"] == {
        "identity": drill.manifest("jr")["sockets"]["judge"]["identity"],
        "lock": drill.stored_lock(),
    }
    assert base["judge"] is None
    assert rj["rejudged_from"] == "jr"
    assert rj["judge"] == {"identity": sha12(drill.judge_b), "lock": None}
    assert gap["status"] == "running"
    assert gap["ended_at"] is None
    assert gap["judge"] == {"identity": sha12(drill.judge_a), "lock": None}


@pytest.mark.parametrize("run", RUNS)
def test_tasks_are_the_non_held_out_tasks_in_the_runs_order(
    drill: Drill, app: App, run: str
) -> None:
    data = ok(app, run_path(run))
    in_order = [t for t in drill.manifest(run)["task_ids"] if t not in HELD]
    assert [t["task_id"] for t in data["tasks"]] == in_order == SHOWN
    for task in data["tasks"]:
        assert [t["trial"] for t in task["trials"]] == [0, 1]


@pytest.mark.parametrize("run", RUNS)
def test_every_trial_entry_matches_the_rows_on_disk(drill: Drill, app: App, run: str) -> None:
    data = ok(app, run_path(run))
    for task in data["tasks"]:
        for entry in task["trials"]:
            expected = expected_trial(drill, run, task["task_id"], entry["trial"])
            assert entry == expected, (run, task["task_id"], entry["trial"])


def test_planned_grades_of_the_judged_run(app: App) -> None:
    by_task = {t["task_id"]: t["trials"] for t in ok(app, run_path("jr"))["tasks"]}

    def seen(task: str) -> list[tuple[str, list[str], str | None]]:
        return [(t["grade"], t["failed_checks"], t["error_reason"]) for t in by_task[task]]

    assert seen("ta") == [("pass", [], None), ("fail", ["c1", "c2"], None)]
    assert seen("tb") == [("no_verdict", [], "check_error"), ("pass", [], None)]
    assert seen("te") == [("no_verdict", [], "socket_exit"), ("pass", [], None)]
    assert seen("ted") == [("pass", [], None), ("fail", ["c1", "cx"], None)]
    assert seen("tj") == [("pass", [], None), ("fail", ["jq"], None)]
    assert seen("tn") == [("pass", [], None), ("fail", ["jq"], None)]
    assert seen("tx") == [("pass", [], None), ("fail", ["tc", "st"], None)]
    assert seen("tgone") == [("pass", [], None)] * 2
    first = by_task["ta"][0]
    assert (first["cost_usd"], first["latency_ms"], first["turns"]) == (0.25, 100, 1)
    assert by_task["ta"][1]["cost_usd"] == 0.5
    broken = by_task["tb"][0]
    assert (broken["cost_usd"], broken["latency_ms"], broken["turns"]) == (None, None, None)


def test_a_run_without_a_judge_gives_no_verdict_for_judge_tasks(app: App) -> None:
    by_task = {t["task_id"]: t["trials"] for t in ok(app, run_path("base"))["tasks"]}
    for task in ("tj", "tn", "tb"):
        assert [t["grade"] for t in by_task[task]] == ["no_verdict", "no_verdict"]
        assert [t["error_reason"] for t in by_task[task]] == ["check_error"] * 2
        assert [t["failed_checks"] for t in by_task[task]] == [[], []]


def test_a_trial_with_neither_row_is_no_verdict_with_null_reason(drill: Drill, app: App) -> None:
    assert row(drill, "gap", "ta", 1) is None and error_row(drill, "gap", "ta", 1) is None
    entry = ok(app, run_path("gap"))["tasks"][0]["trials"][1]
    assert entry == {
        "trial": 1, "grade": "no_verdict", "failed_checks": [], "cost_usd": None,
        "latency_ms": None, "turns": None, "error_reason": None,
    }  # fmt: skip


def test_rejudged_run_has_its_own_verdicts(app: App) -> None:
    by_task = {t["task_id"]: t["trials"] for t in ok(app, run_path("rj"))["tasks"]}
    assert [t["grade"] for t in by_task["tb"]] == ["fail", "pass"]
    assert by_task["tb"][0]["failed_checks"] == ["jq"]
    assert by_task["te"][0]["error_reason"] == "socket_exit"


def test_held_out_tasks_are_counted_and_never_named(app: App) -> None:
    for run in RUNS:
        reply = fetch(app, run_path(run))
        data = reply.json()
        assert data["held_out"] == {
            "tasks": 2, "trials": 4, "passed": 1, "failed": 2, "no_verdict": 1,
        }, run  # fmt: skip
        assert not {t["task_id"] for t in data["tasks"]} & set(HELD)
        for word in HELD_NAMES:
            assert word not in reply.text


def test_a_task_gone_from_the_suite_is_listed_with_null_split_and_no_tags(app: App) -> None:
    tasks = {t["task_id"]: t for t in ok(app, run_path("jr"))["tasks"]}
    gone = tasks["tgone"]
    assert gone["split"] is None
    assert gone["tags"] == []
    assert [t["grade"] for t in gone["trials"]] == ["pass", "pass"]


def test_split_and_tags_come_from_the_suite_for_tasks_still_in_it(app: App) -> None:
    tasks = {t["task_id"]: t for t in ok(app, run_path("jr"))["tasks"]}
    assert (tasks["ta"]["split"], tasks["ta"]["tags"]) == ("tune", ["billing", "vip"])
    assert (tasks["tj"]["split"], tasks["tj"]["tags"]) == ("tune", ["orders"])
    assert (tasks["tret"]["split"], tasks["tret"]["tags"]) == ("tune", ["old"])


def test_a_task_added_after_the_run_is_not_listed(app: App) -> None:
    for run in RUNS:
        assert "tnew" not in {t["task_id"] for t in ok(app, run_path(run))["tasks"]}


def test_suites_are_looked_up_by_the_name_in_api_data(drill: Drill, app: App) -> None:
    names = [s["name"] for s in ok(app, "/api/data")["sets"]]
    assert names == [SUITE, OTHER]
    other = ok(app, run_path("ook", suite=OTHER))
    assert other["suite"] == OTHER
    assert [t["task_id"] for t in other["tasks"]] == ["o1"]
    assert fetch(app, run_path("ook")).status == 404  # a run of the other suite


def test_the_reply_is_live_not_cached_by_the_server(drill: Drill, app: App) -> None:
    again = fetch(app, run_path("jr"))
    assert again.status == 200
    assert again.json() == fetch(app, run_path("jr")).json()
    assert again.headers["Cache-Control"] == "no-store"


# ------------------------------------------------------------ 17.4 /api/trial


def trial(app: App, run: str, task: str, n: int) -> dict[str, Any]:
    data: dict[str, Any] = ok(app, trial_path(run, task, n))
    return data


@pytest.mark.parametrize("run", RUNS)
def test_every_trial_reply_has_the_documented_shape(drill: Drill, app: App, run: str) -> None:
    for task in SHOWN:
        for n in (0, 1):
            data = trial(app, run, task, n)
            assert set(data) == TRIAL_KEYS, (run, task, n)
            assert (data["suite"], data["run_id"], data["task_id"], data["trial"]) == (
                SUITE, run, task, n,
            )  # fmt: skip
            for check in data["checks"]:
                assert set(check) == CHECK_KEYS
                if check["judge"] is not None:
                    assert set(check["judge"]) == {"question", "scope", "raw"}
            summary = expected_trial(drill, run, task, n)
            assert data["grade"] == summary["grade"]
            for key in ("cost_usd", "latency_ms", "turns"):
                assert data[key] == summary[key], (run, task, n, key)


def test_a_failed_trial_with_code_checks(drill: Drill, app: App) -> None:
    data = trial(app, "jr", "ta", 1)
    assert data["grade"] == "fail"
    assert (data["cost_usd"], data["latency_ms"], data["turns"]) == (0.5, 150, 1)
    assert data["task"] == stored_tasks(drill.set_dir)["ta"]
    assert data["transcript"] == transcript(drill, "jr", "ta", 1)
    assert data["error"] is None
    written = row(drill, "jr", "ta", 1)
    assert written is not None
    assert data["checks"] == [
        {"id": "c1", "kind": "contains", "result": "fail", "reason": written["checks"][0]["reason"],
         "judge": None},
        {"id": "c2", "kind": "not_contains", "result": "fail",
         "reason": written["checks"][1]["reason"], "judge": None},
    ]  # fmt: skip


def test_a_judge_check_carries_the_judge_line_for_its_own_trial(app: App) -> None:
    first = trial(app, "jr", "tj", 0)
    assert [c["id"] for c in first["checks"]] == ["c1", "jq"]
    assert first["checks"][0]["judge"] is None
    jq = first["checks"][1]
    assert (jq["kind"], jq["result"], jq["reason"]) == ("judge", "pass", "zzreason-A-pass")
    assert jq["judge"] == {"question": JQ, "scope": "reply", "raw": f"zzrawA:pass:{JQ}"}
    second = trial(app, "jr", "tj", 1)["checks"][1]
    assert (second["result"], second["reason"]) == ("fail", "zzreason-A-fail")
    assert second["judge"] == {"question": JQ, "scope": "reply", "raw": f"zzrawA:fail:{JQ}"}


def test_a_judge_check_without_raw_has_a_null_raw(app: App) -> None:
    jq = trial(app, "jr", "tn", 1)["checks"][0]
    assert jq["judge"] == {"question": JQ, "scope": "reply", "raw": None}


def test_the_rejudged_run_shows_its_own_judge_line(app: App) -> None:
    jq = trial(app, "rj", "tb", 0)["checks"][1]
    assert (jq["result"], jq["reason"]) == ("fail", "zzreason-B-fail")
    assert jq["judge"] == {"question": JQ, "scope": "reply", "raw": f"zzrawB:fail:{JQ}"}
    assert trial(app, "jr", "tj", 0)["checks"][1]["judge"]["raw"].startswith("zzrawA")
    assert trial(app, "rj", "tj", 0)["checks"][1]["judge"]["raw"].startswith("zzrawB")


def test_a_judge_check_of_a_run_without_a_line_has_a_null_judge(app: App) -> None:
    for task, n in (("tj", 0), ("tn", 1)):
        data = trial(app, "base", task, n)
        assert data["checks"] == []  # the judge was missing: an error row
    other = ok(app, trial_path("odead", "o1", 0, suite=OTHER))
    assert other["checks"] == [] and other["error"]["reason"] == "check_error"


def test_a_trial_with_an_error_row_has_no_checks_and_keeps_its_transcript(
    drill: Drill, app: App
) -> None:
    data = trial(app, "jr", "tb", 0)
    err = error_row(drill, "jr", "tb", 0)
    assert err is not None
    assert data["grade"] == "no_verdict"
    assert data["checks"] == []
    assert data["error"] == {"reason": err["reason"], "detail": err["detail"]}
    assert data["error"]["reason"] == "check_error"
    assert data["transcript"] == transcript(drill, "jr", "tb", 0)
    assert data["transcript"] is not None
    assert (data["cost_usd"], data["latency_ms"], data["turns"]) == (None, None, None)


def test_an_agent_error_has_a_null_transcript(drill: Drill, app: App) -> None:
    data = trial(app, "jr", "te", 0)
    assert data["transcript"] is None
    assert data["task"] == stored_tasks(drill.set_dir)["te"]
    assert data["error"]["reason"] == "socket_exit"
    assert "zzagentcrash" in data["error"]["detail"]
    assert data["checks"] == []


def test_a_trial_with_neither_row_has_no_error_and_no_transcript(app: App) -> None:
    data = trial(app, "gap", "ta", 1)
    assert data["grade"] == "no_verdict"
    assert data["error"] is None
    assert data["transcript"] is None
    assert data["checks"] == []
    assert (data["cost_usd"], data["latency_ms"], data["turns"]) == (None, None, None)


def test_a_task_gone_from_the_suite_has_a_null_task_and_null_kinds(drill: Drill, app: App) -> None:
    data = trial(app, "jr", "tgone", 0)
    assert data["task"] is None
    assert data["transcript"] == transcript(drill, "jr", "tgone", 0)
    assert [(c["id"], c["kind"], c["result"]) for c in data["checks"]] == [("c1", None, "pass")]


def test_a_retired_task_is_still_in_the_suite(drill: Drill, app: App) -> None:
    data = trial(app, "jr", "tret", 0)
    assert data["task"] == stored_tasks(drill.set_dir)["tret"]
    assert data["task"]["status"] == "retired"
    assert data["checks"][0]["kind"] == "contains"


def test_a_check_gone_from_its_task_has_a_null_kind(app: App) -> None:
    data = trial(app, "jr", "ted", 1)
    assert [(c["id"], c["kind"], c["result"]) for c in data["checks"]] == [
        ("c1", "contains", "fail"),
        ("cx", None, "fail"),
    ]
    assert data["task"] is not None
    assert [c["id"] for c in data["task"]["checks"]] == ["c1"]


def test_tool_calls_and_end_state_come_with_the_transcript(drill: Drill, app: App) -> None:
    data = trial(app, "jr", "tx", 0)
    assert data["transcript"] == transcript(drill, "jr", "tx", 0)
    assert data["transcript"]["end_state"] == {"done": True}
    calls = data["transcript"]["messages"][-1]["tool_calls"]
    assert [c["name"] for c in calls] == ["lookup"]
    assert [(c["id"], c["kind"]) for c in data["checks"]] == [
        ("tc", "tool_called"), ("st", "state"),
    ]  # fmt: skip


def test_the_task_is_the_stored_file_with_its_context(drill: Drill, app: App) -> None:
    data = trial(app, "jr", "ta", 0)
    assert data["task"]["context"] == {"zzctx": "zzctxvalue"}
    assert data["task"]["conversation"][0]["text"] == "zzopening ta"


def test_any_run_status_and_any_suite_can_be_asked_for(app: App) -> None:
    assert trial(app, "gap", "tj", 0)["checks"][1]["judge"] is not None
    other = ok(app, trial_path("ook", "o1", 0, suite=OTHER))
    assert other["suite"] == OTHER
    assert other["checks"][0]["judge"]["question"] == JQ


# ------------------------------------------------------------ 17.5 errors


def assert_json_error(reply: Reply, status: int) -> None:
    assert reply.status == status, reply.text
    assert reply.headers["Cache-Control"] == "no-store"
    assert "json" in reply.headers["Content-Type"]
    assert set(reply.json()) == {"error"}
    assert isinstance(reply.json()["error"], str)


RUN_400 = [
    "/api/run",
    "/api/run?suite=Drill%20suite",
    "/api/run?run=jr",
    "/api/run?suite=Drill%20suite&run=jr&run=jr",
    "/api/run?suite=Drill%20suite&suite=Drill%20suite&run=jr",
    "/api/run?suite=Drill%20suite&run=jr&run=base",
]
TRIAL_BASE = "suite=Drill%20suite&run=jr&task=ta&trial=0"


@pytest.mark.parametrize("path", RUN_400)
def test_run_with_a_missing_or_repeated_parameter_is_400(app: App, path: str) -> None:
    assert_json_error(fetch(app, path), 400)


@pytest.mark.parametrize("drop", ["suite", "run", "task", "trial"])
def test_trial_with_a_missing_parameter_is_400(app: App, drop: str) -> None:
    parts = [p for p in TRIAL_BASE.split("&") if not p.startswith(drop + "=")]
    assert_json_error(fetch(app, "/api/trial?" + "&".join(parts)), 400)


@pytest.mark.parametrize("repeat", ["suite=Drill%20suite", "run=jr", "task=ta", "trial=0"])
def test_trial_with_a_repeated_parameter_is_400(app: App, repeat: str) -> None:
    assert_json_error(fetch(app, f"/api/trial?{TRIAL_BASE}&{repeat}"), 400)


@pytest.mark.parametrize("bad", ["-1", "abc", "1.5", "", "one", "1e1", "-0.0"])
def test_trial_that_is_not_a_whole_number_is_400(app: App, bad: str) -> None:
    path = f"/api/trial?suite=Drill%20suite&run=jr&task=ta&trial={quote(bad)}"
    assert_json_error(fetch(app, path), 400)


def test_a_bare_trial_parameter_without_equals_is_400(app: App) -> None:
    assert_json_error(fetch(app, "/api/trial?suite=Drill%20suite&run=jr&task=ta&trial"), 400)


@pytest.mark.parametrize(
    "path",
    [
        run_path("jr", suite="No such suite"),
        run_path("nosuchrun"),
        run_path("ook"),
        trial_path("jr", "ta", 0, suite="No such suite"),
        trial_path("nosuchrun", "ta", 0),
        trial_path("jr", "nosuchtask", 0),
        trial_path("jr", "tnew", 0),
        trial_path("jr", "o1", 0),
        trial_path("jr", "ta", 2),
        trial_path("jr", "ta", 7),
        trial_path("jr", "ta", 10**30),
        trial_path("ook", "o1", 0),
    ],
)
def test_unknown_things_are_404(app: App, path: str) -> None:
    assert_json_error(fetch(app, path), 404)


@pytest.mark.parametrize("task", HELD)
@pytest.mark.parametrize("n", [0, 1])
@pytest.mark.parametrize("run", ["jr", "base", "gap"])
def test_a_held_out_task_is_403_on_the_trial_route(app: App, run: str, task: str, n: int) -> None:
    reply = fetch(app, trial_path(run, task, n))
    assert_json_error(reply, 403)
    assert reply.json() == {"error": "held-out task"}


TRAVERSAL = [
    "..", "../jr", "..%2Fjr", "%2e%2e", "%2E%2E", "%2e%2e%2fjr", "%2e%2e/jr", "../..", "/",
    "%2F", "/etc/passwd", "%2Fetc%2Fpasswd", "jr/", "jr%2F", "./jr", "jr/..", "jr%2F..",
    "runs/jr", "runs%2Fjr", "jr/../jr", "jr%00", "%00", "JR", "..%5Cjr", "jr%20", ".", "%2e",
]  # fmt: skip


@pytest.mark.parametrize("bad", TRAVERSAL)
def test_traversal_in_run_only_gives_404(app: App, bad: str) -> None:
    assert_json_error(fetch(app, f"/api/run?suite=Drill%20suite&run={bad}"), 404)
    assert_json_error(fetch(app, f"/api/trial?suite=Drill%20suite&run={bad}&task=ta&trial=0"), 404)


@pytest.mark.parametrize("bad", TRAVERSAL)
def test_traversal_in_task_only_gives_404(app: App, bad: str) -> None:
    assert_json_error(fetch(app, f"/api/trial?suite=Drill%20suite&run=jr&task={bad}&trial=0"), 404)


@pytest.mark.parametrize("bad", TRAVERSAL)
def test_traversal_in_suite_only_gives_404(app: App, bad: str) -> None:
    assert_json_error(fetch(app, f"/api/run?suite={bad}&run=jr"), 404)
    assert_json_error(fetch(app, f"/api/trial?suite={bad}&run=jr&task=ta&trial=0"), 404)


def test_absolute_paths_to_real_directories_give_404(drill: Drill, app: App) -> None:
    for target in (drill.run_dir("jr"), drill.set_dir, drill.run_dir("jr") / "manifest.json"):
        assert_json_error(fetch(app, "/api/run" + query(suite=SUITE, run=str(target))), 404)
        assert_json_error(fetch(app, "/api/run" + query(suite=str(target), run="jr")), 404)
    transcript_name = drill.run_dir("jr") / "transcripts" / "ta__0.json"
    reply = fetch(
        app, "/api/trial" + query(suite=SUITE, run="jr", task=str(transcript_name), trial=0)
    )
    assert_json_error(reply, 404)
    stem = fetch(app, "/api/trial" + query(suite=SUITE, run="jr", task="ta__0", trial=0))
    assert_json_error(stem, 404)


@pytest.mark.parametrize(
    "path", ["/api/run/", "/api/run/x", "/api/runs", "/api/trial/", "/api/trials"]
)
def test_other_paths_near_the_routes_are_404(app: App, path: str) -> None:
    assert fetch(app, path).status == 404


@pytest.mark.parametrize("method", ["POST", "PUT", "DELETE", "PATCH"])
@pytest.mark.parametrize(
    "path", [run_path("jr"), trial_path("jr", "ta", 0), "/api/run", "/api/trial"]
)
def test_other_methods_are_405(app: App, method: str, path: str) -> None:
    reply = http(app.base + path, method=method, data=b"x=1")
    assert reply.status == 405


@pytest.mark.parametrize("path", [run_path("jr"), trial_path("jr", "ta", 0)])
def test_head_is_405_like_other_methods(app: App, path: str) -> None:
    assert http(app.base + path, method="HEAD").status == 405


@pytest.mark.parametrize("path", [run_path("jr"), trial_path("jr", "ta", 0)])
def test_ok_replies_are_not_cached(app: App, path: str) -> None:
    reply = fetch(app, path)
    assert reply.status == 200
    assert reply.headers["Cache-Control"] == "no-store"
    assert "json" in reply.headers["Content-Type"]


def test_serving_every_route_writes_nothing(drill: Drill, app: App) -> None:
    before = snapshot_dir(drill.set_dir), snapshot_dir(drill.other_dir)
    for run in RUNS:
        fetch(app, run_path(run))
        for task in SHOWN:
            fetch(app, trial_path(run, task, 0))
    fetch(app, trial_path("jr", "zzheld13", 0))
    fetch(app, "/api/trial?run=..")
    assert (snapshot_dir(drill.set_dir), snapshot_dir(drill.other_dir)) == before


# ------------------------------------------------------------ 17.6 page (static checks only)


@pytest.fixture(scope="module")
def pages(drill: Drill, app: App) -> dict[str, str]:
    out = drill.base / "page.html"
    r = cli("dashboard", *drill.set_args(), "--out", out)
    assert r.returncode == 0, r.stderr
    return {"served": fetch(app, "/").text, "file": out.read_text(encoding="utf-8")}


@pytest.mark.parametrize("which", ["served", "file"])
@pytest.mark.parametrize("element", PAGE_IDS)
def test_page_holds_each_drill_down_id_once(
    pages: dict[str, str], which: str, element: str
) -> None:
    assert pages[which].count(f'id="{element}"') == 1


@pytest.mark.parametrize("which", ["served", "file"])
def test_page_names_both_routes_and_stays_self_contained(pages: dict[str, str], which: str) -> None:
    text = pages[which]
    assert "api/run" in text
    assert "api/trial" in text
    assert "http://" not in text
    assert "https://" not in text
    assert not re.search(r"<script[^>]*\bsrc\s*=", text, re.IGNORECASE)


@pytest.mark.parametrize("which", ["served", "file"])
def test_fetched_text_is_never_put_on_the_page_as_markup(pages: dict[str, str], which: str) -> None:
    text = pages[which]
    for sink in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write"):
        assert sink not in text, sink


def test_the_served_page_still_has_no_embedded_data(pages: dict[str, str]) -> None:
    found = re.search(
        r'<script[^>]*id="triana-evals-data"[^>]*>(.*?)</script>', pages["served"], re.DOTALL
    )
    assert found is None or found.group(1).strip() == ""
    for word in (*SENTINELS, *HELD_NAMES):
        assert word not in pages["served"]
        assert word not in pages["file"]
