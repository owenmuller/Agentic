"""Lessons for journal entries written before the lesson field (human ruling
2026-12-10, night: backfill all of them into a separate lessons file). The
journal is never rewritten, so each lesson is one line here, keyed by account
and decision id; a reader takes the journal's own lesson first and this one
only where the journal's is empty.

How a lesson is backfilled (``backfill``):
  - a luck entry gets code's luck lesson, with no model call;
  - otherwise the post-mortem writer runs again on the rebuilt case (the same
    golden-replayed prompt and model), and its lesson is kept only when its
    verdict matches the one the journal recorded. A lesson written for a
    different verdict would contradict the post-mortem beside it, so it is
    recorded as ``verdict_differs`` with no lesson (the less-risk reading) and
    is not asked again;
  - a failed or unparsable answer writes nothing and is retried next run;
  - an entry whose case can no longer be rebuilt gets no lesson, recorded once
    as ``no_case`` (never guessed); the caller skips an account that has no
    cases at all this run, since that is a missing source, not a lost case.
"""
from __future__ import annotations

import json
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

from learning import writer
from learning.journal import Entry

LESSONS_FILE = "learning/lessons.jsonl"
STATUSES = ("written", "luck", "verdict_differs", "no_case")


@dataclass(frozen=True)
class Lesson:
    account: str
    decision_id: str
    lesson: str                    # empty for verdict_differs
    status: str                    # one of STATUSES
    process: str                   # the journal's recorded verdict
    model_process: str = ""        # the verdict the new pass reached (for verdict_differs)
    model: str = ""
    cost_usd: Optional[float] = None
    written_at: str = ""
    source: str = "backfill"


class LessonStore:
    def __init__(self, path: Path) -> None:
        self.path = path

    def rows(self) -> list[Lesson]:
        if not self.path.exists():
            return []
        out = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            if line.strip():
                try:
                    out.append(Lesson(**json.loads(line)))
                except (ValueError, TypeError):
                    continue          # a torn line is skipped, never rewritten
        return out

    def keys(self) -> set[tuple[str, str]]:
        return {(r.account, r.decision_id) for r in self.rows()}

    def append(self, rows: Iterable[Lesson]) -> int:
        seen = self.keys()
        fresh = [r for r in rows if (r.account, r.decision_id) not in seen and r.status in STATUSES]
        if fresh:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.path, "a", encoding="utf-8") as handle:
                for r in fresh:
                    handle.write(json.dumps(asdict(r), sort_keys=True) + "\n")
        return len(fresh)


def lesson_of(entry: Entry, store: dict[tuple[str, str], Lesson]) -> str:
    """The lesson a reader shows: the journal's own, else the backfilled one."""
    if entry.lesson:
        return entry.lesson
    row = store.get((entry.account, entry.decision_id))
    return row.lesson if row else ""


def missing(entries: Iterable[Entry], done: set[tuple[str, str]]) -> list[Entry]:
    """Journal entries with no lesson of their own and none backfilled yet."""
    return [e for e in entries if not e.lesson and (e.account, e.decision_id) not in done]


def backfill(entries: list[Entry], cases: dict[tuple[str, str], Any], call: Callable[[str, str, dict], Any], *,
             max_calls: int, max_spend_usd: float, stamp: str, reserve_usd: float = 0.01) -> tuple[list[Lesson], dict]:
    """Lessons for ``entries`` (already filtered by ``missing``), newest first.
    Returns the rows to append and a tally."""
    out: list[Lesson] = []
    stats = {"luck": 0, "asked": 0, "written": 0, "verdict_differs": 0, "failed": 0, "no_case": 0,
             "spend_usd": 0.0, "stopped": ""}
    for entry in sorted(entries, key=lambda e: (e.resolved_at, e.decision_id), reverse=True):
        if entry.process.endswith("_luck"):
            out.append(Lesson(entry.account, entry.decision_id, writer.LUCK_LESSON, "luck", entry.process,
                              written_at=stamp, source="backfill (code)"))
            stats["luck"] += 1
            continue
        case = cases.get((entry.account, entry.decision_id))
        if case is None or writer.side(case) is None:
            out.append(Lesson(entry.account, entry.decision_id, "", "no_case", entry.process, written_at=stamp))
            stats["no_case"] += 1
            continue
        if stats["asked"] >= max_calls:
            stats["stopped"] = f"call cap {max_calls}"
            continue
        if stats["spend_usd"] + reserve_usd > max_spend_usd:
            stats["stopped"] = f"spend cap ${max_spend_usd:.2f}"
            continue
        stats["asked"] += 1
        try:
            result = call(writer.SYSTEM, writer.user_prompt(case), writer.tool())
        except Exception:  # noqa: BLE001 - one failed call must not stop the run
            stats["failed"] += 1
            continue
        cost = getattr(result, "est_cost_usd", None)
        stats["spend_usd"] += float(cost) if cost is not None else reserve_usd
        fresh = writer.parse(case, getattr(result, "structured", None), model=getattr(result, "model", ""),
                             cost_usd=float(cost) if cost is not None else None)
        if fresh is None:
            stats["failed"] += 1
            continue
        if fresh.process != entry.process:
            out.append(Lesson(entry.account, entry.decision_id, "", "verdict_differs", entry.process,
                              model_process=fresh.process, model=fresh.model, cost_usd=fresh.cost_usd,
                              written_at=stamp))
            stats["verdict_differs"] += 1
            continue
        out.append(Lesson(entry.account, entry.decision_id, fresh.lesson, "written", entry.process,
                          model=fresh.model, cost_usd=fresh.cost_usd, written_at=stamp))
        stats["written"] += 1
    return out, stats


def with_lessons(entries: list[Entry], store_path: Path) -> list[Entry]:
    """``entries`` with each empty lesson filled from the lessons file, for
    readers (the journal itself is unchanged)."""
    store = {(r.account, r.decision_id): r for r in LessonStore(store_path).rows()}
    return [e if e.lesson else replace(e, lesson=lesson_of(e, store)) for e in entries]
