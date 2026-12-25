"""Step 3 acceptance tests: `metrics` and `diff` (SPEC sections 6, 7, 10).

Every expected number is computed here from the SPEC formulas, never by the tool's code.
`run` gives every task exactly `k` trials, so a task has n <= k graded trials. Cases with n > k
cannot be built through `run`; the tests use n == k and the exclusion case (n < k because of an
error).
"""

from __future__ import annotations

import json
import math
import re
from pathlib import Path
from typing import Any

import pytest
from conftest import (
    add_task,
    agent_command,
    changelog,
    cli,
    make_task,
    planned_agent,
    write_json,
)
from step8_support import half_width

Z = 1.96
T_TABLE = [
    12.706, 4.303, 3.182, 2.776, 2.571, 2.447, 2.365, 2.306, 2.262, 2.228,
    2.201, 2.179, 2.160, 2.145, 2.131, 2.120, 2.110, 2.101, 2.093, 2.086,
    2.080, 2.074, 2.069, 2.064, 2.060, 2.056, 2.052, 2.048, 2.045, 2.042,
]  # fmt: skip

TS = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
BLOCK_KEYS = {
    "tasks", "graded", "passed", "errors", "mean_pass_rate", "wilson_trials", "k", "pass_at_k",
    "pass_hat_k", "tasks_excluded", "per_task", "guardrails",
}  # fmt: skip
GUARD_KEYS = {
    "cost_usd_total", "cost_usd_mean", "cost_reported", "latency_ms_mean", "latency_reported",
    "turns_mean", "turns_reported", "judge_cost_usd", "judge_cost_reported",
}  # fmt: skip


# ------------------------------------------------------------ independent formulas


def wilson(passed: int, n: int) -> list[float]:
    p = passed / n
    denom = 1 + Z**2 / n
    centre = (p + Z**2 / (2 * n)) / denom
    half = Z * math.sqrt(p * (1 - p) / n + Z**2 / (4 * n**2)) / denom
    return [centre - half, centre + half]


def t_value(df: int) -> float:
    return T_TABLE[df - 1] if df <= 30 else 1.96


def paired_interval(ds: list[float]) -> tuple[float, float, float]:
    m = len(ds)
    mean = sum(ds) / m
    sd = math.sqrt(sum((d - mean) ** 2 for d in ds) / (m - 1))
    half = t_value(m - 1) * sd / math.sqrt(m)
    return mean, mean - half, mean + half


def expected_block(outcomes: dict[str, list[str]], k: int) -> dict[str, Any]:
    """Outcomes per task: a list of "pass" / "fail" / "error", one per trial."""
    per_task, at_k, hat_k = [], [], []
    graded = passed = errors = tasks = excluded = 0
    for tid in sorted(outcomes):
        o = outcomes[tid]
        n = sum(1 for x in o if x != "error")
        c = sum(1 for x in o if x == "pass")
        e = sum(1 for x in o if x == "error")
        graded, passed, errors = graded + n, passed + c, errors + e
        if n + e > 0:
            tasks += 1
        per_task.append(
            {"task_id": tid, "graded": n, "passed": c, "errors": e, "rate": c / n if n else None}
        )
        if n < k:
            excluded += 1
        else:
            at_k.append(1 - math.comb(n - c, k) / math.comb(n, k))
            hat_k.append(math.comb(c, k) / math.comb(n, k))
    return {
        "tasks": tasks,
        "graded": graded,
        "passed": passed,
        "errors": errors,
        "mean_pass_rate": passed / graded if graded else None,
        "wilson_trials": wilson(passed, graded) if graded else None,
        "k": k,
        "pass_at_k": sum(at_k) / len(at_k) if at_k else None,
        "pass_hat_k": sum(hat_k) / len(hat_k) if hat_k else None,
        "tasks_excluded": excluded,
        "per_task": per_task,
    }


def assert_block(
    block: dict[str, Any], exp: dict[str, Any], *, skip_excluded: bool = False
) -> None:
    assert set(block) == BLOCK_KEYS
    assert set(block["guardrails"]) == GUARD_KEYS
    for key in ("tasks", "graded", "passed", "errors", "k"):
        assert block[key] == exp[key], key
    if not skip_excluded:
        assert block["tasks_excluded"] == exp["tasks_excluded"]
    for key in ("mean_pass_rate", "pass_at_k", "pass_hat_k"):
        if exp[key] is None:
            assert block[key] is None, key
        else:
            assert block[key] == pytest.approx(exp[key]), key
    if exp["wilson_trials"] is None:
        assert block["wilson_trials"] is None
    else:
        assert block["wilson_trials"] == pytest.approx(exp["wilson_trials"])
    assert [r["task_id"] for r in block["per_task"]] == [r["task_id"] for r in exp["per_task"]]
    for got, want in zip(block["per_task"], exp["per_task"], strict=True):
        assert {x: got[x] for x in ("graded", "passed", "errors")} == {
            x: want[x] for x in ("graded", "passed", "errors")
        }
        if want["rate"] is None:
            assert got["rate"] is None
        else:
            assert got["rate"] == pytest.approx(want["rate"])


