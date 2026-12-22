"""The single-stock bar's turned-away ideas, graded on paper (human ruling
2026-12-21, night, item 1): "Log every single-stock idea it rejects and grade
it on paper with its planned entry, stop and exit, split by conviction (under
60, 60-69, 70+). Report only."

The log already exists: every refusal the bar makes is a ``trigger_refused``
row in the AI trader's ledger (the item as proposed, the reason) or a refused
scenario in the evening draft's file. This module reads them and replays each
idea as if the bar had let it through:

  planned entry   the idea's own setup rule, evaluated on the day's one-minute
                  SIP bars by the engine's own function (``planner.evaluate``)
                  from the minute it was turned away to its own expiry. No
                  fire: never entered. A fire the engine's anti-chase rule
                  would have passed by: not entered either.
  stop and exit   the idea's own stop and target, as percentage distances
                  from the fire price, then out at its horizon's end: the
                  review shadows' simulator, on the underlying (an option is
                  graded on its underlying, as the planner replay does), stop
                  before target in a bar, no stop slippage.
  result          per $1 risked: the move in the idea's direction over its
                  stop distance.

Readings of mine, flagged for the human:
  - one idea per name, direction and session day (the first time the bar
    turned it away that day); an idea armed later the same day, because it
    came back with a catalyst and enough confidence, was not lost and is
    counted apart, not graded;
  - graded as if the bar were the ONLY rule in its way: the rules checked
    after the bar (the outside-universe limit, an armed twin) and at the fire
    (a free slot, one bet a sector or theme, an option's premium budget) are
    not applied, so the paper result is an upper bound on what was missed;
  - an evening-draft scenario is graded only when the session's opening gap
    (the open against the prior close, ``gap_band``) put it on its own branch;
  - an idea with no confidence it can read sits in the lowest band.

REPORT ONLY, for the human. Nothing here feeds a prompt, a sizing input or a
rule (Constraint #6; CLAUDE.md § Standards, item 1): only the Friday board's
runner imports this module (``tests/test_lab_bar_shadow.py``).
"""
from __future__ import annotations

import random
import re
import statistics
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from typing import Any, Callable, Iterable, Mapping, Optional, Sequence
from zoneinfo import ZoneInfo

from lab import planner
from lab.arms import BAR_REFUSAL

NY = ZoneInfo("America/New_York")
SOURCE = "AI trader bar shadow"
#: printed beside the paper grades wherever they appear (human ruling 2026-12-22)
CAVEAT = "best case, not comparable to real trades"
#: conviction bands (the ruling's three): label, from (inclusive), to (exclusive)
BANDS = (("under 60", None, 60), ("60 to 69", 60, 70), ("70 and over", 70, None))
#: a row that will not change: kept by the caller, never fetched again
FINAL = ("entered", "not_triggered", "passed_by", "branch_not_live", "unreadable", "armed_later")
DRAWS = 4000
SEED = 20261221
_HHMM = re.compile(r"^\d{2}:\d{2}$")
#: the consolidated tape's last 15 minutes are not served on the free feed
SIP_DELAY = timedelta(minutes=16)


@dataclass
class Idea:
    key: str                              # "<day>|<symbol>|<direction>"
    day: date
    at: Optional[datetime]                # when it was turned away; None: the evening draft (the session's open)
    source: str                           # the plan's label, or "evening"
    item: dict
    reason: str
    branch: Optional[str] = None          # an evening scenario's own branch
    status: str = "ungraded"
    confidence: Optional[int] = None
    why: str = ""                         # "no catalyst" / "confidence"
    exit_reason: Optional[str] = None
    entered_at: Optional[str] = None
    r: Optional[float] = None
    note: str = ""
    tried: str = ""                       # the ET day the grading last ran (a row not yet final)

    def row(self) -> dict:
        item = self.item
        return {"key": self.key, "day": self.day.isoformat(), "at": self.at.isoformat() if self.at else None,
                "source": self.source, "symbol": str(item.get("symbol", "")).upper(),
                "instrument": item.get("instrument"), "direction": item.get("direction"),
                "setup": item.get("setup"), "horizon": item.get("horizon"), "confidence": self.confidence,
                "why": self.why, "branch": self.branch, "status": self.status, "exit_reason": self.exit_reason,
                "entered_at": self.entered_at, "r": self.r, "note": self.note, "tried": self.tried}


