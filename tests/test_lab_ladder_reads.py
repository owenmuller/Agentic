"""The ladder's broker reads are retried, and a failed run is carded (human
ruling 2026-12-29).

Origin: the 10:00 ET runs of 2026-12-21 and 2026-12-28 each died on one
``GET /v2/positions`` answered with HTTP 500: one attempt, no card."""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

import httpx
import pytest

import datasafety
from execution.base import BrokerRejected
from lab import __main__ as lab_main
from lab import reports
from lab.account import open_account
from lab.broker_reads import READS, RetryingReads
from lab.config import LabConfig
from lab.ladder import LadderEngine
from test_lab import NOW, QUOTES, FakeBroker, lab_env  # noqa: F401 - lab_env is a fixture


class Flaky(FakeBroker):
    """A paper account whose ``method`` fails its first ``failures`` calls."""

    def __init__(self, method: str, failures: int, status: int = 500, error: Exception | None = None, **kwargs):
        super().__init__(**kwargs)
        self.method, self.left, self.status, self.error, self.calls = method, failures, status, error, 0

    def _maybe(self, name: str) -> None:
        if name != self.method:
            return
        self.calls += 1
        if self.left > 0:
            self.left -= 1
            raise self.error or BrokerRejected(f"Alpaca GET /v2/x failed with {self.status}",
                                               status_code=self.status, body="")

    def account_snapshot(self):
        self._maybe("account_snapshot")
        return super().account_snapshot()

    def get_positions(self):
        self._maybe("get_positions")
        return super().get_positions()

    def get_buying_power(self):
        self._maybe("get_buying_power")
        return super().get_buying_power()

    def submit_order(self, approved, client_reference=None):
        self._maybe("submit_order")
        return super().submit_order(approved, client_reference)

    def cancel_order(self, oid):
        self._maybe("cancel_order")
        return super().cancel_order(oid)


@pytest.fixture
def no_pause(monkeypatch):
    pauses: list[float] = []
    monkeypatch.setattr("datahealth.retry.time.sleep", pauses.append)
    return pauses


# ------------------------------------------------------------------ the wrapper

def test_a_read_that_fails_twice_succeeds_on_the_third_try():
    pauses: list[float] = []
    broker = Flaky("get_positions", 2)
    reads = RetryingReads(broker, sleep=pauses.append)
    assert reads.get_positions() == []
    assert broker.calls == 3 and pauses == [1.0, 4.0] and reads.recovered == 1


def test_three_failures_raise_the_brokers_own_error_and_then_fail_fast():
    broker = Flaky("get_positions", 4)
    reads = RetryingReads(broker, sleep=lambda s: None)
    with pytest.raises(BrokerRejected) as raised:
        reads.get_positions()
    assert raised.value.status_code == 500 and broker.calls == 3
    # the outage rule: one attempt a read until one succeeds
    with pytest.raises(BrokerRejected):
        reads.get_positions()
    assert broker.calls == 4
    assert reads.get_positions() == [] and broker.calls == 5


def test_a_dropped_connection_is_retried():
    broker = Flaky("get_buying_power", 1, error=httpx.ConnectError("reset by peer"))
    assert RetryingReads(broker, sleep=lambda s: None).get_buying_power() == broker.cash
    assert broker.calls == 2


@pytest.mark.parametrize("status", [401, 403, 404, 422])
def test_an_answer_that_is_not_a_server_error_is_never_retried(status):
    broker = Flaky("get_positions", 1, status=status)
    with pytest.raises(BrokerRejected):
        RetryingReads(broker, sleep=lambda s: None).get_positions()
    assert broker.calls == 1


def test_an_order_is_never_re_sent():
    """Reads only: a place or cancel call that fails is raised at once."""
    assert READS == {"account_snapshot", "get_positions", "get_buying_power", "market_clock", "get_order",
                     "permissions"}
    for method in ("submit_order", "cancel_order"):
        broker = Flaky(method, 1)
        reads = RetryingReads(broker, sleep=lambda s: None)
        with pytest.raises(BrokerRejected):
            getattr(reads, method)(object())
        assert broker.calls == 1, method
    # everything else is the adapter's own
    assert RetryingReads(FakeBroker()).equity_quantity_step == FakeBroker.equity_quantity_step


