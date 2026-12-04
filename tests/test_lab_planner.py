"""PLAN AHEAD, STRIKE FAST (human ruling 2026-12-02): the planner's rules,
evaluated by code on fixed bars - the plan's validation, each playbook
trigger, anti-chase, and the engine's arming, firing, expiry and misses."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from lab import planner
from lab.account import Ledger
from lab.config import LabConfig
from lab.planner import NY, Trigger

AI = LabConfig.load().ai_trader
CFG = AI.planner.model_copy(update={"enabled": True})
DAY = date(2026, 12, 1)
OPEN = datetime(2026, 12, 1, 9, 30, tzinfo=NY)
UNIVERSE = {"SPY", "QQQ", "AAPL", "XLE"}


def item(**over):
    base = dict(symbol="AAPL", instrument="stock", direction="up", setup="orb", stop_pct=2, target_pct=4,
                horizon="days", expires="14:00", confidence=60, theme="software_internet", invalidation="x",
                reasoning="y")
    base.update(over)
    return base


TRENDS = {"AAPL": "up", "SPY": "up", "QQQ": "up", "XLE": "up", "GLD": "up", "SH": "down"}


def market(trend="range", risk="risk_on", trends=None):
    return planner.Market(trend=trend, risk=risk, trends=TRENDS if trends is None else trends,
                          defensive=frozenset(CFG.defensive), inverse=lambda s: s in {"SH", "PSQ"})


def check(it, *, now=None, trend="range", risk="risk_on", trends=None, outside_used=0, armed=(), plan="premarket"):
    return planner.validate(it, tid="T1", now=now or OPEN - timedelta(minutes=9), market=market(trend, risk, trends),
                            universe=UNIVERSE | {"GLD", "SH"}, cfg=CFG, ai=AI, outside_used=outside_used,
                            armed=armed, plan=plan, reference=D("100"))


# -- the plan's validation ------------------------------------------------------------

def test_a_good_trigger_arms_and_each_rule_refuses_what_it_should():
    v = check(item())
    assert v.ok and v.trigger.symbol == "AAPL" and v.trigger.reference == D("100")
    assert "direction" in check(item(instrument="put")).reason            # a put is down
    assert check(item(instrument="put", direction="down")).ok
    assert "playbook" in check(item(setup="news_reaction")).reason
    assert "level" in check(item(setup="trend_pullback")).reason           # needs sma20 or vwap
    assert check(item(setup="trend_pullback", level="sma20")).ok
    # its OWN trend (ruling 2026-12-02, later, item 2), not the market call
    assert "against AAPL's own trend (up)" in check(item(setup="trend_pullback", level="vwap", instrument="put",
                                                         direction="down")).reason
    assert "needs AAPL's own trend" in check(item(setup="trend_pullback", level="vwap"), trends={}).reason
    assert "above" in check(item(setup="failed_breakout", level="prior_low", instrument="put",
                                 direction="down")).reason                  # a failed breakout down uses a high
    assert check(item(setup="failed_breakout", level="or_low")).ok
    assert "reward:risk 1.50 below 2" in check(item(target_pct=3)).reason
    assert "stop 0.5% outside" in check(item(stop_pct=0.5, target_pct=4)).reason
    assert "confidence 40" in check(item(confidence=40)).reason
    assert "has passed" in check(item(expires="09:00")).reason
    assert check(item(horizon="intraday", expires="15:59")).trigger.expires == AI.no_intraday_entries_after


def test_the_market_regime_governs_equity_beta_and_a_contrarian_trigger_needs_its_reason():
    # ruling 2026-12-02, later, item 2
    assert "a long against the trend_down/risk_on regime" in check(item(), trend="trend_down").reason
    assert "a long against the range/risk_off regime" in check(item(), risk="risk_off").reason
    tagged = check(item(contrarian=True, contrarian_reason="oversold into a dated catalyst"), trend="trend_down")
    assert tagged.ok and tagged.trigger.contrarian and tagged.trigger.contrarian_reason.startswith("oversold")
    assert "no reason stated" in check(item(contrarian=True), trend="trend_down").reason
    assert "bearish position against the trend_up" in check(item(instrument="put", direction="down"),
                                                            trend="trend_up").reason
    assert "bearish position" in check(item(symbol="SH", instrument="etf"), trend="trend_up").reason    # inverse
    assert check(item(symbol="SH", instrument="etf"), trend="trend_down", risk="risk_off").ok         # aligned
    # defensive instruments follow their own trend only: a GLD pullback long under trend_down/risk_off
    assert check(item(symbol="GLD", instrument="etf", setup="trend_pullback", level="sma20"),
                 trend="trend_down", risk="risk_off").ok
    # a contrarian tag on an aligned trigger is dropped: it is not counted as contrarian
    assert check(item(contrarian=True, contrarian_reason="x"), trend="trend_up").trigger.contrarian is False


def test_own_trend_reads_price_against_both_averages():
    row = planner.Row("X", vs_sma20=D("0.01"), vs_sma50=D("0.02"))
    assert planner.own_trend(row) == "up"
    assert planner.own_trend(planner.Row("X", vs_sma20=D("-0.01"), vs_sma50=D("-0.02"))) == "down"
    assert planner.own_trend(planner.Row("X", vs_sma20=D("0.01"), vs_sma50=D("-0.02"))) is None
    assert planner.own_trend(planner.Row("X", vs_sma20=D("0.01"))) is None


def test_catalyst_positioning_is_before_the_catalyst_never_after():
    good = item(setup="catalyst_positioning", entry_time="15:00", expires="15:20", catalyst="earnings after the close",
                catalyst_date="2026-12-01")
    assert check(good).ok
    assert "has passed" in check(dict(good, catalyst_date="2026-11-30")).reason
    assert "entry_time" in check(dict(good, entry_time="09:35")).reason          # before the earliest trigger
    assert "named" in check(dict(good, catalyst="")).reason


def test_the_universe_admits_one_justified_outsider_a_day():
    assert "no justification" in check(item(symbol="ZZZZ")).reason
    assert check(item(symbol="ZZZZ", outside_universe="a dated FDA decision")).ok
    assert "exception is used" in check(item(symbol="ZZZZ", outside_universe="x"), outside_used=1).reason
    existing = check(item()).trigger
    assert "already has an armed trigger" in check(item(), armed=[existing]).reason


# -- the triggers on one-minute bars ---------------------------------------------------

def bars(prices, start=OPEN, volume=1000, highs=None, lows=None, opens=None):
    out = []
    for i, c in enumerate(prices):
        t = start + timedelta(minutes=i)
        h = highs[i] if highs else c + 0.05
        lo = lows[i] if lows else c - 0.05
        o = opens[i] if opens else c
        out.append({"t": t.astimezone(timezone.utc).isoformat(), "o": o, "h": h, "l": lo, "c": c, "v": volume})
    return out


def session(prices, *, relvol=D("2"), prior_close=D("100"), atr=D("0.02"), sma20=None, prior_high=None,
            prior_low=None, **kw):
    return planner.Session(bars=bars(prices, **kw), open=OPEN, prior_close=prior_close, prior_high=prior_high,
                           prior_low=prior_low, sma20=sma20, atr=atr, or_minutes=15, rel_volume=lambda at: relvol)


def trig(**over):
    v = check(item(**over))
    assert v.ok, v.reason
    return v.trigger


def run(t, s, until=None):
    return planner.evaluate(t, s, CFG, since=OPEN - timedelta(minutes=9), until=until or OPEN + timedelta(hours=6))


def test_orb_fires_on_a_close_above_the_range_high_with_volume_and_not_before_0945():
    prices = [100.0] * 15 + [100.0] * 5 + [100.4] + [100.5] * 10      # range high 100.05; breakout at bar 20
    fire = run(trig(), session(prices))
    assert fire is not None and fire.level == D("100.05") and fire.price == D("100.4")
    assert fire.at == OPEN + timedelta(minutes=21) and not fire.skipped
    assert run(trig(), session(prices, relvol=D("1.2"))) is None          # no volume, no breakout
    early = [100.0] * 15 + [100.4] * 5                                    # breaks at 09:45 bar: earliest close 09:46
    assert run(trig(), session(early)).at == OPEN + timedelta(minutes=16)


def test_vwap_gap_reclaim_needs_the_gap_and_a_close_back_above_vwap():
    prices = [99.0] * 16 + [98.5] * 5 + [99.6] * 5                    # opened 1% below 100; dipped; reclaimed
    fire = run(trig(setup="vwap_gap"), session(prices))
    assert fire is not None and fire.at == OPEN + timedelta(minutes=22)
    assert run(trig(setup="vwap_gap"), session(prices, prior_close=D("99.1"))) is None   # no gap


def test_trend_pullback_touches_the_level_and_closes_back_above_it():
    prices = [102.0] * 20 + [101.0] + [101.3] * 5
    lows = [101.9] * 20 + [100.95] + [101.2] * 5
    fire = run(trig(setup="trend_pullback", level="sma20"), session(prices, lows=lows, sma20=D("101.05")))
    assert fire is not None and fire.at == OPEN + timedelta(minutes=22) and fire.level == D("101.05")


def test_failed_breakout_must_fail_back_through_the_level_within_the_window():
    prices = [100.0] * 20 + [100.6] + [100.4] * 3 + [99.9]
    highs = [100.1] * 20 + [100.8] + [100.5] * 3 + [100.0]
    t = trig(setup="failed_breakout", level="prior_high", instrument="put", direction="down")
    fire = run(t, session(prices, highs=highs, prior_high=D("100.5")))
    # broke at the 09:50 bar (high 100.8); the 09:51 bar closes back under 100.5
    assert fire is not None and fire.at == OPEN + timedelta(minutes=22) and fire.level == D("100.5")
    slow = [100.0] * 20 + [100.6] + [100.55] * 40 + [99.9]
    slow_highs = [100.1] * 20 + [100.8] + [100.55] * 40 + [100.0]
    assert run(t, session(slow, highs=slow_highs, prior_high=D("100.5"))) is None    # failed after 41 minutes


def test_catalyst_positioning_enters_at_its_time():
    t = trig(setup="catalyst_positioning", entry_time="10:00", expires="11:00", catalyst="CPI tomorrow",
             catalyst_date="2026-12-02")
    fire = run(t, session([100.2] * 60))
    assert fire is not None and fire.at == OPEN + timedelta(minutes=30) and fire.level == D("100")


def test_anti_chase_skips_a_fire_more_than_one_atr_beyond_its_level_and_no_atr_refuses():
    prices = [100.0] * 20 + [102.65] * 5                             # 2.60 beyond 100.05 = 1.30 ATR of $2
    fire = run(trig(), session(prices))
    assert fire is not None and fire.skipped.startswith("anti-chase: 1.30 ATR")
    assert run(trig(), session(prices, atr=None)).skipped.startswith("no ATR")


def test_nothing_fires_at_or_after_the_expiry():
    prices = [100.0] * 40 + [100.4] * 5
    assert run(trig(expires="10:05"), session(prices)) is None


# -- the engine on the ledger ----------------------------------------------------------

class Clock:
    def __init__(self, now):
        self.now = now

    def __call__(self):
        return self.now


class FakeData:
    def __init__(self, prices):
        self.prices = prices

    def session_open(self, day):
        return OPEN

    def minutes(self, symbols, start, end, feed):
        return {s: [b for b in bars(self.prices) if planner._ts(b["t"]) + timedelta(minutes=1) <= end]
                for s in symbols}

    def daily(self, symbols, day):
        return {s: [] for s in symbols}

    def session(self, symbol, day, today, daily, *, history_feed, or_minutes, relvol_sessions=20):
        return planner.Session(bars=today, open=OPEN, prior_close=D("100"), prior_high=None, prior_low=None,
                               sma20=None, atr=D("0.02"), or_minutes=or_minutes, rel_volume=lambda at: D("2"))


def engine(tmp_path, prices, clock):
    from lab.planner_engine import PlannerEngine

    entered = []
    trader = SimpleNamespace(
        config=AI.model_copy(update={"planner": CFG}), notes=[],
        account=SimpleNamespace(ledger=Ledger(tmp_path / "ledger.jsonl", clock), data_dir=tmp_path,
                                state=SimpleNamespace(engine={}, save=lambda path: None), state_path=None),
        calendar=SimpleNamespace(session=lambda d: SimpleNamespace(open=OPEN, close=OPEN.replace(hour=16))),
        positions=lambda: {}, pending=lambda: {}, traded_today=lambda d: [],
        rebuild_gate=lambda d: None, _fault=lambda m: entered.append(("fault", m)),
        validate=lambda idea, now, taken, slots: SimpleNamespace(ok=True, reason=""),
        concentration_keys=lambda s, t: set(), concentration=lambda *a: SimpleNamespace(ok=True, reason=""),
        _opened_pids={}, _placed=set(), _planner_tags={})

    def enter(idea, now, label):
        entered.append((idea["symbol"], dict(trader._planner_tags)))
        trader._opened_pids[idea["symbol"]] = "pid1"
        return "AAPL"
    trader._enter = enter
    eng = PlannerEngine(trader, FakeData(prices))
    trader.planner = eng
    return eng, trader, entered


def test_a_plan_arms_validated_triggers_and_a_replan_cancels_updates_and_adds_at_most_three(tmp_path):
    clock = Clock(OPEN - timedelta(minutes=9))
    eng, trader, _ = engine(tmp_path, [100.0] * 5, clock)
    plan = {"regime": {"trend": "trend_up", "risk": "risk_on", "reasoning": "r"},
            "watchlist": [item(), item(symbol="SPY", instrument="etf"), item(symbol="QQQ", target_pct=3)]}
    new = eng.apply(plan, clock.now, "premarket", sorted(UNIVERSE), {"AAPL": D("100")}, [])
    assert [t.symbol for t in new] == ["AAPL", "SPY"]
    refused = trader.account.ledger.events(["trigger_refused"])
    assert len(refused) == 1 and "reward:risk" in refused[0]["reason"]
    clock.now = OPEN.replace(hour=12)
    armed = eng.armed(DAY)
    aapl = next(t for t in armed if t.symbol == "AAPL")
    spy = next(t for t in armed if t.symbol == "SPY")
    replan = {"regime": {"trend": "range", "risk": "risk_on", "reasoning": "r"},
              "cancel": [spy.tid], "update": [{"id": aapl.tid, "expires": "13:00"}],
              "watchlist": [item(symbol="XLE", instrument="etf"), item(symbol="AAPL", instrument="put", direction="down"),
                            item(symbol="QQQ", instrument="etf", expires="15:00"),
                            item(symbol="SPY", instrument="put", direction="down")]}
    eng.apply(replan, clock.now, "12:00", sorted(UNIVERSE), {}, armed)
    after = {t.symbol + t.direction: t for t in eng.armed(DAY)}
    assert "SPYup" not in after and after["AAPLup"].expires == "13:00"
    assert {"XLEup", "AAPLdown", "QQQup"} <= set(after) and "SPYdown" not in after   # the 4th: over the limit of 3
    assert any("over the plan's limit of 3" in e["reason"] for e in trader.account.ledger.events(["trigger_refused"]))


def test_the_watch_fires_through_the_entry_path_with_no_model_call_and_tags_the_plan(tmp_path):
    prices = [100.0] * 20 + [100.4] * 3
    clock = Clock(OPEN - timedelta(minutes=9))
    eng, trader, entered = engine(tmp_path, prices, clock)
    eng.apply({"regime": {"trend": "trend_up", "risk": "risk_on"}, "watchlist": [item()]}, clock.now, "premarket",
              sorted(UNIVERSE), {"AAPL": D("100")}, [])
    clock.now = OPEN + timedelta(minutes=21, seconds=5)        # the 09:50 bar closed at 09:51
    eng.watch(clock.now)
    assert entered and entered[0][0] == "AAPL"
    tags = entered[0][1]
    assert tags["entry_mode"] == "trigger" and tags["regime_trend"] == "trend_up" and tags["trigger_level"] == "100.05"
    done = trader.account.ledger.events(["trigger_done"])
    assert done[-1]["outcome"] == "fired" and done[-1]["pid"] == "pid1"
    assert eng.armed(DAY) == []


def test_a_fire_seen_late_is_a_miss_and_an_unfired_trigger_expires(tmp_path):
    prices = [100.0] * 20 + [100.4] * 30
    clock = Clock(OPEN - timedelta(minutes=9))
    eng, trader, entered = engine(tmp_path, prices, clock)
    eng.apply({"regime": {"trend": "trend_up", "risk": "risk_on"},
               "watchlist": [item(), item(symbol="SPY", instrument="etf", expires="10:30", setup="vwap_gap")]},
              clock.now, "premarket", sorted(UNIVERSE), {}, [])
    clock.now = OPEN + timedelta(minutes=40)                    # the breakout closed at 09:51: seen at 10:10
    eng.watch(clock.now)
    assert not entered
    clock.now = OPEN + timedelta(minutes=61)
    eng.watch(clock.now)
    outcomes = {e["symbol"]: e["outcome"] for e in trader.account.ledger.events(["trigger_done"])}
    assert outcomes == {"AAPL": "missed", "SPY": "expired"}


def test_planner_mode_is_on_by_the_ruling_and_the_config_bounds_hold():
    # human ruling 2026-12-02 (later, item 1): ON from the next session, partitioned, the brief A/B ended
    shipped = LabConfig.load().ai_trader
    assert shipped.planner.enabled is True and shipped.planner.regime_start == date(2026, 12, 3)
    assert shipped.brief_mode == "off"
    assert planner.PlannerConfig if hasattr(planner, "PlannerConfig") else True
    assert AI.planner.__class__().enabled is False                   # off unless configured
    with pytest.raises(Exception):
        AI.planner.model_copy(update={}).__class__(min_reward_risk=D("1.5"))
    with pytest.raises(Exception):
        AI.planner.__class__(max_watchlist=9)


def test_the_scoreboard_reports_r_by_setup_plan_quality_and_flags_a_losing_setup_at_20():
    from lab import scoreboard as sb

    def stamp(i):
        return (OPEN + timedelta(minutes=i)).astimezone(timezone.utc).isoformat()

    events = [{"event": "plan_pass", "at": stamp(0), "cost_usd": "0.20"}]
    for i in range(21):                                    # 21 orb trades, each -0.5R ($2 at risk, $1 lost)
        pid = f"o{i}"
        events += [{"event": "trigger_armed", "at": stamp(i), "tid": f"T{i}"},
                   {"event": "trigger_done", "at": stamp(i), "tid": f"T{i}", "outcome": "fired"},
                   {"event": "position_opened", "at": stamp(i), "pid": pid, "symbol": "AAPL", "instrument": "stock",
                    "stop": "98", "nav": "100000", "entry_mode": "trigger", "setup": "orb", "regime_trend": "trend_up",
                    "regime_risk": "risk_on"},
                   {"event": "settled", "at": stamp(i), "pid": pid, "side": "buy", "filled_qty": "1", "avg_price": "100"},
                   {"event": "settled", "at": stamp(i), "pid": pid, "side": "sell", "filled_qty": "1", "avg_price": "99"},
                   {"event": "position_closed", "at": stamp(i), "pid": pid}]
    events += [{"event": "trigger_armed", "at": stamp(30), "tid": "X"},
               {"event": "trigger_done", "at": stamp(30), "tid": "X", "outcome": "expired"},
               {"event": "trigger_refused", "at": stamp(30), "tid": "Y"}]
    lines, flags, card = sb.planner_lines(events)
    text = "\n".join(lines)
    assert "orb: 21 closed, mean -0.50R, total -10.50R over 21" in text
    assert "trend_up / risk_on: 21 closed" in text
    assert "1 plan passes ($0.20); triggers armed 22, refused at the plan 1; expired 1, fired 21" in text
    assert flags and "setup orb has mean -0.50R over 21 closed trades: proposed for retirement" in flags[0]
    assert card.startswith("FLAG: setup orb") and "22 triggers armed, 21 fired, 1 expired" in card
    assert sb.planner_lines([e for e in events if e["event"] != "plan_pass"]) == ([], [], "")


def test_a_fired_trigger_passes_the_ai_traders_validation_in_planner_mode_and_a_tripped_switch_refuses_it(tmp_path):
    """The AI trader's validate requires a known setup: in planner mode that is
    the playbook (the day-trader setup list would refuse every trigger)."""
    from lab.ai_trader import AiTrader

    on = AI.model_copy(update={"planner": CFG})
    probe = SimpleNamespace(config=on, cut=lambda day, hhmm: planner.at(day, hhmm), _quotes=lambda s: (1, 1))
    idea = dict(symbol="AAPL", instrument="stock", horizon="days", stop_pct="2", target_pct="4", confidence=60,
                theme="software_internet", setup="orb")
    now = OPEN + timedelta(minutes=30)
    assert AiTrader.validate(probe, idea, now, [], slots=3).ok
    assert "playbook" in AiTrader.validate(probe, dict(idea, setup="trend_pullback_x"), now, [], slots=3).reason
    scan_mode = AI.model_copy(update={"planner": CFG.model_copy(update={"enabled": False})})
    off = SimpleNamespace(config=scan_mode, cut=probe.cut, _quotes=probe._quotes)
    assert AI.day_trader.enabled and "fixed setup types" in AiTrader.validate(off, idea, now, [], slots=3).reason
    # a tripped kill switch: the trigger is refused, nothing entered
    clock = Clock(OPEN - timedelta(minutes=9))
    eng, trader, entered = engine(tmp_path, [100.0] * 20 + [100.4] * 3, clock)
    trader.gate = SimpleNamespace(kill_switch_tripped=True)
    eng.apply({"regime": {"trend": "trend_up", "risk": "risk_on"}, "watchlist": [item()]}, clock.now, "premarket",
              sorted(UNIVERSE), {}, [])
    clock.now = OPEN + timedelta(minutes=21, seconds=5)
    eng.watch(clock.now)
    assert not entered
    assert trader.account.ledger.events(["trigger_done"])[-1]["outcome"] == "refused"


def test_a_setup_that_computes_its_level_accepts_its_own_name_and_refuses_another():
    # golden 2026-12-02: the model named or_high on orb triggers; it is the same rule
    assert check(item(level="or_high")).ok and check(item(level="or_high")).trigger.level is None
    assert "uses its own level (or_high), not 'or_low'" in check(item(level="or_low")).reason
    assert check(item(setup="vwap_gap", level="vwap")).ok
    assert "uses its own level" in check(item(setup="catalyst_positioning", level="vwap", entry_time="15:00",
                                               expires="15:20", catalyst="c", catalyst_date="2026-12-01")).reason


def test_a_replan_that_lists_an_armed_trigger_again_keeps_it_and_spends_no_slot(tmp_path):
    clock = Clock(OPEN - timedelta(minutes=9))
    eng, trader, _ = engine(tmp_path, [100.0] * 5, clock)
    eng.apply({"regime": {"trend": "trend_up", "risk": "risk_on"}, "watchlist": [item()]}, clock.now, "premarket",
              sorted(UNIVERSE), {}, [])
    clock.now = OPEN.replace(hour=12)
    eng.apply({"regime": {"trend": "trend_up", "risk": "risk_on"},
               "watchlist": [item(), item(symbol="SPY", instrument="etf"), item(symbol="QQQ", instrument="etf"),
                             item(symbol="XLE", instrument="etf")]},
              clock.now, "12:00", sorted(UNIVERSE), {}, eng.armed(DAY))
    ledger = trader.account.ledger
    assert len(ledger.events(["trigger_kept"])) == 1 and not ledger.events(["trigger_refused"])
    assert sorted(t.symbol for t in eng.armed(DAY)) == ["AAPL", "QQQ", "SPY", "XLE"]


def test_a_replan_trigger_with_a_different_setup_replaces_the_armed_one_only_when_it_passes(tmp_path):
    clock = Clock(OPEN - timedelta(minutes=9))
    eng, trader, _ = engine(tmp_path, [100.0] * 5, clock)
    eng.apply({"regime": {"trend": "trend_up", "risk": "risk_on"}, "watchlist": [item()]}, clock.now, "premarket",
              sorted(UNIVERSE), {}, [])
    clock.now = OPEN.replace(hour=12)
    bad = item(setup="trend_pullback", level="vwap", target_pct=3)              # fails R:R: the orb stays
    eng.apply({"regime": {"trend": "trend_up", "risk": "risk_on"}, "watchlist": [bad]}, clock.now, "12:00",
              sorted(UNIVERSE), {}, eng.armed(DAY), trends=TRENDS)
    assert [t.setup for t in eng.armed(DAY)] == ["orb"]
    good = item(setup="trend_pullback", level="vwap")
    eng.apply({"regime": {"trend": "trend_up", "risk": "risk_on"}, "watchlist": [good]}, clock.now, "12:00",
              sorted(UNIVERSE), {}, eng.armed(DAY), trends=TRENDS)
    assert [t.setup for t in eng.armed(DAY)] == ["trend_pullback"]
    done = trader.account.ledger.events(["trigger_done"])
    assert done[-1]["outcome"] == "cancelled" and "replaced by" in done[-1]["detail"]


def test_the_pre_open_step_waits_for_the_plan_time_and_never_past_the_open():
    # 2026-12-03/04: the unit started at 09:20:00, found the 09:21 plan not yet due and
    # wrote it at the first tick after the open (09:31)
    opens, plan_at = OPEN, planner.at(DAY, "09:21")
    assert planner.premarket_wait(planner.at(DAY, "09:20"), plan_at, opens) == 60
    assert planner.premarket_wait(planner.at(DAY, "09:21"), plan_at, opens) == 0
    assert planner.premarket_wait(planner.at(DAY, "09:25"), plan_at, opens) == 0
    late_open = planner.at(DAY, "09:20") + timedelta(seconds=30)            # never waits past the open
    assert planner.premarket_wait(planner.at(DAY, "09:20"), plan_at, late_open) == 30
