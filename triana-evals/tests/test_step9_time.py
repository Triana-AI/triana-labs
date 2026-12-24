"""Step 9 acceptance tests: the time split (SPEC section 13.2).

Spec readings chosen: `agent_ms_*` totals cover every split (held-out trials included) and only
`slowest` leaves held-out tasks out; with no reported value `judge_reported` is accepted as 0 or
null ("every number is null" and "how many rows" disagree); the `metrics` time line is looked for
as one line per split that has graded trials, and an extra line for the overall block is allowed.
"""

from __future__ import annotations

import json
import re
import statistics
from pathlib import Path
from typing import Any

import pytest
from conftest import (
    agent_command,
    cli,
    make_task,
    planned_run,
    seed_tasks,
    trial_rows,
    write_agent,
)
from step9_support import TIME_KEYS, dashboard, data_of, outcome

JUDGE_SLEEP = "time.sleep(0.2)\nprint(json.dumps({'grade': 'pass', 'reason': 'r'}))"
J = {"id": "j1", "kind": "judge", "scope": "reply", "question": "Is it fine?"}
J2 = {"id": "j2", "kind": "judge", "scope": "reply", "question": "Is it still fine?"}
TIME_LINE = re.compile(
    r"time: agent total (?P<total>[\d.]+) s, median (?P<median>[\d.]+) s, "
    r"max (?P<max>[\d.]+) s; judge total (?P<judge>\S+) s "
    r"\((?P<n>\d+) of (?P<m>\d+) trials reported\)"
)


def judged_run(tmp_path: Path, set_dir: Path, work: Path, run_id: str = "src") -> None:
    """Three tasks, k=1: `plain` (code check), `one` (one judge check), `two` (two judge checks)."""
    seed_tasks(
        set_dir,
        work,
        make_task("plain"),
        make_task("one", checks=[J]),
        make_task("two", checks=[J, J2]),
    )
    agent = write_agent(
        tmp_path, "agent", "print(json.dumps({'reply': 'sorry', 'latency_ms': 40}))"
    )
    judge = write_agent(tmp_path, "judge", JUDGE_SLEEP)
    args = ["run", "--agent", agent_command(agent), "--k", "1", "--label", "v1"]
    args += ["--run-id", run_id, "--set", str(set_dir)]
    args += ["--judge", agent_command(judge)]
    r = cli(*args)
    assert r.returncode == 0, r.stderr


def by_task(rows: list[dict[str, Any]]) -> dict[str, dict[str, Any]]:
    return {r["task_id"]: r for r in rows}


# ------------------------------------------------------------ judge_latency_ms on trial rows


def test_run_with_judge_records_summed_judge_time(
    tmp_path: Path, set_dir: Path, work: Path
) -> None:
    judged_run(tmp_path, set_dir, work)
    rows = by_task(trial_rows(set_dir, "src"))
    assert rows["plain"]["judge_latency_ms"] is None  # no judge check ran
    assert 150 <= rows["one"]["judge_latency_ms"] < 5000
    assert 350 <= rows["two"]["judge_latency_ms"] < 8000  # two calls, summed
    assert rows["two"]["judge_latency_ms"] > rows["one"]["judge_latency_ms"]
    for row in rows.values():
        assert row["latency_ms"] == pytest.approx(40)  # still the agent call


def test_run_without_judge_has_null_judge_latency(
    tmp_path: Path, set_dir: Path, work: Path
) -> None:
    seed_tasks(set_dir, work, make_task("plain"))
    planned_run(tmp_path, set_dir, "src", {"plain": ["pass", "fail"]})
    rows = trial_rows(set_dir, "src")
    assert len(rows) == 2
    for row in rows:
        assert "judge_latency_ms" in row
        assert row["judge_latency_ms"] is None


def test_rejudge_sets_judge_latency_for_the_new_run(
    tmp_path: Path, set_dir: Path, work: Path
) -> None:
    judged_run(tmp_path, set_dir, work)
    judge = write_agent(tmp_path, "judge2", JUDGE_SLEEP)
    r = cli("rejudge", "src", "--run-id", "rj", "--judge", agent_command(judge), "--set", set_dir)
    assert r.returncode == 0, r.stderr
    rows = by_task(trial_rows(set_dir, "rj"))
    assert rows["plain"]["judge_latency_ms"] is None
    assert 150 <= rows["one"]["judge_latency_ms"] < 5000
    assert 350 <= rows["two"]["judge_latency_ms"] < 8000
    assert rows["one"]["latency_ms"] == pytest.approx(40)  # copied from the source run


