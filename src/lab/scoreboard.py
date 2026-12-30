"""PAPER PUSH items 3 and 4: the weekly SCOREBOARD and its FILL-REALISM line.

  4. "One weekly table, every sleeve vs SPY and vs the leverage ladder:
     return, max drawdown, trades, win rate, average win vs loss, raw and
     slippage-adjusted. First grading at 20 sessions, real verdict at 60."
  3. "Apply the execution test's measured slippage to every intraday sleeve's
     reported P&L as an adjusted line beside raw paper P&L."

Read-only over every source: the lab ledgers (data-lab/), the execution
test's daily report (the main book's data/execution_test_daily.jsonl), the
main account's portfolio history and SPY's daily closes. Writes nothing.

The slippage line
-----------------
The execution test reports, per session, the mean adverse slippage of its
live fills against the backtest's fill model, in bp, by kind (entry, stop,
reversal, close-out). Pooled over sessions (weighted by fills) that is the
measured cost per fill. An intraday sleeve's adjusted P&L charges every one
of its fills that cost on the fill's notional: entries at the entry rate,
stop exits at the stop rate, every other exit at the close-out rate. A rate
is used only once it rests on >= ``MIN_FILLS`` measured fills; until then
the adjusted column says "pending" rather than guess. A favourable measured
mean charges zero, never a credit (the smaller-P&L reading, Constraint #6).
Caveat, stated on the table: the rates are measured on SPY/SH; option fills
are charged the same bp, which understates their wider spreads.

The leverage ladder is buy-and-hold (not intraday): its raw line is its line.
The execution test is the measurement itself: its raw line is live paper P&L
beside the modelled P&L, and it is never adjusted by its own numbers.
"""
from __future__ import annotations

import json
import math
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Callable, Iterable, Optional
from zoneinfo import ZoneInfo

from lab import leverage, rmultiple

NY = ZoneInfo("America/New_York")
MIN_FILLS = 10
GRADE_AT, VERDICT_AT = 20, 60


@dataclass
class Row:
    name: str
    start: Optional[date] = None
    sessions: int = 0
    ret: Optional[float] = None
    ret_adj: Optional[float] = None
    vs_spy: Optional[float] = None
    vs_ladder: Optional[float] = None
    #: the row's return minus SPMO's over the same days (ruling 2026-10-15)
    vs_spmo: Optional[float] = None
    max_dd: Optional[float] = None
    trades: Optional[int] = None
    win_rate: Optional[float] = None
    avg_win: Optional[float] = None
    avg_loss: Optional[float] = None
    #: closed trades' mean R-multiple: P&L / dollars at risk at entry (human ruling 2026-12-02)
    mean_r: Optional[float] = None
    #: The execution test only: live and modelled dollars.
    live_pnl: Optional[float] = None
    model_pnl: Optional[float] = None
    #: closed-trade P&L of a subset row (the AI trader's splits)
    net_pnl: Optional[float] = None
    #: the AI trader's market lean (human ruling 2026-11-04, item 7): daily
    #: beta and correlation to SPY, over this many daily returns
    beta: Optional[float] = None
    beta_corr: Optional[float] = None
    beta_n: int = 0
    note: str = ""


@dataclass
class Board:
    rows: list[Row]
    slippage: dict[str, tuple[int, Optional[float]]]
    notes: list[str] = field(default_factory=list)
    #: the research brief's A/B by arm, and its flags (ruling 2026-10-15, second)
    ab_lines: list[str] = field(default_factory=list)
    ab_flags: list[str] = field(default_factory=list)
    #: the AI trader's theme tags and the "other" share (readings 2026-11-12, later)
    theme_lines: list[str] = field(default_factory=list)
    theme_flags: list[str] = field(default_factory=list)
    #: stop chasing (ruling 2026-11-16, item 5): results by setup and by entry
    #: mode, then (added by the command, which has the bars) the chase shadow
    day_lines: list[str] = field(default_factory=list)
    #: per unit of risk (human ruling 2026-12-02): R by instrument, options vs
    #: stocks and ETFs, funds vs single names, and the risk each carries a trade
    r_lines: list[str] = field(default_factory=list)
    #: the same, for the card: group -> (mean R, mean share of NAV at risk a trade)
    r_by: dict = field(default_factory=dict)
    #: planner mode (human ruling 2026-12-02, item 6): R by setup and regime,
    #: plan quality, and the setups flagged for retirement
    planner_lines: list[str] = field(default_factory=list)
    planner_flags: list[str] = field(default_factory=list)
    planner_card: str = ""
    #: the goals scorecard (human ruling 2026-12-08, part 2), set by the
    #: command (``lab.goals``; for the human only): the table's lines and the
    #: card's (label, one line) pairs
    goal_lines: list[str] = field(default_factory=list)
    goal_cards: list = field(default_factory=list)
    #: the live mirror against its paper twins (human ruling 2026-12-08, third,
    #: item 1; ``lab.twins``), set by the command: lines and (label, one line)
    twin_lines: list[str] = field(default_factory=list)
    twin_cards: list = field(default_factory=list)
    #: plan triggers the engine refused, by reason and week (same ruling, item
    #: 3; ``lab.plan_refusals``), set by the command
    refusal_lines: list[str] = field(default_factory=list)
    refusal_card: str = ""
    #: the daily thesis check (human rulings 2026-12-10, items 3-4; log-only)
    thesis_lines: list[str] = field(default_factory=list)
    thesis_card: str = ""
    #: per unit of risk by holding period, and slippage against the plan
    #: (human request 2026-12-21, item 5; ``lab.attribution``), set by the command
    attribution_lines: list[str] = field(default_factory=list)
    attribution_card: str = ""
    #: the strategy decay alarm (human request 2026-12-21, item 8; ``lab.decay``), set by the command
    decay_lines: list[str] = field(default_factory=list)
    decay_card: str = ""
    #: the improvement plan's A/B arms by side (human rulings 2026-12-21; ``lab.arms``), set by the command
    arms_lines: list[str] = field(default_factory=list)
    arms_card: str = ""
    #: the single-stock bar's turned-away ideas on paper (human ruling 2026-12-21, night; ``lab.bar_shadow``)
    bar_lines: list[str] = field(default_factory=list)
    bar_card: str = ""
    #: option contract checks by rule, week by week (human ruling 2026-12-29, later, item 2; ``lab.contract_log``)
    contract_lines: list[str] = field(default_factory=list)
    contract_card: str = ""
    #: funds against single names, as traded, before and from the planner's start (human ruling
    #: 2026-12-30, item 5; ``lab.fund_shadow.friday``), set by the Friday command
    funds_lines: list[str] = field(default_factory=list)
    funds_card: str = ""


def _day(stamp: str) -> date:
    return datetime.fromisoformat(stamp).astimezone(NY).date()


