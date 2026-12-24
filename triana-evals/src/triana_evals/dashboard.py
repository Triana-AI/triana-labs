"""`dashboard` (SPEC sections 13.1 and 14): one self-contained HTML page over one or more eval sets.

The page (`dashboard.html`) holds its data once, as JSON, and its inline script only reads and
draws that data: every number is computed here, comparisons and health flags by the same code as
`diff` and `tasks health`. The data names no held-out task and holds no conversation, reply,
reason, question or command text.
"""

from __future__ import annotations

import itertools
import json
from collections import Counter
from dataclasses import dataclass
from datetime import datetime
from importlib import resources
from pathlib import Path
from typing import Any, Final

from triana_evals import metrics, reports, runner, store
from triana_evals.formats import SCHEMA, InputError, Split, Task
from triana_evals.metrics import RunData

DEFAULT_TITLE: Final = "triana-evals dashboard"
GRID_SPLITS: Final = ("tune", "regression")
FLIP_KINDS: Final = ("pass_to_fail", "fail_to_pass")


@dataclass(frozen=True)
class SetSource:
    name: str
    directory: Path


def parse_source(text: str) -> SetSource:
    """`DIR` or `NAME=DIR`. A `=` counts as the separator only when no path separator comes
    before it, so a directory whose own name holds `=` can still be given as a path."""
    name, sep, rest = text.partition("=")
    if sep and "/" not in name:
        if not name or not rest:
            raise InputError(f"--set {text!r}: expected DIR or NAME=DIR")
        return SetSource(name, Path(rest))
    if not text:
        raise InputError("--set must not be empty")
    path = Path(text)
    return SetSource(path.resolve().name, path)


def parse_sources(values: list[str]) -> list[SetSource]:
    """Every `--set` value, checked before anything is read: unique names, existing folders."""
    sources = [parse_source(value) for value in values]
    names = [source.name for source in sources]
    duplicates = sorted({name for name in names if names.count(name) > 1})
    if duplicates:
        raise InputError(
            f"two sets have the display name {', '.join(map(repr, duplicates))}; "
            "give each a different NAME=DIR"
        )
    for source in sources:
        if not source.directory.is_dir():
            raise InputError(f"{source.directory}: no such set directory")
    return sources


def build_data(sources: list[SetSource], title: str) -> dict[str, Any]:
    return {
        "schema": SCHEMA,
        "title": title,
        "generated_at": store.utc_now(),
        "sets": [set_data(source) for source in sources],
    }


def task_counts(tasks: list[Task]) -> dict[str, int]:
    """Active tasks by split; retired tasks are counted apart whatever their split."""
    counts = {"tune": 0, "held_out": 0, "regression": 0, "retired": 0}
    for task in tasks:
        counts["retired" if task.status == "retired" else task.split] += 1
    return counts


def set_data(source: SetSource) -> dict[str, Any]:
    tasks = store.load_tasks(source.directory)
    grid_ids = [t.id for t in tasks if t.status == "active" and t.split in GRID_SPLITS]
    in_grid = set(grid_ids)
    named = {t.id for t in tasks if t.split != "held_out"}
    kinds: dict[str, str] = {}
    for task in tasks:
        if task.id in named:
            for check in task.checks:
                kinds.setdefault(check.id, check.kind)
    runs = sorted(
        runner.load_runs(source.directory),
        key=lambda run: (run.manifest.started_at, run.manifest.run_id),
    )
    floors = store.load_noise_floor(source.directory).entries
    health = {row["id"]: row["flags"] for row in reports.health_report(source.directory)["tasks"]}
    run_rows = [run_data(run, in_grid, named, kinds) for run in runs]
    return {
        "name": source.name,
        "set_version": store.set_version(tasks),
        "tasks": task_counts(tasks),
        "noise_floor": [
            {
                "key": key,
                "value": entry.value,
                "method": entry.method,
                "run_a": entry.run_a,
                "run_b": entry.run_b,
            }
            for key, entry in sorted(floors.items())
        ],
        "warnings": set_warnings(source.directory, runs, run_rows),
        "pairs": pairs(source.directory, runs, named, reports.task_splits(source.directory)),
        "runs": run_rows,
        "grid": {
            "task_ids": grid_ids,
            "cells": {run.manifest.run_id: grid_cells(run, grid_ids) for run in runs},
            "health": {task_id: health[task_id] for task_id in grid_ids},
            "tags": {t.id: list(t.tags) for t in tasks if t.id in in_grid},
        },
    }


def complete(runs: list[RunData]) -> list[RunData]:
    return [run for run in runs if run.manifest.status == "complete"]


