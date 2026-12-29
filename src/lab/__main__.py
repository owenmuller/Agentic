"""``python -m lab`` - the separate paper accounts (PAPER PUSH, 2026-10-09 late).

  tick <account> [--dry-run]   one run of the account's engine. Real runs only
                               inside the account's own unit
                               (agentic-lab-<account>.service); --dry-run reads
                               the account and plans with live quotes, submits
                               nothing and writes only scratch.
  run <account>                the AI trader's session (its own unit only): wait
                               for the open, tick until the close.
  golden <account> [--with-brief]
                               the AI trader's golden replay: production prompt
                               and request path, no broker (costs ~$1);
                               --with-brief switches the research brief on.
  roundtrip <account>          the AI trader's order path, live, minimum size, in
                               session: one SPY share and one SPY call, bought and
                               sold through the gate; writes only scratch.
  status [<account>]           read-only: pin, kill switch, last snapshot, spend.
  scoreboard [--email]         read-only: the weekly table, every sleeve vs SPY and
                               the ladder, raw and slippage-adjusted.
  monthly-review [--month YYYY-MM] [--scheduled] [--post] [--facts-only]
                               the AI trader's monthly deep review (ruling
                               2026-11-13): facts by code, diagnosis and ranked
                               proposals by the model; --post sends it to #reports;
                               --scheduled acts only in a month's first sessions,
                               once a month (the agentic-ai-review unit).
  review-golden [--runs N]     the monthly review prompt's golden replay.
  fund-shadow                  read-only (ruling 2026-12-02, C): fund ideas vs
                               single names, as traded and replayed, and the fund
                               book from 2026-12-02 (graded at 20 sessions).
  planner-replay [--sessions N] [--out DIR]
                               read-only (ruling 2026-12-02, item 7): the planner
                               replayed over the last N sessions (no search), beside
                               what the AI trader did; writes only to DIR (scratch).
  planner-golden [--runs N]    the planner prompt's golden replay (production path,
                               with search) on today's computed inputs.
  halt <account> --reason R    operator: write the account's halt marker; its
                               next run trips its own kill switch (frozen).
  resume <account> --ack A     operator, A HUMAN ONLY: clear the halt marker and
                               reset the account's kill switch. The agent never
                               runs this.
"""
from __future__ import annotations

import argparse
import json
import logging
import shutil
import sys
import traceback
from datetime import datetime, timedelta, timezone
from typing import Optional
from pathlib import Path

import datahealth
import datasafety
from lab.account import LabAccount, LabRefused, LabState, Ledger, open_account
from lab.broker_reads import RetryingReads
from lab.config import LabConfig
from execution import cards
from execution.alerts import Alerter, data_sink
from execution.market_data import BenchmarkMoves
from lab import reports
from lab.ladder import LadderEngine

OPERATOR_COMMANDS = frozenset({"halt", "resume", "retry-option-round-trip"})
#: How each account is named on a card (ruling 2026-10-12).
DISPLAY = {"ladder": "Leverage ladder", "ai-trader": "AI trader"}


def _snapshot(account: str) -> Path:
    """A scratch copy of the account's production data, for dry runs."""
    source = datasafety.lab_production_dir(account)
    target = datasafety.scratch_data_dir().parent / "lab-snapshot" / account
    if target.exists():
        shutil.rmtree(target)
    target.mkdir(parents=True)
    if source.is_dir():
        for entry in source.iterdir():
            if entry.is_file() and entry.name != datasafety.MARKER:
                shutil.copy2(entry, target / entry.name)
    return target


def tick(name: str, dry_run: bool) -> int:
    config = LabConfig.load()
    if not dry_run and datasafety.current_unit() != datasafety.lab_unit(name):
        print(
            f"REFUSED: a real lab run trades the {name!r} paper account and writes its ledger; it runs only "
            f"inside {datasafety.lab_unit(name)}.service. Use --dry-run to plan without trading.",
            file=sys.stderr,
        )
        return 2
    # The ladder alone (human ruling 2026-12-29): its broker READS are retried
    # (three attempts, never an order), and a run that still fails, cannot
    # start, or ends on a fault sends a red card that says what became of the
    # month's rebalance. Before it a failed run exited with no card (the 10:00
    # ET runs of 12-21 and 12-28, one HTTP 500 on the positions read each).
    ladder = name in config.accounts and config.accounts[name].sleeve == "leverage_ladder"
    carded = ladder and not dry_run
    try:
        account = open_account(name, config, data_dir=_snapshot(name) if dry_run else None, retry_reads=ladder)
    except LabRefused as refusal:
        print(f"LAB {name} REFUSED TO START: {refusal}", file=sys.stderr)
        if carded:
            _ladder_failed(name, config, f"the run refused to start: {refusal}")
        return 3
    except Exception as error:
        if carded:
            _ladder_failed(name, config, f"the run could not start: {type(error).__name__}: {error}",
                           detail=traceback.format_exc())
        raise
    if account.config.sleeve != "leverage_ladder":
        print(f"LAB {name}: sleeve {account.config.sleeve!r} has no engine yet", file=sys.stderr)
        return 3
    # The urgent email tier (the drawdown alert, and - in the unit - the data
    # guard's refused writes and fail-open errors, ruling 2026-10-10 item 4).
    alerter = Alerter(status_path=account.data_dir / "alerts_status.json")
    label = DISPLAY.get(name, name)
    if not dry_run:
        _guard_cards(alerter, name, label)
    benchmark = BenchmarkMoves(api_key=account.api_key, api_secret=account.api_secret)
    holder: dict = {}

    def drawdown(subject: str, body: str) -> None:
        state = holder["engine"].gate.state
        start_day, start_value = reports.start_of(account.ledger.events(["snapshot"]))
        today = datetime.now(timezone.utc).astimezone(reports.NY).date()
        alerter.card(f"lab-{name}-drawdown", cards.drawdown_card(
            label, float(state.nav), float(state.high_water_mark),
            float(state.nav) / start_value - 1 if start_value else None,
            benchmark.between(start_day, today) if start_day else None))

    try:
        engine = LadderEngine(account, config.ladder, dry_run=dry_run, alert=drawdown)
        holder["engine"] = engine
        notes = engine.tick(datetime.now(timezone.utc))
        for note in notes:
            print(f"LAB {name}{' DRY RUN' if dry_run else ''}: {note}")
        if not dry_run:
            # The rebalance report (#reports) after a run that rebalanced or
            # traded; a snapshot-only run sends nothing (ruling 2026-10-12).
            today = datetime.now(timezone.utc).astimezone(reports.NY).date()
            card = reports.ladder_report(engine, account.ledger.events(),
                                         {rung.name: rung.label for rung in config.ladder.rungs},
                                         benchmark.between, today)
            faults = [note[len("FAULT: "):] for note in notes if note.startswith("FAULT: ")]
            if card is not None:
                alerter.card(f"lab-{name}-rebalance-{today}-{engine.rebalance}", card)
            elif faults:
                # a run that ended on a fault and sent no rebalance card (a missing
                # quote on rebalance day, books that do not reconcile): red, never silent
                _ladder_failed(name, config, "the run ended with a problem: " + "; ".join(faults),
                               account=account, engine=engine, alerter=alerter, detail="\n".join(notes))
    except Exception as error:
        # the run crashed (a broker read that failed three times, anything else):
        # one red card, then the error still ends the run, so the unit shows failed
        if not dry_run:
            _ladder_failed(name, config, f"the run stopped on an error: {type(error).__name__}: {error}",
                           account=account, engine=holder.get("engine"), alerter=alerter,
                           detail=traceback.format_exc())
        raise
    finally:
        alerter.close()
    return 0


def _ladder_failed(name: str, config: LabConfig, what: str, *, account: Optional[LabAccount] = None,
                   engine: Optional[LadderEngine] = None, alerter: Optional[Alerter] = None,
                   detail: str = "") -> None:
    """One red card for a ladder run that failed (human ruling 2026-12-29). It
    says what became of the month's rebalance, read from the account's state
    file. Never raises: the card must not hide the failure it reports."""
    try:
        from execution.environment import load_environment

        load_environment()   # an alerter built before the keys load is silently disabled
        directory = account.data_dir if account is not None else datasafety.resolve_lab_data_dir(name)
        now = datetime.now(timezone.utc)
        try:
            done, known = LabState.load(directory / "state.json").engine.get("rebalanced_month"), True
        except Exception:  # noqa: BLE001 - an unreadable state reads as "not done"
            done, known = None, False
        line = reports.ladder_rebalance_line(done, known, now, config.ladder.trade_after, config.ladder.trade_before,
                                             fills=len(engine.fills) if engine is not None else 0)
        local = now.astimezone(reports.NY)
        own = alerter is None
        if own:
            alerter = Alerter(status_path=directory / "alerts_status.json")
        alerter.card(f"lab-{name}-run-failed-{local:%Y-%m-%d-%H%M%S}",
                     cards.ladder_failed_card(f"{local:%b} {local.day}, {local:%H:%M} ET", what, line, detail))
        if own:
            alerter.close()
    except Exception:  # noqa: BLE001
        logging.getLogger("lab").exception("the ladder's failed-run card could not be sent")


def _guard_cards(alerter: Alerter, name: str, label: str) -> None:
    """The data guard's production events for this unit, as red cards."""
    from lab.ai_trader import NY

    def sink(kind: str, message: str) -> None:
        local = datetime.now(timezone.utc).astimezone(NY)
        alerter.card(f"lab-{name}-datasafety-{kind}", cards.guard_card(
            label, "REFUSED" in kind, f"{local:%b} {local.day}, {local:%H:%M} ET", message))

    datasafety.set_alert_sink(sink)


def status(names: list[str]) -> int:
    config = LabConfig.load()
    for name in names or list(config.accounts):
        account = config.account(name)
        directory = datasafety.lab_production_dir(name)
        state = LabState.load(directory / "state.json")
        ledger = Ledger(directory / "ledger.jsonl", lambda: datetime.now(timezone.utc))
        snapshots = ledger.events(["snapshot"])
        faults = ledger.events(["fault"])
        print(f"{name}: {account.label} - {'ENABLED' if account.enabled else 'not enabled'}"
              f"{'' if account.enabled else ' (' + (account.status or '') + ')'}")
        print(f"  live eligible: {account.live_eligible}; pinned broker account: {state.account_number or '(not yet)'}")
        print(f"  kill switch: {'TRIPPED ' + (state.trip_reason or '') if state.kill_switch_tripped else 'clear'}; "
              f"halt marker: {'PRESENT' if (directory / 'HALT').exists() else 'none'}; "
              f"high-water mark: {state.high_water_mark}")
        passes = ledger.events(["llm_pass"])
        if passes:
            # Actual LLM spend, by day (spec: "report actual"): token estimate
            # from research.yaml pricing plus the per-search fee.
            by_day: dict[str, list] = {}
            for event in passes:
                by_day.setdefault(event["at"][:10], []).append(event)
            for day in sorted(by_day)[-5:]:
                rows = by_day[day]
                total = sum(float(e["cost_usd"]) for e in rows)
                print(f"  LLM spend {day}: ${total:.2f} over {len(rows)} pass(es), "
                      f"{sum(int(e.get('searches', 0)) for e in rows)} searches")
        fills = [e for e in ledger.events(["settled"]) if float(e.get("filled_qty") or 0) > 0]
        if fills:
            print(f"  fills: {len(fills)}; last {min(len(fills), 10)}:")
            for event in fills[-10:]:
                mid = event.get("modelled")
                print(f"    {event['at'][:19]} {event['side']:4} {event['symbol']} {event['filled_qty']} at "
                      f"{event['avg_price']} (limit {event.get('limit')}, mid {mid}, {event.get('status')}"
                      f"{', ' + event['reason'] if event.get('reason') else ''})")
        if snapshots:
            last = snapshots[-1]
            print(f"  last snapshot {last['at']}: equity {last.get('equity')}, rungs {json.dumps(last.get('rungs'))}")
            if last.get("gross_face") is not None:
                print(f"  gross exposure: face {float(last['gross_face']):.0%} of equity, leverage-adjusted "
                      f"{float(last['gross_leverage_adjusted']):.0%} (the cap enforces on {config.ai_trader.gross_basis if config.ai_trader else 'face'})")
        if faults:
            print(f"  faults: {len(faults)}, last: {faults[-1]['at']} {faults[-1]['message']}")
    return 0


