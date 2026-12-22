"""Seen on a red strategy card (human ruling 2026-12-22, reading 5).

A strategy check that recommends "shrink" or "retire" is a red Inbox card and
is counted. Seen goes through the same signed request and the fixer as every
button; the fixer only records it. The card then stays red until the check
clears but is no longer counted. It counts again when the recommendation
worsens (shrink to retire) or when the check clears and later returns.
Nothing here touches a program, an order, a limit, a size or an account.
"""
from __future__ import annotations

import json
from datetime import timedelta

from dashboard import actions, inbox, investigations, plain
from dashboard import digest as dg
from dashboard import feed as feed_mod
from test_actions import NOW, Ctl, _digest_feed, confirm, env, fixer, preview, queued  # noqa: F401 - env: the fixture
from test_dashboard import site  # noqa: F401 - the shared fixture

SINCE = NOW - timedelta(hours=3)


def _check(verdict: str = "shrink", name: str = "AI trader", **extra) -> dict:
    return dict({"name": name, "verdict": verdict,
                 "sentence": f"{name}: its last 20 trades lost 39¢ per $1 risked. We recommend: {verdict} it. "
                             "Nothing changes until you decide."}, **extra)


def _mark(at, target: str, outcome: str = "seen") -> actions.Entry:
    return actions.Entry(at.isoformat(), "5" * 32, "seen", target, outcome, "marked seen on the Inbox")


def _card(feed: dict, audit=()):
    st = dg.status(feed, NOW, audit=audit)
    (item,) = [i for i in st.red if i.facts and isinstance(i.facts[0], dict) and i.facts[0].get("strategy")]
    return item


def test_only_a_red_strategy_cards_key_can_be_marked_seen():
    for key in ("ai-trader:shrink", "ai-trader:retire", "momentum-rules:retire"):
        assert actions.validate("seen", {"strategy": key}) is None, key
        # never an incident: it cannot be dismissed or sent to the investigator
        assert not investigations.KEY_RE.match(key) and not actions.dismissable(key)
        assert actions.validate("dismiss", {"incident": key}) is not None
        assert actions.validate("investigate", {"incident": key}) is not None
    for key in ("ai-trader:watch", "AI trader:shrink", "ai-trader", "ai-trader:shrink:2026-12-22", "", "a:b:c",
                "../etc:shrink", "unit:agentic-weekly.service:2026-12-22"):
        assert actions.validate("seen", {"strategy": key}) is not None, key
    assert actions.validate("seen", {"strategy": "ai-trader:shrink", "x": "1"}) is not None
    assert not actions.high_risk("seen") and fixer.ACTIONS["seen"] == actions.ACTIONS["seen"]
    assert fixer.STRATEGY.pattern == actions.STRATEGY_RE.pattern
    assert dg.strategy_key("AI trader", "shrink") == "ai-trader:shrink"
    for name in ("AI trader, past cases not shown", "Live account", "Momentum rules",
                 "AI trader, funds only (in practice) on"):
        assert actions.STRATEGY_RE.match(dg.strategy_key(name, "retire")), name


