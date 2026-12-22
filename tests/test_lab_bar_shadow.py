"""The single-stock bar's turned-away ideas, graded on paper (human ruling
2026-12-21, night, item 1): every idea the bar refuses is replayed with its
own entry rule, stop, target and horizon and reported by conviction band
(under 60, 60 to 69, 70 and over). Report only: nothing reads it back."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone
from decimal import Decimal as D
from types import SimpleNamespace

from lab import arms, bar_shadow, planner
from tests.test_lab_planner import AI, CFG, DAY, OPEN, item, session

NOW = datetime(2027, 1, 15, 21, 0, tzinfo=timezone.utc)
CONF = arms.BAR_REFUSAL + "confidence 60 below 70 for a single company"
NO_CAT = arms.BAR_REFUSAL + "no catalyst stated for a single company"


def _refused(minute=5, reason=CONF, **over):
    at = (OPEN - timedelta(minutes=9) + timedelta(minutes=minute)).isoformat()
    return dict(event="trigger_refused", at=at, plan="premarket", tid="T1", item=item(**over), reason=reason,
                arms={"single_stock_bar": "on"})


class Sim:
    """The review shadows' simulator, canned: +1.5 stop distances for AAPL, a stop for MSFT."""

    def __init__(self, status="done"):
        self.status, self.calls = status, []

    def run(self, symbol, instrument, horizon, opened, anchor, stop, target):
        self.calls.append((symbol, instrument, horizon, opened, anchor, stop, target))
        if self.status != "done":
            return SimpleNamespace(status=self.status, reason=None, ret=None)
        stop_f = abs(anchor - stop) / anchor
        won = symbol != "MSFT"
        return SimpleNamespace(status="done", reason="target" if won else "stop",
                               ret=1.5 * stop_f if won else -stop_f)


def _breakout():
    # a 15-minute opening range near 100, then a close above it on volume at 09:51
    return session([100.0] * 20 + [100.4] * 3)


def _grade(found, sim=None, sessions=None, known=None, now=NOW):
    sessions = sessions or {}
    return bar_shadow.grade(found, session_for=lambda symbol, day: sessions.get(symbol, _breakout()),
                            sim=sim or Sim(), cfg=CFG, ai=AI, now=now, gap_band=D("0.005"), known=known)


def test_only_the_bars_refusals_are_collected_one_an_idea_a_day():
    events = [
        _refused(), _refused(minute=160),                                        # the same idea at a re-plan: once
        _refused(symbol="MSFT", reason=NO_CAT, confidence=72),
        dict(event="trigger_refused", at=OPEN.isoformat(), plan="premarket", item=item(symbol="NVDA"),
             reason="reward:risk 1.50 below 2.0"),                               # another rule's refusal
        dict(event="trigger_refused", at=OPEN.isoformat(), plan="premarket", item=item(symbol="QQQ"),
             reason="rules-first: QQQ orb up is not on today's candidate list")]
    found = bar_shadow.collect(events)
    assert sorted(found) == [f"{DAY}|AAPL|up", f"{DAY}|MSFT|up"]
    assert len(found[f"{DAY}|AAPL|up"]) == 2
    msft = found[f"{DAY}|MSFT|up"][0]
    assert (msft.why, msft.confidence, bar_shadow.band(msft.confidence)) == ("no catalyst", 72, "70 and over")
    assert found[f"{DAY}|AAPL|up"][0].why == "confidence"


def test_the_bands_are_the_rulings_three():
    assert [bar_shadow.band(c) for c in (50, 59, 60, 69, 70, 95, None)] == [
        "under 60", "under 60", "60 to 69", "60 to 69", "70 and over", "70 and over", "under 60"]


