"""Stage 6, light (DASHBOARD OVERHAUL, human ruling 2026-12-16): the Guide
and Controls in plain words, Controls keeping the words you type, and a
plain "In short" card at the top of each Advanced page. The plain-words
check covers the cards, never the technical content below them."""
from __future__ import annotations

import re
from datetime import datetime, timedelta, timezone

from dashboard import actions, more, pages, plain, summary, tools
from test_dashboard import DAYS, _get, _no_system_queue, server, site  # noqa: F401 - the shared fixtures

NOW = datetime(DAYS[-1].year, DAYS[-1].month, DAYS[-1].day, 19, 0, tzinfo=timezone.utc)
ADVANCED = [href for href, _, _, _ in more.ADVANCED]


def test_controls_speak_plainly_and_explain_every_action(server):
    status, html = _get(server, "/controls")
    assert status == 200 and plain.code_speak(html) == [], plain.code_speak(html)
    n_actions = 2 * len(actions.ACCOUNTS) + len(actions.LIMITS) + len(actions.UNITS)
    for heading in ("What it does", "What could go wrong", "When you'd use it"):
        assert html.count(f"<dt>{heading}</dt>") == n_actions, heading
    for account in actions.ACCOUNTS:                      # the same links the preview expects
        assert f"/action?do=halt&amp;account={account}" in html and f"/action?do=resume&amp;account={account}" in html
        assert f"you to type <kbd>{account}</kbd>" in html
    for lid in actions.LIMITS:
        assert f"/action?do=tighten&amp;limit={lid}" in html
    assert "/action?do=restart" not in html               # nothing in the fixture's feed stopped with a fault
    assert "Restart is offered only when it has stopped with a fault." in html


def test_every_key_on_controls_is_a_command_word_or_an_account_name(server):
    """``<kbd>`` is the one thing the plain-words check skips, so it may hold only what you type or press."""
    _, html = _get(server, "/controls")
    keys = set(re.findall(r"<kbd>(.*?)</kbd>", html))
    assert keys and keys <= tools.keys_allowed(), keys - tools.keys_allowed()
    assert {"halt", "resume", "tighten", "restart"} <= keys
    # the check skips a key and nothing else: the same word outside one is still caught
    assert plain.code_speak("<p><kbd>halt</kbd></p>") == [] and plain.code_speak("<p>halt</p>")


def test_a_stopped_program_offers_its_restart_in_plain_words():
    class Src:
        def feed(self):
            return {"written_at": NOW.isoformat(), "units": {"system": [
                {"Id": "agentic-weekly.service", "ActiveState": "failed", "Result": "exit-code", "LoadState": "loaded"}]}}
    html = tools.controls(Src(), {}, NOW)
    assert "/action?do=restart&amp;unit=agentic-weekly.service" in html and "Stopped with a fault" in html
    assert plain.code_speak(html) == [], plain.code_speak(html)


def test_every_program_and_limit_has_plain_words():
    assert set(tools.PROGRAMS) == set(actions.UNITS) and set(tools.LIMIT_WORDS) == set(actions.LIMITS)
    assert {a for a, _ in tools.ACTION_WORDS} == {"halt", "resume"}
    assert {acct for _, acct in tools.ACTION_WORDS} == set(actions.ACCOUNTS) == set(tools.ACCOUNT_NAMES)
    for words in [*tools.ACTION_WORDS.values(), tools.RESTART_WORDS, tools.TIGHTEN_WORDS,
                  *[(n, d) for n, d in tools.PROGRAMS.values()], *[(n, d) for n, d in tools.LIMIT_WORDS.values()]]:
        for text in words:
            assert plain.code_speak(text) == [], (text, plain.code_speak(text))


def test_every_advanced_page_opens_with_a_plain_summary(server):
    assert set(summary.SUMMARIES) == set(ADVANCED)
    for path in ADVANCED:
        status, html = _get(server, path)
        assert status == 200, path
        card = summary.extract(html)
        assert card and html.count('class="card summary"') == 1, path
        assert html.split("<main>", 1)[1].lstrip().startswith('<section class="card summary"'), path   # at the top
        said = re.findall(r"<p>(.*?)</p>", re.sub(r'<details class="q">.*?</details>', "", card, flags=re.S))
        assert 2 <= len(said) <= 3, (path, said)
        assert plain.code_speak(card) == [], (path, plain.code_speak(card))
        assert "Details</summary>" not in card, (path, card)      # nothing had to be held back