def daily_last(events: Iterable[dict], key: str) -> dict[date, float]:
    """The last snapshot of each day's ``key`` (equity, or a rung's value)."""
    out: dict[date, float] = {}
    for event in events:
        if event.get("event") != "snapshot":
            continue
        value = event.get(key) if "." not in key else (event.get(key.split(".")[0]) or {}).get(key.split(".")[1])
        if value in (None, ""):
            continue
        out[_day(event["at"])] = float(value)
    return dict(sorted(out.items()))


def total_return(series: dict[date, float]) -> Optional[float]:
    values = list(series.values())
    if len(values) < 2 or values[0] <= 0:
        return None
    return values[-1] / values[0] - 1


def max_drawdown(series: dict[date, float]) -> Optional[float]:
    peak, worst = None, 0.0
    for value in series.values():
        peak = value if peak is None else max(peak, value)
        if peak > 0:
            worst = min(worst, value / peak - 1)
    return worst if series else None


def window_return(series: dict[date, float], start: date, end: date) -> Optional[float]:
    """Return from the last value on or before ``start`` to the last on or
    before ``end``; None when the series does not cover ``start``."""
    before = [d for d in series if d <= start]
    upto = [d for d in series if d <= end]
    if not before or not upto:
        return None
    first, last = series[max(before)], series[max(upto)]
    return last / first - 1 if first > 0 else None


def slippage_table(lines: Iterable[dict]) -> dict[str, tuple[int, Optional[float]]]:
    """The execution test's per-kind adverse slippage, pooled over sessions
    (fill-weighted mean bp)."""
    pooled: dict[str, list[float]] = {}
    for line in lines:
        for kind, cell in (line.get("slippage_bp_vs_model") or {}).items():
            n, mean = int(cell.get("n") or 0), cell.get("mean")
            if n and mean is not None:
                pooled.setdefault(kind, []).extend([float(mean)] * n)
    table: dict[str, tuple[int, Optional[float]]] = {}
    for kind in ("entry", "stop", "reversal", "close_out"):
        values = pooled.get(kind, [])
        table[kind] = (len(values), sum(values) / len(values) if values else None)
    return table


def _rate(table: dict[str, tuple[int, Optional[float]]], kind: str) -> Optional[float]:
    n, mean = table.get(kind, (0, None))
    if n < MIN_FILLS or mean is None:
        return None
    return max(mean, 0.0) / 1e4


@dataclass
class Trade:
    pid: str
    symbol: str
    pnl: float
    cost: Optional[float]  # slippage charge at the measured rates; None = pending
    #: leveraged_etf / inverse_etf / None (ruling 2026-10-14, second, item 2)
    tag: Optional[str] = None
    #: stock / etf / call / put, as the position was opened
    instrument: Optional[str] = None
    #: dollars at risk at entry (human ruling 2026-12-02); None = not defined
    risk: Optional[rmultiple.Risk] = None

    @property
    def r(self) -> Optional[float]:
        return rmultiple.r_of(self.pnl, self.risk)


def lab_trades(events: list[dict], table: dict[str, tuple[int, Optional[float]]],
               leverage_table: Optional[dict] = None) -> list[Trade]:
    """Closed round trips from a lab ledger (settled fills grouped by pid),
    with each fill charged the measured slippage of its kind."""
    plans = {e["pid"]: e for e in events if e.get("event") == "position_opened"}
    closed = {e["pid"] for e in events if e.get("event") == "position_closed"}
    at_risk = rmultiple.risks(events)
    by_pid: dict[str, list[dict]] = {}
    for event in events:
        if event.get("event") == "settled" and event.get("pid") in plans and float(event.get("filled_qty") or 0) > 0:
            by_pid.setdefault(event["pid"], []).append(event)
    trades = []
    for pid, fills in by_pid.items():
        held = sum(float(f["filled_qty"]) * (1 if f["side"] == "buy" else -1) for f in fills)
        if pid not in closed or abs(held) > 1e-9:
            continue
        pnl, cost, pending = 0.0, 0.0, False
        for fill in fills:
            notional = float(fill["filled_qty"]) * float(fill["avg_price"]) * float(fill.get("multiplier", 1))
            pnl += notional if fill["side"] == "sell" else -notional
            kind = "entry" if fill["side"] == "buy" else ("stop" if fill.get("reason") == "stop" else "close_out")
            rate = _rate(table, kind)
            if rate is None:
                pending = True
            else:
                cost += notional * rate
        plan = plans[pid]
        tag = plan.get("tag") if "tag" in plan else leverage.tag(
            leverage.factor(plan["symbol"], "etf", leverage_table or {}) if plan.get("instrument") in ("stock", "etf")
            else leverage.ONE)
        trades.append(Trade(pid, plan["symbol"], pnl, None if pending else cost, tag, plan.get("instrument"),
                            at_risk.get(pid)))
    return trades


def fund_lookup(name_of: Callable[[str], Optional[str]]) -> Callable[[str], bool]:
    """``symbol -> is it a fund`` from the broker's asset name, cached; an
    unknown name reads as a company (a single-name pick)."""
    from execution.alpaca import AlpacaAdapter

    seen: dict[str, bool] = {}

    def fund(symbol: str) -> bool:
        if symbol not in seen:
            seen[symbol] = AlpacaAdapter.names_a_fund(name_of(symbol))
        return seen[symbol]
    return fund


def directional(trade: Trade, fund: Optional[Callable[[str], bool]] = None) -> bool:
    """A bet on the market or a sector rather than on one company (human
    ruling 2026-11-04, item 7): any ETF - leveraged, inverse or plain - and
    any option on a fund. Everything else is a single-name pick."""
    if trade.tag or trade.instrument == "etf":
        return True
    return fund is not None and fund(trade.symbol)


def daily_beta(series: dict[date, float], spy: dict[date, float],
               min_returns: int = 10) -> Optional[tuple[float, float, int]]:
    """(beta, correlation, n) of the account's daily returns on SPY's, over
    the days both have; None below ``min_returns`` daily returns."""
    days = [d for d in series if d in spy]
    mine, market = [], []
    for before, after in zip(days, days[1:]):
        if series[before] > 0 and spy[before] > 0:
            mine.append(series[after] / series[before] - 1)
            market.append(spy[after] / spy[before] - 1)
    n = len(mine)
    if n < min_returns:
        return None
    mean_mine, mean_market = sum(mine) / n, sum(market) / n
    var_market = sum((m - mean_market) ** 2 for m in market) / (n - 1)
    var_mine = sum((m - mean_mine) ** 2 for m in mine) / (n - 1)
    if var_market <= 0:
        return None
    cov = sum((a - mean_mine) * (b - mean_market) for a, b in zip(mine, market)) / (n - 1)
    corr = cov / math.sqrt(var_mine * var_market) if var_mine > 0 else 0.0
    return cov / var_market, corr, n


