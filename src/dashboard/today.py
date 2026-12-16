"""The Today tab (DASHBOARD OVERHAUL stage 1, human request 2026-12-15;
mockups approved the same day): one account at a time, Robinhood-style.

Live / AI trader / All. For an account: the big balance, its change over
the chosen range, the S&P 500 over the same days, the line with its range
chips (1D 1W 1M 3M ALL), the "needs you" banner, two to four plain
sentences about the day, the goals as rings (tap through to Progress) and
the safety stops. All lists every account with today's change and since
each started.

Read-only, from the same sources as before: the feed, the AI trader's and
the live account's ledgers (the live account's 15-minute ``equity_mark``
rows draw its 1D line, human ruling 2026-12-15), the evening drafts. Every
word comes from ``dashboard.plain``; no model is called.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from typing import Any, Optional

from dashboard import digest as dg
from dashboard import plain, prefs, shell, views

ACCOUNTS = (("live", "Live"), ("ai", "AI trader"), ("all", "All"))
RANGES = (("1d", "1D"), ("1w", "1W"), ("1m", "1M"), ("3m", "3M"), ("all", "ALL"))
RANGE_DAYS = {"1w": 7, "1m": 31, "3m": 92}
RANGE_WORDS = {"1d": "Today", "1w": "Past week", "1m": "Past month", "3m": "Past 3 months"}
HIGHLIGHTS_SHOWN = 4


@dataclass
class Line:
    """An account's figures over one range."""
    value: Optional[float] = None            # the balance now
    base: Optional[float] = None             # the balance at the range's start
    labels: list[str] = field(default_factory=list)
    values: list[float] = field(default_factory=list)
    spy: Optional[list[float]] = None        # the S&P 500 over the same points (daily ranges)
    spy_return: Optional[float] = None
    words: str = ""                          # "Today", "Past month", "Since Oct 13"
    day: Optional[date] = None               # the session day the 1D line shows
    note: str = ""

    @property
    def change(self) -> Optional[float]:
        return None if self.value is None or self.base is None else self.value - self.base

    @property
    def ret(self) -> Optional[float]:
        return None if self.value is None or not self.base else self.value / self.base - 1


def _f(v: Any) -> Optional[float]:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _ny(stamp: Any) -> Optional[datetime]:
    at = plain._dt(stamp)
    return at.astimezone(views.NY) if at else None


def _dated(points: Any) -> dict[date, float]:
    return dg._dated(points or {})


def _spy_between(spy: dict[date, float], a: date, b: date) -> Optional[float]:
    """The S&P 500's return from the close of ``a`` (or the last before it) to
    ``b`` (or the last before it)."""
    first = max((d for d in spy if d <= a), default=None)
    last = max((d for d in spy if d <= b), default=None)
    if first is None or last is None or first >= last:
        return None
    return spy[last] / spy[first] - 1


def _daily(series: dict[date, float], value: Optional[float], day: date, rng: str, start: Optional[date],
           spy: dict[date, float], scale: bool = False) -> Line:
    """A daily range: from the close before the window to today's balance.
    ``scale`` makes an index series (the live account's, so a deposit is
    never a jump) read in dollars, ending at ``value``."""
    line = Line(value=value)
    if not series:
        line.note = "No history yet."
        return line
    last_day = max(series)
    if scale and value is not None and series[last_day]:
        k = value / series[last_day]
        series = {d: v * k for d, v in series.items()}
    if rng == "all":
        first = start if start and start in series else min(series)
        line.words = f"Since {plain.short_day(first, day)}"
        base_day = first
    else:
        cut = day - timedelta(days=RANGE_DAYS[rng])
        base_day = max((d for d in series if d <= cut), default=min(series))
        line.words = RANGE_WORDS[rng]
    days = [d for d in sorted(series) if d >= base_day]
    vals = [series[d] for d in days]
    if value is not None and days and days[-1] < day:
        days.append(day)
        vals.append(value)
    elif value is not None and days:
        vals[-1] = value
    line.base = vals[0] if vals else None
    line.labels = [plain.short_day(d, day) for d in days]
    line.values = vals
    if spy and days:
        spy_days = sorted(spy)

        def at(d: date) -> Optional[float]:
            prior = [x for x in spy_days if x <= d]
            return spy[prior[-1]] if prior else None
        bench = [at(d) for d in days]
        if all(b is not None for b in bench) and bench[0]:
            line.spy = [b / bench[0] - 1 for b in bench]
            line.spy_return = line.spy[-1]
    return line


