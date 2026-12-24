"""Step 7 acceptance tests: `diff` and judge identity (SPEC section 11, "diff refuses...")."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest
from conftest import CliResult, cli, make_task, seed_tasks
from step7_support import judge_script, read_manifest, simple_run, write_lock


@pytest.fixture
def seeded(set_dir: Path, work: Path) -> Path:
    seed_tasks(set_dir, work, make_task("t1"), make_task("t2"))
    return set_dir


def run_ok(
    tmp_path: Path,
    set_dir: Path,
    run_id: str,
    *,
    judge: str | None = None,
    lock: Path | None = None,
) -> str:
    """Make a run and return its judge identity (or the word `none`)."""
    r = simple_run(tmp_path, set_dir, run_id, judge=judge, lock=lock)
    assert r.returncode == 0, r.stderr
    ref = read_manifest(set_dir, run_id)["sockets"]["judge"]
    return "none" if ref is None else str(ref["identity"])


def diff_json(set_dir: Path, a: str, b: str, *extra: str) -> CliResult:
    return cli("diff", a, b, "--json", "--set", set_dir, *extra)


def warnings_of(r: CliResult) -> list[str]:
    assert r.returncode == 0, r.stderr
    w: list[str] = r.json()["warnings"]
    return w


# ------------------------------------------------------------ refusal


def assert_refusal(r: CliResult, id_a: str, id_b: str) -> None:
    assert r.returncode == 2
    assert id_a in r.stderr
    assert id_b in r.stderr
    assert "rejudge" in r.stderr
    assert "--allow-judge-mismatch" in r.stderr
    assert "Traceback" not in r.stderr


def test_different_judge_commands_exit_2(tmp_path: Path, seeded: Path) -> None:
    ia = run_ok(tmp_path, seeded, "ra", judge=judge_script(tmp_path, "j1"))
    ib = run_ok(tmp_path, seeded, "rb", judge=judge_script(tmp_path, "j2"))
    assert ia != ib
    assert_refusal(cli("diff", "ra", "rb", "--set", seeded), ia, ib)
    assert_refusal(diff_json(seeded, "ra", "rb"), ia, ib)


def test_same_command_different_lock_exits_2(tmp_path: Path, seeded: Path) -> None:
    cmd = judge_script(tmp_path, "j")
    ia = run_ok(tmp_path, seeded, "ra", judge=cmd, lock=write_lock(tmp_path / "l1"))
    ib = run_ok(
        tmp_path, seeded, "rb", judge=cmd, lock=write_lock(tmp_path / "l2", model_version="9")
    )
    assert ia != ib
    assert_refusal(cli("diff", "ra", "rb", "--set", seeded), ia, ib)


def test_same_command_different_prompt_bytes_exits_2(tmp_path: Path, seeded: Path) -> None:
    cmd = judge_script(tmp_path, "j")
    ia = run_ok(tmp_path, seeded, "ra", judge=cmd, lock=write_lock(tmp_path / "l1"))
    ib = run_ok(
        tmp_path, seeded, "rb", judge=cmd, lock=write_lock(tmp_path / "l2", prompt_text="new\n")
    )
    assert_refusal(cli("diff", "ra", "rb", "--set", seeded), ia, ib)


def test_judge_in_a_none_in_b_exits_2_and_names_none(tmp_path: Path, seeded: Path) -> None:
    ia = run_ok(tmp_path, seeded, "ra", judge=judge_script(tmp_path, "j"))
    ib = run_ok(tmp_path, seeded, "rb")
    assert ib == "none"
    assert_refusal(cli("diff", "ra", "rb", "--set", seeded), ia, "none")


def test_none_in_a_judge_in_b_exits_2_and_names_none(tmp_path: Path, seeded: Path) -> None:
    ia = run_ok(tmp_path, seeded, "ra")
    ib = run_ok(tmp_path, seeded, "rb", judge=judge_script(tmp_path, "j"))
    assert_refusal(cli("diff", "ra", "rb", "--set", seeded), ia, ib)


# ------------------------------------------------------------ --allow-judge-mismatch


def test_allow_judge_mismatch_compares_with_warning_json(tmp_path: Path, seeded: Path) -> None:
    run_ok(tmp_path, seeded, "ra", judge=judge_script(tmp_path, "j1"))
    run_ok(tmp_path, seeded, "rb", judge=judge_script(tmp_path, "j2"))
    r = diff_json(seeded, "ra", "rb", "--allow-judge-mismatch")
    assert "judge_differs" in warnings_of(r)
    assert r.json()["shared_tasks"] == 2


def test_allow_judge_mismatch_text_output_shows_the_warning(tmp_path: Path, seeded: Path) -> None:
    run_ok(tmp_path, seeded, "ra", judge=judge_script(tmp_path, "j1"))
    run_ok(tmp_path, seeded, "rb")
    r = cli("diff", "ra", "rb", "--allow-judge-mismatch", "--set", seeded)
    assert r.returncode == 0, r.stderr
    assert "judge_differs" in r.stdout + r.stderr


def test_allow_judge_mismatch_also_works_for_a_lock_difference(
    tmp_path: Path, seeded: Path
) -> None:
    cmd = judge_script(tmp_path, "j")
    run_ok(tmp_path, seeded, "ra", judge=cmd, lock=write_lock(tmp_path / "l1"))
    run_ok(tmp_path, seeded, "rb", judge=cmd, lock=write_lock(tmp_path / "l2", model="other"))
    r = diff_json(seeded, "ra", "rb", "--allow-judge-mismatch")
    w = warnings_of(r)
    assert "judge_differs" in w
    assert "judge_unpinned" not in w  # both runs are locked


# ------------------------------------------------------------ noise floor


def test_save_noise_floor_with_different_judges_exits_2_and_stores_nothing(
    tmp_path: Path, seeded: Path
) -> None:
    run_ok(tmp_path, seeded, "ra", judge=judge_script(tmp_path, "j1"))
    run_ok(tmp_path, seeded, "rb", judge=judge_script(tmp_path, "j2"))
    for extra in ((), ("--allow-judge-mismatch",)):
        r = diff_json(seeded, "ra", "rb", "--save-noise-floor", *extra)
        assert r.returncode == 2, extra
        assert not (seeded / "noise_floor.json").exists()


def test_save_noise_floor_refusal_leaves_an_existing_file_alone(
    tmp_path: Path, seeded: Path
) -> None:
    j1 = judge_script(tmp_path, "j1")
    run_ok(tmp_path, seeded, "ra", judge=j1)
    run_ok(tmp_path, seeded, "rb", judge=j1)
    run_ok(tmp_path, seeded, "rc", judge=judge_script(tmp_path, "j2"))
    assert diff_json(seeded, "ra", "rb", "--save-noise-floor").returncode == 0
    path = seeded / "noise_floor.json"
    before = path.read_bytes()
    for extra in ((), ("--allow-judge-mismatch",)):
        r = diff_json(seeded, "ra", "rc", "--save-noise-floor", *extra)
        assert r.returncode == 2, extra
        assert path.read_bytes() == before


def test_save_noise_floor_with_the_same_judge_still_works(tmp_path: Path, seeded: Path) -> None:
    cmd = judge_script(tmp_path, "j")
    lock = write_lock(tmp_path / "lk")
    run_ok(tmp_path, seeded, "ra", judge=cmd, lock=lock)
    run_ok(tmp_path, seeded, "rb", judge=cmd, lock=lock)
    r = diff_json(seeded, "ra", "rb", "--save-noise-floor")
    assert r.returncode == 0, r.stderr
    assert (seeded / "noise_floor.json").exists()


# ------------------------------------------------------------ same judge


def test_same_judge_command_exits_0_without_judge_differs(tmp_path: Path, seeded: Path) -> None:
    cmd = judge_script(tmp_path, "j")
    run_ok(tmp_path, seeded, "ra", judge=cmd)
    run_ok(tmp_path, seeded, "rb", judge=cmd)
    r = diff_json(seeded, "ra", "rb")
    assert "judge_differs" not in warnings_of(r)


def test_same_lock_exits_0_without_judge_differs(tmp_path: Path, seeded: Path) -> None:
    cmd = judge_script(tmp_path, "j")
    run_ok(tmp_path, seeded, "ra", judge=cmd, lock=write_lock(tmp_path / "l1"))
    # An identical lock written in another directory: same fields, same prompt bytes.
    run_ok(tmp_path, seeded, "rb", judge=cmd, lock=write_lock(tmp_path / "l2"))
    r = diff_json(seeded, "ra", "rb")
    assert "judge_differs" not in warnings_of(r)


def test_no_judge_in_either_run_is_not_a_mismatch(tmp_path: Path, seeded: Path) -> None:
    run_ok(tmp_path, seeded, "ra")
    run_ok(tmp_path, seeded, "rb")
    r = cli("diff", "ra", "rb", "--set", seeded)
    assert r.returncode == 0, r.stderr
    assert warnings_of(diff_json(seeded, "ra", "rb")) == []


# ------------------------------------------------------------ judge_unpinned


def test_judge_unpinned_when_both_runs_use_an_unlocked_judge(tmp_path: Path, seeded: Path) -> None:
    cmd = judge_script(tmp_path, "j")
    run_ok(tmp_path, seeded, "ra", judge=cmd)
    run_ok(tmp_path, seeded, "rb", judge=cmd)
    w = warnings_of(diff_json(seeded, "ra", "rb"))
    assert "judge_unpinned" in w
    assert "judge_differs" not in w


def test_judge_unpinned_text_output(tmp_path: Path, seeded: Path) -> None:
    cmd = judge_script(tmp_path, "j")
    run_ok(tmp_path, seeded, "ra", judge=cmd)
    run_ok(tmp_path, seeded, "rb", judge=cmd)
    r = cli("diff", "ra", "rb", "--set", seeded)
    assert r.returncode == 0, r.stderr
    assert "judge_unpinned" in r.stdout + r.stderr


def test_judge_unpinned_when_only_one_run_is_unlocked(tmp_path: Path, seeded: Path) -> None:
    cmd = judge_script(tmp_path, "j")
    run_ok(tmp_path, seeded, "ra", judge=cmd, lock=write_lock(tmp_path / "lk"))
    run_ok(tmp_path, seeded, "rb", judge=cmd)
    r = diff_json(seeded, "ra", "rb", "--allow-judge-mismatch")
    w = warnings_of(r)
    assert "judge_unpinned" in w
    assert "judge_differs" in w


def test_no_judge_unpinned_when_both_judges_are_locked(tmp_path: Path, seeded: Path) -> None:
    cmd = judge_script(tmp_path, "j")
    lock = write_lock(tmp_path / "lk")
    run_ok(tmp_path, seeded, "ra", judge=cmd, lock=lock)
    run_ok(tmp_path, seeded, "rb", judge=cmd, lock=lock)
    assert warnings_of(diff_json(seeded, "ra", "rb")) == []


def test_no_judge_unpinned_when_neither_run_has_a_judge(tmp_path: Path, seeded: Path) -> None:
    run_ok(tmp_path, seeded, "ra")
    run_ok(tmp_path, seeded, "rb")
    assert "judge_unpinned" not in warnings_of(diff_json(seeded, "ra", "rb"))


def test_judge_unpinned_ignores_a_run_with_no_judge_when_the_other_is_locked(
    tmp_path: Path, seeded: Path
) -> None:
    # The only judge present is locked, so nothing is unpinned; the mismatch needs the flag.
    run_ok(
        tmp_path, seeded, "ra", judge=judge_script(tmp_path, "j"), lock=write_lock(tmp_path / "lk")
    )
    run_ok(tmp_path, seeded, "rb")
    w = warnings_of(diff_json(seeded, "ra", "rb", "--allow-judge-mismatch"))
    assert "judge_differs" in w
    assert "judge_unpinned" not in w


def test_warnings_stay_a_list_of_codes(tmp_path: Path, seeded: Path) -> None:
    cmd = judge_script(tmp_path, "j")
    run_ok(tmp_path, seeded, "ra", judge=cmd)
    run_ok(tmp_path, seeded, "rb", judge=cmd)
    data: dict[str, Any] = diff_json(seeded, "ra", "rb").json()
    assert all(isinstance(x, str) for x in data["warnings"])
