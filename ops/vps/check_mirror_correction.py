"""One-shot check (2026-12-03 09:40 ET): the live mirror's flow correction ran
at its session start and both kill switches measure from corrected figures.
Read-only; exit 1 (an #urgent card) on any mismatch."""
import json
import sys
from decimal import Decimal
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "src"))
import datasafety  # noqa: E402,F401 - the data guard: this script reads only

base = Path.home() / "Agentic" / "data-lab" / "live-mirror"
events = [json.loads(line) for line in (base / "ledger.jsonl").read_text(encoding="utf-8").splitlines() if line]
state = json.loads((base / "state.json").read_text(encoding="utf-8"))
fix = [e for e in events if e.get("event") == "ledger_correction" and e.get("corrects") == "cash_flow"]
problems = []
if len(fix) != 1:
    problems.append(f"{len(fix)} cash-flow correction rows (expected 1)")
else:
    f = fix[0]
    print(f"correction at {f['at']}: starting equity {f.get('starting_equity_before')} -> {f.get('starting_equity_after')}; "
          f"net flows {f.get('net_flows_before')} -> {f.get('net_flows_after')}; peak {f.get('high_water_mark_before')} -> "
          f"{f.get('high_water_mark_after')}; trips: starting-equity {f.get('starting_equity_trip')}, peak "
          f"{f.get('peak_trip')}; highest session equity {f.get('highest_recorded_session_equity')}")
    for key, want in (("starting_equity_after", "1050"), ("high_water_mark_after", "1050"),
                      ("starting_equity_trip", "924"), ("peak_trip", "924")):
        if f.get(key) is None or Decimal(str(f[key])) != Decimal(want):
            problems.append(f"{key} is {f.get(key)}, expected {want}")
engine = state.get("engine", {})
print(f"state: starting equity {engine.get('starting_equity')}, net flows {engine.get('net_flows')}, peak "
      f"{state.get('high_water_mark')}, kill switch tripped {state.get('kill_switch_tripped')}")
if Decimal(str(engine.get("starting_equity") or 0)) != Decimal("1050"):
    problems.append(f"state starting equity {engine.get('starting_equity')}")
if Decimal(str(state.get("high_water_mark") or 0)) != Decimal("1050"):
    problems.append(f"state peak {state.get('high_water_mark')}")
if state.get("kill_switch_tripped"):
    problems.append(f"the kill switch is TRIPPED: {state.get('trip_reason')}")
starts = [e for e in events if e.get("event") == "session_start"]
if starts:
    print(f"last session start {starts[-1]['at']}: equity {starts[-1].get('equity')}")
if problems:
    print("PROBLEMS: " + "; ".join(problems))
    sys.exit(1)
print("OK: both switches measure from 1,050 and trip at 924.00; the account is clear")
