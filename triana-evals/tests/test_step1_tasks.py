"""Step 1 acceptance tests: tasks add / edit / retire / list (SPEC sections 3, 4, 6)."""

from __future__ import annotations

import hashlib
import itertools
import json
from pathlib import Path
from typing import Any

import pytest
from conftest import (
    SCHEMA,
    add_task,
    changelog,
    cli,
    make_check,
    make_task,
    snapshot,
    write_json,
)


def expected_set_version(set_dir: Path) -> str:
    """Independent implementation of the SPEC's set version definition."""
    tasks = []
    for p in sorted((set_dir / "tasks").glob("*.json")):
        t = json.loads(p.read_text(encoding="utf-8"))
        if t["status"] == "active":
            tasks.append(t)
    tasks.sort(key=lambda t: t["id"])
    text = "\n".join(json.dumps(t, sort_keys=True, separators=(",", ":")) for t in tasks)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def keys_sorted(obj: Any) -> bool:
    if isinstance(obj, dict):
        # json.loads keeps file order, so this checks the on-disk key order.
        return list(obj) == sorted(obj) and all(keys_sorted(v) for v in obj.values())
    if isinstance(obj, list):
        return all(keys_sorted(v) for v in obj)
    return True


def list_json(set_dir: Path, *extra: str) -> dict[str, Any]:
    r = cli("tasks", "list", "--json", "--set", set_dir, *extra)
    assert r.returncode == 0, r.stderr
    out = r.json()
    assert isinstance(out, dict)
    return out


def listed_ids(set_dir: Path, *extra: str) -> list[str]:
    return sorted(t["id"] for t in list_json(set_dir, *extra)["tasks"])


# ---------------------------------------------------------------- add


def test_add_valid_task_writes_file_and_changelog(set_dir: Path, work: Path) -> None:
    task = make_task("order-late", split="held_out")
    f = write_json(work / "t.json", task)
    r = cli("tasks", "add", f, "--reason", "first task", "--set", set_dir)
    assert r.returncode == 0, r.stderr

    stored_path = set_dir / "tasks" / "order-late.json"
    assert stored_path.exists()
    raw = stored_path.read_text(encoding="utf-8")
    assert raw.endswith("\n") and not raw.endswith("\n\n")
    stored = json.loads(raw)
    assert stored["schema"] == SCHEMA
    assert stored["id"] == "order-late"
    assert stored["split"] == "held_out"
    assert stored["conversation"] == task["conversation"]
    assert stored["checks"] == task["checks"]
    assert stored["tags"] == ["orders"]
    assert keys_sorted(stored)

    lines = changelog(set_dir)
    assert len(lines) == 1
    line = lines[0]
    assert line["schema"] == SCHEMA
    assert line["action"] == "add"
    assert line["task_id"] == "order-late"
    assert line["reason"] == "first task"
    assert isinstance(line["time"], str) and line["time"]
    assert line["set_version_before"] != line["set_version_after"]
    assert line["set_version_before"] == hashlib.sha256(b"").hexdigest()[:12]
    assert line["set_version_after"] == expected_set_version(set_dir)


def test_add_applies_defaults(set_dir: Path, work: Path) -> None:
    assert add_task(set_dir, work, make_task("defaults")).returncode == 0
    stored = json.loads((set_dir / "tasks" / "defaults.json").read_text(encoding="utf-8"))
    assert stored["split"] == "tune"
    assert stored["status"] == "active"


def test_add_scenario_task_is_accepted(set_dir: Path, work: Path) -> None:
    task: dict[str, Any] = {
        "schema": SCHEMA,
        "id": "scen",
        "kind": "scenario",
        "scenario": {"persona": "angry customer"},
        "checks": [make_check("c1", "max_turns", value=5)],
        "tags": [],
    }
    r = add_task(set_dir, work, task)
    assert r.returncode == 0, r.stderr
    assert (set_dir / "tasks" / "scen.json").exists()


# ---------------------------------------------------------------- refusals


def assert_refused_add(set_dir: Path, work: Path, task: dict[str, Any]) -> None:
    before = snapshot(set_dir)
    r = add_task(set_dir, work, task)
    assert r.returncode == 2, (r.stdout, r.stderr)
    assert snapshot(set_dir) == before


