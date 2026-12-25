"""Replay runs (SPEC sections 3, 5, 6 and 10): manifest, trial rows, error rows, transcripts."""

from __future__ import annotations

import re
import subprocess
import sys
import time
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Final, get_args

from triana_evals import scrub, store
from triana_evals.checks import Evidence, Outcome, PatternMatcher, count_turns, evaluate
from triana_evals.formats import (
    SCHEMA,
    AgentResponse,
    CheckResult,
    ErrorRow,
    Grade,
    InputError,
    JudgeCheck,
    JudgeLine,
    Message,
    Model,
    RunManifest,
    SocketRef,
    Sockets,
    Split,
    StoredLock,
    Task,
    Transcript,
    TriageBucket,
    TrialRow,
    compact_json,
    file_json,
    parse_model,
    read_json_object,
    to_data,
)
from triana_evals.metrics import RunData
from triana_evals.sockets import Socket, SocketError, socket_ref

RUN_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
MANIFEST = "manifest.json"
TRIALS = "trials.jsonl"
ERRORS = "errors.jsonl"
JUDGE_RECORD = "judge.jsonl"
TRANSCRIPTS = "transcripts"
BUCKETS: Final[tuple[TriageBucket, ...]] = get_args(TriageBucket)


@dataclass(frozen=True)
class RunSockets:
    agent: Socket
    judge: Socket | None
    judge_lock: StoredLock | None
    """The stored `--judge-lock`; only ever set together with `judge`."""
    matcher: PatternMatcher
    """Runs the pattern checks under the `--check-timeout` limit."""

    def judge_ref(self) -> SocketRef | None:
        return None if self.judge is None else socket_ref(self.judge.command, self.judge_lock)


@dataclass(frozen=True)
class SavedScrub:
    """What a run scrubs in the text it saves (SPEC section 20.1). Graders and the model judge
    always see the evidence as it came; only the saved copy is scrubbed."""

    enabled: bool
    fields: tuple[str, ...]
    """Keys whose values in tool calls and end state become `[scrubbed]`; only with `enabled`."""

    def text(self, value: str) -> str:
        return scrub.scrub_text(value) if self.enabled else value

    def optional_text(self, value: str | None) -> str | None:
        return None if value is None else self.text(value)

    def evidence(self, evidence: Evidence) -> Evidence:
        if not self.enabled:
            return evidence
        return Evidence(
            conversation=[scrub.scrub_message(m, self.fields) for m in evidence.conversation],
            end_state=None
            if evidence.end_state is None
            else scrub.scrub_payload(evidence.end_state, self.fields),
        )

    def row(self, row: TrialRow | ErrorRow) -> TrialRow | ErrorRow:
        if isinstance(row, ErrorRow):
            return row.model_copy(update={"detail": self.text(row.detail)})
        checks = [c.model_copy(update={"reason": self.optional_text(c.reason)}) for c in row.checks]
        return row.model_copy(update={"checks": checks})

    def judge_line(self, line: JudgeLine) -> JudgeLine:
        return line.model_copy(
            update={
                "question": self.text(line.question),
                "reason": self.optional_text(line.reason),
                "raw": self.optional_text(line.raw),
            }
        )


@dataclass(frozen=True)
class Summary:
    run_id: str
    graded: int
    passed: int
    failed: int
    errors: int


def run_dir(set_dir: Path, run_id: str) -> Path:
    return set_dir / "runs" / run_id


def default_run_id(label: str, now: datetime) -> str:
    return f"{now.strftime('%Y%m%d-%H%M%S')}-{re.sub(r'[^a-z0-9._-]', '-', label.lower())}"


def check_run_id(run_id: str) -> None:
    if not RUN_ID_PATTERN.match(run_id):
        raise InputError(f"run id {run_id!r} must match [A-Za-z0-9][A-Za-z0-9._-]*")


