"""Helpers shared by the step 7 tests (SPEC section 11). Not a test module."""

from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
from typing import Any

from conftest import SCHEMA, CliResult, agent_command, cli, scripted_agent, write_agent

DROP = "__drop-this-field__"  # marks a lock field to leave out

DEFAULT_PROMPT = "You are a strict grader. Version one.\n"

JUDGE_GOOD_BODY = (
    "print(json.dumps({'grade': 'pass' if 'GOOD' in req['text'] else 'fail', 'reason': 'r'}))"
)
JUDGE_PASS_BODY = "print(json.dumps({'grade': 'pass', 'reason': 'r'}))"
JUDGE_FAIL_BODY = "sys.stderr.write('judge down')\nsys.exit(3)"


def judge_script(tmp_path: Path, name: str, body: str = JUDGE_PASS_BODY) -> str:
    """A judge stub; the returned shell command is the judge's identity input."""
    return agent_command(write_agent(tmp_path, name, body))


def write_lock(
    directory: Path,
    *,
    prompt_text: str | None = DEFAULT_PROMPT,
    raw: str | None = None,
    **overrides: Any,
) -> Path:
    """Write `directory/lock.json` (and its prompt file) and return the lock path.

    `prompt_text=None` leaves the prompt file unwritten. Overrides replace lock fields;
    `DROP` removes a field. `raw` writes that text as the lock file instead.
    """
    directory.mkdir(parents=True, exist_ok=True)
    lock: dict[str, Any] = {
        "schema": SCHEMA,
        "provider": "acme",
        "model": "judge-m",
        "model_version": "2026-01-01",
        "prompt_file": "prompts/judge.txt",
        "settings": {"temperature": 0, "top_p": 1},
        "upgrade_policy": "manual",
    }
    lock.update(copy.deepcopy(overrides))
    lock = {k: v for k, v in lock.items() if v != DROP}
    if prompt_text is not None:
        prompt = directory / "prompts" / "judge.txt"
        prompt.parent.mkdir(parents=True, exist_ok=True)
        prompt.write_bytes(prompt_text.encode("utf-8"))
    path = directory / "lock.json"
    path.write_text(raw if raw is not None else json.dumps(lock, indent=2) + "\n", encoding="utf-8")
    return path


def expected_stored_lock(lock_path: Path) -> dict[str, Any]:
    """The stored lock SPEC section 11 describes, computed from the files on disk."""
    lock = json.loads(lock_path.read_text(encoding="utf-8"))
    prompt = lock_path.parent / lock["prompt_file"]
    return {
        "provider": lock["provider"],
        "model": lock["model"],
        "model_version": lock["model_version"],
        "prompt_sha256": hashlib.sha256(prompt.read_bytes()).hexdigest(),
        "settings": lock["settings"],
        "upgrade_policy": lock.get("upgrade_policy"),
    }


def canonical(obj: Any) -> str:
    """Canonical JSON as `formats.compact_json` does: sorted keys, no whitespace.

    Fixtures here are ASCII only, so the `ensure_ascii` choice does not matter.
    """
    return json.dumps(obj, sort_keys=True, separators=(",", ":"))


def sha12(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def expected_identity(command: str, stored_lock: dict[str, Any] | None) -> str:
    if stored_lock is None:
        return sha12(command)
    return sha12(command + "\n" + canonical(stored_lock))


def read_manifest(set_dir: Path, run_id: str) -> dict[str, Any]:
    path = set_dir / "runs" / run_id / "manifest.json"
    data: dict[str, Any] = json.loads(path.read_text(encoding="utf-8"))
    return data


def write_manifest(set_dir: Path, run_id: str, manifest: dict[str, Any]) -> None:
    path = set_dir / "runs" / run_id / "manifest.json"
    path.write_text(json.dumps(manifest, sort_keys=True, indent=2) + "\n", encoding="utf-8")


def simple_run(
    tmp_path: Path,
    set_dir: Path,
    run_id: str,
    *,
    judge: str | None = None,
    lock: Path | None = None,
    k: int = 1,
    extra: tuple[str, ...] = (),
) -> CliResult:
    """Run the always-`sorry` stub agent; optionally with a judge command and lock file."""
    agent = scripted_agent(tmp_path, "agent-simple", {})
    args: list[str | Path] = [
        "run", "--agent", agent_command(agent), "--k", str(k), "--label", "v1",
        "--run-id", run_id, "--set", set_dir,
    ]  # fmt: skip
    if judge is not None:
        args += ["--judge", judge]
    if lock is not None:
        args += ["--judge-lock", lock]
    return cli(*args, *extra)
