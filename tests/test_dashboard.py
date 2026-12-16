"""The dashboard (human ruling 2026-12-09; the action inbox, rulings 2026-12-10, items 7-9).

1. Executes nothing: GET and HEAD serve the pages, the read-only probes and
   the action preview; the one POST (/action/confirm) writes one request
   file into the queue (tests/test_actions.py) and every other method is
   405; no file is served by path; no other code of the web process opens a
   file for writing or runs a program, and the data guard refuses its writes.
2. Never serves a key, an .env value, a webhook URL or a token.
3. Loopback only: the server refuses any other bind address.
4. Golden: every number on Home matches the Friday scoreboard for the same
   date (since start, against SPY, max drawdown: the board's own rows) and
   the goals scorecard's month-to-date card (today and month to date).
"""
from __future__ import annotations

import ast
import inspect
import json
import os
import subprocess
import sys
import textwrap
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest

import datasafety
from dashboard import feed as feed_mod
from dashboard import digest as dg
from dashboard import actions, investigations
from dashboard import identity as identity_mod
from dashboard import pages, svg, views, web
from lab import goals
from lab import scoreboard as board_mod

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "src"
WEB_MODULES = ("web.py", "pages.py", "views.py", "svg.py", "digest.py", "explain.py", "experiments.py", "letter.py",
               "plain.py", "shell.py", "today.py",
               "identity.py", "actions.py")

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


@pytest.fixture(autouse=True)
def _no_system_queue(tmp_path, monkeypatch):
    """The action pages read the fixer's log, the executor's results and the
    queue: in a test, empty folders, never the droplet's /var/lib."""
    monkeypatch.setattr(actions, "AUDIT", tmp_path / "fixer" / "audit.jsonl")
    monkeypatch.setattr(actions, "RESULTS", tmp_path / "results")
    monkeypatch.setattr(actions, "QUEUE", tmp_path / "queue")
    monkeypatch.setattr(investigations, "REPORTS", tmp_path / "reports")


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
    (prep / f"watch-{DAYS[-1]}.jsonl").write_text(json.dumps({"at": _stamp(DAYS[-1], 11), "flags": [["S3", "SPY moved 1.2 ATR overnight"]], "gaps": []}) + "\n")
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
            "reviews": [{"month": "2026-11", "text": "the November review"}],
            "experiments": {"active": [
                {"id": "fund_book", "title": "Fund ideas against single names", "started": "2026-12-02",
                 "measures": "fund ideas against single names", "rule": "graded after the 20th session",
                 "fraction": 0.35, "count": "session 7 of 20, about Dec 30", "due": "2026-12-30", "status": ""},
                {"id": "wider_stops", "title": "Wider stops", "started": "2026-12-02", "measures": "replays",
                 "rule": "your ruling", "fraction": 1.0, "count": "the evidence is in",
                 "status": "Waiting for your ruling."}],
                "closed": [{"title": "Research brief A/B", "ran": "2026-10-16 to 2026-12-02", "verdict": "Ended flat."}]},
            "letter": {"week": (DAYS[-1] - timedelta(days=DAYS[-1].weekday())).isoformat(), "final": False,
                       "sent": False, "title": "Week of Dec 7",
                       "sentences": ["This week the AI trader (paper) +0.4%, against SPY's +1.0%.",
                                     "It closed no trades.", "No rule changed."]}}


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


# -- 1. nothing executes from the web; one route writes one request ---------------------------

@pytest.mark.parametrize("path", list(pages.PAGES))
def test_every_page_renders(server, path):
    status, body = _get(server, path)
    assert status == 200, body
    assert "<html" in body and "Nothing here places a trade" in body


@pytest.mark.parametrize("method", ["POST", "PUT", "PATCH", "DELETE", "OPTIONS"])
@pytest.mark.parametrize("path", ["/", "/trades", "/halt", "/resume", "/whoami", "/action", "/controls"])
def test_every_method_but_get_and_head_is_refused(server, method, path):
    status, _ = _get(server, path, method)
    assert status == 405


@pytest.mark.parametrize("path", ["/halt", "/resume", "/api/orders", "/config", "/.env", "/../.env",
                                  "/static/../../.env", "/feed.json", "/data-lab/ai-trader/ledger.jsonl", "//etc/passwd",
                                  "/action/confirm"])
def test_nothing_but_the_pages_is_served(server, path):
    status, _ = _get(server, path)
    assert status == 404


def test_head_is_answered_without_a_body(server):
    status, body = _get(server, "/", "HEAD")
    assert status == 200 and body == ""


def test_only_the_pages_exist_and_one_post_route():
    assert set(pages.PAGES) == {"/", "/inbox", "/guide", "/experiments", "/home", "/report-card", "/plan", "/trades", "/case",
                                "/returns", "/momentum", "/learning", "/health", "/more", "/controls", "/actions",
                                "/investigation"}
    for name in ("do_PUT", "do_PATCH", "do_DELETE", "do_OPTIONS", "do_TRACE", "do_CONNECT"):
        assert getattr(web.Handler, name) is web.Handler._refuse
    assert (web.PREVIEW, web.CONFIRM) == ("/action", "/action/confirm")


#: the lab modules that trade or run an account: never imported by the web
LAB_ENGINES = ("lab.__main__", "lab.ai_trader", "lab.live_mirror", "lab.engine", "lab.planner_engine", "lab.prep_cycle",
               "lab.ladder", "lab.exec_test")
WRITE_CALLS = ("write_text", "write_bytes", "unlink", "rename", "replace", "mkdir", "rmdir", "remove", "touch",
               "fchmod", "chmod", "makedirs", "submit_order", "place_order", "cancel_order", "system",
               "popen", "Popen", "run", "call", "check_call", "check_output", "execv", "execve", "spawn")


def test_the_web_writes_only_the_request_file_and_runs_nothing():
    """The 2026-12-09 fence, narrowed by the 2026-12-10 ruling (item 7): the
    one writing function is ``actions.write_request``, into the queue; no web
    module runs a program, opens a file to write elsewhere or touches a broker."""
    writer = None
    for name in WEB_MODULES:
        tree = ast.parse((SRC / "dashboard" / name).read_text(encoding="utf-8"))
        allowed: set[int] = set()
        for fn in ast.walk(tree):
            if isinstance(fn, ast.FunctionDef) and name == "actions.py" and fn.name == "write_request":
                writer = fn
                allowed |= {id(n) for n in ast.walk(fn)}
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and id(node) not in allowed:
                func = node.func
                called = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
                assert called not in WRITE_CALLS, f"{name} calls {called}"
                if called == "open":
                    modes = [a.value for a in node.args[1:2] if isinstance(a, ast.Constant)] + \
                            [k.value.value for k in node.keywords if k.arg == "mode" and isinstance(k.value, ast.Constant)]
                    assert modes and all(set(m) <= set("rbt") for m in modes), f"{name} opens a file to write"
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                module = getattr(node, "module", "") or ""
                names = [a.name for a in node.names] + [module] + [f"{module}.{a.name}" for a in node.names]
                assert not any(n in ("AlpacaAdapter", "RobinhoodClient", "execution.alpaca", "execution.robinhood",
                                     "subprocess", "shutil", "pty")
                               or n.startswith("orchestrator") or n in LAB_ENGINES
                               for n in names), \
                    f"{name} imports {names}"
    assert writer is not None
    source = inspect.getsource(actions.write_request)
    assert "queue / f\"{request['id']}.json\"" in source and "os.O_EXCL" in source and "0o640" in source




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
    assert "IPAddressDeny=any" in unit and "--unix /run/dashboard/web.sock" in unit and "--host" not in unit
    assert "RestrictAddressFamilies=AF_UNIX\n" in unit and "RuntimeDirectoryMode=0750" in unit and "IPAddressAllow" not in unit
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
    status, body = _get(server, "/home")
    assert status == 200
    for h in feed["home"]:
        if h.get("since") is not None:
            assert f"{h['since']:+.2%}" in body


