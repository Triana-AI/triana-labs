"""Step 8 acceptance tests: `check_sha` on labels and stale labels in `agree` (SPEC section 12).

The expected `check_sha` is computed here from the check object as stored in `tasks/<id>.json`:
the first 12 hex characters of the SHA-256 of its canonical JSON (sorted keys, no whitespace).
"""

from __future__ import annotations

import copy
import json
import re
from pathlib import Path
from typing import Any

import pytest
from conftest import (
    SCHEMA,
    agent_command,
    cli,
    make_check,
    make_task,
    read_jsonl,
    scripted_agent,
    seed_tasks,
    stored_tasks,
    write_json,
)
from step7_support import canonical, sha12

POLITE = make_check("polite", "contains", value="sorry")
REFUNDS = make_check("refunds", "contains", value="refund")
TS = "2026-12-01T10:00:00Z"

# Check results: polite = trials 0, 1 pass, 2, 3 fail.  refunds = trials 0, 3 pass, 1, 2 fail.
REPLIES = {"t/0": "sorry refund", "t/1": "sorry", "t/2": "nope", "t/3": "nope refund"}


def expected_sha(set_dir: Path, task_id: str, check_id: str) -> str:
    task = stored_tasks(set_dir)[task_id]
    check = next(c for c in task["checks"] if c["id"] == check_id)
    return sha12(canonical(check))


def label(set_dir: Path, target: str, check_id: str, grade: str, who: str = "rita") -> Any:
    return cli("label", target, check_id, grade, "--who", who, "--set", set_dir)


def labels(set_dir: Path) -> list[dict[str, Any]]:
    return read_jsonl(set_dir / "labels.jsonl")


def write_labels(set_dir: Path, rows: list[dict[str, Any]]) -> None:
    lines = [json.dumps(r, sort_keys=True) for r in rows]
    (set_dir / "labels.jsonl").write_text("\n".join(lines) + "\n", encoding="utf-8")


def raw_label(
    target: str, check_id: str, grade: str, sha: Any = "absent", who: str = "rita"
) -> dict[str, Any]:
    row: dict[str, Any] = {
        "schema": SCHEMA,
        "target": target,
        "check_id": check_id,
        "grade": grade,
        "who": who,
        "time": TS,
    }
    if sha != "absent":
        row["check_sha"] = sha
    return row


@pytest.fixture
def fx(tmp_path: Path, set_dir: Path, work: Path) -> Path:
    """Task `t` with two checks and a finished run `r1` of four trials. Returns the set dir."""
    seed_tasks(set_dir, work, make_task("t", checks=[POLITE, REFUNDS]))
    agent = scripted_agent(tmp_path, "agent-r1", REPLIES)
    r = cli(
        "run", "--agent", agent_command(agent), "--k", "4", "--label", "v1",
        "--run-id", "r1", "--set", set_dir,
    )  # fmt: skip
    assert r.returncode == 0, r.stderr
    return set_dir


def edit_task(set_dir: Path, work: Path, mutate: Any) -> None:
    task = copy.deepcopy(stored_tasks(set_dir)["t"])
    mutate(task)
    f = write_json(work / "edit.json", task)
    r = cli("tasks", "edit", f, "--reason", "edit", "--set", set_dir)
    assert r.returncode == 0, r.stderr


def agree(set_dir: Path) -> dict[str, Any]:
    r = cli("agree", "--run", "r1", "--json", "--set", set_dir)
    assert r.returncode == 0, r.stderr
    out = r.json()
    assert isinstance(out, dict)
    return out


def entry(out: dict[str, Any], check_id: str) -> dict[str, Any]:
    found = [c for c in out["checks"] if c["id"] == check_id]
    assert len(found) == 1, out
    return found[0]


def counts(e: dict[str, Any]) -> tuple[int, int, int, int, int]:
    return (
        e["labelled"],
        e["agree"],
        e["check_fail_human_pass"],
        e["check_pass_human_fail"],
        e["stale"],
    )


def fill_labels(set_dir: Path) -> None:
    """polite: t/0 pass (agree), t/1 fail (check passed, human failed), t/2 pass (check failed,
    human passed). refunds: t/0 pass (agree), t/3 fail (check passed, human failed)."""
    for target, check_id, grade in [
        ("r1/t/0", "polite", "pass"),
        ("r1/t/1", "polite", "fail"),
        ("r1/t/2", "polite", "pass"),
        ("r1/t/0", "refunds", "pass"),
        ("r1/t/3", "refunds", "fail"),
    ]:
        assert label(set_dir, target, check_id, grade).returncode == 0


def edit_polite_value(task: dict[str, Any]) -> None:
    for c in task["checks"]:
        if c["id"] == "polite":
            c["value"] = "apologies"


# ------------------------------------------------------------ check_sha on write


