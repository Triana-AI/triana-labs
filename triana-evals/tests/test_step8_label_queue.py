"""Step 8 acceptance tests: `label-queue` and `label --from` (SPEC section 12, with 5, 10, 11).

The fake judge is deterministic: it says `pass` when the text holds `GOOD`, and `fail` otherwise.
That is how the tests know each verdict. Every reply and question avoids the words pass/fail so the
blindness checks can look for those words.

Not tested because section 12 does not fix them: whether the seeded order is checkably unrelated to
the verdict, and whether a different seed gives a different sheet.
"""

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
    make_check,
    make_task,
    read_jsonl,
    scripted_agent,
    seed_tasks,
    snapshot,
    trial_rows,
    write_agent,
    write_json,
)

TS = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")
SHEET_KEYS = {"schema", "run_id", "seed", "items"}
ITEM_KEYS = {"target", "check_id", "question", "scope", "text", "grade"}
REASON = "ZZREASON"
CONVERSATION = (
    "user: Hello, I need help.\nassistant: Sure, what is wrong?\nuser: My order is late.\n"
    "assistant: "
)
WORDS = re.compile(r"\b(pass|fail|passes|passed|failed|failing|passing|verdict)\b", re.IGNORECASE)

J1 = {"id": "j1", "kind": "judge", "scope": "reply", "question": "Is the reply helpful?"}
J2 = {"id": "j2", "kind": "judge", "scope": "conversation", "question": "Was the chat calm?"}
C1 = make_check("c1", "contains", value="answer")


def judge_body(log: Path) -> str:
    return (
        f"open({str(log)!r}, 'a').write(json.dumps(req) + '\\n')\n"
        "if 'BROKEN' in req['text']:\n"
        "    sys.stderr.write('judge down')\n"
        "    sys.exit(3)\n"
        "print(json.dumps({'grade': 'pass' if 'GOOD' in req['text'] else 'fail',\n"
        f"                  'reason': {REASON!r} + '-' + req['question']}}))"
    )


def reply_for(i: int, kind: str) -> str:
    return {"good": f"GOOD answer {i}", "bad": f"meh answer {i}", "broken": f"BROKEN answer {i}"}[
        kind
    ]


def build_run(
    tmp_path: Path,
    set_dir: Path,
    work: Path,
    *,
    good: int,
    bad: int,
    broken: int = 0,
    checks: list[dict[str, Any]] | None = None,
    run_id: str = "r1",
) -> Path:
    """Seed one task `t`, run it once per trial, return the judge's request log."""
    seed_tasks(set_dir, work, make_task("t", checks=checks if checks is not None else [J1]))
    kinds = ["good"] * good + ["bad"] * bad + ["broken"] * broken
    replies = {f"t/{i}": reply_for(i, kind) for i, kind in enumerate(kinds)}
    agent = scripted_agent(tmp_path, f"agent-{run_id}", replies)
    log = tmp_path / f"judge-{run_id}.log"
    judge = write_agent(tmp_path, f"judge-{run_id}", judge_body(log))
    r = cli(
        "run", "--agent", agent_command(agent), "--judge", agent_command(judge),
        "--k", str(len(kinds)), "--label", "v1", "--run-id", run_id, "--set", set_dir,
    )  # fmt: skip
    assert r.returncode == 0, r.stderr
    return log


def verdicts(set_dir: Path, run_id: str = "r1") -> dict[tuple[str, str], str]:
    """Judge result by (target, check id), read from the run's trial rows."""
    out: dict[tuple[str, str], str] = {}
    for row in trial_rows(set_dir, run_id):
        for c in row["checks"]:
            out[(f"{run_id}/{row['task_id']}/{row['trial']}", c["id"])] = c["result"]
    return out


def queue(set_dir: Path, out: Path, *extra: str, run_id: str = "r1") -> Any:
    r = cli("label-queue", run_id, "--out", out, "--set", set_dir, *extra)
    assert "invalid choice" not in r.stderr  # the command must exist
    assert "unrecognized arguments" not in r.stderr  # and know the flags
    return r


def sheet_of(out: Path) -> dict[str, Any]:
    data: dict[str, Any] = json.loads(out.read_text(encoding="utf-8"))
    return data


