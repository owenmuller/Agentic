"""Fund focus (human ruling 2026-12-02, C): the AI trader's fund ideas against
its single-name ideas, as traded and replayed, and the fund book from the
ruling - read-only, software only."""
from __future__ import annotations

from datetime import date, datetime, timezone

from execution.market_calendar import MarketCalendar
from lab import fund_shadow as fs
from lab import review_shadows as rs
from test_lab_review_shadows import Bars, at, bar, opened, round_trip, sim_for, stamp


def _pass(when, *ideas):
    return dict(event="llm_pass", scan="09:45", at=stamp(when), ideas=list(ideas))


def _idea(symbol, instrument="stock", stop="2", target="4", horizon="days"):
    return dict(symbol=symbol, instrument=instrument, stop_pct=stop, target_pct=target, horizon=horizon)


def test_ideas_keep_one_per_name_day_and_direction_under_the_most_consequential_fate():
    when = at(13, "09:46")
    events = [_pass(when, _idea("SPY", "etf"), _idea("AAPL")),
              dict(event="anchor_check", scan="09:45", symbol="AAPL", live_mid="100", at=stamp(when)),
              dict(_pass(at(13, "10:46"), _idea("AAPL")), scan="10:45"),
              dict(opened("p1", "SPY", when, anchor="600", instrument="etf"), scan="09:45"),
              dict(event="settled", pid="p1", side="buy", filled_qty="3", avg_price="600.50", at=stamp(when))]
    rows = fs.ideas(events, date(2026, 11, 13))
    assert [(g.symbol, g.status) for g in rows] == [("AAPL", "unplaced"), ("SPY", "taken")]
    spy = rows[1]
    assert spy.anchor == 600.50 and spy.pid == "p1"            # a taken ETF: its actual fill
    assert rows[0].anchor == 100.0                              # never placed: the price the engine read


def test_ideas_are_split_as_the_scoreboard_splits_trades_and_scored_at_their_own_levels():
    when = at(13, "09:46")
    events = [_pass(when, _idea("SPY", "etf"), _idea("QQQ", "put"), _idea("AAPL")),
              *[dict(event="anchor_check", scan="09:45", symbol=s, live_mid="100", at=stamp(when))
                for s in ("SPY", "QQQ", "AAPL")]]
    rows = fs.ideas(events, date(2026, 11, 13))
    fs.classify(rows, lambda symbol: symbol in {"QQQ"})        # the broker's asset name says QQQ is a fund
    assert {g.symbol: g.fund for g in rows} == {"SPY": True, "QQQ": True, "AAPL": False}
    table = {"SPY": [bar(at(13, "09:47"), 100, 104, 100, 104)],     # target +4% -> 2R
             "QQQ": [bar(at(13, "09:47"), 100, 100, 96, 96)],       # a put: the fall is its gain, +4%
             "AAPL": [bar(at(13, "09:47"), 100, 100, 97, 97)]}      # stop -2% -> -1R
    fs.score(rows, sim_for(table))
    by = {g.symbol: g for g in rows}
    assert round(by["SPY"].r, 6) == 2 and round(by["QQQ"].r, 6) == 2 and round(by["AAPL"].r, 6) == -1
    # 2% of $100k at a 2% stop is $100k notional: capped at 18.75% of NAV, $18,750
    assert round(by["AAPL"].pnl, 2) == round(-0.02 * 18_750, 2)


def test_the_report_carries_both_reads_the_difference_and_the_fund_books_session_count():
    when = at(13, "09:46")
    events = [_pass(when, _idea("SPY", "etf"), _idea("XLE", "etf"), _idea("AAPL"), _idea("MSFT")),
              *[dict(event="anchor_check", scan="09:45", symbol=s, live_mid="100", at=stamp(when))
                for s in ("SPY", "XLE", "AAPL", "MSFT")],
              dict(opened("p1", "SPY", when, instrument="etf"), scan="09:45"), *round_trip("p1", 10, 100, 104),
              dict(opened("p2", "XLE", when, instrument="etf"), scan="09:45"), *round_trip("p2", 10, 100, 102),
              dict(opened("p3", "AAPL", when), scan="09:45"), *round_trip("p3", 10, 100, 98),
              dict(opened("p4", "MSFT", when), scan="09:45"), *round_trip("p4", 10, 100, 99)]
    table = {s: [bar(at(13, "09:47"), 100, 104, 100, 104)] for s in ("SPY", "XLE")}
    table.update({s: [bar(at(13, "09:47"), 100, 100, 97, 97)] for s in ("AAPL", "MSFT")})
    text = fs.report(events, sim_for(table), lambda s: False, date(2026, 12, 2), 1)
    assert "funds (ETFs, options on funds): 2 closed, $+60, won 2/2, mean +3.0% on cost" in text
    assert "single names: 2 closed, $-30, won 0/2" in text
    assert "funds minus single names, mean on cost: +4.5%" in text
    assert "funds: 2 idea(s), 2 scored (0 pending)" in text and "mean R +2.00" in text
    assert "funds minus single names, mean R: +3.00" in text
    assert "THE FUND BOOK - fund ideas from 2026-12-02: session 1 of 20 (graded at 20)" in text


