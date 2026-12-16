"""The overhauled Today tab (DASHBOARD OVERHAUL stage 1, human request
2026-12-15): plain words only (the code-speak test), the glossary's formats,
the live account's 1D line from its 15-minute marks, the home-screen app's
manifest and icon, and the five-tab bar on every page."""
from __future__ import annotations

import json
from datetime import date, datetime, timedelta, timezone

import pytest

from dashboard import pages, plain, shell, today, web
from test_dashboard import DAYS, _get, _no_system_queue, server, site  # noqa: F401 - the shared fixtures

ACCTS = ("live", "ai", "all")
RANGES = ("1d", "1w", "1m", "3m", "all")


@pytest.mark.parametrize("acct", ACCTS)
@pytest.mark.parametrize("rng", RANGES)
def test_today_speaks_no_code(server, acct, rng):
    status, html = _get(server, f"/?acct={acct}&range={rng}")
    assert status == 200
    assert plain.code_speak(html) == [], plain.code_speak(html)


def test_the_code_speak_check_catches_each_kind():
    for text, kind in (("agentic-weekly.service failed", "unit name"), ("see /var/lib/agentic-actions", "file path"),
                       ("commit 67999be4", "commit hash or id"), ('{"exit": 2}', "JSON"),
                       ("at 21:42:47Z", "UTC time"), ("at 14:00 ET", "UTC time"), ("the mean_r field", "variable name"),
                       ("closed at -0.61R", "R"), ("the kill switch tripped", "jargon"),
                       ("SPY fell", "jargon"), ("Traceback (most recent call last)", "log line")):
        assert kind in {k for k, _ in plain.code_speak(text)}, text
    # plain sentences pass, and what sits behind "Details" is not checked
    ok = ('<p>Meta hit its stop at 9:00 AM: lost 61¢ per $1 risked. The S&amp;P 500 fell 1.3%.</p>'
          '<details class="details"><summary>Details</summary>pid ddf9a87812ad, -0.61R, agentic-paper.service'
          '</details>')
    assert plain.code_speak(ok) == []


def test_numbers_and_times_read_as_people_say_them():
    assert plain.money(1234.6) == "$1,235" and plain.money(970.47, cents=True) == "$970.47" and plain.money(97.5) == "$97.50"
    assert plain.money(-482.2) == "−$482" and plain.money(12.5, sign=True) == "+$12.50"
    assert plain.pct(0.0234) == "+2.3%" and plain.pct(-0.008) == "−0.8%" and plain.pct(0.00001) == "0.0%"
    assert plain.per_dollar(0.2) == "made 20¢ per $1 risked"
    assert plain.per_dollar(-0.61) == "lost 61¢ per $1 risked"
    assert plain.per_dollar(2.5) == "made $2.50 per $1 risked"
    assert plain.per_dollar(-0.22, verb=False) == "−22¢ per $1 risked"
    assert plain.of(3, 5) == "3 of 5" and plain.listing(["a", "b", "c"]) == "a, b and c"
    now = datetime(2026, 12, 15, 21, 0, tzinfo=timezone.utc)           # 1:00 PM Pacific
    assert plain.when("2026-12-15T15:31:00+00:00", now) == "Today 7:31 AM"
    assert plain.when("2026-12-15T00:50:00+00:00", now) == "Yesterday 4:50 PM"
    assert plain.when("2026-12-09T17:00:00+00:00", now) == "Wednesday 9:00 AM"
    assert plain.when("2026-12-01T17:00:00+00:00", now) == "Tue Dec 1 9:00 AM"
    assert plain.setup("trend_pullback", "put") == "Bounce in a downtrend"
    assert plain.setup("trend_pullback", "up") == "Dip in an uptrend"
    assert plain.market_words({"trend": "trend_down", "risk": "risk_off"}) == "Market falling, investors cautious"
    assert plain.name("TLT") == "Long-term Treasuries fund"
    assert plain.name("ACME", {"ACME": "Acme Widgets, Inc. Class A Common Stock"}) == "Acme Widgets"


def test_the_ai_trader_shows_its_balance_the_s_and_p_and_its_day(server, site):
    _, html = _get(server, "/?acct=ai&range=1m")
    assert "AI trader · paper money" in html and 'class="big"' in html
    assert "S&amp;P 500" in html and "Past month" in html
    assert 'class="plot"' in html and "This account" in html
    # the market sentence from the morning plan, and what the plan watched
    assert "Market falling, investors cautious." in html
    assert "The plan watched Nasdaq 100 fund and Eli Lilly; none set up." in html
    # the goals as rings, tapping through to Progress
    assert 'href="/report-card"' in html and "1 of 2 goals met" in html
    assert "Safety stop" in html and "Trading pauses below" in html


def test_the_range_chips_and_the_segments_link_within_the_tab(server):
    _, html = _get(server, "/?acct=ai&range=3m")
    for key in RANGES:
        assert f'href="/?acct=ai&amp;range={key}"' in html
    assert 'class="chips' in html and '<a href="/?acct=ai&amp;range=3m" class="on">3M</a>' in html
    for key, label in today.ACCOUNTS:
        assert f">{label}</a>" in html


def _with_live(site, rows):
    sources, _ = site
    path = sources.root / "data-lab" / "live-mirror" / "ledger.jsonl"
    with open(path, "a", encoding="utf-8") as handle:
        for r in rows:
            handle.write(json.dumps(r) + "\n")
    return sources


