"""The Progress tab (DASHBOARD OVERHAUL stage 3, human request 2026-12-15;
mockup approved the same day): is the AI trader, or the live account, getting
better? One ring for the goals met this month against last month, each goal in
words with last month's figure and an arrow, up to four highlights, and the
experiments as plain questions with a bar. The old report card sits under
Details.

Plain words only (the code-speak test). It reads the feed's goals scorecard
cards (with each goal's unformatted ``figures``), the learning section's
process verdicts by month and the Experiments cards; it computes nothing a
decision reads. For the human only (Constraint #6): nothing outside
``src/dashboard/`` imports it.
"""
from __future__ import annotations

from datetime import date, datetime, timedelta
from typing import Any, Optional

from dashboard import digest as dg
from dashboard import plain, shell, today, views

ACCOUNTS = (("ai", "AI trader"), ("live", "Live"))
#: the goals in the order the scorecard gives them, and which way is better
BETTER_HIGHER = {"return vs SPY": True, "mean R": True, "chasing": False, "rule breaches": False,
                 "max drawdown": False}
MEAN_R_GOAL = 0.20


def _f(value: Any) -> Optional[float]:
    try:
        return None if value is None else float(value)
    except (TypeError, ValueError):
        return None


def _d(text: Any) -> Optional[date]:
    try:
        return date.fromisoformat(str(text)[:10])
    except ValueError:
        return None


def _cap(text: str) -> str:
    return text[:1].upper() + text[1:] if text else text


# -- the scorecard cards ---------------------------------------------------------------------------


def cards_for(feed: dict, acct: str) -> tuple[Optional[dict], Optional[dict], Optional[dict]]:
    """This month's card, last month's and the rolling three months', for
    the AI trader (paper) or the live account."""
    want = "live" if acct == "live" else "paper"
    mine = [c for c in feed.get("goals") or [] if want in str(c.get("account")).lower()]
    month = next((c for c in mine if c.get("label") == "month to date"), None)
    first = _d((month or {}).get("start"))
    prior = None
    if first is not None:
        name = f"{(first - timedelta(days=1)):%B %Y}"
        prior = next((c for c in mine if c.get("label") == name), None)
    rolling = next((c for c in mine if c.get("label") == "3 months"), None)
    return month, prior, rolling


def _goals(card: Optional[dict]) -> dict[str, dict]:
    return {str(g.get("name")): g for g in (card or {}).get("goals") or []}


def _met(card: Optional[dict]) -> tuple[int, int]:
    goals = (card or {}).get("goals") or []
    return (sum(1 for g in goals if g.get("met") is True), sum(1 for g in goals if g.get("met") is not None))


def score(name: str, g: Optional[dict]) -> Optional[float]:
    """One comparable number a goal is judged on (higher or lower is better
    by ``BETTER_HIGHER``), from its figures; None when it has none."""
    fig = (g or {}).get("figures") or {}
    if name == "return vs SPY":
        ret, spy = _f(fig.get("ret")), _f(fig.get("spy"))
        return None if ret is None or spy is None else ret - spy
    if name == "mean R":
        return _f(fig.get("mean"))
    if name == "chasing":
        n = _f(fig.get("n"))
        return None if not n else (_f(fig.get("late")) or 0.0) / n
    if name == "rule breaches":
        return _f(fig.get("broken"))
    if name == "max drawdown":
        return _f(fig.get("dd"))
    return None


#: a change smaller than this is "the same" (by goal: points, per $1, share, count, drop)
SAME = {"return vs SPY": 0.001, "mean R": 0.01, "chasing": 0.005, "rule breaches": 0.5, "max drawdown": 0.001}


def trend(name: str, now: Optional[dict], before: Optional[dict]) -> Optional[str]:
    """up (better), down (worse) or flat, or None when either month has no figure."""
    a, b = score(name, now), score(name, before)
    if a is None or b is None or name not in BETTER_HIGHER:
        return None
    if abs(a - b) < SAME[name]:
        return "flat"
    return "up" if (a > b) == BETTER_HIGHER[name] else "down"


