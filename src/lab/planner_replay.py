"""PROVE FIRST (human ruling 2026-12-02, item 7): the planner replayed over
past sessions, beside what the current AI trader did on the same days.
Read-only: writes nothing to any ledger.

For each session D, oldest first:
  09:21  the pre-market plan, written by the production prompt and the
         pinned model WITHOUT SEARCH, from the inputs computed as of then:
         daily bars to D-1, SIP prints before 09:21 for the gap, VIX to the
         prior close, the universe as of D (the liquid stocks ranked from
         bars before D, refreshed weekly as in production), and the research
         brief's evidence library (the shortlist and the scoreboard are
         today's files, not D's, so they are left out). Search cannot be held
         to "as of D", so a replayed plan has no news: it measures the
         playbook and the plans, not the catalyst research.
  12:00, 14:30
         the re-plans, with each instrument's session so far and the
         triggers still armed then.
  between them, every armed trigger is evaluated on SIP one-minute bars by
         the engine's own rules (``lab.planner.evaluate``); a fire passes the
         engine's other rules in order of time (5 positions, one entry per
         symbol a day, one bet per sector or theme, at most one new option a
         minute, the entry cutoffs), enters at the trigger bar's close and is
         exited by the review-shadows simulator: stop first, then target, at
         the horizon's end, regular-session bars only, no stop slippage.

R = the return on the underlying in the trade's direction / the stop
distance (an option is measured on its underlying, as the fund shadow does).
Dollars: 2% of $100,000 at risk, capped at 18.75% of NAV - for reading only.

The current AI trader over the same sessions is graded two ways: its closed
trades as traded (R on dollars at risk, ``lab.rmultiple``), and every idea it
TOOK replayed at its own levels on the same simulator (``lab.fund_shadow``),
so the comparison is like for like."""
from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from statistics import mean
from typing import Any, Callable, Optional

from lab import arms as ab_arms
from lab import planner, rmultiple, rules_first
from lab.planner import NY, Trigger
from lab.planner_data import PlannerData, intraday_figures, last_price_before
from lab.planner_prompts import system_prompt, tool, user_prompt

NAV = 100_000.0
RISK = 0.02
CAP = 0.1875
PLAN_TIMES = (("premarket", "09:21"), ("12:00", "12:00"), ("14:30", "14:30"))


@dataclass
class Trade:
    day: date
    tid: str
    symbol: str
    instrument: str
    setup: str
    regime: str
    horizon: str
    opened: datetime
    anchor: float
    stop_frac: float
    status: str = "pending"
    reason: Optional[str] = None
    exit_at: Optional[datetime] = None
    r: Optional[float] = None
    pnl: Optional[float] = None
    theme: str = ""
    contrarian: bool = False
    target_frac: Optional[float] = None
    risk: str = ""              # the risk call it was armed under (studied apart: ruling 2026-12-02)


@dataclass
class DayResult:
    day: date
    regimes: list = field(default_factory=list)          # (plan, trend, risk)
    armed: int = 0
    refused_at_plan: int = 0
    fired: int = 0
    skipped: int = 0
    refused_at_fire: int = 0
    expired: int = 0
    cancelled: int = 0
    trades: list = field(default_factory=list)
    cost: float = 0.0
    notes: list = field(default_factory=list)
    ended: set = field(default_factory=set)        # trigger ids that fired (entered, skipped or refused)
    regime_of: dict = field(default_factory=dict)  # trigger id -> the trend call it was armed under
    risk_of: dict = field(default_factory=dict)    # trigger id -> the risk call it was armed under
    cases_shown: list = field(default_factory=list)  # (plan, case ids) - the past-cases golden only


def _levels(instrument: str, anchor: float, stop: float, target: float) -> tuple[float, float]:
    if instrument == "put":
        return anchor * (1 + stop), anchor * (1 - target)
    return anchor * (1 - stop), anchor * (1 + target)