def _intraday(points: list[tuple[datetime, float]], prior_close: Optional[float], day: date,
              spy: dict[date, float]) -> Line:
    line = Line(value=points[-1][1] if points else prior_close, base=prior_close, day=day)
    line.words = "Today"
    if prior_close is not None:
        line.labels.append("Prior close")
        line.values.append(prior_close)
    for at, v in points:
        line.labels.append(plain.clock(at))
        line.values.append(v)
    if day in spy:
        line.spy_return = _spy_between(spy, day - timedelta(days=1), day)
    if len(line.values) < 2:
        line.note = "The day's line starts at the next session."
    return line


# -- the accounts' figures ------------------------------------------------------------------------


def ai_line(paper: list[dict], feed: dict, rng: str, now: datetime) -> Line:
    snaps = [(at, _f(r.get("equity"))) for r in paper if r.get("event") == "snapshot"
             for at in [_ny(r.get("at"))] if at is not None and _f(r.get("equity")) is not None]
    spy = _dated((feed.get("series") or {}).get("spy"))
    if not snaps:
        return Line(note="No balance recorded yet.")
    day = snaps[-1][0].date()
    if rng == "1d":
        before = [v for at, v in snaps if at.date() < day]
        return _intraday([(at, v) for at, v in snaps if at.date() == day], before[-1] if before else None, day, spy)
    home = {h.get("key"): h for h in feed.get("home") or []}
    line = _daily(_dated((feed.get("series") or {}).get("ai")), snaps[-1][1], day, rng,
                  _d((home.get("ai") or {}).get("start")), spy)
    line.day = day
    return line


def _d(text: Any) -> Optional[date]:
    try:
        return date.fromisoformat(str(text)[:10])
    except ValueError:
        return None


def live_now(live: list[dict], feed: dict) -> tuple[Optional[float], Optional[datetime]]:
    """The live account's latest balance: its newest 15-minute mark or daily
    close, else the feed's last close."""
    best: tuple[Optional[float], Optional[datetime]] = (None, None)
    for r in live:
        if r.get("event") in ("equity_mark", "equity_close", "session_start") and _f(r.get("equity")) is not None:
            at = _ny(r.get("at"))
            if at is not None and (best[1] is None or at >= best[1]):
                best = (_f(r.get("equity")), at)
    if best[0] is None:
        closes = _dated((feed.get("series") or {}).get("live_close"))
        if closes:
            return closes[max(closes)], None
    return best


def live_line(live: list[dict], feed: dict, rng: str, now: datetime) -> Line:
    value, at = live_now(live, feed)
    spy = _dated((feed.get("series") or {}).get("spy"))
    day = at.date() if at else now.astimezone(views.NY).date()
    if rng == "1d":
        start = next((r for r in reversed(live) if r.get("event") == "session_start"
                      and (_ny(r.get("at")) or now).date() == day), None)
        prior = _f((start or {}).get("day_start_equity"))
        if prior is None:
            closes = [r for r in live if r.get("event") == "equity_close" and str(r.get("day")) < day.isoformat()]
            prior = _f(closes[-1].get("equity")) if closes else None
        if prior is None:
            daily = _dated((feed.get("series") or {}).get("live_close"))
            before = [d for d in daily if d < day]
            prior = daily[max(before)] if before else None
        marks = [(a, _f(r.get("equity"))) for r in live if r.get("event") in ("equity_mark", "equity_close")
                 for a in [_ny(r.get("at"))] if a is not None and a.date() == day and _f(r.get("equity")) is not None]
        line = _intraday(sorted(marks, key=lambda x: x[0]), prior, day, spy)
        if not marks:
            line.value = value          # no marks yet (before 2026-12-16): the balance, without a day line
        return line
    home = {h.get("key"): h for h in feed.get("home") or []}
    line = _daily(_dated((feed.get("series") or {}).get("live_index")), value, day, rng,
                  _d((home.get("live") or {}).get("start")), spy, scale=True)
    line.day = day
    return line


# -- the sentences --------------------------------------------------------------------------------


@dataclass(frozen=True)
class Highlight:
    tone: str        # up, down or flat: the dot's colour
    lead: str        # bold, a few words
    text: str


def _plan_day(paper: list[dict], day: date) -> Optional[views.PlanDay]:
    return next((p for p in views.plan_days(paper, {}, {}) if p.day == day), None)


