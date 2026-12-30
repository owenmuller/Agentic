"""The dashboard's feed (human ruling 2026-12-09): everything the read-only
web process shows that needs the broker keys or another account's files,
computed with the code the reports already run, scrubbed of secrets and
written to ONE file in the feed's own (unmarked) directory.

Runs as the agentic account in a user timer (``ops/vps/dashboard-feed.*``):
never an ``agentic-*`` system unit, so the data guard refuses any write into
a marked tree. Read-only toward everything else: the ledgers as files, the
scoreboard's own sources (Alpaca daily bars, the main book's history and
positions, the broker's asset names), ``systemctl`` status.

Each section is computed apart; a section that fails is an ``errors`` line in
the feed and a yellow card (No Silent Data Gaps), never a missing number
passed off as zero.
"""
from __future__ import annotations

import json
import os
import re
import subprocess
from dataclasses import asdict
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Iterable, Optional
from zoneinfo import ZoneInfo

import datahealth
import datasafety

NY = ZoneInfo("America/New_York")
SOURCE = "dashboard feed"
FEED_NAME = "feed.json"
ASSET_CACHE = "asset_names.json"
#: the paper grades of the single-stock bar's turned-away ideas, kept so each idea's bars are
#: fetched at most once a day (human ruling 2026-12-21, night; ``lab.bar_shadow``)
BAR_SHADOW_CACHE = "bar_shadow.json"
#: each red strategy check's current stretch and what the human marked seen in it (human ruling
#: 2026-12-22, reading 5), in the feed's own directory
STRATEGY_MARKS = "strategy_seen.json"
#: units the health page shows (system units; the user timers are listed whole)
UNIT_PREFIX = "agentic-"
#: environment names whose values are secrets: every one is scrubbed from the feed
_SECRET_NAME = re.compile(r"(KEY|SECRET|TOKEN|WEBHOOK|PASSWORD|TOPIC|PASS|AUTH|CREDENTIAL|DSN|URL)", re.I)
_SECRET_PATTERNS = (
    re.compile(r"https://(?:discord(?:app)?\.com|canary\.discord\.com)/api/webhooks/\S+"),
    re.compile(r"\bsk-ant-[A-Za-z0-9_\-]{8,}"),
    re.compile(r"\b[PA]K[A-Z0-9]{16,}\b"),                     # Alpaca key ids
)


def feed_dir() -> Path:
    return Path(os.environ.get("DASHBOARD_FEED_DIR") or (Path.home() / "dashboard-feed"))


# -- secrets ------------------------------------------------------------------------------

def secret_values(environ: Optional[dict] = None, dotenv: Optional[Path] = None) -> list[str]:
    """Every value the feed must never carry: secret-named environment values
    and every value in the ``.env`` file (all of it, whatever its name)."""
    env = dict(os.environ if environ is None else environ)
    values = {v for k, v in env.items() if _SECRET_NAME.search(k) and v and len(v) >= 8}
    path = dotenv if dotenv is not None else Path(__file__).resolve().parents[2] / ".env"
    try:
        for line in path.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                value = line.split("=", 1)[1].strip().strip("'\"")
                if len(value) >= 8:
                    values.add(value)
    except OSError:
        pass
    return sorted(values, key=len, reverse=True)


def scrub(text: str, secrets: list[str]) -> str:
    from execution.logredact import redact

    for value in secrets:
        text = text.replace(value, "<redacted>")
    for pattern in _SECRET_PATTERNS:
        text = pattern.sub("<redacted>", text)
    return redact(text)


# -- helpers ------------------------------------------------------------------------------

def _series(d: dict) -> dict[str, float]:
    return {k.isoformat() if isinstance(k, date) else str(k): float(v) for k, v in sorted(d.items())}


def _row(row: Any) -> dict:
    out = {}
    for k, v in asdict(row).items():
        out[k] = v.isoformat() if isinstance(v, date) else v
    return out


def _card(card: Any) -> dict:
    return {"account": card.account, "label": card.label, "start": card.start.isoformat(),
            "end": card.end.isoformat(), "since": card.since.isoformat() if card.since else None,
            "goals": [{"name": g.name, "met": g.met, "value": g.value, "figures": dict(g.figures)}
                      for g in card.goals],
            "breaches": list(card.breaches), "notes": list(card.notes), "line": card.line(), "short": card.short()}


def cached_asset_name(directory: Path, lookup: Callable[[str], Optional[str]]) -> Callable[[str], Optional[str]]:
    """The broker's asset names, cached in the feed's own directory (a fund
    stays a fund): the board needs one per traded symbol, every run."""
    path = directory / ASSET_CACHE
    try:
        cache = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        cache = {}

    def name(symbol: str) -> Optional[str]:
        if symbol not in cache:
            value = lookup(symbol)
            if value is None:
                return None              # a failure is never cached as an answer
            cache[symbol] = value
            directory.mkdir(parents=True, exist_ok=True)
            tmp = path.with_suffix(".tmp")
            tmp.write_text(json.dumps(cache, sort_keys=True), encoding="utf-8")
            os.replace(tmp, path)
        return cache[symbol]

    return name


def _bar_known(directory: Path) -> dict:
    """The paper grades kept from earlier runs, by key; empty when there are none."""
    try:
        rows = json.loads((directory / BAR_SHADOW_CACHE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return {str(r["key"]): r for r in rows if isinstance(r, dict) and r.get("key")}


def _keep_bar_rows(directory: Path, found: dict) -> dict:
    """Write the graded rows to the feed's own directory and return the
    section for the feed without them (the page shows the summary)."""
    rows = found.get("rows")
    if rows:
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / BAR_SHADOW_CACHE
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(rows, sort_keys=True), encoding="utf-8")
        os.replace(tmp, path)
    return {k: v for k, v in found.items() if k != "rows"}


def strategy_marks(directory: Path, checks: list, now: Optional[datetime] = None,
                   audit: Optional[list] = None) -> None:
    """Stamp each red strategy check (a "shrink" or "retire") with ``since``,
    when its current red stretch began, and ``seen``, the worst recommendation
    the human marked seen in that stretch (the fixer's "seen" rows). The Inbox
    stops counting a seen card but keeps it red; it counts again when the
    recommendation worsens past what was seen, or when the check clears and
    later returns (a new ``since``; marks made before it never count). The
    state is one small file in the feed's own directory; if it is lost every
    red check starts a new stretch and counts again (the reading that shows
    more). Report only: no decision reads it."""
    from dashboard import digest as dg
    from dashboard.actions import read_audit

    path = directory / STRATEGY_MARKS
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        state = {}
    if not isinstance(state, dict):
        state = {}
    before = json.dumps(state, sort_keys=True)
    rows = read_audit(limit=2000) if audit is None else audit
    marks = [(a.at, a.target) for a in rows if a.action == "seen" and a.outcome == "seen"]
    stamp = (now or datetime.now(timezone.utc)).isoformat(timespec="seconds")
    for c in checks:
        if not isinstance(c, dict):
            continue
        slug = dg.strategy_slug(c.get("name"))
        if c.get("verdict") not in dg.STRATEGY_RED:
            state.pop(slug, None)          # cleared: a later return is a new stretch
            continue
        s = state.get(slug)
        if not isinstance(s, dict) or dg._at(s.get("since")) is None:
            s = state[slug] = {"since": stamp, "seen": None}
        s["verdict"] = c["verdict"]
        c["since"], c["seen"] = s["since"], s.get("seen")
        rank = dg.seen_rank(c, marks)
        s["seen"] = c["seen"] = next((v for v, r in dg.STRATEGY_RANK.items() if r == rank), None)
    if json.dumps(state, sort_keys=True) != before:
        directory.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(state, sort_keys=True), encoding="utf-8")
        os.replace(tmp, path)


