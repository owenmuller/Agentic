"""T1-RESTART (self-healing Tier 1, human rulings 2026-12-10): restart a
FAILED non-trading unit once.

Runs as its own Unix user ``fixer`` (no shell, no sudo, no keys, no access to
the trading data), from a root-owned copy of this file, every 5 minutes by
``agentic-fixer.timer``. One polkit rule (``50-agentic-fixer.rules``) lets the
``fixer`` user run ``restart`` on exactly the units in ``UNITS`` and nothing
else; the human installs both (``ops/fixer/SETUP.md``). Stdlib only.

What it does, each run, for each unit in ``UNITS``:
  - reads ``systemctl show`` (no privilege needed);
  - if the unit is ``failed``, restarts it ONCE (``--no-block``: a oneshot
    runs in the background; the momentum prep may take an hour) when:
      * this failure has not been acted on (a failure is the time the unit
        entered the failed state), and
      * the unit has not been restarted today (ET), and
      * it is outside the unit's quiet window (``agentic-lab-ai-prep`` never
        09:20-16:05 ET: its morning hand-off belongs to the AI trader's unit);
  - a unit that fails again after its restart is left failed for a human
    (the Digest already shows a failed unit red) and logged once;
  - a restarted unit that is no longer failed is logged once as fixed.

What it never touches: the trading units (the AI trader, the live mirror,
the main session ``agentic-paper``, the ladder), orders, brokers, limits,
kill switches, halts, keys, config. Those are not in ``UNITS`` and the polkit
rule refuses them anyway.

Not here: ``dashboard-feed`` is a USER unit of ``agentic`` that this user
cannot restart, and its timer starts it again within 5 minutes (hourly
outside market hours) whether it failed or not: a restart would only run it
early.

The log (``actions.jsonl``) is what the dashboard's feed reads for the
Digest's "fixed itself" notes; ``state.json`` holds what was acted on.

The authenticator (step 5a, ruling 2026-12-10 item 9): high-risk buttons will
need a 6-digit code (RFC 6238: SHA-1, 30 seconds). The secret is the fixer's
alone, ``/etc/agentic-fixer/totp.key`` (0400 fixer, in a 0700 directory),
written once by the human's ``totp_enroll.sh``; the web never reads it, so a
compromised web process cannot forge a high-risk action. ``fixer.py
totp-check CODE`` (run as ``fixer``) checks a code against it and records
nothing.

The action queue (steps 5b-5c, ``fixer.py queue``, woken by
``agentic-fixer-queue.path`` whenever the dashboard writes a request): the
web executes nothing; this re-checks every request before anything happens:
  - the signature (the queue key, ``/etc/agentic-dashboard/queue.key``);
  - its id, never seen before (a request runs once), and its 5-minute expiry;
  - the login, equal to the owner pinned in ``/etc/agentic-dashboard/owner``;
  - the action and its one parameter, on the allowlist exactly;
  - for a HIGH-RISK action (halt, resume): the account name typed, a reason,
    and a one-time code from the authenticator, spent on use; 5 wrong codes
    in 15 minutes lock high-risk actions for 15 minutes.
Then it restarts an allowlisted unit that is still FAILED (outside its
quiet window), or writes the approved order to ``approved/<id>.json`` and
starts ``agentic-action@<id>.service`` (the executor, as ``agentic``, runs
the existing halt/resume command). Every decision is a line in
``audit.jsonl`` (never the code); the request file is then deleted.

Investigate and Reply (step 6a, both low risk): the parameter is an Inbox
item's incident key (the same pattern as ``dashboard.investigations.KEY_RE``),
and the note rides in ``reason`` (optional for Investigate, required for
Reply, 3-600 printable characters). Nothing runs here: the fixer writes
``{id, kind, incident, note, login, at}`` to
``/var/lib/agentic-investigator/requests/<id>.json`` (0640) and logs "sent".
The investigator (``ops/investigator/``, its own user and its own API key)
reads it and writes a report; it changes nothing.

Deploy (step 6c, high risk): the parameters are a proposed fix's report id
and the exact commit the preview showed; the human types ``deploy``, a
reason and a code. The fixer cannot read the fix (the investigator's
reports are not its), so it checks the request and hands the order to the
executor, which checks the commit itself from git and the suite's result.
Inside the deploy window (weekdays 16:30-08:00 ET, any time at a weekend)
the executor starts at once; outside it the order is written with
``not_before`` and logged "waiting", and this program's 5-minute pass
(``start_waiting_deploys``) starts it when the window opens, or drops it
after DEPLOY_WAIT_HOURS.

Seen (human ruling 2026-12-22, low risk): the parameter is a red strategy
card's key (its slug and the recommendation shown, ``STRATEGY``). Nothing
runs: the audit row (outcome "seen") is the mark. The dashboard's feed and
Inbox read it and stop counting that card, which stays shown until its
check clears.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import struct
import subprocess
import sys
import time as _clock
from dataclasses import dataclass
from datetime import datetime, time, timezone
from pathlib import Path
from typing import Callable, Optional, Sequence
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")

#: the allowlist (also the polkit rule's; ``tests/test_fixer.py`` keeps them equal)
UNITS: tuple[str, ...] = (
    "trading-dashboard.service",
    "agentic-momentum.service",
    "agentic-lab-ai-prep.service",
    "agentic-earnings.service",
    "agentic-ai-review.service",
    "agentic-weekly.service",
)
#: never restarted inside these ET windows
QUIET: dict[str, tuple[time, time]] = {
    "agentic-lab-ai-prep.service": (time(9, 20), time(16, 5)),
}
STATE_DIR = Path("/var/lib/agentic-fixer")

Systemctl = Callable[[Sequence[str]], tuple[int, str]]


def _systemctl(args: Sequence[str]) -> tuple[int, str]:
    done = subprocess.run(["systemctl", *args], capture_output=True, text=True, timeout=60)
    return done.returncode, (done.stdout or "") + (done.stderr or "")


@dataclass(frozen=True)
class UnitState:
    active: str          # ActiveState
    result: str          # Result
    since: str           # StateChangeTimestampMonotonic: identifies one failure


def show(unit: str, systemctl: Systemctl) -> Optional[UnitState]:
    code, out = systemctl(["show", unit, "-p", "LoadState,ActiveState,Result,StateChangeTimestampMonotonic"])
    if code != 0:
        return None
    props = dict(line.split("=", 1) for line in out.splitlines() if "=" in line)
    if props.get("LoadState") != "loaded":
        return None
    return UnitState(props.get("ActiveState", ""), props.get("Result", ""),
                     props.get("StateChangeTimestampMonotonic", ""))


def _quiet(unit: str, local: datetime) -> bool:
    window = QUIET.get(unit)
    return window is not None and local.weekday() < 5 and window[0] <= local.time() < window[1]


def run_once(now: datetime, state_dir: Path = STATE_DIR, systemctl: Systemctl = _systemctl) -> list[dict]:
    """One pass over ``UNITS``. Returns the log rows written."""
    state_path, log_path = state_dir / "state.json", state_dir / "actions.jsonl"
    state = json.loads(state_path.read_text(encoding="utf-8")) if state_path.exists() else {}
    local = now.astimezone(NY)
    today = local.date().isoformat()
    stamp = now.isoformat(timespec="seconds")
    rows: list[dict] = []

    def log(unit: str, outcome: str, text: str) -> None:
        rows.append({"at": stamp, "id": "T1-restart", "target": unit, "outcome": outcome, "text": text})

    for unit in UNITS:
        s = show(unit, systemctl)
        if s is None:
            continue                                  # not installed here
        mine = state.setdefault(unit, {})
        name = unit.removesuffix(".service")
        if s.active != "failed":
            if mine.get("pending"):                   # restarted and since run cleanly
                if s.active in ("active", "inactive") and s.result == "success":
                    log(unit, "fixed", f"{name} failed ({mine.get('result', '?')}) and ran cleanly after a restart")
                    mine["pending"] = False
            continue
        if mine.get("acted_on") == s.since:
            continue                                  # this failure is already handled
        if mine.get("pending") or mine.get("restarted_on") == today:
            why = "after its restart" if mine.get("pending") else "today, after one restart already (one a day)"
            mine.update(acted_on=s.since, pending=False)
            log(unit, "failed again", f"{name} failed again ({s.result}) {why}; left for a human")
            continue
        if _quiet(unit, local):
            continue                                  # looked at again after the window
        code, out = systemctl(["restart", "--no-block", unit])
        if code != 0:
            mine.update(acted_on=s.since)
            log(unit, "refused", f"restarting {name} was refused: {out.strip()[:200]}")
            continue
        mine.update(acted_on=s.since, restarted_on=today, pending=True, result=s.result)
        log(unit, "restarted", f"{name} failed ({s.result}); restarted once")

    def save() -> None:
        state_dir.mkdir(parents=True, exist_ok=True)
        tmp = state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, indent=1, sort_keys=True), encoding="utf-8")
        tmp.replace(state_path)

    save()
    if rows:
        with open(log_path, "a", encoding="utf-8") as handle:
            for row in rows:
                handle.write(json.dumps(row) + "\n")
    return rows + start_waiting_deploys(now, state_dir, state, save, systemctl)


def _when(stamp: object) -> Optional[datetime]:
    try:
        out = datetime.fromisoformat(str(stamp))
    except ValueError:
        return None
    return out if out.tzinfo else out.replace(tzinfo=timezone.utc)


def start_waiting_deploys(now: datetime, state_dir: Path, state: dict, save: Callable[[], None],
                          systemctl: Systemctl) -> list[dict]:
    """Step 6c: a deploy approved outside the window waits for it (the
    approved order carries ``not_before``); this pass starts it once the
    window is open, or drops it when it waited more than DEPLOY_WAIT_HOURS
    (the timer was not running): a stale approval is never acted on. Marked
    started BEFORE the start, so it never runs twice. Logged in the action
    log (``audit.jsonl``), which the dashboard shows."""
    folder = state_dir / "approved"
    if not folder.is_dir():
        return []
    started: dict = state.setdefault("deploys_started", {})
    stamp = now.isoformat(timespec="seconds")
    rows: list[dict] = []
    for path in sorted(folder.glob("*.json")):
        rid = path.stem
        if not ID.match(rid) or rid in started:
            continue
        try:
            order = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(order, dict) or order.get("action") != "deploy" or not order.get("not_before"):
            continue
        target = f"fix/{str(order.get('report_id', ''))[:12]} at {str(order.get('commit', ''))[:12]}"
        approved, not_before = _when(order.get("approved_at")), _when(order.get("not_before"))
        row = {"at": stamp, "id": rid, "action": "deploy", "target": target, "login": str(order.get("login", ""))}
        if approved is None or not_before is None or (now - approved).total_seconds() > DEPLOY_WAIT_HOURS * 3600:
            started[rid] = stamp
            save()
            rows.append({**row, "outcome": "expired",
                         "why": f"it waited more than {DEPLOY_WAIT_HOURS} hours for the window: approve it again"})
            continue
        if now < not_before or not deploy_window(now):
            continue
        started[rid] = stamp
        save()                                             # before the start: never twice
        code, out = systemctl(["start", "--no-block", EXECUTOR.format(id=rid)])
        rows.append({**row, "outcome": "started" if code == 0 else "refused",
                     "why": "the deploy window opened: running the approved deploy" if code == 0 else
                     f"the executor could not be started: {out.strip()[:200]}"})
    for rid in [r for r in started if not (folder / f"{r}.json").exists()]:
        del started[rid]                               # kept while its order file is there: never acted on twice
    save()
    if rows:
        with open(state_dir / "audit.jsonl", "a", encoding="utf-8") as handle:
            for row in rows:
                handle.write(json.dumps(row) + "\n")
    return rows


# -- the authenticator (RFC 6238) --------------------------------------------------------------

TOTP_KEY = Path("/etc/agentic-fixer/totp.key")
TOTP_STEP, TOTP_DIGITS = 30, 6


def _key(secret_b32: str) -> bytes:
    s = re.sub(r"\s", "", secret_b32).upper()
    return base64.b32decode(s + "=" * (-len(s) % 8))


def totp_at(secret_b32: str, counter: int, digits: int = TOTP_DIGITS) -> str:
    mac = hmac.new(_key(secret_b32), struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = mac[-1] & 0x0F
    number = (struct.unpack(">I", mac[offset:offset + 4])[0] & 0x7FFFFFFF) % 10 ** digits
    return f"{number:0{digits}d}"


def totp_match(secret_b32: str, code: str, at: float, used: Sequence[int] = (), window: int = 1) -> Optional[int]:
    """The time step ``code`` belongs to (this one, or ``window`` either
    side for a phone's clock), or None. A step in ``used`` never matches
    again: a code is good once."""
    if not re.fullmatch(rf"\d{{{TOTP_DIGITS}}}", code or ""):
        return None
    now = int(at // TOTP_STEP)
    for counter in (now, now - window, now + window) if window else (now,):
        if counter not in used and hmac.compare_digest(totp_at(secret_b32, counter), code):
            return counter
    return None


def read_totp_key(path: Path = TOTP_KEY) -> Optional[str]:
    try:
        text = path.read_text(encoding="ascii").strip()
    except OSError:
        return None
    return text or None


def totp_check(code: str, at: float, path: Path = TOTP_KEY) -> tuple[int, str]:
    secret = read_totp_key(path)
    if secret is None:
        return 2, f"no authenticator key readable at {path}"
    if totp_match(secret, code, at) is None:
        return 1, "wrong code (or more than 30 seconds off): try the next one"
    return 0, "ok: the code matches"


# -- the action queue (steps 5b-5c) ------------------------------------------------------------

QUEUE_DIR = Path("/var/lib/dashboard-queue/requests")
QUEUE_KEY = Path("/etc/agentic-dashboard/queue.key")
OWNER_FILE = Path("/etc/agentic-dashboard/owner")
#: equal to ``dashboard.actions`` (tested)
ACCOUNTS: tuple[str, ...] = ("main", "ai-trader", "live-mirror", "ladder")
#: limit id -> (account, floor %, ceiling %): a phone tightening must lie in
#: [floor, ceiling) (human ruling 2026-12-15); the executor also checks it is
#: below the value in the config when it acts. Equal to dashboard.actions.LIMITS.
LIMITS: dict[str, tuple[str, str, str]] = {
    "ai-trader.risk_per_trade": ("ai-trader", "0.25", "2"),
    "live-mirror.risk_per_trade": ("live-mirror", "0.25", "2"),
    "live-mirror.position_cap": ("live-mirror", "2", "18.75"),
    "live-mirror.kill_switch": ("live-mirror", "3", "12"),
    "live-mirror.daily_loss": ("live-mirror", "0.5", "4"),
    "main.kill_switch": ("main", "3", "12"),
    "main.position_cap": ("main", "2", "10"),
}
VALUE = re.compile(r"^\d{1,2}(\.\d{1,2})?$")
ACTIONS: dict[str, tuple[str, str, tuple[str, ...]]] = {
    "restart": ("low", "unit", UNITS),
    "halt": ("high", "account", ACCOUNTS),
    "resume": ("high", "account", ACCOUNTS),
    "tighten": ("high", "limit", tuple(LIMITS)),
    # step 6a: hand one red Inbox item (or a reply to its report) to the investigator
    "investigate": ("low", "incident", ()),
    "reply": ("low", "incident", ()),
    # step 6c: deploy one proposed fix (its report id, and the exact commit the preview showed)
    "deploy": ("high", "fix", ()),
    # the overhaul (human ruling 2026-12-15, decision 2): clear one red Inbox item; only recorded here
    "dismiss": ("low", "incident", ()),
    # human ruling 2026-12-22: mark one red strategy card as seen; only recorded here
    "seen": ("low", "strategy", ()),
}
#: a red strategy card's key: equal to dashboard.actions.STRATEGY_RE (tested)
STRATEGY = re.compile(r"^[a-z0-9-]{1,60}:(shrink|retire)$")
#: a deploy's confirmation word (what the human types: "install", human ruling 2026-12-15), its commit's shape
DEPLOY = "install"
SHA = re.compile(r"^[0-9a-f]{40}$")
#: an approval made outside the deploy window waits for it, but not longer than this
DEPLOY_WAIT_HOURS = 24


def deploy_window(now: datetime) -> bool:
    """Equal to ``investigate.suite_window`` (tested): weekdays 16:30-08:00
    ET, any time at a weekend. Never within an hour of the open."""
    et = now.astimezone(NY)
    if et.weekday() >= 5:
        return True
    return et.time() >= time(16, 30) or et.time() < time(8, 0)


def next_window(now: datetime) -> datetime:
    """When the deploy window next opens (``now`` itself when it is open)."""
    if deploy_window(now):
        return now
    et = now.astimezone(NY)
    return et.replace(hour=16, minute=30, second=0, microsecond=0).astimezone(timezone.utc)
#: an incident key: equal to dashboard.investigations.KEY_RE (tested)
INCIDENT = re.compile(r"^(unit|gap|urgent|kill|action):[a-z0-9@._-]{1,80}:\d{4}-\d{2}-\d{2}$")
#: actions whose note rides in ``reason``: is it required? (dashboard.actions.NOTE_ACTIONS)
NOTE_ACTIONS = {"investigate": False, "reply": True, "dismiss": False}
#: incident kinds Dismiss may not clear (dashboard.actions.UNDISMISSABLE): a safety stop stays red
UNDISMISSABLE = ("kill",)
NOTE_MIN, NOTE_MAX = 3, 600
#: where an accepted investigate/reply goes: the investigator's own reading list
INVESTIGATOR_REQUESTS = Path("/var/lib/agentic-investigator/requests")


def note_ok(text: object, required: bool) -> bool:
    if not isinstance(text, str):
        return False
    t = text.strip()
    if not t:
        return not required
    return NOTE_MIN <= len(t) <= NOTE_MAX and all(c.isprintable() or c in "\n\r\t" for c in t)


def value_ok(limit: str, value: object) -> bool:
    """A percent with at most two decimals, at or above the floor, below the ceiling."""
    from decimal import Decimal

    if limit not in LIMITS or not isinstance(value, str) or not VALUE.match(value):
        return False
    _, floor, ceiling = LIMITS[limit]
    return Decimal(floor) <= Decimal(value) < Decimal(ceiling)
EXECUTOR = "agentic-action@{id}.service"
ID = re.compile(r"^[0-9a-f]{32}$")
MAX_REQUEST_BYTES = 16384
EXPIRY_SECONDS = 300
CLOCK_SLACK = 60
LOCKOUT_FAILS, LOCKOUT_SECONDS = 5, 900
REASON_MIN, REASON_MAX = 3, 200
#: a request is written as a dot file and renamed at once: one older than this was abandoned
STALE_TEMP_SECONDS = 5
WAIT_STEP, WAIT_ROUNDS = 0.5, 12


def request_signature(key: bytes, request: dict) -> str:
    """Equal to ``dashboard.actions.sign_request`` (tested): HMAC-SHA256 under
    the key's ``request`` sub-key, over the request's canonical JSON without
    ``sig``."""
    sub = hmac.new(key, b"request", hashlib.sha256).digest()
    body = json.dumps({k: v for k, v in request.items() if k != "sig"}, sort_keys=True, separators=(",", ":"),
                      ensure_ascii=True)
    return hmac.new(sub, body.encode("utf-8"), hashlib.sha256).hexdigest()


def _read_bytes(path: Path) -> Optional[bytes]:
    try:
        data = path.read_bytes().strip()
    except OSError:
        return None
    return data if len(data) >= 32 else None


def _read_text(path: Path) -> Optional[str]:
    try:
        text = path.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return text or None


class Refused(Exception):
    pass


@dataclass
class QueuePaths:
    state_dir: Path = STATE_DIR
    queue: Path = QUEUE_DIR
    key: Path = QUEUE_KEY
    owner: Path = OWNER_FILE
    totp: Path = TOTP_KEY
    investigator: Path = INVESTIGATOR_REQUESTS


def _check(request: object, name: str, now: float, key: Optional[bytes], owner: Optional[str]) -> tuple[str, str]:
    """Everything but the code: (action, target), or Refused(why)."""
    if not isinstance(request, dict):
        raise Refused("not a request")
    rid = request.get("id")
    if not isinstance(rid, str) or not ID.match(rid) or name != f"{rid}.json":
        raise Refused("the file name and the request id differ")
    if key is None:
        raise Refused("the queue key is not readable")
    if not hmac.compare_digest(str(request.get("sig", "")), request_signature(key, request)):
        raise Refused("the signature does not match: not written by the dashboard")
    created, expires = request.get("created_at"), request.get("expires_at")
    if not isinstance(created, int) or not isinstance(expires, int) or expires - created != EXPIRY_SECONDS:
        raise Refused("the request's times are malformed")
    if now > expires or created > now + CLOCK_SLACK:
        raise Refused("expired: a request is good for 5 minutes")
    if owner is None:
        raise Refused("no owner is pinned")
    if request.get("login") != owner:
        raise Refused("not the pinned owner's login")
    action, params = request.get("action"), request.get("params")
    spec = ACTIONS.get(action) if isinstance(action, str) else None
    if spec is None or not isinstance(params, dict):
        raise Refused("the action is not on the allowlist")
    _, pname, allowed = spec
    names = {pname, "value"} if action == "tighten" else {pname, "commit"} if action == "deploy" else {pname}
    if action == "deploy":
        if set(params) != names or not ID.match(str(params.get("fix", ""))) or \
                not SHA.match(str(params.get("commit", ""))):
            raise Refused("not a proposed fix and its commit")
    elif action == "seen":
        if set(params) != names or not isinstance(params[pname], str) or not STRATEGY.match(params[pname]):
            raise Refused("not a strategy warning that can be marked seen")
    elif action in NOTE_ACTIONS:
        if set(params) != names or not isinstance(params[pname], str) or not INCIDENT.match(params[pname]):
            raise Refused("not an Inbox item the investigator can take")
        if action == "dismiss" and params[pname].split(":", 1)[0] in UNDISMISSABLE:
            raise Refused("a safety stop cannot be dismissed: it stays until it clears")
    elif set(params) != names or params[pname] not in allowed:
        raise Refused(f"the {pname} is not on the allowlist")
    if action == "tighten" and not value_ok(params[pname], params["value"]):
        raise Refused("the new value is not a tightening the phone may make")
    for field in ("typed", "reason", "code"):
        if not isinstance(request.get(field), str):
            raise Refused("the request's fields are malformed")
    return action, params[pname]


def process_queue(now: datetime, paths: Optional[QueuePaths] = None, systemctl: Systemctl = _systemctl,
                  wait: Optional[Callable[[float], object]] = None) -> list[dict]:
    """Decide every request in the queue and leave it empty. Returns the audit
    rows written. ``wait`` (``time.sleep`` in production) lets a request still
    being written finish."""
    p = paths or QueuePaths()
    state_path = p.state_dir / "queue_state.json"
    try:
        state = json.loads(state_path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = {}
    seen: dict = state.setdefault("seen", {})
    used: list = state.setdefault("used_steps", [])
    fails: list = state.setdefault("code_fails", [])
    at = now.timestamp()
    stamp = now.isoformat(timespec="seconds")
    key, owner = _read_bytes(p.key), _read_text(p.owner)
    rows: list[dict] = []
    approved_dir = p.state_dir / "approved"

    def log(rid: str, action: str, target: str, outcome: str, why: str, login: str = "") -> None:
        row = {"at": stamp, "id": rid, "action": action, "target": target, "outcome": outcome, "why": why,
               "login": login}
        rows.append(row)
        p.state_dir.mkdir(parents=True, exist_ok=True)
        with open(p.state_dir / "audit.jsonl", "a", encoding="utf-8") as handle:
            handle.write(json.dumps(row) + "\n")

    def save() -> None:
        """The state on disk BEFORE anything acts: a crash between acting and
        the end of the pass can never let the same request (or code) act twice."""
        p.state_dir.mkdir(parents=True, exist_ok=True)
        tmp = state_path.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, sort_keys=True), encoding="utf-8")
        tmp.replace(state_path)

    def decide(path: Path) -> None:
        name = path.name
        rid = name[:-5] if name.endswith(".json") else name
        action = target = login = ""
        try:
            try:
                raw = path.read_bytes()
            except OSError as error:
                raise Refused(f"unreadable ({type(error).__name__})")
            if len(raw) > MAX_REQUEST_BYTES:
                raise Refused("too large")
            try:
                request = json.loads(raw.decode("utf-8"))
            except (UnicodeDecodeError, ValueError):
                raise Refused("not JSON")
            if isinstance(request, dict) and isinstance(request.get("id"), str) and request["id"] in seen:
                raise Refused("replayed: this request was already handled")
            if isinstance(request, dict) and isinstance(request.get("id"), str) and ID.match(request["id"]):
                seen[request["id"]] = int(at)              # saved before anything acts: never twice
                save()
            action, target = _check(request, name, at, key, owner)
            login = str(request["login"])
            if ACTIONS[action][0] == "high":
                fails[:] = [t for t in fails if at - t < LOCKOUT_SECONDS]
                if len(fails) >= LOCKOUT_FAILS:
                    raise Refused("high-risk actions are locked for 15 minutes after 5 wrong codes")
                account = LIMITS[target][0] if action == "tighten" else DEPLOY if action == "deploy" else target
                if request["typed"].strip() != account:
                    raise Refused("the account name typed does not match")
                reason = request["reason"].strip()
                if not (REASON_MIN <= len(reason) <= REASON_MAX and reason.isprintable()):
                    raise Refused("the reason is missing or malformed")
                secret = read_totp_key(p.totp)
                if secret is None:
                    raise Refused("the authenticator key is not readable")
                step = totp_match(secret, request["code"], at, used=used)
                if step is None:
                    fails.append(at)
                    save()
                    raise Refused("wrong or already-used code")
                used.append(step)
                save()
                approved_dir.mkdir(mode=0o755, exist_ok=True)
                order = {"id": request["id"], "action": action, "account": account, "login": login,
                         "reason": reason, "approved_at": stamp}
                if action == "tighten":
                    order.update(limit=target, value=request["params"]["value"])
                    target = f"{target} to {request['params']['value']}%"
                opens = now
                if action == "deploy":
                    order.update(report_id=target, commit=request["params"]["commit"])
                    target = f"fix/{target[:12]} at {request['params']['commit'][:12]}"
                    opens = next_window(now)
                    if opens > now:
                        order["not_before"] = opens.isoformat(timespec="seconds")
                temp = approved_dir / f".{request['id']}.tmp"
                temp.write_text(json.dumps(order, sort_keys=True), encoding="utf-8")
                os.chmod(temp, 0o644)
                temp.replace(approved_dir / f"{request['id']}.json")
                if opens > now:
                    log(request["id"], action, target, "waiting",
                        f"approved; it deploys when the window opens at {opens.astimezone(NY):%H:%M} ET: {reason}",
                        login)
                else:
                    code, out = systemctl(["start", "--no-block", EXECUTOR.format(id=request["id"])])
                    if code != 0:
                        raise Refused(f"the executor could not be started: {out.strip()[:200]}")
                    log(request["id"], action, target, "started", f"approved; running {action} {target}: {reason}",
                        login)
            elif action == "seen":
                # the audit row IS the mark: the feed and the Inbox read it and stop counting the red
                # strategy card (which stays shown). Nothing else is written, started or changed.
                log(request["id"], action, target, "seen", "marked seen on the Inbox", login)
            elif action == "dismiss":
                # the audit row IS the dismissal: the feed reads it and the Inbox moves the item to a
                # grey line. Nothing else is written, started or changed; it never touches trading.
                note = request["reason"].strip()
                if not note_ok(note, NOTE_ACTIONS[action]):
                    raise Refused("the note is malformed")
                log(request["id"], action, target, "dismissed", note or "dismissed from the Inbox", login)
            elif action in NOTE_ACTIONS:
                note = request["reason"].strip()
                if not note_ok(note, NOTE_ACTIONS[action]):
                    raise Refused("the message is missing or malformed")
                handoff = {"id": request["id"], "kind": action, "incident": target, "note": note, "login": login,
                           "at": stamp}
                try:
                    temp = p.investigator / f".{request['id']}.tmp"
                    temp.write_text(json.dumps(handoff, sort_keys=True), encoding="utf-8")
                    os.chmod(temp, 0o640)
                    temp.replace(p.investigator / f"{request['id']}.json")
                except OSError as error:
                    raise Refused(f"the investigator's request folder is not writable ({type(error).__name__})")
                log(request["id"], action, target, "sent", "passed to the investigator", login)
            else:
                s = show(target, systemctl)
                if s is None or s.active != "failed":
                    raise Refused(f"{target.removesuffix('.service')} is not failed now, so nothing to restart")
                if _quiet(target, now.astimezone(NY)):
                    raise Refused(f"{target.removesuffix('.service')} is never restarted 09:20-16:05 ET")
                code, out = systemctl(["restart", "--no-block", target])
                if code != 0:
                    raise Refused(f"restarting was refused: {out.strip()[:200]}")
                log(request["id"], action, target, "restarted", f"restarted on the owner's approval ({s.result})",
                    login)
        except Refused as why:
            log(rid if ID.match(rid) else "", action, target, "refused", str(why), login)
        try:
            path.unlink()
        except OSError:
            pass

    def scan() -> list[Path]:
        """The requests in the queue. A dot file is a request the web is
        still writing (it renames it at once): it is waited for, and one older
        than STALE_TEMP_SECONDS was abandoned and is deleted, so the directory
        is left empty and the path unit does not trigger again in a loop."""
        nonlocal at
        for _ in range(WAIT_ROUNDS + 1):
            try:
                entries = sorted(p.queue.iterdir())
            except OSError:
                return []
            fresh = False
            for path in [e for e in entries if e.name.startswith(".")]:
                try:
                    if at - path.stat().st_mtime > STALE_TEMP_SECONDS:
                        path.unlink()
                    else:
                        fresh = True
                except OSError:
                    pass
            found = [e for e in entries if not e.name.startswith(".")]
            if found or not fresh or wait is None:
                return found
            wait(WAIT_STEP)
            at += WAIT_STEP
        return []

    handled: set[str] = set()
    while True:
        entries = [e for e in scan() if e.name not in handled]
        if not entries:
            break
        for path in entries:
            handled.add(path.name)
            decide(path)

    # keep the state small: ids for 2 days, code steps for an hour
    for rid in [r for r, t in seen.items() if at - t > 2 * 86400]:
        del seen[rid]
    used[:] = [s for s in used if s >= int(at // TOTP_STEP) - 120]
    save()
    return rows


def main(argv: Sequence[str]) -> int:
    if argv and argv[0] == "queue":
        for row in process_queue(datetime.now(timezone.utc), wait=_clock.sleep):
            print(f"{row['outcome']}: {row['action']} {row['target']}: {row['why']}")
        return 0
    if argv and argv[0] == "totp-check":
        code, text = totp_check(argv[1] if len(argv) > 1 else "", datetime.now(timezone.utc).timestamp())
        print(text)
        return code
    for row in run_once(datetime.now(timezone.utc)):
        print(row["text"])
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