class Replay:
    def leaders(self) -> list[str]:
        if not hasattr(self, "_leaders"):
            self._leaders = current_leaders()
        return self._leaders

    def __init__(self, ai: Any, data: PlannerData, llm: Any, sim: Any, *, sector_of: Callable[[str], str],
                 evidence: Optional[str], calendar: Any, log: Callable[[str], None] = print,
                 cases: Optional[Callable[[datetime, list], tuple[Optional[str], list]]] = None) -> None:
        self.ai, self.cfg, self.data, self.llm, self.sim = ai, ai.planner, data, llm, sim
        #: past cases in plans (rulings 2026-12-10, items 1-2): (moment, refs) -> (block, case ids), known
        #: before the moment; None replays without them, as before
        self.cases = cases
        self.sector_of = sector_of
        self.evidence = evidence
        self.calendar = calendar
        self.log = log
        self.open_trades: list[Trade] = []
        #: inverse funds by the AI trader's own leverage table (a long in one is bearish)
        self.inverse = lambda s: (ai.leverage_factors.get(s.upper()) or 1) < 0
        self._liquid: dict[date, list[str]] = {}
        self._universe_bars: Optional[dict] = None
        self._assets: Optional[list] = None

    # -- the universe as of a day ------------------------------------------------------
    def liquid(self, day: date, days: list[date]) -> list[str]:
        """Refreshed on the first replayed session of each ISO week, as production."""
        week = day.isocalendar()[:2]
        first = min(d for d in days if d.isocalendar()[:2] == week)
        if first not in self._liquid:
            if self._assets is None:
                self._assets = self.data.equities()
                start = datetime.combine(min(days) - timedelta(days=60), datetime.min.time(), NY)
                end = datetime.combine(max(days), datetime.min.time(), NY)
                self._universe_bars = self.data.bars_many([a["symbol"] for a in self._assets], "1Day", start, end,
                                                          "sip")
            ranked = planner.liquid_stocks(self._assets, self._universe_bars, first, self.cfg.liquid_stocks,
                                           self.cfg.liquid_sessions)
            self._liquid[first] = [s for s, _ in ranked]
        funds = list(self.cfg.universe_funds)
        return [s for s in self._liquid[first] if s not in funds]

    # -- one session ---------------------------------------------------------------------
    def day(self, day: date, days: list[date]) -> DayResult:
        out = DayResult(day)
        session = self.calendar.session(day)
        if session is None:
            out.notes.append("no session")
            return out
        funds = list(self.cfg.universe_funds)
        stocks = self.liquid(day, days)
        symbols = list(dict.fromkeys(funds + stocks))
        daily = self.data.daily(symbols, day)
        start = datetime.combine(day, datetime.min.time(), NY).replace(hour=4)
        minutes = self.data.minutes(symbols, start, session.close, "sip")
        sessions: dict[str, planner.Session] = {}
        armed: dict[str, Trigger] = {}
        cancelled_at: dict[str, datetime] = {}
        tid_n = 0
        traded: set[str] = {t.symbol for t in self.open_trades if t.opened.astimezone(NY).date() == day}
        outside_used = 0
        plans = [(label, planner.at(day, hhmm)) for label, hhmm in PLAN_TIMES if planner.at(day, hhmm) < session.close]
        for index, (label, when) in enumerate(plans):
            until = plans[index + 1][1] if index + 1 < len(plans) else session.close
            replan = label != "premarket"
            # the inputs as of `when`
            prices = {s: last_price_before(minutes.get(s, []), when) for s in symbols}
            rows = {}
            for s in symbols:
                row = planner.row_from_daily(s, daily.get(s, []), day, prices.get(s))
                if replan:
                    row.intraday = intraday_figures([b for b in minutes.get(s, [])
                                                     if planner._ts(b["t"]) + timedelta(minutes=1) <= when],
                                                    session.open)
                rows[s] = row
            regime = planner.regime_inputs(rows["SPY"], self.data.vix_rows(), day, rows.values())
            trends = {s: planner.own_trend(r) for s, r in rows.items()}
            held = [t.symbol for t in self.open_trades if t.exit_at is None or t.exit_at > when]
            free = max(0, self.ai.max_positions - len(held))
            live = [t for t in armed.values() if t.tid not in cancelled_at]
            past = None
            if self.cases is not None:
                # option A: a re-plan matches each live trigger under the call it was armed under
                refs = [dict(setup=t.setup, instrument=t.instrument, direction=t.direction,
                             regime_trend=out.regime_of.get(t.tid, ""), regime_risk=out.risk_of.get(t.tid, ""))
                        for t in live if t.tid not in out.ended] if replan else []
                past, ids = self.cases(when, refs)
                out.cases_shown.append((label, ids))
            sides = ab_arms.drawn(getattr(self.cfg, "arms", None), day)
            found = (rules_first.candidates(trends, funds, stocks, self.leaders())
                     if sides.get("rules_first") == "on" else None)
            user = user_prompt(when, plan=label, regime=regime, funds=[rows[s] for s in funds if rows[s].close],
                               stocks=[rows[s] for s in stocks if rows[s].close], armed=live, held=held,
                               traded_today=sorted(traded), free_slots=free, search=False, brief=self.evidence,
                               session_close=session.close, past_cases=past, arms=sides,
                               candidates=rules_first.block(found, list(funds) + list(stocks)) if found is not None else None)
            try:
                result = self.llm.confirm(system=system_prompt(self.ai, sides), user=user,
                                          tool=tool(list(self.ai.concentration.themes), replan),
                                          max_tokens=self.cfg.max_tokens)
            except Exception as error:  # noqa: BLE001 - a failed plan arms nothing, said
                out.notes.append(f"{label}: the model call failed ({type(error).__name__})")
                continue
            out.cost += float(result.cost_usd)
            plan = result.structured or {}
            reg = plan.get("regime") or {}
            out.regimes.append((label, reg.get("trend"), reg.get("risk")))
            market = planner.Market(trend=reg.get("trend"), risk=reg.get("risk"), trends=trends,
                                    defensive=frozenset(self.cfg.defensive), inverse=self.inverse,
                                    stock_bar=planner.stock_bar(self.cfg, sides),
                                    funds=frozenset(self.cfg.universe_funds),
                                    companies=frozenset(stocks) - frozenset(self.cfg.universe_funds),
                                    candidates=rules_first.allowed(found) if found is not None else None)
            if replan:
                for tid in plan.get("cancel") or []:
                    if tid in armed and tid not in cancelled_at:
                        cancelled_at[tid] = when
                        out.cancelled += 1
                for change in plan.get("update") or []:
                    current = armed.get(str(change.get("id")))
                    if current is None or current.tid in cancelled_at:
                        continue
                    item = current.as_dict()
                    item.update({k: change[k] for k in ("stop_pct", "target_pct", "expires")
                                 if change.get(k) is not None})
                    v = planner.validate(item, tid=current.tid, now=when, market=market,
                                         universe=set(symbols) | {current.symbol}, cfg=self.cfg, ai=self.ai,
                                         outside_used=0, armed=[t for t in live if t.tid != current.tid],
                                         plan=current.plan, reference=current.reference)
                    if v.ok:
                        v.trigger.armed_at = current.armed_at
                        armed[current.tid] = v.trigger
            limit = self.cfg.max_new_on_replan if replan else self.cfg.max_watchlist
            fresh = 0
            for item in plan.get("watchlist") or []:
                if planner.relisted(item, [t for t in armed.values()
                                           if t.tid not in cancelled_at and t.tid not in out.ended]) is not None:
                    out.notes.append(f"{label} kept {item.get('symbol')} {item.get('setup')} (listed again)")
                    continue
                n, fresh = fresh, fresh + 1
                tid_n += 1
                tid = f"{day:%m%d}-{tid_n}"
                symbol = str(item.get("symbol", "")).upper().strip()
                if n >= limit or symbol in traded or symbol in held:
                    out.refused_at_plan += 1
                    out.notes.append(f"{label} refused {symbol}: "
                                     + ("over the plan's limit" if n >= limit else "held or traded today"))
                    continue
                live_now = [t for t in armed.values() if t.tid not in cancelled_at and t.tid not in out.ended]
                old = planner.replaces(item, live_now) if replan else None
                v = planner.validate(item, tid=tid, now=when, market=market, universe=set(symbols),
                                     cfg=self.cfg, ai=self.ai, outside_used=outside_used,
                                     armed=[t for t in live_now if old is None or t.tid != old.tid], plan=label,
                                     reference=prices.get(symbol))
                if not v.ok:
                    out.refused_at_plan += 1
                    out.notes.append(f"{label} refused {symbol}: {v.reason}")
                    continue
                if old is not None:
                    cancelled_at[old.tid] = when
                    out.cancelled += 1
                    out.notes.append(f"{label} {tid} replaces {old.tid} {old.symbol} {old.setup}")
                if v.trigger.outside_universe:
                    outside_used += 1
                v.trigger.reasoning = v.trigger.reasoning or ""
                armed[tid] = v.trigger
                out.regime_of[tid] = str(reg.get("trend"))
                out.risk_of[tid] = str(reg.get("risk"))
                out.armed += 1
                out.notes.append(f"{label} armed {tid} {symbol} {v.trigger.instrument} {v.trigger.setup}"
                                 f"{' at ' + v.trigger.level if v.trigger.level else ''} "
                                 f"stop {v.trigger.stop_pct}% target {v.trigger.target_pct}% "
                                 f"exp {v.trigger.expires} conf {v.trigger.confidence}"
                                 + (f" catalyst: {v.trigger.catalyst[:60]}" if v.trigger.catalyst else ""))
            # the triggers through this segment, in order of time
            self._segment(day, session, armed, cancelled_at, when, until, minutes, daily, sessions, traded, reg, out)
        out.expired = sum(1 for t in armed.values() if t.tid not in cancelled_at and t.tid not in out.ended)
        return out

    def _session(self, symbol: str, day: date, minutes: dict, daily: dict, cache: dict) -> planner.Session:
        if symbol not in cache:
            bars = minutes.get(symbol)
            if bars is None:
                session = self.calendar.session(day)
                bars = self.data.minutes([symbol], session.open, session.close, "sip").get(symbol, [])
                minutes[symbol] = bars
            dl = daily.get(symbol)
            if dl is None:
                dl = self.data.daily([symbol], day).get(symbol, [])
                daily[symbol] = dl
            cache[symbol] = self.data.session(symbol, day, bars, dl, history_feed="sip",
                                              or_minutes=self.ai.day_trader.opening_range_minutes)
        return cache[symbol]

    def _segment(self, day, session, armed, cancelled_at, when, until, minutes, daily, sessions, traded, reg, out):
        ended = out.ended
        fires = []
        for t in armed.values():
            if t.tid in ended or (t.tid in cancelled_at and cancelled_at[t.tid] <= when):
                continue
            s = self._session(t.symbol, day, minutes, daily, sessions)
            # from its own arming, as the live engine evaluates: a trigger not yet
            # ended has no fire before this segment, so its first fire is in it or later
            fire = planner.evaluate(t, s, self.cfg, since=datetime.fromisoformat(t.armed_at), until=until)
            if fire is not None:
                fires.append((fire.at, t, fire))
        options_at: dict[datetime, int] = {}
        for at_, t, fire in sorted(fires, key=lambda x: (x[0], x[1].tid)):
            ended.add(t.tid)
            if fire.skipped:
                out.skipped += 1
                out.notes.append(f"{t.tid} {t.symbol} skipped at {at_.astimezone(NY):%H:%M}: {fire.skipped}")
                continue
            why = self._refuse(t, at_, traded, options_at)
            if why:
                out.refused_at_fire += 1
                out.notes.append(f"{t.tid} {t.symbol} fired at {at_.astimezone(NY):%H:%M}, refused: {why}")
                continue
            out.fired += 1
            traded.add(t.symbol)
            if t.instrument in ("call", "put"):
                options_at[at_] = options_at.get(at_, 0) + 1
            anchor = float(fire.price)
            stop_f, target_f = float(t.stop_pct) / 100, float(t.target_pct) / 100
            stop, target = _levels(t.instrument, anchor, stop_f, target_f)
            trade = Trade(day, t.tid, t.symbol, t.instrument, t.setup, out.regime_of.get(t.tid, str(reg.get("trend"))),
                          t.horizon, at_, anchor, stop_f, theme=t.theme, contrarian=t.contrarian,
                          target_frac=target_f, risk=out.risk_of.get(t.tid, str(reg.get("risk"))))
            result = self.sim.run(t.symbol, t.instrument, t.horizon, at_, anchor, stop, target)
            trade.status, trade.reason = result.status, result.reason
            if result.status == "done":
                trade.exit_at = planner._ts(result.exit_at) + timedelta(minutes=1)
                trade.r = result.ret / stop_f
                trade.pnl = trade.r * min(NAV * RISK, NAV * CAP * stop_f)
            self.open_trades.append(trade)
            out.trades.append(trade)
            out.notes.append(f"{t.tid} {t.symbol} {t.instrument} {t.setup} entered {at_.astimezone(NY):%H:%M} at "
                             f"{anchor:.2f}: {trade.status} {trade.reason or ''} "
                             f"{'' if trade.r is None else f'{trade.r:+.2f}R'}")

    def _refuse(self, t: Trigger, at_: datetime, traded: set, options_at: dict) -> str:
        ai = self.ai
        day = at_.astimezone(NY).date()
        cutoff = ai.no_intraday_entries_after if t.horizon == "intraday" else ai.no_entries_after
        if at_ >= planner.at(day, cutoff):
            return f"after the {cutoff} entry cutoff"
        if t.symbol in traded:
            return "already traded today"
        open_now = [o for o in self.open_trades if o.exit_at is None or o.exit_at > at_]
        if any(o.symbol == t.symbol for o in open_now):
            return "held"
        if len(open_now) >= ai.max_positions:
            return "no free slot"
        sector = self.sector_of(t.symbol)
        for o in open_now:
            if o.theme == t.theme and t.theme != "other":
                return f"theme {t.theme} held ({o.symbol})"
            if not sector.startswith("unmapped:") and self.sector_of(o.symbol) == sector:
                return f"sector {sector} held ({o.symbol})"
        if t.instrument in ("call", "put") and options_at.get(at_, 0) >= ai.concentration.max_new_options_per_scan:
            return "one new option a scan"
        return ""


