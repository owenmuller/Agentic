"""The late, record-only backfill of a mirror's missed posts (human ruling
2026-12-29): "Backfill what was missed since Dec 24 for the record only,
marked late, so nothing trades on old posts"."""
from __future__ import annotations

import json
import sys
from datetime import datetime, timezone

import pytest

import datasafety
from audit.log import AuditLog
from audit.records import RejectedStage, SignalSnapshot, StageRejectionRecord
from orchestrator import mirror_backfill as mb
from signals import SignalQueue, SignalsConfig, mirror_content_key
from signals.scanners import Class1RealtimeScanner, RawItem

NOW = datetime(2026, 12, 29, 22, 0, tzinfo=timezone.utc)      # 17:00 ET, after the close
PAD = "\u200b\u200c\u200d" * 14
COAL = ("I have just signed documents imposing a 100% Tariff on Anthracite Coal Imports to protect our Great "
        "Miners. ( TS: Dec 24 2026, 7:08 PM ET )" + PAD)
MEDIA = "New media post from Donald J. Trump\n\n( TS: Dec 29 2026, 2:23 PM ET )" + PAD
RECORDED = ("Interest Expense is our Number One cost, higher than the Military, or anything else we spend on. "
            "( TS: Dec 27 2026, 4:26 PM ET )" + PAD)
COMMENTARY = "#BREAKING: A U.S. Navy warship is sailing toward Cuba, per ABC."
SOURCE = "trump_mirror_ttox"


def post(pid, text, created, **extra):
    return {"id": pid, "text": text, "created_at": created, **extra}


POSTS = [
    post("100", "An old relay, before the window. ( TS: Dec 20 2026, 9:00 AM ET )", "2026-12-20T14:00:00.000Z"),
    post("101", COAL, "2026-12-25T00:09:00.000Z"),
    post("102", COMMENTARY, "2026-12-26T04:47:00.000Z"),
    post("103", "A commentary post the scanner logged in its day.", "2026-12-26T05:00:00.000Z"),
    post("104", RECORDED, "2026-12-27T21:27:00.000Z"),
    post("105", "RT @someone: look at this", "2026-12-28T10:00:00.000Z",
         referenced_tweets=[{"type": "retweeted", "id": "9"}]),
    post("106", MEDIA, "2026-12-29T19:24:00.000Z"),
    post("107", MEDIA.replace("2:23", "2:24"), "2026-12-29T19:25:00.000Z"),
]
SINCE = datetime(2026, 12, 23, 5, 0, tzinfo=timezone.utc)


@pytest.fixture(scope="module")
def config():
    return SignalsConfig.load()


def _signal(config, text, pid):
    scanner = Class1RealtimeScanner(config.klass("class_1"),
                                    lambda s: [RawItem(pid, text, NOW)] if s.id == SOURCE else (),
                                    SignalQueue(), clock=lambda: NOW)
    return scanner.poll(force=True)[0]


@pytest.fixture
def book(tmp_path, config):
    """An audit log as production's stood: the August image post under the
    bare content key, and one of the window's relays recorded in its day."""
    audit = AuditLog(path=tmp_path / "audit.jsonl", clock=lambda: NOW)
    august = SignalSnapshot.of(_signal(config, MEDIA, "1")).model_copy(
        update={"external_id": mirror_content_key(MEDIA)})
    audit.record_stage_rejection("d-august", RejectedStage.PRE_FILTER, "pre_filter", "no tickers",
                                 signal_snapshot=august)
    audit.record_stage_rejection("d-recorded", RejectedStage.PRE_FILTER, "pre_filter", "no tickers",
                                 _signal(config, RECORDED, "104"))
    credibility = tmp_path / "credibility.jsonl"
    credibility.write_text(json.dumps({"source_id": SOURCE, "external_id": "103", "reason": "mirror commentary",
                                       "observed_at": NOW.isoformat(), "content": "x"}) + "\n", encoding="utf-8")
    return audit, credibility


def _late(audit):
    return [r for r in audit.records() if isinstance(r, StageRejectionRecord) and r.code == mb.CODE]


