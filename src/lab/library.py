"""Trade case files (human rulings 2026-12-10; design
docs/design/2026-12-10-library-selfheal-ux.md section 1): one folder per
decision, assembled from records that already exist. No model call.

A case is an AI-trader position (its id is the position id) or an idea that was
refused or never placed (``idea-<day>-<scan>-<symbol>``, the learning journal's
id). Its parts, each one JSON line in ``library/<case>/events.jsonl``:

  pre_trade  what the engine had when it acted, as it recorded it then: the plan
             row, the trigger and the plan pass that armed it (regime call and
             its inputs), or the scan pass (market view, the idea, its brief
             items), the intraday context the confirm step saw, the catalyst
             and the move since it went public, the premium check; for a refused
             idea, the refusal and the idea as proposed
  fill       each entry or exit fill (one line an order and side)
  exit       the paper close: reason, result per unit of risk, the exit shadow
  live       the live account's copy (its own R) or its skip and why, once final
  grade      the idea graded at its stated horizon, against SPY
  review     the post-mortem and its lesson, from the learning journal
  lesson     a lesson backfilled for a post-mortem written before the lesson
             field (data/learning/lessons.jsonl; ruling 2026-12-10, night)

Append-only: a part is written once, the first time its record exists, and a
file is never rewritten (a later record of the same part is not read). The
index (``library/index.jsonl``) gets one line when a case opens and one when it
closes. The AI trader's unit writes it into its own tree; the live mirror's
ledger and the learning files are read as files (lab imports no learning code;
the live mirror's code is not touched).

Dollar fields stay as the engine recorded them, for the human. Anything that
renders a case into a prompt (the step-4 retrieval) must read only the
per-unit-of-risk and against-SPY figures (Constraint #6; ruling 2026-12-10,
item 1).
"""
from __future__ import annotations

import json
import re
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path
from typing import Any, Iterable, Optional, Sequence

from lab import rmultiple, twins

LIBRARY_DIR = "library"
INDEX_FILE = "index.jsonl"
EVENTS_FILE = "events.jsonl"
PARTS = ("pre_trade", "fill", "thesis_check", "exit", "live", "grade", "review", "lesson")
#: what a case keeps of each daily thesis check (ruling 2026-12-10, items 3-4; log-only)
THESIS_KEYS = ("slot", "verdict", "invalidation_met", "action", "reason", "levels", "headlines", "regime",
               "shadow_exit", "model")
#: what a refused idea's case keeps from its grade row as its proposal
PROPOSAL_KEYS = ("symbol", "direction", "instrument", "horizon", "confidence", "thesis", "catalyst", "theme",
                 "stop_pct", "target_pct", "moved_since_close", "brief_arm", "reason", "scan", "day")
GRADE_KEYS = ("status", "resolved", "sessions", "return_pct", "underlying_pct", "spy_pct", "excess")
REVIEW_KEYS = ("kind", "process", "excess", "expected", "actual", "post_mortem", "lesson", "tags", "resolved_at",
               "written_at", "model")


@dataclass(frozen=True)
class Part:
    case: str
    part: str            # one of PARTS
    key: str             # unique within the case: a part is written once per key
    at: Optional[str]    # when the recorded thing happened (ISO), not when it was copied here
    data: dict


def folder(case: str) -> str:
    """A case id as a folder name: letters, digits, dot, dash and underscore
    only (an idea id carries a scan time's colon and a trigger's space)."""
    name = re.sub(r"[^A-Za-z0-9._-]", "", case.replace(" ", "_"))[:80]
    if not name or name.startswith("."):
        raise ValueError(f"case id {case!r} has no usable folder name")
    return name


def _ny_day(stamp: Any) -> Optional[date]:
    at = twins._at(stamp)
    return at.astimezone(twins.NY).date() if at else None


def _obj(value: Any) -> Any:
    """A ledger field that holds a dict or list, whether stored as one or as JSON text."""
    if isinstance(value, str) and value[:1] in "{[":
        try:
            return json.loads(value)
        except ValueError:
            return value
    return value


def _clean(row: dict) -> dict:
    return {k: _obj(v) for k, v in row.items() if k != "event"}


def _idea_from_pass(pass_row: dict, symbol: str) -> Optional[dict]:
    for idea in _obj(pass_row.get("ideas")) or []:
        if isinstance(idea, dict) and str(idea.get("symbol") or idea.get("underlying") or "").upper() == symbol:
            return idea
    return None


def _same_day_scan(rows: Iterable[dict], day: Optional[date], scan: Any) -> list[dict]:
    return [r for r in rows if _ny_day(r.get("at")) == day and str(r.get("scan")) == str(scan)]


