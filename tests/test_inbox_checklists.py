"""The Inbox's checklists (human request 2026-12-21): the Saturday restart as
steps to tick on the phone. Planned work, never red and never counted; the
commands under Details; done by the server's own state."""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

import yaml

from dashboard import checklists, feed as feed_mod, inbox, plain
from test_inbox import _feed, _Src

BEFORE = datetime(2026, 12, 20, 15, 0, tzinfo=timezone.utc)     # Sunday, the day before it shows
SHOWING = datetime(2027, 1, 2, 14, 0, tzinfo=timezone.utc)      # Saturday 09:00 ET, the planned day


def _real() -> list[dict]:
    return checklists.load(yaml.safe_load(feed_mod.CHECKLISTS.read_text(encoding="utf-8")))


def _feed_with(host: dict, now: datetime) -> dict:
    return {**_feed(), "written_at": now.isoformat(), "checklists": _real(), "host": host}


PENDING = {"reboot_required": True, "booted_at": "2026-08-19T17:42:00+00:00"}


def test_the_restart_checklist_reads_plainly_and_keeps_its_commands_under_details():
    [restart] = _real()
    assert len(restart["steps"]) == 8 and restart["day"] == "2027-01-02"
    html = checklists.card_html(restart, None, SHOWING)
    assert plain.code_speak(html) == [], plain.code_speak(html)
    assert html.count('type="checkbox"') == 8 and "<form" not in html
    shown = plain.visible_text(html)
    assert "ssh " not in shown and "apt-get" not in shown        # every command is behind Details
    assert html.count('<pre class="cmd">') == 6 and "systemctl reboot" in html


def test_it_shows_from_its_first_day_until_done_then_two_days_more():
    assert checklists.shown(_feed_with(PENDING, BEFORE), BEFORE) == []
    [(_, done)] = checklists.shown(_feed_with(PENDING, SHOWING), SHOWING)
    assert done is None
    later = SHOWING + timedelta(days=5)                         # not done yet: it stays after the day
    assert len(checklists.shown(_feed_with(PENDING, later), later)) == 1
    restarted = {"reboot_required": False, "booted_at": "2027-01-02T15:10:00+00:00"}
    [(restart, done)] = checklists.shown(_feed_with(restarted, SHOWING + timedelta(hours=3)),
                                         SHOWING + timedelta(hours=3))
    assert done is not None
    html = checklists.card_html(restart, done, SHOWING + timedelta(hours=3))
    assert "Done:" in html and "no update is waiting" in html and plain.code_speak(html) == []
    gone = datetime(2027, 1, 5, 16, 0, tzinfo=timezone.utc)
    assert checklists.shown(_feed_with(restarted, gone), gone) == []


def test_a_restart_before_the_day_or_a_pending_flag_is_not_done():
    [restart] = _real()
    assert checklists.done_at(restart, {"reboot_required": False, "booted_at": "2027-01-01T12:00:00+00:00"}) is None
    assert checklists.done_at(restart, {"reboot_required": True, "booted_at": "2027-01-02T15:00:00+00:00"}) is None
    assert checklists.done_at(restart, {"reboot_required": False, "booted_at": None}) is None


def test_planned_work_is_on_the_inbox_but_never_counted_as_needing_you():
    plain_inbox = inbox.page(_Src(_feed()), {}, SHOWING)
    with_list = inbox.page(_Src(_feed_with(PENDING, SHOWING)), {}, SHOWING)
    assert "Planned" in with_list and "Planned" not in plain_inbox
    badge = re.compile(r'class="badge"[^>]*>(\d+)<')
    assert badge.findall(with_list) == badge.findall(plain_inbox)
    assert plain.code_speak(with_list) == [], plain.code_speak(with_list)


def test_the_feed_reads_the_servers_own_state(tmp_path):
    uptime = tmp_path / "uptime"
    uptime.write_text("3600.50 1000.00\n", encoding="utf-8")
    now = datetime(2026, 12, 26, 16, 0, tzinfo=timezone.utc)
    host = feed_mod.host_state(now, flag=tmp_path / "reboot-required", uptime=uptime)
    assert host == {"reboot_required": False, "booted_at": "2026-12-26T14:59:59+00:00"}
    (tmp_path / "reboot-required").write_text("*** System restart required ***\n", encoding="utf-8")
    assert feed_mod.host_state(now, flag=tmp_path / "reboot-required", uptime=tmp_path / "none")["reboot_required"]