def test_label_stores_the_sha_of_the_check_as_stored(fx: Path) -> None:
    assert label(fx, "r1/t/0", "polite", "pass").returncode == 0
    assert label(fx, "r1/t/0", "refunds", "pass").returncode == 0
    rows = labels(fx)
    assert [r["check_sha"] for r in rows] == [
        expected_sha(fx, "t", "polite"),
        expected_sha(fx, "t", "refunds"),
    ]
    assert rows[0]["check_sha"] != rows[1]["check_sha"]
    assert re.fullmatch(r"[0-9a-f]{12}", rows[0]["check_sha"])


def test_label_keeps_the_old_fields_and_adds_check_sha(fx: Path) -> None:
    assert label(fx, "r1/t/0", "polite", "pass", who="alice").returncode == 0
    row = labels(fx)[0]
    assert set(row) == {"schema", "target", "check_id", "grade", "who", "time", "check_sha"}
    assert (row["target"], row["check_id"], row["grade"], row["who"]) == (
        "r1/t/0",
        "polite",
        "pass",
        "alice",
    )


def test_label_sha_does_not_need_the_run_to_exist(fx: Path) -> None:
    assert label(fx, "ghost-run/t/5", "polite", "pass").returncode == 0
    assert labels(fx)[0]["check_sha"] == expected_sha(fx, "t", "polite")


def test_label_sha_is_null_for_a_trace_target(fx: Path) -> None:
    assert label(fx, "trace:t", "polite", "pass").returncode == 0
    assert labels(fx)[0]["check_sha"] is None


def test_label_sha_is_null_for_an_unknown_task(fx: Path) -> None:
    assert label(fx, "r1/ghost/0", "polite", "pass").returncode == 0
    assert labels(fx)[0]["check_sha"] is None


def test_label_sha_is_null_for_an_unknown_check(fx: Path) -> None:
    assert label(fx, "r1/t/0", "no-such-check", "pass").returncode == 0
    assert labels(fx)[0]["check_sha"] is None


def test_label_sha_is_null_when_the_set_is_empty(set_dir: Path) -> None:
    assert label(set_dir, "r1/t/0", "polite", "pass").returncode == 0
    row = labels(set_dir)[0]
    assert "check_sha" in row and row["check_sha"] is None


def test_label_sha_is_set_for_a_retired_task(fx: Path) -> None:
    assert cli("tasks", "retire", "t", "--reason", "old", "--set", fx).returncode == 0
    assert label(fx, "r1/t/0", "polite", "pass").returncode == 0
    assert labels(fx)[0]["check_sha"] == expected_sha(fx, "t", "polite")


def test_label_from_stores_the_sha_too(tmp_path: Path, fx: Path) -> None:
    def item(target: str, check_id: str) -> dict[str, Any]:
        return {
            "target": target,
            "check_id": check_id,
            "question": "Q?",
            "scope": "reply",
            "text": "some text",
            "grade": "pass",
        }

    sheet = {
        "schema": SCHEMA,
        "run_id": "r1",
        "seed": 0,
        "items": [item("r1/t/0", "polite"), item("r1/ghost/0", "polite")],
    }
    f = write_json(tmp_path / "sheet.json", sheet)
    r = cli("label", "--from", f, "--who", "rita", "--set", fx)
    assert r.returncode == 0, r.stderr
    rows = labels(fx)
    assert [x["check_sha"] for x in rows] == [expected_sha(fx, "t", "polite"), None]


def test_label_written_after_an_edit_carries_the_new_sha(fx: Path, work: Path) -> None:
    before = expected_sha(fx, "t", "polite")
    edit_task(fx, work, edit_polite_value)
    after = expected_sha(fx, "t", "polite")
    assert before != after
    assert label(fx, "r1/t/0", "polite", "pass").returncode == 0
    assert labels(fx)[0]["check_sha"] == after


# ------------------------------------------------------------ old label lines


def test_label_line_without_check_sha_still_loads(fx: Path) -> None:
    write_labels(
        fx,
        [
            raw_label("r1/t/0", "polite", "pass"),
            raw_label("r1/t/2", "polite", "pass"),
        ],
    )
    out = agree(fx)
    assert out["labels"] == 2
    assert counts(entry(out, "polite")) == (2, 1, 1, 0, 0)


def test_old_lines_are_never_stale_after_an_edit(fx: Path, work: Path) -> None:
    write_labels(fx, [raw_label("r1/t/0", "polite", "pass")])
    edit_task(fx, work, edit_polite_value)
    out = agree(fx)
    assert out["labels"] == 1
    assert counts(entry(out, "polite")) == (1, 1, 0, 0, 0)


