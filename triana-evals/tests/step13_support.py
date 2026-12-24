"""Helpers shared by the step 13 tests (SPEC section 17). Not a test module.

`build_drill` makes one suite whose runs hold every kind of trial the drill-down has to show, with
stub sockets only. Sentinel words (`zz...`) mark text that must never appear in `/api/data`.
"""

from __future__ import annotations

import http.client
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any
from urllib.parse import urlencode

from conftest import (
    agent_command,
    cli,
    make_check,
    make_task,
    read_jsonl,
    seed_tasks,
    write_agent,
)
from step7_support import expected_stored_lock, judge_script, write_lock
from step10_support import stamp
from step12_support import Reply

SUITE = "Drill suite"
OTHER = "Other suite"
HELD_NAMES = ("zzheld13", "zzheld14", "zzheldtag", "zzheldcheck")
# Text that lives in task files, transcripts and judge replies; the data object must hold none.
SENTINELS = ("zzopening", "zzctxvalue", "zzreason", "zzraw", "zzagentreply", "zzargs", "zznote")

JQ = "Is it GOOD?"
LOCKED = "A"  # the judge of run `jr`, which has a lock
JUDGE_BODY = (
    "tag = {tag!r}\n"
    "text = req['text']\n"
    "if 'BROKEN' in text and tag == 'A':\n"
    "    sys.stderr.write('zzjudgecrash')\n"
    "    sys.exit(3)\n"
    "grade = 'pass' if 'GOOD' in text else 'fail'\n"
    "resp = {{'grade': grade, 'reason': 'zzreason-' + tag + '-' + grade}}\n"
    "if 'NORAW' not in text:\n"
    "    resp['raw'] = 'zzraw' + tag + ':' + grade + ':' + req['question']\n"
    "print(json.dumps(resp))"
)

# The agent's replies per (task, trial). `te/0` and `zzheld14/0` make the agent exit non-zero.
REPLIES = {
    ("ta", 0): "sorry zzagentreply ok",
    ("ta", 1): "nope zzbanned zzagentreply",
    ("tj", 0): "sorry GOOD zzagentreply",
    ("tj", 1): "sorry bad zzagentreply",
    ("tn", 0): "sorry NORAW GOOD zzagentreply",
    ("tn", 1): "sorry NORAW zzagentreply",
    ("tb", 0): "BROKEN sorry zzagentreply",
    ("tb", 1): "sorry GOOD zzagentreply",
    ("te", 1): "sorry zzagentreply",
    ("tx", 0): "sorry zzagentreply",
    ("tx", 1): "sorry zzagentreply",
    ("ted", 0): "sorry zzagentreply",
    ("ted", 1): "nope zzx zzagentreply",
    ("tgone", 0): "sorry zzagentreply",
    ("tgone", 1): "sorry zzagentreply",
    ("tret", 0): "sorry zzagentreply",
    ("tret", 1): "sorry zzagentreply",
    ("zzheld13", 0): "sorry zzagentreply",
    ("zzheld13", 1): "nope zzagentreply",
    ("zzheld14", 1): "nope zzagentreply",
}
CRASHES = [("te", 0), ("zzheld14", 0)]
AGENT_BODY = (
    f"replies = { ({f'{t}|{n}': v for (t, n), v in REPLIES.items()})!r}\n"
    "tid, trial = req['trial_id'].split('/')[-2:]\n"
    f"if (tid, int(trial)) in {CRASHES!r}:\n"
    "    sys.stderr.write('zzagentcrash')\n"
    "    sys.exit(3)\n"
    "n = int(trial)\n"
    "resp = {'reply': replies[tid + '|' + trial], 'cost_usd': [0.25, 0.5][n],\n"
    "        'latency_ms': [100, 150][n]}\n"
    "if tid == 'tx':\n"
    "    resp['end_state'] = {'done': n == 0}\n"
    "    if n == 0:\n"
    "        resp['tool_calls'] = [{'name': 'lookup', 'arguments': {'q': 'zzargs'},\n"
    "                               'result': {'ok': True}}]\n"
    "print(json.dumps(resp))"
)


def conversation(task_id: str) -> list[dict[str, Any]]:
    return [{"role": "user", "text": f"zzopening {task_id}", "tool_calls": []}]


def drill_tasks() -> list[dict[str, Any]]:
    c1 = make_check("c1", "contains", value="sorry")
    jq = make_check("jq", "judge", question=JQ)

    def task(task_id: str, checks: list[dict[str, Any]], **extra: Any) -> dict[str, Any]:
        return make_task(task_id, conversation=conversation(task_id), checks=checks, **extra)

    return [
        task(
            "ta",
            [c1, make_check("c2", "not_contains", value="zzbanned")],
            tags=["billing", "vip"],
            context={"zzctx": "zzctxvalue"},
        ),
        task("tj", [c1, jq]),
        task("tn", [jq]),
        task("tb", [c1, jq]),
        task("te", [c1]),
        task(
            "tx",
            [
                make_check("tc", "tool_called", name="lookup"),
                make_check("st", "state", expect={"done": True}),
            ],
        ),
        task("ted", [c1, make_check("cx", "not_contains", value="zzx")]),
        task("tgone", [c1]),
        task("tret", [c1], tags=["old"]),
        task(
            "zzheld13",
            [make_check("zzheldcheck", "contains", value="sorry")],
            split="held_out",
            tags=["zzheldtag"],
        ),
        task("zzheld14", [c1], split="held_out", tags=["zzheldtag"]),
    ]