def words(name: str, g: Optional[dict]) -> str:
    """A goal's figure in words: "Up 2.0% while the S&P 500 fell 6.0%"."""
    fig = (g or {}).get("figures") or {}
    if not fig:
        return "Nothing to judge yet"
    if name == "return vs SPY":
        ret, spy = _f(fig.get("ret")), _f(fig.get("spy"))
        return f"{plain.pct(ret)} against the S&P 500's {plain.pct(spy)}"
    if name == "mean R":
        n = int(fig.get("n") or 0)
        return _cap(plain.per_dollar(_f(fig.get("mean")))) + f" on average, over {plain.count(n, 'trade')}"
    if name == "chasing":
        late, n = int(fig.get("late") or 0), int(fig.get("n") or 0)
        return (f"None of {n} bought late" if late == 0 else f"{plain.of(late, n)} bought late")
    if name == "rule breaches":
        broken, checked = int(fig.get("broken") or 0), int(fig.get("checked") or 0)
        return (f"None broken over {plain.count(checked, 'trade')}" if broken == 0
                else f"{plain.count(broken, 'rule')} broken over {plain.count(checked, 'trade')}")
    if name == "max drawdown":
        return f"Worst drop {plain.pct(_f(fig.get('dd')), sign=False)}"
    return "Nothing to judge yet"


ARROW = {"up": '<span class="tr up">▲ better</span>', "down": '<span class="tr down">▼ worse</span>',
         "flat": '<span class="tr flat">= same</span>'}


# -- the sections ----------------------------------------------------------------------------------


def head(month: dict, prior: Optional[dict]) -> str:
    met, judged = _met(month)
    first = _d(month.get("start"))
    name = f"{first:%B}" if first else "this month"
    sub = ""
    if prior is not None:
        pm, pj = _met(prior)
        last = f"{(first - timedelta(days=1)):%B}" if first else "last month"
        sub = (f"Up from {plain.of(pm, pj)} in {last}" if pm < met else f"Down from {plain.of(pm, pj)} in {last}"
               if pm > met else f"The same as {last}")
    state = "na" if not judged else "ok" if met * 2 >= judged else "bad"
    ring = shell.ring(met / judged if judged else 0.0, state, 92, 12, f"{met}/{judged}",
                      f"{plain.of(met, judged)} goals met")
    title = (f"{plain.of(met, judged)} goals met in {name}" if judged
             else f"No goal can be judged yet in {name}")
    return (f'<div class="card prog-head">{ring}<div><b>{shell.e(title)}</b>'
            + (f"<small>{shell.e(sub)}</small>" if sub else "") + "</div></div>")


def goal_rows(month: dict, prior: Optional[dict]) -> str:
    before = _goals(prior)
    last = _d(month.get("start"))
    last_name = f"{(last - timedelta(days=1)):%B}" if last else "Last month"
    rows = []
    for g in month.get("goals") or []:
        name = str(g.get("name"))
        ok = g.get("met")
        state = "ok" if ok is True else "bad" if ok is False else "na"
        full = plain.GOALS.get(name, name)
        ring = shell.ring(1.0 if ok else 0.3 if ok is False else 0.0, state, 56, 8,
                          "✓" if ok else "×" if ok is False else "–",
                          f"{full}: " + ("met" if ok else "missed" if ok is False else "not yet judged"))
        was = before.get(name)
        said = words(name, was)
        prior_line = (f'<small class="mut">{shell.e(last_name)}: {shell.e(said[:1].lower() + said[1:])}</small>'
                      if was is not None else "")
        arrow = ARROW.get(trend(name, g, was) or "", "")
        rows.append(f'<li>{ring}<div class="nm"><b>{shell.e(full)}</b><small>{shell.e(words(name, g))}</small>'
                    f"{prior_line}</div>{arrow}</li>")
    return f'<ul class="card list goals">{"".join(rows)}</ul>'


