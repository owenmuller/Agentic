"""Self-healing Tier 1 (human rulings 2026-12-10): T1-retry, T1-resolve,
T1-restart. T1-recheck is tested with the check runner
(tests/test_check_runner.py)."""
from __future__ import annotations

import ast
import importlib.util
import json
import re
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
import pytest

import datahealth
from datahealth.retry import PAUSES, Retrier
from signals.edgar import EdgarFetcherBase

ROOT = Path(__file__).resolve().parents[1]
NOW = datetime(2026, 12, 10, 15, 0, tzinfo=timezone.utc)


@pytest.fixture(autouse=True)
def _clean():
    datahealth.reset()
    datahealth.set_sink(None)
    yield
    datahealth.reset()
    datahealth.set_sink(None)


# -- T1-retry ------------------------------------------------------------------------------------

class Answer:
    def __init__(self, status_code):
        self.status_code = status_code


def _sequence(*steps):
    calls = []

    def fetch():
        step = steps[len(calls)]
        calls.append(step)
        if isinstance(step, BaseException):
            raise step
        return Answer(step)
    return fetch, calls


def test_a_read_failing_twice_then_succeeding_returns_the_answer_after_1s_and_4s():
    slept = []
    retry = Retrier("t", transient=(httpx.TransportError,), sleep=slept.append)
    fetch, calls = _sequence(503, httpx.ReadTimeout("slow"), 200)
    assert retry(fetch).status_code == 200
    assert len(calls) == 3 and slept == [1.0, 4.0] and list(PAUSES) == [1.0, 4.0]
    assert not retry.degraded and retry.recovered == 1


def test_three_failures_give_up_and_the_next_read_tries_once_until_one_succeeds():
    slept = []
    retry = Retrier("t", transient=(httpx.TransportError,), sleep=slept.append)
    fetch, calls = _sequence(500, 500, 502)
    assert retry(fetch).status_code == 502 and len(calls) == 3 and retry.degraded
    fetch, calls = _sequence(503)                     # the outage rule: one attempt
    assert retry(fetch).status_code == 503 and len(calls) == 1 and len(slept) == 2
    fetch, calls = _sequence(200)
    assert retry(fetch).status_code == 200 and not retry.degraded
    fetch, calls = _sequence(500, 200)                # back to three attempts
    assert retry(fetch).status_code == 200 and len(calls) == 2


def test_a_transport_error_on_every_attempt_is_raised_and_an_answer_is_never_retried():
    retry = Retrier("t", transient=(httpx.TransportError,), sleep=lambda s: None)
    fetch, calls = _sequence(httpx.ConnectError("x"), httpx.ConnectError("x"), httpx.ConnectError("x"))
    with pytest.raises(httpx.ConnectError):
        retry(fetch)
    assert len(calls) == 3
    for status in (200, 404, 403):
        fetch, calls = _sequence(status)
        assert retry(fetch).status_code == status and len(calls) == 1
    fetch, calls = _sequence(ValueError("a bug"), 200)
    with pytest.raises(ValueError):                   # not transient: raised at once
        retry(fetch)
    assert len(calls) == 1


def _edgar(handler):
    slept = []
    base = EdgarFetcherBase(httpx.Client(transport=httpx.MockTransport(handler)), sleeper=slept.append,
                            min_request_interval=0)
    return base, slept


def test_an_edgar_read_failing_twice_then_succeeding_raises_no_card():
    cards, calls = [], []
    datahealth.set_sink(lambda source, message, urgent: cards.append(source))

    def handler(request):
        calls.append(1)
        if len(calls) == 1:
            raise httpx.ReadTimeout("slow", request=request)
        return httpx.Response(500 if len(calls) == 2 else 200, text="ok")
    base, slept = _edgar(handler)
    assert base._get("https://www.sec.gov/x", "me@example.com").status_code == 200
    assert len(calls) == 3 and slept == [1.0, 4.0] and cards == []


