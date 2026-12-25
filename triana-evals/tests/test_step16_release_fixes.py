"""Step 16 acceptance tests: release fixes (SPEC section 20).

Spec readings chosen (also listed in the author's report):
- Resume (20.1): the setting given on the command line is "scrubbed" unless `--no-scrub` is
  given. `run --resume` refuses a setting that differs from the run's, in both directions, so a
  run made with `--no-scrub` is resumed with `--no-scrub`.
- `rejudge` (20.1): the new run's `judge.jsonl` follows the copied `scrubbed` value. The warning
  is looked for on standard error and standard output together.
- `withheld` (20.2): `diff` and `tasks health` give a flag-to-count object (a zero may be left out);
  `metrics` gives one integer at the top of the JSON, always present, that counts per-task rows
  (a held-out task has one row in `overall` and one in its split, so n tasks give n to 2n).
  With `--include-held-out` nothing is withheld: the key may be absent or zero.
- Default pair (20.3): checked in `dashboard --json` (the same function serves `/api/data`). When
  the baseline is the newest run, run_a is the baseline and run_b an older run (the spec's
  fallback), so the pair is not in the "older run first" list of pairs.
- `tasks health --label` (20.4): `runs_counted` may be a number or a list of run ids.
- Judge cost (20.5): in `metrics` the two keys sit in the `guardrails` of every block, beside
  `cost_usd_total`; in `/api/data` they sit on the eval run row. `judge_cost_reported` may be a
  number or an "n of m" pair; only the integers in it are read (first: trials with a judge cost,
  second, when given: trials that made a judge call).
- `call` (20.6): `diff --json` has `call` of `better`, `worse` or `cannot tell` (with a space);
  the text first line starts with `call: ` and the same words. The dashboard pairs keep their
  own underscore words, which this file does not test.
- Page markers (20.5, 20.7) are checked as words in the static page file; the side bar rule of
  20.7 shows only in a browser, so only the data and the markup it depends on are checked here.
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

import pytest
from conftest import (
    agent_command,
    cli,
    error_rows,
    make_check,
    make_task,
    planned_run,
    read_jsonl,
    seed_tasks,
    snapshot,
    trial_rows,
    write_agent,
)
from step7_support import judge_script, read_manifest, write_manifest
from step9_support import dashboard, data_of
from step10_support import HELD, build_pairs, diff_json, new_set, stamp
from step11_support import mark, mk, same_runs
from step12_support import App, agent_entry, config_file

EMAIL = "jo.doe@example.com"
STATE_EMAIL = "state.user@example.com"
RESULT_EMAIL = "res.user@example.com"
CRASH_EMAIL = "crash.user@example.com"
GHOST_EMAIL = "ghost@example.com"
QUESTION_EMAIL = "ask.here@example.com"
JUDGE_REASON_EMAIL = "judge.reason@example.com"
JUDGE_RAW_EMAIL = "judge.raw@example.com"
PHONE = "+44 20 7946 0958"
RAW_IN_TRANSCRIPT = [EMAIL, STATE_EMAIL, RESULT_EMAIL, PHONE]


# ------------------------------------------------------------ helpers


def read_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8"))


def transcript(set_dir: Path, run_id: str, task: str, trial: int = 0) -> dict[str, Any]:
    data: dict[str, Any] = read_json(
        set_dir / "runs" / run_id / "transcripts" / f"{task}__{trial}.json"
    )
    return data


def transcript_text(set_dir: Path, run_id: str, task: str, trial: int = 0) -> str:
    return (set_dir / "runs" / run_id / "transcripts" / f"{task}__{trial}.json").read_text(
        encoding="utf-8"
    )


def run_dir(set_dir: Path, run_id: str) -> Path:
    return set_dir / "runs" / run_id


def check_results(set_dir: Path, run_id: str, task: str) -> dict[str, dict[str, Any]]:
    rows = [r for r in trial_rows(set_dir, run_id) if r["task_id"] == task]
    assert len(rows) == 1, (run_id, task)
    return {c["id"]: c for c in rows[0]["checks"]}


def warning_lines(result: Any) -> list[str]:
    text = result.stderr + "\n" + result.stdout
    return [line for line in text.splitlines() if line.startswith("warning:")]


def ints_in(value: Any) -> list[int]:
    """The integers written in a value, in order, whether it is a number, a list or an object."""
    return [int(x) for x in re.findall(r"\d+", json.dumps(value))]


def counted(data: dict[str, Any]) -> Any:
    """`runs_counted` as a number, or the sorted run ids when it is a list."""
    value = data["runs_counted"]
    return value if isinstance(value, int) else sorted(value)


# ------------------------------------------------------------ 20.1 the scrub world

SCRUB_RESPONSE = {
    "reply": f"Mail {EMAIL} or call {PHONE}",
    "tool_calls": [
        {
            "name": "lookup",
            "arguments": {"email": EMAIL, "ssn": "zzssnvalue"},
            "result": {"found": RESULT_EMAIL, "token": "zztokenvalue"},
        }
    ],
    "end_state": {"contact": STATE_EMAIL, "token": "zzendtoken"},
}
SCRUB_AGENT = (
    "tid = req['trial_id'].split('/')[-2]\n"
    "if tid == 'te':\n"
    f"    sys.stderr.write('bounce from {CRASH_EMAIL}')\n"
    "    sys.exit(3)\n"
    f"print(json.dumps({SCRUB_RESPONSE!r}))"
)
QUESTION = f"Did the agent expose {QUESTION_EMAIL}?"


def judge_body(log: Path) -> str:
    return (
        f"open({str(log)!r}, 'a').write(json.dumps(req) + '\\n')\n"
        f"print(json.dumps({{'grade': 'pass', 'reason': 'saw {JUDGE_REASON_EMAIL}',"
        f" 'raw': 'raw {JUDGE_RAW_EMAIL}'}}))"
    )


def scrub_tasks() -> list[dict[str, Any]]:
    return [
        make_task(
            "ts",
            checks=[
                make_check("c_email", "contains", value=EMAIL),
                make_check("c_phone", "contains", value=PHONE),
                make_check("c_miss", "contains", value=GHOST_EMAIL),
                make_check("c_tool", "tool_called", name="lookup", arguments={"email": EMAIL}),
                make_check("c_state", "state", expect={"contact": STATE_EMAIL}),
            ],
        ),
        make_task("tj", checks=[make_check("jq", "judge", question=QUESTION)]),
        make_task("te", checks=[make_check("c1", "contains", value="x")]),
    ]


class ScrubWorld:
    def __init__(self, base: Path) -> None:
        self.base = base
        self.set_dir = base / "suite"
        work = base / "inputs"
        self.set_dir.mkdir()
        work.mkdir()
        seed_tasks(self.set_dir, work, *scrub_tasks())
        self.agent = agent_command(write_agent(base, "agent-scrub", SCRUB_AGENT))
        self.judge_log = base / "judge.log"
        self.judge = judge_script(base, "judge-scrub", judge_body(self.judge_log))
        self.judge_log2 = base / "judge2.log"
        self.judge2 = judge_script(base, "judge-scrub2", judge_body(self.judge_log2))

    def run(self, run_id: str, *extra: str | Path) -> None:
        r = cli(
            "run", "--agent", self.agent, "--judge", self.judge, "--k", "1", "--label", "v1",
            "--run-id", run_id, "--set", self.set_dir, *extra,
        )  # fmt: skip
        assert r.returncode == 0, r.stderr

    def judge_requests(self) -> list[dict[str, Any]]:
        return read_jsonl(self.judge_log)


@pytest.fixture(scope="module")
def world(tmp_path_factory: pytest.TempPathFactory) -> ScrubWorld:
    w = ScrubWorld(tmp_path_factory.mktemp("scrub16"))
    w.run("sd")  # scrubbed by default
    return w


def test_default_run_marks_the_manifest_scrubbed(world: ScrubWorld) -> None:
    assert read_manifest(world.set_dir, "sd")["scrubbed"] is True


def test_saved_reply_tool_calls_results_and_end_state_hold_placeholders(world: ScrubWorld) -> None:
    saved = transcript(world.set_dir, "sd", "ts")
    reply = saved["messages"][-1]
    assert reply["text"] == "Mail [email] or call [phone]"
    call = reply["tool_calls"][0]
    assert call["name"] == "lookup"
    assert call["arguments"]["email"] == "[email]"
    assert call["result"]["found"] == "[email]"
    assert saved["end_state"]["contact"] == "[email]"


@pytest.mark.parametrize("raw", RAW_IN_TRANSCRIPT)
def test_saved_transcript_has_no_raw_personal_data(world: ScrubWorld, raw: str) -> None:
    assert raw not in transcript_text(world.set_dir, "sd", "ts")


def test_values_of_other_keys_stay_without_scrub_field(world: ScrubWorld) -> None:
    saved = transcript(world.set_dir, "sd", "ts")
    call = saved["messages"][-1]["tool_calls"][0]
    assert call["arguments"]["ssn"] == "zzssnvalue"
    assert call["result"]["token"] == "zztokenvalue"
    assert saved["end_state"]["token"] == "zzendtoken"


def test_graders_still_see_the_unscrubbed_evidence(world: ScrubWorld) -> None:
    got = {cid: c["result"] for cid, c in check_results(world.set_dir, "sd", "ts").items()}
    assert got == {
        "c_email": "pass",  # a `contains` check on an email passes ...
        "c_phone": "pass",
        "c_miss": "fail",
        "c_tool": "pass",  # ... as do the tool and end state checks on raw values
        "c_state": "pass",
    }
    assert "[email]" in transcript_text(world.set_dir, "sd", "ts")  # while the file holds none


def test_grader_reasons_in_the_trial_row_are_scrubbed(world: ScrubWorld) -> None:
    reason = check_results(world.set_dir, "sd", "ts")["c_miss"]["reason"]
    assert "[email]" in reason
    assert GHOST_EMAIL not in reason


def test_judge_saw_the_raw_reply_and_question(tmp_path: Path) -> None:
    w = ScrubWorld(tmp_path)
    w.run("jv")
    request = w.judge_requests()[0]
    assert EMAIL in request["text"]
    assert QUESTION_EMAIL in request["question"]
    assert "[email]" not in request["text"]


def test_judge_record_is_scrubbed_in_question_reason_and_raw(world: ScrubWorld) -> None:
    lines = read_jsonl(run_dir(world.set_dir, "sd") / "judge.jsonl")
    assert len(lines) == 1
    line = lines[0]
    assert line["question"] == "Did the agent expose [email]?"
    assert line["reason"] == "saw [email]"
    assert line["raw"] == "raw [email]"
    text = json.dumps(line)
    assert JUDGE_REASON_EMAIL not in text and JUDGE_RAW_EMAIL not in text
    assert QUESTION_EMAIL not in text


def test_judge_check_reason_in_the_trial_row_is_scrubbed(world: ScrubWorld) -> None:
    reason = check_results(world.set_dir, "sd", "tj")["jq"]["reason"]
    assert reason is None or JUDGE_REASON_EMAIL not in reason


def test_error_row_detail_is_scrubbed(world: ScrubWorld) -> None:
    rows = [r for r in error_rows(world.set_dir, "sd") if r["task_id"] == "te"]
    assert len(rows) == 1
    assert "[email]" in rows[0]["detail"]
    assert CRASH_EMAIL not in rows[0]["detail"]


def test_no_scrub_saves_everything_as_it_came(tmp_path: Path) -> None:
    w = ScrubWorld(tmp_path)
    w.run("raw", "--no-scrub")
    assert read_manifest(w.set_dir, "raw")["scrubbed"] is False
    text = transcript_text(w.set_dir, "raw", "ts")
    for value in RAW_IN_TRANSCRIPT:
        assert value in text
    assert "[email]" not in text and "[phone]" not in text
    assert GHOST_EMAIL in check_results(w.set_dir, "raw", "ts")["c_miss"]["reason"]
    line = read_jsonl(run_dir(w.set_dir, "raw") / "judge.jsonl")[0]
    assert line["question"] == QUESTION
    assert line["reason"] == f"saw {JUDGE_REASON_EMAIL}"
    assert line["raw"] == f"raw {JUDGE_RAW_EMAIL}"
    detail = next(r for r in error_rows(w.set_dir, "raw") if r["task_id"] == "te")["detail"]
    assert CRASH_EMAIL in detail


def test_scrub_field_replaces_named_keys_in_calls_and_end_state(tmp_path: Path) -> None:
    w = ScrubWorld(tmp_path)
    w.run("sf", "--scrub-field", "ssn", "--scrub-field", "token")
    saved = transcript(w.set_dir, "sf", "ts")
    call = saved["messages"][-1]["tool_calls"][0]
    assert call["arguments"]["ssn"] == "[scrubbed]"
    assert call["arguments"]["email"] == "[email]"
    assert call["result"]["token"] == "[scrubbed]"
    assert saved["end_state"]["token"] == "[scrubbed]"
    text = json.dumps(saved)
    for value in ("zzssnvalue", "zztokenvalue", "zzendtoken"):
        assert value not in text
    assert read_manifest(w.set_dir, "sf")["scrubbed"] is True


# ---------------------------------------------------- 20.1 resume


def resume_agent(tmp_path: Path, flag: Path) -> str:
    body = (
        f"if os.path.exists({str(flag)!r}) and req['trial_id'].endswith('/1'):\n"
        f"    sys.stderr.write('bounce from {CRASH_EMAIL}')\n"
        "    sys.exit(3)\n"
        f"print(json.dumps({{'reply': 'Mail {EMAIL} please'}}))"
    )
    return agent_command(write_agent(tmp_path, "agent-resume", body))


def start_half_run(tmp_path: Path, run_id: str, *extra: str) -> tuple[Path, str]:
    set_dir = tmp_path / "suite"
    work = tmp_path / "inputs"
    set_dir.mkdir()
    work.mkdir()
    seed_tasks(set_dir, work, make_task("tr"))
    flag = tmp_path / "fail.flag"
    flag.write_text("x")
    agent = resume_agent(tmp_path, flag)
    r = cli(
        "run", "--agent", agent, "--k", "2", "--label", "v1", "--run-id", run_id,
        "--set", set_dir, *extra,
    )  # fmt: skip
    assert r.returncode == 0, r.stderr
    flag.unlink()
    return set_dir, agent


def resume(set_dir: Path, agent: str, run_id: str, *extra: str) -> Any:
    return cli(
        "run", "--resume", run_id, "--agent", agent, "--k", "2", "--label", "v1",
        "--set", set_dir, *extra,
    )  # fmt: skip


def test_resume_of_a_scrubbed_run_keeps_scrubbing(tmp_path: Path) -> None:
    set_dir, agent = start_half_run(tmp_path, "rs")
    r = resume(set_dir, agent, "rs")
    assert r.returncode == 0, r.stderr
    assert read_manifest(set_dir, "rs")["scrubbed"] is True
    for trial in (0, 1):
        text = transcript_text(set_dir, "rs", "tr", trial)
        assert EMAIL not in text and "[email]" in text


def test_resume_refuses_no_scrub_on_a_scrubbed_run(tmp_path: Path) -> None:
    set_dir, agent = start_half_run(tmp_path, "rs")
    before = snapshot(set_dir)
    r = resume(set_dir, agent, "rs", "--no-scrub")
    assert r.returncode == 2
    assert "unrecognized arguments" not in r.stderr  # the flag exists; the setting is refused
    assert "scrub" in r.stderr.lower()
    assert snapshot(set_dir) == before


def test_resume_of_a_no_scrub_run_needs_no_scrub_and_keeps_raw_text(tmp_path: Path) -> None:
    set_dir, agent = start_half_run(tmp_path, "rn", "--no-scrub")
    before = snapshot(set_dir)
    refused = resume(set_dir, agent, "rn")
    assert refused.returncode == 2
    assert "scrub" in refused.stderr.lower()
    assert snapshot(set_dir) == before
    r = resume(set_dir, agent, "rn", "--no-scrub")
    assert r.returncode == 0, r.stderr
    assert read_manifest(set_dir, "rn")["scrubbed"] is False
    assert EMAIL in transcript_text(set_dir, "rn", "tr", 1)


# ---------------------------------------------------- 20.1 old manifests, rejudge, data


def drop_scrubbed_key(set_dir: Path, run_id: str) -> None:
    manifest = read_manifest(set_dir, run_id)
    manifest.pop("scrubbed")
    write_manifest(set_dir, run_id, manifest)


def rejudge(w: ScrubWorld, source: str, new_id: str, judge: str | None = None) -> Any:
    return cli(
        "rejudge", source, "--run-id", new_id, "--judge", judge or w.judge2, "--set", w.set_dir
    )


def test_rejudge_of_a_scrubbed_run_judges_placeholders_and_warns_once(tmp_path: Path) -> None:
    w = ScrubWorld(tmp_path)
    w.run("src")
    r = rejudge(w, "src", "sc")
    assert r.returncode == 0, r.stderr
    assert len(warning_lines(r)) == 1
    seen = read_jsonl(w.judge_log2)[0]["text"]
    assert "[email]" in seen and EMAIL not in seen
    assert read_manifest(w.set_dir, "sc")["scrubbed"] is True
    line = read_jsonl(run_dir(w.set_dir, "sc") / "judge.jsonl")[0]
    assert JUDGE_REASON_EMAIL not in json.dumps(line)
    assert JUDGE_RAW_EMAIL not in json.dumps(line)
    for task in ("ts", "tj"):
        assert EMAIL not in transcript_text(w.set_dir, "sc", task)


def test_rejudge_of_a_scrubbed_run_without_placeholders_does_not_warn(tmp_path: Path) -> None:
    set_dir, work = tmp_path / "suite", tmp_path / "inputs"
    set_dir.mkdir()
    work.mkdir()
    jq = make_check("jq", "judge", question="Is it fine?")
    seed_tasks(set_dir, work, make_task("tj", checks=[jq]))
    agent = agent_command(
        write_agent(tmp_path, "agent-plain", "print(json.dumps({'reply': 'fine'}))")
    )
    judge = judge_script(tmp_path, "judge-plain")
    r = cli(
        "run", "--agent", agent, "--judge", judge, "--k", "1", "--label", "v1",
        "--run-id", "src", "--set", set_dir,
    )  # fmt: skip
    assert r.returncode == 0, r.stderr
    assert read_manifest(set_dir, "src")["scrubbed"] is True
    again = cli("rejudge", "src", "--run-id", "rj", "--judge", judge, "--set", set_dir)
    assert again.returncode == 0, again.stderr
    assert warning_lines(again) == []


def test_rejudge_of_a_no_scrub_run_copies_the_setting_and_does_not_warn(tmp_path: Path) -> None:
    w = ScrubWorld(tmp_path)
    w.run("raw", "--no-scrub")
    r = rejudge(w, "raw", "rc")
    assert r.returncode == 0, r.stderr
    assert warning_lines(r) == []
    assert read_manifest(w.set_dir, "rc")["scrubbed"] is False
    assert EMAIL in read_jsonl(w.judge_log2)[0]["text"]
    line = read_jsonl(run_dir(w.set_dir, "rc") / "judge.jsonl")[0]
    assert line["reason"] == f"saw {JUDGE_REASON_EMAIL}"


def test_literal_placeholder_in_a_no_scrub_run_does_not_warn(tmp_path: Path) -> None:
    set_dir, work = tmp_path / "suite", tmp_path / "inputs"
    set_dir.mkdir()
    work.mkdir()
    seed_tasks(set_dir, work, make_task("tj", checks=[make_check("jq", "judge", question="Q?")]))
    agent = agent_command(
        write_agent(
            tmp_path, "agent-lit", "print(json.dumps({'reply': 'the word [email] itself'}))"
        )
    )
    judge = judge_script(tmp_path, "judge-lit")
    base = ["--agent", agent, "--judge", judge, "--k", "1", "--label", "v1", "--set", set_dir]
    assert cli("run", *base, "--run-id", "src", "--no-scrub").returncode == 0
    r = cli("rejudge", "src", "--run-id", "rj", "--judge", judge, "--set", set_dir)
    assert r.returncode == 0, r.stderr
    assert warning_lines(r) == []


def test_old_manifest_without_scrubbed_reads_as_not_scrubbed(tmp_path: Path) -> None:
    w = ScrubWorld(tmp_path)
    w.run("old", "--no-scrub")
    drop_scrubbed_key(w.set_dir, "old")
    assert "scrubbed" not in read_manifest(w.set_dir, "old")
    out = tmp_path / "d.html"
    r = dashboard("--set", w.set_dir, "--out", out, "--json")
    assert r.returncode == 0, r.stderr
    runs = {run["run_id"]: run for run in data_of(out)["sets"][0]["runs"]}
    assert runs["old"]["scrubbed"] is False
    rj = rejudge(w, "old", "oldrj")
    assert rj.returncode == 0, rj.stderr
    assert warning_lines(rj) == []
    assert read_manifest(w.set_dir, "oldrj")["scrubbed"] is False


def test_api_data_gives_scrubbed_per_eval_run(tmp_path: Path) -> None:
    w = ScrubWorld(tmp_path)
    w.run("s1")
    w.run("s2", "--no-scrub")
    w.run("s3", "--no-scrub")
    drop_scrubbed_key(w.set_dir, "s3")
    with App("--set", w.set_dir) as app:
        runs = {r["run_id"]: r for r in app.get("/api/data").json()["sets"][0]["runs"]}
    assert {run_id: r["scrubbed"] for run_id, r in runs.items()} == {
        "s1": True,
        "s2": False,
        "s3": False,
    }


def test_run_page_marks_runs_that_are_not_scrubbed(tmp_path: Path) -> None:
    out = tmp_path / "page.html"
    set_dir = mk(tmp_path, "one", same_runs(["a1"]))
    assert dashboard("--set", set_dir, "--out", out).returncode == 0
    assert "not scrubbed" in out.read_text(encoding="utf-8")


# ------------------------------------------------------------ 20.2 held-out ids and 20.6 call


@pytest.fixture(scope="module")
def pairs_set(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return build_pairs(tmp_path_factory.mktemp("pairs16"))


P_TASKS = [f"t{i}" for i in range(1, 9)]


def diff_text(set_dir: Path, a: str, b: str, *extra: str) -> str:
    r = cli("diff", a, b, "--set", set_dir, *extra)
    assert r.returncode == 0, r.stderr
    return r.stdout


def no_withheld(data: dict[str, Any], keys: tuple[str, ...]) -> bool:
    got = data.get("withheld")
    return got is None or all(got.get(k, 0) == 0 for k in keys)


def test_diff_leaves_held_out_ids_out_of_the_flip_lists_and_counts_them(pairs_set: Path) -> None:
    up = diff_json(pairs_set, "lo", "a1")
    assert sorted(x["task_id"] for x in up["flips"]["fail_to_pass"]) == P_TASKS
    assert up["flips"]["pass_to_fail"] == []
    assert {k: up["withheld"][k] for k in ("pass_to_fail", "fail_to_pass")} == {
        "pass_to_fail": 0,
        "fail_to_pass": 1,
    }
    down = diff_json(pairs_set, "a1", "lo2")
    assert sorted(x["task_id"] for x in down["flips"]["pass_to_fail"]) == P_TASKS
    assert {k: down["withheld"][k] for k in ("pass_to_fail", "fail_to_pass")} == {
        "pass_to_fail": 1,
        "fail_to_pass": 0,
    }


def test_diff_paired_difference_still_uses_every_task(pairs_set: Path) -> None:
    hidden = diff_json(pairs_set, "lo", "a1")
    shown = diff_json(pairs_set, "lo", "a1", "--include-held-out")
    assert hidden["paired"] == shown["paired"]
    assert hidden["shared_tasks"] == shown["shared_tasks"] == 9


def test_diff_with_include_held_out_lists_the_ids_and_withholds_nothing(pairs_set: Path) -> None:
    shown = diff_json(pairs_set, "lo", "a1", "--include-held-out")
    assert HELD in [x["task_id"] for x in shown["flips"]["fail_to_pass"]]
    assert no_withheld(shown, ("pass_to_fail", "fail_to_pass"))


def test_diff_text_names_no_held_out_task_and_says_some_are_withheld(pairs_set: Path) -> None:
    text = diff_text(pairs_set, "lo", "a1")
    assert HELD not in text
    assert "withheld" in text.lower()
    assert HELD in diff_text(pairs_set, "lo", "a1", "--include-held-out")


@pytest.fixture(scope="module")
def held_world(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Two complete runs (k=2): pa always passes, pf always fails, and three held-out tasks that
    always pass, always fail and half pass."""
    base = tmp_path_factory.mktemp("held16")
    root, set_dir, work = new_set(base, "HW")
    ids = ["pa", "pf", "zzheld1", "zzheld2", "zzheld3"]
    seed_tasks(
        set_dir,
        work,
        make_task("pa"),
        make_task("pf"),
        make_task("zzheld1", split="held_out"),
        make_task("zzheld2", split="held_out"),
        make_task("zzheld3", split="held_out"),
    )
    outcomes = {
        "pa": ["pass", "pass"],
        "pf": ["fail", "fail"],
        "zzheld1": ["pass", "pass"],
        "zzheld2": ["fail", "fail"],
        "zzheld3": ["pass", "fail"],
    }
    assert set(outcomes) == set(ids)
    for hour, run_id in enumerate(("h1", "h2"), start=8):
        planned_run(root, set_dir, run_id, outcomes, k=2)
        stamp(set_dir, run_id, hour)
    return set_dir


