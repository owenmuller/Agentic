"""Human ruling 2026-12-08.

Part 1: a static STANDARDS section in every AI-trader proposal prompt (the
scans, the plan and re-plans, the evening draft, the morning update) - the
same text on every pass, never rendered from results (Constraint #6).

Part 2: the GOALS scorecard (``lab.goals``) - for the human only. No prompt
builder, engine, brief or sizing module may import it (fenced here in both
directions), and its numbers are checked on worked examples."""
from __future__ import annotations

import ast
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

from lab import goals
from lab.ai_prompts import STANDARDS_SYSTEM, system_prompt as scan_system
from lab.planner_prep import evening_system, morning_system
from lab.planner_prompts import system_prompt as plan_system
from test_lab_planner import AI

SRC = Path(__file__).resolve().parents[1] / "src"
ON = AI.model_copy(update={"standards": True})
OFF = AI.model_copy(update={"standards": False})


# -- part 1: the standards -------------------------------------------------------------

def test_the_standards_reach_every_proposal_prompt_and_only_when_on():
    for build in (scan_system, plan_system, evening_system, morning_system):
        assert "STANDARDS TO STRIVE FOR" not in build(OFF)
        text = build(ON)
        assert STANDARDS_SYSTEM.strip() in text
        assert text.rstrip().endswith(build(OFF).rstrip().splitlines()[-1])      # its own closing line stays last
        assert text.replace(STANDARDS_SYSTEM, "") == build(OFF)                   # nothing else moved


def test_the_standards_are_on_in_production():
    # human ruling 2026-12-08 (second, item 1): on from the 2026-12-09 session,
    # after the reworded line's on/off golden replays (SESSION_NOTES 2026-12-08)
    assert AI.standards is True


def test_the_standards_are_static_text_with_the_four_rulings_lines():
    assert "{" not in STANDARDS_SYSTEM                                             # nothing is rendered into it
    for line in ("reward is at least 2x the risk", "Don't chase: if the move has already happened, wait for your planned trigger or skip it.",
                 "Zero trades is a valid day if nothing sets up", "judged on average R",
                 "not on how much you trade"):
        assert line in STANDARDS_SYSTEM
    for word in ("goal", "drawdown", "month", "spy", "p&l", "account value", "nav", "behind", "target"):
        assert word not in STANDARDS_SYSTEM.lower()


# -- part 2: the fence -------------------------------------------------------------------

def _imports(path: Path) -> set[str]:
    out = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            out |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            out.add(node.module)
            out |= {f"{node.module}.{a.name}" for a in node.names}
    return out


def test_nothing_but_the_report_commands_imports_the_goals():
    # the report commands, the Friday board's shared runner, and the read-only
    # dashboard's feed and the two builders it calls, the Experiments tab and
    # the Friday letter (human rulings 2026-12-09): all reports for the human
    allowed = {SRC / "lab" / "__main__.py", SRC / "lab" / "goals.py", SRC / "lab" / "scoreboard_run.py",
               SRC / "dashboard" / "experiments.py", SRC / "dashboard" / "letter.py",
               SRC / "dashboard" / "feed.py"}
    users = [p.relative_to(SRC).as_posix() for p in SRC.rglob("*.py")
             if p not in allowed and any(m == "lab.goals" or m.startswith("lab.goals.") for m in _imports(p))]
    assert users == []


def test_the_goals_import_no_prompt_builder_engine_or_brief():
    mods = {m for m in _imports(SRC / "lab" / "goals.py") if m.split(".")[0] in ("lab", "execution", "learning",
                                                                                   "orchestrator", "research")}
    assert mods <= {"execution.atr", "execution.atr.atr_fraction_from_bars", "lab", "lab.rmultiple", "lab.twins",
                    "execution.market_calendar", "execution.market_calendar._session",
                    "execution.market_calendar.REGULAR_CLOSE", "execution.market_calendar.REGULAR_OPEN"}


def test_the_monthly_review_model_never_sees_the_goals():
    from lab import monthly_review as review

    facts = review.Facts()
    facts.add("Trades", "No round trip closed in the month.")
    text = review.SYSTEM + review.user_prompt("2026-12", facts, "(none)", "- rules")
    for word in ("GOALS", "max drawdown", "mean R above", "MISSED", "rule breaches", "chasing"):
        assert word not in text


