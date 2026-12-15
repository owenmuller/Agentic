"""The investigator's reports, read-only for the dashboard (step 6a; human
rulings 2026-12-10, items 7-13).

The investigator (``ops/investigator/investigate.py``, its own Unix user and
its own API key) reads logs, the journal and the code, and writes ONE JSON
report a diagnosis into ``REPORTS``. It changes nothing. The web reads the
reports here and shows each under its red Inbox item; an Inbox item with
no report gets an "Investigate" link, a report gets "Reply". Both are
low-risk actions through the action queue (the fixer re-checks them and
hands them to the investigator's request folder).

An incident's key names one red Inbox item for one day:
``<kind>:<name>:<YYYY-MM-DD>``, where kind is unit, gap, urgent, kill or
action, and the date is the item's own (a card's ET date, or today's).
Stdlib only: the investigator imports this module from the deployed tree.
"""
from __future__ import annotations

import hashlib
import json
import re
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Iterable, Optional

REPORTS = Path("/var/lib/agentic-investigator/reports")
KINDS = ("unit", "gap", "urgent", "kill", "action")
#: investigated without being asked (the others only by the human's button)
AUTO_KINDS = ("unit", "gap", "urgent")
KEY_RE = re.compile(r"^(unit|gap|urgent|kill|action):[a-z0-9@._-]{1,80}:\d{4}-\d{2}-\d{2}$")
ID_RE = re.compile(r"^[0-9a-f]{32}$")
#: a reply (or an optional note on "Investigate"), in characters
NOTE_MIN, NOTE_MAX = 3, 600
#: a request the investigator has not answered within this long is no longer "investigating"
PENDING_HOURS = 2


def slug(text: str) -> str:
    out = re.sub(r"[^a-z0-9@._-]+", "-", str(text).lower()).strip("-")
    return (out or "x")[:80]


def key(kind: str, name: str, day: date) -> str:
    if kind not in KINDS:
        raise ValueError(f"not an incident kind: {kind}")
    return f"{kind}:{slug(name)}:{day.isoformat()}"


def title_key(kind: str, title: str, day: date) -> str:
    """A key for an item named by free text (an #urgent card's title)."""
    return key(kind, hashlib.sha1(str(title).encode("utf-8")).hexdigest()[:12], day)


def note_ok(text: str, required: bool) -> bool:
    """A reply is required (3-600 printable characters, newlines allowed); a
    note on "Investigate" may be empty."""
    t = (text or "").strip()
    if not t:
        return not required
    return NOTE_MIN <= len(t) <= NOTE_MAX and all(c.isprintable() or c in "\n\r\t" for c in t)


def _at(stamp: object) -> Optional[datetime]:
    try:
        out = datetime.fromisoformat(str(stamp))
    except ValueError:
        return None
    return out if out.tzinfo else out.replace(tzinfo=timezone.utc)


def read_reports(folder: Optional[Path] = None, days: int = 14, now: Optional[datetime] = None) -> list[dict]:
    """Reports finished in the last ``days``, newest first (an unreadable
    folder: none yet)."""
    since = (now or datetime.now(timezone.utc)) - timedelta(days=days)
    out = []
    try:
        paths = sorted((folder or REPORTS).glob("*.json"))
    except OSError:
        return []
    for path in paths:
        if not ID_RE.match(path.stem):
            continue
        try:
            report = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            continue
        if not isinstance(report, dict) or report.get("id") != path.stem:
            continue
        at = _at(report.get("finished_at"))
        if at is None or at < since:
            continue
        out.append(report)
    out.sort(key=lambda r: str(r.get("finished_at")), reverse=True)
    return out


