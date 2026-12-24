"""Helpers shared by the step 11 tests (SPEC section 15). Not a test module.

Every set is hand-built with stub sockets. Sets live at `<base>/sets/<name>` so the base name of
the directory is the name, which is what a bare `--set DIR` shows.
"""

from __future__ import annotations

import json
import shutil
from pathlib import Path
from typing import Any

from conftest import (
    agent_command,
    cli,
    make_check,
    make_task,
    planned_run,
    scripted_agent,
    seed_tasks,
    stored_tasks,
    write_json,
)
from step10_support import HELD, HELD_TAG, stamp

TASKS = ("t1", "t2", "t3", "t4")

# A run is (run_id, counts per task, status). Counts are one entry per task in TASKS, then one
# for the held-out task when the set has one. An entry is 0, 1 or 2 passes of 2, or a list.
RunSpec = tuple[str, list[Any], str]


def paths(base: Path, name: str) -> tuple[Path, Path, Path]:
    root = base / "stubs" / name
    set_dir = base / "sets" / name
    work = root / "inputs"
    set_dir.mkdir(parents=True)
    work.mkdir(parents=True)
    return root, set_dir, work


def outcome(count: Any) -> list[str]:
    if isinstance(count, list):
        return count
    return ["pass"] * count + ["fail"] * (2 - count)


def mk(base: Path, name: str, runs: list[RunSpec], *, held: bool = False) -> Path:
    """A set with tasks t1..t4 (and a held-out task) and the given runs, one per hour."""
    root, set_dir, work = paths(base, name)
    tasks = [make_task(t) for t in TASKS]
    ids = list(TASKS)
    if held:
        tasks.append(make_task(HELD, split="held_out", tags=[HELD_TAG]))
        ids.append(HELD)
    seed_tasks(set_dir, work, *tasks)
    for hour, (run_id, counts, status) in enumerate(runs, start=8):
        assert len(counts) == len(ids)
        planned_run(
            root, set_dir, run_id, {t: outcome(c) for t, c in zip(ids, counts, strict=True)}, k=2
        )
        stamp(set_dir, run_id, hour, status=status)
    return set_dir


def same_runs(ids: list[str], *, last: str = "complete") -> list[RunSpec]:
    runs: list[RunSpec] = [(i, [2, 1, 2, 0], "complete") for i in ids]
    runs[-1] = (ids[-1], [2, 1, 2, 0], last)
    return runs


def mark(set_dir: Path, run_id: str) -> None:
    """Write `baseline.json` by hand (SPEC 15.2) so the fixtures do not need the new command."""
    stored = {"schema": "triana-evals/1", "run_id": run_id, "marked_at": "2026-03-01T00:00:00Z"}
    (set_dir / "baseline.json").write_text(json.dumps(stored), encoding="utf-8")


# ------------------------------------------------------------ the sets of the big dashboard

NOB_RUNS: list[RunSpec] = [
    ("q3", [2, 0, 1, 0, 2], "complete"),
    ("q2", [2, 0, 1, 0, 2], "complete"),
    ("q1", [2, 0, 1, 1, ["error", "error"]], "complete"),
]
REPLIES = {"t/0": "sorry refund", "t/1": "sorry", "t/2": "nope", "t/3": "nope refund"}
POLITE = make_check("polite", "contains", value="sorry")
REFUNDS = make_check("refunds", "contains", value="refund")


def label(set_dir: Path, target: str, check_id: str, grade: str) -> None:
    r = cli("label", target, check_id, grade, "--who", "rita", "--set", set_dir)
    assert r.returncode == 0, r.stderr


def mk_labelled(base: Path, name: str, labelled_run: str, *, edit_after: bool) -> Path:
    """Task `t` with two checks, runs `l1` (hour 8) and `l2` (hour 9) of four trials each.

    Four labels go on `labelled_run`. With `edit_after` the polite check is edited afterwards (its
    old labels turn stale) and one new polite label is added.
    """
    root, set_dir, work = paths(base, name)
    seed_tasks(set_dir, work, make_task("t", checks=[POLITE, REFUNDS]))
    for hour, run_id in enumerate(("l1", "l2"), start=8):
        agent = scripted_agent(root, f"agent-{run_id}", REPLIES)
        r = cli(
            "run", "--agent", agent_command(agent), "--k", "4", "--label", "v1",
            "--run-id", run_id, "--set", set_dir,
        )  # fmt: skip
        assert r.returncode == 0, r.stderr
        stamp(set_dir, run_id, hour)
    for target, check_id, grade in [
        ("t/0", "polite", "pass"),
        ("t/1", "polite", "fail"),
        ("t/2", "polite", "pass"),
        ("t/0", "refunds", "pass"),
        ("t/3", "refunds", "fail"),
    ]:
        label(set_dir, f"{labelled_run}/{target}", check_id, grade)
    if edit_after:
        task = stored_tasks(set_dir)["t"]
        for check in task["checks"]:
            if check["id"] == "polite":
                check["value"] = "apologies"
        edited = write_json(work / "edit.json", task)
        r = cli("tasks", "edit", edited, "--reason", "edit", "--set", set_dir)
        assert r.returncode == 0, r.stderr
        label(set_dir, f"{labelled_run}/t/3", "polite", "pass")
    return set_dir


def agree_totals(set_dir: Path, run_id: str) -> dict[str, int]:
    r = cli("agree", "--run", run_id, "--json", "--set", set_dir)
    assert r.returncode == 0, r.stderr
    checks = r.json()["checks"]
    return {k: sum(c[k] for c in checks) for k in ("labelled", "agree", "stale")}


def build_sets(base: Path, private_dir: Path) -> dict[str, Path]:
    """Every set of the big dashboard, by display name."""
    out: dict[str, Path] = {}
    out["Nob"] = mk(base, "Nob", NOB_RUNS, held=True)

    out["Bas1"] = mk(base, "Bas1", same_runs(["x1", "x2", "x3"]))
    mark(out["Bas1"], "x1")
    out["BasMid"] = mk(base, "BasMid", same_runs(["x1", "x2", "x3"]))
    mark(out["BasMid"], "x2")
    out["BasLatest"] = mk(base, "BasLatest", same_runs(["x1", "x2", "x3"]))
    mark(out["BasLatest"], "x3")

    out["BasGone"] = mk(base, "BasGone", same_runs(["g1", "g2", "g3"]))
    mark(out["BasGone"], "g1")
    shutil.rmtree(out["BasGone"] / "runs" / "g1")

    out["BasRunning"] = mk(base, "BasRunning", same_runs(["y1", "y2", "y3"], last="running"))
    (out["BasRunning"] / "baseline.json").write_text(
        json.dumps(
            {"schema": "triana-evals/1", "run_id": "y3", "marked_at": "2026-03-01T00:00:00Z"}
        ),
        encoding="utf-8",
    )

    out["One"] = mk(base, "One", same_runs(["o1", "o2"], last="running"))
    mark(out["One"], "o1")

    out["Empty"] = mk(base, "Empty", [])

    skip = same_runs(["z1", "z2", "z3"])
    skip[1] = ("z2", [2, 1, 2, 0], "running")
    out["Skip"] = mk(base, "Skip", skip)

    out["Agr"] = mk_labelled(base, "Agr", "l2", edit_after=True)
    out["AgrOld"] = mk_labelled(base, "AgrOld", "l1", edit_after=False)

    from step10_support import build_private

    out["R"] = build_private(private_dir)
    return out
