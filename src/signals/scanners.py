"""The three scanners, one per latency class.

What a scanner is allowed to do
-------------------------------
Fetch, classify, and enqueue. Nothing else. A scanner is constructed with a fetcher, a
``SignalQueue`` and a clock; it is never given a ``RiskGate``, a sizing table, or a
broker adapter, and this package imports none of them. A scanner that wanted to place
a trade would have to import something it cannot reach — which
``test_scanners.py::test_signals_package_cannot_reach_execution_or_risk`` asserts by
walking the imports.

That separation is what makes Constraint #5 structural rather than aspirational. Even
if a post successfully convinced something in here of something, the only expressible
consequence is "a Signal was queued".

Fetchers
--------
A ``Fetcher`` is any callable returning ``RawItem`` records. The concrete HTTP clients
(X, Truth Social, Quiver/Unusual Whales/Capitol Trades, EDGAR) are not built yet —
they need credentials that do not exist on this machine, and an untestable HTTP client
is worse than an explicit seam. Tests supply fixture fetchers through the same
interface the real ones will use.
"""

from __future__ import annotations

import logging
import math
import re
from abc import ABC, abstractmethod
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from typing import Callable, Iterable, Optional, Protocol, Sequence
from zoneinfo import ZoneInfo

from signals.classification import ClassificationResult, classify_post, extract_tickers
from signals.config import ClassConfig, SignalsConfig, SourceConfig
from signals.records import (
    Classification,
    mirror_external_id,
    CredibilityLog,
    CredibilityRecord,
    Priority,
    Signal,
    SignalClass,
    SignalQueue,
    signal_id_for,
)

logger = logging.getLogger("signals.scanners")

MARKET_TIMEZONE = ZoneInfo("America/New_York")

_AMOUNT_NUMBERS = re.compile(r"[\d,]+")
#: The prefilter's minimum-amount floor: what an unparseable amount scores as.
_WEIGHT_FLOOR_DOLLARS = 15_000


def dispatch_weight_for(amount_range: str, report_date_raw: str, now: datetime) -> float:
    """Cap-constrained dispatch weight (ruling 2026-08-26).

    ``log10(amount_range_max) - report_age_days / 7``: one order of magnitude
    of disclosed size is worth one week of report age, so a $1M-5M disclosure
    from five days ago outranks a $1-15K one from today, same-size signals
    dispatch fresher-first, and same-day signals dispatch larger-first.

    ORDERING ONLY — read exactly once, by the loop's dispatch sort. Computed
    from structured feed fields (amount range, report date), never content.
    Fail-safes err toward dispatch, matching the prefilters' fail-open
    convention: an unparseable amount scores at the $15K prefilter floor and
    a missing report date counts as age zero.
    """
    figures = [
        int(match.replace(",", ""))
        for match in _AMOUNT_NUMBERS.findall(str(amount_range or ""))
    ]
    amount_max = max(max(figures) if figures else _WEIGHT_FLOOR_DOLLARS, 1)
    try:
        report_date = date.fromisoformat(str(report_date_raw)[:10])
        age_days = max((now.date() - report_date).days, 0)
    except (TypeError, ValueError):
        age_days = 0
    return math.log10(amount_max) - age_days / 7
MARKET_OPEN = time(9, 30)
MARKET_CLOSE = time(16, 0)


@dataclass(frozen=True, slots=True)
class RawItem:
    """One item as a source returned it, before any interpretation.

    ``content`` is verbatim and untrusted. ``fields`` carries structured facts the
    source itself provides (a disclosure's trade date, a filing's period) — never
    anything parsed out of ``content``.
    """

    external_id: str
    content: str
    published_at: datetime
    fields: dict[str, str] = field(default_factory=dict)


class Fetcher(Protocol):
    """Returns raw items for one source. Implementations do I/O; scanners do not."""

    def __call__(self, source: SourceConfig) -> Sequence[RawItem]: ...


