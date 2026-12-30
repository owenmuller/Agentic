"""The improvement plan's A/B arms, the weekly report (human rulings
2026-12-21; the coin and the ledger fields are ``lab.arms``).

REPORT ONLY, for the human: aggregated decision outcomes per unit of risk, by
arm and side. Nothing here feeds a prompt, a sizing input or a rule
(Constraint #6; CLAUDE.md § Standards, item 1): only the Friday board's runner
imports this module (``tests/test_lab_arms.py``).

Rulings of 2026-12-21, night, on how the tests are read:
  - the coins are never re-flipped or rebalanced;
  - 20 closed trades a side is a FIRST LOOK, not a verdict; no arm is adopted
    or retired before 60 sessions; from 20 a side the 95% range is always
    shown (a bootstrap on the gap between the two sides);
  - BEFORE 20 closed trades on each side nothing is compared (human ruling
    2026-12-22, third: a display fault, a range from two trades a side read
    as tight): no average, no difference and no range is SHOWN, only "too
    early to compare" with each side's sessions and closed trades
    (``comparable``). The figures are still computed and carried, unshown, in
    the feed's row (``sides``, ``gap``); every trade stays in the ledger;
  - the days when the single-stock bar and rules-first are both on are
    reported apart (``overlap``): there the bar stands in front of the
    momentum leaders, which are single companies;
  - the faster market call's golden replays (11 of 13) were permission to
    test, not evidence that it works;
  - rules-first keeps its one outside name a day: how often that limit turns
    away a second momentum leader, and how often a leader is a name the
    momentum sleeve's monthly plan already holds, are counted (``leaders``).
"""
from __future__ import annotations

import random
import statistics
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Callable, Iterable, Mapping, Optional, Sequence
from zoneinfo import ZoneInfo

from lab.arms import BAR_REFUSAL, LABELS, REFUSALS, SIDES

_NY = ZoneInfo("America/New_York")
#: closed trades a side for a first look (the n >= 20 rule; a first look, never a verdict)
MIN_SIDE = 20
#: sessions before any arm may be adopted or retired (human ruling 2026-12-21, night)
MIN_SESSIONS = 60
SINGLE = ("stock", "call", "put")
DRAWS = 4000
SEED = 20261221
#: ``planner.validate``'s refusal when the day's outside-universe exception is spent
LIMIT_USED = "exception is used"
#: the past-cases test (human rulings 2026-12-10, items 1-2; an A/B from 2026-12-14), read beside the
#: arms (human ruling 2026-12-22, later). Its side is ``cases_arm`` on its own rows, not ``arms``
PAST_CASES = "past_cases"
OWN_LABELS = {PAST_CASES: "similar past cases shown in the plan"}
#: tests that need their 60 sessions on EACH side. The past-cases test's rule was written before it
#: began (docs/design/2026-12-10-library-selfheal-ux.md, 1.5: "A verdict on R needs roughly 60
#: sessions per arm"), and the ruling keeps a rule written before the start. A FIXED threshold, not
#: an estimate (human ruling 2026-12-22, third): 60 sessions with past cases and 60 without, plus
#: the 20 closed trades a side every test is held to
PER_SIDE = (PAST_CASES,)
NO_JUSTIFICATION = "carries no justification"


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
    values: list = field(default_factory=list)     # per $1 risked, each measured closed trade
    last_day: str = ""             # the latest session day a plan pass recorded this side


def _day(event: Mapping) -> Optional[date]:
    try:
        return datetime.fromisoformat(str(event.get("at")).replace("Z", "+00:00")).astimezone(_NY).date()
    except (TypeError, ValueError):
        return None


def filled(events: Iterable[Mapping]) -> set:
    """The positions whose entry order filled, in whole or in part: a buy
    ``settled`` row with a filled quantity. Only these count as OPENED (human
    ruling 2026-12-30, item 3): an entry that never fills also writes
    ``position_opened``, then closes ``entry_unfilled``, and is no trade.
    (2026-12-30: a put order that never filled was counted as opened.)"""
    got = set()
    for e in events:
        if e.get("event") != "settled" or e.get("side") != "buy" or not e.get("pid"):
            continue
        try:
            if float(e.get("filled_qty") or 0) > 0:
                got.add(e["pid"])
        except (TypeError, ValueError):
            continue
    return got


