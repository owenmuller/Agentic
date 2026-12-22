"""The Inbox tab (DASHBOARD OVERHAUL stage 4, human request 2026-12-15;
mockup approved the same day): one card for each thing that needs you, in
plain words, with what happened, what we recommend and its buttons. Below
it, two folds: "Fixed itself" (data that came back, restarts and re-runs that
worked, and, by decision 5, an item the investigator confidently found
nothing to do about) and "Notes" (small things, no action).

The items are the Digest's own (``digest.status``), read live: the fixer's
log clears a dismissed item at once, and the investigator's reports grey an
item it confidently found nothing to do about. The cards say each item's
facts by kind, through templates; a free text (an alert's title, the
investigator's summary, a refusal's reason) is shown only when it passes
the code-speak check, else it stays under Details. Nothing here acts: every
button is a link to the existing preview, report or page.
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Optional

from dashboard import actions, checklists, investigations, plain, shell, views
from dashboard import digest as dg

#: a process's alerts, by the alert ledger's source
SOURCES = {"main": "the main book", "live-mirror": "the live account", "ai-trader": "the AI trader",
           "ai-prep": "the AI trader's evening plan", "ladder": "the leverage ladder", "momentum": "the momentum rules",
           "dashboard": "the dashboard", "scratch": "a test run"}
#: a data source, as people say it (``digest.gap_source``)
FEEDS = {"form_8k": "The company-filings feed", "form4_insiders": "The insider-buying feed",
         "form_13d": "The activist-stake feed", "form_13f": "The fund-holdings feed",
         "congressional": "The Congress-trades feed", "gov_contract_awards": "The government-contracts feed",
         "Alpaca quotes": "Price quotes", "Alpaca options": "Option prices", "X mirrors": "The X posts feed",
         "trump_posts": "The Trump posts feed", "dashboard feed": "The dashboard's data",
         "AI trader planner": "The AI trader's plan", "Finnhub": "The earnings calendar"}
#: a program, as people say it
PROGRAMS = {"agentic-paper": "The main book's trading program", "agentic-lab-ai-trader": "The AI trader",
            "agentic-lab-live-mirror": "The live account's copier", "agentic-lab-ladder": "The leverage ladder",
            "agentic-lab-ai-prep": "The AI trader's evening plan", "agentic-weekly": "The Friday report",
            "agentic-momentum": "The momentum preparation", "agentic-earnings": "The earnings check",
            "agentic-ai-review": "The monthly review", "agentic-backup": "The nightly backup",
            "agentic-overreaction": "The overreaction study", "trading-dashboard": "The dashboard",
            "dashboard-feed": "The dashboard's data", "agentic-fixer": "The self-healing check",
            "agentic-fixer-queue": "The button handler", "agentic-investigator": "The investigator"}
#: a dashboard request, as a verb
VERBS = {"halt": "pause an account", "resume": "resume an account", "restart": "restart a program",
         "deploy": "install a fix", "tighten": "tighten a limit", "dismiss": "dismiss an item",
         "seen": "mark a warning as seen",
         "investigate": "ask the investigator"}
#: how sure the investigator is
SURE = {"high": "it is sure", "medium": "it is fairly sure", "low": "it is not sure"}
#: what the investigator's recommended fix asks of you
FIX_SAYS = {"none": "Nothing to do: the investigator found nothing to fix.",
            "wait": "Wait: the investigator expects it to clear by itself.",
            "restart": "A restart, the investigator says.",
            "human_step": "A step for you: read the investigator's report.",
            "code_change": "A code change: the investigator's report says what and where."}


def clean(text: Any) -> str:
    """The text when it reads as plain words, else empty (it stays under Details)."""
    t = " ".join(str(text or "").split())
    return t if t and not plain.code_speak(t) else ""


def _sentence(text: str) -> str:
    t = text.strip()
    return t if not t or t[-1] in ".!?" else t + "."


def _first_at(item: dg.Item) -> Optional[str]:
    stamps = sorted(str(f.get("at")) for f in item.facts if isinstance(f, dict) and f.get("at"))
    return stamps[-1] if stamps else None


def _program(unit: str) -> str:
    base = unit.split("@", 1)[0].removesuffix(".service").removesuffix(".timer")
    if base.startswith("check-"):
        return "A scheduled check"
    return PROGRAMS.get(base, "A background program")


class Card:
    def __init__(self, head: str, what: str, rec: str, tone: str = "warn"):
        self.head, self.what, self.rec, self.tone = head, what, rec, tone
        self.buttons: list[tuple[str, str, str]] = []     # (kind pri/sec, label, href)


def card_for(item: dg.Item, now: datetime) -> Card:
    """The plain card for one red item, by its kind (the key's first part)."""
    kind = item.key.split(":", 1)[0] if item.key else ("kill" if item.href == "/home" else "")
    facts = [f for f in item.facts if isinstance(f, dict)]
    if facts and facts[0].get("strategy"):
        # the decay alarm recommending "shrink" or "retire" (human ruling 2026-12-21, night): red and
        # counted; the decision is the human's, and nothing changes until it is made
        verdict = str(facts[0].get("verdict"))
        said = str(facts[0].get("sentence") or "").split(" We recommend:")[0].strip()
        name = str(facts[0]["strategy"])
        rec = (f"{'Retire' if verdict == 'retire' else 'Shrink'} it, or decide to keep it as it is. This is a "
               f"warning only: nothing changes until you decide.")
        if name in STRATEGY_RULED:
            rec += " " + STRATEGY_RULED[name]
        rec += (" You marked it seen, so it is no longer counted; it stays here until the check clears, and "
                "counts again if the recommendation gets worse." if facts[0].get("seen") else
                " Tap Seen once you have read it: it stays here until the check clears, but is no longer counted.")
        return Card(f"{STRATEGY_HEAD.get(verdict, 'Worth a look')}: {name}", said, rec, "bad")
    if kind == "kill":
        return _kill(item)
    if kind == "gap":
        name = dg.gap_source(facts[0]) if facts else ""
        feed = FEEDS.get(name, "A data feed")
        where = SOURCES.get(str(facts[0].get("source")) if facts else "", "")
        when = _when(_first_at(item), now)
        n = len(facts)
        return Card(f"{feed} missed data",
                    f"It failed {'once' if n == 1 else f'{n} times'}" + (f", last {when}" if when and n > 1 else "")
                    + (f", in {where}" if where else "") + ". It retries by itself.",
                    "Nothing, unless it happens again tomorrow.")
    if kind == "unit":
        unit = str(facts[0].get("Id")) if facts else ""
        can = bool(item.action)
        return Card(f"{_program(unit)} stopped",
                    "It ended with a failure and has not run again since.",
                    "Approve a restart: it runs once more, and if it fails again it is left for you."
                    if can else "Ask the investigator what happened; a restart for this one is done on the laptop.",
                    "bad")
    if kind == "urgent":
        a = facts[0] if facts else {}
        who = SOURCES.get(str(a.get("source")), "a program")
        title = clean(a.get("title"))
        when = _when(a.get("at"), now)
        return Card(f"An urgent alert from {who}",
                    _sentence(title) if title else "Its words are under Details.",
                    "Read it, then dismiss it or ask the investigator.", "bad")
    if kind == "action":
        a = facts[0] if facts else {}
        verb = VERBS.get(str(a.get("action")), "do something")
        done = a.get("result") if isinstance(a.get("result"), dict) else None
        when = _when(a.get("at"), now)
        if a.get("outcome") == "refused":
            why = clean(a.get("why"))
            return Card(f"A request to {verb} was refused",
                        _cap(_sentence(why)) if why else "The reason is under Details.",
                        "Nothing, if it was you testing. If it wasn't you, pause the accounts on Controls.",
                        "info")
        if done is not None:
            why = clean(done.get("last"))
            return Card(f"Your request to {verb} didn't go through",
                        _cap(_sentence(why)) if why else "The reason is under Details.",
                        "Read the reason, then try again if it still matters.", "info")
        return Card(f"Your request to {verb} didn't finish",
                    "It started, with no result since.", "Ask the investigator what happened.", "warn")
    return Card("Something needs a look", "", "Read the details, then dismiss it or ask the investigator.")


def _kill(item: dg.Item) -> Card:
    text = item.text
    who = next((p for p in ("The live account", "The AI trader", "The main book") if text.startswith(p)),
               text.split("'s ", 1)[0].split(" is ", 1)[0])
    low = text.lower()
    if "halted by hand" in low:
        return Card(f"{who} is paused by hand", "It buys nothing until you resume it.",
                    "Resume it on Controls when you are ready.", "bad")
    if "daily loss limit" in low:
        return Card(f"{who} hit its daily loss limit", "It buys nothing more today; selling still works.",
                    "Nothing: it clears by itself at the next session.", "bad")
    if "has tripped" in low or "tripped:" in low:
        return Card(f"{who}'s safety stop tripped", "It buys nothing until you reset it; selling still works.",
                    "Read why on the account's page, then reset it on Controls when you are ready.", "bad")
    if "close to" in low:
        tail = text.split(":", 1)[1].strip() if ":" in text else ""
        tail = tail.replace("above the level where it stops opening trades", "above the level where it stops buying")
        return Card(f"{who} is close to its safety stop", _sentence(_cap(clean(tail))) if clean(tail) else "",
                    "Nothing yet: it stops buying by itself if it falls further.", "warn")
    return Card(f"{who}: a safety stop needs a look", "", "Look at Controls.", "bad")


def _cap(text: str) -> str:
    return text[:1].upper() + text[1:] if text else text


def buttons(card: Card, item: dg.Item, report: Optional[dict], fix: Optional[dict], waiting: bool) -> None:
    """The recommended button is the blue one: Install, then a restart or
    Controls, else Dismiss."""
    lead = []
    if fix is not None and report is not None and investigations.deploy_problem(fix) is None:
        lead.append(("Install", f"/action?do=deploy&fix={report.get('id')}&commit={fix.get('commit')}"))
    if item.action:
        lead.append(("Approve a restart" if "restart" in item.action else "Controls", item.action))
    if item.key and actions.dismissable(item.key):
        lead.append(("Dismiss", f"/action?do=dismiss&incident={item.key}"))
    strategy = item.facts[0] if item.facts and isinstance(item.facts[0], dict) else {}
    if strategy.get("strategy") and strategy.get("key") and not strategy.get("seen"):
        # human ruling 2026-12-22: Seen, through the same signed request as every button
        lead.append(("Seen", f"/action?do=seen&strategy={strategy['key']}"))
    card.buttons.extend(("pri" if k == 0 else "sec", label, href) for k, (label, href) in enumerate(lead))
    if report is not None:
        card.buttons.append(("sec", "Read the report", f"/investigation?id={report.get('id')}"))
    elif item.key and not waiting:
        card.buttons.append(("sec", "Investigate", f"/action?do=investigate&incident={item.key}"))


def with_report(card: Card, report: Optional[dict], fix: Optional[dict], waiting: bool) -> None:
    """The investigator's word, when there is one: its summary (if plain) and
    how sure it is; its recommendation replaces ours."""
    if waiting and report is None:
        card.what = (card.what + " The investigator is looking into it; its answer appears here in a few "
                     "minutes.").strip()
        return
    if report is None:
        return
    summary = clean(report.get("summary"))
    sure = SURE.get(str(report.get("confidence")), "")
    card.what = (card.what + " " + (f"The investigator says: {_sentence(summary)}" if summary
                                    else "The investigator has written a report.")
                 + (f" ({_cap(sure)}.)" if sure else "")).strip()
    kind = str((report.get("recommended_fix") or {}).get("kind") or "")
    if fix is not None and investigations.deploy_problem(fix) is None:
        card.rec = "Install the fix: its tests passed, and it touches nothing that needs the laptop."
    elif fix is not None:
        card.rec = "Look at the fix it proposed on the laptop; this one cannot be installed from the phone."
    elif kind in FIX_SAYS:
        card.rec = FIX_SAYS[kind]


def _card_html(card: Card, item: dg.Item, now: datetime) -> str:
    when = _first_at(item)
    stamp = plain.when(when, now) if when else ""
    btns = "".join(f'<a class="btn {k}" href="{shell.e(href)}">{shell.e(label)}</a>' for k, label, href in card.buttons)
    raw = f"<p>{shell.e(item.text)}</p>" + (f"<p>Item {shell.e(item.key)}</p>" if item.key else "")
    return (f'<div class="card ic"><div class="ic-top"><span class="ic-dot {card.tone}"></span>'
            f'<b>{shell.e(card.head)}</b><small>{shell.e(stamp)}</small></div>'
            + (f"<p>{shell.e(card.what)}</p>" if card.what else "")
            + f'<p class="rec"><b>We recommend:</b> {shell.e(card.rec)}</p>'
            + (f'<div class="btns">{btns}</div>' if btns else "")
            + f'<details class="details"><summary>Details</summary><div class="det">{raw}</div></details></div>')


STRATEGY_HEAD = {"watch": "Worth watching", "shrink": "Doing worse than usual", "retire": "Far worse than usual"}
#: what the human has already ruled about a strategy's check, said on its red card (static text;
#: human ruling 2026-12-22: the AI trader's check is a warning only, its risk per trade stays at 2%)
STRATEGY_RULED = {"AI trader": "You have ruled that its risk per trade stays at 2% whatever this check says."}


def strategy_section(feed: dict) -> str:
    """The strategy decay alarm (human request 2026-12-21, item 8): a strategy
    or A/B arm whose recent stretch fell below its own normal range, with the
    recommendation. Report only. A "watch" is a grey card here and is never
    counted; a "shrink" or "retire" is a red card under "Needs you" and is
    counted in the red number (human ruling 2026-12-21, night), so it is not
    repeated here."""
    cards = []
    for c in feed.get("decay") or []:
        if c.get("verdict") not in STRATEGY_HEAD or c.get("verdict") in dg.STRATEGY_RED:
            continue
        cards.append(f'<div class="card ic"><div class="ic-top"><span class="ic-dot"></span>'
                     f'<b>{shell.e(STRATEGY_HEAD[c["verdict"]])}: {shell.e(c.get("name", ""))}</b></div>'
                     f'<p>{shell.e(c.get("sentence", ""))}</p></div>')
    return shell.section("Strategy check", "".join(cards), "inbox_strategy") if cards else ""


def _fold(title: str, sub: str, lines: list[str]) -> str:
    body = "".join(f"<li>{line}</li>" for line in lines) or "<li>Nothing.</li>"
    return (f'<details class="card fold"><summary><span class="nm"><b>{shell.e(title)}</b>'
            f"<small>{shell.e(sub)}</small></span>{shell.chev()}</summary><ul>{body}</ul></details>")


def page(src: views.Sources, q: dict, now: datetime) -> str:
    feed = src.feed()
    reports = investigations.read_reports(now=now)
    audit = actions.read_audit(limit=400)
    st = dg.status(feed, now, audit=audit, reports=reports)
    found = investigations.latest(reports)
    waiting = investigations.pending(audit, reports, now)
    count = sum(i.count for i in st.red)
    cards = []
    for item in st.red:
        report = found.get(item.key) if item.key else None
        fix = investigations.read_fix(str(report.get("id", ""))) if report else None
        card = card_for(item, now)
        with_report(card, report, fix, bool(item.key and item.key in waiting))
        buttons(card, item, report, fix, bool(item.key and item.key in waiting))
        cards.append(_card_html(card, item, now))
    if not cards:
        cards.append('<div class="calm card"><i></i>Nothing needs you. Anything that does shows up here, '
                     "and on the Inbox tab's badge.</div>")
    fixed = [i for i in st.notes if i.group == "fixed"]
    notes = [i for i in st.notes if i.group != "fixed"]
    settled = [f"{shell.e(card_for(i, now).head)}: the investigator found nothing to do. "
               f'<a href="/investigation?id={shell.e(r.get("id"))}">Its report</a>' for i, r in st.settled]
    fixed_lines = settled + [_note(i) for i in fixed if "(the investigator found nothing to do)" not in i.text]
    note_lines = [_note(i) for i in notes]
    body = (checklists.section(feed, now)
            + shell.section("Needs you", "".join(cards), "inbox_cards")
            + strategy_section(feed)
            + _fold("Fixed itself", f"{plain.count(len(fixed_lines), 'thing')} in the last day" if fixed_lines
                    else "Nothing in the last day", fixed_lines)
            + _fold("Notes", f"{plain.count(len(note_lines), 'small thing')}, no action" if note_lines
                    else "Nothing", note_lines))
    updated = (f"{plain.count(count, 'thing')} to review" if count else
               "Nothing new to review" if st.red else "Nothing to review")
    return shell.app("/inbox", "Inbox", body, feed, now, count=count, live=False, updated=updated)


def _note(item: Any) -> str:
    """A grey note in plain words: its plain version, else its text when that passes the
    code-speak check, else a plain line with the original under Details."""
    text = item.simple or item.text
    if not plain.code_speak(text):
        return f'<a href="{shell.e(item.href)}">{shell.e(text[:1].upper() + text[1:])}</a>'
    return (f'<a href="{shell.e(item.href)}">A small note; nothing to do.</a>'
            f'<details class="details"><summary>Details</summary>{shell.e(item.text)}</details>')


def _when(stamp: Any, now: datetime) -> str:
    """"today 3:30 PM" inside a sentence (``plain.when`` starts a line)."""
    w = plain.when(stamp, now) if stamp else ""
    return w[:1].lower() + w[1:] if w else ""
