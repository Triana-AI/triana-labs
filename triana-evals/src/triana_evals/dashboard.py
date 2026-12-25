"""`dashboard` (SPEC sections 13.1, 14 and 15): one self-contained HTML page over eval suites.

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
from triana_evals.formats import (
    SCHEMA,
    CoverageFile,
    InputError,
    Split,
    Task,
    WorkspaceFile,
    parse_model,
    read_json_object,
)
from triana_evals.metrics import RunData

DEFAULT_TITLE: Final = "triana-evals dashboard"
GRID_SPLITS: Final = ("tune", "regression")
FLIP_KINDS: Final = ("pass_to_fail", "fail_to_pass")
AGREE_KEYS: Final = ("labelled", "agree", "stale")
HEALTH_FLAGS: Final = ("always_pass", "always_fail", "half_pass", "never_run")
COVERAGE_FILE: Final = "coverage.json"


@dataclass(frozen=True)
class SetSource:
    name: str
    directory: Path
    agent: str


def parse_source(text: str) -> SetSource:
    """`DIR`, `NAME=DIR` or `AGENT/NAME=DIR` (SPEC section 15.1). The part before the first `=`
    is split at its first `/` into agent and display name, both stripped; with no `/` the agent
    is the display name. With no `=` the whole value is the directory."""
    if not text:
        raise InputError("--set must not be empty")
    head, sep, rest = text.partition("=")
    if not sep:
        path = Path(text)
        name = path.resolve().name
        return SetSource(name, path, name)
    agent, slash, name = head.partition("/")
    agent, name = agent.strip(), name.strip()
    if not slash:
        name = agent
    if not agent or not name or not rest:
        raise InputError(f"--set {text!r}: expected DIR, NAME=DIR or AGENT/NAME=DIR")
    return SetSource(name, Path(rest), agent)


def parse_sources(values: list[str]) -> list[SetSource]:
    """Every `--set` value, checked before anything is read: unique names, existing folders."""
    return checked_sources([parse_source(value) for value in values])


def workspace_sources(path: Path) -> tuple[str | None, list[SetSource]]:
    """The title and suites of a `--config` file (SPEC section 16.1), names stripped, each
    relative `dir` resolved against the folder holding the file. Not yet checked for clashes."""
    workspace = parse_model(WorkspaceFile, read_json_object(path), str(path))
    sources: list[SetSource] = []
    for entry in workspace.agents:
        agent = entry.name.strip()
        if not agent:
            raise InputError(f"{path}: an agent name is empty")
        for suite in entry.suites:
            name = suite.name.strip()
            if not name:
                raise InputError(f"{path}: agent {agent!r} has a suite with an empty name")
            sources.append(SetSource(name, path.parent / suite.dir, agent))
    return workspace.title, sources


def resolve_sources(
    config: Path | None, values: list[str] | None
) -> tuple[str | None, list[SetSource]]:
    """The workspace file's suites, then the `--set` suites, checked together. Returns the
    file's title (None without a file or without a title)."""
    if config is None and not values:
        raise InputError("give --config FILE or at least one --set")
    title, sources = (None, []) if config is None else workspace_sources(config)
    sources += [parse_source(value) for value in values or []]
    return title, checked_sources(sources)


def checked_sources(sources: list[SetSource]) -> list[SetSource]:
    names = [source.name for source in sources]
    duplicates = sorted({name for name in names if names.count(name) > 1})
    if duplicates:
        raise InputError(
            f"two suites have the display name {', '.join(map(repr, duplicates))}; "
            "give each a different NAME=DIR"
        )
    for source in sources:
        if not source.directory.is_dir():
            raise InputError(f"{source.directory}: no such suite directory")
    return sources


def agents(sources: list[SetSource]) -> list[dict[str, Any]]:
    """Agents in first-seen order, each with its display names in command order."""
    found: dict[str, list[str]] = {}
    for source in sources:
        found.setdefault(source.agent, []).append(source.name)
    return [{"name": agent, "sets": names} for agent, names in found.items()]


