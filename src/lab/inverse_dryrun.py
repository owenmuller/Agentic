"""The inverse stand-in's DRY RUN (human ruling 2026-12-02, later, item 4:
"Dry run on the planner replay's bearish trades before enabling").
Read-only: nothing is sent, nothing is written but a scratch report.

For each bearish trade - the planner replay's puts, and (as extra evidence,
reported apart) the paper AI trader's own puts on the four indexes since
2026-10-13 - the live mirror's rule is applied as it would be live:

  stand-in   SPY -> SH, QQQ -> PSQ, IWM -> RWM, DIA -> DOG; any other
             underlying: no stand-in (the put is skipped live, as today)
  levels     the put's UNDERLYING stop and target as fractions of the
             underlying's price at entry (stop a above, target b below),
             applied in mirror to the fund's price at the same minute
             (stop a below, target b above)
  size       2% of the live equity at risk to that stop, inside 18.75% of
             equity (x 0.99), whole shares when one fits, else fractional
  exit       the review-shadows simulator on the FUND's SIP one-minute bars:
             stop first, then target, at the horizon's end; no slippage

Each stand-in's R (the fund's return in R of its stop) is shown beside the
put's own R on its underlying, so the translation's fidelity is visible."""
from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import ROUND_DOWN, Decimal
from typing import Any, Callable, Optional

from lab.live_mirror import INVERSE_STAND_INS
from lab.planner import NY, _ts

CAP = Decimal("0.1875")
RISK = Decimal("0.02")


@dataclass
class Case:
    source: str                 # "planner replay" / "paper AI trader"
    label: str
    underlying: str
    horizon: str
    opened: datetime
    stop_frac: float
    target_frac: float
    put_r: Optional[float] = None      # the put's own R on its underlying
    note: str = ""


@dataclass
class Result:
    case: Case
    stand_in: Optional[str] = None
    price: Optional[float] = None
    shares: Optional[Decimal] = None
    whole: bool = False
    stop: Optional[float] = None
    target: Optional[float] = None
    status: str = ""
    reason: str = ""
    r: Optional[float] = None
    pnl: Optional[float] = None


_ARMED = re.compile(r"armed (\S+) (\S+) put \S+.*?stop ([\d.]+)% target ([\d.]+)%")


def from_replay(rows: list[dict], detail: str) -> list[Case]:
    """The planner replay's bearish trades (its JSON rows; the targets from its detail text)."""
    targets = {m.group(1): float(m.group(4)) / 100 for m in _ARMED.finditer(detail)}
    out = []
    for r in rows:
        if r.get("instrument") != "put":
            continue
        target = r.get("target_frac") or targets.get(r["tid"])
        out.append(Case("planner replay", f"{r['day']} {r['tid']} {r['setup']}", r["symbol"], r["horizon"],
                        datetime.fromisoformat(r["opened"]), float(r["stop_frac"]),
                        float(target) if target else 2 * float(r["stop_frac"]), r.get("r"),
                        "" if target else "target not recorded: 2x the stop assumed"))
    return out


def from_paper(events: list[dict], since: date) -> list[Case]:
    """The paper AI trader's puts on the four indexes since ``since``."""
    from lab.review_shadows import realized

    money = realized(events)
    out = []
    for e in events:
        if e.get("event") != "position_opened" or e.get("instrument") != "put":
            continue
        if str(e.get("symbol", "")).upper() not in INVERSE_STAND_INS or _ts(e["at"]).astimezone(NY).date() < since:
            continue
        anchor, stop, target = (float(e.get(k) or 0) for k in ("anchor_mid", "stop", "target"))
        if not (anchor and stop and target) or e["pid"] not in money:
            continue
        pnl, cost = money[e["pid"]]
        out.append(Case("paper AI trader", f"{e['at'][:10]} {e['pid']} {e.get('occ')}", e["symbol"].upper(),
                        e.get("horizon") or "days", _ts(e["at"]), stop / anchor - 1, 1 - target / anchor,
                        pnl / cost, "put R = the paper option's own P&L / premium"))
    return out


def run(cases: list[Case], minute_bars: Callable[[str, datetime, datetime], list[dict]], sim: Any,
        equity: Decimal) -> list[Result]:
    out = []
    for case in cases:
        res = Result(case)
        fund = INVERSE_STAND_INS.get(case.underlying)
        if fund is None:
            res.status = "skipped"
            res.reason = f"no 1x inverse stand-in for {case.underlying}: the put is skipped live, as today"
            out.append(res)
            continue
        res.stand_in = fund
        bars = minute_bars(fund, case.opened - timedelta(minutes=5), case.opened + timedelta(minutes=1))
        bars = [b for b in bars if _ts(b["t"]) + timedelta(minutes=1) <= case.opened]   # closed by the entry
        if not bars:
            res.status, res.reason = "no_bars", f"no {fund} bar at {case.opened:%Y-%m-%d %H:%M}"
            out.append(res)
            continue
        price = float(bars[-1]["c"])
        res.price = price
        budget = equity * RISK
        shares = budget / (Decimal(str(price)) * Decimal(str(case.stop_frac)))
        cap = equity * CAP * Decimal("0.99") / Decimal(str(price))
        whole = min(shares, cap).to_integral_value(rounding=ROUND_DOWN)
        res.whole = whole >= 1
        res.shares = whole if res.whole else min(shares, cap).quantize(Decimal("0.000001"), ROUND_DOWN)
        res.stop, res.target = price * (1 - case.stop_frac), price * (1 + case.target_frac)
        sim_result = sim.run(fund, "etf", case.horizon, case.opened, price, res.stop, res.target)
        res.status, res.reason = sim_result.status, sim_result.reason or ""
        if sim_result.status == "done":
            res.r = sim_result.ret / case.stop_frac
            res.pnl = float(res.shares) * price * sim_result.ret
        out.append(res)
    return out


def report(results: list[Result], equity: Decimal) -> str:
    lines = [f"INVERSE STAND-IN DRY RUN (ruling 2026-12-02, later, item 4) - live equity ${equity:,.2f}; "
             f"2% at risk, 18.75% cap; read-only", ""]
    for source in ("planner replay", "paper AI trader"):
        rows = [r for r in results if r.case.source == source]
        lines.append(f"{source.upper()} - {len(rows)} bearish trade(s)" +
                     (" (extra evidence, not the ruling's sample)" if source == "paper AI trader" else ""))
        for r in rows:
            c = r.case
            head = f"  {c.label}: {c.underlying} put, stop {c.stop_frac:.2%} / target {c.target_frac:.2%}"
            put = "n/a" if c.put_r is None else f"{c.put_r:+.2f}"
            if r.stand_in is None or r.price is None:
                lines.append(f"{head} -> {r.status}: {r.reason}")
                continue
            size = (f"{r.shares} {'whole' if r.whole else 'fractional'} {r.stand_in} at {r.price:.2f} "
                    f"(${float(r.shares) * r.price:,.2f}), stop {r.stop:.2f}, target {r.target:.2f}")
            outcome = (f"{r.status} {r.reason}" + (f", {r.r:+.2f}R, ${r.pnl:+.2f}" if r.r is not None else ""))
            lines.append(f"{head} -> {size}; {outcome}; the put's own result {put}"
                         + (f" ({c.note})" if c.note else ""))
        done = [r for r in rows if r.r is not None]
        if done:
            lines.append(f"  stand-ins scored: {len(done)}, total {sum(r.r for r in done):+.2f}R, "
                         f"${sum(r.pnl for r in done):+.2f}")
        lines.append("")
    return "\n".join(lines)