def _trade_stats(row: Row, trades: list[Trade]) -> None:
    row.trades = len(trades)
    if not trades:
        return
    wins = [t.pnl for t in trades if t.pnl > 0]
    losses = [t.pnl for t in trades if t.pnl <= 0]
    row.win_rate = len(wins) / len(trades)
    row.avg_win = sum(wins) / len(wins) if wins else None
    row.avg_loss = sum(losses) / len(losses) if losses else None
    rs = [t.r for t in trades if t.r is not None]
    row.mean_r = sum(rs) / len(rs) if rs else None


def _versus(row: Row, series: dict[date, float], spy: dict[date, float], ladder: dict[date, float],
            spmo: Optional[dict[date, float]] = None) -> None:
    if not series:
        return
    days = list(series)
    row.start, row.sessions = days[0], len(days)
    row.ret = total_return(series)
    row.max_dd = max_drawdown(series)
    if row.ret is not None:
        spy_ret = window_return(spy, days[0], days[-1])
        ladder_ret = window_return(ladder, days[0], days[-1])
        row.vs_spy = None if spy_ret is None else row.ret - spy_ret
        row.vs_ladder = None if ladder_ret is None else row.ret - ladder_ret
        spmo_ret = window_return(spmo, days[0], days[-1]) if spmo else None
        row.vs_spmo = None if spmo_ret is None else row.ret - spmo_ret


def build(
    *,
    ladder_events: list[dict],
    ai_events: list[dict],
    exec_lines: list[dict],
    spy: dict[date, float],
    main_equity: dict[date, float],
    rung_labels: dict[str, str],
    stop_floor: Optional[float] = None,
    leverage_table: Optional[dict] = None,
    momentum: Optional[dict[date, float]] = None,
    spmo: Optional[dict[date, float]] = None,
    fund: Optional[Callable[[str], bool]] = None,
    regime_start: Optional[date] = None,
    planner_start: Optional[date] = None,
) -> Board:
    table = slippage_table(exec_lines)
    ladder = daily_last(ladder_events, "equity")
    rows: list[Row] = []

    row = Row("LEVERAGE LADDER (benchmark)", note="buy-and-hold, not intraday: raw is its line")
    _versus(row, ladder, spy, ladder, spmo)
    rows.append(row)
    for rung, label in rung_labels.items():
        row = Row(f"  rung {label}")
        _versus(row, daily_last(ladder_events, f"rungs.{rung}"), spy, ladder, spmo)
        rows.append(row)

    ai = daily_last(ai_events, "equity")
    row = Row("AI TRADER")
    _versus(row, ai, spy, ladder, spmo)
    trades = lab_trades(ai_events, table, leverage_table)
    _trade_stats(row, trades)
    if row.ret is not None:
        if any(t.cost is None for t in trades):
            row.note = "adjusted: pending (execution test has < 10 measured fills of a needed kind)"
        else:
            first = list(ai.values())[0]
            row.ret_adj = row.ret - sum(t.cost or 0.0 for t in trades) / first
    # its market lean (human ruling 2026-11-04, item 7): a short lean in a
    # falling market reads as skill unless it is shown
    lean = daily_beta(ai, spy)
    if lean is not None:
        row.beta, row.beta_corr, row.beta_n = lean
        row.note = "; ".join(filter(None, [row.note, (
            f"market lean: beta to SPY {row.beta:+.2f} (correlation {row.beta_corr:+.2f}, "
            f"{row.beta_n} daily returns)")]))
    rows.append(row)
    if regime_start is not None and ai:
        # the regime partition (human ruling 2026-11-16, later): before the
        # day-trader rules and under them, each its own return and trades
        opened = {e["pid"]: _day(e["at"]) for e in ai_events if e.get("event") == "position_opened"}
        pre = {d: v for d, v in ai.items() if d < regime_start}
        base = max(pre) if pre else None
        post = {d: v for d, v in ai.items() if d >= (base or regime_start)} if max(ai) >= regime_start else {}
        # the planner partition (ruling 2026-12-02, item 8): the day-trader window ends at the switch
        stop = planner_start if planner_start is not None and planner_start > regime_start else None
        if stop is not None:
            before_stop = [d for d in post if d < stop]
            post = {d: v for d, v in post.items() if before_stop and d <= max(before_stop)}
        for label, series, subset, note in (
                (f"  AI trader before the day-trader rules", pre,
                 [t for t in trades if opened.get(t.pid, regime_start) < regime_start], "trades opened before the regime"),
                (f"  AI trader under the day-trader rules", post,
                 [t for t in trades if regime_start <= opened.get(t.pid, regime_start) < (stop or date.max)],
                 f"from the {base} close; trades opened from {regime_start}" if base else
                 f"trades opened from {regime_start}")):
            sub = Row(label, note=note)
            _versus(sub, series, spy, ladder, spmo)
            _trade_stats(sub, subset)
            rows.append(sub)
    if planner_start is not None and ai and max(ai) >= planner_start:
        # planner mode (ruling 2026-12-02, item 8): results partitioned from the switch date
        opened = {e["pid"]: _day(e["at"]) for e in ai_events if e.get("event") == "position_opened"}
        pre = [d for d in ai if d < planner_start]
        base = max(pre) if pre else None
        sub = Row("  AI trader under the planner", note=(f"from the {base} close; " if base else "")
                  + f"trades opened from {planner_start}")
        _versus(sub, {d: v for d, v in ai.items() if d >= (base or planner_start)}, spy, ladder, spmo)
        _trade_stats(sub, [t for t in trades if opened.get(t.pid, date.min) >= planner_start])
        rows.append(sub)
    # Leveraged and inverse ETFs apart from the other picks (ruling 2026-10-14,
    # second, item 2): closed-trade statistics only; the account has one equity line.
    for label, subset in (("  AI trader: leveraged / inverse ETFs", [t for t in trades if t.tag]),
                          ("  AI trader: stocks, plain ETFs, options", [t for t in trades if not t.tag])):
        sub = Row(label)
        _trade_stats(sub, subset)
        sub.note = "closed-trade statistics only" + (f"; net ${sum(t.pnl for t in subset):+,.0f}" if subset else "")
        rows.append(sub)
    # Directional market bets apart from single-name picks (human ruling
    # 2026-11-04, item 7), so luck and market lean stay visible.
    total = sum(t.pnl for t in trades)
    for label, what, subset in (
            ("  AI trader: directional market bets", "ETFs of any kind and options on funds",
             [t for t in trades if directional(t, fund)]),
            ("  AI trader: single-name picks", "company stocks and options on them",
             [t for t in trades if not directional(t, fund)])):
        sub = Row(label)
        _trade_stats(sub, subset)
        sub.net_pnl = sum(t.pnl for t in subset)
        share = f" ({sub.net_pnl / total:.0%} of closed-trade P&L)" if total > 0 and subset else ""
        sub.note = f"{what}; net ${sub.net_pnl:+,.0f}{share}"
        rows.append(sub)

    # The control beside the AI trader (ruling 2026-10-15, item 4): the main
    # book's mechanical momentum sleeve (v1.1, its realized fills) and SPMO.
    row = Row("MOMENTUM SLEEVE (main book; control)", note="v1.1 live, Modified Dietz on the invested book")
    _versus(row, momentum or {}, spy, ladder, spmo)
    if momentum and spy and max(momentum) < max(spy):
        # ruling 2026-12-02: the sleeve's daily line is written by the momentum prep
        # at 18:30 ET, so a board made earlier (the Friday weekly sends at 17:00 ET)
        # carries the PRIOR session's figure - said, never silent (vs SPY and SPMO
        # are over the sleeve's own days, so they stay like for like)
        row.note += (f"; through {max(momentum)}: the sleeve's line for {max(spy)} is written by the momentum "
                     f"prep at 18:30 ET")
    rows.append(row)
    row = Row("SPMO", note="over the AI trader's days")
    if ai and spmo:
        start, end = list(ai)[0], list(ai)[-1]
        sliced = {d: v for d, v in spmo.items() if start <= d <= end}
        row.start, row.sessions = (min(sliced), len(sliced)) if sliced else (None, 0)
        row.ret = window_return(spmo, start, end)
        row.max_dd = max_drawdown(sliced) if sliced else None
        spy_ret = window_return(spy, start, end)
        row.vs_spy = None if row.ret is None or spy_ret is None else row.ret - spy_ret
    rows.append(row)

    row = Row("B EXECUTION TEST (not a strategy)")
    if exec_lines:
        days = sorted(_parse(line["day"]) for line in exec_lines)
        live = sum(float(line.get("pnl_live") or 0) for line in exec_lines)
        modelled = sum(float(line.get("pnl_modelled_at_live_sizes") or 0) for line in exec_lines)
        row.start, row.sessions = days[0], len(days)
        row.trades = sum(int(line.get("fills") or 0) for line in exec_lines) // 2
        row.live_pnl, row.model_pnl = live, modelled
        row.note = f"live P&L ${live:,.2f} vs modelled ${modelled:,.2f} (gap {live - modelled:+,.2f}); the measurement itself"
    rows.append(row)

    row = Row("MAIN BOOK (account)", note="trades and attribution: see the weekly report")
    _versus(row, main_equity, spy, ladder, spmo)
    rows.append(row)

    row = Row("SPY")
    window = ladder or ai or main_equity
    if window and spy:
        start, end = list(window)[0], list(window)[-1]
        sliced = {d: v for d, v in spy.items() if start <= d <= end}
        row.start, row.sessions = (min(sliced), len(sliced)) if sliced else (None, 0)
        row.ret = window_return(spy, start, end)
        row.max_dd = max_drawdown(sliced) if sliced else None
    rows.append(row)

    notes = [
        f"Grading: first at {GRADE_AT} sessions, verdict at {VERDICT_AT}. Sessions counted per row.",
        stop_floor_note(table, stop_floor),
        "Slippage (execution test, adverse bp vs its model, pooled): " + ", ".join(
            f"{k} n={n} {'%.2f' % m if m is not None else '-'}" for k, (n, m) in table.items()
        ) + f"; a rate is used from n >= {MIN_FILLS}. Measured on SPY/SH: option fills charged at the same bp "
            "understate their spreads.",
        "vs ladder = the row's return minus the ladder account's over the same days (n/a where the ladder had not "
        "started). vs SPMO likewise against the SPMO ETF (the momentum sleeve's binding comparison).",
    ]
    ab_lines, ab_flags = brief_ab(ai_events)
    theme_lines, theme_flags = theme_share(ai_events)
    planned, flags, card = planner_lines(ai_events, planner_start)
    board = Board(rows, table, notes, ab_lines, ab_flags, theme_lines, theme_flags, day_trader_lines(ai_events),
                  r_lines(trades, fund), r_by(trades), planned, flags, card)
    board.thesis_lines, board.thesis_card = thesis_lines(ai_events)
    return board