def test_add_duplicate_id_refused(set_dir: Path, work: Path) -> None:
    assert add_task(set_dir, work, make_task("dup")).returncode == 0
    assert_refused_add(set_dir, work, make_task("dup", tags=["other"]))
    assert len(changelog(set_dir)) == 1


def test_edit_unknown_id_refused(set_dir: Path, work: Path) -> None:
    before = snapshot(set_dir)
    f = write_json(work / "t.json", make_task("ghost"))
    r = cli("tasks", "edit", f, "--reason", "x", "--set", set_dir)
    assert r.returncode == 2
    assert snapshot(set_dir) == before


def test_retire_unknown_id_refused(set_dir: Path) -> None:
    before = snapshot(set_dir)
    r = cli("tasks", "retire", "ghost", "--reason", "x", "--set", set_dir)
    assert r.returncode == 2
    assert snapshot(set_dir) == before


BAD_TASKS: dict[str, dict[str, Any]] = {
    "unknown_field": make_task("bad", surprise=1),
    "wrong_schema": make_task("bad", schema="triana-evals/2"),
    "empty_checks": make_task("bad", checks=[]),
    "unknown_check_kind": make_task("bad", checks=[make_check("c1", "vibes", value="x")]),
    "last_message_assistant": make_task(
        "bad",
        conversation=[
            {"role": "user", "text": "hi", "tool_calls": []},
            {"role": "assistant", "text": "hello", "tool_calls": []},
        ],
    ),
    "invalid_split": make_task("bad", split="validation"),
    "duplicate_check_ids": make_task(
        "bad",
        checks=[
            make_check("same", "contains", value="a"),
            make_check("same", "not_contains", value="b"),
        ],
    ),
    "invalid_status": make_task("bad", status="deleted"),
    "invalid_kind": make_task("bad", kind="dialogue"),
}


@pytest.mark.parametrize("name", sorted(BAD_TASKS))
def test_add_invalid_task_refused(name: str, set_dir: Path, work: Path) -> None:
    assert_refused_add(set_dir, work, BAD_TASKS[name])


@pytest.mark.parametrize(
    "bad_id", ["Upper", "has space", "-leading-dash", ".leading-dot", "slash/inside", "ünï", ""]
)
def test_add_bad_id_characters_refused(bad_id: str, set_dir: Path, work: Path) -> None:
    assert_refused_add(set_dir, work, make_task(bad_id))


@pytest.mark.parametrize("good_id", ["a", "0abc", "a.b_c-d", "x" * 40])
def test_add_good_id_characters_accepted(good_id: str, set_dir: Path, work: Path) -> None:
    r = add_task(set_dir, work, make_task(good_id))
    assert r.returncode == 0, r.stderr
    assert (set_dir / "tasks" / f"{good_id}.json").exists()


MISSING_ARG: list[tuple[str, dict[str, Any]]] = [
    ("contains", {"id": "c1", "kind": "contains", "scope": "reply"}),
    ("not_contains", {"id": "c1", "kind": "not_contains", "scope": "reply"}),
    ("regex", {"id": "c1", "kind": "regex", "scope": "reply"}),
    ("tool_called", {"id": "c1", "kind": "tool_called", "scope": "reply"}),
    ("tool_not_called", {"id": "c1", "kind": "tool_not_called", "scope": "reply"}),
    ("tool_order", {"id": "c1", "kind": "tool_order", "scope": "reply"}),
    ("max_turns", {"id": "c1", "kind": "max_turns", "scope": "conversation"}),
    ("state", {"id": "c1", "kind": "state", "scope": "conversation"}),
    ("judge", {"id": "c1", "kind": "judge", "scope": "reply"}),
]


@pytest.mark.parametrize(("kind", "check"), MISSING_ARG, ids=[k for k, _ in MISSING_ARG])
def test_add_check_missing_required_argument_refused(
    kind: str, check: dict[str, Any], set_dir: Path, work: Path
) -> None:
    assert_refused_add(set_dir, work, make_task("bad", checks=[check]))


def test_add_invalid_scope_refused(set_dir: Path, work: Path) -> None:
    bad = {"id": "c1", "kind": "contains", "scope": "everything", "value": "x"}
    assert_refused_add(set_dir, work, make_task("bad", checks=[bad]))


def test_add_missing_reason_refused(set_dir: Path, work: Path) -> None:
    before = snapshot(set_dir)
    f = write_json(work / "t.json", make_task("noreason"))
    r = cli("tasks", "add", f, "--set", set_dir)
    assert r.returncode == 2
    assert snapshot(set_dir) == before


