"""The `tau2` adapter: `tasks/<n>/attempts/<attempt>/tau2-results.json` (SPEC sections 8 and 10).

Unknown fields on simulations, messages and tool calls are ignored. The file's `info` block, which
may hold endpoint settings, is never read into a trace.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Final

from triana_evals.adapters import build_trace
from triana_evals.formats import InputError, Trace, read_json_object

NAME: Final = "tau2"
RESULTS_GLOB: Final = "tasks/*/attempts/*/tau2-results.json"


def read_traces(path: Path) -> list[Trace]:
    """One unscrubbed trace per simulation, over every results file in path order."""
    if not path.is_dir():
        raise InputError(f"{path}: no such directory")
    files = sorted(p for p in path.glob(RESULTS_GLOB) if p.is_file())
    if not files:
        raise InputError(f"{path}: no {RESULTS_GLOB} files")
    source = f"{NAME}:{path}"
    return [trace for file in files for trace in read_results_file(file, source)]


def read_results_file(path: Path, source: str) -> list[Trace]:
    data = read_json_object(path)
    simulations = data.get("simulations")
    if not isinstance(simulations, list):
        raise InputError(f"{path}: simulations must be a list")
    return [
        simulation_trace(simulation, source, f"{path} simulation {i}")
        for i, simulation in enumerate(simulations)
    ]


def simulation_trace(simulation: Any, source: str, where: str) -> Trace:
    if not isinstance(simulation, dict):
        raise InputError(f"{where}: expected a JSON object")
    task_id = simulation.get("task_id")
    if not isinstance(task_id, str):
        raise InputError(f"{where}: task_id must be a string")
    trial = simulation.get("trial")
    if not isinstance(trial, int) or isinstance(trial, bool):
        raise InputError(f"{where}: trial must be an integer")
    reward = simulation_reward(simulation, where)
    messages = simulation.get("messages")
    if not isinstance(messages, list):
        raise InputError(f"{where}: messages must be a list")
    meta = {"reward": reward, "task_id": task_id}
    return build_trace(
        f"tau2-{task_id}-{trial}", fold_messages(messages, where), source, meta, where
    )


def simulation_reward(simulation: dict[str, Any], where: str) -> float:
    info = simulation.get("reward_info")
    if not isinstance(info, dict):
        raise InputError(f"{where}: reward_info must be an object")
    reward = info.get("reward")
    if not isinstance(reward, int | float) or isinstance(reward, bool):
        raise InputError(f"{where}: reward_info.reward must be a number")
    return float(reward)


def fold_messages(messages: list[Any], where: str) -> list[dict[str, Any]]:
    """Trace messages, with each `tool` message folded into the result of the call it answers."""
    out: list[dict[str, Any]] = []
    calls: dict[str, dict[str, Any]] = {}
    answered: set[str] = set()
    for i, message in enumerate(messages):
        at = f"{where} message {i}"
        if not isinstance(message, dict):
            raise InputError(f"{at}: expected a JSON object")
        text = message_text(message, at)
        if message.get("role") == "tool":
            answer_call(message, text, calls, answered, at)
            continue
        raw_calls = message.get("tool_calls")
        if raw_calls is None:
            raw_calls = []
        if not isinstance(raw_calls, list):
            raise InputError(f"{at}: tool_calls must be a list or null")
        tool_calls = [convert_call(call, calls, at) for call in raw_calls]
        out.append({"role": message.get("role"), "text": text, "tool_calls": tool_calls})
    return out


def message_text(message: dict[str, Any], where: str) -> str:
    content = message.get("content")
    if content is None:
        return ""
    if not isinstance(content, str):
        raise InputError(f"{where}: content must be a string or null")
    return content


def convert_call(call: Any, calls: dict[str, dict[str, Any]], where: str) -> dict[str, Any]:
    """A trace tool call; registers it under its id so a later `tool` message can answer it."""
    if not isinstance(call, dict):
        raise InputError(f"{where}: a tool call must be a JSON object")
    call_id = call.get("id")
    if not isinstance(call_id, str):
        raise InputError(f"{where}: a tool call needs a string id")
    if call_id in calls:
        raise InputError(f"{where}: tool call id {call_id!r} is used twice")
    converted = {"name": call.get("name"), "arguments": call.get("arguments"), "result": None}
    calls[call_id] = converted
    return converted


def answer_call(
    message: dict[str, Any],
    text: str,
    calls: dict[str, dict[str, Any]],
    answered: set[str],
    where: str,
) -> None:
    """Fold a `tool` message's content, as a plain string, into the earlier call with its id."""
    call_id = message.get("id")
    if not isinstance(call_id, str) or call_id not in calls:
        raise InputError(f"{where}: tool message {call_id!r} answers no earlier tool call")
    if call_id in answered:
        raise InputError(f"{where}: tool call {call_id!r} is answered twice")
    answered.add(call_id)
    calls[call_id]["result"] = text