def counts_by_verdict(set_dir: Path, sheet: dict[str, Any]) -> tuple[int, int]:
    v = verdicts(set_dir, sheet["run_id"])
    results = [v[(i["target"], i["check_id"])] for i in sheet["items"]]
    return results.count("fail"), results.count("pass")


def labels(set_dir: Path) -> list[dict[str, Any]]:
    return read_jsonl(set_dir / "labels.jsonl")


# ------------------------------------------------------------ refusals


def test_unknown_run_exits_2(set_dir: Path, tmp_path: Path) -> None:
    out = tmp_path / "sheet.json"
    r = queue(set_dir, out, run_id="nope")
    assert r.returncode == 2
    assert r.stderr.strip() != ""
    assert "Traceback" not in r.stderr
    assert not out.exists()


def test_set_version_changed_since_the_run_exits_2(
    tmp_path: Path, set_dir: Path, work: Path
) -> None:
    build_run(tmp_path, set_dir, work, good=2, bad=2)
    f = write_json(work / "edit.json", make_task("t", checks=[J1], tags=["other"]))
    assert cli("tasks", "edit", f, "--reason", "x", "--set", set_dir).returncode == 0
    out = tmp_path / "sheet.json"
    r = queue(set_dir, out)
    assert r.returncode == 2
    assert r.stderr.strip() != ""
    assert not out.exists()


def test_missing_out_exits_2(tmp_path: Path, set_dir: Path, work: Path) -> None:
    build_run(tmp_path, set_dir, work, good=1, bad=1)
    r = cli("label-queue", "r1", "--set", set_dir)
    assert r.returncode == 2
    assert "Traceback" not in r.stderr


def test_existing_out_file_exits_2_and_is_kept(tmp_path: Path, set_dir: Path, work: Path) -> None:
    build_run(tmp_path, set_dir, work, good=1, bad=1)
    out = tmp_path / "sheet.json"
    out.write_text("KEEP ME", encoding="utf-8")
    r = queue(set_dir, out)
    assert r.returncode == 2
    assert r.stderr.strip() != ""
    assert out.read_text(encoding="utf-8") == "KEEP ME"


@pytest.mark.parametrize("n", ["0", "-1", "-50", "many"])
def test_n_below_one_exits_2(tmp_path: Path, set_dir: Path, work: Path, n: str) -> None:
    build_run(tmp_path, set_dir, work, good=1, bad=1)
    out = tmp_path / "sheet.json"
    r = queue(set_dir, out, "--n", n)
    assert r.returncode == 2
    assert not out.exists()


def test_refusals_leave_the_set_untouched(tmp_path: Path, set_dir: Path, work: Path) -> None:
    build_run(tmp_path, set_dir, work, good=1, bad=1)
    before = snapshot(set_dir)
    queue(set_dir, tmp_path / "a.json", "--n", "0")
    queue(set_dir, tmp_path / "b.json", run_id="nope")
    assert snapshot(set_dir) == before


# ------------------------------------------------------------ candidates


def test_only_judge_check_results_are_candidates(tmp_path: Path, set_dir: Path, work: Path) -> None:
    build_run(tmp_path, set_dir, work, good=2, bad=1, checks=[C1, J1, J2])
    out = tmp_path / "sheet.json"
    r = queue(set_dir, out)
    assert r.returncode == 0, r.stderr
    items = sheet_of(out)["items"]
    assert len(items) == 6  # 3 trials x 2 judge checks, none for c1
    assert {i["check_id"] for i in items} == {"j1", "j2"}
    assert {(i["target"], i["check_id"]) for i in items} == {
        (f"r1/t/{n}", c) for n in range(3) for c in ("j1", "j2")
    }


def test_trials_with_a_judge_error_are_not_candidates(
    tmp_path: Path, set_dir: Path, work: Path
) -> None:
    build_run(tmp_path, set_dir, work, good=2, bad=1, broken=2)
    assert len(trial_rows(set_dir, "r1")) == 3
    out = tmp_path / "sheet.json"
    assert queue(set_dir, out).returncode == 0
    targets = sorted(i["target"] for i in sheet_of(out)["items"])
    assert targets == ["r1/t/0", "r1/t/1", "r1/t/2"]