def test_the_interval_brackets_the_mean_and_is_reproducible():
    values = [0.5, -1.0, 2.0, 0.1, -0.3]
    m, lo, hi = fs.interval(values)
    assert lo <= m <= hi and fs.interval(values) == (m, lo, hi)


def test_as_traded_compares_funds_and_single_names_per_unit_of_risk():
    # human ruling 2026-12-02: stops at 98 on a 100 entry, 10 shares: $20 at risk each
    when = at(13, "09:46")
    events = [dict(opened("p1", "SPY", when, instrument="etf"), nav="100000"), *round_trip("p1", 10, 100, 104),
              dict(opened("p2", "XLE", when, instrument="etf"), nav="100000"), *round_trip("p2", 10, 100, 102),
              dict(opened("p3", "AAPL", when), nav="100000"), *round_trip("p3", 10, 100, 98),
              dict(opened("p4", "MSFT", when), nav="100000"), *round_trip("p4", 10, 100, 99)]
    text = "\n".join(fs.as_traded(events, lambda s: False, date(2026, 11, 13)))
    assert "mean R +1.50" in text and "mean R -0.75" in text
    assert "funds minus single names, mean R as traded: +2.25" in text


def test_the_report_opens_with_the_fund_split_in_plain_words():
    # human request 2026-12-21: the 2026-12-30 grading says the split and its range plainly
    when = at(13, "09:46")
    events = [dict(opened("p1", "SPY", when, instrument="etf"), nav="100000"), *round_trip("p1", 10, 100, 104),
              dict(opened("p2", "XLE", when, instrument="etf"), nav="100000"), *round_trip("p2", 10, 100, 102),
              dict(opened("p3", "AAPL", when), nav="100000"), *round_trip("p3", 10, 100, 98),
              dict(opened("p4", "MSFT", when), nav="100000"), *round_trip("p4", 10, 100, 99)]
    text = fs.report(events, sim_for({}), lambda s: False, date(2026, 12, 2), 1)
    head = text.split("AS TRADED")[0]
    assert "IN PLAIN WORDS" in head
    assert ("fund trades made +$1.50 per $1 risked over 2, single names −75¢ over 2. Fund trades did $2.25 better "
            "per $1; the likely range of that gap runs from") in head
    assert "the whole range is above zero, so the gap is unlikely to be luck" in head
    assert "The fund book, every idea since Dec 2 replayed at its own stop and target: too few to read." in head
    # human ruling 2026-12-29: the as-traded result and its range lead, before the method note
    lines = text.splitlines()
    assert lines[1] == "IN PLAIN WORDS" and lines[2].startswith("Trades as made since Oct 13: fund trades made")
    assert text.index("Trades as made since Oct 13") < text.index("How ideas are replayed")


def _forward(funds: int, singles: int):
    """A fund book of ``funds`` fund ideas and ``singles`` single names on 2026-12-03."""
    later = datetime(2026, 12, 20, 12, 0, tzinfo=timezone.utc)
    when = at(3, "09:46", month=12)
    names = [f"F{i:02d}" for i in range(funds)] + [f"S{i:02d}" for i in range(singles)]
    events = [_pass(when, *[_idea(n) for n in names]),
              *[dict(event="anchor_check", scan="09:45", symbol=n, live_mid="100", at=stamp(when)) for n in names]]
    table = {n: [bar(at(3, "09:47", month=12), 100, 104, 100, 104)] if n.startswith("F")
             else [bar(at(3, "09:47", month=12), 100, 100, 97, 97)] for n in names}
    sim = rs.Simulator(Bars(table), MarketCalendar.weekdays(lambda: later), intraday_close="15:50",
                       horizon_sessions={"days": 5, "weeks": 20}, now=later, report=lambda s, m: None)
    return fs.report(events, sim, lambda s: s.startswith("F"), date(2026, 12, 30), 20)