def verdict_dates(arms: list, spy_days: list, today: date) -> None:
    """When each A/B test can first be ruled on (human ruling 2026-12-22):
    ``verdict_due``, the estimated day its 60th session falls on (a session
    counts when a plan was made that day while the test ran, either side of
    the coin), skipping the known holidays. An estimate for Progress, which
    says "about"; a verdict also needs 20 closed trades on each side. A test
    that needs its sessions on EACH side (``per_side``: the past-cases test)
    has its shorter side's count as ``sessions``, and about twice as many
    sessions to go as that side lacks (its coin is even)."""
    from dashboard import experiments

    for arm in arms:
        need, done = int(arm.get("need_sessions") or 0), int(arm.get("sessions") or 0)
        arm["verdict_due"] = None
        if not need or done >= need:
            continue
        base = [d for d in spy_days[-1:] if d <= today]
        for key, back in (("last_day", 0), ("start", 1)):
            try:
                base.append(date.fromisoformat(str(arm.get(key))) - timedelta(days=back))
            except ValueError:
                pass
        if base:
            left = (need - done) * (2 if arm.get("per_side") else 1)
            arm["verdict_due"] = experiments.add_sessions(max(base), left).isoformat()


def market_open(now: datetime) -> bool:
    local = now.astimezone(NY)
    return local.weekday() < 5 and (9, 25) <= (local.hour, local.minute) <= (16, 15)


# -- sections -----------------------------------------------------------------------------

def board_section(feed: dict, directory: Path) -> Any:
    """The Friday board, through the Friday command's own code."""
    from execution import AlpacaAdapter, AlpacaDailyBars
    from execution.market_data import UnservedSymbols
    from lab import goals, scoreboard as board_mod, scoreboard_run
    from lab.account import corrected

    broker = AlpacaAdapter()
    try:
        src = scoreboard_run.inputs(asset_name=cached_asset_name(directory, broker.asset_name))
        today = src.today
        last_month_end = today.replace(day=1) - timedelta(days=1)
        windows = [("month to date", today.replace(day=1), today),
                   (last_month_end.strftime("%B %Y"), last_month_end.replace(day=1), last_month_end),
                   ("3 months", None, today)]
        b = scoreboard_run.board(src, chase=False, bar_known=_bar_known(directory))
        # the single-stock bar's turned-away ideas on paper (human ruling 2026-12-21, night): report only
        feed["bar_shadow"] = _keep_bar_rows(directory, src.extra.get("bar_shadow") or {})
        # per $1 risked by holding period, and slippage (human request 2026-12-21, item 5)
        feed["attribution"] = src.extra.get("attribution") or {}
        # the strategy decay alarm (human request 2026-12-21, item 8): report only
        feed["decay"] = src.extra.get("decay") or []
        try:
            strategy_marks(directory, feed["decay"])
        except Exception as error:  # noqa: BLE001 - the cards then count (the reading that shows more)
            datahealth.report("dashboard feed", f"the strategy cards' seen marks could not be read "
                                                f"({type(error).__name__}: {error}); each red one counts")
        # the improvement plan's A/B arms by side (human rulings 2026-12-21): report only
        feed["arms"] = src.extra.get("arms") or []
        verdict_dates(feed["arms"], sorted(src.spy), today)
        try:
            cards = scoreboard_run.goal_scorecards(src.config, src.ai_events, windows)
            feed["goals"] = [_card(c) for c in cards]
        except Exception as error:  # noqa: BLE001
            _fail(feed, "goals", error)
        feed["today"] = today.isoformat()
        feed["board"] = {"rows": [_row(r) for r in b.rows], "text": board_mod.render(b, today),
                         "goal_cards": [list(x) for x in b.goal_cards], "twin_cards": [list(x) for x in b.twin_cards],
                         "twin_lines": list(b.twin_lines), "refusal_lines": list(b.refusal_lines),
                         "refusal_card": b.refusal_card, "planner_lines": list(b.planner_lines),
                         "r_lines": list(b.r_lines)}
        qqq: dict = {}
        start = src.extra.get("start") or (today - timedelta(days=120))
        for bar in AlpacaDailyBars(unserved=UnservedSymbols()).bars(
                "QQQ", datetime.combine(start - timedelta(days=14), datetime.min.time(), timezone.utc),
                datetime.now(timezone.utc)):
            qqq[date.fromisoformat(str(bar["t"])[:10])] = float(bar["c"])
        live_events = corrected(scoreboard_run.read_ledger(datasafety.lab_production_dir("live-mirror")
                                                           / "ledger.jsonl"))
        closes, flows = goals.live_closes(live_events, sorted(src.spy))
        feed["series"] = {
            "ai": _series(board_mod.daily_last(src.ai_events, "equity")),
            "ladder": _series(board_mod.daily_last(src.ladder_events, "equity")),
            "main": _series(src.main_equity),
            "momentum": _series(src.momentum),
            "live_index": _series(goals.index(closes, flows)),
            "live_close": _series(closes),
            "spy": _series(src.spy), "spmo": _series(src.spmo), "qqq": _series(qqq),
        }
        feed["live_flows"] = _series(flows)
        try:
            feed["main_positions"] = [{"symbol": p.symbol, "quantity": str(p.quantity),
                                       "market_value": str(p.market_value), "cost_basis": str(p.cost_basis),
                                       "asset_class": p.asset_class} for p in broker.get_positions()]
        except Exception as error:  # noqa: BLE001
            _fail(feed, "main book positions", error)
        return b
    finally:
        broker.close()