def test_a_form4_document_timing_out_on_every_attempt_is_a_refused_document_not_a_failed_poll():
    from signals.form4 import Form4InsiderFetcher as Form4Fetcher

    cards = []
    datahealth.set_sink(lambda source, message, urgent: cards.append((source, message)))

    def handler(request):
        raise httpx.ReadTimeout("slow", request=request)
    fetcher = Form4Fetcher(httpx.Client(transport=httpx.MockTransport(handler)), sleeper=lambda s: None,
                           min_request_interval=0)
    from signals.edgar import FetchFailed
    with pytest.raises(FetchFailed):                  # a timeout is a refused document, not a failed poll
        fetcher._fetch_document("0000000000-26-000001", "320193", "me@example.com")


def test_the_retry_lives_in_the_stdlib_leaf():
    tree = ast.parse((ROOT / "src" / "datahealth" / "retry.py").read_text(encoding="utf-8"))
    imported = {(n.module or "").split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)} | {
        a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    assert imported <= {"__future__", "logging", "time", "typing"}


# -- T1-resolve ------------------------------------------------------------------------------------

def _sinks():
    cards, back = [], []

    def sink(source, message, urgent):
        cards.append((source, message))
    sink.resolved = lambda source, key: back.append((source, key))
    datahealth.set_sink(sink)
    return cards, back


def test_a_gap_clears_after_two_good_reads_in_a_row_and_only_once():
    cards, back = _sinks()
    assert not datahealth.ok("form_8k")              # never reported: nothing to clear
    datahealth.report("form_8k", "8-K document fetches are failing")
    assert not datahealth.ok("form_8k")
    datahealth.report("form_8k", "failing again")    # a failure in between starts the count again
    assert not datahealth.ok("form_8k")
    assert datahealth.ok("form_8k") and back == [("form_8k", "")]
    assert not datahealth.ok("form_8k") and not datahealth.ok("form_8k") and len(back) == 1


def test_a_keyed_gap_clears_only_for_its_own_key():
    cards, back = _sinks()
    datahealth.report("Alpaca quotes", "no usable quote for MSB", key="MSB")
    datahealth.ok("Alpaca quotes", key="EPD")
    datahealth.ok("Alpaca quotes", key="EPD")
    datahealth.ok("Alpaca quotes")
    datahealth.ok("Alpaca quotes")
    assert back == []
    datahealth.ok("Alpaca quotes", key="MSB")
    datahealth.ok("Alpaca quotes", key="MSB")
    assert back == [("Alpaca quotes", "MSB")]


def test_a_gap_that_returns_after_it_cleared_is_carded_past_the_burst_limit():
    cards, back = _sinks()
    for _ in range(datahealth.BURST + 2):
        datahealth.report("form4_insiders", "documents failing")
    assert len(cards) == datahealth.BURST
    datahealth.ok("form4_insiders")
    datahealth.ok("form4_insiders")
    datahealth.report("form4_insiders", "failing once more")
    assert len(cards) == datahealth.BURST + 1        # never a "fixed" line over a live gap
    datahealth.report("form4_insiders", "and again")
    assert len(cards) == datahealth.BURST + 1        # back under the burst limit


def test_the_alerter_writes_a_resolved_row_and_sends_nothing(tmp_path):
    from execution.alerts import Alerter

    sent = []
    alerter = Alerter(sender=lambda subject, body: sent.append(subject), ledger_path=tmp_path / "ledger.jsonl",
                      clock=lambda: NOW)
    alerter.resolved("Main book", "Alpaca quotes", "MSB")
    alerter.close()
    row = json.loads((tmp_path / "ledger.jsonl").read_text().splitlines()[0])
    assert sent == [] and row["resolves"] == "Alpaca quotes" and row["key"] == "MSB"
    assert row["type"] == "RESOLVED:Alpaca quotes:MSB" and row["title"] == "Main book: data back (Alpaca quotes (MSB))"
    assert row["delivered"] and row["channel"] == "none"


def test_the_main_session_routes_a_cleared_gap_to_the_alerter():
    from orchestrator.__main__ import session_data_sink, session_observer

    notes, resolved = [], []

    class Log:
        def note(self, event, detail=""):
            notes.append((event, detail))
            observe(event, detail)

    class FakeAlerter:
        def resolved(self, account, source, key=""):
            resolved.append((account, source, key))

        def card(self, key, card):
            pass
    observe = session_observer(FakeAlerter())
    sink = session_data_sink(Log())
    datahealth.set_sink(sink)
    datahealth.report("form_8k", "failing")
    datahealth.ok("form_8k")
    datahealth.ok("form_8k")
    assert ("DATA-BACK", "form_8k|") in notes and resolved == [("Main book", "form_8k", "")]


# -- the Digest ------------------------------------------------------------------------------------

def _gap(at, source="form_8k", *, ledger="main", channel="#reports", what="8-K document fetches are failing"):
    return {"at": at.isoformat(timespec="seconds"), "source": ledger, "channel": channel, "tier": "daily",
            "type": f"DATA:{source}: {what}"[:65], "title": f"Main book: data missing ({source}), worth a look",
            "delivered": True}


def _back(at, source="form_8k", key="", ledger="main"):
    return {"at": at.isoformat(timespec="seconds"), "source": ledger, "channel": "none", "tier": "resolved",
            "type": f"RESOLVED:{source}", "title": "Main book: data back", "delivered": True,
            "resolves": source, "key": key}


def _status(alerts, **extra):
    from dashboard import digest

    feed = {"alerts": sorted(alerts, key=lambda a: a["at"], reverse=True),
            "written_at": NOW.isoformat(), **extra}
    return digest.status(feed, NOW)


def test_a_gap_that_cleared_is_a_grey_fixed_line_not_red():
    t = NOW - timedelta(hours=2)
    st = _status([_gap(t), _gap(t + timedelta(minutes=5)), _back(t + timedelta(minutes=20))])
    assert not [i for i in st.red if "Data gap" in i.text]
    fixed = [i.text for i in st.notes if i.text.startswith("fixed itself")]
    assert fixed and "form_8k data back at" in fixed[0] and "after 2 cards" in fixed[0]


def test_a_gap_carded_after_its_resolution_stays_red():
    t = NOW - timedelta(hours=2)
    st = _status([_gap(t), _back(t + timedelta(minutes=20)), _gap(t + timedelta(minutes=40))])
    assert [i for i in st.red if "Data gap (main)" in i.text]


def test_urgent_gaps_and_the_live_accounts_gaps_never_clear_themselves():
    t = NOW - timedelta(hours=2)
    st = _status([_gap(t, channel="#urgent"), _back(t + timedelta(minutes=20))])
    assert [i for i in st.red if "Data gap" in i.text]
    st = _status([_gap(t, ledger="live-mirror"), _back(t + timedelta(minutes=20), ledger="live-mirror")])
    assert [i for i in st.red if "Data gap (live-mirror)" in i.text]


def test_a_quote_back_for_one_symbol_does_not_clear_another():
    t = NOW - timedelta(hours=2)
    msb = _gap(t, "Alpaca quotes", what="no usable quote for MSB for 15 minutes in")
    epd = _gap(t, "Alpaca quotes", what="no usable quote for EPD for 15 minutes in")
    st = _status([msb, epd, _back(t + timedelta(minutes=30), "Alpaca quotes", key="EPD")])
    assert [i for i in st.red if "Data gap" in i.text and "(1 cards)" not in i.text]
    assert any("Alpaca quotes (EPD) data back" in i.text for i in st.notes)


def test_restarts_and_rechecks_that_fixed_something_are_grey_lines():
    rows = [{"at": (NOW - timedelta(hours=1)).isoformat(), "id": "T1-restart", "target": "agentic-weekly.service",
             "outcome": "fixed", "text": "agentic-weekly failed (exit-code) and ran cleanly after a restart"},
            {"at": (NOW - timedelta(hours=1)).isoformat(), "id": "T1-restart", "target": "agentic-earnings.service",
             "outcome": "restarted", "text": "agentic-earnings failed; restarted once"},
            {"at": (NOW - timedelta(days=2)).isoformat(), "id": "T1-recheck", "target": "check-x",
             "outcome": "fixed", "text": "old"}]
    st = _status([], selfheal=rows)
    texts = [i.text for i in st.notes]
    assert "fixed itself: agentic-weekly failed (exit-code) and ran cleanly after a restart" in texts
    assert not any("agentic-earnings" in t or t.endswith("old") for t in texts)


# -- T1-restart --------------------------------------------------------------------------------------

spec = importlib.util.spec_from_file_location("fixer", ROOT / "ops" / "fixer" / "fixer.py")
fixer = importlib.util.module_from_spec(spec)
sys.modules["fixer"] = fixer
spec.loader.exec_module(fixer)


class FakeSystemctl:
    def __init__(self):
        self.units = {u: ("inactive", "success", "1") for u in fixer.UNITS}
        self.restarts = []
        self.refuse = False

    def __call__(self, args):
        if args[0] == "show":
            active, result, since = self.units[args[1]]
            return 0, f"LoadState=loaded\nActiveState={active}\nResult={result}\nStateChangeTimestampMonotonic={since}\n"
        if args[0] == "restart":
            assert args[1] == "--no-block"
            if self.refuse:
                return 1, "Access denied"
            self.restarts.append(args[2])
            return 0, ""
        raise AssertionError(args)


def _at(hour, minute=0, day=10):
    return datetime(2026, 12, day, hour, minute, tzinfo=timezone(timedelta(hours=-5)))


def test_a_failed_unit_is_restarted_once_and_a_second_failure_is_left_for_a_human(tmp_path):
    ctl = FakeSystemctl()
    ctl.units["agentic-weekly.service"] = ("failed", "exit-code", "100")
    rows = fixer.run_once(_at(17, 5), tmp_path, ctl)
    assert ctl.restarts == ["agentic-weekly.service"] and rows[0]["outcome"] == "restarted"
    assert fixer.run_once(_at(17, 10), tmp_path, ctl) == [] and len(ctl.restarts) == 1   # same failure
    ctl.units["agentic-weekly.service"] = ("failed", "exit-code", "200")                  # failed again
    rows = fixer.run_once(_at(17, 15), tmp_path, ctl)
    assert len(ctl.restarts) == 1 and rows[0]["outcome"] == "failed again"
    assert fixer.run_once(_at(9, 0, day=11), tmp_path, ctl) == [] and len(ctl.restarts) == 1  # not retried next day
    log = [json.loads(line) for line in (tmp_path / "actions.jsonl").read_text().splitlines()]
    assert [r["outcome"] for r in log] == ["restarted", "failed again"]


def test_a_restart_that_worked_is_logged_as_fixed_once(tmp_path):
    ctl = FakeSystemctl()
    ctl.units["agentic-earnings.service"] = ("failed", "exit-code", "100")
    fixer.run_once(_at(16, 35), tmp_path, ctl)
    ctl.units["agentic-earnings.service"] = ("inactive", "success", "300")
    rows = fixer.run_once(_at(16, 40), tmp_path, ctl)
    assert [r["outcome"] for r in rows] == ["fixed"] and "ran cleanly after a restart" in rows[0]["text"]
    assert fixer.run_once(_at(16, 45), tmp_path, ctl) == []


def test_one_restart_a_unit_a_day(tmp_path):
    ctl = FakeSystemctl()
    ctl.units["agentic-momentum.service"] = ("failed", "exit-code", "100")
    fixer.run_once(_at(7, 35), tmp_path, ctl)
    ctl.units["agentic-momentum.service"] = ("inactive", "success", "150")
    fixer.run_once(_at(7, 40), tmp_path, ctl)
    ctl.units["agentic-momentum.service"] = ("failed", "exit-code", "400")                # the evening run fails
    rows = fixer.run_once(_at(18, 35), tmp_path, ctl)
    assert len(ctl.restarts) == 1 and rows[0]["outcome"] == "failed again" and "one a day" in rows[0]["text"]
    ctl.units["agentic-momentum.service"] = ("failed", "exit-code", "500")                # next day: a new failure
    fixer.run_once(_at(7, 35, day=11), tmp_path, ctl)
    assert len(ctl.restarts) == 2


def test_the_ai_prep_unit_is_never_restarted_inside_the_trading_window(tmp_path):
    ctl = FakeSystemctl()
    ctl.units["agentic-lab-ai-prep.service"] = ("failed", "exit-code", "100")
    assert fixer.run_once(_at(10, 0), tmp_path, ctl) == [] and ctl.restarts == []
    fixer.run_once(_at(16, 10), tmp_path, ctl)
    assert ctl.restarts == ["agentic-lab-ai-prep.service"]


def test_a_refused_restart_is_logged_and_not_tried_again(tmp_path):
    ctl = FakeSystemctl()
    ctl.refuse = True
    ctl.units["trading-dashboard.service"] = ("failed", "exit-code", "100")
    rows = fixer.run_once(_at(20, 0), tmp_path, ctl)
    assert rows[0]["outcome"] == "refused" and fixer.run_once(_at(20, 5), tmp_path, ctl) == []


def test_the_allowlist_holds_no_trading_unit_and_matches_the_polkit_rule():
    for unit in fixer.UNITS:
        assert not re.search(r"ai-trader|live-mirror|agentic-paper|ladder|fixer", unit), unit
    rule = (ROOT / "ops" / "fixer" / "50-agentic-fixer.rules").read_text(encoding="utf-8")
    assert set(re.findall(r'"([\w.-]+\.service)"', rule)) == set(fixer.UNITS)
    assert 'verb == "restart" && allowed.indexOf(unit) >= 0' in rule and "polkit.Result.NO" in rule
    assert 'verb == "start" && /^agentic-action@[0-9a-f]{32}\\.service$/.test(unit)' in rule
    unit = (ROOT / "ops" / "fixer" / "agentic-fixer.service").read_text(encoding="utf-8")
    assert "User=fixer" in unit and "/usr/local/lib/agentic-fixer/fixer.py" in unit
    assert "PAPER_MODE" not in unit and "LIVE_TRADING" not in unit and "EnvironmentFile" not in unit


def test_the_fixer_is_stdlib_only():
    tree = ast.parse((ROOT / "ops" / "fixer" / "fixer.py").read_text(encoding="utf-8"))
    imported = {(n.module or "").split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom)} | {
        a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    assert imported <= {"__future__", "json", "subprocess", "sys", "dataclasses", "datetime", "pathlib", "typing",
                        "zoneinfo", "base64", "hashlib", "hmac", "re", "struct", "os", "time", "decimal"}


# -- the authenticator (step 5a) ---------------------------------------------------------------

RFC_SECRET = "GEZDGNBVGY3TQOJQGEZDGNBVGY3TQOJQ"      # base32 of b"12345678901234567890" (RFC 6238, SHA-1)


@pytest.mark.parametrize("at,code", [(59, "287082"), (1111111109, "081804"), (1234567890, "005924"),
                                     (2000000000, "279037")])
def test_the_authenticator_matches_rfc_6238(at, code):
    assert fixer.totp_at(RFC_SECRET, at // 30) == code
    assert fixer.totp_match(RFC_SECRET, code, at) == at // 30


def test_a_code_is_good_for_one_step_either_side_and_only_once():
    at = 1234567890
    now = fixer.totp_at(RFC_SECRET, at // 30)
    assert fixer.totp_match(RFC_SECRET, now, at + 30) == at // 30          # the phone's clock a step behind
    assert fixer.totp_match(RFC_SECRET, now, at - 30) == at // 30          # or ahead
    assert fixer.totp_match(RFC_SECRET, now, at + 61) is None             # two steps: too late
    assert fixer.totp_match(RFC_SECRET, now, at, used=[at // 30]) is None  # spent
    for bad in ("", "12345", "1234567", "12345a", " 005924", None):
        assert fixer.totp_match(RFC_SECRET, bad, at) is None


def test_the_code_check_reads_the_fixers_key_and_says_so_when_it_cannot(tmp_path):
    key = tmp_path / "totp.key"
    assert fixer.totp_check("005924", 1234567890, key)[0] == 2
    key.write_text(RFC_SECRET + "\n", encoding="ascii")
    assert fixer.totp_check("005924", 1234567890, key) == (0, "ok: the code matches")
    assert fixer.totp_check("005925", 1234567890, key)[0] == 1


def test_the_enrolment_never_replaces_a_key_and_leaves_it_to_the_fixer_alone():
    script = (ROOT / "ops" / "fixer" / "totp_enroll.sh").read_text(encoding="utf-8")
    assert 'if [ -e "$K" ]; then' in script and "not replaced" in script
    assert "install -d -m 0700 -o fixer -g fixer /etc/agentic-fixer" in script
    assert 'chown fixer:fixer "$K"' in script and 'chmod 0400 "$K"' in script and "umask 077" in script
    assert "os.urandom(20)" in script
    assert fixer.TOTP_KEY == Path("/etc/agentic-fixer/totp.key")
