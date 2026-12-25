"""Step 11 acceptance tests: agents, baseline run, agent-first page, wording (SPEC section 15).

Spec readings chosen (also listed in the author's report):
- The page order is checked by the position of the ids in the file; `setup` has no fixed place.
- Wording (15.5) is checked on the static page text, with script and style blocks removed.
"""

from __future__ import annotations

import json
import re
from datetime import datetime
from pathlib import Path
from typing import Any

import pytest
from conftest import cli, trial_rows, without_data_uris
from step9_support import dashboard, data_of
from step10_support import HELD, HELD_TAG, health_json
from step11_support import agree_totals, build_sets, mk, same_runs

FORMS: list[tuple[str, str, str]] = [
    # (the --set prefix before the directory, display name, agent name)
    ("alpha/Nob=", "Nob", "alpha"),
    ("alpha/Bas1=", "Bas1", "alpha"),
    ("beta/BasMid=", "BasMid", "beta"),
    (" alpha / BasLatest =", "BasLatest", "alpha"),
    ("BasGone=", "BasGone", "BasGone"),
    ("beta/BasRunning=", "BasRunning", "beta"),
    ("", "One", "One"),
    ("Empty=", "Empty", "Empty"),
    ("gamma/Skip=", "Skip", "gamma"),
    ("gamma/Agr=", "Agr", "gamma"),
    ("gamma/AgrOld=", "AgrOld", "gamma"),
    ("delta/R=", "R", "delta"),
]


class Built:
    def __init__(self, dirs: dict[str, Path], out: Path, stdout: str) -> None:
        self.dirs = dirs
        self.text = out.read_text(encoding="utf-8")
        self.stdout = stdout
        self.data = data_of(out)
        self.by_name: dict[str, dict[str, Any]] = {s["name"]: s for s in self.data["sets"]}


@pytest.fixture(scope="module")
def built(tmp_path_factory: pytest.TempPathFactory) -> Built:
    dirs = build_sets(tmp_path_factory.mktemp("sets"), tmp_path_factory.mktemp("private"))
    out = tmp_path_factory.mktemp("page") / "dash.html"
    args: list[str | Path] = []
    for prefix, name, _ in FORMS:
        args += ["--set", f"{prefix}{dirs[name]}"]
    r = dashboard(*args, "--out", out, "--json")
    assert r.returncode == 0, r.stderr
    return Built(dirs, out, r.stdout)


# ------------------------------------------------------------ 15.1 agents


def test_set_forms_give_the_agent_and_display_name(built: Built) -> None:
    assert [s["name"] for s in built.data["sets"]] == [name for _, name, _ in FORMS]
    for _, name, agent in FORMS:
        assert built.by_name[name]["agent"] == agent, name


def test_agents_list_is_in_first_seen_order_with_sets_in_command_order(built: Built) -> None:
    expected: list[dict[str, Any]] = []
    for _, name, agent in FORMS:
        found = [a for a in expected if a["name"] == agent]
        if found:
            found[0]["sets"].append(name)
        else:
            expected.append({"name": agent, "sets": [name]})
    assert built.data["agents"] == expected
    assert [a["name"] for a in built.data["agents"]][:3] == ["alpha", "beta", "BasGone"]


def test_json_output_has_the_agents_too(built: Built) -> None:
    printed = json.loads(built.stdout)
    assert printed["agents"] == built.data["agents"]
    assert [s["agent"] for s in printed["sets"]] == [a for _, _, a in FORMS]


@pytest.fixture(scope="module")
def tiny(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, Path]:
    base = tmp_path_factory.mktemp("tiny")
    return mk(base, "one", same_runs(["a1"])), mk(base, "two", same_runs(["b1"]))


def run_dash(tmp_path: Path, *sets: str) -> tuple[Any, Path]:
    out = tmp_path / "d.html"
    return dashboard(*[x for s in sets for x in ("--set", s)], "--out", out), out


def test_names_are_stripped_and_the_display_name_may_hold_a_slash(
    tmp_path: Path, tiny: tuple[Path, Path]
) -> None:
    one, two = tiny
    r, out = run_dash(tmp_path, f"  ag / Nm  ={one}", f"a/b/c={two}")
    assert r.returncode == 0, r.stderr
    sets = {s["name"]: s["agent"] for s in data_of(out)["sets"]}
    assert sets == {"Nm": "ag", "b/c": "a"}


def test_the_agent_defaults_to_the_display_name(tmp_path: Path, tiny: tuple[Path, Path]) -> None:
    one, two = tiny
    r, out = run_dash(tmp_path, f"solo={one}", str(two))
    assert r.returncode == 0, r.stderr
    sets = {s["name"]: s["agent"] for s in data_of(out)["sets"]}
    assert sets == {"solo": "solo", "two": "two"}


