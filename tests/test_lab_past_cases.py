"""PAST CASES IN PLANS (human rulings 2026-12-10, items 1-2; option A, ruling
2026-12-10, night, item 2): the day's arm, the loader over the trade
library's case files, option A's matching, the block's wording (no dollars, no
P&L, anecdotes), the plan passes' wiring and the import fence."""
from __future__ import annotations

import ast
from datetime import date, timedelta
from decimal import Decimal as D
from pathlib import Path
from types import SimpleNamespace

import pytest

from lab import library, past_cases as pc
from lab.config import LabConfig, PastCasesConfig
from test_lab_planner import AI, CFG, DAY, OPEN, Clock, engine, item

SRC = Path(__file__).resolve().parents[1] / "src" / "lab" / "past_cases.py"


def trade(case, symbol, *, setup="orb", trend="trend_up", risk="risk_on", instrument="stock", direction="long",
          day="2026-11-20", r=-1.0, excess=-1.2, lesson="Wait for the retest.", thesis="Breakout on volume."):
    at = f"{day}T15:00:00+00:00"
    return [library.Part(case, "pre_trade", "pre_trade", at, {"plan": {
                "symbol": symbol, "instrument": instrument, "direction": direction, "setup": setup,
                "regime_trend": trend, "regime_risk": risk, "thesis": thesis, "at": at, "qty": "10",
                "limit": "123.45"}}),
            library.Part(case, "exit", "exit", f"{day}T20:00:00+00:00",
                         {"reason": "stop", "r": r, "pnl": "-4321.00", "risk_nav_share": 0.02}),
            library.Part(case, "grade", "grade", f"{day}T21:00:00+00:00", {"excess": excess, "status": "graded"}),
            library.Part(case, "review", "review", f"{day}T22:00:00+00:00", {"lesson": lesson})]


def refused(case, symbol, *, day="2026-11-21", excess=2.0, instrument="call", direction="long"):
    return [library.Part(case, "pre_trade", "pre_trade", f"{day}T15:00:00+00:00", {
                "proposal": {"symbol": symbol, "instrument": instrument, "direction": direction,
                             "thesis": "Beat on $1.2B of revenue.", "day": day},
                "refusal": {"reason": "anti_chase: 1.4 ATR"}}),
            library.Part(case, "grade", "grade", f"{day}T21:00:00+00:00", {"excess": excess, "status": "graded"})]


def build(tmp_path, *groups):
    library.sync(tmp_path, [p for g in groups for p in g])
    return pc.load(tmp_path)


def test_the_arm_is_drawn_once_per_session_day_and_off_means_none():
    days = [date(2026, 12, 1) + timedelta(days=i) for i in range(60)]
    arms = [pc.arm(d, "ab", 0.5) for d in days]
    assert arms == [pc.arm(d, "ab", 0.5) for d in days]            # the draft, the morning and re-plans share it
    assert set(arms) == {"cases", "control"}
    assert pc.arm(DAY, "off") is None and pc.arm(DAY, "always") == "cases"
    assert pc.arm(DAY, "ab", 1.0) == "cases" and pc.arm(DAY, "ab", 0.0) == "control"


def test_the_folder_rule_is_the_librarys():
    for case in ("idea-2026-11-20-10:45-AAPL", "a b/c", "pid_1.x"):
        assert pc._folder(case) == library.folder(case)


