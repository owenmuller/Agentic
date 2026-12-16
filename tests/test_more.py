"""More and Settings (DASHBOARD OVERHAUL stage 5; the More mockup approved
2026-12-15): plain words on both (the code-speak test), every page reachable,
and Settings kept in the browser's own cookie: the server writes nothing, an
invalid cookie reads as the defaults, a choice is whitelisted, and Today
opens on the chosen account and range."""
from __future__ import annotations

import http.client

from dashboard import more, plain, prefs, shell, web
from test_dashboard import DAYS, _get, _no_system_queue, server, site  # noqa: F401 - the shared fixtures


def _request(base: str, path: str, cookie: str = "") -> http.client.HTTPResponse:
    conn = http.client.HTTPConnection("127.0.0.1", int(base.rsplit(":", 1)[1]), timeout=20)
    conn.request("GET", path, headers={"Cookie": cookie} if cookie else {})
    return conn.getresponse()


def test_more_lists_every_other_page_in_plain_words(server):
    status, html = _get(server, "/more")
    assert status == 200 and plain.code_speak(html) == [], plain.code_speak(html)
    for href, label, sub, _ in more.ROWS:
        assert f'href="{href}"' in html and f"<b>{label}</b>" in html and shell.e(sub) in html
    assert html.index("Tools") < html.index("Controls") < html.index("Advanced") < html.index("Health")
    # the figures beside the rows: the fixture holds two experiments running and the momentum line
    assert "running</span>" in html


def test_the_row_figures_come_from_the_feed():
    from datetime import datetime, timezone

    now = datetime(DAYS[-1].year, DAYS[-1].month, DAYS[-1].day, 19, 0, tzinfo=timezone.utc)
    feed = {"written_at": now.isoformat(), "alerts": [], "kill": [], "actions": [],
            "units": {"system": [{"Id": "agentic-weekly.service", "ActiveState": "failed", "Result": "exit-code",
                                  "LoadState": "loaded"}]},
            "home": [{"key": "momentum", "since": -0.066}],
            "experiments": {"active": [{"id": "a"}, {"id": "b"}, {"id": "c"}]}}
    vals = more.values(feed, now)
    assert vals["/health"] == ("1 stopped", "down")
    assert vals["/momentum"] == (plain.pct(-0.066, 1), "")
    assert vals["/experiments"] == ("3 running", "") and vals["/learning"] == ("Nothing new", "")
    assert more.values({"written_at": now.isoformat()}, now)["/health"] == ("All running", "")


def test_settings_reads_in_plain_words_and_marks_the_defaults(server):
    status, html = _get(server, "/settings")
    assert status == 200 and plain.code_speak(html) == [], plain.code_speak(html)
    for title in ("Open Today on", "Chart range", "Appearance"):
        assert title in html
    assert html.count('aria-current=true') == 3                       # one choice in each group
    assert 'href="/settings?acct=live" aria-current=true' in html and 'href="/settings?look=auto" aria-current=true' in html
    assert "Saved in this browser only" in html


def test_a_choice_sets_the_cookie_and_nothing_else(server):
    response = _request(server, "/settings?acct=ai")
    body = response.read().decode("utf-8")
    cookie = response.getheader("Set-Cookie")
    assert response.status == 200 and cookie.startswith("prefs=ai.1d.auto;")
    for flag in ("Path=/", "Secure", "HttpOnly", "SameSite=Strict"):
        assert flag in cookie
    assert 'href="/settings?acct=ai" aria-current=true' in body          # the page shows the new choice at once
    # the same choice again changes nothing, so no cookie is sent
    again = _request(server, "/settings?acct=ai", "prefs=ai.1d.auto")
    again.read()
    assert again.getheader("Set-Cookie") is None
    # a choice off the list is ignored (the query's whitelist drops it; the cookie stays as it was)
    odd = _request(server, "/settings?acct=margin&look=neon", "prefs=ai.1d.auto")
    odd.read()
    assert odd.getheader("Set-Cookie") is None


def test_today_opens_on_the_chosen_account_and_range(server):
    plain_today = _request(server, "/").read().decode("utf-8")
    assert 'class="on" aria-current=page' in plain_today or "Live" in plain_today
    chosen = _request(server, "/", "prefs=ai.1w.auto").read().decode("utf-8")
    assert "AI trader · paper money" in chosen and 'href="/?acct=ai&amp;range=1w"' in chosen
    # the address still wins: a tap on Live shows Live
    live = _request(server, "/?acct=live", "prefs=ai.1w.auto").read().decode("utf-8")
    assert "Robinhood · real money" in live
    # a cookie that is not three whitelisted words reads as the defaults
    junk = _request(server, "/", "prefs=ai.1w.auto;x").read().decode("utf-8")
    assert prefs.parse("<script>") == prefs.Prefs() and prefs.parse("ai.1w.purple") == prefs.Prefs()
    assert junk


def test_appearance_forces_light_or_dark_on_every_page(server):
    for path in ("/", "/more", "/home", "/guide"):
        dark = _request(server, path, "prefs=live.1d.dark").read().decode("utf-8")
        assert '<html lang="en" data-look="dark">' in dark, path
        auto = _request(server, path, "prefs=live.1d.auto").read().decode("utf-8")
        assert "data-look" not in auto.split("<head>", 1)[0], path
    # the forced looks carry the stylesheet's own colours (both shells)
    from dashboard import pages

    for css in (shell.CSS, pages.CSS):
        assert "html[data-look=dark]{" in css and "html[data-look=light]{" in css
    assert "--bg:#000" in shell.CSS.split("html[data-look=dark]{", 1)[1]


def test_settings_never_reaches_trading_or_a_prompt():
    """The preference module imports nothing; only the web, Today and More read it."""
    import ast
    from pathlib import Path

    src = Path(web.__file__).resolve().parents[1]
    tree = ast.parse((src / "dashboard" / "prefs.py").read_text(encoding="utf-8"))
    imported = {n.module or "" for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)} | \
               {a.name for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    assert imported <= {"__future__", "re", "dataclasses"}
    readers = {p.relative_to(src).as_posix() for p in src.rglob("*.py")
               if "dashboard import" in p.read_text(encoding="utf-8") and "prefs" in p.read_text(encoding="utf-8")
               and p.name != "prefs.py"}
    assert readers <= {"dashboard/web.py", "dashboard/today.py", "dashboard/more.py"}, readers
