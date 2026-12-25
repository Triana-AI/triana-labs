"""Step 5 acceptance tests: `tasks split`, `tasks health`, `tasks graduate` (SPEC sections 3, 6).

SPEC does not fix the output shape of `tasks health`, so the tests find the flags of one task
anywhere inside the `--json` object (see `flags_of`).
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from conftest import (
    changelog,
    cli,
    files_under,
    independent_set_version,
    make_task,
    planned_run,
    seed_tasks,
    stored_tasks,
    write_json,
)

FLAGS = {"always_pass", "half_pass", "never_run", "always_fail"}
SPLITS = ("tune", "held_out", "regression")


def snap(set_dir: Path) -> dict[str, bytes]:
    return {p: (set_dir / p).read_bytes() for p in files_under(set_dir)}


def splits_of(set_dir: Path) -> dict[str, str]:
    return {tid: t["split"] for tid, t in stored_tasks(set_dir).items()}


def listed_version(set_dir: Path) -> str:
    r = cli("tasks", "list", "--json", "--set", set_dir)
    assert r.returncode == 0, r.stderr
    return str(r.json()["set_version"])


def split(set_dir: Path, fraction: str, seed: str, *extra: str) -> Any:
    return cli(
        "tasks", "split", "--held-out", fraction, "--seed", seed, "--reason", "why", *extra,
        "--set", set_dir,
    )  # fmt: skip


def many(prefix: str, n: int, **overrides: Any) -> list[dict[str, Any]]:
    return [make_task(f"{prefix}{i:02d}", **overrides) for i in range(n)]


def held_out_ids(set_dir: Path, prefix: str = "") -> set[str]:
    return {t for t, s in splits_of(set_dir).items() if s == "held_out" and t.startswith(prefix)}


# ------------------------------------------------------------ tasks split


def test_split_assigns_the_fraction_within_each_tag_group(set_dir: Path, work: Path) -> None:
    seed_tasks(set_dir, work, *many("a", 4, tags=["a"]), *many("b", 6, tags=["b"]))
    r = split(set_dir, "0.5", "7")
    assert r.returncode == 0, r.stderr
    assert len(held_out_ids(set_dir, "a")) == 2
    assert len(held_out_ids(set_dir, "b")) == 3
    assert set(splits_of(set_dir).values()) <= {"tune", "held_out"}


def test_split_fraction_zero_and_one(tmp_path: Path, work: Path) -> None:
    for fraction, expected in (("0", "tune"), ("1", "held_out")):
        d = tmp_path / f"set-{fraction}"
        seed_tasks(d, work, *many(f"x{fraction}-", 4, tags=["a"]))
        r = split(d, fraction, "3")
        assert r.returncode == 0, r.stderr
        assert set(splits_of(d).values()) == {expected}


def test_split_is_deterministic_for_a_seed_and_varies_with_it(tmp_path: Path, work: Path) -> None:
    tasks = many("g", 20, tags=["g"])
    outcomes: dict[str, set[str]] = {}
    for name, seed in (("one", "1"), ("one-again", "1"), ("two", "2"), ("three", "3")):
        d = tmp_path / name
        seed_tasks(d, work, *tasks)
        assert split(d, "0.5", seed).returncode == 0
        outcomes[name] = held_out_ids(d)
        assert len(outcomes[name]) == 10
    assert outcomes["one"] == outcomes["one-again"]
    assert len({frozenset(outcomes[n]) for n in ("one", "two", "three")}) >= 2


def test_split_again_with_same_seed_gives_same_assignment(set_dir: Path, work: Path) -> None:
    seed_tasks(set_dir, work, *many("g", 12, tags=["g"]))
    assert split(set_dir, "0.5", "4").returncode == 0
    first = splits_of(set_dir)
    assert split(set_dir, "0.5", "4").returncode == 0
    assert splits_of(set_dir) == first


def test_split_leaves_regression_tasks_alone(set_dir: Path, work: Path) -> None:
    seed_tasks(
        set_dir,
        work,
        *many("t", 4, tags=["a"]),
        *many("r", 2, tags=["a"], split="regression"),
    )
    r = split(set_dir, "0.5", "5")
    assert r.returncode == 0, r.stderr
    got = splits_of(set_dir)
    assert got["r00"] == got["r01"] == "regression"
    assert {got[f"t{i:02d}"] for i in range(4)} <= {"tune", "held_out"}


def test_split_group_is_the_sorted_tags_joined(set_dir: Path, work: Path) -> None:
    seed_tasks(
        set_dir,
        work,
        make_task("m1", tags=["x", "y"]),
        make_task("m2", tags=["y", "x"]),
    )
    r = split(set_dir, "0.5", "9")
    assert r.returncode == 0, r.stderr
    # One group of two tasks: exactly one is held out.
    assert len(held_out_ids(set_dir)) == 1


def test_split_changes_only_the_split_field(set_dir: Path, work: Path) -> None:
    seed_tasks(set_dir, work, *many("t", 6, tags=["a"]))
    before = stored_tasks(set_dir)
    assert split(set_dir, "0.5", "2").returncode == 0
    after = stored_tasks(set_dir)
    assert set(after) == set(before)
    for tid in before:
        assert {k: v for k, v in after[tid].items() if k != "split"} == {
            k: v for k, v in before[tid].items() if k != "split"
        }


def test_split_changelog_and_set_version(set_dir: Path, work: Path) -> None:
    seed_tasks(set_dir, work, *many("t", 4, tags=["a"]))
    lines_before = len(changelog(set_dir))
    version_before = listed_version(set_dir)
    assert version_before == independent_set_version(set_dir)
    r = split(set_dir, "1", "1")
    assert r.returncode == 0, r.stderr
    new = changelog(set_dir)[lines_before:]
    assert new, "no changelog line for the split"
    assert all(line["action"] == "split" and line["reason"] == "why" for line in new)
    # The split field is part of each task, so the set version changes and is the hash of the files.
    version_after = listed_version(set_dir)
    assert version_after != version_before
    assert version_after == independent_set_version(set_dir)
    assert new[0]["set_version_before"] == version_before
    assert new[-1]["set_version_after"] == version_after


def test_split_never_reads_runs(set_dir: Path, work: Path) -> None:
    seed_tasks(set_dir, work, *many("t", 4, tags=["a"]))
    (set_dir / "runs" / "broken").mkdir(parents=True)
    (set_dir / "runs" / "broken" / "manifest.json").write_text("{not json", encoding="utf-8")
    (set_dir / "runs" / "broken" / "trials.jsonl").write_text("garbage\n", encoding="utf-8")
    before = {p: b for p, b in snap(set_dir).items() if p.startswith("runs/")}
    r = split(set_dir, "0.5", "1")
    assert r.returncode == 0, r.stderr
    assert {p: b for p, b in snap(set_dir).items() if p.startswith("runs/")} == before


@pytest.mark.parametrize(
    "args",
    [
        ["--seed", "1", "--reason", "why"],
        ["--held-out", "0.5", "--reason", "why"],
        ["--held-out", "0.5", "--seed", "1"],
        ["--held-out", "abc", "--seed", "1", "--reason", "why"],
        ["--held-out", "-0.1", "--seed", "1", "--reason", "why"],
        ["--held-out", "1.5", "--seed", "1", "--reason", "why"],
        ["--held-out", "0.5", "--seed", "x", "--reason", "why"],
    ],
)
def test_split_bad_input_exits_2_and_changes_nothing(
    set_dir: Path, work: Path, args: list[str]
) -> None:
    seed_tasks(set_dir, work, *many("t", 4, tags=["a"]))
    assert split(set_dir, "0", "1").returncode == 0  # the command exists
    before = snap(set_dir)
    r = cli("tasks", "split", *args, "--set", set_dir)
    assert r.returncode == 2
    assert r.stderr.strip() != ""
    assert snap(set_dir) == before


def test_metrics_splits_follow_a_later_split(tmp_path: Path, set_dir: Path, work: Path) -> None:
    seed_tasks(set_dir, work, *many("a", 4, tags=["a"]), *many("b", 4, tags=["b"]))
    planned_run(tmp_path, set_dir, "r1", {t: ["pass", "fail"] for t in splits_of(set_dir)}, k=2)
    assert split(set_dir, "0.5", "3").returncode == 0
    held = held_out_ids(set_dir)
    assert len(held) == 4
    r = cli("metrics", "r1", "--json", "--include-held-out", "--set", set_dir)
    assert r.returncode == 0, r.stderr
    out = r.json()["splits"]
    assert out["regression"]["tasks"] == 0
    for name, ids in (("held_out", held), ("tune", set(splits_of(set_dir)) - held)):
        block = out[name]
        assert block["tasks"] == 4
        assert block["graded"] == 8
        assert block["passed"] == 4
        assert {t["task_id"] for t in block["per_task"]} == ids


# ------------------------------------------------------------ tasks health


def strings_in(node: Any) -> set[str]:
    if isinstance(node, str):
        return {node}
    if isinstance(node, dict):
        return set().union(*(strings_in(k) | strings_in(v) for k, v in node.items()), set())
    if isinstance(node, list):
        return set().union(*(strings_in(v) for v in node), set())
    return set()


def flags_of(node: Any, task_id: str, path: tuple[str, ...] = ()) -> set[str]:
    """Flags tied to `task_id` anywhere in the JSON: the flag is a key above a list that holds
    the id, or a string next to the id in one entry, or inside the value of the id's own key."""
    found: set[str] = set()
    if isinstance(node, dict):
        if task_id in node.values():
            found |= strings_in(node) & FLAGS
        if task_id in node:
            found |= strings_in(node[task_id]) & FLAGS
        for k, v in node.items():
            found |= flags_of(v, task_id, (*path, k))
    elif isinstance(node, list):
        if task_id in node:
            found |= set(path) & FLAGS
        for v in node:
            found |= flags_of(v, task_id, path)
    return found