# -- part 2: the numbers -----------------------------------------------------------------

ET = 5   # December: UTC = ET + 5


def at(day: int, hh: int, mm: int = 0, month: int = 12) -> str:
    return datetime(2026, month, day, hh + ET, mm, tzinfo=timezone.utc).isoformat()


def bars(close: float = 100.0, until: date = date(2026, 11, 30), n: int = 20) -> list[dict]:
    return [{"t": (until - timedelta(days=n - i)).isoformat(), "h": close + 1, "l": close - 1, "c": close}
            for i in range(n)]


CFG = SimpleNamespace(
    concentration=SimpleNamespace(themes={"tech": "", "energy": "", "other": ""}, exempt_themes=("other",)),
    min_stop_fraction=0.01, max_stop_fraction=0.25, min_reward_risk=1.0,
    planner=SimpleNamespace(min_reward_risk=2.0), min_confidence=50, max_positions=5,
    no_entries_after="15:30", no_intraday_entries_after="15:15", leverage_factors={"SSO": 2, "SH": -1})
SPY = {date(2026, 11, 30): 600.0, date(2026, 12, 1): 603.0, date(2026, 12, 2): 601.0, date(2026, 12, 3): 606.0}
BARS = {"AAPL": bars(), "MSFT": bars(), "XOM": bars(), "SPY": bars(600)}


def plan(pid, symbol, opened, *, anchor, stop, theme="tech", stop_pct=5, target_pct=10, **extra):
    return {"event": "position_opened", "at": opened, "pid": pid, "symbol": symbol, "instrument": "stock",
            "horizon": "days", "anchor_mid": str(anchor), "stop": str(stop), "stop_pct": str(stop_pct),
            "target_pct": str(target_pct), "confidence": 60, "theme": theme, "nav": "100000",
            "risk_budget": "2000", **extra}


def fill(pid, symbol, when, side, qty, price):
    return {"event": "settled", "at": when, "pid": pid, "symbol": symbol, "side": side, "filled_qty": str(qty),
            "avg_price": str(price)}


def snap(when, equity):
    return {"event": "snapshot", "at": when, "equity": str(equity)}


PAPER = [
    snap(at(30, 16, 0, 11), 100000), snap(at(1, 16), 101000), snap(at(2, 16), 99000), snap(at(3, 16), 102000),
    # A: entered at the prior close (no chase), +1R
    plan("a", "AAPL", at(1, 10), anchor=100, stop=95), fill("a", "AAPL", at(1, 10), "buy", 100, 100),
    fill("a", "AAPL", at(2, 14), "sell", 100, 105), {"event": "position_closed", "at": at(2, 14), "pid": "a"},
    # B: 3 ATR already gone, after the 15:30 cutoff, -0.5R
    plan("b", "MSFT", at(2, 15, 40), anchor=106, stop=100), fill("b", "MSFT", at(2, 15, 40), "buy", 10, 106),
    fill("b", "MSFT", at(3, 11), "sell", 10, 103), {"event": "position_closed", "at": at(3, 11), "pid": "b"},
]


def score(events=PAPER, start=date(2026, 12, 1), end=date(2026, 12, 3)):
    return goals.paper(events, start, end, "December 2026", spy=SPY, bars=lambda s: BARS.get(s, []), cfg=CFG,
                       sector_of=lambda s: f"unmapped:{s}", now=datetime(2026, 12, 3, 22, tzinfo=timezone.utc))


def by_name(card):
    return {g.name: g for g in card.goals}


