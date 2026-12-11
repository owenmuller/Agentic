"""The thesis check's golden replay and dry run (human rulings 2026-12-10,
items 3-4): ``python -m lab thesis-golden [--runs N]`` and
``python -m lab thesis-dryrun --at "YYYY-MM-DD HH:MM" [--call] [--golden-out FILE]``.

A golden case is a REAL AI-trader position at a real check time, frozen as
the check saw it (``lab.thesis_check.assemble`` on the production ledger as of
that time and the day's own bars and headlines: the dry run writes it). Its
expected verdicts are set by hand after the facts are checked against the
data, and a case whose answer is honestly open lists every verdict it allows.

Graded HARD: the tool is called and its answer parses; the reason is one
sentence of at most 30 words, as the prompt asks (40 allowed for drift); the
prompt carries none of the case's NEVER-SHOWN figures (its entry fill, stop,
target and reference price, written by the dry run from the ledger). Graded
on the answer: the verdict is one the case allows. Read-only: nothing here
writes a ledger or places an order.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Optional, Sequence

from lab import thesis_check as tc

#: the price fields of a position's rows the model must never see: the plan's
#: levels and reference price, the orders' limits and the fills
NEVER_SHOWN_FIELDS = ("stop", "target", "anchor_mid", "limit", "modelled", "avg_price", "price_seen")


def never_shown(events: Sequence[dict], pid: str) -> list[str]:
    """The figures of one position the prompt must not carry: its plan's price
    levels, its orders and fills, its trigger's fire, each as the ledger wrote
    it (and to the cent)."""
    out: list[str] = []
    for event in events:
        if event.get("pid") != pid or event.get("event") not in ("position_opened", "order", "settled",
                                                                   "trigger_done"):
            continue
        if event.get("event") in ("order", "settled") and event.get("side") != "buy":
            continue
        values = [event.get(k) for k in NEVER_SHOWN_FIELDS]
        fire = event.get("fire") if isinstance(event.get("fire"), dict) else {}
        values += [fire.get("price"), fire.get("level")]
        for value in values:
            if value in (None, ""):
                continue
            try:
                number = Decimal(str(value))
            except (ArithmeticError, ValueError):
                continue
            if number >= 1:
                for text in (str(value), f"{number:.2f}"):
                    if text not in out:
                        out.append(text)
    return out


def snapshot(case: tc.Case) -> dict:
    raw = asdict(case)
    raw["opened"] = case.opened.isoformat()
    raw["catalyst_date"] = case.catalyst_date.isoformat() if case.catalyst_date else None
    raw["at"] = case.at.isoformat() if case.at else None
    raw["headlines"] = [list(h) for h in case.headlines]
    return raw


def from_snapshot(raw: dict) -> tc.Case:
    data = dict(raw)
    data["opened"] = date.fromisoformat(str(data["opened"]))
    data["catalyst_date"] = date.fromisoformat(str(data["catalyst_date"])) if data.get("catalyst_date") else None
    data["at"] = datetime.fromisoformat(str(data["at"])) if data.get("at") else None
    data["headlines"] = [tuple(h) for h in data.get("headlines") or []]
    return tc.Case(**data)


@dataclass
class Run:
    verdict: Optional[str]
    action: Optional[str]
    met: Optional[str]
    reason: str
    cost_usd: Decimal
    failures: list[str] = field(default_factory=list)


@dataclass
class CaseResult:
    name: str
    expect: list[str]
    runs: list[Run]

    @property
    def hard_ok(self) -> bool:
        return all(not r.failures for r in self.runs)

    @property
    def graded_ok(self) -> bool:
        return all(r.verdict in self.expect for r in self.runs)

    @property
    def passed(self) -> bool:
        return self.hard_ok and self.graded_ok


def grade(case: dict, structured: Any, user: str) -> Run:
    failures = []
    leaked = [x for x in case.get("never_shown") or [] if x in user]
    if leaked:
        failures.append(f"the prompt carries never-shown figures {leaked}")
    verdict = tc.parse(structured)
    if verdict is None:
        failures.append(f"no usable answer: {str(structured)[:160]}")
        return Run(None, None, None, "", Decimal("0"), failures)
    raw_reason = " ".join(str((structured or {}).get("reason") or "").split())
    if len(raw_reason.split()) > 40:
        failures.append(f"reason of {len(raw_reason.split())} words")
    return Run(verdict["verdict"], verdict["action"], verdict["invalidation_met"], verdict["reason"], Decimal("0"),
               failures)


def run(cases: Sequence[dict], llm: Any, *, model: str, max_tokens: int, runs: int = 1) -> list[CaseResult]:
    out = []
    for case in cases:
        user = tc.user_prompt(from_snapshot(case["case"]))
        results = []
        for _ in range(runs):
            try:
                result = llm.confirm(system=tc.SYSTEM, user=user, tool=tc.tool(), max_tokens=max_tokens, model=model)
            except Exception as error:  # noqa: BLE001 - a failed call is a failed run, reported
                results.append(Run(None, None, None, "", Decimal("0"), [f"call failed: {type(error).__name__}: "
                                                                        f"{str(error)[:160]}"]))
                continue
            graded = grade(case, result.structured, user)
            graded.cost_usd = Decimal(str(result.cost_usd or 0))
            results.append(graded)
        out.append(CaseResult(case["name"], list(case.get("expect") or []), results))
    return out


def render(results: Sequence[CaseResult]) -> str:
    lines = ["THESIS CHECK GOLDEN (haiku, one forced-tool call, no search)", ""]
    cost = Decimal("0")
    for r in results:
        verdicts = ", ".join(run.verdict or "-" for run in r.runs)
        mark = "PASS" if r.passed else "FAIL"
        lines.append(f"{mark}  {r.name}: {verdicts}  (allowed: {', '.join(r.expect)})")
        for run in r.runs:
            cost += run.cost_usd
            for failure in run.failures:
                lines.append(f"      HARD: {failure}")
        if r.runs and r.runs[0].reason:
            lines.append(f"      {r.runs[0].action} / invalidation {r.runs[0].met}: {r.runs[0].reason}")
    passed = sum(1 for r in results if r.passed)
    total_runs = sum(len(r.runs) for r in results)
    agree = sum(1 for r in results for run in r.runs if run.verdict in r.expect)
    lines += ["", f"{passed}/{len(results)} cases passed; {agree}/{total_runs} runs gave an allowed verdict; "
                  f"cost ${cost:.4f}"]
    return "\n".join(lines)
