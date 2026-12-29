"""Operational layer: the run log, session bounds, and the health report.

Four small things unattended operation needs that the trading code deliberately does
not provide:

  - ``InstanceLock``: one running ``orchestrator run`` per data directory. Two
    processes against one audit file and one broker account would interleave the
    log, double-spend a budget each had replayed as unspent, and trade twice. The
    lock is held by the OS for the life of the process, so a crash releases it
    automatically — staleness is solved by the kernel, not by a heuristic a wedged
    PID file could defeat.

  - ``RunLog``: a terse append-only line log (STARTED / STOPPED / ERROR / POLL) in
    ``data/run.log``, separate from the audit trail. The audit trail answers "what did
    the system decide"; this answers "did the scheduled run actually fire". One file,
    one line per event, readable with `tail`.
  - ``session_bounds``: today's regular session open/close in UTC, computed from
    America/New_York **at runtime** — never from a registration-time offset, so DST
    transitions and machines in other timezones cannot skew the trading window.
  - ``health_report``: the one-screen daily check. Strictly read-only — it is built
    from a ``Preflight`` (which only reads) plus file tails, spends no research
    budget, places nothing, and writes nothing.
"""

from __future__ import annotations

import logging
import os
from datetime import datetime, time, timedelta, timezone
from decimal import Decimal
from pathlib import Path
from typing import Callable, Iterable, Optional

try:  # Windows
    import msvcrt
except ImportError:  # POSIX
    msvcrt = None
    import fcntl

import datahealth
from audit.log import AuditLog
from signals.scanners import MARKET_CLOSE, MARKET_OPEN, MARKET_TIMEZONE

from orchestrator.bootstrap import Preflight, _sleeve_label
from orchestrator.exits import TrackedPosition, unmanaged_exposure

logger = logging.getLogger("orchestrator.ops")


# ================================================================================
# Single-instance protection
# ================================================================================

#: The locked byte sits far past anything written to the file, so the pid/started
#: info at offset 0 stays readable by the refused process even under Windows'
#: mandatory byte-range locking.
_LOCK_BYTE_OFFSET = 1_000_000


