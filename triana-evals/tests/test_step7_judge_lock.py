"""Step 7 acceptance tests: the judge lock (SPEC section 11, "Judge lock")."""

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
    make_message,
    make_task,
    make_trace,
    seed_tasks,
    snapshot,
    write_agent,
    write_json,
)
from step7_support import (
    DROP,
    expected_identity,
    expected_stored_lock,
    judge_script,
    read_manifest,
    sha12,
    simple_run,
    write_lock,
    write_manifest,
)

STORED_KEYS = {"provider", "model", "model_version", "prompt_sha256", "settings", "upgrade_policy"}


@pytest.fixture
def seeded(set_dir: Path, work: Path) -> Path:
    seed_tasks(set_dir, work, make_task("t1"))
    return set_dir


# ------------------------------------------------------------ lock file validation


BAD_LOCKS: list[tuple[str, dict[str, Any]]] = [
    ("malformed-json", {"raw": "{not json"}),
    ("not-an-object", {"raw": "[1, 2]"}),
    ("wrong-schema", {"schema": "triana-evals/2"}),
    ("missing-schema", {"schema": DROP}),
    ("unknown-field", {"extra": "nope"}),
    ("empty-provider", {"provider": ""}),
    ("empty-model", {"model": ""}),
    ("empty-model-version", {"model_version": ""}),
    ("empty-prompt-file", {"prompt_file": ""}),
    ("missing-provider", {"provider": DROP}),
    ("missing-model", {"model": DROP}),
    ("missing-model-version", {"model_version": DROP}),
    ("missing-prompt-file", {"prompt_file": DROP}),
    ("settings-not-object", {"settings": "temperature=0"}),
    ("upgrade-policy-not-string", {"upgrade_policy": 5}),
    ("prompt-file-not-on-disk", {"prompt_text": None}),
]


@pytest.mark.parametrize(("name", "kwargs"), BAD_LOCKS, ids=[n for n, _ in BAD_LOCKS])
def test_bad_lock_file_exits_2_on_run(
    tmp_path: Path, seeded: Path, name: str, kwargs: dict[str, Any]
) -> None:
    lock = write_lock(tmp_path / "lk", **kwargs)
    r = simple_run(tmp_path, seeded, "r1", judge=judge_script(tmp_path, "j"), lock=lock)
    assert r.returncode == 2, name
    assert "Traceback" not in r.stderr
    assert r.stderr.strip() != ""
    assert not (seeded / "runs" / "r1" / "trials.jsonl").exists()


def test_missing_lock_file_exits_2_on_run(tmp_path: Path, seeded: Path) -> None:
    r = simple_run(
        tmp_path, seeded, "r1", judge=judge_script(tmp_path, "j"), lock=tmp_path / "no-lock.json"
    )
    assert r.returncode == 2
    assert "Traceback" not in r.stderr


def test_judge_lock_without_judge_exits_2_on_run(tmp_path: Path, seeded: Path) -> None:
    lock = write_lock(tmp_path / "lk")
    r = simple_run(tmp_path, seeded, "r1", lock=lock)
    assert r.returncode == 2
    assert not (seeded / "runs" / "r1" / "trials.jsonl").exists()


def grade_traces(tmp_path: Path, *extra: str | Path) -> Any:
    traces = tmp_path / "traces"
    write_json(
        traces / "tr1.json",
        make_trace("tr1", [make_message("user", "hi"), make_message("assistant", "sorry")]),
    )
    checks = write_json(
        tmp_path / "checks.json",
        [{"id": "c", "kind": "contains", "scope": "conversation", "value": "sorry"}],
    )
    return cli("grade-traces", "--traces", traces, "--checks", checks, *extra)


def test_judge_lock_without_judge_exits_2_on_grade_traces(tmp_path: Path) -> None:
    r = grade_traces(tmp_path, "--judge-lock", write_lock(tmp_path / "lk"))
    assert r.returncode == 2


def test_bad_lock_file_exits_2_on_grade_traces(tmp_path: Path) -> None:
    lock = write_lock(tmp_path / "lk", provider="")
    r = grade_traces(tmp_path, "--judge", judge_script(tmp_path, "j"), "--judge-lock", lock)
    assert r.returncode == 2


def test_prompt_file_is_resolved_next_to_the_lock_file(tmp_path: Path, seeded: Path) -> None:
    # The lock lives in a directory that is not the working directory and not the set.
    lock = write_lock(tmp_path / "far" / "away", prompt_text="elsewhere prompt\n")
    r = simple_run(tmp_path, seeded, "r1", judge=judge_script(tmp_path, "j"), lock=lock)
    assert r.returncode == 0, r.stderr
    stored = read_manifest(seeded, "r1")["sockets"]["judge"]["lock"]
    assert stored == expected_stored_lock(lock)


