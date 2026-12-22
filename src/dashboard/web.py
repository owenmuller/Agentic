"""The dashboard's web process, on its Unix socket (or, for tests and a hand
run, 127.0.0.1 only).

GET and HEAD serve the pages (``pages.PAGES``), one read-only JSON probe for
live updates (``API_DIGEST``), the identity probe ``/whoami`` and the action
PREVIEW ``/action`` (it renders what an action would do and changes
nothing). The one POST route, ``/action/confirm`` (human rulings
2026-12-10, items 7-9; steps 5b-5c), writes one signed request file into the
queue and executes NOTHING: the fixer, a separate user, re-checks it and
acts. Every other method is 405; no file is served by path; query
parameters are whitelisted by name and shape. Settings (stage 5) keeps its
three choices in one cookie in the browser (``dashboard.prefs``): a GET of
``/settings`` with a whitelisted choice sets it, and the server writes
nothing. The old Digest's address redirects to the Inbox.

A POST is accepted only from the pinned owner through the Unix socket (the
Tailscale identity, ``dashboard.identity``), from the dashboard's own page
(the pinned Origin), in the session the preview was rendered for (the CSRF
token), within 5 minutes of the preview, for an action and parameter on the
allowlist; a high-risk action also needs the account name typed, a reason
and a 6-digit code, which only the fixer can check.
"""
from __future__ import annotations

import json
import re
import socketserver
import sys
import threading
import traceback
from datetime import datetime, timezone
from decimal import Decimal
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Optional
from urllib.parse import parse_qs, urlsplit

from dashboard import actions, identity, investigations, pages, prefs, shell, views