def health(set_dir: Path, *extra: str) -> Any:
    r = cli("tasks", "health", "--json", "--set", set_dir, *extra)
    assert r.returncode == 0, r.stderr
    return r.json()


def outcomes(passes: int, graded: int, errors: int = 0) -> list[str]:
    return ["pass"] * passes + ["fail"] * (graded - passes) + ["error"] * errors


def test_health_flags_from_two_runs(tmp_path: Path, set_dir: Path, work: Path) -> None:
    ids = ["p-always", "f-always", "h-lo", "h-hi", "h-mid", "n-lo", "n-hi", "n-few"]
    seed_tasks(set_dir, work, *[make_task(i) for i in ids])
    seed_tasks(set_dir, work, make_task("z-never", split="held_out"))
    # Two runs of k=5. Totals over the two runs (10 graded unless said otherwise):
    #   p-always 10/10, f-always 0/10, h-lo 3/10, h-hi 7/10, h-mid 5/10, n-lo 2/10, n-hi 8/10,
    #   n-few 1/3 (two runs leave only 3 graded trials).
    r1 = {
        "p-always": outcomes(5, 5),
        "f-always": outcomes(0, 5),
        "h-lo": outcomes(2, 5),
        "h-hi": outcomes(4, 5),
        "h-mid": outcomes(3, 5),
        "n-lo": outcomes(1, 5),
        "n-hi": outcomes(5, 5),
        "n-few": ["pass", "fail", "error", "error", "error"],
    }
    r2 = {
        "p-always": outcomes(5, 5),
        "f-always": outcomes(0, 5),
        "h-lo": outcomes(1, 5),
        "h-hi": outcomes(3, 5),
        "h-mid": outcomes(2, 5),
        "n-lo": outcomes(1, 5),
        "n-hi": outcomes(3, 5),
        "n-few": ["fail", "error", "error", "error", "error"],
    }
    planned_run(tmp_path, set_dir, "r1", r1, k=5, extra=("--split", "tune"))
    planned_run(tmp_path, set_dir, "r2", r2, k=5, extra=("--split", "tune"))
    before = snap(set_dir)
    out = health(set_dir, "--include-held-out")  # z-never is held out (SPEC 20.2)
    assert snap(set_dir) == before  # health only reads
    expected = {
        "p-always": {"always_pass"},
        "f-always": {"always_fail"},
        "h-lo": {"half_pass"},
        "h-hi": {"half_pass"},
        "h-mid": {"half_pass"},
        "n-lo": set(),
        "n-hi": set(),
        "n-few": set(),
        "z-never": {"never_run"},
    }
    got = {tid: flags_of(out, tid) for tid in expected}
    assert got == expected


