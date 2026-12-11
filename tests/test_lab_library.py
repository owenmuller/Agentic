"""Trade case files (human rulings 2026-12-10): assembled from the records,
append-only, one folder a case, an index line at open and at close."""
from __future__ import annotations

import ast
import json
from pathlib import Path

import pytest

from lab import library

T0 = "2026-12-08T15:00:00+00:00"


def plan(pid="p1", symbol="XLE", scan="10:00", at=T0, **extra):
    return {"event": "position_opened", "pid": pid, "symbol": symbol, "instrument": "etf", "scan": scan,
            "at": at, "stop": "90", "nav": "100000", "setup": "orb", "origin": "premarket",
            "thesis": "energy breakout", **extra}


def fill(pid, side, qty, price, at, order="o1", reason="entry"):
    return {"event": "settled", "pid": pid, "side": side, "filled_qty": str(qty), "avg_price": str(price),
            "multiplier": "1", "order_id": order, "reason": reason, "at": at}


def paper_round_trip():
    return [
        {"event": "llm_pass", "scan": "10:00", "at": "2026-12-08T14:59:00+00:00", "market_view": "risk on",
         "brief_arm": "brief", "transcript_hash": "abc", "ideas": [{"symbol": "XLE", "brief_items": "M3"}]},
        {"event": "context_pass", "scan": "10:00", "at": "2026-12-08T14:59:30+00:00",
         "decisions": {"XLE": {"decision": "keep", "reason": "not extended"}},
         "items": [{"symbol": "XLE", "context": "price 95; +0.4% from the prior close"}]},
        plan(),
        fill("p1", "buy", 10, 100, "2026-12-08T15:00:05+00:00"),
        {"event": "move_since_public", "pid": "p1", "at": "2026-12-08T15:00:06+00:00", "status": "ok"},
        fill("p1", "sell", 10, 105, "2026-12-09T15:00:00+00:00", order="o2", reason="target"),
        {"event": "position_closed", "pid": "p1", "reason": "target", "at": "2026-12-09T15:00:01+00:00"},
    ]


def test_a_trade_case_holds_what_the_engine_had_and_what_happened(tmp_path):
    parts = library.build(paper_round_trip())
    by = {p.part: p for p in parts if p.case == "p1"}
    assert set(by) == {"pre_trade", "fill", "exit"} and sum(1 for p in parts if p.part == "fill") == 2
    pre = by["pre_trade"].data
    assert pre["plan"]["thesis"] == "energy breakout" and "event" not in pre["plan"]
    assert pre["scan_pass"]["market_view"] == "risk on" and pre["scan_pass"]["idea"]["brief_items"] == "M3"
    assert pre["context"]["decision"]["decision"] == "keep" and pre["context"]["item"]["context"].startswith("price")
    assert pre["move_since_public"]["status"] == "ok"
    # R from the fills: 10 x (100 - 90) at risk, +50 made
    assert by["exit"].data["r"] == pytest.approx(0.5) and by["exit"].data["reason"] == "target"
    assert by["exit"].at.startswith("2026-12-09")


def test_sync_is_append_only_and_idempotent_and_indexes_open_and_close(tmp_path):
    rows = paper_round_trip()
    first = library.sync(tmp_path, library.build(rows[:4]))            # open, not closed yet
    assert first == {"cases": 1, "new_cases": 1, "parts_written": 2, "index_lines": 1}
    path = tmp_path / "library" / "p1" / "events.jsonl"
    before = path.read_text(encoding="utf-8")
    again = library.sync(tmp_path, library.build(rows[:4]))
    assert again["parts_written"] == 0 and again["index_lines"] == 0
    later = library.sync(tmp_path, library.build(rows))
    assert later["parts_written"] == 2 and later["index_lines"] == 1    # the exit fill, the exit; the close line
    after = path.read_text(encoding="utf-8")
    assert after.startswith(before)                                       # nothing written is ever changed
    index = library.read_index(tmp_path)
    assert [(r["case"], r["event"]) for r in index] == [("p1", "opened"), ("p1", "closed")]
    assert index[0]["kind"] == "trade" and index[0]["setup"] == "orb" and index[1]["r"] == pytest.approx(0.5)
    assert [r["part"] for r in library.read_case(tmp_path, "p1")] == ["pre_trade", "fill", "fill", "exit"]


def test_each_daily_thesis_check_is_its_own_part_once_a_day_and_slot_and_a_failed_one_is_not(tmp_path):
    check = {"event": "thesis_check", "pid": "p1", "slot": "midday", "outcome": "checked", "verdict": "weakened",
             "action": "hold", "reason": "Below VWAP.", "levels": ["price is 0.2% below session VWAP"],
             "cost_usd": "0.0025", "shadow_exit": None, "at": "2026-12-08T17:30:05+00:00"}
    rows = paper_round_trip()[:6] + [
        check, dict(check, at="2026-12-08T17:31:00+00:00", verdict="broken"),      # a repeat of the slot: first wins
        dict(check, slot="open", outcome="failed", at="2026-12-09T14:50:00+00:00"),
        dict(check, slot="open", verdict="intact", at="2026-12-09T14:50:02+00:00")] + paper_round_trip()[6:]
    library.sync(tmp_path, library.build(rows))
    case = library.read_case(tmp_path, "p1")
    checks = [r for r in case if r["part"] == "thesis_check"]
    assert [(c["data"]["slot"], c["data"]["verdict"]) for c in checks] == [("midday", "weakened"), ("open", "intact")]
    assert "cost_usd" not in checks[0]["data"]