def _regime(paper: list[dict], day: date) -> Optional[dict]:
    regime = None
    for r in paper:
        if r.get("event") == "plan_pass" and views._local_day(r.get("at")) == day:
            got = views._obj(r.get("regime"))
            if isinstance(got, dict) and got.get("trend"):
                regime = got
    return regime


def _bet(row: dict) -> str:
    kind = row.get("instrument") or "stock"
    if kind in plain.BET:
        return f"{plain.INSTRUMENT[kind].lower()}, {plain.BET[kind]}"
    return plain.INSTRUMENT.get(kind, "Stock").lower()


def _cost(paper: list[dict], pid: str) -> Optional[float]:
    total = 0.0
    for r in paper:
        if r.get("event") == "settled" and r.get("pid") == pid and (_f(r.get("filled_qty")) or 0) > 0:
            amount = _f(r.get("filled_qty")) * (_f(r.get("avg_price")) or 0) * (_f(r.get("multiplier")) or 1)
            total += amount if r.get("side") == "buy" else -amount
    return total or None


def _check(paper: list[dict], pid: str, day: date) -> str:
    checks = [r for r in paper if r.get("event") == "thesis_check" and r.get("pid") == pid
              and views._local_day(r.get("at")) == day and r.get("verdict") in plain.VERDICT]
    if not checks:
        return ""
    last = checks[-1]
    n = len(checks)
    times = "Checked " + ("once" if n == 1 else "twice" if n == 2 else f"{n} times") + " today"
    return f" {times}: {plain.VERDICT[str(last['verdict'])]}."


def highlights(acct: str, paper: list[dict], live: list[dict], feed: dict, line: Line, names: dict,
               now: datetime) -> list[Highlight]:
    """Two to four plain sentences about the session: the market, what was
    bought (or that nothing was), what closed and with what result, what is
    still held. Green or red only for a result; everything else grey."""
    day = line.day or now.astimezone(views.NY).date()
    rows = views.trades(paper, live)
    out: list[Highlight] = []
    words = plain.market_words(_regime(paper, day))
    if words:
        spy = line.spy_return if line.words == "Today" else _spy_between(
            _dated((feed.get("series") or {}).get("spy")), day - timedelta(days=1), day)
        tail = (f" The S&P 500 {'rose' if spy > 0 else 'fell'} {plain.pct(abs(spy), 1, False)} today."
                if spy is not None and plain.tone(spy) != "flat" else "")
        out.append(Highlight("flat", words + ".", tail.strip()))
    bought = [r for r in rows if r["opened"].date() == day]
    if acct == "live":
        copied = [r for r in bought if (r.get("live") or {}).get("copy")]
        skipped = [r for r in bought if (r.get("live") or {}).get("skip")
                   and (r.get("live") or {}).get("skip") != "before mirroring began"]
        if copied:
            parts = [f"{plain.name(r['symbol'], names)} ({_bet(r)}"
                     + (f"; {plain.COPY[r['live']['copy']]}" if r["live"]["copy"] in ("proxy", "stand_in", "inverse")
                        else "") + ")" for r in copied]
            out.append(Highlight("flat", f"Bought {plain.listing(parts)}.", ""))
        for r in skipped[:1]:
            why = plain.SKIP.get(str(r["live"]["skip"]), "it was not copied")
            out.append(Highlight("flat", f"Didn't copy {plain.name(r['symbol'], names)}:", f"{why}."))
        if not copied and not skipped:
            out.append(_no_trades(paper, day, names, bool([r for r in rows if r.get("closed")
                                                            and r["closed"].date() == day])))
    else:
        if bought:
            parts = [f"{plain.name(r['symbol'], names)} ({_bet(r)}, "
                     f"{plain.setup(r.get('setup'), r.get('instrument')).lower()})" for r in bought]
            out.append(Highlight("flat", f"Bought {plain.listing(parts)}.", ""))
        else:
            out.append(_no_trades(paper, day, names, bool([r for r in rows if r.get("closed")
                                                            and r["closed"].date() == day])))
    for r in [r for r in rows if r.get("closed") and r["closed"].date() == day]:
        out.append(_closed(acct, r, names))
    held = _holding(acct, paper, live, rows, line, names, day)
    if held is not None:
        out.append(held)
    return out[:HIGHLIGHTS_SHOWN]


