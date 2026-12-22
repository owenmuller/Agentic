"""THE OVERNIGHT PREP CYCLE for the AI trader's planner (human ruling 2026-12-04).

  evening   18:30 ET, after the close (unit ``agentic-lab-ai-prep``): one model
            pass, with search, writes (a) a review of today from computed facts
            - triggers armed, fired, expired, refused; where each universe
            instrument closed against its prior high and low and its 20-day
            average; open positions and their plans - (b) tomorrow's catalyst
            map: Finnhub's earnings (tonight after the close, tomorrow before
            the open and after it) for the universe, the economic releases with
            times and company events from its search, and (c) a DRAFT plan of
            if-then SCENARIOS per instrument - gap_up / gap_down / flat - each a
            complete trigger (setup, named level, stop and target distances,
            expiry). Every scenario is checked by the engine's own rules; the
            draft is saved as tomorrow's and carded to #reports.
  watch     after the evening pass and before the morning (same unit), NO MODEL:
            extended-hours moves of the universe and SPY, tonight's and this
            morning's earnings results, headlines since the close. A scenario is
            FLAGGED when its instrument moved ``watch_flag_atr`` ATRs since the
            close, reported earnings it did not name, or carries a headline and
            moved half that. No order is ever placed outside regular hours.
  morning   ``morning_time`` (08:45 ET) in the AI trader's OWN unit (only it may
            arm triggers): one model pass, with search, reads the draft, the
            watch and the pre-market prices; each instrument's LIVE branch is
            decided by code from its pre-market gap (``gap_band``); the model
            keeps, adjusts or drops scenarios and may add triggers; the engine
            validates and arms them before 09:25. Firing still starts at 09:45,
            except an orb that names its own shorter opening range.

Origin of every trigger (item 5): ``evening_scenario`` (a draft scenario armed
as drafted), ``morning_change`` (adjusted or added in the morning),
``intraday_replan`` (12:00 / 14:30), ``premarket`` (the 09:21 plan: the
fallback when the morning update armed nothing). R by origin on the Friday card.

Spend (item 6): the evening pass is charged to the session it prepares and
counts against that session's $3 cap with the morning and intraday passes; the
evening pass has its own hard cap (``evening_cap_usd``). The watch costs nothing.
"""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, Iterable, Optional, Sequence

from lab import planner
from lab.planner import NY, Row
from lab.planner_prompts import system_prompt, tool as plan_tool

BRANCHES = ("gap_up", "gap_down", "flat")
#: names the model has used for the three branches; anything else is refused
BRANCH_ALIASES = {"gap_flat": "flat", "no_gap": "flat", "flat_open": "flat", "gapup": "gap_up",
                  "gapdown": "gap_down", "up": "gap_up", "down": "gap_down"}
PREP_ACCOUNT = "ai-prep"
EVENING_TOOL = "submit_prep"
MORNING_TOOL = "submit_morning_plan"
#: the fields that make two triggers the same: a scenario armed unchanged keeps
#: the origin evening_scenario, any change makes it morning_change
SAME_FIELDS = ("symbol", "instrument", "direction", "setup", "level", "stop_pct", "target_pct", "horizon",
               "expires", "entry_time", "or_minutes")


def _d(value: Any) -> Optional[Decimal]:
    return planner._d(value)


def branch_of(gap: Optional[Decimal], band: Decimal) -> Optional[str]:
    """An instrument's live branch from its pre-market gap: None without a price."""
    if gap is None:
        return None
    if gap >= band:
        return "gap_up"
    if gap <= -band:
        return "gap_down"
    return "flat"


def origin_of(item: dict, scenarios: dict[str, dict]) -> str:
    """evening_scenario when the item is a draft scenario armed as drafted;
    morning_change when it names a scenario but changed it, or names none."""
    sid = str(item.get("scenario_id") or "")
    scenario = scenarios.get(sid)
    if scenario is None:
        return "morning_change"
    for key in SAME_FIELDS:
        a, b = item.get(key), scenario.get(key)
        if key in ("stop_pct", "target_pct"):
            a, b = _d(a), _d(b)
        if (a or None) != (b or None):
            return "morning_change"
    return "evening_scenario"


# -- the catalyst map ----------------------------------------------------------------------

