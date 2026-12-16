"""The Experiments tab's cards (human request 2026-12-09, later): each active
experiment or pending decision from ``config/experiments.yaml``, with its
progress toward the decision point and one sentence of status computed from
the ledgers and the feed's own sections; the closed experiments with their
verdicts.

The feed calls ``compute`` (it can read the main book's files, the web
cannot) and stores the result in ``feed.json``; the web renders it. Pure:
reads what it is given, writes nothing. For the human only: nothing outside
``src/dashboard/`` imports it, and no result here feeds a prompt, a threshold
or a size (Constraint #6).
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any, Optional

#: NYSE full-day closures used only to ESTIMATE when a session count is
#: reached (the card says "about"); the counts themselves are SPY's closes
HOLIDAYS = frozenset(date.fromisoformat(d) for d in (
    "2026-12-25", "2027-01-01", "2027-01-18", "2027-02-15", "2027-03-26", "2027-05-31", "2027-06-18",
    "2027-07-05", "2027-09-06", "2027-11-25", "2027-12-24"))
#: momentum books that are not variants of v1.1
_NOT_SHADOWS = {"SPY", "SPMO", "spmo", "v1.1 live", "v1.1 modelled (plan at closes)"}
MODELLED = "v1.1 modelled (plan at closes)"


def load(path: Path) -> dict:
    import yaml

    return yaml.safe_load(path.read_text(encoding="utf-8")) or {}


# -- small helpers ------------------------------------------------------------------------------

def _date(value: Any) -> Optional[date]:
    if isinstance(value, date):
        return value if not isinstance(value, datetime) else value.date()
    try:
        return date.fromisoformat(str(value)[:10])
    except ValueError:
        return None


def _day(d: date) -> str:
    return f"{d:%b} {d.day}, {d.year}"


def _short(d: date) -> str:
    return f"{d:%b} {d.day}"


def _pct(v: Optional[float]) -> str:
    return "n/a" if v is None else f"{v:+.1%}"


def _per_risk(v: Optional[float]) -> str:
    return "n/a" if v is None else f"{v:+.2f}"


def _mean(values: list) -> Optional[float]:
    known = [v for v in values if v is not None]
    return sum(known) / len(known) if known else None


def add_sessions(start: date, n: int) -> date:
    """The weekday ``n`` sessions after ``start`` (skipping the known
    holidays): an estimate for the card, never a count."""
    d = start
    while n > 0:
        d += timedelta(days=1)
        if d.weekday() < 5 and d not in HOLIDAYS:
            n -= 1
    return d


def sessions_since(spy_days: list[date], start: date, today: date) -> int:
    """Sessions from ``start`` (inclusive) through ``today``: SPY's closes."""
    return sum(1 for d in spy_days if start <= d <= today)


def _since(series: dict[date, float], spy: dict[date, float], start: date) -> tuple[Optional[float], Optional[float]]:
    """An account's return and SPY's from the close before ``start`` to the
    last close (the goals scorecard's window rule)."""
    from lab import goals

    if not series:
        return None, None
    last = max(series)
    ret, a, b = goals.window_return(series, start, last)
    return ret, (None if a is None else goals._spy_between(spy, a, b))


# -- the cards ----------------------------------------------------------------------------------