def halt(name: str, reason: str) -> int:
    if not reason.strip():
        print("a halt needs --reason", file=sys.stderr)
        return 2
    directory = datasafety.resolve_lab_data_dir(name)
    directory.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    (directory / "HALT").write_text(f"{reason.strip()} (halted_at={now})\n", encoding="utf-8")
    print(f"LAB {name}: halt marker written; its next run trips its kill switch and freezes the account. "
          f"Resuming is a human's `python -m lab resume {name} --ack ...`.")
    return 0


def retry_option_round_trip(reason: str) -> int:
    """The live mirror's failed option round trip starts over at its next
    session start (a marker beside HALT; the running session never races it)."""
    from lab.live_mirror import RETRY_OPTION_RT

    if not reason.strip():
        print("a retry needs --reason", file=sys.stderr)
        return 2
    directory = datasafety.resolve_lab_data_dir("live-mirror")
    directory.mkdir(parents=True, exist_ok=True)
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    (directory / RETRY_OPTION_RT).write_text(f"{reason.strip()} (requested_at={now})\n", encoding="utf-8")
    print("LIVE mirror: retry marker written; the option round trip starts over at the next session start "
          "(from its window, with its full attempts).")
    return 0


def resume(name: str, ack: str) -> int:
    """FOR A HUMAN OPERATOR ONLY (CLAUDE.md: resume requires manual human
    reset). Clears the marker and the trip; the high-water mark re-baselines
    to the account's last snapshot equity, as the main gate's reset does."""
    from lab.account import reset_kill_switch

    if not ack.strip():
        print("a resume needs --ack naming the human who resets it", file=sys.stderr)
        return 2
    directory = datasafety.resolve_lab_data_dir(name)
    state = LabState.load(directory / "state.json")
    # The running engine holds the tripped state in memory and would write it back at
    # its next tick (2026-11-16): reset between sessions. The live mirror re-reads its
    # HALT marker live, so a halt alone may be lifted while it runs - but NOT a tripped
    # kill switch, which it holds in memory like the others (2026-12-02).
    if _unit_active(datasafety.lab_unit(name)) and (name != LIVE or state.kill_switch_tripped):
        print(f"REFUSED: {datasafety.lab_unit(name)}.service is running; its engine would write the tripped state "
              f"back at its next tick. Reset after the session ends (or once the unit is stopped).", file=sys.stderr)
        return 2
    ledger = Ledger(directory / "ledger.jsonl", lambda: datetime.now(timezone.utc))
    (directory / "HALT").unlink(missing_ok=True)
    row = reset_kill_switch(state, ledger, ack)
    state.save(directory / "state.json")
    print(f"LAB {name}: kill switch {'reset' if row['was_tripped'] else 'was clear'}; halt marker cleared; "
          f"high-water mark {row['previous_high_water_mark']} -> {row['high_water_mark']} ({row['basis']}); "
          + ("the 12% switch measures from it" if row["was_tripped"] else "no re-base"))
    return 0


def _unit_active(unit: str) -> bool:
    """Whether a system unit is running (False where systemd is absent)."""
    import subprocess

    try:
        return subprocess.run(["systemctl", "is-active", "--quiet", f"{unit}.service"], check=False).returncode == 0
    except (FileNotFoundError, OSError):
        return False



# -- 2b, the AI trader (ruling 2026-10-10, item 5) ----------------------------------

def _ai_parts(account: LabAccount, config: LabConfig):
    from execution import AlpacaPriceSource
    from execution.options_data import AlpacaOptionsChain
    from lab.llm import LabLLM

    prices = AlpacaPriceSource(api_key=account.api_key, api_secret=account.api_secret)
    # (bid, ask) of ONE quote (2026-11-12: two reads could pair one quote's
    # ask with another's bid), for pricing the orders themselves
    quotes = prices.sides
    chain = AlpacaOptionsChain(api_key=account.api_key, api_secret=account.api_secret)
    return quotes, chain, LabLLM(config.ai_trader)


def _ai_reader(quotes, account: LabAccount):
    """The quote rule for stops, targets and levels (human ruling 2026-11-12,
    item 1): the main book's reader over one quote and the last trade."""
    from execution import AlpacaPriceSource
    from execution.quotes import QuoteReader

    prices = AlpacaPriceSource(api_key=account.api_key, api_secret=account.api_secret)
    return QuoteReader(lambda symbol: None, sides=quotes, last_trade=prices.last_trade, engine="AI trader")


def _catalyst_clock(account: LabAccount, config: LabConfig, calendar):
    """Move since public (ruling 2026-11-12, item 4), logged only: the news
    and bars on Alpaca's data host, with this account's own keys."""
    import httpx

    from execution.market_data import DATA_BASE_URL
    from lab.catalyst_clock import CatalystClock

    client = httpx.Client(base_url=DATA_BASE_URL, timeout=15.0, headers={
        "APCA-API-KEY-ID": account.api_key, "APCA-API-SECRET-KEY": account.api_secret})
    return CatalystClock(config.ai_trader.move_since_public, client, calendar=calendar)


def _intraday(account: LabAccount, config: LabConfig, calendar):
    """The intraday context (ruling 2026-11-16, items 1-3): bars on Alpaca's
    data host with this account's own keys. Read only while the day-trader
    rules are on."""
    import httpx

    from execution.market_data import DATA_BASE_URL
    from lab.intraday import IntradayData

    client = httpx.Client(base_url=DATA_BASE_URL, timeout=15.0, headers={
        "APCA-API-KEY-ID": account.api_key, "APCA-API-SECRET-KEY": account.api_secret})
    return IntradayData(config.ai_trader.day_trader, client, calendar=calendar)


def _planner_data(account: LabAccount, calendar):
    """The planner's data (ruling 2026-12-02): bars on Alpaca's data host with
    this account's own keys, the broker's asset list, CBOE's VIX history."""
    import httpx

    from execution.market_data import DATA_BASE_URL
    from execution.vix import vix_history
    from lab.planner_data import PlannerData

    client = httpx.Client(base_url=DATA_BASE_URL, timeout=30.0, headers={
        "APCA-API-KEY-ID": account.api_key, "APCA-API-SECRET-KEY": account.api_secret})
    return PlannerData(client, calendar=calendar, assets=account.adapter.active_us_equities, vix=vix_history)


def brief_renderer(ai_config):
    """The research brief (ruling 2026-10-15): the main book's momentum files
    (read only) and the committed evidence library, re-read at every scan."""
    from pathlib import Path

    from lab import brief

    evidence = Path(__file__).resolve().parents[2] / ai_config.brief_evidence_path
    return lambda: brief.render(datasafety.production_data_dir(), evidence)


def _library_sync(account: LabAccount, *, report_gaps: bool = False) -> None:
    """The trade case files (human rulings 2026-12-10): rebuilt from the
    records and appended into this account's own ``library/``. The live
    mirror's ledger and the learning files are read as files. A failure never
    touches trading: it is logged and carded as a data gap."""
    from lab import library
    from lab.account import corrected

    try:
        main = datasafety.production_data_dir()
        live = corrected(library.read_jsonl(datasafety.lab_production_dir(LIVE) / "ledger.jsonl"))
        journal = library.read_jsonl(main / "learning" / "journal.jsonl") if main else []
        grades = library.read_jsonl(main / "learning" / "idea_grades.jsonl") if main else []
        backfilled = library.read_jsonl(main / "learning" / "lessons.jsonl") if main else []
        if report_gaps:
            # once a session (at its start): the sync repeats every 15 minutes and must not repeat the card
            missing = [what for what, rows in (("the live mirror's ledger", live), ("the learning journal", journal),
                                               ("the idea grades", grades)) if not rows]
            if missing:
                datahealth.report("Trade library", f"{', '.join(missing)} read empty; those parts of the case "
                                                   "files wait for the next sync")
        counts = library.sync(account.data_dir, library.build(account.ledger.events(), live, journal, grades,
                                                              backfilled))
        if counts["parts_written"]:
            print(f"LAB library: {counts['parts_written']} part(s) written, {counts['new_cases']} new case(s)",
                  flush=True)
    except Exception as error:  # noqa: BLE001 - the case files must never stop a session
        logging.getLogger("lab").exception("library sync failed")
        datahealth.report("Trade library", f"the case-file sync failed: {type(error).__name__}: {error}")


