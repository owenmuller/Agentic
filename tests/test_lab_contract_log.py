"""Human rulings 2026-12-29 (later). Item 2, logging only: every contract
check records each contract considered, the rule that turned it away, and its
bid, ask, spread, delta, open interest, volume and expiry; a weekly count by
rule is on the Friday report. Item 3: the same-day expiry window is counted in
trading days on the exchange calendar from a recorded date, on which all four
A/B tests split their trades; no floor moved."""
from __future__ import annotations

import inspect
import json
import random
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal as D
from types import SimpleNamespace

import datahealth
from execution.market_calendar import MarketCalendar
from execution.options_data import OptionQuote
from lab import arms_report, contract_log
from lab.account import Ledger
from lab.ai_trader import contract_cost, record_contract_check, select_contract
from lab.config import LabConfig

SHIPPED = LabConfig.load().ai_trader
START = date(2026, 12, 30)
OPTS = SHIPPED.options.model_copy(update={"intraday_dte_sessions_from": START})
NEW_YEAR = date(2027, 1, 1)


class Calendar:
    """Weekdays less the listed holidays; ``assumed`` as the real calendar marks an unread day."""

    def __init__(self, closed=(), assumed=False):
        self.closed, self.assumed = set(closed), assumed

    def session(self, day):
        if day.weekday() >= 5 or day in self.closed:
            return None
        return SimpleNamespace(day=day, assumed=self.assumed)


# -- item 3: the window ---------------------------------------------------------------------------

def test_the_shipped_config_records_the_date_and_leaves_every_floor_as_it_was():
    o = SHIPPED.options
    assert isinstance(o.intraday_dte_sessions_from, date)
    assert dict(o.dte) == {"intraday": [0, 2], "days": [7, 14], "weeks": [7, 45]} or \
        {k: tuple(v) for k, v in o.dte.items()} == {"intraday": (0, 2), "days": (7, 14), "weeks": (7, 45)}
    assert (o.delta_min, o.delta_max, o.target_delta) == (D("0.40"), D("0.70"), D("0.55"))
    assert (o.min_open_interest, o.max_spread_pct_of_mid, o.max_iv_percentile) == (100, D("0.15"), D("0.95"))


def test_the_same_day_window_counts_sessions_across_a_holiday_and_a_weekend():
    cal = Calendar(closed={NEW_YEAR})
    # Wed Dec 30: today, Thu Dec 31, then Mon Jan 4 (Fri Jan 1 is a holiday)
    assert contract_log.expiry_window("intraday", date(2026, 12, 30), OPTS, cal) == (
        date(2026, 12, 30), date(2027, 1, 4), "trading_days")
    # Thu Dec 31: the two sessions after it are Mon Jan 4 and Tue Jan 5
    assert contract_log.expiry_window("intraday", date(2026, 12, 31), OPTS, cal) == (
        date(2026, 12, 31), date(2027, 1, 5), "trading_days")
    # a Friday reaches the Tuesday; in calendar days it held one usable expiry
    assert contract_log.expiry_window("intraday", date(2027, 1, 8), OPTS, cal)[1] == date(2027, 1, 12)
    # a Monday with no holiday near it is the same window either way
    monday = date(2027, 1, 11)
    assert contract_log.expiry_window("intraday", monday, OPTS, cal)[:2] == (monday, monday + timedelta(days=2))


def test_an_early_close_day_is_one_session_on_the_real_calendar():
    def fetch(start, end):
        rows, day = [], start
        while day <= end:
            if day.weekday() < 5 and day != date(2026, 12, 25):
                rows.append({"date": day.isoformat(), "open": "09:30",
                             "close": "13:00" if day == date(2026, 12, 24) else "16:00"})
            day += timedelta(days=1)
        return rows

    cal = MarketCalendar(fetch, lambda: datetime(2026, 12, 24, 15, 0, tzinfo=timezone.utc))
    cfg = OPTS.model_copy(update={"intraday_dte_sessions_from": date(2026, 12, 1)})
    assert cal.session(date(2026, 12, 24)).early
    # Thu Dec 24 (closes 13:00), Christmas closed, the weekend: Mon Dec 28 and Tue Dec 29 are the next two
    assert contract_log.expiry_window("intraday", date(2026, 12, 24), cfg, cal) == (
        date(2026, 12, 24), date(2026, 12, 29), "trading_days")