def report(events: Iterable[Mapping], results: Mapping[str, Optional[float]], *, funds: Iterable[str] = (),
           bar: int = 70, names: Iterable[str] = ()) -> dict[str, dict[str, Side]]:
    """``{arm: {side: Side}}`` from the AI trader's ledger. ``results``: per
    $1 risked for every CLOSED position by pid (None where the risk was
    undefined: counted as closed, left out of the mean). ``names``: the arms
    the config runs as A/B tests, listed even before their first plan pass.
    A position counts as opened only once its entry order has filled
    (``filled``)."""
    funds = set(funds)
    events = list(events)
    got = filled(events)
    out: dict[str, dict[str, Side]] = {name: {s: Side() for s in SIDES} for name in names}
    days: dict[tuple[str, str], set] = {}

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
                pid = e.get("pid")
                s.opened += pid in got
                if pid in results:
                    s.closed += 1
                    r = results[pid]
                    if r is not None:
                        s.values.append(float(r))
    for (name, side), found in days.items():
        out[name][side].days, out[name][side].last_day = len(found), max(found).isoformat()
    for sides in out.values():
        for s in sides.values():
            _settle(s)
    return out


def label_of(name: str) -> str:
    return LABELS.get(name) or OWN_LABELS.get(name) or name.replace("_", " ")


def past_cases_rows(events: Iterable[Mapping]) -> list[dict]:
    """The past-cases test's rows restated as an arm's, so ``report`` reads
    it like the others: a plan pass and an armed trigger by their own
    ``cases_arm`` ("cases" is on, "control" is off), a position by the
    trigger that opened it. Rows with no side recorded are left out. The
    fills are passed through as they are, so ``filled`` can tell which
    positions opened."""
    rows = list(events)
    side = {"cases": "on", "control": "off"}
    armed = {e.get("tid"): side.get(e.get("cases_arm")) for e in rows if e.get("event") == "trigger_armed"}
    out = []
    for e in rows:
        kind = e.get("event")
        s = (side.get(e.get("cases_arm")) if kind in ("plan_pass", "trigger_armed")
             else armed.get(e.get("trigger_id")) if kind == "position_opened" else None)
        if s:
            out.append({**e, "arms": {PAST_CASES: s}})
        elif kind == "settled":
            out.append(dict(e))
    return out


def _settle(s: Side) -> None:
    if s.values:
        s.measured, s.won = len(s.values), sum(1 for r in s.values if r > 0)
        s.mean_r = sum(s.values) / len(s.values)


def gap(on: Sequence[float], off: Sequence[float], draws: int = DRAWS, seed: int = SEED
        ) -> Optional[tuple[float, float, float]]:
    """(mean on - mean off, low, high): the gap between the two sides and its
    95% bootstrap range, each side resampled apart. None under two trades a side."""
    if len(on) < 2 or len(off) < 2:
        return None
    rnd = random.Random(seed)
    diffs = sorted(statistics.fmean(rnd.choices(on, k=len(on))) - statistics.fmean(rnd.choices(off, k=len(off)))
                   for _ in range(draws))
    return (statistics.fmean(on) - statistics.fmean(off), diffs[int(0.025 * draws)],
            diffs[min(draws - 1, int(0.975 * draws))])



# -- before and after a dated rule change -----------------------------------------------------------

#: the two sides of a dated change, by the day a trade OPENED
PERIODS = ("before", "after")


@dataclass
class Period:
    opened: int = 0
    closed: int = 0
    measured: int = 0
    mean_r: Optional[float] = None
    values: list = field(default_factory=list)     # per $1 risked, each measured closed trade


