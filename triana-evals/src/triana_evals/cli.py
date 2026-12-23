"""Command line (SPEC section 6). Exit 0 on success, 2 on bad input, 1 on any other failure."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from triana_evals import store
from triana_evals.formats import ChangelogLine, InputError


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
