"""Step 9 acceptance tests: `dashboard` (SPEC section 13.1).

The page itself is drawn by inline script and is not tested beyond the four section ids. The data
element is the contract. Runs are hand-built with the stub agent so every number is known.

Spec readings chosen: `noise_floor` lists every stored entry of the set; the totals in a run
cover every split (held out and retired tasks included); a run with no reported cost, latency or
judge call is not tested here (see test_step9_time.py).
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
from conftest import (
    agent_command,
    cli,
    make_check,
    make_task,
    seed_tasks,
    snapshot,
    without_data_uris,
    write_agent,
)
from step9_support import (
    HELD,
    RUN_KEYS,
    SET_KEYS,
    TIME_KEYS,
    World,
    build_world,
    dashboard,
    data_of,
    parse_time,
    wilson,
)


@pytest.fixture(scope="module")
def world(tmp_path_factory: pytest.TempPathFactory) -> World:
    return build_world(tmp_path_factory.mktemp("world"))


@pytest.fixture(scope="module")
def built(world: World, tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, dict[str, Any]]:
    """The page and data for the world set, written once."""
    out = tmp_path_factory.mktemp("page") / "dash.html"
    r = dashboard("--set", world.set_dir, "--out", out, "--title", "My title")
    assert r.returncode == 0, r.stderr
    return out, data_of(out)


def runs_by_id(data: dict[str, Any]) -> dict[str, dict[str, Any]]:
    return {r["run_id"]: r for r in data["sets"][0]["runs"]}


# ------------------------------------------------------------ arguments and refusals


def test_set_is_required(tmp_path: Path) -> None:
    out = tmp_path / "d.html"
    assert dashboard("--out", out).returncode == 2
    assert not out.exists()


def test_out_is_required(set_dir: Path) -> None:
    assert dashboard("--set", set_dir).returncode == 2


def test_missing_set_directory_exits_2(tmp_path: Path) -> None:
    out = tmp_path / "d.html"
    r = dashboard("--set", tmp_path / "nope", "--out", out)
    assert r.returncode == 2
    assert r.stderr.strip() != ""
    assert "Traceback" not in r.stderr
    assert not out.exists()


def test_existing_out_is_refused_and_left_alone(set_dir: Path, tmp_path: Path) -> None:
    out = tmp_path / "d.html"
    out.write_text("keep me", encoding="utf-8")
    r = dashboard("--set", set_dir, "--out", out)
    assert r.returncode == 2
    assert out.read_text(encoding="utf-8") == "keep me"


def test_force_replaces_an_existing_out(set_dir: Path, tmp_path: Path) -> None:
    out = tmp_path / "d.html"
    out.write_text("old", encoding="utf-8")
    r = dashboard("--set", set_dir, "--out", out, "--force")
    assert r.returncode == 0, r.stderr
    assert "triana-evals-data" in out.read_text(encoding="utf-8")


def test_duplicate_display_names_exit_2(tmp_path: Path) -> None:
    a, b = tmp_path / "one" / "same", tmp_path / "two" / "same"
    a.mkdir(parents=True)
    b.mkdir(parents=True)
    out = tmp_path / "d.html"
    r = dashboard("--set", a, "--set", b, "--out", out)
    assert r.returncode == 2
    assert not out.exists()


def test_duplicate_explicit_names_exit_2(tmp_path: Path) -> None:
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir()
    b.mkdir()
    out = tmp_path / "d.html"
    r = dashboard("--set", f"x={a}", "--set", f"x={b}", "--out", out)
    assert r.returncode == 2
    assert not out.exists()


def test_explicit_name_clashing_with_a_base_name_exits_2(tmp_path: Path) -> None:
    a, b = tmp_path / "a", tmp_path / "b"
    a.mkdir()
    b.mkdir()
    out = tmp_path / "d.html"
    r = dashboard("--set", a, "--set", f"a={b}", "--out", out)
    assert r.returncode == 2


def test_dashboard_changes_nothing_in_the_set(world: World, tmp_path: Path) -> None:
    before = snapshot(world.set_dir)
    out = tmp_path / "d.html"
    assert dashboard("--set", world.set_dir, "--out", out).returncode == 0
    assert snapshot(world.set_dir) == before


# ------------------------------------------------------------ the file


def test_text_output_line(world: World, tmp_path: Path) -> None:
    out = tmp_path / "d.html"
    r = dashboard("--set", world.set_dir, "--out", out)
    assert r.returncode == 0, r.stderr
    assert f"wrote dashboard for 1 set(s), 2 run(s) to {out}" in r.stdout


def test_json_flag_prints_the_embedded_object(world: World, tmp_path: Path) -> None:
    out = tmp_path / "d.html"
    r = dashboard("--set", world.set_dir, "--out", out, "--json")
    assert r.returncode == 0, r.stderr
    assert out.is_file()
    assert r.json() == data_of(out)


def test_file_is_self_contained(built: tuple[Path, dict[str, Any]]) -> None:
    text = built[0].read_text(encoding="utf-8")
    assert "http://" not in text
    assert "https://" not in text
    assert not re.search(r"<script[^>]*\bsrc\s*=", text, re.IGNORECASE)
    assert not re.search(r"<link\b(?![^>]*\brel\s*=\s*[\"']?icon)", text, re.IGNORECASE)
    assert "@import" not in text


def test_data_element_appears_once_and_sections_exist(
    built: tuple[Path, dict[str, Any]],
) -> None:
    text = built[0].read_text(encoding="utf-8")
    assert text.count('id="triana-evals-data"') == 1
    for section in ("summary", "runs", "time", "grid"):
        assert f'id="{section}"' in text


# ------------------------------------------------------------ the data object


def test_top_level_fields(built: tuple[Path, dict[str, Any]]) -> None:
    data = built[1]
    assert set(data) == {"schema", "title", "generated_at", "sets", "agents"}
    assert data["schema"] == "triana-evals/1"
    assert data["title"] == "My title"
    parse_time(data["generated_at"])
    assert len(data["sets"]) == 1


def test_set_fields_and_task_counts(world: World, built: tuple[Path, dict[str, Any]]) -> None:
    s = built[1]["sets"][0]
    assert set(s) == SET_KEYS
    assert s["name"] == "world"
    assert s["set_version"] == world.new_version
    assert s["tasks"] == {"tune": 1, "held_out": 1, "regression": 1, "retired": 1}


def test_runs_are_ordered_by_started_at_oldest_first(
    built: tuple[Path, dict[str, Any]],
) -> None:
    # r1 was created first but started later (the manifests were rewritten).
    assert [r["run_id"] for r in built[1]["sets"][0]["runs"]] == ["r2", "r1"]


def test_run_fields_for_the_complete_run(world: World, built: tuple[Path, dict[str, Any]]) -> None:
    run = runs_by_id(built[1])["r1"]
    assert set(run) == RUN_KEYS
    assert run["agent_label"] == "v1"
    assert run["status"] == "complete"
    assert run["k"] == 2
    assert run["set_version"] == world.old_version
    assert run["judge_identity"] is None
    assert run["rejudged_from"] is None
    assert run["started_at"] == "2026-03-01T10:00:00Z"
    assert run["ended_at"] == "2026-03-01T10:00:07Z"
    assert run["wall_seconds"] == pytest.approx(7)
    # Counts cover every split together: tune-a 1, reg-b 2, held-out 0, retired task 2 passed.
    assert (run["graded"], run["passed"], run["errors"]) == (8, 5, 0)
    assert run["pass_rate"] == pytest.approx(5 / 8)
    assert run["interval"] == pytest.approx(wilson(5, 8))
    assert run["pass_at_k"] == pytest.approx(0.75)
    assert run["pass_hat_k"] == pytest.approx(0.5)
    assert run["cost_usd_total"] == pytest.approx(2.0)


def test_run_fields_for_the_run_with_errors_and_no_end_time(
    built: tuple[Path, dict[str, Any]],
) -> None:
    run = runs_by_id(built[1])["r2"]
    assert set(run) == RUN_KEYS
    assert run["ended_at"] is None
    assert run["wall_seconds"] is None
    # Errors are counted beside the grades, never inside them: 3 (task, trial) pairs errored.
    assert (run["graded"], run["passed"], run["errors"]) == (5, 4, 3)
    assert run["pass_rate"] == pytest.approx(0.8)
    assert run["interval"] == pytest.approx(wilson(4, 5))
    # reg-b and old-c have fewer than k graded trials and are left out of pass@k.
    assert run["pass_at_k"] == pytest.approx(1.0)
    assert run["pass_hat_k"] == pytest.approx(0.5)
    assert run["cost_usd_total"] == pytest.approx(2.5)


def test_run_numbers_agree_with_metrics(world: World, built: tuple[Path, dict[str, Any]]) -> None:
    for run_id, run in runs_by_id(built[1]).items():
        m = cli("metrics", run_id, "--json", "--set", world.set_dir).json()["overall"]
        assert run["graded"] == m["graded"]
        assert run["passed"] == m["passed"]
        assert run["errors"] == m["errors"]
        assert run["pass_rate"] == pytest.approx(m["mean_pass_rate"])
        assert run["interval"] == pytest.approx(m["wilson_trials"])
        assert run["pass_at_k"] == pytest.approx(m["pass_at_k"])
        assert run["pass_hat_k"] == pytest.approx(m["pass_hat_k"])


def test_time_object_has_its_fields(built: tuple[Path, dict[str, Any]]) -> None:
    for run in runs_by_id(built[1]).values():
        assert set(run["time"]) == TIME_KEYS


def test_noise_floor_entry(world: World, built: tuple[Path, dict[str, Any]]) -> None:
    stored = json.loads((world.set_dir / "noise_floor.json").read_text(encoding="utf-8"))
    ((key, entry),) = stored["entries"].items()
    assert key == world.old_version
    floors = built[1]["sets"][0]["noise_floor"]
    assert len(floors) == 1
    assert set(floors[0]) == {"key", "value", "method", "run_a", "run_b"}
    assert floors[0]["key"] == key
    assert floors[0]["value"] == pytest.approx(entry["value"])
    assert floors[0]["method"] == "t_half_width"
    assert {floors[0]["run_a"], floors[0]["run_b"]} == {"r1", "r2"}


def test_grid_lists_only_tune_and_regression_tasks(built: tuple[Path, dict[str, Any]]) -> None:
    grid = built[1]["sets"][0]["grid"]
    assert set(grid) == {"task_ids", "cells", "health", "tags"}
    assert sorted(grid["task_ids"]) == ["reg-b", "tune-a"]
    assert set(grid["cells"]) == {"r1", "r2"}
    assert grid["cells"]["r1"] == {
        "tune-a": {"graded": 2, "passed": 1, "errors": 0},
        "reg-b": {"graded": 2, "passed": 2, "errors": 0},
    }
    assert grid["cells"]["r2"] == {
        "tune-a": {"graded": 2, "passed": 2, "errors": 0},
        "reg-b": {"graded": 1, "passed": 1, "errors": 1},
    }


def test_held_out_task_never_appears_by_id(
    world: World, tmp_path: Path, built: tuple[Path, dict[str, Any]]
) -> None:
    assert HELD not in without_data_uris(built[0].read_text(encoding="utf-8"))
    out = tmp_path / "d.html"
    r = dashboard("--set", world.set_dir, "--out", out, "--json")
    assert HELD not in r.stdout
    # It is in the totals, though: the held-out task's two failures are in r1's 8 graded trials.
    assert runs_by_id(built[1])["r1"]["graded"] == 8


def test_retired_task_is_not_in_the_grid(built: tuple[Path, dict[str, Any]]) -> None:
    grid = built[1]["sets"][0]["grid"]
    assert "old-c" not in grid["task_ids"]
    for cells in grid["cells"].values():
        assert "old-c" not in cells


# ------------------------------------------------------------ privacy


def test_no_conversation_reply_reason_question_or_command_text(tmp_path: Path) -> None:
    set_dir, work = tmp_path / "s", tmp_path / "w"
    set_dir.mkdir()
    work.mkdir()
    task = make_task(
        "p1",
        conversation=[{"role": "user", "text": "ZQXCONV hello", "tool_calls": []}],
        checks=[
            make_check("c1", "contains", value="ZQXVALUE"),
            {"id": "j1", "kind": "judge", "scope": "reply", "question": "ZQXQUESTION?"},
        ],
    )
    seed_tasks(set_dir, work, task)
    agent = write_agent(
        tmp_path,
        "agent_zqxcmd",
        "print(json.dumps({'reply': 'ZQXREPLY', 'latency_ms': 5}))",
    )
    judge = write_agent(
        tmp_path,
        "judge_zqxcmd",
        "print(json.dumps({'grade': 'fail', 'reason': 'ZQXJREASON'}))",
    )
    r = cli(
        "run", "--agent", agent_command(agent), "--judge", agent_command(judge), "--k", "1",
        "--label", "v1", "--run-id", "pr", "--set", set_dir,
    )  # fmt: skip
    assert r.returncode == 0, r.stderr
    out = tmp_path / "d.html"
    shown = dashboard("--set", set_dir, "--out", out, "--json")
    assert shown.returncode == 0, shown.stderr
    for text in (without_data_uris(out.read_text(encoding="utf-8")), shown.stdout):
        assert "ZQX" not in text
        assert "zqxcmd" not in text
    assert data_of(out)["sets"][0]["runs"][0]["judge_identity"] is not None


# ------------------------------------------------------------ several sets


def test_two_sets_with_base_names_and_explicit_names(world: World, tmp_path: Path) -> None:
    other = tmp_path / "otherset"
    work = tmp_path / "w"
    other.mkdir()
    work.mkdir()
    seed_tasks(other, work, make_task("only"))
    out = tmp_path / "d.html"
    r = dashboard("--set", world.set_dir, "--set", f"Mine={other}", "--out", out)
    assert r.returncode == 0, r.stderr
    assert "wrote dashboard for 2 set(s), 2 run(s) to" in r.stdout
    sets = data_of(out)["sets"]
    assert [s["name"] for s in sets] == ["world", "Mine"]
    # A set with no runs is still shown, with an empty run list.
    assert sets[1]["runs"] == []
    assert sets[1]["grid"]["cells"] == {}
    assert sets[1]["tasks"] == {"tune": 1, "held_out": 0, "regression": 0, "retired": 0}
    assert set(sets[1]) == SET_KEYS


def test_set_directory_with_no_tasks_and_no_runs_is_shown(tmp_path: Path) -> None:
    empty = tmp_path / "empty"
    empty.mkdir()
    out = tmp_path / "d.html"
    r = dashboard("--set", empty, "--out", out)
    assert r.returncode == 0, r.stderr
    s = data_of(out)["sets"][0]
    assert s["name"] == "empty"
    assert s["runs"] == []
    assert s["tasks"] == {"tune": 0, "held_out": 0, "regression": 0, "retired": 0}
