"""The read-only dashboard (human ruling 2026-12-09).

1. Strictly read-only: GET and HEAD only, every other method 405, no route
   but the eight pages, no file served by path; no module of the web process
   opens a file for writing, and the data guard refuses its writes.
2. Never serves a key, an .env value, a webhook URL or a token.
3. Loopback only: the server refuses any other bind address.
4. Golden: every number on Home matches the Friday scoreboard for the same
   date (since start, against SPY, max drawdown: the board's own rows) and
   the goals scorecard's month-to-date card (today and month to date).
"""
from __future__ import annotations

import ast
import json
import os
import subprocess
import sys
import textwrap
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

import pytest

import datasafety
from dashboard import feed as feed_mod
from dashboard import pages, svg, views, web
from lab import goals
from lab import scoreboard as board_mod

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
WEB_MODULES = ("web.py", "pages.py", "views.py", "svg.py")

FAKE_WEBHOOK = "https://discord.com/api/webhooks/123456789012345678/abcdefghijklmnopqrstuvwxyzABCDEF0123456789"
FAKE_ANTHROPIC = "sk-ant-api03-FAKEFAKEFAKEFAKEFAKEFAKE"
FAKE_ALPACA = "PKFAKE1234567890ABCDEFGH"
FAKE_ENV_SECRET = "correct-horse-battery-staple-9431"


# -- fixtures --------------------------------------------------------------------------------

def _days(start: date, n: int) -> list[date]:
    out, d = [], start
    while len(out) < n:
        if d.weekday() < 5:
            out.append(d)
        d += timedelta(days=1)
    return out


DAYS = _days(date(2026, 10, 20), 40)                     # into December
SPY = {d: 600.0 * (1 + 0.001 * i) for i, d in enumerate(DAYS)}
QQQ = {d: 500.0 * (1 + 0.0015 * i) for i, d in enumerate(DAYS)}
SPMO = {d: 100.0 * (1 - 0.0005 * i) for i, d in enumerate(DAYS)}


def _stamp(d: date, hour: int = 20) -> str:
    return datetime(d.year, d.month, d.day, hour, 0, tzinfo=timezone.utc).isoformat()


def _snapshots(start_equity: float, drift: float) -> list[dict]:
    rows = []
    for i, d in enumerate(DAYS):
        equity = start_equity * (1 + drift * i + (0.004 if i % 7 == 3 else 0))
        rows.append({"at": _stamp(d), "event": "snapshot", "equity": f"{equity:.2f}", "cash": f"{equity:.2f}",
                     "high_water_mark": f"{start_equity * 1.05:.2f}", "positions": []})
    return rows


def _paper_ledger() -> list[dict]:
    d0, d1 = DAYS[30], DAYS[31]
    return _snapshots(100000.0, 0.0004) + [
        {"at": _stamp(d0, 15), "event": "position_opened", "pid": "p1", "symbol": "XLE", "instrument": "etf",
         "setup": "orb", "entry_mode": "trigger", "origin": "evening_scenario", "horizon": "days", "confidence": 60,
         "thesis": f"energy breakout; see {FAKE_WEBHOOK}", "invalidation": "back inside the range",
         "stop": "90.00", "target": "110.00"},
        {"at": _stamp(d0, 15), "event": "settled", "pid": "p1", "side": "buy", "filled_qty": "10", "avg_price": "100",
         "symbol": "XLE", "instrument": "etf", "reason": "entry"},
        {"at": _stamp(d1, 16), "event": "settled", "pid": "p1", "side": "sell", "filled_qty": "10", "avg_price": "105",
         "symbol": "XLE", "instrument": "etf", "reason": "target"},
        {"at": _stamp(d1, 16), "event": "position_closed", "pid": "p1", "symbol": "XLE", "reason": "target"},
        {"at": _stamp(DAYS[-1], 14), "event": "plan_pass", "scan": "morning",
         "regime": {"trend": "trend_down", "risk": "risk_off", "reasoning": "SPY below both averages"},
         "watchlist": [], "cost_usd": "0.2", "searches": 2},
        {"at": _stamp(DAYS[-1], 14), "event": "trigger_armed", "tid": "T-1", "plan": "morning",
         "trigger": {"symbol": "QQQ", "setup": "orb", "direction": "down", "instrument": "put", "expires": "13:15",
                     "origin": "evening_scenario"}},
        {"at": _stamp(DAYS[-1], 14), "event": "trigger_armed", "tid": "T-2", "plan": "morning",
         "trigger": {"symbol": "LLY", "setup": "trend_pullback", "direction": "up", "instrument": "stock"}},
        {"at": _stamp(DAYS[-1], 18), "event": "trigger_done", "tid": "T-2", "outcome": "expired",
         "detail": "not fired by 13:30 ET"},
    ]