def test_null_check_sha_is_never_stale(fx: Path, work: Path) -> None:
    write_labels(
        fx,
        [
            raw_label("r1/t/0", "polite", "pass", sha=None),
            raw_label("r1/t/1", "polite", "fail", sha=None),
        ],
    )
    edit_task(fx, work, edit_polite_value)
    assert cli("tasks", "retire", "t", "--reason", "old", "--set", fx).returncode == 0
    (fx / "tasks" / "t.json").unlink()
    out = agree(fx)
    assert out["labels"] == 2
    assert counts(entry(out, "polite")) == (2, 1, 0, 1, 0)


def test_trace_labels_are_never_stale(tmp_path: Path, set_dir: Path) -> None:
    graded = {
        "schema": SCHEMA,
        "traces": 4,
        "checks": [
            {"id": "polite", "graded": 4, "failed": 2, "errors": 0, "failed_traces": ["a", "b"]}
        ],
        "overall": {"graded": 4, "failed": 2},
    }
    path = write_json(tmp_path / "graded.json", graded)
    assert label(set_dir, "trace:a", "polite", "fail").returncode == 0  # agree
    assert label(set_dir, "trace:b", "polite", "pass").returncode == 0  # check failed, human passed
    r = cli("agree", "--graded", path, "--json", "--set", set_dir)
    assert r.returncode == 0, r.stderr
    out = r.json()
    assert out["labels"] == 2
    assert counts(entry(out, "polite")) == (2, 1, 1, 0, 0)


# ------------------------------------------------------------ stale after edits


def test_agree_output_shape_has_stale_per_check(fx: Path) -> None:
    fill_labels(fx)
    out = agree(fx)
    assert set(out) == {"labels", "checks"}
    for c in out["checks"]:
        assert set(c) == {
            "id",
            "labelled",
            "agree",
            "check_fail_human_pass",
            "check_pass_human_fail",
            "stale",
        }
        assert isinstance(c["stale"], int)
    assert [c["id"] for c in out["checks"]] == ["polite", "refunds"]


def test_fresh_labels_are_not_stale(fx: Path) -> None:
    fill_labels(fx)
    out = agree(fx)
    assert out["labels"] == 5
    assert counts(entry(out, "polite")) == (3, 1, 1, 1, 0)
    assert counts(entry(out, "refunds")) == (2, 1, 0, 1, 0)


def test_editing_the_check_makes_earlier_labels_stale(fx: Path, work: Path) -> None:
    fill_labels(fx)
    edit_task(fx, work, edit_polite_value)
    # One more label, written after the edit, so it is fresh. The check failed, the person agrees.
    assert label(fx, "r1/t/3", "polite", "fail").returncode == 0
    out = agree(fx)
    # The three labels given before the edit are stale and dropped; only the new one is counted.
    assert counts(entry(out, "polite")) == (1, 1, 0, 0, 3)
    assert counts(entry(out, "refunds")) == (2, 1, 0, 1, 0)
    assert out["labels"] == 3  # 1 polite + 2 refunds; the stale ones are not counted


def test_editing_a_different_check_leaves_labels_fresh(fx: Path, work: Path) -> None:
    fill_labels(fx)

    def edit_refunds(task: dict[str, Any]) -> None:
        for c in task["checks"]:
            if c["id"] == "refunds":
                c["value"] = "money back"

    edit_task(fx, work, edit_refunds)
    out = agree(fx)
    assert counts(entry(out, "polite")) == (3, 1, 1, 1, 0)
    assert counts(entry(out, "refunds")) == (0, 0, 0, 0, 2)
    assert out["labels"] == 3


def _tags(task: dict[str, Any]) -> None:
    task["tags"] = ["other", "tags"]


def _split(task: dict[str, Any]) -> None:
    task["split"] = "held_out"


def _conversation(task: dict[str, Any]) -> None:
    task["conversation"][-1]["text"] = "A completely different last message."


def _context(task: dict[str, Any]) -> None:
    task["context"] = {"user_id": "u-1"}


def _add_check(task: dict[str, Any]) -> None:
    task["checks"].append(make_check("extra", "contains", value="thanks"))


@pytest.mark.parametrize(
    "mutate", [_tags, _split, _conversation, _context, _add_check], ids=lambda f: f.__name__
)
def test_editing_another_field_of_the_task_leaves_labels_fresh(
    fx: Path, work: Path, mutate: Any
) -> None:
    fill_labels(fx)
    edit_task(fx, work, mutate)
    out = agree(fx)
    assert out["labels"] == 5
    assert counts(entry(out, "polite")) == (3, 1, 1, 1, 0)
    assert counts(entry(out, "refunds")) == (2, 1, 0, 1, 0)


