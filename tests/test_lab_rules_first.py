"""The improvement plan's arms 7 and 1 (human rulings 2026-12-21).

Arm 7, rules-first: on its days the plan's candidates are computed by rules
(momentum shortlist leaders, fund pullbacks, opening-range breaks on the liquid
universe) and a trigger off the list is refused; it can only refuse more.

Arm 1, the faster market call: SPY's 5- and 10-day trend signals are computed
and logged on every pass and shown to the model only on the arm's days.

Off and on the control side, every prompt and rule is as before."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from lab import arms, planner, rules_first
from lab import planner_prep as prep
from lab.config import ArmConfig, ArmsConfig, LabConfig
from lab.planner import Regime, Row
from lab.planner_prompts import FAST_CALL_SECTION, RULES_FIRST_SECTION, system_prompt, user_prompt
from tests.test_lab_planner import AI, CFG, DAY, OPEN, UNIVERSE, Clock, engine, item

RULES = {"rules_first": "on"}
FAST = {"fast_market_call": "on"}


def _ai(**modes):
    block = ArmsConfig(**{name: ArmConfig(mode=mode) for name, mode in modes.items()})
    return AI.model_copy(update={"planner": CFG.model_copy(update={"arms": block})})


def _shortlist():
    def row(rank, symbol, **flags):
        base = {"below_100_day_average": False, "day_over_15pct_in_63_sessions": False,
                "pending_acquisition": False, "filer": "current"}
        gate = flags.pop("buy_gate", "passes")
        base.update(flags)
        return {"score_rank": rank, "symbol": symbol, "sector": "x", "flags": base, "buy_gate": gate}
    return {"names": [row(3, "CCC"), row(1, "AAA"), row(2, "BBB", below_100_day_average=True),
                      row(4, "DDD", day_over_15pct_in_63_sessions=True), row(5, "EEE", pending_acquisition=True),
                      row(6, "FFF", filer="lapsed"), row(7, "GGG", buy_gate="less than 100 sessions of history"),
                      row(8, "HHH"), row(9, "aaa")]}


# -- the candidate rules ----------------------------------------------------------------------

def test_leaders_are_the_unflagged_top_of_the_shortlist_in_score_order():
    assert rules_first.leaders(_shortlist()) == ["AAA", "CCC", "HHH"]          # flagged names out, "aaa" once
    assert rules_first.leaders(_shortlist(), count=2) == ["AAA", "CCC"]
    assert rules_first.leaders(None) == [] and rules_first.leaders({}) == []


def test_a_shortlist_that_cannot_be_read_raises_so_the_caller_cards_it(tmp_path):
    with pytest.raises(FileNotFoundError):
        rules_first.read_leaders(None)
    with pytest.raises(OSError):
        rules_first.read_leaders(tmp_path)
    (tmp_path / "momentum").mkdir()
    (tmp_path / "momentum" / "shortlist.json").write_text(json.dumps({"names": []}), encoding="utf-8")
    with pytest.raises(ValueError):
        rules_first.read_leaders(tmp_path)
    (tmp_path / "momentum" / "shortlist.json").write_text(json.dumps(_shortlist()), encoding="utf-8")
    assert rules_first.read_leaders(tmp_path) == ["AAA", "CCC", "HHH"]


def test_the_candidates_come_from_the_three_rule_sources_and_nothing_else():
    trends = {"SPY": "up", "QQQ": "down", "XLE": None, "AAPL": "up", "MSFT": "down", "TSLA": None, "AAA": "up"}
    found = rules_first.candidates(trends, ["SPY", "QQQ", "XLE"], ["AAPL", "MSFT", "TSLA"], ["AAA", "ZZZ", "AAPL"])
    keys = {(c.symbol, c.setup, c.direction): c.kind for c in found}
    assert keys == {
        # momentum leaders: a range break up; a pullback up only where the plan knows its own trend is up
        ("AAA", "orb", "up"): "momentum leader", ("AAA", "trend_pullback", "up"): "momentum leader",
        ("ZZZ", "orb", "up"): "momentum leader",
        ("AAPL", "orb", "up"): "momentum leader", ("AAPL", "trend_pullback", "up"): "momentum leader",
        # fund pullbacks, each in the fund's own trend
        ("SPY", "trend_pullback", "up"): "fund pullback", ("QQQ", "trend_pullback", "down"): "fund pullback",
        # range breaks on the liquid universe, each in the instrument's own trend; no trend, no candidate
        ("SPY", "orb", "up"): "range break", ("QQQ", "orb", "down"): "range break",
        ("MSFT", "orb", "down"): "range break"}
    assert rules_first.allowed(found) == frozenset(keys)
    assert {c.setup for c in found} <= set(rules_first.SETUPS)
    assert rules_first.candidates({}, ["SPY"], ["AAPL"], []) == []


def test_the_candidate_block_lists_each_kind_and_stars_a_name_outside_the_universe():
    trends = {"SPY": "up", "QQQ": "down", "AAPL": "up"}
    found = rules_first.candidates(trends, ["SPY", "QQQ"], ["AAPL"], ["NVDA", "AAPL"])
    text = rules_first.block(found, ["SPY", "QQQ", "AAPL"])
    lines = text.split("\n")
    assert lines[0].startswith("CANDIDATES TODAY (computed by rules; the ONLY triggers you may arm")
    assert "- momentum leader, orb up: NVDA*, AAPL" in lines
    assert "- momentum leader, trend_pullback up: AAPL" in lines
    assert "- fund pullback, trend_pullback up: SPY" in lines
    assert "- fund pullback, trend_pullback down (a put): QQQ" in lines
    assert "- range break, orb up: SPY" in lines and "- range break, orb down (a put): QQQ" in lines
    assert lines[-1].startswith("* outside the universe: it still needs its justification")
    assert "*" not in rules_first.block(found)                                  # no universe given, no star
    assert "- none: no instrument passes the rules today" in rules_first.block([])
    # computed names only: nothing about results, the account or a target (Constraint #6)
    for word in ("p&l", "profit", "loss", "account", "behind", "performance", "return"):
        assert word not in text.lower()


# -- the rule ---------------------------------------------------------------------------------

def _market(candidates):
    return planner.Market(trend="range", risk="risk_on", trends={"AAPL": "up", "SPY": "up", "QQQ": "up"},
                          defensive=frozenset(CFG.defensive), inverse=lambda s: False, candidates=candidates)


def _check(it, market, outside_used=0):
    return planner.validate(it, tid="T1", now=OPEN - timedelta(minutes=9), market=market, universe=UNIVERSE,
                            cfg=CFG, ai=AI, outside_used=outside_used, armed=(), plan="premarket",
                            reference=D("100"))


def test_a_trigger_off_the_list_is_refused_and_every_other_rule_still_applies():
    allowed = frozenset({("AAPL", "orb", "up"), ("SPY", "trend_pullback", "up"), ("NVDA", "orb", "up")})
    m = _market(allowed)
    assert _check(item(), m).ok                                                 # AAPL orb up: on the list
    assert _check(item(symbol="SPY", instrument="etf", setup="trend_pullback", level="sma20"), m).ok
    off = _check(item(symbol="SPY", instrument="etf", setup="vwap_gap"), m)
    assert not off.ok and off.reason == "rules-first: SPY vwap_gap up is not on today's candidate list"
    assert not _check(item(instrument="put", direction="down"), m).ok           # the other direction: off the list
    assert _check(item(symbol="QQQ", instrument="etf"), m).reason.startswith(rules_first.REFUSAL)
    # being on the list excuses nothing: reward:risk, the confidence floor, the outside-universe rule
    assert "reward:risk" in _check(item(target_pct=3), m).reason
    assert "below" in _check(item(confidence=40), m).reason
    assert "outside the universe" in _check(item(symbol="NVDA"), m).reason
    assert _check(item(symbol="NVDA", outside_universe="a momentum leader"), m).ok
    assert "exception is used" in _check(item(symbol="NVDA", outside_universe="a leader"), m, outside_used=1).reason
    # no list (the control side, or the arm off): as before
    assert _check(item(symbol="SPY", instrument="etf", setup="vwap_gap"), _market(None)).ok
    # an empty list refuses everything
    assert not _check(item(), _market(frozenset())).ok
    assert planner.RULES_FIRST_REFUSAL == rules_first.REFUSAL == arms.REFUSALS["rules_first"]
    assert planner.BAR_REFUSAL == arms.REFUSALS["single_stock_bar"]


# -- the short trend --------------------------------------------------------------------------

def _daily(closes):
    start = datetime(2026, 9, 1, 20, tzinfo=timezone.utc)
    return [{"t": (start + timedelta(days=i)).isoformat(), "o": c, "h": c + 1, "l": c - 1, "c": c, "v": 1000}
            for i, c in enumerate(closes)]


def test_the_short_trend_is_computed_on_every_row_and_shown_only_when_asked():
    closes = [100.0] * 50 + [99, 98, 97, 96, 95, 96, 97, 98, 99, 100]           # a dip and a turn back up
    row = planner.row_from_daily("SPY", _daily(closes), DAY)
    assert row.close == D("100")
    assert row.vs_sma5 == D("100") / D("98") - 1 and row.vs_sma10 == D("100") / D("97.5") - 1
    assert row.change_10d == D("0") and row.sma5_above_sma10 is True
    falling = planner.row_from_daily("SPY", _daily([100.0] * 50 + [100 - i for i in range(1, 11)]), DAY)
    assert falling.sma5_above_sma10 is False and falling.vs_sma5 < 0 and falling.change_10d == D("-0.10")
    short = planner.row_from_daily("SPY", _daily([100.0] * 7), DAY)
    assert short.vs_sma5 == 0 and short.vs_sma10 is None and short.sma5_above_sma10 is None

    regime = planner.regime_inputs(row, [], DAY, [row])
    assert (regime.spy_vs_sma5, regime.spy_vs_sma10, regime.spy_change_10d, regime.spy_sma5_above_sma10) == (
        row.vs_sma5, row.vs_sma10, row.change_10d, True)
    base = regime.lines()
    assert base == regime.lines(False) and not any("short trend" in line for line in base)
    fast = regime.lines(True)
    assert len(fast) == len(base) + 1 and [x for x in fast if x not in base] == [regime.short_trend_line()]
    assert fast[1] == ("SPY short trend, to the prior close: +2.0% against its 5-day average, +2.6% against its "
                       "10-day; 10-day +0.0%; its 5-day average is ABOVE its 10-day average")
    assert "n/a" in Regime().short_trend_line()                                 # no data says so, never a guess
    # with a price now, the same averages against it: a turn inside today's session shows at a re-plan
    down = planner.row_from_daily("SPY", _daily([100.0] * 50 + [100 - i for i in range(1, 11)]), DAY, D("94.5"))
    line = planner.regime_inputs(down, [], DAY, [down]).short_trend_line()
    assert "to the prior close: -2.2% against its 5-day average, -4.8% against its 10-day" in line
    assert line.endswith("At the price now: +2.7% against the 5-day average, +0.0% against the 10-day")
    assert "At the price now" not in regime.short_trend_line()                  # no price yet: nothing claimed


# -- the prompts ------------------------------------------------------------------------------

def test_the_control_side_and_the_arms_off_leave_every_prompt_byte_identical():
    ai = _ai(rules_first="always", fast_market_call="always")
    for build in (system_prompt, prep.evening_system, prep.morning_system):
        base = build(ai)
        assert build(ai, {"rules_first": "off", "fast_market_call": "off"}) == base
        for sides, section, head in ((RULES, RULES_FIRST_SECTION, "RULES-FIRST DAY"),
                                     (FAST, FAST_CALL_SECTION, "THE SHORT TREND")):
            on = build(ai, sides)
            assert on != base and on.replace(section, "") == base               # the section is added, nothing moves
            assert on.index(head) < on.index("NEWS\n")
        both = build(ai, {**RULES, **FAST})
        assert both.replace(RULES_FIRST_SECTION, "").replace(FAST_CALL_SECTION, "") == base
    # nothing about results, the account or a target reaches either section (Constraint #6)
    for section in (RULES_FIRST_SECTION, FAST_CALL_SECTION):
        for word in ("p&l", "profit", "loss", "account value", "behind", "target of", "performance"):
            assert word not in section.lower()

    regime = Regime(spy_close=D("100"), spy_vs_sma5=D("0.01"), spy_vs_sma10=D("0.02"), spy_change_10d=D("0.03"),
                    spy_sma5_above_sma10=True)
    rows = [Row("SPY", close=D("100"))]
    kw = dict(plan="premarket", regime=regime, funds=rows, stocks=[], free_slots=5, search=True)
    now = OPEN - timedelta(minutes=9)
    base = user_prompt(now, **kw)
    assert user_prompt(now, arms={"rules_first": "off", "fast_market_call": "off"}, candidates=None, **kw) == base
    assert "short trend" not in base and "CANDIDATES" not in base
    fast = user_prompt(now, arms=FAST, **kw)
    assert fast.replace("- " + regime.short_trend_line() + "\n", "") == base
    text = rules_first.block(rules_first.candidates({"SPY": "up"}, ["SPY"], [], []), ["SPY"])
    listed = user_prompt(now, arms=RULES, candidates=text, **kw)
    assert listed.replace("\n\n" + text, "") == base and text in listed


# -- the engine -------------------------------------------------------------------------------

def _plan_engine(tmp_path, clock, **modes):
    eng, trader, entered = engine(tmp_path, [100.0] * 20 + [100.4] * 3, clock)
    trader.config = _ai(**modes)
    spy = planner.row_from_daily("SPY", _daily([100.0] * 50 + [101.0] * 10), DAY)
    aapl = planner.row_from_daily("AAPL", _daily([100.0] * 50 + [101.0] * 10), DAY)
    aapl.symbol = "AAPL"
    eng.universe = lambda day: (["SPY", "QQQ"], ["AAPL"])
    eng.inputs = lambda now, funds, stocks, intraday: (planner.regime_inputs(spy, [], DAY, [spy, aapl]),
                                                       [spy], [aapl], {})
    eng.brief_text = lambda: None
    seen = []
    plan = {"regime": {"trend": "trend_up", "risk": "risk_on"},
            "watchlist": [item(confidence=60),                                    # AAPL orb up: a range break
                          item(symbol="SPY", instrument="etf", setup="vwap_gap"),  # a setup the rules never list
                          item(symbol="QQQ", instrument="call"),                   # no trend known: no candidate
                          item(symbol="SPY", instrument="etf", setup="trend_pullback", level="sma20")]}

    def scan(system, user, tool):
        seen.append((system, user))
        return SimpleNamespace(structured=plan, model="m", cost_usd=D("0"), token_cost_usd=D("0"), searches=0,
                               input_tokens=0, output_tokens=0, transcript_hash="h", stop_reason="tool_use")
    trader.llm = SimpleNamespace(scan=scan)
    trader._mark_scan = lambda now, label: None
    trader.spent_today = lambda day: D("0")
    eng.affordable = lambda trigger, item, **kw: (trigger, "")
    return eng, trader, seen


def test_on_a_rules_first_day_the_plan_shows_the_list_and_only_listed_triggers_are_armed(tmp_path):
    clock = Clock(OPEN - timedelta(minutes=9))
    eng, trader, seen = _plan_engine(tmp_path / "off", clock)
    eng.plan_step(clock.now, "premarket")
    ledger = trader.account.ledger
    assert "CANDIDATES" not in seen[-1][1] and "RULES-FIRST DAY" not in seen[-1][0]
    assert "arms" not in ledger.events(["plan_pass"])[-1]
    assert not [e for e in ledger.events(["trigger_refused"]) if e["reason"].startswith(rules_first.REFUSAL)]

    eng, trader, seen = _plan_engine(tmp_path / "on", clock, rules_first="always")
    eng._leaders = ["NVDA"]                                                      # the shortlist, as read
    eng.plan_step(clock.now, "premarket")
    ledger = trader.account.ledger
    system, user = seen[-1]
    assert "RULES-FIRST DAY" in system
    assert "- momentum leader, orb up: NVDA*" in user and "- fund pullback, trend_pullback up: SPY" in user
    assert "- range break, orb up: SPY, AAPL" in user
    assert ledger.events(["plan_pass"])[-1]["arms"] == RULES
    armed = ledger.events(["trigger_armed"])
    assert sorted((e["trigger"]["symbol"], e["trigger"]["setup"]) for e in armed) == [("AAPL", "orb"),
                                                                                      ("SPY", "trend_pullback")]
    assert all(e["arms"] == RULES for e in armed)
    refused = [e for e in ledger.events(["trigger_refused"]) if e["reason"].startswith(rules_first.REFUSAL)]
    assert sorted(e["item"]["symbol"] for e in refused) == ["QQQ", "SPY"] and all(e["arms"] == RULES for e in refused)


def test_a_shortlist_that_cannot_be_read_is_carded_and_never_kept_as_an_answer(tmp_path, monkeypatch):
    import datahealth
    import datasafety

    clock = Clock(OPEN - timedelta(minutes=9))
    eng, trader, seen = _plan_engine(tmp_path, clock, rules_first="always")
    cards = []
    monkeypatch.setattr(datahealth, "report", lambda source, message, **kw: cards.append((source, message)))
    monkeypatch.setattr(datasafety, "production_data_dir", lambda *a, **k: tmp_path / "nowhere")
    assert eng.leaders() == [] and eng._leaders is None                         # the failure is not cached
    assert cards and cards[0][0] == "AI trader rules-first" and "no momentum leaders" in cards[0][1]
    main = tmp_path / "main"
    (main / "momentum").mkdir(parents=True)
    (main / "momentum" / "shortlist.json").write_text(json.dumps(_shortlist()), encoding="utf-8")
    monkeypatch.setattr(datasafety, "production_data_dir", lambda *a, **k: main)
    assert eng.leaders() == ["AAA", "CCC", "HHH"] and eng._leaders == ["AAA", "CCC", "HHH"]


def test_the_short_trend_is_logged_on_every_pass_and_rendered_only_on_the_arms_days(tmp_path):
    clock = Clock(OPEN - timedelta(minutes=9))
    eng, trader, seen = _plan_engine(tmp_path / "off", clock)
    eng.plan_step(clock.now, "premarket")
    logged = trader.account.ledger.events(["plan_pass"])[-1]["regime_inputs"]
    assert logged["spy_sma5_above_sma10"] is False and logged["spy_change_10d"] is not None   # flat 101s: not above
    assert "short trend" not in seen[-1][1] and "THE SHORT TREND" not in seen[-1][0]

    eng, trader, seen = _plan_engine(tmp_path / "on", clock, fast_market_call="always")
    eng.plan_step(clock.now, "premarket")
    system, user = seen[-1]
    assert "THE SHORT TREND" in system and "- SPY short trend, to the prior close: " in user
    assert trader.account.ledger.events(["plan_pass"])[-1]["arms"] == FAST


# -- the config and the report ----------------------------------------------------------------

def test_the_shipped_config_carries_both_arms_and_no_arm_runs_until_its_mode_says_so():
    shipped = LabConfig.load().ai_trader.planner.arms
    assert shipped.rules_first.mode in ("off", "ab") and shipped.fast_market_call.mode in ("off", "ab")
    assert arms.drawn(ArmsConfig(), DAY) == {}
    assert arms.drawn(_ai(rules_first="always").planner.arms, DAY) == RULES
    assert set(arms.NAMES) == {"single_stock_bar", "rules_first", "fast_market_call"} == set(arms.LABELS)
    # each arm's coin is its own
    days = [DAY + timedelta(days=i) for i in range(400)]
    a = [arms.side("rules_first", d, "ab") for d in days]
    b = [arms.side("fast_market_call", d, "ab") for d in days]
    c = [arms.side("single_stock_bar", d, "ab") for d in days]
    for x, y in ((a, b), (a, c), (b, c)):
        assert 150 < sum(1 for p, q in zip(x, y) if p == q) < 250


def test_the_weekly_report_counts_the_rules_first_refusals_in_plain_words():
    from dashboard import plain
    from lab import arms_report

    def at(day, hour=14):
        return f"2026-12-{day:02d}T{hour}:30:00+00:00"
    rows = []
    for day, side in ((22, "on"), (23, "off")):
        sides = {"rules_first": side, "fast_market_call": "on"}
        rows.append(dict(event="plan_pass", at=at(day), arms=sides, watchlist=[]))
        rows.append(dict(event="trigger_armed", at=at(day), tid=f"t{day}", arms=sides))
        if side == "on":
            rows.append(dict(event="trigger_refused", at=at(day), arms=sides,
                             reason="rules-first: SPY vwap_gap up is not on today's candidate list"))
        rows.append(dict(event="trigger_refused", at=at(day), arms=sides, reason="reward:risk 1.50 below 2.0"))
        rows.append(dict(event="position_opened", at=at(day, 15), pid=f"p{day}", arms=sides))
    found = arms_report.report(rows, {"p22": 0.25, "p23": -0.5})
    on, off = found["rules_first"]["on"], found["rules_first"]["off"]
    assert (on.days, on.refused_by_arm, on.refused_other, off.refused_by_arm, off.refused_other) == (1, 1, 1, 0, 1)
    assert found["fast_market_call"]["on"].refused_by_arm == 0 and found["fast_market_call"]["on"].refused_other == 3
    text = arms_report.words("rules_first", found["rules_first"])
    # human ruling 2026-12-22, third: under 20 closed trades a side, the counts and no comparison
    assert text.startswith("Test, ideas come from fixed rules and the AI chooses among them: Too early to compare. "
                           "With the change: 1 session and 1 closed trade. Without it: 1 session and 1 closed trade.")
    assert "The AI proposed 1 idea from outside the rules' list, and each was turned away." in text
    fast = arms_report.words("fast_market_call", found["fast_market_call"])
    assert fast.startswith("Test, a faster read of the market's direction: Too early to compare. With the change: "
                           "2 sessions and 2 closed trades. Without it: 0 sessions and 0 closed trades.")
    assert plain.code_speak(text) == [] and plain.code_speak(fast) == []
    assert any("refused by the arm's rule 1" in line for line in arms_report.lines(found))


def test_a_rules_first_days_plan_pass_logs_its_leaders_and_no_other_day_does(tmp_path):
    # human ruling 2026-12-21, night, item 2: logged for the weekly report's leader counts; logging only
    clock = Clock(OPEN - timedelta(minutes=9))
    eng, trader, _ = _plan_engine(tmp_path / "off", clock)
    eng.plan_step(clock.now, "premarket")
    assert "leaders" not in trader.account.ledger.events(["plan_pass"])[-1]
    eng, trader, _ = _plan_engine(tmp_path / "control", clock, fast_market_call="always")
    eng._leaders = ["NVDA"]
    eng.plan_step(clock.now, "premarket")
    assert "leaders" not in trader.account.ledger.events(["plan_pass"])[-1]      # rules-first not on: as before
    eng, trader, _ = _plan_engine(tmp_path / "on", clock, rules_first="always")
    eng._leaders = ["NVDA", "DELL", "NVDA"]
    eng.plan_step(clock.now, "premarket")
    assert trader.account.ledger.events(["plan_pass"])[-1]["leaders"] == ["NVDA", "DELL"]
    from lab.planner_engine import _leader_fields
    assert _leader_fields(None) == {} and _leader_fields([]) == {"leaders": []}
