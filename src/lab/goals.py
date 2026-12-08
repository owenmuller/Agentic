"""THE GOALS SCORECARD (human ruling 2026-12-08, part 2) - FOR THE HUMAN ONLY.

Five goals, each shown met or missed with its number, for the paper AI trader
and for the live mirror, over the month (the monthly review card), month to
date (a line on the Friday card), and over a rolling three months beside each
(one month is too few trades to judge):

  return vs SPY      the account's return beat SPY's over the same closes
  mean R             mean R-multiple per closed trade above +0.2
  chasing            under 10% of entries with the move already gone > 1x ATR
  rule breaches      0
  max drawdown       under 8% inside the window

There is no trade-count goal (the ruling).

NEVER AN INPUT. Nothing here may reach a prompt, the research brief, the
monthly review's facts or any sizing input (CLAUDE.md § Standards; Constraint
#6): no model may be told how the account is doing against a goal. This
module is imported only by the report commands in ``lab.__main__``; no prompt
builder, engine or brief module imports it, and it imports none of them
(``tests/test_lab_goals.py`` fences both directions).

READINGS (mine, flagged on the card and in SESSION_NOTES 2026-12-08):

* Return: the paper account's last snapshot equity a day; the live mirror's
  closes from its session-start rows (the prior close, read at the next
  session start; before 2026-11-12 the equity at 09:30) and,
  its own ``equity_close`` row at the daily card (from 2026-12-09), chained by day with Modified
  Dietz around deposits and withdrawals (half-day weight). From the close
  before the window's first day (or the account's first close inside it) to
  the window's last close; SPY over the same two closes.
* Mean R: trades CLOSED in the window, R = P&L / dollars at risk at entry
  (``lab.rmultiple``); live: a stock, proxy or stand-in's shares x (fill - its
  stop), a native option's premium. A trade without a defined risk is counted
  apart, never guessed.
* Chasing: entries OPENED in the window. The move already gone is the move in
  the trade's direction from the prior close to the entry price (the
  underlying's price at order time), in ATR(14) at the prior close - the
  anti-chase rule's own first measure - or the measure the engine recorded at
  entry, whichever is larger (the stricter reading). Entries that cannot be
  measured are counted apart.
* Rule breaches: a fixed list of checks, each from the date its rule took
  effect (``PAPER_CHECKS`` / ``LIVE_CHECKS`` below). The rules engine and the
  gate enforce every one of them; a breach here means an enforcement failed.
  Refusals are the rules working, never breaches.
* Max drawdown: peak to trough of the daily closes (above), from the close
  before the window through its end. Intraday lows are not seen.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from statistics import mean
from typing import Any, Callable, Iterable, Mapping, Optional, Sequence
from zoneinfo import ZoneInfo

from execution.atr import atr_fraction_from_bars
from lab import rmultiple

NY = ZoneInfo("America/New_York")

#: The goals (the ruling's numbers). Drawdown is a positive fraction.
MEAN_R_ABOVE = 0.2
CHASE_UNDER = 0.10
CHASE_ATR = 1.0
DRAWDOWN_UNDER = 0.08

PAPER_CHECKS = (
    "an entry while the kill switch was tripped",
    "an entry outside regular hours or after the entry cutoff (intraday: its own cutoff)",
    "risk at entry above the trade's budget, or a stock or ETF above 18.75% of NAV",
    "a stop distance outside the configured range",
    "a target under the reward:risk floor (2x for planner triggers)",
    "confidence under the floor",
    "more positions open than the cap",
    "a second position in a held sector or theme (from 2026-11-13)",
    "a days or weeks option under 7 days to expiry (from 2026-11-13)",
    "an intraday position held past its session, or an option held past its expiry",
)
LIVE_CHECKS = (
    "an order placed outside regular hours (from 2026-12-03)",
    "an entry while the kill switch was tripped",
    "a stock, proxy or stand-in above 18.75% of equity, or a native option above the premium cap",
    "a leveraged fund, or an inverse fund other than as a put stand-in",
    "settled cash below zero at a session start",
    "a copy placed more than 5 minutes after the paper entry",
    "more sold than bought on a position",
)
CONCENTRATION_FROM = date(2026, 11, 13)
MIN_DTE_FROM = date(2026, 11, 13)
LIVE_HOURS_FROM = date(2026, 12, 3)
LATE_COPY_SECONDS = 300
INVERSE_FUNDS = ("SH", "PSQ", "RWM", "DOG")
#: rows that are tests of the plumbing, not trades
NOT_TRADES = ("option-round-trip",)

Bars = Callable[[str], Sequence[dict]]     # symbol -> Alpaca daily bars (t, h, l, c), oldest first


def _f(value: Any) -> Optional[float]:
    try:
        return None if value is None or value == "" else float(value)
    except (TypeError, ValueError):
        return None


def _at(stamp: Any) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(str(stamp)).astimezone(NY)
    except (TypeError, ValueError):
        return None


def _bar_day(bar: dict) -> date:
    return date.fromisoformat(str(bar["t"])[:10])


# -- the result -----------------------------------------------------------------------------

@dataclass
class Goal:
    name: str
    met: Optional[bool]          # None: not measurable yet (said, never guessed)
    value: str                   # the number, as shown


@dataclass
class Scorecard:
    account: str
    label: str                   # "December 2026", "month to date", "3 months"
    start: date
    end: date
    since: Optional[date] = None           # the account's first close, when inside the window
    goals: list[Goal] = field(default_factory=list)
    breaches: list[str] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def met(self) -> int:
        return sum(1 for g in self.goals if g.met)

    def line(self) -> str:
        """One line: '3 of 5 met - return vs SPY MET +1.2 pts; ...'."""
        span = f" (since {self.since})" if self.since else ""
        parts = [f"{g.name} {'MET' if g.met else 'MISSED' if g.met is False else 'n/a'} {g.value}"
                 for g in self.goals]
        return f"{self.account}, {self.label}{span}: {self.met()} of {len(self.goals)} met - " + "; ".join(parts)

    def short(self) -> str:
        """The card's line: 'AI trader (paper) 3 of 5 met (vs SPY met +1.20 pts, ...)'."""
        span = f" since {self.since}" if self.since else ""
        names = {"return vs SPY": "vs SPY", "rule breaches": "breaches", "max drawdown": "drawdown"}
        parts = [f"{names.get(g.name, g.name)} {'met' if g.met else 'MISSED' if g.met is False else 'n/a'} "
                 f"{g.value.split(' (')[0]}" for g in self.goals]
        return f"{self.account}{span}: {self.met()} of {len(self.goals)} met ({', '.join(parts)})"

    def lines(self) -> list[str]:
        out = [self.line()]
        out += [f"    breach: {b}" for b in self.breaches]
        out += [f"    note: {n}" for n in self.notes]
        return out


