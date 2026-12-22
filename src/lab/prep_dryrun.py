"""The overnight prep cycle's DRY RUN and golden replay (human ruling
2026-12-04: "Golden replay for the new prompts; dry run on this week's
evenings before enabling"). Read-only: every write lands in scratch.

For each evening E (a session day):
  18:30 ET on E   the evening pass, the production prompt and path (with
                  search), on inputs computed as of E's close; the draft's
                  scenarios checked by the engine's rules.
  08:45 ET on D   (D = the next session) the overnight watch computed from SIP
                  extended-hours bars, Finnhub's results and Alpaca's headlines
                  as of 08:45, the pre-market prices to 08:45, and the morning
                  pass (production prompt and path, with search); the plan
                  validated and its origins tagged as the engine would.
  the session D   the armed triggers evaluated on SIP one-minute bars by the
                  engine's rules (no re-plans in the dry run), entered at the
                  trigger bar's close, exited by the review-shadows simulator;
                  R on the underlying, reported by origin.

Search is live, not held to E or D: a model pass may read news published
after the moment it is replayed. The dry run proves the plumbing and the
plans' shape; it is not an unbiased backtest of their edge."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable, Optional

from lab import planner, planner_prep as prep
from lab.planner import NY
from lab.planner_data import PlannerData, last_price_before
from lab.planner_prompts import user_prompt
from lab.prep_cycle import PrepCycle, session_after


@dataclass
class DayRun:
    evening: date
    session: Optional[date] = None
    evening_cost: float = 0.0
    morning_cost: float = 0.0
    scenarios: int = 0
    scenario_refused: list = field(default_factory=list)
    flags: list = field(default_factory=list)
    live: dict = field(default_factory=dict)
    armed: list = field(default_factory=list)          # (tid, symbol, setup, origin)
    morning_refused: list = field(default_factory=list)
    trades: list = field(default_factory=list)         # (tid, symbol, origin, status, r)
    regime: dict = field(default_factory=dict)
    notes: list = field(default_factory=list)
    cases_shown: list = field(default_factory=list)    # (pass, case ids): past cases in plans


def morning_inputs(data: PlannerData, ai: Any, session: date, when: datetime, funds: list[str], stocks: list[str]):
    symbols = list(dict.fromkeys(funds + stocks))
    daily = data.daily(symbols, session)
    start = datetime.combine(session, datetime.min.time(), NY).replace(hour=4)
    minutes = data.minutes(symbols, start, when, "sip")
    prices = {s: last_price_before(minutes.get(s, []), when) for s in symbols}
    rows = {s: planner.row_from_daily(s, daily.get(s, []), session, prices.get(s)) for s in symbols}
    regime = planner.regime_inputs(rows["SPY"], data.vix_rows(), session, rows.values())
    return regime, rows, prices


def run_day(evening: date, cycle: PrepCycle, ai: Any, data: PlannerData, llm: Any, calendar: Any, replay: Any,
            brief: Optional[str]) -> DayRun:
    out = DayRun(evening)
    result = cycle.evening(planner.at(evening, "18:30"))
    if result is None:
        out.notes.append("the evening pass was not bought (cap)")
        return out
    draft, session = result.draft, result.session
    out.session, out.evening_cost = session, result.cost
    out.scenarios, out.scenario_refused = len(draft["scenarios"]), [r["reason"] for r in draft["refused"]]
    when = planner.at(session, ai.planner.morning_time)
    watch = cycle.watch(when, session, feed="sip", draft=draft)
    out.flags = watch.flags
    funds, stocks = cycle.universe(session)
    regime, rows, prices = morning_inputs(data, ai, session, when, funds, stocks)
    out.live = {s: prep.branch_of(rows[s].gap, ai.planner.gap_band) if s in rows else None
                for s in {sc["symbol"] for sc in draft["scenarios"]}}
    # past cases (option A), as the engine's morning: the draft's scenarios under the draft's regime call
    from lab import past_cases

    out.cases_shown.append(("evening", list(draft.get("past_cases") or [])))
    outlook = draft.get("outlook") or {}
    trend, risk = str(outlook.get("trend") or ""), str(outlook.get("risk") or "")
    _arm, cases_text, cases_ids = cycle.past_cases(session, [], past_cases.refs_from(draft["scenarios"], trend, risk),
                                                   trend, risk, as_of=when)
    out.cases_shown.append(("morning", cases_ids))
    from lab import arms as ab_arms
    from lab import rules_first
    from lab.planner_replay import current_leaders

    sides = ab_arms.drawn(getattr(ai.planner, "arms", None), session)
    found = (rules_first.candidates({s: planner.own_trend(r) for s, r in rows.items()}, funds, stocks,
                                    current_leaders()) if sides.get("rules_first") == "on" else None)
    body = user_prompt(when, plan="MORNING UPDATE (final plan)", regime=regime,
                       funds=[rows[s] for s in funds if rows[s].close], stocks=[rows[s] for s in stocks if rows[s].close],
                       free_slots=ai.max_positions, search=True, brief=brief,
                       session_close=calendar.session(session).close, past_cases=cases_text, arms=sides,
                       candidates=rules_first.block(found, list(funds) + list(stocks)) if found is not None else None)
    user = "\n".join(["LAST EVENING'S DRAFT", *prep.draft_lines(draft, out.live, dict(watch.flags)), "",
                      "OVERNIGHT WATCH (computed)", *[f"- {line}" for line in watch.lines()], "", body])
    morning = llm.scan(system=prep.morning_system(ai, sides), user=user,
                       tool=prep.morning_tool(list(ai.concentration.themes)))
    out.morning_cost = float(morning.cost_usd)
    plan = morning.structured or {}
    out.regime = plan.get("regime") or {}
    if morning.structured is None:
        out.notes.append(f"the morning pass returned no plan ({morning.stop_reason})")
        return out
    scenarios = {s["id"]: s for s in draft["scenarios"]}
    trends = {s: planner.own_trend(r) for s, r in rows.items()}
    market = planner.Market(trend=out.regime.get("trend"), risk=out.regime.get("risk"), trends=trends,
                            defensive=frozenset(ai.planner.defensive),
                            inverse=lambda s: (ai.leverage_factors.get(s.upper()) or 1) < 0,
                            stock_bar=planner.stock_bar(ai.planner, sides),
                            funds=frozenset(ai.planner.universe_funds),
                            companies=frozenset(stocks) - frozenset(ai.planner.universe_funds),
                            candidates=rules_first.allowed(found) if found is not None else None)
    armed: dict[str, planner.Trigger] = {}
    origins: dict[str, str] = {}
    for n, item in enumerate(plan.get("watchlist") or []):
        tid = f"{session:%m%d}-M{n + 1}"
        item = dict(item, origin=prep.origin_of(item, scenarios))
        if n >= ai.planner.max_watchlist:
            out.morning_refused.append(f"{item.get('symbol')}: over the limit")
            continue
        v = planner.validate(item, tid=tid, now=when, market=market, universe=set(rows), cfg=ai.planner, ai=ai,
                             outside_used=sum(1 for t in armed.values() if t.outside_universe),
                             armed=list(armed.values()), plan="morning",
                             reference=prices.get(str(item.get("symbol", "")).upper()))
        if not v.ok:
            out.morning_refused.append(f"{item.get('symbol')}: {v.reason}")
            continue
        armed[tid], origins[tid] = v.trigger, item["origin"]
        out.armed.append((tid, v.trigger.symbol, v.trigger.setup, item["origin"]))
    if armed:
        from lab.planner_replay import DayResult

        sess = calendar.session(session)
        symbols = sorted({t.symbol for t in armed.values()})
        start = datetime.combine(session, datetime.min.time(), NY).replace(hour=4)
        minutes = data.minutes(symbols, start, sess.close, "sip")
        daily = data.daily(symbols, session)
        day = DayResult(session)
        for tid in armed:
            day.regime_of[tid] = str(out.regime.get("trend"))
            day.risk_of[tid] = str(out.regime.get("risk"))
        replay.open_trades = []
        replay._segment(session, sess, armed, {}, planner.at(session, "09:30"), sess.close, minutes, daily, {},
                        set(), out.regime, day)
        for t in day.trades:
            out.trades.append((t.tid, t.symbol, origins.get(t.tid, "?"), t.status, t.r))
        out.notes += [n for n in day.notes if "skipped" in n or "refused" in n]
    return out


def grade(run: DayRun) -> tuple[bool, list[str]]:
    """A day passes when both passes answered, every scenario passed the rules
    and every armed trigger passed validation."""
    problems = []
    if run.session is None:
        problems.append("no evening draft")
    problems += [f"scenario refused: {r}" for r in run.scenario_refused]
    problems += [f"morning refused: {r}" for r in run.morning_refused]
    problems += [n for n in run.notes if "returned no" in n]
    if run.regime and (run.regime.get("trend") not in planner.TRENDS or run.regime.get("risk") not in planner.RISKS):
        problems.append(f"morning regime {run.regime}")
    return not problems, problems


def report(runs: list[DayRun]) -> str:
    lines = ["OVERNIGHT PREP DRY RUN (search live: not an unbiased backtest)", ""]
    for r in runs:
        lines.append(f"EVENING {r.evening} -> session {r.session}: draft {r.scenarios} scenario(s), "
                     f"{len(r.scenario_refused)} refused; watch flags {len(r.flags)}; morning regime "
                     f"{r.regime.get('trend')}/{r.regime.get('risk')}; armed {len(r.armed)} "
                     f"(" + ", ".join(f"{o} {sum(1 for a in r.armed if a[3] == o)}"
                                      for o in sorted({a[3] for a in r.armed})) + f"), refused {len(r.morning_refused)}; "
                     f"cost evening ${r.evening_cost:.2f} + morning ${r.morning_cost:.2f}")
        lines += [f"   live branches: {r.live}"] if r.live else []
        lines += [f"   flag {sid}: {why}" for sid, why in r.flags]
        lines += [f"   armed {tid} {sym} {setup} [{origin}]" for tid, sym, setup, origin in r.armed]
        lines += [f"   scenario refused: {x}" for x in r.scenario_refused]
        lines += [f"   morning refused: {x}" for x in r.morning_refused]
        lines += [f"   trade {tid} {sym} [{origin}] {status} " + ("" if rr is None else f"{rr:+.2f}R")
                  for tid, sym, origin, status, rr in r.trades]
        lines += [f"   {n}" for n in r.notes]
    trades = [t for r in runs for t in r.trades if t[4] is not None]
    lines.append("")
    lines.append("R BY ORIGIN: " + ("; ".join(
        f"{o}: {len(v)} trade(s), total {sum(v):+.2f}R" for o, v in sorted(
            {o: [t[4] for t in trades if t[2] == o] for o in {t[2] for t in trades}}.items())) or "no closed trades"))
    cost = sum(r.evening_cost + r.morning_cost for r in runs)
    lines.append(f"Model spend: ${cost:.2f} over {len(runs)} evening(s) - evening ${sum(r.evening_cost for r in runs):.2f}, "
                 f"morning ${sum(r.morning_cost for r in runs):.2f}")
    return "\n".join(lines)
