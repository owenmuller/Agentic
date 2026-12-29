"""The planner inside the AI trader (PLAN AHEAD, STRIKE FAST, human ruling
2026-12-02): the plan passes and the trigger watch. Off (``planner.enabled``
false) nothing here runs and the AI trader scans exactly as before.

  plan    at the pre-market time and each re-plan time: one model pass (with
          search, like a scan) writes the regime call and the watchlist from
          computed inputs; the engine validates every item (``lab.planner``)
          and arms what passes. A re-plan may cancel armed triggers, change
          their stop, target or expiry (re-checked), and add at most
          ``max_new_on_replan``.
  watch   every ``watch_seconds``: when a new one-minute bar has closed, every
          armed trigger is evaluated on today's bars by its setup's rule. A
          trigger that fires is entered through the AI trader's own path -
          validation, the one-bet cap, sizing, the contract pick, the gate -
          with NO model call. A fire older than ``stale_fire_minutes`` is a
          miss (a restart, a slow feed), never a late entry.

Everything is on the ledger, so a restart resumes the armed triggers:
``plan_pass``, ``trigger_armed``, ``trigger_refused``, ``trigger_updated``
and ``trigger_done`` (outcome fired / skipped / refused / expired /
cancelled / missed)."""
from __future__ import annotations

from datetime import date, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any, Optional

from lab import arms as ab_arms
from lab import planner, rules_first
from lab.planner import NY, Trigger
from lab.planner_data import PlannerData, intraday_figures, last_price_before
from lab.planner_prompts import system_prompt, tool, user_prompt

OPTIONS = ("call", "put")


def _leader_fields(found: Optional[list]) -> dict:
    """The day's momentum leaders on a rules-first day's plan pass (human
    ruling 2026-12-21, night, item 2): logged for the weekly report, which
    counts how often the outside-universe limit blocks one and how often the
    momentum sleeve's plan holds one. Logging only: the names are the
    shortlist's (scores and flags), which the pass already shows the model.
    Nothing on any other day, so the rows are as before."""
    if found is None:
        return {}
    return {"leaders": list(dict.fromkeys(c.symbol for c in found if c.kind == "momentum leader"))}


def _cases_fields(arm: Optional[str], ids: Optional[list[str]] = None) -> dict:
    """The past-cases A/B on a row (rulings 2026-12-10): nothing while it is
    off, so the rows are as before."""
    if arm is None:
        return {}
    return {"cases_arm": arm, **({"past_cases": ids} if ids is not None else {})}


