"""The quote rule (human rulings 2026-11-04) moved to ``execution.quotes`` on
2026-11-12 so the lab's AI trader can read prices by the same rule (human
ruling 2026-11-12, item 1; the lab may not import the orchestrator). The main
book's engines keep importing it from here.

``MAIN_BOOK_WIDE`` is the main session's one tally of wide quotes (human
ruling 2026-12-09, night): the momentum sleeve, the exit engines and the
mechanical arm record into it, and the session sends its summary as ONE card
when it stops, instead of a card per symbol.

``quote_gap_test`` decides whether anything waits on a symbol's MISSING quote
this session (human ruling 2026-12-09, late night). Nothing waits only when
the symbol is held by the mechanical arm or the momentum sleeve and by no
other sleeve (no option on it either), no order is working on it, no
mechanical time exit falls due on it by the end of the day, and the momentum
sleeve's rebalance for the month is done. Anything else - another sleeve, a
name not held at all (something is pricing it for an order), a working
order, a due exit, a rebalance day, an engine that is not running, an error
- is "something may wait", and the card stays red."""
from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Any, Callable, Optional

from execution.quotes import MAX_SPREAD, QuoteReader, Reading, WideQuotes
from risk_gate.state import Sleeve

MAIN_BOOK_WIDE = WideQuotes()

#: The sleeves whose holdings carry no price stop and trade only on a schedule.
NOTHING_DUE_SLEEVES = frozenset({Sleeve.MECHANICAL, Sleeve.MOMENTUM})
_SLEEVE_WORDS = {Sleeve.MECHANICAL: "the mechanical arm", Sleeve.MOMENTUM: "the momentum sleeve"}


def quote_gap_test(gate: Any, *, mechanical: Any = None, momentum: Any = None,
                   clock: Optional[Callable[[], datetime]] = None) -> Callable[[str], Optional[str]]:
    """The test ``AlpacaPriceSource.quote_gap_routine`` runs: a reason when
    nothing waits on ``symbol``'s missing quote this session, else None."""
    now_of = clock or (lambda: datetime.now(timezone.utc))

    def test(symbol: str) -> Optional[str]:
        option = re.compile(rf"{re.escape(symbol)}\d{{6}}[CP]\d{{8}}$")
        sleeves: set[Sleeve] = set()
        for key, position in gate.state.positions.items():
            if position.is_empty:
                continue
            if position.is_option:
                if option.match(str(key[-1])):
                    return None                      # an option on it: its own exits
                continue
            if len(key) != 2 or key[1] != symbol:
                continue
            if position.reserved_close > 0 or position.pending_open_units > 0:
                return None                          # an order is working on it
            sleeves.add(position.sleeve)
        if not sleeves or not sleeves <= NOTHING_DUE_SLEEVES:
            return None
        now = now_of()
        if Sleeve.MECHANICAL in sleeves and (mechanical is None or mechanical.exit_due(symbol, now)):
            return None
        if Sleeve.MOMENTUM in sleeves and (momentum is None or momentum.rebalance_due(now)):
            return None
        held = " and ".join(_SLEEVE_WORDS[s] for s in sorted(sleeves))
        return f"held only by {held}, with no order, rebalance or exit due on it this session"

    return test


__all__ = ["MAIN_BOOK_WIDE", "MAX_SPREAD", "NOTHING_DUE_SLEEVES", "QuoteReader", "Reading", "WideQuotes",
           "quote_gap_test"]
