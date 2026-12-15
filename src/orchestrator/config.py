"""Typed view of ``config/orchestrator.yaml``.

Same rule as the other config modules: the YAML is the source of truth and nothing
here invents a default. A loop running on an assumed research budget is a loop that
can spend one.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Optional

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

from risk_gate.state import AccountType


class TimeStopDays(BaseModel):
    """Maximum holding period per research time horizon, in days.

    Keyed by the ``TimeHorizon`` values so a report's own stated horizon picks its
    leash: a "days" thesis that is still open after a week has already been wrong on
    its own terms, whatever the price did.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    days: int = Field(gt=0)
    weeks: int = Field(gt=0)
    months: int = Field(gt=0)

    @model_validator(mode="after")
    def _leashes_lengthen_with_the_horizon(self) -> "TimeStopDays":
        if not self.days <= self.weeks <= self.months:
            raise ValueError(
                f"time stops must not shorten as the horizon lengthens: "
                f"{self.days}/{self.weeks}/{self.months}"
            )
        return self

    def for_horizon(self, horizon: str) -> int:
        value = getattr(self, horizon, None)
        if not isinstance(value, int):
            raise KeyError(f"{horizon!r} is not a configured time horizon")
        return value


class LeashBounds(BaseModel):
    """Floor and ceiling on a leash, in days, for one horizon bucket.

    Both are measured FROM ENTRY, never from the review that asks for them. A
    ceiling measured from "now" is not a ceiling: thirty reviews each asking for
    thirty more days would walk the leash out forever while every individual
    request looked modest (ruling 2026-08-31).
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    floor: int = Field(gt=0)
    ceiling: int = Field(gt=0)

    @model_validator(mode="after")
    def _floor_under_ceiling(self) -> "LeashBounds":
        if self.floor > self.ceiling:
            raise ValueError(f"leash floor {self.floor} exceeds ceiling {self.ceiling}")
        return self

    def clamp(self, days: int) -> int:
        return max(self.floor, min(self.ceiling, days))


class LeashBoundsTable(BaseModel):
    """Per-horizon leash bounds, keyed like ``TimeStopDays``."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    days: LeashBounds
    weeks: LeashBounds
    months: LeashBounds

    def for_horizon(self, horizon: str) -> LeashBounds:
        value = getattr(self, horizon, None)
        if not isinstance(value, LeashBounds):
            raise KeyError(f"{horizon!r} is not a configured time horizon")
        return value


class ReviewTriggerConfig(BaseModel):
    """When a price move forces a review out of cadence (ruling 2026-08-31).

    A trigger sets a flag and nothing else. It never closes a position — its job
    is to force the question, not to answer it.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    #: Favourable move from the last review's price that forces a re-read.
    up_fraction: Decimal = Field(gt=Decimal("0"))
    #: Adverse move that does the same. Deliberately TIGHTER than
    #: ``max_loss_fraction``: a downside trigger at the stop distance fires in the
    #: same cycle the stop closes the position, which is no trigger at all.
    down_fraction: Decimal = Field(gt=Decimal("0"))
    #: Ceiling on out-of-cadence reviews per UTC day, so a volatile week cannot
    #: eat the research budget.
    max_per_day: int = Field(ge=0)


class RatchetConfig(BaseModel):
    """The trailing backstop under the review layer (ruling 2026-08-31).

    Not a profit target: it arms only after a gain that has already happened, it
    takes no view on where price is going, and it exists solely so a resolved
    winner cannot fully round-trip in the gap between reviews.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    #: Unrealised gain over entry at which the trailing stop engages.
    arm_at_gain: Decimal = Field(gt=Decimal("0"))
    #: Distance below the position's high-water mark the stop then follows at.
    trail_fraction: Decimal = Field(gt=Decimal("0"), lt=Decimal("1"))