def pre_trade(plan: dict, paper: Sequence[dict]) -> dict:
    """The pre-trade part of a position: its plan row and the rows that led to
    it, as the engine recorded them."""
    day, symbol = _ny_day(plan.get("at")), str(plan.get("symbol") or "").upper()
    out: dict = {"plan": _clean(plan)}
    tid = plan.get("trigger_id")
    if tid:
        armed = [e for e in paper if e.get("event") == "trigger_armed" and str(e.get("tid")) == str(tid)]
        if armed:
            a = armed[-1]
            out["trigger"] = {"armed_at": a.get("at"), "plan": a.get("plan"), "trigger": _obj(a.get("trigger")),
                              "regime": _obj(a.get("regime"))}
            passes = [p for p in _same_day_scan((e for e in paper if e.get("event") == "plan_pass"), day,
                                                a.get("plan"))]
            if passes:
                p = passes[-1]
                out["plan_pass"] = {"at": p.get("at"), "scan": p.get("scan"), "regime": _obj(p.get("regime")),
                                    "regime_inputs": _obj(p.get("regime_inputs")),
                                    "transcript_hash": p.get("transcript_hash"), "model": p.get("model"),
                                    "news": p.get("news")}
        out["premium_check"] = [_clean(e) for e in paper
                                if e.get("event") == "option_affordability" and str(e.get("tid")) == str(tid)]
    else:
        passes = _same_day_scan((e for e in paper if e.get("event") == "llm_pass"), day, plan.get("scan"))
        if passes:
            p = passes[-1]
            out["scan_pass"] = {"at": p.get("at"), "scan": p.get("scan"), "market_view": p.get("market_view"),
                                "brief_arm": p.get("brief_arm"), "transcript_hash": p.get("transcript_hash"),
                                "model": p.get("model"), "idea": _idea_from_pass(p, symbol), "news": p.get("news")}
    contexts = _same_day_scan((e for e in paper if e.get("event") == "context_pass"), day, plan.get("scan"))
    for c in reversed(contexts):
        decision = (_obj(c.get("decisions")) or {}).get(symbol) if isinstance(_obj(c.get("decisions")), dict) else None
        item = next((i for i in _obj(c.get("items")) or [] if isinstance(i, dict)
                     and str(i.get("symbol") or "").upper() == symbol), None)
        if decision or item:
            out["context"] = {"at": c.get("at"), "decision": decision, "item": item}
            break
    moves = [e for e in paper if e.get("event") == "move_since_public" and e.get("pid") == plan.get("pid")]
    if moves:
        out["move_since_public"] = _clean(moves[-1])
    return out


def _live_part(pid: str, plan: dict, live: dict, paper_closed: Optional[datetime]) -> Optional[dict]:
    """The live account's side, once it is final, read as the dashboard's
    Trades rows read it: a closed copy with its own R; a trade opened before
    mirroring began; a skip and why; a broker refusal; and, once the paper
    trade has closed, a copy that never filled or no skip recorded. A copy
    still open, or a paper trade still open with nothing recorded, waits."""
    p = live["positions"].get(pid)
    if p is not None:
        if p.get("closed") is None:
            return None
        copy = twins.copy_kind(p)
        # the paper plan's stop for a stock copy; a proxy or stand-in carries its own (lab.twins)
        stop = rmultiple._f(plan.get("stop")) if copy == "stock" else None
        return {"at": p["closed"].isoformat(), "data": {
            "copied": True, "copy": copy, "opened": p["opened"].isoformat(),
            "closed": p["closed"].isoformat(), "live_r": twins.live_r(p, stop)}}
    opened = twins._at(plan.get("at"))
    began = live["began"]
    if began is None or (opened is not None and opened < began):
        return {"at": plan.get("at"), "data": {"copied": False, "why": "before mirroring began",
                                               "reason": "before mirroring began"}}
    if pid in live["skips"]:
        s = live["skips"][pid]
        why = str(s.get("why") or "")
        return {"at": s.get("at"), "data": {"copied": False, "why": why,
                                             "reason": twins.classify(why, plan.get("instrument"))}}
    if pid in live["refused"]:
        r = live["refused"][pid]
        return {"at": r.get("at"), "data": {"copied": False, "why": str(r.get("why") or r.get("error") or ""),
                                             "reason": twins.BROKER}}
    if paper_closed is None:
        return None
    reason = twins.UNFILLED if pid in live["entered"] else twins.NO_SKIP
    return {"at": paper_closed.isoformat(), "data": {"copied": False, "why": "", "reason": reason}}


