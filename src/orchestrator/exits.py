"""Exit logic: deterministic guardrails underneath, thesis review on top.

Two layers, deliberately unequal
--------------------------------
Layer 1 is deterministic Python — a max-loss stop, a time stop, and a trailing
ratchet beneath both, checked against live prices every loop cycle. No LLM anywhere
in it.

Layer 2 is the thesis review: an LLM re-research of each open position
(``research.exit_review``) which receives the original thesis, the invalidation
condition, the expected resolution date and current context, and returns a structured
verdict — validity, progress, resolution, a revised resolution date, hold or close.

Who owns the clock (ruling 2026-08-31)
--------------------------------------
The leash used to come from a three-value horizon bucket, which meant "months" had to
carry everything from two months to two years. It now comes from the research report's
own ``expected_resolution_date``, and a review may revise it. Both are clamped into
per-horizon bounds from ``config/orchestrator.yaml``, and both clamps are measured
FROM ENTRY — never from the review asking, because a ceiling measured from "now" is
not a ceiling. Shortening is free; lengthening needs a verdict that reports the thesis
intact and not stalled. A report that states no date falls back to the horizon bucket.

Two things force a review out of cadence, and neither of them decides anything: a
favourable move past ``review_trigger.up_fraction`` or an adverse move past
``down_fraction``, both measured from the LAST REVIEW'S price rather than from entry so
a position parked above the threshold does not re-trigger every cycle. The trigger's
job is to put the question — has this resolved, is it accelerating, or has the name
re-rated for reasons the thesis never claimed — in front of the review layer. Only the
review answers it.

The ratchet is the backstop under all of that: once a position has gained
``ratchet.arm_at_gain``, its stop follows the high-water mark at ``trail_fraction``
and never falls again. It is not a profit target — it cannot fire on a position that
has not first run — and it exists only because reviews are periodic and prices are
not. Its high-water mark is persisted in session state: a mark that reset to entry on
restart would silently loosen the stop, which is the wrong direction to fail in.

The asymmetry is the design. The review layer decides *well*; the guardrail layer
decides *always*. A failed or malformed review is a hold — closing on bad data is
trading on bad data — and that default is only safe because the guardrails do not care
whether the review layer works. A position can never become unexitable because the
LLM is down; the worst a dead review layer costs is the difference between a
thoughtful exit and a mechanical one.

The one dependency both layers share is a price: an exit order needs a limit, and a
limit needs a quote. A dead price source therefore does block exits — an unpriced
sell order cannot be constructed, and the schema is right to refuse one — so a
guardrail breach with no quote is logged and retried every cycle until a quote
returns.

Exits are decisions too
-----------------------
Every close attempt routes through ``RiskGate.submit`` sell-to-close validation like
any other order — never beyond held quantity, permitted while the kill switch is
halted (a halt stops exposure growing; it does not trap the account in its
positions). Every attempt writes an ``ExitRecord`` under the entry's ``decision_id``,
every review writes a ``ThesisReviewRecord``, the closing fill writes a sell-side
``FillRecord``, and a fully-closed position writes the ``OutcomeRecord`` that finally
turns the source's hit rate from "not yet available" into a number — via
``AuditLog.record_outcome``, which credits the ``CredibilityTracker`` directly.

Restarts
--------
Tracked positions are rebuilt from the audit log at startup (``replay``): a decision
that was approved and filled, with no outcome, is an open position, and its thesis,
invalidation condition, entry cost and fills are all in the trail. Stops are re-derived
from config at replay (a mid-position config change moves them; the config is the
human-owned statement of intent, so it wins). A close verdict from a previous session's
review is restored from the trail too, so a "close" the process died before executing
is not forgotten.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta
from decimal import ROUND_DOWN, Decimal
from typing import Collection, Iterable, Optional

from audit.log import AuditLog, AuditLogError
from audit.records import (
    AuditTrail,
    ExitReason,
    ReviewOutcome,
    StageRejectionRecord,
    long_term_boundary,
)
from orchestrator.registry import family_of
from research.add_decision import ADD_HOLD_CODES, HeldPositionContext, LotContext
from execution.base import BrokerAdapter, BrokerError
from orchestrator.vote import VoteRules, run_review_vote, _sum_usage as _sum_vote_usage
from research.exit_review import (
    ExitAction,
    ExitReview,
    ExitReviewPass,
    PositionUnderReview,
    ThesisResolution,
    ThesisValidity,
)
from risk_gate.gate import ApprovedOrder, RiskGate
from risk_gate.state import Sleeve
from risk_gate.rejections import Rejection, RejectionCode
from risk_gate.schema import (
    EquityBuyOrder,
    EquitySellToCloseOrder,
    LimitExecution,
    OptionBuyToOpenOrder,
    OptionSellToCloseOrder,
    parse_order,
)
from signals import Signal, SignalClass
from signals.filers import same_filer

from orchestrator.budget import ResearchBudget
from orchestrator.config import ExitsConfig
from orchestrator.pipeline import PriceSource, WorkingOrder
from orchestrator.quotes import MAIN_BOOK_WIDE, QuoteReader

ZERO = Decimal("0")
CENTS = Decimal("0.01")

#: How far ahead of the long-term tax boundary the review is told about it
#: (ruling 2026-09-02). Only positions with an unrealised gain inside this
#: window carry the factor — a loss has nothing to defer.
TAX_FACTOR_WINDOW_DAYS = 45

logger = logging.getLogger("orchestrator.exits")


@dataclass(slots=True)
class Lot:
    """One entry into a position (ruling 2026-09-16: one position, many lots).

    Kept for cost basis and tax lots — each lot resolves to its OWN decision
    record with its own realised P&L and its own long-term boundary — and for
    attribution, which has to say which originating signal each entry was.
    The position's stop and leash are one; the lots are where the money came
    from. Sells relieve lots FIFO, the broker's default tax-lot method.
    """

    decision_id: str
    signal_id: str
    source_id: str
    family: str
    quantity: Decimal
    entry_quantity: Decimal
    entry_price: Decimal
    entry_cost: Decimal
    opened_at: datetime
    confidence: int
    thesis: str
    invalidation_condition: str
    time_horizon: str
    resolution_date: Optional[date]
    stop_fraction: Optional[Decimal]
    content: str
    filer: str = ""
    proceeds: Decimal = ZERO


@dataclass(frozen=True, slots=True)
class ConvergenceNote:
    """A signal on a held name that was researched as an add decision and did
    NOT add (ruling 2026-09-16, rule 4): recorded on the position so the review
    prompt and health can show who else spoke. Restored at replay from the
    stage-rejection records carrying an AddSnapshot."""

    decision_id: str
    signal_id: str
    source_id: str
    family: str
    recorded_at: datetime
    verdict: str
    confidence: Optional[int] = None

    def line(self) -> str:
        confidence = f" at confidence {self.confidence}" if self.confidence is not None else ""
        return (
            f"{self.recorded_at.date().isoformat()}: {self.source_id} "
            f"({self.family or 'unknown family'}) — add decision: {self.verdict}{confidence}"
        )


@dataclass(slots=True)
class TrackedPosition:
    """An open position and everything needed to close it well.

    The gate's own ``Position`` holds the money arithmetic; this holds the *story* —
    which decision opened it, on what thesis, with what invalidation condition — plus
    the two stops frozen at entry. One tracked position per decision, even when the
    gate has merged same-symbol holdings, so P&L and credibility resolve back to the
    signal that actually called it.
    """

    decision_id: str
    symbol: str
    #: Units this decision still holds (the gate's merged position may hold more).
    #: Decimal: equity positions may be fractional.
    quantity: Decimal
    entry_quantity: Decimal
    entry_price: Decimal
    #: Total cash the entry fills committed. P&L closes against this.
    entry_cost: Decimal
    opened_at: datetime
    signal_id: str
    source_id: str
    #: Verbatim original signal content, for the review prompt's fenced block.
    content: str
    thesis: str
    invalidation_condition: str
    time_horizon: str
    confidence: int
    #: Layer-1 stops. The stop begins at entry x (1 - max_loss_fraction) and only
    #: ever rises, via the ratchet; the leash is days-from-entry, from the report's
    #: expected resolution date where it stated one.
    stop_price: Decimal
    leash_days: int
    #: What the entry pass (or the latest review) expects. None = no date stated,
    #: leash came from the horizon fallback.
    resolution_date: Optional[date] = None
    #: The stop distance this position was OPENED with (ruling 2026-09-02):
    #: k x ATR clamped, from the sizing proposal. None = the fixed
    #: max_loss_fraction regime — every position opened before the ruling, every
    #: option, and any entry whose ATR data was missing. Frozen at entry: a held
    #: position never re-derives its stop (INTC keeps its 15%).
    stop_fraction: Optional[Decimal] = None
    #: Highest mark seen while holding — the ratchet's anchor. Persisted across
    #: restarts; a reset to entry would loosen an armed stop back down.
    high_water_price: Optional[Decimal] = None
    #: True once the ratchet has taken over the stop, so an exit can name the
    #: right reason.
    stop_is_trailing: bool = False
    #: The mark at the last review. Triggers debounce from here, not from entry,
    #: so a position sitting above the threshold does not re-trigger every cycle.
    last_review_price: Optional[Decimal] = None
    #: Non-empty when an out-of-cadence review is owed and has not run yet.
    review_due_reason: str = ""
    #: What owes it: "price" or "filer_event". Chooses the prompt's framing.
    review_due_kind: str = ""
    #: Who filed the disclosure this position was opened on, when the entry
    #: signal had one (congressional member / 13F fund). Empty for post-driven
    #: positions. A NEW disclosure by this filer in this name forces a review
    #: (ruling 2026-09-01).
    originating_filer: str = ""
    #: The opening signal's latency class ("class_1" / "class_2" / "class_3";
    #: empty on positions restored from records that predate the stamp). A
    #: Class 1 position's leash clamps into the fast-class bounds (ruling
    #: 2026-09-18); empty reads as not-Class-1, the pre-ruling behaviour.
    signal_class: str = ""
    #: Accumulated proceeds from closing fills.
    proceeds: Decimal = ZERO
    last_review_at: Optional[datetime] = None
    #: A review said close (or its invalidation triggered) but the order has not
    #: completed yet. Durable intent: re-attempted every cycle until the position is
    #: flat, and restored from the audit trail after a restart.
    close_verdict: bool = False
    close_detail: str = ""
    #: WHY the standing close verdict closes (2026-09-15): invalidated, displaced,
    #: or resolved-without-continuation. Carried so a re-fire on a later cycle
    #: (no quote, broker down, restart) records the same reason the review earned.
    close_reason: ExitReason = ExitReason.THESIS_INVALIDATED
    #: The trim half of scaling (ruling 2026-09-02) has fired: a partial-resolution
    #: verdict on a profitable position sold its configured fraction. At most once
    #: per position; set on the trim FILL and restored from the trail's submitted
    #: review_trim exits at replay.
    review_trimmed: bool = False
    #: The last review's verdict, kept on the position so active management is
    #: VISIBLE in health rather than inferred from a stop price (ruling
    #: 2026-09-02). Empty/None until the first review; restored at replay.
    last_review_validity: str = ""
    last_review_progress: str = ""
    last_review_resolution: str = ""
    last_review_would_open: Optional[bool] = None
    #: Broker id of a working exit order, if one is out. Blocks duplicate exits.
    pending_exit: Optional[str] = None
    #: "equity" or "option" — options carry an expiration and a share multiplier,
    #: and their close orders need the full contract identity (entry_order).
    instrument_kind: str = "equity"
    expiration: Optional[date] = None
    multiplier: int = 1
    #: Bought under short_dated_dte days to expiry (ruling 2026-09-15): closes
    #: at the short-dated T-1 window. Rebuilt at replay from expiry and entry.
    short_dated: bool = False
    #: The parsed opening order, kept so an option close can be built with the
    #: exact contract identity the entry carried. None for equity.
    entry_order: Optional[object] = None
    #: Add decisions (ruling 2026-09-16). The family of the signal that OPENED
    #: the position (the combined cap widens one band for an independent
    #: family); the lots when the position has more than one entry (empty =
    #: a single lot, described by the fields above); and the convergent
    #: signals that were researched as add decisions and held.
    originating_family: str = ""
    lots: list[Lot] = field(default_factory=list)
    convergence: list[ConvergenceNote] = field(default_factory=list)
    #: The gate sleeve an EQUITY position lives in: "equity" (judged) or,
    #: since the risk-on redirect (2026-10-08), "aggressive". Options are
    #: always keyed ("option", symbol).
    sleeve: str = "equity"

    @property
    def key(self) -> tuple[str, str]:
        if self.instrument_kind == "option":
            return ("option", self.symbol)
        return (self.sleeve or "equity", self.symbol)

    @property
    def lot_count(self) -> int:
        return max(1, len(self.lots))

    @property
    def is_option(self) -> bool:
        return self.instrument_kind == "option"

    def days_held(self, now: datetime) -> int:
        return (now.date() - self.opened_at.date()).days


@dataclass(frozen=True, slots=True)
class _WorkingExit:
    """A sell-to-close the broker has accepted and not yet finished with."""

    broker_order_id: str
    approved: ApprovedOrder
    position: TrackedPosition
    reason: ExitReason
    detail: str


def review_close_reason(
    invalidation_triggered: Optional[bool],
    validity: Optional[str],
    resolution: Optional[str],
    continuation_thesis: Optional[str],
) -> ExitReason:
    """The exit reason a closing review earns, from the review's own findings
    (2026-09-15). Precedence follows the contradiction rules: a dead thesis is
    an invalidation; a displaced one is rule 2; a resolved one with no new bet
    written down is rule 3; anything else is an explicit close on a thesis the
    review still calls intact — the model's own judgment, REVIEW_CLOSE (ruled
    the same day), the category the exit-authority probation grades. Takes the
    raw fields rather than an ExitReview so startup replay can rebuild the
    reason from a ThesisReviewRecord the same way."""
    if invalidation_triggered or validity == str(ThesisValidity.INVALIDATED):
        return ExitReason.THESIS_INVALIDATED
    if validity == str(ThesisValidity.DISPLACED):
        return ExitReason.THESIS_DISPLACED
    if resolution == str(ThesisResolution.SUBSTANTIAL) and not (
        continuation_thesis or ""
    ).strip():
        return ExitReason.THESIS_RESOLVED
    return ExitReason.REVIEW_CLOSE


class ExitEngine:
    """Owns open-position tracking, both exit layers, and exit settlement."""

    def __init__(
        self,
        *,
        gate: RiskGate,
        adapter: BrokerAdapter,
        audit: AuditLog,
        prices: PriceSource,
        review_pass: ExitReviewPass,
        budget: ResearchBudget,
        config: ExitsConfig,
        clock,
        credibility=None,
        cost_sink=None,
        option_prices=None,
        bids: Optional[Callable[[str], Optional[Decimal]]] = None,
        sides: Optional[Callable[[str], Optional[tuple[Decimal, Decimal]]]] = None,
        last_trade: Optional[Callable[[str], Optional[Decimal]]] = None,
        close_before_expiry_days: Optional[int] = None,
        short_dated_dte: Optional[int] = None,
        short_dated_close_before_expiry_days: Optional[int] = None,
        trigger_down_of_stop: Decimal = Decimal("0.66"),
        sizing_floor: Optional[int] = None,
        min_reward_risk: Optional[Decimal] = None,
        opportunity_context: Optional[Callable[[], Optional[str]]] = None,
        vote_config: Optional["SelfConsistencyConfig"] = None,
        sleeve: str = "equity",
        trail_from_entry: bool = False,
        fixed_leash_days: Optional[int] = None,
        reviews_enabled: bool = True,
    ) -> None:
        self._gate = gate
        self._adapter = adapter
        self._audit = audit
        #: Self-consistency vote on reviews (ruling 2026-10-07): a first
        #: verdict that would close or trim buys k more; majority action.
        self._vote_config = vote_config
        #: Sleeve scope (risk-on redirect, 2026-10-08). The judged engine is
        #: "equity" with every default below; the aggressive sleeve runs its
        #: own instance: its gate keys, a stop that trails from entry at the
        #: position's ATR distance, a fixed time cap, and no LLM reviews.
        self._sleeve = sleeve
        self._trail_from_entry = trail_from_entry
        self._fixed_leash_days = fixed_leash_days
        self._reviews_enabled = reviews_enabled
        self._prices = prices
        #: The bid side, for sells (defect 2026-09-28: TPVG's trailing-stop exit
        #: limited at the ask three sessions running on a thin $4.8 BDC in a
        #: falling tape and never printed — the 2026-09-08 unsweep fix had not
        #: reached the judged exit engine). None = the test doubles; the quote
        #: rounded down is then the limit, as before.
        self._bids = bids
        #: Valuations at the mid and stops on the bid or last trade, never the
        #: ask (human ruling 2026-11-04; orchestrator.quotes).
        self._quotes = QuoteReader(prices, sides=sides, last_trade=last_trade, engine=f"{sleeve} exits",
                                   clock=clock, daily=MAIN_BOOK_WIDE)
        #: Called with each review's estimated cost (None = unpriced/no call),
        #: so the daily cost tripwire sees reviews as well as entry passes.
        self._cost_sink = cost_sink
        self._reviews = review_pass
        self._budget = budget
        self._config = config
        self._clock = clock
        self._credibility = credibility
        #: Premium marks for OCC symbols (the chain source's option_mid). None =
        #: no options venue wired; option positions then mark stale and reviews
        #: run without a current price — degraded, never invented.
        self._option_prices = option_prices
        self._close_before_expiry_days = close_before_expiry_days
        #: Short-dated test (ruling 2026-09-15): a contract bought under
        #: short_dated_dte days to expiry closes at T-1, not the standard window.
        self._short_dated_dte = short_dated_dte
        self._short_dated_close_before_expiry_days = short_dated_close_before_expiry_days
        #: The adverse review trigger for ATR-stopped positions, as a fraction
        #: of the position's own stop distance (ruling 2026-09-02) — the
        #: trigger must fire while a decision is still makeable, whatever the
        #: stop. Positions without a stop_fraction keep the config's
        #: down_fraction exactly as before.
        self._trigger_down_of_stop = trigger_down_of_stop
        #: Today's entry rules, stated to every review for the re-underwrite
        #: question (ruling 2026-09-02): the sizing floor and the reward:risk
        #: minimum the ENTRY pipeline enforces now. None degrades to a prompt
        #: that does not state them.
        self._sizing_floor = sizing_floor
        self._min_reward_risk = min_reward_risk
        #: One line about what else the system is looking at (the convergence
        #: registry's active names), for the review dialectic's opportunity-cost
        #: weighing (ruling 2026-09-02). Context only; None = not wired.
        self._opportunity_context = opportunity_context
        self._tracked: dict[str, TrackedPosition] = {}
        self._working: dict[str, _WorkingExit] = {}
        #: (decision_id, disclosure external_id) already recorded — unresearched
        #: disclosures re-emit at startup, and one filing is one event, not one
        #: per drain. Seeded lazily from the log.
        self._filer_events_seen: Optional[set[tuple[str, str]]] = None
        #: Per-position marks restored from session state before replay: the
        #: ratchet's high-water mark and the last review's price. Seeded by
        #: bootstrap; empty means every position starts from its entry price.
        self._persisted_marks: dict[str, dict[str, Decimal]] = {}

    def seed_marks(self, marks: dict[str, dict[str, Decimal]]) -> None:
        """Hand the engine the persisted per-position marks. Call before replay."""
        self._persisted_marks = dict(marks)

    def marks_to_persist(self) -> dict[str, dict[str, Decimal]]:
        """The marks worth carrying across a restart, for the positions still open.

        Pruned to tracked positions on the way out, so the file does not accumulate
        a mark for every position the system has ever held.
        """
        out: dict[str, dict[str, Decimal]] = {}
        for position in self._tracked.values():
            entry: dict[str, Decimal] = {}
            if position.high_water_price is not None:
                entry["high_water_price"] = position.high_water_price
            if position.last_review_price is not None:
                entry["last_review_price"] = position.last_review_price
            if entry:
                out[position.decision_id] = entry
        return out

    @property
    def tracked(self) -> tuple[TrackedPosition, ...]:
        return tuple(self._tracked.values())

    @property
    def working_exits(self) -> tuple[str, ...]:
        return tuple(self._working)

    # -- learning about positions ----------------------------------------------------

    def held_symbols(self) -> frozenset[str]:
        """Symbols with a tracked open position — the pre-filter's answer to
        "is this a sale in a name we hold". Deterministic and local."""
        return frozenset(
            position.symbol.upper() for position in self._tracked.values()
        )

    # -- add decisions (human ruling 2026-09-16) ----------------------------------

    def position_for_symbol(self, symbol: str) -> Optional[TrackedPosition]:
        """The tracked position in a name, matching an option position by its
        underlying — one judged position per symbol counts the underlying."""
        wanted = (symbol or "").strip().upper()
        if not wanted:
            return None
        for position in self._tracked.values():
            held = position.symbol
            if position.is_option and position.entry_order is not None:
                held = position.entry_order.underlying
            if held.upper() == wanted:
                return position
        return None

    def context_for(self, signal: Signal) -> Optional[HeldPositionContext]:
        """The held position a signal names, if any — from the scanner's
        structured tickers, never from the content. First held name wins."""
        raw = signal.metadata.get("tickers") or ""
        for ticker in raw.split(","):
            context = self.context_for_symbol(ticker, signal)
            if context is not None:
                return context
        return None

    def context_for_symbol(
        self, symbol: str, signal: Optional[Signal] = None
    ) -> Optional[HeldPositionContext]:
        position = self.position_for_symbol(symbol)
        if position is None:
            return None
        signal_family = (
            family_of(signal.source_id, signal.signal_class) if signal is not None else ""
        )
        return self._context_of(position, signal_family)

    def _context_of(
        self, position: TrackedPosition, signal_family: str
    ) -> HeldPositionContext:
        moment = self._clock()
        price = self._mark_for(position)
        market_value: Optional[Decimal] = None
        if price is not None:
            market_value = price * position.quantity * position.multiplier
        else:
            gate_position = self._gate.state.position(position.key)
            if gate_position is not None and gate_position.market_value > ZERO:
                market_value = gate_position.market_value
        return HeldPositionContext(
            symbol=position.symbol,
            position_decision_id=position.decision_id,
            instrument_kind=position.instrument_kind,
            opened_at=position.opened_at,
            days_held=position.days_held(moment),
            quantity=position.quantity,
            entry_price=position.entry_price,
            entry_cost=position.entry_cost,
            current_price=price,
            market_value=market_value,
            sleeve_nav=self._gate.sleeve_nav(Sleeve.EQUITY),
            originating_family=position.originating_family
            or family_of(position.source_id, _class_of(position.source_id)),
            signal_family=signal_family,
            source_id=position.source_id,
            thesis=position.thesis,
            invalidation_condition=position.invalidation_condition,
            time_horizon=position.time_horizon,
            confidence_at_entry=position.confidence,
            resolution_date=position.resolution_date,
            leash_days=position.leash_days,
            stop_price=position.stop_price,
            lots=tuple(
                LotContext(
                    decision_id=lot.decision_id,
                    opened_at=lot.opened_at,
                    quantity=lot.quantity,
                    entry_price=lot.entry_price,
                    entry_cost=lot.entry_cost,
                    source_id=lot.source_id,
                    family=lot.family,
                    confidence=lot.confidence,
                    thesis=lot.thesis,
                )
                for lot in self._lots_of(position)
            ),
            reviews=tuple(self._review_lines(position)),
            convergence=tuple(note.line() for note in position.convergence),
        )

    def _lots_of(self, position: TrackedPosition) -> list[Lot]:
        """The position's lots, WITHOUT mutating a single-lot position."""
        if position.lots:
            return list(position.lots)
        return [self._origin_lot(position)]

    def _origin_lot(self, position: TrackedPosition) -> Lot:
        return Lot(
            decision_id=position.decision_id,
            signal_id=position.signal_id,
            source_id=position.source_id,
            family=position.originating_family,
            quantity=position.quantity,
            entry_quantity=position.entry_quantity,
            entry_price=position.entry_price,
            entry_cost=position.entry_cost,
            opened_at=position.opened_at,
            confidence=position.confidence,
            thesis=position.thesis,
            invalidation_condition=position.invalidation_condition,
            time_horizon=position.time_horizon,
            resolution_date=position.resolution_date,
            stop_fraction=position.stop_fraction,
            content=position.content,
            filer=position.originating_filer,
            proceeds=position.proceeds,
        )

    def _materialise_lots(self, position: TrackedPosition) -> None:
        """Turn a single-lot position into an explicit lot list before an add."""
        if not position.lots:
            position.lots.append(self._origin_lot(position))

    def _review_lines(self, position: TrackedPosition, limit: int = 3) -> list[str]:
        """The last few reviews, from the log, for the add-decision prompt."""
        try:
            reviews = self._audit.trail(position.decision_id).reviews
        except Exception:  # noqa: BLE001 - context must never block a pass
            return []
        lines = []
        for review in reviews[-limit:]:
            summary = (review.verdict_reason or review.assessment or "")[:140]
            lines.append(
                f"{review.recorded_at.date().isoformat()}: {review.outcome}; validity "
                f"{review.validity or '?'}/{review.progress or '?'}/"
                f"{review.resolution or '?'}"
                + (f" — {summary}" if summary else "")
            )
        return lines

    def note_add_signal(
        self,
        position_decision_id: str,
        signal: Signal,
        report,
        verdict: str,
        code: str,
        decision_id: str,
    ) -> None:
        """An add decision that did not add (ruling 2026-09-16, rule 4): record
        the signal as convergence on the position and trigger a review that
        sees it. The stage-rejection record is the durable trail; this is the
        in-memory half, restored at replay from that record."""
        position = self._tracked.get(position_decision_id)
        if position is None:
            return
        family = family_of(signal.source_id, signal.signal_class)
        note = ConvergenceNote(
            decision_id=decision_id,
            signal_id=signal.signal_id,
            source_id=signal.source_id,
            family=family,
            recorded_at=self._clock(),
            verdict=verdict,
            confidence=(report.confidence if report is not None else None),
        )
        position.convergence.append(note)
        if verdict == "research_failed":
            return  # the signal arrived; nothing was concluded about it
        detail = (
            f"{signal.source_id} ({family}) signalled {position.symbol} while it was "
            f"held; the add decision was {verdict}"
            + (f" at confidence {report.confidence}" if report is not None else "")
            + f" ({code})"
        )
        # A filer event outranks this flag, like it outranks a price flag: the
        # filing never re-arrives. Anything else yields to the newest question.
        if position.review_due_kind != "filer_event":
            position.review_due_reason = detail
            position.review_due_kind = "add_signal"
        logger.info("review triggered on %s by an add decision: %s", position.symbol, detail)

    def _add_lot(
        self, position: TrackedPosition, working: WorkingOrder, filled: Decimal, price: Decimal
    ) -> None:
        """Join a filled add to its position (ruling 2026-09-16, rule 3): one
        position, a new lot, blended entry, the stop re-derived at the blended
        ATR (applied only where it tightens — Constraint #6), the leash moved to
        the later resolution date of the intact theses."""
        report = working.report
        cost = price * filled * position.multiplier
        self._materialise_lots(position)
        meta = working.signal.metadata
        lot = Lot(
            decision_id=working.decision_id,
            signal_id=working.signal.signal_id,
            source_id=working.signal.source_id,
            family=family_of(working.signal.source_id, working.signal.signal_class),
            quantity=filled,
            entry_quantity=filled,
            entry_price=price,
            entry_cost=cost,
            opened_at=self._clock(),
            confidence=report.confidence,
            thesis=report.thesis,
            invalidation_condition=report.invalidation_condition,
            time_horizon=str(report.time_horizon),
            resolution_date=report.expected_resolution_date,
            stop_fraction=working.proposal.stop_fraction,
            content=working.signal.content,
            filer=(meta.get("representative") or meta.get("fund") or meta.get("filer") or ""),
        )
        position.lots.append(lot)
        position.quantity += filled
        position.entry_quantity += filled
        position.entry_cost += cost
        position.entry_price = position.entry_cost / position.entry_quantity / position.multiplier
        if position.high_water_price is None or price > position.high_water_price:
            position.high_water_price = price
        self._restop(position)
        self._releash(position)
        logger.info(
            "add to %s (%s): lot %d of %s at %s from %s/%s; blended entry %s, stop %s, "
            "leash day %d",
            position.symbol,
            position.decision_id,
            len(position.lots),
            filled,
            price,
            lot.source_id,
            lot.family,
            position.entry_price,
            position.stop_price,
            position.leash_days,
        )

    def _blended_stop_fraction(self, lots: list[Lot]) -> Optional[Decimal]:
        """Capital-weighted stop distance across lots; a lot without an ATR stop
        weighs in at the fixed max_loss_fraction. None when NO lot has one (the
        fixed regime, exactly as before)."""
        if not any(lot.stop_fraction is not None for lot in lots):
            return None
        total = sum((lot.entry_cost for lot in lots), ZERO)
        if total <= ZERO:
            return None
        weighted = sum(
            (
                lot.entry_cost
                * (lot.stop_fraction if lot.stop_fraction is not None else self._config.max_loss_fraction)
                for lot in lots
            ),
            ZERO,
        )
        return weighted / total

    def _restop(self, position: TrackedPosition) -> None:
        """Re-derive the stop at the blended ATR from the blended entry. Applied
        only where it TIGHTENS: an add below the blended entry could otherwise
        loosen the stop the earlier lot was opened with (Constraint #6), and a
        trailing stop already armed never falls."""
        blended = self._blended_stop_fraction(position.lots)
        position.stop_fraction = blended
        derived = self._stop_for(position.entry_price, blended)
        if derived > position.stop_price:
            position.stop_price = derived

    def _releash(self, position: TrackedPosition) -> None:
        """The leash follows the LATER resolution date among the lots' theses
        (rule 3; a review may still shorten it). Clamped into the winning lot's
        horizon bounds, measured from the ORIGINAL entry like every leash."""
        dated = [
            (lot.resolution_date, lot.time_horizon)
            for lot in position.lots
            if lot.resolution_date is not None
        ]
        if not dated:
            return
        latest, horizon = max(dated, key=lambda item: item[0])
        if position.resolution_date is not None and latest <= position.resolution_date:
            return
        proposed = self._leash_for(
            horizon, position.opened_at, latest, position.signal_class
        )
        if proposed <= position.leash_days:
            return
        logger.info(
            "leash on %s moves from day %d to day %d on add (resolution now expected %s)",
            position.symbol,
            position.leash_days,
            proposed,
            latest.isoformat(),
        )
        position.leash_days = proposed
        position.resolution_date = latest
        position.time_horizon = horizon

    @staticmethod
    def _allocate_sale(position: TrackedPosition, units: Decimal, value: Decimal) -> None:
        """Relieve lots FIFO — the broker's default tax-lot method — and book
        each lot's share of the proceeds."""
        remaining = units
        for lot in position.lots:
            if remaining <= ZERO:
                break
            take = min(lot.quantity, remaining)
            if take <= ZERO:
                continue
            lot.quantity -= take
            lot.proceeds += value * take / units
            remaining -= take

    def _lots_summary(self, position: TrackedPosition) -> Optional[str]:
        if len(position.lots) < 2:
            return None
        return "\n".join(
            f"  {index}. {lot.opened_at.date().isoformat()}: {lot.quantity} (of "
            f"{lot.entry_quantity} bought) @ {lot.entry_price} from {lot.source_id}/"
            f"{lot.family or 'unknown'} at confidence {lot.confidence}"
            + (
                f", resolution expected {lot.resolution_date.isoformat()}"
                if lot.resolution_date is not None
                else ""
            )
            + f" — {lot.thesis[:160]}"
            for index, lot in enumerate(position.lots, start=1)
        )

    def _convergence_summary(self, position: TrackedPosition) -> Optional[str]:
        if not position.convergence:
            return None
        return "\n".join(f"  - {note.line()}" for note in position.convergence[-5:])

    def note_disclosures(self, signals: Iterable[Signal]) -> int:
        """Match incoming Class 2/3 disclosures to held positions (ruling 2026-09-01).

        A new disclosure in a held name by the filer whose disclosure ORIGINATED
        the position — a sale, a further purchase, anything — forces a review
        through the same mechanism as the price triggers: queue-jumping, reserved
        budget, capped per day. The trigger's job is to force the question, never
        to answer it: a filer's sale is strong evidence for an exit, and the
        review still decides (they may be taking profit on an entry made earlier
        and cheaper than ours). Every match writes a ``FilerEventRecord`` whether
        or not a flag was already pending, so the trail keeps every filing.

        Runs on the drained queue BEFORE the prefilter — the disclosure may well
        be prefiltered as an entry signal (a sale in a held name goes to research
        as its own question, but e.g. an amount below the floor does not), and a
        position's review must learn about it regardless of what the entry
        funnel decides. Returns the number of events recorded.
        """
        if self._filer_events_seen is None:
            self._filer_events_seen = self._audit.filer_event_keys()
        noted = 0
        for signal in signals:
            if signal.signal_class not in (
                SignalClass.CLASS_2_MOMENTUM,
                SignalClass.CLASS_3_THESIS,
            ):
                continue
            meta = signal.metadata
            filer = (meta.get("representative") or meta.get("fund") or "").strip()
            ticker = (meta.get("ticker") or "").strip().upper()
            if not filer or not ticker:
                continue
            for position in self._tracked.values():
                # An option position's symbol is the OCC contract; the filing
                # names the underlying. Match what the filer actually traded.
                held_name = position.symbol
                if position.is_option and position.entry_order is not None:
                    held_name = position.entry_order.underlying
                if held_name.upper() != ticker:
                    continue
                filers = {position.originating_filer} | {lot.filer for lot in position.lots}
                if not any(same_filer(known, filer) for known in filers if known):
                    continue
                key = (position.decision_id, signal.external_id or signal.signal_id)
                if key in self._filer_events_seen:
                    continue
                transaction = meta.get("transaction", "").strip() or "transaction"
                detail = (
                    f"{filer}, whose disclosure originated this position, "
                    f"disclosed a {transaction} of {ticker}"
                )
                if meta.get("transaction_date"):
                    detail += f" transacted {meta['transaction_date']}"
                if meta.get("report_date"):
                    detail += f", reported {meta['report_date']}"
                if meta.get("amount_range"):
                    detail += f", amount {meta['amount_range']}"
                self._audit.record_filer_event(
                    position.decision_id,
                    arm="judged",
                    filer=filer,
                    symbol=ticker,
                    transaction=transaction,
                    disclosure_source_id=signal.source_id,
                    disclosure_external_id=signal.external_id,
                    transaction_date=meta.get("transaction_date") or None,
                    report_date=meta.get("report_date") or None,
                    amount_range=meta.get("amount_range") or None,
                    detail=detail,
                )
                self._filer_events_seen.add(key)
                # A filing outranks a pending price flag: the price move is
                # rediscovered from marks every cycle, the filing never
                # re-arrives, and the review resets both when it runs.
                if position.review_due_kind != "filer_event":
                    position.review_due_reason = detail
                    position.review_due_kind = "filer_event"
                logger.info(
                    "review triggered on %s by a filer event: %s",
                    position.symbol,
                    detail,
                )
                noted += 1
        return noted

    def track_fill(self, working: WorkingOrder, filled: Decimal, price: Decimal) -> None:
        """Called by the pipeline's fill sink when an entry order settles with a fill."""
        order = working.approved.order
        if not isinstance(order, (EquityBuyOrder, OptionBuyToOpenOrder)) or filled <= 0:
            return
        is_option = isinstance(order, OptionBuyToOpenOrder)
        multiplier = order.multiplier if is_option else 1
        cost = price * filled * multiplier
        existing = self._tracked.get(working.decision_id)
        if existing is not None:
            # A second terminal fill against the same decision should not happen, but
            # accumulating is strictly more correct than overwriting if it does.
            existing.quantity += filled
            existing.entry_quantity += filled
            existing.entry_cost += cost
            return

        # One judged position per symbol (ruling 2026-09-16): a fill routed as
        # an add joins its position as a new lot. Defensively, so does an
        # unrouted equity fill in a name already held — the invariant holds
        # whatever routed the order.
        add_to = getattr(working, "add_to", None)
        target = self._tracked.get(add_to) if add_to else None
        if target is None and not is_option:
            target = self.position_for_symbol(order.symbol)
            if target is not None and target.is_option:
                target = None
        if target is not None:
            self._add_lot(target, working, filled, price)
            return

        report = working.report
        self._tracked[working.decision_id] = TrackedPosition(
            decision_id=working.decision_id,
            symbol=order.symbol,
            quantity=filled,
            entry_quantity=filled,
            entry_price=price,
            entry_cost=cost,
            opened_at=self._clock(),
            signal_id=working.signal.signal_id,
            source_id=working.signal.source_id,
            # Sanitized: this string re-enters the review prompt every cycle.
            content=working.signal.content,
            thesis=report.thesis,
            invalidation_condition=report.invalidation_condition,
            time_horizon=str(report.time_horizon),
            confidence=report.confidence,
            stop_price=self._stop_for(price, working.proposal.stop_fraction),
            stop_fraction=working.proposal.stop_fraction,
            resolution_date=report.expected_resolution_date,
            leash_days=self._leash_for(
                str(report.time_horizon),
                self._clock(),
                report.expected_resolution_date,
                str(working.signal.signal_class),
            ),
            signal_class=str(working.signal.signal_class),
            high_water_price=price,
            originating_filer=(
                working.signal.metadata.get("representative")
                or working.signal.metadata.get("fund")
                or ""
            ),
            instrument_kind="option" if is_option else "equity",
            expiration=order.expiration if is_option else None,
            multiplier=multiplier,
            entry_order=order if is_option else None,
            short_dated=(
                is_option and self._is_short_dated(order.expiration, self._clock().date())
            ),
            originating_family=family_of(
                working.signal.source_id, working.signal.signal_class
            ),
            sleeve=("equity" if is_option else self._sleeve),
        )

    def replay(self, trails: Iterable[AuditTrail]) -> int:
        """Rebuild tracked positions from the audit log after a restart.

        Open means: approved, at least one buy fill, no outcome, and net quantity
        still positive after any sell fills. The broker remains authoritative on what
        is actually held — the gate was seeded from it — so a trail whose position the
        gate does not hold is skipped with a warning, and quantities are clamped to
        what the gate can see.

        One judged position per symbol (ruling 2026-09-16): every open judged trail
        in the same (kind, symbol) becomes ONE position with one lot per trail, in
        fill order — blended entry, the stop at the blended ATR, the leash on the
        later resolution date, sells relieved FIFO across the lots. A group of one
        is exactly the pre-ruling position. This is how CELH's two 2026-09-16 lots
        merge: deterministically, from the log, at the next startup.
        """
        groups: dict[tuple[str, str], list[AuditTrail]] = {}
        for trail in trails:
            decision = trail.decision
            if (decision.sizing.strategy == "aggressive") != (self._sleeve == "aggressive"):
                continue  # each sleeve's engine replays only its own positions (2026-10-08)
            if decision.sizing.strategy in ("mechanical", "cash_sweep", "baseline", "execution_test", "momentum"):
                # Not this engine's: the mechanical engine replays its own
                # positions (no stops, its own exit regime) and the cash sweeper
                # owns its parked lots (sleeve cash_management, keyed apart from
                # the judged sleeve). Before 2026-09-03 the sweep lot fell
                # through here, looked itself up under the JUDGED key, and
                # logged a false "broker does not hold" warning every startup.
                continue
            if not decision.was_approved or trail.outcome is not None:
                continue
            if not any(f.side == "buy" for f in trail.fills):
                continue
            order = decision.gate.order or {}
            if order.get("kind") not in ("equity_buy", "option_buy_to_open"):
                continue
            kind = "option" if order.get("kind") == "option_buy_to_open" else "equity"
            groups.setdefault((kind, str(order["symbol"])), []).append(trail)

        held_signals = [
            record for record in self._audit.stage_rejections() if record.add is not None
        ]
        restored = 0
        for (kind, symbol), members in groups.items():
            members.sort(key=_first_buy_at)
            position = self._restore_group(kind, symbol, members)
            if position is None:
                continue
            self._restore_convergence(position, held_signals)
            self._tracked[position.decision_id] = position
            restored += 1
        if restored:
            logger.info("restored %d open positions from the audit log", restored)
        return restored

    def _restore_group(
        self, kind: str, symbol: str, members: list[AuditTrail]
    ) -> Optional[TrackedPosition]:
        origin = members[0].decision
        order = origin.gate.order or {}
        is_option = kind == "option"
        multiplier = int(order.get("multiplier", 100)) if is_option else 1
        all_buys = sorted(
            (f for trail in members for f in trail.fills if f.side == "buy"),
            key=lambda f: f.recorded_at,
        )
        all_sells = sorted(
            (f for trail in members for f in trail.fills if f.side == "sell"),
            key=lambda f: f.recorded_at,
        )
        entry_quantity = sum((f.filled_quantity for f in all_buys), ZERO)
        quantity = entry_quantity - sum((f.filled_quantity for f in all_sells), ZERO)
        if quantity <= 0:
            return None
        gate_position = self._gate.state.position(
            (kind if kind == "option" else self._sleeve, symbol)
        )
        if gate_position is None or gate_position.quantity <= 0:
            logger.warning(
                "audit log says %s holds %s %s but the broker does not; "
                "not tracking — the broker is authoritative",
                ", ".join(trail.decision.decision_id for trail in members),
                quantity,
                symbol,
            )
            return None
        quantity = min(quantity, gate_position.quantity)

        entry_cost = sum((f.filled_value for f in all_buys), ZERO)
        # Per-unit premium/price: filled_value carries the multiplier for
        # options, so divide it back out to compare against per-unit marks.
        entry_price = entry_cost / entry_quantity / multiplier

        lots: list[Lot] = []
        for trail in members:
            buys = [f for f in trail.fills if f.side == "buy"]
            lot_quantity = sum((f.filled_quantity for f in buys), ZERO)
            lot_cost = sum((f.filled_value for f in buys), ZERO)
            research = trail.decision.research
            lots.append(
                Lot(
                    decision_id=trail.decision.decision_id,
                    signal_id=trail.decision.signal.signal_id,
                    source_id=trail.decision.signal.source_id,
                    family=family_of(
                        trail.decision.signal.source_id, trail.decision.signal.signal_class
                    ),
                    quantity=lot_quantity,
                    entry_quantity=lot_quantity,
                    entry_price=lot_cost / lot_quantity / multiplier,
                    entry_cost=lot_cost,
                    opened_at=buys[0].recorded_at,
                    confidence=research.confidence,
                    thesis=research.thesis,
                    invalidation_condition=research.invalidation_condition,
                    time_horizon=research.time_horizon,
                    resolution_date=research.expected_resolution_date,
                    stop_fraction=trail.decision.sizing.stop_fraction,
                    content=trail.decision.signal.content,
                    filer=_filer_of(trail.decision),
                )
            )
        research = origin.research
        # Reviews are written against the position's originating id, but a
        # lot's own trail may carry some from before it merged: pool them.
        reviews = sorted(
            (review for trail in members for review in trail.reviews),
            key=lambda review: review.recorded_at,
        )
        last_review = reviews[-1] if reviews else None
        close_verdict = (
            last_review is not None and last_review.outcome is ReviewOutcome.CLOSE
        )
        # The clock, replayed in order: each lot's own date may EXTEND the leash
        # to the later resolution date (rule 3), each review's revision applies
        # as it did live (shorten freely, lengthen within bounds). Rebuilding
        # from the bucket alone would quietly demote a dated position back to
        # the default the moment the process bounced.
        resolution_date = research.expected_resolution_date
        horizon = research.time_horizon
        events: list[tuple[datetime, str, object, Optional[str]]] = [
            (lot.opened_at, "lot", lot.resolution_date, lot.time_horizon) for lot in lots[1:]
        ] + [
            (review.recorded_at, "review", review.revised_resolution_date, None)
            for review in reviews
            if review.revised_resolution_date is not None
        ]
        for _, event, revised, lot_horizon in sorted(events, key=lambda item: item[0]):
            if revised is None:
                continue
            if event == "review":
                resolution_date = revised  # type: ignore[assignment]
            elif resolution_date is None or revised > resolution_date:  # type: ignore[operator]
                resolution_date = revised  # type: ignore[assignment]
                horizon = lot_horizon or horizon
        lot_ids = [lot.decision_id for lot in lots]
        highs = [
            self._persisted_marks.get(lot_id, {}).get("high_water_price")
            for lot_id in lot_ids
        ]
        highs = [mark for mark in highs if mark is not None]
        high_water = max(highs) if highs else entry_price
        last_review_price = self._persisted_marks.get(origin.decision_id, {}).get(
            "last_review_price"
        )
        blended = self._blended_stop_fraction(lots) if len(lots) > 1 else lots[0].stop_fraction

        position = TrackedPosition(
            decision_id=origin.decision_id,
            symbol=symbol,
            quantity=quantity,
            entry_quantity=entry_quantity,
            entry_price=entry_price,
            entry_cost=entry_cost,
            opened_at=all_buys[0].recorded_at,
            signal_id=origin.signal.signal_id,
            source_id=origin.signal.source_id,
            content=origin.signal.content,
            thesis=research.thesis,
            invalidation_condition=research.invalidation_condition,
            time_horizon=horizon,
            confidence=research.confidence,
            stop_price=self._stop_for(entry_price, blended),
            stop_fraction=blended,
            resolution_date=resolution_date,
            leash_days=self._leash_for(
                horizon,
                all_buys[0].recorded_at,
                resolution_date,
                str(origin.signal.signal_class),
            ),
            signal_class=str(origin.signal.signal_class),
            high_water_price=high_water,
            last_review_price=last_review_price,
            originating_filer=lots[0].filer,
            proceeds=sum((f.filled_value for f in all_sells), ZERO),
            instrument_kind=kind,
            expiration=(
                date.fromisoformat(str(order["expiration"])) if is_option else None
            ),
            short_dated=(
                is_option
                and self._is_short_dated(
                    date.fromisoformat(str(order["expiration"])),
                    all_buys[0].recorded_at.date(),
                )
            ),
            multiplier=multiplier,
            entry_order=parse_order(order) if is_option else None,
            sleeve=("equity" if is_option else self._sleeve),
            last_review_at=(last_review.recorded_at if last_review else None),
            close_verdict=close_verdict,
            close_detail=(
                (last_review.assessment or "")[:200] if close_verdict else ""
            ),
            close_reason=(
                review_close_reason(
                    last_review.invalidation_triggered,
                    last_review.validity,
                    last_review.resolution,
                    last_review.continuation_thesis,
                )
                if close_verdict
                else ExitReason.THESIS_INVALIDATED
            ),
            originating_family=lots[0].family,
            lots=lots if len(lots) > 1 else [],
        )
        if position.lots:
            # Relieve the pooled sells FIFO across the lots, as _settle does live.
            for sell in all_sells:
                self._allocate_sale(position, sell.filled_quantity, sell.filled_value)
            logger.info(
                "merged %d open lots of %s into one position %s (ruling 2026-09-16): "
                "%s at blended %s, stop %s, leash day %d",
                len(lots),
                symbol,
                position.decision_id,
                quantity,
                position.entry_price,
                position.stop_price,
                position.leash_days,
            )
        # Re-arm the ratchet from the restored mark before the first tick: a
        # position that was riding a trailing stop must not spend a cycle back
        # on its original one.
        trailing = self._ratchet_stop_for(position)
        if trailing is not None and trailing > position.stop_price:
            position.stop_price = trailing
            position.stop_is_trailing = True
        # The trim latch survives the restart from the trail (ruling
        # 2026-09-02): any SUBMITTED review_trim exit counts as spent. A
        # submitted trim that later expired unfilled under-trims here — the
        # fewer-trades side of that ambiguity, stated rather than silent.
        position.review_trimmed = any(
            exit_record.reason is ExitReason.REVIEW_TRIM and bool(exit_record.submitted)
            for trail in members
            for exit_record in trail.exits
        )
        # The last verdict's management state, so health shows it after a
        # bounce instead of "unreviewed until the next cadence slot".
        if last_review is not None and last_review.validity is not None:
            position.last_review_validity = last_review.validity
            position.last_review_progress = last_review.progress or ""
            position.last_review_resolution = last_review.resolution or ""
            position.last_review_would_open = last_review.would_open_today
        # A filer event recorded after the last review is a review still
        # owed. Unlike a price trigger — recomputed from marks every cycle —
        # a filing arrives exactly once, so a restart between the event and
        # its review would silently lose the question without this.
        last_reviewed = last_review.recorded_at if last_review else None
        for event in sorted(
            (event for trail in members for event in trail.filer_events),
            key=lambda event: event.recorded_at,
        ):
            if last_reviewed is None or event.recorded_at > last_reviewed:
                position.review_due_reason = event.detail or (
                    f"{event.filer} disclosed a {event.transaction} of "
                    f"{event.symbol} while this position was held"
                )
                position.review_due_kind = "filer_event"
        return position

    def _restore_convergence(
        self, position: TrackedPosition, held_signals: list[StageRejectionRecord]
    ) -> None:
        """Re-attach the add decisions that held (ruling 2026-09-16) and re-arm
        the review they owe when none has run since."""
        ids = {position.decision_id} | {lot.decision_id for lot in position.lots}
        owed: Optional[str] = None
        for record in sorted(held_signals, key=lambda record: record.recorded_at):
            snapshot = record.add
            if snapshot is None or snapshot.position_decision_id not in ids:
                continue
            note = ConvergenceNote(
                decision_id=record.decision_id,
                signal_id=record.signal.signal_id,
                source_id=record.signal.source_id,
                family=family_of(record.signal.source_id, record.signal.signal_class),
                recorded_at=record.recorded_at,
                verdict=snapshot.verdict,
                confidence=(record.research.confidence if record.research else None),
            )
            position.convergence.append(note)
            if snapshot.verdict == "research_failed":
                continue
            if position.last_review_at is None or record.recorded_at > position.last_review_at:
                owed = (
                    f"{note.source_id} ({note.family}) signalled {position.symbol} while it "
                    f"was held; the add decision was {snapshot.verdict} ({record.code})"
                )
        if owed is not None and position.review_due_kind != "filer_event":
            position.review_due_reason = owed
            position.review_due_kind = "add_signal"

    def _stop_for(
        self, entry_price: Decimal, fraction: Optional[Decimal] = None
    ) -> Decimal:
        """The entry stop. ``fraction`` is the position's own ATR-derived stop
        distance (ruling 2026-09-02); None falls back to the fixed
        max_loss_fraction — old positions, options, missing ATR data."""
        distance = fraction if fraction is not None else self._config.max_loss_fraction
        return entry_price * (Decimal("1") - distance)

    def _leash_for(
        self,
        horizon: str,
        opened_at: datetime,
        resolution_date: Optional[date],
        signal_class: str = "",
    ) -> int:
        """Days from entry this position may be held.

        The report's own date where it stated one, the horizon fallback where it did
        not, and always clamped into the configured bounds for that horizon — the
        fast-class bounds for a Class 1 position (ruling 2026-09-18). The clamp is
        what makes the date safe to accept: a model naming 2031 gets the ceiling,
        not 2031.
        """
        if self._fixed_leash_days is not None:
            return self._fixed_leash_days
        bounds = self._config.leash_bounds_for(horizon, signal_class)
        if resolution_date is None:
            return bounds.clamp(self._config.time_stop_days.for_horizon(horizon))
        return bounds.clamp((resolution_date - opened_at.date()).days)

    def _ratchet_stop_for(self, position: TrackedPosition) -> Optional[Decimal]:
        """The trailing stop this position's high-water mark implies, or None when
        the ratchet has not armed. Never compared against anything but the current
        stop, and only ever applied upward."""
        high = position.high_water_price
        if high is None or position.entry_price <= ZERO:
            return None
        if self._trail_from_entry and position.stop_fraction is not None:
            # Aggressive sleeve (redirect 2026-10-08): the stop trails from
            # entry at the position's own ATR distance - highest mark x
            # (1 - stop) - the live form of the registered trailing exit.
            return high * (Decimal("1") - position.stop_fraction)
        ratchet = self._config.ratchet
        if high < position.entry_price * (Decimal("1") + ratchet.arm_at_gain):
            return None
        return high * (Decimal("1") - ratchet.trail_fraction)

    def _trigger_reason_for(
        self, position: TrackedPosition, price: Decimal
    ) -> Optional[str]:
        """Whether this mark forces a review, and in what words.

        Measured from the last review's price so the threshold has to be crossed
        AGAIN to fire again — a position resting at +16% is not news every cycle.
        """
        reference = position.last_review_price or position.entry_price
        if reference <= ZERO:
            return None
        move = (price - reference) / reference
        trigger = self._config.review_trigger
        anchor = "the last review" if position.last_review_price else "entry"
        if move >= trigger.up_fraction:
            return f"{move:+.1%} since {anchor} ({reference} to {price})"
        # ATR-stopped positions (ruling 2026-09-02) trigger at a fraction of
        # their OWN stop distance, preserving the invariant that the question
        # is asked while there is still a decision to make; fixed-regime
        # positions keep the config value exactly as before.
        down = trigger.down_fraction
        if position.stop_fraction is not None:
            down = position.stop_fraction * self._trigger_down_of_stop
        if move <= -down:
            return f"{move:+.1%} since {anchor} ({reference} to {price})"
        return None

    # -- layer 1: deterministic guardrails ---------------------------------------------

    def check_guardrails(self, now: Optional[datetime] = None) -> list[str]:
        """Mark positions to market, then close anything past a stop.

        Returns the decision ids for which an exit order went out. Runs every cycle,
        needs nothing from the LLM layer, and also re-fires pending close verdicts —
        the durable half of layer 2 — so a "close" survives a price outage or a broker
        refusal by being retried here.

        Boundary comparisons trigger (``<=`` the stop, ``>=`` the leash): a boundary
        is ambiguous, and the exit is the smaller position (Constraint #6).
        """
        moment = now or self._clock()
        marks: dict[tuple[str, ...], Decimal] = {}
        # What a stop compares (ruling 2026-11-04): the bid of a tight quote, the
        # last trade otherwise, never the ask; an option's premium mid as before.
        triggers: dict[tuple[str, ...], Decimal] = {}
        for position in self._tracked.values():
            if position.is_option:
                price = self._mark_for(position)
                trigger = price
            else:
                price, trigger = self._quotes.read(position.symbol)
            if trigger is not None:
                triggers[position.key] = trigger
            if price is None:
                continue
            marks[position.key] = price
            # High-water first: the ratchet follows the best mark this position has
            # seen, and it only ever moves the stop up.
            if position.high_water_price is None or price > position.high_water_price:
                position.high_water_price = price
            trailing = self._ratchet_stop_for(position)
            if trailing is not None and trailing > position.stop_price:
                position.stop_price = trailing
                if not position.stop_is_trailing:
                    logger.info(
                        "ratchet armed on %s: gain past %s, stop follows the "
                        "high-water mark %s at %s",
                        position.symbol,
                        f"{self._config.ratchet.arm_at_gain:%}",
                        position.high_water_price,
                        trailing,
                    )
                position.stop_is_trailing = True
            # A big move forces a review; it never decides one. The flag is read by
            # review_theses, which jumps this position to the front of the queue.
            if not position.review_due_reason:
                reason = self._trigger_reason_for(position, price)
                if reason is not None:
                    position.review_due_reason = reason
                    position.review_due_kind = "price"
                    logger.info(
                        "review triggered on %s by a price move: %s",
                        position.symbol,
                        reason,
                    )
        if marks:
            # Live marks keep NAV, drawdown, and therefore the kill switch honest.
            self._gate.mark_to_market(marks)

        exited: list[str] = []
        for position in list(self._tracked.values()):
            if position.pending_exit is not None:
                continue
            price = marks.get(position.key)
            trigger = triggers.get(position.key)
            side = "" if position.is_option else " (bid or last trade)"

            if trigger is not None and trigger <= position.stop_price:
                price = trigger
                if position.stop_is_trailing:
                    reason: Optional[ExitReason] = ExitReason.TRAILING_STOP
                    detail = (
                        f"{position.symbol} at {price}{side} is at or below the "
                        f"{position.stop_price} trailing stop — "
                        f"{self._config.ratchet.trail_fraction:%} below the "
                        f"{position.high_water_price} high-water mark, armed after a "
                        f"{self._config.ratchet.arm_at_gain:%} gain over entry "
                        f"{position.entry_price}"
                    )
                else:
                    reason = ExitReason.MAX_LOSS_STOP
                    detail = (
                        f"{position.symbol} at {price}{side} is at or below the "
                        f"{position.stop_price} stop set at entry "
                        f"({self._config.max_loss_fraction:%} below entry "
                        f"{position.entry_price})"
                    )
            elif (
                position.expiration is not None
                and self._expiry_window(position) is not None
                and (position.expiration - moment.date()).days
                <= self._expiry_window(position)
            ):
                # Deliberately quote-independent: an option this close to expiry
                # exits whether or not a mark arrived this cycle.
                reason = ExitReason.EXPIRY_CLOSE
                detail = (
                    f"{position.symbol} expires {position.expiration}, inside the "
                    f"{self._expiry_window(position)}-day pre-expiry window"
                    f"{' (short-dated, T-1 rule 2026-09-15)' if position.short_dated else ''}; "
                    f"theta endgame is not a place this system holds"
                )
            elif position.days_held(moment) >= position.leash_days:
                reason = ExitReason.TIME_STOP
                detail = (
                    f"held {position.days_held(moment)} days, at or past the "
                    f"{position.leash_days}-day leash for a "
                    f"{position.time_horizon} horizon"
                )
            elif position.close_verdict:
                reason = position.close_reason
                detail = position.close_detail or "thesis review returned close"
            else:
                continue

            if self._initiate_exit(position, reason, detail, price):
                exited.append(position.decision_id)
        return exited

    # -- layer 2: thesis review ---------------------------------------------------------

    def _triggered_reviews_today(self, moment: datetime) -> int:
        """Out-of-cadence reviews already run today, replayed from the log.

        From the log rather than a counter, for the same reason the research budget
        is: a restart with a fresh counter would hand the day a second allowance.
        """
        return self._audit.triggered_reviews_on(moment.date())

    def _apply_revision(
        self, position: TrackedPosition, verdict: ExitReview
    ) -> Optional[int]:
        """Move the position's leash to match a revised resolution date.

        Shortening always applies. Lengthening applies only when the verdict may
        extend — thesis intact, not stalled, not invalidated — and never past the
        configured ceiling, which is measured from entry so repeated small
        extensions cannot walk it out. Returns the leash actually in force when it
        changed, None when it did not.
        """
        revised = verdict.revised_resolution_date
        if revised is None:
            return None
        proposed = self._leash_for(
            position.time_horizon, position.opened_at, revised, position.signal_class
        )
        if proposed == position.leash_days:
            return None
        if proposed > position.leash_days and not verdict.may_extend:
            logger.info(
                "review of %s asked to extend the leash to day %d; refused — the "
                "verdict reports validity=%s progress=%s",
                position.symbol,
                proposed,
                verdict.validity,
                verdict.progress,
            )
            return None
        logger.info(
            "leash on %s moves from day %d to day %d (resolution now expected %s)",
            position.symbol,
            position.leash_days,
            proposed,
            revised.isoformat(),
        )
        position.leash_days = proposed
        position.resolution_date = revised
        return proposed

    def _review_queue(
        self, moment: datetime, interval: timedelta
    ) -> list[TrackedPosition]:
        """Positions due a review, triggered ones first.

        Ordering is the point. A position whose price just moved 20% is the most
        informative review in the book, and under a tight budget it must not lose
        its slot to whichever cadence review the dict happened to yield first.
        """
        triggered: list[TrackedPosition] = []
        cadence: list[TrackedPosition] = []
        for position in self._tracked.values():
            # A position whose exit is WORKING stays in the review cycle (defect
            # 2026-09-28: TPVG sat three sessions "reviewed never" behind an exit
            # that could not fill). A review verdict of close is a no-op while
            # the exit works (_close_position refuses a second order); a hold
            # does not cancel a guardrail — the deterministic layer still wins.
            # Only a review's OWN close verdict retires a position from review.
            if position.close_verdict:
                continue
            if position.review_due_reason:
                triggered.append(position)
                continue
            since = position.last_review_at or position.opened_at
            if moment - since >= interval:
                cadence.append(position)
        return triggered + cadence

    def review_theses(self, now: Optional[datetime] = None) -> tuple[int, int]:
        """Re-research open positions on cadence, or sooner when price forces it.

        Returns ``(reviews_run, closes_initiated)``. Each review spends one pass from
        the daily research budget, drawn against the share reserved for reviews so a
        noisy entry feed cannot starve the exit layer. When the budget really is
        exhausted, reviews wait — the guardrails do not.
        """
        if not self._reviews_enabled:
            return 0, 0  # the aggressive sleeve exits on its trailing stop and time cap
        moment = now or self._clock()
        interval = timedelta(hours=self._config.thesis_review_interval_hours)
        reviews_run = 0
        closes = 0
        triggered_today = self._triggered_reviews_today(moment)

        for position in self._review_queue(moment, interval):
            trigger_reason = position.review_due_reason or None
            trigger_kind = position.review_due_kind or None
            if trigger_reason is not None:
                if triggered_today >= self._config.review_trigger.max_per_day:
                    # The day's out-of-cadence allowance is spent. The flag STAYS
                    # set: this position is still owed a review, it just waits for
                    # tomorrow's allowance or its ordinary cadence slot, whichever
                    # arrives first. Dropping the flag would lose the question.
                    logger.warning(
                        "triggered review of %s deferred: %d out-of-cadence reviews "
                        "already run today (cap %d)",
                        position.symbol,
                        triggered_today,
                        self._config.review_trigger.max_per_day,
                    )
                    continue
            if not self._budget.try_spend(for_review=True):
                break

            price = self._mark_for(position)
            bounds = self._config.leash_bounds_for(
                position.time_horizon, position.signal_class
            )
            # Tax timing factor (2026-09-02): stated only when the boundary is
            # ahead, near, and there is a gain to defer. Options excluded — a
            # long option approaching a year of holding is deep in its theta
            # endgame and the pre-expiry close owns that decision.
            boundary = long_term_boundary(position.opened_at.date())
            days_to_boundary = (boundary - moment.date()).days
            tax_boundary = None
            if (
                not position.is_option
                and 0 < days_to_boundary <= TAX_FACTOR_WINDOW_DAYS
                and price is not None
                and price > position.entry_price
            ):
                tax_boundary = boundary
            under_review = (
                PositionUnderReview(
                    symbol=position.symbol,
                    entry_price=position.entry_price,
                    current_price=price,
                    opened_at=position.opened_at,
                    days_held=position.days_held(moment),
                    time_horizon=position.time_horizon,
                    confidence_at_entry=position.confidence,
                    source_id=position.source_id,
                    thesis=position.thesis,
                    invalidation_condition=position.invalidation_condition,
                    original_content=position.content,
                    expected_resolution_date=position.resolution_date,
                    leash_days=position.leash_days,
                    leash_ceiling_days=bounds.ceiling,
                    trigger_reason=trigger_reason,
                    trigger_kind=trigger_kind,
                    long_term_boundary=tax_boundary,
                    stop_price=position.stop_price,
                    sizing_floor=self._sizing_floor,
                    min_reward_risk=self._min_reward_risk,
                    already_trimmed=position.review_trimmed,
                    spread_pct=self._spread_for(position),
                    opportunity_context=self._opportunity_summary(),
                    lots_summary=self._lots_summary(position),
                    convergence_summary=self._convergence_summary(position),
                )
            )
            outcome = self._reviews.run(under_review)
            position.last_review_at = moment
            # Debounce from here whether or not the verdict parsed: the review was
            # bought and the question was asked, so the next trigger must be a NEW
            # move rather than the same one still standing.
            if price is not None:
                position.last_review_price = price
            position.review_due_reason = ""
            position.review_due_kind = ""
            if trigger_reason is not None:
                triggered_today += 1
            reviews_run += 1

            if not isinstance(outcome, ExitReview):
                # No verdict is a HOLD, logged as its own outcome. Never a close on
                # bad data; the guardrails above still apply to this position.
                usage = self._reviews.last_usage
                self._audit.record_thesis_review(
                    position.decision_id,
                    ReviewOutcome.REVIEW_FAILED,
                    code=str(outcome.code),
                    message=outcome.message,
                    usage=usage,
                    trigger_reason=trigger_reason,
                )
                if self._cost_sink is not None:
                    self._cost_sink(usage.cost_usd if usage else None)
                logger.warning(
                    "thesis review of %s failed (%s); holding — guardrails still "
                    "apply",
                    position.decision_id,
                    outcome.code,
                )
                continue

            usage = self._reviews.last_usage
            # Self-consistency vote (ruling 2026-10-07): a verdict that would
            # close or trim buys k more independent reviews; majority action;
            # an incomplete vote or no majority is a HOLD, nothing applied.
            review_vote = None
            vote_config = self._vote_config
            if vote_config is not None and vote_config.enabled and vote_config.reviews:
                voted = run_review_vote(
                    lambda: self._reviews.run(under_review),
                    outcome,
                    rules=VoteRules(
                        k=vote_config.k, margin=vote_config.margin,
                        thresholds=tuple(vote_config.thresholds), floor=self._sizing_floor,
                    ),
                    usage_of=lambda: self._reviews.last_usage,
                    hash_of=lambda: getattr(self._reviews, "last_transcript_hash", "") or "",
                    fund=lambda: self._budget.try_spend(for_review=True),
                    first_transcript_hash=getattr(self._reviews, "last_transcript_hash", "") or "",
                    is_review=lambda o: isinstance(o, ExitReview),
                )
                if voted.ran:
                    review_vote = voted.snapshot
                    usage = _sum_vote_usage([usage, voted.usage])
                    if voted.outcome is None:
                        self._audit.record_thesis_review(
                            position.decision_id,
                            ReviewOutcome.HOLD,
                            code="vote_incomplete",
                            message=voted.failure or "no majority",
                            usage=usage,
                            trigger_reason=trigger_reason,
                            vote=review_vote,
                        )
                        if self._cost_sink is not None:
                            self._cost_sink(usage.cost_usd if usage else None)
                        logger.info(
                            "review vote on %s incomplete (%s); holding",
                            position.decision_id, voted.failure,
                        )
                        continue
                    outcome = voted.outcome
            leash_after = self._apply_revision(position, outcome)
            if outcome.should_close:
                recorded_outcome = ReviewOutcome.CLOSE
            elif outcome.action is ExitAction.TRIM:
                recorded_outcome = ReviewOutcome.TRIM
            else:
                recorded_outcome = ReviewOutcome.HOLD
            self._audit.record_thesis_review(
                position.decision_id,
                recorded_outcome,
                assessment=outcome.assessment,
                invalidation_triggered=outcome.invalidation_triggered,
                usage=usage,
                validity=str(outcome.validity),
                progress=str(outcome.progress),
                resolution=str(outcome.resolution),
                revised_resolution_date=outcome.revised_resolution_date,
                continuation_thesis=outcome.continuation_thesis,
                close_contradiction=outcome.close_contradiction,
                trigger_reason=trigger_reason,
                leash_days_after=leash_after,
                would_open_today=outcome.would_open_today,
                would_open_today_reason=outcome.would_open_today_reason or None,
                case_for_holding=outcome.case_for_holding,
                case_for_selling=outcome.case_for_selling,
                verdict_reason=outcome.verdict_reason,
                vote=review_vote,
            )
            if self._cost_sink is not None:
                self._cost_sink(usage.cost_usd if usage else None)
            # Kept on the position so health can SHOW the management state
            # (ruling 2026-09-02) instead of leaving it to be inferred.
            position.last_review_validity = str(outcome.validity)
            position.last_review_progress = str(outcome.progress)
            position.last_review_resolution = str(outcome.resolution)
            position.last_review_would_open = outcome.would_open_today
            if not outcome.should_close:
                # The trim half of scaling (ruling 2026-09-02, revised same
                # day): the review's own TRIM verdict — argued through both
                # cases — sells the configured fraction, once, on a position
                # in profit. A trim is an exit order, so it counts in the tick
                # report's exits_started; one the engine cannot honour is
                # recorded as the hold it effectively is.
                if outcome.action is ExitAction.TRIM and self._maybe_trim(
                    position, outcome, price, moment
                ):
                    closes += 1
                continue

            # Exit-authority probation (ruling 2026-09-02): a close verdict on a
            # position that is BOTH profitable AND validity-intact is recorded
            # and NOT executed while the probation window runs — the class of
            # close the live-agent evidence says over-fires. Everything else
            # about this position is untouched: the stops, ratchet, leash, and
            # invalidation all retain authority, and a close on an invalidated
            # or displaced thesis falls through to execute exactly as before.
            # The dialectical structure (ruling 2026-09-02) is exactly what the
            # shadow period evaluates: a close argued through both cases on a
            # profitable, intact position is still shadowed, not executed.
            probation = self._config.review_close_probation
            if (
                probation is not None
                and probation.active_on(moment.date())
                and outcome.validity is ThesisValidity.INTACT
                and not outcome.invalidation_triggered
                and price is not None
                and price > position.entry_price
            ):
                self._audit.record_shadow_close(
                    position.decision_id,
                    symbol=position.symbol,
                    mark=price,
                    entry_price=position.entry_price,
                    days_held=position.days_held(moment),
                    validity=str(outcome.validity),
                    assessment=outcome.assessment,
                )
                logger.info(
                    "SHADOWED review close of %s (profitable + intact, probation "
                    "to %s): recorded at %s, not executed; guardrails retain "
                    "authority",
                    position.symbol,
                    probation.start_date + timedelta(days=probation.days),
                    price,
                )
                continue

            # Durable intent first, attempt second: if the order cannot go out right
            # now (no quote, broker down), check_guardrails re-fires it every cycle.
            position.close_verdict = True
            position.close_detail = outcome.assessment[:300]
            position.close_reason = review_close_reason(
                outcome.invalidation_triggered,
                str(outcome.validity),
                str(outcome.resolution),
                outcome.continuation_thesis,
            )
            if self._initiate_exit(
                position,
                position.close_reason,
                position.close_detail,
                price,
            ):
                closes += 1
        return reviews_run, closes

    def _maybe_trim(
        self,
        position: TrackedPosition,
        outcome: ExitReview,
        price: Optional[Decimal],
        moment: datetime,
    ) -> bool:
        """The trim half of position scaling (ruling 2026-09-02, revised same
        day to a verdict).

        A TRIM verdict on a position in profit sells the configured fraction of
        the position — whole units, rounded down (Constraint #6: the smaller
        trade) — under its own exit reason, at most once per position.
        Risk-reducing by construction, so it is exempt from the exit-authority
        probation shadow; the ADD half of scaling is the signal-driven add
        decision (ruling 2026-09-16), never a review verdict.
        ``review_trimmed`` is set on the trim FILL (in ``_settle``), so a trim
        the broker refused or that expired unfilled is retried at the next trim
        verdict. A trim the engine cannot honour — already trimmed, not in
        profit, trims disabled — is logged and stands as a hold.
        """
        fraction = self._config.review_trim_fraction
        if fraction <= ZERO or position.review_trimmed:
            logger.info(
                "trim verdict on %s not honoured (%s); standing as a hold",
                position.symbol,
                "already trimmed" if position.review_trimmed else "trims disabled",
            )
            return False
        if price is None or price <= position.entry_price:
            logger.info(
                "trim verdict on %s not honoured (not in profit at %s vs entry %s); "
                "standing as a hold",
                position.symbol,
                price,
                position.entry_price,
            )
            return False
        if position.pending_exit is not None:
            return False
        units = Decimal(int(position.quantity * fraction))
        if units < 1:
            logger.info(
                "review trim of %s skipped: %s x %s rounds to zero units",
                position.symbol,
                position.quantity,
                fraction,
            )
            return False
        detail = (
            f"review trim verdict ({fraction:%}; position in profit at {price} "
            f"vs entry {position.entry_price}, day {position.days_held(moment)}): "
            f"selling {units} of {position.quantity} — {outcome.verdict_reason[:200]}"
        )
        return self._initiate_exit(
            position, ExitReason.REVIEW_TRIM, detail, price, quantity=units
        )

    # -- placing and settling exits ------------------------------------------------------

    def _initiate_exit(
        self,
        position: TrackedPosition,
        reason: ExitReason,
        detail: str,
        price: Optional[Decimal],
        quantity: Optional[Decimal] = None,
    ) -> bool:
        """Build and submit one sell-to-close. True if the broker accepted it."""
        if price is None:
            price = self._mark_for(position)
        if price is None or price <= ZERO:
            logger.warning(
                "cannot exit %s (%s): no usable quote for %s; will retry next cycle",
                position.decision_id,
                reason,
                position.symbol,
            )
            return False

        gate_position = self._gate.state.position(position.key)
        available = gate_position.available_to_close if gate_position else ZERO
        wanted = quantity if quantity is not None else position.quantity
        quantity = min(wanted, position.quantity, available)
        if quantity <= ZERO:
            logger.error(
                "wanted to exit %s but the gate shows %s units available for %s; "
                "dropping tracking — the broker is authoritative",
                position.decision_id,
                available,
                position.symbol,
            )
            self._audit.record_exit(
                position.decision_id,
                reason,
                f"{detail} — but no units were available to close; position "
                f"presumed gone",
                gate_decision=_phantom_rejection(position),
            )
            del self._tracked[position.decision_id]
            return False

        # Marketable: the BID rounded down where a bid is quoted, else the quote
        # rounded down. The limit is the worst proceeds the order may accept, and
        # for a risk-reducing exit a marginally worse floor beats resting unfilled
        # — which is exactly what a sell resting at the ask does in a falling tape.
        order = self._order_for(position, quantity, self._sell_limit(position, price))
        decision = self._gate.submit(order)

        if not decision.is_approved:
            self._audit.record_exit(
                position.decision_id, reason, detail, gate_decision=decision
            )
            if decision.code is RejectionCode.POSITION_NOT_HELD:
                logger.error(
                    "gate rejected exit of %s: position not held; dropping tracking",
                    position.decision_id,
                )
                del self._tracked[position.decision_id]
            else:
                logger.warning(
                    "gate rejected exit of %s (%s); will retry",
                    position.decision_id,
                    decision.code,
                )
            return False

        try:
            receipt = self._adapter.submit_order(decision)
        except BrokerError as error:
            self._gate.cancel(decision)
            self._audit.record_exit(
                position.decision_id,
                reason,
                detail,
                gate_decision=decision,
                submitted=False,
                broker_error=str(error),
            )
            logger.warning(
                "broker refused exit of %s: %s; will retry",
                position.decision_id,
                error,
            )
            return False

        self._audit.record_exit(
            position.decision_id,
            reason,
            detail,
            gate_decision=decision,
            submitted=True,
            broker_order_id=receipt.broker_order_id,
        )
        position.pending_exit = receipt.broker_order_id
        self._working[receipt.broker_order_id] = _WorkingExit(
            broker_order_id=receipt.broker_order_id,
            approved=decision,
            position=position,
            reason=reason,
            detail=detail,
        )
        return True

    def _sell_limit(self, position: TrackedPosition, price: Decimal) -> Decimal:
        """A marketable sell limit for an equity exit: the bid rounded down when
        the price source quotes one, otherwise the mark rounded down. Options
        keep the premium mid rounded down (their price source has no bid side
        here). Never below one cent — the schema refuses a zero price."""
        limit = price.quantize(CENTS, ROUND_DOWN)
        if not position.is_option and self._bids is not None:
            try:
                bid = self._bids(position.symbol)
            except Exception:  # noqa: BLE001 - a price bug must not kill the exit
                logger.exception("bid failed for %s; limiting at the mark", position.symbol)
                bid = None
            if bid is not None and bid > ZERO:
                limit = bid.quantize(CENTS, ROUND_DOWN)
        return max(limit, CENTS)

    def _order_for(self, position: TrackedPosition, quantity: Decimal, limit: Decimal):
        # A deep-loss premium can round to zero; the schema (rightly) refuses a
        # zero price, and a floor of one cent only LOWERS the proceeds floor of
        # a risk-reducing exit — the safe direction.
        limit = max(limit, CENTS)
        if position.is_option:
            entry = position.entry_order
            assert isinstance(entry, OptionBuyToOpenOrder)
            return OptionSellToCloseOrder(
                symbol=entry.symbol,
                underlying=entry.underlying,
                right=entry.right,
                expiration=entry.expiration,
                strike=entry.strike,
                contracts=int(quantity),
                multiplier=entry.multiplier,
                execution=LimitExecution(limit_price=limit),
                signal_id=position.signal_id,
                confidence=position.confidence,
            )
        return EquitySellToCloseOrder(
            symbol=position.symbol,
            quantity=quantity,
            execution=LimitExecution(limit_price=limit),
            signal_id=position.signal_id,
            confidence=position.confidence,
            sleeve=position.sleeve or "equity",
        )

    def reconcile(self) -> list[str]:
        """Settle terminal exit orders. Returns decision ids of fully closed positions."""
        closed: list[str] = []
        for order_id, working in list(self._working.items()):
            try:
                status = self._adapter.get_order(order_id)
            except BrokerError as error:
                logger.warning("could not poll exit order %s: %s", order_id, error)
                continue
            if not status.is_terminal:
                continue
            if self._settle(
                working, status.status, status.filled_quantity, status.filled_avg_price
            ):
                closed.append(working.position.decision_id)
        return closed

    def _settle(
        self,
        working: _WorkingExit,
        status: str,
        filled_quantity: Decimal,
        filled_avg_price: Optional[Decimal],
    ) -> bool:
        """Book a terminal exit order. True if the position is now fully closed."""
        del self._working[working.broker_order_id]
        position = working.position
        position.pending_exit = None
        filled = filled_quantity

        if filled <= 0 or filled_avg_price is None:
            # Nothing printed. Release the close reservation; the breach (or the
            # close verdict) is still standing, so the next cycle re-fires. The
            # release is written down (2026-09-08) so the attempt stops reading
            # as pending settlement.
            self._gate.cancel(working.approved)
            self._audit.record_unfilled_order(
                position.decision_id,
                working.broker_order_id,
                status,
                f"exit order {working.broker_order_id} terminated {status} "
                f"without filling; reservation released, the exit re-fires next "
                f"cycle",
            )
            logger.info(
                "exit order for %s terminated %s unfilled; retrying next cycle",
                position.decision_id,
                status,
            )
            return False

        self._gate.record_fill(working.approved, filled_avg_price, filled_units=filled)
        execution_shape = getattr(working.approved.order, "execution", None)
        self._audit.record_fill(
            position.decision_id,
            working.broker_order_id,
            Decimal(filled),
            filled_avg_price,
            filled_value=filled_avg_price * filled * position.multiplier,
            side="sell",
            # Execution fidelity (ruling 2026-09-02): exit fills record the
            # intended (limit) price too; spread/time-to-fill stay None here —
            # exits re-submit every cycle until flat, so a per-order clock
            # would misstate the position's true time-to-close.
            intended_price=getattr(execution_shape, "limit_price", None),
            underlying_price=self._underlying_price(position),
        )
        position.quantity -= filled
        position.proceeds += filled_avg_price * filled * position.multiplier
        if position.lots:
            self._allocate_sale(
                position, filled, filled_avg_price * filled * position.multiplier
            )
        if working.reason is ExitReason.REVIEW_TRIM:
            # The once-per-position latch arms on the FILL, not the submission:
            # a trim that terminated unfilled may try again at the next partial
            # verdict; a trim that printed anything is spent.
            position.review_trimmed = True

        if position.quantity > 0:
            if working.reason is ExitReason.REVIEW_TRIM:
                # The remainder is the point of a trim: still held, still
                # tracked, still stopped — and NOT re-closed next cycle.
                logger.info(
                    "review trim of %s filled %s at %s; %s intentionally "
                    "still held",
                    position.decision_id,
                    filled,
                    filled_avg_price,
                    position.quantity,
                )
                return False
            # Partial: the remainder is still held, still tracked, still stopped.
            logger.info(
                "exit of %s filled %s, %s still held; will re-close next cycle",
                position.decision_id,
                filled,
                position.quantity,
            )
            return False

        realised = position.proceeds - position.entry_cost
        if position.lots:
            # One position, many lots (ruling 2026-09-16): each lot resolves to
            # its OWN decision with its own realised P&L and long-term boundary
            # — the tax lots, and the attribution that says which originating
            # signal each entry was. The originating decision is lot 1.
            closed_at = self._clock()
            for index, lot in enumerate(position.lots, start=1):
                try:
                    self._audit.record_outcome(
                        lot.decision_id,
                        lot.proceeds - lot.entry_cost,
                        closed_at=closed_at,
                        note=(
                            f"closed by exit engine: {working.reason} — {working.detail} "
                            f"(lot {index} of {len(position.lots)} of position "
                            f"{position.decision_id})"
                        ),
                        credibility=self._credibility,
                    )
                except AuditLogError:
                    logger.exception(
                        "could not resolve lot %s of %s", lot.decision_id, position.symbol
                    )
        else:
            self._audit.record_outcome(
                position.decision_id,
                realised,
                closed_at=self._clock(),
                note=f"closed by exit engine: {working.reason} — {working.detail}",
                credibility=self._credibility,
            )
        del self._tracked[position.decision_id]
        logger.info(
            "position %s closed: %s realised (%s)",
            position.decision_id,
            realised,
            working.reason,
        )
        return True

    def cancel_working(self) -> list[str]:
        """Cancel outstanding exit orders and account for them. Used on shutdown.

        Same reasoning as the pipeline's: an ``ApprovedOrder`` cannot outlive its
        process, so nothing may be left resting. The positions themselves stay held —
        they are replayed from the log at the next startup, stops re-armed.
        """
        released: list[str] = []
        for order_id, working in list(self._working.items()):
            try:
                self._adapter.cancel_order(order_id)
            except BrokerError as error:
                logger.error("could not cancel exit order %s: %s", order_id, error)
            status = None
            try:
                status = self._adapter.get_order(order_id)
            except BrokerError as error:
                logger.error("could not re-poll exit %s after cancel: %s", order_id, error)

            if status is not None and status.is_terminal:
                self._settle(
                    working, status.status, status.filled_quantity, status.filled_avg_price
                )
            else:
                self._gate.cancel(working.approved)
                del self._working[order_id]
                working.position.pending_exit = None
            released.append(order_id)
        return released

    # -- internals -------------------------------------------------------------------------

    def _spread_for(self, position: TrackedPosition) -> Optional[Decimal]:
        """The quoted spread as a percent of mid, when the price source can say
        (AlpacaPriceSource.spread_pct); None otherwise. An exit-cost input."""
        if position.is_option:
            return None
        spread = getattr(self._prices, "spread_pct", None)
        if spread is None:
            return None
        try:
            return spread(position.symbol)
        except Exception:  # noqa: BLE001 - context, never a crash
            return None

    def _opportunity_summary(self) -> Optional[str]:
        if self._opportunity_context is None:
            return None
        try:
            return self._opportunity_context()
        except Exception:  # noqa: BLE001 - context, never a crash
            logger.exception("opportunity context failed")
            return None

    def _is_short_dated(self, expiration: Optional[date], entered: date) -> bool:
        if expiration is None or self._short_dated_dte is None:
            return False
        return (expiration - entered).days < self._short_dated_dte

    def _expiry_window(self, position: TrackedPosition) -> Optional[int]:
        """Days before expiry at which this option must close: the short-dated
        T-1 window for contracts bought inside short_dated_dte, else the standard."""
        if position.short_dated and self._short_dated_close_before_expiry_days is not None:
            return self._short_dated_close_before_expiry_days
        return self._close_before_expiry_days

    def _underlying_price(self, position: TrackedPosition) -> Optional[Decimal]:
        """The underlying's quote at an option exit — the counterfactual-equity
        exit leg (ruling 2026-09-15). None for equity or when unquoted."""
        if not position.is_option or position.entry_order is None:
            return None
        underlying = getattr(position.entry_order, "underlying", None)
        return self._price_for(underlying) if underlying else None

    def _mark_for(self, position: TrackedPosition) -> Optional[Decimal]:
        """Per-unit mark: premium mid for options, the price source for equity."""
        if position.is_option:
            if self._option_prices is None:
                return None
            try:
                return self._option_prices(position.symbol)
            except Exception:  # noqa: BLE001 - degrade, never crash the cycle
                logger.exception("option mark failed for %s", position.symbol)
                return None
        return self._price_for(position.symbol)

    def _price_for(self, symbol: str) -> Optional[Decimal]:
        """A valuation: the mid of a tight quote, or None (ruling 2026-11-04:
        never the ask; a quote wider than 2% is carded and skipped)."""
        return self._quotes.value(symbol)