def test_the_fund_book_says_too_few_to_read_below_twenty_a_side():
    """Human ruling 2026-12-29. Counts only: no average, no range, no gap."""
    text = _forward(3, 3)
    plain = text.split("How ideas are replayed")[0]
    assert ("The fund book, every idea since Dec 2 replayed at its own stop and target: too few to read. 3 fund ideas "
            "and 3 single-name ideas could be scored; a reading needs at least 20 of each.") in plain
    assert "counts ideas from the five daily scans only" in plain
    assert "per $1" not in plain.split("The fund book")[1]
    book = text.split("THE FUND BOOK")[1]
    assert "fund book: 3 idea(s), 3 scored, 0 pending: too few to read (under 20 scored)" in book
    assert "single names over the same days: 3 idea(s), 3 scored, 0 pending: too few to read (under 20 scored)" in book
    assert "mean R" not in book and "net $" not in book
    # one side at twenty is still too few
    assert "too few to read. 20 fund ideas and 19 single-name ideas" in _forward(20, 19)


def test_the_measurement_is_untouched_and_reads_from_twenty_a_side():
    text = _forward(20, 20)
    plain = text.split("How ideas are replayed")[0]
    assert "fund ideas made +$2.00 per $1 risked over 20, single-name ideas −$1.00 over 20" in plain
    assert "too few to read" not in text
    assert "fund book: 20 idea(s), 20 scored (0 pending)" in text and "mean R +2.00" in text
    # below the bar every idea is still replayed and scored: the wider table shows them
    small = _forward(3, 3)
    assert "funds: 3 idea(s), 3 scored (0 pending)" in small and "funds minus single names, mean R: +3.00" in small


def _made(pid, symbol, when, sell, fund=False):
    """One closed trade: 10 shares at 100, stop 98 ($20 at risk), sold at ``sell``."""
    return [dict(opened(pid, symbol, when, instrument="etf" if fund else "stock"), nav="100000"),
            *round_trip(pid, 10, 100, sell)]


def test_the_friday_line_splits_the_trades_as_made_before_and_from_the_planners_start():
    """Human ruling 2026-12-30, item 5: in place of the fund book, the trades
    as made, with the gap's 95% range, before and from Dec 3."""
    early, last, first = at(13, "09:46"), at(2, "09:46", month=12), at(3, "09:46", month=12)
    events = [*_made("p1", "SPY", early, 104, fund=True), *_made("p2", "XLE", last, 102, fund=True),
              *_made("p3", "AAPL", early, 98), *_made("p4", "MSFT", last, 99),
              *_made("p5", "QQQ", first, 102, fund=True), *_made("p6", "NVDA", first, 98),
              dict(opened("p7", "TLT", first, instrument="etf"), nav="100000")]      # still open: not counted
    assert fs.PLANNER_START == date(2026, 12, 3)
    before = fs.traded_rs(events, lambda s: False, fs.HISTORY_START, fs.PLANNER_START)
    assert before == {True: [2.0, 1.0], False: [-1.0, -0.5]}                 # Dec 2 is before; Dec 3 is not
    assert fs.traded_rs(events, lambda s: False, fs.PLANNER_START) == {True: [1.0], False: [-1.0]}
    lines, card = fs.friday(events, lambda s: False)
    assert lines[0].startswith("FUNDS AGAINST SINGLE NAMES, AS TRADED (human ruling 2026-12-30, item 5")
    assert lines[1].startswith("  since 2026-10-13: funds 3 closed, mean R +1.33 [95% ")
    assert "single names 3 closed, mean R -0.83 [95% " in lines[1] and "funds minus single names +2.17 [95% " in lines[1]
    assert lines[2].startswith("  opened before 2026-12-03: funds 2 closed, mean R +1.50")
    assert "funds minus single names +2.25 [95% " in lines[2]
    assert lines[2].endswith("under 20 closed a side: a first look only")
    # one closed trade a side has no range to give: counts only, no average
    assert lines[3] == "  opened from 2026-12-03 on: funds 1 closed, single names 1 closed: too few for a range"
    assert len(lines) == 4
    assert card.startswith("Since Oct 13: funds +$1.33 per $1 risked over 3 trades, single stocks −83¢ over 3, gap "
                           "+$2.17 with a 95% range from ")
    assert "Opened before Dec 3: funds +$1.50 per $1 risked over 2 trades, single stocks −75¢ over 2, gap +$2.25" in card
    assert card.endswith("Opened from Dec 3: fund trades closed 1, single-stock trades closed 1, too few for a range.")
    assert card.count("(under 20 trades a side: a first look only)") == 2
    # the same seeds as the fund-shadow command: the Friday gap is the Dec 30 card's own figure
    m, lo, hi = fs.difference([2.0, 1.0, 1.0], [-1.0, -0.5, -1.0])
    assert f"funds minus single names {m:+.2f} [95% {lo:+.2f}, {hi:+.2f}]" in lines[1]


