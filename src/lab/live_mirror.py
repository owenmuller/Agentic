"""The AI trader's LIVE MIRROR on the Robinhood Agentic account (GO LIVE,
human ruling 2026-11-04; CLAUDE.md § Live Mirror).

The paper AI trader decides; this engine copies. It reads the paper
account's ledger (a file - nothing of the paper engine is imported) and, for
every paper entry that FILLS, places the same idea in the live account,
scaled to live equity: the same 2% of equity at risk, the same stop and
target distances, the same horizon. A paper close closes the live copy.
The paper AI trader is unchanged and remains the measured version.

The rules (the ruling's items 2-3; every Inviolable Constraint applies):
  * every order passes this account's own RiskGate (cash-secured, settled
    funds only: the gate's cash is the broker's settled cash and its
    aggressive path refuses today's unsettled sale proceeds);
  * stocks and plain ETFs: a leveraged or inverse ETF is skipped and logged;
  * options (TEMPORARY ruling 2026-11-09, while the account is too small for
    typical contracts): a paper option whose contract fits the premium cap
    (2% of live equity) is copied as the option itself once the live option
    round trip has passed; a CALL that does not fit is copied as its
    underlying stock (the proxy: the same 2% at risk to the paper option's
    own underlying stop, its underlying target, its horizon; out on the paper
    close or that stop or target), OFF until the human approves the method;
    a PUT that does not fit is skipped;
  * whole shares as day limits when at least one share fits, else a
    fractional market buy (the venue takes fractions only as market orders
    in regular hours; the gate reserves at the ask + 5% and the order
    carries its justification);
  * a 12% kill switch on STARTING equity and a 4% daily loss limit halt new
    entries (exits always run); the gate's own 12%-from-peak switch applies
    as well; a HALT marker halts entries by hand;
  * the live copy also watches its own stop, target and horizon on Robinhood
    quotes, so a paper outage never leaves it unwatched.

Sequence (item 5): wait for the funding to settle; one tiny live round trip;
mirroring from the NEXT session. Every order, fill and skip is carded
(#urgent for the first week of mirroring, #reports after). Without a live
broker (the process is not live under Constraint #4) it runs DRY: it reads,
sizes and logs what it would do, and sends nothing.
"""
from __future__ import annotations

import json
import logging
import re
from dataclasses import dataclass
from datetime import date, datetime, time as dtime, timedelta
from decimal import ROUND_DOWN, ROUND_UP, Decimal
from pathlib import Path
from typing import Any, Callable, Optional
from zoneinfo import ZoneInfo

from execution import BrokerError, OrderOutcomeUnknown, cards
from execution.market_calendar import MarketCalendar
from execution.robinhood import occ_parts, option_position_id, option_tick
import datahealth
from lab import twins
from lab.account import CORRECTION, corrected, path_test_corrections
from risk_gate.gate import RiskGate
from risk_gate.schema import (
    EquityBuyOrder, EquitySellToCloseOrder, LimitExecution, MarketBuyExecution, MarketSellExecution,
    OptionBuyToOpenOrder, OptionSellToCloseOrder,
)
from risk_gate.state import AccountState, AccountType, Sleeve

NY = ZoneInfo("America/New_York")
ZERO = Decimal("0")
CENTS = Decimal("0.01")
SHARE_STEP = Decimal("0.000001")
#: The 1x inverse index funds that may stand in for a put on their own index
#: that does not fit the premium cap (human ruling 2026-12-02, later, item 4).
#: Fixed by the ruling: leveraged (2x/3x) funds stay prohibited live, and a
#: paper entry IN one of these funds is still skipped (the stand-in reading).
INVERSE_STAND_INS = {"SPY": "SH", "QQQ": "PSQ", "IWM": "RWM", "DIA": "DOG"}
SLEEVE = Sleeve.AGGRESSIVE
#: The live option round trip's position (temporary option ruling 2026-11-09).
OPTION_RT_PID = "option-round-trip"
#: closed call proxies at which the overnight-gap question is revisited (human ruling 2026-12-08, third, item 2)
PROXY_REVIEW_AT = 20
#: an ``equity_mark`` row every this many minutes of the regular session (the dashboard's 1D line, ruling 2026-12-15)
MARK_MINUTES = 15
#: An operator's retry of a failed live option round trip, beside the HALT
#: marker; read at session start, so a running session never races it.
RETRY_OPTION_RT = "RETRY_OPTION_ROUND_TRIP"
MARKET_BUY_WHY = ("fractional quantity: Robinhood accepts fractional shares only as market orders in regular hours "
                  "(GO LIVE ruling 2026-11-04, whole shares first)")
MARKET_SELL_WHY = ("closing a fractional holding: Robinhood sells fractional shares only as market orders in "
                   "regular hours (GO LIVE ruling 2026-11-04)")

logger = logging.getLogger("lab.live_mirror")


def _d(value: Any) -> Decimal:
    try:
        return Decimal(str(value)) if value not in (None, "") else ZERO
    except Exception:  # noqa: BLE001
        return ZERO


_FRACTION = re.compile(r"(\.\d{6})\d+")


def _ny_date(value: Any) -> Optional[str]:
    """The New York date of a broker timestamp (Robinhood's carry
    nanoseconds), or None."""
    if not value:
        return None
    try:
        parsed = datetime.fromisoformat(_FRACTION.sub(r"\1", str(value)).replace("Z", "+00:00"))
    except ValueError:
        return None
    return parsed.astimezone(NY).date().isoformat() if parsed.tzinfo else None


@dataclass
class Snapshot:
    equity: Decimal
    settled_cash: Decimal
    unsettled: Decimal
    pending_deposits: Decimal
    held: dict[str, Decimal]
    #: The broker's raw cash (it includes early access to deposits in transit):
    #: what the cash-flow reconciliation compares.
    cash: Decimal = ZERO
    #: Long option contracts held, by Robinhood instrument id, and a readable
    #: name for each (the temporary option ruling, 2026-11-09).
    options: Optional[dict] = None
    option_names: Optional[dict] = None

    @property
    def tradeable_equity(self) -> Decimal:
        """Equity less deposits still in transit: what sizing scales with."""
        return max(ZERO, self.equity - self.pending_deposits)


