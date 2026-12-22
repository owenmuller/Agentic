"""Every program's data warnings reach the dashboard as production (human
ruling 2026-12-21). Before it, a production unit whose alerter had no status
file (every lab unit's data sink, the prep units, every main-book command but
the session) filed its cards in the SCRATCH ledger, so the dashboard showed
the AI trader's "no contract to price at arming" cards grey, as test runs."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import datasafety
from dashboard import digest, feed as feed_mod
from execution.alerts import Alerter, unit_ledger

NOW = datetime(2026, 12, 21, 13, 50, tzinfo=timezone.utc)


def _trees(monkeypatch, tmp_path: Path, rows: str = "") -> dict[str, Path]:
    trees = {name: tmp_path / name for name in ("data", "lab", "scratch", "feed")}
    for path in trees.values():
        path.mkdir()
    if rows:   # written before the marker: the guard refuses a test's write into a marked tree
        (trees["data"] / "alerts_ledger.jsonl").write_text(rows, encoding="utf-8")
    (trees["data"] / datasafety.MARKER).write_text("production\n", encoding="utf-8")
    monkeypatch.setenv("AGENTIC_PRODUCTION_DATA_DIR", str(trees["data"]))
    monkeypatch.setenv("AGENTIC_LAB_DATA_ROOT", str(trees["lab"]))
    monkeypatch.setenv("AGENTIC_SCRATCH_DATA_DIR", str(trees["scratch"]))
    monkeypatch.setenv("DASHBOARD_FEED_DIR", str(trees["feed"]))
    for name in ("DISCORD_WEBHOOK_URGENT", "DISCORD_WEBHOOK_REPORTS", "NTFY_TOPIC", "SENDGRID_API_KEY",
                 "ALERT_SMTP_USER", "ALERT_SMTP_PASSWORD"):
        monkeypatch.delenv(name, raising=False)
    return trees


def test_each_production_unit_owns_its_ledger(monkeypatch, tmp_path):
    trees = _trees(monkeypatch, tmp_path)
    for unit, account in (("agentic-lab-ai-trader", "ai-trader"), ("agentic-lab-live-mirror", "live-mirror"),
                          ("agentic-lab-ladder", "ladder"), ("agentic-lab-ai-prep", "ai-prep")):
        assert unit_ledger(unit) == trees["lab"] / account / "alerts_ledger.jsonl"
    for unit in ("agentic-paper", "agentic-momentum", "agentic-weekly", "agentic-earnings", "agentic-ai-review"):
        assert unit_ledger(unit) == trees["data"].resolve() / "alerts_ledger.jsonl"
    assert unit_ledger("") is None


def test_a_template_instance_or_a_shell_is_not_a_production_unit():
    # the executor and the investigator run as agentic-action@<id> / agentic-investigator@<x>: their cards stay scratch
    assert datasafety.current_unit("0::/system.slice/system-agentic\\x2daction.slice/agentic-action@ab12.service") is None
    assert datasafety.current_unit("0::/user.slice/user-1000.slice/session-4.scope") is None
    assert datasafety.current_unit("0::/system.slice/agentic-lab-ai-trader.service") == "agentic-lab-ai-trader"


def test_an_alerter_without_a_status_file_writes_its_units_ledger(monkeypatch, tmp_path):
    trees = _trees(monkeypatch, tmp_path)
    monkeypatch.setattr(datasafety, "current_unit", lambda *a: "agentic-lab-ai-trader")
    alerter = Alerter()
    try:
        assert alerter._ledger_path == trees["lab"] / "ai-trader" / "alerts_ledger.jsonl"
    finally:
        alerter.close()
    monkeypatch.setattr(datasafety, "current_unit", lambda *a: None)
    alerter = Alerter()
    try:
        assert alerter._ledger_path == trees["scratch"] / "alerts_ledger.jsonl"     # a hand run: a test run
    finally:
        alerter.close()


def _data_row(at: datetime, kind: str) -> str:
    return json.dumps({"at": at.isoformat(timespec="seconds"), "channel": "#reports", "tier": "DAILY",
                       "type": f"DATA:{kind}: no contract to price at arming", "delivered": True, "reason": "",
                       "title": "Paper lab: data missing, worth a look"}) + "\n"


def test_every_programs_data_warning_is_red_on_the_dashboard(monkeypatch, tmp_path):
    at = NOW - timedelta(minutes=5)
    trees = _trees(monkeypatch, tmp_path, rows=_data_row(at, "momentum prep"))
    for directory, kind in ((trees["lab"] / "ai-trader", "AI trader planner"),
                            (trees["lab"] / "ai-prep", "Finnhub earnings"),
                            (trees["lab"] / "ladder", "Alpaca bars"),
                            (trees["feed"], "dashboard feed")):
        directory.mkdir(exist_ok=True)
        (directory / "alerts_ledger.jsonl").write_text(_data_row(at, kind), encoding="utf-8")
    (trees["scratch"] / "alerts_ledger.jsonl").write_text(_data_row(at, "hand run"), encoding="utf-8")
    monkeypatch.setattr(feed_mod, "datetime", type("D", (datetime,), {"now": staticmethod(lambda tz=None: NOW)}))
    feed: dict = {}
    feed_mod.alerts_section(feed)
    sources = {r["type"].split(":")[1]: r["source"] for r in feed["alerts"]}
    assert sources == {"AI trader planner": "ai-trader", "Finnhub earnings": "ai-prep", "Alpaca bars": "ladder",
                       "momentum prep": "main", "dashboard feed": "dashboard", "hand run": "scratch"}
    red = " | ".join(item.text for item in digest.status(feed, NOW).red)
    for source in ("ai-trader", "ai-prep", "ladder", "main", "dashboard"):
        assert f"Data gap ({source})" in red
    assert "scratch" not in red                    # a hand run stays a grey test-run note
