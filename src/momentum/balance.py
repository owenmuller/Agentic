"""Balance-sheet stress flag (human ruling 2026-12-21, improvement plan item 6).

LOG ONLY. Nothing here trades, sizes, ranks or vetoes, and no prompt, brief or
veto reads it: the flag is written beside the momentum files and measured
against forward returns before it is ever shown to a model (fenced by
``tests/test_balance_flags.py``).

The question: do companies whose balance sheet grew much faster than their
sales go on to lag? Three tests, on SEC company facts read POINT IN TIME (a
fact counts only once the filing that carries it is public, by its ``filed``
date; a later restatement replaces the figure from its own filing date):

* ``assets_outran_revenue``: total assets grew much faster than revenue over
  the last four quarters;
* ``debt_outran_revenue``: debt did;
* ``capex_surge_no_growth``: capital spending surged while revenue did not
  grow.

The thresholds below are written down BEFORE any measurement and frozen
(``VERSION``): a changed threshold is a new version, measured from its own
start. Every raw figure is logged with the flags, so another threshold can be
measured later from the same log.

Pure: plain data in, plain data out. ``facts`` is the slim extract the SEC
feed keeps: ``{tag: [[start or None, end, filed, value], ...]}`` in USD.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import date
from typing import Optional

VERSION = "v1"

ASSET_TAGS = ("Assets",)
#: one definition of debt, the first with a figure at BOTH dates, so a growth
#: figure never mixes two definitions. The tag used is logged.
DEBT_TAGS = (
    "DebtLongtermAndShorttermCombinedAmount",
    "LongTermDebt",
    "LongTermDebtAndCapitalLeaseObligationsIncludingCurrentMaturities",
    "LongTermDebtAndCapitalLeaseObligations",
    "LongTermDebtNoncurrent",
)
#: total revenue is the largest of these that carries every piece on its own (see ``flow``; the tag
#: used is logged)
REVENUE_TAGS = (
    "RevenueFromContractWithCustomerExcludingAssessedTax",
    "Revenues",
    "SalesRevenueNet",
    "RevenueFromContractWithCustomerIncludingAssessedTax",
    "RevenuesNetOfInterestExpense",
)
CAPEX_TAGS = (
    "PaymentsToAcquirePropertyPlantAndEquipment",
    "PaymentsToAcquireProductiveAssets",
)
TAGS = ASSET_TAGS + DEBT_TAGS + REVENUE_TAGS + CAPEX_TAGS

# -- the pre-registered thresholds (v1; my readings of "much faster" and "surged") --
#: "grew much faster than revenue": the balance-sheet item grew at least this much ...
GROWTH_MIN = 0.20
#: ... and at least this many points faster than revenue
GAP_MIN = 0.20
#: debt counts only when it is at least this share of total assets
DEBT_SHARE_MIN = 0.10
#: "capex surged": trailing-year capital spending up at least this much ...
CAPEX_SURGE = 0.50
#: ... "without revenue growth": revenue up less than this ...
REVENUE_FLAT = 0.05
#: ... and capital spending at least this share of revenue
CAPEX_SHARE_MIN = 0.05
#: a balance sheet older than this (days before the reading) is no reading
STALE_DAYS = 200
#: how far the year-ago period end may sit from exactly one year before (52/53-week years)
YEAR_SLACK = 14

FLAGS = ("assets_outran_revenue", "debt_outran_revenue", "capex_surge_no_growth")
THRESHOLDS = dict(
    growth_min=GROWTH_MIN, gap_min=GAP_MIN, debt_share_min=DEBT_SHARE_MIN, capex_surge=CAPEX_SURGE,
    revenue_flat=REVENUE_FLAT, capex_share_min=CAPEX_SHARE_MIN, stale_days=STALE_DAYS,
)


def _d(text: str) -> date:
    return date.fromisoformat(text)


def _days(start: str, end: str) -> int:
    return (_d(end) - _d(start)).days


def known(rows: list, day: str) -> dict[tuple[Optional[str], str], float]:
    """``{(start, end): value}`` as the public record stood on ``day``: only
    facts filed on or before it; where a period was filed more than once, the
    latest of those filings (a restatement known by then)."""
    best: dict[tuple, tuple[str, float]] = {}
    for start, end, filed, value in rows or []:
        if not end or not filed or filed > day or value is None:
            continue
        key = (start or None, end)
        if key not in best or filed >= best[key][0]:
            best[key] = (filed, float(value))
    return {key: value for key, (_, value) in best.items()}


def year_before(ends: list[str], end: str) -> Optional[str]:
    """The period end among ``ends`` nearest one year before ``end``, within
    ``YEAR_SLACK`` days; None when there is none (never the nearest at any
    distance)."""
    target = _d(end).toordinal() - 365
    near = [(abs(_d(e).toordinal() - target), e) for e in ends if abs(_d(e).toordinal() - target) <= YEAR_SLACK]
    return min(near)[1] if near else None


def instant_pair(points: dict, end: str) -> Optional[tuple[float, float, str]]:
    """(value at ``end``, value a year before, that earlier date) for a
    balance-sheet item, or None."""
    values = {e: v for (s, e), v in points.items() if s is None}
    if end not in values:
        return None
    prior = year_before([e for e in values if e < end], end)
    if prior is None:
        return None
    return values[end], values[prior], prior


def trailing_year(periods: dict, end: str) -> Optional[float]:
    """The twelve months ending ``end`` for a flow (revenue, capital
    spending): the full-year figure when ``end`` closes a fiscal year; else
    the last fiscal year + this year to date - the same stretch a year
    before. None when a piece is missing: never a partial sum."""
    ending = [(s, v) for (s, e), v in periods.items() if s is not None and e == end and _days(s, e) <= 380]
    if not ending:
        return None
    for start, value in ending:
        if _days(start, end) >= 350:
            return value
    start, to_date = min(ending)  # the earliest start: the year to date, not the quarter alone
    span = _days(start, end)
    year_end = _d(start).toordinal() - 1
    years = [(abs(_d(e).toordinal() - year_end), s, v) for (s, e), v in periods.items()
             if s is not None and 350 <= _days(s, e) <= 380 and abs(_d(e).toordinal() - year_end) <= 3]
    if not years:
        return None
    _, year_start, full_year = min(years)
    same = [(abs(_days(s, e) - span), v) for (s, e), v in periods.items()
            if s is not None and abs((_d(s) - _d(year_start)).days) <= 3 and abs(_days(s, e) - span) <= 8]
    if not same:
        return None
    return full_year + to_date - min(same)[1]


def flow_pair(periods: dict, end: str) -> Optional[tuple[float, float]]:
    """(trailing year to ``end``, trailing year to a year before), or None.
    The year-before end is the nearest within ``YEAR_SLACK`` days that HAS a
    trailing year: a filer on a 52/53-week year reports the same quarter
    under two end dates (WAT: 2025-09-27 and 2025-09-30), and only one of
    them carries the year to date."""
    now = trailing_year(periods, end)
    if now is None:
        return None
    target = _d(end).toordinal() - 365
    near = sorted({e for (s, e) in periods if s is not None and e < end
                   and abs(_d(e).toordinal() - target) <= YEAR_SLACK},
                  key=lambda e: (abs(_d(e).toordinal() - target), e))
    for prior_end in near:
        before = trailing_year(periods, prior_end)
        if before is not None:
            return now, before
    return None


#: the tag logged when no single tag carried every piece and the tags were read together
MERGED = "merged"


def flow(facts: dict, tags: tuple, day: str, end: str, *, positive: bool = False) -> Optional[tuple[float, float, str]]:
    """(trailing year now, a year before, the tag used) for a flow reported
    under any of ``tags``.

    Each tag is tried ON ITS OWN first, and the largest wins: the total is
    the largest of a family (a company with lease or interest income reports
    its contract revenue as a part; URI's is a quarter of its total). Only
    when no single tag carries every piece are the tags read together, each
    period at its largest value, and the result logged as ``merged``:
    companies switch tags between the annual and the quarterly report (CMI
    and FISV file the year under ``Revenues`` and the quarters under the
    contract-revenue tag, with the same figures where both exist)."""
    maps = {tag: known(facts.get(tag) or [], day) for tag in tags}

    def usable(pair) -> bool:
        return (pair is not None and _growth(pair[0], pair[1]) is not None
                and (not positive or (pair[0] > 0 and pair[1] > 0)))

    alone = [(pair[0], pair[1], tag) for tag in tags for pair in [flow_pair(maps[tag], end)] if usable(pair)]
    if alone:
        return max(alone, key=lambda item: item[0])
    together: dict = {}
    for tag in tags:
        for key, value in maps[tag].items():
            if key not in together or value > together[key]:
                together[key] = value
    pair = flow_pair(together, end)
    return (pair[0], pair[1], MERGED) if usable(pair) else None


def _growth(now: float, before: float) -> Optional[float]:
    return None if before <= 0 or now < 0 else now / before - 1.0


@dataclass(frozen=True)
class Reading:
    """One company's reading on one day. A figure that cannot be measured is
    None and its leg is named in ``unmeasured``; a flag is raised only on
    measured figures, never on a guess."""
    period_end: Optional[str] = None
    prior_end: Optional[str] = None
    assets: Optional[float] = None
    assets_prior: Optional[float] = None
    debt: Optional[float] = None
    debt_prior: Optional[float] = None
    debt_tag: Optional[str] = None
    revenue: Optional[float] = None
    revenue_prior: Optional[float] = None
    revenue_tag: Optional[str] = None
    capex: Optional[float] = None
    capex_prior: Optional[float] = None
    capex_tag: Optional[str] = None
    asset_growth: Optional[float] = None
    debt_growth: Optional[float] = None
    revenue_growth: Optional[float] = None
    capex_growth: Optional[float] = None
    flags: tuple = ()
    unmeasured: tuple = ()
    #: "flagged" (a test raised), "clear" (all three tests measured, none
    #: raised), "partial" (none raised, a test unmeasured), "unmeasured" (no
    #: test could be run)
    status: str = "unmeasured"
    reason: str = ""

    def row(self) -> dict:
        out = asdict(self)
        out["flags"], out["unmeasured"] = list(self.flags), list(self.unmeasured)
        for key in ("asset_growth", "debt_growth", "revenue_growth", "capex_growth"):
            if out[key] is not None:
                out[key] = round(out[key], 4)
        return out


def read(facts: Optional[dict], day: str) -> Reading:
    """The reading for one company as the public record stood on ``day``."""
    if not facts:
        return Reading(unmeasured=("assets", "debt", "revenue", "capex"), reason="no company facts")
    assets = known(facts.get("Assets") or [], day)
    ends = sorted(e for (s, e) in assets if s is None)
    if not ends:
        return Reading(unmeasured=("assets", "debt", "revenue", "capex"), reason="no total assets on record")
    end = ends[-1]
    if (_d(day) - _d(end)).days > STALE_DAYS:
        return Reading(period_end=end, unmeasured=("assets", "debt", "revenue", "capex"),
                       reason=f"latest balance sheet {end} is over {STALE_DAYS} days old")
    fields: dict = dict(period_end=end)
    missing: list[str] = []

    pair = instant_pair(assets, end)
    if pair is None:
        missing.append("assets")
    else:
        fields.update(assets=pair[0], assets_prior=pair[1], prior_end=pair[2], asset_growth=_growth(pair[0], pair[1]))
        if fields["asset_growth"] is None:
            missing.append("assets")

    for tag in DEBT_TAGS:
        pair = instant_pair(known(facts.get(tag) or [], day), end)
        if pair is not None and _growth(pair[0], pair[1]) is not None:
            fields.update(debt=pair[0], debt_prior=pair[1], debt_tag=tag, debt_growth=_growth(pair[0], pair[1]))
            break
    else:
        missing.append("debt")

    revenue = flow(facts, REVENUE_TAGS, day, end, positive=True)
    if revenue is None:
        missing.append("revenue")
    else:
        fields.update(revenue=revenue[0], revenue_prior=revenue[1], revenue_tag=revenue[2],
                      revenue_growth=_growth(revenue[0], revenue[1]))

    capex = flow(facts, CAPEX_TAGS, day, end)
    if capex is None:
        missing.append("capex")
    else:
        fields.update(capex=capex[0], capex_prior=capex[1], capex_tag=capex[2],
                      capex_growth=_growth(capex[0], capex[1]))

    raised, untested = judge(fields)
    if raised:
        status = "flagged"
    elif len(untested) == len(FLAGS):
        status = "unmeasured"
    else:
        status = "partial" if untested else "clear"
    return Reading(**fields, flags=tuple(raised), unmeasured=tuple(missing), status=status,
                   reason="" if not untested else "not tested: " + ", ".join(untested))


def judge(f: dict) -> tuple[list[str], list[str]]:
    """(the flags raised, the tests that could not be run) from measured
    figures. ``f``: the reading's fields. A test with a missing input is not
    run; it is never passed or failed by default."""
    raised: list[str] = []
    untested: list[str] = []
    revenue_growth = f.get("revenue_growth")

    asset_growth = f.get("asset_growth")
    if asset_growth is None or revenue_growth is None:
        untested.append("assets_outran_revenue")
    elif asset_growth >= GROWTH_MIN and asset_growth - revenue_growth >= GAP_MIN:
        raised.append("assets_outran_revenue")

    debt_growth = f.get("debt_growth")
    if debt_growth is None or revenue_growth is None or not f.get("assets"):
        untested.append("debt_outran_revenue")
    elif (debt_growth >= GROWTH_MIN and debt_growth - revenue_growth >= GAP_MIN
          and f["debt"] >= DEBT_SHARE_MIN * f["assets"]):
        raised.append("debt_outran_revenue")

    capex_growth = f.get("capex_growth")
    if capex_growth is None or revenue_growth is None:
        untested.append("capex_surge_no_growth")
    elif (capex_growth >= CAPEX_SURGE and revenue_growth < REVENUE_FLAT
          and f["capex"] >= CAPEX_SHARE_MIN * f["revenue"]):
        raised.append("capex_surge_no_growth")
    return raised, untested
