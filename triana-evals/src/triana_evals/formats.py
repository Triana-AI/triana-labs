"""File formats (SPEC section 4) and canonical JSON helpers."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Annotated, Any, Final, Literal, TypeVar

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    NonNegativeInt,
    PositiveInt,
    SerializerFunctionWrapHandler,
    ValidationError,
    model_serializer,
    model_validator,
)

SCHEMA: Final = "triana-evals/1"
TASK_ID_PATTERN = r"^[a-z0-9][a-z0-9._-]*$"

Schema = Literal["triana-evals/1"]
Scope = Literal["reply", "conversation"]
Split = Literal["tune", "held_out", "regression"]
Status = Literal["active", "retired"]
Grade = Literal["pass", "fail"]
TriageBucket = Literal["agent_gap", "grader_disagreement", "harness", "bad_task", "chance"]
ChangelogAction = Literal["add", "edit", "retire", "graduate", "split"]


class InputError(Exception):
    """Bad input from the user: the CLI reports it on one line and exits 2."""


class Model(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, serialize_by_alias=True)


class OmitNoneModel(Model):
    """A model whose unset optional fields are left out of its JSON form."""

    @model_serializer(mode="wrap")
    def _omit_none(self, handler: SerializerFunctionWrapHandler) -> dict[str, Any]:
        data: dict[str, Any] = handler(self)
        return {key: value for key, value in data.items() if value is not None}


class ToolCall(Model):
    name: str
    arguments: dict[str, Any]
    result: Any = None


class Message(OmitNoneModel):
    role: Literal["user", "assistant", "tool", "system"]
    text: str
    tool_calls: list[ToolCall] = []
    time: str | None = None


class CheckBase(OmitNoneModel):
    id: str = Field(min_length=1)
    scope: Scope = "reply"


class ContainsCheck(CheckBase):
    kind: Literal["contains"]
    value: str
    case_sensitive: bool | None = None


class NotContainsCheck(CheckBase):
    kind: Literal["not_contains"]
    value: str
    case_sensitive: bool | None = None


class RegexCheck(CheckBase):
    kind: Literal["regex"]
    pattern: str


class ToolCalledCheck(CheckBase):
    kind: Literal["tool_called"]
    name: str
    arguments: dict[str, Any] | None = None
    times: NonNegativeInt | None = None


class ToolNotCalledCheck(CheckBase):
    kind: Literal["tool_not_called"]
    name: str


class ToolOrderCheck(CheckBase):
    kind: Literal["tool_order"]
    names: list[str]


class MaxTurnsCheck(CheckBase):
    kind: Literal["max_turns"]
    value: NonNegativeInt


class StateCheck(CheckBase):
    kind: Literal["state"]
    expect: dict[str, Any]


class JudgeCheck(CheckBase):
    kind: Literal["judge"]
    question: str


Check = Annotated[
    ContainsCheck
    | NotContainsCheck
    | RegexCheck
    | ToolCalledCheck
    | ToolNotCalledCheck
    | ToolOrderCheck
    | MaxTurnsCheck
    | StateCheck
    | JudgeCheck,
    Field(discriminator="kind"),
]


class Task(Model):
    schema_: Schema = Field(alias="schema")
    id: str = Field(pattern=TASK_ID_PATTERN)
    kind: Literal["replay", "scenario"]
    conversation: list[Message] | None = None
    scenario: dict[str, Any] | None = None
    context: dict[str, Any] | None = None
    checks: list[Check] = Field(min_length=1)
    tags: list[str] = []
    split: Split = "tune"
    source_trace: str | None = None
    status: Status = "active"

    @model_validator(mode="after")
    def _check_shape(self) -> Task:
        if self.kind == "replay":
            if self.scenario is not None:
                raise ValueError("a replay task must not have a scenario")
            if not self.conversation or self.conversation[-1].role != "user":
                raise ValueError("a replay task needs a conversation whose last message is user")
        elif self.scenario is None:
            raise ValueError("a scenario task needs a scenario object")
        elif self.conversation:
            raise ValueError("a scenario task must not have a conversation")
        ids = [check.id for check in self.checks]
        duplicates = sorted({check_id for check_id in ids if ids.count(check_id) > 1})
        if duplicates:
            raise ValueError(f"duplicate check ids: {', '.join(duplicates)}")
        return self


class Trace(Model):
    schema_: Schema = Field(alias="schema")
    id: str
    messages: list[Message]
    source: str
    scrubbed: bool
    meta: dict[str, Any] | None = None


class CheckResult(Model):
    id: str
    result: Grade
    reason: str | None


class TrialRow(Model):
    schema_: Schema = Field(alias="schema")
    run_id: str
    task_id: str
    trial: NonNegativeInt
    grade: Grade
    checks: list[CheckResult]
    cost_usd: float | None
    latency_ms: float | None
    """The agent socket call."""
    judge_latency_ms: float | None = None
    """Summed wall time of the judge calls made while grading (SPEC section 13.2); null when no
    judge check ran, and in rows written before step 9."""
    judge_cost_usd: float | None = None
    """Sum of the costs the trial's judge calls reported (SPEC section 20.5); null when none did,
    and in rows written before step 16."""
    turns: NonNegativeInt | None
    triage: TriageBucket | None


class ErrorRow(Model):
    schema_: Schema = Field(alias="schema")
    run_id: str
    task_id: str
    trial: NonNegativeInt
    reason: str
    detail: str


class JudgeLine(Model):
    """One line of a run's `judge.jsonl` (SPEC section 17.2): a judge call that returned."""

    schema_: Schema = Field(alias="schema")
    run_id: str
    task_id: str
    trial: NonNegativeInt
    check_id: str
    question: str
    scope: Scope
    grade: Grade
    reason: str | None
    raw: str | None
    cost_usd: float | None = None
    """The cost the judge socket reported; null when it reported none, and in older lines."""