# -- the report --------------------------------------------------------------------------

def _line(label: str, rs: list[float], pnls: list[float]) -> str:
    if not rs:
        return f"  {label}: none"
    return (f"  {label}: {len(rs)} trades, mean {mean(rs):+.2f}R, total {sum(rs):+.2f}R, won "
            f"{sum(r > 0 for r in rs)}/{len(rs)}, ${sum(pnls):+,.0f}")


def report(results: list[DayResult], current: dict, days: list[date]) -> str:
    trades = [t for r in results for t in r.trades]
    done = [t for t in trades if t.r is not None]
    lines = [f"PLANNER REPLAY - {len(days)} sessions {days[0]} to {days[-1]} (no search; read-only)",
             f"Model cost ${sum(r.cost for r in results):.2f}", "",
             "PLAN QUALITY",
             f"  armed {sum(r.armed for r in results)}, refused at the plan {sum(r.refused_at_plan for r in results)}, "
             f"fired and entered {sum(r.fired for r in results)}, skipped by anti-chase "
             f"{sum(r.skipped for r in results)}, refused at the fire {sum(r.refused_at_fire for r in results)}, "
             f"cancelled {sum(r.cancelled for r in results)}, expired {sum(r.expired for r in results)}",
             f"  sessions with no trigger armed: {sum(1 for r in results if r.armed == 0)} of {len(results)}", "",
             "PLANNER TRADES (R on the underlying; pending = horizon not over)",
             _line("all", [t.r for t in done], [t.pnl for t in done]),
             f"  pending {sum(1 for t in trades if t.status == 'pending')}, no bars "
             f"{sum(1 for t in trades if t.status == 'no_bars')}", " by setup:"]
    for setup in planner.PLAYBOOK:
        sub = [t for t in done if t.setup == setup]
        lines.append(_line(setup, [t.r for t in sub], [t.pnl for t in sub]))
    lines.append(" by regime call:")
    for trend in sorted({t.regime for t in done}):
        sub = [t for t in done if t.regime == trend]
        lines.append(_line(trend, [t.r for t in sub], [t.pnl for t in sub]))
    lines.append(" by risk call:")
    for risk in sorted({t.risk for t in done}):
        sub = [t for t in done if t.risk == risk]
        lines.append(_line(risk, [t.r for t in sub], [t.pnl for t in sub]))
    lines.append(" contrarian (against the trend call, tagged with a reason) vs aligned:")
    for flag, name in ((True, "contrarian"), (False, "aligned")):
        sub = [t for t in done if t.contrarian is flag]
        lines.append(_line(name, [t.r for t in sub], [t.pnl for t in sub]))
    lines.append(" by instrument:")
    for inst in sorted({t.instrument for t in done}):
        sub = [t for t in done if t.instrument == inst]
        lines.append(_line(inst, [t.r for t in sub], [t.pnl for t in sub]))
    lines += ["", "THE CURRENT AI TRADER, SAME SESSIONS",
              _line("closed trades as traded (R on dollars at risk)", current["as_traded_r"], current["as_traded_pnl"]),
              _line("its taken ideas replayed on the same simulator (R on the underlying)", current["replayed_r"],
                    current["replayed_pnl"]),
              f"  its ideas proposed {current['ideas']}, taken {current['taken']}", "",
              "REGIME CALLS: " + ", ".join(f"{r.day:%m-%d} " + "/".join(f"{t or '?'}" for _, t, _ in r.regimes)
                                           for r in results)]
    return "\n".join(lines)


