"""Alpaca market data — the production ``PriceSource``.

Fills the seam declared in ``orchestrator.pipeline.PriceSource``: a callable taking a
symbol and returning the per-unit price an order should be bounded at, or ``None``
when no usable quote exists. Paper API keys grant the free IEX feed, which is what
this defaults to.

The one rule that matters here: **an outage must never read as a price.** The exit
engine compares quotes against a max-loss stop, so a failure mode that surfaced as
``Decimal("0")`` would fire every stop in the book on a data hiccup. Every failure
path in this module — HTTP error, timeout, malformed body, missing quote, a quote
with no priced side, a quote too old to trust — returns ``None``, which callers
already treat as "skip this symbol this tick". There is no code path that returns
zero: a non-positive price from the feed is a missing price.

Staleness: a quote older than ``max_quote_age_seconds`` is treated as missing.
"Older than" is strict — a quote exactly at the threshold still counts — and a quote
whose timestamp is absent or unparseable is treated as stale, because a freshness
claim that cannot be checked is not a freshness claim.

Which side: the ask when one is priced, else the bid. The ask is the correct bound
for a buy (it is what the gate cash-secures against); for the exit engine's sell
limits it is a marginally conservative floor on tight-spread names. A one-sided
quote falls back to the bid, which for a buy can only under-fill, never over-spend —
the limit is the bound either way. ``bid()`` exposes the other side for sells that
must be marketable (the cash sweep's unsweeps, 2026-09-08).
"""

from __future__ import annotations

import json
import logging
import re
from datetime import date, datetime, time as dtime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any, Callable, Optional
from urllib.parse import quote
from zoneinfo import ZoneInfo

import httpx

import datahealth

from execution.environment import load_environment, require_env

DATA_BASE_URL = "https://data.alpaca.markets"
_NEW_YORK = ZoneInfo("America/New_York")
#: Symbols whose daily bars are never legitimately empty for a past window.
BENCHMARKS = frozenset({"SPY", "QQQ", "SPMO", "IWM", "RSP"})

ZERO = Decimal("0")

logger = logging.getLogger("execution.market_data")

#: RFC3339 fractional seconds beyond microseconds (Alpaca sends nanoseconds), which
#: ``datetime.fromisoformat`` refuses. Trimmed, not rounded — a nanosecond never
#: changes a staleness verdict.
_EXCESS_FRACTION = re.compile(r"\.(\d{6})\d+")