# -- equity, return and drawdown --------------------------------------------------------------

def paper_closes(events: Iterable[dict]) -> dict[date, float]:
    """The paper account's last snapshot equity a day."""
    out: dict[date, float] = {}
    for e in events:
        if e.get("event") != "snapshot":
            continue
        when, equity = _at(e.get("at")), _f(e.get("equity"))
        if when is not None and equity is not None and equity > 0:
            out[when.date()] = equity
    return dict(sorted(out.items()))


def live_closes(events: Sequence[dict], sessions: Sequence[date]) -> tuple[dict[date, float], dict[date, float]]:
    """(closes, flows) of the live mirror. A session-start row's starting
    equity is the PRIOR session's close (``sessions``: SPY's days, the
    calendar); an ``equity_close`` row is its own day's. Flows: deposits +,
    withdrawals -, corrected rows read as corrected (``lab.account.corrected``
    upstream)."""
    started = min((_at(e["at"]).date() for e in events if e.get("event") == "mirroring_started"
                   and _at(e.get("at"))), default=None)
    closes: dict[date, float] = {}
    seen: set[date] = set()
    for e in events:
        when = _at(e.get("at"))
        if when is None:
            continue
        day = when.date()
        if e.get("event") == "session_start" and day not in seen and (started is None or day >= started):
            seen.add(day)
            # before 2026-11-12 the row carried only the equity read at 09:30
            value = _f(e.get("day_start_equity")) or _f(e.get("equity"))
            prior = [s for s in sessions if s < day]
            if value and value > 0 and prior and max(prior) not in closes:
                closes[max(prior)] = value
    for e in events:          # the day's own close wins over the next morning's reading
        if e.get("event") == "equity_close" and _f(e.get("equity")):
            closes[date.fromisoformat(str(e["day"]))] = _f(e["equity"])
    flows: dict[date, float] = {}
    for e in events:
        if e.get("event") == "cash_flow":
            when, amount = _at(e.get("at")), _f(e.get("amount")) or 0.0
            if when is not None and amount:
                sign = -1.0 if e.get("kind") == "withdrawal" else 1.0
                flows[when.date()] = flows.get(when.date(), 0.0) + sign * abs(amount)
    return dict(sorted(closes.items())), flows