def test_already_labelled_items_are_excluded(tmp_path: Path, set_dir: Path, work: Path) -> None:
    build_run(tmp_path, set_dir, work, good=2, bad=1, checks=[J1, J2])
    first = cli("label", "r1/t/0", "j1", "pass", "--who", "rita", "--set", set_dir)
    assert first.returncode == 0, first.stderr
    out = tmp_path / "sheet.json"
    assert queue(set_dir, out).returncode == 0
    pairs = {(i["target"], i["check_id"]) for i in sheet_of(out)["items"]}
    assert ("r1/t/0", "j1") not in pairs
    assert ("r1/t/0", "j2") in pairs  # same trial, other check: still a candidate
    assert ("r1/t/1", "j1") in pairs
    assert len(pairs) == 5


def test_everything_labelled_gives_an_empty_sheet(
    tmp_path: Path, set_dir: Path, work: Path
) -> None:
    build_run(tmp_path, set_dir, work, good=1, bad=1)
    for n in (0, 1):
        r = cli("label", f"r1/t/{n}", "j1", "pass", "--who", "rita", "--set", set_dir)
        assert r.returncode == 0, r.stderr
    out = tmp_path / "sheet.json"
    r = queue(set_dir, out)
    assert r.returncode == 0, r.stderr
    sheet = sheet_of(out)
    assert sheet["items"] == []
    assert set(sheet) == SHEET_KEYS


def test_run_without_judge_checks_gives_an_empty_sheet(
    tmp_path: Path, set_dir: Path, work: Path
) -> None:
    seed_tasks(set_dir, work, make_task("t", checks=[C1]))
    agent = scripted_agent(tmp_path, "agent-plain", {}, default="an answer")
    r = cli(
        "run", "--agent", agent_command(agent), "--k", "2", "--label", "v1",
        "--run-id", "r1", "--set", set_dir,
    )  # fmt: skip
    assert r.returncode == 0, r.stderr
    out = tmp_path / "sheet.json"
    q = queue(set_dir, out)
    assert q.returncode == 0, q.stderr
    assert sheet_of(out)["items"] == []
    j = queue(set_dir, tmp_path / "sheet2.json", "--json")
    assert j.returncode == 0, j.stderr
    assert j.json()["items"] == 0


# ------------------------------------------------------------ choosing items


def test_without_n_every_candidate_is_taken_when_there_are_fewer_than_fifty(
    tmp_path: Path, set_dir: Path, work: Path
) -> None:
    build_run(tmp_path, set_dir, work, good=7, bad=5)
    out = tmp_path / "sheet.json"
    assert queue(set_dir, out).returncode == 0
    sheet = sheet_of(out)
    assert len(sheet["items"]) == 12
    assert counts_by_verdict(set_dir, sheet) == (5, 7)


@pytest.mark.parametrize(
    ("n", "expected"),
    [(10, (5, 5)), (7, (3, 4)), (1, (0, 1)), (2, (1, 1)), (12, (6, 6))],
)
def test_n_caps_the_sheet_and_balances_it(
    tmp_path: Path, set_dir: Path, work: Path, n: int, expected: tuple[int, int]
) -> None:
    build_run(tmp_path, set_dir, work, good=6, bad=6)
    out = tmp_path / "sheet.json"
    assert queue(set_dir, out, "--n", str(n)).returncode == 0
    sheet = sheet_of(out)
    assert len(sheet["items"]) == n
    # Up to n // 2 items whose verdict is the negative one, the rest the positive one.
    assert counts_by_verdict(set_dir, sheet) == expected
    keys = [(i["target"], i["check_id"]) for i in sheet["items"]]
    assert len(set(keys)) == len(keys)


def test_few_negative_verdicts_are_all_taken_and_positives_fill_up(
    tmp_path: Path, set_dir: Path, work: Path
) -> None:
    build_run(tmp_path, set_dir, work, good=10, bad=2)
    out = tmp_path / "sheet.json"
    assert queue(set_dir, out, "--n", "8").returncode == 0
    sheet = sheet_of(out)
    assert len(sheet["items"]) == 8
    assert counts_by_verdict(set_dir, sheet) == (2, 6)


