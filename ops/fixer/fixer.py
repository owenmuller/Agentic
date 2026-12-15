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
nothing; the code a request uses will be spent (step 5c).
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import re
import struct
import subprocess
import sys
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

    state_dir.mkdir(parents=True, exist_ok=True)
    tmp = state_path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=1, sort_keys=True), encoding="utf-8")
    tmp.replace(state_path)
    if rows:
        with open(log_path, "a", encoding="utf-8") as handle:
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


def main(argv: Sequence[str]) -> int:
    if argv and argv[0] == "totp-check":
        code, text = totp_check(argv[1] if len(argv) > 1 else "", datetime.now(timezone.utc).timestamp())
        print(text)
        return code
    for row in run_once(datetime.now(timezone.utc)):
        print(row["text"])
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