def test_the_summaries_stay_plain_when_things_go_wrong():
    """A stopped program, an urgent alert, a safety stop on, a lesson waiting, a refused request."""
    at = (NOW - timedelta(minutes=30)).isoformat()
    feed = {
        "written_at": NOW.isoformat(), "errors": ["board_section: KeyError"],
        "units": {"system": [{"Id": "agentic-momentum.service", "ActiveState": "failed", "Result": "exit-code",
                              "LoadState": "loaded"}]},
        "alerts": [{"at": at, "source": "main", "channel": "#urgent", "tier": "URGENT", "type": "x",
                    "title": "agentic-paper.service: Traceback", "delivered": True, "reason": ""}],
        "kill": [{"label": "AUTONOMOUS AI TRADER: kill switch", "distance": 0.0, "span": 0.12, "tripped": True,
                  "halted": False}],
        "learning": {"journal": 120, "grades": 300, "hypotheses": [{"id": "H1", "eligible": True}],
                     "playbook": [{"id": "P1", "rule_proposal": True}]},
        "momentum": {"daily": {"since": {"v1.1 live": -0.05, "SPMO": -0.12}, "started": "2026-10-15"},
                     "holdings": [{}] * 15},
        "home": [{"key": "ai", "since": -0.04, "since_spy": -0.11, "max_dd": -0.15, "today": 0.01, "today_spy": 0.0},
                 {"key": "live", "since": -0.08, "since_spy": -0.06, "max_dd": -0.08, "today": 0.0, "today_spy": 0.01}],
        "experiments": {"active": [{"question": "Do funds beat single stocks?", "count": "session 20 of 20",
                                    "due": NOW.date().isoformat(), "fraction": 1.0}], "closed": []},
        "memo": {"week": "2026-W51"},
    }

    class Src:
        def feed(self):
            return feed

        def ledger(self, name):
            return []

        def drafts(self):
            return {}

    for path, fn in summary.SUMMARIES.items():
        said = fn(Src(), NOW)
        assert said, path
        for s in said:
            assert plain.code_speak(s) == [], (path, s, plain.code_speak(s))
    health = " ".join(summary.health(Src(), NOW))
    assert "1 program stopped with a fault: Momentum and learning prep." in health
    assert "waits for your approval" in " ".join(summary.learning(Src(), NOW))
    assert "1 safety stop is on" in " ".join(summary.overview(Src(), NOW))
    assert "7.0 points ahead" in " ".join(summary.momentum(Src(), NOW))
    assert "reached the point where you decide" in " ".join(summary.experiments(Src(), NOW))


def test_a_summary_that_fails_never_takes_its_page_down(monkeypatch):
    def broken(src, now):
        raise KeyError("x")
    monkeypatch.setitem(summary.SUMMARIES, "/health", broken)
    card = summary.card("/health", None, NOW)
    assert "could not be worked out just now" in card and plain.code_speak(card) == []


def test_the_detail_below_the_card_is_left_as_it_was(server):
    """The ruling holds the cards to plain words, not the technical record under them."""
    _, html = _get(server, "/health")
    assert "units and timers" in html                     # the page's own sections are still there
    assert pages.PAGES["/health"].__name__ == "health"


def test_the_ladders_alert_is_never_read_as_a_safety_stop():
    """2026-12-16: the ladder's row ("no kill switch ... urgent alert") sat 1.9% from its alert line and was
    named "the closest" safety stop."""
    feed = {"kill": [{"label": "LEVERAGE LADDER: no kill switch (the benchmark); urgent alert", "distance": 0.019},
                     {"label": "AUTONOMOUS AI TRADER: kill switch", "distance": 0.063},
                     {"label": "Main book: kill switch (covers every sleeve, momentum included)", "distance": 0.025}],
            "home": []}

    class Src:
        def feed(self):
            return feed
    said = summary.overview(Src(), NOW)
    assert said[0] == "Every account is clear of its safety stop; the closest is the main paper account, 2.5% above its line."


def test_the_plan_summary_reads_as_a_sentence():
    day = NOW.date().isoformat()
    paper = [{"event": "plan_pass", "at": f"{day}T14:21:00+00:00", "scan": "plan",
              "regime": {"trend": "trend_down", "risk": "risk_off"}},
             {"event": "trigger_armed", "at": f"{day}T14:22:00+00:00", "tid": "t1", "symbol": "ORCL"},
             {"event": "trigger_done", "at": f"{day}T18:00:00+00:00", "tid": "t1", "outcome": "expired"}]

    class Src:
        def ledger(self, name):
            return paper if name == "ai-trader" else []

        def drafts(self):
            return {}
    said = summary.plan(Src(), NOW)
    assert said[0] == "Today the AI expected a falling market, with investors cautious, and planned 1 setup.", said
    assert said[1] == "None led to a purchase and 1 was never reached.", said
