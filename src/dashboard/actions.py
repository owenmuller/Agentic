"""The action inbox's web side (human rulings 2026-12-10, items 7-9; steps 5b-5c).

The web still executes nothing. A button leads to a PREVIEW page (a GET: it
renders what will happen and changes nothing); its confirm form POSTs back,
and the web's only write is then one signed request file in ``QUEUE``
(``write_request``, the single function the fence test lets write). The
fixer, a separate user, re-checks every request (signature, owner, expiry,
nonce, the allowlist and its parameters, and for a high-risk action the
typed account name, the reason and a one-time code it alone can verify)
before it restarts a unit or hands the request to the executor.

Keys: one random key, ``/etc/agentic-dashboard/queue.key`` (0440
dashboard:fixer, written by the human), from which the session's CSRF
token, the preview token and the request signature are derived under
separate labels. The fixer derives the request label's key the same way.
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import re
import secrets
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

QUEUE = Path("/var/lib/dashboard-queue/requests")
KEY_FILE = Path("/etc/agentic-dashboard/queue.key")
ORIGIN_FILE = Path("/etc/agentic-dashboard/origin")
#: what the fixer decided (``ops/fixer/fixer.py``) and what the executor did
AUDIT = Path("/var/lib/agentic-fixer/audit.jsonl")
RESULTS = Path("/var/lib/agentic-actions")

EXPIRY_SECONDS = 300
SESSION_COOKIE = "dash_session"
SESSION_RE = re.compile(r"^[0-9a-f]{32}$")
ID_RE = re.compile(r"^[0-9a-f]{32}$")
CODE_RE = re.compile(r"^\d{6}$")
REASON_MIN, REASON_MAX = 3, 200

#: the units the fixer may restart: equal to ``UNITS`` in ops/fixer/fixer.py (tested)
UNITS = (
    "trading-dashboard.service",
    "agentic-momentum.service",
    "agentic-lab-ai-prep.service",
    "agentic-earnings.service",
    "agentic-ai-review.service",
    "agentic-weekly.service",
)
#: account id -> what the human types to confirm, and its display name
ACCOUNTS = {
    "main": "Main book (paper)",
    "ai-trader": "AI trader (paper)",
    "live-mirror": "Live mirror (Robinhood, real money)",
    "ladder": "Leverage ladder (paper)",
}
#: action -> (risk, its parameter's name and allowed values)
ACTIONS: dict[str, tuple[str, str, tuple[str, ...]]] = {
    "restart": ("low", "unit", UNITS),
    "halt": ("high", "account", tuple(ACCOUNTS)),
    "resume": ("high", "account", tuple(ACCOUNTS)),
}


def high_risk(action: str) -> bool:
    return ACTIONS.get(action, ("", "", ()))[0] == "high"


def validate(action: str, params: dict) -> Optional[str]:
    """None when (action, params) is on the allowlist exactly; else why not."""
    spec = ACTIONS.get(action)
    if spec is None:
        return "this action is not on the allowlist"
    _, name, allowed = spec
    if set(params) != {name}:
        return f"this action takes exactly one parameter, {name}"
    if params[name] not in allowed:
        return f"{params[name]!r} is not an allowed {name}"
    return None


def reason_ok(reason: str) -> bool:
    text = reason.strip()
    return REASON_MIN <= len(text) <= REASON_MAX and text.isprintable()


# -- keys and tokens -----------------------------------------------------------------------

def read_key(path: Path = KEY_FILE) -> Optional[bytes]:
    try:
        key = path.read_bytes().strip()
    except OSError:
        return None
    return key if len(key) >= 32 else None


def read_origin(path: Path = ORIGIN_FILE) -> Optional[str]:
    try:
        text = path.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return text or None


def _sub(key: bytes, label: str) -> bytes:
    return hmac.new(key, label.encode("ascii"), hashlib.sha256).digest()


def _mac(key: bytes, label: str, payload: str) -> str:
    return hmac.new(_sub(key, label), payload.encode("utf-8"), hashlib.sha256).hexdigest()


def canonical(obj: Any) -> str:
    return json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=True)


def new_session() -> str:
    return secrets.token_hex(16)


def csrf_token(key: bytes, session: str) -> str:
    return _mac(key, "csrf", session)


def preview_token(key: bytes, session: str, action: str, params: dict, expires: int) -> str:
    return _mac(key, "preview", f"{session}|{action}|{canonical(params)}|{expires}")


def same(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


# -- the request -----------------------------------------------------------------------------

def sign_request(key: bytes, request: dict) -> str:
    """The fixer recomputes this (``fixer.request_signature``): equal by test."""
    return _mac(key, "request", canonical({k: v for k, v in request.items() if k != "sig"}))


def build_request(key: bytes, *, action: str, params: dict, login: str, now: float,
                  typed: str = "", reason: str = "", code: str = "") -> dict:
    created = int(now)
    request = {"id": secrets.token_hex(16), "action": action, "params": dict(params), "login": login,
               "created_at": created, "expires_at": created + EXPIRY_SECONDS,
               "typed": typed.strip(), "reason": reason.strip(), "code": code.strip()}
    request["sig"] = sign_request(key, request)
    return request


def write_request(request: dict, queue: Path = QUEUE) -> Path:
    """THE WEB'S ONLY WRITE: one request file, written whole under a dot name
    (the fixer skips dot files) and renamed into place. 0640: the queue
    directory is setgid ``fixer``, so the fixer reads it and nobody else."""
    if not ID_RE.match(str(request.get("id", ""))):
        raise ValueError("a request id is 32 hex characters")
    final = queue / f"{request['id']}.json"
    temp = queue / f".{request['id']}.tmp"
    fd = os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        os.write(fd, canonical(request).encode("utf-8"))
        os.fchmod(fd, 0o640)
    finally:
        os.close(fd)
    os.rename(temp, final)
    return final


# -- what happened (read-only) ---------------------------------------------------------------

@dataclass(frozen=True)
class Entry:
    at: str
    id: str
    action: str
    target: str
    outcome: str
    why: str


def read_audit(path: Optional[Path] = None, limit: int = 40) -> list[Entry]:
    """The fixer's decisions, newest first (a missing log: nothing yet)."""
    try:
        lines = (path or AUDIT).read_text(encoding="utf-8").splitlines()
    except OSError:
        return []
    out = []
    for line in reversed(lines[-2000:]):
        try:
            row = json.loads(line)
        except ValueError:
            continue
        out.append(Entry(str(row.get("at", "")), str(row.get("id", "")), str(row.get("action", "")),
                         str(row.get("target", "")), str(row.get("outcome", "")), str(row.get("why", ""))))
        if len(out) >= limit:
            break
    return out


def read_result(request_id: str, folder: Optional[Path] = None) -> Optional[dict]:
    """What the executor did with an approved high-risk request."""
    if not ID_RE.match(request_id):
        return None
    try:
        return json.loads(((folder or RESULTS) / f"{request_id}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def queued(queue: Optional[Path] = None) -> list[str]:
    """Request ids written and not yet taken by the fixer."""
    try:
        return sorted(p.stem for p in (queue or QUEUE).glob("*.json") if ID_RE.match(p.stem))
    except OSError:
        return []