def test_retiring_the_task_does_not_make_labels_stale(fx: Path) -> None:
    fill_labels(fx)
    assert cli("tasks", "retire", "t", "--reason", "old", "--set", fx).returncode == 0
    out = agree(fx)
    assert out["labels"] == 5
    assert counts(entry(out, "polite")) == (3, 1, 1, 1, 0)
    assert counts(entry(out, "refunds")) == (2, 1, 0, 1, 0)


def test_removing_the_check_from_the_task_makes_its_labels_stale(fx: Path, work: Path) -> None:
    fill_labels(fx)

    def drop_refunds(task: dict[str, Any]) -> None:
        task["checks"] = [c for c in task["checks"] if c["id"] != "refunds"]

    edit_task(fx, work, drop_refunds)
    out = agree(fx)
    assert counts(entry(out, "polite")) == (3, 1, 1, 1, 0)
    # A check whose labels are all stale still appears.
    assert counts(entry(out, "refunds")) == (0, 0, 0, 0, 2)
    assert out["labels"] == 3


def test_a_task_file_that_no_longer_exists_makes_labels_stale(fx: Path) -> None:
    fill_labels(fx)
    (fx / "tasks" / "t.json").unlink()
    out = agree(fx)
    assert out["labels"] == 0
    assert counts(entry(out, "polite")) == (0, 0, 0, 0, 3)
    assert counts(entry(out, "refunds")) == (0, 0, 0, 0, 2)


def test_a_check_with_only_stale_labels_still_appears(fx: Path, work: Path) -> None:
    assert label(fx, "r1/t/0", "polite", "pass").returncode == 0
    assert label(fx, "r1/t/1", "polite", "pass").returncode == 0
    edit_task(fx, work, edit_polite_value)
    out = agree(fx)
    assert out["labels"] == 0
    assert [c["id"] for c in out["checks"]] == ["polite"]
    assert counts(entry(out, "polite")) == (0, 0, 0, 0, 2)


def test_agree_does_not_write_anything_for_stale_labels(fx: Path, work: Path) -> None:
    fill_labels(fx)
    edit_task(fx, work, edit_polite_value)
    before = (fx / "labels.jsonl").read_bytes()
    agree(fx)
    assert (fx / "labels.jsonl").read_bytes() == before


# ------------------------------------------------------------ latest line wins first


def test_old_fresh_then_newer_stale_counts_as_stale(fx: Path) -> None:
    fresh = expected_sha(fx, "t", "polite")
    write_labels(
        fx,
        [
            raw_label("r1/t/0", "polite", "pass", sha=fresh),
            raw_label("r1/t/0", "polite", "fail", sha="000000000000"),
        ],
    )
    out = agree(fx)
    assert out["labels"] == 0
    # The pair counts once, as stale; the older fresh line is not used.
    assert counts(entry(out, "polite")) == (0, 0, 0, 0, 1)


def test_old_stale_then_newer_fresh_counts_as_the_fresh_label(fx: Path) -> None:
    fresh = expected_sha(fx, "t", "polite")
    write_labels(
        fx,
        [
            raw_label("r1/t/0", "polite", "fail", sha="000000000000"),
            raw_label("r1/t/0", "polite", "pass", sha=fresh),
        ],
    )
    out = agree(fx)
    assert out["labels"] == 1
    assert counts(entry(out, "polite")) == (1, 1, 0, 0, 0)


def test_two_fresh_lines_still_use_the_latest(fx: Path) -> None:
    fresh = expected_sha(fx, "t", "polite")
    write_labels(
        fx,
        [
            raw_label("r1/t/0", "polite", "fail", sha=fresh),
            raw_label("r1/t/0", "polite", "pass", sha=fresh),
        ],
    )
    out = agree(fx)
    assert out["labels"] == 1
    assert counts(entry(out, "polite")) == (1, 1, 0, 0, 0)


def test_relabelling_after_an_edit_replaces_the_stale_label(fx: Path, work: Path) -> None:
    assert label(fx, "r1/t/0", "polite", "pass").returncode == 0
    edit_task(fx, work, edit_polite_value)
    assert label(fx, "r1/t/0", "polite", "fail").returncode == 0  # check passed, human failed
    out = agree(fx)
    assert out["labels"] == 1
    assert counts(entry(out, "polite")) == (1, 0, 0, 1, 0)


# ------------------------------------------------------------ text output


def test_text_output_shows_the_stale_count(fx: Path, work: Path) -> None:
    fill_labels(fx)
    edit_task(fx, work, edit_polite_value)
    assert label(fx, "r1/t/3", "polite", "fail").returncode == 0
    r = cli("agree", "--run", "r1", "--set", fx)
    assert r.returncode == 0, r.stderr
    lines = [ln for ln in r.stdout.splitlines() if "polite" in ln]
    assert lines, r.stdout
    # Three stale labels: the line of the check contains `stale 3`.
    assert any(re.search(r"stale 3\b", ln) for ln in lines), r.stdout