class LiveMirror:
    def __init__(self, *, config, ai_config, reader, broker, paper_ledger: Path, ledger, state, state_path: Path,
                 limits, notify: Callable[[cards.Card], None], clock: Callable[[], datetime],
                 halt_path: Optional[Path] = None, calendar: Optional[MarketCalendar] = None) -> None:
        self.config = config
        #: sessions and closes (sweep 2026-11-10): None, every weekday a regular session (tests)
        self.calendar = calendar or MarketCalendar.weekdays(clock)
        self.ai = ai_config
        self.reader = reader                 # the read-only client: account, quotes, orders
        self.broker = broker                 # RobinhoodAgenticAdapter, or None: DRY
        self.paper_ledger = paper_ledger
        self.ledger = ledger
        self.state = state
        self.state_path = state_path
        self.limits = limits
        self.notify = notify
        self.clock = clock
        self.halt_path = halt_path
        self.gate: Optional[RiskGate] = None
        self._working: Optional[dict] = None

    # -- state ------------------------------------------------------------------------

    @property
    def e(self) -> dict:
        return self.state.engine

    @property
    def _queue(self) -> list[dict]:
        """Paper entries read but not yet copied or skipped. Saved with the
        state (2026-11-09): the paper offset is saved as soon as an entry is
        read, so a queue kept only in memory lost it on a restart, uncarded."""
        return self.e.setdefault("queue", [])

    def _save(self) -> None:
        if self.gate is not None:
            self.e["day_trades"] = [d.isoformat() for d in self.gate.state.day_trades]
            self.state.high_water_mark = str(self.gate.state.high_water_mark)
        self.state.save(self.state_path)

    @property
    def dry(self) -> bool:
        return self.broker is None

    def _today(self) -> date:
        return self.clock().astimezone(NY).date()

    def _urgent(self) -> bool:
        until = self.e.get("urgent_until")
        return until is None or self._today() <= date.fromisoformat(until)

    def _card(self, happened: str, status: str, lines: list[str], detail: str = "", look_at: Optional[str] = None,
              what_to_do: Optional[str] = None, urgent: bool = False) -> None:
        """``urgent`` sends to #urgent whatever the week: a tripped kill switch
        (ruling 2026-12-02) and the baseline corrections that move it."""
        if self.dry:
            return   # a dry run logs, it never cards
        card = cards.Card("Live mirror", happened, status, tuple(lines), what_to_do=what_to_do, detail=detail or None,
                          channel=cards.URGENT if urgent or self._urgent() else cards.DAILY, look_at=look_at)
        try:
            self.notify(card)
        except Exception:  # noqa: BLE001 - a card must never stop the mirror
            logger.exception("live mirror card failed")

    # -- the account --------------------------------------------------------------------

    def snapshot(self) -> Snapshot:
        portfolio = self.reader.portfolio()
        row = self.reader.account_row()
        if row.get("type") != "cash":
            raise RuntimeError(f"the Agentic account is type {row.get('type')!r}, not cash: the mirror will not trade")
        held = {}
        for position in self.reader.equity_positions():
            quantity = _d(position.get("quantity"))
            if quantity > 0:
                held[str(position.get("symbol", "")).upper()] = quantity
        options, names = {}, {}
        for position in self.reader.option_positions():
            quantity = _d(position.get("quantity"))
            if quantity > 0:   # a short is never tracked, so it is flagged as unwatched
                option_id = option_position_id(position)
                options[option_id] = quantity
                names[option_id] = " ".join(str(position.get(k)) for k in
                                            ("type", "chain_symbol", "expiration_date", "strike_price", "option_type")
                                            if position.get(k)) or option_id
        unsettled, pending = _d(row.get("unsettled_funds")), _d(portfolio.get("pending_deposits"))
        cash = _d(portfolio.get("cash"))
        return Snapshot(equity=_d(portfolio.get("total_value")), settled_cash=max(ZERO, cash - unsettled - pending),
                        unsettled=unsettled, pending_deposits=pending, held=held, cash=cash, options=options,
                        option_names=names)

    def _equity_mark(self, snap: Snapshot) -> None:
        """Every ``MARK_MINUTES`` of the regular session, the account's value
        as the tick already read it: the dashboard's 1D chart (human ruling
        2026-12-15). Logging only, no broker call of its own. The row is
        ``equity_mark``, never ``snapshot``: a reset re-bases a peak on the
        last ``snapshot`` (``lab.account``), and no reader of this ledger may
        change because the dashboard draws a line."""
        if not self._regular_hours():
            return
        now = self.clock().astimezone(NY)
        slot = f"{now:%Y-%m-%d %H}:{now.minute // MARK_MINUTES * MARK_MINUTES:02d}"
        if self.e.get("mark_slot") == slot:
            return
        self.e["mark_slot"] = slot
        self.ledger.append("equity_mark", equity=str(snap.equity), cash=str(snap.cash),
                           held={symbol: str(q) for symbol, q in sorted(snap.held.items())},
                           options=len(snap.options or {}))

    # -- cash flows (ruling 2026-11-04, second: deposits are flows, never P&L) -----------

    def _flows(self, snap: Snapshot) -> None:
        """A change in the broker's cash that the mirror's own fills and fees
        do not explain is a DEPOSIT or a WITHDRAWAL (the Agentic MCP has no
        transfer records; a dividend or interest credit cannot be told apart
        and is treated the same way - the stricter reading). Each one moves
        the kill-switch baseline, today's loss-limit baseline and the gate's
        high-water mark by its amount, enters the day's time-weighting, and
        is carded."""
        if "cash_expected" not in self.e:
            self.e["cash_expected"] = str(snap.cash)
            return
        last_fill = self.e.get("last_fill_at")
        if self._working is not None or self.e.get("working") or (
                last_fill and (self.clock() - datetime.fromisoformat(last_fill)).total_seconds() < 60):
            # the broker's cash can trail a fill: reconcile once it has caught up. An
            # order an earlier run left (``working`` in the state) is settled first:
            # its fill is a fill, never a deposit (ruling 2026-12-02)
            return
        amount = snap.cash - _d(self.e["cash_expected"])
        self.e["cash_expected"] = str(snap.cash)
        if abs(amount) < self.config.flow_threshold_usd:
            return
        kind = "deposit" if amount > 0 else "withdrawal"
        if self.e.get("starting_equity"):
            self.e["starting_equity"] = str(_d(self.e["starting_equity"]) + amount)
        self.e.setdefault("flows_today", []).append({"amount": str(amount), "at": self.clock().isoformat()})
        self.e["net_flows"] = str(_d(self.e.get("net_flows")) + amount)
        if self.state.high_water_mark:
            self.state.high_water_mark = str(_d(self.state.high_water_mark) + amount)
        if self.gate is not None:
            self.gate.state.high_water_mark += amount
            if amount < 0:   # a withdrawal leaves the gate's cash, at once (a deposit counts once settled)
                self.gate.state.cash = max(ZERO, self.gate.state.cash + amount)
        self.ledger.append("cash_flow", kind=kind, amount=amount, cash=snap.cash,
                           pending_deposits=snap.pending_deposits, starting_equity=self.e.get("starting_equity"))
        self._card(f"a {kind} of {cards.usd(float(abs(amount)))}", cards.GOOD, [
            f"Cash moved by {cards.usd(float(amount), signed=True)} with no trade behind it: counted as a "
            f"{kind}, not as gain or loss.",
            "The kill switch's baseline, today's loss-limit baseline and the gate's high-water mark moved by the "
            "same amount." + (f" Kill-switch baseline now {cards.usd(float(_d(self.e['starting_equity'])))}."
                              if self.e.get("starting_equity") else "")]
            # deposits only (human ruling 2026-11-10): a withdrawal cannot be a dividend
            + (["A dividend or interest credit looks the same and is treated the same way: it moves the baselines "
                "and is never counted as gain (accepted at this account's size, ruling 2026-11-04, third)."]
               if amount > 0 else []))
        self._save()

    def _expect(self, side: str, value: Decimal, fees: Decimal) -> None:
        """The mirror's own fill moves the cash it expects to see."""
        if "cash_expected" in self.e:
            delta = (value if side == "sell" else -value) - fees
            self.e["cash_expected"] = str(_d(self.e["cash_expected"]) + delta)
        self.e["last_fill_at"] = self.clock().isoformat()

    def _build_gate(self, snap: Snapshot) -> RiskGate:
        account = AccountState(cash=snap.settled_cash, high_water_mark=ZERO, account_type=AccountType.CASH,
                               kill_switch_tripped=self.state.kill_switch_tripped)
        for symbol, quantity in snap.held.items():
            position = account.ensure_position((SLEEVE.value, symbol), SLEEVE, 1, False)
            mirrored = next((p for p in self.e.get("positions", {}).values() if p["symbol"] == symbol), None)
            cost = _d(mirrored["entry_price"]) if mirrored else ZERO
            bid, ask, last = self._quote(symbol)
            mark = (bid + ask) / 2 if bid > 0 and ask >= bid else (last or cost)
            position.quantity = quantity
            position.cost_basis = quantity * (cost or mark)
            position.market_value = quantity * mark
        natives = {p["option_id"]: p for p in self.e.get("positions", {}).values()
                   if p.get("copy") == "native" and p.get("option_id") in (snap.options or {})}
        quotes = self.reader.option_quotes(list(natives)) if natives else {}
        for option_id, mirrored in natives.items():
            # a held contract the gate must know, so its sell to close is covered
            expiry = date.fromisoformat(mirrored["expiry"]) if mirrored.get("expiry") else None
            position = account.ensure_position(("option", mirrored["symbol"]), Sleeve.EQUITY,
                                               int(mirrored.get("multiplier") or 100), True, expiration=expiry)
            quote = quotes.get(option_id, {})
            bid, ask = _d(quote.get("bid_price")), _d(quote.get("ask_price"))
            mark = (bid + ask) / 2 if bid > 0 and ask >= bid else _d(mirrored["entry_price"])
            contracts = snap.options[option_id]
            multiplier = int(mirrored.get("multiplier") or 100)
            position.quantity = contracts
            position.cost_basis = contracts * _d(mirrored["entry_price"]) * multiplier
            position.market_value = contracts * mark * multiplier
        account.day_trades = [date.fromisoformat(d) for d in self.e.get("day_trades", [])]
        recorded = _d(self.state.high_water_mark)
        account.high_water_mark = max(recorded, account.nav)
        return RiskGate(self.limits, account, self.clock)

    # -- the session --------------------------------------------------------------------

    def start(self) -> None:
        """Session start: settle a working order an earlier process left,
        read the account, roll the day, build the gate. While that order is
        still settling (a cancel requested, not landed) the start stops short
        and ``gate`` stays None: nothing trades and the next tick retries."""
        if not self._stray():
            return
        snap = self.snapshot()
        today = self._today()
        self._flows(snap)   # an overnight deposit moves the baselines BEFORE the day rolls
        self._correct_flows()
        if self.e.get("day") != today.isoformat():
            self.e["day"] = today.isoformat()
            baseline, basis = self._prior_close_equity(snap, today)
            self.e["day_start_equity"] = str(baseline)
            self.e["day_start_basis"] = basis
            self.e["flows_today"] = []
            self.e.pop("daily_halt", None)
        self.e.setdefault("phase", "waiting_funds")
        self.e.setdefault("positions", {})
        self._retry_option_round_trip()
        self._correct_ledger()
        self.gate = self._build_gate(snap)
        if not self.dry and self.reader.approvals_required():
            self.e["approvals_on"] = True
            self._card("trade approvals are on in the Robinhood app", cards.ACTION,
                       ["Every live order would wait for a tap in the app, so the mirror places none.",
                        "Exits included: a stop could not fire. Nothing is traded until approvals are off."],
                       what_to_do=cards._ask("Robinhood trade approvals are off again; resume the live mirror."))
        else:
            self.e.pop("approvals_on", None)
        self.ledger.append("session_start", dry=self.dry, equity=snap.equity, settled_cash=snap.settled_cash,
                           unsettled=snap.unsettled, pending_deposits=snap.pending_deposits, phase=self.e["phase"],
                           held={k: str(v) for k, v in snap.held.items()},
                           day_start_equity=self.e.get("day_start_equity"), day_start_basis=self.e.get("day_start_basis"))
        self._save()

    def _correct_ledger(self) -> None:
        """Append the correction rows owed for path-test rows written before
        2026-11-13 (their ``at`` held a start time or a fill price). The rows
        themselves are never rewritten; this runs at each session start and
        appends only what is still owed."""
        for fix in path_test_corrections(self.ledger.events()):
            self.ledger.append(CORRECTION, **fix)

    def _prior_close_equity(self, snap: Snapshot, today: date) -> tuple[Decimal, str]:
        """Today's loss-limit baseline: the PRIOR SESSION'S CLOSE equity (human
        ruling 2026-11-12, item 5, the less-risk reading; before it the
        broker's equity read at session start, which on 2026-11-12 already
        held part of the overnight gap). The broker's cash plus each holding
        at its prior regular close - Robinhood's split-adjusted previous
        close when its date is the prior session, else that session's last
        regular trade, else (a yellow card) the current price."""
        prior = self.calendar.previous_session(today).isoformat()
        total, fallbacks = snap.cash, []
        quotes = self.reader.quotes(list(snap.held)) if snap.held else {}
        for symbol, quantity in snap.held.items():
            quote = quotes.get(symbol, {})
            price = ZERO
            if quote.get("previous_close_date") == prior:
                price = _d(quote.get("adjusted_previous_close") or quote.get("previous_close"))
            if price <= 0 and _ny_date(quote.get("venue_last_trade_time")) == prior:
                price = _d(quote.get("last_trade_price"))
            if price <= 0:
                bid, ask, last = _d(quote.get("bid_price")), _d(quote.get("ask_price")), _d(quote.get("last_trade_price"))
                price = (bid + ask) / 2 if bid > 0 and ask >= bid else last
                fallbacks.append(symbol)
            total += quantity * price
        options = snap.options or {}
        natives = {p["option_id"]: p for p in self.e.get("positions", {}).values()
                   if p.get("copy") == "native" and p.get("option_id") in options}
        option_quotes = self.reader.option_quotes(list(options)) if options else {}
        for option_id, contracts in options.items():
            quote = option_quotes.get(option_id, {})
            price = _d(quote.get("previous_close_price")) if quote.get("previous_close_date") == prior else ZERO
            if price <= 0:
                bid, ask = _d(quote.get("bid_price")), _d(quote.get("ask_price"))
                price = (bid + ask) / 2 if bid > 0 and ask >= bid else ZERO
                fallbacks.append((snap.option_names or {}).get(option_id, option_id))
            total += contracts * price * int((natives.get(option_id) or {}).get("multiplier") or 100)
        if fallbacks:
            self.ledger.append("day_start_fallback", prior_session=prior, held=[str(f) for f in fallbacks])
            self._card("today's loss-limit baseline used a current price", cards.LOOK,
                       [f"No prior close from {prior} for {', '.join(str(f) for f in fallbacks)}: valued at its "
                        f"current price in today's baseline of {cards.usd(float(total))}.",
                        "The 4% daily loss limit is measured from the prior session's close (ruling 2026-11-12)."],
                       look_at="the live account's holdings at the open")
            return total, "prior_close_with_fallback"
        return total, "prior_close"

    def _stray(self) -> bool:
        """A working order an earlier process left in the state file. Its gate
        reservation died with that process, so it is never left to run
        unwatched: cancelled if still open, recorded if finished or never
        placed. A failed lookup raises: the start is retried at the next tick
        and nothing trades meanwhile.

        A FILL it made is booked as a fill (ruling 2026-12-02): the cash the
        mirror expects moves by it, a ``settled`` row marked ``recovered``
        is written and the position is opened or closed as the order's own
        settle would have. Before it, the 11-17 after-hours XLE stop sell that
        filled at the 11-18 open read as a $126 deposit and raised the kill
        switch's baseline to $1,176. A cancel requested on a still-open order
        is waited out: the order stays in the state and False is returned
        (the start stops short) until it is terminal, so a fill landing
        after the cancel request is booked the same way.

        Returns True once nothing an earlier run left is still settling."""
        left = self.e.get("working")
        if not left or self.dry:
            return True
        status = (self.broker.get_order(left["order_id"]) if left.get("order_id")
                  else self.broker.get_order_by_client_reference(left["ref"]))
        record = {k: v for k, v in left.items() if k not in ("ref", "extra", "cancel_requested")}
        if status is not None and not status.is_terminal:
            if not left.get("cancel_requested"):
                self.broker.cancel_order(status.broker_order_id)
                left["cancel_requested"] = self.clock().isoformat()
                outcome = f"still {status.status} with {status.filled_quantity} filled: cancel requested"
                self.ledger.append("stray_order", **record, client_ref=left.get("ref"), outcome=outcome)
                self._card(f"a live {left['symbol']} order from an earlier run", cards.ACTION,
                           [f"The mirror restarted with a {left['kind']} order working ({outcome}).",
                            "Nothing trades until it has settled; any fill it makes is booked as a fill."],
                           what_to_do=cards._ask(f"Show me the live {left['symbol']} order the mirror found after "
                                                 "its restart."))
                self.state.save(self.state_path)
            return False
        filled = status.filled_quantity if status is not None else ZERO
        if status is None:
            outcome = "never placed"
        else:
            outcome = f"{status.status}, {filled} filled"
        self.ledger.append("stray_order", **record, client_ref=left.get("ref"), outcome=outcome, filled=filled,
                           price=(status.filled_avg_price if status is not None and filled > 0 else None))
        self.e.pop("working", None)
        if status is not None and filled > 0 and status.filled_avg_price is not None:
            self._book_stray_fill(left, status)
        self._card(f"a live {left['symbol']} order from an earlier run", cards.LOOK if status is None else cards.ACTION,
                   [f"The mirror restarted with a {left['kind']} order working ({outcome})."]
                   + ([f"Its fill ({filled} at {status.filled_avg_price}) is booked as a fill, not a deposit."]
                      if status is not None and filled > 0 else [])
                   + ["Any shares it left are checked against what the mirror tracks; new entries wait while they "
                      "do not match."],
                   look_at="a live order an earlier run left behind" if status is None else None,
                   what_to_do=None if status is None else
                   cards._ask(f"Show me the live {left['symbol']} order the mirror found after its restart."))
        self.state.save(self.state_path)
        return True

    def _stray_fees(self, order_id: str, option: bool) -> Decimal:
        try:
            rows = (self.reader.option_orders if option else self.reader.equity_orders)(order_id=order_id)
            return _order_fees(rows[0]) if rows else ZERO
        except Exception:  # noqa: BLE001 - fees are reported, never guessed
            return ZERO

    def _book_stray_fill(self, left: dict, status) -> None:
        """The fill of an order an earlier run left: the expected cash, a
        recovered ``settled`` row, and the position's own bookkeeping."""
        pid = left.get("pid")
        extra = dict(left.get("extra") or {})
        extra.setdefault("pid", pid)
        position = self.e.get("positions", {}).get(pid) or {}
        native = position.get("copy") == "native" or extra.get("copy") == "native"
        multiplier = int(position.get("multiplier") or extra.get("multiplier") or (100 if native else 1))
        filled, price = status.filled_quantity, status.filled_avg_price
        fees = self._stray_fees(status.broker_order_id, native)
        side = "buy" if left["kind"] == "entry" else "sell"
        self._expect(side, filled * price * multiplier, fees)
        done = {"order_id": status.broker_order_id, "status": status.status, "filled": filled, "price": price,
                "fees": fees}
        self.ledger.append("settled", kind=left["kind"], symbol=left["symbol"], recovered="stray_order", **done,
                           **{k: v for k, v in extra.items() if k != "ref"})
        if left["kind"] == "entry" and pid not in self.e.setdefault("plans", {}):
            return   # no plan to open a position from: _check_unwatched cards the holding
        self._after_fill({"kind": left["kind"], "symbol": left["symbol"], "extra": extra}, done)

    def _correct_flows(self) -> None:
        """Correction rows for a cash flow that was really the fill of an
        order an earlier run left (before the 2026-12-02 fix the reconciler
        read such a fill as a deposit). Appended once, never rewriting the
        row: the kill switch's starting equity, the net flows and the
        high-water mark move back by the fill's cash (the peak only when no
        human reset has re-based it since), and the fill itself is written as
        a recovered ``settled`` row so the trade has its result. The kill
        switch is NOT reset here: that stays a human's ``lab resume``."""
        if self.dry:
            return
        events = self.ledger.events()
        for owed in misbooked_flows(events):
            stray, flow = owed["stray"], owed["flow"]
            status = self.broker.get_order(stray["order_id"])
            if status is None or status.filled_quantity <= 0 or status.filled_avg_price is None:
                continue
            position = self.e.get("positions", {}).get(stray.get("pid")) or {}
            native = position.get("copy") == "native"
            multiplier = int(position.get("multiplier") or (100 if native else 1))
            fees = self._stray_fees(status.broker_order_id, native)
            value = status.filled_quantity * status.filled_avg_price * multiplier
            effect = (value - fees) if stray["kind"] == "exit" else -(value + fees)
            amount = _d(flow["amount"])
            if amount == 0 or (amount > 0) != (effect > 0) or abs(effect) > abs(amount) + Decimal("0.05"):
                continue   # the flow is not (only) this fill: left as recorded
            effect = amount if abs(abs(effect) - abs(amount)) <= Decimal("0.05") else effect
            before = {"starting_equity": self.e.get("starting_equity"), "net_flows": self.e.get("net_flows"),
                      "high_water_mark": self.state.high_water_mark}
            if self.e.get("starting_equity"):
                self.e["starting_equity"] = str(_d(self.e["starting_equity"]) - effect)
            self.e["net_flows"] = str(_d(self.e.get("net_flows")) - effect)
            reset_since = owed["reset_since"]
            if self.state.high_water_mark and not reset_since:
                self.state.high_water_mark = str(_d(self.state.high_water_mark) - effect)
            entry = next((e for e in events if e.get("event") == "settled" and e.get("pid") == stray.get("pid")
                          and e.get("kind") == "entry" and _d(e.get("filled")) > 0), None)
            # both switches after the correction (human instruction 2026-12-02): the mirror's
            # own trips at kill_fraction below starting equity, the gate's at its drawdown
            # limit below the peak; the highest equity the ledger ever recorded is the evidence
            recorded_equity = [_d(e.get("equity")) for e in events if e.get("event") == "session_start"
                               and e.get("equity") not in (None, "")]
            highest = max(recorded_equity) if recorded_equity else None
            start_trip = (_d(self.e["starting_equity"]) * (1 - self.config.kill_fraction)
                          if self.e.get("starting_equity") else None)
            peak_fraction = Decimal(str(self.limits.kill_switch.drawdown_from_high_water_mark))
            peak_trip = (_d(self.state.high_water_mark) * (1 - peak_fraction)
                         if self.state.high_water_mark else None)
            switches = dict(
                starting_equity_trip=None if start_trip is None else str(start_trip.quantize(Decimal("0.01"))),
                peak_trip=None if peak_trip is None else str(peak_trip.quantize(Decimal("0.01"))),
                peak_fraction=str(peak_fraction),
                highest_recorded_session_equity=None if highest is None else str(highest))
            self.ledger.append(
                CORRECTION, row=owed["row"], corrects="cash_flow", field="amount", recorded=str(amount),
                corrected_amount=str(amount - effect),
                meaning=(f"the fill of the {stray['kind']} order {stray['order_id']} an earlier run left "
                         f"({status.filled_quantity} {stray['symbol']} at {status.filled_avg_price}), not a "
                         f"{flow.get('kind')}"),
                starting_equity_before=before["starting_equity"], starting_equity_after=self.e.get("starting_equity"),
                net_flows_before=before["net_flows"], net_flows_after=self.e.get("net_flows"),
                high_water_mark_before=before["high_water_mark"], high_water_mark_after=self.state.high_water_mark,
                high_water_mark_note=(f"unchanged: re-based by the human reset at {reset_since}" if reset_since
                                      else "moved back by the fill's cash"),
                **switches,
                why="before 2026-12-02 a stray order's fill was read as a cash flow (ruling 2026-12-02)")
            if not any(e.get("event") == "settled" and e.get("order_id") == stray["order_id"] for e in events):
                pnl = (status.filled_quantity * (status.filled_avg_price - _d(entry.get("price"))) * multiplier - fees
                       if entry and stray["kind"] == "exit" else None)
                self.ledger.append("settled", kind=stray["kind"], symbol=stray["symbol"], pid=stray.get("pid"),
                                   order_id=status.broker_order_id, status=status.status,
                                   filled=status.filled_quantity, price=status.filled_avg_price, fees=fees,
                                   recovered="stray_order", filled_by=stray.get("at"),
                                   entry_price=entry.get("price") if entry else None, pnl=pnl,
                                   why=f"an order an earlier run left, filled before {stray.get('at')}")
            self._card(f"a {flow.get('kind')} of {cards.usd(float(abs(amount)))} corrected: it was a fill", cards.LOOK, [
                f"The {flow.get('kind')} recorded at {str(flow.get('at'))[:16]} UTC was the fill of a live "
                f"{stray['symbol']} {stray['kind']} order an earlier run left ({status.filled_quantity} at "
                f"{status.filled_avg_price}).",
                f"Kill-switch baseline {before['starting_equity']} -> {self.e.get('starting_equity')}; net deposits "
                f"{before['net_flows']} -> {self.e.get('net_flows')}; high-water mark "
                + (f"unchanged (a human reset re-based it at {str(reset_since)[:16]})." if reset_since
                   else f"{before['high_water_mark']} -> {self.state.high_water_mark}."),
                (f"Kill switches now: below starting equity {self.e.get('starting_equity')} the mirror's trips at "
                 f"{switches['starting_equity_trip']}; below the peak {self.state.high_water_mark} the gate's trips at "
                 f"{switches['peak_trip']} ({float(peak_fraction):.0%}). The highest equity a session start ever "
                 f"recorded: {switches['highest_recorded_session_equity']}."),
                "The kill switch is not reset by this: a human's resume does that."],
                look_at="the live mirror's corrected baseline", urgent=True)
            self._save()

    def _check_unwatched(self, snap: Snapshot) -> None:
        """Every holding must be a tracked position (or the working order's
        symbol): anything else has no stop watching it. It blocks new
        entries and is carded once a symbol a day; it is never sold blind."""
        positions = self.e.get("positions", {}).values()
        known = {p["symbol"] for p in positions if p.get("copy") != "native"}
        known_options = {p.get("option_id") for p in positions if p.get("copy") == "native"}
        if self._working is not None:
            known.add(self._working["symbol"])
            known_options.add((self._working.get("extra") or {}).get("option_id"))
        held = dict(snap.held)
        for option_id, contracts in (snap.options or {}).items():
            if option_id not in known_options:
                held[f"option {(snap.option_names or {}).get(option_id, option_id)}"] = contracts
        unwatched = sorted(s for s in held if s not in known and not s.startswith("option ")) \
            + sorted(s for s in held if s.startswith("option "))
        if unwatched:
            self.e["unwatched"] = unwatched
        else:
            self.e.pop("unwatched", None)
        noted, today = self.e.setdefault("unwatched_noted", {}), self._today().isoformat()
        for symbol in unwatched:
            if noted.get(symbol) == today:
                continue
            noted[symbol] = today
            self.ledger.append("unwatched_position", symbol=symbol, quantity=held[symbol])
            self._card(f"the live account holds {symbol} that the mirror does not track", cards.ACTION, [
                f"{held[symbol]} {symbol} is held with no mirrored position behind it, so no stop watches it.",
                "New live entries are blocked until it is closed or explained; exits of tracked positions keep "
                "running."], what_to_do=cards._ask(f"Show me the untracked live {symbol} holding and how it got there."))

    def tick(self) -> None:
        if self.gate is None:
            self.start()
            if self.gate is None:
                return   # an order an earlier run left is still settling (see _stray)
        if self.e.get("approvals_on"):
            return
        snap = self.snapshot()
        self._flows(snap)
        self._equity_mark(snap)
        today = self._today()
        phase = self.e["phase"]
        if self._working is not None and phase != "mirroring":
            done = self._settle(self._working)   # e.g. a round-trip order whose outcome was unknown
            if done is None:
                return
            self._after_fill(self._working, done)
            self._release()
        if phase == "waiting_funds":
            # settled cash excludes deposits in transit and unsettled funds
            if snap.settled_cash >= self.config.min_funding_usd:
                if self.dry:
                    if not self.e.get("dry_noted") == today.isoformat():
                        self.e["dry_noted"] = today.isoformat()
                        self.ledger.append("dry", note="funded; the round trip waits for a live process")
                    return
                self.round_trip()
            else:
                self._waiting_note(snap)
            return
        if phase == "round_trip_failed":
            return
        if phase == "armed":
            if self.e.get("armed_on") == today.isoformat():
                return  # mirroring starts at the NEXT session (item 5c)
            self.e["phase"] = "mirroring"
            self.e["mirroring_since"] = today.isoformat()
            self.e["urgent_until"] = (today + timedelta(days=self.config.urgent_days)).isoformat()
            self.e["paper_offset"] = self._paper_length()   # only paper entries from now on
            self.ledger.append("mirroring_started", paper_offset=self.e["paper_offset"])
            self._card("mirroring started", cards.GOOD,
                       [f"From today the live account copies the paper AI trader, scaled to {cards.usd(snap.equity)}.",
                        f"Every order, fill and skip comes here until {self.e['urgent_until']}, then to #reports."])
            self._save()
        if self.e["phase"] == "mirroring":
            self._mirror(snap)

    # -- waiting, and the round trip (item 5b) --------------------------------------------

    def _waiting_note(self, snap: Snapshot) -> None:
        today = self._today().isoformat()
        if self.e.get("waiting_noted") == today:
            return
        self.e["waiting_noted"] = today
        self.ledger.append("waiting_funds", settled_cash=snap.settled_cash, unsettled=snap.unsettled,
                           pending_deposits=snap.pending_deposits)
        self._save()

    def round_trip(self) -> bool:
        """One tiny live round trip: buy then sell a fractional share."""
        symbol, quantity = self.config.round_trip_symbol, self.config.round_trip_shares
        quote = self.reader.quotes([symbol]).get(symbol, {})
        ask, bid = _d(quote.get("ask_price")), _d(quote.get("bid_price"))
        if ask <= 0 or bid <= 0:
            return False   # no quote yet (before the open): next tick
        self.e["phase"] = "round_trip"
        self._save()
        buy = self._send(EquityBuyOrder(symbol=symbol, quantity=quantity, sleeve=SLEEVE,
                                        execution=MarketBuyExecution(justification=MARKET_BUY_WHY,
                                                                     max_price=(ask * Decimal("1.05")).quantize(CENTS, ROUND_UP))),
                         "round_trip_buy", wait=True)
        sell = None
        if buy and buy["filled"] > 0:
            sell = self._send(EquitySellToCloseOrder(symbol=symbol, quantity=buy["filled"], sleeve=SLEEVE,
                                                     execution=MarketSellExecution(justification=MARKET_SELL_WHY,
                                                                                   min_price=(bid * Decimal("0.95")).quantize(CENTS, ROUND_DOWN))),
                              "round_trip_sell", wait=True)
        ok = bool(buy and sell and sell["filled"] == buy["filled"])
        mid = (ask + bid) / 2
        record = {"symbol": symbol, "quantity": quantity, "quote_bid": bid, "quote_ask": ask,
                  "buy": buy, "sell": sell, "passed": ok}
        if ok:
            record["buy_vs_mid_bp"] = ((buy["price"] / mid - 1) * 10000).quantize(Decimal("0.1"))
            record["sell_vs_mid_bp"] = ((1 - sell["price"] / mid) * 10000).quantize(Decimal("0.1"))
            record["fees"] = buy["fees"] + sell["fees"]
            record["net"] = sell["filled"] * sell["price"] - buy["filled"] * buy["price"] - record["fees"]
        self.ledger.append("round_trip", **record)
        if ok:
            self.e["phase"] = "armed"
            self.e["armed_on"] = self._today().isoformat()
            self.e["starting_equity"] = str(self.snapshot().equity)
            self._card("live round trip passed", cards.GOOD, [
                f"Bought and sold {quantity} {symbol} through the gate: in at {buy['price']}, out at {sell['price']} a share.",
                f"Against the quote's mid: {record['buy_vs_mid_bp']} bp paid in, {record['sell_vs_mid_bp']} bp given up out; {_fees(record['fees'])}.",
                f"Starting equity for the kill switch: {cards.usd(float(self.e['starting_equity']))}. Mirroring starts at the next session."])
        else:
            self.e["phase"] = "round_trip_failed"
            self._card("live round trip failed", cards.ACTION,
                       [f"The {symbol} round trip did not complete (buy {bool(buy)}, sell {bool(sell)}).",
                        "Nothing will be mirrored until a human has looked."], detail=json.dumps(record, default=str),
                       what_to_do=cards._ask("Show me the live mirror's failed round trip and what the account holds."))
        self._save()
        return ok

    # -- orders ------------------------------------------------------------------------

    def _send(self, order, kind: str, *, wait: bool = False, extra: Optional[dict] = None) -> Optional[dict]:
        """Gate, then broker; with ``wait`` poll to a terminal state and settle."""
        assert self.gate is not None
        decision = self.gate.submit(order)
        if not decision.is_approved:
            self.ledger.append("gate_refused", kind=kind, symbol=order.symbol, code=decision.code,
                               message=decision.message)
            self._card(f"the gate refused a live {order.symbol} order", cards.LOOK,
                       [f"{kind.replace('_', ' ')}: {cards.plain(decision.message)}"],
                       look_at="why the live account's own gate said no")
            return None
        try:
            receipt = self.broker.submit_order(decision, client_reference=(extra or {}).get("ref"))
        except OrderOutcomeUnknown as error:
            # the broker may have acted: keep the reservation and watch it by its reference (never re-sent)
            self.ledger.append("order_unknown", kind=kind, symbol=order.symbol, client_ref=error.client_reference,
                               error=str(error))
            self._card(f"a live {order.symbol} order's outcome is unknown", cards.LOOK, [
                f"{kind.replace('_', ' ')}: Robinhood failed mid-request ({cards.plain(str(error))[:160]}).",
                "It is watched by its reference: adopted if it appears, called never placed if Robinhood's own "
                f"order list has not shown it for {self.config.unknown_order_seconds} seconds. Nothing new is "
                "placed meanwhile."], look_at="a live order Robinhood may or may not have taken")
            self._hold({"decision": decision, "order_id": None, "ref": error.client_reference, "kind": kind,
                        "symbol": order.symbol, "placed": self.clock(), "extra": extra or {}})
            return None
        except BrokerError as error:
            self.gate.cancel(decision)
            self.ledger.append("broker_refused", kind=kind, symbol=order.symbol, error=str(error),
                               body=getattr(error, "body", ""))
            self._card(f"Robinhood refused a live {order.symbol} order", cards.LOOK,
                       [f"{kind.replace('_', ' ')}: {cards.plain(str(error))}"], look_at="what the broker refused")
            return None
        self.ledger.append("order", kind=kind, symbol=order.symbol,
                           quantity=getattr(order, "quantity", None) or getattr(order, "contracts", None),
                           style=order.execution.style, bound=order.execution.price_bound,
                           order_id=receipt.broker_order_id, ref=receipt.client_order_id,
                           review=getattr(self.broker, "last_review", None) and
                           (self.broker.last_review or {}).get("order_checks"),
                           **{k: v for k, v in (extra or {}).items() if k != "ref"})
        working = {"decision": decision, "order_id": receipt.broker_order_id, "kind": kind,
                   "symbol": order.symbol, "placed": self.clock(), "extra": extra or {}}
        if not wait:
            self._hold(working)
            return {"order_id": receipt.broker_order_id}
        wait_for = timedelta(seconds=self.config.fill_wait_seconds)
        deadline, cancelled = self.clock() + wait_for, False
        while True:
            done = self._settle(working)
            if done is not None:
                return done
            if self.clock() >= deadline:
                if cancelled:
                    # a cancel that has not landed: settle it later, never forget it
                    self._hold(working)
                    self.ledger.append("still_working", order_id=working["order_id"], kind=kind)
                    return None
                self._cancel(working)   # accepted means "requested", not "done" (spike 2b)
                cancelled, deadline = True, self.clock() + wait_for
            self.config_sleep()

    def config_sleep(self) -> None:   # overridden in tests
        import time

        time.sleep(2)

    def _hold(self, working: dict) -> None:
        """The one working order, in memory and in the state file, so a
        restarted process finds it (``_stray``) instead of forgetting it."""
        self._working = working
        self.e["working"] = {"order_id": working["order_id"], "ref": working.get("ref"), "kind": working["kind"],
                             "symbol": working["symbol"], "placed": working["placed"].isoformat(),
                             "pid": (working.get("extra") or {}).get("pid"),
                             # what a restarted process needs to book a fill it finds (ruling 2026-12-02)
                             "extra": json.loads(json.dumps(working.get("extra") or {}, default=str))}
        self._save()

    def _release(self) -> None:
        self._working = None
        self.e.pop("working", None)
        self._save()

    def _cancel(self, working: dict) -> None:
        if working.get("order_id") is None:
            return   # not found yet: there is nothing to cancel until it is
        try:
            self.broker.cancel_order(working["order_id"])
        except BrokerError as error:
            self.ledger.append("cancel_failed", order_id=working["order_id"], error=str(error))

    def _settle(self, working: dict) -> Optional[dict]:
        if working.get("order_id") is None:
            # the place call's outcome was unknown: find it by its reference
            try:
                found = self.broker.get_order_by_client_reference(working["ref"])
            except BrokerError as error:
                self.ledger.append("poll_failed", client_ref=working["ref"], error=str(error))
                return None
            if found is None:
                if (self.clock() - working["placed"]).total_seconds() < self.config.unknown_order_seconds:
                    return None
                # absent from Robinhood's own order list for the whole window: never placed
                self.gate.cancel(working["decision"])
                result = {"order_id": None, "status": "not_placed", "filled": ZERO, "price": ZERO, "fees": ZERO}
                self.ledger.append("not_placed", kind=working["kind"], symbol=working["symbol"],
                                   client_ref=working["ref"],
                                   **{k: v for k, v in working.get("extra", {}).items() if k != "ref"})
                self._save()
                return result
            working["order_id"] = found.broker_order_id
            self.ledger.append("order_found", kind=working["kind"], symbol=working["symbol"], client_ref=working["ref"],
                               order_id=found.broker_order_id)
            self._hold(working)
        try:
            status = self.broker.get_order(working["order_id"])
        except BrokerError as error:
            self.ledger.append("poll_failed", order_id=working["order_id"], error=str(error))
            return None
        if not status.is_terminal:
            return None
        filled, price = status.filled_quantity, status.filled_avg_price
        order = working["decision"].order
        option = isinstance(order, (OptionBuyToOpenOrder, OptionSellToCloseOrder))
        fees, raw = ZERO, None
        try:
            rows = (self.reader.option_orders if option else self.reader.equity_orders)(order_id=working["order_id"])
            raw = rows[0] if rows else None
            fees = _order_fees(raw) if raw else ZERO
        except Exception:  # noqa: BLE001 - fees are reported, never guessed
            pass
        if option and raw is not None:
            # the first live option orders: the venue's own record, kept whole
            self.ledger.append("option_order_raw", order_id=working["order_id"], kind=working["kind"], raw=raw)
        if option and filled > 0 and price is not None:
            price = self._option_price(order, price)
        if filled > 0 and price is not None:
            self.gate.record_fill(working["decision"], price, filled_units=filled)
            side = "buy" if isinstance(order, (EquityBuyOrder, OptionBuyToOpenOrder)) else "sell"
            self._expect(side, filled * price * (order.multiplier if option else 1), fees)
        else:
            self.gate.cancel(working["decision"])
        result = {"order_id": working["order_id"], "status": status.status, "filled": filled,
                  "price": price or ZERO, "fees": fees}
        self.ledger.append("settled", kind=working["kind"], symbol=working["symbol"], **result,
                           **working.get("extra", {}))
        self._save()
        return result

    def _option_price(self, order, price: Decimal) -> Decimal:
        """An option fill's price PER SHARE (the quote's unit). A buy cannot
        fill above its limit, so a price above it that is the limit's unit
        times the multiplier was reported per contract: it is converted and
        the conversion is recorded (the first live option orders, 2026-11-09)."""
        limit, multiplier = order.execution.price_bound, Decimal(order.multiplier)
        buy = isinstance(order, OptionBuyToOpenOrder)
        if (buy and price > limit * Decimal("1.01") and price / multiplier <= limit * Decimal("1.01")) or (
                not buy and price > limit * 50 and price / multiplier <= limit * 5):
            self.ledger.append("option_price_unit", symbol=order.symbol, reported=price,
                               per_share=price / multiplier, limit=limit)
            return price / multiplier
        return price

    # -- mirroring (item 5c) -------------------------------------------------------------

    def _paper_events(self) -> list[dict]:
        if not self.paper_ledger.exists():
            return []
        with open(self.paper_ledger, "r", encoding="utf-8") as handle:
            lines = handle.readlines()
        start = int(self.e.get("paper_offset", 0))
        self.e["paper_offset"] = len(lines)
        return [json.loads(line) for line in lines[start:] if line.strip()]

    def _paper_length(self) -> int:
        if not self.paper_ledger.exists():
            return 0
        with open(self.paper_ledger, "r", encoding="utf-8") as handle:
            return sum(1 for _ in handle)

    def _mirror(self, snap: Snapshot) -> None:
        self._check_unwatched(snap)
        plans = self.e.setdefault("plans", {})
        for event in self._paper_events():
            kind, pid = event.get("event"), event.get("pid")
            if kind == "position_opened" and pid:
                # an option's stop and target are UNDERLYING prices in the paper
                # engine (anchor mid at the stated distances): kept as levels
                plans[pid] = {k: event.get(k) for k in ("symbol", "instrument", "stop_pct", "target_pct", "horizon",
                                                        "tag", "leverage", "occ", "multiplier", "confidence",
                                                        "stop", "target", "anchor_mid", "expiry")}
            elif kind == "settled" and event.get("side") == "buy" and event.get("reason") == "entry" \
                    and pid in plans and _d(event.get("filled_qty")) > 0:
                self._queue.append({"pid": pid, "at": self.clock().isoformat(), "paper_price": event.get("avg_price"),
                                    "paper_qty": event.get("filled_qty"), "multiplier": event.get("multiplier") or 1})
            elif kind == "position_closed" and pid:
                if pid in self.e["positions"]:
                    self.e["positions"][pid]["paper_closed"] = event.get("reason") or "closed"
                elif not any(q["pid"] == pid for q in self._queue):
                    plans.pop(pid, None)
        self._save()
        if self._working is not None:
            done = self._settle(self._working)
            if done is None:
                if (self.clock() - self._working["placed"]).total_seconds() >= self.config.fill_wait_seconds \
                        and not self._working.get("cancel_requested"):
                    self._working["cancel_requested"] = True
                    self._cancel(self._working)
                return
            self._after_fill(self._working, done)
            self._release()
        if not self._regular_hours():
            # No new live order outside regular hours (ruling 2026-12-02): on 11-17 the
            # stop check read XLE's after-hours bid at 16:00-16:04 ET and a sell left
            # working filled at the next open. Settling above runs on; stops, targets
            # and every other exit are checked again on regular-session quotes.
            return
        if self._exit_one(snap):
            return
        if self._path_tests(snap):
            return
        self._enter_one(snap)
        if self._working is None and self._option_round_trip_due(snap):
            self._option_round_trip(snap)
        self._option_round_trip_overdue()

    # -- the live option round trip (temporary option ruling 2026-11-09, item 3) ---------

    # -- the one-time live path tests (human ruling 2026-11-10, sweep item 1) -------------

    PATH_TESTS = ("t1", "t4", "t2", "t3")
    PATH_LABELS = {"t1": "T1 whole-share limit buy: placed, found, cancelled",
                   "t4": "T4 option limit buy: placed, found, cancelled",
                   "t2": "T2 whole share out on its stop, cancelled and re-priced",
                   "t3": "T3 fraction out on its target"}

    def _path_tests_pending(self) -> bool:
        return (self.config.path_tests_enabled and not self.dry
                and self.e.get("path_tests", {}).get("result") not in ("passed", "failed"))

    def _path_tests(self, snap: Snapshot) -> bool:
        """One step of the sequence; True while it holds the tick. T1 and T4
        run inside one tick each; T2 and T3 enter and exit through the
        mirror's own entry and exit paths over the next ticks."""
        if not self._path_tests_pending():
            return False
        st = self.e.setdefault("path_tests", {})
        local, today = self.clock().astimezone(NY), self._today()
        if not self.calendar.is_session(today) or local.time() < _clock_time(self.config.path_tests_start):
            return False
        if self._working is not None:
            return True
        if local >= self._cut(self.config.path_tests_end):
            if st.get("late_noted") != today.isoformat():
                st["late_noted"] = today.isoformat()
                self.ledger.append("path_tests_pending", done={n: (st.get(n) or {}).get("status") for n in self.PATH_TESTS})
                self._card("the live path tests did not finish today", cards.LOOK, [
                    f"By {self._cut(self.config.path_tests_end):%H:%M} ET: " + "; ".join(
                        f"{self.PATH_LABELS[n]}: {(st.get(n) or {}).get('status') or 'not run'}" for n in self.PATH_TESTS),
                    "New live entries and the option round trip wait for them; they continue at the next session."],
                    look_at="the live path tests")
                self._save()
            return False
        held = [pid for pid in self.e.get("positions", {}) if pid.startswith("path-")]
        if held:
            name = held[0][len("path-"):]
            record = st.get(name) or {}
            started = datetime.fromisoformat(record.get("started_at") or record.get("at") or self.clock().isoformat())
            if (self.clock() - started).total_seconds() > self.config.path_test_exit_minutes * 60:
                self._path_failed(name, f"its position was not closed in {self.config.path_test_exit_minutes} "
                                        "minutes (the exit keeps trying)")
            return True
        for name in self.PATH_TESTS:
            status = (st.get(name) or {}).get("status")
            if status == "running":
                # no working order and no position left: a restart interrupted it (_stray cancelled it)
                self._path_failed(name, "it was interrupted (a restart); the earlier run's order was settled at "
                                        "the restart")
                return True
            if status is None:
                getattr(self, f"_path_{name}")(snap, st)
                self._save()
                return True
        st["result"] = "passed"
        self.ledger.append("path_tests", passed=True, tests={n: st[n] for n in self.PATH_TESTS})
        self._card("the live path tests passed", cards.GOOD,
                   [f"{self.PATH_LABELS[n]}: passed." for n in self.PATH_TESTS] +
                   ["New live entries and the option round trip go ahead."])
        self._save()
        return False

    def _path_ref(self, name: str) -> str:
        return f"mirror-path-{name}-{self._today().isoformat()}"

    def _path_started(self, name: str, **record) -> None:
        self.e["path_tests"][name] = {"status": "running", "started_at": self.clock().isoformat(), **record}

    def _path_row(self, name: str) -> dict:
        """A path test's state as ledger fields. The ledger stamps ``at`` (the
        write time) itself; a state written before 2026-11-13 kept the start
        time under ``at``, carried here as ``started_at``."""
        row = dict(self.e["path_tests"].get(name) or {})
        legacy = row.pop("at", None)
        row.setdefault("started_at", legacy)
        return row

    def _path_passed(self, name: str, **record) -> None:
        st = self.e["path_tests"]
        st[name] = {**(st.get(name) or {}), **record, "status": "passed", "done_at": self.clock().isoformat()}
        self.e.get("plans", {}).pop(f"path-{name}", None)
        self.ledger.append("path_test", test=name, passed=True, **self._path_row(name))
        self._card(f"live path test passed: {self.PATH_LABELS[name]}", cards.GOOD,
                   [", ".join(f"{k} {v}" for k, v in record.items())])
        self._save()

    def _path_failed(self, name: str, why: str, **record) -> None:
        """Any failure halts new live entries (the HALT marker; a human's
        ``lab resume`` lifts it); exits keep running."""
        st = self.e["path_tests"]
        st[name] = {**(st.get(name) or {}), **record, "status": "failed", "why": why}
        st["result"] = "failed"
        if self.halt_path is not None and not self.halt_path.exists():
            self.halt_path.write_text(f"live path test {name} failed at {self.clock().isoformat(timespec='seconds')}: "
                                      f"{why} (written by the live mirror)\n", encoding="utf-8")
        self.ledger.append("path_test", test=name, passed=False, **self._path_row(name))
        self._card(f"a live path test failed: {self.PATH_LABELS[name]}", cards.ACTION,
                   [why, "New live entries are halted (HALT marker); exits keep running."],
                   detail=json.dumps(st[name], default=str),
                   what_to_do=cards._ask("Show me the failed live path test and what the account holds."))
        self._save()

    def _path_place_find_cancel(self, name: str, order) -> None:
        """T1 / T4: placed far from the market, found by the adapter's own
        lookup (instrument, side, size, time), cancelled, confirmed cancelled."""
        self._path_started(name, symbol=order.symbol, limit=str(order.execution.price_bound))
        decision = self.gate.submit(order)
        if not decision.is_approved:
            return self._path_failed(name, f"the gate refused it: {decision.message}")
        try:
            receipt = self.broker.submit_order(decision, client_reference=self._path_ref(name))
        except OrderOutcomeUnknown as error:
            self._hold({"decision": decision, "order_id": None, "ref": error.client_reference, "kind": "path_test",
                        "symbol": order.symbol, "placed": self.clock(), "extra": {"pid": f"path-{name}"}})
            return self._path_failed(name, f"Robinhood's answer was lost ({error}); the order is watched by its "
                                           "reference")
        except BrokerError as error:
            self.gate.cancel(decision)
            return self._path_failed(name, f"Robinhood refused it: {error}")
        working = {"decision": decision, "order_id": receipt.broker_order_id, "kind": "path_test",
                   "symbol": order.symbol, "placed": self.clock(), "extra": {"pid": f"path-{name}"}}
        self._hold(working)
        self.ledger.append("order", kind="path_test", test=name, symbol=order.symbol, order_id=receipt.broker_order_id,
                           ref=receipt.client_order_id, bound=order.execution.price_bound)
        found = None
        for _ in range(4):
            found = self.broker.get_order_by_client_reference(receipt.client_order_id)
            if found is not None:
                break
            self.config_sleep()
        opened = self.broker.get_order(receipt.broker_order_id)
        self._cancel(working)
        done = None
        for _ in range(15):
            done = self._settle(working)
            if done is not None:
                break
            self.config_sleep()
        if done is None:
            return self._path_failed(name, "the cancel did not land in 30 seconds; the order stays watched")
        self._release()
        record = {"order_id": receipt.broker_order_id, "status_when_open": opened.status,
                  "found_by_lookup": found is not None and found.broker_order_id == receipt.broker_order_id,
                  "final": done["status"], "filled": str(done["filled"])}
        if done["filled"] > 0:
            return self._path_failed(name, "it FILLED, which a limit that far from the market should not: the "
                                           "holding is left for a human (the untracked-holding check cards it)", **record)
        if not record["found_by_lookup"]:
            return self._path_failed(name, "placed and cancelled, but the lookup by instrument, side, size and "
                                           "time did not find it", **record)
        if str(done["status"]).lower() not in ("cancelled", "canceled"):
            return self._path_failed(name, f"it ended {done['status']}, not cancelled", **record)
        self._path_passed(name, **record)

    def _path_t1(self, snap: Snapshot, st: dict) -> None:
        bid, _, _ = self._quote(self.config.path_test_symbol)
        if bid <= 0:
            return            # no quote yet: the next tick
        limit = max(CENTS, (bid / 2).quantize(CENTS, ROUND_DOWN))
        self._path_place_find_cancel("t1", EquityBuyOrder(
            symbol=self.config.path_test_symbol, quantity=Decimal(1), sleeve=SLEEVE,
            execution=LimitExecution(limit_price=limit)))

    def _path_t4(self, snap: Snapshot, st: dict) -> None:
        budget = (snap.tradeable_equity * self.config.risk_fraction).quantize(CENTS, ROUND_DOWN)
        pick = self._cheap_contract(budget)
        if pick is None:
            return            # no contract qualifies yet: the next tick (the late card if never)
        row, _, _ = pick
        underlying, right = str(row["chain_symbol"]).upper(), str(row["type"])
        expiration, strike = date.fromisoformat(row["expiration_date"]), _d(row["strike_price"])
        self._path_place_find_cancel("t4", OptionBuyToOpenOrder(
            symbol=_occ(underlying, expiration, right, strike), underlying=underlying, right=right,
            expiration=expiration, strike=strike, contracts=1, execution=LimitExecution(limit_price=CENTS)))

    def _path_t2(self, snap: Snapshot, st: dict) -> None:
        """One whole share bought at the ask; its stop sits above the bid, so
        the mirror's own exit fires at once - first above the market (it does
        not fill, is cancelled), then re-priced at the bid."""
        symbol = self.config.path_test_symbol
        _, ask, _ = self._quote(symbol)
        if ask <= 0:
            return
        self._path_entry("t2", symbol, Decimal(1), LimitExecution(limit_price=ask.quantize(CENTS, ROUND_UP)),
                         stop_pct="-1", target_pct="100")

    def _path_t3(self, snap: Snapshot, st: dict) -> None:
        """A fraction bought at the market; its target sits below the bid, so
        the mirror's own exit sells it as a fractional market order."""
        symbol = self.config.path_test_fraction_symbol
        _, ask, _ = self._quote(symbol)
        if ask <= 0:
            return
        self._path_entry("t3", symbol, self.config.path_test_fraction,
                         MarketBuyExecution(justification=MARKET_BUY_WHY,
                                            max_price=(ask * Decimal("1.05")).quantize(CENTS, ROUND_UP)),
                         stop_pct="50", target_pct="-1")

    def _path_entry(self, name: str, symbol: str, quantity: Decimal, execution, *, stop_pct: str,
                    target_pct: str) -> None:
        pid = f"path-{name}"
        self.e.setdefault("plans", {})[pid] = {"symbol": symbol, "instrument": "stock", "horizon": "intraday",
                                               "stop_pct": stop_pct, "target_pct": target_pct}
        self._path_started(name, symbol=symbol, quantity=str(quantity), cancelled_attempts=0)
        sent = self._send(EquityBuyOrder(symbol=symbol, quantity=quantity, sleeve=SLEEVE, execution=execution),
                          "entry", extra={"pid": pid, "ref": self._path_ref(name), "copy": "stock"})
        if sent is None and self._working is None:
            self._path_failed(name, "its entry was refused (the card before this one says why)")

    def _path_after_fill(self, working: dict, done: dict) -> None:
        """T2 / T3 bookkeeping, from ``_after_fill``."""
        pid = working["extra"].get("pid") or ""
        name = pid[len("path-"):]
        st = self.e.get("path_tests", {})
        if working["kind"] == "entry":
            if done["filled"] <= 0:
                self._path_failed(name, f"its entry did not fill ({done['status']})")
            elif name == "t2" and pid in self.e["positions"]:
                self.e["positions"][pid]["path_reprice"] = True
        elif working["kind"] == "exit":
            if done["filled"] <= 0:
                st.setdefault(name, {})["cancelled_attempts"] = int(st.get(name, {}).get("cancelled_attempts", 0)) + 1
                self.ledger.append("path_test_step", test=name, step="exit not filled, cancelled; re-priced next",
                                   status=done["status"])
            elif pid not in self.e["positions"]:
                attempts = int(st.get(name, {}).get("cancelled_attempts", 0))
                if name == "t2" and attempts < 1:
                    self._path_failed(name, "the first exit filled above the market, so the cancel and re-price "
                                            "were not exercised", sold_at=str(done["price"]))
                else:
                    self._path_passed(name, sold=str(done["filled"]), price=str(done["price"]),
                                      cancelled_attempts=attempts, why=working["extra"].get("why"))

    def grant_lost(self, error: Exception) -> None:
        """The OAuth refresh was refused: the single grant is gone. New entries
        halt by the operator's HALT marker (a human's ``lab resume`` lifts it
        after re-consenting); one red card says what is held, since nothing,
        exits included, can trade until the grant is back."""
        first = self.halt_path is not None and not self.halt_path.exists()
        if first:
            self.halt_path.write_text(f"Robinhood OAuth grant refused at {self.clock().isoformat(timespec='seconds')}: "
                                      f"{error} (written by the live mirror)\n", encoding="utf-8")
        if self.e.get("grant_lost_noted") == self._today().isoformat() and not first:
            return
        self.e["grant_lost_noted"] = self._today().isoformat()
        held = sorted({p.get("symbol", pid) for pid, p in (self.e.get("positions") or {}).items()})
        self.ledger.append("grant_lost", error=str(error), held=held, halt_written=first)
        self._card("the Robinhood sign-in was refused", cards.ACTION, [
            "The OAuth refresh was refused, so the live mirror can neither read nor trade the account.",
            ("Held, and NOT protected by the mirror's stops until it is back: " + ", ".join(held)) if held
            else "Nothing is held.",
            "New entries are halted (HALT marker); exits resume as soon as the grant works again."],
            what_to_do=cards._ask("Re-consent the Robinhood Agentic grant on the droplet, then resume the live mirror."))
        self._save()

    def _retry_option_round_trip(self) -> None:
        """The operator's ``python -m lab retry-option-round-trip`` marker: a
        round trip that is not passed starts over with its full attempts at
        this session. One still held or working is left to finish."""
        marker = self.halt_path.with_name(RETRY_OPTION_RT) if self.halt_path is not None else None
        if marker is None or not marker.exists():
            return
        reason = marker.read_text(encoding="utf-8").strip()
        was = self.e.get("option_round_trip")
        if OPTION_RT_PID in self.e.get("positions", {}) or self._working is not None:
            self.ledger.append("option_round_trip_retry", applied=False, was=was, reason=reason,
                               why="a round-trip position or a working order is still open; retried next session")
            return
        if was != "passed":
            for key in ("option_round_trip", "option_rt_attempts", "option_rt_none_noted", "option_rt_overdue_noted"):
                self.e.pop(key, None)
            self.e.get("plans", {}).pop(OPTION_RT_PID, None)
        self.ledger.append("option_round_trip_retry", applied=was != "passed", was=was, reason=reason)
        if not self.dry:
            marker.unlink()
        self._save()

    def _option_round_trip_due(self, snap: Snapshot) -> bool:
        if not self.config.option_round_trip_enabled or \
                self.e.get("option_round_trip") in ("passed", "failed", "dry"):
            return False
        if OPTION_RT_PID in self.e.get("positions", {}) or self._entries_blocked(snap):
            return False
        local = self.clock().astimezone(NY)
        start = _clock_time(self.config.option_round_trip_window[0])
        return start <= local.time() and local <= self._cut(self.config.option_round_trip_window[1])

    def _option_round_trip(self, snap: Snapshot) -> None:
        """Buy one cheap, liquid call that fits the premium cap through the
        gate; the next tick sells it through the native exit path. Native
        option copies wait for it to pass."""
        attempts, today = int(self.e.get("option_rt_attempts", 0)), self._today().isoformat()
        if attempts >= self.config.option_round_trip_attempts:
            self.e["option_round_trip"] = "failed"
            self.ledger.append("option_round_trip", passed=False, attempts=attempts)
            self._card("the live option round trip failed", cards.ACTION,
                       [f"{attempts} attempts to buy one cheap {self.config.option_round_trip_symbol} call did not "
                        "complete (unfilled or refused; the ledger has each one).",
                        "Native option copies stay off; calls that do not fit follow the proxy rule."],
                       what_to_do=cards._ask("Show me the live option round trip's attempts and the account."))
            self._save()
            return
        budget = (snap.tradeable_equity * self.config.risk_fraction).quantize(CENTS, ROUND_DOWN)
        pick = self._cheap_contract(budget)
        if pick is None:
            if self.e.get("option_rt_none_noted") != today:
                self.e["option_rt_none_noted"] = today
                self.ledger.append("option_round_trip_no_contract", budget=budget)
                self._save()
            return
        row, quote, limit = pick
        underlying, right = str(row["chain_symbol"]).upper(), str(row["type"])
        expiration, strike = date.fromisoformat(row["expiration_date"]), _d(row["strike_price"])
        occ = _occ(underlying, expiration, right, strike)
        order = OptionBuyToOpenOrder(symbol=occ, underlying=underlying, right=right, expiration=expiration,
                                     strike=strike, contracts=1, execution=LimitExecution(limit_price=limit))
        meta = {"copy": "native", "option_id": str(row["id"]), "multiplier": 100,
                "min_ticks": row.get("min_ticks") or {}, "underlying": underlying, "expiry": expiration.isoformat(),
                "stop": "0", "target": "0", "paper_closed": "the option round trip's sell",
                "quote_bid": str(_d(quote.get("bid_price"))), "quote_ask": str(_d(quote.get("ask_price")))}
        self.e.setdefault("plans", {})[OPTION_RT_PID] = {"symbol": underlying, "instrument": right, "occ": occ,
                                                          "horizon": "intraday", "multiplier": 100}
        if self.dry:
            self.e["option_round_trip"] = "dry"
            self.ledger.append("would_option_round_trip", occ=occ, limit=limit, budget=budget,
                               bid=meta["quote_bid"], ask=meta["quote_ask"],
                               open_interest=quote.get("open_interest"), delta=quote.get("delta"))
            self._save()
            return
        self.e["option_rt_attempts"] = attempts + 1
        self.ledger.append("option_round_trip_start", occ=occ, limit=limit, attempt=attempts + 1,
                           bid=meta["quote_bid"], ask=meta["quote_ask"], open_interest=quote.get("open_interest"))
        self._save()
        self._send(order, "entry", extra={"pid": OPTION_RT_PID, "ref": f"mirror-option-rt-{today}-{attempts + 1}",
                                          **meta})

    def _option_round_trip_overdue(self) -> None:
        """No silent gap: a session whose round-trip window closes without the
        round trip done is carded once (no contract qualified, or the buy did
        not fill); it tries again at the next session."""
        if not self.config.option_round_trip_enabled or \
                self.e.get("option_round_trip") in ("passed", "failed", "dry"):
            return
        if OPTION_RT_PID in self.e.get("positions", {}) or self._working is not None:
            return   # bought and selling: it finishes on its own
        local, today = self.clock().astimezone(NY), self._today().isoformat()
        if not self.calendar.is_session(self._today()) or local <= self._cut(self.config.option_round_trip_window[1]):
            return
        if self.e.get("option_rt_overdue_noted") == today:
            return
        self.e["option_rt_overdue_noted"] = today
        no_contract = self.e.get("option_rt_none_noted") == today
        attempts = int(self.e.get("option_rt_attempts", 0))
        self.ledger.append("option_round_trip_pending", attempts=attempts, no_contract=no_contract)
        why = (f"no {self.config.option_round_trip_symbol} call qualified (a spread of "
               f"{self.config.option_round_trip_max_spread} or less, open interest 500 or more, one contract "
               f"inside the premium cap)" if no_contract and attempts == 0
               else f"{attempts} of {self.config.option_round_trip_attempts} attempts so far did not complete")
        self._card("the live option round trip did not run today", cards.LOOK,
                   [f"By {self._cut(self.config.option_round_trip_window[1]):%H:%M} ET: {why}.",
                    "It tries again at the next session from "
                    f"{self.config.option_round_trip_window[0]} ET; native option copies wait for it."],
                   look_at="the live option round trip")
        self._save()

    def _cheap_contract(self, budget: Decimal):
        """The round trip's contract: a call on the round-trip symbol at the
        nearest expiry after today, struck above the market, with a bid, a
        spread at most ``option_round_trip_max_spread``, open interest of at
        least 500, a premium of at least 5 cents and one contract inside the
        premium cap; the dearest such (the nearest the money, the most liquid)."""
        symbol = self.config.option_round_trip_symbol
        _, spot, _ = self._quote(symbol)
        if spot <= 0:
            return None
        day = self._today()
        for _ in range(7):
            day += timedelta(days=1)
            if day.weekday() >= 5:
                continue
            rows = [r for r in self.reader.option_instruments(symbol, day, "call")
                    if spot < _d(r.get("strike_price")) <= spot * Decimal("1.05")]
            if not rows:
                continue
            quotes = self.reader.option_quotes([str(r["id"]) for r in rows])
            best = None
            for row in rows:
                quote = quotes.get(str(row["id"]), {})
                bid, ask = _d(quote.get("bid_price")), _d(quote.get("ask_price"))
                if bid <= 0 or ask < bid or ask - bid > self.config.option_round_trip_max_spread:
                    continue
                if quote.get("open_interest") is not None and int(quote["open_interest"]) < 500:
                    continue
                tick = option_tick(row, ask)
                limit = (ask / tick).to_integral_value(rounding=ROUND_UP) * tick
                if limit < Decimal("0.05") or limit * 100 > budget:
                    continue
                if best is None or limit > best[2]:
                    best = (row, quote, limit)
            if best is not None:
                return best
        return None

    def _option_round_trip_done(self, held: dict, done: dict) -> None:
        buy, sell = _d(held.get("entry_price")), done["price"]
        contracts = done["filled"]
        fees = _d(held.get("entry_fees")) + done["fees"]
        net = (sell - buy) * contracts * 100 - fees
        bid, ask = _d(held.get("quote_bid")), _d(held.get("quote_ask"))
        mid = (bid + ask) / 2 if bid > 0 and ask > 0 else ZERO
        record = {"occ": held.get("symbol"), "contracts": contracts, "buy": buy, "sell": sell, "fees": fees,
                  "net": net, "quote_bid": bid, "quote_ask": ask, "passed": True,
                  "buy_vs_mid": (buy - mid) if mid else None}
        self.e["option_round_trip"] = "passed"
        self.ledger.append("option_round_trip", **record)
        self._card("live option round trip passed", cards.GOOD, [
            f"Bought and sold {contracts} {held.get('symbol')} through the gate: in at {buy}, out at {sell} a share "
            f"of premium; {cards.usd(float(net), signed=True)} after {_fees(fees)}.",
            f"Quote at entry {bid} x {ask}.",
            "Native option copies are on: a paper option whose contract fits the 2% premium cap is now copied as "
            "the option itself."])
        self._save()

    def _after_fill(self, working: dict, done: dict) -> None:
        extra, pid = working["extra"], working["extra"].get("pid")
        if working["kind"] == "entry" and done["filled"] > 0:
            plan = self.e["plans"].get(pid, {})
            price, copy = done["price"], extra.get("copy", "stock")
            multiplier = int(extra.get("multiplier") or 1)
            if copy in ("native", "proxy"):
                # the paper option's own UNDERLYING levels (0 = none: the paper close and the backstops exit it)
                stop, target = _d(extra.get("stop")), _d(extra.get("target"))
            elif copy == "inverse":
                # the put's underlying levels translated to the fund's fill (ruling 2026-12-02, later, item 4)
                stop = (price * (1 - _d(extra.get("stop_fraction")))).quantize(CENTS, ROUND_UP)
                target = (price * (1 + _d(extra.get("target_fraction")))).quantize(CENTS, ROUND_DOWN)
            else:
                stop = (price * (1 - _d(plan.get("stop_pct")) / 100)).quantize(CENTS)
                target = (price * (1 + _d(plan.get("target_pct")) / 100)).quantize(CENTS)
            position = {"symbol": working["symbol"], "quantity": str(done["filled"]), "entry_price": str(price),
                        "stop": str(stop), "target": str(target), "horizon": plan.get("horizon"),
                        "opened": self._today().isoformat(), "copy": copy, "entry_fees": str(done["fees"]),
                        "cost": str(done["filled"] * price * multiplier)}
            if copy in ("native", "proxy", "inverse"):
                position.update(instrument=plan.get("instrument"), underlying=extra.get("underlying"),
                                paper_occ=plan.get("occ"), expiry=extra.get("expiry"))
            if copy == "inverse":
                position.update(underlying_stop=extra.get("underlying_stop"),
                                underlying_target=extra.get("underlying_target"))
            if copy == "native":
                position.update(option_id=extra.get("option_id"), multiplier=multiplier,
                                min_ticks=extra.get("min_ticks") or {}, quote_bid=extra.get("quote_bid"),
                                quote_ask=extra.get("quote_ask"))
            if extra.get("paper_closed"):
                position["paper_closed"] = extra["paper_closed"]
            self.e["positions"][pid] = position
            self.e.setdefault("copies_today", []).append({"pid": pid, "copy": copy, "symbol": working["symbol"]})
            unit = "a contract" if copy == "native" else "a share"
            what = {"native": "the paper option itself",
                    "proxy": f"a proxy for the paper's {plan.get('occ')} call (the option does not fit the premium cap)",
                    "inverse": (f"a 1x inverse stand-in for the paper's {plan.get('occ')} put (the option does not "
                                f"fit the premium cap)"),
                    "stock": "the paper AI trader"}[copy]
            levels = (f"stop {stop}, target {target} (the put's {extra.get('underlying')} stop "
                      f"{extra.get('underlying_stop')} and target {extra.get('underlying_target')}, translated)"
                      if copy == "inverse" else
                      f"underlying stop {stop}, target {target}" if copy in ("native", "proxy") and stop > 0
                      else "exits with the paper option" if copy == "native" else f"stop {stop}, target {target}")
            self._card(f"bought {working['symbol']}", cards.GOOD, [
                f"Mirrored {what}: {done['filled']} {working['symbol']} at {price} {unit}"
                f"{' of premium a share' if copy == 'native' else ''} "
                f"({cards.usd(float(done['filled'] * price * multiplier))}).",
                f"{levels[0].upper() + levels[1:]}, horizon {plan.get('horizon')}; {_fees(done['fees'])}."])
        elif working["kind"] == "exit" and done["filled"] > 0:
            held = self.e["positions"].pop(pid, None) or {}
            multiplier = int(held.get("multiplier") or 1)
            pnl = done["filled"] * (done["price"] - _d(held.get("entry_price"))) * multiplier - done["fees"]
            closed = {"pid": pid, "pnl": str(pnl), "fees": str(done["fees"]), "copy": held.get("copy", "stock"),
                      "symbol": working["symbol"], "cost": held.get("cost"), "paper_occ": held.get("paper_occ")}
            self.e.setdefault("closed_today", []).append(closed)
            self._card(f"sold {working['symbol']}", cards.GOOD, [
                f"Closed {done['filled']} {working['symbol']} at {done['price']} a share ({extra.get('why')}).",
                f"Result {cards.usd(float(pnl), signed=True)} after {_fees(done['fees'])}."])
            if pid == OPTION_RT_PID:
                self._option_round_trip_done(held, done)
        elif str(pid).startswith("path-") and done["filled"] == 0:
            pass               # the path test reports it (below)
        elif done["status"] == "not_placed":
            self._card(f"a live {working['symbol']} order was never placed", cards.LOOK,
                       [f"{working['kind']}: Robinhood's order list never showed it in "
                        f"{self.config.unknown_order_seconds} seconds; its reservation is released."],
                       look_at="a live order that Robinhood never took")
        elif done["filled"] == 0:
            self._card(f"a live {working['symbol']} order did not fill", cards.LOOK,
                       [f"{working['kind']}: {done['status']} after {self.config.fill_wait_seconds} seconds."],
                       look_at="an unfilled live order")
        if str(pid).startswith("path-"):
            self._path_after_fill(working, done)
        self._save()

    def _quote(self, symbol: str) -> tuple[Decimal, Decimal, Decimal]:
        quote = self.reader.quotes([symbol]).get(symbol.upper(), {})
        return _d(quote.get("bid_price")), _d(quote.get("ask_price")), _d(quote.get("last_trade_price"))

    def _exit_one(self, snap: Snapshot) -> bool:
        now_local = self.clock().astimezone(NY)
        marks = {}
        for pid, pos in list(self.e["positions"].items()):
            if pos.get("copy") == "native":
                if self._native_exit(pid, pos, snap, now_local):
                    self._mark(marks)
                    return True
                continue
            symbol, quantity = pos["symbol"], _d(pos["quantity"])
            held = snap.held.get(symbol, ZERO)
            if held <= 0:
                self.e["positions"].pop(pid)
                self.ledger.append("position_gone", pid=pid, symbol=symbol)
                continue
            quantity = min(quantity, held)
            bid, ask, last = self._quote(symbol)
            if bid > 0 and ask >= bid and (ask - bid) / ((ask + bid) / 2) <= Decimal("0.02"):
                marks[(SLEEVE.value, symbol)] = (bid + ask) / 2   # valued at the mid (ruling 2026-11-04)
            trigger = bid if bid > 0 else last          # never the ask (ruling 2026-11-04)
            why = None
            if pos.get("paper_closed"):
                why = f"the paper AI trader closed it ({pos['paper_closed']})"
            elif trigger > 0 and trigger <= _d(pos["stop"]):
                why = f"the live stop {pos['stop']} (bid or last {trigger})"
            elif trigger > 0 and trigger >= _d(pos["target"]):
                why = f"the live target {pos['target']} (bid or last {trigger})"
            elif pos.get("horizon") == "intraday" and self._intraday_due(pos, now_local):
                why = "the intraday close"
            elif self._past_horizon(pos):
                why = "past its horizon"
            if why is None:
                continue
            self._mark(marks)
            whole = quantity == quantity.to_integral_value()
            if bid <= 0 and not whole:
                return False
            execution = (LimitExecution(limit_price=bid.quantize(CENTS, ROUND_DOWN)) if whole and bid > 0 else
                         MarketSellExecution(justification=MARKET_SELL_WHY,
                                             min_price=((bid if bid > 0 else trigger) * Decimal("0.95")).quantize(CENTS, ROUND_DOWN)))
            # Every first exit order sells at the live bid read just above (a limit
            # for whole shares, a market sell with a 5% floor for a fraction). The one
            # exception is path test T2's own position (ruling 2026-11-10): its first
            # try sits above the market so the cancel and the re-price at the bid both
            # run. A flag on any other position is ignored (2026-11-11).
            if pos.pop("path_reprice", False) and pid == "path-t2" and whole and ask > 0:
                execution = LimitExecution(limit_price=(ask * Decimal("1.02")).quantize(CENTS, ROUND_UP))
                self._save()
            order = EquitySellToCloseOrder(symbol=symbol, quantity=quantity, execution=execution, sleeve=SLEEVE)
            if self.dry:
                self.ledger.append("would_exit", pid=pid, symbol=symbol, quantity=quantity, why=why)
                self.e["positions"].pop(pid)
                return True
            self._send(order, "exit", extra={"pid": pid, "why": why})
            return True
        self._mark(marks)
        return False

    def _native_exit(self, pid: str, pos: dict, snap: Snapshot, now_local: datetime) -> bool:
        """A natively copied option: out on the paper close, on the paper's own
        UNDERLYING stop or target (a call's on the bid or last trade, never the
        ask; a put's on the mid of a tight quote, else the last trade), at the
        option's expiry close or past its horizon (backstops: the paper close
        should come first). Sold as a limit at the contract's bid."""
        option_id = pos.get("option_id")
        held = (snap.options or {}).get(option_id, ZERO)
        if held <= 0:
            self.e["positions"].pop(pid)
            self.ledger.append("position_gone", pid=pid, symbol=pos["symbol"])
            return False
        contracts = min(_d(pos["quantity"]), held)
        why = None
        if pos.get("paper_closed"):
            why = f"the paper AI trader closed it ({pos['paper_closed']})"
        stop, target = _d(pos.get("stop")), _d(pos.get("target"))
        if why is None and pos.get("underlying") and (stop > 0 or target > 0):
            bid, ask, last = self._quote(pos["underlying"])
            if pos.get("instrument") == "put":
                tight = bid > 0 and ask >= bid and (ask - bid) / ((ask + bid) / 2) <= Decimal("0.02")
                price = (bid + ask) / 2 if tight else last
                if price > 0 and stop > 0 and price >= stop:
                    why = f"the underlying stop {stop} ({pos['underlying']} at {price})"
                elif price > 0 and target > 0 and price <= target:
                    why = f"the underlying target {target} ({pos['underlying']} at {price})"
            else:
                price = bid if bid > 0 else last
                if price > 0 and stop > 0 and price <= stop:
                    why = f"the underlying stop {stop} ({pos['underlying']} bid or last {price})"
                elif price > 0 and target > 0 and price >= target:
                    why = f"the underlying target {target} ({pos['underlying']} bid or last {price})"
        if why is None and self._option_close_due(pos, now_local):
            why = "the option's expiry close"
        if why is None and pos.get("horizon") == "intraday" and self._intraday_due(pos, now_local):
            why = "the intraday close"
        if why is None and self._past_horizon(pos):
            why = "past its horizon"
        if why is None:
            return False
        quote = self.reader.option_quotes([option_id]).get(option_id, {})
        bid = _d(quote.get("bid_price"))
        if bid <= 0:
            # nothing to sell into; the most it can lose is the premium paid
            noted, today = self.e.setdefault("no_bid_noted", {}), self._today().isoformat()
            if noted.get(pid) != today:
                noted[pid] = today
                self.ledger.append("no_option_bid", pid=pid, symbol=pos["symbol"], why=why)
                self._card(f"no bid to close {pos['symbol']}", cards.LOOK,
                           [f"The live contract is due out ({why}) but has no bid; it is retried every tick.",
                            "The most it can lose is the premium paid."], look_at="a live option with no bid")
                self._save()
            return False
        tick = option_tick({"min_ticks": pos.get("min_ticks") or {}}, bid)
        limit = max(tick, (bid / tick).to_integral_value(rounding=ROUND_DOWN) * tick)
        underlying, expiration, right, strike = occ_parts(pos["symbol"])
        order = OptionSellToCloseOrder(symbol=pos["symbol"], underlying=underlying, right=right,
                                       expiration=expiration, strike=strike, contracts=contracts,
                                       execution=LimitExecution(limit_price=limit))
        if self.dry:
            self.ledger.append("would_exit", pid=pid, symbol=pos["symbol"], quantity=contracts, why=why, limit=limit)
            self.e["positions"].pop(pid)
            return True
        self._send(order, "exit", extra={"pid": pid, "why": why, "option_id": option_id, "quote_bid": str(bid),
                                         "quote_ask": quote.get("ask_price")})
        return True

    def _option_close_due(self, pos: dict, now_local: datetime) -> bool:
        """The paper engine's rule: a same-day contract at the expiry-close
        time on expiry day, any other on the session before expiry."""
        if not pos.get("expiry"):
            return False
        expiry, opened, today = date.fromisoformat(pos["expiry"]), date.fromisoformat(pos["opened"]), self._today()
        close_day = self.calendar.previous_session(expiry) if expiry > opened else expiry
        return today > close_day or (today == close_day and now_local >= self._cut(self.ai.options.expiry_close))

    def _regular_hours(self) -> bool:
        """Inside today's regular session: the exchange calendar's open and
        close (an early close ends it early). A calendar that cannot be read
        (an assumed session) keeps the regular 16:00 close, so exits stay
        watched; with no calendar at all (tests) every weekday is 09:30-16:00."""
        now = self.clock().astimezone(NY)
        regular_open = datetime.combine(now.date(), dtime(9, 30), NY)
        regular_close = datetime.combine(now.date(), dtime(16, 0), NY)
        if self.calendar is None:
            return now.weekday() < 5 and regular_open <= now < regular_close
        session = self.calendar.session(now.date())
        if session is None:
            return False
        close = regular_close if session.assumed else session.close
        return session.open <= now < close

    def _cut(self, hhmm: str) -> datetime:
        """A time configured for a regular 16:00 close, on TODAY's own session
        (15:50 is 12:50 on a 13:00 early close); a closed day has none left."""
        today = self._today()
        session = self.calendar.session(today)
        return session.at(hhmm) if session is not None else datetime.combine(today, dtime.min, NY)

    def _intraday_due(self, pos: dict, now_local: datetime) -> bool:
        """The intraday close, or an intraday position from an EARLIER session
        (a restart, an early close passed by): overdue, out at the first tick."""
        opened = pos.get("opened")
        return now_local >= self._cut(self.ai.intraday_close) or (
            opened is not None and date.fromisoformat(opened) < self._today())

    def _mark(self, marks: dict) -> None:
        if marks and self.gate is not None:
            self.gate.mark_to_market(marks)
            self._save()

    def _past_horizon(self, pos: dict) -> bool:
        sessions = self.ai.horizon_sessions.get(pos.get("horizon") or "", None)
        if not sessions:
            return False
        opened = date.fromisoformat(pos["opened"])
        held = self.calendar.sessions_between(opened + timedelta(days=1), self._today())
        return held > sessions + 1      # the paper close should come first; this is the backstop

    def _entries_blocked(self, snap: Snapshot) -> Optional[str]:
        if self.halt_path is not None and self.halt_path.exists():
            return "halted by an operator (HALT marker)"
        if self._path_tests_pending():
            return "the one-time live path tests have not finished"
        if self.e.get("unwatched"):
            return f"the account holds {', '.join(self.e['unwatched'])}, which the mirror does not track"
        start = _d(self.e.get("starting_equity"))
        if start > 0 and snap.equity <= start * (1 - self.config.kill_fraction):
            if not self.state.kill_switch_tripped:
                self.state.kill_switch_tripped = True
                self.state.tripped_at = self.clock().isoformat()
                self.state.trip_reason = (f"equity {snap.equity} at or below {1 - self.config.kill_fraction:.0%} of "
                                          f"starting equity {start}")
                self.ledger.append("kill_switch_tripped", reason=self.state.trip_reason)
                self._card("the live kill switch tripped", cards.ACTION,
                           [f"Equity {cards.usd(float(snap.equity))} is 12% or more below the starting "
                            f"{cards.usd(float(start))}.", "No new live entries; exits keep running."],
                           what_to_do=cards._ask("Review the live mirror's drawdown before any reset."),
                           urgent=True)   # #urgent whatever the week (ruling 2026-12-02)
                self._save()
            return "the kill switch (12% below starting equity)"
        if self.state.kill_switch_tripped or (self.gate is not None and self.gate.state.kill_switch_tripped):
            return "the kill switch"
        # today's baseline moves with today's deposits and withdrawals
        day_start = _d(self.e.get("day_start_equity")) + self._flows_today()
        if day_start > 0 and snap.equity <= day_start * (1 - self.config.daily_loss_fraction):
            if self.e.get("daily_halt") != self._today().isoformat():
                self.e["daily_halt"] = self._today().isoformat()
                self.ledger.append("daily_loss_limit", equity=snap.equity, day_start=day_start)
                self._card("the live daily loss limit was hit", cards.LOOK,
                           [f"Equity {cards.usd(float(snap.equity))} is 4% or more below the prior session's "
                            f"close of {cards.usd(float(day_start))}.", "No new live entries today; exits keep running."],
                           look_at="the live account's losses today")
                self._save()
            return "the daily loss limit (4%)"
        return None

    def _skip(self, item: dict, plan: dict, why: str) -> None:
        self.e.setdefault("skipped_today", []).append(item["pid"])
        self.e.setdefault("skips_today", []).append({"pid": item["pid"], "symbol": plan.get("symbol"),
                                                     "instrument": plan.get("instrument"), "why": why})
        self.ledger.append("skip", pid=item["pid"], symbol=plan.get("symbol"), instrument=plan.get("instrument"),
                           why=why)
        self._card(f"skipped {plan.get('symbol')}", cards.LOOK,
                   [f"The paper AI trader bought {plan.get('symbol')} ({plan.get('instrument')}); the live account "
                    f"did not: {why}."], look_at="a paper trade the live account did not copy")
        self._save()

    def _enter_one(self, snap: Snapshot) -> None:
        while self._queue:
            item = self._queue.pop(0)
            plan = self.e["plans"].get(item["pid"], {})
            age = (self.clock() - datetime.fromisoformat(item["at"])).total_seconds()
            if age > self.config.max_entry_delay_seconds:
                self._skip(item, plan, f"the copy was {int(age)} seconds late")
                continue
            blocked = self._entries_blocked(snap)
            if blocked:
                self._skip(item, plan, blocked)
                continue
            order, why, meta = self._size(item, plan, snap)
            if order is None:
                self._skip(item, plan, why)
                continue
            extra = {"pid": item["pid"], "ref": f"mirror-{item['pid']}", **meta}
            if self.dry:
                self.ledger.append("would_enter", pid=item["pid"], symbol=order.symbol,
                                   quantity=getattr(order, "quantity", None) or getattr(order, "contracts", None),
                                   style=order.execution.style, bound=order.execution.price_bound,
                                   **{k: v for k, v in meta.items() if k != "min_ticks"})
                return
            if meta.get("copy") == "inverse" and not self.e.get("inverse_first_carded"):
                self._first_inverse_card(order, plan, meta)
            self._send(order, "entry", extra=extra)
            return

    def _size(self, item: dict, plan: dict, snap: Snapshot):
        """(order, why it is skipped, what the entry carries). An option goes
        native when one contract fits, as its stock when it is a call that does
        not (the proxy), and is skipped otherwise (the temporary option ruling,
        2026-11-09)."""
        instrument, symbol = plan.get("instrument"), str(plan.get("symbol") or "").upper()
        equity = snap.tradeable_equity   # live equity, less deposits still in transit
        budget = (equity * self.config.risk_fraction).quantize(CENTS, ROUND_DOWN)
        if instrument in ("call", "put"):
            return self._size_option(item, plan, equity, budget)
        if self._leveraged(plan, symbol):
            return None, "leveraged and inverse ETFs are not allowed in the live account", {}
        bid, ask, _ = self._quote(symbol)
        stop_fraction = _d(plan.get("stop_pct")) / 100
        if ask <= 0 or stop_fraction <= 0:
            return None, "no live quote or no stop distance", {}
        order, why = self._equity_buy(symbol, ask, budget / (ask * stop_fraction), equity)
        return order, why, {"copy": "stock"}

    def _leveraged(self, plan: dict, symbol: str) -> bool:
        factor = _d(plan.get("leverage") or "1")
        return plan.get("tag") in ("leveraged_etf", "inverse_etf") or factor != 1 \
            or symbol in {s.upper() for s in self.ai.leverage_factors}

    def _equity_buy(self, symbol: str, ask: Decimal, shares: Decimal, equity: Decimal):
        # the cap is checked against what the GATE reserves (the limit, or a
        # market buy's ask + 5%), 1% inside it for the gap between the
        # broker's equity and the gate's marked NAV
        cap = equity * self.config.max_position_fraction * Decimal("0.99")
        limit = (ask * (1 + self.config.limit_buffer)).quantize(CENTS, ROUND_UP)
        whole = min(shares, cap / limit).to_integral_value(rounding=ROUND_DOWN)
        if whole >= 1:
            return EquityBuyOrder(symbol=symbol, quantity=whole, sleeve=SLEEVE,
                                  execution=LimitExecution(limit_price=limit)), ""
        bound = (ask * Decimal("1.05")).quantize(CENTS, ROUND_UP)
        fraction = min(shares, cap / bound).quantize(SHARE_STEP, ROUND_DOWN)
        if fraction * ask < self.config.min_notional_usd:
            return None, f"the size is under the {cards.usd(float(self.config.min_notional_usd))} minimum"
        return EquityBuyOrder(symbol=symbol, quantity=fraction, sleeve=SLEEVE,
                              execution=MarketBuyExecution(justification=MARKET_BUY_WHY, max_price=bound)), ""

    def _size_option(self, item: dict, plan: dict, equity: Decimal, budget: Decimal):
        occ = str(plan.get("occ") or "")
        if not occ:
            return None, "the paper option names no contract", {}
        underlying, expiration, right, strike = occ_parts(occ)
        multiplier = int(_d(item.get("multiplier") or plan.get("multiplier") or 100))
        contract = live = None
        rows = self.reader.option_instruments(underlying, expiration, right, strike)
        if len(rows) == 1:
            quote = self.reader.option_quotes([str(rows[0]["id"])]).get(str(rows[0]["id"]), {})
            ask = _d(quote.get("ask_price"))
            if ask > 0:
                tick = option_tick(rows[0], ask)
                limit = (ask / tick).to_integral_value(rounding=ROUND_UP) * tick
                live = {"row": rows[0], "limit": limit, "ask": ask, "bid": _d(quote.get("bid_price"))}
                contract = limit * multiplier
        if contract is None:   # no live quote: the paper's own price says whether it could fit
            contract = _d(item.get("paper_price")) * multiplier
        cost = f"one contract costs about {cards.usd(float(contract))}"
        if contract <= budget:
            if live is None:
                return None, f"{cost}, within the {cards.usd(float(budget))} premium cap, but it has no live quote", {}
            if self.e.get("option_round_trip") != "passed":
                return None, (f"{cost}, within the {cards.usd(float(budget))} premium cap, but the live option "
                              f"round trip has not passed yet"), {}
            contracts = int((budget / contract).to_integral_value(rounding=ROUND_DOWN))
            order = OptionBuyToOpenOrder(symbol=occ, underlying=underlying, right=right, expiration=expiration,
                                         strike=strike, contracts=contracts, multiplier=multiplier,
                                         execution=LimitExecution(limit_price=live["limit"]))
            return order, "", {"copy": "native", "option_id": str(live["row"]["id"]), "multiplier": multiplier,
                               "min_ticks": live["row"].get("min_ticks") or {}, "underlying": underlying,
                               "expiry": expiration.isoformat(), "stop": str(_d(plan.get("stop"))),
                               "target": str(_d(plan.get("target"))), "quote_bid": str(live["bid"]),
                               "quote_ask": str(live["ask"])}
        over = f"{cost}, above the {cards.usd(float(budget))} premium cap"
        if right == "put":
            stand_in = INVERSE_STAND_INS.get(underlying.upper())
            if stand_in is None:
                return None, (f"{over}; a put that does not fit is skipped (no shorting; only puts on "
                              f"{', '.join(INVERSE_STAND_INS)} have a 1x inverse stand-in)"), {}
            if not self.config.inverse_proxy_enabled:
                return None, f"{over}; the inverse stand-in ({stand_in}) is off until its dry run is reviewed", {}
            return self._size_inverse(plan, underlying, stand_in, expiration, over, equity, budget)
        if not self.config.option_proxy_enabled:
            return None, f"{over}; the call proxy is off until its method is approved", {}
        return self._size_proxy(plan, underlying, expiration, over, equity, budget)

    def _size_proxy(self, plan: dict, underlying: str, expiration: date, over: str, equity: Decimal,
                    budget: Decimal):
        """A call too dear for the account, bought as its underlying stock: the
        same 2% of equity at risk to the paper option's own UNDERLYING stop,
        the paper's underlying target, the same horizon. Out when the paper
        option closes or on that stop or target, whichever first."""
        if self._leveraged(plan, underlying):
            return None, f"{over}; its underlying is a leveraged or inverse ETF, not allowed live", {}
        bid, ask, _ = self._quote(underlying)
        if ask <= 0:
            return None, f"{over}; no live quote for {underlying} to proxy it", {}
        stop = _d(plan.get("stop")) or (ask * (1 - _d(plan.get("stop_pct")) / 100)).quantize(CENTS, ROUND_DOWN)
        target = _d(plan.get("target")) or (ask * (1 + _d(plan.get("target_pct")) / 100)).quantize(CENTS, ROUND_UP)
        if stop <= 0 or ask <= stop:
            return None, f"{over}; {underlying} at {ask} is already at or below the paper option's stop {stop}", {}
        if ask >= target:
            return None, f"{over}; {underlying} at {ask} is already at or above the paper option's target {target}", {}
        order, why = self._equity_buy(underlying, ask, budget / (ask - stop), equity)
        if order is None:
            return None, f"{over}; as a proxy, {why}", {}
        return order, "", {"copy": "proxy", "underlying": underlying, "expiry": expiration.isoformat(),
                           "stop": str(stop), "target": str(target)}

    def _first_inverse_card(self, order: Any, plan: dict, meta: dict) -> None:
        """The FIRST stand-in order goes to #urgent with its translated levels
        (human ruling 2026-12-02, later, second, item 3); later ones card as
        any entry. The levels shown are at the order's price bound; the fill
        sets the exact ones (the bought card follows)."""
        bound = _d(order.execution.price_bound)
        a, b = _d(meta.get("stop_fraction")), _d(meta.get("target_fraction"))
        self._card(f"first inverse stand-in: buying {order.symbol}", cards.LOOK, [
            f"The paper AI trader bought {plan.get('occ')}, a {meta.get('underlying')} put whose one contract does not "
            f"fit the live premium cap; the mirror is buying {order.quantity} {order.symbol} (its 1x inverse fund) "
            f"instead, up to {bound}.",
            f"The put's {meta.get('underlying')} stop {meta.get('underlying_stop')} and target "
            f"{meta.get('underlying_target')} are {a:.2%} above and {b:.2%} below {meta.get('underlying')} "
            f"{meta.get('underlying_price')}; on {order.symbol} that is a stop {a:.2%} below the fill and a target "
            f"{b:.2%} above it - at {bound}: stop {(bound * (1 - a)).quantize(CENTS, ROUND_UP)}, target "
            f"{(bound * (1 + b)).quantize(CENTS, ROUND_DOWN)}.",
            "The first stand-in under the 2026-12-02 amendment; later ones card as any entry."],
            look_at="the first live inverse stand-in", urgent=True)
        self.e["inverse_first_carded"] = self.clock().isoformat()
        self._save()

    def _size_inverse(self, plan: dict, underlying: str, stand_in: str, expiration: date, over: str,
                      equity: Decimal, budget: Decimal):
        """A put too dear for the account, bought as its index's 1x inverse
        fund (human ruling 2026-12-02, later, item 4): the paper put's
        UNDERLYING stop and target become fractional moves of the underlying
        from its price now (stop a above, target b below), applied in mirror to
        the fund (stop a below its fill, target b above); the same 2% of
        equity at risk to that stop, inside the position cap. Out on the paper
        put's close, that stop or target, the intraday close or past horizon."""
        ubid, uask, ulast = self._quote(underlying)
        tight = ubid > 0 and uask >= ubid and (uask - ubid) / ((uask + ubid) / 2) <= Decimal("0.02")
        price = (ubid + uask) / 2 if tight else ulast
        stop, target = _d(plan.get("stop")), _d(plan.get("target"))
        if price <= 0 or stop <= 0 or target <= 0:
            return None, f"{over}; no usable {underlying} price or paper levels to translate", {}
        if price >= stop:
            return None, f"{over}; {underlying} at {price} is already at or above the paper put's stop {stop}", {}
        if price <= target:
            return None, f"{over}; {underlying} at {price} is already at or below the paper put's target {target}", {}
        adverse, favourable = stop / price - 1, 1 - target / price
        bid, ask, _ = self._quote(stand_in)
        if ask <= 0:
            return None, f"{over}; no live quote for the stand-in {stand_in}", {}
        order, why = self._equity_buy(stand_in, ask, budget / (ask * adverse), equity)
        if order is None:
            return None, f"{over}; as the inverse stand-in {stand_in}, {why}", {}
        return order, "", {"copy": "inverse", "underlying": underlying, "expiry": expiration.isoformat(),
                           "stop_fraction": str(adverse), "target_fraction": str(favourable),
                           "underlying_price": str(price), "underlying_stop": str(stop),
                           "underlying_target": str(target)}

    # -- the day's card (item 6) -----------------------------------------------------------

    def _flows_today(self) -> Decimal:
        return sum((_d(f["amount"]) for f in self.e.get("flows_today", [])), ZERO)

    def day_return(self, equity: Decimal) -> tuple[Decimal, Decimal, Optional[Decimal]]:
        """(P&L, the Modified Dietz base, the day's return): deposits and
        withdrawals are taken out of the P&L, and weighted into the base by
        the share of the session left after each arrived."""
        day_start = _d(self.e.get("day_start_equity"))
        today = self._today()
        start = datetime.combine(today, _clock_time(self.config.session_start), NY)
        end = datetime.combine(today, _clock_time(self.config.session_end), NY)
        span = (end - start).total_seconds()
        weighted = ZERO
        for flow in self.e.get("flows_today", []):
            at = datetime.fromisoformat(flow["at"])
            share = Decimal(str(min(1.0, max(0.0, (end - at).total_seconds() / span))))
            weighted += _d(flow["amount"]) * share
        pnl = equity - day_start - self._flows_today()
        base = day_start + weighted
        return pnl, base, (pnl / base if base > 0 else None)

    def _copy_rows(self) -> list[str]:
        """The day by kind of copy (temporary option ruling 2026-11-09, item 4):
        stock and ETF copies, native options and call proxies on their own
        rows, each closed proxy against the paper option it stood in for, and
        the skips with their reasons."""
        copies = self.e.get("copies_today", [])
        closed = self.e.get("closed_today", [])
        labels = {"stock": "Stock and ETF copies", "native": "Native option copies", "proxy": "Call proxies",
                  "inverse": "Inverse stand-ins for puts"}
        rows = []
        for kind, label in labels.items():
            opened = [c["symbol"] for c in copies if c.get("copy") == kind]
            shut = [c for c in closed if c.get("copy", "stock") == kind and c.get("pid") != OPTION_RT_PID]
            pnl = sum((_d(c["pnl"]) for c in shut), ZERO)
            rows.append(f"{label}: {len(opened)} opened" + (f" ({', '.join(opened)})" if opened else "")
                        + f", {len(shut)} closed" + (f" for {cards.usd(float(pnl), signed=True)}" if shut else "") + ".")
        for c in closed:
            if c.get("copy") not in ("proxy", "inverse"):
                continue
            cost, proceeds, done = _paper_trade(self.paper_ledger, c["pid"])
            live_cost = _d(c.get("cost"))
            live = (f"Proxy {c['symbol']} for {c.get('paper_occ')}: {cards.usd(float(_d(c['pnl'])), signed=True)}"
                    + (f" ({cards.pct(float(_d(c['pnl']) / live_cost))} on {cards.usd(float(live_cost))})"
                       if live_cost > 0 else ""))
            if done and cost > 0:
                paper = (f"the paper option {cards.usd(float(proceeds - cost), signed=True)} "
                         f"({cards.pct(float((proceeds - cost) / cost))} on {cards.usd(float(cost))})")
            else:
                paper = "the paper option is still open"
            rows.append(f"{live}, against {paper}.")
        skips = self.e.get("skips_today", [])
        rows.append(f"Skips: {len(skips)}" + (": " + "; ".join(f"{s['symbol']} {s.get('instrument')}: {s['why']}"
                                                             for s in skips) if skips else "") + ".")
        return rows

    def _twin_rows(self) -> list[str]:
        """Live R against the paper twins of the same trades, and the paper
        trades not copied by reason (human ruling 2026-12-08, third, item 1):
        today's closed copies trade by trade, and the totals since mirroring
        began. Read from the two ledgers as files."""
        try:
            live = corrected(self.ledger.events())
            paper = []
            if self.paper_ledger.exists():
                with open(self.paper_ledger, "r", encoding="utf-8") as handle:
                    paper = [json.loads(line) for line in handle if line.strip()]
            today = self._today()
            rows = twins.trades(twins.compare(live, paper, today, today))
            began = twins.mirroring_start(live)
            if began is not None:
                since = twins.compare(live, paper, began.date(), today)
                rows += twins.summary(since, "since mirroring began")
                rows.append(self._proxy_review(since))
            return rows
        except Exception as error:  # noqa: BLE001 - a report line; the card still goes
            datahealth.report("live mirror twins", f"the live-vs-paper comparison failed ({type(error).__name__}: "
                                                   f"{error}); the daily card goes without it")
            return ["Live against the paper twins: not available today (see the data card)."]

    def _proxy_review(self, since: "twins.Comparison") -> str:
        """The overnight-gap question on call proxies is revisited at
        ``PROXY_REVIEW_AT`` closed proxies (human ruling 2026-12-08, third,
        item 2): a progress line every day, and one red card to #reports when
        the count is reached (once; the flag lives in the engine state)."""
        proxies = [t for t in since.twins if t.copy == "proxy"]
        pairs = [t for t in proxies if t.live_r is not None and t.paper_r is not None]
        live_mean = sum(t.live_r for t in pairs) / len(pairs) if pairs else None
        paper_mean = sum(t.paper_r for t in pairs) / len(pairs) if pairs else None
        means = (f"live {live_mean:+.2f}R vs the paper options {paper_mean:+.2f}R a trade" if pairs
                 else "no pair with both R known")
        if len(proxies) >= PROXY_REVIEW_AT and not self.e.get("proxy_review_carded"):
            self.e["proxy_review_carded"] = self._today().isoformat()
            self._card(f"{len(proxies)} call proxies have closed: the overnight-gap review is due", cards.ACTION,
                       [f"{len(proxies)} call proxies have closed since mirroring began; on {len(pairs)}, {means}.",
                        "The human ruling of 2026-12-08 set this count to revisit the proxy's overnight gap risk "
                        "(a stock can open through its stop; the paper option loses at most its premium).",
                        "Nothing changes until the human rules."],
                       what_to_do=cards._ask("Ask for the proxy overnight-gap review (halve proxies held overnight, "
                                             "close them at the session end, or no change)."))
        due = " - the review is due (carded)" if len(proxies) >= PROXY_REVIEW_AT else ""
        return f"Call proxies closed: {len(proxies)} of {PROXY_REVIEW_AT} for the overnight-gap review; {means}{due}."

    def daily_card(self) -> Optional[cards.Card]:
        snap = self.snapshot()
        self._flows(snap)
        live, base, rate = self.day_return(snap.equity)
        today = self._today().isoformat()
        if rate is not None and self.e.get("twr_day") != today:
            self.e["twr_day"] = today   # chained once a day: time-weighted since mirroring began
            self.e["twr_index"] = str(_d(self.e.get("twr_index") or "1") * (1 + rate))
        since = _d(self.e.get("twr_index") or "1") - 1
        paper_start, paper_end = _paper_day(self.paper_ledger, self._today())
        scaled = None
        if paper_start and paper_end and base > 0:
            scaled = (paper_end / paper_start - 1) * base
        skipped = set(self.e.get("skipped_today", []))
        skip_effect = -_paper_pnl(self.paper_ledger, self._today(), skipped) * (base / paper_start) \
            if paper_start and skipped else ZERO
        fees = sum((_d(c.get("fees")) for c in self.e.get("closed_today", [])), ZERO)
        gap = None if scaled is None else live - scaled
        fills = None if gap is None else gap - skip_effect + fees
        flows = self._flows_today()
        lines = [f"Live today: {cards.usd(float(live), signed=True)} ({cards.pct(float(rate)) if rate is not None else 'n/a'}"
                 f" time-weighted) on {cards.usd(float(base))}; since mirroring began {cards.pct(float(since))}."
                 + (f" Deposits and withdrawals today: {cards.usd(float(flows), signed=True)}, not counted as gain."
                    if flows else ""),
                 ("Paper AI trader scaled to the same size: " + cards.usd(float(scaled), signed=True) + "."
                  if scaled is not None else "Paper AI trader: no day to compare."),
                 (f"Gap {cards.usd(float(gap), signed=True)}: skips {cards.usd(float(skip_effect), signed=True)}, "
                  f"fees {cards.usd(float(-fees), signed=True)}, fills and timing {cards.usd(float(fills), signed=True)}."
                  if gap is not None else "Gap: n/a."),
                 f"Open live positions: {len(self.e.get('positions', {}))}; skipped today: {len(skipped)}."]
        lines += self._copy_rows()
        lines += self._twin_rows()
        tripped = self.state.kill_switch_tripped
        if tripped:
            # every day's card says "action needed" while the switch stays tripped (ruling 2026-12-02);
            # before it the card read "nothing to do" for 9 sessions after the 11-19 trip
            lines.insert(0, f"The live kill switch is TRIPPED (since {str(self.state.tripped_at or '?')[:10]}: "
                            f"{self.state.trip_reason or 'no reason recorded'}). No live entries are copied until a "
                            f"human resets it; exits keep running.")
        # the day's close for the goals scorecard (human ruling 2026-12-08, part 2): read by lab.goals only
        self.ledger.append("equity_close", day=today, equity=str(snap.equity), flows_today=str(flows),
                           day_return=None if rate is None else str(rate))
        self.e["closed_today"], self.e["skipped_today"] = [], []
        self.e["copies_today"], self.e["skips_today"] = [], []
        self._save()
        return cards.Card("Live mirror", "the day against the paper AI trader", cards.ACTION if tripped else cards.GOOD,
                          tuple(lines), channel=cards.URGENT if self._urgent() else cards.DAILY,
                          what_to_do=cards._ask("Review the live mirror's kill switch and reset it, or leave it "
                                                "tripped.") if tripped else None)