class Transcript(Model):
    schema_: Schema = Field(alias="schema")
    run_id: str
    task_id: str
    trial: NonNegativeInt
    messages: list[Message]
    end_state: dict[str, Any] | None


class SocketResponse(BaseModel):
    """A socket's answer: unknown top-level fields are ignored, known fields stay type-checked."""

    model_config = ConfigDict(extra="ignore", strict=True)


class AgentResponse(SocketResponse):
    """What the agent socket prints (SPEC section 5). Only `reply` is required."""

    reply: str
    tool_calls: list[ToolCall] = []
    cost_usd: float | None = None
    latency_ms: float | None = None
    end_state: dict[str, Any] | None = None


class JudgeResponse(SocketResponse):
    """What the judge socket prints (SPEC sections 5 and 17.2). `raw` is the model's reply as
    the socket received it; a `raw` that is not a string is a bad shape."""

    grade: Grade
    reason: str | None = None
    raw: str | None = None
    cost_usd: float | None = None


class JudgeLockFile(Model):
    """A `--judge-lock` file (SPEC section 11). `prompt_file` is relative to the lock's folder."""

    schema_: Schema = Field(alias="schema")
    provider: str = Field(min_length=1)
    model: str = Field(min_length=1)
    model_version: str = Field(min_length=1)
    prompt_file: str = Field(min_length=1)
    settings: dict[str, Any]
    upgrade_policy: str | None = None


class StoredLock(Model):
    """The lock as kept in a socket reference: the prompt's hash instead of its path."""

    provider: str
    model: str
    model_version: str
    prompt_sha256: str = Field(pattern=r"^[0-9a-f]{64}$")
    settings: dict[str, Any]
    upgrade_policy: str | None


class SocketRef(Model):
    command: str
    identity: str = Field(pattern=r"^[0-9a-f]{12}$")
    lock: StoredLock | None = None


class Sockets(Model):
    agent: SocketRef | None
    judge: SocketRef | None
    user: SocketRef | None


class RunManifest(Model):
    schema_: Schema = Field(alias="schema")
    run_id: str
    set_version: str
    agent_label: str
    git_commit: str | None
    sockets: Sockets
    k: PositiveInt
    note: str | None
    task_ids: list[str]
    started_at: str
    ended_at: str | None
    status: Literal["running", "complete"]
    rejudged_from: str | None = None
    scrubbed: bool | None = None
    """Whether saved text was scrubbed (SPEC section 20.1). None only in a manifest written
    before step 16, which has no such key: it reads as not scrubbed and resumes as not scrubbed
    whatever `--no-scrub` says (SPEC section 20.9)."""
    scrub_fields: list[str] = []
    """The sorted `--scrub-field` names (SPEC section 20.9); empty when none, and in manifests
    written before the key existed."""


class ChangelogLine(Model):
    schema_: Schema = Field(alias="schema")
    time: str
    task_id: str
    action: ChangelogAction
    reason: str = Field(min_length=1)
    set_version_before: str
    set_version_after: str


NOISE_FLOOR_METHOD: Final = "t_half_width"


class NoiseFloorEntry(OmitNoneModel):
    """One stored noise floor. `method` is absent on entries saved before SPEC section 12; those
    held the absolute mean, not the half-width, and are ignored when reading."""

    value: float = Field(ge=0)
    method: Literal["t_half_width"] | None = None
    run_a: str
    run_b: str
    time: str


class NoiseFloorFile(Model):
    """`noise_floor.json`: one entry per set version and judge identity (bare set version when
    the runs have no judge)."""

    schema_: Schema = Field(alias="schema")
    entries: dict[str, NoiseFloorEntry]


