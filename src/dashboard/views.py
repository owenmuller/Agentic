"""Read-only views over the ledgers and the feed, for the dashboard's pages.

Every file is opened for reading only, and cached by (path, mtime, size):
a page view re-parses a ledger only after it changed. Nothing here writes,
and nothing here holds or reads a key: the feed (``dashboard.feed``) is the
one place that needs the broker.
"""
from __future__ import annotations

import ast
import json
import threading
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional
from zoneinfo import ZoneInfo

NY = ZoneInfo("America/New_York")

_cache: dict[str, tuple[tuple, Any]] = {}
_lock = threading.Lock()


def _stamp(path: Path) -> Optional[tuple]:
    try:
        s = path.stat()
    except OSError:
        return None
    return (s.st_mtime_ns, s.st_size)


def cached(path: Path, parse: Callable[[str], Any], default: Any = None) -> Any:
    """``parse(text)`` of ``path``, re-read only when the file changed."""
    key = str(path)
    stamp = _stamp(path)
    if stamp is None:
        return default
    with _lock:
        hit = _cache.get(key)
        if hit is not None and hit[0] == stamp:
            return hit[1]
    with open(path, "r", encoding="utf-8") as handle:     # read-only, always
        value = parse(handle.read())
    with _lock:
        _cache[key] = (stamp, value)
    return value


def jsonl(text: str) -> list[dict]:
    out = []
    for line in text.splitlines():
        if line.strip():
            try:
                out.append(json.loads(line))
            except ValueError:
                continue
    return out


@dataclass
class Sources:
    """Where the dashboard reads: the checkout (``data-lab/``, ``data/``) and
    the feed file."""
    root: Path
    feed_path: Path

    def feed(self) -> dict:
        return cached(self.feed_path, json.loads, {}) or {}

    def ledger(self, account: str) -> list[dict]:
        rows = cached(self.root / "data-lab" / account / "ledger.jsonl", jsonl, []) or []
        if account == "live-mirror":
            from lab.account import corrected

            return corrected(rows)
        return rows

    def asset_names(self) -> dict[str, str]:
        """The broker's asset names the feed keeps beside its file (symbol ->
        name), for plain names on the pages."""
        names = cached(self.feed_path.parent / "asset_names.json", json.loads, {}) or {}
        return {str(k): str(v) for k, v in names.items() if v} if isinstance(names, dict) else {}

    def rewrites(self) -> dict[str, dict]:
        """The plain-English rewrites the feed keeps beside its file (display
        only: the overhaul, decision 4)."""
        from dashboard import rewrite

        return cached(self.feed_path.parent / rewrite.CACHE_NAME, rewrite.parse_cache, {}) or {}

    def drafts(self) -> dict[str, dict]:
        out = {}
        for path in sorted((self.root / "data-lab" / "ai-prep").glob("draft-*.json")):
            d = cached(path, json.loads)
            if d:
                out[str(d.get("for_session") or path.stem[6:])] = d
        return out

    def library_index(self) -> list[dict]:
        """The AI trader's case-file index (ruling 2026-12-10), as written."""
        return cached(self.root / "data-lab" / "ai-trader" / "library" / "index.jsonl", jsonl, []) or []

    def library_case(self, name: str) -> list[dict]:
        """One case's parts. ``name`` must already be a folder name (the page
        validates it); anything with a path separator or a leading dot reads
        nothing."""
        if not name or "/" in name or "\\" in name or name.startswith("."):
            return []
        base = self.root / "data-lab" / "ai-trader" / "library"
        path = base / name / "events.jsonl"
        if path.parent.parent != base:
            return []
        return cached(path, jsonl, []) or []

    def watches(self) -> dict[str, list[dict]]:
        return {path.stem[6:]: cached(path, jsonl, []) or []
                for path in sorted((self.root / "data-lab" / "ai-prep").glob("watch-*.jsonl"))}


def _local_day(stamp: Any) -> Optional[date]:
    try:
        return datetime.fromisoformat(str(stamp)).astimezone(NY).date()
    except (TypeError, ValueError):
        return None


