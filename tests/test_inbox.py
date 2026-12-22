"""The Inbox tab (DASHBOARD OVERHAUL stage 4, human request 2026-12-15):
one plain card a red item, with a recommendation and its buttons; a
dismissal clears at once from the fixer's log; an item the investigator
confidently found nothing to do about moves to "Fixed itself" (decision 5),
never a safety stop; "install" is the typed word (decision 3)."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone

import pytest

from dashboard import actions, inbox, investigations, plain
from dashboard import digest as dg
from test_dashboard import DAYS, _get, _no_system_queue, server, site  # noqa: F401 - the shared fixtures

NOW = datetime(2026, 12, 15, 21, 0, tzinfo=timezone.utc)     # 16:00 ET
DAY = "2026-12-15"


def _at(minutes: int) -> str:
    return (NOW - timedelta(minutes=minutes)).isoformat()


def _feed() -> dict:
    return {
        "written_at": NOW.isoformat(), "market_open": False, "errors": [],
        "kill": [{"label": "Live mirror: kill switch", "equity": 990.0, "trip": 924.0, "distance": 0.02,
                  "tripped": False, "halted": False, "span": 0.12},
                 {"label": "AI trader: kill switch", "equity": 98000.0, "trip": 88000.0, "distance": 0.11,
                  "tripped": False, "halted": True}],
        "alerts": [
            {"at": _at(30), "source": "main", "channel": "#reports", "tier": "daily",
             "type": "DATA:form_8k: 8-K index fetch failed (HTTP 504)",
             "title": "Main book: data missing (form_8k), worth a look", "delivered": True, "reason": ""},
            {"at": _at(20), "source": "live-mirror", "channel": "#urgent", "tier": "URGENT", "type": "live-x",
             "title": "Live mirror: bought XLE", "delivered": True, "reason": ""},
            {"at": _at(10), "source": "main", "channel": "#urgent", "tier": "URGENT", "type": "x",
             "title": "agentic-paper.service: Traceback in tick", "delivered": True, "reason": ""}],
        "units": {"system": [{"Id": "agentic-weekly.service", "ActiveState": "failed", "SubState": "failed",
                              "Result": "exit-code"},
                             {"Id": "check-planner-first-plan.service", "ActiveState": "failed", "Result": "exit-code"}],
                  "user": []},
        "actions": [
            {"at": _at(50), "id": "b1e6dc09e77adc980473ad1d77af6d76", "action": "deploy",
             "target": "fix/904263a39616 at 9ed048fedea1", "outcome": "started", "why": "approved",
             "result": {"exit": 2, "last": "refused by the executor: the fix is not one commit on today's main "
                                           "(67999be20c02)"}},
            {"at": _at(40), "id": "8eb394a120ad5228" + "0" * 16, "action": "halt", "target": "ladder",
             "outcome": "refused", "why": "the code was wrong or already used"}],
    }


class _Src:
    def __init__(self, feed):
        self._feed = feed

    def feed(self):
        return self._feed


def _page(feed=None) -> str:
    return inbox.page(_Src(feed or _feed()), {}, NOW)


def test_the_inbox_speaks_no_code():
    html = _page()
    assert plain.code_speak(html) == [], plain.code_speak(html)


def test_the_grey_notes_speak_no_code():
    """The notes the real feed carried on 2026-12-16: a finished install from the phone (two commit ids
    and an ET time), plus a self-repair, a waiting request and a section that failed to load."""
    feed = _feed()
    feed["actions"] = [
        {"at": _at(30), "id": "c" * 32, "action": "deploy", "target": "fix/0b37c83b2c63 at bdb5b720bbac",
         "outcome": "started", "why": "approved", "result": {"exit": 0, "last": "deployed"}},
        {"at": _at(25), "id": "d" * 32, "action": "deploy", "target": "fix/1234567890ab at bdb5b720bbac",
         "outcome": "waiting", "why": "outside the window"}]
    feed["selfheal"] = [{"at": _at(15), "outcome": "fixed", "text": "agentic-weekly.service restarted"}]
    feed["errors"] = ["board_section: KeyError 'x'"]
    feed["github"] = {"behind": 2}
    html = _page(feed)
    assert plain.code_speak(html) == [], plain.code_speak(html)
    assert "Your request to install a fix went through (today 12:30 PM)." in html
    assert "Your request to install a fix is waiting for its time window" in html
    assert "A program that had stopped was restarted and is running again." in html
    assert "Part of the dashboard&#x27;s data failed to load" in html
    # a note with no plain version that reads as code sits under Details, never on the page itself
    odd = inbox._note(dg.Item("unit agentic-x.service at 19:25 ET", "/health"))
    assert "A small note; nothing to do." in odd and plain.code_speak(odd) == []


def test_the_inbox_on_the_fixture_site_speaks_no_code(server):
    status, html = _get(server, "/inbox")
    assert status == 200 and ">Inbox</h1>" in html
    assert plain.code_speak(html) == [], plain.code_speak(html)


def test_one_plain_card_a_kind_with_a_recommendation():
    html = _page()
    for text in ("The company-filings feed missed data", "It failed once", "It retries by itself.",
                 "Nothing, unless it happens again tomorrow.",
                 "An urgent alert from the live account", "Live mirror: bought XLE.",
                 "An urgent alert from the main book",                      # its code-speak title stays in Details
                 "The Friday report stopped", "Approve a restart: it runs once more",
                 "A scheduled check stopped", "a restart for this one is done on the laptop",
                 "Your request to install a fix didn&#x27;t go through", "The reason is under Details.",
                 "A request to pause an account was refused", "The code was wrong or already used.",
                 "The live account is close to its safety stop", "2.0% above the level where it stops buying",
                 "The AI trader is paused by hand", "Resume it on Controls"):
        assert text in html, text
    assert html.count('class="card ic"') == 9 and "9 things to review" in html
    assert html.count("We recommend:") == 9


def test_buttons_are_links_to_the_existing_previews():
    html = _page()
    assert f'href="/action?do=dismiss&amp;incident=gap:main-form_8k:{DAY}"' in html
    assert f'href="/action?do=investigate&amp;incident=gap:main-form_8k:{DAY}"' in html
    assert 'href="/action?do=restart&amp;unit=agentic-weekly.service">Approve a restart' in html
    # a safety stop is never dismissable; its button is Controls
    stop = html.split("The AI trader is paused by hand", 1)[1].split('class="card ic"', 1)[0]
    assert "do=dismiss" not in stop and 'href="/controls">Controls' in stop
    assert "<form" not in html and "method=" not in html.lower()


def test_a_dismissal_in_the_fixers_log_clears_at_once(monkeypatch, tmp_path):
    log = tmp_path / "audit.jsonl"
    log.write_text(json.dumps({"at": _at(1), "id": "f" * 32, "action": "dismiss", "target": f"gap:main-form_8k:{DAY}",
                               "outcome": "dismissed", "why": "dismissed from the Inbox"}) + "\n", encoding="utf-8")
    monkeypatch.setattr(actions, "AUDIT", log)
    html = _page()
    assert "The company-filings feed missed data" not in html.split('class="card fold"', 1)[0]
    assert "You dismissed 1 item" in html
    assert "8 things to review" in html
    # the count the tab bar and Today show is the same number
    assert len(dg.live_status(_feed(), NOW).red) == 8


def _report(folder, incident, *, confidence="high", kind="none", minutes=5, summary="It recovered by itself."):
    folder.mkdir(parents=True, exist_ok=True)
    rid = (incident.encode().hex() + "0" * 32)[:32]
    report = {"id": rid, "incident": incident, "status": "done", "finished_at": _at(minutes), "summary": summary,
              "confidence": confidence, "cause_kind": "data_source", "recommended_fix": {"kind": kind, "detail": ""}}
    (folder / f"{rid}.json").write_text(json.dumps(report), encoding="utf-8")
    return rid


def test_a_confident_no_action_report_moves_the_item_to_fixed_itself(monkeypatch, tmp_path):
    monkeypatch.setattr(investigations, "REPORTS", tmp_path)
    rid = _report(tmp_path, f"gap:main-form_8k:{DAY}")
    html = _page()
    needs = html.split('class="card fold"', 1)[0]
    assert "The company-filings feed missed data" not in needs
    fixed = html.split("Fixed itself", 1)[1]
    assert "The company-filings feed missed data: the investigator found nothing to do." in fixed
    assert f'/investigation?id={rid}' in fixed and "8 things to review" in html


@pytest.mark.parametrize("confidence,kind,minutes", [
    ("medium", "none", 5),      # not sure enough
    ("high", "wait", 5),        # "wait" stays red: the reading that hides less
    ("high", "none", 40),       # written before the newest card: the problem came back
])
def test_anything_less_stays_red_with_the_investigators_word(monkeypatch, tmp_path, confidence, kind, minutes):
    monkeypatch.setattr(investigations, "REPORTS", tmp_path)
    _report(tmp_path, f"gap:main-form_8k:{DAY}", confidence=confidence, kind=kind, minutes=minutes)
    html = _page()
    needs = html.split('class="card fold"', 1)[0]
    assert "The company-filings feed missed data" in needs
    assert "The investigator says: It recovered by itself." in needs and "Read the report" in needs


def test_a_safety_stop_never_moves_to_fixed_itself(monkeypatch, tmp_path):
    monkeypatch.setattr(investigations, "REPORTS", tmp_path)
    key = next(i.key for i in dg.status(_feed(), NOW).red if i.key.startswith("kill:"))
    _report(tmp_path, key)
    assert "The AI trader is paused by hand" in _page().split('class="card fold"', 1)[0]


def test_an_investigators_summary_with_code_stays_under_details(monkeypatch, tmp_path):
    monkeypatch.setattr(investigations, "REPORTS", tmp_path)
    _report(tmp_path, f"gap:main-form_8k:{DAY}", confidence="low", kind="wait",
            summary="EDGAR returned 504 for 0001628280-26-079178 index.json")
    html = _page()
    assert "The investigator has written a report. (It is not sure.)" in html
    assert plain.code_speak(html) == []


def test_nothing_red_says_so():
    html = _page({"written_at": NOW.isoformat(), "alerts": [], "kill": [], "units": {}, "actions": []})
    assert "Nothing needs you." in html and "Nothing to review" in html
    assert "Fixed itself" in html and "Notes" in html


def test_the_recommended_button_is_the_blue_one():
    html = _page()
    weekly = html.split("The Friday report stopped", 1)[1].split('class="card ic"', 1)[0]
    assert weekly.index('class="btn pri" href="/action?do=restart') < weekly.index('class="btn sec" href="/action?do=dismiss')
    gap = html.split("The company-filings feed missed data", 1)[1].split('class="card ic"', 1)[0]
    assert 'class="btn pri" href="/action?do=dismiss' in gap


def test_a_strategy_flag_is_counted_only_when_it_recommends_shrink_or_retire():
    # human request 2026-12-21, item 8: report only. Human ruling 2026-12-21, night: a flag is in the
    # red number only when it recommends "shrink" or "retire"; "watch" is shown and never counted
    import re
    badge = re.compile(r"(\d+) things? to review")

    def counted(page):
        return [int(n) for n in badge.findall(page)]
    feed = _feed()
    before = counted(inbox.page(_Src(feed), {}, NOW))
    assert before and before[0] == sum(i.count for i in dg.live_status(feed, NOW).red)
    feed["decay"] = [{"name": "AI trader", "verdict": "watch",
                      "sentence": "AI trader: its last 20 trades lost 39¢ per $1 risked. We recommend: watch it."}]
    html = inbox.page(_Src(feed), {}, NOW)
    assert "Worth watching: AI trader" in html and counted(html) == before
    assert plain.code_speak(html) == []
    for verdict, head in (("shrink", "Doing worse than usual"), ("retire", "Far worse than usual")):
        feed["decay"] = [{"name": "AI trader", "verdict": verdict,
                          "sentence": f"AI trader: its last 20 trades lost 39¢ per $1 risked. We recommend: "
                                      f"{verdict} it. Nothing changes until you decide."}]
        html = inbox.page(_Src(feed), {}, NOW)
        assert counted(html) == [n + 1 for n in before], (verdict, before, counted(html))
        assert sum(i.count for i in dg.live_status(feed, NOW).red) == before[0] + 1
        assert f"{head}: AI trader" in html and "Nothing changes until you decide." in html
        # a decision, not an incident: no Dismiss and no Investigate on its card
        mine = html.split(f"{head}: AI trader", 1)[1].split('class="card ic"', 1)[0]
        assert "do=dismiss" not in mine and "do=investigate" not in mine
        assert "Strategy check" not in html            # not repeated in the grey section
        assert plain.code_speak(html) == []