def test_before_the_date_and_for_every_other_horizon_the_window_is_calendar_days():
    cal = Calendar(closed={NEW_YEAR})
    eve = date(2026, 12, 29)
    assert contract_log.expiry_window("intraday", eve, OPTS, cal) == (eve, eve + timedelta(days=2), "calendar_days")
    unset = OPTS.model_copy(update={"intraday_dte_sessions_from": None})
    day = date(2026, 12, 31)
    assert contract_log.expiry_window("intraday", day, unset, cal) == (day, date(2027, 1, 2), "calendar_days")
    assert contract_log.expiry_window("days", day, OPTS, cal) == (
        day + timedelta(days=7), day + timedelta(days=14), "calendar_days")
    assert contract_log.expiry_window("weeks", day, OPTS, cal) == (
        day + timedelta(days=7), day + timedelta(days=45), "calendar_days")


def test_a_calendar_that_cannot_be_read_gives_the_narrower_calendar_day_window():
    day = date(2026, 12, 31)
    by_calendar = (day, date(2027, 1, 2))
    assert contract_log.expiry_window("intraday", day, OPTS, Calendar(assumed=True)) == (
        *by_calendar, "calendar_days_fallback")
    assert contract_log.expiry_window("intraday", day, OPTS, None) == (*by_calendar, "calendar_days")
    # the real calendar after a failed read: every weekday is only ASSUMED a session

    def refused(start, end):
        raise RuntimeError("HTTP 500")

    datahealth.reset()
    datahealth.set_sink(lambda source, message, urgent: None)
    try:
        cal = MarketCalendar(refused, lambda: datetime(2026, 12, 31, 15, 0, tzinfo=timezone.utc))
        assert contract_log.expiry_window("intraday", day, OPTS, cal) == (*by_calendar, "calendar_days_fallback")
    finally:
        datahealth.set_sink(None)
        datahealth.reset()


# -- item 2: the explainer agrees with the selector -------------------------------------------------

def _quote(rnd, expiry, right, strike):
    ask = rnd.choice([None, D("0"), D("0.40"), D("1.20"), D("2.50"), D("4.10")])
    bid = None if ask is None or rnd.random() < 0.1 else max(D("0"), ask - rnd.choice([D("0.02"), D("0.10"), D("0.60")]))
    return OptionQuote(
        occ_symbol=f"X{expiry:%y%m%d}{right[0].upper()}{strike:05d}", underlying="X", right=right, expiration=expiry,
        strike=D(strike), bid=bid, ask=ask,
        delta=rnd.choice([None, D("0.20"), D("0.41"), D("0.50"), D("0.55"), D("0.62"), D("0.80")]),
        implied_volatility=rnd.choice([None, D("0.20"), D("0.35"), D("0.90")]),
        open_interest=rnd.choice([0, 50, 100, 400, 5000]), volume=rnd.choice([None, 0, 12, 900]))


def _chain(rnd):
    today = date(2026, 12, 30)
    return [_quote(rnd, today + timedelta(days=offset), right, strike)
            for offset in rnd.sample(range(0, 6), rnd.randint(1, 3))
            for right in ("call", "put") for strike in rnd.sample(range(90, 111), rnd.randint(1, 6))]


def _clears(q, cfg):
    """The selector's own candidate test, restated from ``select_contract``."""
    return (q.delta is not None and cfg.delta_min <= abs(q.delta) <= cfg.delta_max
            and q.open_interest >= cfg.min_open_interest and q.ask is not None and q.ask > 0
            and q.spread_pct is not None and q.spread_pct <= cfg.max_spread_pct_of_mid)