def stop_floor_note(table: dict[str, tuple[int, Optional[float]]], floor: Optional[float]) -> str:
    """Human ruling 2026-10-10 (second): the AI trader's minimum stop distance
    is 1% until the execution test has measured stop slippage on >= 10 fills;
    then a floor of at least 3x the measured stop slippage is PROPOSED here.
    The floor itself changes only by a human ruling - never automatically."""
    n, mean = table.get("stop", (0, None))
    current = "-" if floor is None else f"{floor:.2%}"
    if n < MIN_FILLS or mean is None:
        return (f"AI trader stop floor: {current} holds (ruling 2026-10-10) until stop slippage is measured on "
                f">= {MIN_FILLS} fills (n = {n}).")
    proposed = 3 * max(mean, 0.0) / 1e4
    return (f"AI trader stop floor PROPOSAL (for a human ruling): measured stop slippage {mean:.2f} bp over n = {n}; "
            f"3x = {proposed:.2%}; current floor {current}. A floor of at least {proposed:.2%} is proposed; "
            f"nothing changes until a human rules. {STOP_FLOOR_RULED}")


#: The standing ruling on the proposal above (human ruling 2026-11-04, item 1).
STOP_FLOOR_RULED = ("Ruled 2026-11-04: the floor stays at 1% - stop slippage measured on SPY/SH understates "
                    "single names and options (evidence E13: median 0.10%, mean 0.27% on stocks).")


def _parse(day: str) -> date:
    return date.fromisoformat(day)


def _pct(value: Optional[float]) -> str:
    return "-" if value is None else f"{value:+.2%}"


def _usd(value: Optional[float]) -> str:
    return "-" if value is None else f"{value:,.0f}"