def _no_trades(paper: list[dict], day: date, names: dict, exits: bool) -> Highlight:
    pd = _plan_day(paper, day)
    watched = []
    for t in (pd.triggers if pd else []):
        n = plain.name(t.get("symbol"), names)
        if n not in watched:
            watched.append(n)
    lead = "No new trades." if exits else "No trades."
    if watched:
        shown = watched[:3] + ([f"{len(watched) - 3} more"] if len(watched) > 3 else [])
        return Highlight("flat", lead, f"The plan watched {plain.listing(shown)}; none set up.")
    return Highlight("flat", lead, "Nothing set up.")


def _closed(acct: str, r: dict, names: dict) -> Highlight:
    who = plain.name(r["symbol"], names)
    how = plain.EXIT.get(str(r.get("exit_reason") or ""), "closed")
    at = plain.clock(r["closed"])
    if acct == "live":
        lv = r.get("live") or {}
        if lv.get("copy") and lv.get("r") is not None:
            return Highlight(plain.tone(lv["r"]), f"{who} {how}", f"at {at}: {plain.per_dollar(lv['r'])}.")
        return Highlight("flat", f"{who} {how}", f"at {at} (not in the live account).")
    pnl, rr = r.get("pnl"), r.get("r")
    result = []
    if pnl is not None:
        result.append(f"{'up' if pnl > 0 else 'down'} {plain.money(abs(pnl), cents=abs(pnl) < 100)}")
    if rr is not None:
        result.append(plain.per_dollar(rr))
    return Highlight(plain.tone(rr if rr is not None else pnl), f"{who} {how}",
                     f"at {at}" + (f": {', '.join(result)}." if result else "."))


def _holding(acct: str, paper: list[dict], live: list[dict], rows: list[dict], line: Line, names: dict,
             day: date) -> Optional[Highlight]:
    open_rows = [r for r in rows if not r.get("closed")]
    if acct == "live":
        open_rows = [r for r in open_rows if (r.get("live") or {}).get("copy")]
    if not open_rows:
        return None
    if len(open_rows) > 1:
        return Highlight("flat", f"Holding {len(open_rows)}:",
                         plain.listing([plain.name(r["symbol"], names) for r in open_rows]) + ".")
    r = open_rows[0]
    who = plain.name(r["symbol"], names)
    since = f", bought {plain.short_day(r['opened'].date(), day)}" if r["opened"].date() != day else ", bought today"
    gain = _open_gain(acct, paper, live, r)
    text = ""
    if gain is not None:
        g, frac = gain
        text = f"{'up' if g > 0 else 'down'} {plain.money(abs(g), cents=abs(g) < 100)}" + (
            f" ({plain.pct(frac, 1)})" if frac is not None else "") + "."
    check = _check(paper, r["pid"], day)
    return Highlight(plain.tone(gain[0] if gain else None), f"Still holding {who}{since}" + (":" if text else "."),
                     (text + check).strip())


def _open_gain(acct: str, paper: list[dict], live: list[dict], r: dict) -> Optional[tuple[float, Optional[float]]]:
    """The one open position's gain: the account's value less its cash is
    the position's value when it is the only one held."""
    if acct == "live":
        marks = [x for x in live if x.get("event") == "equity_mark"]
        if not marks:
            return None
        m = marks[-1]
        held = m.get("held") or {}
        if len(held) != 1 or m.get("options"):
            return None
        value = (_f(m.get("equity")) or 0) - (_f(m.get("cash")) or 0)
        from lab import twins

        p = twins.live_positions(live).get(r["pid"])
        if p is None or p.get("closed"):
            return None
        cost = sum((_f(x.get("filled")) or 0) * (_f(x.get("price")) or 0) for x in p["entries"])
    else:
        snaps = [x for x in paper if x.get("event") == "snapshot"]
        if not snaps:
            return None
        s = snaps[-1]
        positions = views._obj(s.get("positions")) or []
        if len(positions) != 1:
            return None
        value = (_f(s.get("equity")) or 0) - (_f(s.get("cash")) or 0)
        cost = _cost(paper, r["pid"])
    if not cost:
        return None
    return value - cost, value / cost - 1


# -- the goals and the safety stops ---------------------------------------------------------------