def _first_buy_at(trail: AuditTrail) -> datetime:
    return min(f.recorded_at for f in trail.fills if f.side == "buy")


def _filer_of(decision) -> str:
    """The originating filer, for the filer-event trigger. Records written
    before the snapshot field existed carry the member inside the per-member
    credibility key, so fall back to that."""
    filer = decision.signal.filer or ""
    if (
        not filer
        and decision.signal.credibility_key
        and "/" in decision.signal.credibility_key
    ):
        filer = decision.signal.credibility_key.split("/", 1)[1]
    return filer


def _class_of(source_id: str) -> SignalClass:
    """Best-effort class for a family lookup on a restored position whose
    family was not stamped: the two class-sensitive sources are 13F (class 3)
    and everything else resolves on source id alone."""
    return SignalClass.CLASS_3_THESIS if source_id == "form_13f" else SignalClass.CLASS_2_MOMENTUM


def unmanaged_exposure(
    gate: RiskGate,
    tracked: "Iterable[TrackedPosition]",
    pending_symbols: "Collection[str]" = (),
) -> dict[str, int]:
    """Equity units the gate holds that no tracked position accounts for.

    Nonzero means something is held with NO STOPS ARMED — typically a fill from a
    crashed process that never reached the audit log, or a manual trade in the same
    account. The exit engine will not invent a thesis for it, so it is surfaced for a
    human instead: close it manually, or accept that it is unprotected.
    """
    # Symbols with an approved order whose fill is not yet recorded are
    # PENDING, not unmanaged (2026-08-27): they have a trail, it just has not
    # caught up. Health reports them under their own heading.
    pending = {symbol.upper() for symbol in pending_symbols}
    # Keyed by the GATE key (sleeve, symbol) since the risk-on redirect
    # (2026-10-08): a judged and an aggressive holding of one name are two
    # positions, and neither may cover the other's units.
    covered: dict[tuple[str, str], int] = {}
    for position in tracked:
        covered[position.key] = covered.get(position.key, 0) + position.quantity

    unmanaged: dict[str, int] = {}
    for key, held in gate.state.positions.items():
        # Options included (2026-08-24): an untracked option is the WORSE kind of
        # unmanaged — it decays while nobody's stops are armed.
        if key[0] not in ("equity", "option", "aggressive") or held.quantity <= 0:
            continue
        symbol = key[1]
        if symbol.upper() in pending:
            continue
        excess = held.quantity - covered.get((key[0], key[1]), 0)
        if excess > 0:
            unmanaged[symbol] = unmanaged.get(symbol, 0) + excess
    return unmanaged