def current_trader(events: list[dict], days: list[date], sim: Any) -> dict:
    """The AI trader's own record over the replayed sessions: closed trades as
    traded (R on dollars at risk) and its taken ideas replayed on the same
    simulator at their own levels."""
    from lab import fund_shadow
    from lab.review_shadows import realized

    span = set(days)
    plans = {e["pid"]: e for e in events if e.get("event") == "position_opened"}
    money, risks = realized(events), rmultiple.risks(events)
    r_list, pnl_list = [], []
    for pid, plan in plans.items():
        if planner._ts(plan["at"]).astimezone(NY).date() in span and pid in money and pid in risks:
            pnl = money[pid][0]
            r_list.append(pnl / risks[pid].dollars)
            pnl_list.append(pnl)
    ideas = [g for g in fund_shadow.ideas(events, min(days)) if g.day in span]
    fund_shadow.score(ideas, sim)
    taken = [g for g in ideas if g.status == "taken" and g.r is not None]
    return dict(as_traded_r=r_list, as_traded_pnl=pnl_list, replayed_r=[g.r for g in taken],
                replayed_pnl=[g.pnl for g in taken], ideas=len(ideas),
                taken=sum(1 for g in ideas if g.status == "taken"))


def detail(results: list[DayResult]) -> str:
    out = []
    for r in results:
        out.append(f"== {r.day} regime {r.regimes} cost ${r.cost:.3f}")
        out += [f"   {n}" for n in r.notes]
    return "\n".join(out)


