"""Human ruling 2026-12-07: item 1, the pre-market branch falls back to SIP
and is "unknown" (carded, nothing armed on it) when neither feed has a trade;
item 2, an option trigger's one contract is priced against the premium budget
at arming: fits / the nearest strike or expiry that fits / the stock (calls) /
refused, each logged."""
from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal as D
from types import SimpleNamespace

from lab import planner
from lab.ai_trader import AiTrader, contract_cost, select_contract
from test_lab_planner import AI, CFG, DAY, OPEN, UNIVERSE, Clock, bars, engine, item

OPTS = AI.options
EXPIRY = DAY + timedelta(days=9)


def quote(delta, ask, *, expiry=EXPIRY, right="call", strike=None, oi=1000):
    strike = D(str(strike if strike is not None else 100 + (0.55 - delta) * 100))
    return SimpleNamespace(right=right, expiration=expiry, delta=D(str(delta)) * (1 if right == "call" else -1),
                           open_interest=oi, ask=D(str(ask)), bid=D(str(ask)) - D("0.05"), mid=D(str(ask)) - D("0.02"),
                           spread_pct=D("0.02"), implied_volatility=D("0.3"), multiplier=100, strike=strike,
                           occ_symbol=f"X{expiry:%y%m%d}{right[0].upper()}{strike}", underlying="AAPL")


CHAIN = [quote(0.55, 4.20), quote(0.48, 3.10), quote(0.42, 1.90), quote(0.30, 0.80)]   # 0.30 is under the delta floor


# -- the pick -------------------------------------------------------------------------

def test_without_a_budget_the_pick_is_unchanged_and_with_one_it_moves_to_the_nearest_strike_that_fits():
    pick, _ = select_contract(CHAIN, "call", DAY, OPTS)
    assert pick.delta == D("0.55")
    pick, _ = select_contract(CHAIN, "call", DAY, OPTS, budget=D("320"), buffer=D("0.002"))
    assert pick.delta == D("0.48") and contract_cost(pick, D("0.002")) <= D("320")
    pick, _ = select_contract(CHAIN, "call", DAY, OPTS, budget=D("200"), buffer=D("0.002"))
    assert pick.delta == D("0.42")                         # never under the 0.40 delta floor for a cheaper one


def test_the_next_expiry_is_tried_and_nothing_that_fits_says_so():
    later = [quote(0.45, 1.50, expiry=EXPIRY + timedelta(days=7))]
    pick, _ = select_contract(CHAIN[:1] + later, "call", DAY, OPTS, budget=D("200"), buffer=D("0"))
    assert pick.expiration == EXPIRY + timedelta(days=7)
    pick, why = select_contract(CHAIN, "call", DAY, OPTS, budget=D("100"), buffer=D("0"))
    assert pick is None and "fits the 100 premium budget" in why


def test_a_fired_trigger_buys_the_contract_that_fits_and_any_other_entry_keeps_the_old_pick():
    orders, rejected = [], []
    logged = []
    probe = SimpleNamespace(
        config=AI, chain=SimpleNamespace(chain_for=lambda *a, **k: CHAIN), _max_units=None,
        # the window's calendar and the ledger the contract-check log writes to (ruling 2026-12-29)
        calendar=None, account=SimpleNamespace(ledger=SimpleNamespace(
            append=lambda event, **fields: logged.append((event, fields)) or {})),
        _planner_tags={"entry_mode": "trigger"}, _reject=lambda plan, why: rejected.append(why),
        _open=lambda order, plan, limit, mid: orders.append(order) or "pid", _expiry_counterfactual=lambda *a: None)
    plan = dict(symbol="AAPL", instrument="call", horizon="days", confidence=60, pid="p1")
    assert AiTrader._enter_option(probe, dict(plan), {}, OPEN, D("200")) == "pid"
    assert orders[-1].strike == CHAIN[2].strike and orders[-1].contracts == 1
    probe._planner_tags = {}
    assert AiTrader._enter_option(probe, dict(plan), {}, OPEN, D("200")) is None
    assert "above the 200 premium budget" in rejected[-1]
    # both checks were logged, and the log changed neither pick
    assert [(e, f["stage"], f["outcome"]) for e, f in logged] == [
        ("contract_check", "entry", "picked"), ("contract_check", "entry", "picked")]
    assert logged[0][1]["pick"] == CHAIN[2].occ_symbol and logged[1][1]["pick"] == CHAIN[0].occ_symbol


# -- arming ---------------------------------------------------------------------------

def armed_with(tmp_path, chain, watchlist, *, nav=D("10000"), fail=False):
    clock = Clock(OPEN - timedelta(minutes=9))
    eng, trader, _ = engine(tmp_path, [100.0] * 5, clock)

    def chain_for(symbol, **window):
        if fail:
            raise RuntimeError("options feed down")
        return chain
    trader.chain = SimpleNamespace(chain_for=chain_for)
    trader.gate = SimpleNamespace(state=SimpleNamespace(nav=nav))
    plan = {"regime": {"trend": "trend_up", "risk": "risk_on", "reasoning": "r"}, "watchlist": watchlist}
    new = eng.apply(plan, clock.now, "morning", sorted(UNIVERSE), {}, [])
    ledger = trader.account.ledger
    return new, ledger.events(["option_affordability"]), ledger.events(["trigger_refused"])


