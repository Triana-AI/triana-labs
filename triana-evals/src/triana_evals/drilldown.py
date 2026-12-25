"""Trial drill-down for `app` (SPEC sections 17.3 to 17.5): one eval run or one trial at a time.

Every name in a request is matched against the names found on disk (suite display names, run
folders, the run's task ids) and only the matched name is used from then on, so `..`, `/` and
absolute paths only ever give 404. Held-out tasks are counted, never named, and their trials are
refused. Socket commands are never part of a reply. Nothing is written.
"""

from __future__ import annotations

from dataclasses import dataclass
from http import HTTPStatus
from pathlib import Path
from typing import Any

from triana_evals import runner, store
from triana_evals.dashboard import SetSource
from triana_evals.formats import (
    ErrorRow,
    JudgeLine,
    RunManifest,
    Task,
    TrialRow,
    parse_model,
    read_json_object,
    to_data,
)
from triana_evals.metrics import RunData

RUN_PARAMS = ("suite", "run")
TRIAL_PARAMS = ("suite", "run", "task", "trial")
HELD_COUNT = {"pass": "passed", "fail": "failed", "no_verdict": "no_verdict"}


class DrillError(Exception):
    """A refused request: the HTTP status and the one-line `error` text of the reply."""

    def __init__(self, status: HTTPStatus, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.message = message


@dataclass(frozen=True)
class Found:
    """A run of a suite, read from disk, with the suite's current tasks."""

    source: SetSource
    directory: Path
    run: RunData
    tasks: dict[str, Task]
    trials: dict[tuple[str, int], TrialRow]
    errors: dict[tuple[str, int], ErrorRow]

    @property
    def manifest(self) -> RunManifest:
        return self.run.manifest

    def held_out(self, task_id: str) -> bool:
        """By the task's current split; a task whose file is gone cannot be known as held-out."""
        task = self.tasks.get(task_id)
        return task is not None and task.split == "held_out"


# ------------------------------------------------------------ parameters


def params(pairs: list[tuple[str, str]], names: tuple[str, ...]) -> dict[str, str]:
    """Each named parameter exactly once; a missing or repeated one is 400."""
    found: dict[str, list[str]] = {}
    for key, value in pairs:
        found.setdefault(key, []).append(value)
    for name in names:
        count = len(found.get(name, []))
        if count != 1:
            raise DrillError(
                HTTPStatus.BAD_REQUEST,
                f"missing parameter {name}"
                if count == 0
                else f"parameter {name} given {count} times",
            )
    return {name: found[name][0] for name in names}


def trial_number(text: str) -> int:
    if not text.isascii() or not text.isdigit():
        raise DrillError(HTTPStatus.BAD_REQUEST, "trial must be a whole number >= 0")
    return int(text)


# ------------------------------------------------------------ finding names on disk


def not_found(what: str) -> DrillError:
    return DrillError(HTTPStatus.NOT_FOUND, f"no such {what}")


def find(sources: list[SetSource], suite: str, run_id: str) -> Found:
    matches = [source for source in sources if source.name == suite]
    if not matches:
        raise not_found("suite")
    source = matches[0]
    root = source.directory / "runs"
    folders = {path.name: path for path in root.iterdir() if path.is_dir()} if root.is_dir() else {}
    directory = folders.get(run_id)
    if directory is None or not (directory / runner.MANIFEST).is_file():
        raise not_found("eval run")
    path = directory / runner.MANIFEST
    manifest = parse_model(RunManifest, read_json_object(path), str(path))
    run = RunData(
        manifest=manifest,
        trials=runner.read_trial_rows(directory),
        errors=runner.read_error_rows(directory),
    )
    return Found(
        source=source,
        directory=directory,
        run=run,
        tasks={task.id: task for task in store.load_tasks(source.directory)},
        trials={(row.task_id, row.trial): row for row in run.trials},
        errors={(row.task_id, row.trial): row for row in run.errors},
    )


# ------------------------------------------------------------ GET /api/run


def run_reply(sources: list[SetSource], pairs: list[tuple[str, str]]) -> dict[str, Any]:
    given = params(pairs, RUN_PARAMS)
    found = find(sources, given["suite"], given["run"])
    manifest = found.manifest
    shown: list[dict[str, Any]] = []
    held = {"tasks": 0, "trials": 0, "passed": 0, "failed": 0, "no_verdict": 0}
    for task_id in manifest.task_ids:
        trials = [trial_summary(found, task_id, n) for n in range(manifest.k)]
        if found.held_out(task_id):
            held["tasks"] += 1
            held["trials"] += manifest.k
            for entry in trials:
                held[HELD_COUNT[entry["grade"]]] += 1
            continue
        task = found.tasks.get(task_id)
        shown.append(
            {
                "task_id": task_id,
                "split": None if task is None else task.split,
                "tags": [] if task is None else list(task.tags),
                "trials": trials,
            }
        )
    judge = manifest.sockets.judge
    return {
        "suite": found.source.name,
        "run_id": manifest.run_id,
        "status": manifest.status,
        "agent_label": manifest.agent_label,
        "note": manifest.note,
        "k": manifest.k,
        "set_version": manifest.set_version,
        "git_commit": manifest.git_commit,
        "started_at": manifest.started_at,
        "ended_at": manifest.ended_at,
        "rejudged_from": manifest.rejudged_from,
        "judge": None
        if judge is None
        else {
            "identity": judge.identity,
            "lock": None if judge.lock is None else to_data(judge.lock),
        },
        "tasks": shown,
        "held_out": held,
    }


def trial_summary(found: Found, task_id: str, trial: int) -> dict[str, Any]:
    """SPEC section 17.3: a graded trial from its trial row, else no verdict."""
    row = found.trials.get((task_id, trial))
    if row is None:
        error = found.errors.get((task_id, trial))
        return {
            "trial": trial,
            "grade": "no_verdict",
            "failed_checks": [],
            "cost_usd": None,
            "latency_ms": None,
            "turns": None,
            "error_reason": None if error is None else error.reason,
        }
    return {
        "trial": trial,
        "grade": row.grade,
        "failed_checks": [check.id for check in row.checks if check.result == "fail"],
        "cost_usd": row.cost_usd,
        "latency_ms": row.latency_ms,
        "turns": row.turns,
        "error_reason": None,
    }


# ------------------------------------------------------------ GET /api/trial


def trial_reply(sources: list[SetSource], pairs: list[tuple[str, str]]) -> dict[str, Any]:
    given = params(pairs, TRIAL_PARAMS)
    trial = trial_number(given["trial"])
    found = find(sources, given["suite"], given["run"])
    manifest = found.manifest
    matches = [task_id for task_id in manifest.task_ids if task_id == given["task"]]
    if not matches:
        raise not_found("task in this eval run")
    task_id = matches[0]
    if trial >= manifest.k:
        raise not_found("trial in this eval run")
    if found.held_out(task_id):
        raise DrillError(HTTPStatus.FORBIDDEN, "held-out task")
    summary = trial_summary(found, task_id, trial)
    task = found.tasks.get(task_id)
    kinds = {} if task is None else {check.id: check.kind for check in task.checks}
    lines = judge_lines(found.directory)
    row = found.trials.get((task_id, trial))
    error = None if row is not None else found.errors.get((task_id, trial))
    transcript = found.directory / runner.TRANSCRIPTS / f"{task_id}__{trial}.json"
    checks = []
    for result in [] if row is None else row.checks:
        line = lines.get((task_id, trial, result.id))
        checks.append(
            {
                "id": result.id,
                "kind": kinds.get(result.id),
                "result": result.result,
                "reason": result.reason,
                "judge": None
                if line is None
                else {"question": line.question, "scope": line.scope, "raw": line.raw},
            }
        )
    return {
        "suite": found.source.name,
        "run_id": manifest.run_id,
        "task_id": task_id,
        "trial": trial,
        "grade": summary["grade"],
        "cost_usd": summary["cost_usd"],
        "latency_ms": summary["latency_ms"],
        "turns": summary["turns"],
        "task": None
        if task is None
        else read_json_object(store.task_path(found.source.directory, task_id)),
        "transcript": read_json_object(transcript) if transcript.is_file() else None,
        "checks": checks,
        "error": None if error is None else {"reason": error.reason, "detail": error.detail},
    }


def judge_lines(directory: Path) -> dict[tuple[str, int, str], JudgeLine]:
    """The run's judge record by (task, trial, check); a later line for the same check wins."""
    lines = [
        parse_model(JudgeLine, data, where)
        for data, where in store.read_jsonl(directory / runner.JUDGE_RECORD)
    ]
    return {(line.task_id, line.trial, line.check_id): line for line in lines}
