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

def _fill(pid, qty="1"):
    """The entry order's fill: a position counts as opened only with one (human ruling 2026-12-30, item 3)."""
    return dict(event="settled", side="buy", pid=pid, filled_qty=qty, avg_price="1" if qty != "0" else "0")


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
    rows += [_fill(pid) for pid in ("p22", "p23", "p24", "open", "before")]
    # an entry order that never filled is no trade (human ruling 2026-12-30, item 3): not counted as opened
    rows += [dict(event="position_opened", at=at(24, 17), pid="never", arms={"single_stock_bar": "on"}),
             _fill("never", "0"), dict(event="position_closed", at=at(24, 17), pid="never", reason="entry_unfilled")]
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
    # human ruling 2026-12-22, third: under 20 closed trades a side, "too early to compare" and the counts only
    assert text.startswith("Test, funds only (in practice): Too early to compare. With the change: 2 sessions and "
                           "2 closed trades (1 with a measurable result). Without it: 1 session and 1 closed trade. "
                           "Each side needs 20 closed trades before the two are compared.")
    assert not any(word in text for word in ("earned", "lost", "on average", "95%", "gap", "¢"))
    assert "turned away 2 single-company ideas; 2 of the 4 proposed on its days were confident enough" in text
    assert "in practice those days trade funds only" in text
    assert "3 sessions of 60 so far: nothing is adopted or retired before 60, and a verdict also needs 20 closed trades on each side." in text
    assert plain.code_speak(text) == []
    block = arms_report.lines(found)
    assert block[0].startswith("A/B ARMS") and any("refused by the bar 2" in line for line in block)
    assert not any("mean " in line or "won " in line or "[95% " in line for line in block[1:-1])
    assert "  on - off: too early to compare (under 20 closed trades a side)" in block
    assert arms_report.lines({}) == [] and arms_report.card_line({}) == ""
    (row,) = arms_report.as_dicts(found)
    assert row["name"] == "single_stock_bar" and row["words"] == text and row["sides"]["on"]["days"] == 2
    # the underlying numbers are kept in the row, unshown
    assert row["comparable"] is False and row["sides"]["on"]["mean_r"] == 0.5 and row["sides"]["off"]["mean_r"] == -1.0


def test_progress_shows_each_test_in_plain_words_on_the_ai_trader_only():
    from dashboard import plain, progress
    from lab import arms_report

    found = arms_report.report(_events(), {"p22": 0.5, "p23": -1.0}, funds={"SPY", "QQQ"})
    (card,) = progress.arms_cards({"arms": arms_report.as_dicts(found)})
    assert "Funds only (in practice)" in card and "Too early to compare. With the change: 2 sessions" in card
    assert "95%" not in card and "on average" not in card and "¢" not in card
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


# -- how the tests are read (human rulings 2026-12-21, night) ------------------------------------

