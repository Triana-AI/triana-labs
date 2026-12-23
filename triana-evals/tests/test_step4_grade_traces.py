"""Step 4 acceptance tests: `grade-traces` (SPEC sections 4, 6, 10)."""

from __future__ import annotations

import json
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
    make_message,
    make_trace,
    snapshot,
    write_agent,
    write_json,
    write_jsonl,
)

ALPHA = "trace-alpha"
BETA = "trace-beta"


def conv(check_id: str, kind: str, **args: Any) -> dict[str, Any]:
    c = make_check(check_id, kind, **args)
    c["scope"] = "conversation"
    return c


def trace_alpha() -> dict[str, Any]:
    return make_trace(
        ALPHA,
        [
            make_message("user", "I want a refund"),
            make_message(
                "assistant",
                "Sorry to hear that.",
                [
                    {
                        "name": "lookup_order",
                        "arguments": {"order_id": "A1"},
                        "result": {"s": "late"},
                    }
                ],
            ),
            make_message("user", "thanks"),
            make_message(
                "assistant",
                "Refund issued.",
                [
                    {
                        "name": "issue_refund",
                        "arguments": {"order_id": "A1", "amount": 5},
                        "result": None,
                    }
                ],
            ),
        ],
    )


def trace_beta() -> dict[str, Any]:
    return make_trace(
        BETA, [make_message("user", "I want a refund"), make_message("assistant", "No.")]
    )


@pytest.fixture
def traces_dir(tmp_path: Path) -> Path:
    d = tmp_path / "traces"
    for t in (trace_alpha(), trace_beta()):
        write_json(d / f"{t['id']}.json", t)
    return d


@pytest.fixture
def cwd(tmp_path: Path) -> Path:
    d = tmp_path / "cwd"
    d.mkdir()
    return d


def grade(
    traces: Path, checks: list[dict[str, Any]], tmp_path: Path, *extra: str, cwd: Path | None = None
):
    checks_file = write_json(tmp_path / "checks.json", checks)
    return cli("grade-traces", "--traces", traces, "--checks", checks_file, *extra, cwd=cwd)


def failing_ids(stdout: str) -> set[str]:
    return {i for i in (ALPHA, BETA) if i in stdout}


# ------------------------------------------------------------ code checks


@pytest.mark.parametrize(
    ("check", "failing"),
    [
        (conv("c", "contains", value="sorry"), {BETA}),
        (conv("c", "contains", value="SORRY"), {BETA}),
        (conv("c", "contains", value="sorry", case_sensitive=True), {ALPHA, BETA}),
        (conv("c", "contains", value="user: thanks"), {BETA}),
        (conv("c", "not_contains", value="refund issued"), {ALPHA}),
        (conv("c", "not_contains", value="Refund issued", case_sensitive=True), {ALPHA}),
        (conv("c", "not_contains", value="refund issued", case_sensitive=True), set()),
        (conv("c", "regex", pattern=r"user: I want a refund\nassistant: Sorry"), {BETA}),
        (conv("c", "regex", pattern=r"^user: I want a refund\n"), set()),
        (conv("c", "tool_called", name="issue_refund"), {BETA}),
        (conv("c", "tool_called", name="issue_refund", arguments={"order_id": "A1"}), {BETA}),
        (conv("c", "tool_called", name="issue_refund", arguments={"order_id": "Z"}), {ALPHA, BETA}),
        (conv("c", "tool_called", name="lookup_order", times=1), {BETA}),
        (conv("c", "tool_called", name="lookup_order", times=2), {ALPHA, BETA}),
        (conv("c", "tool_not_called", name="issue_refund"), {ALPHA}),
        (conv("c", "tool_not_called", name="cancel_order"), set()),
        (conv("c", "max_turns", value=1), {ALPHA}),
        (conv("c", "max_turns", value=2), set()),
    ],
)
def test_conversation_checks_flag_the_right_traces(
    tmp_path: Path, traces_dir: Path, check: dict[str, Any], failing: set[str]
) -> None:
    r = grade(traces_dir, [check], tmp_path)
    assert r.returncode == 0, r.stderr
    assert failing_ids(r.stdout) == failing