def goals_card(feed: dict, acct: str, today: date) -> str:
    want = "live" if acct == "live" else "paper"
    cards = [c for c in feed.get("goals") or [] if want in str(c.get("account")).lower()]
    month = next((c for c in cards if c.get("label") == "month to date"), None)
    if month is None:
        return ""
    goals = month.get("goals") or []
    cells, met, judged = [], 0, 0
    for g in goals:
        ok = g.get("met")
        state = "ok" if ok is True else "bad" if ok is False else "na"
        met += ok is True
        judged += ok is not None
        short = plain.GOAL_SHORT.get(str(g.get("name")), str(g.get("name")))
        full = plain.GOALS.get(str(g.get("name")), short)
        cells.append(f"<div>{shell.ring(1.0 if ok else 0.3 if ok is False else 0.0, state, 44, 6, '✓' if ok else '×' if ok is False else '–', f'{full}: ' + ('met' if ok else 'missed' if ok is False else 'not yet judged'))}"
                     f"<span>{shell.e(short)}</span></div>")
    first = _d(month.get("start")) or date(today.year, today.month, 1)
    prior_name = f"{(first - timedelta(days=1)):%B %Y}"
    prior = next((c for c in cards if c.get("label") == prior_name), None)
    sub = ""
    if prior is not None:
        pm = sum(1 for g in prior.get("goals") or [] if g.get("met") is True)
        pj = sum(1 for g in prior.get("goals") or [] if g.get("met") is not None)
        sub = f"<small>{(first - timedelta(days=1)):%B}: {plain.of(pm, pj)}</small>"
    body = (f'<a class="card rings-mini" href="/report-card"><div class="rm-head"><b>{plain.of(met, judged)} goals met '
            f'in {first:%B}</b>{sub}{shell.chev()}</div><div class="rm-row">{"".join(cells)}</div></a>')
    return shell.section("Getting better?", body, "today_goals")


#: whose safety stops a kill-switch row of the feed is (its label, lower case)
OWNER = {"ai": "ai trader", "live": "live mirror"}


def safety_card(feed: dict, acct: str) -> str:
    mine = [k for k in feed.get("kill") or [] if OWNER[acct] in str(k.get("label")).lower()]
    stops = [k for k in mine if "kill switch" in str(k.get("label")).lower()]
    daily = [k for k in mine if "daily loss limit" in str(k.get("label")).lower()]
    rows = []
    if stops:
        # two switches guard the live account; the nearer one is the one that matters
        stop = min(stops, key=lambda k: (k.get("distance") if k.get("distance") is not None else 9))
        rows.append(_safety_row("Safety stop", stop, "Trading pauses"))
    if daily:
        rows.append(_safety_row("Daily loss limit", daily[0], "Pauses for the day"))
    if not rows:
        return ""
    return shell.section("Safety stops", '<ul class="card list">' + "".join(rows) + "</ul>", "today_safety")


def _safety_row(title: str, k: dict, verb: str) -> str:
    equity, trip, dist, span = _f(k.get("equity")), _f(k.get("trip")), _f(k.get("distance")), _f(k.get("span")) or 0.12
    if k.get("tripped"):
        sub, frac, cls = "On: trading is paused until you reset it.", 0.0, "bad"
    elif k.get("halted"):
        sub, frac, cls = "Paused by hand.", 0.0, "bad"
    elif trip is None or equity is None:
        sub, frac, cls = "Not set yet.", 0.0, ""
    else:
        away = equity - trip
        sub = f"{verb} below {plain.money(trip, cents=trip < 2000)}: {plain.money(away, cents=away < 100)} away."
        frac = max(0.0, min(1.0, (dist or 0) / span))
        cls = "near" if frac < 0.25 else ""
    return (f'<li><div class="nm"><b>{shell.e(title)}</b><small>{shell.e(sub)}</small></div>'
            f'<div class="gauge" aria-hidden="true"><i class="{cls}" style="width:{frac * 100:.0f}%"></i></div></li>')


# -- the page -------------------------------------------------------------------------------------


def red_count(feed: dict, now: datetime) -> int:
    return sum(i.count for i in dg.live_status(feed, now).red)


def banner(count: int) -> str:
    if not count:
        return '<div class="card calm"><i></i>Nothing needs you.</div>'
    lead = "1 thing needs a look" if count == 1 else f"{count} things need a look"
    return (f'<a class="banner" href="/inbox"><span class="bdot">{count}</span><span><b>{lead}</b>'
            f'<small>Open Inbox to see what happened and what to do</small></span>{shell.chev()}</a>')