def test_the_home_page_shows_the_regime_the_armed_trigger_and_the_urgent_card(server):
    status, body = _get(server, "/home")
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


# -- the Digest (the landing page) ----------------------------------------------------------

def _digest_body(html: str) -> str:
    return html.split('<div class="digest">', 1)[1].split("<script>", 1)[0]


def test_the_digest_is_the_landing_page_in_plain_words(server, site):
    sources, feed = site
    pinned = datetime(DAYS[-1].year, DAYS[-1].month, DAYS[-1].day, 18, 55, tzinfo=timezone.utc)
    sources.feed_path.write_text(json.dumps(dict(feed, written_at=pinned.isoformat()), default=str), encoding="utf-8")
    status, html = _get(server, "/inbox")
    assert status == 200 and "<title>Inbox" in html
    body = _digest_body(html)
    # 1. status: the #urgent card and the data gap of the last 24 hours, each linked to its detail
    assert "2 things need you" in body
    assert "Live mirror: bought XLE" in body and 'href="/health?channel=urgent"' in body
    assert "Data gap (main): Data gap: quotes" in body and 'href="/health?channel=data"' in body
    # 2. three tiles, 3. today, 4. tomorrow, 5. report card, 6. one chart, 7. lesson
    assert body.count('<a class="dtile') == 3 and "Live account (Robinhood)" in body
    assert body.count('class="spark"') == 3
    assert "No trades: nothing set up. The plan watched 2 setups; none led to a trade." in body
    assert "The next session's plan is written at 18:30 ET." in body
    assert "Beat SPY" in body and "Judge these quarterly" in body
    assert "-0.10 per unit of risk" in body
    assert body.count('class="plot"') == 1 and "Growth of 100" in body
    assert "Nothing new yet." in body
    for href in ("/trades", "/plan", "/report-card", "/returns", "/learning"):
        assert f'href="{href}"' in body


def test_the_digest_never_says_r(server):
    import re

    _, html = _get(server, "/inbox")
    text = re.sub(r"<[^>]+>", " ", _digest_body(html))
    assert not re.search(r"\d\s?R\b", text), re.search(r".{40}\d\s?R\b.{20}", text)
    assert dg.plain("mean +0.84R over 3, -1.00 R once") == "mean +0.84 per unit of risk over 3, -1.00 per unit of risk once"


def test_the_digest_tiles_are_the_home_rows():
    feed = {"home": [{"key": "ai", "today": 0.01, "since": -0.03, "today_spy": 0.002, "since_spy": -0.06,
                      "start": "2026-10-13"},
                     {"key": "live", "today": 0.0, "since": -0.07, "start": "2026-11-05"}],
            "series": {"live_close": {"2026-12-08": 970.0, "2026-12-09": 976.6}}}
    live, ai, spy = dg.tiles(feed)
    assert (live["value"], live["today"], live["since"], live["start"]) == (976.6, 0.0, -0.07, "2026-11-05")
    assert (ai["today"], ai["since"]) == (0.01, -0.03)
    assert (spy["today"], spy["since"], spy["start"]) == (0.002, -0.06, "2026-10-13")


def _now() -> datetime:
    return datetime(2026, 12, 9, 20, 0, tzinfo=timezone.utc)


def test_the_status_is_green_when_nothing_needs_the_human():
    feed = {"written_at": _now().isoformat(), "errors": [],
            "kill": [{"label": "AI trader: kill switch", "distance": 0.07, "span": 0.12, "tripped": False, "halted": False},
                     {"label": "LADDER: no kill switch (the benchmark); urgent alert", "distance": 0.01, "span": 0.25}],
            "alerts": [{"at": (_now() - timedelta(hours=30)).isoformat(), "channel": "#urgent", "title": "old",
                        "delivered": True}],
            "units": {"system": [{"Id": "gone.service", "LoadState": "not-found", "Result": "", "ActiveState": "inactive"}]}}
    st = dg.status(feed, _now())
    assert st.red == [] and st.notes == []


def test_only_kill_switches_production_urgent_cards_failed_units_and_production_gaps_turn_it_red():
    now = _now()
    hour = lambda h: (now - timedelta(hours=h)).isoformat()  # noqa: E731
    feed = {"written_at": hour(3), "market_open": False, "errors": ["board: KeyError: x"],
            "kill": [{"label": "AI trader: kill switch", "distance": 0.02, "span": 0.12, "tripped": False, "halted": False},
                     {"label": "Live mirror: kill switch on starting equity", "distance": 0.05, "span": 0.12,
                      "tripped": True, "halted": True},
                     {"label": "Live mirror: the gate's kill switch", "distance": 0.05, "span": 0.12, "tripped": True,
                      "halted": True},
                     {"label": "Live mirror: daily loss limit", "distance": -0.001, "span": 0.04, "tripped": False,
                      "halted": True}],
            "alerts": [{"at": hour(1), "source": "live-mirror", "channel": "#urgent", "title": f"card {i}",
                        "delivered": i != 0} for i in range(5)]
                      + [{"at": hour(2), "channel": "#reports", "type": "DATA:sec", "source": "main",
                          "title": "SEC refused", "delivered": True}] * 2
                      # wide quotes the quote rule handles: a grey note with the count, never red
                      + [{"at": hour(2), "channel": "#reports", "type": f"DATA:Quote quality: {s} quoted 1 x 2 (",
                          "source": "main", "title": "Main book: data missing (Quote quality), worth a look",
                          "delivered": True} for s in ("ESAB", "MSB", "ESAB")]
                      # hand runs and scheduled one-off checks: the scratch ledger, never red
                      + [{"at": hour(1), "channel": "#reports", "type": "DATA:x", "source": "scratch",
                          "title": "Earnings shadow: data missing", "delivered": True},
                         {"at": hour(1), "channel": "#urgent", "type": "check", "source": "scratch",
                          "title": "check failed", "delivered": True}],
            "units": {"user": [{"Id": "agentic-lab-ai-prep.service", "LoadState": "loaded", "Result": "exit-code",
                                "ActiveState": "failed"}]}}
    st = dg.status(feed, now)
    red, notes = [i.text for i in st.red], [i.text for i in st.notes]
    assert "The AI trader is close to its kill switch: 2.0% above the level where it stops opening trades." in red
    assert sum("The live account's kill switch has tripped" in t for t in red) == 1      # one per switch kind
    assert sum("halted by hand" in t for t in red) == 1
    assert "The live account hit its daily loss limit: no new trades today." in red
    assert sum(t.startswith("#urgent at") for t in red) == dg.URGENT_SHOWN
    assert "2 more #urgent cards in the last 24 hours." in red
    assert "Data gap (main): SEC refused (2 cards)" in red
    assert not any("check failed" in t or "Earnings shadow" in t or "scratch" in t for t in red)
    assert "agentic-lab-ai-prep.service failed (exit-code)" in red       # ruling 2026-12-09, night
    assert not any("Quote quality" in t or "quote" in t.lower() for t in red)
    assert len(red) == 4 + dg.URGENT_SHOWN + 2 + 1
    assert sum(i.count for i in st.red) == len(st.red) + 1           # the "2 more" line counts its two cards
    assert notes == ["wide quotes on 2 holdings, handled by the rules", "1 test-run data gap",
                     "1 test-run #urgent card", "1 alert card failed to deliver",
                     "the dashboard's data is 180 minutes old", "part of the dashboard's data failed to load (board)"]
    # test runs alone leave it green, with the grey note
    quiet = {"written_at": hour(0), "alerts": feed["alerts"][-2:]}
    st = dg.status(quiet, now)
    assert st.red == [] and [i.text for i in st.notes] == ["1 test-run data gap", "1 test-run #urgent card"]