# --------------------------------------------------------------- the ladder run

def _account(broker, tmp_path, retry_reads=True):
    return open_account("ladder", LabConfig.load(), adapter=broker, main_account_number=lambda: "PA-MAIN",
                        data_dir=tmp_path / "ladder", clock=lambda: NOW, retry_reads=retry_reads)


def _engine(account):
    return LadderEngine(account, LabConfig.load().ladder, quotes=lambda s: QUOTES[s], sleep=lambda s: None)


def test_one_failed_positions_read_no_longer_ends_the_run(lab_env, no_pause):
    """The 12-21 and 12-28 failures: one HTTP 500 on the positions read."""
    broker = Flaky("get_positions", 1)
    notes = _engine(_account(broker, lab_env)).tick(NOW)
    assert any("rebalance complete" in n for n in notes), notes
    assert no_pause == [1.0]
    # without the retry the same answer ends the run, as it did
    with pytest.raises(BrokerRejected):
        _engine(_account(Flaky("get_positions", 1), lab_env, retry_reads=False)).tick(NOW)


def test_the_preflight_read_is_retried_too(lab_env, no_pause):
    broker = Flaky("account_snapshot", 2)
    assert _account(broker, lab_env).account_number == "PA-LAB-1"
    assert no_pause == [1.0, 4.0]


def test_every_other_lab_program_opens_its_account_without_the_retry(lab_env):
    """Only the ladder wraps its whole account. The AI trader retries its
    start-up reads only (``retry_start``, the second ruling of 2026-12-29)."""
    account = open_account("ladder", LabConfig.load(), adapter=FakeBroker(), main_account_number=lambda: "PA-MAIN",
                           data_dir=lab_env / "ladder", clock=lambda: NOW)
    assert isinstance(account.adapter, FakeBroker)
    source = Path(lab_main.__file__).parent
    asking = [path.name for path in sorted(source.glob("*.py"))
              if path.name not in ("account.py", "broker_reads.py")
              and "retry_reads=" in path.read_text(encoding="utf-8")]
    assert asking == ["__main__.py"]
    assert Path(lab_main.__file__).read_text(encoding="utf-8").count("retry_reads=") == 1


# ------------------------------------------------------------ the failure card

def test_the_card_says_what_became_of_the_rebalance():
    now = datetime(2027, 1, 4, 15, 0, tzinfo=timezone.utc)   # 10:00 ET on the January rebalance day
    line = reports.ladder_rebalance_line("2026-12", True, now, "09:45", "15:30")
    assert line.startswith("The January rebalance did NOT happen. It is still due.")
    assert "between 09:45 and 15:30 ET" in line
    started = reports.ladder_rebalance_line("2026-12", True, now, "09:45", "15:30", fills=2)
    assert "started and did NOT finish: 2 orders filled" in started
    done = reports.ladder_rebalance_line("2027-01", True, now, "09:45", "15:30")
    assert "was already done before this run" in done
    # a run that made the rebalance and then failed says so, never "already done"
    made = reports.ladder_rebalance_line("2027-01", True, now, "09:45", "15:30", fills=2)
    assert "was made in this run, before the failure: 2 orders filled" in made
    # a state that cannot be read never reads as done
    assert "treat it as NOT done" in reports.ladder_rebalance_line(None, False, now, "09:45", "15:30")
    # a first run has no month recorded: not done
    assert "did NOT happen" in reports.ladder_rebalance_line(None, True, now, "09:45", "15:30")


class FakeAlerter:
    sent: list = []

    def __init__(self, **kwargs):
        self.kwargs = kwargs

    def card(self, key, card):
        FakeAlerter.sent.append((key, card))
        return True

    def close(self):
        pass


