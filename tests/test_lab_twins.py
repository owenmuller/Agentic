"""Human ruling 2026-12-08 (third).

Item 1: the live mirror against its paper twins - live R beside the paper R of
the same trades, and the paper trades not copied by reason - on the live
mirror's daily card and the Friday card (``lab.twins``).
Item 2: a reminder card when 20 call proxies have closed (the overnight-gap
review), once.
Item 3: plan triggers the engine refused, by reason and week, on the Friday
card (``lab.plan_refusals``).
"""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from execution import cards
from lab import plan_refusals, twins

UTC = timezone.utc


def at(day: int, hour: int = 15, minute: int = 0) -> str:
    return datetime(2026, 11, day, hour, minute, tzinfo=UTC).isoformat()


def p_open(pid, symbol, day, instrument="stock", stop=None, **extra):
    return {"event": "position_opened", "pid": pid, "symbol": symbol, "instrument": instrument, "at": at(day),
            **({"stop": str(stop)} if stop is not None else {}), **extra}


def p_fill(pid, side, qty, price, day, mult=None, hour=15):
    row = {"event": "settled", "pid": pid, "side": side, "filled_qty": str(qty), "avg_price": str(price),
           "at": at(day, hour)}
    if mult:
        row["multiplier"] = mult
    return row


def l_fill(pid, kind, qty, price, day, copy=None, hour=15, minute=1, **extra):
    row = {"event": "settled", "pid": pid, "kind": kind, "filled": str(qty), "price": str(price), "fees": "0",
           "at": at(day, hour, minute), **extra}
    if copy:
        row["copy"] = copy
    return row


PAPER = [
    # a stock: paper 100 -> 95 with stop 90 (-0.5R); live 100.2 -> 95.5 against the same stop (-0.46R)
    p_open("s1", "AAA", 10, stop=90), p_fill("s1", "buy", 10, 100, 10), p_fill("s1", "sell", 10, 95, 11),
    # a call: paper premium 2.00 -> 1.00 (-0.5R); live proxy 50 -> 44 with underlying stop 48 (-3.0R, a gap)
    p_open("c1", "BBB", 10, instrument="call", stop=48), p_fill("c1", "buy", 2, 2.00, 10, mult=100),
    p_fill("c1", "sell", 2, 1.00, 11, mult=100),
    # skipped by the kill switch: paper +1.0R
    p_open("k1", "CCC", 12, stop=90), p_fill("k1", "buy", 10, 100, 12), p_fill("k1", "sell", 10, 110, 13),
    # a put over the premium cap: paper -1.0R (premium lost)
    p_open("q1", "DDD", 12, instrument="put"), p_fill("q1", "buy", 1, 3.00, 12, mult=100),
    p_fill("q1", "sell", 1, 0.00, 13, mult=100),
    # never copied, no skip row; still open on paper
    p_open("n1", "EEE", 12, stop=90), p_fill("n1", "buy", 10, 100, 12),
    # before mirroring began: not counted
    p_open("b1", "FFF", 5, stop=90), p_fill("b1", "buy", 10, 100, 5), p_fill("b1", "sell", 10, 80, 6),
]
LIVE = [
    {"event": "mirroring_started", "at": at(9, 14)},
    {"event": "order", "kind": "entry", "pid": "s1", "copy": "stock", "at": at(10)},
    l_fill("s1", "entry", 2, 100.2, 10, copy="stock"), l_fill("s1", "exit", 2, 95.5, 11),
    {"event": "order", "kind": "entry", "pid": "c1", "copy": "proxy", "stop": "48", "at": at(10)},
    l_fill("c1", "entry", 1, 50, 10, copy="proxy"), l_fill("c1", "exit", 1, 44, 11),
    {"event": "skip", "pid": "k1", "why": "the kill switch (12% below starting equity)", "at": at(12)},
    {"event": "skip", "pid": "q1", "instrument": "put", "why": "one contract costs about $300, above the $20 premium "
                                                                "cap; a put that does not fit is skipped", "at": at(12)},
    # plumbing, never a trade
    l_fill("option-round-trip", "entry", 1, 0.16, 10, copy="native"),
    l_fill("path-t2", "entry", 1, 12.23, 10, copy="stock"),
]


