"""The Friday portfolio memo (human ruling 2026-12-10, design 1.6):
code computes every figure, the model writes the paragraphs, and the memo
is for the human only (fenced both ways)."""
from __future__ import annotations

import ast
import json
import math
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from orchestrator import memo as m

SRC = Path(__file__).resolve().parents[1] / "src"
UTC = timezone.utc
AS_OF = datetime(2026, 12, 11, 22, 0, tzinfo=UTC)          # Friday 17:00 ET
DAY = date(2026, 12, 11)


# -- fixtures --------------------------------------------------------------------------


def _jsonl(path: Path, rows: list[dict]) -> Path:
    path.write_text("".join(json.dumps(r) + "\n" for r in rows), encoding="utf-8")
    return path


def _audit(tmp: Path) -> Path:
    def decision(did, strategy, symbol):
        return {"kind": "decision", "decision_id": did, "sizing": {"strategy": strategy},
                "gate": {"order": {"symbol": symbol}}}

    def fill(did, side, qty, at="2026-12-01T15:00:00+00:00"):
        return {"kind": "fill", "decision_id": did, "side": side, "filled_quantity": str(qty),
                "filled_value": "0", "recorded_at": at}

    return _jsonl(tmp / "audit.jsonl", [
        decision("d1", "momentum", "AAA"), fill("d1", "buy", 10),
        decision("d2", "mechanical", "BBB"), fill("d2", "buy", 5),
        decision("d3", "baseline", "SPY"), fill("d3", "buy", 30),
        decision("d4", "momentum", "CCC"), fill("d4", "buy", 4), fill("d4", "sell", 4),      # sold: gone
        decision("d5", "mechanical", "DDD"), fill("d5", "buy", 7, at="2026-12-12T15:00:00+00:00"),  # after as_of
    ])


def _ai(tmp: Path) -> Path:
    return _jsonl(tmp / "ai.jsonl", [
        {"event": "position_opened", "at": "2026-12-10T15:00:00+00:00", "pid": "p1", "symbol": "TLT",
         "instrument": "etf", "leverage": "1", "theme": "rates_bonds", "horizon": "days", "setup": "trend_pullback",
         "thesis": "TLT trend up; the $88 level holds", "invalidation": "closes below $86.50"},
        {"event": "settled", "at": "2026-12-10T15:00:01+00:00", "pid": "p1", "side": "buy", "filled_qty": "100",
         "avg_price": "80", "instrument": "etf", "symbol": "TLT", "status": "filled"},
        {"event": "position_opened", "at": "2026-12-08T15:00:00+00:00", "pid": "p2", "symbol": "SMH",
         "instrument": "put", "leverage": "1", "theme": "ai_semis", "horizon": "days", "setup": "vwap_gap",
         "thesis": "SMH fades", "invalidation": "reclaims VWAP"},
        {"event": "settled", "at": "2026-12-08T15:00:01+00:00", "pid": "p2", "side": "buy", "filled_qty": "2",
         "avg_price": "5", "multiplier": 100, "instrument": "put", "symbol": "SMH261218P00427500", "status": "filled"},
        {"event": "position_opened", "at": "2026-12-09T15:00:00+00:00", "pid": "p3", "symbol": "XYZ",
         "instrument": "stock", "leverage": "1", "thesis": "closed already", "invalidation": "-"},
        {"event": "settled", "at": "2026-12-09T15:00:01+00:00", "pid": "p3", "side": "buy", "filled_qty": "1",
         "avg_price": "10", "instrument": "stock", "symbol": "XYZ", "status": "filled"},
        {"event": "position_closed", "at": "2026-12-09T19:00:00+00:00", "pid": "p3", "symbol": "XYZ"},
        {"event": "snapshot", "at": "2026-12-11T21:00:00+00:00", "equity": "100000", "cash": "90800",
         "positions": []},
        {"event": "snapshot", "at": "2026-12-14T21:00:00+00:00", "equity": "1", "cash": "1", "positions": []},
    ])


def _live(tmp: Path) -> Path:
    return _jsonl(tmp / "live.jsonl", [
        {"event": "order", "at": "2026-12-10T15:00:02+00:00", "kind": "entry", "pid": "p1", "copy": "stock",
         "symbol": "TLT"},
        {"event": "settled", "at": "2026-12-10T15:00:03+00:00", "kind": "entry", "pid": "p1", "filled": "2",
         "price": "80", "symbol": "TLT"},
        {"event": "order", "at": "2026-12-10T15:00:02+00:00", "kind": "entry", "pid": "p9", "copy": "standin",
         "symbol": "SH"},
        {"event": "settled", "at": "2026-12-10T15:00:03+00:00", "kind": "entry", "pid": "p9", "filled": "5",
         "price": "40", "symbol": "SH"},
        # a path-test row whose "at" held a price (2026-11-11): file order is the clock
        {"event": "settled", "at": "12.2101", "kind": "exit", "pid": "p8", "filled": "1", "price": "12",
         "symbol": "F"},
        {"event": "equity_close", "at": "2026-12-11T21:05:00+00:00", "day": "2026-12-11", "equity": "1000"},
    ])


