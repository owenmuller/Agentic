"""The improvement plan's A/B arms (human rulings 2026-12-21; CLAUDE.md
§ AI Trader Improvement Plan). Pure: no clock, no ledger, no model.

Each arm draws its OWN coin per session day, seeded by the arm's name and the
session date, so the arms are independent of each other and of the past-cases
A/B, and every pass of a session (the evening draft that prepares it, the
morning update, the 09:21 plan and both re-plans) shares the draw.

A side is ``"on"`` (the arm's change applies) or ``"off"`` (the control: every
prompt and rule as before). ``None``: the arm is off in the config, or the day
is before its ``start``; nothing is recorded and nothing changes.

Recorded as ``arms: {name: side}`` on the plan pass, the evening draft and its
pass, each armed or refused trigger and the position a trigger opens; the
scoreboard, the decay alarm and the dashboard partition on it.
"""
from __future__ import annotations

import hashlib
from datetime import date
from typing import Any, Optional

#: every arm the config may carry, in build order
NAMES = ("single_stock_bar", "rules_first", "fast_market_call")
SIDES = ("on", "off")
#: plain names for the reports (the dashboard's plain-words check reads them). The single-stock
#: bar is labelled by what it does in practice (human ruling 2026-12-21, night, item 1): since
#: 2026-12-03 no single-company idea had reached 70, so its days are close to funds only
LABELS = {"single_stock_bar": "funds only (in practice)",
          "rules_first": "ideas come from fixed rules and the AI chooses among them",
          "fast_market_call": "a faster read of the market's direction"}
#: the prefix of a refusal the single-stock bar made (``planner.validate``)
BAR_REFUSAL = "single-stock bar: "
#: the prefix of a refusal each arm's own rule makes (equal to the rule modules', tested)
REFUSALS = {"single_stock_bar": BAR_REFUSAL, "rules_first": "rules-first: "}


def side(name: str, day: date, mode: str, share: float = 0.5, start: Optional[date] = None) -> Optional[str]:
    """The arm's side for ``day``."""
    if mode == "off" or (start is not None and day < start):
        return None
    if mode == "always":
        return "on"
    roll = int(hashlib.sha256(f"arm:{name}:{day.isoformat()}".encode()).hexdigest()[:8], 16) / 0xFFFFFFFF
    return "on" if roll < share else "off"


def drawn(config: Any, day: date) -> dict[str, str]:
    """``{name: side}`` for every arm that is running on ``day``. ``config``:
    the planner's ``arms`` block (an attribute per arm, each with ``mode``,
    ``share`` and ``start``); None reads as no arms."""
    out: dict[str, str] = {}
    for name in NAMES:
        arm = getattr(config, name, None)
        if arm is None:
            continue
        s = side(name, day, arm.mode, float(arm.share), arm.start)
        if s is not None:
            out[name] = s
    return out


def fields(sides: Optional[dict[str, str]]) -> dict:
    """The ``arms`` key for a ledger row: nothing while no arm runs, so the
    rows are as before."""
    return {"arms": dict(sides)} if sides else {}
