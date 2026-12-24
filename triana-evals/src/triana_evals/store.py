"""The eval set on disk: tasks, set version and changelog (SPEC sections 3 and 4)."""

from __future__ import annotations

import hashlib
import json
import math
import os
import random
import re
import tempfile
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Literal

from pydantic import ValidationError

from triana_evals.formats import (
    SCHEMA,
    BaselineFile,
    ChangelogAction,
    ChangelogLine,
    Check,
    Grade,
    InputError,
    Label,
    NoiseFloorEntry,
    NoiseFloorFile,
    Split,
    Task,
    Trace,
    compact_json,
    describe_validation_error,
    file_json,
    parse_model,
    read_json_object,
    to_data,
)

CHANGELOG = "CHANGELOG.jsonl"
NOISE_FLOOR = "noise_floor.json"
LABELS = "labels.jsonl"
BASELINE = "baseline.json"


def utc_now() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def tasks_dir(set_dir: Path) -> Path:
    return set_dir / "tasks"


def task_path(set_dir: Path, task_id: str) -> Path:
    return tasks_dir(set_dir) / f"{task_id}.json"


def read_task_file(path: Path) -> Task:
    return parse_model(Task, read_json_object(path), str(path))


def load_tasks(set_dir: Path) -> list[Task]:
    """Every task in the set, sorted by id. A missing set directory is an empty set."""
    directory = tasks_dir(set_dir)
    if not directory.is_dir():
        return []
    tasks = []
    for path in sorted(directory.glob("*.json")):
        task = read_task_file(path)
        if task.id != path.stem:
            raise InputError(f"{path}: file name does not match task id {task.id!r}")
        tasks.append(task)
    return sorted(tasks, key=lambda task: task.id)


def set_version(tasks: list[Task]) -> str:
    """SHA-256 prefix over the canonical JSON of the active tasks, sorted by id."""
    active = sorted((task for task in tasks if task.status == "active"), key=lambda t: t.id)
    text = "\n".join(compact_json(to_data(task)) for task in active)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def add_task(set_dir: Path, task: Task, reason: str) -> ChangelogLine:
    tasks = load_tasks(set_dir)
    if any(existing.id == task.id for existing in tasks):
        raise InputError(f"task {task.id!r} already exists")
    return _commit(set_dir, tasks, task, "add", reason)


def edit_task(set_dir: Path, task: Task, reason: str) -> ChangelogLine:
    tasks = load_tasks(set_dir)
    _find(tasks, task.id)
    return _commit(set_dir, tasks, task, "edit", reason)


def retire_task(set_dir: Path, task_id: str, reason: str) -> ChangelogLine:
    tasks = load_tasks(set_dir)
    task = _find(tasks, task_id)
    if task.status == "retired":
        raise InputError(f"task {task_id!r} is already retired")
    return _commit(set_dir, tasks, task.model_copy(update={"status": "retired"}), "retire", reason)


def change_splits(
    set_dir: Path,
    new_splits: Mapping[str, Split],
    action: Literal["split", "graduate"],
    reason: str,
) -> list[ChangelogLine]:
    """Give tasks a new split, in id order: one task file and one changelog line per task whose
    split really changes. Each line's versions chain on from the line before it."""
    _check_reason(reason)
    tasks = load_tasks(set_dir)
    lines = []
    for task_id in sorted(new_splits):
        task = _find(tasks, task_id)
        if task.split == new_splits[task_id]:
            continue
        changed = task.model_copy(update={"split": new_splits[task_id]})
        lines.append(_commit(set_dir, tasks, changed, action, reason))
        tasks = [changed if t.id == task_id else t for t in tasks]
    return lines


def held_out_assignment(tasks: list[Task], fraction: float, seed: int) -> dict[str, Split]:
    """`tasks split` (SPEC sections 6 and 10). Pure: reads only ids, tags, split and status.

    Active tasks not in `regression` are grouped by their sorted tags joined by a comma. In a
    group of n tasks, exactly floor(n * fraction + 0.5) become `held_out`, chosen by a shuffle of
    the sorted ids with one generator seeded by `seed`; groups are visited in sorted key order.
    """
    if not 0 <= fraction <= 1:
        raise InputError(f"--held-out must be from 0 to 1, got {fraction}")
    groups: dict[str, list[str]] = {}
    for task in tasks:
        if task.status == "active" and task.split != "regression":
            groups.setdefault(",".join(sorted(task.tags)), []).append(task.id)
    generator = random.Random(seed)
    result: dict[str, Split] = {}
    for key in sorted(groups):
        ids = sorted(groups[key])
        generator.shuffle(ids)
        held = math.floor(len(ids) * fraction + 0.5)
        for position, task_id in enumerate(ids):
            result[task_id] = "held_out" if position < held else "tune"
    return result


def _check_reason(reason: str) -> None:
    if not reason.strip():
        raise InputError("--reason must not be empty")