# ------------------------------------------------------------ builders


def seed(set_dir: Path, work: Path, *tasks: dict[str, Any]) -> None:
    for t in tasks:
        r = add_task(set_dir, work, t)
        assert r.returncode == 0, r.stderr


def make_run(
    tmp_path: Path,
    set_dir: Path,
    run_id: str,
    outcomes: dict[str, list[Any]],
    *,
    k: int | None = None,
    label: str = "v1",
    note: str | None = None,
) -> None:
    """Run the stub agent so each task's trials follow `outcomes` (strings or plan dicts)."""
    k = k if k is not None else max(len(v) for v in outcomes.values())
    plan = {f"{tid}/{i}": o for tid, os_ in outcomes.items() for i, o in enumerate(os_)}
    agent = planned_agent(tmp_path, f"agent-{run_id}", plan)
    args = [
        "run", "--agent", agent_command(agent), "--k", str(k), "--label", label,
        "--run-id", run_id, "--set", str(set_dir),
    ]  # fmt: skip
    if note is not None:
        args += ["--note", note]
    r = cli(*args)
    assert r.returncode != 2, r.stderr
    assert (set_dir / "runs" / run_id / "manifest.json").exists(), r.stderr


def results(outcomes: dict[str, list[Any]]) -> dict[str, list[str]]:
    return {
        t: [o if isinstance(o, str) else o["result"] for o in os_] for t, os_ in outcomes.items()
    }


def metrics(set_dir: Path, run_id: str, *extra: str) -> dict[str, Any]:
    r = cli("metrics", run_id, "--json", "--set", set_dir, *extra)
    assert r.returncode == 0, r.stderr
    return r.json()


def diff(set_dir: Path, a: str, b: str, *extra: str) -> dict[str, Any]:
    r = cli("diff", a, b, "--json", "--set", set_dir, *extra)
    assert r.returncode == 0, r.stderr
    return r.json()


def set_version(set_dir: Path) -> str:
    return cli("tasks", "list", "--json", "--set", set_dir).json()["set_version"]


def tasks_t(*ids: str, **overrides: Any) -> list[dict[str, Any]]:
    return [make_task(i, **overrides) for i in ids]


# ------------------------------------------------------------ metrics: counts and rates


def test_mean_pass_rate_errors_and_per_task(tmp_path: Path, set_dir: Path, work: Path) -> None:
    seed(set_dir, work, *tasks_t("c", "a", "b", "d"))
    out = {
        "a": ["pass", "pass", "pass"],
        "b": ["pass", "fail", "error"],
        "c": ["fail", "fail", "fail"],
        "d": ["error", "error", "error"],
    }
    make_run(tmp_path, set_dir, "r1", out, note="n1")
    m = metrics(set_dir, "r1")
    assert set(m) == {
        "run_id", "set_version", "agent_label", "k", "status", "overall", "splits", "withheld",
    }  # fmt: skip
    assert m["run_id"] == "r1"
    assert m["agent_label"] == "v1"
    assert m["k"] == 3
    assert m["status"] == "complete"
    assert m["set_version"] == set_version(set_dir)
    assert set(m["splits"]) == {"tune", "held_out", "regression"}
    exp = expected_block(out, 3)
    assert exp["graded"] == 8 and exp["passed"] == 4 and exp["errors"] == 4
    assert_block(m["overall"], exp, skip_excluded=True)
    assert [r["task_id"] for r in m["overall"]["per_task"]] == ["a", "b", "c", "d"]
    assert m["overall"]["per_task"][3]["rate"] is None
    assert m["overall"]["per_task"][3]["graded"] == 0
    assert m["overall"]["per_task"][3]["errors"] == 3
    assert m["overall"]["tasks"] == 4