def _process_by_month(entries: Iterable[Any]) -> dict[str, dict[str, int]]:
    """month -> {right, n}: the AI trader's TRADE post-mortems judged right for
    the right reason (the scorecard's process line, trades only)."""
    out: dict[str, dict[str, int]] = {}
    for entry in entries:
        if entry.account != "ai-trader" or entry.kind != "trade" or not entry.resolved_at:
            continue
        cell = out.setdefault(str(entry.resolved_at)[:7], {"right": 0, "n": 0})
        cell["n"] += 1
        cell["right"] += entry.process == "right_reason"
    return dict(sorted(out.items()))


def learning_section(feed: dict) -> None:
    """The learning loop's figures, READ-ONLY (the Friday step opens
    hypotheses and re-checks the playbook; this never does)."""
    from learning import hypotheses, lessons, mining, playbook, scorecard
    from learning.journal import Journal

    data = datasafety.production_data_dir()
    if data is None:
        raise RuntimeError("no production data directory")
    today = datetime.now(timezone.utc).astimezone(NY).date()
    entries = Journal(data / "learning" / "journal.jsonl").entries()
    grades_path = data / "learning" / "idea_grades.jsonl"
    grades = [json.loads(l) for l in grades_path.read_text(encoding="utf-8").splitlines() if l.strip()] \
        if grades_path.exists() else []
    ledger = datasafety.lab_production_dir("ai-trader") / "ledger.jsonl"
    moves = [r for r in (json.loads(l) for l in ledger.read_text(encoding="utf-8").splitlines() if l.strip())
             if r.get("event") == "move_since_public"] if ledger.exists() else []
    score_lines, score_detail = scorecard.lines(grades, entries, moves, today)
    hyps = hypotheses.load(data / "learning" / "hypotheses.json")
    shadows = {h.id: hypotheses.evaluate(h, entries) for h in hyps}
    book = playbook.load(data / "learning" / "playbook.json")
    by_kind = mining.tally_by_kind(entries)
    feed["learning"] = {
        "journal": len(entries), "grades": len(grades),
        "scorecard": list(score_lines), "scorecard_detail": list(score_detail),
        # the AI trader's closed trades judged right for the right reason, by month resolved (Progress)
        "process_by_month": _process_by_month(entries),
        "flagged": [f"{kind}s where {c.label.replace('=', ' ').replace('_', ' ')}: {c.mean:+.1f} points a case "
                    f"(n {c.n})" for kind, cells in by_kind.items() for c in cells if c.flagged],
        "mining": mining.render(entries),
        "hypotheses": [{"id": h.id, "proposed_at": str(h.proposed_at), "account": h.account, "kind": h.kind,
                        "filter": str(h.filter), "rule": h.rule, "n": shadows[h.id].n,
                        "advantage": shadows[h.id].advantage, "ahead": shadows[h.id].ahead,
                        "eligible": shadows[h.id].eligible()} for h in hyps],
        "playbook": [{"id": l.get("id"), "account": l.get("account"), "lesson": l.get("lesson"),
                      "evidence": l.get("evidence"), "rule_proposal": playbook.is_rule_proposal(l),
                      "promoted": l.get("promoted")}
                     for l in playbook.active(book)],
        "new_this_week": new_patterns(entries, today),
        "main_cases": main_cases(lessons.with_lessons(entries, data / lessons.LESSONS_FILE), data / "audit.jsonl"),
    }


MAIN_CASE_KEYS = ("decision_id", "resolved_at", "thesis", "expected", "actual", "post_mortem", "lesson", "process",
                  "excess")


def main_cases(entries: list, audit_path: Path) -> list[dict]:
    """The main book's closed judged trades with a post-mortem, newest first,
    for the Trades tab's story cards (human rulings 2026-12-10). The journal
    has no symbol: each is joined to its decision record in the audit log,
    read raw, line by line (only decision records whose id is wanted are
    parsed). Their case folders come with the thesis checks (step 4)."""
    wanted = {e.decision_id: e for e in entries if e.account == "main" and e.kind == "trade"}
    decisions: dict[str, dict] = {}
    if wanted and audit_path.exists():
        with open(audit_path, encoding="utf-8") as handle:
            for line in handle:
                if '"kind":"decision"' not in line.replace(" ", ""):
                    continue
                try:
                    record = json.loads(line)
                except ValueError:
                    continue
                if record.get("decision_id") in wanted:
                    decisions[record["decision_id"]] = record
    out = []
    for decision_id, entry in wanted.items():
        record = decisions.get(decision_id) or {}
        research = record.get("research") or {}
        order = (record.get("gate") or {}).get("order") or {}
        tickers = research.get("tickers") or []
        out.append({**{k: getattr(entry, k) for k in MAIN_CASE_KEYS},
                    "symbol": order.get("symbol") or (tickers[0] if tickers else None),
                    "source": (record.get("signal") or {}).get("source_id"), "direction": research.get("direction"),
                    "confidence": research.get("confidence"), "opened": str(record.get("recorded_at") or "")[:10]})
    return sorted(out, key=lambda c: str(c.get("resolved_at")), reverse=True)


def new_patterns(entries: list, today: date) -> list[dict]:
    """Patterns flagged on the journal today that were NOT flagged on the
    journal as it stood seven days ago (cases resolved before then), in the
    miner's own order: the week's new findings, dated by the cases."""
    from learning import mining

    cutoff = (today - timedelta(days=7)).isoformat()
    before = {(kind, c.key) for kind, cells in
              mining.tally_by_kind([x for x in entries if str(x.resolved_at) < cutoff]).items()
              for c in cells if c.flagged}
    return [{"kind": kind, "key": [list(pair) for pair in c.key], "n": c.n, "mean": c.mean}
            for kind, cells in mining.tally_by_kind(entries).items() for c in cells
            if c.flagged and (kind, c.key) not in before]


def reviews_section(feed: dict) -> None:
    """The monthly AI trader reviews (the reports, not their facts files)."""
    directory = Path.home() / "agentic-scratch" / "reviews"
    out = []
    for path in sorted(directory.glob("ai-trader-*.txt")):
        if path.name.endswith(".facts.txt"):
            continue
        out.append({"month": path.stem.replace("ai-trader-", ""), "text": path.read_text(encoding="utf-8")[:60000]})
    feed["reviews"] = out


def _systemctl(*args: str) -> str:
    return subprocess.run(["systemctl", *args], capture_output=True, text=True, timeout=20, check=False).stdout