# ------------------------------------------------------------ stored lock in the manifest


def test_stored_lock_has_exactly_the_documented_keys(tmp_path: Path, seeded: Path) -> None:
    lock = write_lock(tmp_path / "lk")
    r = simple_run(tmp_path, seeded, "r1", judge=judge_script(tmp_path, "j"), lock=lock)
    assert r.returncode == 0, r.stderr
    manifest = read_manifest(seeded, "r1")
    judge = manifest["sockets"]["judge"]
    assert set(judge) == {"command", "identity", "lock"}
    stored = judge["lock"]
    assert set(stored) == STORED_KEYS
    assert stored == expected_stored_lock(lock)
    assert re.fullmatch(r"[0-9a-f]{64}", stored["prompt_sha256"])
    assert stored["settings"] == {"temperature": 0, "top_p": 1}
    assert stored["upgrade_policy"] == "manual"


def test_stored_lock_does_not_keep_the_prompt_path(tmp_path: Path, seeded: Path) -> None:
    lock = write_lock(tmp_path / "lk")
    assert (
        simple_run(tmp_path, seeded, "r1", judge=judge_script(tmp_path, "j"), lock=lock).returncode
        == 0
    )
    text = (seeded / "runs" / "r1" / "manifest.json").read_text(encoding="utf-8")
    assert "prompt_file" not in text
    assert "prompts/judge.txt" not in text


def test_upgrade_policy_is_null_when_absent(tmp_path: Path, seeded: Path) -> None:
    lock = write_lock(tmp_path / "lk", upgrade_policy=DROP)
    r = simple_run(tmp_path, seeded, "r1", judge=judge_script(tmp_path, "j"), lock=lock)
    assert r.returncode == 0, r.stderr
    stored = read_manifest(seeded, "r1")["sockets"]["judge"]["lock"]
    assert set(stored) == STORED_KEYS
    assert stored["upgrade_policy"] is None


def test_upgrade_policy_may_be_null_and_settings_empty(tmp_path: Path, seeded: Path) -> None:
    lock = write_lock(tmp_path / "lk", upgrade_policy=None, settings={})
    r = simple_run(tmp_path, seeded, "r1", judge=judge_script(tmp_path, "j"), lock=lock)
    assert r.returncode == 0, r.stderr
    stored = read_manifest(seeded, "r1")["sockets"]["judge"]["lock"]
    assert stored["upgrade_policy"] is None
    assert stored["settings"] == {}


def test_agent_reference_has_null_lock(tmp_path: Path, seeded: Path) -> None:
    lock = write_lock(tmp_path / "lk")
    r = simple_run(tmp_path, seeded, "r1", judge=judge_script(tmp_path, "j"), lock=lock)
    assert r.returncode == 0, r.stderr
    agent = read_manifest(seeded, "r1")["sockets"]["agent"]
    assert set(agent) == {"command", "identity", "lock"}
    assert agent["lock"] is None


def test_judge_without_lock_has_null_lock(tmp_path: Path, seeded: Path) -> None:
    r = simple_run(tmp_path, seeded, "r1", judge=judge_script(tmp_path, "j"))
    assert r.returncode == 0, r.stderr
    judge = read_manifest(seeded, "r1")["sockets"]["judge"]
    assert set(judge) == {"command", "identity", "lock"}
    assert judge["lock"] is None


# ------------------------------------------------------------ identity formula


def test_identity_with_lock_follows_the_formula(tmp_path: Path, seeded: Path) -> None:
    cmd = judge_script(tmp_path, "j")
    lock = write_lock(tmp_path / "lk")
    assert simple_run(tmp_path, seeded, "r1", judge=cmd, lock=lock).returncode == 0
    judge = read_manifest(seeded, "r1")["sockets"]["judge"]
    stored = expected_stored_lock(lock)
    assert judge["command"] == cmd
    assert re.fullmatch(r"[0-9a-f]{12}", judge["identity"])
    assert judge["identity"] == expected_identity(cmd, stored)
    assert judge["identity"] != sha12(cmd)


def test_identity_without_lock_is_the_command_hash(tmp_path: Path, seeded: Path) -> None:
    cmd = judge_script(tmp_path, "j")
    assert simple_run(tmp_path, seeded, "r1", judge=cmd).returncode == 0
    judge = read_manifest(seeded, "r1")["sockets"]["judge"]
    assert judge["identity"] == sha12(cmd)


def identity_of(tmp_path: Path, set_dir: Path, run_id: str, cmd: str, lock: Path) -> str:
    assert simple_run(tmp_path, set_dir, run_id, judge=cmd, lock=lock).returncode == 0
    identity: str = read_manifest(set_dir, run_id)["sockets"]["judge"]["identity"]
    return identity