def test_nothing_is_compared_before_20_a_side_then_the_gap_carries_its_95_range_as_a_first_look():
    from dashboard import plain, progress
    from lab import arms_report

    def side(values, days):
        s = arms_report.Side(days=days, closed=len(values), values=list(values))
        arms_report._settle(s)
        return s
    assert arms_report.gap([0.5], [0.1, 0.2]) is None and arms_report.gap([], []) is None
    few = {"on": side([0.5, -1.0, 0.25], 4), "off": side([-1.0, -0.5, 0.75], 5)}
    diff, low, high = arms_report.gap(few["on"].values, few["off"].values)
    assert low <= diff <= high and arms_report.gap(few["on"].values, few["off"].values) == (diff, low, high)
    # human ruling 2026-12-22, third (a display fault): under 20 closed trades on each side no average, no
    # difference and no range is shown anywhere, only "too early to compare" with each side's counts
    text = arms_report.reading(few)
    assert text.startswith(" Too early to compare: each side needs 20 closed trades first.")
    assert "95%" not in text and "gap" not in text and "¢" not in text
    assert "9 sessions of 60 so far: nothing is adopted or retired before 60, and a verdict also needs 20 closed trades on each side." in text
    # one side at 20 is not enough: BOTH sides need their 20
    uneven = {"on": side([1.0, 0.8, 1.2, 0.9] * 5, 22), "off": side([-1.0, -0.8, -0.6, -0.9] * 4 + [-1.0] * 3, 21)}
    assert (uneven["on"].measured, uneven["off"].measured) == (20, 19) and not arms_report.comparable(uneven)
    for name in (*arms.NAMES, arms_report.PAST_CASES):
        shown = arms_report.words(name, uneven)
        assert shown.startswith(f"Test, {arms_report.label_of(name)}: Too early to compare. With the change: "
                                f"22 sessions and 20 closed trades. Without it: 21 sessions and 19 closed trades."), name
        assert not any(word in shown for word in ("earned", "lost", "on average", "95%", "The gap", "¢")), name
        board = arms_report.lines({name: uneven})
        assert "  on - off: too early to compare (under 20 closed trades a side)" in board, name
        assert not any("mean " in x or "won " in x or "[95% " in x for x in board[1:-1]), name
        assert arms_report.card_line({name: uneven}) == shown
        (row,) = arms_report.as_dicts({name: uneven})
        # the figures are still carried in the feed's row; Progress shows none of them
        assert row["comparable"] is False and row["gap"] is not None and row["sides"]["on"]["mean_r"] is not None
        (card,) = progress.arms_cards({"arms": [row]})
        assert "Too early to compare" in card and "95%" not in card and "¢" not in card and "on average" not in card
        assert plain.code_speak(card) == [], name
    # 20 a side: a first look, and still nothing adopted or retired before 60 sessions
    many = {"on": side([1.0, 0.8, 1.2, 0.9] * 5, 22), "off": side([-1.0, -0.8, -0.6, -0.9] * 5, 21)}
    text = arms_report.reading(many)
    assert "in favour of the days with the change" in text and "could still be luck" not in text
    assert "20 closed trades a side is a first look, not a verdict." in text
    assert "43 sessions of 60 so far: nothing is adopted or retired before 60, and a verdict also needs 20 closed trades on each side." in text
    done = {"on": side([1.0, 0.8] * 10, 31), "off": side([-1.0, 0.9] * 10, 30)}
    assert ("60 sessions and 20 closed trades on each side are in: it is yours to rule on."
            in arms_report.reading(done))
    # human ruling 2026-12-22: 60 sessions alone are no verdict; it also needs 20 closed trades a side
    thin = {"on": side([0.5, -1.0, 0.25], 31), "off": side([-1.0, -0.5, 0.75], 30)}
    assert ("60 sessions are in, but a verdict also needs 20 closed trades on each side (3 and 3 so far)."
            in arms_report.reading(thin))
    assert "yours to rule on" not in arms_report.reading(thin)
    assert "in favour of the days without the change" in arms_report.reading({"on": many["off"], "off": many["on"]})
    # the faster market call's replays were permission to test, never evidence
    fast = arms_report.words("fast_market_call", few)
    assert "permission to test it, not evidence that it works" in fast
    for name in arms.NAMES:
        assert plain.code_speak(arms_report.words(name, few)) == [], name
        assert plain.code_speak(arms_report.words(name, many)) == [], name
    (row,) = arms_report.as_dicts({"fast_market_call": few})
    assert row["gap"] == {"diff": diff, "low": low, "high": high} and row["comparable"] is False
    # from 20 a side: the averages, the gap and its range, on the words, the board and the row
    shown = arms_report.words("rules_first", many)
    assert shown.startswith("Test, ideas come from fixed rules and the AI chooses among them: 22 days with the change "
                            "and 21 without. With it, 20 trades closed and on average earned ")
    assert "; without it, 20 closed and on average lost " in shown
    assert "with a 95% range from" in shown and "Too early to compare" not in shown
    board = arms_report.lines({"rules_first": many})
    assert any(line.startswith("  on - off: ") and "[95% " in line for line in board)
    assert any("won 20/20, mean +0.9" in line for line in board)
    assert arms_report.as_dicts({"rules_first": many})[0]["comparable"] is True