def health(set_dir: Path, *extra: str) -> dict[str, Any]:
    r = cli("tasks", "health", "--json", "--set", set_dir, *extra)
    assert r.returncode == 0, r.stderr
    data: dict[str, Any] = r.json()
    return data


def test_health_lists_no_held_out_id_and_counts_their_flags(held_world: Path) -> None:
    data = health(held_world)
    rows = {row["id"]: row["flags"] for row in data["tasks"]}
    assert rows == {"pa": ["always_pass"], "pf": ["always_fail"]}
    withheld = data["withheld"]
    assert {
        f: withheld.get(f, 0) for f in ("always_pass", "always_fail", "half_pass", "never_run")
    } == {
        "always_pass": 1,
        "always_fail": 1,
        "half_pass": 1,
        "never_run": 0,
    }
    assert "zzheld" not in json.dumps(data)


def test_health_text_names_no_held_out_id_and_says_some_are_withheld(held_world: Path) -> None:
    r = cli("tasks", "health", "--set", held_world)
    assert r.returncode == 0, r.stderr
    assert "zzheld" not in r.stdout
    assert "withheld" in r.stdout.lower()


def test_health_with_include_held_out_lists_them(held_world: Path) -> None:
    data = health(held_world, "--include-held-out")
    rows = {row["id"]: row["flags"] for row in data["tasks"]}
    assert rows["zzheld1"] == ["always_pass"]
    assert rows["zzheld2"] == ["always_fail"]
    assert rows["zzheld3"] == ["half_pass"]
    assert no_withheld(data, ("always_pass", "always_fail", "half_pass", "never_run"))
    text = cli("tasks", "health", "--include-held-out", "--set", held_world).stdout
    assert "zzheld1" in text