def units_section(feed: dict) -> None:
    """The units and timers: last run, result, next run (``systemctl``,
    read-only queries)."""
    props = "Id,Description,ActiveState,SubState,Result,ExecMainStatus,ExecMainStartTimestamp,ExecMainExitTimestamp," \
            "LastTriggerUSec,NextElapseUSecRealtime,UnitFileState,LoadState"
    out = {}
    for scope, flag in (("system", ()), ("user", ("--user",))):
        names = []
        for line in _systemctl(*flag, "list-units", "--all", "--plain", "--no-legend", "--type=service,timer").splitlines():
            name = line.split()[0] if line.split() else ""
            if scope == "system" and name.startswith(UNIT_PREFIX) or \
                    scope == "user" and (name.startswith("check-") or name.startswith("dashboard-")):
                names.append(name)
        if scope == "system":
            names.append("trading-dashboard.service")
        units = []
        if names:
            block: dict = {}
            for line in _systemctl(*flag, "show", "-p", props, *sorted(set(names))).splitlines() + [""]:
                if not line.strip():
                    if block:
                        units.append(block)
                    block = {}
                    continue
                key, _, value = line.partition("=")
                block[key] = value
        out[scope] = units
    feed["units"] = out


#: Home's accounts: (key, label, the Friday board's row name or None, feed series)
ACCOUNTS = (
    ("ai", "AI trader (paper)", "AI TRADER", "ai"),
    ("live", "Live mirror (Robinhood)", None, "live_index"),
    ("main", "Main book (paper)", "MAIN BOOK (account)", "main"),
    ("momentum", "Momentum sleeve (main book)", "MOMENTUM SLEEVE (main book; control)", "momentum"),
    ("ladder", "Leverage ladder (paper)", "LEVERAGE LADDER (benchmark)", "ladder"),
)


def _parse_series(series: dict) -> dict[date, float]:
    return {date.fromisoformat(k): float(v) for k, v in sorted(series.items())}


def home_rows(series: dict[str, dict], rows: list[dict]) -> list[dict]:
    """Each account's return today, month to date and since start, with
    SPY's over the same days. Since start (and against SPY, and max drawdown)
    is the Friday board's own row, unchanged, so Home and the board can never
    differ; today and month to date use the goals scorecard's own window
    functions on the same series (its month-to-date card). The live mirror
    has no board row: its index is the goals scorecard's (Modified Dietz
    around deposits)."""
    from lab import goals
    from lab import scoreboard as board_mod

    by_name = {r["name"]: r for r in rows}
    spy = _parse_series(series.get("spy") or {})
    out = []
    for key, label, row_name, series_key in ACCOUNTS:
        s = _parse_series(series.get(series_key) or {})
        entry: dict = {"key": key, "label": label, "as_of": max(s).isoformat() if s else None}
        if s:
            last = max(s)
            # the goals scorecard's own window rule (from the close before the
            # window's first day), so month to date matches its card
            for name, first_day in (("today", last), ("mtd", last.replace(day=1))):
                ret, a, b = goals.window_return(s, first_day, last)
                entry[name] = ret
                entry[f"{name}_spy"] = None if a is None else goals._spy_between(spy, a, b)
                entry[f"{name}_from"] = None if a is None else a.isoformat()
        row = by_name.get(row_name) if row_name else None
        if row is not None:
            entry.update(since=row.get("ret"), since_vs_spy=row.get("vs_spy"), max_dd=row.get("max_dd"),
                         start=row.get("start"), sessions=row.get("sessions"))
            entry["since_spy"] = (None if row.get("ret") is None or row.get("vs_spy") is None
                                  else row["ret"] - row["vs_spy"])
        elif key == "live" and len(s) >= 2:
            first, last = min(s), max(s)
            ret, _, _ = goals.window_return(s, first, last)
            spy_ret = goals._spy_between(spy, first, last)
            entry.update(since=ret, since_spy=spy_ret, start=first.isoformat(), sessions=len(s),
                         since_vs_spy=None if ret is None or spy_ret is None else ret - spy_ret,
                         max_dd=board_mod.max_drawdown(s))
        out.append(entry)
    return out


def _state(account: str) -> dict:
    path = datasafety.lab_production_dir(account) / "state.json"
    return json.loads(path.read_text(encoding="utf-8")) if path.exists() else {}


def _level(label: str, equity: Optional[float], trip: Optional[float], tripped: bool, basis: str,
           span: Optional[float] = None) -> dict:
    """``span`` is how far below its reference the trip sits (0.12 for a 12%
    switch), so a reader can say how near the equity is in the switch's own
    terms."""
    distance = None if equity is None or trip is None or equity <= 0 else equity / trip - 1
    return {"label": label, "equity": equity, "trip": trip, "distance": distance, "tripped": tripped, "basis": basis,
            "span": span}


