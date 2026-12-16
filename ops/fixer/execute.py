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

A tightening (step 5d) lowers one config value in a dated commit.

A DEPLOY (step 6c; design 2.3, human rulings 2026-12-10 items 11-12) puts
one fix the investigator proposed onto main, after the human approved its
exact commit. It trusts nothing it was handed but the commit's id: from git
and the suite's own result file it checks that
  - it is inside the deploy window (``investigate.suite_window``);
  - the suite passed on exactly this commit, with no failure or error;
  - the server's checkout is clean and in step with its repository;
  - the branch in the investigator's repository is still that commit;
  - the commit is ONE commit on today's main (fast-forward; nothing else
    rides along, and the suite ran on what is deployed);
  - it changes no file the laptop must review and nothing that needs a
    golden replay (``investigate.classify``, the investigator's own rule).
Then it pushes the commit to ``~/agentic.git`` main (a fast-forward, never
forced) and fast-forwards the checkout. It restarts nothing: each program
runs the new code from its next start.
"""
from __future__ import annotations

import importlib.util
import json
import os
import pwd
import re
import subprocess
import sys
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Callable, Optional, Sequence

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))     # ops/fixer/execute.py: the repo is two up

from execution import load_environment  # noqa: E402
from execution.alerts import Alerter  # noqa: E402 - installs the data guard

ROOT = Path(__file__).resolve().parents[2]
APPROVED = Path("/var/lib/agentic-fixer/approved")
RESULTS = Path("/var/lib/agentic-actions")
ID = re.compile(r"^[0-9a-f]{32}$")
LOGIN = re.compile(r"^[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+$")
ACCOUNTS = ("main", "ai-trader", "live-mirror", "ladder")
ACTIONS = ("halt", "resume", "tighten", "deploy")
#: what a deploy's order names as its "account" (what the human typed: "install", human ruling 2026-12-15)
DEPLOY = "install"
SHA = re.compile(r"^[0-9a-f]{40}$")
#: the investigator's repository of proposed fixes and the suite's results
#: (read through the unit's SupplementaryGroups=investigator, read-only)
PROPOSALS = Path("/var/lib/agentic-investigator/proposals.git")
SUITE = Path("/var/lib/agentic-investigator/suite")
#: reading a repository another user owns: upload-pack needs its own safe.directory
UPLOAD_PACK = "git -c 'safe.directory=*' upload-pack"
#: limit id -> (account, config file, section, key, floor %, ceiling %): equal to
#: dashboard.actions.LIMITS and the fixer's (tested). A tightening is a dated
#: commit (human ruling 2026-12-15), effective at each program's next start.
LIMITS = {
    "ai-trader.risk_per_trade": ("ai-trader", "lab.yaml", "ai_trader", "risk_fraction", "0.25", "2"),
    "live-mirror.risk_per_trade": ("live-mirror", "lab.yaml", "live_mirror", "risk_fraction", "0.25", "2"),
    "live-mirror.position_cap": ("live-mirror", "lab.yaml", "live_mirror", "max_position_fraction", "2", "18.75"),
    "live-mirror.kill_switch": ("live-mirror", "lab.yaml", "live_mirror", "kill_fraction", "3", "12"),
    "live-mirror.daily_loss": ("live-mirror", "lab.yaml", "live_mirror", "daily_loss_fraction", "0.5", "4"),
    "main.kill_switch": ("main", "risk_limits.yaml", "kill_switch", "drawdown_from_high_water_mark", "3", "12"),
    "main.position_cap": ("main", "risk_limits.yaml", "equity_sleeve", "max_single_position", "2", "10"),
}
VALUE = re.compile(r"^\d{1,2}(\.\d{1,2})?$")
RULINGS = "docs/dashboard-rulings.md"
#: the commit's author: never the owner's own address (the commit reaches GitHub)
AUTHOR = ("-c", "user.name=Agentic dashboard", "-c", "user.email=dashboard@agentic.invalid")
RESUME_PHRASE = "I CONFIRM MANUAL RESET"          # orchestrator.halt.RESUME_PHRASE (tested equal)
TIMEOUT_SECONDS = 300
OUTPUT_CHARS = 4000


class Refused(Exception):
    pass


class _Done(Exception):
    """The order was handled in-process (a tightening)."""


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
    if order.get("action") not in ACTIONS or \
            order.get("account") not in (ACCOUNTS if order.get("action") != "deploy" else (DEPLOY,)):
        raise Refused("the action or account is not on the allowlist")
    if not isinstance(order.get("login"), str) or not LOGIN.match(order["login"]):
        raise Refused("the login is malformed")
    reason = order.get("reason")
    if not isinstance(reason, str) or not (3 <= len(reason.strip()) <= 200) or not reason.isprintable():
        raise Refused("the reason is malformed")
    if order["action"] == "tighten":
        limit, value = order.get("limit"), order.get("value")
        if limit not in LIMITS or LIMITS[limit][0] != order["account"]:
            raise Refused("the limit is not on the allowlist")
        if not isinstance(value, str) or not VALUE.match(value) or \
                not Decimal(LIMITS[limit][4]) <= Decimal(value) < Decimal(LIMITS[limit][5]):
            raise Refused("the new value is not a tightening the phone may make")
    if order["action"] == "deploy":
        if not ID.match(str(order.get("report_id", ""))) or not SHA.match(str(order.get("commit", ""))):
            raise Refused("the fix or its commit is malformed")
    return order


# -- a tightening: one value in one config file, a dated commit -------------------------------

def replace_leaf(text: str, section: str, key: str, value: str, note: str) -> str:
    """``text`` with ``section.key``'s number replaced by ``value`` and
    ``note`` as its comment. Only a top-level section's direct child; the
    caller checks by parsing that nothing else changed."""
    lines = text.splitlines(keepends=True)
    start = next((i for i, line in enumerate(lines) if re.match(rf"^{re.escape(section)}:\s*(#.*)?$", line)), None)
    if start is None:
        raise Refused(f"config section {section} not found")
    for i in range(start + 1, len(lines)):
        line = lines[i]
        if line.strip() and not line[0].isspace() and not line.lstrip().startswith("#"):
            break                                          # the next top-level section
        m = re.match(rf"^(\s+){re.escape(key)}:\s*[0-9.]+\s*(#.*)?$", line.rstrip("\n"))
        if m and len(m.group(1)) == 2:
            was = (m.group(2) or "").lstrip("#").strip()
            lines[i] = f"{m.group(1)}{key}: {value}  # {note}" + (f"; {was}" if was else "") + "\n"
            return "".join(lines)
    raise Refused(f"{section}.{key} not found in its section")


def _validate(file: str, data: dict) -> None:
    if file == "lab.yaml":
        from lab.config import LabConfig

        LabConfig.model_validate(data)
    else:
        from risk_gate.limits import RiskLimits

        RiskLimits.model_validate(data)


def _git(runner: Runner, root: Path, *args: str) -> tuple[int, str]:
    done = runner(["git", "-C", str(root), *AUTHOR, *args], capture_output=True, text=True, errors="replace",
                  timeout=120)
    return done.returncode, ((done.stdout or "") + (done.stderr or "")).strip()


def tighten(order: dict, *, root: Path = ROOT, runner: Runner = subprocess.run,
            now: Optional[Callable[[], datetime]] = None) -> tuple[int, str]:
    """Lower one limit and record it: the config value, a line in
    docs/dashboard-rulings.md, one commit, pushed to the server's repository
    (the laptop pulls it). Refused unless the checkout is clean and in step
    with that repository, the value is below the one in the file NOW, and the
    edited file passes the same model the programs load it with."""
    import copy

    import yaml

    from zoneinfo import ZoneInfo

    account, file, section, key, floor, ceiling = LIMITS[order["limit"]]
    when = (now or (lambda: datetime.now(timezone.utc)))().astimezone(ZoneInfo("America/New_York"))
    path, rulings = root / "config" / file, root / RULINGS
    code, out = _git(runner, root, "status", "--porcelain", "--", f"config/{file}", RULINGS)
    if code != 0 or out:
        raise Refused(f"the server's checkout has local changes to config/{file} or {RULINGS}: {out[:200]}")
    code, out = _git(runner, root, "fetch", "-q", "origin")
    if code != 0:
        raise Refused(f"git fetch failed: {out[:200]}")
    heads = [_git(runner, root, "rev-parse", ref) for ref in ("HEAD", "origin/main")]
    if any(c != 0 for c, _ in heads) or heads[0][1] != heads[1][1]:
        raise Refused("the server's checkout is not in step with its repository: deploy first, then try again")
    text = path.read_text(encoding="utf-8")
    before = yaml.safe_load(text)
    current = Decimal(str(before[section][key])) * 100
    new_pct = Decimal(order["value"])
    if not new_pct < current:
        raise Refused(f"not a tightening: {account}'s {key} is {current.normalize()}% now")
    fraction = format((new_pct / 100).normalize(), "f")
    note = (f"{current.normalize()}% -> {new_pct}%: dashboard ruling {when:%Y-%m-%d} "
            f"({order['reason'].strip()[:60]})")
    edited = replace_leaf(text, section, key, fraction, note)
    after = yaml.safe_load(edited)
    expected = copy.deepcopy(before)
    expected[section][key] = yaml.safe_load(fraction)
    if after != expected:
        raise Refused("the edit changed more than the one value: nothing written")
    try:
        _validate(file, after)
    except Exception as error:  # noqa: BLE001 - the model refuses it: nothing written
        raise Refused(f"the new config does not validate: {type(error).__name__}: {str(error)[:200]}")
    line = (f"- {when:%Y-%m-%d %H:%M} ET: {account} {key} ({file} {section}) {current.normalize()}% -> {new_pct}%. "
            f"Reason: {order['reason'].strip()}. Requested by {order['login']} from the dashboard; code checked by "
            "the fixer. Effective at the program's next start. To fold into CLAUDE.md.\n")
    old_rulings = rulings.read_text(encoding="utf-8") if rulings.exists() else ""
    path.write_text(edited, encoding="utf-8")
    rulings.write_text(old_rulings + line, encoding="utf-8")
    message = (f"Ruling {when:%Y-%m-%d} (dashboard): {account} {key} {current.normalize()}% -> {new_pct}%\n\n"
               f"{order['reason'].strip()}\n\nRequested by {order['login']} from the dashboard (request "
               f"{order['id']}); the one-time code was checked by the fixer. Tighten-only from the phone "
               "(human ruling 2026-12-15); loosening is a laptop ruling.")
    code, out = _git(runner, root, "add", "--", f"config/{file}", RULINGS)
    if code == 0:
        code, out = _git(runner, root, "commit", "-q", "-m", message, "--", f"config/{file}", RULINGS)
    if code != 0:
        path.write_text(text, encoding="utf-8")
        rulings.write_text(old_rulings, encoding="utf-8")
        _git(runner, root, "reset", "-q", "--", f"config/{file}", RULINGS)
        raise Refused(f"the commit failed, the files are restored: {out[:200]}")
    _, sha = _git(runner, root, "rev-parse", "--short", "HEAD")
    code, out = _git(runner, root, "push", "-q", "origin", "HEAD:main")
    if code != 0:
        return 1, (f"{account} {key}: {current.normalize()}% -> {new_pct}% committed as {sha} on the server, but the "
                   f"push to its repository FAILED ({out[:200]}): the laptop must pull it before its next push")
    return 0, (f"{account} {key}: {current.normalize()}% -> {new_pct}%, commit {sha} pushed to the server's "
               "repository; effective at the program's next start. GitHub is behind until the laptop pulls.")


# -- a deploy: one proposed fix, fast-forwarded onto main (step 6c) --------------------------

def rules():
    """The investigator's own rules (``classify``, ``suite_window``,
    ``NO_WRITE``), read from the deployed tree this executor runs from."""
    name = "investigator_rules"
    if name in sys.modules:
        return sys.modules[name]
    spec = importlib.util.spec_from_file_location(name, ROOT / "ops" / "investigator" / "investigate.py")
    module = importlib.util.module_from_spec(spec)
    sys.modules[name] = module                          # its dataclasses look themselves up there
    try:
        spec.loader.exec_module(module)
    except BaseException:
        del sys.modules[name]
        raise
    return module


def _show(runner: Runner, root: Path, ref: str) -> Callable[[str], str]:
    def read(name: str) -> str:
        code, out = _git(runner, root, "show", f"{ref}:{name}")
        return out if code == 0 else ""
    return read


def deploy(order: dict, *, root: Path = ROOT, proposals: Path = PROPOSALS, suite: Path = SUITE,
           runner: Runner = subprocess.run, now: Optional[Callable[[], datetime]] = None) -> tuple[int, str, dict]:
    """Fast-forward main to the approved commit, after checking it from git
    and the suite's result (the module's docstring lists every check).
    Returns (exit, what happened, facts); a check that fails is Refused and
    nothing has changed."""
    inv = rules()
    when = (now or (lambda: datetime.now(timezone.utc)))()
    sha, branch = order["commit"], f"fix/{order['report_id'][:12]}"
    facts: dict = {"branch": branch, "commit": sha}
    if not inv.suite_window(when):
        raise Refused("outside the deploy window (weekdays 16:30-08:00 ET, any time at a weekend): nothing changed")
    try:
        result = json.loads((suite / f"{sha}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise Refused(f"no test-suite result for this commit ({type(error).__name__})")
    if not isinstance(result, dict) or result.get("sha") != sha or result.get("status") != "passed" \
            or result.get("failures") or result.get("errors") or not result.get("tests"):
        raise Refused("the test suite did not pass on exactly this commit")
    code, out = _git(runner, root, "status", "--porcelain", "--untracked-files=no")
    if code != 0 or out:
        raise Refused(f"the server's checkout has local changes: {out[:200]}")
    code, out = _git(runner, root, "fetch", "-q", "origin")
    if code != 0:
        raise Refused(f"git fetch failed: {out[:200]}")
    heads = [_git(runner, root, "rev-parse", ref) for ref in ("HEAD", "origin/main")]
    if any(c != 0 for c, _ in heads) or heads[0][1] != heads[1][1]:
        raise Refused("the server's checkout is not in step with its repository: deploy from the laptop first")
    head = heads[0][1]
    code, out = _git(runner, root, "-c", "safe.directory=*", "fetch", "-q", "--no-tags", "--upload-pack",
                     UPLOAD_PACK, str(proposals), f"refs/heads/{branch}")
    if code != 0:
        raise Refused(f"{branch} could not be read from the investigator's repository: {out[:200]}")
    code, fetched = _git(runner, root, "rev-parse", "FETCH_HEAD")
    if code != 0 or fetched != sha:
        raise Refused(f"{branch} has moved on since you approved it (a reply writes a new commit): approve the new one")
    code, parents = _git(runner, root, "rev-list", "--parents", "-n", "1", sha)
    if code != 0 or parents.split() != [sha, head]:
        raise Refused(f"the fix is not one commit on today's main ({head[:12]}): the code moved since it was "
                      "written. Reply to ask the investigator for a fix on today's code")
    code, out = _git(runner, root, "diff", "--name-only", "--no-renames", head, sha)
    names = [n for n in out.splitlines() if n] if code == 0 else []
    if not names:
        raise Refused("the commit changes no file")
    laptop, golden = inv.classify(names, _show(runner, root, head), _show(runner, root, sha))
    if laptop:
        raise Refused(f"review on the laptop: it changes {', '.join(laptop[:6])}")
    if golden:
        raise Refused(f"it needs a golden replay before it ships (it touches {', '.join(golden[:6])}): the laptop's")
    code, out = _git(runner, root, "ls-tree", "-r", "--name-only", head)
    tracked = set(out.splitlines()) if code == 0 else set()
    clash = [n for n in names if n not in tracked and (root / n).exists()]
    if code != 0 or clash:
        raise Refused(f"the checkout holds an untracked file the fix adds: {', '.join(clash[:6]) or 'unreadable'}")
    facts.update(old=head, files=names)
    code, out = _git(runner, root, "push", "-q", "origin", f"{sha}:refs/heads/main")
    if code != 0:
        raise Refused(f"the server's repository refused the fast-forward ({out[:200]}): nothing changed")
    code, out = _git(runner, root, "merge", "-q", "--ff-only", sha)
    if code != 0:
        return 1, (f"main is now {sha[:12]} in the server's repository, but the checkout could NOT be moved "
                   f"({out[:200]}): run git pull --ff-only in ~/Agentic"), facts
    _, subject = _git(runner, root, "log", "-1", "--format=%s", sha)
    return 0, (f"Deployed {branch} ({subject[:100]}): main {head[:12]} -> {sha[:12]}, "
               f"{len(names)} file{'s' if len(names) != 1 else ''}: {', '.join(names[:8])}. Each program runs it from "
               "its next start; nothing was restarted. GitHub is behind until the laptop pulls."), facts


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
        now: Optional[Callable[[], datetime]] = None, deploy_paths: Optional[dict] = None) -> dict:
    """``deploy_paths`` (tests only): ``root``, ``proposals`` and ``suite`` for a deploy."""
    clock = now or (lambda: datetime.now(timezone.utc))
    result: dict = {"id": rid, "started_at": clock().isoformat(timespec="seconds")}
    out_path = results / f"{rid}.json" if ID.match(rid) else None
    try:
        if out_path is None:
            raise Refused("not a request id")
        if out_path.exists():
            raise Refused("already run: an approved order runs once")
        order = load_order(rid, approved, fixer_uid)
        result.update(action=order["action"], account=order["account"], login=order["login"],
                      reason=order["reason"])
        if order["action"] == "tighten":
            result.update(limit=order["limit"], value=order["value"])
            code, output = tighten(order, runner=runner, now=clock)
            result.update(exit=code, output=output)
            raise _Done()
        if order["action"] == "deploy":
            result.update(report_id=order["report_id"], commit=order["commit"])
            code, output, facts = deploy(order, runner=runner, now=clock, **(deploy_paths or {}))
            result.update(exit=code, output=output, **facts)
            raise _Done()
        argv, extra = command(order)
        env = {**os.environ, **extra}
        try:
            done = runner(argv, cwd=str(ROOT), env=env, capture_output=True, text=True, timeout=TIMEOUT_SECONDS)
            output = ((done.stdout or "") + (done.stderr or "")).strip()
            result.update(exit=done.returncode, output=output[-OUTPUT_CHARS:])
        except subprocess.TimeoutExpired:
            result.update(exit=124, output=f"the command did not finish in {TIMEOUT_SECONDS} s")
    except _Done:
        pass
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
        if result.get("limit"):
            what = f"tighten {result['limit']} to {result.get('value')}%"
        if result.get("action") == "deploy":
            what = f"deploy {result.get('branch') or 'fix/' + str(result.get('report_id', ''))[:12]}"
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
