"""Step 10 acceptance tests: dashboard tabs, run comparison data, warnings (SPEC section 14).

The page is drawn by inline script, so only the ids of 14.1 are checked in the HTML. The data
element is the contract (14.2). Every set is hand-built with stub sockets (see step10_support.py)
and the comparison numbers are checked against `diff --json` and `tasks health --json`.

Spec readings chosen (also listed in the author's report):
- `reason` is not set (falsy) on a comparable pair.
- In a pair that is not comparable, `shared_tasks`, `mean_diff`, `interval` and `noise_floor` are
  all null (the spec says every number is null); `flip_counts` and `verdict` are not checked.
- `no_noise_floor` and the other set-level warning carry `run_id` null; the others name the run.
- Per-check counts group by `check_id` across tasks. A check that never ran in a graded trial is
  not listed. `errors` stays 0 because an errored trial has no trial row.
- `error_reasons` counts every error row of the run, held-out tasks included, by reason code.
"""

from __future__ import annotations

import itertools
import re
from collections import Counter
from pathlib import Path
from typing import Any

import pytest
from conftest import cli, error_rows, trial_rows, without_data_uris
from step9_support import dashboard, data_of
from step10_support import (
    HELD,
    HELD_CHECK,
    HELD_TAG,
    P_ORDER,
    P_RUNS,
    P_TASKS,
    PAIR_KEYS,
    Sets,
    build_all,
    diff_json,
    health_json,
)

TABS = ("runs", "tasks", "time")  # SPEC 16.4 removed the tab buttons and the compare panel


class Built:
    """The dashboard written once for every hand-built set."""

    def __init__(self, sets: Sets, out: Path, stdout: str) -> None:
        self.sets = sets
        self.out = out
        self.text = out.read_text(encoding="utf-8")
        self.stdout = stdout
        self.data = data_of(out)
        self.by_name: dict[str, dict[str, Any]] = {s["name"]: s for s in self.data["sets"]}

    def dir(self, name: str) -> Path:
        return self.sets.dirs[name]

    def pairs(self, name: str) -> dict[tuple[str, str], dict[str, Any]]:
        return {(p["run_a"], p["run_b"]): p for p in self.by_name[name]["pairs"]}

    def runs(self, name: str) -> dict[str, dict[str, Any]]:
        return {r["run_id"]: r for r in self.by_name[name]["runs"]}

    def warnings(self, name: str) -> set[tuple[str, str | None]]:
        listed = [(w["code"], w["run_id"]) for w in self.by_name[name]["warnings"]]
        assert len(listed) == len(set(listed)), "a warning is listed twice"
        return set(listed)


@pytest.fixture(scope="module")
def built(tmp_path_factory: pytest.TempPathFactory) -> Built:
    sets = build_all(tmp_path_factory.mktemp("sets"))
    out = tmp_path_factory.mktemp("page") / "dash.html"
    args: list[str | Path] = []
    for name, directory in sets.dirs.items():
        args += ["--set", f"{name}={directory}"]
    r = dashboard(*args, "--out", out, "--json")
    assert r.returncode == 0, r.stderr
    return Built(sets, out, r.stdout)


def same(actual: Any, expected: float | None) -> None:
    if expected is None:
        assert actual is None
    else:
        assert actual == pytest.approx(expected)


def assert_matches_diff(entry: dict[str, Any], report: dict[str, Any]) -> None:
    """The dashboard numbers for a pair are the numbers `diff A B --json` reports."""
    paired, floor = report["paired"], report["noise_floor"]
    assert entry["comparable"] is True
    assert entry["shared_tasks"] == report["shared_tasks"]
    same(entry["mean_diff"], paired["mean"])
    if paired["low"] is None:
        assert entry["interval"] is None
    else:
        assert entry["interval"] == pytest.approx([paired["low"], paired["high"]])
    same(entry["noise_floor"], floor["value"])
    assert entry["verdict"] == floor["verdict"]


