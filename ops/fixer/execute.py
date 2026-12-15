"""The executor for an approved high-risk dashboard action (step 5c, human
rulings 2026-12-10, items 7 and 9).

Runs as ``agentic`` in ``agentic-action@<id>.service``, started only by the
fixer (its polkit rule allows ``start`` on that pattern and nothing else),
after the fixer has checked the request: signature, owner, expiry, nonce,
allowlist, the typed account name, the reason and the one-time code. It
reads the fixer's approved order (``/var/lib/agentic-fixer/approved/<id>.json``,
which only ``fixer`` can write), checks it again, and runs the SAME command a
human would type, with all of its own refusals:

    python -m lab halt <account> --reason "..."          (ai-trader, live-mirror, ladder)
    python -m lab resume <account> --ack "..."
    python -m orchestrator halt <reason>                 (the main book: also cancels its open orders)
    python -m orchestrator resume "<who>: I CONFIRM MANUAL RESET"

It never runs an order twice (a result file exists: refused), writes the
result to ``/var/lib/agentic-actions/<id>.json`` for the dashboard, and sends
one #urgent card. Nothing else: no order, no config, no key.
"""
from __future__ import annotations

import json
import os
import pwd
import re
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from execution import load_environment  # noqa: E402
from execution.alerts import Alerter  # noqa: E402 - installs the data guard

ROOT = Path(__file__).resolve().parents[1]
APPROVED = Path("/var/lib/agentic-fixer/approved")
RESULTS = Path("/var/lib/agentic-actions")
ID = re.compile(r"^[0-9a-f]{32}$")
LOGIN = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+$")
ACCOUNTS = ("main", "ai-trader", "live-mirror", "ladder")
ACTIONS = ("halt", "resume")
RESUME_PHRASE = "I CONFIRM MANUAL RESET"          # orchestrator.halt.RESUME_PHRASE (tested equal)
TIMEOUT_SECONDS = 300
OUTPUT_CHARS = 4000


class Refused(Exception):
    pass


def load_order(rid: str, approved: Path = APPROVED, fixer_uid: Optional[int] = None) -> dict:
    """The fixer's approved order, checked again: written by ``fixer``, for
    this id, an allowed action and account, a login and a printable reason."""
    if not ID.match(rid):
        raise Refused("not a request id")
    path = approved / f"{rid}.json"
    try:
        info = path.stat()
        order = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise Refused(f"no approved order ({type(error).__name__})")
    uid = pwd.getpwnam("fixer").pw_uid if fixer_uid is None else fixer_uid
    if info.st_uid != uid:
        raise Refused("the approved order was not written by the fixer")
    if not isinstance(order, dict) or order.get("id") != rid:
        raise Refused("the order's id differs")
    if order.get("action") not in ACTIONS or order.get("account") not in ACCOUNTS:
        raise Refused("the action or account is not on the allowlist")
    if not isinstance(order.get("login"), str) or not LOGIN.match(order["login"]):
        raise Refused("the login is malformed")
    reason = order.get("reason")
    if not isinstance(reason, str) or not (3 <= len(reason.strip()) <= 200) or not reason.isprintable():
        raise Refused("the reason is malformed")
    return order


def command(order: dict, python: str = sys.executable) -> tuple[list[str], dict]:
    """(argv, extra environment): the human's own command, never a shell."""
    who = f"{order['login']} via the dashboard"
    reason = order["reason"].strip()
    account, action = order["account"], order["action"]
    if account == "main":
        if action == "halt":
            return [python, "-m", "orchestrator", "halt", f"{who}: {reason}"], {"AGENTIC_OPERATOR": who}
        return ([python, "-m", "orchestrator", "resume", f"{who} ({reason}): {RESUME_PHRASE}"],
                {"AGENTIC_OPERATOR": who})
    if action == "halt":
        return [python, "-m", "lab", "halt", account, "--reason", f"{who}: {reason}"], {}
    return [python, "-m", "lab", "resume", account, "--ack", f"{who}: {reason}"], {}


Runner = Callable[..., subprocess.CompletedProcess]


def run(rid: str, *, approved: Path = APPROVED, results: Path = RESULTS, runner: Runner = subprocess.run,
        alert: Optional[Callable[[str, str, str], object]] = None, fixer_uid: Optional[int] = None,
        now: Optional[Callable[[], datetime]] = None) -> dict:
    clock = now or (lambda: datetime.now(timezone.utc))
    result: dict = {"id": rid, "started_at": clock().isoformat(timespec="seconds")}
    out_path = results / f"{rid}.json" if ID.match(rid) else None
    try:
        if out_path is None:
            raise Refused("not a request id")
        if out_path.exists():
            raise Refused("already run: an approved order runs once")
        order = load_order(rid, approved, fixer_uid)
        argv, extra = command(order)
        result.update(action=order["action"], account=order["account"], login=order["login"],
                      reason=order["reason"])
        env = {**os.environ, **extra}
        try:
            done = runner(argv, cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=TIMEOUT_SECONDS)
            output = ((done.stdout or "") + (done.stderr or "")).strip()
            result.update(exit=done.returncode, output=output[-OUTPUT_CHARS:])
        except subprocess.TimeoutExpired:
            result.update(exit=124, output=f"the command did not finish in {TIMEOUT_SECONDS} s")
    except Refused as why:
        result.update(exit=2, output=f"refused by the executor: {why}")
    result["finished_at"] = clock().isoformat(timespec="seconds")
    if out_path is not None and not (out_path.exists() and "already run" in result["output"]):
        results.mkdir(parents=True, exist_ok=True)
        temp = results / f".{rid}.tmp"
        temp.write_text(json.dumps(result, sort_keys=True), encoding="utf-8")
        os.chmod(temp, 0o644)
        temp.replace(out_path)
    if alert is not None:
        what = f"{result.get('action', 'action')} {result.get('account', '?')}"
        ok = result["exit"] == 0
        alert(f"dashboard-action-{rid}",
              f"Dashboard: {what} {'done' if ok else 'REFUSED or FAILED'}",
              f"Requested by {result.get('login', 'unknown')} from the dashboard (code checked by the fixer).\n"
              f"Reason: {result.get('reason', '')}\nExit {result['exit']}.\n\n{result['output'][-1500:]}")
    return result


def main(argv: Sequence[str]) -> int:
    if len(argv) != 1:
        print("usage: execute.py <request id>", file=sys.stderr)
        return 2
    load_environment()
    alerter = Alerter()
    try:
        result = run(argv[0], alert=alerter.urgent if alerter.enabled else None)
    finally:
        alerter.close()
    print(f"exit {result['exit']}: {result['output'][-500:]}")
    return 0 if result["exit"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