def test_identity_is_stable_for_the_same_lock(tmp_path: Path, seeded: Path) -> None:
    cmd = judge_script(tmp_path, "j")
    lock = write_lock(tmp_path / "lk")
    assert identity_of(tmp_path, seeded, "r1", cmd, lock) == identity_of(
        tmp_path, seeded, "r2", cmd, lock
    )


def test_identity_changes_when_prompt_bytes_change(tmp_path: Path, seeded: Path) -> None:
    cmd = judge_script(tmp_path, "j")
    lock = write_lock(tmp_path / "lk", prompt_text="prompt A\n")
    before = identity_of(tmp_path, seeded, "r1", cmd, lock)
    write_lock(tmp_path / "lk", prompt_text="prompt A \n")  # one extra space
    after = identity_of(tmp_path, seeded, "r2", cmd, lock)
    assert before != after
    stored = read_manifest(seeded, "r2")["sockets"]["judge"]["lock"]
    assert stored == expected_stored_lock(lock)


@pytest.mark.parametrize(
    "change",
    [
        {"model_version": "2026-02-02"},
        {"model": "judge-m2"},
        {"provider": "other"},
        {"settings": {"temperature": 1, "top_p": 1}},
        {"upgrade_policy": "auto"},
        {"upgrade_policy": DROP},
    ],
    ids=["model_version", "model", "provider", "settings", "upgrade_policy", "upgrade_dropped"],
)
def test_identity_changes_with_each_lock_field(
    tmp_path: Path, seeded: Path, change: dict[str, Any]
) -> None:
    cmd = judge_script(tmp_path, "j")
    base = identity_of(tmp_path, seeded, "r1", cmd, write_lock(tmp_path / "base"))
    changed = identity_of(tmp_path, seeded, "r2", cmd, write_lock(tmp_path / "chg", **change))
    assert base != changed


def test_identity_changes_with_the_command(tmp_path: Path, seeded: Path) -> None:
    lock = write_lock(tmp_path / "lk")
    one = identity_of(tmp_path, seeded, "r1", judge_script(tmp_path, "j1"), lock)
    two = identity_of(tmp_path, seeded, "r2", judge_script(tmp_path, "j2"), lock)
    assert one != two


# ------------------------------------------------------------ resume sees the lock


def flaky_agent(tmp_path: Path, flag: Path) -> Path:
    body = (
        f"if req['task_id'] == 'b' and os.path.exists({str(flag)!r}):\n"
        "    sys.exit(4)\n"
        "print(json.dumps({'reply': 'sorry'}))"
    )
    return write_agent(tmp_path, "agent-flaky", body)


def locked_partial_run(tmp_path: Path, set_dir: Path, work: Path) -> tuple[str, Path, Path, str]:
    """A run with a locked judge where task `b` errored, so a resume has real work to do."""
    seed_tasks(set_dir, work, make_task("a"), make_task("b"))
    flag = tmp_path / "fail.flag"
    flag.write_text("x")
    agent = agent_command(flaky_agent(tmp_path, flag))
    judge = judge_script(tmp_path, "j")
    lock = write_lock(tmp_path / "lk")
    r = cli(
        "run", "--agent", agent, "--judge", judge, "--judge-lock", lock, "--k", "1",
        "--label", "v1", "--run-id", "r1", "--set", set_dir,
    )  # fmt: skip
    assert r.returncode == 0, r.stderr
    flag.unlink()
    return agent, lock, flag, judge


def resume(set_dir: Path, agent: str, judge: str, lock: Path | None) -> Any:
    args: list[str | Path] = [
        "run", "--resume", "r1", "--agent", agent, "--judge", judge, "--set", set_dir,
    ]  # fmt: skip
    if lock is not None:
        args += ["--judge-lock", lock]
    return cli(*args)


def test_resume_succeeds_when_lock_and_prompt_are_unchanged(
    tmp_path: Path, set_dir: Path, work: Path
) -> None:
    agent, lock, _, judge = locked_partial_run(tmp_path, set_dir, work)
    r = resume(set_dir, agent, judge, lock)
    assert r.returncode == 0, r.stderr
    rows = [
        json.loads(x)
        for x in (set_dir / "runs" / "r1" / "trials.jsonl").read_text(encoding="utf-8").splitlines()
    ]
    assert sorted(x["task_id"] for x in rows) == ["a", "b"]