def test_wide_quotes_alone_leave_it_green_with_the_daily_summary_count():
    """The main book's one card a day (ruling 2026-12-09, night), keyed by the
    session observer as DATA:<first 60 characters>: the note reads its count."""
    from execution.quotes import WideQuotes

    now = _now()
    tally = WideQuotes()
    for i, symbol in enumerate(["MSB", "ESAB", "CVX", "BRK.B"] + [f"S{k}" for k in range(35)]):
        tally.record("2026-12-09", symbol, "mechanical", Decimal("0.05"),
                     datetime(2026, 12, 9, 14, 35, tzinfo=timezone.utc))
    detail = f"Quote quality: {tally.summary('2026-12-09')}"
    summary = {"at": (now - timedelta(hours=1)).isoformat(), "channel": "#reports", "type": f"DATA:{detail[:60]}",
               "source": "main", "title": "Main book: data missing (Quote quality), worth a look", "delivered": True}
    older = {**summary, "type": "DATA:Quote quality: ESAB quoted 73.51 x 84 (13.3% wide), wider th",
             "at": (now - timedelta(hours=20)).isoformat()}
    st = dg.status({"written_at": now.isoformat(), "alerts": [summary, older]}, now)
    assert st.red == []
    assert [(i.text, i.count) for i in st.notes] == [("wide quotes on 39 holdings, handled by the rules", 39)]


def test_a_missing_quote_nothing_waits_on_is_grey_and_any_other_is_red():
    """Ruling 2026-12-09, late night: the session's own test labels the card."""
    now = _now()
    at = (now - timedelta(hours=2)).isoformat()

    def card(source: str, symbol: str) -> dict:
        detail = f"{source}: no usable quote for {symbol} for 15 minutes in market hours; ..."
        return {"at": at, "channel": "#reports", "type": f"DATA:{detail[:60]}", "source": "main",
                "title": f"Main book: data missing ({source}), worth a look", "delivered": True}

    quiet = {"written_at": now.isoformat(), "alerts": [card("Alpaca quotes, nothing due", "MSB")]}
    st = dg.status(quiet, now)
    assert st.red == [] and [i.text for i in st.notes] == ["no quote for MSB, nothing due on it"]
    two = {"written_at": now.isoformat(),
           "alerts": [card("Alpaca quotes, nothing due", "MSB"), card("Alpaca quotes, nothing due", "ESE")]}
    assert [i.text for i in dg.status(two, now).notes] == ["no quote for ESE, MSB, nothing due on them"]
    loud = {"written_at": now.isoformat(), "alerts": [card("Alpaca quotes", "NUE"), *quiet["alerts"]]}
    st = dg.status(loud, now)
    assert [i.text for i in st.red] == ["Data gap (main): Main book: data missing (Alpaca quotes), worth a look"]
    assert [i.text for i in st.notes] == ["no quote for MSB, nothing due on it"]


def test_each_account_joins_the_spy_line_at_its_own_start():
    d = DAYS
    series = {"spy": {x.isoformat(): 600.0 * (1 + 0.01 * i) for i, x in enumerate(d[:10])},
              "ai": {x.isoformat(): 100.0 * (1 - 0.01 * i) for i, x in enumerate(d[:10])},
              "live_index": {x.isoformat(): 1000.0 * (1 + 0.02 * i) for i, x in enumerate(d[4:10])}}
    lines, marks = dg.chart(series)
    by = {label: pts for label, _, pts in lines}
    assert by["SPY"][d[0]] == 100.0 and by["AI trader (paper)"][d[0]] == pytest.approx(100.0)
    # the live account starts ON the SPY line at its own first day, not at 100
    assert by["Live account"][d[4]] == pytest.approx(by["SPY"][d[4]]) == pytest.approx(104.0)
    # so the gap at the end is its return relative to SPY since its start
    assert by["Live account"][d[9]] / by["SPY"][d[9]] == pytest.approx((1.10 / 1.0) / (1.09 / 1.04))
    assert [(m[1], round(m[2], 6), m[3]) for m in marks] == [(d[4], 104.0, f"Live {d[4]:%b} {d[4].day}"),
                                                         (d[0], 100.0, f"AI trader {d[0]:%b} {d[0].day}")]
    html = svg.line_chart("g", lines, fmt="index", marks=marks)
    assert html.count('class="startlabel"') == 2 and f"Live {d[4]:%b} {d[4].day}" in html


def test_today_says_nothing_set_up_only_when_no_trade_was_entered(site):
    """Human instruction 2026-12-10: each trade is told once, on the timeline;
    the line above it says only that nothing set up."""
    sources, _ = site
    paper = sources.ledger("ai-trader")
    rows = views.trades(paper, sources.ledger("live-mirror"))
    assert dg.today_sentences(rows, None, DAYS[30]) == []                     # an entry: the timeline tells it
    assert [i.text for i in dg.today_sentences(rows, None, DAYS[31])] == ["No new trades: nothing set up."]
    assert [i.text for i in dg.today_sentences(rows, None, DAYS[10])] == ["No trades: nothing set up."]
    watched = views.PlanDay(DAYS[10], triggers=[{"symbol": "LLY"}, {"symbol": "QQQ"}])
    assert [i.text for i in dg.today_sentences(rows, watched, DAYS[10])] == [
        "No trades: nothing set up. The plan watched 2 setups; none led to a trade."]


def test_tomorrow_reads_the_evening_draft_in_words():
    draft = {"for_session": "2026-12-10", "outlook": {"trend": "trend_down", "risk": "risk_off"},
             "scenarios": [{"symbol": "QQQ", "branch": "gap_down", "setup": "orb", "direction": "down",
                            "instrument": "put", "confidence": 62, "or_minutes": 15},
                           {"symbol": "LLY", "branch": "flat", "setup": "trend_pullback", "direction": "up",
                            "instrument": "stock", "level": "sma20", "confidence": 70},
                           {"symbol": "SPY", "setup": "failed_breakout", "direction": "down", "instrument": "etf",
                            "level": "prior_high", "confidence": 50},
                           {"symbol": "XLE", "setup": "vwap_gap", "direction": "up", "instrument": "call", "confidence": 40}]}
    tm = dg.tomorrow({"2026-12-09": {"for_session": "2026-12-09"}, "2026-12-10": draft}, date(2026, 12, 9))
    assert tm["regime"] == "For Thursday, the plan expects a falling market, with investors cautious."
    assert tm["count"] == 4 and tm["scenarios"] == [
        "If LLY opens flat: buy shares if it dips to its 20-day average and turns back up.",
        "If QQQ opens lower: buy a put (a bet it falls) if it breaks below its first-15-minutes low.",
        "SPY: buy the fund if it breaks above yesterday's high and quickly turns back.",
    ]
    assert dg.tomorrow({"2026-12-09": {"for_session": "2026-12-09"}}, date(2026, 12, 9)) is None


