"""One separate paper account: preflight, ledger, state, kill switch, gate
(PAPER PUSH, human ruling 2026-10-09 late).

Preflight refuses to start - it never falls back - when:
  * the process does not resolve to PAPER (Constraint #4: the lab is paper by
    ruling; this module reads the mode, it never sets either variable);
  * the account's own keys are missing, or equal the main book's keys;
  * the keys resolve to the main book's broker account;
  * the keys resolve to a different broker account than the one pinned at
    this account's first run (keys swapped between books).
"""
from __future__ import annotations

import json
import os
import re
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from decimal import Decimal
from pathlib import Path
from typing import Any, Callable, Iterable, Optional

import datasafety
from execution import AlpacaAdapter, BrokerPosition, load_environment, require_paper_or_confirmed_live
from lab.config import AccountConfig, LabConfig, account_limits
from risk_gate.gate import RiskGate
from risk_gate.limits import RiskLimits
from risk_gate.state import AccountState, AccountType, Sleeve

ZERO = Decimal("0")


class LabRefused(RuntimeError):
    """The lab account will not start (or will not act); the message says why."""


_OCC = re.compile(r"^([A-Z.]{1,6})(\d{2})(\d{2})(\d{2})([CP])(\d{8})$")


def parse_occ(symbol: str) -> Optional[tuple[str, "date", str, Decimal]]:
    """``AAPL261016C00200000`` -> (underlying, expiry, "call"|"put", strike)."""
    match = _OCC.match(symbol)
    if not match:
        return None
    root, yy, mm, dd, right, strike = match.groups()
    try:
        expiry = date(2000 + int(yy), int(mm), int(dd))
    except ValueError:
        return None
    return root, expiry, "call" if right == "C" else "put", Decimal(strike) / 1000


def key_variables(account: str) -> tuple[str, str]:
    stem = "ALPACA_LAB_" + re.sub(r"[^A-Za-z0-9]", "_", account).upper()
    return f"{stem}_API_KEY", f"{stem}_API_SECRET"


def _json_default(value: object) -> object:
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    raise TypeError(f"not serializable: {type(value).__name__}")


#: Fields the ledger stamps itself: a caller can never supply them. Origin
#: (2026-11-13): the live mirror's T2/T3 path-test rows passed ``at=`` the
#: exit's fill price, and every path-test row splatted its state's start time
#: as ``at`` - the record's own write time was overwritten (see
#: ``path_test_corrections`` for the rows already written).
RESERVED_FIELDS = frozenset({"event", "at"})


class Ledger:
    """Append-only JSONL: every order, fill, funding, adjustment, snapshot and
    kill-switch event of one account. The account's books are a replay of it.
    ``event`` and ``at`` are the ledger's own: ``at`` is always the time the
    row was written, and a caller passing either is refused."""

    def __init__(self, path: Path, clock: Callable[[], datetime]) -> None:
        self.path = path
        self._clock = clock

    def append(self, event: str, **fields: Any) -> dict:
        clash = RESERVED_FIELDS & fields.keys()
        if clash:
            raise ValueError(f"ledger row {event!r}: {', '.join(sorted(clash))} is stamped by the ledger itself, "
                             f"never by a caller")
        record = {"event": event, "at": self._clock().isoformat(), **fields}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, default=_json_default, sort_keys=True) + "\n")
            handle.flush()
            os.fsync(handle.fileno())
        return record

    def events(self, kinds: Optional[Iterable[str]] = None) -> list[dict]:
        if not self.path.exists():
            return []
        wanted = set(kinds) if kinds is not None else None
        out = []
        with open(self.path, "r", encoding="utf-8") as handle:
            for line in handle:
                line = line.strip()
                if not line:
                    continue
                record = json.loads(line)
                if wanted is None or record.get("event") in wanted:
                    out.append(record)
        return out


