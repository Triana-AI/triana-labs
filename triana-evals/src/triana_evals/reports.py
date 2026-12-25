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


def held_out_ids(splits: dict[str, Split]) -> set[str]:
    """The tasks that are held-out by their current part (SPEC section 20.2)."""
    return {task_id for task_id, split in splits.items() if split == "held_out"}


def diff(
    set_dir: Path, a: RunData, b: RunData, splits: dict[str, Split], withhold: set[str]
) -> dict[str, Any]:
    """`diff A B --json` without the judge check, which the caller makes. The stored noise floor
    is used only when both runs have the same judge. Tasks in `withhold` leave the flip lists."""
    stored = (
        store.noise_floor_value(set_dir, metrics.noise_floor_key(b.manifest))
        if metrics.same_judge(a.manifest, b.manifest)
        else None
    )
    return metrics.diff_report(a, b, splits, stored, withhold)


def health_report(set_dir: Path, labels: set[str] | None) -> dict[str, Any]:
    """`tasks health --json` before any held-out row is withheld: active tasks over the complete
    runs of the current set version that are not re-judged copies (SPEC section 20.4), and with
    `labels` only the runs with one of those agent labels. `runs_counted` names them."""
    tasks = store.load_tasks(set_dir)
    version = store.set_version(tasks)
    runs = [
        run
        for run in runner.load_runs(set_dir)
        if run.manifest.status == "complete"
        and run.manifest.set_version == version
        and run.manifest.rejudged_from is None
        and (labels is None or run.manifest.agent_label in labels)
    ]
    active = {task.id: task.split for task in tasks if task.status == "active"}
    return {
        "set_version": version,
        "runs": len(runs),
        "runs_counted": [run.manifest.run_id for run in runs],
        "tasks": metrics.task_health(active, runs),
    }


def label_rows(set_dir: Path) -> list[tuple[str, str, str, bool]]:
    """Every label as (target, check id, human grade, stale), in file order, for
    `metrics.agreement`. A label is stale when its check has changed since it was written."""
    tasks = store.load_tasks(set_dir)
    return [
        (
            store.canonical_target(label.target),
            label.check_id,
            label.grade,
            label.check_sha is not None
            and label.check_sha != store.label_check_sha(tasks, label.target, label.check_id),
        )
        for label in store.load_labels(set_dir)
    ]


def run_results(run: RunData) -> dict[tuple[str, str], str]:
    """Each check result of a run by (trial target, check id), as `agree --run` compares them."""
    results: dict[tuple[str, str], str] = {}
    for row in run.trials:
        target = f"{row.run_id}/{row.task_id}/{row.trial}"
        for result in row.checks:
            results[(target, result.id)] = result.result
    return results
