"""The simple trend shadows' files and daily step (human request 2026-12-21,
item 9). Run by the momentum prep unit, beside the Quiver shadows; the rules
are ``orchestrator.simple_books`` (pre-registered, frozen).

``data/simple/``:
  books.json  {name: {"started": day, "checked": day,
                      "schedule": [[day, {symbol: weight}], ...]}}
              a decision is made on the MORNING of its day from closes through
              the prior session and takes effect at that day's close
              (``momentum_report.book_path``, 10 bp a side). ``checked`` is the
              last day the rule was evaluated: the daily book adds a schedule
              row only when its weights change.
  paths.json  {name: {"started": day, "path": {day: value}}}: each book's
              value by session from 1.0 at its start, rewritten every run from
              the schedule and adjusted closes. The dashboard's feed reads it.

Software only: no order, no gate, no prompt.
"""
from __future__ import annotations

import json
import os
from datetime import date, timedelta
from pathlib import Path
from typing import Callable

from orchestrator import simple_books as sb
from orchestrator.momentum_report import book_path

#: calendar days of closes fetched: 200 sessions with room for holidays
HISTORY_DAYS = 330


def _write(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(payload) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def load(path: Path, default):
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return default


def due(books: dict, day: str, sessions: list[str]) -> list[str]:
    """The books that decide on ``day`` (a session): a book with no schedule
    starts on ``day`` (the next session, standing rule 2026-10-14); a monthly
    book at the first session of each month; the daily book every session. A
    day already decided is never redone."""
    earlier = [s for s in sessions if s < day]
    prior = earlier[-1] if earlier else None
    out = []
    for name in sb.BOOKS:
        book = books.get(name) or {}
        if (book.get("checked") or "") >= day:
            continue
        if not book.get("schedule"):
            out.append(name)
        elif name not in sb.MONTHLY or prior is None or prior[:7] != day[:7]:
            out.append(name)
    return out


def paths(books: dict, prices: dict[str, dict[str, float]]) -> dict:
    days = sorted(prices.get("SPY", {}))
    out = {}
    for name in sb.BOOKS:
        schedule = [(d, w) for d, w in (books.get(name) or {}).get("schedule") or []]
        if not schedule:
            continue
        started = schedule[0][0]
        path = book_path(schedule, prices, [d for d in days if d >= started])
        out[name] = {"started": started, "path": {d: round(v, 6) for d, v in sorted(path.items())}}
    return out


def step(directory: Path, bars: Callable[[list[str], str, str], dict[str, dict[str, float]]], today: str,
         sessions: list[str], log: Callable[[str], None], *, decide: bool = True) -> list[str]:
    """One run: decide every book due today (``decide``: the morning run,
    before the open), then rewrite every book's value path. Returns the books
    decided. Missing closes raise AFTER the paths are written: no decision is
    made on a guess, and the prep sends a yellow card."""
    books_path, paths_path = directory / "books.json", directory / "paths.json"
    start = (date.fromisoformat(today) - timedelta(days=HISTORY_DAYS)).isoformat()
    prices = bars(list(sb.SYMBOLS), start, today)
    books = load(books_path, {})
    decided, problem = [], ""
    if decide and today in sessions:
        short = sb.missing(prices, today)
        if short:
            problem = (f"closes missing or too few before {today} for {', '.join(short)}: no book was decided "
                       f"today (retried at the next morning run)")
        else:
            for name in due(books, today, sessions):
                weights = sb.RULES[name](prices, today)
                book = books.setdefault(name, {"started": today, "schedule": []})
                last = book["schedule"][-1][1] if book["schedule"] else None
                if weights != last:
                    book["schedule"].append([today, weights])
                    decided.append(name)
                    log(f"simple shadows: {name} decided for {today}: {weights}")
                book["checked"] = today
            _write(books_path, books)
    _write(paths_path, paths(books, prices))
    if problem:
        raise RuntimeError(problem)
    return decided