def expected_call(report: dict[str, Any]) -> str:
    """The `call` rule of 14.2, written out again from the numbers `diff` reports."""
    paired, floor = report["paired"], report["noise_floor"]
    if floor["value"] is None or paired["mean"] is None:
        return "unknown"
    low, high = paired["low"], paired["high"]
    if low is None or high is None or low <= 0 <= high or floor["verdict"] != "outside":
        return "cannot_tell"
    return "better" if paired["mean"] > 0 else "worse"


# ------------------------------------------------------------ 14.1 page layout


@pytest.mark.parametrize("tab", TABS)
def test_panel_exists(built: Built, tab: str) -> None:
    assert f'id="{tab}"' in built.text


@pytest.mark.parametrize("element", ["summary", "grid", "set-picker", "run-a", "run-b"])
def test_other_page_ids_exist(built: Built, element: str) -> None:
    assert built.text.count(f'id="{element}"') == 1


def test_file_is_still_self_contained(built: Built) -> None:
    assert "http://" not in built.text
    assert "https://" not in built.text
    assert not re.search(r"<script[^>]*\bsrc\s*=", built.text, re.IGNORECASE)
    assert not re.search(r"<link\b(?![^>]*\brel\s*=\s*[\"']?icon)", built.text, re.IGNORECASE)
    assert "@import" not in built.text
    assert built.text.count('id="triana-evals-data"') == 1


def test_json_flag_prints_the_embedded_object(built: Built) -> None:
    import json

    assert json.loads(built.stdout) == built.data


# ------------------------------------------------------------ fixtures behave as designed
# These do not need the feature: they prove the hand-built sets exercise what the tests below
# assume, so a failure there points at the dashboard and not at the fixture.


def test_fixture_floor_cases_are_as_designed(built: Built) -> None:
    p = built.dir("P")
    inside = diff_json(p, "a1", "a2")["noise_floor"]
    assert inside["value"] is not None and inside["value"] > 0
    assert inside["verdict"] == "inside"
    wide = diff_json(p, "ma", "mb")
    assert wide["noise_floor"]["verdict"] == "outside"
    assert wide["paired"]["low"] < 0 < wide["paired"]["high"]
    for a, b, sign in (("lo", "a1", 1), ("lo", "ma", 1), ("a1", "lo2", -1), ("a1", "mb", -1)):
        report = diff_json(p, a, b)
        assert report["noise_floor"]["verdict"] == "outside", (a, b)
        interval = (report["paired"]["low"], report["paired"]["high"])
        assert sign * interval[0] > 0 or sign * interval[1] > 0, (a, b)
        assert (report["paired"]["mean"] > 0) == (sign > 0)
    assert diff_json(p, "lo", "lo2")["paired"]["mean"] == 0


def test_fixture_held_out_task_flips_in_diff_and_has_a_health_row(built: Built) -> None:
    report = diff_json(built.dir("P"), "lo", "a1", "--include-held-out")
    assert HELD in [x["task_id"] for x in report["flips"]["fail_to_pass"]]
    health = health_json(built.dir("H"), "--include-held-out")
    assert HELD in [row["id"] for row in health["tasks"]]
    flags = {row["id"]: row["flags"] for row in health["tasks"]}
    assert "always_pass" in flags["h-pass"]
    assert "always_fail" in flags["h-fail"]
    assert "half_pass" in flags["h-half"]
    assert "never_run" in flags["h-never"]
    assert "h-old" not in flags


def test_fixture_judge_and_overlap_cases_are_as_designed(built: Built) -> None:
    j = built.dir("J")
    for a, b in (("ja", "jb"), ("ja", "jc"), ("ja", "jd"), ("jb", "jc"), ("jc", "jd")):
        r = cli("diff", a, b, "--json", "--set", j)
        assert r.returncode == 2, (a, b)
    assert cli("diff", "jb", "jd", "--json", "--set", j).returncode == 0
    nothing = diff_json(built.dir("N"), "nx", "ny")
    assert nothing["shared_tasks"] == 0


