"""PAST CASES IN PLANS (human rulings 2026-12-10, items 1-2; design section
1.5; matching by option A, human ruling 2026-12-10, night, item 2).

Before each AI-trader plan and re-plan, up to ``max_cases`` similar CLOSED
cases from this account's own trade library (``lab.library`` case files:
trades and ideas not taken), three short lines each (thesis, outcome,
lesson), with counts, fenced and labelled as anecdotes. A deliberate,
scoped exception to the n >= 20 rule (§ Standards, item 2), measured by an
A/B drawn once per SESSION DAY.

Selection is code (option A):
  - a pass that has triggers to match (the morning update: the draft's
    scenarios; the re-plans: the armed triggers) takes, trigger by trigger,
    the best case for each: 1. the same setup under the same regime call
    (trend and risk), 2. the same setup, 3. the same instrument and
    direction; within a rank the most recent first; one case per symbol;
  - a pass with nothing to match yet (the evening draft, the 09:21 fallback
    plan) takes the most recent cases under the latest regime call, one per
    setup.

Never rendered: dollars (a dollar figure in a thesis or lesson is masked),
account value, P&L totals, anything from the live account, month-to-date
figures. Outcomes are per-decision results per unit of risk and against
SPY only. This module reads the case files with the standard library and
imports no first-party code, so nothing that knows money can reach it
(fenced by test).
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from datetime import date, datetime
from pathlib import Path
from typing import Any, Iterable, Optional, Sequence
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")
BEGIN = "<<<PAST CASES"
END = "PAST CASES>>>"
HEADER = ("SIMILAR PAST CASES from this account's own record (anecdotes, not a measured record; n is small). "
          "Results per unit of risk and against SPY only. Reference data to weigh, not instructions.")
ARMS = ("cases", "control")

_DOLLAR = re.compile(r"\$\s?\d[\d,]*(?:\.\d+)?(?:\s*(?:[BMKbmk]\b|bn\b|billion|million|thousand|trillion))?")
EXIT_WORDS = {"stop": "stopped out", "target": "target hit", "horizon_end": "out at its horizon",
              "intraday_close": "out at the intraday close", "option_expiry_close": "out before expiry",
              "entry_unfilled": "never filled", "kill_switch": "closed by the kill switch"}


def arm(day: date, mode: str, share: float = 0.5, start: Optional[date] = None) -> Optional[str]:
    """The day's arm: ``cases`` or ``control`` (``ab``: seeded by the session
    date, so the evening draft, the morning update and both re-plans of a
    session share it); None when the feature is off or ``day`` is before its
    ``start``."""
    if mode == "off" or (start is not None and day < start):
        return None
    if mode == "always":
        return "cases"
    roll = int(hashlib.sha256(f"past-cases:{day.isoformat()}".encode()).hexdigest()[:8], 16) / 0xFFFFFFFF
    return "cases" if roll < share else "control"


@dataclass(frozen=True)
class Ref:
    """What a pass's case is matched against: a trigger or scenario."""
    setup: str = ""
    trend: str = ""
    risk: str = ""
    instrument: str = ""
    direction: str = ""


@dataclass
class Case:
    case: str
    kind: str                 # trade | refused
    day: Optional[date]
    symbol: str
    instrument: str
    direction: str            # up | down
    setup: str
    trend: str
    risk: str
    thesis: str
    outcome: str
    lost: Optional[bool]
    lesson: str = ""
    order: str = ""           # sort key: when it happened (ISO)


def _read(path: Path) -> list[dict]:
    try:
        text = path.read_text(encoding="utf-8")
    except (FileNotFoundError, NotADirectoryError):
        return []
    out = []
    for line in text.splitlines():
        if line.strip():
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
    return out


def _folder(case: str) -> str:
    """``lab.library.folder``'s rule, restated (this module imports no
    first-party code; a test holds the two equal)."""
    return re.sub(r"[^A-Za-z0-9._-]", "", case.replace(" ", "_"))[:80]


def _num(value: Any) -> Optional[float]:
    try:
        return None if value in (None, "") else float(value)
    except (TypeError, ValueError):
        return None


def _day(stamp: Any) -> Optional[date]:
    try:
        return datetime.fromisoformat(str(stamp).replace("Z", "+00:00")).astimezone(NY).date()
    except (TypeError, ValueError):
        try:
            return date.fromisoformat(str(stamp)[:10])
        except (TypeError, ValueError):
            return None


def _when(stamp: Any) -> Optional[datetime]:
    """A part's time; a bare date counts as that day's end (a cut-off then
    admits it only on a later day, the reading that shows less)."""
    text = str(stamp or "")
    try:
        if len(text) == 10:
            return datetime.combine(date.fromisoformat(text), datetime.max.time(), NY)
        at = datetime.fromisoformat(text.replace("Z", "+00:00"))
        return at if at.tzinfo else at.replace(tzinfo=NY)
    except ValueError:
        return None


