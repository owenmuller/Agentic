"""THE OVERNIGHT PREP CYCLE (human ruling 2026-12-04): the evening draft's
scenarios, the overnight watch's flags, the morning update's live branches and
origins, the opening-range rule, the schedule and the one $3 cap."""
from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal as D
from types import SimpleNamespace

from lab import planner, planner_prep as prep
from lab.account import Ledger
from lab.config import LabConfig
from lab.prep_cycle import PrepCycle
from test_lab_planner import AI, CFG, DAY, OPEN, UNIVERSE, Clock, engine, item, market, run, session

PREP = CFG.model_copy(update={"prep_enabled": True})


def test_the_live_branch_comes_from_the_pre_market_gap():
    band = D("0.005")
    assert prep.branch_of(D("0.006"), band) == "gap_up" and prep.branch_of(D("-0.005"), band) == "gap_down"
    assert prep.branch_of(D("0.002"), band) == "flat" and prep.branch_of(None, band) is None


def test_origin_is_the_evening_scenario_only_when_armed_as_drafted():
    scenario = dict(item(), id="S1", branch="gap_up", level=None, entry_time=None, or_minutes=None)
    scenarios = {"S1": scenario}
    assert prep.origin_of(dict(item(), scenario_id="S1"), scenarios) == "evening_scenario"
    assert prep.origin_of(dict(item(stop_pct=2.5, target_pct=6), scenario_id="S1"), scenarios) == "morning_change"
    assert prep.origin_of(item(), scenarios) == "morning_change"                       # no scenario named
    assert prep.origin_of(dict(item(), scenario_id="S9"), scenarios) == "morning_change"


def test_the_earnings_map_sorts_the_universe_prints_around_the_next_session():
    rows = [{"symbol": "AAPL", "date": "2026-12-03", "hour": "amc", "epsEstimate": 1.2},
            {"symbol": "SPY", "date": "2026-12-04", "hour": "bmo"},
            {"symbol": "QQQ", "date": "2026-12-04", "hour": "amc"},
            {"symbol": "XLE", "date": "2026-12-04", "hour": ""},
            {"symbol": "ZZZZ", "date": "2026-12-04", "hour": "bmo"}]                  # not in the universe
    emap = prep.earnings_map(rows, UNIVERSE, date(2026, 12, 3), date(2026, 12, 4))
    assert [r["symbol"] for r in emap["tonight_after_close"]] == ["AAPL"]
    assert [r["symbol"] for r in emap["before_the_open"]] == ["SPY"]
    assert [r["symbol"] for r in emap["after_the_session"]] == ["QQQ"]
    assert [r["symbol"] for r in emap["time_not_stated"]] == ["XLE"]
    assert "AAPL (EPS est 1.2)" in "\n".join(prep.catalyst_lines(emap))


def test_the_watch_flags_a_big_move_an_unnamed_result_and_a_headline_with_a_move():
    watch = prep.Watch(at=OPEN, moves={"AAPL": D("0.03"), "SPY": D("0.004"), "QQQ": D("0.008")},
                       atr={"AAPL": D("0.02"), "SPY": D("0.01"), "QQQ": D("0.015")},
                       results=[{"symbol": "SPY", "eps_actual": 1, "eps_estimate": 1}],
                       headlines={"QQQ": [{"headline": "chip export rule"}]})
    scenarios = [{"id": "S1", "symbol": "AAPL"}, {"id": "S2", "symbol": "SPY", "catalyst": ""},
                 {"id": "S3", "symbol": "QQQ"}, {"id": "S4", "symbol": "SPY", "catalyst": "SPY earnings"}]
    flags = dict(prep.flag_scenarios(watch, scenarios, D("1.0")))
    assert "1.5 ATR" in flags["S1"] and "reported earnings" in flags["S2"]
    assert "headline with a 0.5 ATR move" in flags["S3"] and "S4" not in flags


def test_an_orb_may_name_a_shorter_opening_range_and_fire_before_0945():
    t = planner.validate(item(or_minutes=5), tid="T1", now=OPEN - timedelta(minutes=9), market=market(),
                         universe=UNIVERSE, cfg=CFG, ai=AI, outside_used=0, armed=(), plan="morning").trigger
    assert t.or_minutes == 5
    prices = [100.0] * 5 + [100.4] * 5                     # range 09:30-09:34, breakout bar 09:35 closes 09:36
    fire = run(t, session(prices))
    assert fire is not None and fire.at == OPEN + timedelta(minutes=6)
    bad = planner.validate(item(setup="vwap_gap", or_minutes=5), tid="T2", now=OPEN - timedelta(minutes=9),
                           market=market(), universe=UNIVERSE, cfg=CFG, ai=AI, outside_used=0, armed=(),
                           plan="morning")
    assert "only for orb" in bad.reason
    assert "only for orb" in planner.validate(item(or_minutes=10), tid="T3", now=OPEN - timedelta(minutes=9),
                                              market=market(), universe=UNIVERSE, cfg=CFG, ai=AI, outside_used=0,
                                              armed=(), plan="morning").reason