def test_old_rows_without_the_field_still_load(tmp_path: Path, set_dir: Path, work: Path) -> None:
    judged_run(tmp_path, set_dir, work)
    path = set_dir / "runs" / "src" / "trials.jsonl"
    rows = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines() if x]
    for row in rows:
        row.pop("judge_latency_ms", None)
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    assert cli("metrics", "src", "--json", "--set", set_dir).returncode == 0
    assert cli("show", "src", "--set", set_dir).returncode == 0
    out = tmp_path / "d.html"
    assert dashboard("--set", set_dir, "--out", out).returncode == 0
    t = data_of(out)["sets"][0]["runs"][0]["time"]
    assert t["agent_ms_total"] == pytest.approx(120)  # the agent numbers are still read
    assert t["judge_ms_total"] is None
    assert t["judge_reported"] in (0, None)


# ------------------------------------------------------------ RUN.time in the dashboard data


def run_time(set_dir: Path, tmp_path: Path, run_id: str) -> dict[str, Any]:
    out = tmp_path / f"{run_id}.html"
    r = dashboard("--set", set_dir, "--out", out)
    assert r.returncode == 0, r.stderr
    runs = {x["run_id"]: x for x in data_of(out)["sets"][0]["runs"]}
    time_obj: dict[str, Any] = runs[run_id]["time"]
    assert set(time_obj) == TIME_KEYS
    return time_obj


def test_time_numbers_with_a_judge(tmp_path: Path, set_dir: Path, work: Path) -> None:
    judged_run(tmp_path, set_dir, work)
    t = run_time(set_dir, tmp_path, "src")
    assert t["agent_ms_total"] == pytest.approx(120)
    assert t["agent_ms_mean"] == pytest.approx(40)
    assert t["agent_ms_median"] == pytest.approx(40)
    assert t["agent_ms_max"] == pytest.approx(40)
    rows = trial_rows(set_dir, "src")
    reported = [r["judge_latency_ms"] for r in rows if r["judge_latency_ms"] is not None]
    assert t["judge_reported"] == len(reported) == 2
    assert t["judge_ms_total"] == pytest.approx(sum(reported))
    assert len(t["slowest"]) == 3  # one entry per task, none held out


def test_time_numbers_from_known_latencies_and_held_out_exclusion(
    tmp_path: Path, set_dir: Path, work: Path
) -> None:
    seed_tasks(
        set_dir,
        work,
        make_task("fast"),
        make_task("slow"),
        make_task("zzheld", split="held_out"),
    )
    runs = {
        "fast": [outcome("pass", 100), outcome("pass", 300)],
        "slow": [outcome("pass", 500), outcome("fail", 700)],
        "zzheld": [outcome("pass", 9000), outcome("pass", 11000)],
    }
    planned_run(tmp_path, set_dir, "r1", runs, k=2)  # type: ignore[arg-type]
    t = run_time(set_dir, tmp_path, "r1")
    values = [100, 300, 500, 700, 9000, 11000]
    assert t["agent_ms_total"] == pytest.approx(sum(values))
    assert t["agent_ms_mean"] == pytest.approx(statistics.mean(values))
    assert t["agent_ms_median"] == pytest.approx(statistics.median(values))
    assert t["agent_ms_max"] == pytest.approx(11000)
    assert t["judge_ms_total"] is None
    assert t["judge_reported"] in (0, None)
    # Held-out tasks are left out of `slowest`, which is slowest first.
    assert [s["task_id"] for s in t["slowest"]] == ["slow", "fast"]
    assert [s["agent_ms_mean"] for s in t["slowest"]] == pytest.approx([600, 200])
    assert all(set(s) == {"task_id", "agent_ms_mean"} for s in t["slowest"])


