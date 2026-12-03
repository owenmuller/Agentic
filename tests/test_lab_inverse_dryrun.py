"""The inverse stand-in's dry run (human ruling 2026-12-02, later, item 4):
the replay's bearish trades bought as the index's 1x inverse fund at live
equity, levels translated, scored on the fund's own bars."""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal as D

from lab import inverse_dryrun as dry
from lab.review_shadows import Sim

T = datetime(2026, 11, 17, 14, 45, tzinfo=timezone.utc)


class FakeSim:
    def __init__(self):
        self.calls = []

    def run(self, symbol, instrument, horizon, opened, anchor, stop, target):
        self.calls.append((symbol, instrument, anchor, round(stop, 4), round(target, 4)))
        return Sim("done", "target", (opened + timedelta(minutes=30)).isoformat(), target, target / anchor - 1)


def test_a_replayed_index_put_becomes_its_inverse_fund_and_another_put_is_skipped():
    rows = [dict(day="2026-11-17", tid="1117-2", symbol="QQQ", instrument="put", setup="trend_pullback",
                 horizon="intraday", opened=T.isoformat(), stop_frac=0.03, target_frac=0.075, r=2.5),
            dict(day="2026-11-17", tid="1117-3", symbol="SMH", instrument="put", setup="orb", horizon="intraday",
                 opened=T.isoformat(), stop_frac=0.03, r=-1.0),
            dict(day="2026-11-17", tid="1117-4", symbol="AAPL", instrument="call", setup="orb", horizon="intraday",
                 opened=T.isoformat(), stop_frac=0.03, r=1.0)]
    cases = dry.from_replay(rows, "")
    assert [c.underlying for c in cases] == ["QQQ", "SMH"]                    # puts only
    bar = {"t": (T - timedelta(minutes=1)).isoformat(), "c": 27.73}
    sim = FakeSim()
    results = dry.run(cases, lambda s, a, b: [bar], sim, D("976"))
    psq, smh = results
    assert psq.stand_in == "PSQ" and psq.price == 27.73
    # 2% of 976 at risk to a 3% stop on PSQ: 23.5 shares; the cap 18.75% x 976 x 0.99 / 27.73 = 6.53 -> 6 whole
    assert psq.shares == D("6") and psq.whole
    assert sim.calls == [("PSQ", "etf", 27.73, round(27.73 * 0.97, 4), round(27.73 * 1.075, 4))]
    assert round(psq.r, 4) == 2.5                                             # the target: 7.5% / 3% = 2.5R
    assert smh.status == "skipped" and "no 1x inverse stand-in for SMH" in smh.reason
    text = dry.report(results, D("976"))
    assert "6 whole PSQ at 27.73" in text and "stand-ins scored: 1, total +2.50R" in text
