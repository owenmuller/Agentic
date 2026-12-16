"""The Trades tab (DASHBOARD OVERHAUL, stage 2; mockups approved 2026-12-15).

A list with filter chips (All, Open, Winners, Losers, Live copies, Not taken,
Main book) and, for each AI-trader trade or idea, a sheet: Why we bought, The
plan, What happened, The lesson, Live account, and the whole case file under
"Details".

The AI's own words (each thesis and lesson) are shown first in a plain-English
rewrite (decision 4; ``dashboard.rewrite``, written by the feed, display only);
the original is always under Details, and a text with no rewrite yet shows
only there. Everything else is code's words from the glossary
(``dashboard.plain``). Read-only, like every page.
"""
from __future__ import annotations

import re
from datetime import date, datetime
from typing import Any, Optional

from dashboard import plain, rewrite, shell, today, views

e = shell.e
CHIPS = (("all", "All"), ("open", "Open"), ("won", "Winners"), ("lost", "Losers"), ("live", "Live copies"),
         ("ideas", "Not taken"), ("main", "Main book"))
TITLES = {"all": "All trades", "open": "Open trades", "won": "Winners", "lost": "Losers",
          "live": "Copied by the live account", "ideas": "Ideas not taken", "main": "The main book's judged trades"}
SHOWN = 40
NOT_WRITTEN = "The plain-English version is still being written; the AI's own words are under Details."


def _f(v: Any) -> Optional[float]:
    try:
        return None if v is None or v == "" else float(v)
    except (TypeError, ValueError):
        return None


def _part(parts: list[dict], name: str) -> Optional[dict]:
    return next(((x.get("data") or {}) for x in parts if x.get("part") == name), None)


def _lesson(parts: list[dict]) -> str:
    return str((_part(parts, "review") or {}).get("lesson") or (_part(parts, "lesson") or {}).get("lesson") or "")


def plain_text(cache: dict, case: str, field: str, text: str) -> Optional[str]:
    """The text to show on the main screen: the kept rewrite, or code's own
    luck lesson as written (already plain); None sends it to Details."""
    if not text or not text.strip():
        return None
    if field == "lesson" and text.strip() == LUCK_LESSON:
        return text.strip()
    return rewrite.lookup(cache, case, field, text)


#: code's own lesson for a luck case (learning.writer.LUCK_LESSON, equal by test): plain already
LUCK_LESSON = "Nothing to learn: the market, not the decision, decided this one."


def _title(symbol: Any) -> str:
    """A ticker as a heading; SPY reads as the S&P 500 on a main screen (the language rules)."""
    sym = str(symbol or "?")
    return "S&P 500" if sym == "SPY" else sym


def _cap(text: str) -> str:
    """The first letter up, the rest as written (str.capitalize would turn AI into ai)."""
    return text[:1].upper() + text[1:]


def _direction(instrument: str) -> str:
    return "down" if instrument == "put" else "up"


def _live_words(lv: dict) -> str:
    if not lv:
        return ""
    if lv.get("copy"):
        return "live: " + ("copied" if lv["copy"] in ("stock", "native", "option") else
                           "bought the stock" if lv["copy"] == "proxy" else "bought the inverse fund")
    if lv.get("skip") == "before mirroring began":
        return ""
    return "live: skipped"


def _row(href: str, title: str, line2: str, line3: str, pill: str, tone_: str) -> str:
    return (f'<li><a href="{e(href)}"><span class="nm"><b>{e(title)}</b><small class="l2">{e(line2)}</small>'
            f'<small>{e(line3)}</small></span><span class="pill {tone_}">{e(pill)}</span>{shell.chev()}</a></li>')


# -- the list -----------------------------------------------------------------------------------

def _trade_rows(rows: list[dict], names: dict, now: datetime, paper: list[dict], live: list[dict]) -> list[str]:
    out = []
    held = [r for r in rows if not r["closed"]]
    for r in rows:
        kind = r["instrument"] or "stock"
        line2 = f"{plain.INSTRUMENT.get(kind, 'Stock')} · {plain.setup(r['setup'], _direction(kind)).lower()}"
        bits = [plain.name(r["symbol"], names), plain.short_day(r["opened"].date(), now.date())]
        if _live_words(r["live"]):
            bits.append(_live_words(r["live"]))
        if r["closed"]:
            pill, tone_ = plain.money(r["pnl"], sign=True), plain.tone(r["pnl"])
        else:
            gain = today._open_gain("ai", paper, live, r) if len(held) == 1 else None
            pill, tone_ = ("Open " + plain.money(gain[0], sign=True), plain.tone(gain[0])) if gain else ("Open", "flat")
        out.append(_row(f"/case?id={r['pid']}", _title(r["symbol"]), line2, " · ".join(bits), pill, tone_))
    return out