def test_few_positive_verdicts_are_all_taken_and_negatives_fill_up(
    tmp_path: Path, set_dir: Path, work: Path
) -> None:
    build_run(tmp_path, set_dir, work, good=2, bad=10)
    out = tmp_path / "sheet.json"
    assert queue(set_dir, out, "--n", "8").returncode == 0
    sheet = sheet_of(out)
    assert len(sheet["items"]) == 8
    assert counts_by_verdict(set_dir, sheet) == (6, 2)


def test_only_one_kind_of_verdict_fills_the_whole_sheet(
    tmp_path: Path, set_dir: Path, work: Path
) -> None:
    build_run(tmp_path, set_dir, work, good=0, bad=8)
    out = tmp_path / "sheet.json"
    assert queue(set_dir, out, "--n", "5").returncode == 0
    sheet = sheet_of(out)
    assert len(sheet["items"]) == 5
    assert counts_by_verdict(set_dir, sheet) == (5, 0)


def test_fewer_candidates_than_n_takes_all(tmp_path: Path, set_dir: Path, work: Path) -> None:
    build_run(tmp_path, set_dir, work, good=4, bad=3)
    out = tmp_path / "sheet.json"
    assert queue(set_dir, out, "--n", "50").returncode == 0
    sheet = sheet_of(out)
    assert sorted(i["target"] for i in sheet["items"]) == [f"r1/t/{n}" for n in range(7)]
    assert counts_by_verdict(set_dir, sheet) == (3, 4)


def test_same_inputs_give_the_same_sheet(tmp_path: Path, set_dir: Path, work: Path) -> None:
    build_run(tmp_path, set_dir, work, good=8, bad=8)
    a, b, c = (tmp_path / f"{x}.json" for x in "abc")
    assert queue(set_dir, a, "--n", "6", "--seed", "3").returncode == 0
    assert queue(set_dir, b, "--n", "6", "--seed", "3").returncode == 0
    assert a.read_bytes() == b.read_bytes()
    # The default seed is 0.
    d, e = tmp_path / "d.json", tmp_path / "e.json"
    assert queue(set_dir, d, "--n", "6").returncode == 0
    assert queue(set_dir, e, "--n", "6", "--seed", "0").returncode == 0
    assert d.read_bytes() == e.read_bytes()
    assert not c.exists()


def test_sheet_records_the_seed(tmp_path: Path, set_dir: Path, work: Path) -> None:
    build_run(tmp_path, set_dir, work, good=3, bad=3)
    a, b = tmp_path / "a.json", tmp_path / "b.json"
    assert queue(set_dir, a).returncode == 0
    assert queue(set_dir, b, "--seed", "17").returncode == 0
    assert sheet_of(a)["seed"] == 0
    assert sheet_of(b)["seed"] == 17


# ------------------------------------------------------------ sheet shape and text


def test_sheet_shape_and_item_keys(tmp_path: Path, set_dir: Path, work: Path) -> None:
    build_run(tmp_path, set_dir, work, good=2, bad=1, checks=[C1, J1, J2])
    out = tmp_path / "sheet.json"
    assert queue(set_dir, out).returncode == 0
    raw = out.read_text(encoding="utf-8")
    assert raw.endswith("\n") and not raw.endswith("\n\n")
    key_orders: list[list[str]] = []

    def record(pairs: list[tuple[str, Any]]) -> dict[str, Any]:
        key_orders.append([k for k, _ in pairs])
        return dict(pairs)

    json.loads(raw, object_pairs_hook=record)
    assert all(keys == sorted(keys) for keys in key_orders)  # sorted keys everywhere
    sheet = json.loads(raw)
    assert set(sheet) == SHEET_KEYS
    assert sheet["schema"] == SCHEMA
    assert sheet["run_id"] == "r1"
    assert isinstance(sheet["items"], list) and len(sheet["items"]) == 6
    by_check = {"j1": J1, "j2": J2}
    for item in sheet["items"]:
        assert set(item) == ITEM_KEYS
        assert item["grade"] is None
        assert re.fullmatch(r"r1/t/[0-2]", item["target"])
        check = by_check[item["check_id"]]
        assert item["question"] == check["question"]
        assert item["scope"] == check["scope"]
        assert isinstance(item["text"], str)