def test_a_seen_card_stays_red_and_is_not_counted_until_it_worsens_or_returns():
    since = SINCE.isoformat()

    def read(feed, audit=()):
        item = _card(feed, audit)
        return item.count, item.facts[0]["seen"]
    # not seen: counted. Without the feed's stamp of when the stretch began, no mark can count
    assert read(_digest_feed(decay=[_check(since=since)])) == (1, False)
    assert read(_digest_feed(decay=[_check()]), [_mark(NOW, "ai-trader:shrink")]) == (1, False)
    # seen in this stretch: still a red card, not counted; at once from the fixer's log, from the
    # feed's copy of that log, and from the feed's own record once the log row has aged out
    assert read(_digest_feed(decay=[_check(since=since)]), [_mark(NOW, "ai-trader:shrink")]) == (0, True)
    row = {"at": NOW.isoformat(), "id": "5" * 32, "action": "seen", "target": "ai-trader:shrink", "outcome": "seen"}
    assert read(_digest_feed(decay=[_check(since=since)], actions=[row])) == (0, True)
    assert read(_digest_feed(decay=[_check(since=since, seen="shrink")])) == (0, True)
    # the recommendation worsens: counted again; a card seen at "retire" covers "shrink"
    assert read(_digest_feed(decay=[_check("retire", since=since, seen="shrink")])) == (1, False)
    assert read(_digest_feed(decay=[_check("shrink", since=since, seen="retire")])) == (0, True)
    # a mark from before this stretch (the check cleared and came back), or for another strategy: counted
    old = _mark(SINCE - timedelta(minutes=1), "ai-trader:shrink")
    assert read(_digest_feed(decay=[_check(since=since)]), [old]) == (1, False)
    assert read(_digest_feed(decay=[_check(since=since)]), [_mark(NOW, "live-account:retire")]) == (1, False)
    # a refused request is no mark, and is not itself red (low risk)
    refused = _mark(NOW, "ai-trader:shrink", "refused")
    assert read(_digest_feed(decay=[_check(since=since)]), [refused]) == (1, False)
    # "watch" is never red, seen or not
    assert dg.status(_digest_feed(decay=[_check("watch", since=since)]), NOW).red == []


def test_the_feed_keeps_each_red_stretch_and_what_was_seen_in_it(tmp_path):
    t0 = NOW - timedelta(days=3)

    def run(verdict, at, audit=()):
        checks = [_check(verdict), _check("ok", "Live account")]
        feed_mod.strategy_marks(tmp_path, checks, now=at, audit=list(audit))
        return checks
    first = run("shrink", t0)
    assert first[0]["since"] == t0.isoformat(timespec="seconds") and first[0]["seen"] is None
    assert "since" not in first[1]
    mark = _mark(t0 + timedelta(hours=1), "ai-trader:shrink")
    again = run("shrink", t0 + timedelta(hours=2), [mark])
    assert again[0]["since"] == first[0]["since"] and again[0]["seen"] == "shrink"
    # the log row ages out of what the feed reads: the feed's own record keeps the mark
    later = run("shrink", t0 + timedelta(days=1))
    assert later[0]["since"] == first[0]["since"] and later[0]["seen"] == "shrink"
    assert _card(_digest_feed(decay=later)).count == 0
    # it worsens inside the same stretch: the mark stays at "shrink", so the card counts again
    worse = run("retire", t0 + timedelta(days=1, hours=1))
    assert worse[0]["since"] == first[0]["since"] and worse[0]["seen"] == "shrink"
    assert _card(_digest_feed(decay=worse)).count == 1
    # it clears: the stretch ends. When it returns it is a new stretch and the old mark never counts
    clear = run("watch", t0 + timedelta(days=2), [mark])
    assert "since" not in clear[0] and json.loads((tmp_path / feed_mod.STRATEGY_MARKS).read_text()) == {}
    back = run("shrink", t0 + timedelta(days=2, hours=1), [mark])
    assert back[0]["since"] == (t0 + timedelta(days=2, hours=1)).isoformat(timespec="seconds")
    assert back[0]["seen"] is None and _card(_digest_feed(decay=back), [mark]).count == 1
    # a lost or broken state file: a new stretch, counted (the reading that shows more)
    (tmp_path / feed_mod.STRATEGY_MARKS).write_text("{not json", encoding="utf-8")
    lost = run("shrink", t0 + timedelta(days=2, hours=2), [mark])
    assert lost[0]["seen"] is None and lost[0]["since"] > back[0]["since"]


