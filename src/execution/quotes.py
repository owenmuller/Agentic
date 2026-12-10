"""What a quote is worth, and what a stop may trigger on (human rulings
2026-11-04). One reader for every engine that marks or stops an equity
position: the momentum sleeve, the exit engine (judged and aggressive), the
mechanical arm and, since the AI trader review (human ruling 2026-11-12,
item 1), the lab's AI trader. It lives in ``execution`` so the lab, which may
not import the orchestrator, reads prices by the same rule.

  value     the MID of one quote (bid and ask together). A quote wider than
            ``max_spread`` of its mid is no price: no valuation, the last
            mark stands, and a yellow card says so (once a symbol a day).
            Origin: marks at the IEX ask (EPD 36.85 x 42.28, THC 265.06 x
            299.01) valued two holdings ~12% high and triggered trims that
            were not due.
            A reader given a ``WideQuotes`` tally (the main book's engines,
            human ruling 2026-12-09, night) logs each wide symbol once a day
            and sends no card of its own: the session sends ONE summary card
            at the close (``WideQuotes.report_day``). Measured 2026-11-05 to
            12-09: 34-84 wide readings a session day, ~94% before 10:00 ET
            on the free IEX feed, none ever leaving a stop without a trigger.
  trigger   what a stop compares: the BID of a tight quote; on a wide quote,
            or one with no bid, the LAST TRADE; never the ask (a stale high
            ask delays a stop). Neither available: no trigger this tick.

A source without ``sides`` (the test doubles) values and triggers at its
single price, as before.
"""
from __future__ import annotations

import logging
import threading
from dataclasses import dataclass
from datetime import datetime, time, timezone
from decimal import Decimal
from typing import Callable, Optional
from zoneinfo import ZoneInfo

import datahealth

#: The ruling's threshold (2026-11-04): wider than this, a quote is no price.
MAX_SPREAD = Decimal("0.02")
NY = ZoneInfo("America/New_York")

logger = logging.getLogger("execution.quotes")


@dataclass(frozen=True)
class Reading:
    """Everything one read saw: the quote's sides (None when there was no
    usable quote), the value and the trigger by the rule above, the last
    trade when it was consulted, and whether the quote was too wide."""

    bid: Optional[Decimal]
    ask: Optional[Decimal]
    value: Optional[Decimal]
    trigger: Optional[Decimal]
    last: Optional[Decimal] = None
    wide: bool = False


@dataclass
class _Wide:
    engines: set[str]
    readings: int
    widest: Decimal
    first: datetime
    last: datetime


class WideQuotes:
    """One process's wide quotes, by ET day, summarized in ONE card a day
    (human ruling 2026-12-09, night: routine wide quotes the rules already
    handle are not "need you", and the per-symbol cards were noise). Every
    wide reading is counted; the summary says how many holdings, which
    engines, how many only before 10:00 ET, the widest, and the names still
    wide later in the day. ``report_day`` sends it once a day."""

    #: Before this ET time the free IEX book is routinely thin after the open.
    OPENING_UNTIL = (10, 0)
    WIDEST_SHOWN = 3
    LATE_SHOWN = 5

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._days: dict[str, dict[str, _Wide]] = {}
        self._limit: dict[str, Decimal] = {}
        self._reported: set[str] = set()

    def record(self, day: str, symbol: str, engine: str, spread: Decimal, at: datetime,
               limit: Decimal = MAX_SPREAD) -> None:
        with self._lock:
            book = self._days.setdefault(day, {})
            self._limit[day] = min(self._limit.get(day, limit), limit)
            wide = book.get(symbol)
            if wide is None:
                book[symbol] = _Wide({engine} if engine else set(), 1, spread, at, at)
                return
            if engine:
                wide.engines.add(engine)
            wide.readings += 1
            wide.widest = max(wide.widest, spread)
            wide.first, wide.last = min(wide.first, at), max(wide.last, at)

    def summary(self, day: str) -> Optional[str]:
        """The day's one line, or None when nothing was wide."""
        with self._lock:
            book = {s: _Wide(set(w.engines), w.readings, w.widest, w.first, w.last)
                    for s, w in self._days.get(day, {}).items()}
            limit = self._limit.get(day, MAX_SPREAD)
        if not book:
            return None
        cutoff = time(*self.OPENING_UNTIL)
        engines: dict[str, int] = {}
        for wide in book.values():
            for engine in wide.engines:
                engines[engine] = engines.get(engine, 0) + 1
        late = sorted((s for s, w in book.items() if w.last.astimezone(NY).time() >= cutoff),
                      key=lambda s: book[s].last, reverse=True)
        widest = sorted(book, key=lambda s: book[s].widest, reverse=True)[:self.WIDEST_SHOWN]
        n = len(book)
        parts = [
            f"{n} holding{'s' if n != 1 else ''} quoted wider than {limit:.0%} today"
            + (f" ({', '.join(f'{e} {c}' for e, c in sorted(engines.items()))})" if engines else "")
            + f"; {n - len(late)} of them only before {cutoff:%H:%M} ET, the thin book after the open.",
            "Widest: " + ", ".join(f"{s} {book[s].widest:.1%}" for s in widest) + ".",
        ]
        if late:
            shown = late[:self.LATE_SHOWN]
            parts.append("Still wide later: " + ", ".join(
                f"{s} (last {book[s].last.astimezone(NY):%H:%M})" for s in shown)
                + (f" and {len(late) - len(shown)} more" if len(late) > len(shown) else "") + ".")
        parts.append("Handled by the rules (2026-11-04): valuations skipped and the last mark stood; "
                     "stops compared the last trade, never the ask.")
        return " ".join(parts)

    def report_day(self, day: str, report: Callable[..., None] = datahealth.report) -> bool:
        """Send the day's summary once (idempotent); False when there is
        nothing to say or it was already sent."""
        with self._lock:
            if day in self._reported:
                return False
            self._reported.add(day)
        text = self.summary(day)
        if text is None:
            return False
        report("Quote quality", text)
        return True

    def days(self) -> list[str]:
        with self._lock:
            return sorted(self._days)

    def reset(self) -> None:
        with self._lock:
            self._days.clear()
            self._limit.clear()
            self._reported.clear()