def test_health_half_pass_needs_four_graded_trials_exactly(
    tmp_path: Path, set_dir: Path, work: Path
) -> None:
    seed_tasks(set_dir, work, make_task("h-four"))
    planned_run(tmp_path, set_dir, "r1", {"h-four": ["pass", "fail"]}, k=2)
    planned_run(tmp_path, set_dir, "r2", {"h-four": ["pass", "fail"]}, k=2)
    assert flags_of(health(set_dir), "h-four") == {"half_pass"}


def test_health_always_pass_needs_two_runs(tmp_path: Path, set_dir: Path, work: Path) -> None:
    seed_tasks(set_dir, work, make_task("p1"), make_task("p2"))
    planned_run(tmp_path, set_dir, "r1", {"p1": ["pass", "pass"], "p2": ["pass", "pass"]}, k=2)
    out = health(set_dir)
    assert "always_pass" not in flags_of(out, "p1")
    assert "always_pass" not in flags_of(out, "p2")
    planned_run(tmp_path, set_dir, "r2", {"p1": ["pass", "pass"], "p2": ["pass", "pass"]}, k=2)
    out = health(set_dir)
    assert "always_pass" in flags_of(out, "p1")
    assert "always_pass" in flags_of(out, "p2")


def test_health_with_no_runs_marks_every_active_task_never_run(set_dir: Path, work: Path) -> None:
    seed_tasks(set_dir, work, make_task("a1"), make_task("a2", split="held_out"))
    out = health(set_dir, "--include-held-out")
    assert flags_of(out, "a1") == {"never_run"}
    assert flags_of(out, "a2") == {"never_run"}