@pytest.fixture
def in_the_unit(lab_env, monkeypatch, no_pause):
    """``lab tick ladder`` as its own unit runs it, on a fake broker."""
    FakeAlerter.sent = []
    holder: dict = {}

    class Clock(datetime):
        """10:00 ET on a trading day, whenever the suite runs."""

        @classmethod
        def now(cls, tz=None):
            return NOW.astimezone(tz) if tz else NOW

    import execution.environment

    monkeypatch.setattr(execution.environment, "load_environment", lambda *a, **k: None)
    monkeypatch.setattr(lab_main, "datetime", Clock)
    monkeypatch.setattr(datasafety, "current_unit", lambda *a: datasafety.lab_unit("ladder"))
    monkeypatch.setattr(lab_main, "Alerter", FakeAlerter)
    monkeypatch.setattr(lab_main, "_guard_cards", lambda *a: None)
    monkeypatch.setattr(lab_main, "BenchmarkMoves",
                        lambda **k: type("B", (), {"between": staticmethod(lambda a, b: 0.0)})())
    monkeypatch.setattr(datasafety, "resolve_lab_data_dir", lambda name: lab_env / name)

    def opened(name, config, data_dir=None, retry_reads=False):
        holder["retry_reads"] = retry_reads
        return open_account(name, config, adapter=holder["broker"], main_account_number=lambda: "PA-MAIN",
                            data_dir=lab_env / name, clock=lambda: NOW, retry_reads=retry_reads)

    monkeypatch.setattr(lab_main, "open_account", opened)
    monkeypatch.setattr(lab_main, "LadderEngine", lambda account, config, **kw: LadderEngine(
        account, config, quotes=holder.get("quotes", lambda s: QUOTES[s]), sleep=lambda s: None, **kw))
    return holder


def test_a_run_that_still_fails_sends_one_red_card_and_still_fails(in_the_unit):
    in_the_unit["broker"] = Flaky("get_positions", 3)
    with pytest.raises(BrokerRejected):
        lab_main.tick("ladder", False)
    assert in_the_unit["retry_reads"] is True and in_the_unit["broker"].calls == 3
    (key, card), = FakeAlerter.sent
    assert key.startswith("lab-ladder-run-failed-")
    assert card.title == "Leverage ladder: a run failed, action needed" and card.channel == "URGENT"
    text = card.text()
    assert "failed with 500" in text and "rebalance did NOT happen. It is still due." in text
    assert "No order was re-sent." in text
    assert "Traceback" in card.attachment[1]


def test_a_run_that_cannot_start_is_carded(in_the_unit):
    in_the_unit["broker"] = Flaky("account_snapshot", 3)
    with pytest.raises(BrokerRejected):
        lab_main.tick("ladder", False)
    (key, card), = FakeAlerter.sent
    assert "the run could not start" in card.text() and "did NOT happen" in card.text()


def test_a_refusal_to_start_is_carded(in_the_unit):
    in_the_unit["broker"] = FakeBroker(number="PA-MAIN")   # the main book's account: refused
    assert lab_main.tick("ladder", False) == 3
    (key, card), = FakeAlerter.sent
    assert "refused to start" in card.text()


def test_a_missing_quote_on_rebalance_day_is_carded(in_the_unit):
    """No crash, no trade: before the ruling this run sent nothing."""
    in_the_unit["broker"] = FakeBroker()
    in_the_unit["quotes"] = lambda s: None
    assert lab_main.tick("ladder", False) == 0
    (key, card), = FakeAlerter.sent
    assert "no usable quote" in card.text() and "rebalance did NOT happen" in card.text()


def test_a_run_after_the_month_is_done_says_so(in_the_unit, lab_env):
    in_the_unit["broker"] = FakeBroker()
    assert lab_main.tick("ladder", False) == 0          # the month's rebalance, complete
    assert json.loads((lab_env / "ladder" / "state.json").read_text())["engine"]["rebalanced_month"] == "2026-10"
    FakeAlerter.sent = []
    in_the_unit["broker"] = Flaky("get_positions", 3)
    with pytest.raises(BrokerRejected):
        lab_main.tick("ladder", False)
    (key, card), = FakeAlerter.sent
    assert "The October rebalance was already done before this run" in card.text()


def test_a_clean_run_sends_no_failure_card(in_the_unit):
    in_the_unit["broker"] = FakeBroker()
    assert lab_main.tick("ladder", False) == 0
    assert [key for key, _ in FakeAlerter.sent if "run-failed" in key] == []
