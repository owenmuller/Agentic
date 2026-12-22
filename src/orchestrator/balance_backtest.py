"""The balance-sheet stress flag on past years (human ruling 2026-12-21,
night). ANALYSIS ONLY: nothing here trades, sizes, ranks or is read by a
prompt; it writes one report into scratch.

Pre-registered in SESSION_NOTES 2026-12-21 (late night, third) BEFORE it was
run: the flag's rules are ``momentum.balance`` v1 unchanged, the universe is
the 500 largest companies on each date by the live rule, and the one primary
measure is fixed there (``PRIMARY``). This module is that design in code.

    python -m orchestrator balance-backtest --cache DIR [--out FILE]

``DIR``: a COPY of one of the momentum prep's cache folders (never production's
own: a non-production run may not write there).
"""
from __future__ import annotations

import json
import random
from pathlib import Path
from typing import Callable, Optional

from momentum import balance, engine
from momentum.rules import LIVE, SECTOR_NAMES

FIRST_MONTH, LAST_MONTH = "2019-12", "2026-10"
HORIZONS = (20, 60)
#: the one primary measure's horizon (sessions)
PRIMARY = 60
#: the largest AI builders, excluded from both sides in one secondary cut (fixed before the run)
AI_BUILDERS = frozenset({"GOOG", "GOOGL", "AMZN", "META", "MSFT", "NVDA", "ORCL", "CRWV"})
#: the bootstrap resamples whole snapshot months in blocks of this many consecutive months
BLOCK = 3
DRAWS = 4000
SEED = 20261221
NOT_FLAGGED = ("clear", "partial")


def month_ends(calendar: list[str], first: str = FIRST_MONTH, last: str = LAST_MONTH) -> list[int]:
    """The index of each month's last session, months ``first``..``last``. A
    month the calendar does not finish (its last day is the calendar's last)
    is left out: its end is not known to be a month end."""
    out = []
    for i, day in enumerate(calendar[:-1]):
        if day[:7] != calendar[i + 1][:7] and first <= day[:7] <= last:
            out.append(i)
    return out


def on_fallback(store, seg, d: int) -> bool:
    """Whether ``seg`` ranks at session ``d`` on the Finnhub fallback (today's
    cap carried back) and not on an SEC share count current on that date:
    only a company still trading today can have one."""
    if getattr(store, "universe_version", 1) < 2 or not getattr(seg, "fallback", None):
        return False
    latest = engine._latest_share_row(seg, d)
    current = latest is not None and store.calendar[latest[0]] >= engine._days_before(store.calendar[d],
                                                                                     engine.FILER_WINDOW_DAYS)
    return not current


def held(series, entry: int, leave: int) -> Optional[tuple[float, bool]]:
    """(return from the close of ``entry`` to the close of ``leave``, whether
    the company stopped trading before ``leave``); a company that stopped
    keeps its last close. None with no close on the entry day."""
    if not engine.ok(series[entry]):
        return None
    last = leave
    while last > entry and not engine.ok(series[last]):
        last -= 1
    return series[last] / series[entry] - 1.0, last < leave


def snapshots(store, facts_for: Callable[[int], Optional[dict]], log: Callable[[str], None]) -> list[dict]:
    """One snapshot per month end: the 500 largest companies at that close,
    each with its reading as the public record stood that day. Facts are read
    one company at a time (memory)."""
    final = len(store.calendar) - 1
    snaps = []
    wanted: dict[int, list[tuple[int, int]]] = {}
    for position, a in enumerate(month_ends(store.calendar)):
        members = []
        for seg in engine.universe(store, a + 1, LIVE.universe, LIVE.min_price):
            wanted.setdefault(seg.cik, []).append((position, len(members)))
            members.append(dict(key=seg.key, symbol=seg.symbol, cik=seg.cik, sector=SECTOR_NAMES.get(seg.sector, ""),
                                fallback=on_fallback(store, seg, a), stopped=seg.last < final, status="fetch_failed",
                                flags=[]))
        snaps.append(dict(as_of=store.calendar[a], index=a, members=members))
    log(f"snapshots {len(snaps)} ({snaps[0]['as_of']} .. {snaps[-1]['as_of']}), companies {len(wanted)}")
    for count, cik in enumerate(sorted(wanted), start=1):
        facts = facts_for(cik)
        if facts is not None:
            for position, slot in wanted[cik]:
                reading = balance.read(facts, snaps[position]["as_of"])
                snaps[position]["members"][slot].update(status=reading.status, flags=list(reading.flags))
        if count % 200 == 0:
            log(f"company facts {count}/{len(wanted)}")
    return snaps