def test_the_explainer_gives_the_selectors_answer_on_every_contract_of_many_chains():
    rnd, buffer = random.Random(20261229), D("0.002")
    seen = set()
    for _ in range(600):
        chain, right = _chain(rnd), rnd.choice(["call", "put"])
        budget = rnd.choice([None, None, D("60"), D("150"), D("300")])
        pick, why = select_contract(chain, right, date(2026, 12, 30), OPTS, budget=budget, buffer=buffer)
        rows = contract_log.explain(chain, right, OPTS, pick=pick, why=why, budget=budget,
                                    cost=lambda q: contract_cost(q, buffer))
        by_occ = {q.occ_symbol: q for q in chain}
        assert len(rows) == sum(1 for q in chain if q.right == right)
        for row in rows:
            q = by_occ[row["occ"]]
            failed_floor = row["result"] in ("no_delta", "delta", "open_interest", "no_quote", "spread")
            assert failed_floor == (not _clears(q, OPTS))
            if row["result"] == "budget":
                assert budget is not None and contract_cost(q, buffer) > budget
            assert row["volume"] == q.volume and row["expiry"] == q.expiration.isoformat()
        picked = [r for r in rows if r["result"] == "picked"]
        blocked = [r for r in rows if r["result"] in ("iv_percentile", "no_iv")]
        cleared = [r for r in rows if r["result"] in ("passed_not_nearest", "passed_later_expiry")]
        found = contract_log.summary(rows, OPTS, chain_read=True)
        if pick is not None:
            assert [r["occ"] for r in picked] == [pick.occ_symbol] and not blocked and found["reason"] == "picked"
            assert all(r["expiry"] >= pick.expiration.isoformat() for r in cleared)
            seen.add("picked")
        elif "implied volatility" in why or "IV at the" in why:
            assert not picked and len(blocked) == 1 and blocked[0]["occ"] in why
            assert blocked[0]["result"] == ("no_iv" if "carries no implied volatility" in why else "iv_percentile")
            seen.add(blocked[0]["result"])
        elif "premium budget" in why:
            assert not picked and not blocked and not cleared and any(r["result"] == "budget" for r in rows)
            seen.add("budget")
        else:
            assert "clears delta, open-interest and spread floors" in why
            assert not picked and not blocked and not cleared and not any(r["result"] == "budget" for r in rows)
            seen.add("floors")
        assert sum(found["by_result"].values()) == found["considered"] == len(rows)
    assert seen >= {"picked", "no_iv", "budget", "floors"}       # each outcome was exercised (the IV ceiling: below)


def test_the_selector_is_untouched_and_never_reads_the_log():
    source = inspect.getsource(select_contract)
    assert "contract_log" not in source and "record_contract_check" not in source and "volume" not in source
    # no volume rule exists: the explainer names none either
    assert not any("volume" in rule for rule in contract_log.REJECTIONS)


def _q(delta, bid, ask, *, oi=1000, expiry=date(2026, 12, 31), strike=100, volume=250, iv="0.30", right="put",
       volume_day=date(2026, 12, 30)):
    return OptionQuote(occ_symbol=f"TLT{expiry:%y%m%d}{right[0].upper()}{strike:05d}", underlying="TLT", right=right,
                       expiration=expiry, strike=D(strike), bid=None if bid is None else D(str(bid)),
                       ask=None if ask is None else D(str(ask)), delta=None if delta is None else D(str(delta)),
                       implied_volatility=None if iv is None else D(iv), open_interest=oi, volume=volume,
                       volume_day=volume_day if volume is not None else None)


