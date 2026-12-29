"""Broker reads outside the guarded ticks (human ruling 2026-12-29, item 4).

"Protect the AI trader's and main book's unguarded broker reads with the same
retry: reads only, never an order. In session, if a snapshot or card read
still fails, skip it, log a warning and keep watching stops and targets; never
exit for it. If a start-up read still fails, send a red card saying stops are
not being watched. Give the live mirror's end-of-day card the same
skip-and-warn."
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

import datahealth
import datasafety
from execution import cards
from execution.base import BrokerRejected
from execution.broker_reads import READ_FAILURES, READS, RetryingReads
from lab import __main__ as lab_main
from lab.account import key_variables, open_account
from lab.config import LabConfig
from test_lab import NOW, FakeBroker, lab_env  # noqa: F401 - lab_env is a fixture
from test_lab_ladder_reads import FakeAlerter, Flaky, no_pause  # noqa: F401 - no_pause is a fixture

AI = "ai-trader"


def _refusal(status: int = 500) -> BrokerRejected:
    return BrokerRejected(f"Alpaca GET /v2/x failed with {status}", status_code=status, body="")


# ----------------------------------------------------------------- the wrapper

def test_the_wrapper_is_shared_and_reads_only():
    """One wrapper for the lab and the main book; every name in it is a GET."""
    import lab.broker_reads

    assert lab.broker_reads.RetryingReads is RetryingReads
    assert READS == {"account_snapshot", "get_positions", "get_buying_power", "market_clock", "get_order",
                     "permissions"}
    assert not {"submit_order", "cancel_order"} & READS
    assert BrokerRejected in READ_FAILURES


# ----------------------------------------------------------------- the AI trader

class Session(Flaky):
    """An AI-trader paper account whose market clock can be scripted."""

    def __init__(self, method: str = "", failures: int = 0, clocks=None, **kwargs):
        super().__init__(method, failures, **kwargs)
        self.clocks = list(clocks or [])

    def market_clock(self):
        self._maybe("market_clock")
        return self.clocks.pop(0) if len(self.clocks) > 1 else self.clocks[0]


class FakeTrader:
    made: list = []

    def __init__(self, account, config, **kwargs):
        self.gate = None
        self.ticks = 0
        FakeTrader.made.append(self)

    def tick(self, now):
        self.ticks += 1
        return []

    watch = premarket = tick

    def positions(self):
        return {}

    def spent_today(self, today):
        return 0.0


def _closed_then_open():
    """A clock read before the open (it opens now) and its close a moment ago,
    so the session's loop ends at once and the close-out steps run."""
    now = datetime.now(timezone.utc)
    return {"is_open": False, "next_open": (now - timedelta(seconds=1)).isoformat(),
            "next_close": (now - timedelta(seconds=1)).isoformat()}


def _open_and_over():
    now = datetime.now(timezone.utc)
    return {"is_open": True, "next_close": (now - timedelta(seconds=1)).isoformat()}


@pytest.fixture
def ai_session(lab_env, monkeypatch, no_pause):
    """``lab run ai-trader`` as its own unit runs it: a fake broker, a fake
    engine, no model, no market data."""
    import execution.environment
    import lab.ai_trader

    FakeAlerter.sent, FakeTrader.made = [], []
    holder: dict = {"reported": [], "root": lab_env}
    key, secret = key_variables(AI)
    monkeypatch.setenv(key, "ai-key")
    monkeypatch.setenv(secret, "ai-secret")
    monkeypatch.setattr(execution.environment, "load_environment", lambda *a, **k: None)
    monkeypatch.setattr(datasafety, "current_unit", lambda *a: datasafety.lab_unit(AI))
    monkeypatch.setattr(datasafety, "resolve_lab_data_dir", lambda name: lab_env / name)
    monkeypatch.setattr(lab_main, "Alerter", FakeAlerter)
    monkeypatch.setattr(lab_main, "_guard_cards", lambda *a: None)
    monkeypatch.setattr(lab_main, "BenchmarkMoves", lambda **k: type("B", (), {"today": staticmethod(lambda: 0.0)})())
    monkeypatch.setattr(lab_main, "_ai_parts", lambda account, config: (None, None, None))
    monkeypatch.setattr(lab_main, "_calendar", lambda *a: None)
    for name in ("brief_renderer", "_ai_reader", "_catalyst_clock", "_intraday", "_planner_data", "_library_sync"):
        monkeypatch.setattr(lab_main, name, lambda *a, **k: None)
    monkeypatch.setattr(lab.ai_trader, "AiTrader", FakeTrader)
    monkeypatch.setattr(lab_main.reports, "ai_day_report", lambda *a: cards.crash_card("AI trader", "now", "EOD"))
    datahealth.reset()
    datahealth.set_sink(lambda source, message, urgent: holder["reported"].append((source, message)))

    def opened(name, config, retry_start=False):
        holder["retry_start"] = retry_start
        return open_account(name, config, adapter=holder["broker"], main_account_number=lambda: "PA-MAIN",
                            data_dir=lab_env / name, clock=lambda: NOW, retry_start=retry_start,
                            allow_disabled=True)

    monkeypatch.setattr(lab_main, "open_account", opened)
    yield holder
    datahealth.set_sink(None)
    datahealth.reset()