def test_a_part_is_written_once_and_a_later_record_of_it_is_not_read(tmp_path):
    rows = paper_round_trip()
    library.sync(tmp_path, library.build(rows))
    changed = [dict(r, thesis="rewritten") if r.get("event") == "position_opened" else r for r in rows]
    assert library.sync(tmp_path, library.build(changed))["parts_written"] == 0
    assert library.read_case(tmp_path, "p1")[0]["data"]["plan"]["thesis"] == "energy breakout"


def test_the_live_part_waits_for_a_final_state():
    rows = paper_round_trip()
    start = {"event": "mirroring_started", "at": "2026-12-01T14:00:00+00:00"}
    skip = {"event": "skip", "pid": "p1", "at": "2026-12-08T15:00:10+00:00",
            "why": "the copy would have been more than 5 minutes late"}
    live = {p.part: p.data for p in library.build(rows, [start, skip]) if p.case == "p1"}["live"]
    assert live["copied"] is False and "5 minutes" in live["why"]
    entry = {"event": "settled", "pid": "p1", "kind": "entry", "filled": "2", "price": "100",
             "at": "2026-12-08T15:00:20+00:00"}
    order = {"event": "order", "kind": "entry", "pid": "p1", "stop": "90"}
    opened = [p for p in library.build(rows, [start, order, entry]) if p.part == "live"]
    assert opened == []                                                  # a copy still open waits
    out = {"event": "settled", "pid": "p1", "kind": "exit", "filled": "2", "price": "104",
           "at": "2026-12-09T15:00:20+00:00"}
    closed = {p.part: p.data for p in library.build(rows, [start, order, entry, out])}["live"]
    assert closed["copied"] is True and closed["live_r"] == pytest.approx(0.4)
    # the paper trade closed and the mirror recorded nothing: final, said so; still open on paper: it waits
    assert {p.part: p.data for p in library.build(rows, [start])}["live"]["reason"] == "no skip recorded"
    assert [p for p in library.build(rows[:4], [start]) if p.part == "live"] == []
    assert {p.part: p.data for p in library.build(rows, [start, order])}["live"]["reason"] == "live order not filled"
    early = {p.part: p.data for p in library.build(rows, [{"event": "mirroring_started",
                                                           "at": "2026-12-10T14:00:00+00:00"}])}["live"]
    assert early == {"copied": False, "why": "before mirroring began", "reason": "before mirroring began"}


def test_refused_ideas_are_cases_with_their_refusal_grade_and_review(tmp_path):
    refusal = {"event": "idea_rejected", "symbol": "PANW", "scan": "10:45", "at": "2026-12-08T15:45:00+00:00",
               "reason": "concentration", "idea": {"symbol": "PANW", "confidence": 60}}
    grade = {"idea_id": "2026-12-08-10:45-PANW", "day": "2026-12-08", "scan": "10:45", "symbol": "PANW",
             "status": "refused", "reason": "concentration", "thesis": "cyber", "excess": None}
    parts = library.build([refusal], grades=[grade])
    assert [(p.case, p.part) for p in parts] == [("idea-2026-12-08-10:45-PANW", "pre_trade")]
    pre = parts[0].data
    assert pre["refusal"]["reason"] == "concentration" and pre["refusal"]["idea"]["confidence"] == 60
    assert pre["proposal"]["thesis"] == "cyber"
    library.sync(tmp_path, parts)
    assert (tmp_path / "library" / "idea-2026-12-08-1045-PANW" / "events.jsonl").exists()
    graded = dict(grade, excess=-2.0, resolved="2026-12-15", spy_pct=1.0)
    review = {"account": "ai-trader", "decision_id": "idea-2026-12-08-10:45-PANW", "kind": "refusal",
              "process": "right_reason", "lesson": "Keep refusing a second cyber bet in one scan.",
              "written_at": "2026-12-15"}
    later = library.sync(tmp_path, library.build([refusal], journal=[review], grades=[graded]))
    assert later["parts_written"] == 2 and later["index_lines"] == 1
    case = library.read_case(tmp_path, "idea-2026-12-08-10:45-PANW")
    assert [r["part"] for r in case] == ["pre_trade", "grade", "review"]
    assert case[2]["data"]["lesson"].startswith("Keep refusing")
    assert library.read_index(tmp_path)[1]["excess"] == -2.0
    # a taken idea is its position's case, never a second one
    taken = dict(grade, status="taken", pid="p9")
    assert library.build([refusal], grades=[taken]) == []


def test_folder_names_are_safe():
    assert library.folder("idea-2026-12-08-trigger 1208-6-PANW") == "idea-2026-12-08-trigger_1208-6-PANW"
    assert library.folder("idea-2026-12-08-10:45-PANW") == "idea-2026-12-08-1045-PANW"
    assert library.folder("a/../b") == "a..b"
    for bad in ("../../etc", "..", "", "/:"):
        with pytest.raises(ValueError):
            library.folder(bad)


def test_a_torn_last_line_is_skipped_never_rewritten(tmp_path):
    rows = paper_round_trip()
    library.sync(tmp_path, library.build(rows[:4]))
    path = tmp_path / "library" / "p1" / "events.jsonl"
    with open(path, "a", encoding="utf-8") as handle:
        handle.write('{"part": "fill", "key": "o2-sell"')                # a crash mid-write
    assert [r["part"] for r in library.read_case(tmp_path, "p1")] == ["pre_trade", "fill"]


def test_the_library_imports_no_learning_prompt_or_engine_code():
    tree = ast.parse(Path(library.__file__).read_text(encoding="utf-8"))
    names = {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    names |= {n.module for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
    assert not any(n.startswith(("learning", "orchestrator", "dashboard", "research")) for n in names)
    assert not any("prompt" in n or "ai_trader" in n or "planner" in n for n in names)
