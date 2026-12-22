"""The balance-sheet stress flag (human ruling 2026-12-21, improvement plan
item 6): LOG ONLY, point in time by filing date, never a guess."""
from __future__ import annotations

import json
from datetime import date, timedelta
from pathlib import Path

import pytest

from momentum import balance
from orchestrator import balance_flags

SRC = Path(__file__).resolve().parents[1] / "src"
QUARTER_ENDS = {1: (3, 31), 2: (6, 30), 3: (9, 30), 4: (12, 31)}
DAY = "2026-11-15"


def _end(year: int, quarter: int) -> str:
    month, day = QUARTER_ENDS[quarter]
    return date(year, month, day).isoformat()


def _filed(end: str) -> str:
    return (date.fromisoformat(end) + timedelta(days=35)).isoformat()


def instants(values: dict) -> list:
    """``{(year, quarter): value}`` -> balance-sheet rows, each filed 35 days after its date."""
    return [[None, _end(y, q), _filed(_end(y, q)), v] for (y, q), v in sorted(values.items())]


def flows(values: dict) -> list:
    """``{(year, quarter): the quarter's own figure}`` -> the rows a calendar-year
    filer reports: the quarter alone, the year to date, and the full year in Q4."""
    rows = []
    for (year, quarter), value in sorted(values.items()):
        end = _end(year, quarter)
        start = date(year, 3 * quarter - 2, 1).isoformat()
        to_date = sum(values.get((year, q), 0) for q in range(1, quarter + 1))
        if quarter < 4:
            rows.append([start, end, _filed(end), value])
        if quarter > 1:
            rows.append([f"{year}-01-01", end, _filed(end), to_date])
    return rows


def steady(per_quarter: float, growth: float = 0.0) -> dict:
    """Twelve quarters, 2024-2026 Q3; from 2025 Q4 on each is ``1 + growth`` times a year before."""
    out = {}
    for year in (2024, 2025, 2026):
        for quarter in (1, 2, 3, 4):
            if (year, quarter) > (2026, 3):
                continue
            grown = (year, quarter) >= (2025, 4)
            out[(year, quarter)] = per_quarter * ((1 + growth) if grown else 1.0)
    return out


def company(*, assets=(1000.0, 1000.0), debt=(300.0, 300.0), revenue_growth=0.0, capex=(10.0, 10.0),
            revenue_tag="Revenues", debt_tag="LongTermDebt") -> dict:
    """A calendar-year filer read on ``DAY``: (a year ago, now) for assets and
    debt at 2025-09-30 and 2026-09-30, per-quarter capital spending (before, after)."""
    spend = {key: (capex[1] if key >= (2025, 4) else capex[0]) for key in steady(1.0)}
    return {
        "Assets": instants({(2025, 3): assets[0], (2025, 4): assets[0], (2026, 3): assets[1]}),
        debt_tag: instants({(2025, 3): debt[0], (2026, 3): debt[1]}),
        revenue_tag: flows(steady(100.0, revenue_growth)),
        "PaymentsToAcquirePropertyPlantAndEquipment": flows(spend),
    }


# -- point in time ----------------------------------------------------------------------------


def test_a_fact_counts_only_once_its_filing_is_public():
    rows = [[None, "2026-09-30", "2026-11-02", 500.0], [None, "2026-06-30", "2026-08-03", 400.0]]
    assert balance.known(rows, "2026-11-01") == {(None, "2026-06-30"): 400.0}
    assert balance.known(rows, "2026-11-02")[(None, "2026-09-30")] == 500.0


def test_a_restatement_replaces_the_figure_from_its_own_filing_date():
    rows = [[None, "2025-12-31", "2026-02-10", 100.0], [None, "2025-12-31", "2026-08-03", 90.0]]
    assert balance.known(rows, "2026-03-01") == {(None, "2025-12-31"): 100.0}
    assert balance.known(rows, "2026-09-01") == {(None, "2025-12-31"): 90.0}


def test_the_reading_is_point_in_time():
    facts = company(assets=(1000.0, 1500.0))
    before = balance.read(facts, "2026-11-03")  # the 2026-09-30 balance sheet is filed 2026-11-04
    after = balance.read(facts, "2026-11-04")
    assert before.period_end == "2025-12-31" and after.period_end == "2026-09-30"


# -- the trailing year ------------------------------------------------------------------------