def episodes(snaps: list[dict]) -> list[dict]:
    """A company (by SEC number) once per unbroken run of flagged snapshots,
    at the first. The first snapshot is burn-in: it starts no episode. A
    company absent from a snapshot (out of the 500, or unread) breaks no run
    and starts none."""
    out: list[dict] = []
    running: set[int] = set()
    for position, snap in enumerate(snaps):
        rows = {m["cik"]: m for m in snap["members"] if m["status"] != "fetch_failed"}
        flagged = {cik for cik, m in rows.items() if m["status"] == "flagged"}
        if position > 0:
            for cik in sorted(flagged - running):
                out.append(dict(position=position, as_of=snap["as_of"], cik=cik, **{
                    k: rows[cik][k] for k in ("key", "symbol", "sector", "flags", "fallback", "stopped")}))
        running = flagged | {cik for cik in running if cik not in rows}
    return out


def _mean(values: list[float]) -> Optional[float]:
    return sum(values) / len(values) if values else None


def peer_means(store, snap: dict, horizon: int) -> Optional[dict]:
    """The not-flagged companies' equal-weighted mean return over the window:
    all of them, with the AI builders left out, and by sector. None where the
    horizon is not reached."""
    entry, leave = snap["index"] + 1, snap["index"] + 1 + horizon
    if leave > len(store.calendar) - 1:
        return None
    every, lean, by_sector = [], [], {}
    for m in snap["members"]:
        if m["status"] not in NOT_FLAGGED:
            continue
        got = held(store.adj[m["key"]], entry, leave)
        if got is None:
            continue
        every.append(got[0])
        by_sector.setdefault(m["sector"], []).append(got[0])
        if m["symbol"] not in AI_BUILDERS:
            lean.append(got[0])
    spy = held(store.spy, entry, leave)
    return dict(entry=entry, leave=leave, all=_mean(every), lean=_mean(lean), spy=None if spy is None else spy[0],
                sector={sector: _mean(values) for sector, values in by_sector.items()})


def graded(store, snaps: list[dict]) -> tuple[list[dict], dict]:
    """Every episode with its returns at each horizon it reached, and the
    counts of what could not be graded."""
    rows = []
    lost = {str(h): dict(pending=0, no_entry_price=0) for h in HORIZONS}
    peers = {(position, h): peer_means(store, snap, h) for position, snap in enumerate(snaps) for h in HORIZONS}
    for episode in episodes(snaps):
        row = dict(episode, month=episode["as_of"][:7], at={})
        for h in HORIZONS:
            means = peers[(episode["position"], h)]
            if means is None or means["all"] is None:
                lost[str(h)]["pending"] += 1
                continue
            got = held(store.adj[episode["key"]], means["entry"], means["leave"])
            if got is None:
                lost[str(h)]["no_entry_price"] += 1
                continue
            own, ended = got
            sector = means["sector"].get(episode["sector"])
            row["at"][str(h)] = dict(
                ret=own, ended_early=ended, vs_peers=own - means["all"],
                vs_spy=None if means["spy"] is None else own - means["spy"],
                vs_lean=None if means["lean"] is None else own - means["lean"],
                vs_sector=None if sector is None else own - sector)
        rows.append(row)
    return rows, lost