def periods(events: Iterable[Mapping], results: Mapping[str, Optional[float]], split: date
            ) -> dict[str, dict[str, dict[str, Period]]]:
    """``{arm: {"before" | "after": {side: Period}}}``: every test's trades
    split by whether they OPENED before ``split`` or from it on (human ruling
    2026-12-29, later, item 3: the day the same-day option window began to
    count trading days is recorded so all four tests can report both).
    Report only; nothing is compared inside a period before 20 closed trades
    a side (``period_words``), and the figures are kept in the feed's row.
    Only a position whose entry order filled counts as opened (human ruling
    2026-12-30, item 3; ``filled``)."""
    out: dict[str, dict[str, dict[str, Period]]] = {}
    events = list(events)
    got = filled(events)
    for e in events:
        if e.get("event") != "position_opened" or not isinstance(e.get("arms"), dict):
            continue
        d = _day(e)
        if d is None:
            continue
        when = "after" if d >= split else "before"
        for name, side in e["arms"].items():
            if side not in SIDES:
                continue
            p = out.setdefault(name, {w: {s: Period() for s in SIDES} for w in PERIODS})[when][side]
            pid = e.get("pid")
            p.opened += pid in got
            if pid in results:
                p.closed += 1
                if results[pid] is not None:
                    p.values.append(float(results[pid]))
    for per in out.values():
        for sides in per.values():
            for p in sides.values():
                if p.values:
                    p.measured, p.mean_r = len(p.values), sum(p.values) / len(p.values)
    return out


def _date_words(day: date) -> str:
    return f"{day:%B} {day.day}, {day.year}"


def period_words(per: Optional[Mapping[str, Mapping[str, Period]]], split: Optional[date]) -> str:
    """One test's trades before and after the dated change, in plain English.
    Empty until a trade of the test has opened on or after the date (nothing
    to split yet). Counts only, until BOTH sides of a period have 20 closed
    trades with a measurable result; then that period's gap with its 95% range."""
    if per is None or split is None or not any(per["after"][s].opened for s in SIDES):
        return ""
    before, after = per["before"], per["after"]
    text = (f" From {_date_words(split)} the expiry window for same-day option trades is counted in trading days, "
            f"so this test's trades are also counted before and since that day. With the change: "
            f"{_n(before['on'].closed, 'closed trade')} before and {after['on'].closed} since. Without it: "
            f"{before['off'].closed} before and {after['off'].closed} since.")
    for label, sides in (("Before that day", before), ("Since that day", after)):
        on, off = sides["on"], sides["off"]
        if min(on.measured, off.measured) < MIN_SIDE:
            continue
        diff, low, high = gap(on.values, off.values)
        text += (f" {label} the gap is {_amount(diff)} per $1 risked in favour of the days "
                 f"{'with' if diff >= 0 else 'without'} the change, with a 95% range from {_signed(low)} to "
                 f"{_signed(high)}" + (", so it could still be luck." if low <= 0 <= high else "."))
    return text


def period_row(per: Optional[Mapping[str, Mapping[str, Period]]], split: date) -> str:
    """The scoreboard's row: the counts on each side of the date, always shown."""
    def cell(when: str) -> str:
        sides = (per or {}).get(when) or {s: Period() for s in SIDES}
        return ", ".join(f"{side} {sides[side].opened} opened / {sides[side].closed} closed" for side in SIDES)
    return (f"  same-day option window in trading days from {split.isoformat()}: before, {cell('before')}; "
            f"from it on, {cell('after')}")

# -- the overlap and the leaders -------------------------------------------------------------------

@dataclass
class Group:
    days: int = 0
    opened: int = 0
    closed: int = 0
    measured: int = 0
    mean_r: Optional[float] = None
    values: list = field(default_factory=list)


@dataclass
class Leaders:
    days: int = 0                  # rules-first days that logged their leaders
    listed: int = 0                # leader slots listed (a name on a day)
    names: int = 0                 # distinct names
    proposed: int = 0              # leader ideas the plans proposed
    armed: int = 0
    by_bar: int = 0                # turned away by the single-stock bar (the days with both tests on)
    by_limit: int = 0              # turned away because the day's one outside name was used
    no_reason: int = 0             # outside the usual list with no written justification
    other: int = 0
    held_known: int = 0            # leader slots on days the sleeve's monthly plan could be read
    held: int = 0                  # of them, names that plan holds
    held_names: int = 0


@dataclass
class Overlap:
    both: Group = field(default_factory=Group)       # rules-first days with the single-stock bar also on
    alone: Group = field(default_factory=Group)      # rules-first days without it
    proposed_both: int = 0         # leader ideas proposed on the days with both
    by_bar_both: int = 0           # of them, turned away by the bar
    armed_both: int = 0
    leaders: Leaders = field(default_factory=Leaders)


