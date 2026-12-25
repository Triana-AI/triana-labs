"""Metrics and run comparison (SPEC sections 7 and 10). Pure functions: no file access.

Every metric is computed over graded trials. Errors are counted beside them and never sit in the
denominator of a pass rate.
"""

from __future__ import annotations

import math
import statistics
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any, Final, get_args

from triana_evals.formats import ErrorRow, RunManifest, Split, TriageBucket, TrialRow

Z: Final = 1.96
T_TABLE: Final = (
    12.706, 4.303, 3.182, 2.776, 2.571, 2.447, 2.365, 2.306, 2.262, 2.228,
    2.201, 2.179, 2.160, 2.145, 2.131, 2.120, 2.110, 2.101, 2.093, 2.086,
    2.080, 2.074, 2.069, 2.064, 2.060, 2.056, 2.052, 2.048, 2.045, 2.042,
)  # fmt: skip
SPLITS: Final[tuple[Split, ...]] = get_args(Split)
UNTRIAGED: Final = "untriaged"
TRIAGE_KEYS: Final[tuple[str, ...]] = (*get_args(TriageBucket), UNTRIAGED)


@dataclass(frozen=True)
class RunData:
    """One saved run as read from disk."""

    manifest: RunManifest
    trials: list[TrialRow]
    errors: list[ErrorRow]


@dataclass(frozen=True)
class Tally:
    task_id: str
    graded: int
    passed: int
    errors: int

    @property
    def rate(self) -> float | None:
        return self.passed / self.graded if self.graded else None


# ------------------------------------------------------------ counting


def error_pairs(trials: Iterable[TrialRow], errors: Iterable[ErrorRow]) -> set[tuple[str, int]]:
    """(task, trial) pairs that have an error row and no trial row."""
    graded = {(row.task_id, row.trial) for row in trials}
    return {(row.task_id, row.trial) for row in errors} - graded


def tallies(run: RunData, task_ids: Iterable[str]) -> list[Tally]:
    """Per-task counts for the given tasks, sorted by task id."""
    errored = error_pairs(run.trials, run.errors)
    result = []
    for task_id in sorted(set(task_ids)):
        rows = [row for row in run.trials if row.task_id == task_id]
        result.append(
            Tally(
                task_id=task_id,
                graded=len(rows),
                passed=sum(1 for row in rows if row.grade == "pass"),
                errors=sum(1 for pair in errored if pair[0] == task_id),
            )
        )
    return result


def run_task_ids(run: RunData) -> set[str]:
    """Every task the run planned or has a row for."""
    ids = set(run.manifest.task_ids)
    ids.update(row.task_id for row in run.trials)
    ids.update(row.task_id for row in run.errors)
    return ids


def graded_task_ids(run: RunData) -> set[str]:
    return {row.task_id for row in run.trials}


# ------------------------------------------------------------ formulas


def wilson(passed: int, graded: int) -> list[float] | None:
    """95% Wilson score interval on passed over graded trials (z = 1.96)."""
    if graded == 0:
        return None
    p = passed / graded
    denom = 1 + Z**2 / graded
    centre = (p + Z**2 / (2 * graded)) / denom
    half = Z * math.sqrt(p * (1 - p) / graded + Z**2 / (4 * graded**2)) / denom
    return [max(0.0, centre - half), min(1.0, centre + half)]


def pass_at_k_task(n: int, c: int, k: int) -> float:
    """1 - C(n-c, k) / C(n, k): the chance that at least one of k drawn trials passed."""
    return 1 - math.comb(n - c, k) / math.comb(n, k)


def pass_hat_k_task(n: int, c: int, k: int) -> float:
    """C(c, k) / C(n, k): the chance that all of k drawn trials passed. Never rate ** k."""
    return math.comb(c, k) / math.comb(n, k)


def mean(values: list[float]) -> float | None:
    return sum(values) / len(values) if values else None


def t_value(df: int) -> float:
    """Two-sided 95% Student's t for df degrees of freedom; 1.96 above 30."""
    if df < 1:
        raise ValueError(f"degrees of freedom must be at least 1, got {df}")
    return T_TABLE[df - 1] if df <= len(T_TABLE) else Z