def _idea_rows(src: views.Sources, names: dict, now: datetime, start: Optional[date], end: Optional[date]) -> list[str]:
    opened = [r for r in src.library_index() if r.get("event") == "opened" and r.get("kind") == "refused"]
    out = []
    for r in sorted(opened, key=lambda r: str(r.get("at")), reverse=True):
        day = views._local_day(r.get("at"))
        if day is None or (start and day < start) or (end and day > end):
            continue
        parts = src.library_case(str(r.get("folder") or ""))
        prop = (_part(parts, "pre_trade") or {}).get("proposal") or {}
        kind = str(prop.get("instrument") or r.get("instrument") or "stock")
        grade = _part(parts, "grade") or {}
        excess = _f(grade.get("excess"))
        pill, tone_ = (("Not graded", "flat") if excess is None else
                       (f"{'+' if excess > 0 else plain.MINUS if excess < 0 else ''}{abs(excess):.1f} pts", plain.tone(excess)))
        line2 = f"{plain.INSTRUMENT.get(kind, 'Stock')} · not taken"
        line3 = f"{plain.name(prop.get('symbol') or r.get('symbol'), names)} · {plain.short_day(day, now.date())}"
        out.append(_row(f"/case?id={r.get('folder')}", _title(prop.get("symbol") or r.get("symbol")),
                        line2, line3, pill, tone_))
    return out


def _main_rows(feed: dict, cache: dict, names: dict, now: datetime) -> list[str]:
    out = []
    for c in ((feed.get("learning") or {}).get("main_cases")) or []:
        excess = _f(c.get("excess"))
        sym = str(c.get("symbol") or "?")
        case = f"main-{c.get('decision_id')}"
        thesis = plain_text(cache, case, "thesis", str(c.get("thesis") or ""))
        lesson = plain_text(cache, case, "lesson", str(c.get("lesson") or ""))
        verdict, vtone = plain.PROCESS.get(str(c.get("process")), ("", "flat"))
        direction = "a bet it falls" if str(c.get("direction")) in ("short", "puts", "bearish") else "a bet it rises"
        opened = today._d(c.get("opened"))
        pill = "n/a" if excess is None else \
            f"{'+' if excess > 0 else plain.MINUS if excess < 0 else ''}{abs(excess):.1f} pts"
        body = (f"<p>{e(plain.name(sym, names))}: {e(direction)}, from {e(plain.source(c.get('source')))}"
                + (f", bought {e(plain.short_day(opened, now.date()))}" if opened else "") + ".</p>"
                + (f"<p><b>Why:</b> {e(thesis)}</p>" if thesis else "")
                + (f"<p><b>Lesson:</b> {e(lesson)}</p>" if lesson else "")
                + (f'<p><span class="badge {vtone}">{e(verdict)}</span></p>' if verdict else "")
                + '<details class="details"><summary>Details</summary>'
                + f"<p>{e(c.get('thesis') or '')}</p><p>{e(c.get('lesson') or '')}</p>"
                + f"<p>{e(c.get('actual') or '')}</p></details>")
        out.append(f'<li class="mainc"><span class="nm"><b>{e(_title(sym))}</b>{body}</span>'
                   f'<span class="pill {plain.tone(excess)}">{e(pill)}</span></li>')
    return out