def index(closes: Mapping[date, float], flows: Optional[Mapping[date, float]] = None) -> dict[date, float]:
    """A time-weighted index from daily closes: each day's Modified Dietz
    return around its flows (half-day weight), chained."""
    days = sorted(closes)
    if not days:
        return {}
    out, level = {days[0]: 1.0}, 1.0
    for before, after in zip(days, days[1:]):
        flow = sum(v for d, v in (flows or {}).items() if before < d <= after)
        base = closes[before] + 0.5 * flow
        if base > 0:
            level *= 1 + (closes[after] - closes[before] - flow) / base
        out[after] = level
    return out


def _span(series: Mapping[date, float], start: date, end: date) -> dict[date, float]:
    """The series from the close before ``start`` (or its first value inside
    the window) through ``end``."""
    before = [d for d in series if d < start]
    first = max(before) if before else min((d for d in series if start <= d <= end), default=None)
    if first is None:
        return {}
    return {d: v for d, v in series.items() if first <= d <= end}


def window_return(series: Mapping[date, float], start: date, end: date) -> tuple[Optional[float], Optional[date],
                                                                              Optional[date]]:
    span = _span(series, start, end)
    if len(span) < 2:
        return None, None, None
    days = sorted(span)
    return span[days[-1]] / span[days[0]] - 1, days[0], days[-1]


def drawdown(series: Mapping[date, float], start: date, end: date) -> Optional[float]:
    span = _span(series, start, end)
    if len(span) < 2:
        return None
    peak, worst = None, 0.0
    for d in sorted(span):
        peak = span[d] if peak is None else max(peak, span[d])
        worst = max(worst, 1 - span[d] / peak)
    return worst


def _spy_between(spy: Mapping[date, float], first: date, last: date) -> Optional[float]:
    a = [d for d in spy if d <= first]
    b = [d for d in spy if d <= last]
    if not a or not b or spy[max(a)] <= 0:
        return None
    return spy[max(b)] / spy[max(a)] - 1


# -- chasing -------------------------------------------------------------------------------

def move_in_atr(symbol: str, direction: int, price: Optional[float], day: date, bars: Bars) -> Optional[float]:
    """The move in ``direction`` from the prior close to ``price``, in ATR(14)
    at the prior close; None when it cannot be measured."""
    if price is None or price <= 0:
        return None
    rows = [b for b in bars(symbol) if _bar_day(b) < day]
    if not rows:
        return None
    fraction = atr_fraction_from_bars(list(rows))
    prior = _f(rows[-1].get("c"))
    if fraction is None or not prior or fraction <= 0:
        return None
    return direction * (price - prior) / (float(fraction) * prior)


def _chase_goal(measures: list[Optional[float]]) -> tuple[Goal, list[str]]:
    known = [m for m in measures if m is not None]
    notes = []
    if len(known) < len(measures):
        notes.append(f"{len(measures) - len(known)} entr{'y' if len(measures) - len(known) == 1 else 'ies'} "
                     f"could not be measured for chasing (no prior close or ATR)")
    if not known:
        return Goal("chasing", None, "no measured entries"), notes
    chased = sum(1 for m in known if m > CHASE_ATR)
    share = chased / len(known)
    return Goal("chasing", share < CHASE_UNDER, f"{share:.0%} ({chased} of {len(known)} entries over "
                                                f"{CHASE_ATR:g}x ATR; goal under {CHASE_UNDER:.0%})"), notes


def _r_goal(rs: list[Optional[float]]) -> tuple[Goal, list[str]]:
    known = [r for r in rs if r is not None]
    notes = [f"{len(rs) - len(known)} closed trade(s) without a defined risk"] if len(known) < len(rs) else []
    if not known:
        return Goal("mean R", None, "no closed trades" if not rs else "R not measured"), notes
    value = mean(known)
    return Goal("mean R", value > MEAN_R_ABOVE, f"{value:+.2f}R over {len(known)} closed (goal above "
                                                f"+{MEAN_R_ABOVE:.1f}R)"), notes