def test_a_call_that_fits_arms_as_it_is(tmp_path):
    new, checks, _ = armed_with(tmp_path, CHAIN, [item(instrument="call")], nav=D("25000"))   # budget 500
    assert [t.instrument for t in new] == ["call"] and [c["outcome"] for c in checks] == ["fits"]


def test_a_call_over_the_budget_arms_on_the_nearest_strike_that_fits(tmp_path):
    new, checks, _ = armed_with(tmp_path, CHAIN, [item(instrument="call")])                    # budget 200
    assert [t.instrument for t in new] == ["call"]
    assert checks[0]["outcome"] == "alternative" and checks[0]["contract"] == CHAIN[2].occ_symbol
    assert checks[0]["native"] == CHAIN[0].occ_symbol and checks[0]["budget"] == "200.00"


def test_a_call_with_no_contract_that_fits_arms_as_the_stock_or_the_etf(tmp_path):
    new, checks, _ = armed_with(tmp_path, CHAIN, [item(instrument="call"), item(symbol="SPY", instrument="call")],
                                nav=D("5000"))                                                    # budget 100
    assert [(t.symbol, t.instrument, t.expressed_as) for t in new] == [
        ("AAPL", "stock", "stock_for_call"), ("SPY", "etf", "stock_for_call")]
    assert [c["outcome"] for c in checks] == ["stock", "stock"]


def test_a_put_with_no_contract_that_fits_is_refused_at_the_plan_with_its_reason(tmp_path):
    puts = [quote(0.55, 4.20, right="put"), quote(0.42, 1.90, right="put")]
    put = item(instrument="put", direction="down", contrarian=True, contrarian_reason="own downtrend")  # trend_up
    new, checks, refused = armed_with(tmp_path, puts, [put], nav=D("5000"))
    assert new == [] and checks[0]["outcome"] == "refused"
    assert "above the 100.00 premium budget" in refused[0]["reason"] and "no short sales" in refused[0]["reason"]


def test_a_failed_chain_read_arms_unchecked_and_the_fire_still_checks(tmp_path):
    new, checks, _ = armed_with(tmp_path, CHAIN, [item(instrument="call")], fail=True)
    assert [t.instrument for t in new] == ["call"] and checks[0]["outcome"] == "unchecked"


def test_stocks_are_not_priced_and_the_scoreboard_counts_the_outcomes(tmp_path):
    from lab.scoreboard import planner_lines

    new, checks, _ = armed_with(tmp_path, CHAIN, [item(), item(symbol="QQQ", instrument="call")], nav=D("5000"))
    assert [c["symbol"] for c in checks] == ["QQQ"]
    events = [{"event": "plan_pass", "at": checks[0]["at"], "cost_usd": "0.30"}] + checks
    lines, _, card = planner_lines(events, None)
    assert any("option premium at arming: 1 checked; stock 1" in line for line in lines)
    assert "1 as stock" in card


def test_the_stock_expression_rides_on_the_fire_tags(tmp_path):
    t = planner.Trigger(tid="T1", symbol="AAPL", instrument="stock", direction="up", setup="orb", level=None,
                        stop_pct=D("2"), target_pct=D("4"), horizon="days", expires="14:00", confidence=60,
                        theme="t", reasoning="r", invalidation="i", expressed_as="stock_for_call")
    assert planner.Trigger.from_dict(t.as_dict()).expressed_as == "stock_for_call"


# -- the pre-market branch --------------------------------------------------------------

class SipOnly:
    """IEX had nothing for QQQ or XLI; SIP has QQQ."""
    def __init__(self):
        self.asked = []

    def minutes(self, symbols, start, end, feed):
        self.asked.append((tuple(symbols), feed))
        early = datetime(2026, 12, 1, 8, 0, tzinfo=planner.NY)
        return {"QQQ": bars([99.0], start=early)} if feed == "sip" else {}


def test_sip_fills_a_missing_iex_branch_and_neither_leaves_it_unknown(tmp_path):
    clock = Clock(OPEN - timedelta(minutes=45))
    eng, trader, _ = engine(tmp_path, [100.0] * 5, clock)
    eng.data = SipOnly()
    rows = {s: planner.Row(s) for s in ("SPY", "QQQ", "XLI")}
    for row in rows.values():
        row.close = D("100")
    rows["SPY"].gap = D("-0.004")
    sources = eng.premarket_fallback(clock.now, rows, ["SPY", "QQQ", "XLI", "LLY"])
    assert sources == {"SPY": "iex", "QQQ": "sip", "XLI": "none", "LLY": "no daily bars"}
    assert eng.data.asked == [(("QQQ", "XLI"), "sip")]
    assert rows["QQQ"].gap == D("-0.01") and rows["XLI"].gap is None


def test_the_morning_arms_nothing_on_an_instrument_whose_branch_is_unknown(tmp_path):
    clock = Clock(OPEN - timedelta(minutes=45))
    eng, trader, _ = engine(tmp_path, [100.0] * 5, clock)
    items = [dict(item(symbol="QQQ", instrument="put", direction="down"), scenario_id="S1"),
             dict(item(symbol="QQQ", instrument="etf")),                       # added by the morning: still refused
             item()]
    kept = eng.without_unknown_branches(items, ["QQQ"], DAY)
    assert [i["symbol"] for i in kept] == ["AAPL"]
    refused = trader.account.ledger.events(["trigger_refused"])
    assert len(refused) == 2 and all("pre-market branch unknown for QQQ" in r["reason"] for r in refused)
    assert [r["tid"] for r in refused] == [f"{DAY:%m%d}-1", f"{DAY:%m%d}-2"]