class InstanceLock:
    """An exclusive, OS-held lock on the data directory.

    The guarantee comes from the operating system, not from the file's contents: the
    byte-range lock (Windows) or flock (POSIX) is released automatically when the
    holding process exits, **however** it exits. A lock file left behind by a crash
    is therefore just a note about a dead process — the next ``acquire`` succeeds
    without any staleness guesswork, and a PID-recycling race cannot brick a run.

    The file's text (pid, started-at) exists only for the human and the refused
    process's log line; nothing decides anything by reading it.
    """

    def __init__(self, path: Path, clock: Optional[Callable[[], datetime]] = None) -> None:
        self._path = path
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._handle = None

    @property
    def path(self) -> Path:
        return self._path

    def acquire(self) -> bool:
        """Take the lock. False means another live process holds it."""
        self._path.parent.mkdir(parents=True, exist_ok=True)
        handle = open(self._path, "a+", encoding="utf-8")
        try:
            if msvcrt is not None:
                handle.seek(_LOCK_BYTE_OFFSET)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:  # pragma: no cover - POSIX path, exercised on non-Windows machines
                fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            handle.close()
            return False

        # Held. Record who, for the human and for the refused process's log line.
        handle.seek(0)
        handle.truncate()
        started = self._clock().isoformat(timespec="seconds")
        handle.write(
            f"pid={os.getpid()} started={started}\n"
            "held by a live orchestrator run; released automatically when it exits\n"
        )
        handle.flush()
        self._handle = handle
        return True

    def holder(self) -> str:
        """Whatever the lock file says about its holder. Informational only."""
        try:
            text = self._path.read_text(encoding="utf-8").splitlines()
            return text[0] if text else "unknown"
        except OSError:
            return "unknown"

    def release(self) -> None:
        if self._handle is None:
            return
        try:
            if msvcrt is not None:
                self._handle.seek(_LOCK_BYTE_OFFSET)
                msvcrt.locking(self._handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:  # pragma: no cover - POSIX path
                fcntl.flock(self._handle.fileno(), fcntl.LOCK_UN)
        except OSError:  # pragma: no cover - the OS will release at exit anyway
            pass
        self._handle.close()
        self._handle = None

    def __enter__(self) -> "InstanceLock":
        if not self.acquire():
            raise RuntimeError(f"another instance holds {self._path} ({self.holder()})")
        return self

    def __exit__(self, *exc: object) -> None:
        self.release()


# ================================================================================
# The run log
# ================================================================================


def first_poll_lookback_seconds(
    last_alive: Optional[datetime],
    now: datetime,
    floor_seconds: int = 900,
    ceiling_seconds: int = 86400,
) -> int:
    """Session-gap-sized X first-poll lookback (ruling 2026-08-26).

    The fixed 15-minute window silently lost every post made between sessions
    (~17.5h overnight). The gap since the system was last alive (the newest
    audit record) is the honest window, floored at 15 minutes so a mid-session
    bounce re-reads almost nothing, and capped at 24h because X bills per post
    returned — the cap is the ruled bound on what a long-idle restart may buy.
    A fresh data directory (no records) gets the ceiling: there is no earlier
    session to be continuous with.
    """
    if last_alive is None:
        return ceiling_seconds
    gap = (now - last_alive).total_seconds()
    return int(min(max(gap, floor_seconds), ceiling_seconds))


def last_ok_polls(path: Path, source_ids: Iterable[str]) -> dict[str, datetime]:
    """When each source was last read successfully, from the run log's own
    ``<time> POLL <source> ok ...`` lines (human ruling 2026-12-29: the Trump
    mirror's first read starts at its last successful read).

    The newest audit record is not that time: rows written after the close (a
    late backfill, 2026-12-29 17:14 ET) are newer than the last read, and a
    look-back measured from them skips what was posted in between. A source
    with no such line is left out, never guessed: its reader then falls back
    to its own ceiling. A missing log is a fresh directory and gives nothing;
    a log that cannot be read is reported.
    """
    wanted = set(source_ids)
    found: dict[str, datetime] = {}
    if not wanted or not path.exists():
        return found
    try:
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    except OSError as error:
        datahealth.report("X reads", f"the run log could not be read for the last successful reads "
                                     f"({type(error).__name__}); each X account reads its full look-back")
        return found
    for line in reversed(lines):
        parts = line.split(" ", 4)
        if len(parts) < 4 or parts[1] != "POLL" or parts[3] != "ok" or parts[2] not in wanted:
            continue
        if parts[2] in found:
            continue
        try:
            moment = datetime.fromisoformat(parts[0])
        except ValueError:
            continue
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=timezone.utc)
        found[parts[2]] = moment
        if len(found) == len(wanted):
            break
    return found


class RunLog:
    """Append-only operational event lines. Not the audit trail; never a substitute.

    Format: ``<UTC ISO timestamp> <EVENT> <detail>`` — grep-friendly, tail-friendly,
    and immune to a crash mid-write corrupting anything but its own last line.
    """

    def __init__(
        self,
        path: Path,
        clock: Optional[Callable[[], datetime]] = None,
        observer: Optional[Callable[[str, str], None]] = None,
    ) -> None:
        self._path = path
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        #: Sees every (event, detail) after the write (alerting, 2026-09-02).
        #: Failures are swallowed — an observer must never kill the run it
        #: observes, same rule as the log write itself.
        self._observer = observer

    @property
    def path(self) -> Path:
        return self._path

    def note(self, event: str, detail: str = "") -> None:
        """Append one event line. An unwritable log must not kill the run it logs."""
        stamp = self._clock().isoformat(timespec="seconds")
        line = f"{stamp} {event} {detail}".rstrip()
        try:
            self._path.parent.mkdir(parents=True, exist_ok=True)
            with open(self._path, "a", encoding="utf-8") as handle:
                handle.write(line + "\n")
        except OSError as error:  # pragma: no cover - disk-full territory
            logger.error("could not write run log line %r: %s", line, error)
        if self._observer is not None:
            try:
                self._observer(event, detail)
            except Exception:  # noqa: BLE001
                logger.exception("run log observer failed on %s", event)

    def tail(self, count: int = 5) -> list[str]:
        if not self._path.exists():
            return []
        lines = self._path.read_text(encoding="utf-8").splitlines()
        return lines[-count:]

    def last(self, event: str) -> Optional[str]:
        """The most recent line for one event type, or None."""
        if not self._path.exists():
            return None
        for line in reversed(self._path.read_text(encoding="utf-8").splitlines()):
            parts = line.split(" ", 2)
            if len(parts) >= 2 and parts[1] == event:
                return line
        return None