LOOPBACK = ("127.0.0.1", "::1", "localhost")
#: the live-update probe: when the feed was written, and the red count
API_DIGEST = "/api/digest"
#: the identity probe (step 5a): what Tailscale says about this request
WHOAMI = "/whoami"
#: an action's preview (GET, renders only) and its confirmation (the one POST)
PREVIEW, CONFIRM = "/action", "/action/confirm"
#: Settings (stage 5): a GET there with a choice sets the browser's preference cookie
SETTINGS = "/settings"
#: retired addresses, answered with a permanent redirect (the old Digest's parts moved, stage 5)
MOVED = {"/digest": "/inbox"}
MAX_FORM_BYTES = 8192
#: query parameters a page may receive, and the shape each must have
PARAMS = {
    "day": re.compile(r"^\d{4}-\d{2}-\d{2}$"),
    "from": re.compile(r"^\d{4}-\d{2}-\d{2}$"),
    "to": re.compile(r"^\d{4}-\d{2}-\d{2}$"),
    "setup": re.compile(r"^[a-z_]{1,40}$"),
    "instrument": re.compile(r"^[a-z_]{1,20}$"),
    "range": re.compile(r"^(all|3m|1m|1w|1d)$"),
    "acct": re.compile(r"^(live|ai|all)$"),
    "month": re.compile(r"^\d{4}-\d{2}$"),
    "channel": re.compile(r"^(urgent|reports|data|failed)?$"),
    # a case file's folder name (lab.library.folder), or a request id: never a path
    "id": re.compile(r"^[A-Za-z0-9_][A-Za-z0-9._-]{0,79}$"),
    "show": re.compile(r"^(all|open|won|lost|live|ideas|main|trades)$"),
    "format": re.compile(r"^text$"),
    # an action's preview: the allowlist checks the values themselves
    "do": re.compile(r"^[a-z]{1,20}$"),
    "unit": re.compile(r"^[a-z0-9-]{1,60}\.service$"),
    "account": re.compile(r"^[a-z-]{1,20}$"),
    "limit": re.compile(r"^[a-z-]{1,20}\.[a-z_]{1,30}$"),
    "value": re.compile(r"^\d{1,2}(\.\d{1,2})?$"),
    # step 6a: one red Inbox item, for the investigator
    "incident": investigations.KEY_RE,
    # human ruling 2026-12-22: one red strategy card, to mark as seen
    "strategy": actions.STRATEGY_RE,
    # step 6c: a proposed fix (its report id) and the exact commit to deploy
    "fix": investigations.ID_RE,
    "commit": actions.SHA_RE,
    # stage 5: Settings' appearance (account and range reuse "acct" and "range")
    "look": re.compile(r"^(auto|light|dark)$"),
}
#: the time a page is rendered at (tests pin it)
CLOCK = lambda: datetime.now(timezone.utc)  # noqa: E731
HEADERS = {
    "Content-Security-Policy": "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; "
                               "img-src 'self' data:; connect-src 'self'; manifest-src 'self'; form-action 'self'; "
                               "base-uri 'none'; "
                               "frame-ancestors 'none'",
    "X-Content-Type-Options": "nosniff",
    # same-origin, not no-referrer: a same-origin POST must carry its Origin
    # (under no-referrer a browser sends "Origin: null"); nothing leaves the site
    "Referrer-Policy": "same-origin",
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


def action_params(action: str, source: dict) -> dict:
    """The parameters ``action`` takes, read from a query or a form."""
    return {name: str(source.get(name, "")) for name in actions.param_names(action)}


def tighter_problem(action: str, params: dict) -> Optional[str]:
    """A tightening must be below the limit's value NOW (the executor checks
    it again when it acts)."""
    if action != "tighten":
        return None
    spec = actions.LIMITS[params["limit"]]
    now = actions.current_pct(params["limit"])
    if now is None:
        return f"The {spec.label}'s current value could not be read from config/{spec.file}."
    if Decimal(params["value"]) >= now:
        return f"Not a tightening: the {spec.label} is {now}% now. Loosening is a laptop ruling."
    return None


def deploy_problem(action: str, params: dict) -> Optional[str]:
    """A deploy needs a proposed fix at this exact commit whose tests passed
    and that touches nothing the laptop must review (the executor checks it
    all again from git when it acts)."""
    if action != "deploy":
        return None
    return investigations.deploy_problem(investigations.read_fix(params["fix"]), params["commit"])


class Handler(BaseHTTPRequestHandler):
    server_version = "dashboard"
    sys_version = ""
    sources: views.Sources
    #: how requests reach this handler: identity.SOCKET (tailscaled) or PORT
    transport = identity.PORT
    owner_file = identity.OWNER_FILE
    key_file = actions.KEY_FILE
    origin_file = actions.ORIGIN_FILE
    queue = actions.QUEUE

    def address_string(self) -> str:
        return "unix" if self.transport == identity.SOCKET else super().address_string()

    def who_is_asking(self) -> identity.Identity:
        return identity.Identity(self.transport, tuple(self.headers.get_all(identity.LOGIN_HEADER) or ()),
                                 tuple(self.headers.get_all(identity.NAME_HEADER) or ()),
                                 identity.read_owner(self.owner_file))

    def _session(self) -> Optional[str]:
        try:
            jar = SimpleCookie(self.headers.get("Cookie") or "")
        except CookieError:
            return None
        morsel = jar.get(actions.SESSION_COOKIE)
        value = morsel.value if morsel else ""
        return value if actions.SESSION_RE.match(value) else None

    def _prefs(self) -> prefs.Prefs:
        """Settings, from the browser's own cookie (stage 5); the defaults
        when there is none or it is not three whitelisted words."""
        if getattr(self, "_chosen", None) is not None:
            return self._chosen
        try:
            jar = SimpleCookie(self.headers.get("Cookie") or "")
        except CookieError:
            return prefs.Prefs()
        morsel = jar.get(prefs.COOKIE)
        return prefs.parse(morsel.value if morsel else "")

    @staticmethod
    def _cookie(session: str) -> dict:
        return {"Set-Cookie": f"{actions.SESSION_COOKIE}={session}; Path=/; Secure; HttpOnly; SameSite=Strict; "
                              "Max-Age=43200"}

    def _send(self, status: int, body: bytes, content_type: str = "text/html; charset=utf-8",
              head: bool = False, extra: Optional[dict] = None) -> None:
        if content_type.startswith("text/html") and body.startswith(b"<!DOCTYPE html>"):
            body = prefs.apply_look(body.decode("utf-8"), self._prefs().look).encode("utf-8")
        self.send_response(status)
        for k, v in {**HEADERS, **(extra or {})}.items():
            self.send_header(k, v)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        if not head and body:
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
        if parts.path == PREVIEW:
            self._preview(clean_query(parts.query), head)
            return
        if parts.path in shell.STATIC:
            # the home-screen app's manifest and icon: bytes made in code, never a file read by path
            kind, make = shell.STATIC[parts.path]
            self._send(200, make(), kind, head, extra={"Cache-Control": "max-age=86400"})
            return
        if parts.path in MOVED:
            self._send(301, b"", "text/plain; charset=utf-8", head, extra={"Location": MOVED[parts.path]})
            return
        page = pages.PAGES.get(parts.path)
        if page is None:
            self._send(404, b"not found", "text/plain; charset=utf-8", head)
            return
        q = clean_query(parts.query)
        mine, extra = self._prefs(), {}
        if parts.path == SETTINGS:
            # a tap on a choice: the browser keeps it; the server writes nothing
            chosen = prefs.choose(mine, q)
            if chosen != mine:
                extra = {"Set-Cookie": prefs.cookie(chosen)}
                self._chosen = mine = chosen
        q["_prefs"] = mine                       # never from the address: "_prefs" is no parameter name
        try:
            html = page(self.sources, q, CLOCK())
        except Exception:  # noqa: BLE001 - one page's failure is that page's 500, never a crash
            traceback.print_exc(file=sys.stderr)
            self._send(500, b"this page failed; the error is in the unit's journal", "text/plain; charset=utf-8", head)
            return
        self._send(200, html.encode("utf-8"), head=head, extra=extra)

    # -- the action preview (GET: renders, changes nothing) ------------------------------------

    def _preview(self, q: dict, head: bool) -> None:
        now = CLOCK()
        who = self.who_is_asking()
        ok, why = who.check()
        action = q.get("do", "")
        params = action_params(action, q)
        session = self._session()
        extra = {}
        if session is None:
            session = actions.new_session()
            extra = self._cookie(session)
        key = actions.read_key(self.key_file)
        if ok and key is not None and action == "tighten" and "value" not in q and q.get("limit") in actions.LIMITS:
            # the first step: the limit now, and a field for the new value (a GET form back here)
            html = pages.limit_entry(self.sources, q["limit"], now)
            self._send(200, html.encode("utf-8"), head=head, extra=extra)
            return
        problem = (why if not ok else
                   "The action key is not installed on the server (/etc/agentic-dashboard/queue.key)."
                   if key is None else actions.validate(action, params) or tighter_problem(action, params)
                   or deploy_problem(action, params))
        form = None
        if problem is None:
            expires = int(now.timestamp()) + actions.EXPIRY_SECONDS
            form = {"csrf": actions.csrf_token(key, session), "expires": str(expires),
                    "token": actions.preview_token(key, session, action, params, expires)}
        try:
            html = pages.action_preview(self.sources, action, params, form, problem, now)
        except Exception:  # noqa: BLE001
            traceback.print_exc(file=sys.stderr)
            self._send(500, b"this page failed; the error is in the unit's journal", "text/plain; charset=utf-8", head)
            return
        self._send(200 if problem is None else 403, html.encode("utf-8"), head=head, extra=extra)

    # -- the confirmation (the one POST: one request file, nothing executed) ------------------

    def _deny(self, status: int, why: str) -> None:
        sys.stderr.write(f"{self.address_string()} POST {CONFIRM} refused: {why}\n")
        html = pages.action_refused(self.sources, why, CLOCK())
        self._send(status, html.encode("utf-8"))

    def _form(self) -> Optional[dict]:
        try:
            length = int(self.headers.get("Content-Length") or "0")
        except ValueError:
            return None
        if not 0 < length <= MAX_FORM_BYTES:
            return None
        if (self.headers.get("Content-Type") or "").split(";")[0].strip() != "application/x-www-form-urlencoded":
            return None
        try:
            raw = self.rfile.read(length).decode("utf-8")
        except (OSError, UnicodeDecodeError):
            return None
        return {k: v[0] for k, v in parse_qs(raw, keep_blank_values=True).items()}

    def _confirm(self) -> None:
        now = CLOCK()
        who = self.who_is_asking()
        ok, why = who.check()
        if not ok:
            return self._deny(403, why)
        origin = actions.read_origin(self.origin_file)
        if origin is None:
            return self._deny(403, "The dashboard's address is not pinned on the server (/etc/agentic-dashboard/origin).")
        if self.headers.get("Origin") != origin:
            return self._deny(403, "This request did not come from the dashboard's own page.")
        key = actions.read_key(self.key_file)
        if key is None:
            return self._deny(503, "The action key is not installed on the server (/etc/agentic-dashboard/queue.key).")
        form = self._form()
        if form is None:
            return self._deny(400, "The form could not be read.")
        session = self._session()
        if session is None or not actions.same(form.get("csrf", ""), actions.csrf_token(key, session)):
            return self._deny(403, "This form belongs to another session: open the action again.")
        action = form.get("do", "")
        params = action_params(action, form)
        problem = actions.validate(action, params)
        if problem is not None:
            return self._deny(400, problem)
        problem = tighter_problem(action, params) or deploy_problem(action, params)
        if problem is not None:
            return self._deny(400, problem)
        try:
            expires = int(form.get("expires", ""))
        except ValueError:
            return self._deny(400, "The form could not be read.")
        if not actions.same(form.get("token", ""), actions.preview_token(key, session, action, params, expires)):
            return self._deny(403, "This form was not issued for this action: open the action again.")
        if expires < now.timestamp():
            return self._deny(403, "This preview has expired (5 minutes): open the action again.")
        typed, reason, code = form.get("typed", ""), form.get("reason", ""), form.get("code", "")
        if actions.high_risk(action):
            name = actions.confirm_name(action, params)
            if typed.strip() != name:
                return self._deny(400, f"Type the account name exactly: {name}")
            if not actions.reason_ok(reason):
                return self._deny(400, f"Give a reason of {actions.REASON_MIN} to {actions.REASON_MAX} characters.")
            if not actions.CODE_RE.match(code.strip()):
                return self._deny(400, "Enter the 6-digit code from your authenticator.")
        elif action in actions.NOTE_ACTIONS:
            # step 6a: the note (a reply is required) rides in the request's reason field
            typed = code = ""
            if not investigations.note_ok(reason, actions.NOTE_ACTIONS[action]):
                return self._deny(400, f"Write {investigations.NOTE_MIN} to {investigations.NOTE_MAX} characters"
                                  + (" for the investigator." if actions.NOTE_ACTIONS[action] else
                                     ", or leave the note empty."))
            reason = reason.strip()
        else:
            typed = reason = code = ""
        request = actions.build_request(key, action=action, params=params, login=who.logins[0],
                                        now=now.timestamp(), typed=typed, reason=reason, code=code)
        try:
            actions.write_request(request, self.queue)
        except OSError as error:
            return self._deny(503, f"The request could not be queued ({type(error).__name__}).")
        sys.stderr.write(f"{self.address_string()} POST {CONFIRM} queued {request['id']} {action} "
                         f"{next(iter(params.values()))}\n")
        self._send(303, b"", "text/plain; charset=utf-8", extra={"Location": f"/actions?id={request['id']}"})

    def do_GET(self) -> None:  # noqa: N802
        self._page(head=False)

    def do_HEAD(self) -> None:  # noqa: N802
        self._page(head=True)

    def do_POST(self) -> None:  # noqa: N802
        if urlsplit(self.path).path == CONFIRM:
            try:
                self._confirm()
            except (BrokenPipeError, ConnectionResetError):
                return                                     # the phone left; /actions shows what was queued
            except Exception:  # noqa: BLE001
                traceback.print_exc(file=sys.stderr)
                self._send(500, b"this request failed: open /actions to see whether it was queued",
                           "text/plain; charset=utf-8")
            return
        self._refuse()

    def _refuse(self) -> None:
        self._send(405, b"GET and HEAD only (the one POST is the action confirmation)", "text/plain; charset=utf-8",
                   extra={"Allow": "GET, HEAD"})

    do_PUT = do_PATCH = do_DELETE = do_OPTIONS = do_TRACE = do_CONNECT = _refuse  # noqa: N815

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


def make_unix_server(sources: views.Sources, path: Path, owner_file: Path = identity.OWNER_FILE, **paths):
    """The production server: a Unix socket only ``tailscaled`` (root) and the
    ``dashboard`` user can open (the unit's RuntimeDirectory is 0750 and its
    umask 0077), so the identity headers on it come from Tailscale alone.
    The socket's directory is removed whenever the unit stops, so no stale
    socket is ever left for this process to remove. ``paths`` (tests only):
    ``key_file``, ``origin_file``, ``queue``."""
    path = Path(path)
    if not path.is_absolute():
        raise ValueError(f"the socket path must be absolute (got {str(path)!r})")
    unknown = set(paths) - {"key_file", "origin_file", "queue"}
    if unknown:
        raise TypeError(f"unknown paths: {sorted(unknown)}")

    class _Server(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
        daemon_threads = True

    handler = type("SocketHandler", (Handler,), {"sources": sources, "transport": identity.SOCKET,
                                                 "owner_file": owner_file, **paths})
    return _Server(str(path), handler)


def serve(root: Path, feed: Path, host: str = "127.0.0.1", port: int = 8050, unix: Optional[str] = None) -> None:
    sources = views.Sources(root, feed)
    if unix:
        server = make_unix_server(sources, Path(unix))
        print(f"dashboard on unix:{unix}", file=sys.stderr)
    else:
        server = make_server(sources, host, port)
        print(f"dashboard on http://{host}:{port}/ (identity never trusted here)", file=sys.stderr)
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
