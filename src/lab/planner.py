"""PLAN AHEAD, STRIKE FAST - the AI trader's planner mode (human ruling
2026-12-02). Pure computations only; the fetches live in the engine and the
replay, so every rule here is tested on fixed bars.

  inputs     the computed figures the model plans from: the regime inputs
             (SPY against its 20- and 50-day averages, VIX level and change,
             SPY's gap at plan time, the prior day's breadth across this
             system's own universe) and one row per universe instrument
  validate   the engine's verdict on every watchlist item: the playbook, its
             named level, R:R at least 2, the universe and its one-a-day
             exception, the regime's direction for a trend pullback, an
             expiry still ahead, a scheduled catalyst still ahead
  evaluate   each armed trigger against one-minute bars, by the objective
             rule of its setup (below); the model is never called at
             trigger time

THE PLAYBOOK (every rule on one-minute bars that have CLOSED, none before
``earliest_trigger``, none at or after the trigger's expiry; "up" is a long
on the chart the trigger watches - a stock, an ETF or a call's underlying;
"down" is a put on its underlying):

  orb              up: a bar closes above the opening-range high with
                   relative volume at least ``orb_min_relvol``; down: below
                   the low. Level: the range high (low).
  vwap_gap         up: the session opened at least ``gap_min`` BELOW the prior
                   close, a bar has closed below VWAP, and a bar now closes
                   above it (the reclaim). down: the mirror after a gap up
                   (the reject). Level: VWAP at the trigger bar.
  trend_pullback   in the regime's direction only (up in trend_up, down in
                   trend_down, never in range). up: a bar reaches within
                   ``touch_tolerance`` of the level (sma20 or vwap) and a bar
                   from then on closes above it; down: the mirror.
  failed_breakout  down: a bar trades at least ``break_min`` above the level
                   (prior_high or or_high) and within
                   ``failed_window_minutes`` a bar closes back below it. up:
                   the mirror under prior_low or or_low.
  catalyst_positioning
                   the first bar closing at or after the plan's entry time,
                   for a catalyst dated today or later (positioning before,
                   never after). Level: the reference price when the plan
                   was written.

ANTI-CHASE: a trigger whose price is more than ``anti_chase_atr`` x ATR(14)
beyond its level in the trade's direction is SKIPPED, never entered.

The model never states a price. Its levels are names the engine computes
(the price-anchoring ruling 2026-10-10), and stop and target are distances
from the live price at order time, as for every AI-trader entry.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, time as dtime, timedelta
from decimal import Decimal, InvalidOperation
from statistics import median
from typing import Any, Iterable, Optional, Sequence
from zoneinfo import ZoneInfo

from execution.atr import atr_fraction_from_bars

NY = ZoneInfo("America/New_York")
PLAYBOOK = ("orb", "vwap_gap", "trend_pullback", "failed_breakout", "catalyst_positioning")
#: the prefix of a refusal the single-stock bar made (equal to ``lab.arms.BAR_REFUSAL``, tested)
BAR_REFUSAL = "single-stock bar: "
#: the part of the bar the model is not told (the confidence number): a refusal
#: carrying it is the rule working, never the model breaking an instruction
BAR_BLIND = BAR_REFUSAL + "confidence "
#: the prefix of a refusal the rules-first arm made (equal to ``lab.rules_first.REFUSAL``, tested)
RULES_FIRST_REFUSAL = "rules-first: "
#: the named levels each setup may use (None: the setup computes its own)
LEVELS = {
    "orb": (None,),
    "vwap_gap": (None,),
    "trend_pullback": ("sma20", "vwap"),
    "failed_breakout": ("prior_high", "or_high", "prior_low", "or_low"),
    "catalyst_positioning": (None,),
}
#: setups whose level the engine computes: the name each may carry (and is then dropped)
OWN_LEVELS = {"orb": {"up": "or_high", "down": "or_low"}, "vwap_gap": {"up": "vwap", "down": "vwap"},
              "catalyst_positioning": {}}
UP_LEVELS = {"prior_low", "or_low"}           # a failed breakdown under these is an up trigger
DOWN_LEVELS = {"prior_high", "or_high"}
TRENDS = ("trend_up", "trend_down", "range")
OR_MINUTES = (5, 15, 30)
RISKS = ("risk_on", "risk_off")
INSTRUMENTS = ("stock", "etf", "call", "put")
HORIZONS = ("intraday", "days", "weeks")
_SYMBOL = re.compile(r"^[A-Z][A-Z.]{0,5}$")
_HHMM = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")


def _d(value: Any) -> Optional[Decimal]:
    try:
        return Decimal(str(value)) if value not in (None, "") else None
    except (InvalidOperation, ValueError):
        return None


def _ts(value: Any) -> datetime:
    return datetime.fromisoformat(str(value).replace("Z", "+00:00"))


def at(day: date, hhmm: str) -> datetime:
    return datetime.combine(day, dtime.fromisoformat(hhmm), NY)


def premarket_wait(now: datetime, plan_at: datetime, opens: datetime) -> float:
    """Seconds the pre-open step waits before the pre-market plan: until the
    plan time, never past the open, none once the time has passed. The unit
    starts at 09:20:00; before this (2026-12-03/04) it tried the plan at once,
    found it not yet due, and the plan ran at the first tick after the open."""
    if now >= plan_at:
        return 0.0
    return max(0.0, (min(plan_at, opens) - now).total_seconds())


def direction_of(instrument: str) -> str:
    """The chart a trigger watches moves this way for the trade to win."""
    return "down" if instrument == "put" else "up"


# -- the computed inputs ----------------------------------------------------------------

def sma(closes: Sequence[Decimal], n: int) -> Optional[Decimal]:
    return sum(closes[-n:]) / n if len(closes) >= n else None


@dataclass
class Row:
    """One universe instrument as of the plan: daily figures to the prior close."""
    symbol: str
    close: Optional[Decimal] = None
    change_1d: Optional[Decimal] = None
    change_5d: Optional[Decimal] = None
    change_20d: Optional[Decimal] = None
    vs_sma20: Optional[Decimal] = None
    vs_sma50: Optional[Decimal] = None
    sma20: Optional[Decimal] = None
    #: the short trend (improvement plan, arm 1): computed on every row, shown only on the arm's days
    change_10d: Optional[Decimal] = None
    vs_sma5: Optional[Decimal] = None
    vs_sma10: Optional[Decimal] = None
    sma5_above_sma10: Optional[bool] = None
    atr: Optional[Decimal] = None            # fraction of price
    prior_high: Optional[Decimal] = None
    prior_low: Optional[Decimal] = None
    dollar_volume_m: Optional[Decimal] = None
    gap: Optional[Decimal] = None            # price at plan time against the prior close
    #: at a re-plan: where it stands in today's session
    intraday: dict = field(default_factory=dict)

    def line(self) -> str:
        def p(x: Optional[Decimal]) -> str:
            return "n/a" if x is None else f"{x:+.1%}"
        parts = [f"{self.symbol}: 1d {p(self.change_1d)}, 5d {p(self.change_5d)}, 20d {p(self.change_20d)}",
                 f"vs 20-day avg {p(self.vs_sma20)}, vs 50-day {p(self.vs_sma50)}",
                 "ATR n/a" if self.atr is None else f"ATR {self.atr:.1%}",
                 f"own trend {own_trend(self) or 'none'}"]
        if self.dollar_volume_m is not None:
            parts.append(f"${self.dollar_volume_m:,.0f}M a day")
        if self.gap is not None:
            parts.append(f"now {p(self.gap)} from the prior close")
        for key, label in (("from_open", "from today's open"), ("from_vwap", "vs VWAP")):
            if self.intraday.get(key) is not None:
                parts.append(f"{p(self.intraday[key])} {label}")
        if self.intraday.get("rel_volume") is not None:
            parts.append(f"relative volume {self.intraday['rel_volume']:.1f}x")
        return "; ".join(parts)


def row_from_daily(symbol: str, daily: list[dict], day: date, gap_price: Optional[Decimal] = None) -> Row:
    """The row from daily bars (oldest first), using only sessions before ``day``."""
    bars = [b for b in daily if _ts(b["t"]).astimezone(NY).date() < day]
    row = Row(symbol)
    closes = [c for c in (_d(b.get("c")) for b in bars) if c is not None]
    if not closes:
        return row
    row.close = closes[-1]

    def change(n: int) -> Optional[Decimal]:
        return closes[-1] / closes[-1 - n] - 1 if len(closes) > n and closes[-1 - n] > 0 else None
    row.change_1d, row.change_5d, row.change_20d = change(1), change(5), change(20)
    row.sma20, s50 = sma(closes, 20), sma(closes, 50)
    row.vs_sma20 = closes[-1] / row.sma20 - 1 if row.sma20 else None
    row.vs_sma50 = closes[-1] / s50 - 1 if s50 else None
    s5, s10 = sma(closes, 5), sma(closes, 10)
    row.change_10d = change(10)
    row.vs_sma5 = closes[-1] / s5 - 1 if s5 else None
    row.vs_sma10 = closes[-1] / s10 - 1 if s10 else None
    row.sma5_above_sma10 = (s5 > s10) if s5 and s10 else None
    row.atr = atr_fraction_from_bars(bars)
    row.prior_high, row.prior_low = _d(bars[-1].get("h")), _d(bars[-1].get("l"))
    volumes = [(_d(b.get("c")) or Decimal(0)) * (_d(b.get("v")) or Decimal(0)) for b in bars[-20:]]
    row.dollar_volume_m = (median(volumes) / Decimal(1_000_000)) if volumes else None
    if gap_price is not None and row.close:
        row.gap = gap_price / row.close - 1
    return row


@dataclass
class Regime:
    """The computed regime inputs; the model writes the call from them."""
    spy_close: Optional[Decimal] = None
    spy_vs_sma20: Optional[Decimal] = None
    spy_vs_sma50: Optional[Decimal] = None
    spy_change_5d: Optional[Decimal] = None
    spy_gap: Optional[Decimal] = None
    vix: Optional[Decimal] = None
    vix_change: Optional[Decimal] = None
    vix_date: Optional[date] = None
    breadth_up: Optional[Decimal] = None        # share of the universe that closed up on the prior day
    breadth_above_sma20: Optional[Decimal] = None
    breadth_n: int = 0
    #: SPY's short trend (improvement plan, arm 1, human ruling 2026-12-21):
    #: recorded on every pass, rendered only on the arm's days (``fast``)
    spy_vs_sma5: Optional[Decimal] = None
    spy_vs_sma10: Optional[Decimal] = None
    spy_change_10d: Optional[Decimal] = None
    spy_sma5_above_sma10: Optional[bool] = None

    def short_trend_line(self) -> str:
        def p(x: Optional[Decimal]) -> str:
            return "n/a" if x is None else f"{x:+.1%}"
        cross = ("n/a" if self.spy_sma5_above_sma10 is None else
                 "its 5-day average is ABOVE its 10-day average" if self.spy_sma5_above_sma10 else
                 "its 5-day average is BELOW its 10-day average")
        line = (f"SPY short trend, to the prior close: {p(self.spy_vs_sma5)} against its 5-day average, "
                f"{p(self.spy_vs_sma10)} against its 10-day; 10-day {p(self.spy_change_10d)}; {cross}")
        if self.spy_gap is not None and self.spy_vs_sma5 is not None and self.spy_vs_sma10 is not None:
            # the same averages against the price NOW, so a turn inside today's session shows at a re-plan
            # (golden 2026-12-21: read to the prior close only, the line held the call down through a turn day)
            now5 = (1 + self.spy_vs_sma5) * (1 + self.spy_gap) - 1
            now10 = (1 + self.spy_vs_sma10) * (1 + self.spy_gap) - 1
            line += f". At the price now: {p(now5)} against the 5-day average, {p(now10)} against the 10-day"
        return line

    def lines(self, fast: bool = False) -> list[str]:
        out = self._lines()
        if fast:
            out.insert(1, self.short_trend_line())
        return out

    def _lines(self) -> list[str]:
        def p(x: Optional[Decimal]) -> str:
            return "n/a" if x is None else f"{x:+.1%}"
        out = [f"SPY: prior close {self.spy_close if self.spy_close is not None else 'n/a'}; "
               f"{p(self.spy_vs_sma20)} against its 20-day average, {p(self.spy_vs_sma50)} against its 50-day; "
               f"5-day {p(self.spy_change_5d)}",
               f"SPY now: {p(self.spy_gap)} from the prior close" if self.spy_gap is not None else
               "SPY now: no price yet (no gap measured)",
               (f"VIX: {self.vix:.2f} at the {self.vix_date} close, {self.vix_change:+.2f} on the day"
                if self.vix is not None and self.vix_change is not None else "VIX: n/a")]
        if self.breadth_n:
            out.append(f"Breadth on the prior day across this system's universe ({self.breadth_n} instruments): "
                       f"{self.breadth_up:.0%} closed up, {self.breadth_above_sma20:.0%} above their 20-day average")
        else:
            out.append("Breadth: n/a")
        return out


def regime_inputs(spy: Row, vix_rows: Sequence[tuple[date, Decimal]], day: date, rows: Iterable[Row]) -> Regime:
    """``vix_rows``: (date, close) oldest first; only closes before ``day`` count."""
    reg = Regime(spy_close=spy.close, spy_vs_sma20=spy.vs_sma20, spy_vs_sma50=spy.vs_sma50,
                 spy_change_5d=spy.change_5d, spy_gap=spy.gap, spy_vs_sma5=spy.vs_sma5,
                 spy_vs_sma10=spy.vs_sma10, spy_change_10d=spy.change_10d,
                 spy_sma5_above_sma10=spy.sma5_above_sma10)
    past = [(d, c) for d, c in vix_rows if d < day]
    if len(past) >= 2:
        reg.vix_date, reg.vix = past[-1]
        reg.vix_change = past[-1][1] - past[-2][1]
    rows = [r for r in rows if r.change_1d is not None and r.vs_sma20 is not None]
    if rows:
        reg.breadth_n = len(rows)
        reg.breadth_up = Decimal(sum(1 for r in rows if r.change_1d > 0)) / len(rows)
        reg.breadth_above_sma20 = Decimal(sum(1 for r in rows if r.vs_sma20 > 0)) / len(rows)
    return reg


def liquid_stocks(assets: Iterable[dict], daily: dict[str, list[dict]], day: date, count: int,
                  sessions: int) -> list[tuple[str, Decimal]]:
    """The ``count`` most liquid US stocks by MEDIAN daily dollar volume over
    the last ``sessions`` sessions before ``day``. ``assets``: active,
    tradable, exchange-listed equities that are not funds (the caller filters
    by the broker's record). Ties break by symbol."""
    out = []
    for asset in assets:
        symbol = asset["symbol"]
        bars = [b for b in daily.get(symbol, []) if _ts(b["t"]).astimezone(NY).date() < day][-sessions:]
        if len(bars) < max(5, sessions // 2):
            continue
        values = [(_d(b.get("c")) or Decimal(0)) * (_d(b.get("v")) or Decimal(0)) for b in bars]
        out.append((symbol, median(values)))
    return sorted(out, key=lambda kv: (-kv[1], kv[0]))[:count]


# -- the plan ---------------------------------------------------------------------------

@dataclass
class Trigger:
    tid: str
    symbol: str
    instrument: str
    direction: str
    setup: str
    level: Optional[str]
    stop_pct: Decimal
    target_pct: Decimal
    horizon: str
    expires: str                # HH:MM ET, today
    confidence: int
    theme: str
    reasoning: str
    invalidation: str
    catalyst: str = ""
    catalyst_date: Optional[date] = None
    entry_time: Optional[str] = None
    outside_universe: str = ""
    #: the price the plan was written against (the catalyst setup's level)
    reference: Optional[Decimal] = None
    armed_at: str = ""
    plan: str = ""              # the plan label: premarket / 12:00 / 14:30
    #: against the market regime, armed only with its stated reason (ruling 2026-12-02, later)
    contrarian: bool = False
    contrarian_reason: str = ""
    #: where the trigger came from (human ruling 2026-12-04, item 5): evening_scenario /
    #: morning_change / intraday_replan / premarket (the 09:21 plan, the fallback)
    origin: str = ""
    #: an orb's own opening range (5, 15 or 30 minutes): it may fire from the open
    #: plus this, before 09:45 (same ruling, item 3); None = the configured range
    or_minutes: Optional[int] = None
    #: a call whose one contract did not fit the premium budget at arming, armed as the
    #: stock (human ruling 2026-12-07, item 2): "stock_for_call"; "" otherwise
    expressed_as: str = ""

    def as_dict(self) -> dict:
        out = {k: (str(v) if isinstance(v, (Decimal, date)) else v) for k, v in self.__dict__.items()}
        return out

    @classmethod
    def from_dict(cls, row: dict) -> "Trigger":
        data = dict(row)
        for key in ("stop_pct", "target_pct", "reference"):
            data[key] = _d(data.get(key))
        data["catalyst_date"] = date.fromisoformat(data["catalyst_date"]) if data.get("catalyst_date") else None
        return cls(**{k: data.get(k) for k in cls.__dataclass_fields__})


@dataclass
class Verdict:
    ok: bool
    reason: str = ""
    trigger: Optional[Trigger] = None


def relisted(item: dict, armed: Iterable[Trigger]) -> Optional[Trigger]:
    """A re-plan that lists an ARMED trigger again (same symbol, direction and
    setup) is keeping it, not proposing a new one: the engine leaves it as it
    is and records that, and it counts against no limit (golden 2026-12-02)."""
    symbol = str(item.get("symbol", "")).upper().strip()
    direction = direction_of(str(item.get("instrument")))
    return next((t for t in armed if t.symbol == symbol and t.direction == direction
                 and t.setup == item.get("setup")), None)


def replaces(item: dict, armed: Iterable[Trigger]) -> Optional[Trigger]:
    """At a re-plan, a new trigger with a different setup on the symbol and
    direction of an armed one replaces it (the old one is cancelled only if
    the new one passes validation)."""
    symbol = str(item.get("symbol", "")).upper().strip()
    direction = direction_of(str(item.get("instrument")))
    return next((t for t in armed if t.symbol == symbol and t.direction == direction
                 and t.setup != item.get("setup")), None)


def own_trend(row: Optional[Row]) -> Optional[str]:
    """An instrument's OWN trend (human ruling 2026-12-02, later, item 2):
    "up" above both its 20- and 50-day averages, "down" below both, None
    otherwise or without both averages (then no trend pullback)."""
    if row is None or row.vs_sma20 is None or row.vs_sma50 is None:
        return None
    if row.vs_sma20 > 0 and row.vs_sma50 > 0:
        return "up"
    if row.vs_sma20 < 0 and row.vs_sma50 < 0:
        return "down"
    return None


@dataclass
class Market:
    """What the regime rules read (human ruling 2026-12-02, later, item 2):
    the model's market call, each instrument's own trend, the defensive
    instruments (their own trend only) and which funds are inverse (a long in
    one is a bearish position)."""
    trend: Optional[str] = None
    risk: Optional[str] = None
    trends: dict = field(default_factory=dict)
    defensive: frozenset = frozenset()
    inverse: Any = None          # callable(symbol) -> bool
    #: THE SINGLE-STOCK BAR (improvement plan, arm 3, human ruling 2026-12-21):
    #: on the arm's days, the confidence a single company needs; None: no bar
    stock_bar: Optional[int] = None
    #: the configured funds (never single names)
    funds: frozenset = frozenset()
    #: callable(symbol) -> bool from the broker's asset name, where the caller has one
    fund: Any = None
    #: names known to be companies whatever a trigger labels them: the liquid-stock list, built from
    #: the broker's non-fund equities (golden 2026-12-21: PANW came back labelled "etf")
    companies: frozenset = frozenset()
    #: THE RULES-FIRST ARM (improvement plan, arm 7): on the arm's days, the
    #: (symbol, setup, direction) keys a trigger may carry; None: no list
    candidates: Optional[frozenset] = None

    def is_inverse(self, symbol: str) -> bool:
        return bool(self.inverse(symbol)) if self.inverse is not None else False

    def single_name(self, instrument: str, symbol: str) -> bool:
        """A single company: a stock, or an option on one. A fund is a
        configured fund or a defensive instrument, else what the broker's
        asset name says (an unknown name reads as a company: the reading that
        asks more); with no broker lookup, a name on the liquid-stock list is a
        company and any other goes by the instrument's own label."""
        if symbol in self.funds or symbol in self.defensive:
            return False
        if symbol in self.companies:
            return True
        if self.fund is not None:
            return not bool(self.fund(symbol))
        return instrument != "etf"


def stock_bar(cfg: Any, sides: Optional[dict]) -> Optional[int]:
    """The single-stock bar on the arm's days (``cfg``: PlannerConfig;
    ``sides``: ``lab.arms.drawn``); None on every other day."""
    if (sides or {}).get("single_stock_bar") != "on":
        return None
    return int(cfg.arms.single_stock_bar.min_confidence)


def exposure(item_instrument: str, symbol: str, market: Market) -> str:
    """'short' for a put or a long in an inverse fund; else 'long'."""
    if item_instrument == "put" or (item_instrument in ("stock", "etf") and market.is_inverse(symbol)):
        return "short"
    return "long"


def against_regime(side: str, market: Market) -> Optional[str]:
    """Why a position is against the market regime, if it is: a long under
    trend_down OR risk_off (either: the reading that asks more), a short
    under trend_up."""
    if side == "long" and (market.trend == "trend_down" or market.risk == "risk_off"):
        return f"a long against the {market.trend}/{market.risk} regime"
    if side == "short" and market.trend == "trend_up":
        return f"a bearish position against the {market.trend} regime"
    return None


def validate(item: dict, *, tid: str, now: datetime, market: Market, universe: set[str], cfg: Any,
             ai: Any, outside_used: int, armed: Iterable[Trigger], plan: str,
             reference: Optional[Decimal] = None) -> Verdict:
    """The engine's verdict on one watchlist item. ``cfg``: PlannerConfig;
    ``ai``: AiTraderConfig (stop bounds, confidence floor, cutoffs)."""
    def no(reason: str) -> Verdict:
        return Verdict(False, reason)

    symbol = str(item.get("symbol", "")).upper().strip()
    if not _SYMBOL.match(symbol):
        return no(f"malformed symbol {symbol!r}")
    instrument = item.get("instrument")
    if instrument not in INSTRUMENTS:
        return no(f"unknown instrument {instrument!r}")
    direction = item.get("direction")
    if direction != direction_of(instrument):
        return no(f"direction {direction!r} does not fit a {instrument} (a put is down; stock, etf and call are up)")
    setup = item.get("setup")
    if setup not in PLAYBOOK:
        return no(f"setup {setup!r} is not in the playbook")
    if market.candidates is not None and (symbol, setup, direction) not in market.candidates:
        # arm 7 of the improvement plan (human ruling 2026-12-21): it can only refuse more
        return no(f"{RULES_FIRST_REFUSAL}{symbol} {setup} {direction} is not on today's candidate list")
    level = item.get("level") or None
    own = OWN_LEVELS.get(setup)
    if own is not None and level is not None:
        # a setup that computes its own level: naming that level is the same rule;
        # naming another is a contradiction and refused (golden 2026-12-02)
        if level != own.get(direction):
            return no(f"{setup} {direction} uses its own level ({own.get(direction) or 'none'}), not {level!r}")
        level = None
    if level not in LEVELS[setup]:
        return no(f"level {level!r} is not one of {setup}'s ({', '.join(str(x) for x in LEVELS[setup] if x) or 'none'})")
    if setup == "failed_breakout" and ((direction == "down") != (level in DOWN_LEVELS)):
        return no(f"a failed breakout {direction} must use a level {'above' if direction == 'down' else 'below'} "
                  f"the market ({', '.join(sorted(DOWN_LEVELS if direction == 'down' else UP_LEVELS))})")
    if setup == "trend_pullback":
        # the instrument's OWN trend (ruling 2026-12-02, later, item 2): price against its 20/50-day averages
        own = market.trends.get(symbol)
        if own is None:
            return no(f"a trend pullback needs {symbol}'s own trend: it is neither above nor below both its 20- "
                      f"and 50-day averages (or they are unknown)")
        if direction != own:
            return no(f"a trend pullback {direction} against {symbol}'s own trend ({own})")
    # the market regime governs equity-beta instruments; defensive ones follow their own trend only
    contrarian = bool(item.get("contrarian"))
    contrarian_reason = str(item.get("contrarian_reason") or "").strip()
    against = None if symbol in market.defensive else against_regime(exposure(instrument, symbol, market), market)
    if against is not None:
        if not contrarian:
            return no(f"{against}: allowed only tagged contrarian with a stated reason")
        if not contrarian_reason:
            return no(f"{against}: tagged contrarian but no reason stated")
    else:
        contrarian, contrarian_reason = False, ""
    horizon = item.get("horizon")
    if horizon not in HORIZONS:
        return no(f"unknown horizon {horizon!r}")
    stop, target = _d(item.get("stop_pct")), _d(item.get("target_pct"))
    if stop is None or target is None or stop <= 0:
        return no("stop_pct and target_pct must be positive numbers")
    if not ai.min_stop_fraction <= stop / 100 <= ai.max_stop_fraction:
        return no(f"stop {stop}% outside [{ai.min_stop_fraction:.0%}, {ai.max_stop_fraction:.0%}]")
    if target < cfg.min_reward_risk * stop:
        return no(f"reward:risk {target / stop:.2f} below {cfg.min_reward_risk}")
    if instrument == "put" and target >= 100:
        return no("a put target 100% or more below entry is not a price")
    try:
        confidence = int(item.get("confidence"))
    except (TypeError, ValueError):
        return no("confidence is not a number")
    if confidence < ai.min_confidence:
        return no(f"confidence {confidence} below {ai.min_confidence}")
    if market.stock_bar is not None and market.single_name(instrument, symbol):
        # arm 3 of the improvement plan (human ruling 2026-12-21): it can only refuse more. The prompt
        # states the catalyst rule; the confidence bar is applied here and never told to the model
        if not str(item.get("catalyst") or "").strip():
            return no(f"{BAR_REFUSAL}no catalyst stated for a single company")
        if confidence < market.stock_bar:
            return no(f"{BAR_BLIND}{confidence} below {market.stock_bar} for a single company")
    expires = str(item.get("expires") or "")
    if not _HHMM.match(expires):
        return no(f"expiry {expires!r} is not HH:MM")
    local = now.astimezone(NY)
    cutoff = ai.no_intraday_entries_after if horizon == "intraday" else ai.no_entries_after
    if expires > cutoff:
        expires = cutoff        # never past the day's entry cutoff (the less-risk reading)
    if at(local.date(), expires) <= now:
        return no(f"expiry {expires} ET has passed")
    entry_time = None
    catalyst_date = None
    if setup == "catalyst_positioning":
        entry_time = str(item.get("entry_time") or "")
        if not _HHMM.match(entry_time):
            return no("a catalyst position needs entry_time HH:MM ET")
        if entry_time < cfg.earliest_trigger or entry_time >= expires:
            return no(f"entry_time {entry_time} must be from {cfg.earliest_trigger} and before the expiry {expires}")
        if not str(item.get("catalyst") or "").strip():
            return no("a catalyst position needs its catalyst named")
        try:
            catalyst_date = date.fromisoformat(str(item.get("catalyst_date")))
        except ValueError:
            return no("a catalyst position needs catalyst_date YYYY-MM-DD")
        if catalyst_date < local.date():
            return no(f"the catalyst ({catalyst_date}) has passed: positioning is before, never after")
    or_minutes = item.get("or_minutes")
    if or_minutes not in (None, ""):
        try:
            or_minutes = int(or_minutes)
        except (TypeError, ValueError):
            return no(f"or_minutes {or_minutes!r} is not a number")
        if setup != "orb" or or_minutes not in OR_MINUTES:
            return no(f"or_minutes is only for orb, and only {', '.join(map(str, OR_MINUTES))}")
    else:
        or_minutes = None
    if any(t.symbol == symbol and t.direction == direction for t in armed):
        return no(f"{symbol} {direction} already has an armed trigger")
    outside = str(item.get("outside_universe") or "").strip()
    if symbol not in universe:
        if not outside:
            return no(f"{symbol} is outside the universe and carries no justification")
        if outside_used >= cfg.outside_universe_per_day:
            return no(f"{symbol} is outside the universe: today's {cfg.outside_universe_per_day} exception is used")
    else:
        outside = ""
    return Verdict(True, trigger=Trigger(
        tid=tid, symbol=symbol, instrument=instrument, direction=direction, setup=setup, level=level,
        stop_pct=stop, target_pct=target, horizon=horizon, expires=expires, confidence=confidence,
        theme=str(item.get("theme") or "other"), reasoning=str(item.get("reasoning") or "")[:300],
        invalidation=str(item.get("invalidation") or "")[:300], catalyst=str(item.get("catalyst") or "")[:300],
        catalyst_date=catalyst_date, entry_time=entry_time, outside_universe=outside[:300], reference=reference,
        armed_at=now.isoformat(), plan=plan, contrarian=contrarian, contrarian_reason=contrarian_reason[:300],
        origin=str(item.get("origin") or ""), or_minutes=or_minutes))


# -- the triggers -----------------------------------------------------------------------

@dataclass
class Fire:
    at: datetime                 # the trigger bar's close time
    price: Decimal               # its close
    level: Decimal               # the level the rule used
    skipped: str = ""            # anti-chase (or no ATR): fired but not entered
    detail: dict = field(default_factory=dict)


@dataclass
class Session:
    """What the trigger rules read: today's closed one-minute bars (oldest
    first), the prior session's daily figures, the session open, and a
    relative-volume function of time."""
    bars: list[dict]
    open: datetime
    prior_close: Optional[Decimal]
    prior_high: Optional[Decimal]
    prior_low: Optional[Decimal]
    sma20: Optional[Decimal]
    atr: Optional[Decimal]                     # fraction of the prior close
    or_minutes: int = 15
    rel_volume: Any = None                     # callable(as_of) -> Optional[Decimal]


def _closed(bar: dict) -> datetime:
    return _ts(bar["t"]) + timedelta(minutes=1)


def evaluate(trigger: Trigger, s: Session, cfg: Any, *, since: datetime, until: datetime) -> Optional[Fire]:
    """The first bar closing in [since, until) on which the trigger's rule
    holds - or None. Pure: the same bars always give the same answer."""
    day = s.open.astimezone(NY).date()
    or_end = s.open + timedelta(minutes=trigger.or_minutes or s.or_minutes)
    # an orb with its own opening range fires from the end of that range (ruling 2026-12-04, item 3)
    floor = or_end if trigger.setup == "orb" and trigger.or_minutes else at(day, cfg.earliest_trigger)
    earliest = max(floor, since)
    end = min(at(day, trigger.expires), until)
    up = trigger.direction == "up"
    bars = s.bars
    first = [b for b in bars if _ts(b["t"]) < or_end]
    or_high = max((_d(b["h"]) for b in first), default=None) if first else None
    or_low = min((_d(b["l"]) for b in first), default=None) if first else None
    volume = weighted = Decimal(0)
    below = above = False                        # a close on each side of VWAP so far
    touched = False
    broke_at: Optional[datetime] = None
    session_open_price = _d(bars[0]["o"]) if bars else None
    for bar in bars:
        close, high, low = _d(bar["c"]), _d(bar["h"]), _d(bar["l"])
        v = _d(bar.get("v")) or Decimal(0)
        volume += v
        weighted += (_d(bar.get("vw")) or close) * v
        vwap = weighted / volume if volume > 0 else close
        done = _closed(bar)
        live = earliest <= done < end and done >= or_end
        fired: Optional[tuple[Decimal, dict]] = None
        if trigger.setup == "orb" and live and or_high is not None:
            level = or_high if up else or_low
            if (close > level) if up else (close < level):
                relvol = s.rel_volume(done) if s.rel_volume else None
                if relvol is not None and relvol >= cfg.orb_min_relvol:
                    fired = (level, {"rel_volume": str(round(relvol, 2))})
        elif trigger.setup == "vwap_gap" and s.prior_close and session_open_price:
            gap = session_open_price / s.prior_close - 1
            gapped = gap <= -cfg.gap_min if up else gap >= cfg.gap_min
            if gapped and live and ((up and below and close > vwap) or (not up and above and close < vwap)):
                fired = (vwap, {"gap": str(round(gap, 4))})
        elif trigger.setup == "trend_pullback":
            level = s.sma20 if trigger.level == "sma20" else vwap
            if level is not None and done >= earliest:
                if (low <= level * (1 + cfg.touch_tolerance)) if up else (high >= level * (1 - cfg.touch_tolerance)):
                    touched = True
                if live and touched and ((close > level) if up else (close < level)):
                    fired = (level, {"level_name": trigger.level})
        elif trigger.setup == "failed_breakout":
            name = trigger.level
            level = {"prior_high": s.prior_high, "prior_low": s.prior_low, "or_high": or_high,
                     "or_low": or_low}.get(name or "")
            if level is not None and done >= earliest and (done >= or_end or name in ("prior_high", "prior_low")):
                broke = (low <= level * (1 - cfg.break_min)) if up else (high >= level * (1 + cfg.break_min))
                if broke and broke_at is None:
                    broke_at = done
                if broke_at is not None and done - broke_at > timedelta(minutes=cfg.failed_window_minutes):
                    broke_at = done if broke else None      # the break went stale: only a fresh one counts
                if live and broke_at is not None and ((close > level) if up else (close < level)):
                    fired = (level, {"level_name": name, "broke_at": broke_at.isoformat()})
        elif trigger.setup == "catalyst_positioning" and live and trigger.entry_time:
            if done >= at(day, trigger.entry_time):
                ref = trigger.reference if trigger.reference is not None else s.prior_close
                if ref is not None:
                    fired = (ref, {"entry_time": trigger.entry_time})
        if close < vwap:
            below = True
        elif close > vwap:
            above = True
        if fired is not None:
            level, detail = fired
            fire = Fire(done, close, level, detail=detail)
            if s.atr is None or not s.prior_close:
                fire.skipped = "no ATR(14): the anti-chase measure cannot be taken (refused rather than guessed)"
            else:
                beyond = (close - level) if up else (level - close)
                atr_dollars = s.atr * s.prior_close
                fire.detail["beyond_atr"] = str(round(beyond / atr_dollars, 2)) if atr_dollars > 0 else None
                if beyond > cfg.anti_chase_atr * atr_dollars:
                    fire.skipped = (f"anti-chase: {beyond / atr_dollars:.2f} ATR beyond the plan's level "
                                    f"(over {cfg.anti_chase_atr})")
            return fire
    return None