def test_the_report_card_reads_in_plain_words():
    feed = {"goals": [{"account": "AI trader (paper)", "label": "month to date", "start": "2026-12-01", "goals": [
        {"name": "return vs SPY", "met": False, "value": "-0.22 pts (-1.24% vs SPY -1.03%)"},
        {"name": "mean R", "met": False, "value": "-0.04R over 8 closed (goal above +0.2R)"},
        {"name": "chasing", "met": True, "value": "0% (0 of 5 entries over 1x ATR; goal under 10%)"},
        {"name": "rule breaches", "met": True, "value": "0 (5 entries checked)"},
        {"name": "max drawdown", "met": True, "value": "3.27% (goal under 8%)"}]},
        {"account": "Live mirror", "label": "month to date", "goals": [
            {"name": "return vs SPY", "met": True}, {"name": "mean R", "met": False}, {"name": "chasing", "met": None}]},
        {"account": "AI trader (paper)", "label": "November 2026", "goals": []}]}
    rc = dg.report_card(feed)
    assert [(g["name"], g["value"]) for g in rc["goals"]] == [
        ("Beat SPY", "-0.22 points"), ("Average result above +0.2 per unit of risk", "-0.04 per unit of risk over 8 trades"),
        ("Chased under 10% of entries", "0%"), ("No rule broken", "0"), ("Worst drop under 8%", "3.27%")]
    assert rc["live"] == "Live account: 1 of 2 goals met this month."


def test_this_weeks_lesson_is_new_or_nothing():
    today = date(2026, 12, 9)
    cell = {"kind": "decline", "key": [["instrument", "stock"], ["source", "form_8k"]], "n": 84, "mean": -4.5}
    assert dg.lesson({"new_this_week": [cell]}, today) == (
        "Ideas the research passed on in stocks and from form 8k went on to trail SPY by 4.5 points on average "
        "(84 cases): passing on them was right.")
    assert dg.lesson({"playbook": [{"lesson": "Skip calls bought after a gap up (+0.3R)", "promoted": "2026-12-08"}],
                      "new_this_week": [cell]}, today) == "New lesson: Skip calls bought after a gap up (+0.3 per unit of risk)"
    assert dg.lesson({"playbook": [{"lesson": "old", "promoted": "2026-11-01"}],
                      "hypotheses": [{"proposed_at": "2026-11-20", "rule": "old rule"}]}, today) is None


def test_new_patterns_are_those_not_flagged_a_week_ago():
    from learning.journal import Entry

    def entries(resolved: str) -> list:
        return [Entry(decision_id=f"d{i}", account="main", strategy="judged", kind="decline", resolved_at=resolved,
                      thesis="", expected="", actual="", excess=-5.0 + 0.1 * (i % 5), process="right_reason",
                      tags={"instrument": "stock"}) for i in range(25)]

    today = date(2026, 12, 9)
    fresh = feed_mod.new_patterns(entries("2026-12-07"), today)
    assert {"kind": "decline", "key": [["instrument", "stock"]], "n": 25, "mean": pytest.approx(-4.8)} in fresh
    assert feed_mod.new_patterns(entries("2026-11-25"), today) == []


def test_the_timeline_tells_the_session_in_order_with_green_and_red_only_for_results(site):
    sources, _ = site
    paper, live = sources.ledger("ai-trader"), sources.ledger("live-mirror")
    rows = views.trades(paper, live)
    days = {p.day: p for p in views.plan_days(paper, sources.drafts(), {})}
    # the plan day: the evening draft, the morning update with its call, a setup that expired
    events = dg.timeline(rows, days[DAYS[-1]], live, DAYS[-1])
    assert [(ev.when, ev.text, ev.tone) for ev in events] == [
        (f"{DAYS[-2]:%a} 18:00", "The evening plan drafted 1 scenario.", "flat"),
        ("09:00", "Morning update: expects a falling market, investors cautious; 2 setups armed.", "flat"),
        ("13:00", "The LLY pullback expired without firing.", "flat")]
    # the entry day: bought, and the live account's skip at its own time
    opened = dg.timeline(rows, None, live, DAYS[30])
    assert [(ev.when, ev.text) for ev in opened] == [
        ("10:00", "Bought the XLE fund, on a break out of its opening range. Why: energy breakout."),
        ("10:00", "The live account did not copy XLE: the copy would have been more than 5 minutes late.")]
    # the exit day: green for a win, per unit of risk, never "R"
    closed = dg.timeline(rows, None, live, DAYS[31])
    assert [(ev.text, ev.tone) for ev in closed] == [
        (f"The XLE fund (bought {DAYS[30]:%a %b} {DAYS[30].day}) closed at its profit target: "
         "+0.50 per unit of risk.", "up")]


def test_the_timeline_keeps_the_newest_count_and_says_how_many_more(site):
    sources, _ = site
    day = DAYS[-1]
    plan_day = views.PlanDay(day, triggers=[{"symbol": f"S{i}", "setup": "orb", "outcome": "expired",
                                             "done": f"{10 + i // 6}:{(i * 7) % 60:02d}", "plan": "x"}
                                            for i in range(20)])
    events = dg.timeline([], plan_day, [], day)
    assert len(events) == dg.TIMELINE_SHOWN
    assert events[-1].text == f"And {20 - dg.TIMELINE_SHOWN + 1} more on the Plan and Trades tabs."


def test_a_flat_figure_reads_unsigned():
    assert pages._signed(-0.00001) == "0.00%" == pages._signed(0.0)
    assert pages._signed(-0.0706) == '<span class="down">-7.06%</span>'
    assert pages.rr(-0.001) == "0.00R" == pages.rr(0.0) and "down" in pages.rr(-0.6)


def test_sparklines_and_rings_carry_their_sign_and_their_share():
    up = svg.sparkline({DAYS[0]: 1.0, DAYS[1]: 1.2, DAYS[2]: 1.1}, "up", label="AI trader since Oct 20")
    assert 'class="sparkdot up"' in up and 'aria-label="AI trader since Oct 20"' in up
    assert svg.sparkline({DAYS[0]: 1.0}, "up", label="x") == ""            # one point is no line
    assert dg.tone(0.01) == "up" and dg.tone(-0.01) == "down" and dg.tone(0.00001) == "flat" and dg.tone(None) == "flat"
    ring = svg.ring(0.6, "3/5", "good", label="3 of 5 goals met")
    import re

    dash = re.search(r'stroke-dasharray="([\d.]+) ([\d.]+)"', ring)
    assert float(dash.group(1)) / float(dash.group(2)) == pytest.approx(0.6, abs=1e-3)
    assert 'class="ringarc good"' in ring and ">3/5<" in ring
    assert "ringarc" not in svg.ring(0.0, "0%", "progress", label="x")
    # blue only for links and progress (ruling 2026-12-10, item 15): the goals ring is green
    assert "--link" in pages.CSS and ".ringarc.progress{stroke:var(--link)}" in pages.CSS
    assert ".ringarc.good{stroke:var(--good)}" in pages.CSS


def test_the_digest_rings_show_goals_met_and_the_nearest_decisions(server):
    _, html = _get(server, "/inbox")
    body = _digest_body(html)
    assert 'aria-label="1 of 2 goals met"' in body and ">1/2<" in body
    # the fund book is due ahead; the wider-stops card has no due date
    assert "Fund ideas against single names: 35% of the way" in body and ">35%<" in body
    assert body.count('<svg class="ring"') == 2