_FILLED = re.compile(r"([0-9]+(?:\.[0-9]+)?) filled")


def _stray_filled(row: dict) -> Decimal:
    """The quantity a ``stray_order`` row says its order filled: the
    ``filled`` field (from 2026-12-02), else parsed from its outcome."""
    if row.get("filled") is not None:
        return _d(row["filled"])
    match = _FILLED.search(str(row.get("outcome") or ""))
    return _d(match.group(1)) if match else ZERO


def misbooked_flows(events: list[dict], window_seconds: int = 600) -> list[dict]:
    """The cash flows still owed a correction because they were the fill of a
    stray order (pure; ``events`` in ledger order). A stray row that filled,
    followed within ``window_seconds`` by a ``cash_flow`` row with no
    recovered ``settled`` row for that order before it, is owed; a flow
    already corrected (a ``ledger_correction`` naming its row) is not.
    ``reset_since`` is the first human reset after the flow that RE-BASED the
    high-water mark (set it to a figure other than the one it found), if
    any: a peak re-based from a snapshot is real equity and is not moved
    back. A reset that left the peak as it was (2026-12-02: "no snapshot:
    the high-water mark is unchanged", 1,176) re-based nothing, so the
    correction still moves the peak back (human instruction 2026-12-02)."""
    done = {c.get("row") for c in events if c.get("event") == CORRECTION and c.get("corrects") == "cash_flow"}
    owed = []
    for i, stray in enumerate(events):
        if stray.get("event") != "stray_order" or _stray_filled(stray) <= 0 or not stray.get("order_id"):
            continue
        at = datetime.fromisoformat(str(stray["at"]))
        for j in range(i + 1, len(events)):
            row = events[j]
            if (datetime.fromisoformat(str(row["at"])) - at).total_seconds() > window_seconds:
                break
            if row.get("event") == "settled" and row.get("order_id") == stray["order_id"]:
                break   # booked as a fill: nothing owed
            if row.get("event") == "cash_flow":
                if j + 1 not in done:
                    reset = next((e.get("at") for e in events[j + 1:] if e.get("event") == "kill_switch_reset"
                                  and _rebased(e)), None)
                    owed.append({"row": j + 1, "stray": stray, "flow": row, "reset_since": reset})
                break
    return owed