def kill_section(feed: dict) -> None:
    """Every kill switch's trip level and the distance to it, from the
    accounts' own state files and cap tables (read-only)."""
    from lab.config import LabConfig, account_limits
    from risk_gate.limits import RiskLimits

    config = LabConfig.load()
    series = feed.get("series") or {}

    def last(key: str) -> Optional[float]:
        s = series.get(key) or {}
        return float(s[max(s)]) if s else None

    out = []
    for name in ("ai-trader", "ladder"):
        account = config.accounts.get(name)
        if account is None:
            continue
        state = _state(name)
        hwm = float(state.get("high_water_mark") or 0) or None
        snaps = [e for e in scoreboard_events(name) if e.get("event") == "snapshot"]
        equity = float(snaps[-1]["equity"]) if snaps else None
        halted = (datasafety.lab_production_dir(name) / "HALT").exists()
        if account.kill_switch:
            fraction = float(account_limits(account).kill_switch.drawdown_from_high_water_mark)
            level = _level(f"{account.label}: kill switch", equity, None if hwm is None else hwm * (1 - fraction),
                           bool(state.get("kill_switch_tripped")), f"{fraction:.0%} below the high-water mark {hwm:,.2f}"
                           if hwm else "no high-water mark yet", span=fraction)
        else:
            alert = float(account.drawdown_alert) if account.drawdown_alert else None
            level = _level(f"{account.label}: no kill switch (the benchmark); urgent alert", equity,
                           None if hwm is None or alert is None else hwm * (1 - alert), False,
                           f"alert {alert:.0%} below the high-water mark {hwm:,.2f}" if hwm and alert else "", span=alert)
        level["halted"] = halted
        out.append(level)
    live = config.live_mirror
    if live is not None:
        state = _state("live-mirror")
        engine = state.get("engine") or {}
        equity = last("live_close")
        start = float(engine.get("starting_equity") or 0) or None
        hwm = float(state.get("high_water_mark") or 0) or None
        tripped = bool(state.get("kill_switch_tripped"))
        halted = (datasafety.lab_production_dir("live-mirror") / "HALT").exists()
        for label, trip, basis, span in (
                ("Live mirror: kill switch on starting equity", None if start is None
                 else start * (1 - float(live.kill_fraction)),
                 f"{float(live.kill_fraction):.0%} below starting equity {start:,.2f} (deposits included)"
                 if start else "no starting equity yet", float(live.kill_fraction)),
                ("Live mirror: the gate's kill switch", None if hwm is None else hwm * 0.88,
                 f"12% below the high-water mark {hwm:,.2f}" if hwm else "no high-water mark yet", 0.12),
                ("Live mirror: daily loss limit", None if not engine.get("day_start_equity")
                 else float(engine["day_start_equity"]) * (1 - float(live.daily_loss_fraction)),
                 f"{float(live.daily_loss_fraction):.0%} below the prior close {float(engine['day_start_equity']):,.2f}"
                 f" (day {engine.get('day')})" if engine.get("day_start_equity") else "",
                 float(live.daily_loss_fraction))):
            level = _level(label, equity, trip, tripped if "daily" not in label else False, basis, span)
            level["halted"] = halted
            out.append(level)
    data = datasafety.production_data_dir()
    if data is not None and (data / "session_state.json").exists():
        state = json.loads((data / "session_state.json").read_text(encoding="utf-8"))
        hwm = float(state.get("high_water_mark") or 0) or None
        fraction = float(RiskLimits.load().kill_switch.drawdown_from_high_water_mark)
        out.append(_level("Main book: kill switch (covers every sleeve, momentum included)", last("main"),
                          None if hwm is None else hwm * (1 - fraction), bool(state.get("kill_switch_tripped")),
                          f"{fraction:.0%} below the high-water mark {hwm:,.2f}" if hwm else "", span=fraction))
        mech = float(state.get("mechanical_high_water_mark") or 0) or None
        out.append({"label": "Main book: mechanical sleeve breaker", "equity": None, "trip": None, "distance": None,
                    "tripped": bool(state.get("mechanical_halted")),
                    "basis": f"25% below the sleeve's own high-water mark {mech:,.2f}" if mech else ""})
    feed["kill"] = out


def momentum_section(feed: dict) -> None:
    """The momentum sleeve: holdings (net momentum fills from the audit log,
    read raw line by line - the log's own ``trails()`` re-reads the file per
    decision - valued at the broker's price for the name), the month's plan,
    and the daily line of every book (v1.1 live, modelled, each shadow,
    SPMO) as the momentum prep writes it."""
    data = datasafety.production_data_dir()
    if data is None:
        raise RuntimeError("no production data directory")
    directory = data / "momentum"
    ids: dict[str, str] = {}
    fills: list[dict] = []
    with open(data / "audit.jsonl", "r", encoding="utf-8") as handle:
        for line in handle:
            # cheap substring tests first (the log is ~50 MB); the fields decide
            if "momentum" in line and "decision" in line:
                record = json.loads(line)
                if record.get("kind") == "decision" and (record.get("sizing") or {}).get("strategy") == "momentum":
                    ids[record["decision_id"]] = str(((record.get("gate") or {}).get("order") or {}).get("symbol", ""))
            elif '"fill"' in line:
                record = json.loads(line)
                if record.get("kind") == "fill":
                    fills.append(record)
    held: dict[str, dict] = {}
    for f in fills:
        symbol = ids.get(f.get("decision_id"))
        if not symbol:
            continue
        sign = 1 if f.get("side") == "buy" else -1
        h = held.setdefault(symbol, {"symbol": symbol, "quantity": 0.0, "cost": 0.0, "first": f["recorded_at"][:10]})
        h["quantity"] += sign * float(f["filled_quantity"])
        h["cost"] += sign * float(f["filled_value"])
    prices = {p["symbol"]: float(p["market_value"]) / float(p["quantity"])
              for p in feed.get("main_positions") or [] if float(p.get("quantity") or 0)}
    holdings = []
    for h in held.values():
        if h["quantity"] <= 1e-6:
            continue
        price = prices.get(h["symbol"])
        h["value"] = None if price is None else h["quantity"] * price
        holdings.append(h)
    plans = sorted(directory.glob("plan-*.json"))
    plan = json.loads(plans[-1].read_text(encoding="utf-8")) if plans else None
    state = json.loads((data / "momentum_state.json").read_text(encoding="utf-8")) \
        if (data / "momentum_state.json").exists() else {}
    lines = [json.loads(l) for l in (directory / "daily.jsonl").read_text(encoding="utf-8").splitlines() if l.strip()] \
        if (directory / "daily.jsonl").exists() else []
    feed["momentum"] = {"holdings": sorted(holdings, key=lambda h: -(h["value"] or 0)), "plan": plan,
                        "state": {k: state.get(k) for k in ("month", "sessions", "done", "note")},
                        "daily": lines[-1] if lines else None,
                        "since": {line["day"]: line.get("since") or {} for line in lines if line.get("day")}}


def memo_section(feed: dict, data: Optional[Path] = None) -> None:
    """The Friday portfolio memo (design 1.6), read as a file: the latest
    week's JSON the weekly wrote into the production data directory. None
    before the first one."""
    data = data or datasafety.production_data_dir()
    if data is None:
        raise RuntimeError("no production data directory")
    files = sorted((data / "memo").glob("*-W*.json"))
    feed["memo"] = json.loads(files[-1].read_text(encoding="utf-8")) if files else None


def simple_section(feed: dict, data: Optional[Path] = None) -> None:
    """The simple trend shadows (human request 2026-12-21, item 9), read as a
    file: the value paths the momentum prep writes, against the feed's own
    series. Empty before the prep's first run wrote the file (after that it is
    rewritten every run; a failing step is the prep's own yellow card)."""
    from dashboard import simple

    data = data or datasafety.production_data_dir()
    if data is None:
        raise RuntimeError("no production data directory")
    path = data / "simple" / "paths.json"
    feed["simple"] = (simple.figures(json.loads(path.read_text(encoding="utf-8")), feed.get("series") or {})
                      if path.exists() else [])


def scoreboard_events(account: str) -> list[dict]:
    from lab import scoreboard_run

    return scoreboard_run.read_ledger(datasafety.lab_production_dir(account) / "ledger.jsonl")


