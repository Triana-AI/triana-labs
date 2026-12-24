"""The `diff` and `tasks health` reports, built from a set directory.

The command line and the dashboard both call these, so the page can never disagree with the
command line about a comparison or a health flag.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any

from triana_evals import metrics, runner, store
from triana_evals.formats import Split
from triana_evals.metrics import RunData


def task_splits(set_dir: Path) -> dict[str, Split]:
    """The split of every task that still has a task file (retired tasks keep theirs)."""
    return {task.id: task.split for task in store.load_tasks(set_dir)}


def diff(set_dir: Path, a: RunData, b: RunData, splits: dict[str, Split]) -> dict[str, Any]:
    """`diff A B --json` without the judge check, which the caller makes. The stored noise floor
    is used only when both runs have the same judge."""
    stored = (
        store.noise_floor_value(set_dir, metrics.noise_floor_key(b.manifest))
        if metrics.same_judge(a.manifest, b.manifest)
        else None
    )
    return metrics.diff_report(a, b, splits, stored)


def health_report(set_dir: Path) -> dict[str, Any]:
    """`tasks health --json`: active tasks over the complete runs of the current set version."""
    tasks = store.load_tasks(set_dir)
    version = store.set_version(tasks)
    runs = [
        run
        for run in runner.load_runs(set_dir)
        if run.manifest.status == "complete" and run.manifest.set_version == version
    ]
    active = {task.id: task.split for task in tasks if task.status == "active"}
    return {"set_version": version, "runs": len(runs), "tasks": metrics.task_health(active, runs)}
