"""Shared black-box helpers: tests drive the tool only through its command line."""

from __future__ import annotations

import copy
import json
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import pytest

SCHEMA = "triana-evals/1"


def without_data_uris(text: str) -> str:
    """The page with its `data:` URI payloads (embedded fonts and icon, SPEC 19) cut out, so a
    short canary or id searched for in the whole file cannot match inside base64 by chance."""
    return re.sub(r"data:[^\"')\s]+", "", text)


@dataclass
class CliResult:
    returncode: int
    stdout: str
    stderr: str

    def json(self) -> Any:
        return json.loads(self.stdout)


def cli(*args: str | Path, cwd: str | Path | None = None) -> CliResult:
    """Run `python -m triana_evals ...` and capture the result."""
    proc = subprocess.run(
        [sys.executable, "-m", "triana_evals", *[str(a) for a in args]],
        capture_output=True,
        text=True,
        cwd=str(cwd) if cwd is not None else None,
        timeout=60,
        check=False,
    )
    return CliResult(proc.returncode, proc.stdout, proc.stderr)


def write_json(path: str | Path, obj: Any) -> Path:
    """Write JSON the way the product does: sorted keys, UTF-8, trailing newline."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(obj, sort_keys=True, indent=2) + "\n", encoding="utf-8")
    return p


def make_task(task_id: str, **overrides: Any) -> dict[str, Any]:
    """A valid replay task. Keyword overrides replace top-level fields.

    `split` and `status` are left out on purpose so defaults can be observed.
    """
    task: dict[str, Any] = {
        "schema": SCHEMA,
        "id": task_id,
        "kind": "replay",
        "conversation": [
            {"role": "user", "text": "Hello, I need help.", "tool_calls": []},
            {"role": "assistant", "text": "Sure, what is wrong?", "tool_calls": []},
            {"role": "user", "text": "My order is late.", "tool_calls": []},
        ],
        "checks": [
            {"id": "c1", "kind": "contains", "scope": "reply", "value": "sorry"},
        ],
        "tags": ["orders"],
    }
    task.update(copy.deepcopy(overrides))
    return task


def make_check(check_id: str, kind: str, **args: Any) -> dict[str, Any]:
    return {"id": check_id, "kind": kind, "scope": "reply", **args}


def snapshot(set_dir: str | Path) -> dict[str, bytes]:
    """Every file under the set directory, by relative path, for 'nothing written' checks."""
    root = Path(set_dir)
    if not root.exists():
        return {}
    return {
        str(p.relative_to(root)): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()
    }


def changelog(set_dir: str | Path) -> list[dict[str, Any]]:
    path = Path(set_dir) / "CHANGELOG.jsonl"
    if not path.exists():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


@pytest.fixture
def set_dir(tmp_path: Path) -> Path:
    d = tmp_path / "evalset"
    d.mkdir()
    return d


@pytest.fixture
def work(tmp_path: Path) -> Path:
    """Scratch directory for input task files (outside the set)."""
    d = tmp_path / "inputs"
    d.mkdir()
    return d


def add_task(set_dir: Path, work: Path, task: dict[str, Any], reason: str = "seed") -> CliResult:
    f = write_json(work / f"{task['id']}.in.json", task)
    return cli("tasks", "add", f, "--reason", reason, "--set", set_dir)


def write_agent(tmp_path: Path, name: str, body: str) -> Path:
    """Write a stub socket script.

    The stub has already read the request JSON from stdin into `req` when `body` runs.
    `body` must print the response itself. `json`, `sys`, `os`, `time` and `hashlib` are imported.
    """
    path = Path(tmp_path) / f"{name}.py"
    header = "import hashlib, json, os, sys, time\nreq = json.load(sys.stdin)\n"
    path.write_text(header + body + "\n", encoding="utf-8")
    return path


def agent_command(script: str | Path) -> str:
    """The shell command string that runs a stub script."""
    import shlex

    return f"{shlex.quote(sys.executable)} {shlex.quote(str(script))}"


def planned_agent(tmp_path: Path, name: str, plan: dict[str, Any]) -> Path:
    """A stub agent whose outcome per trial is fixed by `plan`.

    `plan` maps `"<task_id>/<trial>"` to `"pass"`, `"fail"` or `"error"`, or to a dict
    `{"result": ..., "cost_usd": ..., "latency_ms": ...}` when the stub should report guardrails.
    Missing keys mean `"pass"`. The matching tasks use a single `contains "sorry"` check:
    a pass replies `sorry`, a fail replies `nothing`, an error exits non-zero.
    """
    plan_path = Path(tmp_path) / f"{name}.plan.json"
    plan_path.write_text(json.dumps(plan), encoding="utf-8")
    body = (
        f"plan = json.load(open({str(plan_path)!r}))\n"
        "tid, trial = req['trial_id'].split('/')[-2:]\n"
        "entry = plan.get(tid + '/' + trial, 'pass')\n"
        "if isinstance(entry, str):\n"
        "    entry = {'result': entry}\n"
        "if entry['result'] == 'error':\n"
        "    sys.stderr.write('planned error')\n"
        "    sys.exit(3)\n"
        "resp = {'reply': 'sorry' if entry['result'] == 'pass' else 'nothing'}\n"
        "for key in ('cost_usd', 'latency_ms'):\n"
        "    if key in entry:\n"
        "        resp[key] = entry[key]\n"
        "print(json.dumps(resp))"
    )
    return write_agent(tmp_path, name, body)


def write_jsonl(path: str | Path, rows: list[Any]) -> Path:
    """Write one JSON value per line. Rows that are already strings are written as given."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    lines = [r if isinstance(r, str) else json.dumps(r) for r in rows]
    p.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return p