class AlpacaPriceSource:
    """Latest-quote prices from Alpaca's market data API.

    Uses the same key pair as the trading adapter; market data is a different host
    (``data.alpaca.markets``) and works with paper keys.
    """

    def __init__(
        self,
        client: Optional[httpx.Client] = None,
        *,
        base_url: str = DATA_BASE_URL,
        api_key: Optional[str] = None,
        api_secret: Optional[str] = None,
        feed: str = "iex",
        max_quote_age_seconds: int = 300,
        timeout: float = 5.0,
        clock: Optional[Callable[[], datetime]] = None,
        calendar: Optional[Any] = None,
    ) -> None:
        #: the exchange calendar (``execution.market_calendar``, duck-typed: this
        #: module stays importable without it); None: weekdays 09:30-16:00
        self.calendar = calendar
        if max_quote_age_seconds <= 0:
            raise ValueError(
                f"max_quote_age_seconds must be positive, got {max_quote_age_seconds}"
            )
        self._feed = feed
        self._max_age = max_quote_age_seconds
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        if client is not None:
            self._client = client
        else:
            load_environment()
            self._client = httpx.Client(
                base_url=base_url,
                timeout=timeout,
                headers={
                    "APCA-API-KEY-ID": api_key or require_env("ALPACA_API_KEY"),
                    "APCA-API-SECRET-KEY": api_secret
                    or require_env("ALPACA_API_SECRET"),
                },
            )

    def __call__(self, symbol: str) -> Optional[Decimal]:
        """The latest usable quote for ``symbol``, or None. Never raises, never zero."""
        quote_body = self._fresh_quote(symbol)
        if quote_body is None:
            return None
        price = self._usable_side(quote_body)
        if price is None:
            logger.warning("quote for %s has no priced side; treating as missing", symbol)
        return price

    def bid(self, symbol: str) -> Optional[Decimal]:
        """The bid side of a fresh quote, or None: the marketable floor for a
        SELL, under the same staleness rules as the ask. A quote with no bid is
        missing here, never substituted by the ask — a sell resting at the ask
        on a quiet name does not print (the 2026-09-04/08 unsweeps)."""
        quote_body = self._fresh_quote(symbol)
        if quote_body is None:
            return None
        raw = quote_body.get("bp")
        try:
            price = Decimal(str(raw)) if raw is not None else None
        except (InvalidOperation, ValueError):
            price = None
        if price is None or price <= ZERO:
            logger.warning("quote for %s has no priced bid; treating as missing", symbol)
            return None
        return price

    def sides(self, symbol: str) -> Optional[tuple[Decimal, Decimal]]:
        """(bid, ask) from ONE fresh quote, or None when either side is
        missing, non-positive or crossed: a MARK needs both sides of the same
        quote (2026-11-04: marking at the IEX ask alone overstated EPD and THC
        by about 12% on a thin book and triggered two trims that were not due)."""
        quote_body = self._fresh_quote(symbol)
        if quote_body is None:
            return None
        try:
            bid = Decimal(str(quote_body.get("bp")))
            ask = Decimal(str(quote_body.get("ap")))
        except (InvalidOperation, ValueError):
            return None
        if bid <= ZERO or ask <= ZERO or ask < bid:
            return None
        return bid, ask

    def last_trade(self, symbol: str) -> Optional[Decimal]:
        """The latest trade's price if fresh (the quote staleness rule), else
        None: what a stop compares when the quote is too wide to trust
        (human ruling 2026-11-04). Never raises."""
        try:
            response = self._client.get(f"/v2/stocks/{quote(symbol)}/trades/latest", params={"feed": self._feed})
            if response.status_code >= 400:
                logger.warning("last trade for %s returned HTTP %d", symbol, response.status_code)
                return None
            body = (response.json() or {}).get("trade")
        except Exception as error:  # noqa: BLE001 - an outage is a missing price
            logger.warning("last trade request for %s failed: %s", symbol, error)
            return None
        if not isinstance(body, dict):
            return None
        age = self._age_of(body.get("t"))
        if age is None or age > self._max_age:
            return None
        try:
            price = Decimal(str(body.get("p")))
        except (InvalidOperation, ValueError):
            return None
        return price if price > ZERO else None

    #: A symbol with no usable quote for this long in market hours is an
    #: outage, reported once a symbol a day (data-health rule 2026-10-15; daily cap 2026-11-04).
    QUOTE_GAP = timedelta(minutes=15)

    #: The main session's test (human ruling 2026-12-09, late night): a reason
    #: when nothing waits on a symbol's missing quote this session (held only by
    #: the mechanical arm or the momentum sleeve, no order, rebalance or exit
    #: due), else None. Such a gap is carded under its own source, "Alpaca
    #: quotes, nothing due" (a grey note on the Digest); every other gap, and
    #: every gap in a process that sets no test, is "Alpaca quotes" (red). A
    #: gap carded as nothing-due is carded again if something falls due on it
    #: the same day.
    quote_gap_routine: Optional[Callable[[str], Optional[str]]] = None

    def _routine_gap(self, symbol: str) -> Optional[str]:
        test = self.quote_gap_routine
        if test is None:
            return None
        try:
            return test(symbol)
        except Exception:  # noqa: BLE001 - an error is "something may wait": the red card
            logger.exception("quote-gap test failed for %s", symbol)
            return None

    def _fresh_quote(self, symbol: str) -> Optional[dict]:
        """The latest quote body if it is fresh and well-formed, else None;
        a long gap in market hours raises a yellow card."""
        body = self._fetch_quote(symbol)
        now = self._clock()
        gaps = self.__dict__.setdefault("_gaps", {})
        if body is not None:
            gaps.pop(symbol, None)
            # T1-resolve (ruling 2026-12-10): two good quotes in a row clear the
            # symbol's gap on the Digest; a red gap that clears re-arms its daily
            # card, so a gap that returns the same day is carded again
            if datahealth.ok("Alpaca quotes", key=symbol):
                done = self.__dict__.get("_carded", {}).get(symbol)
                if done is not None and not done[1]:
                    self._carded.pop(symbol, None)
            datahealth.ok("Alpaca quotes, nothing due", key=symbol)
            return body
        local = now.astimezone(_NEW_YORK)
        calendar = getattr(self, "calendar", None)
        if calendar is not None:
            session = calendar.session(local.date())
            # a closed day, or outside the session's own hours (an early close ends them early)
            if session is None or not (session.open + timedelta(minutes=5) <= local
                                       <= session.close - timedelta(minutes=5)):
                return None
        elif local.weekday() >= 5 or not (dtime(9, 35) <= local.time() <= dtime(15, 55)):
            return None
        first, reported = gaps.get(symbol, (now, False))
        # once a symbol a day (2026-11-04 triage: MSB, a thin IEX name, re-armed
        # each time a quote flickered back and carded five or six times a day);
        # a nothing-due card is followed by a red one if something falls due
        # (ruling 2026-12-09, late night). ``carded``: symbol -> (day, nothing_due)
        carded = self.__dict__.setdefault("_carded", {})
        done = carded.get(symbol)
        today = done if done is not None and done[0] == local.date() else None
        if now - first >= self.QUOTE_GAP and (today is None or today[1]):
            routine = self._routine_gap(symbol)
            if today is None or routine is None:
                carded[symbol] = (local.date(), routine is not None)
                minutes = int((now - first).total_seconds() // 60)
                if routine is None:
                    datahealth.report("Alpaca quotes", f"no usable quote for {symbol} for {minutes} minutes in "
                                                       f"market hours; anything priced off it (a stop, a mark, "
                                                       f"an order) waits", key=symbol)
                else:
                    datahealth.report("Alpaca quotes, nothing due",
                                      f"no usable quote for {symbol} for {minutes} minutes in market hours; "
                                      f"{routine}: only its valuation waits", key=symbol)
        if now - first >= self.QUOTE_GAP:
            reported = True
        gaps[symbol] = (first, reported)
        return None

    def _fetch_quote(self, symbol: str) -> Optional[dict]:
        """The latest quote body if it is fresh and well-formed, else None."""
        try:
            response = self._client.get(
                f"/v2/stocks/{quote(symbol)}/quotes/latest",
                params={"feed": self._feed},
            )
        except Exception as error:  # noqa: BLE001 - an outage is a missing price
            logger.warning("quote request for %s failed: %s", symbol, error)
            return None

        if response.status_code >= 400:
            logger.warning(
                "quote for %s returned HTTP %d", symbol, response.status_code
            )
            return None

        try:
            payload: Any = response.json()
        except ValueError:
            logger.warning("quote for %s was not JSON", symbol)
            return None

        quote_body = payload.get("quote") if isinstance(payload, dict) else None
        if not isinstance(quote_body, dict):
            logger.warning("no quote in the response for %s", symbol)
            return None

        age = self._age_of(quote_body.get("t"))
        if age is None:
            logger.warning(
                "quote for %s has no verifiable timestamp; treating as missing", symbol
            )
            return None
        if age > self._max_age:
            logger.warning(
                "quote for %s is %.0fs old, past the %ds staleness threshold; "
                "treating as missing",
                symbol,
                age,
                self._max_age,
            )
            return None
        return quote_body

    def spread_pct(self, symbol: str) -> Optional[Decimal]:
        """Quoted spread at this moment, percent of mid (execution-fidelity
        ruling 2026-09-02). None whenever either side is missing, non-positive,
        crossed, or the quote is stale — a spread that cannot be measured is
        absent, never zero."""
        try:
            response = self._client.get(
                f"/v2/stocks/{quote(symbol)}/quotes/latest",
                params={"feed": self._feed},
            )
            if response.status_code >= 400:
                return None
            quote_body = response.json().get("quote")
            if not isinstance(quote_body, dict):
                return None
            age = self._age_of(quote_body.get("t"))
            if age is None or age > self._max_age:
                return None
            bid = Decimal(str(quote_body.get("bp")))
            ask = Decimal(str(quote_body.get("ap")))
        except Exception:  # noqa: BLE001 - missing, never fabricated
            return None
        if bid <= 0 or ask <= 0 or ask < bid:
            return None
        mid = (bid + ask) / 2
        return ((ask - bid) / mid * 100).quantize(Decimal("0.0001"))

    # -- internals -------------------------------------------------------------------

    def _age_of(self, raw: object) -> Optional[float]:
        """Seconds since the quote's timestamp, or None if it cannot be established."""
        if not isinstance(raw, str) or not raw:
            return None
        text = _EXCESS_FRACTION.sub(r".\1", raw.replace("Z", "+00:00"))
        try:
            stamp = datetime.fromisoformat(text)
        except ValueError:
            return None
        if stamp.tzinfo is None:
            stamp = stamp.replace(tzinfo=timezone.utc)
        return (self._clock() - stamp).total_seconds()

    @staticmethod
    def _usable_side(quote_body: dict) -> Optional[Decimal]:
        """Ask if priced, else bid, else None. A non-positive side is not a price."""
        for field in ("ap", "bp"):
            raw = quote_body.get(field)
            if raw is None:
                continue
            try:
                price = Decimal(str(raw))
            except (InvalidOperation, ValueError):
                continue
            if price > ZERO:
                return price
        return None

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> "AlpacaPriceSource":
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()
#: HTTP statuses that mean "this venue does not serve this symbol" — permanent,
#: so the symbol is memoised and never requested again. 403 (data plan), 429
#: (rate) and 5xx are transient and are NOT memoised.
_UNSERVED_STATUSES = frozenset({400, 404, 422})

_MARKET_TZ = ZoneInfo("America/New_York")
#: Alpaca's free data plan refuses a SIP query whose window reaches into the
#: last 15 minutes (HTTP 403 on EVERY symbol, SPY included) — the 2026-09-22
#: incident: a mid-session forward-return refresh 403ed on all ~2,000 symbols
#: and appended nothing, while the Friday weekly, run after the close, had
#: always worked. One minute of margin over the rule.
SIP_RECENT_MINUTES = 16
#: Pages of daily bars followed per symbol before giving up: 20 x 10,000 bars
#: is decades of history; the cap only bounds a misbehaving token.
_MAX_BAR_PAGES = 20


def completed_bars_end(end: datetime, now: datetime) -> datetime:
    """Clamp a daily-bars query end to the last COMPLETED session.

    Two reasons, one clamp. The plan rule above: never ask past ``now`` minus
    ``SIP_RECENT_MINUTES``. And measurement fidelity: until 16 minutes after
    the 16:00 New York close, today's daily bar is an unfinished intraday print,
    not a close — a forward-return mark taken from it would be a number no
    later run recomputes — so during the session the query ends before today's
    bar (Alpaca stamps a daily bar at midnight New York). A caller's earlier
    ``end`` is kept as is."""
    local = now.astimezone(_MARKET_TZ)
    final_at = local.replace(hour=16, minute=SIP_RECENT_MINUTES, second=0, microsecond=0)
    if local < final_at:
        cutoff = local.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(
            seconds=1
        )
    else:
        cutoff = local - timedelta(minutes=SIP_RECENT_MINUTES)
    cutoff_utc = cutoff.astimezone(timezone.utc)
    end_utc = end if end.tzinfo is not None else end.replace(tzinfo=timezone.utc)
    return min(end_utc, cutoff_utc)


#: Distinct DAYS a symbol must fail with a client error before it is
#: blacklisted (ruling 2026-09-28). One 400 is not a verdict: on 2026-09-25 a
#: transient 400 blacklisted INTC, BBD, RWT and SBLK — four judged names the
#: venue serves every day — and the weekly skipped their forward marks.
UNSERVED_STRIKES = 3


class UnservedSymbols:
    """Symbols the data API has told us it does not serve (ruling 2026-09-04:
    AXIA3 400ed on every weekly report). Memoised for the process and, when a
    path is given, persisted as JSON so the next run does not ask again.

    Blacklisting takes ``UNSERVED_STRIKES`` client errors on distinct days; a
    successful fetch in between clears the strikes. Entries written before the
    2026-09-28 ruling (no ``strikes`` field) stay blacklisted as recorded —
    the operator purges any that were wrong."""

    def __init__(self, path: Optional[Path] = None) -> None:
        self._path = path
        self._symbols: dict[str, dict[str, Any]] = {}
        if path is not None and path.exists():
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    self._symbols = {str(k).upper(): v for k, v in raw.items()}
            except (OSError, ValueError):
                self._symbols = {}

    @staticmethod
    def _blacklisted(entry: dict[str, Any]) -> bool:
        if "strikes" not in entry:
            return True  # legacy entry: permanent as written
        return int(entry.get("strikes", 0)) >= UNSERVED_STRIKES

    def __contains__(self, symbol: str) -> bool:
        entry = self._symbols.get(symbol.upper())
        return entry is not None and self._blacklisted(entry)

    def __len__(self) -> int:
        return sum(1 for entry in self._symbols.values() if self._blacklisted(entry))

    def symbols(self) -> tuple[str, ...]:
        return tuple(sorted(s for s, e in self._symbols.items() if self._blacklisted(e)))

    def strikes(self, symbol: str) -> int:
        entry = self._symbols.get(symbol.upper())
        if entry is None:
            return 0
        return UNSERVED_STRIKES if "strikes" not in entry else int(entry.get("strikes", 0))

    def add(self, symbol: str, status: int, now: Optional[datetime] = None) -> None:
        """One strike, counted at most once per calendar day."""
        moment = now or datetime.now(timezone.utc)
        key = symbol.upper()
        entry = self._symbols.get(key)
        today = moment.date().isoformat()
        if entry is None or "strikes" not in entry:
            if entry is not None:
                return  # legacy, already permanent
            entry = {"strikes": 0, "first_seen": moment.isoformat(timespec="seconds")}
        if str(entry.get("last_seen", ""))[:10] != today:
            entry["strikes"] = int(entry.get("strikes", 0)) + 1
        entry["last_seen"] = moment.isoformat(timespec="seconds")
        entry["status"] = status
        self._symbols[key] = entry
        if self._blacklisted(entry):
            logger.warning(
                "bars for %s: %d client errors on distinct days; blacklisted",
                key,
                entry["strikes"],
            )
        self._persist()

    def served(self, symbol: str) -> None:
        """A successful fetch clears a symbol's strikes (never a legacy entry)."""
        key = symbol.upper()
        entry = self._symbols.get(key)
        if entry is None or "strikes" not in entry:
            return
        del self._symbols[key]
        self._persist()

    def _persist(self) -> None:
        if self._path is None:
            return
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            self._path.write_text(
                json.dumps(self._symbols, indent=2, sort_keys=True), encoding="utf-8"
            )
        except OSError as error:  # a memo that cannot persist still memoises
            logger.warning("could not persist unserved symbols: %s", error)


class AlpacaMinuteBars:
    """One-minute bars for the execution test (human ruling 2026-10-09
    evening). Two feeds, used deliberately: ``sip`` (the consolidated tape,
    which this subscription serves only 15 minutes delayed) for the history
    the noise area is built from and for the next-morning modelled replay;
    ``iex`` (real time, a partial-volume venue) for the live decision's VWAP.
    Returns raw Alpaca bar dicts; an unserved window is an empty list, never
    an exception."""

    def __init__(
        self,
        client: Optional[httpx.Client] = None,
        *,
        base_url: str = DATA_BASE_URL,
        timeout: float = 15.0,
    ) -> None:
        if client is not None:
            self._client = client
        else:
            load_environment()
            self._client = httpx.Client(
                base_url=base_url,
                timeout=timeout,
                headers={
                    "APCA-API-KEY-ID": require_env("ALPACA_API_KEY"),
                    "APCA-API-SECRET-KEY": require_env("ALPACA_API_SECRET"),
                },
            )

    def bars(self, symbol: str, start: datetime, end: datetime, feed: str) -> list[dict]:
        out: list[dict] = []
        token: Optional[str] = None
        for _ in range(40):
            params: dict[str, Any] = {
                "timeframe": "1Min",
                "start": start.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
                "end": end.astimezone(timezone.utc).isoformat().replace("+00:00", "Z"),
                "limit": 10000,
                "feed": feed,
                "adjustment": "raw",
            }
            if token:
                params["page_token"] = token
            try:
                response = self._client.get(f"/v2/stocks/{quote(symbol)}/bars", params=params)
            except Exception as error:  # noqa: BLE001 - an outage is missing data
                logger.warning("minute bars for %s (%s) failed: %s", symbol, feed, error)
                return out
            if response.status_code >= 400:
                logger.warning(
                    "minute bars for %s (%s) returned HTTP %d", symbol, feed, response.status_code
                )
                return out
            try:
                payload = response.json()
            except ValueError:
                return out
            out.extend(b for b in payload.get("bars") or [] if isinstance(b, dict))
            token = payload.get("next_page_token")
            if not token:
                break
        return out

    def close(self) -> None:
        self._client.close()


class AlpacaDailyBars:
    """Daily bars from the same data host — the deterministic raw material for
    market context and benchmark returns.

    Same failure philosophy as the quote source: every failure path returns an
    empty list, never a fabricated bar. Callers render "unavailable", not zero.
    A symbol the API refuses with a permanent client error is memoised
    (``UnservedSymbols``) and never requested again — one log line, not one per
    run.
    """

    def __init__(
        self,
        client: Optional[httpx.Client] = None,
        *,
        base_url: str = DATA_BASE_URL,
        api_key: Optional[str] = None,
        api_secret: Optional[str] = None,
        feed: str = "iex",
        timeout: float = 10.0,
        unserved: Optional[UnservedSymbols] = None,
        clock: Optional[Callable[[], datetime]] = None,
    ) -> None:
        self._feed = feed
        self._unserved = unserved if unserved is not None else UnservedSymbols()
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        if client is not None:
            self._client = client
        else:
            load_environment()
            self._client = httpx.Client(
                base_url=base_url,
                timeout=timeout,
                headers={
                    "APCA-API-KEY-ID": api_key or require_env("ALPACA_API_KEY"),
                    "APCA-API-SECRET-KEY": api_secret
                    or require_env("ALPACA_API_SECRET"),
                },
            )

    def bars(
        self, symbol: str, start: datetime, end: datetime
    ) -> list[dict[str, Any]]:
        """Daily bars, oldest first. Empty on any failure — missing, never zero.
        The query never reaches past the last completed session
        (``completed_bars_end``): the plan's 15-minute SIP rule, and no
        unfinished bar ever becomes a mark."""
        if symbol in self._unserved:
            return []
        end = completed_bars_end(end, self._clock())
        collected: list[dict[str, Any]] = []
        page_token: Optional[str] = None
        # Alpaca pages long series (``next_page_token``); a multi-year daily
        # history is several pages, and taking only the first is how a 2020
        # event ended up based on a 2020-07 bar (incident 2026-09-22). Follow
        # the pages; a partial series on failure is returned as far as it got.
        for _page in range(_MAX_BAR_PAGES):
            params: dict[str, Any] = {
                "timeframe": "1Day",
                "start": start.isoformat(),
                "end": end.isoformat(),
                "feed": self._feed,
                "limit": 10_000,
                "adjustment": "split",
            }
            if page_token:
                params["page_token"] = page_token
            try:
                response = self._client.get(
                    f"/v2/stocks/{quote(symbol)}/bars", params=params
                )
            except Exception as error:  # noqa: BLE001 - an outage is missing data
                logger.warning("bars request for %s failed: %s", symbol, error)
                datahealth.report("Alpaca daily bars", f"daily bar requests are failing ({type(error).__name__}); "
                                                       f"latest: {symbol}")
                return collected
            if response.status_code >= 400:
                if response.status_code in _UNSERVED_STATUSES:
                    logger.warning(
                        "bars for %s returned HTTP %d: strike %d of %d before the "
                        "venue is taken not to serve it",
                        symbol,
                        response.status_code,
                        self._unserved.strikes(symbol) + 1,
                        UNSERVED_STRIKES,
                    )
                    self._unserved.add(symbol, response.status_code, self._clock())
                else:
                    logger.warning(
                        "bars for %s returned HTTP %d", symbol, response.status_code
                    )
                    datahealth.report("Alpaca daily bars", f"daily bar requests are failing (HTTP "
                                                           f"{response.status_code}); latest: {symbol}")
                return collected
            try:
                payload: Any = response.json()
            except ValueError:
                logger.warning("bars for %s were not JSON", symbol)
                return collected
            bars = payload.get("bars") if isinstance(payload, dict) else None
            if isinstance(bars, list):
                collected.extend(bar for bar in bars if isinstance(bar, dict))
            page_token = (
                payload.get("next_page_token") if isinstance(payload, dict) else None
            )
            if not page_token:
                break
        if collected:
            self._unserved.served(symbol)
        elif symbol in BENCHMARKS and end - start >= timedelta(days=3):
            # a benchmark always has bars for a past window of a few days
            datahealth.report("Alpaca daily bars", f"no {symbol} bars for {start:%Y-%m-%d}..{end:%Y-%m-%d}; anything "
                                                   f"measured against it reads n/a")
        return collected

    def bars_many(
        self, symbols: list[str], start: datetime, end: datetime, chunk: int = 100
    ) -> dict[str, list[dict[str, Any]]]:
        """Daily bars for many symbols, batched (``/v2/stocks/bars?symbols=``),
        oldest first per symbol, completed sessions only. A failed batch is
        missing data, never zero: its symbols simply come back absent. Used by
        the attention-momentum screen (redirect 2026-10-08), which reads a
        few hundred names once a morning."""
        end = completed_bars_end(end, self._clock())
        out: dict[str, list[dict[str, Any]]] = {}
        wanted = [s for s in dict.fromkeys(symbols) if s and s not in self._unserved]
        for index in range(0, len(wanted), chunk):
            batch = wanted[index:index + chunk]
            page_token: Optional[str] = None
            for _page in range(_MAX_BAR_PAGES * 4):
                params: dict[str, Any] = {
                    "symbols": ",".join(batch),
                    "timeframe": "1Day",
                    "start": start.isoformat(),
                    "end": end.isoformat(),
                    "feed": self._feed,
                    "limit": 10_000,
                    "adjustment": "split",
                }
                if page_token:
                    params["page_token"] = page_token
                try:
                    response = self._client.get("/v2/stocks/bars", params=params)
                except Exception as error:  # noqa: BLE001 - an outage is missing data
                    logger.warning("batched bars request failed: %s", error)
                    datahealth.report("Alpaca daily bars", f"a batch of {len(batch)} symbols' bars failed "
                                                           f"({type(error).__name__}); they come back absent")
                    break
                if response.status_code >= 400:
                    logger.warning("batched bars returned HTTP %d", response.status_code)
                    datahealth.report("Alpaca daily bars", f"a batch of {len(batch)} symbols' bars returned HTTP "
                                                           f"{response.status_code}; they come back absent")
                    break
                try:
                    payload: Any = response.json()
                except ValueError:
                    datahealth.report("Alpaca daily bars", f"a batch of {len(batch)} symbols' bars was not JSON; "
                                                           f"they come back absent")
                    break
                for symbol, rows in ((payload or {}).get("bars") or {}).items():
                    if isinstance(rows, list):
                        out.setdefault(symbol, []).extend(r for r in rows if isinstance(r, dict))
                page_token = payload.get("next_page_token") if isinstance(payload, dict) else None
                if not page_token:
                    break
        for rows in out.values():
            rows.sort(key=lambda r: str(r.get("t", "")))
        return out

    def window_return_pct(
        self, symbol: str, start: datetime, end: datetime
    ) -> Optional[Decimal]:
        """Close-to-close total return over the window, percent. None on any gap."""
        bars = self.bars(symbol, start, end)
        closes: list[Decimal] = []
        for bar in bars:
            raw = bar.get("c")
            try:
                close = Decimal(str(raw))
            except (InvalidOperation, ValueError, TypeError):
                continue
            if close > ZERO:
                closes.append(close)
        if len(closes) < 2:
            return None
        return ((closes[-1] / closes[0] - 1) * 100).quantize(Decimal("0.01"))

    def close(self) -> None:
        self._client.close()


def _date_or_none(raw: object) -> Optional[date]:
    """A calendar date from an ISO string (bare or timestamped), or None."""
    if not isinstance(raw, str) or len(raw) < 10:
        return None
    try:
        return date.fromisoformat(raw[:10])
    except ValueError:
        return None


class MarketContextBuilder:
    """Deterministic market context for research prompts. Zero LLM cost.

    Pure arithmetic over daily bars: recent price change, distance from the
    52-week high, distance from the 200-day moving average with the
    consecutive-sessions-below streak (2026-08-26), current volume against its
    20-day average, and — when a provider is configured — days until the next
    earnings date. Missing data degrades to a sentence saying so; the pass
    always proceeds, and nothing is ever fabricated to fill a gap.
    """

    #: At most this many tickers get context — a many-ticker signal gets the
    #: leaders, not an unbounded fetch loop.
    MAX_TICKERS = 3

    def __init__(
        self,
        bars: AlpacaDailyBars,
        clock: Optional[Callable[[], datetime]] = None,
        earnings_provider: Optional[Callable[[str], Optional[Any]]] = None,
    ) -> None:
        self._bars = bars
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._earnings = earnings_provider

    def context_for(self, signal: Any) -> str:
        """A context block for the signal's extracted tickers. Never raises."""
        raw = (signal.metadata.get("tickers") or "").strip()
        tickers = [t.strip().upper() for t in raw.split(",") if t.strip()]
        if not tickers:
            return (
                "No instrument was extracted from this signal; no market "
                "context is available. Proceed on the signal content alone."
            )
        # Lagged signals (congressional disclosures) carry the trade date as
        # structured metadata; the priced-in analysis's whole question is
        # "what has happened since the trade", so that change is computed
        # directly (2026-08-27) instead of being left to inference from
        # fixed 5d/20d windows.
        since = _date_or_none(signal.metadata.get("transaction_date"))
        sections = []
        for ticker in tickers[: self.MAX_TICKERS]:
            try:
                sections.append(self._section_for(ticker, since=since))
            except Exception as error:  # noqa: BLE001 - context must never block
                logger.warning("market context for %s failed: %s", ticker, error)
                sections.append(
                    f"{ticker}: market context unavailable (data fetch failed). "
                    f"Proceed without it; do not infer or invent these numbers."
                )
        return "\n\n".join(sections)

    def _section_for(self, ticker: str, since: Optional["date"] = None) -> str:
        now = self._clock()
        bars = self._bars.bars(ticker, now - timedelta(days=380), now)
        closes: list[Decimal] = []
        volumes: list[Decimal] = []
        dates: list[Optional["date"]] = []
        for bar in bars:
            try:
                close = Decimal(str(bar.get("c")))
                volume = Decimal(str(bar.get("v")))
            except (InvalidOperation, ValueError, TypeError):
                continue
            if close > ZERO:
                closes.append(close)
                volumes.append(volume)
                dates.append(_date_or_none(bar.get("t")))
        if len(closes) < 2:
            return (
                f"{ticker}: market context unavailable (no usable price history). "
                f"Proceed without it; do not infer or invent these numbers."
            )

        last = closes[-1]
        lines = [f"{ticker}: last close {last}"]

        def pct_change(days: int) -> Optional[Decimal]:
            if len(closes) <= days:
                return None
            base = closes[-1 - days]
            if base <= ZERO:
                return None
            return ((last / base - 1) * 100).quantize(Decimal("0.01"))

        for days, label in ((5, "5-day"), (20, "20-day")):
            change = pct_change(days)
            lines.append(
                f"- {label} change: "
                + (f"{change:+.2f}%" if change is not None else "unavailable")
            )

        # Trade-date-anchored change (2026-08-27): the number the priced-in
        # analysis is actually about, stated instead of inferred. Only lagged
        # signals carry a transaction_date; the anchor is the first session
        # on or after it.
        if since is not None:
            base = base_date = None
            for bar_date, close in zip(dates, closes):
                if bar_date is not None and bar_date >= since:
                    base, base_date = close, bar_date
                    break
            if base is None or base <= ZERO:
                lines.append(
                    f"- change since the disclosed trade date "
                    f"({since.isoformat()}): unavailable"
                )
            else:
                since_change = ((last / base - 1) * 100).quantize(Decimal("0.01"))
                lines.append(
                    f"- change since the disclosed trade date "
                    f"({since.isoformat()}, first session "
                    f"{base_date.isoformat()} at {base}): {since_change:+.2f}%"
                )

        high = max(closes)
        from_high = ((last / high - 1) * 100).quantize(Decimal("0.01"))
        lines.append(f"- vs 52-week high ({high}): {from_high:+.2f}%")

        # 200-day moving average (2026-08-26): distance, and how long the
        # price has sat below it — one number for how far, one for how
        # persistent. Same discipline as every other line: pure arithmetic
        # over the bars already fetched, "unavailable" when history is short.
        if len(closes) >= 200:

            def average_at(index: int) -> Decimal:
                return sum(closes[index - 199 : index + 1], ZERO) / Decimal(200)

            dma = average_at(len(closes) - 1)
            from_dma = ((last / dma - 1) * 100).quantize(Decimal("0.01"))
            lines.append(
                f"- vs 200-day moving average ({dma.quantize(Decimal('0.01'))}): "
                f"{from_dma:+.2f}%"
            )
            below = 0
            index = len(closes) - 1
            while index >= 199 and closes[index] < average_at(index):
                below += 1
                index -= 1
            streak = str(below)
            if below > 0 and index < 199:
                # Every computable window was below: the true streak extends
                # past the fetched history, and the line must not understate
                # that as an exact count.
                streak = f"{below}+ (fetched-history limit)"
            lines.append(f"- consecutive sessions below the 200-DMA: {streak}")
        else:
            lines.append(
                "- vs 200-day moving average: unavailable (insufficient history)"
            )

        if len(volumes) >= 21:
            window = volumes[-21:-1]
            average = sum(window, ZERO) / Decimal(len(window))
            if average > ZERO:
                ratio = (volumes[-1] / average).quantize(Decimal("0.01"))
                lines.append(
                    f"- latest volume vs 20-day average: {ratio}x "
                    f"({volumes[-1]:.0f} vs {average:.0f})"
                )
            else:
                lines.append("- latest volume vs 20-day average: unavailable")
        else:
            lines.append("- latest volume vs 20-day average: unavailable")

        if self._earnings is None:
            lines.append(
                "- next earnings date: unavailable (no earnings data source "
                "configured)"
            )
        else:
            earnings_date = self._earnings(ticker)
            if earnings_date is None:
                lines.append("- next earnings date: unavailable")
            else:
                days_until = (earnings_date - now.date()).days
                lines.append(
                    f"- next earnings: {earnings_date.isoformat()} "
                    f"({days_until} days away)"
                )
        return "\n".join(lines)


class BenchmarkMoves:
    """SPY's move beside every return a card shows (ruling 2026-10-12).
    Read-only; every failure is None ("n/a" on the card), never zero."""

    def __init__(self, symbol: str = "SPY", *, client: Optional[httpx.Client] = None,
                 api_key: Optional[str] = None, api_secret: Optional[str] = None) -> None:
        self.symbol = symbol
        if client is None:
            load_environment()
            client = httpx.Client(base_url=DATA_BASE_URL, timeout=10.0, headers={
                "APCA-API-KEY-ID": api_key or require_env("ALPACA_API_KEY"),
                "APCA-API-SECRET-KEY": api_secret or require_env("ALPACA_API_SECRET"),
            })
        self._client = client

    def today(self) -> Optional[float]:
        """Today's change: the latest daily bar's close against the prior
        day's (after the close, the session's full move)."""
        try:
            data = self._client.get(f"/v2/stocks/{quote(self.symbol)}/snapshot", params={"feed": "iex"}).json()
            now = float((data.get("latestTrade") or {}).get("p") or (data.get("dailyBar") or {}).get("c"))
            prior = float((data.get("prevDailyBar") or {}).get("c"))
            return now / prior - 1 if prior > 0 else None
        except Exception as error:  # noqa: BLE001 - n/a on the card, never a crash - and never silent
            datahealth.report("benchmark moves", f"{self.symbol}'s move today is unavailable "
                                                 f"({type(error).__name__}); cards show n/a beside it")
            return None

    def between(self, start: date, end: date) -> Optional[float]:
        """Close on or before ``start`` to close on or before ``end``."""
        try:
            response = self._client.get(f"/v2/stocks/{quote(self.symbol)}/bars", params={
                "timeframe": "1Day", "start": (start - timedelta(days=10)).isoformat() + "T00:00:00Z",
                "end": end.isoformat() + "T23:59:00Z", "feed": "iex", "limit": 1000, "adjustment": "split"})
            closes = {str(bar["t"])[:10]: float(bar["c"]) for bar in (response.json().get("bars") or [])}
            first = [closes[d] for d in sorted(closes) if d <= start.isoformat()]
            last = [closes[d] for d in sorted(closes) if d <= end.isoformat()]
            if first and last and first[-1] > 0:
                return last[-1] / first[-1] - 1
            datahealth.report("benchmark moves", f"{self.symbol}'s move {start}..{end} is unavailable "
                                                 f"(no closes); cards show n/a beside it")
            return None
        except Exception as error:  # noqa: BLE001 - n/a on the card, never a crash - and never silent
            datahealth.report("benchmark moves", f"{self.symbol}'s move {start}..{end} is unavailable "
                                                 f"({type(error).__name__}); cards show n/a beside it")
            return None
