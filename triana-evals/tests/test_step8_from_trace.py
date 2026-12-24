"""Step 8 acceptance tests: `tasks from-trace` (SPEC section 12, with sections 4, 6, 8, 10).

`--list` works on an unscrubbed trace (SPEC "Clarifications for step 8").
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
from conftest import (
    SCHEMA,
    add_task,
    agent_command,
    changelog,
    cli,
    files_under,
    make_check,
    make_message,
    make_task,
    make_trace,
    read_jsonl,
    snapshot,
    trial_rows,
    write_agent,
    write_json,
)

LONG_TEXT = "A" * 80 + "TAILMARK"


def call(name: str, **arguments: Any) -> dict[str, Any]:
    return {"name": name, "arguments": arguments, "result": {"ok": True}}


def messages() -> list[dict[str, Any]]:
    return [
        make_message("user", "Hello, I need help."),
        make_message(
            "assistant",
            "Let me look.",
            [call("lookup_order", order_id="A1"), call("check_stock", sku="S9")],
        ),
        make_message("tool", "raw tool output"),
        make_message("user", "My order is late."),
        make_message("assistant", LONG_TEXT),
        make_message("user", "Thanks, bye."),
    ]


def trace(**overrides: Any) -> dict[str, Any]:
    return make_trace("tr-1", messages(), **overrides)


def good_checks() -> list[dict[str, Any]]:
    return [make_check("c1", "contains", value="sorry")]


@pytest.fixture
def trace_file(work: Path) -> Path:
    return write_json(work / "tr-1.json", trace())


@pytest.fixture
def checks_file(work: Path) -> Path:
    return write_json(work / "checks.json", good_checks())


def build(
    set_dir: Path,
    trace_file: Path,
    checks_file: Path | None,
    *extra: str,
    cut: int | str | None = 3,
    task_id: str | None = "ft-1",
    reason: str | None = "from a real trace",
) -> Any:
    args: list[str | Path] = ["tasks", "from-trace", trace_file]
    if cut is not None:
        args += ["--cut", str(cut)]
    if task_id is not None:
        args += ["--id", task_id]
    if checks_file is not None:
        args += ["--checks", checks_file]
    if reason is not None:
        args += ["--reason", reason]
    r = cli(*args, "--set", set_dir, *extra)
    assert "invalid choice" not in r.stderr  # the command must exist
    assert "unrecognized arguments" not in r.stderr  # and know the flags
    return r


def stored(set_dir: Path, task_id: str = "ft-1") -> dict[str, Any]:
    data: dict[str, Any] = json.loads(
        (set_dir / "tasks" / f"{task_id}.json").read_text(encoding="utf-8")
    )
    return data


def drop_null_time(msgs: list[dict[str, Any]]) -> list[dict[str, Any]]:
    out = []
    for m in msgs:
        m = dict(m)
        if m.get("time") is None:
            m.pop("time", None)
        out.append(m)
    return out


# ------------------------------------------------------------ --list


def test_list_text_has_one_line_per_message(tmp_path: Path, trace_file: Path) -> None:
    r = cli("tasks", "from-trace", trace_file, "--list", cwd=tmp_path)
    assert r.returncode == 0, r.stderr
    lines = [ln for ln in r.stdout.splitlines() if ln.strip()]
    assert len(lines) == 6, r.stdout
    roles = ["user", "assistant", "tool", "user", "assistant", "user"]
    for i, (line, role) in enumerate(zip(lines, roles, strict=True)):
        assert re.search(rf"\b{i}\b", line), line
        assert re.search(rf"\b{role}\b", line), line
    assert "lookup_order" in lines[1] and "check_stock" in lines[1]
    assert "Hello, I need help." in lines[0]
    assert "A" * 80 in lines[4]
    assert "TAILMARK" not in r.stdout


def test_list_json_shape(tmp_path: Path, trace_file: Path) -> None:
    r = cli("tasks", "from-trace", trace_file, "--list", "--json", cwd=tmp_path)
    assert r.returncode == 0, r.stderr
    out = r.json()
    assert set(out) == {"trace_id", "scrubbed", "messages"}
    assert out["trace_id"] == "tr-1"
    assert out["scrubbed"] is True
    msgs = out["messages"]
    assert [m["index"] for m in msgs] == [0, 1, 2, 3, 4, 5]
    assert [m["role"] for m in msgs] == ["user", "assistant", "tool", "user", "assistant", "user"]
    for m in msgs:
        assert set(m) == {"index", "role", "tool_calls", "preview"}
    assert msgs[1]["tool_calls"] == ["lookup_order", "check_stock"]
    assert msgs[0]["tool_calls"] == []
    assert msgs[0]["preview"] == "Hello, I need help."
    assert msgs[4]["preview"] == "A" * 80


def test_list_reports_unscrubbed_flag(tmp_path: Path, work: Path) -> None:
    f = write_json(work / "raw.json", trace(scrubbed=False))
    r = cli("tasks", "from-trace", f, "--list", "--json", cwd=tmp_path)
    assert r.returncode == 0, r.stderr
    assert r.json()["scrubbed"] is False


def test_list_text_works_on_an_unscrubbed_trace(tmp_path: Path, work: Path) -> None:
    f = write_json(work / "raw.json", trace(scrubbed=False))
    r = cli("tasks", "from-trace", f, "--list", cwd=tmp_path)
    assert r.returncode == 0, r.stderr
    assert len([ln for ln in r.stdout.splitlines() if ln.strip()]) == 6


def test_list_needs_no_set_and_writes_nothing(tmp_path: Path, trace_file: Path) -> None:
    before = {p: (tmp_path / p).read_bytes() for p in files_under(tmp_path)}
    r = cli("tasks", "from-trace", trace_file, "--list", cwd=tmp_path)
    assert r.returncode == 0, r.stderr
    assert {p: (tmp_path / p).read_bytes() for p in files_under(tmp_path)} == before


def test_list_with_a_set_does_not_create_it(tmp_path: Path, trace_file: Path) -> None:
    missing = tmp_path / "no-such-set"
    r = cli("tasks", "from-trace", trace_file, "--list", "--set", missing)
    assert r.returncode == 0, r.stderr
    assert not missing.exists()


@pytest.mark.parametrize("flag", ["--cut", "--id", "--checks"])
def test_list_with_building_flags_exits_2(
    tmp_path: Path, trace_file: Path, checks_file: Path, flag: str
) -> None:
    values = {"--cut": "3", "--id": "ft-1", "--checks": str(checks_file)}
    r = cli("tasks", "from-trace", trace_file, "--list", flag, values[flag], cwd=tmp_path)
    assert r.returncode == 2
    assert r.stderr.strip() != ""
    assert "Traceback" not in r.stderr


@pytest.mark.parametrize("flag", ["--cut", "--id", "--checks"])
def test_list_with_building_flags_exits_2_json(
    tmp_path: Path, trace_file: Path, checks_file: Path, flag: str
) -> None:
    values = {"--cut": "3", "--id": "ft-1", "--checks": str(checks_file)}
    r = cli("tasks", "from-trace", trace_file, "--list", "--json", flag, values[flag], cwd=tmp_path)
    assert r.returncode == 2


def test_list_missing_trace_exits_2(tmp_path: Path) -> None:
    r = cli("tasks", "from-trace", tmp_path / "nope.json", "--list", cwd=tmp_path)
    assert r.returncode == 2
    assert r.stderr.strip() != ""


# ------------------------------------------------------------ building a task


def test_builds_replay_task_from_messages_up_to_the_cut(
    set_dir: Path, trace_file: Path, checks_file: Path
) -> None:
    r = build(set_dir, trace_file, checks_file)
    assert r.returncode == 0, r.stderr
    task = stored(set_dir)
    assert task["schema"] == SCHEMA
    assert task["id"] == "ft-1"
    assert task["kind"] == "replay"
    assert task["status"] == "active"
    assert task["source_trace"] == "tr-1"
    assert drop_null_time(task["conversation"]) == messages()[:4]
    assert task["conversation"][-1]["role"] == "user"
    assert task["checks"] == good_checks()


def test_defaults_for_tags_split_and_context(
    set_dir: Path, trace_file: Path, checks_file: Path
) -> None:
    assert build(set_dir, trace_file, checks_file).returncode == 0
    task = stored(set_dir)
    assert task["tags"] == []
    assert task["split"] == "tune"
    assert task["context"] is None


def test_tags_split_and_context_are_stored(
    set_dir: Path, work: Path, trace_file: Path, checks_file: Path
) -> None:
    ctx = write_json(work / "ctx.json", {"user_id": "u-9", "plan": {"tier": "gold"}})
    r = build(
        set_dir, trace_file, checks_file,
        "--tags", "orders,late", "--split", "held_out", "--context", str(ctx),
    )  # fmt: skip
    assert r.returncode == 0, r.stderr
    task = stored(set_dir)
    assert task["tags"] == ["orders", "late"]
    assert task["split"] == "held_out"
    assert task["context"] == {"user_id": "u-9", "plan": {"tier": "gold"}}


@pytest.mark.parametrize("cut", [0, 3, 5])
def test_cut_on_any_user_message_keeps_messages_zero_to_cut(
    set_dir: Path, trace_file: Path, checks_file: Path, cut: int
) -> None:
    r = build(set_dir, trace_file, checks_file, cut=cut)
    assert r.returncode == 0, r.stderr
    assert drop_null_time(stored(set_dir)["conversation"]) == messages()[: cut + 1]


def test_source_trace_is_the_trace_id_not_the_file_name(
    set_dir: Path, work: Path, checks_file: Path
) -> None:
    f = write_json(work / "renamed-copy.json", trace())
    assert build(set_dir, f, checks_file).returncode == 0
    assert stored(set_dir)["source_trace"] == "tr-1"


def test_several_checks_are_stored_in_order(set_dir: Path, work: Path, trace_file: Path) -> None:
    checks = [
        make_check("c2", "contains", value="late"),
        make_check("c1", "not_contains", value="sorry"),
        make_check("j1", "judge", question="Is it polite?"),
    ]
    cf = write_json(work / "many.json", checks)
    assert build(set_dir, trace_file, cf).returncode == 0
    assert stored(set_dir)["checks"] == checks


def test_writes_one_changelog_line_with_action_add(
    set_dir: Path, trace_file: Path, checks_file: Path
) -> None:
    assert build(set_dir, trace_file, checks_file).returncode == 0
    lines = changelog(set_dir)
    assert len(lines) == 1
    line = lines[0]
    assert line["schema"] == SCHEMA
    assert line["action"] == "add"
    assert line["task_id"] == "ft-1"
    assert line["reason"] == "from a real trace"
    assert line["set_version_before"] != line["set_version_after"]


def test_only_the_task_and_changelog_are_written(
    set_dir: Path, trace_file: Path, checks_file: Path
) -> None:
    assert build(set_dir, trace_file, checks_file).returncode == 0
    assert files_under(set_dir) == ["CHANGELOG.jsonl", "tasks/ft-1.json"]


def test_output_matches_tasks_add(
    tmp_path: Path, work: Path, trace_file: Path, checks_file: Path
) -> None:
    def drop_time(node: Any) -> Any:
        if isinstance(node, dict):
            return {k: drop_time(v) for k, v in node.items() if k != "time"}
        if isinstance(node, list):
            return [drop_time(v) for v in node]
        return node

    for mode in ([], ["--json"]):
        set_a = tmp_path / f"set-a{len(mode)}"
        set_b = tmp_path / f"set-b{len(mode)}"
        ra = build(set_a, trace_file, checks_file, "--tags", "orders", *mode)
        assert ra.returncode == 0, ra.stderr
        # The same task as the product stored it, added the usual way.
        f = write_json(work / f"hand{len(mode)}.json", stored(set_a))
        rb = cli("tasks", "add", f, "--reason", "from a real trace", "--set", set_b, *mode)
        assert rb.returncode == 0, rb.stderr
        out_a = ra.stdout.replace(str(set_a), "<SET>")
        out_b = rb.stdout.replace(str(set_b), "<SET>")
        if mode:
            assert drop_time(json.loads(out_a)) == drop_time(json.loads(out_b))
        else:
            assert re.sub(r"\d{4}-\d\d-\d\dT[\d:]+Z", "T", out_a) == re.sub(
                r"\d{4}-\d\d-\d\dT[\d:]+Z", "T", out_b
            )


def test_conversation_is_stored_as_tasks_add_stores_messages(
    tmp_path: Path, work: Path, trace_file: Path, checks_file: Path
) -> None:
    set_a, set_b = tmp_path / "set-a", tmp_path / "set-b"
    assert build(set_a, trace_file, checks_file).returncode == 0
    hand = make_task("ft-1", conversation=messages()[:4], checks=good_checks(), tags=[])
    assert add_task(set_b, work, hand).returncode == 0
    assert stored(set_a)["conversation"] == stored(set_b)["conversation"]


# ------------------------------------------------------------ refusals


def assert_refused(set_dir: Path, r: Any) -> None:
    assert r.returncode == 2, (r.stdout, r.stderr)
    assert r.stderr.strip() != ""
    assert "Traceback" not in r.stderr
    assert "invalid choice" not in r.stderr


@pytest.mark.parametrize("cut", [1, 2, 4])
def test_cut_on_a_non_user_message_exits_2(
    set_dir: Path, trace_file: Path, checks_file: Path, cut: int
) -> None:
    before = snapshot(set_dir)
    assert_refused(set_dir, build(set_dir, trace_file, checks_file, cut=cut))
    assert snapshot(set_dir) == before


@pytest.mark.parametrize("cut", [6, 99, -1])
def test_cut_out_of_range_exits_2(
    set_dir: Path, trace_file: Path, checks_file: Path, cut: int
) -> None:
    before = snapshot(set_dir)
    assert_refused(set_dir, build(set_dir, trace_file, checks_file, cut=cut))
    assert snapshot(set_dir) == before


def test_unscrubbed_trace_is_refused(set_dir: Path, work: Path, checks_file: Path) -> None:
    f = write_json(work / "raw.json", trace(scrubbed=False))
    before = snapshot(set_dir)
    assert_refused(set_dir, build(set_dir, f, checks_file))
    assert snapshot(set_dir) == before


def test_unscrubbed_trace_is_accepted_with_the_flag(
    set_dir: Path, work: Path, checks_file: Path
) -> None:
    f = write_json(work / "raw.json", trace(scrubbed=False))
    r = build(set_dir, f, checks_file, "--allow-unscrubbed")
    assert r.returncode == 0, r.stderr
    assert stored(set_dir)["source_trace"] == "tr-1"


def test_allow_unscrubbed_does_not_change_a_scrubbed_trace(
    set_dir: Path, trace_file: Path, checks_file: Path
) -> None:
    r = build(set_dir, trace_file, checks_file, "--allow-unscrubbed")
    assert r.returncode == 0, r.stderr
    assert drop_null_time(stored(set_dir)["conversation"]) == messages()[:4]


def test_missing_trace_file_exits_2(set_dir: Path, work: Path, checks_file: Path) -> None:
    before = snapshot(set_dir)
    assert_refused(set_dir, build(set_dir, work / "nope.json", checks_file))
    assert snapshot(set_dir) == before


MALFORMED_TRACES: dict[str, Any] = {
    "not_json": "this is {not json",
    "wrong_schema": trace(schema="triana-evals/2"),
    "unknown_field": trace(surprise=1),
    "not_an_object": ["a", "list"],
    "missing_messages": {"schema": SCHEMA, "id": "tr-1", "source": "t", "scrubbed": True},
    "bad_role": make_trace("tr-1", [{"role": "robot", "text": "hi", "tool_calls": []}]),
}


@pytest.mark.parametrize("name", sorted(MALFORMED_TRACES))
def test_bad_trace_file_exits_2(set_dir: Path, work: Path, checks_file: Path, name: str) -> None:
    bad = MALFORMED_TRACES[name]
    path = work / "bad.json"
    if isinstance(bad, str):
        path.write_text(bad, encoding="utf-8")
    else:
        write_json(path, bad)
    before = snapshot(set_dir)
    assert_refused(set_dir, build(set_dir, path, checks_file))
    assert snapshot(set_dir) == before
    listing = cli("tasks", "from-trace", path, "--list")
    assert listing.returncode == 2


BAD_CHECK_FILES: dict[str, Any] = {
    "empty_list": [],
    "not_a_list": {"id": "c1", "kind": "contains", "scope": "reply", "value": "x"},
    "invalid_check": [make_check("c1", "contains")],
    "unknown_kind": [make_check("c1", "vibes", value="x")],
    "duplicate_ids": [
        make_check("c1", "contains", value="a"),
        make_check("c1", "regex", pattern="b"),
    ],
    "item_not_an_object": ["contains sorry"],
}


@pytest.mark.parametrize("name", sorted(BAD_CHECK_FILES))
def test_bad_checks_file_exits_2(set_dir: Path, work: Path, trace_file: Path, name: str) -> None:
    cf = write_json(work / "bad-checks.json", BAD_CHECK_FILES[name])
    before = snapshot(set_dir)
    assert_refused(set_dir, build(set_dir, trace_file, cf))
    assert snapshot(set_dir) == before


def test_malformed_checks_file_exits_2(set_dir: Path, work: Path, trace_file: Path) -> None:
    cf = work / "broken.json"
    cf.write_text("[{", encoding="utf-8")
    before = snapshot(set_dir)
    assert_refused(set_dir, build(set_dir, trace_file, cf))
    assert snapshot(set_dir) == before


def test_missing_checks_file_exits_2(set_dir: Path, work: Path, trace_file: Path) -> None:
    before = snapshot(set_dir)
    assert_refused(set_dir, build(set_dir, trace_file, work / "nope.json"))
    assert snapshot(set_dir) == before


def test_context_file_that_is_not_an_object_exits_2(
    set_dir: Path, work: Path, trace_file: Path, checks_file: Path
) -> None:
    ctx = write_json(work / "ctx.json", ["not", "an", "object"])
    before = snapshot(set_dir)
    assert_refused(set_dir, build(set_dir, trace_file, checks_file, "--context", str(ctx)))
    assert snapshot(set_dir) == before


def test_missing_context_file_exits_2(
    set_dir: Path, work: Path, trace_file: Path, checks_file: Path
) -> None:
    before = snapshot(set_dir)
    r = build(set_dir, trace_file, checks_file, "--context", str(work / "nope.json"))
    assert_refused(set_dir, r)
    assert snapshot(set_dir) == before


def test_invalid_split_exits_2(set_dir: Path, trace_file: Path, checks_file: Path) -> None:
    before = snapshot(set_dir)
    r = build(set_dir, trace_file, checks_file, "--split", "validation")
    assert r.returncode == 2
    assert snapshot(set_dir) == before


@pytest.mark.parametrize("bad_id", ["Upper", "has space", "-lead", "slash/in", ""])
def test_invalid_task_id_exits_2(
    set_dir: Path, trace_file: Path, checks_file: Path, bad_id: str
) -> None:
    before = snapshot(set_dir)
    r = build(set_dir, trace_file, checks_file, task_id=bad_id)
    assert r.returncode == 2
    assert snapshot(set_dir) == before


def test_existing_id_is_refused(
    set_dir: Path, work: Path, trace_file: Path, checks_file: Path
) -> None:
    assert add_task(set_dir, work, make_task("ft-1")).returncode == 0
    before = snapshot(set_dir)
    assert_refused(set_dir, build(set_dir, trace_file, checks_file))
    assert snapshot(set_dir) == before
    assert len(changelog(set_dir)) == 1


def test_retired_id_is_refused(
    set_dir: Path, work: Path, trace_file: Path, checks_file: Path
) -> None:
    assert add_task(set_dir, work, make_task("ft-1")).returncode == 0
    assert cli("tasks", "retire", "ft-1", "--reason", "old", "--set", set_dir).returncode == 0
    before = snapshot(set_dir)
    assert_refused(set_dir, build(set_dir, trace_file, checks_file))
    assert snapshot(set_dir) == before


# ------------------------------------------------------------ flag combinations


@pytest.mark.parametrize("missing", ["cut", "id", "checks", "reason"])
def test_missing_required_flag_exits_2(
    set_dir: Path, trace_file: Path, checks_file: Path, missing: str
) -> None:
    before = snapshot(set_dir)
    kwargs: dict[str, Any] = {}
    cf: Path | None = checks_file
    if missing == "cut":
        kwargs["cut"] = None
    elif missing == "id":
        kwargs["task_id"] = None
    elif missing == "checks":
        cf = None
    else:
        kwargs["reason"] = None
    r = build(set_dir, trace_file, cf, **kwargs)
    assert r.returncode == 2
    assert r.stderr.strip() != ""
    assert snapshot(set_dir) == before


def test_building_without_set_exits_2(tmp_path: Path, trace_file: Path, checks_file: Path) -> None:
    r = cli(
        "tasks", "from-trace", trace_file, "--cut", "3", "--id", "ft-1",
        "--checks", checks_file, "--reason", "x", cwd=tmp_path,
    )  # fmt: skip
    assert r.returncode == 2
    assert "invalid choice" not in r.stderr
    assert "unrecognized arguments" not in r.stderr
    assert not (tmp_path / "tasks").exists()


def test_non_integer_cut_exits_2(set_dir: Path, trace_file: Path, checks_file: Path) -> None:
    before = snapshot(set_dir)
    r = build(set_dir, trace_file, checks_file, cut="three")
    assert r.returncode == 2
    assert snapshot(set_dir) == before


def test_no_arguments_beyond_the_trace_exits_2(set_dir: Path, trace_file: Path) -> None:
    before = snapshot(set_dir)
    r = cli("tasks", "from-trace", trace_file, "--set", set_dir)
    assert r.returncode == 2
    assert snapshot(set_dir) == before


# ------------------------------------------------------------ end to end


def test_built_task_runs_with_a_fake_agent(
    tmp_path: Path, set_dir: Path, trace_file: Path, checks_file: Path
) -> None:
    assert build(set_dir, trace_file, checks_file).returncode == 0
    log = tmp_path / "agent.log"
    body = (
        f"open({str(log)!r}, 'a').write(json.dumps(req) + '\\n')\n"
        "print(json.dumps({'reply': 'so sorry about that'}))"
    )
    agent = write_agent(tmp_path, "agent-e2e", body)
    r = cli(
        "run", "--agent", agent_command(agent), "--k", "2", "--label", "v1",
        "--run-id", "r1", "--set", set_dir,
    )  # fmt: skip
    assert r.returncode == 0, r.stderr
    rows = trial_rows(set_dir, "r1")
    assert [(t["task_id"], t["trial"], t["grade"]) for t in rows] == [
        ("ft-1", 0, "pass"),
        ("ft-1", 1, "pass"),
    ]
    reqs = read_jsonl(log)
    assert len(reqs) == 2
    for q in reqs:
        assert q["task_id"] == "ft-1"
        assert drop_null_time(q["messages"]) == messages()[:4]
    transcript = json.loads(
        (set_dir / "runs" / "r1" / "transcripts" / "ft-1__0.json").read_text(encoding="utf-8")
    )
    assert [m["text"] for m in transcript["messages"]][:4] == [m["text"] for m in messages()[:4]]
    assert transcript["messages"][-1]["role"] == "assistant"
    assert transcript["messages"][-1]["text"] == "so sorry about that"