def _both_events():
    def at(day, hour=14):
        return f"2026-12-{day:02d}T{hour}:30:00+00:00"
    both, alone, off = ({"single_stock_bar": "on", "rules_first": "on"}, {"single_stock_bar": "off", "rules_first": "on"},
                        {"single_stock_bar": "on", "rules_first": "off"})
    leaders = ["NVDA", "DELL", "TGT"]
    rows = [
        # 12-23: both on. Two leader ideas proposed: one turned away by the bar, one by another rule
        dict(event="plan_pass", at=at(23), arms=both, leaders=leaders,
             watchlist=[dict(symbol="NVDA", instrument="stock", confidence=62),
                        dict(symbol="DELL", instrument="call", confidence=58),
                        dict(symbol="SPY", instrument="etf", confidence=55)]),
        dict(event="trigger_refused", at=at(23), arms=both, item=dict(symbol="NVDA"),
             reason=arms.BAR_REFUSAL + "confidence 62 below 70 for a single company"),
        dict(event="trigger_refused", at=at(23), arms=both, item=dict(symbol="DELL"),
             reason="reward:risk 1.50 below 2.0"),
        dict(event="trigger_armed", at=at(23), arms=both, trigger=dict(symbol="SPY", direction="up")),
        dict(event="position_opened", at=at(23, 15), pid="b1", arms=both),
        # 12-28: rules-first alone. One leader armed, a second turned away by the one-outside-name limit,
        # a third for carrying no justification
        dict(event="plan_pass", at=at(28), arms=alone, leaders=leaders,
             watchlist=[dict(symbol="NVDA", instrument="stock", confidence=62),
                        dict(symbol="DELL", instrument="stock", confidence=60),
                        dict(symbol="TGT", instrument="stock", confidence=60)]),
        dict(event="plan_pass", at=at(28, 17), arms=alone, leaders=leaders, watchlist=[]),
        dict(event="trigger_armed", at=at(28), arms=alone, trigger=dict(symbol="NVDA", direction="up")),
        dict(event="trigger_refused", at=at(28), arms=alone, item=dict(symbol="DELL"),
             reason="DELL is outside the universe: today's 1 exception is used"),
        dict(event="trigger_refused", at=at(28), arms=alone, item=dict(symbol="TGT"),
             reason="TGT is outside the universe and carries no justification"),
        dict(event="trigger_refused", at=at(28), arms=alone, item=dict(symbol="XOM"),
             reason="XOM is outside the universe: today's 1 exception is used"),      # not a leader: not counted
        dict(event="position_opened", at=at(28, 15), pid="a1", arms=alone),
        dict(event="position_opened", at=at(28, 16), pid="a2", arms=alone),
        # 12-24: rules-first off. Nothing of the overlap
        dict(event="plan_pass", at=at(24), arms=off, watchlist=[dict(symbol="NVDA", instrument="stock")]),
        dict(event="position_opened", at=at(24, 15), pid="o1", arms=off),
        # an entry that never filled on a rules-first day: not counted as opened
        dict(event="position_opened", at=at(28, 17), pid="a3", arms=alone), _fill("a3", "0"),
        _fill("b1"), _fill("a1"), _fill("a2"), _fill("o1")]
    return rows


