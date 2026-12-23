"""Checks (SPEC section 4): one small function per kind and a dispatcher."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Literal, assert_never

from triana_evals.formats import (
    SCHEMA,
    Check,
    ContainsCheck,
    JudgeCheck,
    JudgeResponse,
    MaxTurnsCheck,
    Message,
    NotContainsCheck,
    RegexCheck,
    Scope,
    StateCheck,
    ToolCall,
    ToolCalledCheck,
    ToolNotCalledCheck,
    ToolOrderCheck,
)
from triana_evals.sockets import Socket, SocketError

CheckErrorCode = Literal[
    "state_missing_end_state", "judge_socket_missing", "judge_socket_failed", "regex_invalid"
]


@dataclass(frozen=True)
class Outcome:
    result: Literal["pass", "fail", "error"]
    reason: str | None


PASS = Outcome("pass", None)


def fail(reason: str) -> Outcome:
    return Outcome("fail", reason)


def error(code: CheckErrorCode, extra: str | None = None) -> Outcome:
    return Outcome("error", code if extra is None else f"{code} ({extra})")


@dataclass(frozen=True)
class Evidence:
    """What the checks of one trial look at."""

    conversation: list[Message]
    """The task conversation followed by the new reply."""
    end_state: dict[str, Any] | None

    @property
    def reply(self) -> Message:
        return self.conversation[-1]

    def text(self, scope: Scope) -> str:
        if scope == "reply":
            return self.reply.text
        return "\n".join(f"{message.role}: {message.text}" for message in self.conversation)

    def tool_calls(self, scope: Scope) -> list[ToolCall]:
        if scope == "reply":
            return list(self.reply.tool_calls)
        return [call for message in self.conversation for call in message.tool_calls]


def evaluate(check: Check, evidence: Evidence, judge: Socket | None) -> Outcome:
    if isinstance(check, ContainsCheck):
        return contains(check, evidence)
    if isinstance(check, NotContainsCheck):
        return not_contains(check, evidence)
    if isinstance(check, RegexCheck):
        return regex(check, evidence)
    if isinstance(check, ToolCalledCheck):
        return tool_called(check, evidence)
    if isinstance(check, ToolNotCalledCheck):
        return tool_not_called(check, evidence)
    if isinstance(check, ToolOrderCheck):
        return tool_order(check, evidence)
    if isinstance(check, MaxTurnsCheck):
        return max_turns(check, evidence)
    if isinstance(check, StateCheck):
        return state(check, evidence)
    if isinstance(check, JudgeCheck):
        return judge_check(check, evidence, judge)
    assert_never(check)


def _has_text(text: str, value: str, case_sensitive: bool | None) -> bool:
    if case_sensitive:
        return value in text
    return value.casefold() in text.casefold()


def contains(check: ContainsCheck, evidence: Evidence) -> Outcome:
    if _has_text(evidence.text(check.scope), check.value, check.case_sensitive):
        return PASS
    return fail(f"text does not contain {check.value!r}")


def not_contains(check: NotContainsCheck, evidence: Evidence) -> Outcome:
    if _has_text(evidence.text(check.scope), check.value, check.case_sensitive):
        return fail(f"text contains {check.value!r}")
    return PASS


def regex(check: RegexCheck, evidence: Evidence) -> Outcome:
    try:
        pattern = re.compile(check.pattern)
    except re.error:
        return error("regex_invalid")
    if pattern.search(evidence.text(check.scope)):
        return PASS
    return fail(f"no match for {check.pattern!r}")


def tool_called(check: ToolCalledCheck, evidence: Evidence) -> Outcome:
    subset = check.arguments or {}
    count = sum(
        1
        for call in evidence.tool_calls(check.scope)
        if call.name == check.name
        and all(
            key in call.arguments and call.arguments[key] == value for key, value in subset.items()
        )
    )
    if check.times is None:
        return PASS if count > 0 else fail(f"{check.name} was not called with those arguments")
    if count == check.times:
        return PASS
    return fail(f"{check.name} was called {count} time(s), expected {check.times}")


def tool_not_called(check: ToolNotCalledCheck, evidence: Evidence) -> Outcome:
    count = sum(1 for call in evidence.tool_calls(check.scope) if call.name == check.name)
    return PASS if count == 0 else fail(f"{check.name} was called {count} time(s)")


def tool_order(check: ToolOrderCheck, evidence: Evidence) -> Outcome:
    """Pass when the named tools appear in this relative order (other calls may sit between)."""
    called = iter(call.name for call in evidence.tool_calls(check.scope))
    if all(name in called for name in check.names):
        return PASS
    return fail(f"tools not called in the order {', '.join(check.names)}")


def max_turns(check: MaxTurnsCheck, evidence: Evidence) -> Outcome:
    turns = count_turns(evidence.conversation)
    if turns <= check.value:
        return PASS
    return fail(f"{turns} assistant turns, at most {check.value} allowed")


def count_turns(messages: list[Message]) -> int:
    return sum(1 for message in messages if message.role == "assistant")


_MISSING = object()


def _lookup(state_data: dict[str, Any], dotted_key: str) -> Any:
    current: Any = state_data
    for part in dotted_key.split("."):
        if not isinstance(current, dict) or part not in current:
            return _MISSING
        current = current[part]
    return current


def state(check: StateCheck, evidence: Evidence) -> Outcome:
    if evidence.end_state is None:
        return error("state_missing_end_state")
    for key, expected in check.expect.items():
        actual = _lookup(evidence.end_state, key)
        if actual is _MISSING:
            return fail(f"end_state has no {key!r}")
        if not json_equal(actual, expected):
            return fail(f"end_state {key!r} is {actual!r}, expected {expected!r}")
    return PASS


def json_equal(left: Any, right: Any) -> bool:
    """JSON equality, strict by type at every depth: a bool is not a number, 1 equals 1.0."""
    if isinstance(left, bool) or isinstance(right, bool):
        return isinstance(left, bool) and isinstance(right, bool) and left == right
    if isinstance(left, int | float) and isinstance(right, int | float):
        return left == right
    if isinstance(left, list) and isinstance(right, list):
        return len(left) == len(right) and all(
            json_equal(a, b) for a, b in zip(left, right, strict=True)
        )
    if isinstance(left, dict) and isinstance(right, dict):
        return left.keys() == right.keys() and all(json_equal(left[k], right[k]) for k in left)
    if isinstance(left, str) and isinstance(right, str):
        return left == right
    return left is None and right is None


def judge_check(check: JudgeCheck, evidence: Evidence, judge: Socket | None) -> Outcome:
    if judge is None:
        return error("judge_socket_missing")
    request = {
        "schema": SCHEMA,
        "socket": "judge",
        "question": check.question,
        "text": evidence.text(check.scope),
    }
    try:
        response = judge.call(request, JudgeResponse)
    except SocketError as exc:
        return error("judge_socket_failed", exc.reason)
    return Outcome(response.grade, response.reason)