class ReviewCloseProbation(BaseModel):
    """Exit-authority probation (human ruling 2026-09-02, from live LLM-agent
    evidence): for ``days`` from ``start_date``, a review CLOSE verdict on a
    position that is BOTH profitable AND validity-intact is SHADOWED — written
    to the audit log with the mark, never executed — while stops, ratchet,
    leash, and invalidation retain full authority, and closes on invalidated or
    displaced theses still execute. The forward engine grades every shadow; the
    grant/deny ruling at the end of the window reads that evidence (n≥20)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    start_date: date
    days: int = Field(default=90, gt=0)

    def active_on(self, day: date) -> bool:
        return self.start_date <= day < self.start_date + timedelta(days=self.days)


class ExitsConfig(BaseModel):
    """Deterministic guardrails plus the thesis-review cadence."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    #: Close at or below entry_price x (1 - fraction). Frozen per position at entry.
    max_loss_fraction: Decimal = Field(gt=Decimal("0"), le=Decimal("1"))
    #: Fallback leash when a report states no expected_resolution_date. The
    #: primary source is the report's own date (ruling 2026-08-31); this is what
    #: a report that declines to date itself gets.
    time_stop_days: TimeStopDays
    #: Bounds every leash is clamped into, whatever its source.
    leash_bounds: LeashBoundsTable
    #: AGGRESSION RULING 2026-09-18 (lever 3): the bounds a CLASS 1 position's
    #: leash is clamped into instead — the weeks floor 14 -> 7 so a fast-class
    #: thesis that has not worked in a week can be let go. None = every class
    #: uses ``leash_bounds``. The lagged classes are untouched by ruling.
    fast_class_leash_bounds: Optional[LeashBoundsTable] = None
    thesis_review_interval_hours: int = Field(gt=0)
    review_trigger: ReviewTriggerConfig
    ratchet: RatchetConfig
    #: None = no probation (pre-ruling behavior: every close verdict executes).
    review_close_probation: Optional[ReviewCloseProbation] = None
    #: The trim half of position scaling (ruling 2026-09-02): a review verdict
    #: of resolution=partial on a position in profit sells this fraction of the
    #: position, at most once per position (RULED 2026-09-02: once, not
    #: repeated halving — a position re-triggering partial after its trim is
    #: asked to close instead, and the review prompt says so). 0 disables
    #: trims. Risk-reducing; never shadowed. The ADD half is the add decision
    #: (ruling 2026-09-16, ``add_decisions``), signal-driven, not review-driven.
    review_trim_fraction: Decimal = Field(
        default=Decimal("0.5"), ge=Decimal("0"), lt=Decimal("1")
    )

    def leash_bounds_for(self, horizon: str, signal_class: str = "") -> LeashBounds:
        """The bounds this position's leash clamps into: the fast-class table for
        a Class 1 position when one is configured, ``leash_bounds`` otherwise."""
        if self.fast_class_leash_bounds is not None and str(signal_class) == "class_1":
            return self.fast_class_leash_bounds.for_horizon(horizon)
        return self.leash_bounds.for_horizon(horizon)

    @model_validator(mode="after")
    def _fallbacks_sit_inside_their_bounds(self) -> "ExitsConfig":
        """A fallback outside its own bounds would be silently clamped, which is a
        config that does not say what it does."""
        tables = [("", self.leash_bounds)]
        if self.fast_class_leash_bounds is not None:
            tables.append(("fast-class ", self.fast_class_leash_bounds))
        for label, table in tables:
            for horizon in ("days", "weeks", "months"):
                fallback = self.time_stop_days.for_horizon(horizon)
                bounds = table.for_horizon(horizon)
                if not bounds.floor <= fallback <= bounds.ceiling:
                    raise ValueError(
                        f"{horizon} fallback leash {fallback} sits outside its "
                        f"{label}bounds {bounds.floor}-{bounds.ceiling}"
                    )
        return self


class ConvergenceConfig(BaseModel):
    """Signal convergence: registry window and dispatch bonuses (ruling 2026-09-01).

    ORDERING AND CONTEXT ONLY. The bonuses join the dispatch sort key — which
    admitted signals spend limited research slots first — and the registry's
    summary joins the research prompt as fenced data. Nothing here can touch a
    cap, a size, or the gate, by the same rule as the 2026-08-26 dispatch weight.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    #: How long a signal counts as "active" on its symbol.
    window_days: int = Field(default=14, gt=0)
    #: 4a cross-filer clustering: bonus per OTHER congressional filer disclosing
    #: a purchase of the same name inside the window, and its cap. Sized against
    #: the base weight's log10(amount) scale (~4-7): two clustered filers move a
    #: signal several days of freshness up the queue, never across a class.
    cluster_bonus_per_filer: Decimal = Field(default=Decimal("1.0"), ge=Decimal("0"))
    cluster_bonus_cap: Decimal = Field(default=Decimal("3.0"), ge=Decimal("0"))
    #: Source-diversity bonus: per OTHER independent source active on the name.
    #: DIVERSITY, never count — ten posts from one account are one source.
    diversity_bonus_per_source: Decimal = Field(
        default=Decimal("0.5"), ge=Decimal("0")
    )
    diversity_bonus_cap: Decimal = Field(default=Decimal("2.0"), ge=Decimal("0"))
    #: Most recent prior research verdicts on the name shown to the research pass.
    max_prior_verdicts: int = Field(default=3, gt=0)


class DrawdownStep(BaseModel):
    """One rung of the drawdown ladder: at or beyond this drawdown, this multiplier."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    at: Decimal = Field(gt=Decimal("0"), lt=Decimal("1"))
    multiplier: Decimal = Field(gt=Decimal("0"), le=Decimal("1"))


class RegimeStep(BaseModel):
    """One rung of the regime scalar: at or above this VIX close, this multiplier."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    vix_at_or_above: Decimal = Field(gt=Decimal("0"))
    multiplier: Decimal = Field(gt=Decimal("0"), le=Decimal("1"))


class RegimeScalarConfig(BaseModel):
    """The volatility-regime scalar (approved 2026-09-01, built 2026-09-02)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    enabled: bool = True
    thresholds: tuple[RegimeStep, ...] = (
        RegimeStep(vix_at_or_above=Decimal("25"), multiplier=Decimal("0.75")),
        RegimeStep(vix_at_or_above=Decimal("35"), multiplier=Decimal("0.5")),
    )
    #: A VIX close older than this many calendar days is treated as MISSING.
    max_age_days: int = Field(default=7, gt=0)

    @model_validator(mode="after")
    def _rungs_descend(self) -> "RegimeScalarConfig":
        rungs = self.thresholds
        for earlier, later in zip(rungs, rungs[1:]):
            if not (
                earlier.vix_at_or_above < later.vix_at_or_above
                and earlier.multiplier >= later.multiplier
            ):
                raise ValueError(
                    "regime rungs must rise in VIX and never rise in multiplier"
                )
        return self