def earnings_map(rows: Iterable[dict], universe: set[str], today: date, session: date) -> dict[str, list[dict]]:
    """The universe's prints around the next session: tonight after the close,
    the session's own before the open, and the session's after the close."""
    out: dict[str, list[dict]] = {"tonight_after_close": [], "before_the_open": [], "after_the_session": [],
                                  "time_not_stated": []}
    for r in rows:
        symbol = str(r.get("symbol", "")).upper()
        if symbol not in universe:
            continue
        when, hour = str(r.get("date") or ""), str(r.get("hour") or "")
        entry = {"symbol": symbol, "date": when, "hour": hour or "not stated",
                 "eps_estimate": r.get("epsEstimate"), "eps_actual": r.get("epsActual"),
                 "revenue_estimate": r.get("revenueEstimate"), "revenue_actual": r.get("revenueActual")}
        if when == today.isoformat() and hour == "amc":
            out["tonight_after_close"].append(entry)
        elif when == session.isoformat() and hour == "bmo":
            out["before_the_open"].append(entry)
        elif when == session.isoformat() and hour == "amc":
            out["after_the_session"].append(entry)
        elif when in (today.isoformat(), session.isoformat()):
            out["time_not_stated"].append(entry)
    return out


def catalyst_lines(emap: dict[str, list[dict]]) -> list[str]:
    labels = {"tonight_after_close": "Tonight after the close", "before_the_open": "Before the next open",
              "after_the_session": "After the next session's close", "time_not_stated": "Time not stated"}
    lines = []
    for key, label in labels.items():
        rows = emap.get(key) or []
        lines.append(f"- {label}: " + (", ".join(
            f"{r['symbol']}" + (f" (EPS est {r['eps_estimate']})" if r.get("eps_estimate") is not None else "")
            for r in rows) if rows else "none in the universe"))
    return lines


# -- the review of today --------------------------------------------------------------------

def review_facts(ai_events: Sequence[dict], day: date, rows: dict[str, Row], today_bars: dict[str, dict],
                 positions: Sequence[dict]) -> list[str]:
    """Computed facts about the session just closed (no prices of the
    account's own P&L: the model is never told P&L, NAV or a held price)."""
    def on_day(e: dict) -> bool:
        try:
            return datetime.fromisoformat(str(e.get("at"))).astimezone(NY).date() == day
        except ValueError:
            return False

    lines = []
    armed = [e for e in ai_events if e.get("event") == "trigger_armed" and on_day(e)]
    done = [e for e in ai_events if e.get("event") == "trigger_done" and on_day(e)]
    lines.append(f"Triggers armed today: {len(armed)}; outcomes: " + (", ".join(
        f"{e.get('symbol')} {e.get('setup')} {e.get('outcome')}" + (f" ({str(e.get('detail'))[:80]})"
                                                                    if e.get('outcome') in ('refused', 'skipped')
                                                                    else "")
        for e in done) or "none"))
    for symbol, bar in sorted(today_bars.items()):
        row = rows.get(symbol)
        if row is None or row.prior_high is None or row.prior_low is None:
            continue
        hi, lo, close = _d(bar.get("h")), _d(bar.get("l")), _d(bar.get("c"))
        if hi is None or lo is None or close is None:
            continue
        broke = []
        if hi > row.prior_high:
            broke.append("traded above the prior high" + (" and held it" if close > row.prior_high else
                                                          " but closed back below it"))
        if lo < row.prior_low:
            broke.append("traded below the prior low" + (" and held it" if close < row.prior_low else
                                                         " but closed back above it"))
        if row.sma20 is not None:
            broke.append(f"closed {'above' if close > row.sma20 else 'below'} its 20-day average")
        if broke:
            lines.append(f"{symbol}: {'; '.join(broke)}")
    if positions:
        lines.append("Open positions (no prices): " + "; ".join(
            f"{p['symbol']} {p['instrument']} {p.get('setup') or ''} horizon {p['horizon']}" for p in positions))
    else:
        lines.append("Open positions: none.")
    return lines


# -- the overnight watch --------------------------------------------------------------------