def is_market_hours(moment: datetime) -> bool:
    """Regular US equity session, weekdays only.

    No exchange holiday calendar — on a holiday this reports open and the scanner
    polls a quiet feed, which wastes a request and risks nothing. A real calendar is
    the proper fix and belongs with the market-data integration.
    """
    local = moment.astimezone(MARKET_TIMEZONE)
    if local.weekday() >= 5:
        return False
    return MARKET_OPEN <= local.time() <= MARKET_CLOSE


class Scanner(ABC):
    """Polls one signal class on its configured cadence."""

    signal_class: SignalClass

    def __init__(
        self,
        config: ClassConfig,
        fetcher: Fetcher,
        queue: SignalQueue,
        clock: Optional[Callable[[], datetime]] = None,
        credibility_log: Optional[CredibilityLog] = None,
        classify_sink: Optional[Callable[[str], None]] = None,
    ) -> None:
        self._config = config
        self._fetcher = fetcher
        self._queue = queue
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._last_poll: Optional[datetime] = None
        # `is None`, not `or`: an empty log must not be swapped for a fresh one.
        # On the base class since 2026-08-25: classification-flagged sources now
        # exist in class 2 as well (citrini), and the retrospective-discard path
        # writes here whichever scanner runs it.
        self.credibility_log = (
            CredibilityLog() if credibility_log is None else credibility_log
        )
        #: Classification visibility (ruling 2026-08-26): per-poll counts of
        #: classification verdicts, flushed to the sink (run.log CLASSIFY) so
        #: "12 fetched, 0 emitted" and organic quiet stop looking identical.
        self._classify_sink = classify_sink
        self._classify_tally: Counter = Counter()
        #: (source id, error) for each source whose fetch raised in the last poll:
        #: one failing source no longer blinds its class (rule 2026-10-15); the
        #: loop reports each to its error sink
        self.last_failures: list[tuple[str, Exception]] = []

    @property
    def interval(self) -> timedelta:
        return timedelta(seconds=self._config.interval_seconds)

    @property
    def last_poll(self) -> Optional[datetime]:
        return self._last_poll

    def is_due(self, now: Optional[datetime] = None) -> bool:
        """Cadence plus, for class 1, the market-hours gate."""
        moment = now or self._clock()
        if self._config.market_hours_only and not is_market_hours(moment):
            return False
        if self._last_poll is None:
            return True
        return moment - self._last_poll >= self.interval

    def poll(self, force: bool = False) -> list[Signal]:
        """Fetch, transform, enqueue. Returns what was newly enqueued.

        ``force`` bypasses the cadence check only; it does not bypass anything that
        protects the account, because a scanner has nothing like that to bypass.
        """
        now = self._clock()
        self.last_failures = []  # this poll's only: a skipped poll reports nothing again
        if not force and not self.is_due(now):
            return []
        self._last_poll = now

        emitted: list[Signal] = []
        for source in self._config.sources:
            try:
                items = list(self._fetcher(source))
            except Exception as error:  # noqa: BLE001 - reported by the loop, never swallowed
                logger.exception("source %s failed to fetch", getattr(source, "id", source))
                self.last_failures.append((str(getattr(source, "id", source)), error))
                continue
            for item in items:
                emitted.extend(self._handle(source, item, now))
        self._flush_classify_tally()
        return emitted

    def _flush_classify_tally(self) -> None:
        """One CLASSIFY line per source per poll: the funnel between fetched
        and emitted, persisted where a human reads it (ruling 2026-08-26)."""
        if self._classify_tally and self._classify_sink is not None:
            by_source: dict[str, Counter] = defaultdict(Counter)
            for (source_id, label), count in self._classify_tally.items():
                by_source[source_id][label] += count
            for source_id, labels in sorted(by_source.items()):
                rendered = " ".join(
                    f"{label}={count}" for label, count in sorted(labels.items())
                )
                self._classify_sink(f"{source_id} {rendered}")
        self._classify_tally.clear()

    def _enqueue(self, signal: Signal) -> Optional[Signal]:
        return signal if self._queue.put(signal) else None

    def _build(
        self,
        source: SourceConfig,
        item: RawItem,
        content: str,
        observed_at: datetime,
        classification: Optional[Classification] = None,
        metadata: Optional[dict[str, str]] = None,
        dispatch_weight: float = 0.0,
    ) -> Signal:
        meta = dict(item.fields) if metadata is None else dict(metadata)
        # The item's OWN timestamp (ruling 2026-09-16): the research prompt
        # renders when the thing was said and how old it is at observation,
        # and Class 1 signals past 30 minutes get the lagged-class framing.
        # Set for every source; a fetcher's own field (X created_at) wins.
        meta.setdefault("published_at", item.published_at.isoformat())
        attributed = source.id
        external = item.external_id

        if source.mirror_of:
            # A mirror source's signals belong to the principal: research context,
            # credibility, and attribution all key on the source whose words these
            # are. The audit record still knows who delivered them — and the
            # external id becomes a normalised content key, so the same original
            # post arriving through two mirrors dedups to one signal. A relay
            # with almost no text of its own (an image post, a re-post, a bare
            # link) is keyed by the delivering post too (ruling 2026-12-29).
            attributed = source.mirror_of
            external = mirror_external_id(item.content, item.external_id)
            meta.update(
                {
                    "delivered_by": source.id,
                    "delivered_handle": source.handle or "",
                    "delivered_post_id": item.external_id,
                    "provenance": "unofficial_mirror",
                }
            )

        return Signal(
            signal_id=signal_id_for(attributed, external, content),
            source_id=attributed,
            signal_class=self.signal_class,
            observed_at=observed_at,
            content=content,
            # Always the untouched original, even when `content` is a stripped subset.
            raw_content=item.content,
            # Priority comes from the class, never from the content.
            priority=Priority.for_class(self.signal_class),
            external_id=external,
            classification=classification,
            metadata=meta,
            dispatch_weight=dispatch_weight,
        )

    def _handle_trade_call(
        self, source: SourceConfig, item: RawItem, now: datetime
    ) -> list[Signal]:
        """Classify, split mixed posts, discard retrospectives."""
        default = Classification.RETROSPECTIVE
        if source.classification is not None:
            # AGGRESSION RULING 2026-09-18: the source's rule decides where an
            # ambiguous-tense segment lands; the P&L guard runs before it.
            default = Classification(source.classification.default_when_ambiguous)
        result = classify_post(item.content, default_when_ambiguous=default)
        self._classify_tally[(source.id, str(result.label))] += 1

        if result.label is Classification.OTHER:
            # Ruling 2026-08-26: "other" must leave a trace too. Before this,
            # a post classified other vanished with no persistent record — a
            # misclassifying rule and an organically quiet account looked
            # identical after the fact.
            self.credibility_log.record(
                CredibilityRecord(
                    source_id=source.id,
                    observed_at=now,
                    content=item.content,
                    external_id=item.external_id,
                    reason="classified other: "
                    + (
                        ", ".join(result.markers)
                        or "no actionable or historical segments"
                    ),
                )
            )

        if result.retrospective_text:
            # Logged for credibility scoring whether or not the post also called
            # something live — the brag is evidence about the source either way.
            self.credibility_log.record(
                CredibilityRecord(
                    source_id=source.id,
                    observed_at=now,
                    content=result.retrospective_text,
                    external_id=item.external_id,
                    reason=", ".join(result.markers) or "historical content",
                )
            )

        if not result.is_actionable:
            # Retrospective or other: never reaches the research layer as an idea.
            return []

        # Mixed post: only the forward component is emitted. The historical half has
        # already gone to the credibility log and goes no further.
        content = result.forward_text or item.content
        signal = self._build(
            source,
            item,
            content,
            now,
            classification=Classification.FORWARD_CALL,
            metadata={
                **item.fields,
                "tickers": ",".join(result.tickers),
                "markers": ", ".join(result.markers),
                "treatment": source.treatment or "thesis_input_only",
                "copy_trade": "false",
            },
        )
        enqueued = self._enqueue(signal)
        return [enqueued] if enqueued else []


    @abstractmethod
    def _handle(
        self, source: SourceConfig, item: RawItem, now: datetime
    ) -> Iterable[Signal]:
        """Turn one raw item into zero or more enqueued signals."""