def test_the_loader_reads_closed_trades_and_graded_refusals_and_skips_open_and_unfilled(tmp_path):
    cases = build(tmp_path,
                  trade("p1", "AAPL"),
                  refused("idea-2026-11-21-10:45-NVDA", "NVDA"),
                  [library.Part("p2", "pre_trade", "pre_trade", "2026-11-22T15:00:00+00:00",
                                {"plan": {"symbol": "MSFT", "at": "2026-11-22T15:00:00+00:00"}})],      # still open
                  [library.Part("p3", "pre_trade", "pre_trade", "2026-11-23T15:00:00+00:00",
                                {"plan": {"symbol": "AMD", "at": "2026-11-23T15:00:00+00:00"}}),
                   library.Part("p3", "exit", "exit", "2026-11-23T16:00:00+00:00",
                                {"reason": "entry_unfilled", "r": None, "filled": False})])          # never filled
    assert [(c.case, c.kind) for c in cases] == [("p1", "trade"), ("idea-2026-11-21-10:45-NVDA", "refused")]
    t, r = cases
    assert t.lost is True and "-1.00 per unit of risk" in t.outcome and "-1.2 points against SPY" in t.outcome
    assert r.lost is False and "not taken (anti_chase: 1.4 ATR)" in r.outcome and r.direction == "up"


def test_option_a_ranks_setup_and_regime_then_setup_then_instrument_newest_first_one_per_symbol(tmp_path):
    cases = build(tmp_path,
                  trade("a", "AAPL", setup="orb", trend="trend_down", risk="risk_off", day="2026-11-10"),
                  trade("b", "MSFT", setup="orb", trend="trend_up", risk="risk_on", day="2026-11-05"),
                  trade("c", "NVDA", setup="orb", trend="trend_up", risk="risk_on", day="2026-11-12"),
                  trade("d", "NVDA", setup="orb", trend="trend_up", risk="risk_on", day="2026-11-14"),
                  trade("e", "XLE", setup="vwap_gap", instrument="put", direction="short", day="2026-11-15"),
                  trade("f", "AMD", setup="vwap_gap", trend="trend_up", risk="risk_on", day="2026-11-16"))
    ref = pc.Ref(setup="orb", trend="trend_up", risk="risk_on", instrument="stock", direction="up")
    chosen = pc.select(cases, [ref], limit=5)
    # rank 1 newest first (d, then b: c is NVDA again), then rank 2 (a), then rank 3 (f: a stock going up)
    assert [c.case for c in chosen] == ["d", "b", "a", "f"]
    put = pc.Ref(setup="failed_breakout", instrument="put", direction="down")
    assert [c.case for c in pc.select(cases, [put], limit=5)] == ["e"]
    # two triggers share the slots round robin
    both = pc.select(cases, [ref, put], limit=3)
    assert [c.case for c in both] == ["d", "e", "b"]


def test_with_nothing_to_match_the_latest_regime_takes_one_case_per_setup(tmp_path):
    cases = build(tmp_path,
                  trade("a", "AAPL", setup="orb", day="2026-11-10"),
                  trade("b", "MSFT", setup="orb", day="2026-11-12"),
                  trade("c", "NVDA", setup="vwap_gap", day="2026-11-11"),
                  trade("d", "XLE", setup="trend_pullback", trend="range", day="2026-11-13"))
    chosen = pc.select(cases, [], trend="trend_up", risk="risk_on", limit=5)
    assert [c.case for c in chosen] == ["b", "c"]
    assert pc.select(cases, [], limit=5) == []                      # no regime call yet: nothing


def test_the_block_counts_masks_dollars_and_never_shows_pnl_or_prices(tmp_path):
    cases = build(tmp_path,
                  trade("a", "AAPL", lesson="Lost $4,321 waiting; $12.50 stop was too tight.",
                        thesis="Guides $3.2B revenue."),
                  trade("b", "MSFT", r=1.5, excess=2.0),
                  refused("idea-2026-11-21-10:45-NVDA", "NVDA", instrument="stock"))
    ref = pc.Ref(setup="orb", trend="trend_up", risk="risk_on", instrument="stock", direction="up")
    text = pc.render(cases, pc.select(cases, [ref]), [ref])
    assert text.startswith(pc.BEGIN) and text.endswith(pc.END) and "anecdotes" in text
    assert "orb, trend_up/risk_on: 2 similar cases, 1 lost (taken 2: 1 won; refused 0)" in text
    assert "4,321" not in text and "12.50" not in text and "3.2B" not in text and "$…" in text
    assert "4321" not in text and "123.45" not in text and "pnl" not in text.lower()
    assert "NOT TAKEN" in text                                     # the refusal matched by instrument and direction
    assert pc.render(cases, [], [ref]) is None


