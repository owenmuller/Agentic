"""The balance-sheet stress flag's files, weekly step and grading (human
ruling 2026-12-21, improvement plan item 6). The rules are
``momentum.balance`` (pre-registered, frozen as v1).

LOG ONLY, outside the AI trader's brief and the momentum veto until measured:
no order, no gate, no prompt, no ranking reads these files (fenced by
``tests/test_balance_flags.py``). Run by the momentum prep unit's Saturday
run, on the universe the weekly shortlist was ranked on.

``data/balance/``:
  snapshots/<day>.json  one reading per universe company as the public record
                        stood on ``day`` (the week's last session): every raw
                        figure, the flags, what could not be measured.
  report.json           the latest snapshot's counts, and the grading: what
                        each newly flagged company did over the next 20 and
                        60 sessions against the companies not flagged in the
                        same snapshot, and against SPY.

Grading, fixed before any result:
* a flagged company counts ONCE per unbroken run of flagged snapshots, at the
  first (weekly snapshots of one company are not independent);
* it is entered at the close of the first session AFTER its snapshot (the
  flag is computed on a Saturday) and held 20 and 60 sessions;
* its return is compared with the equal-weighted mean of the companies not
  flagged in that snapshot over the same sessions, and with SPY;
* a company that stopped trading inside the window keeps its last close;
* no comparison is stated before 20 flagged companies have reached a horizon.
"""
from __future__ import annotations

import json
import os
import random
from pathlib import Path
from typing import Callable, Optional

from momentum import balance

SNAPSHOTS = "snapshots"
REPORT = "report.json"
HORIZONS = (20, 60)
#: flagged companies at a horizon before any comparison is stated (the n >= 20 rule)
MIN_N = 20
DRAWS = 4000
SOURCE = "Balance-sheet flag"
#: a snapshot with more than this share of companies unread is carded as a gap
FAILED_SHARE = 0.02


def _write(path: Path, payload) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_suffix(".tmp")
    temporary.write_text(json.dumps(payload) + "\n", encoding="utf-8")
    os.replace(temporary, path)


def covers(directory: Path, day: str) -> bool:
    """Whether the snapshot for ``day`` is on disk."""
    return (directory / SNAPSHOTS / f"{day}.json").exists()


def snapshots(directory: Path) -> list[dict]:
    """Every readable snapshot, oldest first. A torn file is skipped."""
    out = []
    for path in sorted((directory / SNAPSHOTS).glob("*.json")):
        try:
            out.append(json.loads(path.read_text(encoding="utf-8")))
        except (OSError, ValueError):
            continue
    return sorted(out, key=lambda snap: snap.get("as_of") or "")


def earliest(directory: Path) -> Optional[str]:
    """The first snapshot's day (grading needs closes from it on), or None."""
    days = sorted(path.stem for path in (directory / SNAPSHOTS).glob("*.json"))
    return days[0] if days else None


def snapshot(members: list[dict], facts_for: Callable[[int], Optional[dict]], day: str) -> dict:
    """One reading per member (``{"symbol", "cik", "sector"}``) as of ``day``.
    A company whose facts could not be fetched is listed in ``fetch_failed``
    and gets no row: a failure is never read as "nothing to flag"."""
    rows, failed = [], []
    for member in members:
        facts = facts_for(member["cik"])
        if facts is None:
            failed.append(member["symbol"])
            continue
        rows.append(dict(symbol=member["symbol"], cik=member["cik"], sector=member.get("sector") or "",
                         **balance.read(facts, day).row()))
    return dict(version=balance.VERSION, as_of=day, thresholds=balance.THRESHOLDS, members=len(members),
                fetch_failed=failed, names=rows)


def counts(snap: dict) -> dict:
    rows = snap.get("names") or []
    by_status = {status: sum(1 for row in rows if row.get("status") == status)
                 for status in ("flagged", "clear", "partial", "unmeasured")}
    by_flag = {flag: sum(1 for row in rows if flag in (row.get("flags") or [])) for flag in balance.FLAGS}
    return dict(as_of=snap.get("as_of"), members=snap.get("members"), read=len(rows),
                fetch_failed=len(snap.get("fetch_failed") or []), by_flag=by_flag, **by_status,
                flagged_names=sorted(row["symbol"] for row in rows if row.get("status") == "flagged"))