def test_one_agent_may_hold_several_sets(tmp_path: Path, tiny: tuple[Path, Path]) -> None:
    one, two = tiny
    r, out = run_dash(tmp_path, f"a/X={one}", f"a/Y={two}")
    assert r.returncode == 0, r.stderr
    assert data_of(out)["agents"] == [{"name": "a", "sets": ["X", "Y"]}]


@pytest.mark.parametrize("prefix", ["/Nm=", " /Nm=", "a/=", "a/ =", "a / =", "=", " ="])
def test_empty_agent_or_display_name_exits_2(
    tmp_path: Path, tiny: tuple[Path, Path], prefix: str
) -> None:
    r, out = run_dash(tmp_path, f"{prefix}{tiny[0]}")
    assert r.returncode == 2, prefix
    assert not out.exists()


@pytest.mark.parametrize(
    ("first", "second"), [("a/X=", "b/X="), ("a/X=", "X="), ("X=", "X="), ("a/X=", "a/ X =")]
)
def test_duplicate_display_names_exit_2(
    tmp_path: Path, tiny: tuple[Path, Path], first: str, second: str
) -> None:
    r, _ = run_dash(tmp_path, f"{first}{tiny[0]}", f"{second}{tiny[1]}")
    assert r.returncode == 2


# ------------------------------------------------------------ 15.2 baseline command


@pytest.fixture
def bset(tmp_path: Path) -> Path:
    """Complete runs c1 and c2, and a running run r3."""
    runs = same_runs(["c1", "c2", "r3"], last="running")
    return mk(tmp_path, "b", runs)


def baseline(set_dir: Path, *args: str) -> Any:
    r = cli("baseline", "--set", set_dir, *args)
    assert "invalid choice" not in r.stderr  # the command must exist
    return r


def current(set_dir: Path) -> str:
    r = baseline(set_dir)
    assert r.returncode == 0, r.stderr
    return str(r.stdout).strip()


def test_baseline_with_no_mark_prints_none(bset: Path) -> None:
    r = baseline(bset)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "baseline: none"


def test_marking_a_run_writes_baseline_json_and_prints_it(bset: Path) -> None:
    r = baseline(bset, "c1")
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "baseline: c1"
    stored = json.loads((bset / "baseline.json").read_text(encoding="utf-8"))
    assert set(stored) == {"schema", "run_id", "marked_at"}
    assert stored["schema"] == "triana-evals/1"
    assert stored["run_id"] == "c1"
    datetime.fromisoformat(stored["marked_at"])
    assert current(bset) == "baseline: c1"


def test_marking_another_run_replaces_the_mark(bset: Path) -> None:
    assert baseline(bset, "c1").returncode == 0
    assert baseline(bset, "c2").returncode == 0
    assert current(bset) == "baseline: c2"
    assert json.loads((bset / "baseline.json").read_text(encoding="utf-8"))["run_id"] == "c2"


def test_clear_removes_the_mark(bset: Path) -> None:
    assert baseline(bset, "c1").returncode == 0
    r = baseline(bset, "--clear")
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "baseline: none"
    assert current(bset) == "baseline: none"
    assert not (bset / "baseline.json").exists()


def test_clear_without_a_mark_is_not_an_error(bset: Path) -> None:
    r = baseline(bset, "--clear")
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "baseline: none"
    again = baseline(bset, "--clear")
    assert again.returncode == 0
    assert current(bset) == "baseline: none"


def test_json_shape_with_and_without_a_mark(bset: Path) -> None:
    none = baseline(bset, "--json")
    assert none.returncode == 0, none.stderr
    assert none.json() == {"schema": "triana-evals/1", "run_id": None, "marked_at": None}
    marked = baseline(bset, "c2", "--json")
    assert marked.returncode == 0, marked.stderr
    out = marked.json()
    assert set(out) == {"schema", "run_id", "marked_at"}
    assert out["schema"] == "triana-evals/1"
    assert out["run_id"] == "c2"
    datetime.fromisoformat(out["marked_at"])
    shown = baseline(bset, "--json").json()
    assert shown == out
    cleared = baseline(bset, "--clear", "--json")
    assert cleared.returncode == 0
    assert cleared.json() == {"schema": "triana-evals/1", "run_id": None, "marked_at": None}


@pytest.mark.parametrize("run_id", ["ghost", "r3"])
def test_marking_an_unknown_or_unfinished_run_exits_2(bset: Path, run_id: str) -> None:
    r = baseline(bset, run_id)
    assert r.returncode == 2
    assert not (bset / "baseline.json").exists()