def reset_kill_switch(state: "LabState", ledger: Ledger, ack: str) -> dict:
    """A human's reset (``lab resume``): the trip and its reason cleared, and
    the high-water mark RE-BASED to the account's last snapshot equity, so the
    12% switch measures from there and the old peak cannot re-trip it at once.
    The reset row records the previous peak, the new one and its basis (the
    snapshot it came from, dated). With no snapshot the peak is left as it
    was, and the row says so.

    A resume that only lifts an operator halt (the switch was never tripped)
    KEEPS the peak (human ruling 2026-12-15): there is no trip to measure
    past, and a re-base would weaken the switch, or the ladder's -25% alert,
    for nothing. Origin: the dashboard's phone test re-based the ladder's
    peak 100,001.91 -> 77,813.14."""
    previous = state.high_water_mark
    was = state.kill_switch_tripped
    basis = (next((s for s in reversed(ledger.events(["snapshot"])) if s.get("equity")), None)
             if was else None)
    state.kill_switch_tripped = False
    state.tripped_at = state.trip_reason = None
    if basis is not None:
        state.high_water_mark = str(basis["equity"])
    return ledger.append(
        "kill_switch_reset", acknowledgement=ack.strip(), was_tripped=was, previous_high_water_mark=previous,
        high_water_mark=state.high_water_mark,
        basis=(f"snapshot equity at {basis['at']}" if basis is not None
               else "no snapshot: the high-water mark is unchanged" if was
               else "the kill switch was clear (only a halt lifted): the high-water mark is kept"))


CORRECTION = "ledger_correction"


def _is_stamp(value: object) -> bool:
    try:
        datetime.fromisoformat(str(value))
    except ValueError:
        return False
    return True


def path_test_corrections(events: list[dict]) -> list[dict]:
    """The correction rows still owed for live-mirror ``path_test`` rows
    written before 2026-11-13 (pure; ``events`` in ledger order). Such a row
    has no ``started_at``: its ``at`` is the test's START time (copied from the
    mirror's state), or for a passed T2/T3 the exit's FILL PRICE. The original
    row is never rewritten - the ledger is append-only; a correction row says
    what the recorded value was, what it meant, and when the row was written
    (its ``done_at``, else unknown). ``row`` is the 1-based position among the
    ledger's rows; a row already corrected is skipped, so this is idempotent."""
    done = {c.get("row") for c in events if c.get("event") == CORRECTION}
    owed = []
    for row, event in enumerate(events, 1):
        if event.get("event") != "path_test" or "started_at" in event or row in done:
            continue
        recorded = event.get("at")
        if _is_stamp(recorded):
            meaning = "the test's start time, not the time the row was written"
        elif "sold" in event:
            meaning = "the exit's fill price, not a time"
        else:
            meaning = "not a time (origin unknown)"
        owed.append({"row": row, "corrects": "path_test", "test": event.get("test"), "field": "at",
                     "recorded": recorded, "meaning": meaning, "written_at": event.get("done_at"),
                     "why": "a write before 2026-11-13 let the row's own fields overwrite the ledger's time stamp"})
    return owed


def corrected(events: list[dict]) -> list[dict]:
    """``events`` with each correction applied for readers: a corrected row's
    ``at`` becomes its known write time, the recorded value kept beside it as
    ``at_recorded``. A row whose write time is unknown keeps what it holds
    (readers already skip a stamp that does not parse). Correction rows pass
    through; the file is never changed."""
    fixes = {c.get("row"): c for c in events if c.get("event") == CORRECTION}
    out = []
    for row, event in enumerate(events, 1):
        fix = fixes.get(row)
        if fix and fix.get("corrects") == "cash_flow" and event.get("event") == "cash_flow":
            # a "deposit" that was a stray order's fill (ruling 2026-12-02): the flow's
            # corrected amount, the recorded one kept beside it
            event = {**event, "amount_recorded": event.get("amount"), "amount": fix.get("corrected_amount"),
                     "amount_meaning": fix.get("meaning")}
        elif fix and event.get("event") == fix.get("corrects") and event.get("test") == fix.get("test"):
            event = {**event, "at_recorded": event.get("at"), "at_meaning": fix.get("meaning")}
            if fix.get("written_at"):
                event["at"] = fix["written_at"]
        out.append(event)
    return out