def test_the_phone_has_a_bottom_nav_with_the_red_count_and_more_holds_the_rest(server):
    _, html = _get(server, "/inbox")
    nav = html.split('<nav class="bottom"', 1)[1].split("</nav>", 1)[0]
    assert [label for _, label, _ in pages.PHONE_NAV] == ["Today", "Trades", "Progress", "Inbox", "More"]
    for href, label, _ in pages.PHONE_NAV:
        assert f'href="{href}"' in nav and label in nav
    assert '<span class="n" aria-label="2 need you">2</span>' in nav
    _, more = _get(server, "/more")
    for href, label in pages.MORE:
        assert f'href="{href}"><b>{label}</b>' in more
    assert {label for _, label in pages.MORE} == {"Guide", "Experiments", "Home", "Plan", "Returns", "Momentum",
                                                  "Learning", "Health", "Controls", "Actions",
                                                  "Investigations"}
    # every page with a route is reachable from the phone: the bottom nav or More
    # (a case file opens from Trades; /whoami and /action are not pages to browse to)
    reachable = {href for href, _, _ in pages.PHONE_NAV} | {href for href, _ in pages.MORE}
    assert set(pages.PAGES) - reachable == {"/case"}
    # the desktop keeps every tab
    tabs = html.split('<nav class="tabs">', 1)[1].split("</nav>", 1)[0]
    assert all(f'href="{href}"' in tabs for href, _ in pages.NAV)


def test_the_live_update_probe_is_a_read_only_get(server, site):
    sources, feed = site
    status, body = _get(server, "/api/digest")
    data = json.loads(body)
    assert status == 200 and data == {"written_at": feed["written_at"], "market_open": False, "needs_you": 2}
    assert _get(server, "/api/digest", "HEAD") == (200, "")
    for method in ("POST", "PUT", "DELETE"):
        assert _get(server, "/api/digest", method)[0] == 405
    assert _get(server, "/api/other")[0] == 404
    # the page names the written stamp the script compares, and polls only in market hours
    _, html = _get(server, "/")
    assert f'data-written="{feed["written_at"]}"' in html and 'data-poll="1"' in html   # 14:00 ET on a weekday
    after = pages.layout("/", "x", "", feed, datetime(DAYS[-1].year, DAYS[-1].month, DAYS[-1].day, 23, 0,
                                                       tzinfo=timezone.utc))
    assert 'data-poll="0"' in after and "http-equiv" not in after
    assert "connect-src 'self'" in web.HEADERS["Content-Security-Policy"]


def test_the_script_sends_nothing_but_gets_to_this_site():
    import re

    calls = re.findall(r"fetch\(([^,)]+)", pages.SCRIPT)
    assert calls == ["location.href", "'/api/digest'"]
    assert "method" not in pages.SCRIPT and "innerHTML" not in pages.SCRIPT and "eval(" not in pages.SCRIPT
    assert "standalone" in pages.SCRIPT                  # pull-to-refresh only where the browser has none


def test_the_digest_chart_is_indexed_to_100():
    s = {DAYS[0]: 50.0, DAYS[1]: 55.0, DAYS[2]: 45.0}
    assert svg.index(s) == {DAYS[0]: 100.0, DAYS[1]: pytest.approx(110.0), DAYS[2]: pytest.approx(90.0)}
    html = svg.line_chart("g", [("a", 1, svg.index(s))], fmt="index")
    assert "&quot;fmt&quot;: &quot;index&quot;" in html and "%" not in html.split("<svg", 1)[1].split("</svg>")[0]


# -- make it understandable (human request 2026-12-09, later) --------------------------------

from dashboard import experiments as ex_mod
from dashboard import explain
from dashboard import letter as letter_mod


@pytest.mark.parametrize("path", list(pages.PAGES))
def test_every_section_on_every_page_has_its_question_mark(server, path):
    import re

    _, html = _get(server, path)
    sections = re.findall(r"<section\b[^>]*>(.*?)</section>", html, re.S)
    assert sections, path
    for body in sections:
        assert '<details class="q"><summary aria-label="What is this?"' in body, (path, body[:120])


def test_every_help_text_is_two_or_three_plain_sentences_saying_what_good_looks_like():
    import re

    for key, text in explain.HELP.items():
        sentences = [s for s in re.split(r"(?<=[.!?])\s+(?=[A-Z'])", text.strip()) if s]
        assert 2 <= len(sentences) <= 3, (key, len(sentences))
        assert "good looks like" in text.lower(), key
    # the Digest's own help never says "R" (the Digest speaks in units of risk)
    for key in (k for k in explain.HELP if k.startswith("digest_")):
        assert not re.search(r"\bR\b", explain.HELP[key]), key


def test_a_section_without_help_is_an_error_not_a_bare_section():
    with pytest.raises(KeyError):
        pages.card("x", "y", "no such key")


def test_the_guide_covers_the_experiments_the_tabs_and_every_term(server):
    _, html = _get(server, "/guide")
    for title in ("can AI planning beat the market", "can rules beat SPMO", "does it work with real money"):
        assert title in html
    for _, name in pages.NAV:
        assert f">{name}</a></dt>" in html
    terms = [t for t, _, _ in explain.GLOSSARY]
    for want in ("R (result per unit of risk)", "vs SPY", "Drawdown", "Kill switch", "Regime", "Trigger", "Setup",
                 "Contrarian", "Chasing", "Shadow", "Proxy / stand-in", "Calibration", "Process", "Selection",
                 "Timing", "Modified Dietz"):
        assert want in terms
    assert html.count("Good looks like:") == len(explain.GLOSSARY)


def test_the_experiments_page_shows_each_card_with_its_bar_and_the_closed_verdicts(server):
    _, html = _get(server, "/experiments")
    assert "Fund ideas against single names" in html and "session 7 of 20, about Dec 30" in html
    assert 'aria-valuenow="35"' in html and 'class="full"' in html and "Waiting for your ruling." in html
    assert "Closed, with their verdicts" in html and "Ended flat." in html


def test_the_digest_shows_the_week_so_far_and_leads_with_the_finished_letter(server, site):
    _, html = _get(server, "/inbox")
    body = _digest_body(html)
    assert "This week so far" in body and "It closed no trades." in body
    assert body.index("This week so far") > body.index("Nothing new yet.")
    sources, feed = site
    feed = dict(feed, letter=dict(feed["letter"], final=True, sent=True))
    sources.feed_path.write_text(json.dumps(feed, default=str), encoding="utf-8")
    _, html = _get(server, "/inbox")
    body = _digest_body(html)
    assert "Friday letter" in body and "sent to #reports" in body
    assert body.index("Friday letter") < body.index("Since each start, against SPY")


# -- the experiments' progress ----------------------------------------------------------------

def _paper_with_trigger_trades() -> list[dict]:
    d = DAYS[-3]
    rows = []
    for i, (setup, sell) in enumerate((("orb", "110"), ("orb", "95"), ("vwap_gap", "105"))):
        pid = f"t{i}"
        rows += [
            {"at": _stamp(d, 15), "event": "position_opened", "pid": pid, "symbol": "XLE", "instrument": "etf",
             "setup": setup, "entry_mode": "trigger", "stop": "95.00", "target": "110.00"},
            {"at": _stamp(d, 15), "event": "settled", "pid": pid, "side": "buy", "filled_qty": "10",
             "avg_price": "100", "symbol": "XLE", "instrument": "etf", "reason": "entry"},
            {"at": _stamp(d, 18), "event": "settled", "pid": pid, "side": "sell", "filled_qty": "10",
             "avg_price": sell, "symbol": "XLE", "instrument": "etf", "reason": "target"},
            {"at": _stamp(d, 18), "event": "position_closed", "pid": pid, "symbol": "XLE", "reason": "target"}]
    return rows


