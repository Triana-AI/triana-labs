"""Personal-data scrub for imported traces (SPEC section 8). Pure functions, no I/O."""

from __future__ import annotations

import re
from collections.abc import Collection, Sequence
from typing import Any, Final

from triana_evals.formats import Message, ToolCall, Trace

EMAIL_MARK: Final = "[email]"
PHONE_MARK: Final = "[phone]"
FIELD_MARK: Final = "[scrubbed]"

EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
# The phone rule of SPEC section 10 ("Correction after step 4 verification").
# Form 1: `+` then 8 to 15 digits; between two digits one space, dash or dot, or a parenthesis
# with an optional space before it and an optional space, dash or dot after it.
PLUS_FORM: Final = r"\+\d(?:(?:[ .-]|[ ]?[()][ .-]?)?\d){7,14}"
# Form 2: three or more digit groups split by exactly one space, dash or dot; the first group may
# be wrapped in parentheses and followed by an optional space. The 10 to 15 digit total is checked
# in `_phone_mark`, because a regular expression cannot count digits across groups.
GROUPED_FORM: Final = r"(?:\(\d+\)[ ]?|\d+[ .-])\d+(?:[ .-]\d+)+"
# A match must not touch a letter, digit, `#` or `_` on either side.
PHONE = re.compile(rf"(?<![\w#])(?:(?P<plus>{PLUS_FORM})|{GROUPED_FORM})(?![\w#])")
GROUPED_DIGITS: Final = range(10, 16)


def _phone_mark(match: re.Match[str]) -> str:
    if match.group("plus") is not None:
        return PHONE_MARK
    digits = sum(1 for char in match.group(0) if char.isdigit())
    return PHONE_MARK if digits in GROUPED_DIGITS else match.group(0)


def scrub_text(text: str) -> str:
    """Replace email addresses, then phone numbers. Text without either is returned unchanged."""
    return PHONE.sub(_phone_mark, EMAIL.sub(EMAIL_MARK, text))


def scrub_fields(value: Any, fields: Collection[str]) -> Any:
    """Replace the value of every object key named in `fields`, at any depth."""
    if isinstance(value, dict):
        return {
            key: FIELD_MARK if key in fields else scrub_fields(item, fields)
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [scrub_fields(item, fields) for item in value]
    return value


def scrub_strings(value: Any) -> Any:
    """Apply `scrub_text` to every string value at any depth. Object keys are kept as they are."""
    if isinstance(value, str):
        return scrub_text(value)
    if isinstance(value, dict):
        return {key: scrub_strings(item) for key, item in value.items()}
    if isinstance(value, list):
        return [scrub_strings(item) for item in value]
    return value


def scrub_payload(value: Any, fields: Collection[str]) -> Any:
    """A tool-call argument or result: named fields first, then emails and phones in strings."""
    return scrub_strings(scrub_fields(value, fields))


def scrub_tool_call(call: ToolCall, fields: Collection[str]) -> ToolCall:
    return ToolCall(
        name=call.name,
        arguments=scrub_payload(call.arguments, fields),
        result=scrub_payload(call.result, fields),
    )


def scrub_message(message: Message, fields: Collection[str]) -> Message:
    return message.model_copy(
        update={
            "text": scrub_text(message.text),
            "tool_calls": [scrub_tool_call(call, fields) for call in message.tool_calls],
        }
    )


def scrub_trace(trace: Trace, fields: Collection[str]) -> Trace:
    """The scrubbed copy of a trace, marked `scrubbed: true`. Trace `meta` gets named fields only."""
    return trace.model_copy(
        update={
            "messages": [scrub_message(message, fields) for message in trace.messages],
            "meta": None if trace.meta is None else scrub_fields(trace.meta, fields),
            "scrubbed": True,
        }
    )


def placeholder_counts(messages: Sequence[Message]) -> dict[str, int]:
    """How often each scrub placeholder appears in the message texts, for those that appear."""
    counts = {
        mark: sum(message.text.count(mark) for message in messages)
        for mark in (EMAIL_MARK, PHONE_MARK, FIELD_MARK)
    }
    return {mark: count for mark, count in counts.items() if count}
