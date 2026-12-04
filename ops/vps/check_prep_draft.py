"""One-shot check (2026-12-04 18:50 ET): the overnight prep cycle's first
evening pass wrote Monday's draft (human ruling 2026-12-04). Read-only;
exit 1 (an #urgent card) when the draft is missing or empty-handed."""
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
import datasafety  # noqa: E402,F401 - the data guard: this script reads only

session = sys.argv[1] if len(sys.argv) > 1 else "2026-12-07"
base = Path.home() / "Agentic" / "data-lab" / "ai-prep"
path = base / f"draft-{session}.json"
if not path.exists():
    print(f"PROBLEM: no draft for {session} in {base} (files: {sorted(p.name for p in base.glob('*'))[:10]})")
    sys.exit(1)
draft = json.loads(path.read_text(encoding="utf-8"))
outlook = draft.get("outlook") or {}
print(f"draft for {session} written {draft.get('written_at', '?')[:19]} UTC by {draft.get('model')}; "
      f"${float(draft.get('cost_usd') or 0):.2f}, {draft.get('searches')} search(es)")
print(f"outlook {outlook.get('trend')}/{outlook.get('risk')}: {str(outlook.get('reasoning'))[:200]}")
print("releases: " + "; ".join(f"{e.get('time_et')} {e.get('event')}" for e in draft.get("economic_calendar") or []))
for s in draft.get("scenarios") or []:
    print(f"  {s['id']} {s['symbol']} {s['branch']}: {s['instrument']} {s['setup']}"
          + (f" at {s['level']}" if s.get("level") else "") + f" stop {s['stop_pct']}% target {s['target_pct']}%")
for r in draft.get("refused") or []:
    print(f"  refused {r.get('id')}: {r.get('reason')}")
if not draft.get("reported"):
    print("PROBLEM: the evening pass returned no structured draft")
    sys.exit(1)
print(f"OK: {len(draft.get('scenarios') or [])} scenario(s), {len(draft.get('refused') or [])} refused")
