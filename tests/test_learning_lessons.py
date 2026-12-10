"""The lesson backfill (human ruling 2026-12-10, night): lessons for journal
entries written before the field, into their own append-only file."""
from __future__ import annotations

from types import SimpleNamespace

from learning import lessons, writer
from learning.cases import Case
from learning.journal import Entry


def entry(did, process="wrong_reason", lesson="", resolved="2026-11-01", account="ai-trader"):
    return Entry(decision_id=did, account=account, strategy="ai_trader", kind="trade", resolved_at=resolved,
                 thesis="t", expected="e", actual="a", excess=-1.0, process=process, lesson=lesson)


def case(did, excess=-1.6, own=-1.6, market=0.0):
    return Case(decision_id=did, account="ai-trader", strategy="ai_trader", kind="trade", symbol="UNH",
                opened="2026-10-13", resolved="2026-10-13", direction="long", thesis="beat and raise",
                expected="long UNH", actual="stopped", return_pct=excess, spy_pct=0.0, excess=excess, own_move=own,
                market_move=market, tags={"sector": "money", "regime": "calm_uptrend", "confidence_band": "70-85",
                                          "source": "ai_trader", "instrument": "stock", "entry": "long_after_gap_up"})


ANSWER = {"cause": "reason", "setup": "earnings_drift", "catalyst": "earnings", "expected": "a drift up",
          "actual": "it faded", "post_mortem": "The gap priced the report.",
          "lesson": "Skip earnings-drift longs bought after a gap already priced the report. It faded."}


def caller(answers):
    calls = []

    def call(system, user, tool):
        calls.append(user)
        answer = answers[len(calls) - 1]
        if isinstance(answer, Exception):
            raise answer
        return SimpleNamespace(structured=answer, model="haiku", est_cost_usd=0.004)
    return call, calls


def test_luck_by_code_a_matching_verdict_kept_a_differing_one_not(tmp_path):
    owed = [entry("luck", process="wrong_luck", resolved="2026-11-03"), entry("same", resolved="2026-11-02"),
            entry("differs", process="right_reason", resolved="2026-11-01")]
    cases = {("ai-trader", d): case(d) for d in ("same", "differs")}
    call, calls = caller([ANSWER, ANSWER])
    rows, stats = lessons.backfill(owed, cases, call, max_calls=10, max_spend_usd=1.0, stamp="2026-12-11")
    by = {r.decision_id: r for r in rows}
    assert by["luck"].lesson == writer.LUCK_LESSON and by["luck"].status == "luck" and len(calls) == 2
    # first sentence only, as the writer keeps it
    assert by["same"].status == "written" and by["same"].lesson == ANSWER["lesson"].split(" It faded.")[0]
    assert by["differs"].status == "verdict_differs" and by["differs"].lesson == ""
    assert by["differs"].model_process == "wrong_reason" and by["differs"].process == "right_reason"
    assert stats["written"] == 1 and stats["verdict_differs"] == 1 and stats["luck"] == 1


def test_failures_are_retried_and_lost_cases_recorded_once_and_the_caps_hold(tmp_path):
    owed = [entry("boom", resolved="2026-11-05"), entry("bad", resolved="2026-11-04"),
            entry("gone", resolved="2026-11-03"), entry("capped", resolved="2026-11-02")]
    cases = {("ai-trader", d): case(d) for d in ("boom", "bad", "capped")}
    call, _ = caller([RuntimeError("down"), {**ANSWER, "setup": "vibes"}])
    rows, stats = lessons.backfill(owed, cases, call, max_calls=2, max_spend_usd=1.0, stamp="2026-12-11")
    assert [(r.decision_id, r.status) for r in rows] == [("gone", "no_case")]
    assert stats["failed"] == 2 and stats["no_case"] == 1 and stats["stopped"] == "call cap 2"
    store = lessons.LessonStore(tmp_path / "lessons.jsonl")
    assert store.append(rows) == 1 and store.append(rows) == 0                   # append-only, once a key
    assert lessons.missing(owed, store.keys()) == [owed[0], owed[1], owed[3]]  # failures and the capped one stay owed


def test_readers_take_the_journals_own_lesson_first(tmp_path):
    path = tmp_path / "lessons.jsonl"
    lessons.LessonStore(path).append([lessons.Lesson("ai-trader", "old", "Wait for the pullback.", "written",
                                                     "wrong_reason")])
    own = entry("new", lesson="Its own lesson.")
    filled = lessons.with_lessons([entry("old"), own, entry("none")], path)
    assert [e.lesson for e in filled] == ["Wait for the pullback.", "Its own lesson.", ""]
    assert lessons.missing([entry("old"), own, entry("none")], lessons.LessonStore(path).keys()) == [entry("none")]


def test_the_case_files_carry_a_backfilled_lesson_only_where_the_post_mortem_has_none():
    from lab import library

    paper = [{"event": "position_opened", "pid": "p1", "symbol": "XLE", "instrument": "etf", "scan": "10:00",
              "at": "2026-12-08T15:00:00+00:00", "stop": "90"}]
    review = {"account": "ai-trader", "decision_id": "p1", "process": "wrong_reason", "lesson": ""}
    row = {"account": "ai-trader", "decision_id": "p1", "lesson": "Wait for the pullback.", "status": "written"}
    parts = {p.part: p.data for p in library.build(paper, journal=[review], lessons=[row])}
    assert parts["lesson"]["lesson"] == "Wait for the pullback."
    with_own = {p.part for p in library.build(paper, journal=[dict(review, lesson="Own.")], lessons=[row])}
    assert "lesson" not in with_own
    differs = dict(row, status="verdict_differs", lesson="")
    assert "lesson" not in {p.part for p in library.build(paper, journal=[review], lessons=[differs])}