# ================================================================================
# Session bounds
# ================================================================================


#: The exchange calendar the session gates on (sweep 2026-11-10: the Nov 26
#: closure and the Nov 27 13:00 close). Installed by the session entry point;
#: None: weekdays 09:30-16:00, as before.
_CALENDAR = None


def install_calendar(calendar) -> None:
    global _CALENDAR
    _CALENDAR = calendar


def session_bounds(now: datetime) -> tuple[datetime, datetime]:
    """Today's regular-session open and close as UTC instants.

    Computed in America/New_York at the moment of asking, which is what makes the
    scheduled task safe to trigger from any machine timezone: the trigger only has to
    be *early enough*, and the run gates itself on these bounds. Reuses the scanner
    module's market constants so there is exactly one definition of the session.
    With a calendar installed, an early close ends the session early; a calendar
    that cannot be read (an assumed session) keeps the regular day, so exits stay
    watched to the regular close.
    """
    local = now.astimezone(MARKET_TIMEZONE)
    session = _CALENDAR.session(local.date()) if _CALENDAR is not None else None
    if session is not None and not session.assumed:
        return session.open.astimezone(timezone.utc), session.close.astimezone(timezone.utc)
    open_local = local.replace(
        hour=MARKET_OPEN.hour, minute=MARKET_OPEN.minute, second=0, microsecond=0
    )
    close_local = local.replace(
        hour=MARKET_CLOSE.hour, minute=MARKET_CLOSE.minute, second=0, microsecond=0
    )
    return (
        open_local.astimezone(timezone.utc),
        close_local.astimezone(timezone.utc),
    )


def is_trading_weekday(now: datetime) -> bool:
    """A session day: the exchange calendar when one is installed (a holiday
    is no session: no research spend, no quote-gap cards, no close card;
    sweep 2026-11-10), else weekdays only."""
    if _CALENDAR is not None:
        return _CALENDAR.is_session(now.astimezone(MARKET_TIMEZONE).date())
    return now.astimezone(MARKET_TIMEZONE).weekday() < 5


# ================================================================================
# Mirror health
# ================================================================================


def _trading_days_between(start, end) -> int:
    """Trading days strictly after ``start`` up to and including ``end``: the
    exchange calendar's sessions when one is installed, else weekdays.

    A holiday is no trading day (human ruling 2026-12-29, the Trump mirror
    fault). Counting weekdays made the Dec 25 closure a day of silence, so
    Monday 2026-12-28 read "silent for 2 trading days (last delivery
    2026-12-24)" before its first poll; Thanksgiving did the same on 11-27.
    A calendar that cannot be read answers weekdays, as before."""
    if end <= start:
        return 0
    count = 0
    cursor = start
    while cursor < end:
        cursor = cursor + timedelta(days=1)
        if _CALENDAR.is_session(cursor) if _CALENDAR is not None else cursor.weekday() < 5:
            count += 1
    return count