def alerts_section(feed: dict, days: int = 14) -> None:
    """Every card attempt of the last ``days`` days from every process's
    alert ledger (the same files ``python -m orchestrator alerts`` merges)."""
    since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")
    production = datasafety.production_data_dir()
    paths = [datasafety.scratch_data_dir() / "alerts_ledger.jsonl"]
    if production is not None:
        paths.append(production / "alerts_ledger.jsonl")
        paths += sorted(datasafety.lab_data_root().glob("*/alerts_ledger.jsonl"))
    # the feed of record's own cards (its data gaps, the Friday letter): human
    # ruling 2026-12-21, so its data cards are no longer read as test runs
    own = feed_dir() / "alerts_ledger.jsonl"
    paths.append(own)
    rows = []
    for path in paths:
        if not path.exists():
            continue
        source = path.parent.name if path.parent.parent == datasafety.lab_data_root() else (
            "main" if production is not None and path.parent == production else
            "dashboard" if path == own else "scratch")
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if row.get("at", "") >= since:
                rows.append({"at": row["at"], "source": source, "channel": row.get("channel", ""),
                             "tier": row.get("tier", ""), "type": row.get("type", ""), "title": row.get("title", ""),
                             "delivered": bool(row.get("delivered")), "reason": row.get("reason", ""),
                             **({"resolves": row["resolves"], "key": row.get("key", "")}
                                if row.get("resolves") else {})})
    produced = {(r["at"], r["type"], r["channel"]) for r in rows if r["source"] != "scratch"}
    rows = [r for r in rows if r["source"] != "scratch" or (r["at"], r["type"], r["channel"]) not in produced]
    if production is not None:
        sec_recoveries(rows, production / "run.log")
    feed["alerts"] = sorted(rows, key=lambda r: r["at"], reverse=True)


#: how much of the main book's run log is read for a failed SEC read's recovery: about two weeks of
#: lines, far more than the two days of cards that are looked up
RUN_LOG_TAIL = 2_000_000
RECOVERY_DAYS = 2


def sec_recoveries(rows: list[dict], log: Path, now: Optional[datetime] = None) -> None:
    """A failed SEC read is grey on the Inbox once a later read the same day
    succeeded (human ruling 2026-12-30, item 4): each such #urgent card of the
    last two days gets ``recovered_at``, the first later ``POLL <source> ok``
    line of the main book's run log (``digest.recovery``). The log is read
    only when there is such a card. A log that cannot be read is reported and
    marks nothing, so the card stays red."""
    from dashboard import digest as dg

    since = ((now or datetime.now(timezone.utc)) - timedelta(days=RECOVERY_DAYS)).isoformat(timespec="seconds")
    cards = [r for r in rows if r["at"] >= since and dg.sec_read(r)]
    if not cards:
        return
    try:
        with log.open("rb") as handle:
            handle.seek(0, os.SEEK_END)
            size = handle.tell()
            handle.seek(max(0, size - RUN_LOG_TAIL))
            lines = handle.read().decode("utf-8", errors="replace").splitlines()
    except OSError as error:
        datahealth.report("dashboard feed", f"the main book's run log could not be read ({type(error).__name__}), "
                                            f"so a failed SEC read stays red whether or not it recovered")
        return
    if size > RUN_LOG_TAIL:
        lines = lines[1:]                      # the first line of a tail is cut short
    for card in cards:
        back = dg.recovery(card, lines)
        if back is not None:
            card["recovered_at"] = back.isoformat(timespec="seconds")


#: self-healing Tier 1 logs (ruling 2026-12-10): the fixer's restarts (its own
#: state directory, world-readable) and the check runner's re-runs
FIXER_LOG = Path("/var/lib/agentic-fixer/actions.jsonl")
RECHECK_LOG = Path.home() / "checks" / "selfheal.jsonl"


def selfheal_section(feed: dict, days: int = 14, paths: tuple[Path, ...] = (FIXER_LOG, RECHECK_LOG)) -> None:
    """What self-healing Tier 1 did (T1-restart, T1-recheck), newest first.
    A missing log is no gap: the fixer is not installed yet, or nothing has
    ever been re-run (the files are written on the first action)."""
    since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")
    rows = []
    for path in paths:
        if not path.exists():
            continue
        for line in path.read_text(encoding="utf-8").splitlines():
            try:
                row = json.loads(line)
            except ValueError:
                continue
            if str(row.get("at", "")) >= since:
                rows.append({k: str(row.get(k, "")) for k in ("at", "id", "target", "outcome", "text")})
    feed["selfheal"] = sorted(rows, key=lambda r: r["at"], reverse=True)


def actions_section(feed: dict, days: int = 2, path: Optional[Path] = None,
                    results: Optional[Path] = None) -> None:
    """What the fixer decided about the dashboard's requests (steps 5b-5c),
    newest first: the Inbox shows a refused high-risk request red and every
    action taken grey. A missing log is no gap (no request yet). Never the
    code: the fixer does not write it. A request the fixer STARTED carries
    the executor's result when there is one (``exit``, ``finished_at`` and
    the output's last line): a non-zero exit is red on the Inbox, once, as
    the request that did not go through, never also as a stopped program
    (human ruling 2026-12-15)."""
    from dashboard.actions import AUDIT, RESULTS, read_audit, read_result

    since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")
    rows = []
    for a in read_audit(path or AUDIT, limit=200):
        if a.at < since:
            continue
        row = {"at": a.at, "id": a.id, "action": a.action, "target": a.target, "outcome": a.outcome, "why": a.why}
        if a.outcome == "started":
            done = read_result(a.id, results or RESULTS)
            if done is not None:
                lines = [line for line in str(done.get("output", "")).splitlines() if line.strip()]
                row["result"] = {"exit": done.get("exit"), "finished_at": str(done.get("finished_at", "")),
                                 "last": (lines[-1] if lines else "")[:300]}
        rows.append(row)
    feed["actions"] = rows


#: GitHub's main as the laptop last pushed it, kept in the server's repository (the laptop's deploy
#: pushes it with every push: ``git push vps main refs/remotes/origin/main:refs/github/main``)
GITHUB_REF = "refs/github/main"