def overlap(events: Iterable[Mapping], results: Mapping[str, Optional[float]],
            held_for: Optional[Callable[[date], Optional[set]]] = None) -> Optional[Overlap]:
    """Rules-first's days split by whether the single-stock bar was also on,
    and what happened to the momentum leaders. None before rules-first has a
    day. ``held_for(day)``: the names in the momentum sleeve's plan for that
    month (read by the runner as a file; the AI trader never sees it), or
    None when it cannot be read."""
    rows = list(events)
    got = filled(rows)
    sides_of: dict[date, dict] = {}
    leaders_of: dict[date, list] = {}
    for e in rows:
        if e.get("event") != "plan_pass" or not isinstance(e.get("arms"), dict):
            continue
        d = _day(e)
        if d is None:
            continue
        sides_of.setdefault(d, {}).update(e["arms"])
        if e.get("leaders"):
            leaders_of[d] = [str(s).upper() for s in e["leaders"]]
    on_days = {d for d, sides in sides_of.items() if sides.get("rules_first") == "on"}
    if not on_days:
        return None
    both_days = {d for d in on_days if sides_of[d].get("single_stock_bar") == "on"}
    out = Overlap()
    out.both.days, out.alone.days = len(both_days), len(on_days - both_days)
    lead = out.leaders
    names: set[str] = set()
    held_names: set[str] = set()
    for d in sorted(on_days):
        todays = leaders_of.get(d)
        if todays is None:
            continue
        lead.days += 1
        lead.listed += len(todays)
        names.update(todays)
        held = held_for(d) if held_for is not None else None
        if held is not None:
            lead.held_known += len(todays)
            mine = [s for s in todays if s in held]
            lead.held += len(mine)
            held_names.update(mine)
    lead.names, lead.held_names = len(names), len(held_names)
    for e in rows:
        kind, d = e.get("event"), _day(e)
        if d not in on_days:
            continue
        todays = set(leaders_of.get(d) or ())
        if kind == "plan_pass":
            hits = sum(1 for item in e.get("watchlist") or [] if str(item.get("symbol", "")).upper() in todays)
            lead.proposed += hits
            if d in both_days:
                out.proposed_both += hits
        elif kind == "trigger_armed":
            t = e.get("trigger") if isinstance(e.get("trigger"), dict) else {}
            if str(t.get("symbol", "")).upper() in todays:
                lead.armed += 1
                out.armed_both += d in both_days
        elif kind == "trigger_refused":
            item = e.get("item") if isinstance(e.get("item"), dict) else {}
            if str(item.get("symbol", "")).upper() not in todays:
                continue
            reason = str(e.get("reason") or "")
            if reason.startswith(BAR_REFUSAL):
                lead.by_bar += 1
                out.by_bar_both += d in both_days
            elif LIMIT_USED in reason:
                lead.by_limit += 1
            elif NO_JUSTIFICATION in reason:
                lead.no_reason += 1
            else:
                lead.other += 1
        elif kind == "position_opened":
            sides = e.get("arms") if isinstance(e.get("arms"), dict) else {}
            if sides.get("rules_first") != "on":
                continue
            g = out.both if sides.get("single_stock_bar") == "on" else out.alone
            pid = e.get("pid")
            g.opened += pid in got
            if pid in results:
                g.closed += 1
                if results[pid] is not None:
                    g.values.append(float(results[pid]))
    for g in (out.both, out.alone):
        if g.values:
            g.measured, g.mean_r = len(g.values), sum(g.values) / len(g.values)
    return out


# -- words -----------------------------------------------------------------------------------------

def _cents(r: Optional[float]) -> str:
    if r is None:
        return "no result yet"
    c = round(abs(r) * 100)
    amount = f"${c / 100:.2f}" if c >= 100 else f"{c}¢"
    return ("earned " if r >= 0 else "lost ") + amount + " per $1 risked"


def _amount(r: float) -> str:
    c = round(abs(r) * 100)
    return f"${c / 100:.2f}" if c >= 100 else f"{c}¢"


def _signed(r: float) -> str:
    return ("+" if r >= 0 else "−") + _amount(r)


def _n(count: int, word: str) -> str:
    return f"{count} {word}{'s' if count != 1 else ''}"


