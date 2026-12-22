"""The balance-sheet flag on past years (human ruling 2026-12-21, night):
analysis only, the pre-registered design in code."""
from __future__ import annotations

from array import array
from datetime import date, timedelta
from types import SimpleNamespace

import pytest

from orchestrator import balance_backtest as bt

NAN = float("nan")


def _calendar(start: date, count: int) -> list[str]:
    out, day = [], start
    while len(out) < count:
        if day.weekday() < 5:
            out.append(day.isoformat())
        day += timedelta(days=1)
    return out


def test_month_ends_are_each_months_last_session_and_never_an_unfinished_month():
    calendar = _calendar(date(2019, 11, 25), 60)  # late November 2019 into February 2020
    ends = [calendar[i] for i in bt.month_ends(calendar)]
    assert ends == ["2019-12-31", "2020-01-31"]  # November is before the first month; February is unfinished
    assert [calendar[i] for i in bt.month_ends(calendar, first="2019-11")][0] == "2019-11-29"


def test_a_company_that_stopped_trading_keeps_its_last_close():
    series = array("f", [10.0, 11.0, 12.0, NAN, NAN])
    ret, ended = bt.held(series, 0, 4)
    assert ret == pytest.approx(0.2) and ended is True
    assert bt.held(series, 0, 2) == (pytest.approx(0.2), False)
    assert bt.held(series, 3, 4) is None  # no close on the entry day


def _member(cik: int, status: str, symbol: str = "", sector: str = "shops", **extra) -> dict:
    return dict(key=f"K{cik}", symbol=symbol or f"S{cik}", cik=cik, sector=sector, status=status,
                flags=["debt_outran_revenue"] if status == "flagged" else [], fallback=False, stopped=False, **extra)


def _snap(as_of: str, index: int, statuses: dict) -> dict:
    return dict(as_of=as_of, index=index, members=[_member(cik, status) for cik, status in statuses.items()])


def test_the_first_snapshot_is_burn_in_and_a_run_counts_once():
    snaps = [_snap("2019-12-31", 0, {1: "flagged", 2: "clear"}),
             _snap("2020-01-31", 1, {1: "flagged", 2: "flagged"}),
             _snap("2020-02-28", 2, {2: "flagged"}),                 # 1 absent: breaks no run
             _snap("2020-03-31", 3, {1: "flagged", 2: "clear"}),
             _snap("2020-04-30", 4, {1: "clear", 2: "fetch_failed"}),
             _snap("2020-05-29", 5, {1: "flagged", 2: "flagged"})]
    found = [(e["as_of"], e["cik"]) for e in bt.episodes(snaps)]
    # company 1 was flagged from the burn-in month on: its first run starts no episode
    assert found == [("2020-01-31", 2), ("2020-05-29", 1), ("2020-05-29", 2)]


def _store(count: int = 140) -> SimpleNamespace:
    calendar = _calendar(date(2019, 12, 2), count)
    flat = array("f", [100.0] * count)
    up = array("f", [100.0 + i for i in range(count)])
    down = array("f", [200.0 - i for i in range(count)])
    return SimpleNamespace(calendar=calendar, adj={"K1": down, "K2": up, "K3": flat, "K4": flat},
                           spy=array("f", [300.0] * count), universe_version=2)


def test_an_episode_is_graded_against_the_not_flagged_companies_of_its_snapshot():
    store = _store()
    a = bt.month_ends(store.calendar)[1]  # 2020-01-31
    snaps = [_snap(store.calendar[bt.month_ends(store.calendar)[0]], bt.month_ends(store.calendar)[0],
                   {1: "clear", 2: "clear", 3: "clear"}),
             _snap(store.calendar[a], a, {1: "flagged", 2: "clear", 3: "partial", 4: "unmeasured"})]
    rows, lost = bt.graded(store, snaps)
    assert len(rows) == 1 and rows[0]["cik"] == 1
    at = rows[0]["at"]["20"]
    entry = a + 1
    own = (200.0 - (entry + 20)) / (200.0 - entry) - 1.0
    peers = (((100.0 + entry + 20) / (100.0 + entry) - 1.0) + 0.0) / 2  # company 4 is unmeasured: not a peer
    assert at["vs_peers"] == pytest.approx(own - peers, rel=1e-4) and at["vs_spy"] == pytest.approx(own, rel=1e-4)
    assert at["vs_sector"] == pytest.approx(own - peers, rel=1e-4) and at["ended_early"] is False
    assert lost["20"] == dict(pending=0, no_entry_price=0)


