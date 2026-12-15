"""Pin the dashboard's owner (step 5a, human rulings 2026-12-10 items 8-9).

Run as root by the human, once:

    python3 -I /home/agentic/Agentic/ops/dashboard/pin_owner.py

The owner is the Tailscale user this server is signed in as (the same user
as the owner's phone). The login is written to ``/etc/agentic-dashboard/owner``
(root, 0644): the web reads it to decide who may act, and the fixer will read
it to re-check every request. It never goes into git. A tagged server has no
user and is refused; an existing, different owner is never replaced (remove
the file by hand to change it). Stdlib only.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

OWNER = Path("/etc/agentic-dashboard/owner")


def owner_login(status: dict) -> str:
    me = status.get("Self") or {}
    if me.get("Tags"):
        raise SystemExit("refused: this server is a tagged device, so it has no owner to pin")
    user = (status.get("User") or {}).get(str(me.get("UserID")), {})
    login = (user.get("LoginName") or "").strip()
    if not login or "@" not in login:
        raise SystemExit("refused: tailscale status names no login for this server's user")
    return login


def main() -> int:
    if os.geteuid() != 0:
        raise SystemExit("refused: run as root")
    done = subprocess.run(["tailscale", "status", "--json"], capture_output=True, text=True, timeout=30)
    if done.returncode != 0:
        raise SystemExit(f"refused: tailscale status failed: {done.stderr.strip()[:200]}")
    login = owner_login(json.loads(done.stdout))
    if OWNER.exists():
        current = OWNER.read_text(encoding="utf-8").strip()
        if current == login:
            print(f"owner already pinned: {login}")
            return 0
        raise SystemExit(f"refused: a different owner is pinned ({current}); remove {OWNER} by hand to change it")
    OWNER.parent.mkdir(mode=0o755, exist_ok=True)
    tmp = OWNER.with_suffix(".tmp")
    tmp.write_text(login + "\n", encoding="utf-8")
    os.chmod(tmp, 0o644)
    tmp.replace(OWNER)
    print(f"owner pinned: {login}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
