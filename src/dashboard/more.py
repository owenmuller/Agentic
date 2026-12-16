"""More and Settings (DASHBOARD OVERHAUL, stage 5; the More mockup approved
2026-12-15).

More: the controls, the guide and Settings on top; every other page under
"Advanced", each a row with its icon, one plain line, and a figure where one
helps (programs stopped, something new learned, the momentum rules since
they started, experiments running). Settings: which account Today opens on,
how far back its chart reaches, and light or dark, saved in this browser
only (``dashboard.prefs``). Plain words on both (the code-speak check).
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from dashboard import digest as dg
from dashboard import plain, prefs, shell, views

#: icon strokes (24-unit box), as in the approved mockup
ICONS = {
    "ctl": '<path d="M6 4v16M18 4v16M3 8h6M15 16h6"/>',
    "guide": '<circle cx="12" cy="12" r="9"/><path d="M10 9a2 2 0 1 1 3 2c-1 .6-1 1-1 2M12 16v.5"/>',
    "set": '<circle cx="12" cy="12" r="3"/><path d="M12 2v3M12 19v3M2 12h3M19 12h3M5 5l2 2M17 17l2 2M5 19l2-2M17 7l2-2"/>',
    "health": '<path d="M3 12h4l2-5 4 10 2-5h6"/>',
    "learn": '<path d="M4 6l8-3 8 3-8 3z"/><path d="M8 8v5c2 2 6 2 8 0V8"/>',
    "mom": '<path d="M4 18l6-6 4 3 6-8"/>',
    "exp": '<path d="M9 3v6l-5 9h16l-5-9V3"/>',
    "inv": '<circle cx="11" cy="11" r="6"/><path d="M16 16l5 5"/>',
    "act": '<path d="M4 6h16M4 12h16M4 18h16"/>',
    "ret": '<path d="M4 20V10M10 20V4M16 20v-8M22 20H2"/>',
    "plan": '<rect x="4" y="5" width="16" height="15" rx="2"/><path d="M4 10h16M9 3v4M15 3v4"/>',
    "card": '<path d="M5 4h14v16H5z"/><path d="M9 9h6M9 13h6"/>',
}
#: (href, label, one plain line, icon); every page the bottom bar does not carry
TOP = (("/controls", "Controls", "Pause or resume an account, tighten a limit", "ctl"),
       ("/guide", "Guide", "What everything means", "guide"),
       ("/settings", "Settings", "Default account, chart range, appearance", "set"))
ADVANCED = (("/health", "Health", "Programs and alerts", "health"),
            ("/learning", "Learning", "Patterns, lessons, reviews", "learn"),
            ("/momentum", "Momentum", "Holdings and its variants", "mom"),
            ("/experiments", "Experiments", "Every test in full", "exp"),
            ("/investigation", "Investigations", "What the investigator found", "inv"),
            ("/actions", "Actions", "Everything asked from here", "act"),
            ("/returns", "Returns", "Accounts over time", "ret"),
            ("/plan", "Plan", "Each day's plan and setups", "plan"),
            ("/home", "Overview", "Every account, its safety stops and the weekly memo", "card"))
ROWS = TOP + ADVANCED


def _row(href: str, label: str, sub: str, icon: str, value: str = "", tone: str = "") -> str:
    val = f'<span class="val{" " + tone if tone else ""}">{shell.e(value)}</span>' if value else ""
    return (f'<li><a href="{href}"><span class="tile"><svg viewBox="0 0 24 24" aria-hidden="true">{ICONS[icon]}</svg>'
            f'</span><span class="nm"><b>{shell.e(label)}</b><small>{shell.e(sub)}</small></span>{val}'
            f'{shell.chev()}</a></li>')


def values(feed: dict, now: datetime) -> dict[str, tuple[str, str]]:
    """The figure beside a row, where one helps: (text, tone)."""
    out: dict[str, tuple[str, str]] = {}
    stopped = sum(1 for i in dg.live_status(feed, now).red if i.key.startswith("unit:"))
    out["/health"] = (f"{stopped} stopped", "down") if stopped else ("All running", "")
    today = now.astimezone(views.NY).date()
    out["/learning"] = ("Something new", "") if dg.lesson(feed.get("learning") or {}, today) else ("Nothing new", "")
    mom = next((h for h in feed.get("home") or [] if h.get("key") == "momentum"), None)
    since = mom.get("since") if mom else None
    if isinstance(since, (int, float)):
        out["/momentum"] = (plain.pct(float(since), 1), "")
    active = (feed.get("experiments") or {}).get("active") or []
    if active:
        out["/experiments"] = (f"{len(active)} running", "")
    return out


def page(src: views.Sources, q: dict, now: datetime) -> str:
    feed = src.feed()
    vals = values(feed, now)

    def rows(table: tuple) -> str:
        return "".join(_row(href, label, sub, icon, *vals.get(href, ("", ""))) for href, label, sub, icon in table)

    body = (shell.section("Tools", f'<ul class="card list more">{rows(TOP)}</ul>', "more_top")
            + shell.section("Advanced", f'<ul class="card list more">{rows(ADVANCED)}</ul>', "more_advanced"))
    count = sum(i.count for i in dg.live_status(feed, now).red)
    return shell.app("/more", "More", body, feed, now, count=count, live=False)


# -- Settings ---------------------------------------------------------------------------------

CHECK = '<svg class="ck" viewBox="0 0 24 24" aria-label="chosen"><path d="M5 12l5 5 9-10"/></svg>'


def _options(name: str, options: tuple, chosen: str) -> str:
    items = "".join(f'<li><a href="/settings?{name}={key}"{" aria-current=true" if key == chosen else ""}>'
                    f'<span>{shell.e(label)}</span>{CHECK if key == chosen else ""}</a></li>'
                    for key, label in options)
    return f'<ul class="card list opts">{items}</ul>'


def settings_page(src: views.Sources, q: dict, now: datetime) -> str:
    """The three choices; a tap saves it (the web sets the cookie on the GET)."""
    feed = src.feed()
    mine: prefs.Prefs = q.get("_prefs") or prefs.Prefs()
    body = (shell.section("Open Today on", _options("acct", prefs.ACCOUNTS, mine.acct), "settings_open")
            + shell.section("Chart range", _options("range", prefs.RANGES, mine.rng), "settings_range")
            + shell.section("Appearance", _options("look", prefs.LOOKS, mine.look), "settings_look")
            + '<p class="foot">Saved in this browser only. Nothing on the server changes, and nothing here '
              'touches trading.</p>')
    count = sum(i.count for i in dg.live_status(feed, now).red)
    return shell.app("/settings", "Settings", body, feed, now, count=count, live=False)


def label(href: str) -> Optional[str]:
    return next((lab for h, lab, _, _ in ROWS if h == href), None)