def comparable(sides: Mapping[str, Side]) -> bool:
    """Both sides have at least 20 closed trades whose risk could be measured
    (human ruling 2026-12-22, third). Before that NOTHING is compared on any
    display: no average, no difference, no range."""
    return min(sides["on"].measured, sides["off"].measured) >= MIN_SIDE


def _counts(s: Side) -> str:
    """One side before it may be compared: its sessions and closed trades, no result."""
    text = f"{_n(s.days, 'session')} and {_n(s.closed, 'closed trade')}"
    return text + (f" ({s.measured} with a measurable result)" if s.measured != s.closed else "")


def reading(sides: Mapping[str, Side], per_side: bool = False) -> str:
    """How far the test may be read (human rulings 2026-12-21, night, and
    2026-12-22). Under 20 closed trades on each side: "too early to compare",
    and no figure. From 20 a side: the gap with its 95% range, a first look.
    A verdict only with BOTH 60 sessions and 20 closed trades on each side. A
    session counts when a plan was made that day while the test was running,
    whichever side the coin fell (``on.days + off.days``: the days a plan pass
    recorded the arm). ``per_side``: the test needs its 60 sessions on EACH
    side (``PER_SIDE``)."""
    on, off = sides["on"], sides["off"]
    if not comparable(sides):
        return (f" Too early to compare: each side needs {MIN_SIDE} closed trades first." + needs(sides, per_side))
    diff, low, high = gap(on.values, off.values)
    return (f" The gap is {_amount(diff)} per $1 risked in favour of the days "
            f"{'with' if diff >= 0 else 'without'} the change, with a 95% range from {_signed(low)} to "
            f"{_signed(high)}" + (", so it could still be luck." if low <= 0 <= high else ".")
            + f" {MIN_SIDE} closed trades a side is a first look, not a verdict." + needs(sides, per_side))


def needs(sides: Mapping[str, Side], per_side: bool = False) -> str:
    """What a verdict still needs: sessions and closed trades, counts only."""
    on, off = sides["on"], sides["off"]
    text = ""
    if per_side:
        if min(on.days, off.days) < MIN_SESSIONS:
            return text + (f" {_n(on.days, 'session')} with the change and {off.days} without, of the {MIN_SESSIONS} "
                           f"each side needs (the rule written before this test began): nothing is adopted or "
                           f"retired before then, and a verdict also needs {MIN_SIDE} closed trades on each side.")
        if min(on.measured, off.measured) < MIN_SIDE:
            return text + (f" {MIN_SESSIONS} sessions on each side are in, but a verdict also needs {MIN_SIDE} closed "
                           f"trades on each side ({on.measured} and {off.measured} so far).")
        return text + (f" {MIN_SESSIONS} sessions and {MIN_SIDE} closed trades on each side are in: it is yours to "
                       f"rule on.")
    sessions = on.days + off.days
    if sessions < MIN_SESSIONS:
        text += (f" {_n(sessions, 'session')} of {MIN_SESSIONS} so far: nothing is adopted or retired before "
                 f"{MIN_SESSIONS}, and a verdict also needs {MIN_SIDE} closed trades on each side.")
    elif min(on.measured, off.measured) < MIN_SIDE:
        text += (f" {MIN_SESSIONS} sessions are in, but a verdict also needs {MIN_SIDE} closed trades on each side "
                 f"({on.measured} and {off.measured} so far).")
    else:
        text += f" {MIN_SESSIONS} sessions and {MIN_SIDE} closed trades on each side are in: it is yours to rule on."
    return text


def overlap_words(found: Optional[Overlap]) -> str:
    """The days with both tests on, apart, and the leader counts, in plain English."""
    if found is None:
        return ""
    both, alone, lead = found.both, found.alone, found.leaders
    text = (f" It ran on {_n(both.days, 'day')} when the funds-only test was also on and {_n(alone.days, 'day')} "
            f"when it was not; the two are counted apart, because the funds-only test stands in front of the "
            f"momentum leaders, which are single companies.")
    if both.days:
        text += (f" On the days with both, the AI proposed {_n(found.proposed_both, 'leader idea')}: "
                 f"{found.by_bar_both} turned away by the funds-only test, {found.armed_both} armed.")
    # the two groups of days are compared like two sides: no average before 20 closed trades in each
    show = min(both.measured, alone.measured) >= MIN_SIDE
    for label, g in (("with both", both), ("with rules-first alone", alone)):
        if g.days:
            text += (f" Trades from days {label}: {g.closed} closed"
                     + (f", on average {_cents(g.mean_r)}" if show else "") + ".")
    if (both.days or alone.days) and not show:
        text += " Too early to compare the two."
    if lead.days:
        text += (f" The limit of one name a day from outside the usual list turned away a second leader "
                 f"{_n(lead.by_limit, 'time')} in {_n(lead.days, 'day')}.")
        if lead.held_known:
            text += (f" Of {_n(lead.held_known, 'leader slot')} listed, {lead.held} were names the momentum "
                     f"rules' own monthly plan already holds.")
        else:
            text += " Whether the momentum rules' own plan holds a leader could not be read."
    return text


