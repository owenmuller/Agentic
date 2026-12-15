"""The dashboard's web process: GET and HEAD only, on its Unix socket (or,
for tests and a hand run, 127.0.0.1 only).

There is no route that writes, places, halts, resumes or edits anything:
the server knows its page paths (``pages.PAGES``) and one read-only JSON
probe for live updates (``API_DIGEST``), and serves nothing else (no file is
served by path; there is no static directory). Every other method is 405.
Query parameters are whitelisted by name and shape before a page sees them.
Reached from outside only through Tailscale (``tailscale serve`` on the
droplet proxies the tailnet to ``/run/dashboard/web.sock``, step 5a); no port
is opened. ``/whoami`` shows the Tailscale identity the request carried
(``dashboard.identity``), for the forged-header test (ruling 2026-12-10,
item 8); it reads headers and writes nothing.
"""
from __future__ import annotations

import json
import re
import socketserver
import sys
import threading
import traceback
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Optional
from urllib.parse import parse_qs, urlsplit

from dashboard import identity, pages, views

LOOPBACK = ("127.0.0.1", "::1", "localhost")
#: the live-update probe: when the feed was written, and the red count
API_DIGEST = "/api/digest"
#: the identity probe (step 5a): what Tailscale says about this request
WHOAMI = "/whoami"
#: query parameters a page may receive, and the shape each must have
PARAMS = {
    "day": re.compile(r"^\d{4}-\d{2}-\d{2}$"),
    "from": re.compile(r"^\d{4}-\d{2}-\d{2}$"),
    "to": re.compile(r"^\d{4}-\d{2}-\d{2}$"),
    "setup": re.compile(r"^[a-z_]{1,40}$"),
    "instrument": re.compile(r"^[a-z_]{1,20}$"),
    "range": re.compile(r"^(all|3m|1m)$"),
    "month": re.compile(r"^\d{4}-\d{2}$"),
    "channel": re.compile(r"^(urgent|reports|data|failed)?$"),
    # a case file's folder name (lab.library.folder): never a path
    "id": re.compile(r"^[A-Za-z0-9_][A-Za-z0-9._-]{0,79}$"),
    "show": re.compile(r"^(trades|ideas|main)$"),
    "format": re.compile(r"^text$"),
}
#: the time a page is rendered at (tests pin it)
CLOCK = lambda: datetime.now(timezone.utc)  # noqa: E731
HEADERS = {
    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
                               "img-src 'self' data:; connect-src 'self'; form-action 'self'; base-uri 'none'; "
                               "frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
    "X-Frame-Options": "DENY",
}


def clean_query(raw: str) -> dict:
    out = {}
    for name, values in parse_qs(raw, keep_blank_values=False).items():
        pattern = PARAMS.get(name)
        if pattern is not None and values and pattern.match(values[0]):
            out[name] = values[0]
    return out


