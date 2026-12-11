"""A missing quote nothing waits on (human ruling 2026-12-09, late night).

The main session decides, per symbol, whether anything waits on a missing
quote this session. Nothing waits only when the symbol is held by the
mechanical arm or the momentum sleeve and no other sleeve, with no option,
no working order, no mechanical time exit due by the end of the day and the
month's momentum rebalance done. Such a gap is its own card ("Alpaca quotes,
nothing due"), a grey note on the Digest. Anything else stays the red
"Alpaca quotes" card, and a nothing-due gap that falls due later the same day
is carded again, red. Origin: MSB, a mechanical slice held to 2027-09 with no
price stop, carded every session day since 2026-11-06."""
from __future__ import annotations

import inspect
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from types import SimpleNamespace

import httpx
import pytest

from execution import DATA_BASE_URL, AlpacaPriceSource
from orchestrator.mechanical import MechanicalEngine, MechanicalPosition
from orchestrator.momentum_sleeve import MomentumSleeve
from orchestrator.quotes import quote_gap_test
from risk_gate.state import Position, Sleeve

D = Decimal
NOW = datetime(2026, 12, 9, 18, 30, tzinfo=timezone.utc)       # 13:30 New York


def _gate(*positions: Position) -> SimpleNamespace:
    return SimpleNamespace(state=SimpleNamespace(positions={p.key: p for p in positions}))


def _held(sleeve: Sleeve, symbol: str = "MSB", **kw) -> Position:
    return Position(key=(sleeve.value, symbol), sleeve=sleeve, quantity=D("10"), **kw)


class _Mech:
    def __init__(self, due: bool = False) -> None:
        self.due = due

    def exit_due(self, symbol, now):
        return self.due


class _Mom:
    def __init__(self, due: bool = False) -> None:
        self.due = due

    def rebalance_due(self, now):
        return self.due


def _test(*positions, mechanical=None, momentum=None):
    return quote_gap_test(_gate(*positions), mechanical=mechanical, momentum=momentum, clock=lambda: NOW)


# ================================================================================
# The test
# ================================================================================


def test_a_mechanical_slice_with_nothing_due_is_nothing_due():
    reason = _test(_held(Sleeve.MECHANICAL), mechanical=_Mech())("MSB")
    assert reason == "held only by the mechanical arm, with no order, rebalance or exit due on it this session"


def test_momentum_after_its_rebalance_and_both_sleeves_together_are_nothing_due():
    assert "held only by the momentum sleeve" in _test(_held(Sleeve.MOMENTUM), momentum=_Mom())("MSB")
    both = _test(_held(Sleeve.MECHANICAL), _held(Sleeve.MOMENTUM), mechanical=_Mech(), momentum=_Mom())("MSB")
    assert "held only by the mechanical arm and the momentum sleeve" in both


@pytest.mark.parametrize("positions, mechanical, momentum", [
    ((_held(Sleeve.MECHANICAL),), _Mech(due=True), None),                     # its time exit is due
    ((_held(Sleeve.MOMENTUM),), None, _Mom(due=True)),                        # a rebalance day
    ((_held(Sleeve.MECHANICAL),), None, None),                                # the arm is not running
    ((_held(Sleeve.MOMENTUM),), None, None),                                  # the sleeve is not running
    ((_held(Sleeve.MECHANICAL), _held(Sleeve.EQUITY)), _Mech(), None),        # judged: stops
    ((_held(Sleeve.MECHANICAL), _held(Sleeve.AGGRESSIVE)), _Mech(), None),    # aggressive: stops
    ((_held(Sleeve.MECHANICAL), _held(Sleeve.BASELINE)), _Mech(), None),
    ((_held(Sleeve.MECHANICAL, reserved_close=D("10")),), _Mech(), None),    # a sell working
    ((_held(Sleeve.MECHANICAL, pending_open_units=D("5")),), _Mech(), None),  # a buy working
    ((_held(Sleeve.MECHANICAL),
      Position(key=("option", "MSB261218C00025000"), sleeve=Sleeve.EQUITY, quantity=D("1"), is_option=True)),
     _Mech(), None),                                                          # an option on it
    ((), _Mech(), _Mom()),                                                    # not held: priced for an order
])
def test_anything_that_may_wait_on_the_quote_is_red(positions, mechanical, momentum):
    assert _test(*positions, mechanical=mechanical, momentum=momentum)("MSB") is None


def test_another_names_option_or_position_does_not_count():
    other = Position(key=("option", "MSBX261218C00025000"), sleeve=Sleeve.EQUITY, quantity=D("1"), is_option=True)
    assert _test(_held(Sleeve.MECHANICAL), other, _held(Sleeve.EQUITY, "CVX"), mechanical=_Mech())("MSB")


# ================================================================================
# The engines' facts
# ================================================================================


