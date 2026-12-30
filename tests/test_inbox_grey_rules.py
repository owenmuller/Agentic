"""Two red Inbox items that need no action are grey (human ruling 2026-12-30,
item 4): a pre-open option check that found no contract, and a failed SEC
read once a later read the same day succeeded. Every other red rule is as it
was: the same cards after the open, a check that could not run, a read that
did not recover that day, and a fault in our own code all stay red."""
from __future__ import annotations

import inspect
from datetime import datetime, timedelta, timezone
from zoneinfo import ZoneInfo

import datahealth
from dashboard import digest as dg
from dashboard import feed as feed_mod
from dashboard import inbox, plain
from test_dashboard import _no_system_queue  # noqa: F401 - the shared fixture

NY = ZoneInfo("America/New_York")
NOW = datetime(2026, 12, 30, 16, 30, tzinfo=NY).astimezone(timezone.utc)


def _et(hhmm: str, day: int = 30) -> datetime:
    h, m = map(int, hhmm.split(":"))
    return datetime(2026, 12, day, h, m, tzinfo=NY).astimezone(timezone.utc)


def _planner_card(hhmm: str, message: str) -> dict:
    """A data card as the AI trader's unit writes it (``execution.alerts.data_sink``)."""
    return {"at": _et(hhmm).isoformat(timespec="seconds"), "source": "ai-trader", "channel": "#reports",
            "tier": "daily", "type": f"DATA:AI trader planner:{message[:60]}",
            "title": "AI trader: data missing (AI trader planner), worth a look", "delivered": True}


NO_CONTRACT = ("0847-3 MU put: no contract to price at arming (no put in the window clears the floors); armed "
               "unchecked, the fire re-checks")
COULD_NOT_RUN = "0847-3 MU put: the premium check at arming could not run (ReadTimeout); armed unchecked"


def _sec_card(hhmm: str, source: str = "form_13d", kind: str = "EdgarError", day: int = 30, **extra) -> dict:
    """The main book's #urgent card for a failed fetch (the alert type is cut at 40 characters)."""
    detail = f"source {source} failed to fetch: {kind}: HTTP 500 from the listing"
    return {"at": (_et(hhmm, day) + timedelta(seconds=20)).isoformat(timespec="seconds"), "source": "main",
            "channel": "#urgent", "tier": "URGENT", "type": f"ERROR:{detail[:40]}",
            "title": "Main book: an error, action needed", "delivered": True, **extra}


def _log(*rows: tuple) -> list[str]:
    """Run-log lines: (HH:MM, text) or (HH:MM, text, day)."""
    return [f"{_et(r[0], *r[2:]).isoformat(timespec='seconds')} {r[1]}" for r in rows]


def _status(alerts: list[dict]):
    feed = {"written_at": NOW.isoformat(), "errors": [],
            "alerts": sorted(alerts, key=lambda a: a["at"], reverse=True)}
    return dg.status(feed, NOW), feed


class _Src:
    def __init__(self, feed):
        self._feed = feed

    def feed(self):
        return self._feed


# -- a pre-open option check that found no contract ------------------------------------------------

def test_a_pre_open_option_check_that_found_no_contract_is_grey():
    card = _planner_card("08:47", NO_CONTRACT)
    assert dg.pre_open_option_check(card) == "MU"
    st, feed = _status([card, _planner_card("09:24", NO_CONTRACT.replace("MU put", "XLF call"))])
    assert st.red == []
    assert [(i.text, i.count) for i in st.notes] == [
        ("no option contract to price for MU, XLF before the open; the check runs again if the setup fires", 2)]
    assert st.notes[0].simple == ("Before the market opened, no option could be priced for MU, XLF. It is checked "
                                  "again if the trade is made.")
    html = inbox.page(_Src(feed), {}, NOW)
    assert plain.code_speak(html) == [], plain.code_speak(html)
    assert "Before the market opened, no option could be priced for MU, XLF." in html


def test_the_same_check_after_the_open_and_a_check_that_could_not_run_stay_red():
    late = _planner_card("12:01", NO_CONTRACT)                 # a re-plan after the open
    assert dg.pre_open_option_check(late) == ""
    assert dg.pre_open_option_check(_planner_card("09:30", NO_CONTRACT)) == ""     # the open itself is not "before"
    broken = _planner_card("08:47", COULD_NOT_RUN)
    assert dg.pre_open_option_check(broken) == ""
    for card in (late, broken):
        st, _ = _status([card])
        assert [i.text for i in st.red] == ["Data gap (ai-trader): AI trader: data missing (AI trader planner), "
                                            "worth a look"]
        assert st.notes == []
    # another program's card with the same words is not the planner's
    other = {**_planner_card("08:47", NO_CONTRACT), "type": "DATA:Live mirror:" + NO_CONTRACT[:60]}
    assert dg.pre_open_option_check(other) == ""


