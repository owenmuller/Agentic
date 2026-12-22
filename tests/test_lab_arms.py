"""The improvement plan's A/B arms (human rulings 2026-12-21): each arm its own
coin per session day; arm 3, the single-stock bar (a single company needs
confidence of at least 70 and a stated catalyst on the arm's days; funds and
index products unchanged; the model is told the catalyst rule and never the
number). Off and on the control side, every prompt and rule is as before."""
from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal as D
from types import SimpleNamespace

import pytest

from lab import arms, planner
from lab import planner_prep as prep
from lab.config import ArmsConfig, LabConfig, SingleStockBarConfig
from lab.planner_prompts import SINGLE_STOCK_SECTION, system_prompt
from tests.test_lab_planner import AI, CFG, DAY, OPEN, UNIVERSE, Clock, engine, item

ON = {"single_stock_bar": "on"}
OFF = {"single_stock_bar": "off"}


def _ai(mode="always", start=None):
    block = ArmsConfig(single_stock_bar=SingleStockBarConfig(mode=mode, start=start))
    return AI.model_copy(update={"planner": CFG.model_copy(update={"arms": block})})


# -- the coin -------------------------------------------------------------------------------

def test_each_arm_draws_its_own_coin_per_session_day():
    days = [date(2026, 12, 22) + timedelta(days=i) for i in range(400)]
    assert arms.side("single_stock_bar", days[0], "off") is None
    assert arms.side("single_stock_bar", days[0], "ab", 0.5, days[1]) is None          # before its start
    assert arms.side("single_stock_bar", days[0], "always") == "on"
    a = [arms.side("single_stock_bar", d, "ab") for d in days]
    assert a == [arms.side("single_stock_bar", d, "ab") for d in days]                # the same on every pass
    assert 150 < a.count("on") < 250                                                   # a fair coin
    b = [arms.side("another_arm", d, "ab") for d in days]
    both = sum(1 for x, y in zip(a, b) if x == y)
    assert 150 < both < 250                                                            # independent of the other arm
    from lab import past_cases
    c = ["on" if past_cases.arm(d, "ab") == "cases" else "off" for d in days]
    assert 150 < sum(1 for x, y in zip(a, c) if x == y) < 250                          # and of the past-cases A/B


def test_no_arm_runs_until_the_config_says_so_and_the_bar_cannot_sit_below_70():
    assert SingleStockBarConfig().mode == "off"
    assert arms.drawn(ArmsConfig(), DAY) == {} and arms.drawn(None, DAY) == {}
    assert arms.fields({}) == {} and arms.fields(ON) == {"arms": ON}
    assert arms.drawn(_ai().planner.arms, DAY) == ON
    with pytest.raises(Exception):
        SingleStockBarConfig(min_confidence=65)
    assert planner.BAR_REFUSAL == arms.BAR_REFUSAL
    assert set(arms.LABELS) == set(arms.NAMES)


# -- the rule -------------------------------------------------------------------------------

def _market(bar=70, fund=None):
    return planner.Market(trend="range", risk="risk_on", trends={"AAPL": "up", "SPY": "up", "QQQ": "up"},
                          defensive=frozenset(CFG.defensive), inverse=lambda s: False, stock_bar=bar,
                          funds=frozenset(CFG.universe_funds), fund=fund)


def _check(it, market):
    return planner.validate(it, tid="T1", now=OPEN - timedelta(minutes=9), market=market,
                            universe=UNIVERSE | {"GLD"}, cfg=CFG, ai=AI, outside_used=0, armed=(), plan="premarket",
                            reference=D("100"))