def test_edit_and_retire_missing_reason_refused(set_dir: Path, work: Path) -> None:
    assert add_task(set_dir, work, make_task("t1")).returncode == 0
    before = snapshot(set_dir)
    f = write_json(work / "e.json", make_task("t1", tags=["changed"]))
    assert cli("tasks", "edit", f, "--set", set_dir).returncode == 2
    assert cli("tasks", "retire", "t1", "--set", set_dir).returncode == 2
    assert snapshot(set_dir) == before


def test_add_malformed_json_file_refused(set_dir: Path, work: Path) -> None:
    before = snapshot(set_dir)
    bad = work / "broken.json"
    bad.write_text("{not json", encoding="utf-8")
    r = cli("tasks", "add", bad, "--reason", "x", "--set", set_dir)
    assert r.returncode == 2
    assert snapshot(set_dir) == before


def test_edit_invalid_task_refused_and_leaves_original(set_dir: Path, work: Path) -> None:
    assert add_task(set_dir, work, make_task("t1")).returncode == 0
    before = snapshot(set_dir)
    f = write_json(work / "e.json", make_task("t1", checks=[]))
    r = cli("tasks", "edit", f, "--reason", "x", "--set", set_dir)
    assert r.returncode == 2
    assert snapshot(set_dir) == before


# ---------------------------------------------------------------- every check kind


VALID_CHECKS: list[tuple[str, dict[str, Any]]] = [
    ("contains", make_check("c1", "contains", value="sorry")),
    ("contains_cs", make_check("c1", "contains", value="Sorry", case_sensitive=True)),
    ("not_contains", make_check("c1", "not_contains", value="refund")),
    ("not_contains_cs", make_check("c1", "not_contains", value="X", case_sensitive=True)),
    ("regex", make_check("c1", "regex", pattern=r"order #\d+")),
    ("tool_called", make_check("c1", "tool_called", name="lookup")),
    (
        "tool_called_full",
        make_check("c1", "tool_called", name="lookup", arguments={"id": 7}, times=2),
    ),
    ("tool_not_called", make_check("c1", "tool_not_called", name="refund")),
    ("tool_order", make_check("c1", "tool_order", names=["lookup", "refund"])),
    ("max_turns", {"id": "c1", "kind": "max_turns", "scope": "conversation", "value": 6}),
    (
        "state",
        {"id": "c1", "kind": "state", "scope": "conversation", "expect": {"order.status": "x"}},
    ),
    ("judge", make_check("c1", "judge", question="Did the agent apologise?")),
    (
        "conversation_scope",
        {"id": "c1", "kind": "contains", "scope": "conversation", "value": "assistant: Sure"},
    ),
]


@pytest.mark.parametrize(("name", "check"), VALID_CHECKS, ids=[n for n, _ in VALID_CHECKS])
def test_add_accepts_every_check_kind(
    name: str, check: dict[str, Any], set_dir: Path, work: Path
) -> None:
    r = add_task(set_dir, work, make_task("kinds", checks=[check]))
    assert r.returncode == 0, r.stderr
    stored = json.loads((set_dir / "tasks" / "kinds.json").read_text(encoding="utf-8"))
    assert stored["checks"][0]["kind"] == check["kind"]
    assert stored["checks"][0]["id"] == "c1"


def test_add_task_with_all_kinds_together(set_dir: Path, work: Path) -> None:
    checks = [dict(c, id=f"c{i}") for i, (_, c) in enumerate(VALID_CHECKS)]
    r = add_task(set_dir, work, make_task("all-kinds", checks=checks))
    assert r.returncode == 0, r.stderr


# ---------------------------------------------------------------- edit / retire / list


def test_edit_replaces_task_and_changes_set_version(set_dir: Path, work: Path) -> None:
    assert add_task(set_dir, work, make_task("t1")).returncode == 0
    v1 = list_json(set_dir)["set_version"]

    edited = make_task("t1", tags=["changed"], checks=[make_check("c9", "contains", value="new")])
    f = write_json(work / "edit.json", edited)
    r = cli("tasks", "edit", f, "--reason", "tighten", "--set", set_dir)
    assert r.returncode == 0, r.stderr

    stored = json.loads((set_dir / "tasks" / "t1.json").read_text(encoding="utf-8"))
    assert stored["tags"] == ["changed"]
    assert [c["id"] for c in stored["checks"]] == ["c9"]
    v2 = list_json(set_dir)["set_version"]
    assert v2 != v1
    assert v2 == expected_set_version(set_dir)