def guardrails(trials: list[TrialRow]) -> dict[str, Any]:
    """Agent cost, latency and turns, and the judge cost beside the agent cost (SPEC section
    20.5): `judge_cost_reported` is [trials with a judge cost, trials that made a judge call]."""
    costs = [row.cost_usd for row in trials if row.cost_usd is not None]
    judge_costs = [row.judge_cost_usd for row in trials if row.judge_cost_usd is not None]
    judged = sum(1 for row in trials if row.judge_latency_ms is not None)
    latencies = [row.latency_ms for row in trials if row.latency_ms is not None]
    turns = [float(row.turns) for row in trials if row.turns is not None]
    return {
        "cost_usd_total": sum(costs) if costs else 0,
        "cost_usd_mean": mean(costs),
        "cost_reported": len(costs),
        "latency_ms_mean": mean(latencies),
        "latency_reported": len(latencies),
        "turns_mean": mean(turns),
        "turns_reported": len(turns),
        "judge_cost_usd": sum(judge_costs) if judge_costs else None,
        "judge_cost_reported": [len(judge_costs), judged],
    }


# ------------------------------------------------------------ time split (SPEC section 13.2)


SLOWEST_TASKS: Final = 5


def time_totals(trials: list[TrialRow]) -> dict[str, Any]:
    """Agent and judge time over the rows that report each value; null numbers when none do."""
    agent = [row.latency_ms for row in trials if row.latency_ms is not None]
    judge = [row.judge_latency_ms for row in trials if row.judge_latency_ms is not None]
    return {
        "agent_ms_total": sum(agent) if agent else None,
        "agent_ms_mean": mean(agent),
        "agent_ms_median": statistics.median(agent) if agent else None,
        "agent_ms_max": max(agent) if agent else None,
        "judge_ms_total": sum(judge) if judge else None,
        "judge_reported": len(judge),
    }


def slowest_tasks(trials: list[TrialRow], task_ids: set[str]) -> list[dict[str, Any]]:
    """The given tasks with the highest mean agent time, slowest first, at most SLOWEST_TASKS."""
    times: dict[str, list[float]] = {}
    for row in trials:
        if row.task_id in task_ids and row.latency_ms is not None:
            times.setdefault(row.task_id, []).append(row.latency_ms)
    means = sorted(
        ((sum(v) / len(v), task_id) for task_id, v in times.items()),
        key=lambda entry: (-entry[0], entry[1]),
    )
    return [{"task_id": task_id, "agent_ms_mean": ms} for ms, task_id in means[:SLOWEST_TASKS]]


# ------------------------------------------------------------ blocks


def block(run: RunData, task_ids: Iterable[str]) -> dict[str, Any]:
    """The metrics block (SPEC section 10) over the given tasks of one run."""
    chosen = set(task_ids)
    k = run.manifest.k
    per_task = tallies(run, chosen)
    graded = sum(t.graded for t in per_task)
    passed = sum(t.passed for t in per_task)
    included = [t for t in per_task if t.graded >= k]
    return {
        "tasks": sum(1 for t in per_task if t.graded + t.errors > 0),
        "graded": graded,
        "passed": passed,
        "errors": sum(t.errors for t in per_task),
        "mean_pass_rate": passed / graded if graded else None,
        "wilson_trials": wilson(passed, graded),
        "k": k,
        "pass_at_k": mean([pass_at_k_task(t.graded, t.passed, k) for t in included]),
        "pass_hat_k": mean([pass_hat_k_task(t.graded, t.passed, k) for t in included]),
        "tasks_excluded": len(per_task) - len(included),
        "per_task": [
            {
                "task_id": t.task_id,
                "graded": t.graded,
                "passed": t.passed,
                "errors": t.errors,
                "rate": t.rate,
            }
            for t in per_task
        ],
        "guardrails": guardrails([row for row in run.trials if row.task_id in chosen]),
    }


def split_blocks(
    run: RunData, task_ids: set[str], splits: Mapping[str, Split]
) -> dict[str, dict[str, Any]]:
    """One block per split. A task with no current task file has no split and is left out."""
    return {
        name: block(run, {task_id for task_id in task_ids if splits.get(task_id) == name})
        for name in SPLITS
    }