def _find(tasks: list[Task], task_id: str) -> Task:
    for task in tasks:
        if task.id == task_id:
            return task
    raise InputError(f"no task with id {task_id!r}")


def _commit(
    set_dir: Path,
    tasks: list[Task],
    new_task: Task,
    action: ChangelogAction,
    reason: str,
) -> ChangelogLine:
    """Validate the change fully, then write the task file and append the changelog line."""
    _check_reason(reason)
    after = [task for task in tasks if task.id != new_task.id] + [new_task]
    line = ChangelogLine(
        schema=SCHEMA,
        time=utc_now(),
        task_id=new_task.id,
        action=action,
        reason=reason,
        set_version_before=set_version(tasks),
        set_version_after=set_version(after),
    )
    tasks_dir(set_dir).mkdir(parents=True, exist_ok=True)
    write_atomic(task_path(set_dir, new_task.id), file_json(to_data(new_task)))
    with (set_dir / CHANGELOG).open("a", encoding="utf-8") as changelog:
        changelog.write(compact_json(to_data(line)) + "\n")
    return line


def write_atomic(path: Path, text: str) -> None:
    """Write via a temporary file in the same directory, then rename over the target."""
    fd, temp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.replace(temp_name, path)
    except BaseException:
        Path(temp_name).unlink(missing_ok=True)
        raise


TRACE_FILE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]*")


def check_trace_ids(traces: list[Trace]) -> None:
    """Every id must be usable as a file name and appear once; checked before anything is written."""
    seen: set[str] = set()
    for trace in traces:
        if not TRACE_FILE_ID.fullmatch(trace.id):
            raise InputError(
                f"trace id {trace.id!r} cannot be a file name: it must match "
                f"{TRACE_FILE_ID.pattern}"
            )
        if trace.id in seen:
            raise InputError(f"two conversations have the id {trace.id!r}")
        seen.add(trace.id)


def write_traces(out_dir: Path, traces: list[Trace]) -> None:
    """Write `<id>.json` per trace, creating the directory. An existing file is overwritten."""
    check_trace_ids(traces)
    if out_dir.exists() and not out_dir.is_dir():
        raise InputError(f"{out_dir}: is not a directory")
    out_dir.mkdir(parents=True, exist_ok=True)
    for trace in traces:
        write_atomic(out_dir / f"{trace.id}.json", file_json(to_data(trace)))


def load_traces(traces_dir: Path) -> list[Trace]:
    """Every `*.json` trace in the directory, sorted by id. Missing or empty is bad input."""
    if not traces_dir.is_dir():
        raise InputError(f"{traces_dir}: no such traces directory")
    paths = sorted(p for p in traces_dir.glob("*.json") if p.is_file())
    if not paths:
        raise InputError(f"{traces_dir}: holds no *.json trace files")
    traces = []
    for path in paths:
        trace = parse_model(Trace, read_json_object(path), str(path))
        if trace.id != path.stem:
            raise InputError(f"{path}: file name does not match trace id {trace.id!r}")
        traces.append(trace)
    return sorted(traces, key=lambda trace: trace.id)


def read_trace_file(path: Path) -> Trace:
    return parse_model(Trace, read_json_object(path), str(path))


def task_from_trace(
    trace: Trace,
    *,
    cut: int,
    task_id: str,
    checks: Any,
    context: dict[str, Any] | None,
    tags: list[str],
    split: str,
    allow_unscrubbed: bool,
) -> Task:
    """A replay task whose conversation is the trace's messages 0 to `cut` (SPEC section 12).
    `checks` (the parsed checks file) and `split` are checked by the task validation of
    `tasks add`, like every other field."""
    if not trace.scrubbed and not allow_unscrubbed:
        raise InputError(
            f"trace {trace.id!r} is not scrubbed; import it with scrubbing or pass "
            "--allow-unscrubbed"
        )
    if not 0 <= cut < len(trace.messages):
        raise InputError(
            f"--cut {cut} is out of range: trace {trace.id!r} has messages 0 to "
            f"{len(trace.messages) - 1}"
        )
    if trace.messages[cut].role != "user":
        raise InputError(
            f"--cut {cut} names a {trace.messages[cut].role} message; the cut must be a user "
            "message (see --list)"
        )
    if not isinstance(checks, list):
        raise InputError("--checks: expected a JSON list of checks")
    data = {
        "schema": SCHEMA,
        "id": task_id,
        "kind": "replay",
        "conversation": [to_data(message) for message in trace.messages[: cut + 1]],
        "context": context,
        "checks": checks,
        "tags": tags,
        "split": split,
        "source_trace": trace.id,
        "status": "active",
    }
    return parse_model(Task, data, f"task {task_id!r} from trace {trace.id!r}")


def load_noise_floor(set_dir: Path) -> NoiseFloorFile:
    """The stored noise floors; a missing file holds none."""
    path = set_dir / NOISE_FLOOR
    if not path.exists():
        return NoiseFloorFile(schema=SCHEMA, entries={})
    return parse_model(NoiseFloorFile, read_json_object(path), str(path))