def episodes(snaps: list[dict]) -> list[dict]:
    """Each flagged company once per unbroken run of flagged snapshots, at
    the run's first snapshot. A company missing from a snapshot (out of the
    universe, or its fetch failed) breaks no run and starts none."""
    out: list[dict] = []
    running: set[str] = set()
    for position, snap in enumerate(snaps):
        rows = {row["symbol"]: row for row in snap.get("names") or []}
        flagged = {symbol for symbol, row in rows.items() if row.get("status") == "flagged"}
        for symbol in sorted(flagged - running):
            out.append(dict(as_of=snap["as_of"], symbol=symbol, flags=list(rows[symbol].get("flags") or []),
                            first_log=position == 0))
        running = flagged | {symbol for symbol in running if symbol not in rows}
    return out


def _window(sessions: list[str], as_of: str, horizon: int) -> Optional[tuple[str, str]]:
    later = [day for day in sessions if day > as_of]
    return (later[0], later[horizon]) if len(later) > horizon else None


def _held(closes: dict[str, float], entry: str, leave: str) -> Optional[float]:
    """The return from the close of ``entry`` to the close of ``leave``; a
    company that stopped trading inside the window keeps its last close. None
    with no close on the entry day."""
    start = closes.get(entry)
    if not start:
        return None
    inside = [day for day in closes if entry <= day <= leave]
    end = closes[max(inside)]
    return end / start - 1.0


def _interval(values: list[float], seed: int) -> Optional[list[float]]:
    if len(values) < MIN_N:
        return None
    rng = random.Random(seed)
    n = len(values)
    means = sorted(sum(rng.choice(values) for _ in range(n)) / n for _ in range(DRAWS))
    return [round(means[int(0.025 * DRAWS)], 5), round(means[int(0.975 * DRAWS) - 1], 5)]


def grade(snaps: list[dict], sessions: list[str], closes: Callable[[str], dict[str, float]]) -> dict:
    """``{horizon: {...}}``: each episode's return less its peers' mean and
    less SPY's, where its horizon has been reached."""
    by_day = {snap["as_of"]: snap for snap in snaps}
    found = episodes(snaps)
    out: dict = {}
    for horizon in HORIZONS:
        rows, pending = [], 0
        for episode in found:
            window = _window(sessions, episode["as_of"], horizon)
            if window is None:
                pending += 1
                continue
            entry, leave = window
            own = _held(closes(episode["symbol"]), entry, leave)
            spy = _held(closes("SPY"), entry, leave)
            peers = [r for r in (_held(closes(row["symbol"]), entry, leave)
                                 for row in by_day[episode["as_of"]].get("names") or []
                                 if row.get("status") in ("clear", "partial")) if r is not None]
            if own is None or spy is None or not peers:
                continue
            rows.append(dict(episode, entry=entry, leave=leave, ret=round(own, 5),
                             vs_peers=round(own - sum(peers) / len(peers), 5), vs_spy=round(own - spy, 5)))
        against_peers = [row["vs_peers"] for row in rows]
        against_spy = [row["vs_spy"] for row in rows]
        n = len(rows)
        out[str(horizon)] = dict(
            n=n, pending=pending, unpriced=len(found) - pending - n,
            mean_vs_peers=round(sum(against_peers) / n, 5) if n else None,
            mean_vs_spy=round(sum(against_spy) / n, 5) if n else None,
            lagged_peers=sum(1 for value in against_peers if value < 0),
            interval_vs_peers=_interval(against_peers, horizon),
            by_flag={flag: dict(n=len(values), mean_vs_peers=round(sum(values) / len(values), 5) if values else None)
                     for flag in balance.FLAGS
                     for values in [[row["vs_peers"] for row in rows if flag in row["flags"]]]},
            episodes=rows,
        )
    return out