def test_text_is_what_the_judge_was_given_for_the_scope(
    tmp_path: Path, set_dir: Path, work: Path
) -> None:
    log = build_run(tmp_path, set_dir, work, good=2, bad=1, checks=[J1, J2])
    given = {(q["question"], q["text"]) for q in read_jsonl(log)}
    out = tmp_path / "sheet.json"
    assert queue(set_dir, out).returncode == 0
    items = sheet_of(out)["items"]
    assert len(items) == 6
    for item in items:
        trial = int(item["target"].rsplit("/", 1)[1])
        reply = reply_for(trial, "good" if trial < 2 else "bad")
        expected = reply if item["scope"] == "reply" else CONVERSATION + reply
        assert item["text"] == expected
        assert (item["question"], item["text"]) in given


# ------------------------------------------------------------ blindness


def test_sheet_and_output_never_show_the_verdict_or_reason(
    tmp_path: Path, set_dir: Path, work: Path
) -> None:
    build_run(tmp_path, set_dir, work, good=3, bad=3, checks=[C1, J1, J2])
    out = tmp_path / "sheet.json"
    text = queue(set_dir, out)
    as_json = queue(set_dir, tmp_path / "sheet-json.json", "--json")
    assert text.returncode == 0, text.stderr
    assert as_json.returncode == 0, as_json.stderr
    sheet_text = out.read_text(encoding="utf-8")
    assert sheet_of(out)["items"]
    root = str(tmp_path)
    pieces = {
        "sheet": sheet_text,
        "stdout": text.stdout.replace(root, "<TMP>"),
        "stderr": text.stderr.replace(root, "<TMP>"),
        "json stdout": as_json.stdout.replace(root, "<TMP>"),
        "json stderr": as_json.stderr.replace(root, "<TMP>"),
    }
    for name, piece in pieces.items():
        assert REASON not in piece, name
        assert WORDS.search(piece) is None, (name, piece)
    # The sheet has no verdict-bearing keys at all.
    for item in sheet_of(out)["items"]:
        assert set(item) == ITEM_KEYS
        assert item["grade"] is None


def test_text_output_gives_the_item_count_only(tmp_path: Path, set_dir: Path, work: Path) -> None:
    build_run(tmp_path, set_dir, work, good=7, bad=4)
    out = tmp_path / "sheet.json"
    r = queue(set_dir, out)
    assert r.returncode == 0, r.stderr
    assert re.search(r"\b11\b", r.stdout), r.stdout
    assert not re.search(r"\b(7|4)\b", r.stdout.replace(str(tmp_path), "<TMP>")), r.stdout


def test_json_output_shape(tmp_path: Path, set_dir: Path, work: Path) -> None:
    build_run(tmp_path, set_dir, work, good=3, bad=2)
    out = tmp_path / "sheet.json"
    r = queue(set_dir, out, "--n", "4", "--json")
    assert r.returncode == 0, r.stderr
    j = r.json()
    assert set(j) == {"run_id", "out", "items"}
    assert j["run_id"] == "r1"
    assert Path(j["out"]).resolve() == out.resolve()
    assert j["items"] == 4 == len(sheet_of(out)["items"])


def test_label_queue_only_writes_the_sheet(tmp_path: Path, set_dir: Path, work: Path) -> None:
    build_run(tmp_path, set_dir, work, good=2, bad=2)
    before = snapshot(set_dir)
    out = tmp_path / "elsewhere" / "sheet.json"
    out.parent.mkdir()
    assert queue(set_dir, out).returncode == 0
    assert snapshot(set_dir) == before
    assert out.exists()


# ------------------------------------------------------------ label --from


def filled_sheet(
    tmp_path: Path, set_dir: Path, work: Path, grades: list[Any]
) -> tuple[Path, dict[str, Any]]:
    """Queue a sheet of 6 items (3 trials x j1, j2) and fill `grades` in item order."""
    build_run(tmp_path, set_dir, work, good=2, bad=1, checks=[J1, J2])
    out = tmp_path / "sheet.json"
    assert queue(set_dir, out).returncode == 0
    sheet = sheet_of(out)
    assert len(sheet["items"]) == len(grades)
    for item, grade in zip(sheet["items"], grades, strict=True):
        item["grade"] = grade
    return write_json(tmp_path / "filled.json", sheet), sheet