class SleeveExits:
    """The loop's exit engine since the risk-on redirect (2026-10-08): the
    judged engine plus the aggressive sleeve's own instance. Everything
    judged-specific (held-name prefilter, add decisions, filer events, thesis
    reviews) is the judged engine's; guardrails, settlement, cancellation,
    marks and replay run on both; an entry fill goes to the engine of the
    sleeve its proposal sized in. Any other attribute is the judged engine's."""

    def __init__(self, judged: "ExitEngine", aggressive: "Optional[ExitEngine]" = None) -> None:
        self.judged = judged
        self.aggressive = aggressive

    def _all(self) -> "list[ExitEngine]":
        return [self.judged] + ([self.aggressive] if self.aggressive is not None else [])

    @property
    def tracked(self) -> "tuple[TrackedPosition, ...]":
        return tuple(p for engine in self._all() for p in engine.tracked)

    @property
    def working_exits(self) -> tuple[str, ...]:
        return tuple(o for engine in self._all() for o in engine.working_exits)

    def track_fill(self, working, filled, price) -> None:
        proposal = getattr(working, "proposal", None)
        sleeve = getattr(proposal, "sleeve", None)
        if self.aggressive is not None and str(sleeve) == "aggressive":
            self.aggressive.track_fill(working, filled, price)
        else:
            self.judged.track_fill(working, filled, price)

    def replay(self, trails) -> int:
        trails = list(trails)
        return sum(engine.replay(trails) for engine in self._all())

    def seed_marks(self, marks) -> None:
        for engine in self._all():
            engine.seed_marks(marks)

    def marks_to_persist(self) -> dict:
        merged: dict = {}
        for engine in self._all():
            merged.update(engine.marks_to_persist())
        return merged

    def check_guardrails(self, now=None) -> list[str]:
        return [d for engine in self._all() for d in engine.check_guardrails(now)]

    def reconcile(self) -> list[str]:
        return [d for engine in self._all() for d in engine.reconcile()]

    def cancel_working(self) -> list[str]:
        return [d for engine in self._all() for d in engine.cancel_working()]

    def __getattr__(self, name: str):
        return getattr(self.judged, name)


def _phantom_rejection(position: TrackedPosition) -> Rejection:
    """A rejection-shaped value for the record when there is nothing to submit."""
    return Rejection(
        code=RejectionCode.POSITION_NOT_HELD,
        message=(
            f"no units of {position.symbol} available to close for "
            f"{position.decision_id}; the broker no longer shows the position"
        ),
        limit=ZERO,
        observed=Decimal(position.quantity),
    )
