"""The simple trend shadows (human request 2026-12-21, item 9): three
software-only books on fund trend rules, pre-registered and frozen; decided
before the open from the prior closes; never an order."""
from __future__ import annotations

import ast
import json
from datetime import date, timedelta
from pathlib import Path

import pytest

from dashboard import plain, simple
from orchestrator import simple_books as sb
from orchestrator import simple_shadows as ss

START = date(2026, 1, 1)
DAYS = [(START + timedelta(days=i)).isoformat() for i in range(420) if (START + timedelta(days=i)).weekday() < 5]
TODAY = DAYS[260]


def _series(rate: float, days=DAYS) -> dict[str, float]:
    return {d: 100.0 * (1 + rate) ** i for i, d in enumerate(days)}


def _prices(**rates) -> dict[str, dict[str, float]]:
    return {s: _series(rates.get(s, 0.0005)) for s in sb.SYMBOLS}


def test_the_sector_book_holds_the_three_strongest_funds_above_both_averages():
    prices = _prices(XLK=0.003, XLE=0.002, XLF=0.0015, XLV=0.001, XLU=-0.001)
    assert sb.sector_trend(prices, TODAY) == {"XLK": 0.333333, "XLE": 0.333333, "XLF": 0.333333}
    falling = _prices(**{s: -0.001 for s in sb.SECTORS})
    falling["XLK"] = _series(0.002)
    assert sb.sector_trend(falling, TODAY) == {"XLK": 0.333333, "BIL": 0.666667}     # unfilled thirds hold cash


def test_the_defensive_book_holds_each_fund_only_while_it_is_above_both_averages():
    assert sb.defensive_trend(_prices(TLT=-0.001, GLD=0.001, IEF=0.001), TODAY) == {
        "GLD": 0.333333, "IEF": 0.333333, "BIL": 0.333333}
    assert sb.defensive_trend(_prices(TLT=-0.001, GLD=-0.001, IEF=-0.001), TODAY) == {"BIL": 1.0}


def test_the_index_book_follows_the_10_day_average_against_the_20_day():
    assert sb.index_trend(_prices(SPY=0.001, QQQ=-0.001), TODAY) == {"SPY": 0.5, "BIL": 0.5}
    assert sb.index_trend(_prices(SPY=0.001, QQQ=0.001), TODAY) == {"SPY": 0.5, "QQQ": 0.5}


def test_a_decision_reads_only_closes_before_its_day():
    prices = _prices(SPY=0.001, QQQ=0.001)
    crashed = {s: dict(v) for s, v in prices.items()}
    for d in DAYS[260:]:
        crashed["SPY"][d] = 1.0                        # today and after: never seen by today's decision
    assert sb.index_trend(crashed, TODAY) == sb.index_trend(prices, TODAY)


def test_monthly_books_decide_at_the_first_session_of_a_month_and_the_daily_book_every_session():
    books = {n: {"started": "2026-12-22", "checked": "2026-12-30", "schedule": [["2026-12-22", {"BIL": 1.0}]]}
             for n in sb.BOOKS}
    sessions = ["2026-12-30", "2026-12-31", "2027-01-04", "2027-01-05"]
    assert ss.due(books, "2026-12-31", sessions) == ["index_trend"]
    assert ss.due(books, "2027-01-04", sessions) == list(sb.BOOKS)
    assert ss.due({}, "2026-12-31", sessions) == list(sb.BOOKS)                 # a new book starts at once
    books["index_trend"]["checked"] = "2026-12-31"
    assert ss.due(books, "2026-12-31", sessions) == []                         # never redone


def test_the_step_decides_in_the_morning_writes_the_paths_and_adds_a_row_only_on_a_change(tmp_path):
    prices = _prices(SPY=0.001, QQQ=0.001, XLK=0.002)
    calls = []

    def bars(symbols, start, end):
        calls.append((tuple(symbols), start, end))
        return {s: {d: c for d, c in prices[s].items() if d <= end} for s in symbols}

    sessions = DAYS[255:270]
    log = []
    assert ss.step(tmp_path, bars, TODAY, sessions, log.append) == list(sb.BOOKS)
    books = json.loads((tmp_path / "books.json").read_text())
    assert books["index_trend"]["schedule"] == [[TODAY, {"SPY": 0.5, "QQQ": 0.5}]]
    assert set(calls[0][0]) == set(sb.SYMBOLS)
    nxt = DAYS[261]
    assert ss.step(tmp_path, bars, nxt, sessions, log.append) == []            # same signals: no new row
    books = json.loads((tmp_path / "books.json").read_text())
    assert len(books["index_trend"]["schedule"]) == 1 and books["index_trend"]["checked"] == nxt
    paths = json.loads((tmp_path / "paths.json").read_text())
    assert paths["index_trend"]["started"] == TODAY
    assert paths["index_trend"]["path"][TODAY] == pytest.approx(1 - 0.001)      # 10 bp on the way in
    assert paths["index_trend"]["path"][nxt] == pytest.approx((1 - 0.001) * 1.001, rel=1e-5)
    # an evening run decides nothing and still rewrites the paths
    before = (tmp_path / "books.json").read_text()
    assert ss.step(tmp_path, bars, DAYS[262], sessions, log.append, decide=False) == []
    assert (tmp_path / "books.json").read_text() == before


def test_missing_closes_decide_nothing_and_raise(tmp_path):
    prices = _prices()
    prices["XLRE"] = {d: 100.0 for d in DAYS[200:]}                             # too short a history

    with pytest.raises(RuntimeError, match="XLRE"):
        ss.step(tmp_path, lambda symbols, a, b: {s: prices[s] for s in symbols}, TODAY, DAYS[255:270], lambda m: None)
    assert not (tmp_path / "books.json").exists()


def test_the_rules_module_is_pure():
    tree = ast.parse(Path(sb.__file__).read_text(encoding="utf-8"))
    imported = {n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    imported |= {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    assert imported <= {"__future__", "typing"}


def test_the_dashboard_compares_each_book_with_the_market_in_plain_words():
    days = [date.fromisoformat(d) for d in DAYS[:60]]
    path = {d.isoformat(): 0.999 * (1.001 ** i) for i, d in enumerate(days)}
    series = {"spy": {d.isoformat(): 500 * (1.0005 ** i) * (1.01 if i % 2 else 0.99) for i, d in enumerate(days)},
              "momentum": {d.isoformat(): 100 * (1.002 ** i) for i, d in enumerate(days)},
              "ai": {d.isoformat(): 100000 - 50 * i + (300 if i % 3 else -300) for i, d in enumerate(days)}}
    rows = simple.figures({"index_trend": {"started": DAYS[0], "path": path}}, series)
    assert [r["name"] for r in rows] == ["index_trend"] and rows[0]["sessions"] == 59
    assert rows[0]["since"] == pytest.approx(0.999 * 1.001 ** 59 - 1) and rows[0]["ahead"] is True
    text = simple.sentence(rows[0])
    assert "S&P 500 and Nasdaq while rising: +6.0% since Jan 1, against the S&P 500's" in text
    assert text.endswith("For the risk it takes it is ahead of the S&P 500.") and plain.code_speak(text) == []
    young = simple.figures({"index_trend": {"started": DAYS[0], "path": dict(list(path.items())[:5])}}, series)
    assert young[0]["ahead"] is None and "Too early to judge" in simple.sentence(young[0])
    assert simple.closeness(0.82) == "closely (+0.82)" and simple.closeness(-0.4) == "partly (−0.40) opposite"
    assert simple.closeness(None) == "too early"