def save(path: Path, results: list[DayResult]) -> None:
    rows = [dict(day=str(t.day), tid=t.tid, symbol=t.symbol, instrument=t.instrument, setup=t.setup, regime=t.regime,
                 horizon=t.horizon, opened=t.opened.isoformat(), anchor=t.anchor, stop_frac=t.stop_frac,
                 target_frac=t.target_frac, contrarian=t.contrarian, risk=t.risk, status=t.status, reason=t.reason, r=t.r,
                 pnl=t.pnl) for r in results for t in r.trades]
    path.write_text(json.dumps(rows, indent=1), encoding="utf-8")


# -- the golden replay (CLAUDE.md § LLM Request-Path Changes) ----------------------------

def grade(result: DayResult) -> tuple[bool, list[str]]:
    """A replayed day passes when every plan answered with a valid regime call
    and every trigger it proposed passed the engine's validation."""
    problems = []
    if len(result.regimes) != len(PLAN_TIMES):
        problems.append(f"{len(result.regimes)} of {len(PLAN_TIMES)} plans answered")
    for label, trend, risk in result.regimes:
        if trend not in planner.TRENDS or risk not in planner.RISKS:
            problems.append(f"{label}: regime call {trend}/{risk}")
    problems += [n for n in result.notes if " refused " in n and ": " in n and "fired" not in n]
    problems += [n for n in result.notes if "model call failed" in n]
    if result.refused_at_plan and not any(" refused " in n for n in result.notes):
        problems.append(f"{result.refused_at_plan} trigger(s) refused at the plan (held, traded or over the limit)")
    return not problems, problems


