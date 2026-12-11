"""DATA HEALTH (global rule, human ruling 2026-10-15): any data fetch or report
that returns empty when data is expected - or fails - raises a YELLOW CARD.
It never passes silently.

Origin, a pattern rather than an accident: an alerter built before the keys
were loaded (silently disabled); SEC fetch failures cached as "no shares";
an Alpaca bar request the free feed refused (403) that came back as no data,
so the day's momentum card was never sent.

A fetcher that cannot get what it should calls ``report(source, message)``.
Raising is still right where the caller can carry on without the data only
by guessing; ``report`` is for the paths that degrade and keep going (a
missing quote, a failed page, a fallback taken), so the degradation is seen.

Each process installs ONE sink at its entry point (``set_sink``): the main
session writes a run-log ``DATA`` line, which its observer turns into a
yellow card; every other process sends the card directly
(``execution.alerts.data_sink``). Reports made before a sink exists are
held and delivered when one is installed, and always logged at WARNING.

Self-healing Tier 1 (human rulings 2026-12-10) adds two things here: a
read is retried before it is reported (``datahealth.retry``), and a gap
whose source then reads twice in a row is RESOLVED (``ok``): a ledger row,
no card, and the Digest shows it grey, "fixed itself", instead of red.

Stdlib only and imports nothing first-party: a leaf every package may
import, like ``datasafety`` (``tests/test_topology.py``).
"""
from __future__ import annotations

import logging
import threading
import time
from typing import Callable, Optional

logger = logging.getLogger("datahealth")

Sink = Callable[[str, str, bool], None]
Resolved = Callable[[str, str], None]

_lock = threading.Lock()
_sink: Optional[Sink] = None
_resolved_sink: Optional[Resolved] = None
_held: list[tuple[str, str, bool]] = []


def set_sink(sink: Optional[Sink], *, resolved: Optional[Resolved] = None) -> None:
    """Install this process's sink (replacing any earlier one) and deliver
    the reports held until now. ``resolved`` receives (source, key) when a
    reported gap has cleared (``ok``); by default the sink's own ``resolved``
    attribute, if it has one (``execution.alerts.data_sink`` does)."""
    global _sink, _resolved_sink
    with _lock:
        _sink = sink
        _resolved_sink = resolved if resolved is not None else getattr(sink, "resolved", None)
        held, _held[:] = list(_held), []
    for source, message, urgent in held:
        _deliver(sink, source, message, urgent)


#: T1-RESOLVE (ruling 2026-12-10): a gap clears after this many successful
#: reads in a row since its last report.
RECOVER_AFTER = 2
_open: dict[tuple[str, str], int] = {}     # (source, key) -> successes since its last report


def ok(source: str, *, key: str = "") -> bool:
    """A read of ``source`` (``key``: one symbol, one mirror) succeeded. After
    ``RECOVER_AFTER`` in a row since its last ``report``, the gap is resolved:
    the process's resolved sink gets (source, key) once, and the Digest shows
    the gap grey ("fixed itself") instead of red. A source never reported does
    nothing. A gap reported before this process started is unknown here and
    keeps its card until the Digest's 24-hour window passes, as before.

    Only gaps reported with the same ``key`` (or source-wide, key "") clear:
    a quote back for one symbol says nothing of another. Returns True on the
    read that resolves the gap.

    A gap that comes back after it was resolved is always carded, past the
    burst limit: a suppressed card must never leave a "fixed itself" line
    standing over a live gap."""
    with _lock:
        count = _open.get((source, key))
        if count is None:
            return False
        count += 1
        if count < RECOVER_AFTER:
            _open[(source, key)] = count
            return False
        del _open[(source, key)]
        _reopen.add(source)
        sink = _resolved_sink
    logger.info("DATA %s%s: back (%d good reads in a row)", source, f" ({key})" if key else "", RECOVER_AFTER)
    if sink is not None:
        try:
            sink(source, key)
        except Exception:  # noqa: BLE001 - a resolution must never break the read that found it
            logger.exception("data-health resolved sink failed for %s", source)
    return True


#: An outage fails many fetches at once (every held symbol's quote, a batch
#: of bars): at most this many cards per source per window reach the sink;
#: the rest are counted, and the next delivered card says how many.
BURST, WINDOW_SECONDS = 3, 1800
_recent: dict[str, list[float]] = {}
_suppressed: dict[str, int] = {}
_reopen: set[str] = set()                  # sources resolved since their last delivered card


def report(source: str, message: str, *, urgent: bool = False, key: str = "") -> None:
    """An expected fetch came back empty or failed. Logged, and a yellow card
    through the process's sink (``urgent`` sends it to #urgent rather than
    #reports: a gap that blinds a live safeguard). Every report is logged; at
    most ``BURST`` per source per ``WINDOW_SECONDS`` become cards. The gap
    stays open until ``ok(source, key=key)`` clears it."""
    logger.warning("DATA %s: %s", source, message)
    now = time.monotonic()
    with _lock:
        _open[(source, key)] = 0
        stamps = [t for t in _recent.get(source, []) if now - t < WINDOW_SECONDS]
        if len(stamps) >= BURST and source not in _reopen:
            _recent[source] = stamps
            _suppressed[source] = _suppressed.get(source, 0) + 1
            return
        _reopen.discard(source)
        stamps.append(now)
        _recent[source] = stamps
        extra = _suppressed.pop(source, 0)
        if extra:
            message = f"{message} (+{extra} more from {source} not carded in the last 30 minutes; see the log)"
        sink = _sink
        if sink is None:
            _held.append((source, message, urgent))
            return
    _deliver(sink, source, message, urgent)


def reset() -> None:
    """Forget the burst windows and held reports (tests)."""
    with _lock:
        _recent.clear()
        _suppressed.clear()
        _held.clear()
        _open.clear()
        _reopen.clear()


def held() -> list[tuple[str, str, bool]]:
    """Reports waiting for a sink (a test, or a process that never set one)."""
    with _lock:
        return list(_held)


def _deliver(sink: Optional[Sink], source: str, message: str, urgent: bool) -> None:
    if sink is None:
        return
    try:
        sink(source, message, urgent)
    except Exception:  # noqa: BLE001 - reporting a data gap must never break the fetch that found it
        logger.exception("data-health sink failed for %s", source)