def test_the_start_up_read_is_retried_and_the_engine_keeps_the_plain_adapter(lab_env, no_pause, monkeypatch):
    key, secret = key_variables(AI)
    monkeypatch.setenv(key, "ai-key")
    monkeypatch.setenv(secret, "ai-secret")
    broker = Flaky("account_snapshot", 2)
    account = open_account(AI, LabConfig.load(), adapter=broker, main_account_number=lambda: "PA-MAIN",
                           data_dir=lab_env / AI, clock=lambda: NOW, retry_start=True, allow_disabled=True)
    assert no_pause == [1.0, 4.0]
    # the engine's own reads are not wrapped: the guarded tick behaves as it always has
    assert account.adapter is broker
    source = Path(lab_main.__file__).read_text(encoding="utf-8")
    assert source.count("retry_start=True") == 1 and source.count("retry_reads=") == 1


def test_a_start_that_still_cannot_read_the_account_sends_a_red_card(ai_session):
    ai_session["broker"] = Session("account_snapshot", 3, clocks=[_open_and_over()])
    with pytest.raises(BrokerRejected):
        lab_main.run_session(AI)
    assert ai_session["retry_start"] is True and ai_session["broker"].calls == 3
    (key, card), = FakeAlerter.sent
    assert key.startswith("lab-ai-trader-start-failed-")
    assert card.title == "AI trader: did not start, action needed" and card.channel == "URGENT"
    text = card.text()
    assert "Stops and targets are NOT being watched until it starts." in text
    assert "failed with 500" in text and "No order was sent or re-sent." in text
    assert FakeTrader.made == []


def test_a_start_that_still_cannot_read_the_clock_sends_a_red_card(ai_session):
    ai_session["broker"] = Session("market_clock", 3, clocks=[_open_and_over()])
    with pytest.raises(BrokerRejected):
        lab_main.run_session(AI)
    (key, card), = FakeAlerter.sent
    assert "the market clock could not be read at start" in card.text()
    assert "Stops and targets are NOT being watched" in card.text()


def test_one_failed_start_up_read_no_longer_ends_the_start(ai_session, no_pause):
    ai_session["broker"] = Session("market_clock", 2, clocks=[_open_and_over()])
    assert lab_main.run_session(AI) == 0
    assert no_pause[:2] == [1.0, 4.0]
    assert [key for key, _ in FakeAlerter.sent if "start-failed" in key] == []


def test_a_snapshot_that_cannot_be_read_is_skipped_and_the_session_ends_cleanly(ai_session):
    """The account read fails for good once the session is running: the
    snapshot and the end-of-day card are skipped with a warning each, and the
    session still returns 0."""
    broker = Session(clocks=[_open_and_over()])
    ai_session["broker"] = broker
    calls = {"n": 0}
    real = broker.account_snapshot

    def snapshot():
        calls["n"] += 1
        if calls["n"] == 1:
            return real()          # the start-up read succeeds
        raise _refusal(503)

    broker.account_snapshot = snapshot
    assert lab_main.run_session(AI) == 0
    messages = [message for _, message in ai_session["reported"]]
    assert any(m.startswith("the account snapshot was skipped") for m in messages), messages
    assert any(m.startswith("the end-of-day card was skipped") for m in messages), messages
    assert all("Stops and targets are still being watched." in m for m in messages)
    assert {source for source, _ in ai_session["reported"]} == {"AI trader broker"}
    assert FakeAlerter.sent == []                    # no end-of-day card, and no crash card
    ledger = (ai_session["root"] / AI / "ledger.jsonl").read_text(encoding="utf-8")
    assert '"account_pinned"' in ledger and '"snapshot"' not in ledger