def render(board: Board, as_of: date) -> str:
    header = (f"{'sleeve':36} {'start':>10} {'sess':>4} {'return':>8} {'adj':>8} {'vs SPY':>8} {'vs ladder':>9} "
              f"{'vs SPMO':>8} "
              f"{'max DD':>8} {'trades':>6} {'win':>5} {'avg win':>8} {'avg loss':>8} {'avg R':>6}")
    lines = [f"PAPER LAB SCOREBOARD - as of {as_of} (raw paper P&L; adj = after measured slippage; "
             f"avg R = mean closed-trade P&L / dollars at risk at entry)", header,
             "-" * len(header)]
    for r in board.rows:
        lines.append(
            f"{r.name[:36]:36} {str(r.start or '-'):>10} {r.sessions:>4} {_pct(r.ret):>8} {_pct(r.ret_adj):>8} "
            f"{_pct(r.vs_spy):>8} {_pct(r.vs_ladder):>9} {_pct(r.vs_spmo):>8} {_pct(r.max_dd):>8} "
            f"{('-' if r.trades is None else r.trades):>6} "
            f"{('-' if r.win_rate is None else f'{r.win_rate:.0%}'):>5} {_usd(r.avg_win):>8} {_usd(r.avg_loss):>8} "
            f"{('-' if r.mean_r is None else f'{r.mean_r:+.2f}'):>6}"
        )
        if r.note:
            lines.append(f"{'':38}{r.note}")
    lines.append("")
    if board.ab_lines:
        lines.extend(board.ab_lines + [""])
    if board.theme_lines:
        lines.extend(board.theme_lines + [""])
    if board.day_lines:
        lines.extend(board.day_lines + [""])
    if board.planner_lines:
        lines.extend(board.planner_lines + [""])
    if board.thesis_lines:
        lines.extend(board.thesis_lines + [""])
    if board.contract_lines:
        lines.extend(board.contract_lines + [""])
    if board.refusal_lines:
        lines.extend(board.refusal_lines + [""])
    if board.twin_lines:
        lines.extend(board.twin_lines + [""])
    if board.r_lines:
        lines.extend(board.r_lines + [""])
    if board.funds_lines:
        lines.extend(board.funds_lines + [""])
    if board.attribution_lines:
        lines.extend(board.attribution_lines + [""])
    if board.decay_lines:
        lines.extend(board.decay_lines + [""])
    if board.arms_lines:
        lines.extend(board.arms_lines + [""])
    if board.bar_lines:
        lines.extend(board.bar_lines + [""])
    if board.goal_lines:
        lines.extend(["GOALS (for the human only; human ruling 2026-12-08)"] + board.goal_lines + [""])
    lines.extend(board.notes)
    return "\n".join(lines)


def _mean(values: Iterable[Optional[float]]) -> Optional[float]:
    known = [v for v in values if v is not None]
    return sum(known) / len(known) if known else None


def r_by(trades: list[Trade]) -> dict[str, tuple[Optional[float], Optional[float]]]:
    """options / stocks and ETFs -> (mean R, mean share of NAV at risk a trade)."""
    out = {}
    for label, subset in (("options", [t for t in trades if t.instrument in rmultiple.OPTIONS]),
                          ("stocks and ETFs", [t for t in trades if t.instrument not in rmultiple.OPTIONS])):
        if subset:
            out[label] = (_mean(t.r for t in subset), _mean(t.risk.nav_share if t.risk else None for t in subset))
    return out


def r_lines(trades: list[Trade], fund: Optional[Callable[[str], bool]] = None) -> list[str]:
    """Per unit of risk (human ruling 2026-12-02): the AI trader's closed
    trades by instrument, options against stocks and ETFs, and funds against
    single names, each with its mean R and the share of NAV it had at risk a
    trade. The same ruling keeps the 18.75% cap binding on stocks and the
    option budget at 2%, and records the gap between them, measured here."""
    if not trades:
        return []

    def line(label: str, subset: list[Trade]) -> str:
        if not subset:
            return f"  {label}: none closed"
        return (f"  {label}: {len(subset)} closed, net ${sum(t.pnl for t in subset):+,.0f}, "
                + rmultiple.summary([t.r for t in subset], [t.risk.nav_share if t.risk else None for t in subset]))

    out = ["PER UNIT OF RISK (human ruling 2026-12-02) - AI trader closed trades, R = P&L / dollars at risk at "
           "entry (a stock's shares x (fill - stop); an option's premium paid)", " by instrument:"]
    for instrument in sorted({t.instrument or "stock" for t in trades}):
        out.append(line(instrument, [t for t in trades if (t.instrument or "stock") == instrument]))
    options = [t for t in trades if t.instrument in rmultiple.OPTIONS]
    shares = [t for t in trades if t.instrument not in rmultiple.OPTIONS]
    out += [" options against stocks and ETFs:", line("options", options), line("stocks and ETFs", shares)]
    out += [" funds against single names:", line("funds (ETFs, options on funds)", [t for t in trades if directional(t, fund)]),
            line("single names", [t for t in trades if not directional(t, fund)])]

    def risk_share(subset: list[Trade]) -> Optional[float]:
        values = [t.risk.nav_share for t in subset if t.risk and t.risk.nav_share is not None]
        return sum(values) / len(values) if values else None

    a, b = risk_share(options), risk_share(shares)
    if a is not None and b:
        out.append(f" options carry {a / b:.1f}x the per-trade risk of stocks and ETFs ({a:.2%} of NAV against "
                   f"{b:.2%}): the 18.75% cap stays binding on stocks, the option budget stays at 2% (ruling 2026-12-02)")
    return out


#: A setup with at least this many closed trades and a mean R below zero is
#: flagged for retirement (human ruling 2026-12-02, item 6). The human rules.
RETIRE_MIN_N = 20