def _local_time(stamp: Any) -> str:
    try:
        return datetime.fromisoformat(str(stamp)).astimezone(NY).strftime("%H:%M")
    except (TypeError, ValueError):
        return ""


def _obj(value: Any) -> Any:
    """Ledger rows sometimes carry a nested dict as its repr string."""
    if isinstance(value, str) and value[:1] in "{[":
        try:
            return ast.literal_eval(value)
        except (ValueError, SyntaxError):
            return value
    return value


# -- the plan --------------------------------------------------------------------------------

@dataclass
class PlanDay:
    day: date
    draft: Optional[dict] = None
    watch: list[dict] = field(default_factory=list)
    passes: list[dict] = field(default_factory=list)          # plan_pass rows, in order
    triggers: list[dict] = field(default_factory=list)        # one per tid: armed row + outcome
    refused: list[dict] = field(default_factory=list)         # refused at the plan


def plan_days(events: list[dict], drafts: dict[str, dict], watches: dict[str, list[dict]]) -> list[PlanDay]:
    days: dict[date, PlanDay] = {}

    def get(d: date) -> PlanDay:
        return days.setdefault(d, PlanDay(d))

    for key, draft in drafts.items():
        try:
            get(date.fromisoformat(key)).draft = draft
        except ValueError:
            continue
    for key, rows in watches.items():
        try:
            get(date.fromisoformat(key)).watch = rows
        except ValueError:
            continue
    triggers: dict[str, dict] = {}
    for e in events:
        kind = e.get("event")
        d = _local_day(e.get("at"))
        if d is None:
            continue
        if kind == "plan_pass":
            get(d).passes.append(e)
        elif kind == "trigger_armed":
            t = dict(_obj(e.get("trigger")) or {})
            t.update(tid=e.get("tid"), plan=e.get("plan") or t.get("plan"), armed=_local_time(e.get("at")),
                     outcome="armed", detail="")
            triggers[str(e.get("tid"))] = t
            get(d).triggers.append(t)
        elif kind == "trigger_done" and str(e.get("tid")) in triggers:
            triggers[str(e["tid"])].update(outcome=e.get("outcome") or "done", detail=e.get("detail") or "",
                                           done=_local_time(e.get("at")))
        elif kind == "trigger_updated" and str(e.get("tid")) in triggers:
            t = triggers[str(e["tid"])]
            t["updated"] = (t.get("updated") or []) + [f"{_local_time(e.get('at'))} {_obj(e.get('change'))}"]
        elif kind == "trigger_refused":
            item = dict(_obj(e.get("item")) or {})
            item.update(tid=e.get("tid"), plan=e.get("plan"), reason=e.get("reason") or "", at=_local_time(e.get("at")))
            get(d).refused.append(item)
    return [days[d] for d in sorted(days, reverse=True)]


def today(events: list[dict], day: date) -> dict:
    """Today's latest regime call and the triggers armed and still open."""
    regime, plan_at = None, None
    for e in events:
        if e.get("event") == "plan_pass" and _local_day(e.get("at")) == day:
            r = _obj(e.get("regime"))
            if isinstance(r, dict) and r:
                regime, plan_at = r, f"{e.get('scan')} ({_local_time(e.get('at'))} ET)"
    pd = next((p for p in plan_days(events, {}, {}) if p.day == day), None)
    armed = [t for t in (pd.triggers if pd else []) if t.get("outcome") == "armed"]
    done = [t for t in (pd.triggers if pd else []) if t.get("outcome") != "armed"]
    return {"regime": regime, "plan_at": plan_at, "armed": armed, "done": done}


# -- trades ---------------------------------------------------------------------------------