def mirror_silence(
    audit: AuditLog,
    signals_config,
    now: datetime,
    default_threshold_trading_days: int = 2,
) -> list[str]:
    """Mirror sources that have delivered nothing for too many trading days.

    Silence is ambiguous by nature — the principal may be quiet, or the bot may be
    dead — so this produces a warning for a human to disambiguate, never an action.
    The baseline for a mirror that has never delivered is the first record in the
    log: a fresh system is not "silent", it is new.
    """
    last_delivery: dict[str, datetime] = {}
    first_record: Optional[datetime] = None
    for record in audit.records():
        if first_record is None or record.recorded_at < first_record:
            first_record = record.recorded_at
        signal = getattr(record, "signal", None)
        delivered_by = getattr(signal, "delivered_by", None) if signal else None
        if delivered_by:
            seen = last_delivery.get(delivered_by)
            if seen is None or record.recorded_at > seen:
                last_delivery[delivered_by] = record.recorded_at
    if first_record is None:
        return []  # nothing has ever run; there is no silence to measure

    messages: list[str] = []
    for klass in signals_config.classes.values():
        for source in klass.sources:
            if not source.mirror_of:
                continue
            threshold = (
                source.silence_warning_trading_days
                or default_threshold_trading_days
            )
            last = last_delivery.get(source.id)
            baseline = last or first_record
            gap = _trading_days_between(baseline.date(), now.date())
            if gap < threshold:
                continue
            if source.silence_note:
                # A human has already said what this mirror's silence means
                # (ruling 2026-09-16): state it, do not raise an alarm.
                messages.append(
                    f"mirror {source.id} ({source.handle}) has relayed nothing with "
                    f"a valid marker for {gap} trading days"
                    + (f" (last delivery {last.date().isoformat()})" if last else "")
                    + f" — {source.silence_note}"
                )
                continue
            if last is None:
                messages.append(
                    f"mirror {source.id} ({source.handle}) has NEVER delivered a "
                    f"post in {gap} trading days of records — the bot may be dead, "
                    f"misconfigured, or {source.mirror_of} may be quiet; a human "
                    f"should check which"
                )
            else:
                messages.append(
                    f"mirror {source.id} ({source.handle}) has been silent for "
                    f"{gap} trading days (last delivery "
                    f"{last.date().isoformat()}) — {source.mirror_of} may be "
                    f"quiet, or the bot may be dead; a human should check which"
                )
    return messages


# ================================================================================
# The health report
# ================================================================================


def _cost_line(checks: Preflight, moment: datetime) -> str:
    """Today / yesterday / month-to-date estimated research spend, from the log.

    Rejected passes are included — they were paid for. Estimates only; the
    weekly console reconciliation is the truth.
    """
    day_start = datetime.combine(moment.date(), time.min, tzinfo=timezone.utc)
    month_start = day_start.replace(day=1)
    today = checks.audit.research_cost_between(day_start)
    yesterday = checks.audit.research_cost_between(
        day_start - timedelta(days=1), day_start
    )
    month = checks.audit.research_cost_between(month_start)
    return (
        f"est. research cost: today ${today:.2f}  |  yesterday ${yesterday:.2f}"
        f"  |  month-to-date ${month:.2f}  (estimates; console bill is truth)"
    )


def _fmt_position(position: TrackedPosition, now: datetime) -> str:
    reviewed = (
        position.last_review_at.date().isoformat()
        if position.last_review_at
        else "never"
    )
    flags = ""
    if position.close_verdict:
        flags = "  CLOSE VERDICT PENDING"
    if position.pending_exit:
        flags += f"  exiting ({position.pending_exit})"
    if position.review_trimmed:
        flags += "  trimmed"
    return (
        f"  {position.decision_id}  {position.symbol:<6} {position.quantity:>6} "
        f"@ {position.entry_price}  stop {position.stop_price}  "
        f"leash {position.days_held(now)}/{position.leash_days}d "
        f"({position.time_horizon})  reviewed {reviewed}{flags}\n"
        f"{_fmt_management(position, now)}{_fmt_lots(position)}"
    )


def _fmt_lots(position: TrackedPosition) -> str:
    """One position, many lots (ruling 2026-09-16): the lots and the convergent
    signals recorded on the position, when there are any to show."""
    lots = getattr(position, "lots", ()) or ()
    convergence = getattr(position, "convergence", ()) or ()
    if len(lots) < 2 and not convergence:
        return ""
    parts = []
    if len(lots) >= 2:
        parts.append(
            "lots: "
            + " | ".join(
                f"{lot.decision_id[:8]} {lot.quantity}@{lot.entry_price} "
                f"({lot.family or lot.source_id}, {lot.confidence})"
                for lot in lots
            )
        )
    if convergence:
        last = convergence[-1]
        parts.append(
            f"convergence: {len(convergence)} held add decision(s), last "
            f"{last.source_id} -> {last.verdict}"
        )
    return "\n           " + "  ".join(parts)