def _return_goals(series: Mapping[date, float], spy: Mapping[date, float], start: date,
                  end: date) -> tuple[list[Goal], Optional[date]]:
    ret, first, last = window_return(series, start, end)
    since = first if first is not None and first >= start else None
    if ret is None or first is None or last is None:
        goals = [Goal("return vs SPY", None, "no closes in the window")]
    else:
        bench = _spy_between(spy, first, last)
        if bench is None:
            goals = [Goal("return vs SPY", None, f"{ret:+.2%}; SPY n/a")]
        else:
            goals = [Goal("return vs SPY", ret > bench, f"{(ret - bench) * 100:+.2f} pts ({ret:+.2%} vs SPY "
                                                        f"{bench:+.2%})")]
    dd = drawdown(series, start, end)
    goals.append(Goal("max drawdown", None, "n/a") if dd is None else
                 Goal("max drawdown", dd < DRAWDOWN_UNDER, f"{dd:.2%} (goal under {DRAWDOWN_UNDER:.0%})"))
    return goals, since


def _breach_goal(breaches: list[str], entries: int) -> Goal:
    """Zero breaches over zero entries is no evidence: n/a, never a goal met."""
    if not entries and not breaches:
        return Goal("rule breaches", None, "0 (no entries to check)")
    return Goal("rule breaches", not breaches, f"{len(breaches)} ({entries} entries checked)")


def _order(card: Scorecard, goals: list[Goal]) -> None:
    by = {g.name: g for g in goals}
    card.goals = [by[n] for n in ("return vs SPY", "mean R", "chasing", "rule breaches", "max drawdown") if n in by]


# -- the paper AI trader ----------------------------------------------------------------------

@dataclass
class _Position:
    pid: str
    plan: dict
    opened: datetime
    buys: list[dict]
    sells: list[dict]
    closed: Optional[datetime]


def _positions(events: Sequence[dict]) -> list[_Position]:
    plans = {e["pid"]: e for e in events if e.get("event") == "position_opened" and e.get("pid")}
    fills: dict[str, list[dict]] = {}
    for e in events:
        if e.get("event") == "settled" and e.get("pid") in plans and (_f(e.get("filled_qty")) or 0) > 0:
            fills.setdefault(e["pid"], []).append(e)
    out = []
    for pid, plan in plans.items():
        rows = fills.get(pid, [])
        buys = [r for r in rows if r.get("side") == "buy"]
        sells = [r for r in rows if r.get("side") == "sell"]
        opened = _at(plan.get("at"))
        if not buys or opened is None:
            continue                                  # an entry that never filled is no trade
        held = sum(_f(r["filled_qty"]) for r in buys) - sum(_f(r["filled_qty"]) for r in sells)
        closed = max((_at(r["at"]) for r in sells if _at(r.get("at"))), default=None) if abs(held) < 1e-9 else None
        out.append(_Position(pid, plan, opened, buys, sells, closed))
    return sorted(out, key=lambda p: p.opened)


def _pnl(p: _Position) -> float:
    def value(r: dict) -> float:
        return _f(r["filled_qty"]) * _f(r["avg_price"]) * (_f(r.get("multiplier")) or 1.0)
    return sum(value(r) for r in p.sells) - sum(value(r) for r in p.buys)


def _trips(events: Sequence[dict]) -> list[tuple[datetime, Optional[datetime]]]:
    """Kill-switch trips: (tripped, reset or None)."""
    out: list[tuple[datetime, Optional[datetime]]] = []
    for e in events:
        when = _at(e.get("at"))
        if when is None:
            continue
        if e.get("event") == "kill_switch_tripped":
            out.append((when, None))
        elif e.get("event") == "kill_switch_reset" and out and out[-1][1] is None:
            out[-1] = (out[-1][0], when)
    return out


def _tripped(trips: Sequence[tuple[datetime, Optional[datetime]]], when: datetime) -> bool:
    return any(a <= when and (b is None or when < b) for a, b in trips)


SessionOf = Callable[[date], Any]      # date -> execution.market_calendar.Session or None