def _compute(config, **kw):
    series = {"spy": SPY, "ai": {d: 100000.0 * (1 + 0.001 * i) for i, d in enumerate(DAYS)}}
    args = dict(series=series, momentum={}, learning={}, paper=[], live=_live_ledger(), unlock=None, today=DAYS[-1])
    args.update(kw)
    return ex_mod.compute(config, **args)["active"]


def test_the_config_loads_and_every_active_experiment_computes_with_a_bar():
    config = ex_mod.load(ROOT / "config" / "experiments.yaml")
    cards = _compute(config, unlock={"n": 4, "need": 25, "net": -0.3, "net_floor": 0.4, "met": False,
                                     "as_of": "2026-12-04T21:00:00+00:00"})
    assert len(cards) == len(config["active"]) >= 8
    for c in cards:
        assert c["title"] and c["measures"] and c["rule"], c["id"]
        assert c["fraction"] is not None and 0 <= c["fraction"] <= 1, c["id"]
        assert "could not be computed" not in c["status"], (c["id"], c["status"])
    by = {c["id"]: c for c in cards}
    assert by["contract_awards"]["count"] == "4 of 25 events" and "-0.30 points" in by["contract_awards"]["status"]
    assert by["live_mirror"]["started"] == DAYS[2].isoformat()        # the ledger's mirroring_started
    # wider stops closed by human ruling 2026-12-10: no change, the model keeps its own stops
    assert "wider_stops" not in by
    closed = {c["title"]: c["verdict"] for c in ex_mod.load(ROOT / "config" / "experiments.yaml")["closed"]}
    assert {"Research brief A/B (AI trader)", "Quiver strategies"} <= set(closed)
    assert "No fixed stop width beat the model's own stops" in closed["Wider stops, and options against stock (AI trader)"]
    # a decision waiting on a ruling still renders as a full bar
    (ruling,) = _compute({"active": [{"id": "x", "title": "t", "started": "2026-12-02", "measures": "m", "rule": "r",
                                      "progress": {"kind": "ruling"}}]})
    assert ruling["fraction"] == 1.0 and ruling["status"] == "Waiting for your ruling."


def test_sessions_are_spy_closes_from_the_start_and_the_due_date_skips_holidays():
    config = {"active": [{"id": "x", "title": "t", "started": DAYS[30].isoformat(), "measures": "m", "rule": "r",
                          "progress": {"kind": "sessions", "start": DAYS[30].isoformat(), "target": 20}}]}
    (c,) = _compute(config)
    assert c["count"].startswith("session 10 of 20") and c["fraction"] == 0.5
    assert ex_mod.add_sessions(date(2026, 12, 23), 2) == date(2026, 12, 28)     # Dec 25 is no session


def test_the_unlock_card_waits_for_the_weekly_and_the_planner_counts_its_setups():
    config = ex_mod.load(ROOT / "config" / "experiments.yaml")
    config["active"] = [a for a in config["active"] if a["id"] in ("contract_awards", "planner")]
    for item in config["active"]:
        if item["id"] == "planner":
            item["started"] = DAYS[20].isoformat()
            item["progress"]["start"] = DAYS[20].isoformat()
    by = {c["id"]: c for c in _compute(config, paper=_paper_with_trigger_trades())}
    assert by["contract_awards"]["fraction"] is None
    assert by["contract_awards"]["status"] == "The first count arrives with Friday's weekly report."
    status = by["planner"]["status"]
    assert "3 trades from its plans have closed" in status and "the busiest setup, orb, has 2 of the 20" in status


def test_the_momentum_cards_read_the_since_start_line():
    config = ex_mod.load(ROOT / "config" / "experiments.yaml")
    config["active"] = [a for a in config["active"] if a["id"].startswith("momentum")]
    since = {"v1.1 live": -0.0087, "SPMO": -0.1214, "SPY": -0.058, "v1.1 modelled (plan at closes)": -0.012,
             "x_thread": 0.03, "plain_12_1": -0.11}
    by = {c["id"]: c for c in _compute(config, momentum={"daily": {"since": since}})}
    assert "v1.1 is -0.9% against SPMO's -12.1%: ahead of it" in by["momentum_vs_spmo"]["status"]
    assert "The leading variant, x thread, is +3.0%" in by["momentum_shadows"]["status"]


def test_the_unlock_status_is_the_report_lines_own_count():
    from forward.report import sizing_unlock_status

    status = sizing_unlock_status([], {})
    assert status["n"] == 0 and status["net"] is None and status["need"] == 25 and status["met"] is False


def test_the_weekly_writes_the_unlock_status_file(tmp_path):
    from orchestrator import __main__ as session

    session._write_unlock_status(tmp_path, [], {}, datetime(2026, 12, 11, 21, 0, tzinfo=timezone.utc))
    data = json.loads((tmp_path / "sizing_unlock.json").read_text())
    assert data["n"] == 0 and data["as_of"].startswith("2026-12-11")


# -- the Friday letter ------------------------------------------------------------------------

FRI_EVENING = datetime(2026, 12, 11, 22, 30, tzinfo=timezone.utc)       # 17:30 New York


def _letter(**kw):
    rows = views.trades(_paper_with_trigger_trades(), _live_ledger())
    args = dict(series={"spy": SPY, "ai": {d: 100000.0 * (1 + 0.002 * i) for i, d in enumerate(DAYS)}}, rows=rows,
                learning={}, rulings=["Ruling 2026-12-09 (night): wide quotes are one card a day; and more",
                                      "Dashboard: the Digest tab"],
                experiments=[{"title": "Fund ideas against single names", "count": "session 8 of 20, about Dec 30",
                              "due": "2026-12-30"}], now=FRI_EVENING)
    args.update(kw)
    return letter_mod.build(**args)


def test_the_letter_is_at_most_five_plain_sentences_from_the_weeks_facts():
    import re

    lt = _letter()
    assert lt["final"] is True and lt["week"] == "2026-12-07" and len(lt["sentences"]) <= letter_mod.MAX_SENTENCES
    text = " ".join(lt["sentences"])
    assert text.startswith("This week the AI trader (paper) +") and "against SPY's" in text
    assert "It closed 3 trades (2 won), averaging" in text
    assert "What changed: 1 ruling: wide quotes are one card a day." in text
    assert letter_mod.ruling_topics(["Ruling 2026-12-08: first (with a note); x", "Rulings 2026-12-09 (night): second one (cut"]) == ["second one", "first"]
    assert "Next decision: Fund ideas against single names (session 8 of 20, about Dec 30)." in text
    assert "Nothing new passed the learning loop's evidence bar." in text
    assert not re.search(r"\d\s?R\b", text) and "$" not in text
    assert letter_mod.final(datetime(2026, 12, 11, 21, 30, tzinfo=timezone.utc)) is False      # 16:30 Friday