def test_the_config_is_off_by_default_and_bounded():
    assert PastCasesConfig().mode == "off"
    shipped = LabConfig.load().ai_trader.planner.past_cases       # human ruling 2026-12-11: ab from 12-14
    assert shipped.mode == "ab" and shipped.start == date(2026, 12, 14)
    assert pc.arm(date(2026, 12, 11), shipped.mode, shipped.share, shipped.start) is None
    assert pc.arm(date(2026, 12, 14), shipped.mode, shipped.share, shipped.start) in ("cases", "control")
    with pytest.raises(Exception):
        PastCasesConfig(max_cases=6)


def _plan_engine(tmp_path, mode):
    clock = Clock(OPEN - timedelta(minutes=9))
    eng, trader, _ = engine(tmp_path, [100.0] * 5, clock)
    trader.config = AI.model_copy(update={"planner": CFG.model_copy(
        update={"past_cases": PastCasesConfig(mode=mode)})})
    library.sync(tmp_path, trade("a", "AAPL") + trade("b", "MSFT", setup="vwap_gap"))
    from lab.planner import Regime
    eng.universe = lambda day: (["SPY"], ["AAPL"])
    eng.inputs = lambda now, funds, stocks, intraday: (Regime(), [], [], {})
    eng.brief_text = lambda: None
    prompts = []

    def scan(system, user, tool):
        prompts.append(user)
        return SimpleNamespace(structured={"regime": {"trend": "trend_up", "risk": "risk_on"}, "watchlist": []},
                               model="m", cost_usd=D("0"), token_cost_usd=D("0"), searches=0, input_tokens=0,
                               output_tokens=0, transcript_hash="h", stop_reason="tool_use")
    trader.llm = SimpleNamespace(scan=scan)
    trader._mark_scan = lambda now, label: None
    trader.spent_today = lambda day: D("0")
    plan_at = clock.now
    clock.now = plan_at - timedelta(hours=17)                       # yesterday's last re-plan
    trader.account.ledger.append("plan_pass", scan="14:30", regime={"trend": "trend_up", "risk": "risk_on"})
    clock.now = plan_at
    return eng, trader, clock, prompts


def test_off_and_control_leave_the_plan_prompt_byte_identical_and_the_cases_arm_shows_the_block(tmp_path):
    texts = {}
    for mode in ("off", "always"):
        eng, trader, clock, prompts = _plan_engine(tmp_path / mode, mode)
        eng.plan_step(clock.now, "premarket")
        texts[mode] = prompts[-1]
        row = trader.account.ledger.events(["plan_pass"])[-1]
        if mode == "off":
            assert "cases_arm" not in row
        else:
            assert row["cases_arm"] == "cases" and row["past_cases"] == ["b", "a"]
    assert pc.BEGIN not in texts["off"]
    head, sep, block = texts["always"].partition("\n\n" + pc.BEGIN)
    assert sep and head == texts["off"] and block.endswith(pc.END)       # the block is appended, nothing else moves
    assert "1. MSFT stock, 2026-11-20, vwap_gap, trend_up/risk_on" in block


def test_triggers_armed_in_a_pass_carry_its_arm(tmp_path):
    eng, trader, clock, _ = _plan_engine(tmp_path, "always")
    eng.plan_step(clock.now, "premarket")
    eng.apply({"regime": {"trend": "trend_up", "risk": "risk_on"}, "watchlist": [item()]}, clock.now, "premarket",
              ["AAPL", "SPY"], {"AAPL": D("100")}, [])
    armed = trader.account.ledger.events(["trigger_armed"])
    assert armed and armed[-1]["cases_arm"] == "cases"