@dataclass
class Watch:
    """What happened between the close and now, and the scenarios it flags."""
    at: datetime
    moves: dict = field(default_factory=dict)      # symbol -> move since the close (fraction)
    atr: dict = field(default_factory=dict)        # symbol -> ATR fraction
    results: list = field(default_factory=list)    # earnings results reported since the close
    headlines: dict = field(default_factory=dict)  # symbol -> [headline]
    flags: list = field(default_factory=list)      # (scenario id, why)
    gaps: list = field(default_factory=list)       # data gaps, carded

    def as_dict(self) -> dict:
        return {"at": self.at.isoformat(), "moves": {k: str(v) for k, v in self.moves.items()},
                "results": self.results, "headlines": {k: v[:3] for k, v in self.headlines.items()},
                "flags": self.flags, "gaps": self.gaps}

    def lines(self) -> list[str]:
        out = []
        movers = sorted(((s, m) for s, m in self.moves.items() if m is not None),
                        key=lambda kv: -abs(kv[1]))[:10]
        out.append("Largest moves since the close: " + (", ".join(
            f"{s} {m:+.1%}" + (f" ({abs(m) / self.atr[s]:.1f} ATR)" if self.atr.get(s) else "")
            for s, m in movers) or "none measured"))
        if self.results:
            out.append("Earnings results since the close: " + "; ".join(
                f"{r['symbol']} EPS {r.get('eps_actual')} vs {r.get('eps_estimate')} est" for r in self.results))
        for symbol, rows in sorted(self.headlines.items()):
            out.append(f"Headlines {symbol}: " + " | ".join(h["headline"] for h in rows[:2]))
        if self.flags:
            out.append("FLAGGED scenarios: " + "; ".join(f"{sid}: {why}" for sid, why in self.flags))
        return out


def flag_scenarios(watch: Watch, scenarios: Sequence[dict], flag_atr: Decimal) -> list[tuple[str, str]]:
    reported = {r["symbol"] for r in watch.results}
    flags = []
    for s in scenarios:
        symbol, sid = s["symbol"], s["id"]
        move, atr = watch.moves.get(symbol), watch.atr.get(symbol)
        size = abs(move) / atr if move is not None and atr else None
        why = []
        if size is not None and size >= flag_atr:
            why.append(f"moved {move:+.1%} ({size:.1f} ATR) since the close")
        if symbol in reported and symbol not in str(s.get("catalyst") or ""):
            why.append("reported earnings the scenario does not name")
        if watch.headlines.get(symbol) and size is not None and size >= flag_atr / 2:
            why.append(f"headline with a {size:.1f} ATR move")
        if why:
            flags.append((sid, "; ".join(why)))
    return flags


# -- the prompts -----------------------------------------------------------------------------

EVENING_SECTION = """

TONIGHT YOU WRITE THE DRAFT, NOT THE PLAN
It is the evening after the close. You prepare tomorrow: a review of today, the catalyst map, and a DRAFT of if-then scenarios. Nothing in the draft is armed tonight; the morning update reads it with the overnight news and pre-market prices and decides what goes live.
- Each scenario is a complete trigger for ONE branch of ONE instrument: gap_up (the open at least {band} above today's close), gap_down (at least {band} below), or flat (inside that band). Give an instrument the branches that matter; at most {max_scenarios} scenarios in all.
- orb may name its own opening range (or_minutes 5, 15 or 30); with 5 it may fire from 09:35. Every other setup fires from {earliest} at the earliest.
- economic_calendar: tomorrow's scheduled releases with their times (search for them); company_events: dated company events in the universe beyond the earnings list in the message.
- Zero scenarios is a valid draft; say why."""

MORNING_SECTION = """

THIS MORNING YOU FINALIZE THE PLAN
It is before the open. You have last night's draft, the overnight watch (moves, earnings results, headlines and the scenarios it flagged) and the pre-market prices. Code has marked each instrument's LIVE branch from its pre-market gap.
- Arm the scenarios of the live branch you still want: give their scenario_id. Keep a scenario exactly as drafted, or adjust it (it is then re-checked); drop what the night invalidated. You may add triggers the draft did not have (no scenario_id).
- A flagged scenario needs a reason to stay: the night may have broken its premise.
- Firing still starts at {earliest}, except an orb with its own shorter opening range."""


def evening_system(ai: Any, arms: Optional[dict] = None) -> str:
    p = ai.planner
    base = system_prompt(ai, arms)
    closing = "\n\nAnswer by calling submit_plan."
    return (base[: -len(closing)] + EVENING_SECTION.format(band=f"{p.gap_band:.1%}", max_scenarios=p.max_scenarios,
                                                            earliest=p.earliest_trigger)
            + f"\n\nAnswer by calling {EVENING_TOOL}.")


def morning_system(ai: Any, arms: Optional[dict] = None) -> str:
    base = system_prompt(ai, arms)
    closing = "\n\nAnswer by calling submit_plan."
    return base[: -len(closing)] + MORNING_SECTION.format(earliest=ai.planner.earliest_trigger) + \
        f"\n\nAnswer by calling {MORNING_TOOL}."


def _item_schema(themes: Sequence[str]) -> dict:
    item = json.loads(json.dumps(plan_tool(themes, False)["input_schema"]["properties"]["watchlist"]["items"]))
    item["properties"]["or_minutes"] = {"type": "integer", "enum": list(planner.OR_MINUTES),
                                        "description": "orb only: its own opening range in minutes."}
    return item


