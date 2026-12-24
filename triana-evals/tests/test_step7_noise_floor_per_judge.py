"""Step 7 correction tests: one noise floor per judge (SPEC section 11, last subsection)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import pytest
from conftest import CliResult, agent_command, cli, make_task, scripted_agent, seed_tasks
from step7_support import judge_script, read_manifest, write_lock
from step8_support import half_width

KEYS = {"value", "method", "run_a", "run_b", "time"}  # SPEC s12: noise floor method
HW_ONE = half_width([-1, 0, 0])  # one of three tasks flips from pass to fail
HW_TWO = half_width([-1, -1, 0])


@pytest.fixture
def seeded(set_dir: Path, work: Path) -> Path:
    seed_tasks(set_dir, work, make_task("t1"), make_task("t2"), make_task("t3"))
    return set_dir


def make_run(
    tmp_path: Path,
    set_dir: Path,
    run_id: str,
    *,
    failing: tuple[str, ...] = (),
    judge: str | None = None,
    lock: Path | None = None,
) -> str:
    """Run an agent that fails the listed tasks; return the judge identity (or `none`)."""
    replies = {f"{tid}/0": "nope" for tid in failing}
    agent = scripted_agent(tmp_path, f"agent-{run_id}", replies)
    args: list[str | Path] = [
        "run", "--agent", agent_command(agent), "--k", "1", "--label", "v1",
        "--run-id", run_id, "--set", set_dir,
    ]  # fmt: skip
    if judge is not None:
        args += ["--judge", judge]
    if lock is not None:
        args += ["--judge-lock", lock]
    r = cli(*args)
    assert r.returncode == 0, r.stderr
    ref = read_manifest(set_dir, run_id)["sockets"]["judge"]
    return "none" if ref is None else str(ref["identity"])


def pair(
    tmp_path: Path,
    set_dir: Path,
    prefix: str,
    failing: tuple[str, ...],
    *,
    judge: str | None = None,
    lock: Path | None = None,
) -> str:
    """Runs `<prefix>a` (all pass) and `<prefix>b` (`failing` fail); return the shared identity."""
    ia = make_run(tmp_path, set_dir, f"{prefix}a", judge=judge, lock=lock)
    ib = make_run(tmp_path, set_dir, f"{prefix}b", failing=failing, judge=judge, lock=lock)
    assert ia == ib
    return ia


def diff(set_dir: Path, a: str, b: str, *extra: str) -> dict[str, Any]:
    r: CliResult = cli("diff", a, b, "--json", "--set", set_dir, *extra)
    assert r.returncode == 0, r.stderr
    data: dict[str, Any] = r.json()
    return data


def set_version(set_dir: Path) -> str:
    v: str = cli("tasks", "list", "--json", "--set", set_dir).json()["set_version"]
    return v


def entries(set_dir: Path) -> dict[str, Any]:
    data = json.loads((set_dir / "noise_floor.json").read_text(encoding="utf-8"))
    out: dict[str, Any] = data["entries"]
    return out


def write_entries(set_dir: Path, values: dict[str, float]) -> None:
    body = {
        "schema": "triana-evals/1",
        "entries": {
            key: {
                "value": v,
                "method": "t_half_width",
                "run_a": "x",
                "run_b": "y",
                "time": "2026-01-01T00:00:00Z",
            }
            for key, v in values.items()
        },
    }
    (set_dir / "noise_floor.json").write_text(json.dumps(body), encoding="utf-8")


# ------------------------------------------------------------ saving: keys


def test_save_with_no_judge_uses_the_bare_set_version_key(tmp_path: Path, seeded: Path) -> None:
    pair(tmp_path, seeded, "n", ("t1",))
    assert diff(seeded, "na", "nb", "--save-noise-floor")["noise_floor_saved"]["replaced"] is False
    stored = entries(seeded)
    assert set(stored) == {set_version(seeded)}
    assert set(stored[set_version(seeded)]) == KEYS
    assert stored[set_version(seeded)]["value"] == pytest.approx(HW_ONE)


def test_save_with_a_judge_uses_set_version_and_identity_key(tmp_path: Path, seeded: Path) -> None:
    ident = pair(tmp_path, seeded, "x", ("t1",), judge=judge_script(tmp_path, "jx"))
    diff(seeded, "xa", "xb", "--save-noise-floor")
    stored = entries(seeded)
    key = f"{set_version(seeded)}:{ident}"
    assert set(stored) == {key}
    assert set(stored[key]) == KEYS
    assert stored[key]["value"] == pytest.approx(HW_ONE)
    assert stored[key]["run_a"] == "xa" and stored[key]["run_b"] == "xb"


def test_save_with_a_locked_judge_uses_the_identity_that_includes_the_lock(
    tmp_path: Path, seeded: Path
) -> None:
    cmd = judge_script(tmp_path, "jx")
    ident = pair(tmp_path, seeded, "x", ("t1",), judge=cmd, lock=write_lock(tmp_path / "lk"))
    diff(seeded, "xa", "xb", "--save-noise-floor")
    assert set(entries(seeded)) == {f"{set_version(seeded)}:{ident}"}


# ------------------------------------------------------------ saving: isolation


def test_saving_for_one_judge_leaves_other_entries_alone(tmp_path: Path, seeded: Path) -> None:
    ix = pair(tmp_path, seeded, "x", ("t1",), judge=judge_script(tmp_path, "jx"))
    iy = pair(tmp_path, seeded, "y", ("t1", "t2"), judge=judge_script(tmp_path, "jy"))
    pair(tmp_path, seeded, "n", ("t1", "t2", "t3"))
    sv = set_version(seeded)
    assert ix != iy
    diff(seeded, "na", "nb", "--save-noise-floor")
    diff(seeded, "xa", "xb", "--save-noise-floor")
    before_bare = entries(seeded)[sv]
    before_x = entries(seeded)[f"{sv}:{ix}"]
    diff(seeded, "ya", "yb", "--save-noise-floor")
    stored = entries(seeded)
    assert set(stored) == {sv, f"{sv}:{ix}", f"{sv}:{iy}"}
    assert stored[sv] == before_bare
    assert stored[f"{sv}:{ix}"] == before_x
    assert stored[f"{sv}:{iy}"]["value"] == pytest.approx(HW_TWO)
    assert before_bare["value"] == pytest.approx(0.0)
    assert before_x["value"] == pytest.approx(HW_ONE)


def test_replaced_is_per_key(tmp_path: Path, seeded: Path) -> None:
    pair(tmp_path, seeded, "x", ("t1",), judge=judge_script(tmp_path, "jx"))
    pair(tmp_path, seeded, "y", ("t1", "t2"), judge=judge_script(tmp_path, "jy"))
    first_x = diff(seeded, "xa", "xb", "--save-noise-floor")
    assert first_x["noise_floor_saved"] == {"value": pytest.approx(HW_ONE), "replaced": False}
    # Another key for the same set version exists, but this key is new.
    first_y = diff(seeded, "ya", "yb", "--save-noise-floor")
    assert first_y["noise_floor_saved"] == {"value": pytest.approx(HW_TWO), "replaced": False}
    # Same key again: replaced.
    again_x = diff(seeded, "xa", "xa", "--save-noise-floor")
    assert again_x["noise_floor_saved"] == {"value": pytest.approx(0.0), "replaced": True}
    assert len(entries(seeded)) == 2


def test_first_save_with_a_judge_when_a_bare_entry_exists_is_not_a_replacement(
    tmp_path: Path, seeded: Path
) -> None:
    pair(tmp_path, seeded, "n", ("t1",))
    pair(tmp_path, seeded, "x", ("t1", "t2"), judge=judge_script(tmp_path, "jx"))
    diff(seeded, "na", "nb", "--save-noise-floor")
    d = diff(seeded, "xa", "xb", "--save-noise-floor")
    assert d["noise_floor_saved"]["replaced"] is False
    assert entries(seeded)[set_version(seeded)]["value"] == pytest.approx(HW_ONE)


# ------------------------------------------------------------ reading


def test_diff_reads_the_floor_of_the_judge_the_runs_share(tmp_path: Path, seeded: Path) -> None:
    ix = pair(tmp_path, seeded, "x", ("t1",), judge=judge_script(tmp_path, "jx"))
    iy = pair(tmp_path, seeded, "y", ("t1",), judge=judge_script(tmp_path, "jy"))
    pair(tmp_path, seeded, "n", ("t1",))
    sv = set_version(seeded)
    write_entries(seeded, {f"{sv}:{ix}": 0.9, f"{sv}:{iy}": 0.05, sv: 0.2})
    # Every pair has paired mean -1/3.
    nx = diff(seeded, "xa", "xb")["noise_floor"]
    ny = diff(seeded, "ya", "yb")["noise_floor"]
    nn = diff(seeded, "na", "nb")["noise_floor"]
    assert nx["value"] == pytest.approx(0.9) and nx["verdict"] == "inside"
    assert ny["value"] == pytest.approx(0.05) and ny["verdict"] == "outside"
    assert nn["value"] == pytest.approx(0.2) and nn["verdict"] == "outside"


def test_save_then_read_round_trip_per_judge(tmp_path: Path, seeded: Path) -> None:
    pair(tmp_path, seeded, "x", ("t1",), judge=judge_script(tmp_path, "jx"))
    pair(tmp_path, seeded, "y", ("t1", "t2", "t3"), judge=judge_script(tmp_path, "jy"))
    diff(seeded, "xa", "xb", "--save-noise-floor")
    diff(seeded, "ya", "yb", "--save-noise-floor")
    assert diff(seeded, "xa", "xb")["noise_floor"] == {
        "value": pytest.approx(HW_ONE),
        "verdict": "inside",
    }
    # Every task flips, so the paired differences are all equal and the floor is 0.
    assert diff(seeded, "ya", "yb")["noise_floor"] == {
        "value": pytest.approx(0.0),
        "verdict": "outside",
    }


def test_floor_for_another_judge_is_not_used(tmp_path: Path, seeded: Path) -> None:
    ix = pair(tmp_path, seeded, "x", ("t1",), judge=judge_script(tmp_path, "jx"))
    pair(tmp_path, seeded, "y", ("t1",), judge=judge_script(tmp_path, "jy"))
    write_entries(seeded, {f"{set_version(seeded)}:{ix}": 0.9})
    nf = diff(seeded, "ya", "yb")["noise_floor"]
    assert nf["value"] is None
    assert nf["verdict"] == "unknown"


def test_no_judge_runs_do_not_read_a_judge_entry(tmp_path: Path, seeded: Path) -> None:
    ix = pair(tmp_path, seeded, "x", ("t1",), judge=judge_script(tmp_path, "jx"))
    pair(tmp_path, seeded, "n", ("t1",))
    write_entries(seeded, {f"{set_version(seeded)}:{ix}": 0.9})
    nf = diff(seeded, "na", "nb")["noise_floor"]
    assert nf["value"] is None
    assert nf["verdict"] == "unknown"


def test_unknown_when_no_entry_at_all(tmp_path: Path, seeded: Path) -> None:
    pair(tmp_path, seeded, "x", ("t1",), judge=judge_script(tmp_path, "jx"))
    nf = diff(seeded, "xa", "xb")["noise_floor"]
    assert nf == {"value": None, "verdict": "unknown"}


# ------------------------------------------------------------ judge mismatch


def test_allow_judge_mismatch_reads_unknown_even_when_floors_exist(
    tmp_path: Path, seeded: Path
) -> None:
    ix = make_run(tmp_path, seeded, "xa", judge=judge_script(tmp_path, "jx"))
    iy = make_run(tmp_path, seeded, "yb", failing=("t1",), judge=judge_script(tmp_path, "jy"))
    assert ix != iy
    sv = set_version(seeded)
    write_entries(seeded, {f"{sv}:{ix}": 0.9, f"{sv}:{iy}": 0.9, sv: 0.9})
    d = diff(seeded, "xa", "yb", "--allow-judge-mismatch")
    assert "judge_differs" in d["warnings"]
    assert d["noise_floor"] == {"value": None, "verdict": "unknown"}


def test_allow_judge_mismatch_judge_versus_none_reads_unknown(tmp_path: Path, seeded: Path) -> None:
    ix = make_run(tmp_path, seeded, "xa", judge=judge_script(tmp_path, "jx"))
    make_run(tmp_path, seeded, "nb", failing=("t1",))
    sv = set_version(seeded)
    write_entries(seeded, {f"{sv}:{ix}": 0.9, sv: 0.9})
    d = diff(seeded, "xa", "nb", "--allow-judge-mismatch")
    assert d["noise_floor"] == {"value": None, "verdict": "unknown"}


# ------------------------------------------------------------ old-style files


def test_old_bare_entry_applies_to_runs_without_a_judge(tmp_path: Path, seeded: Path) -> None:
    pair(tmp_path, seeded, "n", ("t1",))
    write_entries(seeded, {set_version(seeded): 0.9})
    nf = diff(seeded, "na", "nb")["noise_floor"]
    assert nf["value"] == pytest.approx(0.9)
    assert nf["verdict"] == "inside"


def test_old_bare_entry_reads_unknown_for_runs_with_a_judge(tmp_path: Path, seeded: Path) -> None:
    pair(tmp_path, seeded, "x", ("t1",), judge=judge_script(tmp_path, "jx"))
    pair(
        tmp_path,
        seeded,
        "l",
        ("t1",),
        judge=judge_script(tmp_path, "jl"),
        lock=write_lock(tmp_path),
    )
    write_entries(seeded, {set_version(seeded): 0.9})
    for a, b in (("xa", "xb"), ("la", "lb")):
        nf = diff(seeded, a, b)["noise_floor"]
        assert nf == {"value": None, "verdict": "unknown"}, a


def test_saving_for_a_judge_keeps_an_old_bare_entry(tmp_path: Path, seeded: Path) -> None:
    ix = pair(tmp_path, seeded, "x", ("t1",), judge=judge_script(tmp_path, "jx"))
    sv = set_version(seeded)
    write_entries(seeded, {sv: 0.9})
    d = diff(seeded, "xa", "xb", "--save-noise-floor")
    assert d["noise_floor_saved"]["replaced"] is False
    stored = entries(seeded)
    assert set(stored) == {sv, f"{sv}:{ix}"}
    assert stored[sv]["value"] == pytest.approx(0.9)