def test_a_refused_mark_leaves_the_old_mark(bset: Path) -> None:
    assert baseline(bset, "c1").returncode == 0
    assert baseline(bset, "r3").returncode == 2
    assert baseline(bset, "ghost").returncode == 2
    assert current(bset) == "baseline: c1"


def test_run_id_with_clear_exits_2_and_keeps_the_mark(bset: Path) -> None:
    assert baseline(bset, "c1").returncode == 0
    assert baseline(bset, "c2", "--clear").returncode == 2
    assert current(bset) == "baseline: c1"


# ------------------------------------------------------------ 15.3 data


def test_baseline_run_id_for_each_case(built: Built) -> None:
    got = {name: s["baseline_run_id"] for name, s in built.by_name.items()}
    assert got["Bas1"] == "x1"
    assert got["BasMid"] == "x2"
    assert got["BasLatest"] == "x3"
    assert got["One"] == "o1"
    assert got["Nob"] is None
    assert got["Empty"] is None
    assert got["Skip"] is None
    assert got["BasGone"] is None  # the marked run directory is gone
    assert got["BasRunning"] is None  # the marked run is not complete


def pair(built: Built, name: str) -> dict[str, str] | None:
    value = built.by_name[name]["default_pair"]
    assert value is None or set(value) == {"run_a", "run_b"}
    return value  # type: ignore[no-any-return]


def test_default_pair_without_a_baseline_is_the_last_two_complete_runs(built: Built) -> None:
    # Nob's runs are started q3, q2, q1: the latest is q1, the one before it q2.
    assert pair(built, "Nob") == {"run_a": "q2", "run_b": "q1"}


def test_default_pair_with_a_baseline_starts_at_the_baseline(built: Built) -> None:
    assert pair(built, "Bas1") == {"run_a": "x1", "run_b": "x3"}
    assert pair(built, "BasMid") == {"run_a": "x2", "run_b": "x3"}


def test_default_pair_of_a_baseline_that_is_the_latest_run_is_the_latest_other_run(
    built: Built,
) -> None:
    # SPEC 20.3: nothing started after the baseline, so run_b is the latest candidate that is
    # not the baseline. The pair is no longer null while another candidate exists.
    assert built.by_name["BasLatest"]["baseline_run_id"] == "x3"
    assert pair(built, "BasLatest") == {"run_a": "x3", "run_b": "x2"}


def test_default_pair_ignores_a_baseline_that_is_gone_or_not_complete(built: Built) -> None:
    assert pair(built, "BasGone") == {"run_a": "g2", "run_b": "g3"}
    assert pair(built, "BasRunning") == {"run_a": "y1", "run_b": "y2"}


def test_default_pair_skips_runs_that_are_not_complete(built: Built) -> None:
    assert pair(built, "Skip") == {"run_a": "z1", "run_b": "z3"}


def test_default_pair_is_null_with_fewer_than_two_complete_runs(built: Built) -> None:
    assert pair(built, "One") is None  # one complete run (also the baseline), one running
    assert pair(built, "Empty") is None


def test_default_pair_is_one_of_the_listed_pairs(built: Built) -> None:
    for name, s in built.by_name.items():
        found = s["default_pair"]
        if found is not None:
            listed = {(p["run_a"], p["run_b"]) for p in s["pairs"]}
            # The listed pairs are older run first; SPEC 20.3 may name the baseline as run_a
            # even when it is the newer run, so compare without the order.
            assert {found["run_a"], found["run_b"]} in [set(p) for p in listed], name


def test_health_counts_cover_every_active_task_held_out_included(built: Built) -> None:
    for name, s in built.by_name.items():
        rows = health_json(built.dirs[name], "--include-held-out")["tasks"]
        counts = s["health_counts"]
        assert set(counts) == {"always_pass", "always_fail", "half_pass", "never_run"}, name
        for flag in ("always_pass", "always_fail", "half_pass", "never_run"):
            expected = sum(1 for row in rows if flag in row["flags"])
            assert counts[flag] == expected, (name, flag)


def test_health_counts_of_the_designed_set(built: Built) -> None:
    rows = {row["id"]: row for row in health_json(built.dirs["Nob"], "--include-held-out")["tasks"]}
    assert HELD in rows  # the held-out task has a health row
    counts = built.by_name["Nob"]["health_counts"]
    assert counts["always_pass"] == 2  # t1 and the held-out task
    assert counts["always_fail"] == 1  # t2
    assert counts["half_pass"] == 1  # t3