def test_the_days_with_both_tests_on_are_reported_apart_and_the_leaders_are_counted():
    from dashboard import plain
    from lab import arms_report

    results = {"b1": 0.5, "a1": -1.0, "a2": 0.25, "o1": 2.0}
    held = {date(2026, 12, 23): {"TGT", "KO"}, date(2026, 12, 28): {"TGT", "KO"}}
    found = arms_report.overlap(_both_events(), results, held_for=lambda day: held.get(day))
    assert (found.both.days, found.both.opened, found.both.closed, found.both.mean_r) == (1, 1, 1, 0.5)
    assert (found.alone.days, found.alone.opened, found.alone.closed) == (1, 2, 2)
    assert abs(found.alone.mean_r + 0.375) < 1e-9
    # on the day with both, the bar stood in front of the leaders
    assert (found.proposed_both, found.by_bar_both, found.armed_both) == (2, 1, 0)
    lead = found.leaders
    assert (lead.days, lead.listed, lead.names, lead.proposed, lead.armed) == (2, 6, 3, 5, 1)
    assert (lead.by_bar, lead.by_limit, lead.no_reason, lead.other) == (1, 1, 1, 1)
    assert (lead.held_known, lead.held, lead.held_names) == (6, 2, 1)       # TGT, on each of the two days
    text = arms_report.overlap_words(found)
    assert "It ran on 1 day when the funds-only test was also on and 1 day when it was not" in text
    assert "On the days with both, the AI proposed 2 leader ideas: 1 turned away by the funds-only test, 0 armed." in text
    # human ruling 2026-12-22, third: the two groups of days are not compared before 20 closed trades in each
    assert "Trades from days with both: 1 closed. Trades from days with rules-first alone: 2 closed. Too early to compare the two." in text
    assert "on average" not in text and "¢" not in text
    assert "turned away a second leader 1 time in 2 days" in text
    assert "Of 6 leader slots listed, 2 were names the momentum rules' own monthly plan already holds." in text
    assert plain.code_speak(text) == []
    sides = arms_report.report(_both_events(), results)
    block = arms_report.lines(sides, found)
    assert any("days with the single-stock bar also on: 1 days, 1 opened, 1 closed (1 measured; too early to compare)"
               in x for x in block)
    assert any("by the one-outside-name limit 1" in x and "in the momentum sleeve's monthly plan 2 of 6" in x
               for x in block)
    rows = {r["name"]: r for r in arms_report.as_dicts(sides, found)}
    assert rows["rules_first"]["overlap"]["leaders"]["by_limit"] == 1 and "overlap" not in rows["single_stock_bar"]
    assert rows["rules_first"]["words"].endswith(text)
    assert text not in rows["single_stock_bar"]["words"]
    assert text in arms_report.card_line(sides, found)
    # the monthly plan unreadable: said, never a guess
    blind = arms_report.overlap(_both_events(), results, held_for=lambda day: None)
    assert blind.leaders.held_known == 0 and "could not be read" in arms_report.overlap_words(blind)
    # before rules-first has had a day: nothing
    assert arms_report.overlap([e for e in _both_events() if (e.get("arms") or {}).get("rules_first") != "on"],
                               results) is None
    assert arms_report.overlap_words(None) == ""


def test_the_runner_reads_the_months_plan_as_a_file_and_never_guesses(tmp_path, monkeypatch):
    import json

    import datasafety
    from lab import scoreboard_run

    (tmp_path / "momentum").mkdir()
    (tmp_path / "momentum" / "plan-2026-12.json").write_text(
        json.dumps({"targets": [{"symbol": "tgt"}, {"symbol": "KO"}]}), encoding="utf-8")
    monkeypatch.setattr(datasafety, "production_data_dir", lambda: tmp_path)
    held = scoreboard_run._plan_holder()
    assert held(date(2026, 12, 23)) == {"TGT", "KO"} and held(date(2026, 12, 31)) == {"TGT", "KO"}
    assert held(date(2027, 1, 4)) is None                                    # no plan for the month: unknown
    monkeypatch.setattr(datasafety, "production_data_dir", lambda: None)
    assert scoreboard_run._plan_holder()(date(2026, 12, 23)) is None


