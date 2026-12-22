"""The Progress tab (DASHBOARD OVERHAUL stage 3, human request 2026-12-15):
plain words only (the code-speak test on each account), this month's goals
against last month's with an arrow each, the highlights from the scorecard's
own figures, and the experiments as plain questions."""
from __future__ import annotations

from datetime import date, datetime, timezone

import pytest

from dashboard import experiments, plain, progress
from test_dashboard import DAYS, _get, _no_system_queue, server, site  # noqa: F401 - the shared fixtures

NOW = datetime(2026, 12, 15, 19, 0, tzinfo=timezone.utc)


def _g(name, met, value, **figures):
    return {"name": name, "met": met, "value": value, "figures": figures}


def _feed() -> dict:
    dec = [_g("return vs SPY", True, "+3.96 pts", ret=-0.020, spy=-0.060),
           _g("mean R", False, "-0.22R over 12", mean=-0.22, n=12),
           _g("chasing", True, "0% (0 of 9)", late=0, n=9),
           _g("rule breaches", True, "0 (12 entries checked)", broken=0, checked=12),
           _g("max drawdown", True, "4.00%", dd=0.04)]
    nov = [_g("return vs SPY", False, "-2.9 pts", ret=-0.060, spy=-0.031),
           _g("mean R", False, "-0.12R", mean=-0.12, n=38),
           _g("chasing", False, "32%", late=12, n=37),
           _g("rule breaches", True, "0", broken=0, checked=38),
           _g("max drawdown", False, "13.7%", dd=0.137)]
    card = {"account": "AI trader (paper)", "start": "2026-12-01", "end": "2026-12-15", "breaches": [],
            "notes": ["1 entry could not be measured for chasing (no prior close or ATR)"]}
    return {"written_at": NOW.isoformat(), "goals": [
        dict(card, label="month to date", goals=dec),
        dict(card, label="November 2026", start="2026-11-01", end="2026-11-30", goals=nov),
        {"account": "Live mirror", "label": "month to date", "start": "2026-12-01", "end": "2026-12-15",
         "breaches": [], "notes": [], "goals": [_g("mean R", None, "no closed trades")]}],
        "attribution": {
            "ai": {"held": {"same day": {"n": 24, "mean": -0.40}, "one night": {"n": 19, "mean": -0.01},
                            "several days": {"n": 36, "mean": 0.17}},
                   "slippage": {"entry": {"n": 79, "mean": 0.021}, "exit": {"n": 77, "mean": -0.004},
                                "stop": {"n": 20, "mean": 0.03}}},
            "live": {"held": {"same day": {"n": 5, "mean": -0.5}, "one night": {"n": 0, "mean": None},
                              "several days": {"n": 4, "mean": 0.1}}, "slippage": {}}},
        "learning": {"process_by_month": {"2026-10": {"right": 11, "n": 25}, "2026-11": {"right": 9, "n": 38},
                                          "2026-12": {"right": 1, "n": 12}}},
        "experiments": {"active": [
            {"id": "planner", "title": "AI trader planner", "question": "Can planning ahead beat the market?",
             "fraction": 0.45, "count": "session 9 of 20, about Dec 30", "due": "2026-12-30",
             "status": "Since Dec 3 the AI trader is -1.8% against SPY's -6.8%."},
            {"id": "wider_stops", "title": "Wider stops", "fraction": 1.0, "count": "the evidence is in",
             "status": "Waiting for your ruling."}], "closed": []}}


class _Src:
    def __init__(self, feed):
        self._feed = feed

    def feed(self):
        return self._feed


@pytest.mark.parametrize("acct", ("ai", "live"))
def test_progress_speaks_no_code(acct):
    html = progress.page(_Src(_feed()), {"acct": acct}, NOW)
    assert plain.code_speak(html) == [], plain.code_speak(html)