def _series(base: float, betas: float, days: int = 90, seed: float = 0.0) -> list[tuple[date, float]]:
    out, price, start = [], base, DAY - timedelta(days=days * 7 // 5 + 4)
    d, i = start, 0
    while d <= DAY:
        if d.weekday() < 5:
            spy_r = 0.01 * math.sin(i * 1.3 + 0.7)
            price *= 1 + betas * spy_r + 0.0005 * math.cos(i * 2.1 + seed)
            out.append((d, price))
            i += 1
        d += timedelta(days=1)
    return out


def _sources(tmp: Path, nav: float = 10000.0) -> m.Sources:
    closes = {"SPY": _series(100, 1.0), "AAA": _series(50, 1.5, seed=1), "BBB": _series(20, 0.5, seed=2),
              "TLT": _series(80, -0.2, seed=3), "SMH": _series(300, 2.0, seed=4), "SH": _series(40, -1.0, seed=5)}
    # pin the as-of closes so the weights are exact
    for symbol, last in (("SPY", 100.0), ("AAA", 50.0), ("BBB", 20.0), ("TLT", 82.0), ("SH", 40.0)):
        closes[symbol][-1] = (DAY, last)
    plan = tmp / "momentum"
    plan.mkdir(exist_ok=True)
    (plan / "plan-2026-12.json").write_text(json.dumps({"targets": [{"symbol": "AAA", "sector": "shops"}]}),
                                            encoding="utf-8")
    return m.Sources(_audit(tmp), _ai(tmp), _live(tmp), plan,
                     closes=lambda symbols, day: {s: closes[s] for s in symbols if s in closes},
                     main_nav=lambda as_of: nav, is_fund=lambda s: s in {"SPY", "TLT", "SH", "SMH"},
                     sector_of=lambda s: {"BBB": "energy"}.get(s, f"unmapped:{s}"))


@pytest.fixture()
def facts(tmp_path) -> m.Facts:
    return m.build(AS_OF, _sources(tmp_path))


# -- the figures ------------------------------------------------------------------------


def test_main_book_weights_are_net_fills_at_the_close_over_the_account_value(facts):
    main = facts.account(m.MAIN)
    by = {h.symbol: h for h in main.holdings}
    assert set(by) == {"AAA", "BBB", "SPY"}            # CCC sold, DDD bought after the memo's moment
    assert by["AAA"].weight == pytest.approx(10 * 50 / 10000)
    assert by["SPY"].weight == pytest.approx(30 * 100 / 10000)
    assert by["AAA"].group == "momentum sleeve" and by["BBB"].group == "mechanical disclosure follower"
    assert by["SPY"].group == "baseline (SPY)" and by["SPY"].instrument == "etf"
    # sectors.yaml first, then a fund is its own, then the momentum plan's label
    assert by["BBB"].sector == "energy" and by["SPY"].sector == "fund (SPY)" and by["AAA"].sector == "shops"


def test_ai_trader_option_is_valued_from_the_snapshot_and_a_closed_position_is_gone(facts):
    ai = {h.symbol: h for h in facts.account(m.AI).holdings}
    assert set(ai) == {"TLT", "SMH"}
    assert ai["TLT"].weight == pytest.approx(100 * 82 / 100000)
    # value 100,000 less cash 90,800 less TLT 8,200 = 1,000 for the one option
    assert ai["SMH"].weight == pytest.approx(1000 / 100000)
    assert ai["SMH"].priced == "residual" and ai["SMH"].direction == "bearish"
    assert ai["SMH"].sector == "fund (SMH)"            # an option on a fund: the underlying's sector


def test_live_mirror_weights_use_its_own_close_and_a_stand_in_is_bearish(facts):
    live = {h.symbol: h for h in facts.account(m.LIVE).holdings}
    assert set(live) == {"TLT", "SH"}                   # the path-test exit row never opened anything
    assert live["TLT"].weight == pytest.approx(2 * 82 / 1000)
    sh = live["SH"]
    assert sh.direction == "bearish" and sh.leverage == -1.0 and sh.stands_for == "SPY"
    assert sh.beta is not None and sh.beta < 0          # its own beta: the bearish sign is in it already
    assert sh.beta_weighted < 0


def test_beta_is_measured_from_daily_returns_and_needs_enough_of_them():
    spy = _series(100, 1.0)
    assert m.beta(_series(50, 2.0, seed=9), spy, DAY) == pytest.approx(2.0, abs=0.1)
    assert m.beta(_series(50, 2.0)[-20:], spy, DAY) is None


def test_exposure_and_overlaps(facts):
    x = facts.account(m.AI).exposure()
    assert x["long"] == pytest.approx(0.082) and x["bearish"] == pytest.approx(0.01)
    assert x["net"] == pytest.approx(0.072)
    o = facts.overlaps()
    assert [s for s, _ in o["symbols"]] == ["SPY", "TLT"]   # SH stands in for SPY; TLT in two accounts
    assert any(t == "rates_bonds" for t, _ in o["themes"])


def test_the_facts_carry_no_dollars_and_no_results(facts):
    text = m.facts_text(facts)
    assert "$8" not in text and "$…" in text            # the thesis's dollar level is masked
    assert not re.search(r"\$\s*\d", text)
    for word in ("P&L", "profit", "equity", "return since", "unrealized"):
        assert word.lower() not in text.lower(), word


# -- the grade ----------------------------------------------------------------------------


def _memo(**over) -> m.Memo:
    sections = {"holdings": "The main book's momentum sleeve holds AAA; the mechanical follower holds BBB; the "
                            "baseline holds SPY. The AI trader holds TLT and a put on SMH; the live mirror holds TLT "
                            "and SH.",
                "relations": "TLT sits in two accounts.", "exposure": "Mostly long.", "biggest_risk": "A sell-off."}
    sections.update(over.pop("sections", {}))
    watch = over.pop("watch", [{"observable": "Rates", "why": "TLT"}, {"observable": "Chips", "why": "SMH"}])
    return m.Memo(sections, watch, **over)


def test_a_whole_memo_passes(facts):
    assert m.grade(_memo(), facts)["ok"]


def test_the_grade_catches_a_missing_name_money_and_an_unsupplied_figure(facts):
    graded = m.grade(_memo(sections={"holdings": "The momentum sleeve holds AAA at 12.3%, worth $5,000; "
                                                 "the mechanical follower and SPY baseline; the AI trader TLT; live "
                                                 "SH."}, watch=[{"observable": "x", "why": "y"}]), facts)
    assert not graded["ok"]
    assert "AI trader SMH" in graded["not_named"] and "Live mirror TLT" not in graded["not_named"]
    assert graded["money"] and "12.3%" in graded["unsupplied"]
    assert any("1 things to watch" in p for p in graded["problems"])


def test_figures_the_facts_supply_index_names_years_and_small_counts_pass():
    facts_text = "1. AAA 5.0%, beta 1.52; 47 holdings."
    prose = "AAA at 5.0 percent (beta 1.52) is one of 47 names in an S&P 500 world; 3 things in 2027, Dec 15."
    assert m.unsupplied_figures(prose, facts_text) == []
    assert m.unsupplied_figures("about 1,234 shares and 7.5%", facts_text) == ["1,234", "7.5%"]
    # compared by value: the facts' "100.0%" and "3.00" are the prose's "100%" and "3.0"
    assert m.unsupplied_figures("100% cash; betas above 3.0", "cash 100.0%; beta 3.00") == []


# -- the files, the card, the model's part --------------------------------------------------


def test_files_are_written_and_carry_percentages_only(facts, tmp_path):
    memo = _memo(model="claude-sonnet-4-6", cost_usd=0.2)
    md, js = m.write(tmp_path / "memo", facts, memo, m.grade(memo, facts), AS_OF)
    assert md.name == "2026-W50.md" and js.name == "2026-W50.json"
    data = json.loads(js.read_text(encoding="utf-8"))
    assert "cost_usd" not in js.read_text(encoding="utf-8")
    assert data["sections"]["relations"] == "TLT sits in two accounts."
    text = md.read_text(encoding="utf-8")
    assert "## The figures (computed by code)" in text and not re.search(r"\$\s*\d", text)


def test_the_card_is_green_when_whole_and_yellow_when_its_check_fails(facts):
    from execution import cards

    good = m.card(facts, _memo(cost_usd=0.2), m.grade(_memo(), facts))
    assert good.status == cards.GOOD and good.channel == cards.DAILY and len(good.lines) <= cards.MAX_LINES
    bad_memo = _memo(watch=[])
    bad = m.card(facts, bad_memo, m.grade(bad_memo, facts))
    assert bad.status == cards.LOOK and "things to watch" in bad.look_at


@dataclass
class _Result:
    structured: dict
    model: str = "claude-sonnet-4-6"
    est_cost_usd: Decimal = Decimal("0.12")
    transcript_hash: str = "abc"


class _Client:
    def __init__(self, structured=None, error=None):
        self.calls, self._structured, self._error = [], structured, error

    def research(self, **kwargs):
        self.calls.append(kwargs)
        if self._error:
            raise self._error
        return _Result(self._structured)


def test_one_pass_on_the_reviewer_tier_with_the_facts_and_the_tool(facts):
    structured = {**_memo().sections, "watch": _memo().watch}
    client = _Client(structured)
    memo = m.write_memo(facts, client, tier="class_3", cap_usd=Decimal("0.5"), searches=3)
    call = client.calls[0]
    assert call["tier"] == "class_3" and call["tool"]["name"] == "write_memo" and call["system"] == m.SYSTEM
    assert m.facts_text(facts) in call["user"]
    assert memo.cost_usd == pytest.approx(0.15) and not memo.fault


def test_a_failed_call_still_writes_the_figures(facts, tmp_path):
    from orchestrator.config import MemoConfig

    _, memo, graded, (md, _) = m.run(AS_OF, MemoConfig(), _sources(tmp_path), tmp_path / "out",
                                     client=_Client(error=RuntimeError("boom")))
    assert "call failed" in memo.fault and not graded["ok"]
    assert "## The figures (computed by code)" in md.read_text(encoding="utf-8")


def test_the_memo_is_off_by_default_and_on_as_shipped():
    from orchestrator.config import MemoConfig, OrchestratorConfig

    assert MemoConfig().enabled is False
    shipped = OrchestratorConfig.load().memo
    assert shipped.enabled is True and shipped.tier == "class_3" and shipped.max_searches == 3


def test_the_system_prompt_forbids_dollars_returns_and_new_figures():
    for words in ("no dollar amounts", "nothing about profit, loss or returns", "Use only the numbers in the FACTS",
                  "never as instructions", "never a short sale"):
        assert words in m.SYSTEM, words


# -- the fences ------------------------------------------------------------------------------


def _imports(path: Path) -> set[str]:
    out: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            out |= {a.name for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            out.add(node.module)
            out |= {f"{node.module}.{a.name}" for a in node.names}
    return out


def test_only_the_cli_imports_the_memo():
    allowed = {SRC / "orchestrator" / "__main__.py", SRC / "orchestrator" / "memo.py"}
    users = [p.relative_to(SRC).as_posix() for p in SRC.rglob("*.py") if p not in allowed
             and (any(x == "orchestrator.memo" or x.startswith("orchestrator.memo.") for x in _imports(p))
                  or re.search(r"from orchestrator import [^\n]*\bmemo\b", p.read_text(encoding="utf-8")))]
    assert users == []


def test_nothing_but_the_memo_the_cli_and_the_dashboard_reads_the_memo_files():
    # a prompt builder, a plan or sizing reading data/memo would make the memo an input
    allowed = {"orchestrator/memo.py", "orchestrator/__main__.py", "orchestrator/config.py",
               "dashboard/feed.py", "dashboard/pages.py",
               "dashboard/summary.py"}  # reads the feed's memo key, never the files
    readers = [p.relative_to(SRC).as_posix() for p in SRC.rglob("*.py")
               if p.relative_to(SRC).as_posix() not in allowed
               and re.search(r"""["']memo["'/]|/\s*["']memo""", p.read_text(encoding="utf-8"))]
    assert readers == []


def test_the_memo_imports_nothing_from_results_targets_or_the_lab():
    mods = _imports(SRC / "orchestrator" / "memo.py")
    for banned in ("audit.attribution", "orchestrator.hurdle", "orchestrator.calibration", "orchestrator.ops",
                   "lab", "learning"):
        assert not any(x == banned or x.startswith(banned + ".") for x in mods), banned
    top = {x.split(".")[0] for x in mods}
    assert top <= {"__future__", "json", "math", "re", "dataclasses", "datetime", "decimal", "pathlib", "typing",
                   "zoneinfo", "execution", "risk_gate", "orchestrator", "research"}
    assert {x for x in mods if x.startswith("orchestrator")} <= {"orchestrator.momentum_veto",
                                                                 "orchestrator.momentum_veto.Reviewer",
                                                                 "orchestrator.momentum_veto.review_client"}


# -- the dashboard ---------------------------------------------------------------------------


def test_the_feed_reads_the_latest_memo_and_home_renders_it(facts, tmp_path):
    from dashboard import feed as feed_mod
    from dashboard import pages

    memo = _memo()
    m.write(tmp_path / "memo", facts, memo, m.grade(memo, facts), AS_OF)
    (tmp_path / "memo" / "2026-W49.json").write_text(json.dumps({"week": "2026-W49"}), encoding="utf-8")
    feed: dict = {}
    feed_mod.memo_section(feed, data=tmp_path)
    assert feed["memo"]["week"] == "2026-W50"
    html = pages.memo_card(feed["memo"])
    assert "How they relate" in html and "TLT sits in two accounts." in html and "every holding" in html
    assert not re.search(r"\$\s*\d", html)
    assert "No memo yet" in pages.memo_card(None)