def _fmt_management(position: TrackedPosition, now: datetime) -> str:
    """The management-state line (ruling 2026-09-02): what the last review
    actually said, so active management is VISIBLE rather than inferred from a
    stop price."""
    if not position.last_review_validity:
        verdict = "unreviewed" if position.last_review_at is None else (
            "last review returned no verdict (held on guardrails)"
        )
        return f"           managed: {verdict}"
    would_open = {True: "yes", False: "NO", None: "n/a"}[
        position.last_review_would_open
    ]
    resolution_date = (
        position.resolution_date.isoformat()
        if position.resolution_date is not None
        else "unstated"
    )
    days_left = position.leash_days - position.days_held(now)
    return (
        f"           managed: {position.last_review_validity}/"
        f"{position.last_review_progress}/{position.last_review_resolution}  "
        f"would_open_today {would_open}  resolution {resolution_date}  "
        f"{days_left}d to leash"
    )


class CostMeter:
    """Daily research-spend tripwire, same pattern as the X reads counter.

    Accumulates estimated dollars per UTC day; the first time a day's total
    crosses the threshold, exactly one warning goes to ``warn_sink``. Seeded at
    startup with what the audit log says today already cost, so a restart cannot
    reset the tripwire. Estimates only — the console bill is the truth this
    warns ahead of.
    """

    def __init__(
        self,
        threshold_usd: Decimal,
        warn_sink: Optional[Callable[[str], None]] = None,
        clock: Optional[Callable[[], datetime]] = None,
        initial_spent: Decimal = Decimal("0"),
    ) -> None:
        self._threshold = threshold_usd
        self._sink = warn_sink
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._day = self._clock().date()
        self._spent = initial_spent
        # Not pre-warned even when seeded above the threshold: after a mid-day
        # restart the first new pass re-warns once. Twice across a crash beats
        # never.
        self._warned = False

    @property
    def today_spent(self) -> Decimal:
        self._roll()
        return self._spent

    def _roll(self) -> None:
        today = self._clock().date()
        if today != self._day:
            self._day = today
            self._spent = Decimal("0")
            self._warned = False

    def add(self, cost: Optional[Decimal]) -> None:
        """Fold one pass's estimated cost in. None (unpriced, or no pass) is zero."""
        self._roll()
        if cost is None:
            return
        self._spent += cost
        if (
            not self._warned
            and self._threshold > Decimal("0")
            and self._spent > self._threshold
        ):
            self._warned = True
            if self._sink is not None:
                self._sink(
                    f"estimated research spend today ${self._spent:.2f} crossed "
                    f"the ${self._threshold:.2f}/day warning threshold "
                    f"(orchestrator.yaml daily_cost_warning_usd); estimates from "
                    f"research.yaml pricing — reconcile against the console bill"
                )


def _pending_settlement_items(checks):
    from orchestrator.recovery import pending_settlement

    return pending_settlement(checks.audit)


def _pending_lines(checks) -> list[str]:
    """Pending settlement is not unmanaged exposure (2026-08-27). An order
    approved (or submitted) whose fill is not yet recorded is a transient — a
    snapshot taken mid-flight, or a broker that could not be asked at startup.
    A line that KEEPS appearing is the actionable one: recovery could not
    resolve it, and a human should look at the venue."""
    pending = _pending_settlement_items(checks)
    if not pending:
        return []
    lines = [
        f"pending settlement: {len(pending)} order(s) approved with no fill "
        f"recorded — transient mid-flight; persistent means recovery could not "
        f"reach the venue",
    ]
    lines.extend(f"  - {item.describe()}" for item in pending[:10])
    return lines


def _mechanical_line(checks, state) -> str:
    """The mechanical sleeve's daily line (ruling 2026-08-27): open slots,
    exposure, and — the part that must reach a human — the circuit breaker."""
    session = checks.session
    positions = [
        p for key, p in state.positions.items() if key[0] == "mechanical"
    ]
    exposure = sum((p.exposure for p in positions), Decimal("0"))
    if session.mechanical_halted:
        breaker = (
            "BREAKER TRIPPED - new entries halted, positions ride; human "
            "review required (reset mechanical_halted in session_state.json)"
        )
    else:
        breaker = "breaker clear"
    value = session.mechanical_virtual_cash
    ledger = (
        f"ledger {value} + open {exposure}"
        if value is not None
        else "ledger unseeded (no entries yet)"
    )
    return (
        f"mechanical: {len(positions)} positions, {ledger}, deployed today "
        f"{state.mechanical_deployed_today}  |  {breaker}"
    )