def test_the_friday_line_drops_the_first_look_flag_at_twenty_a_side():
    when = at(13, "09:46")
    events = [row for i in range(20) for row in _made(f"f{i}", f"F{i:02d}", when, 104 if i % 2 else 99, fund=True)]
    events += [row for i in range(20) for row in _made(f"s{i}", f"S{i:02d}", when, 102 if i % 2 else 98)]
    lines, card = fs.friday(events, lambda s: False)
    assert lines[1].startswith("  since 2026-10-13: funds 20 closed, mean R +0.75")
    assert "first look" not in lines[1] and "first look" not in card.split(". Opened")[0]
    assert lines[3] == "  opened from 2026-12-03 on: funds 0 closed, single names 0 closed: too few for a range"


def test_the_fund_book_is_marked_retired_and_its_records_kept():
    """Human ruling 2026-12-30, item 5: no card and no experiment follows it;
    the hand command still prints every idea it scored."""
    text = _forward(3, 3)                                       # as of 2026-12-30
    book = text.split("THE FUND BOOK")[1]
    assert "RETIRED 2026-12-30 (human ruling)" in book and "the as-traded result is on the Friday report" in book
    assert "fund book: 3 idea(s), 3 scored" in book            # the records are still read and shown
    when = at(13, "09:46")
    events = [*_made("p1", "SPY", when, 104, fund=True), *_made("p2", "XLE", when, 102, fund=True),
              *_made("p3", "AAPL", when, 98), *_made("p4", "MSFT", when, 99)]
    early = fs.report(events, sim_for({}), lambda s: False, date(2026, 12, 29), 19)
    assert "THE FUND BOOK" in early and "RETIRED" not in early


def test_the_board_carries_the_funds_block_and_the_friday_card_its_line():
    import inspect

    from lab import reports, scoreboard, scoreboard_run

    assert {"funds_lines", "funds_card"} <= set(scoreboard.Board.__dataclass_fields__)
    assert "board.funds_lines" in inspect.getsource(scoreboard.render)
    assert "Funds against single stocks, as traded" in inspect.getsource(reports)
    # computed while the broker is still open (the asset name decides what is a fund), Friday command only
    source = inspect.getsource(scoreboard_run.board)
    assert source.index("fund_shadow.friday(") < source.index("broker.close()")
    assert "if chase and src.fund is not None:" in source


def test_the_fund_book_is_a_closed_experiment_with_no_scheduled_card():
    from pathlib import Path

    import yaml

    doc = yaml.safe_load((Path(__file__).resolve().parents[1] / "config" / "experiments.yaml").read_text("utf-8"))
    assert "fund_book" not in {e.get("id") for e in doc["active"]}
    closed = [e for e in doc["closed"] if "fund book" in e["title"]]
    assert len(closed) == 1 and "Retired on 2026-12-30" in closed[0]["verdict"]


def test_the_plain_range_words_say_when_the_gap_could_be_luck():
    assert fs._range_words(0.5, -0.1, 1.1) == "the range includes zero, so the gap could still be luck"
    assert fs._range_words(-0.5, -1.0, -0.1).startswith("the whole range is below zero")
    assert fs._cents(0.31) == "+31¢" and fs._cents(-0.2) == "−20¢" and fs._cents(0.001) == "0¢" and fs._cents(-1.2) == "−$1.20"