def _hc(tone: str, title: str, text: str) -> str:
    mark = {"up": "▲", "down": "▼"}.get(tone, "=")
    return (f'<div class="card hc"><span class="tr {tone}">{mark}</span><div><b>{shell.e(title)}</b>'
            f"<p>{shell.e(text)}</p></div></div>")


def highlights(acct: str, month: dict, prior: Optional[dict], process: dict) -> list[str]:
    """Up to four: late entries, against the market, the average trade, and
    (the AI trader only) how often the reasoning held up."""
    out = []
    now, before = _goals(month), _goals(prior)
    first = _d(month.get("start"))
    this, last = (f"{first:%B}", f"{(first - timedelta(days=1)):%B}") if first else ("this month", "last month")

    fig = (now.get("chasing") or {}).get("figures") or {}
    if fig.get("n"):
        late, n = int(fig.get("late") or 0), int(fig["n"])
        pf = (before.get("chasing") or {}).get("figures") or {}
        tail = f" In {last}, {plain.of(int(pf.get('late') or 0), int(pf['n']))} were." if pf.get("n") else ""
        if late == 0:
            out.append(_hc("up", "No late entries this month",
                           f"None of {this}'s {plain.count(n, 'trade')} was bought after the move had already "
                           f"happened.{tail}"))
        else:
            out.append(_hc("down", f"{plain.of(late, n)} trades bought late",
                           f"{plain.of(late, n)} of {this}'s trades were bought after the move had already "
                           f"happened.{tail}"))

    fig = (now.get("return vs SPY") or {}).get("figures") or {}
    ret, spy = _f(fig.get("ret")), _f(fig.get("spy"))
    if ret is not None and spy is not None:
        ahead = ret > spy
        out.append(_hc("up" if ahead else "down", "Ahead of the market" if ahead else "Behind the market",
                       f"{'Up' if ret >= 0 else 'Down'} {plain.pct(abs(ret), sign=False)} this month while the "
                       f"S&P 500 {'rose' if spy >= 0 else 'fell'} {plain.pct(abs(spy), sign=False)}."))

    fig = (now.get("mean R") or {}).get("figures") or {}
    mean = _f(fig.get("mean"))
    if mean is not None:
        n = int(fig.get("n") or 0)
        title = ("The average trade beats the goal" if mean > MEAN_R_GOAL else
                 "The average trade is positive, short of the goal" if mean > 0 else
                 "The average trade is still negative")
        pm = _f(((before.get("mean R") or {}).get("figures") or {}).get("mean"))
        tail = f" {last} {plain.per_dollar(pm)}." if pm is not None else ""
        out.append(_hc("up" if mean > MEAN_R_GOAL else "flat" if mean > 0 else "down", title,
                       f"It {plain.per_dollar(mean)} over {plain.count(n, 'trade')} (the goal is to make "
                       f"{round(MEAN_R_GOAL * 100)}¢).{tail}"))

    if acct == "ai" and first is not None:
        card = reasoning(process, first)
        if card:
            # flagged, it leads (human request 2026-12-15, night)
            out.insert(0, card) if REASONING_FLAG_CLASS in card else out.append(card)
    return out


HELD_WORDS = {"same day": "Closed the same day", "one night": "Held one night", "several days": "Held several days"}


def arms_cards(feed: dict) -> list[str]:
    """The improvement plan's tests (human rulings 2026-12-21): each change
    runs on about half the days, drawn by its own coin, and is compared with
    the days without it. One card a test, the board's own plain sentence."""
    out = []
    for arm in feed.get("arms") or []:
        text = str(arm.get("words") or "")
        head, _, rest = text.partition(": ")
        label = str(arm.get("label") or "").strip()
        title = (label[:1].upper() + label[1:]) if label else "A test"
        out.append(_hc("flat", title, (rest or head) + verdict_words(arm)))
    # the single-company ideas the funds-only test turned away, followed on paper (human ruling
    # 2026-12-21, night): by conviction, the board's own plain sentence
    paper = str((feed.get("bar_shadow") or {}).get("words") or "")
    if paper:
        out.append(_hc("flat", "Funds only (in practice): the ideas turned away, on paper (best case, not "
                               "comparable to real trades)", paper))
    return out