def test_a_check_that_finds_nothing_names_what_happened_to_the_contract_nearest_the_target():
    # one day to expiry: the strikes sit on either side of the delta band (the 12-23 TLT case)
    chain = [_q(-0.85, "1.10", "1.14", strike=88), _q(-0.22, "0.10", "0.12", strike=87),
             _q(None, "0.01", "0.03", strike=80)]
    pick, why = select_contract(chain, "put", date(2026, 12, 30), OPTS)
    rows = contract_log.explain(chain, "put", OPTS, pick=pick, why=why)
    found = contract_log.summary(rows, OPTS)
    assert pick is None and found["reason"] == "delta" and found["nearest"]["occ"] == chain[0].occ_symbol
    assert found["by_result"] == {"delta": 2, "no_delta": 1} and found["considered"] == 3
    assert found["nearest"]["bid"] == "1.10" and found["nearest"]["ask"] == "1.14" and found["nearest"]["volume"] == 250
    # nothing served, and a chain with no contract of the right in the window
    assert contract_log.summary([], OPTS, chain_read=False)["reason"] == "no_chain"
    assert contract_log.summary([], OPTS, chain_read=True)["reason"] == "no_contracts_in_window"
    # thin and wide contracts are named by their own rule
    thin = [_q(-0.55, 1.00, 1.04, oi=40)]
    wide = [_q(-0.55, 0.60, 1.40)]
    one_sided = [_q(-0.55, None, 1.40)]
    for chain, rule in ((thin, "open_interest"), (wide, "spread"), (one_sided, "no_quote")):
        rows = contract_log.explain(chain, "put", OPTS, pick=None, why="")
        assert contract_log.summary(rows, OPTS)["reason"] == rule



def test_a_pick_over_the_implied_volatility_ceiling_is_named_by_that_rule():
    # 30 contracts outside the delta band at 20% volatility, and the one that clears the floors at 90%
    chain = [_q(-0.20, "0.10", "0.12", strike=60 + i, iv="0.20") for i in range(30)]
    chain.append(_q(-0.55, "1.00", "1.04", strike=95, iv="0.90"))
    pick, why = select_contract(chain, "put", date(2026, 12, 30), OPTS)
    assert pick is None and "IV at the 97% percentile" in why
    rows = contract_log.explain(chain, "put", OPTS, pick=pick, why=why)
    found = contract_log.summary(rows, OPTS)
    assert found["reason"] == "iv_percentile" and found["by_result"] == {"delta": 30, "iv_percentile": 1}
    # and a pick with no implied volatility served
    bare = [_q(-0.55, "1.00", "1.04", strike=95, iv=None)]
    pick, why = select_contract(bare, "put", date(2026, 12, 30), OPTS)
    assert pick is None and contract_log.summary(contract_log.explain(bare, "put", OPTS, pick=pick, why=why),
                                                 OPTS)["reason"] == "no_iv"

# -- the record ----------------------------------------------------------------------------------

def _ledger(tmp_path):
    return Ledger(tmp_path / "ledger.jsonl", lambda: datetime(2026, 12, 30, 15, 0, tzinfo=timezone.utc))


