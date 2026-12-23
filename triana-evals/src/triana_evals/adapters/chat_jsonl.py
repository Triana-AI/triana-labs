"""The `chat-jsonl` adapter: one conversation per line (SPEC sections 8 and 10)."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Final

from triana_evals.adapters import build_trace
from triana_evals.formats import InputError, Trace, parse_json_text, read_text

NAME: Final = "chat-jsonl"
ROW_KEYS: Final = frozenset({"id", "messages", "meta"})
MESSAGE_KEYS: Final = frozenset({"role", "content", "text", "tool_calls", "time"})


def read_traces(path: Path) -> list[Trace]:
    """One unscrubbed trace per non-blank line. A missing id becomes `line-<n>`, counted from 1."""
    if not path.is_file():
        raise InputError(f"{path}: no such file")
    traces = []
    # Split on "\n" only: str.splitlines would also split inside a line on U+2028 and friends.
    for number, line in enumerate(read_text(path).split("\n"), start=1):
        if not line.strip():
            continue
        where = f"{path} line {number}"
        traces.append(parse_row(parse_json_text(line, where), number, f"{NAME}:{path}", where))
    return traces


def parse_row(row: Any, number: int, source: str, where: str) -> Trace:
    if not isinstance(row, dict):
        raise InputError(f"{where}: expected a JSON object")
    unknown = sorted(set(row) - ROW_KEYS)
    if unknown:
        raise InputError(f"{where}: unknown field(s): {', '.join(unknown)}")
    trace_id = row.get("id", f"line-{number}")
    if not isinstance(trace_id, str):
        raise InputError(f"{where}: id must be a string")
    if "messages" not in row:
        raise InputError(f"{where}: messages is required")
    messages = row["messages"]
    if not isinstance(messages, list):
        raise InputError(f"{where}: messages must be a list")
    meta = row.get("meta")
    if "meta" in row and not isinstance(meta, dict):
        raise InputError(f"{where}: meta must be an object")
    converted = [
        convert_message(message, f"{where} message {i}") for i, message in enumerate(messages)
    ]
    return build_trace(trace_id, converted, source, meta, where)


def convert_message(message: Any, where: str) -> dict[str, Any]:
    """Rename `content` to `text`; the rest is validated as a trace Message."""
    if not isinstance(message, dict):
        raise InputError(f"{where}: expected a JSON object")
    unknown = sorted(set(message) - MESSAGE_KEYS)
    if unknown:
        raise InputError(f"{where}: unknown field(s): {', '.join(unknown)}")
    if "content" in message and "text" in message:
        raise InputError(f"{where}: has both content and text")
    if "content" not in message and "text" not in message:
        raise InputError(f"{where}: needs content or text")
    converted = {key: value for key, value in message.items() if key != "content"}
    if "content" in message:
        converted["text"] = message["content"]
    return converted