def _cash_management_line(checks) -> str:
    """Parked cash made visible (2026-09-03): what the gate holds in the
    cash-management sleeve against what the audit log says the sweeper owns.
    Accrued = market value minus cost — mark-to-market; the ETF distributes
    monthly, so between distributions this is the accrual estimate."""
    symbol = checks.gate.limits.cash_management.symbol
    position = checks.gate.state.position(("cash_management", symbol))
    logged = checks.audit.strategy_open_positions("cash_sweep").get(symbol)
    log_units = logged[0] if logged else Decimal("0")
    if position is None or position.quantity <= 0:
        line = f"cash management ({symbol}): nothing parked"
        if log_units > 0:
            line += f"  [LOG SAYS {log_units} units — MISMATCH, needs a human]"
        return line
    accrued = position.market_value - position.cost_basis
    if abs(log_units - position.quantity) <= Decimal("0.000001"):
        match = "log agrees"
    else:
        match = f"LOG SAYS {log_units} units — MISMATCH, needs a human"
    return (
        f"cash management ({symbol}): {position.quantity} units parked, value "
        f"{position.market_value:.2f}, cost {position.cost_basis:.2f}, accrued "
        f"{accrued:+.2f} (mark-to-market; distributions monthly)  [{match}]"
    )


def _baseline_line(checks) -> str:
    """The baseline sleeve's line (ruling 2026-09-18): what is held against
    the target, its P&L labelled as beta, the weekly cadence, and — the part
    that must reach a human — the freeze while the kill switch is tripped."""
    limits = checks.gate.limits
    config = limits.baseline_sleeve
    weight = limits.portfolio.sleeves.baseline
    state = checks.gate.state
    if weight <= 0 or not config.enabled:
        return (
            f"baseline ({config.symbol}): inactive (weight {weight:.0%}, "
            f"enabled {config.enabled})"
        )
    session = checks.session
    cadence = f"weekly check {session.baseline_week_checked or 'not yet run'}"
    if session.baseline_rebalancing:
        cadence += " (rebalance in progress)"
    frozen = (
        "  |  FROZEN: kill switch tripped - no rebalance, no unwind until manual reset"
        if checks.gate.kill_switch_tripped
        else ""
    )
    position = state.position(("baseline", config.symbol))
    logged = checks.audit.strategy_open_positions("baseline").get(config.symbol)
    log_units = logged[0] if logged else Decimal("0")
    target = state.nav * weight
    if position is None or position.quantity <= 0:
        line = (
            f"baseline ({config.symbol}): nothing held; target {weight:.0%} of NAV "
            f"= {target:.2f}; {cadence}"
        )
        if log_units > 0:
            line += f"  [LOG SAYS {log_units} units — MISMATCH, needs a human]"
        return line + frozen
    if abs(log_units - position.quantity) <= Decimal("0.000001"):
        match = "log agrees"
    else:
        match = f"LOG SAYS {log_units} units — MISMATCH, needs a human"
    fraction = position.market_value / state.nav if state.nav > 0 else Decimal("0")
    pnl = position.market_value - position.cost_basis
    return (
        f"baseline ({config.symbol}): {position.quantity} units, value "
        f"{position.market_value:.2f} = {fraction:.1%} of NAV (target {weight:.0%} "
        f"+/-{config.rebalance_band:.0%}), cost {position.cost_basis:.2f}, P&L "
        f"{pnl:+.2f} (market beta, not alpha); {cadence}  [{match}]{frozen}"
    )