def test_the_strategy_card_is_a_warning_only_and_says_what_was_ruled():
    since = SINCE.isoformat()
    for seen in (None, "shrink"):
        item = _card(_digest_feed(decay=[_check(since=since, seen=seen)]))
        card = inbox.card_for(item, NOW)
        assert card.tone == "bad" and card.head == "Doing worse than usual: AI trader"
        assert "This is a warning only: nothing changes until you decide." in card.rec
        # human ruling 2026-12-22: the AI trader's risk per trade stays at 2% whatever its check says
        assert "its risk per trade stays at 2% whatever this check says" in card.rec
        assert ("You marked it seen" in card.rec) == bool(seen) and ("Tap Seen" in card.rec) == (not seen)
        inbox.buttons(card, item, None, None, False)
        hrefs = [href for _, _, href in card.buttons]
        assert hrefs == ([] if seen else ["/action?do=seen&strategy=ai-trader:shrink"])
        assert plain.code_speak(card.head + " " + card.what + " " + card.rec) == []
    other = inbox.card_for(_card(_digest_feed(decay=[_check("retire", "Live account", since=since)])), NOW)
    assert "warning only" in other.rec and "stays at 2%" not in other.rec


def test_seen_from_the_phone_end_to_end_records_one_row_and_runs_nothing(env, site):  # noqa: F811
    sources, feed = site
    feed = dict(feed, decay=[_check(since=SINCE.isoformat())])
    sources.feed_path.write_text(json.dumps(feed, default=str), encoding="utf-8")
    before = sum(i.count for i in dg.live_status(sources.feed(), NOW).red)
    html = inbox.page(sources, {}, NOW)
    assert "Doing worse than usual: AI trader" in html and "strategy=ai-trader:shrink" in html
    assert plain.code_speak(html) == []
    # a recommendation the card does not show: no form to send
    status, _, page, _, fields = preview(env, "do=seen&strategy=ai-trader:retire")
    assert status == 200 and "token" not in fields and "not waiting to be seen" in page
    status, _, page, session, fields = preview(env, "do=seen&strategy=ai-trader:shrink")
    assert status == 200 and "no longer counted in the red number" in page
    assert "no program, order, limit, size or account is touched" in page
    assert 'name="code"' not in page and 'name="typed"' not in page
    assert confirm(env, session, fields)[0] == 303
    [path] = queued(env)
    rid = json.loads(path.read_text())["id"]
    ctl = Ctl()
    [row] = fixer.process_queue(NOW, env.paths, ctl)
    assert (row["outcome"], row["target"], row["id"]) == ("seen", "ai-trader:shrink", rid)
    assert row["why"] == "marked seen on the Inbox"
    # nothing ran, nothing was approved, the queue is empty
    assert ctl.calls == [] and not (env.state / "approved").exists() and queued(env) == []
    # the Inbox reads the fixer's log at once: the card stays red, is no longer counted, has no button
    html = inbox.page(sources, {}, NOW)
    assert "Doing worse than usual: AI trader" in html and "do=seen" not in html and "You marked it seen" in html
    assert plain.code_speak(html) == []
    assert sum(i.count for i in dg.live_status(sources.feed(), NOW).red) == before - 1
    # asking again: nothing to mark
    status, _, page, _, fields = preview(env, "do=seen&strategy=ai-trader:shrink")
    assert "token" not in fields and "not waiting to be seen" in page


def test_the_fixer_refuses_a_seen_request_that_is_not_a_strategy_card(env):  # noqa: F811
    for bad in ("ai-trader:watch", "kill:ai-kill:2026-12-15", "unit:agentic-weekly.service:2026-12-22"):
        request = actions.build_request(env.key_bytes(), action="seen", params={"strategy": bad},
                                        login="owner@example.com", now=NOW.timestamp(), reason="")
        actions.write_request(request, env.queue)
        ctl = Ctl()
        [row] = fixer.process_queue(NOW, env.paths, ctl)
        assert row["outcome"] == "refused" and "strategy warning" in row["why"] and ctl.calls == [], bad
