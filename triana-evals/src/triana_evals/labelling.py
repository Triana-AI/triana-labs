"""Blind labelling (SPEC section 12): a sheet of judge check results without their verdicts, and
the labels a filled sheet gives back."""

from __future__ import annotations

import random
from dataclasses import dataclass
from pathlib import Path

from triana_evals import runner, store
from triana_evals.checks import Evidence
from triana_evals.formats import (
    SCHEMA,
    InputError,
    JudgeCheck,
    Label,
    LabelSheet,
    SheetItem,
    file_json,
    parse_model,
    read_json_object,
    to_data,
)


@dataclass(frozen=True)
class Candidate:
    task_id: str
    trial: int
    check: JudgeCheck
    verdict: str


def write_sheet(set_dir: Path, run_id: str, out: Path, n: int, seed: int) -> LabelSheet:
    """Choose up to `n` unlabelled judge results of the run and write them to `out`, blind.

    Fails and passes are shuffled apart with one generator seeded by `seed`; up to `n // 2` fails
    are taken, passes fill the rest, and fails fill again when passes run short. The chosen items
    are shuffled once more so their order does not follow the verdict."""
    if n < 1:
        raise InputError(f"--n must be at least 1, got {n}")
    if out.exists():
        raise InputError(f"{out}: already exists; choose a new --out file")
    run = runner.load_run(set_dir, run_id)
    tasks = store.load_tasks(set_dir)
    current = store.set_version(tasks)
    if current != run.manifest.set_version:
        raise InputError(
            f"set version is {current}, but run {run_id!r} used {run.manifest.set_version}; "
            "the questions are read from the current task files"
        )
    labelled = {
        (store.canonical_target(label.target), label.check_id)
        for label in store.load_labels(set_dir)
    }
    by_id = {task.id: task for task in tasks}
    candidates = []
    for row in sorted(run.trials, key=lambda r: (r.task_id, r.trial)):
        judges = {c.id: c for c in by_id[row.task_id].checks if isinstance(c, JudgeCheck)}
        for result in row.checks:
            target = f"{run_id}/{row.task_id}/{row.trial}"
            if result.id in judges and (target, result.id) not in labelled:
                candidates.append(
                    Candidate(row.task_id, row.trial, judges[result.id], result.result)
                )
    generator = random.Random(seed)
    fails = [c for c in candidates if c.verdict == "fail"]
    passes = [c for c in candidates if c.verdict == "pass"]
    generator.shuffle(fails)
    generator.shuffle(passes)
    take_passes = min(len(passes), n - min(len(fails), n // 2))
    take_fails = min(len(fails), n - take_passes)
    chosen = fails[:take_fails] + passes[:take_passes]
    generator.shuffle(chosen)
    sheet = LabelSheet(
        schema=SCHEMA,
        run_id=run_id,
        seed=seed,
        items=[sheet_item(set_dir, run_id, candidate) for candidate in chosen],
    )
    store.write_atomic(out, file_json(to_data(sheet)))
    return sheet


def sheet_item(set_dir: Path, run_id: str, candidate: Candidate) -> SheetItem:
    """The item with the text the judge was given for the check's scope, from the transcript."""
    transcript = runner.read_transcript(set_dir, run_id, candidate.task_id, candidate.trial)
    evidence = Evidence(conversation=transcript.messages, end_state=transcript.end_state)
    return SheetItem(
        target=f"{run_id}/{candidate.task_id}/{candidate.trial}",
        check_id=candidate.check.id,
        question=candidate.check.question,
        scope=candidate.check.scope,
        text=evidence.text(candidate.check.scope),
        grade=None,
    )


def sheet_labels(set_dir: Path, path: Path, who: str) -> tuple[list[Label], int]:
    """The labels of a filled sheet and the number of items skipped for a null grade. Every item
    is checked before anything is returned, so a bad sheet writes nothing."""
    sheet = parse_model(LabelSheet, read_json_object(path), str(path))
    tasks = store.load_tasks(set_dir)
    labels = [
        store.new_label(tasks, item.target, item.check_id, item.grade, who)
        for item in sheet.items
        if item.grade is not None
    ]
    return labels, len(sheet.items) - len(labels)
