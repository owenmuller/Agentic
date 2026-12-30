"""Fund focus (human ruling 2026-12-02, C): READ-ONLY, software only.

Does the AI trader do better on market bets than on single names? Two reads,
both from its own ledger:

  as traded   every closed AI-trader trade, split as the scoreboard splits it
              (ruling 2026-11-04, item 7): a fund is any ETF and any option
              on a fund, the broker's asset name deciding; everything else is
              a single-name pick. Mean return on cost per group with a 95%
              bootstrap interval, and the difference.
  ideas       every proposed idea (taken, unfilled, refused or never placed;
              one per name, day and direction under its most consequential
              fate, as the learning feed dedupes), replayed at its OWN stop
              and target distances on the underlying by the review shadows'
              simulator, sized at 2% of a $100k NAV at risk, capped at 18.75%
              of NAV as the live rule is. Options are scored on their
              underlying; a put's falling underlying is its gain (MEASUREMENT
              ONLY: no short is ever placed). Mean R (return / stop distance)
              per group with intervals, net, win rate, max drawdown.

The FUND BOOK is the ideas read restricted to funds from ``FORWARD_START``
(the ruling's day): the software shadow book, graded at 20 sessions. Nothing
here places an order, reads P&L into any prompt or changes any rule.
"""
from __future__ import annotations

import random
import statistics
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any, Callable, Iterable, Optional

from lab import rmultiple
from lab.review_shadows import BULLISH, NY, Simulator, _ts, realized

#: The fund book starts at the ruling (human ruling 2026-12-02, C), graded at 20 sessions.
FORWARD_START = date(2026, 12, 2)
GRADE_SESSIONS = 20
HISTORY_START = date(2026, 10, 13)
NAV, RISK, CAP = 100_000.0, 0.02, 0.1875
FATE = {"taken": 0, "unfilled": 1, "refused": 2, "unplaced": 3}
#: The fund book is not read below this many scored ideas a side (human ruling
#: 2026-12-29: "say 'too few to read' for the fund book"). The number is the
#: project's standing bar for a comparison (20 a side, ruling 2026-12-22): my
#: reading, the cautious one. A display rule only: every idea is still replayed
#: and scored, and the counts are printed.
READ_MIN = 20
#: The planner's first session (``lab.yaml ai_trader.planner.regime_start``): the Friday
#: report's as-traded line is split on it (human ruling 2026-12-30, item 5).
PLANNER_START = date(2026, 12, 3)
#: The fund book was RETIRED at its grading (human ruling 2026-12-30, item 5). It reads the
#: scans' ideas, and the planner replaced the scans on PLANNER_START, so it could never fill
#: (3 fund ideas and 3 single-name ideas scored at session 20). Its records are kept; the hand
#: command still prints it, marked retired; no card and no experiment follows it.
RETIRED = date(2026, 12, 30)