def test_a_failed_read_is_a_carded_gap_and_the_plan_runs_without_cases(tmp_path, monkeypatch):
    import datahealth
    eng, trader, clock, prompts = _plan_engine(tmp_path, "always")
    reports = []
    monkeypatch.setattr(datahealth, "report", lambda source, message, **k: reports.append((source, message)))
    monkeypatch.setattr(pc, "block", lambda *a, **k: (_ for _ in ()).throw(OSError("disk")))
    eng.plan_step(clock.now, "premarket")
    assert prompts and pc.BEGIN not in prompts[-1]
    assert reports and reports[0][0] == "AI trader past cases"


def test_the_evening_draft_takes_the_latest_regime_one_per_setup_and_reads_the_ai_traders_library(tmp_path):
    from lab.prep_cycle import PrepCycle

    library.sync(tmp_path, trade("a", "AAPL") + trade("b", "MSFT", setup="vwap_gap") + trade("c", "NVDA"))
    events = [{"event": "plan_pass", "regime": {"trend": "trend_up", "risk": "risk_on"}}]
    for mode, want in (("off", (None, None, [])), ("always", ("cases", True, ["c", "b"]))):
        ai = AI.model_copy(update={"planner": CFG.model_copy(update={"past_cases": PastCasesConfig(mode=mode)})})
        arm, text, ids = PrepCycle(ai, None, None, None, None, ai_events=lambda: [], cases_dir=tmp_path) \
            .past_cases(DAY, events)
        assert (arm, text is not None if text else None, ids) == want
    ai = AI.model_copy(update={"planner": CFG.model_copy(update={"past_cases": PastCasesConfig(mode="always")})})
    assert PrepCycle(ai, None, None, None, None, ai_events=lambda: []).past_cases(DAY, events) == ("cases", None, [])


def test_a_replay_sees_only_what_was_known_before_its_moment(tmp_path):
    from datetime import datetime
    from lab.planner import NY

    library.sync(tmp_path, trade("a", "AAPL", day="2026-11-20") + trade("b", "MSFT", day="2026-11-24"))
    before = datetime(2026, 11, 20, 15, 30, tzinfo=NY)        # a closed (15:00 ET), not yet graded or reviewed
    cases = pc.load(tmp_path, as_of=before)
    assert [c.case for c in cases] == ["a"]
    assert "against SPY" not in cases[0].outcome and cases[0].lesson == ""
    assert [c.case for c in pc.load(tmp_path, as_of=datetime(2026, 11, 25, tzinfo=NY))] == ["a", "b"]
    events = [{"event": "plan_pass", "at": "2026-11-20T14:00:00+00:00", "regime": {"trend": "range", "risk": "risk_on"}},
              {"event": "plan_pass", "at": "2026-11-21T14:00:00+00:00", "regime": {"trend": "trend_up", "risk": "x"}}]
    assert pc.latest_regime(events, before) == ("range", "risk_on")
    assert pc.latest_regime(events) == ("trend_up", "x")


def test_the_scoreboard_reports_the_arms_only_once_an_arm_is_recorded():
    from lab import scoreboard as sb

    at = "2026-12-11T14:25:00+00:00"
    events = [{"event": "plan_pass", "at": at, "cost_usd": "0.20", "cases_arm": "cases"},
              {"event": "trigger_armed", "at": at, "tid": "T1", "cases_arm": "cases"},
              {"event": "plan_pass", "at": "2026-12-12T14:25:00+00:00", "cost_usd": "0.20", "cases_arm": "control"}]
    lines, _flags, _card = sb.planner_lines(events)
    assert "  cases: 1 plan passes, 1 triggers armed, 0 closed" in lines
    assert "  control: 1 plan passes, 0 triggers armed, 0 closed" in lines
    plain = [{k: v for k, v in e.items() if k != "cases_arm"} for e in events]
    assert not any("past cases" in line for line in sb.planner_lines(plain)[0])


def test_the_module_imports_no_first_party_code():
    tree = ast.parse(SRC.read_text(encoding="utf-8"))
    names = {(n.module or "").split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)}
    names |= {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    assert names <= {"__future__", "hashlib", "json", "re", "dataclasses", "datetime", "pathlib", "typing",
                     "zoneinfo"}