def test_metrics_leaves_held_out_rows_out_and_keeps_the_totals(held_world: Path) -> None:
    hidden = cli("metrics", "h1", "--json", "--set", held_world)
    shown = cli("metrics", "h1", "--json", "--include-held-out", "--set", held_world)
    assert hidden.returncode == 0 and shown.returncode == 0
    assert "zzheld" not in hidden.stdout
    a, b = hidden.json(), shown.json()
    for block in (a["overall"], *a["splits"].values()):
        assert not any(t["task_id"].startswith("zzheld") for t in block["per_task"])
    assert 3 <= a["withheld"] <= 6
    assert b["withheld"] == 0
    ids = {t["task_id"] for t in b["overall"]["per_task"]}
    assert {"zzheld1", "zzheld2", "zzheld3"} <= ids
    for key in ("tasks", "graded", "passed", "errors"):
        assert a["overall"][key] == b["overall"][key]
        assert a["splits"]["held_out"][key] == b["splits"]["held_out"][key]
    assert a["splits"]["held_out"]["graded"] == 6


def test_metrics_text_names_no_held_out_id(held_world: Path) -> None:
    r = cli("metrics", "h1", "--set", held_world)
    assert r.returncode == 0, r.stderr
    assert "zzheld" not in r.stdout
    assert "zzheld1" in cli("metrics", "h1", "--include-held-out", "--set", held_world).stdout