def _f(value: Any) -> Optional[float]:
    try:
        return float(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


def _day(stamp: str) -> date:
    return datetime.fromisoformat(str(stamp)).astimezone(NY).date()


@dataclass
class Idea:
    day: date
    scan: str
    symbol: str
    instrument: str
    horizon: str
    status: str
    stop_pct: Optional[float]
    target_pct: Optional[float]
    anchor: Optional[float]
    when: Optional[datetime]
    pid: Optional[str]
    fund: bool = False
    #: filled by ``score``: None while pending or unscorable
    ret: Optional[float] = None
    r: Optional[float] = None
    pnl: Optional[float] = None
    exit_at: Optional[str] = None
    reason: Optional[str] = None
    note: Optional[str] = None


def ideas(events: list[dict], since: date) -> list[Idea]:
    """Every proposed idea from ``since``, one per name, day and direction
    under its most consequential fate (taken > unfilled > refused > never
    placed). The entry price is the actual fill for a taken stock or ETF,
    else the price the engine anchored on (the plan, the anchor check, or a
    refusal's recorded levels) - never a guess: no price, no score."""
    opened = [e for e in events if e.get("event") == "position_opened"]
    fate = {e["pid"]: e.get("reason") for e in events if e.get("event") == "position_closed"}
    rejected = [e for e in events if e.get("event") == "idea_rejected"]
    anchors = {(str(e.get("scan")), _day(e["at"]), str(e.get("symbol", "")).upper()): e
               for e in events if e.get("event") == "anchor_check"}
    fills: dict[str, dict] = {}
    for e in events:
        if e.get("event") == "settled" and e.get("side") == "buy" and (_f(e.get("filled_qty")) or 0) > 0:
            fills.setdefault(e.get("pid"), e)

    def same(row: dict, scan: str, d: date, symbol: str) -> bool:
        return str(row.get("scan")) == scan and _day(row["at"]) == d and str(row.get("symbol", "")).upper() == symbol

    out: list[Idea] = []
    for p in events:
        if p.get("event") != "llm_pass" or _day(p["at"]) < since:
            continue
        d, scan, seen = _day(p["at"]), str(p.get("scan") or ""), set()
        for idea in p.get("ideas") or []:
            symbol = str(idea.get("symbol") or "").upper().strip()
            if not symbol or symbol in seen:
                continue
            seen.add(symbol)
            plan = next((o for o in opened if same(o, scan, d, symbol)), None)
            refusal = next((r for r in rejected if same(r, scan, d, symbol)), None)
            if plan is not None:
                status = "unfilled" if fate.get(plan["pid"]) == "entry_unfilled" else "taken"
            else:
                status = "refused" if refusal is not None else "unplaced"
            instrument = str(idea.get("instrument") or "stock")
            anchor, when = None, None
            if plan is not None:
                when = datetime.fromisoformat(plan["at"])
                if status == "taken" and instrument in ("stock", "etf") and plan["pid"] in fills:
                    anchor = _f(fills[plan["pid"]].get("avg_price"))
                if anchor is None:
                    anchor = _f(plan.get("anchor_mid"))
            mark = anchors.get((scan, d, symbol))
            if anchor is None and mark is not None:
                anchor, when = _f(mark.get("live_mid")), datetime.fromisoformat(mark["at"])
            if anchor is None and refusal is not None:
                anchor = _f((refusal.get("levels") or {}).get("anchor"))
                when = datetime.fromisoformat(refusal["at"])
            out.append(Idea(d, scan, symbol, instrument, str(idea.get("horizon") or ""), status,
                            _f(idea.get("stop_pct")), _f(idea.get("target_pct")), anchor, when,
                            plan["pid"] if plan else None))
    best: dict[tuple, Idea] = {}
    for g in out:
        key = (g.day, g.symbol, "short" if g.instrument == "put" else "long")
        if key not in best or FATE[g.status] < FATE[best[key].status]:
            best[key] = g
    return sorted(best.values(), key=lambda g: (g.day, g.scan, g.symbol))


def classify(rows: Iterable[Idea], fund: Callable[[str], bool]) -> None:
    for g in rows:
        g.fund = g.instrument == "etf" or fund(g.symbol)


def score(rows: Iterable[Idea], sim: Simulator) -> None:
    """Each idea at its own stop and target distances, 2% of NAV at risk, the
    position capped at 18.75% of NAV (the live cap)."""
    for g in rows:
        if g.horizon not in ("intraday", "days", "weeks"):
            g.note = "no horizon"
            continue
        if not g.stop_pct or not g.target_pct or not g.anchor or g.when is None:
            g.note = "no stop, target or entry price"
            continue
        stop, target = g.stop_pct / 100, g.target_pct / 100
        bull = g.instrument in BULLISH
        result = sim.run(g.symbol, g.instrument, g.horizon, g.when, g.anchor,
                         g.anchor * (1 - stop if bull else 1 + stop), g.anchor * (1 + target if bull else 1 - target))
        if result.status != "done":
            g.note = result.status
            continue
        g.ret, g.r, g.reason, g.exit_at = result.ret, result.ret / stop, result.reason, result.exit_at
        g.pnl = min(RISK * NAV / stop, CAP * NAV) * result.ret


def interval(values: list[float], n: int = 10000, seed: int = 7) -> tuple[float, float, float]:
    """(mean, low, high): a 95% bootstrap interval on the mean."""
    rnd = random.Random(seed)
    means = sorted(statistics.mean(rnd.choices(values, k=len(values))) for _ in range(n))
    return statistics.mean(values), means[int(0.025 * n)], means[int(0.975 * n)]


def difference(a: list[float], b: list[float], n: int = 10000, seed: int = 11) -> tuple[float, float, float]:
    """(mean a - mean b, low, high): two independent groups, resampled apart."""
    rnd = random.Random(seed)
    diffs = sorted(statistics.mean(rnd.choices(a, k=len(a))) - statistics.mean(rnd.choices(b, k=len(b)))
                   for _ in range(n))
    return statistics.mean(a) - statistics.mean(b), diffs[int(0.025 * n)], diffs[int(0.975 * n)]


def _drawdown(rows: list[Idea]) -> float:
    path = peak = worst = 0.0
    for g in sorted(rows, key=lambda g: _ts(g.exit_at)):
        path += g.pnl or 0.0
        peak = max(peak, path)
        worst = min(worst, path - peak)
    return worst


def _book(name: str, rows: list[Idea], floor: int = 2) -> str:
    """``floor``: below this many scored ideas the line gives counts only."""
    done = [g for g in rows if g.r is not None]
    pending = sum(1 for g in rows if g.note == "pending")
    if len(done) < floor:
        few = f": too few to read (under {floor} scored)" if floor > 2 else ""
        return f"  {name}: {len(rows)} idea(s), {len(done)} scored, {pending} pending{few}"
    m, lo, hi = interval([g.r for g in done])
    return (f"  {name}: {len(rows)} idea(s), {len(done)} scored ({pending} pending) - net ${sum(g.pnl for g in done):+,.0f}, "
            f"mean R {m:+.2f} [95% {lo:+.2f}, {hi:+.2f}], mean {statistics.mean(g.ret for g in done):+.2%} a trade, "
            f"won {sum(g.ret > 0 for g in done)}/{len(done)}, max drawdown ${_drawdown(done):+,.0f}")


def _versus(funds: list[Idea], singles: list[Idea]) -> str:
    a, b = [g.r for g in funds if g.r is not None], [g.r for g in singles if g.r is not None]
    if len(a) < 2 or len(b) < 2:
        return "  funds minus single names: too few scored"
    m, lo, hi = difference(a, b)
    return f"  funds minus single names, mean R: {m:+.2f} [95% {lo:+.2f}, {hi:+.2f}] (n {len(a)} vs {len(b)})"


def _cents(r: float) -> str:
    """Per unit of risk in the dashboard's words: +0.31 -> '+31¢'."""
    c = round(r * 100)
    sign = "+" if c > 0 else "−" if c < 0 else ""
    return f"{sign}${abs(c) / 100:.2f}" if abs(c) >= 100 else f"{sign}{abs(c)}¢"


def _range_words(m: float, lo: float, hi: float) -> str:
    if lo > 0:
        return "the whole range is above zero, so the gap is unlikely to be luck"
    if hi < 0:
        return "the whole range is below zero, so the gap is unlikely to be luck"
    return "the range includes zero, so the gap could still be luck"


def _split(name_a: str, a: list[float], name_b: str, b: list[float], what: str, floor: int = 2,
           why: str = "") -> str:
    """``floor``: below this many on either side nothing is compared and no
    average is printed, only the counts and ``why``."""
    if len(a) < floor or len(b) < floor:
        if floor > 2:
            return (f"{what}: too few to read. {len(a)} {name_a} and {len(b)} {name_b} could be scored; a reading "
                    f"needs at least {floor} of each.{' ' + why if why else ''}")
        return (f"{what}: too few to compare yet ({len(a)} {name_a}, {len(b)} {name_b}).")
    m, lo, hi = difference(a, b)
    better = "better" if m >= 0 else "worse"
    return (f"{what}: {name_a} made {_cents(statistics.mean(a))} per $1 risked over {len(a)}, {name_b} "
            f"{_cents(statistics.mean(b))} over {len(b)}. {name_a.capitalize()} did {_cents(abs(m)).lstrip('+−')} "
            f"{better} per $1; the likely range of that gap runs from {_cents(lo)} to {_cents(hi)}, and "
            f"{_range_words(m, lo, hi)}.")


def plain(events: list[dict], fund: Callable[[str], bool], history: list[Idea]) -> list[str]:
    """The fund-against-single-names split in plain words (human request
    2026-12-21, for the 2026-12-30 grading): as traded since HISTORY_START,
    and the fund book's replayed ideas from FORWARD_START. Figures are per $1
    risked with a 95% bootstrap range on the difference.

    The as-traded result and its range lead; the fund book says "too few to
    read" below READ_MIN scored ideas a side (human ruling 2026-12-29)."""
    rs = traded_rs(events, fund, HISTORY_START)
    lines = ["IN PLAIN WORDS",
             _split("fund trades", rs[True], "single names", rs[False],
                    f"Trades as made since {HISTORY_START:%b} {HISTORY_START.day}"),
             _split("fund ideas", [g.r for g in history if g.day >= FORWARD_START and g.fund and g.r is not None],
                    "single-name ideas",
                    [g.r for g in history if g.day >= FORWARD_START and not g.fund and g.r is not None],
                    f"The fund book, every idea since {FORWARD_START:%b} {FORWARD_START.day} replayed at its own "
                    "stop and target", floor=READ_MIN, why=SCANS_ONLY),
             ""]
    return lines


#: Why the fund book stopped growing: ``ideas`` reads the scans' proposals
#: (``llm_pass`` rows), and the planner (on from 2026-12-03) arms triggers.
SCANS_ONLY = ("This book counts ideas from the five daily scans only. Since Dec 3 the AI trader plans ahead and arms "
              "triggers instead, which this book does not count.")


def traded_rs(events: list[dict], fund: Callable[[str], bool], since: date, until: Optional[date] = None
              ) -> dict[bool, list[float]]:
    """Per unit of risk of every closed trade opened from ``since`` (and before
    ``until``, when given), funds (True) and single names."""
    plans = {e["pid"]: e for e in events if e.get("event") == "position_opened" and _day(e["at"]) >= since
             and (until is None or _day(e["at"]) < until)}
    money = realized(events)
    at_risk = rmultiple.risks(events)
    rs: dict[bool, list[float]] = {True: [], False: []}
    for pid, plan in plans.items():
        if pid not in money:
            continue
        is_fund = plan.get("instrument") == "etf" or bool(plan.get("tag")) or fund(str(plan.get("symbol", "")))
        r = rmultiple.r_of(money[pid][0], at_risk.get(pid))
        if r is not None:
            rs[is_fund].append(r)
    return rs


def _traded_period(funds: list[float], singles: list[float]) -> tuple[str, str]:
    """One window of the as-traded split: (the scoreboard's words, the card's
    plain words). Each group's mean with its 95% range and the gap with its
    range, as ruled; under two trades a side there is no range to give, and
    under ``READ_MIN`` a side the line says it is a first look only (my
    reading, the cautious one: the figures are shown as asked, flagged)."""
    if len(funds) < 2 or len(singles) < 2:
        return (f"funds {len(funds)} closed, single names {len(singles)} closed: too few for a range",
                f"fund trades closed {len(funds)}, single-stock trades closed {len(singles)}, too few for a range")
    (ma, la, ha), (mb, lb, hb), (m, lo, hi) = interval(funds), interval(singles), difference(funds, singles)
    few = min(len(funds), len(singles)) < READ_MIN
    board = (f"funds {len(funds)} closed, mean R {ma:+.2f} [95% {la:+.2f}, {ha:+.2f}]; single names {len(singles)} "
             f"closed, mean R {mb:+.2f} [95% {lb:+.2f}, {hb:+.2f}]; funds minus single names {m:+.2f} "
             f"[95% {lo:+.2f}, {hi:+.2f}]" + (f"; under {READ_MIN} closed a side: a first look only" if few else ""))
    card = (f"funds {_cents(ma)} per $1 risked over {len(funds)} trades, single stocks {_cents(mb)} over "
            f"{len(singles)}, gap {_cents(m)} with a 95% range from {_cents(lo)} to {_cents(hi)}"
            + (f" (under {READ_MIN} trades a side: a first look only)" if few else ""))
    return board, card


def friday(events: list[dict], fund: Callable[[str], bool], split: date = PLANNER_START) -> tuple[list[str], str]:
    """The Friday report's funds-against-single-names result, AS TRADED (human
    ruling 2026-12-30, item 5; in place of the retired fund book): every closed
    AI-trader trade whose risk could be measured, per $1 risked with its 95%
    range, since ``HISTORY_START`` and split by the day each trade OPENED,
    before ``split`` (the scans) and from it on (the planner). Returns (the
    scoreboard's block, the card's one line). Report only: no decision, prompt
    or sizing input reads it."""
    windows = ((f"since {HISTORY_START}", f"Since {HISTORY_START:%b} {HISTORY_START.day}",
                traded_rs(events, fund, HISTORY_START)),
               (f"opened before {split}", f"Opened before {split:%b} {split.day}",
                traded_rs(events, fund, HISTORY_START, split)),
               (f"opened from {split} on", f"Opened from {split:%b} {split.day}", traded_rs(events, fund, split)))
    lines = ["FUNDS AGAINST SINGLE NAMES, AS TRADED (human ruling 2026-12-30, item 5; the fund book is retired) - "
             "closed AI-trader trades whose risk could be measured, by the day each opened; R = P&L / dollars at "
             "risk at entry"]
    card = []
    for label, short, rs in windows:
        board, words = _traded_period(rs[True], rs[False])
        lines.append(f"  {label}: {board}")
        card.append(f"{short}: {words}")
    return lines, ". ".join(card) + "."


def as_traded(events: list[dict], fund: Callable[[str], bool], since: date) -> list[str]:
    plans = {e["pid"]: e for e in events if e.get("event") == "position_opened" and _day(e["at"]) >= since}
    money = realized(events)
    at_risk = rmultiple.risks(events)
    groups: dict[bool, list[float]] = {True: [], False: []}
    rs: dict[bool, list[float]] = {True: [], False: []}   # per unit of risk (ruling 2026-12-02)
    dollars: dict[bool, float] = {True: 0.0, False: 0.0}
    for pid, plan in plans.items():
        if pid not in money:
            continue
        is_fund = plan.get("instrument") == "etf" or bool(plan.get("tag")) or fund(str(plan.get("symbol", "")))
        pnl, cost = money[pid]
        groups[is_fund].append(pnl / cost)
        dollars[is_fund] += pnl
        r = rmultiple.r_of(pnl, at_risk.get(pid))
        if r is not None:
            rs[is_fund].append(r)
    lines = [f"AS TRADED - closed AI-trader trades opened from {since} (real fills)"]
    for flag, name in ((True, "funds (ETFs, options on funds)"), (False, "single names")):
        rets = groups[flag]
        if len(rets) < 2:
            lines.append(f"  {name}: {len(rets)} closed")
            continue
        m, lo, hi = interval(rets)
        lines.append(f"  {name}: {len(rets)} closed, ${dollars[flag]:+,.0f}, won {sum(r > 0 for r in rets)}/{len(rets)}, "
                     f"mean {m:+.1%} on cost [95% {lo:+.1%}, {hi:+.1%}]"
                     + (f", mean R {interval(rs[flag])[0]:+.2f} [95% {interval(rs[flag])[1]:+.2f}, "
                        f"{interval(rs[flag])[2]:+.2f}]" if len(rs[flag]) >= 2 else ""))
    if len(groups[True]) >= 2 and len(groups[False]) >= 2:
        m, lo, hi = difference(groups[True], groups[False])
        lines.append(f"  funds minus single names, mean on cost: {m:+.1%} [95% {lo:+.1%}, {hi:+.1%}]")
    if len(rs[True]) >= 2 and len(rs[False]) >= 2:
        m, lo, hi = difference(rs[True], rs[False])
        lines.append(f"  funds minus single names, mean R as traded: {m:+.2f} [95% {lo:+.2f}, {hi:+.2f}]")
    return lines


def report(events: list[dict], sim: Simulator, fund: Callable[[str], bool], as_of: date,
           sessions_since_start: int) -> str:
    history = ideas(events, HISTORY_START)
    classify(history, fund)
    score(history, sim)
    # the as-traded result and its range lead (human ruling 2026-12-29); the method note follows
    lines = [f"FUND FOCUS - as of {as_of} (human ruling 2026-12-02, C; read-only, software only)"]
    lines += plain(events, fund, history)
    lines += ["How ideas are replayed: at their own stop and target on the underlying (one-minute SIP bars, no stop "
              "slippage), 2% of $100k at risk capped at 18.75% of NAV; options on their underlying, a put's fall as "
              "its gain (measurement only). R = return / stop distance.", ""]
    lines += as_traded(events, fund, HISTORY_START) + [""]
    lines.append(f"IDEAS SINCE {HISTORY_START} (taken or not)")
    funds = [g for g in history if g.fund]
    singles = [g for g in history if not g.fund]
    lines += [_book("funds", funds), _book("single names", singles), _versus(funds, singles)]
    for fate in ("taken", "not taken"):
        pick = (lambda g: g.status == "taken") if fate == "taken" else (lambda g: g.status != "taken")
        lines.append(_book(f"funds, {fate}", [g for g in funds if pick(g)]))
    lines.append("")
    forward = [g for g in history if g.day >= FORWARD_START and g.fund]
    lines.append(f"THE FUND BOOK - fund ideas from {FORWARD_START}: session {sessions_since_start} of "
                 f"{GRADE_SESSIONS} (graded at {GRADE_SESSIONS})")
    if as_of >= RETIRED:
        lines.append(f"  RETIRED {RETIRED} (human ruling): it counts ideas from the scans, which the planner replaced on "
                     f"{PLANNER_START}, so it can never fill. Its records are kept; the as-traded result is on the "
                     "Friday report.")
    lines += [_book("fund book", forward, floor=READ_MIN),
              _book("single names over the same days", [g for g in history if g.day >= FORWARD_START and not g.fund],
                    floor=READ_MIN)]
    unscored: dict[str, int] = {}
    for g in history:
        if g.r is None:
            unscored[g.note or "?"] = unscored.get(g.note or "?", 0) + 1
    if unscored:
        lines.append("  not scored: " + ", ".join(f"{k} {v}" for k, v in sorted(unscored.items())))
    return "\n".join(lines) + "\n"
