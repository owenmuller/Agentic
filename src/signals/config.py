"""Typed view of ``config/signals.yaml``.

As with the risk limits, the YAML is the source of truth and nothing here invents a
default for a source or a cadence. Adding a signal source or a watchlist account
requires human approval (CLAUDE.md § Requires Explicit Human Approval), so a source
that is not in the file is a source that does not get scanned.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Optional

import yaml
from pydantic import BaseModel, ConfigDict, Field, model_validator

ZERO = Decimal("0")
CENTS = Decimal("0.01")

#: Days a monthly feed price is spread over when prorating into a window. A
#: 30-day month slightly overstates a real month, which errs toward flagging —
#: the doubtful direction goes against the feed, not for it.
PRORATION_MONTH_DAYS = 30


class _Strict(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")


@dataclass(frozen=True, slots=True)
class FeedCostRow:
    """One source's share of a window's feed bill, and the arithmetic behind it."""

    class_key: str
    source_id: str
    monthly_cost: Decimal
    #: When this feed started costing money — its start_date, or the window's
    #: start when the source predates the window.
    billed_from: date
    billable_days: int
    cost: Decimal


class PollWindow(_Strict):
    min: int
    max: int

    @property
    def seconds(self) -> int:
        """Poll at the fast end of the window. Class 1 decay is measured in minutes."""
        return self.min


class ClassificationRules(_Strict):
    required_before_research_pass: bool
    labels: tuple[str, ...]
    #: Where a segment with only weak tense markers lands (AGGRESSION RULING
    #: 2026-09-18: forward_call for the X trade-callers; retrospective was the
    #: 2026-08-18 default). The realized-P&L guard runs BEFORE this default and
    #: is not configurable: an explicit result marker is retrospective.
    default_when_ambiguous: str
    when_in_doubt: str
    ambiguity_markers: tuple[str, ...] = ()

    @model_validator(mode="after")
    def _default_is_a_label(self) -> "ClassificationRules":
        if self.default_when_ambiguous not in self.labels:
            raise ValueError(
                f"default_when_ambiguous {self.default_when_ambiguous!r} is not one of "
                f"the configured labels {list(self.labels)}"
            )
        return self


class PrefilterConfig(_Strict):
    """Deterministic research pre-filter thresholds (cost pass, 2026-08-19).

    Free filters in front of expensive LLM judgment. Every field is optional —
    a rule left unset simply does not run. Skips are recorded as ``pre_filter``
    stage rejections, same auditable pattern as the trump_posts theme filter.
    """

    #: Class 2: skip disclosures whose amount-range MAXIMUM is below this many
    #: dollars. Strictly below — a "$1,001 - $15,000" range with the threshold at
    #: 15000 still goes to research.
    min_amount_max: Optional[int] = Field(default=None, gt=0)
    #: Class 2: skip disclosures observed more than this many days after the
    #: trade (ReportDate - TransactionDate). Strictly above.
    max_lag_days: Optional[int] = Field(default=None, gt=0)
    #: Class 2: skip disclosures REPORTED more than this many days ago —
    #: disclosure->today staleness, distinct from the trade->disclosure lag rule
    #: above (ruling 2026-08-26). Steady-state hourly polling sees report ages
    #: of 0-1 day, so this only bites restart/backfill floods, which must die
    #: at the free prefilter instead of flooding the per-source daily cap.
    max_report_age_days: Optional[int] = Field(default=None, gt=0)
    #: Class 2: skip sale disclosures in names the system does not hold — someone
    #: else's exit from a position we never entered is not an entry thesis.
    skip_unheld_sales: bool = False
    #: Class 3: skip filings whose period-of-report is older than this many days.
    #: The research layer has already proven it rejects these; stop paying it to.
    max_period_age_days: Optional[int] = Field(default=None, gt=0)
    #: Form 4 (ruling 2026-09-02): research ONLY signals the fetcher marked as a
    #: qualifying insider CLUSTER (metadata cluster: "true"). Singles are
    #: recorded with code no_cluster — the control group that lets the
    #: forward-return report test whether the cluster rule earns its keep.
    require_cluster: bool = False


class ThemeEtfConfig(_Strict):
    """One policy theme's ETF expression (human ruling 2026-09-15; shortlists
    confirmed 2026-09-16)."""

    #: The liquid ETFs a no-ticker post on this theme may be researched
    #: against — a SHORTLIST: the research pass names the one whose holdings
    #: actually bear the theme's exposure, or declines the mapping.
    etfs: tuple[str, ...] = Field(min_length=1)
    #: Priority when a post matches several themes and their union would exceed
    #: the candidate cap (ruling 2026-09-16): the two highest-weighted matched
    #: themes' lists are kept. Ties break on config order (earlier wins). Default
    #: 0 = order alone decides.
    weight: int = 0
    #: Word-prefix stems, case-insensitive, matched against the post's content
    #: ("tariff" covers tariffs/tariffed) — the same rule as
    #: research_prefilter_themes.
    stems: tuple[str, ...]


class ContractAwardsConfig(_Strict):
    """Relative-size tiers for the government contract awards source (human
    ruling 2026-10-06): the PRIMARY filter is award / market cap, not dollars.
    At or above ``research_min`` (new award, single awardee) a candidate
    researches; at or above ``measure_min`` it is a measurement-only row; below
    that it is a measurement-only row with its own code (the control group).
    ``parser_floor_usd`` only keeps sub-threshold paragraphs out of the funnel."""

    research_min: Decimal = Field(default=Decimal("0.01"), gt=Decimal("0"), lt=Decimal("1"))
    measure_min: Decimal = Field(default=Decimal("0.002"), gt=Decimal("0"), lt=Decimal("1"))
    parser_floor_usd: Decimal = Field(default=Decimal("50000000"), ge=Decimal("0"))
    #: FPDS civilian feed: lowest obligated amount queried.
    fpds_min_obligated_usd: Decimal = Field(default=Decimal("25000000"), ge=Decimal("0"))
    fpds_enabled: bool = True

    @model_validator(mode="after")
    def _ordered(self) -> "ContractAwardsConfig":
        if self.measure_min > self.research_min:
            raise ValueError("contract_awards.measure_min must not exceed research_min")
        return self


class SourceConfig(_Strict):
    id: str
    platforms: tuple[str, ...] = ()
    handle: Optional[str] = None
    treatment: Optional[str] = None
    copy_trade: bool = False
    classification: Optional[ClassificationRules] = None
    providers: tuple[str, ...] = ()
    provider: Optional[str] = None
    #: Named accounts/funds this source watches. Adding an entry requires human
    #: approval (CLAUDE.md); the fetchers read the list, they never extend it.
    watchlist: tuple[dict[str, str], ...] = ()
    #: Filer-name aliases (ruling 2026-09-04): rule-normalised variant -> canonical
    #: name, for the spellings the honorific/suffix/initial rule cannot see. Adds
    #: to signals.filers.DEFAULT_FILER_ALIASES.
    filer_aliases: dict[str, str] = {}
    #: Contact header for sources that require one (SEC EDGAR). Must name an email.
    user_agent: Optional[str] = None
    #: 8-K source (human ruling 2026-09-15): the item numbers a filing must carry
    #: to be emitted at all, and the subset emitted MEASUREMENT-ONLY because no
    #: bearish trading path exists. Human-edited; adding an item is a ruling.
    items_whitelist: tuple[str, ...] = ()
    bearish_items: tuple[str, ...] = ()
    #: Source type. "mirror" marks an unofficial account that republishes another
    #: source's posts; its signals are attributed to ``mirror_of`` for research and
    #: attribution, while the audit record preserves which mirror delivered them.
    type: Optional[str] = None
    #: For mirror sources: the source id the content actually belongs to.
    mirror_of: Optional[str] = None
    #: For mirror sources: a regex the delivered content MUST match to be treated
    #: as the principal's words. Mirror accounts post their own commentary between
    #: relays (verified live 2026-08-20: @TrumpDailyPosts' recent output was 100%
    #: own commentary), and headerless content mislabeled as the principal is a
    #: manipulation channel. Content without the marker is logged to the mirror's
    #: credibility record and never emitted as a principal signal.
    required_marker: Optional[str] = None
    #: For mirror sources: warn in run.log after this many trading days without a
    #: delivery — silence might mean the principal is quiet, or the bot died, and a
    #: human should check which.
    silence_warning_trading_days: Optional[int] = None
    #: For mirror sources: what a silence MEANS for this mirror, when a human has
    #: already ruled on it (2026-09-16: @TrumpDailyPosts posts only its own
    #: commentary now and is retained as a dormant fallback). When set, the
    #: silence line states this instead of asking a human to check.
    silence_note: Optional[str] = None
    #: When set, this source's signals are researched ONLY if they name an
    #: instrument (per the scanner's ticker extraction) or match one of these theme
    #: stems. Everything else is recorded as a pre_filter stage rejection instead of
    #: spending a research pass. Human-approved 2026-08-18 for trump_posts.
    research_prefilter_themes: tuple[str, ...] = ()
    #: THEME -> ETF EXPRESSION (human ruling 2026-09-15). A post from this source
    #: with NO extracted ticker whose content matches exactly one theme here is
    #: researched with the mapped ETF proposed as its instrument; the research
    #: pass may decline the mapping. Two themes matching = ambiguous = no mapping
    #: (Constraint #6). Human-edited; the ETF list is a ruling.
    theme_etf_map: dict[str, ThemeEtfConfig] = {}
    #: Deterministic pre-filter thresholds for this source (class 2/3 rules).
    prefilter: Optional[PrefilterConfig] = None
    #: When true, a forward_call from this source is researched ONLY if the
    #: scanner extracted a ticker (hardening ruling 2026-08-25, nolimitgains:
    #: his genuine calls always name instruments; instrument-less commentary
    #: cannot be traded regardless of research verdict). Everything else is a
    #: no_instrument stage rejection. Scoped per source — Trump theme posts
    #: legitimately trade without tickers via sector effects.
    require_instrument: bool = False
    #: Bare-link rule (2026-08-25): a theme-matched post with no ticker whose
    #: content MINUS URLs is shorter than this is pre_filtered with code
    #: bare_link — a headline with a link is not a thesis, and researching it
    #: is paying a frontier model to read a t.co URL. None = rule off.
    bare_link_min_chars: Optional[int] = None
    #: Per-source research tier (cost architecture 2026-08-25): the model/effort
    #: this source's VERIFICATION pass runs on, naming a tier from research.yaml
    #: ("class_1"..."exit_review"). Unset falls back to the class default —
    #: adversarial-prose sources (trump_posts, nolimitgains) stay on the Opus
    #: flagship that way; structured-callout sources declare the Sonnet tier.
    #: Validated against research.yaml at startup, not here (topology: signals
    #: imports nothing first-party).
    research_tier: Optional[str] = None
    #: Per-source daily research-pass cap (cost governance 2026-08-25). Beyond
    #: it, the day's remaining signals from this source are recorded as
    #: pre_filtered with code source_cap — never silently dropped. None = no cap.
    daily_research_cap: Optional[int] = None
    #: Probation (human ruling 2026-08-25; first source: optionshawk). Signals
    #: classify, research, and accrue credibility exactly as normal, but sizing
    #: short-circuits to zero with rejection code ``probation`` — the audit
    #: trail accumulates the would-have-traded record a promote-or-drop review
    #: needs, and no dollar rides on the source until a human promotes it.
    probation: bool = False
    #: For pay-per-use feeds (X): warn once the day's posts read passes this. A
    #: since_id regression re-reads the same posts every poll, and the bug should
    #: show in run.log before it shows on the bill.
    daily_read_warning: Optional[int] = None
    #: For pay-per-use feeds (X), human ruling 2026-12-29: the first read after a
    #: start goes back to this source's LAST SUCCESSFUL READ, at most this many
    #: hours. Unset, the source keeps the session-gap look-back every X account
    #: shares (24 hours at most, ruling 2026-08-26). Set for the Trump mirror only.
    first_poll_lookback_hours: Optional[int] = Field(default=None, ge=1, le=168)
    #: The spending cap of one read, in posts returned (X bills about half a cent
    #: each). Past it the read stops, the oldest posts in the window stay unread,
    #: and a warning is carded. Required with ``first_poll_lookback_hours``.
    first_poll_max_posts: Optional[int] = Field(default=None, ge=100, le=1000)
    #: What this feed costs per month, in dollars. Attribution prorates it against the
    #: class's P&L: a signal class must out-earn its own feed, and the weekly report
    #: is where that verdict lives. Zero for free feeds and for sources not yet built.
    #: Government contract awards (human ruling 2026-10-06): relative-size tiers.
    contract_awards: Optional[ContractAwardsConfig] = None
    monthly_cost: Decimal = Field(default=Decimal("0"), ge=Decimal("0"))
    #: When this source started costing money — normally the day it was wired
    #: (human ruling 2026-08-28). Attribution bills a feed only from this date,
    #: so a 90-day window over a two-week-old experiment charges two weeks, not
    #: three months. Unset means "bill the whole window": the conservative
    #: reading, and what every source did before start dates existed.
    start_date: Optional[date] = None
    #: Disclosure-reaction measurement (human ruling 2026-09-02): the high-profile
    #: filers whose purchases the forward-return report slices at 1/3/5 days —
    #: does the publication pop exist? Measurement only; nothing trades on this
    #: list, and editing it is editing a report, not a strategy.
    spotlight_filers: tuple[str, ...] = ()

    @model_validator(mode="after")
    def _a_long_look_back_has_a_spending_cap(self) -> "SourceConfig":
        if (self.first_poll_lookback_hours is None) != (self.first_poll_max_posts is None):
            raise ValueError(
                f"source {self.id!r}: first_poll_lookback_hours and first_poll_max_posts are set together "
                f"or not at all (a longer look-back needs its spending cap, ruling 2026-12-29)"
            )
        return self

    @property
    def classifies_posts(self) -> bool:
        return self.classification is not None


class ClassConfig(_Strict):
    name: str
    poll_interval_seconds: int | PollWindow
    market_hours_only: bool = False
    sources: tuple[SourceConfig, ...] = ()
    copy_trade: bool = False
    priced_in_analysis_required: bool = False

    @property
    def interval_seconds(self) -> int:
        interval = self.poll_interval_seconds
        return interval.seconds if isinstance(interval, PollWindow) else interval


class SignalsConfig(_Strict):
    version: int
    classes: dict[str, ClassConfig] = Field(default_factory=dict)

    def klass(self, key: str) -> ClassConfig:
        try:
            return self.classes[key]
        except KeyError as exc:
            raise KeyError(
                f"{key} is not configured in signals.yaml; adding a signal class or "
                f"source requires human approval"
            ) from exc

    def monthly_feed_costs(self) -> dict[str, Decimal]:
        """Standing monthly rate per class key ("class_1"...), ignoring start dates.

        What the class costs in a full month once every source is running. For what
        a REPORTING WINDOW actually cost, use ``feed_cost_for_window`` — the two
        differ for any source younger than the window.
        """
        return {
            key: sum((source.monthly_cost for source in klass.sources), Decimal("0"))
            for key, klass in self.classes.items()
        }

    def feed_cost_breakdown(
        self, window_start: datetime, window_end: datetime
    ) -> tuple[FeedCostRow, ...]:
        """Per-source feed cost over a window, billed from each source's start date.

        The defect this fixes (human ruling 2026-08-28): prorating a monthly
        subscription across a full 90-day window charges an experiment for months
        it was not running, and the keep-or-cut flag then fires on a bill that was
        never paid. A source is billed from the later of its ``start_date`` and the
        window start; days are elapsed days, so a source wired today costs nothing
        yet, and a source with no start_date is billed for the whole window.
        """
        first = window_start.date()
        last = window_end.date()
        rows: list[FeedCostRow] = []
        for key, klass in self.classes.items():
            for source in klass.sources:
                if source.monthly_cost <= ZERO:
                    continue
                billed_from = max(source.start_date or first, first)
                days = max(0, (last - billed_from).days)
                cost = (
                    source.monthly_cost
                    * Decimal(days)
                    / Decimal(PRORATION_MONTH_DAYS)
                ).quantize(CENTS)
                rows.append(
                    FeedCostRow(
                        class_key=key,
                        source_id=source.id,
                        monthly_cost=source.monthly_cost,
                        billed_from=billed_from,
                        billable_days=days,
                        cost=cost,
                    )
                )
        return tuple(rows)

    def feed_cost_for_window(
        self, window_start: datetime, window_end: datetime
    ) -> dict[str, Decimal]:
        """What each class's feeds actually cost over the window, in dollars.

        Already prorated — the attribution report consumes this directly rather
        than re-deriving it from a monthly rate it cannot date.
        """
        totals = {key: ZERO for key in self.classes}
        for row in self.feed_cost_breakdown(window_start, window_end):
            totals[row.class_key] += row.cost
        return totals

    def source(self, class_key: str, source_id: str) -> SourceConfig:
        for source in self.klass(class_key).sources:
            if source.id == source_id:
                return source
        raise KeyError(f"{source_id} is not a configured source in {class_key}")

    @classmethod
    def load(cls, path: Optional[Path] = None) -> "SignalsConfig":
        path = path or default_signals_path()
        with open(path, "r", encoding="utf-8") as handle:
            return cls.model_validate(yaml.safe_load(handle))


def default_signals_path() -> Path:
    return Path(__file__).resolve().parents[2] / "config" / "signals.yaml"