def _arm(opened: datetime, working=()) -> SimpleNamespace:
    position = MechanicalPosition("d1", "MSB", "filer", D("10"), D("100"), D("0"), opened)
    return SimpleNamespace(_tracked={"d1": position}, _working={i: w for i, w in enumerate(working)},
                           _caps=SimpleNamespace(hold_days=367))


def test_the_mechanical_time_exit_is_due_from_the_session_it_falls_in():
    msb = datetime(2025, 9, 8, 13, 30, tzinfo=timezone.utc)
    assert not MechanicalEngine.exit_due(_arm(msb), "MSB", msb + timedelta(days=365))
    # the day it reaches 367 days is due all session, even before the hour it was bought
    due_day = datetime(2026, 9, 10, 13, 35, tzinfo=timezone.utc)
    assert (due_day.replace(hour=13, minute=30) - msb).days == 367
    assert MechanicalEngine.exit_due(_arm(msb + timedelta(hours=6)), "MSB", due_day)
    assert MechanicalEngine.exit_due(_arm(msb), "MSB", due_day + timedelta(days=3))     # overdue
    assert not MechanicalEngine.exit_due(_arm(msb), "CVX", due_day)
    closing = SimpleNamespace(symbol="MSB", side="close")
    assert MechanicalEngine.exit_due(_arm(msb, [closing]), "MSB", msb + timedelta(days=30))


def test_the_momentum_rebalance_is_due_until_the_month_is_done():
    def sleeve(month, done):
        return SimpleNamespace(_state=SimpleNamespace(month=month, done=done))

    assert not MomentumSleeve.rebalance_due(sleeve("2026-12", True), NOW)
    assert MomentumSleeve.rebalance_due(sleeve("2026-12", False), NOW)       # carrying
    assert MomentumSleeve.rebalance_due(sleeve("2026-11", True), NOW)        # a new month, not started
    # 2027-01-01 00:30 UTC is still Dec 31 in New York
    assert not MomentumSleeve.rebalance_due(sleeve("2026-12", True), datetime(2027, 1, 1, 0, 30, tzinfo=timezone.utc))


# ================================================================================
# The price source's cards
# ================================================================================


@pytest.fixture
def stale(monkeypatch):
    import datahealth

    cards: list[tuple[str, str]] = []
    monkeypatch.setattr(datahealth, "report", lambda source, message, urgent=False, key="": cards.append((source, message)))
    clock = [datetime(2026, 12, 9, 15, 0, tzinfo=timezone.utc)]           # 10:00 New York

    def handler(request):
        stamp = (clock[0] - timedelta(seconds=900)).isoformat().replace("+00:00", "Z")
        return httpx.Response(200, json={"symbol": "MSB", "quote": {"t": stamp, "ap": 13.0, "bp": 12.9}})

    client = httpx.Client(base_url=DATA_BASE_URL, transport=httpx.MockTransport(handler))
    source = AlpacaPriceSource(client, clock=lambda: clock[0])

    def run(minutes: int) -> None:
        for _ in range(minutes // 5):
            source("MSB")
            clock[0] += timedelta(minutes=5)

    return SimpleNamespace(source=source, cards=cards, run=run, clock=clock)


def test_a_gap_nothing_waits_on_is_its_own_card_and_falls_due_red_the_same_day(stale):
    verdict = ["held only by the mechanical arm, with no order, rebalance or exit due on it this session"]
    stale.source.quote_gap_routine = lambda symbol: verdict[0]
    stale.run(60)
    assert len(stale.cards) == 1
    source, message = stale.cards[0]
    assert source == "Alpaca quotes, nothing due"
    assert message.startswith("no usable quote for MSB for 15 minutes in market hours; held only by the mechanical")
    assert message.endswith("only its valuation waits")
    # an order falls due on it later the same day: carded again, as the red card, once
    verdict[0] = None
    stale.run(60)
    assert [s for s, _ in stale.cards] == ["Alpaca quotes, nothing due", "Alpaca quotes"]
    assert "anything priced off it (a stop, a mark, an order) waits" in stale.cards[1][1]


def test_a_gap_with_no_test_or_a_failing_test_is_the_red_card(stale):
    stale.run(30)
    assert [s for s, _ in stale.cards] == ["Alpaca quotes"]                # no test: as before
    stale.cards.clear()
    stale.clock[0] += timedelta(days=1)

    def broken(symbol):
        raise RuntimeError("boom")

    stale.source.quote_gap_routine = broken
    stale.run(30)
    assert [s for s, _ in stale.cards] == ["Alpaca quotes"]


def test_the_main_session_installs_the_test():
    from orchestrator import __main__ as session

    text = inspect.getsource(session)
    assert "prices.quote_gap_routine = quote_gap_test(startup.gate" in text