class BaselineFile(Model):
    """`baseline.json` (SPEC section 15.2): the run marked as the set's baseline."""

    schema_: Schema = Field(alias="schema")
    run_id: str = Field(min_length=1)
    marked_at: str


class Label(Model):
    schema_: Schema = Field(alias="schema")
    target: str = Field(pattern=r"^(trace:.+|[^/]+/[^/]+/[0-9]+)$")
    check_id: str
    grade: Grade
    who: str
    time: str
    check_sha: str | None = None
    """Fingerprint of the check when the label was written (SPEC section 12); null when unknown."""


class SheetItem(Model):
    target: str
    check_id: str
    question: str
    scope: Scope
    text: str
    grade: Grade | None


class LabelSheet(Model):
    """A blind labelling sheet written by `label-queue` and read back by `label --from`."""

    schema_: Schema = Field(alias="schema")
    run_id: str
    seed: int
    items: list[SheetItem]


class GradedCheck(Model):
    id: str
    graded: NonNegativeInt
    failed: NonNegativeInt
    errors: NonNegativeInt
    failed_traces: list[str]


class GradedOverall(Model):
    graded: NonNegativeInt
    failed: NonNegativeInt


class GradedFile(Model):
    """The output file of `grade-traces` (SPEC section 10, step 4), read back by `agree`."""

    schema_: Schema = Field(alias="schema")
    traces: NonNegativeInt
    checks: list[GradedCheck]
    overall: GradedOverall
    judge: SocketRef | None = None


class WorkspaceSuite(Model):
    name: str
    dir: str = Field(min_length=1)


class WorkspaceAgent(Model):
    name: str
    suites: list[WorkspaceSuite] = Field(min_length=1)


class WorkspaceFile(Model):
    """The `--config` file of `dashboard` and `app` (SPEC section 16.1). Names are checked for
    blanks and clashes by the caller, after stripping."""

    schema_: Schema = Field(alias="schema")
    title: str | None = None
    agents: list[WorkspaceAgent] = Field(min_length=1)


class CoverageCategory(Model):
    name: str = Field(min_length=1)
    tags: list[str]


class CoverageFile(Model):
    """`coverage.json` (SPEC section 16.3): what a suite is meant to cover, as tag groups."""

    schema_: Schema = Field(alias="schema")
    categories: list[CoverageCategory]


M = TypeVar("M", bound=Model)


def to_data(model: Model) -> dict[str, Any]:
    """The JSON form of a model, with every key under its file name."""
    data: dict[str, Any] = model.model_dump(mode="json")
    return data


def compact_json(obj: Any) -> str:
    """Canonical one-line JSON: sorted keys, no whitespace. Used for hashing and .jsonl lines."""
    return json.dumps(obj, sort_keys=True, separators=(",", ":"))


def file_json(obj: Any) -> str:
    """The text of a .json file: sorted keys, indented, one trailing newline."""
    return json.dumps(obj, sort_keys=True, indent=2, ensure_ascii=False) + "\n"


def _reject_constant(name: str) -> Any:
    raise ValueError(f"{name} is not valid JSON")


def read_text(path: Path) -> str:
    """Read a UTF-8 file; raise InputError naming the file when it cannot be read."""
    try:
        return path.read_text(encoding="utf-8")
    except (OSError, UnicodeDecodeError) as exc:
        raise InputError(f"{path}: cannot read file: {exc}") from exc


def parse_json_text(text: str, where: str) -> Any:
    """Parse one JSON value (NaN and Infinity rejected); raise InputError naming `where`."""
    try:
        return json.loads(text, parse_constant=_reject_constant)
    except ValueError as exc:
        raise InputError(f"{where}: malformed JSON: {exc}") from exc


def read_json(path: Path) -> Any:
    """Read a JSON file holding any one value; raise InputError naming the problem."""
    return parse_json_text(read_text(path), str(path))


def read_json_object(path: Path) -> dict[str, Any]:
    """Read a JSON file that must hold one object; raise InputError naming the problem."""
    data = read_json(path)
    if not isinstance(data, dict):
        raise InputError(f"{path}: expected a JSON object")
    return data


def parse_model(model_type: type[M], data: dict[str, Any], where: str) -> M:
    """Validate data against a file model; raise InputError with a one-line message."""
    if data.get("schema") != SCHEMA:
        raise InputError(f"{where}: schema must be {SCHEMA!r}, got {data.get('schema')!r}")
    try:
        return model_type.model_validate(data)
    except ValidationError as exc:
        raise InputError(f"{where}: {describe_validation_error(exc)}") from exc


def describe_validation_error(exc: ValidationError) -> str:
    problems = []
    for error in exc.errors():
        location = ".".join(str(part) for part in error["loc"])
        problems.append(f"{location}: {error['msg']}" if location else error["msg"])
    return "; ".join(problems)