def start_run(
    set_dir: Path,
    *,
    run_id: str | None,
    label: str,
    k: int,
    note: str | None,
    split: Split | None,
    sockets: RunSockets,
    saved: SavedScrub,
) -> Summary:
    """Validate everything, write the manifest, then run every (task, trial) once."""
    if k < 1:
        raise InputError("--k must be at least 1")
    tasks = store.load_tasks(set_dir)
    selected = [
        task for task in tasks if task.status == "active" and (split is None or task.split == split)
    ]
    if not selected:
        raise InputError("no active task to run" + (f" in split {split!r}" if split else ""))
    chosen_id = run_id if run_id is not None else default_run_id(label, datetime.now(UTC))
    check_run_id(chosen_id)
    directory = run_dir(set_dir, chosen_id)
    if directory.exists():
        raise InputError(f"run {chosen_id!r} already exists; use --resume to continue it")
    manifest = RunManifest(
        schema=SCHEMA,
        run_id=chosen_id,
        set_version=store.set_version(tasks),
        agent_label=label,
        git_commit=git_commit(),
        sockets=Sockets(
            agent=socket_ref(sockets.agent.command),
            judge=sockets.judge_ref(),
            user=None,
        ),
        k=k,
        note=note,
        task_ids=[task.id for task in selected],
        started_at=store.utc_now(),
        ended_at=None,
        status="running",
        scrubbed=saved.enabled,
        scrub_fields=sorted(set(saved.fields)),
    )
    directory.mkdir(parents=True)
    _write_manifest(directory, manifest)
    return _finish(set_dir, manifest, selected, done=set(), sockets=sockets, saved=saved)


def resume_run(set_dir: Path, run_id: str, sockets: RunSockets, given: SavedScrub) -> Summary:
    """Run every (task, trial) of the manifest that has no trial row yet, with the run's own
    scrub setting and field names: a different one is refused."""
    check_run_id(run_id)
    directory = run_dir(set_dir, run_id)
    path = directory / MANIFEST
    if not path.is_file():
        raise InputError(f"no run {run_id!r} to resume")
    manifest = parse_model(RunManifest, read_json_object(path), str(path))
    check_same_sockets(manifest, sockets)
    saved = recorded_scrub(manifest, given)
    tasks = store.load_tasks(set_dir)
    current = store.set_version(tasks)
    if current != manifest.set_version:
        raise InputError(
            f"set version is {current}, but run {run_id!r} used {manifest.set_version}"
        )
    by_id = {task.id: task for task in tasks}
    selected = [by_id[task_id] for task_id in manifest.task_ids]
    done = {(row.task_id, row.trial) for row in read_trial_rows(directory)}
    pending = [(t.id, i) for t in selected for i in range(manifest.k) if (t.id, i) not in done]
    if not pending and manifest.status == "complete":
        return summarize(run_id, directory)
    manifest = manifest.model_copy(
        update={"status": "running", "ended_at": None, "scrubbed": saved.enabled}
    )
    _write_manifest(directory, manifest)
    return _finish(set_dir, manifest, selected, done=done, sockets=sockets, saved=saved)


def recorded_scrub(manifest: RunManifest, given: SavedScrub) -> SavedScrub:
    """The scrub setting a resume uses: the run's own (SPEC sections 20.1 and 20.9). A scrubbed
    run resumes scrubbed and a `--no-scrub` run with `--no-scrub`; a manifest from before step 16
    (no `scrubbed` key) resumes as not scrubbed either way. The recorded field names are applied;
    `--scrub-field` may be left out on resume, but a different set of names is refused."""
    enabled = manifest.scrubbed is True
    if manifest.scrubbed is not None and given.enabled != enabled:
        if enabled:
            raise InputError(
                f"run {manifest.run_id!r} saves scrubbed text; resume it without --no-scrub"
            )
        raise InputError(
            f"run {manifest.run_id!r} saves text that is not scrubbed; resume it with --no-scrub"
        )
    recorded = manifest.scrub_fields
    if given.fields and set(given.fields) != set(recorded):
        raise InputError(
            f"run {manifest.run_id!r} scrubs the fields {', '.join(recorded) or '(none)'}; "
            "resume it with those --scrub-field names, or with none"
        )
    return SavedScrub(enabled=enabled, fields=tuple(recorded))