def test_slowest_holds_at_most_five_tasks(tmp_path: Path, set_dir: Path, work: Path) -> None:
    ids = [f"t{i}" for i in range(1, 8)]
    seed_tasks(set_dir, work, *[make_task(i) for i in ids])
    runs = {tid: [outcome("pass", 100 * n)] for n, tid in enumerate(ids, start=1)}
    planned_run(tmp_path, set_dir, "r1", runs, k=1)  # type: ignore[arg-type]
    t = run_time(set_dir, tmp_path, "r1")
    assert [s["task_id"] for s in t["slowest"]] == ["t7", "t6", "t5", "t4", "t3"]
    assert [s["agent_ms_mean"] for s in t["slowest"]] == pytest.approx([700, 600, 500, 400, 300])


def test_no_reported_latency_gives_nulls_and_empty_slowest(
    tmp_path: Path, set_dir: Path, work: Path
) -> None:
    seed_tasks(set_dir, work, make_task("a"))
    planned_run(tmp_path, set_dir, "r1", {"a": ["pass", "pass"]})
    t = run_time(set_dir, tmp_path, "r1")
    for key in ("agent_ms_total", "agent_ms_mean", "agent_ms_median", "agent_ms_max"):
        assert t[key] is None
    assert t["judge_ms_total"] is None
    assert t["judge_reported"] in (0, None)
    assert t["slowest"] == []


# ------------------------------------------------------------ the metrics time line


def time_lines(stdout: str) -> list[re.Match[str]]:
    return [m for line in stdout.splitlines() if (m := TIME_LINE.search(line))]


def test_metrics_prints_a_time_line_per_split_with_graded_trials(
    tmp_path: Path, set_dir: Path, work: Path
) -> None:
    seed_tasks(set_dir, work, make_task("a"), make_task("h", split="held_out"))
    runs = {
        "a": [outcome("pass", 100), outcome("pass", 300)],
        "h": [outcome("pass", 1000), outcome("pass", 3000)],
    }
    planned_run(tmp_path, set_dir, "r1", runs, k=2)  # type: ignore[arg-type]
    r = cli("metrics", "r1", "--set", set_dir)
    assert r.returncode == 0, r.stderr
    found = time_lines(r.stdout)
    assert 2 <= len(found) <= 3  # tune and held_out; an overall line is allowed
    triples = [(float(m["total"]), float(m["median"]), float(m["max"])) for m in found]
    assert any(t == pytest.approx((0.4, 0.2, 0.3)) for t in triples)  # tune: 100 and 300 ms
    assert any(t == pytest.approx((4.0, 2.0, 3.0)) for t in triples)  # held out: 1000 and 3000 ms
    assert all((m["n"], m["m"]) == ("0", "2") or m["m"] == "4" for m in found)


def test_metrics_time_line_counts_judge_reports(tmp_path: Path, set_dir: Path, work: Path) -> None:
    seed_tasks(set_dir, work, make_task("plain"), make_task("judged", checks=[J]))
    agent = write_agent(
        tmp_path, "agent", "print(json.dumps({'reply': 'sorry', 'latency_ms': 50}))"
    )
    judge = write_agent(tmp_path, "judge", JUDGE_SLEEP)
    r = cli(
        "run", "--agent", agent_command(agent), "--judge", agent_command(judge), "--k", "1",
        "--label", "v1", "--run-id", "r1", "--set", set_dir,
    )  # fmt: skip
    assert r.returncode == 0, r.stderr
    out = cli("metrics", "r1", "--set", set_dir)
    assert out.returncode == 0, out.stderr
    found = time_lines(out.stdout)
    assert found
    assert any((m["n"], m["m"]) == ("1", "2") for m in found)
    judge_totals = [float(m["judge"]) for m in found if (m["n"], m["m"]) == ("1", "2")]
    assert all(0.15 <= j < 5 for j in judge_totals)


def test_metrics_json_is_still_one_object(tmp_path: Path, set_dir: Path, work: Path) -> None:
    seed_tasks(set_dir, work, make_task("a"))
    planned_run(tmp_path, set_dir, "r1", {"a": [outcome("pass", 10)]}, k=1)  # type: ignore[arg-type]
    r = cli("metrics", "r1", "--json", "--set", set_dir)
    assert r.returncode == 0, r.stderr
    assert isinstance(r.json(), dict)