def test_the_letter_is_sent_once_after_fridays_close_and_never_by_a_hand_run(tmp_path, monkeypatch, site):
    from execution import alerts

    sources, feed = site
    sent: list = []

    class FakeAlerter:
        def __init__(self, **kw):
            pass

        def card(self, key, card):
            sent.append((key, card))
            return True

        def close(self):
            pass

    monkeypatch.setattr(alerts, "Alerter", FakeAlerter)
    monkeypatch.setattr(feed_mod, "scoreboard_events", lambda account: _paper_with_trigger_trades()
                        if account == "ai-trader" else _live_ledger())
    monkeypatch.setattr(feed_mod, "ruling_subjects", lambda since: [])
    directory = tmp_path / "feed"
    for when in (FRI_EVENING, FRI_EVENING + timedelta(hours=1)):
        f = dict(feed, errors=[])
        feed_mod.letter_section(f, directory, when, send=True)
    assert len(sent) == 1 and sent[0][1].channel == "DAILY" and sent[0][1].account == "Friday letter"
    assert f["letter"]["sent"] is True and (directory / "letter-sent-2026-12-07").exists()
    # before the close: computed for the Digest, not sent; a failed section holds it back
    sent.clear()
    f = dict(feed, errors=[])
    feed_mod.letter_section(f, tmp_path / "other", FRI_EVENING - timedelta(hours=1), send=True)
    f2 = dict(feed, errors=["board: KeyError: x"])
    feed_mod.letter_section(f2, tmp_path / "third", FRI_EVENING, send=True)
    feed_mod.letter_section(dict(feed, errors=[]), tmp_path / "fourth", FRI_EVENING, send=False)
    assert sent == [] and f["letter"]["final"] is False and f2["letter"]["sent"] is False


def test_the_letter_and_the_experiments_import_no_prompt_engine_or_sizing_code():
    allowed_roots = {"__future__", "datetime", "re", "zoneinfo", "typing", "pathlib", "yaml", "dashboard", "lab"}
    for name in ("letter.py", "experiments.py", "explain.py"):
        tree = ast.parse((SRC / "dashboard" / name).read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.ImportFrom):
                mods = [node.module or ""] + [f"{node.module}.{a.name}" for a in node.names]
            elif isinstance(node, ast.Import):
                mods = [a.name for a in node.names]
            else:
                continue
            for m in mods:
                assert m.split(".")[0] in allowed_roots, (name, m)
                if m.startswith("lab."):
                    assert m in ("lab.goals", "lab.twins"), (name, m)


# -- trade library: story cards and the case file (human rulings 2026-12-10) -----------------

def _with_library(sources, review=None):
    """Write the fixture's case files the way the AI trader's unit does."""
    from lab import library

    paper, live = sources.ledger("ai-trader"), sources.ledger("live-mirror")
    journal = [review] if review else []
    grades = [{"idea_id": f"{DAYS[30]}-10:45-PANW", "day": DAYS[30].isoformat(), "scan": "10:45", "symbol": "PANW",
               "status": "refused", "reason": "concentration", "thesis": "cyber spend; a second bet", "direction": "long",
               "instrument": "stock", "excess": -2.5, "return_pct": -1.5, "spy_pct": 1.0, "sessions": 5,
               "resolved": DAYS[35].isoformat()}]
    library.sync(sources.root / "data-lab" / "ai-trader", library.build(paper, live, journal, grades))


REVIEW = {"account": "ai-trader", "decision_id": "p1", "kind": "trade", "process": "right_reason",
          "lesson": "Take opening-range breaks in energy when the sector leads the open.", "expected": "a break",
          "actual": "it ran", "post_mortem": "The break held.", "written_at": DAYS[32].isoformat()}


def test_trades_are_story_cards_with_the_lesson_the_live_copy_and_the_case_link(server, site):
    sources, _ = site
    _with_library(sources, REVIEW)
    status, html = _get(server, "/trades")
    assert status == 200 and "<ol class='story'>" in html
    assert "Why:</b> energy breakout." in html and "Closed at its profit target" in html
    assert "Take opening-range breaks in energy" in html and "right for the right reason" in html
    assert "Live: not copied" in html and "href='/case?id=p1'" in html
    assert "class='tdot up'" in html                       # green for a closed win, nothing else coloured


def test_before_the_library_is_written_the_cards_show_what_the_ledger_holds(server):
    status, html = _get(server, "/trades")
    assert status == 200 and "energy breakout" in html and "Lesson:" not in html
    _, ideas = _get(server, "/trades?show=ideas")
    assert "from its next session start" in ideas


def test_the_case_page_shows_every_part_and_reads_only_a_folder_name(server, site):
    sources, _ = site
    _with_library(sources, REVIEW)
    status, html = _get(server, "/case?id=p1")
    assert status == 200
    for heading in ("XLE: AI trader trade", "Before the trade", "Fills", "Exit", "Live copy", "Post-mortem",
                    "The record as written"):
        assert heading in html, heading
    assert "+0.50R" in html and "Take opening-range breaks" in html
    assert FAKE_WEBHOOK not in html and "/api/webhooks/" not in html      # scrubbed like every page
    # a path is never read: the parameter is refused, the page says there is no such case
    for bad in ("../ledger.jsonl", "..", ".hidden", "p1/../p1", "%2e%2e"):
        status, page = _get(server, "/case?id=" + bad)
        assert status == 200 and "No such case file" in page, bad
    assert sources.library_case("../ai-trader") == [] and sources.library_case("") == []


def test_ideas_not_taken_and_the_main_book_have_their_own_views(server, site):
    sources, feed = site
    _with_library(sources)
    _, ideas = _get(server, "/trades?show=ideas")
    assert "PANW" in ideas and "not taken: concentration" in ideas and "-2.50 points against SPY" in ideas
    assert f"href='/case?id=idea-{DAYS[30]}-1045-PANW'" in ideas
    _, case_page = _get(server, f"/case?id=idea-{DAYS[30]}-1045-PANW")
    assert "PANW: Idea not taken" in case_page and "Graded at its horizon" in case_page
    planted = dict(feed, learning=dict(feed.get("learning") or {}, main_cases=[
        {"decision_id": "d1", "symbol": "CELH", "source": "form4_insiders", "direction": "long", "confidence": 60,
         "opened": "2026-09-16", "resolved_at": "2026-11-20", "thesis": "insider cluster; recovery", "excess": 124.2,
         "actual": "CELH rallied", "process": "right_reason", "lesson": "Buy insider clusters into deep discounts."}]))
    sources.feed_path.write_text(json.dumps(planted, default=str), encoding="utf-8")
    _, main = _get(server, "/trades?show=main")
    assert "CELH" in main and "+124.20 points" in main and "Buy insider clusters" in main


def test_the_feed_joins_main_book_post_mortems_to_their_decision_records(tmp_path):
    from learning.journal import Entry

    audit = tmp_path / "audit.jsonl"
    audit.write_text("\n".join(json.dumps(r) for r in [
        {"kind": "decision", "decision_id": "d1", "recorded_at": "2026-09-16T13:40:27Z",
         "signal": {"source_id": "form4_insiders"}, "research": {"tickers": ["CELH"], "direction": "long",
                                                                 "confidence": 60},
         "gate": {"order": {"symbol": "CELH"}}},
        {"kind": "fill", "decision_id": "d1"}]) + "\n", encoding="utf-8")
    entry = Entry(decision_id="d1", account="main", strategy="judged", kind="trade", resolved_at="2026-11-20",
                  thesis="insider cluster", expected="", actual="", excess=124.2, process="right_reason",
                  lesson="Buy insider clusters into deep discounts.")
    decline = Entry(decision_id="d2", account="main", strategy="judged", kind="decline", resolved_at="2026-11-20",
                    thesis="", expected="", actual="", excess=1.0, process="right_reason")
    [case] = feed_mod.main_cases([entry, decline], audit)
    assert case["symbol"] == "CELH" and case["source"] == "form4_insiders" and case["opened"] == "2026-09-16"
    assert case["lesson"].startswith("Buy insider") and case["excess"] == 124.2