def _hero(acct: str, line: Line, rng: str, feed: dict) -> str:
    title = {"live": "Robinhood · real money", "ai": "AI trader · paper money"}[acct]
    if line.value is None:
        return f'<div class="hero"><div class="acct">{title}</div><p class="note">{shell.e(line.note)}</p></div>'
    tone_ = plain.tone(line.ret)
    out = [f'<div class="hero"><div class="acct">{title}</div>',
           f'<div class="big">{plain.money(line.value, cents=line.value < 10_000)}</div>']
    if line.change is not None:
        small = line.ret is not None and abs(line.ret) < 0.00005 and abs(line.change) > 0
        size = "under 0.01%" if small else plain.pct(abs(line.ret or 0), 2, False)
        arrow = "▲" if tone_ == "up" else "▼" if tone_ == "down" else ""
        amount = (plain.money(abs(line.change), cents=True) if arrow
                  else plain.money(round(line.change, 2), sign=True, cents=True))   # flat: the sign says which way
        out.append(f'<div class="chg {tone_}">{arrow} {amount} ({size})'
                   f'<span>{shell.e(line.words)}</span></div>')
    if line.ret is not None and line.spy_return is not None:
        diff = line.ret - line.spy_return
        better = plain.tone(diff)
        verdict = ("about the same as" if better == "flat" else
                   f'<b class="{better}">{plain.points(diff)} {"better" if diff > 0 else "worse"}</b>')
        span = "today" if rng == "1d" else "over the same days"
        out.append(f'<div class="vs">S&amp;P 500 {plain.pct(line.spy_return, 1)} {span}: {verdict}</div>')
    if len(line.values) >= 2 and line.base:
        mine = [v / line.base - 1 for v in line.values]
        texts = [plain.money(v, cents=True) for v in line.values]
        bench_texts = [plain.pct(b, 1) for b in line.spy] if line.spy else None
        out.append(shell.line_chart(line.labels, mine, texts, tone_, line.spy, bench_texts,
                                    label="This account"))
        if rng == "1d" and len(line.labels) > 2:
            mid = line.labels[len(line.labels) // 2]
            out.append(f'<div class="axis"><span>{shell.e(line.labels[1])}</span><span>{shell.e(mid)}</span>'
                       f'<span>{shell.e(line.labels[-1])}</span></div>')
    elif line.note:
        out.append(f'<p class="note">{shell.e(line.note)}</p>')
    out.append(shell.chips([(f"/?acct={acct}&range={key}", label) for key, label in RANGES],
                           dict(RANGES)[rng], tone_))
    out.append("</div>")
    return "".join(out)


def _highlights_card(items: list[Highlight]) -> str:
    li = "".join(f'<li><span class="hl-ic {h.tone}"></span><p><b>{shell.e(h.lead)}</b> {shell.e(h.text)}</p></li>'
                 for h in items)
    return shell.section("Today", f'<ul class="card hl">{li}</ul>', "today_highlights")


# -- the old Digest's parts (stage 5): the session step by step, the next session, the letter --

def session_card(src: views.Sources, now: datetime, names: dict) -> str:
    """The AI trader's latest session in order (``digest.timeline``). A day with
    no purchase is said once, on the Today card above, never again here."""
    paper, live = src.ledger("ai-trader"), src.ledger("live-mirror")
    day = dg.session_day(paper, now.astimezone(views.NY).date())
    if day is None:
        return ""
    rows = views.trades(paper, live)
    plan_day = next((p for p in views.plan_days(paper, src.drafts(), {}) if p.day == day), None)
    events = dg.timeline(rows, plan_day, live, day, names)
    if not events:
        return ""
    items = "".join(f'<li><span class="tm">{shell.e(ev.when)}</span><i class="{ev.tone}"></i>'
                    f'<span>{shell.e(ev.text)}</span></li>' for ev in events)
    here = now.astimezone(plain.PT).date()          # day words where the reader is (the times are Pacific)
    said = plain.day_words(day, here)
    title = ("Step by step" if day == here else "Yesterday, step by step" if said == "Yesterday"
             else f"Last session, {said}")
    return shell.section(title, f'<ul class="card tl">{items}</ul>', "today_timeline")


#: when the evening plan is written (18:30 New York), for the line shown before it exists
PLAN_WRITTEN = (18, 30)


def tomorrow_card(src: views.Sources, now: datetime, names: dict) -> str:
    today = now.astimezone(views.NY).date()
    # the next session is the first one after the last session that ran: after midnight in New York the
    # coming session's draft is dated "today", and it is still the plan to show until that session starts
    last = dg.session_day(src.ledger("ai-trader"), today)
    tm = dg.tomorrow(src.drafts(), last or today, names)
    if tm is None:
        at = datetime(today.year, today.month, today.day, *PLAN_WRITTEN, tzinfo=views.NY)
        return shell.section("Next session", f'<div class="card plain"><p>The plan for the next session is written '
                                             f'at {plain.clock(at)} the evening before.</p></div>', "today_tomorrow")
    here = now.astimezone(plain.PT).date()
    title = ("Tomorrow" if tm["day"] == here + timedelta(days=1) else "Today's plan" if tm["day"] == here
             else f"Next session, {tm['day']:%A}")
    ps = [f"<p>{shell.e(tm['regime'])}</p>"] if tm["regime"] else []
    if tm["scenarios"]:
        more = f" ({len(tm['scenarios'])} of {tm['count']})" if tm["count"] > len(tm["scenarios"]) else ""
        ps.append(f'<p class="sub">The setups it will wait for{more}:</p>')
        ps += [f"<p>{shell.e(s)}</p>" for s in tm["scenarios"]]
    else:
        reason = tm["none_reason"].rstrip(".")
        ps.append(f"<p>No setups planned{': ' + shell.e(reason) if reason else ''}.</p>")
    return shell.section(title, f'<div class="card plain">{"".join(ps)}</div>', "today_tomorrow")


def letter_card(feed: dict, today: date) -> Optional[tuple[bool, str]]:
    """The week's letter: (final, html). Final from Friday 17:00 New York until
    the next Monday, else the week so far; None without a letter this week.
    A sentence that is not plain words (a model-worded lesson) waits under
    Details."""
    lt = feed.get("letter") or {}
    week = _d(lt.get("week"))
    sentences = [str(s) for s in lt.get("sentences") or []]
    if not sentences or week is None or not week <= today < week + timedelta(days=7):
        return None
    final = bool(lt.get("final"))
    shown = [s for s in sentences if not plain.code_speak(s)]
    held = [s for s in sentences if plain.code_speak(s)]
    sub = ("The week's summary, written from its records after Friday's close." if final
           else "The week so far, from its records. The finished letter comes after Friday's close.")
    body = (f'<div class="card plain"><p class="sub">{shell.e(sub)}</p>'
            + "".join(f"<p>{shell.e(s)}</p>" for s in shown) + "</div>")
    if held:
        body += ('<details class="details"><summary>Details</summary><div class="det">'
                 + "".join(f"<p>{shell.e(s)}</p>" for s in held) + "</div></details>")
    return final, shell.section("This week's letter" if final else "This week so far", body, "today_letter")


def growth_card(feed: dict, today: date) -> str:
    """Each account since it started against the S&P 500, every line joining
    the S&P 500's at its own first day (``digest.chart``)."""
    lines, _ = dg.chart(feed.get("series") or {})
    if len(lines) < 2:
        return ""
    *accounts, (bench_label, _, bench) = lines
    days = sorted({d for _, _, pts in lines for d in pts})
    grow = [(label, slot, {d: v / 100.0 - 1 for d, v in pts.items()}) for label, slot, pts in accounts]
    chart = shell.multi_chart(days, grow, (bench_label, {d: v / 100.0 - 1 for d, v in bench.items()}),
                              lambda d: plain.short_day(d, today))
    if not chart:
        return ""
    note = ('<p class="foot">Each line starts on the S&amp;P 500\'s dashed line on its own first day, so the gap '
            'between them is how it has done since.</p>')
    return shell.section("Growth since each started", f'<div class="card" style="padding:8px 12px">{chart}</div>'
                         + note, "today_chart")


def account(acct: str, src: views.Sources, feed: dict, rng: str, now: datetime, count: int) -> str:
    paper, live = src.ledger("ai-trader"), src.ledger("live-mirror")
    line = live_line(live, feed, rng, now) if acct == "live" else ai_line(paper, feed, rng, now)
    if line.day is None:
        line.day = now.astimezone(views.NY).date()
    names = src.asset_names()
    items = highlights(acct, paper, live, feed, line, names, now)
    today = now.astimezone(views.NY).date()
    letter = letter_card(feed, today)
    lead = letter[1] if letter and letter[0] else ""             # the finished letter leads, Friday evening to Monday
    session = (session_card(src, now, names) + tomorrow_card(src, now, names)) if acct == "ai" else ""
    return (_hero(acct, line, rng, feed) + banner(count) + lead + (_highlights_card(items) if items else "")
            + session + goals_card(feed, acct, today) + safety_card(feed, acct))


ALL_ROWS = (("live", "Live account", "Robinhood · real money", "live_index"),
            ("ai", "AI trader", "Paper", "ai"),
            ("momentum", "Momentum rules", "Paper · in the main book", "momentum"),
            ("main", "Main book", "Paper · rule-based", "main"),
            ("ladder", "Leverage ladder", "Paper · the benchmark", "ladder"))


def all_accounts(src: views.Sources, feed: dict, now: datetime, count: int) -> str:
    home = {h.get("key"): h for h in feed.get("home") or []}
    series = feed.get("series") or {}
    spy = _dated(series.get("spy"))
    today = now.astimezone(views.NY).date()
    month_ago = today - timedelta(days=31)
    values = {"live": live_now(src.ledger("live-mirror"), feed)[0]}
    snaps = [r for r in src.ledger("ai-trader") if r.get("event") == "snapshot"]
    values["ai"] = _f(snaps[-1].get("equity")) if snaps else None
    for key in ("main", "ladder"):
        s = _dated(series.get(key))
        values[key] = s[max(s)] if s else None
    rows, since = [], []
    for key, title, sub, skey in ALL_ROWS:
        h = home.get(key) or {}
        s = _dated(series.get(skey))
        spark = shell.spark([v for d, v in sorted(s.items()) if d >= month_ago])
        value = values.get(key)
        t = _f(h.get("today"))
        pill = (f'<span class="pill {plain.tone(t)}">{plain.pct(t, 2)}</span>' if t is not None else "")
        rows.append(f'<li><div class="nm"><b>{shell.e(title)}</b><small>{shell.e(sub)}</small></div>{spark}'
                    f'<div class="rt"><b>{plain.money(value, cents=value < 2000) if value is not None else ""}</b>'
                    f'{pill}</div></li>')
        if h.get("since") is not None:
            vs = _f(h.get("since_vs_spy"))
            start = _d(h.get("start"))
            gap = (f'<small class="{plain.tone(vs)}">{plain.points(vs)} '
                   f'{"ahead of" if (vs or 0) > 0 else "behind"} the S&amp;P 500</small>' if vs is not None else "")
            since.append(f'<li><div class="nm"><b>{shell.e(title)}</b><small>since '
                         f'{plain.short_day(start, today) if start else "the start"}</small></div>'
                         f'<div class="rt2"><b class="{plain.tone(_f(h.get("since")))}">{plain.pct(_f(h.get("since")), 1)}'
                         f'</b>{gap}</div></li>')
    spy_today = _spy_between(spy, today - timedelta(days=1), max(spy)) if spy else None
    sp = (f'<p class="note">S&amp;P 500 today <b class="{plain.tone(spy_today)}">{plain.pct(spy_today, 2)}</b></p>'
          if spy_today is not None else "")
    letter = letter_card(feed, today)
    return (sp + banner(count) + (letter[1] if letter and letter[0] else "")
            + shell.section("Today", f'<ul class="card list">{"".join(rows)}</ul>'
                            '<p class="foot">Lines: the past month. The main book is as of its last close.</p>',
                            "today_accounts")
            + (shell.section("Since each started", f'<ul class="card list">{"".join(since)}</ul>', "today_since")
               if since else "")
            + growth_card(feed, today)
            + (letter[1] if letter and not letter[0] else ""))


def page(src: views.Sources, q: dict, now: datetime) -> str:
    """Today. With no account or range in the address, Settings' choices
    (``prefs``, from the browser's own cookie) pick them."""
    feed = src.feed()
    mine = q.get("_prefs") or prefs.Prefs()
    acct = q.get("acct") if q.get("acct") in dict(ACCOUNTS) else mine.acct
    rng = q.get("range") if q.get("range") in dict(RANGES) else mine.rng
    count = red_count(feed, now)
    seg = shell.seg([(f"/?acct={key}" + (f"&range={rng}" if key != "all" else ""), label)
                     for key, label in ACCOUNTS], dict(ACCOUNTS)[acct])
    body = seg + (all_accounts(src, feed, now, count) if acct == "all"
                  else account(acct, src, feed, rng, now, count))
    written = feed.get("written_at")
    updated = f"Updated {plain.when(written, now)}" if written else "No data yet"
    local = now.astimezone(views.NY)
    live = local.weekday() < 5 and (9, 25) <= (local.hour, local.minute) <= (16, 15)
    return shell.app("/", "Today", body, feed, now, count=count, live=live,
                     updated=re.sub(r"^Updated Today ", "Updated ", updated))