def test_a_single_company_needs_confidence_70_and_a_stated_catalyst_and_funds_are_unchanged():
    m = _market()
    low = _check(item(confidence=65, catalyst="earnings on the 28th"), m)
    assert not low.ok and low.reason.startswith(planner.BAR_BLIND) and "65 below 70" in low.reason
    assert planner.BAR_BLIND.startswith(arms.BAR_REFUSAL)
    # no catalyst is checked first: that rule is the one the prompt states
    assert _check(item(confidence=55), m).reason == arms.BAR_REFUSAL + "no catalyst stated for a single company"
    bare = _check(item(confidence=80), m)
    assert not bare.ok and bare.reason == arms.BAR_REFUSAL + "no catalyst stated for a single company"
    assert not _check(item(confidence=80, catalyst="   "), m).ok
    good = _check(item(confidence=70, catalyst="earnings on the 28th"), m)
    assert good.ok and good.trigger.catalyst == "earnings on the 28th"
    # an option on a single company is a single company
    put = _check(item(instrument="put", direction="down", confidence=60, catalyst="guidance cut"), m)
    assert not put.ok and put.reason.startswith(arms.BAR_REFUSAL)
    # funds, index products and options on them: unchanged
    assert _check(item(symbol="SPY", instrument="etf", confidence=55), m).ok
    assert _check(item(symbol="QQQ", instrument="call", confidence=55), m).ok
    assert _check(item(symbol="GLD", instrument="etf", confidence=55, outside_universe=""), m).ok
    # no bar (the control side, or the arm off): as before
    assert _check(item(confidence=55), _market(bar=None)).ok


def test_a_fund_is_what_the_broker_calls_one_and_an_unknown_name_reads_as_a_company():
    names = {"XYZ": True}
    m = _market(fund=lambda s: names.get(s, False))
    # a company labelled "etf" does not dodge the bar
    dodge = _check(item(instrument="etf", confidence=55), m)
    assert not dodge.ok and dodge.reason.startswith(arms.BAR_REFUSAL)
    assert m.single_name("etf", "AAPL") and not m.single_name("etf", "XYZ") and not m.single_name("call", "SPY")
    # with no broker lookup (the evening draft's unit), the label decides; the morning re-checks
    assert not _market().single_name("etf", "AAPL") and _market().single_name("stock", "AAPL")
    # ... except a name on the liquid-stock list: a company whatever it is labelled
    listed = planner.Market(trend="range", risk="risk_on", trends={"AAPL": "up"}, defensive=frozenset(CFG.defensive),
                            inverse=lambda s: False, stock_bar=70, funds=frozenset(CFG.universe_funds),
                            companies=frozenset({"AAPL"}))
    assert listed.single_name("etf", "AAPL") and not listed.single_name("etf", "SPY")
    assert _check(item(instrument="etf", confidence=55, catalyst="earnings on the 28th"), listed).reason.startswith(
        planner.BAR_BLIND)


# -- the prompts ----------------------------------------------------------------------------

def test_the_control_side_and_the_arm_off_leave_every_prompt_byte_identical():
    ai = _ai()
    for build in (system_prompt, prep.evening_system, prep.morning_system):
        base = build(ai)
        assert build(ai, None) == base and build(ai, {}) == base and build(ai, OFF) == base
        on = build(ai, ON)
        section = SINGLE_STOCK_SECTION
        assert on != base and on.replace(section, "") == base                    # the section is added, nothing moves
        # the catalyst rule is stated; the confidence bar never is (told the number, the model scored to it)
        assert "must name its catalyst" in section and "is NOT a catalyst" in section and "Never invent one" in section
        assert "70" not in section and "confidence" not in section.lower() and "{" not in section
        assert on.index("SINGLE COMPANIES") < on.index("NEWS\n")
    # nothing about results, the account or a target reaches the section (Constraint #6)
    for word in ("p&l", "profit", "loss", "account value", "behind", "target of", "performance"):
        assert word not in SINGLE_STOCK_SECTION.lower()


# -- the engine -----------------------------------------------------------------------------

def _plan_engine(tmp_path, mode):
    clock = Clock(OPEN - timedelta(minutes=9))
    eng, trader, entered = engine(tmp_path, [100.0] * 20 + [100.4] * 3, clock)
    trader.config = _ai(mode)
    from lab.planner import Regime
    eng.universe = lambda day: (["SPY", "QQQ"], ["AAPL"])
    eng.inputs = lambda now, funds, stocks, intraday: (Regime(), [], [], {})
    eng.brief_text = lambda: None
    systems = []
    plan = {"regime": {"trend": "trend_up", "risk": "risk_on"},
            "watchlist": [item(confidence=60), item(symbol="SPY", instrument="etf", confidence=55, setup="vwap_gap"),
                          item(symbol="QQQ", instrument="call", confidence=75, catalyst="rate decision")]}

    def scan(system, user, tool):
        systems.append(system)
        return SimpleNamespace(structured=plan, model="m", cost_usd=D("0"), token_cost_usd=D("0"), searches=0,
                               input_tokens=0, output_tokens=0, transcript_hash="h", stop_reason="tool_use")
    trader.llm = SimpleNamespace(scan=scan)
    trader._mark_scan = lambda now, label: None
    trader.spent_today = lambda day: D("0")
    eng.affordable = lambda trigger, item, **kw: (trigger, "")
    return eng, trader, clock, systems, entered