def test_pass_at_k_and_pass_hat_k_hand_checked(tmp_path: Path, set_dir: Path, work: Path) -> None:
    seed(set_dir, work, *tasks_t("a", "b", "c"))
    out = {
        "a": ["pass", "pass", "pass"],
        "b": ["pass", "fail", "pass"],
        "c": ["fail", "fail", "fail"],
    }
    make_run(tmp_path, set_dir, "r1", out)
    block = metrics(set_dir, "r1")["overall"]
    assert block["k"] == 3
    assert block["pass_at_k"] == pytest.approx(2 / 3)
    assert block["pass_hat_k"] == pytest.approx(1 / 3)
    assert block["tasks_excluded"] == 0
    mean_rate = block["mean_pass_rate"]
    assert mean_rate == pytest.approx(5 / 9)
    assert block["pass_hat_k"] != pytest.approx(mean_rate**3)
    assert_block(block, expected_block(out, 3))


def test_k2_pass_at_and_hat(tmp_path: Path, set_dir: Path, work: Path) -> None:
    seed(set_dir, work, *tasks_t("a", "b", "c", "d"))
    out = {
        "a": ["pass", "pass"],
        "b": ["pass", "pass"],
        "c": ["pass", "fail"],
        "d": ["fail", "fail"],
    }
    make_run(tmp_path, set_dir, "r1", out)
    block = metrics(set_dir, "r1")["overall"]
    # mean_pass_rate = 5/8; pass@2 = (1+1+1+0)/4; pass^2 = (1+1+0+0)/4 = 1/2, not (5/8)**2
    assert block["mean_pass_rate"] == pytest.approx(5 / 8)
    assert block["pass_at_k"] == pytest.approx(3 / 4)
    assert block["pass_hat_k"] == pytest.approx(1 / 2)
    assert block["pass_hat_k"] != pytest.approx(block["mean_pass_rate"] ** 2)


def test_task_with_error_has_fewer_than_k_graded_and_is_excluded(
    tmp_path: Path, set_dir: Path, work: Path
) -> None:
    seed(set_dir, work, *tasks_t("a", "b", "c"))
    out = {
        "a": ["pass", "pass", "pass"],
        "b": ["pass", "pass", "error"],
        "c": ["pass", "fail", "fail"],
    }
    make_run(tmp_path, set_dir, "r1", out)
    block = metrics(set_dir, "r1")["overall"]
    assert block["tasks_excluded"] == 1
    # only a (3/3) and c (1/3) count
    assert block["pass_at_k"] == pytest.approx((1 + 1) / 2)
    assert block["pass_hat_k"] == pytest.approx((1 + 0) / 2)
    assert block["graded"] == 8
    assert block["errors"] == 1
    assert_block(block, expected_block(out, 3))


def test_wilson_interval_mixed(tmp_path: Path, set_dir: Path, work: Path) -> None:
    seed(set_dir, work, *tasks_t("a", "b"))
    out = {"a": ["pass", "pass", "pass", "fail"], "b": ["pass", "fail", "fail", "pass"]}
    make_run(tmp_path, set_dir, "r1", out)
    block = metrics(set_dir, "r1")["overall"]
    low, high = wilson(5, 8)
    assert block["wilson_trials"] == pytest.approx([low, high])
    assert block["mean_pass_rate"] == pytest.approx(5 / 8)


def test_wilson_all_pass_has_upper_one_and_nonzero_width(
    tmp_path: Path, set_dir: Path, work: Path
) -> None:
    seed(set_dir, work, *tasks_t("a", "b"))
    out = {"a": ["pass"] * 3, "b": ["pass"] * 3}
    make_run(tmp_path, set_dir, "r1", out)
    low, high = metrics(set_dir, "r1")["overall"]["wilson_trials"]
    assert high == pytest.approx(1.0)
    assert low < 1.0
    assert low == pytest.approx(wilson(6, 6)[0])


def test_wilson_all_fail_has_lower_zero_and_nonzero_width(
    tmp_path: Path, set_dir: Path, work: Path
) -> None:
    seed(set_dir, work, *tasks_t("a", "b"))
    out = {"a": ["fail"] * 3, "b": ["fail"] * 3}
    make_run(tmp_path, set_dir, "r1", out)
    low, high = metrics(set_dir, "r1")["overall"]["wilson_trials"]
    assert low == pytest.approx(0.0, abs=1e-9)
    assert high > 0.0
    assert high == pytest.approx(wilson(0, 6)[1])


def test_all_errors_gives_nulls(tmp_path: Path, set_dir: Path, work: Path) -> None:
    seed(set_dir, work, *tasks_t("a", "b"))
    out = {"a": ["error"] * 2, "b": ["error"] * 2}
    make_run(tmp_path, set_dir, "r1", out)
    block = metrics(set_dir, "r1")["overall"]
    assert block["graded"] == 0
    assert block["passed"] == 0
    assert block["errors"] == 4
    assert block["tasks"] == 2
    assert block["mean_pass_rate"] is None
    assert block["wilson_trials"] is None
    assert block["pass_at_k"] is None
    assert block["pass_hat_k"] is None
    assert [r["rate"] for r in block["per_task"]] == [None, None]
    g = block["guardrails"]
    assert g["cost_usd_total"] == 0
    assert g["cost_usd_mean"] is None
    assert g["latency_ms_mean"] is None
    assert g["turns_mean"] is None
    assert g["cost_reported"] == g["latency_reported"] == g["turns_reported"] == 0