def _alerts_line(checks) -> str:
    """Alert delivery, from the status file the alerter writes (ruling
    2026-09-28: 28 silent SMTP failures in three weeks had reached neither
    run.log nor health). Never written = the session has not tried to send."""
    from execution.alerts import Alerter

    status = Alerter.read_status(checks.audit.path.parent / "alerts_status.json")
    if status is None:
        return "alerts: no delivery attempted yet this install (status file absent)"
    success = status.get("last_success") or {}
    failure = status.get("last_failure") or {}
    streak = int(status.get("consecutive_failures", 0))
    parts = [
        f"last delivered {success.get('at')} via {success.get('transport')}"
        if success
        else "NEVER delivered"
    ]
    if failure:
        parts.append(f"last failure {failure.get('at')}: {str(failure.get('detail'))[:120]}")
    if streak:
        parts.append(f"{streak} consecutive failure(s) - needs a human")
    parts.append(f"transports {', '.join(status.get('transports') or []) or 'none'}")
    return "alerts: " + "  |  ".join(parts)


def verdict_funnel(records, sessions: int = 10) -> dict:
    """The last N research sessions' verdict funnel (AGGRESSION / WEEKLY TARGET
    rulings 2026-10-06, both measured before shipping): passes, long verdicts,
    and what became of the longs. Deployment in this book is limited by
    VERDICTS — not by caps, the budget, sizing or the floor — and the health
    and weekly lines say so with these numbers rather than implying otherwise.
    Judged arm only; reads the audit records and nothing about P&L."""
    from audit.records import DecisionRecord, StageRejectionRecord

    by_day: dict = {}
    for record in records:
        research = getattr(record, "research", None)
        if research is None or not isinstance(record, (DecisionRecord, StageRejectionRecord)):
            continue
        if isinstance(record, DecisionRecord) and getattr(record.sizing, "strategy", None) in ("mechanical", "cash_sweep", "baseline", "execution_test", "momentum"):
            continue
        day = record.recorded_at.date().isoformat()
        bucket = by_day.setdefault(day, {"passes": 0, "longs": 0, "approved": 0, "long_fates": {}})
        bucket["passes"] += 1
        if str(getattr(research, "direction", "")) == "long":
            bucket["longs"] += 1
            if isinstance(record, DecisionRecord):
                approved = bool(getattr(getattr(record, "gate", None), "approved", False))
                fate = "approved" if approved else "gate_rejected"
                bucket["approved"] += 1 if approved else 0
            else:
                fate = str(getattr(record, "code", "") or getattr(record, "stage", ""))
            bucket["long_fates"][fate] = bucket["long_fates"].get(fate, 0) + 1
    days = sorted(by_day)[-sessions:]
    total = {"sessions": len(days), "passes": 0, "longs": 0, "approved": 0, "long_fates": {}}
    for day in days:
        total["passes"] += by_day[day]["passes"]
        total["longs"] += by_day[day]["longs"]
        total["approved"] += by_day[day]["approved"]
        for fate, count in by_day[day]["long_fates"].items():
            total["long_fates"][fate] = total["long_fates"].get(fate, 0) + count
    return total


def deployment_line(checks: Preflight, positions: Optional[Iterable[TrackedPosition]] = None) -> str:
    """Judged deployment, stated as what limits it. ``positions`` are the exit
    engine's tracked positions when the caller has them (health); the weekly
    counts the gate's judged-sleeve holdings instead."""
    from risk_gate.state import Sleeve

    if positions is not None:
        tracked = [p for p in positions if not getattr(p, "is_option", False)]
    else:
        held = getattr(checks.gate.state, "positions", {}) or {}
        tracked = [
            key for key in (held.keys() if hasattr(held, "keys") else held)
            if isinstance(key, tuple) and str(key[0]) in ("equity", "Sleeve.EQUITY")
        ]
    try:
        sleeve_nav = checks.gate.sleeve_nav(Sleeve.EQUITY)
        deployed = checks.gate.state.sleeve_exposure(Sleeve.EQUITY)
        fraction = (deployed / sleeve_nav) if sleeve_nav > 0 else Decimal("0")
    except Exception:  # noqa: BLE001 - a line, never a failure
        fraction = Decimal("0")
    funnel = verdict_funnel(checks.audit.records())
    fates = ", ".join(f"{k}={v}" for k, v in sorted(funnel["long_fates"].items())) or "none"
    return (
        f"judged deployment: {len(tracked)} positions, {fraction:.1%} of the judged sleeve — "
        f"VERDICT-LIMITED (last {funnel['sessions']} sessions: {funnel['passes']} research passes, "
        f"{funnel['longs']} long verdicts, {funnel['approved']} approved; long fates: {fates}); "
        f"caps, budget, sizing and the floor did not bind"
    )


