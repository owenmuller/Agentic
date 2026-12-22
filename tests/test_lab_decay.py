"""The strategy decay alarm (human request 2026-12-21, item 8): report only;
the recent stretch against the strategy's own normal range, with a
recommendation (watch / shrink / retire) that changes nothing."""
from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from dashboard import inbox, plain
from lab import decay
from lab.attribution import Trade

D0 = date(2026, 9, 1)
SESSIONS = [D0 + timedelta(days=i) for i in range(200) if (D0 + timedelta(days=i)).weekday() < 5]


def _trades(rs, start=0, step=1):
    return [(SESSIONS[start + i * step], SESSIONS[start + i * step], r) for i, r in enumerate(rs)]


def test_too_few_trades_or_too_thin_a_baseline_raises_nothing():
    c = decay.trade_check("AI trader", _trades([0.5, -1.0] * 5), SESSIONS)
    assert c.verdict == "ok" and c.note == "10 closed trades of the 20 a check needs"
    assert "no check yet" in decay.words(c)
    c = decay.trade_check("AI trader", _trades([0.5] * 25), SESSIONS[:25])      # the calendar ends today
    assert c.note == "its baseline has 5 trades of the 20 it needs"


def test_a_collapse_against_a_settled_baseline_says_retire_and_a_provisional_one_only_watch():
    good = [1.0, 0.6, -0.5, 1.2, -0.4] * 8                        # 40 baseline trades, mostly winners
    bad = [-1.0] * 20
    settled = decay.trade_check("AI trader", _trades(good, 0) + _trades(bad, 70), SESSIONS[:90])
    assert not settled.provisional and settled.verdict == "retire"
    assert "We recommend: retire it. Nothing changes until you decide." in decay.words(settled)
    young = decay.trade_check("AI trader", _trades(good[:25], 0) + _trades(bad, 25), SESSIONS[:45])
    assert young.provisional and young.verdict == "watch"
    assert "provisional until it has 60 sessions" in decay.words(young)


def test_a_stretch_like_its_baseline_is_inside_its_range():
    rs = [1.0, 0.6, -0.5, 1.2, -0.4] * 12
    c = decay.trade_check("AI trader", _trades(rs, 0), SESSIONS[:60])
    assert c.verdict == "ok" and "inside its normal range: nothing to do" in decay.words(c)


def test_a_session_strategy_is_judged_on_its_excess_over_its_benchmark():
    excess = {SESSIONS[i]: (0.002 if i % 3 else -0.001) for i in range(60)}
    excess.update({SESSIONS[60 + i]: -0.004 for i in range(30)})
    c = decay.session_check("Momentum rules", excess)
    assert c.kind == "sessions" and c.verdict in ("shrink", "retire") and not c.provisional
    assert "against SPMO" in decay.words(c)


def test_each_ab_arm_side_is_its_own_strategy():
    events = [dict(event="trigger_armed", tid="t1", cases_arm="cases"),
              dict(event="position_opened", pid="p1", trigger_id="t1"),
              dict(event="position_opened", pid="p2", arms={"single-stock bar": "on"})]
    assert decay.arm_sides(events) == {"p1": {"past cases": "shown"}, "p2": {"single-stock bar": "on"}}
    paper = [Trade("p1", D0, D0, "same day", 0.5), Trade("p2", D0, D0, "same day", -0.2)]
    names = [c.name for c in decay.checks(paper, [], events, SESSIONS)]
    assert names == ["AI trader", "Live account", "AI trader, past cases shown", "AI trader, single-stock bar on"]


def test_the_card_line_and_the_inbox_show_only_what_is_flagged_and_only_shrink_or_retire_is_red():
    good = [1.0, 0.6, -0.5, 1.2, -0.4] * 8
    flagged = decay.trade_check("AI trader", _trades(good, 0) + _trades([-1.0] * 20, 70), SESSIONS[:90])
    fine = decay.trade_check("Live account", _trades(good * 2, 0), SESSIONS[:80])
    assert decay.card_line([flagged, fine]) == "AI trader: retire"
    assert decay.card_line([fine]).startswith("every strategy inside its normal range (1 checked")
    feed = {"decay": [decay.as_dict(flagged), decay.as_dict(fine)]}
    # human ruling 2026-12-21, night: "shrink" or "retire" is a red, counted card under "Needs you",
    # so the grey Strategy check section does not repeat it; "watch" stays grey there, never counted
    from datetime import datetime, timezone
    from dashboard import digest as dg
    now = datetime(2026, 12, 21, 21, 0, tzinfo=timezone.utc)
    assert inbox.strategy_section(feed) == ""
    (item,) = dg.status(feed, now).red
    assert item.count == 1 and not item.key
    card = inbox.card_for(item, now)
    assert card.head == "Far worse than usual: AI trader" and card.tone == "bad"
    assert card.rec.startswith("Retire it, or decide to keep it as it is.") and "We recommend" not in card.what
    assert plain.code_speak(card.head + " " + card.what + " " + card.rec) == []
    watch = dict(decay.as_dict(flagged), verdict="watch")
    assert dg.status({"decay": [watch]}, now).red == []
    assert "Worth watching: AI trader" in inbox.strategy_section({"decay": [watch]})
    shrink = dict(decay.as_dict(flagged), verdict="shrink")
    (item,) = dg.status({"decay": [shrink]}, now).red
    assert inbox.card_for(item, now).head == "Doing worse than usual: AI trader"
    assert inbox.card_for(item, now).rec.startswith("Shrink it")
    assert inbox.strategy_section({"decay": [decay.as_dict(fine)]}) == ""


def test_only_the_friday_board_reads_the_attribution_and_the_alarm():
    """Report only (Constraint #6; Standards, item 1): no prompt builder,
    engine, sizing input or brief may import either module."""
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

    fenced = ("lab.decay", "lab.attribution")
    allowed = {src / "lab" / "scoreboard_run.py", src / "lab" / "decay.py", src / "lab" / "attribution.py"}
    users = [p.relative_to(src).as_posix() for p in src.rglob("*.py") if p not in allowed
             and any(m == f or m.startswith(f + ".") for m in imports(p) for f in fenced)]
    assert users == []
    assert not {m for m in imports(src / "lab" / "decay.py") if m.split(".")[0] in
                ("lab", "execution", "learning", "orchestrator", "research", "dashboard")}