def _rebased(reset: dict) -> bool:
    """Did this ``kill_switch_reset`` row set a new high-water mark? A row
    without both figures is read as a re-base (the old behaviour)."""
    new, old = reset.get("high_water_mark"), reset.get("previous_high_water_mark")
    if new is None or old is None:
        return True
    return _d(new) != _d(old)


def _fees(value: Decimal) -> str:
    """Fees in plain words: cents, not dollars and cents (the card rules)."""
    value = _d(value)
    if value <= 0:
        return "no fees"
    if value < 1:
        return f"{int((value * 100).to_integral_value(rounding=ROUND_UP))} cents of fees"
    return f"{cards.usd(float(value))} of fees"


def _occ(underlying: str, expiration: date, right: str, strike: Decimal) -> str:
    return f"{underlying.upper()}{expiration:%y%m%d}{'C' if right == 'call' else 'P'}{int(_d(strike) * 1000):08d}"


def _order_fees(order: dict) -> Decimal:
    """The fees on one order: an equity order's ``fees``; an option order's
    ``fees`` or, failing that, its ``regulatory_fees``."""
    return _d(order.get("fees")) or _d(order.get("regulatory_fees"))


def _clock_time(text: str) -> dtime:
    hour, minute = text.split(":")
    return dtime(int(hour), int(minute))