def test_one_check_writes_a_summary_row_and_every_contract_beside_the_ledger(tmp_path):
    ledger = _ledger(tmp_path)
    chain = [_q(-0.55, "1.00", "1.04", strike=88, volume=310), _q(-0.45, "0.60", "0.63", strike=87, volume=None),
             _q(-0.20, "0.10", "0.12", strike=85), _q(0.55, "1.00", "1.04", strike=88, right="call")]
    pick, why = select_contract(chain, "put", date(2026, 12, 30), OPTS)
    window = (date(2026, 12, 30), date(2027, 1, 4), "trading_days")
    record_contract_check(ledger, SHIPPED, "entry", symbol="TLT", right="put", horizon="intraday", chain=chain,
                          pick=pick, why=why, window=window, pid="p1", tid="t1")
    (row,) = ledger.events(["contract_check"])
    assert (row["stage"], row["symbol"], row["right"], row["horizon"], row["outcome"]) == (
        "entry", "TLT", "put", "intraday", "picked")
    assert row["window"] == ["2026-12-30", "2027-01-04"] and row["window_basis"] == "trading_days"
    assert row["pick"] == chain[0].occ_symbol and row["reason"] == "picked" and row["considered"] == 3
    assert row["by_result"] == {"picked": 1, "passed_not_nearest": 1, "delta": 1}
    assert (row["pid"], row["tid"]) == ("p1", "t1")
    (line,) = (tmp_path / contract_log.DETAIL_FILE).read_text(encoding="utf-8").splitlines()
    detail = json.loads(line)
    assert detail["at"] == row["at"] and detail["columns"] == list(contract_log.COLUMNS)
    contracts = [dict(zip(detail["columns"], c)) for c in detail["contracts"]]
    assert len(contracts) == 3                                  # every put in the window, never the call
    first = next(c for c in contracts if c["occ"] == chain[0].occ_symbol)
    assert first == {"occ": chain[0].occ_symbol, "expiry": "2026-12-31", "strike": "88", "bid": "1.00", "ask": "1.04",
                     "spread": str(round(chain[0].spread_pct, 4)), "delta": "-0.55", "open_interest": 1000,
                     "volume": 310, "volume_day": "2026-12-30", "iv": "0.30", "result": "picked"}
    assert {c["result"] for c in contracts} == {"picked", "passed_not_nearest", "delta"}
    assert next(c for c in contracts if c["strike"] == "87")["volume"] is None       # not served: null, never 0


def test_a_check_with_no_chain_is_recorded_and_a_failed_log_never_stops_the_check(tmp_path):
    ledger = _ledger(tmp_path)
    window = (date(2026, 12, 30), date(2027, 1, 1), "calendar_days_fallback")
    record_contract_check(ledger, SHIPPED, "arming", symbol="XLF", right="put", horizon="intraday", chain=None,
                          pick=None, why="no chain data", window=window)
    (row,) = ledger.events(["contract_check"])
    assert (row["outcome"], row["reason"], row["considered"], row["why"]) == ("none", "no_chain", 0, "no chain data")

    reports = []
    datahealth.reset()
    datahealth.set_sink(lambda source, message, urgent: reports.append((source, message)))
    try:
        def broken(event, **fields):
            raise OSError("disk full")

        record_contract_check(SimpleNamespace(append=broken), SHIPPED, "entry", symbol="XLF", right="put",
                              horizon="intraday", chain=None, pick=None, why="no chain data", window=window)
    finally:
        datahealth.set_sink(None)
        datahealth.reset()
    assert len(reports) == 1 and reports[0][0] == "AI trader contract log" and "could not be logged" in reports[0][1]


def test_the_snapshots_daily_volume_is_read_when_served_and_left_empty_when_not():
    from execution.options_data import _bar_day, _int_or_none

    assert _int_or_none(1234) == 1234 and _int_or_none("57") == 57 and _int_or_none(12.0) == 12
    assert _int_or_none(None) is None and _int_or_none("n/a") is None
    bare = OptionQuote(occ_symbol="X", underlying="X", right="call", expiration=START, strike=D("1"))
    assert bare.volume is None and bare.volume_day is None
    # the snapshot's daily bar is the LAST traded day, not always today: its own day is kept beside the volume
    assert _bar_day("2026-12-28T05:00:00Z") == date(2026, 12, 28) and _bar_day("2026-07-01T04:00:00Z") == date(2026, 7, 1)
    assert _bar_day(None) is None and _bar_day("yesterday") is None


# -- the weekly count by rule (the Friday report) ----------------------------------------------------

def _check(day, hour, reason, by_result, considered):
    return dict(event="contract_check", at=f"2026-12-{day:02d}T{hour}:30:00+00:00", reason=reason,
                by_result=by_result, considered=considered)


