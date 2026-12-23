"""Personal-data scrub for imported traces (SPEC section 8). Pure functions, no I/O."""

from __future__ import annotations

import re
from collections.abc import Collection
from typing import Any, Final

from triana_evals.formats import Message, ToolCall, Trace

EMAIL_MARK: Final = "[email]"
PHONE_MARK: Final = "[phone]"
FIELD_MARK: Final = "[scrubbed]"

EMAIL = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)+")
# 7 or more digits; between two digits at most two of: space, dash, dot, parenthesis.
# An optional leading `+` and an optional opening parenthesis before the first digit.
PHONE = re.compile(r"\+?\(?\d(?:[ .()-]{0,2}\d){6,}")


def scrub_text(text: str) -> str:
    """Replace email addresses, then phone numbers. Text without either is returned unchanged."""
    return PHONE.sub(PHONE_MARK, EMAIL.sub(EMAIL_MARK, text))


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
