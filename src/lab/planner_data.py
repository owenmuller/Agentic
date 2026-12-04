"""The planner's fetches (PLAN AHEAD, STRIKE FAST, human ruling 2026-12-02):
bars on Alpaca's data host with the AI-trader account's own keys, the
broker's asset list, and CBOE's VIX history. Used by the live engine (today's
minute bars on IEX: the free feed refuses SIP's last 15 minutes) and by the
history replay (SIP throughout). Every failure is a reported gap (the
no-silent-gaps rule, 2026-10-15), never a guessed figure."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date, datetime, time as dtime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

import datahealth
from lab import planner
from lab.intraday import _relative_volume

NY = planner.NY
SOURCE = "AI trader planner data"
EXCHANGES = {"NYSE", "NASDAQ", "ARCA", "AMEX", "BATS", "NYSEARCA"}


def _z(value: datetime) -> str:
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


@dataclass
class DayData:
    """One symbol's bars for one session, as the trigger rules read them."""
    daily: list[dict] = field(default_factory=list)
    today: list[dict] = field(default_factory=list)
    history: list[dict] = field(default_factory=list)       # 5-minute bars of earlier sessions
    opens: dict = field(default_factory=dict)


class PlannerData:
    def __init__(self, client: Any, *, calendar: Any = None, assets: Optional[Callable[[], list[dict]]] = None,
                 vix: Optional[Callable[[], dict]] = None, report: Callable[..., None] = datahealth.report) -> None:
        self._client = client
        self._calendar = calendar
        self._assets = assets
        self._vix = vix
        self._report = report
        self._vix_cache: Optional[dict] = None
        self._history_cache: dict[tuple[str, date, str], tuple[list[dict], dict]] = {}

    # -- sessions -------------------------------------------------------------------
    def session_open(self, day: date) -> datetime:
        if self._calendar is not None:
            session = self._calendar.session(day)
            if session is not None:
                return session.open
        return datetime.combine(day, dtime(9, 30), NY)

    # -- raw bars -------------------------------------------------------------------
    def bars_many(self, symbols: Iterable[str], timeframe: str, start: datetime, end: datetime, feed: str,
                  chunk: int = 100) -> dict[str, list[dict]]:
        out: dict[str, list[dict]] = {}
        wanted = [s for s in dict.fromkeys(symbols) if s]
        if feed == "sip":
            # the free feed refuses SIP's last 15 minutes and the future (HTTP 403): the evening
            # prep asks for bars "before Monday" on a Friday (smoke test 2026-12-04)
            end = min(end, datetime.now(timezone.utc) - timedelta(minutes=16))
            if end <= start:
                return out
        for index in range(0, len(wanted), chunk):
            batch = wanted[index:index + chunk]
            token = None
            for _ in range(200):
                params = {"symbols": ",".join(batch), "timeframe": timeframe, "start": _z(start), "end": _z(end),
                          "feed": feed, "limit": 10000, "adjustment": "split"}
                if token:
                    params["page_token"] = token
                try:
                    response = self._client.get("/v2/stocks/bars", params=params)
                except Exception as error:  # noqa: BLE001 - a failed batch is a gap
                    self._report(SOURCE, f"{timeframe} bars for {len(batch)} symbols failed ({type(error).__name__})")
                    break
                if response.status_code >= 400:
                    self._report(SOURCE, f"{timeframe} bars for {len(batch)} symbols: HTTP {response.status_code}")
                    break
                body = response.json() or {}
                for symbol, rows in (body.get("bars") or {}).items():
                    out.setdefault(symbol, []).extend(r for r in rows or [] if isinstance(r, dict))
                token = body.get("next_page_token")
                if not token:
                    break
        for rows in out.values():
            rows.sort(key=lambda r: str(r.get("t", "")))
        return out

    def daily(self, symbols: Iterable[str], day: date, sessions: int = 80) -> dict[str, list[dict]]:
        """Daily SIP bars of sessions before ``day`` (enough for a 50-day average)."""
        start = datetime.combine(day - timedelta(days=int(sessions * 1.6) + 10), dtime(0, 0), NY)
        end = datetime.combine(day, dtime(0, 0), NY)
        return self.bars_many(symbols, "1Day", start, end, "sip")

    def minutes(self, symbols: Iterable[str], start: datetime, end: datetime, feed: str) -> dict[str, list[dict]]:
        return self.bars_many(symbols, "1Min", start, end, feed)

    # -- the universe ---------------------------------------------------------------
    def equities(self) -> list[dict]:
        """Active, tradable, exchange-listed US equities that are not funds."""
        from execution.alpaca import AlpacaAdapter

        if self._assets is None:
            raise RuntimeError("no asset list source")
        rows = self._assets()
        out = [a for a in rows if a.get("status") == "active" and a.get("tradable")
               and str(a.get("exchange", "")).upper() in EXCHANGES and "." not in str(a.get("symbol", ""))
               and "/" not in str(a.get("symbol", "")) and not AlpacaAdapter.names_a_fund(a.get("name"))]
        if not out:
            raise RuntimeError("the broker's asset list came back with no tradable US equities")
        return out

    def liquid(self, day: date, count: int, sessions: int, cache: Optional[Path] = None,
               max_age_days: int = 7) -> list[str]:
        """The most liquid stocks as of ``day``, from the cache when it is
        fresh enough; else recomputed (and cached when a path is given)."""
        if cache is not None and cache.exists():
            try:
                saved = json.loads(cache.read_text(encoding="utf-8"))
                computed = date.fromisoformat(saved["computed_for"])
                if 0 <= (day - computed).days <= max_age_days and len(saved.get("stocks") or []) >= count:
                    return [s for s, _ in saved["stocks"]][:count]
            except (ValueError, KeyError, TypeError):
                pass
        assets = self.equities()
        start = datetime.combine(day - timedelta(days=int(sessions * 1.6) + 7), dtime(0, 0), NY)
        bars = self.bars_many([a["symbol"] for a in assets], "1Day", start, datetime.combine(day, dtime(0, 0), NY),
                              "sip")
        ranked = planner.liquid_stocks(assets, bars, day, count, sessions)
        if len(ranked) < count:
            self._report(SOURCE, f"the liquid universe ranked only {len(ranked)} of {count} stocks")
        if cache is not None and ranked:
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_text(json.dumps({"computed_for": day.isoformat(), "sessions": sessions,
                                         "stocks": [(s, str(v)) for s, v in ranked]}, indent=1), encoding="utf-8")
        return [s for s, _ in ranked]

    # -- the overnight prep cycle's sources (human ruling 2026-12-04) ------------------
    def earnings(self, start: date, end: date) -> list[dict]:
        """Finnhub's earnings calendar for [start, end]: one dict per print
        (symbol, date, hour bmo/amc/'', eps and revenue estimate and actual).
        Raises on a refusal or an empty answer: companies report every
        business day, so empty is a failure, never "no earnings"."""
        import os

        import httpx

        key = (os.environ.get("FINNHUB_API_KEY") or "").strip()
        if not key:
            raise RuntimeError("FINNHUB_API_KEY is not set: the earnings calendar cannot be read")
        response = httpx.get("https://finnhub.io/api/v1/calendar/earnings", timeout=20.0,
                             params={"from": start.isoformat(), "to": end.isoformat(), "token": key})
        if response.status_code != 200:
            raise RuntimeError(f"Finnhub earnings calendar: HTTP {response.status_code}")
        rows = (response.json() or {}).get("earningsCalendar")
        if not isinstance(rows, list) or (not rows and any((start + timedelta(days=k)).weekday() < 5
                                                         for k in range((end - start).days + 1))):
            raise RuntimeError(f"Finnhub earnings calendar returned nothing for {start}..{end}")
        return [r for r in rows if isinstance(r, dict) and r.get("symbol")]

    def news(self, symbols: list[str], start: datetime, end: datetime) -> dict[str, list[dict]]:
        """Alpaca news headlines per symbol in [start, end] (newest first);
        a failed page is a reported gap, its symbols left out."""
        out: dict[str, list[dict]] = {}
        for index in range(0, len(symbols), 50):
            batch = symbols[index:index + 50]
            token = None
            for _ in range(10):
                params = {"symbols": ",".join(batch), "start": _z(start), "end": _z(end), "limit": 50,
                          "sort": "desc"}
                if token:
                    params["page_token"] = token
                try:
                    response = self._client.get("/v1beta1/news", params=params)
                except Exception as error:  # noqa: BLE001
                    self._report(SOURCE, f"news for {len(batch)} symbols failed ({type(error).__name__})")
                    break
                if response.status_code >= 400:
                    self._report(SOURCE, f"news for {len(batch)} symbols: HTTP {response.status_code}")
                    break
                body = response.json() or {}
                for item in body.get("news") or []:
                    for symbol in item.get("symbols") or []:
                        if symbol in batch and item.get("headline"):
                            out.setdefault(symbol, []).append({"created_at": item.get("created_at"),
                                                               "headline": str(item["headline"])[:200]})
                token = body.get("next_page_token")
                if not token:
                    break
        return out

    # -- VIX ------------------------------------------------------------------------
    def vix_rows(self) -> list[tuple[date, Decimal]]:
        if self._vix_cache is None:
            try:
                self._vix_cache = self._vix() if self._vix is not None else {}
            except Exception as error:  # noqa: BLE001 - VIX missing reads n/a, reported
                self._report(SOURCE, f"VIX history unavailable ({type(error).__name__}); the regime reads VIX n/a")
                self._vix_cache = {}
        return sorted(self._vix_cache.items())

    # -- a trigger's session --------------------------------------------------------
    def history(self, symbol: str, day: date, feed: str, sessions: int = 20) -> tuple[list[dict], dict]:
        """Five-minute bars of the ``sessions`` sessions before ``day`` and
        each one's open (relative volume), cached per symbol and day."""
        key = (symbol, day, feed)
        if key not in self._history_cache:
            open_ = self.session_open(day)
            start = open_ - timedelta(days=int(sessions * 1.6) + 5)
            rows = self.bars_many([symbol], "5Min", start, open_, feed).get(symbol, [])
            opens = {d: self.session_open(d) for d in {planner._ts(b["t"]).astimezone(NY).date() for b in rows}}
            self._history_cache[key] = (rows, opens)
        return self._history_cache[key]

    def session(self, symbol: str, day: date, today: list[dict], daily: list[dict], *, history_feed: str,
                or_minutes: int, relvol_sessions: int = 20) -> planner.Session:
        open_ = self.session_open(day)
        row = planner.row_from_daily(symbol, daily, day)
        history, opens = self.history(symbol, day, history_feed, relvol_sessions)
        bars = [b for b in today if planner._ts(b["t"]) >= open_]

        def relvol(as_of: datetime) -> Optional[Decimal]:
            return _relative_volume([b for b in bars if planner._ts(b["t"]) + timedelta(minutes=1) <= as_of],
                                    history, open_, as_of, opens, relvol_sessions)
        return planner.Session(bars=bars, open=open_, prior_close=row.close, prior_high=row.prior_high,
                               prior_low=row.prior_low, sma20=row.sma20, atr=row.atr, or_minutes=or_minutes,
                               rel_volume=relvol)


def intraday_figures(bars: list[dict], open_: datetime) -> dict:
    """At a re-plan: the move from today's open and against VWAP so far."""
    bars = [b for b in bars if planner._ts(b["t"]) >= open_]
    if not bars:
        return {}
    first, last = planner._d(bars[0]["o"]), planner._d(bars[-1]["c"])
    volume = sum((planner._d(b.get("v")) or Decimal(0)) for b in bars)
    weighted = sum(((planner._d(b.get("vw")) or planner._d(b["c"])) * (planner._d(b.get("v")) or Decimal(0)))
                   for b in bars)
    vwap = weighted / volume if volume > 0 else None
    return {"price": last, "from_open": last / first - 1 if first else None,
            "from_vwap": last / vwap - 1 if vwap else None}


def last_price_before(bars: list[dict], before: datetime) -> Optional[Decimal]:
    """The last close of a bar that ended by ``before`` (a pre-market gap)."""
    rows = [b for b in bars if planner._ts(b["t"]) + timedelta(minutes=1) <= before]
    return planner._d(rows[-1]["c"]) if rows else None