class Handler(BaseHTTPRequestHandler):
    server_version = "dashboard"
    sys_version = ""
    sources: views.Sources
    #: how requests reach this handler: identity.SOCKET (tailscaled) or PORT
    transport = identity.PORT
    owner_file = identity.OWNER_FILE

    def address_string(self) -> str:
        return "unix" if self.transport == identity.SOCKET else super().address_string()

    def who_is_asking(self) -> identity.Identity:
        return identity.Identity(self.transport, tuple(self.headers.get_all(identity.LOGIN_HEADER) or ()),
                                 tuple(self.headers.get_all(identity.NAME_HEADER) or ()),
                                 identity.read_owner(self.owner_file))

    def _send(self, status: int, body: bytes, content_type: str = "text/html; charset=utf-8",
              head: bool = False, extra: Optional[dict] = None) -> None:
        self.send_response(status)
        for k, v in {**HEADERS, **(extra or {})}.items():
            self.send_header(k, v)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if not head:
            self.wfile.write(body)

    def _page(self, head: bool) -> None:
        parts = urlsplit(self.path)
        if parts.path == API_DIGEST:
            try:
                body = json.dumps(pages.api_digest(self.sources, CLOCK())).encode("utf-8")
            except Exception:  # noqa: BLE001
                traceback.print_exc(file=sys.stderr)
                self._send(500, b"{}", "application/json", head)
                return
            self._send(200, body, "application/json", head)
            return
        if parts.path == WHOAMI:
            who, q = self.who_is_asking(), clean_query(parts.query)
            if q.get("format") == "text":
                self._send(200, pages.whoami_text(who).encode("utf-8"), "text/plain; charset=utf-8", head)
                return
            self._send(200, pages.whoami(self.sources, who, CLOCK()).encode("utf-8"), head=head)
            return
        page = pages.PAGES.get(parts.path)
        if page is None:
            self._send(404, b"not found", "text/plain; charset=utf-8", head)
            return
        try:
            html = page(self.sources, clean_query(parts.query), CLOCK())
        except Exception:  # noqa: BLE001 - one page's failure is that page's 500, never a crash
            traceback.print_exc(file=sys.stderr)
            self._send(500, b"this page failed; the error is in the unit's journal", "text/plain; charset=utf-8", head)
            return
        self._send(200, html.encode("utf-8"), head=head)

    def do_GET(self) -> None:  # noqa: N802
        self._page(head=False)

    def do_HEAD(self) -> None:  # noqa: N802
        self._page(head=True)

    def _refuse(self) -> None:
        self._send(405, b"read-only: GET and HEAD only", "text/plain; charset=utf-8", extra={"Allow": "GET, HEAD"})

    do_POST = do_PUT = do_PATCH = do_DELETE = do_OPTIONS = do_TRACE = do_CONNECT = _refuse  # noqa: N815

    def log_message(self, format: str, *args) -> None:  # noqa: A002
        # the path and status only: never a query string's contents beyond the path
        sys.stderr.write(f"{self.address_string()} {self.command} {urlsplit(self.path).path} {args[1] if len(args) > 1 else ''}\n")


def make_server(sources: views.Sources, host: str = "127.0.0.1", port: int = 8050) -> ThreadingHTTPServer:
    if host not in LOOPBACK:
        raise ValueError(f"the dashboard binds to loopback only (got {host!r}); Tailscale serves it to the tailnet")
    handler = type("BoundHandler", (Handler,), {"sources": sources})
    server = ThreadingHTTPServer((host, port), handler)
    server.daemon_threads = True
    return server


def make_unix_server(sources: views.Sources, path: Path, owner_file: Path = identity.OWNER_FILE):
    """The production server: a Unix socket only ``tailscaled`` (root) and the
    ``dashboard`` user can open (the unit's RuntimeDirectory is 0750 and its
    umask 0077), so the identity headers on it come from Tailscale alone.
    The socket's directory is removed whenever the unit stops, so no stale
    socket is ever left for this process to remove."""
    path = Path(path)
    if not path.is_absolute():
        raise ValueError(f"the socket path must be absolute (got {str(path)!r})")

    class _Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
        daemon_threads = True

    handler = type("SocketHandler", (Handler,), {"sources": sources, "transport": identity.SOCKET,
                                                 "owner_file": owner_file})
    return _Server(str(path), handler)


def serve(root: Path, feed: Path, host: str = "127.0.0.1", port: int = 8050, unix: Optional[str] = None) -> None:
    sources = views.Sources(root, feed)
    if unix:
        server = make_unix_server(sources, Path(unix))
        print(f"dashboard on unix:{unix} (read-only)", file=sys.stderr)
    else:
        server = make_server(sources, host, port)
        print(f"dashboard on http://{host}:{port}/ (read-only)", file=sys.stderr)
    try:
        server.serve_forever()
    finally:
        server.server_close()


def serve_in_thread(sources: views.Sources, port: int = 0) -> tuple[ThreadingHTTPServer, threading.Thread]:
    """For tests: a server on an ephemeral loopback port."""
    server = make_server(sources, "127.0.0.1", port)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread
