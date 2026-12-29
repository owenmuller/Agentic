"""Option contract checks: the expiry window and the log of what was considered
(human rulings 2026-12-29, later, items 2 and 3).

Two things, both pure (no broker, no ledger, no model):

  the window   ``expiry_window``: which expiry dates a contract may carry. The
               "days" and "weeks" windows are calendar days, as before (the
               7-day minimum, ruling 2026-11-12). The same-day ("intraday")
               window is counted in TRADING days on the exchange calendar from
               the configured start date: 0 is today, 2 is the second session
               after today, so a holiday or a weekend no longer empties it.
               An early-close day is a session and counts as one. While the
               calendar cannot be read the window falls back to calendar days,
               the narrower reading (Constraint #6).

  the log      ``explain``: for one check, every contract of the asked right in
               the window, with the rule that turned it away (or that it was
               picked), beside its bid, ask, spread, delta, open interest,
               volume and expiry. LOGGING ONLY: the selector
               (``lab.ai_trader.select_contract``) is not changed and never
               reads this module's verdicts. ``floor_rule`` restates the
               selector's floors in the selector's own order; a test holds the
               two to the same answer on every contract.

``weekly`` / ``lines`` / ``card_line`` count the checks by rule, week by week,
for the Friday report. A report for the human: nothing here reaches a prompt.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any, Callable, Optional, Sequence
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")
ZERO = Decimal("0")
WEEKS = 4

#: the selector's floors, in the order the selector applies them
NO_DELTA, DELTA, OPEN_INTEREST, NO_QUOTE, SPREAD, BUDGET = (
    "no_delta", "delta", "open_interest", "no_quote", "spread", "budget")
#: what happened to a contract that cleared every floor
PICKED, NOT_NEAREST, LATER_EXPIRY, IV_PERCENTILE, NO_IV = (
    "picked", "passed_not_nearest", "passed_later_expiry", "iv_percentile", "no_iv")
#: a check with nothing to consider
NO_CHAIN, NO_CONTRACTS = "no_chain", "no_contracts_in_window"

REJECTIONS = (NO_DELTA, DELTA, OPEN_INTEREST, NO_QUOTE, SPREAD, BUDGET, IV_PERCENTILE, NO_IV)
WORDS = {
    NO_DELTA: "no delta served",
    DELTA: "delta outside the band",
    OPEN_INTEREST: "open interest under the floor",
    NO_QUOTE: "no two-sided quote",
    SPREAD: "spread over the limit",
    BUDGET: "over the premium budget",
    IV_PERCENTILE: "implied volatility over the ceiling",
    NO_IV: "no implied volatility served",
    NO_CHAIN: "no chain data",
    NO_CONTRACTS: "no contract listed in the window",
}
COLUMNS = ("occ", "expiry", "strike", "bid", "ask", "spread", "delta", "open_interest", "volume", "volume_day",
           "iv", "result")

CALENDAR_DAYS, TRADING_DAYS, FALLBACK = "calendar_days", "trading_days", "calendar_days_fallback"

#: every contract of every check, one line a check, beside the account's ledger
DETAIL_FILE = "contract_checks.jsonl"


# ================================================================================
# The expiry window
# ================================================================================


def _nth_session(calendar: Any, today: date, n: int) -> Optional[date]:
    """Today for 0; else the n-th session strictly after today. None when a
    day on the way is only ASSUMED to be a session (the calendar could not be
    read) or no session is found."""
    if n == 0:
        return today
    current, found = today, 0
    for _ in range(n * 7 + 10):
        current += timedelta(days=1)
        session = calendar.session(current)
        if session is None:
            continue
        if getattr(session, "assumed", False):
            return None
        found += 1
        if found == n:
            return current
    return None


def expiry_window(horizon: str, today: date, cfg: Any, calendar: Any) -> tuple[date, date, str]:
    """(earliest expiry, latest expiry, how it was counted) for one horizon."""
    low, high = cfg.dte[horizon]
    by_calendar = today + timedelta(days=low), today + timedelta(days=high)
    start = getattr(cfg, "intraday_dte_sessions_from", None)
    if horizon != "intraday" or start is None or today < start or calendar is None:
        return (*by_calendar, CALENDAR_DAYS)
    if getattr(calendar.session(today), "assumed", False):
        return (*by_calendar, FALLBACK)
    first, last = _nth_session(calendar, today, low), _nth_session(calendar, today, high)
    if first is None or last is None:
        return (*by_calendar, FALLBACK)
    return first, last, TRADING_DAYS


# ================================================================================
# One check, explained
# ================================================================================


def floor_rule(q: Any, cfg: Any) -> Optional[str]:
    """The first of the selector's floors this contract fails, in the
    selector's own order; None when it clears them all."""
    if q.delta is None:
        return NO_DELTA
    if not (cfg.delta_min <= abs(q.delta) <= cfg.delta_max):
        return DELTA
    if q.open_interest < cfg.min_open_interest:
        return OPEN_INTEREST
    if q.ask is None or q.ask <= ZERO or q.spread_pct is None:
        return NO_QUOTE
    if q.spread_pct > cfg.max_spread_pct_of_mid:
        return SPREAD
    return None