def test_missed_posts_are_recorded_late_and_marked(book, config):
    audit, credibility = book
    result = mb.backfill(POSTS, config, SOURCE, audit, credibility, NOW, since=SINCE)
    assert [(kind, posted) for posted, kind, _ in result.relays] == [
        ("never read", "2026-12-24 19:09"), ("dropped", "2026-12-29 14:24"), ("dropped", "2026-12-29 14:25")]
    assert (result.already_recorded, result.already_logged, result.retweets, result.before_since) == (1, 1, 1, 1)
    rows = _late(audit)
    assert len(rows) == 3
    for row in rows:
        assert row.stage == RejectedStage.PRE_FILTER and row.recorded_at == NOW
        assert row.signal.source_id == "trump_posts" and row.signal.delivered_by == SOURCE
        assert row.message.startswith("late backfill (human ruling 2026-12-29): posted 2026-12-")
        assert row.message.endswith("recorded 2026-12-29 for the record only. Never researched, never traded.")
        assert row.research is None and row.sizing is None and row.est_cost_usd is None
    assert "never read by a poll" in rows[0].message and rows[0].signal.raw_content == COAL
    assert "dropped at the queue as already seen" in rows[1].message
    # an image post is keyed by its own post, the long text by its content
    assert rows[0].signal.external_id == mirror_content_key(COAL)
    assert [r.signal.external_id for r in rows[1:]] == [f"{mirror_content_key(MEDIA)}:106",
                                                        f"{mirror_content_key(MEDIA)}:107"]
    # the commentary goes to the MIRROR's record, marked late
    logged = [json.loads(line) for line in credibility.read_text(encoding="utf-8").splitlines()]
    assert [r["external_id"] for r in logged] == ["103", "102"]
    assert logged[1]["source_id"] == SOURCE and logged[1]["content"] == COMMENTARY
    assert "late backfill, human ruling 2026-12-29: posted 2026-12-25 23:47 ET, never read by a poll" in logged[1]["reason"]
    assert "relays recorded late: 3 (never read 1, dropped as seen 2)" in result.render()


def test_nothing_can_trade_on_a_backfilled_post(book, config):
    """The rows seal the posts: a session's queue is seeded from the audit
    log, so the same posts arriving again are never queued."""
    audit, credibility = book
    mb.backfill(POSTS, config, SOURCE, audit, credibility, NOW, since=SINCE)
    items = [RawItem(p["id"], p["text"], NOW) for p in POSTS if p["id"] in ("101", "104", "106", "107")]
    session = Class1RealtimeScanner(config.klass("class_1"), lambda s: items if s.id == SOURCE else (),
                                    SignalQueue(seen=audit.researched_external_ids()), clock=lambda: NOW)
    assert session.poll(force=True) == []
    # no decision, order or fill is ever written by it
    assert {type(r).__name__ for r in audit.records()} == {"StageRejectionRecord"}


def test_a_second_run_writes_nothing(book, config):
    audit, credibility = book
    mb.backfill(POSTS, config, SOURCE, audit, credibility, NOW, since=SINCE)
    size = (audit.path.stat().st_size, credibility.stat().st_size)
    again = mb.backfill(POSTS, config, SOURCE, audit, credibility, NOW, since=SINCE)
    assert again.relays == [] and again.commentary == []
    assert (again.already_recorded, again.already_logged) == (4, 2)
    assert (audit.path.stat().st_size, credibility.stat().st_size) == size


def test_only_a_mirror_is_backfilled(book, config):
    audit, credibility = book
    with pytest.raises(ValueError, match="mirrors only"):
        mb.backfill(POSTS, config, "nolimitgains", audit, credibility, NOW)
    with pytest.raises(ValueError, match="no source"):
        mb.backfill(POSTS, config, "nobody", audit, credibility, NOW)


def test_production_is_written_only_with_the_write_flag(monkeypatch):
    from orchestrator import __main__ as cli

    declared, snapshots = [], []
    monkeypatch.setattr(datasafety, "production_process", lambda: False)
    monkeypatch.setattr(datasafety, "declare_operator", declared.append)
    monkeypatch.setattr(datasafety, "refresh_snapshot", lambda: snapshots.append(1))
    monkeypatch.setattr(sys, "argv", ["orchestrator", "mirror-backfill", "--source", SOURCE, "--posts", "x.json"])
    assert cli._data_safety("mirror-backfill") is None
    assert declared == [] and snapshots == [1]              # the dry run: the scratch snapshot
    # a stray --write on the dry run declares nothing: only the command's name does
    monkeypatch.setattr(sys, "argv", sys.argv + ["--write"])
    assert cli._data_safety("mirror-backfill") is None
    assert declared == [] and snapshots == [1, 1]
    assert cli._data_safety("mirror-backfill-write") is None
    assert declared == ["mirror-backfill-write"] and snapshots == [1, 1]
    assert "mirror-backfill" not in cli.OPERATOR_COMMANDS and "mirror-backfill-write" in cli.OPERATOR_COMMANDS
