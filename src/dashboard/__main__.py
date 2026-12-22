"""python -m dashboard serve [--unix /run/dashboard/web.sock | --host 127.0.0.1 --port 8050] [--root DIR] [--feed FILE]
python -m dashboard feed [--dir DIR]
python -m dashboard rewrite --dir SCRATCH_DIR [--limit N]
python -m dashboard rewrite-golden [--runs 3] [--file config/golden/dashboard_rewrite.yaml]

``serve`` is the read-only web process (its own user and unit, no keys);
``feed`` writes the feed file (the agentic account's user timer).
``rewrite`` is the plain-English rewrite's live round trip: the feed's own
path (``feed.rewrite_section``) on up to N owed texts, written into a scratch
directory, never the feed's. ``rewrite-golden`` replays the golden texts on
the production client and model and grades each rewrite with code's check."""
from __future__ import annotations

import sys
from pathlib import Path

import dashboard  # noqa: F401 - installs the data guard first


def _arg(args: list[str], name: str, default: str) -> str:
    return args[args.index(name) + 1] if name in args else default


def main(argv: list[str]) -> int:
    if not argv or argv[0] not in ("serve", "feed", "rewrite", "rewrite-golden"):
        print(__doc__)
        return 2
    args = argv[1:]
    if argv[0] == "serve":
        from dashboard import web

        root = Path(_arg(args, "--root", str(Path(__file__).resolve().parents[2])))
        feed = Path(_arg(args, "--feed", str(Path.home() / "dashboard-feed" / "feed.json")))
        web.serve(root, feed, _arg(args, "--host", "127.0.0.1"), int(_arg(args, "--port", "8050")),
                  unix=_arg(args, "--unix", "") or None)
        return 0
    import datahealth
    from execution.alerts import data_sink
    from execution.environment import load_environment

    from dashboard import feed

    load_environment()
    if argv[0] == "rewrite":
        return _rewrite(args, feed)
    if argv[0] == "rewrite-golden":
        return _golden(args)
    directory = Path(_arg(args, "--dir", str(feed.feed_dir())))
    # the feed's own data cards in its own ledger (human ruling 2026-12-21);
    # the dashboard reads the ledger of the feed of record only
    datahealth.set_sink(data_sink("Dashboard feed", status_path=directory / "alerts_status.json"))
    path = feed.run(directory)
    print(f"feed written: {path}")
    return 0


def _rewrite(args: list[str], feed) -> int:
    """The live round trip: the feed's own rewrite path into a scratch directory."""
    import json
    from datetime import datetime, timezone

    if "--dir" not in args:
        print("--dir SCRATCH_DIR is required (never the feed's own directory)")
        return 2
    directory = Path(_arg(args, "--dir", ""))
    if directory.resolve() == feed.feed_dir().resolve():
        print("refused: the round trip never writes the feed's own directory")
        return 2
    try:
        record = json.loads((feed.feed_dir() / feed.FEED_NAME).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        record = {}
    print(f"rewrite round trip: module {feed.__file__}; into {directory}")
    snapshot: dict = {"learning": record.get("learning") or {}}
    feed.rewrite_section(snapshot, directory, datetime.now(timezone.utc), enabled=True,
                         limit=int(_arg(args, "--limit", "3")))
    print(json.dumps(snapshot["rewrites"], sort_keys=True))
    from dashboard import rewrite

    for k, entry in rewrite.read_cache(directory / rewrite.CACHE_NAME).items():
        last = entry["rows"][-1]
        print(f"- {k}: {'OK' if last.get('ok') else 'FAILED ' + '; '.join(last.get('problems') or [])}\n"
              f"  {last.get('plain') or last.get('tried')}")
    return 0


def _golden(args: list[str]) -> int:
    """Each golden text ``--runs`` times on the production client and model; a
    run passes when its rewrite parses and code's check finds nothing; a case
    passes on a majority of its runs, and the replay when every case does."""
    import yaml

    from dashboard import feed, plain, rewrite

    runs = int(_arg(args, "--runs", "3"))
    path = Path(_arg(args, "--file", str(Path(__file__).resolve().parents[2] / "config" / "golden"
                                          / "dashboard_rewrite.yaml")))
    call = feed._rewrite_call()
    cases = yaml.safe_load(path.read_text(encoding="utf-8"))["cases"]
    print(f"rewrite golden: {path} on {rewrite.MODEL}, {runs} run(s) a case; module {rewrite.__file__}")
    failed, spend = [], 0.0
    for c in cases:
        good = 0
        for _ in range(runs):
            result = call(rewrite.SYSTEM, rewrite.user_prompt(c["field"], c["text"], c["symbol"],
                                                              plain.name(c["symbol"])), rewrite.tool())
            spend += float(getattr(result, "est_cost_usd", None) or 0)
            out = rewrite.parse(getattr(result, "structured", None))
            wrong = rewrite.problems(c["text"], out, c["symbol"])
            for word in c.get("never") or []:
                if out and word.lower() in out.lower():
                    wrong.append(f"says {word!r}")
            good += not wrong
            print(f"  {c['id']}: {'ok' if not wrong else 'FAIL ' + '; '.join(wrong)}\n    {out}")
        if good * 2 <= runs:
            failed.append(c["id"])
        print(f"{c['id']}: {good}/{runs}")
    print(f"rewrite golden: {len(cases) - len(failed)}/{len(cases)} cases passed; ${spend:.4f}"
          + (f"; failed: {', '.join(failed)}" if failed else ""))
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