def check_same_sockets(manifest: RunManifest, sockets: RunSockets) -> None:
    """One run is one agent: a resume must use the agent and judge the run started with. The
    judge identity covers its lock, so a changed lock or prompt file also counts as different."""
    pairs = (
        ("agent", manifest.sockets.agent, socket_ref(sockets.agent.command)),
        ("judge", manifest.sockets.judge, sockets.judge_ref()),
    )
    for name, stored, given in pairs:
        stored_identity = None if stored is None else stored.identity
        given_identity = None if given is None else given.identity
        if stored_identity != given_identity:
            raise InputError(
                f"--{name} identity {given_identity} differs from run "
                f"{manifest.run_id!r}'s {name} identity {stored_identity}"
            )


def _finish(
    set_dir: Path,
    manifest: RunManifest,
    tasks: list[Task],
    *,
    done: set[tuple[str, int]],
    sockets: RunSockets,
    saved: SavedScrub,
) -> Summary:
    directory = run_dir(set_dir, manifest.run_id)
    for task in sorted(tasks, key=lambda t: t.id):
        for trial in range(manifest.k):
            if (task.id, trial) in done:
                continue
            judged: list[JudgeLine] = []
            row = run_trial(directory, manifest.run_id, task, trial, sockets, judged, saved)
            _save(directory, row, judged, saved)
            _progress(row)
    _write_manifest(
        directory, manifest.model_copy(update={"status": "complete", "ended_at": store.utc_now()})
    )
    return summarize(manifest.run_id, directory)


def run_trial(
    directory: Path,
    run_id: str,
    task: Task,
    trial: int,
    sockets: RunSockets,
    judged: list[JudgeLine],
    saved: SavedScrub,
) -> TrialRow | ErrorRow:
    """One trial: call the agent once, grade every check on the evidence as it came, then save
    the transcript as `saved` says. Each judge call that returned is added to `judged`."""
    if task.kind == "scenario" or task.conversation is None:
        return _error_row(
            run_id, task.id, trial, "scenario_not_supported", "scenario tasks do not run"
        )
    request = {
        "schema": SCHEMA,
        "socket": "agent",
        "trial_id": f"{run_id}/{task.id}/{trial}",
        "reset": True,
        "task_id": task.id,
        "context": task.context,
        "messages": [to_data(message) for message in task.conversation],
    }
    try:
        response = sockets.agent.call(request, AgentResponse)
    except SocketError as exc:
        return _error_row(run_id, task.id, trial, exc.reason, exc.detail)
    reply = Message(role="assistant", text=response.reply, tool_calls=response.tool_calls)
    evidence = Evidence(conversation=[*task.conversation, reply], end_state=response.end_state)
    row = grade_trial(
        run_id,
        task,
        trial,
        evidence,
        sockets.judge,
        sockets.matcher,
        judged,
        cost_usd=response.cost_usd,
        latency_ms=response.latency_ms,
    )
    _write_transcript(directory, run_id, task.id, trial, saved.evidence(evidence))
    return row