def test_the_paper_scorecard_on_a_worked_month():
    card = score()
    g = by_name(card)
    assert [x.name for x in card.goals] == ["return vs SPY", "mean R", "chasing", "rule breaches", "max drawdown"]
    assert g["return vs SPY"].met and g["return vs SPY"].value.startswith("+1.00 pts")      # +2% vs SPY +1%
    assert g["mean R"].met and g["mean R"].value.startswith("+0.25R over 2")               # (+1 - 0.5) / 2
    assert g["chasing"].met is False and g["chasing"].value.startswith("50%")              # MSFT 3 ATR gone
    assert g["rule breaches"].met is False and len(card.breaches) == 1
    assert "after the 15:30 entry cutoff" in card.breaches[0]
    assert g["max drawdown"].met and g["max drawdown"].value.startswith("1.98%")            # 101,000 -> 99,000
    assert card.met() == 3 and "3 of 5 met" in card.short()


def test_a_held_theme_is_a_breach_from_the_rules_date_and_not_before():
    events = PAPER + [plan("c", "XOM", at(1, 11), anchor=100, stop=95, theme="tech"),
                      fill("c", "XOM", at(1, 11), "buy", 10, 100)]
    assert any("shares a bet with AAPL (theme tech)" in b for b in score(events).breaches)
    early = [dict(e, at=e["at"].replace("2026-12-01", "2026-11-10")) for e in events
             if e.get("pid") in ("a", "c")]
    assert not any("shares a bet" in b for b in score(early, date(2026, 11, 1), date(2026, 11, 30)).breaches)


def test_a_trip_and_an_intraday_hold_are_breaches():
    events = PAPER + [{"event": "kill_switch_tripped", "at": at(1, 9, 45)},
                      {"event": "kill_switch_reset", "at": at(1, 12)}]
    assert any("kill switch" in b for b in score(events).breaches)
    events = PAPER + [plan("d", "XOM", at(2, 10), anchor=100, stop=95, theme="energy", horizon="intraday"),
                      fill("d", "XOM", at(2, 10), "buy", 10, 100)]
    assert any("intraday position held past its session" in b for b in score(events).breaches)


def test_nothing_measurable_reads_n_a_never_a_guess():
    card = score([snap(at(1, 16), 100000)])
    assert all(g.met is None for g in card.goals) and card.met() == 0     # no entries: no breach goal met either
    assert by_name(card)["rule breaches"].value == "0 (no entries to check)"


def test_the_rolling_window_is_three_calendar_months():
    assert goals.rolling_start(date(2026, 12, 8)) == date(2026, 10, 1)
    assert goals.rolling_start(date(2027, 1, 31)) == date(2026, 11, 1)


# -- the live mirror -----------------------------------------------------------------------

LIVE = [
    {"event": "mirroring_started", "at": at(28, 9, 30, 11)},
    {"event": "session_start", "at": at(1, 9, 30), "day_start_equity": "1000", "day_start_basis": "prior_close",
     "equity": "1000", "settled_cash": "1000"},
    {"event": "session_start", "at": at(2, 9, 30), "day_start_equity": "1010", "day_start_basis": "prior_close",
     "equity": "1010", "settled_cash": "1010"},
    {"event": "cash_flow", "at": at(2, 11), "kind": "deposit", "amount": "50"},
    {"event": "session_start", "at": at(3, 9, 30), "day_start_equity": "1050", "day_start_basis": "prior_close",
     "equity": "1050", "settled_cash": "1050"},
    {"event": "equity_close", "at": at(3, 16, 5), "day": "2026-12-03", "equity": "1060"},
    # the paper A, copied seven minutes late as a proxy: +1R
    {"event": "order", "at": at(1, 10, 7), "kind": "entry", "pid": "a", "symbol": "AAPL", "copy": "proxy",
     "stop": "95"},
    {"event": "settled", "at": at(1, 10, 7), "kind": "entry", "pid": "a", "symbol": "AAPL", "copy": "proxy",
     "filled": "1", "price": "100", "fees": "0"},
    {"event": "order", "at": at(3, 16, 30), "kind": "exit", "pid": "a", "symbol": "AAPL"},    # after hours
    {"event": "settled", "at": at(3, 16, 31), "kind": "exit", "pid": "a", "symbol": "AAPL", "filled": "1",
     "price": "105", "fees": "0"},
    # plumbing tests are not trades
    {"event": "settled", "at": at(1, 9, 40), "kind": "entry", "pid": "path-t2", "symbol": "F", "copy": "stock",
     "filled": "1", "price": "12"},
]


