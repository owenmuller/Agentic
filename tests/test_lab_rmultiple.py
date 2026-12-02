"""R-multiples (human ruling 2026-12-02): P&L divided by the dollars at risk at
entry, so options, stocks and funds are compared per unit of risk."""
from __future__ import annotations

import pytest

from lab import rmultiple


def _plan(instrument="stock", stop="95", nav="100000", **extra):
    return dict(event="position_opened", pid="p", symbol="X", instrument=instrument, stop=stop, nav=nav, **extra)


def _buy(qty, price, mult=1, pid="p"):
    return dict(event="settled", pid=pid, side="buy", filled_qty=str(qty), avg_price=str(price), multiplier=mult)


def test_a_stocks_risk_is_its_shares_times_the_distance_from_its_actual_fill_to_its_stop():
    risk = rmultiple.risk_at_entry(_plan(), [_buy(100, 100.5), _buy(50, 100.0)])
    assert risk.dollars == pytest.approx(100 * 5.5 + 50 * 5.0)
    assert risk.nav_share == pytest.approx(800 / 100000)


def test_an_options_risk_is_its_whole_premium():
    risk = rmultiple.risk_at_entry(_plan("call", stop="180"), [_buy(3, 6.40, mult=100)])
    assert risk.dollars == pytest.approx(1920)            # the underlying stop does not cap an option's loss
    assert rmultiple.r_of(-960, risk) == pytest.approx(-0.5)


def test_no_defined_risk_is_none_never_a_guess():
    assert rmultiple.risk_at_entry(_plan(stop="101"), [_buy(10, 100)]) is None      # filled through its stop
    assert rmultiple.risk_at_entry(_plan(stop=None), [_buy(10, 100)]) is None
    assert rmultiple.risk_at_entry(_plan(), [_buy(0, 100)]) is None
    assert rmultiple.risk_at_entry(_plan(nav=None), [_buy(10, 100)]).nav_share is None
    assert rmultiple.r_of(50, None) is None


def test_risks_read_the_ledger_entry_fills_only():
    events = [_plan(), _buy(100, 100), dict(_buy(100, 104), side="sell"),
              dict(event="settled", pid="p", side="buy", filled_qty="0", avg_price="0", multiplier=1)]
    assert rmultiple.risks(events)["p"].dollars == pytest.approx(500)


def test_the_summary_says_what_it_could_not_measure():
    assert rmultiple.summary([1.0, -0.5, None], [0.02, 0.01, None]) == (
        "mean +0.25R, total +0.50R over 2 (1 without a defined risk), 1.50% of NAV at risk a trade")
    assert rmultiple.summary([None]) == "R not measured"