def test_off_nothing_is_recorded_and_on_the_pass_the_triggers_and_the_position_carry_the_side(tmp_path):
    eng, trader, clock, systems, _ = _plan_engine(tmp_path / "off", "off")
    eng.plan_step(clock.now, "premarket")
    ledger = trader.account.ledger
    assert "arms" not in ledger.events(["plan_pass"])[-1]
    assert all("arms" not in e for e in ledger.events(["trigger_armed", "trigger_refused"]))
    assert {e["trigger"]["symbol"] for e in ledger.events(["trigger_armed"])} == {"AAPL", "SPY", "QQQ"}
    assert "SINGLE COMPANIES" not in systems[-1]

    eng, trader, clock, systems, entered = _plan_engine(tmp_path / "on", "always")
    eng.plan_step(clock.now, "premarket")
    ledger = trader.account.ledger
    assert ledger.events(["plan_pass"])[-1]["arms"] == ON and "SINGLE COMPANIES" in systems[-1]
    armed = ledger.events(["trigger_armed"])
    assert {e["trigger"]["symbol"] for e in armed} == {"SPY", "QQQ"} and all(e["arms"] == ON for e in armed)
    (refused,) = ledger.events(["trigger_refused"])
    assert refused["item"]["symbol"] == "AAPL" and refused["reason"].startswith(arms.BAR_REFUSAL)
    assert refused["arms"] == ON


def test_a_fired_trigger_tags_its_position_with_the_days_sides(tmp_path):
    eng, trader, clock, _, entered = _plan_engine(tmp_path, "always")
    eng.apply({"regime": {"trend": "trend_up", "risk": "risk_on"},
               "watchlist": [item(confidence=75, catalyst="earnings")]}, clock.now, "premarket", sorted(UNIVERSE),
              {"AAPL": D("100")}, [])
    clock.now = OPEN + timedelta(minutes=21, seconds=5)
    eng.watch(clock.now)
    assert entered and entered[0][1]["arms"] == ON
    # the decay alarm reads the side off the position
    from lab import decay
    sides = decay.arm_sides([dict(event="position_opened", pid="p1", arms=ON)])
    assert sides == {"p1": ON}


def test_the_shipped_config_validates():
    shipped = LabConfig.load().ai_trader.planner.arms.single_stock_bar
    assert shipped.min_confidence == 70 and shipped.mode in ("off", "ab")


# -- the weekly report ------------------------------------------------------------------------

def _events():
    def at(day, hour=14):
        return f"2026-12-{day:02d}T{hour}:30:00+00:00"
    rows = []
    for day, side in ((22, "on"), (23, "off"), (24, "on")):
        sides = {"single_stock_bar": side}
        rows.append(dict(event="plan_pass", at=at(day), arms=sides, watchlist=[
            dict(symbol="AAPL", instrument="stock", confidence=75), dict(symbol="MSFT", instrument="call", confidence=60),
            dict(symbol="SPY", instrument="etf", confidence=55), dict(symbol="QQQ", instrument="call", confidence=55)]))
        rows.append(dict(event="plan_pass", at=at(day, 17), arms=sides, watchlist=[]))
        rows.append(dict(event="trigger_armed", at=at(day), tid=f"t{day}", arms=sides))
        if side == "on":
            rows.append(dict(event="trigger_refused", at=at(day), arms=sides,
                             reason=arms.BAR_REFUSAL + "confidence 60 below 70 for a single company"))
            rows.append(dict(event="trigger_refused", at=at(day), arms=sides, reason="reward:risk 1.50 below 2.0"))
        rows.append(dict(event="position_opened", at=at(day, 15), pid=f"p{day}", arms=sides))
    rows.append(dict(event="position_opened", at=at(24, 16), pid="open", arms={"single_stock_bar": "on"}))
    rows.append(dict(event="position_opened", at=at(21), pid="before"))             # before the arm: not counted
    return rows