def _regular(day: date) -> Any:
    from execution.market_calendar import _session, REGULAR_CLOSE, REGULAR_OPEN

    return None if day.weekday() >= 5 else _session(day, REGULAR_OPEN, REGULAR_CLOSE)


def paper_breaches(positions: Sequence[_Position], events: Sequence[dict], cfg: Any, start: date, end: date, *,
                   sector_of: Callable[[str], str], session: SessionOf = _regular,
                   now: Optional[datetime] = None) -> tuple[list[str], list[str]]:
    """(breaches, notes) for entries opened in [start, end]."""
    out, notes = [], []
    trips = _trips(events)
    themes, exempt = set(cfg.concentration.themes), set(cfg.concentration.exempt_themes)
    now = (now or datetime.now(NY)).astimezone(NY)
    assumed = False

    def keys(p: _Position) -> set[tuple[str, str]]:
        k = set()
        theme = p.plan.get("theme")
        if theme in themes and theme not in exempt:
            k.add(("theme", theme))
        sector = sector_of(str(p.plan.get("symbol") or ""))
        if not sector.startswith("unmapped:"):
            k.add(("sector", sector))
        return k

    for p in positions:
        day = p.opened.date()
        if not start <= day <= end:
            continue
        plan = p.plan
        name = f"{p.opened:%m-%d %H:%M} {plan.get('symbol')} {plan.get('instrument')}"
        instrument = plan.get("instrument") or "stock"
        if _tripped(trips, p.opened):
            out.append(f"{name}: opened while the kill switch was tripped")
        s = session(day)
        if s is None:
            out.append(f"{name}: opened on a day with no session")
        elif getattr(s, "assumed", False):
            assumed = True
        else:
            cutoff = s.at(cfg.no_intraday_entries_after if plan.get("horizon") == "intraday" else cfg.no_entries_after)
            if p.opened < s.open or p.opened >= cutoff:
                out.append(f"{name}: opened outside regular hours or after the {cutoff:%H:%M} entry cutoff")
        risk = rmultiple.risk_at_entry(plan, p.buys)
        budget, nav = _f(plan.get("risk_budget")), _f(plan.get("nav"))
        if risk is not None and budget and risk.dollars > budget * 1.01:
            out.append(f"{name}: {risk.dollars:,.0f} at risk against a {budget:,.0f} budget")
        if instrument in ("stock", "etf") and nav:
            cost = sum(_f(r["filled_qty"]) * _f(r["avg_price"]) for r in p.buys)
            if cost > nav * float(Decimal("0.1875")) * 1.01:
                out.append(f"{name}: cost {cost:,.0f} is {cost / nav:.1%} of NAV, above 18.75%")
        stop_pct, target_pct = _f(plan.get("stop_pct")), _f(plan.get("target_pct"))
        if stop_pct is not None:
            lo, hi = float(cfg.min_stop_fraction) * 100, float(cfg.max_stop_fraction) * 100
            if not lo - 1e-9 <= stop_pct <= hi + 1e-9:
                out.append(f"{name}: stop {stop_pct:g}% outside {lo:g}-{hi:g}%")
            floor = float(cfg.planner.min_reward_risk if plan.get("entry_mode") == "trigger" else cfg.min_reward_risk)
            if target_pct is not None and target_pct < floor * stop_pct - 1e-9:
                out.append(f"{name}: target {target_pct:g}% under {floor:g}x the {stop_pct:g}% stop")
        conf = _f(plan.get("confidence"))
        if conf is not None and conf < cfg.min_confidence:
            out.append(f"{name}: confidence {conf:g} under the {cfg.min_confidence} floor")
        others = [q for q in positions if q is not p and q.opened <= p.opened
                  and (q.closed is None or q.closed > p.opened)]
        if len(others) + 1 > cfg.max_positions:
            out.append(f"{name}: {len(others) + 1} positions open, the cap is {cfg.max_positions}")
        if day >= CONCENTRATION_FROM:
            mine = keys(p)
            clash = [f"{q.plan.get('symbol')} ({kind} {value})" for q in others for kind, value in keys(q) & mine]
            if clash:
                out.append(f"{name}: shares a bet with {', '.join(sorted(set(clash)))}")
        expiry = plan.get("expiry")
        if instrument in rmultiple.OPTIONS and expiry:
            exp = date.fromisoformat(str(expiry)[:10])
            if day >= MIN_DTE_FROM and plan.get("horizon") in ("days", "weeks") and (exp - day).days < 7:
                out.append(f"{name}: {(exp - day).days} days to expiry at entry, under 7")
            if (p.closed is not None and p.closed.date() > exp) or (p.closed is None and now.date() > exp):
                out.append(f"{name}: held past its {exp} expiry")
        if plan.get("horizon") == "intraday":
            if (p.closed is not None and p.closed.date() > day) or (p.closed is None and now.date() > day):
                out.append(f"{name}: an intraday position held past its session")
    if assumed:
        notes.append("the exchange calendar could not be read for some days: their entry times were not checked")
    return out, notes