def page(src: views.Sources, q: dict, now: datetime) -> str:
    feed = src.feed()
    names = src.asset_names()
    cache = src.rewrites()
    local = now.astimezone(views.NY)
    show = q.get("show") if q.get("show") in dict(CHIPS) else "all"
    start, end = today._d(q.get("from")), today._d(q.get("to"))
    chips = ('<div class="filters" role="tablist">' + "".join(
        f'<a href="/trades?show={k}" class="{"on" if k == show else ""}">{e(label)}</a>' for k, label in CHIPS)
        + "</div>")
    paper, live = src.ledger("ai-trader"), src.ledger("live-mirror")
    rows = views.trades(paper, live)
    month = [r for r in rows if (r["opened"].year, r["opened"].month) == (local.year, local.month)]
    closed = [r for r in rows if r["closed"] and (r["closed"].year, r["closed"].month) == (local.year, local.month)]
    total = sum(r["pnl"] or 0 for r in closed)
    summary = (f'<p class="note">{local:%B}: {len(month)} bought · {sum(1 for r in rows if not r["closed"])} open · '
               f'{len(closed)} closed' + (f', <b class="{plain.tone(total)}">{e(plain.money(total, sign=True))}</b>'
                                          if closed else "") + "</p>")
    if show == "ideas":
        items = _idea_rows(src, names, now, start, end)
        note = ('<p class="note">Ideas the AI proposed that were not bought, each scored when its time was up '
                "against the S&P 500 (points ahead or behind).</p>")
    elif show == "main":
        items = _main_rows(feed, cache, names, now)
        note = ('<p class="note">The main book\'s closed trades that the AI judged, scored against the S&P 500 '
                "over their life.</p>")
    else:
        pick = {"open": lambda r: not r["closed"], "won": lambda r: r["closed"] and (r["pnl"] or 0) > 0,
                "lost": lambda r: r["closed"] and (r["pnl"] or 0) <= 0,
                "live": lambda r: bool(r["live"].get("copy"))}.get(show, lambda r: True)
        chosen = [r for r in rows if pick(r) and (start is None or r["opened"].date() >= start)
                  and (end is None or r["opened"].date() <= end)]
        items = _trade_rows(chosen, names, now, paper, live)
        note = summary
    if not items:
        shown = '<div class="card empty"><p class="note">Nothing here yet.</p></div>'
    else:
        more = ""
        if len(items) > SHOWN and show != "main":
            more = (f'<p class="note">Showing the newest {SHOWN} of {len(items)}.</p>')
        shown = f'<ul class="card list trades">{"".join(items[:SHOWN] if show != "main" else items)}</ul>' + more
    body = chips + shell.section(TITLES[show], note + shown,
                                 {"ideas": "trades_ideas", "main": "trades_main"}.get(show, "trades_list"))
    count = today.red_count(feed, now)
    written = feed.get("written_at")
    updated = f"Updated {plain.when(written, now)}" if written else "No data yet"
    return shell.app("/trades", "Trades", body, feed, now, count=count, live=False,
                     updated=re.sub(r"^Updated Today ", "Updated ", updated))


# -- the sheet ----------------------------------------------------------------------------------

def _row_for(src: views.Sources, pid: str) -> tuple[Optional[dict], list[dict], list[dict]]:
    paper, live = src.ledger("ai-trader"), src.ledger("live-mirror")
    return next((r for r in views.trades(paper, live) if r["pid"] == pid), None), paper, live


def _kv(pairs: list[tuple[str, str]]) -> str:
    return '<dl class="kv">' + "".join(f"<dt>{e(k)}</dt><dd>{e(v)}</dd>" for k, v in pairs if v) + "</dl>"


def _card(title: str, body: str, key: str) -> str:
    return f'<section class="card sh"><h3>{e(title)}{shell.info(key)}</h3>{body}</section>'