def github_section(feed: dict, root: Optional[Path] = None) -> None:
    """How many commits the server's repository has on main that GitHub
    does not (step 6c: a deploy or a tightening from the phone), read-only.
    The server has no GitHub credentials, so GitHub's main is the ref the
    laptop leaves; without it the count is unknown and this section fails
    loudly (a data card), never a silent zero."""
    root = root or ROOT

    def git(*args: str) -> str:
        out = subprocess.run(["git", *args], capture_output=True, text=True, timeout=20, check=False)
        if out.returncode != 0:
            raise RuntimeError(f"git {' '.join(args[-3:])} failed: {out.stderr.strip()[:200]}")
        return out.stdout.strip()

    repo = git("-C", str(root), "remote", "get-url", "origin")
    count = int(git("--git-dir", repo, "rev-list", "--count", f"{GITHUB_REF}..refs/heads/main"))
    subjects = git("--git-dir", repo, "log", "--format=%s", "-n", "5", f"{GITHUB_REF}..refs/heads/main")
    feed["github"] = {"behind": count, "subjects": [s for s in subjects.splitlines() if s]}


ROOT = Path(__file__).resolve().parents[2]
EXPERIMENTS = ROOT / "config" / "experiments.yaml"
UNLOCK_STATUS = "sizing_unlock.json"           # written by `python -m orchestrator weekly`
LETTER_MARKER = "letter-sent-{week}"
#: the Inbox's checklists (human request 2026-12-21) and the server state that ends one
CHECKLISTS = ROOT / "config" / "inbox_checklists.yaml"
REBOOT_FLAG = Path("/var/run/reboot-required")
UPTIME = Path("/proc/uptime")


def checklists_section(feed: dict, now: datetime) -> None:
    """``config/inbox_checklists.yaml`` for the Inbox, and ``host``: whether a
    restart is pending and when the server last started (how a restart
    checklist knows it is done)."""
    import yaml

    from dashboard import checklists

    raw = yaml.safe_load(CHECKLISTS.read_text(encoding="utf-8")) if CHECKLISTS.exists() else []
    feed["checklists"] = checklists.load(raw)
    feed["host"] = host_state(now)


def host_state(now: datetime, *, flag: Path = REBOOT_FLAG, uptime: Path = UPTIME) -> dict:
    try:
        booted = (now - timedelta(seconds=float(uptime.read_text(encoding="utf-8").split()[0])))
        booted_at: Optional[str] = booted.isoformat(timespec="seconds")
    except (OSError, ValueError, IndexError):
        booted_at = None
    return {"reboot_required": flag.exists(), "booted_at": booted_at}


def _parsed_series(feed: dict) -> dict[str, dict[date, float]]:
    return {k: _parse_series(v or {}) for k, v in (feed.get("series") or {}).items()}


def experiments_section(feed: dict, today: date) -> None:
    """The Experiments tab: ``config/experiments.yaml`` with each card's
    progress from the ledgers, the feed's own sections and the weekly's
    sizing-unlock file (read-only)."""
    from lab.account import corrected

    from dashboard import experiments

    data = datasafety.production_data_dir()
    unlock = None
    if data is not None and (data / UNLOCK_STATUS).exists():
        unlock = json.loads((data / UNLOCK_STATUS).read_text(encoding="utf-8"))
    feed["experiments"] = experiments.compute(
        experiments.load(EXPERIMENTS), series=_parsed_series(feed), momentum=feed.get("momentum") or {},
        learning=feed.get("learning") or {}, paper=scoreboard_events("ai-trader"),
        live=corrected(scoreboard_events("live-mirror")), unlock=unlock, today=today)


def ruling_subjects(since: date) -> list[str]:
    """This week's commit subjects (read-only ``git log``); the letter keeps
    the rulings."""
    out = subprocess.run(["git", "-C", str(ROOT), "log", f"--since={since.isoformat()} 00:00", "--format=%s"],
                         capture_output=True, text=True, timeout=20, check=False)
    if out.returncode != 0:
        raise RuntimeError(f"git log failed: {out.stderr.strip()[:200]}")
    return [line for line in reversed(out.stdout.splitlines()) if line.strip()]


def letter_section(feed: dict, directory: Path, now: datetime, *, send: bool) -> None:
    """The week's letter for Today, sent to #reports once after
    Friday's close. Not sent while a section it reads failed (the next run
    retries), nor by a hand run into another directory."""
    from lab.account import corrected

    from dashboard import letter, views

    week = letter.monday(now.astimezone(NY).date())
    rows = views.trades(scoreboard_events("ai-trader"), corrected(scoreboard_events("live-mirror")))
    built = letter.build(series=_parsed_series(feed), rows=rows, learning=feed.get("learning") or {},
                         rulings=ruling_subjects(week), experiments=(feed.get("experiments") or {}).get("active") or [],
                         now=now)
    marker = directory / LETTER_MARKER.format(week=built["week"])
    failed = [x for x in feed.get("errors") or [] if x.split(":")[0] in ("board", "learning", "experiments")]
    built["sent"] = marker.exists()
    if send and built["final"] and not built["sent"] and not failed:
        from execution import cards
        from execution.alerts import Alerter

        alerter = Alerter(status_path=directory / "alerts_status.json")
        try:
            queued = alerter.card(f"friday-letter-{built['week']}", cards.Card(
                account="Friday letter", happened=built["title"], status=cards.GOOD,
                lines=tuple(built["sentences"]), channel=cards.DAILY))
        finally:
            alerter.close()
        if queued:
            directory.mkdir(parents=True, exist_ok=True)
            marker.write_text(now.isoformat(), encoding="utf-8")
            built["sent"] = True
        else:
            datahealth.report(SOURCE, "the Friday letter could not be queued for #reports; the next run retries")
    feed["letter"] = built


def _fail(feed: dict, section: str, error: BaseException) -> None:
    message = f"{section}: {type(error).__name__}: {str(error)[:200]}"
    feed.setdefault("errors", []).append(message)
    datahealth.report(SOURCE, message)


# -- plain-English rewrites (the overhaul, decision 4) -------------------------------------