def report(snaps: list[dict], sessions: list[str], closes: Callable[[str], dict[str, float]]) -> dict:
    latest = snaps[-1] if snaps else None
    return dict(version=balance.VERSION, thresholds=balance.THRESHOLDS, snapshots=len(snaps),
                started=snaps[0]["as_of"] if snaps else None, latest=counts(latest) if latest else None,
                horizons=grade(snaps, sessions, closes), min_n=MIN_N)


def _pct(value: Optional[float]) -> str:
    return "n/a" if value is None else f"{value * 100:+.2f}%"


def lines(rep: Optional[dict]) -> list[str]:
    """The weekly's lines. Log only: it states what was measured, never a
    recommendation."""
    if not rep or not rep.get("latest"):
        return ["Balance-sheet flag (log only): no snapshot yet (the first is written on a Saturday)."]
    latest = rep["latest"]
    flags = latest["by_flag"]
    out = [
        f"Balance-sheet flag (log only, {rep['version']}), snapshot {latest['as_of']}: {latest['read']} companies "
        f"read, {latest['flagged']} flagged (assets {flags['assets_outran_revenue']}, debt "
        f"{flags['debt_outran_revenue']}, capital spending {flags['capex_surge_no_growth']}); "
        f"{latest['clear']} clear on all three tests, {latest['partial']} with a test not run, "
        f"{latest['unmeasured']} unmeasured, {latest['fetch_failed']} not fetched.",
    ]
    for horizon in HORIZONS:
        h = rep["horizons"].get(str(horizon)) or {}
        n = h.get("n") or 0
        if n < MIN_N:
            out.append(f"  After {horizon} sessions: {n} of the {MIN_N} flagged companies needed before any "
                       f"comparison ({h.get('pending') or 0} still inside the window).")
            continue
        low, high = h["interval_vs_peers"]
        out.append(f"  After {horizon} sessions (n {n}): flagged companies {_pct(h['mean_vs_peers'])} against the "
                   f"companies not flagged (95% {_pct(low)} to {_pct(high)}), {_pct(h['mean_vs_spy'])} against SPY; "
                   f"{h['lagged_peers']} of {n} lagged.")
    return out


def step(directory: Path, members: list[dict], facts_for: Callable[[int], Optional[dict]], day: str,
         sessions: list[str], closes: Callable[[str], dict[str, float]], log: Callable[[str], None],
         card: Callable[[str, str], None]) -> dict:
    """The Saturday step: write the snapshot for ``day`` when it is missing,
    then re-grade every snapshot. A day already written is never redone."""
    if not covers(directory, day):
        if not members:
            # the universe is never legitimately empty: nothing is written, so the next run tries again
            card(SOURCE, f"no universe for {day}; no snapshot written")
            raise RuntimeError(f"no universe members for {day}")
        snap = snapshot(members, facts_for, day)
        failed = snap["fetch_failed"]
        if len(failed) == len(members):
            card(SOURCE, f"no company's facts could be fetched from the SEC for {day}; no snapshot written")
            raise RuntimeError(f"every SEC company-facts fetch failed for {day}")
        _write(directory / SNAPSHOTS / f"{day}.json", snap)
        tally = counts(snap)
        log(f"balance-sheet flag: snapshot {day}: {tally['read']} read, {tally['flagged']} flagged, "
            f"{tally['unmeasured']} unmeasured, {len(failed)} not fetched")
        if len(failed) > FAILED_SHARE * len(members):
            card(SOURCE, f"{len(failed)} of {len(members)} companies' facts could not be fetched from the SEC for "
                         f"the {day} snapshot ({', '.join(failed[:8])}{'...' if len(failed) > 8 else ''}); they "
                         f"have no reading this week")
        if tally["read"] and tally["unmeasured"] > 0.5 * tally["read"]:
            card(SOURCE, f"{tally['unmeasured']} of {tally['read']} companies could not be measured in the {day} "
                         f"snapshot; the SEC facts may have changed shape")
    rep = report(snapshots(directory), sessions, closes)
    _write(directory / REPORT, rep)
    return rep