def test_the_evening_scenarios_pass_the_engines_rules_one_per_instrument_branch_and_direction():
    ai = AI.model_copy(update={"planner": PREP})
    cycle = PrepCycle(ai, None, None, None, None, ai_events=lambda: [])
    items = [dict(item(), branch="gap_up"), dict(item(), branch="gap_down"),
             dict(item(), branch="gap_up"),                                      # a second gap_up long on AAPL
             dict(item(target_pct=3), branch="flat"),                            # R:R under 2
             dict(item(), branch="sideways"),
             dict(item(symbol="SPY", instrument="etf"), branch="gap_flat")]      # an alias of flat
    valid, refused = cycle.check_scenarios(items, DAY, market(), UNIVERSE)
    assert [(v["id"], v["branch"]) for v in valid] == [("S1", "gap_up"), ("S2", "gap_down"), ("S6", "flat")]
    reasons = " | ".join(r["reason"] for r in refused)
    assert "second scenario" in reasons and "reward:risk" in reasons and "branch 'sideways'" in reasons


def test_with_prep_on_the_morning_comes_first_and_the_0921_plan_is_the_fallback(tmp_path, monkeypatch):
    clock = Clock(OPEN - timedelta(minutes=50))
    eng, trader, _ = engine(tmp_path, [100.0] * 5, clock)
    trader.config = AI.model_copy(update={"planner": PREP})
    trader._mark_scan = lambda now, label: trader.account.state.engine.setdefault("scans", {}).setdefault(
        now.astimezone(planner.NY).date().isoformat(), []).append(label)
    trader.llm = None
    trader.spent_today = lambda day: D("0")
    assert [label for _, label in eng.schedule()][:2] == ["morning", "premarket"]
    clock.now = planner.at(DAY, "08:46")
    assert eng.due(clock.now) == "morning"
    import datasafety
    monkeypatch.setattr(datasafety, "lab_production_dir", lambda name: tmp_path / name)   # no draft there
    assert eng.morning(clock.now) is False                       # no draft: nothing armed
    clock.now = planner.at(DAY, "09:21")
    assert eng.due(clock.now) == "premarket"                      # the fallback runs


def test_the_one_cap_counts_plan_passes_and_the_evening_pass_for_the_session(tmp_path, monkeypatch):
    """2026-12-04: spent_today left out plan_pass rows, so the planner's own
    passes were not counted against the $3 cap; and the evening pass that
    prepared a session is charged to that session."""
    from lab.ai_trader import AiTrader

    day = DAY
    ledger = Ledger(tmp_path / "ledger.jsonl", lambda: OPEN)
    ledger.append("plan_pass", scan="premarket", cost_usd="0.30")
    ledger.append("llm_pass", scan="09:45", cost_usd="0.20")
    prep_dir = tmp_path / prep.PREP_ACCOUNT
    Ledger(prep_dir / "ledger.jsonl", lambda: OPEN).append("prep_pass", for_session=day.isoformat(), cost_usd="0.45")
    import datasafety
    monkeypatch.setattr(datasafety, "lab_production_dir", lambda name: tmp_path / name)
    probe = SimpleNamespace(account=SimpleNamespace(ledger=ledger), config=AI.model_copy(update={"planner": PREP}))
    assert AiTrader.spent_today(probe, day) == D("0.95")
    probe.config = AI.model_copy(update={"planner": CFG.model_copy(update={"prep_enabled": False})})
    assert AiTrader.spent_today(probe, day) == D("0.50")


def test_the_tools_carry_the_branch_the_scenario_id_and_the_opening_range():
    themes = list(AI.concentration.themes)
    evening = prep.evening_tool(themes)["input_schema"]["properties"]["scenarios"]["items"]
    assert "branch" in evening["required"] and evening["properties"]["or_minutes"]["enum"] == [5, 15, 30]
    morning = prep.morning_tool(themes)
    assert morning["name"] == prep.MORNING_TOOL
    assert "scenario_id" in morning["input_schema"]["properties"]["watchlist"]["items"]["properties"]
    assert "submit_prep" in prep.evening_system(AI.model_copy(update={"planner": PREP}))
    assert LabConfig.load().ai_trader.planner.prep_enabled is True           # ON by reviewed commit 2026-12-04


def test_sip_bars_are_never_asked_for_the_future_or_the_last_15_minutes():
    """Smoke test 2026-12-04: the evening prep asked for daily bars "before
    Monday" on a Friday and every SIP request came back HTTP 403."""
    from datetime import timezone

    from lab.planner_data import PlannerData

    asked = []

    class Client:
        def get(self, path, params):
            asked.append(params)
            return SimpleNamespace(status_code=200, json=lambda: {"bars": {}})

    data = PlannerData(Client())
    now = datetime.now(timezone.utc)
    data.bars_many(["SPY"], "1Day", now - timedelta(days=30), now + timedelta(days=3), "sip")
    sent_end = datetime.fromisoformat(asked[-1]["end"].replace("Z", "+00:00"))
    assert sent_end <= now - timedelta(minutes=15)
    asked.clear()
    data.bars_many(["SPY"], "1Min", now - timedelta(minutes=5), now, "sip")      # nothing old enough: no request
    assert asked == []
    data.bars_many(["SPY"], "1Min", now - timedelta(minutes=5), now, "iex")      # IEX is live: asked as is
    assert len(asked) == 1