def test_a_session_counts_whichever_way_the_coin_fell_and_progress_shows_the_earliest_verdict_date():
    # human ruling 2026-12-22 (reading 4): a session counts toward the 60 when a plan was made that day
    # while the test was running, on or off; Progress shows each test's expected verdict date
    from datetime import date

    from dashboard import feed as feed_mod, plain, progress
    from lab import arms_report

    rows = [{"event": "plan_pass", "at": "2026-12-23T14:00:00+00:00", "arms": {"rules_first": "on"}},
            {"event": "plan_pass", "at": "2026-12-23T17:00:00+00:00", "arms": {"rules_first": "on"}},
            {"event": "plan_pass", "at": "2026-12-24T14:00:00+00:00", "arms": {"rules_first": "off"}}]
    start = date(2026, 12, 23)
    found = arms_report.report(rows, {}, names=("rules_first", "fast_market_call"))
    out = {r["name"]: r for r in arms_report.as_dicts(found, starts={"rules_first": start, "fast_market_call": start})}
    ran, idle = out["rules_first"], out["fast_market_call"]
    assert (ran["sessions"], ran["last_day"], ran["start"]) == (2, "2026-12-24", "2026-12-23")
    assert (ran["need_sessions"], ran["need_side"]) == (60, 20)
    # a test the config runs is listed before its first plan
    assert (idle["sessions"], idle["last_day"], idle["sides"]["on"]["days"]) == (0, None, 0)
    assert "2 sessions of 60 so far" in ran["words"] and "0 sessions of 60 so far" in idle["words"]
    # before the start: the 60th session counting the start as the first (Dec 25, Jan 1, Jan 18, Feb 15 closed)
    early = [dict(idle)]
    feed_mod.verdict_dates(early, [date(2026, 12, 21)], date(2026, 12, 22))
    assert early[0]["verdict_due"] == "2027-03-22"
    days = [date(2026, 12, 22), date(2026, 12, 23), date(2026, 12, 24)]
    both = [dict(ran), dict(idle)]
    feed_mod.verdict_dates(both, days, date(2026, 12, 24))
    # two sessions in: still March 22; a test that made no plan on those two days is two sessions later
    assert [a["verdict_due"] for a in both] == ["2027-03-22", "2027-03-24"]
    text = progress.verdict_words(both[0])
    assert text == (" Earliest verdict: about March 22, 2027, when it reaches 60 trading days, and only once each "
                    "side also has 20 closed trades (0 with the change and 0 without so far).")
    assert plain.code_speak(text) == []
    (card, _) = progress.arms_cards({"arms": both})
    assert "Earliest verdict: about March 22, 2027" in card
    # no estimate from the feed: no date line, never a wrong one
    assert progress.verdict_words(dict(ran)) == "" and progress.verdict_words({}) == ""
    # the 60 are in: the date gives way to what is still missing, then to "yours to rule on"
    full = dict(ran, sessions=60, verdict_due=None)
    assert "Its 60 trading days; a verdict waits for 20 closed trades on each side" in progress.verdict_words(full)
    full["sides"] = {"on": {"measured": 20}, "off": {"measured": 21}}
    assert progress.verdict_words(full) == " It has what a verdict needs: it is yours to rule on."
    done = [dict(full)]
    feed_mod.verdict_dates(done, days, date(2027, 3, 30))
    assert done[0]["verdict_due"] is None