def test_the_friday_report_counts_checks_and_contracts_by_rule_week_by_week():
    events = [
        _check(21, 15, "delta", {"delta": 6, "no_delta": 2}, 8),
        _check(23, 15, "open_interest", {"open_interest": 3, "delta": 9, "spread": 1}, 13),
        _check(23, 16, "picked", {"picked": 1, "passed_not_nearest": 2, "delta": 4}, 7),
        _check(30, 15, "no_chain", {}, 0),
        _check(30, 16, "picked", {"picked": 1, "budget": 2}, 3),
        dict(event="position_opened", at="2026-12-30T15:30:00+00:00"),
    ]
    table = contract_log.weekly(events, date(2027, 1, 1))
    assert sorted(table) == [date(2026, 12, 7), date(2026, 12, 14), date(2026, 12, 21), date(2026, 12, 28)]
    last, this = table[date(2026, 12, 21)], table[date(2026, 12, 28)]
    assert (last["checks"], last["picked"], last["considered"]) == (3, 1, 28)
    assert last["none"] == {"delta": 1, "open_interest": 1}
    assert last["contracts"] == {"delta": 19, "no_delta": 2, "open_interest": 3, "spread": 1}
    assert (this["checks"], this["picked"], this["none"], this["contracts"]) == (2, 1, {"no_chain": 1}, {"budget": 2})
    block = contract_log.lines(table, START)
    assert block[0].startswith("OPTION CONTRACT CHECKS BY RULE")
    assert "  week of 2026-12-07: no checks logged" in block
    assert "  week of 2026-12-21: 3 checks, 1 found a contract, 2 found none" in block
    assert any("delta outside the band 1, open interest under the floor 1" in line for line in block)
    assert any("contracts turned away, of 28 considered: no delta served 2, delta outside the band 19, open interest "
               "under the floor 3, spread over the limit 1" in line for line in block)
    assert any("No volume rule exists; volume is recorded only." in line for line in block)
    assert any("counted in trading days from 2026-12-30" in line for line in block)
    assert contract_log.card_line(table) == ("this week 2 checks, 1 found a contract, 1 found none (no chain data 1); "
                                             "contracts turned away: over the premium budget 2")
    assert contract_log.card_line(contract_log.weekly([], date(2027, 1, 1))) == "this week no contract checks logged"


def test_the_board_carries_the_block_and_the_friday_card_its_line():
    from lab import reports, scoreboard

    assert "contract_lines" in scoreboard.Board.__dataclass_fields__
    assert "contract_card" in scoreboard.Board.__dataclass_fields__
    assert "Option contract checks" in inspect.getsource(reports)


# -- item 3: the four A/B tests split on the date --------------------------------------------------

def _opened(day, pid, sides=None, month=12, **extra):
    return dict(event="position_opened", at=f"{2026 if month == 12 else 2027}-{month:02d}-{day:02d}T15:30:00+00:00",
                pid=pid, arms=sides, **extra)


def _filled(events, skip=()):
    """The events with each position's entry fill: only a filled order counts as opened (human ruling
    2026-12-30, item 3)."""
    return list(events) + [dict(event="settled", side="buy", pid=e["pid"], filled_qty="1", avg_price="1")
                           for e in events if e.get("event") == "position_opened" and e["pid"] not in skip]


