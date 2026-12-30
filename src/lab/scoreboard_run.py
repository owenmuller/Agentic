"""The scoreboard's inputs and board, shared by the Friday scoreboard command
(``python -m lab scoreboard``) and the dashboard's feed (human ruling
2026-12-09, the dashboard), so the two can never compute a number two ways.

Read-only: the ledgers as files, Alpaca daily bars and the main book's
portfolio history (the scoreboard's existing sources), the broker's asset
names. It writes nothing.
"""
from __future__ import annotations

import json
import sys
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable, Optional

import datahealth
import datasafety
from lab.config import LabConfig

LIVE = "live-mirror"


def read_ledger(path: Path) -> list[dict]:
    try:
        return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    except FileNotFoundError:
        return []


def date_from(text: str) -> date:
    return date.fromisoformat(text[:10])


def calendar(api_key: str, api_secret: str, source: str):
    """The exchange calendar from Alpaca's paper trading API (sweep
    2026-11-10): holidays and early closes for every session rule."""
    from execution import PAPER_BASE_URL
    from execution.market_calendar import MarketCalendar, alpaca_fetch

    return MarketCalendar(alpaca_fetch(PAPER_BASE_URL, api_key, api_secret),
                          lambda: datetime.now(timezone.utc), source=source)


@dataclass
class Inputs:
    """Everything the board is built from, as fetched."""
    config: Any
    today: date
    ladder_events: list[dict]
    ai_events: list[dict]
    exec_lines: list[dict]
    spy: dict[date, float]
    spmo: dict[date, float]
    main_equity: dict[date, float]
    momentum: dict[date, float]
    fund: Optional[Callable[[str], bool]] = None
    extra: dict = field(default_factory=dict)


def inputs(config: Optional[LabConfig] = None, *, asset_name: Optional[Callable[[str], Optional[str]]] = None) -> Inputs:
    """Fetch the board's inputs exactly as the Friday scoreboard does.
    ``asset_name`` replaces the broker's asset-name lookup (the dashboard's
    feed passes a cached one); None opens the main adapter for it."""
    from execution import AlpacaAdapter, AlpacaDailyBars
    from execution.market_data import UnservedSymbols
    from lab import scoreboard as board_mod
    from lab.ai_trader import NY

    config = config or LabConfig.load()

    def events(name: str) -> list[dict]:
        return board_mod.read_jsonl(datasafety.lab_production_dir(name) / "ledger.jsonl")

    ladder_events = events("ladder")
    ai_events = events("ai-trader") if "ai-trader" in config.accounts else []
    main_data = datasafety.production_data_dir()
    exec_lines = board_mod.read_jsonl(main_data / "execution_test_daily.jsonl") if main_data else []
    today = datetime.now(timezone.utc).astimezone(NY).date()
    stamps = [e["at"] for e in ladder_events + ai_events if e.get("event") == "snapshot"]
    start = min([datetime.fromisoformat(s).astimezone(NY).date() for s in stamps]
                + [date_from(line["day"]) for line in exec_lines] + [today]) - timedelta(days=7)
    spy: dict = {}
    for bar in AlpacaDailyBars(unserved=UnservedSymbols()).bars(
            # two weeks earlier, so a close sits on or before every row's first day
            "SPY", datetime.combine(start - timedelta(days=14), datetime.min.time(), timezone.utc),
            datetime.now(timezone.utc)):
        spy[date_from(str(bar["t"])[:10])] = float(bar["c"])
    # the control beside the AI trader (ruling 2026-10-15, item 4): the main
    # book's momentum sleeve (its daily line) and SPMO
    momentum = board_mod.momentum_series(
        board_mod.read_jsonl(main_data / "momentum" / "daily.jsonl") if main_data else [])
    spmo: dict = {}
    try:
        for bar in AlpacaDailyBars(unserved=UnservedSymbols()).bars(
                "SPMO", datetime.combine(start - timedelta(days=14), datetime.min.time(), timezone.utc),
                datetime.now(timezone.utc)):
            spmo[date_from(str(bar["t"])[:10])] = float(bar["c"])
    except Exception as error:  # noqa: BLE001 - the SPMO column is optional on the board
        print(f"(SPMO closes unavailable: {error})", file=sys.stderr)
    main_equity: dict = {}
    try:
        with AlpacaAdapter() as main:
            history = main.portfolio_history(start.isoformat())
        for stamp, equity in zip(history.get("timestamp") or [], history.get("equity") or []):
            if equity:
                main_equity[datetime.fromtimestamp(int(stamp), timezone.utc).astimezone(NY).date()] = float(equity)
    except Exception as error:  # noqa: BLE001 - the main line is optional on the board
        print(f"(main book history unavailable: {error})", file=sys.stderr)
        datahealth.report("lab scoreboard", f"the main book's history is unavailable ({type(error).__name__}); "
                                            f"its row reads n/a")
    out = Inputs(config, today, ladder_events, ai_events, exec_lines, spy, spmo, dict(sorted(main_equity.items())),
                 momentum, extra={"start": start})
    # an option on a fund is a market bet, not a stock pick (ruling 2026-11-04,
    # item 7): the broker's asset name decides, read-only
    if asset_name is not None:
        out.fund = board_mod.fund_lookup(asset_name)
    else:
        broker = AlpacaAdapter()
        out.extra["broker"] = broker
        out.fund = board_mod.fund_lookup(broker.asset_name)
    return out