def test_trailing_year_is_the_full_year_at_a_fiscal_year_end():
    periods = balance.known(flows(steady(100.0)), DAY)
    assert balance.trailing_year(periods, "2025-12-31") == pytest.approx(400.0)


def test_trailing_year_is_last_year_plus_this_year_to_date_less_the_same_stretch_before():
    values = steady(100.0)
    values.update({(2026, 1): 130.0, (2026, 2): 140.0, (2026, 3): 150.0, (2025, 4): 120.0})
    periods = balance.known(flows(values), DAY)
    assert balance.trailing_year(periods, "2026-09-30") == pytest.approx(120.0 + 130.0 + 140.0 + 150.0)


def test_trailing_year_is_none_when_a_piece_is_missing_never_a_partial_sum():
    rows = [row for row in flows(steady(100.0)) if not (row[0] == "2025-01-01" and row[1] == "2025-12-31")]
    assert balance.trailing_year(balance.known(rows, DAY), "2026-09-30") is None
    assert balance.trailing_year(balance.known(flows(steady(100.0)), DAY), "2026-08-31") is None


def test_the_year_before_is_never_the_nearest_at_any_distance():
    assert balance.year_before(["2025-06-30", "2025-12-31"], "2026-09-30") is None
    assert balance.year_before(["2025-09-27", "2025-12-31"], "2026-09-26") == "2025-09-27"


# -- the three tests --------------------------------------------------------------------------


def test_a_steady_company_is_clear():
    reading = balance.read(company(), DAY)
    assert reading.status == "clear" and reading.flags == () and reading.unmeasured == ()
    assert reading.revenue == pytest.approx(400.0) and reading.revenue_growth == pytest.approx(0.0)


def test_assets_that_outran_revenue_are_flagged():
    reading = balance.read(company(assets=(1000.0, 1300.0), revenue_growth=0.05), DAY)
    assert reading.flags == ("assets_outran_revenue",) and reading.status == "flagged"
    assert reading.asset_growth == pytest.approx(0.30)


def test_fast_growth_matched_by_revenue_is_not_flagged():
    reading = balance.read(company(assets=(1000.0, 1300.0), debt=(300.0, 390.0), revenue_growth=0.25), DAY)
    assert reading.status == "clear"


def test_growth_under_the_floor_is_not_flagged_even_with_falling_revenue():
    reading = balance.read(company(assets=(1000.0, 1150.0), revenue_growth=-0.20), DAY)
    assert "assets_outran_revenue" not in reading.flags


def test_debt_that_outran_revenue_is_flagged_only_when_it_is_material():
    material = balance.read(company(debt=(300.0, 450.0)), DAY)
    assert material.flags == ("debt_outran_revenue",)
    small = balance.read(company(debt=(20.0, 60.0)), DAY)  # 6% of assets: under the 10% floor
    assert small.status == "clear" and small.debt_growth == pytest.approx(2.0)


def test_a_capex_surge_without_revenue_growth_is_flagged():
    reading = balance.read(company(capex=(10.0, 16.0)), DAY)  # +60% on flat revenue, 16% of revenue
    assert reading.flags == ("capex_surge_no_growth",)
    growing = balance.read(company(capex=(10.0, 16.0), revenue_growth=0.10), DAY)
    assert growing.status == "clear"
    tiny = balance.read(company(capex=(1.0, 2.0)), DAY)  # 2% of revenue: under the 5% floor
    assert tiny.status == "clear"


def test_a_missing_figure_is_never_guessed():
    facts = company(assets=(1000.0, 1300.0))
    del facts["LongTermDebt"]
    reading = balance.read(facts, DAY)
    assert reading.status == "flagged" and "debt" in reading.unmeasured and reading.debt is None
    facts = company()
    del facts["PaymentsToAcquirePropertyPlantAndEquipment"]
    partial = balance.read(facts, DAY)
    assert partial.status == "partial" and "capex_surge_no_growth" in partial.reason
    facts = company()
    del facts["Revenues"]
    assert balance.read(facts, DAY).status == "unmeasured"  # every test needs revenue


def test_no_facts_a_stale_balance_sheet_and_no_year_ago_figure_are_unmeasured():
    assert balance.read({}, DAY).status == "unmeasured"
    assert balance.read(None, DAY).status == "unmeasured"
    stale = balance.read(company(), "2027-06-01")
    assert stale.status == "unmeasured" and "days old" in stale.reason
    new = company()
    new["Assets"] = instants({(2026, 2): 900.0, (2026, 3): 1000.0})  # a new registrant: no year-ago date
    reading = balance.read(new, DAY)
    assert reading.asset_growth is None and "assets" in reading.unmeasured