class BoundaryConfirmationConfig(BaseModel):
    """Boundary confirmation (human ruling 2026-09-02, built after the
    diagnosis ruled the sizing-floor band stochastic: five identical-input
    replays of the same case spanned long/38-54 and no_position/30-72).

    A tradeable entry verdict whose confidence lands in [floor, floor + band)
    must be CONFIRMED by a second independent pass — same tier, fresh context —
    that also returns the same direction at or above the floor; the LOWER of
    the two confidences is the one that sizes. Disagreement is a typed
    rejection, ``unconfirmed_boundary``. Only floor-band candidates pay the
    extra pass; a verdict comfortably above the band sizes exactly as before.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    #: RETIRED (human ruling 2026-10-07): the self-consistency vote below
    #: replaced it - one vote, not both. The field stays so old configs load;
    #: nothing reads it.
    enabled: bool = False
    band_width: int = Field(default=10, gt=0)


class SelfConsistencyConfig(BaseModel):
    """Self-consistency vote (human ruling 2026-10-07, replacing boundary
    confirmation). Diagnosis: five single-pass replays of every golden case
    put the noise where the trades are - every long outside one Form 4 cluster
    was a minority verdict (1-2 of 5), and the five noisy cases spanned 20-40
    confidence points on identical input at T=0. The noise is search variance;
    the fix is a vote, not a temperature.

    A first-pass long (or puts), an add verdict, a review that would close or
    trim, or ANY verdict whose confidence lies within ``margin`` of a live
    threshold buys ``k`` more independent full passes. Majority direction;
    median confidence among the majority samples (rounded down); ties and
    incomplete votes resolve to no position / hold (Constraint #6). The
    vote can only confirm or kill a tradeable verdict, never enlarge one, so
    absent-section defaults are safe.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    enabled: bool = True
    #: Extra independent samples beyond the first pass (k=2 -> three votes).
    k: int = Field(default=2, ge=1, le=6)
    #: Points either side of a threshold that trigger a vote on a decline.
    margin: int = Field(default=10, ge=0, le=30)
    #: The live thresholds: the sizing floor, the band edge, the band top.
    thresholds: tuple[int, ...] = (45, 50, 70)
    #: Reviews that would close or trim vote too.
    reviews: bool = True


class RewardRiskConfig(BaseModel):
    """The deterministic reward:risk gate (ruling 2026-09-02).

    ``(target - entry) / (entry x stop_fraction) >= min_ratio`` required before
    sizing, on judged EQUITY longs. One-sided by construction: the model's own
    target claim can only VETO an entry, never enlarge one — a gamed target
    passes into ordinary sizing, and the claim sits on the record to be graded.
    A tradeable direction with no target is rejected (Constraint #6). Options
    entries are excluded (premium is the risk; the delta bands and halved table
    govern). A missing quote at check time fails OPEN — the order-construction
    stage already refuses to price an order without a quote, so the real block
    is downstream and this check must not double-reject on missing data.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    enabled: bool = True
    #: The ABSOLUTE reward:risk floor. Since the adaptive-standards ruling
    #: (2026-10-06) it guards the annualized test below against a target so
    #: close to the stop that scaling flatters it; the yaml sets 0.8.
    min_ratio: Decimal = Field(default=Decimal("1.5"), gt=Decimal("0"))
    #: The stop distance assumed when ATR data is missing — mirrors
    #: exits.max_loss_fraction, the regime such a position actually gets.
    fallback_stop_fraction: Decimal = Field(
        default=Decimal("0.15"), gt=Decimal("0"), lt=Decimal("1")
    )
    #: ADAPTIVE STANDARDS (human ruling 2026-10-06): the base annualized
    #: expected-return hurdle — (target − entry)/entry × 365/days — where days
    #: run from the report's expected_resolution_date clamped into the leash
    #: bounds. None keeps the flat reward:risk test alone (the pre-ruling gate).
    annualized_hurdle: Optional[Decimal] = Field(default=None, gt=Decimal("0"))
    #: hurdle = base × (1 + k × u), u = how contested judged capital is
    #: (deployment and queue pressure — the opportunity set, never P&L).
    opportunity_cost_k: Decimal = Field(default=Decimal("0.5"), ge=Decimal("0"))
    #: The judged position-count target the queue-pressure term divides by.
    target_positions: int = Field(default=20, gt=0)


class AtrSizingConfig(BaseModel):
    """Volatility-adjusted sizing and stops (human ruling 2026-09-02).

    NEW judged EQUITY entries only: the stop moves from the fixed 15% to
    ``k x ATR(14)/price`` clamped into [stop_floor, stop_ceiling], and the size
    equalizes dollar risk — ``min(band capital, band capital x
    risk_budget_fraction / stop distance)`` — which can only SHRINK below the
    band (the band caps stay ceilings; with the shipped numbers the min binds
    at any stop tighter than 15%). Options excluded (premium is the stop);
    held positions keep the stops they were opened with; the mechanical arm
    has no price stop at all. Missing ATR data falls back to the fixed-15%
    regime — status quo ante, never a fabricated volatility.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    enabled: bool = True
    k: Decimal = Field(default=Decimal("2.5"), gt=Decimal("0"))
    stop_floor: Decimal = Field(default=Decimal("0.08"), gt=Decimal("0"))
    stop_ceiling: Decimal = Field(default=Decimal("0.20"), gt=Decimal("0"))
    #: Dollar risk per position as a fraction of the band's capital — 0.15
    #: matches the old fixed stop, so the worst-case loss per position is
    #: unchanged by this ruling.
    risk_budget_fraction: Decimal = Field(default=Decimal("0.15"), gt=Decimal("0"))
    #: The adverse review trigger as a fraction of the position's own stop
    #: distance — the trigger must fire while there is still a decision to
    #: make, whatever the stop is.
    trigger_down_of_stop: Decimal = Field(
        default=Decimal("0.66"), gt=Decimal("0"), lt=Decimal("1")
    )

    @model_validator(mode="after")
    def _floor_under_ceiling(self) -> "AtrSizingConfig":
        if self.stop_floor > self.stop_ceiling:
            raise ValueError(
                f"ATR stop floor {self.stop_floor} exceeds ceiling "
                f"{self.stop_ceiling}"
            )
        return self


class RiskScalarsConfig(BaseModel):
    """Post-table sizing multipliers (human rulings 2026-09-01/02): the graduated
    drawdown ladder and the volatility-regime scalar, composed at ONE point.

    Both are ≤1.0 BY VALIDATION — this section can only ever shrink a size, so
    the file's "nothing here can widen a risk limit" contract holds. Applied to
    NEW judged entries only, after the confidence table, LLM-unreachable; the
    mechanical arm never passes through the pipeline's sizing and is exempt by
    construction. The kill switch at 12% is UNTOUCHED — the ladder's last rung
    deliberately stops below it.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    enabled: bool = True
    drawdown_steps: tuple[DrawdownStep, ...] = (
        DrawdownStep(at=Decimal("0.06"), multiplier=Decimal("0.75")),
        DrawdownStep(at=Decimal("0.10"), multiplier=Decimal("0.5")),
    )
    regime: RegimeScalarConfig = Field(default_factory=RegimeScalarConfig)

    @model_validator(mode="after")
    def _ladder_descends(self) -> "RiskScalarsConfig":
        steps = self.drawdown_steps
        for earlier, later in zip(steps, steps[1:]):
            if not (earlier.at < later.at and earlier.multiplier >= later.multiplier):
                raise ValueError(
                    "ladder steps must deepen in drawdown and never rise in "
                    "multiplier"
                )
        return self


class StressWindow(BaseModel):
    """One historical window the stress test (ruling 2026-09-02) replays the
    current book through. Report-only; nothing reads these to trade."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    name: str
    start: date
    end: date

    @model_validator(mode="after")
    def _start_before_end(self) -> "StressWindow":
        if self.start >= self.end:
            raise ValueError(f"stress window {self.name}: start must precede end")
        return self


class OverreactionScreenConfig(BaseModel):
    """Overreaction-fade MEASUREMENT half (human ruling 2026-09-03). A
    deterministic screen over completed SIP daily bars writing measurement-only
    rows (source overreaction_screen, code overreaction_candidate) for the
    forward engine to grade — the registered home of that source, which is a
    market-data screen, not a fetched feed (no scanner, no research tier, outside
    convergence). Nothing here trades or sizes."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    enabled: bool = True
    #: The ruled X: a row's "candidate" flag. Fractions of price.
    drop_threshold: Decimal = Field(default=Decimal("0.07"), gt=Decimal("0"), lt=Decimal("1"))
    #: Also stamped on the row so X can be tuned from the data, not re-run.
    flag_thresholds: tuple[Decimal, ...] = (Decimal("0.06"), Decimal("0.08"))
    #: Session volume over the prior adv_days average must reach this.
    volume_ratio_min: Decimal = Field(default=Decimal("1.5"), gt=Decimal("0"))
    adv_days: int = Field(default=20, gt=0)
    #: SPY same-day return at or below -this marks a "market day" event.
    market_day_threshold: Decimal = Field(default=Decimal("0.02"), gt=Decimal("0"))
    #: How far back the universe looks for researched / active names when the
    #: screen runs — wider than the convergence window so a backfill sees the
    #: names that were live at the time. Days.
    universe_window_days: int = Field(default=60, gt=0)


class AddDecisionsConfig(BaseModel):
    """Same-name entries as add decisions (human ruling 2026-09-16).

    One judged position per symbol: a tradeable signal on a held name is
    researched as an ADD DECISION (add/hold with an add fraction) instead of
    opening a second position. The combined size is capped at the confidence
    band of the NEW verdict, widened by ``family_bump_bands`` when the new
    signal's source family differs from the position's originating family,
    and never past the hard cap. ``enabled: false`` restores the pre-ruling
    behaviour (a second position per signal) — which is itself a ruling.
    """

    model_config = ConfigDict(frozen=True, extra="forbid")

    enabled: bool = True
    #: 0 or 1: how many bands the combined cap widens for an independent family.
    family_bump_bands: int = Field(default=1, ge=0, le=1)


class MarketDataConfig(BaseModel):
    """Settings for the production price source. Consumed at wiring time —
    ``AlpacaPriceSource(feed=..., max_quote_age_seconds=...)`` — because the
    execution package cannot import this one."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    feed: str
    max_quote_age_seconds: int = Field(gt=0)


class ResearchClassCaps(BaseModel):
    """Combined daily research caps by latency class (AGGRESSION RULING
    2026-09-18, revised: the 40-pass budget does not grow; loosened filters mean
    better candidates compete for the SAME slots and dispatch weight decides).
    Class 1 sources share one pool, Class 2 and 3 share another; per-source caps
    still apply inside each. The remainder of the entry ceiling is headroom
    nobody may spend, and the review reserve sits outside both pools."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    class_1: int = Field(ge=0)
    class_2_3: int = Field(ge=0)

    def bucket(self, signal_class: str) -> str:
        return "class_1" if str(signal_class) == "class_1" else "class_2_3"

    def cap_for(self, signal_class: str) -> int:
        return self.class_1 if self.bucket(signal_class) == "class_1" else self.class_2_3


class DispatchConfig(BaseModel):
    """Cross-source dispatch scoring (AGGRESSION RULING 2026-09-18, step 2 as
    revised: selection-constrained, not supply-constrained). When ``scored`` is
    on, the dispatch sort ranks by the comparable score in
    ``config/dispatch_priors.yaml`` instead of the per-source dispatch weight,
    and the filing sources listed in ``pooled_sources`` compete in RELEASE
    WINDOWS: they wait until the next window, are ranked together, and each
    source may spend at most ceil(remaining cap / remaining windows today) in a
    window, so the day's slots spread across the session instead of going to
    whatever arrived first. Posts and callers (speed is edge) dispatch at once,
    scored. Off = the 2026-08-26 behaviour exactly."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    scored: bool = False
    pool_release_interval_minutes: int = Field(default=30, gt=0)
    pooled_sources: tuple[str, ...] = ()


class AttentionMomentumConfig(BaseModel):
    """The attention-momentum screen (risk-on redirect, human ruling
    2026-10-08, item 6): events this system already recorded, CONFIRMED by the
    market within a few sessions. Thresholds are the pre-registered ones."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    enabled: bool = True
    #: Funnel sources whose events are eligible.
    event_sources: tuple[str, ...] = (
        "congressional_disclosures",
        "form4_insiders",
        "gov_contract_awards",
        "form_8k",
    )
    #: Calendar days of funnel history read each morning.
    lookback_calendar_days: int = Field(default=10, ge=3, le=30)
    #: Confirmation must land on one of t0+1 .. t0+confirm_sessions.
    confirm_sessions: int = Field(default=3, ge=1, le=5)
    #: Pre-event high = max close of this many sessions before t0.
    pre_high_sessions: int = Field(default=5, ge=1)
    #: Volume baseline = average of this many sessions ending t0-1.
    volume_avg_sessions: int = Field(default=20, ge=5)
    volume_multiple: Decimal = Field(default=Decimal("2.0"), gt=0)
    #: The screen reads completed sessions only; it runs once per session day
    #: at the first poll at/after this New York time.
    earliest_new_york: str = "09:35"
    #: Cap on symbols screened per morning (bars are fetched in batches).
    max_symbols: int = Field(default=600, ge=1)


class AggressiveSleeveConfig(BaseModel):
    """The aggressive sleeve's routing and sizing (risk-on redirect, human
    ruling 2026-10-08). Sizing is a FIXED RISK BUDGET: capital = sleeve NAV x
    risk_budget_fraction / stop, the stop = stop_atr_k x ATR(14)/price clamped
    into [stop_floor, stop_ceiling]. Confidence gates entry (the sizing floor)
    and never scales size; nothing here reads P&L or a target (Constraint #6).
    Disabled by default so a config written before the redirect is unchanged."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    enabled: bool = False
    #: Signal sources whose verdicts size in the aggressive sleeve.
    sources: tuple[str, ...] = ("attention_momentum",)
    risk_budget_fraction: Decimal = Field(default=Decimal("0.02"), gt=0, le=Decimal("0.05"))
    stop_atr_k: Decimal = Field(default=Decimal("2.5"), gt=0)
    stop_floor: Decimal = Field(default=Decimal("0.04"), gt=0, lt=1)
    stop_ceiling: Decimal = Field(default=Decimal("0.20"), gt=0, lt=1)
    #: Time cap for a swing position: 60 sessions ~ 84 calendar days.
    leash_days: int = Field(default=84, ge=1, le=367)
    attention: AttentionMomentumConfig = Field(default_factory=AttentionMomentumConfig)


class ExecutionTestConfig(BaseModel):
    """The B execution test (human ruling 2026-10-09 evening): the SPY
    noise-area momentum rules, long SPY above the upper band, SH bought below
    the lower band, run LIVE in the aggressive paper sleeve for a fixed number
    of sessions to prove the intraday plumbing - entries, trailing stops, the
    15:50 close-out, the inverse-ETF leg, the PDT gate. Not a strategy: fixed
    risk per trade, no LLM, its own attribution bucket outside every alpha
    line. Stops itself after ``max_sessions``."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    enabled: bool = False
    #: The first session that counts; the test runs ``max_sessions`` sessions.
    first_session: Optional[date] = None
    max_sessions: int = Field(default=20, ge=1, le=60)
    symbol: str = "SPY"
    inverse_symbol: str = "SH"
    #: Fixed risk per trade, as a fraction of the aggressive sleeve NAV.
    risk_fraction: Decimal = Field(default=Decimal("0.01"), gt=0, le=Decimal("0.02"))
    lookback_sessions: int = Field(default=14, ge=5, le=30)
    #: Decision marks, New York time: first, last, step (minutes).
    first_decision: str = "10:00"
    last_decision: str = "15:30"
    step_minutes: int = Field(default=30, ge=5, le=60)
    close_out: str = "15:50"
    #: A decision evaluated later than this after its mark is a timing fault.
    decision_grace_minutes: int = Field(default=5, ge=1, le=15)
    #: The smallest stop distance used for sizing, as a fraction of price
    #: (a stop sitting on the price would size without bound).
    min_stop_fraction: Decimal = Field(default=Decimal("0.001"), gt=0)
    #: Marketable-limit buffer for entries and exits, fraction of the quote.
    limit_buffer: Decimal = Field(default=Decimal("0.001"), ge=0, le=Decimal("0.01"))


class MomentumSleeveConfig(BaseModel):
    """The momentum sleeve's in-session engine (human ruling 2026-10-13).

    v1's monthly plan (``data/momentum/plan-YYYY-MM.json``, written by the
    prep job) is executed by rules from ``trade_after`` on its rebalance day:
    sells first, then buys, one working order at a time, every order through
    the gate. The cap table lives in ``risk_limits.yaml momentum_sleeve``;
    this block holds only the engine's timing and order mechanics."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    enabled: bool = True
    #: New York time. The plan trades only inside this window.
    trade_after: str = "10:00"
    trade_before: str = "15:30"
    #: A started rebalance carries from session to session until every target
    #: is within ``drift_tolerance`` (at least 90% funded) or the month ends
    #: (human ruling 2026-11-04, replacing a 3-session cap that left SN 2%
    #: funded); a genuine cash shortfall is reported once a day, never silent.
    #: A plan not started within this many calendar days of its rebalance
    #: date (the session was down) is skipped for the month, not chased.
    plan_valid_days: int = Field(default=7, ge=1, le=14)
    #: A name whose holding is within this fraction of its target value is
    #: left alone (fewer trades - my reading, flagged: the backtest trades
    #: every name to exact weight and charges the cost).
    drift_tolerance: Decimal = Field(default=Decimal("0.10"), ge=0, lt=1)
    #: Marketable limits: quote x (1 + buffer) to buy; bid (or quote x
    #: (1 - buffer)) to sell.
    limit_buffer: Decimal = Field(default=Decimal("0.002"), ge=0, le=Decimal("0.01"))
    #: An order still working after this long is cancelled and re-priced.
    fill_wait_seconds: int = Field(default=120, ge=10, le=1800)
    #: How often held names are marked to market outside a rebalance.
    mark_interval_seconds: int = Field(default=300, ge=30, le=3600)
    #: Held names are marked at the MID of one quote; a quote whose spread is
    #: wider than this fraction of the mid is not a price (a thin IEX book)
    #: and the previous mark stands (human ruling 2026-11-04).
    mark_max_spread: Decimal = Field(default=Decimal("0.02"), gt=0, le=Decimal("0.10"))


