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
if not passes or faults:
    print("PROBLEM: " + ("no plan pass today" if not passes else f"{len(faults)} fault(s)"))
    sys.exit(1)
print(f"OK: {len(passes)} plan pass(es), {len(armed)} armed, {len(refused)} refused")