def grade_trial(
    run_id: str,
    task: Task,
    trial: int,
    evidence: Evidence,
    judge: Socket | None,
    matcher: PatternMatcher,
    judged: list[JudgeLine],
    *,
    cost_usd: float | None,
    latency_ms: float | None,
) -> TrialRow | ErrorRow:
    """Grade every check of the task on the evidence. An errored check does not stop the later
    checks (SPEC section 13.3), but it makes the trial one error row naming every errored check.
    `judge_latency_ms` sums the wall time of the judge checks, null when none ran;
    `judge_cost_usd` sums the costs the judge calls reported, null when none did. Every judge
    call that returned a response is added to `judged` (SPEC section 17.2), whatever the row."""
    results: list[CheckResult] = []
    errored: list[str] = []
    judge_ms: float | None = None
    judge_cost: float | None = None
    for check in task.checks:
        started = time.perf_counter()
        outcome = evaluate(check, evidence, judge, matcher)
        if isinstance(check, JudgeCheck):
            judge_ms = (judge_ms or 0.0) + (time.perf_counter() - started) * 1000
            if outcome.cost_usd is not None:
                judge_cost = (judge_cost or 0.0) + outcome.cost_usd
            if outcome.result != "error":
                judged.append(_judge_line(run_id, task.id, trial, check, outcome))
        if outcome.result == "error":
            errored.append(f"check {check.id}: {outcome.reason}")
            continue
        result: Grade = "pass" if outcome.result == "pass" else "fail"
        results.append(CheckResult(id=check.id, result=result, reason=outcome.reason))
    if errored:
        return _error_row(run_id, task.id, trial, "check_error", "; ".join(errored))
    return TrialRow(
        schema=SCHEMA,
        run_id=run_id,
        task_id=task.id,
        trial=trial,
        grade="pass" if all(r.result == "pass" for r in results) else "fail",
        checks=results,
        cost_usd=cost_usd,
        latency_ms=latency_ms,
        judge_latency_ms=judge_ms,
        judge_cost_usd=judge_cost,
        turns=count_turns(evidence.conversation),
        triage=None,
    )


def rejudge_run(
    set_dir: Path,
    source_id: str,
    new_id: str,
    judge: Socket,
    judge_lock: StoredLock | None,
    matcher: PatternMatcher,
) -> Summary:
    """Grade the saved transcripts of a complete run again with a new judge, as a new run
    (SPEC section 11). Never calls an agent and never changes the source run. The new run keeps
    the source run's scrub setting (SPEC section 20.1)."""
    check_run_id(new_id)
    directory = run_dir(set_dir, new_id)
    if directory.exists():
        raise InputError(f"run {new_id!r} already exists; choose a new --run-id")
    source = load_run(set_dir, source_id)
    if source.manifest.status != "complete":
        raise InputError(f"run {source_id!r} is not complete; only a complete run is re-judged")
    tasks = store.load_tasks(set_dir)
    current = store.set_version(tasks)
    if current != source.manifest.set_version:
        raise InputError(
            f"set version is {current}, but run {source_id!r} used {source.manifest.set_version}"
        )
    started = store.utc_now()
    manifest = RunManifest(
        schema=SCHEMA,
        run_id=new_id,
        set_version=source.manifest.set_version,
        agent_label=source.manifest.agent_label,
        git_commit=git_commit(),
        sockets=source.manifest.sockets.model_copy(
            update={"judge": socket_ref(judge.command, judge_lock)}
        ),
        k=source.manifest.k,
        note=source.manifest.note,
        task_ids=source.manifest.task_ids,
        started_at=started,
        ended_at=None,
        status="running",
        rejudged_from=source_id,
        scrubbed=source.manifest.scrubbed is True,
        scrub_fields=source.manifest.scrub_fields,
    )
    saved = SavedScrub(enabled=manifest.scrubbed is True, fields=tuple(manifest.scrub_fields))
    directory.mkdir(parents=True)
    _write_manifest(directory, manifest)
    by_id = {task.id: task for task in tasks}
    source_dir = run_dir(set_dir, source_id)
    source_trials = {(row.task_id, row.trial): row for row in source.trials}
    last_errors = {(row.task_id, row.trial): row for row in source.errors}
    for task_id in sorted(manifest.task_ids):
        for trial in range(manifest.k):
            key = (task_id, trial)
            row: TrialRow | ErrorRow
            judged: list[JudgeLine] = []
            if (source_dir / TRANSCRIPTS / f"{task_id}__{trial}.json").is_file():
                transcript = read_transcript(set_dir, source_id, task_id, trial)
                evidence = Evidence(
                    conversation=transcript.messages, end_state=transcript.end_state
                )
                _write_transcript(directory, new_id, task_id, trial, evidence)
                old = source_trials.get(key)
                row = grade_trial(
                    new_id,
                    by_id[task_id],
                    trial,
                    evidence,
                    judge,
                    matcher,
                    judged,
                    cost_usd=None if old is None else old.cost_usd,
                    latency_ms=None if old is None else old.latency_ms,
                )
                _progress(row)
            elif key in last_errors:
                row = last_errors[key].model_copy(update={"run_id": new_id})
            else:
                row = _error_row(
                    new_id, task_id, trial, "no_transcript", "the source run saved no transcript"
                )
            _save(directory, row, judged, saved)
    _write_manifest(
        directory, manifest.model_copy(update={"status": "complete", "ended_at": store.utc_now()})
    )
    return summarize(new_id, directory)


