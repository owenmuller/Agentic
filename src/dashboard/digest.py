"""What the old Digest computed, now read by the overhauled tabs: the red
items (``status``, the Inbox's and the investigator's), the session's
timeline and the next session's plan (Today), the chart since each start
and the weekly letter's lesson (Today and Progress).

Pure functions over what the other pages already read: the feed, the AI
trader's and the live mirror's ledgers, and the evening drafts. No model
call and no new source: every sentence is a template filled from the
record, never "R" (``plain`` rewrites any figure that slips through,
including model-worded lesson text).
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from typing import Any, Iterable, Optional

from dashboard import actions, investigations, plain as words, views

#: a switch is NEAR once the equity has used three quarters of its room:
#: within a quarter of the switch's own span of the level where it trips
#: (3% for a 12% switch, 1% for the 4% daily loss limit)
NEAR_SHARE = 0.25
DEFAULT_SPAN = 0.12
URGENT_SHOWN = 3
SCENARIOS_SHOWN = 3


@dataclass(frozen=True)
class Item:
    text: str
    href: str
    count: int = 1
    #: an action's preview (step 5b): a GET that renders what would happen
    action: str = ""
    action_label: str = ""
    #: the incident's key (step 6a: ``investigations.key``), for its diagnosis and the Investigate link
    key: str = ""
    #: the records behind the item, for the investigator (never rendered)
    facts: tuple = field(default=(), compare=False)
    #: a grey note's fold on the Inbox (stage 4): "fixed" for what fixed itself, else a note
    group: str = ""
    #: the same note in plain words, for the Inbox (the overhaul's language rules); empty: ``text`` is plain
    simple: str = ""


#: a dashboard request in words, for the Inbox's grey notes
ASKED = {"restart": "restart a stopped program", "halt": "pause an account", "resume": "resume an account",
         "deploy": "install a fix", "install": "install a fix", "tighten": "tighten a limit",
         "investigate": "ask the investigator", "reply": "reply to the investigator", "dismiss": "dismiss an item",
         "seen": "mark a warning as seen"}
DONE = {"restarted": "went through", "started": "started", "waiting": "is waiting for its time window",
        "expired": "expired before it could run"}


def _asked(a: dict, outcome: str, when: datetime, now: datetime) -> str:
    at = words.when(when, now)
    return (f"Your request to {ASKED.get(str(a.get('action')), 'do something')} {outcome} "
            f"({at[:1].lower() + at[1:]}).")


_R = re.compile(r"([+\-−]?\d+(?:\.\d+)?)\s?R\b")


def plain(text: str) -> str:
    """Any "+0.84R" becomes "+0.84 per unit of risk"."""
    return _R.sub(r"\1 per unit of risk", text)


def _at(stamp: Any) -> Optional[datetime]:
    try:
        at = datetime.fromisoformat(str(stamp))
    except (TypeError, ValueError):
        return None
    return at if at.tzinfo else datetime.combine(at.date(), at.time(), timezone.utc)


def data_gap(alert: dict) -> bool:
    """A data-gap card (No Silent Data Gaps): typed DATA:..., or titled "data missing"."""
    return str(alert.get("type", "")).startswith("DATA") or "data missing" in str(alert.get("title", "")).lower()


_SUMMARY = re.compile(r"Quote quality: (\d+) holdings? quoted")
_PER_SYMBOL = re.compile(r"Quote quality: (\S+) quoted")


def wide_quotes(alert: dict) -> bool:
    """A quote-quality card: wide quotes the quote rule already handles
    (valuation skipped, the last mark stands, stops on the last trade)."""
    return (str(alert.get("type", "")).startswith("DATA:Quote quality")
            or "(quote quality)" in str(alert.get("title", "")).lower())


def wide_quote_count(cards: list[dict]) -> int:
    """Holdings quoted wide: the newest daily summary's count, else the
    distinct symbols of the per-symbol cards sent before it existed."""
    for a in cards:                         # newest first (the feed's order)
        m = _SUMMARY.search(str(a.get("type", "")))
        if m:
            return int(m.group(1))
    symbols = {m.group(1) for a in cards if (m := _PER_SYMBOL.search(str(a.get("type", ""))))}
    return len(symbols) or len(cards)


_NOTHING_DUE = re.compile(r"no usable quote for (\S+)")


def quote_gap_nothing_due(alert: dict) -> bool:
    """A missing quote nothing waits on (human ruling 2026-12-09, late night):
    the main session's own test found the symbol held only by the mechanical
    arm or the momentum sleeve, with no order, rebalance or exit due on it.
    Every other missing-quote card ("Alpaca quotes") stays red."""
    return (str(alert.get("type", "")).startswith("DATA:Alpaca quotes, nothing due")
            or "(alpaca quotes, nothing due)" in str(alert.get("title", "")).lower())


#: the planner's card when no contract clears the floors at arming (``lab.planner_engine``: the
#: trigger is armed unchecked, and the fire re-checks the pick and the budget)
_NO_CONTRACT = re.compile(r"^DATA:AI trader planner:\S+ (\S+) (?:put|call): no contract to price at arming")
MARKET_OPEN = time(9, 30)


def pre_open_option_check(alert: dict) -> str:
    """The symbol of a pre-open option check that found no contract (human
    ruling 2026-12-30, item 4): grey, never red. Before the open the quotes
    are stale or one-sided, the trigger is armed unchecked, and the fire
    checks again. Only the planner's own "no contract to price at arming"
    card, and only when it was sent before 09:30 ET: the same card from a
    re-plan after the open stays red, and so does a check that could not run."""
    m = _NO_CONTRACT.match(str(alert.get("type", "")))
    at = _at(alert.get("at"))
    if not m or at is None or at.astimezone(views.NY).time() >= MARKET_OPEN:
        return ""
    return m.group(1)


def _handled(alert: dict) -> bool:
    return wide_quotes(alert) or quote_gap_nothing_due(alert) or bool(pre_open_option_check(alert))


#: the sources read from the SEC's EDGAR (``signals``: 13F, 13D, Form 4, 8-K)
SEC_SOURCES = frozenset({"form_13f", "form_13d", "form4_insiders", "form_8k"})
_FAILED_READ = re.compile(r"^ERROR:source (\S+) failed to fetch")
_LOG_FAILED = re.compile(r"^(\S+) ERROR source (\S+) failed to fetch: (\w+)")
_LOG_OK = re.compile(r"^(\S+) POLL (\S+) ok\b")
#: how far before its card the run log's own ERROR line may sit
CARD_LAG = timedelta(minutes=2)


def sec_read(alert: dict) -> str:
    """The source of a failed SEC read's #urgent card from the main book
    ("source form_13d failed to fetch: ..."), else ""."""
    m = _FAILED_READ.match(str(alert.get("type", "")))
    return m.group(1) if m and alert.get("source") == "main" and _urgent(alert) and m.group(1) in SEC_SOURCES else ""


def read_failure(kind: str) -> bool:
    """An error class that is a failed READ (the SEC's answer, or the
    connection), not a fault in our own code: a fault stays red whatever a
    later read does."""
    return kind == "EdgarError" or kind.endswith("Timeout") or kind in (
        "ConnectError", "ReadError", "RemoteProtocolError", "NetworkError")


def recovery(alert: dict, lines: Iterable[str]) -> Optional[datetime]:
    """When a failed SEC read recovered (human ruling 2026-12-30, item 4): the
    first later ``POLL <source> ok`` line of the main book's run log, on the
    SAME New York day as the failure. None while there is none: the card
    stays red, and a read that only works again the next day never clears it.
    None too when the log's own ERROR line is not found within two minutes
    before the card, or names anything but a read failure (the card's type is
    cut short, so the log decides what failed)."""
    source, at = sec_read(alert), _at(alert.get("at"))
    if not source or at is None:
        return None
    failed: Optional[datetime] = None
    for line in lines:
        m = _LOG_FAILED.match(line)
        if m and m.group(2) == source and read_failure(m.group(3)):
            when = _at(m.group(1))
            if when is not None and at - CARD_LAG <= when <= at:
                failed = when
            continue
        m = _LOG_OK.match(line) if failed is not None else None
        if m and m.group(2) == source:
            when = _at(m.group(1))
            if when is not None and when > failed:
                same_day = when.astimezone(views.NY).date() == failed.astimezone(views.NY).date()
                return when if same_day else None
    return None


def sec_recovered(alert: dict) -> Optional[datetime]:
    """The time the feed found a failed SEC read working again (``recovery``)."""
    return _at(alert.get("recovered_at")) if sec_read(alert) and alert.get("recovered_at") else None


_GAP_SOURCE = re.compile(r"data missing \((.*)\)")

#: ledgers whose gaps never clear themselves: the live account's are for the human
NEVER_RESOLVED = frozenset({"live-mirror"})
EPOCH = datetime(1970, 1, 1, tzinfo=timezone.utc)


def gap_source(alert: dict) -> str:
    """The datahealth source a data-gap card names ("data missing (form_8k)")."""
    m = _GAP_SOURCE.search(str(alert.get("title", "")))
    return m.group(1) if m else ""


def resolution(alert: dict, rows: list[dict]) -> Optional[dict]:
    """T1-RESOLVE (ruling 2026-12-10): the "data back" row that clears this
    data-gap card, if any: the same process's ledger, the same source, written
    at or after the card, and, for a keyed row (one symbol), a card that names
    the key. A #urgent card and the live account's cards never clear: only a
    human clears those."""
    if _urgent(alert) or alert.get("source") in NEVER_RESOLVED:
        return None
    source, at = gap_source(alert), _at(alert.get("at"))
    if not source or at is None:
        return None
    text = f"{alert.get('type', '')} {alert.get('title', '')}"
    for r in rows:
        if (r.get("resolves") == source and r.get("source") == alert.get("source")
                and (_at(r.get("at")) or EPOCH) >= at
                and (not r.get("key") or re.search(rf"(?<![A-Za-z0-9]){re.escape(r['key'])}(?![A-Za-z0-9])", text))):
            return r
    return None


def _urgent(alert: dict) -> bool:
    return "urgent" in str(alert.get("channel", "")).lower()


# -- 1. status -------------------------------------------------------------------------------

def _who(label: str) -> str:
    low = label.lower()
    if "live mirror" in low:
        return "The live account"
    if "ai trader" in low:
        return "The AI trader"
    if "main book" in low:
        return "The main book"
    return label.split(":")[0].strip().title()


def _switch(label: str) -> tuple[str, str]:
    """(category, plain name) of a kill-switch row."""
    low = label.lower()
    if "daily loss" in low:
        return "daily", "daily loss limit"
    if "breaker" in low:
        return "breaker", "congressional-copy sleeve's loss breaker"
    return "kill", "kill switch"


def _kill_items(kill: list[dict], day: Optional[date] = None) -> list[Item]:
    found: dict[tuple, tuple[int, Item]] = {}

    def keep(key: tuple, severity: int, item: Item) -> None:
        if day is not None:
            item = Item(item.text, item.href, item.count, item.action, item.action_label,
                        key=investigations.key("kill", f"{key[0]}-{key[1]}", day),
                        facts=tuple(x for x in kill if _who(str(x.get("label", ""))) == key[0]))
        if key not in found or severity > found[key][0]:
            found[key] = (severity, item)

    for k in kill:
        label = str(k.get("label", ""))
        if "no kill switch" in label.lower():
            continue          # the ladder's drawdown alert: the benchmark, informational
        who = _who(label)
        category, name = _switch(label)
        dist = k.get("distance")
        span = float(k.get("span") or DEFAULT_SPAN)
        if k.get("halted"):
            keep((who, "halt"), 3, Item(f"{who} is halted by hand: it opens nothing until a human resumes it.",
                                        "/home", action="/controls", action_label="Controls"))
        if k.get("tripped") or (dist is not None and dist <= 0):
            text = (f"{who} hit its daily loss limit: no new trades today." if category == "daily" else
                    f"The main book's {name} tripped: that sleeve buys nothing until a human resets it."
                    if category == "breaker" else
                    f"{who}'s {name} has tripped: no new trades until a human resets it.")
            resettable = category not in ("daily", "breaker")   # the daily limit clears itself; no breaker button
            keep((who, category), 2, Item(text, "/home", action="/controls" if resettable else "",
                                          action_label="Controls" if resettable else ""))
        elif dist is not None and dist <= span * NEAR_SHARE:
            keep((who, category), 1, Item(f"{who} is close to its {name}: {dist:.1%} above the level where it "
                                          "stops opening trades.", "/home"))
    return [item for _, item in found.values()]


#: the alert ledger's source for hand runs and scheduled one-off checks
#: (non-production processes: the scratch ledger)
TEST_RUN_SOURCE = "scratch"

#: the executor's template unit (``agentic-action@<id>.service``): its outcome is its request's line
ACTION_UNIT = "agentic-action@"
#: a request the fixer started with no result after this long did not finish (my reading, flagged)
ACTION_STUCK = timedelta(minutes=30)


#: the decay alarm's recommendations that count as red (human ruling 2026-12-21, night)
STRATEGY_RED = ("shrink", "retire")


@dataclass(frozen=True)
class Status:
    red: list[Item]          # what needs the human: kill switches, production #urgent cards, failed units, data gaps
    notes: list[Item]        # small grey notes, never red
    #: red items the investigator found nothing to do about, confidently (decision 5): (item, its report)
    settled: list = field(default_factory=list)


def _plural(n: int, word: str) -> str:
    return f"{n} {word}{'s' if n != 1 else ''}"


def status(feed: dict, now: datetime, *, audit: Iterable = (), reports: Iterable[dict] = ()) -> Status:
    """Red is for what the human must act on (human rulings 2026-12-09, later
    and night): kill-switch states (tripped, halted or near), #urgent cards
    from production (the live account's faults among them), failed units, and
    production data gaps, in the last 24 hours. Wide quotes are NOT red: the
    quote rule already handles them (valuation skipped, the last mark stands,
    stops on the last trade), so they are a grey note with the count. Nor is a
    missing quote the session found nothing waiting on (held only by the
    mechanical arm or the momentum sleeve, no order, rebalance or exit due):
    a grey note naming it. Any other missing quote is red. Two more are grey
    (human ruling 2026-12-30, item 4): a pre-open option check that found no
    contract (``pre_open_option_check``), and a failed SEC read once a later
    read the same day succeeded (``sec_recovered``; with none it stays red).
    The other grey notes: cards from hand runs and scheduled one-off checks (the
    scratch ledger), failed deliveries, and a stale or failed feed.

    ``audit`` (the fixer's log, newest first) clears a dismissed item at once,
    before the feed's next run; ``reports`` (the investigator's) moves an item
    it confidently found nothing to do about to "fixed itself" (the overhaul,
    decision 5). The web passes both (``live_status``); without them only the
    feed's own record counts."""
    today = now.astimezone(views.NY).date()
    audit = list(audit)
    red: list[Item] = list(_kill_items(feed.get("kill") or [], today))
    notes: list[Item] = []
    since = now - timedelta(hours=24)
    recent = [a for a in feed.get("alerts") or [] if (_at(a.get("at")) or since) > since]
    production = [a for a in recent if a.get("source") != TEST_RUN_SOURCE]
    tests = [a for a in recent if a.get("source") == TEST_RUN_SOURCE]
    # a failed SEC read is grey once a later read the same day succeeded (human ruling 2026-12-30,
    # item 4); with no such read it is an #urgent card like any other, red for its 24 hours
    healed = [a for a in production if _urgent(a) and not data_gap(a) and sec_recovered(a) is not None]
    urgent: dict[str, dict] = {}
    for a in production:                   # newest first (the feed's order)
        if _urgent(a) and not data_gap(a) and a not in healed:
            urgent.setdefault(str(a.get("title") or a.get("type") or "card"), a)
    for title, a in list(urgent.items())[:URGENT_SHOWN]:
        when = _at(a.get("at"))
        same = tuple(x for x in production if _urgent(x) and not data_gap(x) and x not in healed
                     and str(x.get("title") or x.get("type") or "card") == title)
        red.append(Item(f"#urgent at {when.astimezone(views.NY):%H:%M} ET: {title}", "/health?channel=urgent",
                        key=investigations.title_key("urgent", title, when.astimezone(views.NY).date()),
                        facts=same))
    if len(urgent) > URGENT_SHOWN:
        extra = len(urgent) - URGENT_SHOWN
        red.append(Item(f"{_plural(extra, 'more #urgent card')} in the last 24 hours.", "/health?channel=urgent",
                        extra))
    # the strategy decay alarm (human ruling 2026-12-21, night): a check is red, and counted, only when
    # it recommends "shrink" or "retire"; "watch" stays a grey card in the Inbox's Strategy check. No
    # incident key: it cannot be dismissed or sent to the investigator, and it clears when the check
    # does. Seen (human ruling 2026-12-22): the card stays red but is not counted, until the
    # recommendation worsens or the check clears and later returns (``seen_rank``).
    marks = [(a.at, a.target) for a in audit if a.action == "seen" and a.outcome == "seen"]
    marks += [(a.get("at"), a.get("target")) for a in feed.get("actions") or []
              if a.get("action") == "seen" and a.get("outcome") == "seen"]
    for c in feed.get("decay") or []:
        if isinstance(c, dict) and c.get("verdict") in STRATEGY_RED:
            verdict = str(c.get("verdict"))
            seen = seen_rank(c, marks) >= STRATEGY_RANK[verdict]
            red.append(Item(str(c.get("sentence") or f"{c.get('name')}: {verdict}"), "/inbox", 0 if seen else 1,
                            facts=({"strategy": str(c.get("name") or ""), "verdict": verdict,
                                    "sentence": str(c.get("sentence") or ""), "seen": seen,
                                    "key": strategy_key(c.get("name"), verdict)},)))
    gaps: dict[str, list[dict]] = {}
    fixed: dict[str, tuple[list[dict], dict]] = {}
    back = [a for a in production if a.get("resolves")]
    wide = [a for a in production if data_gap(a) and wide_quotes(a)]
    idle = [a for a in production if data_gap(a) and quote_gap_nothing_due(a)]
    for a in production:
        if data_gap(a) and not _handled(a):
            done = resolution(a, back)
            if done is None:
                # one item a process AND data source: each its own key, so a dismissal or an investigation
                # of one source never covers another (the 2026-12-15 FPDS and 8-K cards shared one key)
                gaps.setdefault((str(a.get("source") or "unknown"), gap_source(a)), []).append(a)
            else:
                name = gap_source(a) + (f" ({done['key']})" if done.get("key") else "")
                cards_, latest = fixed.get(name, ([], done))
                fixed[name] = ([*cards_, a], max(latest, done, key=lambda r: str(r.get("at"))))
    for (source, data), cards in gaps.items():
        first = min((_at(c.get("at")) or now for c in cards)).astimezone(views.NY).date()
        red.append(Item(f"Data gap ({source}): {cards[0].get('title')}"
                        + (f" ({len(cards)} cards)" if len(cards) > 1 else ""), "/health?channel=data",
                        key=investigations.key("gap", f"{source}-{data}" if data else source, first),
                        facts=tuple(cards)))
    for scope in ("system", "user"):
        for u in (feed.get("units") or {}).get(scope) or []:
            if u.get("LoadState") == "not-found":
                continue
            if str(u.get("Id") or "").startswith(ACTION_UNIT):
                continue   # the executor of a dashboard request: its outcome is the request's line below
                # (red when it did not go through or did not finish), never also a stopped program
                # (human ruling 2026-12-15)
            if u.get("ActiveState") == "failed" or u.get("Result") not in ("success", "", None):
                unit = str(u.get("Id") or "")
                # Approve (step 5b): only a FAILED system unit on the fixer's allowlist
                can = scope == "system" and unit in actions.UNITS and u.get("ActiveState") == "failed"
                red.append(Item(f"{unit} failed ({u.get('Result') or u.get('ActiveState')})", "/health",
                                action=f"/action?do=restart&unit={unit}" if can else "",
                                action_label="Approve a restart" if can else "",
                                key=investigations.key("unit", unit, today), facts=({**u, "scope": scope},)))
    # dashboard actions (steps 5b-5c): a refused HIGH-RISK request is red (who tried, and why it
    # failed: a wrong code, an expired form); every request the fixer took is a grey note
    for a in feed.get("actions") or []:
        when = _at(a.get("at"))
        if when is None or when <= since:
            continue
        what = f"{a.get('action')} {a.get('target')}"
        key = investigations.key("action", str(a.get("id") or what)[:16], when.astimezone(views.NY).date())
        done = a.get("result") if isinstance(a.get("result"), dict) else None
        if a.get("outcome") == "refused" and actions.high_risk(str(a.get("action"))):
            red.append(Item(f"A dashboard request to {what} was refused at {when.astimezone(views.NY):%H:%M} ET: "
                            f"{a.get('why')}", "/actions", key=key, facts=(a,)))
        elif a.get("outcome") == "started" and done is not None and done.get("exit") != 0:
            red.append(Item(f"Your dashboard request to {what} did not go through "
                            f"({when.astimezone(views.NY):%H:%M} ET): {done.get('last') or 'exit ' + str(done.get('exit'))}",
                            "/actions", key=key, facts=(a,)))
        elif a.get("outcome") == "started" and done is None and now - when > ACTION_STUCK:
            red.append(Item(f"Your dashboard request to {what} did not finish: started at "
                            f"{when.astimezone(views.NY):%H:%M} ET with no result", "/actions", key=key, facts=(a,)))
        elif a.get("outcome") == "started" and done is not None:
            notes.append(Item(f"dashboard: {what} done at {when.astimezone(views.NY):%H:%M} ET", "/actions",
                              simple=_asked(a, "went through", when, now)))
        elif a.get("action") == "dismiss":
            continue     # a dismissal: counted once below, beside the items it cleared
        elif a.get("outcome") in ("restarted", "started", "waiting", "expired"):
            notes.append(Item(f"dashboard: {what} {a.get('outcome')} at {when.astimezone(views.NY):%H:%M} ET",
                              "/actions", simple=_asked(a, DONE[str(a.get("outcome"))], when, now)))
    # step 6c: commits made on the server (a deploy or a tightening from the phone) that GitHub lacks
    behind = (feed.get("github") or {}).get("behind")
    if behind:
        notes.append(Item(f"GitHub behind by {_plural(int(behind), 'commit')} made on the server; the laptop's "
                          "next session pulls them", "/actions", int(behind),
                          simple="Changes made from the phone are waiting for the laptop to copy them."))
    # grey notes
    for name, (cards, done) in sorted(fixed.items(), key=lambda kv: str(kv[1][1].get("at")), reverse=True):
        when = _at(done.get("at"))
        notes.append(Item(f"fixed itself: {name} data back at {when.astimezone(views.NY):%H:%M} ET"
                          + (f" after {_plural(len(cards), 'card')}" if len(cards) > 1 else ""),
                          "/health?channel=data", group="fixed",
                          simple=f"A data feed that had stopped came back ({words.when(when, now).lower()})."))
    mended: dict[str, tuple[datetime, datetime]] = {}
    for a in healed:                                    # newest first: one line a source
        mended.setdefault(sec_read(a), (_at(a.get("at")), sec_recovered(a)))
    for source, (failed_at, back_at) in mended.items():
        at = words.when(back_at, now)
        notes.append(Item(f"fixed itself: the SEC read for {source} failed at {failed_at.astimezone(views.NY):%H:%M} "
                          f"ET and a later read worked at {back_at.astimezone(views.NY):%H:%M} ET",
                          "/health?channel=urgent", group="fixed",
                          simple=f"A read of the SEC's filings failed and a later one worked "
                                 f"({at[:1].lower() + at[1:]})."))
    for action in feed.get("selfheal") or []:          # T1-restart and T1-recheck, newest first
        when = _at(action.get("at"))
        if when is None or when <= since:
            continue
        if action.get("outcome") == "fixed":
            notes.append(Item(f"fixed itself: {action.get('text')}", "/health", group="fixed",
                              simple="A program that had stopped was restarted and is running again."))
        elif action.get("outcome") == "refused":
            notes.append(Item(f"self-healing: {action.get('text')}", "/health",
                              simple="A program stopped and was not restarted on its own; see Health."))
    if wide:
        n = wide_quote_count(wide)
        notes.append(Item(f"wide quotes on {_plural(n, 'holding')}, handled by the rules", "/health?channel=data",
                          n))
    if idle:
        names = sorted({m.group(1) for a in idle if (m := _NOTHING_DUE.search(str(a.get("type", ""))))})
        which = ", ".join(names) or _plural(len(idle), "holding")
        notes.append(Item(f"no quote for {which}, nothing due on {'it' if len(names) <= 1 else 'them'}",
                          "/health?channel=data", max(len(names), 1)))
    early = sorted({s for a in production if data_gap(a) and (s := pre_open_option_check(a))})
    if early:
        which = ", ".join(early)
        notes.append(Item(f"no option contract to price for {which} before the open; the check runs again if the "
                          f"setup fires", "/health?channel=data", len(early),
                          simple=f"Before the market opened, no option could be priced for {which}. It is checked "
                                 f"again if the trade is made."))
    test_gaps = sum(1 for a in tests if data_gap(a))
    test_urgent = sum(1 for a in tests if _urgent(a) and not data_gap(a))
    if test_gaps:
        notes.append(Item(_plural(test_gaps, "test-run data gap"), "/health?channel=data"))
    if test_urgent:
        notes.append(Item(_plural(test_urgent, "test-run #urgent card"), "/health?channel=urgent",
                          simple=_plural(test_urgent, "urgent alert") + " from test runs, nothing live"))
    failed = [a for a in recent if not a.get("delivered")]
    if failed:
        notes.append(Item(f"{_plural(len(failed), 'alert card')} failed to deliver", "/health?channel=failed"))
    stamp = _at(feed.get("written_at"))
    if stamp is None:
        notes.append(Item("the dashboard's data has not been written yet", "/health"))
    else:
        age = (now - stamp).total_seconds() / 60
        if age > (20 if feed.get("market_open") else 90):
            notes.append(Item(f"the dashboard's data is {age:.0f} minutes old", "/health"))
    for error in feed.get("errors") or []:
        notes.append(Item(f"part of the dashboard's data failed to load ({str(error).split(':')[0]})", "/health",
                          simple="Part of the dashboard's data failed to load; the rest is current."))
    # Dismiss (the overhaul, decision 2): an item the human dismissed leaves the red list for one grey
    # line. Its key carries its own day, so the same problem on another day is red again; a safety
    # stop is never dismissable (the fixer and the web refuse it), so it is never filtered here either.
    gone = dismissed(feed) | {str(a.target) for a in audit if a.action == "dismiss" and a.outcome == "dismissed"}
    cleared = [i for i in red if i.key and i.key in gone and actions.dismissable(i.key)]
    if cleared:
        red = [i for i in red if i not in cleared]
        notes.insert(0, Item(f"you dismissed {_plural(len(cleared), 'item')}", "/actions", len(cleared)))
    # decision 5: red means "you must act"; an item the investigator confidently found nothing to do
    # about is grey under "fixed itself". Never a safety stop (like Dismiss).
    found = investigations.latest(list(reports))
    settled = [(i, found[i.key]) for i in red
               if i.key and i.key in found and actions.dismissable(i.key) and settles(i, found[i.key])]
    if settled:
        quiet = [i for i, _ in settled]
        red = [i for i in red if i not in quiet]
        notes[:0] = [Item(f"fixed itself: {i.text} (the investigator found nothing to do)", i.href, group="fixed")
                     for i in quiet]
    return Status(red, notes, settled)


#: how bad a red strategy recommendation is: a Seen covers its own recommendation and any milder one
STRATEGY_RANK = {"shrink": 1, "retire": 2}


def strategy_slug(name: Any) -> str:
    """A strategy check's name as a key part: "AI trader" -> "ai-trader"."""
    return re.sub(r"[^a-z0-9]+", "-", str(name or "").lower()).strip("-")[:60]


def strategy_key(name: Any, verdict: str) -> str:
    """What the Seen button carries (``actions.STRATEGY_RE``): the slug and the recommendation shown."""
    return f"{strategy_slug(name)}:{verdict}"


def seen_rank(check: dict, marks: Iterable[tuple]) -> int:
    """The worst recommendation the human has marked seen in this check's
    CURRENT red stretch (0: none). ``check`` carries the feed's ``since``
    (when the stretch began; a check that clears and returns gets a new one)
    and ``seen`` (what the feed has recorded for it); ``marks``: (at, target)
    of the fixer's "seen" rows, so a mark counts at once. A mark made before
    ``since`` belongs to an earlier stretch and never counts; without
    ``since`` nothing counts (the reading that shows more)."""
    since = _at(check.get("since"))
    if since is None:
        return 0
    rank = STRATEGY_RANK.get(str(check.get("seen")), 0)
    slug = strategy_slug(check.get("name"))
    for at, target in marks:
        name, _, verdict = str(target or "").partition(":")
        when = _at(at)
        if name == slug and when is not None and when >= since:
            rank = max(rank, STRATEGY_RANK.get(verdict, 0))
    return rank


def settles(item: Item, report: dict) -> bool:
    """A report clears its item only when it is confident (high) that nothing
    needs doing (its fix kind ``none``; ``wait`` stays red: the reading that
    hides less), and it was written after the item's newest card, so a
    problem that came back after the diagnosis is red again."""
    fix = report.get("recommended_fix") if isinstance(report.get("recommended_fix"), dict) else {}
    if report.get("confidence") != "high" or fix.get("kind") != "none":
        return False
    done = _at(report.get("finished_at"))
    if done is None:
        return False
    times = [t for t in (_at(f.get("at")) for f in item.facts if isinstance(f, dict)) if t is not None]
    return not times or max(times) <= done


def live_status(feed: dict, now: datetime) -> Status:
    """The Inbox as the web shows it: the feed's record, the fixer's log read
    now (a dismissal clears at once) and the investigator's reports."""
    return status(feed, now, audit=actions.read_audit(limit=400), reports=investigations.read_reports(now=now))


def dismissed(feed: dict) -> set[str]:
    """The incident keys the fixer recorded as dismissed (the feed's actions, 2 days)."""
    return {str(a.get("target")) for a in feed.get("actions") or []
            if a.get("action") == "dismiss" and a.get("outcome") == "dismissed"}


# -- the parts that moved to Today and Progress (DASHBOARD OVERHAUL, stage 5) ---------------
#
# The old Digest page is gone; its parts live on: the session's timeline and
# tomorrow's plan on Today (the AI trader), the chart since each start and the
# weekly letter on Today (All), this week's lesson on Progress. Every sentence
# here is in plain words (``dashboard.plain``): times in Pacific, results per
# $1 risked, names as people say them.

def tone(value: Optional[float]) -> str:
    """up, down or flat: the colour role of a signed figure (flat inside half
    a basis point, the pages' own rounding)."""
    if value is None or abs(value) < 5e-5:
        return "flat"
    return "up" if value > 0 else "down"


# -- the session, on Today ---------------------------------------------------------------------

def _named(symbol: Any, names: Optional[dict] = None) -> str:
    """A name inside a sentence: "Eli Lilly", "the Nasdaq 100 fund"."""
    who = words.name(symbol, names)
    return f"the {who}" if "fund" in who.lower() else who


def _what(row: dict, names: Optional[dict] = None) -> str:
    """"a call option on Nvidia (a bet it rises)", "the Energy stocks fund", "Cisco shares"."""
    who, kind = words.name(row.get("symbol"), names), row.get("instrument") or "stock"
    if kind == "etf":
        return f"the {who}" if "fund" in who.lower() else f"the {who} fund"
    if kind in words.BET:
        return f"a {kind} option on {who} ({words.BET[kind]})"
    return f"{who} shares"


def _reason(thesis: str, limit: int = 110) -> str:
    """The thesis's first sentence, shortened; empty when it is not plain
    words (the case page has the whole thesis)."""
    first = re.split(r"(?<=[.;!?])\s", (thesis or "").strip(), maxsplit=1)[0].rstrip(".;!? ")
    if len(first) > limit:
        first = first[:limit].rsplit(" ", 1)[0].rstrip(",;: ") + "..."
    first = plain(first)
    return "" if words.code_speak(first) else first


def _result(row: dict) -> str:
    if row.get("r") is not None:
        return words.per_dollar(row["r"])
    pnl = row.get("pnl")
    if pnl is None:
        return ""
    return f"{'made' if pnl >= 0 else 'lost'} {words.money(abs(pnl), cents=True)}"


def session_day(paper: list[dict], today: date) -> Optional[date]:
    """The latest session day the AI trader recorded, today or before."""
    days = [d for d in (views._local_day(e.get("at")) for e in paper
                        if e.get("event") in ("snapshot", "position_opened", "position_closed", "plan_pass"))
            if d is not None and d <= today]
    return max(days) if days else None


def today_sentences(rows: list[dict], plan_day: Optional[views.PlanDay], day: date) -> list[Item]:
    """The line above the timeline, only on a day with no entry: "No trades:
    nothing set up." (with what the plan watched). Every trade, its reason,
    its live copy or skip and its result is told once, on the timeline (human
    instruction 2026-12-10). A day with exits but no entry reads "No new
    trades" (my reading: the timeline still shows the exits)."""
    if any(r["opened"].date() == day for r in rows):
        return []
    closes = any(r.get("closed") and r["closed"].date() == day for r in rows)
    text = ("No new trades" if closes else "No trades") + ": nothing set up."
    triggers = plan_day.triggers if plan_day else []
    if triggers:
        n = len(triggers)
        text += f" The plan watched {n} setup{'s' if n > 1 else ''}; none led to a trade."
    return [Item(text, "/plan")]


TIMELINE_SHOWN = 12

#: what became of a planned setup that led to no trade
OUTCOME_WORDS = {"expired": "was never reached", "refused": "was reached, but the rules said no",
                 "skipped": "was reached after the price had already run, so it was let go",
                 "missed": "was reached but seen too late, so it was let go", "cancelled": "was cancelled"}


@dataclass(frozen=True)
class Event:
    at: datetime        # New York time (the session's own day)
    when: str           # Pacific: "6:52 AM", or "Wed 3:00 PM" for the evening before
    text: str
    tone: str           # up, down or flat: the dot's colour (green, red, grey)


def _capital(text: str) -> str:
    return text[:1].upper() + text[1:]


def _ny(stamp: Any) -> Optional[datetime]:
    at = _at(stamp)
    return at.astimezone(views.NY) if at else None


def _pass_name(scan: Any) -> str:
    scan = str(scan)
    if scan == "morning":
        return "Morning update"
    if scan in ("pre-open", "09:21", "premarket"):
        return "Plan before the open"
    if scan.startswith("12"):
        return "Midday re-plan"
    if scan.startswith(("14", "15")):
        return "Afternoon re-plan"
    return "Re-plan"


def _market(regime: Any) -> str:
    text = words.market_words(regime)
    return text[:1].lower() + text[1:] if text else ""


def timeline(rows: list[dict], plan_day: Optional[views.PlanDay], live: list[dict], day: date,
             names: Optional[dict] = None) -> list[Event]:
    """The session in order, one line an event: the evening draft, each plan
    pass with its market call and the setups it watched, each entry and its
    live copy or skip, each exit with its result per $1 risked, and each
    setup that ended without a trade. Green and red only for a closed trade's
    result; everything else grey. Times in Pacific."""
    out: list[Event] = []

    def add(at: Optional[datetime], text: str, tone_: str = "flat") -> None:
        if at is None:
            return
        local = at.astimezone(words.PT)
        when = words.clock(at) if at.date() == day else f"{local:%a} {words.clock(at)}"
        out.append(Event(at, when, text, tone_))

    if plan_day is not None:
        draft = plan_day.draft or {}
        if draft:
            n = len([s for s in views._obj(draft.get("scenarios")) or [] if isinstance(s, dict)])
            add(_ny(draft.get("written_at")),
                f"The evening before, the AI drafted {words.count(n, 'possible trade')}." if n else
                "The evening before, the AI drafted no trades.")
        for p in plan_day.passes:
            regime = views._obj(p.get("regime")) or {}
            call = _market(regime)
            watched = sum(1 for t in plan_day.triggers if str(t.get("plan")) == str(p.get("scan")))
            cancelled = len(views._obj(p.get("cancel")) or []) if p.get("cancel") else 0
            tail = f"watching {words.count(watched, 'setup')}" if watched else "nothing to watch"
            if cancelled:
                tail += f", {cancelled} dropped"
            add(_ny(p.get("at")), f"{_pass_name(p.get('scan'))}: " + (f"{call}; " if call else "") + f"{tail}.")
        for t in plan_day.triggers:
            outcome = str(t.get("outcome"))
            if outcome in OUTCOME_WORDS and t.get("done"):
                hh, mm = (int(x) for x in str(t["done"]).split(":"))
                at = datetime(day.year, day.month, day.day, hh, mm, tzinfo=views.NY)
                setup = words.setup(t.get("setup"), t.get("direction")).lower()
                add(at, _capital(f"{_named(t.get('symbol'), names)}: the planned setup ({setup}) {OUTCOME_WORDS[outcome]}."))
    copies: dict[str, datetime] = {}
    for e in live:
        pid = e.get("pid")
        if pid and pid not in copies and (e.get("event") == "skip" or
                                          (e.get("event") in ("order", "settled") and e.get("kind") == "entry")):
            at = _ny(e.get("at"))
            if at is not None:
                copies[pid] = at
    for r in rows:
        if r["opened"].date() == day:
            setup = words.setup(r.get("setup"), r.get("direction") or r.get("instrument")) if r.get("setup") else ""
            reason = _reason(r.get("thesis") or "")
            add(r["opened"], f"Bought {_what(r, names)}" + (f": {setup.lower()}." if setup else ".")
                + (f" Why: {reason}." if reason else ""))
            lv = r.get("live") or {}
            skip = lv.get("skip")
            if skip != "before mirroring began":
                at = copies.get(r["pid"]) or r["opened"]
                if skip:
                    add(at, f"The live account did not copy it: {words.SKIP.get(skip, 'no reason was recorded')}.")
                else:
                    how = words.COPY.get(str(lv.get("copy") or ""), "copied")
                    add(at, "The live account copied it." if how == "copied" else f"The live account {how}.")
        if r.get("closed") and r["closed"].date() == day:
            how = words.EXIT.get(r.get("exit_reason"), "closed")
            result = _result(r)
            bought = f" (bought {words.short_day(r['opened'].date())})" if r["opened"].date() != day else ""
            add(r["closed"], _capital(f"{_what(r, names)}{bought} {how}" + (f": {result}." if result else ".")),
                tone(r["r"] if r.get("r") is not None else r.get("pnl")))
    out.sort(key=lambda ev: ev.at)
    if len(out) > TIMELINE_SHOWN:
        extra = len(out) - TIMELINE_SHOWN + 1
        last = out[TIMELINE_SHOWN - 2]
        out = out[:TIMELINE_SHOWN - 1] + [Event(last.at, "", f"And {extra} more on the Trades tab.", "flat")]
    return out


# -- the next session's plan, on Today ---------------------------------------------------------

TREND_WORDS = {"trend_up": "a rising market", "trend_down": "a falling market", "range": "a sideways market"}
RISK_WORDS = {"risk_on": "investors leaning in", "risk_off": "investors cautious"}
BRANCH_WORDS = {"gap_up": "opens higher", "gap_down": "opens lower", "flat": "opens flat"}


def _entry_time(text: Any, day: date) -> str:
    """A planned entry time (New York, "HH:MM") as Pacific clock words."""
    m = re.match(r"^(\d{1,2}):(\d{2})", str(text or ""))
    if not m:
        return ""
    return words.clock(datetime(day.year, day.month, day.day, int(m.group(1)), int(m.group(2)), tzinfo=views.NY))


def trigger_words(s: dict, day: Optional[date] = None) -> str:
    setup, up = s.get("setup"), s.get("direction") != "down"
    level = words.LEVEL.get(str(s.get("level")))
    if setup == "orb":
        minutes = s.get("or_minutes") or 15
        return f"if it breaks {'above' if up else 'below'} its first-{minutes}-minutes {'high' if up else 'low'}"
    if setup == "vwap_gap":
        return f"if it crosses back {'above' if up else 'below'} the day's average price after its opening gap"
    if setup == "trend_pullback":
        return (f"if it {'dips' if up else 'rises'} to {level or 'its 20-day average'} and turns "
                f"{'back up' if up else 'back down'}")
    if setup == "failed_breakout":
        default = words.LEVEL["prior_low"] if up else words.LEVEL["prior_high"]
        return f"if it breaks {'below' if up else 'above'} {level or default} and quickly turns back"
    if setup == "catalyst_positioning":
        at = _entry_time(s.get("entry_time"), day) if day else ""
        catalyst = str(s.get("catalyst") or "")
        catalyst = catalyst if catalyst and not words.code_speak(catalyst) else "its scheduled event"
        return f"ahead of {catalyst}" + (f", at {at}" if at else "")
    return f"on {words.setup(setup, s.get('direction')).lower()}"


def scenario_sentence(s: dict, names: Optional[dict] = None, day: Optional[date] = None) -> str:
    who = _named(s.get("symbol"), names)
    verb = {"call": "buy a call (a bet it rises)", "put": "buy a put (a bet it falls)",
            "etf": "buy the fund"}.get(str(s.get("instrument")), "buy shares")
    branch = BRANCH_WORDS.get(str(s.get("branch")))
    lead = f"If {who} {branch}: {verb}" if branch else _capital(f"{who}: {verb}")
    return f"{lead} {trigger_words(s, day)}."


def tomorrow(drafts: dict[str, dict], today: date, names: Optional[dict] = None) -> Optional[dict]:
    """The evening draft for the next session after ``today``, in words."""
    future = sorted(k for k in drafts if k > today.isoformat())
    if not future:
        return None
    draft = drafts[future[0]]
    try:
        day = date.fromisoformat(future[0])
    except ValueError:
        return None
    outlook = views._obj(draft.get("outlook")) or {}
    regime = None
    if isinstance(outlook, dict) and outlook:
        trend = TREND_WORDS.get(str(outlook.get("trend")))
        risk = RISK_WORDS.get(str(outlook.get("risk")))
        if trend:
            regime = f"For {day:%A}, the plan expects {trend}" + (f", with {risk}." if risk else ".")
    scenarios = [s for s in views._obj(draft.get("scenarios")) or [] if isinstance(s, dict)]
    top = sorted(scenarios, key=lambda s: -float(s.get("confidence") or 0))[:SCENARIOS_SHOWN]
    reason = str(draft.get("no_scenario_reason") or "")
    return {"day": day, "regime": regime, "scenarios": [scenario_sentence(s, names, day) for s in top],
            "count": len(scenarios), "none_reason": "" if words.code_speak(reason) else reason}


#: how a main-book judged trade closed, for its case page (kept for ``pages.case_cards``)
EXIT_WORDS = {
    "stop": "at its stop-loss", "target": "at its profit target", "horizon_end": "when its time ran out",
    "option_expiry_close": "before the option expired", "intraday_close": "at the end of the day",
}


# -- the chart since each start, on Today (All) -------------------------------------------------

CHART_LINES = (("Live account", 1, "live_index", "Live"), ("AI trader", 2, "ai", "AI trader"),
               ("Momentum rules", 3, "momentum", "Momentum"))
BENCH = "S&P 500"


def _dated(points: dict) -> dict[date, float]:
    out = {}
    for k, v in (points or {}).items():
        try:
            out[k if isinstance(k, date) else date.fromisoformat(str(k)[:10])] = float(v)
        except (TypeError, ValueError):
            continue
    return out


def chart(series: dict) -> tuple[list, list]:
    """The S&P 500 at 100 on the earliest account start; each account JOINS
    its line at its own first day (human ruling 2026-12-09, later), so the
    vertical gap is its performance relative to the S&P 500 since it started.
    Returns (lines, start marks); a line is (label, slot, {day: level}) with
    the S&P 500 last, a mark is (slot, day, level, label)."""
    spy = _dated(series.get("spy"))
    accounts = [(label, slot, short, s) for label, slot, key, short in CHART_LINES
                if len(s := _dated(series.get(key))) >= 2]
    if not accounts or not spy:
        return [], []

    def spy_at(d: date) -> float:
        before = [x for x in spy if x <= d]
        return spy[max(before)] if before else spy[min(spy)]

    first = min(min(s) for *_, s in accounts)
    base = spy_at(first)
    spy_line = {d: 100.0 * v / base for d, v in spy.items() if d >= first}
    spy_line[first] = 100.0
    lines, marks = [], []
    for label, slot, short, s in accounts:
        start = min(s)
        if s[start] <= 0:
            continue
        level = 100.0 * spy_at(start) / base
        lines.append((label, slot, {d: level * v / s[start] for d, v in s.items()}))
        marks.append((slot, start, level, f"{short} {start:%b} {start.day}"))
    lines.append((BENCH, 4, spy_line))
    return lines, marks


# -- this week's lesson, on Progress ----------------------------------------------------------

KIND_SUBJECT = {"trade": "Trades", "decline": "Ideas the research passed on",
                "veto": "Momentum names the AI vetoed", "refusal": "Ideas the AI trader's rules refused"}
KIND_RIGHT = {"decline": "passing on them was right", "veto": "vetoing them was right",
              "refusal": "refusing them was right"}
KIND_WRONG = {"decline": "passing on them cost us", "veto": "vetoing them cost us", "refusal": "refusing them cost us"}
NOUNS = {"etf": "fund"}
TAG_WORDS = {"sector": "in {v}", "setup": "on {v} setups", "catalyst": "after {v} news", "regime": "in a {v} market",
             "confidence_band": "at {v} confidence", "source": "from {v}", "instrument": "in {v}s",
             "entry": "entered {v}"}
REGIME_WORDS = {"trend_up": "rising", "trend_down": "falling", "range": "sideways", "risk_on": "confident",
                "risk_off": "cautious"}


def _tag_value(tag: str, value: Any) -> str:
    if tag == "source":
        return words.source(value)
    if tag == "setup":
        return words.setup(value).lower()
    if tag == "regime" and str(value) in REGIME_WORDS:
        return REGIME_WORDS[str(value)]
    return " ".join(NOUNS.get(str(value), str(value)).split("_"))


def pattern_sentence(cell: dict) -> str:
    kind = str(cell.get("kind"))
    tags = " and ".join(TAG_WORDS.get(tag, tag + " {v}").format(v=_tag_value(tag, value))
                        for tag, value in cell.get("key") or [])
    mean = float(cell.get("mean") or 0)
    if kind == "trade":
        verb = "beat" if mean > 0 else "trailed"
    else:
        verb = "went on to beat" if mean > 0 else "went on to trail"
    text = (f"{KIND_SUBJECT.get(kind, kind.title() + 's')} {tags} {verb} the S&P 500 by {abs(mean):.1f} points on "
            f"average ({cell.get('n')} cases)")
    if kind in KIND_RIGHT:
        text += ": " + (KIND_WRONG if mean > 0 else KIND_RIGHT)[kind]
    return plain(text) + "."


def lesson(learning: dict, today: date) -> Optional[str]:
    """This week's: a lesson promoted in the last 7 days, else a pattern the
    miner flagged this week (flagged now, not on the journal of a week ago),
    else a hypothesis opened this week."""
    week = (today - timedelta(days=7)).isoformat()
    fresh = [p for p in learning.get("playbook") or [] if str(p.get("promoted") or "") >= week]
    if fresh:
        return plain(f"New lesson: {fresh[-1].get('lesson')}")
    new = learning.get("new_this_week") or []
    if new:
        return pattern_sentence(new[0])
    hyps = [h for h in learning.get("hypotheses") or [] if str(h.get("proposed_at") or "")[:10] >= week]
    if hyps:
        return plain(f"Now testing: {hyps[-1].get('rule')}")
    return None