def build_data(sources: list[SetSource], title: str) -> dict[str, Any]:
    return {
        "schema": SCHEMA,
        "title": title,
        "generated_at": store.utc_now(),
        "agents": agents(sources),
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
    health_rows = reports.health_report(source.directory, None)["tasks"]
    health = {row["id"]: row["flags"] for row in health_rows}
    splits = reports.task_splits(source.directory)
    held = {task_id for task_id, split in splits.items() if split == "held_out"}
    run_rows = [run_data(run, in_grid, named, kinds, held) for run in runs]
    baseline = baseline_run_id(source.directory, runs)
    return {
        "name": source.name,
        "agent": source.agent,
        "baseline_run_id": baseline,
        "default_pair": default_pair(runs, baseline),
        "health_counts": {
            flag: sum(1 for row in health_rows if flag in row["flags"]) for flag in HEALTH_FLAGS
        },
        "agreement": agreement(source.directory, runs),
        "set_version": store.set_version(tasks),
        "tasks": task_counts(tasks),
        "coverage": coverage(source.directory, tasks),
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
        "pairs": pairs(source.directory, runs, named, splits),
        "runs": run_rows,
        "grid": {
            "task_ids": grid_ids,
            "cells": {run.manifest.run_id: grid_cells(run, grid_ids) for run in runs},
            "health": {task_id: health[task_id] for task_id in grid_ids},
            "tags": {t.id: list(t.tags) for t in tasks if t.id in in_grid},
        },
    }


def coverage(set_dir: Path, tasks: list[Task]) -> dict[str, Any] | None:
    """SPEC section 16.3: per declared category, the active tasks (every part) carrying one of
    its tags. None when the suite has no coverage file."""
    path = set_dir / COVERAGE_FILE
    if not path.exists():
        return None
    declared = parse_model(CoverageFile, read_json_object(path), str(path))
    active = [set(task.tags) for task in tasks if task.status == "active"]
    categories = [
        {"name": c.name, "tasks": sum(1 for tags in active if tags & set(c.tags))}
        for c in declared.categories
    ]
    return {
        "covered": sum(1 for c in categories if c["tasks"]),
        "total": len(categories),
        "categories": categories,
    }


def complete(runs: list[RunData]) -> list[RunData]:
    return [run for run in runs if run.manifest.status == "complete"]


def baseline_run_id(set_dir: Path, runs: list[RunData]) -> str | None:
    """The marked run, or None when there is no mark or it no longer names a complete run."""
    mark = store.load_baseline(set_dir)
    if mark is None:
        return None
    done = {run.manifest.run_id for run in complete(runs)}
    return mark.run_id if mark.run_id in done else None


def other_agent(x: RunData, y: RunData) -> bool:
    """Whether two eval runs differ in agent identity or agent label."""
    agent_x, agent_y = x.manifest.sockets.agent, y.manifest.sockets.agent
    return (None if agent_x is None else agent_x.identity) != (
        None if agent_y is None else agent_y.identity
    ) or x.manifest.agent_label != y.manifest.agent_label


def default_pair(runs: list[RunData], baseline: str | None) -> dict[str, str] | None:
    """The pair the page answers first (SPEC section 20.3), over the complete eval runs that
    are not re-judged copies, oldest first (`runs` is in start order)."""
    candidates = [run for run in complete(runs) if run.manifest.rejudged_from is None]
    ids = [run.manifest.run_id for run in candidates]
    if baseline in ids:
        base = candidates[ids.index(baseline)]
        later = [run for run in candidates[ids.index(baseline) + 1 :] if other_agent(run, base)]
        others = [run for run in candidates if run is not base]
        chosen = later[-1] if later else others[-1] if others else None
        return None if chosen is None else {"run_a": baseline, "run_b": chosen.manifest.run_id}
    if len(candidates) < 2:
        return None
    after = candidates[-1]
    differing = [run for run in candidates[:-1] if other_agent(run, after)]
    before = differing[-1] if differing else candidates[-2]
    return {"run_a": before.manifest.run_id, "run_b": after.manifest.run_id}


def agreement(set_dir: Path, runs: list[RunData]) -> dict[str, Any] | None:
    """`agree --run` on the latest complete run, summed over checks; None without its labels."""
    done = complete(runs)
    if not done:
        return None
    latest = done[-1]
    report = metrics.agreement(reports.label_rows(set_dir), reports.run_results(latest))
    if not report["checks"]:
        return None
    totals = {key: sum(row[key] for row in report["checks"]) for key in AGREE_KEYS}
    return {"run_id": latest.manifest.run_id, **totals}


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
        reports.diff(set_dir, a, b, splits, set())
        if metrics.same_judge(a.manifest, b.manifest)
        else None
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
    run: RunData, shown_ids: set[str], named: set[str], kinds: dict[str, str], held: set[str]
) -> dict[str, Any]:
    """One run, counted over every split. `shown_ids` are the tasks that may be listed as
    slowest, `named` the tasks whose checks may be counted, `kinds` the kind of each check id,
    `held` the tasks whose current split is held out."""
    manifest = run.manifest
    overall = metrics.block(run, metrics.run_task_ids(run))
    guard = overall["guardrails"]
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
        "cost_usd_total": guard["cost_usd_total"],
        "judge_cost_usd": guard["judge_cost_usd"],
        "judge_cost_reported": guard["judge_cost_reported"],
        "scrubbed": manifest.scrubbed is True,
        "time": {
            **metrics.time_totals(run.trials),
            "slowest": metrics.slowest_tasks(run.trials, shown_ids),
        },
        "checks": check_counts(run, named, kinds),
        "error_reasons": dict(sorted(Counter(row.reason for row in run.errors).items())),
        "held_out_graded": sum(1 for row in run.trials if row.task_id in held),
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


def page(data: dict[str, Any] | None) -> str:
    """The app page. With data it is a snapshot that reads its embedded data; without, the
    data element is empty and the page fetches `api/data` (SPEC section 16.2). The default
    title is written in, so the side bar can leave it out (SPEC section 20.7)."""
    template = resources.files("triana_evals").joinpath("dashboard.html").read_text("utf-8")
    return template.replace('"@@DEFAULT_TITLE@@"', json.dumps(DEFAULT_TITLE)).replace(
        "@@DATA@@", "" if data is None else embedded_json(data)
    )


def write_page(path: Path, data: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    store.write_atomic(path, page(data))
