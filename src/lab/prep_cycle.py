"""The overnight prep cycle's runner (human ruling 2026-12-04; the rules and
prompts are ``lab.planner_prep``). The evening pass and the overnight watch run
in unit ``agentic-lab-ai-prep`` and write ``data-lab/ai-prep`` (its own tree;
the AI trader's is its unit's alone). The morning update runs in the AI
trader's unit (``planner_engine.PlannerEngine.morning``) and READS the draft.

Read-only elsewhere: outside its unit every write lands in scratch (the data
guard), so the dry run and the golden replay can run this code unchanged."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date, datetime, time as dtime, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable, Optional, Sequence

import datahealth
from lab import planner, planner_prep as prep, rules_first
from lab.planner import NY
from lab.planner_data import PlannerData, last_price_before
from lab.planner_prompts import user_prompt

SOURCE = "AI trader overnight prep"


def session_after(calendar: Any, day: date) -> date:
    cursor = day + timedelta(days=1)
    for _ in range(10):
        if calendar.session(cursor) is not None:
            return cursor
        cursor += timedelta(days=1)
    raise RuntimeError(f"no session within 10 days after {day}")


def session_before(calendar: Any, day: date) -> date:
    cursor = day - timedelta(days=1)
    for _ in range(10):
        if calendar.session(cursor) is not None:
            return cursor
        cursor -= timedelta(days=1)
    raise RuntimeError(f"no session within 10 days before {day}")


def target_session(calendar: Any, now: datetime) -> date:
    """The session the prep is for: today's when it has not opened yet, else the next."""
    local = now.astimezone(NY)
    today = calendar.session(local.date())
    if today is not None and local < today.open:
        return local.date()
    return session_after(calendar, local.date())


@dataclass
class EveningResult:
    session: date
    draft: dict
    cost: float = 0.0
    refused: list = field(default_factory=list)


