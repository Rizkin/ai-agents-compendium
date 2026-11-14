"""Synthetic fixture site for recon CLI tests; no real network, no real text."""

from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

FIXTURE_ROOT = Path(__file__).resolve().parent / "fixtures" / "recon_site"

CONTENT_TYPES = {
    ".html": "text/html; charset=utf-8",
    ".txt": "text/plain; charset=utf-8",
    ".xml": "application/xml; charset=utf-8",
    ".json": "application/json; charset=utf-8",
}


class FixtureServer:
    def __init__(self):
        self.requests: list[dict] = []
        self.redirects = json.loads((FIXTURE_ROOT / "_redirects.json").read_text())
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):  # noqa: N802
                outer._handle(self)

            def do_HEAD(self):  # noqa: N802
                outer._handle(self)

            def do_POST(self):  # noqa: N802
                outer._handle(self)

            def log_message(self, *_args):
                return

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *_exc):
        self.httpd.shutdown()
        self.httpd.server_close()
        self.thread.join(5)

    def url(self, path):
        host, port = self.httpd.server_address[:2]
        return f"http://{host}:{port}{path}"

    def _record(self, handler, method):
        self.requests.append(
            {
                "method": method,
                "path": handler.path.split("?")[0],
                "headers": {k.lower(): v for k, v in handler.headers.items()},
            }
        )

    def _handle(self, handler):
        self._record(handler, handler.command)
        path = handler.path.split("?")[0]
        if handler.command not in ("GET", "HEAD"):
            handler.send_error(405)
            return
        if path in self.redirects:
            handler.send_response(302)
            handler.send_header("Location", self.redirects[path])
            handler.send_header("Content-Length", "0")
            handler.end_headers()
            return
        target = FIXTURE_ROOT / path.lstrip("/")
        if not target.is_file() or FIXTURE_ROOT not in target.resolve().parents:
            handler.send_error(404)
            return
        body = target.read_bytes()
        handler.send_response(200)
        handler.send_header(
            "Content-Type", CONTENT_TYPES.get(target.suffix, "application/octet-stream")
        )
        handler.send_header("Content-Length", str(len(body)))
        handler.end_headers()
        if handler.command == "GET":
            handler.wfile.write(body)
