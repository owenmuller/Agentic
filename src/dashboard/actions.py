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
from decimal import Decimal
from pathlib import Path
from typing import Any, Optional

from dashboard import investigations

QUEUE = Path("/var/lib/dashboard-queue/requests")
KEY_FILE = Path("/etc/agentic-dashboard/queue.key")
ORIGIN_FILE = Path("/etc/agentic-dashboard/origin")
#: what the fixer decided (``ops/fixer/fixer.py``) and what the executor did
AUDIT = Path("/var/lib/agentic-fixer/audit.jsonl")
RESULTS = Path("/var/lib/agentic-actions")
#: the config the tightenable limits live in (read-only here)
CONFIG = Path(__file__).resolve().parents[2] / "config"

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
@dataclass(frozen=True)
class Limit:
    """A risk limit the phone may TIGHTEN (human ruling 2026-12-15): one value
    in one config file, lowered only, never below ``floor_pct`` and never above
    ``ceiling_pct`` (the value ruled on the laptop when this was built).
    Loosening stays a laptop ruling."""
    account: str
    label: str
    file: str
    section: str
    key: str
    floor_pct: str
    ceiling_pct: str
    effect: str


#: equal to ``LIMITS`` in ops/fixer/fixer.py and ops/fixer/execute.py (tested)
LIMITS: dict[str, Limit] = {
    "ai-trader.risk_per_trade": Limit(
        "ai-trader", "risk per trade", "lab.yaml", "ai_trader", "risk_fraction", "0.25", "2",
        "Each new AI-trader trade risks this share of the paper account; the live mirror copies at its own setting."),
    "live-mirror.risk_per_trade": Limit(
        "live-mirror", "risk per trade", "lab.yaml", "live_mirror", "risk_fraction", "0.25", "2",
        "Each live copy risks this share of live equity."),
    "live-mirror.position_cap": Limit(
        "live-mirror", "position cap", "lab.yaml", "live_mirror", "max_position_fraction", "2", "18.75",
        "No live stock position may be larger than this share of live equity."),
    "live-mirror.kill_switch": Limit(
        "live-mirror", "kill switch", "lab.yaml", "live_mirror", "kill_fraction", "3", "12",
        "The live mirror halts when equity falls this far below its starting equity plus deposits."),
    "live-mirror.daily_loss": Limit(
        "live-mirror", "daily loss limit", "lab.yaml", "live_mirror", "daily_loss_fraction", "0.5", "4",
        "The live mirror opens nothing more today once it has lost this much since the prior close."),
    "main.kill_switch": Limit(
        "main", "kill switch", "risk_limits.yaml", "kill_switch", "drawdown_from_high_water_mark", "3", "12",
        "The main book halts opening orders at this drawdown from its high-water mark. risk_limits.yaml is also "
        "the base of every lab account's cap table, so the AI trader's, the ladder's and the live mirror's gates "
        "move with it."),
    "main.position_cap": Limit(
        "main", "judged position cap", "risk_limits.yaml", "equity_sleeve", "max_single_position", "2", "10",
        "No judged position may be larger than this share of the judged sleeve."),
}
#: a new limit, in percent: at most two decimals
VALUE_RE = re.compile(r"^\d{1,2}(\.\d{1,2})?$")

#: action -> (risk, its parameter's name and allowed values); ``tighten``
#: also takes ``value`` (``limit_problem``)
ACTIONS: dict[str, tuple[str, str, tuple[str, ...]]] = {
    "restart": ("low", "unit", UNITS),
    "halt": ("high", "account", tuple(ACCOUNTS)),
    "resume": ("high", "account", tuple(ACCOUNTS)),
    "tighten": ("high", "limit", tuple(LIMITS)),
    # step 6a: ask the investigator about one red Inbox item, or answer its report. The
    # incident is any key of the right shape (investigations.KEY_RE), not a fixed list:
    # neither action changes anything but the investigator's reading list.
    "investigate": ("low", "incident", ()),
    "reply": ("low", "incident", ()),
    # step 6c: deploy one proposed fix: its report id, and the exact commit the preview showed
    "deploy": ("high", "fix", ()),
    # the overhaul (human ruling 2026-12-15, decision 2): clear one red Inbox item. The fixer only
    # records it; nothing else changes, and it never touches trading. A safety stop cannot be dismissed.
    "dismiss": ("low", "incident", ()),
    # human ruling 2026-12-22 (reading 5): mark one red strategy card as seen. The fixer only records
    # it: the card stays red until the check clears and is no longer counted, until the recommendation
    # worsens or the check clears and later returns. Nothing else changes; it never touches trading.
    "seen": ("low", "strategy", ()),
}
#: a red strategy card: the strategy's slug and the recommendation the card showed (``digest.strategy_key``)
STRATEGY_RE = re.compile(r"^[a-z0-9-]{1,60}:(shrink|retire)$")
#: actions that carry a note in the request's ``reason`` field: is the note required?
NOTE_ACTIONS = {"investigate": False, "reply": True, "dismiss": False}
#: the incident kinds Dismiss may not clear: a safety stop tripped, halted or near stays red
#: until it clears (my reading, the less-risk one)
UNDISMISSABLE = ("kill",)