def withhold_rows(blocks: Iterable[dict[str, Any]], withhold: set[str]) -> int:
    """Drop the per-task rows of the tasks in `withhold` from each block, in place; return how
    many rows were dropped. Block totals are left as they are."""
    dropped = 0
    for shown in blocks:
        rows = shown["per_task"]
        shown["per_task"] = [row for row in rows if row["task_id"] not in withhold]
        dropped += len(rows) - len(shown["per_task"])
    return dropped


def run_report(run: RunData, splits: Mapping[str, Split], withhold: set[str]) -> dict[str, Any]:
    """`metrics RUN_ID --json`. The per-task rows of the tasks in `withhold` (the held-out
    tasks, unless they are shown) are left out and counted in `withheld`; every total keeps
    them (SPEC section 20.2)."""
    ids = run_task_ids(run)
    manifest = run.manifest
    overall = block(run, ids)
    parts = split_blocks(run, ids, splits)
    withheld = withhold_rows([overall, *parts.values()], withhold)
    return {
        "run_id": manifest.run_id,
        "set_version": manifest.set_version,
        "agent_label": manifest.agent_label,
        "k": manifest.k,
        "status": manifest.status,
        "overall": overall,
        "splits": parts,
        "withheld": withheld,
    }


# ------------------------------------------------------------ comparison


def paired(rates_a: list[float], rates_b: list[float]) -> dict[str, Any]:
    """Mean of d = rate_B - rate_A over shared tasks, with a 95% Student's t interval."""
    ds = [b - a for a, b in zip(rates_a, rates_b, strict=True)]
    m = len(ds)
    centre = mean(ds)
    if centre is None or m < 2:
        return {"m": m, "mean": centre, "low": None, "high": None}
    if len(set(ds)) == 1:
        sd = 0.0
    else:
        sd = math.sqrt(sum((d - centre) ** 2 for d in ds) / (m - 1))
    half = t_value(m - 1) * sd / math.sqrt(m)
    return {"m": m, "mean": centre, "low": centre - half, "high": centre + half}


def flips(shared: list[str], a: Mapping[str, float], b: Mapping[str, float]) -> dict[str, Any]:
    """Tasks at rate 1.0 in one run and below 1.0 in the other, sorted by task id."""
    pass_to_fail = [t for t in shared if a[t] == 1.0 and b[t] < 1.0]
    fail_to_pass = [t for t in shared if a[t] < 1.0 and b[t] == 1.0]
    return {
        "pass_to_fail": [{"task_id": t, "rate_a": a[t], "rate_b": b[t]} for t in pass_to_fail],
        "fail_to_pass": [{"task_id": t, "rate_a": a[t], "rate_b": b[t]} for t in fail_to_pass],
    }


def noise_floor_value(pair: Mapping[str, Any]) -> float | None:
    """The value stored by `--save-noise-floor` (SPEC section 12): the half-width
    `t * sd / sqrt(m)` of the paired difference's 95% interval. None when there is no interval
    (fewer than 2 shared tasks)."""
    if pair["low"] is None or pair["high"] is None:
        return None
    width: float = (pair["high"] - pair["low"]) / 2
    return width


def noise_verdict(paired_mean: float | None, floor: float | None) -> str:
    if paired_mean is None or floor is None:
        return "unknown"
    return "inside" if abs(paired_mean) <= floor else "outside"


def call(pair: Mapping[str, Any], floor: float | None, verdict: str) -> str:
    """The plain call on a paired difference (SPEC section 14.2): `better` or `worse` only when
    the difference is outside the noise floor and its interval leaves out 0."""
    if floor is None or pair["mean"] is None:
        return "unknown"
    low, high = pair["low"], pair["high"]
    if verdict == "outside" and low is not None and high is not None and not low <= 0 <= high:
        return "better" if pair["mean"] > 0 else "worse"
    return "cannot_tell"


DIFF_CALLS: Final = {
    "better": "better",
    "worse": "worse",
    "cannot_tell": "cannot tell",
    "unknown": "cannot tell",
}
"""`diff`'s words for the calls of `call` (SPEC section 20.6): with no noise floor it cannot tell."""