def _text(value: Any) -> Optional[str]:
    return None if value is None else str(value)


def _row(q: Any, result: str) -> dict:
    spread = q.spread_pct
    return {
        "occ": q.occ_symbol, "expiry": q.expiration.isoformat(), "strike": _text(q.strike),
        "bid": _text(q.bid), "ask": _text(q.ask),
        "spread": None if spread is None else str(round(spread, 4)),
        "delta": _text(q.delta), "open_interest": q.open_interest,
        # the last traded day's volume and that day: the snapshot's daily bar is not always today's
        "volume": getattr(q, "volume", None),
        "volume_day": None if getattr(q, "volume_day", None) is None else q.volume_day.isoformat(),
        "iv": _text(q.implied_volatility), "result": result,
    }


def explain(chain: Optional[Sequence[Any]], right: str, cfg: Any, *, pick: Any = None, why: str = "",
            budget: Optional[Decimal] = None, cost: Optional[Callable[[Any], Decimal]] = None) -> list[dict]:
    """Every contract of ``right`` in the chain, each with what happened to it.
    ``pick`` and ``why`` are the selector's own answer; ``budget`` and ``cost``
    as the selector was given them."""
    pool = sorted((q for q in chain or () if q.right == right), key=lambda q: (q.expiration, q.strike))
    verdicts: list[tuple[Any, Optional[str]]] = []
    for q in pool:
        rule = floor_rule(q, cfg)
        if rule is None and budget is not None and cost is not None and cost(q) > budget:
            rule = BUDGET
        verdicts.append((q, rule))
    passing = [q for q, rule in verdicts if rule is None]
    chosen_expiry = min((q.expiration for q in passing), default=None)
    if pick is not None:
        chosen = pick.occ_symbol
    elif passing:
        # the selector stopped at its first qualifying expiry's best contract, on implied volatility
        best = min((q for q in passing if q.expiration == chosen_expiry),
                   key=lambda q: (abs(abs(q.delta) - cfg.target_delta), -q.open_interest, q.strike))
        chosen = best.occ_symbol
    else:
        chosen = None
    rows = []
    for q, rule in verdicts:
        if rule is not None:
            result = rule
        elif q.occ_symbol == chosen:
            result = PICKED if pick is not None else (NO_IV if "no implied volatility" in why else IV_PERCENTILE)
        elif q.expiration == chosen_expiry:
            result = NOT_NEAREST
        else:
            result = LATER_EXPIRY
        rows.append(_row(q, result))
    return rows


def summary(rows: Sequence[dict], cfg: Any, *, chain_read: bool = True) -> dict:
    """The check in a few fields: how many contracts, how many by result, and
    the contract nearest the delta target with what happened to it."""
    by_result: dict[str, int] = {}
    for row in rows:
        by_result[row["result"]] = by_result.get(row["result"], 0) + 1
    with_delta = [r for r in rows if r["delta"] is not None]
    nearest = min(with_delta, key=lambda r: (abs(abs(Decimal(r["delta"])) - cfg.target_delta), r["expiry"], r["occ"]),
                  default=None)
    picked = next((r for r in rows if r["result"] == PICKED), None)
    if picked is not None:
        reason = PICKED
    elif not chain_read:
        reason = NO_CHAIN
    elif not rows:
        reason = NO_CONTRACTS
    elif nearest is None:
        reason = NO_DELTA
    else:
        reason = nearest["result"]
    return {"considered": len(rows), "by_result": by_result, "nearest": nearest, "reason": reason}