def compute(config: dict, *, series: dict[str, dict[date, float]], momentum: dict, learning: dict,
            paper: list[dict], live: list[dict], unlock: Optional[dict], today: date) -> dict:
    """``series``: the feed's daily series parsed to dates (``spy``, ``ai``,
    ...). Returns ``{"active": [...], "closed": [...]}``, each card plain data."""
    from lab import twins

    spy = series.get("spy") or {}
    spy_days = sorted(spy)
    began = twins.mirroring_start(live)
    out = []
    for item in config.get("active") or []:
        card = {k: item.get(k) for k in ("id", "title", "question", "measures", "rule")}
        progress = item.get("progress") or {}
        kind = progress.get("kind")
        started = item.get("started")
        if started == "mirroring":
            started = began.date() if began else None
        started = _date(started)
        card["started"] = None if started is None else started.isoformat()
        card.update(fraction=None, count="", due=None, status="")
        try:
            if kind == "sessions":
                start = _date(began.date() if progress.get("start") == "mirroring" and began else progress.get("start"))
                target = int(progress["target"])
                if start is None:
                    card["status"] = "Not started."
                else:
                    n = sessions_since(spy_days, start, today)
                    card["fraction"] = min(1.0, n / target)
                    card["count"] = f"session {n} of {target}"
                    if n < target:
                        due = add_sessions(spy_days[-1] if spy_days else today, target - n)
                        card["due"] = due.isoformat()
                        card["count"] += f", about {_short(due)}"
                    milestone = progress.get("milestone")
                    if milestone and n < int(milestone):
                        card["count"] += f" (first grading at {milestone})"
            elif kind == "days":
                start, until = _date(progress["start"]), _date(progress["until"])
                span = (until - start).days
                card["fraction"] = max(0.0, min(1.0, (today - start).days / span))
                card["count"] = f"{max(0, (today - start).days)} of {span} days, decision {_day(until)}"
                card["due"] = until.isoformat()
                milestone = _date(progress.get("milestone"))
                if milestone and today < milestone:
                    card["count"] += f" (first look {_day(milestone)})"
            elif kind == "proxies":
                target = int(progress["target"])
                c = twins.compare(live, paper, began.date(), today) if began else None
                proxies = [t for t in c.twins if t.copy == "proxy"] if c else []
                card["fraction"] = min(1.0, len(proxies) / target)
                card["count"] = f"{len(proxies)} of {target} trades closed"
                pairs = [t for t in proxies if t.live_r is not None and t.paper_r is not None]
                card["status"] = (f"On {len(pairs)} with both results known, the stock earned "
                                  f"{_per_risk(_mean([t.live_r for t in pairs]))} per unit of risk a trade against the "
                                  f"paper options' {_per_risk(_mean([t.paper_r for t in pairs]))}."
                                  if pairs else "No stand-in trade has closed with both results known yet.")
            elif kind == "unlock":
                target = int(progress["target"])
                if not unlock:
                    card["count"] = f"? of {target} events"
                    card["status"] = "The first count arrives with Friday's weekly report."
                else:
                    n = int(unlock.get("n") or 0)
                    card["fraction"] = min(1.0, n / target)
                    card["count"] = f"{n} of {target} events"
                    net = unlock.get("net")
                    as_of = _date(unlock.get("as_of"))
                    card["status"] = (
                        ("All three conditions are met: a ruling may unlock sizing. " if unlock.get("met") else "")
                        + (f"So far the stocks beat SPY by {net:+.2f} points on average over 5 sessions after "
                           f"costs (the bar is +{float(unlock.get('net_floor') or 0.4):.2f})."
                           if net is not None else "No event has its 5-session result yet.")
                        + (f" Counted {_short(as_of)}." if as_of else ""))
            elif kind == "hypotheses":
                target = int(progress["target"])
                hyps = learning.get("hypotheses") or []
                if not hyps:
                    card["fraction"] = 0.0
                    card["count"] = f"0 of {target} cases"
                    card["status"] = "No rule has been proposed yet: no pattern has passed the statistics bar."
                else:
                    best = max(int(h.get("n") or 0) for h in hyps)
                    card["fraction"] = min(1.0, best / target)
                    card["count"] = f"{best} of {target} cases (the furthest rule)"
                    ahead = sum(1 for h in hyps if h.get("ahead"))
                    eligible = sum(1 for h in hyps if h.get("eligible"))
                    card["status"] = (f"{len(hyps)} rule{'s' if len(hyps) != 1 else ''} in test, {ahead} ahead of the "
                                      f"live version so far" + (f"; {eligible} eligible for your approval" if eligible
                                                                else "") + ".")
            elif kind == "ruling":
                card["fraction"] = 1.0
                card["count"] = "the evidence is in"
                card["status"] = "Waiting for your ruling."
        except Exception as error:  # noqa: BLE001 - one card never blinds the page
            card["status"] = f"Progress could not be computed ({type(error).__name__})."
        extra = _status(item.get("id"), series=series, momentum=momentum, paper=paper, live=live,
                        started=started, today=today)
        if extra:
            card["status"] = (card["status"] + " " + extra).strip()
        out.append(card)
    closed = [{k: c.get(k) for k in ("title", "ran", "verdict")} for c in config.get("closed") or []]
    return {"active": out, "closed": closed}