def block_interval(by_month: dict[str, list[float]], months: list[str], seed: int = SEED) -> Optional[list[float]]:
    """The 95% interval of the pooled mean, resampling whole months in blocks
    of ``BLOCK`` consecutive months (flags in one month share a market, and
    60-session windows overlap three months). ``months``: every snapshot
    month in order, the ones with no episode included."""
    if len(months) < BLOCK or sum(len(v) for v in by_month.values()) < 2:
        return None
    rng = random.Random(seed)
    starts = len(months) - BLOCK + 1
    blocks = -(-len(months) // BLOCK)
    means = []
    for _ in range(DRAWS):
        total, n = 0.0, 0
        for _ in range(blocks):
            start = rng.randrange(starts)
            for month in months[start:start + BLOCK]:
                values = by_month.get(month)
                if values:
                    total += sum(values)
                    n += len(values)
        if n:
            means.append(total / n)
    if len(means) < 100:
        return None
    means.sort()
    return [means[int(0.025 * len(means))], means[int(0.975 * len(means)) - 1]]


def summary(pairs: list[tuple[str, float]], months: list[str]) -> dict:
    """n, mean, how many lagged, and the month-block interval for (month, value) pairs."""
    values = [value for _, value in pairs]
    by_month: dict[str, list[float]] = {}
    for month, value in pairs:
        by_month.setdefault(month, []).append(value)
    interval = block_interval(by_month, months)
    return dict(n=len(values), months=len(by_month), mean=_mean(values),
                lagged=sum(1 for value in values if value < 0), interval=interval)


def verdict(found: dict) -> str:
    """The pre-registered reading of the primary measure."""
    if not found.get("interval"):
        return "too few episodes for an interval"
    low, high = found["interval"]
    if high < 0:
        return "flagged companies lagged"
    if low > 0:
        return "flagged companies led"
    return "no evidence either way"


def standing(store, snaps: list[dict], horizon: int = 20) -> dict:
    """Every flagged company in every snapshot (not only the newly flagged):
    the flagged mean less the not-flagged mean over ``horizon`` sessions,
    one figure a month."""
    pairs = []
    for snap in snaps:
        entry, leave = snap["index"] + 1, snap["index"] + 1 + horizon
        if leave > len(store.calendar) - 1:
            continue
        sides: dict[bool, list[float]] = {True: [], False: []}
        for m in snap["members"]:
            if m["status"] == "flagged" or m["status"] in NOT_FLAGGED:
                got = held(store.adj[m["key"]], entry, leave)
                if got is not None:
                    sides[m["status"] == "flagged"].append(got[0])
        if sides[True] and sides[False]:
            pairs.append((snap["as_of"][:7], _mean(sides[True]) - _mean(sides[False])))
    return summary(pairs, [snap["as_of"][:7] for snap in snaps])


def quality(snaps: list[dict], rows: list[dict], lost: dict) -> dict:
    members = [m for snap in snaps for m in snap["members"]]
    companies = {m["cik"] for m in members}
    stopped = {m["cik"] for m in members if m["stopped"]}
    statuses = {status: sum(1 for m in members if m["status"] == status)
                for status in ("flagged", "clear", "partial", "unmeasured", "fetch_failed")}
    by_year: dict[str, dict] = {}
    for snap in snaps:
        year = by_year.setdefault(snap["as_of"][:4], dict(readings=0, unmeasured=0, flagged=0))
        year["readings"] += len(snap["members"])
        year["unmeasured"] += sum(1 for m in snap["members"] if m["status"] in ("unmeasured", "fetch_failed"))
        year["flagged"] += sum(1 for m in snap["members"] if m["status"] == "flagged")
    sizes = [len(snap["members"]) for snap in snaps]
    return dict(
        snapshots=len(snaps), first=snaps[0]["as_of"], last=snaps[-1]["as_of"],
        members_min=min(sizes), members_max=max(sizes), readings=len(members), statuses=statuses, by_year=by_year,
        companies=len(companies), companies_later_stopped=len(stopped),
        member_readings_later_stopped=sum(1 for m in members if m["stopped"]),
        member_readings_on_fallback=sum(1 for m in members if m["fallback"]),
        companies_on_fallback=len({m["cik"] for m in members if m["fallback"]}),
        episodes=len(rows), episodes_later_stopped=sum(1 for row in rows if row["stopped"]),
        episodes_on_fallback=sum(1 for row in rows if row["fallback"]),
        episodes_ended_inside_60=sum(1 for row in rows if (row["at"].get("60") or {}).get("ended_early")),
        not_graded=lost)


def analyse(store, snaps: list[dict]) -> dict:
    rows, lost = graded(store, snaps)
    months = [snap["as_of"][:7] for snap in snaps]

    def pairs(horizon: int, field: str = "vs_peers", keep=lambda row: True) -> list[tuple[str, float]]:
        return [(row["month"], row["at"][str(horizon)][field]) for row in rows
                if str(horizon) in row["at"] and row["at"][str(horizon)][field] is not None and keep(row)]

    primary = summary(pairs(PRIMARY), months)
    out = dict(
        version=balance.VERSION, thresholds=balance.THRESHOLDS, primary=dict(primary, horizon=PRIMARY,
                                                                            reading=verdict(primary)),
        secondary=dict(
            sessions_20=summary(pairs(20), months),
            vs_spy={str(h): summary(pairs(h, "vs_spy"), months) for h in HORIZONS},
            by_flag={flag: {str(h): summary(pairs(h, keep=lambda row, flag=flag: flag in row["flags"]), months)
                            for h in HORIZONS} for flag in balance.FLAGS},
            by_sector={sector: {str(h): summary(pairs(h, "vs_sector", lambda row, s=sector: row["sector"] == s), months)
                                for h in HORIZONS}
                       for sector in sorted({row["sector"] for row in rows})},
            sector_neutral={str(h): summary(pairs(h, "vs_sector"), months) for h in HORIZONS},
            without_ai_builders={str(h): summary(pairs(h, "vs_lean", lambda row: row["symbol"] not in AI_BUILDERS),
                                                 months) for h in HORIZONS},
            by_year={year: {str(h): summary(pairs(h, keep=lambda row, y=year: row["as_of"][:4] == y), months)
                            for h in HORIZONS} for year in sorted({row["as_of"][:4] for row in rows})},
            standing_20=standing(store, snaps),
            stopped_inside={str(h): summary(pairs(h, keep=lambda row, h=h: row["at"][str(h)]["ended_early"]), months)
                            for h in HORIZONS},
        ),
        quality=quality(snaps, rows, lost),
        episodes=[dict(as_of=row["as_of"], symbol=row["symbol"], sector=row["sector"], flags=row["flags"],
                       stopped=row["stopped"], fallback=row["fallback"],
                       at={h: {k: (round(v, 5) if isinstance(v, float) else v) for k, v in at.items()}
                           for h, at in row["at"].items()}) for row in rows],
    )
    return out


def _pct(value: Optional[float]) -> str:
    return "n/a" if value is None else f"{value * 100:+.2f}%"


def _line(label: str, found: dict) -> str:
    if not found["n"]:
        return f"  {label}: none"
    interval = found.get("interval")
    span = f"95% {_pct(interval[0])} to {_pct(interval[1])}" if interval else "no interval (too few)"
    return (f"  {label}: n {found['n']} in {found['months']} months, mean {_pct(found['mean'])}, {span}; "
            f"{found['lagged']} of {found['n']} lagged")


def lines(rep: dict) -> list[str]:
    q, s = rep["quality"], rep["secondary"]
    out = [f"BALANCE-SHEET FLAG ON PAST YEARS ({rep['version']}; analysis only; pre-registered 2026-12-21)",
           f"Snapshots {q['snapshots']} month ends, {q['first']} to {q['last']}; {q['members_min']}-{q['members_max']} "
           f"companies each; {q['readings']} readings: {q['statuses']}",
           "", "PRIMARY: newly flagged companies, 60 sessions, less the companies not flagged in the same snapshot",
           _line("all episodes", rep["primary"]), f"  reading: {rep['primary']['reading'].upper()}",
           "", "SECONDARY (never the verdict)",
           _line("20 sessions", s["sessions_20"])]
    for h in HORIZONS:
        out.append(_line(f"against SPY, {h} sessions", s["vs_spy"][str(h)]))
    for h in HORIZONS:
        out.append(_line(f"against own sector's not-flagged, {h} sessions", s["sector_neutral"][str(h)]))
        out.append(_line(f"largest AI builders excluded, {h} sessions", s["without_ai_builders"][str(h)]))
    for flag in balance.FLAGS:
        for h in HORIZONS:
            out.append(_line(f"{flag}, {h} sessions", s["by_flag"][flag][str(h)]))
    out.append("  by sector (against the sector's own not-flagged), 60 sessions:")
    for sector, found in s["by_sector"].items():
        out.append("  " + _line(sector or "(no sector)", found["60"]))
    out.append("  by year of the snapshot, 60 sessions:")
    for year, found in s["by_year"].items():
        out.append("  " + _line(year, found["60"]))
    out.append(_line("standing version (every flagged company, monthly, 20 sessions; n = months)", s["standing_20"]))
    out.append(_line("episodes that stopped trading inside 60 sessions", s["stopped_inside"]["60"]))
    out += ["", "DATA QUALITY",
            f"  companies {q['companies']}, of which {q['companies_later_stopped']} later stopped trading "
            f"({q['member_readings_later_stopped']} of {q['readings']} readings)",
            f"  ranked on the Finnhub fallback (survivors only): {q['companies_on_fallback']} companies, "
            f"{q['member_readings_on_fallback']} readings, {q['episodes_on_fallback']} episodes",
            f"  episodes {q['episodes']}: {q['episodes_later_stopped']} of companies that later stopped trading, "
            f"{q['episodes_ended_inside_60']} stopped inside their 60 sessions (last close kept)",
            f"  not graded: {q['not_graded']}",
            "  unmeasured share by year: " + ", ".join(
                f"{year} {v['unmeasured'] / v['readings']:.0%}" for year, v in q["by_year"].items()),
            "  flagged share by year: " + ", ".join(
                f"{year} {v['flagged'] / v['readings']:.0%}" for year, v in q["by_year"].items())]
    return out


def main(argv: list[str]) -> int:
    import logging

    import datasafety
    from momentum import feeds
    from momentum.store import build

    logging.basicConfig(level=logging.WARNING)
    cache_dir, out = None, None
    i = 0
    while i < len(argv):
        if argv[i] == "--cache" and i + 1 < len(argv):
            cache_dir, i = Path(argv[i + 1]), i + 2
        elif argv[i] == "--out" and i + 1 < len(argv):
            out, i = Path(argv[i + 1]), i + 2
        else:
            print(f"unknown argument {argv[i]!r}")
            return 2
    if cache_dir is None:
        print("usage: python -m orchestrator balance-backtest --cache DIR [--out FILE]")
        return 2
    print(f"modules {balance.__file__}", flush=True)
    cache = feeds.Cache(cache_dir)
    window = cache.get("build_window")
    if not window:
        print(f"{cache_dir} holds no built window")
        return 2
    store, stats = build(cache_dir, start=window["start"], end=window["end"], log=lambda m: print(" ", m, flush=True),
                         universe_version=2)
    print(f"store {window}: {len(store.segments)} segments, inactive {stats.get('inactive_segments')}, "
          f"dropped {stats.get('dropped')}, fallback {stats.get('fallback_found')} of {stats.get('fallback_wanted')}",
          flush=True)
    sec = feeds.Sec(cache)
    snaps = snapshots(store, lambda cik: sec.facts(cik, balance.TAGS), lambda m: print(" ", m, flush=True))
    rep = analyse(store, snaps)
    rep["store"] = dict(window=window, segments=len(store.segments), stats={k: v for k, v in stats.items()
                                                                           if isinstance(v, (int, str, dict))})
    rep["sec_failures"] = len(sec.failures)
    out = out or datasafety.scratch_data_dir() / "balance-backtest" / "report.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(rep) + "\n", encoding="utf-8")
    (out.parent / "snapshots.json").write_text(json.dumps(
        [dict(as_of=s["as_of"], members=[{k: m[k] for k in ("symbol", "cik", "sector", "status", "flags", "stopped",
                                                              "fallback")} for m in s["members"]]) for s in snaps])
        + "\n", encoding="utf-8")
    print("\n".join(lines(rep)))
    print(f"SEC fetch failures {len(sec.failures)}; report {out}")
    return 0
