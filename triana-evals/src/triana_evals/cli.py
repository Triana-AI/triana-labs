"""Command line (SPEC section 6). Exit 0 on success, 2 on bad input, 1 on any other failure."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from triana_evals import runner, store
from triana_evals.formats import ChangelogLine, InputError
from triana_evals.sockets import Socket


@dataclass
class Output:
    data: dict[str, Any]
    text: str


Handler = Callable[[argparse.Namespace], Output]


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    handler: Handler = args.handler
    try:
        output = handler(args)
    except InputError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    print(json.dumps(output.data, sort_keys=True) if args.json else output.text)
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="triana-evals")
    commands = parser.add_subparsers(dest="command", required=True)
    add_tasks_commands(commands)
    add_run_command(commands)
    return parser


def set_options() -> argparse.ArgumentParser:
    """Options of every set command, so they may appear anywhere after the command words."""
    options = argparse.ArgumentParser(add_help=False)
    options.add_argument("--json", action="store_true", help="print one JSON object")
    options.add_argument("--set", type=Path, required=True, help="eval set directory")
    return options


def add_tasks_commands(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    tasks = commands.add_parser("tasks", help="manage the task set")
    actions = tasks.add_subparsers(dest="tasks_command", required=True)
    options = [set_options()]

    add = actions.add_parser("add", parents=options, help="add a new task")
    add.add_argument("file", type=Path)
    add.add_argument("--reason", required=True)
    add.set_defaults(handler=run_tasks_add)

    edit = actions.add_parser("edit", parents=options, help="replace an existing task")
    edit.add_argument("file", type=Path)
    edit.add_argument("--reason", required=True)
    edit.set_defaults(handler=run_tasks_edit)

    retire = actions.add_parser("retire", parents=options, help="retire a task")
    retire.add_argument("task_id")
    retire.add_argument("--reason", required=True)
    retire.set_defaults(handler=run_tasks_retire)

    listing = actions.add_parser("list", parents=options, help="list tasks and the set version")
    listing.add_argument("--split", choices=["tune", "held_out", "regression"])
    listing.add_argument("--tag")
    listing.add_argument("--all", action="store_true", help="include retired tasks")
    listing.set_defaults(handler=run_tasks_list)


def change_output(line: ChangelogLine, verb: str) -> Output:
    text = (
        f"{verb} {line.task_id}: set version {line.set_version_before} -> {line.set_version_after}"
    )
    return Output(data={"change": line.model_dump(mode="json")}, text=text)


def run_tasks_add(args: argparse.Namespace) -> Output:
    line = store.add_task(args.set, store.read_task_file(args.file), args.reason)
    return change_output(line, "added")


def run_tasks_edit(args: argparse.Namespace) -> Output:
    line = store.edit_task(args.set, store.read_task_file(args.file), args.reason)
    return change_output(line, "edited")


def run_tasks_retire(args: argparse.Namespace) -> Output:
    line = store.retire_task(args.set, args.task_id, args.reason)
    return change_output(line, "retired")


def run_tasks_list(args: argparse.Namespace) -> Output:
    tasks = store.load_tasks(args.set)
    version = store.set_version(tasks)
    shown = [
        task
        for task in tasks
        if (args.all or task.status == "active")
        and (args.split is None or task.split == args.split)
        and (args.tag is None or args.tag in task.tags)
    ]
    entries = [
        {"id": t.id, "kind": t.kind, "split": t.split, "status": t.status, "tags": t.tags}
        for t in shown
    ]
    lines = [f"set version {version}, {len(shown)} task(s) shown"]
    lines += [
        f"{t.id}  {t.kind}  {t.split}  {t.status}  tags: {','.join(t.tags) or '-'}" for t in shown
    ]
    return Output(data={"set_version": version, "tasks": entries}, text="\n".join(lines))


def add_run_command(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    run = commands.add_parser("run", parents=[set_options()], help="run the task set")
    run.add_argument("--agent", required=True, help="agent socket command")
    run.add_argument("--judge", help="judge socket command")
    run.add_argument("--k", type=int, help="trials per task")
    run.add_argument("--label", help="agent label")
    run.add_argument("--note")
    run.add_argument("--run-id")
    run.add_argument("--split", choices=["tune", "held_out", "regression"])
    run.add_argument("--timeout", type=float, default=120.0, help="seconds per socket call")
    run.add_argument("--retries", type=int, default=0, help="retries per failed socket call")
    run.add_argument("--resume", metavar="RUN_ID", help="continue an existing run")
    run.set_defaults(handler=run_run)


def run_run(args: argparse.Namespace) -> Output:
    if args.timeout <= 0:
        raise InputError("--timeout must be greater than 0")
    if args.retries < 0:
        raise InputError("--retries must not be negative")
    sockets = runner.RunSockets(
        agent=Socket(args.agent, args.timeout, args.retries),
        judge=None if args.judge is None else Socket(args.judge, args.timeout, args.retries),
    )
    if args.resume is not None:
        summary = runner.resume_run(args.set, args.resume, sockets)
    else:
        if args.k is None:
            raise InputError("--k is required")
        if args.label is None:
            raise InputError("--label is required")
        summary = runner.start_run(
            args.set,
            run_id=args.run_id,
            label=args.label,
            k=args.k,
            note=args.note,
            split=args.split,
            sockets=sockets,
        )
    data = {
        "run_id": summary.run_id,
        "graded": summary.graded,
        "passed": summary.passed,
        "failed": summary.failed,
        "errors": summary.errors,
    }
    text = (
        f"run {summary.run_id}: {summary.graded} graded "
        f"({summary.passed} passed, {summary.failed} failed), {summary.errors} error(s)"
    )
    return Output(data=data, text=text)