def _plan_holder() -> Callable[[date], Optional[set]]:
    """day -> the names in the momentum sleeve's plan for that month (the
    main book's ``plan-YYYY-MM.json``, read as a file), None when it cannot be
    read. For the weekly report's count of momentum leaders the sleeve already
    holds (human ruling 2026-12-21, night, item 2); my reading: "held" is the
    month's plan, not the broker's positions. Never an input to the AI
    trader, which may not see the control's holdings (ruling 2026-10-15)."""
    main_data = datasafety.production_data_dir()
    cache: dict[str, Optional[set]] = {}

    def held(day: date) -> Optional[set]:
        month = f"{day:%Y-%m}"
        if month not in cache:
            try:
                plan = json.loads((main_data / "momentum" / f"plan-{month}.json").read_text(encoding="utf-8"))
                cache[month] = {str(t.get("symbol", "")).upper() for t in plan.get("targets") or []}
            except (OSError, ValueError, AttributeError, TypeError):
                cache[month] = None
        return cache[month]
    return held


def _bar_shadow(src: Inputs, b: Any, known: Optional[dict]) -> None:
    """The single-stock bar's turned-away ideas, replayed on one-minute SIP
    bars (``lab.bar_shadow``). Builds a data client only when an idea is still
    to grade."""
    import os

    from lab import bar_shadow

    config = src.config
    drafts = []
    for path in sorted(datasafety.lab_production_dir("ai-prep").glob("draft-*.json")):
        try:
            drafts.append(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue                     # the plan-refusal section cards an unreadable draft
    found = bar_shadow.collect(src.ai_events, drafts)
    bar_days = any(isinstance(e.get("arms"), dict) and e["arms"].get("single_stock_bar") == "on"
                   for e in src.ai_events if e.get("event") == "plan_pass")
    if not found and not bar_days:
        return
    now = datetime.now(timezone.utc)
    today = now.astimezone(bar_shadow.NY).date().isoformat()
    known = known or {}
    todo = [k for k in found if not (known.get(k, {}).get("status") in bar_shadow.FINAL
                                     or known.get(k, {}).get("tried") == today)]
    if not todo:
        rows = [dict(known[k]) for k in sorted(found)]
    else:
        import httpx

        from execution.market_data import DATA_BASE_URL, AlpacaMinuteBars
        from lab import review_shadows as shadows
        from lab.planner_data import PlannerData

        key, secret = os.environ.get("ALPACA_API_KEY", ""), os.environ.get("ALPACA_API_SECRET", "")
        cal = calendar(key, secret, "scoreboard calendar")
        client = httpx.Client(base_url=DATA_BASE_URL, timeout=30.0,
                              headers={"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret})
        minute = AlpacaMinuteBars()
        try:
            data = PlannerData(client, calendar=cal)
            sim = shadows.Simulator(lambda symbol, a, z: minute.bars(symbol, a, z, "sip"), cal,
                                    intraday_close=config.ai_trader.intraday_close,
                                    horizon_sessions=dict(config.ai_trader.horizon_sessions), now=now,
                                    report=datahealth.report)

            def session_for(symbol: str, day: date):
                session = cal.session(day)
                if session is None or now < session.close + bar_shadow.SIP_DELAY:
                    return None
                bars = data.minutes([symbol], session.open, session.close, "sip").get(symbol, [])
                daily = data.daily([symbol], day).get(symbol, [])
                return data.session(symbol, day, bars, daily, history_feed="sip",
                                    or_minutes=config.ai_trader.day_trader.opening_range_minutes)

            rows = bar_shadow.grade(found, session_for=session_for, sim=sim, cfg=config.ai_trader.planner,
                                    ai=config.ai_trader, now=now, gap_band=config.ai_trader.planner.gap_band,
                                    known=known, report=datahealth.report)
        finally:
            minute.close()
            client.close()
    summary = bar_shadow.summary(rows)
    b.bar_lines, b.bar_card = bar_shadow.lines(summary), bar_shadow.words(summary)
    src.extra["bar_shadow"] = bar_shadow.as_dict(summary, rows)


def board(src: Inputs, *, chase: bool = True, bar_known: Optional[dict] = None):
    """The Friday board from ``src``: the rows, then the sections the
    command adds (the chase shadow when ``chase``, the goals, the live
    mirror's twins, the planner's refusals). ``bar_known``: the paper grades
    of the single-stock bar's turned-away ideas a caller has kept, by key
    (the dashboard's feed); None with ``chase`` off leaves that section out."""
    from lab import scoreboard as board_mod

    config, today, ai_events = src.config, src.today, src.ai_events
    try:
        b = board_mod.build(
            ladder_events=src.ladder_events, ai_events=ai_events, exec_lines=src.exec_lines, spy=src.spy,
            main_equity=src.main_equity,
            rung_labels={rung.name: rung.label for rung in config.ladder.rungs},
            stop_floor=float(config.ai_trader.min_stop_fraction) if config.ai_trader else None,
            leverage_table=dict(config.ai_trader.leverage_factors) if config.ai_trader else None,
            momentum=src.momentum, spmo=dict(sorted(src.spmo.items())),
            fund=src.fund,
            regime_start=config.ai_trader.day_trader.regime_start if config.ai_trader else None,
            planner_start=(config.ai_trader.planner.regime_start
                           if config.ai_trader and config.ai_trader.planner.enabled else None),
        )
        if chase and src.fund is not None:
            # funds against single names, as traded, before and from the planner's start (human
            # ruling 2026-12-30, item 5; in place of the retired fund book): report only. Here,
            # while the broker is open, since the asset name decides what is a fund. The Friday
            # command only: the dashboard's five-minute feed is spared the bootstrap
            try:
                from lab import fund_shadow

                b.funds_lines, b.funds_card = fund_shadow.friday(ai_events, src.fund)
            except Exception as error:  # noqa: BLE001 - a report line; the board still goes
                datahealth.report("lab scoreboard", f"the funds-against-single-names line failed "
                                                    f"({type(error).__name__}: {error}); the card goes without it")
    finally:
        broker = src.extra.pop("broker", None)
        if broker is not None:
            broker.close()
    if chase and any(e.get("event") in ("anti_chase", "pullback_placed") for e in ai_events):
        # the chase shadow (ruling 2026-11-16, item 5): what chasing would have done
        import os

        from execution.market_data import AlpacaMinuteBars
        from lab import review_shadows as shadows

        minute = AlpacaMinuteBars()
        try:
            cal = calendar(os.environ.get("ALPACA_API_KEY", ""), os.environ.get("ALPACA_API_SECRET", ""),
                           "scoreboard calendar")
            sim = shadows.Simulator(lambda symbol, a, b: minute.bars(symbol, a, b, "sip"), cal,
                                    intraday_close=config.ai_trader.intraday_close,
                                    horizon_sessions=dict(config.ai_trader.horizon_sessions),
                                    now=datetime.now(timezone.utc), report=datahealth.report)
            b.day_lines = (b.day_lines or ["STOP CHASING (ruling 2026-11-16)"]) + shadows.chase(ai_events, sim)
        finally:
            minute.close()
    # the goals scorecard (human ruling 2026-12-08, part 2): the human's card only
    try:
        scorecards = goal_scorecards(config, ai_events, [("month to date", today.replace(day=1), today),
                                                         ("3 months", None, today)])
        b.goal_lines = [line for card in scorecards for line in card.lines()]
        b.goal_cards = [(card.label, card.short()) for card in scorecards]
        src.extra["goal_scorecards"] = scorecards
    except Exception as error:  # noqa: BLE001 - the goals are a report line; the board still goes
        datahealth.report("lab scoreboard", f"the goals scorecard failed ({type(error).__name__}: {error}); the "
                                            f"card goes without it")
    # the live mirror against its paper twins (human ruling 2026-12-08, third, item 1)
    try:
        from lab import twins
        from lab.account import corrected

        live_events = corrected(read_ledger(datasafety.lab_production_dir(LIVE) / "ledger.jsonl"))
        began = twins.mirroring_start(live_events)
        if began is not None:
            week = twins.compare(live_events, ai_events, today - timedelta(days=today.weekday()), today)
            since = twins.compare(live_events, ai_events, began.date(), today)
            b.twin_lines = (["LIVE MIRROR AGAINST ITS PAPER TWINS (human ruling 2026-12-08, third): R on the same "
                             "trades; paper trades not copied by reason"]
                            + twins.summary(week, "this week") + twins.trades(week)
                            + twins.summary(since, "since mirroring began"))
            b.twin_cards = [("this week", twins.card_line(week)), ("since mirroring began", twins.card_line(since))]
        elif live_events:
            datahealth.report("lab scoreboard", "the live mirror's ledger has no mirroring_started row: the twin "
                                                "comparison is left out")
    except Exception as error:  # noqa: BLE001 - a report line; the board still goes
        datahealth.report("lab scoreboard", f"the live-vs-paper twins failed ({type(error).__name__}: {error}); the "
                                            f"card goes without them")
    # holding period and slippage against the plan (human request 2026-12-21, item 5)
    try:
        from lab import attribution
        from lab.account import corrected

        sessions = sorted(src.spy)
        paper = attribution.paper_trades(ai_events, None, sessions)
        live = attribution.live_trades(
            corrected(read_ledger(datasafety.lab_production_dir(LIVE) / "ledger.jsonl")), ai_events, None, sessions)
        b.attribution_lines = attribution.lines(paper, live, "since each account began")
        b.attribution_card = attribution.card_line(paper)
        src.extra["attribution"] = {"ai": attribution.figures(paper), "live": attribution.figures(live)}
    except Exception as error:  # noqa: BLE001 - a report line; the board still goes
        paper = live = None
        datahealth.report("lab scoreboard", f"the holding-period attribution failed ({type(error).__name__}: "
                                            f"{error}); the card goes without it")
    # the strategy decay alarm (human request 2026-12-21, item 8): report only
    if paper is not None:
        try:
            from lab import decay

            found = decay.checks(paper, live, ai_events, sorted(src.spy), dict(src.momentum), dict(src.spmo))
            b.decay_lines, b.decay_card = decay.lines(found), decay.card_line(found)
            src.extra["decay"] = [decay.as_dict(c) for c in found]
        except Exception as error:  # noqa: BLE001 - a report line; the board still goes
            datahealth.report("lab scoreboard", f"the strategy decay alarm failed ({type(error).__name__}: "
                                                f"{error}); the card goes without it")
    # the improvement plan's A/B arms by side (human rulings 2026-12-21): report only
    if paper is not None:
        try:
            from lab import arms as ab_arm_names, arms_report as ab_arms

            planner_cfg = getattr(getattr(src.config, "ai_trader", None), "planner", None)
            # the arms the config runs as A/B tests, listed from before their first plan pass so
            # Progress can show when each can first be ruled on (human ruling 2026-12-22)
            running = {}
            for name in ab_arm_names.NAMES:
                arm = getattr(getattr(planner_cfg, "arms", None), name, None)
                if arm is not None and getattr(arm, "mode", "off") == "ab":
                    running[name] = getattr(arm, "start", None)
            found = ab_arms.report(
                ai_events, {t.pid: t.r for t in paper},
                funds=getattr(planner_cfg, "universe_funds", ()) or (),
                bar=getattr(getattr(getattr(planner_cfg, "arms", None), "single_stock_bar", None),
                            "min_confidence", 70), names=running)
            # the past-cases test, read the same way under its own written rule (human ruling
            # 2026-12-22, later): 60 sessions on each side, 20 closed trades a side, the 95% range
            cases_cfg = getattr(planner_cfg, "past_cases", None)
            if cases_cfg is not None and getattr(cases_cfg, "mode", "off") == "ab":
                running[ab_arms.PAST_CASES] = getattr(cases_cfg, "start", None)
                found.update(ab_arms.report(ab_arms.past_cases_rows(ai_events), {t.pid: t.r for t in paper},
                                            names=(ab_arms.PAST_CASES,)))
            # the days with the single-stock bar and rules-first both on, apart, and the momentum
            # leaders (human rulings 2026-12-21, night): read at report time, for the human only
            both = ab_arms.overlap(ai_events, {t.pid: t.r for t in paper}, held_for=_plan_holder())
            # the day the same-day option window began to count trading days (human ruling 2026-12-29,
            # later, item 3): every test's trades are also counted before and from it
            split = getattr(getattr(getattr(src.config, "ai_trader", None), "options", None),
                            "intraday_dte_sessions_from", None)
            per = None
            if split is not None:
                per = ab_arms.periods(ai_events, {t.pid: t.r for t in paper}, split)
                if ab_arms.PAST_CASES in found:
                    per.update(ab_arms.periods(ab_arms.past_cases_rows(ai_events), {t.pid: t.r for t in paper}, split))
            b.arms_lines = ab_arms.lines(found, both, per, split)
            b.arms_card = ab_arms.card_line(found, both, per, split)
            src.extra["arms"] = ab_arms.as_dicts(found, both, starts=running, per=per, split=split)
        except Exception as error:  # noqa: BLE001 - a report line; the board still goes
            datahealth.report("lab scoreboard", f"the A/B arms report failed ({type(error).__name__}: {error}); "
                                                f"the card goes without it")
    # the single-stock bar's turned-away ideas, graded on paper (human ruling 2026-12-21, night,
    # item 1): report only. The Friday command grades every idea afresh; the dashboard's feed
    # passes the rows it has kept, so each idea's bars are fetched at most once a day
    if (chase or bar_known is not None) and config.ai_trader is not None:
        try:
            _bar_shadow(src, b, bar_known)
        except Exception as error:  # noqa: BLE001 - a report line; the board still goes
            datahealth.report("lab scoreboard", f"the single-stock bar's paper grades failed "
                                                f"({type(error).__name__}: {error}); the card goes without them")
    # planner refusals by reason, by week (human ruling 2026-12-08, third, item 3)
    try:
        from lab import plan_refusals

        drafts = []
        for path in sorted((datasafety.lab_production_dir("ai-prep")).glob("draft-*.json")):
            try:
                drafts.append(json.loads(path.read_text(encoding="utf-8")))
            except (OSError, ValueError) as error:
                datahealth.report("lab scoreboard", f"draft {path.name} unreadable ({error}): its refusals are "
                                                    f"not counted")
        table = plan_refusals.weekly(ai_events, drafts, today)
        b.refusal_lines = plan_refusals.lines(table)
        b.refusal_card = plan_refusals.card_line(table)
    except Exception as error:  # noqa: BLE001 - a report line; the board still goes
        datahealth.report("lab scoreboard", f"the plan refusal counts failed ({type(error).__name__}: {error}); the "
                                            f"card goes without them")
    # option contract checks by rule, by week (human ruling 2026-12-29, later, item 2): logging only
    if config.ai_trader is not None:
        try:
            from lab import contract_log

            table = contract_log.weekly(ai_events, today)
            start = config.ai_trader.options.intraday_dte_sessions_from
            b.contract_lines = contract_log.lines(table, start)
            b.contract_card = contract_log.card_line(table)
        except Exception as error:  # noqa: BLE001 - a report line; the board still goes
            datahealth.report("lab scoreboard", f"the option contract-check counts failed "
                                                f"({type(error).__name__}: {error}); the card goes without them")
    return b


def goal_scorecards(config, ai_events: list[dict], windows: list[tuple], now: Optional[datetime] = None) -> list:
    """The goals scorecard (human ruling 2026-12-08, part 2) for the paper AI
    trader and the live mirror over each window ``(label, start, end)``; a
    start of None is the rolling three months ending ``end``. Read-only: the
    ledgers as files, daily bars, the calendar. FOR THE HUMAN ONLY - the
    result goes to report text, cards and the dashboard, never to a prompt or
    sizing input."""
    import os

    from execution.market_data import AlpacaDailyBars
    from lab import goals
    from lab.account import corrected
    from risk_gate.sectors import SectorMap

    ai = config.ai_trader
    live_events = corrected(read_ledger(datasafety.lab_production_dir(LIVE) / "ledger.jsonl"))
    windows = [(label, start or goals.rolling_start(end), end) for label, start, end in windows]
    first = min(start for _, start, _ in windows)
    names = sorted(set(goals.symbols(ai_events, live_events)) | {"SPY"})
    now = now or datetime.now(timezone.utc)
    raw = AlpacaDailyBars().bars_many(names, datetime.combine(first - timedelta(days=60), datetime.min.time(),
                                                              timezone.utc), now)
    if not raw.get("SPY"):
        datahealth.report("goals scorecard", "no SPY daily bars: return against SPY reads n/a")
    spy = {date_from(str(b["t"])): float(b["c"]) for b in raw.get("SPY", [])}
    cal = calendar(os.environ.get("ALPACA_API_KEY", ""), os.environ.get("ALPACA_API_SECRET", ""),
                   "goals scorecard calendar")
    sector_of = SectorMap.load().sector_of
    live_cfg = config.live_mirror
    out = []
    for label, start, end in windows:
        out.append(goals.paper(ai_events, start, end, label, spy=spy, bars=lambda s: raw.get(s, []), cfg=ai,
                               sector_of=sector_of, session=cal.session, now=now))
        if live_events:
            out.append(goals.live(live_events, ai_events, start, end, label, spy=spy, bars=lambda s: raw.get(s, []),
                                  cfg=ai, session=cal.session,
                                  risk_fraction=float(live_cfg.risk_fraction) if live_cfg else 0.02,
                                  position_fraction=float(live_cfg.max_position_fraction) if live_cfg else 0.1875))
    if not live_events:
        datahealth.report("goals scorecard", "the live mirror's ledger is missing or empty; its goals are left out")
    return out