def test_fixture_error_and_marker_text_are_planted(built: Built) -> None:
    reasons = Counter(row["reason"] for row in error_rows(built.dir("C"), "crun"))
    assert len(reasons) == 2
    assert reasons["check_error"] == 2
    private = built.dir("R")
    assert any("ZQXERRDETAIL" in row["detail"] for row in error_rows(private, "r-one"))
    reason_text = " ".join(
        c["reason"] or "" for row in trial_rows(private, "r-one") for c in row["checks"]
    )
    assert "ZQXVALUE" in reason_text
    assert "ZQXJREASON" in reason_text


# ------------------------------------------------------------ 14.2 pairs


def test_one_pair_per_unordered_pair_of_complete_runs_older_first(built: Built) -> None:
    listed = [(p["run_a"], p["run_b"]) for p in built.by_name["P"]["pairs"]]
    assert sorted(listed) == sorted(itertools.combinations(P_ORDER, 2))
    assert len(listed) == len(set(listed)) == 15
    # `inc` is still running, so it is in no pair.
    assert all("inc" not in pair for pair in listed)


def test_every_pair_has_exactly_the_documented_fields(built: Built) -> None:
    for name in ("P", "V", "J", "N", "O"):
        assert built.by_name[name]["pairs"], name
        for entry in built.by_name[name]["pairs"]:
            assert set(entry) == PAIR_KEYS, name
            assert set(entry["flips"]) == {"pass_to_fail", "fail_to_pass"}
            assert set(entry["flip_counts"]) == {"pass_to_fail", "fail_to_pass"}


def test_sets_with_fewer_than_two_complete_runs_have_no_pairs(built: Built) -> None:
    assert built.by_name["E"]["pairs"] == []
    assert built.by_name["C"]["pairs"] == []


def test_pair_numbers_equal_diff_for_every_pair(built: Built) -> None:
    for (a, b), entry in built.pairs("P").items():
        assert_matches_diff(entry, diff_json(built.dir("P"), a, b))


def test_pair_flips_leave_out_held_out_tasks_and_counts_keep_them(built: Built) -> None:
    for (a, b), entry in built.pairs("P").items():
        report = diff_json(built.dir("P"), a, b, "--include-held-out")
        for kind in ("pass_to_fail", "fail_to_pass"):
            from_diff = sorted(x["task_id"] for x in report["flips"][kind])
            assert sorted(entry["flips"][kind]) == [t for t in from_diff if t != HELD], (a, b)
            assert entry["flip_counts"][kind] == len(from_diff), (a, b)


def test_pair_flip_example_with_known_ids_and_counts(built: Built) -> None:
    up = built.pairs("P")[("lo", "a1")]
    assert sorted(up["flips"]["fail_to_pass"]) == sorted(P_TASKS)
    assert up["flips"]["pass_to_fail"] == []
    assert up["flip_counts"] == {"pass_to_fail": 0, "fail_to_pass": 9}
    down = built.pairs("P")[("a1", "lo2")]
    assert sorted(down["flips"]["pass_to_fail"]) == sorted(P_TASKS)
    assert down["flip_counts"] == {"pass_to_fail": 9, "fail_to_pass": 0}


def test_call_follows_the_rule_for_every_pair_with_a_noise_floor(built: Built) -> None:
    for (a, b), entry in built.pairs("P").items():
        assert entry["call"] == expected_call(diff_json(built.dir("P"), a, b)), (a, b)