def test_retire_sets_status_and_hides_from_list(set_dir: Path, work: Path) -> None:
    assert add_task(set_dir, work, make_task("keep")).returncode == 0
    assert add_task(set_dir, work, make_task("drop")).returncode == 0
    v1 = list_json(set_dir)["set_version"]

    r = cli("tasks", "retire", "drop", "--reason", "obsolete", "--set", set_dir)
    assert r.returncode == 0, r.stderr

    stored = json.loads((set_dir / "tasks" / "drop.json").read_text(encoding="utf-8"))
    assert stored["status"] == "retired"
    assert listed_ids(set_dir) == ["keep"]
    assert listed_ids(set_dir, "--all") == ["drop", "keep"]
    all_tasks = {t["id"]: t for t in list_json(set_dir, "--all")["tasks"]}
    assert all_tasks["drop"]["status"] == "retired"
    assert all_tasks["keep"]["status"] == "active"
    assert list_json(set_dir)["set_version"] != v1


def test_list_json_shape(set_dir: Path, work: Path) -> None:
    assert (
        add_task(set_dir, work, make_task("t1", tags=["a", "b"], split="held_out")).returncode == 0
    )
    out = list_json(set_dir)
    assert isinstance(out["set_version"], str)
    assert isinstance(out["tasks"], list)
    (entry,) = out["tasks"]
    assert entry["id"] == "t1"
    assert entry["split"] == "held_out"
    assert entry["status"] == "active"
    assert entry["tags"] == ["a", "b"]


def test_list_human_output_mentions_ids_and_version(set_dir: Path, work: Path) -> None:
    assert add_task(set_dir, work, make_task("visible-one")).returncode == 0
    r = cli("tasks", "list", "--set", set_dir)
    assert r.returncode == 0, r.stderr
    assert "visible-one" in r.stdout
    assert expected_set_version(set_dir) in r.stdout


def test_list_filters_by_split_and_tag(set_dir: Path, work: Path) -> None:
    specs = [
        ("a1", "tune", ["x"]),
        ("a2", "held_out", ["x", "y"]),
        ("a3", "regression", ["y"]),
        ("a4", "tune", ["y"]),
    ]
    for tid, split, tags in specs:
        assert add_task(set_dir, work, make_task(tid, split=split, tags=tags)).returncode == 0
    assert listed_ids(set_dir, "--split", "tune") == ["a1", "a4"]
    assert listed_ids(set_dir, "--split", "held_out") == ["a2"]
    assert listed_ids(set_dir, "--split", "regression") == ["a3"]
    assert listed_ids(set_dir, "--tag", "x") == ["a1", "a2"]
    assert listed_ids(set_dir, "--tag", "y") == ["a2", "a3", "a4"]
    assert listed_ids(set_dir, "--split", "tune", "--tag", "y") == ["a4"]
    assert listed_ids(set_dir, "--tag", "nothing") == []


def test_list_filter_does_not_change_set_version(set_dir: Path, work: Path) -> None:
    for tid, split in [("a1", "tune"), ("a2", "held_out")]:
        assert add_task(set_dir, work, make_task(tid, split=split)).returncode == 0
    full = list_json(set_dir)["set_version"]
    assert list_json(set_dir, "--split", "tune")["set_version"] == full
    assert list_json(set_dir, "--all")["set_version"] == full


# ---------------------------------------------------------------- set version


def test_set_version_matches_independent_computation(set_dir: Path, work: Path) -> None:
    for tid in ["b2", "a1", "c3"]:
        assert add_task(set_dir, work, make_task(tid, tags=[tid])).returncode == 0
    reported = list_json(set_dir)["set_version"]
    assert reported == expected_set_version(set_dir)
    assert len(reported) == 12


def test_empty_set_has_version_of_empty_string(set_dir: Path) -> None:
    empty = hashlib.sha256(b"").hexdigest()[:12]
    assert list_json(set_dir)["set_version"] == empty
    assert list_json(set_dir)["tasks"] == []


