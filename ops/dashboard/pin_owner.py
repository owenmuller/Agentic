"""Pin the dashboard's owner and address (steps 5a-5b, human rulings
2026-12-10, items 8-9).

Run as root by the human:

    python3 -I /home/agentic/Agentic/ops/dashboard/pin_owner.py

The owner is the Tailscale user this server is signed in as (the same user
as the owner's phone). The login is written to ``/etc/agentic-dashboard/owner``
and the dashboard's own address (``https://`` + this server's MagicDNS name)
to ``/etc/agentic-dashboard/origin`` (root, 0644): the web reads them to
decide who may act and from which page, and the fixer re-checks the owner.
Neither goes into git. A tagged server has no user and is refused; an
existing, different value is never replaced (remove the file by hand to
change it). Run again, it adds what is missing and changes nothing else.
Stdlib only.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

OWNER = Path("/etc/agentic-dashboard/owner")
ORIGIN = Path("/etc/agentic-dashboard/origin")


def owner_login(status: dict) -> str:
    me = status.get("Self") or {}
    if me.get("Tags"):
        raise SystemExit("refused: this server is a tagged device, so it has no owner to pin")
    user = (status.get("User") or {}).get(str(me.get("UserID")), {})
    login = (user.get("LoginName") or "").strip()
    if not login or "@" not in login:
        raise SystemExit("refused: tailscale status names no login for this server's user")
    return login


def origin_of(status: dict) -> str:
    name = str((status.get("Self") or {}).get("DNSName") or "").strip().rstrip(".")
    if not name.endswith(".ts.net") or "/" in name or " " in name:
        raise SystemExit("refused: tailscale status names no MagicDNS address for this server")
    return f"https://{name}"


def pin(path: Path, value: str, what: str) -> None:
    if path.exists():
        current = path.read_text(encoding="utf-8").strip()
        if current == value:
            print(f"{what} already pinned: {value}")
            return
        raise SystemExit(f"refused: a different {what} is pinned ({current}); remove {path} by hand to change it")
    path.parent.mkdir(mode=0o755, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(value + "\n", encoding="utf-8")
    os.chmod(tmp, 0o644)
    tmp.replace(path)
    print(f"{what} pinned: {value}")


def main() -> int:
    if os.geteuid() != 0:
        raise SystemExit("refused: run as root")
    done = subprocess.run(["tailscale", "status", "--json"], capture_output=True, text=True, timeout=30)
    if done.returncode != 0:
        raise SystemExit(f"refused: tailscale status failed: {done.stderr.strip()[:200]}")
    status = json.loads(done.stdout)
    pin(OWNER, owner_login(status), "owner")
    pin(ORIGIN, origin_of(status), "address")
    return 0


if __name__ == "__main__":
    sys.exit(main())