# ------------------------------------------------------------ metrics: guardrails


def test_guardrails_only_over_reporting_trials(tmp_path: Path, set_dir: Path, work: Path) -> None:
    long_conv = [
        {"role": "user", "text": "one", "tool_calls": []},
        {"role": "assistant", "text": "two", "tool_calls": []},
        {"role": "user", "text": "three", "tool_calls": []},
        {"role": "assistant", "text": "four", "tool_calls": []},
        {"role": "user", "text": "five", "tool_calls": []},
        {"role": "assistant", "text": "six", "tool_calls": []},
        {"role": "user", "text": "seven", "tool_calls": []},
    ]
    seed(set_dir, work, make_task("a"), make_task("b", conversation=long_conv))
    out = {
        "a": [
            {"result": "pass", "cost_usd": 0.10, "latency_ms": 100},
            {"result": "pass", "cost_usd": 0.30, "latency_ms": 300},
        ],
        "b": ["pass", {"result": "fail", "cost_usd": 0.20}],
    }
    make_run(tmp_path, set_dir, "r1", out)
    g = metrics(set_dir, "r1")["overall"]["guardrails"]
    assert g["cost_reported"] == 3
    assert g["cost_usd_total"] == pytest.approx(0.60)
    assert g["cost_usd_mean"] == pytest.approx(0.20)
    assert g["latency_reported"] == 2
    assert g["latency_ms_mean"] == pytest.approx(200)
    # a: 2 assistant messages each trial (one in conversation + new reply); b: 3 + 1 = 4
    assert g["turns_reported"] == 4
    assert g["turns_mean"] == pytest.approx((2 + 2 + 4 + 4) / 4)


def test_guardrails_null_when_nothing_reported(tmp_path: Path, set_dir: Path, work: Path) -> None:
    seed(set_dir, work, *tasks_t("a"))
    make_run(tmp_path, set_dir, "r1", {"a": ["pass", "fail"]})
    g = metrics(set_dir, "r1")["overall"]["guardrails"]
    assert g["cost_usd_total"] == 0
    assert g["cost_usd_mean"] is None
    assert g["cost_reported"] == 0
    assert g["latency_ms_mean"] is None
    assert g["latency_reported"] == 0
    assert g["turns_reported"] == 2
    assert g["turns_mean"] == pytest.approx(2)


# ------------------------------------------------------------ metrics: splits


def test_splits_are_separate_and_add_up(tmp_path: Path, set_dir: Path, work: Path) -> None:
    seed(
        set_dir,
        work,
        make_task("t1"),
        make_task("t2", split="held_out"),
        make_task("t3", split="regression"),
        make_task("t4", split="tune"),
    )
    out = {
        "t1": ["pass", "fail"],
        "t2": ["fail", "fail"],
        "t3": ["pass", "pass"],
        "t4": ["pass", "error"],
    }
    make_run(tmp_path, set_dir, "r1", out)
    m = metrics(set_dir, "r1", "--include-held-out")  # SPEC 20.2: held-out rows need the flag
    by_split = {
        "tune": {t: out[t] for t in ("t1", "t4")},
        "held_out": {"t2": out["t2"]},
        "regression": {"t3": out["t3"]},
    }
    for name, sub in by_split.items():
        assert_block(m["splits"][name], expected_block(sub, 2))
    assert_block(m["overall"], expected_block(out, 2))
    for key in ("tasks", "graded", "passed", "errors"):
        assert sum(m["splits"][s][key] for s in by_split) == m["overall"][key]


def test_empty_split_block_has_nulls(tmp_path: Path, set_dir: Path, work: Path) -> None:
    seed(set_dir, work, make_task("t1"), make_task("t2", split="held_out"))
    make_run(tmp_path, set_dir, "r1", {"t1": ["pass"], "t2": ["fail"]})
    reg = metrics(set_dir, "r1")["splits"]["regression"]
    assert reg["tasks"] == 0
    assert reg["graded"] == 0
    assert reg["mean_pass_rate"] is None
    assert reg["wilson_trials"] is None
    assert reg["per_task"] == []


# ------------------------------------------------------------ metrics: text and errors