def test_a_clock_that_cannot_be_read_at_the_open_never_ends_the_session(ai_session):
    """The session has begun (the plans are armed): the close time read before
    the open is used, and the loop goes on."""
    broker = Session(clocks=[_closed_then_open(), _open_and_over()])
    ai_session["broker"] = broker
    seen = {"n": 0}
    real = broker.market_clock

    def clock():
        seen["n"] += 1
        if seen["n"] == 1:
            return real()
        raise _refusal(500)

    broker.market_clock = clock
    assert lab_main.run_session(AI) == 0
    assert seen["n"] == 4                           # one at start, three tries at the open
    messages = [message for _, message in ai_session["reported"]]
    assert any("the market clock read at the open" in m for m in messages), messages
    assert [key for key, _ in FakeAlerter.sent if "start-failed" in key] == []
    assert len(FakeAlerter.sent) == 1               # the end-of-day card still went out


def test_a_clean_session_reports_nothing(ai_session):
    ai_session["broker"] = Session(clocks=[_open_and_over()])
    assert lab_main.run_session(AI) == 0
    assert ai_session["reported"] == []
    assert len(FakeAlerter.sent) == 1 and "eod" in FakeAlerter.sent[0][0]


# ------------------------------------------------------------------ the main book

def test_the_main_books_start_up_reads_are_retried(tmp_path, no_pause, monkeypatch):
    from orchestrator.bootstrap import preflight
    from test_ops import preflight_kwargs
    from test_orchestrator import FakeBroker as MainBroker
    from config_overrides import pre_measurement_only_signals_config, pre_redirect_limits
    from research.config import ResearchConfig

    monkeypatch.setenv("PAPER_MODE", "true")

    class FlakyMain(MainBroker):
        def __init__(self, failures, **kwargs):
            super().__init__(**kwargs)
            self.left, self.calls = failures, 0

        def get_positions(self):
            self.calls += 1
            if self.left > 0:
                self.left -= 1
                raise _refusal(500)
            return super().get_positions()

    kwargs = preflight_kwargs(tmp_path, pre_redirect_limits(), pre_measurement_only_signals_config(),
                              ResearchConfig.load())
    broker = FlakyMain(2)
    checks = preflight(adapter=broker, **kwargs)
    assert broker.calls == 3 and no_pause == [1.0, 4.0]
    assert checks is not None
    # three failures in a row is the start's failure: raised as the broker's own error
    with pytest.raises(BrokerRejected):
        preflight(adapter=FlakyMain(3), **preflight_kwargs(
            tmp_path / "second", pre_redirect_limits(), pre_measurement_only_signals_config(),
            ResearchConfig.load()))
    source = Path(__import__("orchestrator.bootstrap", fromlist=["x"]).__file__).read_text(encoding="utf-8")
    assert "reads.get_buying_power()" in source and "reads.get_positions()" in source
    assert "reads.permissions()" in source


def test_a_failed_main_book_start_says_stops_are_not_watched():
    from orchestrator import __main__ as cli

    FakeAlerter.sent = []
    observe = cli.session_observer(FakeAlerter())
    observe("ERROR", f"{cli.START_FAILED}the broker could not be read at start, after three tries: "
                     f"BrokerRejected: Alpaca GET /v2/positions failed with 500")
    (key, card), = FakeAlerter.sent
    assert key.startswith("START-FAILED:")
    assert card.title == "Main book: did not start, action needed" and card.channel == "URGENT"
    assert "Stops and targets are NOT being watched until it starts." in card.text()
    assert "The session keeps running" not in card.text()
    # an ordinary error keeps its own card
    observe("ERROR", "ValueError: something else")
    assert FakeAlerter.sent[-1][1].title == "Main book: an error was logged, action needed"
    # the run turns a start-up read failure into that line, and into nothing else
    source = Path(cli.__file__).read_text(encoding="utf-8")
    assert "except READ_FAILURES as error:" in source and 'f"{START_FAILED}the broker could not be read' in source


# ---------------------------------------------------------------- the live mirror

def test_the_live_mirrors_daily_card_is_skip_and_warn():
    """The card is built and sent inside one guard, after the tick loop."""
    source = Path(lab_main.__file__).read_text(encoding="utf-8")
    start = source.index('if mirror.e.get("phase") == "mirroring":')
    block = source[start:source.index("alerter.close()", start)]
    assert block.index("try:") < block.index("card = mirror.daily_card()") < block.index("except Exception")
    assert 'datahealth.report("Live mirror broker"' in block and "the daily card was skipped" in block
    assert "raise" not in block