class QuoteReader:
    def __init__(
        self,
        prices: Callable[[str], Optional[Decimal]],
        *,
        sides: Optional[Callable[[str], Optional[tuple[Decimal, Decimal]]]] = None,
        last_trade: Optional[Callable[[str], Optional[Decimal]]] = None,
        max_spread: Decimal = MAX_SPREAD,
        engine: str = "",
        clock: Optional[Callable[[], datetime]] = None,
        report: Callable[..., None] = datahealth.report,
        daily: Optional[WideQuotes] = None,
    ) -> None:
        self._prices = prices
        self._sides = sides
        self._last_trade = last_trade
        self._max_spread = max_spread
        self._engine = engine
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._report = report
        #: given, wide quotes go to this day tally (one summary card a day)
        #: instead of a card per symbol
        self._daily = daily
        self._carded: set[tuple[str, str]] = set()

    def quote(self, symbol: str) -> Reading:
        """One read: the sides of one quote, and the value and trigger by the rule."""
        if self._sides is None:
            price = self._call(self._prices, symbol)
            return Reading(None, None, price, price)
        sides = self._call(self._sides, symbol)
        if sides is None:
            last = self._call(self._last_trade, symbol)
            return Reading(None, None, None, last, last)
        bid, ask = sides
        mid = (bid + ask) / 2
        if mid > 0 and (ask - bid) / mid <= self._max_spread:
            return Reading(bid, ask, mid, bid)
        self._card_wide(symbol, bid, ask, mid)
        last = self._call(self._last_trade, symbol)
        return Reading(bid, ask, None, last, last, wide=True)

    def read(self, symbol: str) -> tuple[Optional[Decimal], Optional[Decimal]]:
        """(value, trigger) from one quote; either may be None."""
        reading = self.quote(symbol)
        return reading.value, reading.trigger

    def value(self, symbol: str) -> Optional[Decimal]:
        return self.read(symbol)[0]

    def _call(self, source, symbol: str):
        if source is None:
            return None
        try:
            return source(symbol)
        except Exception:  # noqa: BLE001 - a price bug must not kill the loop
            logger.exception("%s quote failed for %s", self._engine or "quote", symbol)
            return None

    def _card_wide(self, symbol: str, bid: Decimal, ask: Decimal, mid: Decimal) -> None:
        now = self._clock()
        day = now.astimezone(NY).date().isoformat()
        spread = (ask - bid) / mid if mid > 0 else None
        if self._daily is not None and spread is not None:
            self._daily.record(day, symbol, self._engine, spread, now, self._max_spread)
        if (symbol, day) in self._carded:
            return
        self._carded.add((symbol, day))
        text = (f"{symbol} quoted {bid} x {ask}"
                + (f" ({spread:.1%} wide)" if spread is not None else "")
                + f", wider than {self._max_spread:.0%}: {self._engine + ' ' if self._engine else ''}valuation "
                  f"skipped, the last mark stands; stops compare the last trade, never the ask")
        if self._daily is not None and spread is not None:
            logger.info("wide quote: %s", text)       # in the day's one summary card
            return
        self._report("Quote quality", text)