def noise_floor_value(set_dir: Path, key: str) -> float | None:
    """The stored floor under `key`. An entry without `method` was computed the old way (the
    absolute mean) and is ignored."""
    entry = load_noise_floor(set_dir).entries.get(key)
    return None if entry is None or entry.method is None else entry.value


def save_noise_floor(set_dir: Path, key: str, entry: NoiseFloorEntry) -> bool:
    """Store the floor under its key, replacing only an entry with the same key. Returns whether
    it replaced."""
    floors = load_noise_floor(set_dir)
    replaced = key in floors.entries
    entries = {**floors.entries, key: entry}
    updated = NoiseFloorFile(schema=SCHEMA, entries=entries)
    set_dir.mkdir(parents=True, exist_ok=True)
    write_atomic(set_dir / NOISE_FLOOR, file_json(to_data(updated)))
    return replaced


def load_baseline(set_dir: Path) -> BaselineFile | None:
    """The baseline mark of SPEC section 15.2; a missing file is no mark."""
    path = set_dir / BASELINE
    if not path.exists():
        return None
    return parse_model(BaselineFile, read_json_object(path), str(path))


def save_baseline(set_dir: Path, run_id: str) -> BaselineFile:
    """Mark `run_id` as the baseline, replacing an earlier mark. The caller checks the run."""
    mark = BaselineFile(schema=SCHEMA, run_id=run_id, marked_at=utc_now())
    write_atomic(set_dir / BASELINE, file_json(to_data(mark)))
    return mark


def clear_baseline(set_dir: Path) -> None:
    """Delete the mark; no mark is not an error."""
    (set_dir / BASELINE).unlink(missing_ok=True)


def check_sha(check: Check) -> str:
    """The fingerprint of a check: SHA-256 prefix of its canonical JSON as stored in a task file."""
    return hashlib.sha256(compact_json(to_data(check)).encode("utf-8")).hexdigest()[:12]


def label_check_sha(tasks: list[Task], target: str, check_id: str) -> str | None:
    """The current fingerprint of the check a label is about (SPEC section 12): None for a trace
    target, or when no task file holds that task id with that check id."""
    if target.startswith("trace:"):
        return None
    task_id = target.split("/")[1]
    for task in tasks:
        if task.id == task_id:
            for check in task.checks:
                if check.id == check_id:
                    return check_sha(check)
    return None


def canonical_target(target: str) -> str:
    """A trial target with its trial number written plainly, so `r/t/01` names trial 1."""
    if target.startswith("trace:"):
        return target
    run_id, task_id, trial = target.split("/")
    return f"{run_id}/{task_id}/{int(trial)}"


def new_label(tasks: list[Task], target: str, check_id: str, grade: Grade, who: str) -> Label:
    """A label checked for shape only (not that the run, trial or trace exists), carrying the
    current fingerprint of its check."""
    for name, value in (("check id", check_id), ("--who", who)):
        if not value.strip():
            raise InputError(f"{name} must not be empty")
    try:
        label = Label(
            schema=SCHEMA, target=target, check_id=check_id, grade=grade, who=who, time=utc_now()
        )
    except ValidationError as exc:
        raise InputError(
            f"target must be <run_id>/<task_id>/<trial> or trace:<trace_id>, got "
            f"{target!r}: {describe_validation_error(exc)}"
        ) from exc
    return label.model_copy(update={"check_sha": label_check_sha(tasks, target, check_id)})


def append_labels(set_dir: Path, labels: list[Label]) -> None:
    """Append lines to `labels.jsonl` (append-only), creating the set directory if needed."""
    set_dir.mkdir(parents=True, exist_ok=True)
    with (set_dir / LABELS).open("a", encoding="utf-8") as handle:
        handle.writelines(compact_json(to_data(label)) + "\n" for label in labels)


def load_labels(set_dir: Path) -> list[Label]:
    """Every label in file order; a missing file holds none."""
    return [parse_model(Label, data, where) for data, where in read_jsonl(set_dir / LABELS)]


def read_jsonl(path: Path) -> list[tuple[dict[str, Any], str]]:
    """The objects of a .jsonl file with `<path>:<line>` for messages. Blank lines are skipped."""
    if not path.exists():
        return []
    lines = path.read_text(encoding="utf-8").splitlines()
    return [(data, where) for _, data, where in parse_jsonl_lines(lines, path)]


def parse_jsonl_lines(lines: list[str], path: Path) -> list[tuple[int, dict[str, Any], str]]:
    """Each non-blank line parsed as one JSON object: (line number from 1, object, location)."""
    rows = []
    for number, line in enumerate(lines, start=1):
        if not line:
            continue
        where = f"{path}:{number}"
        try:
            data = json.loads(line)
        except ValueError as exc:
            raise InputError(f"{where}: malformed JSON line: {exc}") from exc
        if not isinstance(data, dict):
            raise InputError(f"{where}: expected a JSON object")
        rows.append((number, data, where))
    return rows
