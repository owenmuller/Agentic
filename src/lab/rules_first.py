"""The rules-first arm (improvement plan, item 7; human rulings 2026-12-21).
Pure: the day's CANDIDATES are computed by rules from data the plan already
has; on the arm's days the model may arm only a trigger whose symbol, setup
and direction are on the list. It chooses among them, vetoes, and sets
confidence, stop, target, horizon and expiry. Everything else - the regime
rules, sizing, caps, stops, the gate - is unchanged, so the arm can only
refuse more.

Three rule-based sources (the ruling's three):
  momentum leaders   the first ``LEADERS`` names of the momentum shortlist
                     (v1.1's score order) that carry NO flag - not below the
                     100-day average, no day over 15% in 63 sessions, no
                     pending acquisition, a current filer, 100 sessions of
                     history. Read from the individual flags only, never
                     v1.1's own buy decision or holdings (ruling 2026-10-15,
                     third). Each: an opening-range break up, and a pullback
                     up where its own trend is up.
  fund pullbacks     each configured fund whose OWN trend is up: a trend
                     pullback up; down: a trend pullback down (a put).
  range breaks       each instrument of the liquid universe (the funds and
                     the liquid stocks) whose own trend is up: an
                     opening-range break up; down: a break down (a put).
                     No own trend, no candidate.

Readings of mine, flagged for the human: ``LEADERS`` = 10; "leaders" as the
unflagged top of the shortlist; a range break only in the direction of the
instrument's own trend; on the arm's days only ``orb`` and ``trend_pullback``
exist (the three sources name no other setup); a leader outside the liquid
universe keeps the outside-universe rule (a justification, the daily limit),
the reading that arms less, and gets a range break only (the plan has no
trend for it).
"""
from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Mapping, Optional, Sequence

LEADERS = 10
#: the prefix of a refusal this arm's rule made (``planner.validate``; ``lab.arms.REFUSALS``)
REFUSAL = "rules-first: "
SETUPS = ("orb", "trend_pullback")
KINDS = ("momentum leader", "fund pullback", "range break")


@dataclass(frozen=True)
class Candidate:
    symbol: str
    setup: str
    direction: str
    kind: str

    @property
    def key(self) -> tuple[str, str, str]:
        return (self.symbol, self.setup, self.direction)


def leaders(shortlist: Optional[Mapping], count: int = LEADERS) -> list[str]:
    """The first ``count`` unflagged names of the shortlist, in score order."""
    out = []
    rows = sorted((shortlist or {}).get("names") or [], key=lambda r: r.get("score_rank") or 10 ** 6)
    for row in rows:
        flags = row.get("flags") or {}
        if (flags.get("below_100_day_average") or flags.get("day_over_15pct_in_63_sessions")
                or flags.get("pending_acquisition") or (flags.get("filer") and flags["filer"] != "current")
                or row.get("buy_gate") == "less than 100 sessions of history"):
            continue
        symbol = str(row.get("symbol") or "").upper().strip()
        if symbol and symbol not in out:
            out.append(symbol)
        if len(out) >= count:
            break
    return out


def read_leaders(main_data: Optional[Path], count: int = LEADERS) -> list[str]:
    """The leaders from the main book's ``momentum/shortlist.json`` (the file
    the research brief already reads: scores and flags, never holdings). It
    RAISES when the file cannot be read or holds no unflagged name: the caller
    cards the gap and goes on with no leaders, and never caches the failure
    (No Silent Data Gaps)."""
    if main_data is None:
        raise FileNotFoundError("no production data directory")
    data = json.loads((Path(main_data) / "momentum" / "shortlist.json").read_text(encoding="utf-8"))
    found = leaders(data, count)
    if not found:
        raise ValueError("no unflagged name on the shortlist")
    return found


def candidates(trends: Mapping[str, Optional[str]], funds: Sequence[str], stocks: Sequence[str],
               leading: Iterable[str]) -> list[Candidate]:
    """The day's candidates. ``trends``: symbol -> "up" / "down" / None, each
    instrument's own trend to the prior close (``planner.own_trend``)."""
    out: list[Candidate] = []
    seen: set[tuple[str, str, str]] = set()

    def add(symbol: str, setup: str, direction: str, kind: str) -> None:
        if (symbol, setup, direction) not in seen:
            seen.add((symbol, setup, direction))
            out.append(Candidate(symbol, setup, direction, kind))

    for symbol in leading:
        add(symbol, "orb", "up", "momentum leader")
        if trends.get(symbol) == "up":
            add(symbol, "trend_pullback", "up", "momentum leader")
    for symbol in funds:
        if trends.get(symbol) in ("up", "down"):
            add(symbol, "trend_pullback", trends[symbol], "fund pullback")
    for symbol in list(funds) + [s for s in stocks if s not in funds]:
        if trends.get(symbol) in ("up", "down"):
            add(symbol, "orb", trends[symbol], "range break")
    return out


def allowed(found: Iterable[Candidate]) -> frozenset:
    return frozenset(c.key for c in found)


def block(found: Sequence[Candidate], universe: Optional[Iterable[str]] = None) -> str:
    """The CANDIDATES section of the plan message: one line a kind, setup and
    direction. Computed data, rendered the same way on every pass of a day.
    With ``universe``, a name outside it is starred: the outside-universe rule
    (a written justification, the daily limit) still applies to it."""
    inside = None if universe is None else {str(s).upper() for s in universe}
    starred = False
    lines = ["CANDIDATES TODAY (computed by rules; the ONLY triggers you may arm: symbol, setup and direction must "
             "match a line)"]
    if not found:
        lines.append("- none: no instrument passes the rules today, so the plan arms nothing")
        return "\n".join(lines)
    for kind in KINDS:
        for setup in SETUPS:
            for direction in ("up", "down"):
                names = [c.symbol for c in found if (c.kind, c.setup, c.direction) == (kind, setup, direction)]
                if names:
                    how = " (a put)" if direction == "down" else ""
                    if inside is not None:
                        starred = starred or any(n not in inside for n in names)
                        names = [n if n in inside else f"{n}*" for n in names]
                    lines.append(f"- {kind}, {setup} {direction}{how}: {', '.join(names)}")
    if starred:
        lines.append("* outside the universe: it still needs its justification in outside_universe, and the daily "
                     "limit on such triggers applies")
    return "\n".join(lines)