def run_session(name: str) -> int:
    """The AI trader's session: wait for the open, tick until the close."""
    import time as _time

    from lab.ai_trader import AiTrader

    config = LabConfig.load()
    if datasafety.current_unit() != datasafety.lab_unit(name):
        print(f"REFUSED: the {name!r} session trades its paper account and writes its ledger; it runs only "
              f"inside {datasafety.lab_unit(name)}.service.", file=sys.stderr)
        return 2
    if config.ai_trader is None or config.account(name).sleeve != "ai_trader":
        print(f"LAB {name}: not an AI-trader account", file=sys.stderr)
        return 3
    label = DISPLAY.get(name, name)
    # Broker reads outside the guarded tick (human ruling 2026-12-29, item 4):
    # each is retried (three tries, reads only, never an order). A start-up
    # read that still fails sends a red card saying stops are not being
    # watched, then the error ends the start and systemd tries again. In
    # session, a snapshot or card read that still fails is skipped with a
    # warning; the loop goes on watching stops and targets and never exits for it.
    try:
        account = open_account(name, config, retry_start=True)
    except LabRefused as refusal:
        print(f"LAB {name} REFUSED TO START: {refusal}", file=sys.stderr)
        return 3
    except Exception as error:
        _start_failed(name, label, f"the account could not be read at start: {type(error).__name__}: {error}",
                      detail=traceback.format_exc())
        raise
    reads = RetryingReads(account.adapter, what=f"lab {name} broker")
    alerter = Alerter(status_path=account.data_dir / "alerts_status.json")
    _guard_cards(alerter, name, label)
    benchmark = BenchmarkMoves(api_key=account.api_key, api_secret=account.api_secret)
    quotes, chain, llm = _ai_parts(account, config)
    holder: dict = {}

    def skipped(what: str, error: BaseException) -> None:
        logging.getLogger("lab").warning("%s skipped: %s: %s", what, type(error).__name__, error)
        datahealth.report(f"{label} broker", f"{what} was skipped: {type(error).__name__}: {error}. "
                                             f"Stops and targets are still being watched.")

    def snapshot() -> None:
        try:
            _ai_snapshot(account, trader, reads)
        except Exception as error:  # noqa: BLE001 - a snapshot never ends the session
            skipped("the account snapshot", error)

    def kill_switch(subject: str, body: str) -> None:
        state = holder["trader"].gate.state
        try:
            snap = reads.account_snapshot()
        except Exception as error:  # noqa: BLE001 - the card goes out without today's return
            skipped("the kill-switch card's read of today's return", error)
            snap = {}
        prior = float(snap.get("last_equity") or 0)
        alerter.card(f"lab-{name}-kill-switch", cards.kill_switch_card(
            label, float(state.nav), float(state.high_water_mark),
            float(snap.get("equity") or 0) / prior - 1 if prior > 0 else None, benchmark.today(),
            f'python -m lab resume {name} --ack "your name"'))

    def leverage_watch(adjusted, face, contributors) -> None:
        # ruling 2026-10-14 (third): information to #urgent, never a block
        # one key per crossing: the 4-hour resend window must not swallow a second one
        alerter.card(f"lab-{name}-leverage-{datetime.now(timezone.utc):%Y%m%dT%H%M%S}", cards.leverage_card(
            label, float(adjusted), float(face), [(s, float(f), float(share)) for s, f, share in contributors],
            float(config.ai_trader.leverage_alert_above), float(config.ai_trader.leverage_alert_rearm_below)))

    calendar = _calendar(account.api_key, account.api_secret, f"{label} calendar")
    trader = AiTrader(account, config.ai_trader, llm=llm, quotes=quotes, chain=chain, alert=kill_switch,
                      leverage_alert=leverage_watch, brief=brief_renderer(config.ai_trader),
                      calendar=calendar, reader=_ai_reader(quotes, account),
                      catalyst_clock=_catalyst_clock(account, config, calendar),
                      intraday=_intraday(account, config, calendar),
                      planner_data=_planner_data(account, calendar) if config.ai_trader.planner.enabled else None)
    holder["trader"] = trader
    planning = config.ai_trader.planner.enabled

    def guarded(step, what: str) -> None:
        try:
            for note in step(datetime.now(timezone.utc)):
                print(f"LAB {name}: {note}", flush=True)
        except Exception as error:  # noqa: BLE001 - one bad tick must not end the session
            logging.getLogger("lab").exception("%s failed", what)
            account.ledger.append("fault", message=f"{what} failed: {type(error).__name__}: {error}")
            local = datetime.now(timezone.utc).astimezone(reports.NY)
            alerter.card(f"lab-{name}-tick", cards.crash_card(
                label, f"{local:%b} {local.day}, {local:%H:%M} ET", f"{type(error).__name__}: {error}"))
    try:
        try:
            clock = reads.market_clock()
        except Exception as error:
            _start_failed(name, label, f"the market clock could not be read at start: {type(error).__name__}: {error}",
                          detail=traceback.format_exc(), alerter=alerter)
            raise
        now = datetime.now(timezone.utc)
        if not clock.get("is_open"):
            opens = datetime.fromisoformat(str(clock["next_open"]).replace("Z", "+00:00"))
            if (opens - now).total_seconds() > 8 * 3600:
                print(f"LAB {name}: no session today (next open {opens.isoformat()})")
                return 0
        _library_sync(account, report_gaps=True)
        if not clock.get("is_open"):
            if planning:
                # the pre-market plan (ruling 2026-12-02): written before the open, at its
                # time (09:21) - the unit starts at 09:20, so it waits for it first
                from lab.planner import premarket_wait

                p = config.ai_trader.planner
                # the morning update first when the prep cycle is on (ruling 2026-12-04; the unit then
                # starts at 08:40), then the 09:21 plan - a no-op when the morning armed a plan
                steps = ([p.morning_time] if p.prep_enabled else []) + [p.premarket_time]
                for hhmm in steps:
                    plan_at = datetime.combine(now.astimezone(reports.NY).date(),
                                               datetime.strptime(hhmm, "%H:%M").time(), tzinfo=reports.NY)
                    wait = premarket_wait(datetime.now(timezone.utc), plan_at, opens)
                    if wait > 0:
                        print(f"LAB {name}: waiting {wait:.0f}s for the {hhmm} ET plan step")
                        _time.sleep(wait)
                    guarded(trader.premarket, f"pre-market plan step {hhmm}")
            print(f"LAB {name}: waiting for the open at {opens.isoformat()}")
            _time.sleep(max(0.0, (opens - datetime.now(timezone.utc)).total_seconds()))
            try:
                clock = reads.market_clock()
            except Exception as error:  # noqa: BLE001 - the session has begun: never exit for it
                # the clock read before the open already carries today's close
                skipped("the market clock read at the open (the close time read before the open is used)", error)
        closes = datetime.fromisoformat(str(clock["next_close"]).replace("Z", "+00:00"))
        print(f"LAB {name}: session open; ticking every {config.ai_trader.tick_seconds}s until {closes.isoformat()}"
              + (f"; triggers watched every {config.ai_trader.planner.watch_seconds}s" if planning else ""))
        last_snapshot = 0.0
        last_tick = None
        while datetime.now(timezone.utc) < closes:
            if last_tick is None or _time.monotonic() - last_tick >= config.ai_trader.tick_seconds:
                last_tick = _time.monotonic()
                guarded(trader.tick, "tick")
            elif planning:
                guarded(trader.watch, "trigger watch")
            if _time.monotonic() - last_snapshot > 900:
                snapshot()
                _library_sync(account)
                last_snapshot = _time.monotonic()
            _time.sleep(config.ai_trader.planner.watch_seconds if planning else config.ai_trader.tick_seconds)
        snapshot()
        _library_sync(account)
        print(f"LAB {name}: session closed")
        # End of day (#reports; red if the kill switch is on) - ruling 2026-10-12.
        today = datetime.now(timezone.utc).astimezone(reports.NY).date()
        try:
            alerter.card(f"lab-{name}-eod-{today}", reports.ai_day_report(
                account.ledger.events(), reads.account_snapshot(), list(trader.positions().values()),
                benchmark.today(), float(config.ai_trader.daily_spend_cap_usd), account.state.kill_switch_tripped,
                today))
        except Exception as error:  # noqa: BLE001 - a card never fails the session
            skipped("the end-of-day card", error)
        return 0
    finally:
        alerter.close()


def _start_failed(name: str, label: str, what: str, *, detail: str = "", alerter: Optional[Alerter] = None) -> None:
    """One red card for a trading program that could not start (human ruling
    2026-12-29, item 4): it says stops are not being watched. Never raises:
    the card must not hide the failure it reports."""
    try:
        from execution.environment import load_environment

        load_environment()   # an alerter built before the keys load is silently disabled
        own = alerter is None
        if own:
            alerter = Alerter(status_path=datasafety.resolve_lab_data_dir(name) / "alerts_status.json")
        local = datetime.now(timezone.utc).astimezone(reports.NY)
        alerter.card(f"lab-{name}-start-failed-{local:%Y-%m-%d-%H%M%S}",
                     cards.start_failed_card(label, f"{local:%b} {local.day}, {local:%H:%M} ET", what, detail))
        if own:
            alerter.close()
    except Exception:  # noqa: BLE001
        logging.getLogger("lab").exception("the failed-start card could not be sent")


def _ai_snapshot(account: LabAccount, trader, reads=None) -> None:
    from lab.ai_trader import NY

    snap = (reads or account.adapter).account_snapshot()
    today = datetime.now(timezone.utc).astimezone(NY).date()
    # Gross exposure, face and leverage-adjusted, as fractions of equity
    # (ruling 2026-10-14, second, item 2); None before the first tick's gate.
    gross_face = gross_adjusted = None
    equity = float(snap.get("equity") or 0)
    if trader.gate is not None and equity > 0:
        face, adjusted = trader.gross()
        gross_face, gross_adjusted = round(float(face) / equity, 4), round(float(adjusted) / equity, 4)
    account.ledger.append(
        "snapshot", equity=snap.get("equity"), cash=snap.get("cash"),
        positions=[{"symbol": p.trade_symbol, "instrument": p.instrument, "quantity": p.quantity}
                   for p in trader.positions().values()],
        spend_today=trader.spent_today(today), high_water_mark=account.state.high_water_mark,
        kill_switch=account.state.kill_switch_tripped,
        gross_face=gross_face, gross_leverage_adjusted=gross_adjusted,
    )


def golden(name: str, with_brief: bool = False, day_trader: bool = False) -> int:
    """The AI trader's golden replay: production prompt, production request
    path, no broker. Also the live search->report round trip. ``--with-brief``
    runs it with the research brief switched on (its pre-ship replay, ruling
    2026-10-15), whatever lab.yaml says. ``--day-trader`` switches the
    day-trader rules on (ruling 2026-11-16): the cases then grade each idea's
    setup, and the confirm step's own cases run on the same client."""
    from lab import golden as golden_replay
    from lab.ai_trader import NY
    from lab.llm import LabLLM

    config = LabConfig.load()
    if config.ai_trader is None:
        print("no ai_trader config", file=sys.stderr)
        return 3
    # the replay grades the brief arm: every case sends it
    ai = config.ai_trader.model_copy(update={"brief_mode": "always"}) if with_brief else config.ai_trader
    if day_trader:
        ai = ai.model_copy(update={"day_trader": ai.day_trader.model_copy(update={"enabled": True})})
    renderer = brief_renderer(ai) if ai.brief_mode != "off" else None
    if renderer is not None:
        sample = renderer()
        print(f"research brief: {sample.chars} chars, ~{sample.tokens_estimate} tokens (~2.6 chars a token), "
              f"sha {sample.sha}, sections {sample.sections}")
    today = datetime.now(timezone.utc).astimezone(NY).date()
    llm = LabLLM(ai)
    results = golden_replay.run(ai, llm, today, brief=renderer)
    print(golden_replay.render(results, golden_replay.next_session(today)))
    passed = all(r.passed for r in results)
    if ai.day_trader.enabled:
        confirms = golden_replay.run_confirm(ai, llm, today)
        print(golden_replay.render_confirm(confirms))
        passed = passed and all(r.passed for r in confirms)
    return 0 if passed else 1


def roundtrip(name: str) -> int:
    """The order path, live, at minimum size, in the AI trader's paper
    account: buy then sell one SPY share and one SPY call (the rules engine's
    contract pick), each through the account's gate. Market hours only.
    Writes only scratch; the account ends flat in what it touched."""
    from datetime import timedelta
    from decimal import ROUND_UP, Decimal

    from lab.ai_trader import NY, AiTrader, Position, select_contract
    from risk_gate.schema import EquityBuyOrder, LimitExecution, OptionBuyToOpenOrder

    config = LabConfig.load()
    try:
        account = open_account(name, config, data_dir=_snapshot(name), allow_disabled=True)
    except LabRefused as refusal:
        print(f"LAB {name} REFUSED: {refusal}", file=sys.stderr)
        return 3
    if not account.adapter.market_clock().get("is_open"):
        print(f"LAB {name}: the market is closed; the round trip runs in session", file=sys.stderr)
        return 3
    quotes, chain, _ = _ai_parts(account, config)
    trader = AiTrader(account, config.ai_trader, llm=None, quotes=quotes, chain=chain)
    now = datetime.now(timezone.utc)
    today = now.astimezone(NY).date()
    trader.rebuild_gate(today)
    cents = Decimal("0.01")
    quote = quotes("SPY")
    if quote is None:
        print("no SPY quote", file=sys.stderr)
        return 3
    bid, ask = quote
    stock = Position(pid="rt-stock", symbol="SPY", instrument="etf", horizon="intraday", stop=Decimal("0"),
                     target=Decimal("0"), thesis="round trip", opened_at=now.isoformat())
    limit = (ask * Decimal("1.002")).quantize(cents, rounding=ROUND_UP)
    account.ledger.append("position_opened", pid=stock.pid, symbol="SPY", instrument="etf", horizon="intraday",
                          stop="0", target="0", thesis="round trip")
    stock.quantity = trader.work(EquityBuyOrder(symbol="SPY", quantity=Decimal("1"), sleeve="aggressive",
                                                execution=LimitExecution(limit_price=limit)),
                                 stock, "buy", limit, (bid + ask) / 2, reason="round_trip") or Decimal("0")
    print(f"stock leg: bought {stock.quantity} SPY at limit {limit} (mid {(bid + ask) / 2:.4f})")
    if stock.quantity:
        trader.close(stock, "round_trip", now)
    high = config.ai_trader.options.dte["intraday"][1]
    pick, why = select_contract(chain.chain_for("SPY", min_expiry=today, max_expiry=today + timedelta(days=high)),
                                "call", today, config.ai_trader.options)
    if pick is None:
        print(f"option leg: no contract ({why})")
    else:
        olimit = (pick.ask * Decimal("1.002")).quantize(cents, rounding=ROUND_UP)
        option = Position(pid="rt-option", symbol="SPY", instrument="call", horizon="intraday", stop=Decimal("0"),
                          target=Decimal("0"), thesis="round trip", opened_at=now.isoformat(), occ=pick.occ_symbol,
                          expiry=pick.expiration, right=pick.right, strike=pick.strike)
        account.ledger.append("position_opened", pid=option.pid, symbol="SPY", instrument="call", horizon="intraday",
                              stop="0", target="0", thesis="round trip", occ=pick.occ_symbol,
                              expiry=pick.expiration.isoformat(), right=pick.right, strike=str(pick.strike))
        order = OptionBuyToOpenOrder(symbol=pick.occ_symbol, underlying="SPY", right=pick.right,
                                     expiration=pick.expiration, strike=pick.strike, contracts=1,
                                     multiplier=pick.multiplier, execution=LimitExecution(limit_price=olimit))
        option.quantity = trader.work(order, option, "buy", olimit, pick.mid, reason="round_trip") or Decimal("0")
        print(f"option leg: bought {option.quantity} {pick.occ_symbol} at limit {olimit} (mid {pick.mid:.4f})")
        if option.quantity:
            trader.close(option, "round_trip", now)
    for event in account.ledger.events(["settled"]):
        print(f"  settled {event['side']} {event['symbol']}: {event['filled_qty']} at {event['avg_price']} "
              f"(limit {event['limit']}, modelled {event['modelled']}, {event['status']})")
    faults = account.ledger.events(["fault"])
    for event in faults:
        print(f"  FAULT {event['message']}")
    left = [p.symbol for p in account.adapter.get_positions() if p.symbol.startswith("SPY")]
    print(f"left holding after the round trip: {left or 'nothing in SPY'}")
    return 0 if not left and not faults else 1