class Class1RealtimeScanner(Scanner):
    """Trump posts and trade-call accounts. Polls every 60-120s during market hours.

    The only class where speed is genuine edge. Sources flagged with classification
    rules in ``signals.yaml`` go through the post classifier; sources without them
    (Trump posts) are emitted as-is for the research layer to score, because they are
    not trade calls and there is no forward/retrospective distinction to draw.
    """

    signal_class = SignalClass.CLASS_1_REALTIME

    def _handle(
        self, source: SourceConfig, item: RawItem, now: datetime
    ) -> Iterable[Signal]:
        if source.mirror_of and source.required_marker:
            # Mirror integrity (2026-08-20): a mirror account posts its own
            # commentary between relays, and commentary mislabeled as the
            # principal is a manipulation channel the research layer should
            # never have to catch at Opus prices. No marker, no principal
            # signal — classified "other", logged to the MIRROR's own
            # credibility record (the leaky channel accumulates the record,
            # not the principal), and dropped for free at ingest.
            if not re.search(source.required_marker, item.content, re.IGNORECASE):
                self.credibility_log.record(
                    CredibilityRecord(
                        source_id=source.id,
                        observed_at=now,
                        content=item.content,
                        external_id=item.external_id,
                        reason=(
                            "mirror commentary: required marker absent; "
                            "classified other, never a principal signal"
                        ),
                    )
                )
                return []

        if not source.classifies_posts:
            # A structured source (the 8-K fetcher, ruling 2026-09-15) names its
            # instrument in fields; prose sources get cashtag extraction.
            tickers = item.fields.get("ticker") or ",".join(extract_tickers(item.content))
            signal = self._build(
                source,
                item,
                item.content,
                now,
                metadata={**item.fields, "tickers": tickers},
            )
            enqueued = self._enqueue(signal)
            return [enqueued] if enqueued else []

        return self._handle_trade_call(source, item, now)