@pytest.mark.parametrize("acct", ("ai", "live"))
def test_progress_on_the_fixture_site_speaks_no_code(server, acct):
    status, html = _get(server, f"/report-card?acct={acct}")
    assert status == 200 and ">Progress</h1>" in html
    assert plain.code_speak(html) == [], plain.code_speak(html)


def test_the_head_counts_this_month_against_last():
    html = progress.page(_Src(_feed()), {}, NOW)
    assert "4 of 5 goals met in December" in html and "Up from 1 of 5 in November" in html


def test_each_goal_reads_in_words_with_last_month_and_an_arrow():
    html = progress.page(_Src(_feed()), {"acct": "ai"}, NOW)
    goals = html.split('class="card list goals"', 1)[1].split("</ul>", 1)[0]
    assert "Beat the S&amp;P 500" in goals and "−2.0% against the S&amp;P 500&#x27;s −6.0%" in goals
    assert "Lost 22¢ per $1 risked on average, over 12 trades" in goals
    assert "None of 9 bought late" in goals and "November: 12 of 37 bought late" in goals
    assert "Worst drop 4.0%" in goals and "November: worst drop 13.7%" in goals
    # better: return, chasing, drop; worse: the average trade; the same: rules
    assert goals.count("▲ better") == 3 and goals.count("▼ worse") == 1 and goals.count("= same") == 1


def test_the_trend_follows_which_way_is_better():
    up = {"figures": {"dd": 0.04}}
    down = {"figures": {"dd": 0.10}}
    assert progress.trend("max drawdown", up, down) == "up"
    assert progress.trend("max drawdown", down, up) == "down"
    assert progress.trend("mean R", {"figures": {"mean": 0.3}}, {"figures": {"mean": 0.1}}) == "up"
    assert progress.trend("mean R", {"figures": {"mean": 0.3}}, {"figures": {}}) is None
    assert progress.trend("rule breaches", {"figures": {"broken": 0}}, {"figures": {"broken": 0}}) == "flat"


def test_the_highlights_come_from_the_scorecard_and_the_reviews():
    html = progress.page(_Src(_feed()), {"acct": "ai"}, NOW)
    assert "No late entries this month" in html and "In November, 12 of 37 were." in html
    assert "Ahead of the market" in html and "Down 2.0% this month while the S&amp;P 500 fell 6.0%." in html
    assert "The average trade is still negative" in html and "November lost 12¢ per $1 risked." in html
    assert "The reasoning held up less often" in html and "Oct 44% → Nov 24% → Dec 8%" in html
    assert "in 8% of December&#x27;s 12 reviewed trades." in html
    assert "Below 20%: worth a look" in html
    # flagged, it leads the highlights
    assert html.index("The reasoning held up") < html.index("No late entries this month")


def test_the_live_account_shows_no_review_highlight_and_waits_for_trades():
    html = progress.page(_Src(_feed()), {"acct": "live"}, NOW)
    assert "No goal can be judged yet in December" in html and "Nothing to judge yet" in html
    assert "reasoning held up" not in html


def test_experiments_are_plain_questions_with_a_bar_and_the_details_keep_the_rest():
    html = progress.page(_Src(_feed()), {"acct": "ai"}, NOW)
    exps = html.split('class="card list exps"', 1)[1].split("</ul>", 1)[0]
    assert "Can planning ahead beat the market?" in exps and "About halfway. Decision about Dec 30." in exps
    assert 'style="width:45%"' in exps and "Session 9 of 20, about Dec 30" in exps
    assert "Wider stops" in exps and "it waits for your decision" in exps and 'href="/experiments"' in exps
    details = html.split('<details class="details">', 1)[1]
    assert "-0.22R over 12" in details and "SPY" in details and "could not be measured" in details


def test_no_scorecard_says_so_plainly():
    html = progress.page(_Src({"written_at": NOW.isoformat()}), {}, NOW)
    assert "No goals scorecard yet." in html and "No experiment is running." in html
    assert plain.code_speak(html) == []