def _gap(a: datetime, b: datetime) -> str:
    minutes = int((b - a).total_seconds() // 60)
    if minutes < 60:
        return f"{minutes} min"
    if minutes < 24 * 60:
        return f"{minutes // 60} hr {minutes % 60} min" if minutes % 60 else f"{minutes // 60} hr"
    days = round(minutes / (24 * 60))
    return f"{days} day{'s' if days != 1 else ''}"


def _at(stamp: datetime, now: datetime) -> str:
    """"6:45 AM" today, else "Mon Dec 14 6:45 AM": Pacific."""
    local, here = stamp.astimezone(plain.PT), now.astimezone(plain.PT)
    if local.date() == here.date():
        return plain.clock(stamp)
    return f"{plain.day_words(local.date(), here.date())} {plain.clock(stamp)}"


def _plan_card(r: dict, plan: dict, fills: list[dict], names: dict) -> str:
    kind = r["instrument"] or "stock"
    who = plain.name(r["symbol"], names)
    buys = [x for x in fills if x.get("side") == "buy"]
    qty = sum(_f(x.get("filled_qty")) or 0 for x in buys)
    mult = _f((buys[0] if buys else {}).get("multiplier")) or (100.0 if kind in ("call", "put") else 1.0)
    price = r["entry"]
    stop, target = r["stop"], r["target"]
    pairs = []
    if kind in ("call", "put"):
        under = _f(plan.get("anchor_mid")) or _f(plan.get("trigger_price"))
        n = int(round(qty)) if qty else None
        if price is not None and n:
            pairs.append(("Buy", f"{n} contract{'s' if n != 1 else ''} at {plain.money(price, cents=True)} "
                                 f"({plain.money(price * n * mult)})"))
        falls, rises = ("rises", "falls") if kind == "put" else ("falls", "rises")
        if stop:
            pairs.append(("Sell if wrong", f"if {who} {falls} to {plain.money(stop, cents=True)}"
                          + (f" ({plain.pct(stop / under - 1)})" if under else "")))
        if target:
            pairs.append(("Take profit", f"if {who} {rises} to {plain.money(target, cents=True)}"
                          + (f" ({plain.pct(target / under - 1)})" if under else "")))
        base = under
    else:
        if price is not None and qty:
            shares = f"{qty:,.0f}" if abs(qty - round(qty)) < 1e-6 else f"{qty:,.1f}"
            pairs.append(("Buy", f"{plain.money(price, cents=True)} · {shares} shares ({plain.money(price * qty)})"))
        if stop:
            pairs.append(("Sell if wrong", plain.money(stop, cents=True)
                          + (f" ({plain.pct(stop / price - 1)})" if price else "")))
        if target:
            pairs.append(("Take profit", plain.money(target, cents=True)
                          + (f" ({plain.pct(target / price - 1)})" if price else "")))
        base = price
    if base and stop and target and abs(base - stop) > 1e-9:
        odds = abs(target - base) / abs(base - stop)
        pairs.append(("Odds offered", f"{plain.money(odds, cents=True)} to make for each $1 risked"))
    pairs.append(("Hold for", plain.HORIZON.get(r["horizon"], "")))
    return _card("The plan", _kv(pairs), "trade_plan")


def _happened(r: dict, parts: list[dict], paper: list[dict], now: datetime) -> str:
    opened = r["opened"]
    lines = [f"Bought {_at(opened, now)}."]
    if r["closed"]:
        how = plain.EXIT.get(r["exit_reason"], "closed")
        lines.append(f"It {how} {_at(r['closed'], now)}, {_gap(opened, r['closed'])} later.")
        if r["exit"] is not None:
            lines.append(f"Sold at {plain.money(r['exit'], cents=True)}.")
    else:
        lines.append("Still open.")
    checks = [x.get("data") or {} for x in parts if x.get("part") == "thesis_check"]
    last = next((c for c in reversed(checks) if c.get("verdict") in plain.VERDICT), None)
    if last:
        lines.append(f"Latest check of its reason: {plain.VERDICT[str(last['verdict'])]}.")
    return _card("What happened", f"<p>{e(' '.join(lines))}</p>", "trade_happened")


def _lesson_card(cache: dict, case: str, parts: list[dict], idea: bool) -> str:
    review = _part(parts, "review")
    text = _lesson(parts)
    shown = plain_text(cache, case, "lesson", text)
    if not review and not text:
        return _card("The lesson", '<p class="note">Written after the ' + ("idea is scored." if idea else
                                                                            "trade closes.") + "</p>", "trade_lesson")
    verdict, vtone = plain.PROCESS.get(str((review or {}).get("process")), ("", "flat"))
    body = (f"<p>{e(shown)}</p>" if shown else f'<p class="note">{e(NOT_WRITTEN)}</p>' if text else "")
    if verdict:
        body += f'<p><span class="badge {vtone}">{e(verdict)}</span></p>'
    return _card("The lesson", body, "trade_lesson")


def _live_card(r: dict) -> str:
    lv = r["live"] or {}
    if lv.get("copy"):
        how = {"stock": "Copied.", "native": "Copied.", "proxy": "Bought the stock instead of the option.",
               "inverse": "Bought the inverse fund instead of the put."}.get(str(lv["copy"]), "Copied.")
        qty = _f(lv.get("qty"))
        bought = ""
        if qty and lv.get("entry") is not None:
            unit = "contract" if lv["copy"] == "native" else "share"
            n = f"{qty:,.0f}" if abs(qty - round(qty)) < 1e-6 else f"{qty:,.2f}"
            bought = (f" Bought {n} {unit}{'' if qty == 1 else 's'}"
                      + (f" ({plain.money(lv.get('cost'), cents=True)})" if lv.get("cost") else "")
                      + f" at {plain.money(lv['entry'], cents=True)}")
        if lv.get("closed") and lv.get("exit") is not None:
            bought += f", sold at {plain.money(lv['exit'], cents=True)}"
            if lv.get("pnl") is not None:
                bought += f": {plain.money(lv['pnl'], sign=True, cents=True)}"
            if lv.get("r") is not None:
                bought += f", {plain.per_dollar(lv['r'])}"
        elif not lv.get("closed"):
            bought += "; still open"
        return _card("Live account", f"<p><b>{e(how)}</b>{e(bought)}{'.' if bought else ''}</p>", "trade_live")
    skip = lv.get("skip")
    if skip == "before mirroring began":
        return _card("Live account", '<p class="note">Before the live account started copying.</p>', "trade_live")
    return _card("Live account", f"<p><b>Not copied:</b> {e(plain.SKIP.get(str(skip), 'no reason was recorded'))}.</p>", "trade_live")


def _why_card(cache: dict, case: str, setup_line: str, text: str, foot: str, title: str) -> str:
    shown = plain_text(cache, case, "thesis", text)
    body = f"<p><b>{e(setup_line)}</b></p>"
    body += f"<p>{e(shown)}</p>" if shown else (f'<p class="note">{e(NOT_WRITTEN)}</p>' if text else "")
    if foot:
        body += f'<p class="note">{e(foot)}</p>'
    return _card(title, body, "trade_why")


def _originals(plan_text: str, lesson: str) -> str:
    out = ""
    if plan_text:
        out += f"<h3>The AI's own words: why</h3><p>{e(plan_text)}</p>"
    if lesson:
        out += f"<h3>The AI's own words: the lesson</h3><p>{e(lesson)}</p>"
    return out


def sheet(src: views.Sources, name: str, parts: list[dict], now: datetime, details: str) -> str:
    """One trade or idea, as a sheet: plain words first, the case file under Details."""
    feed = src.feed()
    names = src.asset_names()
    cache = src.rewrites()
    count = today.red_count(feed, now)
    back = '<p class="back"><a href="/trades">&lsaquo; Trades</a></p>'
    if not parts:
        body = back + _card("Nothing here", '<p class="note">Choose a trade or an idea on the Trades tab.</p>', "trade_none")
        return shell.app("/trades", "Trade", body, feed, now, count=count, live=False)
    pre = _part(parts, "pre_trade") or {}
    plan, prop = pre.get("plan") or {}, pre.get("proposal") or {}
    if plan:
        r, paper, live = _row_for(src, name)
        if r is None:          # a case file with no ledger position (never filled): its plan only
            try:
                opened = datetime.fromisoformat(str(plan.get("at"))).astimezone(views.NY)
            except ValueError:
                opened = now.astimezone(views.NY)
            r = {"pid": name, "symbol": plan.get("symbol"), "instrument": plan.get("instrument") or "stock",
                 "setup": plan.get("setup") or "", "horizon": plan.get("horizon") or "", "closed": None,
                 "opened": opened,
                 "entry": None, "exit": None, "stop": _f(plan.get("stop")), "target": _f(plan.get("target")),
                 "pnl": None, "r": None, "exit_reason": "", "live": {}}
            paper, live = [], []
        kind = r["instrument"] or "stock"
        who = plain.name(r["symbol"], names)
        state = "closed" if r["closed"] else "open"
        head = (f'<div class="sheet-h"><h2 class="sym">{e(_title(r["symbol"]))}</h2><p class="note">{e(who)} · '
                f'{e(plain.INSTRUMENT.get(kind, "Stock").lower())} · {e(plain.short_day(r["opened"].date(), now.date()))}'
                f' · {state}</p>')
        review = _part(parts, "review") or {}
        if r["closed"] and r["pnl"] is not None:
            head += f'<p class="big {plain.tone(r["pnl"])}">{e(plain.money(r["pnl"], sign=True))}</p>'
            sub = []
            if r["r"] is not None:
                sub.append(_cap(plain.per_dollar(r["r"])))
            ex = _f(review.get("excess"))
            if ex is not None:
                sub.append(f"{abs(ex):.1f} points {'better' if ex > 0 else 'worse'} than the S&P 500")
            if sub:
                head += f'<p class="vs">{e(" · ".join(sub))}</p>'
        else:
            gain = today._open_gain("ai", paper, live, r) if r["closed"] is None else None
            head += (f'<p class="big {plain.tone(gain[0])}">{e(plain.money(gain[0], sign=True))}</p>'
                     '<p class="vs">So far, still open</p>' if gain else '<p class="big flat">Open</p>')
        head += "</div>"
        setup_line = plain.setup(r["setup"], _direction(kind))
        if plan.get("contrarian"):
            trend = plain.TREND.get(str(plan.get("regime_trend")), "")
            setup_line += f", against the market ({trend.lower()})" if trend else ", against the market"
        foot = " · ".join(x for x in (plain.ORIGIN.get(str(plan.get("origin")), ""),
                                      f"Confidence {plan.get('confidence')} of 100" if plan.get("confidence") is not None
                                      else "") if x)
        fills = [x.get("data") or {} for x in parts if x.get("part") == "fill"]
        body = (back + head + _why_card(cache, name, setup_line + ".", str(plan.get("thesis") or ""), foot,
                                        "Why we bought")
                + _plan_card(r, plan, fills, names) + _happened(r, parts, paper, now)
                + _lesson_card(cache, name, parts, False) + _live_card(r))
        originals = _originals(str(plan.get("thesis") or ""), _lesson(parts))
        title = "Trade"
    else:
        sym = str(prop.get("symbol") or "?")
        kind = str(prop.get("instrument") or "stock")
        refusal = pre.get("refusal") or {}
        day = views._local_day(refusal.get("at")) or now.date()
        grade = _part(parts, "grade") or {}
        excess = _f(grade.get("excess"))
        head = (f'<div class="sheet-h"><h2 class="sym">{e(_title(sym))}</h2><p class="note">{e(plain.name(sym, names))} · '
                f'{e(plain.INSTRUMENT.get(kind, "Stock").lower())} · {e(plain.short_day(day, now.date()))} · not taken</p>')
        if excess is not None:
            head += (f'<p class="big {plain.tone(excess)}">{"+" if excess > 0 else plain.MINUS if excess < 0 else ""}'
                     f'{abs(excess):.1f} points</p><p class="vs">against the S&amp;P 500 when its time was up</p>')
        else:
            head += '<p class="big flat">Not scored yet</p><p class="vs">It is scored when its time is up.</p>'
        head += "</div>"
        why_not = _card("Why it was not bought", f"<p>{e(_cap(plain.refusal(refusal.get('reason'))))}.</p>", "idea_why_not")
        if excess is not None:
            ret, spy = _f(grade.get("return_pct")), _f(grade.get("spy_pct"))
            sessions = grade.get("sessions")
            told = (f"Over {sessions} trading day{'s' if sessions != 1 else ''}, " if sessions else "") + (
                f"the idea {'made' if (ret or 0) >= 0 else 'lost'} {abs(ret or 0):.1f}% while the S&P 500 "
                f"{'rose' if (spy or 0) >= 0 else 'fell'} {abs(spy or 0):.1f}%.")
            verdict = (" Not buying it was right." if excess <= 0 else " Buying it would have done better.")
            outcome = _card("How it would have done", f"<p>{e(told + verdict)}</p>", "idea_outcome")
        else:
            outcome = ""
        setup_line = plain.setup(prop.get("setup"), _direction(kind)) if prop.get("setup") else \
            plain.INSTRUMENT.get(kind, "Stock") + (f", {plain.BET[kind]}" if kind in plain.BET else "")
        body = (back + head + _why_card(cache, name, setup_line + ".", str(prop.get("thesis") or ""),
                                        f"Confidence {prop.get('confidence')} of 100" if prop.get("confidence") is not None
                                        else "", "Why it was proposed")
                + why_not + outcome + _lesson_card(cache, name, parts, True))
        originals = _originals(str(prop.get("thesis") or ""), _lesson(parts))
        title = "Idea not taken"
    body += (f'<details class="details"><summary>Details</summary><div class="det">{originals}{details}</div>'
             "</details>")
    return shell.app("/trades", title, body, feed, now, count=count, live=False)