def words(name: str, sides: Mapping[str, Side], extra: str = "") -> str:
    """One arm in plain English."""
    on, off = sides["on"], sides["off"]
    label = label_of(name)
    show = comparable(sides)
    if show:
        text = (f"Test, {label}: {on.days} day{'s' if on.days != 1 else ''} with the change and {off.days} without. "
                f"With it, {on.closed} trade{'s' if on.closed != 1 else ''} closed and on average {_cents(on.mean_r)}"
                f"; without it, {off.closed} closed and on average {_cents(off.mean_r)}.")
    else:
        # under 20 closed trades a side: the counts and nothing else (human ruling 2026-12-22, third)
        text = (f"Test, {label}: Too early to compare. With the change: {_counts(on)}. Without it: {_counts(off)}. "
                f"Each side needs {MIN_SIDE} closed trades before the two are compared.")
    if name == "single_stock_bar":
        text += (" On its days an idea in a single company needs a dated reason and high confidence, and almost "
                 "none qualify, so in practice those days trade funds only.")
        if on.days:
            text += (f" It turned away {on.refused_by_arm} single-company idea"
                     f"{'s' if on.refused_by_arm != 1 else ''}; {on.single_at_bar} of the {on.single_proposed} "
                     f"proposed on its days were confident enough.")
    if name == "rules_first" and on.days:
        text += (f" The AI proposed {on.refused_by_arm} idea{'s' if on.refused_by_arm != 1 else ''} from outside the "
                 f"rules' list, and each was turned away.")
    if name == "fast_market_call":
        text += " Its practice runs before the start were permission to test it, not evidence that it works."
    per_side = name in PER_SIDE
    return text + (reading(sides, per_side) if show else needs(sides, per_side)) + extra


def lines(found: Mapping[str, Mapping[str, Side]], both: Optional[Overlap] = None,
          per: Optional[Mapping[str, Mapping]] = None, split: Optional[date] = None) -> list[str]:
    """The scoreboard's block."""
    if not found:
        return []
    out = ["A/B ARMS (improvement plan, rulings 2026-12-21; each arm its own coin per session day, never re-flipped; "
           f"nothing compared before {MIN_SIDE} closed trades a side, which is a first look; no arm adopted or "
           f"retired before {MIN_SESSIONS} sessions)"]
    for name in sorted(found):
        out.append(f" {name}:")
        show = comparable(found[name])
        for side in SIDES:
            s = found[name][side]
            mean = "n/a" if s.mean_r is None else f"{s.mean_r:+.2f}R"
            row = (f"  {side:>3}: {s.days} days, {s.passes} plan passes, {s.armed} armed, {s.opened} opened, "
                   f"{s.closed} closed" + (f", won {s.won}/{s.measured}, mean {mean}" if show
                                           else f" ({s.measured} measured)"))
            if name == "single_stock_bar":
                row += (f"; single-company ideas proposed {s.single_proposed} ({s.single_at_bar} at the bar or over)"
                        + (f", refused by the bar {s.refused_by_arm}" if side == "on" else ""))
            elif name in REFUSALS and side == "on":
                row += f"; refused by the arm's rule {s.refused_by_arm}"
            out.append(row)
        g = gap(found[name]["on"].values, found[name]["off"].values)
        out.append("  on - off: " + (f"{g[0]:+.2f}R [95% {g[1]:+.2f}, {g[2]:+.2f}]" if show and g is not None
                                     else f"too early to compare (under {MIN_SIDE} closed trades a side)"))
        if name == "rules_first" and both is not None:
            lead = both.leaders
            apart = min(both.both.measured, both.alone.measured) >= MIN_SIDE
            for label, grp in (("with the single-stock bar also on", both.both), ("rules-first alone", both.alone)):
                mean = "n/a" if grp.mean_r is None else f"{grp.mean_r:+.2f}R"
                out.append(f"  days {label}: {grp.days} days, {grp.opened} opened, {grp.closed} closed"
                           + (f", mean {mean}" if apart else f" ({grp.measured} measured; too early to compare)"))
            out.append(f"  leaders on the both-on days: proposed {both.proposed_both}, refused by the bar "
                       f"{both.by_bar_both}, armed {both.armed_both}")
            out.append(f"  leaders, all rules-first days ({lead.days} logged): {lead.listed} slots, {lead.names} names; "
                       f"proposed {lead.proposed}, armed {lead.armed}, refused by the bar {lead.by_bar}, by the "
                       f"one-outside-name limit {lead.by_limit}, no justification {lead.no_reason}, other {lead.other}; "
                       f"in the momentum sleeve's monthly plan {lead.held} of {lead.held_known} slots "
                       f"({lead.held_names} names)")
        if split is not None:
            out.append(period_row((per or {}).get(name), split))
        out.append(f"  {words(name, found[name], _extra(name, both, per, split))}")
    return out