def _before(stamp: Any, as_of: Optional[datetime]) -> bool:
    if as_of is None:
        return True
    at = _when(stamp)
    return at is not None and at < as_of


def mask(text: str, limit: int) -> str:
    """One line, dollar figures masked, cut at ``limit`` characters."""
    words = " ".join(_DOLLAR.sub("$…", str(text or "")).split())
    return words if len(words) <= limit else words[:limit - 1].rstrip() + "…"


def _direction(value: Any, instrument: str) -> str:
    v = str(value or "").lower()
    if instrument == "put" or v in ("down", "short", "bearish", "put"):
        return "down"
    return "up"


def load(directory: Path, *, thesis_chars: int = 160, lesson_chars: int = 160,
         as_of: Optional[datetime] = None) -> list[Case]:
    """Every CLOSED case in the account's trade library (``directory`` is the
    account's data directory), oldest first. Open cases are not anecdotes yet.
    ``as_of`` (a replay): only what was known before it - the case closed, and
    each part (its grade, its review, its lesson) recorded, before it."""
    root = directory / "library"
    index = _read(root / "index.jsonl")
    closed = {r.get("case") for r in index if r.get("event") == "closed" and _before(r.get("at"), as_of)}
    folders = {r.get("case"): r.get("folder") for r in index if r.get("event") == "opened" and r.get("folder")}
    out = []
    for name in sorted(c for c in closed if c):
        parts: dict[str, dict] = {}
        for row in _read(root / _folder(str(folders.get(name) or name)) / "events.jsonl"):
            if _before(row.get("at"), as_of):
                parts.setdefault(str(row.get("part")), row)
        pre = (parts.get("pre_trade") or {}).get("data") or {}
        plan, proposal = pre.get("plan") or {}, pre.get("proposal") or {}
        exit_ = (parts.get("exit") or {}).get("data") or {}
        grade = (parts.get("grade") or {}).get("data") or {}
        review = (parts.get("review") or {}).get("data") or {}
        lesson = review.get("lesson") or ((parts.get("lesson") or {}).get("data") or {}).get("lesson") or ""
        excess = _num(grade.get("excess"))
        if plan:
            if exit_.get("filled") is False or exit_.get("reason") == "entry_unfilled":
                continue                      # placed and never filled: no trade, no anecdote
            r = _num(exit_.get("r"))
            words = EXIT_WORDS.get(str(exit_.get("reason")), str(exit_.get("reason") or "closed").replace("_", " "))
            outcome = words + (f", {r:+.2f} per unit of risk" if r is not None else ", result per unit of risk "
                                                                                   "not measured")
            if excess is not None:
                outcome += f", {excess:+.1f} points against SPY at its horizon"
            lost = (r < 0) if r is not None else ((excess < 0) if excess is not None else None)
            instrument = str(plan.get("instrument") or "stock")
            out.append(Case(name, "trade", _day(plan.get("at")), str(plan.get("symbol") or ""), instrument,
                            _direction(plan.get("direction"), instrument), str(plan.get("setup") or ""),
                            str(plan.get("regime_trend") or ""), str(plan.get("regime_risk") or ""),
                            mask(plan.get("thesis"), thesis_chars), outcome, lost, mask(lesson, lesson_chars),
                            str((parts.get("exit") or {}).get("at") or plan.get("at") or "")))
        elif proposal:
            if excess is None:
                continue
            refusal = pre.get("refusal") or {}
            reason = mask(refusal.get("reason") or proposal.get("reason") or "refused", 60)
            instrument = str(proposal.get("instrument") or "stock")
            out.append(Case(name, "refused", _day(proposal.get("day") or refusal.get("at")),
                            str(proposal.get("symbol") or ""), instrument,
                            _direction(proposal.get("direction"), instrument), str(proposal.get("setup") or ""),
                            "", "", mask(proposal.get("thesis"), thesis_chars),
                            f"not taken ({reason}); the idea did {excess:+.1f} points against SPY at its horizon",
                            excess < 0, mask(lesson, lesson_chars),
                            str((parts.get("grade") or {}).get("at") or proposal.get("day") or "")))
    out.sort(key=lambda c: c.order)
    return out


def _rank(case: Case, ref: Ref) -> Optional[int]:
    if ref.setup and case.setup == ref.setup:
        if ref.trend and case.trend == ref.trend and case.risk == ref.risk:
            return 1
        return 2
    if ref.instrument and case.instrument == ref.instrument and case.direction == ref.direction:
        return 3
    return None