def test_the_report_counts_each_side_and_says_it_in_plain_words():
    from dashboard import plain
    from lab import arms_report

    found = arms_report.report(_events(), {"p22": 0.5, "p23": -1.0, "p24": None, "before": 2.0},
                               funds={"SPY", "QQQ"}, bar=70)
    on, off = found["single_stock_bar"]["on"], found["single_stock_bar"]["off"]
    assert (on.days, on.passes, on.armed, on.refused_by_arm, on.refused_other) == (2, 4, 2, 2, 2)
    assert (on.opened, on.closed, on.measured, on.won, on.mean_r) == (3, 2, 1, 1, 0.5)   # p24: closed, risk undefined
    assert (off.days, off.opened, off.closed, off.mean_r, off.refused_by_arm) == (1, 1, 1, -1.0, 0)
    assert (on.single_proposed, on.single_at_bar, off.single_proposed, off.single_at_bar) == (4, 2, 2, 1)
    text = arms_report.words("single_stock_bar", found["single_stock_bar"])
    assert text.startswith("Test, single stocks need more conviction: 2 days with the change and 1 without.")
    assert "earned 50¢ per $1 risked" in text and "lost $1.00 per $1 risked" in text
    assert "turned away 2 single-company ideas" in text and "Too few trades to compare yet (20 a side needed)." in text
    assert plain.code_speak(text) == []
    block = arms_report.lines(found)
    assert block[0].startswith("A/B ARMS") and any("refused by the bar 2" in line for line in block)
    assert arms_report.lines({}) == [] and arms_report.card_line({}) == ""
    (row,) = arms_report.as_dicts(found)
    assert row["name"] == "single_stock_bar" and row["words"] == text and row["sides"]["on"]["days"] == 2


def test_progress_shows_each_test_in_plain_words_on_the_ai_trader_only():
    from dashboard import plain, progress
    from lab import arms_report

    found = arms_report.report(_events(), {"p22": 0.5, "p23": -1.0}, funds={"SPY", "QQQ"})
    (card,) = progress.arms_cards({"arms": arms_report.as_dicts(found)})
    assert "Single stocks need more conviction" in card and "2 days with the change and 1 without" in card
    assert plain.code_speak(card) == []
    assert progress.arms_cards({}) == []


def test_the_golden_counts_the_bars_confidence_refusals_apart_and_never_as_a_failure():
    from lab.__main__ import _bar_apart

    problems = ["premarket refused V: single-stock bar: confidence 62 below 70 for a single company",
                "premarket refused MA: single-stock bar: no catalyst stated for a single company",
                "premarket refused XLF: a long against the trend_down/risk_on regime: allowed only tagged contrarian"]
    kept, by_bar = _bar_apart(problems, ("single_stock_bar",))
    assert by_bar == problems[:1] and kept == problems[1:]
    assert _bar_apart(problems, ()) == (problems, []) and _bar_apart(problems, ("rules_first",)) == (problems, [])


def test_only_the_friday_board_reads_the_arms_report_and_the_coin_reads_no_results():
    import ast
    from pathlib import Path

    src = Path(__file__).resolve().parents[1] / "src"

    def imports(path):
        out = set()
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                out |= {a.name for a in node.names}
            elif isinstance(node, ast.ImportFrom) and node.module:
                out.add(node.module)
                out |= {f"{node.module}.{a.name}" for a in node.names}
        return out

    allowed = {src / "lab" / "scoreboard_run.py", src / "lab" / "arms_report.py"}
    users = [p.relative_to(src).as_posix() for p in src.rglob("*.py") if p not in allowed
             and any(m == "lab.arms_report" or m.startswith("lab.arms_report.") for m in imports(p))]
    assert users == []
    # the coin and the ledger fields are stdlib only: nothing of results can reach a prompt through them
    assert not {m for m in imports(src / "lab" / "arms.py")
                if m.split(".")[0] in ("lab", "execution", "learning", "orchestrator", "research", "dashboard")}