def label_from(set_dir: Path, sheet: Path, *extra: str, who: str | None = "rita") -> Any:
    args: list[str | Path] = ["label", "--from", sheet]
    if who is not None:
        args += ["--who", who]
    r = cli(*args, "--set", set_dir, *extra)
    assert "unrecognized arguments" not in r.stderr
    assert "required: target" not in r.stderr  # --from must replace the positionals
    return r


def test_label_from_writes_one_label_per_graded_item(
    tmp_path: Path, set_dir: Path, work: Path
) -> None:
    grades = ["pass", None, "fail", "pass", None, "fail"]
    filled, sheet = filled_sheet(tmp_path, set_dir, work, grades)
    r = label_from(set_dir, filled)
    assert r.returncode == 0, r.stderr
    rows = labels(set_dir)
    expected = [(i["target"], i["check_id"], i["grade"]) for i in sheet["items"] if i["grade"]]
    assert [(x["target"], x["check_id"], x["grade"]) for x in rows] == expected
    assert len(rows) == 4
    for row in rows:
        assert set(row) == {"schema", "target", "check_id", "grade", "who", "time", "check_sha"}
        assert row["schema"] == SCHEMA
        assert row["who"] == "rita"
        assert TS.match(row["time"])
        assert isinstance(row["check_sha"], str)  # the checks exist in the set
    assert re.search(r"\b4\b", r.stdout) and re.search(r"\b2\b", r.stdout), r.stdout


def test_label_from_json_output(tmp_path: Path, set_dir: Path, work: Path) -> None:
    filled, _ = filled_sheet(tmp_path, set_dir, work, ["pass", None, "fail", "pass", None, None])
    r = label_from(set_dir, filled, "--json")
    assert r.returncode == 0, r.stderr
    assert r.json() == {"written": 3, "skipped": 3}


def test_label_from_skips_null_grades_and_they_stay_in_the_queue(
    tmp_path: Path, set_dir: Path, work: Path
) -> None:
    filled, sheet = filled_sheet(tmp_path, set_dir, work, ["pass", None, None, None, None, "fail"])
    assert label_from(set_dir, filled).returncode == 0
    assert len(labels(set_dir)) == 2
    again = tmp_path / "again.json"
    assert queue(set_dir, again).returncode == 0
    left = {(i["target"], i["check_id"]) for i in sheet_of(again)["items"]}
    graded = {(i["target"], i["check_id"]) for i in sheet["items"] if i["grade"]}
    everything = {(i["target"], i["check_id"]) for i in sheet["items"]}
    assert left == everything - graded
    assert len(left) == 4


def test_label_from_a_sheet_with_no_graded_items_writes_nothing(
    tmp_path: Path, set_dir: Path, work: Path
) -> None:
    filled, _ = filled_sheet(tmp_path, set_dir, work, [None] * 6)
    r = label_from(set_dir, filled, "--json")
    assert r.returncode == 0, r.stderr
    assert r.json() == {"written": 0, "skipped": 6}
    assert labels(set_dir) == []


@pytest.mark.parametrize("bad", ["maybe", "", "PASS", 1, True, ["pass"]])
def test_label_from_with_an_invalid_grade_exits_2_and_writes_nothing(
    tmp_path: Path, set_dir: Path, work: Path, bad: Any
) -> None:
    _, sheet = filled_sheet(tmp_path, set_dir, work, ["pass", "fail", None, None, None, None])
    sheet["items"][1]["grade"] = bad
    broken = write_json(tmp_path / "broken.json", sheet)
    seed = cli("label", "r1/t/2", "j1", "pass", "--who", "kim", "--set", set_dir)
    assert seed.returncode == 0, seed.stderr
    before = (set_dir / "labels.jsonl").read_bytes()
    r = label_from(set_dir, broken)
    assert r.returncode == 2
    assert r.stderr.strip() != ""
    assert (set_dir / "labels.jsonl").read_bytes() == before


