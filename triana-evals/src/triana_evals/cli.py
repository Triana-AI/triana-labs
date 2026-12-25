"""Command line (SPEC section 6). Exit 0 on success, 2 on bad input, 1 on any other failure."""

from __future__ import annotations

import argparse
import json
import math
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Final, get_args

from pydantic import TypeAdapter, ValidationError

from triana_evals import app, dashboard, labelling, metrics, reports, runner, scrub, store
from triana_evals.adapters import chat_jsonl, tau2
from triana_evals.checks import DEFAULT_CHECK_TIMEOUT, Evidence, PatternMatcher, evaluate
from triana_evals.formats import (
    NOISE_FLOOR_METHOD,
    SCHEMA,
    ChangelogLine,
    Check,
    Grade,
    GradedFile,
    InputError,
    NoiseFloorEntry,
    StoredLock,
    Task,
    Trace,
    describe_validation_error,
    file_json,
    parse_model,
    read_json,
    read_json_object,
    to_data,
)
from triana_evals.metrics import RunData
from triana_evals.sockets import Socket, read_judge_lock, socket_ref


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
    add_metrics_commands(commands)
    add_trace_commands(commands)
    add_review_commands(commands)
    add_rejudge_command(commands)
    add_dashboard_command(commands)
    add_baseline_command(commands)
    add_app_command(commands)
    return parser


def json_option() -> argparse.ArgumentParser:
    options = argparse.ArgumentParser(add_help=False)
    options.add_argument("--json", action="store_true", help="print one JSON object")
    return options


def set_options() -> argparse.ArgumentParser:
    """Options of every set command, so they may appear anywhere after the command words."""
    options = argparse.ArgumentParser(add_help=False, parents=[json_option()])
    options.add_argument("--set", type=Path, required=True, help="evaluation suite directory")
    return options


def judge_lock_option() -> argparse.ArgumentParser:
    options = argparse.ArgumentParser(add_help=False)
    options.add_argument(
        "--judge-lock",
        type=Path,
        metavar="FILE",
        help="model judge lock file: provider, model, model version, prompt file and settings",
    )
    return options


def judge_lock(args: argparse.Namespace) -> StoredLock | None:
    """The stored lock of `--judge-lock`, validated before anything is written."""
    if args.judge_lock is None:
        return None
    if args.judge is None:
        raise InputError("--judge-lock needs --judge")
    return read_judge_lock(args.judge_lock)


def positive_seconds(text: str) -> float:
    """A `--check-timeout` value: a finite decimal number of seconds above 0."""
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"expected a number of seconds, got {text!r}") from None
    if not math.isfinite(value) or value <= 0:
        raise argparse.ArgumentTypeError(f"must be a number above 0, got {text!r}")
    return value


def check_timeout_option() -> argparse.ArgumentParser:
    options = argparse.ArgumentParser(add_help=False)
    options.add_argument(
        "--check-timeout",
        type=positive_seconds,
        default=DEFAULT_CHECK_TIMEOUT,
        metavar="SECONDS",
        help="time limit of each pattern grader; past it the trial has no verdict (default 5)",
    )
    return options


def check_socket_options(args: argparse.Namespace) -> None:
    if args.timeout <= 0:
        raise InputError("--timeout must be greater than 0")
    if args.retries < 0:
        raise InputError("--retries must not be negative")


