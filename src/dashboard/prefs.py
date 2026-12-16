"""Settings (DASHBOARD OVERHAUL, stage 5; the More mockup approved 2026-12-15:
"Default account, chart range, appearance").

The choices live in ONE cookie in the person's own browser. The server reads
it on every page and writes nothing: no file, no queue, no command (the
2026-12-09 read-only rule holds; a cookie is the browser's, like the action
preview's session cookie). Nothing here reaches trading, a prompt or a
decision: it picks which account Today opens on, how far back its chart
reaches, and light or dark.

The cookie's value is three whitelisted words, ``live.1d.auto``; anything
else reads as the defaults. It is set only by a GET of ``/settings`` with a
whitelisted choice (``acct``, ``range`` or ``look``), Secure, HttpOnly and
SameSite=Strict, for a year.
"""
from __future__ import annotations

import re
from dataclasses import dataclass

COOKIE = "prefs"
ACCOUNTS = (("live", "Live account"), ("ai", "AI trader"), ("all", "All accounts"))
RANGES = (("1d", "Today"), ("1w", "Past week"), ("1m", "Past month"), ("3m", "Past 3 months"),
          ("all", "Since it started"))
LOOKS = (("auto", "Automatic (follows your phone)"), ("light", "Light"), ("dark", "Dark"))
MAX_AGE = 365 * 24 * 3600
_VALUE = re.compile(r"^(live|ai|all)\.(1d|1w|1m|3m|all)\.(auto|light|dark)$")
_HTML = '<html lang="en">'


@dataclass(frozen=True)
class Prefs:
    acct: str = "live"
    rng: str = "1d"
    look: str = "auto"

    def value(self) -> str:
        return f"{self.acct}.{self.rng}.{self.look}"


def parse(raw: str) -> Prefs:
    m = _VALUE.match(raw or "")
    return Prefs(*m.groups()) if m else Prefs()


def choose(prefs: Prefs, q: dict) -> Prefs:
    """``prefs`` with the choice a ``/settings`` link carries (each name
    checked against its own list; the query is already whitelisted)."""
    out = prefs
    if q.get("acct") in dict(ACCOUNTS):
        out = Prefs(q["acct"], out.rng, out.look)
    if q.get("range") in dict(RANGES):
        out = Prefs(out.acct, q["range"], out.look)
    if q.get("look") in dict(LOOKS):
        out = Prefs(out.acct, out.rng, q["look"])
    return out


def cookie(prefs: Prefs) -> str:
    return f"{COOKIE}={prefs.value()}; Path=/; Secure; HttpOnly; SameSite=Strict; Max-Age={MAX_AGE}"


def apply_look(html: str, look: str) -> str:
    """A forced light or dark look on a whole page (``shell.with_looks``);
    automatic leaves the page as served."""
    if look not in ("light", "dark"):
        return html
    return re.sub(re.escape(_HTML), f'<html lang="en" data-look="{look}">', html, count=1)
