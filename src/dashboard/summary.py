"""The "In short" card on each Advanced page (DASHBOARD OVERHAUL, stage 6,
human ruling 2026-12-16): two or three plain sentences answering "is
everything okay, and is there anything I should know?", above the page's
technical content, which is unchanged.

Templates over the same feed, ledgers and logs the page itself reads; no
model writes them. Every sentence passes the plain-words check (tested on
each page); the detail below the card is not held to it.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta
from typing import Any, Callable, Optional

from dashboard import actions, investigations, plain, shell, views
from dashboard import digest as dg
from dashboard import experiments as ex


def _f(v: Any) -> Optional[float]:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else None


def _pts(a: float, b: float) -> str:
    gap = (a - b) * 100
    return f"{abs(gap):.1f} points {'ahead' if gap >= 0 else 'behind'}"


def _red(feed: dict, now: datetime) -> list[dg.Item]:
    return dg.live_status(feed, now).red


# -- one function a page: (src, now) -> sentences -------------------------------------------

def health(src: views.Sources, now: datetime) -> list[str]:
    from dashboard import tools

    feed = src.feed()
    st = dg.live_status(feed, now)
    units = [i for i in st.red if i.key.startswith("unit:")]
    alerts = [i for i in st.red if i.key.startswith(("urgent:", "gap:", "action:"))]
    fixed = [i for i in st.notes if i.group == "fixed"]
    out = []
    if units:
        names = sorted({tools.PROGRAMS.get(i.key.split(":")[1], ("a background program", ""))[0] for i in units})
        out.append(f"{plain.count(len(units), 'program')} stopped with a fault: {', '.join(names)}. The Inbox says "
                   "what to do.")
    else:
        out.append("Every program is running or waiting for its next run.")
    if alerts:
        out.append(f"{plain.count(len(alerts), 'alert')} from the last day still "
                   f"{'needs' if len(alerts) == 1 else 'need'} a look, each in the Inbox.")
    else:
        out.append("No alert from the last day needs you.")
    if fixed:
        out.append(f"{plain.count(len(fixed), 'thing')} fixed {'itself' if len(fixed) == 1 else 'themselves'} in "
                   "the last day.")
    if feed.get("errors"):
        out.append("Part of this page's data failed to load, so some of it may be out of date.")
    return out[:3]


def learning(src: views.Sources, now: datetime) -> list[str]:
    lr = src.feed().get("learning") or {}
    hyps = [h for h in lr.get("hypotheses") or [] if isinstance(h, dict)]
    book = [p for p in lr.get("playbook") or [] if isinstance(p, dict)]
    out = [f"The learning loop has reviewed {plain.count(int(lr.get('journal') or 0), 'decision')} and graded "
           f"{plain.count(int(lr.get('grades') or 0), 'idea')} so far."]
    ready = [h for h in hyps if h.get("eligible")]
    proposals = [p for p in book if p.get("rule_proposal")]
    if ready:
        out.append(f"{plain.count(len(ready), 'possible lesson')} passed {'its' if len(ready) == 1 else 'their'} "
                   "test and waits for your approval: that is the one thing to decide here.")
    elif hyps:
        ahead = sum(1 for h in hyps if h.get("ahead"))
        out.append(f"{plain.count(len(hyps), 'possible lesson')} {'is' if len(hyps) == 1 else 'are'} being tested "
                   f"on new trades ({ahead} ahead so far); none is ready for a decision.")
    else:
        out.append("No possible lesson is being tested yet: none of the patterns found is strong enough.")
    if proposals:
        out.append(f"{plain.count(len(proposals), 'rule change')} proposed by the loop {'waits' if len(proposals) == 1 else 'wait'} "
                   "for your ruling.")
    elif book:
        out.append(f"{plain.count(len(book), 'lesson')} {'is' if len(book) == 1 else 'are'} in use.")
    else:
        out.append("No lesson is in use yet. Nothing needs you here.")
    return out


def momentum(src: views.Sources, now: datetime) -> list[str]:
    feed = src.feed()
    m = feed.get("momentum") or {}
    daily = m.get("daily") or {}
    since = daily.get("since") or {}
    mine, fund = _f(since.get("v1.1 live")), _f(since.get("SPMO"))
    started = _d(daily.get("started"))
    out = []
    if mine is not None and fund is not None:
        when = f" since they started on {plain.short_day(started)}" if started else " since they started"
        out.append(f"The momentum rules are {plain.pct(mine)}{when}, against {plain.pct(fund)} for SPMO, the "
                   f"momentum fund they must beat: {_pts(mine, fund)}.")
    else:
        out.append("The momentum rules' figures are not in the data yet; they appear after the evening update.")
    held = len(m.get("holdings") or [])
    out.append(f"They hold {plain.count(held, 'stock')}, re-ranked on the first trading day of each month. The "
               "first real verdict comes at 12 months.")
    if any("momentum" in i.text.lower() for i in _red(feed, now)):
        out.append("Something about them needs a look in the Inbox.")
    return out


def experiments(src: views.Sources, now: datetime) -> list[str]:
    data = src.feed().get("experiments") or {}
    active = [c for c in data.get("active") or [] if isinstance(c, dict)]
    closed = data.get("closed") or []
    out = [f"{plain.count(len(active), 'test')} running and {len(closed)} closed with a verdict."]
    due = [c for c in active if (_f(c.get("fraction")) or 0) >= 1]
    if due:
        out.append(f"{plain.count(len(due), 'test')} reached the point where you decide.")
    nxt = ex.nearest(active, now.astimezone(views.NY).date())
    if nxt is not None:
        ask = str(nxt.get("question") or nxt.get("title") or "").rstrip("?.")
        count = str(nxt.get("count") or "")
        tail = f" ({count})" if count and not plain.code_speak(count) else ""
        if ask and not plain.code_speak(ask):
            out.append(f"The next decision: {ask}{tail}.")
    if not due:
        out.append("None is due for a decision today.")
    return out[:3]


def investigation(src: views.Sources, now: datetime) -> list[str]:
    reports = investigations.read_reports(now=now, days=7)
    if not reports:
        return ["The investigator has not looked into anything in the last week.",
                "When something goes wrong, the Inbox offers to ask it."]
    fixes = [f for f in (investigations.read_fix(str(r.get("id", ""))) for r in reports) if f]
    ready = sum(1 for f in fixes if investigations.deploy_problem(f) is None)
    out = [f"The investigator looked into {plain.count(len(reports), 'problem')} in the last week."]
    if fixes:
        out.append(f"{plain.count(len(fixes), 'fix')} {'was' if len(fixes) == 1 else 'were'} proposed: {ready} can "
                   f"be installed from the Inbox, and {len(fixes) - ready} need the laptop.")
    else:
        out.append("None of them needed a change to the code.")
    out.append("Its answer is also on each item in the Inbox.")
    return out


def actions_log(src: views.Sources, now: datetime) -> list[str]:
    week = [a for a in actions.read_audit(limit=400) if (_at(a.at) or now) >= now - timedelta(days=7)]
    pending = len(actions.queued())
    if not week:
        out = ["Nothing has been asked from the dashboard in the last week."]
    else:
        refused = sum(1 for a in week if a.outcome == "refused")
        out = [f"{plain.count(len(week), 'request')} from the dashboard in the last week: "
               f"{len(week) - refused} went through and {refused} {'was' if refused == 1 else 'were'} refused."]
        last = max(week, key=lambda a: str(a.at))
        when = plain.when(last.at, now)
        verb = "was refused" if last.outcome == "refused" else "went through"
        out.append(f"The latest, your request to {dg.ASKED.get(str(last.action), 'do something')}, {verb} "
                   f"({when[:1].lower() + when[1:]}).")
    out.append(f"{plain.count(pending, 'request')} waiting for the fixer now." if pending
               else "Nothing is waiting for the fixer.")
    return out


#: an account's row in the feed, as people say it
ACCOUNT_WORDS = {"ai": "the AI trader", "live": "the live account", "main": "the main paper account",
                 "momentum": "the momentum rules", "ladder": "the leverage ladder"}


def returns(src: views.Sources, now: datetime) -> list[str]:
    rows = [h for h in src.feed().get("home") or [] if h.get("key") in ACCOUNT_WORDS
            and _f(h.get("since")) is not None and _f(h.get("since_spy")) is not None]
    if not rows:
        return ["The accounts' figures are not in the data yet.", "They appear after the dashboard's next update."]
    ahead = [h for h in rows if h["since"] > h["since_spy"]]
    out = [f"Since each started, {len(ahead)} of {len(rows)} accounts are ahead of the S&P 500 over the same days."]
    picks = [h for h in rows if h["key"] in ("ai", "live")]
    if picks:
        out.append("; ".join(f"{_cap(ACCOUNT_WORDS[h['key']]) if k == 0 else ACCOUNT_WORDS[h['key']]} is "
                             f"{plain.pct(h['since'])} against the S&P 500's {plain.pct(h['since_spy'])}"
                             for k, h in enumerate(picks)) + ".")
    falls = [(abs(_f(h.get("max_dd")) or 0), h) for h in rows if _f(h.get("max_dd")) is not None]
    if falls:
        depth, h = max(falls, key=lambda x: x[0])
        out.append(f"The deepest fall from a peak so far is {plain.pct(depth, sign=False)}, in "
                   f"{ACCOUNT_WORDS[h['key']]}.")
    return out


def plan(src: views.Sources, now: datetime) -> list[str]:
    paper = src.ledger("ai-trader")
    today = now.astimezone(views.NY).date()
    day = dg.session_day(paper, today)
    if day is None:
        return ["The AI trader has no plan on record yet.", "Its first plan appears here the evening before it trades."]
    pd = next((p for p in views.plan_days(paper, src.drafts(), {}) if p.day == day), None)
    passes = pd.passes if pd else []
    calls = [views._obj(p.get("regime")) for p in passes]
    call = next((c for c in reversed(calls) if isinstance(c, dict) and c.get("trend")), None) or {}
    trend, risk = dg.TREND_WORDS.get(str(call.get("trend"))), dg.RISK_WORDS.get(str(call.get("risk")))
    said = plain.day_words(day, now.astimezone(plain.PT).date())
    said = said if said in ("Today", "Yesterday") else f"On {said}"
    triggers = pd.triggers if pd else []
    setups = plain.count(len(triggers), "setup")
    out = [f"{said} the AI expected {trend}" + (f", with {risk}," if risk else "") + f" and planned {setups}."
           if trend else f"{said} the AI planned {setups}."]
    if triggers:
        bought = sum(1 for t in triggers if str(t.get("outcome")) == "fired")
        never = sum(1 for t in triggers if str(t.get("outcome")) == "expired")
        other = len(triggers) - bought - never
        parts = [f"{bought or 'none'} led to a purchase", f"{never or 'none'} {'was' if never == 1 else 'were'} "
                 "never reached"] + ([f"{other} ended another way"] if other else [])
        out.append(_cap(", ".join(parts[:-1]) + " and " + parts[-1]) + ".")
    nxt = dg.tomorrow(src.drafts(), day)
    if nxt is not None:
        out.append(f"The plan for {nxt['day']:%A} is written, with {plain.count(nxt['count'], 'possible trade')}.")
    else:
        out.append("The next plan is written the evening before the next session.")
    return out


def overview(src: views.Sources, now: datetime) -> list[str]:
    feed = src.feed()
    # the ladder's row says "no kill switch": its alert is not a safety stop
    kills = [k for k in feed.get("kill") or [] if "kill switch" in str(k.get("label")).lower()
             and "no kill switch" not in str(k.get("label")).lower()]
    on = [k for k in kills if k.get("tripped") or k.get("halted")]
    out = []
    if on:
        out.append(f"{plain.count(len(on), 'safety stop')} {'is' if len(on) == 1 else 'are'} on: buying is "
                   "paused there until you reset it. The Inbox says what to do.")
    else:
        near = [(d, k) for k in kills if (d := _f(k.get("distance"))) is not None]
        if near:
            d, k = min(near, key=lambda x: x[0])
            out.append(f"Every account is clear of its safety stop; the closest is {_owner(k)}, "
                       f"{plain.pct(d, sign=False)} above its line.")
    rows = [h for h in feed.get("home") or [] if _f(h.get("today")) is not None and _f(h.get("today_spy")) is not None]
    if rows:
        better = sum(1 for h in rows if h["today"] > h["today_spy"])
        out.append(f"Today, {better} of {len(rows)} accounts did better than the S&P 500.")
    if feed.get("memo"):
        out.append("This week's portfolio memo is at the bottom of the page.")
    if not out:
        return ["The accounts' figures are not in the data yet.", "They appear after the dashboard's next update."]
    return out if len(out) > 1 else out + ["Nothing else needs you here."]


def _cap(text: str) -> str:
    return text[:1].upper() + text[1:]


def _owner(k: dict) -> str:
    label = str(k.get("label")).lower()
    for part, words in (("ai trader", "the AI trader"), ("live mirror", "the live account"),
                        ("main book", "the main paper account")):
        if part in label:
            return words
    return "one account"


def _d(text: Any) -> Optional[date]:
    try:
        return date.fromisoformat(str(text)[:10])
    except ValueError:
        return None


def _at(text: Any) -> Optional[datetime]:
    try:
        at = datetime.fromisoformat(str(text))
    except ValueError:
        return None
    return at if at.tzinfo else None


#: an Advanced page -> its sentences (the pages listed under More's "Advanced", tested equal)
SUMMARIES: dict[str, Callable[[views.Sources, datetime], list[str]]] = {
    "/health": health, "/learning": learning, "/momentum": momentum, "/experiments": experiments,
    "/investigation": investigation, "/actions": actions_log, "/returns": returns, "/plan": plan,
    "/home": overview,
}


def card(path: str, src: views.Sources, now: datetime) -> str:
    """The card, or nothing for a page without one. A failure in a summary
    never takes the page down: it says so in plain words."""
    fn = SUMMARIES.get(path)
    if fn is None:
        return ""
    try:
        sentences = fn(src, now)
    except Exception:          # noqa: BLE001 - the page below must still render
        sentences = ["The summary could not be worked out just now.", "The detail below is complete."]
    sentences = (sentences + ["Nothing else needs you here."])[:3] if len(sentences) < 2 else sentences[:3]
    held = [s for s in sentences if plain.code_speak(s)]
    shown = [s for s in sentences if not plain.code_speak(s)]
    return ('<section class="card summary" aria-label="In short"><h2>In short</h2>'
            f'<details class="q"><summary aria-label="What is this?" title="What is this?">?</summary>'
            f'<p>{shell.e(_HELP)}</p></details>'
            + "".join(f"<p>{shell.e(s)}</p>" for s in shown)
            + ('<details class="details"><summary>Details</summary>'
               + "".join(f"<p>{shell.e(s)}</p>" for s in held) + "</details>" if held else "")
            + "</section>")


def _help() -> str:
    from dashboard import explain
    return explain.HELP["summary"]


_HELP = _help()
_SECTION = re.compile(r'<section class="card summary".*?</section>', re.S)


def extract(html: str) -> str:
    """The summary card of a rendered page (for the plain-words test)."""
    m = _SECTION.search(html)
    return m.group(0) if m else ""