def test_held_out_graded_counts_graded_trials_of_held_out_tasks(built: Built) -> None:
    for name, s in built.by_name.items():
        for run in s["runs"]:
            rows = trial_rows(built.dirs[name], run["run_id"])
            expected = sum(1 for row in rows if row["task_id"] == HELD) if name != "R" else 0
            assert run["held_out_graded"] == expected, (name, run["run_id"])
    nob = {r["run_id"]: r["held_out_graded"] for r in built.by_name["Nob"]["runs"]}
    assert nob == {"q3": 2, "q2": 2, "q1": 0}


def test_agreement_is_null_without_labels_for_the_latest_complete_run(built: Built) -> None:
    for name in ("Nob", "Bas1", "Empty", "One", "Skip", "AgrOld"):
        assert built.by_name[name]["agreement"] is None, name


def test_agreement_sums_over_checks_and_leaves_stale_labels_out(built: Built) -> None:
    expected = agree_totals(built.dirs["Agr"], "l2")
    assert expected["stale"] > 0  # the edit made the earlier polite labels stale
    assert expected["labelled"] > 0
    got = built.by_name["Agr"]["agreement"]
    assert got == {"run_id": "l2", **expected}


def test_held_out_ids_and_private_text_stay_out_of_the_file(built: Built) -> None:
    text = without_data_uris(built.text)
    assert HELD not in text
    assert HELD_TAG not in text
    for marker in ("ZQXCONV", "ZQXREPLY", "ZQXVALUE", "ZQXQUESTION", "ZQXJREASON", "ZQXERRDETAIL"):
        assert marker not in text
    assert "zqxcmd" not in text.lower()


def test_new_fields_hold_no_task_ids(built: Built) -> None:
    for s in built.by_name.values():
        for key in ("baseline_run_id", "default_pair", "health_counts", "agreement", "agent"):
            assert HELD not in json.dumps(s[key])


# ------------------------------------------------------------ 15.4 page layout


def tag_of(text: str, element: str) -> str:
    found = re.search(rf'<[^>]*\bid="{element}"[^>]*>', text)
    assert found, f"no element with id {element}"
    return found.group(0)


@pytest.mark.parametrize(
    "element",
    ["agent-picker", "set-picker", "verdict", "changes", "trust", "setup"],
)
def test_new_page_ids_exist_once(built: Built, element: str) -> None:
    assert built.text.count(f'id="{element}"') == 1


@pytest.mark.parametrize(
    "element",
    ["runs", "tasks", "time", "summary", "grid", "run-a", "run-b"],
)
def test_section_14_ids_are_kept(built: Built, element: str) -> None:
    assert built.text.count(f'id="{element}"') == 1


def test_section_16_removed_ids_are_gone(built: Built) -> None:
    for gone in ("details", "compare", "tab-runs", "tab-compare", "tab-tasks", "tab-time"):
        assert f'id="{gone}"' not in built.text, gone


def test_sections_come_in_order(built: Built) -> None:
    at = {e: built.text.index(f'id="{e}"') for e in ("verdict", "changes", "trust")}
    assert at["verdict"] < at["changes"] < at["trust"]


def test_pickers_come_before_the_sections(built: Built) -> None:
    assert built.text.index('id="agent-picker"') < built.text.index('id="verdict"')
    assert built.text.index('id="set-picker"') < built.text.index('id="verdict"')


def test_file_is_still_self_contained(built: Built) -> None:
    assert "http://" not in built.text
    assert "https://" not in built.text
    assert not re.search(r"<script[^>]*\bsrc\s*=", built.text, re.IGNORECASE)
    assert not re.search(r"<link\b(?![^>]*\brel\s*=\s*[\"']?icon)", built.text, re.IGNORECASE)
    assert built.text.count('id="triana-evals-data"') == 1


# ------------------------------------------------------------ 15.5 wording


def visible_text(html: str) -> str:
    html = re.sub(r"<script\b.*?</script>", " ", html, flags=re.DOTALL | re.IGNORECASE)
    html = re.sub(r"<style\b.*?</style>", " ", html, flags=re.DOTALL | re.IGNORECASE)
    return re.sub(r"<[^>]+>", " ", html)


@pytest.mark.parametrize("phrase", ["set version", "split"])
def test_old_words_are_not_in_the_page_text(built: Built, phrase: str) -> None:
    assert phrase not in visible_text(built.text).lower()


@pytest.mark.parametrize("phrase", ["suite", "eval run", "grader"])
def test_eval_notes_words_are_in_the_page_text(built: Built, phrase: str) -> None:
    assert phrase in visible_text(built.text).lower()


@pytest.mark.parametrize("command", ["dashboard", "baseline"])
def test_help_works(command: str) -> None:
    r = cli(command, "--help")
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip()