def _day(stamp: Any) -> Optional[date]:
    try:
        return datetime.fromisoformat(str(stamp).replace("Z", "+00:00")).astimezone(NY).date()
    except (TypeError, ValueError):
        return None


def _at(stamp: Any) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None


def _confidence(item: Mapping) -> Optional[int]:
    try:
        return int(item.get("confidence"))
    except (TypeError, ValueError):
        return None


def band(confidence: Optional[int]) -> str:
    for label, low, high in BANDS:
        if (low is None or (confidence is not None and confidence >= low)) and \
                (high is None or confidence is None or confidence < high):
            return label
    return BANDS[0][0]


def _idea(day: date, at: Optional[datetime], source: str, item: Mapping, reason: str,
          branch: Optional[str] = None) -> Optional[Idea]:
    symbol = str(item.get("symbol", "")).upper().strip()
    direction = str(item.get("direction") or "")
    if not symbol or not direction:
        return None
    return Idea(f"{day.isoformat()}|{symbol}|{direction}", day, at, source, dict(item), reason, branch,
                confidence=_confidence(item),
                why="no catalyst" if "no catalyst" in reason else "confidence")


def collect(events: Iterable[Mapping], drafts: Iterable[Mapping] = ()) -> dict[str, list[Idea]]:
    """Every idea the bar turned away, by key, each key's refusals in time
    order (the evening draft's first). A key armed later the same day carries
    one idea marked ``armed_later``."""
    out: dict[str, list[Idea]] = {}
    armed: dict[str, datetime] = {}
    rows = list(events)
    for e in rows:
        if e.get("event") != "trigger_armed":
            continue
        t = e.get("trigger") if isinstance(e.get("trigger"), dict) else {}
        day, when = _day(e.get("at")), _at(e.get("at"))
        if day is None or when is None:
            continue
        key = f"{day.isoformat()}|{str(t.get('symbol', '')).upper()}|{t.get('direction')}"
        armed[key] = max(armed.get(key, when), when)
    for draft in drafts:
        try:
            day = date.fromisoformat(str(draft.get("for_session"))[:10])
        except ValueError:
            continue
        for refused in draft.get("refused") or []:
            if not isinstance(refused, dict) or not str(refused.get("reason") or "").startswith(BAR_REFUSAL):
                continue
            item = refused.get("item") if isinstance(refused.get("item"), dict) else {}
            idea = _idea(day, None, "evening", item, str(refused.get("reason")), str(item.get("branch") or "") or None)
            if idea is not None:
                out.setdefault(idea.key, []).append(idea)
    for e in rows:
        if e.get("event") != "trigger_refused" or not str(e.get("reason") or "").startswith(BAR_REFUSAL):
            continue
        day, when = _day(e.get("at")), _at(e.get("at"))
        item = e.get("item") if isinstance(e.get("item"), dict) else {}
        if day is None or when is None:
            continue
        idea = _idea(day, when, str(e.get("plan") or ""), item, str(e.get("reason")))
        if idea is not None:
            out.setdefault(idea.key, []).append(idea)
    for key, ideas in out.items():
        last = max((i.at for i in ideas if i.at is not None), default=None)
        if key in armed and (last is None or armed[key] >= last):
            first = ideas[0]
            first.status, first.note = "armed_later", "armed later the same day: not lost"
            out[key] = [first]
    return out