def _live_ledger() -> list[dict]:
    return [{"at": _stamp(DAYS[2], 14), "event": "mirroring_started"},
            {"at": _stamp(DAYS[30], 15), "event": "skip", "pid": "p1", "why": "copied 420 seconds late"}]


@pytest.fixture
def site(tmp_path):
    root = tmp_path / "Agentic"
    for account, rows in (("ai-trader", _paper_ledger()), ("live-mirror", _live_ledger()),
                          ("ladder", _snapshots(100000.0, 0.0006))):
        directory = root / "data-lab" / account
        directory.mkdir(parents=True)
        (directory / "ledger.jsonl").write_text("\n".join(json.dumps(r) for r in rows) + "\n", encoding="utf-8")
    prep = root / "data-lab" / "ai-prep"
    prep.mkdir()
    (prep / f"draft-{DAYS[-1]}.json").write_text(json.dumps({
        "for_session": DAYS[-1].isoformat(), "written_at": _stamp(DAYS[-2], 23), "review": "a quiet day",
        "outlook": {"trend": "trend_down", "risk": "risk_off", "reasoning": "below both averages"},
        "economic_calendar": [{"time_et": "14:00", "event": "FOMC", "why_it_matters": "rates"}],
        "company_events": [], "scenarios": [{"id": "S1", "symbol": "QQQ", "branch": "gap_down", "setup": "orb",
                                             "direction": "down", "instrument": "put", "stop_pct": "2.0",
                                             "target_pct": "4.5", "confidence": 62, "reasoning": "continuation"}],
        "refused": [], "cost_usd": "0.33"}), encoding="utf-8")
    (prep / f"watch-{DAYS[-1]}.jsonl").write_text(json.dumps({"at": _stamp(DAYS[-1], 11), "flags": [], "gaps": []}) + "\n")
    feed = _feed(root)
    feed_path = tmp_path / "dashboard-feed" / "feed.json"
    feed_path.parent.mkdir()
    feed_path.write_text(json.dumps(feed, default=str), encoding="utf-8")
    return views.Sources(root, feed_path), feed


def _board(root: Path):
    ai = [json.loads(l) for l in (root / "data-lab/ai-trader/ledger.jsonl").read_text().splitlines()]
    ladder = [json.loads(l) for l in (root / "data-lab/ladder/ledger.jsonl").read_text().splitlines()]
    main = {d: 100000.0 * (1 + 0.0002 * i) for i, d in enumerate(DAYS)}
    momentum = {d: 1.0 + 0.0003 * i for i, d in enumerate(DAYS[5:])}
    b = board_mod.build(ladder_events=ladder, ai_events=ai, exec_lines=[], spy=SPY, main_equity=main,
                        rung_labels={}, momentum=momentum, spmo=SPMO)
    return b, ai, ladder, main, momentum