def test_an_idea_is_entered_by_its_own_rule_and_graded_per_dollar_risked():
    sim = Sim()
    (row,) = _grade(bar_shadow.collect([_refused()]), sim)
    assert row["status"] == "entered" and row["exit_reason"] == "target" and abs(row["r"] - 1.5) < 1e-9
    (symbol, instrument, horizon, opened, anchor, stop, target), = sim.calls
    assert (symbol, instrument, horizon) == ("AAPL", "stock", "days")
    assert abs(anchor - 100.4) < 1e-9                                       # the fire bar's close
    assert abs(stop - 100.4 * 0.98) < 1e-9 and abs(target - 100.4 * 1.04) < 1e-9   # its own 2% stop and 4% target
    assert row["entered_at"] == opened.isoformat() and row["confidence"] == 60
    # a put's levels mirror: the stop above, the target below
    sim = Sim()
    down = session([100.0] * 20 + [99.6] * 3)
    (row,) = _grade(bar_shadow.collect([_refused(symbol="TSLA", instrument="put", direction="down")]), sim,
                    {"TSLA": down})
    assert row["status"] == "entered" and sim.calls[0][5] > sim.calls[0][4] > sim.calls[0][6]


def test_an_idea_that_never_triggers_or_that_the_anti_chase_rule_passes_by_is_not_entered():
    flat = session([100.0] * 40)
    (row,) = _grade(bar_shadow.collect([_refused()]), sessions={"AAPL": flat})
    assert row["status"] == "not_triggered" and row["r"] is None
    # turned away after the breakout bar closed: the engine evaluates from then on only
    late = _grade(bar_shadow.collect([_refused(minute=200, expires="10:00")]))
    assert late[0]["status"] == "not_triggered"
    runaway = session([100.0] * 20 + [104.0] * 3)                           # 2 ATR beyond its level
    (row,) = _grade(bar_shadow.collect([_refused()]), sessions={"AAPL": runaway})
    assert row["status"] == "passed_by" and "anti-chase" in row["note"]


def test_a_session_not_over_or_an_exit_still_running_waits_and_is_tried_again_only_on_a_later_day():
    found = bar_shadow.collect([_refused()])
    (row,) = bar_shadow.grade(found, session_for=lambda s, d: None, sim=Sim(), cfg=CFG, ai=AI, now=NOW,
                              gap_band=D("0.005"))
    assert row["status"] == "pending" and row["tried"] == "2027-01-15"
    (row2,) = _grade(bar_shadow.collect([_refused()]), Sim("pending"))
    assert row2["status"] == "pending" and "horizon has not ended" in row2["note"]
    # kept by the caller: not fetched again the same ET day, tried again on the next
    calls = []

    def session_for(symbol, day):
        calls.append(symbol)
        return _breakout()
    kw = dict(sim=Sim(), cfg=CFG, ai=AI, gap_band=D("0.005"), known={row["key"]: row})
    (same,) = bar_shadow.grade(bar_shadow.collect([_refused()]), session_for=session_for, now=NOW, **kw)
    assert same == row and calls == []
    (later,) = bar_shadow.grade(bar_shadow.collect([_refused()]), session_for=session_for,
                                now=NOW + timedelta(days=1), **kw)
    assert later["status"] == "entered" and calls == ["AAPL"]
    # a final row is never fetched again
    calls.clear()
    (kept,) = bar_shadow.grade(bar_shadow.collect([_refused()]), session_for=session_for,
                               now=NOW + timedelta(days=9), sim=Sim(), cfg=CFG, ai=AI, gap_band=D("0.005"),
                               known={later["key"]: later})
    assert kept == later and calls == []


def test_one_ideas_data_failure_is_reported_and_never_stops_the_rest():
    reports = []

    def session_for(symbol, day):
        if symbol == "AAPL":
            raise RuntimeError("HTTP 500")
        return _breakout()
    rows = bar_shadow.grade(bar_shadow.collect([_refused(), _refused(symbol="MSFT")]), session_for=session_for,
                            sim=Sim(), cfg=CFG, ai=AI, now=NOW, gap_band=D("0.005"),
                            report=lambda source, message: reports.append((source, message)))
    by = {r["symbol"]: r for r in rows}
    assert by["AAPL"]["status"] == "no_bars" and by["MSFT"]["status"] == "entered"
    assert reports and reports[0][0] == bar_shadow.SOURCE and "AAPL" in reports[0][1]


