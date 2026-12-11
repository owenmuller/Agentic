"""One-shot checks that fire ON THE DROPLET, on time (human ruling 2026-10-10).

Scheduled checks used to live in the laptop's Claude session and fired only
while it was open and idle (two fired late on 2026-10-12). They now run as
installed, persistent systemd USER timers on the droplet (``ops/vps/schedule_check.sh``),
which fire on their own clock regardless of any laptop.

  python ops/check_runner.py NAME -- COMMAND [ARGS...]

runs COMMAND from the checkout, writes its whole output to
``~/checks/NAME-<UTC stamp>.txt`` and posts it as a card to Discord: #reports when the command exits 0,
#urgent when it fails or cannot start (the alerter's DISCORD_WEBHOOK_REPORTS /
_URGENT; ntfy is the fallback; the droplet cannot send email). A check is a
non-production process (a user unit), so the data guard confines it to
reads and scratch - exactly what a check should be able to do.

T1-RECHECK (self-healing Tier 1, human rulings 2026-12-10): a check whose run
ERRORED (it could not start, timed out, was killed, or died on an uncaught
exception) runs ONCE more after a minute, and one card reports both runs. A
check that failed on its own verdict (a non-zero exit with no traceback, or an
AssertionError) is not run again: the verdict is the answer. Only read-only
checks are run again (``rerunnable``): the data guard confines a check's
FILES, not its orders, and the pullback round trip of 2026-11-17 placed paper
orders. Each re-run is a line in ``~/checks/selfheal.jsonl``, which the
dashboard's feed reads for the Digest's "fixed itself" notes.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Optional, Sequence
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from execution import load_environment  # noqa: E402
from execution import cards  # noqa: E402
from execution.alerts import Alerter  # noqa: E402 - installs the data guard

ROOT = Path(__file__).resolve().parents[1]
NOISE = ("HTTP Request:",)


def describe(name: str, command: Sequence[str]) -> tuple[str, str]:
    """(account, what it checked) in plain words, for the card."""
    words = list(command)
    account = ("Leverage ladder" if name.startswith("ladder") else
               "AI trader" if name.startswith("ai-trader") else "Server")
    if "lab" in words and "status" in words:
        target = words[-1] if words[-1] != "status" else "every lab"
        purpose = f"the {DISPLAY.get(target, target)} account's state, trades and problems so far"
    elif "lab" in words and "scoreboard" in words:
        purpose = "the paper lab scoreboard"
    elif "lab" in words and "review-shadows" in words:
        purpose = "the AI trader review's shadows, scored (the 10-session read)"
    else:
        purpose = "the command " + " ".join(w.rsplit("/", 1)[-1] for w in words[-3:])
    return account, purpose


DISPLAY = {"ladder": "leverage ladder", "ai-trader": "AI trader"}


#: T1-recheck: the pause before the one re-run
RECHECK_PAUSE_SECONDS = 60
#: read-only commands a re-run may repeat: ``python -m lab <one of these>``,
#: ``python -m orchestrator alerts`` and the ops/vps/check_*.py probes
READ_ONLY_LAB = frozenset({"status", "scoreboard", "review-shadows", "fund-shadow"})
READ_ONLY_ORCHESTRATOR = frozenset({"alerts"})
SELFHEAL_LOG = "selfheal.jsonl"
_EXCEPTION = re.compile(r"^(?:[A-Za-z_][\w.]*\.)?([A-Za-z_]\w*(?:Error|Exception|Exit|Interrupt|Timeout)\w*)\b")
#: the exit code when the runner could not run the command, or it timed out
NOT_RUN = 127


def rerunnable(command: Sequence[str]) -> bool:
    """Whether a re-run is a pure read (the less-risk reading: anything not
    on the list is not run again)."""
    words = [w.rsplit("/", 1)[-1] for w in command]
    if "-m" in words:
        i = words.index("-m")
        module, sub = (words[i + 1:i + 3] + ["", ""])[:2]
        return ((module == "lab" and sub in READ_ONLY_LAB)
                or (module == "orchestrator" and sub in READ_ONLY_ORCHESTRATOR))
    script = next((w for w in words if w.endswith(".py")), "")
    return script.startswith("check_") and "--live" not in words


def errored(code: int, output: str) -> str:
    """Why a run errored rather than failed on its verdict, or "" (a pass, or
    a verdict). An uncaught AssertionError is a verdict."""
    if code == 0:
        return ""
    if code == NOT_RUN:
        return "the command could not run or timed out"
    if code < 0:
        return f"killed by signal {-code}"
    lines = [line.strip() for line in output.splitlines() if line.strip()]
    if any(line.startswith("Traceback (most recent call last)") for line in lines):
        last = next((m.group(1) for line in reversed(lines) if (m := _EXCEPTION.match(line))), "")
        if last and last != "AssertionError":
            return f"it died on {last}"
    return ""


def _run(command: Sequence[str], timeout: int) -> tuple[int, str]:
    try:
        done = subprocess.run(list(command), cwd=str(ROOT), capture_output=True, text=True, timeout=timeout)
        return done.returncode, (done.stdout or "") + (done.stderr or "")
    except (OSError, subprocess.SubprocessError) as error:
        return NOT_RUN, f"could not run {list(command)}: {type(error).__name__}: {error}"


def _selfheal(out_dir: Path, row: dict) -> None:
    try:
        out_dir.mkdir(parents=True, exist_ok=True)
        with open(out_dir / SELFHEAL_LOG, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(row) + "\n")
    except OSError as error:  # the card still says it
        print(f"could not write {SELFHEAL_LOG}: {error}", file=sys.stderr)


def run_check(name: str, command: Sequence[str], *, out_dir: Path,
              alert: Callable[[cards.Card], None], timeout: int = 1800,
              clock: Optional[Callable[[], datetime]] = None,
              runner: Optional[Callable[[Sequence[str], int], tuple[int, str]]] = None,
              sleep: Callable[[float], None] = time.sleep) -> int:
    now = clock or (lambda: datetime.now(timezone.utc))
    run = runner or _run
    started = now()
    code, output = run(command, timeout)
    note = ""
    why = errored(code, output)
    if why and not rerunnable(command):
        note = f"errored ({why}); not run again: only read-only checks are."
    elif why:
        sleep(RECHECK_PAUSE_SECONDS)
        again = now()
        first = (f"--- first run: exit {code} ({why}) ---\n{output}\n"
                 f"--- run again at {again.isoformat(timespec='seconds')} ---\n")
        code, output = run(command, timeout)
        output = first + output
        fixed = code == 0
        note = (f"errored ({why}); run again {RECHECK_PAUSE_SECONDS} s later: "
                f"{'passed' if fixed else 'failed again'}.")
        _selfheal(out_dir, {"at": again.isoformat(timespec="seconds"), "id": "T1-recheck",
                            "target": f"check-{name}", "outcome": "fixed" if fixed else "failed again",
                            "text": f"check '{name}' errored ({why}) and "
                                    + ("passed when run again" if fixed else "failed again")})
    kept = "\n".join(line for line in output.splitlines() if not any(n in line for n in NOISE))
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / f"{name}-{started:%Y%m%dT%H%M%SZ}.txt"
    header = f"CHECK {name} at {started.isoformat(timespec='seconds')}: exit {code}\n$ {' '.join(command)}\n\n"
    path.write_text(header + kept + "\n", encoding="utf-8")
    ok = code == 0
    account, purpose = describe(name, command)
    local = started.astimezone(ZoneInfo("America/New_York"))
    alert(cards.check_card(name, account, purpose, ok, f"{local:%b} {local.day}, {local:%H:%M} ET", code,
                           header + kept[-60000:], f"~/checks/{path.name} on the server", rerun=note))
    return code


def main(argv: Sequence[str]) -> int:
    if len(argv) < 3 or argv[1] != "--":
        print("usage: check_runner.py NAME -- COMMAND [ARGS...]", file=sys.stderr)
        return 2
    load_environment()  # the alert routes (Discord, ntfy, ...) live in .env
    alerter = Alerter()

    def alert(card: cards.Card) -> None:
        # a pass is a green card in #reports; a failure a red one in #urgent
        alerter.card(f"check-{argv[0]}", card)

    try:
        return run_check(argv[0], argv[2:], out_dir=Path.home() / "checks", alert=alert)
    finally:
        alerter.close()


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