def verdict_words(arm: dict) -> str:
    """When a test can first be ruled on (human ruling 2026-12-22): its 60th
    session (a day counts when a plan was made while the test ran, either
    side of the coin) AND 20 closed trades on each side. The date is the
    feed's estimate."""
    need, side = arm.get("need_sessions"), arm.get("need_side")
    if not need or not side:
        return ""
    sides = arm.get("sides") or {}
    on, off = (int((sides.get(s) or {}).get("measured") or 0) for s in ("on", "off"))
    trades = f"{on} with the change and {off} without so far"
    each = bool(arm.get("per_side"))       # its 60 trading days are needed on EACH side (the past-cases test)
    on_days, off_days = (int((sides.get(s) or {}).get("days") or 0) for s in ("on", "off"))
    try:
        due = date.fromisoformat(str(arm.get("verdict_due")))
    except ValueError:
        due = None
    if int(arm.get("sessions") or 0) < int(need):
        if due is None:
            return ""
        reach = (f"when each side reaches {need} trading days ({on_days} with the change and {off_days} without so "
                 f"far; the rule written before this test began)" if each else f"when it reaches {need} trading days")
        return (f" Earliest verdict: about {due:%B} {due.day}, {due.year}, {reach}, and "
                f"only once each side also has {side} closed trades ({trades}).")
    if min(on, off) < int(side):
        return (f" {'Each side has its' if each else 'Its'} {need} trading days; a verdict waits for {side} closed "
                f"trades on each side ({trades}).")
    return " It has what a verdict needs: it is yours to rule on."


def attribution_cards(feed: dict, acct: str) -> list[str]:
    """Per $1 risked by how long trades were held, and (the AI trader) the
    prices its orders got against the prices they were placed at (human
    request 2026-12-21, item 5). Since each account began: a month is too few."""
    fig = (feed.get("attribution") or {}).get(acct) or {}
    out = []
    held = fig.get("held") or {}
    parts = []
    for key, label in HELD_WORDS.items():
        cell = held.get(key) or {}
        if cell.get("n"):
            parts.append(f"{label}: {plain.per_dollar(_f(cell.get('mean')))} ({plain.count(int(cell['n']), 'trade')}).")
    if parts:
        short, long_ = _f((held.get("same day") or {}).get("mean")), _f((held.get("several days") or {}).get("mean"))
        better = short is not None and long_ is not None and long_ > short
        title = "Trades held longer did better" if better else "By how long trades were held"
        out.append(_hc("up" if better else "flat", title, " ".join(parts) + " Since the account began."))
    slip = fig.get("slippage") or {}
    entry, exit_, stop = (slip.get(k) or {} for k in ("entry", "exit", "stop"))
    if entry.get("n") or exit_.get("n"):
        def cost(verb: str, cell: dict) -> str:
            v = _f(cell.get("mean")) or 0.0
            c = round(abs(v) * 100)
            return (f"{verb} cost nothing" if c == 0 else
                    f"{verb} cost {c}¢ per $1 risked" if v > 0 else f"{verb} saved {c}¢ per $1 risked")
        text = (f"Against the price each order was placed at, {cost('buying', entry)} and "
                f"{cost('selling', exit_)}, on average.")
        if stop.get("n"):
            gap = _f(stop.get("mean")) or 0.0
            text += (f" Stopped-out shares sold {round(abs(gap) * 100)}¢ per $1 risked "
                     f"{'below' if gap > 0 else 'above'} their stop ({plain.count(int(stop['n']), 'trade')}).")
        total = (_f(entry.get("mean")) or 0.0) + (_f(exit_.get("mean")) or 0.0)
        out.append(_hc("down" if total > 0.05 else "flat", "The prices our orders got", text + " Since the account "
                                                                                              "began."))
    return out