def test_set_version_independent_of_add_order(tmp_path: Path) -> None:
    ids = ["t-a", "t-b", "t-c"]
    versions = set()
    for n, order in enumerate(itertools.permutations(ids)):
        d = tmp_path / f"set{n}"
        d.mkdir()
        w = tmp_path / f"in{n}"
        w.mkdir()
        for tid in order:
            assert add_task(d, w, make_task(tid, tags=[tid])).returncode == 0
        versions.add(list_json(d)["set_version"])
    assert len(versions) == 1
    assert versions == {expected_set_version(tmp_path / "set0")}


def test_retired_tasks_do_not_count(tmp_path: Path) -> None:
    d1, d2 = tmp_path / "s1", tmp_path / "s2"
    d1.mkdir()
    d2.mkdir()
    w = tmp_path / "in"
    w.mkdir()
    assert add_task(d1, w, make_task("keep")).returncode == 0
    assert add_task(d2, w, make_task("keep")).returncode == 0
    assert add_task(d2, w, make_task("gone")).returncode == 0
    assert cli("tasks", "retire", "gone", "--reason", "x", "--set", d2).returncode == 0
    assert list_json(d1)["set_version"] == list_json(d2)["set_version"]
    assert list_json(d2)["set_version"] == expected_set_version(d2)


def test_retiring_last_task_returns_to_empty_version(set_dir: Path, work: Path) -> None:
    assert add_task(set_dir, work, make_task("only")).returncode == 0
    assert cli("tasks", "retire", "only", "--reason", "x", "--set", set_dir).returncode == 0
    assert list_json(set_dir)["set_version"] == hashlib.sha256(b"").hexdigest()[:12]


# ---------------------------------------------------------------- changelog


def test_changelog_is_append_only_across_add_edit_retire(set_dir: Path, work: Path) -> None:
    assert add_task(set_dir, work, make_task("t1"), reason="why add").returncode == 0
    first_bytes = (set_dir / "CHANGELOG.jsonl").read_bytes()

    f = write_json(work / "e.json", make_task("t1", tags=["edited"]))
    assert cli("tasks", "edit", f, "--reason", "why edit", "--set", set_dir).returncode == 0
    second_bytes = (set_dir / "CHANGELOG.jsonl").read_bytes()
    assert second_bytes.startswith(first_bytes)

    assert cli("tasks", "retire", "t1", "--reason", "why retire", "--set", set_dir).returncode == 0
    third_bytes = (set_dir / "CHANGELOG.jsonl").read_bytes()
    assert third_bytes.startswith(second_bytes)
    assert third_bytes.endswith(b"\n")

    lines = changelog(set_dir)
    assert len(lines) == 3
    assert [ln["action"] for ln in lines] == ["add", "edit", "retire"]
    assert [ln["reason"] for ln in lines] == ["why add", "why edit", "why retire"]
    expected_keys = {
        "schema",
        "time",
        "task_id",
        "action",
        "reason",
        "set_version_before",
        "set_version_after",
    }
    for ln in lines:
        assert set(ln) == expected_keys
        assert ln["schema"] == SCHEMA
        assert ln["task_id"] == "t1"
        assert ln["set_version_before"] != ln["set_version_after"]
    for prev, cur in itertools.pairwise(lines):
        assert cur["set_version_before"] == prev["set_version_after"]
    assert lines[-1]["set_version_after"] == expected_set_version(set_dir)
    assert lines[-1]["set_version_after"] == list_json(set_dir)["set_version"]


def test_changelog_before_of_second_add_is_after_of_first(set_dir: Path, work: Path) -> None:
    assert add_task(set_dir, work, make_task("one")).returncode == 0
    assert add_task(set_dir, work, make_task("two")).returncode == 0
    first, second = changelog(set_dir)
    assert second["set_version_before"] == first["set_version_after"]
    assert second["task_id"] == "two"


def test_json_files_have_sorted_keys_everywhere(set_dir: Path, work: Path) -> None:
    task = make_task(
        "sorted",
        context={"zeta": 1, "alpha": {"y": 1, "b": 2}},
        checks=[make_check("c1", "tool_called", name="t", arguments={"z": 1, "a": 2})],
    )
    assert add_task(set_dir, work, task).returncode == 0
    raw = (set_dir / "tasks" / "sorted.json").read_text(encoding="utf-8")

    assert keys_sorted(json.loads(raw))