def health_report(
    checks: Preflight,
    positions: Iterable[TrackedPosition],
    run_log: RunLog,
    now: Optional[datetime] = None,
) -> str:
    """One screen: what is held, what protects it, and whether the runs are firing.

    Read-only by construction — everything here is derived from the preflight (which
    only reads), the replayed positions (in-memory), and file tails.
    """
    moment = now or checks.clock()
    state = checks.gate.state
    tracked = list(positions)

    lines = [
        f"AGENTIC health — {moment.isoformat(timespec='seconds')}",
        "",
        f"mode: {'PAPER' if checks.paper else 'LIVE - REAL MONEY'}"
        f"  |  kill switch: "
        f"{'TRIPPED - opening orders halted' if checks.gate.kill_switch_tripped else 'clear'}",
        f"cash {state.cash}  |  NAV {state.nav}  |  "
        f"drawdown {state.drawdown():.2%} (high-water {state.high_water_mark})",
        f"sleeves: equity {_sleeve_label(checks.gate.limits.portfolio.sleeves.equity)}, "
        f"momentum {_sleeve_label(checks.gate.limits.portfolio.sleeves.momentum)}, "
        f"aggressive {_sleeve_label(checks.gate.limits.portfolio.sleeves.aggressive)}, "
        f"mechanical {_sleeve_label(checks.gate.limits.portfolio.sleeves.mechanical)}, "
        f"baseline {_sleeve_label(checks.gate.limits.portfolio.sleeves.baseline)}, "
        f"prediction {_sleeve_label(checks.gate.limits.portfolio.sleeves.prediction)}",
        _mechanical_line(checks, state),
        _baseline_line(checks),
        _cash_management_line(checks),
        f"deployed today: {state.deployed_today}  |  research budget: "
        f"{checks.budget.spent} of {checks.budget.max_per_day} spent for "
        f"{checks.budget.day}",
        deployment_line(checks, tracked),
        _cost_line(checks, moment),
        _alerts_line(checks),
        f"broker permits: {checks.permissions.describe()}"
        + (
            "  [EXCEEDS the code - schema is the enforcement]"
            if checks.permissions.excess_permissions()
            else "  [matched]"
        ),
        "",
        f"open positions: {len(tracked)}",
    ]
    lines.extend(_fmt_position(position, moment) for position in sorted(
        tracked, key=lambda item: item.decision_id
    ))

    # Pending settlement is computed first and EXCLUDED from unmanaged: a
    # position whose fill simply has not been recorded yet has an audit trail,
    # and calling it "no audit trail — needs a human" is a false alarm
    # (2026-08-27). What is left in unmanaged is the real thing: exposure
    # nothing in the log accounts for at all.
    pending = _pending_lines(checks)
    pending_symbols = {
        item.symbol for item in _pending_settlement_items(checks)
    }
    unmanaged = unmanaged_exposure(
        checks.gate, tracked, pending_symbols=pending_symbols
    )
    for symbol, quantity in sorted(unmanaged.items()):
        lines.append(
            f"  UNMANAGED  {symbol:<6} {quantity:>6} units held at the broker with "
            f"no audit trail — NO STOPS ARMED; needs a human"
        )
    lines.extend(pending)

    last_poll = run_log.last("POLL")
    last_start = run_log.last("STARTED")
    last_error = run_log.last("ERROR")
    lines.extend(
        [
            "",
            f"last EDGAR poll:     {last_poll or 'none on record'}",
            f"last run started:    {last_start or 'none on record'}",
            f"last error:          {last_error or 'none on record'}",
            f"last audit record:   {_last_audit_line(checks.audit)}",
        ]
    )
    return "\n".join(lines)


def _last_audit_line(audit: AuditLog) -> str:
    last = None
    for record in audit.records():
        last = record
    if last is None:
        return "none — the log is empty"
    return f"{last.recorded_at.isoformat(timespec='seconds')} ({last.kind})"