def as_trigger(idea: Idea, ai: Any) -> Optional[planner.Trigger]:
    """The idea as the trigger it would have armed. The bar is checked after
    the symbol, setup, level, trend, regime, stop, target and confidence-floor
    rules, so the item has passed those; what is left to read is the expiry,
    a catalyst position's time and an opening range of its own."""
    item = idea.item
    try:
        setup, direction = str(item["setup"]), str(item["direction"])
        instrument, horizon = str(item["instrument"]), str(item["horizon"])
        stop, target = Decimal(str(item["stop_pct"])), Decimal(str(item["target_pct"]))
    except (KeyError, ArithmeticError, ValueError, TypeError):
        return None
    if setup not in planner.PLAYBOOK or instrument not in planner.INSTRUMENTS or horizon not in planner.HORIZONS \
            or stop <= 0 or target <= 0:
        return None
    expires = str(item.get("expires") or "")
    if not _HHMM.match(expires):
        return None
    cutoff = ai.no_intraday_entries_after if horizon == "intraday" else ai.no_entries_after
    expires = min(expires, cutoff)
    level = item.get("level") or None
    if planner.OWN_LEVELS.get(setup) is not None:
        level = None                    # a setup that computes its own level (``planner.validate``)
    entry_time = str(item.get("entry_time") or "") or None
    if setup == "catalyst_positioning" and (entry_time is None or not _HHMM.match(entry_time)):
        return None
    try:
        or_minutes = int(item["or_minutes"]) if item.get("or_minutes") not in (None, "") else None
    except (TypeError, ValueError):
        or_minutes = None
    if setup != "orb" or or_minutes not in planner.OR_MINUTES:
        or_minutes = None
    return planner.Trigger(
        tid=idea.key, symbol=str(item.get("symbol", "")).upper().strip(), instrument=instrument,
        direction=direction, setup=setup, level=level, stop_pct=stop, target_pct=target, horizon=horizon,
        expires=expires, confidence=idea.confidence or 0, theme=str(item.get("theme") or "other"),
        reasoning="", invalidation="", catalyst=str(item.get("catalyst") or ""), entry_time=entry_time,
        or_minutes=or_minutes)


def _levels(instrument: str, anchor: float, stop: float, target: float) -> tuple[float, float]:
    if instrument == "put":
        return anchor * (1 + stop), anchor * (1 - target)
    return anchor * (1 - stop), anchor * (1 + target)


def _branch(session: Any, gap_band: Decimal) -> Optional[str]:
    """The branch the session's OPEN put the instrument on (the morning update
    read the pre-market gap; on paper the open stands in for it)."""
    if not session.bars or not session.prior_close:
        return None
    gap = planner._d(session.bars[0]["o"]) / session.prior_close - 1
    return "gap_up" if gap >= gap_band else "gap_down" if gap <= -gap_band else "flat"


def _grade_one(idea: Idea, *, session_for: Callable, sim: Any, cfg: Any, ai: Any, now: datetime,
               gap_band: Decimal) -> None:
    trigger = as_trigger(idea, ai)
    if trigger is None:
        idea.status, idea.note = "unreadable", "the idea as proposed is not a complete trigger"
        return
    session = session_for(trigger.symbol, idea.day)
    if session is None:
        idea.status, idea.note = "pending", "the session is not over"
        return
    if not session.bars:
        idea.status, idea.note = "no_bars", "no minute bars for the session"
        return
    if idea.branch is not None:
        live = _branch(session, gap_band)
        if live != idea.branch:
            idea.status = "branch_not_live"
            idea.note = f"drafted for {idea.branch}; the open was {live or 'unknown'}"
            return
    since = idea.at or session.open
    close = max((planner._ts(b["t"]) for b in session.bars), default=session.open) + timedelta(minutes=1)
    fire = planner.evaluate(trigger, session, cfg, since=since, until=close)
    if fire is None:
        idea.status, idea.note = "not_triggered", "its setup never triggered before its expiry"
        return
    if fire.skipped:
        idea.status, idea.note = "passed_by", fire.skipped[:160]
        return
    anchor = float(fire.price)
    stop_f, target_f = float(trigger.stop_pct) / 100, float(trigger.target_pct) / 100
    stop, target = _levels(trigger.instrument, anchor, stop_f, target_f)
    result = sim.run(trigger.symbol, trigger.instrument, trigger.horizon, fire.at, anchor, stop, target)
    idea.entered_at = fire.at.isoformat()
    if result.status == "done":
        idea.status, idea.exit_reason, idea.r = "entered", result.reason, result.ret / stop_f
    elif result.status == "pending":
        idea.status, idea.note = "pending", "entered on paper; its horizon has not ended"
    else:
        idea.status, idea.note = "no_bars", f"entered on paper; the exit could not be replayed ({result.status})"