@pytest.mark.parametrize(
    ("pair", "call"),
    [
        (("lo", "a1"), "better"),  # every task up, interval above 0, outside the floor
        (("lo", "ma"), "better"),  # mixed but clearly up
        (("a1", "lo2"), "worse"),
        (("a1", "mb"), "worse"),
        (("a1", "a2"), "cannot_tell"),  # inside the noise floor
        (("lo", "lo2"), "cannot_tell"),  # no change at all
        (("ma", "mb"), "cannot_tell"),  # outside the floor, but the interval includes 0
    ],
)
def test_call_on_hand_built_pairs(built: Built, pair: tuple[str, str], call: str) -> None:
    assert built.pairs("P")[pair]["call"] == call


def test_calls_are_all_from_the_allowed_words(built: Built) -> None:
    for name in built.by_name:
        for entry in built.by_name[name]["pairs"]:
            assert entry["call"] in {"better", "worse", "cannot_tell", "unknown"}


def test_comparable_pair_has_no_reason(built: Built) -> None:
    for entry in built.by_name["P"]["pairs"]:
        assert entry["comparable"] is True
        assert not entry["reason"]


def test_call_is_unknown_when_the_set_has_no_noise_floor(built: Built) -> None:
    # V: va ran under an older set version, vb and vc under the current one; no floor is stored.
    for (a, b), entry in built.pairs("V").items():
        assert_matches_diff(entry, diff_json(built.dir("V"), a, b))
        assert entry["noise_floor"] is None
        assert entry["verdict"] == "unknown"
        assert entry["call"] == "unknown"
    # The numbers are real: going from all-fail to all-pass is a mean difference of 1.
    assert built.pairs("V")[("va", "vb")]["mean_diff"] == pytest.approx(1.0)


def test_call_is_unknown_when_the_stored_noise_floor_is_of_the_old_method(built: Built) -> None:
    ((_, entry),) = built.pairs("O").items()
    assert entry["noise_floor"] is None
    assert entry["verdict"] == "unknown"
    assert entry["call"] == "unknown"


def test_pairs_graded_by_different_judges_are_not_comparable(built: Built) -> None:
    pairs = built.pairs("J")
    assert len(pairs) == 6
    differing = [("ja", "jb"), ("ja", "jc"), ("ja", "jd"), ("jb", "jc"), ("jc", "jd")]
    for key in differing:
        entry = pairs[key]
        assert entry["comparable"] is False, key
        assert entry["reason"] == "judge_differs", key
        assert entry["shared_tasks"] is None, key
        assert entry["mean_diff"] is None, key
        assert entry["interval"] is None, key
        assert entry["noise_floor"] is None, key
        assert entry["flips"] == {"pass_to_fail": [], "fail_to_pass": []}, key
        assert entry["call"] == "unknown", key


def test_pair_with_the_same_judge_is_compared_even_though_others_are_not(built: Built) -> None:
    entry = built.pairs("J")[("jb", "jd")]
    assert_matches_diff(entry, diff_json(built.dir("J"), "jb", "jd"))
    assert entry["flips"]["pass_to_fail"] == ["j3"]
    assert entry["flip_counts"] == {"pass_to_fail": 1, "fail_to_pass": 0}
    assert entry["call"] == "unknown"  # no noise floor stored for this judge


def test_pair_with_no_shared_graded_task_is_not_comparable(built: Built) -> None:
    ((_, entry),) = built.pairs("N").items()
    assert entry["comparable"] is False
    assert entry["reason"] == "no_shared_tasks"
    assert entry["shared_tasks"] is None
    assert entry["mean_diff"] is None
    assert entry["interval"] is None
    assert entry["noise_floor"] is None
    assert entry["flips"] == {"pass_to_fail": [], "fail_to_pass": []}
    assert entry["call"] == "unknown"


# ------------------------------------------------------------ 14.2 warnings


def test_warnings_have_code_and_run_id_only(built: Built) -> None:
    for name in built.by_name:
        for w in built.by_name[name]["warnings"]:
            assert set(w) == {"code", "run_id"}
            assert w["code"] in {
                "no_noise_floor", "judge_unpinned", "high_error_rate", "run_incomplete",
                "single_trial",
            }  # fmt: skip