def test_an_idea_armed_later_the_same_day_was_not_lost_and_is_not_graded():
    later = (OPEN + timedelta(hours=3)).isoformat()
    events = [_refused(), dict(event="trigger_armed", at=later, tid="T9",
                               trigger=dict(symbol="AAPL", direction="up", setup="orb"))]
    sim = Sim()
    (row,) = _grade(bar_shadow.collect(events), sim)
    assert row["status"] == "armed_later" and sim.calls == []
    found = bar_shadow.summary([row])
    assert found["armed_later"] == 1 and found["all"].turned_away == 0
    assert "came back the same day" in bar_shadow.words(found)


def test_an_evening_scenario_is_graded_only_on_its_own_branch_else_the_mornings_refusal_stands():
    def draft(branch):
        return {"for_session": DAY.isoformat(),
                "refused": [{"id": "S1", "item": dict(item(), branch=branch), "reason": CONF},
                            {"id": "S2", "item": dict(item(symbol="XLE", instrument="etf"), branch="flat"),
                             "reason": "a long against the trend_down/risk_on regime"}]}
    flat_open = _breakout()                                                  # opens at 100 against a 100 close
    found = bar_shadow.collect([], [draft("flat")])
    assert sorted(found) == [f"{DAY}|AAPL|up"]                               # another rule's refusal is not the bar's
    (row,) = _grade(found, sessions={"AAPL": flat_open})
    assert row["status"] == "entered" and row["source"] == "evening" and row["at"] is None
    (row,) = _grade(bar_shadow.collect([], [draft("gap_up")]), sessions={"AAPL": flat_open})
    assert row["status"] == "branch_not_live" and "the open was flat" in row["note"]
    # off its branch, but the morning turned the same idea away too: the morning's refusal is the one graded
    (row,) = _grade(bar_shadow.collect([_refused()], [draft("gap_up")]), sessions={"AAPL": flat_open})
    assert row["status"] == "entered" and row["source"] == "premarket"


def test_an_idea_that_is_not_a_complete_trigger_is_counted_apart():
    (row,) = _grade(bar_shadow.collect([_refused(expires="soon")]))
    assert row["status"] == "unreadable"
    assert bar_shadow.summary([row])["unreadable"] == 1
    idea = bar_shadow.collect([_refused(expires="15:45")])[f"{DAY}|AAPL|up"][0]
    assert bar_shadow.as_trigger(idea, AI).expires == AI.no_entries_after     # never past the day's cutoff
    idea = bar_shadow.collect([_refused(level="or_high")])[f"{DAY}|AAPL|up"][0]
    assert bar_shadow.as_trigger(idea, AI).level is None                      # an orb computes its own level


def test_the_summary_splits_by_conviction_and_always_carries_the_range():
    from dashboard import plain

    rows = []
    for i, (conf, r) in enumerate([(55, -1.0), (55, 0.5), (58, -1.0), (62, 1.5), (65, None), (75, 2.0)]):
        rows.append({"key": f"k{i}", "confidence": conf, "why": "no catalyst" if conf >= 70 else "confidence",
                     "status": "entered" if r is not None else "not_triggered", "r": r})
    rows.append({"key": "p", "confidence": 61, "why": "confidence", "status": "pending", "r": None})
    found = bar_shadow.summary(rows)
    low, mid, high = found["bands"]
    assert (low.label, low.turned_away, low.entered, low.won) == ("under 60", 3, 3, 1)
    assert abs(low.mean_r + 0.5) < 1e-9 and low.low <= low.mean_r <= low.high
    assert (mid.turned_away, mid.entered, mid.not_triggered, mid.waiting, mid.low) == (3, 1, 1, 1, None)
    assert (high.turned_away, high.entered, high.no_catalyst, high.mean_r) == (1, 1, 1, 2.0)
    total = found["all"]
    assert (total.turned_away, total.entered, total.won, total.no_catalyst) == (7, 5, 3, 1)
    text = bar_shadow.words(found)
    assert "Single-company ideas turned away on the test's days: 7, 1 of them for having no dated reason." in text
    assert "Conviction under 60: 3 turned away, 3 would have been bought and on average lost 50¢ per $1 risked" in text
    assert "95% range" in text and "one trade has no range" in text
    assert "Conviction 70 and over: 1 turned away" in text and "1 still running or waiting for prices." in text
    # human ruling 2026-12-22: "best case, not comparable to real trades" beside the grades, everywhere
    assert text.count(bar_shadow.CAVEAT) == 2 and bar_shadow.CAVEAT == "best case, not comparable to real trades"
    assert "Followed on paper (best case, not comparable to real trades)" in text
    assert plain.code_speak(text) == []
    block = bar_shadow.lines(found)
    assert block[0].startswith("SINGLE-STOCK BAR, TURNED-AWAY IDEAS ON PAPER") and "under 60: refused 3" in block[1]
    assert "BEST CASE, NOT COMPARABLE TO REAL TRADES" in block[0]
    feed = bar_shadow.as_dict(found, rows)
    assert feed["words"] == text and len(feed["rows"]) == 7 and "values" not in feed["all"]
    empty = bar_shadow.summary([])
    assert bar_shadow.words(empty) == "Single-company ideas turned away on the test's days: none yet."
    assert plain.code_speak(bar_shadow.words(empty)) == []
    assert bar_shadow.interval([1.0]) is None


