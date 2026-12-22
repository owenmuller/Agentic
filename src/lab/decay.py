"""Strategy decay alarm (human request 2026-12-21, item 8 of the AI trader
improvement plan). REPORT ONLY: nothing here retires, shrinks or changes
anything; a recommendation waits for the human.

For every live strategy and every A/B arm, the recent stretch is compared with
the strategy's own baseline:

  trade strategies   (the AI trader, the live mirror, each A/B arm's side)
                     the last ``WINDOW_TRADES`` closed trades' mean per $1
                     risked and win rate, against the range a stretch of that
                     many trades drawn from the baseline usually falls in
  session strategies (the momentum sleeve) the last ``WINDOW_SESSIONS``
                     sessions' excess return over its benchmark (SPMO) and the
                     share of sessions it beat it, likewise

The baseline is the strategy's first ``BASELINE_SESSIONS`` sessions (trades
opened in them; for a session strategy, those sessions). Until that many
sessions have passed it is PROVISIONAL: everything before the window, and a
provisional baseline can raise at most "watch" (the reading that recommends
less: a young record proves little either way). A backtest baseline can be
passed in place of the first sessions (``baseline=``).

The normal range: ``DRAWS`` bootstrap stretches of the window's size from the
baseline; their 5th and 1st percentiles. Recommendation:
  watch    the per-$1 mean or the win rate below its 5th percentile
  shrink   the per-$1 mean below its 1st percentile
  retire   the per-$1 mean AND the win rate both below their 1st percentiles
Above the range or inside it, nothing is flagged. These thresholds are my
readings, stated on the card.
"""
from __future__ import annotations

import random
from dataclasses import dataclass, field
from datetime import date, datetime
from typing import Optional, Sequence
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")
WINDOW_TRADES = 20
WINDOW_SESSIONS = 30
BASELINE_SESSIONS = 60
MIN_BASELINE = 20
DRAWS = 4000
VERDICTS = ("ok", "watch", "shrink", "retire")


@dataclass
class Check:
    name: str
    kind: str                       # "trades" or "sessions"
    window_n: int = 0
    mean: Optional[float] = None    # per $1 risked a trade, or excess a session (a fraction)
    win: Optional[float] = None
    base_n: int = 0
    base_mean: Optional[float] = None
    base_win: Optional[float] = None
    low5: Optional[float] = None
    low1: Optional[float] = None
    high95: Optional[float] = None
    win_low5: Optional[float] = None
    win_low1: Optional[float] = None
    provisional: bool = True
    sessions: int = 0
    verdict: str = "ok"
    note: str = ""                  # why there is no verdict yet
    sentence: str = ""
    extra: dict = field(default_factory=dict)


def _pct(values: list[float], q: float) -> float:
    values = sorted(values)
    return values[min(len(values) - 1, max(0, int(q * len(values))))]


def _range(base: list[float], size: int, seed: int) -> tuple[float, float, float, float, float]:
    """(5th, 1st, 95th percentile of the mean; 5th, 1st of the win rate) of
    ``size``-long stretches drawn from ``base``."""
    rnd = random.Random(seed)
    means, wins = [], []
    for _ in range(DRAWS):
        draw = rnd.choices(base, k=size)
        means.append(sum(draw) / size)
        wins.append(sum(1 for v in draw if v > 0) / size)
    return _pct(means, 0.05), _pct(means, 0.01), _pct(means, 0.95), _pct(wins, 0.05), _pct(wins, 0.01)


def judge(c: Check) -> None:
    if c.mean is None or c.low5 is None:
        c.verdict = "ok"
        return
    below_mean5, below_mean1 = c.mean < c.low5, c.mean < c.low1
    below_win5 = c.win is not None and c.win_low5 is not None and c.win < c.win_low5
    below_win1 = c.win is not None and c.win_low1 is not None and c.win < c.win_low1
    if below_mean1 and below_win1:
        c.verdict = "retire"
    elif below_mean1:
        c.verdict = "shrink"
    elif below_mean5 or below_win5:
        c.verdict = "watch"
    else:
        c.verdict = "ok"
    if c.provisional and c.verdict in ("shrink", "retire"):
        c.verdict = "watch"