def test_the_news_a_pass_saw_is_escaped_cited_first_and_linked_only_over_http():
    from dashboard import pages

    html = pages.news_list([
        {"title": "<script>x</script>", "url": "javascript:alert(1)", "cited": False},
        {"title": "Fed holds", "url": "https://news.example/fed", "page_age": "1 hour ago", "cited": True}])
    assert html.index("Fed holds") < html.index("&lt;script&gt;")
    assert '<a href="https://news.example/fed" rel="noopener noreferrer nofollow"' in html
    assert "javascript:" not in html.split("&lt;script&gt;")[0] and 'href="javascript' not in html
    assert "<script>" not in html and "cited" in html


def test_the_plan_page_shows_the_watch_flags_as_the_watch_writes_them(server):
    # the watch writes each flag as a [scenario id, why] pair; on 2026-12-14 the
    # Plan tab answered 500 on the first night with a flag
    status, html = _get(server, "/plan")
    assert status == 200 and "S3: SPY moved 1.2 ATR overnight" in html


def test_a_wide_table_stacks_on_a_phone_and_a_narrow_one_does_not():
    # at a true 390 px the kill-switch table's last column ran off the card
    # (2026-12-14); a table of four columns or more stacks a row a block
    wide = pages.table(["Switch", "State", "Equity", "Trips <b>at</b>"], [["<b>AI</b>", "clear", "$1", "$2"]],
                       frozenset({2, 3}))
    assert '<table class="stack">' in wide
    assert 'data-label="Equity"' in wide and 'data-label="Trips at"' in wide
    narrow = pages.table(["Symbol", "Why"], [["SPY", "x"]])
    assert "stack" not in narrow and 'data-label="Why"' in narrow
    empty = pages.table(["A", "B", "C", "D"], [])
    assert 'colspan="4"' in empty and "data-label" not in empty
    assert "table.stack thead{display:none}" in pages.CSS and "@media (max-width:700px){table.stack" in pages.CSS


def test_the_home_kill_switch_table_stacks_on_a_phone(server):
    status, html = _get(server, "/home")
    assert status == 200
    assert '<table class="stack">' in html and 'data-label="Trips at"' in html


# -- step 5a: the Unix socket and the identity probe -----------------------------------------

def _unix_get(sock: str, path: str, headers: list[tuple[str, str]] = (), method: str = "GET") -> tuple[int, str]:
    import http.client
    import socket as socket_mod

    class Conn(http.client.HTTPConnection):
        def connect(self):
            self.sock = socket_mod.socket(socket_mod.AF_UNIX, socket_mod.SOCK_STREAM)
            self.sock.settimeout(20)
            self.sock.connect(sock)

    conn = Conn("dashboard")
    conn.putrequest(method, path)
    for name, value in headers:
        conn.putheader(name, value)
    conn.endheaders()
    response = conn.getresponse()
    body = response.read().decode("utf-8")
    conn.close()
    return response.status, body


@pytest.fixture
def unix_server(site, monkeypatch):
    import tempfile

    sources, _ = site
    monkeypatch.setattr(web, "CLOCK", lambda: datetime(DAYS[-1].year, DAYS[-1].month, DAYS[-1].day, 19, 0,
                                                       tzinfo=timezone.utc))
    folder = Path(tempfile.mkdtemp(prefix="dash", dir="/tmp"))       # a socket path must stay under 108 bytes
    owner = folder / "owner"
    owner.write_text("owner@example.com\n", encoding="utf-8")
    sock = folder / "web.sock"
    srv = web.make_unix_server(sources, sock, owner_file=owner)
    import threading

    threading.Thread(target=srv.serve_forever, daemon=True).start()
    yield str(sock), owner
    srv.shutdown()
    srv.server_close()
    import shutil

    shutil.rmtree(folder, ignore_errors=True)


LOGIN = "Tailscale-User-Login"


def test_the_owner_through_the_socket_is_the_owner(unix_server):
    sock, _ = unix_server
    status, html = _unix_get(sock, "/whoami", [(LOGIN, "owner@example.com"), ("Tailscale-User-Name", "Owner")])
    assert status == 200 and "b-good" in html and "pinned owner&#x27;s, through Tailscale" in html
    assert "Login header (1)" in html and "the Unix socket" in html
    status, text = _unix_get(sock, "/whoami?format=text", [(LOGIN, "owner@example.com")])
    assert status == 200 and text.startswith("verdict: OWNER\n") and "login values (1): owner@example.com" in text


def test_a_forged_header_that_got_through_shows_itself_and_fails(unix_server):
    sock, _ = unix_server
    # what the page would see if tailscale serve passed the client's header on beside its own
    status, html = _unix_get(sock, "/whoami", [(LOGIN, "forged@example.com"), (LOGIN, "owner@example.com")])
    assert status == 200 and "b-bad" in html and "forged-header test FAILS" in html
    assert "forged@example.com | owner@example.com" in html and "Login header (2)" in html


@pytest.mark.parametrize("headers,why", [
    ([], "carries no Tailscale login"),
    ([(LOGIN, "someone@example.com")], "someone other than the pinned owner"),
    ([(LOGIN, "<script>alert(1)</script>")], "someone other than the pinned owner"),
])
def test_no_login_or_another_login_is_not_trusted(unix_server, headers, why):
    sock, _ = unix_server
    status, html = _unix_get(sock, "/whoami", headers)
    assert status == 200 and "b-bad" in html and why in html
    assert "<script>alert(1)</script>" not in html


def test_without_a_pinned_owner_nobody_is_trusted(unix_server):
    sock, owner = unix_server
    owner.unlink()
    _, text = _unix_get(sock, "/whoami?format=text", [(LOGIN, "owner@example.com")])
    assert text.startswith("verdict: NOT TRUSTED\n") and "not pinned" in text


def test_the_same_headers_over_the_localhost_port_are_never_trusted(server):
    request = urllib.request.Request(server + "/whoami?format=text", headers={LOGIN: "owner@example.com"})
    with urllib.request.urlopen(request, timeout=20) as response:
        text = response.read().decode("utf-8")
    assert text.startswith("verdict: NOT TRUSTED\n") and "localhost port" in text


def test_the_socket_serves_the_pages_read_only(unix_server):
    sock, _ = unix_server
    assert _unix_get(sock, "/home")[0] == 200
    assert _unix_get(sock, "/whoami", method="POST")[0] == 405
    assert _unix_get(sock, "/.env")[0] == 404


def test_the_socket_path_must_be_absolute(site):
    sources, _ = site
    with pytest.raises(ValueError):
        web.make_unix_server(sources, Path("web.sock"))


def _pin_owner():
    import importlib.util

    spec = importlib.util.spec_from_file_location("pin_owner", ROOT / "ops" / "dashboard" / "pin_owner.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_the_owner_is_the_servers_own_tailscale_user_and_a_tagged_server_has_none():
    pin = _pin_owner()
    status = {"Self": {"UserID": 7, "Tags": None}, "User": {"7": {"LoginName": "owner@example.com"}}}
    assert pin.owner_login(status) == "owner@example.com"
    with pytest.raises(SystemExit, match="tagged"):
        pin.owner_login({"Self": {"UserID": 7, "Tags": ["tag:server"]}, "User": status["User"]})
    with pytest.raises(SystemExit, match="no login"):
        pin.owner_login({"Self": {"UserID": 8}, "User": status["User"]})
    assert pin.OWNER == identity_mod.OWNER_FILE