def read_report(report_id: str, folder: Optional[Path] = None) -> Optional[dict]:
    if not ID_RE.match(report_id or ""):
        return None
    try:
        report = json.loads(((folder or REPORTS) / f"{report_id}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return report if isinstance(report, dict) and report.get("id") == report_id else None


def latest(reports: Iterable[dict]) -> dict[str, dict]:
    """incident key -> its newest report (``reports`` newest first)."""
    out: dict[str, dict] = {}
    for r in reports:
        out.setdefault(str(r.get("incident", "")), r)
    return out


def pending(audit: Iterable, reports: Iterable[dict], now: datetime) -> set[str]:
    """Incident keys with an Investigate or Reply request the fixer passed on
    (audit outcome ``sent``) in the last PENDING_HOURS and no report for it yet."""
    answered = {str(r.get("request_id", "")) for r in reports}
    since = now - timedelta(hours=PENDING_HOURS)
    out = set()
    for a in audit:
        if getattr(a, "action", "") in ("investigate", "reply") and getattr(a, "outcome", "") == "sent":
            at = _at(getattr(a, "at", ""))
            if at is not None and at > since and getattr(a, "id", "") not in answered:
                out.add(str(getattr(a, "target", "")))
    return out


# -- proposed fixes (step 6b): ``<report id>.fix.json`` beside each report --------------------------

def read_fix(report_id: str, folder: Optional[Path] = None) -> Optional[dict]:
    """The fix the investigator proposed after a report, or None."""
    if not ID_RE.match(report_id or ""):
        return None
    try:
        fix = json.loads(((folder or REPORTS) / f"{report_id}.fix.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return fix if isinstance(fix, dict) and fix.get("report_id") == report_id else None


_FIX_STATUS = {
    "declined": "no fix proposed: the investigator judged it not a code change",
    "no_change": "no fix: the attempt changed no file",
    "refused": "no fix: the attempt was refused by the checks",
    "failed": "no fix: the attempt failed",
    "over_budget": "no fix: the day's spending cap was reached",
}


def suite_text(suite: Optional[dict]) -> str:
    """The test suite's state in plain words."""
    s = suite or {}
    status = s.get("status")
    if status == "waiting":
        return "the tests wait for the test window (16:30-08:00 ET, or a weekend)"
    if status == "running":
        return "the tests are running (about 6 minutes)"
    if status == "passed":
        return f"the tests passed ({s.get('tests')} tests, {s.get('skipped') or 0} skipped)"
    if status == "failed":
        return f"the tests FAILED ({(s.get('failures') or 0) + (s.get('errors') or 0)} of {s.get('tests')})"
    if status == "did_not_finish":
        return "the tests did not finish"
    if status == "could_not_start":
        return "the tests could not start"
    return "the tests could not run"


def deploy_window(now: datetime) -> bool:
    """The deploy window (design 2.3; equal to the fixer's and the
    investigator's, tested): weekdays 16:30-08:00 ET, any time at a weekend,
    never within an hour of the open."""
    from zoneinfo import ZoneInfo

    et = now.astimezone(ZoneInfo("America/New_York"))
    if et.weekday() >= 5:
        return True
    return (et.hour, et.minute) >= (16, 30) or et.hour < 8


def deploy_problem(fix: Optional[dict], commit: Optional[str] = None) -> Optional[str]:
    """Why this fix cannot be deployed from the phone, or None (step 6c).
    The web asks before it offers the button; the executor checks it all
    again from git and the suite's own result when it acts."""
    if not fix:
        return "There is no proposed fix with this id."
    if fix.get("status") != "proposed":
        return "Nothing to deploy: " + _FIX_STATUS.get(str(fix.get("status")), "no fix was proposed") + "."
    if commit is not None and commit != fix.get("commit"):
        return "The fix has a newer commit since this link was made: open its report again."
    if (fix.get("suite") or {}).get("status") != "passed":
        return f"Only a fix whose tests passed can be deployed: {suite_text(fix.get('suite'))}."
    if fix.get("laptop_review"):
        return f"Review on the laptop: it changes {', '.join(fix['laptop_review'][:6])}."
    if fix.get("golden_pending"):
        return (f"It needs a golden replay before it ships (it touches {', '.join(fix['golden_pending'][:6])}): "
                "review on the laptop.")
    return None


def fix_line(fix: Optional[dict]) -> str:
    """One short line for the Inbox and the list: what became of the fix."""
    if not fix:
        return ""
    if fix.get("status") == "proposed":
        return f"fix proposed, {suite_text(fix.get('suite'))}"
    return _FIX_STATUS.get(str(fix.get("status")), "no fix")