def _feed(root: Path) -> dict:
    b, ai, ladder, main, momentum = _board(root)
    live_close = {d: 1000.0 * (1 + 0.0007 * i) for i, d in enumerate(DAYS[3:])}
    series = {"ai": feed_mod._series(board_mod.daily_last(ai, "equity")),
              "ladder": feed_mod._series(board_mod.daily_last(ladder, "equity")),
              "main": feed_mod._series(main), "momentum": feed_mod._series(momentum),
              "live_index": feed_mod._series(goals.index(live_close, {})), "live_close": feed_mod._series(live_close),
              "spy": feed_mod._series(SPY), "spmo": feed_mod._series(SPMO), "qqq": feed_mod._series(QQQ)}
    rows = [feed_mod._row(r) for r in b.rows]
    return {"written_at": datetime.now(timezone.utc).isoformat(), "market_open": False, "errors": [],
            "today": DAYS[-1].isoformat(), "series": series,
            "board": {"rows": rows, "text": board_mod.render(b, DAYS[-1]), "refusal_lines": [], "twin_lines": []},
            "home": feed_mod.home_rows(series, rows),
            "kill": [{"label": "AI trader: kill switch", "equity": 98000.0, "trip": 88000.0, "distance": 0.1136,
                      "tripped": False, "halted": False, "basis": "12% below the high-water mark 100,000.00"}],
            "goals": [{"account": "AI trader (paper)", "label": "month to date", "start": "2026-12-01",
                       "end": DAYS[-1].isoformat(), "since": None, "breaches": [], "notes": [],
                       "goals": [{"name": "return vs SPY", "met": True, "value": "+0.10 pts"},
                                 {"name": "mean R", "met": False, "value": "-0.10R"},
                                 {"name": "chasing", "met": None, "value": "n/a"}]}],
            "alerts": [{"at": _stamp(DAYS[-1], 18), "source": "live-mirror", "channel": "#urgent",
                        "tier": "URGENT", "type": "live-x", "title": "Live mirror: bought XLE", "delivered": True,
                        "reason": ""},
                       {"at": _stamp(DAYS[-1], 17), "source": "main", "channel": "#reports",
                        "tier": "DAILY", "type": "DATA:quotes:x", "title": "Data gap: quotes", "delivered": True,
                        "reason": ""}],
            "units": {"system": [{"Id": "agentic-paper.service", "ActiveState": "inactive", "SubState": "dead",
                                  "Result": "success"}], "user": []},
            "momentum": {"holdings": [{"symbol": "TGT", "quantity": 10.0, "cost": 1000.0, "value": 1100.0,
                                       "first": "2026-12-01"}],
                         "plan": {"month": "2026-12", "targets": [{"symbol": "TGT", "weight": "0.066", "rank": 2,
                                                                   "sector": "shops"}], "sold": {}, "vetoed": {}},
                         "state": {"note": "done"},
                         "daily": {"day": DAYS[-1].isoformat(), "started": "2026-10-15",
                                   "today": {"v1.1 live": 0.001, "spmo": 0.0}, "week": {"v1.1 live": 0.01},
                                   "since": {"v1.1 live": -0.003, "spmo": -0.12}},
                         "since": {d.isoformat(): {"v1.1 live": 0.001 * i, "spmo": -0.001 * i}
                                   for i, d in enumerate(DAYS[5:])}},
            "learning": {"journal": 3, "grades": 2, "scorecard": ["calibration: n/a"], "flagged": [],
                         "hypotheses": [], "playbook": [], "mining": ""},
            "reviews": [{"month": "2026-11", "text": "the November review"}]}


def _get(base: str, path: str, method: str = "GET") -> tuple[int, str]:
    request = urllib.request.Request(base + path, method=method, data=b"x=1" if method in ("POST", "PUT", "PATCH") else None)
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return response.status, response.read().decode("utf-8")
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode("utf-8")


@pytest.fixture
def server(site, monkeypatch):
    sources, _ = site
    # pages render as of the fixture's last session, 14:00 ET
    monkeypatch.setattr(web, "CLOCK", lambda: datetime(DAYS[-1].year, DAYS[-1].month, DAYS[-1].day, 19, 0,
                                                       tzinfo=timezone.utc))
    srv, _thread = web.serve_in_thread(sources)
    yield f"http://127.0.0.1:{srv.server_address[1]}"
    srv.shutdown()
    srv.server_close()


# -- 1. read-only ----------------------------------------------------------------------------

@pytest.mark.parametrize("path", list(pages.PAGES))
def test_every_page_renders(server, path):
    status, body = _get(server, path)
    assert status == 200, body
    assert "<html" in body and "Read-only" in body


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE", "OPTIONS"])
@pytest.mark.parametrize("path", ["/", "/trades", "/halt", "/resume"])
def test_every_method_but_get_and_head_is_refused(server, method, path):
    status, _ = _get(server, path, method)
    assert status == 405


@pytest.mark.parametrize("path", ["/halt", "/resume", "/api/orders", "/config", "/.env", "/../.env",
                                  "/static/../../.env", "/feed.json", "/data-lab/ai-trader/ledger.jsonl", "//etc/passwd"])
def test_nothing_but_the_pages_is_served(server, path):
    status, _ = _get(server, path)
    assert status == 404


def test_head_is_answered_without_a_body(server):
    status, body = _get(server, "/", "HEAD")
    assert status == 200 and body == ""


def test_only_the_eight_pages_exist_and_the_handler_has_no_write_method():
    assert set(pages.PAGES) == {"/", "/report-card", "/plan", "/trades", "/returns", "/momentum", "/learning", "/health"}
    for name in ("do_POST", "do_PUT", "do_PATCH", "do_DELETE"):
        assert getattr(web.Handler, name) is web.Handler._refuse


