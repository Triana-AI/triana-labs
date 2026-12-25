"""Helpers shared by the step 10 tests (SPEC section 14). Not a test module.

Every set here is hand-built with stub sockets so each number the dashboard shows is known. The
sets are small on purpose; each one exists to trigger one rule of section 14.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from conftest import (
    CliResult,
    agent_command,
    cli,
    make_check,
    make_task,
    planned_run,
    seed_tasks,
    write_agent,
)
from step7_support import judge_script, read_manifest, write_lock, write_manifest

# Held-out names are distinctive so a search over the whole file can prove they never appear.
HELD = "zzheld"
HELD_TAG = "zzheldtag"
HELD_CHECK = "zzheldcheck"

PAIR_KEYS = {
    "run_a", "run_b", "comparable", "reason", "shared_tasks", "mean_diff", "interval",
    "noise_floor", "verdict", "call", "flips", "flip_counts",
}  # fmt: skip


def passes(n: int) -> list[str]:
    """Two trials with `n` passes: 0, 1 or 2."""
    return ["pass"] * n + ["fail"] * (2 - n)


def new_set(base: Path, name: str) -> tuple[Path, Path, Path]:
    """(root for stubs, set directory, scratch directory for task input files)."""
    root = base / name
    set_dir = root / "set"
    work = root / "inputs"
    set_dir.mkdir(parents=True)
    work.mkdir()
    return root, set_dir, work


def stamp(set_dir: Path, run_id: str, hour: int, *, status: str = "complete") -> None:
    """Give a run a known start time (the clock has one-second resolution) and status."""
    manifest = read_manifest(set_dir, run_id)
    manifest["started_at"] = f"2026-03-01T{hour:02d}:00:00Z"
    manifest["ended_at"] = f"2026-03-01T{hour:02d}:01:00Z" if status == "complete" else None
    manifest["status"] = status
    write_manifest(set_dir, run_id, manifest)


def diff_json(set_dir: Path, run_a: str, run_b: str, *extra: str) -> dict[str, Any]:
    r = cli("diff", run_a, run_b, "--json", "--set", set_dir, *extra)
    assert r.returncode == 0, r.stderr
    data: dict[str, Any] = r.json()
    return data


def save_floor(set_dir: Path, run_a: str, run_b: str) -> None:
    r = cli("diff", run_a, run_b, "--save-noise-floor", "--set", set_dir)
    assert r.returncode == 0, r.stderr


def health_json(set_dir: Path, *extra: str) -> dict[str, Any]:
    r = cli("tasks", "health", "--json", "--set", set_dir, *extra)
    assert r.returncode == 0, r.stderr
    data: dict[str, Any] = r.json()
    return data


def run_with(
    root: Path, set_dir: Path, run_id: str, agent_body: str, *extra: str | Path, k: int = 2
) -> CliResult:
    agent = write_agent(root, f"agent-{run_id}", agent_body)
    r = cli(
        "run", "--agent", agent_command(agent), "--k", str(k), "--label", "v1",
        "--run-id", run_id, "--set", set_dir, *extra,
    )  # fmt: skip
    assert r.returncode == 0, r.stderr
    return r


# ------------------------------------------------------------ set builders

# Pass counts (out of 2 trials) for t1..t8 and the held-out task, per run of set P.
P_RUNS: dict[str, list[int]] = {
    "lo": [0, 0, 0, 0, 0, 0, 0, 0, 0],
    "a1": [2, 2, 2, 2, 2, 2, 2, 2, 2],
    "a2": [1, 2, 2, 2, 2, 2, 2, 2, 2],
    "ma": [0, 0, 0, 2, 1, 1, 1, 1, 1],
    "mb": [2, 2, 2, 0, 1, 1, 1, 1, 1],
    "lo2": [0, 0, 0, 0, 0, 0, 0, 0, 0],
}
P_ORDER = list(P_RUNS)  # started order, oldest first
P_TASKS = [f"t{i}" for i in range(1, 9)]


def build_pairs(base: Path) -> Path:
    """Six complete runs plus one running run; noise floor saved from a1 against a2."""
    root, set_dir, work = new_set(base, "P")
    seed_tasks(set_dir, work, *[make_task(t) for t in P_TASKS], make_task(HELD, split="held_out"))
    for hour, (run_id, counts) in enumerate(P_RUNS.items(), start=8):
        outcomes = {t: passes(n) for t, n in zip([*P_TASKS, HELD], counts, strict=True)}
        planned_run(root, set_dir, run_id, outcomes, k=2)
        stamp(set_dir, run_id, hour)
    save_floor(set_dir, "a1", "a2")
    planned_run(root, set_dir, "inc", {t: passes(2) for t in P_TASKS}, k=2)
    stamp(set_dir, "inc", 20, status="running")
    return set_dir


def build_versions(base: Path) -> Path:
    """Runs on two set versions, no noise floor anywhere."""
    root, set_dir, work = new_set(base, "V")
    seed_tasks(set_dir, work, *[make_task(f"v{i}") for i in (1, 2, 3)])
    planned_run(root, set_dir, "va", {f"v{i}": passes(0) for i in (1, 2, 3)}, k=2)
    seed_tasks(set_dir, work, make_task("v4"))
    for run_id in ("vb", "vc"):
        planned_run(root, set_dir, run_id, {f"v{i}": passes(2) for i in (1, 2, 3, 4)}, k=2)
    for hour, run_id in enumerate(("va", "vb", "vc"), start=8):
        stamp(set_dir, run_id, hour)
    return set_dir


def build_judges(base: Path) -> tuple[Path, str, str]:
    """ja has no judge, jb and jd share judge X, jc has judge Y. Returns the set and X, Y."""
    root, set_dir, work = new_set(base, "J")
    seed_tasks(set_dir, work, *[make_task(f"j{i}") for i in (1, 2, 3)])
    judge_x = judge_script(root, "judge-x")
    judge_y = judge_script(root, "judge-y")
    all_pass = {f"j{i}": ["pass"] for i in (1, 2, 3)}
    one_fail = {**all_pass, "j3": ["fail"]}
    planned_run(root, set_dir, "ja", all_pass, k=1)
    planned_run(root, set_dir, "jb", all_pass, k=1, extra=("--judge", judge_x))
    planned_run(root, set_dir, "jc", all_pass, k=1, extra=("--judge", judge_y))
    planned_run(root, set_dir, "jd", one_fail, k=1, extra=("--judge", judge_x))
    for hour, run_id in enumerate(("ja", "jb", "jc", "jd"), start=8):
        stamp(set_dir, run_id, hour)
    return set_dir, judge_x, judge_y


def build_no_shared(base: Path) -> Path:
    """Two complete runs whose graded tasks do not overlap (each errors where the other grades)."""
    root, set_dir, work = new_set(base, "N")
    seed_tasks(set_dir, work, make_task("n1"), make_task("n2"))
    planned_run(root, set_dir, "nx", {"n1": ["error", "error"], "n2": passes(2)}, k=2)
    planned_run(root, set_dir, "ny", {"n1": passes(2), "n2": ["error", "error"]}, k=2)
    stamp(set_dir, "nx", 8)
    stamp(set_dir, "ny", 9)
    return set_dir


def build_warnings(base: Path) -> Path:
    """One run per warning code, plus runs that must stay quiet. No noise floor is saved."""
    root, set_dir, work = new_set(base, "W")
    ids = [f"w{i}" for i in range(1, 6)]
    seed_tasks(set_dir, work, *[make_task(t) for t in ids])
    lock = write_lock(root / "lock")
    judge_a = judge_script(root, "judge-a")
    judge_b = judge_script(root, "judge-b")
    ok = {t: passes(2) for t in ids}
    one_error = {**ok, "w1": ["error", "pass"]}
    two_errors = {**one_error, "w2": ["error", "pass"]}
    planned_run(root, set_dir, "wa", ok, k=2)
    planned_run(root, set_dir, "wb", {t: ["pass"] for t in ids}, k=1)
    planned_run(root, set_dir, "wc", two_errors, k=2)
    planned_run(root, set_dir, "wd", one_error, k=2)
    planned_run(root, set_dir, "we", ok, k=2)
    planned_run(root, set_dir, "wf", ok, k=2, extra=("--judge", judge_a))
    planned_run(
        root,
        set_dir,
        "wg",
        ok,
        k=2,
        extra=("--judge", judge_b, "--judge-lock", lock),
    )
    for hour, run_id in enumerate(("wa", "wb", "wc", "wd", "we", "wf", "wg"), start=8):
        stamp(set_dir, run_id, hour, status="running" if run_id == "we" else "complete")
    return set_dir


def build_old_method(base: Path) -> Path:
    """A noise floor saved, then rewritten to look like one from before SPEC section 12."""
    root, set_dir, work = new_set(base, "O")
    seed_tasks(set_dir, work, *[make_task(f"o{i}") for i in (1, 2, 3)])
    ok = {f"o{i}": passes(2) for i in (1, 2, 3)}
    for run_id in ("o1", "o2"):
        planned_run(root, set_dir, run_id, ok, k=2)
    save_floor(set_dir, "o1", "o2")
    path = set_dir / "noise_floor.json"
    stored = json.loads(path.read_text(encoding="utf-8"))
    assert len(stored["entries"]) == 1
    for entry in stored["entries"].values():
        del entry["method"]
    path.write_text(json.dumps(stored, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    stamp(set_dir, "o1", 8)
    stamp(set_dir, "o2", 9)
    return set_dir


def build_judge_floor(base: Path, *, floor_with_judge: bool) -> Path:
    """The floor is stored for no judge (S2) or for the judge of the latest run (S3).

    The latest run always has judge X with a lock.
    """
    name = "S3" if floor_with_judge else "S2"
    root, set_dir, work = new_set(base, name)
    seed_tasks(set_dir, work, *[make_task(f"s{i}") for i in (1, 2, 3)])
    lock = write_lock(root / "lock")
    judge_x = judge_script(root, "judge-x")
    ok = {f"s{i}": passes(2) for i in (1, 2, 3)}
    with_judge = ("--judge", judge_x, "--judge-lock", lock)
    first: tuple[str | Path, ...] = with_judge if floor_with_judge else ()
    planned_run(root, set_dir, "s1", ok, k=2, extra=first)
    planned_run(root, set_dir, "s2", ok, k=2, extra=first)
    save_floor(set_dir, "s1", "s2")
    planned_run(root, set_dir, "s3", ok, k=2, extra=with_judge)
    for hour, run_id in enumerate(("s1", "s2", "s3"), start=8):
        stamp(set_dir, run_id, hour)
    return set_dir


def build_health(base: Path) -> Path:
    """Tasks that earn each health flag, with tags; a retired task and a held-out task."""
    root, set_dir, work = new_set(base, "H")
    seed_tasks(
        set_dir,
        work,
        make_task("h-pass", tags=["x", "y"]),
        make_task("h-fail", tags=[]),
        make_task("h-half", tags=["y"]),
        make_task("h-never", tags=["z"]),
        make_task("h-old", tags=["oldtag"]),
        make_task(HELD, split="held_out", tags=[HELD_TAG]),
    )
    retired = cli("tasks", "retire", "h-old", "--reason", "gone", "--set", set_dir)
    assert retired.returncode == 0, retired.stderr
    half = {"hr1": passes(2), "hr2": passes(0), "hr3": passes(1)}
    for hour, run_id in enumerate(("hr1", "hr2", "hr3"), start=8):
        outcomes = {
            "h-pass": passes(2),
            "h-fail": passes(0),
            "h-half": half[run_id],
            "h-never": ["error", "error"],
            HELD: passes(2),
        }
        planned_run(root, set_dir, run_id, outcomes, k=2)
        stamp(set_dir, run_id, hour)
    return set_dir


CHECKS_AGENT = (
    "tid, trial = req['trial_id'].split('/')[-2:]\n"
    "if tid == 'c-err' or (tid == 'zzheld' and trial == '1'):\n"
    "    sys.stderr.write('agent broke')\n"
    "    sys.exit(3)\n"
    "replies = {'c-a/1': 'nope zzz', 'c-b/1': 'nope'}\n"
    "print(json.dumps({'reply': replies.get(tid + '/' + trial, 'sorry')}))"
)


def build_checks(base: Path) -> Path:
    """One run, k=2, with every check kind result known and errors of two reasons."""
    root, set_dir, work = new_set(base, "C")
    c1 = make_check("c1", "contains", value="sorry")
    c2 = make_check("c2", "not_contains", value="zzz")
    r1 = make_check("r1", "regex", pattern="^sor")
    judge = {"id": "j1", "kind": "judge", "scope": "reply", "question": "Is it polite?"}
    seed_tasks(
        set_dir,
        work,
        make_task("c-a", checks=[c1, c2, r1]),
        make_task("c-b", checks=[c1, r1]),
        make_task("c-j", checks=[c1, judge]),  # no judge socket: every trial is a check error
        make_task("c-err", checks=[c1]),  # the agent socket fails
        make_task(
            HELD, split="held_out", checks=[c1, make_check(HELD_CHECK, "max_turns", value=10)]
        ),
    )
    run_with(root, set_dir, "crun", CHECKS_AGENT)
    stamp(set_dir, "crun", 8)
    return set_dir


PRIVATE_AGENT = (
    "tid, trial = req['trial_id'].split('/')[-2:]\n"
    "if tid == 'p-err':\n"
    "    sys.stderr.write('ZQXERRDETAIL')\n"
    "    sys.exit(3)\n"
    "print(json.dumps({'reply': 'ZQXREPLY', 'latency_ms': 5}))"
)
PRIVATE_JUDGE = "print(json.dumps({'grade': 'fail', 'reason': 'ZQXJREASON'}))"


def build_private(base: Path) -> Path:
    """Marker text planted in a conversation, reply, check value, question, reasons and detail."""
    root, set_dir, work = new_set(base, "R")
    seed_tasks(
        set_dir,
        work,
        make_task(
            "p1",
            conversation=[{"role": "user", "text": "ZQXCONV hello", "tool_calls": []}],
            checks=[
                make_check("c1", "contains", value="ZQXVALUE"),
                {"id": "j1", "kind": "judge", "scope": "reply", "question": "ZQXQUESTION?"},
            ],
        ),
        make_task("p-err"),
    )
    judge = agent_command(write_agent(root, "judge_zqxcmd", PRIVATE_JUDGE))
    for hour, run_id in enumerate(("r-one", "r-two"), start=8):
        agent = write_agent(root, f"agent_zqxcmd_{run_id}", PRIVATE_AGENT)
        r = cli(
            "run", "--agent", agent_command(agent), "--judge", judge, "--k", "2",
            "--label", "v1", "--run-id", run_id, "--set", set_dir,
        )  # fmt: skip
        assert r.returncode == 0, r.stderr
        stamp(set_dir, run_id, hour)
    return set_dir


def build_empty(base: Path) -> Path:
    """A set with a task and no runs."""
    _, set_dir, work = new_set(base, "E")
    seed_tasks(set_dir, work, make_task("e1"))
    return set_dir


@dataclass
class Sets:
    """Every hand-built set, by display name."""

    dirs: dict[str, Path]
    judge_x: str
    judge_y: str


def build_all(base: Path) -> Sets:
    judges, judge_x, judge_y = build_judges(base)
    dirs = {
        "P": build_pairs(base),
        "V": build_versions(base),
        "J": judges,
        "N": build_no_shared(base),
        "W": build_warnings(base),
        "O": build_old_method(base),
        "S2": build_judge_floor(base, floor_with_judge=False),
        "S3": build_judge_floor(base, floor_with_judge=True),
        "H": build_health(base),
        "C": build_checks(base),
        "R": build_private(base),
        "E": build_empty(base),
    }
    return Sets(dirs, judge_x, judge_y)