def _f(v: Any) -> Optional[float]:
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def trades(paper: list[dict], live: list[dict]) -> list[dict]:
    """Every AI-trader position that filled, newest first: plan, fills, R,
    and its live copy (the live round trip's R) or why it was not copied."""
    from lab import twins

    papers = twins.paper_positions(paper)
    lives = twins.live_positions(live)
    began = twins.mirroring_start(live)
    skips = {e["pid"]: e for e in live if e.get("event") == "skip" and e.get("pid")}
    refused = {e["pid"] for e in live if e.get("event") == "broker_refused" and e.get("pid")}
    entered = {e.get("pid") for e in live if e.get("event") in ("order", "settled") and e.get("kind") == "entry"}
    closes = {e["pid"]: e for e in paper if e.get("event") == "position_closed"}
    fills: dict[str, list[dict]] = {}
    for e in paper:
        if e.get("event") == "settled" and (_f(e.get("filled_qty")) or 0) > 0:
            fills.setdefault(e.get("pid"), []).append(e)
    out = []
    for pid, pos in papers.items():
        plan = pos["plan"]
        rows = fills.get(pid, [])

        def avg(side: str) -> Optional[float]:
            q = sum(_f(r["filled_qty"]) for r in rows if r.get("side") == side)
            v = sum(_f(r["filled_qty"]) * _f(r["avg_price"]) for r in rows if r.get("side") == side)
            return v / q if q else None

        row = {"pid": pid, "opened": pos["opened"].astimezone(NY), "symbol": plan.get("symbol"),
               "contract": plan.get("occ"), "instrument": plan.get("instrument") or "stock",
               "setup": plan.get("setup") or "", "entry_mode": plan.get("entry_mode") or "",
               "origin": plan.get("origin") or "", "horizon": plan.get("horizon") or "",
               "confidence": plan.get("confidence"), "thesis": plan.get("thesis") or "",
               "invalidation": plan.get("invalidation") or "", "stop": _f(plan.get("stop")),
               "target": _f(plan.get("target")), "entry": avg("buy"), "exit": avg("sell"),
               "closed": pos["closed"].astimezone(NY) if pos["closed"] else None,
               "exit_reason": (closes.get(pid) or {}).get("reason") or "", "pnl": pos["pnl"] if pos["closed"] else None,
               "r": pos["r"], "contrarian": bool(plan.get("contrarian"))}
        p = lives.get(pid)
        if p is not None:
            copy = twins.copy_kind(p)

            def lavg(rows: list[dict]) -> Optional[float]:
                q = sum(_f(r["filled"]) for r in rows)
                return sum(_f(r["filled"]) * _f(r["price"]) for r in rows) / q if q else None

            mult = 100.0 if copy == "native" else 1.0
            cost = sum(_f(r["filled"]) * _f(r["price"]) * mult for r in p["entries"])
            proceeds = sum(_f(r["filled"]) * _f(r["price"]) * mult for r in p["exits"])
            fees = sum(_f(r.get("fees")) or 0.0 for r in p["entries"] + p["exits"])
            row["live"] = {"copy": copy, "symbol": p["entries"][0].get("symbol"), "entry": lavg(p["entries"]),
                           "qty": sum(_f(r["filled"]) for r in p["entries"]), "cost": cost,
                           "pnl": proceeds - cost - fees if p["closed"] else None,
                           "exit": lavg(p["exits"]) if p["closed"] else None,
                           "r": twins.live_r(p, _f(plan.get("stop")) if copy == "stock" else None) if p["closed"] else None,
                           "closed": p["closed"].astimezone(NY) if p["closed"] else None}
        elif began is None or pos["opened"] < began:
            row["live"] = {"skip": "before mirroring began"}
        elif pid in skips:
            row["live"] = {"skip": twins.classify(skips[pid].get("why", ""), plan.get("instrument")),
                           "why": skips[pid].get("why", "")}
        elif pid in refused:
            row["live"] = {"skip": twins.BROKER}
        elif pid in entered:
            row["live"] = {"skip": twins.UNFILLED}
        else:
            row["live"] = {"skip": twins.NO_SKIP}
        out.append(row)
    return sorted(out, key=lambda r: r["opened"], reverse=True)


def live_rs(live: list[dict], paper: list[dict]) -> list[float]:
    from lab import twins

    papers = twins.paper_positions(paper)
    out = []
    for pid, p in twins.live_positions(live).items():
        if p["closed"] is None:
            continue
        plan = (papers.get(pid) or {}).get("plan") or {}
        copy = twins.copy_kind(p)
        r = twins.live_r(p, _f(plan.get("stop")) if copy == "stock" else None)
        if r is not None:
            out.append(r)
    return out


def now_ny() -> datetime:
    return datetime.now(timezone.utc).astimezone(NY)