class Class2CongressionalScanner(Scanner):
    """Congressional disclosures, hourly.

    The STOCK Act allows up to 45 days between trade and disclosure, so the trade date
    is carried through as structured metadata. The research layer is required to reason
    about what has been priced in since that date, not since the disclosure.
    """

    signal_class = SignalClass.CLASS_2_MOMENTUM

    def _handle(
        self, source: SourceConfig, item: RawItem, now: datetime
    ) -> Iterable[Signal]:
        if source.classifies_posts:
            # citrini (human ruling 2026-08-25): a thesis-calling X account
            # wired at THIS class's cadence — medium latency, hourly, not 60s.
            # Same trade-call treatment as the Class 1 callers: classify,
            # discard retrospectives to the credibility log, emit only forward
            # calls. The class-2 signal class still demands priced_in_analysis
            # downstream — an hourly-polled call can be hours stale, and the
            # research layer must say what has already moved since the post.
            return self._handle_trade_call(source, item, now)
        if item.fields.get("form", "").startswith("SCHEDULE 13D"):
            # Activist 13Ds (human ruling 2026-09-02): Class 2 cadence on the
            # 13F fetcher's plumbing, but timelier than any 13F — an initial
            # 13D is due five business days after crossing 5%, an amendment
            # two business days after a material change.
            metadata = {
                **item.fields,
                "tickers": item.fields.get("ticker", ""),
                "priced_in_analysis_required": "true",
                "copy_trade": "false",
                "disclosure_lag_note": "13D files within 5 business days of "
                "crossing 5% (amendments within 2); the filing-day pop is "
                "public before we poll — measure what has moved since the "
                "filing itself",
            }
            signal = self._build(
                source,
                item,
                item.content,
                now,
                metadata=metadata,
                dispatch_weight=dispatch_weight_for(
                    "", item.fields.get("report_date", ""), now
                ),
            )
            enqueued = self._enqueue(signal)
            return [enqueued] if enqueued else []
        if source.id == "attention_momentum":
            # Attention momentum (risk-on redirect, human ruling 2026-10-08,
            # item 6): a market-data confirmation of an event this system
            # already recorded. The ruling turns the priced-in and staleness
            # checks OFF for this source - momentum buys what has already
            # moved - so the requirement flag is false and the research layer
            # judges room to run instead.
            metadata = {
                **item.fields,
                "tickers": item.fields.get("ticker", ""),
                "priced_in_analysis_required": "false",
                "copy_trade": "false",
                "momentum_note": "confirmed by price and volume after the "
                "event; the question is whether the story has room to run",
            }
            signal = self._build(source, item, item.content, now, metadata=metadata)
            enqueued = self._enqueue(signal)
            return [enqueued] if enqueued else []
        if item.fields.get("form") == "4":
            # Form 4 insider filings (human ruling 2026-09-02): Class 2 cadence,
            # but the lag is DAYS — the filing deadline is two business days
            # after the transaction — so the priced-in question anchors to the
            # transaction date the fetcher extracted, never to the 45-day
            # congressional framing.
            metadata = {
                **item.fields,
                "tickers": item.fields.get("ticker", ""),
                "priced_in_analysis_required": "true",
                "copy_trade": "false",
                "disclosure_lag_note": "Form 4 files within 2 business days of "
                "the transaction; evaluate from the transaction date",
            }
            signal = self._build(
                source,
                item,
                item.content,
                now,
                metadata=metadata,
                dispatch_weight=dispatch_weight_for(
                    item.fields.get("amount_range", ""),
                    item.fields.get("report_date", ""),
                    now,
                ),
            )
            enqueued = self._enqueue(signal)
            return [enqueued] if enqueued else []
        metadata = {
            **item.fields,
            # The uniform instrument key (defect fix 2026-08-27): Quiver's
            # structured field is "ticker", singular, but every consumer —
            # the market-context builder, the prompt's extracted-tickers
            # line — reads "tickers". The mismatch starved every
            # congressional research pass of market context; the BE verdicts
            # of 08-27 reasoned structurally because of it.
            "tickers": item.fields.get("ticker", ""),
            "priced_in_analysis_required": "true",
            "copy_trade": "false",
            "disclosure_lag_note": "STOCK Act permits up to 45 days; evaluate from the "
            "trade date, not the disclosure date",
        }
        signal = self._build(
            source,
            item,
            item.content,
            now,
            metadata=metadata,
            dispatch_weight=dispatch_weight_for(
                item.fields.get("amount_range", ""),
                item.fields.get("report_date", ""),
                now,
            ),
        )
        enqueued = self._enqueue(signal)
        return [enqueued] if enqueued else []