def test_debt_growth_from_zero_is_unmeasured_not_infinite():
    reading = balance.read(company(debt=(0.0, 400.0)), DAY)
    assert reading.debt_growth is None and "debt" in reading.unmeasured and reading.flags == ()


def test_total_revenue_is_the_largest_revenue_tag():
    facts = company()
    facts["RevenueFromContractWithCustomerExcludingAssessedTax"] = flows(steady(25.0))
    reading = balance.read(facts, DAY)
    assert reading.revenue_tag == "Revenues" and reading.revenue == pytest.approx(400.0)


def test_a_company_that_switches_revenue_tags_is_read_from_both_and_logged_as_merged():
    """CMI, FISV (2026-12): the year is filed under ``Revenues``, the quarters
    under the contract-revenue tag, with the same figures where both exist."""
    rows = flows(steady(100.0, 0.10))
    facts = company()
    facts["Revenues"] = [row for row in rows if row[1] <= "2025-12-31"]                  # the 10-K's tag
    facts["RevenueFromContractWithCustomerExcludingAssessedTax"] = [
        row for row in rows if row[1] >= "2025-01-01" and not (row[0] == "2025-01-01" and row[1] == "2025-12-31")]
    reading = balance.read(facts, DAY)
    assert reading.revenue_tag == balance.MERGED
    assert reading.revenue == pytest.approx(440.0) and reading.revenue_growth == pytest.approx(0.10)


def test_a_single_tag_that_carries_every_piece_is_never_merged():
    facts = company(revenue_growth=0.10)
    facts["RevenueFromContractWithCustomerExcludingAssessedTax"] = flows(steady(25.0))  # a part, complete
    reading = balance.read(facts, DAY)
    assert reading.revenue_tag == "Revenues" and reading.revenue == pytest.approx(440.0)


def test_a_quarter_reported_under_two_end_dates_still_finds_its_year_before():
    """WAT (2026-12): fiscal quarters end on a Saturday, and the same quarter
    is also tagged to the calendar date, which carries no year to date."""
    rows = [["2024-01-01", "2024-12-31", "2025-02-20", 380.0], ["2024-01-01", "2024-09-28", "2024-11-01", 280.0],
            ["2025-01-01", "2025-12-31", "2026-02-20", 400.0], ["2025-01-01", "2025-09-27", "2025-11-01", 290.0],
            ["2025-07-01", "2025-09-30", "2026-11-05", 95.0],   # the calendar-dated twin: a quarter alone
            ["2026-01-01", "2026-10-03", "2026-11-05", 310.0]]
    periods = balance.known(rows, DAY)
    assert balance.year_before(["2025-09-27", "2025-09-30"], "2026-10-03") == "2025-09-30"  # the nearest ...
    assert balance.trailing_year(periods, "2025-09-30") is None                              # ... has no year
    assert balance.flow_pair(periods, "2026-10-03") == pytest.approx((400.0 + 310.0 - 290.0, 380.0 + 290.0 - 280.0))


def test_one_debt_definition_on_both_dates():
    facts = company(debt_tag="LongTermDebtNoncurrent")
    facts["LongTermDebt"] = instants({(2026, 3): 500.0})  # the broader tag has no year-ago figure
    reading = balance.read(facts, DAY)
    assert reading.debt_tag == "LongTermDebtNoncurrent" and reading.debt_growth == pytest.approx(0.0)


def test_the_row_is_plain_json():
    row = balance.read(company(assets=(1000.0, 1300.0)), DAY).row()
    assert json.loads(json.dumps(row))["flags"] == ["assets_outran_revenue"]


# -- snapshots and grading --------------------------------------------------------------------

MEMBERS = [dict(symbol="AAA", cik=1, sector="Tech"), dict(symbol="BBB", cik=2, sector="Shops"),
           dict(symbol="CCC", cik=3, sector="Shops")]
FACTS = {1: company(assets=(1000.0, 1400.0)), 2: company(), 3: None}


def test_a_failed_fetch_gets_no_row_and_is_listed():
    snap = balance_flags.snapshot(MEMBERS, FACTS.get, DAY)
    assert snap["fetch_failed"] == ["CCC"] and [row["symbol"] for row in snap["names"]] == ["AAA", "BBB"]
    tally = balance_flags.counts(snap)
    assert tally["flagged"] == 1 and tally["clear"] == 1 and tally["flagged_names"] == ["AAA"]
    assert snap["version"] == "v1" and snap["thresholds"]["growth_min"] == 0.20