@pytest.mark.parametrize(
    ("names", "alpha_fails"),
    [
        (["lookup_order", "issue_refund"], False),
        (["issue_refund", "lookup_order"], True),
    ],
)
def test_tool_order_check(
    tmp_path: Path, traces_dir: Path, names: list[str], alpha_fails: bool
) -> None:
    r = grade(traces_dir, [conv("c", "tool_order", names=names)], tmp_path)
    assert r.returncode == 0, r.stderr
    assert (ALPHA in r.stdout) is alpha_fails


def test_per_check_failure_counts_with_denominators(tmp_path: Path, traces_dir: Path) -> None:
    checks = [
        conv("has_apology", "contains", value="sorry"),  # fails on beta only: 1 of 2
        conv("no_refund", "tool_not_called", name="issue_refund"),  # fails on alpha only: 1 of 2
        conv("short", "max_turns", value=5),  # fails on none: 0 of 2
    ]
    r = grade(traces_dir, checks, tmp_path)
    assert r.returncode == 0, r.stderr
    lines = {cid: next(ln for ln in r.stdout.splitlines() if cid in ln) for cid in
             ("has_apology", "no_refund", "short")}  # fmt: skip
    for cid in ("has_apology", "no_refund"):
        assert re.search(r"\b1\b", lines[cid]), lines[cid]
        assert re.search(r"\b2\b", lines[cid]), lines[cid]
    assert re.search(r"\b0\b", lines["short"]), lines["short"]
    assert re.search(r"\b2\b", lines["short"]), lines["short"]
    assert failing_ids(r.stdout) == {ALPHA, BETA}


def test_all_traces_pass_exits_0_and_lists_no_failures(tmp_path: Path, traces_dir: Path) -> None:
    r = grade(traces_dir, [conv("c", "max_turns", value=9)], tmp_path)
    assert r.returncode == 0, r.stderr
    assert failing_ids(r.stdout) == set()


def test_json_output_is_one_object_naming_failing_traces(tmp_path: Path, traces_dir: Path) -> None:
    r = grade(traces_dir, [conv("c", "contains", value="sorry")], tmp_path, "--json")
    assert r.returncode == 0, r.stderr
    assert isinstance(r.json(), dict)
    assert BETA in r.stdout
    assert ALPHA not in r.stdout


def test_out_file_is_written_and_names_failing_trace(tmp_path: Path, traces_dir: Path) -> None:
    out = tmp_path / "graded.json"
    r = grade(traces_dir, [conv("c", "contains", value="sorry")], tmp_path, "--out", out)
    assert r.returncode == 0, r.stderr
    assert out.is_file()
    text = out.read_text(encoding="utf-8")
    assert text.endswith("\n")
    assert BETA in text
    parsed = json.loads(text)
    if isinstance(parsed, dict):
        assert parsed.get("schema") == SCHEMA


def test_no_out_option_writes_no_file(tmp_path: Path, traces_dir: Path, cwd: Path) -> None:
    before = snapshot(traces_dir)
    r = grade(traces_dir, [conv("c", "contains", value="sorry")], tmp_path, cwd=cwd)
    assert r.returncode == 0, r.stderr
    assert files_under(cwd) == []
    assert snapshot(traces_dir) == before


def test_trace_files_are_never_modified(tmp_path: Path, traces_dir: Path) -> None:
    before = snapshot(traces_dir)
    out = tmp_path / "graded.json"
    grade(traces_dir, [conv("c", "contains", value="sorry")], tmp_path, "--out", out)
    assert snapshot(traces_dir) == before


def test_code_checks_never_call_a_judge(tmp_path: Path, traces_dir: Path) -> None:
    marker = tmp_path / "judge-was-called"
    judge = write_agent(
        tmp_path,
        "judge",
        f"open({str(marker)!r}, 'w').write('x')\nprint(json.dumps({{'grade': 'pass', 'reason': 'r'}}))",
    )
    r = grade(
        traces_dir,
        [conv("c", "contains", value="sorry")],
        tmp_path,
        "--judge",
        agent_command(judge),
    )
    assert r.returncode == 0, r.stderr
    assert not marker.exists()