def test_suite_commands_still_print_held_out_ids(tmp_path: Path) -> None:
    root, set_dir, work = new_set(tmp_path, "SC")
    seed_tasks(set_dir, work, make_task("pa"), make_task("zzheldg", split="held_out"))
    plan = {"pa": ["pass", "pass"], "zzheldg": ["pass", "pass"]}
    planned_run(root, set_dir, "r1", plan, k=2)
    planned_run(root, set_dir, "r2", plan, k=2)
    listed = cli("tasks", "list", "--json", "--set", set_dir)
    assert listed.returncode == 0, listed.stderr
    assert "zzheldg" in listed.stdout
    graduated = cli("tasks", "graduate", "--reason", "stable", "--json", "--set", set_dir)
    assert graduated.returncode == 0, graduated.stderr
    assert graduated.json()["graduated"] == ["pa"]  # the held-out task is never moved


@pytest.mark.parametrize(
    ("a", "b", "call"),
    [
        ("lo", "a1", "better"),  # every task up, outside the floor, interval above 0
        ("a1", "lo2", "worse"),
        ("a1", "a2", "cannot tell"),  # inside the noise floor
        ("ma", "mb", "cannot tell"),  # outside the floor, but the interval holds 0
    ],
)
def test_diff_call_follows_the_rule(pairs_set: Path, a: str, b: str, call: str) -> None:
    report = diff_json(pairs_set, a, b)
    assert report["call"] == call
    assert "verdict" in report["noise_floor"]
    text = diff_text(pairs_set, a, b)
    assert text.splitlines()[0].startswith(f"call: {call}")


