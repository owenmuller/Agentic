"""Attribution by holding period and slippage against the plan (human request
2026-12-21, item 5 of the AI trader improvement plan). Report only: nothing
here feeds a prompt, a sizing input or a rule (Constraint #6).

Holding period, counted in sessions after the entry session:
  same day      closed in its entry session
  one night     closed in the next session
  several days  closed two or more sessions later

Slippage, per closed paper trade, per $1 risked at entry (the R measure's
denominator, ``rmultiple.risks``):
  entry   each buy fill against the price the engine modelled when it placed
          the order (``modelled``: the quote it priced the order from)
  exit    each sell fill against its own modelled price
  stop    a stock's or ETF's stop exit against the plan's stop level (what a
          gap through the stop cost); options' stops are on the underlying
          and are not measured here
Adverse is positive: a cost. A favourable fill is a negative cost.

The live mirror's holding periods come from its own round trips
(``lab.twins``), its R as the twins measure it; its slippage against the paper
fills is the twins' own report, not repeated here.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Iterable, Optional, Sequence
from zoneinfo import ZoneInfo

from lab import rmultiple
from lab.review_shadows import realized

NY = ZoneInfo("America/New_York")
BUCKETS = ("same day", "one night", "several days")


def _f(value) -> Optional[float]:
    try:
        return None if value in (None, "") else float(value)
    except (TypeError, ValueError):
        return None


def _day(stamp) -> Optional[date]:
    try:
        return datetime.fromisoformat(str(stamp)).astimezone(NY).date()
    except (TypeError, ValueError):
        return None


def nights(opened: date, closed: date, sessions: Optional[Sequence[date]] = None) -> int:
    """Sessions after the entry session up to and including the exit's. Without
    a calendar, weekdays count (a holiday then counts as a session)."""
    if sessions:
        return sum(1 for s in sessions if opened < s <= closed)
    n, day = 0, opened
    while day < closed:
        day = date.fromordinal(day.toordinal() + 1)
        n += day.weekday() < 5
    return n


def bucket(n: int) -> str:
    return BUCKETS[0] if n <= 0 else BUCKETS[1] if n == 1 else BUCKETS[2]


@dataclass
class Trade:
    pid: str
    opened: date
    closed: date
    held: str
    r: Optional[float]
    instrument: str = ""
    entry_cost: Optional[float] = None    # per $1 risked, adverse positive
    exit_cost: Optional[float] = None
    stop_gap: Optional[float] = None      # stocks and ETFs stopped out only


def paper_trades(events: Sequence[dict], since: Optional[date] = None,
                 sessions: Optional[Sequence[date]] = None) -> list[Trade]:
    """Every closed, flat paper round trip opened from ``since``."""
    plans = {e["pid"]: e for e in events if e.get("event") == "position_opened" and e.get("pid")}
    money, risks = realized(list(events)), rmultiple.risks(list(events))
    closed_at = {e["pid"]: _day(e.get("at")) for e in events if e.get("event") == "position_closed"}
    fills: dict[str, list[dict]] = {}
    for e in events:
        if e.get("event") == "settled" and (_f(e.get("filled_qty")) or 0) > 0 and e.get("pid"):
            fills.setdefault(e["pid"], []).append(e)
    out = []
    for pid, plan in plans.items():
        opened, closed = _day(plan.get("at")), closed_at.get(pid)
        if pid not in money or opened is None or closed is None or (since and opened < since):
            continue
        risk = risks.get(pid)
        t = Trade(pid, opened, closed, bucket(nights(opened, closed, sessions)),
                  rmultiple.r_of(money[pid][0], risk), str(plan.get("instrument") or ""))
        if risk is not None and risk.dollars > 0:
            entry = exit_ = 0.0
            entry_seen = exit_seen = False
            gap = None
            for fl in fills.get(pid, []):
                qty, price, model = _f(fl.get("filled_qty")), _f(fl.get("avg_price")), _f(fl.get("modelled"))
                mult = _f(fl.get("multiplier")) or 1.0
                if qty is None or price is None:
                    continue
                if fl.get("side") == "buy":
                    if model is not None:
                        entry += (price - model) * qty * mult
                        entry_seen = True
                else:
                    if model is not None:
                        exit_ += (model - price) * qty * mult
                        exit_seen = True
                    stop = _f(plan.get("stop"))
                    if fl.get("reason") == "stop" and t.instrument in ("stock", "etf") and stop is not None:
                        gap = (gap or 0.0) + (stop - price) * qty * mult
            t.entry_cost = entry / risk.dollars if entry_seen else None
            t.exit_cost = exit_ / risk.dollars if exit_seen else None
            t.stop_gap = None if gap is None else gap / risk.dollars
        out.append(t)
    return out


def live_trades(live: Sequence[dict], paper: Sequence[dict], since: Optional[date] = None,
                sessions: Optional[Sequence[date]] = None) -> list[Trade]:
    """The live mirror's closed round trips, R as the twins measure it."""
    from lab import twins

    plans = {e["pid"]: e for e in paper if e.get("event") == "position_opened" and e.get("pid")}
    out = []
    for pid, p in twins.live_positions(live).items():
        if p.get("closed") is None or p.get("oversold"):
            continue
        opened, closed = p["opened"].astimezone(NY).date(), p["closed"].astimezone(NY).date()
        if since and opened < since:
            continue
        stop = _f((plans.get(pid) or {}).get("stop"))
        out.append(Trade(pid, opened, closed, bucket(nights(opened, closed, sessions)),
                         twins.live_r(p, stop), twins.copy_kind(p)))
    return out