def test_each_warning_code_on_the_set_built_to_trigger_it(built: Built) -> None:
    # W: one run per code, plus runs that must stay quiet (wa clean, wd exactly 10% errors,
    # wg judge with a lock) and no noise floor stored.
    assert built.warnings("W") == {
        ("no_noise_floor", None),
        ("single_trial", "wb"),
        ("high_error_rate", "wc"),
        ("run_incomplete", "we"),
        ("judge_unpinned", "wf"),
    }


def test_warning_set_with_a_running_run_only(built: Built) -> None:
    # P has a noise floor for its latest complete run and a running run `inc`.
    assert built.warnings("P") == {("run_incomplete", "inc")}


def test_no_noise_floor_when_none_is_stored(built: Built) -> None:
    assert ("no_noise_floor", None) in built.warnings("V")
    assert built.warnings("V") == {("no_noise_floor", None)}


def test_no_noise_floor_when_the_stored_entry_is_of_the_old_method(built: Built) -> None:
    assert built.warnings("O") == {("no_noise_floor", None)}


def test_no_noise_floor_when_the_floor_is_for_another_judge(built: Built) -> None:
    # S2: the floor was stored for runs without a judge, the latest run has a judge.
    assert built.warnings("S2") == {("no_noise_floor", None)}


def test_no_warning_when_the_floor_matches_set_version_and_judge(built: Built) -> None:
    # S3: floor stored with the judge of the latest run, judge locked, k=2, no errors.
    assert built.warnings("S3") == set()


def test_run_level_warnings_name_the_run_in_the_judge_set(built: Built) -> None:
    warnings = built.warnings("J")
    assert {("judge_unpinned", r) for r in ("jb", "jc", "jd")} <= warnings
    assert ("judge_unpinned", "ja") not in warnings


# ------------------------------------------------------------ 14.2 grid health and tags


def test_grid_health_and_tags_cover_exactly_the_grid_tasks(built: Built) -> None:
    for name, s in built.by_name.items():
        ids = set(s["grid"]["task_ids"])
        assert set(s["grid"]["health"]) == ids, name
        assert set(s["grid"]["tags"]) == ids, name


def test_grid_health_matches_tasks_health_for_every_set(built: Built) -> None:
    for name, s in built.by_name.items():
        rows = health_json(built.dir(name))["tasks"]
        expected = {row["id"]: row["flags"] for row in rows if row["id"] in s["grid"]["task_ids"]}
        assert s["grid"]["health"] == expected, name


def test_grid_health_flags_in_the_health_set(built: Built) -> None:
    grid = built.by_name["H"]["grid"]
    assert sorted(grid["task_ids"]) == ["h-fail", "h-half", "h-never", "h-pass"]
    assert "always_pass" in grid["health"]["h-pass"]
    assert "always_fail" in grid["health"]["h-fail"]
    assert "half_pass" in grid["health"]["h-half"]
    assert "never_run" in grid["health"]["h-never"]


def test_grid_tags_match_the_task_files(built: Built) -> None:
    from conftest import stored_tasks

    for name, s in built.by_name.items():
        stored = stored_tasks(built.dir(name))
        for task_id in s["grid"]["task_ids"]:
            assert sorted(s["grid"]["tags"][task_id]) == sorted(stored[task_id]["tags"]), name
    tags = built.by_name["H"]["grid"]["tags"]
    assert sorted(tags["h-pass"]) == ["x", "y"]
    assert tags["h-fail"] == []


def test_held_out_and_retired_tasks_are_not_in_health_or_tags(built: Built) -> None:
    grid = built.by_name["H"]["grid"]
    for table in (grid["health"], grid["tags"]):
        assert HELD not in table
        assert "h-old" not in table
    assert all(HELD_TAG not in tags for tags in grid["tags"].values())


# ------------------------------------------------------------ 14.2 per-run checks and errors