def test_every_test_counts_its_trades_before_the_date_and_from_it_on():
    sides = {"single_stock_bar": "on", "rules_first": "off", "fast_market_call": "on"}
    events = [
        _opened(23, "a", sides), _opened(28, "b", sides), _opened(29, "c", {"single_stock_bar": "off"}),
        _opened(30, "d", sides), _opened(31, "e", sides), _opened(4, "f", sides, month=1),
        _opened(22, "untagged"),
        # the past-cases test, restated from its own rows
        dict(event="trigger_armed", at="2026-12-29T14:00:00+00:00", tid="t1", cases_arm="cases"),
        dict(event="trigger_armed", at="2026-12-30T14:00:00+00:00", tid="t2", cases_arm="control"),
        dict(event="position_opened", at="2026-12-29T15:00:00+00:00", pid="g", trigger_id="t1"),
        dict(event="position_opened", at="2026-12-30T15:00:00+00:00", pid="h", trigger_id="t2"),
    ]
    results = {"a": 0.5, "b": None, "c": -1.0, "d": 1.5, "e": -1.0, "g": 0.25, "h": -0.5}     # f is still open
    per = arms_report.periods(_filled(events), results, START)
    per.update(arms_report.periods(arms_report.past_cases_rows(_filled(events)), results, START))
    assert set(per) == {"single_stock_bar", "rules_first", "fast_market_call", "past_cases"}        # all four
    bar = per["single_stock_bar"]
    assert (bar["before"]["on"].opened, bar["before"]["on"].closed, bar["before"]["on"].measured) == (2, 2, 1)
    assert (bar["before"]["off"].opened, bar["before"]["off"].mean_r) == (1, -1.0)
    assert (bar["after"]["on"].opened, bar["after"]["on"].closed, bar["after"]["on"].mean_r) == (3, 2, 0.25)
    assert bar["after"]["off"].opened == 0
    assert per["rules_first"]["after"]["off"].closed == 2 and per["rules_first"]["after"]["on"].opened == 0
    assert per["past_cases"]["before"]["on"].closed == 1 and per["past_cases"]["after"]["off"].closed == 1
    # the date itself is "from it on"
    assert per["past_cases"]["after"]["off"].values == [-0.5]


def test_the_split_is_counts_only_until_a_period_has_20_closed_trades_a_side():
    from dashboard import plain

    sides_on, sides_off = {"rules_first": "on"}, {"rules_first": "off"}
    events = [_opened(23, "a", sides_on), _opened(28, "b", sides_off)]
    results = {"a": 0.5, "b": -1.0}
    per = arms_report.periods(_filled(events), results, START)
    # nothing has opened from the date on: nothing to split yet, and no sentence
    assert arms_report.period_words(per["rules_first"], START) == ""
    assert arms_report.period_words(None, START) == "" and arms_report.period_words(per["rules_first"], None) == ""
    events += [_opened(30, "c", sides_on), _opened(31, "d", sides_off)]
    results.update(c=2.0, d=-1.0)
    per = arms_report.periods(_filled(events), results, START)
    text = arms_report.period_words(per["rules_first"], START)
    assert text == (" From December 30, 2026 the expiry window for same-day option trades is counted in trading days, "
                    "so this test's trades are also counted before and since that day. With the change: 1 closed "
                    "trade before and 1 since. Without it: 1 before and 1 since.")
    assert not any(word in text for word in ("earned", "lost", "on average", "95%", "gap", "¢"))
    assert plain.code_speak(text) == []
    # twenty a side since the date: that period's gap with its range, the other still counts only
    for i in range(25):
        events += [_opened(4 + i % 20, f"on{i}", sides_on, month=1), _opened(4 + i % 20, f"off{i}", sides_off, month=1)]
        results[f"on{i}"], results[f"off{i}"] = (1.0 if i % 2 else -0.5), (0.2 if i % 3 else -1.0)
    per = arms_report.periods(_filled(events), results, START)
    text = arms_report.period_words(per["rules_first"], START)
    assert "Since that day the gap is" in text and "95% range" in text and "Before that day the gap" not in text
    assert plain.code_speak(text) == []