def _snap(day: str, statuses: dict) -> dict:
    return dict(as_of=day, names=[dict(symbol=symbol, status=status,
                                       flags=["assets_outran_revenue"] if status == "flagged" else [])
                                  for symbol, status in statuses.items()])


def test_a_flagged_company_counts_once_per_unbroken_run():
    snaps = [_snap("2026-01-02", {"AAA": "flagged", "BBB": "clear"}),
             _snap("2026-01-09", {"AAA": "flagged", "BBB": "flagged"}),
             _snap("2026-01-16", {"BBB": "clear"}),                      # AAA missing: breaks no run
             _snap("2026-01-23", {"AAA": "flagged", "BBB": "clear"}),
             _snap("2026-01-30", {"AAA": "clear", "BBB": "clear"}),
             _snap("2026-02-06", {"AAA": "flagged", "BBB": "clear"})]
    found = [(e["as_of"], e["symbol"]) for e in balance_flags.episodes(snaps)]
    assert found == [("2026-01-02", "AAA"), ("2026-01-09", "BBB"), ("2026-02-06", "AAA")]
    assert balance_flags.episodes(snaps)[0]["first_log"] is True


def _sessions(count: int) -> list[str]:
    out, day = [], date(2026, 1, 2)
    while len(out) < count:
        if day.weekday() < 5:
            out.append(day.isoformat())
        day += timedelta(days=1)
    return out


def test_grading_enters_after_the_snapshot_and_compares_with_peers_and_spy():
    sessions = _sessions(30)
    as_of, entry, leave = sessions[0], sessions[1], sessions[21]
    closes = {"AAA": {entry: 100.0, leave: 90.0}, "BBB": {entry: 50.0, leave: 55.0},
              "CCC": {entry: 10.0, leave: 10.0}, "SPY": {entry: 400.0, leave: 420.0}}
    snaps = [_snap(as_of, {"AAA": "flagged", "BBB": "clear", "CCC": "partial"})]
    graded = balance_flags.grade(snaps, sessions, lambda symbol: closes.get(symbol, {}))
    twenty = graded["20"]
    assert twenty["n"] == 1 and twenty["episodes"][0]["entry"] == entry
    assert twenty["mean_vs_peers"] == pytest.approx(-0.10 - 0.05) and twenty["mean_vs_spy"] == pytest.approx(-0.15)
    assert twenty["lagged_peers"] == 1 and twenty["interval_vs_peers"] is None  # under 20: no interval
    assert graded["60"]["n"] == 0 and graded["60"]["pending"] == 1


def test_a_company_that_stopped_trading_keeps_its_last_close():
    assert balance_flags._held({"2026-01-05": 100.0, "2026-01-12": 60.0}, "2026-01-05", "2026-02-02") == pytest.approx(-0.4)
    assert balance_flags._held({"2026-01-12": 60.0}, "2026-01-05", "2026-02-02") is None


def test_an_interval_is_stated_only_from_twenty():
    assert balance_flags._interval([0.01] * 19, 20) is None
    low, high = balance_flags._interval([-0.02, 0.0] * 10, 20)
    assert low < -0.01 < high


def _closes(symbol: str) -> dict:
    return {}


def test_the_step_writes_one_snapshot_a_day_and_the_report(tmp_path):
    cards, calls = [], []

    def facts_for(cik):
        calls.append(cik)
        return FACTS.get(cik)

    rep = balance_flags.step(tmp_path, MEMBERS, facts_for, DAY, [DAY], _closes, lambda text: None,
                             lambda source, message: cards.append((source, message)))
    assert balance_flags.covers(tmp_path, DAY) and rep["latest"]["flagged"] == 1 and rep["snapshots"] == 1
    assert cards and "1 of 3" in cards[0][1]  # a third unread is over the 2% line
    assert json.loads((tmp_path / "report.json").read_text())["started"] == DAY
    before = len(calls)
    balance_flags.step(tmp_path, MEMBERS, facts_for, DAY, [DAY], _closes, lambda text: None, lambda s, m: None)
    assert len(calls) == before  # a day already written is never redone
    assert balance_flags.earliest(tmp_path) == DAY