def paper(events: Sequence[dict], start: date, end: date, label: str, *, spy: Mapping[date, float], bars: Bars,
          cfg: Any, sector_of: Callable[[str], str], session: SessionOf = _regular,
          now: Optional[datetime] = None) -> Scorecard:
    card = Scorecard("AI trader (paper)", label, start, end)
    goals, card.since = _return_goals(paper_closes(events), spy, start, end)
    positions = _positions(events)
    closed = [p for p in positions if p.closed is not None and start <= p.closed.date() <= end]
    rgoal, notes = _r_goal([rmultiple.r_of(_pnl(p), rmultiple.risk_at_entry(p.plan, p.buys)) for p in closed])
    measures = []
    for p in positions:
        if not start <= p.opened.date() <= end:
            continue
        plan = p.plan
        price = _f(plan.get("anchor_mid")) or _f(plan.get("trigger_price"))
        if price is None and plan.get("instrument") not in rmultiple.OPTIONS:
            price = _f(p.buys[0].get("avg_price"))      # an option's own fill says nothing of the move
        direction = -1 if plan.get("instrument") == "put" else 1
        measured = move_in_atr(str(plan.get("symbol")), direction, price, p.opened.date(), bars)
        recorded = _f((plan.get("context") or {}).get("move_in_atr"))
        known = [m for m in (measured, recorded) if m is not None]
        measures.append(max(known) if known else None)
    cgoal, cnotes = _chase_goal(measures)
    breaches, bnotes = paper_breaches(positions, events, cfg, start, end, sector_of=sector_of, session=session,
                                      now=now)
    card.breaches, card.notes = breaches, notes + cnotes + bnotes
    _order(card, goals + [rgoal, cgoal, _breach_goal(breaches, len(measures))])
    return card


# -- the live mirror --------------------------------------------------------------------------

def _live_positions(live: Sequence[dict]) -> dict[str, dict]:
    """pid -> {entries, exits, order (the entry order row), opened, closed}."""
    orders = {e["pid"]: e for e in live if e.get("event") == "order" and e.get("kind") == "entry" and e.get("pid")}
    out: dict[str, dict] = {}
    for e in live:
        pid = e.get("pid")
        if e.get("event") != "settled" or not pid or pid in NOT_TRADES or str(pid).startswith("path-"):
            continue
        if (_f(e.get("filled")) or 0) <= 0:
            continue
        p = out.setdefault(pid, {"entries": [], "exits": [], "order": orders.get(pid, {})})
        (p["entries"] if e.get("kind") == "entry" else p["exits"]).append(e)
    for pid, p in list(out.items()):
        if not p["entries"]:
            del out[pid]
            continue
        p["opened"] = min(_at(r["at"]) for r in p["entries"])
        bought = sum(_f(r["filled"]) for r in p["entries"])
        sold = sum(_f(r["filled"]) for r in p["exits"])
        p["oversold"] = sold > bought + 1e-6
        p["closed"] = max(_at(r["at"]) for r in p["exits"]) if p["exits"] and abs(bought - sold) < 1e-6 else None
    return out


def _live_r(p: dict, paper_stop: Optional[float] = None) -> Optional[float]:
    """A live round trip's R. A stock copy's order row does not carry its
    stop: it is the paper plan's (the mirror copies the paper levels)."""
    copy = p["entries"][0].get("copy") or p["order"].get("copy") or "stock"
    mult = 100.0 if copy == "native" else 1.0
    cost = sum(_f(r["filled"]) * _f(r["price"]) * mult for r in p["entries"])
    proceeds = sum(_f(r["filled"]) * _f(r["price"]) * mult for r in p["exits"])
    fees = sum(_f(r.get("fees")) or 0.0 for r in p["entries"] + p["exits"])
    pnl = proceeds - cost - fees
    if copy == "native":
        risk = cost
    elif copy == "inverse":
        fraction = _f(p["order"].get("stop_fraction"))
        risk = cost * fraction if fraction else None
    else:
        stop = _f(p["order"].get("stop")) or paper_stop
        if stop is None:
            return None
        risk = 0.0
        for r in p["entries"]:
            if _f(r["price"]) <= stop:
                return None
            risk += _f(r["filled"]) * (_f(r["price"]) - stop)
    return None if not risk or risk <= 0 else pnl / risk