def test_every_active_experiment_has_a_plain_question():
    from pathlib import Path

    config = experiments.load(Path(__file__).resolve().parents[1] / "config" / "experiments.yaml")
    for item in config.get("active") or []:
        q = item.get("question")
        assert q and q.endswith("?"), item.get("id")
        assert plain.code_speak(q) == [], (item.get("id"), plain.code_speak(q))


def test_the_goals_carry_their_figures_for_the_dashboard():
    from lab import goals

    g, _ = goals._r_goal([0.5, -0.1])
    assert g.figures == {"mean": pytest.approx(0.2), "n": 2}
    g, _ = goals._chase_goal([0.2, 1.5, None])
    assert g.figures == {"late": 1, "n": 2}
    assert goals._breach_goal([], 0).figures == {}
    assert goals._breach_goal(["x"], 3).figures == {"broken": 1, "checked": 3}


def test_the_feed_counts_reviews_by_month_for_the_ai_trader_only():
    from types import SimpleNamespace as N

    from dashboard import feed

    entries = [N(account="ai-trader", kind="trade", resolved_at="2026-12-03T20:00", process="right_reason"),
               N(account="ai-trader", kind="trade", resolved_at="2026-12-04T20:00", process="wrong_reason"),
               N(account="ai-trader", kind="refusal", resolved_at="2026-12-04T20:00", process="right_reason"),
               N(account="main", kind="trade", resolved_at="2026-12-04T20:00", process="right_reason"),
               N(account="ai-trader", kind="trade", resolved_at=None, process="right_reason")]
    assert feed._process_by_month(entries) == {"2026-12": {"right": 1, "n": 2}}


def test_a_decision_next_year_says_its_year():
    card = {"fraction": 0.2, "due": "2027-10-15", "count": "61 of 365 days"}
    assert progress._plain_progress(card, date(2026, 12, 15)) == "Early days. Decision about Oct 15, 2027."
    assert progress._plain_progress(dict(card, due="2026-12-30"), date(2026, 12, 15)) == \
        "Early days. Decision about Dec 30."


def test_the_reasoning_flag_shows_only_below_20_percent():
    first = date(2026, 12, 1)
    low = progress.reasoning({"2026-11": {"right": 9, "n": 38}, "2026-12": {"right": 1, "n": 12}}, first)
    assert "Below 20%: worth a look" in low and "Nov 24% → Dec 8%" in low and "less often" in low
    ok = progress.reasoning({"2026-11": {"right": 9, "n": 38}, "2026-12": {"right": 3, "n": 12}}, first)
    assert "Below 20%" not in ok and "more often" in ok and "Nov 24% → Dec 25%" in ok
    alone = progress.reasoning({"2026-12": {"right": 1, "n": 2}}, first)
    assert "How often the reasoning held up" in alone and "→" not in alone
    assert progress.reasoning({}, first) == ""


def test_where_the_results_come_from_reads_in_plain_words():
    # human request 2026-12-21, item 5: per $1 risked by holding period, and the prices our orders got
    html = progress.page(_Src(_feed()), {"acct": "ai"}, NOW)
    text = plain.visible_text(html)
    assert "Where the results come from" in text and "Trades held longer did better" in text
    assert "Closed the same day: lost 40¢ per $1 risked (24 trades)." in text
    assert "Held several days: made 17¢ per $1 risked (36 trades)." in text
    assert "buying cost 2¢ per $1 risked and selling cost nothing, on average." in text
    assert "Stopped-out shares sold 3¢ per $1 risked below their stop (20 trades)." in text
    live = plain.visible_text(progress.page(_Src(_feed()), {"acct": "live"}, NOW))
    assert "Held one night" not in live and "The prices our orders got" not in live
    bare = _feed()
    del bare["attribution"]
    assert "Where the results come from" not in progress.page(_Src(bare), {"acct": "ai"}, NOW)
