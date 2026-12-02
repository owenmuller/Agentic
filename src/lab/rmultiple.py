"""R-multiples (human ruling 2026-12-02): a trade's P&L divided by the dollars
it had at risk at entry, so options, stocks and funds are compared per unit of
risk rather than in dollars.

Dollars at risk at entry, from the actual entry fills:
  stock / ETF   shares x (fill - the plan's stop), summed over the entry fills;
                the AI trader's stop never moves after entry. A stock is sized
                at 2% of NAV at risk but capped at 18.75% of NAV, and the cap
                binds on nearly every stock trade (about 0.5% at risk);
  call / put    the whole premium paid (shares x price x multiplier): an
                option risks its premium, sized at 2% of NAV.

The same ruling keeps the cap as the binding limit for stocks and the option
budget at 2%, and records that options carry about 4x the per-trade risk of
stocks - which this module's ``risk_share`` measures.

A plan without a stop, or a fill at or through its stop, has no defined risk:
its R is None and it is counted apart, never guessed (Constraint #6).
"""
from __future__ import annotations

from dataclasses import dataclass
from statistics import mean
from typing import Iterable, Optional

OPTIONS = ("call", "put")


def _f(value) -> Optional[float]:
    try:
        return None if value is None or value == "" else float(value)
    except (TypeError, ValueError):
        return None


@dataclass(frozen=True)
class Risk:
    dollars: float                 # at risk at entry
    nav_share: Optional[float]     # dollars / the NAV the plan was sized on


def risk_at_entry(plan: dict, buys: Iterable[dict]) -> Optional[Risk]:
    """Dollars at risk at entry for one position: its plan and its buy fills."""
    instrument = plan.get("instrument") or "stock"
    total = 0.0
    for fill in buys:
        qty, price = _f(fill.get("filled_qty")) or 0.0, _f(fill.get("avg_price"))
        if qty <= 0 or price is None:
            continue
        if instrument in OPTIONS:
            total += qty * price * (_f(fill.get("multiplier")) or _f(plan.get("multiplier")) or 1.0)
        else:
            stop = _f(plan.get("stop"))
            if stop is None or price <= stop:
                return None
            total += qty * (price - stop)
    if total <= 0:
        return None
    nav = _f(plan.get("nav"))
    return Risk(total, total / nav if nav else None)


def risks(events: list[dict]) -> dict[str, Risk]:
    """pid -> dollars at risk at entry, for every position with an entry fill."""
    plans = {e["pid"]: e for e in events if e.get("event") == "position_opened"}
    buys: dict[str, list[dict]] = {}
    for e in events:
        if (e.get("event") == "settled" and e.get("pid") in plans and e.get("side") == "buy"
                and (_f(e.get("filled_qty")) or 0) > 0):
            buys.setdefault(e["pid"], []).append(e)
    out = {}
    for pid, fills in buys.items():
        risk = risk_at_entry(plans[pid], fills)
        if risk is not None:
            out[pid] = risk
    return out


def r_of(pnl: float, risk: Optional[Risk]) -> Optional[float]:
    return None if risk is None else pnl / risk.dollars


def fmt(value: Optional[float]) -> str:
    return "-" if value is None else f"{value:+.2f}R"


def summary(rs: list[Optional[float]], shares: Iterable[Optional[float]] = ()) -> str:
    """'mean +0.12R, total +3.40R over n' (and the mean risk at entry as a share
    of NAV when given); trades without a defined risk are said, not dropped."""
    known = [r for r in rs if r is not None]
    if not known:
        return "R not measured"
    text = f"mean {fmt(mean(known))}, total {fmt(sum(known))} over {len(known)}"
    if len(known) < len(rs):
        text += f" ({len(rs) - len(known)} without a defined risk)"
    share = [s for s in shares if s is not None]
    if share:
        text += f", {mean(share):.2%} of NAV at risk a trade"
    return text