def grade(found: Mapping[str, Sequence[Idea]], *, session_for: Callable, sim: Any, cfg: Any, ai: Any,
          now: datetime, gap_band: Decimal, known: Optional[Mapping[str, Mapping]] = None,
          report: Callable[[str, str], None] = lambda source, message: None) -> list[dict]:
    """One row a key. ``known``: rows already graded (by key); a final one is
    returned as it is, and one not yet final is tried again only on a later ET
    day (``tried``), so a caller that runs often fetches each idea's bars at
    most once a day. ``session_for(symbol, day)``: the day's ``planner.Session``
    on SIP bars, or None while the session is not over."""
    today = now.astimezone(NY).date().isoformat()
    out = []
    for key in sorted(found):
        old = (known or {}).get(key)
        if old is not None and (old.get("status") in FINAL or old.get("tried") == today):
            out.append(dict(old))
            continue
        chosen: Optional[Idea] = None
        for idea in found[key]:
            chosen = idea
            if idea.status != "armed_later":
                try:
                    _grade_one(idea, session_for=session_for, sim=sim, cfg=cfg, ai=ai, now=now, gap_band=gap_band)
                except Exception as error:  # noqa: BLE001 - one idea's data never stops the report
                    idea.status, idea.note = "no_bars", f"{type(error).__name__}: {str(error)[:120]}"
                    report(SOURCE, f"{key} could not be graded ({type(error).__name__}: {str(error)[:120]}); it is "
                                   f"left ungraded and tried again")
            if idea.status != "branch_not_live":
                break                    # an evening scenario off its branch: the morning's refusal, if any
        if chosen is not None:
            chosen.tried = today
            out.append(chosen.row())
    return out


# -- the summary ---------------------------------------------------------------------------------

def interval(values: Sequence[float], draws: int = DRAWS, seed: int = SEED) -> Optional[tuple[float, float]]:
    """A 95% bootstrap range on the mean; None under two values."""
    if len(values) < 2:
        return None
    rnd = random.Random(seed)
    means = sorted(statistics.fmean(rnd.choices(values, k=len(values))) for _ in range(draws))
    return means[int(0.025 * draws)], means[min(draws - 1, int(0.975 * draws))]


@dataclass
class Band:
    label: str
    turned_away: int = 0
    entered: int = 0
    won: int = 0
    mean_r: Optional[float] = None
    low: Optional[float] = None
    high: Optional[float] = None
    not_triggered: int = 0
    passed_by: int = 0
    not_live: int = 0
    waiting: int = 0                      # pending or no bars yet
    no_catalyst: int = 0
    values: list = field(default_factory=list)


def summary(rows: Iterable[Mapping]) -> dict:
    """{"bands": [Band...], "all": Band, "armed_later": n, "unreadable": n}."""
    bands = {label: Band(label) for label, _, _ in BANDS}
    total = Band("all")
    armed_later = unreadable = 0
    for row in rows:
        status = row.get("status")
        if status == "armed_later":
            armed_later += 1
            continue
        if status == "unreadable":
            unreadable += 1
            continue
        for b in (bands[band(row.get("confidence"))], total):
            b.turned_away += 1
            b.no_catalyst += row.get("why") == "no catalyst"
            if status == "entered" and row.get("r") is not None:
                b.values.append(float(row["r"]))
            elif status == "not_triggered":
                b.not_triggered += 1
            elif status == "passed_by":
                b.passed_by += 1
            elif status == "branch_not_live":
                b.not_live += 1
            else:
                b.waiting += 1
    for b in list(bands.values()) + [total]:
        b.entered = len(b.values)
        if b.values:
            b.won = sum(1 for v in b.values if v > 0)
            b.mean_r = statistics.fmean(b.values)
            found = interval(b.values)
            if found is not None:
                b.low, b.high = found
    return {"bands": [bands[label] for label, _, _ in BANDS], "all": total, "armed_later": armed_later,
            "unreadable": unreadable}


