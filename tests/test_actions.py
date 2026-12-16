"""The action inbox, steps 5b-5c (human rulings 2026-12-10, items 7-9).

The path under test, end to end through the real Unix-socket server:

    preview (GET, renders only) -> confirm (the one POST: one signed request
    file, nothing executed) -> the fixer (re-checks everything, the code
    included, then restarts a failed unit or starts the executor) -> the
    executor (re-checks the fixer's order, runs the human's own command once).

Every refusal leaves the queue empty or the request undone.
"""
from __future__ import annotations

import base64
import http.client
import importlib.util
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from urllib.parse import urlencode

import pytest

from dashboard import actions, investigations, pages, views, web
from dashboard import digest as dg
from test_dashboard import DAYS, ROOT, site  # noqa: F401 - the shared fixture

OWNER = "owner@example.com"
ORIGIN = "https://agentic.example.ts.net"
LOGIN = "Tailscale-User-Login"
RFC_SECRET = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"
NOW = datetime(DAYS[-1].year, DAYS[-1].month, DAYS[-1].day, 19, 0, tzinfo=timezone.utc)


def _load(name: str, path: Path):
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module
    spec.loader.exec_module(module)
    return module


fixer = _load("fixer", ROOT / "ops" / "fixer" / "fixer.py")
execute = _load("execute_action", ROOT / "ops" / "fixer" / "execute.py")