@dataclass
class LabState:
    """Persisted per account: identity pin, high-water mark, kill switch,
    the engine's cadence keys."""

    account_number: Optional[str] = None
    high_water_mark: Optional[str] = None
    kill_switch_tripped: bool = False
    tripped_at: Optional[str] = None
    trip_reason: Optional[str] = None
    engine: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def load(cls, path: Path) -> "LabState":
        if not path.exists():
            return cls()
        return cls(**json.loads(path.read_text(encoding="utf-8")))

    def save(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(self.__dict__, indent=2, sort_keys=True), encoding="utf-8")
        os.replace(tmp, path)


@dataclass
class LabAccount:
    name: str
    config: AccountConfig
    data_dir: Path
    adapter: AlpacaAdapter
    limits: RiskLimits
    ledger: Ledger
    state: LabState
    state_path: Path
    account_number: str
    clock: Callable[[], datetime]
    api_key: str
    api_secret: str

    @property
    def halt_path(self) -> Path:
        return self.data_dir / "HALT"

    def halted(self) -> Optional[str]:
        try:
            return self.halt_path.read_text(encoding="utf-8").strip() or "(halt marker present)"
        except FileNotFoundError:
            return None

    def build_gate(self, cash: Decimal, positions: list[BrokerPosition], sleeve: Sleeve,
                   allow_options: bool = False) -> RiskGate:
        """The account's own RiskGate, seeded from the broker (cash and
        positions are read, never reconstructed) and this account's own
        high-water mark and kill switch."""
        account = AccountState(
            cash=cash,
            high_water_mark=ZERO,
            account_type=AccountType.CASH,
            kill_switch_tripped=self.state.kill_switch_tripped,
        )
        for holding in positions:
            if holding.is_option:
                if not allow_options:
                    raise LabRefused(f"{self.name}: holds an option ({holding.symbol}); this account's engine trades none")
                parsed = parse_occ(holding.symbol)
                # Options key on the OCC symbol in the gate's EQUITY path (the
                # only one options have), 100 shares per contract.
                position = account.ensure_position(
                    ("option", holding.symbol), Sleeve.EQUITY, 100, True,
                    expiration=parsed[1] if parsed else None,
                )
            else:
                position = account.ensure_position((sleeve.value, holding.symbol), sleeve, 1, False)
            position.quantity = holding.quantity
            position.cost_basis = holding.cost_basis
            position.market_value = holding.market_value
        recorded = Decimal(self.state.high_water_mark) if self.state.high_water_mark else ZERO
        account.high_water_mark = max(recorded, account.nav)
        return RiskGate(self.limits, account, self.clock)

    def persist_gate(self, gate: RiskGate, reason: Optional[str] = None) -> None:
        """Carry the gate's high-water mark and kill switch into the state
        file; a NEW trip is written to the ledger once."""
        state = gate.state
        self.state.high_water_mark = str(state.high_water_mark)
        if state.kill_switch_tripped and not self.state.kill_switch_tripped:
            self.state.kill_switch_tripped = True
            self.state.tripped_at = self.clock().isoformat()
            self.state.trip_reason = reason or (
                f"drawdown {state.drawdown():.4f} from high-water mark {state.high_water_mark:.2f} "
                f"reached the {self.limits.kill_switch.drawdown_from_high_water_mark} trip"
            )
            self.ledger.append(
                "kill_switch_tripped",
                reason=self.state.trip_reason,
                nav=state.nav,
                high_water_mark=state.high_water_mark,
            )
        self.state.save(self.state_path)


