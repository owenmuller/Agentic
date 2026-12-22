"""The improvement plan's A/B arms, the weekly report (human rulings
2026-12-21; the coin and the ledger fields are ``lab.arms``).

REPORT ONLY, for the human: aggregated decision outcomes per unit of risk, by
arm and side. Nothing here feeds a prompt, a sizing input or a rule
(Constraint #6; CLAUDE.md § Standards, item 1): only the Friday board's runner
imports this module (``tests/test_lab_arms.py``).
"""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from typing import Iterable, Mapping, Optional
from zoneinfo import ZoneInfo

from lab.arms import LABELS, REFUSALS, SIDES

_NY = ZoneInfo("America/New_York")
#: closed trades a side before the two sides are compared (the n >= 20 rule; my reading for arms)
MIN_SIDE = 20
SINGLE = ("stock", "call", "put")


@dataclass
class Side:
    days: int = 0                  # session days the side was drawn (a plan pass recorded it)
    passes: int = 0
    armed: int = 0
    refused_by_arm: int = 0        # refusals the arm's own rule made
    refused_other: int = 0
    single_proposed: int = 0       # single-company ideas the plans proposed (by the instrument's label)
    single_at_bar: int = 0         # of them, at the bar's confidence or more
    opened: int = 0
    closed: int = 0
    won: int = 0
    measured: int = 0
    mean_r: Optional[float] = None


def _day(event: Mapping) -> Optional[date]:
    try:
        return datetime.fromisoformat(str(event.get("at")).replace("Z", "+00:00")).astimezone(_NY).date()
    except (TypeError, ValueError):
        return None


def report(events: Iterable[Mapping], results: Mapping[str, Optional[float]], *, funds: Iterable[str] = (),
           bar: int = 70) -> dict[str, dict[str, Side]]:
    """``{arm: {side: Side}}`` from the AI trader's ledger. ``results``: per
    $1 risked for every CLOSED position by pid (None where the risk was
    undefined: counted as closed, left out of the mean)."""
    funds = set(funds)
    out: dict[str, dict[str, Side]] = {}
    days: dict[tuple[str, str], set] = {}
    rs: dict[tuple[str, str], list] = {}

    def slot(name: str, side: str) -> Side:
        return out.setdefault(name, {s: Side() for s in SIDES})[side]

    for e in events:
        sides = e.get("arms") or {}
        if not isinstance(sides, dict):
            continue
        kind = e.get("event")
        for name, side in sides.items():
            if side not in SIDES:
                continue
            s = slot(name, side)
            if kind == "plan_pass":
                s.passes += 1
                d = _day(e)
                if d is not None:
                    days.setdefault((name, side), set()).add(d)
                for item in e.get("watchlist") or []:
                    if item.get("instrument") in SINGLE and str(item.get("symbol", "")).upper() not in funds:
                        s.single_proposed += 1
                        try:
                            s.single_at_bar += int(item.get("confidence")) >= bar
                        except (TypeError, ValueError):
                            pass
            elif kind == "trigger_armed":
                s.armed += 1
            elif kind == "trigger_refused":
                if name in REFUSALS and str(e.get("reason") or "").startswith(REFUSALS[name]):
                    s.refused_by_arm += 1
                else:
                    s.refused_other += 1
            elif kind == "position_opened":
                s.opened += 1
                pid = e.get("pid")
                if pid in results:
                    s.closed += 1
                    r = results[pid]
                    if r is not None:
                        rs.setdefault((name, side), []).append(r)
    for (name, side), found in days.items():
        out[name][side].days = len(found)
    for (name, side), values in rs.items():
        s = out[name][side]
        s.measured, s.won, s.mean_r = len(values), sum(1 for r in values if r > 0), sum(values) / len(values)
    return out


def _cents(r: Optional[float]) -> str:
    if r is None:
        return "no result yet"
    c = round(abs(r) * 100)
    amount = f"${c / 100:.2f}" if c >= 100 else f"{c}¢"
    return ("earned " if r >= 0 else "lost ") + amount + " per $1 risked"


def words(name: str, sides: Mapping[str, Side]) -> str:
    """One arm in plain English."""
    on, off = sides["on"], sides["off"]
    label = LABELS.get(name, name.replace("_", " "))
    text = (f"Test, {label}: {on.days} day{'s' if on.days != 1 else ''} with the change and {off.days} without. "
            f"With it, {on.closed} trade{'s' if on.closed != 1 else ''} closed"
            + (f" and on average {_cents(on.mean_r)}" if on.measured else "")
            + f"; without it, {off.closed} closed" + (f" and on average {_cents(off.mean_r)}" if off.measured else "")
            + ".")
    if name == "single_stock_bar" and on.days:
        text += (f" The change turned away {on.refused_by_arm} single-company idea"
                 f"{'s' if on.refused_by_arm != 1 else ''}.")
    if name == "rules_first" and on.days:
        text += (f" The AI proposed {on.refused_by_arm} idea{'s' if on.refused_by_arm != 1 else ''} from outside the "
                 f"rules' list, and each was turned away.")
    if min(on.measured, off.measured) < MIN_SIDE:
        text += f" Too few trades to compare yet ({MIN_SIDE} a side needed)."
    return text


def lines(found: Mapping[str, Mapping[str, Side]]) -> list[str]:
    """The scoreboard's block."""
    if not found:
        return []
    out = ["A/B ARMS (improvement plan, rulings 2026-12-21; each arm its own coin per session day)"]
    for name in sorted(found):
        out.append(f" {name}:")
        for side in SIDES:
            s = found[name][side]
            mean = "n/a" if s.mean_r is None else f"{s.mean_r:+.2f}R"
            row = (f"  {side:>3}: {s.days} days, {s.passes} plan passes, {s.armed} armed, {s.opened} opened, "
                   f"{s.closed} closed, won {s.won}/{s.measured}, mean {mean}")
            if name == "single_stock_bar":
                row += (f"; single-company ideas proposed {s.single_proposed} ({s.single_at_bar} at the bar or over)"
                        + (f", refused by the bar {s.refused_by_arm}" if side == "on" else ""))
            elif name in REFUSALS and side == "on":
                row += f"; refused by the arm's rule {s.refused_by_arm}"
            out.append(row)
        out.append(f"  {words(name, found[name])}")
    return out


def card_line(found: Mapping[str, Mapping[str, Side]]) -> str:
    return " ".join(words(name, found[name]) for name in sorted(found))


def as_dicts(found: Mapping[str, Mapping[str, Side]]) -> list[dict]:
    """For the dashboard's feed: one row an arm, its plain sentence and both sides."""
    return [{"name": name, "label": LABELS.get(name, name.replace("_", " ")), "words": words(name, found[name]),
             "sides": {side: dict(found[name][side].__dict__) for side in SIDES}} for name in sorted(found)]