def rewrite_items(feed: dict, root: Optional[Path] = None) -> list[tuple[str, str, str, str]]:
    """Every (case, field, text, symbol) the Trades tab shows a rewrite for,
    newest first: each AI-trader case's thesis and lesson (its case file),
    then each main-book judged trade's (the feed's ``main_cases``)."""
    from dashboard import views

    src = views.Sources(root or ROOT, feed_dir() / FEED_NAME)
    out: list[tuple[str, str, str, str]] = []
    opened = [r for r in src.library_index() if r.get("event") == "opened" and r.get("folder")]
    for r in sorted(opened, key=lambda r: str(r.get("at")), reverse=True):
        parts = src.library_case(str(r["folder"]))
        pre = next(((x.get("data") or {}) for x in parts if x.get("part") == "pre_trade"), {})
        review = next(((x.get("data") or {}) for x in parts if x.get("part") == "review"), {})
        backfill = next(((x.get("data") or {}) for x in parts if x.get("part") == "lesson"), {})
        plan, prop = pre.get("plan") or {}, pre.get("proposal") or {}
        symbol = str(plan.get("symbol") or prop.get("symbol") or r.get("symbol") or "")
        thesis = str(plan.get("thesis") or prop.get("thesis") or "")
        lesson = str(review.get("lesson") or backfill.get("lesson") or "")
        out += [(str(r["folder"]), "thesis", thesis, symbol), (str(r["folder"]), "lesson", lesson, symbol)]
    for c in ((feed.get("learning") or {}).get("main_cases")) or []:
        case = f"main-{c.get('decision_id')}"
        out += [(case, "thesis", str(c.get("thesis") or ""), str(c.get("symbol") or "")),
                (case, "lesson", str(c.get("lesson") or ""), str(c.get("symbol") or ""))]
    from learning.writer import LUCK_LESSON

    # code's own luck lesson is plain already: shown as written, never sent
    return [i for i in out if i[2].strip() and i[2].strip() != LUCK_LESSON]


def _rewrite_call() -> Callable[[str, str, dict], Any]:
    """The production request path: the research client's one forced-tool
    call, no search, on the pinned model (as the learning journal's writer)."""
    from research.client import AnthropicResearchClient
    from research.config import ResearchConfig

    client = AnthropicResearchClient(ResearchConfig.load())

    def call(system: str, user: str, tool: dict) -> Any:
        from dashboard import rewrite

        return client.single_call(system=system, user=user, tool=tool, model=rewrite.MODEL,
                                  max_tokens=rewrite.MAX_TOKENS)
    return call


def rewrite_section(feed: dict, directory: Path, now: datetime, *, enabled: bool, limit: Optional[int] = None,
                    call: Optional[Callable[[str, str, dict], Any]] = None, root: Optional[Path] = None) -> None:
    """Rewrite what is still owed (newest first), at most ``limit`` calls a
    run and ``rewrite.DAILY_USD`` an ET day, appending one row a call to
    ``rewrites.jsonl`` beside the feed. Only the feed of record spends
    (``enabled``); a hand run into a scratch directory only counts, unless the
    rewrite command asks it to (the live round trip). DISPLAY ONLY: the rows
    are read by the dashboard's web and nothing else."""
    from dashboard import plain, rewrite

    path = directory / rewrite.CACHE_NAME
    cache = rewrite.read_cache(path)
    items = rewrite_items(feed, root)
    owed = rewrite.wanted(cache, items)
    today = now.astimezone(NY).date()
    spent = rewrite.spent(cache, today)
    written = failed = 0
    if enabled and owed:
        names = {}
        try:
            names = json.loads((directory / ASSET_CACHE).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            pass
        call = call or _rewrite_call()
        for case, field, text, symbol in owed[:rewrite.PER_RUN if limit is None else limit]:
            if spent >= rewrite.DAILY_USD:
                break
            result = call(rewrite.SYSTEM, rewrite.user_prompt(field, text, symbol, plain.name(symbol, names)),
                          rewrite.tool())
            cost = float(getattr(result, "est_cost_usd", None) or 0)
            spent += cost
            out = rewrite.parse(getattr(result, "structured", None))
            wrong = rewrite.problems(text, out, symbol)
            row = {"key": rewrite.key(case, field, text), "case": case, "field": field, "ok": not wrong,
                   "plain": out if not wrong else None, "tried": out if wrong else None, "problems": wrong,
                   "model": getattr(result, "model", rewrite.MODEL), "cost": round(cost, 6),
                   "at": now.isoformat(timespec="seconds")}
            directory.mkdir(parents=True, exist_ok=True)
            with open(path, "a", encoding="utf-8") as handle:
                handle.write(json.dumps(row, sort_keys=True) + "\n")
            os.chmod(path, 0o640)
            written += not wrong
            failed += bool(wrong)
        cache = rewrite.read_cache(path)
    feed["rewrites"] = {"texts": len(items), "kept": sum(1 for c, f, t, _s in items if rewrite.lookup(cache, c, f, t)),
                        "owed": len(rewrite.wanted(cache, items)), "written": written, "failed": failed,
                        "spent_today": round(spent, 4), "cap_usd": rewrite.DAILY_USD}


# -- the run ------------------------------------------------------------------------------

def run(directory: Optional[Path] = None, *, now: Optional[datetime] = None, send_letter: bool = True) -> Path:
    """Compute every section and write ``feed.json`` atomically. Returns its
    path. The Friday letter is sent only by the feed of record (its default
    directory), never by a hand run into a scratch directory."""
    directory = directory or feed_dir()
    if datasafety.in_production_tree(directory):
        raise datasafety.ProductionDataWriteRefused(f"the feed never writes a production tree ({directory})")
    now = now or datetime.now(timezone.utc)
    of_record = directory.resolve() == feed_dir().resolve()
    send = send_letter and of_record
    feed: dict = {"written_at": now.isoformat(), "market_open": market_open(now), "errors": []}
    def home() -> None:
        feed["home"] = home_rows(feed["series"], feed["board"]["rows"])

    today = now.astimezone(NY).date()
    for name, step in (("board", lambda: board_section(feed, directory)), ("home", home),
                       ("kill switches", lambda: kill_section(feed)), ("momentum", lambda: momentum_section(feed)),
                       ("learning", lambda: learning_section(feed)), ("reviews", lambda: reviews_section(feed)),
                       ("alerts", lambda: alerts_section(feed)), ("selfheal", lambda: selfheal_section(feed)),
                       ("units", lambda: units_section(feed)), ("actions", lambda: actions_section(feed)),
                       ("github", lambda: github_section(feed)),
                       ("experiments", lambda: experiments_section(feed, today)),
                       ("memo", lambda: memo_section(feed)),
                       ("simple shadows", lambda: simple_section(feed)),
                       ("checklists", lambda: checklists_section(feed, now)),
                       ("letter", lambda: letter_section(feed, directory, now, send=send)),
                       # display only (the overhaul, decision 4): only the feed of record spends
                       ("rewrites", lambda: rewrite_section(feed, directory, now, enabled=of_record))):
        try:
            step()
        except Exception as error:  # noqa: BLE001 - one section never blinds the others
            _fail(feed, name, error)
    text = scrub(json.dumps(feed, default=str, sort_keys=True), secret_values())
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / FEED_NAME
    tmp = directory / (FEED_NAME + ".tmp")
    tmp.write_text(text, encoding="utf-8")
    os.chmod(tmp, 0o640)
    os.replace(tmp, path)
    return path
