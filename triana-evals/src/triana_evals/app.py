"""`app` (SPEC section 16.2): the dashboard served live from a local, read-only web server.

Standard library only. The server binds to 127.0.0.1, answers `GET /` with the app page (no
embedded data), `GET /api/data` with the data object built from the suite directories at the
time of the request, and `GET /api/run` and `GET /api/trial` with one eval run or one trial
(SPEC section 17, built by `drilldown`). Every other path is 404 and every other method 405.
Before any of that, a request whose `Host` is not this server's loopback address is 403
(SPEC section 17.1). Nothing is written.
"""

from __future__ import annotations

import json
import sys
import webbrowser
from collections.abc import Callable
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Final
from urllib.parse import parse_qsl, urlsplit

from triana_evals import dashboard, drilldown
from triana_evals.dashboard import SetSource
from triana_evals.formats import InputError

HOST: Final = "127.0.0.1"
DEFAULT_PORT: Final = 8765
MAX_DISCARDED_BODY: Final = 1 << 20


class AppServer(ThreadingHTTPServer):
    """Refuses a port another socket holds instead of sharing it."""

    allow_reuse_address = False
    allow_reuse_port = False
    daemon_threads = True

    def __init__(self, port: int, sources: list[SetSource], title: str) -> None:
        self.sources = sources
        self.title = title
        self.page = dashboard.page(None).encode("utf-8")
        super().__init__((HOST, port), AppHandler)


class AppHandler(BaseHTTPRequestHandler):
    server: AppServer
    server_version = "triana-evals"

    def host_ok(self) -> bool:
        """Exactly one `Host` header naming this server's loopback address and port."""
        hosts = self.headers.get_all("Host") or []
        port = self.server.server_address[1]
        return len(hosts) == 1 and hosts[0] in (f"{HOST}:{port}", f"localhost:{port}")

    def do_GET(self) -> None:
        if not self.host_ok():
            self.refuse_host()
            return
        parts = urlsplit(self.path)
        if parts.path == "/":
            self.reply(HTTPStatus.OK, "text/html; charset=utf-8", self.server.page)
        elif parts.path == "/api/data":
            self.send_data()
        elif parts.path == "/api/run":
            self.send_drill(drilldown.run_reply, parts.query)
        elif parts.path == "/api/trial":
            self.send_drill(drilldown.trial_reply, parts.query)
        else:
            self.reply_json(HTTPStatus.NOT_FOUND, {"error": "not found"})

    def send_drill(
        self,
        build: Callable[[list[SetSource], list[tuple[str, str]]], dict[str, Any]],
        query: str,
    ) -> None:
        pairs = parse_qsl(query, keep_blank_values=True)
        try:
            body = build(self.server.sources, pairs)
        except drilldown.DrillError as exc:
            self.reply_json(exc.status, {"error": exc.message})
            return
        except (InputError, OSError) as exc:
            self.reply_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})
            return
        self.reply_json(HTTPStatus.OK, body)

    def send_data(self) -> None:
        try:
            data = dashboard.build_data(self.server.sources, self.server.title)
        except (InputError, OSError) as exc:
            self.reply_json(HTTPStatus.INTERNAL_SERVER_ERROR, {"error": str(exc)})
            return
        self.reply_json(HTTPStatus.OK, data)

    def refuse_host(self) -> None:
        self.drop_body()
        self.reply_json(HTTPStatus.FORBIDDEN, {"error": "bad host"})

    def refuse(self) -> None:
        """Any method but GET: 403 for a foreign host as for GET, else 405."""
        if not self.host_ok():
            self.refuse_host()
            return
        self.drop_body()
        self.reply_json(HTTPStatus.METHOD_NOT_ALLOWED, {"error": "only GET is allowed"})

    def drop_body(self) -> None:
        """Read and drop a request body so the reply is not cut off, then close the connection."""
        length = self.headers.get("Content-Length")
        if length and length.isdigit():
            self.rfile.read(min(int(length), MAX_DISCARDED_BODY))
        self.close_connection = True

    do_POST = do_PUT = do_DELETE = do_PATCH = do_HEAD = do_OPTIONS = do_TRACE = refuse
    do_CONNECT = refuse

    def reply_json(self, status: HTTPStatus, body: dict[str, Any]) -> None:
        text = json.dumps(body, sort_keys=True, ensure_ascii=False)
        self.reply(status, "application/json; charset=utf-8", text.encode("utf-8"))

    def reply(self, status: HTTPStatus, content_type: str, body: bytes) -> None:
        self.send_response(status)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if status == HTTPStatus.METHOD_NOT_ALLOWED:
            self.send_header("Allow", "GET")
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def log_message(self, format: str, *args: Any) -> None:
        """Quiet: the app prints only its address."""


def serve(sources: list[SetSource], title: str, port: int, *, open_browser: bool) -> None:
    """Check every suite once (a bad coverage file fails here, before serving), bind, print the
    address, open it, and serve until interrupted."""
    if not 0 <= port <= 65535:
        raise InputError(f"--port must be between 0 and 65535, got {port}")
    dashboard.build_data(sources, title)
    try:
        server = AppServer(port, sources, title)
    except OSError as exc:
        raise InputError(f"cannot listen on {HOST}:{port}: {exc.strerror or exc}") from exc
    with server:
        address = f"http://{HOST}:{server.server_address[1]}/"
        print(f"triana-evals app: {address}", flush=True)
        if open_browser:
            try:
                webbrowser.open(address)
            except webbrowser.Error as exc:
                print(f"could not open a browser: {exc}", file=sys.stderr)
        try:
            server.serve_forever()
        except KeyboardInterrupt:
            pass