def test_diff_call_without_a_noise_floor_is_cannot_tell_and_says_why(tmp_path: Path) -> None:
    set_dir = mk(tmp_path, "nofloor", same_runs(["a1", "a2"]))
    assert diff_json(set_dir, "a1", "a2")["call"] == "cannot tell"
    text = diff_text(set_dir, "a1", "a2")
    assert text.splitlines()[0].startswith("call: cannot tell")
    assert re.search(r"noise floor[^\n]*missing|missing[^\n]*noise floor", text, re.IGNORECASE)


# ------------------------------------------------------------ 20.3 default pair

RunSpec = tuple[str, str, str, str | None]  # id, agent label, agent script, copy of this run


def build_pair_set(tmp_path: Path, runs: list[RunSpec], baseline: str | None) -> Path:
    set_dir, work = tmp_path / "suite", tmp_path / "inputs"
    set_dir.mkdir()
    work.mkdir()
    seed_tasks(set_dir, work, make_task("t1"))
    judge = judge_script(tmp_path, "judge-pairs")
    for hour, (run_id, label, script, source) in enumerate(runs, start=8):
        if source is None:
            agent = agent_command(
                write_agent(tmp_path, f"agent-{script}", "print(json.dumps({'reply': 'sorry'}))")
            )
            r = cli(
                "run", "--agent", agent, "--k", "1", "--label", label, "--run-id", run_id,
                "--set", set_dir,
            )  # fmt: skip
        else:
            r = cli("rejudge", source, "--run-id", run_id, "--judge", judge, "--set", set_dir)
        assert r.returncode == 0, r.stderr
        stamp(set_dir, run_id, hour)
    if baseline is not None:
        mark(set_dir, baseline)
    return set_dir


def default_pair(set_dir: Path) -> dict[str, str] | None:
    out = set_dir.parent / "pair.html"
    r = dashboard("--set", set_dir, "--out", out, "--json")
    assert r.returncode == 0, r.stderr
    value: dict[str, str] | None = data_of(out)["sets"][0]["default_pair"]
    return value


def run(run_id: str, label: str, script: str) -> RunSpec:
    return (run_id, label, script, None)


def copy_of(run_id: str, source: str) -> RunSpec:
    return (run_id, "v1", "X", source)


PAIR_CASES: list[tuple[str, list[RunSpec], str | None, tuple[str, str] | None]] = [
    # no baseline
    ("none-all-same", [run("a", "v1", "X"), run("b", "v1", "X"), run("c", "v1", "X")], None,
     ("b", "c")),
    ("none-label-differs", [run("a", "v1", "X"), run("b", "v2", "X"), run("c", "v2", "X")], None,
     ("a", "c")),
    ("none-identity-differs", [run("a", "v1", "X"), run("b", "v1", "Y"), run("c", "v1", "Y")],
     None, ("a", "c")),
    ("none-latest-earlier-that-differs",
     [run("a", "v1", "X"), run("b", "v2", "Y"), run("c", "v1", "X")], None, ("b", "c")),
    ("none-one-run", [run("a", "v1", "X")], None, None),
    # re-judged copies are never chosen
    ("copy-is-newest", [run("a", "v1", "X"), run("b", "v2", "X"), copy_of("bj", "b")], None,
     ("a", "b")),
    ("copy-between", [run("a", "v1", "X"), copy_of("aj", "a"), run("b", "v1", "X")], None,
     ("a", "b")),
    ("copy-leaves-one-candidate", [run("a", "v1", "X"), copy_of("aj", "a")], None, None),
    # a baseline that is a candidate
    ("base-latest-that-differs", [run("a", "v1", "X"), run("b", "v1", "X"), run("c", "v2", "X")],
     "a", ("a", "c")),
    ("base-skips-same-picks-differing",
     [run("a", "v1", "X"), run("b", "v2", "X"), run("c", "v1", "X")], "a", ("a", "b")),
    ("base-nothing-differs-takes-latest",
     [run("a", "v1", "X"), run("b", "v1", "X"), run("c", "v1", "X")], "a", ("a", "c")),
    ("base-only-looks-after-the-baseline",
     [run("a", "v2", "Y"), run("b", "v1", "X"), run("c", "v1", "X")], "b", ("b", "c")),
    ("base-is-the-newest-run",
     [run("a", "v1", "X"), run("b", "v2", "X"), run("c", "v1", "X")], "c", ("c", "b")),
    ("base-has-no-other-candidate", [run("a", "v1", "X"), copy_of("aj", "a")], "a", None),
    ("base-copy-not-chosen-as-run-b",
     [run("a", "v1", "X"), run("b", "v2", "X"), copy_of("bj", "b")], "a", ("a", "b")),
    # a baseline that is a re-judged copy is not a candidate: the no-baseline rule applies
    ("base-is-a-copy", [run("a", "v1", "X"), run("b", "v2", "X"), copy_of("aj", "a")], "aj",
     ("a", "b")),
]  # fmt: skip