def test_no_web_module_opens_a_file_for_writing_or_touches_a_broker():
    for name in WEB_MODULES:
        tree = ast.parse((SRC / "dashboard" / name).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                func = node.func
                called = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
                assert called not in ("write_text", "write_bytes", "unlink", "rename", "replace", "mkdir",
                                      "rmdir", "remove", "touch", "submit_order", "place_order", "cancel_order"), \
                    f"{name} calls {called}"
                if called == "open":
                    modes = [a.value for a in node.args[1:2] if isinstance(a, ast.Constant)] + \
                            [k.value.value for k in node.keywords if k.arg == "mode" and isinstance(k.value, ast.Constant)]
                    assert modes and all(set(m) <= set("rbt") for m in modes), f"{name} opens a file to write"
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                names = [a.name for a in node.names] + [getattr(node, "module", "") or ""]
                assert not any(n in ("AlpacaAdapter", "RobinhoodClient", "execution.alpaca", "execution.robinhood")
                               or n.startswith("orchestrator") for n in names), f"{name} imports {names}"


def test_the_dashboard_unit_is_not_production_and_the_guard_refuses_its_writes(tmp_path):
    # the web unit's cgroup: never an agentic-* system unit
    assert datasafety.current_unit("0::/system.slice/trading-dashboard.service\n") is None
    assert datasafety.current_unit("0::/user.slice/user-1000.slice/user@1000.service/app.slice/"
                                   "dashboard-feed.service\n") is None
    prod = tmp_path / "prod"
    prod.mkdir()
    (prod / "ledger.jsonl").write_text("{}\n")
    (prod / datasafety.MARKER).write_text("test production tree\n")
    code = textwrap.dedent(f'''
        import sys
        import dashboard, datasafety
        from dashboard import web, views
        assert datasafety.guarded() and not datasafety.production_process()
        out = []
        for mode in ("a", "w", "r+"):
            try:
                open({str(prod / "ledger.jsonl")!r}, mode)
                out.append("WROTE " + mode)
            except datasafety.ProductionDataWriteRefused:
                out.append("REFUSED " + mode)
        open({str(prod / "ledger.jsonl")!r}, "r").read()
        print(" ".join(out))
    ''')
    env = dict(os.environ, PYTHONPATH=str(SRC))
    result = subprocess.run([sys.executable, "-c", code], cwd=str(tmp_path), env=env, capture_output=True, text=True,
                            timeout=120)
    assert result.stdout.split() == ["REFUSED", "a", "REFUSED", "w", "REFUSED", "r+"], result.stdout + result.stderr


def test_the_feed_never_writes_a_production_tree(tmp_path):
    prod = tmp_path / "prod"
    prod.mkdir()
    (prod / datasafety.MARKER).write_text("test production tree\n")
    with pytest.raises(datasafety.ProductionDataWriteRefused):
        feed_mod.run(prod / "feed")


# -- 2. no secrets ---------------------------------------------------------------------------

def test_the_feed_scrubs_every_secret_value_and_shape(tmp_path):
    dotenv = tmp_path / ".env"
    dotenv.write_text(f"ALPACA_API_KEY={FAKE_ALPACA}\nODD_NAME={FAKE_ENV_SECRET}\n# comment\nSHORT=abc\n")
    environ = {"DISCORD_WEBHOOK_URGENT": FAKE_WEBHOOK, "ANTHROPIC_API_KEY": FAKE_ANTHROPIC, "HOME": "/home/x"}
    secrets = feed_mod.secret_values(environ, dotenv)
    text = json.dumps({"a": f"{FAKE_WEBHOOK} {FAKE_ANTHROPIC} {FAKE_ALPACA} {FAKE_ENV_SECRET}",
                       "b": "https://discord.com/api/webhooks/99/other-token-not-in-env"})
    out = feed_mod.scrub(text, secrets)
    for value in (FAKE_WEBHOOK, FAKE_ANTHROPIC, FAKE_ALPACA, FAKE_ENV_SECRET, "other-token-not-in-env"):
        assert value not in out
    assert "/home/x" not in secrets                       # HOME is not secret-named and not in .env


def test_no_page_serves_a_key_a_webhook_or_a_token(server, site):
    _, feed = site
    # a ledger row carries a webhook URL in its thesis (fixture); the feed is planted too
    sources, _ = site
    planted = dict(feed, errors=[f"board: KeyError: {FAKE_ANTHROPIC} token={FAKE_ENV_SECRET}"],
                   reviews=[{"month": "2026-11", "text": f"see {FAKE_WEBHOOK} and {FAKE_ALPACA}"}])
    sources.feed_path.write_text(json.dumps(planted, default=str), encoding="utf-8")
    for path in list(pages.PAGES) + ["/learning?month=2026-11", "/trades?setup=orb"]:
        status, body = _get(server, path)
        assert status == 200
        for value in (FAKE_WEBHOOK, FAKE_ANTHROPIC, FAKE_ALPACA, FAKE_ENV_SECRET, "/api/webhooks/"):
            assert value not in body, (path, value)


def test_the_web_unit_cannot_see_the_env_file_or_the_oauth_grant():
    unit = (ROOT / "ops" / "dashboard" / "trading-dashboard.service").read_text(encoding="utf-8")
    assert "User=dashboard" in unit and "ProtectHome=tmpfs" in unit and "ProtectSystem=strict" in unit
    assert "/home/agentic/Agentic/.env" in unit and "/home/agentic/.config/agentic" in unit
    assert "IPAddressDeny=any" in unit and "--host 127.0.0.1" in unit
    bound = next(line for line in unit.splitlines() if line.startswith("BindReadOnlyPaths="))
    assert ".env" not in bound and ".config" not in bound and "/home/agentic/Agentic " not in bound + " "
    assert "EnvironmentFile" not in unit


# -- 3. loopback only ------------------------------------------------------------------------

@pytest.mark.parametrize("host", ["0.0.0.0", "::", "100.64.0.1", "137.184.59.200", ""])
def test_the_server_binds_to_loopback_only(site, host):
    sources, _ = site
    with pytest.raises(ValueError):
        web.make_server(sources, host, 0)


def test_query_parameters_are_whitelisted_by_name_and_shape():
    q = web.clean_query("day=2026-12-09&setup=orb&range=3m&evil=1&month=<script>&channel=urgent&from=x")
    assert q == {"day": "2026-12-09", "setup": "orb", "range": "3m", "channel": "urgent"}


# -- 4. golden: Home against the Friday scoreboard -------------------------------------------

def test_every_home_number_matches_the_friday_scoreboard(site):
    _, feed = site
    text = feed["board"]["text"]
    rows = {r["name"]: r for r in feed["board"]["rows"]}
    for h in feed["home"]:
        name = next((row for key, _, row, _ in feed_mod.ACCOUNTS if key == h["key"]), None)
        if name is None:
            continue
        row = rows[name]
        line = next(l for l in text.splitlines() if l.startswith(name[:36]))
        assert h["since"] == row["ret"] and h["since_vs_spy"] == row["vs_spy"] and h["max_dd"] == row["max_dd"]
        for value in (h["since"], h["since_vs_spy"], h["max_dd"]):
            assert board_mod._pct(value) in line, (name, value, line)


def test_home_month_to_date_matches_the_goals_card(site):
    sources, feed = site
    ai = sources.ledger("ai-trader")
    spy = {date.fromisoformat(k): v for k, v in feed["series"]["spy"].items()}
    end = DAYS[-1]
    goals_list, _ = goals._return_goals(goals.paper_closes(ai), spy, end.replace(day=1), end)
    value = goals_list[0].value
    home = next(h for h in feed["home"] if h["key"] == "ai")
    assert f"({home['mtd']:+.2%} vs SPY {home['mtd_spy']:+.2%})" in value
    live = next(h for h in feed["home"] if h["key"] == "live")
    index = {date.fromisoformat(k): v for k, v in feed["series"]["live_index"].items()}
    ret, a, b = goals.window_return(index, end.replace(day=1), end)
    assert live["mtd"] == ret and live["mtd_spy"] == goals._spy_between(spy, a, b)


def test_home_renders_the_board_figures_as_the_board_prints_them(server, site):
    _, feed = site
    status, body = _get(server, "/")
    assert status == 200
    for h in feed["home"]:
        if h.get("since") is not None:
            assert f"{h['since']:+.2%}" in body


def test_the_home_page_shows_the_regime_the_armed_trigger_and_the_urgent_card(server):
    status, body = _get(server, "/")
    assert "trend_down" in body and "QQQ" in body and "Live mirror: bought XLE" in body
    assert "LLY expired" in body                              # done today, not armed


# -- the views ------------------------------------------------------------------------------

def test_trades_show_the_live_copy_or_why_not(site):
    sources, _ = site
    rows = views.trades(sources.ledger("ai-trader"), sources.ledger("live-mirror"))
    assert len(rows) == 1
    r = rows[0]
    assert r["symbol"] == "XLE" and abs(r["r"] - 0.5) < 1e-9 and r["exit"] == 105.0
    assert r["live"]["skip"] == "copy too late"


def test_plan_days_track_each_trigger_to_its_outcome(site):
    sources, _ = site
    days = views.plan_days(sources.ledger("ai-trader"), sources.drafts(), sources.watches())
    today = days[0]
    assert today.day == DAYS[-1] and today.draft is not None and len(today.watch) == 1
    assert {t["tid"]: t["outcome"] for t in today.triggers} == {"T-1": "armed", "T-2": "expired"}


def test_the_charts_rebase_and_draw_one_axis():
    s = {DAYS[0]: 100.0, DAYS[1]: 110.0, DAYS[2]: 99.0}
    assert svg.rebase(s) == {DAYS[0]: 0.0, DAYS[1]: pytest.approx(0.1), DAYS[2]: pytest.approx(-0.01)}
    assert svg.drawdown(s)[DAYS[2]] == pytest.approx(-0.1)
    html = svg.line_chart("t", [("a", 1, svg.rebase(s)), ("SPY", 2, svg.rebase(s))])
    assert html.count("<svg") == 1 and "data-chart" in html and "<table" in html


def test_the_cache_rereads_a_changed_file(tmp_path):
    path = tmp_path / "x.jsonl"
    path.write_text('{"a": 1}\n')
    assert views.cached(path, views.jsonl) == [{"a": 1}]
    path.write_text('{"a": 1}\n{"b": 2}\n')
    os.utime(path, ns=(path.stat().st_atime_ns, path.stat().st_mtime_ns + 10_000_000))
    assert views.cached(path, views.jsonl) == [{"a": 1}, {"b": 2}]


def test_nothing_outside_the_dashboard_imports_it():
    # the dashboard is a report for the human: no engine, prompt or sizing path reads it
    users = []
    for path in SRC.rglob("*.py"):
        if path.parts[-2] == "dashboard" and path.parent.parent == SRC:
            continue
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom) and (node.module or "").split(".")[0] == "dashboard" or \
                    isinstance(node, ast.Import) and any(a.name.split(".")[0] == "dashboard" for a in node.names):
                users.append(str(path.relative_to(SRC)))
    assert users == []