def open_account(
    name: str,
    lab_config: LabConfig,
    *,
    adapter: Optional[AlpacaAdapter] = None,
    main_account_number: Optional[Callable[[], Optional[str]]] = None,
    data_dir: Optional[Path] = None,
    clock: Optional[Callable[[], datetime]] = None,
    limits_path: Optional[Path] = None,
    allow_disabled: bool = False,
    retry_reads: bool = False,
    retry_start: bool = False,
) -> LabAccount:
    """Preflight one lab account. Raises ``LabRefused`` rather than start
    on anything it cannot verify.

    ``retry_reads`` (the ladder, human ruling 2026-12-29): the account's
    broker READS, the preflight's own included, are retried through a server
    error or a dropped connection (``lab.broker_reads``); an order never is.

    ``retry_start`` (the AI trader, same day, item 4): only THIS preflight's
    reads are retried. The account keeps the plain adapter, so the engine's
    own reads behave as they always have."""
    config = lab_config.account(name)
    if not config.enabled and not allow_disabled:
        raise LabRefused(f"lab account {name!r} is not enabled: {config.status or 'see config/lab.yaml'}")
    load_environment()
    if not require_paper_or_confirmed_live():
        raise LabRefused(
            "the paper lab runs in paper only (PAPER PUSH ruling); this process resolved to live "
            "and the lab will not start"
        )
    key_var, secret_var = key_variables(name)
    api_key, api_secret = os.environ.get(key_var, ""), os.environ.get(secret_var, "")
    if not api_key or not api_secret:
        raise LabRefused(
            f"lab account {name!r} has no keys: a human creates the Alpaca paper account and adds "
            f"{key_var} and {secret_var} to .env"
        )
    if api_key == os.environ.get("ALPACA_API_KEY"):
        raise LabRefused(f"lab account {name!r} is configured with the MAIN book's API key; refusing")
    clock = clock or (lambda: datetime.now(timezone.utc))
    adapter = adapter or AlpacaAdapter(api_key=api_key, api_secret=api_secret)
    if retry_reads:
        from lab.broker_reads import RetryingReads

        adapter = RetryingReads(adapter, what=f"lab {name} broker")
    reader = adapter
    if retry_start and not retry_reads:
        from lab.broker_reads import RetryingReads

        reader = RetryingReads(adapter, what=f"lab {name} broker")
    number = str(reader.account_snapshot().get("account_number") or "")
    if not number:
        raise LabRefused(f"lab account {name!r}: the broker returned no account number")
    main_number = (main_account_number or (lambda: _main_account_number(retry_reads or retry_start)))()
    if main_number is not None and number == main_number:
        raise LabRefused(f"lab account {name!r}: its keys resolve to the MAIN book's account {number}; refusing")
    directory = data_dir or datasafety.resolve_lab_data_dir(name)
    state_path = directory / "state.json"
    state = LabState.load(state_path)
    ledger = Ledger(directory / "ledger.jsonl", clock)
    if state.account_number is None:
        state.account_number = number
        ledger.append("account_pinned", account_number=number, label=config.label)
        state.save(state_path)
    elif state.account_number != number:
        raise LabRefused(
            f"lab account {name!r} is pinned to broker account {state.account_number} but its keys now "
            f"resolve to {number}; keys swapped between books? refusing"
        )
    for other, other_config in lab_config.accounts.items():
        if other == name:
            continue
        other_state = datasafety.lab_production_dir(other) / "state.json"
        try:
            pinned = json.loads(other_state.read_text(encoding="utf-8")).get("account_number")
        except (OSError, ValueError):
            pinned = None
        if pinned == number:
            raise LabRefused(f"lab account {name!r}: broker account {number} is already lab account {other!r}'s")
    return LabAccount(
        name=name,
        config=config,
        data_dir=directory,
        adapter=adapter,
        limits=account_limits(config, limits_path),
        ledger=ledger,
        state=state,
        state_path=state_path,
        account_number=number,
        clock=clock,
        api_key=api_key,
        api_secret=api_secret,
    )


def _main_account_number(retry_reads: bool = False) -> Optional[str]:
    """The main book's broker account number (a read with the main keys), or
    None when the main keys are absent."""
    if not os.environ.get("ALPACA_API_KEY") or not os.environ.get("ALPACA_API_SECRET"):
        return None
    with AlpacaAdapter() as main:
        reader = main
        if retry_reads:
            from lab.broker_reads import RetryingReads

            reader = RetryingReads(main, what="main book broker")
        return str(reader.account_snapshot().get("account_number") or "") or None