def _status(key: Optional[str], *, series: dict, momentum: dict, paper: list[dict], live: list[dict],
            started: Optional[date], today: date) -> str:
    """The sentence specific to one experiment, from the feed's own figures."""
    spy = series.get("spy") or {}
    try:
        if key == "planner" and started:
            ret, spy_ret = _since(series.get("ai") or {}, spy, started)
            from dashboard import views

            rows = [r for r in views.trades(paper, live) if r["entry_mode"] == "trigger"
                    and r["opened"].date() >= started and r["closed"] is not None]
            by_setup: dict[str, list] = {}
            for r in rows:
                by_setup.setdefault(r["setup"] or "other", []).append(r["r"])
            most = max(by_setup.items(), key=lambda kv: len(kv[1])) if by_setup else None
            text = f"Since {_short(started)} the AI trader is {_pct(ret)} against SPY's {_pct(spy_ret)}"
            text += (f"; {len(rows)} trades from its plans have closed, averaging "
                     f"{_per_risk(_mean([r['r'] for r in rows]))} per unit of risk" if rows
                     else "; no trade from its plans has closed yet")
            if most:
                text += f"; the busiest setup, {' '.join(most[0].split('_'))}, has {len(most[1])} of the 20 it needs"
            return text + "."
        if key == "live_mirror" and started:
            from lab import twins

            c = twins.compare(live, paper, started, today)
            pairs = [t for t in c.twins if t.live_r is not None and t.paper_r is not None]
            text = (f"On the same {len(pairs)} trades, live earned {_per_risk(_mean([t.live_r for t in pairs]))} per "
                    f"unit of risk a trade and paper {_per_risk(_mean([t.paper_r for t in pairs]))}"
                    if pairs else "No copied trade has closed with both results known yet")
            return text + f"; {len(c.missed)} paper trades were not copied (the Trades tab says why)."
        if key == "fund_book" and started:
            from lab import twins

            closed = [p for p in twins.paper_positions(paper).values()
                      if p["closed"] is not None and p["opened"].date() >= started]
            return (f"Collecting: {len(closed)} AI-trader trade{'s' if len(closed) != 1 else ''} opened since "
                    f"{_short(started)} have closed; the grading splits funds from single names by the broker's "
                    f"asset names.")
        if key in ("momentum_vs_spmo", "momentum_shadows"):
            since = ((momentum or {}).get("daily") or {}).get("since") or {}
            if key == "momentum_vs_spmo":
                live_ret, spmo = since.get("v1.1 live"), since.get("SPMO")
                if live_ret is None or spmo is None:
                    return ""
                lead = "ahead of" if live_ret > spmo else "behind"
                return f"Since Oct 15, v1.1 is {_pct(live_ret)} against SPMO's {_pct(spmo)}: {lead} it so far."
            shadows = {k: v for k, v in since.items() if k not in _NOT_SHADOWS and v is not None}
            base = since.get(MODELLED)
            if not shadows or base is None:
                return ""
            name, value = max(shadows.items(), key=lambda kv: kv[1])
            return (f"The leading variant, {' '.join(name.split('_'))}, is {_pct(value)} since the start against "
                    f"v1.1's {_pct(base)} at the same modelled prices.")
    except Exception as error:  # noqa: BLE001
        return f"(Its status line could not be computed: {type(error).__name__}.)"
    return ""


def nearest(cards: list[dict], today: date) -> Optional[dict]:
    """The next decision due: the earliest estimated date among the cards
    that have one, else None."""
    dated = [(c["due"], c) for c in cards if c.get("due") and c["due"] >= today.isoformat()]
    return min(dated, key=lambda x: x[0])[1] if dated else None