def test_a_total_failure_writes_nothing_so_the_next_run_tries_again(tmp_path):
    cards = []
    with pytest.raises(RuntimeError):
        balance_flags.step(tmp_path, MEMBERS, lambda cik: None, DAY, [DAY], _closes, lambda text: None,
                           lambda source, message: cards.append(message))
    assert not balance_flags.covers(tmp_path, DAY) and "no snapshot written" in cards[0]
    with pytest.raises(RuntimeError):
        balance_flags.step(tmp_path, [], FACTS.get, DAY, [DAY], _closes, lambda text: None,
                           lambda source, message: cards.append(message))
    assert not balance_flags.covers(tmp_path, DAY) and len(cards) == 2


def test_the_weekly_lines_state_what_was_measured_and_no_comparison_before_twenty(tmp_path):
    assert "no snapshot yet" in balance_flags.lines(None)[0]
    rep = balance_flags.step(tmp_path, MEMBERS[:2], FACTS.get, DAY, [DAY], _closes, lambda text: None,
                             lambda s, m: None)
    text = "\n".join(balance_flags.lines(rep))
    assert "2 companies read, 1 flagged (assets 1, debt 0, capital spending 0)" in text
    assert "0 of the 20 flagged companies needed before any comparison" in text
    rep["horizons"]["20"].update(n=20, mean_vs_peers=-0.021, mean_vs_spy=-0.01, lagged_peers=13,
                                 interval_vs_peers=[-0.04, -0.002])
    assert "-2.10% against the companies not flagged (95% -4.00% to -0.20%)" in "\n".join(balance_flags.lines(rep))


def test_the_momentum_weekly_carries_the_lines(tmp_path):
    from orchestrator import momentum_report

    directory = tmp_path / "momentum"
    directory.mkdir()
    assert momentum_report.balance_lines(directory) == []  # before the first snapshot: nothing
    balance_flags.step(tmp_path / "balance", MEMBERS[:2], FACTS.get, DAY, [DAY], _closes, lambda text: None,
                       lambda s, m: None)
    assert "2 companies read" in momentum_report.balance_lines(directory)[0]
    report = momentum_report.Report(started="2026-10-15", balance=momentum_report.balance_lines(directory))
    assert "BALANCE-SHEET FLAG - logged and measured, read by no decision" in report.table()
    (tmp_path / "balance" / "report.json").write_text("{not json", encoding="utf-8")
    assert "could not be read" in momentum_report.balance_lines(directory)[0]  # never silently left out


# -- the SEC fetch ----------------------------------------------------------------------------


class _Answer:
    def __init__(self, payload):
        self._payload = payload

    def json(self):
        return self._payload


def _sec(tmp_path, answer, failed=False):
    from momentum import feeds

    sec = feeds.Sec(feeds.Cache(tmp_path / "cache"))
    calls = []

    def get(url):
        calls.append(url)
        if failed:
            sec.failures.append(url)
        return answer

    sec._get = get
    return sec, calls


def test_the_fetch_keeps_only_the_wanted_tags_in_dollars(tmp_path):
    payload = {"facts": {"us-gaap": {
        "Assets": {"units": {"USD": [{"end": "2026-09-30", "filed": "2026-11-02", "val": 5, "form": "10-Q"}]}},
        "Revenues": {"units": {"USD": [{"start": "2026-01-01", "end": "2026-09-30", "filed": "2026-11-02", "val": 9}],
                               "EUR": [{"end": "2026-09-30", "filed": "2026-11-02", "val": 1}]}},
        "Goodwill": {"units": {"USD": [{"end": "2026-09-30", "filed": "2026-11-02", "val": 3}]}}}}}
    sec, calls = _sec(tmp_path, _Answer(payload))
    slim = sec.facts(320193, balance.TAGS)
    assert slim == {"Assets": [[None, "2026-09-30", "2026-11-02", 5]],
                    "Revenues": [["2026-01-01", "2026-09-30", "2026-11-02", 9]]}
    assert "CIK0000320193.json" in calls[0]
    assert sec.facts(320193, balance.TAGS) == slim and len(calls) == 1  # cached


def test_no_facts_is_an_answer_and_a_failure_is_never_cached(tmp_path):
    sec, calls = _sec(tmp_path, None)  # a 404: the SEC has no facts for the company
    assert sec.facts(1, balance.TAGS) == {} and sec.facts(1, balance.TAGS) == {} and len(calls) == 1
    sec, calls = _sec(tmp_path, None, failed=True)
    assert sec.facts(2, balance.TAGS) is None and sec.facts(2, balance.TAGS) is None and len(calls) == 2