class PlannerEngine:
    def __init__(self, trader: Any, data: Optional[PlannerData]) -> None:
        self.trader = trader
        self.data = data
        self._last_minute: Optional[datetime] = None
        self._daily_cache: dict[tuple[str, date], list[dict]] = {}
        #: the rules-first arm's momentum leaders, once read (a failed read is never kept)
        self._leaders: Optional[list[str]] = None

    @property
    def cfg(self) -> Any:
        return self.trader.config.planner

    @property
    def ledger(self) -> Any:
        return self.trader.account.ledger

    # -- the ledger's view -------------------------------------------------------
    def armed(self, day: date) -> list[Trigger]:
        """Today's armed triggers not yet done, with their latest updates."""
        out: dict[str, Trigger] = {}
        for event in self.ledger.events(["trigger_armed", "trigger_updated", "trigger_done"]):
            if datetime.fromisoformat(event["at"]).astimezone(NY).date() != day:
                continue
            kind = event["event"]
            if kind == "trigger_armed":
                out[event["tid"]] = Trigger.from_dict(event["trigger"])
            elif kind == "trigger_updated" and event["tid"] in out:
                out[event["tid"]] = Trigger.from_dict(event["trigger"])
            elif kind == "trigger_done":
                out.pop(event["tid"], None)
        return list(out.values())

    def outside_used(self, day: date) -> int:
        return sum(1 for e in self.ledger.events(["trigger_armed"])
                   if datetime.fromisoformat(e["at"]).astimezone(NY).date() == day
                   and (e.get("trigger") or {}).get("outside_universe"))

    def _next_tid(self, day: date) -> str:
        n = sum(1 for e in self.ledger.events(["trigger_armed", "trigger_refused"])
                if datetime.fromisoformat(e["at"]).astimezone(NY).date() == day)
        return f"{day:%m%d}-{n + 1}"

    def done(self, trigger: Trigger, outcome: str, detail: str = "", **extra: Any) -> None:
        self.ledger.append("trigger_done", tid=trigger.tid, symbol=trigger.symbol, setup=trigger.setup,
                           outcome=outcome, detail=detail[:400], trigger=trigger.as_dict(), **extra)
        self.trader.notes.append(f"trigger {trigger.tid} {trigger.symbol} {trigger.setup}: {outcome}"
                                 + (f" ({detail[:120]})" if detail else ""))

    # -- when ------------------------------------------------------------------------
    def schedule(self) -> list[tuple[str, str]]:
        morning = [(self.cfg.morning_time, "morning")] if self.cfg.prep_enabled else []
        return morning + [(self.cfg.premarket_time, "premarket")] + [(t, t) for t in self.cfg.replan_times]

    def plan_step(self, now: datetime, label: str) -> None:
        """The morning update (prep cycle, ruling 2026-12-04) or a plan pass. A
        morning update that arms nothing leaves the 09:21 plan as the fallback."""
        if label == "morning":
            self.morning(now)
        else:
            self.plan(now, label)

    def due(self, now: datetime) -> Optional[str]:
        """The latest plan time that has passed today and not yet run (a late
        start runs one plan, not a burst); none at or after the day's close."""
        local = now.astimezone(NY)
        session = self.trader.calendar.session(local.date())
        if session is None:
            return None
        done = self.trader.account.state.engine.setdefault("scans", {}).get(local.date().isoformat(), [])
        passed = [label for hhmm, label in self.schedule()
                  if local >= planner.at(local.date(), hhmm) and planner.at(local.date(), hhmm) < session.close]
        if not passed or passed[-1] in done:
            return None
        return passed[-1]

    # -- the plan pass -----------------------------------------------------------------
    def universe(self, day: date) -> tuple[list[str], list[str]]:
        cache = Path(self.trader.account.data_dir) / "planner_universe.json"
        stocks = self.data.liquid(day, self.cfg.liquid_stocks, self.cfg.liquid_sessions, cache=cache,
                                  max_age_days=self.cfg.universe_max_age_days)
        funds = list(self.cfg.universe_funds)
        return funds, [s for s in stocks if s not in funds]

    def plan(self, now: datetime, label: str) -> None:
        trader, ai, cfg = self.trader, self.trader.config, self.cfg
        local = now.astimezone(NY)
        day = local.date()
        trader._mark_scan(now, label)
        if self.data is None:
            trader._fault(f"plan {label}: no planner data source; nothing armed")
            return
        spent = trader.spent_today(day)
        if spent + ai.pass_cost_reserve_usd > ai.daily_spend_cap_usd:
            self.ledger.append("spend_cap", spent=spent, cap=ai.daily_spend_cap_usd, scan=label)
            trader.notes.append(f"plan {label}: spend cap reached; no pass bought")
            return
        replan = label not in ("premarket", "morning")
        try:
            funds, stocks = self.universe(day)
            regime, fund_rows, stock_rows, prices = self.inputs(now, funds, stocks, intraday=replan)
        except Exception as error:  # noqa: BLE001 - no inputs, no plan: a fault, never a guess
            trader._fault(f"plan {label}: the inputs failed ({type(error).__name__}: {str(error)[:200]}); "
                          f"nothing armed")
            return
        armed = self.armed(day)
        held = [p.symbol for p in trader.positions().values()]
        free = max(0, ai.max_positions - len(held) - len(trader.pending()))
        brief = self.brief_text()
        # option A: a re-plan matches its armed triggers; the 09:21 plan has none yet (the latest regime call)
        from lab import past_cases as _pc

        refs = []
        if replan:   # each armed trigger under the regime call it was armed under
            refs = _pc.refs_from([dict(setup=t.setup, instrument=t.instrument, direction=t.direction,
                                       regime_trend=(self._regime_of(t, day) or {}).get("trend") or "",
                                       regime_risk=(self._regime_of(t, day) or {}).get("risk") or "")
                                  for t in armed])
        cases_arm, cases_text, cases_ids = self.past_cases(day, refs, as_of=now)
        self._cases_arm = cases_arm
        sides = self.arms(day)
        found = self.candidates(sides, {r.symbol: planner.own_trend(r) for r in fund_rows + stock_rows},
                                funds, stocks)
        user = user_prompt(now, plan=label, regime=regime, funds=fund_rows, stocks=stock_rows, armed=armed,
                           held=held, traded_today=trader.traded_today(day), free_slots=free, search=True,
                           brief=brief, past_cases=cases_text, arms=sides,
                           candidates=rules_first.block(found, funds + stocks) if found is not None else None,
                           session_close=getattr(trader.calendar.session(day), "close", None))
        try:
            result = trader.llm.scan(system=system_prompt(ai, sides), user=user,
                                     tool=tool(list(ai.concentration.themes), replan))
        except Exception as error:  # noqa: BLE001 - a failed pass arms nothing
            trader._fault(f"plan {label}: the model pass failed ({type(error).__name__}: {str(error)[:200]}); "
                          f"nothing armed")
            return
        structured = result.structured or {}
        self.ledger.append(
            "plan_pass", scan=label, model=result.model, cost_usd=result.cost_usd,
            token_cost_usd=result.token_cost_usd, searches=result.searches, input_tokens=result.input_tokens,
            output_tokens=result.output_tokens, transcript_hash=result.transcript_hash,
            reported=result.structured is not None, regime_inputs=_regime_dict(regime),
            news=list(getattr(result, "sources", ()) or ()),
            regime=structured.get("regime"), watchlist=structured.get("watchlist"),
            cancel=structured.get("cancel"), update=structured.get("update"),
            no_trade_reason=structured.get("no_trade_reason"), universe=funds + stocks,
            **_cases_fields(cases_arm, cases_ids), **ab_arms.fields(sides), **_leader_fields(found))
        if result.structured is None:
            trader._fault(f"plan {label}: the model returned no plan ({result.stop_reason}); nothing armed")
            return
        trends = {r.symbol: planner.own_trend(r) for r in fund_rows + stock_rows}
        self.apply(structured, now, label, funds + stocks, prices, armed, trends=trends)

    def past_cases(self, day: date, refs: list, trend: str = "", risk: str = "", as_of: Optional[datetime] = None
                   ) -> tuple[Optional[str], Optional[str], list[str]]:
        """PAST CASES IN PLANS (rulings 2026-12-10, items 1-2; option A): the
        day's arm, the block (cases arm only) and the case ids it shows. With
        no regime given, the latest regime call on the ledger. Reference data
        never stops a plan: a failure is a carded gap and no block."""
        import datahealth
        from lab import past_cases

        cfg = self.cfg.past_cases
        arm = past_cases.arm(day, cfg.mode, cfg.share, cfg.start)
        if arm != "cases":
            return arm, None, []
        if not trend:
            trend, risk = past_cases.latest_regime(self.ledger.events(["plan_pass"]), as_of)
        try:
            text, ids = past_cases.block(Path(self.trader.account.data_dir), refs, trend=trend, risk=risk,
                                         limit=cfg.max_cases, thesis_chars=cfg.thesis_chars, as_of=as_of)
        except Exception as error:  # noqa: BLE001
            datahealth.report("AI trader past cases", f"the past cases could not be read ({type(error).__name__}); "
                                                      f"the plan runs without them")
            return arm, None, []
        return arm, text, ids

    def arms(self, day: date) -> dict[str, str]:
        """The improvement plan's A/B sides for a session day (human rulings
        2026-12-21; ``lab.arms``): each arm its own coin, shared by every pass
        of the session. Empty while no arm runs."""
        return ab_arms.drawn(getattr(self.cfg, "arms", None), day)

    def candidates(self, sides: dict, trends: dict, funds: list, stocks: list) -> Optional[list]:
        """The rules-first arm's candidates on its days (human ruling
        2026-12-21; ``lab.rules_first``); None on every other day. A shortlist
        that cannot be read is a carded gap: the day's list then holds the
        fund pullbacks and the range breaks only, never a guess."""
        if (sides or {}).get("rules_first") != "on":
            return None
        return rules_first.candidates(trends, funds, stocks, self.leaders())

    def leaders(self) -> list[str]:
        if self._leaders is not None:
            return self._leaders
        import datahealth
        import datasafety

        try:
            self._leaders = rules_first.read_leaders(datasafety.production_data_dir())
            return self._leaders
        except Exception as error:  # noqa: BLE001 - reference data never stops a plan
            datahealth.report("AI trader rules-first", f"the momentum shortlist could not be read "
                                                       f"({type(error).__name__}: {str(error)[:120]}); today's "
                                                       f"candidates carry no momentum leaders")
            return []

    def _fund(self) -> Any:
        """symbol -> is it a fund, from the broker's asset name (cached); None
        without a broker lookup."""
        adapter = getattr(self.trader.account, "adapter", None)
        lookup = getattr(adapter, "asset_name", None)
        names = getattr(type(adapter), "names_a_fund", None)
        if lookup is None or names is None:
            return None
        seen = self.__dict__.setdefault("_fund_seen", {})

        def fund(symbol: str) -> bool:
            if symbol not in seen:
                seen[symbol] = bool(names(lookup(symbol)))
            return seen[symbol]
        return fund

    def brief_text(self) -> Optional[str]:
        """The research brief feeds every plan (human ruling 2026-12-02, item 8:
        its shortlist and evidence library), whatever the A/B setting - the A/B
        ends at the switch. Reference data never stops a plan."""
        renderer = getattr(self.trader, "_brief", None)
        if renderer is None:
            return None
        try:
            return renderer().text
        except Exception as error:  # noqa: BLE001
            self.trader.notes.append(f"planner: research brief unavailable ({type(error).__name__})")
            return None

    def inputs(self, now: datetime, funds: list[str], stocks: list[str], *, intraday: bool,
               feed: str = "iex") -> tuple[planner.Regime, list[planner.Row], list[planner.Row], dict]:
        """The computed inputs as of ``now``: daily figures to the prior close,
        the price now (pre-market: the last trade before now; at a re-plan:
        today's session so far), and the regime inputs."""
        day = now.astimezone(NY).date()
        symbols = list(dict.fromkeys(funds + stocks))
        daily = self.data.daily(symbols, day)
        open_ = self.data.session_open(day)
        start = (open_ if intraday else datetime.combine(day, datetime.min.time(), NY).replace(hour=4))
        minutes = self.data.minutes(symbols, start, now, feed)
        prices: dict[str, Optional[Decimal]] = {s: last_price_before(minutes.get(s, []), now) for s in symbols}
        rows = {}
        for s in symbols:
            row = planner.row_from_daily(s, daily.get(s, []), day, prices.get(s))
            if intraday:
                row.intraday = intraday_figures(minutes.get(s, []), open_)
            rows[s] = row
        missing = [s for s in symbols if rows[s].close is None]
        if "SPY" in missing or len(missing) > len(symbols) // 2:
            raise RuntimeError(f"daily bars missing for {len(missing)} of {len(symbols)} (SPY included: "
                               f"{'SPY' in missing})")
        if missing:
            self.trader.notes.append(f"planner inputs: no daily bars for {', '.join(missing[:10])}")
        spy = rows.get("SPY") or planner.row_from_daily("SPY", self.data.daily(["SPY"], day).get("SPY", []), day,
                                                        prices.get("SPY"))
        regime = planner.regime_inputs(spy, self.data.vix_rows(), day, rows.values())
        return (regime, [rows[s] for s in funds if s in rows and rows[s].close is not None],
                [rows[s] for s in stocks if rows[s].close is not None], prices)

    def market(self, structured: dict, trends: dict, sides: Optional[dict] = None) -> planner.Market:
        """The regime rules' inputs (ruling 2026-12-02, later, item 2), and on
        the single-stock arm's days its bar (human ruling 2026-12-21)."""
        regime = structured.get("regime") or {}
        factor = getattr(self.trader, "leverage_factor", None)
        bar = (self.cfg.arms.single_stock_bar.min_confidence
               if (sides or {}).get("single_stock_bar") == "on" else None)
        return planner.Market(trend=regime.get("trend"), risk=regime.get("risk"), trends=dict(trends),
                              defensive=frozenset(self.cfg.defensive),
                              inverse=(lambda s: factor(s, "etf") < 0) if factor is not None else None,
                              stock_bar=bar, funds=frozenset(self.cfg.universe_funds),
                              fund=self._fund() if bar is not None else None,
                              candidates=self._allowed(sides, trends))

    def _allowed(self, sides: Optional[dict], trends: dict) -> Optional[frozenset]:
        """The rules-first arm's allowed keys for the rules, from the same
        inputs as the list the plan was shown (the day's own trends)."""
        if (sides or {}).get("rules_first") != "on":
            return None
        funds = list(self.cfg.universe_funds)
        return rules_first.allowed(rules_first.candidates(trends, funds, [s for s in trends if s not in funds],
                                                          self.leaders()))

    def apply(self, structured: dict, now: datetime, label: str, universe: list[str], prices: dict,
              armed: list[Trigger], trends: Optional[dict] = None) -> list[Trigger]:
        """Cancels, updates and new triggers from a plan; returns the newly armed."""
        trader, ai, cfg = self.trader, self.trader.config, self.cfg
        day = now.astimezone(NY).date()
        trend = (structured.get("regime") or {}).get("trend")
        sides = self.arms(day)
        market = self.market(structured, trends or {}, sides)
        replan = label not in ("premarket", "morning")
        by_id = {t.tid: t for t in armed}
        for tid in structured.get("cancel") or []:
            if tid in by_id:
                self.done(by_id.pop(tid), "cancelled", f"cancelled by the {label} re-plan")
        for change in structured.get("update") or []:
            current = by_id.get(str(change.get("id")))
            if current is None:
                continue
            item = dict(current.as_dict())
            item.update({k: change[k] for k in ("stop_pct", "target_pct", "expires") if change.get(k) is not None})
            verdict = planner.validate(item, tid=current.tid, now=now, market=market,
                                       universe=set(universe) | {current.symbol}, cfg=cfg, ai=ai,
                                       outside_used=0, armed=[t for t in by_id.values() if t.tid != current.tid],
                                       plan=current.plan, reference=current.reference)
            if verdict.ok:
                verdict.trigger.armed_at = current.armed_at
                by_id[current.tid] = verdict.trigger
                self.ledger.append("trigger_updated", tid=current.tid, plan=label, change=change,
                                   trigger=verdict.trigger.as_dict())
            else:
                self.ledger.append("trigger_update_refused", tid=current.tid, plan=label, change=change,
                                   reason=verdict.reason)
        limit = cfg.max_new_on_replan if replan else cfg.max_watchlist
        items = list(structured.get("watchlist") or [])
        new: list[Trigger] = []
        outside = self.outside_used(day)
        fresh = 0
        for item in items:
            kept = planner.relisted(item, list(by_id.values()))
            if kept is not None:
                # listed again at a re-plan: kept as it is, never a second trigger
                self.ledger.append("trigger_kept", tid=kept.tid, plan=label, item=item)
                continue
            tid = self._next_tid(day)
            index, fresh = fresh, fresh + 1
            if index >= limit:
                self.ledger.append("trigger_refused", tid=tid, plan=label, item=item,
                                   reason=f"over the plan's limit of {limit} new trigger(s)")
                continue
            symbol = str(item.get("symbol", "")).upper().strip()
            # where it came from (ruling 2026-12-04, item 5): the morning sets it per item
            item = dict(item, origin=item.get("origin") or ("intraday_replan" if replan else label))
            if symbol in trader.traded_today(day) or symbol in {p.symbol for p in trader.positions().values()}:
                self.ledger.append("trigger_refused", tid=tid, plan=label, item=item,
                                   reason=f"{symbol} is held or already traded today")
                continue
            # a different setup on an armed symbol and direction replaces it at a re-plan
            old = planner.replaces(item, list(by_id.values())) if replan else None
            verdict = planner.validate(item, tid=tid, now=now, market=market, universe=set(universe), cfg=cfg,
                                       ai=ai, outside_used=outside,
                                       armed=[t for t in by_id.values() if old is None or t.tid != old.tid],
                                       plan=label, reference=prices.get(symbol))
            if not verdict.ok:
                self.ledger.append("trigger_refused", tid=tid, plan=label, item=item, reason=verdict.reason,
                                   **ab_arms.fields(sides))
                continue
            if verdict.trigger.instrument in OPTIONS:
                # one contract against the premium budget, at arming (human ruling 2026-12-07, item 2)
                armable, why = self.affordable(
                    verdict.trigger, item, now=now, label=label, market=market, universe=set(universe),
                    outside_used=outside, armed=[t for t in by_id.values() if old is None or t.tid != old.tid],
                    reference=prices.get(symbol))
                if armable is None:
                    self.ledger.append("trigger_refused", tid=tid, plan=label, item=item, reason=why)
                    continue
                verdict.trigger = armable
            if old is not None:
                self.done(by_id.pop(old.tid), "cancelled", f"replaced by {tid} ({verdict.trigger.setup}) at the "
                                                           f"{label} re-plan")
            trigger = verdict.trigger
            if trigger.outside_universe:
                outside += 1
            by_id[tid] = trigger
            new.append(trigger)
            self.ledger.append("trigger_armed", tid=tid, plan=label, regime=structured.get("regime"),
                               trigger=trigger.as_dict(), **_cases_fields(getattr(self, "_cases_arm", None)),
                               **ab_arms.fields(sides))
        trader.notes.append(f"plan {label}: regime {trend}/{(structured.get('regime') or {}).get('risk')}; "
                            f"armed {[t.symbol + ' ' + t.setup for t in new] or 'none'}")
        return new

    def affordable(self, trigger: Trigger, item: dict, *, now: datetime, label: str, market: planner.Market,
                   universe: set[str], outside_used: int, armed: list[Trigger],
                   reference: Optional[Decimal]) -> tuple[Optional[Trigger], str]:
        """An option trigger's one contract against the premium budget at
        arming (human ruling 2026-12-07, item 2). In order: the contract the
        fire would pick fits, armed as it is; else the nearest strike, then
        expiry, that fits inside the same floors and DTE window (the fire picks
        by the same rule); else, a call only, the stock, if it passes every
        planner rule as a stock; else refused here with the reason. Every
        check is one ``option_affordability`` row. With no chain to read the
        trigger is armed unchecked and carded: the fire still refuses a
        contract over the budget, so this adds no risk."""
        import datahealth
        from decimal import ROUND_DOWN

        from lab import contract_log
        from lab.ai_trader import CENTS, contract_cost, record_contract_check, select_contract

        trader, ai = self.trader, self.trader.config
        day = now.astimezone(NY).date()
        right = trigger.instrument
        buffer = ai.limit_buffer
        row = dict(tid=trigger.tid, symbol=trigger.symbol, instrument=right, horizon=trigger.horizon, plan=label,
                   origin=trigger.origin or None)

        def log(outcome: str, **extra: Any) -> None:
            self.ledger.append("option_affordability", outcome=outcome, **row, **extra)

        try:
            trader.rebuild_gate(day)
            budget = (trader.gate.state.nav * ai.risk_fraction).quantize(CENTS, rounding=ROUND_DOWN)
            # the same window the fire will use (the same-day window in trading days, ruling 2026-12-29)
            window = contract_log.expiry_window(trigger.horizon, day, ai.options, trader.calendar)
            chain = trader.chain.chain_for(trigger.symbol, min_expiry=window[0], max_expiry=window[1])
        except Exception as error:  # noqa: BLE001 - unchecked, never refused on a failed read
            log("unchecked", detail=f"{type(error).__name__}: {str(error)[:200]}")
            datahealth.report("AI trader planner", f"{trigger.tid} {trigger.symbol} {right}: the premium check at "
                                                   f"arming could not run ({type(error).__name__}); armed unchecked")
            return trigger, ""
        row["budget"] = str(budget)
        native, why = select_contract(chain, right, day, ai.options)
        check = dict(symbol=trigger.symbol, right=right, horizon=trigger.horizon, chain=chain, window=window,
                     tid=trigger.tid)
        record_contract_check(trader.account.ledger, ai, "arming", pick=native, why=why, **check)
        if native is None:
            # no contract clears the floors now (or no chain): the fire re-checks the pick and the budget
            log("unchecked", detail=why)
            datahealth.report("AI trader planner", f"{trigger.tid} {trigger.symbol} {right}: no contract to price "
                                                   f"at arming ({why}); armed unchecked, the fire re-checks")
            return trigger, ""
        native_cost = contract_cost(native, buffer)
        row.update(native=native.occ_symbol, native_cost=str(native_cost))
        if native_cost <= budget:
            log("fits")
            return trigger, ""
        alternative, alt_why = select_contract(chain, right, day, ai.options, budget=budget, buffer=buffer)
        record_contract_check(trader.account.ledger, ai, "arming_budget", pick=alternative, why=alt_why,
                              budget=budget, **check)
        if alternative is not None:
            log("alternative", contract=alternative.occ_symbol, cost=str(contract_cost(alternative, buffer)),
                strike=str(alternative.strike), expiry=alternative.expiration.isoformat(),
                delta=str(alternative.delta))
            return trigger, ""
        reason = (f"premium at arming: one {native.occ_symbol} costs {native_cost}, above the {budget} premium "
                  f"budget, and {alt_why}")
        if right == "call":
            as_stock = dict(item, instrument="etf" if trigger.symbol in self.cfg.universe_funds else "stock")
            verdict = planner.validate(as_stock, tid=trigger.tid, now=now, market=market, universe=universe,
                                       cfg=self.cfg, ai=ai, outside_used=outside_used, armed=armed, plan=label,
                                       reference=reference)
            if verdict.ok:
                verdict.trigger.expressed_as = "stock_for_call"
                log("stock", detail=reason, as_instrument=verdict.trigger.instrument)
                return verdict.trigger, ""
            reason += f"; as {as_stock['instrument']}: {verdict.reason}"
        else:
            reason += "; a put has no stock expression (no short sales)"
        log("refused", detail=reason)
        return None, reason

    # -- the morning update (the overnight prep cycle, ruling 2026-12-04) -----------------
    def morning(self, now: datetime) -> bool:
        """Read last evening's draft, the overnight watch and the pre-market
        prices; one model pass (with search) finalizes the plan; the engine
        validates and arms it. False (the 09:21 plan then runs as the
        fallback) when there is no draft, no data or no answer."""
        import datahealth
        import datasafety
        from lab import planner_prep as prep
        from lab.prep_cycle import PrepCycle

        trader, ai, cfg = self.trader, self.trader.config, self.cfg
        day = now.astimezone(NY).date()
        trader._mark_scan(now, "morning")
        if self.data is None:
            trader._fault("morning update: no planner data source; the 09:21 plan runs instead")
            return False
        directory = datasafety.lab_production_dir(prep.PREP_ACCOUNT)
        draft = prep.load_draft(directory, day)
        if draft is None:
            datahealth.report("AI trader overnight prep", f"no evening draft for {day}: the 09:21 plan runs instead")
            trader.notes.append(f"morning update: no draft for {day}; the 09:21 plan runs instead")
            return False
        spent = trader.spent_today(day)
        if spent + ai.pass_cost_reserve_usd > ai.daily_spend_cap_usd:
            self.ledger.append("spend_cap", spent=spent, cap=ai.daily_spend_cap_usd, scan="morning")
            return False
        try:
            funds, stocks = self.universe(day)
            regime, fund_rows, stock_rows, prices = self.inputs(now, funds, stocks, intraday=False)
            cycle = PrepCycle(ai, self.data, trader.llm, trader.calendar, directory, ai_events=lambda: [])
            watch = cycle.watch(now, day, feed="iex", draft=draft, universe=(funds, stocks))
        except Exception as error:  # noqa: BLE001 - no inputs: the fallback plan, never a guess
            trader._fault(f"morning update: the inputs failed ({type(error).__name__}: {str(error)[:200]}); "
                          f"the 09:21 plan runs instead")
            return False
        rows = {r.symbol: r for r in fund_rows + stock_rows}
        drafted = sorted({sc["symbol"] for sc in draft.get("scenarios") or []})
        sources = self.premarket_fallback(now, rows, drafted)
        live = {s: prep.branch_of(rows[s].gap, cfg.gap_band) if s in rows else None for s in drafted}
        unknown = sorted(s for s in drafted if live[s] is None)
        if unknown:
            datahealth.report("AI trader overnight prep",
                              f"no pre-market trade on IEX or SIP for {', '.join(unknown)} by {now.astimezone(NY):%H:%M} "
                              f"ET: branch unknown; the morning update arms none of their scenarios")
        flags = dict(watch.flags)
        held = [p.symbol for p in trader.positions().values()]
        # option A: the morning update matches the draft's scenarios, under the draft's regime call
        from lab import past_cases as _pc

        outlook = draft.get("outlook") or {}
        cases_arm, cases_text, cases_ids = self.past_cases(
            day, _pc.refs_from(draft.get("scenarios") or [], str(outlook.get("trend") or ""),
                               str(outlook.get("risk") or "")),
            str(outlook.get("trend") or ""), str(outlook.get("risk") or ""), as_of=now)
        self._cases_arm = cases_arm
        sides = self.arms(day)
        found = self.candidates(sides, {r.symbol: planner.own_trend(r) for r in fund_rows + stock_rows},
                                funds, stocks)
        body = user_prompt(now, plan="MORNING UPDATE (final plan)", regime=regime, funds=fund_rows, stocks=stock_rows,
                           held=held, traded_today=trader.traded_today(day),
                           free_slots=max(0, ai.max_positions - len(held) - len(trader.pending())), search=True,
                           brief=self.brief_text(), past_cases=cases_text, arms=sides,
                           candidates=rules_first.block(found, funds + stocks) if found is not None else None,
                           session_close=getattr(trader.calendar.session(day), "close", None))
        user = "\n".join(["LAST EVENING'S DRAFT", *prep.draft_lines(draft, live, flags), "",
                          "OVERNIGHT WATCH (computed)", *[f"- {line}" for line in watch.lines()], "", body])
        try:
            result = trader.llm.scan(system=prep.morning_system(ai, sides), user=user,
                                     tool=prep.morning_tool(list(ai.concentration.themes)))
        except Exception as error:  # noqa: BLE001
            trader._fault(f"morning update: the model pass failed ({type(error).__name__}: {str(error)[:200]}); "
                          f"the 09:21 plan runs instead")
            return False
        structured = result.structured or {}
        scenarios = {s["id"]: s for s in draft.get("scenarios") or []}
        items = [dict(item, origin=prep.origin_of(item, scenarios)) for item in structured.get("watchlist") or []]
        self.ledger.append(
            "plan_pass", scan="morning", model=result.model, cost_usd=result.cost_usd,
            token_cost_usd=result.token_cost_usd, searches=result.searches, input_tokens=result.input_tokens,
            output_tokens=result.output_tokens, transcript_hash=result.transcript_hash,
            reported=result.structured is not None, regime_inputs=_regime_dict(regime),
            news=list(getattr(result, "sources", ()) or ()),
            regime=structured.get("regime"), watchlist=items, no_trade_reason=structured.get("no_trade_reason"),
            universe=funds + stocks, draft_for=draft.get("for_session"), live_branches=live,
            branch_sources=sources, branch_unknown=unknown, watch=watch.as_dict(),
            **_cases_fields(cases_arm, cases_ids), **ab_arms.fields(sides), **_leader_fields(found))
        if result.structured is None:
            trader._fault(f"morning update: the model returned no plan ({result.stop_reason}); "
                          f"the 09:21 plan runs instead")
            return False
        items = self.without_unknown_branches(items, unknown, day)
        trends = {r.symbol: planner.own_trend(r) for r in fund_rows + stock_rows}
        self.apply(dict(structured, watchlist=items), now, "morning", funds + stocks, prices, self.armed(day),
                   trends=trends)
        trader._mark_scan(now, "premarket")      # the 09:21 fallback is not needed
        return True

    def without_unknown_branches(self, items: list[dict], unknown: list[str], day: date) -> list[dict]:
        """Branch unknown (human ruling 2026-12-07, item 1): nothing on that
        instrument is armed by the morning update, neither its drafted
        scenarios nor a trigger the morning adds on it (the reading that arms
        less; every drafted scenario hangs on a branch). A re-plan after the
        open may arm it. Each refusal is a ``trigger_refused`` row."""
        kept = []
        for item in items:
            symbol = str(item.get("symbol", "")).upper().strip()
            if symbol in unknown:
                self.ledger.append("trigger_refused", tid=self._next_tid(day), plan="morning", item=item,
                                   reason=f"pre-market branch unknown for {symbol} (no pre-market trade on IEX or "
                                          f"SIP): its gap-dependent scenarios are not armed this morning")
            else:
                kept.append(item)
        return kept

    def premarket_fallback(self, now: datetime, rows: dict, symbols: list[str]) -> dict[str, str]:
        """The pre-market price behind each drafted instrument's live branch
        (human ruling 2026-12-07, item 1): IEX first (the inputs already read
        it); where IEX has no pre-market trade, SIP's pre-market minute bars
        (the free feed ends 16 minutes ago, so its last trade is that old);
        else none, and the branch is unknown. Sets ``row.gap`` in place and
        returns the source per symbol."""
        import datahealth

        sources: dict[str, str] = {}
        need = []
        for s in symbols:
            row = rows.get(s)
            if row is None or row.close is None:
                sources[s] = "no daily bars"
            elif row.gap is not None:
                sources[s] = "iex"
            else:
                need.append(s)
        if not need:
            return sources
        start = datetime.combine(now.astimezone(NY).date(), datetime.min.time(), NY).replace(hour=4)
        try:
            minutes = self.data.minutes(need, start, now, "sip")
        except Exception as error:  # noqa: BLE001 - a failed read leaves the branch unknown, carded
            datahealth.report("AI trader overnight prep", f"SIP pre-market bars for {', '.join(need)} failed "
                                                          f"({type(error).__name__}); their branch is unknown")
            minutes = {}
        for s in need:
            price = last_price_before(minutes.get(s, []), now)
            if price is not None and rows[s].close:
                rows[s].gap = price / rows[s].close - 1
                sources[s] = "sip"
            else:
                sources[s] = "none"
        return sources

    # -- the watch -------------------------------------------------------------------
    def watch(self, now: datetime) -> None:
        """Once per newly closed minute: expire, evaluate, fire."""
        trader = self.trader
        local = now.astimezone(NY)
        day = local.date()
        session = trader.calendar.session(day)
        if session is None or self.data is None or now < session.open:
            return
        minute = now.replace(second=0, microsecond=0)
        if minute == self._last_minute:
            return
        self._last_minute = minute
        armed = self.armed(day)
        live = []
        for trigger in armed:
            if now >= planner.at(day, trigger.expires) or now >= session.close:
                self.done(trigger, "expired", f"not fired by {trigger.expires} ET")
            else:
                live.append(trigger)
        if not live:
            return
        symbols = sorted({t.symbol for t in live})
        bars = self.data.minutes(symbols, session.open, now, "iex")
        daily = self._daily(symbols, day)
        trader._options_this_scan = 0   # at most the scan's option count per minute's fires
        for trigger in live:
            try:
                s = self.data.session(trigger.symbol, day, bars.get(trigger.symbol, []), daily.get(trigger.symbol, []),
                                      history_feed="iex", or_minutes=trader.config.day_trader.opening_range_minutes)
                fire = planner.evaluate(trigger, s, self.cfg, since=datetime.fromisoformat(trigger.armed_at),
                                        until=now + timedelta(seconds=1))
                if fire is None:
                    continue
                if now - fire.at > timedelta(minutes=self.cfg.stale_fire_minutes):
                    self.done(trigger, "missed", f"fired on the {fire.at.astimezone(NY):%H:%M} bar, seen at "
                                                 f"{local:%H:%M:%S}: never entered late",
                              fire=_fire_dict(fire))
                    continue
                if fire.skipped:
                    self.done(trigger, "skipped", fire.skipped, fire=_fire_dict(fire))
                    continue
                self.fire(trigger, fire, now)
            except Exception as error:  # noqa: BLE001 - one trigger's failure must not stop the others
                trader._fault(f"trigger {trigger.tid} {trigger.symbol}: {type(error).__name__}: {str(error)[:200]}")

    def _daily(self, symbols: list[str], day: date) -> dict[str, list[dict]]:
        missing = [s for s in symbols if (s, day) not in self._daily_cache]
        if missing:
            fetched = self.data.daily(missing, day)
            for s in missing:
                self._daily_cache[(s, day)] = fetched.get(s, [])
        return {s: self._daily_cache[(s, day)] for s in symbols}

    def fire(self, trigger: Trigger, fire: planner.Fire, now: datetime) -> Optional[str]:
        """Enter a fired trigger through the AI trader's own path."""
        trader = self.trader
        day = now.astimezone(NY).date()
        trader.rebuild_gate(day)
        gate = getattr(trader, "gate", None)
        halted = getattr(trader.account, "halted", lambda: False)()
        if (gate is not None and gate.kill_switch_tripped) or halted:
            # the scan's own rule (entries closed): a tripped switch or a halt enters nothing
            self.done(trigger, "refused", "the kill switch or an operator halt stopped new entries",
                      fire=_fire_dict(fire))
            return None
        idea = dict(symbol=trigger.symbol, instrument=trigger.instrument, horizon=trigger.horizon,
                    stop_pct=str(trigger.stop_pct), target_pct=str(trigger.target_pct), confidence=trigger.confidence,
                    thesis=trigger.reasoning, catalyst=trigger.catalyst, source=f"planner {trigger.plan}",
                    invalidation=trigger.invalidation, theme=trigger.theme, setup=trigger.setup)
        held = list(trader.positions().values())
        waiting = list(trader.pending().values())
        taken = [p.symbol for p in held] + trader.traded_today(day)
        verdict = trader.validate(idea, now, taken, slots=trader.config.max_positions - len(held) - len(waiting))
        if verdict.ok:
            held_keys: dict = {}
            for position in held:
                for key in trader.concentration_keys(position.symbol, position.theme):
                    held_keys.setdefault(key, position.symbol)
            keys = trader.concentration_keys(trigger.symbol, trigger.theme)
            verdict = trader.concentration(idea, keys, held_keys, {})
        if not verdict.ok:
            self.done(trigger, "refused", verdict.reason, fire=_fire_dict(fire))
            return None
        trader._arm = None
        trader._scan_context = {}
        trader._opened_pids, trader._placed = {}, set()
        regime = self._regime_of(trigger, day)
        trader._planner_tags = dict(entry_mode="trigger", trigger_id=trigger.tid, plan=trigger.plan,
                                    regime_trend=regime.get("trend"), regime_risk=regime.get("risk"),
                                    trigger_level=str(fire.level), trigger_at=fire.at.isoformat(),
                                    trigger_price=str(fire.price), trigger_detail=fire.detail,
                                    contrarian=trigger.contrarian, contrarian_reason=trigger.contrarian_reason,
                                    origin=trigger.origin or None, expressed_as=trigger.expressed_as or None,
                                    **ab_arms.fields(self.arms(day)))
        try:
            opened = trader._enter(idea, now, f"trigger {trigger.tid}")
        finally:
            trader._planner_tags = {}
        self.done(trigger, "fired" if opened else "refused",
                  "entered" if opened else "the entry was refused or unfilled (see the ledger)",
                  fire=_fire_dict(fire), pid=trader._opened_pids.get(trigger.symbol))
        return opened

    def _regime_of(self, trigger: Trigger, day: date) -> dict:
        for event in reversed(self.ledger.events(["trigger_armed"])):
            if event.get("tid") == trigger.tid:
                return event.get("regime") or {}
        return {}


def _fire_dict(fire: planner.Fire) -> dict:
    return dict(at=fire.at.isoformat(), price=str(fire.price), level=str(fire.level), skipped=fire.skipped,
                detail=fire.detail)


def _regime_dict(regime: planner.Regime) -> dict:
    return {k: (str(v) if v is not None and not isinstance(v, int) else v) for k, v in regime.__dict__.items()}