def test_resume_exits_2_after_the_prompt_file_changed(
    tmp_path: Path, set_dir: Path, work: Path
) -> None:
    agent, lock, _, judge = locked_partial_run(tmp_path, set_dir, work)
    (lock.parent / "prompts" / "judge.txt").write_bytes(b"a different prompt\n")
    before = snapshot(set_dir / "runs" / "r1")
    r = resume(set_dir, agent, judge, lock)
    assert r.returncode == 2
    assert snapshot(set_dir / "runs" / "r1") == before


def test_resume_exits_2_when_model_version_changed(
    tmp_path: Path, set_dir: Path, work: Path
) -> None:
    agent, _, _, judge = locked_partial_run(tmp_path, set_dir, work)
    newer = write_lock(tmp_path / "lk2", model_version="2026-06-06")
    before = snapshot(set_dir / "runs" / "r1")
    r = resume(set_dir, agent, judge, newer)
    assert r.returncode == 2
    assert snapshot(set_dir / "runs" / "r1") == before


def test_resume_exits_2_when_the_lock_is_dropped(tmp_path: Path, set_dir: Path, work: Path) -> None:
    agent, _, _, judge = locked_partial_run(tmp_path, set_dir, work)
    before = snapshot(set_dir / "runs" / "r1")
    r = resume(set_dir, agent, judge, None)
    assert r.returncode == 2
    assert snapshot(set_dir / "runs" / "r1") == before


# ------------------------------------------------------------ old manifests still load


def test_manifest_without_lock_or_rejudged_from_still_loads(tmp_path: Path, seeded: Path) -> None:
    cmd = judge_script(tmp_path, "j")
    assert simple_run(tmp_path, seeded, "r1", judge=cmd).returncode == 0
    manifest = read_manifest(seeded, "r1")
    for ref in manifest["sockets"].values():
        if ref is not None:
            ref.pop("lock", None)
    manifest.pop("rejudged_from", None)
    write_manifest(seeded, "r1", manifest)
    assert all("lock" not in ref for ref in read_manifest(seeded, "r1")["sockets"].values() if ref)

    r = cli("metrics", "r1", "--json", "--set", seeded)
    assert r.returncode == 0, r.stderr
    assert r.json()["run_id"] == "r1"
    assert cli("metrics", "r1", "--set", seeded).returncode == 0


# ------------------------------------------------------------ grade-traces reports its judge


def test_grade_traces_judge_is_null_without_a_judge(tmp_path: Path) -> None:
    r = grade_traces(tmp_path, "--json")
    assert r.returncode == 0, r.stderr
    data = r.json()
    assert "judge" in data
    assert data["judge"] is None


def test_grade_traces_judge_without_lock(tmp_path: Path) -> None:
    cmd = judge_script(tmp_path, "j")
    r = grade_traces(tmp_path, "--json", "--judge", cmd)
    assert r.returncode == 0, r.stderr
    judge = r.json()["judge"]
    assert judge == {"command": cmd, "identity": sha12(cmd), "lock": None}


def test_grade_traces_judge_with_lock_in_stdout_and_out_file(tmp_path: Path) -> None:
    cmd = judge_script(tmp_path, "j")
    lock = write_lock(tmp_path / "lk")
    out = tmp_path / "graded.json"
    r = grade_traces(tmp_path, "--json", "--judge", cmd, "--judge-lock", lock, "--out", out)
    assert r.returncode == 0, r.stderr
    stored = expected_stored_lock(lock)
    want = {"command": cmd, "identity": expected_identity(cmd, stored), "lock": stored}
    assert r.json()["judge"] == want
    filed = json.loads(out.read_text(encoding="utf-8"))
    assert filed["judge"] == want
    assert filed["schema"] == SCHEMA


def test_grade_traces_keeps_its_other_top_level_keys(tmp_path: Path) -> None:
    r = grade_traces(tmp_path, "--json")
    assert set(r.json()) == {"schema", "traces", "checks", "overall", "judge"}


def test_judge_check_still_runs_with_a_lock(tmp_path: Path) -> None:
    traces = tmp_path / "traces"
    write_json(
        traces / "tr1.json",
        make_trace("tr1", [make_message("user", "hi"), make_message("assistant", "GOOD")]),
    )
    check = make_check("j", "judge", question="Good?")
    check["scope"] = "conversation"
    checks = write_json(tmp_path / "checks.json", [check])
    judge = judge_script(
        tmp_path, "jg", "print(json.dumps({'grade': 'pass' if 'GOOD' in req['text'] else 'fail'}))"
    )
    lock = write_lock(tmp_path / "lk")
    r = cli(
        "grade-traces", "--traces", traces, "--checks", checks, "--judge", judge,
        "--judge-lock", lock, "--json",
    )  # fmt: skip
    assert r.returncode == 0, r.stderr
    assert r.json()["checks"][0]["graded"] == 1
    assert r.json()["checks"][0]["failed"] == 0