def test_the_same_trades_side_by_side_and_the_skips_by_reason():
    c = twins.compare(LIVE, PAPER, date(2026, 11, 1), date(2026, 11, 30))
    by = {t.pid: t for t in c.twins}
    assert set(by) == {"s1", "c1"}                                      # plumbing rows are not trades
    assert round(by["s1"].paper_r, 2) == -0.50 and round(by["s1"].live_r, 2) == -0.46
    assert by["s1"].copy == "stock" and by["c1"].copy == "proxy"
    assert round(by["c1"].paper_r, 2) == -0.50 and round(by["c1"].live_r, 2) == -3.00
    missed = {m.pid: m for m in c.missed}
    assert set(missed) == {"k1", "q1", "n1"}                            # b1 was before mirroring began
    assert missed["k1"].reason == "kill switch" and round(missed["k1"].paper_r, 2) == 1.00
    assert missed["q1"].reason == "put over the premium cap, no stand-in" and missed["q1"].paper_r == -1.0
    assert missed["n1"].reason == twins.NO_SKIP and missed["n1"].paper_r is None   # still open on paper
    first, second = twins.summary(c, "since mirroring began")
    assert first.startswith("Same trades, since mirroring began: 2 live copies closed; on the 2 with both R known, "
                            "live -1.73R a trade against the paper twins' -0.50R (gap -1.23R a trade)")
    assert second.startswith("Paper trades not copied, since mirroring began: 3, +0.00R a trade on paper: ")
    assert "kill switch 1 (+1.00R on paper)" in second and "no skip recorded 1" in second
    assert twins.trades(c) == ["Live against paper, by trade: AAA (stock) live -0.46R, paper -0.50R; "
                               "BBB (proxy) live -3.00R, paper -0.50R."]
    line = twins.card_line(c)
    assert line.startswith("2 same trades: live -1.73R vs paper -0.50R a trade; 3 not copied (+0.00R on paper): ")


def test_a_twin_still_open_on_paper_is_pending_and_a_window_with_nothing_says_so():
    paper = PAPER[:2]                                                       # s1 never sold on paper
    c = twins.compare(LIVE, paper, date(2026, 11, 11), date(2026, 11, 11))
    s1 = next(t for t in c.twins if t.pid == "s1")
    assert s1.paper_open and s1.paper_r is None
    assert "1 paper twin(s) still open" in twins.summary(c, "today")[0]
    empty = twins.compare(LIVE, PAPER, date(2026, 11, 20), date(2026, 11, 20))
    assert twins.summary(empty, "today") == ["Same trades, today: no live copy closed.",
                                             "Paper trades not copied, today: none."]
    assert twins.trades(empty) == []


def test_skip_reasons_are_classified_from_the_mirrors_own_text():
    cases = {
        "the copy was 412 seconds late": "copy too late",
        "halted by an operator (HALT marker)": "operator halt",
        "the daily loss limit (4%)": "daily loss limit",
        "leveraged and inverse ETFs are not allowed in the live account": "leveraged or inverse fund",
        "one contract costs about $1,950, above the $21 premium cap": "option over the premium cap",
        "the account holds XYZ, which the mirror does not track": "an untracked holding",
        "something new": "other",
    }
    for why, label in cases.items():
        assert twins.classify(why, "call") == label
    assert twins.classify("one contract costs about $630, above the $20 premium cap", "put") == \
        "put over the premium cap, no stand-in"


def test_the_goals_scorecard_and_the_twins_share_one_reading_of_a_live_round_trip():
    from lab import goals
    assert goals._live_positions is twins.live_positions and goals._live_r is twins.live_r