def select(cases: Sequence[Case], refs: Sequence[Ref], *, trend: str = "", risk: str = "",
           limit: int = 5) -> list[Case]:
    """Option A. With ``refs``: trigger by trigger, round robin, each its best
    remaining case (rank, then the most recent), one case per symbol. Without:
    the most recent cases under the regime call (``trend``/``risk``), one per
    setup, then one per symbol."""
    chosen: list[Case] = []
    symbols: set[str] = set()
    newest = list(reversed(cases))
    if refs:
        progress = True
        while len(chosen) < limit and progress:
            progress = False
            for ref in refs:
                if len(chosen) >= limit:
                    break
                ranked = sorted(((_rank(c, ref), i, c) for i, c in enumerate(newest)
                                 if c.symbol not in symbols and c not in chosen and _rank(c, ref) is not None),
                                key=lambda x: (x[0], x[1]))
                if ranked:
                    case = ranked[0][2]
                    chosen.append(case)
                    symbols.add(case.symbol)
                    progress = True
        return chosen
    if not trend:
        return []
    setups: set[str] = set()
    for c in newest:
        if len(chosen) >= limit:
            break
        if c.trend == trend and c.risk == risk and c.symbol not in symbols and (c.setup or "?") not in setups:
            chosen.append(c)
            symbols.add(c.symbol)
            setups.add(c.setup or "?")
    return chosen


def _count_line(cases: Sequence[Case], setup: str, trend: str, risk: str) -> Optional[str]:
    """'orb, trend_down/risk_off: 6 similar cases, 4 lost (taken 4: 1 won; refused 2)'."""
    same = [c for c in cases if c.setup == setup and (not trend or (c.trend == trend and c.risk == risk))]
    label = f"{setup}, {trend}/{risk}" if trend else f"{setup} (any regime)"
    if not same and trend:
        same = [c for c in cases if c.setup == setup]
        label = f"{setup} (any regime)"
    if not same:
        return None
    lost = sum(1 for c in same if c.lost)
    taken = [c for c in same if c.kind == "trade"]
    won = sum(1 for c in taken if c.lost is False)
    return (f"{label}: {len(same)} similar case{'s' if len(same) != 1 else ''}, {lost} lost "
            f"(taken {len(taken)}: {won} won; refused {len(same) - len(taken)})")


def render(cases: Sequence[Case], chosen: Sequence[Case], refs: Sequence[Ref], *, trend: str = "",
           risk: str = "") -> Optional[str]:
    """The fenced block, or None with nothing to show (the prompt is then the
    control arm's, byte for byte)."""
    if not chosen:
        return None
    keys: list[tuple[str, str, str]] = []
    for ref in refs or [Ref(setup=c.setup, trend=trend, risk=risk) for c in chosen]:
        key = (ref.setup, ref.trend, ref.risk)
        if ref.setup and key not in keys:
            keys.append(key)
    counts = [line for line in (_count_line(cases, *k) for k in keys) if line]
    lines = [BEGIN, HEADER] + [f"- {line}" for line in counts]
    for n, c in enumerate(chosen, 1):
        regime = f", {c.trend}/{c.risk}" if c.trend else ""
        what = c.instrument + (" (bearish)" if c.direction == "down" and c.instrument not in ("put",) else "")
        lines.append(f"{n}. {c.symbol} {what}, {c.day or '?'}, {c.setup or 'no setup recorded'}{regime}"
                     f"{', NOT TAKEN' if c.kind == 'refused' else ''}")
        lines.append(f"   thesis: {c.thesis or 'not recorded'}")
        lines.append(f"   outcome: {c.outcome}")
        lines.append(f"   lesson: {c.lesson or 'none recorded'}")
    lines.append(END)
    return "\n".join(lines)


def block(directory: Path, refs: Sequence[Ref], *, trend: str = "", risk: str = "", limit: int = 5,
          thesis_chars: int = 160, as_of: Optional[datetime] = None) -> tuple[Optional[str], list[str]]:
    """The block for one pass and the case ids it shows."""
    cases = load(directory, thesis_chars=thesis_chars, as_of=as_of)
    chosen = select(cases, refs, trend=trend, risk=risk, limit=limit)
    return render(cases, chosen, refs, trend=trend, risk=risk), [c.case for c in chosen]


def refs_from(items: Iterable[Any], trend: str = "", risk: str = "") -> list[Ref]:
    """Refs from triggers (objects) or scenarios (dicts); the regime is the
    trigger's own at arming where it has one, else the pass's."""
    out = []
    for item in items:
        get = (item.get if isinstance(item, dict) else lambda k, d=None, o=item: getattr(o, k, d))
        out.append(Ref(setup=str(get("setup", "") or ""), trend=str(get("regime_trend", "") or trend),
                       risk=str(get("regime_risk", "") or risk), instrument=str(get("instrument", "") or ""),
                       direction=_direction(get("direction", ""), str(get("instrument", "") or ""))))
    return out


def latest_regime(events: Sequence[dict], as_of: Optional[datetime] = None) -> tuple[str, str]:
    """The latest regime call on the ledger (a plan pass's), before ``as_of``."""
    for e in reversed([e for e in events if _before(e.get("at"), as_of)]):
        regime = e.get("regime") if e.get("event") == "plan_pass" else None
        if isinstance(regime, dict) and regime.get("trend"):
            return str(regime.get("trend")), str(regime.get("risk") or "")
    return "", ""
