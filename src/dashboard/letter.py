"""The Friday letter (human request 2026-12-09, later): at most five plain
sentences on the week, built by fixed templates from the week's facts (no
model writes it): what happened, what we learned, what changed, what's next.

The feed computes it on every run (Today shows the week so far) and
sends it to #reports once a week after Friday's close. It is for the human
only: nothing outside ``src/dashboard/`` imports this module, and it imports
no prompt builder, brief, engine or sizing code, so the letter can never be
an input to a decision (Constraint #6; fenced in ``tests/test_dashboard.py``).
"""
from __future__ import annotations

import re
from datetime import date, datetime, time, timedelta
from typing import Optional
from zoneinfo import ZoneInfo

from dashboard import digest as dg

NY = ZoneInfo("America/New_York")
MAX_SENTENCES = 5
#: Friday 17:00 ET: the letter is final and is sent once from then until Monday
SEND_AFTER = time(17, 0)
_RULING = re.compile(r"^Rulings?\s+\d{4}-\d{2}-\d{2}[^:]*:\s*(.+)$")


def monday(day: date) -> date:
    return day - timedelta(days=day.weekday())


def final(now: datetime) -> bool:
    """From Friday 17:00 ET through the weekend the week is over."""
    local = now.astimezone(NY)
    return local.weekday() >= 5 or (local.weekday() == 4 and local.time() >= SEND_AFTER)


def ruling_topics(subjects: list[str]) -> list[str]:
    """The ruling commits' topics, newest first: the subject after its
    "Ruling DATE (...):" head, to its first semicolon, without parentheses,
    cut at a word near 80 characters. ``subjects`` are oldest first."""
    out = []
    for subject in reversed(subjects):
        m = _RULING.match(subject.strip())
        if not m:
            continue
        topic = re.sub(r"\s*\([^)]*\)?", "", m.group(1).split(";")[0]).strip().rstrip(".,:")
        if len(topic) > 80:
            topic = topic[:80].rsplit(" ", 1)[0].rstrip(",:") + "..."
        out.append(topic)
    return out


def _pct(v: Optional[float]) -> str:
    if v is None:
        return "n/a"
    return "0.0%" if abs(v) < 0.0005 else f"{v:+.1%}"


def _risked(r: float) -> str:
    """The average result per unit of risk as a share of what was risked: the
    letter is percentages only (ruling 2026-12-09), so never "per $1"."""
    if round(abs(r) * 100) == 0:
        return "about even on what each risked"
    return f"{'a gain' if r > 0 else 'a loss'} of {abs(r):.0%} of what each risked"


def _week_return(series: dict[date, float], start: date, end: date) -> Optional[float]:
    from lab import goals

    if not series:
        return None
    ret, _, _ = goals.window_return(series, start, end)
    return ret


def build(*, series: dict[str, dict[date, float]], rows: list[dict], learning: dict, rulings: list[str],
          experiments: list[dict], now: datetime) -> dict:
    """``series``: the feed's daily series parsed to dates; ``rows``: the
    Trades tab's rows (``views.trades``); ``rulings``: this week's commit
    subjects; ``experiments``: the Experiments tab's active cards."""
    today = now.astimezone(NY).date()
    start = monday(today)
    end = start + timedelta(days=4)
    sentences: list[str] = []
    # 1. what happened: the week's returns against the S&P 500
    spy = series.get("spy") or {}
    parts = [f"the AI trader (paper) {_pct(_week_return(series.get('ai') or {}, start, end))}"]
    for key, label in (("live_index", "the live account"), ("momentum", "the momentum rules")):
        r = _week_return(series.get(key) or {}, start, end)
        if r is not None:
            parts.append(f"{label} {_pct(r)}")
    sentences.append(f"This week {', '.join(parts[:-1]) + ' and ' + parts[-1] if len(parts) > 1 else parts[0]}, "
                     f"against the S&P 500's {_pct(_week_return(spy, start, end))}.")
    # ... and its trades
    closed = [r for r in rows if r.get("closed") is not None and start <= _local(r["closed"]) <= end]
    if closed:
        won = sum(1 for r in closed if (r.get("pnl") or 0) > 0)
        rs = [r["r"] for r in closed if r.get("r") is not None]
        copied = sum(1 for r in closed if (r.get("live") or {}).get("closed") is not None)
        text = (f"It closed {len(closed)} trade{'s' if len(closed) != 1 else ''} ({won} won)"
                + (f", averaging {_risked(sum(rs) / len(rs))}" if rs else ""))
        sentences.append(text + f"; the live account copied {copied} of them.")
    else:
        sentences.append("It closed no trades.")
    # 2. what we learned
    lesson = dg.lesson(learning or {}, today)
    sentences.append(f"What we learned: {lesson.rstrip('.')}." if lesson
                     else "Nothing new passed the learning loop's evidence bar.")
    # 3. what changed
    topics = ruling_topics(rulings)
    if len(topics) == 1:
        sentences.append(f"What changed: 1 ruling: {topics[0]}.")
    elif topics:
        sentences.append(f"What changed: {len(topics)} rulings, the newest: {'; '.join(topics[:2])}.")
    else:
        sentences.append("No rule changed.")
    # 4. what's next
    from dashboard import experiments as ex

    nxt = ex.nearest(experiments, today)
    if nxt is not None:
        ask = str(nxt.get('question') or nxt['title']).rstrip('?.')
        sentences.append(f"Next decision: {ask} ({nxt['count']}).")
    sentences = [dg.plain(s) for s in sentences[:MAX_SENTENCES]]
    return {"week": start.isoformat(), "final": final(now), "sentences": sentences,
            "title": f"Week of {start:%b} {start.day}"}


def _local(value) -> date:
    if isinstance(value, datetime):
        return value.astimezone(NY).date()
    return date.fromisoformat(str(value)[:10])