def test_metrics_unknown_run_exits_2(set_dir: Path) -> None:
    r = cli("metrics", "nope", "--set", set_dir)
    assert r.returncode == 2
    assert r.stderr.strip() != ""


def test_metrics_text_shows_numerator_denominator_and_wilson_label(
    tmp_path: Path, set_dir: Path, work: Path
) -> None:
    seed(set_dir, work, *tasks_t("a", "b", "c"))
    out = {
        "a": ["pass", "pass", "pass"],
        "b": ["pass", "pass", "fail"],
        "c": ["pass", "fail", "fail"],
    }
    make_run(tmp_path, set_dir, "r1", out)
    r = cli("metrics", "r1", "--set", set_dir)
    assert r.returncode == 0, r.stderr
    assert re.search(r"\b6\b", r.stdout)  # passed
    assert re.search(r"\b9\b", r.stdout)  # graded
    assert "wilson_trials" in r.stdout


# ------------------------------------------------------------ diff: shared tasks and blocks


def test_diff_shared_only_a_only_b_and_blocks_over_shared(
    tmp_path: Path, set_dir: Path, work: Path
) -> None:
    seed(set_dir, work, *tasks_t("t1", "t2", "t3"))
    a = {"t1": ["pass", "fail"], "t2": ["pass", "pass"], "t3": ["error", "error"]}
    b = {"t1": ["pass", "pass"], "t2": ["error", "error"], "t3": ["fail", "pass"]}
    make_run(tmp_path, set_dir, "ra", a, note="note a")
    make_run(tmp_path, set_dir, "rb", b, note="note b")
    d = diff(set_dir, "ra", "rb")
    assert set(d) == {
        "a", "b", "shared_tasks", "only_a", "only_b", "paired", "flips", "noise_floor", "triage",
        "warnings", "call", "withheld",
    }  # fmt: skip
    assert d["shared_tasks"] == 1
    assert d["only_a"] == ["t2"]
    assert d["only_b"] == ["t3"]
    assert set(d["a"]) == {"run_id", "agent_label", "note", "set_version", "overall", "splits"}
    assert d["a"]["run_id"] == "ra" and d["b"]["run_id"] == "rb"
    assert d["a"]["note"] == "note a" and d["b"]["note"] == "note b"
    assert d["a"]["agent_label"] == "v1"
    assert d["a"]["set_version"] == set_version(set_dir)
    assert_block(d["a"]["overall"], expected_block({"t1": a["t1"]}, 2))
    assert_block(d["b"]["overall"], expected_block({"t1": b["t1"]}, 2))
    assert_block(d["a"]["splits"]["tune"], expected_block({"t1": a["t1"]}, 2))
    assert d["paired"]["m"] == 1
    assert d["paired"]["mean"] == pytest.approx(0.5)
    assert d["paired"]["low"] is None and d["paired"]["high"] is None


def test_diff_paired_mean_and_t_interval_m4(tmp_path: Path, set_dir: Path, work: Path) -> None:
    seed(set_dir, work, *tasks_t("t1", "t2", "t3", "t4"))
    a = {
        "t1": ["pass", "pass"],
        "t2": ["pass", "fail"],
        "t3": ["fail", "pass"],
        "t4": ["fail", "fail"],
    }
    b = {
        "t1": ["pass", "fail"],
        "t2": ["pass", "pass"],
        "t3": ["pass", "pass"],
        "t4": ["pass", "fail"],
    }
    make_run(tmp_path, set_dir, "ra", a)
    make_run(tmp_path, set_dir, "rb", b)
    d = diff(set_dir, "ra", "rb")
    mean, low, high = paired_interval([-0.5, 0.5, 0.5, 0.5])
    assert d["paired"]["m"] == 4
    assert d["paired"]["mean"] == pytest.approx(mean)
    assert d["paired"]["low"] == pytest.approx(low)
    assert d["paired"]["high"] == pytest.approx(high)
    assert d["paired"]["mean"] == pytest.approx(0.25)
    assert d["paired"]["high"] == pytest.approx(0.25 + 3.182 * 0.5 / 2)


def test_diff_paired_m3_uses_df2(tmp_path: Path, set_dir: Path, work: Path) -> None:
    seed(set_dir, work, *tasks_t("t1", "t2", "t3"))
    a = {"t1": ["fail", "fail"], "t2": ["pass", "fail"], "t3": ["pass", "pass"]}
    b = {"t1": ["pass", "pass"], "t2": ["pass", "fail"], "t3": ["pass", "fail"]}
    make_run(tmp_path, set_dir, "ra", a)
    make_run(tmp_path, set_dir, "rb", b)
    d = diff(set_dir, "ra", "rb")
    mean, low, high = paired_interval([1.0, 0.0, -0.5])
    assert d["paired"]["m"] == 3
    assert d["paired"]["mean"] == pytest.approx(mean)
    assert d["paired"]["low"] == pytest.approx(low)
    assert d["paired"]["high"] == pytest.approx(high)