def make_message(
    role: str, text: str, tool_calls: list[dict[str, Any]] | None = None
) -> dict[str, Any]:
    return {"role": role, "text": text, "tool_calls": tool_calls or []}


def make_trace(trace_id: str, messages: list[dict[str, Any]], **overrides: Any) -> dict[str, Any]:
    """A valid trace dict, as the product stores it."""
    trace: dict[str, Any] = {
        "schema": SCHEMA,
        "id": trace_id,
        "messages": messages,
        "source": "test",
        "scrubbed": True,
    }
    trace.update(copy.deepcopy(overrides))
    return trace


def files_under(root: str | Path) -> list[str]:
    """Relative paths of every file under `root` (empty when it does not exist)."""
    r = Path(root)
    if not r.exists():
        return []
    return sorted(str(p.relative_to(r)) for p in r.rglob("*") if p.is_file())


# ------------------------------------------------------------ step 5 helpers


def read_jsonl(path: str | Path) -> list[dict[str, Any]]:
    """Rows of a .jsonl file (empty list when the file does not exist)."""
    p = Path(path)
    if not p.exists():
        return []
    return [json.loads(x) for x in p.read_text(encoding="utf-8").splitlines() if x]


def trial_rows(set_dir: str | Path, run_id: str) -> list[dict[str, Any]]:
    return read_jsonl(Path(set_dir) / "runs" / run_id / "trials.jsonl")


def error_rows(set_dir: str | Path, run_id: str) -> list[dict[str, Any]]:
    return read_jsonl(Path(set_dir) / "runs" / run_id / "errors.jsonl")


def seed_tasks(set_dir: Path, work: Path, *tasks: dict[str, Any]) -> None:
    for t in tasks:
        r = add_task(set_dir, work, t)
        assert r.returncode == 0, r.stderr


def stored_tasks(set_dir: str | Path) -> dict[str, dict[str, Any]]:
    """Every stored task file, by id (read straight from `tasks/`)."""
    root = Path(set_dir) / "tasks"
    return {p.stem: json.loads(p.read_text(encoding="utf-8")) for p in sorted(root.glob("*.json"))}


def independent_set_version(set_dir: str | Path) -> str:
    """Set version recomputed from the stored files, following SPEC section 4."""
    import hashlib

    active = [t for t in stored_tasks(set_dir).values() if t["status"] == "active"]
    active.sort(key=lambda t: t["id"])
    text = "\n".join(json.dumps(t, sort_keys=True, separators=(",", ":")) for t in active)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def scripted_agent(
    tmp_path: Path, name: str, replies: dict[str, str], default: str = "sorry"
) -> Path:
    """A stub agent whose reply text is fixed per `"<task_id>/<trial>"`."""
    body = (
        f"replies = {replies!r}\n"
        "tid, trial = req['trial_id'].split('/')[-2:]\n"
        f"print(json.dumps({{'reply': replies.get(tid + '/' + trial, {default!r})}}))"
    )
    return write_agent(tmp_path, name, body)


def planned_run(
    tmp_path: Path,
    set_dir: Path,
    run_id: str,
    outcomes: dict[str, list[str]],
    *,
    k: int | None = None,
    label: str = "v1",
    extra: tuple[str, ...] = (),
) -> CliResult:
    """Run the stub agent so each task's trials follow `outcomes` ("pass"/"fail"/"error")."""
    k = k if k is not None else max(len(v) for v in outcomes.values())
    plan = {f"{tid}/{i}": o for tid, os_ in outcomes.items() for i, o in enumerate(os_)}
    agent = planned_agent(tmp_path, f"agent-{run_id}", plan)
    r = cli(
        "run", "--agent", agent_command(agent), "--k", str(k), "--label", label,
        "--run-id", run_id, "--set", set_dir, *extra,
    )  # fmt: skip
    assert r.returncode == 0, r.stderr
    assert (Path(set_dir) / "runs" / run_id / "manifest.json").exists()
    return r