def triage_counts(trials: Iterable[TrialRow], task_ids: set[str]) -> dict[str, int]:
    """Failed trials on the given tasks by triage bucket; every bucket listed, 0 when none."""
    counts = dict.fromkeys(TRIAGE_KEYS, 0)
    for row in trials:
        if row.task_id in task_ids and row.grade == "fail":
            counts[row.triage or UNTRIAGED] += 1
    return counts


def judge_identity(manifest: RunManifest) -> str | None:
    """The run's judge identity, or None for a run without a judge."""
    return None if manifest.sockets.judge is None else manifest.sockets.judge.identity


def same_judge(a: RunManifest, b: RunManifest) -> bool:
    return judge_identity(a) == judge_identity(b)


def noise_floor_key(manifest: RunManifest) -> str:
    """The `noise_floor.json` key for a run: its set version, plus its judge identity if any."""
    identity = judge_identity(manifest)
    return manifest.set_version if identity is None else f"{manifest.set_version}:{identity}"


def warnings(a: RunManifest, b: RunManifest) -> list[str]:
    codes = []
    if a.set_version != b.set_version:
        codes.append("set_version_differs")
    if judge_identity(a) != judge_identity(b):
        codes.append("judge_differs")
    if any(m.sockets.judge is not None and m.sockets.judge.lock is None for m in (a, b)):
        codes.append("judge_unpinned")
    if a.k != b.k:
        codes.append("k_differs")
    if a.status == "running" or b.status == "running":
        codes.append("run_incomplete")
    return codes


def rates(run: RunData, task_ids: list[str]) -> dict[str, float]:
    """Pass rate per task; every given task must have at least one graded trial."""
    result = {}
    for tally in tallies(run, task_ids):
        if tally.rate is None:
            raise ValueError(f"task {tally.task_id!r} has no graded trial")
        result[tally.task_id] = tally.rate
    return result


def diff_report(
    a: RunData,
    b: RunData,
    splits: Mapping[str, Split],
    stored_floor: float | None,
    withhold: set[str],
) -> dict[str, Any]:
    """`diff A B --json`. `stored_floor` is the stored noise floor for B's set version and the judge
    the runs share, if any. Tasks in `withhold` are left out of the flip lists, the per-task rows
    of both sides and `only_a` / `only_b`, and counted in `withheld`; the paired difference and
    every total still use every task (SPEC sections 20.2 and 20.9)."""
    graded_a, graded_b = graded_task_ids(a), graded_task_ids(b)
    shared = sorted(graded_a & graded_b)
    shared_set = set(shared)
    rates_a, rates_b = rates(a, shared), rates(b, shared)
    pair = paired([rates_a[t] for t in shared], [rates_b[t] for t in shared])
    same_version = a.manifest.set_version == b.manifest.set_version
    floor = stored_floor if same_version else None
    verdict = noise_verdict(pair["mean"], floor)
    flipped = flips(shared, rates_a, rates_b)
    shown = {
        kind: [entry for entry in entries if entry["task_id"] not in withhold]
        for kind, entries in flipped.items()
    }
    side_a, side_b = side(a, shared_set, splits), side(b, shared_set, splits)
    blocks = [
        part for one in (side_a, side_b) for part in (one["overall"], *one["splits"].values())
    ]
    rows_withheld = withhold_rows(blocks, withhold)
    only = {"only_a": sorted(graded_a - graded_b), "only_b": sorted(graded_b - graded_a)}
    only_shown = {key: [t for t in ids if t not in withhold] for key, ids in only.items()}
    return {
        "a": side_a,
        "b": side_b,
        "shared_tasks": len(shared),
        **only_shown,
        "paired": pair,
        "flips": shown,
        "withheld": {
            **{kind: len(flipped[kind]) - len(shown[kind]) for kind in flipped},
            "per_task": rows_withheld,
            **{key: len(only[key]) - len(only_shown[key]) for key in only},
        },
        "call": DIFF_CALLS[call(pair, floor, verdict)],
        "noise_floor": {"value": floor, "verdict": verdict},
        "triage": {
            "a": triage_counts(a.trials, shared_set),
            "b": triage_counts(b.trials, shared_set),
        },
        "warnings": warnings(a.manifest, b.manifest),
    }