def test_every_run_has_checks_and_error_reasons(built: Built) -> None:
    for name in built.by_name:
        for run in built.by_name[name]["runs"]:
            assert isinstance(run["checks"], list), (name, run["run_id"])
            assert isinstance(run["error_reasons"], dict), (name, run["run_id"])


def test_run_checks_count_each_check_and_leave_out_held_out_tasks(built: Built) -> None:
    run = built.runs("C")["crun"]
    assert run["checks"] == [
        {"check_id": "c1", "kind": "contains", "passed": 2, "failed": 2, "errors": 0},
        {"check_id": "c2", "kind": "not_contains", "passed": 1, "failed": 1, "errors": 0},
        {"check_id": "r1", "kind": "regex", "passed": 2, "failed": 2, "errors": 0},
    ]


def test_run_checks_are_ordered_by_check_id(built: Built) -> None:
    ids = [c["check_id"] for c in built.runs("C")["crun"]["checks"]]
    assert ids == sorted(ids)
    assert len(ids) == 3


def test_run_checks_counts_follow_the_trials_of_the_pairs_set(built: Built) -> None:
    # One `contains` check per task; the held-out task is left out of the counts.
    for run_id, counts in P_RUNS.items():
        passed = sum(counts[:8])
        (check,) = built.runs("P")[run_id]["checks"]
        assert check == {
            "check_id": "c1",
            "kind": "contains",
            "passed": passed,
            "failed": 16 - passed,
            "errors": 0,
        }


def test_held_out_check_id_is_not_listed(built: Built) -> None:
    ids = [c["check_id"] for c in built.runs("C")["crun"]["checks"]]
    assert HELD_CHECK not in ids


def test_error_reasons_are_codes_with_counts(built: Built) -> None:
    run = built.runs("C")["crun"]
    expected = Counter(row["reason"] for row in error_rows(built.dir("C"), "crun"))
    assert run["error_reasons"] == dict(expected)
    assert run["error_reasons"]["check_error"] == 2
    assert sum(run["error_reasons"].values()) == run["errors"] == 5


def test_error_reasons_are_empty_for_a_run_without_errors(built: Built) -> None:
    assert built.runs("P")["lo"]["error_reasons"] == {}


def test_error_reasons_never_hold_detail_text(built: Built) -> None:
    for run_id in ("r-one", "r-two"):
        reasons = built.runs("R")[run_id]["error_reasons"]
        expected = Counter(row["reason"] for row in error_rows(built.dir("R"), run_id))
        assert reasons == dict(expected)
        assert all(isinstance(n, int) for n in reasons.values())


# ------------------------------------------------------------ privacy and held-out ids


def test_no_conversation_reply_reason_question_or_detail_text_anywhere(built: Built) -> None:
    for text in (without_data_uris(built.text), built.stdout):
        assert "zqx" not in text.lower()


def test_check_reason_and_question_text_from_the_other_sets_is_absent(built: Built) -> None:
    # The `contains` reason in set C reads "text does not contain 'sorry'"; "Is it polite?" is a
    # judge question; "agent broke" is an error detail.
    for text in (without_data_uris(built.text), built.stdout):
        assert "does not contain" not in text
        assert "Is it polite?" not in text
        assert "agent broke" not in text
        assert "judge_socket_missing" not in text


@pytest.mark.parametrize("secret", [HELD, HELD_TAG, HELD_CHECK])
def test_held_out_names_are_absent_from_the_whole_file(built: Built, secret: str) -> None:
    assert secret not in without_data_uris(built.text)
    assert secret not in built.stdout


def test_held_out_tasks_are_still_in_the_totals(built: Built) -> None:
    # P `lo` has 9 tasks x 2 trials graded; the held-out task counts in the totals only.
    assert built.runs("P")["lo"]["graded"] == 18
    assert HELD not in built.by_name["P"]["grid"]["task_ids"]
