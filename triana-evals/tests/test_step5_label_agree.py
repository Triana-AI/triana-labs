"""Step 5 acceptance tests: `label` and `agree` (SPEC sections 3, 4, 6).

SPEC does not fix the output shape of `agree`, so the tests look for the four counts of one check
id anywhere inside the `--json` object (or on the check's line in text output) instead of at fixed
key names. The counts of each check are chosen to be different from each other where possible.
"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import pytest
from conftest import (
    SCHEMA,
    agent_command,
    cli,
    files_under,
    make_check,
    make_task,
    planned_run,
    read_jsonl,
    scripted_agent,
    seed_tasks,
    write_json,
)

TS = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
LABEL_FIELDS = {"schema", "target", "check_id", "grade", "who", "time", "check_sha"}  # SPEC s12


def label(set_dir: Path, target: str, check_id: str, grade: str, who: str = "rater-1") -> Any:
    return cli("label", target, check_id, grade, "--who", who, "--set", set_dir)


def labels(set_dir: Path) -> list[dict[str, Any]]:
    return read_jsonl(set_dir / "labels.jsonl")


def one_run(tmp_path: Path, set_dir: Path, work: Path) -> None:
    seed_tasks(set_dir, work, make_task("t"))
    planned_run(tmp_path, set_dir, "r1", {"t": ["pass", "fail"]})


# ------------------------------------------------------------ label


def test_label_writes_one_line_in_spec_shape(tmp_path: Path, set_dir: Path, work: Path) -> None:
    one_run(tmp_path, set_dir, work)
    before = files_under(set_dir)
    r = label(set_dir, "r1/t/0", "c1", "pass", who="alice")
    assert r.returncode == 0, r.stderr
    rows = labels(set_dir)
    assert len(rows) == 1
    row = rows[0]
    assert set(row) == LABEL_FIELDS
    assert row["schema"] == SCHEMA
    assert row["target"] == "r1/t/0"
    assert row["check_id"] == "c1"
    assert row["grade"] == "pass"
    assert row["who"] == "alice"
    assert TS.match(row["time"])
    # Only the labels file is new.
    assert sorted(set(files_under(set_dir)) - set(before)) == ["labels.jsonl"]
    text = (set_dir / "labels.jsonl").read_text(encoding="utf-8")
    assert text.endswith("\n")


def test_label_for_a_trace_target(set_dir: Path) -> None:
    r = label(set_dir, "trace:tr-1", "polite", "fail", who="bob")
    assert r.returncode == 0, r.stderr
    rows = labels(set_dir)
    assert len(rows) == 1
    assert rows[0]["target"] == "trace:tr-1"
    assert rows[0]["check_id"] == "polite"
    assert rows[0]["grade"] == "fail"
    assert rows[0]["who"] == "bob"


def test_repeated_label_for_same_target_is_appended(
    tmp_path: Path, set_dir: Path, work: Path
) -> None:
    one_run(tmp_path, set_dir, work)
    assert label(set_dir, "r1/t/0", "c1", "pass").returncode == 0
    first = (set_dir / "labels.jsonl").read_bytes()
    assert label(set_dir, "r1/t/0", "c1", "fail", who="rater-2").returncode == 0
    rows = labels(set_dir)
    assert [(r["grade"], r["who"]) for r in rows] == [("pass", "rater-1"), ("fail", "rater-2")]
    # Append-only: the first line is untouched.
    assert (set_dir / "labels.jsonl").read_bytes().startswith(first)


@pytest.mark.parametrize("grade", ["maybe", "yes", "1", ""])
def test_label_rejects_other_grades(tmp_path: Path, set_dir: Path, work: Path, grade: str) -> None:
    one_run(tmp_path, set_dir, work)
    assert label(set_dir, "r1/t/1", "c1", "fail").returncode == 0  # the command exists
    r = label(set_dir, "r1/t/0", "c1", grade)
    assert r.returncode == 2
    assert r.stderr.strip() != ""
    assert "invalid choice" not in r.stderr
    assert len(labels(set_dir)) == 1


@pytest.mark.parametrize("target", ["garbage", "r1/t", "r1/t/x", "trace:"])
def test_label_rejects_malformed_targets(
    tmp_path: Path, set_dir: Path, work: Path, target: str
) -> None:
    one_run(tmp_path, set_dir, work)
    assert label(set_dir, "r1/t/1", "c1", "fail").returncode == 0  # the command exists
    r = label(set_dir, target, "c1", "pass")
    assert r.returncode == 2
    assert "invalid choice" not in r.stderr
    assert len(labels(set_dir)) == 1


def test_label_requires_who(tmp_path: Path, set_dir: Path, work: Path) -> None:
    one_run(tmp_path, set_dir, work)
    assert label(set_dir, "r1/t/1", "c1", "fail").returncode == 0  # the command exists
    r = cli("label", "r1/t/0", "c1", "pass", "--set", set_dir)
    assert r.returncode == 2
    assert "invalid choice" not in r.stderr
    assert len(labels(set_dir)) == 1


# ------------------------------------------------------------ agree on a run


def int_values(node: Any) -> list[int]:
    """Every integer (not bool) anywhere inside a JSON value."""
    out: list[int] = []
    if isinstance(node, bool):
        return out
    if isinstance(node, int):
        out.append(node)
    elif isinstance(node, dict):
        for v in node.values():
            out += int_values(v)
    elif isinstance(node, list):
        for v in node:
            out += int_values(v)
    return out


def entries_for(node: Any, check_id: str) -> list[Any]:
    """The JSON values that describe `check_id`: a dict holding it as a value, or its own key."""
    found: list[Any] = []
    if isinstance(node, dict):
        if check_id in node.values():
            found.append(node)
        if check_id in node:
            found.append(node[check_id])
        for v in node.values():
            found += entries_for(v, check_id)
    elif isinstance(node, list):
        for v in node:
            found += entries_for(v, check_id)
    return found


def assert_counts(out: Any, check_id: str, counts: list[int]) -> None:
    """Assert the four counts of a check appear together in its entry."""
    entries = entries_for(out, check_id)
    assert entries, f"no entry for check {check_id!r} in {out!r}"
    assert any(set(counts) <= set(int_values(e)) for e in entries), (counts, entries)


# One task, two checks, eight trials. Replies decide each check result:
#   polite  = contains "sorry"    refunds = contains "refund"
#   trial:  0 "sorry refund"  1 "sorry"  2 "sorry"  3-6 "nope"  7 "sorry" (never labelled)
REPLIES = {
    "t/0": "sorry refund",
    "t/1": "sorry",
    "t/2": "sorry",
    "t/3": "nope",
    "t/4": "nope",
    "t/5": "nope",
    "t/6": "nope",
    "t/7": "sorry",
}
# (trial, human grade) per check. Check result in comments.
POLITE_LABELS = [
    (0, "pass"),  # check pass  -> agree
    (1, "pass"),  # check pass  -> agree
    (2, "fail"),  # check pass, human fail -> error kind 2
    (3, "fail"),  # check fail  -> agree
    (4, "pass"),  # check fail, human pass -> error kind 1
    (5, "pass"),  # check fail, human pass -> error kind 1
    (6, "fail"),  # check fail  -> agree
]
REFUNDS_LABELS = [
    (0, "pass"),  # check pass -> agree
    (1, "fail"),  # check fail -> agree
    (2, "pass"),  # check fail, human pass -> error kind 1
]
# polite: labelled 7, agreements 4, check-failed-human-passed 2, check-passed-human-failed 1
# refunds: labelled 3, agreements 2, check-failed-human-passed 1, check-passed-human-failed 0


def agree_fixture(tmp_path: Path, set_dir: Path, work: Path) -> None:
    checks = [
        make_check("polite", "contains", value="sorry"),
        make_check("refunds", "contains", value="refund"),
    ]
    seed_tasks(set_dir, work, make_task("t", checks=checks))
    agent = scripted_agent(tmp_path, "agent-r1", REPLIES)
    r = cli(
        "run", "--agent", agent_command(agent), "--k", "8", "--label", "v1",
        "--run-id", "r1", "--set", set_dir,
    )  # fmt: skip
    assert r.returncode == 0, r.stderr
    for trial, grade in POLITE_LABELS:
        assert label(set_dir, f"r1/t/{trial}", "polite", grade).returncode == 0
    for trial, grade in REFUNDS_LABELS:
        assert label(set_dir, f"r1/t/{trial}", "refunds", grade).returncode == 0


def test_agree_counts_per_check_for_a_run(tmp_path: Path, set_dir: Path, work: Path) -> None:
    agree_fixture(tmp_path, set_dir, work)
    r = cli("agree", "--run", "r1", "--json", "--set", set_dir)
    assert r.returncode == 0, r.stderr
    out = r.json()
    assert_counts(out, "polite", [7, 4, 2, 1])
    assert_counts(out, "refunds", [3, 2, 1, 0])


def test_agree_text_output_has_the_counts_on_the_check_line(
    tmp_path: Path, set_dir: Path, work: Path
) -> None:
    agree_fixture(tmp_path, set_dir, work)
    r = cli("agree", "--run", "r1", "--set", set_dir)
    assert r.returncode == 0, r.stderr
    lines = [ln for ln in r.stdout.splitlines() if "polite" in ln]
    assert lines
    assert any(all(re.search(rf"\b{n}\b", ln) for n in (7, 4, 2, 1)) for ln in lines), r.stdout


def test_agree_run_filter_ignores_labels_of_other_runs(
    tmp_path: Path, set_dir: Path, work: Path
) -> None:
    agree_fixture(tmp_path, set_dir, work)
    agent = scripted_agent(tmp_path, "agent-r2", {}, default="sorry")
    r = cli(
        "run", "--agent", agent_command(agent), "--k", "1", "--label", "v1",
        "--run-id", "r2", "--set", set_dir,
    )  # fmt: skip
    assert r.returncode == 0, r.stderr
    # Check passes in r2; the human says fail: one labelled target, no agreement.
    assert label(set_dir, "r2/t/0", "polite", "fail").returncode == 0
    r1 = cli("agree", "--run", "r1", "--json", "--set", set_dir)
    assert r1.returncode == 0, r1.stderr
    assert_counts(r1.json(), "polite", [7, 4, 2, 1])
    r2 = cli("agree", "--run", "r2", "--json", "--set", set_dir)
    assert r2.returncode == 0, r2.stderr
    entries = entries_for(r2.json(), "polite")
    assert entries
    assert any(1 in int_values(e) and 7 not in int_values(e) for e in entries)


def test_agree_with_no_labels(tmp_path: Path, set_dir: Path, work: Path) -> None:
    one_run(tmp_path, set_dir, work)
    r = cli("agree", "--run", "r1", "--json", "--set", set_dir)
    assert r.returncode == 0, r.stderr
    assert isinstance(r.json(), dict)
    assert "Traceback" not in r.stderr
    t = cli("agree", "--run", "r1", "--set", set_dir)
    assert t.returncode == 0, t.stderr
    assert "Traceback" not in t.stderr


def test_agree_is_read_only(tmp_path: Path, set_dir: Path, work: Path) -> None:
    agree_fixture(tmp_path, set_dir, work)
    snap = {p: (set_dir / p).read_bytes() for p in files_under(set_dir)}
    r = cli("agree", "--run", "r1", "--json", "--set", set_dir)
    assert r.returncode == 0, r.stderr
    assert {p: (set_dir / p).read_bytes() for p in files_under(set_dir)} == snap


def test_agree_unknown_run_exits_2(set_dir: Path) -> None:
    r = cli("agree", "--run", "nope", "--set", set_dir)
    assert r.returncode == 2
    assert r.stderr.strip() != ""
    assert "invalid choice" not in r.stderr


# ------------------------------------------------------------ agree on grade-traces output


def test_agree_reads_grade_traces_output(tmp_path: Path, set_dir: Path) -> None:
    # Only traces that the file lists as failing are labelled, so the test does not depend on how
    # `agree` treats traces the file does not list.
    graded = {
        "schema": SCHEMA,
        "traces": 5,
        "checks": [
            {
                "id": "polite",
                "graded": 5,
                "failed": 3,
                "errors": 0,
                "failed_traces": ["tr1", "tr2", "tr3"],
            },
            {"id": "other", "graded": 5, "failed": 1, "errors": 0, "failed_traces": ["tr1"]},
        ],
        "overall": {"graded": 5, "failed": 3},
    }
    path = write_json(tmp_path / "graded.json", graded)
    assert label(set_dir, "trace:tr1", "polite", "fail").returncode == 0  # agree
    assert label(set_dir, "trace:tr2", "polite", "fail").returncode == 0  # agree
    assert label(set_dir, "trace:tr3", "polite", "pass").returncode == 0  # failed, human passed
    assert label(set_dir, "trace:tr1", "other", "pass").returncode == 0  # other check
    r = cli("agree", "--graded", path, "--json", "--set", set_dir)
    assert r.returncode == 0, r.stderr
    assert_counts(r.json(), "polite", [3, 2, 1, 0])
