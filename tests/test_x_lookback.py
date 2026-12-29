"""The Trump mirror's long first read (human ruling 2026-12-29).

"Read from the last successful read, up to 96 hours back, with a spending cap
per read and a warning if it is hit. Give each post its true age, and keep the
existing research and trading rules unchanged. Other X accounts stay at 24 hours."

The claims under test: only the Trump mirror is configured for it; its first
read starts at its own last successful read, never more than 96 hours back and
never later than 15 minutes ago; it pages through the window and stops at its
spending cap with a warning; a last read older than the window is reported;
every other account still makes one request on the shared look-back; a failed
page fails the read without moving since_id; and the session start takes the
last successful read from the run log.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Optional

import httpx
import pytest

import datahealth
from orchestrator.ops import first_poll_lookback_seconds, last_ok_polls
from signals import SignalsConfig, XError
from signals.x import FIRST_POLL_FLOOR, POST_COST_USD
from test_x import NOW, fetcher_with, post

TRUMP = "trump_mirror_ttox"


@pytest.fixture(scope="module")
def config():
    return SignalsConfig.load()


@pytest.fixture(scope="module")
def trump(config):
    return config.source("class_1", TRUMP)


@pytest.fixture(scope="module")
def caller(config):
    return config.source("class_1", "nolimitgains")


@pytest.fixture
def reports():
    """Every data-gap report raised during the test."""
    datahealth.reset()
    seen: list[tuple[str, str]] = []
    datahealth.set_sink(lambda source, message, urgent: seen.append((source, message)))
    yield seen
    datahealth.set_sink(None)
    datahealth.reset()


def page(first: int, count: int, *, next_token: Optional[str] = None) -> httpx.Response:
    """``count`` posts with ids first, first-1, ... (newest first, as X returns them)."""
    ids = [first - n for n in range(count)]
    posts = [
        post(str(i), f"relay {i} ( TS: Dec 26 2026, 9:00 AM ET )",
             created_at=(NOW - timedelta(minutes=3000 - i)).isoformat().replace("+00:00", "Z"))
        for i in ids
    ]
    meta: dict = {"result_count": count}
    payload: dict = {"meta": meta}
    if posts:
        payload["data"] = posts
        meta["newest_id"] = str(max(ids))
        meta["oldest_id"] = str(min(ids))
    if next_token:
        meta["next_token"] = next_token
    return httpx.Response(200, json=payload)


def stamp(moment: datetime) -> str:
    return moment.isoformat(timespec="seconds").replace("+00:00", "Z")


# ================================================================================
# Who gets it
# ================================================================================


def test_only_the_trump_mirror_reads_further_back(config, trump):
    assert trump.first_poll_lookback_hours == 96
    assert trump.first_poll_max_posts == 200
    others = [
        source for klass in config.classes.values()
        for source in klass.sources if source.id != TRUMP
    ]
    assert others
    for source in others:
        assert source.first_poll_lookback_hours is None, source.id
        assert source.first_poll_max_posts is None, source.id


def test_a_long_look_back_without_a_spending_cap_is_refused(trump):
    with pytest.raises(ValueError, match="set together"):
        type(trump).model_validate({**trump.model_dump(), "first_poll_max_posts": None})


# ================================================================================
# Where the first read starts
# ================================================================================


def test_the_first_read_starts_at_the_last_successful_read(trump, reports):
    last = NOW - timedelta(hours=65, minutes=30)  # Friday's close to Monday's start
    fetcher, recorder = fetcher_with([page(500, 3)], last_read={TRUMP: last})
    items = fetcher(trump)

    request = recorder.requests[0]
    assert request.url.params["start_time"] == stamp(last)
    assert "since_id" not in request.url.params
    assert len(items) == 3 and len(recorder.requests) == 1
    assert reports == []


def test_it_never_reads_more_than_96_hours_back_and_says_what_it_left(trump, reports):
    last = NOW - timedelta(hours=120)
    fetcher, recorder = fetcher_with([page(500, 3), page(0, 0)], last_read={TRUMP: last})
    fetcher(trump)

    assert recorder.requests[0].url.params["start_time"] == stamp(NOW - timedelta(hours=96))
    assert len(reports) == 1
    source, message = reports[0]
    assert source == "X reads"
    assert "was last read 120 hours ago, longer than its 96-hour look-back" in message
    assert "were not read" in message


def test_with_no_last_read_on_record_the_whole_window_is_read(trump, reports):
    fetcher, recorder = fetcher_with([page(500, 3)])
    fetcher(trump)
    assert recorder.requests[0].url.params["start_time"] == stamp(NOW - timedelta(hours=96))
    assert reports == []


def test_a_restart_minutes_after_a_read_still_looks_back_fifteen_minutes(trump):
    fetcher, recorder = fetcher_with([page(500, 1)], last_read={TRUMP: NOW - timedelta(minutes=1)})
    fetcher(trump)
    assert FIRST_POLL_FLOOR == timedelta(minutes=15)
    assert recorder.requests[0].url.params["start_time"] == stamp(NOW - timedelta(minutes=15))


def test_other_accounts_keep_the_shared_look_back(trump, caller):
    """One fetcher serves every X account: the Trump mirror's last read moves
    nothing for the others, and they never page."""
    fetcher, recorder = fetcher_with(
        [page(500, 100, next_token="more")],
        first_poll_lookback_seconds=86400, max_results=100,
        last_read={TRUMP: NOW - timedelta(hours=90), caller.id: NOW - timedelta(hours=90)},
    )
    fetcher(caller)

    assert len(recorder.requests) == 1  # a next_token is never followed
    request = recorder.requests[0]
    assert request.url.params["start_time"] == stamp(NOW - timedelta(hours=24))
    assert request.url.params["max_results"] == "100"


# ================================================================================
# Paging and the spending cap
# ================================================================================


def test_the_window_is_read_page_by_page(trump, reports):
    fetcher, recorder = fetcher_with(
        [page(1000, 100, next_token="p2"), page(900, 30)],
        last_read={TRUMP: NOW - timedelta(hours=66)},
    )
    items = fetcher(trump)

    assert len(items) == 130 and fetcher.posts_read_today == 130
    first, second = recorder.requests
    assert "next_token" not in first.url.params
    assert second.url.params["next_token"] == "p2"
    assert second.url.params["start_time"] == first.url.params["start_time"]
    assert second.url.params["max_results"] == "100"
    assert reports == []


def test_the_next_poll_asks_only_for_posts_newer_than_the_newest_page(trump):
    fetcher, recorder = fetcher_with(
        [page(1000, 100, next_token="p2"), page(900, 30), page(0, 0)],
        last_read={TRUMP: NOW - timedelta(hours=66)},
    )
    fetcher(trump)
    assert fetcher(trump) == []

    third = recorder.requests[2]
    assert third.url.params["since_id"] == "1000"  # the first page's newest, not the last page's
    assert "start_time" not in third.url.params and "next_token" not in third.url.params


def test_a_read_stops_at_its_spending_cap_and_warns(trump, reports):
    fetcher, recorder = fetcher_with(
        [page(1000, 100, next_token="p2"), page(900, 100, next_token="p3"), page(800, 100)],
        last_read={TRUMP: NOW - timedelta(hours=90)},
    )
    items = fetcher(trump)

    assert len(recorder.requests) == 2  # the third page is never asked for
    assert len(items) == 200 and fetcher.posts_read_today == 200
    assert POST_COST_USD == 0.005
    assert len(reports) == 1
    source, message = reports[0]
    assert source == "X reads"
    assert "stopped at its spending cap of 200 posts (about $1.00)" in message
    assert "200 posts were read" in message
    assert "older posts in the 96-hour window were not read" in message


def test_a_window_that_ends_exactly_at_the_cap_is_not_a_warning(trump, reports):
    fetcher, recorder = fetcher_with(
        [page(1000, 100, next_token="p2"), page(900, 100)],
        last_read={TRUMP: NOW - timedelta(hours=90)},
    )
    assert len(fetcher(trump)) == 200
    assert len(recorder.requests) == 2 and reports == []


def test_the_last_page_never_asks_past_the_cap(trump, reports):
    small = trump.model_copy(update={"first_poll_max_posts": 130})
    fetcher, recorder = fetcher_with(
        [page(1000, 100, next_token="p2"), page(900, 30, next_token="p3")],
        last_read={TRUMP: NOW - timedelta(hours=90)},
    )
    fetcher(small)
    assert recorder.requests[1].url.params["max_results"] == "30"
    assert len(recorder.requests) == 2


def test_a_failed_page_fails_the_read_and_moves_nothing(trump, reports):
    fetcher, recorder = fetcher_with(
        [page(1000, 100, next_token="p2"), httpx.Response(400, json={"title": "Invalid Request"}),
         page(1000, 100)],
        last_read={TRUMP: NOW - timedelta(hours=66)},
    )
    with pytest.raises(XError, match="HTTP 400"):
        fetcher(trump)

    fetcher(trump)  # the next poll starts the window again
    again = recorder.requests[2]
    assert "since_id" not in again.url.params
    assert again.url.params["start_time"] == stamp(NOW - timedelta(hours=66))


def test_a_steady_state_poll_is_one_request(trump, reports):
    fetcher, recorder = fetcher_with(
        [page(1000, 5), page(1100, 100, next_token="more")],
        last_read={TRUMP: NOW - timedelta(hours=66)},
    )
    fetcher(trump)
    fetcher(trump)
    assert len(recorder.requests) == 2  # since_id polls never page
    assert recorder.requests[1].url.params["since_id"] == "1000"
    assert reports == []


# ================================================================================
# The session start: the last successful read comes from the run log
# ================================================================================


RUN_LOG = """\
2026-12-24T17:58:40+00:00 POLL trump_mirror_ttox ok items=0 reads_today=41
2026-12-24T17:58:46+00:00 POLL nolimitgains ok items=0 reads_today=41
2026-12-24T17:59:44+00:00 POLL trump_mirror_ttox ok items=1 reads_today=42
2026-12-24T17:59:50+00:00 POLL unusual_whales ok items=0 reads_today=42
2026-12-24T18:00:00+00:00 STOPPED market close; settled_or_released=0 closed=0 kill_switch=clear
2026-12-24T18:00:40+00:00 ERROR POLL trump_mirror_ttox failed: X recent search returned HTTP 503
2026-12-28T14:22:45+00:00 LOOKBACK X first-poll lookback=86400s
not a timestamp POLL trump_mirror_ttox ok items=9
"""


def test_the_last_successful_read_is_read_from_the_run_log(tmp_path):
    path = tmp_path / "run.log"
    path.write_text(RUN_LOG, encoding="utf-8")
    found = last_ok_polls(path, [TRUMP, "nolimitgains", "unusual_whales", "optionshawk"])

    assert found[TRUMP] == datetime(2026, 12, 24, 17, 59, 44, tzinfo=timezone.utc)
    assert found["nolimitgains"] == datetime(2026, 12, 24, 17, 58, 46, tzinfo=timezone.utc)
    assert found["unusual_whales"] == datetime(2026, 12, 24, 17, 59, 50, tzinfo=timezone.utc)
    assert "optionshawk" not in found  # never read: no line, no guess


def test_a_missing_run_log_gives_no_last_read(tmp_path):
    assert last_ok_polls(tmp_path / "absent.log", [TRUMP]) == {}


def test_a_late_record_does_not_shorten_the_other_accounts_look_back(caller):
    """2026-12-29: rows written to the audit log after the close (the late
    backfill, 17:14 ET) made the newest record later than the last read, so
    the next start would have skipped 16:00 to 17:14 ET. Each account now
    starts no later than its own last successful read, still inside 24 hours."""
    now = datetime(2026, 12, 30, 14, 22, tzinfo=timezone.utc)
    newest_record = datetime(2026, 12, 29, 22, 14, 44, tzinfo=timezone.utc)
    last_poll = datetime(2026, 12, 29, 20, 59, 52, tzinfo=timezone.utc)
    shared = first_poll_lookback_seconds(newest_record, now)
    assert shared == int((now - newest_record).total_seconds())  # the shared window, as before

    fetcher, recorder = fetcher_with([page(500, 1)], clock=lambda: now, first_poll_lookback_seconds=shared,
                                     last_read={caller.id: last_poll})
    fetcher(caller)
    assert recorder.requests[0].url.params["start_time"] == stamp(last_poll)


def test_an_account_with_no_last_read_keeps_the_shared_window(caller):
    fetcher, recorder = fetcher_with([page(500, 1)], first_poll_lookback_seconds=3600)
    fetcher(caller)
    assert recorder.requests[0].url.params["start_time"] == stamp(NOW - timedelta(hours=1))


def test_a_last_read_later_than_the_shared_window_changes_nothing(caller):
    fetcher, recorder = fetcher_with([page(500, 1)], first_poll_lookback_seconds=3600,
                                     last_read={caller.id: NOW - timedelta(minutes=5)})
    fetcher(caller)
    assert recorder.requests[0].url.params["start_time"] == stamp(NOW - timedelta(hours=1))


def test_the_other_accounts_never_go_back_more_than_24_hours(caller):
    fetcher, recorder = fetcher_with([page(500, 1)], first_poll_lookback_seconds=3600,
                                     last_read={caller.id: NOW - timedelta(hours=90)})
    fetcher(caller)
    assert recorder.requests[0].url.params["start_time"] == stamp(NOW - timedelta(hours=24))
    # the shared cap itself is unchanged
    assert first_poll_lookback_seconds(NOW - timedelta(hours=90), NOW) == 86400
