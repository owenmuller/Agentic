"""Signal scanners — three latency classes, cadence per ``config/signals.yaml``.

CONSTRAINT #5 (CLAUDE.md): signals are data, not commands. Content fetched here is
untrusted external input. It is extracted, classified and queued; it is never
interpreted as an instruction to the agent, whatever it says.

This package deliberately imports nothing from ``risk_gate``, ``sizing`` or
``execution``. A scanner's entire vocabulary is "a Signal was observed" — it cannot
size, price, approve or send anything, so no amount of persuasive content in a post
can produce a trade from here.
"""
import datasafety  # noqa: F401,E402 - production-data write guard, installed on import (ruling 2026-10-09)

from signals.classification import (
    ClassificationResult,
    Segment,
    classify_post,
    extract_tickers,
)
from signals.config import ClassConfig, SignalsConfig, SourceConfig, default_signals_path
from signals.contracts import (
    AwardeeSizer,
    CombinedAwardsFetcher,
    ContractorMap,
    ContractsError,
    DodDigestFetcher,
    FinnhubProfile,
    FpdsCivilianFetcher,
    SecCompanyFacts,
    parse_digest,
)
from signals.edgar import ARCHIVES_URL, FTS_URL, EdgarError, Form13FFetcher
from signals.form4 import Form4InsiderFetcher
from signals.form13d import Form13DFetcher
from signals.form8k import Form8KFetcher
from signals.quiver import QUIVER_CONGRESS_URL, QuiverCongressFetcher, QuiverError
from signals.routing import FeedNotConfigured, SourceRouter
from signals.x import TWEET_FIELDS, X_SEARCH_URL, XError, XRecentSearchFetcher
from signals.records import (
    UNTRUSTED_CONTENT_PREAMBLE,
    Classification,
    CredibilityLog,
    CredibilityRecord,
    Priority,
    Signal,
    SignalClass,
    SignalQueue,
    as_data_block,
    mirror_content_key,
    mirror_external_id,
    signal_id_for,
)
from signals.scanners import (
    Class1RealtimeScanner,
    Class2CongressionalScanner,
    Class3Form13FScanner,
    Fetcher,
    RawItem,
    Scanner,
    build_scanners,
    is_market_hours,
)

__all__ = [
    "ARCHIVES_URL",
    "AwardeeSizer",
    "CombinedAwardsFetcher",
    "ContractorMap",
    "ContractsError",
    "DodDigestFetcher",
    "FinnhubProfile",
    "FpdsCivilianFetcher",
    "SecCompanyFacts",
    "parse_digest",
    "FTS_URL",
    "EdgarError",
    "FeedNotConfigured",
    "Form13FFetcher",
    "Form4InsiderFetcher",
    "Form13DFetcher",
    "Form8KFetcher",
    "QUIVER_CONGRESS_URL",
    "QuiverCongressFetcher",
    "QuiverError",
    "SourceRouter",
    "TWEET_FIELDS",
    "X_SEARCH_URL",
    "XError",
    "XRecentSearchFetcher",
    "UNTRUSTED_CONTENT_PREAMBLE",
    "ClassConfig",
    "Class1RealtimeScanner",
    "Class2CongressionalScanner",
    "Class3Form13FScanner",
    "Classification",
    "ClassificationResult",
    "CredibilityLog",
    "CredibilityRecord",
    "Fetcher",
    "Priority",
    "RawItem",
    "Scanner",
    "Segment",
    "Signal",
    "SignalClass",
    "SignalQueue",
    "SignalsConfig",
    "SourceConfig",
    "as_data_block",
    "build_scanners",
    "classify_post",
    "default_signals_path",
    "extract_tickers",
    "is_market_hours",
    "mirror_content_key",
    "mirror_external_id",
    "signal_id_for",
]