def test_a_horizon_not_reached_is_pending_never_a_short_window():
    store = _store(count=60)  # ends in February 2020: 20 sessions after January's end are not there
    ends = bt.month_ends(store.calendar)
    snaps = [_snap(store.calendar[ends[0]], ends[0], {1: "clear", 2: "clear"}),
             _snap(store.calendar[ends[1]], ends[1], {1: "flagged", 2: "clear"})]
    rows, lost = bt.graded(store, snaps)
    assert rows[0]["at"] == {} and lost["20"]["pending"] == 1 and lost["60"]["pending"] == 1


def test_the_interval_resamples_whole_months_and_is_repeatable():
    months = [f"2020-{m:02d}" for m in range(1, 13)]
    by_month = {month: [-0.03 + 0.005 * k, 0.0] for k, month in enumerate(months[::2])}
    pooled = sum(sum(v) for v in by_month.values()) / sum(len(v) for v in by_month.values())
    first = bt.block_interval(by_month, months)
    assert first == bt.block_interval(by_month, months) and first[0] < pooled < first[1]
    assert bt.block_interval({"2020-01": [0.1]}, months) is None        # one episode: no interval
    assert bt.block_interval(by_month, months[:2]) is None              # fewer months than a block


def test_the_reading_of_the_primary_measure_is_fixed():
    assert bt.verdict(dict(interval=[-0.04, -0.01])) == "flagged companies lagged"
    assert bt.verdict(dict(interval=[0.01, 0.03])) == "flagged companies led"
    assert bt.verdict(dict(interval=[-0.02, 0.01])) == "no evidence either way"
    assert bt.verdict(dict(interval=None)) == "too few episodes for an interval"


def test_the_analysis_and_its_lines_run_end_to_end():
    store = _store()
    ends = bt.month_ends(store.calendar)
    snaps = [_snap(store.calendar[ends[0]], ends[0], {1: "clear", 2: "clear", 3: "clear"}),
             _snap(store.calendar[ends[1]], ends[1], {1: "flagged", 2: "clear", 3: "partial"}),
             _snap(store.calendar[ends[2]], ends[2], {1: "flagged", 2: "flagged", 3: "clear"})]
    rep = bt.analyse(store, snaps)
    assert rep["primary"]["horizon"] == 60 and rep["primary"]["n"] == 2
    assert rep["quality"]["snapshots"] == 3 and rep["quality"]["episodes"] == 2
    assert rep["secondary"]["standing_20"]["n"] == 2  # months with both sides: January and February
    text = "\n".join(bt.lines(rep))
    assert "PRIMARY: newly flagged companies, 60 sessions" in text and "DATA QUALITY" in text
    assert "debt_outran_revenue, 60 sessions: n 2" in text


def test_the_ai_builders_cut_leaves_them_out_of_both_sides():
    store = _store()
    ends = bt.month_ends(store.calendar)
    first = _snap(store.calendar[ends[0]], ends[0], {1: "clear", 2: "clear", 3: "clear"})
    second = dict(as_of=store.calendar[ends[1]], index=ends[1], members=[
        _member(1, "flagged", symbol="NVDA"), _member(2, "clear", symbol="MSFT"), _member(3, "clear")])
    means = bt.peer_means(store, second, 20)
    assert means["lean"] == pytest.approx(0.0) and means["all"] > 0  # MSFT (rising) is out of the lean mean
    rep = bt.analyse(store, [first, second])
    assert rep["secondary"]["without_ai_builders"]["20"]["n"] == 0  # the one episode is a builder
    assert rep["secondary"]["sessions_20"]["n"] == 1


def test_snapshots_read_each_company_as_of_each_month_end(monkeypatch):
    from momentum import engine

    store = _store()
    store.segments = []
    seg = SimpleNamespace(key="K1", symbol="AAA", cik=1, sector=6, first=0, last=len(store.calendar) - 1,
                          fallback=None, shares=[])
    gone = SimpleNamespace(key="K2", symbol="BBB", cik=2, sector=6, first=0, last=50, fallback=None, shares=[])
    monkeypatch.setattr(engine, "universe", lambda s, t, size, price: [seg, gone])
    seen = []

    def facts_for(cik):
        seen.append(cik)
        return {} if cik == 1 else None  # no facts on record for 1; the fetch failed for 2

    snaps = bt.snapshots(store, facts_for, lambda text: None)
    assert seen == [1, 2]  # one fetch a company, however many snapshots
    assert [m["status"] for m in snaps[0]["members"]] == ["unmeasured", "fetch_failed"]  # a failure is never a reading
    assert snaps[0]["members"][1]["stopped"] is True and snaps[0]["members"][0]["stopped"] is False
