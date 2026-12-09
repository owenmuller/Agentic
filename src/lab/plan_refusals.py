"""Engine-refused plan triggers by reason, week by week (human ruling
2026-12-08, third, item 3). On the Friday card, so the human can see whether
the planner's habits (untagged contrarian longs, pullbacks against the
instrument's own trend, names outside the universe, options over the premium
budget) fade or need a prompt fix.

Counted: every item the engine refused AT THE PLAN - the evening draft's
refused scenarios (the draft files, by the session they prepare) and the
``trigger_refused`` rows of the 09:21 / morning plan and the re-plans (by the
day written). Proposed = refused + armed at the plans + scenarios drafted; a
scenario the morning re-lists is proposed twice (two model passes proposed
it). Fire-time refusals are a different question (the one-bet cap, the
budget at the fire) and are counted on their own line.

A report for the human: nothing here reaches a prompt. Weeks are ISO weeks
(Monday to Sunday), the last ``WEEKS`` ending with the reported day's.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any, Iterable, Optional, Sequence
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")
WEEKS = 4

#: the ruling's four, always shown (zero included), then the rest; first match wins
NAMED = ("untagged contrarian", "own trend", "outside the universe", "premium budget")
REASONS = (
    ("untagged contrarian", ("allowed only tagged contrarian", "tagged contrarian but no reason")),
    ("own trend", ("own trend",)),
    ("outside the universe", ("outside the universe",)),
    ("premium budget", ("premium at arming", "premium budget")),
    ("held, traded or already armed", ("held or already traded", "already has an armed trigger",
                                       "second scenario on the same")),
    ("over a plan limit", ("-scenario limit", "over the plan's limit")),
    ("level or setup", ("failed breakout", "level", "playbook", "or_minutes", "setup")),
)


def classify(reason: str) -> str:
    text = (reason or "").lower()
    for label, needles in REASONS:
        if any(n in text for n in needles):
            return label
    return "other"


def _day(stamp: Any) -> Optional[date]:
    try:
        return datetime.fromisoformat(str(stamp)).astimezone(NY).date()
    except (TypeError, ValueError):
        return None


def _monday(day: date) -> date:
    return day - timedelta(days=day.weekday())


def weekly(events: Sequence[dict], drafts: Iterable[dict], today: date, weeks: int = WEEKS) -> dict[date, dict]:
    """Monday -> {"proposed": n, "refused": {category: n}, "fire": {detail: n}}."""
    first = _monday(today) - timedelta(weeks=weeks - 1)
    out = {first + timedelta(weeks=i): {"proposed": 0, "refused": {}, "fire": {}} for i in range(weeks)}

    def cell(day: Optional[date]) -> Optional[dict]:
        return None if day is None else out.get(_monday(day))

    for e in events:
        kind = e.get("event")
        if kind not in ("trigger_refused", "trigger_armed", "trigger_done"):
            continue
        c = cell(_day(e.get("at")))
        if c is None:
            continue
        if kind == "trigger_armed":
            c["proposed"] += 1
        elif kind == "trigger_refused":
            c["proposed"] += 1
            label = classify(e.get("reason", ""))
            c["refused"][label] = c["refused"].get(label, 0) + 1
        elif e.get("outcome") == "refused":
            detail = str(e.get("detail") or "")
            label = ("one bet per sector or theme" if detail.startswith("concentration")
                     else "kill switch or halt" if "kill switch" in detail
                     else "refused or unfilled at the entry" if "refused or unfilled" in detail
                     else classify(detail))
            c["fire"][label] = c["fire"].get(label, 0) + 1
    for d in drafts:
        try:
            session = date.fromisoformat(str(d.get("for_session")))
        except ValueError:
            continue
        c = cell(session)
        if c is None:
            continue
        refused = d.get("refused") or []
        c["proposed"] += len(d.get("scenarios") or []) + len(refused)
        for r in refused:
            label = classify(r.get("reason", ""))
            c["refused"][label] = c["refused"].get(label, 0) + 1
    return out


def _parts(refused: dict[str, int]) -> str:
    named = [f"{k} {refused.get(k, 0)}" for k in NAMED]
    rest = [f"{k} {v}" for k, v in sorted(refused.items(), key=lambda kv: (-kv[1], kv[0])) if k not in NAMED]
    return ", ".join(named + rest)


def lines(table: dict[date, dict]) -> list[str]:
    out = ["PLAN REFUSALS BY REASON (human ruling 2026-12-08, third) - items the engine refused at the plan "
           "(evening draft, 09:21 / morning plan, re-plans), by week"]
    for monday, c in sorted(table.items()):
        total = sum(c["refused"].values())
        share = f" ({total / c['proposed']:.0%})" if c["proposed"] else ""
        out.append(f"  week of {monday:%Y-%m-%d}: {total} refused of {c['proposed']} proposed{share}: "
                   f"{_parts(c['refused'])}")
        if c["fire"]:
            out.append(f"    at the fire: " + ", ".join(f"{k} {v}" for k, v in sorted(c["fire"].items())))
    return out


def card_line(table: dict[date, dict]) -> str:
    weeks = sorted(table)
    this, last = table[weeks[-1]], table[weeks[-2]] if len(weeks) > 1 else None
    total = sum(this["refused"].values())
    line = f"this week {total} refused of {this['proposed']} proposed: {_parts(this['refused'])}"
    if last is not None:
        line += f"; last week {sum(last['refused'].values())} of {last['proposed']}: {_parts(last['refused'])}"
    return line