def test_momentum_holdings_come_from_the_audit_log_as_written(tmp_path, monkeypatch):
    # the audit log is compact JSON; holdings are net momentum fills, other strategies ignored
    data = tmp_path / "data"
    (data / "momentum").mkdir(parents=True)
    rows = [
        {"kind": "decision", "decision_id": "m1", "sizing": {"strategy": "momentum"}, "gate": {"order": {"symbol": "TGT"}}},
        {"kind": "decision", "decision_id": "j1", "sizing": {"strategy": "judged"}, "gate": {"order": {"symbol": "TGT"}},
         "research": {"thesis": "momentum in the name"}},
        {"kind": "fill", "decision_id": "m1", "recorded_at": "2026-12-01T15:00:00Z", "side": "buy",
         "filled_quantity": "10", "filled_value": "1000"},
        {"kind": "fill", "decision_id": "m1", "recorded_at": "2026-12-02T15:00:00Z", "side": "sell",
         "filled_quantity": "4", "filled_value": "420"},
        {"kind": "fill", "decision_id": "j1", "recorded_at": "2026-12-01T15:00:00Z", "side": "buy",
         "filled_quantity": "99", "filled_value": "9900"},
    ]
    (data / "audit.jsonl").write_text("\n".join(json.dumps(r, separators=(",", ":")) for r in rows) + "\n")
    (data / datasafety.MARKER).write_text("test production tree\n")
    monkeypatch.setenv("AGENTIC_PRODUCTION_DATA_DIR", str(data))
    feed = {"main_positions": [{"symbol": "TGT", "quantity": "105", "market_value": "11550"}]}
    feed_mod.momentum_section(feed)
    (h,) = feed["momentum"]["holdings"]
    assert h["symbol"] == "TGT" and h["quantity"] == 6 and h["cost"] == 580 and h["value"] == pytest.approx(660)