def planner_lines(events: list[dict], start: Optional[date] = None) -> tuple[list[str], list[str], str]:
    """Planner mode (human ruling 2026-12-02, item 6): closed trades that a
    trigger opened, by setup and by regime call, in R (P&L / dollars at risk
    at entry); the plan quality (triggers armed, fired, skipped, refused,
    expired, cancelled, missed); and the setups flagged for retirement.
    Returns (lines, flags, the card's one line). Empty before any plan."""
    from lab.review_shadows import realized

    def on_or_after(event: dict) -> bool:
        return start is None or _day(event["at"]) >= start

    passes = [e for e in events if e.get("event") == "plan_pass" and on_or_after(e)]
    if not passes:
        return [], [], ""
    plans = {e["pid"]: e for e in events if e.get("event") == "position_opened" and e.get("entry_mode") == "trigger"
             and on_or_after(e)}
    money, at_risk = realized(events), rmultiple.risks(events)
    closed = {pid: (money[pid][0], rmultiple.r_of(money[pid][0], at_risk.get(pid))) for pid in plans if pid in money}

    def group(read: Callable[[dict], Any]) -> dict[str, list[Optional[float]]]:
        cells: dict[str, list[Optional[float]]] = {}
        for pid, (_, r) in closed.items():
            cells.setdefault(str(read(plans[pid]) or "not recorded"), []).append(r)
        return cells

    by_setup = group(lambda p: p.get("setup"))
    lines = [f"PLANNER (ruling 2026-12-02) - trades opened by triggers" + (f" from {start}" if start else "")
             + f": {len(closed)} closed, {len(plans) - len(closed)} open", " by setup (R = P&L / dollars at risk):"]
    flags = []
    for setup, rs in sorted(by_setup.items()):
        lines.append(f"  {setup}: {len(rs)} closed, {rmultiple.summary(rs)}, won "
                     f"{sum(1 for pid, (pnl, _) in closed.items() if plans[pid].get('setup') == setup and pnl > 0)}/"
                     f"{len(rs)}")
        known = [r for r in rs if r is not None]
        if len(known) >= RETIRE_MIN_N and sum(known) / len(known) < 0:
            flags.append(f"FLAG: setup {setup} has mean {sum(known) / len(known):+.2f}R over {len(known)} closed "
                         f"trades: proposed for retirement (the human rules)")
    lines.append(" by regime call (trend / risk at arming):")
    for regime, rs in sorted(group(lambda p: f"{p.get('regime_trend')} / {p.get('regime_risk')}").items()):
        lines.append(f"  {regime}: {len(rs)} closed, {rmultiple.summary(rs)}")
    # where each trade came from (the overnight prep cycle, ruling 2026-12-04, item 5)
    by_origin = group(lambda p: p.get("origin") or "premarket")
    lines.append(" by origin (evening_scenario / morning_change / intraday_replan / premarket):")
    for name, rs in sorted(by_origin.items()):
        lines.append(f"  {name}: {len(rs)} closed, {rmultiple.summary(rs)}")
    # contrarian trades, against the market regime with a stated reason, are their own group (ruling 2026-12-02, later)
    lines.append(" contrarian (against the market regime) vs aligned:")
    for name, rs in sorted(group(lambda p: "contrarian" if p.get("contrarian") else "aligned").items()):
        lines.append(f"  {name}: {len(rs)} closed, {rmultiple.summary(rs)}")
    # past cases in plans, the A/B drawn by session day (rulings 2026-12-10, items 1-2): only once an arm is recorded
    arm_of = {str(e.get("tid")): e.get("cases_arm") for e in events
              if e.get("event") == "trigger_armed" and e.get("cases_arm") and on_or_after(e)}
    if arm_of or any(e.get("cases_arm") for e in passes):
        by_arm = group(lambda p: arm_of.get(str(p.get("trigger_id"))))
        lines.append(" past cases in plans (A/B by session day; anecdotes in the cases arm):")
        for name in ("cases", "control"):
            rs = by_arm.get(name, [])
            lines.append(f"  {name}: {sum(1 for e in passes if e.get('cases_arm') == name)} plan passes, "
                         f"{sum(1 for v in arm_of.values() if v == name)} triggers armed, {len(rs)} closed"
                         + (f", {rmultiple.summary(rs)}" if rs else ""))
    armed = [e for e in events if e.get("event") == "trigger_armed" and on_or_after(e)]
    done: dict[str, int] = {}
    for e in events:
        if e.get("event") == "trigger_done" and on_or_after(e):
            done[e.get("outcome", "?")] = done.get(e.get("outcome", "?"), 0) + 1
    refused = sum(1 for e in events if e.get("event") == "trigger_refused" and on_or_after(e))
    cost = sum(float(e.get("cost_usd") or 0) for e in passes)
    lines.append(f" plan quality: {len(passes)} plan passes (${cost:.2f}); triggers armed {len(armed)}, refused at "
                 f"the plan {refused}; " + ", ".join(f"{k} {v}" for k, v in sorted(done.items())))
    # one contract against the premium budget at arming (human ruling 2026-12-07, item 2): how often
    checks: dict[str, int] = {}
    for e in events:
        if e.get("event") == "option_affordability" and on_or_after(e):
            checks[e.get("outcome", "?")] = checks.get(e.get("outcome", "?"), 0) + 1
    if checks:
        lines.append(f" option premium at arming: {sum(checks.values())} checked; "
                     + ", ".join(f"{k} {checks[k]}" for k in ("fits", "alternative", "stock", "refused", "unchecked")
                                 if k in checks))
    lines += [f" {f}" for f in flags]
    setups = "; ".join(f"{k} {rmultiple.summary(v).split(',')[0]} (n {len(v)})" for k, v in sorted(by_setup.items()))
    origins = "; ".join(f"{k} {rmultiple.summary(v).split(',')[0]} (n {len(v)})" for k, v in sorted(by_origin.items()))
    card = (f"{len(armed)} triggers armed, {done.get('fired', 0)} fired, {done.get('expired', 0)} expired; "
            + (f"by setup: {setups}; by origin: {origins}" if setups else "no trigger trade closed yet")
            + (f"; option premium at arming: {checks.get('alternative', 0)} re-struck, {checks.get('stock', 0)} as "
               f"stock, {checks.get('refused', 0)} refused of {sum(checks.values())}" if checks else ""))
    if flags:
        card = "FLAG: " + "; ".join(f.replace("FLAG: ", "") for f in flags) + ". " + card
    return lines, flags, card


#: broken verdicts before a live "broken thesis -> exit" rule is proposed
#: (ruling 2026-12-10, item 4; ``lab.yaml ai_trader.thesis_check.rule_proposal_after``)
THESIS_RULE_AFTER = 20