def add_tasks_commands(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    tasks = commands.add_parser("tasks", help="manage the tasks of an evaluation suite")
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

    listing = actions.add_parser("list", parents=options, help="list tasks and the suite version")
    listing.add_argument("--split", choices=["tune", "held_out", "regression"])
    listing.add_argument("--tag")
    listing.add_argument("--all", action="store_true", help="include retired tasks")
    listing.set_defaults(handler=run_tasks_list)

    split = actions.add_parser(
        "split",
        parents=options,
        help="put tasks in the everyday part or the held-out part at random",
    )
    split.add_argument("--held-out", type=float, required=True, metavar="FRACTION")
    split.add_argument("--seed", type=int, required=True)
    split.add_argument("--reason", required=True)
    split.set_defaults(handler=run_tasks_split)

    health = actions.add_parser("health", parents=options, help="flag tasks from saved eval runs")
    health.add_argument(
        "--label",
        action="append",
        metavar="LABEL",
        help="count only eval runs with this agent label; may be repeated",
    )
    health.add_argument(
        "--include-held-out",
        action="store_true",
        help="list held-out tasks too (by default their flags are only counted)",
    )
    health.set_defaults(handler=run_tasks_health)

    graduate = actions.add_parser(
        "graduate",
        parents=options,
        help="move everyday tasks that always pass to the regression eval",
    )
    graduate.add_argument("--reason", required=True)
    graduate.set_defaults(handler=run_tasks_graduate)

    from_trace = actions.add_parser(
        "from-trace", parents=[json_option()], help="list a trace, or add a replay task from it"
    )
    from_trace.add_argument("trace_file", type=Path)
    from_trace.add_argument("--set", type=Path, help="evaluation suite directory (to add a task)")
    from_trace.add_argument("--list", action="store_true", help="print the trace's messages")
    from_trace.add_argument("--cut", type=int, help="index of the last message, a user message")
    from_trace.add_argument("--id", dest="task_id", help="id of the new task")
    from_trace.add_argument("--checks", type=Path, help="JSON file: a list of graders")
    from_trace.add_argument("--reason")
    from_trace.add_argument("--tags", default="", help="comma-separated tags")
    from_trace.add_argument(
        "--split", default="tune", help="part of the suite: tune (everyday), held_out or regression"
    )
    from_trace.add_argument("--context", type=Path, help="JSON file: the task's context object")
    from_trace.add_argument("--allow-unscrubbed", action="store_true")
    from_trace.set_defaults(handler=run_tasks_from_trace)


def change_output(line: ChangelogLine, verb: str) -> Output:
    text = (
        f"{verb} {line.task_id}: set version {line.set_version_before} -> {line.set_version_after}"
    )
    return Output(data={"change": line.model_dump(mode="json")}, text=text)


def warn_placeholders(task: Task) -> None:
    """One `warning:` line on standard error when the conversation holds scrub placeholders."""
    counts = scrub.placeholder_counts(task.conversation or [])
    if counts:
        found = ", ".join(f"{mark} {count}" for mark, count in counts.items())
        print(
            f"warning: task {task.id} conversation holds scrub placeholders: {found}; "
            "the agent cannot see the original values",
            file=sys.stderr,
        )


def run_tasks_add(args: argparse.Namespace) -> Output:
    task = store.read_task_file(args.file)
    line = store.add_task(args.set, task, args.reason)
    warn_placeholders(task)
    return change_output(line, "added")


def run_tasks_edit(args: argparse.Namespace) -> Output:
    task = store.read_task_file(args.file)
    line = store.edit_task(args.set, task, args.reason)
    warn_placeholders(task)
    return change_output(line, "edited")


def run_tasks_from_trace(args: argparse.Namespace) -> Output:
    building = {"--cut": args.cut, "--id": args.task_id, "--checks": args.checks}
    if args.list:
        given = [flag for flag, value in building.items() if value is not None]
        if given:
            raise InputError(f"--list cannot be combined with {', '.join(given)}")
        return trace_listing(store.read_trace_file(args.trace_file))
    building["--reason"] = args.reason
    building["--set"] = args.set
    missing = [flag for flag, value in building.items() if value is None]
    if missing:
        raise InputError(f"tasks from-trace needs --list, or else {', '.join(missing)}")
    task = store.task_from_trace(
        store.read_trace_file(args.trace_file),
        cut=args.cut,
        task_id=args.task_id,
        checks=read_json(args.checks),
        context=None if args.context is None else read_json_object(args.context),
        tags=[tag.strip() for tag in args.tags.split(",") if tag.strip()],
        split=args.split,
        allow_unscrubbed=args.allow_unscrubbed,
    )
    line = store.add_task(args.set, task, args.reason)
    warn_placeholders(task)
    return change_output(line, "added")


PREVIEW_CHARS: Final = 80


def trace_listing(trace: Trace) -> Output:
    messages = [
        {
            "index": index,
            "role": message.role,
            "tool_calls": [call.name for call in message.tool_calls],
            "preview": message.text[:PREVIEW_CHARS],
        }
        for index, message in enumerate(trace.messages)
    ]
    lines = [
        f"{index}  {message.role}  tool calls: "
        f"{', '.join(call.name for call in message.tool_calls) or '-'}  "
        f"{message.text[:PREVIEW_CHARS].replace(chr(10), ' ')}"
        for index, message in enumerate(trace.messages)
    ]
    data = {"trace_id": trace.id, "scrubbed": trace.scrubbed, "messages": messages}
    return Output(data=data, text="\n".join(lines))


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


def changes_output(lines: list[ChangelogLine], verb: str, before: str, after: str) -> Output:
    data = {
        "changes": [to_data(line) for line in lines],
        "set_version_before": before,
        "set_version_after": after,
    }
    text = [f"{verb} {len(lines)} task(s): set version {before} -> {after}"]
    text += [
        f"  {line.task_id}: {line.set_version_before} -> {line.set_version_after}" for line in lines
    ]
    return Output(data=data, text="\n".join(text))


def run_tasks_split(args: argparse.Namespace) -> Output:
    """Never reads runs or scores: the assignment depends on ids, tags, the fraction and seed."""
    tasks = store.load_tasks(args.set)
    before = store.set_version(tasks)
    assignment = store.held_out_assignment(tasks, args.held_out, args.seed)
    lines = store.change_splits(args.set, assignment, "split", args.reason)
    after = store.set_version(store.load_tasks(args.set))
    output = changes_output(lines, "split changed", before, after)
    held = sorted(task_id for task_id, name in assignment.items() if name == "held_out")
    output.data["held_out"] = held
    output.data["tune"] = sorted(set(assignment) - set(held))
    output.text += f"\n{len(held)} held_out, {len(assignment) - len(held)} tune"
    return output


def run_tasks_health(args: argparse.Namespace) -> Output:
    """Held-out tasks are counted in `withheld` by flag and not listed, unless
    `--include-held-out` is given (SPEC section 20.2)."""
    labels: list[str] | None = args.label
    if labels is not None and any(not label for label in labels):
        raise InputError("--label must not be empty")
    report = reports.health_report(args.set, None if labels is None else set(labels))
    rows: list[dict[str, Any]] = report["tasks"]
    held = [] if args.include_held_out else [row for row in rows if row["split"] == "held_out"]
    withheld = {
        flag: sum(1 for row in held if flag in row["flags"]) for flag in metrics.HEALTH_FLAGS
    }
    report["tasks"] = [row for row in rows if row not in held]
    report["withheld"] = withheld
    counted = ", ".join(report["runs_counted"]) or "-"
    lines = [
        f"set version {report['set_version']}: counted {report['runs']} eval run(s): {counted}",
        "  older versions, incomplete eval runs and re-judged copies are not counted"
        + (f"; only agent label(s) {', '.join(labels)}" if labels is not None else ""),
    ]
    lines += [
        f"{row['id']}  {row['split']}  {row['passed']} of {row['graded']} graded trials passed  "
        f"flags: {', '.join(row['flags']) or '-'}"
        for row in report["tasks"]
    ]
    if held:
        counts = ", ".join(f"{flag} {count}" for flag, count in withheld.items())
        lines.append(
            f"withheld: {len(held)} held-out task(s), flags {counts} "
            "(use --include-held-out to list them)"
        )
    return Output(data=report, text="\n".join(lines))


def run_tasks_graduate(args: argparse.Namespace) -> Output:
    report = reports.health_report(args.set, None)
    moving = [
        row["id"]
        for row in report["tasks"]
        if row["split"] == "tune" and "always_pass" in row["flags"]
    ]
    before = report["set_version"]
    lines = store.change_splits(
        args.set, dict.fromkeys(moving, "regression"), "graduate", args.reason
    )
    after = store.set_version(store.load_tasks(args.set))
    output = changes_output(lines, "graduated", before, after)
    output.data["graduated"] = moving
    return output


def add_run_command(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    run = commands.add_parser(
        "run",
        parents=[set_options(), judge_lock_option(), check_timeout_option()],
        help="start an eval run: every task of the suite, k trials each",
    )
    run.add_argument("--agent", required=True, help="agent socket command")
    run.add_argument("--judge", help="model judge socket command")
    run.add_argument("--k", type=int, help="trials per task")
    run.add_argument("--label", help="agent label")
    run.add_argument("--note")
    run.add_argument("--run-id")
    run.add_argument("--split", choices=["tune", "held_out", "regression"])
    run.add_argument("--timeout", type=float, default=120.0, help="seconds per socket call")
    run.add_argument("--retries", type=int, default=0, help="retries per failed socket call")
    run.add_argument("--resume", metavar="RUN_ID", help="continue an existing eval run")
    run.add_argument(
        "--scrub-field",
        action="append",
        default=[],
        metavar="NAME",
        help="also replace the value of every key NAME in saved tool calls and end state",
    )
    run.add_argument(
        "--no-scrub",
        action="store_true",
        help="save replies, tool calls, end state, reasons and error details as they came "
        "(by default emails and phone numbers are scrubbed after grading)",
    )
    run.set_defaults(handler=run_run)


def saved_scrub(args: argparse.Namespace) -> runner.SavedScrub:
    """The scrub setting of `run` (SPEC section 20.1): on unless `--no-scrub` is given."""
    fields: list[str] = args.scrub_field
    if any(not name for name in fields):
        raise InputError("--scrub-field must not be empty")
    if args.no_scrub and fields:
        raise InputError("--scrub-field cannot be combined with --no-scrub")
    return runner.SavedScrub(enabled=not args.no_scrub, fields=tuple(fields))


def run_run(args: argparse.Namespace) -> Output:
    check_socket_options(args)
    saved = saved_scrub(args)
    with PatternMatcher(args.check_timeout) as matcher:
        sockets = runner.RunSockets(
            agent=Socket(args.agent, args.timeout, args.retries),
            judge=None if args.judge is None else Socket(args.judge, args.timeout, args.retries),
            judge_lock=judge_lock(args),
            matcher=matcher,
        )
        summary = start_or_resume(args, sockets, saved)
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


def start_or_resume(
    args: argparse.Namespace, sockets: runner.RunSockets, saved: runner.SavedScrub
) -> runner.Summary:
    if args.resume is not None:
        return runner.resume_run(args.set, args.resume, sockets, saved)
    if args.k is None:
        raise InputError("--k is required")
    if args.label is None:
        raise InputError("--label is required")
    return runner.start_run(
        args.set,
        run_id=args.run_id,
        label=args.label,
        k=args.k,
        note=args.note,
        split=args.split,
        sockets=sockets,
        saved=saved,
    )


def add_metrics_commands(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    show = commands.add_parser("metrics", parents=[set_options()], help="metrics of one eval run")
    show.add_argument("run_id")
    show.add_argument(
        "--include-held-out",
        action="store_true",
        help="list per-task rows of held-out tasks too (by default only their totals count)",
    )
    show.set_defaults(handler=run_metrics)

    diff = commands.add_parser("diff", parents=[set_options()], help="compare two eval runs")
    diff.add_argument("run_a")
    diff.add_argument("run_b")
    diff.add_argument(
        "--save-noise-floor",
        action="store_true",
        help="store the 95%% half-width of the paired difference as the noise floor",
    )
    diff.add_argument(
        "--allow-judge-mismatch",
        action="store_true",
        help="compare eval runs graded by different model judges anyway (never with --save-noise-floor)",
    )
    diff.add_argument(
        "--include-held-out",
        action="store_true",
        help="name held-out tasks in the flip lists (by default they are only counted)",
    )
    diff.set_defaults(handler=run_diff)


def run_metrics(args: argparse.Namespace) -> Output:
    run = runner.load_run(args.set, args.run_id)
    splits = reports.task_splits(args.set)
    withhold = set() if args.include_held_out else reports.held_out_ids(splits)
    report = metrics.run_report(run, splits, withhold)
    times = {"overall": metrics.time_totals(run.trials)}
    for name in metrics.SPLITS:
        times[name] = metrics.time_totals(
            [row for row in run.trials if splits.get(row.task_id) == name]
        )
    return Output(data=report, text=render_metrics(report, run.manifest.rejudged_from, times))


def run_diff(args: argparse.Namespace) -> Output:
    a = runner.load_run(args.set, args.run_a)
    b = runner.load_run(args.set, args.run_b)
    check_same_judge(a, b, allow_mismatch=args.allow_judge_mismatch, saving=args.save_noise_floor)
    splits = reports.task_splits(args.set)
    withhold = set() if args.include_held_out else reports.held_out_ids(splits)
    report = reports.diff(args.set, a, b, splits, withhold)
    if args.save_noise_floor:
        report["noise_floor_saved"] = save_noise_floor(args.set, a, b, report["paired"])
    return Output(data=report, text=render_diff(report))


def check_same_judge(a: RunData, b: RunData, *, allow_mismatch: bool, saving: bool) -> None:
    """Two judges do not measure the same thing: refuse unless allowed, and never store a noise
    floor across judges."""
    if metrics.same_judge(a.manifest, b.manifest):
        return
    id_a = metrics.judge_identity(a.manifest) or "none"
    id_b = metrics.judge_identity(b.manifest) or "none"
    judges = (
        f"run {a.manifest.run_id!r} has judge {id_a}, run {b.manifest.run_id!r} has judge {id_b}"
    )
    if saving:
        raise InputError(f"--save-noise-floor needs both runs graded by the same judge; {judges}")
    if not allow_mismatch:
        raise InputError(
            f"the two runs were graded by different judges ({judges}); grade one run's "
            "transcripts again with `rejudge` so both use the same judge, or pass "
            "--allow-judge-mismatch to compare anyway"
        )


def save_noise_floor(set_dir: Path, a: RunData, b: RunData, pair: dict[str, Any]) -> dict[str, Any]:
    """Validate that the two runs measure noise only, then store the floor."""
    if a.manifest.set_version != b.manifest.set_version:
        raise InputError("--save-noise-floor needs both runs on the same set version")
    if a.manifest.agent_label != b.manifest.agent_label:
        raise InputError("--save-noise-floor needs both runs to have the same agent_label")
    for run in (a, b):
        if run.manifest.status != "complete":
            raise InputError(
                f"--save-noise-floor needs complete runs; {run.manifest.run_id!r} is not"
            )
    value = metrics.noise_floor_value(pair)
    if value is None:
        raise InputError(
            f"--save-noise-floor needs at least 2 shared tasks for an interval; "
            f"the runs share {pair['m']}"
        )
    entry = NoiseFloorEntry(
        value=value,
        method=NOISE_FLOOR_METHOD,
        run_a=a.manifest.run_id,
        run_b=b.manifest.run_id,
        time=store.utc_now(),
    )
    replaced = store.save_noise_floor(set_dir, metrics.noise_floor_key(a.manifest), entry)
    return {"value": value, "replaced": replaced}


# ------------------------------------------------------------ import and grade-traces


ADAPTERS: dict[str, Callable[[Path], list[Trace]]] = {
    chat_jsonl.NAME: chat_jsonl.read_traces,
    tau2.NAME: tau2.read_traces,
}
CHECKS_ADAPTER: TypeAdapter[list[Check]] = TypeAdapter(list[Check])
JUDGE_TIMEOUT = 120.0


def add_trace_commands(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    options = [json_option()]
    imp = commands.add_parser("import", parents=options, help="turn an export into trace files")
    imp.add_argument("--adapter", required=True, choices=sorted(ADAPTERS))
    imp.add_argument("--in", dest="input", type=Path, required=True, help="export file or folder")
    imp.add_argument("--out", type=Path, required=True, help="traces directory")
    imp.add_argument(
        "--scrub-field",
        action="append",
        default=[],
        metavar="NAME",
        help="replace the value of every key NAME in tool calls and trace meta",
    )
    imp.set_defaults(handler=run_import)

    grade = commands.add_parser(
        "grade-traces",
        parents=[*options, judge_lock_option(), check_timeout_option()],
        help="apply graders to traces",
    )
    grade.add_argument("--traces", type=Path, required=True, help="traces directory")
    grade.add_argument("--checks", type=Path, required=True, help="JSON file: a list of graders")
    grade.add_argument("--judge", help="model judge socket command")
    grade.add_argument("--out", type=Path, help="also write the result to this file")
    grade.set_defaults(handler=run_grade_traces)


def run_import(args: argparse.Namespace) -> Output:
    """Read and scrub every trace first; write only when the whole input was valid."""
    fields: list[str] = args.scrub_field
    if any(not name for name in fields):
        raise InputError("--scrub-field must not be empty")
    traces = [scrub.scrub_trace(trace, fields) for trace in ADAPTERS[args.adapter](args.input)]
    if not traces:
        raise InputError(f"{args.input}: holds no conversations")
    store.write_traces(args.out, traces)
    ids = [trace.id for trace in traces]
    data = {"adapter": args.adapter, "out": str(args.out), "traces": len(ids), "ids": ids}
    text = f"imported {len(ids)} trace(s) with {args.adapter} into {args.out} (scrubbed)"
    return Output(data=data, text=text)


def read_checks_file(path: Path) -> list[Check]:
    """A non-empty list of checks with unique ids, every one of scope `conversation`."""
    data = read_json(path)
    if not isinstance(data, list):
        raise InputError(f"{path}: expected a JSON list of checks")
    try:
        checks = CHECKS_ADAPTER.validate_python(data)
    except ValidationError as exc:
        raise InputError(f"{path}: {describe_validation_error(exc)}") from exc
    if not checks:
        raise InputError(f"{path}: holds no checks")
    ids = [check.id for check in checks]
    duplicates = sorted({check_id for check_id in ids if ids.count(check_id) > 1})
    if duplicates:
        raise InputError(f"{path}: duplicate check ids: {', '.join(duplicates)}")
    reply = [check.id for check in checks if check.scope != "conversation"]
    if reply:
        raise InputError(
            f"{path}: traces have no new reply; checks with scope reply are rejected: "
            f"{', '.join(reply)}"
        )
    return checks


def run_grade_traces(args: argparse.Namespace) -> Output:
    lock = judge_lock(args)
    checks = read_checks_file(args.checks)
    traces = store.load_traces(args.traces)
    judge = None if args.judge is None else Socket(args.judge, JUDGE_TIMEOUT, 0)
    with PatternMatcher(args.check_timeout) as matcher:
        report, error_reasons = grade_traces(traces, checks, judge, matcher)
    report["judge"] = None if args.judge is None else to_data(socket_ref(args.judge, lock))
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        store.write_atomic(args.out, file_json(report))
    return Output(data=report, text=render_grade_traces(report, error_reasons))


def grade_traces(
    traces: list[Trace], checks: list[Check], judge: Socket | None, matcher: PatternMatcher
) -> tuple[dict[str, Any], dict[str, set[str]]]:
    """The grade-traces result, and for the text output the error reasons of each check."""
    rows: dict[str, dict[str, Any]] = {
        check.id: {"id": check.id, "graded": 0, "failed": 0, "errors": 0, "failed_traces": []}
        for check in checks
    }
    error_reasons: dict[str, set[str]] = {check.id: set() for check in checks}
    overall = {"graded": 0, "failed": 0}
    for trace in traces:
        evidence = Evidence(conversation=list(trace.messages), end_state=None)
        outcomes = [(check.id, evaluate(check, evidence, judge, matcher)) for check in checks]
        for check_id, outcome in outcomes:
            row = rows[check_id]
            if outcome.result == "error":
                row["errors"] += 1
                error_reasons[check_id].add(outcome.reason or "unknown")
                continue
            row["graded"] += 1
            if outcome.result == "fail":
                row["failed"] += 1
                row["failed_traces"].append(trace.id)
        results = {outcome.result for _, outcome in outcomes}
        if results & {"pass", "fail"}:
            overall["graded"] += 1
        if "fail" in results:
            overall["failed"] += 1
    report = {
        "schema": SCHEMA,
        "traces": len(traces),
        "checks": [rows[check.id] for check in checks],
        "overall": overall,
    }
    return report, error_reasons


# ------------------------------------------------------------ label, agree, show, triage


GRADES: Final[tuple[Grade, ...]] = get_args(Grade)


def add_review_commands(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    options = [set_options()]
    label = commands.add_parser("label", parents=options, help="append a human grade")
    label.add_argument("target", nargs="?", help="<run_id>/<task_id>/<trial> or trace:<trace_id>")
    label.add_argument("check_id", nargs="?")
    label.add_argument("grade", nargs="?", help="pass or fail")
    label.add_argument(
        "--from", dest="from_file", type=Path, metavar="FILE", help="a filled label-queue sheet"
    )
    label.add_argument("--who", required=True)
    label.set_defaults(handler=run_label)

    label_queue = commands.add_parser(
        "label-queue", parents=options, help="write a blind sheet of model judge results to grade"
    )
    label_queue.add_argument("run_id")
    label_queue.add_argument("--out", type=Path, required=True, help="the sheet file to write")
    label_queue.add_argument("--n", type=int, default=50, help="most items on the sheet")
    label_queue.add_argument("--seed", type=int, default=0)
    label_queue.set_defaults(handler=run_label_queue)

    agree = commands.add_parser("agree", parents=options, help="graders against human labels")
    agree.add_argument("--run", metavar="RUN_ID")
    agree.add_argument("--graded", type=Path, metavar="FILE", help="a grade-traces output file")
    agree.set_defaults(handler=run_agree)

    show = commands.add_parser("show", parents=options, help="failed trials with transcripts")
    show.add_argument("run_id")
    show.add_argument("--task", metavar="ID")
    show.add_argument("--include-held-out", action="store_true")
    show.set_defaults(handler=run_show)

    triage = commands.add_parser("triage", parents=options, help="bucket one failed trial")
    triage.add_argument("run_id")
    triage.add_argument("task_id")
    triage.add_argument("trial")
    triage.add_argument("bucket", help=", ".join(runner.BUCKETS))
    triage.set_defaults(handler=run_triage)


def parse_grade(text: str) -> Grade:
    for grade in GRADES:
        if grade == text:
            return grade
    raise InputError(f"grade must be pass or fail, got {text!r}")


def run_label(args: argparse.Namespace) -> Output:
    """Checks the target's shape only, not that the run, task, trial or trace exists."""
    positionals = (args.target, args.check_id, args.grade)
    if args.from_file is not None:
        if any(value is not None for value in positionals):
            raise InputError("label --from FILE takes no TARGET CHECK_ID GRADE")
        labels, skipped = labelling.sheet_labels(args.set, args.from_file, args.who)
        store.append_labels(args.set, labels)
        text = f"wrote {len(labels)} label(s); skipped {skipped} item(s) with no grade"
        return Output(data={"written": len(labels), "skipped": skipped}, text=text)
    if any(value is None for value in positionals):
        raise InputError("label needs TARGET CHECK_ID GRADE, or --from FILE")
    grade = parse_grade(args.grade)
    label = store.new_label(store.load_tasks(args.set), args.target, args.check_id, grade, args.who)
    store.append_labels(args.set, [label])
    text = f"labelled {label.target} check {label.check_id}: {label.grade} (by {label.who})"
    return Output(data={"label": to_data(label)}, text=text)


def run_label_queue(args: argparse.Namespace) -> Output:
    """Says how many items were written and nothing about their verdicts."""
    sheet = labelling.write_sheet(args.set, args.run_id, args.out, args.n, args.seed)
    count = len(sheet.items)
    text = f"wrote {count} item(s) of run {args.run_id} to {args.out}; fill in each grade"
    return Output(data={"run_id": args.run_id, "out": str(args.out), "items": count}, text=text)


def run_agree(args: argparse.Namespace) -> Output:
    if args.run is None and args.graded is None:
        raise InputError("agree needs --run RUN_ID or --graded FILE")
    results: dict[tuple[str, str], str] = {}
    labels = reports.label_rows(args.set)
    if args.run is not None:
        results.update(reports.run_results(runner.load_run(args.set, args.run)))
    if args.graded is not None:
        graded = parse_model(GradedFile, read_json_object(args.graded), str(args.graded))
        for check in graded.checks:
            failed = set(check.failed_traces)
            for target, check_id, _, _ in labels:
                if check_id == check.id and target.startswith("trace:"):
                    passed = target.removeprefix("trace:") not in failed
                    results[(target, check_id)] = "pass" if passed else "fail"
    report = metrics.agreement(labels, results)
    return Output(data=report, text=render_agree(report))


def run_show(args: argparse.Namespace) -> Output:
    """Failed trials with transcripts. Trials of tasks whose current file says `held_out` are
    counted and withheld unless `--include-held-out` is given; none of their text is printed."""
    run = runner.load_run(args.set, args.run_id)
    if args.task is not None and args.task not in metrics.run_task_ids(run):
        raise InputError(f"run {args.run_id!r} has no task {args.task!r}")
    splits = reports.task_splits(args.set)
    failed = sorted(
        (row for row in run.trials if row.grade == "fail" and args.task in (None, row.task_id)),
        key=lambda row: (row.task_id, row.trial),
    )
    withheld = [row for row in failed if splits.get(row.task_id) == "held_out"]
    shown = failed if args.include_held_out else [row for row in failed if row not in withheld]
    trials = []
    for row in shown:
        transcript = runner.read_transcript(args.set, args.run_id, row.task_id, row.trial)
        entry = to_data(row)
        entry["messages"] = [to_data(message) for message in transcript.messages]
        entry["end_state"] = transcript.end_state
        trials.append(entry)
    count = 0 if args.include_held_out else len(withheld)
    data = {"run_id": args.run_id, "trials": trials, "withheld": count}
    return Output(data=data, text=render_show(data))


def run_triage(args: argparse.Namespace) -> Output:
    trial = runner.parse_trial(args.trial)
    bucket = runner.parse_bucket(args.bucket)
    row = runner.set_triage(args.set, args.run_id, args.task_id, trial, bucket)
    target = f"{row.run_id}/{row.task_id}/{row.trial}"
    return Output(data={"triaged": to_data(row)}, text=f"triaged {target}: {bucket}")


# ------------------------------------------------------------ rejudge


def add_rejudge_command(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    rejudge = commands.add_parser(
        "rejudge",
        parents=[set_options(), judge_lock_option(), check_timeout_option()],
        help="grade a complete eval run's saved transcripts again with a new model judge, as a new eval run",
    )
    rejudge.add_argument("run_id", help="the complete eval run to grade again")
    rejudge.add_argument(
        "--run-id", dest="new_run_id", required=True, help="id of the new eval run"
    )
    rejudge.add_argument("--judge", required=True, help="model judge socket command")
    rejudge.add_argument(
        "--timeout", type=float, default=120.0, help="seconds per model judge call"
    )
    rejudge.add_argument(
        "--retries", type=int, default=0, help="retries per failed model judge call"
    )
    rejudge.set_defaults(handler=run_rejudge)


def warn_scrubbed_source(set_dir: Path, source: RunData) -> None:
    """One `warning:` line when the re-judged run was saved scrubbed and a saved reply holds a
    placeholder: the new judge saw the placeholder, not the original value (SPEC section 20.1)."""
    if not source.manifest.scrubbed:
        return
    count = runner.replies_with_placeholders(set_dir, source)
    if count:
        print(
            f"warning: run {source.manifest.run_id} was saved scrubbed and {count} saved "
            "reply(ies) hold scrub placeholders; the new judge saw the placeholders, not the "
            "original values",
            file=sys.stderr,
        )


def run_rejudge(args: argparse.Namespace) -> Output:
    check_socket_options(args)
    lock = judge_lock(args)
    judge = Socket(args.judge, args.timeout, args.retries)
    with PatternMatcher(args.check_timeout) as matcher:
        summary = runner.rejudge_run(args.set, args.run_id, args.new_run_id, judge, lock, matcher)
    warn_scrubbed_source(args.set, runner.load_run(args.set, args.run_id))
    data = {
        "run_id": summary.run_id,
        "rejudged_from": args.run_id,
        "graded": summary.graded,
        "passed": summary.passed,
        "failed": summary.failed,
        "errors": summary.errors,
    }
    text = (
        f"run {summary.run_id} (rejudged from {args.run_id}): {summary.graded} graded "
        f"({summary.passed} passed, {summary.failed} failed), {summary.errors} error(s)"
    )
    return Output(data=data, text=text)


# ------------------------------------------------------------ dashboard


def suite_options() -> argparse.ArgumentParser:
    """The suites of `dashboard` and `app`: a workspace file, `--set` values, or both."""
    options = argparse.ArgumentParser(add_help=False)
    options.add_argument(
        "--config",
        type=Path,
        metavar="FILE",
        help="workspace file naming the agents and their suites; --set suites come after it",
    )
    options.add_argument(
        "--set",
        dest="sets",
        action="append",
        metavar="[[AGENT/]NAME=]DIR",
        help="suite directory, optionally with an agent and a display name; may be repeated",
    )
    options.add_argument(
        "--title", help=f"page title (default: the file's title, else {dashboard.DEFAULT_TITLE!r})"
    )
    return options


def add_dashboard_command(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    page = commands.add_parser(
        "dashboard",
        parents=[json_option(), suite_options()],
        help="write the dashboard app with its data embedded, as one self-contained HTML file",
    )
    page.add_argument("--out", type=Path, required=True, help="the HTML file to write")
    page.add_argument("--force", action="store_true", help="replace an existing --out file")
    page.set_defaults(handler=run_dashboard)


def add_app_command(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    serve = commands.add_parser(
        "app",
        parents=[suite_options()],
        help="serve the dashboard app on 127.0.0.1 with live data from the suite directories",
    )
    serve.add_argument(
        "--port",
        type=int,
        default=app.DEFAULT_PORT,
        help=f"port to listen on; 0 lets the system choose (default {app.DEFAULT_PORT})",
    )
    serve.add_argument("--no-open", action="store_true", help="do not open a browser")
    serve.set_defaults(handler=run_app, json=False)


def add_baseline_command(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    mark = commands.add_parser(
        "baseline",
        parents=[set_options()],
        help="mark the eval run that later eval runs are compared against, or show the mark",
    )
    mark.add_argument("run_id", nargs="?", metavar="RUN_ID", help="a complete eval run to mark")
    mark.add_argument("--clear", action="store_true", help="remove the mark")
    mark.set_defaults(handler=run_baseline)


def run_baseline(args: argparse.Namespace) -> Output:
    if args.run_id is not None and args.clear:
        raise InputError("give RUN_ID or --clear, not both")
    if args.clear:
        store.clear_baseline(args.set)
        mark = None
    elif args.run_id is not None:
        run = runner.load_run(args.set, args.run_id)
        if run.manifest.status != "complete":
            raise InputError(
                f"eval run {args.run_id!r} is {run.manifest.status}; only a complete eval run "
                "can be the baseline"
            )
        mark = store.save_baseline(args.set, args.run_id)
    else:
        mark = store.load_baseline(args.set)
    data = {
        "schema": SCHEMA,
        "run_id": None if mark is None else mark.run_id,
        "marked_at": None if mark is None else mark.marked_at,
    }
    return Output(data=data, text=f"baseline: {'none' if mark is None else mark.run_id}")


def chosen_suites(args: argparse.Namespace) -> tuple[str, list[dashboard.SetSource]]:
    file_title, sources = dashboard.resolve_sources(args.config, args.sets)
    return args.title or file_title or dashboard.DEFAULT_TITLE, sources


def run_dashboard(args: argparse.Namespace) -> Output:
    title, sources = chosen_suites(args)
    if args.out.exists() and not args.force:
        raise InputError(f"{args.out} already exists; pass --force to replace it")
    data = dashboard.build_data(sources, title)
    dashboard.write_page(args.out, data)
    runs = sum(len(entry["runs"]) for entry in data["sets"])
    text = f"wrote dashboard for {len(sources)} set(s), {runs} run(s) to {args.out}"
    return Output(data=data, text=text)


def run_app(args: argparse.Namespace) -> Output:
    title, sources = chosen_suites(args)
    app.serve(sources, title, args.port, open_browser=not args.no_open)
    return Output(data={}, text="triana-evals app: stopped")


# ------------------------------------------------------------ text rendering


INDEPENDENCE_NOTE = "trials of one task are not independent, so the true interval is wider"


def number(value: float | None, digits: int = 3) -> str:
    return "n/a" if value is None else f"{value:.{digits}f}"


def render_block(
    name: str, block: dict[str, Any], *, per_task: bool, time: dict[str, Any] | None
) -> list[str]:
    if block["tasks"] == 0:
        return [f"{name}: no graded trials and no errors"]
    k = block["k"]
    graded = block["graded"]
    excluded = block["tasks_excluded"]
    wilson = block["wilson_trials"]
    interval = "n/a" if wilson is None else f"{number(wilson[0])} to {number(wilson[1])}"
    counts = (
        f"{name}: {block['passed']} of {graded} graded trials passed "
        f"(mean pass rate {number(block['mean_pass_rate'])}); {block['tasks']} task(s); "
        f"{block['errors']} error(s), not in any denominator"
    )
    pass_k = (
        f"  pass@{k}: {number(block['pass_at_k'])}, pass^{k}: {number(block['pass_hat_k'])} "
        f"over {len(block['per_task']) - excluded} task(s); "
        f"tasks_excluded {excluded} (fewer than {k} graded trials)"
    )
    lines = [
        counts,
        f"  wilson_trials 95% interval: {interval} ({INDEPENDENCE_NOTE})",
        pass_k,
        render_guardrails(block["guardrails"], graded),
    ]
    if time is not None and graded:
        lines.append(render_time(time, graded))
    if per_task:
        lines += [
            f"  {row['task_id']}: {row['passed']} of {row['graded']} passed "
            f"(rate {number(row['rate'])}), {row['errors']} error(s)"
            for row in block["per_task"]
        ]
    return lines


def render_guardrails(guard: dict[str, Any], graded: int) -> str:
    cost = (
        f"cost total {guard['cost_usd_total']:.4f} USD, mean {number(guard['cost_usd_mean'], 4)} "
        f"USD ({guard['cost_reported']} of {graded} trials reported)"
    )
    latency = (
        f"latency mean {number(guard['latency_ms_mean'], 1)} ms "
        f"({guard['latency_reported']} of {graded} reported)"
    )
    turns = (
        f"turns mean {number(guard['turns_mean'], 2)} "
        f"({guard['turns_reported']} of {graded} reported)"
    )
    return f"  guardrails: {cost}; {latency}; {turns}"


def seconds(ms: float | None) -> str:
    return "n/a" if ms is None else f"{ms / 1000:.1f}"


def render_time(time: dict[str, Any], graded: int) -> str:
    return (
        f"  time: agent total {seconds(time['agent_ms_total'])} s, "
        f"median {seconds(time['agent_ms_median'])} s, max {seconds(time['agent_ms_max'])} s; "
        f"judge total {seconds(time['judge_ms_total'])} s "
        f"({time['judge_reported']} of {graded} trials reported)"
    )


def render_metrics(
    report: dict[str, Any], rejudged_from: str | None, times: dict[str, dict[str, Any]]
) -> str:
    header = (
        f"run {report['run_id']}: agent {report['agent_label']}, "
        f"set version {report['set_version']}, k {report['k']}, status {report['status']}"
    )
    lines = [header]
    if rejudged_from is not None:
        lines.append(f"rejudged from {rejudged_from}: same transcripts, graded by a new judge")
    if report["status"] != "complete":
        lines.append("warning: this run is incomplete; the numbers cover only finished trials")
    lines += render_block("overall", report["overall"], per_task=True, time=times["overall"])
    for name, block in report["splits"].items():
        lines += render_block(f"split {name}", block, per_task=False, time=times[name])
    if report["withheld"]:
        lines.append(
            f"withheld: {report['withheld']} per-task row(s) of held-out tasks; the totals keep "
            "them (use --include-held-out to list them)"
        )
    return "\n".join(lines)


def render_call(report: dict[str, Any]) -> str:
    """The first line of `diff` (SPEC section 20.6)."""
    if report["noise_floor"]["value"] is None:
        return (
            f"call: {report['call']} (noise floor missing for this suite version and judge; "
            "save one with diff --save-noise-floor on two eval runs of the same agent)"
        )
    return f"call: {report['call']}"


def render_diff(report: dict[str, Any]) -> str:
    a, b = report["a"], report["b"]
    header = (
        f"diff A={a['run_id']} B={b['run_id']}: {report['shared_tasks']} shared task(s); "
        f"only in A: {', '.join(report['only_a']) or '-'}; "
        f"only in B: {', '.join(report['only_b']) or '-'}"
    )
    withheld = report["withheld"]
    if withheld["only_a"] or withheld["only_b"] or withheld["per_task"]:
        header += (
            f"\nwithheld: {withheld['only_a']} held-out task(s) only in A, {withheld['only_b']} "
            f"only in B, {withheld['per_task']} per-task row(s); the totals keep them "
            "(use --include-held-out to name them)"
        )
    lines = [render_call(report), header]
    lines += [f"warning: {code}" for code in report["warnings"]]
    for tag, run in (("A", a), ("B", b)):
        lines.append(
            f"{tag} {run['run_id']}: agent {run['agent_label']}, set version {run['set_version']}, "
            f"note: {run['note'] or '-'}"
        )
    lines += render_paired(report["paired"])
    floor = report["noise_floor"]
    lines.append(f"noise floor: {number(floor['value'])}, verdict {floor['verdict']}")
    for kind in ("pass_to_fail", "fail_to_pass"):
        flipped = report["flips"][kind]
        shown = ", ".join(
            f"{x['task_id']} ({number(x['rate_a'])} -> {number(x['rate_b'])})" for x in flipped
        )
        lines.append(f"{kind}: {len(flipped)} task(s){': ' + shown if shown else ''}")
        if report["withheld"][kind]:
            lines.append(
                f"  withheld: {report['withheld'][kind]} held-out task(s) "
                "(use --include-held-out to name them)"
            )
    for tag in ("a", "b"):
        counts = report["triage"][tag]
        shown = ", ".join(f"{name} {count}" for name, count in counts.items())
        lines.append(f"failures by triage bucket ({tag.upper()}): {shown}")
    for tag, run in (("A", a), ("B", b)):
        lines += render_block(
            f"{tag} overall (shared tasks)", run["overall"], per_task=False, time=None
        )
        for name, block in run["splits"].items():
            lines += render_block(f"{tag} split {name}", block, per_task=False, time=None)
    saved = report.get("noise_floor_saved")
    if saved is not None:
        note = "replaced the older value" if saved["replaced"] else "no older value"
        lines.append(
            f"noise floor saved: {number(saved['value'])}, the 95% half-width of the paired "
            f"difference ({note})"
        )
    return "\n".join(lines)


def failure_rate(failed: int, graded: int) -> str:
    return number(failed / graded if graded else None)


def render_grade_traces(report: dict[str, Any], error_reasons: dict[str, set[str]]) -> str:
    header = (
        f"graded {report['traces']} trace(s) with {len(report['checks'])} check(s); "
        "errors are counted apart, never as pass or fail"
    )
    lines = [header]
    for row in report["checks"]:
        reasons = sorted(error_reasons[row["id"]])
        errors = f"{row['errors']} error(s)" + (f" ({', '.join(reasons)})" if reasons else "")
        lines.append(
            f"check {row['id']}: {row['failed']} of {row['graded']} graded trace(s) failed "
            f"(failure rate {failure_rate(row['failed'], row['graded'])}); {errors}"
        )
        if row["failed_traces"]:
            lines.append(f"  failing traces: {', '.join(row['failed_traces'])}")
    overall = report["overall"]
    lines.append(
        f"overall: {overall['failed']} of {overall['graded']} trace(s) with a graded check "
        f"failed at least one check (failure rate {failure_rate(overall['failed'], overall['graded'])})"
    )
    return "\n".join(lines)


def render_paired(pair: dict[str, Any]) -> list[str]:
    head = f"paired difference (B - A) over {pair['m']} shared task(s): mean {number(pair['mean'])}"
    if pair["low"] is None:
        return [f"{head}; no interval (needs at least 2 shared tasks)"]
    return [f"{head}; 95% t interval {number(pair['low'])} to {number(pair['high'])}"]


def render_agree(report: dict[str, Any]) -> str:
    header = (
        f"agreement over {report['labels']} labelled target(s); the latest label wins, and labels "
        "given for an older wording of the check are stale and left out"
    )
    lines = [header]
    if not report["checks"]:
        lines.append("no labelled check results to compare")
    lines += [
        f"check {row['id']}: {row['labelled']} labelled, {row['agree']} agree, "
        f"{row['check_fail_human_pass']} check failed but human passed, "
        f"{row['check_pass_human_fail']} check passed but human failed"
        + (f", stale {row['stale']}" if row["stale"] else "")
        for row in report["checks"]
    ]
    return "\n".join(lines)


def render_message(message: dict[str, Any]) -> list[str]:
    lines = [f"  {message['role']}: {message['text']}"]
    for call in message.get("tool_calls", []):
        arguments = json.dumps(call["arguments"], sort_keys=True, ensure_ascii=False)
        result = json.dumps(call.get("result"), sort_keys=True, ensure_ascii=False)
        lines.append(f"    tool call {call['name']} {arguments} -> {result}")
    return lines


def render_show(data: dict[str, Any]) -> str:
    lines = [f"run {data['run_id']}: {len(data['trials'])} failed trial(s) shown"]
    for trial in data["trials"]:
        failing = [check for check in trial["checks"] if check["result"] == "fail"]
        named = ", ".join(
            check["id"] + (f" ({check['reason']})" if check["reason"] else "") for check in failing
        )
        lines.append(
            f"--- {trial['task_id']} trial {trial['trial']} "
            f"(triage: {trial['triage'] or 'untriaged'})"
        )
        lines.append(f"  failed checks: {named}")
        for message in trial["messages"]:
            lines += render_message(message)
        if trial["end_state"] is not None:
            state = json.dumps(trial["end_state"], sort_keys=True, ensure_ascii=False)
            lines.append(f"  end_state: {state}")
    lines.append(
        f"withheld: {data['withheld']} failed trial(s) of held_out tasks"
        + (" (use --include-held-out to show them)" if data["withheld"] else "")
    )
    return "\n".join(lines)