def test_the_live_1d_line_is_drawn_from_the_15_minute_marks(site):
    day = DAYS[-1]
    rows = [{"at": datetime(day.year, day.month, day.day, 14, 30, tzinfo=timezone.utc).isoformat(),
             "event": "session_start", "equity": "1000.00", "day_start_equity": "1000.00"}]
    for i, v in enumerate(("1001.00", "1003.50", "999.00", "1004.25")):
        at = datetime(day.year, day.month, day.day, 14, 45, tzinfo=timezone.utc) + timedelta(minutes=15 * i)
        rows.append({"at": at.isoformat(), "event": "equity_mark", "equity": v, "cash": v, "held": {}, "options": 0})
    sources = _with_live(site, rows)
    now = datetime(day.year, day.month, day.day, 19, 0, tzinfo=timezone.utc)
    html = today.page(sources, {"acct": "live", "range": "1d"}, now)
    assert "$1,004.25" in html                                   # the newest mark is the balance
    assert "▲ $4.25 (0.43%)" in html and ">Today<" in html     # against the session's prior close
    chart = json.loads(__import__("html").unescape(html.split('data-chart="', 1)[1].split('"', 1)[0]))
    assert chart["labels"][0] == "Prior close" and len(chart["labels"]) == 5
    assert chart["series"][0]["text"][-1] == "$1,004.25"
    assert plain.code_speak(html) == []


def test_without_marks_the_live_day_says_when_its_line_starts(server):
    _, html = _get(server, "/?acct=live&range=1d")
    assert "The day&#x27;s line starts at the next session." in html and 'class="big"' in html


def test_the_banner_counts_what_needs_you_and_links_the_inbox(server):
    _, html = _get(server, "/")
    assert '<a class="banner" href="/inbox"><span class="bdot">2</span>' in html
    assert "2 things need a look" in html
    nav = html.split('<nav class="bottom"', 1)[1].split("</nav>", 1)[0]
    assert [label for _, label, _ in shell.TABS] == ["Today", "Trades", "Progress", "Inbox", "More"]
    assert '<span class="n" aria-label="2 need you">2</span>' in nav and 'aria-current=page' in nav


def test_all_lists_every_account_with_today_and_since_it_started(server):
    _, html = _get(server, "/?acct=all")
    for title in ("Live account", "AI trader", "Momentum rules", "Main book", "Leverage ladder"):
        assert f"<b>{title}</b>" in html
    assert "Since each started" in html and "the S&amp;P 500" in html


def test_the_home_screen_app_has_a_manifest_and_an_icon_made_in_code(server):
    status, body = _get(server, shell.MANIFEST)
    m = json.loads(body)
    assert status == 200 and m["display"] == "standalone" and m["start_url"] == "/"
    png = shell.icon(48)
    assert png[:8] == b"\x89PNG\r\n\x1a\n" and b"IHDR" in png[:16]
    import urllib.request

    with urllib.request.urlopen(server + shell.ICON_180, timeout=30) as r:
        assert r.status == 200 and r.headers["Content-Type"] == "image/png" and r.read()[:4] == b"\x89PNG"
    assert "manifest-src 'self'" in web.HEADERS["Content-Security-Policy"]
    _, html = _get(server, "/")
    assert f'<link rel="manifest" href="{shell.MANIFEST}">' in html and "viewport-fit=cover" in html
    assert "env(safe-area-inset-bottom)" in shell.CSS and "prefers-color-scheme:dark" in shell.CSS


def test_the_new_script_sends_nothing_but_gets_to_this_site():
    import re

    calls = re.findall(r"fetch\(([^,)]+)", shell.SCRIPT)
    assert calls == ["location.href", "'/api/digest'"]
    assert "method" not in shell.SCRIPT and "innerHTML" not in shell.SCRIPT and "eval(" not in shell.SCRIPT


def test_tap_targets_are_at_least_44_points():
    for rule in (".seg a{", ".chips a{", ".list li{"):
        block = shell.CSS.split(rule, 1)[1].split("}", 1)[0]
        assert "min-height:44px" in block, rule


def test_after_midnight_in_new_york_the_coming_sessions_plan_still_shows():
    """2026-12-16, 00:30 in New York (9:30 PM Tuesday in Pacific): Wednesday's draft is dated "today" in
    New York, and it is still the plan to show, as "Tomorrow" where the reader is; the session that ran
    is today's, not "Yesterday"."""
    class Src:
        def ledger(self, name):
            return [{"event": "snapshot", "at": "2026-12-15T20:55:00+00:00"}] if name == "ai-trader" else []

        def drafts(self):
            return {"2026-12-16": {"outlook": {"trend": "trend_down", "risk": "risk_off"}, "scenarios": []}}

    now = datetime(2026, 12, 16, 5, 30, tzinfo=timezone.utc)
    html = today.tomorrow_card(Src(), now, {})
    assert ">Tomorrow<" in html and "For Wednesday, the plan expects" in html
    assert "is written at" not in html
    # once Wednesday's session has run, the next plan is Thursday's, not yet written
    class Ran(Src):
        def ledger(self, name):
            return [{"event": "snapshot", "at": "2026-12-16T20:55:00+00:00"}] if name == "ai-trader" else []
    assert "is written at 3:30 PM the evening before" in today.tomorrow_card(Ran(), now + timedelta(hours=18), {})