def thesis_lines(events: list[dict], rule_after: int = THESIS_RULE_AFTER) -> tuple[list[str], str]:
    """The daily thesis check (human rulings 2026-12-10, items 3-4), log-only:
    checks by verdict and outcome with their cost, the positions with a
    broken verdict against the ``rule_after`` that bring the live rule's
    proposal, and, for closed stocks and ETFs, exiting at the FIRST broken
    verdict (the shadow's quote: the bid, else the last trade) against
    holding, per unit of risk. An option's shadow records only its
    underlying, so options are counted apart, unmeasured."""
    from lab.review_shadows import realized

    rows = [e for e in events if e.get("event") == "thesis_check"]
    if not rows:
        return [], ""
    outcomes: dict[str, int] = {}
    verdicts: dict[str, int] = {}
    for e in rows:
        outcomes[str(e.get("outcome"))] = outcomes.get(str(e.get("outcome")), 0) + 1
        if e.get("outcome") == "checked":
            verdicts[str(e.get("verdict"))] = verdicts.get(str(e.get("verdict")), 0) + 1
    cost = sum(float(e.get("cost_usd") or 0) for e in rows)
    checked = [e for e in rows if e.get("outcome") == "checked"]
    broken: dict[str, dict] = {}
    for e in checked:
        if e.get("verdict") == "broken" and e.get("pid") not in broken:
            broken[str(e["pid"])] = e
    plans = {str(e["pid"]): e for e in events if e.get("event") == "position_opened" and e.get("pid")}
    money, at_risk = realized(events), rmultiple.risks(events)
    held: list[Optional[float]] = []
    shadow: list[Optional[float]] = []
    unmeasured = 0
    for pid, row in broken.items():
        if pid not in money:
            continue                                      # still open: graded when it closes
        exit_ = row.get("shadow_exit") or {}
        price = rmultiple._f(exit_.get("trigger") or exit_.get("last") or exit_.get("value"))
        buys = [e for e in events if e.get("event") == "settled" and str(e.get("pid")) == pid
                and e.get("side") == "buy" and (rmultiple._f(e.get("filled_qty")) or 0) > 0]
        if (plans.get(pid) or {}).get("instrument") in ("call", "put") or price is None or not buys:
            unmeasured += 1
            continue
        qty = sum(rmultiple._f(b["filled_qty"]) or 0 for b in buys)
        basis = sum((rmultiple._f(b["filled_qty"]) or 0) * (rmultiple._f(b.get("avg_price")) or 0) for b in buys)
        risk = at_risk.get(pid)
        held.append(rmultiple.r_of(money[pid][0], risk))
        shadow.append(rmultiple.r_of(qty * price - basis, risk))
    counts = ", ".join(f"{k} {verdicts[k]}" for k in ("intact", "weakened", "broken") if k in verdicts)
    others = ", ".join(f"{k} {v}" for k, v in sorted(outcomes.items()) if k != "checked")
    lines = [f"THESIS CHECK (ruling 2026-12-10, log-only): {len(checked)} checks of "
             f"{len({e.get('pid') for e in checked})} positions (${cost:.2f})" + (f"; {counts}" if counts else "")
             + (f"; not checked: {others}" if others else ""),
             f" positions with a broken verdict: {len(broken)} of the {rule_after} that bring the live rule's proposal"]
    if held or unmeasured:
        lines.append(f" exit at the first broken verdict vs as held, closed stocks and ETFs: at the verdict "
                     f"{rmultiple.summary(shadow)}; as held {rmultiple.summary(held)}"
                     + (f" ({unmeasured} unmeasured: options, or no quote at the verdict)" if unmeasured else ""))
    pairs = [s - h for s, h in zip(shadow, held) if s is not None and h is not None]
    if len(pairs) >= rule_after:
        # the design's 95% interval on the paired difference (normal approximation), from n = rule_after
        mean = sum(pairs) / len(pairs)
        sd = (sum((x - mean) ** 2 for x in pairs) / (len(pairs) - 1)) ** 0.5
        half = 1.96 * sd / len(pairs) ** 0.5
        lines.append(f" exiting at the verdict minus holding: {mean:+.2f}R a trade, 95% [{mean - half:+.2f}, "
                     f"{mean + half:+.2f}] over {len(pairs)}")
    if len(broken) >= rule_after:
        lines.append(f" DUE: {len(broken)} broken verdicts: the live rule is proposed (the human rules)")
    card = (f"{len(checked)} checks: {counts or 'none yet'}; broken on {len(broken)}/{rule_after} positions"
            + (f"; exiting at the verdict {rmultiple.summary(shadow).split(',')[0]} vs held "
               f"{rmultiple.summary(held).split(',')[0]} (n {len(held)})" if held else ""))
    return lines, card


def day_trader_lines(events: list[dict]) -> list[str]:
    """Item 5 (ruling 2026-11-16): the AI trader's closed trades opened under
    the day-trader rules, by setup and by entry mode (at the market or a
    pullback), with each group's mean return on cost. Empty until a trade
    carries the tags (the rules are off until they ship)."""
    from lab.review_shadows import realized

    plans = {e["pid"]: e for e in events if e.get("event") == "position_opened" and e.get("entry_mode")}
    if not plans:
        return []
    money = realized(events)
    at_risk = rmultiple.risks(events)
    open_n = sum(1 for pid in plans if pid not in money)

    def group(read: Callable[[dict], Any]) -> list[str]:
        cells: dict[str, list[tuple[float, Optional[float]]]] = {}
        for pid, plan in plans.items():
            if pid in money:
                pnl, cost = money[pid]
                cells.setdefault(str(read(plan) or "not measured"), []).append(
                    (pnl / cost, rmultiple.r_of(pnl, at_risk.get(pid))))
        return [f"  {name}: {len(rows)} closed, mean {sum(r for r, _ in rows) / len(rows):+.1%} on cost, "
                f"{rmultiple.summary([r for _, r in rows])}, won {sum(r > 0 for r, _ in rows)}/{len(rows)}"
                for name, rows in sorted(cells.items())]

    # "partial" = a move of 0.5x-1x ATR in the idea's direction at entry: below the
    # anti-chase threshold, tagged for the monthly review (ruling 2026-11-16, later)
    return (["STOP CHASING (ruling 2026-11-16) - AI trader trades under the day-trader rules"
             f" ({len(plans) - open_n} closed, {open_n} open)", " by setup:"] + group(lambda p: p.get("setup"))
            + [" by entry:"] + group(lambda p: p.get("entry_mode"))
            + [" by extension at entry (partial = 0.5x-1x ATR already moved):"]
            + group(lambda p: (p.get("context") or {}).get("extension")))


#: The research brief's A/B (human ruling 2026-10-15, second). Flags: the
#: brief arm proposing notably fewer ideas (under this share of the control
#: arm's ideas per pass), or mostly shortlist names (over this share of its
#: ideas), once each arm has the minimum sample.
AB_FEWER = 0.75
AB_SHORTLIST = 0.50
AB_MIN_PASSES, AB_MIN_IDEAS = 10, 10


@dataclass
class Arm:
    name: str
    passes: int = 0
    ideas: int = 0
    on_shortlist: int = 0
    scored: int = 0            # ideas whose shortlist membership was logged
    taken: int = 0
    closed: int = 0
    wins: int = 0
    returns: list = field(default_factory=list)  # closed entries: pnl / cost
    uses: dict = field(default_factory=dict)     # brief_use -> count (brief arm)

    @property
    def per_pass(self) -> Optional[float]:
        return self.ideas / self.passes if self.passes else None

    @property
    def off_shortlist(self) -> Optional[float]:
        return 1 - self.on_shortlist / self.scored if self.scored else None