def test_health_ignores_runs_of_an_older_set_version(
    tmp_path: Path, set_dir: Path, work: Path
) -> None:
    seed_tasks(set_dir, work, make_task("p1"))
    planned_run(tmp_path, set_dir, "r1", {"p1": ["pass", "pass"]}, k=2)
    planned_run(tmp_path, set_dir, "r2", {"p1": ["pass", "pass"]}, k=2)
    assert flags_of(health(set_dir), "p1") == {"always_pass"}
    edited = write_json(work / "p1.edit.json", make_task("p1", tags=["changed"]))
    r = cli("tasks", "edit", edited, "--reason", "change", "--set", set_dir)
    assert r.returncode == 0, r.stderr
    assert flags_of(health(set_dir), "p1") == {"never_run"}


# ------------------------------------------------------------ tasks graduate


def graduate_fixture(tmp_path: Path, set_dir: Path, work: Path) -> None:
    seed_tasks(
        set_dir,
        work,
        make_task("ap-1"),
        make_task("ap-2"),
        make_task("ap-ho", split="held_out"),
        make_task("ap-reg", split="regression"),
        make_task("mix"),
        make_task("fail"),
    )
    plan = {
        "ap-1": ["pass", "pass"],
        "ap-2": ["pass", "pass"],
        "ap-ho": ["pass", "pass"],
        "ap-reg": ["pass", "pass"],
        "mix": ["pass", "fail"],
        "fail": ["fail", "fail"],
    }
    planned_run(tmp_path, set_dir, "r1", plan, k=2)
    planned_run(tmp_path, set_dir, "r2", plan, k=2)


def graduate(set_dir: Path, *extra: str) -> Any:
    return cli("tasks", "graduate", "--reason", "stable", *extra, "--set", set_dir)


def test_graduate_moves_only_always_pass_tune_tasks(
    tmp_path: Path, set_dir: Path, work: Path
) -> None:
    graduate_fixture(tmp_path, set_dir, work)
    flags = health(set_dir, "--include-held-out")
    for tid in ("ap-1", "ap-2", "ap-ho", "ap-reg"):
        assert "always_pass" in flags_of(flags, tid)
    before = stored_tasks(set_dir)
    version_before = listed_version(set_dir)
    lines_before = len(changelog(set_dir))
    r = graduate(set_dir)
    assert r.returncode == 0, r.stderr
    assert splits_of(set_dir) == {
        "ap-1": "regression",
        "ap-2": "regression",
        "ap-ho": "held_out",  # always_pass but not in tune: left alone
        "ap-reg": "regression",
        "mix": "tune",
        "fail": "tune",
    }
    after = stored_tasks(set_dir)
    for tid in before:
        assert {k: v for k, v in after[tid].items() if k != "split"} == {
            k: v for k, v in before[tid].items() if k != "split"
        }
    new = changelog(set_dir)[lines_before:]
    assert new
    assert all(line["action"] == "graduate" and line["reason"] == "stable" for line in new)
    version_after = listed_version(set_dir)
    assert version_after != version_before
    assert version_after == independent_set_version(set_dir)
    assert new[0]["set_version_before"] == version_before
    assert new[-1]["set_version_after"] == version_after


def test_metrics_splits_show_graduated_tasks(tmp_path: Path, set_dir: Path, work: Path) -> None:
    graduate_fixture(tmp_path, set_dir, work)
    assert graduate(set_dir).returncode == 0
    r = cli("metrics", "r1", "--json", "--include-held-out", "--set", set_dir)
    assert r.returncode == 0, r.stderr
    out = r.json()["splits"]
    assert {t["task_id"] for t in out["regression"]["per_task"]} == {"ap-1", "ap-2", "ap-reg"}
    assert {t["task_id"] for t in out["held_out"]["per_task"]} == {"ap-ho"}
    assert {t["task_id"] for t in out["tune"]["per_task"]} == {"mix", "fail"}


def test_graduate_with_one_run_moves_nothing(tmp_path: Path, set_dir: Path, work: Path) -> None:
    seed_tasks(set_dir, work, make_task("p1"), make_task("p2"))
    planned_run(tmp_path, set_dir, "r1", {"p1": ["pass", "pass"], "p2": ["pass", "pass"]}, k=2)
    before = stored_tasks(set_dir)
    r = graduate(set_dir)
    assert "invalid choice" not in r.stderr
    assert "Traceback" not in r.stderr
    assert stored_tasks(set_dir) == before


def test_graduate_requires_a_reason(tmp_path: Path, set_dir: Path, work: Path) -> None:
    graduate_fixture(tmp_path, set_dir, work)
    before = snap(set_dir)
    r = cli("tasks", "graduate", "--set", set_dir)
    assert r.returncode == 2
    assert r.stderr.strip() != ""
    assert "invalid choice" not in r.stderr
    assert snap(set_dir) == before
    assert json.loads((set_dir / "tasks" / "ap-1.json").read_text())["split"] == "tune"
