"""python -m dashboard serve [--unix /run/dashboard/web.sock | --host 127.0.0.1 --port 8050] [--root DIR] [--feed FILE]
python -m dashboard feed [--dir DIR]

``serve`` is the read-only web process (its own user and unit, no keys);
``feed`` writes the feed file (the agentic account's user timer)."""
from __future__ import annotations

import sys
from pathlib import Path

import dashboard  # noqa: F401 - installs the data guard first


def _arg(args: list[str], name: str, default: str) -> str:
    return args[args.index(name) + 1] if name in args else default


def main(argv: list[str]) -> int:
    if not argv or argv[0] not in ("serve", "feed"):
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
    datahealth.set_sink(data_sink("Dashboard feed"))
    directory = Path(_arg(args, "--dir", str(feed.feed_dir())))
    path = feed.run(directory)
    print(f"feed written: {path}")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
