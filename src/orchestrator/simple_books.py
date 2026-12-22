"""Diversified simple sleeves, as SOFTWARE SHADOWS (human request 2026-12-21,
item 9 of the AI trader improvement plan). Pure rules over daily closes; no
order, no gate, no prompt, no LLM. Pre-registered 2026-12-21 (SESSION_NOTES)
and FROZEN: a changed rule is a new book with a new name, never an edit here.

Every decision is made before the open of its day from closes through the
PRIOR session, and takes effect at that day's close (``momentum_report.
book_path``), charged 10 bp a side of turnover. What a rule does not hold sits
in the cash fund ``CASH`` (BIL).

  sector_trend     Monthly, at the first session of each month. Among the 11
                   sector funds whose close is above BOTH its 50- and 200-day
                   averages, the 3 with the highest 126-session (six-month)
                   return, a third each. An unfilled third holds cash.
  defensive_trend  Monthly, likewise. TLT, GLD and IEF hold a third each while
                   their own close is above both their 50- and 200-day
                   averages; a third whose fund is not holds cash.
  index_trend      Every session. SPY and QQQ hold half each while their own
                   10-day average is above their 20-day average; a half whose
                   fund is not holds cash. It trades only when a signal changes.

Readings of mine, flagged for the human: the six-month ranking in
sector_trend (the request says "top 3" without a measure); "50/200-day trend"
as the close above both averages; the 10/20-day rule as the 10-day average
above the 20-day; BIL as the cash holding; monthly for the defensive book.
"""
from __future__ import annotations

from typing import Optional, Sequence

SECTORS = ("XLB", "XLC", "XLE", "XLF", "XLI", "XLK", "XLP", "XLRE", "XLU", "XLV", "XLY")
DEFENSIVE = ("TLT", "GLD", "IEF")
INDEX = ("SPY", "QQQ")
CASH = "BIL"
BOOKS = ("sector_trend", "defensive_trend", "index_trend")
MONTHLY = ("sector_trend", "defensive_trend")
SYMBOLS = tuple(sorted(set(SECTORS + DEFENSIVE + INDEX + (CASH, "SPY", "QQQ"))))
TOP = 3
RANK_SESSIONS = 126
#: closes needed before a day for the slowest rule (the 200-day average)
NEEDED = 200


def before(closes: dict[str, float], day: str) -> list[float]:
    """The closes of sessions strictly before ``day``, oldest first."""
    return [closes[d] for d in sorted(closes) if d < day]


def sma(values: Sequence[float], n: int) -> Optional[float]:
    return sum(values[-n:]) / n if len(values) >= n else None


def above_both(values: Sequence[float]) -> Optional[bool]:
    """The last close above both its 50- and 200-day averages; None without 200 closes."""
    a, b = sma(values, 50), sma(values, 200)
    if a is None or b is None:
        return None
    return values[-1] > a and values[-1] > b


def _with_cash(weights: dict[str, float]) -> dict[str, float]:
    rest = 1.0 - sum(weights.values())
    if rest > 1e-9:
        weights = dict(weights)
        weights[CASH] = weights.get(CASH, 0.0) + rest
    return {s: round(w, 6) for s, w in weights.items()}


def sector_trend(prices: dict[str, dict[str, float]], day: str) -> dict[str, float]:
    ranked = []
    for symbol in SECTORS:
        values = before(prices.get(symbol, {}), day)
        if above_both(values) and len(values) > RANK_SESSIONS:
            ranked.append((values[-1] / values[-1 - RANK_SESSIONS] - 1, symbol))
    picks = [s for _, s in sorted(ranked, key=lambda x: (-x[0], x[1]))[:TOP]]
    return _with_cash({s: 1.0 / TOP for s in picks})


def defensive_trend(prices: dict[str, dict[str, float]], day: str) -> dict[str, float]:
    held = [s for s in DEFENSIVE if above_both(before(prices.get(s, {}), day))]
    return _with_cash({s: 1.0 / len(DEFENSIVE) for s in held})


def index_trend(prices: dict[str, dict[str, float]], day: str) -> dict[str, float]:
    held = []
    for symbol in INDEX:
        values = before(prices.get(symbol, {}), day)
        fast, slow = sma(values, 10), sma(values, 20)
        if fast is not None and slow is not None and fast > slow:
            held.append(symbol)
    return _with_cash({s: 1.0 / len(INDEX) for s in held})


RULES = {"sector_trend": sector_trend, "defensive_trend": defensive_trend, "index_trend": index_trend}


def missing(prices: dict[str, dict[str, float]], day: str) -> list[str]:
    """Symbols without the closes the rules need before ``day``: a decision
    made without them would be a guess (Constraint #6), so none is made."""
    return [s for s in SYMBOLS if len(before(prices.get(s, {}), day)) < NEEDED]