def set_warnings(
    set_dir: Path, runs: list[RunData], rows: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Warning codes of SPEC section 14.2: the set-level one first, then each run's in run order.
    `rows` are the dashboard rows of `runs`, in the same order."""
    warnings: list[dict[str, Any]] = []
    done = complete(runs)
    if (
        done
        and store.noise_floor_value(set_dir, metrics.noise_floor_key(done[-1].manifest)) is None
    ):
        warnings.append({"code": "no_noise_floor", "run_id": None})
    for run, row in zip(runs, rows, strict=True):
        manifest = run.manifest
        judge = manifest.sockets.judge
        codes = [
            ("judge_unpinned", judge is not None and judge.lock is None),
            ("high_error_rate", row["errors"] * 10 > row["graded"] + row["errors"]),
            ("run_incomplete", manifest.status != "complete"),
            ("single_trial", manifest.k == 1),
        ]
        warnings += [{"code": code, "run_id": manifest.run_id} for code, hit in codes if hit]
    return warnings


def pairs(
    set_dir: Path, runs: list[RunData], named: set[str], splits: dict[str, Split]
) -> list[dict[str, Any]]:
    """Every unordered pair of complete runs, older run first, with the numbers of `diff A B`."""
    return [
        pair_data(set_dir, a, b, named, splits)
        for a, b in itertools.combinations(complete(runs), 2)
    ]


def pair_data(
    set_dir: Path, a: RunData, b: RunData, named: set[str], splits: dict[str, Split]
) -> dict[str, Any]:
    entry: dict[str, Any] = {"run_a": a.manifest.run_id, "run_b": b.manifest.run_id}
    report = (
        reports.diff(set_dir, a, b, splits) if metrics.same_judge(a.manifest, b.manifest) else None
    )
    if report is None or report["shared_tasks"] == 0:
        return {
            **entry,
            "comparable": False,
            "reason": "judge_differs" if report is None else "no_shared_tasks",
            "shared_tasks": None,
            "mean_diff": None,
            "interval": None,
            "noise_floor": None,
            "verdict": "unknown",
            "call": "unknown",
            "flips": {kind: [] for kind in FLIP_KINDS},
            "flip_counts": dict.fromkeys(FLIP_KINDS, 0),
        }
    paired, floor = report["paired"], report["noise_floor"]
    flipped = report["flips"]
    return {
        **entry,
        "comparable": True,
        "reason": None,
        "shared_tasks": report["shared_tasks"],
        "mean_diff": paired["mean"],
        "interval": None if paired["low"] is None else [paired["low"], paired["high"]],
        "noise_floor": floor["value"],
        "verdict": floor["verdict"],
        "call": metrics.call(paired, floor["value"], floor["verdict"]),
        "flips": {
            kind: [f["task_id"] for f in flipped[kind] if f["task_id"] in named]
            for kind in FLIP_KINDS
        },
        "flip_counts": {kind: len(flipped[kind]) for kind in FLIP_KINDS},
    }


def grid_cells(run: RunData, grid_ids: list[str]) -> dict[str, dict[str, int]]:
    """One cell per grid task that the run planned or has a row for."""
    present = metrics.run_task_ids(run) & set(grid_ids)
    return {
        tally.task_id: {"graded": tally.graded, "passed": tally.passed, "errors": tally.errors}
        for tally in metrics.tallies(run, present)
    }


def wall_seconds(started: str, ended: str | None) -> float | None:
    if ended is None:
        return None
    try:
        start, end = datetime.fromisoformat(started), datetime.fromisoformat(ended)
    except ValueError:
        return None
    return (end - start).total_seconds()


def run_data(
    run: RunData, shown_ids: set[str], named: set[str], kinds: dict[str, str]
) -> dict[str, Any]:
    """One run, counted over every split. `shown_ids` are the tasks that may be listed as
    slowest, `named` the tasks whose checks may be counted, `kinds` the kind of each check id."""
    manifest = run.manifest
    overall = metrics.block(run, metrics.run_task_ids(run))
    return {
        "run_id": manifest.run_id,
        "agent_label": manifest.agent_label,
        "status": manifest.status,
        "k": manifest.k,
        "set_version": manifest.set_version,
        "judge_identity": metrics.judge_identity(manifest),
        "rejudged_from": manifest.rejudged_from,
        "started_at": manifest.started_at,
        "ended_at": manifest.ended_at,
        "wall_seconds": wall_seconds(manifest.started_at, manifest.ended_at),
        "graded": overall["graded"],
        "passed": overall["passed"],
        "errors": overall["errors"],
        "pass_rate": overall["mean_pass_rate"],
        "interval": overall["wilson_trials"],
        "pass_at_k": overall["pass_at_k"],
        "pass_hat_k": overall["pass_hat_k"],
        "cost_usd_total": overall["guardrails"]["cost_usd_total"],
        "time": {
            **metrics.time_totals(run.trials),
            "slowest": metrics.slowest_tasks(run.trials, shown_ids),
        },
        "checks": check_counts(run, named, kinds),
        "error_reasons": dict(sorted(Counter(row.reason for row in run.errors).items())),
    }


def check_counts(run: RunData, named: set[str], kinds: dict[str, str]) -> list[dict[str, Any]]:
    """Per check id, over the trial rows of tasks that may be named. A check that errors turns
    its trial into an error row, so no trial row holds a check error and `errors` is 0."""
    counts: dict[str, Counter[str]] = {}
    for row in run.trials:
        if row.task_id in named:
            for result in row.checks:
                counts.setdefault(result.id, Counter())[result.result] += 1
    return [
        {
            "check_id": check_id,
            "kind": kinds.get(check_id),
            "passed": counts[check_id]["pass"],
            "failed": counts[check_id]["fail"],
            "errors": 0,
        }
        for check_id in sorted(counts)
    ]


def embedded_json(data: dict[str, Any]) -> str:
    """The data as JSON that is safe inside a script element: no `<`, and every `/` escaped so
    that no `</script>` and no URL scheme such as `https://` appears in the file."""
    text = json.dumps(data, sort_keys=True, ensure_ascii=False)
    return text.replace("<", "\\u003c").replace("/", "\\/")


def page(data: dict[str, Any]) -> str:
    template = resources.files("triana_evals").joinpath("dashboard.html").read_text("utf-8")
    return template.replace("@@DATA@@", embedded_json(data))


def write_page(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    store.write_atomic(path, page(data))