#: "reasoning held up" is flagged below this share (human request 2026-12-15, night)
REASONING_FLAG = 0.20
REASONING_FLAG_CLASS = "flagged"


def _months_back(first: date, n: int) -> list[date]:
    out, d = [], first
    for _ in range(n):
        out.insert(0, d)
        d = (d - timedelta(days=1)).replace(day=1)
    return out


def reasoning(process: dict, first: date) -> str:
    """How often the AI trader's own reviews found a trade worked for the
    reason it gave: this month, its trend over up to three months, and a flag
    below ``REASONING_FLAG``. Empty when this month has no reviewed trade."""
    cell = process.get(f"{first:%Y-%m}") or {}
    if not cell.get("n"):
        return ""
    share = cell["right"] / cell["n"]
    months = [(m, process.get(f"{m:%Y-%m}") or {}) for m in _months_back(first, 3)]
    shown = [(m, c["right"] / c["n"]) for m, c in months if c.get("n")]
    tone = "flat"
    if len(shown) >= 2:
        diff = round(shown[-1][1] * 100) - round(shown[-2][1] * 100)
        tone = "up" if diff > 0 else "down" if diff < 0 else "flat"
    title = {"up": "The reasoning held up more often", "down": "The reasoning held up less often",
             "flat": "How often the reasoning held up"}[tone]
    text = (f"Its own reviews found the trade worked for the reason it gave in {round(share * 100)}% of "
            f"{first:%B}'s {plain.count(int(cell['n']), 'reviewed trade')}.")
    trend_line = " → ".join(f"{m:%b} {round(s * 100)}%" for m, s in shown)
    flagged = share < REASONING_FLAG
    mark = {"up": "▲", "down": "▼"}.get(tone, "=")
    return (f'<div class="card hc{" " + REASONING_FLAG_CLASS if flagged else ""}"><span class="tr {tone}">{mark}</span>'
            f"<div><b>{shell.e(title)}</b><p>{shell.e(text)}</p>"
            + (f'<p class="trendline">{shell.e(trend_line)}</p>' if len(shown) >= 2 else "")
            + (f'<span class="badge down">Below {round(REASONING_FLAG * 100)}%: worth a look</span>' if flagged else "")
            + "</div></div>")


def _plain_progress(card: dict, day: date) -> str:
    fraction = _f(card.get("fraction"))
    due = _d(card.get("due"))
    if card.get("count") == "the evidence is in":
        return "The evidence is in: it waits for your decision."
    if fraction is None:
        text = "Not measured yet."
    elif fraction >= 1:
        text = "The evidence is in."
    elif fraction >= 0.75:
        text = "Nearly there."
    elif fraction >= 0.4:
        text = "About halfway."
    elif fraction > 0:
        text = "Early days."
    else:
        text = "Just started."
    when = "" if due is None else f"{due:%b} {due.day}" + (f", {due.year}" if due.year != day.year else "")
    return text + (f" Decision about {when}." if due and (fraction or 0) < 1 else "")


def experiment_rows(feed: dict, day: date) -> str:
    rows = []
    for c in (feed.get("experiments") or {}).get("active") or []:
        question = c.get("question") or c.get("title") or ""
        fraction = max(0.0, min(1.0, _f(c.get("fraction")) or 0.0))
        rows.append(f'<li class="exp"><div class="nm"><b>{shell.e(question)}</b>'
                    f"<small>{shell.e(_plain_progress(c, day))}</small>"
                    f'<div class="bar"><i style="width:{fraction * 100:.0f}%"></i></div>'
                    f'<small class="mut">{shell.e(_cap(str(c.get("count") or "")))}</small></div></li>')
    if not rows:
        return '<div class="card empty">No experiment is running.</div>'
    return f'<ul class="card list exps">{"".join(rows)}<li><a href="/experiments"><span class="nm">Every experiment, in full</span>{shell.chev()}</a></li></ul>'