def test_the_grey_rule_reads_the_planners_own_message():
    """The card's type is the first 60 characters of the planner's message: the
    pattern must keep matching what the engine writes."""
    from lab import planner_engine

    source = inspect.getsource(planner_engine)
    assert '{trigger.tid} {trigger.symbol} {right}: no contract to price "' in source
    assert 'f"at arming ({why}); armed unchecked, the fire re-checks"' in source
    from execution import alerts

    assert 'f"DATA:{source}:{message[:60]}"' in inspect.getsource(alerts)
    # a long trigger id and symbol still leave the matched words inside the 60 characters
    long = "1430-12 GOOGL call: no contract to price at arming (no call in the window)"
    assert dg.pre_open_option_check(_planner_card("08:47", long)) == "GOOGL"


# -- a failed SEC read that recovered the same day --------------------------------------------------

def test_which_cards_are_failed_sec_reads():
    assert dg.sec_read(_sec_card("09:42")) == "form_13d"
    assert all(dg.sec_read(_sec_card("09:42", s)) == s for s in dg.SEC_SOURCES)
    assert dg.SEC_SOURCES == {"form_13f", "form_13d", "form4_insiders", "form_8k"}
    assert dg.sec_read(_sec_card("09:42", "congress_quiver")) == ""            # not the SEC's
    assert dg.sec_read({**_sec_card("09:42"), "source": "ai-trader"}) == ""    # only the main book's
    assert dg.sec_read({**_sec_card("09:42"), "channel": "#reports"}) == ""
    assert dg.read_failure("EdgarError") and dg.read_failure("ReadTimeout") and dg.read_failure("ConnectError")
    assert not dg.read_failure("IndexError") and not dg.read_failure("KeyError")


def test_a_later_read_the_same_day_is_the_recovery():
    card = _sec_card("09:42")
    lines = _log(("09:41", "POLL form_13d ok items=0"),
                 ("09:42", "ERROR source form_13d failed to fetch: EdgarError: HTTP 500"),
                 ("09:50", "POLL form_8k ok items=3"),                         # another source's read
                 ("10:42", "POLL form_13d ok items=0"),
                 ("11:42", "POLL form_13d ok items=1"))
    assert dg.recovery(card, lines) == _et("10:42")            # the first later one, not one before the failure
    # no later read: it stays red
    assert dg.recovery(card, lines[:3]) is None
    # a read that only works again the next day never clears it
    next_day = lines[:3] + _log(("09:41", "POLL form_13d ok items=0", 31))
    assert dg.recovery(card, next_day) is None
    # the log's own line decides what failed: a fault in our code stays red whatever a later read does
    fault = [lines[0], *_log(("09:42", "ERROR source form_13d failed to fetch: IndexError: list index")), *lines[3:]]
    assert dg.recovery(card, fault) is None
    # no ERROR line near the card: nothing to go on, red
    assert dg.recovery(card, [lines[0], *lines[3:]]) is None
    stale = _log(("09:30", "ERROR source form_13d failed to fetch: EdgarError: HTTP 500"), ("10:42", "POLL form_13d ok"))
    assert dg.recovery(card, stale) is None
    # a card that is not a failed SEC read has no recovery
    assert dg.recovery(_planner_card("09:42", NO_CONTRACT), lines) is None


def test_the_run_log_lines_are_the_ones_the_session_writes():
    from orchestrator import loop, ops

    assert 'f"source {source_id} failed to fetch: "' in inspect.getsource(loop)
    assert 'parts[1] != "POLL" or parts[3] != "ok"' in inspect.getsource(ops.last_ok_polls)


def test_a_recovered_sec_read_is_grey_under_fixed_itself_and_an_unrecovered_one_stays_red():
    back = _et("10:42").isoformat(timespec="seconds")
    st, feed = _status([_sec_card("09:42", recovered_at=back)])
    assert st.red == []
    assert [(i.text, i.group) for i in st.notes] == [
        ("fixed itself: the SEC read for form_13d failed at 09:42 ET and a later read worked at 10:42 ET", "fixed")]
    assert st.notes[0].simple == "A read of the SEC's filings failed and a later one worked (today 7:42 AM)."
    html = inbox.page(_Src(feed), {}, NOW)
    assert plain.code_speak(html) == [], plain.code_speak(html)
    assert "A read of the SEC&#x27;s filings failed and a later one worked" in html or \
        "A read of the SEC's filings failed and a later one worked" in html
    # with no recovery it is an #urgent card like any other
    st, _ = _status([_sec_card("09:42")])
    assert [i.text for i in st.red] == ["#urgent at 09:42 ET: Main book: an error, action needed"]
    assert st.notes == []


