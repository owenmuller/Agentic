"""The live mirror against its paper twins, trade by trade (human ruling
2026-12-08, third, item 1). On the live mirror's daily card and the Friday
card.

Every live round trip is set beside the paper AI trader's position it copied
(the same pid), both in R (P&L / dollars at risk at entry), so a gap between
the accounts reads on the same trades and never across different windows.
The paper trades the mirror did not copy are counted by reason, with their
paper R, so what the skips cost (or saved) is visible.

* Live R: a stock copy's shares x (fill - the paper plan's stop; the order
  row does not carry it), a proxy's against its underlying stop, an inverse
  stand-in's against its translated stop fraction, a native option's premium.
* Paper R: ``lab.rmultiple`` on the paper fills.
* A twin is counted in the window its LIVE copy closed; a paper position
  still open is "pending" and left out of the paper mean.
* Not copied: paper positions OPENED in the window, from the mirroring start,
  with no live entry fill. The reason is the mirror's last ``skip`` row for
  the pid, classified (``REASONS``); a ``broker_refused`` row naming the pid
  reads "refused by the broker"; a live entry order that never filled, "live
  order not filled"; with none of them, "no skip recorded".

A report for the human: no prompt, brief or sizing input reads it. It imports
only ``lab.rmultiple``.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Any, Optional, Sequence
from zoneinfo import ZoneInfo

from lab import rmultiple

NY = ZoneInfo("America/New_York")

#: rows that are tests of the plumbing, not trades
NOT_TRADES = ("option-round-trip",)

#: skip reasons by category, first match wins (the mirror writes free text)
REASONS = (
    ("kill switch", ("kill switch",)),
    ("daily loss limit", ("daily loss limit",)),
    ("operator halt", ("halted by an operator",)),
    ("path tests not finished", ("path tests",)),
    ("an untracked holding", ("does not track",)),
    ("copy too late", ("seconds late",)),
    ("leveraged or inverse fund", ("leveraged",)),
    ("put over the premium cap, no stand-in", ("put that does not fit",)),
    ("option over the premium cap", ("premium cap",)),
)
NO_SKIP = "no skip recorded"
BROKER = "refused by the broker"
UNFILLED = "live order not filled"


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


def classify(why: str, instrument: Optional[str] = None) -> str:
    text = (why or "").lower()
    for label, needles in REASONS:
        if any(n in text for n in needles):
            if label == "option over the premium cap" and instrument == "put":
                return "put over the premium cap, no stand-in"
            return label
    return "other"


# -- the live side ----------------------------------------------------------------------------

def live_positions(live: Sequence[dict]) -> dict[str, dict]:
    """pid -> {entries, exits, order (the entry order row), opened, closed, oversold}."""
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


def copy_kind(p: dict) -> str:
    return p["entries"][0].get("copy") or p["order"].get("copy") or "stock"


def live_r(p: dict, paper_stop: Optional[float] = None) -> Optional[float]:
    """A live round trip's R. A stock copy's order row does not carry its
    stop: it is the paper plan's (the mirror copies the paper levels)."""
    copy = copy_kind(p)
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


# -- the paper side ---------------------------------------------------------------------------

def paper_positions(paper: Sequence[dict]) -> dict[str, dict]:
    """pid -> {plan, opened, pnl, closed (None while open), r}."""
    plans = {e["pid"]: e for e in paper if e.get("event") == "position_opened" and e.get("pid")}
    fills: dict[str, list[dict]] = {}
    for e in paper:
        if e.get("event") == "settled" and e.get("pid") in plans and (_f(e.get("filled_qty")) or 0) > 0:
            fills.setdefault(e["pid"], []).append(e)
    risks = rmultiple.risks(list(paper))
    out = {}
    for pid, plan in plans.items():
        rows = fills.get(pid, [])
        buys = [r for r in rows if r.get("side") == "buy"]
        sells = [r for r in rows if r.get("side") == "sell"]
        opened = _at(plan.get("at"))
        if not buys or opened is None:
            continue                                  # an entry that never filled is no trade
        held = sum(_f(r["filled_qty"]) for r in buys) - sum(_f(r["filled_qty"]) for r in sells)
        closed = max((_at(r["at"]) for r in sells if _at(r.get("at"))), default=None) if abs(held) < 1e-9 else None

        def value(r: dict) -> float:
            return _f(r["filled_qty"]) * _f(r["avg_price"]) * (_f(r.get("multiplier")) or 1.0)

        pnl = sum(value(r) for r in sells) - sum(value(r) for r in buys)
        out[pid] = {"plan": plan, "opened": opened, "pnl": pnl, "closed": closed,
                    "r": rmultiple.r_of(pnl, risks.get(pid)) if closed else None}
    return out


# -- the comparison ---------------------------------------------------------------------------

@dataclass
class Twin:
    pid: str
    symbol: str
    copy: str
    closed: datetime
    live_r: Optional[float]
    paper_r: Optional[float]          # None: the paper twin is still open, or its risk is undefined
    paper_open: bool


@dataclass
class Missed:
    pid: str
    symbol: str
    instrument: str
    opened: datetime
    reason: str
    paper_r: Optional[float]          # None while the paper position is open


@dataclass
class Comparison:
    start: date
    end: date
    twins: list[Twin] = field(default_factory=list)
    missed: list[Missed] = field(default_factory=list)


def mirroring_start(live: Sequence[dict]) -> Optional[datetime]:
    return min((_at(e["at"]) for e in live if e.get("event") == "mirroring_started" and _at(e.get("at"))),
               default=None)


