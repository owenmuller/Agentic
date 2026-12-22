"""Checklists on the Inbox (human request 2026-12-21): a planned job, such as
the Saturday server restart, as steps to tick on the phone while running the
commands on the laptop.

The feed reads ``config/inbox_checklists.yaml`` and the server's own state
(``host``: is a restart pending, when it last started) and carries both; this
module only renders. A checklist is never red and never in the Inbox count: it
is planned work, not a fault. The ticks are the browser's own (checkboxes in no
form): nothing is sent, nothing is saved, so the read-only rule holds.

Shown from its ``from`` day (ET) until it is done. Done ``reboot`` means no
restart is pending and the server started on or after the planned day; once
done it says so for ``DONE_SHOWN``, then disappears."""
from __future__ import annotations

from datetime import date, datetime, time, timedelta
from typing import Any, Optional

from dashboard import plain, shell, views

DONE_SHOWN = timedelta(days=2)
DONE_KINDS = ("reboot", "")


def load(raw: Any) -> list[dict]:
    """The YAML's checklists as plain dicts (dates as ISO strings); a malformed
    entry raises, so the feed's section fails loudly instead of hiding it."""
    out = []
    for entry in raw or []:
        if not isinstance(entry, dict):
            raise ValueError("a checklist must be a mapping")
        steps = entry.get("steps") or []
        if not steps or not all(isinstance(s, dict) and str(s.get("do") or "").strip() for s in steps):
            raise ValueError(f"checklist {entry.get('id')!r}: every step needs 'do'")
        done = str(entry.get("done") or "")
        if done not in DONE_KINDS:
            raise ValueError(f"checklist {entry.get('id')!r}: done must be one of {DONE_KINDS}")
        out.append({"id": str(entry["id"]), "title": str(entry["title"]), "about": str(entry.get("about") or ""),
                    "from": _iso(entry["from"]), "day": _iso(entry["day"]), "done": done,
                    "steps": [{"do": str(s["do"]).strip(), "command": str(s.get("command") or "").strip(),
                               "expect": str(s.get("expect") or "").strip()} for s in steps]})
    return out


def _iso(value: Any) -> str:
    return value.isoformat() if isinstance(value, date) else date.fromisoformat(str(value)).isoformat()


def done_at(checklist: dict, host: Optional[dict]) -> Optional[datetime]:
    """When the job finished, by the server's own state; None while it is not."""
    if checklist.get("done") != "reboot" or not host or host.get("reboot_required") is not False:
        return None
    try:
        booted = datetime.fromisoformat(str(host.get("booted_at")))
    except ValueError:
        return None
    start = datetime.combine(date.fromisoformat(checklist["day"]), time(0), views.NY)
    return booted if booted >= start else None


def shown(feed: dict, now: datetime) -> list[tuple[dict, Optional[datetime]]]:
    today = now.astimezone(views.NY).date()
    out = []
    for checklist in feed.get("checklists") or []:
        if date.fromisoformat(checklist["from"]) > today:
            continue
        done = done_at(checklist, feed.get("host"))
        if done is not None and now - done > DONE_SHOWN:
            continue
        out.append((checklist, done))
    return out


def card_html(checklist: dict, done: Optional[datetime], now: datetime) -> str:
    if done is not None:
        return (f'<div class="card ic"><div class="ic-top"><span class="ic-dot good"></span>'
                f'<b>Done: {shell.e(checklist["title"])}</b></div>'
                f"<p>The server restarted {shell.e(_lower(plain.when(done, now)))} and no update is waiting. "
                "Nothing more to do here.</p></div>")
    steps = []
    for n, step in enumerate(checklist["steps"], 1):
        detail = ""
        if step["command"] or step["expect"]:
            detail = ('<details class="details"><summary>Details</summary><div class="det">'
                      + (f'<pre class="cmd">{shell.e(step["command"])}</pre>' if step["command"] else "")
                      + (f'<p>Expect: {shell.e(step["expect"])}</p>' if step["expect"] else "")
                      + "</div></details>")
        steps.append(f'<li><label><input type="checkbox" aria-label="Step {n} done"> '
                     f'{shell.e(step["do"])}</label>{detail}</li>')
    return (f'<div class="card ic"><div class="ic-top"><span class="ic-dot"></span>'
            f'<b>{shell.e(checklist["title"])}</b></div>'
            + (f'<p>{shell.e(checklist["about"])}</p>' if checklist["about"] else "")
            + f'<ol class="steps">{"".join(steps)}</ol></div>')


def section(feed: dict, now: datetime) -> str:
    cards = [card_html(c, done, now) for c, done in shown(feed, now)]
    return shell.section("Planned", "".join(cards), "inbox_planned") if cards else ""


def _lower(text: str) -> str:
    return text[:1].lower() + text[1:]