def test_only_the_recovered_card_turns_grey():
    back = _et("10:42").isoformat(timespec="seconds")
    healed = _sec_card("09:42", recovered_at=back)
    other = _sec_card("13:05", "form_8k")                       # the same title, not recovered
    code = {**_sec_card("14:00"), "type": "ERROR:tick failed: KeyError: 'x'"}
    st, _ = _status([healed, other, code])
    assert len(st.red) == 1 and st.red[0].text == "#urgent at 14:00 ET: Main book: an error, action needed"
    assert healed not in st.red[0].facts and other in st.red[0].facts and code in st.red[0].facts
    assert [i.text for i in st.notes if i.group == "fixed"] == [
        "fixed itself: the SEC read for form_13d failed at 09:42 ET and a later read worked at 10:42 ET"]
    # a stamp on a card that is not a failed SEC read changes nothing
    st, _ = _status([{**code, "recovered_at": back}])
    assert len(st.red) == 1 and st.notes == []
    # two failures of one source that both recovered: one grey line, the newest
    st, _ = _status([healed, _sec_card("12:42", recovered_at=_et("13:42").isoformat(timespec="seconds"))])
    assert st.red == [] and [i.text for i in st.notes] == [
        "fixed itself: the SEC read for form_13d failed at 12:42 ET and a later read worked at 13:42 ET"]


# -- the feed marks the recovery from the run log --------------------------------------------------

def test_the_feed_marks_a_recovered_read_from_the_run_log(tmp_path):
    log = tmp_path / "run.log"
    log.write_text("\n".join(_log(("09:42", "ERROR source form_13d failed to fetch: EdgarError: HTTP 500"),
                                  ("10:42", "POLL form_13d ok items=0"),
                                  ("13:05", "ERROR source form_8k failed to fetch: ReadTimeout: timed out"))) + "\n",
                   encoding="utf-8")
    rows = [_sec_card("09:42"), _sec_card("13:05", "form_8k", "ReadTimeout"), _planner_card("08:47", NO_CONTRACT),
            _sec_card("09:42", day=27)]                         # older than the two days looked up
    feed_mod.sec_recoveries(rows, log, now=NOW)
    assert rows[0]["recovered_at"] == _et("10:42").isoformat(timespec="seconds")
    assert all("recovered_at" not in r for r in rows[1:])
    st, _ = _status(rows[:3])
    assert [i.text for i in st.red] == ["#urgent at 13:05 ET: Main book: an error, action needed"]


def test_a_long_log_is_read_from_its_tail(tmp_path, monkeypatch):
    lines = _log(("09:42", "ERROR source form_13d failed to fetch: EdgarError: HTTP 500"),
                 ("10:42", "POLL form_13d ok items=0"))
    log = tmp_path / "run.log"
    log.write_text("x" * 5000 + "\n" + "\n".join(lines) + "\n", encoding="utf-8")
    monkeypatch.setattr(feed_mod, "RUN_LOG_TAIL", 400)
    rows = [_sec_card("09:42")]
    feed_mod.sec_recoveries(rows, log, now=NOW)
    assert rows[0]["recovered_at"] == _et("10:42").isoformat(timespec="seconds")
    # a tail that cuts the ERROR line off finds nothing: red, never a guess
    monkeypatch.setattr(feed_mod, "RUN_LOG_TAIL", 60)
    rows = [_sec_card("09:42")]
    feed_mod.sec_recoveries(rows, log, now=NOW)
    assert "recovered_at" not in rows[0]


def test_an_unreadable_log_is_reported_and_marks_nothing(tmp_path):
    seen = []
    datahealth.reset()
    datahealth.set_sink(lambda source, message, urgent: seen.append((source, message)))
    try:
        rows = [_sec_card("09:42")]
        feed_mod.sec_recoveries(rows, tmp_path / "missing.log", now=NOW)
        assert "recovered_at" not in rows[0]
        assert seen and seen[0][0] == "dashboard feed" and "stays red" in seen[0][1]
        # with no failed SEC read on record the log is never opened, and nothing is reported
        seen.clear()
        feed_mod.sec_recoveries([_planner_card("08:47", NO_CONTRACT)], tmp_path / "missing.log", now=NOW)
        assert seen == []
    finally:
        datahealth.reset()
        datahealth.set_sink(None)


def test_the_alerts_section_runs_the_recovery_pass():
    assert 'sec_recoveries(rows, production / "run.log")' in inspect.getsource(feed_mod.alerts_section)
