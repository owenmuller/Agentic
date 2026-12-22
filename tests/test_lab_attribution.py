"""Holding period and slippage against the plan (human request 2026-12-21,
item 5 of the AI trader improvement plan): report only."""
from __future__ import annotations

from datetime import date

from lab import attribution
from test_lab_review_shadows import at, opened, stamp


def _fill(pid, side, qty, price, modelled, when, reason="entry", mult=1):
    return dict(event="settled", pid=pid, side=side, filled_qty=str(qty), avg_price=str(price),
                modelled=str(modelled), multiplier=mult, reason=reason, at=stamp(when))


def _closed(pid, when):
    return dict(event="position_closed", pid=pid, at=stamp(when))


def _events():
    # entry 100, stop 98, 10 shares: $20 at risk each
    return [opened("a", "AAPL", at(16, "10:00"), nav="100000"),
            _fill("a", "buy", 10, 100.10, 100.00, at(16, "10:00")),
            _fill("a", "sell", 10, 97.50, 98.00, at(16, "11:00"), reason="stop"),
            _closed("a", at(16, "11:00")),
            opened("b", "MSFT", at(16, "10:00"), nav="100000"),
            _fill("b", "buy", 10, 100.00, 100.00, at(16, "10:00")),
            _fill("b", "sell", 10, 101.00, 101.00, at(17, "15:00"), reason="horizon_end"),
            _closed("b", at(17, "15:00")),
            opened("c", "XLE", at(16, "10:00"), instrument="etf", nav="100000"),
            _fill("c", "buy", 10, 100.00, 100.00, at(16, "10:00")),
            _fill("c", "sell", 10, 104.00, 104.00, at(20, "15:00"), reason="target"),
            _closed("c", at(20, "15:00")),
            opened("d", "NVDA", at(16, "10:00"), nav="100000")]     # still open: not counted


def test_trades_are_bucketed_by_sessions_held_and_measured_per_dollar_risked():
    trades = {t.pid: t for t in attribution.paper_trades(_events())}
    assert set(trades) == {"a", "b", "c"}
    assert trades["a"].held == "same day" and trades["b"].held == "one night" and trades["c"].held == "several days"
    assert round(trades["a"].r, 3) == round((97.5 - 100.1) * 10 / ((100.1 - 98) * 10), 3)
    cells = attribution.by_holding(trades.values())
    assert cells["several days"].n == 1 and round(cells["several days"].mean, 2) == 2.0


def test_slippage_is_each_fill_against_its_modelled_price_and_a_stop_fill_against_the_plan():
    a = {t.pid: t for t in attribution.paper_trades(_events())}["a"]
    risk = (100.10 - 98) * 10
    assert round(a.entry_cost, 4) == round(0.10 * 10 / risk, 4)          # paid 10c over the model: a cost
    assert round(a.exit_cost, 4) == round(0.50 * 10 / risk, 4)           # sold 50c under it
    assert round(a.stop_gap, 4) == round(0.50 * 10 / risk, 4)            # 50c past the plan's stop
    s = attribution.slippage(attribution.paper_trades(_events()))
    assert s["entry"].n == 3 and s["stop"].n == 1


def test_a_calendar_counts_sessions_and_without_one_weekdays_count():
    assert attribution.nights(date(2026, 11, 20), date(2026, 11, 23)) == 1          # Friday to Monday
    assert attribution.nights(date(2026, 11, 25), date(2026, 11, 27),
                              [date(2026, 11, 25), date(2026, 11, 27)]) == 1        # Thanksgiving closed
    assert attribution.nights(date(2026, 11, 25), date(2026, 11, 27)) == 2


def test_the_card_and_the_lines_say_it_per_dollar_risked():
    trades = attribution.paper_trades(_events())
    card = attribution.card_line(trades)
    assert card.startswith("per $1 risked by holding period: same day ") and "several days +$2.00 (1)" in card
    assert card.endswith("slippage per $1 risked: entry +2¢, exit +8¢")       # means over the 3 trades
    lines = attribution.lines(trades, [], "since each account began")
    assert lines[0].startswith("HOLDING PERIOD AND SLIPPAGE") and "live mirror: same day n 0" in lines[2]
    fig = attribution.figures(trades)
    assert fig["held"]["same day"]["n"] == 1 and fig["slippage"]["stop"]["n"] == 1
