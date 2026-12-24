"""Sockets (SPEC section 5): a shell command that reads one JSON object and prints one."""

from __future__ import annotations

import hashlib
import json
import os
import signal
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Literal, TypeVar

from pydantic import ValidationError

from triana_evals.formats import (
    InputError,
    JudgeLockFile,
    SocketRef,
    SocketResponse,
    StoredLock,
    compact_json,
    describe_validation_error,
    parse_model,
    read_json_object,
    to_data,
)

FailureReason = Literal["socket_exit", "socket_timeout", "socket_bad_json", "socket_bad_shape"]
STDERR_TAIL = 2000

R = TypeVar("R", bound=SocketResponse)


class SocketError(Exception):
    """A socket call that failed for one of the four reasons of SPEC section 5."""

    def __init__(self, reason: FailureReason, detail: str) -> None:
        super().__init__(f"{reason}: {detail}")
        self.reason: FailureReason = reason
        self.detail = detail


def identity(command: str, lock: StoredLock | None = None) -> str:
    """The first 12 hex characters of the SHA-256 of the command string, followed, when the
    judge is locked, by one newline and the canonical JSON of the stored lock (SPEC section 11)."""
    text = command if lock is None else f"{command}\n{compact_json(to_data(lock))}"
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


def socket_ref(command: str, lock: StoredLock | None = None) -> SocketRef:
    return SocketRef(command=command, identity=identity(command, lock), lock=lock)


def read_judge_lock(path: Path) -> StoredLock:
    """Validate a `--judge-lock` file and hash its prompt file, read next to the lock file."""
    lock = parse_model(JudgeLockFile, read_json_object(path), str(path))
    prompt = path.parent / lock.prompt_file
    try:
        prompt_bytes = prompt.read_bytes()
    except OSError as exc:
        raise InputError(f"{path}: cannot read prompt_file {prompt}: {exc}") from exc
    return StoredLock(
        provider=lock.provider,
        model=lock.model,
        model_version=lock.model_version,
        prompt_sha256=hashlib.sha256(prompt_bytes).hexdigest(),
        settings=lock.settings,
        upgrade_policy=lock.upgrade_policy,
    )


@dataclass(frozen=True)
class Socket:
    command: str
    timeout: float
    retries: int

    def call(self, request: dict[str, Any], response_type: type[R]) -> R:
        """Call the socket, retrying a failed attempt up to `retries` times."""
        failures = 0
        while True:
            try:
                return call_once(self.command, request, response_type, self.timeout)
            except SocketError:
                failures += 1
                if failures > self.retries:
                    raise


def call_once(command: str, request: dict[str, Any], response_type: type[R], timeout: float) -> R:
    stdout, stderr, returncode = _run(command, compact_json(request), timeout)
    if returncode != 0:
        raise SocketError("socket_exit", f"exit code {returncode}: {_tail(stderr)}")
    try:
        data = json.loads(stdout)
    except ValueError as exc:
        raise SocketError("socket_bad_json", f"output is not JSON: {exc}") from exc
    if not isinstance(data, dict):
        raise SocketError("socket_bad_json", "output is not a JSON object")
    try:
        return response_type.model_validate(data)
    except ValidationError as exc:
        raise SocketError("socket_bad_shape", describe_validation_error(exc)) from exc


def _run(command: str, payload: str, timeout: float) -> tuple[str, str, int]:
    """Run the command in its own process group so a timeout kills everything it started."""
    process = subprocess.Popen(
        command,
        shell=True,
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        start_new_session=True,
    )
    try:
        out, err = process.communicate(payload.encode("utf-8"), timeout=timeout)
    except subprocess.TimeoutExpired as exc:
        _kill_group(process)
        process.communicate()
        raise SocketError("socket_timeout", f"no answer within {timeout:g} seconds") from exc
    return (
        out.decode("utf-8", errors="replace"),
        err.decode("utf-8", errors="replace"),
        process.returncode,
    )


def _kill_group(process: subprocess.Popen[bytes]) -> None:
    try:
        os.killpg(process.pid, signal.SIGKILL)
    except ProcessLookupError:
        return


def _tail(stderr: str) -> str:
    text = stderr.strip()
    return text[-STDERR_TAIL:] if text else "(no stderr)"