def details(feed: dict, acct: str) -> str:
    """The old report card, as the scorecard wrote it, behind Details."""
    want = "live" if acct == "live" else "paper"
    parts = []
    for c in [c for c in feed.get("goals") or [] if want in str(c.get("account")).lower()]:
        items = "".join(f"<li>{shell.e(g.get('name'))}: {shell.e(g.get('value'))} "
                        f"({'met' if g.get('met') else 'n/a' if g.get('met') is None else 'missed'})</li>"
                        for g in c.get("goals") or [])
        extra = "".join(f"<li>{shell.e(x)}</li>" for x in (c.get("breaches") or []) + (c.get("notes") or []))
        parts.append(f"<h3>{shell.e(c.get('account'))}, {shell.e(c.get('label'))} ({shell.e(c.get('start'))} to "
                     f"{shell.e(c.get('end'))})</h3><ul>{items}{extra}</ul>")
    cards = (feed.get("experiments") or {}).get("active") or []
    if cards:
        parts.append("<h3>Experiments, as the Experiments tab states them</h3><ul>" + "".join(
            f"<li><b>{shell.e(c.get('title'))}</b>: {shell.e(c.get('status'))}</li>" for c in cards) + "</ul>")
    return ('<details class="details"><summary>Details</summary><div class="det">'
            + ("".join(parts) or "<p>No scorecard in the feed.</p>") + "</div></details>")


def lesson_card(feed: dict, day: date) -> str:
    """This week's lesson (the old Digest's, stage 5): a lesson approved this
    week, else a pattern newly found, else a rule newly under test. Model-
    worded text that is not plain words waits under Details."""
    text = dg.lesson(feed.get("learning") or {}, day)
    link = f'<li><a href="/learning"><span class="nm">Everything it has learned</span>{shell.chev()}</a></li>'
    if text is None:
        lead, held = "Nothing new this week.", ""
    elif plain.code_speak(text):
        lead = "Something new came out of the learning loop this week."
        held = ('<details class="details"><summary>Details</summary><div class="det"><p>'
                f'{shell.e(text)}</p></div></details>')
    else:
        lead, held = text, ""
    return shell.section("This week's lesson", f'<ul class="card list"><li><p class="nm" style="margin:0">'
                         f'{shell.e(lead)}</p></li>{link}</ul>{held}', "progress_lesson")


def page(src: views.Sources, q: dict, now: datetime) -> str:
    feed = src.feed()
    acct = q.get("acct") if q.get("acct") in dict(ACCOUNTS) else "ai"
    count = today.red_count(feed, now)
    seg = shell.seg([(f"/report-card?acct={k}", label) for k, label in ACCOUNTS], dict(ACCOUNTS)[acct])
    month, prior, _rolling = cards_for(feed, acct)
    body = [seg]
    if month is None:
        body.append('<div class="card empty">No goals scorecard yet. It appears after the next update.</div>')
    else:
        body.append(head(month, prior))
        body.append(shell.section("Goals this month", goal_rows(month, prior), "progress_goals"))
        process = (feed.get("learning") or {}).get("process_by_month") or {}
        hl = highlights(acct, month, prior, process)
        if hl:
            body.append(shell.section("Highlights", f'<div class="hcards">{"".join(hl)}</div>', "progress_highlights"))
    where = attribution_cards(feed, acct)
    if where:
        body.append(shell.section("Where the results come from", f'<div class="hcards">{"".join(where)}</div>',
                                  "progress_attribution"))
    tests = arms_cards(feed) if acct == "ai" else []
    if tests:
        body.append(shell.section("Tests on alternate days", f'<div class="hcards">{"".join(tests)}</div>',
                                  "progress_arms"))
    body.append(lesson_card(feed, now.astimezone(views.NY).date()))
    body.append(shell.section("Experiments", experiment_rows(feed, now.astimezone(views.NY).date()),
                              "progress_experiments"))
    body.append('<p class="foot">Judge these over three months, not one.</p>')
    body.append(details(feed, acct))
    return shell.app("/report-card", "Progress", "".join(body), feed, now, count=count, live=False)