def brief_ab(events: list[dict]) -> tuple[list[str], list[str]]:
    """(lines, flags): the A/B by arm from the AI trader's ledger - passes,
    ideas proposed, ideas taken, the share of ideas from outside the brief's
    shortlist (logged in BOTH arms), and the forward results of entries
    (closed round trips: wins and mean return on cost)."""
    arms = {"brief": Arm("brief"), "control": Arm("control")}
    start = None
    for e in events:
        if e.get("event") != "llm_pass" or e.get("brief_arm") not in arms:
            continue
        start = start or str(e.get("at", ""))[:10]
        arm = arms[e["brief_arm"]]
        ideas = e.get("ideas") or []
        arm.passes += 1
        arm.ideas += len(ideas)
        flags = e.get("ideas_on_shortlist") or []
        arm.scored += len(flags)
        arm.on_shortlist += sum(1 for f in flags if f)
        for idea in ideas:
            if e["brief_arm"] == "brief":
                use = str(idea.get("brief_use") or "missing")
                arm.uses[use] = arm.uses.get(use, 0) + 1
    if start is None:
        return [], []
    opened = {e["pid"]: e for e in events if e.get("event") == "position_opened" and e.get("brief_arm") in arms}
    closed = {e["pid"] for e in events if e.get("event") == "position_closed"}
    fills: dict[str, list[dict]] = {}
    for e in events:
        if e.get("event") == "settled" and e.get("pid") in opened and float(e.get("filled_qty") or 0) > 0:
            fills.setdefault(e["pid"], []).append(e)
    for pid, plan in opened.items():
        arm = arms[plan["brief_arm"]]
        arm.taken += 1
        legs = fills.get(pid, [])
        held = sum(float(f["filled_qty"]) * (1 if f["side"] == "buy" else -1) for f in legs)
        if pid not in closed or not legs or abs(held) > 1e-9:
            continue
        cost = sum(float(f["filled_qty"]) * float(f["avg_price"]) * float(f.get("multiplier", 1))
                   for f in legs if f["side"] == "buy")
        pnl = sum(float(f["filled_qty"]) * float(f["avg_price"]) * float(f.get("multiplier", 1))
                  * (1 if f["side"] == "sell" else -1) for f in legs)
        if cost > 0:
            arm.closed += 1
            arm.wins += pnl > 0
            arm.returns.append(pnl / cost)
    lines = [f"RESEARCH BRIEF A/B (since {start}; arm drawn at random per pass):"]
    for arm in arms.values():
        mean = sum(arm.returns) / len(arm.returns) if arm.returns else None
        lines.append(
            f"  {arm.name:8} passes {arm.passes:3}  ideas {arm.ideas:3} ({_ratio(arm.per_pass)}/pass)  taken "
            f"{arm.taken:3}  off the shortlist {_share(arm.off_shortlist)}  closed {arm.closed} "
            f"(won {arm.wins}, mean {_pct(mean)} on cost)"
            + (f"  brief use: {', '.join(f'{k} {v}' for k, v in sorted(arm.uses.items()))}" if arm.uses else ""))
    flags = []
    b, c = arms["brief"], arms["control"]
    if b.passes >= AB_MIN_PASSES and c.passes >= AB_MIN_PASSES and c.per_pass and b.per_pass is not None \
            and b.per_pass < AB_FEWER * c.per_pass:
        flags.append(f"FLAG: the brief arm proposes notably fewer ideas ({b.per_pass:.2f} vs {c.per_pass:.2f} a pass)")
    if b.scored >= AB_MIN_IDEAS and b.off_shortlist is not None and 1 - b.off_shortlist > AB_SHORTLIST:
        flags.append(f"FLAG: the brief arm's ideas are mostly shortlist names ({1 - b.off_shortlist:.0%})")
    if not flags:
        lines.append(f"  no flag (fewer ideas: under {AB_FEWER:.0%} of control's rate at {AB_MIN_PASSES}+ passes "
                     f"each; mostly shortlist: over {AB_SHORTLIST:.0%} at {AB_MIN_IDEAS}+ ideas)")
    return lines + [f"  {f}" for f in flags], flags


#: Theme tags (readings 2026-11-12, later): over about this share of ideas
#: tagged "other", additions to the theme list are proposed - flagged from
#: this many tagged ideas (the minimum is my reading, stated on the card).
OTHER_SHARE = 0.20
OTHER_MIN_IDEAS = 20


def theme_share(events: list[dict]) -> tuple[list[str], list[str]]:
    """(lines, flags): the AI trader's ideas by theme tag since tagging began
    (2026-11-13), the share tagged "other" and the names behind it, so the
    theme list can be extended where the model keeps reaching for none."""
    counts: dict[str, int] = {}
    other: dict[str, int] = {}
    start = None
    for e in events:
        if e.get("event") != "llm_pass":
            continue
        for idea in e.get("ideas") or []:
            theme = idea.get("theme")
            if not theme:
                continue      # proposed before tagging began
            start = start or str(e.get("at", ""))[:10]
            counts[theme] = counts.get(theme, 0) + 1
            if theme == "other":
                symbol = str(idea.get("symbol", "")).upper()
                other[symbol] = other.get(symbol, 0) + 1
    total = sum(counts.values())
    if not total:
        return [], []
    share = counts.get("other", 0) / total
    lines = [f"THEME TAGS (since {start}): {total} ideas; tagged 'other' {counts.get('other', 0)} ({share:.0%})",
             "  " + ", ".join(f"{name} {n}" for name, n in sorted(counts.items(), key=lambda kv: (-kv[1], kv[0])))]
    if other:
        lines.append("  'other' names: " + ", ".join(
            f"{s}" + (f" x{n}" if n > 1 else "") for s, n in sorted(other.items(), key=lambda kv: (-kv[1], kv[0]))))
    flags = []
    if total >= OTHER_MIN_IDEAS and share > OTHER_SHARE:
        flags.append(f"FLAG: {share:.0%} of ideas tagged 'other' ({counts['other']} of {total}): "
                     f"additions to the theme list to be proposed")
    else:
        lines.append(f"  no flag (over {OTHER_SHARE:.0%} 'other' at {OTHER_MIN_IDEAS}+ tagged ideas)")
    return lines + [f"  {f}" for f in flags], flags


def _ratio(value: Optional[float]) -> str:
    return "-" if value is None else f"{value:.2f}"


def _share(value: Optional[float]) -> str:
    return "-" if value is None else f"{value:.0%}"


def momentum_series(lines: Iterable[dict], book: str = "v1.1 live") -> dict[date, float]:
    """The momentum sleeve as a value index from the main book's
    ``data/momentum/daily.jsonl`` (one line per session: each book's
    since-start return): 1.0 at the close before its first trade, then
    1 + since-start at each session."""
    out: dict[date, float] = {}
    started = None
    for line in lines:
        value = (line.get("since") or {}).get(book)
        if value is None or not line.get("day"):
            continue
        started = started or line.get("started")
        out[_parse(line["day"])] = 1.0 + float(value)
    if out and started:
        out[_parse(started) - timedelta(days=1)] = 1.0  # the close before the first trade (on-or-before lookups)
    return dict(sorted(out.items()))


def read_jsonl(path: Path) -> list[dict]:
    if not path.exists():
        return []
    out = []
    with open(path, "r", encoding="utf-8") as handle:
        for line in handle:
            line = line.strip()
            if line:
                out.append(json.loads(line))
    return out