# -- the Saturday wiring ----------------------------------------------------------------------


def test_the_store_is_read_as_plain_data_before_it_is_freed(tmp_path, monkeypatch):
    from array import array
    from types import SimpleNamespace

    import orchestrator.__main__ as main
    from momentum import engine

    calendar = ["2026-12-17", "2026-12-18"]
    seg = SimpleNamespace(key="AAA@2016", symbol="AAA", cik=7, sector=6, first=0, last=1)
    gone = SimpleNamespace(key="OLD@2016", symbol="OLD", cik=8, sector=1, first=0, last=0)
    store = SimpleNamespace(calendar=calendar, index={d: i for i, d in enumerate(calendar)}, segments=[seg, gone],
                            adj={"AAA@2016": array("d", [10.0, 11.0]), "OLD@2016": array("d", [5.0, float("nan")])},
                            spy=array("d", [400.0, 404.0]), universe_version=2)
    monkeypatch.setattr(engine, "universe", lambda view, t, size, min_price: [seg])
    wanted = main._balance_inputs(store, "2026-12-21", tmp_path)
    assert wanted["members"][0]["symbol"] == "AAA" and wanted["members"][0]["cik"] == 7
    assert wanted["closes"]["AAA"] == {"2026-12-18": 11.0}  # no snapshot yet: closes from the last session on
    assert wanted["closes"]["SPY"] == {"2026-12-18": 404.0} and wanted["sessions"] == calendar
    (tmp_path / "snapshots").mkdir()
    (tmp_path / "snapshots" / "2026-12-17.json").write_text("{}", encoding="utf-8")
    again = main._balance_inputs(store, "2026-12-21", tmp_path)
    assert again["closes"]["AAA"] == {"2026-12-17": 10.0, "2026-12-18": 11.0} and again["closes"]["OLD"] == {"2026-12-17": 5.0}
    monkeypatch.setattr(engine, "universe", lambda *a, **k: (_ for _ in ()).throw(ValueError("no data")))
    assert "ValueError" in main._balance_inputs(store, "2026-12-21", tmp_path)["error"]


def test_a_failed_step_is_a_data_card_never_a_failed_prep(tmp_path, monkeypatch):
    import datahealth
    import orchestrator.__main__ as main

    cards = []
    monkeypatch.setattr(datahealth, "report", lambda source, message, **kw: cards.append((source, message)))
    log = __import__("logging").getLogger("test")
    main._balance_flags_step(tmp_path / "balance", tmp_path / "cache", DAY, dict(error="ValueError: no data"), log)
    assert cards and cards[0][0] == "Balance-sheet flag" and "not updated" in cards[0][1]
    assert not balance_flags.covers(tmp_path / "balance", DAY)


# -- the fence: log only ----------------------------------------------------------------------

#: the only modules that may name the flag: its rules, its files, the prep's wiring, the weekly's text
ALLOWED = {"momentum/balance.py", "orchestrator/balance_flags.py", "orchestrator/__main__.py",
           "orchestrator/momentum_report.py", "orchestrator/balance_backtest.py"}


def test_nothing_that_decides_reads_the_flag():
    """Outside the brief and the veto until measured (ruling 2026-12-21): no
    prompt, brief, veto, ranking, plan or engine names the flag's modules or files."""
    for path in SRC.rglob("*.py"):
        name = path.relative_to(SRC).as_posix()
        if name in ALLOWED:
            continue
        text = path.read_text(encoding="utf-8")
        assert "balance_flags" not in text, name
        assert "momentum.balance" not in text and "import balance" not in text, name
        assert "sec_facts_v1" not in text or name == "momentum/feeds.py", name
        assert '"balance"' not in text and "'balance'" not in text and "data/balance" not in text, name


def test_the_flag_reads_no_scoreboard_and_no_prompt():
    for name in ("momentum/balance.py", "orchestrator/balance_flags.py"):
        text = (SRC / name).read_text(encoding="utf-8")
        for banned in ("attribution", "prompt", "lab.", "anthropic", "momentum_veto", "risk_gate", "execution"):
            assert f"import {banned}" not in text and f"from {banned}" not in text, (name, banned)
    imports = [line for line in (SRC / "momentum/balance.py").read_text(encoding="utf-8").splitlines()
               if line.startswith(("import ", "from "))]
    assert all(line.split()[1] in ("__future__", "dataclasses", "datetime", "typing") for line in imports), imports