def replies_with_placeholders(set_dir: Path, run: RunData) -> int:
    """How many saved replies of the run hold a scrub placeholder (SPEC section 20.1)."""
    count = 0
    for task_id in run.manifest.task_ids:
        for trial in range(run.manifest.k):
            path = run_dir(set_dir, run.manifest.run_id) / TRANSCRIPTS / f"{task_id}__{trial}.json"
            if path.is_file():
                messages = read_transcript(set_dir, run.manifest.run_id, task_id, trial).messages
                count += 1 if scrub.placeholder_counts(messages[-1:]) else 0
    return count


def _judge_line(
    run_id: str, task_id: str, trial: int, check: JudgeCheck, outcome: Outcome
) -> JudgeLine:
    result: Grade = "pass" if outcome.result == "pass" else "fail"
    return JudgeLine(
        schema=SCHEMA,
        run_id=run_id,
        task_id=task_id,
        trial=trial,
        check_id=check.id,
        question=check.question,
        scope=check.scope,
        grade=result,
        reason=outcome.reason,
        raw=outcome.raw,
        cost_usd=outcome.cost_usd,
    )


def _save(
    directory: Path, row: TrialRow | ErrorRow, judged: list[JudgeLine], saved: SavedScrub
) -> None:
    """The judge lines of one trial, then its row, scrubbed as `saved` says. `judge.jsonl` is
    only made when a line is."""
    for line in judged:
        _append(directory / JUDGE_RECORD, saved.judge_line(line))
    _append(directory / (TRIALS if isinstance(row, TrialRow) else ERRORS), saved.row(row))


def _progress(row: TrialRow | ErrorRow) -> None:
    """One line on standard error per finished trial (SPEC section 12); stdout stays the result."""
    outcome = row.grade if isinstance(row, TrialRow) else "error"
    print(f"{row.task_id} trial {row.trial}: {outcome}", file=sys.stderr, flush=True)


def _error_row(run_id: str, task_id: str, trial: int, reason: str, detail: str) -> ErrorRow:
    return ErrorRow(
        schema=SCHEMA, run_id=run_id, task_id=task_id, trial=trial, reason=reason, detail=detail
    )


def _write_transcript(
    directory: Path, run_id: str, task_id: str, trial: int, evidence: Evidence
) -> None:
    transcript = Transcript(
        schema=SCHEMA,
        run_id=run_id,
        task_id=task_id,
        trial=trial,
        messages=evidence.conversation,
        end_state=evidence.end_state,
    )
    folder = directory / TRANSCRIPTS
    folder.mkdir(exist_ok=True)
    store.write_atomic(folder / f"{task_id}__{trial}.json", file_json(to_data(transcript)))


def _write_manifest(directory: Path, manifest: RunManifest) -> None:
    store.write_atomic(directory / MANIFEST, file_json(to_data(manifest)))


def _append(path: Path, row: Model) -> None:
    """Append one row and flush it, so a crash loses at most the trial in flight."""
    with path.open("a", encoding="utf-8") as handle:
        handle.write(compact_json(to_data(row)) + "\n")


def load_run(set_dir: Path, run_id: str) -> RunData:
    """A saved run: manifest, trial rows and error rows. An unknown run id is bad input."""
    check_run_id(run_id)
    directory = run_dir(set_dir, run_id)
    path = directory / MANIFEST
    if not path.is_file():
        raise InputError(f"no run {run_id!r}")
    manifest = parse_model(RunManifest, read_json_object(path), str(path))
    return RunData(
        manifest=manifest,
        trials=read_trial_rows(directory),
        errors=read_error_rows(directory),
    )