def trade_check(name: str, trades: Sequence[tuple[date, date, float]], sessions: Sequence[date],
                baseline: Optional[Sequence[float]] = None, seed: int = 7) -> Check:
    """``trades``: (opened, closed, per $1 risked) of every closed trade."""
    c = Check(name, "trades")
    rows = sorted((t for t in trades if t[2] is not None), key=lambda t: (t[1], t[0]))
    if not rows:
        c.note = "no closed trades yet"
        return c
    first = min(t[0] for t in rows)
    days = [s for s in sessions if s >= first]
    c.sessions = len(days)
    window = rows[-WINDOW_TRADES:]
    c.window_n = len(window)
    rs = [t[2] for t in window]
    c.mean, c.win = sum(rs) / len(rs), sum(1 for r in rs if r > 0) / len(rs)
    if baseline is not None:
        base, c.provisional = list(baseline), False
    elif len(days) >= BASELINE_SESSIONS:
        cut = days[BASELINE_SESSIONS - 1]
        base, c.provisional = [t[2] for t in rows if t[0] <= cut], False
    else:
        base = [t[2] for t in rows[:-WINDOW_TRADES]]
    c.base_n = len(base)
    if len(window) < WINDOW_TRADES:
        c.note = f"{len(window)} closed trades of the {WINDOW_TRADES} a check needs"
        return c
    if len(base) < MIN_BASELINE:
        c.note = f"its baseline has {len(base)} trades of the {MIN_BASELINE} it needs"
        return c
    c.base_mean, c.base_win = sum(base) / len(base), sum(1 for r in base if r > 0) / len(base)
    c.low5, c.low1, c.high95, c.win_low5, c.win_low1 = _range(base, WINDOW_TRADES, seed)
    judge(c)
    return c


def session_check(name: str, excess: dict[date, float], baseline: Optional[Sequence[float]] = None,
                  seed: int = 11, benchmark: str = "SPMO") -> Check:
    """``excess``: the strategy's daily return minus its benchmark's, by session."""
    c = Check(name, "sessions", extra={"benchmark": benchmark})
    days = sorted(excess)
    c.sessions = len(days)
    if not days:
        c.note = "no sessions yet"
        return c
    window = [excess[d] for d in days[-WINDOW_SESSIONS:]]
    c.window_n = len(window)
    c.mean, c.win = sum(window), sum(1 for v in window if v > 0) / len(window)
    if baseline is not None:
        base, c.provisional = list(baseline), False
    elif len(days) >= BASELINE_SESSIONS:
        base, c.provisional = [excess[d] for d in days[:BASELINE_SESSIONS]], False
    else:
        base = [excess[d] for d in days[:-WINDOW_SESSIONS]]
    c.base_n = len(base)
    if len(window) < WINDOW_SESSIONS:
        c.note = f"{len(window)} sessions of the {WINDOW_SESSIONS} a check needs"
        return c
    if len(base) < MIN_BASELINE:
        c.note = f"its baseline has {len(base)} sessions of the {MIN_BASELINE} it needs"
        return c
    c.base_mean, c.base_win = sum(base) * WINDOW_SESSIONS / len(base), sum(1 for v in base if v > 0) / len(base)
    low5, low1, high95, wl5, wl1 = _range(base, WINDOW_SESSIONS, seed)
    # the stretch's total excess is the mean times its length
    c.low5, c.low1, c.high95 = low5 * WINDOW_SESSIONS, low1 * WINDOW_SESSIONS, high95 * WINDOW_SESSIONS
    c.win_low5, c.win_low1 = wl5, wl1
    judge(c)
    return c


# -- words -------------------------------------------------------------------------------------

def _cents(v: Optional[float]) -> str:
    if v is None:
        return "n/a"
    c = round(v * 100)
    sign = "+" if c > 0 else "−" if c < 0 else ""
    return f"{sign}${abs(c) / 100:.2f}" if abs(c) >= 100 else f"{sign}{abs(c)}¢"


def _p(v: Optional[float]) -> str:
    return "n/a" if v is None else f"{v * 100:+.1f}%".replace("-", "−")


RECOMMEND = {"watch": "watch it", "shrink": "shrink it", "retire": "retire it"}


def words(c: Check) -> str:
    """One plain paragraph: what the stretch did, its normal range, and the recommendation."""
    if c.note:
        return f"{c.name}: no check yet ({c.note})."
    if c.kind == "trades":
        did = (f"its last {c.window_n} trades {'made' if c.mean >= 0 else 'lost'} {_cents(abs(c.mean)).lstrip('+')} "
               f"per $1 risked and won {round(c.win * 100)}% of the time")
        normal = (f"a stretch like it usually runs above {_cents(c.low5)} per $1 with at least "
                  f"{round(c.win_low5 * 100)}% wins")
    else:
        bench = c.extra.get("benchmark", "its benchmark")
        did = (f"over its last {c.window_n} sessions it was {_p(c.mean)} against {bench} and beat it on "
               f"{round(c.win * 100)}% of days")
        normal = f"a stretch like it usually ends above {_p(c.low5)} with at least {round(c.win_low5 * 100)}% of days"
    base = ("its record so far (provisional until it has " f"{BASELINE_SESSIONS} sessions)" if c.provisional
            else f"its first {BASELINE_SESSIONS} sessions")
    if c.verdict == "ok":
        where = "above its normal range" if c.high95 is not None and c.mean > c.high95 else "inside its normal range"
        return f"{c.name}: {did}; going by {base}, {normal}. That is {where}: nothing to do."
    return (f"{c.name}: {did}; going by {base}, {normal}. That is below its normal range. "
            f"We recommend: {RECOMMEND[c.verdict]}. Nothing changes until you decide.")


