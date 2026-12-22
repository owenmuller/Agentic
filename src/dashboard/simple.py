"""The simple trend shadows on the dashboard (human request 2026-12-21, item
9): three software-only books on fund trend rules, each against the S&P 500
over the same days, with its return for the risk it took and how closely it
moves with the momentum rules and the AI trader. Pure over the paths the
momentum prep writes (``data/simple/paths.json``) and the feed's own series.
Nothing here is an input to anything: no prompt, engine or sizing reads it.

Return for the risk taken: the mean daily return over its day-to-day swing,
times the square root of 252 (a Sharpe ratio with no cash rate taken off),
shown from ``MIN_RISK`` daily returns. Moves-with: the correlation of daily
returns, shown from ``MIN_CORR`` days in common.
"""
from __future__ import annotations

import math
from datetime import date
from typing import Any, Optional

LABELS = {"sector_trend": "Strongest three sector funds",
          "defensive_trend": "Bonds and gold while rising",
          "index_trend": "S&P 500 and Nasdaq while rising"}
ORDER = ("sector_trend", "defensive_trend", "index_trend")
MIN_RISK = 20
MIN_CORR = 10


def _returns(series: dict[date, float]) -> dict[date, float]:
    days = sorted(series)
    return {b: series[b] / series[a] - 1 for a, b in zip(days, days[1:]) if series[a]}


def _risk_adjusted(returns: list[float]) -> Optional[float]:
    if len(returns) < MIN_RISK:
        return None
    mean = sum(returns) / len(returns)
    var = sum((r - mean) ** 2 for r in returns) / (len(returns) - 1)
    return None if var <= 0 else mean / math.sqrt(var) * math.sqrt(252)


def _corr(a: dict[date, float], b: dict[date, float]) -> tuple[Optional[float], int]:
    days = sorted(set(a) & set(b))
    if len(days) < MIN_CORR:
        return None, len(days)
    xs, ys = [a[d] for d in days], [b[d] for d in days]
    mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
    sx = math.sqrt(sum((x - mx) ** 2 for x in xs))
    sy = math.sqrt(sum((y - my) ** 2 for y in ys))
    if sx == 0 or sy == 0:
        return None, len(days)
    return sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / (sx * sy), len(days)


def _parse(series: Any) -> dict[date, float]:
    out = {}
    for k, v in (series or {}).items():
        try:
            out[date.fromisoformat(str(k))] = float(v)
        except (TypeError, ValueError):
            continue
    return out


def figures(paths: dict, series: dict) -> list[dict]:
    """One row a book: since its start, the S&P 500 over the same days, the
    return for the risk taken (its own and the S&P 500's), and how closely it
    moves with the momentum rules and the AI trader."""
    spy, momentum, ai = (_parse(series.get(k)) for k in ("spy", "momentum", "ai"))
    spy_r, mom_r, ai_r = _returns(spy), _returns(momentum), _returns(ai)
    rows = []
    for name in ORDER:
        book = paths.get(name) or {}
        path = _parse(book.get("path"))
        if not path:
            continue
        started = min(path)
        last = max(path)
        ret = _returns(path)
        spy_days = [d for d in sorted(spy) if started <= d <= last]
        spy_since = spy[spy_days[-1]] / spy[spy_days[0]] - 1 if len(spy_days) >= 2 else None
        mine = _risk_adjusted(list(ret.values()))
        market = _risk_adjusted([spy_r[d] for d in ret if d in spy_r])
        c_mom, n_mom = _corr(ret, mom_r)
        c_ai, n_ai = _corr(ret, ai_r)
        rows.append({"name": name, "label": LABELS.get(name, name), "started": started.isoformat(),
                     "sessions": len(ret), "since": path[last] - 1.0, "spy": spy_since,
                     "risk_adjusted": mine, "spy_risk_adjusted": market,
                     "ahead": None if mine is None or market is None else mine > market,
                     "with_momentum": c_mom, "with_ai": c_ai, "days_in_common": min(n_mom, n_ai)})
    return rows


def _pct(v: Optional[float]) -> str:
    return "n/a" if v is None else f"{v * 100:+.1f}%".replace("-", "−")


def _num(v: Optional[float]) -> str:
    return "too early" if v is None else f"{v:+.2f}".replace("-", "−")


def closeness(c: Optional[float]) -> str:
    """A correlation in words."""
    if c is None:
        return "too early"
    a = abs(c)
    word = "closely" if a >= 0.7 else "partly" if a >= 0.3 else "hardly"
    return f"{word} ({'+' if c >= 0 else '−'}{a:.2f})" + (" opposite" if c <= -0.3 else "")


def sentence(row: dict) -> str:
    """One plain sentence a book."""
    start = date.fromisoformat(row["started"])
    head = (f"{row['label']}: {_pct(row['since'])} since {start:%b} {start.day}, against the S&P 500's "
            f"{_pct(row['spy'])} over the same days.")
    if row["ahead"] is None:
        return head + f" Too early to judge the return for the risk it takes ({row['sessions']} days so far)."
    return head + (" For the risk it takes it is ahead of the S&P 500." if row["ahead"]
                   else " For the risk it takes it is behind the S&P 500.")