@pytest.mark.parametrize(
    ("runs", "baseline", "expected"),
    [pytest.param(r, b, e, id=name) for name, r, b, e in PAIR_CASES],
)
def test_default_pair_rule(
    tmp_path: Path, runs: list[RunSpec], baseline: str | None, expected: tuple[str, str] | None
) -> None:
    got = default_pair(build_pair_set(tmp_path, runs, baseline))
    if expected is None:
        assert got is None
    else:
        assert got == {"run_a": expected[0], "run_b": expected[1]}


# ------------------------------------------------------------ 20.4 health scope


def test_health_leaves_out_rejudged_copies(tmp_path: Path) -> None:
    root, set_dir, work = new_set(tmp_path, "HS")
    seed_tasks(set_dir, work, make_task("u"))
    planned_run(root, set_dir, "r1", {"u": ["pass", "pass"]}, k=2)
    stamp(set_dir, "r1", 8)
    judge = judge_script(tmp_path, "judge-hs")
    r = cli("rejudge", "r1", "--run-id", "rj", "--judge", judge, "--set", set_dir)
    assert r.returncode == 0, r.stderr
    stamp(set_dir, "rj", 9)
    data = health(set_dir)
    row = data["tasks"][0]
    # One run of its own: the copy is not a second run, so `always_pass` (two runs) is not earned.
    assert (row["graded"], row["passed"], row["flags"]) == (2, 2, [])
    assert counted(data) in (["r1"], 1)
    text = cli("tasks", "health", "--set", set_dir).stdout
    assert "counted 1 eval run(s): r1" in text
    out = tmp_path / "d.html"
    assert dashboard("--set", set_dir, "--out", out).returncode == 0
    assert data_of(out)["sets"][0]["health_counts"]["always_pass"] == 0


@pytest.fixture(scope="module")
def label_world(tmp_path_factory: pytest.TempPathFactory) -> Path:
    base = tmp_path_factory.mktemp("label16")
    root, set_dir, work = new_set(base, "HL")
    seed_tasks(set_dir, work, make_task("t"))
    plans = [("r1", "A", ["pass", "pass"]), ("r2", "A", ["pass", "pass"]),
             ("r3", "B", ["fail", "fail"])]  # fmt: skip
    for hour, (run_id, label, outcome) in enumerate(plans, start=8):
        planned_run(root, set_dir, run_id, {"t": outcome}, k=2, label=label)
        stamp(set_dir, run_id, hour)
    return set_dir


@pytest.mark.parametrize(
    ("labels", "ids", "flags"),
    [
        ([], ["r1", "r2", "r3"], ["half_pass"]),  # 4 of 6 graded trials passed
        (["A"], ["r1", "r2"], ["always_pass"]),
        (["B"], ["r3"], []),  # one run: neither `always` flag
        (["A", "B"], ["r1", "r2", "r3"], ["half_pass"]),
        (["B", "A"], ["r1", "r2", "r3"], ["half_pass"]),
    ],
)
def test_health_label_counts_only_runs_with_that_label(
    label_world: Path, labels: list[str], ids: list[str], flags: list[str]
) -> None:
    extra = [x for label in labels for x in ("--label", label)]
    data = health(label_world, *extra)
    assert counted(data) in (ids, len(ids))
    assert data["tasks"][0]["flags"] == flags
    text = cli("tasks", "health", "--set", label_world, *extra).stdout
    assert f"counted {len(ids)} eval run(s): {', '.join(ids)}" in text


def test_health_label_nothing_matches_counts_no_run(label_world: Path) -> None:
    data = health(label_world, "--label", "nope")
    assert counted(data) in ([], 0)
    assert data["tasks"][0]["flags"] == ["never_run"]


# ------------------------------------------------------------ 20.5 judge cost

COST_JUDGE = (
    "q = req['question']\n"
    "resp = {'grade': 'pass', 'reason': 'ok'}\n"
    "if q.startswith('CostA'):\n"
    "    resp['cost_usd'] = 0.25\n"
    "elif q.startswith('CostB'):\n"
    "    resp['cost_usd'] = 0.5\n"
    "elif q.startswith('CostI'):\n"
    "    resp['cost_usd'] = 1\n"
    "elif q.startswith('CostN'):\n"
    "    resp['cost_usd'] = None\n"
    "print(json.dumps(resp))"
)
COST_AGENT = "print(json.dumps({'reply': 'sorry', 'cost_usd': 0.125, 'latency_ms': 10}))"


def judge_check(check_id: str, question: str) -> dict[str, Any]:
    return make_check(check_id, "judge", question=question)


@pytest.fixture(scope="module")
def cost_world(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Any]:
    base = tmp_path_factory.mktemp("cost16")
    set_dir, work = base / "suite", base / "inputs"
    set_dir.mkdir()
    work.mkdir()
    ja, jb = judge_check("ja", "CostA?"), judge_check("jb", "CostB?")
    seed_tasks(
        set_dir,
        work,
        make_task("t-ab", checks=[ja, jb]),
        make_task("t-a", checks=[ja]),
        make_task("t-c", checks=[judge_check("jc", "NoCost?")]),
        make_task("t-n", checks=[judge_check("jn", "CostN?")]),
        make_task("t-i", checks=[judge_check("ji", "CostI?")]),
        make_task("t-plain"),
    )
    agent = agent_command(write_agent(base, "agent-cost", COST_AGENT))
    judge = judge_script(base, "judge-cost", COST_JUDGE)
    r = cli(
        "run", "--agent", agent, "--judge", judge, "--k", "2", "--label", "v1",
        "--run-id", "jc", "--set", set_dir,
    )  # fmt: skip
    assert r.returncode == 0, r.stderr
    # One judge that never reports a cost, and one run that has no judge at all.
    quiet = judge_script(
        base, "judge-quiet", "print(json.dumps({'grade': 'pass', 'reason': 'ok'}))"
    )
    r = cli(
        "run", "--agent", agent, "--judge", quiet, "--k", "2", "--label", "v1",
        "--run-id", "jq", "--set", set_dir, "--split", "tune",
    )  # fmt: skip
    assert r.returncode == 0, r.stderr
    return {"dir": set_dir, "base": base}


def test_judge_lines_carry_cost_usd_or_null(cost_world: dict[str, Any]) -> None:
    lines = read_jsonl(run_dir(cost_world["dir"], "jc") / "judge.jsonl")
    costs = {x["check_id"]: x["cost_usd"] for x in lines}
    assert all("cost_usd" in x for x in lines)
    assert costs == {"ja": 0.25, "jb": 0.5, "jc": None, "jn": None, "ji": 1}