def read_trial_rows(directory: Path) -> list[TrialRow]:
    return [
        parse_model(TrialRow, data, where) for data, where in store.read_jsonl(directory / TRIALS)
    ]


def read_error_rows(directory: Path) -> list[ErrorRow]:
    return [
        parse_model(ErrorRow, data, where) for data, where in store.read_jsonl(directory / ERRORS)
    ]


def load_runs(set_dir: Path) -> list[RunData]:
    """Every saved run of the set, sorted by run id. A set without runs has none."""
    root = set_dir / "runs"
    if not root.is_dir():
        return []
    return [load_run(set_dir, path.name) for path in sorted(root.iterdir()) if path.is_dir()]


def read_transcript(set_dir: Path, run_id: str, task_id: str, trial: int) -> Transcript:
    path = run_dir(set_dir, run_id) / TRANSCRIPTS / f"{task_id}__{trial}.json"
    if not path.is_file():
        raise InputError(f"run {run_id!r} has no transcript for {task_id} trial {trial}: {path}")
    return parse_model(Transcript, read_json_object(path), str(path))


def parse_trial(text: str) -> int:
    """A trial number as given on the command line: a non-negative integer."""
    if not text.isascii() or not text.isdigit():
        raise InputError(f"trial must be a non-negative integer, got {text!r}")
    return int(text)


def parse_bucket(text: str) -> TriageBucket:
    for bucket in BUCKETS:
        if bucket == text:
            return bucket
    raise InputError(f"unknown triage bucket {text!r}; use one of {', '.join(BUCKETS)}")


def set_triage(
    set_dir: Path, run_id: str, task_id: str, trial: int, bucket: TriageBucket
) -> TrialRow:
    """Record a bucket on one failed trial row. The only rewrite of `trials.jsonl`: every other
    line is kept byte for byte, and the file is replaced atomically. Refusals write nothing."""
    run = load_run(set_dir, run_id)
    path = run_dir(set_dir, run_id) / TRIALS
    lines = path.read_text(encoding="utf-8").splitlines() if path.exists() else []
    rows = store.parse_jsonl_lines(lines, path)
    matches = [
        (number, parse_model(TrialRow, data, where))
        for number, data, where in rows
        if data.get("task_id") == task_id and data.get("trial") == trial
    ]
    target = f"{run_id}/{task_id}/{trial}"
    if not matches:
        if any(row.task_id == task_id and row.trial == trial for row in run.errors):
            raise InputError(f"{target} has only an error row; only failed trial rows are triaged")
        raise InputError(f"run {run_id!r} has no trial row for task {task_id!r} trial {trial}")
    if len(matches) > 1:
        raise InputError(f"{path}: {target} has {len(matches)} trial rows; expected one")
    number, row = matches[0]
    if row.grade != "fail":
        raise InputError(f"{target} passed; only failed trials are triaged")
    updated = row.model_copy(update={"triage": bucket})
    lines[number - 1] = compact_json(to_data(updated))
    store.write_atomic(path, "\n".join(lines) + "\n")
    return updated


def summarize(run_id: str, directory: Path) -> Summary:
    """Counts over the whole run. A (task, trial) is an error only while it has no trial row."""
    rows = read_trial_rows(directory)
    graded = {(row.task_id, row.trial) for row in rows}
    errored = {(row.task_id, row.trial) for row in read_error_rows(directory)} - graded
    passed = sum(1 for row in rows if row.grade == "pass")
    return Summary(
        run_id=run_id,
        graded=len(rows),
        passed=passed,
        failed=len(rows) - passed,
        errors=len(errored),
    )


def git_commit() -> str | None:
    """The commit of the working directory, or None outside a git checkout."""
    try:
        result = subprocess.run(
            ["git", "rev-parse", "HEAD"], capture_output=True, text=True, timeout=10, check=False
        )
    except (OSError, subprocess.TimeoutExpired):
        return None
    commit = result.stdout.strip()
    return commit if result.returncode == 0 and commit else None