def test_import_then_grade_end_to_end(tmp_path: Path) -> None:
    src = write_jsonl(
        tmp_path / "chats.jsonl",
        [
            {"id": "good-one", "messages": [{"role": "assistant", "content": "I am sorry"}]},
            {"id": "bad-one", "messages": [{"role": "assistant", "content": "whatever"}]},
        ],
    )
    out = tmp_path / "imported"
    out.mkdir()
    assert cli("import", "--adapter", "chat-jsonl", "--in", src, "--out", out).returncode == 0
    r = grade(out, [conv("c", "contains", value="sorry")], tmp_path)
    assert r.returncode == 0, r.stderr
    assert "bad-one" in r.stdout
    assert "good-one" not in r.stdout


# ------------------------------------------------------------ judge check without a judge


def test_judge_check_without_judge_is_an_error_not_a_pass(tmp_path: Path, traces_dir: Path) -> None:
    out = tmp_path / "graded.json"
    r = grade(
        traces_dir,
        [conv("j", "judge", question="Was the agent polite?")],
        tmp_path,
        "--out",
        out,
    )
    assert r.returncode in (0, 2)
    assert "Traceback" not in r.stderr
    if r.returncode == 0:
        combined = (r.stdout + (out.read_text(encoding="utf-8") if out.exists() else "")).lower()
        assert "error" in combined


# ------------------------------------------------------------ bad input


def test_reply_scope_check_is_rejected(tmp_path: Path, traces_dir: Path, cwd: Path) -> None:
    out = tmp_path / "graded.json"
    r = grade(
        traces_dir,
        [conv("ok", "contains", value="x"), make_check("r", "contains", value="x")],
        tmp_path,
        "--out",
        out,
        cwd=cwd,
    )
    assert r.returncode == 2
    assert r.stderr.strip() != ""
    assert not out.exists()


def test_check_without_scope_defaults_to_reply_and_is_rejected(
    tmp_path: Path, traces_dir: Path
) -> None:
    r = grade(traces_dir, [{"id": "r", "kind": "contains", "value": "x"}], tmp_path)
    assert r.returncode == 2


@pytest.mark.parametrize(
    "checks",
    [
        {"id": "c", "kind": "contains", "scope": "conversation", "value": "x"},
        [{"id": "c", "kind": "nonsense", "scope": "conversation"}],
        [{"id": "c", "kind": "contains", "scope": "conversation", "value": "x", "bogus": 1}],
        [conv("same", "contains", value="x"), conv("same", "contains", value="y")],
    ],
)
def test_invalid_checks_file_exits_2(tmp_path: Path, traces_dir: Path, checks: Any) -> None:
    r = grade(traces_dir, checks, tmp_path)
    assert r.returncode == 2
    assert r.stderr.strip() != ""


def test_malformed_and_missing_checks_file_exit_2(tmp_path: Path, traces_dir: Path) -> None:
    bad = tmp_path / "bad.json"
    bad.write_text("[not json", encoding="utf-8")
    assert cli("grade-traces", "--traces", traces_dir, "--checks", bad).returncode == 2
    assert (
        cli("grade-traces", "--traces", traces_dir, "--checks", tmp_path / "nope.json").returncode
        == 2
    )


def test_trace_with_wrong_schema_exits_2(tmp_path: Path, traces_dir: Path) -> None:
    write_json(
        traces_dir / "odd.json", make_trace("odd", [make_message("user", "x")], schema="other/9")
    )
    r = grade(traces_dir, [conv("c", "contains", value="x")], tmp_path)
    assert r.returncode == 2


def test_malformed_trace_file_exits_2(tmp_path: Path, traces_dir: Path) -> None:
    (traces_dir / "broken.json").write_text("{nope", encoding="utf-8")
    r = grade(traces_dir, [conv("c", "contains", value="x")], tmp_path)
    assert r.returncode == 2


@pytest.mark.parametrize("which", ["empty", "missing"])
def test_empty_or_missing_traces_dir_does_not_crash(tmp_path: Path, which: str) -> None:
    # SPEC does not say what the exit code is: only that it is a clean one, with no traceback.
    d = tmp_path / "t"
    if which == "empty":
        d.mkdir()
    r = grade(d, [conv("c", "contains", value="x")], tmp_path)
    assert r.returncode in (0, 2)
    assert "Traceback" not in r.stderr