@dataclass
class Cell:
    n: int = 0
    mean: Optional[float] = None
    rs: list = field(default_factory=list)


def by_holding(trades: Iterable[Trade]) -> dict[str, Cell]:
    out = {b: Cell() for b in BUCKETS}
    for t in trades:
        if t.r is not None:
            out[t.held].rs.append(t.r)
    for c in out.values():
        c.n = len(c.rs)
        c.mean = sum(c.rs) / c.n if c.n else None
    return out


def slippage(trades: Iterable[Trade]) -> dict[str, Cell]:
    out = {"entry": Cell(), "exit": Cell(), "stop": Cell()}
    for t in trades:
        for key, value in (("entry", t.entry_cost), ("exit", t.exit_cost), ("stop", t.stop_gap)):
            if value is not None:
                out[key].rs.append(value)
    for c in out.values():
        c.n = len(c.rs)
        c.mean = sum(c.rs) / c.n if c.n else None
    return out


def _r(v: Optional[float]) -> str:
    return "-" if v is None else f"{v:+.2f}"


def lines(paper: Sequence[Trade], live: Sequence[Trade], label: str) -> list[str]:
    """For the scoreboard: per unit of risk by holding period, and slippage."""
    out = [f"HOLDING PERIOD AND SLIPPAGE (human request 2026-12-21; report only) - closed trades {label}"]
    for name, trades in (("AI trader", paper), ("live mirror", live)):
        cells = by_holding(trades)
        out.append(f"  {name}: " + "; ".join(f"{b} n {c.n} mean R {_r(c.mean)}" for b, c in cells.items()))
    s = slippage(paper)
    out.append("  AI trader slippage, R per trade (adverse positive): "
               f"entry vs the order's modelled price n {s['entry'].n} mean {_r(s['entry'].mean)}; "
               f"exit vs modelled n {s['exit'].n} mean {_r(s['exit'].mean)}; "
               f"stock/ETF stop fills vs the plan's stop n {s['stop'].n} mean {_r(s['stop'].mean)}")
    return out


def _cents(v: Optional[float]) -> str:
    if v is None:
        return "n/a"
    c = round(v * 100)
    sign = "+" if c > 0 else "−" if c < 0 else ""
    return f"{sign}${abs(c) / 100:.2f}" if abs(c) >= 100 else f"{sign}{abs(c)}¢"


def card_line(paper: Sequence[Trade]) -> str:
    """One line for the Friday card."""
    cells, s = by_holding(paper), slippage(paper)
    held = ", ".join(f"{b} {_cents(c.mean)} ({c.n})" for b, c in cells.items() if c.n)
    cost = [f"{k} {_cents(c.mean)}" for k, c in (("entry", s["entry"]), ("exit", s["exit"])) if c.n]
    return (f"per $1 risked by holding period: {held or 'no closed trades'}"
            + (f"; slippage per $1 risked: {', '.join(cost)}" if cost else ""))


def figures(trades: Sequence[Trade]) -> dict:
    """For the dashboard: plain numbers, never an input to anything."""
    cells, s = by_holding(trades), slippage(trades)
    return {"held": {b: {"n": c.n, "mean": c.mean} for b, c in cells.items()},
            "slippage": {k: {"n": c.n, "mean": c.mean} for k, c in s.items()}}