def test_diff_all_differences_equal_gives_zero_width(
    tmp_path: Path, set_dir: Path, work: Path
) -> None:
    seed(set_dir, work, *tasks_t("t1", "t2"))
    make_run(tmp_path, set_dir, "ra", {"t1": ["fail", "pass"], "t2": ["pass", "fail"]})
    make_run(tmp_path, set_dir, "rb", {"t1": ["pass", "pass"], "t2": ["pass", "pass"]})
    p = diff(set_dir, "ra", "rb")["paired"]
    assert p["m"] == 2
    assert p["mean"] == pytest.approx(0.5)
    assert p["low"] == pytest.approx(0.5)
    assert p["high"] == pytest.approx(0.5)


def test_diff_flips(tmp_path: Path, set_dir: Path, work: Path) -> None:
    seed(set_dir, work, *tasks_t("t1", "t2", "t3", "t4", "t5"))
    a = {
        "t1": ["pass"] * 3,  # 1.0 -> 2/3: pass_to_fail
        "t2": ["pass", "pass", "fail"],  # 2/3 -> 1.0: fail_to_pass
        "t3": ["pass", "pass", "fail"],  # 2/3 -> 1/3: neither
        "t4": ["fail"] * 3,  # 0 -> 1/3: neither
        "t5": ["pass"] * 3,  # 1.0 -> 1.0: neither
    }
    b = {
        "t1": ["pass", "pass", "fail"],
        "t2": ["pass"] * 3,
        "t3": ["pass", "fail", "fail"],
        "t4": ["fail", "fail", "pass"],
        "t5": ["pass"] * 3,
    }
    make_run(tmp_path, set_dir, "ra", a)
    make_run(tmp_path, set_dir, "rb", b)
    flips = diff(set_dir, "ra", "rb")["flips"]
    assert set(flips) == {"pass_to_fail", "fail_to_pass"}
    p2f = sorted(flips["pass_to_fail"], key=lambda x: x["task_id"])
    f2p = sorted(flips["fail_to_pass"], key=lambda x: x["task_id"])
    assert [x["task_id"] for x in p2f] == ["t1"]
    assert p2f[0]["rate_a"] == pytest.approx(1.0)
    assert p2f[0]["rate_b"] == pytest.approx(2 / 3)
    assert [x["task_id"] for x in f2p] == ["t2"]
    assert f2p[0]["rate_a"] == pytest.approx(2 / 3)
    assert f2p[0]["rate_b"] == pytest.approx(1.0)


def test_diff_run_with_itself(tmp_path: Path, set_dir: Path, work: Path) -> None:
    seed(set_dir, work, *tasks_t("t1", "t2", "t3"))
    make_run(
        tmp_path,
        set_dir,
        "ra",
        {"t1": ["pass", "fail"], "t2": ["pass", "pass"], "t3": ["fail", "fail"]},
    )
    d = diff(set_dir, "ra", "ra")
    assert d["shared_tasks"] == 3
    assert d["only_a"] == [] and d["only_b"] == []
    assert d["paired"]["m"] == 3
    assert d["paired"]["mean"] == pytest.approx(0.0)
    assert d["flips"] == {"pass_to_fail": [], "fail_to_pass": []}
    assert d["warnings"] == []


def test_diff_triage_counts_untriaged_failures_on_shared_tasks(
    tmp_path: Path, set_dir: Path, work: Path
) -> None:
    seed(set_dir, work, *tasks_t("t1", "t2", "t3"))
    a = {"t1": ["pass", "fail"], "t2": ["fail", "fail"], "t3": ["fail", "fail"]}
    b = {"t1": ["fail", "fail"], "t2": ["pass", "pass"], "t3": ["error", "error"]}
    make_run(tmp_path, set_dir, "ra", a)
    make_run(tmp_path, set_dir, "rb", b)
    tri = diff(set_dir, "ra", "rb")["triage"]
    assert set(tri) == {"a", "b"}
    assert tri["a"]["untriaged"] == 3  # t1 once, t2 twice; t3 is not shared
    assert tri["b"]["untriaged"] == 2
    for side in ("a", "b"):
        assert all(v == 0 for name, v in tri[side].items() if name != "untriaged")


