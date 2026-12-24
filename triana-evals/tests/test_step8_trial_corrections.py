"""Step 8 corrections after the first cold trial (SPEC section 12, last subsection).

1. The noise floor is the 95% half-width `t * sd / sqrt(m)` of the paired difference of two runs.
2. `tasks add`, `tasks edit` and `tasks from-trace` warn on stderr about scrub placeholders.
3. `run`, `run --resume` and `rejudge` print one progress line per finished trial on stderr.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
from conftest import (
    SCHEMA,
    CliResult,
    agent_command,
    cli,
    make_check,
    make_message,
    make_task,
    make_trace,
    planned_agent,
    planned_run,
    seed_tasks,
    write_agent,
    write_json,
)
from step7_support import JUDGE_FAIL_BODY, JUDGE_PASS_BODY, judge_script, read_manifest
from step8_support import half_width

# ------------------------------------------------------------ noise floor

FOUR = ("t1", "t2", "t3", "t4")
ENTRY_KEYS = {"value", "method", "run_a", "run_b", "time"}
UP = ["pass", "pass"]
DOWN = ["fail", "fail"]


@pytest.fixture
def four(set_dir: Path, work: Path) -> Path:
    seed_tasks(set_dir, work, *(make_task(t) for t in FOUR))
    return set_dir


def runs(tmp_path: Path, set_dir: Path, run_id: str, rates: tuple[str, ...], **kw: Any) -> None:
    """A run with k=2 where each task `t1..t4` passes both trials ("u") or fails both ("d")."""
    outcomes = {t: (UP if r == "u" else DOWN) for t, r in zip(FOUR, rates, strict=True)}
    planned_run(tmp_path, set_dir, run_id, outcomes, **kw)


def diff(set_dir: Path, a: str, b: str, *extra: str) -> CliResult:
    return cli("diff", a, b, "--json", "--set", set_dir, *extra)


def diff_ok(set_dir: Path, a: str, b: str, *extra: str) -> dict[str, Any]:
    r = diff(set_dir, a, b, *extra)
    assert r.returncode == 0, r.stderr
    out: dict[str, Any] = r.json()
    return out


def set_version(set_dir: Path) -> str:
    v: str = cli("tasks", "list", "--json", "--set", set_dir).json()["set_version"]
    return v


def stored_entries(set_dir: Path) -> dict[str, Any]:
    data = json.loads((set_dir / "noise_floor.json").read_text(encoding="utf-8"))
    out: dict[str, Any] = data["entries"]
    return out


def test_equal_totals_with_flipped_tasks_give_a_floor_above_zero(
    tmp_path: Path, four: Path
) -> None:
    runs(tmp_path, four, "ra", ("u", "u", "d", "d"))
    runs(tmp_path, four, "rb", ("d", "d", "u", "u"))
    d = diff_ok(four, "ra", "rb", "--save-noise-floor")
    assert d["paired"]["mean"] == pytest.approx(0.0)  # the old floor, |mean|, would be 0
    expected = half_width([-1, -1, 1, 1])
    assert expected > 1.0
    assert d["noise_floor_saved"] == {"value": pytest.approx(expected), "replaced": False}
    assert stored_entries(four)[set_version(four)]["value"] == pytest.approx(expected)


def test_floor_is_the_half_width_of_the_paired_difference(tmp_path: Path, four: Path) -> None:
    runs(tmp_path, four, "ra", ("u", "u", "u", "d"))
    planned_run(
        tmp_path, four, "rb",
        {"t1": ["pass", "fail"], "t2": UP, "t3": ["fail", "pass"], "t4": DOWN},
    )  # fmt: skip
    d = diff_ok(four, "ra", "rb", "--save-noise-floor")
    ds = [-0.5, 0.0, -0.5, 0.0]
    assert d["paired"]["mean"] == pytest.approx(-0.25)
    assert d["noise_floor_saved"]["value"] == pytest.approx(half_width(ds))


def test_saved_entry_shape_and_method(tmp_path: Path, four: Path) -> None:
    runs(tmp_path, four, "ra", ("u", "u", "d", "d"))
    runs(tmp_path, four, "rb", ("d", "d", "u", "u"))
    diff_ok(four, "ra", "rb", "--save-noise-floor")
    data = json.loads((four / "noise_floor.json").read_text(encoding="utf-8"))
    assert data["schema"] == SCHEMA
    assert set(data) == {"schema", "entries"}
    entry = data["entries"][set_version(four)]
    assert set(entry) == ENTRY_KEYS
    assert entry["method"] == "t_half_width"
    assert (entry["run_a"], entry["run_b"]) == ("ra", "rb")
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", entry["time"])


def test_save_text_says_95_percent_half_width(tmp_path: Path, four: Path) -> None:
    runs(tmp_path, four, "ra", ("u", "u", "d", "d"))
    runs(tmp_path, four, "rb", ("d", "d", "u", "u"))
    r = cli("diff", "ra", "rb", "--save-noise-floor", "--set", four)
    assert r.returncode == 0, r.stderr
    assert "95% half-width" in r.stdout


def test_fewer_than_two_shared_tasks_exits_2_and_stores_nothing(
    tmp_path: Path, set_dir: Path, work: Path
) -> None:
    seed_tasks(set_dir, work, make_task("t1"))
    planned_run(tmp_path, set_dir, "ra", {"t1": UP})
    planned_run(tmp_path, set_dir, "rb", {"t1": DOWN})
    r = diff(set_dir, "ra", "rb", "--save-noise-floor")
    assert r.returncode == 2
    assert r.stderr.strip() != ""
    assert "Traceback" not in r.stderr
    assert not (set_dir / "noise_floor.json").exists()


def test_a_second_task_graded_in_only_one_run_does_not_count_as_shared(
    tmp_path: Path, set_dir: Path, work: Path
) -> None:
    seed_tasks(set_dir, work, make_task("t1"), make_task("t2"))
    planned_run(tmp_path, set_dir, "ra", {"t1": UP, "t2": UP})
    planned_run(tmp_path, set_dir, "rb", {"t1": DOWN, "t2": ["error", "error"]})
    r = diff(set_dir, "ra", "rb", "--save-noise-floor")
    assert r.returncode == 2
    assert not (set_dir / "noise_floor.json").exists()


def test_refusal_leaves_an_existing_floor_file_alone(tmp_path: Path, four: Path) -> None:
    runs(tmp_path, four, "ra", ("u", "u", "d", "d"))
    runs(tmp_path, four, "rb", ("d", "d", "u", "u"))
    diff_ok(four, "ra", "rb", "--save-noise-floor")
    before = (four / "noise_floor.json").read_bytes()
    # rc has only one task graded, so it shares one task with ra.
    planned_run(
        tmp_path, four,
        "rc", {"t1": UP, "t2": ["error", "error"], "t3": ["error", "error"], "t4": ["error", "error"]},
    )  # fmt: skip
    r = diff(four, "ra", "rc", "--save-noise-floor")
    assert r.returncode == 2
    assert (four / "noise_floor.json").read_bytes() == before


def test_verdict_is_inside_when_the_mean_is_within_the_floor(tmp_path: Path, four: Path) -> None:
    runs(tmp_path, four, "ra", ("u", "u", "d", "d"))
    runs(tmp_path, four, "rb", ("d", "d", "u", "u"))
    diff_ok(four, "ra", "rb", "--save-noise-floor")
    runs(tmp_path, four, "rc", ("u", "u", "u", "u"))  # d = 0, 0, 1, 1: mean 0.5 < floor 1.8
    nf = diff_ok(four, "ra", "rc")["noise_floor"]
    assert nf == {"value": pytest.approx(half_width([-1, -1, 1, 1])), "verdict": "inside"}
    assert diff_ok(four, "ra", "rb")["noise_floor"]["verdict"] == "inside"


def test_verdict_is_outside_when_the_mean_exceeds_the_floor(tmp_path: Path, four: Path) -> None:
    runs(tmp_path, four, "ra", ("u", "u", "d", "d"))
    runs(tmp_path, four, "r0", ("u", "u", "d", "d"))
    d = diff_ok(four, "ra", "r0", "--save-noise-floor")
    assert d["noise_floor_saved"]["value"] == pytest.approx(0.0)
    runs(tmp_path, four, "rc", ("u", "u", "u", "u"))
    nf = diff_ok(four, "ra", "rc")["noise_floor"]
    assert nf["value"] == pytest.approx(0.0)
    assert nf["verdict"] == "outside"
    # A mean of exactly 0 against a floor of exactly 0 is inside (<=).
    assert diff_ok(four, "ra", "r0")["noise_floor"]["verdict"] == "inside"


def write_old_entry(set_dir: Path, key: str, value: float) -> None:
    body = {
        "schema": SCHEMA,
        "entries": {
            key: {"value": value, "run_a": "x", "run_b": "y", "time": "2026-01-01T00:00:00Z"}
        },
    }
    (set_dir / "noise_floor.json").write_text(json.dumps(body), encoding="utf-8")


def test_an_entry_without_method_is_ignored_when_reading(tmp_path: Path, four: Path) -> None:
    runs(tmp_path, four, "ra", ("u", "u", "d", "d"))
    runs(tmp_path, four, "rb", ("d", "d", "u", "u"))
    write_old_entry(four, set_version(four), 0.9)
    nf = diff_ok(four, "ra", "rb")["noise_floor"]
    assert nf == {"value": None, "verdict": "unknown"}


def test_saving_replaces_an_entry_without_method(tmp_path: Path, four: Path) -> None:
    runs(tmp_path, four, "ra", ("u", "u", "d", "d"))
    runs(tmp_path, four, "rb", ("d", "d", "u", "u"))
    sv = set_version(four)
    write_old_entry(four, sv, 0.9)
    d = diff_ok(four, "ra", "rb", "--save-noise-floor")
    expected = half_width([-1, -1, 1, 1])
    assert d["noise_floor_saved"] == {"value": pytest.approx(expected), "replaced": True}
    entry = stored_entries(four)[sv]
    assert set(entry) == ENTRY_KEYS
    assert entry["method"] == "t_half_width"
    assert entry["value"] == pytest.approx(expected)
    assert diff_ok(four, "ra", "rb")["noise_floor"]["value"] == pytest.approx(expected)


def test_key_is_still_per_judge(tmp_path: Path, four: Path) -> None:
    judge = judge_script(tmp_path, "jx", JUDGE_PASS_BODY)
    runs(tmp_path, four, "ra", ("u", "u", "d", "d"), extra=("--judge", judge))
    runs(tmp_path, four, "rb", ("d", "d", "u", "u"), extra=("--judge", judge))
    ident = read_manifest(four, "ra")["sockets"]["judge"]["identity"]
    d = diff_ok(four, "ra", "rb", "--save-noise-floor")
    assert d["noise_floor_saved"]["replaced"] is False
    stored = stored_entries(four)
    assert set(stored) == {f"{set_version(four)}:{ident}"}
    entry = stored[f"{set_version(four)}:{ident}"]
    assert set(entry) == ENTRY_KEYS
    assert entry["method"] == "t_half_width"
    assert entry["value"] == pytest.approx(half_width([-1, -1, 1, 1]))
    assert diff_ok(four, "ra", "rb")["noise_floor"]["verdict"] == "inside"


# ------------------------------------------------------------ scrub placeholder warning


def warning_lines(stderr: str) -> list[str]:
    return [ln for ln in stderr.splitlines() if ln.startswith("warning:")]


def convo(*texts: str) -> list[dict[str, Any]]:
    roles = ["user", "assistant"]
    out = [make_message(roles[i % 2], t) for i, t in enumerate(texts)]
    assert out[-1]["role"] == "user"
    return out


def count_near(line: str, placeholder: str, n: int) -> bool:
    """The count `n` sits next to `placeholder` in the line, on either side."""
    p = re.escape(placeholder)
    return bool(
        re.search(rf"{p}[^\[\n]*?\b{n}\b", line) or re.search(rf"\b{n}\b[^\[\n]*?{p}", line)
    )


PLACEHOLDER_TASK = make_task(
    "ph-task",
    conversation=convo("Hi [email]", "Thanks [email] and [email]", "Call [phone] about [scrubbed]"),
)
CLEAN_TASK = make_task("clean-task")


def check_warning(r: CliResult) -> None:
    assert r.returncode == 0, r.stderr
    lines = warning_lines(r.stderr)
    assert len(lines) == 1, r.stderr
    line = lines[0]
    assert "ph-task" in line
    assert count_near(line, "[email]", 3)
    assert count_near(line, "[phone]", 1)
    assert count_near(line, "[scrubbed]", 1)


def test_tasks_add_warns_about_placeholders(set_dir: Path, work: Path) -> None:
    f = write_json(work / "t.json", PLACEHOLDER_TASK)
    r = cli("tasks", "add", f, "--reason", "x", "--set", set_dir)
    check_warning(r)
    assert "warning:" not in r.stdout
    assert (set_dir / "tasks" / "ph-task.json").exists()  # still added


def test_tasks_add_warning_keeps_json_stdout(set_dir: Path, work: Path) -> None:
    f = write_json(work / "t.json", PLACEHOLDER_TASK)
    r = cli("tasks", "add", f, "--reason", "x", "--set", set_dir, "--json")
    check_warning(r)
    assert isinstance(r.json(), dict)


def test_tasks_add_stdout_is_the_same_with_and_without_a_placeholder(
    tmp_path: Path, work: Path
) -> None:
    plain = make_task("ph-task", conversation=convo("Hi there", "Thanks", "Call me"))
    a = cli("tasks", "add", write_json(work / "a.json", PLACEHOLDER_TASK), "--reason", "x",
            "--set", tmp_path / "sa")  # fmt: skip
    b = cli("tasks", "add", write_json(work / "b.json", plain), "--reason", "x",
            "--set", tmp_path / "sb")  # fmt: skip
    assert a.returncode == b.returncode == 0

    def shape(text: str, set_path: Path) -> str:
        text = text.replace(str(set_path), "<SET>")
        return re.sub(r"[0-9a-f]{12}|\d{4}-\d\d-\d\dT[\d:]+Z", "X", text)

    assert shape(a.stdout, tmp_path / "sa") == shape(b.stdout, tmp_path / "sb")
    assert warning_lines(b.stderr) == []


def test_tasks_add_without_placeholder_has_no_warning(set_dir: Path, work: Path) -> None:
    f = write_json(work / "t.json", CLEAN_TASK)
    r = cli("tasks", "add", f, "--reason", "x", "--set", set_dir)
    assert r.returncode == 0, r.stderr
    assert warning_lines(r.stderr) == []


def test_placeholder_in_a_check_value_is_not_a_conversation_placeholder(
    set_dir: Path, work: Path
) -> None:
    task = make_task("chk", checks=[make_check("c1", "contains", value="[email]")])
    r = cli("tasks", "add", write_json(work / "t.json", task), "--reason", "x", "--set", set_dir)
    assert r.returncode == 0, r.stderr
    assert warning_lines(r.stderr) == []


def test_tasks_edit_warns_about_placeholders(set_dir: Path, work: Path) -> None:
    seed_tasks(set_dir, work, make_task("ph-task"))
    f = write_json(work / "e.json", PLACEHOLDER_TASK)
    r = cli("tasks", "edit", f, "--reason", "x", "--set", set_dir)
    check_warning(r)


def test_tasks_edit_without_placeholder_has_no_warning(set_dir: Path, work: Path) -> None:
    seed_tasks(set_dir, work, make_task("clean-task"))
    f = write_json(work / "e.json", make_task("clean-task", tags=["new"]))
    r = cli("tasks", "edit", f, "--reason", "x", "--set", set_dir)
    assert r.returncode == 0, r.stderr
    assert warning_lines(r.stderr) == []


def from_trace(set_dir: Path, work: Path, texts: tuple[str, ...], cut: int) -> CliResult:
    msgs = [make_message("user" if i % 2 == 0 else "assistant", t) for i, t in enumerate(texts)]
    trace = write_json(work / "tr.json", make_trace("tr-9", msgs))
    checks = write_json(work / "checks.json", [make_check("c1", "contains", value="sorry")])
    return cli(
        "tasks", "from-trace", trace, "--cut", str(cut), "--id", "ph-task",
        "--checks", checks, "--reason", "x", "--set", set_dir,
    )  # fmt: skip


def test_from_trace_warns_about_placeholders_in_the_task_conversation(
    set_dir: Path, work: Path
) -> None:
    texts = ("Hi [email]", "Thanks [email] and [email]", "Call [phone] about [scrubbed]")
    r = from_trace(set_dir, work, texts, cut=2)
    check_warning(r)
    assert (set_dir / "tasks" / "ph-task.json").exists()


def test_from_trace_ignores_placeholders_after_the_cut(set_dir: Path, work: Path) -> None:
    texts = ("Hi there", "Sure", "Please call", "ok [email]", "again [phone]")
    r = from_trace(set_dir, work, texts, cut=2)
    assert r.returncode == 0, r.stderr
    assert warning_lines(r.stderr) == []


def test_from_trace_without_placeholder_has_no_warning(set_dir: Path, work: Path) -> None:
    r = from_trace(set_dir, work, ("Hi", "Sure", "Bye"), cut=2)
    assert r.returncode == 0, r.stderr
    assert warning_lines(r.stderr) == []


# ------------------------------------------------------------ progress lines

PROGRESS = re.compile(r"^(\S+) trial (\d+): (pass|fail|error)$")


def progress(stderr: str) -> list[tuple[str, int, str]]:
    out = []
    for ln in stderr.splitlines():
        m = PROGRESS.match(ln.strip())
        if m:
            out.append((m.group(1), int(m.group(2)), m.group(3)))
    return out


def assert_no_progress(stdout: str) -> None:
    assert not re.search(r"\btrial \d+: (pass|fail|error)\b", stdout), stdout


def test_run_prints_one_progress_line_per_finished_trial(
    tmp_path: Path, set_dir: Path, work: Path
) -> None:
    seed_tasks(set_dir, work, make_task("a"), make_task("b"), make_task("c"))
    r = planned_run(
        tmp_path, set_dir, "r1",
        {"a": ["pass", "pass"], "b": ["fail", "pass"], "c": ["error", "pass"]},
    )  # fmt: skip
    assert progress(r.stderr) == [
        ("a", 0, "pass"),
        ("a", 1, "pass"),
        ("b", 0, "fail"),
        ("b", 1, "pass"),
        ("c", 0, "error"),
        ("c", 1, "pass"),
    ]
    assert_no_progress(r.stdout)


def test_run_json_stdout_is_unchanged_by_progress(
    tmp_path: Path, set_dir: Path, work: Path
) -> None:
    seed_tasks(set_dir, work, make_task("a"), make_task("b"))
    agent = planned_agent(tmp_path, "agent-j", {"b/0": "fail"})
    r = cli(
        "run", "--agent", agent_command(agent), "--k", "1", "--label", "v1",
        "--run-id", "r1", "--set", set_dir, "--json",
    )  # fmt: skip
    assert r.returncode == 0, r.stderr
    assert set(r.json()) == {"run_id", "graded", "passed", "failed", "errors"}
    assert progress(r.stderr) == [("a", 0, "pass"), ("b", 0, "fail")]


def test_resume_prints_progress_only_for_trials_it_runs(
    tmp_path: Path, set_dir: Path, work: Path
) -> None:
    seed_tasks(set_dir, work, make_task("a"), make_task("c"))
    plan = {"c/0": "error"}
    agent = planned_agent(tmp_path, "agent-res", plan)
    cmd = agent_command(agent)
    first = cli(
        "run", "--agent", cmd, "--k", "2", "--label", "v1", "--run-id", "r1", "--set", set_dir
    )
    assert first.returncode == 0, first.stderr
    assert progress(first.stderr) == [
        ("a", 0, "pass"),
        ("a", 1, "pass"),
        ("c", 0, "error"),
        ("c", 1, "pass"),
    ]
    # The same command now succeeds on the trial that broke.
    (tmp_path / "agent-res.plan.json").write_text(json.dumps({}), encoding="utf-8")
    again = cli("run", "--resume", "r1", "--agent", cmd, "--set", set_dir)
    assert again.returncode == 0, again.stderr
    assert progress(again.stderr) == [("c", 0, "pass")]
    assert_no_progress(again.stdout)


JUDGE_SAYS_FAIL = "print(json.dumps({'grade': 'fail', 'reason': 'r'}))"


def test_rejudge_prints_progress_for_regraded_trials_only(
    tmp_path: Path, set_dir: Path, work: Path
) -> None:
    jq = make_check("jq", "judge", question="Is it good?")
    seed_tasks(set_dir, work, make_task("tc"), make_task("te"), make_task("tj", checks=[jq]))
    body = (
        "if req['task_id'] == 'te':\n"
        "    sys.stderr.write('agent crashed')\n"
        "    sys.exit(3)\n"
        "print(json.dumps({'reply': 'sorry'}))"
    )
    agent = write_agent(tmp_path, "agent-rj", body)
    old = judge_script(tmp_path, "judge-old", JUDGE_PASS_BODY)
    src = cli(
        "run", "--agent", agent_command(agent), "--judge", old, "--k", "1", "--label", "v1",
        "--run-id", "src", "--set", set_dir,
    )  # fmt: skip
    assert src.returncode == 0, src.stderr
    assert progress(src.stderr) == [("tc", 0, "pass"), ("te", 0, "error"), ("tj", 0, "pass")]
    new = judge_script(tmp_path, "judge-new", JUDGE_SAYS_FAIL)
    r = cli("rejudge", "src", "--run-id", "rj", "--judge", new, "--set", set_dir)
    assert r.returncode == 0, r.stderr
    # `te` has only an error row in the source: it is copied, so it gets no line.
    assert progress(r.stderr) == [("tc", 0, "pass"), ("tj", 0, "fail")]
    assert_no_progress(r.stdout)


def test_rejudge_json_stdout_is_unchanged_by_progress(
    tmp_path: Path, set_dir: Path, work: Path
) -> None:
    jq = make_check("jq", "judge", question="Is it good?")
    seed_tasks(set_dir, work, make_task("tj", checks=[jq]))
    agent = write_agent(tmp_path, "agent-rj2", "print(json.dumps({'reply': 'sorry'}))")
    old = judge_script(tmp_path, "judge-old", JUDGE_PASS_BODY)
    assert cli(
        "run", "--agent", agent_command(agent), "--judge", old, "--k", "1", "--label", "v1",
        "--run-id", "src", "--set", set_dir,
    ).returncode == 0  # fmt: skip
    broken = judge_script(tmp_path, "judge-dead", JUDGE_FAIL_BODY)
    r = cli("rejudge", "src", "--run-id", "rj", "--judge", broken, "--set", set_dir, "--json")
    assert r.returncode == 0, r.stderr
    assert set(r.json()) == {"run_id", "rejudged_from", "graded", "passed", "failed", "errors"}
    assert progress(r.stderr) == [("tj", 0, "error")]