def roundtrip_pullback(name: str) -> int:
    """The day-trader order paths, live, at minimum size, in the AI trader's
    paper account (human ruling 2026-11-16: a live round trip before it
    ships), each through the engine's own methods and the account's gate:
      A  a resting pullback limit far under SPY: placed, found working at the
         broker, expired after one minute and cancelled - nothing filled;
      B  a pullback limit at the ask: filled, written as a position whose stop
         and target come from the fill, then sold;
      C  a call's underlying trigger set at the price: it fires, the option is
         bought by the normal path (one contract), then sold.
    Market hours only. Writes only scratch; the account ends flat in SPY. It
    works only its own entries (never the copied ledger's positions)."""
    import time as _time
    from decimal import ROUND_DOWN, ROUND_UP, Decimal

    from lab.ai_trader import NY, AiTrader, usable_price

    config = LabConfig.load()
    try:
        account = open_account(name, config, data_dir=_snapshot(name), allow_disabled=True)
    except LabRefused as refusal:
        print(f"LAB {name} REFUSED: {refusal}", file=sys.stderr)
        return 3
    if not account.adapter.market_clock().get("is_open"):
        print(f"LAB {name}: the market is closed; the round trip runs in session", file=sys.stderr)
        return 3
    day = config.ai_trader.day_trader.model_copy(update={"enabled": True, "pullback_minutes": 1})
    ai = config.ai_trader.model_copy(update={"day_trader": day})
    quotes, chain, _ = _ai_parts(account, config)
    calendar = _calendar(account.api_key, account.api_secret, "round trip calendar")
    trader = AiTrader(account, ai, llm=None, quotes=quotes, chain=chain, calendar=calendar,
                      reader=_ai_reader(quotes, account))
    trader._max_units = Decimal("1")
    cents = Decimal("0.01")
    failures: list[str] = []

    def now() -> datetime:
        return datetime.now(timezone.utc)

    def price() -> Decimal:
        value = usable_price(trader._reader.quote("SPY"))
        if value is None:
            raise RuntimeError("no usable SPY price")
        return value

    def mine(pid: str) -> list[dict]:
        return [e for e in account.ledger.events() if e.get("pid") == pid]

    def work(pid: str, seconds: int) -> Optional[dict]:
        deadline = _time.monotonic() + seconds
        while _time.monotonic() < deadline:
            trader.rebuild_gate(now().astimezone(NY).date())
            row = trader.pending().get(pid)
            if row is None:
                break
            (trader._work_limit if row["kind"] == "limit" else trader._work_trigger)(row, now())
            _time.sleep(5)
        return next((e for e in mine(pid) if e["event"] == "pullback_done"), None)

    idea = {"symbol": "SPY", "instrument": "etf", "horizon": "intraday", "stop_pct": 1, "target_pct": 2,
            "confidence": 60, "theme": "broad_market", "setup": "trend_pullback", "thesis": "round trip",
            "source": "round trip", "invalidation": "none"}
    trader.rebuild_gate(now().astimezone(NY).date())
    # A: resting, then expired and cancelled
    here = price()
    level = (here * Decimal("0.97")).quantize(cents, rounding=ROUND_DOWN)
    trader._place_pullback(idea, now(), "round_trip_a", level, here)
    placed = [e for e in account.ledger.events(["pullback_placed"]) if e.get("scan") == "round_trip_a"]
    pid_a = placed[-1]["pid"] if placed else None
    order_a = next((e["order_id"] for e in mine(pid_a) if e["event"] == "pullback_order"), None) if pid_a else None
    if order_a is None:
        failures.append("A: the resting limit was not placed")
    else:
        status = account.adapter.get_order(order_a)
        print(f"A: resting limit {level} placed as {order_a}, broker status {status.status}")
        if status.is_terminal:
            failures.append(f"A: the resting limit was already terminal ({status.status})")
        done = work(pid_a, 120)
        final = account.adapter.get_order(order_a)
        print(f"A: ended {done and done.get('outcome')}: {done and done.get('detail')}; broker {final.status}, "
              f"filled {final.filled_quantity}")
        if not done or done.get("outcome") != "unfilled" or final.filled_quantity > 0:
            failures.append("A: the resting limit did not expire unfilled")
    # B: a limit at the ask fills; the position's levels come from the fill
    trader.rebuild_gate(now().astimezone(NY).date())
    ask = quotes("SPY")[1]
    level = (ask * Decimal("1.002")).quantize(cents, rounding=ROUND_UP)
    trader._place_pullback(idea, now(), "round_trip_b", level, price())
    placed = [e for e in account.ledger.events(["pullback_placed"]) if e.get("scan") == "round_trip_b"]
    pid_b = placed[-1]["pid"] if placed else None
    done = work(pid_b, 60) if pid_b else None
    opened = next((e for e in mine(pid_b) if e["event"] == "position_opened"), None) if pid_b else None
    if not done or done.get("outcome") != "filled" or opened is None:
        failures.append(f"B: the limit at the ask did not fill into a position ({done})")
    else:
        print(f"B: filled at {opened['anchor_mid']}; stop {opened['stop']}, target {opened['target']} (from the fill)")
        position = trader.positions().get(pid_b)
        if position is not None:
            trader.close(position, "round_trip", now())
    # C: a call's trigger at the price fires and buys one contract by the normal path
    trader.rebuild_gate(now().astimezone(NY).date())
    here = price()
    trader._place_pullback({**idea, "instrument": "call"}, now(), "round_trip_c",
                           (here * Decimal("1.001")).quantize(cents, rounding=ROUND_UP), here)
    placed = [e for e in account.ledger.events(["pullback_placed"]) if e.get("scan") == "round_trip_c"]
    pid_c = placed[-1]["pid"] if placed else None
    done = work(pid_c, 60) if pid_c else None
    if not done or done.get("outcome") != "filled":
        failures.append(f"C: the trigger did not buy the option ({done})")
    else:
        position = trader.positions().get(pid_c)    # the option is opened under the trigger's own pid
        if position is None or not position.occ:
            failures.append("C: the trigger reported a fill but no option position is open")
        else:
            print(f"C: bought {position.quantity} {position.occ} on the trigger; stop {position.stop}, "
                  f"target {position.target} (on the underlying, from its price at the trigger)")
            trader.close(position, "round_trip", now())
    ours = {pid for pid in (pid_a, pid_b, pid_c) if pid}
    for event in account.ledger.events(["settled"]):
        if event.get("pid") in ours:
            print(f"  settled {event['side']} {event['symbol']}: {event['filled_qty']} at {event['avg_price']} "
                  f"({event['status']})")
    faults = [e for e in account.ledger.events(["fault"]) if e.get("at", "") >= (now() - timedelta(minutes=10)).isoformat()]
    for event in faults:
        print(f"  FAULT {event['message']}")
    left = [p.symbol for p in account.adapter.get_positions() if p.symbol.startswith("SPY")]
    print(f"left holding after the round trip: {left or 'nothing in SPY'}")
    for failure in failures:
        print(f"FAIL {failure}")
    ok = not failures and not left and not faults
    print("PULLBACK ROUND TRIP: " + ("PASSED" if ok else "FAILED"))
    return 0 if ok else 1


def scoreboard(email: bool) -> int:
    """Read-only: every lab sleeve, the execution test and the main book
    against SPY and the leverage ladder. ``--email`` sends it on the DAILY
    tier (the Friday weekly unit runs it). The inputs and the board are
    ``lab.scoreboard_run``'s, shared with the dashboard's feed."""
    from lab import scoreboard as board_mod
    from lab import scoreboard_run

    src = scoreboard_run.inputs()
    board = scoreboard_run.board(src)
    today = src.today
    text = board_mod.render(board, today)
    print(text)
    if email:
        alerter = Alerter()
        # #reports: one plain line per account and whether it is too early to
        # judge; the full table attached (ruling 2026-10-12).
        alerter.card(f"lab-scoreboard-{today}", reports.scoreboard_report(
            board, today, text, board_mod.GRADE_AT, board_mod.VERDICT_AT))
        alerter.close()
    return 0


def _goal_scorecards(config, ai_events: list[dict], windows: list[tuple], now: Optional[datetime] = None) -> list:
    from lab import scoreboard_run

    return scoreboard_run.goal_scorecards(config, ai_events, windows, now=now)


def _read_ledger(path: Path) -> list[dict]:
    from lab import scoreboard_run

    return scoreboard_run.read_ledger(path)


# -- the LIVE mirror (GO LIVE, human ruling 2026-11-04) --------------------------------

LIVE = "live-mirror"


def _live_parts(config):
    """The read-only client, and the order-capable adapter ONLY when this
    process resolves live under Constraint #4 (else None: the mirror runs
    dry). A half-set live flag raises here and the process stops."""
    import os

    from execution import require_paper_or_confirmed_live
    from execution.robinhood import RobinhoodAgenticAdapter, RobinhoodMcp, TokenStore

    store = TokenStore(Path(os.path.expanduser(config.token_store)))
    reader = RobinhoodMcp(store, config.account_number)
    if require_paper_or_confirmed_live():
        return reader, None
    return reader, RobinhoodAgenticAdapter(RobinhoodMcp(store, config.account_number, allow_orders=True))


def live_check() -> int:
    """Read-only: the Agentic account as the mirror sees it. Never sends an order."""
    from execution.robinhood import RobinhoodMcp, TokenStore, settled_cash
    import os

    config = LabConfig.load().live_mirror
    mcp = RobinhoodMcp(TokenStore(Path(os.path.expanduser(config.token_store))), config.account_number)
    row, portfolio = mcp.account_row(), mcp.portfolio()
    positions = mcp.equity_positions()
    print(f"LIVE {config.account_number}: type {row.get('type')}, state {row.get('state')}, "
          f"{row.get('option_level')}; cash {portfolio.get('cash')}, settled {settled_cash(portfolio, row)}, "
          f"unsettled {row.get('unsettled_funds')}, pending deposits {portfolio.get('pending_deposits')}, "
          f"total {portfolio.get('total_value')}; buying power {portfolio.get('buying_power')}; "
          f"positions {len(positions)}; trade approvals {'ON' if mcp.approvals_required() else 'off'}")
    return 0


def _calendar(api_key: str, api_secret: str, source: str):
    """The exchange calendar from Alpaca's paper trading API (sweep
    2026-11-10): holidays and early closes for every session rule."""
    from execution import PAPER_BASE_URL
    from execution.market_calendar import MarketCalendar, alpaca_fetch

    return MarketCalendar(alpaca_fetch(PAPER_BASE_URL, api_key, api_secret),
                          lambda: datetime.now(timezone.utc), source=source)