def _cents(r: float) -> str:
    c = round(abs(r) * 100)
    return f"${c / 100:.2f}" if c >= 100 else f"{c}¢"


def _signed(r: float) -> str:
    return ("+" if r >= 0 else "−") + _cents(r)


def _result(b: Band) -> str:
    if not b.entered:
        return "none would have been bought"
    text = (f"{b.entered} would have been bought and on average {'earned' if b.mean_r >= 0 else 'lost'} "
            f"{_cents(b.mean_r)} per $1 risked ({b.won} of {b.entered} won")
    if b.low is not None:
        text += f"; 95% range {_signed(b.low)} to {_signed(b.high)}"
    else:
        text += "; one trade has no range"
    return text + ")"


def words(found: Mapping) -> str:
    """The paper grades in plain English."""
    total: Band = found["all"]
    if not total.turned_away:
        return ("Single-company ideas turned away on the test's days: none yet"
                + (f" ({found['armed_later']} came back the same day with a dated reason and were armed)."
                   if found.get("armed_later") else "."))
    parts = [f"Single-company ideas turned away on the test's days: {total.turned_away}, "
             f"{total.no_catalyst} of them for having no dated reason. Followed on paper ({CAVEAT}) with "
             f"their own entry, stop and exit, {_result(total)}."]
    for b in found["bands"]:
        if b.turned_away:
            parts.append(f"Conviction {b.label}: {b.turned_away} turned away, {_result(b)}.")
    idle = total.not_triggered + total.passed_by + total.not_live
    if idle:
        parts.append(f"{idle} never reached {'its' if idle == 1 else 'their'} entry.")
    if total.waiting:
        parts.append(f"{total.waiting} still running or waiting for prices.")
    parts.append(f"These paper results are a {CAVEAT}: they assume nothing else stood in the way.")
    return " ".join(parts)


def lines(found: Mapping) -> list[str]:
    """The scoreboard's block."""
    total: Band = found["all"]
    out = [f"SINGLE-STOCK BAR, TURNED-AWAY IDEAS ON PAPER: {CAVEAT.upper()} (human ruling 2026-12-21, night; "
           "report only): each idea "
           "the bar refused, replayed with its own setup, stop, target and horizon on one-minute SIP bars, as if the "
           "bar were the only rule in its way (an upper bound; no stop slippage; options on the underlying)"]
    for b in list(found["bands"]) + [total]:
        mean = "n/a" if b.mean_r is None else f"{b.mean_r:+.2f}R"
        rng = "" if b.low is None else f" [95% {b.low:+.2f}, {b.high:+.2f}]"
        out.append(f"  {b.label:>11}: refused {b.turned_away} (no catalyst {b.no_catalyst}), entered {b.entered}, "
                   f"won {b.won}/{b.entered}, mean {mean}{rng}; never triggered {b.not_triggered}, passed by "
                   f"(anti-chase) {b.passed_by}, draft branch not live {b.not_live}, waiting {b.waiting}")
    out.append(f"  armed later the same day (not lost, not graded) {found['armed_later']}; unreadable "
               f"{found['unreadable']}")
    out.append(f"  {words(found)}")
    return out


def as_dict(found: Mapping, rows: Sequence[Mapping]) -> dict:
    """For the dashboard's feed."""
    def cell(b: Band) -> dict:
        return {k: v for k, v in b.__dict__.items() if k != "values"}
    return {"words": words(found), "bands": [cell(b) for b in found["bands"]], "all": cell(found["all"]),
            "armed_later": found["armed_later"], "unreadable": found["unreadable"], "rows": [dict(r) for r in rows]}