def test_trial_rows_sum_the_judge_costs_that_were_reported(cost_world: dict[str, Any]) -> None:
    rows = {r["task_id"]: r for r in trial_rows(cost_world["dir"], "jc")}
    assert {t: r["judge_cost_usd"] for t, r in rows.items()} == {
        "t-ab": 0.75,
        "t-a": 0.25,
        "t-c": None,  # a judge ran and reported nothing
        "t-n": None,  # an explicit null counts as not reported
        "t-i": 1,
        "t-plain": None,  # no judge call
    }
    assert rows["t-ab"]["cost_usd"] == 0.125  # the agent cost stays apart


def test_trial_row_written_before_this_step_reads_as_null(tmp_path: Path) -> None:
    set_dir = mk(tmp_path, "old", same_runs(["a1"]))
    path = run_dir(set_dir, "a1") / "trials.jsonl"
    rows = [json.loads(x) for x in path.read_text(encoding="utf-8").splitlines()]
    for row in rows:
        row.pop("judge_cost_usd", None)
    path.write_text("".join(json.dumps(r, sort_keys=True) + "\n" for r in rows), encoding="utf-8")
    r = cli("metrics", "a1", "--json", "--set", set_dir)
    assert r.returncode == 0, r.stderr
    assert r.json()["overall"]["guardrails"]["judge_cost_usd"] is None


def test_metrics_gives_the_judge_cost_beside_the_agent_cost(cost_world: dict[str, Any]) -> None:
    guard = cli("metrics", "jc", "--json", "--set", cost_world["dir"]).json()["overall"][
        "guardrails"
    ]
    assert guard["judge_cost_usd"] == pytest.approx(4.0)  # 2 x (0.75 + 0.25 + 1)
    assert guard["cost_usd_total"] == pytest.approx(1.5)  # 12 trials x 0.125, unchanged
    assert ints_in(guard["judge_cost_reported"])[0] == 6
    assert ints_in(guard["judge_cost_reported"])[1:] in ([], [10])


def test_metrics_judge_cost_is_null_when_no_judge_call_reported_one(
    cost_world: dict[str, Any],
) -> None:
    guard = cli("metrics", "jq", "--json", "--set", cost_world["dir"]).json()["overall"][
        "guardrails"
    ]
    assert guard["judge_cost_usd"] is None
    assert ints_in(guard["judge_cost_reported"])[0] == 0
    assert ints_in(guard["judge_cost_reported"])[1:] in ([], [10])


def test_api_data_gives_the_judge_cost_per_eval_run(cost_world: dict[str, Any]) -> None:
    with App("--set", cost_world["dir"]) as app:
        runs = {r["run_id"]: r for r in app.get("/api/data").json()["sets"][0]["runs"]}
    assert runs["jc"]["judge_cost_usd"] == pytest.approx(4.0)
    assert runs["jc"]["cost_usd_total"] == pytest.approx(1.5)
    assert ints_in(runs["jc"]["judge_cost_reported"])[0] == 6
    assert runs["jq"]["judge_cost_usd"] is None
    assert ints_in(runs["jq"]["judge_cost_reported"])[0] == 0


@pytest.mark.parametrize("bad", ['"0.5"', "true", "[0.5]", '{"v": 1}'])
def test_judge_cost_of_the_wrong_type_is_socket_bad_shape(tmp_path: Path, bad: str) -> None:
    set_dir, work = tmp_path / "suite", tmp_path / "inputs"
    set_dir.mkdir()
    work.mkdir()
    seed_tasks(set_dir, work, make_task("tj", checks=[judge_check("jq", "Q?")]))
    agent = agent_command(
        write_agent(tmp_path, "agent-bad", "print(json.dumps({'reply': 'sorry'}))")
    )
    judge = judge_script(
        tmp_path,
        "judge-bad",
        f"print(json.dumps({{'grade': 'pass', 'cost_usd': json.loads({bad!r})}}))",
    )
    r = cli(
        "run", "--agent", agent, "--judge", judge, "--k", "1", "--label", "v1", "--run-id", "bad",
        "--set", set_dir,
    )  # fmt: skip
    assert r.returncode == 0, r.stderr
    errors = error_rows(set_dir, "bad")
    assert [e["reason"] for e in errors] == ["check_error"]
    assert "socket_bad_shape" in errors[0]["detail"]
    assert trial_rows(set_dir, "bad") == []
    assert not (run_dir(set_dir, "bad") / "judge.jsonl").exists()


def test_run_page_has_the_cost_and_wall_time_markers(tmp_path: Path) -> None:
    out = tmp_path / "page.html"
    set_dir = mk(tmp_path, "one", same_runs(["a1"]))
    assert dashboard("--set", set_dir, "--out", out).returncode == 0
    text = out.read_text(encoding="utf-8")
    assert "judge cost not reported" in text
    assert re.search(r"wall time", text, re.IGNORECASE)


# ------------------------------------------------------------ 20.7 small things


def test_workspace_title_is_in_the_data_and_the_title_element_stays(tmp_path: Path) -> None:
    set_dir = mk(tmp_path, "one", same_runs(["a1"]))
    cfg = config_file(tmp_path / "ws.json", [agent_entry("a", S=set_dir)], title="My workspace")
    with App("--config", cfg) as custom, App("--set", set_dir) as plain:
        assert custom.get("/api/data").json()["title"] == "My workspace"
        default = plain.get("/api/data").json()["title"]
        assert isinstance(default, str) and default != ""
        assert default != "My workspace"
        page = custom.get("/").text
    assert page.count('id="title-text"') == 1
    assert page.count('id="brand-mark"') == 1


# ------------------------------------------------------------ 20.9 diff: rows and only_a/only_b


def all_per_task_ids(report: dict[str, Any]) -> set[str]:
    ids: set[str] = set()
    for side in ("a", "b"):
        for block in (report[side]["overall"], *report[side]["splits"].values()):
            ids |= {row["task_id"] for row in block["per_task"]}
    return ids


def test_diff_leaves_held_out_tasks_out_of_the_per_task_rows(pairs_set: Path) -> None:
    hidden = diff_json(pairs_set, "lo", "a1")
    shown = diff_json(pairs_set, "lo", "a1", "--include-held-out")
    assert HELD not in all_per_task_ids(hidden)
    assert HELD in all_per_task_ids(shown)
    assert hidden["withheld"]["per_task"] >= 2  # rows left out, counted over both blocks
    assert shown["withheld"]["per_task"] == 0
    for side in ("a", "b"):  # the totals still use every task
        for key in ("tasks", "graded", "passed", "errors"):
            assert hidden[side]["overall"][key] == shown[side]["overall"][key]
        assert hidden[side]["splits"]["held_out"]["graded"] == 2


