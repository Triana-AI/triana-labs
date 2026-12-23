"""Step 5 acceptance tests: `show` and `triage` (SPEC sections 3, 6, 7)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from conftest import (
    agent_command,
    cli,
    files_under,
    make_task,
    planned_run,
    scripted_agent,
    seed_tasks,
    trial_rows,
)

BUCKETS = ["agent_gap", "grader_disagreement", "harness", "bad_task", "chance"]


def snap(set_dir: Path) -> dict[str, bytes]:
    return {p: (set_dir / p).read_bytes() for p in files_under(set_dir)}


# ------------------------------------------------------------ show


def show_fixture(tmp_path: Path, set_dir: Path, work: Path) -> None:
    """a-tune: trial 0 passes, trials 1 and 2 fail. d-tune: trial 0 fails.
    b-held (split held_out): all three trials fail.
    A reply passes the `contains sorry` check only when it contains `sorry`."""
    seed_tasks(
        set_dir,
        work,
        make_task("a-tune"),
        make_task("b-held", split="held_out"),
        make_task("d-tune"),
    )
    replies = {
        "a-tune/0": "PASSING-REPLY sorry",
        "a-tune/1": "UNIQ-TUNE-FAIL-1",
        "a-tune/2": "UNIQ-TUNE-FAIL-2",
        "b-held/0": "UNIQ-HELD-FAIL-0",
        "b-held/1": "UNIQ-HELD-FAIL-1",
        "b-held/2": "UNIQ-HELD-FAIL-2",
        "d-tune/0": "UNIQ-OTHER-FAIL",
        "d-tune/1": "sorry",
        "d-tune/2": "sorry",
    }
    agent = scripted_agent(tmp_path, "agent-show", replies)
    r = cli(
        "run", "--agent", agent_command(agent), "--k", "3", "--label", "v1",
        "--run-id", "r1", "--set", set_dir,
    )  # fmt: skip
    assert r.returncode == 0, r.stderr


def test_show_prints_failed_trials_with_transcripts(
    tmp_path: Path, set_dir: Path, work: Path
) -> None:
    show_fixture(tmp_path, set_dir, work)
    r = cli("show", "r1", "--set", set_dir)
    assert r.returncode == 0, r.stderr
    out = r.stdout
    for text in ("UNIQ-TUNE-FAIL-1", "UNIQ-TUNE-FAIL-2", "UNIQ-OTHER-FAIL"):
        assert text in out
    # The passing trial is not shown.
    assert "PASSING-REPLY" not in out
    # The transcript holds the task conversation as well as the new reply.
    assert "My order is late." in out
    # The failing check is named.
    assert "c1" in out


def test_show_withholds_held_out_trials_and_says_how_many(
    tmp_path: Path, set_dir: Path, work: Path
) -> None:
    show_fixture(tmp_path, set_dir, work)
    r = cli("show", "r1", "--set", set_dir)
    assert r.returncode == 0, r.stderr
    assert "UNIQ-HELD" not in r.stdout
    lines = [ln for ln in r.stdout.splitlines() if "withheld" in ln.lower()]
    assert lines, r.stdout
    assert any("3" in ln for ln in lines)


def test_show_include_held_out_prints_them(tmp_path: Path, set_dir: Path, work: Path) -> None:
    show_fixture(tmp_path, set_dir, work)
    r = cli("show", "r1", "--include-held-out", "--set", set_dir)
    assert r.returncode == 0, r.stderr
    for i in range(3):
        assert f"UNIQ-HELD-FAIL-{i}" in r.stdout
    assert "UNIQ-TUNE-FAIL-1" in r.stdout


def test_show_task_filter(tmp_path: Path, set_dir: Path, work: Path) -> None:
    show_fixture(tmp_path, set_dir, work)
    r = cli("show", "r1", "--task", "a-tune", "--set", set_dir)
    assert r.returncode == 0, r.stderr
    assert "UNIQ-TUNE-FAIL-1" in r.stdout
    assert "UNIQ-OTHER-FAIL" not in r.stdout


def test_show_held_out_task_by_name_is_still_withheld(
    tmp_path: Path, set_dir: Path, work: Path
) -> None:
    show_fixture(tmp_path, set_dir, work)
    r = cli("show", "r1", "--task", "b-held", "--set", set_dir)
    assert "UNIQ-HELD" not in r.stdout
    assert "UNIQ-HELD" not in r.stderr
    assert "withheld" in (r.stdout + r.stderr).lower()
    assert "invalid choice" not in r.stderr


def test_show_json_respects_the_held_out_guard(tmp_path: Path, set_dir: Path, work: Path) -> None:
    show_fixture(tmp_path, set_dir, work)
    r = cli("show", "r1", "--json", "--set", set_dir)
    assert r.returncode == 0, r.stderr
    assert isinstance(json.loads(r.stdout), dict)
    assert "UNIQ-HELD" not in r.stdout
    assert "UNIQ-TUNE-FAIL-1" in r.stdout
    r2 = cli("show", "r1", "--json", "--include-held-out", "--set", set_dir)
    assert r2.returncode == 0, r2.stderr
    assert "UNIQ-HELD-FAIL-0" in r2.stdout


def test_show_does_not_write(tmp_path: Path, set_dir: Path, work: Path) -> None:
    show_fixture(tmp_path, set_dir, work)
    before = snap(set_dir)
    assert cli("show", "r1", "--include-held-out", "--set", set_dir).returncode == 0
    assert snap(set_dir) == before


def test_show_unknown_run_exits_2(set_dir: Path) -> None:
    r = cli("show", "nope", "--set", set_dir)
    assert r.returncode == 2
    assert r.stderr.strip() != ""
    assert "invalid choice" not in r.stderr


# ------------------------------------------------------------ triage


def triage_fixture(tmp_path: Path, set_dir: Path, work: Path) -> None:
    seed_tasks(set_dir, work, make_task("t-a"), make_task("t-b"))
    planned_run(
        tmp_path,
        set_dir,
        "r1",
        {"t-a": ["fail", "pass"], "t-b": ["fail", "fail"]},
        k=2,
    )


def triage(set_dir: Path, run_id: str, task_id: str, trial: str, bucket: str) -> Any:
    return cli("triage", run_id, task_id, trial, bucket, "--set", set_dir)


@pytest.mark.parametrize("bucket", BUCKETS)
def test_triage_sets_the_bucket_and_changes_nothing_else(
    tmp_path: Path, set_dir: Path, work: Path, bucket: str
) -> None:
    triage_fixture(tmp_path, set_dir, work)
    before = snap(set_dir)
    rows_before = trial_rows(set_dir, "r1")
    assert [r["triage"] for r in rows_before] == [None] * 4
    r = triage(set_dir, "r1", "t-b", "1", bucket)
    assert r.returncode == 0, r.stderr
    rows_after = trial_rows(set_dir, "r1")
    key = [(x["task_id"], x["trial"]) for x in rows_before]
    assert [(x["task_id"], x["trial"]) for x in rows_after] == key  # order kept
    for old, new in zip(rows_before, rows_after, strict=True):
        if (old["task_id"], old["trial"]) == ("t-b", 1):
            assert new["triage"] == bucket
            assert {k: v for k, v in new.items() if k != "triage"} == {
                k: v for k, v in old.items() if k != "triage"
            }
        else:
            assert new == old
    # Only trials.jsonl is rewritten.
    after = snap(set_dir)
    assert {p for p in after if after[p] != before.get(p)} == {"runs/r1/trials.jsonl"}
    assert set(after) == set(before)


def test_triage_two_trials_with_different_buckets(
    tmp_path: Path, set_dir: Path, work: Path
) -> None:
    triage_fixture(tmp_path, set_dir, work)
    assert triage(set_dir, "r1", "t-a", "0", "harness").returncode == 0
    assert triage(set_dir, "r1", "t-b", "0", "chance").returncode == 0
    got = {(x["task_id"], x["trial"]): x["triage"] for x in trial_rows(set_dir, "r1")}
    assert got == {
        ("t-a", 0): "harness",
        ("t-a", 1): None,
        ("t-b", 0): "chance",
        ("t-b", 1): None,
    }


def test_triage_rejects_an_unknown_bucket(tmp_path: Path, set_dir: Path, work: Path) -> None:
    triage_fixture(tmp_path, set_dir, work)
    assert triage(set_dir, "r1", "t-a", "0", "agent_gap").returncode == 0  # command exists
    before = snap(set_dir)
    r = triage(set_dir, "r1", "t-b", "0", "nonsense")
    assert r.returncode == 2
    assert r.stderr.strip() != ""
    assert snap(set_dir) == before


def test_triage_a_passing_trial_is_refused(tmp_path: Path, set_dir: Path, work: Path) -> None:
    triage_fixture(tmp_path, set_dir, work)
    assert triage(set_dir, "r1", "t-a", "0", "agent_gap").returncode == 0  # command exists
    before = snap(set_dir)
    r = triage(set_dir, "r1", "t-a", "1", "agent_gap")  # t-a trial 1 passed
    assert r.returncode != 0
    assert r.stderr.strip() != ""
    assert snap(set_dir) == before


@pytest.mark.parametrize(
    "run_id,task_id,trial",
    [("r1", "t-zzz", "0"), ("r1", "t-a", "9"), ("r1", "t-a", "x")],
)
def test_triage_unknown_target_is_refused(
    tmp_path: Path, set_dir: Path, work: Path, run_id: str, task_id: str, trial: str
) -> None:
    triage_fixture(tmp_path, set_dir, work)
    assert triage(set_dir, "r1", "t-a", "0", "agent_gap").returncode == 0  # command exists
    before = snap(set_dir)
    r = triage(set_dir, run_id, task_id, trial, "agent_gap")
    assert r.returncode != 0
    assert r.stderr.strip() != ""
    assert snap(set_dir) == before


def test_triage_unknown_run_exits_2(tmp_path: Path, set_dir: Path, work: Path) -> None:
    triage_fixture(tmp_path, set_dir, work)
    assert triage(set_dir, "r1", "t-a", "0", "agent_gap").returncode == 0  # command exists
    r = triage(set_dir, "nope", "t-a", "0", "agent_gap")
    assert r.returncode == 2
    assert r.stderr.strip() != ""


def test_triage_a_trial_that_only_has_an_error_row_is_refused(
    tmp_path: Path, set_dir: Path, work: Path
) -> None:
    seed_tasks(set_dir, work, make_task("t-a"), make_task("t-b"))
    planned_run(tmp_path, set_dir, "r1", {"t-a": ["fail"], "t-b": ["error"]}, k=1)
    assert triage(set_dir, "r1", "t-a", "0", "agent_gap").returncode == 0  # command exists
    before = snap(set_dir)
    r = triage(set_dir, "r1", "t-b", "0", "agent_gap")
    assert r.returncode != 0
    assert snap(set_dir) == before


def test_diff_counts_buckets_instead_of_untriaged(
    tmp_path: Path, set_dir: Path, work: Path
) -> None:
    seed_tasks(set_dir, work, make_task("t-a"), make_task("t-b"))
    planned_run(tmp_path, set_dir, "r1", {"t-a": ["fail", "pass"], "t-b": ["fail", "fail"]}, k=2)
    planned_run(tmp_path, set_dir, "r2", {"t-a": ["pass", "fail"], "t-b": ["fail", "pass"]}, k=2)

    def counts(a: str, b: str) -> dict[str, dict[str, int]]:
        r = cli("diff", a, b, "--json", "--set", set_dir)
        assert r.returncode == 0, r.stderr
        return r.json()["triage"]

    zero = {b: 0 for b in BUCKETS}
    assert counts("r1", "r2") == {
        "a": {**zero, "untriaged": 3},
        "b": {**zero, "untriaged": 2},
    }
    assert triage(set_dir, "r1", "t-a", "0", "agent_gap").returncode == 0
    assert triage(set_dir, "r1", "t-b", "0", "agent_gap").returncode == 0
    assert triage(set_dir, "r1", "t-b", "1", "chance").returncode == 0
    assert triage(set_dir, "r2", "t-b", "0", "bad_task").returncode == 0
    assert counts("r1", "r2") == {
        "a": {**zero, "agent_gap": 2, "chance": 1, "untriaged": 0},
        "b": {**zero, "bad_task": 1, "untriaged": 1},
    }