def evening_tool(themes: Sequence[str]) -> dict:
    item = _item_schema(themes)
    item["properties"]["branch"] = {"type": "string", "enum": list(BRANCHES)}
    item["required"] = item["required"] + ["branch"]
    return {"name": EVENING_TOOL, "description": "Submit tonight's review, catalyst map and draft scenarios.",
            "input_schema": {"type": "object", "properties": {
                "review": {"type": "string", "description": "Today in four to six sentences, from the facts."},
                "outlook": {"type": "object", "properties": {
                    "trend": {"type": "string", "enum": list(planner.TRENDS)},
                    "risk": {"type": "string", "enum": list(planner.RISKS)},
                    "reasoning": {"type": "string"}}, "required": ["trend", "risk", "reasoning"]},
                "economic_calendar": {"type": "array", "items": {"type": "object", "properties": {
                    "time_et": {"type": "string"}, "event": {"type": "string"},
                    "why_it_matters": {"type": "string"}}, "required": ["time_et", "event"]}},
                "company_events": {"type": "array", "items": {"type": "object", "properties": {
                    "symbol": {"type": "string"}, "event": {"type": "string"}, "when": {"type": "string"}},
                    "required": ["symbol", "event", "when"]}},
                "scenarios": {"type": "array", "items": item},
                "no_scenario_reason": {"type": "string"}},
                "required": ["review", "outlook", "economic_calendar", "scenarios"]}}


def morning_tool(themes: Sequence[str]) -> dict:
    item = _item_schema(themes)
    item["properties"]["scenario_id"] = {"type": "string",
                                         "description": "The draft scenario this arms (as drafted or adjusted); "
                                                        "omit for a new trigger."}
    schema = plan_tool(themes, False)
    schema["name"], schema["description"] = MORNING_TOOL, "Submit the final plan for today's session."
    schema["input_schema"]["properties"]["watchlist"] = {"type": "array", "items": item,
                                                         "description": "The triggers to arm, best first."}
    return schema


def draft_lines(draft: dict, live: dict[str, Optional[str]], flags: dict[str, str]) -> list[str]:
    out = [f"REVIEW (last evening): {draft.get('review') or '-'}",
           f"OUTLOOK (last evening): {json.dumps(draft.get('outlook') or {})}"]
    econ = draft.get("economic_calendar") or []
    out.append("ECONOMIC CALENDAR: " + ("; ".join(f"{e.get('time_et')} {e.get('event')}" for e in econ) or "none"))
    events = draft.get("company_events") or []
    if events:
        out.append("COMPANY EVENTS: " + "; ".join(f"{e.get('symbol')} {e.get('event')} {e.get('when')}"
                                                   for e in events))
    out.append("DRAFT SCENARIOS (LIVE = the branch the pre-market gap selects):")
    for s in draft.get("scenarios") or []:
        branch = live.get(s["symbol"])
        status = "LIVE" if branch == s.get("branch") else ("no pre-market price" if branch is None else
                                                            f"not live ({branch})")
        out.append(f"- {s['id']} [{status}] {s['symbol']} {s.get('branch')}: {s['instrument']} {s['direction']} "
                   f"{s['setup']}" + (f" at {s['level']}" if s.get('level') else "")
                   + (f" or_minutes {s['or_minutes']}" if s.get('or_minutes') else "")
                   + f", stop {s['stop_pct']}% target {s['target_pct']}%, {s['horizon']}, expires {s['expires']}. "
                   + str(s.get("reasoning") or "")[:200]
                   + (f" FLAGGED: {flags[s['id']]}" if s["id"] in flags else ""))
    return out


# -- files -----------------------------------------------------------------------------------

def draft_path(directory: Path, session: date) -> Path:
    return directory / f"draft-{session.isoformat()}.json"


def load_draft(directory: Path, session: date) -> Optional[dict]:
    path = draft_path(directory, session)
    if not path.exists():
        return None
    return json.loads(path.read_text(encoding="utf-8"))


def prep_spend(directory: Path, session: date) -> Decimal:
    """What the evening pass(es) for ``session`` cost (charged to that session's cap)."""
    path = directory / "ledger.jsonl"
    if not path.exists():
        return Decimal(0)
    total = Decimal(0)
    for line in path.read_text(encoding="utf-8").splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if row.get("event") == "prep_pass" and row.get("for_session") == session.isoformat():
            total += Decimal(str(row.get("cost_usd") or 0))
    return total