class LearningConfig(BaseModel):
    """The learning loop's journal step (human rulings 2026-10-14 and
    2026-11-04): post-mortems of resolved judged decisions, written by the
    momentum prep unit's evening run (``python -m orchestrator learn``)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    #: Off until the post-mortem writer's golden replay and live round trip pass.
    enabled: bool = False
    #: The cheapest model that does it reliably (pinned; research.yaml).
    model: str = "claude-haiku-4-5-20251001"
    max_tokens: int = Field(default=1200, ge=300, le=4000)
    #: One run's ceilings: the first run is the backfill.
    max_entries_per_run: int = Field(default=800, ge=1, le=5000)
    max_spend_per_run_usd: Decimal = Field(default=Decimal("4.00"), gt=0, le=Decimal("20"))
    #: Under the data directory.
    journal_file: str = "learning/journal.jsonl"
    #: Lessons for entries written before the lesson field (ruling 2026-12-10,
    #: night): their own append-only file, and one run's ceilings for the
    #: backfill (after the day's post-mortems, on its own spend cap).
    lessons_file: str = "learning/lessons.jsonl"
    lesson_backfill_max_calls: int = Field(default=500, ge=0, le=5000)
    lesson_backfill_max_spend_usd: Decimal = Field(default=Decimal("3.00"), ge=0, le=Decimal("10"))
    #: Market-data cache for sectors and bars (not production data).
    cache_dir: str = "~/agentic-cache/learning"


class MemoConfig(BaseModel):
    """The Friday portfolio memo (human ruling 2026-12-10, design 1.6): code
    computes every holding as a percentage of its account's value, the model
    writes about them. For the human only: never an input to a prompt, a plan
    or sizing (``orchestrator/memo.py``)."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    #: Off until its golden replay and live round trip pass and a reviewed
    #: commit switches it on; the weekly then writes it every Friday.
    enabled: bool = False
    #: The production research client's class_3 tier (pinned claude-sonnet-4-6)
    #: with its search budget raised, as the momentum veto's reviewer runs.
    tier: str = "class_3"
    max_searches: int = Field(default=3, ge=0, le=5)
    search_tool: str = "web_search_20250305"
    timeout_seconds: int = Field(default=300, ge=30, le=900)
    #: One run's hard cap: a pass starts only below it (design: ~$0.15 a week).
    cap_usd: Decimal = Field(default=Decimal("0.50"), gt=0, le=Decimal("2"))
    #: Sessions of daily returns behind each beta to SPY; fewer than
    #: ``beta_min_sessions`` and the beta is n/a, never guessed.
    beta_sessions: int = Field(default=60, ge=20, le=250)
    beta_min_sessions: int = Field(default=40, ge=10, le=250)
    #: Under the data directory: <week>.md for the human, <week>.json for the feed.
    directory: str = "memo"