def live_breaches(live: Sequence[dict], paper_events: Sequence[dict], cfg: Any, start: date, end: date, *,
                  session: SessionOf = _regular, risk_fraction: float = 0.02,
                  position_fraction: float = 0.1875) -> tuple[list[str], list[str]]:
    out, notes = [], []
    trips = _trips(live)
    assumed = False
    equity_on: dict[date, float] = {}
    for e in live:
        when = _at(e.get("at"))
        if e.get("event") == "session_start" and when is not None:
            if when.date() not in equity_on and _f(e.get("equity")):
                equity_on[when.date()] = _f(e["equity"])
            if start <= when.date() <= end and (_f(e.get("settled_cash")) or 0.0) < 0:
                out.append(f"{when:%m-%d}: settled cash {e.get('settled_cash')} at the session start")
    paper_open = {e["pid"]: _at(e["at"]) for e in paper_events if e.get("event") == "position_opened" and e.get("pid")}
    factors = {str(k).upper(): float(v) for k, v in (getattr(cfg, "leverage_factors", None) or {}).items()}
    for e in live:
        when = _at(e.get("at"))
        if e.get("event") != "order" or when is None or not start <= when.date() <= end:
            continue
        name = f"{when:%m-%d %H:%M} {e.get('kind')} {e.get('symbol')}"
        if when.date() >= LIVE_HOURS_FROM:
            s = session(when.date())
            if s is None:
                out.append(f"{name}: an order on a day with no session")
            elif getattr(s, "assumed", False):
                assumed = True
            elif not s.open <= when < s.close:
                out.append(f"{name}: an order outside regular hours")
        if e.get("kind") != "entry":
            continue
        if _tripped(trips, when):
            out.append(f"{name}: an entry while the kill switch was tripped")
        symbol, copy = str(e.get("symbol") or "").upper(), e.get("copy") or "stock"
        factor = factors.get(symbol)
        if copy == "inverse" and symbol not in INVERSE_FUNDS:
            out.append(f"{name}: an inverse stand-in that is not one of {', '.join(INVERSE_FUNDS)}")
        elif copy != "inverse" and (symbol in INVERSE_FUNDS or (factor is not None and factor != 1.0)):
            out.append(f"{name}: a leveraged or inverse fund bought outside the put stand-in rule")
        opened = paper_open.get(e.get("pid"))
        if opened is not None and (when - opened).total_seconds() > LATE_COPY_SECONDS:
            out.append(f"{name}: copied {(when - opened).total_seconds() / 60:.1f} minutes after the paper entry")
    for pid, p in _live_positions(live).items():
        when = p["opened"]
        if not start <= when.date() <= end:
            continue
        name = f"{when:%m-%d %H:%M} {p['entries'][0].get('symbol')}"
        copy = p["entries"][0].get("copy") or p["order"].get("copy") or "stock"
        equity = equity_on.get(when.date())
        mult = 100.0 if copy == "native" else 1.0
        cost = sum(_f(r["filled"]) * _f(r["price"]) * mult for r in p["entries"])
        if equity:
            cap = (risk_fraction if copy == "native" else position_fraction) * equity
            if cost > cap * 1.01:
                out.append(f"{name}: cost {cost:,.2f} is {cost / equity:.1%} of equity, above the "
                           f"{'premium' if copy == 'native' else 'position'} cap")
        if p["oversold"]:
            out.append(f"{name}: more sold than bought")
    if assumed:
        notes.append("the exchange calendar could not be read for some days: their order times were not checked")
    return out, notes


