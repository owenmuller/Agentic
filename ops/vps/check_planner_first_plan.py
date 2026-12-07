"""One-shot check (2026-12-03 09:35 ET): the planner's first pre-market plan
ran (human ruling 2026-12-02, later, item 1). Read-only; exit 1 (an #urgent
card) if no plan pass is on the AI trader's ledger today or it faulted."""
import json
import sys
from datetime import datetime
from pathlib import Path
from zoneinfo import ZoneInfo

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
import datasafety  # noqa: E402,F401 - the data guard: this script reads only

NY = ZoneInfo("America/New_York")
today = datetime.now(NY).date()
path = Path.home() / "Agentic" / "data-lab" / "ai-trader" / "ledger.jsonl"
rows = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]
todays = [r for r in rows if datetime.fromisoformat(r["at"]).astimezone(NY).date() == today]
passes = [r for r in todays if r.get("event") == "plan_pass"]
faults = [r for r in todays if r.get("event") == "fault"]
armed = [r for r in todays if r.get("event") == "trigger_armed"]
refused = [r for r in todays if r.get("event") == "trigger_refused"]
for p in passes:
    reg = p.get("regime") or {}
    print(f"plan {p.get('scan')} at {datetime.fromisoformat(p['at']).astimezone(NY):%H:%M:%S} ET: regime "
          f"{reg.get('trend')}/{reg.get('risk')}; {len(p.get('watchlist') or [])} proposed; ${float(p.get('cost_usd') or 0):.3f}; "
          f"no-trade reason: {p.get('no_trade_reason') or '-'}")
for a in armed:
    t = a.get("trigger") or {}
    print(f"  armed {a['tid']} {t.get('symbol')} {t.get('instrument')} {t.get('setup')}"
          f"{' at ' + t['level'] if t.get('level') else ''}{' CONTRARIAN' if t.get('contrarian') else ''} "
          f"exp {t.get('expires')}")
for r in refused:
    print(f"  refused {(r.get('item') or {}).get('symbol')}: {r.get('reason')}")
for f in faults:
    print(f"  FAULT: {f.get('message')}")
problems = []
if not passes:
    problems.append("no plan pass today")
if faults:
    problems.append(f"{len(faults)} fault(s)")
# --before HH:MM (2026-12-07): the day's first plan must be written before that time ET.
# With the overnight prep cycle (ruling 2026-12-04) it must be the MORNING UPDATE when a
# draft for today exists; the 09:21 plan is the right path only when there is none.
if "--before" in sys.argv:
    limit = sys.argv[sys.argv.index("--before") + 1]
    draft_path = Path.home() / "Agentic" / "data-lab" / "ai-prep" / f"draft-{today.isoformat()}.json"
    draft = json.loads(draft_path.read_text(encoding="utf-8")) if draft_path.exists() else None
    morning = [p for p in passes if p.get("scan") == "morning"]
    pre = [p for p in passes if p.get("scan") == "premarket"]
    if draft is not None:
        print(f"draft for {today}: written {draft.get('written_at', '?')[:16]} UTC, "
              f"{len(draft.get('scenarios') or [])} scenario(s); expected path: the morning update")
        wanted, label = morning, "morning update"
        if pre and not morning:
            problems.append("a draft existed but the plan came from the 09:21 fallback: the morning update failed")
    else:
        print(f"no draft for {today}: expected path: the 09:21 fallback plan")
        wanted, label = pre, "09:21 fallback plan"
    if not wanted:
        problems.append(f"no {label} today")
    else:
        written = datetime.fromisoformat(wanted[0]["at"]).astimezone(NY)
        print(f"{label} written at {written:%H:%M:%S} ET (must be before {limit}); "
              f"live branches {wanted[0].get('live_branches') or '-'}; "
              f"price source {wanted[0].get('branch_sources') or '-'}; "
              f"unknown (nothing armed on them) {wanted[0].get('branch_unknown') or 'none'}")
        if f"{written:%H:%M}" >= limit:
            problems.append(f"the {label} was written at {written:%H:%M:%S} ET, not before {limit}")
    origins = {}
    for a in armed:
        origin = (a.get("trigger") or {}).get("origin") or "?"
        origins[origin] = origins.get(origin, 0) + 1
    print(f"armed by origin: {origins or 'none'}")
if problems:
    print("PROBLEM: " + "; ".join(problems))
    sys.exit(1)
print(f"OK: {len(passes)} plan pass(es), {len(armed)} armed, {len(refused)} refused")
