"""Helpers shared by the step 9 tests (SPEC section 13). Not a test module."""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from conftest import CliResult, cli, make_task, planned_run, seed_tasks
from step7_support import read_manifest, write_manifest

DATA_RE = re.compile(
    r'<script type="application/json" id="triana-evals-data">(.*?)</script>', re.DOTALL
)
RUN_KEYS = {
    "run_id", "agent_label", "status", "k", "set_version", "judge_identity", "rejudged_from",
    "started_at", "ended_at", "wall_seconds", "graded", "passed", "errors", "pass_rate",
    "interval", "pass_at_k", "pass_hat_k", "cost_usd_total", "time",
    "checks", "error_reasons", "held_out_graded", "scrubbed", "judge_cost_usd",
    "judge_cost_reported",
}  # fmt: skip
TIME_KEYS = {
    "agent_ms_total", "agent_ms_mean", "agent_ms_median", "agent_ms_max", "judge_ms_total",
    "judge_reported", "slowest",
}  # fmt: skip
SET_KEYS = {
    "name", "set_version", "tasks", "noise_floor", "runs", "grid", "warnings", "pairs",
    "agent", "baseline_run_id", "default_pair", "health_counts", "agreement", "coverage",
}  # fmt: skip


def outcome(
    result: str, ms: float | None = None, cost: float | None = None, **extra: Any
) -> dict[str, Any]:
    """One planned trial for `planned_run`, with optional reported latency and cost."""
    entry: dict[str, Any] = {"result": result, **extra}
    if ms is not None:
        entry["latency_ms"] = ms
    if cost is not None:
        entry["cost_usd"] = cost
    return entry


def wilson(passed: int, graded: int) -> list[float]:
    """95% Wilson interval, z = 1.96, written out again here on purpose."""
    z = 1.96
    p = passed / graded
    denom = 1 + z**2 / graded
    centre = (p + z**2 / (2 * graded)) / denom
    half = z * math.sqrt(p * (1 - p) / graded + z**2 / (4 * graded**2)) / denom
    return [max(0.0, centre - half), min(1.0, centre + half)]


def dashboard(*args: str | Path) -> CliResult:
    r = cli("dashboard", *args)
    assert "invalid choice" not in r.stderr  # the command must exist
    assert "unrecognized arguments" not in r.stderr  # and know the flags
    return r


def data_of(path: Path) -> dict[str, Any]:
    text = path.read_text(encoding="utf-8")
    found = DATA_RE.findall(text)
    assert len(found) == 1, "expected exactly one triana-evals-data element"
    data: dict[str, Any] = json.loads(found[0])
    return data


def parse_time(text: str) -> datetime:
    return datetime.fromisoformat(text)


@dataclass
class World:
    set_dir: Path
    old_version: str  # set version the runs were made under
    new_version: str  # set version now (after retiring `old-c`)


# Held-out task id is distinctive so a search over the file can prove it never appears.
HELD = "zzheld"

# r1 (k=2): the agent reports latency and cost. r2 (k=2): cost only, with errors.
R1: dict[str, list[dict[str, Any]]] = {
    "tune-a": [outcome("pass", 100, 0.25), outcome("fail", 300, 0.25)],
    "reg-b": [outcome("pass", 500, 0.25), outcome("pass", 500, 0.25)],
    HELD: [outcome("fail", 900, 0.25), outcome("fail", 1100, 0.25)],
    "old-c": [outcome("pass", None, 0.25), outcome("pass", None, 0.25)],
}
R2: dict[str, list[dict[str, Any]]] = {
    "tune-a": [outcome("pass", None, 0.5), outcome("pass", None, 0.5)],
    "reg-b": [outcome("pass", None, 0.5), outcome("error")],
    HELD: [outcome("pass", None, 0.5), outcome("fail", None, 0.5)],
    "old-c": [outcome("error"), outcome("error")],
}


def build_world(root: Path) -> World:
    """Two hand-built runs over four tasks (tune, regression, held out, later retired).

    r1 started later than r2 on purpose (the clock in the manifests is rewritten), r1 ran for 7
    seconds and r2 has no end time. The noise floor of r1 against r2 is saved. `old-c` is retired
    last, so the set version now differs from the version the runs were made under.
    """
    from conftest import independent_set_version

    set_dir = root / "world"
    work = root / "inputs"
    set_dir.mkdir()
    work.mkdir()
    seed_tasks(
        set_dir,
        work,
        make_task("tune-a"),
        make_task("reg-b", split="regression"),
        make_task(HELD, split="held_out"),
        make_task("old-c"),
    )
    old_version = independent_set_version(set_dir)
    planned_run(root, set_dir, "r1", R1, k=2)  # type: ignore[arg-type]
    planned_run(root, set_dir, "r2", R2, k=2)  # type: ignore[arg-type]
    saved = cli("diff", "r1", "r2", "--save-noise-floor", "--set", set_dir)
    assert saved.returncode == 0, saved.stderr
    retired = cli("tasks", "retire", "old-c", "--reason", "gone", "--set", set_dir)
    assert retired.returncode == 0, retired.stderr
    m1 = read_manifest(set_dir, "r1")
    m1.update(started_at="2026-03-01T10:00:00Z", ended_at="2026-03-01T10:00:07Z")
    write_manifest(set_dir, "r1", m1)
    m2 = read_manifest(set_dir, "r2")
    m2.update(started_at="2026-03-01T09:00:00Z", ended_at=None)
    write_manifest(set_dir, "r2", m2)
    return World(set_dir, old_version, independent_set_version(set_dir))