class MomentumPrepConfig(BaseModel):
    """The momentum book's monthly prep job (human ruling 2026-10-13):
    ``python -m orchestrator momentum-prep``, run by its own unit. It builds
    the data, computes v1's plan, runs the AI veto of new entrants and the
    sentiment log, computes the shadows, and writes ``data/momentum/``."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    #: Market-data cache (not production data); one dated folder per run.
    cache_dir: str = "~/agentic-cache/momentum"
    #: History fetched: 36-month regressions behind a 3-year simulated book
    #: (the vol-scaling target), plus margin.
    history_years: int = Field(default=7, ge=5, le=12)
    #: New York time. Evening: plan the next month after the last session
    #: of this one. Morning catch-up on the rebalance day itself, before
    #: ``morning_before``.
    evening_after: str = "18:15"
    morning_before: str = "09:15"
    #: The AI leg: at most this many reviews a run, a hard dollar cap, and a
    #: pass starts only with ``review_reserve_usd`` of headroom.
    max_reviews: int = Field(default=30, ge=0, le=60)
    review_cap_usd: Decimal = Field(default=Decimal("8"), ge=0)
    review_reserve_usd: Decimal = Field(default=Decimal("0.40"), gt=0)
    #: Searches per review (class_3 allows 1; golden replay 2026-10-13 showed a
    #: twelve-month news check needs more).
    review_max_searches: int = Field(default=3, ge=1, le=5)
    #: The plain search tool and a per-request timeout (the lab's settings).
    review_search_tool: str = "web_search_20250305"
    review_timeout_seconds: int = Field(default=300, ge=30, le=900)
    #: A one-time OFF-CYCLE plan (human ruling 2026-10-14: v1.1 goes live at
    #: the next session, not the next month): the prep builds a plan for this
    #: session from the prior close - only while the day has not passed and
    #: its plan does not exist yet - then the monthly schedule carries on.
    off_cycle_rebalance_date: Optional[date] = None
    #: Universe version 2 (rulings 2026-10-14: the 18-month current-filer
    #: rule, current SEC share counts only, the Finnhub market-cap fallback)
    #: applies to plans and shadows for rebalances on or after this day;
    #: earlier months keep the universe they traded on (version 1).
    universe_v2_from: date = date(2026, 11, 2)

    def universe_version(self, rebalance_day: str) -> int:
        return 2 if rebalance_day >= self.universe_v2_from.isoformat() else 1


class OrchestratorConfig(BaseModel):
    """Loop cadence and the daily research budget."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    version: int
    #: Research passes per UTC day. Zero is a valid, if inert, configuration.
    max_research_passes_per_day: int = Field(ge=0)
    #: Share of the day's passes reserved for exit reviews (ruling 2026-08-31).
    #: Entries stop at (1 - this); reviews may spend the whole remainder. A floor
    #: under the exit layer, not a ceiling on it.
    review_budget_reserve_fraction: Decimal = Field(
        default=Decimal("0.25"), ge=Decimal("0"), lt=Decimal("1")
    )
    #: Dollars of estimated research spend per UTC day before ONE COST warning
    #: line goes to run.log. A warning, not a stop — the pass budget above is
    #: the hard ceiling; this makes the bill visible before the console does.
    daily_cost_warning_usd: Decimal = Field(default=Decimal("10"), ge=Decimal("0"))
    #: None = no class caps (pre-ruling: per-source caps and the budget alone).
    research_class_caps: Optional[ResearchClassCaps] = None
    dispatch: DispatchConfig = Field(default_factory=DispatchConfig)

    @model_validator(mode="after")
    def _class_caps_fit_the_entry_ceiling(self) -> "OrchestratorConfig":
        """The class pools may not promise more passes than entries can spend:
        class_1 + class_2_3 <= max - review reserve (rounded down, as the
        budget rounds it)."""
        caps = self.research_class_caps
        if caps is None:
            return self
        reserve = int(
            (Decimal(self.max_research_passes_per_day) * self.review_budget_reserve_fraction)
            .to_integral_value(rounding="ROUND_FLOOR")
        )
        ceiling = self.max_research_passes_per_day - reserve
        if caps.class_1 + caps.class_2_3 > ceiling:
            raise ValueError(
                f"research_class_caps {caps.class_1} + {caps.class_2_3} exceed the entry "
                f"ceiling {ceiling} ({self.max_research_passes_per_day} passes less the "
                f"{reserve}-pass review reserve)"
            )
        return self
    tick_interval_seconds: int = Field(gt=0)
    account_type: AccountType
    exits: ExitsConfig
    market_data: MarketDataConfig
    #: Historical windows for `orchestrator stress` (ruling 2026-09-02).
    #: Report-only, so an absent section is an empty report, not an error.
    stress_windows: tuple[StressWindow, ...] = ()
    #: The overreaction-fade measurement screen (ruling 2026-09-03).
    overreaction_screen: OverreactionScreenConfig = Field(
        default_factory=OverreactionScreenConfig
    )
    #: Signal convergence (ruling 2026-09-01). Defaults apply when the yaml has
    #: no section — the registry is context and ordering, not a risk control, so
    #: an absent section means the shipped defaults rather than a startup error.
    convergence: ConvergenceConfig = Field(default_factory=ConvergenceConfig)
    #: Post-table sizing scalars (rulings 2026-09-01/02). Validation-bounded to
    #: ≤1.0, so the defaults applying on an absent section can only shrink.
    risk_scalars: RiskScalarsConfig = Field(default_factory=RiskScalarsConfig)
    #: Volatility-adjusted sizing and stops (ruling 2026-09-02). The resize can
    #: only shrink below the band, so absent-section defaults are safe here too.
    atr_sizing: AtrSizingConfig = Field(default_factory=AtrSizingConfig)
    #: Execution-fidelity haircut (ruling 2026-09-02): basis points per FILL
    #: SIDE the attribution report subtracts to render paper P&L as live-ish
    #: P&L alongside the raw number. Reporting only — nothing trades on it.
    slippage_haircut_bps: Decimal = Field(default=Decimal("5"), ge=Decimal("0"))
    #: The reward:risk gate (ruling 2026-09-02): veto-only, can never widen risk,
    #: so absent-section defaults are safe.
    reward_risk: RewardRiskConfig = Field(default_factory=RewardRiskConfig)
    #: Boundary confirmation (ruling 2026-09-02): a second pass can only block
    #: or shrink a floor-band entry, never enlarge one — defaults are safe.
    boundary_confirmation: BoundaryConfirmationConfig = Field(
        default_factory=BoundaryConfirmationConfig
    )
    #: Self-consistency vote (ruling 2026-10-07): replaced boundary
    #: confirmation. Confirms or kills a tradeable verdict, never enlarges it.
    self_consistency: SelfConsistencyConfig = Field(default_factory=SelfConsistencyConfig)
    #: The aggressive sleeve (risk-on redirect, human ruling 2026-10-08).
    aggressive_sleeve: AggressiveSleeveConfig = Field(default_factory=AggressiveSleeveConfig)
    execution_test: ExecutionTestConfig = Field(default_factory=ExecutionTestConfig)
    #: The momentum sleeve's engine (ruling 2026-10-13). Buys also need
    #: risk_limits.yaml momentum_sleeve.entries_enabled and a nonzero weight.
    momentum_sleeve: MomentumSleeveConfig = Field(default_factory=MomentumSleeveConfig)
    momentum_prep: MomentumPrepConfig = Field(default_factory=MomentumPrepConfig)
    #: Add decisions (ruling 2026-09-16): one judged position per symbol, adds
    #: under a combined cap. The combined cap can never exceed the hard cap, so
    #: absent-section defaults are safe.
    add_decisions: AddDecisionsConfig = Field(default_factory=AddDecisionsConfig)
    #: The learning loop's journal (human rulings 2026-10-14 and 2026-11-04).
    learning: LearningConfig = Field(default_factory=LearningConfig)
    #: The Friday portfolio memo (human ruling 2026-12-10, design 1.6).
    memo: MemoConfig = Field(default_factory=MemoConfig)

    @classmethod
    def load(cls, path: Optional[Path] = None) -> "OrchestratorConfig":
        path = path or default_orchestrator_path()
        with open(path, "r", encoding="utf-8") as handle:
            return cls.model_validate(yaml.safe_load(handle))


def default_orchestrator_path() -> Path:
    return Path(__file__).resolve().parents[2] / "config" / "orchestrator.yaml"
