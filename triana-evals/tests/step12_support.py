"""Helpers shared by the step 12 tests (SPEC section 16). Not a test module.

`App` starts the real `app` command as a subprocess on a system-chosen port. Every wait has a
timeout so a hang cannot stall the suite.
"""

from __future__ import annotations

import json
import queue
import re
import signal
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Self

from conftest import make_task, seed_tasks, write_json

START_TIMEOUT = 30
LINE_RE = re.compile(r"^triana-evals app: http://127\.0\.0\.1:(\d+)/$")
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def app_args(*args: str | Path) -> list[str]:
    return [sys.executable, "-m", "triana_evals", "app", *[str(a) for a in args]]


class Reply:
    def __init__(self, status: int, headers: Any, body: bytes) -> None:
        self.status = status
        self.headers = headers
        self.body = body

    @property
    def text(self) -> str:
        return self.body.decode("utf-8")

    def json(self) -> Any:
        return json.loads(self.body)


def http(url: str, *, method: str = "GET", data: bytes | None = None) -> Reply:
    req = urllib.request.Request(url, data=data, method=method)
    try:
        with _OPENER.open(req, timeout=20) as resp:
            return Reply(resp.status, resp.headers, resp.read())
    except urllib.error.HTTPError as err:
        return Reply(err.code, err.headers, err.read())


class App:
    """The running `app` command. Use as a context manager so it is always stopped."""

    def __init__(self, *args: str | Path) -> None:
        self.proc = subprocess.Popen(
            app_args(*args, "--port", "0", "--no-open"),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        self.lines: queue.Queue[str] = queue.Queue()
        self.err: list[str] = []
        assert self.proc.stdout is not None and self.proc.stderr is not None
        threading.Thread(target=self._pump, args=(self.proc.stdout,), daemon=True).start()
        threading.Thread(target=self._drain, args=(self.proc.stderr,), daemon=True).start()
        self.port = 0
        self.base = ""

    def _pump(self, stream: Any) -> None:
        for line in stream:
            self.lines.put(line.rstrip("\n"))
        self.lines.put("")

    def _drain(self, stream: Any) -> None:
        for line in stream:
            self.err.append(line)

    def wait_for_address(self) -> Self:
        try:
            line = self.lines.get(timeout=START_TIMEOUT)
        except queue.Empty:
            raise AssertionError("app printed no address in time") from None
        found = LINE_RE.match(line)
        assert found, f"unexpected first line {line!r}; stderr: {''.join(self.err)}"
        self.port = int(found.group(1))
        assert self.port > 0
        self.base = f"http://127.0.0.1:{self.port}"
        return self

    def get(self, path: str) -> Reply:
        return http(self.base + path)

    def stop(self) -> None:
        if self.proc.poll() is None:
            self.proc.kill()
        self.proc.wait(timeout=10)

    def __enter__(self) -> Self:
        try:
            return self.wait_for_address()
        except BaseException:
            self.stop()
            raise

    def __exit__(self, *exc: object) -> None:
        self.stop()


def interrupt(app: App) -> int:
    app.proc.send_signal(signal.SIGINT)
    return app.proc.wait(timeout=15)


def app_exit(*args: str | Path) -> tuple[int, str]:
    """Run `app` with the given arguments, expecting it to exit by itself (no server wanted)."""
    proc = subprocess.Popen(
        app_args(*args), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True
    )
    try:
        out, err = proc.communicate(timeout=30)
    except subprocess.TimeoutExpired:
        proc.kill()
        proc.communicate()
        raise AssertionError(f"app did not exit for arguments {args}") from None
    return proc.returncode, out + err


# ------------------------------------------------------------ workspace and coverage files


def config_file(path: Path, agents: list[dict[str, Any]], *, title: str | None = None) -> Path:
    body: dict[str, Any] = {"schema": "triana-evals/1", "agents": agents}
    if title is not None:
        body["title"] = title
    return write_json(path, body)


def agent_entry(name: str, **suites: str | Path) -> dict[str, Any]:
    return {"name": name, "suites": [{"name": n, "dir": str(d)} for n, d in suites.items()]}


def coverage_file(set_dir: Path, categories: list[dict[str, Any]]) -> Path:
    return write_json(
        set_dir / "coverage.json", {"schema": "triana-evals/1", "categories": categories}
    )


def build_coverage_suite(base: Path) -> Path:
    """Active tasks a (billing), b (refunds, shipping), a held-out task h (legal); r is retired."""
    from conftest import cli

    set_dir = base / "cov"
    work = base / "cov-inputs"
    set_dir.mkdir(parents=True)
    work.mkdir()
    seed_tasks(
        set_dir,
        work,
        make_task("a", tags=["billing"]),
        make_task("b", tags=["refunds", "shipping"]),
        make_task("zzcovheld", split="held_out", tags=["legal"]),
        make_task("r", tags=["retiredtag"]),
    )
    retired = cli("tasks", "retire", "r", "--reason", "gone", "--set", set_dir)
    assert retired.returncode == 0, retired.stderr
    return set_dir


COVERAGE_CATEGORIES: list[dict[str, Any]] = [
    {"name": "Billing", "tags": ["billing"]},
    {"name": "Mixed", "tags": ["billing", "refunds"]},
    {"name": "Shipping and misc", "tags": ["shipping", "nosuchtag"]},
    {"name": "Legal", "tags": ["legal"]},
    {"name": "Gone", "tags": ["retiredtag"]},
    {"name": "Nothing", "tags": ["nosuchtag2"]},
]
EXPECTED_COVERAGE = {
    "covered": 4,
    "total": 6,
    "categories": [
        {"name": "Billing", "tasks": 1},
        {"name": "Mixed", "tasks": 2},
        {"name": "Shipping and misc", "tasks": 1},
        {"name": "Legal", "tasks": 1},
        {"name": "Gone", "tasks": 0},
        {"name": "Nothing", "tasks": 0},
    ],
}
