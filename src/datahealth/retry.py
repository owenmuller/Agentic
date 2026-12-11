"""T1-RETRY (self-healing Tier 1, human rulings 2026-12-10): a failed READ is
tried again with a backoff before it becomes a data-gap card or an error.

It lives in the ``datahealth`` leaf (stdlib only) because it runs just before
a gap is reported, and because every fetcher may import this leaf: the signal
scanners may import nothing else first-party (Constraint #5's topology). The
caller names the exceptions that mean a dropped connection or a timeout
(``transient``: ``httpx.TransportError`` for an httpx client), so this module
imports no network library.

Reads only. An order is never re-sent (the brokers' own rule: a failed place
call is looked up, never repeated); no order path uses this.

The bound, my reading of the design's "3 tries" and its test ("a fetch failing
twice then succeeding raises no card; failing 3 times raises one"): THREE
attempts in all, pausing 1 s and then 4 s between them. The design's third
pause (16 s) would make a fourth attempt, which its own test rules out, so it
is not used (the reading with fewer requests and less delay to the poll loop).

What is retried: a ``transient`` exception, and a throttle or server status
(429, 500, 502, 503, 504) on the answer's ``status_code``. Anything else is an
answer and is returned at once: a 404 is "no such document", never retried.

The outage rule: once a read has used every attempt, the same ``Retrier``
tries each later read ONCE until one succeeds. In an outage a poll fails as
fast as it did before this helper, instead of spending 5 s on every document
while the Class 1 sources wait behind it in the same loop.
"""
from __future__ import annotations

import logging
import time
from typing import Callable, Optional, TypeVar

logger = logging.getLogger("datahealth.retry")

T = TypeVar("T")

#: pauses between attempts: 3 attempts in all
PAUSES: tuple[float, ...] = (1.0, 4.0)
RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})


class Retrier:
    """Retries one source's reads. ``what`` names the source in the log."""

    def __init__(self, what: str, *, transient: tuple[type[BaseException], ...] = (),
                 pauses: tuple[float, ...] = PAUSES, statuses: frozenset[int] = RETRY_STATUSES,
                 sleep: Optional[Callable[[float], None]] = None) -> None:
        self.what = what
        self.transient = tuple(transient)
        self.pauses = tuple(pauses)
        self.statuses = statuses
        self._sleep = sleep or time.sleep
        self.degraded = False          # the outage rule: one attempt a read until a success
        self.recovered = 0             # reads that failed first and then succeeded

    def __call__(self, fetch: Callable[[], T], *, label: str = "") -> T:
        """``fetch()`` with retries. Returns its answer; a retryable status after
        the last attempt is returned as it is, for the caller's own handling
        (it raises or reports, as before). A transient exception after the
        last attempt is raised; any other exception is raised at once."""
        pauses = () if self.degraded else self.pauses
        name = f"{self.what} {label}".strip()
        for attempt in range(len(pauses) + 1):
            last = attempt == len(pauses)
            try:
                result = fetch()
            except self.transient as error:
                if last:
                    self.degraded = True
                    raise
                problem = type(error).__name__
            else:
                status = getattr(result, "status_code", None)
                if status not in self.statuses:
                    if attempt:
                        self.recovered += 1
                        logger.info("%s: read succeeded on attempt %d", name, attempt + 1)
                    self.degraded = False
                    return result
                if last:
                    self.degraded = True
                    return result
                problem = f"HTTP {status}"
            pause = pauses[attempt]
            logger.warning("%s: %s; retry %d of %d in %.0fs", name, problem, attempt + 1, len(pauses), pause)
            self._sleep(pause)
        raise AssertionError("unreachable")  # pragma: no cover