def as_table(rows: Sequence[dict]) -> list[list]:
    """The rows as lists in ``COLUMNS`` order (the detail file's compact form)."""
    return [[row[c] for c in COLUMNS] for row in rows]


# ================================================================================
# The weekly count by rule (the Friday report)
# ================================================================================


def _day(stamp: Any) -> Optional[date]:
    try:
        return datetime.fromisoformat(str(stamp)).astimezone(NY).date()
    except (TypeError, ValueError):
        return None


def _monday(day: date) -> date:
    return day - timedelta(days=day.weekday())


def weekly(events: Sequence[dict], today: date, weeks: int = WEEKS) -> dict[date, dict]:
    """Monday -> {"checks", "picked", "none": {reason: n}, "contracts": {rule: n}, "considered"}
    from the ledger's ``contract_check`` rows."""
    first = _monday(today) - timedelta(weeks=weeks - 1)
    out = {first + timedelta(weeks=i): {"checks": 0, "picked": 0, "none": {}, "contracts": {}, "considered": 0}
           for i in range(weeks)}
    for e in events:
        if e.get("event") != "contract_check":
            continue
        day = _day(e.get("at"))
        cell = None if day is None else out.get(_monday(day))
        if cell is None:
            continue
        cell["checks"] += 1
        cell["considered"] += int(e.get("considered") or 0)
        reason = str(e.get("reason") or "")
        if reason == PICKED:
            cell["picked"] += 1
        else:
            cell["none"][reason] = cell["none"].get(reason, 0) + 1
        for rule, n in (e.get("by_result") or {}).items():
            if rule in REJECTIONS:
                cell["contracts"][rule] = cell["contracts"].get(rule, 0) + int(n)
    return out


def _counts(found: dict[str, int], order: Sequence[str]) -> str:
    known = [f"{WORDS.get(k, k)} {found[k]}" for k in order if found.get(k)]
    rest = [f"{WORDS.get(k, k)} {v}" for k, v in sorted(found.items()) if k not in order and v]
    return ", ".join(known + rest) or "none"


def lines(table: dict[date, dict], start: Optional[date] = None) -> list[str]:
    out = ["OPTION CONTRACT CHECKS BY RULE (human ruling 2026-12-29; logged from the first session after it) - "
           "every time the engine looked for a contract, at arming and at entry, by week"]
    for monday, c in sorted(table.items()):
        if not c["checks"]:
            out.append(f"  week of {monday:%Y-%m-%d}: no checks logged")
            continue
        none = c["checks"] - c["picked"]
        out.append(f"  week of {monday:%Y-%m-%d}: {c['checks']} checks, {c['picked']} found a contract, {none} found none")
        if none:
            out.append("    found none, by what happened to the contract nearest the delta target: "
                       + _counts(c["none"], REJECTIONS + (NO_CHAIN, NO_CONTRACTS)))
        out.append(f"    contracts turned away, of {c['considered']} considered: " + _counts(c["contracts"], REJECTIONS))
    out.append("  The rules are unchanged: delta, open interest, spread and implied volatility are as before. "
               "No volume rule exists; volume is recorded only.")
    if start is not None:
        out.append(f"  The same-day window is counted in trading days from {start:%Y-%m-%d} (0 to 2 sessions ahead; "
                   f"before it, 0 to 2 calendar days).")
    return out


def card_line(table: dict[date, dict]) -> str:
    weeks = sorted(table)
    this = table[weeks[-1]]
    if not this["checks"]:
        return "this week no contract checks logged"
    none = this["checks"] - this["picked"]
    line = f"this week {this['checks']} checks, {this['picked']} found a contract, {none} found none"
    if none:
        line += " (" + _counts(this["none"], REJECTIONS + (NO_CHAIN, NO_CONTRACTS)) + ")"
    line += "; contracts turned away: " + _counts(this["contracts"], REJECTIONS)
    return line