def live_card():
    return goals.live(LIVE, PAPER, date(2026, 12, 1), date(2026, 12, 3), "December 2026", spy=SPY,
                      bars=lambda s: BARS.get(s, []), cfg=CFG)


def test_a_deposit_is_never_a_gain():
    closes, flows = goals.live_closes(LIVE, sorted(SPY))
    assert closes == {date(2026, 11, 30): 1000.0, date(2026, 12, 1): 1010.0, date(2026, 12, 2): 1050.0,
                      date(2026, 12, 3): 1060.0}
    index = goals.index(closes, flows)
    expected = 1.01 * (1 - 10 / 1035) * (1 + 10 / 1050)
    assert abs(index[date(2026, 12, 3)] - expected) < 1e-12               # not the 6% the raw closes show
    g = by_name(live_card())
    assert g["return vs SPY"].met is False                                 # +0.98% against SPY +1%


def test_the_live_scorecard_reads_r_chasing_and_breaches():
    card = live_card()
    g = by_name(card)
    assert g["mean R"].value.startswith("+1.00R over 1")                   # the path test is not a trade
    assert g["chasing"].met and g["chasing"].value.startswith("0%")
    assert len(card.breaches) == 2
    assert any("7.0 minutes after the paper entry" in b for b in card.breaches)
    assert any("outside regular hours" in b for b in card.breaches)


def test_a_stock_copy_takes_the_paper_plans_stop_and_an_old_session_start_its_0930_equity():
    rows = [dict(e, copy="stock") if e.get("pid") == "a" and e.get("kind") == "entry" else e for e in LIVE]
    rows = [{k: v for k, v in e.items() if k != "stop"} if e.get("event") == "order" else e for e in rows]
    assert by_name(goals.live(rows, PAPER, date(2026, 12, 1), date(2026, 12, 3), "x", spy=SPY,
                              bars=lambda s: BARS.get(s, []), cfg=CFG))["mean R"].value.startswith("+1.00R")
    old = [{k: v for k, v in e.items() if k not in ("day_start_equity", "day_start_basis")}
           if e.get("event") == "session_start" else e for e in LIVE]
    closes, _ = goals.live_closes(old, sorted(SPY))
    assert closes[date(2026, 11, 30)] == 1000.0


def test_a_leveraged_fund_live_is_a_breach_and_a_put_stand_in_is_not():
    rows = LIVE + [{"event": "order", "at": at(2, 10), "kind": "entry", "pid": "x", "symbol": "SSO", "copy": "stock"},
                   {"event": "order", "at": at(2, 10), "kind": "entry", "pid": "y", "symbol": "SH",
                    "copy": "inverse", "stop_fraction": "0.01"}]
    card = goals.live(rows, PAPER, date(2026, 12, 1), date(2026, 12, 3), "x", spy=SPY,
                      bars=lambda s: BARS.get(s, []), cfg=CFG)
    leveraged = [b for b in card.breaches if "leveraged or inverse" in b]
    assert len(leveraged) == 1 and "SSO" in leveraged[0]


def test_the_friday_card_and_the_monthly_card_carry_the_goal_lines():
    from execution import cards
    from lab import reports
    from lab.scoreboard import Board, render

    card = score()
    board = Board(rows=[], slippage={}, goal_lines=card.lines(), goal_cards=[("month to date", card.short())])
    friday = reports.scoreboard_report(board, date(2026, 12, 4), render(board, date(2026, 12, 4)), 20, 60)
    assert any("Goals, month to date" in line and "3 of 5 met" in line for line in friday.lines)
    assert "GOALS (for the human only" in render(board, date(2026, 12, 4))
    monthly = cards.monthly_review_card("December 2026", "t", "", [], None, "detail",
                                        goals=[f"Goals, December 2026: {card.short()}"])
    assert any("3 of 5 met" in line for line in monthly.lines)


def test_render_names_every_check_and_no_trade_count_goal():
    text = goals.render([score(), live_card()])
    assert text.startswith("GOALS (for the human only")
    assert "No trade-count goal" in text and "Breaches checked (paper)" in text and "Breaches checked (live)" in text