def test_twins_reach_no_prompt_and_import_only_rmultiple():
    import ast
    from pathlib import Path
    src = Path(__file__).resolve().parents[1] / "src"
    tree = ast.parse((src / "lab" / "twins.py").read_text(encoding="utf-8"))
    mods = {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
    assert {m for m in mods if m.split(".")[0] in ("lab", "execution", "orchestrator", "learning")} == {"lab"}
    for name in ("ai_prompts.py", "planner_prompts.py", "planner_prep.py", "brief.py", "monthly_review.py",
                 "planner.py", "planner_engine.py", "ai_trader.py"):
        imported = set()
        for node in ast.walk(ast.parse((src / "lab" / name).read_text(encoding="utf-8"))):
            if isinstance(node, ast.ImportFrom) and node.module:
                imported |= {node.module} | {f"{node.module}.{a.name}" for a in node.names}
            elif isinstance(node, ast.Import):
                imported |= {a.name for a in node.names}
        assert not imported & {"lab.twins", "lab.plan_refusals"}, name


# -- item 2: the proxy review reminder ---------------------------------------------------------

def test_the_proxy_review_cards_once_at_twenty_closed_proxies(tmp_path):
    from test_live_mirror import build, Reader
    from lab.config import LabConfig
    mirror, seen, _ = build(tmp_path, LabConfig.load(), Reader())
    when = datetime(2026, 12, 9, 20, tzinfo=UTC)

    def comparison(n):
        c = twins.Comparison(date(2026, 11, 6), date(2026, 12, 9))
        c.twins = [twins.Twin(f"p{i}", "XYZ", "proxy", when, -1.0, -0.5, False) for i in range(n)]
        return c

    line = mirror._proxy_review(comparison(19))
    assert line == ("Call proxies closed: 19 of 20 for the overnight-gap review; live -1.00R vs the paper options "
                    "-0.50R a trade.")
    assert not seen
    line = mirror._proxy_review(comparison(20))
    assert line.endswith("- the review is due (carded).")
    assert len(seen) == 1 and seen[0].status == cards.ACTION and "overnight-gap review is due" in seen[0].happened
    mirror._proxy_review(comparison(21))
    assert len(seen) == 1                                                  # once


# -- item 3: planner refusals by reason --------------------------------------------------------

def _ev(kind, day, **fields):
    return {"event": kind, "at": datetime(2026, 12, day, 15, tzinfo=UTC).isoformat(), **fields}


def test_plan_refusals_are_counted_by_reason_and_week():
    events = [
        _ev("trigger_armed", 7), _ev("trigger_armed", 8),
        _ev("trigger_refused", 7, reason="a long against the trend_down/risk_on regime: allowed only tagged "
                                         "contrarian with a stated reason"),
        _ev("trigger_refused", 8, reason="a trend pullback up against TLT's own trend (down)"),
        _ev("trigger_refused", 8, reason="SQQQ is outside the universe and carries no justification"),
        _ev("trigger_refused", 9, reason="premium at arming: one X costs 4250, above the 1933 premium budget, and "
                                         "none fits; as stock: a long against the regime"),
        _ev("trigger_refused", 1, reason="GLD is held or already traded today"),     # the week before
        _ev("trigger_done", 8, outcome="refused", detail="concentration: theme ai_semis already held (MRVL)"),
        _ev("trigger_done", 8, outcome="fired"),
    ]
    drafts = [{"for_session": "2026-12-08", "scenarios": [{}, {}, {}],
               "refused": [{"reason": "a trend pullback needs GLD's own trend: it is neither above nor below both"},
                           {"reason": "a second scenario on the same instrument, branch and direction"}]}]
    table = plan_refusals.weekly(events, drafts, date(2026, 12, 11))
    week = table[date(2026, 12, 7)]
    assert week["proposed"] == 2 + 4 + 5
    assert week["refused"] == {"untagged contrarian": 1, "own trend": 2, "outside the universe": 1,
                               "premium budget": 1, "held, traded or already armed": 1}
    assert week["fire"] == {"one bet per sector or theme": 1}
    assert table[date(2026, 11, 30)]["refused"] == {"held, traded or already armed": 1}
    assert len(table) == plan_refusals.WEEKS
    line = plan_refusals.card_line(table)
    assert line.startswith("this week 6 refused of 11 proposed: untagged contrarian 1, own trend 2, outside the "
                           "universe 1, premium budget 1, held, traded or already armed 1; last week 1 of 1: "
                           "untagged contrarian 0, own trend 0, outside the universe 0, premium budget 0")
    text = "\n".join(plan_refusals.lines(table))
    assert "week of 2026-12-07: 6 refused of 11 proposed (55%)" in text and "at the fire: one bet per" in text


def test_the_friday_card_carries_the_twins_and_the_refusals():
    from lab import reports
    from lab.scoreboard import Board, render
    board = Board(rows=[], slippage={})
    board.twin_lines = ["LIVE MIRROR AGAINST ITS PAPER TWINS", "Same trades, this week: no live copy closed."]
    board.twin_cards = [("this week", "no live copy with both R known; every paper trade copied")]
    board.refusal_lines = ["PLAN REFUSALS BY REASON", "  week of 2026-12-07: 0 refused of 0 proposed: ..."]
    board.refusal_card = "this week 0 refused of 0 proposed: untagged contrarian 0"
    text = render(board, date(2026, 12, 11))
    assert "LIVE MIRROR AGAINST ITS PAPER TWINS" in text and "PLAN REFUSALS BY REASON" in text
    card = reports.scoreboard_report(board, date(2026, 12, 11), text, 20, 60)
    assert any("Planner refusals" in line and "untagged contrarian 0" in line for line in card.lines)
    assert any("Live vs paper twins, this week" in line and "every paper trade copied" in line for line in card.lines)