def test_diff_unknown_run_exits_2(tmp_path: Path, set_dir: Path, work: Path) -> None:
    seed(set_dir, work, *tasks_t("t1"))
    make_run(tmp_path, set_dir, "ra", {"t1": ["pass"]})
    assert cli("diff", "ra", "nope", "--set", set_dir).returncode == 2
    assert cli("diff", "nope", "ra", "--set", set_dir).returncode == 2


def test_diff_text_output_runs(tmp_path: Path, set_dir: Path, work: Path) -> None:
    seed(set_dir, work, *tasks_t("t1"))
    make_run(tmp_path, set_dir, "ra", {"t1": ["pass"]})
    r = cli("diff", "ra", "ra", "--set", set_dir)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() != ""


# ------------------------------------------------------------ diff: warnings


def test_warning_set_version_differs(tmp_path: Path, set_dir: Path, work: Path) -> None:
    seed(set_dir, work, *tasks_t("t1", "t2"))
    make_run(tmp_path, set_dir, "ra", {"t1": ["pass"], "t2": ["pass"]})
    edited = write_json(work / "t2.edit.json", make_task("t2", tags=["changed"]))
    r = cli("tasks", "edit", edited, "--reason", "tweak", "--set", set_dir)
    assert r.returncode == 0, r.stderr
    assert len(changelog(set_dir)) == 3
    make_run(tmp_path, set_dir, "rb", {"t1": ["pass"], "t2": ["fail"]})
    d = diff(set_dir, "ra", "rb")
    assert d["warnings"] == ["set_version_differs"]
    assert d["shared_tasks"] == 2
    assert d["a"]["set_version"] != d["b"]["set_version"]


def test_warning_k_differs(tmp_path: Path, set_dir: Path, work: Path) -> None:
    seed(set_dir, work, *tasks_t("t1"))
    make_run(tmp_path, set_dir, "ra", {"t1": ["pass"]})
    make_run(tmp_path, set_dir, "rb", {"t1": ["pass", "fail"]})
    d = diff(set_dir, "ra", "rb")
    assert d["warnings"] == ["k_differs"]
    assert d["a"]["overall"]["k"] == 1
    assert d["b"]["overall"]["k"] == 2


# ------------------------------------------------------------ diff: noise floor


def two_runs_for_floor(tmp_path: Path, set_dir: Path, work: Path) -> None:
    """Set with t1, t2 and runs ra, rb: paired differences -0.5 and 0 (mean -0.25)."""
    seed(set_dir, work, *tasks_t("t1", "t2"))
    make_run(tmp_path, set_dir, "ra", {"t1": ["pass", "pass"], "t2": ["fail", "fail"]})
    make_run(tmp_path, set_dir, "rb", {"t1": ["pass", "fail"], "t2": ["fail", "fail"]})


def floor_file(set_dir: Path) -> dict[str, Any]:
    return json.loads((set_dir / "noise_floor.json").read_text(encoding="utf-8"))


# SPEC s12: the stored floor is the 95% half-width t * sd / sqrt(m) of the paired differences.
FLOOR_AB = half_width([-0.5, 0.0])


def test_save_noise_floor(tmp_path: Path, set_dir: Path, work: Path) -> None:
    two_runs_for_floor(tmp_path, set_dir, work)
    d = diff(set_dir, "ra", "rb", "--save-noise-floor")
    assert d["paired"]["mean"] == pytest.approx(-0.25)
    assert d["noise_floor_saved"] == {"value": pytest.approx(FLOOR_AB), "replaced": False}
    stored = floor_file(set_dir)
    assert stored["schema"] == "triana-evals/1"
    assert set(stored) == {"schema", "entries"}
    entry = stored["entries"][set_version(set_dir)]
    assert set(entry) == {"value", "method", "run_a", "run_b", "time"}
    assert entry["method"] == "t_half_width"
    assert entry["value"] == pytest.approx(FLOOR_AB)
    assert entry["run_a"] == "ra" and entry["run_b"] == "rb"
    assert TS.match(entry["time"])


def test_save_noise_floor_again_replaces(tmp_path: Path, set_dir: Path, work: Path) -> None:
    two_runs_for_floor(tmp_path, set_dir, work)
    diff(set_dir, "ra", "rb", "--save-noise-floor")
    d = diff(set_dir, "ra", "ra", "--save-noise-floor")
    assert d["noise_floor_saved"] == {"value": pytest.approx(0.0), "replaced": True}
    entries = floor_file(set_dir)["entries"]
    assert len(entries) == 1
    assert entries[set_version(set_dir)]["value"] == pytest.approx(0.0)


