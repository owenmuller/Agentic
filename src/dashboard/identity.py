"""Who is asking: the Tailscale identity the web sees (human rulings
2026-12-10, items 8-9; step 5a).

``tailscale serve`` adds ``Tailscale-User-Login`` and ``Tailscale-User-Name``
to each request from a signed-in device (a tagged device carries none). The
web trusts them only when the request reached it over its Unix socket, which
only ``tailscaled`` (root) and the ``dashboard`` user can open. Over the
localhost port any process on the droplet could write the same headers.

Before a button is built, a header the CLIENT sends must be shown stripped
by ``tailscale serve`` (item 8): ``/whoami`` shows every value the web
received, so a forged header sent from the phone either never arrives (one
value, the owner's) or shows itself (two values, or a stranger's).

The owner's login is pinned on the server by the human, in
``/etc/agentic-dashboard/owner`` (``ops/dashboard/pin_owner.py``), never in
git. Pure and read-only: nothing here writes.
"""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Optional

LOGIN_HEADER = "Tailscale-User-Login"
NAME_HEADER = "Tailscale-User-Name"
OWNER_FILE = Path("/etc/agentic-dashboard/owner")
SOCKET, PORT = "socket", "port"


def read_owner(path: Path = OWNER_FILE) -> Optional[str]:
    """The pinned owner's login, or None when the file is missing or empty."""
    try:
        text = path.read_text(encoding="utf-8").strip()
    except OSError:
        return None
    return text or None


@dataclass(frozen=True)
class Identity:
    transport: str                 # SOCKET or PORT
    logins: tuple[str, ...]        # every Tailscale-User-Login value received
    names: tuple[str, ...]         # every Tailscale-User-Name value received
    owner: Optional[str]           # the pinned login

    def check(self) -> tuple[bool, str]:
        """(is this the owner through Tailscale, why) - the gate every
        action will pass (5b); the reasons are plain sentences for the page."""
        if self.transport != SOCKET:
            return False, ("This request came over the localhost port, where any process on the server can "
                           "write these headers. Not trusted.")
        if not self.logins:
            return False, ("This request carries no Tailscale login: it did not come from a signed-in device "
                           "through Tailscale (a tagged device carries none).")
        if len(self.logins) > 1:
            return False, (f"This request carries {len(self.logins)} login headers: a header the client sent got "
                           "through beside Tailscale's own. The forged-header test FAILS.")
        if not self.owner:
            return False, "The owner's login is not pinned on the server (/etc/agentic-dashboard/owner)."
        if self.logins[0] != self.owner:
            return False, "This request is signed in as someone other than the pinned owner."
        return True, "This request is the pinned owner's, through Tailscale."
