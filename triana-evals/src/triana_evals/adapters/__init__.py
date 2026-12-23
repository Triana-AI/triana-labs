"""Import adapters (SPEC section 8): one module per export format, each path -> traces, no writing."""

from __future__ import annotations

from typing import Any

from pydantic import ValidationError

from triana_evals.formats import SCHEMA, InputError, Trace, describe_validation_error


def build_trace(
    trace_id: str,
    messages: list[dict[str, Any]],
    source: str,
    meta: dict[str, Any] | None,
    where: str,
) -> Trace:
    """Validate one unscrubbed trace; raise InputError naming `where` when its shape is wrong."""
    data = {
        "schema": SCHEMA,
        "id": trace_id,
        "messages": messages,
        "source": source,
        "scrubbed": False,
        "meta": meta,
    }
    try:
        return Trace.model_validate(data)
    except ValidationError as exc:
        raise InputError(f"{where}: {describe_validation_error(exc)}") from exc