def build(paper: Sequence[dict], live: Sequence[dict] = (), journal: Sequence[dict] = (),
          grades: Sequence[dict] = (), lessons: Sequence[dict] = ()) -> list[Part]:
    """Every part every case has today, in order. Pure: the same records give
    the same parts."""
    parts: list[Part] = []
    reviews = {str(j.get("decision_id")): j for j in journal if j.get("account") == "ai-trader"}
    backfilled = {str(r.get("decision_id")): r for r in lessons
                  if r.get("account") == "ai-trader" and r.get("lesson") and r.get("status") in ("written", "luck")}
    by_pid = {str(g.get("pid")): g for g in grades if g.get("pid")}
    plans = [e for e in paper if e.get("event") == "position_opened" and e.get("pid")]
    positions = twins.paper_positions(paper)
    risks = rmultiple.risks(list(paper))
    closes: dict[str, dict] = {}
    for e in paper:
        if e.get("event") == "position_closed" and e.get("pid"):
            closes[str(e["pid"])] = e
    mirror = {"positions": twins.live_positions(live), "began": twins.mirroring_start(live),
              "skips": {str(e["pid"]): e for e in live if e.get("event") == "skip" and e.get("pid")},
              "refused": {str(e["pid"]): e for e in live if e.get("event") == "broker_refused" and e.get("pid")},
              "entered": {e.get("pid") for e in live
                          if e.get("event") in ("order", "settled") and e.get("kind") == "entry"}}

    def add(case: str, part: str, key: str, at: Any, data: dict) -> None:
        parts.append(Part(case, part, key, None if at is None else str(at), data))

    for plan in plans:
        pid = str(plan["pid"])
        add(pid, "pre_trade", "pre_trade", plan.get("at"), pre_trade(plan, paper))
        for e in paper:
            if (e.get("event") == "settled" and e.get("pid") == pid and (rmultiple._f(e.get("filled_qty")) or 0) > 0):
                add(pid, "fill", f"{e.get('order_id') or e.get('at')}-{e.get('side')}", e.get("at"), {
                    k: e.get(k) for k in ("side", "reason", "symbol", "instrument", "filled_qty", "avg_price",
                                          "limit", "modelled", "multiplier", "order_id")})
        checked: set[str] = set()
        for e in paper:
            if e.get("event") == "thesis_check" and e.get("pid") == pid and e.get("outcome") == "checked":
                key = f"thesis_check-{_ny_day(e.get('at'))}-{e.get('slot')}"
                if key not in checked:      # one a day and slot: the first record wins
                    checked.add(key)
                    add(pid, "thesis_check", key, e.get("at"), {k: e.get(k) for k in THESIS_KEYS})
        pos, close = positions.get(pid), closes.get(pid)
        if pos is not None and pos.get("closed") is not None:
            risk = risks.get(pid)
            add(pid, "exit", "exit", pos["closed"].isoformat(), {
                "reason": (close or {}).get("reason"), "r": pos.get("r"),
                "risk_nav_share": risk.nav_share if risk else None,
                "pnl": pos.get("pnl"),
                "exit_shadow": [_clean(e) for e in paper if e.get("event") == "exit_shadow" and e.get("pid") == pid]})
        elif pos is None and close is not None:
            # placed and never filled: closed with no trade
            add(pid, "exit", "exit", close.get("at"), {"reason": close.get("reason"), "r": None, "filled": False})
        if live and pos is not None:
            # an entry that never filled on paper is no trade to copy (as the Trades rows read it)
            lp = _live_part(pid, plan, mirror, pos.get("closed"))
            if lp is not None:
                add(pid, "live", "live", lp["at"], lp["data"])
        g = by_pid.get(pid)
        if g is not None and g.get("excess") is not None:
            add(pid, "grade", "grade", g.get("resolved"), {k: g.get(k) for k in GRADE_KEYS})
        j = reviews.get(pid)
        if j is not None:
            add(pid, "review", "review", j.get("written_at") or j.get("resolved_at"), {k: j.get(k) for k in REVIEW_KEYS})
            _backfilled_lesson(add, pid, j, backfilled)

    # ideas refused or never placed: their grade row names them; the matching refusal row is the pre-trade record
    rejected = [e for e in paper if e.get("event") == "idea_rejected"]
    for g in grades:
        if g.get("pid") or g.get("status") == "taken" or not g.get("idea_id"):
            continue
        case = f"idea-{g['idea_id']}"
        day, symbol = date.fromisoformat(str(g["day"])) if g.get("day") else None, str(g.get("symbol") or "")
        refusal = [e for e in _same_day_scan(rejected, day, g.get("scan")) if str(e.get("symbol")) == symbol]
        r = refusal[-1] if refusal else {}
        add(case, "pre_trade", "pre_trade", r.get("at") or g.get("day"), {
            "proposal": {k: g.get(k) for k in PROPOSAL_KEYS},
            "refusal": {"at": r.get("at"), "reason": r.get("reason") or g.get("reason"), "scan": r.get("scan"),
                        "idea": _obj(r.get("idea"))} if r else {"reason": g.get("reason")}})
        if g.get("excess") is not None:
            add(case, "grade", "grade", g.get("resolved"), {k: g.get(k) for k in GRADE_KEYS})
        j = reviews.get(case)
        if j is not None:
            add(case, "review", "review", j.get("written_at") or j.get("resolved_at"), {k: j.get(k) for k in REVIEW_KEYS})
            _backfilled_lesson(add, case, j, backfilled)
    return parts