class Class3Form13FScanner(Scanner):
    """13F filings, daily.

    Quarterly data with a 45-day lag, longs only, no visibility into exits between
    quarters. Carried as metadata so the research layer uses these for directional
    conviction and sector weighting, never for timing.
    """

    signal_class = SignalClass.CLASS_3_THESIS

    def _handle(
        self, source: SourceConfig, item: RawItem, now: datetime
    ) -> Iterable[Signal]:
        metadata = {
            **item.fields,
            "priced_in_analysis_required": "true",
            "longs_only": "true",
            "use_for": "directional_conviction,sector_weighting",
            "never_use_for": "timing",
        }
        signal = self._build(source, item, item.content, now, metadata=metadata)
        enqueued = self._enqueue(signal)
        return [enqueued] if enqueued else []


def build_scanners(
    config: SignalsConfig,
    fetcher: Fetcher,
    queue: SignalQueue,
    clock: Optional[Callable[[], datetime]] = None,
    credibility_log: Optional[CredibilityLog] = None,
    classify_sink: Optional[Callable[[str], None]] = None,
) -> tuple[Class1RealtimeScanner, Class2CongressionalScanner, Class3Form13FScanner]:
    """All three scanners, wired from ``signals.yaml``."""
    return (
        Class1RealtimeScanner(
            config.klass("class_1"), fetcher, queue, clock, credibility_log,
            classify_sink,
        ),
        Class2CongressionalScanner(
            config.klass("class_2"), fetcher, queue, clock, credibility_log,
            classify_sink,
        ),
        Class3Form13FScanner(config.klass("class_3"), fetcher, queue, clock),
    )