def compare(live: Sequence[dict], paper: Sequence[dict], start: date, end: date) -> Comparison:
    """The live round trips closed in [start, end] beside their paper twins,
    and the paper positions opened in [start, end] the mirror did not copy."""
    out = Comparison(start, end)
    papers = paper_positions(paper)
    lives = live_positions(live)
    for pid, p in lives.items():
        if p["closed"] is None or not start <= p["closed"].date() <= end:
            continue
        twin = papers.get(pid)
        plan = twin["plan"] if twin else {}
        copy = copy_kind(p)
        out.twins.append(Twin(pid, str(p["entries"][0].get("symbol") or plan.get("symbol") or "?"), copy,
                              p["closed"], live_r(p, _f(plan.get("stop")) if copy == "stock" else None),
                              twin["r"] if twin else None, bool(twin) and twin["closed"] is None))
    began = mirroring_start(live)
    skips: dict[str, dict] = {}
    refused: set[str] = set()
    for e in live:
        if e.get("event") == "skip" and e.get("pid"):
            skips[e["pid"]] = e
        elif e.get("event") == "broker_refused" and e.get("pid"):
            refused.add(e["pid"])
    entered = {e.get("pid") for e in live if e.get("event") in ("order", "settled") and e.get("kind") == "entry"}
    for pid, pos in papers.items():
        opened = pos["opened"]
        if not start <= opened.date() <= end or (began is not None and opened < began):
            continue
        if pid in lives:
            continue
        plan = pos["plan"]
        if pid in skips:
            reason = classify(skips[pid].get("why", ""), plan.get("instrument"))
        elif pid in refused:
            reason = BROKER
        elif pid in entered:
            reason = UNFILLED
        else:
            reason = NO_SKIP
        out.missed.append(Missed(pid, str(plan.get("symbol") or "?"), str(plan.get("instrument") or "stock"),
                                 opened, reason, pos["r"]))
    out.twins.sort(key=lambda t: t.closed)
    out.missed.sort(key=lambda m: m.opened)
    return out


# -- rendering --------------------------------------------------------------------------------

def _r(value: Optional[float]) -> str:
    return "n/a" if value is None else f"{value:+.2f}R"


def _mean(values: list[Optional[float]]) -> Optional[float]:
    known = [v for v in values if v is not None]
    return sum(known) / len(known) if known else None


def summary(c: Comparison, label: str) -> list[str]:
    """Two lines: the same trades, and the paper trades not copied by reason."""
    pairs = [t for t in c.twins if t.live_r is not None and t.paper_r is not None]
    live_mean, paper_mean = _mean([t.live_r for t in pairs]), _mean([t.paper_r for t in pairs])
    if not c.twins:
        first = f"Same trades, {label}: no live copy closed."
    else:
        copies = "1 live copy" if len(c.twins) == 1 else f"{len(c.twins)} live copies"
        first = (f"Same trades, {label}: {copies} closed; on the {len(pairs)} with both R known, "
                 f"live {_r(live_mean)} a trade against the paper twins' {_r(paper_mean)}"
                 + (f" (gap {_r(live_mean - paper_mean)} a trade)" if pairs else ""))
        pending = sum(1 for t in c.twins if t.paper_open)
        unmeasured = len(c.twins) - len(pairs) - pending
        first += ((f"; {pending} paper twin(s) still open" if pending else "")
                  + (f"; {unmeasured} without a defined risk" if unmeasured > 0 else "") + ".")
    if not c.missed:
        return [first, f"Paper trades not copied, {label}: none."]
    by: dict[str, list[Missed]] = {}
    for m in c.missed:
        by.setdefault(m.reason, []).append(m)
    parts = []
    for reason, rows in sorted(by.items(), key=lambda kv: (-len(kv[1]), kv[0])):
        mean = _mean([m.paper_r for m in rows])
        parts.append(f"{reason} {len(rows)}" + (f" ({_r(mean)} on paper)" if mean is not None else ""))
    overall = _mean([m.paper_r for m in c.missed])
    second = (f"Paper trades not copied, {label}: {len(c.missed)}"
              + (f", {_r(overall)} a trade on paper" if overall is not None else "") + ": " + "; ".join(parts) + ".")
    return [first, second]


def trades(c: Comparison) -> list[str]:
    """One line per live copy closed in the window, against its paper twin."""
    if not c.twins:
        return []
    return ["Live against paper, by trade: " + "; ".join(
        f"{t.symbol} ({t.copy}) live {_r(t.live_r)}, paper "
        + ("still open" if t.paper_open else _r(t.paper_r)) for t in c.twins) + "."]


def card_line(c: Comparison) -> str:
    """The Friday card's one line."""
    pairs = [t for t in c.twins if t.live_r is not None and t.paper_r is not None]
    live_mean, paper_mean = _mean([t.live_r for t in pairs]), _mean([t.paper_r for t in pairs])
    head = (f"{len(pairs)} same trades: live {_r(live_mean)} vs paper {_r(paper_mean)} a trade" if pairs
            else "no live copy with both R known")
    if not c.missed:
        return head + "; every paper trade copied"
    by: dict[str, int] = {}
    for m in c.missed:
        by[m.reason] = by.get(m.reason, 0) + 1
    overall = _mean([m.paper_r for m in c.missed])
    return (head + f"; {len(c.missed)} not copied" + (f" ({_r(overall)} on paper)" if overall is not None else "")
            + ": " + ", ".join(f"{k} {v}" for k, v in sorted(by.items(), key=lambda kv: (-kv[1], kv[0]))))