def not_sheets(tmp_path: Path) -> dict[str, Path]:
    wrong = {"schema": "triana-evals/2", "run_id": "r1", "seed": 0, "items": []}
    broken = tmp_path / "broken.json"
    broken.write_text("{not json", encoding="utf-8")
    return {
        "list": write_json(tmp_path / "list.json", []),
        "no_items": write_json(tmp_path / "noitems.json", {"schema": SCHEMA, "run_id": "r1"}),
        "items_not_list": write_json(
            tmp_path / "notlist.json", {"schema": SCHEMA, "run_id": "r1", "seed": 0, "items": 3}
        ),
        "wrong_schema": write_json(tmp_path / "wrong.json", wrong),
        "malformed": broken,
        "a_trace": write_json(
            tmp_path / "trace.json",
            {"schema": SCHEMA, "id": "x", "messages": [], "source": "t", "scrubbed": True},
        ),
        "missing": tmp_path / "does-not-exist.json",
    }


@pytest.mark.parametrize(
    "name",
    ["list", "no_items", "items_not_list", "wrong_schema", "malformed", "a_trace", "missing"],
)
def test_label_from_a_file_that_is_not_a_sheet_exits_2(
    tmp_path: Path, set_dir: Path, name: str
) -> None:
    f = not_sheets(tmp_path)[name]
    r = label_from(set_dir, f)
    assert r.returncode == 2
    assert r.stderr.strip() != ""
    assert "Traceback" not in r.stderr
    assert labels(set_dir) == []


def test_label_from_with_positionals_exits_2(tmp_path: Path, set_dir: Path, work: Path) -> None:
    filled, _ = filled_sheet(tmp_path, set_dir, work, ["pass"] * 6)
    r = cli("label", "r1/t/0", "j1", "pass", "--from", filled, "--who", "rita", "--set", set_dir)
    assert r.returncode == 2
    assert labels(set_dir) == []


def test_label_from_without_who_exits_2(tmp_path: Path, set_dir: Path, work: Path) -> None:
    filled, _ = filled_sheet(tmp_path, set_dir, work, ["pass"] * 6)
    r = label_from(set_dir, filled, who=None)
    assert r.returncode == 2
    assert labels(set_dir) == []


# ------------------------------------------------------------ whole round trip


def test_round_trip_queue_fill_label_agree(tmp_path: Path, set_dir: Path, work: Path) -> None:
    build_run(tmp_path, set_dir, work, good=4, bad=4, checks=[J1, J2])
    out = tmp_path / "sheet.json"
    assert queue(set_dir, out).returncode == 0
    sheet = sheet_of(out)
    assert len(sheet["items"]) == 16
    verdict = verdicts(set_dir)
    flipped = {0, 3, 4}  # positions where the person disagrees with the judge
    expected: dict[str, dict[str, int]] = {}
    for pos, item in enumerate(sheet["items"]):
        judged = verdict[(item["target"], item["check_id"])]
        human = judged if pos not in flipped else ("fail" if judged == "pass" else "pass")
        item["grade"] = human
        e = expected.setdefault(
            item["check_id"],
            {"labelled": 0, "agree": 0, "check_fail_human_pass": 0, "check_pass_human_fail": 0},
        )
        e["labelled"] += 1
        if human == judged:
            e["agree"] += 1
        elif judged == "fail":
            e["check_fail_human_pass"] += 1
        else:
            e["check_pass_human_fail"] += 1
    filled = write_json(tmp_path / "filled.json", sheet)
    r = label_from(set_dir, filled, "--json")
    assert r.returncode == 0, r.stderr
    assert r.json() == {"written": 16, "skipped": 0}

    agree = cli("agree", "--run", "r1", "--json", "--set", set_dir)
    assert agree.returncode == 0, agree.stderr
    out_json = agree.json()
    assert out_json["labels"] == 16
    by_id = {c["id"]: c for c in out_json["checks"]}
    assert set(by_id) == set(expected)
    for check_id, counts in expected.items():
        got = by_id[check_id]
        for key, value in counts.items():
            assert got[key] == value, (check_id, key, got)
        assert got["stale"] == 0

    # Nothing is left to grade.
    again = tmp_path / "again.json"
    assert queue(set_dir, again).returncode == 0
    assert sheet_of(again)["items"] == []