def test_the_past_cases_test_keeps_the_rule_written_before_it_began_sixty_sessions_on_each_side():
    # human ruling 2026-12-22, later: a verdict rule written before a test started is kept. The
    # past-cases design (2026-12-10, 1.5) says "A verdict on R needs roughly 60 sessions per arm".
    # Ruled a FIXED threshold, not an estimate (2026-12-22, third): 60 sessions with past cases and
    # 60 without, plus the 20 closed trades a side every test is held to
    from datetime import date

    from dashboard import feed as feed_mod, plain, progress
    from lab import arms_report

    from pathlib import Path

    design = (Path(__file__).resolve().parents[1] / "docs" / "design"
              / "2026-12-10-library-selfheal-ux.md").read_text(encoding="utf-8")
    assert "A verdict on R needs roughly 60 sessions per arm" in design
    assert arms_report.PER_SIDE == ("past_cases",)
    rows = [{"event": "plan_pass", "at": "2026-12-14T14:00:00+00:00", "cases_arm": "cases"},
            {"event": "plan_pass", "at": "2026-12-14T17:00:00+00:00", "cases_arm": "cases"},
            {"event": "trigger_armed", "at": "2026-12-14T14:00:01+00:00", "tid": "t1", "cases_arm": "cases"},
            {"event": "position_opened", "at": "2026-12-14T15:00:00+00:00", "pid": "p1", "trigger_id": "t1"},
            {"event": "plan_pass", "at": "2026-12-15T14:00:00+00:00", "cases_arm": "control"},
            {"event": "trigger_armed", "at": "2026-12-15T14:00:01+00:00", "tid": "t2", "cases_arm": "control"},
            {"event": "position_opened", "at": "2026-12-15T15:00:00+00:00", "pid": "p2", "trigger_id": "t2"},
            {"event": "plan_pass", "at": "2026-12-16T14:00:00+00:00", "cases_arm": "cases"},
            # rows with no side: a plan from before the test, a position no trigger opened
            {"event": "plan_pass", "at": "2026-12-11T14:00:00+00:00"},
            {"event": "position_opened", "at": "2026-12-16T15:00:00+00:00", "pid": "p3"}]
    restated = arms_report.past_cases_rows(rows)
    assert len(restated) == 8 and all(set(r["arms"]) == {"past_cases"} for r in restated)
    found = arms_report.report(restated, {"p1": 0.5, "p2": -1.0, "p3": 2.0}, names=("past_cases",))
    on, off = found["past_cases"]["on"], found["past_cases"]["off"]
    assert (on.days, on.passes, on.armed, on.closed, on.mean_r) == (2, 3, 1, 1, 0.5)
    assert (off.days, off.passes, off.armed, off.closed, off.mean_r) == (1, 1, 1, 1, -1.0)
    text = arms_report.words("past_cases", found["past_cases"])
    assert text.startswith("Test, similar past cases shown in the plan: Too early to compare. With the change: "
                           "2 sessions and 1 closed trade. Without it: 1 session and 1 closed trade.")
    assert ("2 sessions with the change and 1 without, of the 60 each side needs (the rule written before this test "
            "began): nothing is adopted or retired before then, and a verdict also needs 20 closed trades on each "
            "side.") in text
    assert "95%" not in text and "on average" not in text and plain.code_speak(text) == []

    def side(values, days):
        s = arms_report.Side(days=days, closed=len(values), values=list(values))
        arms_report._settle(s)
        return s
    # 60 sessions in all is NOT enough here: each side needs its own 60
    lopsided = {"on": side([1.0, 0.8] * 10, 61), "off": side([-1.0, 0.9] * 10, 59)}
    assert "of the 60 each side needs" in arms_report.reading(lopsided, per_side=True)
    assert "yours to rule on" in arms_report.reading(lopsided)                     # the other tests' rule
    thin = {"on": side([0.5] * 3, 60), "off": side([0.5] * 3, 60)}
    assert ("60 sessions on each side are in, but a verdict also needs 20 closed trades on each side (3 and 3 so far)."
            in arms_report.reading(thin, per_side=True))
    full = {"on": side([1.0, 0.8] * 10, 60), "off": side([-1.0, 0.9] * 10, 60)}
    done = arms_report.reading(full, per_side=True)
    assert "it is yours to rule on" in done and "with a 95% range from" in done
    # the feed's row and the date: the shorter side's sessions, and about twice what it lacks to go
    (row,) = arms_report.as_dicts(found, starts={"past_cases": date(2026, 12, 14)})
    assert (row["per_side"], row["sessions"], row["need_sessions"], row["need_side"]) == (True, 1, 60, 20)
    assert (row["label"], row["start"], row["last_day"]) == ("similar past cases shown in the plan", "2026-12-14",
                                                             "2026-12-16")
    feed_mod.verdict_dates([row], [date(2026, 12, 16)], date(2026, 12, 16))
    from dashboard import experiments
    assert row["verdict_due"] == experiments.add_sessions(date(2026, 12, 16), 118).isoformat()
    line = progress.verdict_words(row)
    assert ("when each side reaches 60 trading days (2 with the change and 1 without so far; the rule written before "
            "this test began), and only once each side also has 20 closed trades") in line
    assert line.startswith(" Earliest verdict: about June") and plain.code_speak(line) == []
    (card,) = progress.arms_cards({"arms": [row]})
    assert "Similar past cases shown in the plan" in card and "Earliest verdict: about June" in card
    assert plain.code_speak(card) == []
    # the three arms keep their own rule: 60 sessions in all
    assert not arms_report.as_dicts({"rules_first": lopsided})[0]["per_side"]