def test_the_report_the_card_and_the_feed_row_carry_the_split():
    sides_on, sides_off = {"rules_first": "on"}, {"rules_first": "off"}
    events = [dict(event="plan_pass", at="2026-12-23T14:30:00+00:00", arms=sides_on, watchlist=[]),
              dict(event="plan_pass", at="2026-12-30T14:30:00+00:00", arms=sides_off, watchlist=[]),
              _opened(23, "a", sides_on), _opened(30, "b", sides_off)]
    results = {"a": 0.5, "b": -1.0}
    found = arms_report.report(_filled(events), results, names=("rules_first",))
    per = arms_report.periods(_filled(events), results, START)
    block = arms_report.lines(found, None, per, START)
    assert ("  same-day option window in trading days from 2026-12-30: before, on 1 opened / 1 closed, off 0 opened / "
            "0 closed; from it on, on 0 opened / 0 closed, off 1 opened / 1 closed") in block
    assert "counted before and since that day" in arms_report.card_line(found, None, per, START)
    (row,) = arms_report.as_dicts(found, None, per=per, split=START)
    assert row["split"]["date"] == "2026-12-30" and row["words"].endswith("Without it: 0 before and 1 since.")
    # the figures are kept in the row, unshown
    assert row["split"]["periods"]["before"]["on"]["mean_r"] == 0.5
    assert row["split"]["periods"]["after"]["off"]["values"] == [-1.0]
    # without a date nothing changes: the same lines, card and row as before
    plain_block = arms_report.lines(found)
    assert not any("same-day option window" in line for line in plain_block)
    assert "split" not in arms_report.as_dicts(found)[0]
    assert "counted before and since" not in arms_report.card_line(found)
    # a test with no trade yet still shows its row of zeros on the scoreboard
    assert any("before, on 0 opened / 0 closed" in line for line in arms_report.lines(found, None, {}, START))


def test_an_order_that_never_filled_is_not_counted_as_opened():
    """Human ruling 2026-12-30, item 3. Origin: on 2026-12-30 a TLT put order was placed and cancelled unfilled
    (``position_opened``, a ``settled`` row with nothing filled, then ``entry_unfilled``) beside one LRCX put that
    filled, and the split showed 2 opened."""
    sides = {"fast_market_call": "on", "rules_first": "on", "single_stock_bar": "off"}
    events = [
        dict(event="plan_pass", at="2026-12-30T13:47:00+00:00", arms=sides, watchlist=[]),
        dict(event="trigger_armed", at="2026-12-30T13:47:01+00:00", tid="t1", cases_arm="control", arms=sides),
        dict(event="trigger_armed", at="2026-12-30T13:47:02+00:00", tid="t2", cases_arm="control", arms=sides),
        _opened(30, "tlt", sides, trigger_id="t1"),
        dict(event="settled", side="buy", pid="tlt", filled_qty="0", avg_price="0", status="canceled"),
        dict(event="position_closed", at="2026-12-30T14:49:35+00:00", pid="tlt", reason="entry_unfilled"),
        _opened(30, "lrcx", sides, trigger_id="t2"),
        dict(event="settled", side="buy", pid="lrcx", filled_qty="2", avg_price="7.2"),
        # an entry still working has no fill yet: not opened until it has one
        _opened(30, "working", sides, trigger_id="t2"),
    ]
    assert arms_report.filled(events) == {"lrcx"}
    per = arms_report.periods(events, {}, START)
    assert per["fast_market_call"]["after"]["on"].opened == 1
    assert arms_report.report(events, {}, names=("fast_market_call",))["fast_market_call"]["on"].opened == 1
    assert arms_report.overlap(events, {}).alone.opened == 1
    # the past-cases test reads the same fills through its restated rows
    restated = arms_report.past_cases_rows(events)
    assert arms_report.periods(restated, {}, START)["past_cases"]["after"]["off"].opened == 1
    assert arms_report.report(restated, {}, names=("past_cases",))["past_cases"]["off"].opened == 1
    # a sell fill, or a fill with no position, opens nothing
    assert arms_report.filled([dict(event="settled", side="sell", pid="x", filled_qty="1"),
                               dict(event="settled", side="buy", filled_qty="1"),
                               dict(event="settled", side="buy", pid="y", filled_qty="")]) == set()