@dataclass
class Drill:
    base: Path
    set_dir: Path
    other_dir: Path
    agent: str
    judge_a: str
    judge_b: str
    dead: str
    lock: Path
    jr_before_rejudge: dict[str, bytes] = field(default_factory=dict)

    def set_args(self) -> list[str]:
        return [
            "--set",
            f"zzagent/{SUITE}={self.set_dir}",
            "--set",
            f"zzagent/{OTHER}={self.other_dir}",
        ]

    def run_dir(self, run_id: str) -> Path:
        return self.set_dir / "runs" / run_id

    def manifest(self, run_id: str) -> dict[str, Any]:
        loaded: dict[str, Any] = json.loads(
            (self.run_dir(run_id) / "manifest.json").read_text(encoding="utf-8")
        )
        return loaded

    def rows(self, run_id: str, name: str) -> list[dict[str, Any]]:
        return read_jsonl(self.run_dir(run_id) / name)

    def stored_lock(self) -> dict[str, Any]:
        return expected_stored_lock(self.lock)


def run_ok(*args: str | Path) -> None:
    r = cli(*args)
    assert r.returncode == 0, r.stderr


def snapshot_dir(path: Path) -> dict[str, bytes]:
    return {
        str(p.relative_to(path)): p.read_bytes() for p in sorted(path.rglob("*")) if p.is_file()
    }


def build_drill(base: Path) -> Drill:
    set_dir = base / "suite"
    other = base / "other"
    work = base / "inputs"
    for d in (set_dir, other, work):
        d.mkdir(parents=True)
    seed_tasks(set_dir, work, *drill_tasks())
    agent = agent_command(write_agent(base, "agent", AGENT_BODY))
    judge_a = judge_script(base, "judge-a", JUDGE_BODY.format(tag="A"))
    judge_b = judge_script(base, "judge-b", JUDGE_BODY.format(tag="B"))
    dead = judge_script(base, "judge-dead", "sys.stderr.write('zzdead')\nsys.exit(3)")
    lock = write_lock(base / "lock")
    drill = Drill(base, set_dir, other, agent, judge_a, judge_b, dead, lock)

    def run(run_id: str, label: str, *extra: str | Path) -> None:
        run_ok(
            "run", "--agent", agent, "--k", "2", "--label", label, "--run-id", run_id,
            "--set", set_dir, *extra,
        )  # fmt: skip

    run("base", "v0")
    run("jr", "v1", "--judge", judge_a, "--judge-lock", lock, "--note", "zznote first run")
    drill.jr_before_rejudge = snapshot_dir(drill.run_dir("jr"))
    run_ok("rejudge", "jr", "--run-id", "rj", "--judge", judge_b, "--set", set_dir)
    run("gap", "v2", "--judge", judge_a)
    # `gap` is still running and lost the rows of one trial: neither a trial row nor an error row.
    gap = drill.run_dir("gap")
    kept = [r for r in read_jsonl(gap / "trials.jsonl") if (r["task_id"], r["trial"]) != ("ta", 1)]
    (gap / "trials.jsonl").write_text(
        "".join(json.dumps(r, sort_keys=True) + "\n" for r in kept), encoding="utf-8"
    )
    (gap / "transcripts" / "ta__1.json").unlink()
    for hour, (run_id, status) in enumerate(
        [("base", "complete"), ("jr", "complete"), ("rj", "complete"), ("gap", "running")], start=8
    ):
        stamp(set_dir, run_id, hour, status=status)

    # A second suite: judge calls that all fail (no judge.jsonl) and one with a bad `raw`.
    seed_tasks(
        other,
        work,
        make_task(
            "o1", conversation=conversation("o1"), checks=[make_check("jq", "judge", question=JQ)]
        ),
    )
    agent_o = agent_command(
        write_agent(base, "agent-o", "print(json.dumps({'reply': 'sorry GOOD'}))")
    )
    bad_raw = judge_script(
        base, "judge-badraw", "print(json.dumps({'grade': 'pass', 'reason': 'r', 'raw': 5}))"
    )
    for run_id, judge in (("odead", dead), ("obad", bad_raw), ("ook", judge_a)):
        run_ok(
            "run", "--agent", agent_o, "--judge", judge, "--k", "1", "--label", "o",
            "--run-id", run_id, "--set", other,
        )  # fmt: skip

    # Changes made after the runs: a task file is removed, one is retired, one loses a check,
    # and one is added that no run holds.
    (set_dir / "tasks" / "tgone.json").unlink()
    run_ok("tasks", "retire", "tret", "--reason", "old", "--set", set_dir)
    edited = set_dir / "tasks" / "ted.json"
    body = json.loads(edited.read_text(encoding="utf-8"))
    body["checks"] = [c for c in body["checks"] if c["id"] != "cx"]
    edited.write_text(json.dumps(body, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    fresh = work / "tnew.json"
    fresh.write_text(
        json.dumps(make_task("tnew", conversation=conversation("tnew")), sort_keys=True),
        encoding="utf-8",
    )
    run_ok("tasks", "add", fresh, "--reason", "new", "--set", set_dir)
    return drill


# ------------------------------------------------------------ requests


def query(**params: Any) -> str:
    return "?" + urlencode(params)


def run_path(run: str, suite: str = SUITE) -> str:
    return "/api/run" + query(suite=suite, run=run)


def trial_path(run: str, task: str, trial: Any, suite: str = SUITE) -> str:
    return "/api/trial" + query(suite=suite, run=run, task=task, trial=trial)


def raw_request(port: int, method: str, path: str, host: str | None) -> Reply:
    """A request with a chosen Host header (None leaves the header out)."""
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=20)
    try:
        conn.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
        if host is not None:
            conn.putheader("Host", host)
        if method not in ("GET", "HEAD"):
            conn.putheader("Content-Length", "0")
        conn.endheaders()
        resp = conn.getresponse()
        return Reply(resp.status, resp.headers, resp.read())
    finally:
        conn.close()