def _extra(name: str, both: Optional[Overlap], per: Optional[Mapping[str, Mapping]], split: Optional[date]) -> str:
    """What follows a test's own sentence: rules-first's overlap, then the trades before and after a dated change."""
    return ((overlap_words(both) if name == "rules_first" else "")
            + period_words((per or {}).get(name), split))


def card_line(found: Mapping[str, Mapping[str, Side]], both: Optional[Overlap] = None,
              per: Optional[Mapping[str, Mapping]] = None, split: Optional[date] = None) -> str:
    return " ".join(words(name, found[name], _extra(name, both, per, split))
                    for name in sorted(found))


def as_dicts(found: Mapping[str, Mapping[str, Side]], both: Optional[Overlap] = None,
             starts: Optional[Mapping[str, Optional[date]]] = None,
             per: Optional[Mapping[str, Mapping]] = None, split: Optional[date] = None) -> list[dict]:
    """For the dashboard's feed: one row an arm, its plain sentence and both
    sides, and what a verdict needs (the sessions so far, the last one, the
    arm's start), from which the feed estimates the earliest verdict date.
    ``sides`` and ``gap`` carry the underlying figures whatever the counts
    (kept, human ruling 2026-12-22, third); ``comparable`` says whether any
    display may show them."""
    out = []
    for name in sorted(found):
        g = gap(found[name]["on"].values, found[name]["off"].values)
        on, off = found[name]["on"], found[name]["off"]
        start = (starts or {}).get(name)
        per_side = name in PER_SIDE
        row = {"name": name, "label": label_of(name), "per_side": per_side, "comparable": comparable(found[name]),
               "sessions": min(on.days, off.days) if per_side else on.days + off.days,
               "need_sessions": MIN_SESSIONS, "need_side": MIN_SIDE,
               "last_day": max(on.last_day, off.last_day) or None,
               "start": start.isoformat() if isinstance(start, date) else None,
               "words": words(name, found[name], _extra(name, both, per, split)),
               "sides": {side: dict(found[name][side].__dict__) for side in SIDES},
               "gap": None if g is None else {"diff": g[0], "low": g[1], "high": g[2]}}
        if split is not None:
            # the dated change and each period's figures, kept whatever the counts (the displays show
            # counts only before 20 closed trades a side in a period)
            mine = (per or {}).get(name) or {w: {s: Period() for s in SIDES} for w in PERIODS}
            row["split"] = {"date": split.isoformat(), "what": "same-day option window counted in trading days",
                            "periods": {w: {s: dict(mine[w][s].__dict__) for s in SIDES} for w in PERIODS}}
        if name == "rules_first" and both is not None:
            row["overlap"] = {"both": dict(both.both.__dict__), "alone": dict(both.alone.__dict__),
                              "proposed_both": both.proposed_both, "by_bar_both": both.by_bar_both,
                              "armed_both": both.armed_both, "leaders": dict(both.leaders.__dict__)}
        out.append(row)
    return out