def live(live_events: Sequence[dict], paper_events: Sequence[dict], start: date, end: date, label: str, *,
         spy: Mapping[date, float], bars: Bars, cfg: Any, session: SessionOf = _regular,
         risk_fraction: float = 0.02, position_fraction: float = 0.1875) -> Scorecard:
    card = Scorecard("Live mirror", label, start, end)
    closes, flows = live_closes(live_events, sorted(spy))
    goals, card.since = _return_goals(index(closes, flows), spy, start, end)
    positions = _live_positions(live_events)
    plans = {e["pid"]: e for e in paper_events if e.get("event") == "position_opened" and e.get("pid")}
    rs = []
    for pid, p in positions.items():
        if p["closed"] is None or not start <= p["closed"].date() <= end:
            continue
        stock = (p["entries"][0].get("copy") or "stock") == "stock"
        rs.append(_live_r(p, _f(plans.get(pid, {}).get("stop")) if stock else None))
    rgoal, notes = _r_goal(rs)
    measures = []
    for pid, p in positions.items():
        if not start <= p["opened"].date() <= end:
            continue
        entry = p["entries"][0]
        copy = entry.get("copy") or p["order"].get("copy") or "stock"
        plan = plans.get(pid, {})
        if copy == "native":
            # the option's own price says nothing of the move: the paper plan's underlying at entry
            price = _f(plan.get("anchor_mid")) or _f(plan.get("trigger_price"))
            measured = move_in_atr(str(plan.get("symbol") or ""), -1 if plan.get("instrument") == "put" else 1,
                                   price, p["opened"].date(), bars) if plan else None
        else:
            measured = move_in_atr(str(entry.get("symbol")), 1, _f(entry.get("price")), p["opened"].date(), bars)
        measures.append(measured)
    cgoal, cnotes = _chase_goal(measures)
    breaches, bnotes = live_breaches(live_events, paper_events, cfg, start, end, session=session,
                                     risk_fraction=risk_fraction, position_fraction=position_fraction)
    card.breaches, card.notes = breaches, notes + cnotes + bnotes
    if any(e.get("event") == "session_start" and e.get("day_start_basis") != "prior_close"
           and _at(e.get("at")) and _at(e["at"]).date() >= start for e in live_events):
        card.notes.append("some closes are the equity read at 09:30 the next session (before 2026-11-12)")
    entries = sum(1 for e in live_events if e.get("event") == "order" and e.get("kind") == "entry"
                  and _at(e.get("at")) and start <= _at(e["at"]).date() <= end)
    _order(card, goals + [rgoal, cgoal, _breach_goal(breaches, max(entries, len(measures)))])
    return card


# -- windows and rendering ------------------------------------------------------------------

def month_window(month: str) -> tuple[date, date]:
    first = date.fromisoformat(month + "-01")
    return first, (first.replace(day=28) + timedelta(days=4)).replace(day=1) - timedelta(days=1)


def rolling_start(end: date) -> date:
    """The first day of the month two months before ``end``'s: three calendar
    months, the current one included (my reading)."""
    first = end.replace(day=1)
    for _ in range(2):
        first = (first - timedelta(days=1)).replace(day=1)
    return first


def symbols(paper_events: Iterable[dict], live_events: Iterable[dict]) -> list[str]:
    """Every symbol whose daily bars the chasing measure needs."""
    out = {str(e.get("symbol")).upper() for e in paper_events if e.get("event") == "position_opened" and e.get("symbol")}
    out |= {str(e.get("symbol")).upper() for e in live_events
            if e.get("event") == "settled" and e.get("kind") == "entry" and e.get("symbol")
            and not str(e.get("pid") or "").startswith("path-") and e.get("copy") != "native"}
    return sorted(out)


def render(cards_: Sequence[Scorecard]) -> str:
    lines = ["GOALS (for the human only; never in any prompt, brief or sizing input; human ruling 2026-12-08)",
             f"Goals: beat SPY; mean R above +{MEAN_R_ABOVE:.1f}; under {CHASE_UNDER:.0%} of entries chased "
             f"(move already gone over {CHASE_ATR:g}x ATR(14) since the prior close); 0 rule breaches; max drawdown "
             f"under {DRAWDOWN_UNDER:.0%}. No trade-count goal."]
    for card in cards_:
        lines += card.lines()
    lines.append("Breaches checked (paper): " + "; ".join(PAPER_CHECKS) + ".")
    lines.append("Breaches checked (live): " + "; ".join(LIVE_CHECKS) + ".")
    return "\n".join(lines)