def card_line(checks: Sequence[Check]) -> str:
    flagged = [c for c in checks if c.verdict != "ok"]
    if not flagged:
        ready = sum(1 for c in checks if not c.note)
        return (f"every strategy inside its normal range ({ready} checked, {len(checks) - ready} too young to check)"
                if checks else "no strategies to check")
    return "; ".join(f"{c.name}: {c.verdict}" for c in flagged)


def lines(checks: Sequence[Check]) -> list[str]:
    out = [f"STRATEGY DECAY ALARM (human request 2026-12-21; report only): the last {WINDOW_TRADES} trades or "
           f"{WINDOW_SESSIONS} sessions against the strategy's own baseline (first {BASELINE_SESSIONS} sessions; "
           "provisional before). watch: mean or win rate below the 5th percentile of such stretches; shrink: mean "
           "below the 1st; retire: both below the 1st. A provisional baseline raises at most watch (my readings)."]
    for c in checks:
        out.append("  " + words(c))
    return out


def as_dict(c: Check) -> dict:
    return {"name": c.name, "kind": c.kind, "verdict": c.verdict, "note": c.note, "provisional": c.provisional,
            "window_n": c.window_n, "mean": c.mean, "win": c.win, "low5": c.low5, "low1": c.low1,
            "win_low5": c.win_low5, "base_n": c.base_n, "sessions": c.sessions, "sentence": words(c)}


# -- the inputs from the ledgers -----------------------------------------------------------------

def _d(stamp) -> Optional[date]:
    try:
        return datetime.fromisoformat(str(stamp)).astimezone(NY).date()
    except (TypeError, ValueError):
        return None


def arm_sides(events: Sequence[dict]) -> dict[str, dict[str, str]]:
    """pid -> {arm name: side} for every A/B arm a position was opened under:
    the past-cases arm from the trigger that opened it (``cases_arm``), and any
    ``arms`` the position records itself (the improvement plan's arms)."""
    armed = {e.get("tid"): e for e in events if e.get("event") == "trigger_armed"}
    out: dict[str, dict[str, str]] = {}
    for e in events:
        if e.get("event") != "position_opened" or not e.get("pid"):
            continue
        sides = {}
        trigger = armed.get(e.get("trigger_id")) or {}
        if trigger.get("cases_arm") in ("cases", "control"):
            sides["past cases"] = "shown" if trigger["cases_arm"] == "cases" else "not shown"
        for name, side in (e.get("arms") or {}).items():
            sides[str(name)] = str(side)
        out[e["pid"]] = sides
    return out


def checks(paper: Sequence, live: Sequence, events: Sequence[dict], sessions: Sequence[date],
           momentum: Optional[dict[date, float]] = None, spmo: Optional[dict[date, float]] = None) -> list[Check]:
    """``paper`` and ``live``: ``lab.attribution.Trade`` rows (opened, closed, r)."""
    out = [trade_check("AI trader", [(t.opened, t.closed, t.r) for t in paper], sessions),
           trade_check("Live account", [(t.opened, t.closed, t.r) for t in live], sessions, seed=8)]
    sides = arm_sides(events)
    arms: dict[tuple[str, str], list] = {}
    for t in paper:
        for name, side in (sides.get(t.pid) or {}).items():
            arms.setdefault((name, side), []).append((t.opened, t.closed, t.r))
    for (name, side), rows in sorted(arms.items()):
        out.append(trade_check(f"AI trader, {name} {side}", rows, sessions, seed=9))
    if momentum and spmo:
        days = sorted(d for d in momentum if d in spmo)
        excess = {}
        for a, b in zip(days, days[1:]):
            if momentum[a] and spmo[a]:
                excess[b] = (momentum[b] / momentum[a] - 1) - (spmo[b] / spmo[a] - 1)
        out.append(session_check("Momentum rules", excess))
    return out