def _backfilled_lesson(add, case: str, review: dict, backfilled: dict) -> None:
    """The backfilled lesson of a post-mortem that has none of its own."""
    row = backfilled.get(case)
    if row is not None and not review.get("lesson"):
        add(case, "lesson", "lesson", row.get("written_at"), {k: row.get(k) for k in ("lesson", "status", "process",
                                                                                     "source", "model", "written_at")})


def _index_open(part: Part) -> dict:
    d = part.data
    plan = d.get("plan") or {}
    proposal = d.get("proposal") or {}
    kind = "trade" if plan else "refused"
    src = plan or proposal
    return {"case": part.case, "event": "opened", "at": part.at, "kind": kind, "symbol": src.get("symbol"),
            "instrument": src.get("instrument"), "setup": plan.get("setup"), "origin": plan.get("origin"),
            "folder": folder(part.case)}


def _index_close(part: Part) -> dict:
    d = part.data
    return {"case": part.case, "event": "closed", "at": part.at, "reason": d.get("reason") or d.get("status"),
            "r": d.get("r"), "excess": d.get("excess") if part.part == "grade" else None}


def read_jsonl(path: Path) -> list[dict]:
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError:
        return []
    out = []
    for line in text.splitlines():
        if line.strip():
            try:
                out.append(json.loads(line))
            except ValueError:
                continue          # a torn last line (a crash mid-write) is skipped, never rewritten
    return out


def sync(directory: Path, parts: Sequence[Part], *, now: Optional[datetime] = None) -> dict:
    """Append every part not yet in its case's file, and the index lines owed.
    Returns counts. Nothing already written is changed."""
    root = directory / LIBRARY_DIR
    stamp = (now or datetime.now().astimezone()).isoformat()
    index_path = root / INDEX_FILE
    indexed = {(r.get("case"), r.get("event")) for r in read_jsonl(index_path)}
    by_case: dict[str, list[Part]] = {}
    for p in parts:
        by_case.setdefault(p.case, []).append(p)
    written = cases_new = 0
    index_lines: list[dict] = []
    for case, case_parts in by_case.items():
        path = root / folder(case) / EVENTS_FILE
        have = {(r.get("part"), r.get("key")) for r in read_jsonl(path)}
        if not have:
            cases_new += 1
        fresh = [p for p in case_parts if (p.part, p.key) not in have]
        if fresh:
            path.parent.mkdir(parents=True, exist_ok=True)
            with open(path, "a", encoding="utf-8") as handle:
                for p in fresh:
                    handle.write(json.dumps({"case": case, "part": p.part, "key": p.key, "at": p.at,
                                             "written_at": stamp, "data": p.data}, sort_keys=True, default=str) + "\n")
                    written += 1
        opener = next((p for p in case_parts if p.part == "pre_trade"), None)
        if opener is not None and (case, "opened") not in indexed:
            index_lines.append({**_index_open(opener), "written_at": stamp})
            indexed.add((case, "opened"))
        closer = next((p for p in case_parts if p.part == "exit"), None) or \
            next((p for p in case_parts if p.part == "grade" and case.startswith("idea-")), None)
        if closer is not None and (case, "closed") not in indexed:
            index_lines.append({**_index_close(closer), "written_at": stamp})
            indexed.add((case, "closed"))
    if index_lines:
        root.mkdir(parents=True, exist_ok=True)
        with open(index_path, "a", encoding="utf-8") as handle:
            for line in index_lines:
                handle.write(json.dumps(line, sort_keys=True, default=str) + "\n")
    return {"cases": len(by_case), "new_cases": cases_new, "parts_written": written, "index_lines": len(index_lines)}


def read_case(directory: Path, case: str) -> list[dict]:
    """A case's parts in the order written (the dashboard's reader)."""
    return read_jsonl(directory / LIBRARY_DIR / folder(case) / EVENTS_FILE)


def read_index(directory: Path) -> list[dict]:
    return read_jsonl(directory / LIBRARY_DIR / INDEX_FILE)