def dismissable(incident: str) -> bool:
    return bool(investigations.KEY_RE.match(incident or "")) and incident.split(":", 1)[0] not in UNDISMISSABLE
#: what the human types to confirm a deploy: "install" (the overhaul, decision 3, human ruling 2026-12-15)
DEPLOY = "install"
SHA_RE = re.compile(r"^[0-9a-f]{40}$")


def high_risk(action: str) -> bool:
    return ACTIONS.get(action, ("", "", ()))[0] == "high"


def param_names(action: str) -> tuple[str, ...]:
    spec = ACTIONS.get(action)
    if spec is None:
        return ()
    return (spec[1], "value") if action == "tighten" else (spec[1], "commit") if action == "deploy" else (spec[1],)


def limit_problem(limit: str, value: str) -> Optional[str]:
    """Why ``value`` (percent) is not a possible new value for ``limit``,
    before the current value is known: the shape, the floor, the ceiling."""
    spec = LIMITS.get(limit)
    if spec is None:
        return f"{limit!r} is not an allowed limit"
    if not VALUE_RE.match(value or ""):
        return "Give the new value as a percent, e.g. 1.5"
    if Decimal(value) < Decimal(spec.floor_pct):
        return f"The phone may not set the {spec.label} below {spec.floor_pct}%"
    if Decimal(value) >= Decimal(spec.ceiling_pct):
        return (f"Only a tightening: below {spec.ceiling_pct}%. Loosening, or anything at or above the ruled "
                "value, is a laptop ruling")
    return None


def validate(action: str, params: dict) -> Optional[str]:
    """None when (action, params) is on the allowlist exactly; else why not."""
    spec = ACTIONS.get(action)
    if spec is None:
        return "this action is not on the allowlist"
    _, name, allowed = spec
    names = param_names(action)
    if set(params) != set(names):
        return f"this action takes exactly {', '.join(names)}"
    if action == "dismiss":
        return None if dismissable(params[name]) else \
            "not an Inbox item that can be dismissed (a safety stop stays until it clears)"
    if action == "seen":
        return None if STRATEGY_RE.match(params[name]) else "not a strategy warning that can be marked seen"
    if action in NOTE_ACTIONS:
        return None if investigations.KEY_RE.match(params[name]) else "not an Inbox item the investigator can take"
    if action == "deploy":
        return None if ID_RE.match(params["fix"]) and SHA_RE.match(params["commit"]) else "not a proposed fix"
    if params[name] not in allowed:
        return f"{params[name]!r} is not an allowed {name}"
    if action == "tighten":
        return limit_problem(params["limit"], params["value"])
    return None


def confirm_name(action: str, params: dict) -> str:
    """What the human types to confirm a high-risk action: the account's id
    (a deploy: the word ``install``)."""
    if action == "deploy":
        return DEPLOY
    return LIMITS[params["limit"]].account if action == "tighten" else params.get("account", "")


def current_pct(limit: str, config_dir: Optional[Path] = None) -> Optional[Decimal]:
    """The limit's value now, in percent, read from its config file (None when
    unreadable). The executor reads it again at the moment it acts."""
    import yaml

    spec = LIMITS[limit]
    try:
        data = yaml.safe_load(((config_dir or CONFIG) / spec.file).read_text(encoding="utf-8"))
        return (Decimal(str(data[spec.section][spec.key])) * 100).normalize()
    except (OSError, KeyError, TypeError, ValueError, ArithmeticError):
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


def deploys(report_id: str, folder: Optional[Path] = None, audit: Optional[list] = None) -> list[dict]:
    """What became of each deploy asked for this fix, newest first: the
    fixer's decisions joined to the executor's results (one row a request:
    ``id``, ``commit``, ``outcome`` waiting / started / refused / expired,
    and when run, ``exit`` and ``output``)."""
    if not ID_RE.match(report_id or ""):
        return []
    prefix = f"fix/{report_id[:12]} at "
    out: dict[str, dict] = {}
    for a in reversed(audit if audit is not None else read_audit(limit=2000)):    # oldest first: the last word wins
        if a.action == "deploy" and a.target.startswith(prefix):
            row = out.setdefault(a.id, {"id": a.id, "commit": a.target[len(prefix):]})
            row.update(outcome=a.outcome, why=a.why, at=a.at)
    for rid, row in out.items():
        result = read_result(rid, folder) if rid else None
        if result is not None and result.get("report_id") == report_id:
            row.update(outcome="deployed" if result.get("exit") == 0 else "failed", exit=result.get("exit"),
                       output=str(result.get("output", "")), at=str(result.get("finished_at", row.get("at"))))
    return sorted(out.values(), key=lambda r: str(r.get("at")), reverse=True)


def queued(queue: Optional[Path] = None) -> list[str]:
    """Request ids written and not yet taken by the fixer."""
    try:
        return sorted(p.stem for p in (queue or QUEUE).glob("*.json") if ID_RE.match(p.stem))
    except OSError:
        return []