class PrepCycle:
    def __init__(self, ai: Any, data: PlannerData, llm: Any, calendar: Any, directory: Path, *,
                 ai_events: Callable[[], list[dict]], ledger: Any = None, card: Optional[Callable[..., None]] = None,
                 brief: Optional[Callable[[], Optional[str]]] = None,
                 report: Callable[..., None] = datahealth.report, cases_dir: Optional[Path] = None) -> None:
        self.ai, self.cfg, self.data, self.llm, self.calendar = ai, ai.planner, data, llm, calendar
        self.directory = directory
        self._ai_events = ai_events
        self.ledger = ledger
        self._card = card
        self._brief = brief
        self._report = report
        #: the AI trader's data directory, read only: its trade library (past cases, rulings 2026-12-10)
        self._cases_dir = cases_dir

    # -- the universe and rows as of the close ---------------------------------------------
    def universe(self, session: date) -> tuple[list[str], list[str]]:
        stocks = self.data.liquid(session, self.cfg.liquid_stocks, self.cfg.liquid_sessions,
                                  cache=self.directory / "universe.json", max_age_days=self.cfg.universe_max_age_days)
        funds = list(self.cfg.universe_funds)
        return funds, [s for s in stocks if s not in funds]

    # -- the evening pass ---------------------------------------------------------------------
    def evening(self, now: datetime) -> Optional[EveningResult]:
        local = now.astimezone(NY)
        today = local.date()
        session = session_after(self.calendar, today)
        spent = prep.prep_spend(self.directory, session)
        if spent + Decimal("0.40") > self.cfg.evening_cap_usd:
            self._report(SOURCE, f"the evening pass for {session} would pass its ${self.cfg.evening_cap_usd} cap "
                                 f"(${spent} spent); no pass bought")
            return None
        funds, stocks = self.universe(session)
        symbols = list(dict.fromkeys(funds + stocks))
        daily = self.data.daily(symbols, session)
        rows = {s: planner.row_from_daily(s, daily.get(s, []), session) for s in symbols}
        if rows.get("SPY") is None or rows["SPY"].close is None:
            raise RuntimeError("no SPY daily bars to the close: the evening inputs cannot be computed")
        today_bars = {s: bars[-1] for s, bars in daily.items()
                      if bars and planner._ts(bars[-1]["t"]).astimezone(NY).date() == today}
        regime = planner.regime_inputs(rows["SPY"], self.data.vix_rows(), session, rows.values())
        try:
            emap = prep.earnings_map(self.data.earnings(today, session), set(symbols), today, session)
            earnings_text = prep.catalyst_lines(emap)
        except Exception as error:  # noqa: BLE001 - no calendar is a carded gap, never "no earnings"
            self._report(SOURCE, f"the earnings calendar is unavailable ({str(error)[:120]}); the draft is "
                                 f"written without it")
            emap, earnings_text = {}, ["- EARNINGS CALENDAR UNAVAILABLE tonight (a data gap, not 'no earnings')"]
        events = [e for e in self._ai_events() if _at(e) is not None and _at(e).date() <= today]
        positions = _open_positions(events)
        facts = prep.review_facts(events, today, rows, today_bars, positions)
        trends = {s: planner.own_trend(r) for s, r in rows.items()}
        # past cases (option A): the draft has no triggers yet, so the latest regime call, one case per setup;
        # the arm is the session's it prepares, shared by that session's morning update and re-plans
        cases_arm, cases_text, cases_ids = self.past_cases(session, events, as_of=now)
        # the improvement plan's arms (human rulings 2026-12-21): the sides of the session the draft prepares
        from lab import arms as ab_arms

        sides = ab_arms.drawn(getattr(self.cfg, "arms", None), session)
        bar = self.cfg.arms.single_stock_bar.min_confidence if sides.get("single_stock_bar") == "on" else None
        found = None
        if sides.get("rules_first") == "on":
            found = rules_first.candidates(trends, funds, stocks, self._leaders())
        body = user_prompt(now, plan=f"EVENING DRAFT for the {session:%A %Y-%m-%d} session", regime=regime,
                           funds=[rows[s] for s in funds if rows[s].close], stocks=[rows[s] for s in stocks
                                                                                     if rows[s].close],
                           held=[p["symbol"] for p in positions], free_slots=self.ai.max_positions - len(positions),
                           search=True, brief=self._brief() if self._brief else None,
                           past_cases=cases_text, arms=sides,
                           candidates=rules_first.block(found, list(funds) + list(stocks)) if found is not None else None)
        user = "\n".join(["TODAY'S REVIEW - FACTS (computed)", *[f"- {f}" for f in facts], "",
                          "EARNINGS AROUND THE NEXT SESSION (Finnhub; the universe only)", *earnings_text, "",
                          body])
        result = self.llm.scan(system=prep.evening_system(self.ai, sides), user=user,
                               tool=prep.evening_tool(list(self.ai.concentration.themes)))
        structured = result.structured or {}
        outlook = structured.get("outlook") or {}
        market = planner.Market(trend=outlook.get("trend"), risk=outlook.get("risk"), trends=trends,
                                defensive=frozenset(self.cfg.defensive),
                                inverse=lambda s: (self.ai.leverage_factors.get(s.upper()) or 1) < 0,
                                # no broker lookup in this unit: a fund is a configured fund or labelled one;
                                # the morning update re-checks every scenario against the broker's asset name
                                stock_bar=bar, funds=frozenset(self.cfg.universe_funds),
                                companies=frozenset(stocks) - frozenset(self.cfg.universe_funds),
                                candidates=rules_first.allowed(found) if found is not None else None)
        valid, refused = self.check_scenarios(structured.get("scenarios") or [], session, market, set(symbols))
        draft = {"for_session": session.isoformat(), "written_at": now.isoformat(), "model": result.model,
                 "review": structured.get("review"), "outlook": outlook,
                 "economic_calendar": structured.get("economic_calendar") or [],
                 "company_events": structured.get("company_events") or [], "earnings": emap,
                 "review_facts": facts, "scenarios": valid, "refused": refused,
                 "no_scenario_reason": structured.get("no_scenario_reason"),
                 "regime_inputs": {k: (str(v) if v is not None else None) for k, v in regime.__dict__.items()},
                 "cost_usd": str(result.cost_usd), "searches": result.searches, "reported": result.structured is not None}
        if cases_arm is not None:
            draft.update(cases_arm=cases_arm, past_cases=cases_ids)
        draft.update(ab_arms.fields(sides))
        self.directory.mkdir(parents=True, exist_ok=True)
        prep.draft_path(self.directory, session).write_text(json.dumps(draft, indent=1, default=str), encoding="utf-8")
        if self.ledger is not None:
            self.ledger.append("prep_pass", step="evening", for_session=session.isoformat(), model=result.model,
                               cost_usd=str(result.cost_usd), searches=result.searches,
                               scenarios=len(valid), refused=len(refused), reported=result.structured is not None,
                               news=list(getattr(result, "sources", ()) or ()),
                               **({"cases_arm": cases_arm, "past_cases": cases_ids} if cases_arm else {}),
                               **ab_arms.fields(sides))
        if result.structured is None:
            self._report(SOURCE, f"the evening pass returned no draft ({result.stop_reason})")
        self._send_card(session, draft, float(result.cost_usd))
        return EveningResult(session, draft, float(result.cost_usd), refused)

    def _leaders(self) -> list[str]:
        """The rules-first arm's momentum leaders (``lab.rules_first``); a
        shortlist that cannot be read is a carded gap and no leaders."""
        import datasafety

        try:
            return rules_first.read_leaders(datasafety.production_data_dir())
        except Exception as error:  # noqa: BLE001 - reference data never stops the draft
            self._report(SOURCE, f"the momentum shortlist could not be read ({type(error).__name__}: "
                                 f"{str(error)[:120]}); the rules-first candidates carry no momentum leaders")
            return []

    def past_cases(self, session: date, events: list[dict], refs: Sequence[Any] = (), trend: str = "",
                   risk: str = "", as_of: Optional[datetime] = None) -> tuple[Optional[str], Optional[str], list[str]]:
        """The session's past-cases arm and, in the cases arm, the block. The
        evening draft has nothing to match: the latest regime call on the AI
        trader's ledger, one case per setup; with ``refs`` (the dry run's
        morning: the draft's scenarios), each matched (option A; rulings
        2026-12-10). Only what was known before ``as_of``. Reference data never
        stops the draft."""
        from lab import past_cases

        cfg = self.cfg.past_cases
        arm = past_cases.arm(session, cfg.mode, cfg.share, cfg.start)
        if arm != "cases" or self._cases_dir is None:
            return arm, None, []
        if not trend:
            trend, risk = past_cases.latest_regime(events, as_of)
        try:
            text, ids = past_cases.block(self._cases_dir, list(refs), trend=trend, risk=risk, limit=cfg.max_cases,
                                         thesis_chars=cfg.thesis_chars, as_of=as_of)
        except Exception as error:  # noqa: BLE001
            self._report(SOURCE, f"the past cases could not be read ({type(error).__name__}); the draft is "
                                 f"written without them")
            return arm, None, []
        return arm, text, ids

    def check_scenarios(self, items: list[dict], session: date, market: planner.Market,
                        universe: set[str]) -> tuple[list[dict], list[dict]]:
        """Each scenario through the engine's own rules, as of 09:25 on the
        session; one per instrument, branch and direction; at most ``max_scenarios``."""
        valid, refused, seen = [], [], set()
        when = planner.at(session, "09:25")
        outside = 0
        for n, item in enumerate(items):
            sid = f"S{n + 1}"
            # aliases of the three branches (dry run 2026-12-04: "gap_flat" three times despite the enum)
            branch = prep.BRANCH_ALIASES.get(str(item.get("branch") or ""), item.get("branch"))
            item = dict(item, branch=branch)
            key = (str(item.get("symbol", "")).upper(), branch, item.get("direction"))
            if branch not in prep.BRANCHES:
                refused.append({"id": sid, "item": item, "reason": f"branch {branch!r} is not one of {prep.BRANCHES}"})
                continue
            if len(valid) >= self.cfg.max_scenarios:
                refused.append({"id": sid, "item": item, "reason": f"over the {self.cfg.max_scenarios}-scenario limit"})
                continue
            if key in seen:
                refused.append({"id": sid, "item": item, "reason": "a second scenario on the same instrument, "
                                                                   "branch and direction"})
                continue
            verdict = planner.validate(item, tid=sid, now=when, market=market, universe=universe, cfg=self.cfg,
                                       ai=self.ai, outside_used=outside, armed=[], plan="evening")
            if not verdict.ok:
                refused.append({"id": sid, "item": item, "reason": verdict.reason})
                continue
            if verdict.trigger.outside_universe:
                outside += 1
            seen.add(key)
            row = verdict.trigger.as_dict()
            row.update(id=sid, branch=branch)
            valid.append(row)
        return valid, refused

    def _send_card(self, session: date, draft: dict, cost: float) -> None:
        if self._card is None:
            return
        scenarios = draft.get("scenarios") or []
        econ = draft.get("economic_calendar") or []
        outlook = draft.get("outlook") or {}
        names = sorted({s["symbol"] for s in scenarios})
        earnings = draft.get("earnings") or {}
        lines = [f"Outlook {outlook.get('trend')} / {outlook.get('risk')}; {len(scenarios)} scenario(s) on "
                 f"{len(names)} instrument(s): {', '.join(names) or 'none'}"
                 + (f"; {len(draft.get('refused') or [])} refused by the rules" if draft.get("refused") else ""),
                 "Releases: " + ("; ".join(f"{e.get('time_et')} {e.get('event')}" for e in econ[:5]) or "none found"),
                 "Earnings: tonight " + (", ".join(e["symbol"] for e in earnings.get("tonight_after_close", []))
                                         or "none") + "; before the open "
                 + (", ".join(e["symbol"] for e in earnings.get("before_the_open", [])) or "none"),
                 f"Evening pass ${cost:.2f}. The morning update at {self.cfg.morning_time} ET decides what goes live."]
        self._card(f"draft for {session:%a %b} {session.day}", lines)

    # -- the overnight watch --------------------------------------------------------------------
    def watch(self, now: datetime, session: Optional[date] = None, *, feed: str = "sip",
              draft: Optional[dict] = None, universe: Optional[tuple[list[str], list[str]]] = None) -> prep.Watch:
        """No model: moves since the last close, earnings results, headlines; flags.
        ``universe``: given by the AI trader's morning update, which must never
        write the prep unit's tree (its universe cache)."""
        session = session or target_session(self.calendar, now)
        draft = draft if draft is not None else (prep.load_draft(self.directory, session) or {})
        last = session_before(self.calendar, session)
        close = self.calendar.session(last).close
        funds, stocks = universe if universe is not None else self.universe(session)
        symbols = list(dict.fromkeys(funds + stocks))
        daily = self.data.daily(symbols, session)
        rows = {s: planner.row_from_daily(s, daily.get(s, []), session) for s in symbols}
        out = prep.Watch(at=now)
        end = now - timedelta(minutes=16) if feed == "sip" else now
        minutes = self.data.minutes(symbols, close, end, feed) if end > close else {}
        for s in symbols:
            price = last_price_before(minutes.get(s, []), end)
            row = rows[s]
            if price is not None and row.close:
                out.moves[s] = price / row.close - 1
            if row.atr:
                out.atr[s] = row.atr
        if not out.moves and end > close + timedelta(minutes=30):
            out.gaps.append("no extended-hours prices for the universe")
        try:
            for r in self.data.earnings(last, session):
                symbol = str(r.get("symbol", "")).upper()
                if symbol in rows and r.get("epsActual") is not None and (
                        (r.get("date") == last.isoformat() and r.get("hour") == "amc")
                        or (r.get("date") == session.isoformat() and r.get("hour") == "bmo")):
                    out.results.append({"symbol": symbol, "eps_actual": r.get("epsActual"),
                                        "eps_estimate": r.get("epsEstimate")})
        except Exception as error:  # noqa: BLE001
            out.gaps.append(f"earnings results unavailable ({str(error)[:100]})")
        if now > close:   # before the close there is no overnight yet (smoke test 2026-12-04: HTTP 400)
            try:
                out.headlines = self.data.news(symbols, close, now)
            except Exception as error:  # noqa: BLE001
                out.gaps.append(f"headlines unavailable ({type(error).__name__})")
        out.flags = prep.flag_scenarios(out, draft.get("scenarios") or [], self.cfg.watch_flag_atr)
        for gap in out.gaps:
            self._report(SOURCE, f"overnight watch for {session}: {gap}")
        return out

    def record_watch(self, watch: prep.Watch, session: date) -> None:
        self.directory.mkdir(parents=True, exist_ok=True)
        with open(self.directory / f"watch-{session.isoformat()}.jsonl", "a", encoding="utf-8") as handle:
            handle.write(json.dumps(watch.as_dict(), default=str) + "\n")
        if self._card is not None and watch.flags:
            self._card(f"overnight watch: {len(watch.flags)} scenario(s) flagged for {session:%a %b} {session.day}",
                       [f"{sid}: {why}" for sid, why in watch.flags][:6])


def _at(event: dict) -> Optional[datetime]:
    try:
        return datetime.fromisoformat(str(event.get("at"))).astimezone(NY)
    except ValueError:
        return None


def _open_positions(events: list[dict]) -> list[dict]:
    """The AI trader's open positions from its ledger (symbol, instrument,
    setup, horizon): filled and not closed. No prices."""
    opened = {e["pid"]: e for e in events if e.get("event") == "position_opened"}
    held: dict[str, float] = {}
    for e in events:
        if e.get("event") == "settled" and e.get("pid") in opened:
            sign = 1 if e.get("side") == "buy" else -1
            held[e["pid"]] = held.get(e["pid"], 0.0) + sign * float(e.get("filled_qty") or 0)
    closed = {e["pid"] for e in events if e.get("event") == "position_closed"}
    return [dict(symbol=opened[p]["symbol"], instrument=opened[p].get("instrument"), setup=opened[p].get("setup"),
                 horizon=opened[p].get("horizon")) for p, q in held.items() if q > 1e-9 and p not in closed]