def side(run: RunData, shared: set[str], splits: Mapping[str, Split]) -> dict[str, Any]:
    manifest = run.manifest
    return {
        "run_id": manifest.run_id,
        "agent_label": manifest.agent_label,
        "note": manifest.note,
        "set_version": manifest.set_version,
        "overall": block(run, shared),
        "splits": split_blocks(run, shared, splits),
    }


# ------------------------------------------------------------ task health


HEALTH_FLAGS: Final = ("always_pass", "half_pass", "never_run", "always_fail")
MIN_RUNS_FOR_ALWAYS: Final = 2
MIN_TRIALS_FOR_HALF: Final = 4


def health_flags(graded: int, passed: int, runs_graded: int) -> list[str]:
    """Flags of one task (SPEC sections 6 and 10). `runs_graded` counts the runs in which the
    task has at least one graded trial. The half-pass band 0.3 to 0.7 is checked in integers so
    that 3 of 10 and 7 of 10 are inside it exactly."""
    flags = []
    if graded and passed == graded and runs_graded >= MIN_RUNS_FOR_ALWAYS:
        flags.append("always_pass")
    if graded >= MIN_TRIALS_FOR_HALF and 3 * graded <= 10 * passed <= 7 * graded:
        flags.append("half_pass")
    if graded == 0:
        flags.append("never_run")
    if graded and passed == 0 and runs_graded >= MIN_RUNS_FOR_ALWAYS:
        flags.append("always_fail")
    return flags


def task_health(tasks: Mapping[str, Split], runs: list[RunData]) -> list[dict[str, Any]]:
    """`tasks health` rows for the given tasks (id to split), over the given runs, sorted by id.

    The caller passes only the complete runs of the current set version."""
    rows = []
    for task_id in sorted(tasks):
        graded = passed = runs_graded = 0
        for run in runs:
            trials = [row for row in run.trials if row.task_id == task_id]
            graded += len(trials)
            passed += sum(1 for row in trials if row.grade == "pass")
            runs_graded += 1 if trials else 0
        rows.append(
            {
                "id": task_id,
                "split": tasks[task_id],
                "graded": graded,
                "passed": passed,
                "flags": health_flags(graded, passed, runs_graded),
            }
        )
    return rows


# ------------------------------------------------------------ agreement with human labels


def agreement(
    labels: Iterable[tuple[str, str, str, bool]],
    results: Mapping[tuple[str, str], str],
) -> dict[str, Any]:
    """`agree --json` (SPEC sections 6, 10 and 12).

    `labels` are (target, check id, human grade, stale) in file order; the latest one per target
    and check wins, and only then are stale ones dropped and counted under `stale`. `results` maps
    (target, check id) to the check's own `pass` or `fail`; a label with no result there is not
    counted at all. A check is listed when it has at least one such label, stale or not.
    """
    latest: dict[tuple[str, str], tuple[str, bool]] = {}
    for target, check_id, grade, stale in labels:
        latest[(target, check_id)] = (grade, stale)
    relevant = {key: value for key, value in latest.items() if key in results}
    counted = {key: grade for key, (grade, stale) in relevant.items() if not stale}
    kinds = ("labelled", "agree", "check_fail_human_pass", "check_pass_human_fail", "stale")
    ids = {check_id for _, check_id in relevant}
    counts = {check_id: dict.fromkeys(kinds, 0) for check_id in ids}
    for (_, check_id), (_, stale) in relevant.items():
        if stale:
            counts[check_id]["stale"] += 1
    for key, human in counted.items():
        tally = counts[key[1]]
        check = results[key]
        tally["labelled"] += 1
        if check == human:
            tally["agree"] += 1
        elif check == "fail":
            tally["check_fail_human_pass"] += 1
        else:
            tally["check_pass_human_fail"] += 1
    rows = [{"id": check_id, **counts[check_id]} for check_id in sorted(ids)]
    return {"labels": len(counted), "checks": rows}