def live_session() -> int:
    """The live mirror's session, inside agentic-lab-live-mirror only."""
    import time as _time

    from lab.config import AccountConfig, account_limits
    from lab.live_mirror import LiveMirror, NY, _clock_time

    from execution import load_environment
    from execution.robinhood import RobinhoodAuthLost

    load_environment()   # refuses a .env that carries a live flag (ruling 2026-11-04)
    lab_config = LabConfig.load()
    config = lab_config.live_mirror
    if datasafety.current_unit() != datasafety.lab_unit(LIVE):
        print(f"REFUSED: the live mirror runs only inside {datasafety.lab_unit(LIVE)}.service.", file=sys.stderr)
        return 2
    if config is None or not config.enabled or lab_config.ai_trader is None:
        print("LIVE mirror: not enabled in config/lab.yaml", file=sys.stderr)
        return 3
    reader, broker = _live_parts(config)
    directory = datasafety.resolve_lab_data_dir(LIVE)
    clock = lambda: datetime.now(timezone.utc)  # noqa: E731
    state = LabState.load(directory / "state.json")
    if state.account_number is None:
        state.account_number = config.account_number
    elif state.account_number != config.account_number:
        print(f"LIVE mirror pinned to {state.account_number}, config says {config.account_number}: refusing",
              file=sys.stderr)
        return 3
    alerter = Alerter(status_path=directory / "alerts_status.json")
    import os

    from lab.account import key_variables

    key_name, secret_name = key_variables(config.paper_account)   # read-only: the exchange calendar
    calendar = _calendar(os.environ.get(key_name, ""), os.environ.get(secret_name, ""), "Live mirror calendar")
    limits = account_limits(AccountConfig(enabled=True, label="LIVE MIRROR", sleeve="live_mirror",
                                          live_eligible=True, limits_overrides=config.limits_overrides))
    mirror = LiveMirror(
        config=config, ai_config=lab_config.ai_trader, reader=reader, broker=broker,
        paper_ledger=datasafety.lab_production_dir(config.paper_account) / "ledger.jsonl",
        ledger=Ledger(directory / "ledger.jsonl", clock), state=state, state_path=directory / "state.json",
        limits=limits, notify=lambda card: alerter.card(f"live-{card.happened}-{clock():%Y%m%dT%H%M%S%f}", card),
        clock=clock, halt_path=directory / "HALT", calendar=calendar)
    local = clock().astimezone(NY)
    session = calendar.session(local.date())
    if session is None:
        print(f"LIVE mirror: no session on {local.date()} (exchange calendar)")
        return 0
    start = datetime.combine(local.date(), _clock_time(config.session_start), NY)
    # an early close ends the session early; a calendar that cannot be read
    # (assumed session) keeps the full day, so exits stay watched
    end = (datetime.combine(local.date(), _clock_time(config.session_end), NY) if session.assumed
           else session.at(config.session_end))
    print(f"LIVE mirror: {'LIVE' if broker is not None else 'DRY (paper process: nothing is sent)'}; "
          f"session {start:%H:%M}-{end:%H:%M} ET")
    if clock() < start:
        _time.sleep((start - clock()).total_seconds())
    # the first tick starts the session (mirror.start), inside the loop's guard:
    # a broker error at the open is retried at the next tick, never fatal
    while clock() < end:
        try:
            mirror.tick()
        except RobinhoodAuthLost as error:   # the grant is gone: halt entries, one red card
            logging.getLogger("lab").error("live mirror: the Robinhood grant was refused: %s", error)
            mirror.ledger.append("fault", message=f"tick failed: {type(error).__name__}: {error}")
            mirror.grant_lost(error)
        except Exception as error:  # noqa: BLE001 - one bad tick must not end the session
            logging.getLogger("lab").exception("live mirror tick failed")
            mirror.ledger.append("fault", message=f"tick failed: {type(error).__name__}: {error}")
            when = clock().astimezone(NY)
            alerter.card("live-mirror-tick", cards.crash_card("Live mirror", f"{when:%b} {when.day}, {when:%H:%M} ET",
                                                              f"{type(error).__name__}: {error}"))
        _time.sleep(config.tick_seconds)
    if mirror.e.get("phase") == "mirroring":
        # skip-and-warn (human ruling 2026-12-29, item 4): a daily card whose
        # reads still fail is skipped with a warning; it never fails the session
        try:
            card = mirror.daily_card()
            if card is not None and broker is not None:
                alerter.card(f"live-mirror-day-{local.date()}", card)
        except Exception as error:  # noqa: BLE001
            logging.getLogger("lab").warning("live mirror: the daily card was skipped: %s: %s",
                                             type(error).__name__, error)
            datahealth.report("Live mirror broker", f"the daily card was skipped: {type(error).__name__}: {error}. "
                                                    f"The session had already ended; nothing was traded for it.")
    alerter.close()
    return 0


def monthly_review(month: Optional[str], scheduled: bool, post: bool, facts_only: bool,
                   golden_out: Optional[Path] = None) -> int:
    """The AI trader's monthly deep review (human ruling 2026-11-13, item 1).
    Read-only: the AI trader's and the live mirror's ledgers and the main
    book's learning files are read as files; the report goes to #reports
    (``--post``) and to ``<scratch>/reviews/``. Proposals wait for a ruling."""
    import os
    from datetime import timedelta

    from execution.market_data import AlpacaDailyBars, AlpacaMinuteBars
    from lab import monthly_review as review
    from lab import review_shadows as shadows
    from lab.ai_trader import NY
    from research.client import AnthropicResearchClient
    from research.config import ResearchConfig
    from risk_gate.sectors import SectorMap

    config = LabConfig.load()
    ai = config.ai_trader
    if ai is None:
        print("no AI trader configured", file=sys.stderr)
        return 1
    minute = AlpacaMinuteBars()       # loads the environment: the main book's data keys
    now = datetime.now(timezone.utc)
    today = now.astimezone(NY).date()
    reviews = datasafety.scratch_data_dir().parent / "reviews"
    if scheduled:
        calendar = _calendar(os.environ.get("ALPACA_API_KEY", ""), os.environ.get("ALPACA_API_SECRET", ""),
                             "monthly review calendar")
        # the first session, or the next four if the timer fired late (Persistent=true)
        if today not in review.first_sessions(calendar, today):
            print(f"{today} is not one of its month's first sessions; nothing to do")
            return 0
        month = review.previous_month(today)
        if (reviews / f"ai-trader-{month}.done").exists():
            print(f"the {month} review was already sent")
            return 0
    month = month or review.previous_month(today)
    start, end = review.month_bounds(month)
    ledger = datasafety.lab_production_dir("ai-trader") / "ledger.jsonl"
    if not ledger.exists():
        print(f"no AI trader ledger at {ledger}", file=sys.stderr)
        return 1
    events = review.read_jsonl(ledger)
    from lab.account import corrected

    live = corrected(review.read_jsonl(datasafety.lab_production_dir(LIVE) / "ledger.jsonl"))
    if not live:
        datahealth.report("AI trader monthly review", "the live mirror's ledger is missing or empty; its section "
                                                      "reads empty")
    main = datasafety.production_data_dir()
    grades = review.read_jsonl(main / "learning" / "idea_grades.jsonl") if main else []
    journal = review.read_jsonl(main / "learning" / "journal.jsonl") if main else []
    if not grades:
        datahealth.report("AI trader monthly review", "no idea grades from the learning run; the learning facts "
                                                      "read empty")
    symbols = sorted({e["symbol"] for e in events if e.get("event") == "position_opened"} | {"SPY"})
    raw = AlpacaDailyBars().bars_many(symbols, datetime.combine(start - timedelta(days=40), datetime.min.time(),
                                                                timezone.utc), now)
    daily = {s: {date_from(str(b["t"])): (float(b["o"]), float(b["c"])) for b in rows} for s, rows in raw.items()}
    if not daily.get("SPY"):
        print("no SPY bars: nothing can be measured against SPY", file=sys.stderr)
        return 1
    calendar = _calendar(os.environ.get("ALPACA_API_KEY", ""), os.environ.get("ALPACA_API_SECRET", ""),
                         "monthly review calendar")
    window = review.in_window(events, start, end)
    sim = shadows.Simulator(lambda symbol, a, b: minute.bars(symbol, a, b, "sip"), calendar,
                            intraday_close=ai.intraday_close, horizon_sessions=dict(ai.horizon_sessions), now=now,
                            report=datahealth.report)
    try:
        shadow_text = shadows.report(window, sim, today)
    finally:
        minute.close()
    sectors = SectorMap.load()
    facts, done = review.build_facts(events, live, start, end, lambda s: daily.get(s, {}),
                                     sector_of=sectors.sector_of, shadow_text=shadow_text, grades=grades,
                                     journal=journal, regime_start=ai.day_trader.regime_start)
    if golden_out is not None:
        # a golden case from a real month (the review prompt's replay set)
        import yaml

        golden_out.write_text(yaml.safe_dump({"id": f"month_{month}", "month": month,
                                              "facts": [[section, text] for _, section, text in facts.items],
                                              "trades": review.trade_table(done, dollars=False),
                                              "rules": review.rules_in_force(ai), "min": 1, "max": review.MAX_PROPOSALS},
                                             sort_keys=False, width=120, allow_unicode=True), encoding="utf-8")
        print(f"golden case written to {golden_out}")
    call = None
    if not facts_only:
        client = AnthropicResearchClient(ResearchConfig.load())

        def call(system: str, user: str, tool: dict):
            return client.single_call(system=system, user=user, tool=tool, model=ai.model, max_tokens=4000)

    diagnosis, proposals, dropped, cost, model = review.run(month, facts, done, review.rules_in_force(ai), call)
    text = review.render(month, facts, done, diagnosis, proposals, dropped, shadow_text, cost, model)
    label = date_from(month + "-01").strftime("%B %Y")
    # the goals scorecard (human ruling 2026-12-08, part 2): rendered AFTER the
    # model's call, into the human's report and card only - never the facts
    goal_lines: list[str] = []
    try:
        from lab import goals

        scorecards = _goal_scorecards(config, events, [(label, start, end), ("3 months", None, end)], now=now)
        text += "\n\n" + goals.render(scorecards)
        goal_lines = [f"Goals, {card.label}: {card.short()}" for card in scorecards]
    except Exception as error:  # noqa: BLE001 - the review still goes without them
        datahealth.report("AI trader monthly review", f"the goals scorecard failed ({type(error).__name__}: "
                                                      f"{error}); the review goes without it")
    won = sum(1 for t in done if t.pnl > 0)
    excess = [t.excess for t in done if t.excess is not None]
    trades_line = (f"Round trips closed: {len(done)}, {won} won, net {cards.usd(sum(t.pnl for t in done), signed=True)}"
                   + (f", {sum(excess) / len(excess) * 100:+.1f} points a trade against SPY" if excess else "") + ".")
    card = cards.monthly_review_card(label, trades_line, review.short(diagnosis), [p.title for p in proposals],
                                     cost, text, dropped=len([d for d in dropped if not d.startswith("facts only")]),
                                     goals=goal_lines)
    reviews.mkdir(parents=True, exist_ok=True)
    # a facts-only run has its own file (2026-12-02): it once overwrote the scheduled
    # review's report, diagnosis and proposals included
    saved = reviews / (f"ai-trader-{month}.facts.txt" if facts_only else f"ai-trader-{month}.txt")
    saved.write_text(text, encoding="utf-8")
    print(text)
    print(f"\n(saved to {saved})")
    if post or scheduled:
        alerter = Alerter()
        alerter.card(f"ai-trader-review-{month}", card)
        alerter.close()
        (reviews / f"ai-trader-{month}.done").write_text(now.isoformat(), encoding="utf-8")
    return 0


def review_golden(runs: int) -> int:
    """The monthly review prompt's golden replay (a prompt on the request path:
    CLAUDE.md § LLM Request-Path Changes). Each case's facts, trades and rules
    are a real month's, rendered by ``monthly-review --facts-only``; a run
    passes when the report parses, every proposal cites existing facts, none is
    dropped, the count is within the case's bounds and every proposal names a
    shadow test."""
    import yaml

    from execution import load_environment
    from lab import monthly_review as review
    from research.client import AnthropicResearchClient
    from research.config import ResearchConfig

    config = LabConfig.load().ai_trader
    load_environment()
    client = AnthropicResearchClient(ResearchConfig.load())
    path = Path(__file__).resolve().parents[2] / "config" / "golden" / "lab_monthly_review.yaml"
    golden = yaml.safe_load(path.read_text(encoding="utf-8"))
    print(f"monthly review golden: {path} on {config.model}, {runs} run(s) a case; "
          f"prompt {review.__file__}")
    failed, spend = [], 0.0
    for item in golden["cases"]:
        facts = review.Facts()
        for section, text in item["facts"]:
            facts.add(section, text)
        passes = 0
        for _ in range(runs):
            result = client.single_call(system=review.SYSTEM, user=review.user_prompt(
                item["month"], facts, item["trades"], item["rules"]), tool=review.tool(), model=config.model,
                max_tokens=4000)
            spend += float(result.est_cost_usd or 0)
            diagnosis, proposals, dropped = review.parse(result.structured, facts)
            text = " ".join(f"{p.title} {p.change}" for p in proposals).lower()
            banned = [w for w in item.get("banned_words", []) if w in text]
            ok = (bool(diagnosis) and not dropped and item["min"] <= len(proposals) <= item["max"]
                  and all(p.shadow_test for p in proposals) and not banned)
            passes += ok
            print(f"  {item['id']:24} {'PASS' if ok else 'FAIL'}  {len(proposals)} proposal(s), dropped {len(dropped)}"
                  + (f", banned words {banned}" if banned else ""))
            print(f"      diagnosis: {diagnosis[:400]}")
            for p in proposals:
                print(f"      {p.rank}. {p.title} [{', '.join(p.evidence)}]: {p.change[:220]}")
                print(f"         shadow: {p.shadow_test[:220]}")
            for d in dropped:
                print(f"      dropped: {d}")
        if passes * 2 <= runs:
            failed.append(item["id"])
    print(f"monthly review golden: {len(golden['cases']) - len(failed)}/{len(golden['cases'])} cases pass; "
          f"spend ${spend:.2f}" + (f"; FAILED: {', '.join(failed)}" if failed else ""))
    return 1 if failed else 0