def test_progress_and_the_friday_card_show_the_paper_grades_in_plain_words():
    from dashboard import plain, progress
    from lab import reports

    found = bar_shadow.summary([{"key": "a", "confidence": 62, "why": "confidence", "status": "entered", "r": 0.4},
                                {"key": "b", "confidence": 64, "why": "confidence", "status": "entered", "r": -1.0}])
    cards = progress.arms_cards({"arms": [], "bar_shadow": bar_shadow.as_dict(found, [])})
    assert len(cards) == 1 and "Funds only (in practice): the ideas turned away, on paper" in cards[0]
    assert "Conviction 60 to 69: 2 turned away" in cards[0] and plain.code_speak(cards[0]) == []
    assert progress.arms_cards({"arms": []}) == []
    assert plain.code_speak(bar_shadow.words(found)) == []
    # the Friday card carries the board's line under its own heading
    import inspect
    assert "Funds only (in practice), on paper (best case, not comparable to real trades)" in inspect.getsource(reports)
    assert "on paper (best case, not comparable to real trades)" in cards[0]
    assert cards[0].count("best case, not comparable to real trades") == 3


def test_the_feed_keeps_the_rows_in_its_own_directory_and_serves_only_the_summary(tmp_path):
    from dashboard import feed

    assert feed._bar_known(tmp_path) == {}
    rows = [{"key": "2026-12-23|AAPL|up", "status": "entered", "r": 0.4, "confidence": 62, "why": "confidence"}]
    section = bar_shadow.as_dict(bar_shadow.summary(rows), rows)
    served = feed._keep_bar_rows(tmp_path, section)
    assert "rows" not in served and served["words"] == section["words"]
    assert feed._bar_known(tmp_path) == {"2026-12-23|AAPL|up": rows[0]}
    assert feed._keep_bar_rows(tmp_path, {}) == {}                            # nothing graded: nothing written
    assert feed._bar_known(tmp_path) == {"2026-12-23|AAPL|up": rows[0]}


def test_only_the_friday_board_reads_the_paper_grades():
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

    allowed = {src / "lab" / "scoreboard_run.py", src / "lab" / "bar_shadow.py"}
    users = [p.relative_to(src).as_posix() for p in src.rglob("*.py") if p not in allowed
             and any(m == "lab.bar_shadow" or m.startswith("lab.bar_shadow.") for m in imports(p))]
    assert users == []
    # it reads the planner's pure rules and the coin's constants; nothing of prompts, engines or accounts
    mine = {m for m in imports(src / "lab" / "bar_shadow.py") if m.split(".")[0] in
            ("lab", "execution", "learning", "orchestrator", "research", "dashboard")}
    assert mine <= {"lab", "lab.planner", "lab.arms", "lab.arms.BAR_REFUSAL"}
    # the feed's kept rows are read by the feed alone: no prompt builder, engine or brief opens the file
    for path in src.rglob("*.py"):
        if path.name != "feed.py" and "bar_shadow.json" in path.read_text(encoding="utf-8"):
            raise AssertionError(f"{path} reads the kept paper grades")
