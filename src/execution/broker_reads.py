"""Retries for a program's BROKER READS (human rulings 2026-12-29).

Origin: the leverage ladder's 10:00 ET runs of 2026-12-21 and 2026-12-28 each
died on ONE ``GET /v2/positions`` that Alpaca answered with HTTP 500. The run
made a single attempt, raised, and exited with no card. The same single
attempt sat under the AI trader's and the main book's start-up reads, and
under the AI trader's snapshot and end-of-day card reads (item 4 of the
second ruling that day).

``RetryingReads`` wraps an adapter. The READS named in ``READS`` go through
the T1 retrier (``datahealth.retry``): three attempts in all, 1 s and then 4 s
apart, on a dropped connection, a timeout, or HTTP 429/500/502/503/504. Any
other answer (a 404, a 422, a refusal) is returned or raised at once. After a
read has used every attempt, later reads get one attempt each until one
succeeds, so an outage fails as fast as it did before.

NEVER AN ORDER. ``submit_order`` and ``cancel_order`` are not in ``READS`` and
pass straight through to the adapter: a failed place call is looked up, never
re-sent (the brokers' own rule). A test holds ``READS`` to GET-only methods.

Who uses it, and how far:

  the ladder       its whole account (``open_account(retry_reads=True)``);
  the AI trader    its start-up reads, its 15-minute snapshot and its
                   end-of-day card ONLY; the engine's own tick keeps the plain
                   adapter, so the guarded tick behaves as it always has;
  the main book    the start-up reads in ``preflight`` ONLY; every engine
                   keeps the plain adapter.

It lives in ``execution`` so both the lab and the orchestrator can import it
(the orchestrator imports nothing from ``lab``).
"""
from __future__ import annotations

from typing import Any, Callable, Optional

import httpx

from datahealth.retry import RETRY_STATUSES, Retrier
from execution.base import BrokerRejected

#: The adapter methods that only read (each one GET at Alpaca).
READS = frozenset({"account_snapshot", "get_positions", "get_buying_power", "market_clock", "get_order",
                   "permissions"})

#: What a read that still fails after its retries raises.
READ_FAILURES = (BrokerRejected, httpx.TransportError)


class _RetryableStatus(Exception):
    """A read the broker answered with a throttle or server status."""

    def __init__(self, error: BrokerRejected) -> None:
        super().__init__(str(error))
        self.error = error


class RetryingReads:
    """An adapter whose reads are retried; everything else is the adapter's own."""

    def __init__(self, adapter: Any, *, what: str = "broker", sleep: Optional[Callable[[float], None]] = None) -> None:
        self._adapter = adapter
        self._retrier = Retrier(what, transient=(httpx.TransportError, _RetryableStatus), sleep=sleep)

    @property
    def recovered(self) -> int:
        """Reads that failed first and then succeeded."""
        return self._retrier.recovered

    def __getattr__(self, name: str) -> Any:
        if name.startswith("_"):
            raise AttributeError(name)
        target = getattr(self._adapter, name)
        if name not in READS:
            return target

        def read(*args: Any, **kwargs: Any) -> Any:
            def once() -> Any:
                try:
                    return target(*args, **kwargs)
                except BrokerRejected as error:
                    if error.status_code in RETRY_STATUSES:
                        raise _RetryableStatus(error) from error
                    raise

            try:
                return self._retrier(once, label=name)
            except _RetryableStatus as spent:
                raise spent.error from None

        return read