def code_at(when: datetime) -> str:
    return fixer.totp_at(RFC_SECRET, int(when.timestamp()) // fixer.TOTP_STEP)


class Ctl:
    """A fake systemctl: unit states, and every call recorded."""

    def __init__(self, failed: tuple[str, ...] = ()):
        self.failed = set(failed)
        self.calls: list[list[str]] = []

    def __call__(self, args):
        args = list(args)
        if args[0] == "show":
            unit = args[1]
            state = "failed" if unit in self.failed else "active"
            return 0, f"LoadState=loaded\nActiveState={state}\nResult={'exit-code' if state == 'failed' else 'success'}\n" \
                      "StateChangeTimestampMonotonic=1\n"
        self.calls.append(args)
        return 0, ""


@dataclass
class Env:
    folder: Path
    sock: str
    key: Path
    origin: Path
    owner: Path
    queue: Path
    state: Path
    results: Path
    totp: Path
    sources: views.Sources

    @property
    def paths(self):
        return fixer.QueuePaths(state_dir=self.state, queue=self.queue, key=self.key, owner=self.owner,
                                totp=self.totp)

    def key_bytes(self) -> bytes:
        return actions.read_key(self.key)


@pytest.fixture
def env(site, monkeypatch):  # noqa: F811
    sources, _ = site
    monkeypatch.setattr(web, "CLOCK", lambda: NOW)
    folder = Path(tempfile.mkdtemp(prefix="act", dir="/tmp"))        # a socket path stays under 108 bytes
    key = folder / "queue.key"
    key.write_bytes(base64.b64encode(os.urandom(48)) + b"\n")
    origin = folder / "origin"
    origin.write_text(ORIGIN + "\n")
    owner = folder / "owner"
    owner.write_text(OWNER + "\n")
    queue = folder / "queue"
    queue.mkdir()
    state = folder / "state"
    results = folder / "results"
    totp = folder / "totp.key"
    totp.write_text(RFC_SECRET + "\n")
    monkeypatch.setattr(actions, "AUDIT", state / "audit.jsonl")
    monkeypatch.setattr(actions, "RESULTS", results)
    monkeypatch.setattr(actions, "QUEUE", queue)
    config = folder / "config"
    config.mkdir()
    for name in ("lab.yaml", "risk_limits.yaml"):
        shutil.copy(ROOT / "config" / name, config / name)
    monkeypatch.setattr(actions, "CONFIG", config)
    monkeypatch.setattr(investigations, "REPORTS", folder / "reports")
    sock = folder / "web.sock"
    srv = web.make_unix_server(sources, sock, owner_file=owner, key_file=key, origin_file=origin, queue=queue)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield Env(folder, str(sock), key, origin, owner, queue, state, results, totp, sources)
    srv.shutdown()
    srv.server_close()
    shutil.rmtree(folder, ignore_errors=True)


def call(sock: str, method: str, path: str, headers=(), body: bytes | None = None):
    class Conn(http.client.HTTPConnection):
        def connect(self):
            self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            self.sock.settimeout(20)
            self.sock.connect(sock)

    conn = Conn("dashboard")
    conn.putrequest(method, path)
    for name, value in headers:
        conn.putheader(name, value)
    if body is not None:
        conn.putheader("Content-Length", str(len(body)))
    conn.endheaders(body)
    response = conn.getresponse()
    text = response.read().decode("utf-8")
    out = (response.status, {k.lower(): v for k, v in response.getheaders()}, text)
    conn.close()
    return out


def preview(env: Env, query: str, login: str = OWNER):
    status, headers, html = call(env.sock, "GET", f"/action?{query}", [(LOGIN, login)] if login else [])
    session = re.search(r"dash_session=([0-9a-f]{32})", headers.get("set-cookie", ""))
    fields = dict(re.findall(r'<input type="hidden" name="(\w+)" value="([^"]*)">', html))
    return status, headers, html, session.group(1) if session else None, fields


def confirm(env: Env, session, fields: dict, *, origin=ORIGIN, login=OWNER, extra_headers=()):
    body = urlencode(fields).encode("ascii")
    headers = [("Content-Type", "application/x-www-form-urlencoded")]
    if login:
        headers.append((LOGIN, login))
    if origin:
        headers.append(("Origin", origin))
    if session:
        headers.append(("Cookie", f"dash_session={session}"))
    headers.extend(extra_headers)
    return call(env.sock, "POST", "/action/confirm", headers, body)


def halt_form(env: Env, account: str = "ladder", when: datetime = NOW):
    status, _, _, session, fields = preview(env, f"do=halt&account={account}")
    assert status == 200 and session and set(fields) == {"csrf", "do", "account", "expires", "token"}
    return session, dict(fields, typed=account, reason="phone test", code=code_at(when))


def queued(env: Env) -> list[Path]:
    return sorted(env.queue.iterdir())


# -- the preview ---------------------------------------------------------------------------------

def test_the_preview_renders_the_form_and_changes_nothing(env):
    status, headers, html, session, fields = preview(env, "do=halt&account=ladder")
    assert status == 200 and "HIGH RISK: halt ladder" in html and "Leverage ladder (paper)" in html
    assert 'autocomplete="one-time-code"' in html and 'inputmode="numeric"' in html and "Type <b>ladder</b>" in html
    cookie = headers["set-cookie"]
    assert session and "Secure" in cookie and "HttpOnly" in cookie and "SameSite=Strict" in cookie
    assert fields["do"] == "halt" and fields["account"] == "ladder"
    assert int(fields["expires"]) == int(NOW.timestamp()) + 300
    assert headers["referrer-policy"] == "same-origin" and "form-action 'self'" in headers["content-security-policy"]
    assert queued(env) == []


def test_a_restart_preview_shows_the_units_state(env):
    status, _, html, _, fields = preview(env, "do=restart&unit=agentic-weekly.service")
    assert status == 200 and "Restart agentic-weekly.service" in html and "Approve the restart" in html
    assert fields["unit"] == "agentic-weekly.service"
    assert "authenticator" not in html


@pytest.mark.parametrize("query,why", [
    ("do=halt&account=ladder", "someone other than the pinned owner"),
    ("do=launch&account=ladder", "not on the allowlist"),
    ("do=halt&account=everything", "is not an allowed account"),
    ("do=restart&unit=agentic-paper.service", "is not an allowed unit"),
    ("do=restart&unit=agentic-lab-live-mirror.service", "is not an allowed unit"),
])
def test_a_preview_that_cannot_be_asked_for_has_no_form(env, query, why):
    status, _, html, _, fields = preview(env, query, login="someone@example.com" if "pinned" in why else OWNER)
    assert status == 403 and why in html.replace("&#x27;", "'") and "<form" not in html and fields == {}


def test_a_preview_without_the_key_says_so(env):
    env.key.unlink()
    status, _, html, _, _ = preview(env, "do=halt&account=ladder")
    assert status == 403 and "queue.key" in html and "<form" not in html


def test_the_localhost_port_never_offers_a_form_or_accepts_one(site):  # noqa: F811
    sources, _ = site
    srv, _thread = web.serve_in_thread(sources)
    base = f"http://127.0.0.1:{srv.server_address[1]}"
    import urllib.error
    import urllib.request

    try:
        request = urllib.request.Request(base + "/action?do=halt&account=ladder", headers={LOGIN: OWNER})
        with pytest.raises(urllib.error.HTTPError) as got:
            urllib.request.urlopen(request, timeout=20)
        assert got.value.code == 403 and "<form" not in got.value.read().decode()
        post = urllib.request.Request(base + "/action/confirm", data=b"do=halt&account=ladder", method="POST",
                                      headers={LOGIN: OWNER, "Origin": ORIGIN,
                                               "Content-Type": "application/x-www-form-urlencoded"})
        with pytest.raises(urllib.error.HTTPError) as got:
            urllib.request.urlopen(post, timeout=20)
        assert got.value.code == 403
    finally:
        srv.shutdown()
        srv.server_close()


# -- the whole path --------------------------------------------------------------------------------

def test_halt_from_the_phone_end_to_end(env):
    session, fields = halt_form(env)
    status, headers, _ = confirm(env, session, fields)
    assert status == 303
    rid = re.fullmatch(r"/actions\?id=([0-9a-f]{32})", headers["location"]).group(1)
    [path] = queued(env)
    assert path.name == f"{rid}.json" and (path.stat().st_mode & 0o777) == 0o640
    request = json.loads(path.read_text())
    assert request["login"] == OWNER and request["params"] == {"account": "ladder"} and request["typed"] == "ladder"

    ctl = Ctl()
    [row] = fixer.process_queue(NOW + timedelta(seconds=3), env.paths, ctl)
    assert row["outcome"] == "started" and row["target"] == "ladder" and row["login"] == OWNER
    assert ctl.calls == [["start", "--no-block", f"agentic-action@{rid}.service"]]
    assert queued(env) == []
    audit = (env.state / "audit.jsonl").read_text()
    assert '"code"' not in audit and fields["code"] not in json.loads(audit.splitlines()[0])["why"]
    order = json.loads((env.state / "approved" / f"{rid}.json").read_text())
    assert order == {"id": rid, "action": "halt", "account": "ladder", "login": OWNER, "reason": "phone test",
                     "approved_at": order["approved_at"]}

    ran, alerts = [], []

    def runner(argv, **kw):
        ran.append((argv, kw["env"].get("AGENTIC_OPERATOR")))
        return subprocess.CompletedProcess(argv, 0, "halted", "")

    result = execute.run(rid, approved=env.state / "approved", results=env.results, runner=runner,
                         alert=lambda *a: alerts.append(a), fixer_uid=os.getuid())
    assert result["exit"] == 0 and len(alerts) == 1 and "halt ladder done" in alerts[0][1]
    assert ran == [([sys.executable, "-m", "lab", "halt", "ladder", "--reason",
                     f"{OWNER} via the dashboard: phone test"], None)]
    saved = (env.results / f"{rid}.json").read_text()
    again = execute.run(rid, approved=env.state / "approved", results=env.results, runner=runner,
                        alert=lambda *a: alerts.append(a), fixer_uid=os.getuid())
    assert again["exit"] == 2 and "already run" in again["output"] and len(ran) == 1
    assert (env.results / f"{rid}.json").read_text() == saved

    status, _, html = call(env.sock, "GET", f"/actions?id={rid}", [(LOGIN, OWNER)])
    assert status == 200 and "started" in html and "ran" in html and "halted" in html


def test_a_replayed_request_file_is_refused(env):
    session, fields = halt_form(env)
    assert confirm(env, session, fields)[0] == 303
    [path] = queued(env)
    copy = path.read_bytes()
    ctl = Ctl()
    fixer.process_queue(NOW, env.paths, ctl)
    path.write_bytes(copy)
    [row] = fixer.process_queue(NOW + timedelta(seconds=5), env.paths, ctl)
    assert row["outcome"] == "refused" and "replayed" in row["why"] and len(ctl.calls) == 1


def test_a_restart_needs_no_code_and_only_runs_on_a_failed_unit(env):
    _, _, _, session, fields = preview(env, "do=restart&unit=agentic-weekly.service")
    assert confirm(env, session, fields)[0] == 303
    ctl = Ctl()
    [row] = fixer.process_queue(NOW, env.paths, ctl)
    assert row["outcome"] == "refused" and "not failed now" in row["why"] and ctl.calls == []
    assert confirm(env, session, fields)[0] == 303                    # the same form, a fresh request
    ctl = Ctl(failed=("agentic-weekly.service",))
    [row] = fixer.process_queue(NOW, env.paths, ctl)
    assert row["outcome"] == "restarted" and ctl.calls == [["restart", "--no-block", "agentic-weekly.service"]]


def test_the_prep_unit_is_never_restarted_in_its_quiet_window(env):
    ten_et = datetime(NOW.year, NOW.month, NOW.day, 15, 0, tzinfo=timezone.utc)       # 10:00 ET in December
    _queue(env, action="restart", params={"unit": "agentic-lab-ai-prep.service"}, typed="", reason="", code="",
           now=ten_et)
    ctl = Ctl(failed=("agentic-lab-ai-prep.service",))
    [row] = fixer.process_queue(ten_et, env.paths, ctl)
    assert row["outcome"] == "refused" and "09:20-16:05" in row["why"] and ctl.calls == []


# -- the confirmation's refusals: nothing queued ----------------------------------------------------

@pytest.mark.parametrize("change,status,why", [
    ({"origin": None}, 403, "did not come from the dashboard"),
    ({"origin": "https://evil.example.com"}, 403, "did not come from the dashboard"),
    ({"origin": "null"}, 403, "did not come from the dashboard"),
    ({"session": None}, 403, "another session"),
    ({"session": "0" * 32}, 403, "another session"),
    ({"login": None}, 403, "carries no Tailscale login"),
    ({"login": "someone@example.com"}, 403, "someone other than the pinned owner"),
    ({"csrf": "0" * 64}, 403, "another session"),
    ({"token": "0" * 64}, 403, "not issued for this action"),
    ({"do": "resume"}, 403, "not issued for this action"),
    ({"account": "live-mirror", "typed": "live-mirror"}, 403, "not issued for this action"),
    ({"expires": None}, 400, "could not be read"),
    ({"typed": "Ladder"}, 400, "Type the account name exactly"),
    ({"reason": ""}, 400, "Give a reason"),
    ({"reason": "x" * 201}, 400, "Give a reason"),
    ({"code": ""}, 400, "6-digit code"),
    ({"code": "12345a"}, 400, "6-digit code"),
    ({"do": "launch"}, 400, "not on the allowlist"),
])
def test_a_confirmation_that_fails_any_check_queues_nothing(env, change, status, why):
    session, fields = halt_form(env)
    kw = {k: change.pop(k) for k in ("origin", "session", "login") if k in change}
    if "session" in kw:
        session = kw.pop("session")
    for name, value in change.items():
        if value is None:
            fields.pop(name, None)
        else:
            fields[name] = value
    got, _, html = confirm(env, session, fields, **kw)
    assert got == status and why in html.replace("&#x27;", "'"), html
    assert queued(env) == []


def test_an_expired_preview_queues_nothing(env, monkeypatch):
    session, fields = halt_form(env)
    monkeypatch.setattr(web, "CLOCK", lambda: NOW + timedelta(seconds=301))
    got, _, html = confirm(env, session, fields)
    assert got == 403 and "expired" in html and queued(env) == []


def test_a_form_too_large_or_of_another_type_is_not_read(env):
    session, fields = halt_form(env)
    fields["reason"] = "x" * 9000
    assert confirm(env, session, fields)[0] == 400
    session, fields = halt_form(env)
    body = json.dumps(fields).encode()
    got = call(env.sock, "POST", "/action/confirm", [("Content-Type", "application/json"), (LOGIN, OWNER),
                                                      ("Origin", ORIGIN), ("Cookie", f"dash_session={session}")],
               body)
    assert got[0] == 400 and queued(env) == []


def test_without_the_pinned_origin_nothing_is_accepted(env):
    session, fields = halt_form(env)
    env.origin.unlink()
    got, _, html = confirm(env, session, fields)
    assert got == 403 and "not pinned" in html and queued(env) == []


# -- the fixer's own checks -------------------------------------------------------------------------

def _queue(env: Env, *, action="halt", params=None, login=OWNER, code=None, typed=None, reason="phone test",
           now=NOW, tamper=None) -> dict:
    params = params or {"account": "ladder"}
    request = actions.build_request(env.key_bytes(), action=action, params=params, login=login,
                                    now=now.timestamp(), typed=typed if typed is not None else params.get("account", ""),
                                    reason=reason, code=code if code is not None else code_at(now))
    if tamper:
        tamper(request)
    actions.write_request(request, env.queue)
    return request


def _state(env: Env) -> dict:
    return json.loads((env.state / "queue_state.json").read_text())


@pytest.mark.parametrize("kw,why", [
    ({"login": "someone@example.com"}, "not the pinned owner"),
    ({"typed": "ladderx"}, "account name typed does not match"),
    ({"reason": "  "}, "reason is missing"),
    ({"params": {"account": "everything"}}, "not on the allowlist"),
    ({"action": "launch"}, "not on the allowlist"),
    ({"tamper": lambda r: r["params"].update(account="live-mirror")}, "signature does not match"),
    ({"tamper": lambda r: r.update(sig="0" * 64)}, "signature does not match"),
])
def test_the_fixer_refuses_what_the_web_should_never_have_queued(env, kw, why):
    _queue(env, **kw)
    ctl = Ctl()
    [row] = fixer.process_queue(NOW, env.paths, ctl)
    assert row["outcome"] == "refused" and why in row["why"] and ctl.calls == []
    assert not (env.state / "approved").exists() and queued(env) == []


def test_an_expired_request_and_one_from_the_future_are_refused(env):
    _queue(env, now=NOW - timedelta(seconds=301))
    _queue(env, now=NOW + timedelta(seconds=120))
    ctl = Ctl()
    rows = fixer.process_queue(NOW, env.paths, ctl)
    assert [r["outcome"] for r in rows] == ["refused", "refused"] and all("expired" in r["why"] for r in rows)
    assert ctl.calls == []


def test_a_wrong_code_is_counted_and_five_lock_high_risk_actions(env):
    ctl = Ctl()
    for i in range(5):
        _queue(env, code="000000" if code_at(NOW) != "000000" else "111111")
        [row] = fixer.process_queue(NOW + timedelta(seconds=i), env.paths, ctl)
        assert row["outcome"] == "refused" and "wrong or already-used code" in row["why"]
    assert len(_state(env)["code_fails"]) == 5
    _queue(env)                                                       # the right code, now locked out
    [row] = fixer.process_queue(NOW + timedelta(seconds=10), env.paths, ctl)
    assert row["outcome"] == "refused" and "locked for 15 minutes" in row["why"] and ctl.calls == []
    later = NOW + timedelta(seconds=920)
    _queue(env, now=later)
    [row] = fixer.process_queue(later, env.paths, ctl)
    assert row["outcome"] == "started"


def test_a_code_works_once(env):
    ctl = Ctl()
    _queue(env)
    _queue(env)
    rows = fixer.process_queue(NOW, env.paths, ctl)
    assert sorted(r["outcome"] for r in rows) == ["refused", "started"] and len(ctl.calls) == 1
    assert "already-used" in next(r["why"] for r in rows if r["outcome"] == "refused")


def test_no_authenticator_key_no_high_risk_action(env):
    env.totp.unlink()
    _queue(env)
    [row] = fixer.process_queue(NOW, env.paths, Ctl())
    assert row["outcome"] == "refused" and "authenticator key is not readable" in row["why"]


def test_the_state_is_saved_before_anything_acts(env):
    _queue(env)
    seen_at_start = []

    class Recording(Ctl):
        def __call__(self, args):
            seen_at_start.append(_state(env))
            return super().__call__(args)

    fixer.process_queue(NOW, env.paths, Recording())
    [state] = seen_at_start
    assert len(state["seen"]) == 1 and len(state["used_steps"]) == 1


def test_junk_in_the_queue_is_refused_and_removed_and_a_stale_temp_file_too(env):
    (env.queue / "notes.txt").write_text("hello")
    (env.queue / ("a" * 32 + ".json")).write_text("{not json")
    other = _queue(env)
    (env.queue / f"{other['id']}.json").rename(env.queue / ("b" * 32 + ".json"))
    stale, fresh = env.queue / ".stale.tmp", env.queue / ".fresh.tmp"
    stale.write_text("x")
    fresh.write_text("x")
    old = NOW.timestamp() - 120
    os.utime(stale, (old, old))
    os.utime(fresh, (NOW.timestamp(), NOW.timestamp()))
    rows = fixer.process_queue(NOW, env.paths, Ctl())
    whys = sorted(r["why"] for r in rows)
    assert all(r["outcome"] == "refused" for r in rows) and len(rows) == 3
    assert any("not JSON" in w for w in whys) and any("file name and the request id differ" in w for w in whys)
    assert [p.name for p in queued(env)] == [".fresh.tmp"]


def test_the_web_and_the_fixer_sign_alike_and_share_one_allowlist():
    key = os.urandom(48)
    request = {"id": "c" * 32, "action": "halt", "params": {"account": "ladder"}, "login": OWNER,
               "created_at": 1, "expires_at": 301, "typed": "ladder", "reason": "é ü", "code": "123456"}
    assert actions.sign_request(key, request) == fixer.request_signature(key, request)
    assert actions.UNITS == fixer.UNITS
    assert tuple(actions.ACCOUNTS) == fixer.ACCOUNTS == execute.ACCOUNTS
    assert actions.ACTIONS == fixer.ACTIONS
    assert {a for a, spec in actions.ACTIONS.items() if spec[0] == "high"} == set(execute.ACTIONS)
    assert (actions.EXPIRY_SECONDS, actions.REASON_MIN, actions.REASON_MAX) == \
           (fixer.EXPIRY_SECONDS, fixer.REASON_MIN, fixer.REASON_MAX)
    assert actions.QUEUE == fixer.QUEUE_DIR and actions.KEY_FILE == fixer.QUEUE_KEY
    assert actions.AUDIT.parent == fixer.STATE_DIR and execute.APPROVED == fixer.STATE_DIR / "approved"


# -- the executor ----------------------------------------------------------------------------------

def _order(folder: Path, rid: str = "d" * 32, **change) -> Path:
    folder.mkdir(parents=True, exist_ok=True)
    order = {"id": rid, "action": "halt", "account": "main", "login": OWNER, "reason": "phone test",
             "approved_at": NOW.isoformat(), **change}
    path = folder / f"{rid}.json"
    path.write_text(json.dumps(order))
    return path


@pytest.mark.parametrize("change,why", [
    ({"action": "launch"}, "not on the allowlist"),
    ({"account": "everything"}, "not on the allowlist"),
    ({"login": "x y"}, "login is malformed"),
    ({"reason": "a\nb"}, "reason is malformed"),
    ({"id": "e" * 32}, "id differs"),
])
def test_the_executor_rechecks_the_fixers_order(tmp_path, change, why):
    _order(tmp_path / "approved", **change)
    with pytest.raises(execute.Refused, match=why):
        execute.load_order("d" * 32, tmp_path / "approved", fixer_uid=os.getuid())


def test_the_executor_runs_only_an_order_the_fixer_wrote(tmp_path):
    _order(tmp_path / "approved")
    with pytest.raises(execute.Refused, match="not written by the fixer"):
        execute.load_order("d" * 32, tmp_path / "approved", fixer_uid=os.getuid() + 1)
    with pytest.raises(execute.Refused, match="not a request id"):
        execute.load_order("../etc/passwd", tmp_path / "approved", fixer_uid=os.getuid())
    result = execute.run("d" * 32, approved=tmp_path / "approved", results=tmp_path / "results",
                         runner=lambda *a, **k: pytest.fail("must not run"), fixer_uid=os.getuid() + 1)
    assert result["exit"] == 2 and "not written by the fixer" in result["output"]


def test_the_executor_runs_the_humans_own_commands():
    from orchestrator.halt import RESUME_PHRASE, acknowledgement_is_valid

    assert execute.RESUME_PHRASE == RESUME_PHRASE
    base = {"login": OWNER, "reason": " phone test "}
    who = f"{OWNER} via the dashboard"
    argv, extra = execute.command(dict(base, action="halt", account="main"), "py")
    assert argv == ["py", "-m", "orchestrator", "halt", f"{who}: phone test"] and extra == {"AGENTIC_OPERATOR": who}
    argv, extra = execute.command(dict(base, action="resume", account="main"), "py")
    assert argv[:4] == ["py", "-m", "orchestrator", "resume"] and acknowledgement_is_valid(argv[4])
    assert extra == {"AGENTIC_OPERATOR": who}
    assert execute.command(dict(base, action="halt", account="live-mirror"), "py")[0] == \
        ["py", "-m", "lab", "halt", "live-mirror", "--reason", f"{who}: phone test"]
    assert execute.command(dict(base, action="resume", account="ai-trader"), "py")[0] == \
        ["py", "-m", "lab", "resume", "ai-trader", "--ack", f"{who}: phone test"]


def test_a_failed_command_is_recorded_and_carded(tmp_path):
    _order(tmp_path / "approved", action="resume", account="live-mirror")
    alerts = []
    result = execute.run("d" * 32, approved=tmp_path / "approved", results=tmp_path / "results",
                         runner=lambda argv, **kw: subprocess.CompletedProcess(argv, 2, "", "REFUSED: tripped"),
                         alert=lambda *a: alerts.append(a), fixer_uid=os.getuid())
    assert result["exit"] == 2 and "REFUSED: tripped" in result["output"]
    assert "REFUSED or FAILED" in alerts[0][1]
    assert json.loads((tmp_path / "results" / f"{'d' * 32}.json").read_text())["exit"] == 2


# -- the units and the rule ------------------------------------------------------------------------

def test_the_units_give_each_process_only_what_it_needs():
    web_unit = (ROOT / "ops" / "dashboard" / "trading-dashboard.service").read_text()
    writable = [l for l in web_unit.splitlines() if l.startswith("ReadWritePaths=")]
    assert writable == ["ReadWritePaths=/var/lib/dashboard-queue/requests"]
    assert "agentic-fixer" not in web_unit.replace("/etc/agentic-fixer", "")
    queue_unit = (ROOT / "ops" / "fixer" / "agentic-fixer-queue.service").read_text()
    assert "User=fixer" in queue_unit and "fixer.py queue" in queue_unit and "EnvironmentFile" not in queue_unit
    assert "IPAddressDeny=any" in queue_unit and "ProtectHome=yes" in queue_unit
    path_unit = (ROOT / "ops" / "fixer" / "agentic-fixer-queue.path").read_text()
    assert "DirectoryNotEmpty=/var/lib/dashboard-queue/requests" in path_unit
    action_unit = (ROOT / "ops" / "fixer" / "agentic-action@.service").read_text()
    assert "User=agentic" in action_unit and "ops/fixer/execute.py %i" in action_unit
    assert "Type=oneshot" in action_unit and "EnvironmentFile" not in action_unit
    for unit in (queue_unit, path_unit, action_unit):
        assert "PAPER_MODE" not in unit and "LIVE_TRADING" not in unit


def test_the_pinned_address_is_the_one_the_web_reads():
    spec = importlib.util.spec_from_file_location("pin_owner", ROOT / "ops" / "dashboard" / "pin_owner.py")
    pin = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(pin)
    assert pin.ORIGIN == actions.ORIGIN_FILE
    assert pin.origin_of({"Self": {"DNSName": "agentic.tail1.ts.net."}}) == "https://agentic.tail1.ts.net"
    for bad in ("", "agentic.example.com.", "a/b.ts.net"):
        with pytest.raises(SystemExit):
            pin.origin_of({"Self": {"DNSName": bad}})


# -- what the human sees -----------------------------------------------------------------------------

def _digest_feed(**extra) -> dict:
    return {"written_at": NOW.isoformat(), "alerts": [], **extra}


def test_the_digest_offers_a_restart_only_for_a_failed_unit_on_the_list():
    units = {"system": [
        {"Id": "agentic-weekly.service", "ActiveState": "failed", "Result": "exit-code"},
        {"Id": "agentic-paper.service", "ActiveState": "failed", "Result": "exit-code"},
    ], "user": [{"Id": "agentic-weekly.service", "ActiveState": "failed", "Result": "exit-code"}]}
    st = dg.status(_digest_feed(units=units), NOW)
    links = sorted((i.text.split(" ")[0], i.action) for i in st.red if "failed" in i.text)
    # the system unit on the list gets the link; the trading unit and the user unit do not
    assert links == [("agentic-paper.service", ""), ("agentic-weekly.service", ""),
                     ("agentic-weekly.service", "/action?do=restart&unit=agentic-weekly.service")]


def test_a_refused_high_risk_request_is_red_and_a_restart_grey():
    rows = [{"at": (NOW - timedelta(hours=1)).isoformat(), "id": "f" * 32, "action": "halt", "target": "ladder",
             "outcome": "refused", "why": "wrong or already-used code"},
            {"at": (NOW - timedelta(hours=2)).isoformat(), "id": "a" * 32, "action": "restart",
             "target": "agentic-weekly.service", "outcome": "restarted", "why": "ok"},
            {"at": (NOW - timedelta(hours=3)).isoformat(), "id": "b" * 32, "action": "restart",
             "target": "agentic-weekly.service", "outcome": "refused", "why": "not failed now"},
            {"at": (NOW - timedelta(days=2)).isoformat(), "id": "c" * 32, "action": "resume", "target": "main",
             "outcome": "refused", "why": "old"}]
    st = dg.status(_digest_feed(actions=rows), NOW)
    red = [i.text for i in st.red if "dashboard request" in i.text]
    assert red == [f"A dashboard request to halt ladder was refused at "
                   f"{(NOW - timedelta(hours=1)).astimezone(views.NY):%H:%M} ET: wrong or already-used code"]
    assert any("dashboard: restart agentic-weekly.service restarted" in i.text for i in st.notes)


def test_a_request_that_did_not_go_through_is_red_once_never_also_a_stopped_program(tmp_path):
    """Human ruling 2026-12-15: the executor's failed unit is not a second red
    line. A started request whose result is a non-zero exit is red as the
    request; one with no result after 30 minutes is red as not finished; one
    that exited 0 is a grey note."""
    def at(hours):
        return (NOW - timedelta(hours=hours)).isoformat()
    rows = [{"at": at(1), "id": "d" * 32, "action": "deploy", "target": "fix/abc", "outcome": "started", "why": "ok",
             "result": {"exit": 2, "finished_at": at(1), "last": "refused by the executor: not one commit on main"}},
            {"at": at(2), "id": "e" * 32, "action": "halt", "target": "ladder", "outcome": "started", "why": "ok"},
            {"at": (NOW - timedelta(minutes=10)).isoformat(), "id": "1" * 32, "action": "resume",
             "target": "ladder", "outcome": "started", "why": "ok"},
            {"at": at(3), "id": "2" * 32, "action": "resume", "target": "ladder", "outcome": "started", "why": "ok",
             "result": {"exit": 0, "finished_at": at(3), "last": "resumed"}}]
    units = {"system": [{"Id": f"agentic-action@{'d' * 32}.service", "ActiveState": "failed", "Result": "exit-code"},
                        {"Id": "agentic-weekly.service", "ActiveState": "failed", "Result": "exit-code"}], "user": []}
    st = dg.status(_digest_feed(actions=rows, units=units), NOW)
    red = [i.text for i in st.red]
    assert not [t for t in red if "agentic-action@" in t]
    assert any(t.startswith("agentic-weekly.service failed") for t in red)        # other units unchanged
    went = [t for t in red if "did not go through" in t]
    assert went == [f"Your dashboard request to deploy fix/abc did not go through "
                    f"({(NOW - timedelta(hours=1)).astimezone(views.NY):%H:%M} ET): "
                    "refused by the executor: not one commit on main"]
    stuck = [t for t in red if "did not finish" in t]
    assert len(stuck) == 1 and "halt ladder" in stuck[0]                         # the 10-minute one is not yet
    assert any("dashboard: resume ladder done" in i.text for i in st.notes)
    assert any("dashboard: resume ladder started" in i.text for i in st.notes)


def test_the_feed_attaches_the_executors_result_to_a_started_request(tmp_path):
    from dashboard import feed as feed_mod
    audit, results = tmp_path / "audit.jsonl", tmp_path / "results"
    results.mkdir()
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    audit.write_text("".join(json.dumps(r) + "\n" for r in (
        {"at": now, "id": "d" * 32, "action": "deploy", "target": "fix/abc", "outcome": "started", "why": "ok"},
        {"at": now, "id": "e" * 32, "action": "halt", "target": "ladder", "outcome": "started", "why": "ok"},
        {"at": now, "id": "f" * 32, "action": "halt", "target": "ladder", "outcome": "refused", "why": "code"})))
    (results / f"{'d' * 32}.json").write_text(json.dumps(
        {"exit": 2, "finished_at": now, "output": "first line\nrefused by the executor: stale\n"}))
    (results / f"{'f' * 32}.json").write_text(json.dumps({"exit": 0, "output": "never read: not started"}))
    feed: dict = {}
    feed_mod.actions_section(feed, path=audit, results=results)
    by_id = {r["id"][0]: r for r in feed["actions"]}
    assert by_id["d"]["result"] == {"exit": 2, "finished_at": now, "last": "refused by the executor: stale"}
    assert "result" not in by_id["e"] and "result" not in by_id["f"]


def test_the_controls_and_the_request_trail_render_and_escape(env):
    env.state.mkdir(exist_ok=True)
    (env.state / "audit.jsonl").write_text(json.dumps(
        {"at": NOW.isoformat(), "id": "a" * 32, "action": "halt", "target": "ladder", "outcome": "refused",
         "why": "<script>alert(1)</script>", "login": OWNER}) + "\n")
    status, _, html = call(env.sock, "GET", "/actions", [(LOGIN, OWNER)])
    assert status == 200 and "<script>alert(1)</script>" not in html and "&lt;script&gt;" in html
    status, _, html = call(env.sock, "GET", "/actions?id=" + "a" * 32, [(LOGIN, OWNER)])
    assert status == 200 and "This request" in html
    status, _, html = call(env.sock, "GET", "/controls", [(LOGIN, OWNER)])
    assert status == 200
    for account in actions.ACCOUNTS:
        assert f"/action?do=halt&amp;account={account}" in html and f"/action?do=resume&amp;account={account}" in html
    assert "/action?do=restart" not in html                          # nothing in the fixture's feed is failed


def test_a_request_still_being_written_is_waited_for_and_an_abandoned_one_removed(env):
    """The web writes a dot file and renames it at once. The fixer waits for
    it (in production, time.sleep) and leaves the queue empty, so the path
    unit cannot trigger again in a loop on a file nobody will rename."""
    abandoned = env.queue / ".abandoned.tmp"
    abandoned.write_text("x")
    os.utime(abandoned, (NOW.timestamp(), NOW.timestamp()))
    waits: list[float] = []
    rows = fixer.process_queue(NOW, env.paths, Ctl(), wait=waits.append)
    assert rows == [] and queued(env) == [] and 10 <= len(waits) <= fixer.WAIT_ROUNDS

    request = actions.build_request(env.key_bytes(), action="halt", params={"account": "ladder"}, login=OWNER,
                                    now=NOW.timestamp(), typed="ladder", reason="phone test", code=code_at(NOW))
    writing = env.queue / f".{request['id']}.tmp"
    writing.write_text(actions.canonical(request))
    os.utime(writing, (NOW.timestamp(), NOW.timestamp()))
    ctl = Ctl()

    def finish(seconds):                                   # the web's rename lands while the fixer waits
        if writing.exists():
            writing.rename(env.queue / f"{request['id']}.json")

    [row] = fixer.process_queue(NOW, env.paths, ctl, wait=finish)
    assert row["outcome"] == "started" and queued(env) == []


# -- tightening a risk limit from the phone (human ruling 2026-12-15) -------------------------------

def test_the_three_sides_share_one_limit_table():
    for lid, spec in actions.LIMITS.items():
        assert fixer.LIMITS[lid] == (spec.account, spec.floor_pct, spec.ceiling_pct)
        assert execute.LIMITS[lid] == (spec.account, spec.file, spec.section, spec.key, spec.floor_pct,
                                       spec.ceiling_pct)
        assert spec.account in actions.ACCOUNTS
        # the ceiling is today's ruled value: the phone can only go below it
        assert actions.current_pct(lid, ROOT / "config") == Decimal(spec.ceiling_pct)
    assert set(fixer.LIMITS) == set(execute.LIMITS) == set(actions.LIMITS)


def test_tightening_from_the_phone_end_to_end_through_the_fixer(env):
    status, _, html, session, fields = preview(env, "do=tighten&limit=live-mirror.daily_loss")
    assert status == 200 and 'name="value"' in html and "4%" in html and fields == {"do": "tighten",
                                                                                 "limit": "live-mirror.daily_loss"}
    status, _, html, session, fields = preview(env, "do=tighten&limit=live-mirror.daily_loss&value=3")
    assert status == 200 and "HIGH RISK: tighten the daily loss limit of live-mirror" in html
    assert set(fields) == {"csrf", "do", "limit", "value", "expires", "token"}
    fields = dict(fields, typed="live-mirror", reason="losing streak", code=code_at(NOW))
    assert confirm(env, session, dict(fields, typed="ladder"))[0] == 400
    status, headers, _ = confirm(env, session, fields)
    assert status == 303
    [row] = fixer.process_queue(NOW, env.paths, Ctl())
    assert row["outcome"] == "started" and row["target"] == "live-mirror.daily_loss to 3%"
    rid = headers["location"].split("=")[1]
    order = json.loads((env.state / "approved" / f"{rid}.json").read_text())
    assert (order["action"], order["account"], order["limit"], order["value"]) == \
        ("tighten", "live-mirror", "live-mirror.daily_loss", "3")


@pytest.mark.parametrize("value,why", [
    ("4", "Only a tightening"), ("5", "Only a tightening"), ("0.25", "below 0.5%"), ("3.125", None)])
def test_a_value_that_is_not_a_phone_tightening_gets_no_form(env, value, why):
    status, _, html, _, fields = preview(env, f"do=tighten&limit=live-mirror.daily_loss&value={value}")
    if why is None:                                   # not the value's shape: the query drops it, the entry step shows
        assert status == 200 and "token" not in fields
    else:
        assert status == 403 and why in html and "token" not in fields


def test_a_tightening_above_todays_value_is_refused_even_under_the_ceiling(env):
    lab = env.folder / "config" / "lab.yaml"
    lab.write_text(lab.read_text().replace("daily_loss_fraction: 0.04", "daily_loss_fraction: 0.02"))
    status, _, html, _, _ = preview(env, "do=tighten&limit=live-mirror.daily_loss&value=3")
    assert status == 403 and "Not a tightening: the daily loss limit is 2% now" in html


@pytest.mark.parametrize("params,why", [
    ({"limit": "live-mirror.daily_loss", "value": "4"}, "not a tightening the phone may make"),
    ({"limit": "live-mirror.daily_loss", "value": "0.1"}, "not a tightening the phone may make"),
    ({"limit": "live-mirror.daily_loss"}, "not on the allowlist"),
    ({"limit": "ladder.kill_switch", "value": "3"}, "not on the allowlist"),
])
def test_the_fixer_refuses_a_tightening_outside_its_table(env, params, why):
    _queue(env, action="tighten", params=params, typed="live-mirror")
    [row] = fixer.process_queue(NOW, env.paths, Ctl())
    assert row["outcome"] == "refused" and why in row["why"]


def _repo(tmp_path: Path) -> Path:
    bare, work = tmp_path / "origin.git", tmp_path / "work"
    git = ["git", "-c", "user.name=t", "-c", "user.email=t@t", "-c", "init.defaultBranch=main"]
    subprocess.run(git + ["init", "-q", "--bare", str(bare)], check=True)
    subprocess.run(git + ["clone", "-q", str(bare), str(work)], check=True, capture_output=True)
    (work / "config").mkdir()
    (work / "docs").mkdir()
    for name in ("lab.yaml", "risk_limits.yaml"):
        shutil.copy(ROOT / "config" / name, work / "config" / name)
    shutil.copy(ROOT / "docs" / "dashboard-rulings.md", work / "docs" / "dashboard-rulings.md")
    subprocess.run(git + ["-C", str(work), "add", "."], check=True)
    subprocess.run(git + ["-C", str(work), "commit", "-q", "-m", "base"], check=True)
    subprocess.run(git + ["-C", str(work), "push", "-q", "origin", "HEAD:main"], check=True, capture_output=True)
    return work


def _tighten_order(limit="live-mirror.daily_loss", value="3", **extra):
    return {"id": "e" * 32, "action": "tighten", "account": execute.LIMITS[limit][0], "limit": limit, "value": value,
            "login": OWNER, "reason": "losing streak", **extra}


def test_the_executor_commits_one_value_and_one_ruling_line(tmp_path):
    import yaml

    work = _repo(tmp_path)
    before = yaml.safe_load((work / "config" / "lab.yaml").read_text())
    code, out = execute.tighten(_tighten_order(), root=work, now=lambda: NOW)
    assert code == 0 and "4% -> 3%" in out and "pushed" in out, out
    text = (work / "config" / "lab.yaml").read_text()
    after = yaml.safe_load(text)
    before["live_mirror"]["daily_loss_fraction"] = 0.03
    assert after == before
    line = next(l for l in text.splitlines() if "daily_loss_fraction:" in l)
    assert line.startswith("  daily_loss_fraction: 0.03  # 4% -> 3%: dashboard ruling ")
    ruling = (work / "docs" / "dashboard-rulings.md").read_text().splitlines()[-1]
    assert "live-mirror daily_loss_fraction (lab.yaml live_mirror) 4% -> 3%" in ruling and "losing streak" in ruling
    log = subprocess.run(["git", "-C", str(work), "log", "-1", "--format=%an <%ae>%n%s"], capture_output=True,
                         text=True).stdout
    assert log.startswith("Agentic dashboard <dashboard@agentic.invalid>\nRuling ") and "(dashboard)" in log
    assert OWNER not in log.splitlines()[0]
    heads = [subprocess.run(["git", "-C", str(work), "rev-parse", r], capture_output=True, text=True).stdout
             for r in ("HEAD", "origin/main")]
    assert heads[0] == heads[1]
    names = subprocess.run(["git", "-C", str(work), "show", "--name-only", "--format=", "HEAD"], capture_output=True,
                           text=True).stdout.split()
    assert names == ["config/lab.yaml", "docs/dashboard-rulings.md"]
    # the same value again is no longer a tightening
    with pytest.raises(execute.Refused, match="not a tightening"):
        execute.tighten(_tighten_order(), root=work, now=lambda: NOW)


def test_the_main_kill_switch_validates_with_the_gates_own_model(tmp_path):
    import yaml

    work = _repo(tmp_path)
    code, out = execute.tighten(_tighten_order("main.kill_switch", "10"), root=work, now=lambda: NOW)
    assert code == 0, out
    data = yaml.safe_load((work / "config" / "risk_limits.yaml").read_text())
    assert data["kill_switch"]["drawdown_from_high_water_mark"] == 0.1


def test_the_executor_refuses_a_dirty_or_stale_checkout(tmp_path):
    work = _repo(tmp_path)
    lab = work / "config" / "lab.yaml"
    lab.write_text(lab.read_text() + "\n# a local edit\n")
    with pytest.raises(execute.Refused, match="local changes"):
        execute.tighten(_tighten_order(), root=work, now=lambda: NOW)
    subprocess.run(["git", "-C", str(work), "checkout", "--", "config/lab.yaml"], check=True)
    other = tmp_path / "other"
    subprocess.run(["git", "clone", "-q", str(tmp_path / "origin.git"), str(other)], check=True, capture_output=True)
    (other / "x.txt").write_text("laptop")
    g = ["git", "-C", str(other), "-c", "user.name=t", "-c", "user.email=t@t"]
    subprocess.run(g + ["add", "x.txt"], check=True)
    subprocess.run(g + ["commit", "-q", "-m", "laptop"], check=True)
    subprocess.run(g + ["push", "-q", "origin", "HEAD:main"], check=True, capture_output=True)
    with pytest.raises(execute.Refused, match="not in step"):
        execute.tighten(_tighten_order(), root=work, now=lambda: NOW)


def test_a_model_refusal_writes_nothing(tmp_path, monkeypatch):
    work = _repo(tmp_path)
    original = (work / "config" / "lab.yaml").read_text()

    def refuse(file, data):
        raise ValueError("no")

    monkeypatch.setattr(execute, "_validate", refuse)
    with pytest.raises(execute.Refused, match="does not validate"):
        execute.tighten(_tighten_order(), root=work, now=lambda: NOW)
    assert (work / "config" / "lab.yaml").read_text() == original


def test_the_executor_rechecks_a_tightening_order(tmp_path):
    for change, why in (({"value": "4"}, "not a tightening the phone may make"),
                        ({"limit": "ladder.kill_switch"}, "limit is not on the allowlist"),
                        ({"account": "main"}, "limit is not on the allowlist")):
        order = dict(_tighten_order(), **change)
        order["id"] = "d" * 32
        folder = tmp_path / why.replace(" ", "_")
        _order(folder, **{k: v for k, v in order.items() if k != "id"})
        with pytest.raises(execute.Refused, match=why):
            execute.load_order("d" * 32, folder, fixer_uid=os.getuid())


def test_the_controls_list_each_limit_with_its_value(env):
    status, _, html, = call(env.sock, "GET", "/controls", [(LOGIN, OWNER)])
    assert status == 200 and "Risk limits (tighten only)" in html
    for lid in actions.LIMITS:
        assert f"/action?do=tighten&amp;limit={lid}" in html


# -- Dismiss (the overhaul, decision 2): the signed request and the fixer; never touches trading ------

UNIT_KEY = f"unit:agentic-weekly.service:{NOW.astimezone(views.NY).date()}"


def test_only_a_red_item_that_is_not_a_safety_stop_can_be_dismissed():
    for key in (UNIT_KEY, "gap:form_8k:2026-12-15", "urgent:abc123:2026-12-15", f"action:{'a' * 16}:2026-12-15"):
        assert actions.dismissable(key) and actions.validate("dismiss", {"incident": key}) is None, key
    for key in ("kill:ai-kill:2026-12-15", "unit:x", "", "unit:a:../../etc"):
        assert not actions.dismissable(key) and actions.validate("dismiss", {"incident": key}) is not None, key
    assert actions.validate("dismiss", {"incident": UNIT_KEY, "x": "1"}) is not None
    assert not actions.high_risk("dismiss") and fixer.ACTIONS["dismiss"] == actions.ACTIONS["dismiss"]
    assert fixer.UNDISMISSABLE == actions.UNDISMISSABLE


def test_dismiss_from_the_phone_end_to_end_records_one_row_and_runs_nothing(env, tmp_path):
    status, _, html, session, fields = preview(env, f"do=dismiss&incident={UNIT_KEY}")
    assert status == 200 and "Dismiss" in html and "no program, order, limit or account is touched" in html
    assert 'name="code"' not in html and 'name="typed"' not in html
    assert confirm(env, session, dict(fields, reason=""))[0] == 303
    [path] = queued(env)
    rid = json.loads(path.read_text())["id"]
    ctl = Ctl(failed=("agentic-weekly.service",))
    inv = tmp_path / "investigator"
    inv.mkdir()
    paths = fixer.QueuePaths(state_dir=env.state, queue=env.queue, key=env.key, owner=env.owner, totp=env.totp,
                             investigator=inv)
    [row] = fixer.process_queue(NOW, paths, ctl)
    assert row["outcome"] == "dismissed" and row["target"] == UNIT_KEY and row["id"] == rid
    assert row["why"] == "dismissed from the Inbox"
    assert ctl.calls == [] and list(inv.iterdir()) == [] and not (env.state / "approved").exists()
    assert queued(env) == []


def test_the_fixer_refuses_to_dismiss_a_safety_stop(env):
    request = actions.build_request(env.key_bytes(), action="dismiss", params={"incident": "kill:ai-kill:2026-12-15"},
                                    login=OWNER, now=NOW.timestamp(), reason="")
    actions.write_request(request, env.queue)
    ctl = Ctl()
    [row] = fixer.process_queue(NOW, env.paths, ctl)
    assert row["outcome"] == "refused" and "safety stop" in row["why"] and ctl.calls == []


def test_a_dismissed_item_turns_grey_and_a_safety_stop_stays_red():
    units = {"system": [{"Id": "agentic-weekly.service", "ActiveState": "failed", "Result": "exit-code"}], "user": []}
    kill = [{"label": "AI trader: kill switch", "equity": 85000.0, "trip": 88000.0, "distance": -0.03,
             "tripped": True, "halted": False, "basis": "12% below the high-water mark"}]
    before = dg.status(_digest_feed(units=units, kill=kill), NOW)
    keys = {i.key for i in before.red}
    kill_key = next(k for k in keys if k and k.startswith("kill:"))
    assert UNIT_KEY in keys
    rows = [{"at": (NOW - timedelta(minutes=5)).isoformat(), "id": "d" * 32, "action": "dismiss", "target": key,
             "outcome": "dismissed", "why": "test leftover"} for key in (UNIT_KEY, kill_key)]
    after = dg.status(_digest_feed(units=units, kill=kill, actions=rows), NOW)
    assert UNIT_KEY not in {i.key for i in after.red} and kill_key in {i.key for i in after.red}
    assert after.notes[0].text == "you dismissed 1 item" and after.notes[0].href == "/actions"
    # a refused dismissal changes nothing and is not itself red (low risk)
    refused = [dict(rows[0], outcome="refused", why="expired")]
    again = dg.status(_digest_feed(units=units, kill=kill, actions=refused), NOW)
    assert {i.key for i in again.red} == keys
    # the same problem on another day is a new key: red again
    later = NOW + timedelta(days=1)
    assert any(i.key and i.key.startswith("unit:agentic-weekly") for i in
               dg.status(_digest_feed(units=units, actions=rows, written_at=later.isoformat()), later).red)


def test_the_inbox_offers_dismiss_on_every_red_item_but_a_safety_stop():
    from dashboard import inbox

    def hrefs(item):
        card = inbox.card_for(item, NOW)
        inbox.buttons(card, item, None, None, False)
        return " ".join(href for _, _, href in card.buttons)
    item = dg.Item("agentic-weekly.service failed (exit-code)", "/health", key=UNIT_KEY)
    assert f"do=dismiss&incident={UNIT_KEY}" in hrefs(item)
    stop = dg.Item("AI trader kill switch tripped", "/health", key="kill:ai-kill:2026-12-15")
    assert "do=dismiss" not in hrefs(stop)
    assert "do=dismiss" not in hrefs(dg.Item("3 more", "/"))


def test_each_data_source_is_its_own_inbox_item_so_one_dismissal_never_hides_another():
    """2026-12-15: an FPDS card and an 8-K card from the main session shared the key
    gap:main:<day>, so the investigator's one run (on FPDS) stood for both."""
    def card(source, minutes):
        return {"at": (NOW - timedelta(minutes=minutes)).isoformat(), "source": "main", "channel": "#reports",
                "tier": "DAILY", "type": f"DATA:{source}: failed", "delivered": True, "reason": "",
                "title": f"Main book: data missing ({source}), worth a look"}
    alerts = [card("form_8k", 30), card("gov_contract_awards", 90)]
    st = dg.status(_digest_feed(alerts=alerts), NOW)
    day = NOW.astimezone(views.NY).date()
    keys = sorted(i.key for i in st.red if i.key and i.key.startswith("gap:"))
    assert keys == [f"gap:main-form_8k:{day}", f"gap:main-gov_contract_awards:{day}"]
    rows = [{"at": NOW.isoformat(), "id": "d" * 32, "action": "dismiss", "target": keys[0], "outcome": "dismissed",
             "why": "x"}]
    after = dg.status(_digest_feed(alerts=alerts, actions=rows), NOW)
    assert [i.key for i in after.red if i.key and i.key.startswith("gap:")] == [keys[1]]