def test_save_noise_floor_different_labels_exits_2(
    tmp_path: Path, set_dir: Path, work: Path
) -> None:
    seed(set_dir, work, *tasks_t("t1", "t2"))
    make_run(tmp_path, set_dir, "ra", {"t1": ["pass"], "t2": ["pass"]}, label="v1")
    make_run(tmp_path, set_dir, "rb", {"t1": ["pass"], "t2": ["pass"]}, label="v2")
    r = cli("diff", "ra", "rb", "--save-noise-floor", "--set", set_dir)
    assert r.returncode == 2
    assert not (set_dir / "noise_floor.json").exists()


def test_save_noise_floor_different_set_versions_exits_2(
    tmp_path: Path, set_dir: Path, work: Path
) -> None:
    seed(set_dir, work, *tasks_t("t1", "t2"))
    make_run(tmp_path, set_dir, "ra", {"t1": ["pass"], "t2": ["pass"]})
    edited = write_json(work / "t1.edit.json", make_task("t1", tags=["changed"]))
    assert cli("tasks", "edit", edited, "--reason", "tweak", "--set", set_dir).returncode == 0
    make_run(tmp_path, set_dir, "rb", {"t1": ["pass"], "t2": ["pass"]})
    r = cli("diff", "ra", "rb", "--save-noise-floor", "--set", set_dir)
    assert r.returncode == 2
    assert not (set_dir / "noise_floor.json").exists()


def test_noise_floor_verdicts_with_a_wide_floor(tmp_path: Path, set_dir: Path, work: Path) -> None:
    two_runs_for_floor(tmp_path, set_dir, work)
    diff(set_dir, "ra", "rb", "--save-noise-floor")
    # rc: t1 2/2, t2 1/2 -> d = 0, 0.5 -> mean 0.25
    make_run(tmp_path, set_dir, "rc", {"t1": ["pass", "pass"], "t2": ["pass", "fail"]})
    # rd: t1 2/2, t2 2/2 -> d = 0, 1.0 -> mean 0.5
    make_run(tmp_path, set_dir, "rd", {"t1": ["pass", "pass"], "t2": ["pass", "pass"]})
    # re: identical to ra -> mean 0
    make_run(tmp_path, set_dir, "re", {"t1": ["pass", "pass"], "t2": ["fail", "fail"]})
    for other in ("rc", "rd", "re"):
        nf = diff(set_dir, "ra", other)["noise_floor"]
        assert nf["value"] == pytest.approx(FLOOR_AB), other
        assert nf["verdict"] == "inside", other  # every mean is below the wide floor


def test_noise_floor_verdicts_with_a_zero_floor(tmp_path: Path, set_dir: Path, work: Path) -> None:
    two_runs_for_floor(tmp_path, set_dir, work)
    # r0 repeats ra exactly, so every paired difference is 0 and the floor is 0.
    make_run(tmp_path, set_dir, "r0", {"t1": ["pass", "pass"], "t2": ["fail", "fail"]})
    d = diff(set_dir, "ra", "r0", "--save-noise-floor")
    assert d["noise_floor_saved"]["value"] == pytest.approx(0.0)
    make_run(tmp_path, set_dir, "rc", {"t1": ["pass", "pass"], "t2": ["pass", "fail"]})
    # Mean 0 against floor 0: equal counts as inside. Mean -0.25 and 0.25: outside.
    assert diff(set_dir, "ra", "r0")["noise_floor"]["verdict"] == "inside"
    assert diff(set_dir, "ra", "rb")["noise_floor"]["verdict"] == "outside"
    assert diff(set_dir, "ra", "rc")["noise_floor"]["verdict"] == "outside"


def test_noise_floor_unknown_when_nothing_stored(tmp_path: Path, set_dir: Path, work: Path) -> None:
    two_runs_for_floor(tmp_path, set_dir, work)
    nf = diff(set_dir, "ra", "rb")["noise_floor"]
    assert nf["value"] is None
    assert nf["verdict"] == "unknown"


def test_noise_floor_unknown_when_set_versions_differ(
    tmp_path: Path, set_dir: Path, work: Path
) -> None:
    seed(set_dir, work, *tasks_t("t1", "t2"))
    both = ["pass", "pass"]
    make_run(tmp_path, set_dir, "r0", {"t1": both, "t2": both})
    edited = write_json(work / "t1.edit.json", make_task("t1", tags=["changed"]))
    assert cli("tasks", "edit", edited, "--reason", "tweak", "--set", set_dir).returncode == 0
    make_run(tmp_path, set_dir, "r1", {"t1": both, "t2": both})
    make_run(tmp_path, set_dir, "r2", {"t1": ["pass", "fail"], "t2": both})
    diff(set_dir, "r1", "r2", "--save-noise-floor")
    assert diff(set_dir, "r0", "r2")["noise_floor"]["verdict"] == "unknown"