def _paper_day(path: Path, day: date) -> tuple[Optional[Decimal], Optional[Decimal]]:
    """The paper account's equity at the last snapshot before ``day`` and the latest on it."""
    if not path.exists():
        return None, None
    before = latest = None
    with open(path, "r", encoding="utf-8") as handle:
        for line in handle:
            if '"snapshot"' not in line:
                continue
            event = json.loads(line)
            stamp = datetime.fromisoformat(event["at"]).astimezone(NY).date()
            if stamp < day:
                before = _d(event.get("equity"))
            elif stamp == day:
                latest = _d(event.get("equity"))
    return before, latest


def _paper_trade(path: Path, pid: str) -> tuple[Decimal, Decimal, bool]:
    """One paper position's (cost, proceeds, closed): every fill of it."""
    cost = proceeds = ZERO
    closed = False
    if not path.exists():
        return cost, proceeds, closed
    with open(path, "r", encoding="utf-8") as handle:
        for line in handle:
            if pid not in line:
                continue
            event = json.loads(line)
            if event.get("pid") != pid:
                continue
            if event.get("event") == "position_closed":
                closed = True
            elif event.get("event") == "settled":
                value = _d(event.get("filled_qty")) * _d(event.get("avg_price")) * _d(event.get("multiplier") or 1)
                if event.get("side") == "sell":
                    proceeds += value
                else:
                    cost += value
    return cost, proceeds, closed


def _paper_pnl(path: Path, day: date, pids: set) -> Decimal:
    """Realized paper P&L of the ``pids`` that CLOSED on ``day`` (every fill
    of those round trips; a skipped trade still open counts nothing yet)."""
    total = ZERO
    if not path.exists():
        return total
    events = []
    with open(path, "r", encoding="utf-8") as handle:
        for line in handle:
            if '"settled"' in line or '"position_closed"' in line:
                events.append(json.loads(line))
    closed = {e.get("pid") for e in events if e.get("event") == "position_closed" and e.get("pid") in pids
              and datetime.fromisoformat(e["at"]).astimezone(NY).date() == day}
    for event in events:
        if event.get("event") != "settled" or event.get("pid") not in closed:
            continue
        value = _d(event.get("filled_qty")) * _d(event.get("avg_price")) * _d(event.get("multiplier") or 1)
        total += value if event.get("side") == "sell" else -value
    return total