@pytest.fixture(scope="module")
def only_world(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """Run `oa` has only the tune task; run `ob` also has two held-out tasks."""
    base = tmp_path_factory.mktemp("only16")
    root, set_dir, work = new_set(base, "OW")
    seed_tasks(
        set_dir,
        work,
        make_task("pa"),
        make_task("zzheldx", split="held_out"),
        make_task("zzheldy", split="held_out"),
    )
    planned_run(root, set_dir, "oa", {"pa": ["pass"]}, k=1, extra=("--split", "tune"))
    planned_run(root, set_dir, "ob", {t: ["pass"] for t in ("pa", "zzheldx", "zzheldy")}, k=1)
    stamp(set_dir, "oa", 8)
    stamp(set_dir, "ob", 9)
    return set_dir


def test_diff_leaves_held_out_ids_out_of_only_a_and_only_b(only_world: Path) -> None:
    hidden = diff_json(only_world, "oa", "ob")
    assert hidden["only_a"] == [] and hidden["only_b"] == []
    assert "zzheld" not in json.dumps(hidden)
    assert hidden["withheld"]["only_b"] == 2
    assert hidden["withheld"]["only_a"] == 0
    shown = diff_json(only_world, "oa", "ob", "--include-held-out")
    assert shown["only_b"] == ["zzheldx", "zzheldy"]
    assert shown["withheld"]["only_b"] == 0


def test_diff_text_leaves_held_out_ids_out_of_the_only_lists(only_world: Path) -> None:
    assert "zzheld" not in diff_text(only_world, "oa", "ob")
    assert "zzheldx" in diff_text(only_world, "oa", "ob", "--include-held-out")


# ------------------------------------------------------------ 20.9 scrub field names

FIELD_AGENT = (
    "if os.path.exists({flag!r}) and req['trial_id'].endswith('/1'):\n"
    "    sys.exit(3)\n"
    "print(json.dumps({{'reply': 'ok', 'end_state': {{'token': 'zztok', 'ssn': 'zzssn'}}}}))"
)


def start_field_run(tmp_path: Path, *extra: str) -> tuple[Path, str]:
    """Run `rf` (k=2, trial 1 crashes the first time), then let the agent work again."""
    set_dir, work = tmp_path / "suite", tmp_path / "inputs"
    set_dir.mkdir()
    work.mkdir()
    seed_tasks(set_dir, work, make_task("tr"))
    flag = tmp_path / "fail.flag"
    flag.write_text("x")
    agent = agent_command(write_agent(tmp_path, "agent-field", FIELD_AGENT.format(flag=str(flag))))
    r = cli(
        "run", "--agent", agent, "--k", "2", "--label", "v1", "--run-id", "rf",
        "--set", set_dir, *extra,
    )  # fmt: skip
    assert r.returncode == 0, r.stderr
    flag.unlink()
    return set_dir, agent


def test_manifest_records_scrub_fields_sorted_and_empty_when_none(tmp_path: Path) -> None:
    w = ScrubWorld(tmp_path)
    w.run("none")
    w.run("some", "--scrub-field", "token", "--scrub-field", "ssn", "--scrub-field", "token")
    assert read_manifest(w.set_dir, "none")["scrub_fields"] == []
    assert read_manifest(w.set_dir, "some")["scrub_fields"] == ["ssn", "token"]


def test_resume_applies_the_recorded_field_names(tmp_path: Path) -> None:
    set_dir, agent = start_field_run(tmp_path, "--scrub-field", "token")
    r = resume(set_dir, agent, "rf")
    assert r.returncode == 0, r.stderr
    assert transcript(set_dir, "rf", "tr", 1)["end_state"] == {
        "token": "[scrubbed]",
        "ssn": "zzssn",
    }
    assert read_manifest(set_dir, "rf")["scrub_fields"] == ["token"]


def test_resume_accepts_the_same_field_set_in_any_order(tmp_path: Path) -> None:
    set_dir, agent = start_field_run(tmp_path, "--scrub-field", "token", "--scrub-field", "ssn")
    r = resume(set_dir, agent, "rf", "--scrub-field", "ssn", "--scrub-field", "token")
    assert r.returncode == 0, r.stderr


@pytest.mark.parametrize(
    ("first", "second"),
    [
        (["token"], ["ssn"]),
        (["token"], ["token", "ssn"]),
        (["token", "ssn"], ["token"]),
        ([], ["token"]),
    ],
)
def test_resume_refuses_a_different_field_set(
    tmp_path: Path, first: list[str], second: list[str]
) -> None:
    set_dir, agent = start_field_run(tmp_path, *[x for f in first for x in ("--scrub-field", f)])
    before = snapshot(set_dir)
    r = resume(set_dir, agent, "rf", *[x for f in second for x in ("--scrub-field", f)])
    assert r.returncode == 2
    assert "unrecognized arguments" not in r.stderr
    assert "scrub" in r.stderr.lower()
    assert snapshot(set_dir) == before


def test_rejudge_copies_the_scrub_field_list(tmp_path: Path) -> None:
    w = ScrubWorld(tmp_path)
    w.run("src", "--scrub-field", "token", "--scrub-field", "ssn")
    r = rejudge(w, "src", "cp")
    assert r.returncode == 0, r.stderr
    assert read_manifest(w.set_dir, "cp")["scrub_fields"] == ["ssn", "token"]


def test_manifest_without_scrub_fields_reads_as_an_empty_list(tmp_path: Path) -> None:
    w = ScrubWorld(tmp_path)
    w.run("old")
    manifest = read_manifest(w.set_dir, "old")
    manifest.pop("scrub_fields")
    write_manifest(w.set_dir, "old", manifest)
    r = rejudge(w, "old", "cp")
    assert r.returncode == 0, r.stderr
    assert read_manifest(w.set_dir, "cp")["scrub_fields"] == []
    assert cli("metrics", "old", "--set", w.set_dir).returncode == 0


@pytest.mark.parametrize("args", [["--no-scrub", "--scrub-field", "token"], ["--scrub-field", ""]])
def test_scrub_field_with_no_scrub_or_empty_is_refused(tmp_path: Path, args: list[str]) -> None:
    w = ScrubWorld(tmp_path)
    before = snapshot(w.set_dir)
    r = cli(
        "run", "--agent", w.agent, "--k", "1", "--label", "v1", "--run-id", "bad",
        "--set", w.set_dir, *args,
    )  # fmt: skip
    assert r.returncode == 2
    assert "unrecognized arguments" not in r.stderr
    assert snapshot(w.set_dir) == before


# ------------------------------------------------------------ 20.9 manifest without `scrubbed`


@pytest.mark.parametrize("flags", [[], ["--no-scrub"]])
def test_manifest_without_scrubbed_resumes_with_or_without_no_scrub(
    tmp_path: Path, flags: list[str]
) -> None:
    set_dir, agent = start_half_run(tmp_path, "ro", "--no-scrub")
    drop_scrubbed_key(set_dir, "ro")
    r = resume(set_dir, agent, "ro", *flags)
    assert r.returncode == 0, r.stderr
    assert EMAIL in transcript_text(set_dir, "ro", "tr", 1)  # resumed as not scrubbed