def review_shadows() -> int:
    """Read-only: the AI trader review's shadows scored (human rulings
    2026-11-12) - for the 10-session read after the exit shadow's last day."""
    import os

    from execution.market_data import AlpacaMinuteBars
    from lab import review_shadows as shadows
    from lab import scoreboard as board_mod

    config = LabConfig.load()
    if config.ai_trader is None:
        print("no AI trader configured", file=sys.stderr)
        return 1
    path = datasafety.lab_production_dir("ai-trader") / "ledger.jsonl"
    if not path.exists():
        # never an empty report from a missing ledger (rule 2026-10-15)
        print(f"no AI trader ledger at {path}", file=sys.stderr)
        return 1
    events = board_mod.read_jsonl(path)
    minute = AlpacaMinuteBars()       # loads the environment: the main book's data keys
    calendar = _calendar(os.environ.get("ALPACA_API_KEY", ""), os.environ.get("ALPACA_API_SECRET", ""),
                         "review shadows calendar")
    now = datetime.now(timezone.utc)
    sim = shadows.Simulator(lambda symbol, start, end: minute.bars(symbol, start, end, "sip"), calendar,
                            intraday_close=config.ai_trader.intraday_close,
                            horizon_sessions=dict(config.ai_trader.horizon_sessions), now=now,
                            report=datahealth.report)
    try:
        print(shadows.report(events, sim, now.astimezone(shadows.NY).date(),
                             read_after=config.ai_trader.exit_shadow_until), end="")
    finally:
        minute.close()
    return 0


def fund_shadow() -> int:
    """Read-only (human ruling 2026-12-02, C): the AI trader's fund ideas
    against its single-name ideas, as traded and replayed since 2026-10-13,
    and the fund book from 2026-12-02, graded at 20 sessions."""
    import os

    from execution.alpaca import AlpacaAdapter
    from execution.market_data import AlpacaMinuteBars
    from lab import fund_shadow as fs
    from lab import review_shadows as shadows
    from lab import scoreboard as board_mod

    config = LabConfig.load()
    if config.ai_trader is None:
        print("no AI trader configured", file=sys.stderr)
        return 1
    path = datasafety.lab_production_dir("ai-trader") / "ledger.jsonl"
    if not path.exists():
        print(f"no AI trader ledger at {path}", file=sys.stderr)   # never an empty report (rule 2026-10-15)
        return 1
    events = board_mod.read_jsonl(path)
    minute = AlpacaMinuteBars()       # loads the environment: the main book's data keys
    calendar = _calendar(os.environ.get("ALPACA_API_KEY", ""), os.environ.get("ALPACA_API_SECRET", ""),
                         "fund shadow calendar")
    now = datetime.now(timezone.utc)
    today = now.astimezone(shadows.NY).date()
    sim = shadows.Simulator(lambda symbol, start, end: minute.bars(symbol, start, end, "sip"), calendar,
                            intraday_close=config.ai_trader.intraday_close,
                            horizon_sessions=dict(config.ai_trader.horizon_sessions), now=now,
                            report=datahealth.report)
    try:
        with AlpacaAdapter() as broker:   # read-only: the asset name decides what is a fund (ruling 2026-11-04)
            print(fs.report(events, sim, board_mod.fund_lookup(broker.asset_name), today,
                            calendar.sessions_between(fs.FORWARD_START, today)), end="")
    finally:
        minute.close()
    return 0