def current_leaders() -> list[str]:
    """The rules-first arm's momentum leaders for a replay: TODAY's shortlist
    file (it is not kept point in time, so a past session is replayed with the
    current leaders: the replay grades the plan's shape, never its edge)."""
    import datasafety

    try:
        return rules_first.read_leaders(datasafety.production_data_dir())
    except Exception:  # noqa: BLE001 - a replay without the file has no leaders: its candidate list shows none
        return []


def live_plan(ai: Any, data: PlannerData, llm: Any, now: datetime, stocks: list[str],
              past_cases: Optional[str] = None) -> tuple[bool, str, float]:
    """The production request path - one plan pass WITH SEARCH (``llm.scan``)
    on inputs computed as of ``now`` - validated item by item, arming nothing."""
    cfg = ai.planner
    day = now.astimezone(NY).date()
    funds = list(cfg.universe_funds)
    symbols = list(dict.fromkeys(funds + stocks))
    daily = data.daily(symbols, day)
    start = datetime.combine(day, datetime.min.time(), NY).replace(hour=4)
    minutes = data.minutes(symbols, start, now, "iex")
    prices = {s: last_price_before(minutes.get(s, []), now) for s in symbols}
    rows = {s: planner.row_from_daily(s, daily.get(s, []), day, prices.get(s)) for s in symbols}
    regime = planner.regime_inputs(rows["SPY"], data.vix_rows(), day, rows.values())
    trends = {s: planner.own_trend(r) for s, r in rows.items()}
    sides = ab_arms.drawn(getattr(cfg, "arms", None), day)
    found = (rules_first.candidates(trends, funds, stocks, current_leaders())
             if sides.get("rules_first") == "on" else None)
    user = user_prompt(now, plan="premarket", regime=regime, funds=[rows[s] for s in funds if rows[s].close],
                       stocks=[rows[s] for s in stocks if rows[s].close], free_slots=ai.max_positions, search=True,
                       past_cases=past_cases, arms=sides,
                       candidates=rules_first.block(found, list(funds) + list(stocks)) if found is not None else None)
    result = llm.scan(system=system_prompt(ai, sides), user=user, tool=tool(list(ai.concentration.themes), False))
    plan = result.structured or {}
    reg = plan.get("regime") or {}
    market = planner.Market(trend=reg.get("trend"), risk=reg.get("risk"), trends=trends,
                            defensive=frozenset(cfg.defensive),
                            inverse=lambda s: (ai.leverage_factors.get(s.upper()) or 1) < 0,
                            stock_bar=planner.stock_bar(cfg, sides), funds=frozenset(cfg.universe_funds),
                            companies=frozenset(stocks) - frozenset(cfg.universe_funds),
                            candidates=rules_first.allowed(found) if found is not None else None)
    news = list(getattr(result, "sources", ()) or ())
    lines = [f"model {result.model}, {result.searches} search(es), ${float(result.cost_usd):.3f}; regime "
             f"{reg.get('trend')}/{reg.get('risk')}: {str(reg.get('reasoning'))[:300]}",
             f"news recorded: {len(news)} result(s), {sum(1 for n in news if n.get('cited'))} cited"
             + "".join(f"\n    {'*' if n.get('cited') else '-'} {n.get('title')} <{n.get('url')}>" for n in news[:6])]
    ok = result.structured is not None and reg.get("trend") in planner.TRENDS and reg.get("risk") in planner.RISKS
    armed: list[Trigger] = []
    items = plan.get("watchlist") or []
    if len(items) > cfg.max_watchlist:
        ok = False
        lines.append(f"{len(items)} triggers, over the limit of {cfg.max_watchlist}")
    for n, item in enumerate(items[: cfg.max_watchlist]):
        # "now" may be after the close: expiries are checked against the plan as if before the open
        when = planner.at(day, cfg.premarket_time) if now.astimezone(NY).hour >= 16 else now
        v = planner.validate(item, tid=f"L{n + 1}", now=when, market=market, universe=set(symbols),
                             cfg=cfg, ai=ai, outside_used=sum(1 for t in armed if t.outside_universe), armed=armed,
                             plan="premarket", reference=prices.get(str(item.get("symbol", "")).upper()))
        if v.ok:
            armed.append(v.trigger)
            lines.append(f"  armed {item.get('symbol')} {item.get('instrument')} {item.get('setup')}"
                         f"{' at ' + str(item.get('level')) if item.get('level') else ''}: {str(item.get('reasoning'))[:160]}")
        else:
            ok = False
            lines.append(f"  REFUSED {item.get('symbol')} {item.get('setup')}: {v.reason}")
    if not items:
        lines.append(f"  no trigger: {plan.get('no_trade_reason')}")
    return ok, "\n".join(lines), float(result.cost_usd)
