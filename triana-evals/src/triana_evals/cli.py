"""Command line (SPEC section 6). Exit 0 on success, 2 on bad input, 1 on any other failure."""

from __future__ import annotations

import argparse
import json
import sys
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from pydantic import TypeAdapter, ValidationError

from triana_evals import metrics, runner, scrub, store
from triana_evals.adapters import chat_jsonl, tau2
from triana_evals.checks import Evidence, evaluate
from triana_evals.formats import (
    SCHEMA,
    ChangelogLine,
    Check,
    InputError,
    NoiseFloorEntry,
    Split,
    Trace,
    describe_validation_error,
    file_json,
    read_json,
)
from triana_evals.metrics import RunData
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
    add_metrics_commands(commands)
    add_trace_commands(commands)
    return parser


def json_option() -> argparse.ArgumentParser:
    options = argparse.ArgumentParser(add_help=False)
    options.add_argument("--json", action="store_true", help="print one JSON object")
    return options


def set_options() -> argparse.ArgumentParser:
    """Options of every set command, so they may appear anywhere after the command words."""
    options = argparse.ArgumentParser(add_help=False, parents=[json_option()])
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


def add_metrics_commands(commands: argparse._SubParsersAction[argparse.ArgumentParser]) -> None:
    show = commands.add_parser("metrics", parents=[set_options()], help="metrics of one run")
    show.add_argument("run_id")
    show.set_defaults(handler=run_metrics)

    diff = commands.add_parser("diff", parents=[set_options()], help="compare two runs")
    diff.add_argument("run_a")
    diff.add_argument("run_b")
    diff.add_argument(
        "--save-noise-floor",
        action="store_true",
        help="store the absolute mean paired difference as the set version's noise floor",
    )
    diff.set_defaults(handler=run_diff)


def task_splits(set_dir: Path) -> dict[str, Split]:
    """The split of every task that still has a task file (retired tasks keep theirs)."""
    return {task.id: task.split for task in store.load_tasks(set_dir)}


def run_metrics(args: argparse.Namespace) -> Output:
    run = runner.load_run(args.set, args.run_id)
    report = metrics.run_report(run, task_splits(args.set))
    return Output(data=report, text=render_metrics(report))


def run_diff(args: argparse.Namespace) -> Output:
    a = runner.load_run(args.set, args.run_a)
    b = runner.load_run(args.set, args.run_b)
    stored = store.load_noise_floor(args.set).entries.get(b.manifest.set_version)
    report = metrics.diff_report(
        a, b, task_splits(args.set), None if stored is None else stored.value
    )
    if args.save_noise_floor:
        report["noise_floor_saved"] = save_noise_floor(args.set, a, b, report["paired"]["mean"])
    return Output(data=report, text=render_diff(report))


def save_noise_floor(
    set_dir: Path, a: RunData, b: RunData, paired_mean: float | None
) -> dict[str, Any]:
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
    if paired_mean is None:
        raise InputError("--save-noise-floor needs at least one shared task")
    value = metrics.noise_floor_value(paired_mean)
    entry = NoiseFloorEntry(
        value=value, run_a=a.manifest.run_id, run_b=b.manifest.run_id, time=store.utc_now()
    )
    replaced = store.save_noise_floor(set_dir, a.manifest.set_version, entry)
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
        "grade-traces", parents=options, help="apply conversation checks to traces"
    )
    grade.add_argument("--traces", type=Path, required=True, help="traces directory")
    grade.add_argument("--checks", type=Path, required=True, help="JSON file: a list of checks")
    grade.add_argument("--judge", help="judge socket command")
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
    checks = read_checks_file(args.checks)
    traces = store.load_traces(args.traces)
    judge = None if args.judge is None else Socket(args.judge, JUDGE_TIMEOUT, 0)
    report, error_reasons = grade_traces(traces, checks, judge)
    if args.out is not None:
        args.out.parent.mkdir(parents=True, exist_ok=True)
        store.write_atomic(args.out, file_json(report))
    return Output(data=report, text=render_grade_traces(report, error_reasons))


def grade_traces(
    traces: list[Trace], checks: list[Check], judge: Socket | None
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
        outcomes = [(check.id, evaluate(check, evidence, judge)) for check in checks]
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


# ------------------------------------------------------------ text rendering


INDEPENDENCE_NOTE = "trials of one task are not independent, so the true interval is wider"


def number(value: float | None, digits: int = 3) -> str:
    return "n/a" if value is None else f"{value:.{digits}f}"


def render_block(name: str, block: dict[str, Any], *, per_task: bool) -> list[str]:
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


def render_metrics(report: dict[str, Any]) -> str:
    header = (
        f"run {report['run_id']}: agent {report['agent_label']}, "
        f"set version {report['set_version']}, k {report['k']}, status {report['status']}"
    )
    lines = [header]
    if report["status"] != "complete":
        lines.append("warning: this run is incomplete; the numbers cover only finished trials")
    lines += render_block("overall", report["overall"], per_task=True)
    for name, block in report["splits"].items():
        lines += render_block(f"split {name}", block, per_task=False)
    return "\n".join(lines)


def render_diff(report: dict[str, Any]) -> str:
    a, b = report["a"], report["b"]
    header = (
        f"diff A={a['run_id']} B={b['run_id']}: {report['shared_tasks']} shared task(s); "
        f"only in A: {', '.join(report['only_a']) or '-'}; "
        f"only in B: {', '.join(report['only_b']) or '-'}"
    )
    lines = [header]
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
    for tag in ("a", "b"):
        counts = report["triage"][tag]
        shown = ", ".join(f"{name} {count}" for name, count in counts.items())
        lines.append(f"failures by triage bucket ({tag.upper()}): {shown}")
    for tag, run in (("A", a), ("B", b)):
        lines += render_block(f"{tag} overall (shared tasks)", run["overall"], per_task=False)
        for name, block in run["splits"].items():
            lines += render_block(f"{tag} split {name}", block, per_task=False)
    saved = report.get("noise_floor_saved")
    if saved is not None:
        note = "replaced the older value" if saved["replaced"] else "no older value"
        lines.append(f"noise floor saved: {number(saved['value'])} ({note})")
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