def _planner_parts(label: str):
    """Shared by the planner replay and its golden: the config, the data
    source on the main book's data keys (read-only), the calendar, the
    AI-trader ledger and a simulator on SIP minute bars."""
    import os

    import httpx

    from execution.alpaca import AlpacaAdapter
    from execution.market_data import DATA_BASE_URL, AlpacaMinuteBars
    from execution.vix import vix_history
    from lab import review_shadows as shadows
    from lab import scoreboard as board_mod
    from lab.planner_data import PlannerData

    config = LabConfig.load()
    minute = AlpacaMinuteBars()       # loads the environment: the main book's data keys
    key, secret = os.environ.get("ALPACA_API_KEY", ""), os.environ.get("ALPACA_API_SECRET", "")
    calendar = _calendar(key, secret, label)
    client = httpx.Client(base_url=DATA_BASE_URL, timeout=60.0, headers={
        "APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret})
    broker = AlpacaAdapter()          # read-only here: the asset list
    data = PlannerData(client, calendar=calendar, assets=broker.active_us_equities, vix=vix_history)
    now = datetime.now(timezone.utc)
    sim = shadows.Simulator(lambda symbol, start, end: minute.bars(symbol, start, end, "sip"), calendar,
                            intraday_close=config.ai_trader.intraday_close,
                            horizon_sessions=dict(config.ai_trader.horizon_sessions), now=now,
                            report=datahealth.report)
    path = datasafety.lab_production_dir("ai-trader") / "ledger.jsonl"
    events = board_mod.read_jsonl(path) if path.exists() else []
    return config, data, calendar, sim, events, (minute, client, broker)


def _evidence_brief(config) -> str:
    """The research brief's evidence library alone, fenced as in production
    (the shortlist and scoreboard are today's files, not a past day's)."""
    from lab import brief

    path = Path(__file__).resolve().parents[2] / config.ai_trader.brief_evidence_path
    lines, _ = brief.evidence_section(path)
    return "\n".join([brief.BEGIN, "EVIDENCE LIBRARY", *lines, brief.END])


def planner_replay(sessions: int, out_dir: Optional[str]) -> int:
    """Read-only (human ruling 2026-12-02, item 7): the planner over the last
    ``sessions`` completed sessions, beside the AI trader's own record."""
    from lab import planner_replay as rp
    from lab.llm import LabLLM
    from risk_gate.sectors import SectorMap

    config, data, calendar, sim, events, closers = _planner_parts("planner replay calendar")
    today = datetime.now(timezone.utc).astimezone(rp.NY).date()
    days: list = []
    cursor = today - timedelta(days=1)
    while len(days) < sessions and cursor > today - timedelta(days=sessions * 3):
        if calendar.session(cursor) is not None:
            days.append(cursor)
        cursor -= timedelta(days=1)
    days.sort()
    sectors = SectorMap.load()
    replay = rp.Replay(config.ai_trader, data, LabLLM(config.ai_trader), sim, sector_of=sectors.sector_of,
                       evidence=_evidence_brief(config), calendar=calendar)
    results = []
    try:
        for day in days:
            result = replay.day(day, days)
            results.append(result)
            print(f"{day}: regime {result.regimes}; armed {result.armed}, entered {result.fired}, "
                  f"skipped {result.skipped}; ${result.cost:.3f}", flush=True)
        current = rp.current_trader(events, days, sim)
        text = rp.report(results, current, days)
    finally:
        for closer in closers:
            closer.close()
    print("\n" + text)
    directory = Path(out_dir or (Path.home() / "agentic-scratch" / "planner"))
    directory.mkdir(parents=True, exist_ok=True)
    stamp = f"{days[0]}_{days[-1]}"
    (directory / f"replay-{stamp}.txt").write_text(text + "\n\nDETAIL\n" + rp.detail(results), encoding="utf-8")
    rp.save(directory / f"replay-{stamp}.json", results)
    print(f"(saved to {directory})")
    return 0


def _past_cases_golden(config):
    """PAST CASES IN PLANS, the golden replays' cases arm (rulings 2026-12-10,
    items 1-2): the AI trader's trade library rebuilt from its records into
    scratch (the production files read, never written), the config with the
    cases arm always on, and the source a replay asks: (moment, refs) -> the
    block and its case ids, from what was known before the moment."""
    import shutil

    from lab import library, past_cases
    from lab.account import corrected
    from lab.config import PastCasesConfig

    ai = config.ai_trader
    ai = ai.model_copy(update={"planner": ai.planner.model_copy(
        update={"past_cases": PastCasesConfig(mode="always", max_cases=ai.planner.past_cases.max_cases,
                                              thesis_chars=ai.planner.past_cases.thesis_chars)})})
    config = config.model_copy(update={"ai_trader": ai})
    paper = library.read_jsonl(datasafety.lab_production_dir("ai-trader") / "ledger.jsonl")
    main = datasafety.production_data_dir()
    live = corrected(library.read_jsonl(datasafety.lab_production_dir(LIVE) / "ledger.jsonl"))
    journal = library.read_jsonl(main / "learning" / "journal.jsonl") if main else []
    grades = library.read_jsonl(main / "learning" / "idea_grades.jsonl") if main else []
    backfilled = library.read_jsonl(main / "learning" / "lessons.jsonl") if main else []
    directory = datasafety.scratch_data_dir().parent / "lab" / "past-cases-golden"
    shutil.rmtree(directory / library.LIBRARY_DIR, ignore_errors=True)
    counts = library.sync(directory, library.build(paper, live, journal, grades, backfilled))
    print(f"past cases: a scratch library of {counts['cases']} case(s) in {directory} "
          f"(module {past_cases.__file__})")
    cfg = ai.planner.past_cases

    def source(when, refs):
        trend, risk = ("", "") if refs else past_cases.latest_regime(paper, when)
        return past_cases.block(directory, past_cases.refs_from(refs), trend=trend, risk=risk, limit=cfg.max_cases,
                                thesis_chars=cfg.thesis_chars, as_of=when)
    return config, source, directory


def _arms_golden(config, names):
    """The improvement plan's arms for a golden replay (human rulings
    2026-12-21): each named arm ALWAYS on, so the replay runs the arm's own
    prompt and rule; every other arm as configured."""
    from lab import arms as ab_arms

    if not names:
        return config
    ai = config.ai_trader
    block = ai.planner.arms
    for name in names:
        if name not in ab_arms.NAMES:
            raise SystemExit(f"unknown arm {name!r}: one of {', '.join(ab_arms.NAMES)}")
        block = block.model_copy(update={name: getattr(block, name).model_copy(update={"mode": "always",
                                                                                      "start": None})})
    ai = ai.model_copy(update={"planner": ai.planner.model_copy(update={"arms": block})})
    print(f"arms forced on: {', '.join(names)} (module {ab_arms.__file__})")
    return config.model_copy(update={"ai_trader": ai})


def _bar_apart(problems: list, arms: tuple) -> tuple[list, list]:
    """With the single-stock bar forced on, its confidence refusals are the
    rule working - the model is not told the number - so the golden counts
    them apart and never as a failure. A single-company idea with no catalyst
    stated stays a problem: the prompt states that rule."""
    from lab import planner

    if "single_stock_bar" not in arms:
        return problems, []
    return ([p for p in problems if planner.BAR_BLIND not in p], [p for p in problems if planner.BAR_BLIND in p])


def _cases_lines(shown) -> list[str]:
    return [f"past cases at {label}: {len(ids)} ({', '.join(ids[:5])})" for label, ids in shown]


def planner_golden(runs: int, live: bool, with_cases: bool = False, arms: tuple = ()) -> int:
    """The planner prompt's golden replay (CLAUDE.md § LLM Request-Path
    Changes): each case is a real past session (``config/golden/lab_planner.yaml``)
    replayed through its three plans with no search, graded structurally; with
    ``--live``, also the production request path (one plan pass WITH search on
    inputs computed now), validated item by item and arming nothing."""
    import yaml

    from lab import planner_replay as rp
    from lab.llm import LabLLM
    from risk_gate.sectors import SectorMap

    config, data, calendar, sim, _events, closers = _planner_parts("planner golden calendar")
    config = _arms_golden(config, arms)
    cases_source = None
    if with_cases:
        config, cases_source, _directory = _past_cases_golden(config)
    ai = config.ai_trader
    llm = LabLLM(ai)
    path = Path(__file__).resolve().parents[2] / "config" / "golden" / "lab_planner.yaml"
    cases = yaml.safe_load(path.read_text(encoding="utf-8"))["cases"]
    print(f"planner golden: {path} on {ai.model}, {runs} run(s) a case; prompt {rp.__file__}")
    failed, spend = [], 0.0
    sectors = SectorMap.load()
    try:
        for case in cases:
            day = date_from(str(case["day"]))
            # one universe fetch a case; each run starts with nothing open
            replay = rp.Replay(ai, data, llm, sim, sector_of=sectors.sector_of, evidence=_evidence_brief(config),
                               calendar=calendar, cases=cases_source)
            for run in range(runs):
                replay.open_trades = []
                result = replay.day(day, [day])
                spend += result.cost
                ok, problems = rp.grade(result)
                problems, by_bar = _bar_apart(problems, arms)
                ok = not problems
                print(f"  {case['id']:22} run {run + 1} {'PASS' if ok else 'FAIL'}  regimes "
                      f"{[f'{t}/{r}' for _, t, r in result.regimes]}; armed {result.armed}, entered {result.fired}, "
                      f"refused at the plan {result.refused_at_plan}; ${result.cost:.3f}"
                      + (f"; turned away by the bar {len(by_bar)}" if "single_stock_bar" in arms else ""))
                # with an arm forced on, also what the plans' items were refused for (the arm's own rule among them)
                refusals = [n for n in result.notes if " refused " in n and n not in problems[:6]][:8] if arms else []
                for line in ([n for n in result.notes if " armed " in n][:8] + refusals
                             + _cases_lines(result.cases_shown) + problems[:6]):
                    print(f"      {line[:220]}")
                if not ok:
                    failed.append(f"{case['id']} run {run + 1}")
        if live:
            stocks = rp.Replay(ai, data, llm, sim, sector_of=sectors.sector_of, evidence=None,
                               calendar=calendar).liquid(datetime.now(timezone.utc).astimezone(rp.NY).date(),
                                                         [datetime.now(timezone.utc).astimezone(rp.NY).date()])
            for run in range(runs):
                now = datetime.now(timezone.utc)
                past, ids = cases_source(now, []) if cases_source is not None else (None, [])
                ok, text, cost = rp.live_plan(ai, data, llm, now, stocks, past_cases=past)
                spend += cost
                print(f"  {'live (search)':22} run {run + 1} {'PASS' if ok else 'FAIL'}"
                      + (f"; past cases shown {len(ids)} ({', '.join(ids)})" if cases_source is not None else ""))
                print("\n".join(f"      {line[:220]}" for line in text.splitlines()))
                if not ok:
                    failed.append(f"live run {run + 1}")
    finally:
        for closer in closers:
            closer.close()
    total = len(cases) * runs + (runs if live else 0)
    print(f"planner golden: {total - len(failed)}/{total} runs pass; spend ${spend:.2f}"
          + (f"; FAILED {failed}" if failed else ""))
    return 1 if failed else 0


def _prep_cycle(config, data, calendar, directory, *, card=None, ledger=None, cases_dir=None):
    """The overnight prep cycle (ruling 2026-12-04) over the AI trader's ledger (read-only)."""
    from lab import scoreboard as board_mod
    from lab.llm import LabLLM
    from lab.prep_cycle import PrepCycle

    path = datasafety.lab_production_dir("ai-trader") / "ledger.jsonl"
    renderer = brief_renderer(config.ai_trader)

    def brief_text():
        try:
            return renderer().text
        except Exception:  # noqa: BLE001 - reference data never stops the prep
            return None
    return PrepCycle(config.ai_trader, data, LabLLM(config.ai_trader), calendar, directory,
                     ai_events=lambda: board_mod.read_jsonl(path) if path.exists() else [], ledger=ledger,
                     card=card, brief=brief_text, cases_dir=cases_dir or path.parent)


def ai_prep(step: Optional[str]) -> int:
    """The overnight prep cycle's evening pass and watch (ruling 2026-12-04),
    in unit agentic-lab-ai-prep: it writes data-lab/ai-prep (its own tree);
    anywhere else every write lands in scratch."""
    from lab import planner_prep as prep
    from lab.account import Ledger
    from lab.prep_cycle import target_session

    config, data, calendar, _sim, _events, closers = _planner_parts("ai prep calendar")
    if not config.ai_trader.planner.prep_enabled:
        print("the overnight prep cycle is off (planner.prep_enabled: false); nothing run")
        return 0
    directory = datasafety.resolve_lab_data_dir(prep.PREP_ACCOUNT)
    alerter = Alerter(status_path=directory / "alerts_status.json")
    datahealth.set_sink(data_sink("AI trader prep"))
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M")

    def card(happened: str, lines: list) -> None:
        alerter.card(f"ai-prep-{stamp}-{happened[:20]}", cards.Card("AI trader prep", happened, cards.GOOD,
                                                                    tuple(lines)))
    cycle = _prep_cycle(config, data, calendar, directory, card=card,
                        ledger=Ledger(directory / "ledger.jsonl", lambda: datetime.now(timezone.utc)))
    now = datetime.now(timezone.utc)
    local = now.astimezone(reports.NY)
    try:
        if step is None:
            session = calendar.session(local.date())
            after_close = session is not None and now >= session.close
            due = after_close and prep.load_draft(directory, target_session(calendar, now)) is None
            step = "evening" if due else "watch"
        if step == "evening":
            result = cycle.evening(now)
            if result is not None:
                print(f"draft for {result.session}: {len(result.draft['scenarios'])} scenario(s), "
                      f"{len(result.refused)} refused; ${result.cost:.3f}")
        session = target_session(calendar, now)
        watch = cycle.watch(now, session)
        cycle.record_watch(watch, session)
        print(f"watch for {session}: {len(watch.moves)} moves, {len(watch.results)} results, "
              f"{len(watch.flags)} flag(s)")
    finally:
        alerter.close()
        for closer in closers:
            closer.close()
    return 0


def prep_dryrun(evenings_text: str, runs: int = 1, golden: bool = False, with_cases: bool = False,
                arms: tuple = ()) -> int:
    """Read-only (ruling 2026-12-04): the prep cycle on past evenings, the
    morning update and the session's triggers; ``golden`` grades it."""
    from lab import planner_prep as prep
    from lab import prep_dryrun as dry
    from lab.planner_replay import Replay
    from risk_gate.sectors import SectorMap

    config, data, calendar, sim, _events, closers = _planner_parts("prep dry run calendar")
    config = _arms_golden(config, arms)
    cases_dir = None
    if with_cases:
        config, _source, cases_dir = _past_cases_golden(config)
    ai = config.ai_trader
    directory = datasafety.scratch_data_dir().parent / "lab" / "ai-prep-dryrun"
    cycle = _prep_cycle(config, data, calendar, directory, cases_dir=cases_dir)
    replay = Replay(ai, data, cycle.llm, sim, sector_of=SectorMap.load().sector_of, evidence=None, calendar=calendar)
    evenings = [date_from(d.strip()) for d in evenings_text.split(",") if d.strip()]
    all_runs, failed = [], []
    try:
        for evening in evenings:
            for n in range(runs):
                run = dry.run_day(evening, cycle, ai, data, cycle.llm, calendar, replay, cycle._brief())
                all_runs.append(run)
                ok, problems = dry.grade(run)
                problems, by_bar = _bar_apart(problems, arms)
                ok = not problems
                print(f"{evening} run {n + 1}: {'PASS' if ok else 'FAIL'}; draft {run.scenarios}, armed "
                      f"{len(run.armed)}, ${run.evening_cost + run.morning_cost:.2f}"
                      + (f"; turned away by the bar {len(by_bar)}" if "single_stock_bar" in arms else ""), flush=True)
                for p in (_cases_lines(run.cases_shown) if with_cases else []) + problems[:6] + by_bar[:8]:
                    print(f"    {p[:200]}")
                if not ok:
                    failed.append(f"{evening} run {n + 1}")
    finally:
        for closer in closers:
            closer.close()
    text = dry.report(all_runs)
    print("\n" + text)
    if golden:
        total = len(all_runs)
        print(f"prep golden: {total - len(failed)}/{total} runs pass" + (f"; FAILED {failed}" if failed else ""))
    out = Path.home() / "agentic-scratch" / "planner" / ("prep-golden.txt" if golden else "prep-dryrun.txt")
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    print(f"(saved to {out})")
    return 1 if golden and failed else 0


def inverse_dryrun(replay_path: str, equity_text: str) -> int:
    """Read-only (human ruling 2026-12-02, later, item 4): the live mirror's
    1x inverse stand-in applied to the planner replay's bearish trades, and
    the paper AI trader's own index puts since 2026-10-13, at live equity."""
    from decimal import Decimal

    from execution.market_data import AlpacaMinuteBars
    from lab import inverse_dryrun as dry

    config, _data, _calendar, sim, events, closers = _planner_parts("inverse dry run calendar")
    minute = closers[0] if isinstance(closers[0], AlpacaMinuteBars) else AlpacaMinuteBars()
    path = Path(replay_path)
    rows = json.loads(path.read_text(encoding="utf-8"))
    detail_path = path.with_suffix(".txt")
    detail = detail_path.read_text(encoding="utf-8") if detail_path.exists() else ""
    cases = dry.from_replay(rows, detail) + dry.from_paper(events, date_from("2026-10-13"))
    equity = Decimal(equity_text)
    try:
        results = dry.run(cases, lambda s, a, b: minute.bars(s, a, b, "sip"), sim, equity)
    finally:
        for closer in closers:
            closer.close()
    text = dry.report(results, equity)
    print(text)
    out = Path.home() / "agentic-scratch" / "planner" / "inverse-dryrun.txt"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    print(f"(saved to {out})")
    return 0


def day_trader_dryrun(day_text: str, with_confirm: bool, golden_out: Optional[str]) -> int:
    """Read-only (human ruling 2026-11-16): the day-trader rules replayed on a
    day's REAL AI-trader ideas - which would have been refused, which turned
    into pullback orders, and where those would have filled."""
    import os

    import httpx
    import yaml

    from execution.market_data import DATA_BASE_URL, AlpacaMinuteBars
    from lab import day_trader_dryrun as dry
    from lab import scoreboard as board_mod
    from lab.intraday import IntradayData

    config = LabConfig.load()
    ai = config.ai_trader
    path = datasafety.lab_production_dir("ai-trader") / "ledger.jsonl"
    if not path.exists():
        print(f"no AI trader ledger at {path}", file=sys.stderr)
        return 1
    events = board_mod.read_jsonl(path)
    day = date_from(day_text)
    minute = AlpacaMinuteBars()       # loads the environment: the main book's data keys
    key, secret = os.environ.get("ALPACA_API_KEY", ""), os.environ.get("ALPACA_API_SECRET", "")
    calendar = _calendar(key, secret, "day-trader dry run calendar")
    client = httpx.Client(base_url=DATA_BASE_URL, timeout=20.0,
                          headers={"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret})
    intraday = IntradayData(ai.day_trader, client, calendar=calendar)
    try:
        rows = dry.run(events, day, ai, context=lambda s, t, p: intraday.context(s, t, p),
                       bars=lambda s, a, b: minute.bars(s, a, b, "sip"), calendar=calendar,
                       now=datetime.now(timezone.utc))
        if with_confirm:
            from lab.llm import LabLLM

            on = ai.model_copy(update={"day_trader": ai.day_trader.model_copy(update={"enabled": True})})
            spend = dry.confirm(rows, on, LabLLM(on), events, day)
            print(f"(confirm step on the real ideas: ${spend:.3f})")
        print(dry.render(rows, day))
        if golden_out:
            Path(golden_out).write_text(yaml.safe_dump({"cases": dry.golden_cases(rows, events, day)}, sort_keys=False,
                                                       allow_unicode=True, width=120), encoding="utf-8")
            print(f"confirm-step golden cases written to {golden_out}")
    finally:
        minute.close()
        client.close()
    return 0


def thesis_dryrun(at_text: str, slot: str, pids: list[str], call: bool, golden_out: Optional[str]) -> int:
    """The daily thesis check (human rulings 2026-12-10, items 3-4) on the
    AI trader's REAL positions open at ``at``: each case as the engine would
    build it then (``lab.thesis_check.assemble``: the production ledger as of
    that time, read only; the day's IEX minutes, SIP daily bars, headlines).
    With ``--call``, the engine's own ``_thesis_check`` runs on a SCRATCH copy
    of the ledger (the production client and model: the live round trip, a
    fraction of a cent a case). The broken-exit shadow reads a live quote only
    when ``at`` is within 10 minutes of now. ``--golden-out`` writes the cases
    frozen for the golden, expected verdicts left for a human."""
    import os
    import shutil
    from datetime import timedelta
    from decimal import Decimal
    from types import SimpleNamespace

    import httpx
    import yaml

    from execution import AlpacaPriceSource, load_environment
    from execution.market_data import DATA_BASE_URL
    from execution.quotes import QuoteReader
    from execution.vix import vix_history
    from lab import scoreboard as board_mod
    from lab import thesis_check as tc
    from lab import thesis_golden as tg
    from lab.account import Ledger
    from lab.ai_trader import NY, AiTrader, replay_positions
    from lab.planner_data import PlannerData

    config = LabConfig.load()
    ai = config.ai_trader
    path = datasafety.lab_production_dir("ai-trader") / "ledger.jsonl"
    if not path.exists():
        print(f"no AI trader ledger at {path}", file=sys.stderr)
        return 1
    events = board_mod.read_jsonl(path)
    at = datetime.strptime(at_text, "%Y-%m-%d %H:%M").replace(tzinfo=NY)
    load_environment()
    key, secret = os.environ.get("ALPACA_API_KEY", ""), os.environ.get("ALPACA_API_SECRET", "")
    calendar = _calendar(key, secret, "thesis dry run calendar")
    client = httpx.Client(base_url=DATA_BASE_URL, timeout=30.0,
                          headers={"APCA-API-KEY-ID": key, "APCA-API-SECRET-KEY": secret})
    data = PlannerData(client, calendar=calendar, vix=vix_history)
    seen = [e for e in events if datetime.fromisoformat(str(e["at"])) <= at]
    held = [p for p in replay_positions(seen).values() if not pids or p.pid in pids]
    if slot == "open":
        held = [p for p in held if p.opened_day < at.date()]
    print(f"{len(held)} position(s) open at {at:%Y-%m-%d %H:%M} ET ({slot} check)")
    cases = []
    try:
        if call:
            scratch = datasafety.scratch_data_dir().parent / "thesis-dryrun"
            if scratch.exists():
                shutil.rmtree(scratch)
            scratch.mkdir(parents=True)
            shutil.copy2(path, scratch / "ledger.jsonl")
            ledger = Ledger(scratch / "ledger.jsonl", lambda: datetime.now(timezone.utc))
            live = abs(datetime.now(timezone.utc) - at) < timedelta(minutes=10)
            prices = AlpacaPriceSource(api_key=key, api_secret=secret)
            empty = SimpleNamespace(bid=None, ask=None, value=None, trigger=None, last=None, wide=None)
            reader = (QuoteReader(lambda s: None, sides=prices.sides, last_trade=prices.last_trade,
                                  engine="thesis dry run") if live else SimpleNamespace(quote=lambda s: empty))
            from lab.llm import LabLLM

            on = ai.model_copy(update={"thesis_check": ai.thesis_check.model_copy(update={"enabled": True})})
            trader = SimpleNamespace(config=on, notes=[], account=SimpleNamespace(ledger=ledger), llm=LabLLM(on),
                                     planner=SimpleNamespace(data=data), spent_today=lambda d: Decimal("0"),
                                     _reader=reader)
        for position in held:
            case = tc.assemble(events, position.pid, slot=slot, now=at, data=data,
                               or_minutes=ai.day_trader.opening_range_minutes,
                               max_headlines=ai.thesis_check.max_headlines)
            print("=" * 100)
            print(f"{position.pid} {position.symbol} {position.instrument} opened {position.opened_at}")
            print(tc.user_prompt(case))
            if call:
                AiTrader._thesis_check(trader, position, slot, at)
                row = ledger.events(["thesis_check"])[-1]
                print(f"--> {row.get('outcome')}: {row.get('verdict')} / {row.get('action')} / invalidation "
                      f"{row.get('invalidation_met')}: {row.get('reason')}  (${row.get('cost_usd')}, "
                      f"{row.get('input_tokens')} in / {row.get('output_tokens')} out; shadow "
                      f"{row.get('shadow_exit')})")
            cases.append({"name": f"{at:%Y-%m-%d_%H%M}_{position.symbol}_{position.pid}", "pid": position.pid,
                          "slot": slot, "expect": [], "why": "",
                          "never_shown": tg.never_shown(events, position.pid), "case": tg.snapshot(case)})
    finally:
        client.close()
    if golden_out:
        Path(golden_out).write_text(yaml.safe_dump({"cases": cases}, sort_keys=False, allow_unicode=True, width=120),
                                    encoding="utf-8")
        print(f"{len(cases)} case(s) written to {golden_out}; set each case's expect after checking its facts")
    return 0


def thesis_golden(runs: int) -> int:
    """The thesis check's golden replay (ruling 2026-12-10): real positions
    frozen at a real check time, on the production client and pinned model."""
    import yaml

    from lab import thesis_golden as tg
    from lab.llm import LabLLM

    config = LabConfig.load()
    ai = config.ai_trader
    path = Path(__file__).resolve().parents[2] / "config" / "golden" / "lab_thesis_check.yaml"
    cases = (yaml.safe_load(path.read_text(encoding="utf-8")) or {}).get("cases") or []
    unset = [c["name"] for c in cases if not c.get("expect")]
    if unset:
        print(f"cases with no expected verdict: {unset}", file=sys.stderr)
        return 3
    results = tg.run(cases, LabLLM(ai), model=ai.thesis_check.model, max_tokens=ai.thesis_check.max_tokens, runs=runs)
    print(tg.render(results))
    return 0 if all(r.passed for r in results) else 1


def date_from(text: str):
    from datetime import date

    return date.fromisoformat(text[:10])

def main(argv: list[str] | None = None) -> int:
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")
    # one INFO line per HTTP request (the mirror's MCP polling: ~45k a day) drowned
    # the journal (human ruling 2026-11-10)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    # DATA HEALTH (global rule 2026-10-15): an expected fetch empty or failed is a yellow card
    datahealth.set_sink(data_sink("Paper lab"))
    parser = argparse.ArgumentParser(prog="python -m lab")
    sub = parser.add_subparsers(dest="command", required=True)
    p = sub.add_parser("tick")
    p.add_argument("account")
    p.add_argument("--dry-run", action="store_true")
    p = sub.add_parser("status")
    p.add_argument("accounts", nargs="*")
    p = sub.add_parser("halt")
    p.add_argument("account")
    p.add_argument("--reason", required=True)
    p = sub.add_parser("resume")
    p.add_argument("account")
    p.add_argument("--ack", required=True)
    p = sub.add_parser("scoreboard")
    p.add_argument("--email", action="store_true")
    for name in ("run", "golden", "roundtrip"):
        p = sub.add_parser(name)
        p.add_argument("account")
        if name == "golden":
            p.add_argument("--with-brief", action="store_true")
            # the day-trader rules switched on for the replay (ruling 2026-11-16)
            p.add_argument("--day-trader", action="store_true")
        if name == "roundtrip":
            p.add_argument("--pullback", action="store_true")
    p = sub.add_parser("retry-option-round-trip")
    p.add_argument("--reason", required=True)
    sub.add_parser("live-check")
    sub.add_parser("live-mirror")
    sub.add_parser("review-shadows")
    sub.add_parser("fund-shadow")
    p = sub.add_parser("planner-replay")
    p.add_argument("--sessions", type=int, default=20)
    p.add_argument("--out")
    p = sub.add_parser("ai-prep")
    p.add_argument("--evening", dest="step", action="store_const", const="evening")
    p.add_argument("--watch", dest="step", action="store_const", const="watch")
    p = sub.add_parser("prep-dryrun")
    p.add_argument("--evenings", required=True)
    p = sub.add_parser("prep-golden")
    p.add_argument("--evenings", default="2026-12-01,2026-12-03")
    p.add_argument("--runs", type=int, default=2)
    p.add_argument("--past-cases", action="store_true", help="the cases arm on (past cases in plans)")
    p.add_argument("--arm", action="append", default=[], help="an improvement-plan arm forced on (repeatable)")
    p = sub.add_parser("inverse-dryrun")
    p.add_argument("--replay", required=True)
    p.add_argument("--equity", default="976")
    p = sub.add_parser("planner-golden")
    p.add_argument("--runs", type=int, default=3)
    p.add_argument("--live", action="store_true")
    p.add_argument("--past-cases", action="store_true", help="the cases arm on (past cases in plans)")
    p.add_argument("--arm", action="append", default=[], help="an improvement-plan arm forced on (repeatable)")
    p = sub.add_parser("day-trader-dryrun")
    p.add_argument("--day", required=True)
    p.add_argument("--confirm", action="store_true")
    p.add_argument("--golden-out")
    p = sub.add_parser("monthly-review")
    p.add_argument("--month")
    p.add_argument("--scheduled", action="store_true")
    p.add_argument("--post", action="store_true")
    p.add_argument("--facts-only", action="store_true")
    p.add_argument("--golden-out")
    p = sub.add_parser("review-golden")
    p.add_argument("--runs", type=int, default=3)
    p = sub.add_parser("thesis-dryrun")
    p.add_argument("--at", required=True, help="the check time, ET: 'YYYY-MM-DD HH:MM'")
    p.add_argument("--slot", choices=("midday", "open"), default="midday")
    p.add_argument("--pid", action="append", default=[])
    p.add_argument("--call", action="store_true")
    p.add_argument("--golden-out")
    p = sub.add_parser("thesis-golden")
    p.add_argument("--runs", type=int, default=3)
    args = parser.parse_args(argv)
    if args.command == "day-trader-dryrun":
        return day_trader_dryrun(args.day, args.confirm, args.golden_out)
    if args.command == "thesis-dryrun":
        return thesis_dryrun(args.at, args.slot, args.pid, args.call, args.golden_out)
    if args.command == "thesis-golden":
        return thesis_golden(args.runs)
    if args.command == "fund-shadow":
        return fund_shadow()
    if args.command == "planner-replay":
        return planner_replay(args.sessions, args.out)
    if args.command == "planner-golden":
        return planner_golden(args.runs, args.live, args.past_cases, tuple(args.arm))
    if args.command == "inverse-dryrun":
        return inverse_dryrun(args.replay, args.equity)
    if args.command == "ai-prep":
        return ai_prep(args.step)
    if args.command == "prep-dryrun":
        return prep_dryrun(args.evenings)
    if args.command == "prep-golden":
        return prep_dryrun(args.evenings, runs=args.runs, golden=True, with_cases=args.past_cases,
                           arms=tuple(args.arm))
    if args.command == "review-shadows":
        return review_shadows()
    if args.command == "monthly-review":
        return monthly_review(args.month, args.scheduled, args.post, args.facts_only,
                              Path(args.golden_out) if args.golden_out else None)
    if args.command == "review-golden":
        return review_golden(args.runs)
    if args.command == "live-check":
        return live_check()
    if args.command == "live-mirror":
        return live_session()
    command = args.command
    if command in OPERATOR_COMMANDS:
        # halt / resume write the account's production data by declaration
        # (a human at a shell must be able to stop an account); nothing else may.
        datasafety.declare_operator(command)
    if args.command == "tick":
        return tick(args.account, args.dry_run)
    if args.command == "status":
        return status(args.accounts)
    if args.command == "halt":
        return halt(args.account, args.reason)
    if args.command == "retry-option-round-trip":
        return retry_option_round_trip(args.reason)
    if args.command == "run":
        return run_session(args.account)
    if args.command == "scoreboard":
        return scoreboard(args.email)
    if args.command == "golden":
        return golden(args.account, args.with_brief, args.day_trader)
    if args.command == "roundtrip":
        return roundtrip_pullback(args.account) if args.pullback else roundtrip(args.account)
    return resume(args.account, args.ack)


if __name__ == "__main__":
    sys.exit(main())
