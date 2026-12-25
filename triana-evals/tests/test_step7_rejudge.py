"""Step 7 acceptance tests: `rejudge` (SPEC section 11, "rejudge")."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest
from conftest import (
    SCHEMA,
    CliResult,
    agent_command,
    cli,
    error_rows,
    make_check,
    make_task,
    read_jsonl,
    seed_tasks,
    snapshot,
    trial_rows,
    write_agent,
)
from step7_support import (
    expected_identity,
    expected_stored_lock,
    judge_script,
    read_manifest,
    sha12,
    write_lock,
    write_manifest,
)

TS = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
TRIAL_KEYS = {
    "schema", "run_id", "task_id", "trial", "grade", "checks", "cost_usd", "latency_ms",
    "judge_latency_ms", "judge_cost_usd", "turns", "triage",
}  # fmt: skip

# Source judge: errors on text containing BROKEN, else passes when the text contains GOOD.
JUDGE_OLD = (
    "if 'BROKEN' in req['text']:\n"
    "    sys.stderr.write('old judge broke')\n"
    "    sys.exit(3)\n"
    "print(json.dumps({'grade': 'pass' if 'GOOD' in req['text'] else 'fail', 'reason': 'old'}))"
)
# New judge: the opposite on GOOD text, and it can handle BROKEN text.
JUDGE_NEW = (
    "print(json.dumps({'grade': 'fail' if 'GOOD' in req['text'] else 'pass', 'reason': 'new'}))"
)
JUDGE_DEAD = "sys.stderr.write('new judge down')\nsys.exit(3)"

REPLIES = {
    "tb/0": "BROKEN a",
    "tb/1": "BROKEN b",
    "tc/0": "sorry",
    "tc/1": "nope",
    "tj/0": "GOOD sorry",
    "tj/1": "bad sorry",
}


@dataclass
class Fixture:
    set_dir: Path
    tmp: Path
    agent_log: Path
    judge_old: str
    judge_new: str

    def rejudge(
        self, new_id: str = "rj", *extra: str | Path, judge: str | None = None
    ) -> CliResult:
        return cli(
            "rejudge", "src", "--run-id", new_id, "--judge", judge or self.judge_new,
            "--set", self.set_dir, *extra,
        )  # fmt: skip


@pytest.fixture
def fx(tmp_path: Path, set_dir: Path, work: Path) -> Fixture:
    """A finished run `src` with k=2 over four tasks.

    tb: judge task whose source judge failed (check_error, transcript exists).
    tc: code check only (trial 0 passes, trial 1 fails).
    te: the agent exits non-zero (error row, no transcript).
    tj: judge task (trial 0 passes, trial 1 fails under the old judge).
    """
    jq = make_check("j-q", "judge", question="Is it good?")
    seed_tasks(
        set_dir,
        work,
        make_task("tb", checks=[jq]),
        make_task("tc"),
        make_task("te"),
        make_task("tj", checks=[jq]),
    )
    log = tmp_path / "agent.log"
    body = (
        f"open({str(log)!r}, 'a').write(req['trial_id'] + '\\n')\n"
        f"replies = {REPLIES!r}\n"
        "tid, trial = req['trial_id'].split('/')[-2:]\n"
        "if tid == 'te':\n"
        "    sys.stderr.write('agent crashed')\n"
        "    sys.exit(3)\n"
        "print(json.dumps({'reply': replies[tid + '/' + trial], 'cost_usd': 0.25,"
        " 'latency_ms': 100}))"
    )
    agent = write_agent(tmp_path, "agent-src", body)
    judge_old = judge_script(tmp_path, "judge-old", JUDGE_OLD)
    judge_new = judge_script(tmp_path, "judge-new", JUDGE_NEW)
    r = cli(
        "run", "--agent", agent_command(agent), "--judge", judge_old, "--k", "2",
        "--label", "v1", "--note", "first note", "--run-id", "src", "--set", set_dir,
    )  # fmt: skip
    assert r.returncode == 0, r.stderr
    assert cli("triage", "src", "tj", "1", "chance", "--set", set_dir).returncode == 0
    return Fixture(set_dir, tmp_path, log, judge_old, judge_new)


def trials_by_key(set_dir: Path, run_id: str) -> dict[tuple[str, int], dict[str, Any]]:
    return {(t["task_id"], t["trial"]): t for t in trial_rows(set_dir, run_id)}


def errors_by_key(set_dir: Path, run_id: str) -> dict[tuple[str, int], dict[str, Any]]:
    return {(e["task_id"], e["trial"]): e for e in error_rows(set_dir, run_id)}


def transcript(set_dir: Path, run_id: str, task: str, trial: int) -> dict[str, Any]:
    path = set_dir / "runs" / run_id / "transcripts" / f"{task}__{trial}.json"
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return data


# ------------------------------------------------------------ the fixture itself


def test_fixture_source_run_is_what_the_tests_assume(fx: Fixture) -> None:
    t = trials_by_key(fx.set_dir, "src")
    assert {k: v["grade"] for k, v in t.items()} == {
        ("tc", 0): "pass", ("tc", 1): "fail", ("tj", 0): "pass", ("tj", 1): "fail",
    }  # fmt: skip
    e = errors_by_key(fx.set_dir, "src")
    assert {k: v["reason"] for k, v in e.items()} == {
        ("tb", 0): "check_error", ("tb", 1): "check_error",
        ("te", 0): "socket_exit", ("te", 1): "socket_exit",
    }  # fmt: skip
    assert (fx.set_dir / "runs" / "src" / "transcripts" / "tb__0.json").exists()
    assert not (fx.set_dir / "runs" / "src" / "transcripts" / "te__0.json").exists()


# ------------------------------------------------------------ exit 2 cases


def test_unknown_source_run_exits_2(fx: Fixture) -> None:
    r = cli("rejudge", "nope", "--run-id", "rj", "--judge", fx.judge_new, "--set", fx.set_dir)
    assert r.returncode == 2
    assert not (fx.set_dir / "runs" / "rj").exists()


def test_source_run_still_running_exits_2(fx: Fixture) -> None:
    m = read_manifest(fx.set_dir, "src")
    m["status"] = "running"
    m["ended_at"] = None
    write_manifest(fx.set_dir, "src", m)
    r = fx.rejudge()
    assert r.returncode == 2
    assert not (fx.set_dir / "runs" / "rj").exists()


def test_changed_set_version_exits_2(fx: Fixture, work: Path) -> None:
    edited = make_task("tc", tags=["changed"])
    f = work / "tc.edit.json"
    f.write_text(json.dumps(edited), encoding="utf-8")
    assert cli("tasks", "edit", f, "--reason", "tweak", "--set", fx.set_dir).returncode == 0
    r = fx.rejudge()
    assert r.returncode == 2
    assert not (fx.set_dir / "runs" / "rj").exists()


@pytest.mark.parametrize("bad", ["bad id", "-lead", ".lead", "a/b", "ünï", ""])
def test_invalid_new_run_id_exits_2(fx: Fixture, bad: str) -> None:
    before = snapshot(fx.set_dir / "runs")
    r = fx.rejudge(bad)
    assert r.returncode == 2
    assert snapshot(fx.set_dir / "runs") == before


def test_new_run_id_that_exists_exits_2_and_changes_nothing(fx: Fixture) -> None:
    before = snapshot(fx.set_dir / "runs")
    r = fx.rejudge("src")
    assert r.returncode == 2
    assert snapshot(fx.set_dir / "runs") == before


def test_new_run_id_that_exists_from_an_earlier_rejudge_exits_2(fx: Fixture) -> None:
    assert fx.rejudge("rj").returncode == 0
    before = snapshot(fx.set_dir / "runs" / "rj")
    assert fx.rejudge("rj").returncode == 2
    assert snapshot(fx.set_dir / "runs" / "rj") == before


def test_missing_run_id_exits_2(fx: Fixture) -> None:
    r = cli("rejudge", "src", "--judge", fx.judge_new, "--set", fx.set_dir)
    assert r.returncode == 2
    assert sorted(p.name for p in (fx.set_dir / "runs").iterdir()) == ["src"]


def test_missing_judge_exits_2(fx: Fixture) -> None:
    r = cli("rejudge", "src", "--run-id", "rj", "--set", fx.set_dir)
    assert r.returncode == 2
    assert not (fx.set_dir / "runs" / "rj").exists()


def test_judge_lock_without_judge_exits_2(fx: Fixture) -> None:
    lock = write_lock(fx.tmp / "lk")
    r = cli("rejudge", "src", "--run-id", "rj", "--judge-lock", lock, "--set", fx.set_dir)
    assert r.returncode == 2
    assert not (fx.set_dir / "runs" / "rj").exists()


def test_bad_judge_lock_exits_2(fx: Fixture) -> None:
    lock = write_lock(fx.tmp / "lk", provider="")
    r = fx.rejudge("rj", "--judge-lock", lock)
    assert r.returncode == 2
    assert not (fx.set_dir / "runs" / "rj").exists()


# ------------------------------------------------------------ no agent call, source untouched


def test_rejudge_never_calls_the_agent(fx: Fixture) -> None:
    calls_before = fx.agent_log.read_text(encoding="utf-8")
    assert calls_before.strip() != ""
    assert fx.rejudge().returncode == 0
    assert fx.agent_log.read_text(encoding="utf-8") == calls_before


def test_source_run_is_byte_identical_afterwards(fx: Fixture) -> None:
    before = snapshot(fx.set_dir / "runs" / "src")
    assert fx.rejudge().returncode == 0
    assert snapshot(fx.set_dir / "runs" / "src") == before


def test_source_run_is_byte_identical_after_a_failing_new_judge(fx: Fixture) -> None:
    before = snapshot(fx.set_dir / "runs" / "src")
    assert fx.rejudge(judge=judge_script(fx.tmp, "dead", JUDGE_DEAD)).returncode == 0
    assert snapshot(fx.set_dir / "runs" / "src") == before


# ------------------------------------------------------------ grades under the new judge


def test_judge_check_that_flips_changes_the_grade(fx: Fixture) -> None:
    assert fx.rejudge().returncode == 0
    t = trials_by_key(fx.set_dir, "rj")
    assert t[("tj", 0)]["grade"] == "fail"
    assert t[("tj", 1)]["grade"] == "pass"
    for trial, result, reason in ((0, "fail", "new"), (1, "pass", "new")):
        checks = t[("tj", trial)]["checks"]
        assert checks == [{"id": "j-q", "result": result, "reason": reason}]


def test_code_checks_give_the_same_result(fx: Fixture) -> None:
    assert fx.rejudge().returncode == 0
    src, new = trials_by_key(fx.set_dir, "src"), trials_by_key(fx.set_dir, "rj")
    for key in (("tc", 0), ("tc", 1)):
        assert new[key]["grade"] == src[key]["grade"]
        assert new[key]["checks"] == src[key]["checks"]


def test_every_trial_row_has_the_trial_shape_and_new_run_id(fx: Fixture) -> None:
    assert fx.rejudge().returncode == 0
    rows = trial_rows(fx.set_dir, "rj")
    assert rows
    for row in rows:
        assert set(row) == TRIAL_KEYS
        assert row["schema"] == SCHEMA
        assert row["run_id"] == "rj"


def test_trials_are_written_in_task_then_trial_order(fx: Fixture) -> None:
    assert fx.rejudge().returncode == 0
    keys = [(t["task_id"], t["trial"]) for t in trial_rows(fx.set_dir, "rj")]
    assert keys == sorted(keys)


def test_cost_and_latency_copied_turns_counted_triage_null(fx: Fixture) -> None:
    src = trials_by_key(fx.set_dir, "src")
    assert src[("tj", 1)]["triage"] == "chance"  # the source row was triaged
    assert fx.rejudge().returncode == 0
    new = trials_by_key(fx.set_dir, "rj")
    for key in (("tc", 0), ("tc", 1), ("tj", 0), ("tj", 1)):
        assert new[key]["cost_usd"] == pytest.approx(0.25)
        assert new[key]["latency_ms"] == pytest.approx(100)
        assert new[key]["turns"] == 2  # one assistant message in the task, plus the reply
        assert new[key]["triage"] is None


def test_source_check_error_becomes_graded_under_a_working_new_judge(fx: Fixture) -> None:
    assert fx.rejudge().returncode == 0
    new = trials_by_key(fx.set_dir, "rj")
    for trial in (0, 1):
        row = new[("tb", trial)]
        assert row["grade"] == "pass"
        assert row["checks"] == [{"id": "j-q", "result": "pass", "reason": "new"}]
        # The source had no trial row for it, so there is nothing to copy.
        assert row["cost_usd"] is None
        assert row["latency_ms"] is None
        assert row["turns"] == 2
    assert ("tb", 0) not in errors_by_key(fx.set_dir, "rj")


def test_new_judge_that_fails_gives_check_error(fx: Fixture) -> None:
    r = fx.rejudge(judge=judge_script(fx.tmp, "dead", JUDGE_DEAD))
    assert r.returncode == 0, r.stderr
    new_trials = trials_by_key(fx.set_dir, "rj")
    new_errors = errors_by_key(fx.set_dir, "rj")
    assert set(new_trials) == {("tc", 0), ("tc", 1)}  # code-only task still graded
    for key in (("tb", 0), ("tb", 1), ("tj", 0), ("tj", 1)):
        e = new_errors[key]
        assert e["reason"] == "check_error"
        assert e["run_id"] == "rj"
        assert "j-q" in json.dumps(e["detail"])
        assert "judge_socket_failed" in json.dumps(e["detail"])
        assert key not in new_trials


def test_retries_option_is_accepted(fx: Fixture) -> None:
    r = fx.rejudge("rj", "--retries", "1", "--timeout", "30")
    assert r.returncode == 0, r.stderr


def test_judge_timeout_option_applies(fx: Fixture) -> None:
    slow = judge_script(fx.tmp, "slow", "time.sleep(30)")
    r = fx.rejudge("rj", "--timeout", "1", judge=slow)
    assert r.returncode == 0, r.stderr
    errs = errors_by_key(fx.set_dir, "rj")
    assert errs[("tj", 0)]["reason"] == "check_error"
    assert "judge_socket_failed" in json.dumps(errs[("tj", 0)]["detail"])


# ------------------------------------------------------------ transcripts and agent errors


def test_transcripts_are_copied_with_the_new_run_id(fx: Fixture) -> None:
    assert fx.rejudge().returncode == 0
    for task in ("tb", "tc", "tj"):
        for trial in (0, 1):
            old = transcript(fx.set_dir, "src", task, trial)
            new = transcript(fx.set_dir, "rj", task, trial)
            assert new["run_id"] == "rj"
            assert new == {**old, "run_id": "rj"}


def test_no_transcript_is_made_for_an_agent_error(fx: Fixture) -> None:
    assert fx.rejudge().returncode == 0
    for trial in (0, 1):
        assert not (fx.set_dir / "runs" / "rj" / "transcripts" / f"te__{trial}.json").exists()


def test_agent_error_row_is_copied_with_the_new_run_id(fx: Fixture) -> None:
    assert fx.rejudge().returncode == 0
    src, new = errors_by_key(fx.set_dir, "src"), errors_by_key(fx.set_dir, "rj")
    for trial in (0, 1):
        key = ("te", trial)
        assert new[key]["reason"] == "socket_exit"
        assert new[key]["run_id"] == "rj"
        assert new[key] == {**src[key], "run_id": "rj"}
        assert key not in trials_by_key(fx.set_dir, "rj")


def test_missing_transcript_and_error_row_gives_no_transcript_error(fx: Fixture) -> None:
    (fx.set_dir / "runs" / "src" / "transcripts" / "tc__1.json").unlink()
    assert fx.rejudge().returncode == 0
    new_errors = errors_by_key(fx.set_dir, "rj")
    e = new_errors[("tc", 1)]
    assert e["reason"] == "no_transcript"
    assert e["run_id"] == "rj"
    assert ("tc", 1) not in trials_by_key(fx.set_dir, "rj")
    assert ("tc", 0) in trials_by_key(fx.set_dir, "rj")


def test_totals_over_both_kinds_of_row(fx: Fixture) -> None:
    assert fx.rejudge().returncode == 0
    keys = set(trials_by_key(fx.set_dir, "rj")) | set(errors_by_key(fx.set_dir, "rj"))
    assert keys == {(t, i) for t in ("tb", "tc", "te", "tj") for i in (0, 1)}


# ------------------------------------------------------------ the new manifest


def test_new_manifest_fields(fx: Fixture) -> None:
    lock = write_lock(fx.tmp / "lk")
    r = fx.rejudge("rj", "--judge-lock", lock)
    assert r.returncode == 0, r.stderr
    src, new = read_manifest(fx.set_dir, "src"), read_manifest(fx.set_dir, "rj")
    assert new["schema"] == SCHEMA
    assert new["run_id"] == "rj"
    assert new["rejudged_from"] == "src"
    assert new["status"] == "complete"
    for key in ("set_version", "agent_label", "k", "note", "task_ids"):
        assert new[key] == src[key], key
    assert new["note"] == "first note"
    assert new["k"] == 2
    assert new["sockets"]["agent"] == src["sockets"]["agent"]
    stored = expected_stored_lock(lock)
    assert new["sockets"]["judge"] == {
        "command": fx.judge_new,
        "identity": expected_identity(fx.judge_new, stored),
        "lock": stored,
    }
    assert new["git_commit"] is None or isinstance(new["git_commit"], str)
    assert TS.match(new["started_at"])
    assert TS.match(new["ended_at"])
    assert new["ended_at"] >= new["started_at"]
    assert new["started_at"] >= src["ended_at"]


def test_new_manifest_without_a_lock(fx: Fixture) -> None:
    assert fx.rejudge().returncode == 0
    judge = read_manifest(fx.set_dir, "rj")["sockets"]["judge"]
    assert judge == {"command": fx.judge_new, "identity": sha12(fx.judge_new), "lock": None}


def test_source_manifest_has_null_rejudged_from(fx: Fixture) -> None:
    assert read_manifest(fx.set_dir, "src")["rejudged_from"] is None


def test_rejudge_of_a_rejudged_run_names_its_direct_source(fx: Fixture) -> None:
    assert fx.rejudge("rj").returncode == 0
    r = cli("rejudge", "rj", "--run-id", "rj2", "--judge", fx.judge_old, "--set", fx.set_dir)
    assert r.returncode == 0, r.stderr
    assert read_manifest(fx.set_dir, "rj2")["rejudged_from"] == "rj"


# ------------------------------------------------------------ output


def test_json_output_shape_and_counts(fx: Fixture) -> None:
    r = fx.rejudge("rj", "--json")
    assert r.returncode == 0, r.stderr
    assert r.json() == {
        "run_id": "rj", "rejudged_from": "src", "graded": 6, "passed": 4, "failed": 2, "errors": 2,
    }  # fmt: skip


def test_json_counts_match_the_rows_on_disk(fx: Fixture) -> None:
    r = fx.rejudge("rj", "--json", judge=judge_script(fx.tmp, "dead", JUDGE_DEAD))
    assert r.returncode == 0, r.stderr
    assert r.json() == {
        "run_id": "rj", "rejudged_from": "src", "graded": 2, "passed": 1, "failed": 1, "errors": 6,
    }  # fmt: skip


def test_text_output_is_a_short_summary(fx: Fixture) -> None:
    r = fx.rejudge()
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() != ""
    assert "rj" in r.stdout
    assert "Traceback" not in r.stderr


def test_metrics_text_says_rejudged_from(fx: Fixture) -> None:
    assert fx.rejudge().returncode == 0
    r = cli("metrics", "rj", "--set", fx.set_dir)
    assert r.returncode == 0, r.stderr
    assert "rejudged from src" in r.stdout
    plain = cli("metrics", "src", "--set", fx.set_dir)
    assert "rejudged from" not in plain.stdout


def test_metrics_json_of_a_rejudged_run_has_the_usual_shape(fx: Fixture) -> None:
    assert fx.rejudge().returncode == 0
    m = cli("metrics", "rj", "--json", "--set", fx.set_dir).json()
    assert set(m) == {
        "run_id", "set_version", "agent_label", "k", "status", "overall", "splits", "withheld",
    }  # fmt: skip
    assert m["overall"]["graded"] == 6
    assert m["overall"]["passed"] == 4
    assert m["overall"]["errors"] == 2


# ------------------------------------------------------------ a re-judged run is an ordinary run


def test_diff_between_source_and_rejudge_under_the_same_judge_identity(fx: Fixture) -> None:
    r = fx.rejudge("same", judge=fx.judge_old)
    assert r.returncode == 0, r.stderr
    d = cli("diff", "src", "same", "--json", "--set", fx.set_dir)
    assert d.returncode == 0, d.stderr
    data = d.json()
    assert "judge_differs" not in data["warnings"]
    assert data["paired"]["mean"] == pytest.approx(0.0)
    assert data["flips"] == {"pass_to_fail": [], "fail_to_pass": []}


def test_diff_between_source_and_rejudge_under_a_new_judge_exits_2(fx: Fixture) -> None:
    assert fx.rejudge("rj").returncode == 0
    r = cli("diff", "src", "rj", "--set", fx.set_dir)
    assert r.returncode == 2
    assert "rejudge" in r.stderr
    assert "--allow-judge-mismatch" in r.stderr
    ok = cli("diff", "src", "rj", "--allow-judge-mismatch", "--json", "--set", fx.set_dir)
    assert ok.returncode == 0, ok.stderr
    assert "judge_differs" in ok.json()["warnings"]
    assert ok.json()["shared_tasks"] == 2  # tc and tj; tb was an error in the source


def test_rejudged_run_works_with_show_triage_label_and_agree(fx: Fixture) -> None:
    assert fx.rejudge().returncode == 0
    show = cli("show", "rj", "--set", fx.set_dir)
    assert show.returncode == 0, show.stderr
    tri = cli("triage", "rj", "tc", "1", "agent_gap", "--set", fx.set_dir)
    assert tri.returncode == 0, tri.stderr
    assert trials_by_key(fx.set_dir, "rj")[("tc", 1)]["triage"] == "agent_gap"
    assert trials_by_key(fx.set_dir, "src")[("tc", 1)]["triage"] is None
    lab = cli("label", "rj/tc/1", "c1", "fail", "--who", "tester", "--set", fx.set_dir)
    assert lab.returncode == 0, lab.stderr
    agree = cli("agree", "--run", "rj", "--json", "--set", fx.set_dir)
    assert agree.returncode == 0, agree.stderr
    assert agree.json()["labels"] == 1


def test_rejudged_run_does_not_count_in_tasks_health(fx: Fixture) -> None:
    # SPEC 20.4 and 20.9: a re-judged copy is not one more eval run for `tasks health`.
    assert fx.rejudge().returncode == 0
    h = cli("tasks", "health", "--json", "--set", fx.set_dir)
    assert h.returncode == 0, h.stderr
    assert h.json()["runs"] == 1


def test_agent_error_rows_are_appended_only_once_per_trial(fx: Fixture) -> None:
    assert fx.rejudge().returncode == 0
    rows = read_jsonl(fx.set_dir / "runs" / "rj" / "errors.jsonl")
    keys = [(e["task_id"], e["trial"]) for e in rows]
    assert len(keys) == len(set(keys)) == 2
