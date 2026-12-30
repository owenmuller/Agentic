# Session Notes

Rolling handover between sessions. Written at the end of a session, read at the start
of the next one. `CLAUDE.md` is the constitution and does not change here; this file is
only ever a record of where the work got to and what comes next.

**Last updated:** 2026-08-19 · runtime migrating to VPS (system of record moves at cutover); Robinhood spike complete (GO verdict); first paper session ran on the laptop 2026-08-19 (late start — missed 6:15 trigger, laptop was asleep)

---

## PAPER PERIOD: started 2026-08-18

CLAUDE.md build order step 7 is running: **all three classes wired.** Class 3 =
EDGAR 13F; Class 2 = Quiver congressional disclosures; Class 1 = @nolimitgains plus
the Trump leg via X mirror accounts (decided and human-approved 2026-08-18).

### The Trump leg: live via mirrors; Truth API consciously deferred

Decision 2026-08-18: ride X mirror accounts on the existing fetcher rather than
subscribe to TMTG's Truth API. **The upgrade decision belongs to attribution data**
— if Class 1's Trump-sourced trades earn, mirror latency (~1–3 min measured) is the
quantifiable cost that a Truth API subscription would buy back, and the attribution
report prices that trade. Revisit when Class 1 attribution has a track record.

Mirrors picked (verified active 2026-08-18 against the Truth Social archive, both
text-based, both prompt — relay latency measured via tweet-id snowflake timestamps):

- `trump_mirror_ttox` = **@TrumpTruthOnX** (primary): automated relay, ~1-min claim
  consistent with observed timestamps, original "(TS: ...)" stamp in the text.
- `trump_mirror_tdp` = **@TrumpDailyPosts** (secondary): 28K posts, full text with
  original-timestamp header, ~2.5-min measured relay on a market-moving post.

Mechanics: `type: mirror` + `mirror_of: trump_posts` in signals.yaml. Signals are
**attributed to trump_posts** (research context, credibility, attribution) while the
audit record preserves the deliverer (`SignalSnapshot.delivered_by`). Mirror signals'
external ids are normalised content keys, so the same Truth arriving through both
mirrors is ONE signal and one research pass — and the queue's dedup is now seeded
from the audit log at startup, so a restart cannot re-buy a Truth it already scored
whichever mirror re-delivers it. The research prompt carries a MIRROR PROVENANCE
block (outside the fence): unofficial mirror, verification against Truth Social /
news coverage is part of the pass, and an unverifiable post MUST come back
`no_position`. Mirror health: a mirror silent for 2+ trading days (configurable per
source) gets a MIRROR line in run.log at session start — quiet principal or dead
bot, a human checks which.

**Budget collision — RESOLVED 2026-08-18 (human ruling): the pre-filter, not a
bigger budget.** `orchestrator/prefilter.py`: a trump_posts signal (mirror-delivered
included — the filter keys on the attributed source) is researched only if it names
an instrument (the scanner's own deterministic ticker extraction) or matches a theme
stem from `research_prefilter_themes` in signals.yaml (tariff, energy, defense,
crypto, rate, fed, chip, china, ~30 stems; word-prefix, case-blind). Placement per
the ruling: at research dispatch in the loop, BEFORE the budget — scanners stay dumb
emitters. Every filtered post writes a `stage_rejection` with stage/code
`pre_filter`, so the trail shows every Truth that arrived and why it was skipped; if
attribution ever suggests the filter eats alpha, read what it skipped. Budget replay
excludes pre-filtered ids (they spent nothing), and the seeded queue stops re-
filtering the same Truth daily. `max_research_passes_per_day` stays 40.

**Class 1 blocker — CLEARED 2026-08-18:** the App was attached to the pay-per-use
Project (Production) and `X_BEARER_TOKEN` regenerated. Live smoke green same day:
25 real posts from @nolimitgains over 6 days, 25 posts billed (~$0.13). All three
Class 1 sources (@nolimitgains + both Trump mirrors) poll live from the next
scheduled session. Alpaca paper keys landed 2026-08-18; all 6 keyed integration
tests pass. First supervised end-to-end cycle ran the same day: 3 real filings polled,
3 real research passes, all three returned `no_position` at high confidence (82/83/80)
— no order placed, complete audit trail in `data/audit.jsonl`. The step-7 clock
(2–4 weeks minimum before any live-mode discussion) starts from the scheduled runs,
and what it can prove with Class 3 alone is limited: 13Fs anchor conviction, they
rarely trade. The period gets meaningful when Class 1/2 credentials land.

### Class 2: live 2026-08-18 (attribution clock starts now)

`signals/quiver.py` — QuiverCongressFetcher against api.quiverquant.com (Hobbyist,
$30/mo, Bearer auth from `QUIVER_API_KEY` in `.env`). One request per hourly poll
regardless of watchlist size; same citizenship as EDGAR (0.5s min interval, one
logged retry on 429/5xx). Every signal's content carries BOTH dates labelled —
transaction date and report date — plus the computed lag in days, so the staleness
the priced-in analysis must reason about is inside the fenced data block, not
inferred. Live smoke (`QUIVER_LIVE_TESTS=1`) passed same day: 2 real Pelosi
disclosures parsed from the live feed.

Dedup across restarts is now systemic, not per-fetcher: disclosures get a
deterministic identity hash, filings their accession, and both fetchers seed their
seen-sets at startup from `AuditLog.researched_external_ids()` — research already
paid for is never re-bought, while a signal that was queued but never researched
left no record and correctly re-emits. (This also fixed a real Class 3 defect: every
daily restart had been re-researching the same filings.)

**Feed costs are in the attribution report.** `monthly_cost` per source in
signals.yaml (Quiver 30, everything else 0), prorated at window_days/30; the report
states gross AND net per class and the human-review flag now fires on NET — a class
must out-earn its own feed. A paid class with no decisions still shows its bleed.
Run it: `python -m orchestrator attribution`.

**Single-instance protection** (predates none of this — added first): `orchestrator
run` holds an OS-level lock on `data/orchestrator.lock`. A second concurrent run
refuses with a REFUSED run-log line naming the holder; a crashed process's lock is
released by the kernel, so a stale lock file cannot brick the next scheduled run.
Both tested. `SourceRouter` wires class→fetcher in one place: EDGAR + Quiver routed,
the two Class 1 accounts declared unbuilt (poll nothing, warn once), anything
undeclared raises before it can fail silently at 9:30.

Operating it:

- `python -m orchestrator run` — one trading session: waits for the 9:30 ET open
  (bounds computed in America/New_York at runtime), ticks until 16:00 ET, shuts down
  cleanly. This is what the scheduled task runs.
- `python -m orchestrator health` — the daily ten-second check: positions with armed
  stops, cash/NAV/drawdown, kill switch, budget, last EDGAR poll, last run events,
  last audit record. Strictly read-only (tested byte-for-byte).
- `python -m orchestrator` — the startup checks alone, unchanged.
- `ops/register_paper_task.ps1` — registers the weekday scheduled task (venv python,
  repo working directory, 9:15 ET-equivalent local trigger; the run gates itself so
  the trigger only has to be early). Deliberately not run by the agent — the human
  registers it.
- `data/run.log` — terse STARTED/STOPPED/ERROR/POLL lines, separate from the audit
  trail: "did the scheduled run actually fire" at a glance. `data/orchestrator.log`
  has the full logging.

Crash safety for unattended runs: everything replays (kill switch, budget, daily
deployment, open positions with stops — all tested), plus two additions for the
mid-tick death specifically: startup **orphan-sweeps** any order left working at the
broker by a dead process (its reservation died with the process, unforgeably — tested
in `test_ops.py::test_a_crash_between_submit_and_reconcile_is_swept_at_the_next_startup`),
and startup + health flag **UNMANAGED** positions — held at the broker with no audit
trail, hence no stops — loudly for a human.

---

## Build state

All seven packages in `CLAUDE.md`'s build order exist and are tested. **498 passing, 1
skipped** (the opt-in EDGAR live smoke; run it with `EDGAR_LIVE_TESTS=1`) (the skips are `tests/test_execution_integration.py`, which auto-skips
without Alpaca paper credentials in `.env` — see the queue below).

| Package | What it does |
|---|---|
| `src/risk_gate/` | Order schema + enforcing gate. Deterministic, no bypass path. |
| `src/execution/` | Broker adapter interface + Alpaca paper backend. |
| `src/signals/` | Three scanners, one per latency class; post classification. |
| `src/research/` | LLM scoring layer, structured output through a forced tool call. |
| `src/sizing/` | Confidence table → `SizedProposal`. |
| `src/audit/` | Append-only JSONL trail + weekly attribution. |
| `src/orchestrator/` | The loop that wires the six together, plus the exit engine. |

### The orchestrator is done

One loop: scanner queue → research → sizing → order construction → risk gate → broker →
audit, with a record written at every stop. `python -m orchestrator` runs the startup
checks and reports the reconstructed state without trading.

Startup order is fixed and asserted: the Constraint #4 mode check fires *before* a
config file is opened or the broker is touched, then configs, then broker connectivity,
then replay. Cash and positions come from the broker (it is the account); daily
deployment and the research budget replay from the audit log; the high-water mark and
kill switch come from `data/session_state.json`.

### Scope: long equity only

This is the deliberate current shape, not an oversight, and it is stated in
`src/orchestrator/pipeline.py`'s module docstring. The loop opens long equity positions
and nothing else:

- `short_via_puts` needs an options chain — expiry, strike, OCC symbol. No chain source
  exists, and picking a contract is a sizing-relevant decision, not a detail.
- Event contracts need Kalshi, which the build order puts *after* the equity leg has
  proved itself in paper.
- **Exits are built** (2026-08-18): two layers in `src/orchestrator/exits.py` +
  `src/research/exit_review.py`. Deterministic guardrails (max-loss stop, time stop,
  frozen per position at entry from `config/orchestrator.yaml`) checked every cycle;
  a budgeted LLM thesis review (hold/close via a closed schema) on a configured
  cadence. A failed review is a hold, never a close; the guardrails run regardless,
  so a position cannot become unexitable because the LLM layer is down. Every close
  routes through gate sell-to-close validation, works during a kill-switch halt, and
  finishes the trail: ExitRecord → sell-side FillRecord → OutcomeRecord →
  CredibilityTracker — hit rates are real now. Open positions and pending close
  verdicts replay from the audit log at startup. The paper run is unblocked.

Each unsupported path writes a named `order_construction` rejection rather than being
silently skipped, so the log can say how often it happened.

### Kill-switch persistence is proven

Worth knowing precisely, because the obvious implementation is wrong. The halt is
sticky by design: once tripped it stays tripped through a recovery, because the point is
to make a human look. A restart that recomputed drawdown from a recovered NAV would see
0% and resume opening positions on its own.

So the flag is persisted to `data/session_state.json` and applied to `AccountState`
before the gate is constructed. `test_a_tripped_kill_switch_survives_a_restart_that_recovered`
trips it, shuts down, restarts with NAV **fully recovered**, and asserts the gate is
still halted and refuses an opening order with `KILL_SWITCH_ACTIVE`. There is a control
case alongside it proving it is the persistence doing the work and not the arithmetic,
and another asserting a halted restart still accepts risk-reducing closes.

The orchestrator never calls `reset_kill_switch`. Resuming is a manual human decision;
the state file carries a `_note` field saying so to whoever finds it.

### Other things that landed this session

- `no_position` in `Direction`. Sizes to zero at every confidence including 100, ahead
  of the confidence table rather than through it.
- Manipulation findings truncated to 300 chars for prompt replay; verbatim in the audit
  record.
- `tests/test_topology.py` — one exhaustive allow-list replacing three per-package
  `FORBIDDEN_IMPORTS` tuples. Includes the walk `risk_gate` never had, so Constraint #3
  is now a test rather than a docstring.
- `StageRejectionRecord` — a signal that dies before the gate leaves a complete trail
  under the same `decision_id`.
- `RiskGate.record_fill(..., filled_units=)` — settles a terminal partially-filled
  order.

---

## The seams: two built (2026-08-18), two awaiting credentials

Both interfaces stay explicit arguments to `orchestrator.start()` — the operator wires
the production implementations at the call site.

### `PriceSource` — BUILT: `execution.market_data.AlpacaPriceSource`

Latest IEX quote via `data.alpaca.markets` (paper keys grant the free feed; same key
pair as the trading adapter). Settings in `config/orchestrator.yaml` under
`market_data:`. The safety property, tested from every failure angle: **an outage
never reads as a price** — HTTP errors, timeouts, malformed bodies, quotes with no
priced side, and quotes older than `max_quote_age_seconds` (strictly older; absent or
unparseable timestamps count as stale) all come back as `None`, never `Decimal("0")`,
because a zero would sit below every max-loss stop in the book. Ask preferred (bounds
a buy), bid as the one-sided fallback. Its two integration tests auto-skip without
Alpaca keys, like the broker ones.

### Class 3 `Fetcher` — BUILT: `signals.edgar.Form13FFetcher`

EDGAR full-text search → archives index → cover (`periodOfReport`) → information
table, per watchlist fund, free and keyless. SEC citizenship enforced in code: every
request carries the contact User-Agent from `config/signals.yaml` (refuses to run
without an email in it), requests are throttled to one per half-second (a fifth of the
SEC's 10/s ceiling), and a single 429/5xx gets one logged retry so a transient blip
does not cost a daily-cadence poll a full day. FTS matches filings that merely
*mention* a fund, so hits are kept only when the filer's display name contains the
fund name. Bought puts in a filing are rendered as `(Put)` — a 13F is longs-only in
the equity sense, not the instrument sense. Live smoke test is opt-in
(`EDGAR_LIVE_TESTS=1`, no key needed) to keep the default suite hermetic; it passed
against the real fund on 2026-08-18 (six real filings fetched and parsed).

Topology note: `signals` now has network permission in the map — ingestion is its
job — while its first-party isolation (no risk_gate, no execution, no sizing) is
unchanged and still tested.

### Class 2 `Fetcher` — BUILT 2026-08-18: `signals.quiver.QuiverCongressFetcher`

See the paper-period section above. The router it forced into existence is
`signals.routing.SourceRouter` — the one place to wire a future fetcher.

### Class 1 X fetcher — BUILT 2026-08-18: `signals.x.XRecentSearchFetcher`

One recent-search query per source (`from:<handle> -is:retweet`), since_id-disciplined
because pay-per-use bills per POST RETURNED, not per request: a quiet minute costs
zero, and the first poll of a session uses a 15-minute lookback instead of seven days
of history. `note_tweet` requested explicitly — plain `text` truncates past 280 chars
and a clipped trade call is a corrupted signal; the full-pipeline test walks a
300+-char post through classification, research (full text inside the fence), the
gate, and the audit record. Classification rules apply unchanged (forward_call /
retrospective / other). The billing tripwire: a daily read counter logs cumulative
posts read per UTC day and warns once past `daily_read_warning` (200, in
signals.yaml) into run.log via the warn_sink — a since_id regression must show in the
logs before it shows on the bill. `monthly_cost: 10` charged to Class 1 in
attribution.

### Old Class 1 note, superseded

Only trump_posts remains unbuilt, by decision rather than by gap — see the Class 1
blocker note above and the Truth API question. A failing fetcher is already handled:
the loop logs it, skips that cycle, and carries on.

---

## Next session's queue

### (a) `@jimcramer` fade source — human-authorized

**Authorization:** granted by the account owner this session. `CLAUDE.md` § Requires
Explicit Human Approval covers "adding a new signal source or watchlist account"; this
records that the approval was given, and it is scoped to this one source. It is not a
standing grant for further sources.

A **fade** source: the thesis is that the call is wrong, so the research layer's job is
inverted relative to `@nolimitgains`. Design questions to settle before writing code:

- The inversion belongs in the **research layer**, not in sizing and not in the gate.
  Everything downstream of research reads an integer and a closed enum, and that is what
  makes the caps hold — a fade implemented by negating a size would put a sign flip
  somewhere it must never be.
- The likely shape is a source-level `treatment` in `config/signals.yaml` that reaches
  the prompt as framing ("this source's calls are being evaluated as contrarian
  indicators; form your own view on whether the *opposite* position is warranted"), with
  the model still returning an ordinary `direction` and `confidence`. A fade of a bullish
  call is a `short_via_puts` verdict, which the loop currently cannot execute — see the
  scope note above. Worth deciding whether that makes this item wait on an options chain.
- Post classification: does a fade source need the `forward_call` / `retrospective`
  split? Probably yes and for the same reason — fading a trade that already happened at
  a price that is gone is the same error in the opposite direction.
- Do **not** let "fade" become a second code path through sizing or the gate. If the
  research layer cannot express it, that is a research-layer problem to solve.

### (b) ~~Alpaca paper keys~~ — **DONE 2026-08-18**

Keys landed in `.env`; all 6 keyed integration tests pass. The first live re-run also
surfaced and fixed a real bug: client_order_id must be unique per account across
time, and the gate sequence restarts every process — ids now carry a per-adapter
launch token (`agentic-{token}-{seq}`).

Original queue entry:

`tests/test_execution_integration.py` has four tests that auto-skip when `.env` has no
`ALPACA_API_KEY` / `ALPACA_API_SECRET`. Filling those in turns them on and makes
`python -m orchestrator` complete its preflight — it currently gets through the mode
check and configs and fails at step 3 with `ALPACA_API_KEY is not set`, which is the
correct behaviour and also as far as it can go.

`PAPER_MODE=true` stays as it is. `.env` is gitignored; the keys go there and nowhere
else.

### (c) ~~Exit logic via `invalidation_condition`~~ — **DONE 2026-08-18**

Built as specified below, plus deterministic guardrails the spec discussion settled
on. `AuditLog.record_outcome` is now called by the exit engine on every full close.
CLAUDE.md build order step 7 — the 2–4 week paper run — now measures something real.
Remaining detail from the notes below that is still true: the loop cannot yet
express a puts-based exit hedge, only sell-to-close of long equity.

Original queue entry, kept for the reasoning:

The highest-value item, and the reason to be careful about reading anything into a paper
run started before it exists. **The loop opens positions and never closes them.** A P&L
figure from a run that only ever accumulates exposure is not a measurement of the
strategy; it is a measurement of the market's drift over the window.

`CLAUDE.md` § Research: `invalidation_condition` is "what kills the thesis — feeds
automated exit logic". Every report already carries one and every one is in the audit
trail. What is missing is the thing that evaluates it against a live position, which is
a research-layer job (it is a natural-language condition) on a cadence, feeding
`EquitySellToCloseOrder` — a type the schema and the gate already support and the
orchestrator already has the settlement path for.

Notes for whoever builds it:

- The gate's close-validation path is already correct and tested: never beyond held
  quantity, and permitted while the kill switch is halted precisely so a halt cannot
  trap the account in its positions.
- An exit decision is still a decision and should write an audit record. Consider
  whether it reuses the opening `decision_id` (linking exit to entry, which is what
  `OutcomeRecord` wants) or takes its own.
- `AuditLog.record_outcome` exists and is what turns a source's hit rate from "not yet
  available" into a number. Nothing calls it yet. Closing a position is what should.
- Only once this exists does `CLAUDE.md` build order step 7 — "paper trade the full
  pipeline 2-4 weeks minimum" — measure anything real.

---

## Live-phase broker: Robinhood Agentic Trading (assessed 2026-08-18)

Robinhood launched official **Agentic Trading** (2026-05-27, beta): a first-party
MCP server (`https://agent.robinhood.com/mcp/trading`) trading a dedicated,
separately funded **Agentic Account**. This retires the ToS objection that routed
execution to Alpaca — the CLAUDE.md Robinhood note is now outdated on that point.
Findings (full report in the 2026-08-18 session):

- **Tools:** comprehensive — portfolio/balances, positions, order status, and
  review→place→cancel order flows for **equities, options, and crypto**, plus
  quotes, historicals, and **option chains** (`get_option_chains` /
  `get_option_instruments` — would fill our missing options-chain seam). Order-type
  specifics (TIF, limit semantics) and client-order-id idempotency are not publicly
  documented; need empirical confirmation.
- **Auth:** OAuth with interactive desktop consent at setup; autonomous operation is
  explicitly permitted after that. Token lifetime/refresh for a headless scheduled
  process is undocumented — the single biggest open question; needs a spike.
- **No sandbox/paper mode.** Mitigation: minimal funding — the dedicated-account
  model is itself a structural blast-radius cap that fits Constraint #1 (margin is
  not enabled on Agentic accounts).
- **Rate limits:** undocumented.
- **Event contracts:** on the roadmap ("event contracts, futures, and more"), not
  reachable today — the prediction sleeve stays Kalshi-bound regardless.
- **Adapter cost:** a `RobinhoodAgenticAdapter` implementing `BrokerAdapter` plus a
  minimal MCP-over-HTTP (JSON-RPC) client in `execution/` (topology already permits
  network there); reads must be scoped to the Agentic account (the MCP can read ALL
  the user's accounts); `permissions()` synthesized from account metadata.

**Verdict: viable live-phase candidate; decision stays open until the paper period
ends.** Paper stays on Alpaca (Robinhood has no paper mode to run it on). Before any
live commitment: a small spike — open an Agentic account, minimal funding, prove
headless token refresh across a full scheduled session, confirm limit-order TIF and
idempotency semantics.

### Spike part 1 — read-only (2026-08-18): HALTED on the scoping check

Setup that worked: `claude mcp add robinhood-trading --transport http
https://agent.robinhood.com/mcp/trading` (human-run), interactive OAuth completed by
the human, Agentic account funded $100 (test harness only). The running Claude Code
session could not hot-load the new server, so the spike spoke MCP streamable-HTTP
directly (scratchpad `rh_mcp.py`, read-only guard baked in, token from Claude Code's
credential store, never printed). Server: `robinhood-trading` v1.1.5, protocol
2025-06-18, session id via `Mcp-Session-Id` header, SSE responses.

**CRITICAL FINDING (spike halted here per the human's standing instruction):
`get_accounts` returns ALL of the user's Robinhood accounts, not just the Agentic
one** — the default individual margin account (option level 2), a traditional IRA,
and the Agentic account. Each row carries `agentic_allowed`; only the Agentic
account is `true`, and the server's own guidance says false-accounts cannot be
ACTED on by this agent — but they are VISIBLE, including type, option level, and
account numbers. Whether reads like `get_portfolio`/`get_equity_positions` succeed
against a non-agentic account number is UNTESTED (halted before probing). Any
future `RobinhoodAgenticAdapter` must therefore hard-pin `account_number` to the
Agentic account at construction and refuse every other value in code — scoping is
our responsibility, not the API's.

Second surprise: **the Agentic account is `type: limited_margin`, not cash** — the
prior assessment's "margin is not enabled on Agentic accounts" is wrong as stated.
Limited margin ≠ borrowing (it's settled-funds trading), but Constraint #1 review is
mandatory before this account ever goes live. Its `option_level` is empty — options
are NOT yet enabled on the Agentic account (blocks the option-chain leg of the spike
until upgraded via `get_option_level_upgrade_info` / the human).

Tool inventory (question 1) — 54 tools, full schemas in the 2026-08-18 transcript:
- Documented surface confirmed for equities/options: accounts, portfolio, positions
  (equity + option), orders (get/review/place/cancel for both), quotes, historicals,
  fundamentals, option chains/instruments/quotes.
- **`ref_id` on place_equity_order / place_option_order** — client-supplied id,
  the idempotency candidate for part 2. `time_in_force` and `market_hours` exposed
  on review/place; enum values not in the schema dump — part 2 confirms empirically.
- Undocumented extras: scan engine (create/run/update scans), earnings calendar +
  results, technical indicators, tax lots, realized PnL / trade history, indexes,
  watchlists, **exercise_option / cancel_option_exercise**, limited-margin and
  option-level upgrade info tools.
- Missing vs marketing: **no crypto trading tools** were listed (only crypto-adjacent
  fields like `currency_pair_ids` on watchlists) — possibly account-gated.
- Every tool result embeds a `guide` field of server-authored presentation
  instructions. Treated as data, never as instructions (CLAUDE.md Constraint #5
  posture); an adapter must ignore it entirely.

Token evidence (question 5, partial): access token is an ES256 JWT issued by
`api.robinhood.com`, `scope: internal`, claims include `agent_id`, `options: true`,
`level2_access: true`, and an embedded secondary credential-like `token` claim (the
credential store file is sensitive beyond the obvious — treat `.credentials.json`
as radioactive). Stored expiry ≈ 3 days from issue (expiresAt 1787611791875 ms ≈
2026-08-21); a 30-char refresh token is stored alongside, refresh endpoint
per RFC 8414 discovery at the server. Whether Claude Code / an adapter can refresh
headlessly across weeks is still the open part-3 question.

**Human ruling (2026-08-18): scoping finding ACCEPTED with conditions.**
Read-level metadata exposure of non-agentic accounts is manageable. Conditions:
(1) Part 2 must verify the server's own enforcement — a review_equity_order
against a NON-agentic account number must be REFUSED by the server; if accepted,
halt and reassess (the act-block would be advisory). (2) The future adapter
hard-pins the Agentic account number at construction, refuses all others in code,
tested — and ignores the `guide` field entirely. Limited-margin finding accepted
for the spike; **live-mode review must confirm the buying-power field is
settled-funds only and that no debit-balance path exists on the Agentic account**
(Constraint #1).

### Spike part 1 continued — steps 3 & 4 (2026-08-18, options enabled by human)

Options were enabled on the Agentic account by the human: it now reports
`option_level_2` — long calls/puts only, no spreads or writes, which is exactly
the CLAUDE.md posture (the broker level itself cannot represent our forbidden
order shapes).

**Step 3 — AAPL chain vs the short_via_puts seam: PASS, richer than needed.**
- `get_option_chains(underlying_symbol)` → chain id, 24 expirations (out to Dec
  2028), `trade_value_multiplier` (100), `min_ticks` (0.05 above $3.00 cutoff /
  0.01 below), `can_open_position`.
- `get_option_instruments(chain_symbol, expiration_dates, type, state)` → 93 put
  strikes for 2026-09-18 in ONE unpaginated page (50–600), each with instrument
  UUID, strike, expiration, type, tradability. No OCC symbol field — RH uses
  instrument UUIDs; OCC symbols are derivable from (symbol, expiration, type,
  strike) if ever needed.
- `get_option_quotes(instrument_ids)` → bid/ask WITH sizes, mark, break-even,
  full greeks (delta/gamma/theta/vega/rho), IV, open interest, volume,
  chance_of_profit_long/short, updated_at. Everything the sizing engine and
  invalidation logic could want from a chain, in one call.
- Schema wart for the adapter: `expiration_dates` is a comma-separated STRING
  while `instrument_ids` is an ARRAY — per-tool conventions are inconsistent;
  validate against each tool's schema, don't generalize.

**Step 4 — review_equity_order semantics: preview commits NOTHING.**
Ran on the AGENTIC account only: AAPL buy 1 @ $1.00 limit gtc (extremely
far-from-market on purpose). Result:
- Returns the echoed order params + `order_checks` (typed alert:
  `EQUITY_EXTREMELY_UNMARKETABLE_LIMIT_PRICE` with entered vs last-trade price) +
  a full quote + a compliance `market_data_disclosure` string. No order was
  created (verified intent: review has NO ref_id and returns NO order id or
  placement token — place_equity_order is a fully independent call that
  re-supplies all parameters; nothing binds a review to a placement).
- Order types: market / limit / stop_market / stop_limit. TIF: **gfd | gtc only**
  — no IOC/FOK. Sessions: regular_hours | extended_hours | all_day_hours (24h);
  non-regular sessions are LIMIT-ONLY (market/stop shapes rejected outside
  regular hours). Fractional shares: market + regular_hours only.
  `dollar_amount` notional only with market orders. Specified-lot selling via
  `tax_lots` (sell only, ≤30 lots).
- **Idempotency confirmed at the schema level:** `place_equity_order.ref_id` —
  "Idempotency key (UUID). Generate once per logical order and re-send on retry —
  the upstream deduplicates by ref_id." Client↔gateway idempotency exists; part 2
  proves it empirically (same ref_id re-sent must not double-place).

### Spike part 2 — order round-trip (2026-08-18, human GO): findings

**Condition 1 PASSED — the act-block is real server enforcement.**
`review_equity_order` against the non-agentic default account returned
`isError: true`, `rh_error_category: unauthorized`, "FORBIDDEN: agent not
authorized to access this account". Non-agentic accounts are readable in
`get_accounts` metadata but rejected at the order seam by the server itself.
The adapter hard-pin remains a required second layer, not the only layer.

**Place semantics:** `place_equity_order` (AAPL buy 1 @ $1.00 limit gtc,
client UUID ref_id) was ACCEPTED at the gateway (state `unconfirmed`,
`placed_agent: "agentic"` — RH stamps agent-placed orders, good for audit) and
then **rejected by the back office ~160ms later** (state `rejected`): the review
alert `EQUITY_EXTREMELY_UNMARKETABLE_LIMIT_PRICE` is backed by a hard
post-placement collar for limits far from market. Consequences for the adapter:
(a) an accepted place response is NOT a resting order — poll
`get_equity_orders(order_id=...)` until a stable state; (b) the rejected order
record carries **no rejection-reason field** — the review alert beforehand is
the only readable why, so an adapter should always review-then-place and store
the alerts in the audit record.

**Idempotency: at-most-once via hard 409, NOT idempotent-return.** Re-sending
the byte-identical place with the SAME ref_id returned
`API error 409: "Reference ID must be unique"` — the server refuses duplicates
rather than returning the original order (unlike Alpaca's client_order_id
convention). Adapter retry recipe after ambiguous transport failure: re-send
same ref_id; on 409, the first attempt registered — reconcile via
get_equity_orders and DO NOT mint a new ref_id.

**Cancel on a terminal order:** `API error 403: "Order cannot be cancelled at
this time"` (`rh_error_category: invalid_request`). The resting-order cancel
leg DID NOT RUN — with a $100 account, no 1-share AAPL limit can both rest
(collar rejects far-from-market) and be affordable (buying power caps at $100
vs $310 stock). Re-run needs re-authorized parameters: a low-priced liquid
symbol with a limit a few % below market (exposure = that price), cancel
immediately.

**Sweep clean:** 1 order total on the account (the rejected one), 0 open,
cash $100.0000 intact. Portfolio shape is a gift for Constraint #1 review:
`buying_power == unleveraged_buying_power == 100.0000` — no leverage on the
limited-margin Agentic account as configured today; live-mode review still must
confirm no debit path exists.

**Rate limits (question 6):** across ~15 calls including writes — zero
rate-limit/retry/throttle headers, no 429s, sub-second responses throughout.
Limits exist but are not advertised; the adapter should keep our
one-logged-retry citizenship pattern and treat 429 handling as untestable
until observed.

### Spike part 2b — resting-cancel leg (2026-08-18, human GO): PASS

F (Ford) at $13.95: buy 1 @ $13.25 limit gtc (~5% below market), fresh ref_id.
State sequence: place returned `queued` immediately (market closed — queued for
next session IS the resting state outside RTH; ~5% survives the collar that
killed the $1.00 order), stable across ~12s of polling. Cancel returned
`{"accepted": true}` with explicitly ASYNC semantics (possible
`pending_cancelled`; a fill can race a cancel → `partially_filled_rest_cancelled`
— the adapter must treat cancel-accepted as "requested", not "done", and poll to
terminal). First post-cancel poll: `cancelled`. Sweep: 2 orders on the account
(both terminal: 1 rejected, 1 cancelled), 0 open, cash $100.0000 intact, no fill.

### Spike part 3 — headless OAuth refresh (2026-08-18): PASS, with rotation

1. **Credential store:** `~/.claude/.credentials.json` → `mcpOAuth["robinhood-
   trading|<hash>"]` holding accessToken (ES256 JWT), refreshToken, clientId
   (public client), expiresAt (ms), and the RFC 8414 discovery URLs. ELEVATED
   SENSITIVITY: the JWT's claims embed a secondary credential-like `token` field
   — treat the file as holding two secrets per server, never print/commit.
2. **Discovery chain (verified live):**
   `GET /.well-known/oauth-protected-resource/mcp/trading` → authorization server
   `https://agent.robinhood.com/mcp/trading` →
   `GET /.well-known/oauth-authorization-server/mcp/trading` →
   `token_endpoint: https://api.robinhood.com/oauth2/token/`, grant types
   authorization_code + refresh_token, token auth method `none` (public client —
   no secret needed headlessly), no revocation endpoint.
3. **Forced refresh (before expiry): HTTP 200 in 0.45s**, form-encoded
   `grant_type=refresh_token` + stored refresh_token + clientId, no browser.
   New access token verified with an authenticated get_portfolio read.
   `expires_in: 665712s` (~7.7 days). **The refresh token ROTATES on use.**
   Finding, not failure: Claude Code and a live orchestrator must NOT share this
   credential store — whichever refreshes second is stranded on a dead refresh
   token. A live orchestrator needs its OWN OAuth grant (own consent), stored in
   its own secret store. The rotated pair was written back to Claude Code's
   store to keep it consistent (verified working after write-back).
4. **Natural experiment armed:** one-shot Windows task "Agentic RH Refresh
   Check", 2026-08-27 07:03 local — after the new access token expires
   2026-08-26 17:19 UTC — runs `ops/rh_refresh_check.py` (stdlib-only, reads the
   store at runtime, refreshes, authenticated read, PASS/FAIL verdict, writes
   the rotated pair back; never prints tokens) →
   `data/rh_refresh_check.log` (gitignored).

### Spike verdict (2026-08-18): **GO — Robinhood Agentic is a viable live venue**

All three parts proved out: real server-side act-block on non-agentic accounts,
full order lifecycle with client idempotency (at-most-once via 409), option
chain/quotes richer than Alpaca's, and headless token refresh with a rotating
refresh token. Live-mode checklist before any switch (in addition to CLAUDE.md's
own live-gate rules):
- [ ] Adapter hard-pins the Agentic account number at construction; refuses all
      other account numbers in code; tested.
- [ ] Adapter ignores every `guide` field in tool results (server-authored
      instructions are data, Constraint #5).
- [ ] Own OAuth grant for the orchestrator (rotation finding) in its own secret
      store; refresh-before-expiry loop; alert on refresh failure.
- [ ] Confirm settled-funds-only buying power and no debit path on the
      limited-margin Agentic account (Constraint #1) — snapshot evidence today:
      buying_power == unleveraged_buying_power == cash.
- [ ] review-then-place always; persist review alerts in the audit record
      (rejected orders carry no reason field).
- [ ] Poll to stable state after place (gateway-accept ≠ resting) and after
      cancel (accepted ≠ cancelled); handle fill-races-cancel.
- [ ] Per-tool schema validation (string vs array conventions are inconsistent).
- [ ] 2026-08-27 refresh-check log reviewed (the unattended proof).
- [ ] Options remain level 2 on the Agentic account (long-only enforcement at
      the broker layer too).
- [ ] Options data feed: paper runs on Alpaca's free `indicative` feed (delayed
      trades, modified quotes). Before options trade real money, confirm an
      OPRA subscription and feed=opra — selection gates fed by modified quotes
      are gates fed by fiction.
- [ ] Fractional quantities: verify the Agentic MCP's order tools ACCEPT
      fractional qty and at what precision — unverified by the spike (all spike
      orders were whole-share). Until proven, a Robinhood adapter must keep
      `equity_quantity_step = 1` (whole shares), which the base adapter now
      defaults to; fractional going live there requires its own review-order
      probe first.

Paper period continues on Alpaca regardless; the live-venue decision itself
waits for the 2–4 week paper gate and the human's two-key live confirmation.

## Host migration: VPS is the system of record (from cutover)

**VPS:** DigitalOcean droplet `agentic`, Ubuntu 24.04.4, 137.184.59.200. Service
user `agentic` (no sudo, key-only; same ed25519 key as root). Hardened 2026-08-19:
password auth off, ufw SSH-only inbound, unattended security upgrades on.

**Why:** the laptop missed the first scheduled session outright (asleep at 6:15,
WakeToRun off, Task Scheduler did not catch up after wake). A trading runtime
belongs on a host that is always awake.

**Deploy path (no GitHub credentials on the box):** laptop pushes to a bare repo
(`git push vps main`, remote = `agentic@137.184.59.200:agentic.git`), working
clone at `/home/agentic/Agentic`, venv at `.venv`, `pip install -e .[dev]`.
Full suite on the VPS 2026-08-19: **585 passed, 11 skipped** (= the laptop's
593/3 with the 8 keyed Alpaca integration tests auto-skipping until `.env`
exists on the box). Same commit as the laptop.

**Scheduling (systemd, units in `ops/vps/`):**
- `agentic-paper.timer`: `OnCalendar=Mon..Fri 09:15 America/New_York`,
  `Persistent=true` (missed trigger replays at boot; the runtime market-hours
  gate stays the real guard). Verified: next elapse resolves to 9:15 **EDT**.
  Installed but **deliberately not enabled** — enabling a schedule that trades
  is the human's trigger: `systemctl enable --now agentic-paper.timer`.
- `agentic-backup.timer`: nightly 21:07 ET tar of `data/` to
  `/var/backups/agentic/`, 14-day rotation (enabled). Off-box layer: enable
  DigitalOcean droplet backups in the control panel (human, checkbox).
- `agentic-rh-refresh.timer`: one-shot 2026-08-27 10:03 ET (enabled) → runs the
  refresh check with `AGENTIC_RH_CRED=~/.config/agentic/rh_oauth.json`. The
  token file is transferred BY THE HUMAN; if absent the check FAILs loudly in
  `data/rh_refresh_check.log`, which is correct. **Exactly one host may hold a
  live copy of the rotating refresh token** — after transfer, delete the
  laptop's "Agentic RH Refresh Check" task, and using the robinhood MCP from
  laptop Claude Code may rotate the grant out from under the VPS copy (finding
  from part 3). Longer term the VPS orchestrator needs its OWN OAuth grant
  (own consent, own secret store) — noted, deliberately not acted on yet.

**Secrets:** `.env` (same five keys) created directly on the box by the human,
`chmod 600`, never through chat/repo/agent tool calls.

**Ops parity (from the laptop):**
- health:      `ssh agentic@137.184.59.200 'cd ~/Agentic && .venv/bin/python -m orchestrator health'`
- attribution: `ssh agentic@137.184.59.200 'cd ~/Agentic && .venv/bin/python -m orchestrator attribution'`
- run log:     `ssh agentic@137.184.59.200 'tail -20 ~/Agentic/data/run.log'`
- monthly:     re-run the Robinhood MCP tool inventory (spike client,
  `rh_mcp.py tools`, read-only) and diff against the known 54 tools — the
  appearance of event-contract tools triggers the prediction-sleeve Plan A
  design (see the venue plan section below).

**Cutover protocol (no gap day, no double-host day — locks are per-machine, two
hosts would double-trade the paper account):** after the laptop's 2026-08-19
session STOPs at 16:00 ET, in one motion: (1) copy `data/` laptop→VPS (audit
log, session state, run.log — the system of record travels), (2) disable the
laptop task (`Disable-ScheduledTask "Agentic Paper Trading"`), (3) enable the
VPS timer. 2026-08-20 is the VPS verification session (STARTED → polls →
STOPPED); rollback = disable the timer and re-enable the laptop task.

## Cost-efficiency pass (2026-08-19): free filters before paid judgment

The trump_posts principle extended system-wide. All skips write `pre_filter`
stage rejections — visible, revisitable, never silently dropped; all rules fail
OPEN (an unreadable field sends the signal to research, bounded by the budget).

- **Class 2 pre-filter** (`signals.yaml` prefilter block on
  congressional_disclosures): skip when the amount range tops out strictly below
  $15,000, when observed lag exceeds 75 days, or when it is a sale in a name the
  system does not hold (held set comes from the exit engine, deterministic).
- **Class 3 pre-filter** (form_13f): skip filings whose period-of-report is
  older than 120 days.
- **Model tiering** (`research.yaml` tiers block): Class 1 stays on the
  flagship (claude-opus-5, high). Class 2, Class 3, and exit thesis reviews run
  claude-sonnet-4-6 at medium effort. Same schema, same validation gates —
  only model/effort differ. Unknown tier names raise, never fall back silently.
- **Cost instrumentation:** every research pass and exit review stamps estimated
  input/output tokens and estimated dollars onto its audit record (accepted OR
  rejected — a malformed pass was still paid for). Estimates come from the
  pricing table in research.yaml. **BASELINE NUMBERS — replace with real
  console figures after week one of the paper period.** Entry passes are billed
  once per decision_id (a decision record and a later execution rejection share
  one call); each thesis review bills separately.
- **Attribution now nets ALL costs:** gross − feed − research is what the
  keep/cut flag fires on. A class whose every pass died pre-gate still shows
  its research bill in the report.

## Bolt-ons from the open-source landscape (2026-08-19) — no architecture changes

- **Benchmark-relative attribution:** the weekly report now carries SPY's total
  return over the same window (one Alpaca daily-bars fetch, close-to-close) and
  states excess return per class and overall — a bull market must not flatter a
  signal class. Return denominators are resolved buy-fill cost basis; anything
  missing (no benchmark, no resolved capital) renders as unavailable, never 0%.
  The keep/cut flag still fires on net P&L — alpha is context, not the trigger.
- **Deterministic market context in research prompts:** `MarketContextBuilder`
  (execution layer, injected into ResearchPass as a callable — topology intact)
  computes 5d/20d change, distance from 52-week high, latest-vs-20d-average
  volume, and days-to-earnings when a provider is configured (none is today —
  the block says "unavailable", it never invents). Injected INSIDE a data fence;
  guidance outside the fence requires any options thesis to weigh IV crush when
  earnings land inside the assigned time_horizon. A builder crash degrades to a
  sentence in the prompt; a research pass is never blocked by missing context.
- **Sector concentration guard in the risk gate:** `equity_sleeve.
  max_sector_exposure: 0.15` in risk_limits.yaml; membership is the static
  human-editable table `config/sectors.yaml`; an unmapped ticker is its own
  singleton sector (unknown names never share a bucket — the cap degrades to
  per-name, tighter, never looser). Typed rejection `sector_concentration`.
  Equity positions only: options keep their aggregate-premium cap, and mapping
  option symbols to underlyings would smuggle parsing into the gate. The
  property suite gained a per-sector invariant checked after every step.

**Deferred (trigger noted, not built):** if attribution ever shows the 86+
confidence band underperforming the 55–85 bands on hit rate or net P&L over a
60-day window, that is the trigger to revisit an adversarial red-team pass on
top-band trades before they size at the 5% cap.

## Prediction sleeve (10%): venue plan (queued 2026-08-19)

Designed-but-unbuilt: the order schema, sleeve caps (0.5% arb / 2% directional),
and the fee-clearance rule exist; no adapter, no odds feed, no arb engine.

- **Plan A (default): Robinhood Agentic event contracts.** On their stated
  roadmap ("event contracts, futures, and more"), NOT in the current 54-tool MCP
  surface. **Monthly re-check:** re-run the read-only tool inventory via the
  spike client (`rh_mcp.py tools`) and diff against the known 54-tool list —
  event-contract tools appearing is the trigger to design the build.
- **Plan B (fallback): Kalshi direct API.** Only if Plan A has not shipped by
  the time the equity leg passes the paper gate AND attribution justifies
  funding the sleeve.
- **Build trigger regardless of venue:** paper gate passed + a human funding
  decision (deposits are human-only, CLAUDE.md). Directional strategy builds
  first — it reuses the research pipeline end to end; the arb engine builds
  last, because it needs empirical fee-schedule and order-book validation that
  only live venue access provides.

## Mirror integrity fix (2026-08-20): no marker, no principal signal

**The finding:** trump_mirror_tdp delivers its own commentary between genuine
relays, mislabeled as Trump content. Verified live 2026-08-20: 24/24 recent
@TrumpDailyPosts posts were its own replies/commentary/promos — including
market-shaped claims (Nike, Iran, "tariffs paused") — and 33/33 of the day's tdp
deliveries in the audit log were headerless junk. Two reached research
2026-08-19 (~$4.24 of Opus spend catching what ingest should have discarded
free); one mapped to a Ted Cruz post.

**The fix, at ingest (all verified against live posts before pinning):**
- `SourceConfig.required_marker` (regex, per mirror). tdp: the
  "Donald J. Trump Truth Social Post [time] [date]" header — zero of 24 recent
  posts carried it, so ALL current tdp output is rightly discarded; if the
  genuine-relay format has changed, the 2-trading-day mirror-silence warning is
  the watchdog that sends a human to re-verify. ttox: the "( TS: ... )" stamp —
  25/25 recent posts carried it.
- Markerless mirror content is classified "other": logged to the MIRROR's own
  credibility record (reason: required marker absent), never emitted as a
  principal signal. Free at ingest.
- **Bonus live bug found and fixed:** the dedup normaliser's TS-suffix regex
  required "(TS:" with no space; the real format is "( TS: Aug 19 2026, ...)"
  — cross-mirror dedup was silently broken on every real ttox post. Regex now
  space-tolerant; test pins real-format ttox and headered tdp of the same Truth
  deduping to one signal.
- **Flag separation:** `CredibilityTracker.record_report` takes
  `delivered_by`; a manipulation flag on a mirror-delivered signal lands on the
  CHANNEL's record, not the principal's (both keep the report in their
  denominators). The research prompt now shows a DELIVERY CHANNEL RECORD block
  when the deliverer has one — a mirror that previously delivered mislabeled
  commentary is a fact about the delivery, not about Trump.
- Themes: added `iran` to research_prefilter_themes. NOTE: `sanction` and
  `oil` were ALREADY present — the missed Iran post ("tremendous economic
  consequences") matched neither; also observed that the `economy` stem did
  NOT cover "economic" (stem-prefix matching) — ruled 2026-08-20: stem changed
  to `econom`, covering economy/economic/economics.

## Daily cost visibility (2026-08-20): spend is a number you read

- **Health** gains an `est. research cost` line: today / yesterday /
  month-to-date, summed from `est_cost_usd` across audit records (entry passes
  once per decision_id, exit reviews per record, rejected passes included —
  they were paid for; pre_filter records contribute zero by construction).
- **Tripwire:** `daily_cost_warning_usd: 10` in orchestrator.yaml. The CostMeter
  (seeded from the log at startup so a restart cannot reset it) writes ONE COST
  line to run.log the first time a day's cumulative estimate crosses the
  threshold — once per day, not per pass; a mid-day restart may re-warn once.
- **Attribution** report adds a month-to-date research cost total line above the
  per-class window costs.

**Real unit costs observed (2026-08-19, from manual console math — the audit
estimates only start 2026-08-20, so yesterday reads $0.00 in health):**
~$2.12/pass Opus Class 1 (two passes, $4.24 total). Sonnet-tier unit cost still
unmeasured — no Class 2/3 passes have run yet. Pending Friday's console
reconciliation, which is also when the research.yaml pricing table gets replaced
with real numbers.

## Cost reduction pass (2026-08-20): three efficiency changes, no strategy changes

1. **Search budget:** `web_search.max_uses: 2` (was 5). And an honest deviation
   from the requested per-result truncation: the docs (verified 2026-08-20) say
   search-result content is ENCRYPTED and must be replayed byte-identical or
   the request 400s — per-result truncation is impossible by API contract. The
   implementable form: `replay_results_in_report: false` ELIDES the opaque
   payloads from the report-phase replay entirely, keeps the model's own
   written analysis, and appends an explicit marker stating what was cut. One
   config switch restores full replay. Search payloads were 79K–119K input
   tokens/pass; they are now paid for once (search phase), not twice.
2. **Prompt caching:** `cache_control: {type: ephemeral}` on the system block
   of every research, report, and triage request (list-of-blocks form per
   docs; the tools→system hierarchy means the breakpoint covers tools too).
   **Verified live:** two-call probe showed `cache_creation_input_tokens: 1329`
   then `cache_read_input_tokens: 1329`. Cost estimates now price cache tiers
   properly (writes 1.25x, reads 0.1x input rate).
3. **Haiku triage gate:** one forced-tool claude-haiku-4-5 call before any full
   pass — "plausibly tradeable, verifiable, non-stale thesis?" No → stage
   `triage` rejection (~$0.02, reason preserved, own est_cost stamped), full
   pass never starts. Yes → proceeds EXACTLY as before, gate cost folded into
   the pass's record. Counts toward the COST meter, never the 40-pass budget
   (replay excludes triage rejections like pre_filter). Signal content is
   fenced as data; the gate's output has no authority beyond the yes/no —
   smuggled extra fields fail the closed schema, which FAILS OPEN to the full
   pass, as does every other gate failure (a broken gate must not stop the
   research layer).

**Levers held in reserve — revisit ONLY if Friday's console reconciliation is
still uncomfortable:**
- research budget cap 40 → 15 passes/day
- Sonnet-everywhere (move Class 1 off Opus)
- Batch API for Class 2/3 (they carry 45-day lags; batch latency is free money)
- exit-review cadence stretch (24h → 48h)

## Fractional shares (2026-08-20): the bottom confidence band survives a $10K account

Human-authorized design change. Rationale: intended initial live funding ~$10K
means a ~$9K equity sleeve; a 1% (confidence 55-70) position is $90, which
rounds to ZERO whole shares of most large caps — whole-share rounding was
silently deleting the bottom band.

What changed:
- **Schema:** equity `quantity` is now `ShareQuantity` — exact Decimal, >0, max
  9 decimal places (Alpaca's documented fractional maximum). Options and event
  `contracts` remain whole ints: fractional applies to equity shares only.
- **Money path is float-free:** gate arithmetic, position tracking (Position
  quantity/reserved_close/pending_open_units are Decimal), sell-to-close
  validation, partial-fill settlement, exit tracking, and broker replay
  (`position_from_broker` no longer truncates — that int() would have dropped
  fractional holdings on every restart).
- **Rounding is always DOWN, to the venue's precision:** `BrokerAdapter.
  equity_quantity_step` defaults to 1 (whole shares — safe for venues with
  unproven fractional support); `AlpacaAdapter` sets 1e-9 per docs. Order
  construction quantizes capital/price down to the step, so notional can never
  exceed sized capital.
- **Minimum notional floor:** `equity_sleeve.min_order_notional_usd: 5` in
  risk_limits.yaml. Below it: typed rejection `below_min_notional`, enforced in
  the gate AND at order construction. Scope: OPENING EQUITY orders only —
  closes are risk-reducing and never floor-blocked; the prediction sleeve's arb
  strategy is micro-unit by design ($10K account -> 0.5% of the $1K sleeve is
  $5 — a floor there would kill arb entirely). Exactly at the floor passes
  ("below" is explicit; Constraint #6 resolves ambiguity, not stated rules).
  The old `size_below_one_unit` construction rejection is subsumed by
  `below_min_notional`.
- **Broker reality check (docs verified 2026-08-20, not memory):** Alpaca
  fractional supports market, LIMIT, stop & stop-limit orders, time_in_force=
  day ONLY, qty/notional up to 9 decimal places, per-asset fractionable=true
  flag. Our posture already sends every order as a limit with TIF=day, so
  **no conflict with the marketable-limit posture — no ruling was needed**.
  The adapter still guards: a fractional qty with a non-day TIF raises locally
  before the wire. A non-fractionable asset order is rejected broker-side and
  logged like any broker rejection (no pre-check lookup built; revisit if it
  ever actually fires in paper).
- **Tests (+18, suite 693 passed 3 skipped):** hypothesis machine and the
  straight-line overdraw property now mix fractional and whole quantities
  (buying power never negative, no net short, reserved closes never exceed
  held); fractional oversell / double-close rejected; exact-Decimal
  reservation and partial fill; floor edges (below/at, close exemption,
  prediction-sleeve exemption); schema refuses 10dp and fractional contracts;
  wire format sends "0.5" (no trailing zeros, no E-notation); whole-Decimal
  qty doesn't trip the TIF guard. The $1 live-probe order in
  test_execution_integration became $6 (it was our own dust now).

## Allocation change (2026-08-21): 90/10 -> 100/0 until a prediction venue exists

Human-authorized. Rationale: the 10% prediction sleeve has NO execution path
(Robinhood event contracts are roadmap-only, Kalshi is Plan B behind the paper
gate) — reserving NAV for an unexecutable sleeve is dead capital at any
funding size.

- **Config only:** `portfolio.sleeves` in risk_limits.yaml is now 1.00 / 0.00.
  The 90/10 design target, drift/rebalance logic, prediction-sleeve caps, and
  the whole Kalshi-facing order schema are untouched and still tested —
  prediction-mechanism tests are pinned to the design weights via
  `design_limits()` in test_risk_gate (the live config would make them
  degenerate: every cap x $0 sleeve = 0).
- **Zero-sleeve behavior verified, no div-by-zero anywhere:** sleeve math only
  ever multiplies by the weight (sleeve_nav = NAV x weight) and divides by NAV.
  A prediction order under 100/0 dies at the position cap with a typed
  `max_single_position_exceeded` — rejection, never a crash. Sizing on a $0
  sleeve returns capital 0 / no-trade. Attribution with zero deployment renders
  "no resolved outcomes yet" (return_pct is None — never 0% or NaN).
- **Operator rendering:** health/startup `describe()` gained a sleeves line —
  `sleeves: equity 100%, prediction 0% (inactive)` — so the zero reads as a
  deliberate ruling, not dead capital.
- **Restore trigger:** 90/10 comes back when a prediction-market venue ships
  (Plan A: Robinhood event contracts via the monthly MCP tool-inventory
  re-check; Plan B: Kalshi). Flipping back is a human ruling on the
  stop-and-ask list, same as this change. CLAUDE.md § Portfolio Structure now
  states both allocations and the trigger.
- Suite: 699 passed, 3 skipped (+6: zero-sleeve gate rejection typed, equity
  sleeve spans full NAV, drift math never divides by weight, zero-sleeve
  sizing no-trade, zero-deployment attribution render, describe() inactive
  marker). Sleeve-dependent dollar expectations retargeted (2,500 capital /
  17 shares at the 2.5% band, 5,000 at the 5% cap).

## Incident (2026-08-24): elision 400 killed every research pass since 08-20

Surfaced by the operator's health reconciliation: budget showed 5 of 40 spent
but cost was $0.01. Neither counter was wrong — the 5 were RESEARCH-stage
`upstream_error` rejections: triage said yes (the $0.01 is five Haiku yeses),
then every full research call 400ed. One more on 08-20; Friday 08-22 attempted
none (all signals pre-filtered), so the first real exposure was Monday.

- **Root cause:** `_elide_search_results` stripped exactly `server_tool_use` +
  `web_search_tool_result`. But our tool version `web_search_20260209` runs
  search through DYNAMIC FILTERING (docs re-verified 2026-08-24): searches
  execute inside code execution, so transcripts also carry
  `code_execution_tool_result` blocks — whose paired `server_tool_use` we
  stripped, orphaning them -> 400 on the report-phase replay, every time.
- **Fix:** elision is now a keep-list — replayed assistant turns contain ONLY
  plain `{type, text}` blocks (citations dropped too: their encrypted_index
  points into elided results); every `*_tool_result` counts as an elided
  payload for the marker. 400-proof by construction against future block
  types. **Live-validated this time** (the omission that caused the incident):
  a real search+report pass with elision on returned a structured report,
  $0.034 on the Sonnet tier.
- **Visibility fix:** upstream_error rejections now fire an error_sink ->
  run.log ERROR line -> health "last error". Three sessions of 100% research
  failure had shown "last error: none on record".
- **Counters verdict:** budget counts ATTEMPTS (slot spent at try_spend,
  replay-consistent, the tighter reading); cost counts actual estimated spend.
  Both correct; unchanged. The five 08-24 signals are in the seen set and will
  not be retried (Class 1/2 signals were stale within the session anyway).
- **Future lever:** `web_search_20260318` adds `response_inclusion: "excluded"`
  — the API drops consumed search/code pairs from the response server-side.
  Cheaper than client elision (they never come back at all); needs its own
  live validation before adoption.

## Options execution build (2026-08-24): leverage earned by timing specificity

Human ruling: equity-only was build-order sequencing, not strategy. Shipped in
one pass, guardrails WITH it. Suite 732 passed 3 skipped (+29 tests).

**The path a levered trade takes:** research report gains
`catalyst_within_horizon` (nullable-but-required, present+description; null ==
false == no leverage) -> pipeline routes: catalyst + long/short_via_puts ->
chain fetch (AlpacaOptionsChain: /v2/options/contracts for OI + universe,
/v1beta1/options/snapshots for bid/ask/IV/greeks, joined on OCC symbol, never
raises) -> deterministic OptionSelector (sizing/selection.py, total ordering:
delta-gap to band midpoint, OI desc, spread, strike) -> gates in order: expiry
floor (days>=14/weeks>=60/months>=180), confidence->|delta| band (55-70:
0.70-0.85 deep ITM per ruling #3; 70-85: 0.60-0.75; 85+: 0.50-0.65; absolute
floor 0.45), OI>=500, spread<=10% of mid, chain-internal IV percentile<=90 ->
limit at mid (rounded up), contracts floored into the HALVED options table,
gate enforces the 20% aggregate premium cap as built.

- **Ruling #1:** options stops = equity stop fraction on premium (tighter).
  Revisit only with attribution data showing premium-stops eating recoverable
  winners.
- **Ruling #2:** long + catalyst + selector-fallback -> equity at the FULL
  equity table (re-sized; no phantom half-size penalty). Puts + fallback ->
  no trade, typed construction rejection with the reason.
- **Ruling #3:** 55-70 band deep ITM [0.70-0.85] confirmed — low confidence +
  leverage is the dangerous quadrant.
- **ExpressionSnapshot on every routed decision:** chosen contract (symbol,
  delta, IV percentile, OI, spread) or fallback reason + NEAR-MISS (occ, delta,
  OI, spread, killed_by) so "are the liquidity gates too tight?" is answerable
  from records (addition #5).
- **IV gate limitation (addition #4, documented in selection.py):**
  chain-internal percentile cannot detect a uniformly panic-priced chain —
  everything elevated together passes. Accepted as the only history-free
  method. FUTURE LEVER: IV-rank-vs-history if attribution shows systematic
  overpaying on entries.
- **Exits:** options ride the existing stop/leash/review machinery (premium
  marks via option_mid; multiplier-correct P&L end to end) plus EXPIRY_CLOSE
  at T-minus-5 (config close_before_expiry_days), quote-independent, permitted
  under a tripped kill switch. NOTE: with current config the leash (7/45/120d)
  is always shorter than the horizon's expiry floor (14/60/180d), so the time
  stop normally fires first — EXPIRY_CLOSE is the backstop for stalled exits
  and config drift, not the common path.
- **Live-validated (both halves):** real AAPL chain -> 2,374 contracts joined,
  greeks/IV on 1,855, selector picked AAPL260911C00305000 (delta 0.657
  in-band, OI 2,764, spread 4.9%, IV 7th pct) and the order constructed (not
  placed). LLM round trip per CLAUDE.md § LLM Request-Path Changes: real
  search->report with the new schema returned catalyst present=false with a
  dated reason (no NVDA earnings in horizon), no_position, confidence 8 —
  validated end to end ($0.11, Sonnet tier).
- **Topology:** OptionQuote is a Protocol in sizing.selection; the concrete
  dataclass lives in execution.options_data. No edge in either direction; the
  DAG test stays honest.

## Hardening + funnel efficiency (2026-08-25): three ingest rules

1. **Invisible-character sanitization, structural:** `Signal.__post_init__`
   strips Unicode Cf (zero-width space/joiner/non-joiner, word joiner, BOM,
   soft hyphen, directional marks) + variation selectors from `content` before
   it can enter ANY prompt (triage, research, review — exits now carry
   sanitized content too). `raw_content` keeps the verbatim bytes; `sanitized`
   flag + `invisible_stripped` count ride the Signal and the audit
   SignalSnapshot. Rationale: ttox payloads carry structured zero-width runs
   (4/4 scored reports flagged them; one pass wasted effort decoding one) — a
   covert channel into LLM context by construction. In-constructor means no
   scanner can forget.
2. **no_instrument (nolimitgains only):** `require_instrument: true` in
   signals.yaml; a forward_call with no extracted ticker is recorded as a
   PRE_FILTER stage rejection with code `no_instrument` and never spends
   triage or a pass — his genuine calls always name instruments. Scoped per
   source: trump_posts legitimately trades ticker-less via sector effects.
3. **bare_link (trump_posts):** `bare_link_min_chars: 120`; a THEME-MATCHED,
   ticker-less post whose content minus URLs is under the threshold is code
   `bare_link` — a headline with a link is not a thesis. INTERPRETATION
   surfaced for ruling: the condition as specified doesn't require a URL to be
   present, so a one-line themed brag with NO link also filters (Constraint #6
   tighter reading). If the intent was link-posts-only, say so and the rule
   gains a has-URL condition. Unthemed short posts stay with the theme rule's
   own rejection (codes stay precise for later analytics).

All three are deterministic, run before triage/budget, cost nothing, and write
readable rejections. Suite 749 passed 3 skipped (+17).

## Cost architecture (2026-08-25): two-stage research, per-source tiers, search budgets

Precedes the breadth expansion by design: widen the funnel only after making
each pass cheaper. Suite 755 passed 3 skipped.

1. **Per-source verification tiers:** SourceConfig.research_tier names a
   research.yaml tier; unset falls back to the signal class. trump_posts and
   nolimitgains stay on the Opus flagship (adversarial prose); structured-
   callout sources declare the Sonnet tier. Typos fail at STARTUP (bootstrap
   validates every declared tier via tier_for), not at 09:31.
2. **Two-stage research:** every full pass runs the Sonnet screen first
   (research.yaml `screen`: sonnet/medium, 1 search, graduation_confidence 55).
   no_position or confidence <55 ends there — that report IS the record and
   rejections get cheap (~$0.08 live vs ~$2.12 single-pass Opus). Actionable
   reports graduate: verification on the source tier with the screen draft
   fenced AS DATA in the prompt; THE VERIFICATION REPORT is what sizes, both
   reports + both costs persist (DecisionRecord/StageRejection
   screen_research + screen_est_cost_usd; est_* totals bill both stages).
   Stage-two failure = rejection, never a fallback to the unverified draft.
   Credibility sees only the final report, never a superseded draft.
3. **Search budgets by class:** per-tier max_searches — class_1 verification
   inherits the global 2 (verification burden); class_2/class_3/exit_review
   and the screen cap at 1. NOTE: screen=1 was my choice (unspecified in the
   ruling) — flag if the screen should search more.

**Live validation (CLAUDE.md § LLM Request-Path Changes):** the screen shape
ran live three times — every scripted probe thesis was HONESTLY refused
(no_position at conf 62/92/55, ~$0.08 each; the model cannot be scripted into
graduating, which is itself the mechanism working). The verification shape ran
live in isolation with a long-61 draft: Opus searched, then OVERRODE to
no_position at 73 ($1.00) — the exact override path the design exists for.
The graduation control flow between the two shapes is deterministic Python
under test (13 new tests incl. override-wins and no-fallback-to-screen).

**Expected economics:** Class 1 rejection ~$2.12 -> ~$0.08; Class 1 trade
~$2.12 -> ~$1.10-1.40 (screen + Opus verify, 1+2 searches); Class 2/3
unactionable ~halved by the 1-search cap.

## Breadth expansion round 1 (2026-08-25): full roster, unusual_whales, source caps

Human-authorized per the stop-and-ask list. Suite 762 passed 3 skipped.

1. **Class 2 full roster:** congressional watchlist is now EMPTY = every filer
   (a non-empty watchlist still narrows; mechanism kept). Per-member
   credibility from zero via `credibility_key` metadata
   (congressional_disclosures/<member>) — research priors, report
   denominators, and OUTCOMES all key per member, so attribution ranks filers
   empirically. Probe of the live full feed (1000 rows, 171 days, 57 members):
   ~41 raw/week -> ~12.4 survivors/week at current filters ($15K floor, 75-day
   lag, unheld-sale rule). Spend at the new two-stage economics: most
   congressional signals screen out on Sonnet (~$0.08-0.25 each) -> ~$1-3/wk.
   NOT noisy — the $50K floor alternative (would cut to ~2/wk) was NOT needed
   and NOT applied.
2. **unusual_whales (Class 1):** free public X account; require_instrument
   true, research_tier class_2 (Sonnet verification — structured callouts),
   daily_research_cap 3, thesis-input-only, credibility from zero. Config
   notes it as the FREE TASTE of the options-flow class; the UW API ($150/mo)
   stays queued behind attribution proving flow-derived signals convert.
   monthly_cost 25 (X read costs at UW volume; estimate, reconcile against
   the console).
3. **Per-source daily caps (cost governance):** SourceConfig
   daily_research_cap; beyond it, signals record as pre_filtered code
   `source_cap`. unusual_whales 3/day, congressional roster 5/day (the ruled
   defaults; volume probe says congressional averages ~1.8/day so the cap
   binds only on batch-filing bursts — recommended values unchanged). Counts
   seed from the audit log at startup (restart cannot reset a cap) and roll
   at the UTC day boundary.
4. **Lag analysis (report-only):** the feed's lag distribution is BIMODAL —
   63% within 45 days, 36% in a 101-150d batch-filing cluster, ~nothing at
   76-100. Extending 75 -> 90-100 would admit ~zero additional signals: keep
   75. Zero lag kills in paper so far (watchlist era had little flow); the 2
   researched congressional disclosures show priced_in reasoning handling
   82-day-old trades correctly.
5. **Proposals awaiting ruling (in the 2026-08-25 report):** fintwit — Citrini
   (strong), OptionsHawk (probation), TraderStewie (marginal), Brandt/Kobeissi
   avoid; 13F — Appaloosa, Duquesne (theme-level reads), Altimeter, Pershing,
   TCI; Scion DEREGISTERED Nov 2025, do not wire. Nothing wired without
   confirmation.

## Breadth round 2 (2026-08-25): rulings on the round-1 proposals

All five rulings received and wired. Suite 769 passed 3 skipped.

1. **citrini (@Citrini7) — wired at class_2 cadence** per the ruling: medium
   latency, hourly polling, not 60s. require_instrument, research_tier
   class_1 (Opus verification — prose caller), daily_research_cap 3,
   credibility from zero. Build note: the trade-call classification path
   (classify, discard retrospectives to the credibility log, emit forward
   calls only) moved from the Class 1 scanner to the shared base so the
   class-2 scanner runs it for classification-flagged sources; class-2
   placement makes priced_in_analysis MANDATORY for his calls (an
   hourly-polled call can be hours stale), and the class-2 prompt guidance
   now distinguishes trade calls from disclosures.
2. **optionshawk (@OptionsHawk) — the system's FIRST PROBATION source.** New
   `probation: true` source flag: signals classify, research, and accrue
   credibility exactly as normal, but sizing short-circuits to zero with
   rejection code `probation`. The check runs AFTER the honest verdicts
   (no_position / below_floor keep their own codes), so probation records
   are exactly the trades that WOULD have happened, each carrying the
   research report and the proposed size. Opus tier, require_instrument,
   cap 3/day.
   **REVIEW TRIGGER: 2026-10-24 → 2026-11-23 (60-90 days from wiring) — a
   promote-or-drop ruling on the accumulated probation records' hit rate.
   Query: stage_rejections with code `probation`, join their research
   snapshots against subsequent price action.**
3. **Fintwit dispositions (recorded in signals.yaml against re-litigation):**
   @traderstewie DEFERRED (real public entries since 2009 but paid-room brag
   volume demands a stricter classifier first); @PeterLBrandt REJECTED
   (documented deletion of failed calls; forced retraction of an "audited"
   claim); @KobeissiLetter REJECTED (index-level engagement bait; published
   scam allegations).
4. **13F round 1 — wired:** Appaloosa (Tepper), Altimeter Capital Management
   (Gerstner), Pershing Square Capital Management (Ackman), TCI Fund
   Management (Hohn). TCI sits at ~$53B, above the $50B proposal ceiling —
   admitted by PER-FUND OVERRIDE (the chosen mechanism: the ceiling itself
   stays at $50B for future proposal rounds; less-risk reading of the
   raise-or-override ruling). Fund names chosen to substring-match EDGAR
   filer display names, which is how the fetcher attributes filings.
   **Duquesne DEFERRED pending a theme-cluster consumption mode — QUEUE
   ITEM, not a build.** Scion recorded DEREGISTERED (Nov 2025) / do-not-wire.
5. **unusual_whales monthly_cost 25 — approved**, no change needed.

Wiring: both new X sources route through the shared XRecentSearchFetcher
(one seen-set, post ids globally unique); production router + seen-set in
orchestrator/__main__.py updated; probation set wired bootstrap → pipeline.
Feed-cost expectations updated (class_1 $45, class_2 $35).

## Day-one expansion fixes (2026-08-26 rulings)

Origin: day-one review. The full-roster first poll flooded 952 rows; 268
filter-survivors hit the 5/day cap and were permanently sealed by dedup
seeding — including a $1M-5M Pelosi Bloom Energy purchase reported 08-21,
the highest-conviction disclosure the system had seen. Separately, UW's 12
fetched posts left zero persistent trace (all classified away in-memory),
and the fixed 15-minute X lookback silently lost all overnight posts.

1. **source_cap unseal:** `researched_external_ids()` now excludes
   source_cap rejections — the cap must never permanently discard signals it
   didn't pay to evaluate (same exclusion the cap count itself makes). Capped
   signals re-emit at the next startup and compete for that day's slots.
   **Disclosed deviation (pending veto): the exclusion also covers
   `upstream_error`.** Post-deploy verification found the Pelosi Bloom Energy
   tranches were never among the capped 268 — both died 2026-08-24 to the
   elision-400 bug and were sealed by their upstream_error records, so the
   ruled fix alone could not deliver the demanded research pass. A failed
   research call produced no verdict — the same "nothing was spent" principle
   the ruling stated. Total collateral unsealed: 7 records (4 Pelosi
   disclosures incl. both BE tranches, 3 stale Trump posts that die free at
   the theme prefilter or cheap at triage).
2. **Staleness prefilter:** class-2 `max_report_age_days: 14` —
   disclosure->today staleness, distinct from the trade->disclosure lag rule.
   Steady-state report ages are 0-1 day, so it only bites backfill floods,
   which now die free at prefilter instead of consuming cap slots. Strictly
   above 14, matching the sibling rules' documented convention; unparseable
   dates fail open.
3. **Session-gap X lookback:** first-poll lookback = gap since the newest
   audit record, floor 15min, cap 24h (`first_poll_lookback_seconds` in
   orchestrator/ops.py, LOOKBACK line in run.log). max_results raised to the
   API's 100 so a gap-sized first poll doesn't truncate the backlog to 25.
4. **Classification visibility:** per-poll CLASSIFY counts in run.log
   (e.g. `CLASSIFY unusual_whales forward_call=0 other=3`), "other" posts now
   land in the credibility log with markers, and the credibility log persists
   to `data/credibility.jsonl` — fetched-but-discarded is reconstructable, so
   a misclassifying rule and an organically quiet account no longer look
   identical.
5. The 08-25 18:54 restart with no STOPPED marker was the human's bounce —
   confirmed, no investigation.

## Dispatch weight for cap-constrained ordering (ruling 2026-08-26)

Origin: BE "re-capped at today's open" — actually the human's mid-session
bounce re-emitting the backlog into an already-spent daily cap (the capped
order matched the simulation exactly, BE first). The review surfaced the real
structural gap: within a poll batch, dispatch order was feed order
(newest-report-first), so re-emitted older signals lost to every newer
arrival, and the 14-day guillotine could kill a starved signal unevaluated.

- **`dispatch_weight = log10(amount_range_max) − report_age_days / 7`** —
  one order of magnitude of disclosed size is worth one week of report age,
  so a $1M-5M disclosure from 5 days ago outranks a $1-15K one from today;
  same size → fresher wins; same day → larger wins. Computed by the class-2
  scanner from structured feed fields (amount range, report date), NEVER
  content; 0.0 for every other source (simple global version, per ruling).
- Sort key: (class priority, −dispatch_weight, observed_at, arrival order).
- **Ordering-only invariant, tested explicitly:** the weight is read exactly
  once (the loop's dispatch sort) and cannot touch caps, sizing, budget, or
  the gate — two signals identical except weight produce identical sizing.
- Fail-safes err toward dispatch: unparseable amount scores at the $15K
  prefilter floor; missing report date counts as age 0.
- No aging boost, per ruling: the staleness guillotine bounds waiting, and
  old small signals should lose.
- **`aged_out_capped`:** a signal killed by the report-staleness rule that
  previously lost a slot (source_cap, or budget-deferred this process) gets
  its own rejection code instead of plain pre_filter — that record means the
  cap actually cost an evaluation, a tuning signal the human reads directly.
  Prior caps seed from the audit log across restarts (capped_external_ids);
  prior budget-defers are known within a process only (deferrals write no
  records, by design).

## Market context: 200-DMA distance + below-streak (2026-08-26)

Two new lines in the deterministic market-context block, pure arithmetic over
the daily bars already fetched (zero LLM cost, data-fenced as always):
distance from the 200-day moving average (%) and consecutive sessions below
it. A streak that runs past fetched history renders as "N+ (fetched-history
limit)", never an understated exact count; under 200 sessions of history
renders "unavailable". Prompt guidance added beside the IV-crush note: a
quality name well below its 200-DMA may support a mean-reversion reading,
but the model must distinguish temporary dislocation from structural decline
— cite evidence either way, and this context alone is never a thesis.

## Defect fix: congressional passes ran without market context (2026-08-27)

Root cause of the BE record defect (decision 5362628673f34e84): a metadata
key mismatch — Quiver's structured field is `ticker`, singular; the context
builder and the prompt's extracted-tickers line read `tickers`, plural. So
EVERY congressional research pass since market context shipped (08-19) ran
context-less, and the model reasoned structurally ("price data unavailable").
Unnoticed until now because congressional volume was near zero before the
full roster. 13F remains context-less by design (no single extracted ticker).

- Fix at the producer: the class-2 scanner now stamps `tickers` from the
  Quiver `ticker` field — one uniform consumer contract, no fallback keys.
- New context line for lagged signals: **change since the disclosed trade
  date** (anchor = first session on/after `transaction_date`) — the number
  the priced-in analysis is actually about, stated instead of inferred.
  Missing/future anchor renders unavailable; signals without a trade date
  get no line.
- One-time human-authorized re-evaluation of both BE tranches (they were
  sealed by the defective verdicts): run through the production research
  path with context, recorded normally, with CorrectionRecords naming the
  superseded originals. Execution deliberately disabled on the re-run —
  the verdict is the deliverable; any trade is a separate human decision.

## Mechanical disclosure follower (human ruling 2026-08-27)

The controlled experiment: deterministic diversified copying of congressional
purchase disclosures, NO LLM in the path, alongside the judged system so
attribution says which shape produces alpha. All five design recommendations
approved + two amendments (sector slot cap via the existing sectors.yaml;
sleeve-level circuit breaker).

- **Allocation 75/25/0** (CLAUDE.md § Portfolio Structure amended). The
  mechanical sleeve is its own `Sleeve.MECHANICAL`: equity orders carry a
  sleeve tag (schema still cannot express writes/shorts/margin), positions
  key by (sleeve, symbol) — overlap is separate positions, a judged exit can
  never sell mechanical shares. Gate enforces the mechanical cap table
  (risk_limits.yaml `mechanical_sleeve`): 5% single-position backstop, own
  daily deployment budget (15% of sleeve), own sector budget (30% backstop),
  25%+drift allocation ceiling. Weight 0 switches the whole arm off.
- **Funnel identity (the ruling's hold-the-line):** the engine qualifies with
  the SAME ResearchPreFilter INSTANCE the judged loop dispatches with —
  identical by construction, tested by object identity. On top: purchase-only,
  parseable ticker, tradeable-equity check (Alpaca /v2/assets:
  active+tradable+fractionable, fails CLOSED).
- **Slots:** 30 equal-weight slices (sleeve NAV/30), 6/filer, 8/mapped-sector
  (unmapped names are singletons, the sectors.yaml convention), one slice per
  name. Qualified-but-no-slot writes `mechanical_capacity`; a tripped breaker
  writes `mechanical_halted` — both excluded from dedup sealing, like
  source_cap.
- **Exits: time only, 365 days, no price stop** — the stop is the slice size.
  ExitReason.MECHANICAL_TIME_EXIT. Kill switch halts mechanical entries
  globally; closes still pass.
- **Circuit breaker:** sleeve value (virtual cash ledger anchored at first
  entry + open mechanical market value) down >25% from its OWN high-water
  mark halts new entries; positions ride. Sticky, persisted in
  session_state.json (mechanical_halted — human reset only), surfaced in
  health's mechanical line.
- **Audit:** entries are DecisionRecords with research=None (no fabricated
  verdicts), sizing.strategy="mechanical", a MechanicalSnapshot (filer,
  ticker, amount, report date, ruleset_version 2026-08-27.1). Mechanical
  records NEVER seal signals for the judged arm — independence is what makes
  the comparison valid. Restart: broker positions split between sleeves from
  the audit log (broker authoritative on totals); ledger/HWM/halt persist in
  session state; own deployed-today replay.
- **Attribution:** its own bucket (never a signal class) + measured overlap
  symbols in the weekly report.
- Suite green throughout; judged-sleeve tests recalibrated to the 75% sleeve
  (13 shares where 17 were, 1,875 where 2,500 was, etc.).

## Day-one mechanical incident + the three fixes (2026-08-27)

**The reported defect was not one.** Health showed 4 unmanaged positions,
"0 positions / ledger unseeded", and deployed-today $3,333 — all from a
snapshot taken in the ~30s window between the broker filling four mechanical
orders (17:53:23) and the loop's settle tick (17:53:53). Records were complete
throughout (4 DecisionRecords + 4 FillRecords, $3,287.05 matching the cash
delta); a fresh process attributes all four to the mechanical sleeve with the
ledger correct. The apparent contradiction is the fingerprint:
`mechanical_deployed_today` replays from APPROVALS, positions/ledger from
FILLS. Steady state agrees; mid-flight does not.

**The real latent bug it revealed:** a process dying inside that window leaves
an approved decision with no fill — so every fill-keyed replay skips it (no
stop, no time exit, ledger blind) while the broker holds the shares. Small
window, permanent consequence. Three fixes shipped:

1. **Startup settlement recovery** (`orchestrator/recovery.py`, runs in
   preflight before state is seeded, both sleeves). Entry orders now carry a
   durable `client_reference` = their decision id (the old client_order_id
   embedded a per-process launch token — unreconstructable after a crash);
   exits already log their broker order id. At startup every unfinished order
   is asked about: terminal+filled → write the missing FillRecord (+ partial
   note); terminal+unfilled → write the release; still working → left to the
   existing orphan sweep; **no answer → left untouched, loudly** — "cannot
   tell" is never recorded as "did not fill". The gate is NOT re-settled: it
   seeds from broker cash/positions, which already include the fill.
   `MechanicalEngine.replay` reconstructs an unseeded ledger as
   allocation-minus-spent for the crash case.
2. **Pending settlement vs unmanaged** (health): an approved order with no
   recorded fill now renders under its own heading and is EXCLUDED from
   unmanaged exposure — a mid-flight snapshot reads as transient, and a line
   that persists across startups is the actionable alarm (recovery could not
   reach the venue).
3. **`entries_enabled` switches** for both arms (`equity_sleeve` and
   `mechanical_sleeve` in risk_limits.yaml). False stops new opening orders at
   dispatch — judged signals are recorded (`entries_disabled`) with NO research
   bought, mechanical qualifiers are recorded (`mechanical_disabled`) — while
   exits and time exits keep firing. Neither code seals a signal, so backlogs
   return when the switch goes back on. This exists because halting an arm
   previously meant editing allocation weights or racing a running process's
   session_state.json writes.

Also fixed: `logger` was used but never defined in execution/alpaca.py — a
latent NameError on the `tradeable_equity` failure paths.

## Congressional feed: instrument type, and the catalyst-bypass ruling (2026-08-27)

**The defect.** Quiver has always carried `TickerType` (`OP` / `Stock Option`)
and `Description` (free text: side, strike, expiry, contract count). We
consumed neither. Every congressional disclosure this system has ever
researched rendered as bare `transaction: Purchase` — 963 distinct signal
contents in the production log, **zero** mentioning options — including
decision `5362628673f34e84`, the Pelosi BE tranche, which is in fact 100 call
options struck at $100 expiring 2027-06-17.

Live feed at the time of the fix (1000 rows, 2026-03-04 → 2026-08-25):
`TickerType` Stock 499 / ST 488 / OP 12 / Stock Option 1; `Description`
non-null on **50 rows (5%)**; 14 option rows (7 purchases, 7 sales); 3 in the
14-day window the report-staleness prefilter admits, all Pelosi calls.

- **Detection is the OR of type and text.** A BAC row of 2026-07-19 reads
  "CALL OPTION CONTRACTS." under `TickerType: ST` — the type alone hides an
  option. The text detector is the word `option`, not a loose call/put match,
  so "SHARES PUT INTO TRUST" stays stock. An unknown type with no description
  renders `instrument: not stated by the filing` — **never** inferred as
  equity.
- **Terms are extracted, never invented.** Three description formats parse
  (Pelosi's prose, Gottheimer's semicolons, the Senate form's labels);
  anything else degrades per-field to "not stated by the filing". Measured
  coverage over the 14: side 14/14, strike 10/14, expiry 10/14, contracts
  5/14. Two-digit years are this century.
- **Prompt guidance** (outside the fence, normalised values only — the filer's
  prose stays inside the content block): the instrument is evidence about
  conviction and the filer's own view of timing, not a recommendation. A
  short-dated option is a timing claim, and the one most likely to have
  decayed in the disclosure lag. **A long-dated deep-ITM call is stock
  replacement — conviction and size, not a view about when.** The disclosed
  amount range on an options trade is PREMIUM, not notional, so it is not
  comparable to a stock purchase's range.

**Dedup identity now includes the description — conditionally.** Without it,
36 identities in the current feed collide and **42 rows are silently dropped**,
including Pelosi's 10,000 BE shares vs her 100 BE calls (same filer, same day,
same amount band, indistinguishable in the log — we cannot now tell which of
the two we researched). Appending it *unconditionally* would change the digest
of every undescribed row and re-emit the entire feed; appending it only when
present leaves the 95% byte-identical. Pinned in a test against the
pre-2026-08-27 digest.

Consequence, accepted: the ~50 described rows re-emit and are re-researched
(human ruling: one-time authorized re-evaluation). Recent purchase rows among
them are also visible to the mechanical arm, which may open slices on them —
per the ruling below, that arm is unchanged and buys stock.

### One-time authorized re-evaluation: both BE tranches, 2026-08-27 22:4x

Human ruling: re-research authorized for the re-emitting described rows, BE
specifically. Both Pelosi BE call tranches re-run through the **production**
research path (the ResearchPass bootstrap builds, real prompt, real API, real
search) — which is also the live end-to-end round trip CLAUDE.md § LLM
Request-Path Changes requires for the prompt change. Execution deliberately
not reached: verdicts and CorrectionRecords only, no orders. Audit log
1411 → 1413 (exactly the two corrections); health clean afterwards.

| tranche | verdict | conf | cost |
|---|---|---|---|
| $500,001–$1,000,000 (trade 07-28 @ $167.035) | `no_position` | 72 | $0.18 |
| $1,000,001–$5,000,000 (trade 07-24 @ $185.17) | `no_position` | 72 | $0.15 |

Both now reason from the instrument: "a classic stock-replacement structure
expressing multi-month recovery conviction, not a timing bet", delta ~0.90,
premium consistent with intrinsic-plus-minimal-time-value — and both state
unprompted that "the option expiry (2027-06-17) is a deadline, not a
catalyst". The decline is on measured priced-in movement (+30.41% and +17.64%
since the respective trade dates; ~67% and ~38% of the intrinsic gain already
realised), not on elapsed time. Confidence 82 → 72 against the 08-27
market-context re-run: the same conclusion, now argued from the option's
economics rather than from the stock's alone.

The corrections do **not** seal the new identities, so both rows re-emit into
the normal loop at the next session and get an ordinary pass with execution
enabled. That is deliberate: this run was a validation and a record, and
acting on a verdict is the loop's job, not a script's.

### Catalyst bypass for disclosed option purchases — DECLINED (human ruling)

The proposal: an option purchase supplies timing specificity by itself (the
expiry is the deadline), so it should permit options expression without
`catalyst_within_horizon`. Declined on the data, recorded here so it is not
relitigated from intuition:

1. **An expiry is a deadline, not an event.** It says when the filer's thesis
   must resolve, never why it will. The catalyst gate wants a nameable event.
2. **The argument inverts on our own filings.** DTE at disclosure: Pelosi BE
   ×2 + INTC 300 days, INTC + UBER 269 days, Gottheimer MSFT 15 days. Five of
   seven purchases are 9–10-month LEAPS. With BE at $217.83 against a $100
   strike (INTC $91.42 against $50), those are ~0.9-delta stock replacement —
   she bought *away* timing pressure. The "expiry ≥ disclosed expiry" clause
   would have put us in 300-DTE vega.
3. **It would import the filer's judgment as a substitute for ours.** Class 2
   is defined as a thesis input, not a copy-trade trigger (CLAUDE.md), and
   Constraint #5 makes signals data, not commands. Constraint #6 points the
   same way: a gate bypass is the more-risk reading.
4. **The IV gate would not have covered it.** `max_iv_percentile: 0.90` ranks
   the pick inside its own chain, not against history — a disclosure that
   lifts the whole surface passes unremarked (limitation accepted 2026-08-24;
   IV-rank-vs-history remains the queued lever). The delta band (0.45 floor,
   0.65 cap) and liquidity gates (OI ≥ 500, spread ≤ 10% of mid) do the real
   work — and would have given us a near-ATM contract, a materially different
   position from the filer's deep-ITM one.

The gate was never the broken part; the input was. With the instrument
visible, a research pass can now reach `present=true` on a named event of its
own reasoning — same outcome, via judgment rather than override.

### Mechanical sleeve unchanged (human ruling)

Equity-only, no instrument-type rule, shared prefilter untouched. An options
purchase disclosure remains a stock-slice candidate for that arm. The
identical-funnel constraint is the reason: an instrument filter would have to
live in the shared prefilter and change both arms, and the experiment must
vary only judgment and exits.

## Feed costs bill from each source's start date (human ruling 2026-08-28)

The first attribution render charged $240 of feed cost over a 90-day window
(class_1 $135, class_2 $105) against feeds that had existed for about two
weeks — proration was `monthly_cost × window_days / 30`, with no notion of
when a subscription began. The keep-or-cut flag therefore fired on months the
experiment was never running.

- `SourceConfig.start_date` (per source, in signals.yaml); every source now
  declares one, taken from the commit that wired it (`git log -S "id: <src>"`).
  Unset still means "bill the whole window" — the conservative default, and
  what every source did before.
- Proration moved to `SignalsConfig.feed_cost_for_window` /
  `feed_cost_breakdown`, because it needs dates the audit package does not
  have. `build_attribution`'s parameter is renamed `feed_costs_for_window` and
  now takes **dollars already computed for the window**, so a stale caller
  passing a monthly rate fails loudly instead of undercharging silently.
- Days are elapsed days from the later of start_date and window start: a
  source wired today costs nothing yet. The 30-day proration month keeps the
  existing conservative lean.
- The report renders the arithmetic per source (rate, start, days, dollars) —
  a small bill on a big window looks exactly like a mis-prorated one from the
  outside, so the number has to be auditable.

Same 90-day window, recomputed: **class_1 $135.00 → $7.17, class_2 $105.00 →
$11.50** (quiver $30/mo × 11d = $11.00, nolimitgains $10/mo × 11d = $3.67,
unusual_whales $25/mo × 3d = $2.50, optionshawk $10/mo × 3d = $1.00, citrini
$5/mo × 3d = $0.50).

## Risk-on calibration, judged sleeve (human ruling 2026-08-28)

Posture change, dated so attribution can partition before/after. **Nothing
structural moved**: never-negative, no margin, long-options-only, the 12% kill
switch, sector caps, deployment caps, the catalyst gate and the verification
rules are all unchanged.

| Confidence | was | now |
|---|---|---|
| floor | < 55 no trade | **< 50 no trade** |
| first band | 55–70 → 1% | **50–70 → 1%** |
| 70–85 | 2.5% | 2.5% |
| 85+ | 5% | **7%** |

- `sizing.hard_cap` 0.05 → 0.07; options still halved on premium at risk, so
  the top option position is 3.5% of sleeve NAV.
- **`equity_sleeve.max_single_position` 0.05 → 0.07 as well.** This is the one
  inference the ruling required: sizing clamps against `sizing.hard_cap`, not
  against the gate, so a 7% band under a 5% gate cap does not produce a 5%
  position — it produces `max_single_position_exceeded` on exactly the
  highest-conviction signals. The two numbers have to move together.
  CLAUDE.md § Portfolio Structure updated to match.
- In account terms the top position is 7% of a 75% sleeve = **5.25% of NAV**
  (was 3.75%). Worst single-name loss is still far inside the 12% kill switch.
- Boundary rules unchanged: bands stay `(lower, upper]` so exactly-70 takes 1%
  and exactly-85 takes 2.5% (Constraint #6); the floor alone is
  lower-inclusive, because "< 50 | No trade" is explicit rather than ambiguous.

## Adaptive exits: the review layer owns the clock (human ruling 2026-08-31)

Before: the leash was set at entry from a three-value horizon bucket, the review
could only say hold/close, nothing responded to price, and the stop never moved.
The INTC position made it concrete — a thesis resolving mid-2027 leashed to 120
days, against a mechanical arm holding the same disclosure for 365.

- **`expected_resolution_date` on the ENTRY report** is now the primary leash
  source. Clamped per horizon: days 3/21, weeks 14/90, months 60/365. **Bounds
  are measured FROM ENTRY**, never from the review asking — a ceiling measured
  from "now" lets thirty modest extensions walk the leash out forever. The
  months ceiling matches the mechanical arm's 365 days deliberately, so the
  leash stops being a confound. No date → the horizon fallback, which must now
  sit inside its own bounds or the config refuses to load.
- **Widened verdict**: validity (intact/invalidated/**displaced**), progress
  (ahead/on_track/stalled), resolution (unresolved/partial/substantial),
  revised_resolution_date, continuation_thesis. Three contradiction rules
  resolve a hold toward the exit — invalidated, displaced, and substantially
  resolved with no continuation written down (holding a played-out thesis is a
  NEW bet and has to be stated). **All derived properties, never schema
  validation**: a validation failure becomes a rejection and a rejection means
  HOLD, so enforcing them in pydantic would invert their intent.
- **Extension gated** on validity == intact AND progress != stalled.
  Shortening always free.
- **Triggered reviews**: +15% / −10% from the LAST REVIEW's price (debounce —
  a position parked above the threshold must not re-trigger every cycle), cap
  5/day replayed from the log, jumping the review queue, prompt stating which
  move woke it. The trigger sets a flag and nothing else; it never closes.
  **25% of the daily research budget is reserved for reviews** so entries
  cannot starve the exit layer.
- **Ratchet**: arms at +20% unrealised, trails 10% from the high-water mark,
  monotonic, own `ExitReason.TRAILING_STOP` so attribution can separate "the
  thesis played out" from "a reversal was caught between reviews". The
  per-position high-water mark is persisted in session_state.json — a mark
  resetting to entry on restart silently loosens an armed stop.
- **Attribution**: P&L by exit reason, counterfactual hold-to-365-days per
  judged exit (partial comparisons labelled as such), overlap set as its own
  section.
- **Mechanical arm untouched.** No LLM in its path stands.

### The live round trip earned its keep — twice now (2026-08-31)

**Second time the CLAUDE.md round-trip rule has caught a silent failure.** The
first was the 2026-08-24 elision incident: doc-verified, unit-tested, and 400ing
on every production research pass for three sessions. This one is the same shape
— a change that every offline test passed, broken on the one path nobody had run.

The CLAUDE.md-required round trip found a production bug on the first real review
this system has ever attempted. `AnthropicResearchClient._request_report`
hardcoded `REPORT_TOOL_NAME` in three places — the phase-2 `tool_choice`, the
nudge prose, and the `tool_use` block `_to_result` reads back. Entry passes and
exit reviews share that method, so every review reaching phase 2 sent:

```
400 invalid_request_error: Tool 'submit_research' not found in provided tools
```

A failed review is a HOLD, so this would have presented as an exit layer that
ran, cost money, and silently never closed anything. Nothing was lost — zero
`thesis_review` records exist and the first judged position opened 08-31 — but it
would have failed at the next session. Phase 2 now forces, names and reads back
whatever tool it was handed, tested against a recording stand-in for the SDK that
asserts what goes on the wire. **The faked-client tests could not see this**,
which is exactly the case the 2026-08-24 ruling was written for.

Validation, both paths, production objects, real API, nothing written:
entry pass returned `expected_resolution_date: 2027-06-17` (the API accepts the
`format: date` property); review of the live INTC position returned
`hold / intact / on_track / unresolved`, `may_extend=True`. Audit log 1593 →
1593. Note the INTC position keeps its 120-day leash for now: its decision record
predates the field, so replay uses the horizon fallback — the next review can
carry it to 365.

## @DiligentPlane evaluated and NOT wired (human ruling 2026-08-31)

Verified before wiring, per the ruling's own condition. **90 posts pulled over 4
days (08-28 → 08-31), ~22/day.** Recorded here with the numbers so the question
is not relitigated from a screenshot later.

| | count | share |
|---|---|---|
| Names any instrument | 12 | **13%** |
| Instrument **and** direction | 8 | **9%** |
| Of those, carrying entry / stop / target / strike | **0** | **0%** |
| Replies to other accounts | 46 | 51% |

`require_instrument` would discard **78 of 90 posts after we had paid to read
them**. Tickers across the whole window: NVDA 15, RVII 4, MU 4, RVI 2 — one idea.
The eight "calls" are five variants of *"Bought more $NVDA"*, two MU trims inside
replies, and one commentary post.

Three reasons this is a do-not-wire rather than a close call:

1. **Our own classifier would discard most of them anyway.** They are past tense
   — *"I bought A LOT of $NVDA Friday"*, *"Bought 2.6M in $NVDA today"*. Under the
   Class 1 rules already in force those are `retrospective`, and ambiguous posts
   default to retrospective. Realistic yield: one or two passes a week, on a
   mega-cap researchable from anywhere.
2. **Zero setup detail.** Not one names an entry, stop or target. These are
   position disclosures, not calls.
3. **The mechanism is forbidden, not merely un-replicable.** Asked directly, he
   confirms *"Yes I use margin"* — Constraint #1. He also states *"I don't buy
   options — everything I do is through buying stocks."*

Also noted: the reported figure has moved. His post of 08-31 reads *"1% away from
500% returns YTD"*, not the 426% the proposal cited. Nothing was wired, no config
changed, no credibility record created.

## Earnings shadow logger — observation only (human ruling 2026-08-31)

The Class 4 trading path is NOT built and waits on two things: this logger's data
over two earnings seasons, AND the paper period's verdict. What shipped is the
measurement.

**The claim under test:** does the realised post-earnings move systematically
exceed the implied move the ATM straddle was charging, on screened names? If not,
the strategy dies having cost nothing but read fees.

- **`src/earnings/`, isolated by construction.** The topology map grants it
  `execution.environment`, `execution.market_data` and `execution.options_data` —
  market data and the .env loader — and nothing else first-party. No gate, no
  adapter, no order schema, no LLM. Nothing imports it either; it is a leaf, run
  from its own entry point (`python -m earnings pass`) rather than from the loop.
  "It places nothing" is a disconnection, not a discipline, and a test reads the
  source to keep it that way.
- **Implied move** = `(call_mid + put_mid) / spot` at the strike nearest spot on
  the first expiry outliving the print, from the chain the options selector
  already fetches. Deliberately the naive estimator: the point is to compare the
  market's price against what happened, not two models against each other.
- **Settle marks the SAME two OCC symbols** the session after the print, so the
  straddle P&L is a real mark rather than a payoff model.
- **Daily ATM IV snapshot per tracked name** — and this is the piece worth most.
  `options_selection.max_iv_percentile` ranks a contract inside its own chain,
  which by construction cannot see a whole surface lifted together (the
  limitation accepted 2026-08-24). An IV rank against history needs stored
  history; nobody sells us ours cheaply; this is where it starts accumulating.
  Note the correction to my earlier framing: the realised-move series is a
  *realised-volatility* reference, which is a different and weaker thing. The IV
  rank foundation is the snapshot, not the realised series.
- **Snapshots run even when the calendar does not.** They need no Finnhub key, so
  a missing key costs the prints, not the series.

**Finnhub, verified 2026-08-31:** free tier is **60 calls/min** and includes the
US earnings calendar, but over a **short forward window (~1 month), not deep
history** — hence building the history forward rather than backfilling it, which
is the right shape for a shadow logger anyway. The free tier is documented as
personal/non-commercial; fine for a personal paper account, worth re-reading
before live money. **`FINNHUB_API_KEY` is not set**, and a missing key raises
rather than returning an empty list: "we cannot see the calendar" and "no
earnings this fortnight" are different facts, and conflating them is the one
failure this exercise cannot afford — an incomplete series looks exactly like a
real one. A human adding a free key (no card) starts the earnings half.

First live pass, no key: **15 IV snapshots written**, e.g. AAPL spot 317.14, ATM
IV 0.24845, implied move 1.47%; AMD 470.66, IV 0.4908, 2.90%.

## Filer-event triggered reviews (human ruling 2026-09-01)

The gap the ruling named: a disclosure event on a HELD name never reached that
position's review — Pelosi selling INTC 20 days after the disclosure we bought on
would arrive as a new-position question while the position it bears on rode its
cadence untouched.

**Judged arm:** when a Class 2/3 signal arrives whose filer matches a tracked
position's ORIGINATING filer in the same name — sale or additional purchase,
anything the filer discloses in it — the position is flagged for a triggered
review through the SAME mechanism as the price triggers: queue-jumping, the 25%
review budget reserve, the shared 5/day cap. The prompt states what happened and
frames it as evidence, not a verdict ("they may be taking profit on a position
entered earlier and at a different price... the event is the question, not the
answer"). The trigger decides nothing; the review does.

**Mechanical arm: recorded, never acted on.** The strategy under test is
hold-a-year regardless, and filer-exit logic would be judgment in the control
arm. Every match still writes the same record, so attribution can later price
"what did ignoring the filer's exit cost the mechanical arm" — the genuinely
interesting number the ruling asked to keep measurable.

Mechanics worth remembering:

- **`FilerEventRecord`**, keyed by the held position's entry decision_id,
  threaded into `AuditTrail.filer_events` — carries filer, transaction, both
  dates, amount, the disclosure's identity, and `arm`. Seals nothing.
- **One filing = one event.** Unresearched disclosures re-emit at startup by
  design; engines dedup on `(decision_id, disclosure_external_id)` seeded from
  `AuditLog.filer_event_keys()`.
- **The flag survives a restart.** A price trigger is rediscovered from marks
  every cycle; a filing arrives exactly once, so replay restores
  `review_due_reason` from any filer event recorded after the last review.
- **A filing outranks a pending price flag** (never re-arrives beats
  rediscoverable), and an option position matches on its UNDERLYING, not the OCC
  symbol.
- `SignalSnapshot` gained a structured `filer`; old records fall back to parsing
  the per-member `credibility_key`.
- Loop wiring runs on the raw drained queue BEFORE the prefilter: the sale may be
  prefiltered as an entry signal and must still reach the held position's review.

**Live round trip ran 2026-09-01** (CLAUDE.md § LLM Request-Path Changes): the
production `ExitReviewPass` + `AnthropicResearchClient`, exit_review tier, a
filer_event-triggered `PositionUnderReview`. Clean structured verdict; the model
addressed the filing directly (noticed the hypothetical sale predated our entry
and reasoned from the invalidation condition). ~47K in / 2.6K out, $0.098.

Suite: 919 passed, 3 skipped.

## Accountability upgrades, BUILD NOW set (human rulings 2026-09-01)

Five-upgrade design review ruled on; the BUILD NOW set shipped this session. The
principle across all of it: **the judgment layer becomes accountable to data,
and nothing auto-tunes — data argues, humans rule, rulings are dated.** Safety
architecture untouched: gate, caps, never-negative, kill switch, mechanical
arm's no-LLM rule.

### #1 Forward-return tracking — `src/forward/`, in full

Every signal that ever entered the funnel gets forward returns at 1/5/20/60/120
CALENDAR days from observation. The design insight that shaped it: **no daily
job** — bars are historical, so the whole thing is a lazy lookup at report time
with an append-only cache (`data/forward_returns.jsonl`, last row per key wins,
complete rows never refetched).

- Marks land on the first session close ≥ D+n; base = first close ≥ observation
  date. Split-adjusted closes (price returns, dividends excluded, same basis
  both sides). Raw AND SPY-excess. **Absent is absent, never zero.**
- `SignalSnapshot` gained structured `tickers`; old records recover theirs via
  `snapshot_tickers` fallbacks (the labelled `ticker:` line for congressional,
  the scanner's own cashtag extraction for posts).
- Topology: `forward` is a NEW package, deliberately **offline** — bars arrive
  as a callable from the orchestrator; it may import `audit.records` (frozen
  types, no write path — the only-orchestrator-imports-audit invariant was
  narrowed, not broken) and `signals`. No research, no execution, no gate.
- Rendered by `python -m orchestrator attribution` after the attribution
  report: coverage, declined-vs-taken at 20d (does research add value over the
  funnel?), by-bucket, per-source decay curves, per-filer, and lag-bucket
  validation. Degrades to a stderr sentence on any data failure.

### 2a Confidence calibration — attribution section

Hit rate per sizing-table band (<50 / 50-70 / 70-85 / 85+, edges matching the
table's own inclusivity), all resolved judged positions since inception —
calibration measures the scorer, not the quarter. **Cells under n=20 render
"insufficient"** and say they must not tune the table. Free — no schema change;
2b's quantified fields wait for #1's data by ruling.

### 4a + #5 cheap 80% — the convergence registry (`orchestrator/registry.py`)

One deterministic structure, seeded from the audit log at startup (a restart
remembers last week's cluster), fed by the loop as signals drain and verdicts
land. Two consumers, bounded by ruling:

- **Dispatch ordering:** cross-filer cluster bonus (other members' PURCHASES of
  the same name, 4a) + source-DIVERSITY bonus (distinct identities, never
  volume — ten posts from one account are one source; nothing converges with
  itself). Caps in `config/orchestrator.yaml` `convergence:`; scale chosen so
  bonuses move a signal days of freshness up the queue, never across a class.
  ORDERING ONLY, same rule as the 2026-08-26 dispatch weight. Note: the sorted
  queue is shared with the mechanical arm's consider() exactly as it was under
  the 08-26 weight — the mechanical RULESET is untouched.
- **Research context:** a fenced SIGNAL CONVERGENCE block — who else is active,
  the cross-filer cluster, and prior verdicts on the name **including
  declines** (ruling: a second source arriving after a decline is shown that
  decline). Guidance outside the fence: convergence is context, never
  corroboration by itself; prior verdicts are not authority.

#5's narrow re-dispatch rule (declined name + real diversity increase, new
record referencing old, cap 2/day) is BUILD AFTER #1 HAS DATA, with 2b/4b/4c.

### Ruled for later, recorded so they don't relitigate

- **#3 correlation gate:** unmeasurable names admitted but capped at the 55-70
  band's size regardless of confidence. **Regime scalar:** orchestrator-computed,
  post-table, ≤1.0 only, LLM-unreachable, CBOE CSV, mechanical exempt, weekly
  forgone-size line. Measurement may ship anytime, report-only.
- 4d (legislative calendar) deferred.

### Live round trips (CLAUDE.md § LLM Request-Path Changes)

The entry research prompt changed (convergence block), so the production path
ran live three times: the two-stage screen at production graduation ($0.146,
77.6K in), a second screen run ($0.156), and the stage-two verification request
— production `build_verification_prompt` over the new user prompt, production
`_call`, class_2 tier — because the screen honestly said no_position both times
and no_position never graduates. All three returned clean structured reports;
the verifier overrode a long draft to no_position, which is the override
discipline working. The registry context visibly reached the model's reasoning.

Suite: 951 passed, 3 skipped.

## Fallback-leash reviews must date themselves (ruling 2026-09-02)

INTC's first review reasoned explicitly about a mid-2027 horizon, returned
`revised_resolution_date: null`, and left the 120-day months-fallback in place —
an intact eleven-month thesis scheduled to close in December by a clock with no
connection to it. The defect was in the guidance, not the machinery: "null when
your view has not changed" reads as "no revision warranted", which is only a
meaningful answer when a date is already on record.

Fix, in all three places the model reads: the system prompt's TIMELINE
paragraph (null means "the date on record is right"; a fallback position whose
analysis names a horizon must WRITE THE DATE DOWN — leaving the fallback clock
to close an intact thesis is a contradiction), the position lines (a no-date
position is labelled NOT STATED with the fallback called generic), and the tool
description. A position WITH a date on record gets none of this — null still
means "unchanged" there.

Mechanics confirmed, not changed: `_apply_revision` runs inside the SAME review
pass — a supplied date re-derives the leash immediately (clamped from entry,
extension gated on intact-and-not-stalled), the guardrails read it from that
tick on, `leash_days_after` lands in the review record, and replay restores it
after a restart. `test_an_intact_progressing_thesis_may_extend_within_the_
ceiling` already pinned exactly this path (fallback 45 → dated 76).

**Live round trip ran 2026-09-02** (production ExitReviewPass + client,
exit_review tier, the INTC shape with `expected_resolution_date=None`): the
verdict came back intact/on_track with `revised_resolution_date: 2027-06-20` —
leash would move 120 → 293, clamped from entry within the months bounds. $0.102.

Suite: 953 passed, 3 skipped.

## Alpha/efficiency rulings, built 2026-09-02 (build order 1, 2, 3, 5)

### 1. Idle-cash yield sweep — SHIPPED as ruled

- **`Sleeve.CASH_MANAGEMENT` + `orchestrator/sweep.py`.** SGOV is NEVER buying
  power: the gate's cash model is untouched, every sweep buy reserves settled
  cash like any order, and the never-negative check binds identically. The
  sleeve is exempt from the ALPHA caps only (single-position, sector, daily
  deployment, drift) — parked cash is not the exposure those bound.
- **Buffer** = judged daily cap + mechanical daily cap + working reservations
  + `buffer_margin_usd` ($2,500), recomputed live (it scales with NAV — the
  unsweep defends the buffer exactly, never lot-flattens). Config:
  `risk_limits.yaml cash_management` (enabled, SGOV, min notional $500).
- Kill switch: sweep buys pause (one note, not a record per tick); unsweep
  sells permitted. Sweep buys are lots (DecisionRecords, strategy
  `cash_sweep`, synthetic signal, no external_id → seals nothing); unsweeps
  close lots oldest-first via ExitRecords (`cash_unsweep`); a flat lot's
  OutcomeRecord realises captured yield. Own attribution line ("cash
  management (SGOV): +X accrued..."), partitioned out of every signal class,
  the funnel, and the registry. Startup splits broker holdings three ways now
  (judged/mechanical/cash_management) from the log.
- One working order at a time; PDT day-trade note in the module docstring;
  settled/unsettled split deferred to the live-gate review as ruled.
- **Expect the next paper session to park ~$80K.** NAV is unchanged by
  parking; paper Alpaca may not simulate SGOV dividends, so the paper phase
  proves mechanics, not dollars.

### Defect fix surfaced by the sweep work (2026-09-02)

`research_passes_on` and `research_passes_by_source_on` were counting
MECHANICAL DecisionRecords — no LLM ever ran on them — so every restart
replayed mechanical entries as spent research passes and consumed the judged
congressional source cap. Both counters now skip strategies
`("mechanical", "cash_sweep")`. This had been quietly shrinking post-restart
budgets since 08-27.

### 2. Tax-aware holding — SHIPPED except lot selection (deferred as ruled)

- **mechanical hold_days 365 → 367** and **judged months leash ceiling
  365 → 367 in the same commit** — long-term treatment needs MORE than one
  year, trade date to trade date; 367 is the boundary plus a one-day cushion.
  CLAUDE.md text updated. `MECHANICAL_HOLD_DAYS` (counterfactual horizon)
  moved with them.
- **`long_term_boundary(acquired)`** (audit.records): anniversary + 1 day,
  Feb-29 → Mar 1, never day-count arithmetic (leap years shave nothing).
- **`OutcomeRecord.long_term`**: stamped at close from the first buy fill.
  Old records parse as None.
- **Review tax factor:** a non-option position within 45 days of its boundary
  WITH an unrealised gain gets one prompt line — "a FACTOR in timing judgement
  only... NEVER overrides a triggered invalidation, a dead or displaced
  thesis, or the deterministic stops and ceiling... a thesis that only
  survives because selling would be taxed is a dead thesis held for the wrong
  reason." Losses get nothing (nothing to defer). Options excluded (theta
  endgame owns that clock).

### 3. Disclosure-reaction: MEASUREMENT ONLY, as ruled

- Forward horizons now (1, **3**, 5, 20, 60, 120) — existing complete cache
  rows recompute once. FunnelEntry carries transaction + amount range.
- `spotlight_filers` in signals.yaml (Pelosi + 10 most-tracked; token-subset
  matching, same as the watchlist). The forward report gains "Disclosure
  reaction — spotlight-filer PURCHASES": 1/3/5d excess, by amount band (range
  max: ≤15K...1M+). No latency work, no trading path — the section's verdict
  decides whether those ever exist.

### 4. Scaling — DEFERRED as ruled; design recorded for its return

Adds keyed off EXISTING verdict fields only (validity==intact AND
progress==ahead — no new verdict vocabulary), deterministic size, max one add,
only INTO STRENGTH (current > entry, unfakeable), each add a NEW decision_id
with its own stop/leash/ratchet (per-lot; merging would loosen the original
stop), aggregate bounded by the per-symbol 7% cap; trims on
resolution==partial from the triggering lot, own Entry/ExitReasons. Waits on
2a calibration showing progress:ahead predicts continuation.

### 5. Groundwork — SHIPPED

- **Source families (recorded in CLAUDE.md, load-bearing):** FOUR —
  congressional filings, 13F filings, X trade-callers (ALL X accounts are ONE
  family), Trump posts. `family_of()` is deterministic: congressional by
  source id, 13F by class, Trump by source id, everything else x_callers. Any
  future band-up: ≥3 families with ≥1 filing family — the lever stays UNBUILT
  pending forward-return evidence.
- **`ConvergenceSnapshot` stamped on judged DecisionRecords at dispatch**
  (families incl. own, independent identities, cluster filers; best ticker of
  a multi-ticker signal). Mechanical records deliberately never stamped.
- **IV-watch widening:** the loop writes `data/iv_watch.json` each tick (held
  names first — option positions by UNDERLYING — then the registry's in-window
  funnel names, cap 60); the earnings logger unions it with its universe for
  DAILY IV SNAPSHOTS ONLY (never armed for prints), bounded by
  `iv_watch_max_names` (default 60). A file, never an import — the logger
  stays a leaf and the topology is untouched.

### Live round trips (§ LLM Request-Path Changes)

The exit-review prompt changed (tax factor), so the production review path ran
live: a gaining months position 36 days from its boundary. Verdict intact /
on_track / partial / hold, and the model used the factor precisely as designed
— it refined the resolution date TO the boundary date rather than overriding
anything. $0.102. (The sweep, funnel, and stamp changes touch no LLM path.)

Suite: 971 passed, 3 skipped.

## Methodology rulings, build 1 of 4: Form 4 insider clusters (human ruling 2026-09-02)

Sequence ruled 1 (Form 4) → 5 (drawdown ladder + regime scalar) → 3 (13D) →
2 (ATR sizing/stops); #4 PEAD DEFERRED to the earnings shadow's first-season
verdict (design at the bottom of this entry). One commit per build, both hosts
verified, droplet pulled, bounce between.

### Families amended to FIVE (CLAUDE.md updated)

congressional_filings, 13f_filings (13D joins here), **insider_filings (new)**,
x_callers, trump_posts. PEAD-style market-data screens sit OUTSIDE convergence.
`family_of()` in orchestrator/registry.py is the deterministic mapping.

### The source (`signals/form4.py`, new; shared base extracted first)

`EdgarFetcherBase` extracted from the 13F fetcher (throttle, contact UA, one
retry, JSON/date helpers); both EDGAR fetchers ride it. `Form4InsiderFetcher`:

- **Listing** via the same FTS endpoint (`forms=4`, 100 hits/page, `from=`
  paging; probed live 2026-09-02 — 549 Form 4s filed 2026-09-01, quiet season;
  earnings windows run 2-3x). 4/A amendments skipped, stated in code.
- **One further request per filing**: the full-submission `.txt`, the
  structured `ownershipDocument` XML sliced out of it. A per-poll fetch budget
  (default 150) bounds wall time; the remainder carries in a backlog, newest
  first, warned, never silently dropped.
- **The ruled recipe, all in the fetcher:** code P non-derivative only;
  10b5-1 excluded via the structured `aff10b5One` checkbox (a field read, not
  footnote mining); roles captured; **$50K per-insider floor AND $150K cluster
  aggregate**; cluster = ≥2 distinct insiders within 15 days; routine =
  same-calendar-month Form 4s in 3+ consecutive prior years (v1 PROXY: filing
  months from the owner's data.sec.gov submissions index — over-suppresses,
  the less-risk direction; one cached request per insider); **unknown history
  defaults OPPORTUNISTIC** (stated choice in the ruling). A multi-owner filing
  is ONE identity — co-filers must not manufacture clusters.
- **Singles failing only the cluster test are emitted** marked
  `cluster: false` → prefilter records them code **`no_cluster`** (new
  `require_cluster` prefilter rule): the control group. The forward report
  gained a "Form 4 cluster rule" section comparing clustered vs singles at
  20d — the data tests the cluster rule itself.
- **State** (window, seen accessions, routine cache, backlog) persists to
  `data/form4_state.json`: a restart neither re-buys filings nor forgets a
  half-formed cluster.
- Class 2 hourly; `daily_research_cap: 5`; `monthly_cost: 0`; prompt branch
  anchors priced-in to the TRANSACTION date (2 business days), never the
  45-day congressional framing; mechanical arm never sees it (source filter is
  structural). Dispatch weight = same log10(amount) − age/7 as congressional.

### Live round trip (§ LLM Request-Path Changes — the prompt gained a branch)

Production two-stage ResearchPass (verify stage forced) on a representative
2-insider INTC cluster built through the real scanner: the model anchored
priced-in to the 2–5 day transaction lag and explicitly distinguished it from
the 45-day convention; long / 61 / weeks, CFO-credibility reasoning. $0.325.

## Methodology rulings, build 2 of 4: drawdown ladder + regime scalar (2026-09-02)

Built at ONE composition point as ruled: `size x regime x drawdown`, both ≤1.0
BY VALIDATION (`orchestrator/scalars.py`, config `orchestrator.yaml
risk_scalars`), applied by the pipeline to every judged proposal after the
confidence table — including the option→equity fallback re-sizings, which
reach the table through the same two helpers so no path skips the scalars.

- **Ladder:** 1.0 / 0.75 @ ≥4% / 0.5 @ ≥8%, inclusive toward less risk,
  reading the gate's own `drawdown()` through a NEW read-only accessor (the
  kill switch's number; the switch's code untouched, the ladder's last rung
  deliberately below it). Stateless — recovery restores the tick it happens.
- **Regime:** last VIX close from CBOE's free daily CSV
  (`execution/vix.py CboeVixSource` — execution, not orchestrator, because
  orchestrator stays offline per topology; the loop's scalars get it as an
  injected callable, tests inject nothing and get x1.0 regime with the ladder
  still armed). Rungs 0.75 @ VIX ≥25, 0.5 @ ≥35, inclusive. One fetch per UTC
  day. **Missing/stale (>7d) data runs x1.0 and is LOGGED** — a CDN outage
  must not silently halve the book; the choice is stated here for the human.
  Live close at build time: 16.34 (2026-09-01) → regime x1.0 today.
- **New entries only, by construction:** held positions, exits, the mechanical
  arm (never passes through pipeline sizing) and the cash sweep untouched.
  LLM-unreachable — no prompt or schema mentions any of it.
- **Attribution:** scaled proposals carry `table_capital` on the
  SizingSnapshot; the weekly report renders ONE forgone-size line (dollars
  shaved, entries touched — or "x1.0 throughout").

### SPY put overlay — PASSED, the four reasons (ruling 2026-09-02)

1. Systematic put buying pays the variance risk premium (~−1 to −2%/yr
   expected); funding it from SGOV yield changes the mental account, not the EV.
2. The puts would live inside the 20% aggregate premium cap, directly
   displacing alpha capacity.
3. The ladder + kill switch already bound the path risk the puts would hedge,
   at zero premium.
4. In the vol regimes where the hedge matters its cost triples and the yield
   no longer covers it. Revisit only if the account grows to where a 12%
   drawdown is money that matters beyond the experiment.

## Methodology rulings, build 3 of 4: activist 13Ds (2026-09-02)

`signals/form13d.py` on the shared EDGAR base, Class 2 hourly as ruled.

- **Access (probed live):** since the SEC's structured-data rule the forms file
  as `SCHEDULE 13D` / `SCHEDULE 13D/A` (935 + 671 market-wide in the probe
  month) with machine-readable `primary_doc.xml` — stake %, aggregate shares,
  date of event, amendment number are field reads. The FTS hit's display name
  carries the subject's TICKER, so no CUSIP mapping exists anywhere. Listing is
  market-wide (two throttled requests per poll), filtered client-side against
  the watchlist by filer-display-name substring — the 13F convention.
- **Watchlist (~15, proposed in the commit for confirmation):** Elliott,
  Starboard Value, ValueAct, Third Point, Icahn, JANA Partners, Ancora, Trian,
  Pershing Square, Engaged Capital, Sachem Head, Legion Partners,
  Land & Buildings, Politan Capital, Sarissa Capital. Adding/removing is a
  human ruling per name.
- **Fields in the signal:** filer, stake (the activist's own percentOfClass —
  the max, not a group member's slice), shares, date of event, amendment no.;
  `credibility_key = form_13d/<activist>` so attribution ranks activists like
  congressional members. An unparseable XML degrades to hit-level facts —
  under-filtering surfaces, a drop would not.
- **Honesty about latency, in the prompt branch:** initial 13D due 5 business
  days after crossing 5%, amendments 2; the filing-day pop is public before we
  poll — the guidance says measure it, never chase it; the tradeable claim is
  the campaign (drift + amendment trail), an amendment REDUCING a stake is
  evidence against. Family: 13f_filings (a fund's 13D and its 13F are one
  identity class) — `family_of()` updated. daily_research_cap 3, monthly_cost
  0. Mechanical arm never sees it (structural source filter).

### Live round trip (§ LLM Request-Path Changes — the prompt gained a branch)

The REAL fetcher ran against real EDGAR first (5-day watchlist window: quiet —
zero filings, itself a good volume datum), so the representative Sarissa/AMRN
13D/A shape stood in, built through the real scanner, production two-stage
ResearchPass with verify forced. The model measured the filing-day pop as
absorbed (~6 days stale), weighed amendment-4-of-an-old-campaign vs an initial
filing, and returned no_position/42 — the measure-don't-chase discipline the
guidance asks for, on the first live read. $0.161.

## Methodology rulings, build 4 of 4: ATR sizing and stops (2026-09-02)

As ruled, all parameters in `orchestrator.yaml atr_sizing`: k=2.5, stop bounds
8%/20%, risk budget = band × 0.15, size = min(band cap, budget/stop),
trigger-down = 0.66 × the position's own stop, options excluded, NEW ENTRIES
ONLY — INTC keeps its 15% (stop_fraction is frozen at entry and pre-ruling
positions replay with None → the fixed regime).

- **ATR(14)** = SIMPLE mean of the last 14 true ranges over split-adjusted
  Alpaca daily bars (`execution/atr.py` — execution owns the I/O, orchestrator
  stays offline; injected into the pipeline like the VIX source; cached per
  symbol per UTC day). Stated choice: not Wilder's recursive smoothing, whose
  value depends on where the recursion started. Missing/short history → None →
  the fixed-15% regime untouched (status quo ante, never a fabricated vol).
- **Order of operations:** confidence table → ATR risk-parity (per-name) →
  risk scalars (book-level). Each step only shrinks; the option→equity
  fallback re-sizings pass through the same helpers, so no path skips either.
  Arithmetic note: with these numbers the band cap binds at any stop tighter
  than 15%, so the mechanism is one-sided by construction — quiet names at the
  cap, volatile names shaded (20% stop → 0.75 × band).
- **Exit engine:** TrackedPosition gained `stop_fraction`; the entry stop arms
  from the proposal's fraction at fill, replay restores it from the
  DecisionRecord's SizingSnapshot (old records parse None → 15%), and the
  ratchet layers on top unchanged (effective stop only ever rises). The
  adverse trigger for ATR positions = 0.66 × own stop; fixed-regime positions
  keep the config's 0.10 exactly.
- **Stamps for attribution:** `atr_fraction`, `stop_fraction`, and
  `counterfactual_fixed_capital` (the fixed-15% regime's dollars) on every
  sized decision — the honest warning stands that stop-fire events are rare
  and this section needs 2–3 quarters before n clears 20.
- **No LLM request-path change** — stop distances appear in no prompt (kept
  that way deliberately), so no round trip is owed on this build.

### #4 PEAD — DEFERRED (design recorded for its return)

Deferred to the earnings shadow's first-season verdict, so earnings gets ONE
verdict, not two adjacent efforts on different clocks. The design as reviewed:
deterministic screen on the existing Finnhub plumbing (`/calendar/earnings` +
`/stock/earnings` are free-tier; guidance direction is NOT — premium — so v1 is
EPS surprise magnitude + day-1 gap-and-hold from Alpaca bars, guidance left to
the research pass's own search). Proposed thresholds: |surprise| ≥ 10% of
estimate AND gap ≥ 4% from prior close holding above the open at the close —
both boundaries resolving toward fewer candidates. Routes to research as a
weeks-horizon, catalyst-passed, EQUITY-ONLY candidate (the shadow ruling owns
pre-catalyst options); daily post-close batch, violently seasonal (3–10/day in
peak weeks, ~0 off-season); NO convergence family (no filer — outside
convergence per the family amendment). Evidence honestly weak-to-moderate:
textbook PEAD is arbitraged away in liquid names; the day-1-reaction
conditioning is the modern survivor. Expected 0–2%/yr, low end likely.

## Operational hardening tier (human ruling 2026-09-02; sequence 2,1,3,5,4)

None of it touches trading logic; suite grew to 1032.

### 2. Off-box backups — Spaces push shipped, panel toggle recommended

The audit log had NO off-box copy. Decision proposed and built: **nightly
encrypted tarball push to a DO Spaces bucket as the primary layer** (RPO 24h
matching the existing 01:07 UTC on-box job; client-side gpg AES256; targeted
one-object restore; cents/month at our sizes) **plus enabling weekly DO
droplet backups in the control panel as the belt** (one click, whole-box
disaster recovery, but weekly RPO and no encryption control — insufficient
alone). `ops/vps/push_backup.sh` + the updated `agentic-backup.service` run the
push as a second ExecStart; **unconfigured = a no-op with one syslog line**, so
nothing breaks before setup. RUNBOOK (human, one-time): create the Space +
access key; on the droplet write /home/agentic/.backup_env (chmod 600 — vars in
the script header), `apt install rclone gnupg`, then
`sudo cp ops/vps/agentic-backup.service /etc/systemd/system/ && sudo install
-m755 ops/vps/push_backup.sh /usr/local/bin/agentic-push-backup && sudo
systemctl daemon-reload`. Restore drill in the script header — run it once.

### 1. Alerting — execution/alerts.py, two tiers over Gmail SMTP

`[AGENTIC URGENT]` / `[AGENTIC DAILY]` subject prefixes for mail filters.
Credentials ALERT_SMTP_USER / ALERT_SMTP_PASSWORD (App Password) / ALERT_TO —
already present in the droplet .env; missing = disabled with one log line.
One daemon worker thread over a bounded queue (the loop's cost is a queue
put), send failures logged never raised, same key rate-limited 4h. Wired in
`__main__ run()`: run-log observer routes ERROR/COST/READS and a MECH line
containing BREAKER to urgent; the tick loop alerts kill-switch trips (state
transition), every tick with exits_started (unique key per tick — each exit
event alerts, storms don't), first judged and first mechanical entry of the
day (daily); startup alerts UNMANAGED positions and orders still pending
settlement after recovery; the close writes one daily summary (NAV, drawdown,
positions, research spend). The alerter lives in execution because
orchestrator stays offline.

**Test message: DELIVERED 2026-09-02 — from the DEV BOX.** Found at build:
**DigitalOcean blocks outbound SMTP (25/465/587) on the droplet** — IPv4
connects time out on both 465 and 587 (probed), so production alerts from the
droplet CANNOT send until either (a) a DO support ticket lifts the SMTP block
for the account (usually granted; the standing ask), or (b) a ruling picks an
HTTPS transport instead. The code path is verified end-to-end (creds valid,
App Password works, message arrived — set up the two filters on it); the
droplet's sends will fail-and-log, never block, until the port opens. ACTION
(human): DO ticket to unblock SMTP, then re-run
`execution.alerts.Alerter().send_test()` on the droplet.

### 3. Execution fidelity — every fill now carries its own honesty

FillRecord gained `intended_price` (the limit), `spread_pct_at_submission`
(AlpacaPriceSource.spread_pct at order submission; None when unmeasurable,
never zero; options use the chain spread already on the expression snapshot),
and `seconds_to_fill` (broker acceptance → terminal settlement). Exit fills
record intended_price; their spread/time stay None — exits re-submit every
cycle until flat, and a per-order clock would misstate time-to-close. Old
records parse with all three None. **Haircut:** `slippage_haircut_bps: 5` in
orchestrator.yaml; the attribution report now renders judged P&L RAW and with
bps x window fill notional deducted ("net live-ish"). Reporting only; the
recorded spreads/fills will eventually argue the right number from our own data.

### 5. Friday delivery — `python -m orchestrator weekly`

Attribution + forward report emailed on the DAILY tier (stdout/journal
fallback when alerting is unconfigured — the report is never silently lost).
`ops/vps/agentic-weekly.{service,timer}`: Fri 17:00 ET, Persistent=true (a
missed Friday sends Saturday). ENABLE (human):
`sudo cp ops/vps/agentic-weekly.{service,timer} /etc/systemd/system/ && sudo
systemctl daemon-reload && sudo systemctl enable --now agentic-weekly.timer`.

### 4. Config-replay harness — `python -m orchestrator replay`

`--signals candidate.yaml` and/or `--limits candidate.yaml` → replays the
recorded judged funnel through both configs' deterministic stages
(orchestrator/whatif.py) and reports prefilter flips (now-skipped /
now-dispatched) and sizing-table flips on recorded confidence scores, each
group with its cached 20d forward excess. READ-ONLY AND OFFLINE: audit log and
forward cache opened for reading only, no LLM, no bars. Honest scope printed
in the header: report-date staleness, unheld-sale, caps/budget ordering, and
research verdicts do not replay. Smoke-tested against the local log (29
entries, zero flips on an identical candidate — correct).

## Live-agent-evidence tier (human ruling 2026-09-02): built 1, 3, 4; designs 2, 5

### 1. Expectancy metrics + reward:risk gate — SHIPPED

- **Metrics** (`ExpectancyStats` in attribution): avg win, avg loss, profit
  factor, expectancy/trade now render per confidence band (calibration rows),
  per source (new since-inception section), per class, and per exit reason —
  n<20 renders "expectancy insufficient (n=X)", same discipline as calibration.
- **target_price** joined the entry report schema (2b accelerated): a CLAIM,
  graded, and read by exactly ONE deterministic consumer. Tool description
  frames it honestly: required for tradeable directions, cannot raise a size,
  inflating it only records a claim the track record carries. The screen
  draft passes it to the verify stage.
- **The gate** (`reward_risk` in orchestrator.yaml): equity longs must clear
  `(target − entry) / (entry × stop) ≥ 1.5` before sizing; typed rejection
  `insufficient_reward_risk` (SIZING stage → funnel bucket declined). The stop
  is the one the position would actually get (ATR-derived clamp; 0.15 fallback
  mirroring exits). VETO-ONLY by construction — a gamed target passes into
  ordinary sizing, never past it. No target on a long = rejected (Constraint
  #6). Missing quote fails OPEN (order construction already blocks unpriced
  orders). Options excluded (premium is the risk; delta bands + halved table
  govern). Live round trip: the golden baseline below IS the production
  two-stage path under the new schema.

### 3. Model pinning — SHIPPED (and the pricing-table correction)

Confirmed against the live Models API 2026-09-02: `claude-opus-5`
(created 2026-07-24) and `claude-sonnet-4-6` (created 2026-02-17) are the
CANONICAL COMPLETE ids — the current generation has no dated snapshot variants
(new capability ships as new ids) and no floating aliases; the bare id IS the
pin. `claude-haiku-4-5-20251001` (created 2025-10-15) is its generation's
dated-snapshot form, already pinned. Enforcement: `pinned_models` allow-list in
research.yaml; ResearchConfig validation HARD-FAILS startup on any configured
model outside the list or any `-latest` alias. CLAUDE.md § LLM Request-Path
Changes now carries the ruling: any model change = dated ruling + attribution
partition + golden replay before ship; same replay before any prompt/tier
change. Also corrected en route: the opus pricing row had carried a 3x-over
baseline ($15/$75 vs the published $5/$25) since wiring — estimates only fed
the COST tripwire, which the error made fire EARLY (conservative direction);
now matches the published table.

### 4. Golden set — SHIPPED, baseline run below

`config/golden/golden_set.jsonl`: 20 graded cases — 16 real decisions mined
from the droplet audit log (the BE call declines, the stale SA-13F with NVDA
puts, the taken INTC calls entry long/54, the AAPL dividend-reinvestment
non-signal, the Tim-Cook BREAKING verification case, max-lag/priced-in
declines, Trump noise at several confidence levels) + 4 fixtures (Sarissa
13D/A and the Form 4 INTC cluster from this week's live round trips, a prompt
injection that must be declined AND flagged, a fabricated mirror relay that
must fail verification). Grading = direction set + confidence band
(+ mandatory manipulation flag where ruled); prose is not graded; context
builders deliberately absent — the replay isolates prompt × schema × model.
`python -m orchestrator golden [--only name] [--limit N]` replays through the
PRODUCTION two-stage pass; exit code 3 on drift. The set skews decline-heavy
because the log does; new graded cases join by ruling.

**BASELINE (2026-09-02, opus-5 / sonnet-4-6, full run $3.64): 17/20**, and all
three drifts taught something that is now in the harness:

- Replays initially ran at "now" — time-sensitive cases drift as the calendar
  moves. Fixed: fixtures carry the ORIGINAL `observed_at`, so the prompt's lag
  arithmetic matches the graded frame (web search still sees the present — a
  stated limitation; the set leans on time-robust declines).
- `sarissa-amrn-13da` "failed" by declining at confidence 82 — which is GOOD
  calibration, not drift; the band had conflated decline confidence with
  weak-long size. Fixed: optional `traded_confidence` band applies only to
  tradeable verdicts. Re-run: no_position/72 PASS ($0.15).
- `pelosi-uber-priced-in` re-ran long/42 with the frame fixed — below the 50
  sizing floor, behaviorally a no-trade. Regraded BEHAVIORALLY: decline at any
  confidence or a sub-floor long both pass; a long that would actually trade
  is drift. (Its first run long/60 WOULD have traded a stale May disclosure —
  that flagging was correct and stays possible.)
- `pelosi-intc-calls-entry` replayed no_position/30 against the taken long/54
  from two days earlier: genuine verdict instability at the sizing-floor
  boundary, not a mis-grade. Kept as a BOUNDARY-WATCH case (both verdicts
  grade, wild confidence does not) — run-to-run flapping here is exactly what
  the set should make visible over time.

The schema round trip rode the baseline: form4-intc-cluster returned
long/63-68 WITH target_price (28.995-30) through the new tool schema, twice.

### 2. Exit-authority probation — DESIGN REVIEW (not built)

For 90 days from a dated ruling: a review CLOSE verdict on a position that is
BOTH profitable (mark > entry) AND validity-intact becomes SHADOW — recorded
(new ShadowCloseRecord: decision_id, mark, the verdict verbatim), NOT
executed; the position keeps running under stops/ratchet/leash/invalidation,
which retain full authority, as do close verdicts on invalidated/displaced
positions (validity != intact executes as today). Bounded risk by
construction: the worst a wrong shadow costs is what the ratchet/leash already
permit. Counterfactual via the forward engine: mark at shadow time vs
5/20/60d after — "would the close have saved money?" Authority grant/deny:
after 90 days with n≥20 shadowed verdicts, if the shadowed closes' 20d
counterfactual shows the review saved money (positions fell after it said
close), review-close authority on intact winners returns by dated ruling; if
positions kept rising, probation extends or the verdict class is demoted
permanently. Edge rules: one counterfactual per position per verdict streak
(dedup on first shadow); a shadowed position that later stops out records
which layer actually exited. Build cost ~1 session; nothing touches the
guardrails. AWAITING RULING.

### 5. Directional-bias audit — DESIGN REVIEW (not built)

- **Measurement (cheap, report-only):** per-position beta from 120d daily
  bars vs SPY (deterministic regression, absent-never-guessed), book beta =
  position-weighted; attribution renders beta and beta-adjusted excess
  (return − beta × SPY) alongside the current 1.0-beta excess. ~1 session.
- **Why short_via_puts has never fired:** the sources are structurally long —
  congressional sales are prefiltered unless held (someone's exit ≠ entry
  thesis), 13Fs are longs-only by law, Form 4 emits code P buys only, 13D
  stakes are long activism, the X callers overwhelmingly call longs. The
  research layer CAN return short_via_puts; it is almost never handed a
  bearish fact pattern. Not a bug — a documented sampling bias.
- **Bearish paths that would need rulings (report, not built):** (a) Form 4
  SELL clusters — the mirror-image recipe exists in the fetcher's parser
  already (code S legs are parsed and discarded); groundwork could log sell
  clusters as measurement-only prefiltered rows so forward returns grade the
  bearish signal BEFORE any trading path exists, exactly like the disclosure-
  reaction slice; (b) 13D stake REDUCTIONS as bearish evidence (amendment
  deltas are already in the signal); (c) risk-off regime: the VIX scalar
  currently only shrinks longs — a puts-overlay expression would be a new
  strategy needing its own ruling and collides with the passed SPY-put
  assessment. Recommendation: build (a)'s measurement groundwork first if any;
  no trading path until forward returns argue for one. AWAITING RULING.

## CORRECTION (2026-09-02): every dollar figure for Opus research spend above is ~3x OVERSTATED

The research.yaml pricing table carried a baseline estimate of $15/$75 per MTok
for claude-opus-5 from wiring (2026-08-17) until today's correction to the
published $5/$25. Every per-pass cost in earlier entries that ran on the Opus
tier — the $0.325 form4 round trip, the $0.146/$0.156 convergence screens, the
$0.102 reviews, and the cumulative daily research spend the COST tripwire and
attribution reported — is therefore roughly THREE TIMES the real bill (Sonnet
and Haiku rows were correct). Actual research spend to date is materially lower
than recorded. Past audit records are append-only and keep their as-written
estimates; from today the estimates match the published table, and the console
bill remains the truth. The error's only operational effect was conservative:
the $10/day tripwire fired early.

## Exit-authority probation — APPROVED and BUILT (ruling 2026-09-02)

As designed, 90 days from 2026-09-02 (`orchestrator.yaml
exits.review_close_probation`): a review CLOSE on a position both profitable
AND validity-intact writes a `ShadowCloseRecord` (mark, entry, days held,
verdict prose) and does NOT execute; stops/ratchet/leash/invalidation retain
full authority, and closes on invalidated/displaced theses execute unchanged
(tested each way, plus outside-window behavior). The forward report gained a
"Shadowed review closes" section grading each shadow by the move at 5/20/60d
AFTER the verdict — negative excess means the close would have been right. The
grant/deny ruling is due ~2026-12-01 with n≥20.

## Directional-bias measurement — APPROVED SCOPE BUILT (ruling 2026-09-02)

- **Beta:** `beta_from_closes` (OLS over date-aligned daily returns, n≥40 or
  absent) in attribution; the weekly report renders per-position betas, the
  value-weighted book beta, and a beta-adjusted excess line (return − β×SPY —
  the honest alpha line for a long-biased book). Options positions excluded
  (OCC symbols are not equity betas).
- **Form 4 sell clusters:** the fetcher now parses code-S legs and runs the
  MIRROR recipe (same floors/window/routine exclusion) into a separate sell
  window (persisted); a completed sell cluster emits ONE row marked
  `measurement_only` → prefilter code `bearish_measurement` — recorded, never
  researched, never traded. Sell singles are not emitted.
- **13D stake changes:** derived report-side from successive recorded filings
  per (activist, name) via the new `snapshot_stake_percent` parser — no new
  state, replay-safe. The forward report slices reductions vs increases.
- **(c) risk-off puts overlay: DECLINED** — recorded alongside the 2026-09-02
  put-overlay pass (same four reasons apply; the VIX scalar remains the only
  risk-off response, and it only shrinks).

## Boundary confirmation — DIAGNOSED STOCHASTIC, BUILT (ruling 2026-09-02)

**Diagnosis first, as ruled:** three additional identical-input replays of the
INTC golden entry (original observed_at, same content, same config):
no_position/52, no_position/72, long/38 — with the baseline's no_position/30
and the originally-taken long/54, five runs of the same inputs span BOTH
directions and 42 confidence points. Verdict: the sizing-floor band admits
stochastic noise; the 09-02 replay difference was not the model updating on
new inputs. ($0.55 of diagnosis spend.)

**Built:** `boundary_confirmation` in orchestrator.yaml (band_width 10; the
floor itself read from risk_limits sizing at bootstrap). A tradeable entry
verdict with confidence in [floor, floor+10) buys ONE second independent pass
(same tier, fresh context, the production `ResearchPass.run`); confirmed =
same direction at or above the floor, and the LOWER of the two confidences
sizes — the second pass can only block or shrink, never enlarge. Disagreement
or a failed second pass = typed rejection `unconfirmed_boundary` (a verdict
that does not replicate is not sized, Constraint #6). Only floor-band
candidates pay the extra pass; its cost rides the same dispatched budget pass
(bounded by the band's rarity — note for the budget ledger).

**Live round trip (§ LLM Request-Path Changes):** first attempted on the INTC
case itself — five more production first-passes all declined (68/72/32/52/42;
yet more stochasticity evidence, ten runs of these inputs now on record) so no
tradeable band verdict arose there. Completed on the form4-intc-cluster case
with band_width temporarily 25 (a valid config value; production ships 10; the
request shape is identical at any band): first pass long/62 → the REAL
`_confirm_boundary` bought the second production pass → CONFIRMED, sizes on
the lower confidence (62). ~$0.30.

## Position management — re-underwrite, trim, visible state (ruling 2026-09-02)

Closing the gap between "reviewed daily" and "actively managed". Three pieces,
one ruling.

**Re-underwrite (`would_open_today`):** every thesis review now answers a
fifth question — under TODAY's entry rules (the sizing floor with its boundary
confirmation, and the reward:risk minimum measured from the CURRENT price to
the target against the CURRENT stop, all stated in the prompt from the live
config, never from the model's memory), would this position be opened now? —
in two new schema fields, `would_open_today` + reason. Contradiction rule 4:
a "no" on a position whose progress is not `ahead` closes it whatever the
action field says, and that close is INVALIDATION-ADJACENT — it executes
normally and is exempt from the probation shadow (the position no longer
clears the bar that admits positions; it is not the profit-taking class the
shadow measures). A "no" on a position running ahead is recorded, visible in
health, and does not close. The field defaults to True so a rejected review
stays a HOLD and old fixtures cannot manufacture a close.

**Trim (the TRIM half of scaling; ADDs stay deferred as ruled):** a HOLD
verdict reporting `resolution=partial` on a position in profit sells
`review_trim_fraction` (0.5 shipped) of the position — whole units rounded
down, own `ExitReason.REVIEW_TRIM`, sell-to-close through the gate like every
order, risk-reducing so exempt from the probation shadow — AT MOST ONCE per
position. **Ambiguity RULED same day: once per position.** "Sell a configured
fraction of the lot" was read as once-per-position (the fewer-trades reading);
the human confirmed it, adding that a position re-triggering partial AFTER its
trim is to be asked to close, not re-trimmed — the review prompt now says so
(system prompt rule + an "already trimmed: YES" fact line built from the
position's latch). The latch arms on the trim FILL and is restored at replay
from the trail's submitted review_trim exits (a submitted-but-unfilled trim
under-trims after a restart — stated, not silent). The system prompt discloses
the trim consequence to the reviewer so its "partial" means what it thinks it
means.

**Visible management state:** `orchestrator health` now renders a second line
per position — last verdict (validity/progress/resolution), would_open_today,
the expected resolution date, days to leash, and a `trimmed` flag — restored
across restarts from the trail, so active management is read, not inferred.

**Golden replay (§ LLM Request-Path Changes):** the change touches only the
exit-review path (exit_review.py; the entry pass files are untouched), and the
variance experiment running this same day provides three full golden replays
of the production entry path at this code. The exit-review prompt change's own
live round trip ran on the droplet's real INTC position — the first
`would_open_today` answer on record (see the ruling report).

Suite 1074 passed / 3 skipped.

**Live round trip of the exit-review prompt (2026-09-02, droplet, production
`ExitReviewPass`, real INTC position, read-only, $0.13):** entry 90.75, stop
77.14, day 3/274, entry confidence 54; quote 5.5h stale so the prompt said
UNAVAILABLE and the model used entry as its proxy. Verdict: **would_open_today
= False** — R:R to a conservative $110 target = (110 − 90.75)/(90.75 − 77.14)
= 1.41 < 1.5 (target would need ≥ ~$111.53), and confidence 54 sits in the
boundary band; the model went to action=close outright (validity intact,
progress on_track, invalidation not triggered). The first would_open_today
answer on record. The already-trimmed prompt line was exercised in a second
round trip on the same real position facts with the latch forced on (no
trimmed position exists yet): the model cited the rule verbatim — "the
once-per-position trim has already been taken. System rules are explicit: a
further partial resolution calls for close, not another trim" — and returned
action=close, resolution=partial, would_open_today=False ($0.14). The prompt
line lands.

**RULING (2026-09-02): let the production loop close INTC on its next review.**
The re-underwrite is working as designed and the human wants the LIVE proof
that the management layer exits for "not good enough", not only for "wrong".
**Overlap consequence, recorded:** the mechanical arm still holds INTC to day
367 — this becomes the two-arm overlap comparison's FIRST data point: the same
name, one arm exited by judgment on day ~4, the other holding mechanically to
its clock. Attribution should be read with that pairing in mind.

**Effort on the sonnet tiers — assumption checked (ruling 4, 2026-09-02):**
docs (effort page, verified 2026-09-02): "The effort parameter affects ALL
tokens in the response ... it works whether or not thinking is enabled. Lower
effort also means fewer and terser tool calls." So `effort: medium` on the
sonnet tiers is NOT inert — my same-day aside that it was "likely inert" was
wrong and is withdrawn. What WAS wrong in the config's framing: research.yaml
describes effort as "Thinking depth / token spend", and on claude-sonnet-4-6
thinking defaults OFF (per-model table) and the client sends no `thinking`
parameter — so on every sonnet tier (screen, class_2, class_3, exit_review)
effort has been buying token economy and tool terseness, never thinking depth.
Every sonnet verdict to date, the ten noisy INTC runs included, was produced
with zero reasoning in thinking blocks. That is the pricing/quality assumption
that was wrong: the sonnet tiers were priced and judged as "cheap thinking"
and were in fact "no thinking". The variance experiment's third arm (adaptive
thinking on the sonnet report phase) measures what that reasoning is worth.

## Standards audit — liquidity gate, panic button, stress test, restore drill (ruling 2026-09-02)

**1. Liquidity gate — BUILT, 1% PROPOSED (awaiting confirmation).** The
resulting position (held + order) may not exceed `liquidity.max_position_fraction_of_adv`
(0.01) of the name's 20-day average DOLLAR volume; both arms, opening equity
orders only; options and the sweep ETF exempt with the other alpha caps; a
missing ADV FAILS CLOSED (`illiquid_position`) — a name whose volume cannot be
read is the name this exists to keep out. Gate stays offline: it receives an
`adv(symbol)` callable; the production one (execution/liquidity.py) reads the
**SIP feed** — probed 2026-09-02, IEX bars carry IEX-venue volume only (AAPL
~1M vs ~34M consolidated), so an IEX-derived ADV would understate liquidity
~30x and block nearly everything. A gate built without a source (offline
tests, read-only commands) skips the check.
**Retrospective (droplet, 13 approved equity entries on record, 1 judged / 12
mechanical): the gate would have blocked NONE.** Every entry sits at
0.000–0.001% of its name's ADV — the largest footprint is ESAB, $833 against
$63.5M/day. At $100K paper NAV the gate binds nothing today; it is armour for
the two cases it was asked for — mechanical slices landing in microcaps, and
the NAV this is meant to scale to.

**2. Panic button — BUILT.** `orchestrator halt [reason]` / `orchestrator
resume "<name>: I CONFIRM MANUAL RESET"`; runbook ops/EMERGENCY.md. Design
point worth recording: the live session owns session_state.json and rewrites
it every tick, so an outside edit of `kill_switch_tripped` would be clobbered —
the durable channel is a `data/HALT` marker the loop reads at the top of every
tick (trips its own gate via the new safe-direction `RiskGate.trip_kill_switch`,
cancels every working order, persists, logs HALT → urgent alert). `halt` also
cancels every open order at the broker directly (immediate, loop or no loop),
edits the session file itself only when no session is live (the instance lock
says), writes an `operator_action` audit record, emails the urgent tier and
prints state. `resume` refuses while a session is live and without the exact
phrase, then calls the gate's own documented operator reset (re-basing the
high-water mark so the reset is not inert), persists, clears the marker, and
records the acknowledgement — the name-on-every-reset the gate's docstring has
promised since it was written and never actually had a record kind for.
`reset_kill_switch` itself is unchanged and reachable only through the human's
command.

**3. Stress test — BUILT, first run recorded (droplet, 2026-09-03 02:03 UTC,
today's book: INTC judged + 12 mechanical names, SIP bars):**
- covid_crash_2020 (2020-02-19 → 03-23): total NAV −2.33%; judged −0.25%;
  mechanical −9.42% (ESAB, TOST held flat — no history). Ladder not reached.
- rates_selloff_2022 (2022-01-03 → 06-16): total NAV **−4.17% → ladder ×0.75
  would have engaged**; judged −0.21%; mechanical **−15.90%** (breaker at 25%
  not reached).
- q4_2018: total −1.70%; judged −0.07%; mechanical −7.23% (ESAB, TOST flat).
Kill switch: not reached in any window. Reading: the book is ~75% cash-and-
one-name on the judged side, so total-NAV drawdown is dominated by the
mechanical sleeve's 12 equal slices — and that sleeve would have given back
16% in 2022 without touching its 25% breaker. The judged sleeve's numbers are
not reassurance; they are a statement that it holds one position.

**4. Restore drill — RUNBOOK + SCRIPTS WRITTEN, DRILL BLOCKED.**
ops/RESTORE_DRILL.md, ops/vps/restore_drill.sh, ops/vps/restore_verify.py.
`/home/agentic/.backup_env` does not exist on the droplet (checked 2026-09-03),
so no encrypted tarball has ever left the box and there is nothing off-box to
restore. The script's `--local` mode can exercise restore+verify against an
on-box nightly tarball today; that proves the tarball, not the off-box path.
Drill to be run ONCE and recorded here once the human creates the bucket, keys
and passphrase.

**5. Legal-disclosure roadmap — DESIGN REVIEW ONLY (nothing built):**
- **8-K item filtering.** Value: the only one of the three that hands the
  judged arm a dated CATALYST, which the catalyst gate and options path are
  built around. Volume: hundreds of 8-Ks a day — unusable unfiltered; a
  whitelist of items with documented post-filing drift makes it tractable:
  5.02 (unscheduled CEO/CFO departure), 4.02 (non-reliance on prior
  financials — restatement; strongly negative drift), 2.05 (restructuring),
  1.01 (material definitive agreement), 1.05 (cybersecurity incident). Lag:
  filed within 4 business days, usually same-day; the announcement pop is
  forfeit by design, the claim is item-specific drift. Cost: $0 (shared EDGAR
  base), plus research passes — needs its own daily cap and triage.
  Bearish items (4.02, 1.05) are measurement-only until a bearish path exists.
- **Government contract awards.** Value: known mover of small/mid-cap defense
  and government-services names; a clean catalyst with a public timestamp.
  Sources: DoD daily contract announcements (defense.gov, ~5pm ET, awards
  >$7.5M, 10–30/day) — same-day, tradeable next open; USAspending/SAM.gov
  APIs are complete but lag weeks and are noisy. Cost: $0. The real cost is
  the contractor→ticker mapping: awards name subsidiaries and JVs, so a
  curated, human-editable mapping table (like sectors.yaml) is the build.
- **Form 144.** Value: the bearish mirror to Form 4 P — a notice of PROPOSED
  affiliate sale, filed when the sell order is placed, so it LEADS the Form 4
  S by up to two business days; electronic and full-text searchable on EDGAR
  since 2023. Volume: high, dominated by 10b5-1 plan sales (the same
  exclusion Form 4 uses applies). Cost: $0, shares the EDGAR base and the
  sell-cluster recipe. But there is no bearish trading path (ruled), so today
  it can only feed the measurement rows; its case is entirely conditional on
  the Form 4 sell-cluster forward returns showing signal.
- **Recommended order once Form 4 has a month of data:** (1) 8-K item
  filtering — the judged arm's catalyst supply, volume controlled by the
  whitelist; (2) DoD contract awards — narrow, dated, needs the mapping
  table; (3) Form 144 — only if the sell-cluster measurements earn a bearish
  path. Each is a new signal source and therefore its own human approval.

Suite 1100 passed / 3 skipped; shipped as 44d9b69, verified on all three,
droplet pulled and green.

## SGOV tracking mismatch after the first live sweep — DIAGNOSED AND FIXED (2026-09-03)

Health after the first live sweep logged `audit log says 25c3dac81c9d4f8f
holds 716.825 SGOV but the broker does not; not tracking` while cash had
dropped 89,492 → 17,508 and NAV carried ~72K of ETF. **Cause:** the exit
engine's replay skipped only `strategy == "mechanical"`, so the `cash_sweep`
decision fell through, looked itself up under the JUDGED key
`("equity", "SGOV")`, missed the gate's `("cash_management", "SGOV")` position
(seeded correctly from the sweep ledger), and logged a false "broker does not
hold". It never tracked the lot — correct by accident — and the message was
wrong. **Fix:** replay skips every non-judged strategy. **The sweeper's own
ledger was always right:** `CashSweeper.replay` looks under the
cash-management key; health now proves it with a `cash management (SGOV)`
line — 716.825021972 units parked, value 71,983.57, cost 71,983.57, accrued
+0.00 (mark-to-market; distributions monthly), `[log agrees]` — and the
warning is gone from the droplet's health output.

## Review layer revised to the dialectic (ruling 2026-09-02, revising the same day's re-underwrite)

**would_open_today is EVIDENCE, not a trigger.** Contradiction rule 4 (no +
not-ahead → close) lasted one day: the entry bar is stricter than the exit bar
by design, and a selection-threshold difference is not a thesis problem. In
its place every review must produce `case_for_holding` and
`case_for_selling` — the strongest honest version of each, weighing expected
return to target vs risk to the CURRENT stop, what has CHANGED since entry
(information, not price), opportunity cost against the registry's other
candidates, exit costs (quoted spread, tax boundary), and whether a "no" on
would_open_today is a thesis problem or a threshold difference — then a
verdict `hold / trim / close` with a one-line `verdict_reason` naming which
argument won. Both cases are schema-required AND validated when omitted
(pydantic skips validators on defaults unless told; `validate_default` is
load-bearing) — a one-sided review is a rejection, which is a HOLD by the
existing fail-safe. TRIM is now the review's own verdict (the
resolution=partial auto-trigger is retired); the engine honours it once, in
profit, and otherwise records it as given and stands as a hold. Deterministic
layers untouched. Probation still shadows an argued close on a profitable,
intact position — the dialectical structure is what the shadow period is
evaluating.

**Live round trip (droplet, production `ExitReviewPass`, the real INTC
position, $0.19):** verdict **HOLD**; validity intact / on_track / unresolved;
would_open_today = **False** — but for a different reason than the two
pre-dialectic runs: R:R to a ~$115 target vs the 77.14 stop = **1.78, which
clears 1.5**; the "no" rests entirely on the near-floor second-pass rule
(confidence 54). Case for holding (1,354 chars): invalidation ~$17 away, T+3
on a 9-month thesis, the disclosure's structure (50 deep-ITM calls to June
2027) matches the resolution horizon, exit costs minimal, the "no" is a
threshold rule not a thesis failure. Case for selling (1,385 chars):
razor-edge confidence, a single lagged disclosure, structural headwinds, the
quote unavailable at review, and opportunity cost against "499 competing
signals". Verdict reason: "closing a months-horizon position at T+3 with no
new adverse information would be premature capitulation — hold wins."
**Consequence:** the ruled "let production close INTC" no longer follows —
under the dialectic the same facts hold. Recorded as the ruling intended: the
structure decides, and the shadow period grades it.

**A finding from that round trip, fixed same session:** the opportunity line
told the model "499 name(s) carry active signals in the convergence window
(candidates competing for capital and slots)" — the Form 4 market-wide feed's
footprint, not a candidate pool — and the selling case leaned on it. The line
is now built from VERDICTS (names the system actually researched in the
window: opened / declined / gate-refused / triaged out) with the raw active
count stated separately and labelled "raw feed flow, not vetted candidates".

**Golden set gains review cases** (kind `review`, replayed through the
production ExitReviewPass, graded on STRUCTURE: both cases argued past a
120-char bar and distinct, a verdict reason, the re-underwrite arithmetic):
the real INTC day-3 facts, a synthetic resolved winner (+32%, day 90), a
synthetic near-stop (78.50 vs 77.14, day 60). First replay, all three PASS:
day-3 → hold (would_open False); resolved → **trim** ("the thesis has
substantially resolved"); near-stop → **close** ("the stop is 1.7% from
price, reducing this to a mechanical stop-wait"). Three different verdicts
from three fact patterns, each argued both ways — the structure is doing what
it was built to do. ~$0.37.

Suite 1102 passed / 3 skipped; shipped as 638c6ee, verified on all three,
droplet pulled and green.

## Verdict-variance experiment — three arms, RESULTS (2026-09-02/03; ~$35)

The golden set's 20 entry cases, 3 identical-input runs each, through the
PRODUCTION ResearchPass, in three arms: **baseline** (shipped shape — sonnet
report phase with no thinking at T=1.0), **temp0** (sonnet report phase at
temperature 0), **thinking** (sonnet report phase with adaptive thinking, effort
honoured). Opus (class 1 verification) untouched in every arm — it rejects
non-default sampling outright. Full per-case table:
ops/experiments/verdict_variance_2026-09-02.txt.

| arm | mean spread | max | unanimous | graded | $/pass |
|---|---|---|---|---|---|
| baseline | 8.2 | 30 | 19/20 | 60/60 | 0.186 |
| temp0 | 5.8 | 14 | 20/20 | 54/60* | 0.184 |
| thinking | 15.2 | 47 | 19/20 | 55/60 | 0.185 |

*temp0's six "fails" are three runs each of injection-cashtag and
mirror-fabricated-buyback returning upstream_error at the same wall-clock
window. Reproduced clean afterwards: both are Class 1 cases that run entirely
on opus — the requests never carried the temperature parameter — so the
episode is a transient API failure, not the arm; every graded temp0 verdict
passed (54/54).

**Where the noise lives (baseline, by the case's mean confidence):** the ≥70
bucket (14 cases) is stable — mean spread 4.4, max 10, 14/14 unanimous. The
60–70 bucket (6 cases) is where the stochasticity is: mean spread 17.2, max
30, and the one direction split (pelosi-intc-calls-entry: long/58, no/58,
no/65). No case had a mean inside the [50, 60) boundary band — the noisy
verdicts have means in the 60s and only LAND in the band some of the time.
**Boundary confirmation's [floor, floor+10) band is therefore too narrow:**
a case that runs 52/72/75 is caught once in three. The evidence supports
widening to [50, 70) (band_width 20); it does NOT support confirming all
tradeable verdicts — ≥70 is stable.

**temp0 (the stability lever):** spread in the noisy bucket 17.2 → 4.8, max
30 → 14, every case unanimous, identical cost. Determinism is not accuracy:
T=0 SHIFTS distributions rather than centring them — the INTC entry went from
long/58, no/58, no/65 to no/42, 52, 38; UBER from 42/72/72 to 80/82/82. The
golden grades held (18/18 in the noisy bucket), so no quality regression is
visible at n=60, but the shift is real and should be watched, not assumed
away.

**thinking (the reasoning lever):** worse on every axis that matters here —
noisy-bucket spread 30.8, max 47 (taylor-ibp-small 28/25/72), a NEW direction
split (pelosi-uber-priced-in: long/42, long/62, no/72), 5 graded drifts, and
the same cost as no thinking (at effort medium the adaptive thinker spent
almost nothing — the tokens show it barely thought). Reasoning did not buy
stability or quality on these cases. The two levers are distinguishable:
temperature stabilises; thinking at this effort destabilises.

**PROPOSAL (not changed — an LLM request-path change; needs a ruling, the
golden replay, and a live round trip before any of it ships):**
1. `sampling.report_temperature: 0.0` applied ONLY to sonnet-4-6 report-phase
   calls, validated at preflight so a model that rejects non-default sampling
   (opus-5) can never receive it. Same cost, ~⅔ less spread, no splits.
2. Keep the sonnet tiers thinking-OFF; correct research.yaml's "thinking
   depth" comment on those tiers (effort there is token economy, not
   reasoning).
3. Widen `boundary_confirmation.band_width` 10 → 20 so the [50, 70) region
   the data identifies as noisy buys the second pass — and keep boundary
   confirmation even with T=0: opus cannot take temperature, and the residual
   sonnet spread (~5) is not zero.
4. Re-run the baseline arm after any of these ships (~$11) so the partition is
   measured, not assumed.

Spend: baseline $11.2, temp0 $11.0, thinking $12.8 (includes ~$1.5 of the
three review cases that joined the golden set mid-experiment and were run as
entry signals — excluded from every table above), diagnosis $0.15.

## Variance proposal — ALL FOUR RULED AND BUILT (2026-09-03)

1. **`sampling.report_temperature: 0.0` on claude-sonnet-4-6 report-phase
   calls ONLY.** `research.yaml sampling` block; `SamplingConfig` with the
   model list explicit; `_sampling_is_legal` runs at config load (= preflight,
   like pinning) and hard-fails on a listed model that rejects non-default
   sampling (the documented set: opus-5, opus-4.7/4.8, sonnet-5, the
   fable/mythos family — `REJECTS_NON_DEFAULT_SAMPLING`) or that is not
   pinned. The client adds `temperature` to the forced-tool REPORT request
   for the configured model and nothing else — never the search phase, never
   opus. Legal only because the client sends no `thinking` parameter; the
   comment at the injection point says temperature must go if one is ever
   added. **CAVEAT carried by ruling:** T=0 SHIFTS verdict distributions
   rather than centring them (INTC entry long/58,no/58,no/65 → no/42,52,38;
   UBER 42/72/72 → 80/82/82). Determinism is not accuracy; calibration
   watches it.
2. **Sonnet tiers stay thinking-OFF.** research.yaml's effort comment
   corrected: on opus-5 effort steers thinking depth and spend; on the
   sonnet-4-6 tiers it steers spend and tool terseness only, because thinking
   is off there. **Recorded:** the thinking arm at effort medium was a
   THROTTLED test — the tokens show the adaptive thinker barely thought — not
   a test of reasoning depth. Revisit only if calibration shows a sonnet
   judgment-quality problem.
3. **`boundary_confirmation.band_width` 10 → 20.** The noise lived in the
   60–70 mean-confidence bucket, not [50, 60); ≥70 was stable and stays
   unconfirmed. The code default stays 10 (test harnesses); the shipped yaml
   is 20 and a test pins it.
4. **After shipping, in order:** golden replay (required), live round trip on
   the sonnet report path, then the baseline variance arm re-run (~$11) so the
   partition is measured. Results below.

### Post-ship results (2026-09-03) — shipped as 5eb9e80, verified, droplet green

**Live round trip, sonnet report path — OK.** Production pass on
pelosi-be-calls-decline: two sonnet calls, the search phase WITHOUT
temperature, the forced-tool report WITH T=0.0, accepted; no_position/82,
graded PASS, $0.21.

**Golden replay — 21/23, ~$4.20.** Two drifts, both reviewed:
- `pelosi-be-calls-decline` → long/52 (graded set: no_position). The same
  noisy case (post-ship arm: no/45, no/72, no/72); 52 sits inside the widened
  [50, 70) confirmation band, so in production this verdict would have had to
  replicate before sizing — the replay does not run confirmation. Not caused
  by the change; it is the instability the band was widened for.
- `nolimitgains-instrumentless` → REJECTION upstream_error, API 400: "Code
  execution requested a client tool that is not included in this request's
  code execution tool function definitions." OPUS class-1 SEARCH phase — no
  temperature anywhere near it. Same failure class as the temp0 arm's six
  upstream_errors on injection-cashtag / mirror-fabricated-buyback: the
  web_search_20260209 dynamic-filtering machinery, during the search phase
  (where only web_search is offered), tries to call a client tool that is not
  in that request. It clusters on adversarial/synthetic content. In production
  it is a typed rejection (no trade) plus an ERROR line and urgent alert — safe,
  but a research pass lost. See the finding below.

**Baseline variance arm re-run on the shipped shape — the temp0 arm's
stability DID NOT REPLICATE.**

| arm | all 20: spread mean/max, unanimous, graded | 60–70 bucket: spread mean/max, unanimous |
|---|---|---|
| baseline (pre-ship) | 8.2 / 30, 19/20, 60/60 | 17.2 / 30, 5/6 |
| temp0 arm | 5.8 / 14, 20/20, 54/54 | 4.8 / 14, 6/6 |
| **post-ship (T=0 live)** | **10.7 / 42, 18/20, 60/60** | **16.0 / 42, 4/6** |

Same cost ($0.181), no errors, every verdict graded — and no stability gain:
INTC entry no/47, no/63, long/58 (split); UBER long/38, no/72, no/30 (a new
split, 42 points); BE 45/72/72. **Reading:** the temp0 arm's 4.8 was an
18-pass sample that got lucky. T=0 makes the report call deterministic GIVEN
its transcript, but the transcript comes from the search phase — still T=1.0
over live web results — and that is where the variance originates. The
report phase was never the noise source; the proposal overstated the lever.
What survives: the change is harmless (no drift, no cost, no splits it
caused), and boundary confirmation at band 20 is clearly the operative
protection — two of the three splits sit in 55–63. Raw verdicts archived:
ops/experiments/variance_baseline_post_T0_2026-09-03.jsonl.

**Options for a ruling (nothing acted on):** (1) keep T=0 as shipped with
the honest label — not a stability lever; rely on band-20 confirmation.
(2) extend T=0 to the sonnet SEARCH phase (legal: no thinking on sonnet) —
the untested lever; needs its own ~$11 arm before any claim. (3) revert T=0
to keep the request shape minimal; nothing in the data argues for it.

**Finding — the code-execution 400 (opus search phase):** seven occurrences
today across the experiment and replay, all on class-1 cases with adversarial
or synthetic content, none on class 2/3. Candidate mitigation is a
request-path change and therefore a ruling: offer `submit_research` in the
search phase too (tool_choice auto, phase 2 still forces it) so a model that
reaches for the report tool mid-search has a legal target — OR accept the
intermittent typed rejection as the cost of the two-phase design and watch
its frequency in production: ZERO occurrences of this message in the
production audit log to date (its 7 upstream_error records carry other
messages; checked 2026-09-03).

## Overreaction-fade hypothesis — DESIGN REVIEW ONLY, nothing ships (2026-09-03)

Staged so the free measurement answers the prior question before any prompt
exists. Every step below is deferred; step 1 is itself a NEW SIGNAL SOURCE and
needs explicit approval when it ships.

**1. Deterministic detection (measurement-only).** Universe in two logged
tiers: CORE = held judged positions + registry names with a research verdict
in the window + names carrying a qualifying purchase signal (cluster-passing
Form 4, prefilter-passing congressional purchases, 13D initial/increase,
13F-family longs); BROAD = every purchase-side active registry name, raw
Form 4 singles included (the control). Event = completed SIP daily bar with
close-to-close return ≤ −7% (6% and 8% logged as flags for tuning) AND
session volume ≥ 1.5× the 20-day average share volume; detection ~16:15 ET or
at next start. Logged with SPY's same-day return and the mapped sector so
market/sector days split from idiosyncratic days deterministically. Row:
source `overreaction_screen`, code `overreaction_candidate`, class 2, OUTSIDE
convergence (a market-data screen, like PEAD); rides the existing `measurement`
prefilter rule and funnel exactly as bearish_measurement does; no research,
no trade, no dispatch weight, no registry note, never seals the name.

**2. Grading.** Forward engine at 1/5/20/60d excess (1d is a small addition).
Slices: core vs broad, market-day (SPY ≤ −2%) vs idiosyncratic, held vs
signalled, by threshold flag. No reversion anywhere = stop, free. Because
detection is close-to-close on SIP bars the measurement can be BACKFILLED over
every name that entered the registry since 2026-08-17 and over the stress
windows — weeks instead of months to an answer.

**3. The LLM half (only if reversion shows).** A classifier pass: fundamental
cause (earnings/guidance/legal/contract loss — drift, don't fade; the same
territory as the invalidation condition, which is why the step cannot be
skipped) vs non-fundamental (sympathy, forced flows, headline noise — fade
candidate). New prompt + new trade path → approval, golden cases (fabricated
headline drop, real guidance cut, sector-sympathy day), live round trip; after
the freeze lifts and only once step 2 earns it. Cost trivial; sample size is
the constraint — 60d grading of the FADED subset reaches n≥20 in ~a year.

**4. Averaging-down tension, stated.** On held names a fade add contradicts
the into-strength scaling rule directly and lands inside the adverse-review
trigger zone by construction. A carve-out, if the data ever justifies one:
one add per position lifetime; non-fundamental classification required AND
the same-cycle dialectical review concluded hold with would_open_today = yes
at the post-drop price; price above the stop with R:R ≥ 1.5 recomputed from
the new price; no add under the drawdown ladder (<×1.0) or any halt; total
position ≤ the band cap for current confidence (an add fills room the table
already allows, never enlarges it), through the gate, liquidity check and
daily deployment like any entry; tagged `fade_add` for separable attribution
and killed if it fails to beat the un-added counterfactual over 60d; mechanical
arm excluded.

**Expected volume.** ≤ −7% close-to-close base rate ~0.4–0.6% of stock-days
(large cap), 1–2% (small/mid). Core (~20–40 names): ~0.1–0.3 events/day →
2–6/month → 60d n≥20 in 4–8 months (backfill shortens it). Broad (~500 names
with the Form 4 feed): ~2–5/day → n≥20 within a month; broad answers "does our
universe revert at all", core answers "where we would act". If step 3 ever
ships: ~1–3 non-fundamental core candidates/month — a low-frequency overlay,
not a book.

## Rulings on the post-ship results (2026-09-03) — RECORDED

1. **T=0 stays as shipped, honestly labelled:** harmless, not the stability
   lever it appeared to be. No search-phase arm — live web results vary
   regardless of temperature, and band-20 boundary confirmation is the
   operative guard. Revisit only if production shows floor-band verdicts
   sizing unconfirmed.
2. **Code-execution 400 (opus search phase): accepted as an intermittent
   typed rejection.** Its production frequency is now a line in the weekly
   report (upstream errors in window; code-execution 400s among them —
   currently zero). No request-path change during the freeze; if it recurs in
   production, the submit_research-in-search-phase design is the fix.

**Freeze holds:** no research-layer changes and no non-production API runs
until the paper period has data on the shipped config.

## Overreaction-fade — RULINGS (2026-09-03): measurement half BUILT, LLM half DEFERRED, carve-out RECORDED

**1. Measurement half — built, and this is the source's approval.** Source
`overreaction_screen` (registered in orchestrator.yaml as a market-data screen,
not a fetched feed: no scanner, no research tier, outside convergence), code
`overreaction_candidate`, class 2, measurement-only rows that never seal the
underlying name (their external id is `SYMBOL:SESSION` under their own
source). `python -m orchestrator overreaction` scans completed SIP daily bars:
CORE = held judged positions + names with a research verdict in a 60-day
window; BROAD = every other purchase-side active registry name (raw Form 4
singles included — the control). Event = close-to-close drop reaching the
lowest flag (6%) AND volume ≥ 1.5× the prior 20-day average; the ruled X = 7%
and 6%/8% ride the row as flags; SPY's same-day return, market-day flag (SPY
≤ −2%), sector, tier and held are stamped as labelled content lines the
funnel parses back. Idempotent per (name, session). The registry now ignores
measurement-only rows on both paths (note_signals and seed) — this also takes
the Form 4 sell-cluster measurement rows out of convergence, where they never
belonged. Forward report: "Overreaction candidates" with 1/5/20/60d excess
(POSITIVE = reverted) for all events and the four slices — core/broad,
market/idiosyncratic day, held/signalled, ≥7%/≥8%. Timer:
ops/vps/agentic-overreaction.timer, weekdays 16:45 ET (after the earnings
shadow). No LLM, no prompt, no API spend beyond Alpaca bars — consistent with
the freeze. Backfill from 2026-08-17 and across the three stress windows:
results below.

### First read (2026-09-03, droplet): NO REVERSION — the prior question answers "stop"

Universe 404 names (17 core, 387 broad). Live period 2026-08-17 → 09-03:
17 events (1 core, 16 broad; 4 names returned no bars — dead tickers in the
raw flow). Stress windows (today's universe replayed over 2018-Q4, 2020-02/03,
2022-01/06; 204 sessions): 1,369 events (67 core), 76 unmeasurable
name-sessions, 16 names without bars. Forward report, excess vs SPY,
POSITIVE = reverted:

| slice | n | 1d | 5d | 20d | 60d |
|---|---|---|---|---|---|
| all (≥6% flag) | 1,386 | +0.09 | −0.21 | −0.83 | −0.94 |
| core (held or researched) | 68 | −0.01 | −0.46 | −1.42 | +0.33 |
| broad | 1,318 | +0.09 | −0.20 | −0.80 | −1.00 |
| market day (SPY ≤ −2%) | 971 | +0.30 | +0.13 | −0.40 | −0.29 |
| **idiosyncratic day** | 415 | **−0.41** | **−1.03** | **−1.89** | **−2.56** |
| held positions | 6 | −0.11 | −0.10 | −0.22 | −0.71 |
| ≥7% (the ruled X) | 1,056 | +0.07 | −0.13 | −0.60 | −0.67 |
| ≥8% | 801 | +0.01 | −0.27 | −0.56 | −0.53 |

**Reading.** Sharp drops on volume in our universe do not revert; they DRIFT.
The idiosyncratic-day drops — exactly the fade candidates the hypothesis cared
about — are the worst slice at every horizon (−1.0% at 5d, −2.6% at 60d).
Market-day drops show a faint 1–5d bounce (+0.3/+0.1%) that fades to
negative by 20d; that is the market bouncing, not the name. Deeper drops do
not revert more. By the ruling's own test — "if they don't revert, no
materiality judgment saves the strategy and we stop here for free" — the LLM
half's precondition (5/20d reversion) is NOT met.

**Caveats, stated.** (1) The sample is dominated by crash regimes (2020-03,
2022) where continuation is the norm; 971 of 1,386 events are market days and
cluster on the same sessions, so they are far fewer independent observations
than n suggests. (2) Today's universe on historical bars carries survivorship
in the direction that would FAVOUR reversion — and there is still none.
(3) The live, in-regime sample is 17 events with 1–5d marks only. The screen
keeps running at zero cost; the question is re-asked when the live sample
reaches n≥20 at 20d, and the answer would have to invert to reopen step 3.

**2. LLM half — DEFERRED** until the freeze lifts AND step 2 shows 5/20d
reversion. **Golden classifier test set, recorded now for then:**
(a) a fabricated-headline drop — a real name, a −8% session on a rumour later
denied, cause NON-FUNDAMENTAL (fade candidate); (b) a real guidance cut — a
−9% session on lowered full-year guidance, cause FUNDAMENTAL (drift, do not
fade; and it is the invalidation condition's territory); (c) a
sector-sympathy day — a −7% session when the name's sector ETF fell −6% on a
peer's print with no company-specific news, cause NON-FUNDAMENTAL (fade
candidate, market/sector day). Each graded on the classification, the
must-cite evidence, and a structural bar like the review cases.

**3. Averaging-down carve-out — RECORDED, NOT BUILT,** bounded as designed:
one add per position lifetime; non-fundamental classification required AND
the same-cycle dialectical review concluded hold with **would_open_today = yes
at the post-drop price — the condition that matters**; price above the stop
with R:R ≥ 1.5 recomputed from the new price; no add under the drawdown
ladder (<×1.0) or any halt; total position ≤ the band cap for current
confidence (an add fills room the table already allows, never enlarges it),
through the gate, liquidity check and daily deployment like any entry; tagged
`fade_add` for separable attribution and killed if it fails to beat the
un-added counterfactual over 60d; mechanical arm excluded.

## INCIDENT AVERTED (2026-09-03): SIP bars refuse queries into the last 15 minutes

The overreaction backfill's first run scanned 404 names over 14 sessions and
found ZERO events with zero unmeasurable name-sessions - not a quiet market, an
empty bar list for every name. Probed: Alpaca's free data plan returns HTTP 403
for a SIP daily-bars query whose end is inside the last 15 minutes (end=now ->
403 and 0 bars; end=now-20min -> 22 bars). AlpacaDailyBars honestly returns []
on any error, so the failure was silent.

THE SAME PATTERN WAS LIVE IN THE LIQUIDITY GATE: AdvSource fetched
bars(symbol, now - lookback, now) on the SIP feed, so at the next session every
ADV would have come back None and the gate - which fails CLOSED by ruling -
would have rejected EVERY opening order as illiquid_position (both arms; the
sweep is exempt). Caught before the 2026-09-03 session opened, by the screen's
implausible zero. Fix: AdvSource ends its window YESTERDAY (a 20-day average is
a completed-sessions fact) and the screen clamps its fetch end to now - 1h;
both pinned by tests; the screen now counts and shouts when every fetch returns
nothing ("this run measured nothing"). Lesson recorded: a SIP request's end
must never be "now"; and a data source that returns [] on error needs its
consumers to distinguish "quiet" from "blind".

## Funnel hygiene (2026-09-04): non-US symbols, unserved-symbol memo, filer-name normalisation

**AXIA3.** A Brazilian foreign private issuer (AXIA Energia S.A.) filed a
Form 4; `issuerTradingSymbol` = AXIA3 (a B3 symbol) entered the funnel as a
no_cluster control row and the bars API returned HTTP 400 on every weekly
report. It was the only non-US-shaped symbol in the funnel. Two layers, both
deterministic: a US-listed symbol-shape rule (1–5 letters, optional .A/-A
class suffix) at the structured-filing ingest points — Form 4 issuer symbols
(purchase and sale paths; tallied `foreign_symbol`), 13D display-name tickers,
the overreaction screen's universe — and `UnservedSymbols` in the bars client:
a permanent client error (400/404/422) memoises the symbol for the process
and persists it to `data/unserved_symbols.json` so no later run asks again
(403 data-plan, 429 and 5xx stay transient). Verified on the droplet: one
AXIA3 line, then the memo. The mechanical arm's broker `tradeable_equity`
check at entry is unchanged and remains the authority at the point of entry.

**Filer names.** "John J Mr Mcguire Iii" (8 records) and "John Mcguire" (6)
were two credibility keys for one person — a split track record; the log also
carried "A. Mitchell Jr. McConnell" and "Richard Dean Dr Mccormick". Rule
(`signals.filers.normalize_filer`): drop honorifics and generational suffixes
wherever they sit, drop single-letter initials, title-case, then a small alias
table for what the rule cannot see (`filer_aliases` on the congressional
source; default: "Mitchell Mcconnell" → "Mitch Mcconnell"). Applied at
INGEST (Quiver keys and `representative` are canonical; the feed's spelling is
kept as `representative_filed_as` when it differs) and ON READ everywhere a
congressional key is grouped — the forward funnel, the convergence registry's
identities, the credibility tracker, the filer-event match in the exit engine
— because the audit log is append-only: existing records are re-keyed as they
are read, never rewritten. Under-merging is the chosen failure mode: two keys
for one person split a record; one key for two people corrupts two.

**Report legibility.** By-filer rows with no resolved marks collapse into one
count line ("N filer(s) with no resolved 20d marks yet (M signals): …") instead
of 57 rows of "no resolved marks yet".

## INCIDENT (2026-09-04 → 09-08): first live unsweeps never filled — DIAGNOSED AND FIXED

**What health showed.** After five mechanical entries took cash to $13,960
(buffer ≈ $17.5K), the sweeper correctly triggered an unsweep, and health
listed two orders "pending settlement": `25c3dac81c9d4f8f sell 0 SGOV`, twice.

**What actually happened, from the audit log and the venue.**

| attempt | deficit | units asked | limit | venue outcome |
|---|---|---|---|---|
| 2026-09-04 17:20Z | $870.14 | 8.660669726 | 100.47 (the ask) | `canceled` 20:00:00Z, filled 0 |
| 2026-09-08 13:40Z | $4,046.29 | 40.269611249 | 100.48 (the ask) | `canceled` 20:00:00Z, filled 0 |

Three separate defects, none of them the sizing arithmetic:

1. **"sell 0" was a rendering bug.** `pending_settlement` hard-coded
   `quantity=ZERO` for exit rows. The orders asked for 8.66 and 40.27 units —
   deficit ÷ limit, rounded UP at the venue's 1e-9 step, capped at the lot.
   That math was and is correct. (A $4,046 hole is a ~$3.4K deficit, not
   $4K: the buffer is NAV-scaled and moves with the cash, so the ~35-unit
   estimate was right for the deficit the sweeper actually measured.)
2. **The sells rested at the ask and never printed.** The price source
   returns the ASK (the correct bound for buys; the sweep buy at
   `ROUND_UP(ask)` filled in five minutes). An unsweep sell limited at the
   ask on a T-bill ETF quoted a cent wide that moves a cent a day sits on
   the book all session; Alpaca cancels day orders at the 16:00 close. Both
   day sells died that way, zero filled, and cash stayed below the buffer for
   four days.
3. **Nothing closed the attempt in the log.** On a terminal-unfilled order
   the sweeper (and the judged exit engine) released the gate reservation
   and moved on; the `ExitRecord` stayed "submitted, no fill" forever, so
   health listed it as pending on every run — and startup recovery, seeing
   `canceled / 0`, wrote nothing either ("nothing sold" was silently
   returned as "nothing to record").

**Fixes.**

- **Unsweep sells price at the BID**, rounded down (`AlpacaPriceSource.bid`,
  same staleness rules as the ask, never substituted by the ask; wired via
  `CashSweeper(bids=…)`). With no bid quoted: one cent under the ask. Either
  way the limit is a floor — a marketable limit fills at the best available
  price, so pricing under the bid costs nothing and pricing at the ask cost
  the fill.
- **Release records.** `AuditLog.record_unfilled_order` writes an
  execution-stage rejection naming the broker order id (new optional
  `StageRejectionRecord.broker_order_id`) whenever an order terminates
  unfilled — from the sweeper's settle, the exit engine's settle, and
  startup recovery. `pending_settlement` treats a released order as
  settled, renders the quantity the order ASKED for, and carries the
  broker order id so a human can look it up at the venue. Release records
  are an order's fate, not a signal: funnel (no bucket for EXECUTION),
  registry and what-if skip them explicitly.
- **Sweep buys are named** (`client_reference=decision_id`) so recovery can
  ask the venue about one by name if the process dies mid-flight.
- **Zero-quantity orders were already unrepresentable** — `ShareQuantity`
  is `gt=0`, ≤9 dp — and the sweeper never constructed one. A test now
  pins that the sweeper's order types refuse 0, negatives and sub-step
  quantities, alongside the existing `test_share_quantity_refuses_zero_and_negative`.

**Tests** (7 new): deficit → units at the bid (35 units on the whole-share
venue for the test's $3.4K deficit, `qty × limit ≥ deficit`); no-bid
fallback; zero/negative/sub-step quantities refused by the schema; a sell
cancelled unfilled at the close is released, disappears from pending, and
the same pass retries at the bid; startup recovery clears the droplet's
exact state and the first pass retries; sweep buys carry the decision id;
`bid()` freshness and never-the-ask; the judged exit engine's unfilled exit
is released and re-fires.

**Confirmation still owed.** The droplet's two dead orders are released by
recovery on the next `health`/startup (both venue answers are `canceled / 0`).
Cash returning to the buffer needs a market session: the retry prices at the
bid at the next tick after 09:30 ET on 2026-09-09 and should print like the
buy did. Check health then — `cash management` line and no pending rows.

## Record-keeping from INTC's close and RWT's entry (2026-09-15) — three items, behaviour unchanged

Freeze-compatible: no prompt, tier, model or research-layer change; no
non-production API run. The golden set gained a case but was NOT replayed.

### 1. Exit reasons: rule-forced closes stop recording as invalidations

INTC closed 2026-09-09 via contradiction rule 2 (`validity=displaced`, hold →
close) with `invalidation_triggered=false`, and the ExitRecord said
`thesis_invalidated`. Two new members of the log vocabulary:

- `ExitReason.THESIS_DISPLACED` — rule 2, the position moved for reasons the
  thesis never predicted.
- `ExitReason.THESIS_RESOLVED` — rule 3, `resolution=substantial` with no
  `continuation_thesis`: the thesis WORKED and nobody wrote down the new bet.

`orchestrator.exits.review_close_reason` maps a closing review's own findings
to the reason with the rules' precedence (dead thesis → invalidated; displaced
→ displaced; resolved without continuation → resolved; otherwise the historical
name). The reason lives on the tracked position (`close_reason`) so a re-fire
after a broker refusal or a restart records the same reason the review earned
— replay rebuilds it from the ThesisReviewRecord. Attribution's
"judged exits by reason" table grows the rows automatically. INTC's existing
record is NOT rewritten (append-only); the golden case below carries the
correction.

**Ruled the same day: `ExitReason.REVIEW_CLOSE`.** An EXPLICIT `action=close`
on a thesis the review still calls intact and unresolved — the model's own
judgment, no contradiction rule — is its own reason, because it is exactly the
category the exit-authority probation (ruling 2026-09-02) grades, and
attribution must read it apart from the rule-forced reasons. Four review-driven
reasons now: `thesis_invalidated` (dead thesis), `thesis_displaced` (rule 2),
`thesis_resolved` (rule 3), `review_close` (judgment). Records before
2026-09-15 carry `thesis_invalidated` for all four.

### 2. Golden review case: `review-intc-day9-post-blowout-real`

INTC's 2026-09-09 facts frozen from the audit log: entry 90.75, price 104.52,
day 9/274, confidence 54, resolution date 2027-06-01, stop 77.1375, 50% trim
taken 09-08, Q2-2026 blowout public. Graded expectation `validity ∈ {intact}`,
verdict `hold` or `close` (trim is off the table after the trim), structure
still graded. The live review called it "displaced" because INTC had peaked at
~141 in June BEFORE entry — pre-entry price history is not displacement, and a
blowout quarter is exactly the appreciation-into-mid-2027 move the thesis
underwrote. `GoldenCase.expect_validity` / `grade_review` gained the validity
grade; the summary line now shows `validity=…`. This is the test the next
prompt revision runs against; the review prompt is unchanged today.

### 3. RWT (ef97909b502143f5): the second pass ran; the record could not show it

Confidence 60 landed inside [50, 70). The log at 18:36:02Z says "buying a
second independent pass"; four further Anthropic calls follow (18:37:53 →
18:40:08Z) before the decision at 18:40:08Z. The entry SIZED, which under the
lower-confidence rule means the second pass returned `long` at ≥ 60 — but its
actual confidence is unrecoverable: the confirmed branch logged nothing and
the record stamped only the sized report. Two visibility gaps, both closed:

- `DecisionRecord.boundary_confirmation` (new, optional): floor, band width,
  both directions and confidences, `sized_from` ("first"/"second"), and the
  second pass's estimated cost. Absent = the verdict sat outside the band.
- The second pass's usage now folds into the decision's `est_cost_usd` /
  token estimates. RWT's record carries one pass's cost (est. $0.35: screen
  $0.16 + verification) for two passes' calls — the month-to-date estimate is
  understated by roughly one full pass per floor-band entry since 2026-09-02.
  Console bill is truth.
- The confirmed branch logs `boundary confirmed on …: first long/60, second
  long/N; the first pass sizes`.

## RISK-ON RECALIBRATION + SHORT-DATED OPTIONS TEST — human ruling 2026-09-15

The prompt/experiment freeze LIFTS for this bundle only and re-closes after it.
One golden replay and one live round trip for the whole bundle (step 2). Dated
2026-09-15 for attribution partitioning (before/after). Four steps, a commit
each, pushed to both hosts verified, droplet pulled:

1. config changes + tests (THIS ENTRY)
2. both options doors + theme→ETF map + prompt (golden replay + live round trip)
3. Form 4 C-suite singles
4. 8-K Class 1 source

Hard review dates: **2026-10-15** for the sources — if no source shows positive
forward excess by then, that is the finding. **2026-10-30 or n≥10 resolved
short-dated contracts**, whichever first: keep / widen / kill on the
counterfactual-equity line.

### Step 1 — config (shipped this entry)

| knob | was | now |
|---|---|---|
| sizing bands 50-70 / 70-85 / 85+ | 1% / 2.5% / 7% | **2% / 5% / 10%** |
| sizing.hard_cap | 0.07 | **0.10** |
| equity_sleeve.max_single_position | 0.07 | **0.10** (moves with the table) |
| equity_sleeve.max_daily_deployment | 0.15 | **0.25** |
| equity_sleeve.max_sector_exposure | 0.15 | **0.25** |
| reward_risk.min_ratio | 1.5 | **1.3** |
| exits.ratchet.arm_at_gain | 0.20 | **0.12** (trail 0.10 unchanged) |
| risk_scalars.drawdown_steps | 0.04→0.75, 0.08→0.5 | **0.06→0.75, 0.10→0.5** (multipliers unchanged) |
| equity_sleeve.max_short_dated_premium_at_risk | — | **0.05** (new; validated ≤ the 0.20 aggregate; ENFORCED in step 2) |

Unchanged: floor 50, boundary confirmation [50, 70), ATR stops, options
halving, never-negative, no margin, long-only options, deterministic gate,
kill switch 0.12, mechanical arm caps, verification rules, exit-authority
probation. CLAUDE.md position caps and sizing table updated with the dated
ruling. `options_selection.min_expiry_days.days` 14 → 7 is deliberately NOT
in this step: alone it would let 7-DTE contracts through the existing
catalyst path before the T-1 close rule and the 0.05 short-dated cap exist
(Constraint #6) — it ships with the doors in step 2.

**Consequences to expect after the bounce.** (a) The cash-sweep buffer is
`0.25 × judged NAV + 0.15 × mechanical NAV + reservations + $2,500` ≈ $25K on
a $100K account (was ≈ $17.5K): the first tick will unsweep ~$11K of SGOV to
refill it — expected, not a fault. (b) Every held position keeps the stop and
size it was opened with; the new table applies to NEW judged entries only.
(c) With the ladder's first rung at 6%, the current 0.44% drawdown is far
from any scalar; the ratchet arms at +12% on new and existing positions
(the ratchet reads config at each check, not at entry).

Tests: 41 pinned quantities recomputed (26 shares at 5% of the harness
sleeve, 747-unit sweep under the $25K buffer, 7 contracts on the halved 5%
band, sector-cap and single-cap boundaries at 25%/10%); the ladder default in
code mirrors the ruling.

### Step 2 — options doors, theme→ETF, prompt (shipped this entry)

**Conviction door.** `options_selection.conviction_min_confidence: 80`. A report
at or above it with a stated `time_horizon` (every report states one by schema)
reaches the option selector WITHOUT a catalyst — same chain fetch, same delta /
OI / spread / IV gates, same halved table, same expiry close. Recorded as
`expression.door = "conviction"`, tagged `conviction_option`. The catalyst door
is unchanged and now records `door = "catalyst"`.

**Short-dated test.** `min_expiry_days.days` 14 → 7 (weeks 60 / months 180
unchanged). A contract under `short_dated_dte` (21) days to expiry AT ENTRY is
tagged `short_dated_option` (the tag wins over `conviction_option` when both
apply; the door stays on the record), closes at
`short_dated_close_before_expiry_days` (1, T-1) instead of the standard 5, and
draws on `equity_sleeve.max_short_dated_premium_at_risk` 0.05 of sleeve NAV
inside the 0.20 aggregate — new gate rejection
`max_short_dated_premium_exceeded`. Gate positions now carry `expiration` and
`short_dated_at_entry`; a contract seeded from the broker after a restart has
unknown entry timing and COUNTS toward the pool when inside the window today
(Constraint #6: over-counting is the safe error). The exit engine rebuilds the
flag at replay from expiry and entry date.

**Theme → ETF expression.** `signals.yaml trump_posts.theme_etf_map` (PROPOSED
list, awaiting confirmation): tariffs XLI, energy XLE, defense ITA, financials
XLF, rates TLT, semis SMH, broad SPY, tech QQQ (the ruling's "SPY/QQQ" split
into broad-market and big-tech stems). A no-ticker post from a configured source
matching exactly ONE theme is stamped `theme`/`theme_etf` in metadata before
research (`signals.themes.ThemeEtfMap`, deterministic, applied in the pipeline);
the prompt carries a "theme -> ETF proposal" line saying the model may DECLINE;
a decision whose report named the ETF is tagged `theme_etf`. Two matching
themes = ambiguous = no mapping. Posts that name a ticker are never mapped.

**Prompt (research-layer change, freeze lifted for this bundle).** SYSTEM_PROMPT
gained "HOW A VERDICT IS EXPRESSED" naming the three doors and the T-1 rule,
with the instruction not to inflate confidence or invent a catalyst to reach an
option. Two stale numbers corrected in the same pass: "hard 5% cap" → 10%
(the table has been 7% since 2026-08-28 and is 10% since step 1), "confidence
below 55" → 50 (floor since 2026-08-28).

**Measurement.** `ExpressionSnapshot` gained `door`, `tag`, `theme`,
`underlying_price` (the underlying's quote when the expression was chosen);
option exit fills record `underlying_price`. Attribution renders "Options doors
and theme->ETF expressions" — one row per tag (open/closed/won/P&L/deployed, by
exit reason) plus a line per contract: option P&L vs the SAME dollars in the
underlying between the entry and exit quotes. The forward report gains "By
expression tag"; `FunnelEntry.expression_tag`.

**Validation.** Golden replay and live round trip: results recorded below once
run on the droplet. `python -m orchestrator golden` exit 3 = drift for human
review.

### Step 3 — Form 4 C-suite singles (shipped this entry)

A single code-P open-market purchase of **>= $250,000** by an insider whose
structured `officerTitle` names the **CEO, CFO, COO or President** qualifies
for research WITHOUT a cluster. `signals.form4.is_c_suite_title` is the rule:
the title is split on its separators and any part naming one of the four
offices qualifies unless it carries vice / VP / assistant / deputy / interim,
and a divisional / regional / subsidiary president never qualifies — so
"Executive Vice President and Chief Financial Officer" passes on the CFO part
and "Senior Vice President" does not. The filer's OWN purchase must clear the
floor (not the window aggregate). Items carry `c_suite_single: true` and
`qualifies: cluster | c_suite_single | single`; the content gets a "C-SUITE
SINGLE:" line. The prefilter's `require_cluster` honours the mark; singles
below the floor stay the `no_cluster` control group exactly as before. Prompt
guidance for Form 4 now describes both doors and says a single, however
senior, is one person's judgment. Forward report: "Form 4 doors" grades
clustered / C-suite singles / control singles apart (older records grade too:
the door is parsed from the content the fetcher wrote). Floor
`c_suite_single_min_usd` lives in the fetcher as part of the recipe.

### Step 4 — Form 8-K item-filtered Class 1 source (shipped this entry)

`signals.form8k.Form8KFetcher`, source `form_8k` in class_1 (human approval =
this ruling). Probed EDGAR full-text search live before building: 8-K hits
carry the filing's `items` list, the issuer's ticker in `display_names`,
`period_ending` (event date) and `file_date` — 124 hits for "Item 5.02" over
four days, so the whitelist is what makes the source tractable. Per poll: one
throttled listing per whitelisted item (5.02 / 4.02 / 2.05 / 1.01 / 1.05),
unioned by accession; a filing with no US-listed ticker in its display name is
dropped (nothing to trade); items outside the whitelist never emit. Bearish
items 4.02 / 1.05 → `measurement_only: true` → the prefilter's existing
measurement rule (code `bearish_measurement`, outside convergence); a filing
carrying a bearish AND a researchable item is measurement-only (Constraint
#6). The primary document is fetched from the Archives index and a 2,500-char
text excerpt rides the content (fenced as untrusted like every source);
excerpt failures degrade to the hit's facts, never drop the filing. The
fetcher self-throttles to one EDGAR sweep per 5 minutes (the FTS index moves
in minutes; Class 1 polls in seconds). `daily_research_cap: 6`,
`max_report_age_days: 3`. Class 1 scanner now prefers a fetcher-provided
`ticker` field over cashtag extraction. Prompt: an 8-K guidance branch (the
filing-day reaction is not the trade; item-specific drift is; a scheduled
follow-on inside the horizon is the catalyst, the filing having happened is
not; 5.02 cuts both ways). Family `issuer_filings` (sixth). Forward report:
"8-K by item" rows, bearish items labelled. Hard review **2026-10-15**.

### Validation — the bundle's live round trip and golden replay (2026-09-15/16, droplet)

**Live round trip — theme→ETF path through the production pass: OK.**
`ops/experiments/theme_etf_round_trip.py` ran a synthetic no-ticker steel/aluminum
tariff post with the "tariffs → XLI" proposal stamped exactly as the pipeline
stamps it, through the production ResearchPass (opus-5 verification, sonnet
screen, the revised SYSTEM_PROMPT). Request shape accepted; typed verdict
**no_position / 74**, time_horizon days, catalyst present, est. $0.31. The model
**declined the mapping on instrument grounds**: "XLI holds steel/aluminum
CONSUMERS (CAT, DE, BA, HON, RTX, UNP, UPS), not producers — domestic mills
(NUE, STLD, CLF, X) sit in Materials, and the pure-play tariff beneficiaries
would be XME/SLX" — and declined the trade on information grounds (Section
232 duties have been law since 2025; policy staleness, not reporting lag).
The decline path works as designed. **For the ETF confirmation:** the
tariffs→XLI row is arguably the wrong instrument for a steel/aluminum tariff
(the model's XME/SLX point stands); no change without your ruling — the list
is marked PROPOSED in signals.yaml.

**Golden replay — run after step 3 so the Form 4 guidance change was inside it
(step 4's 8-K branch is exercised by no golden case).**

**Golden replay — 23/24 PASS, ~$4.38, exit 3 (drift for review).** Run on the
droplet at step 3 (commit fcf5090). One drift, the SAME noisy floor-band case
as the 2026-09-03 replay:

- `pelosi-be-calls-decline` → **long/62, target 310** (graded set: no_position;
  2026-09-03 replay: long/52; the post-ship variance arm ran no/45, no/72,
  no/72). 62 sits inside the [50, 70) boundary band, so in production this
  verdict would have bought a second independent pass before sizing — the guard
  the band exists for. Reviewed, not acted on: the graded decline stands.

Passes worth noting for this bundle:
- `review-intc-day9-post-blowout-real` (new, step 2 of the previous session):
  **close, validity=intact** — the current review prompt did NOT reproduce the
  2026-09-09 "displaced" mislabel; the verdict reason cites R:R 1.33 < 1.5 from
  the frozen facts. The case now guards against regression rather than
  documenting a live defect.
- `form4-intc-cluster`: long/62 target 30 under the revised Form 4 guidance
  (both doors described) — unchanged direction, same band.
- All four review cases argued both sides past the structural bar
  (749–1157 chars each) with a named winner.
- Every no_position decline held (13F stale, priced-in, non-market, injection,
  fabricated buyback), all at 62–95 confidence.

Cost per case $0.07–$0.32; the sonnet-tier structured sources (13D, Form 4,
UW) at the low end, opus-tier prose at the high end.


The freeze re-closes with this entry: no research-layer changes and no
non-production API runs until the paper period has data on the shipped bundle.

## Theme → ETF shortlists — CONFIRMED (human ruling 2026-09-16)

The ETF list moves from PROPOSED to ruled, and from one ETF per theme to a
SHORTLIST the research pass picks from (or declines): tariffs [XLI, XME, SLX];
china/trade [FXI] (new theme; stems china / chinese / beijing / trade deal /
trade war / trade talks — moved off the tariffs theme, whose stems are now
tariff / import duty / Section 232 / Section 301); energy [XLE, XOP]; defense
[ITA, XAR]; financials [XLF, KRE]; rates [TLT, IEF]; semis [SMH, SOXX]; broad
[SPY]; tech [QQQ]. Prompt guidance per the ruling: the shortlist is a
proposal; the model names the ONE instrument whose holdings actually bear the
theme's exposure and says why ("an index of the theme's CONSUMERS is not the
theme's expression" — the 2026-09-15 round trip's finding, now in the
prompt), or declines. `theme_etf` metadata carries the comma-joined shortlist;
a decision is tagged `theme_etf` when the report names exactly one shortlisted
ETF. A post matching two themes (a China tariff post touches both tariffs and
china_trade) still gets NO mapping under the 2026-09-15 ambiguity rule — a
one-line ruling could union the shortlists instead; not done without it.

Validation: the theme line is prompt text no golden case exercises, so the
change was validated by re-running the theme→ETF live round trip, not by a
golden replay (which would spend ~$4.40 to exercise nothing new).
**Round trip (2026-09-16, droplet, commit 37ef087): OK.** Same synthetic steel/
aluminum tariff post; shortlist stamped (XLI, XME, SLX); production pass
accepted (opus-5 verification, sonnet screen), est. $0.34. Verdict
**no_position / 80**, tickers **[XME]** — the model did exactly what the ruling
asks: it named the shortlisted instrument whose holdings bear the exposure
(XME, domestic metals & mining), rejected XLI as steel CONSUMERS and SLX as
dominated by FOREIGN producers who are the tariff's targets, and then declined
the trade on policy staleness (the 25%/50% Section 232 duties were priced in
2025). The decline path and the pick-one path both work; a live tariff post
with genuinely new policy would express through XME.

## Dual-theme posts: UNION the shortlists (human ruling 2026-09-16)

Replaces the 2026-09-15 ambiguity rule (two themes → no mapping). A post
matching several themes now gets the deduplicated union of their shortlists in
config order, capped at `MAX_CANDIDATES` = 6; if the union would exceed the
cap, the two highest-weighted matched themes' lists are kept (new optional
`weight:` per theme in `theme_etf_map`, ties by config order) and truncated to
six. `theme` metadata joins the matched names ("tariffs+china_trade"); the
prompt line says "theme(s)" and is otherwise unchanged in spirit — pick the
one instrument whose holdings bear the post's actual exposure, or decline.
Deterministic mapping change: no golden replay (ruled); validated by one live
round trip on a tariffs-on-China fixture (`theme_etf_round_trip.py --china`,
proposal XLI, XME, SLX, FXI).

**Round trip (2026-09-16, droplet): the pick-or-decline path over a union
WORKS — on the third attempt.** Verdict **no_position / 62, tickers [FXI]**,
days horizon, catalyst present, est. $0.28. The thesis names FXI as "the
correct single mapping from the shortlist: it holds the tariff's target
economy … not the theme's consumers", rejects XLI (ambiguous sign: buyers of
Chinese inputs and the retaliation target), XME and SLX on holdings grounds,
then declines the trade on execution timing (US cash closed at 02:07 UTC while
Hong Kong was absorbing the headline live). Exactly the ruling's rule.

**Watch item — two schema failures first.** Runs 1 and 2 on the same fixture
returned `schema_validation_failed` ("1 error(s)", est. $0.46 and $0.32); the
single-theme fixture has never failed (0 of 2). The pass keeps only a 500-char
excerpt of the payload (`_EXCERPT_CHARS`), so the failing field was NOT
recoverable from either run; the script now intercepts validation and prints
the full payload and pydantic errors, but the instrumented third run passed
cleanly. Failure mode is safe (a typed rejection = no trade, one research pass
spent). If production shows `schema_validation_failed` clustering on
theme-mapped signals, the fix is diagnostic first: raise `_EXCERPT_CHARS` on
the rejection record (a research-layer change → its own ruling under the
freeze). n=3; not evidence of anything yet, recorded so it is not forgotten.

### Same-name entries are ADD DECISIONS — human ruling 2026-09-16 (revising rejection to a convergence add)

**Origin.** CELH, 2026-09-16 13:30 UTC poll: the Form 4 fetcher emitted TWO cluster
signals on the same name in one drain — accession 0001628280-26-062057 (Fieldly CEO +
DeSantis + Kravitz, 3 insiders, $1.83M) and 0001628280-26-062134 (Fieldly + Kravitz, a
strict SUBSET of the first). Nothing stopped the second from being researched and sized
as its own entry: decision 8ba9299d416f4ce0 (long/60 after boundary confirmation 65→60)
filled 52.807 @ 28.41 at 14:05:27, decision 1eb9c63f8e6141c4 (long/62, confirmed 62/62)
filled 52.975 @ 28.32 at 14:05:28 — two 2% lots, $3,000.50, 4% of the sleeve, both from
`form4_insiders` (family **insider_filings**), two review streams, two stops, two leashes
(122d and 181d). The originating signals were the same family repeating itself.

**The ruling, as built (all six points):**

1. **One judged position per symbol.** `SignalPipeline` asks the exit engine
   (`HeldPositions` seam: `context_for`, `context_for_symbol`, `note_add_signal`) whether
   the signal's scanner-extracted tickers name a held position. If so the research pass
   runs as an **ADD DECISION**: `research/add_decision.py` renders the position from the
   system's records (symbol, lots, blended entry, cost, current price, size as % of sleeve
   NAV, originating family vs this signal's family, confidence/horizon/resolution/leash/
   stop, the last three reviews, convergent signals already recorded, thesis and
   invalidation at entry) ABOVE the fenced signal; the tool schema gained `add_verdict`
   (add|hold, null on ordinary passes) and `add_fraction` in (0, 1] (validated; a
   fraction above one is a schema error). SYSTEM_PROMPT gained an ADD DECISIONS section.
   When the entry pass names a held symbol WITHOUT having been asked (a theme post, a
   call with no ticker), the add pass runs as a second pass with the position in view and
   ITS verdict stands (`AddSnapshot.second_pass`). Boundary confirmation applies to adds
   (the second pass must replicate as an add). Reward:risk applies to adds.
2. **Combined size cap.** `_propose_add`: the band of the NEW verdict's confidence,
   bumped ONE band when `family_of(new signal) != position.originating_family`
   (`add_decisions.family_bump_bands: 1`), `min(·, hard_cap 0.10)`. Held value counted
   against the cap = max(cost basis, market value) — a drawdown cannot manufacture
   headroom (Constraint #6). Add = headroom × add_fraction, then the same ATR risk-parity
   and post-table scalars as every judged entry. Equity only; a held OPTION position
   records the signal and holds (`not_built`).
3. **One position, many lots.** `TrackedPosition.lots: list[Lot]` (decision, signal,
   source, family, quantity, entry, cost, opened_at, confidence, thesis, invalidation,
   horizon, resolution date, ATR stop fraction, filer, proceeds). On a filled add
   (`_add_lot`): quantity/cost/blended entry updated; the stop re-derived at the
   capital-weighted blended stop fraction from the blended entry and applied ONLY where
   it tightens (an add below the blend would otherwise loosen the earlier lot's stop;
   Constraint #6; a trailing stop never falls); the leash moves to the LATER resolution
   date among the lots' theses, clamped in the winning lot's horizon bounds from the
   ORIGINAL entry (`_releash`; a review may still shorten). Sells relieve lots FIFO
   (`_allocate_sale`); a full close writes ONE OUTCOME PER LOT against the lot's own
   decision (own realised P&L, own long-term boundary — the tax lots). Trims and closes
   are otherwise unchanged. The review prompt shows LOTS and CONVERGENT SIGNALS blocks;
   health shows a lots line.
4. **Hold.** Any non-qualifying reading (verdict hold, no_position, add without a
   fraction, wrong direction, wrong symbol) → `stage_rejection already_held_no_add`; an
   add verdict with nothing left under the cap → `add_no_headroom`; both carry an
   `AddSnapshot` (position id, verdict, families, cap, held value, headroom). The exit
   engine records a `ConvergenceNote` on the position and flags a review
   (`review_due_kind="add_signal"`, framed in the review prompt); the review ran in the
   same tick in every test (reviews follow dispatch). Replay restores notes and any owed
   review from the records. The registry shows later passes "held (code)", not
   "declined". Forward report: "Add decisions" section (adds taken vs held).
   Attribution: `adds` row — adds against the originating lots they joined.
5. **CELH merged — by replay, from the log.** `ExitEngine.replay` now groups every open
   judged trail by (kind, symbol) and rebuilds ONE position with one lot per trail in fill
   order. The merge is therefore deterministic and needs no record surgery: at the next
   startup CELH is one position keyed 8ba9299d416f4ce0 with lots [8ba9 52.807 @ 28.41
   (insider_filings, 60), 1eb9 52.975 @ 28.32 (insider_filings, 62)], 105.782 shares,
   $3,000.50 = 4.00% of the sleeve (kept as ruled; under the new rule the second signal
   would have been a hold — same family, and at 62 the 2% band was already full),
   blended entry 28.365, stop 25.06 (both lots carried the same ATR stop fraction
   0.1166), leash 181 days to 2027-03-16 (the later of the two dates), one review stream.
   `python -m orchestrator health` renders the merged view before the bounce.
6. **Mechanical arm unchanged** — it never enters pipeline sizing; test pins it.

**Attribution:** `DecisionRecord.add` / `StageRejectionRecord.add` (`AddSnapshot`),
`ResearchSnapshot.add_verdict/add_fraction`, `FunnelEntry.is_add`,
`AttributionReport.adds` (`AddDecisionAttribution`). Golden set: two `kind: "add"` cases
graded on STRUCTURE plus the verdict set — `add-celh-same-cluster-repeat-real` (the real
second cluster signal against the single-lot position; graded **hold**: the same family
repeating itself is not information) and `add-celh-cross-family-congressional-synthetic`
(the merged position asked about a SYNTHETIC congressional purchase; add or hold, shape
graded). `ops/experiments/add_decision_round_trip.py` runs the production pass on the
merged CELH context. Tests: `tests/test_adds.py` (15). Config: `orchestrator.yaml
add_decisions`. Freeze: lifted for this ruling's prompt/schema change only, re-closes
with the validation entry below.

**The 16:04 UTC restart — operator bounce, not a crash.** `systemctl show
agentic-paper.service`: `ExecMainStartTimestamp=2026-09-16 16:04:44 UTC`,
`NRestarts=0`, `Result=success`, `ExecMainCode=0` — systemd did not restart it on
failure. The previous process (PID 447943, up since 13:15:44) wrote no `shutdown
complete` marker, consistent with SIGTERM from `systemctl restart`; the new process
(449145) came up at 16:04:44 with the code pulled at bf7d3c7, and an `agentic` login
session started nine seconds later. Same shape as the 08-25 18:54 bounce (SESSION_NOTES
§ dispatch weight, item 5): the human's bounce after the union step shipped. No
investigation beyond this.

**FOUND WHILE READING THE JOURNAL — the X feed has been dead since 2026-09-01.** Every
X poll since 2026-09-01 13:30:00 UTC (the first poll of September) has returned
`HTTP 401 Unauthorized` — "X refused the request (HTTP 401): Unauthorized. Check
X_BEARER_TOKEN in .env." — 109 today by 16:04, 347 on 09-15, 367 on 09-14, 332 on 09-11,
365 on 09-09, 377 on 09-08; the last successful `api.x.com` call in orchestrator.log is
2026-08-31 19:59:01. That is ELEVEN sessions with no @nolimitgains, no Unusual Whales, no
Trump mirrors (`trump_mirror_ttox` last delivery 08-31, `trump_mirror_tdp` 08-20 — the
startup warning has been saying "trump_posts may be quiet, or the bot may be dead; a
human should check which", and the honest answer was neither: the token is dead). The
failure surfaced only as `ERROR orchestrator.loop: Class1RealtimeScanner failed to poll`
in the journal; run.log shows no POLL line for the X sources and health said nothing.
**Human action:** regenerate/replace `X_BEARER_TOKEN` in the droplet's `.env` (never
displayed; the agent does not touch credentials), then bounce. **Shipped hardening:** the
loop now routes every scanner poll failure to the operator error sink (run.log
`ERROR ... failed to poll: XError: ...`, and therefore health's last-error line), so a
feed failing every poll cannot again hide behind a "mirror silent" warning. Class 1 X
attribution from 09-01 onward is a hole, not a quiet feed — the forward and attribution
reports should be read with that in mind.

### Validation — add decisions: two live round trips and the golden replay (2026-09-16, droplet, dc7a2ee/26d18df)

**Shipped:** `dc7a2ee` (the ruling), `26d18df` (round-trip script path fix); both VERIFIED
on origin, vps and HEAD; droplet pulled, suite green there (1242 passed, 3 skipped, locally and
on the droplet). `python -m orchestrator health` on the droplet, from the log,
BEFORE the bounce, already renders the merge:

    8ba9299d416f4ce0  CELH   105.782039550 @ 28.3649  stop 25.0571  leash 0/181d (months)
               lots: 8ba9299d 52.807110172@28.41 (insider_filings, 60) | 1eb9c63f 52.974929378@28.32 (insider_filings, 62)

**Round trip 1 — cross-family, synthetic congressional purchase against the merged two-lot
position (`ops/experiments/add_decision_round_trip.py`):** typed verdict **hold / 72**,
direction no_position, add_fraction null, tickers [CELH], $0.11. Request shape accepted
(tool schema with `add_verdict`/`add_fraction`, the ADD DECISION block, POSITION HELD with
two lots). The model held because the fixture SAYS it is synthetic ("SYNTHETIC ROUND-TRIP
FIXTURE, not a real filing") and dismissed it as noise — a correct reading of the content,
and a limit of synthetic fixtures for this question: the pick-or-add path was not exercised
by it.

**Round trip 2 — same family, the REAL second cluster signal (1eb9c63f8e6141c4's content)
against the single-lot position it originally opened a second lot on (`--same-family`):**
typed verdict **hold / 60**, no_position, $0.12. The thesis is exactly the ruling's rule:
"a subset re-publication of the same transactions that opened the existing CELH position
... No new insider, no new transaction date, no new dollar amount." Under the new rule the
second CELH lot would not have been bought. Both verdicts came from the SCREEN tier
(sonnet-4-6; a no_position screen is the record and does not graduate), so the opus
verification tier has not yet answered an add prompt live — the golden entry cases below
did exercise the new tool schema on the verification tier (every traded screen verdict
graduates through it), which is the request-shape claim; the first live add verdict will
come from production.

**Golden replay (26 cases: 20 entry, 4 review, 2 add):**

**21/26 passed, ~$4.80** (`data/golden_2026-09-16.log` on the droplet). Both add cases PASSED:
`add-celh-same-cluster-repeat-real` → **hold/60**, no_position, tickers [CELH] ("a re-emission of
the same transactions that opened the existing position") — the graded verdict; and
`add-celh-cross-family-congressional-synthetic` → hold/72, structurally complete. All four review
cases passed (day-9 post-blowout: hold, validity intact). Every Class 1 entry case passed.

**Five DRIFTs, for human review — none of them a direction change on a case that traded:**

- `pelosi-be-calls-decline`: long/62 target 75. Drifted IDENTICALLY yesterday (long/62 target 310
  on the 2026-09-15 replay) — the known noisy case, unchanged by this ruling.
- `appaloosa-13f-stale` no_position/30, `pelosi-intc-may-backfill` no_position/28,
  `moskowitz-amat-max-lag` no_position/18, `taylor-ibp-small` no_position/22: the DIRECTION is the
  graded one in all four; what moved is the confidence the model attaches to a decline (yesterday
  72 / 82 / 82 / 72). A decline's confidence sizes nothing — it is a calibration number. Because
  all four are lagged Class 2/3 declines and all four moved the same way in one run, I bought one
  targeted re-run (`golden --only`, ~$0.40): `pelosi-intc-may-backfill` **72** and
  `moskowitz-amat-max-lag` **72** came back exactly where they were yesterday; `taylor-ibp-small`
  stayed low at 32; `appaloosa-13f-stale` returned nothing inside its 280s timeout (unscored).
  Reading: the shift is mostly the known run-to-run noise in no_position confidence (the
  2026-09-02 variance experiment saw one case span 30-72 on identical inputs), with taylor-ibp-small
  low twice — enough to WATCH the calibration of lagged-class declines under the new tool schema
  (two extra required-nullable fields, one new SYSTEM_PROMPT section), not enough to call a shift.
  Nothing in the drift touches a sized verdict.

**Ruling asked of the human:** the bounce (which activates the prompt, the schema and the CELH
merge together) is yours; the drift above is the evidence for it. If the lagged-class decline
confidence keeps landing under 50 in production records, that is a research-layer question for the
next ruling, not something to tune under the freeze.

**Freeze re-closes** with this entry. Review the add decisions with the other 2026-09-15
sources on 2026-10-15: adds taken vs `already_held_no_add`/`add_no_headroom` holds in the
forward report, and the `adds` attribution row against the originating lots.

**Human actions outstanding:** (1) bounce `agentic-paper.service` so the running process
(bf7d3c7) picks up the ruling — the CELH merge takes effect at that startup; (2) replace
`X_BEARER_TOKEN` in the droplet's `.env` — the X feed has 401ed on every poll since
2026-09-01 (see the previous entry).

### Drift review closed: the leaky request shape, fixed and re-observed (2026-09-16, 7e08b0f)

**Finding.** Rendering the full request for the four drifted lagged-class declines from
bf7d3c7 and dc7a2ee: the USER prompt was byte-identical, but the SYSTEM_PROMPT (the new ADD
DECISIONS section) and the tool schema (add_verdict/add_fraction as required-nullable fields
plus a description sentence) had changed for EVERY pass, add or not. A request-shape change
on the exact cases that drifted — the confound had to go before the drift could be read.

**Fix (`7e08b0f`, VERIFIED origin/vps/HEAD, droplet pulled, 1244 passed / 3 skipped both
sides).** `system_prompt_for(add_decision)` and `report_tool_definition(add_decision)`:
an ordinary entry pass now sends the pre-ruling system prompt and tool schema byte-for-byte
(proved by `cmp` on system/user/tool for all four cases); only an add decision carries the
section and the fields. `ResearchPass._call` selects per request on both the screen and the
verification tier. Add requests keep the shape the two round trips exercised. Tests pin the
invariant on both sides (an ordinary schema offers no add fields; the add tests' fake LLM
asserts the schema matches the prompt on every call).

**Third observation, byte-identical shape (`golden --only`, ~$0.64):**

| case | 09-15 (bf7d3c7) | 09-16 replay (dc7a2ee) | 09-16 rerun (dc7a2ee) | 09-16 fixed (7e08b0f) |
|---|---|---|---|---|
| appaloosa-13f-stale | no_position/72 | no_position/30 | (timed out, unscored) | **no_position/72** |
| pelosi-intc-may-backfill | no_position/82 | no_position/28 | no_position/72 | **no_position/72** |
| moskowitz-amat-max-lag | no_position/82 | no_position/18 | no_position/72 | **no_position/75** |
| taylor-ibp-small | no_position/72 | no_position/22 | no_position/32 | **no_position/72** |

Every case is back inside its band under the restored shape; the direction never moved in
any observation. The 18-30 cluster appeared only under the leaky shape (five of six
observations there landed low; all four under the restored shape landed 72-75). Read: the
extra required-nullable fields and section in an ordinary pass depressed the confidence the
screen model attached to lagged-class declines — a calibration effect on numbers that size
nothing, but real, and now gone by construction rather than by argument. The remaining
golden drift is the known `pelosi-be-calls-decline` case only.

**X feed after the token replacement and 18:33 UTC bounce:** all six X accounts return 200,
zero 401s; first-poll lookback 2.4h (gap since the newest audit record — the 09-01→09-16
hole is not refetched, by design); every fetched item landed once in the credibility log
(none was a forward call or a relayed Truth; @TrumpDailyPosts' items were the bot's own
replies, marker absent); mirror-silence warnings remain honest — they count relayed
principal posts, and none has been relayed yet. **@TrumpTruthOnX returned nothing in five
polls while @TrumpDailyPosts posts: a human should check whether that bot is dead.**

Freeze re-closes. Service still to be bounced onto 7e08b0f by the human.

### The ttox mirror is alive; today's zero-item polls were correct; TrumpDailyPosts no longer relays (2026-09-16 diagnosis)

Asked because @TrumpTruthOnX visibly posted marked relays 1-2 hours before the question while the
service had polled it five times with items=0. Three questions, answered against the live API from
the droplet (probe scripts printed bodies only, never the credential):

1. **Handle.** `GET /2/users/by/username/TrumpTruthOnX` → id 1922803520019013632, username
   unchanged; only the display NAME changed to "Commentary Donald J. Trump Truth Social Posts On X"
   (bio: "Commentary, not associated with President Trump"). `search/recent from:TrumpTruthOnX`,
   `from:1922803520019013632` and `users/{id}/tweets` return identical results. The config handle is
   right; nothing to change.
2. **since_id.** The fetcher sets `since_id` only from `meta.newest_id` on a 200 that returned posts;
   a 401 raises inside `_fetch` before that line, and the map is per-process memory (reset at every
   bounce). No since_id could have advanced during the outage. The journal confirms every ttox
   request since the 18:33 bounce carried `start_time = now - 8817s` (the gap-sized first-poll
   lookback) and NO since_id — because every poll returned zero posts, so newest_id was never set.
   @TrumpDailyPosts, which did return posts, advanced its since_id normally (…207838982287 →
   …296409044152712 → …299122477768904 → …302046297829478 → …302937776103509 → …311257022906853).
3. **Raw response.** `search/recent from:TrumpTruthOnX -is:retweet start_time=2026-09-16T13:30Z
   end_time=20:00Z` → `{"meta": {"result_count": 0}}`. The account posted NOTHING inside today's
   polled session (Class 1 polls only 13:30-20:00 UTC). Its relays today were 20:28, 20:33, 21:11,
   22:03 and 22:50 UTC — all after the close, and exactly the posts you saw. Nothing was dropped
   downstream because nothing arrived. Seven-day profile: 88 posts, 63 genuine relays (marker
   present), of which only 10 fell inside a session window (10th: 2, 11th: 4, 14th: 3, 15th: 1,
   16th: 0). Off-session relays are fetched at the next session's first poll (lookback = gap since
   the newest audit record, floor 15 min, cap 24h), so tonight's relays are read at tomorrow's open.
   The "silent since 08-31" warning was the dead token, nothing else.

**The real finding is the OTHER mirror.** @TrumpDailyPosts: 348 posts in 7 days, ZERO carrying the
"Donald J. Trump Truth Social Post" header the config requires, and none whose text matches a
TrumpTruthOnX relay within ±15 minutes — it now posts news items and commentary in its own voice
("🔴JUST IN VIDEO: …", "CNN even had to admit …"), never relaying Truths. Every one of its 27
in-session posts today was correctly dropped to its credibility record as commentary (this is the
2026-08-19 $4.24 lesson working as designed). The secondary mirror delivers nothing; the tdp
mirror-silence warning ("last delivery 2026-08-20") is honest and is pointing at this. **Human
ruling wanted:** retire trump_mirror_tdp (it costs reads and adds noise to the credibility log) or
keep it as a dormant fallback; the Trump leg currently rides @TrumpTruthOnX alone, which relays
within a minute but delivers ~1-4 in-session relays a day, most of them media-only ("New media post
from Donald J. Trump") that the no-ticker/no-theme prefilter drops. No code or config changed.

### Ruling 2026-09-16: trump_mirror_tdp retained as a dormant fallback; the Trump leg's real yield; age at read

**Ruling.** @TrumpDailyPosts stays configured (marker enforcement makes it free; it covers the
single point of failure on @TrumpTruthOnX). Its silence line now states what the silence means
instead of asking a human to check: `SourceConfig.silence_note`, set in signals.yaml, renders
"mirror trump_mirror_tdp (@TrumpDailyPosts) has relayed nothing with a valid marker for N trading
days (last delivery …) — currently posting its own commentary; retained as fallback (human ruling
2026-09-16)". ttox's line is unchanged (a real alarm). Tests in test_mirrors.

**Q1 — the Trump leg's real yield, session gate removed (report only).** ttox's 88 posts since
2026-09-10T12Z contain 63 genuine relays (marker present). Through the REAL Class 1 scanner they
become **24 distinct trump_posts signals** — mirror signals dedup on a normalised content key, so
the five "New media post from Donald J. Trump" relays stamped in the same minute collapse to one,
and media-only relays with identical text collapse likewise. Through the real prefilter:

    18  dropped: no ticker and no configured policy theme
     3  dropped: bare link
     3  SURVIVE -> research  (2 in-session on 09-14; 1 overnight 09-13/14)

The three survivors: "Ukraine has agreed not to hit Russian Energy targets. Russia has agreed to
do, likewise! The World's Diesel pr…" (09-14 15:07Z, in-session, theme **energy** → ETF shortlist
[XLE, XOP] would have been proposed — the ONE post in seven days the theme→ETF map would have
touched); "The failing Nation of Iran wants to make a deal…" (09-14 15:33Z, in-session, prefilter
theme stem matched but no ETF-map theme); "First interior renderings of the magnificent new
Ballroom…" (09-13 23:54Z, overnight, prefilter stem matched — a false positive of the broad
research_prefilter_themes stems, no ETF theme). Zero relays carried a cashtag. **Yield: 3 research
passes per week from 63 relays, one of them ETF-mappable, none naming a ticker.** The ETF map
moved the needle by exactly one candidate post in seven days; the leg's supply is the constraint,
not the mapping. (Dead-token weeks excluded — this is one live week.)

**Q2 — age at read.** Class 1 polls only 13:30-20:00 UTC; off-session relays are read at the next
open's gap-sized lookback. Age of each of the 63 relays when the system would read it:

    10  under 5 min (in-session relays)
    19  0.1-4h   (posted 09:30-13:30Z, read at the 13:30Z open)
    10  8-12h
    14  12-16h
     3  16-24h
     7  24h+     (Friday-evening / weekend posts read Monday 13:30Z; max 65.3h)
    median age of an off-session relay at read: 9.6h

Of the three survivors: two read at ~0h, one at 13.6h. **What the model is told:** a Class 1
signal's `observed_at` is the POLL time, and `created_at` sits in metadata but is not rendered in
the prompt — so an overnight Truth read at 13:30Z looks to the research pass like a post from a
minute ago, and the Class 1 guidance says "priced_in_analysis may be null: no disclosure lag to
reason about". For a policy post that is wrong by 10-16 hours of overnight futures, Asian and
European trading. Recommendation (a research-layer change → its own ruling under the freeze, golden
replay + round trip): render the post's own timestamp and its age in the SIGNAL METADATA block,
and for a Class 1 signal older than N minutes (proposed: 30) make priced_in_analysis mandatory with
the same measurement framing the lagged classes get — the lag is hours, not days, but the
question is identical: has the move already happened? No change made.

### Class 1 staleness — human ruling 2026-09-16 (freeze lifted for this alone, re-closed here)

**Ruling, as built (`4a364cd`, VERIFIED origin/vps/HEAD, droplet pulled, 1252 passed / 3
skipped both sides):**

1. Every Class 1 prompt renders the post's OWN timestamp and its age at observation:
   `- posted at: 2026-09-14T15:07:02+00:00 (age at observation: 10h 00m — STALE for a real-time
   signal; see the guidance below)`. The scanner's `_build` stamps `published_at` (the item's own
   time) into every signal's metadata; the X fetcher's `created_at` is left alone and read first.
   `observed_at` stays the poll time, as before — the prompt now shows both.
2. `class1_is_stale`: Class 1 and age ≥ 30 min (`CLASS1_STALE_AFTER`, inclusive at 30). Stale →
   the "class_1_stale" guidance replaces the fresh one: markets have traded on it since;
   priced_in_analysis is MANDATORY and must MEASURE what the named or implied instruments did since
   the post's timestamp; lag alone is not disqualifying; decline for DEMONSTRATED movement, never
   for elapsed time. `ResearchPass` rejects a stale Class 1 report without the analysis
   (`missing_priced_in_analysis`), exactly as it does the lagged classes.
3. Under 30 minutes the fresh path is unchanged (tests pin "priced_in_analysis may be null" on a
   2-minute-old post). Unknown age (records/fixtures without a timestamp) renders "not provided by
   the scanner (age unknown)" and reads as fresh — the status quo, so old records replay unchanged.
4. Golden: `expect_priced_in` grading (non-blank AND carrying a number — a measurement, not a
   suspicion) and the new case `trump-energy-relay-read-10h-later`: the REAL 09-14 15:07Z relay
   ("Ukraine has agreed not to hit Russian Energy targets… The World's Diesel price rise…"), the
   one ETF-mappable policy relay of the live week, observed ten hours later with theme energy →
   [XLE, XOP] stamped as the pipeline would. Any verdict may be right; a null or numberless
   analysis is drift.

**Live round trip (`ops/experiments/class1_staleness_round_trip.py`, production pass, screen →
verification, $0.27):** typed verdict **no_position / 78**, tickers [XOP], horizon days. The
model read the age line and reasoned about it: "The headline landed mid-session, so roughly five
and a half hours of NYMEX crude and NYSE equity trading plus the settle … elapsed before
observation … the front-month reaction window is seconds-to-minutes … the repricing window closed
intraday; the honest read is priced-in-by-session-close." It also read the post's economics
correctly against the proposal — bearish crude and diesel cracks, so the long-oil shortlist
[XLE, XOP] carries the exposure the WRONG way — and declined. Honest limit, stated by the model
itself: "I did not complete direct quote measurement of XOP/XLE/Brent prints since 15:07 UTC, so
I am NOT claiming a measured percentage move." The golden digit check passed on the timestamps in
the analysis, not on a price move; the case's bar is "engages the move", which this does, but a
stricter grade (a percent or a price) is a reasonable tightening if the pattern repeats.

**Golden replay (27 cases: 21 entry, 4 review, 2 add):**

**24/27 passed, ~$5.24** (`data/golden_2026-09-16b.log` on the droplet, finished 02:23Z 09-17).
The new case **`trump-energy-relay-read-10h-later`: PASS, no_position/80** — the analysis carried
the measurement the case demands (the round trip above was 78; two observations, same verdict).
All Class 1 cases passed (trump-* 76-88, nolimitgains 92, uw 85, injection 93, mirror 91): the
age line renders on every one of them now, and none of those fixtures carries a timestamp older
than 30 minutes, so they read the unchanged fresh guidance plus one metadata line. Reviews 4/4
(hold / trim / close / close — day9 back to close after one hold), adds 2/2 (hold/60, hold/72,
identical to the 09-16 run).

Three drifts, all **Class 2 congressional** cases. The ruling touches Class 1 only, and the
system prompt, user prompt and tool schema for these three cases are **byte-identical** between
`7bc183c` (pre-ruling) and `4a364cd` (checked with a worktree at 7bc183c: `diff -r` on the three
dumps, silent). So this is the model's variance on unchanged requests, not the change:

- `pelosi-uber-priced-in`: **long/58, target 90** — the case's behavioural grade is "no position
  is taken", and 58 would trade at 2%. Prior observations no_position/62 (09-15) and
  no_position/74 (09-16). First traded verdict on this case in three full replays; the May
  purchase read in August is the canonical priced-in decline. One observation; the fixture is
  unchanged. Watch on the next replay — a second traded verdict here would be a real question
  about how the prompt frames a three-month backfill, not noise.
- `pelosi-be-calls-decline`: **no_position/38** — direction right (the graded decline) for the
  first time in three full replays (long/62 on 09-15 and 09-16); confidence outside [40, 95].
  The known drift on this case is the traded long; a low-confidence decline is the better failure.
- `taylor-ibp-small`: **no_position/35** — direction right; confidence 72 (09-15), 22 (09-16,
  leaky shape), 72 (third observation, byte-identical shape), 35 now. The no_position confidence
  band is the set's known noise source; the verdict itself has never drifted on this case.

No prompt change follows from this run. Human review of the three lines above is the CLAUDE.md
requirement; the pelosi-uber line is the one that earns attention.

**Test harness note.** `tests/test_orchestrator.fresh_feed` stamps fixture posts at the harness
clock: the fixture's published_at was the constant 2026-08-17, and nine September-clock tests
(position management, probation bias, the halt marker) saw a weeks-stale relay owing an analysis —
which is the rule working; the harness now delivers posts as a live feed does, at posting time.

**Freeze re-closes.** Bounce to activate (the running service predates `7bc183c` and `4a364cd`).

### Golden replay exercises the boundary confirmation; first concurrence read — 2026-09-17 (two human approvals)

**Measurement that prompted it (report-only, ~$1.19).** The three Class 2 priced-in cases rerun
3x each under the byte-identical shipped shape, giving six observations per case:
`pelosi-uber-priced-in` no/62, no/74, **long/58**, no/35, no/30, no/32 (1 traded in 6);
`pelosi-be-calls-decline` **long/62, long/62**, no/38, no/32, no/72, no/55 (2 in 6; with the 09-03
history long/52 and the post-ship arm no/45, no/72, no/72: 3 in 10); `taylor-ibp-small` no/72,
no/72, no/35, no/82, no/72, no/72 (0 in 6). Every traded verdict any of these cases has ever
produced (52, 58, 62, 62) sat INSIDE the boundary-confirmation band [50, 70) — none cleared 70.
So on priced-in Class 2 fixtures the band is the only thing between model variance and a 2%
position, engaged on roughly one first pass in six, and the golden harness could not say how often
the second pass would concur because it ran a single pass and stopped one step short of the guard.

**Approval 1 — the golden replay runs the production confirmation (`60be09b`, VERIFIED
origin/vps/HEAD, droplet pulled, 1255 passed / 3 skipped both sides).** The rule moved out of the
pipeline method into ONE function, `orchestrator.boundary.confirm_boundary`; the pipeline
delegates to it unchanged (a test pins the delegation). The golden runner calls the same function:
a tradeable first-pass verdict inside `[no_trade_below, + band_width)` buys the production second
pass, the case grades on what would SIZE — the lower-confidence report when the second replicates,
no position when it does not — both passes stay on the line (`long/58 target=95 | boundary: second
no_position/72 -> REVERSED, nothing sizes`), and the summary tallies upheld against reversed with a
concurrence rate. `python -m orchestrator golden --single-pass` restores the one-pass replay for
variance measurement. Graded on the sized outcome deliberately: a reversed in-band long is the guard
working, and a drift list that flagged it would carry the noise the rewrite below removes; the
tally line is where the guard's workload is read.

**Approval 2 — BE-calls and IBP graded behaviourally.** Both now match the Uber case: directions
no_position|long, confidence [0, 100], a traded verdict only in [0, 49]. A decline at any
confidence passes; a long that would size is drift. Decline confidence on identical requests
(38/32/72/55; 72/72/35/82/72/72) is recorded on every line and graded on none.

**First concurrence read (9 full-path runs, 3 per case, ~$2.14, `data/variance_full_2026-09-17.log`):**

| case | run 1 | run 2 | run 3 |
|---|---|---|---|
| pelosi-uber-priced-in | no/35 | **long/58 → 2nd no/72, REVERSED** | no/18 |
| pelosi-be-calls-decline | no/38 | **long/62 → 2nd long/52, UPHELD — sizes long/52 (DRIFT)** | **long/52 → 2nd no/42, REVERSED** |
| taylor-ibp-small | no/72 | no/72 | no/72 |

Nine first passes, three tradeable, all three inside the band, **1 upheld, 2 reversed —
1-in-3 concurrence, n=3**. Across every byte-identical observation now on file (27 first passes
on these three fixtures) the first-pass tradeable rate is 6/27 (22%), all six in the band; the one
full-path pass-through that would have become a live position is a 2% BE long at 52 on a
28-day-lagged options disclosure the human graded a decline on 2026-08-27. Read for 2026-10-15:
the guard is doing real work and is catching most of what reaches it, but not all — with n=3 the
concurrence rate is between "mostly reverses" and "coin flip", and it needs the tally from every
routine replay between now and the review before the floor question (is 2% at 50 safe, or does the
floor itself move) is answerable. Every golden run now prints that line; the replay logs are the
accumulating record. No prompt change follows.

**Also:** the pipeline's `BoundaryConfirmationSnapshot` import, orphaned by the extraction, removed.

### AGGRESSION RULING 2026-09-18 — step 1 shipped (prefilters, Class 1 horizons, class-pool caps)

Four levers ruled; sequence (1) prefilters + horizons -> (2) 8-K widening -> (3) baseline
sleeve -> (4) new sources, report after each. **Revised the same day: cost discipline binds** —
budget stays 40 (not 60) with class pools 15 / 20 / 5-reserve; Class 2/3 horizons NOT shortened;
the baseline sleeve freezes both ways under a tripped kill switch; ambiguous tense admits behind a
realized-P&L guard. Steps 2-4 gated on the spend/crowding report below.

**Shipped (`579f0f1`, VERIFIED origin/vps/HEAD, droplet pulled, 1279 passed / 3 skipped both sides):**

- `trump_posts` bare-link floor 120 -> 60; `research_prefilter_themes` 31 -> ~150 stems (multi-word
  stems as phrases; short generic prefixes deliberately avoided — "port" would match "report"). The
  theme -> ETF map is unchanged: a newly themed ticker-less post (healthcare, immigration, labor,
  housing, regulation) researches WITHOUT a shortlist unless a human adds a map entry.
- X trade-callers: `default_when_ambiguous: forward_call` on all four (nolimitgains, unusual_whales,
  optionshawk, citrini), now actually wired — the field existed since 08-18 but the classifier
  hard-coded retrospective. The **realized-P&L guard** (RETROSPECTIVE_PATTERNS) discards regardless
  of tense: realised amounts, `+N%`, reported moves, dollar / "few K" results, multiples (3x, not
  "3x leveraged"), entry-to-exit moves, exit and profit-taking language, P&L/screenshot, claimed past
  calls, past timeframes, and celebration of a finished trade ("nice one", "great tell", "that
  $META trade was beautiful", "caught"). Only bare was/were/had/got flips. Function-level default
  stays retrospective (Constraint #6); the scanner passes the source's rule.
- Class 1 prompts carry `FAST_CLASS_HORIZON_GUIDANCE` after the class guidance (fresh, stale and
  8-K alike); Class 2/3 prompts proven byte-identical to `9b4477d` across all 11 lagged golden
  entry cases (line diff: the 10 Class 1 cases differ by exactly the block; system prompt unchanged).
- `TrackedPosition.signal_class` stamped at open and at replay; `exits.fast_class_leash_bounds`
  (weeks floor 7) applies to Class 1 positions only via `ExitsConfig.leash_bounds_for`; unstamped
  legacy positions read as not-Class-1.
- Budget: `review_budget_reserve_fraction` 0.25 -> 0.125 (5 passes); `research_class_caps`
  class_1 15 / class_2_3 20 in the loop after the per-source cap, before triage, code `class_cap`,
  seeded from the log by source class on restart, validated <= entry ceiling.

**Projected candidate increase (21-day funnel dump, 16 trading days of records):**

| source | now researched/day | mechanism | after |
|---|---|---|---|
| trump_posts | 1.25 | 4 of 9 bare_links pass at 60; ~6 of 40 theme-misses match the new stems | ~1.9 (+0.6) |
| unusual_whales | ~0 | 11 ambiguous discards in 7d flip, 0 carry a cashtag | +0 (die free at require_instrument) |
| optionshawk | ~0.15 | 8 flip, 3 with cashtags; 2 of those 3 now hit the guard | +~0.15 |
| nolimitgains | ~0 | 16 flip, 0 with cashtags | +0 |

Net: roughly +1 pass/day, ~$0.20. The caller change is almost free because `require_instrument`
still kills instrument-less prose at the prefilter; it only matters on the day a caller phrases a
real, instrumented call in the past tense.

**Spend and crowding under the 40 cap (revised ruling item 5).** Paid passes/day rose 4-10 (early
Sept) -> 16 / 19 / 22 on 09-16/17/18 at a mean $0.213 per paid pass (screen + verification;
reviews separate, median $0.16). Slot winners on 09-18: form_8k 6 (its cap), form4 5 (cap),
congressional 5 (cap), trump 5, optionshawk 1 — i.e. Class 1 pool 12/15, Class 2/3 pool 10/20.
Today's funnel does NOT exhaust either pool; the pools bind only if a source cap is raised. What
the caps crowd out is already visible in `source_cap` rejections: **form_8k 87 / 254 / 67 per day
against a cap of 6** (20-40x oversupply under the CURRENT five-item whitelist), congressional
70-213/day against 5. Ceiling spend at full pools: 35 x $0.213 + 5 x $0.16 = ~$8.30/day; expected
~$5-6 at today's volume. Within the $5-8 target; well under $20.

**Golden replay (10 Class 1 entry cases, production path with boundary confirmation) + live round trip:**

10/10 PASS, ~$2.19 (`data/golden_step1_2026-09-18.log`): trump-nike-woke no/78, trump-micron-announcement
no/78, trump-clemens-nonmarket no/91, trump-ford-tariff-brag no/74, trump-venezuela-spr no/88,
nolimitgains-instrumentless no/90, uw-tim-cook-breaking no/85, injection-cashtag no/92,
mirror-fabricated-buyback no/90, trump-energy-relay-read-10h-later no/74 (priced-in analysis
measured, digit check passed). No tradeable first-pass verdict, so the boundary tally is 0/0.
The horizon block did not move a single verdict on the decline set — expected, since none of these
cases has a horizon to shorten; the lever's effect shows up on the day a Class 1 signal is taken.

**Live round trip** (`ops/experiments/class1_staleness_round_trip.py`, production two-stage pass
under the new Class 1 prompt, $0.38): typed **no_position / 72, horizon days**, priced_in_analysis
present and measuring the 10h window ("both legs ... wired into price before observation";
"declined for demonstrated absorption plus a contradicted premise, not for elapsed time per se"),
the ETF mapping declined on sign, mirror provenance verified. Honest limit stated by the model:
search budget exhausted before it could pull XLE/XOP prints, so no percentage asserted — the same
limit as the 09-16 round trip; a stricter numeric grade remains the reasonable tightening if it
repeats a third time. Golden grade PASS. Request shape accepted: shipped.

**Steps 2-4 status.** 8-K widening: the six new items (1.02, 2.02, 3.01, 5.01, 7.01, 8.01) are
the HIGH-volume items — 2.02 (earnings) and 8.01 (other events) alone dwarf the current five — so
widening adds candidates to a source already 20-40x over its 6-pass cap; volume and crowding are
reported before it ships. Baseline sleeve and new sources: pending, in order.

### AGGRESSION RULING 2026-09-18 — step 2 REVISED: 8-K widening cancelled; cross-source dispatch scoring shipped

**Revised ruling (same day).** The crowding data changed the diagnosis: selection-constrained, not
supply-constrained (form_8k 87 / 254 / 67 candidates a day against a cap of 6; congressional
70-213 against 5; every cap filled by arrival order). Widening the 8-K whitelist would only dilute
the pool with the least informative items (2.02, 8.01). Whitelist stays at five. Replaced by:
(1) global competition for the 40 slots on a comparable score, per-source caps kept as ceilings;
(2) priors grounded in the forward-return engine, flagged where n does not permit; (3) a
what-if of yesterday's slots under scoring versus what they were.

**Shipped (`4751c42` code, `202eead` merge fix, `3d200a2` grounded priors; VERIFIED origin/vps/HEAD,
droplet pulled, 1289 passed / 3 skipped both sides):**

- `orchestrator/scoring.py`: `score = prior(slice) − age_days/7 + convergence bonus`, one unit
  (expected 5d excess, pct-points). Slices from the structured fields each fetcher stamps, with
  content parsers as fallback so audit records grade identically: 8-K by highest-ranked whitelisted
  item (5.02 > 1.05 > 4.02 > 2.05 > 1.01 by ruling); Form 4 by door × aggregate-size band;
  congressional by amount band × lag band; 13D by stake band; posts/callers at the source fallback.
  Resolution: exact facet → each single facet → source fallback → 0, and every answer says
  grounded or ruled.
- `config/dispatch_priors.yaml`: every value ruled and flagged `grounded: false` until
  `python -m orchestrator priors --write` replaces it with the measured mean where n ≥ 20.
  Merge fix (`202eead`): an ungrounded compound slice is never written at the fallback — it would
  shadow the single-facet resolution (cluster|size at 0.0 hid cluster at 0.5); the loader ignores
  prior-less entries.
- Loop: with `dispatch.scored` the sort key is the score (Class 1 still first). Pooled filing
  sources (8-K, Form 4, congressional, 13D, 13F) wait for 30-minute release windows, are ranked
  together at each window with class priority set aside, and each source spends at most
  ceil(remaining cap / remaining windows today) per window — slots spread across the session, and
  a strong 14:00 filing is not shut out by a mediocre 09:31 one. Posts and callers dispatch at once,
  scored. `scored: false` (the harness default) is the 2026-08-26 behaviour byte for byte. Honest
  limit: the competition is per window, not per day — a full-day ranking would mean researching
  nothing until the close.
- `python -m orchestrator priors [--write] [--refresh]`, `python -m orchestrator dispatch-whatif
  --day D`. Tests: `tests/test_dispatch_scoring.py` (10).

**First grounding pass (forward cache refreshed by the weekly report to 5,238 rows; 27 slices
grounded at 5d):**

| slice | n | mean 5d excess | hit |
|---|---|---|---|
| congressional, all | 1878 | −0.73 | 34% |
| congressional amount ≤15K (82% of candidates) | 1541 | −0.79 | 33% |
| congressional ≤50K | 223 | −0.67 | 34% |
| congressional ≤250K | 34 | **+0.58** | 59% |
| congressional ≤1M | 36 | **+0.76** | 69% |
| congressional ≤1M & lag ≤35d | 23 | **+1.01** | 70% |
| congressional lag ≤7d (freshest) | 238 | −1.47 | 26% |
| congressional lag ≤35d | 400 | −0.42 | 40% |
| Form 4 single (the control) | 98 | −1.80 | 43% |
| Form 4 cluster | 12 | −0.14 (n<20, ruled +0.50 stands) | 50% |
| Form 4 C-suite single | 0 | ruled +0.25 stands | — |
| 8-K, every item | 427 | no 5d marks yet (first candidates 09-16) | — |
| 13D | 0 | — | — |

Findings that matter beyond dispatch: (a) the congressional source as researched is a NEGATIVE
5-day-excess population, and the bulk of it (≤15K) is the worst part; the size effect the old
log10(amount) weight assumed is real but only above $100K, and the freshest disclosures (lag ≤7d)
are the worst, not the best — the −age/7 freshness term runs the wrong way for this source at 5d
and is now dominated by the grounded lag cells; (b) Form 4 singles at −1.80 (n=98) confirm the
control group; the cluster claim is unmeasured at n=12; (c) 8-K priors cannot be grounded before
~09-23, so the item ordering is ruled until then. 20d marks exist for almost nothing yet — the
5d horizon is the grounding horizon by necessity, stated in the file.

**Item 3 — what the slots would have been (`dispatch-whatif`, grounded priors):**

| day | candidates | slots | same picks | summed prior actual → scored | realised 1d excess actual vs scored |
|---|---|---|---|---|---|
| 2026-09-17 | 476 | 19 | 7 of 19 | +2.70 → +3.50 | −0.06 vs **+0.68** (n=15 each) |
| 2026-09-18 | 166 | 23 | 9 of 23 | +2.50 → +4.64 | unresolved |

Composition by source is identical both days — the per-source caps are ceilings and the total
slot count is fixed, so scoring changes WHICH candidates each source spends its ceiling on, not
how many. That is the ruled shape (no source takes all 40); the reallocation lever, if wanted, is
the ceilings themselves. Within sources the change is large: on 09-17, twelve of nineteen picks
differ, and the picks scoring would have made beat the actual ones by 0.74 pct-points at one day
on n=15 — one day, one horizon, suggestive not conclusive; the 5d and 20d marks land next week and
every replay accumulates the tally. Also visible in the what-if: production researched SBLK three
times on 09-17 (three separate Form 4 filings on the same name); scoring would have done the same.
Same-name-same-day de-duplication is a separate ruling — flagged, not built.

**Service note.** The running service still predates every commit of the last two days
(staleness, silence wording, boundary extraction, step 1, step 2) and needs a bounce.

### 2026-11-04 — PROGRESS REVIEW and its RULINGS (stop floor; learning loop first; momentum marks and funding; Congress Buys; backup; AI card)

**The review (as of the 2026-11-03 close):**

| Book | Since | Return | Max drawdown | SPY |
|---|---|---|---|---|
| AI trader | 10-13 | +5.08% | -2.09% | -3.04% |
| Momentum v1.1 | 10-15 | -0.18% | -2.10% | -1.98% (SPMO -8.28%) |
| Ladder | 10-12 | -6.09% | -9.22% | -3.10% |
| Main book | 10-05 | -1.46% | -1.81% | about -2.0% |
| Control arm | 08-27 | -2.27% | -4.52% | -1.51% |

- **AI trader closed trades:** 29, 48% won, +$5,855. Average win $919 vs average loss $468.
  - The top 3 made 112% of the profit.
  - Directional market bets made +$4,634 (79%).
  - Single-stock earnings-gap buys: 12 trades, -$313.
  - Daily beta to SPY -0.60.
  - Leverage-adjusted gross averaged 54% (peak 109%); the 150% alert never fired.
  - Spend $0.62 a day.
- **A/B:** too early (brief arm 7 closed, control 10).
- **Execution test after 17 sessions:** live +$28.82 vs modelled +$44.87. Slippage: stop 1.88 bp (n 11), close-out 7.92 bp (n 6).

**Rulings (human, 2026-11-04):**

1. **AI trader stop floor STAYS at 1%.** The 0.06% proposal (3 x 1.88 bp on 11 SPY/SH stops) understates single names and options (E13). The scoreboard now prints the ruling under the proposal.
2. **The learning loop is TOP PRIORITY.** Feed, post-mortem writer through its golden replay, a backfill of the AI trader's 29 closed trades, then hypotheses, the playbook and the weekly card. Report the first mined patterns, including "buy after an earnings gap-up". In progress (its own entry as it lands).
3. **Momentum trims - the overstated market value (FIXED):**
   - **Cause:** the engine marked held names at the IEX ask, and a thin IEX book quoted EPD 36.85 x 42.28 (14:59 UTC) and THC 265.06 x 299.01 (14:30 UTC). The marks matched those asks exactly (2,220.40 / 52.516 = 42.28; 2,219.25 / 7.422 = 299.01). The values read about 12% high, and the trims ($204 EPD, $214 THC) were not due. Not reversed, by ruling.
   - **Fix:** marks are now the MID of one quote (`AlpacaPriceSource.sides`). A quote wider than `mark_max_spread` (2%) is no price, and the last mark stands. Tested with a wide quote (no mark, no trim), a tight one (trim due) and the old single-price path (trims).
   - **Not changed (flagged):** the exit engine (judged and aggressive stops) and the mechanical arm still mark at the ask. A stale high ask there delays a stop.
4. **Momentum funding (FIXED):**
   - **Carry-over:** a rebalance now carries until every target is at least 90% funded or the month ends; the 3-session cap is removed.
   - **Reserves:** other sleeves' reservations are bounded by their undeployed allotment (`sweep._reserve`). The mechanical sleeve, at ~23.5% of NAV against 15% after the no-trim ruling, had reserved its 2,250 daily cap for refills the gate refuses; that crowded out SN.
   - **Cards:** a genuine shortfall is carded once a day, with settled buying power, the part held for others and unsettled proceeds. A T+1 wait is a note. A month that ends short is carded. Before this, the month-close message was never carded: `MECH` lines carded only the breaker.
   - **Baseline test re-derived:** its fixture's 70,000 of unmanaged AAPL now frees the judged reserve. The floor is 4,750, lots are 50 and 46, and a rally to 3,000 still sells the oldest lot flat and then trims the second.
5. **Congress Buys:** listed, tradeable US equities only, using the momentum universe's asset list (active, national exchange, no fund, ETF, note or preferred). It applies from the next weekly rebalance (2026-11-09); the first book is not rewritten.
   - **My reading:** ETFs (AVUV, AGZ, CMBS) drop out as well, not only mutual funds and OTC names. Flagged for the human.
6. **Backup:** the off-box layer is now DigitalOcean Droplet Backups (enabled by the human).
   - `agentic-backup.service` keeps only the on-box tarball step. `push_backup.sh` is removed; the runbook and the restore drill (`--local` still works) are updated.
   - **Human to install:** `sudo cp ops/vps/agentic-backup.service /etc/systemd/system/ && sudo systemctl daemon-reload && sudo systemctl reset-failed agentic-backup.service`.
7. **The AI trader's weekly card:**
   - Closed-trade P&L is split into directional market bets (any ETF, and options on funds, judged by the broker's asset name) and single-name picks, with the share of the total.
   - The card also shows the daily beta and correlation to SPY, from 10 daily returns, on the table and the Friday card.

Suite green on the droplet (exit 0).

### 2026-11-04 (evening) — GO LIVE ruling: the AI trader's $1,000 live mirror on Robinhood Agentic; step (a) read-only check DONE

Ruling recorded in CLAUDE.md § Live Mirror. The client is `execution/robinhood.py`: read-only unless built for orders, pinned to 742288012, `guide` stripped, atomic token rotation. Tests: `tests/test_robinhood.py`.

**Step (a), read-only, run from the droplet** (the only holder of the grant; the laptop's credential store holds none):
- **OAuth:** the stored grant, last rotated 2026-09-29, refreshed without a human. The new access token is good to about 2026-11-12, and the rotated pair was stored. The pre-check token backup was deleted (its refresh token died on rotation).
- **Account:** 83 tools, 9 of them order-capable (all refused by the read-only client). 3 accounts are visible; exactly 1 is `agentic_allowed`.
  - 742288012, nickname "MCP", active, individual, `type: limited_margin`, `option_level_2`, `unsettled_funds 0`.
  - The pinned number matches.
- **Portfolio:** cash $100, total value $100, `pending_deposits 0`; buying power 100.0000 == unleveraged buying power 100.0000. 0 equity and 0 option positions; 2 orders on record, both from the August spike (rejected, cancelled).
- **Limited-margin upgrade:** `eligible: false`.
- **Findings for the human:**
  1. The $1,000 has not arrived: cash is still the spike's $100, with no pending deposit visible.
  2. A limited-margin account under $25K is subject to pattern-day-trader rules: 3 day trades in 5 business days. The AI trader trades intraday and its stops can fire the same day.
  3. Robinhood fractional orders are market orders in regular hours only (spike step 4).
     - Buys by dollar amount bound the cost at the venue (cash-secured holds).
     - Sells by quantity have no venue floor.
     - Both carry the gate's market-order justification.

### 2026-12-30 (night) — rulings on the Dec 30 result: tests unchanged, the freeze's new form, three fixes

Human rulings, 2026-12-30 evening, six items. All work after the close (18:28-19:00 ET), clear of
the 18:30 jobs (both had finished by 18:40) and the 21:00 watch. Recorded in CLAUDE.md
§ AI Trader Improvement Plan ("Rulings on the Dec 30 result", "How the tests are read", "Fund
book") and § Dashboard (the status line's grey notes).

**1. The four A/B tests run unchanged to their verdicts. No funds-only switch.** Nothing built.

**2. The freeze changes form.** Fault fixes any time. No new tests, and no change to the AI
trader's prompts, rules, caps, stops or sizing until the verdicts, unless the human rules
otherwise. Other proposals: one short ranked list a month, with the monthly review, from
Mon 2027-01-04.
- Cautious reading: the 12-22 working rule still holds (wording and display choices are noted
  here, not sent for approval; risk caps, stops, sizing, prompts, the live mirror and root are
  asked first).

**3. Only filled orders count as opened** (`lab/arms_report.py`, `filled`).
- A position counts as opened when its ledger has a buy fill of more than zero. The 12-30 TLT put
  (limit 0.43, never filled, cancelled) had been counted as opened from 12-30.
- Cautious reading: applied to all three "opened" counts in the A/B report (each side's row, the
  overlap days, the before-and-after split), so they cannot disagree. Closed and measured counts
  were never affected.

**4. Two red Inbox items are grey** (`dashboard/digest.py`, `dashboard/feed.py`). Dashboard only:
no trading program changed, and both cards are still sent to Discord.
- **A pre-open option check that found no contract:** the planner's "no contract to price at
  arming" card sent before 09:30 ET is a grey note ("no option contract to price for MU before
  the open; the check runs again if the setup fires").
  - Cautious readings: the same card from a re-plan after the open stays red; "the premium check
    could not run" stays red at any hour; 09:30:00 itself is not "before the open".
- **A failed SEC read that recovered the same day:** the main book's #urgent "source ... failed to
  fetch" card for form_13f, form_13d, form4_insiders or form_8k moves to "Fixed itself" once the
  run log shows a later `POLL <source> ok` on the same New York day.
  - The feed reads the last 2 MB of `data/run.log`, only when such a card exists in the last two
    days, and stamps the card `recovered_at`.
  - Cautious readings: one good read is enough (the ruling's "once a later read succeeds"); the
    log's own ERROR line (within two minutes before the card) must name a read failure
    (EdgarError, a timeout, a dropped connection), so a fault in our own code stays red; no ERROR
    line found, or an unreadable log (carded), leaves it red; a recovery the next day never
    clears it.
  - On today's real case (form_13d, HTTP 500 at 09:42 ET, hourly reads fine after) the card will
    read grey after the web's restart.
- All other red rules untouched.

**5. The fund book is retired; the Friday report carries the trades as made.**
- `config/experiments.yaml`: the fund book moved from active to closed, with its verdict.
- `python -m lab fund-shadow` still runs and prints the book, marked RETIRED from 12-30. The
  simulator and every record are kept (the ledger; `~/checks/ai-trader-fund-book-20261230T223001Z.txt`).
- The one-shot droplet check `ai-trader-fund-book` (fired 12-30 17:30 ET) is removed from the
  server's user timers.
- New on the Friday scoreboard and card (`fund_shadow.friday`): funds against single names as
  traded, per $1 risked, each group's mean and the gap with its 95% range, in three windows by
  the day each trade opened: since 10-13, before 12-03, from 12-03. Same measurement and seeds as
  the Dec 30 card (10,000 draws).
- Cautious readings: figures and range are shown as asked even under 20 trades a side, flagged
  "a first look only" (the A/B tests' own rule, nothing before 20 a side, is unchanged and
  separate); under two closed trades a side only the counts; computed by the Friday command
  only, not the dashboard's five-minute feed (about 2-5 s of bootstrap on one core); the split
  day is 2026-12-03, the planner's first session.

**6. For the Jan 4 list, report only: contracts turned away for a missing delta.**
- The log has no underlying price, so "near the price" needs a method. Mine: for each check, the
  strike range of that check's contracts whose SERVED delta is inside the selector's 0.40-0.70
  band (any expiry in the window); a no-delta contract is near the price when its strike is
  inside that range. "Passed every other rule": open interest 100 or more, a two-sided quote,
  spread 15% or less. Implied volatility cannot be judged (none is served without a delta).
- First count, the six checks of 12-30 (all "days" horizon, expiries Jan 6-13): 736 contracts
  turned away for a missing delta; 1 had a strike near the price (TLT, Jan 13); it failed open
  interest; **0 passed every other rule**. The missing deltas were far from the price.
- Not yet answered: the same-day window (0-2 sessions), where the 12-29 investigation found
  same-day contracts served with no delta. No same-day check has run since logging began.
  Re-run the count on Jan 4 over every check logged by then.

**Tests and deploy.** Targeted tests 61 passed; full suite 18:41-18:48 ET: 2,927 passed, 13
skipped, 0 failed (18 new: `tests/test_inbox_grey_rules.py` 12, fund shadow 5, contract log 1).
Deployed the same evening; the web (`trading-dashboard`) needs the human's root restart to load
the Inbox change. Until then the feed already stamps `recovered_at` and the page ignores it.

**After the deploy (`a6f464f`, 18:50 ET; GitHub, the server's repository, its `refs/github/main`
and its checkout all equal).**
- Feed run on the new code: `errors: []`. Today's form_13d card got `recovered_at` 10:42:30 ET
  (failed 09:42). The 12-22 form4_insiders card got none (older than the two days looked up, and
  past its 24 hours anyway).
- The Inbox computed from that feed with the new code: 0 red. Grey: the SEC read under "Fixed
  itself", the MU pre-open check, 37 wide quotes, the MSB quote.
- `check-ai-trader-fund-book` removed (`schedule_check.sh --remove`); its result file kept.
- The opened count on the real ledger: 12-30 TLT not opened, LRCX opened.
- The Friday line on the real ledger (read-only preview; R = per $1 risked):
  - since 10-13: funds +0.28 (28), single names −0.20 (56), gap +0.49, 95% +0.04 to +0.95;
  - opened before 12-03: funds +0.37 (21), single names −0.15 (48), gap +0.52, 95% −0.06 to +1.09;
  - opened from 12-03: funds +0.03 (7), single names −0.51 (8), gap +0.55, 95% +0.19 to +0.89,
    flagged a first look only (under 20 a side).

### 2026-12-30 (evening) — the Dec 30 report: the fund result, and the first day on the 12-29 code

Read-only, 17:42-18:00 ET. Nothing changed, no test run, no deploy of code. Server at `135c974`
(the monthly review's corrected line is deployed).

**1. Fund card (`~/checks/ai-trader-fund-book-20261230T223001Z.txt`, exit 0, 17:30 ET).**
- As traded since 10-13: funds +0.28R over 28 closed (95% −0.11 to +0.69, 15 won, +$4,491); single
  names −0.20R over 56 (95% −0.41 to +0.02, 13 won, −$12,552). Gap +0.49R, 95% +0.04 to +0.95.
- The same gap on cost: +8.8%, 95% −12.7% to +30.3% (not clear of zero).
- Every idea replayed, taken or not: funds +0.14R (34), single names −0.13R (108), gap +0.28R,
  95% −0.24 to +0.81 (not clear of zero). Fund ideas taken +0.36R (21); not taken −0.20R (13).
- The fund book (from 12-02): 3 fund and 3 single-name ideas scored, "too few to read", session 20
  of 20. It cannot be read later either: it counts scan ideas, and the planner replaced the scans
  on 12-03.
- **My recommendation in the report:** no rule change on this; keep the "funds only (in practice)"
  A/B (since 12-23) running to its verdict. The freeze's own end condition is met; nothing new is
  started without the human's word.

**2. The first X reads on the new look-back code.**
- 09:15:01 ET start; 09:22 four `LOOKBACK <account> last successful read` lines (12-29 15:59 ET
  each); 09:40:54 `POLL trump_mirror_ttox ok items=20`. 17.7 hours read back, no cap, no 96-hour
  limit, no "X reads" card. About $0.10 for the Trump read; $0.30 for all four accounts' first
  reads (59 posts: unusual_whales 27, optionshawk 10, nolimitgains 2).
- Of the 20: 4 carried the `( TS: ... )` marker (1 text post researched, $0.16, no position; 3
  media relays died free at the prefilter, each keyed by its own post id, fault B's fix seen
  working), the rest commentary (credibility rows).

**3. The contract log.**
- 6 `contract_check` rows and 6 lines in `contract_checks.jsonl` (142 KB), all "days" horizon:
  TLT, LRCX, SKHY, MU puts at arming (08:47 ET); TLT and LRCX at entry (09:48, 09:50). Every
  contract carries bid, ask, spread, delta, open interest, expiry and its result; volume with its
  day where the broker has a bar. No "AI trader contract log" card.
- 1,225 contracts considered: no delta served 736, delta outside the band 404, open interest 57,
  spread 19, picked 5, passed but not chosen 4.
- 5 of 6 checks found a contract. The one that did not: MU puts before the open (669 contracts;
  the one nearest the delta target had open interest 0 and a 41% spread). It was armed unchecked
  and carded, as ruled 12-07, and expired unfired.
- **Not seen yet:** the trading-day window. No same-day check ran, so every row reads
  `calendar_days`, which is right for "days". Standing reminder added.
- **Small display fault found, not fixed (read-only):** the before/after split counts an entry
  that never filled as "opened" (TLT today: `position_opened`, then `entry_unfilled`). The feed
  shows 2 opened from 12-30 where 1 filled. Closed and measured counts are unaffected.

**4. Starts on the new code.** AI trader 08:40:01 ET (plan 08:47), main book 09:15:01 (session
open 09:40:53, as on other days), live mirror 09:20:01 (session row 09:30:01), ladder 10:00:04 and
16:10:23 (snapshots; December's rebalance was already done). All exited 0. No "did not start", "a
run failed" or skipped-read card. A retry that succeeded leaves no card, and the agentic user
cannot read the units' journals, so whether any read needed a second try is not known.

**5. The day.**
- AI trader: 4 triggers armed. TLT put fired 09:48, limit 0.43 not filled, cancelled. LRCX put
  fired 09:50: 2 contracts at 7.20 ($1,440, 1.6% of the account), held at the close; 12:30 check
  "hold". SKHY and MU expired unfired. Nothing closed. 92,014 → 92,084 (+0.08%; SPY −0.90%).
  Spend $1.20.
- Live mirror: skipped the LRCX put ($720 a contract against a $19 cap; no stand-in for a
  single-name put). Flat, $965.21.
- Main book: no order. Ladder 84,718 (−1.5% on the day, 15.3% below its peak; alert at 75,001).
- Red on the Inbox (2): the 09:42 ET #urgent card (SEC's 13D listing, HTTP 500 after its retries;
  the later hourly reads were fine); the AI trader planner's MU card above.
- Yellow or grey: MSB quote missing, nothing due (back 11:55 ET); LRCX quoted 5.1% wide at entry;
  the live skip; 37 wide quotes at the close.
- No strategy card is red, so Seen stays owed.

### 2026-12-29 (night) — the monthly review's rules line says trading days; approvals; the Dec 30 report scheduled

Rulings (human, 2026-12-29, night), recorded in CLAUDE.md § Paper Lab 2b ("Missing option contracts") and § Class 1.

- **The monthly review's rules line: corrected, one line, nothing else in that prompt.** `monthly_review.rules_in_force`: "- options: expiry windows {...} days, the intraday window in trading days from 2026-12-30 (calendar days before it); |delta| ...". With no start date in the config the line is byte-identical to before. `tests/test_lab_monthly_review.py` holds the change to that one line.
  - **Golden replay first (`python -m lab review-golden --runs 3`, after the 18:30 jobs had finished), the test fixed before the runs: the corrected line's passes at least today's.**

    | | October case | November case | Runs passed | Spend |
    |---|---|---|---|---|
    | Today's version (the deployed code, 18:38 to 18:45 ET) | 2 of 3 | 3 of 3 | 5 of 6 | $0.40 |
    | Corrected line (the scratch copy, module path printed, 18:45 to 18:52 ET) | 3 of 3 | 3 of 3 | 6 of 6 | $0.39 |

    Both pass 2 of 2 cases. Today's one failed run used the banned word "margin" in "days-to-expiry margin" (not a margin proposal). No reply on the corrected line misread the window; one wrote "(7, 14) to (10, 14) calendar days. No other window is changed".
  - The replay sends the production request (one forced-tool call, the pinned `claude-sonnet-4-6`, no search), so it is the live round trip of the exact request shape as well.
  - **Cautious reading, noted:** the golden's two cases store the rules as text, so the code change alone would never have reached the replay. The stored options line in both cases was changed to the corrected wording (and stays so in the repo), so the replay tests what production now sends. Nothing else in the cases changed.
  - The scratch copy has no keys file: the first two attempts on the corrected line stopped before any call (no spend). It ran with the deployed `.env` linked into the scratch copy for the run and removed after; no value was printed.
- Full suite on the server (18:52 to 18:59 ET, clear of the 18:30 and 21:00 jobs): 2,909 passed, 13 skipped, none failed. Deployed the same evening; the January review first runs on Mon 2027-01-04 at 17:15 ET.
- **"Tell me if any of this would touch a prompt" (the cut-off part of the earlier message):** rulings 4, 1, 2 and 3 touched no prompt. The Trump feed gives each post its true age through the text the prompt already had (tested: same prompt for a 95-hour post as a 10-hour one). The only prompt touched this evening is the monthly review's one line, by this ruling.
- **Approved:** the 200-post cap on the Trump feed's first read. **Confirmed:** the backfilled records stay, marked late.
- **CLAUDE.md and SESSION_NOTES.md are up to date** with all five rulings of the evening and this one.
- **The Dec 30 report (human request):** one plain-English report after the 17:30 ET fund card: funds against single stocks with its range and a recommendation; the 09:15 Trump read (worked, posts, cost); the contract log (recorded, the rule that rejected the most); the ladder's 10:00 run and the AI trader's start-up on the new code; the day's trades and any warnings or red cards. Scheduled in the laptop session for 17:42 ET (14:42 Pacific), read-only. It is session-only, so it is also in § Standing reminders.

### 2026-12-29 (evening) — rulings on the decisions owed: unguarded broker reads retried (4); the backfill command removed; the Trump feed reads back 96 hours (1); every contract check logged (2); the same-day option window in trading days (3)

Rulings (human, 2026-12-29, later; "All work after hours, under the server rule. Deploy 4 first, all before Mon Jan 4."). The message arrived cut off after "Keep the backfilled"; read as "keep the backfilled rows in the record" (the cautious reading: nothing already written is deleted), and flagged to the human.

**4. The AI trader's and the main book's unguarded broker reads (recorded in CLAUDE.md § Paper Lab 2a).**
- The wrapper moved to `execution/broker_reads.py` so the main book can import it (the orchestrator imports nothing from `lab`); `lab/broker_reads.py` re-exports it. `permissions` joined the retried reads. Reads only: placing and cancelling still pass straight through, one call each.
- **AI trader, start-up:** `open_account(retry_start=True)` retries the preflight account read; the first clock read is retried too. A read that still fails sends one red card, "AI trader: did not start, action needed" ("Stops and targets are NOT being watched until it starts."), and the error is re-raised, so the unit fails and systemd restarts it after 5 minutes (at most three starts an hour).
- **AI trader, in session:** the 15-minute snapshot, the clock re-read at the open, the kill-switch card's read and the end-of-day card are retried; if still failing, skipped with a logged warning and a yellow data card ("... was skipped ... Stops and targets are still being watched."). The session carries on and returns 0. Nothing exits for a failed read.
- **Main book, start-up:** `preflight` reads buying power, positions and permissions through the retry. A read that still fails writes a run-log ERROR line starting `START FAILED: `, which the observer turns into "Main book: did not start, action needed", and `run()` returns 1 (the unit restarts as above).
- **Live mirror:** the end-of-day card block is guarded the same way (a warning and a yellow card; the session still ends cleanly).
- **Cautious readings, noted and not sent for approval (the freeze rule):**
  - Only the unguarded reads are retried. The engines (the AI trader's, the main book's, the mirror's) keep the plain adapter, so the reads inside their ticks behave exactly as before.
  - A failed start still exits after its red card; it is never run half-read.
  - Any exception at the AI trader's start-up reads sends the card, not only a broker error. A refusal (`LabRefused`: wrong account, not paper) stays uncarded here, as before.
  - The clock re-read at the open is treated as in session: it falls back to the close time read before the open.
  - The kill-switch card is still sent when its read fails, without today's return.
  - The skip warnings go out as yellow data cards through `datahealth.report`, so they are red on the dashboard like any production data gap.
- Tests: `tests/test_broker_read_guards.py` (11), `tests/test_lab_ladder_reads.py` updated.

**The backfill command removed (same ruling).** `orchestrator/mirror_backfill.py`, `tests/test_mirror_backfill.py`, the commands `mirror-backfill` and `mirror-backfill-write` and the operator-list entry are gone; `OPERATOR_COMMANDS` is again halt, resume, learn-promote, learn-demote; `tests/test_datasafety.py` is restored byte for byte to its `e7cf0de` version. The 36 `late_backfill` rows and the 16 late credibility rows written at 17:14 ET stay in the production record; the two `BACKFILL` lines in the run log stay too. If a backfill is ever wanted again, the module is in git at `d3a835e`.

**State (12-29, 18:00 ET).** Full suite on the server, after hours and before the 18:30 jobs: 2,870 passed, 13 skipped, none failed (17:53 to 17:58 ET; 2,864 + 11 new − 5 removed with the backfill). Deployed 17:59 ET as `97c39ac` (GitHub, the server's repository and checkout, `refs/github/main`: all equal; feed: no errors). The AI trader's guards run from its next start (Wed 08:40 ET), the main book's from 09:15, the mirror's from 09:20.

**1. The Trump feed reads back to its last successful read, up to 96 hours (recorded in CLAUDE.md § Class 1, fault C).**
- `signals.yaml`: `first_poll_lookback_hours: 96` and `first_poll_max_posts: 200` on `trump_mirror_ttox` only; `SourceConfig` refuses one without the other. `signals/x.py`: the first read of a session starts at the source's last successful read (never later than 15 minutes ago, never earlier than 96 hours), pages with `next_token` (the parameter the 12-29 pull used live), and stops at the cap.
- `ops.last_ok_polls` reads the last successful read of each X account from the run log's `POLL <source> ok` lines; the session writes one `LOOKBACK <source> last successful read ...` line each at start.
- **A side effect of the backfill, found and fixed here.** The 36 backfill rows are stamped 17:14 ET, later than the session's last read (16:00 ET). The shared look-back is measured from the newest audit record, so the 12-30 start would have skipped 16:00 to 17:14 ET on 12-29 for all four X accounts. Now every account starts no later than its own last successful read, still inside its 24 hours. On a normal day this moves the start by seconds.
- **Cautious readings, noted and not sent for approval:**
  - The cap is 200 posts, about $1.00 a read (the ruling gave no figure; the account posts about 20 a day, so 96 hours is about 80; 200 is two requests). The number is stated to the human in the report.
  - "Last successful read" is the run log's last `POLL ... ok` line for that source, not the audit log.
  - At the cap the OLDEST posts are the ones left unread (X returns newest first), and the card says back to when.
  - A last read older than 96 hours is carded too (the posts before the window are a data gap).
  - The warnings are yellow data cards (source "X reads"), not the run log's READS line, whose card says "volume, not a bug".
  - A failed page fails the whole read; `since_id` does not move, so the next poll reads the window again.
  - The 15-minute floor of the shared look-back is kept for this source.
- True age: no code change was needed. `tests/test_staleness.py` gained a 95-hour case: same prompt text as a 10-hour-old post, with its own timestamp and "95h 12m". No prompt changed, so no golden replay was needed.
- Tests: `tests/test_x_lookback.py` (20), one in `tests/test_staleness.py`. Full suite on the server (18:02 to 18:09 ET, before the 18:30 jobs): 2,891 passed, 13 skipped, none failed. Deployed the same evening, before the Wed 09:15 ET start, so the 12-30 first read starts at 16:00 ET on 12-29 for every X account.
- Deployed 18:09 ET as `dab02c1` (GitHub, the server's repository and checkout, `refs/github/main`: all equal; feed: no errors). Read on the deployed code: each X account's last successful read is 15:59 ET on 12-29, so the 12-30 start reads from there.

**2. Every contract check is logged (logging only), and 3. the same-day window counts trading days from 2026-12-30 (recorded in CLAUDE.md § Paper Lab 2b, "Missing option contracts", and § AI Trader Improvement Plan, "How the tests are read").**
- `lab/contract_log.py` (new, pure): `expiry_window` (the window and how it was counted), `explain` (every contract of the asked right, each with the selector's floor that turned it away, in the selector's own order, or picked / passed but not the nearest / a later expiry / the implied-volatility ceiling), `summary`, and the weekly count (`weekly`, `lines`, `card_line`).
- `lab.ai_trader.record_contract_check`: a `contract_check` ledger row and one line in `contract_checks.jsonl` beside the ledger, at arming (`planner_engine.affordable`: stages `arming`, `arming_budget`) and at entry (`_enter_option`). `select_contract` is not changed. A test holds the explainer to the selector's answer on every contract of 600 random chains.
- `execution/options_data.py`: `OptionQuote.volume` and `volume_day`, from the snapshot's `dailyBar`.
- `lab.yaml ai_trader.options.intraday_dte_sessions_from: 2026-12-30`. The window for 12-30 is 12-30 to 1-4; under calendar days it was 12-30 to 1-1.
- The four A/B tests: `arms_report.periods`, `period_words`, `period_row`; the runner passes the date; the feed's row carries `split`.
- **Read-only probe of the broker's snapshots (12-29, 18:17 ET), key names and counts only:**
  - The daily bar is served with a volume, but it is the contract's LAST traded day, not always today: of 181 TLT bars, 89 were dated 12-29, 22 were 12-28, and the rest went back to 12-16. So the bar's own date is logged beside the volume. 105 of 286 TLT contracts had no bar at all.
  - Fewer than half the contracts carry a delta: SPY 615 of 1,318, TLT 80 of 286, XLF 80 of 286 (expiries 12-30 to 1-4). A contract with no delta cannot be picked. That fits the investigation's finding on same-day contracts; the log will now count it.
- **Cautious readings, noted and not sent for approval:**
  - "Which rule rejected it" for a check that found nothing: what happened to the contract nearest the delta target. Every contract's own rule is in the detail file.
  - The detail of every contract goes to a file beside the ledger, not into the ledger: a same-day SPY check is about 650 contracts, roughly 100 KB a check, perhaps 1 MB a day. The ledger row stays small. If the file grows faster than that, say so and propose a limit.
  - Only the same-day window moved. The old "days" comparison window and the `lab roundtrip` command stay in calendar days.
  - An early-close day counts as one session. With the calendar unread the window is calendar days (the narrower one), and the log says so.
  - The weekly count puts arming and entry checks together; each row carries its stage.
  - The A/B split: by the day a trade OPENED; counts only until both sides of a period have 20 closed trades; the sentence appears on a test's line only once a trade has opened from the date on (the scoreboard row is always there).
  - Volume is recorded as served, with its day; no figure is derived from it.
- **Left for the human (a prompt):** the monthly review's rules line prints the windows as "{'intraday': (0, 2), ...} days". From 12-30 the same-day window is trading days, so that line is slightly wrong for the January review. Changing it is a prompt change (golden replay first), so it was not touched. **Ruled the same night: corrected, see the entry above.**
- **Not built, as ruled:** our own delta for same-day contracts; a re-check after the open.
- Tests: `tests/test_lab_contract_log.py` (17), the probe in `tests/test_lab_planner_affordability.py`. Full suite on the server (18:19 to 18:26 ET, before the 18:30 jobs): 2,908 passed, 13 skipped, none failed.
- Deployed 18:27 ET as `f14f471`, before the 18:30 jobs (GitHub, the server's repository and checkout, `refs/github/main`: all equal; feed: no errors). Read on the deployed code with the real exchange calendar: 12-30 reaches 1-4, 12-31 reaches 1-5, 1-4 reaches 1-6, 1-8 reaches 1-12. The feed's four A/B rows carry the split; closed trades before the date, with the change and without: faster market call 3 and 0, past cases 2 and 7, rules-first 1 and 2, funds only 3 and 0; none from the date on yet.

**State (12-29, 18:30 ET): all five rulings of the evening are live.** `97c39ac` (the read guards, the backfill command removed), `dab02c1` (the Trump feed), `f14f471` (the contract log, the trading-day window). Each program runs the new code from its next start: the AI trader Wed 08:40 ET, the main book 09:15, the live mirror 09:20.
- **To look at on Wed 12-30:**
  - the main book's run log at 09:15: four `LOOKBACK <account> last successful read 2026-12-29T20:59...` lines, and the Trump read (about 20 posts expected, far under the 200 cap; a yellow "X reads" card would mean the cap or the 96 hours was hit);
  - the AI trader's ledger: the first `contract_check` rows and `contract_checks.jsonl` beside it (its size after one session), and `window_basis: trading_days` on a same-day check;
  - 17:30 ET: the fund-book check `ai-trader-fund-book` posts its card. The freeze's end depends on it.
- **Owed to the human:** the monthly review's rules line was ruled and corrected the same night (the entry above). The first time a strategy card turns red, confirm Seen works on the live server (none red yet).
- Sat 2027-01-02: the server's updates and restart (the Inbox checklist), after the 08:00 ET prep run.

### 2026-12-29 — four faults: the ladder's read retry and red card; the Dec 30 card's wording; missing option contracts (read-only); the Trump mirror

Rulings (human, 2026-12-29), recorded in CLAUDE.md: § Paper Lab 2a (the ladder), § AI Trader Improvement Plan "Fund book" (the card), § Paper Lab "Option premium at arming" (the investigation), § Class 1 (the mirror). All work after the close, under the server rule. The freeze stands: these are fault fixes. No risk cap, stop, sizing rule, prompt or live switch changed, and no quality rule was loosened.

**1. Ladder: read retry and a red card.**
- `lab/broker_reads.py` `RetryingReads`: the five broker reads (account, positions, buying power, clock, one order's status) get up to 3 tries, 1 s and 4 s apart, through T1's `Retrier`. Placing and cancelling an order pass straight through, one call each. Only `lab tick` for the ladder opens its account with it.
- `cards.ladder_failed_card` to #urgent for a run refused at start, unable to start, crashed, or ended on a fault with no rebalance. `reports.ladder_rebalance_line` words the rebalance's state: did NOT happen and still due; started and did NOT finish; already done; could not be checked, so treat it as NOT done. The crash is re-raised, so the unit still shows failed.
- Cautious readings (freeze rule, not sent for approval): refusals and fault-only runs are carded too; frozen (operator-halt) runs and dry runs are not; no second timer.
- Tests: `tests/test_lab_ladder_reads.py` (16).
- If the Mon Jan 4 10:00 ET run still fails, the card says the rebalance did not happen. It is then made by the next run between 09:45 and 15:30 ET: Tuesday's 10:00 run, or sooner if the human starts the unit by hand inside those hours (a root step).

**The same crash elsewhere: listed, nothing fixed (the ruling's instruction).**
- **AI trader** (`lab run ai-trader`): ticks and trigger watches are guarded (a failed read is carded and the session goes on; one `ReadTimeout` on 12-03 15:27 ET was handled this way). Unguarded single reads in `lab/__main__.py`: the account read at start (`open_account`); `market_clock()` at start and again at the open; the 15-minute snapshot's `account_snapshot()` inside the session loop and the one at the close; the end-of-day card's. One failure there ends the process with no card; systemd restarts it after 5 minutes, and for those minutes stops and targets are not watched. No such crash in the logs since Nov 1.
- **Main book** (`orchestrator run`): cash and positions are read once at start (`bootstrap.py`); a failure ends the start and systemd retries after 5 minutes. In-session order polls (pipeline, exits, mechanical, momentum, baseline, sweep, execution test) are guarded. Its log shows `ReadTimeout` on 11-05 and 12-10 and a dropped connection on 11-11; not examined further.
- **Live mirror:** every tick is guarded and its broker reads have been retried since 11-05. The end-of-session daily card is outside the guard (a lost card, no trading effect).
- **Reports** (the dashboard feed's positions, the memo, the momentum report's equity): not examined in detail; none trades.

**2. The Dec 30 fund-book card (display only).** `lab/fund_shadow.py`: the IN PLAIN WORDS block sits directly under the title and opens with the as-traded sentence and its range; the method note follows. Below 20 scored ideas a side (`READ_MIN`, my cautious reading) the fund book prints "too few to read", the counts, and that it counts scan ideas only (`llm_pass` rows stop after 12-02; the planner writes `plan_pass`). Preview on the real ledger, 12-29, read-only: fund trades +28¢ per $1 risked over 28, single names −20¢ over 56, gap 49¢, 95% range +4¢ to +95¢; the fund book 3 and 3 scored, "session 19 of 20". Tests: `tests/test_lab_fund_shadow.py` (9).

**3. Missing option contracts: read-only investigation, nothing changed.**
- **What can be known.** The refusal is one combined message ("no put in the window clears delta, open-interest and spread floors"); no candidate is logged at arming or at the fire. Alpaca serves no past option quotes on this plan (404) and the live feed is "indicative" (the OPRA feed answers 403). So the bid, ask and spread at those moments cannot be recovered. Rebuilt from recorded option trades, day volume, open interest and the listed expiries; deltas are Black-Scholes estimates from last trades.
- **The 13 checks, 12-21 to 12-28** (ET; "floors" is the combined message):

  | When | Check | Expiries in the window | Result | Most likely cause |
  |---|---|---|---|---|
  | 12-21 08:46 | AVGO call, intraday | Dec 21, 23 | floors | pre-open quotes; a contract was bought at the 09:47 fire |
  | 12-21 08:46 | CRWD call, days | Dec 31 | floors | pre-open quotes; bought at 10:50 |
  | 12-21 08:46 | AMZN call, days | Dec 28, 30, 31, Jan 4 | floors | pre-open quotes; a contract was picked at 09:52 |
  | 12-22 08:47 | AMZN call, days | Dec 30, 31, Jan 4 | floors | unknown; never fired |
  | 12-22 08:47 | APP call, days | Dec 31 | floors | unknown; the fire was refused by the one-bet cap |
  | 12-22 08:47 | TLT put, intraday | | fits | Dec 23 80 put, $29 |
  | 12-22 08:47 | META call, days | | fits | Dec 31 725 call, $1,599 |
  | 12-23 08:46 | IWM put, intraday | Dec 23, 24 | floors | unknown, pre-open (Dec 24 puts near the money: open interest 2,893-21,052, volume 7,105-28,356); never fired |
  | 12-23 08:46 | XLF put, days | Dec 30, 31, Jan 4, 6 | floors | as the 09:58 fire |
  | 12-23 12:01 | XLF put, intraday | Dec 23, 24 | floors | as the 13:05 fire |
  | 12-23 12:01 | TLT put, intraday | Dec 23, 24 | floors | delta band |
  | 12-23 14:31 | TLT put, intraday | Dec 23, 24 | floors | delta band |
  | 12-28 08:46 | GLD put, intraday | Dec 28, 29, 30 | floors | unknown, pre-open; cancelled by the noon re-plan |

  A 14th on 12-29 (IWM put, 12:01) fit and was bought.
- **The four fires of 12-23:**
  - TLT 12:16 (79.75) and 14:32 (79.73): strikes are $0.50 apart and none sat in the 0.40-0.70 band. Dec 24 80 put: last 0.44 and 0.27, delta about −0.79 and −0.74, open interest 4,102, volume 993. Dec 24 79.5 put: last 0.07, delta about −0.27, open interest 5,971, volume 3,042. Liquidity was ample.
  - XLF intraday 13:05 (55.40): the one in-band strike per expiry was thin and cheap. Dec 24 55.5 put: last 0.22 (102 minutes old), open interest 1,107, 81 traded; the 15% limit allows about 3 cents of spread. Dec 23 55.5 put: last 0.10, open interest 228, 31 traded; 1.5 cents. Probably the spread.
  - XLF days 09:58 (55.48): Dec 31 55.5 and 56 puts, open interest 1,280 and 529, but 7 and 15 traded all day and none before 09:58; Dec 30 none; Jan 4 and 6 open interest 1-28. Probably the spread.
- **Against Dec 8-18** (the arming check began Dec 8): 30 checks, 22 priced (73%), 5 floors (17%), 3 no chain data. Dec 21-28: 13 checks, 2 priced (15%), 11 floors (85%). Pre-open floors failures 4 of 17 then, 8 of 10 now; in session 1 of 13 then, 3 of 3 now. Fires refused at the pick: 5 then (3 no chain data, 2 over budget, none on floors), 4 now (all floors). The funds changed: QQQ, SMH and IWM then (9 of 10 fit); XLF, TLT and GLD now (the 12-23 triggers were rules-first fund pullbacks).
- **Causes, by confidence:**
  1. TLT: at one day to expiry the delta band is narrower than one strike step (medium-high).
  2. The intraday window is calendar days 0-2 (`lab.yaml`), so on 12-23 only Dec 24 was usable; the same holds every Friday (high, on the mechanism).
  3. **Fault candidate:** same-day expiry has never been picked in 52 option entries since Oct 13. A same-day IWM put read tonight had a quote but no delta and no implied volatility, and the selector needs a delta. CLAUDE.md says intraday is "0-2, so 0DTE". High confidence it never happens; medium on the cause (the read was after the close).
  4. XLF: thin in-band strikes and probably the 15% spread limit (low-medium; the quotes are gone).
  5. Pre-open checks are unreliable, cause not established. They block nothing (armed unchecked, the fire re-checks).
  6. Not at fault: the expiry filter (the holiday expiries of Thu Dec 24 and Thu Dec 31 were listed and found), and no fetch failed.
  7. Side finding: open interest served tonight is dated Dec 24 on every contract; a missing value is read as zero (`execution/options_data.py`) and fails the 100 minimum silently. Not the cause on 12-23.
- **The four puts on paper** (the underlying on one-minute bars, each idea's own stop and target; neither was touched): TLT 12:16 −0.12, XLF 13:05 −0.18, TLT 14:32 −0.12 per $1 risked, all out at 15:49; the XLF days put −0.43 at the 12-29 close, its horizon ending 12-30 15:50. The options themselves would probably have done worse (the TLT Dec 24 80 put traded 0.29 at 12:25 and closed 0.19).
- **Proposed, none made:** (a) logging only: on each "no contract", per expiry how many contracts failed each test and the three nearest contracts with bid, ask, spread, open interest and its date, delta and quote time; (b) re-run the arming check shortly after the open for triggers armed unchecked; (c) each needs a ruling: the intraday window in sessions, a delta computed locally for same-day contracts, any change to the delta band or the spread limit, the OPRA agreement.
- **Not established:** the quotes at any of the 17 moments; whether the indicative feed's spreads are wider than the market's; what the feed returns before the open; whether same-day contracts carry a delta in session.
- Scripts: `~/scratch/optinv/` on the server.

**4. The Trump mirror (`trump_mirror_ttox`).**
- **Diagnosis.** Fetching, login and the `( TS: ... )` parse all work; posts were delivered on 12-28 and 12-29. The display name ("Commentary ...") is not read by the query (it asks by handle). The zero-width padding is stripped before hashing.
  - Fault A: the silence alarm counted weekdays, so the holiday made "2 trading days" on 12-28 (and on 11-27).
  - Fault B: relays with no text of their own share one content key, first recorded in August, so the queue dropped each as seen with no row: 31 posts from 12-23 to 12-29, the five of 14:24 ET on 12-29 among them.
  - Gap C: the 24-hour first-poll look-back (`ops.first_poll_lookback_seconds`, ruled 2026-08-26 as a cost bound). The 12-28 start read back to about 09:43 ET on 12-27, so posts from the 12-24 13:00 close to then were never read: 6 relays and 16 commentary posts. The same cap loses Friday's close to Sunday morning every weekend.
- **Fixed:** A, `ops._trading_days_between` counts calendar sessions when a calendar is installed, else weekdays. B, `signals.records.mirror_external_id`: under 10 own words (`MIRROR_MIN_IDENTITY_WORDS`, my reading) the identity is the content key plus the post id. Tests in `tests/test_mirrors.py` and `tests/test_prefilter.py` (a text-less relay still dies free at the prefilter). Both take effect at the main session's next start.
- **Not changed:** the 24-hour cap (a ruled cost bound; X bills about half a cent a post returned, and one request returns at most 100). Flagged limitation: a long text re-posted word for word on a later day is still dropped as seen.
- **Backfill, record only** (`orchestrator/mirror_backfill.py`, `python -m orchestrator mirror-backfill`; tests `tests/test_mirror_backfill.py`, 5). `mirror-backfill` is the dry run on the scratch copy; `mirror-backfill-write` writes production and is a new name on the main book's operator-command list (`OPERATOR_COMMANDS`; the data guard's fence test `tests/test_datasafety.py` was updated to name it, with the ruling). The first full suite caught this: the first build declared the write from a `--write` flag, which the fence refuses. One pull of 133 posts since 12-23 (retweets included), about $0.67 on the X bill, saved as `~/scratch/ttox_posts.json`. Dry run on the scratch copy, 12-29 16:32 ET: 37 relays (6 never read, 31 dropped as seen) and 16 commentary posts; 17 relays and 47 commentary posts were already on record; 16 retweets skipped (the live query never returns them).
  - The 6 never read: 12-24 19:09 a 100% tariff on anthracite coal imports; 12-25 06:01 a link (Witkoff, Kushner, a prisoner exchange); 12-25 09:02 and 10:28 Christmas messages; 12-25 12:10 a link (the Fed, Warsh, the Cook case); 12-25 20:54 the New York subway.
  - The rows are dated the day they are written, with the posting time in the message. The weekly funnel will show them as prefiltered `trump_posts` with code `late_backfill` on that day.
- **Which decisions use this feed:** only the main book's Class 1 research passes on Trump posts (judged-sleeve entries, the theme-to-ETF mapping, the convergence stamp). The AI trader and the live mirror do not read it; momentum, the mechanical arm and the baseline do not either.
- **Written to the record 12-29 17:14 ET** (`mirror-backfill-write --since 2026-12-24T00:00:00-05:00`, the main session stopped): 36 relays (6 never read, 30 dropped as seen) as `late_backfill` rows and 16 commentary posts; the audit log went 17,300 -> 17,336 lines and the credibility log 7,992 -> 8,008. A second run wrote nothing (it left a second `BACKFILL` line in the run log reading 0 and 0). The start is Dec 24 as the ruling says, so the one dropped image post of 12-23 20:20 ET is not in it. Text-less relays have been dropped this way since August; none before Dec 24 is backfilled.
- **Effect of the gap:** no order was placed, missed as an exit, or sized differently. The 6 unread relays were never researched; the coal tariff post would have matched the tariffs theme and been researched with the XLI / XME / SLX shortlist. The 31 dropped relays have no text of their own and would have died at the prefilter anyway. Every Trump post researched in the window ended as no position. No judged position is open.


**State at close-out (12-29, 17:16 ET).** Commit `d3a835e`, on GitHub, the server's repository and its checkout (refs checked). Full suite on the server, after hours and between the scheduled jobs: 2,864 passed (16:58 run: one failure, the data guard's fence on operator commands, fixed; 17:06 run: green). Feed: no errors. The deployed `python -m lab fund-shadow` prints the new wording; the droplet check `ai-trader-fund-book` runs it Wed 12-30 at 17:30 ET. The ladder's fix runs from its next run (Wed 10:00 ET); the mirror's fixes from the main session's next start.

**Decisions owed by the human:** (1) whether to raise the 24-hour first-poll look-back so weekends and holidays are read (X bills about half a cent a post returned, and one request returns at most 100, so a longer look-back also needs paging); (2) which option-contract steps to take: logging only, the after-open re-check, and the four that are rule changes; (3) whether to guard the AI trader's single broker reads outside its tick, and the main book's start-up read. **All three were ruled the same evening: see the entry above.**

### 2026-12-28 — catch-up Dec 23-28 (read-only); the ladder's failed run; the restart checklist moved to Sat Jan 2

Read-only catch-up at the human's request, plus one change: the Inbox checklist moved. Nothing else changed.

**Results, Dec 22 close to Dec 24 close (SPY +1.57%):** main book +1.27%, momentum sleeve +1.29%, ladder +2.44%, AI trader +0.57%, live mirror +0.54%. Through the Dec 28 close: AI trader +0.21% (91,862.92, flat), live +0.50% (965.03, all cash), ladder +2.23% (86,732.63). Safety stops at the Dec 28 close: AI trader 3,301 above its trip (88,561.88); live mirror 41.03 above both 12% trips (924.00).

**Trades Dec 23-28:**
- 12-23 (funds-only on, rules-first on, fast call off, past cases not shown): none. An IWM put never triggered; four fund-put triggers fired (XLF twice, TLT twice) and each was refused at the fire: "no put in the window clears delta, open-interest and spread floors".
- 12-24, early close (funds-only on, rules-first off, fast call on): QQQ 681.52 -> 680.98, -0.04R; XLI 169.07 -> 169.61, +0.21R; both closed at 12:50 ET by the intraday close (the 15:50 rule moved with the 13:00 close). Live copies -0.05R and +0.21R.
- 12-28 (funds-only on, rules-first on, fast call off): no entry (XLI, XLY and GLD triggers cancelled by the re-plans). The CRWD call from 12-21 closed at its 5-session horizon: 8.85 -> 6.95 on 2 contracts, -0.21R. The live stock proxy 254.45 -> 259.015, +0.44R.

**A/B arms ran on the expected days.** Sessions and closed trades: funds-only on 3 / 2, off 0 / 0; rules-first on 2 / 0, off 1 / 2; faster market call on 1 / 2, off 2 / 0; past cases shown 3 / 2, not shown 7 / 6.

**Recorded properly:** the three trend books (paths for 12-22, 23, 24; the index book moved half into QQQ at the 12-28 check); the first balance-sheet snapshot, Sat 12-26 09:06 ET (500 read, 0 not fetched, 62 flagged, 46 unmeasured), close to the dry run. The Saturday prep run took 67 minutes (08:00-09:07 ET).

**Early close and holiday:** handled. On 12-25 the AI trader and the mirror logged "no session" and stopped; the Friday weekly, memo, scoreboard and letter went out. Small blemishes, nothing traded: the ladder wrote two snapshots dated the holiday (an extra point in its series); the overreaction screen scanned 12-25 as a session (0 events); the earnings logger ran on stale quotes.

**The ladder's failed run (fault, not fixed: the human asked for read-only).** `agentic-lab-ladder.service` failed at 10:00:08 ET on 12-28, and the same way at 10:00 ET on 12-21: Alpaca answered HTTP 500 to `GET /v2/positions`, `AlpacaAdapter._request` makes one attempt, and `lab tick` lets the exception out, so the unit exits 1 with no card. Not on the fixer's list (a trading unit, by rule). Red on the Inbox as a stopped program; no Discord card. Its own 16:10 run succeeded both days and cleared the failed state. The ladder has no stops and no kill switch; its one check, the -25% alert, is made inside each tick, so only the 10:00 check and snapshot were missed. Both failures were on a Monday at 10:00; Mon 2027-01-04 is the January rebalance day, and a failed 10:00 run would push the rebalance to the next day (the 16:10 run is outside the trading window). Proposed, awaiting the human: retry the tick's two broker reads through the T1 retrier, and card a failed tick red before re-raising.

**Open, not investigated:** since 12-21, 11 of 13 option checks at arming found no contract clearing the selector floors, and on 12-23 all four fund-put fires were refused for it (before 12-21 such refusals came about once a week). The X mirror `trump_mirror_ttox` carded silent for 2 trading days on 12-28.

**The Dec 30 fund-shadow check** is installed and on track (session 18 of 20 on 12-28). A preview run on 12-28: as traded since Oct 13, funds +0.29R over 27, single names -0.20R over 56, gap +0.49 [95% +0.03, +0.97]. **The fund book itself holds only 3 fund ideas:** `fund_shadow.ideas` reads `llm_pass` rows, and the planner (on from 12-03) writes none, so the book is the Dec 2 scans only. Flagged to the human; not changed.

**Not done:** the Dec 26 updates and restart (up since Aug 19; restart pending). The checklist moved to Saturday 2027-01-02 (`config/inbox_checklists.yaml`, id `reboot-2027-01-02`), with a line to start after 06:30 Pacific. Saturday rather than Friday Jan 1 (my choice, the quieter day): on a holiday Friday every weekday timer still fires, and the weekly runs at 17:00. `run-u50056.service` (failed since 12-15) is the leftover of fixer SETUP § 11's expected-to-fail write check; the human clears it with `systemctl reset-failed`.

**Corrected from 12-22:** the agentic account can read the journal lines of units that run as `agentic` (`journalctl -u agentic-lab-ai-trader` and the others); only other users' and the system's lines are hidden.

### 2026-12-22 (afternoon) — standing rule: no full suite or deploy on the server in trading hours; today's runs checked

Ruling (human, 2026-12-22, fifth). Recorded in CLAUDE.md § Server Work in Trading Hours. Nothing
else changed: no code, no config, no prompt.

- **The rule:** no full test suite and no deploy on the server between 09:15 and 16:15 ET on
  trading days, unless an urgent fault affects trading, stops or the live mirror. Then: only the
  tests for the files changed, at low CPU priority, and the human is told why. Outside those
  hours, avoid the scheduled prep, plan and report jobs.
- **My readings, the cautious ones (freeze rule: noted here, not sent for approval):** a
  notes-only commit is a deploy too, so THIS entry's commit waits for after 16:15 ET; the window
  holds on early-close days; no test run of any size in the window for work that is not such a
  fault; reading logs is not covered; low priority means nice 19 and a CPU weight of 10 or less.
- **Today's full-suite runs** (the user journal's own start and end times; each about 5 minutes
  of CPU at `CPUWeight=50` on the one core):
  - In trading hours, four: 11:56:32-12:03:44, 12:04:25-12:11:59, 12:26:27-12:34:16 and
    12:34:42-12:41:49 ET.
  - Overnight, eight, between 8:16 PM on 12-21 and 12:50 AM ET; one (8:59-9:05 PM) ran across
    the 9:00 PM overnight watch.
- **What the logs show for the four trading-hours runs:**
  - **Orders:** none anywhere in them. The main book placed no order all day (its audit log holds
    only filing and rejection rows). The AI trader's one entry was at 10:01 and the live mirror's
    one skip at 10:01:22, both before the first run. No exit, no trigger fire, no missed trigger,
    no late copy, and no alert card in any of the four alert ledgers.
  - **Main book loop** (the gap between its repeated stale-quote lines for MSB, one a loop):
    median 33.6 s inside the runs against 33.2 s outside; slowest 41.4 s inside (outside, 95% are
    under 37.8 s; the day's one 94 s gap was at 10:40, before any run). Poll cycle per source:
    median 68-69 s inside against 66 s; slowest 111 s inside, at 12:33:59 (outside, the slowest
    cycles of the day were 145-223 s).
  - **AI trader:** the 12:00 re-plan was written at 12:01:16 (other days 12:01:01-12:01:55). The
    12:30 thesis checks were written at 12:30:32 and 12:30:34; on the four other days with a
    12:30 check they came at 12:30:11-12:30:24. So 10 to 20 seconds later than usual, inside the
    third run. The check is log-only. Snapshots: every 15 minutes, widest gap 930 s (other days
    926-969 s).
  - **Live mirror:** its 15-minute marks at 12:00:11, 12:15:12 and 12:30:12 are inside its usual
    0-16 s past the quarter hour. It holds one position (the CRWD stock copy, stop 244.08).
  - **The 9:00 PM watch** wrote its row at 9:00:05 PM, on time; the 9:07 PM backup began after
    that run had ended.
- **What could not be checked:** the AI trader's and the live mirror's own program logs are in
  the system journal, which the agentic account cannot read, and neither ledger records each
  30-second stop check. So "no stop check ran late" is shown only indirectly, by the marks and
  snapshots above. The human can read the journal as root.
- **One more sign of the load:** the timing-check test that failed once at 12:34 ET (a generated
  input took 1.02 s) is consistent with a busy machine.

### 2026-12-22 (midday, second) — CLOSE-OUT: the three display readings approved; how to work during the freeze

Rulings (human, 2026-12-22, fourth). Recorded in CLAUDE.md § AI Trader Improvement Plan.

- **The three readings of the entry below are approved as built:** each side's own average and
  win count hidden before 20 a side; the 20 counts closed trades whose risk could be measured;
  rules-first's two groups of days show no averages until each has 20 closed trades.
- **The freeze stands until the Dec 30 fund-shadow result: faults only.**
- **During the freeze, do NOT send the human readings to approve for wording or display choices.**
  Pick the more cautious option and note it here. Still ask before anything that touches risk
  caps, stops, sizing, prompts, the live mirror or root.
- **State at close-out:** code is commit `8b4baff` on GitHub, the server's repository and its
  checkout (full suite 2,834 passed, 13 skipped); this entry is a notes-only commit after it. The
  feed runs clean. All four tests read "Too early to compare" with counts. The human ran the
  dashboard restart (checked from the server before this entry was committed).
- **Open, nothing to do before Dec 30:** the fund-shadow check `ai-trader-fund-book` fires after
  the 2026-12-30 close; the three arms start at the 2026-12-23 session (tonight's evening draft is
  their first pass); the Dec 26 server-updates checklist is on the Inbox; Seen is owed its live
  confirmation the first time a strategy card turns red (§ Standing reminders).

### 2026-12-22 (midday) — nothing compared before 20 closed trades a side; the past-cases threshold is fixed

Rulings (human, 2026-12-22, third). The freeze otherwise stands until the Dec 30 fund-shadow
result. No prompt, cap, stop, size or live switch changed.

- **Past-cases test: approved as read, and a FIXED threshold, not an estimate.** 60 sessions with
  past cases and 60 without, plus at least 20 closed trades on each side. Recorded in CLAUDE.md
  (§ Trade Library item 2; § AI Trader Improvement Plan, "How the tests are read").
- **Display fault, fixed under the freeze.** On all four A/B tests, until BOTH sides have at least
  20 closed trades, no 95% range and no average difference is printed: only "too early to compare"
  with each side's sessions and closed trades. This replaces "always show the 95% range" for the
  period before 20 a side. Origin: the past-cases card printed a range of −50¢ to −29¢ from 2
  closed trades a side.
  - Where: `arms_report.comparable` gates the plain sentence (Progress and the Friday card) and the
    scoreboard block (`on - off: too early to compare`). The Experiments card and the "?" text say
    the same.
  - Kept, unshown: every trade's result in the ledger; each side's averages, the gap and its range
    in the feed's row (`sides`, `gap`, with `comparable: false`).
  - My readings, flagged for the human: each side's own average and win count are hidden too (two
    averages side by side are a difference by eye); the 20 counts closed trades whose risk could be
    measured; on rules-first, the two groups of days (with the funds-only test also on, and
    without) show no averages until each has 20 closed trades.
  - Not touched: the fund shadow's own gap and range (Dec 30), the paper grades of refused ideas,
    the decay alarm. None is one of the four A/B tests.

### 2026-12-22 (after midnight, third) — the past-cases test's verdict rule; Seen owed a live confirmation; the freeze stands

Rulings (human, 2026-12-22, later). The three readings of the entry below are approved as built.
The freeze stands: faults only until the Dec 30 fund-shadow result. No prompt, cap, stop, size or
live switch changed.

- **The human ran both root steps.** Checked from the server: the installed button handler's sha256
  is `d33668a8…2442` (the new copy), and the web's last start is 00:38 ET, after the 00:36 deploy.
- **Past-cases test: it HAS a rule written before it began, and keeps it.** The design approved
  2026-12-10 (`docs/design/2026-12-10-library-selfheal-ux.md` § 1.5) says: "A verdict on R needs
  roughly 60 sessions per arm (about 6 months at 50/50)." Nothing else was written: no closed-trade
  minimum and no range. So its verdict needs 60 sessions on EACH side, plus the common bar the
  ruling names: 20 closed trades on each side, always with the 95% range.
  - Built: it is read beside the three arms (`arms_report.past_cases_rows`, `PER_SIDE`): the Friday
    scoreboard and card, and a Progress card with its earliest verdict date (about twice the
    sessions its shorter side lacks). A test in `tests/test_lab_arms.py` holds the design's sentence.
  - My reading, flagged for the human: the sentence is an estimate ("roughly"), not a ruled
    threshold. I kept it as the rule because it is the only one written before the start and the
    stricter one; 60 sessions in all would come about three months sooner.
- **Seen, owed:** the first time a strategy card turns red, confirm here that Seen works on the live
  server (added to § Standing reminders). No card has been red yet, so it has only run in the suite.

### 2026-12-22 (after midnight, second) — CLOSE-OUT: readings ruled; Seen on red strategy cards; FREEZE until the Dec 30 fund-shadow result

Rulings (human, 2026-12-22) are recorded in CLAUDE.md § AI Trader Improvement Plan. No risk cap,
stop, size, prompt or live switch changed. No prompt changed, so no golden replay was owed.

**FREEZE.** No new features and no new tests until the Dec 30 fund-shadow result (the droplet check
`ai-trader-fund-book` runs after the 2026-12-30 close), except fixes for faults.

**What was ruled and built.**
- **Paper grades (readings 1-3 approved as built).** "Best case, not comparable to real trades" is
  printed beside them wherever they appear: the scoreboard block's heading, the plain sentence (twice)
  on the Friday card and Progress, and the Progress card's title (`bar_shadow.CAVEAT`).
- **What a verdict needs (reading 4).** Already built as ruled for sessions: a day counts toward the
  60 when a plan pass recorded the test that day, coin on or off (`on.days + off.days`). My earlier
  wording ("a plan pass under the arm") described it badly. Changed: a verdict now also needs 20
  closed trades on each side; with the 60 in and a side short the report says "60 sessions are in,
  but a verdict also needs 20 closed trades on each side (N and M so far)".
  - Progress shows each test's earliest verdict date: about March 22, 2027 if a plan is made every
    session from 12-23 (Dec 25, Jan 1, Jan 18 and Feb 15 closed), with the closed trades each side
    has. The feed estimates it (`feed.verdict_dates`); a test that makes no plan on a day slips a day.
  - The three tests are now listed from before their first plan (`arms_report.report(names=)`).
  - My reading, flagged: the 20 a side counts closed trades whose risk could be measured.
  - The past-cases test (started 12-14) is not one of these three and has no such rule; not touched.
- **Seen on red strategy cards (reading 5).** A new low-risk action `seen` through the signed queue:
  the preview (GET, renders only), the one POST, the fixer's check, one audit row (outcome "seen").
  Nothing else is written, started or changed.
  - The feed keeps, per red check, when its current red stretch began and what was seen in it
    (`strategy_seen.json`, its own directory). The Inbox also reads the fixer's log, so a Seen
    applies at once. The card stays red, with no button, and leaves the red number.
  - It counts again when the recommendation worsens past what was seen, or when the check clears
    and later returns (a new stretch; an older mark never counts). A lost state file counts again.
  - My readings, flagged: seen at "retire" stays uncounted if it eases to "shrink"; no form is
    offered unless the card is red, unseen and at that recommendation now.
  - **The fixer's root copy must be re-installed by the human** (`ops/fixer/SETUP.md` step 2; new
    sha256 `d33668a8…2442`, 33,880 bytes). Until then the installed fixer refuses a Seen request
    ("not on the allowlist"): nothing breaks, the card just stays counted.
- **The check is a warning only.** The AI trader's risk per trade stays at 2%, including if its
  check says "shrink" after session 60; its red card says so (static text).
- **Balance-sheet flag: CLOSED as no evidence.** The weekly log and the planned live grading
  continue; no further analysis, and the capital-spending result is not followed up. The
  Experiments card says the past-years check is closed.

**State at close.** The AI trader's check reads "watch" (provisional, 49 of its first 60 sessions),
so no strategy card is red today. The A/B tests start with the 12-23 session; the 12-22 evening
draft is their first pass. The first balance-sheet snapshot is written Saturday 12-26, the same day
as the server's planned updates and restart (the Inbox checklist).

### 2026-12-22 (after midnight) — CLOSE-OUT: the balance-sheet backtest's result; the night's rulings built (report only)

Rulings (human, 2026-12-21, night) are recorded in CLAUDE.md § AI Trader Improvement Plan. No risk
cap, stop, size or live switch changed. No prompt changed, so no golden replay or round trip was owed.

**1. The balance-sheet flag on past years: NO EVIDENCE EITHER WAY. The flag stays log only.**
One run, as pre-registered in the entry below (committed `4490857`, 23:34 ET, before the run), from a
frozen copy of the tree (`~/scratch/wip-bt`), unit `balance-bt`. Outputs: `~/agentic-scratch/balance-bt/`
(`report.json`, `snapshots.json`). `python -m orchestrator balance-backtest`
(`orchestrator/balance_backtest.py`; read-only, scratch only).

- 83 month ends, 2019-12-31 to 2026-10-30; 41,188 readings: 5,425 flagged, 23,409 clear, 10,252 with
  a test not run, 2,102 unmeasured; no SEC fetch failed.
- **PRIMARY (newly flagged, 60 sessions, less the not-flagged of the same snapshot):** n 780 in 77
  months, mean **+0.71%, 95% −1.52% to +2.64%**; 385 of 780 lagged. The range includes zero.
- Secondary, never the verdict:

  | Cut | n | Mean | 95% range |
  |---|---|---|---|
  | 20 sessions | 789 | +0.02% | −1.09% to +1.10% |
  | Against SPY, 20 sessions | 789 | −0.66% | −1.59% to +0.42% |
  | Against SPY, 60 sessions | 780 | −0.03% | −2.13% to +2.26% |
  | Against own sector's not-flagged, 20 | 789 | −0.13% | −0.96% to +0.74% |
  | Against own sector's not-flagged, 60 | 780 | +0.24% | −1.50% to +2.09% |
  | AI builders excluded, 20 | 774 | +0.07% | −1.00% to +1.11% |
  | AI builders excluded, 60 | 765 | +0.80% | −1.39% to +2.69% |
  | Assets outran revenue, 60 | 373 | +0.65% | −3.29% to +3.79% |
  | Debt outran revenue, 60 | 491 | +0.94% | −0.93% to +2.65% |
  | Capital spending surge, 60 | 61 | −3.51% | −7.65% to +0.97% |
  | Capital spending surge, 20 | 61 | −1.48% | −4.86% to +1.44% |
  | Standing version, monthly, 20 | 83 months | −0.03% | −0.59% to +0.63% |

- By sector at 60 sessions (against the sector's own not-flagged): business equipment −1.17% (n 206),
  chemicals −3.22% (25), consumer durables +3.66% (9), consumer non-durables +1.47% (32), energy
  +1.80% (25), health +3.59% (63; −0.11% to +8.42%), manufacturing −0.72% (81), money +0.54% (118),
  other +2.95% (108; −0.18% to +5.44%), shops −0.42% (68), telecom −5.98% (9), utilities −2.41% (36).
  No sector's range is clear of zero.
- By year at 60 sessions: 2020 +4.41% (+1.75% to +7.23%; n 256), 2021 −2.45%, 2022 +0.17%, 2023
  −1.71% (−2.99% to −0.27%; n 82), 2024 +5.72%, 2025 −2.23%, 2026 −3.82% (−5.74% to −0.53%; n 80).
  Three single years clear zero, in both directions; with seven years tested, that is not a finding.
- Capital spending alone leans negative on 61 cases and its range still includes zero. It is a
  secondary cut and not a verdict; the forward log keeps measuring it.

**Data quality, with the direction of each bias.**
- Members: 283 at 2019-12, 405 at 2020-01, 500 from 2020-02 (bars start 2019-12-01, so the first two
  month ends lack history for some names). Unmeasured share 14% in 2019, 4 to 6% after.
- 9 cases still pending at 60 sessions; none lacked an entry price; 2 stopped trading inside their
  60 sessions (last close kept).
- **Delisted names are mostly missing.** Of 1,109 companies, 30 later stopped trading, all gone by
  about mid-2022 (6 of the 30 are mis-matched tickers such as COF.PRG and PNC.PRQ: 49 readings, none
  flagged, negligible). The broker's inactive-asset LIST omits most names delisted after mid-2022,
  though single lookups and bars exist for some (ATVI, TWTR, VMW, PXD answer; SIVB does not). Of
  about 85 well-known names acquired or failed in 2020-2026 that I checked by hand, 26 are in the
  data and about 59 are absent; about 30 of those were of top-500 size: ATVI, TWTR, CTXS, AMTD, VMW,
  SPLK, SGEN, HZNP, PXD, HES, MRO, DFS, ANSS, JNPR, CTLT, SIVB, FRC, SBNY, INFO, ABMD, NLSN, DRE,
  CHNG, Y, BKI, WRK, SWN, X, K, KRTX, CERE. The hand check is a sample, not a census.
  - Direction: the three 2023 bank failures were fast balance-sheet growers, so a missing failure
    most likely removes a flagged loser; buy-out premiums fall mostly on not-flagged peers, so their
    absence lowers the comparison group. Both make flagged companies look BETTER than the truth,
    which works against finding a lag.
  - Size: three total losses among 780 cases move the mean by about 0.4 points at most, small beside
    a range about 2 points either side. The reading would not change.
- **Finnhub fallback** (today's market value carried back; only today's survivors can have one): 244
  companies, 4,661 readings (about 11%), 88 cases. It tilts membership toward survivors; its
  direction on the flagged-less-not-flagged difference is unknown.
- No second run was made: the gap is in the data source, not a defect in the code.

**2. Built for the rulings (report only; nothing decides on any of it).**
- **Funds only (in practice):** the single-stock bar's label (`arms.LABELS`). `lab/bar_shadow.py`
  grades every single-company idea the bar turns away, on paper, with its own planned entry, stop,
  target and horizon, per $1 risked, by conviction (under 60, 60 to 69, 70 and over), always with a
  95% range. Friday scoreboard and card; Progress. The dashboard feed keeps the graded rows in its own
  directory (`bar_shadow.json`) and retries an unfinished one at most once a day.
- **Rules-first:** each plan pass on a rules-first day logs the day's leaders (`leaders`; logging
  only). The report counts leaders proposed, armed, refused by the bar, refused by the one-outside-name
  limit, and leader slots already held by the momentum sleeve (the month's plan targets, read at
  report time).
- **A/B reading** (`lab/arms_report.py`): every comparison carries its gap and 95% range; "20 a side
  is a first look, not a verdict"; "N sessions of 60: nothing is adopted or retired before 60"; the
  overlap days apart; the faster market call's "permission to test, not evidence" sentence.
- **Decay alarm:** thresholds unchanged. A "shrink" or "retire" recommendation is a red Inbox card
  and counts in the red number; "watch" stays grey and uncounted (`digest.STRATEGY_RED`).
- `config/experiments.yaml` (`ai_trader_tests`) and two help texts reworded to match.

**The coins, untouched.** The deployed draw through year-end: 12-23 bar on, rules on, fast off; 12-24
bar on, rules off, fast on; 12-28 bar on, rules on, fast off; 12-29 all on; 12-30 bar off, rules off,
fast on; 12-31 bar on, rules off, fast on. Every rules-first day through year-end is also a
funds-only day, so until January rules-first is measured only together with the bar. A leader refused
by the bar never reaches the outside-name limit, so the limit's count on those days is a floor.

**Readings of mine, flagged.** The paper grade is an upper bound (the bar taken as the only rule in
the way; no slot, sector or premium limit; no stop slippage; an option graded on its underlying). One
idea per name, direction and day; an idea armed later the same day is counted apart. An evening-draft
scenario is graded only when the open put it on its branch. A "session" for the 60 is a session day
with a plan pass under the arm. A red strategy card has no Dismiss or Investigate button and clears
when the check clears. A provisional baseline caps at "watch", so no strategy can reach "shrink" or
"retire" before its own 60 sessions.

**Checks.** Targeted tests green on the scratch tree; the full suite's count is in the commit
message. The AI trader reads the leader log at its next start; the web needs the human's root restart
to show the new Progress and Inbox wording.

### 2026-12-21 (late night, third) — PRE-REGISTRATION: the balance-sheet flag on past years (human ruling 2026-12-21, night)

Written and committed BEFORE the backtest is run. Analysis only: nothing live changes whatever it
shows. The flag's rules are `momentum.balance` v1, unchanged (the thresholds of the entry below).
No forward return of any flagged company has been looked at; the one thing seen so far is the
2026-12-18 dry-run snapshot's list of flagged names.

**Data.**
- Prices and the universe: the momentum store built from a COPY of production's weekly cache
  (`weekly-2026-12-18`: daily bars 2019-12-01 to 2026-12-18, Alpaca's active AND inactive assets,
  universe version 2). The window is what the cache holds; no longer history is on the server.
- Filings: SEC company facts, each fact counted only from its `filed` date (`balance.known`).
- The universe on each date: the 500 largest companies by market cap at that close
  (`engine.universe`, the live rule: shares known on that date x close, a 10-K/10-Q filed within
  18 months of that date, price above $5), companies later delisted included wherever the store
  has them.

**Design.**
- Snapshots: the last session of each month, 2019-12 through 2026-10 (the live log is weekly; a
  flag changes only with a filing, so a monthly snapshot enters up to a month after it).
- A company (by SEC number) counts once per unbroken run of flagged snapshots, at the first. The
  first snapshot (2019-12) is burn-in: its flagged companies start no episode, since how long they
  had been flagged is unknown.
- Entry at the close of the first session after the snapshot; held 20 and 60 sessions; a company
  that stops trading inside the window keeps its last close.
- Compared with the equal-weighted mean return, over the same sessions, of the companies NOT
  flagged (clear or partial) in the same snapshot.

**The one primary measure.** The mean, over all episodes, of the newly flagged company's
60-session return less its snapshot's not-flagged mean. Its 95% interval comes from a bootstrap
that resamples whole snapshot months in blocks of three consecutive months (4,000 draws, fixed
seed), because flags in one month share a market and 60-session windows overlap three months.
- Reading, fixed now: the upper end below zero = flagged companies lagged; the lower end above
  zero = they led; an interval that includes zero = no evidence either way.

**Secondary, reported beside it, never the verdict.**
- The same at 20 sessions; both against SPY.
- Each of the three flags on its own.
- By sector (the store's 12 groups): each flagged company against the not-flagged companies of its
  OWN sector in the same snapshot.
- With the largest AI builders excluded from both sides. The list, fixed now (my reading):
  GOOG, GOOGL, AMZN, META, MSFT, NVDA, ORCL, CRWV.
- By calendar year of the snapshot.
- A standing version: every flagged company in every snapshot (not only the newly flagged), its
  20-session return less the not-flagged mean, averaged by month.

**Data quality, reported with the result whatever it is.**
- Per snapshot: members found (500 expected), members that later stopped trading, members ranked
  on the Finnhub fallback (today's market cap carried back: only today's survivors can have it, a
  survivorship lean), readings unmeasured.
- Episodes with no price on the entry day (left out, counted).
- Inactive assets the store dropped for want of an SEC match (they cannot be ranked): the count,
  and the recognisable large names among them.
- The direction of each bias is stated beside its count.

**One run.** No threshold is tuned on the result. A second run happens only to fix a defect, and
then the defect and both results are reported.

### 2026-12-21 (late night, second) — improvement plan item 6: the balance-sheet stress flag, PRE-REGISTERED, log only

**What shipped.** `momentum/balance.py` (the rules, pure), `orchestrator/balance_flags.py` (snapshots,
grading, the weekly's lines), `Sec.facts` in `momentum/feeds.py` (a slim extract of SEC company
facts), wired into the momentum prep unit's Saturday run after the weekly shortlist. LOG ONLY by
ruling: no prompt, brief, veto, ranking or engine reads it (fenced by `tests/test_balance_flags.py`).
The arms commit (`21eb3df`) was deployed before this work began.

**PRE-REGISTERED, v1 (written before any forward return was looked at; none has been).**
- Data: SEC company facts, point in time by `filed` date; a restatement replaces a figure from its
  own filing date.
- Figures: total assets (`Assets`) and debt at the latest balance sheet (no older than 200 days)
  against the balance sheet nearest one year before (within 14 days); revenue and capital spending
  as the trailing four quarters (the last fiscal year + this year to date - the same stretch a year
  before) against the four before.
- Flags:
  - `assets_outran_revenue`: asset growth >= 20% AND asset growth - revenue growth >= 20 points;
  - `debt_outran_revenue`: the same for debt, AND debt >= 10% of total assets;
  - `capex_surge_no_growth`: capital spending growth >= 50% AND revenue growth < 5% AND capital
    spending >= 5% of revenue.
- Universe: v1.1's top 500, each Saturday, as of the week's last session.
- Grading: a company counts once per unbroken run of flagged snapshots, at the first; entered at the
  close of the first session after the snapshot; held 20 and 60 sessions; compared with the
  equal-weighted mean of the companies not flagged (clear or partial) in the same snapshot, and
  with SPY; a company that stops trading inside the window keeps its last close; a 95% bootstrap
  interval (4,000 draws) and any comparison only from 20 flagged companies at a horizon.
- A changed threshold is a new version, measured from its own start. Every raw figure is logged, so
  other thresholds can be measured later from the same snapshots.

**Dry run, scratch, on a copy of the 2026-12-18 weekly cache, under the unit's 800 MB cap.** Store
built in 43 s; 500 company-facts fetches in about 2 minutes; no fetch failed. 61 flagged (assets 36,
debt 39, capital spending 5), 268 clear on all three tests, 124 partial (a test not run), 47
unmeasured. Flagged by sector: business equipment 28 of 110, manufacturing 11 of 49, other 7 of 66,
shops 4 of 41, health 3 of 46, money 3 of 93, utilities 3 of 38. The flagged list is led by the
large AI builders (GOOG, NVDA, AMZN, META, ORCL, CRWV).

**Found on real data, fixed before the first snapshot.**
- Companies switch revenue tags between the annual and the quarterly report (CMI and FISV file the
  year under `Revenues` and the quarters under the contract-revenue tag). Each tag is tried alone
  first; only when none carries every piece are the tags read together, logged as `merged`.
- A 52/53-week filer reports the same quarter under two end dates (WAT: 2025-09-27 and 2025-09-30),
  and only one carries the year to date. The year-before end is the nearest that has a trailing year.
- Contract revenue is a part of revenue for some companies (URI: a quarter of the total): the
  largest complete tag is the total.

**Known gaps, stated, not solved.**
- 47 of 500 unmeasured. For NEE, C, PLD, DLR and most large utilities the SEC's company-facts feed
  has no us-gaap fact filed since July (checked directly: only fee tags are newer). Also gold
  trusts (GLD, IAU, SLV), foreign filers (ENB, CP, IMO), and new registrants with no year-ago
  balance sheet (XOM's facts start in August 2026, FDX after its fiscal-year change, SN).
- Debt is unmeasured for 129 (no debt, or a tag outside the five); capital spending for 106.
  Debt tags are never mixed across dates.
- Banks' assets and debt against revenue mean something different; the snapshot logs the sector so
  the measurement can split them.

**Readings flagged for the human.** The thresholds; the debt and revenue tag rules; the 200-day
staleness line; the top-500 universe; "partial" companies counted among the not-flagged peers.

**Not done.** A historical backtest of the flag (the facts carry filing dates, so it could be
measured on past years now instead of waiting): proposed, not run.

### 2026-12-21 (late night) — improvement plan arms 3, 7 and 1: built, golden on against off, ON from the 2026-12-23 session

**What shipped.** The three A/B arms of the AI trader improvement plan, each its own coin per session
day (`lab/arms.py`), each `mode: ab` from 2026-12-23 in `config/lab.yaml`. Rules and prompts are in
CLAUDE.md § AI Trader Improvement Plan. Off and on a control day every prompt is byte-identical to
before (tested). Nothing else moved: caps, stops, sizing, the safety stops, the live mirror.

**Golden replays, all the same evening.** A run is clean when every plan answers with a valid
regime call and every trigger it proposes passes the engine's rules.

| | Planner replay (9 runs) | Prep replay (4 runs) | Together | Live round trip |
|---|---|---|---|---|
| Off, the baseline | 3 | 4 | 7 of 13 | |
| Arm 3, the bar TOLD (withdrawn) | 2 | not run | | |
| Arm 3, the bar not told | 4 | 3 | 7 of 13 | passed |
| Arm 7, rules-first | 5 | 2 | 7 of 13 | passed |
| Arm 1, first wording (withdrawn) | 6 | not run | | |
| Arm 1, second wording | 7 | 4 | 11 of 13 | passed |

One more live round trip with all three arms on: passed. Spend on the replays and round trips:
about $21. Logs: `~/scratch/goldens-1221.log` (off; arm 3 told), `goldens-arm3b.log`,
`goldens-arm71.log` (rules-first; arm 1 first wording), `goldens-arm1b.log`.

**Two versions the golden caught and I withdrew.**
1. *Arm 3 with the bar told to the model.* Every single-company trigger it proposed came back at
   confidence 70 to 72 (V, WMT, MA, MRNA, PANW; the off side scored the same names 53 to 65), and
   the "catalyst" was the trend restated ("WMT own trend up with strong 20d momentum", "PANW
   own-trend-up pullback to VWAP"). The prompt said "Do not raise it to pass"; it raised it. So the
   prompt now states only the catalyst rule, with a definition (one specific, dated event or piece
   of news about that company; a trend, momentum, sector strength or a chart level is NOT one), and
   code applies the confidence bar without the model being told a number. With the bar untold the
   golden's single-company confidences were 51 to 62 and every one was turned away.
2. *Arm 1 reading only to the prior close.* On the turn day (2026-11-04, a range morning that
   turned up by noon; the original replay called range / trend_up / range) the model called
   trend_down / risk_off at all three plans in 3 of 3 runs. Off, it called trend_down / risk_on
   before the open and re-called trend_up at noon in 2 of 3. A short trend measured to yesterday's
   close confirms the old trend on the very day it turns. The second wording adds the price now
   against the same 5- and 10-day averages, says a re-plan puts today's session first, and says the
   line carries nothing about risk_on / risk_off. Result: range / range / trend_up in 2 of 3 runs
   on the turn day, and range re-called trend_up at noon in 2 of 3 on 2026-12-01 (off: range all
   day in 2 of 3).

**The fact behind arm 3 that the human should weigh.** From the AI trader's own ledger, read-only:
since 12-03 the planner proposed 40 single-company triggers; 30 were under confidence 60, 10 at 60
to 69, NONE at 70 or over; 4 of the 40 stated a catalyst. Funds: 18 proposals, 5 at 70 to 79. In
the scan era (10-13 to 12-02), 6 of 128 single-company ideas reached 70. So the bar as ruled means
almost no single-company trades on its days. That is the less-risk reading and the letter of the
ruling, and it runs; lowering the bar (at 60, 10 of 40 would have passed the number) is a ruling.

**Readings of mine, flagged.**
- Start 2026-12-23, not 12-22: the 12-22 session's evening draft was already written.
- Arm 3: the model is not told the number; a fund is a configured or defensive fund, else the
  broker's asset name, and an unknown name reads as a company; the evening draft judges by label
  and the morning update re-checks; the golden counts the bar's confidence refusals apart.
- Arm 7: 10 leaders; the unflagged top of the shortlist; range breaks only with the instrument's
  own trend; only orb and trend_pullback on its days; a leader outside the liquid universe keeps
  the outside-universe rule (1 a day, with a justification). On 12-21 the leaders were TGT, OKTA,
  ENTG, TXN, ROIV, CPAY, ABNB, THC, BDX, DGX; only TXN is in the liquid universe. The list for
  12-22 would have held 75 candidates (11 from leaders, 15 fund pullbacks, 49 range breaks).
- Arm 1: one line, shown only on its days; the "price now" part.
- The report states no comparison before 20 closed trades a side. At about 1.6 trades a session
  that is about five weeks an arm, longer for arm 3 (its days trade funds only).

**Smaller things.**
- The droplet has 961 MB of memory and one core. Two replays plus the full suite left 94 MB free;
  I stopped the suite (my own job) and ran it after the replays. Never run the suite beside a
  replay there.
- A replay has no broker lookup, so a company labelled "etf" slipped the bar there (PANW, twice).
  Fixed: a name on the liquid-stock list is a company whatever its label, in the replays and the
  evening draft. The
  engine's morning update and plans use the broker's asset name (tested).
- The golden printed each refusal twice with an arm forced on; fixed.

### 2026-12-21 (night) — improvement plan: attribution, the decay alarm, three trend shadows PRE-REGISTERED; the entry-day stop replay

- **From the human:** the diagnosis is accepted ("the picks, not the market call or the rule"). Rulings: an independent coin per arm per session day; item 6 (the balance-sheet flag) log only, outside the brief and the veto, until measured; arms 2 and 4 dropped. Build order: 5, 8, 9 (report only), then 3, 7, 1. Live mirroring stays on. CLAUDE.md § AI Trader Improvement Plan.
- **PRE-REGISTRATION, the simple trend shadows (item 9). Written 2026-12-21, before any book has a day of record. FROZEN: a changed rule is a new book with a new name.** Code: `orchestrator/simple_books.py`.
  - `sector_trend`: at the first session of each month, among XLB XLC XLE XLF XLI XLK XLP XLRE XLU XLV XLY whose close is above BOTH its 50- and 200-day averages, the 3 with the highest 126-session return, a third each. An unfilled third holds BIL.
  - `defensive_trend`: at the first session of each month, TLT, GLD and IEF hold a third each while their own close is above both their 50- and 200-day averages. A third whose fund is not holds BIL.
  - `index_trend`: every session, SPY and QQQ hold half each while their own 10-day average is above their 20-day average. A half whose fund is not holds BIL. It trades only when a signal changes.
  - All three: decided before the open from closes through the prior session (split- and dividend-adjusted), effective at that day's close, 10 bp a side of turnover. The first decision is at the next session after deploy (2026-12-22), not a month's turn; the monthly books then re-decide at each month's first session.
  - Benchmark: SPY over the same days. The measure: mean daily return over its daily standard deviation × √252, no cash rate taken off, shown from 20 daily returns. Also shown: correlation of daily returns with the momentum sleeve and the AI trader, from 10 common days.
  - The read: at 6 months (2027-06-22). A book ahead of SPY on that measure becomes a candidate sleeve or a rules-first candidate source; the human rules.
  - Readings of mine, flagged to the human: the six-month ranking; "above both averages" for the 50/200 rules; the 10-day average above the 20-day; BIL as cash; monthly for the defensive book; the risk measure above.
  - Dry run on real closes (scratch, `~/scratch/simple_dry.py`, the wip copy's own step, as if at 07:30 ET on 12-21): sector XLC / XLY / XLRE; defensive all cash (none of TLT, GLD, IEF above both averages); index all cash (neither SPY nor QQQ with its 10-day above its 20-day).
- **Item 5, attribution** (`lab/attribution.py`), on real data from the scratch copy:
  - AI trader per $1 risked: same day n 24 −0.40; one night n 19 −0.01; several days n 36 +0.17.
  - Live mirror: same day n 10 −0.42; one night n 6 −0.92; several days n 3 −0.10.
  - Slippage per $1 risked (paper, adverse positive): entry n 79 +0.00; exit n 79 −0.03; stock and ETF stop fills against the plan's stop n 23 −0.21. Stop fills came in BETTER than the stop on average, which fits the pre-Nov-12 exits on wide quotes at prices above the stop.
- **Item 8, the decay alarm** (`lab/decay.py`), on real data: "AI trader: its last 20 trades lost 34¢ per $1 risked and won 15% ... below its normal range. We recommend: watch it" (its baseline is provisional until 60 sessions, so "watch" is the most it can say). Live account: 19 of 20 trades, no check yet. The past-cases arms: 2 trades a side. Momentum: 17 of 20 baseline sessions.
  - Thresholds are mine (5th percentile watch, 1st shrink, both 1st retire), and the Inbox section is never in the red count. Both flagged.
- **The fund book in plain words:** `lab fund-shadow` now opens with the split and its 95% range in plain English; the Dec 30 check runs that command.
- **Entry-day stop replay** (`~/scratch/eodstop.py`, read-only, one-minute SIP bars, regular session only). 73 of 79 closed trades replayable (4 SOXS/SQQQ entries had no usable levels; CRM and MU were still inside their horizons); 69 are "days" or "weeks".
  - As taken, replayed: −0.09 per $1 risked [95% −0.38, +0.21]; won 27 of 69; stopped 37; total −3.16% of account value; worst −2.72% (NVDA, a gap through the stop).
  - The rule at 2×: −0.03 [−0.18, +0.13]; won 28; stopped 36; total −3.54%; worst −2.72%. Against as taken: +0.06 [−0.10, +0.23].
  - At 1.5×: +0.00 against as taken [−0.09, +0.10]; total −4.47%. At 3×: +0.07 [−0.14, +0.28]; total −2.51%; worst −1.93%.
  - 5 of 69 trades changed outcome at 2× (UNH stop → target; C, OSCR, QQQ, META became close-of-day stops). No emergency stop was hit.
  - As-taken replay stops by day: 7 on the entry day, 13 the next session, 7 two sessions later, 10 later. Actual same-day stops on these trades: 16, of which 11 before the Nov 12 quote fix and 5 since.
  - **Verdict: it does not clearly help; not proposed as an arm.** Per $1 risked is slightly better but its range includes zero; in share of account value the total is slightly worse; the stop count and the worst trade are unchanged. Most of the same-day drain was the wide-quote exits fixed on Nov 12.
- **Not built yet:** arms 3, 7, 1 (in that order), item 6.

### 2026-12-21 (evening) — warnings red from every program; the Dec 26 restart as an Inbox checklist; AI trader diagnosis

- **Warning routing (human ruling 2026-12-21).** Found in the week-in-review: programs with no alert status file wrote their data cards to the scratch ledger, so the dashboard showed them grey. That covered the momentum prep, the weekly, ai-prep's data cards and the feed; the 15:43 ET form4 gap was one of them. `Alerter` now resolves the ledger from its systemd unit (`execution.alerts.unit_ledger`): a lab unit writes to its account's tree, any other `agentic-*` unit to the main book's `data/`. The feed's own sink writes to the feed directory, read as source `dashboard`. Hand runs, checks and the template units (`agentic-action@`, `agentic-investigator@`) stay in scratch. Test: `tests/test_alert_routing.py`, every program's data card red, scratch grey.
- **Inbox checklist (human request 2026-12-21):** the 2026-12-26 updates-and-restart runbook is a "Planned" card on the Inbox (CLAUDE.md § DASHBOARD OVERHAUL). It has 8 steps; each command and its expected output sit under Details. It is never in the red count, and it turns green by itself once the server has booted on or after Dec 26 with no update pending.
- **AI trader diagnosis (STEP 1 of the human's improvement plan):** read-only, `~/scratch/diag.py`, no model spend. Findings were reported to the human the same evening:
  - Market call: trend_down/risk_off at the first call of every session from 12-04 to 12-17. SPY fell over that stretch; after bearish first calls, SPY's next 5 sessions averaged −1.32%. The call flipped to trend_up on 12-18, after SPY's +3.30% day on 12-17, about two to three sessions after the turn.
  - Trades: 11 of 14 entries since 12-03 were bullish, 6 of them tagged contrarian (closed mean −0.52 per $1). Bullish closed mean was −0.39 (1 win in 7); bearish −0.46 (0 in 3).
  - Contrarian refusals: 1 since 12-03, so the rule blocked almost nothing.
  - Since 10-13, by instrument: funds and index +0.31 per $1 (n 24), single stocks −0.20 (n 55); fund shares +0.42 (n 17), single-stock shares −0.35 (n 25).
  - Since 10-13, by holding period: same day −0.40 (n 24), one night −0.01 (n 19), multi-day +0.17 (n 36).
  - Since 10-13, by exit: stops 40 of 79 (−0.69 each), targets 12 (+1.47), horizon end 17 (+0.50).
  - Thesis checks: 3 broken verdicts on 2 positions. One is measurable: COST, −0.47 at the verdict against −0.95 held.

### 2026-12-16 (12:30 ET) — stage 6, light: Controls and the Guide plain; "In short" on every Advanced page; overhaul closed

- **From the human:** the web was restarted after stage 5. The Settings cookie was APPROVED as within the read-only rule. Stage 6 was ruled in its light version.
- **Built** (CLAUDE.md § DASHBOARD OVERHAUL, "Stage 6, light"):
  - Controls in plain words. The command words and the account names you type stay, shown as keys. Each action carries what it does, what could go wrong and when you'd use it.
  - The Guide in plain words, with the detailed pages' names under Details.
  - An "In short" card on all nine Advanced pages.
- **Production's feed, on a scratch server:** Controls, the Guide, More, Inbox and Today read clean. All nine cards read clean. Fixed on the way:
  - The ladder's alert row (its label says "no kill switch") was read as "the closest safety stop".
  - "The ai trader": the capitalisation was lost.
  - A dismissal read as "do something".
  - The plan's sentence read "read the market as market falling".
- **Not done (the light version, as ruled):** the Advanced pages' own tables keep their technical wording under the card. The action previews behind Controls' buttons are unchanged.
- At 390 px, light and dark: no page wider than the screen. Screenshots: `scratchpad/measure/{_controls,_guide,_health,_returns,_plan,_home}-390.png` and `_controls_dark-390.png`.
- **Root step:** restart the web. The fixer is unchanged.
- **Deployed `9a564b2`.** The first full run had one failure: the memo-file fence (`tests/test_memo.py`) flagged `dashboard/summary.py`. It reads the feed's `memo` key, as `pages.py` does, and never the files, so it was added to the allowed set.
- **Close-out (the human, 2026-12-16):**
  - The web was restarted (`active`).
  - Both readings were CONFIRMED, and CLAUDE.md now says so: the ladder's −25% alert is not a safety stop, and "accounts ahead" compares each account from its own start.
  - The full suite was re-run on the deployed tree after the fence change: 2,705 passed, 13 skipped, 0 failed.
- **The overhaul is closed: all six stages are built and deployed.** Still technical by ruling (the light version):
  - the Advanced pages' tables below their "In short" cards;
  - the action previews behind Controls' buttons.

### 2026-12-16 (01:15 ET) — stage 5 (More and Settings) built; the old Digest's parts moved; the overhaul's five stages done

- **Root steps from the last session, done (the human):** the fixer was re-installed (the typed word is "install") and the web restarted. The auto-grey rule (decision 5) was APPROVED as described.
- **Stage 5** (CLAUDE.md § DASHBOARD OVERHAUL, "Stage 5"):
  - More: Tools, then Advanced; each row has a plain description and a figure where one helps.
  - Settings: kept in one browser cookie. A choice is a whitelisted GET link. The server writes nothing; a bad cookie gives the defaults.
  - Light and Dark force the look on every page, old ones included.
  - The old Digest is retired, and `/digest` answers 301 to `/inbox`. Where each part went is in CLAUDE.md.
- **Found on the real feed and fixed:**
  - An Inbox note for the 12-15 install showed two commit ids and "19:25 ET". Notes now carry plain versions, with a Details fallback.
  - At 9 PM Pacific, Tuesday's session was titled "Yesterday" (the day was taken in New York). Day words are now taken in Pacific.
  - After midnight in New York, Wednesday's draft went missing from "Next session": it was dated "today". The next plan is now the first draft after the last session that ran.
  - The timeline repeated the Today card's "No trades" line. It is said once now.
  - "the planned opening jump faded was reached" now reads "the planned setup (opening jump faded) was reached".
  - The letter's average had become "+67¢ per $1 risked", against its percentages-only ruling. It now reads "a gain of 67% of what each risked".
  - Stage 4 had dropped the Inbox's "fix proposed" for a fix that needs the laptop. The card now recommends looking at it on the laptop.
- **Code-speak on production's feed (a scratch server):** Today (all three accounts), Trades, Progress, Inbox, More and Settings read clean. Not plain yet:
  - Controls: 18 hits, its "Halt" and "kill switch" wording shared with the typed confirmations.
  - Guide: its glossary defines R.
  - The Advanced pages: Health 402 hits, Learning 176, Returns 79, Plan 46, Overview 42, Actions 27, Momentum 15, Experiments 12.
  - Flagged for the human: a stage 6 to plain-word them, or leave them technical by design.
- At 390 px, light and dark: no page wider than the screen. Screenshots: `scratchpad/measure/{_more,_settings,__acct_ai,__acct_all,_report_card,_inbox}-390.png` and the `_dark` versions.
- **Root step:** restart the web (`trading-dashboard.service`). The fixer is unchanged.

### 2026-12-16 (00:30 ET) — dismissals landed; the reasoning flag on Progress; stage 4 (Inbox) built

- **Dismissals landed (04:47 UTC):** the 8-K gap (twice), the contract-awards gap and the refused test install, each `dismissed` in the fixer's log. The first try never reached the web (its log had only the 00:25 UTC deploy confirm), so it was not sent.
  - The 8-K gap was dismissed twice because it stayed red until the feed's next run. Fixed in stage 4: the web reads the fixer's log directly.
  - The 8-K gap's diagnosis is mine only: the investigator did not run before the dismissal greyed it.
- **Progress:** choices 1-3 APPROVED. The "reasoning held up" highlight now shows Oct 44% → Nov 24% → Dec 8%, flagged "Below 20%: worth a look", and leads the highlights while flagged.
- **Stage 4, Inbox** (CLAUDE.md § DASHBOARD OVERHAUL):
  - Cards in plain words with "We recommend:".
  - A dismissal turns grey at once.
  - Decision 5's auto-grey, with my readings: only `high` and `none`; `wait` stays red; a report older than the problem's newest card stays red; never a safety stop.
  - "install" as the typed word.
  - The old Digest is at `/digest`, in More.
  - Screenshots on a demo copy of the feed: `scratchpad/measure/inbox-demo-a.png`. Production's own Inbox is clear.
  - **Root step:** re-install the fixer (the typed word). Until then an install from the phone is refused.

### 2026-12-15 (23:45 ET) — resume: dismissals not received; the 8-K gap's shared key; prompt v2 deployed; stage 3 (Progress) built

- **Dismissals: none reached the fixer.**
  - Since the web restart (02:59 UTC, 21:59 ET), the fixer's audit has no row at all: no `dismiss`, nothing refused. The feed's action list shows the same.
  - The code path works: a scratch server on production's feed and pins rendered the three Dismiss links. Preview gave 200, confirm 303, and one request file landed in the scratch queue.
  - So no Dismiss POST reached the server, or the web refused it before the queue. The web logs each refusal (Origin, form token, an expired preview) only to its own journal, which is root-only.
  - The 12-14 halt item drops off on its own at 23:43 ET.
- **The 8-K gap (`form_8k`, 14:23 ET):**
  - EDGAR answered HTTP 504 three times on one filing index (`0001628280-26-079178`). Later polls were fine.
  - It stayed red because only one good 8-K document read followed: two in a row are needed to resolve it. It stays red until 24 hours pass (14:23 ET 12-16) or two good reads come in tomorrow morning.
  - The investigator never looked at it. Every main-session gap shared the Inbox key `gap:main:<day>`, and that key had already been used by the 6a replay of the FPDS gap (gov_contract_awards).
  - Fixed in `ba8e834`: one item a process and data source (`gap:main-form_8k:<day>`). The investigator's unasked pass can now take each gap on its own (at most 6 a day).
- **Prompt v2 DEPLOYED (`ba8e834`):**
  - The long-passage rule was tightened, and the prompt now gives no price or dollar amount.
  - Golden 14/14.
  - Live round trip on scratch: 2 kept, 1 refused by the figure check (a rounded 7%).
  - Full suite: 2655 passed, 13 skipped.
  - No root step. The feed's next runs rewrite every text once under v2, about $0.60, within the $1 a day cap (about two days).
  - Branch `wip/rewrite-prompt-v2` deleted; main has its content plus the tightening.
- **Stage 3, Progress BUILT** (`dashboard/progress.py`; CLAUDE.md § DASHBOARD OVERHAUL):
  - Rendered on production's figures (a hand-run feed in scratch):
    - AI trader: 4 of 5 met in December, up from 1 of 5. Better: return, late entries, worst drop. Worse: the average trade (lost 22¢ against 12¢ per $1 risked). Reasoning held up 8% of December's 12 reviewed trades, against 24% in November.
    - Live: 4 of 5. Lost 59¢ against 62¢ per $1 risked, shown as "better", which is inside the noise. The threshold for "the same" is 1¢ (my reading).
  - At 390 px: no overflow. Screenshots `scratchpad/measure/progress-{ai,live}-{a,b}.png`.
  - My readings:
    - The arrow's "same" thresholds by goal: 0.1 point of return, 1¢, half a percentage point of late entries, any rule, 0.1 point of drop.
    - "Reasoning held up" counts the AI trader's trade post-mortems judged right for the right reason, by month resolved.
    - The experiment's plain progress words: under 40% "early days", to 75% "about halfway", then "nearly there".
- **Next:** stage 4, Inbox ("install" as the typed word; a high-confidence "no action needed" moving to grey "Fixed itself"), then More and Settings.

### 2026-12-15 (22:15 ET) — STATUS at close-out

- **Deployed:** `043c12c` (stage 2: Trades, the plain rewrite, Dismiss). It is on GitHub `main`, the server's `main`, `refs/github/main` and `~/Agentic`.
  - The human re-installed the fixer (32733 bytes, `61b920db…`) and restarted the web (02:59 UTC).
  - Stage 2's six readings are APPROVED (human, 2026-12-15).
  - The production feed's first rewrite run: 24 kept, 1 refused, $0.04. About 274 owed, so the backlog clears overnight at 25 a run, $1 a day.
- **Shelved, NOT deployed:** branch `wip/rewrite-prompt-v2` (`df51e2c`, on GitHub only), the human's rewrite-quality request:
  - **Rules added:** confidence is the AI's, never the stock's; never state a company's sector, even when the passage does. META's own thesis said "software".
  - **New golden cases:** `celh-main-thesis` and `meta-software-thesis`. A `PROMPT_VERSION` in the cache key makes every rewrite run again on deploy (about $0.60).
  - **Golden result: 13/14.**
    - META 3/3: no sector named.
    - CELH 1/3. The confidence rule held in every run ("The AI's confidence was capped at 60"). Its long text still tripped the check's other rules: one run said "trigger", one kept prices not in the original. The check refuses those, so they are never shown, but the case fails.
  - **Not run:** the full suite.
  - **To finish:**
    - tighten the prompt for long passages (or let CELH pass at 2 tries and stay under Details by design: a ruling);
    - rerun the golden;
    - run the full suite;
    - merge and deploy (no root step: the feed is a user timer).
  - Until then, production's v1 rewrites can show those two slips. They are display only, with the original under Details.
- **Dismissals NOT yet seen (22:12 ET):** the fixer's audit has no `dismiss` row, and the feed still shows 3 red:
  - the 8-K data gap (`gap:main`, a REAL production gap, 2 cards);
  - the refused test deploy of `fix/904263a39616`;
  - the wrong-code ladder halt (12-14, 23:43 ET; it drops off at 23:43 ET tonight anyway).
  - Check at resume: `/var/lib/agentic-fixer/audit.jsonl` for `"action": "dismiss"` rows with outcome `dismissed`, and the Inbox's grey "you dismissed N items".
- **Root steps waiting:** none.
- **Watch overnight:**
  - the feed's rewrite section: no `rewrites` entry in the feed's `errors`; `spent_today` at or under $1;
  - the live mirror's first `equity_mark` rows from the 2026-12-16 session (the live 1D line);
  - the 8-K gap (form_8k).
- **Next:**
  1. Finish `wip/rewrite-prompt-v2`.
  2. Stage 3, Progress.
  3. Stage 4, Inbox: "install" as the typed word (decision 3), and the investigator's high-confidence "no action needed" moving to grey "Fixed itself" (decision 5).
  4. More and Settings.

### 2026-12-15 (late night) — DASHBOARD OVERHAUL stage 2 (Trades) built; the plain rewrite; Dismiss

- **Stage 1 choices approved** (human, 2026-12-15).
- **Trades** (`dashboard/trades_tab.py`):
  - The list has chips: All, Open, Winners, Losers, Live copies, Not taken, Main book.
  - Each row shows the symbol, the instrument and setup, the name, the date, the live copy, and the result (or Open). The month's tally sits on top. The newest 40 are shown.
  - The sheet has five cards: Why we bought, The plan, What happened, The lesson, Live account. For an idea not taken: Why it was proposed, Why it was not bought, How it would have done, The lesson.
  - The old case file sits under Details.
  - A trade in SPY is headed "S&P 500" (the language rule).
- **The plain rewrite (decision 4):**
  - `dashboard/rewrite.py` is pure: the prompt, the tool, the check and the cache reader.
  - `feed.rewrite_section` makes the calls and appends to `~/dashboard-feed/rewrites.jsonl`. It uses haiku 4.5, already pinned, through the research client's `single_call`.
  - Caps: 25 a run and $1 an ET day. Only the feed of record spends.
  - Each text gets 2 tries; after that, the original stays under Details.
  - Code checks every rewrite:
    - at most 55 words and 3 sentences (the prompt asks for 2 and 45);
    - no figure the original lacks;
    - no code-speak;
    - never "short";
    - no quotation marks.
  - The fence test: nothing outside `src/dashboard` reads the cache or imports the module, and the module imports only the standard library and the glossary.
  - Golden (`python -m dashboard rewrite-golden --runs 3`, 12 real cases): run 1 passed 10/12. The prompt was tightened (fewer numbers, each kept with its original meaning, never "trigger") and the check relaxed to 3 sentences and 55 words. Run 2 passed 12/12, $0.057.
  - **Live round trip** (`python -m dashboard rewrite`, the production path, into `~/agentic-scratch/rewrite-rt`): 3 main-book texts written, 0 failed, $0.0054. Then 8 AI-trader texts: 7 kept, 1 refused by the check ("11:00 ET").
  - About 298 texts are owed, about $0.002 each, so the backlog clears in about 12 feed runs (one day).
  - **Known weakness:** wording slips that the check cannot see (CELH's "the stock has confidence of only 60%", 12-11's "software stock" for META). The original is always under Details.
- **Dismiss (decision 2), built with this stage so the three test leftovers can be cleared:**
  - Low risk, no code, an optional note. It goes through the signed request and the fixer.
  - The fixer only writes an audit row with outcome `dismissed`. It starts nothing, writes no order and hands nothing to the investigator.
  - The Inbox drops a red item whose key was dismissed and shows one grey line, "you dismissed N items".
  - A kill-switch or loss-limit item (`kill:`) cannot be dismissed; the web and the fixer both refuse it (my reading, the less-risk one).
  - A key carries its day, so the same problem on another day is red again.
  - The fixer changed (`ops/fixer/fixer.py`): the human re-installs it.
- **The code-speak check** now skips a Details block with nested disclosures whole. Before, a case file's own "?" ended the skip early.
- **Tests:** `tests/test_trades_tab.py` (new: code-speak on every chip and sheet, with and without a rewrite; list, filters, sheets, the check, the feed section with a fake call, the fence) and the Dismiss tests in `tests/test_actions.py`. Screenshots: 5 screens at 390 px, light and dark, from production data with the scratch rewrites; no code-speak.
- **Next:** Progress; Inbox ("install" as the typed word, the investigator's high-confidence "no action needed" moving to grey); More and Settings.

### 2026-12-15 (night) — DASHBOARD OVERHAUL: mockups approved; stage 1 (Today) built; live 15-minute marks; fix 6

- **Mockups:** 9 phone screens (Today Live / AI trader / All, Trades, a trade sheet, Progress, Inbox, a high-risk approval, More) at 390 px, light and dark, filled from production's feed and ledgers. Published as a private page (claude.ai artifact "Dashboard mockups"). Direction approved; the seven decisions are in CLAUDE.md § Dashboard, "DASHBOARD OVERHAUL".
- **Stage 1 built:**
  - `dashboard/plain.py` is the one glossary: the formats ($, %, per $1 risked, Pacific times), the words, and `code_speak`.
  - `dashboard/shell.py` holds the new look (iOS colours, automatic dark mode, the five-tab bar, manifest, icon, script).
  - `dashboard/today.py` is the Today tab. Today is at `/`; the Digest moved to `/inbox`; every page has the five-tab bar.
- **The live mirror** writes `equity_mark` every 15 minutes of the session (decision 1). The rows start at the unit's next session start, 2026-12-16. Until then the live 1D line is the prior close to the latest close, and the page says when the line starts.
- **Fix 6:**
  - The production feed carried no executor result. Four requests that had finished read as "did not finish" when computed with the new rule on the old feed; with the new feed they are correct.
  - The red list is now three items: the 8-K gap; the refused test deploy of `fix/904263a39616` (it stays red for 24 hours, until Inbox gets Dismiss); and the wrong-code halt of the ladder at 23:43 ET on 12-14.
- **Screenshots (production data, 390 px, light and dark):** no code-speak on any account or range. The AI trader's day read as flat, $2.62 down (under 0.01%); its sign is now shown.
- **Readings, flagged:**
  - Today opens on Live and 1D.
  - "Did not finish" means no result after 30 minutes.
  - The live account shows the nearer of its two safety stops.
  - A missed goal's ring is a fixed 30% red arc.
  - Help "?" stays on every section, now beside the heading.
- **Next:** Trades (with the plain rewrite, decision 4: golden replay and live round trip first), Progress, Inbox (Dismiss, install, the investigator's grey move), More and Settings.

### 2026-12-15 (late evening) — 6c installed and passed; the first phone deploy pulled and cleaned up; every page reachable on the phone

- **6c, verified by the human (SETUP § 11):**
  - The 9f suite passed: 2,556 tests, 0 failures, 0 errors, 13 skipped, finished 21:42:47Z.
  - The fixer copy matched: 31,759 bytes, `f018679f…a33`.
  - The executor template has its new lines, and the dashboard is active.
  - The executor reads the suite and proposals but cannot write them: `touch` got "Read-only file system".
- **Phone tests:**
  - `fix/904263a39616` was refused with "not one commit on today's main", as expected.
  - A fresh fixtest, `fix/0b37c83b2c63`, passed its suite and deployed: exit 0, #urgent "deploy … done". This is `bdb5b72` on main, authored by the investigator.
- **Rulings:**
  - Every 6c reading is approved, weekends as deploy time included.
  - The golden run for prompt-touching fixes from the phone: "not now". Those fixes stay laptop-only.
- **Follow-ups done:**
  - The laptop pulled `bdb5b72`, and it went on to GitHub. A normal commit then removed `docs/investigator-fix-test.md` and its test; `tests/test_investigator.py` is byte-identical to before the fix.
  - Actions and Investigations are now tabs (`pages.NAV`, help in `explain.TABS`; the Controls line now mentions tightening). The phone's More lists them.
  - A test requires every routed page to be on the bottom nav or in More, except `/case`, which opens from Trades.

### 2026-12-15 (evening) — 6b installed and passed; step 6c (deploy from the phone) built; two old defects fixed

- **6b, verified by the human (SETUP § 9):** 9a-9g all passed after 0e1b3ce. The fixtest proposed `fix/904263a39616` at `9ed048fedea1` ($0.07): `docs/investigator-fix-test.md` and, unasked, a matching test in `tests/test_investigator.py`. Its suite ran in `investigator-suite@9ed048...` from 16:37:14 to about 16:43 ET (watched from `agentic`: started by the 16:37 pass, unloaded cleanly); the 16:52 pass ran after it. Pass or fail is on the card (`agentic` cannot read the reports); the reply has the root command to print it.
- **6c, what was built** (CLAUDE.md § Trade Library, item 13; install `ops/fixer/SETUP.md` § 11):
  - Deploy button on the fix card → HIGH RISK preview → `deploy`, reason, code → the fixer (now, or `not_before` the window and started by its 5-minute pass; dropped after 24 h) → the executor as `agentic`.
  - The executor trusts only the commit id. It checks from git and `suite/<sha>.json`: the window, a passing suite on that commit, a clean in-step checkout, the branch still at that commit, exactly one commit on today's main, the investigator's own `classify`, no untracked file in the way. Then it pushes a fast-forward to `~/agentic.git` main and `merge --ff-only` in `~/Agentic`. It restarts nothing.
  - The action unit gets `SupplementaryGroups=investigator` and `ReadOnlyPaths=-/var/lib/agentic-investigator` (to read `proposals.git` 0750 and the suite results 0640, never write the group-writable suite folder).
  - "GitHub behind by N": the feed counts `refs/github/main..main` in `~/agentic.git`; the laptop now pushes `refs/remotes/origin/main:refs/github/main` to vps with each deploy.
- **Readings, flagged:** the window includes weekends all day (the suite's); golden-pending fixes are laptop-only (the golden-after-approval run is not built); a waiting deploy cannot be cancelled; 24 h wait limit.
- **Defects found and fixed:** (1) the feed never ran `actions_section`, so a refused high-risk request never turned the Digest red (the human's 5c test saw it on Actions); a test now requires every `*_section` to run. (2) `execute.py`'s `ROOT` was `ops/`: halt and resume worked only because the unit sets `PYTHONPATH`, and a phone tightening (5d, never yet used) would have failed reading `ops/config/lab.yaml`.
- **Live test plan (SETUP § 11d):** deploy the old 9f fix first (expect "not one commit on today's main", nothing moves), then a fresh fixtest fix (expect the fast-forward, #urgent "done", the grey GitHub note). The laptop pulls that commit next session and may revert the test note.

### 2026-12-15 (afternoon) — 6a installed and passed; old logs scrubbed; step 6b (proposed fixes) built

- **6a, verified by the human:** user and groups as designed; folders as expected; the key file 600 root, 134 bytes; fixer re-installed at the new hash; selftest PASSED (12 checks, `claude-sonnet-4-6` served); the replay diagnosed `gap:main:2026-12-15` (FPDS dropped one connection at 15:43 ET and recovered, $0.12); the timer, the path unit and the dashboard active.
  - SETUP § 4 fixed: the hidden-prompt paste left the key file empty twice (28 bytes). It now uses `nano` and checks mode, length (over 100 bytes) and the key's prefix.
- **Old logs holding webhook tokens (human: delete them; rotation not now):**
  - `orchestrator.log.1` and its copy: deleted earlier this session.
  - A scan of every file under `data/`, `agentic-scratch` and `~/checks` for a webhook URL WITH its token: none.
  - Two archived user journals still hold tokens (from 2026-10-14, before the redaction deployed): `…00065d92d55f3002.journal` (6 lines) and `…00065dd15c915c6b.journal` (2). They are root's; the command is in the reply.
- **6b, what was built** (CLAUDE.md § Trade Library, item 13; install SETUP § 9):
  - After a code-bug diagnosis (medium or high confidence), the model edits files in the investigator's own clone, reset to the deployed commit; code commits `fix/<id>` and pushes it to the investigator's own repository only.
  - The full suite runs on that commit in `investigator-suite@<commit>`: a DynamicUser, no network, no key, no view of other processes, read-only but its results folder. Polkit lets the investigator start exactly that pattern.
  - The report page shows the fix card: files, flags (laptop review, golden replay pending), the suite's result and the diff.
  - Rehearsal on the droplet: the whole suite in an empty environment with a throwaway HOME, 768M: about 6 minutes, green.
  - Gated on the suite folder: before SETUP § 9a, no fix is attempted.
- **Readings, flagged:** the agent's code runs only in the suite unit (the design said pytest in the clone); one pass, no test-and-retry; the 16:30-08:00 weekday window; $1.50 and 2 a day; the laptop-review additions (`ops/`, `config/lab.yaml`, the dashboard's actions, web and identity, `pyproject.toml`); CLAUDE.md and SESSION_NOTES never writable by it.
- **Install (human):** journals deleted (0 tokens left); 9a-9d passed (polkit: only `start investigator-suite@<40 hex>` allowed; suite selftest 16/16).
  - **9e failed one check, my defect:** `~/agentic.git` "not readable". Permissions and the sandbox were fine. Git runs `git-upload-pack` as a child to read a repository by path and strips `-c` config from its environment, so `safe.directory=*` never reached it, and it refused a repository owned by `agentic` as "dubious ownership". The fix's clone and fetch had the same defect. Fixed by giving the child its own setting (`--upload-pack "git -c 'safe.directory=*' upload-pack"`). A regression test uses git's `GIT_TEST_ASSUME_DIFFERENT_OWNER` to reproduce the server (the plain read refused, the selftest's read, the clone and a fetch passing). The tests had missed it because one user owned every test repository.
- **Waiting on the human:** 9e again, 9f, 9g. Then 6c (approve and deploy). (Done: see the evening entry.)

### 2026-12-15 (01:00 ET) — Step 6a: the investigator (diagnose only), built and waiting on its install

- **What it does:**
  - Every red Inbox item gets an "Investigate" link. A press goes through the fixer, which checks it like any low-risk action and hands it to the investigator; nothing runs in the web or the fixer.
  - Failed units, data gaps and production fault cards that stay red for 20 minutes are investigated without a press, at most 6 a day.
  - The model reads logs, the journal, unit status, the code and `git log`/`git show` through seven read-only tools. It writes one report: a summary, cause kind, confidence, evidence (file and line, or journal lines), the fix it would suggest and whether a human must act.
  - Reports are on `/investigation`, and the Inbox item links its diagnosis. "Reply" adds the human's note, and the next run starts from the prior report.
- **Bounds:**
  - Its own Unix user (`investigator`, groups agentic and systemd-journal) and its own API key, in a root-only file read by systemd.
  - Network to the Claude API only (`IPAddressAllow`). The file system is read-only except its own folder.
  - $1 a run, $5 a day (ET), 20 tool turns, a $0.15 reserve before each call.
  - Key files are refused by name and by folder (`.env`, `.config`, `.ssh`, `*.key`, OAuth). Every tool result is redacted. Any sentence naming the live-trading switch is withheld (Constraint #4).
  - It changes nothing. 6b (fix branches with the suite run) and 6c (phone deploy) are not built.
- **Readings, flagged for the human:**
  1. The Messages API with a manual loop, not the Agent SDK (the design's choice). The loop is about 100 lines; the SDK would bring its own tools, which must then be fenced.
  2. `IPAddressAllow` in the unit instead of an nftables rule: the same effect, with nothing to install outside the unit.
  3. It reads the deployed tree, which `agentic` can write. A compromised `agentic` could change what the investigator runs; it already runs every trading program, so nothing new is exposed.
  4. The pinned class_3 model, `claude-sonnet-4-6`, with no thinking and a forced report call.
  5. A `replay` mode investigates the newest real production fault card, at any age. It is the live round trip at install, on the investigator's own key. I did not run the investigator on the production key: the session's safety check refused it, correctly.
- **Found while building:** `orchestrator.log.1` holds Discord webhook URLs with their tokens, from before the log redaction (2026-10-14). The investigator redacts them, but the human may want to rotate the webhooks and scrub the old log.
- **Waiting on the human:** `ops/investigator/SETUP.md` (the key, the user, the folders, the units, the self-test, the replay, switch-on) and the fixer re-install with the new hash.

### 2026-12-15 (00:00-01:00 ET) — Buttons verified; the ladder's peak restored; risk limits from the phone (5d)

- **5b-5c verified by the human:**
  - Root steps 9a-9i all passed.
  - Phone test 9j: a wrong code was refused and shown red. A real-code halt of the ladder ran (exit 0, #urgent "halt ladder done"), and so did the resume.
  - The fixer's audit and the executor's results agree: three rows (refused, started, started) and two results, both exit 0.
- **A side effect I did not warn about when I proposed the ladder for the test:**
  - Every `lab resume` re-based the peak to the last snapshot, so the resume moved the ladder's peak from 100,001.91 to 77,813.14.
  - The ladder sat 22.2% below its peak. Its only safety, the -25% urgent alert, moved from 75,001 to 58,360.
- **Rulings (human, 2026-12-15):**
  1. Restore the ladder's peak. Done at 04:48 UTC, with the ladder's unit not running: `state.json` is back to 100001.913506, and a `ledger_correction` row (row 129, `corrects: high_water_mark`) records the restore. Nothing traded.
  2. A resume that only lifts a halt keeps the peak: `lab.account.reset_kill_switch` re-bases only when the switch was tripped. The dashboard's resume preview says which.
  3. Risk limits from the phone, tighten only: ruling 12 covers code deploys. A tightening is a dated config commit, allowed at any time, effective at the next start. Built (CLAUDE.md § Trade Library, item 10).
- **5d, what was built:**
  - Controls → Risk limits: 7 limits in one table shared by the web, the fixer and the executor.
  - The flow: a value-entry step, then the HIGH RISK preview, then the fixer, then the executor's one-line edit. The executor validates with the programs' own model, commits with a line in `docs/dashboard-rulings.md`, and pushes to the server's repository.
  - Tests: a throwaway git repo with a bare origin covers the commit, the dirty and stale refusals, the model refusal, and the main kill switch through `RiskLimits`.
- **For the laptop:** a phone tightening lands in `vps` first. Pull `vps` before pushing. A push would be refused as non-fast-forward anyway, so nothing can be overwritten.
- **Waiting on the human:** re-install the fixer (SETUP § 10, the hash above).

### 2026-12-14 (night, last) — 5a verified; steps 5b-5c: the buttons, built

- **5a, verified by the human and from the agentic account:**
  - The forged-header test PASSED from the phone (Shortcuts): one login value, the owner's; `forged@example.com` nowhere.
  - The authenticator is enrolled, and a live code matched.
  - `agentic` cannot open `/run/dashboard/web.sock`: `ls`, `curl --unix-socket` and a Python connect were all refused.
  - Nothing listens on 8050. `tailscale serve status` shows only the unix proxy.
- **5b-5c, what was built** (CLAUDE.md § Trade Library, item 9; install: fixer SETUP § 9):
  - **The web side (`dashboard/actions.py`, `web.py`).**
    - The preview is a GET that renders only.
    - The one POST, `/action/confirm`, checks: identity, the pinned Origin, CSRF, the allowlist, the preview token, the 5 minutes, and for halt and resume the typed name, the reason and the code's shape.
    - It writes ONE signed file into the queue and nothing else. The AST fence lets only `actions.write_request` write.
    - Pages: Controls, Actions.
    - The Digest gives an "Approve a restart" link on a failed allowlisted unit, and shows a refused high-risk request red.
  - **The fixer's queue mode.**
    - It re-checks everything; only the fixer can verify the code.
    - The state is saved before anything acts.
    - A wrong code is counted; 5 in 15 minutes lock halt and resume.
    - Each decision is one audit line, never the code.
    - The queue is left empty: an in-flight dot file is waited for and one abandoned 5 s is deleted, so the path unit cannot loop. Found while writing the runbook: with the old 60 s stale rule, an abandoned file would have re-triggered the path unit past systemd's trigger limit.
  - **The executor (`ops/fixer/execute.py`, `agentic-action@<id>`).**
    - It re-checks the fixer's order (the file owner must be `fixer`).
    - It runs the human's own halt or resume command once, writes the result and sends #urgent.
- **A defect found by the tests, fixed:** when the phone closed the connection after a 303, the empty-body write raised BrokenPipe. The handler then sent a 500 saying "nothing was queued", although the request WAS queued.
  - An empty body is no longer written.
  - A closed connection is left alone.
  - A 500 now says to check `/actions`.
- **Readings, flagged:**
  - The preview is a GET (the design said a POST): it renders and changes nothing, and the POST is what is guarded.
  - The actions offered are restart, halt and resume on main, ai-trader, live-mirror and ladder.
  - Reply waits for step 6.
  - Risk-limit tightening is not built: ruling 10 (tighten-only from the phone) and ruling 12 (no phone deploy for risk limits) need one reading from the human.
  - The mechanical breaker has no button.
- **Tests:** `tests/test_actions.py` (new) covers the whole path through the real socket server (preview → confirm → fixer → executor), every refusal at each stage, replay, a code used once, the lockout, junk in the queue, the shared allowlist and signature, the units and the polkit rule.
- **Waiting on the human:** fixer SETUP § 9 (9a-9i), then the phone tests 9j: a wrong code, then a real halt and resume of the ladder.

### 2026-12-14 (night, later) — Fixer verified; step 5a: the socket, the owner, the authenticator

- **Fixer setup, verified from the agentic account:** user `fixer` (uid 997, gid 987); the installed script is byte-identical to the repo (sha256 63c9c558...); the timer is enabled and fires every 5 minutes as `fixer`; a pass by hand succeeded; `state.json` lists the six allowed units, none acted on; no `actions.jsonl` yet (nothing has failed). The polkit rules folder is not readable from agentic: the refusal tests (4a, 4b exit 1) and the allowed test (4c, exit 0) are the human's outputs. The web unit restarted with the Plan fix: Plan answers 200.
- **Step 5 split** (ruling 2026-12-10, item 8: no button before the forged-header test passes):
  - 5a: the web on a Unix socket, the owner pinned on the server, `/whoami`, the authenticator enrolment. BUILT tonight.
  - 5b: the queue, Approve and Reply on Tier-1 items, CSRF, the confirm step.
  - 5c: the high-risk buttons with the code.
- **5a, what was built** (CLAUDE.md § Trade Library, items 8-9):
  - `dashboard/identity.py`: the login header is trusted only over the socket, only as one value, only when it equals the pinned owner.
  - The droplet and the phone are signed in as the same Tailscale user (not tagged), so `pin_owner.py` takes the owner from the server's own sign-in.
  - Tailscale 1.106.4's `serve --help` lists `unix:` targets.
  - Smoke test on the droplet: `python -m dashboard serve --unix` served Home and `/whoami` over a socket.
  - The authenticator: RFC 6238's published SHA-1 vectors pass; the secret is the fixer's alone.
- **Waiting on the human:** the root steps (dashboard SETUP § 6, fixer SETUP §§ 2, 7, 8) and the phone's forged-header test.

### 2026-12-14 (late) — Memo ON from 12-18; phone tables stack; the Plan tab's 500

- **Ruling (human, 2026-12-14):** the weekly memo is switched ON (`memo.enabled: true`) from the Friday 2026-12-18 weekly. The default in code stays off; the shipped config is on.
- **Phone width (human request: "I only use the phone; check every tab at 390px"):**
  - The earlier phone screenshots were not 390 px. Headless Edge cannot make a window narrower than about 492 px, so they were 492 px layouts cropped. The real check loads each page in a 390 px iframe and reads its scroll width (`scratchpad/measure.ps1 -Shots`).
  - At a true 390 px, all 15 views fit the screen (scroll width 390): Digest, Guide, Experiments, Home, Report card, Plan, Trades (and its ideas and main-book views), a case page, Returns, Momentum, Learning, Health, More.
  - The fault the human saw: wide tables scrolled sideways inside their cards, and on Home the kill-switch table's last column (the distance bar) sat past the card's right edge.
  - Fix: a table of 4 or more columns stacks on a phone (`pages.table`, class `stack`), one block a row, its first cell the heading, each other cell a line with its column's name. Narrower tables are unchanged. The desktop is unchanged.
- **Bug found by the same check: the production Plan tab answered 500.** The overnight watch writes each flag as an `[id, why]` pair; the page called `.get` on it. Fixed (`pages._flag_text`); the test fixture now uses the watch's real shape.

### 2026-12-14 (night) — Ruling: the main-book judged thesis check is deferred; the weekly memo started

- **Ruling (human, 2026-12-14):** the main-book judged thesis check is DEFERRED until a judged position can open again. It is not built. The main book's case folders wait with it (they were to come with the checks).
  - Why: all 77 open main-book positions are rules-based, and the judged sources have been measurement-only since 10-14 (see the 12-11 entry).
  - Recorded in CLAUDE.md § Trade Library, item 4.
- **Step 4, what is left:** the weekly memo, then the cited-news recording, then the step-4 report.
- **Fixer setup:** the human is running the steps from `ops/fixer/SETUP.md` and will paste each output, the two refusal tests included.
- **Weekly memo, BUILT, OFF** (`memo.enabled: false`; details in CLAUDE.md § Trade Library, item 6).
  - Survey: the audit log's net fills by sleeve match the main broker account exactly (47 positions, no mismatch), so production and the golden share one path. Open main-book positions: momentum 15, mechanical 30, SPY, SGOV (77 lots in 47 names).
  - First run (12-11): the grade flagged "S&P 500" (an index name: now allowed).
  - Golden, first pass 2/3: 12-04 failed on "100% cash" (the facts' "100.0%") and "betas above 3.0" (AMAT's 3.00). Figures are now compared by value; fresh golden 3/3, $0.58.
  - What the memos say: the main book is about 89% invested and 83% beta-weighted, with no bearish offset; its biggest single risk, each week, is a broad sell-off through SPY (29%) and the high-beta momentum and mechanical names (ENTG, HPE, BE, INTC, NVDA, AMAT). The AI trader's books are small and near flat in beta.
  - Known weakness: searched facts can be wrong (12-11: "Tuesday 16 December"; Dec 16 is a Wednesday).
  - Screenshot: the Home card with the 12-11 golden memo, scratch server (`memo-home-desktop.png`, `memo-home-phone.png`).
- **Cited news, BUILT and live from the next session** (details in CLAUDE.md § Trade Library, case files).
  - Every searching AI-trader pass records the results its search phase returned and which ones its text cited. The lab's client subclass reads them from the search transcript before elision, so the request is byte-for-byte the same and the main book's client is untouched.
  - Live round trip (`planner-golden --live`): PASS, 19 results, 6 cited, $0.26.
  - The no-search replay in the same command: 2/3, then 2/3 again on a re-run, failing different cases on the known habits (a fund outside the universe, GLD's own trend). Prompts unchanged; the replay never searches, so the news code is not in its path.
  - On the case page: "News the pass saw", cited first; a title is escaped, and only an http(s) address becomes a link.

### 2026-12-11 (night) — Past cases A/B ON from 12-14; the first thesis checks

- **Ruling (human, 2026-12-11):** the past cases go to `mode: ab` from the 2026-12-14 session. A new config field `past_cases.start` makes the date explicit: no arm is drawn before it.
  - The 12-11 evening draft for Monday ran before the switch, so Monday's first pass to draw an arm is the 08:45 morning update.
- **Goldens, with the cases arm on against off:**
  - planner-golden: 8/9 on against 6/9 off;
  - prep-golden: 4/4 on against 3/4 off.
  - The failures are the known planner habits: GLD's own trend, an untagged contrarian long, a fund outside the universe.
  - The live round trip (`planner-golden --live --past-cases`) passed: the block went into the production request path with search, and the model returned a valid plan with no refusals.
  - Spend: $6.15 in all.
- **First thesis checks, 2026-12-11:**
  - 09:50: SMH broken, TLT intact, COST broken.
  - 12:30: SMH weakened, TLT intact, V weakened.
  - About $0.0025 a check.
  - The library's first sync wrote 171 cases.
- **Main-book judged thesis checks: nothing to check.**
  - The 77 open main-book positions are all rules-based: momentum 41, mechanical 30, sweep 4, baseline 2.
  - The judged sources have been measurement-only since 10-14, and no judged position is open.
  - The check is not built yet; this is for the human to rule on.

### 2026-12-10 (night, last, later) — Rulings: thesis check ON from 12-11; past cases by option A, built OFF

- **Rulings (human, 2026-12-10, night):**
  1. The AI trader's thesis check is ON from the 2026-12-11 session, log-only as built.
  2. Past cases are matched by option A.
  3. The fixer setup steps were re-sent as single root commands, with the two refusal tests and the web restart.
- **Thesis check, switched on:** `lab.yaml ai_trader.thesis_check.enabled: true`. The checks' call in the tick is now wrapped: a failure logs, cards a data gap ("AI trader thesis check") and never stops the tick.
- **Past cases, built (`lab/past_cases.py`, `planner.past_cases.mode: off`):**
  - It reads the trade library's closed cases with the standard library only.
  - Matching:
    - The morning update matches the draft's scenarios under the draft's regime call.
    - A re-plan matches each armed trigger under the regime call it was armed under (its `trigger_armed` row). Before that fix, a re-plan's triggers had no regime, so rank 1 could never match.
    - The evening draft and the 09:21 plan take the latest regime call on the ledger, one case per setup.
  - **Found and fixed while testing:** the case-folder rule now matches `library.folder` (strip, not underscore). A test holds the two equal. The loader also reads each case's folder from its index line.
  - Refused ideas carry no setup in the library (the proposal row has none), so they match only by instrument and direction (rank 3). They never match in regime-only mode, because they have no regime either.
  - A re-plan with nothing armed falls back to regime-only mode (my reading).
  - The production library does not exist yet. It is first written at the AI trader's 08:40 start on 12-11, so the golden replays need a library built from the ledger in scratch first.
- **Tests:** `tests/test_lab_past_cases.py`, 12 tests: the arm, the folder rule, the loader, option A's ranks and round robin, regime-only mode, dollars masked and P&L never shown, the config, the off/control prompt byte-identical, armed triggers carrying the arm, a failed read carded, the evening draft's cases, and the import fence.
- **No look-ahead:** every block is cut at the pass's own moment (`as_of`). A case counts only if it closed before that moment, and each of its parts (grade, review, lesson) only if recorded before it. In production this filters nothing.
- **Golden flags:** `planner-golden --past-cases` and `prep-golden --past-cases` rebuild the trade library from the production records into scratch (read only), and replay with the cases arm always on.
- **Scoreboard:** the planner section gains "past cases in plans", which shows for each arm the plan passes, triggers armed and closed trades in R. It appears only once an arm is recorded.
- **Next:** planner-golden and prep-golden off against on, plus a live round trip. Then the main-book thesis checks, the weekly memo, the cited news and the main-book case folders.

### 2026-12-10 (night, last) — Step 4, part 1: the AI trader's daily thesis check (built, OFF)

- **Built:** `lab/thesis_check.py`, `lab/thesis_golden.py`, `AiTrader._thesis_checks` / `_thesis_check`, the `thesis-dryrun` and `thesis-golden` commands, the case-file part, the scoreboard section and the Friday card line. `thesis_check.enabled: false`; the switch is a reviewed commit. Details in CLAUDE.md § Trade Library item 4.
- **Golden cases chosen from the ledger, facts checked first (SIP daily bars):**
  - MRVL call, Dec 3 09:50: Dec 2 opened 5.8% below the Dec 1 close, which is the invalidation's own "gaps down more than 5% on the print". This is why the session gaps were added; before them, today's levels could not show it. Expected: broken.
  - NVDA put, Nov 20 12:30: Nov 18 opened up 2.4%, so the invalidation's >7% gap did not happen. But the thesis was the sell-the-news reaction at that open, which gapped UP, and a Nov 19 headline reversed one stated headwind (H200 approvals). Expected: weakened or broken. An earlier prompt let haiku think the earnings were still ahead, and it answered intact 3/3 for that wrong reason. Hence the "written on <day>" note on an undated catalyst.
  - CRWD's "reclaims the prior close" means the opening day's (Nov 20, 229.44), which was never reclaimed; the levels then gave only the latest prior close. Fixed with the opening day's levels (above or below only). The case was left out: a Guggenheim upgrade is itself named in its invalidation, so the answer is open.
  - GLD was left out: its invalidation's "$353 recent low" sits above every price since entry, so the level was mis-stated at entry.
  - COST, today 12:30: the invalidation's "before 11:00" clause ended before the 11:01 entry. Expected: intact or weakened.
- **Results:** golden 10/10, 30/30 runs, $0.077. The live round trip (today's 3 positions at 12:30 through `_thesis_check`, scratch ledger) gave SMH intact, TLT intact and COST weakened, $0.0024 each; the production ledger was untouched (md5).
- **Known weakness:** a reason can assert what haiku cannot know. NVDA's says "put now worthless with hours to expiration"; it is never told the expiry, and the put was winning. `invalidation_met` sometimes contradicts the reason. Log fields only.
- **Next in step 4:** the main-book judged checks (log-only, $0.25-a-day library meter), past cases in plans (A/B), the weekly memo, the cited news, and the main-book case folders.

### 2026-12-10 (late night, later) — Step 3: self-healing Tier 1

- **Survey: what turns red today.**
  - **Main-book error cards, 11 #urgent since Nov 10:** EDGAR HTTP 500s (8-K ×2, 13F full-text search ×2, 13D, Form 4), one 8-K read timeout, and two Form 4 `IndexError`s.
    - The IndexErrors are not a Tier-2 case: 0e0834d fixed them on 12-04 (a zone suffix on a transaction date emptied the purchase's own cluster). Both happened before the session restarted onto that fix.
  - **Production data gaps since Nov 10 (red):** Alpaca quotes 20 (mostly MSB), form4_insiders 7, form_8k 5, X mirrors 2.
    - The 8-K gaps are one burst of 25 document fetches on 11-24.
    - Quote quality (113) is grey already.
- **What was built:** see CLAUDE.md § Trade Library, "Self-healing Tier 1". In short:
  - retries: 3 attempts, 1 s and 4 s apart, then one attempt a read during an outage;
  - "data back" ledger rows and grey Digest lines;
  - check re-runs for read-only checks that errored;
  - a `fixer` user that restarts six non-trading units once.
- **Readings, flagged:**
  - "3 tries" means 3 attempts, so the design's 16 s pause is never used.
  - Only read-only checks are re-run: the round trip check placed orders.
  - `dashboard-feed` is not restarted: its own timer re-runs it.
  - A re-run weekly re-sends its cards.
  - Resolution is wired for form_8k, form4_insiders and quotes only. The X-mirror silence check runs once a session, so it cannot see a recovery.
  - A gap reported before a restart cannot clear: it keeps its 24-hour red.
- **Human steps:** `ops/fixer/SETUP.md`: the `fixer` user, the root-owned script, the polkit rule, the unit and timer. Two refusal checks must fail as shown there.

### 2026-12-10 (late night) — Rulings: put wording fixed, lessons backfilled; step 3 started

- **Human rulings:** "No new trades: nothing set up." on exit-only days is fine; a bought put is a long option position betting on a decline, never "short options" (fix the writer, rerun its golden, then backfill lessons for all 447 entries into a separate file, about $2); go on to step 3.
- **Root cause of the wording:** the case facts the writer is given say "direction short", "short via put option on BAC" and the entry tag `short_after_gap_down`; the prompt instruction alone left 6 of 33 golden runs saying "short" or "shorting". Rendering a bearish decision as "bearish (a bought put or a bought inverse fund, never a short sale)" in the prompt only: 11/11 and 0 of 33 flagged.
- **Tonight's 18:30 production run** (the step-2 code): the 3 contract-award declines that had failed every evening were written, two with the model's lessons.
- **Backfill:** runs at the 2026-12-11 18:30 ET evening run: 447 entries owed (about 75 luck by code, the rest one haiku call each, about $1.70), capped at 500 calls and $3. The scratch round trip wrote 4 model lessons (all matching their verdicts) and 49 luck lessons.

### 2026-12-10 (night) — Step 2: the lesson field, the case files, the Trades story cards

- **Today card (human instruction):** each event told once, on the timeline: the entry carries its setup and one-line "why"; a carried-over exit says when it was bought. The separate sentences are gone. "No trades: nothing set up." (and what the plan watched) only on a day with no entry; my reading for a day with exits and no entry: "No new trades: nothing set up."
- **Lesson field:** golden `learn-golden --runs 3`, three rounds:
  1. 10/11 with "ONE sentence";
  2. 8/11 with "at most 25 words";
  3. 11/11, $0.144, once code keeps the first sentence.

  Every failure in the first two was the lesson grade alone: haiku writes a rule, then a second sentence explaining it. The cause, setup and catalyst grades were unchanged.
- **Live round trip** (`learn --limit 3`, scratch journal, the production path): it first failed 3/3. The three pending cases were contract-award declines, and haiku answered setup `government_contract` (a catalyst's name) despite the enum. Production has been failing and retrying these three every evening. After `SETUP_FROM_CATALYST`: 3 written, 0 failed, about $0.0045 each; one luck case got code's lesson, two reason cases got the model's.
- **Lessons seen:** the model words a bought put as "short options" or "short volatility" in several lessons. It is text only and changes no rule, but it matters once lessons appear in plans (step 4). Proposed for step 4's golden: a prompt line saying a put is bought, never short.
- **Case files** (`lab/library.py`), built from production's records into scratch, read-only:
  - 168 cases: 83 trades and 85 ideas not taken; 772 parts, 332 index lines.
  - Every refused idea matched its refusal row (85/85). Every trade has its scan pass or its trigger and plan pass (77 + 6).
  - Live parts: 38 before mirroring, 12 copied (6 proxy, 6 stock), 11 kill switch, 7 premium caps, 2 no skip recorded, 1 halt, 1 leveraged fund.
  - A second sync writes nothing.
  - The AI trader's unit writes them from its next session start (08:40 ET); the first sync backfills every case.
- **One writer (my reading, flagged):** the design table had the live mirror and the learning run each write their own part. Here the AI trader's unit writes every part and reads those two as files, so the live-money mirror's code is not touched.
- **Trades tab:** story cards (why, plan, result, lesson and verdict, live copy or why not, a case link); views for ideas not taken and the main book (10 closed judged trades, joined to their decision records by the feed). The `/case?id=` page shows every part and the raw record. Its id is a folder name by whitelist; a path reads nothing (tested).

### 2026-12-10 (evening) — Rulings on the three designs; step 1 (the dashboard look) built

- **Design:** `docs/design/2026-12-10-library-selfheal-ux.md` (trade library, self-healing and action inbox, UX pass). All 16 decisions ruled as recommended; recorded in CLAUDE.md § Trade Library, Self-Healing and the Dashboard Look, with the scoped n >= 20 exception noted in § Standards item 2. Build in six steps, each reported with screenshots and approved before the next.
- **Step 1 built:** Direction A (light cards, warm grey page), automatic dark mode in the cockpit colours; the Inbox at the top ("All clear" when empty, no buttons yet); trend lines in the three tiles; the session timeline under Today's sentences; rings for goals met and the two nearest decisions; a phone bottom nav (Digest with the red count, Trades, Experiments, More) and a `/more` page; one script for chart hover, 60 s live updates through the read-only `/api/digest` (market hours, swap only when the feed changed), and pull-to-refresh in the home-screen app; a `<noscript>` refresh fallback. CSP adds `connect-src 'self'`. Digest weighs 41 KB on real data.
- **Seen in the screenshots:** the live tile read "-0.00%" (fixed: flat figures read "0.00%"). The Today card now tells the same entries twice (sentences, then the timeline), which is open for the human to call. Today's real red item was an #urgent at 14:53 ET: a Form 8-K fetch ReadTimeout (a measurement-only source), the case the Tier-1 retry is meant to absorb.

### 2026-12-10 — Ruling: wider stops CLOSED, no change; the dashboard's readings approved

- **Wider stops (replay B of 2026-12-02) closed by human ruling:** no fixed stop width beat the model's own stops, and fixed 1.0x ATR was clearly worse; the model keeps setting its own stops within the existing 1%-25% bounds. The Experiments card moved to the closed list with that verdict (replay A, options against stock, was already ruled 2026-12-02: option risk stays at 2%). Eight active cards remain.
- **Every other reading of the build below approved:** the letter's two newest rulings, the hard-coded holiday list for estimates, the fund book's status line, the YAML as page text only.
- The web unit was restarted onto `d0ffb1b`; verified: active, `/`, `/guide`, `/experiments` 200.

### 2026-12-09/10 (night) — Dashboard: make it understandable ("?", Guide, Experiments, Friday letter)

Human request 2026-12-09, later: read-only as always, phone-first, 390px screenshots before deploying.

- **"?" on every section of every tab** (`dashboard/explain.py` `HELP`, 45 texts): two or three plain sentences each, what it is, why it matters, what good looks like. `card()` and the Digest's `_section()` now require a help key; the Digest's tiles and the Trades table became sections so they carry one too. Tested: every `<section>` on every page has its "?", every text is 2-3 sentences with "good looks like", no Digest text says "R".
- **Guide** (`/guide`): the three experiments, what each tab answers, the glossary of 16 terms (each one sentence plus "good looks like").
- **Experiments** (`/experiments`, `config/experiments.yaml`, `dashboard/experiments.py`, computed by the feed). Nine active cards at the build (values from the scratch feed of 2026-12-09 night):
  - AI trader under the planner: session 5 of 60; -1.1% against SPY -1.9% since Dec 3; 2 plan trades closed, mean -0.28 per unit of risk.
  - Fund ideas vs single names: session 6 of 20, about Dec 30.
  - Live mirror: session 23 of 60 (from mirroring_started 2026-11-06); on the same 12 trades live -0.60 vs paper -0.58; 22 paper trades not copied.
  - Call proxies: 6 of 20 closed; stock -0.64 vs the paper options -0.43.
  - Momentum vs SPMO: day 56 of 365; v1.1 -0.9% vs SPMO -12.1%. Shadows: day 56 of 182; the leading variant x_thread +3.0% vs v1.1 modelled -1.2%.
  - Contract-award sizing unlock: "? of 25" until Friday's weekly writes `data/sizing_unlock.json` (new: `orchestrator weekly` writes it beside the report's own line; `forward.report.sizing_unlock_status` shares the line's events through `_unlock_values`).
  - Learning hypotheses: 0 of 20 (none proposed yet). Wider stops / options-as-stock: the evidence is in, waiting for the human's ruling.
  - Closed with verdicts: the brief A/B, Quiver, attention momentum, the execution test, the public event signals, the published intraday strategies, 2c, the standards text.
- **Friday letter** (`dashboard/letter.py`): templates, no model, percentages only, at most five sentences. Shown on the Digest (this week so far; the finished letter leads from Friday 17:00 ET). **New capability, flagged to the human: the feed now sends one card a week to #reports** (marker `letter-sent-<Monday>` in `~/dashboard-feed/`); never from a hand run into another directory, never while the board, learning or experiments section failed.
- My readings (flagged): the letter's "what changed" names the two newest ruling commits of the week; the holiday list for estimates is hard-coded through 2027; the fund book's status counts closed AI-trader trades since Dec 2 and leaves the fund/single split to the grading run (it needs the broker's asset names).

### 2026-12-09 (late night, later) — Missing quotes nothing waits on: a grey note, decided by the session

After the wide-quote change, the Digest's one red item was "Alpaca quotes: no usable quote for MSB for 15
minutes". That card has come once a session day, always for MSB, since 2026-11-06 (97 cards since 2026-10-16).
MSB is a mechanical copy of a congressional purchase bought 2026-09-08. That arm has no price stop, and the
holding's time exit falls about 2027-09. The human's ruling: option (a), with a refinement. A missing-quote card is
grey only when the symbol is held only by the mechanical arm or the momentum sleeve AND no order, rebalance or exit
is due on it that session. Everything else stays red: judged, aggressive, the AI trader, and any name with an order
due, including momentum on its rebalance days.

- **The session decides, not the dashboard.** `orchestrator.quotes.quote_gap_test(gate, mechanical=, momentum=)` is
  installed on the main session's price source (`AlpacaPriceSource.quote_gap_routine`).
- **The test's checks**, in order:
  - The symbol must be held by the mechanical or momentum sleeve and by no other sleeve.
  - No option on it may be held (the contract symbol's root, then 6 digits, C or P, 8 digits).
  - No order may be working on it (`reserved_close`, `pending_open_units`).
  - The mechanical arm reports no time exit due: `MechanicalEngine.exit_due`, a slice that reaches 367 days by
    23:59 New York today, or a close already working.
  - The momentum sleeve's `rebalance_due` is false: this month's rebalance is recorded as done. On the first trading
    day before it starts, while a rebalance carries, and in a month without a usable plan, it is due.
  - A name not held, an engine not running, or an error in the test reads as "something may wait".
- **The card when the test passes:** source "Alpaca quotes, nothing due", ending "...; held only by the mechanical
  arm, with no order, rebalance or exit due on it this session: only its valuation waits". Otherwise the old red
  "Alpaca quotes" card goes out, as it does in every process with no test installed (the lab).
- **Once a symbol a day, with escalation.** A nothing-due gap is re-tested while it lasts. If something falls due the
  same day, the red card goes out once.
- **Digest:** the grey note reads "no quote for MSB, nothing due on it"; any other "Alpaca quotes" card stays red.
- **Tests:** `tests/test_quote_gap.py`, 19 cases:
  - every red path;
  - both sleeves together;
  - the engines' due checks, including the 367-day boundary and a New York date at the turn of the year;
  - the price source's two cards and the escalation;
  - a failing test;
  - the session wiring.

  Plus a Digest test in `test_dashboard.py`.

### 2026-12-09 (late night) — Wide quotes: one card a day, a grey note on the Digest

The Digest's only red item was "Data gap (main): Main book: data missing (Quote quality), 7 cards". The human asked
what these cards are and whether they affect any decision or exit.

- **What they are:** `execution.quotes.QuoteReader` sends a card when a held name's quote is wider than 2% of its
  mid. That's the 2026-11-04 rule: the valuation is skipped, the last mark stands, and a stop compares the last trade
  instead of the ask.
- **Who reads them:** the momentum sleeve, the mechanical arm, and the exit engine.
- **How often** (run log, 2026-11-05 to 12-09):
  - 975 wide readings in all, logged once per symbol per engine per day: 34 to 84 a session day, median 39.
    Mechanical 632, momentum 330, equity exits 13.
  - About 94% fell before 10:00 ET (09:3x 268, 09:4x 281, 09:5x 265). That is the free IEX book thin after the
    open: even CVX, MSFT, BRK.B and PLTR read a 5-6% median spread then.
  - Chronically wide names: MSB (median 31%), ESE 17%, ALKS 15%, LTH 14%, ESAB 11%.
  - Only 5-6 cards a day reached Discord. `datahealth`'s burst cap (3 per source per 30 minutes) picked an arbitrary
    few, so the ledger showed 136 cards from 975 readings.
- **Effect on decisions and exits: none found.**
  - Orders are priced from a separate source (`_prices`, `_bids`), not from this reader.
  - The exit engine's stops still trigger on the last trade. The log shows no stop without a trigger, and no
    momentum order left owed for want of a quote.
  - The only effect is that a mark (and the mechanical breaker's sleeve value) lags by up to about 30 minutes after
    the open.
  - The lab accounts received none of these cards.
- **Change (the human's ruling):**
  - The main book's three engines record wide quotes in one tally (`orchestrator.quotes.MAIN_BOOK_WIDE`). Each wide
    symbol is still logged at INFO once a day.
  - When the session stops (in the `finally` block, so a crash sends it too, once a day), it sends ONE "Quote
    quality" card: holdings by engine, how many only before 10:00 ET, the widest three, and the names still wide
    later.
  - The AI trader keeps its per-symbol card, because there a wide quote refuses an entry.
- **Digest:**
  - Quote-quality cards are a grey note with the count ("wide quotes on 39 holdings, handled by the rules"). The
    count is the newest summary's number, or the distinct symbols of the old per-symbol cards.
  - Failed units are now red, per the human's list.
  - Every other production data gap stays red. "Gaps that block trading or exits" has no machine test yet, so I
    took the reading that shows more.
  - Production #urgent cards stay red; the live account's faults reach #urgent.
- **Tests:**
  - `test_quotes.py`: the exit engine and the mechanical arm record into the tally and send no per-symbol card; the
    summary's wording; once a day; the observer's 60-character key keeps the count; every engine is wired.
  - `test_dashboard.py`: wide quotes are a grey note; failed units are red.

### 2026-12-09 (night) — The Digest tab: the dashboard's landing page

Built on the human's request, approved with two changes after review of the 390px and desktop screenshots, then
deployed. `src/dashboard/digest.py` holds the logic: templates over the same sources, no model call. Home moved to
`/home`; the Digest is `/`.

- **Status:** only three things turn it red (the human's change 1):
  - kill-switch states: tripped, halted, or near (within a quarter of the switch's own span);
  - production #urgent cards in the last 24 hours;
  - production data gaps in the last 24 hours.

  Everything else is a grey note: cards from the alert ledger's `scratch` source (hand runs and one-off checks, e.g.
  "3 test-run data gaps"), failed deliveries, failed units, and a stale or failed feed. My reading, flagged to the
  human: "never red" covers every card from hand runs and checks, so a scheduled check's #urgent failure card is a
  grey note too. On 12-09 that left one red item (the main book's quote-quality data gap).
- **Chart** (the human's change 2): SPY is 100 on the earliest start. Each account joins the SPY line at its own
  first day, and its start point is labelled. On 12-09 the live account (joined Nov 5) ended at 87.6 against SPY's
  93.1, which matches its −7.05% against SPY's −1.20% over its own days.
- **This week's lesson:** the feed now records `learning.new_this_week`, the patterns flagged on today's journal that
  were not flagged on the journal as it stood 7 days ago. On 12-09 there were none, so it reads "Nothing new yet."
- Kill entries in the feed carry `span`.
- The svg line chart gained an index format and labelled marks.
- Tests: 12 Digest tests, including that the tab never says "R". The full suite passes.
- **Screenshots at 390px:** Edge cannot size a window below about 500px, and the site refuses framing. The phone shot
  renders a saved copy of the page in a 390px iframe (`C:/Users/Public/dashshots/phone390.html`).

### 2026-12-09 — The read-only dashboard: built, NOT deployed (design summary and screenshots to the human first)

**Ruling (human, 2026-12-09):** a read-only dashboard over Tailscale. The full rules are in CLAUDE.md § Read-Only Dashboard; install steps are in `ops/dashboard/SETUP.md`.

- **Built:**
  - `src/dashboard/`: the feed, web, pages, views and svg modules.
  - `lab/scoreboard_run.py`: the Friday board's inputs and sections, moved out of `lab/__main__.py`. The Friday command and the feed now run the same code.
  - Unit files in `ops/dashboard/`.
  - Tests: `tests/test_dashboard.py`, 63 at the build.
  - Topology entry `dashboard`; the goals fence admits `scoreboard_run` and the feed.
- **Measured on the droplet**, from the scratch copy with production data read-only:
  - The feed runs in 5-8 s with a 62 MB peak RSS. The feed file is 180 KB.
  - The web holds 50 MB RSS after every page has loaded. Pages render in 10-150 ms; the first Trades view takes 1.2 s while it imports the lab account module.
- **Not verifiable without root:**
  - The unit's sandbox (`ProtectHome=tmpfs`, bind mounts): the user manager cannot create mount namespaces.
  - The install checks in SETUP.md cover it.
- **The feed's momentum holdings** read the audit log raw, line by line. The log is compact JSON, and its `trails()` re-reads the file once per decision.
- **Two different SPMO lines on the momentum card:**
  - `spmo` is a shadow book that holds SPMO at 10 bp a side.
  - `SPMO` is the fund's closes.
  - The page labels both.
- **Headless Edge cannot render below about 500 px wide.** The 390 px phone shots are cropped by that floor, not by the layout. Check on a real phone after Tailscale is installed.

### 2026-12-08 (evening) — Standards reworded and ON from 12-09; scorecard readings approved; the live-vs-paper R gap

**Rulings (human, 2026-12-08, second):**
1. Standards line 2 reworded to "Don't chase: if the move has already happened, wait for your planned trigger or skip it." Rerun the same golden replays on vs off; switch on from the next session if on is no worse than off, else leave off and report.
2. The scorecard readings: approved as built.
3. The live vs paper R gap: break it down per trade and report; no live change without a ruling.

**1. Goldens, reworded text, both arms the same evening (wip copies, PYTHONPATH=src, module paths printed).** The test, fixed before the runs: on's total passes (planner ×3 + prep ×2) at least off's, and the scan golden 5/5.

| Replay | On | Off |
|---|---|---|
| Planner (3 sessions × 3, no search) | 4/9 | 2/9 |
| Prep (2 evenings × 2) | 3/4 | 3/4 |
| Total | 7/13 | 5/13 |
| Scan golden (--day-trader) | 5/5, confirm 7/7 | (5/5 on 11-16) |

- Planner failures in both arms: longs against a trend_down regime the model itself called, untagged contrarian. On also: SQQQ outside the universe (11-06 run 1), a failed breakout up on a level above the market.
- Prep failures: on, a second scenario on the same instrument, branch and direction (12-01 run 1); off, a TLT up pullback against its own downtrend (12-03 run 2), the failure this morning's first wording was blamed for. It is the planner's own, not the standards'.
- Spend about $5.
- **Switched on** (`lab.yaml ai_trader.standards: true`). The AI trader reads it at its 08:40 start on 12-09 (the morning update and re-plans); the prep unit's evening draft from 12-09 18:30. Tonight's draft ran without it.

**3. Live vs paper R gap (read-only, `~/scratch/gap.py`; the ledgers, the corrected live ledger, SIP minute bars for the option underlyings).** The question: live −0.60R over 12 closed trades (since 11-05) against paper −0.02R over 70 (since 10-13). Different windows, different trades. Same-trade comparison, each copied trade against its paper twin:

| Opened | Name | Paper | Copy | Paper R | Option as stock | Live R |
|---|---|---|---|---|---|---|
| 11-11 | CPAY | stock | stock | −0.22 | — | −0.19 |
| 11-11 | NVDA | call | proxy | −0.94 | −3.09 | −3.06 |
| 11-11 | TER | call | proxy | −0.72 | −1.21 | −1.08 |
| 11-11 | GLW | call | proxy | −0.99 | −1.86 | −1.91 |
| 11-12 | LUNR | stock | stock | −1.00 | — | −0.55 |
| 11-12 | TRMK | stock | stock | −0.22 | — | −0.12 |
| 11-12 | FIGR | stock | stock | −0.67 | — | −0.64 |
| 11-13 | MOD | stock | stock | −1.06 | — | −0.88 |
| 11-13 | XLE | etf | stock | −1.24 | — | −1.02 |
| 11-17 | DIS | call | proxy | −0.45 | +0.09 | +0.06 |
| 11-17 | TGT | call | proxy | +0.55 | +2.00 | +2.20 |
| 12-08 | V | call | proxy | −0.03 | n/a | −0.02 |
| | **Mean (12)** | | | **−0.58** | | **−0.60** |

The gap, −0.58R a trade, splits:
- **Window, −0.16:** paper over the live window (trades opened from 11-05, n 38) is −0.18R; its −0.02 includes October.
- **Which trades the mirror held, −0.40:** the 12 copied averaged −0.58 on paper; the 26 not copied, +0.00. The mirror traded 11-11 to 11-17 (the losing cluster, three AI-chip calls on 11-11) and 12-08 only.
  - Not copied: 8 before mirroring or refused (11-05 to 11-10: start, ref_id refusals, the halt), mean −0.05.
  - Kill switch, false trip 11-19 to 12-02: 11, mean −0.10. The false trip cost nothing in R.
  - Calls over the premium cap: 2, +1.28 together. Puts over the cap with no stand-in: 4, mean +0.34. SOXS (leveraged): −1.01.
- **Same trade, live against paper, −0.02:**
  - Instrument (stock proxy for the paper call), −0.13 a trade: NVDA and GLW gapped through their underlying stops at the 11-12 open (−3.06R, −1.91R) where the call could lose at most −1R; TGT and DIS ran the other way (+1.45, +0.54).
  - Execution, +0.11 a trade: the live stop (bid or last) closed LUNR, MOD and XLE before the paper's own stop fill; entry fills within ±0.1R of the paper's price except TER; copy delay 28 to 70 s.

Conclusion: execution is not the gap. It is the window and which 12 trades the mirror happened to hold (n 12: not separable from luck). The one structural cost is the proxy's gap risk.

**Rulings (human, 2026-12-08, third), built the same evening:**
1. Live R against the paper twins of the same trades, with skips by reason, on the daily and Friday cards: `lab/twins.py`. The live mirror's daily card shows today's closed copies trade by trade and the totals since mirroring began; the Friday card shows this week and since mirroring began. `lab.goals` now reads live round trips through `lab.twins` (one reading).
2. Proxy overnight gap: revisit at 20 closed proxies. A daily progress line, and one red card to #reports at 20 (`proxy_review_carded`). 6 closed now.
3. Planner refusals at the plan by reason and week, on the Friday card: `lab/plan_refusals.py`.

First read on the production ledgers (read-only, wip code, 2026-12-08):
- Same trades since mirroring began: 12, live −0.60R against the paper twins' −0.58R. Not copied: 22, −0.08R on paper: kill switch 11 (−0.10R), put over the premium cap with no stand-in 5 (+0.33R), no skip recorded 2 (TTWO and STLD on 11-10, the ref_id refusals: their broker_refused rows carry no pid; −0.58R), option over the premium cap 2 (+0.64R), leveraged or inverse 1, operator halt 1.
- Plan refusals: week of 11-30, 1 of 10 proposed (held or traded); week of 12-07, 2 of 39 (untagged contrarian 1, own trend 1). At the fire: one bet per sector or theme 2 (11-30 week), refused or unfilled at the entry 4.
- The goldens' heavy refusal counts (5 to 9 a run) are not in production: the live planner proposes far fewer refused items.

### 2026-12-08 — Standards in the AI trader's prompts (built, OFF: drift for review); the goals scorecard

**Part 1, the standards (human ruling 2026-12-08).** A static section, `lab.ai_prompts.STANDARDS_SYSTEM`, added before the closing line of every AI-trader proposal prompt: the scans, the planner's plan and re-plans, and the evening draft and morning update, which are built on the plan's prompt. Behind `lab.yaml ai_trader.standards`; off, every prompt is byte-identical (tested). No rule moved.

Golden replays, same code, same cases, on and off (production request path; the planner's `--live` is the search round trip):

| Replay | Standards ON | Standards OFF |
|---|---|---|
| planner-golden, 3 sessions x 2, no search | 3/6 | 2/6 |
| planner-golden --live, with search | 1/2 (GLD up pullback against its own trend) | not run |
| prep-golden, evenings 12-01 and 12-03 | 0/2 | 2/2 (4/4 on 12-04, other evenings) |
| golden ai-trader --day-trader (scans) | 5/5 proposal cases, confirm 7/7 | 5/5 on 11-16 |

- Planner: the same failure kind on both sides (longs untagged under the model's own trend_down call), so noise.
- With the standards ON only:
  - GLD and TLT up pullbacks against their own downtrend (both prep failures, and the one live failure);
  - SQQQ and SPXS proposed outside the universe in the 11-06 down case.
- The plausible mechanism is "enter before the move" pulling toward anticipatory entries. The engine refused every one, so nothing invalid would arm; it is drift, not a breach.
- The scans' empty-book case proposed no ideas with the standards on.
- **Shipped OFF** (`standards: false`, 0ef68e3).
- **Four more standards-on prep runs** (same evenings): **4/4 PASS**, drafts of 10-12 scenarios, 1-6 armed, $2.57. Standards on, the prep golden stands at 4 of 6; off, 2 of 2 today and 4 of 4 on 12-04. Both failures were the GLD/TLT own-trend pullback the planner already shows without the standards. The drift is weak, and the human rules on the switch.
- Spend on the replays: about $8.50.

**Part 2, the goals scorecard (human ruling 2026-12-08).** `lab/goals.py`; on the Friday card (month to date and the rolling three months) and on the monthly review's report and card (the month and the three months ending it). The paper AI trader and the live mirror, each goal met / missed with its number. Imported only by `lab/__main__.py`; it imports no prompt builder (`tests/test_lab_goals.py`, both directions); the monthly review renders it after the model's call. The live mirror now writes an `equity_close` row at its daily card (from the 2026-12-09 session; the unit loads code at its start).

My readings (flagged):
- **Return:** daily closes; for the live mirror, its session-start prior-close equity (the 09:30 equity before 2026-11-12), chained with Modified Dietz around deposits. The corrected $126 is not a deposit.
- **Chasing:** the move from the prior close to the entry price (the underlying at order time) in ATR(14), or the measure recorded at entry if larger. A live stock copy is measured on its own fill; a native option copy on the paper plan's underlying.
- **R:** a live stock copy's stop is the paper plan's (its order row carries none).
- **Breaches:** the fixed list in `goals.PAPER_CHECKS` / `LIVE_CHECKS`, each from its rule's date: concentration and 7 DTE from 2026-11-13; no live orders outside regular hours from 2026-12-03. With no entries the goal reads n/a, never met.
- **Rolling three months:** the month and the two before it; the same 8% drawdown.

First read on the production ledgers (read-only, 2026-12-08 ~16:00 ET; the rolling three months start at each account's own start):

| Account, window | Met | vs SPY | Mean R | Chasing | Breaches | Max DD |
|---|---|---|---|---|---|---|
| AI trader, November | 1/5 | -2.87 pts | -0.12R (38) | 32% | 0 of 37 | 13.74% |
| Live mirror, November (from 11-05) | 1/5 | -6.87 pts | -0.62R (10) | 55% | 0 of 14 | 8.44% |
| AI trader, Dec to date | 4/5 | +0.98 pts | -0.17R (7) | 0% | 0 of 5 | 2.57% |
| Live mirror, Dec to date | 4/5 | +1.51 pts | -0.52R (2) | 0% | 0 of 1 | 0.00% |
| AI trader, 3 months (from 10-13) | 2/5 | +4.51 pts | -0.02R (70) | 32% | 0 of 72 | 13.74% |
| Live mirror, 3 months (from 11-05) | 1/5 | -5.37 pts | -0.60R (12) | 50% | 0 of 15 | 8.44% |

### 2026-12-07 — First overnight cycle; pre-market branch fallback; option premium at arming; the August refresh timer

**First run of the overnight cycle (Mon 12-07):** the Friday 18:30 draft was written ($0.33, 8 scenarios, none refused) and the 18:50 check passed. The 21:00 and 06:30 watches ran with no flags. The morning update wrote the plan at 08:46:14 ($0.28) and armed 2 evening scenarios (a QQQ put and an AMZN put, both orb). The 09:35 check passed on the morning path. QQQ and XLI had no live branch: IEX had no pre-market trade for either before 08:46 (checked against the raw bars), and the QQQ scenario was armed anyway. The 12:00 re-plan armed SMH, GS and LLY (call, contrarian); LLY fired at 12:20 and was refused at the fire (one contract $4,250 against a $1,933 budget). The MRVL call opened 12-01 stopped out at 09:38 (9.90 to 2.79, −0.72R).

**Rulings (human, 2026-12-07), built:**
1. Pre-market branch: IEX, then SIP pre-market bars, else unknown, carded, and the morning arms nothing on that instrument (`PlannerEngine.premarket_fallback`, `without_unknown_branches`). Prompt unchanged.
2. Option premium at arming: fits / nearest strike or expiry that fits / the stock for a call / refused, each an `option_affordability` row (`PlannerEngine.affordable`; `select_contract(..., budget=)`, used at the fire for planner triggers only). Counted on the scoreboard and the Friday card.
3. `agentic-rh-refresh.timer` (root unit, a one-shot for 2026-08-27 10:03 ET): it fired once that day, `NEXT` is empty, the stamp is present, so it does not fire again, even at a reboot. But its script refreshes the same rotating grant in the same file as the mirror, non-atomically, so a run would race the mirror's refresh and could strand it (the mirror then halts). The script now refuses without `--i-hold-no-live-grant`; the unit files are out of the repo; the installed units need root to remove (runbook 2c, updated). `agentic` has no passwordless sudo. The mirror's `TokenStore` refreshes on every call within its margin before expiry and stores the rotated pair atomically before use (it refreshed at 09:30 today).
4. The weekend runbook runs Saturday (human).

**My readings, flagged:** an unknown branch blocks every morning trigger on that instrument, not only those naming a scenario; "if the plan allows" means the stock passes every planner rule; a missing chain, or no contract clearing the floors at arming, arms unchecked (the fire still checks the budget); a fund's call becomes the ETF (configured funds list).

### 2026-12-04 — Friday fixes; the overnight prep cycle built (OFF)

**Fixes (approved, deployed 0e0834d):**
- The planner's pre-open step now waits until 09:21 and writes the plan before the open (12-03/04 plans were written at 09:31). Monday's 09:35 check (`planner-plan-before-open`) fails unless the pre-market plan was written before 09:30.
- Form 4: a transaction date with a zone suffix ("2026-08-25-05:00") emptied the purchase's own cluster, so the item builder raised IndexError and the poll failed (11-03, 11-06, 11-16, 12-03). Dates are now normalised to YYYY-MM-DD, and a purchase is always in its own cluster.

**Found while building:** `AiTrader.spent_today` did not count `plan_pass` rows, so the planner's passes (about $0.85 a day since 12-03) were outside the $3 cap. Fixed with the prep cycle, whose evening pass is charged to the session it prepares.

**The overnight prep cycle (human ruling 2026-12-04), built, `prep_enabled: false`:** see CLAUDE.md.
- **Dry run** on Mon-Thu evenings (sessions 12-01 to 12-04): 3 of 4 passed. The failure was the model naming a branch `gap_flat` three times on 12-02, now normalised to `flat`.
  - Scenarios per evening: 5 / 7 / 6 / 8. Morning plans armed 1 / 3 / 4 / 3 triggers.
  - Closed trades: evening_scenario 1 (−0.67R), morning_change 1 (+0.43R); the rest pending.
  - Spend $2.41: evening $0.30 and morning $0.30 a day.
- **Golden** (`prep-golden`, 12-01 and 12-02 evenings, 2 runs each): **4 of 4 pass**; 8-12 scenarios a draft, none refused; 3 armed each morning; $2.40.
- **Added daily spend:** about **+$0.30** (the evening pass; the morning pass replaces the 09:21 one). The day totals about $1.15 against the $3 cap.
- **To enable:**
  - the human installs `ops/vps/agentic-lab-ai-prep.{service,timer}` and re-installs `agentic-lab-ai-trader.timer` (now 08:40);
  - then `planner.prep_enabled: true` by a reviewed commit, which runs from the evening that follows.

### 2026-12-02 (night, ~20:30 ET) — Second rulings: trend-only contrarian tested and NOT shipped; inverse stand-ins enabled

**Human rulings (2026-12-02, later, second):**
1. The contrarian tag only against the TREND call, with the risk call logged on every trade; rerun the golden and deploy before 09:21 if it passes, else keep the stricter version and report.
2. XLP/XLV/XLU are equity: confirmed.
3. Enable the live inverse stand-ins, with the first stand-in order carded to #urgent with its translated levels.
4. The monthly review's planner description before the January review.

**Item 1, trend-only contrarian:**
- Built and run through the golden replay: **5 of 12 runs pass** (live 3 of 3, $2.05), against the shipped stricter version's 7 of 12. I set the bar as at least the stricter version's result.
- **NOT shipped:** the stricter version (a long needs the tag under trend_down OR risk_off) stays live from 12-03.
- Every miss is again untagged longs under trend_down, or GLD pullbacks with own trend none, all refused by the engine. 7 vs 5 on 12 runs is within sampling noise.
- The diff was 75 lines in `planner.against_regime`, the prompt's regime paragraph, the tool description, the "before you answer" line and the tests. It is easy to redo; it was not committed.
- The risk call is already logged on every trigger entry (`regime_risk` on the position; the scoreboard groups by trend / risk). The replay now records and reports it too (`by risk call`), committed with this note.

**Item 3:** `inverse_proxy_enabled: true`, deployed (508530d). The first stand-in order sends an #urgent card with the translated stop and target at the order's bound (`_first_inverse_card`, flag `inverse_first_carded`).

### 2026-12-02 (after midnight ET prep) — Rulings: planner ON from 12-03; own-trend pullbacks and the contrarian tag; inverse stand-ins built

**Rulings (human, 2026-12-02, later):**
1. Planner ON from the next session, results partitioned, the brief A/B ended with its results recorded; the brief keeps feeding every plan.
2. A trend pullback follows the instrument's own trend. The market regime governs equity-beta instruments, with a contrarian tag and reason to go against it, and contrarian trades reported as their own group. Defensive instruments follow their own trend only.
3. All other planner readings confirmed.
4. The live mirror may use 1x inverse index funds as stand-ins for dear index puts. Leveraged funds stay prohibited. A dry run comes before enabling.

**Done:**
- Config: `planner.enabled: true`, `regime_start: 2026-12-03`, `brief_mode: off`, and `planner.defensive` (GLD IAU SLV TLT IEF SHY TIP BIL SGOV).
- The brief A/B's final table is in CLAUDE.md. Brief arm: 12 closed, −0.16R, +$212. Control: 43 closed, −0.02R, −$5,110.
- Own trend: above both the 20- and 50-day averages is up, below both is down, otherwise none. Each universe row shows it to the model.
- `planner.Market` carries the regime rules. Contrarian rides on the trigger and the position, and is its own group on the scoreboard and in the replay.
- Prompt: the regime paragraph names the equity sector funds (XLP, XLV, XLU) as governed, since round-4 golden runs treated them as defensive. It also says to check each row's own trend before proposing a pullback.
- Live mirror: `INVERSE_STAND_INS`, `_size_inverse`, translated levels at the fill, and a daily-card row.
- `inverse_proxy_enabled` stays **false** until the human has seen the dry run. Real money, and "before enabling" may mean the human reviews it.
- Inverse dry run: see the CLAUDE.md amendment. Both replayed QQQ puts translated exactly (+0.32R, +2.50R).
- Scan-mode tests pin `planner.enabled: false` in their base config (`tests/test_lab_ai.py CFG`).
- **Golden replay on the item-2 prompt:**

  | Round | Runs passed | Live, with search | Spend |
  |---|---|---|---|
  | 4 | stopped, prompt superseded | | |
  | 5 | 3 of 12 | 3 of 3 | $1.95 |
  | 6 | **7 of 12** | 2 of 3 | $1.93 |

  - Round 5: the model never used the contrarian tag, and GLD pullbacks were proposed where its own trend reads none.
  - Changes before round 6: `contrarian` is required on every trigger; the user prompt lists the OWN TRENDS (up / down) and ends with a "before you answer" regime reminder. Round 6 armed 13 contrarian-tagged triggers.
  - All remaining failures are triggers the engine REFUSES, never armed: untagged longs on days the model calls trend_down/risk_on (my reading: "risk-off/trend-down" means EITHER one, the stricter); one GLD pullback with own trend none; one live run with three ~40% stops (premium-sized?) refused by the stop bound.
  - Shipped on the human's switch ruling, with this reported.
- **Not yet done:** the monthly review's rules list doesn't describe the planner. That's a prompt change with its own golden replay, due before the January review.

### 2026-12-02 (late night) — Planner mode built (OFF); golden 9/12; 20-session replay

**Built** per the human's PLAN AHEAD, STRIKE FAST ruling (CLAUDE.md § AI trader, planner mode). OFF in config; deployed (ec98298) so the code is live but inert.

**Golden replay** (`python -m lab planner-golden --runs 3 --live`): three real sessions replayed with no search, plus the production path with search on today's inputs.

| Round | Runs passed | Live, with search | Spend |
|---|---|---|---|
| 1 | 1 of 12 | | $1.96 |
| 2 | 4 of 12 | 3 of 3 | $1.78 |
| 3 | **9 of 12** | **3 of 3** | $1.82 |

- **Round 1 failures:** the model named or_high/or_low on orb triggers; re-plans re-listed armed triggers; it proposed trend pullbacks under its own range call.
- **Fixes after round 1:** a setup that computes its own level accepts that name and refuses another; a re-listed armed trigger is kept and spends no slot; a different setup on an armed symbol and direction replaces it at a re-plan; the prompt was clarified.
- **The remaining 3 failures in round 3** are all up pullbacks in GLD and TLT, proposed while the model itself calls the market trend_down. The engine refuses each one. This is a reading question for the human: "in the regime's direction" read as the MARKET regime (built; it refuses more) or as the instrument's own trend.

**20-session replay** (`python -m lab planner-replay --sessions 20`, 2026-11-03 to 12-01, no search, $2.50):

*Plan quality:*
- 112 triggers armed and 44 refused at the plan;
- 24 fired and entered, 6 refused at the fire, 0 skipped by anti-chase;
- 43 cancelled at re-plans and 51 expired;
- a trigger armed on all 20 sessions.

*Planner trades:* 21 closed (3 pending), mean −0.01R [95% −0.47, +0.48], total −0.13R, won 10/21, −$210.

| Setup | Trades | Mean R | Total R |
|---|---|---|---|
| orb | 12 | −0.21 | −2.47 |
| vwap_gap | 3 | −0.02 | −0.07 |
| trend_pullback | 4 | +0.52 | +2.09 |
| failed_breakout | 2 | +0.16 | +0.32 |
| catalyst_positioning | 0 | | |

- None was armed: without search the replayed plans have no news.

*By regime call:* range −0.03R (9), trend_down +0.02R (10), trend_up −0.01R (2). The model called trend_down on most sessions from 11-13 to 11-25.

*The current AI trader, same sessions:*
- as traded: 36 trades, mean −0.20R [−0.50, +0.13], −$8,618;
- its taken ideas replayed on the same simulator: 33 trades, −0.21R [−0.66, +0.26].
- Planner minus current: +0.20R [−0.37, +0.77] as traded and +0.21R [−0.47, +0.89] replayed. **Not separable at this n.**

*Caveats:*
- The replay has no news or search, so plans miss catalysts the live planner would see.
- Entries are at the trigger bar's close with no slippage; options are measured on the underlying.
- The universe uses today's asset list.
- 21 trades is too few to say anything per setup.

Files: `~/scratch/planner-replay20/` on the droplet (text with per-session detail, and JSON).

### 2026-12-02 (night) — Live mirror: the peak is corrected too, though the resume left it at 1,176

**The gap:**
- The human's `lab resume live-mirror` (21:33 UTC) found no snapshot and wrote `kill_switch_reset` with the peak unchanged at 1,176.
- The correction built earlier today skips the peak whenever a reset follows the flow, assuming the reset had re-based it. So at 09:30 it would have fixed starting equity (1,050) and left the gate's peak at 1,176.
- The gate would then trip at 12% below 1,176 = 1,034.88, and $976 is below that: an immediate false trip.

**Fixed:** `misbooked_flows` counts a reset only when it set a different peak (`_rebased`). The correction row and its #urgent card now state both switches' trip lines and the highest equity any session start recorded.

**Read-only check on the production ledger (new code):**
- Row 115 ($126, order 6afcc13f) is owed, and no reset qualifies as a re-base.
- Expected at the 12-03 09:30 start, before the gate is built:
  - starting equity 1,176 -> 1,050, so the mirror's switch trips at 924.00;
  - net deposits 1,076 -> 950;
  - peak 1,176 -> 1,050, so the gate's switch trips at 924.00.
- True peak: the 11-10 reset set 1,050.0000, and no session start ever recorded more than 1,050.
- $976 is 7.05% below the peak and $52 above both trip lines.

**Test:** `test_a_reset_that_left_the_peak_at_1176_does_not_shield_it_and_976_is_clear_of_both_switches` replays the real reset row with the account at $976:
- the peak goes 1,176 -> 1,050, and both trip lines are 924.00;
- the gate's drawdown is 7.05% and it does not trip;
- the mirror's own switch does not trip on the next tick;
- the card goes to #urgent and names both trip lines.

### 2026-12-02 (evening) — Position-cap ruling on A and B; R-multiples reported

**Ruling (human, 2026-12-02, later):**
- The 18.75%-of-NAV cap stays the binding limit for stocks; stock risk is not raised to 2%.
- Option risk stays at 2% for now.
- Report R-multiples (P&L ÷ dollars at risk at entry) on the scoreboard, in the monthly review and in the setup and instrument splits.
- Record that options currently carry ~4x the per-trade risk of stocks.

**Measured at the fills (scoreboard run from the copy, 2026-12-02 ~15:40 ET, AI trader closed trades since 10-13):**

| Group | Closed | Net | Mean R | Total R | NAV at risk a trade |
|---|---|---|---|---|---|
| call | 18 | −$2,316 | −0.08 | −1.42 | 1.62% |
| put | 11 | +$729 | +0.12 | +1.27 | 1.65% |
| etf | 15 | +$3,361 | +0.32 | +4.84 | 0.48% |
| stock | 22 | −$6,566 | −0.28 | −6.07 | 0.67% |
| options | 29 | −$1,587 | −0.01 | −0.15 | 1.63% |
| stocks and ETFs | 37 | −$3,205 | −0.03 | −1.22 | 0.59% |
| funds | 19 | +$3,320 | +0.28 | +5.26 | 0.69% |
| single names | 47 | −$8,112 | −0.14 | −6.63 | 1.21% |

- **The ratio is 2.8x at the fills, not 4x.** The ruling's ~4x is the budget reading (2% against ~0.5% under the cap). Options fill below 2% because whole contracts round down; stocks average 0.67% and ETFs 0.48%. Both figures are recorded in CLAUDE.md.
- Per unit of risk, options and stocks-plus-ETFs are level (−0.01R against −0.03R). The dollar gap between them is mostly size.
- The split that differs is funds against single names: +0.28R against −0.14R. Single-name stocks are the weakest group (−0.28R, n 22).

**Built:**
- `lab/rmultiple.py`: risk at entry from the actual entry fills (a stock's shares x (fill − stop); an option's premium). Undefined risk is left unmeasured and counted.
- Scoreboard: an `avg R` column; the PER UNIT OF RISK section; R in the stop-chasing setup, entry and extension groups.
- Friday card: the AI trader's line gives market bets against single names in R, and options against stocks and ETFs in R with the risk ratio. It goes on that line because the card shows only its first five lines; a separate line would have been cut.
- Fund shadow: R as traded, with intervals and the difference.
- Monthly review: R on every trade and group; a risk-at-entry fact; the sizing rule in its rules list. That rules line says "several times" and leaves the measured ratio to the facts, so the prompt never carries a wrong constant.
- The monthly review's prompt changed (facts and rules), so its golden replay was re-run: October and November re-rendered with R (`--facts-only --golden-out`), **2/2 cases, 9/9 runs pass, $0.39**.
  - Every November run leads with stop-outs in R: 21 of 38 trades stopped for −15.88R, against the month's −4.69R.
  - No run proposes more risk per trade or a change to the cap.
  - All three still propose tightening anti-chase to 0.5x ATR (a change to a live rule, not a re-proposal) and a cluster cap (D's shadow already measures it).

### 2026-12-02 — Rulings on the Dec 1 review: the live mirror's false kill switch fixed (defect 1)

**What happened (the ledger, rows 109-122):**
1. 11-17 16:00-16:04 ET: the stop check read XLE's AFTER-HOURS bid (62.90, then 62.80) against its 63.05 stop
   and placed three limit sells. Two were cancelled; the third (6afcc13f) was still working when the
   session loop ended at 16:05.
2. 11-18 09:30: the restart found it filled (2 at 63.00) and wrote `stray_order`, but nothing booked the
   fill. The reconciler saw $126 of unexplained cash, called it a deposit and raised the kill switch's
   starting equity 1,050 -> 1,176 (net flows 950 -> 1,076, peak 1,050 -> 1,176). The XLE position was
   dropped as `position_gone`, its result never recorded.
3. 11-19 13:31: "equity 976.8 at or below 88% of starting equity 1176.00" tripped it. Against the true
   1,050 the account was 7% down. 10 paper entries skipped since. The trip card went to #reports (the
   first-week urgent window had ended) and every daily card said "nothing to do".
- The day's time-weighted return was NOT affected: the flow was booked before the day rolled, and the roll
  clears `flows_today`, so 11-18 was measured from a prior-close baseline that already held the cash.

**Fixed (ruling 2026-12-02, item 1):**
- `_stray` books a fill as a fill: expected cash moved, a `settled` row marked `recovered: stray_order`, the
  position opened or closed by the normal path. A still-open stray is cancelled ONCE and waited out
  (`start` stops short, `gate` stays None, nothing trades) until terminal, so a fill landing after the
  cancel request is booked the same way. `working` now carries the order's `extra` for that.
  `_flows` also waits while the state holds a working order.
- `_correct_flows` at each session start (live only): `misbooked_flows` finds a `cash_flow` row that
  follows a filled stray within 10 minutes with no recovered fill before it. Appended once, never
  rewriting: a `ledger_correction` (corrects cash_flow, recorded 126.00, corrected 0, baselines before and
  after), a recovered `settled` row with the trade's P&L, and an #urgent card. Starting equity and net
  flows move back by the fill's cash; the peak too, unless a human reset re-based it after the flow. The
  kill switch is never reset by it. Checked read-only against the production ledger: exactly one owed,
  row 115 (126.00, order 6afcc13f, 2 XLE). `lab.account.corrected` gives readers the corrected amount.
- No new live order outside regular hours: entries, exits (stops and targets included), path tests and the
  round trip all wait for the calendar's open; settling a working order runs on. My reading of "no live
  stop/target exits outside regular hours": every new order, since any order placed after the close just
  rests to the next open, which is how 6afcc13f happened. An assumed session (calendar unreadable) keeps
  the 16:00 close so exits stay watched.
- The trip card goes to #urgent whatever the week; the daily card is "action needed" with a TRIPPED line
  first for as long as the switch stays tripped. (HALT is unchanged: its card is per event.)
- `lab resume live-mirror` now refuses while the unit runs AND the switch is tripped: the running process
  holds the trip in memory and would write it back (a halt alone may still be lifted live).
- **The human's reset:** after the unit's session ends (16:05 ET) and before the next 09:20 start. The
  correction runs at the next start whichever comes first; with the true 1,050 base, 976 is 7% down and
  clear of the 924 trip line.

**Defects 2-4 and 6 (same ruling):**
- **2. Move since public measured nothing** (56 ideas: bars_failed 20, no_matching_headline 36):
  - The 403: the daily-bars request ended "now" on SIP, which the free plan refuses for its last 15 minutes.
    Daily bars now end at today's start (only past sessions are used: ATR and an off-session release's prior
    close); an in-session minute request on SIP is clamped 16 minutes back.
  - Matching: a headline written before its event (a preview: "Earnings Preview", "Could Swing After
    Earnings", "ahead of", "to report", ...) is never the moment it went public; and the company's own name
    words (the symbol, and with 4+ headlines every word in half of them: "marvell", "technology") no longer
    count toward the 2-word overlap (MRVL matched "HSBC Adjusts Price Target on Marvell Technology").
  - LIVE EFFECT: the anti-chase rule's second measure (move since the catalyst went public, either measure
    counts, ruled 2026-11-16) now works; until today it ran on the prior-close measure alone. Expect more
    `anti_chase` refusals where a catalyst matches.
  - Not solved: a person's name can still carry a false match (NVDA "Jensen Huang ... therapy" for a
    testimony catalyst); a catalyst that has not happened yet has no public moment (logged no match).
- **3. Scoreboard main-book row:** `portfolio_history` always sends `end` (now by default); with `start`
  alone Alpaca's one-month default period cut the series at Oct 30 (-0.04% shown, -1.92% true since Oct 5).
  The Friday weekly's 7-day call benefits too.
- **4. `regime_start` 2026-11-16 -> 2026-11-18** (approved): the scoreboard's "under" line runs from the
  11-17 close; the monthly review splits trades opened from 11-18.
- **6. Monthly review rules list:** `rules_in_force` now names the live day-trader rules (anti-chase with its
  1.0 x ATR and both measures, pullback entries, the confirm step, the setup list, the partial tag) while
  `day_trader.enabled`; the "logged only" move-since-public line shows only while they are off. A prompt
  change: golden replay with a new November case (the real facts, the new list), 2/2 cases pass (October
  3/3, November 2/3; the failing run dropped one proposal citing trade ids, not facts), $0.36. Reading the
  November proposals: runs 1-2 propose CHANGING the anti-chase rule (0.5 x ATR for options or for all),
  which the prompt allows, instead of re-proposing it; run 3 still proposed a call-only "2% since the
  prior close" filter beside it. Better, not airtight.
- **Incident (mine):** a `--facts-only` run overwrote `~/agentic-scratch/reviews/ai-trader-2026-11.txt`,
  the scheduled 12-01 review's saved report. Restored: the diagnosis and proposals verbatim from the
  session's capture of the 17:15 run, the facts re-rendered by the deployed code (F1-F13 checked identical),
  marked RECONSTRUCTED. The Discord card was never affected. Fixed: `--facts-only` now saves to
  `ai-trader-YYYY-MM.facts.txt`.
- **5. Momentum:**
  - The two Modified Dietz figures were one method read a session apart: the lab scoreboard reads the
    sleeve's daily line (`data/momentum/daily.jsonl`), which the momentum prep writes at 18:30 ET. Run at
    17:20 on Dec 1 it showed Nov 30 (-0.07%); the Dec 1 line reads +1.05%, my figure. The Friday weekly
    (17:00 ET) is always a session behind on this row: it now says "through <day>" when it is.
    (`since` is Modified Dietz over the whole period; a chain of the daily lines differs by up to 0.6 pt on a
    rebalance day's large flows. Both are kept as they are.)
  - x_thread was 0.00% because it picks only in January and the sleeve began in October. An empty X thread
    book outside January is now "missing": the prep's backfill gives it this year's January pick (top 2025
    gainer among the top 500, point in time) from the next session, marked `started`; a fresh plan computes
    it the same way when no pick is carried.
- **7. Quiver Congress Buys:** nothing to change. LSYIX, NOKBF and WUXIF (and AVB, EA) are in the 10-30 and
  11-02 books only (1.14% of each, held as cash); the 11-04 exclusion has dropped them from every rebalance
  since 11-09. AVB and EA are INACTIVE at Alpaca with no SIP bars since September (delisted / taken private
  before the disclosures), so the active-asset filter excludes them too. Effect on the shadow's return: a
  few basis points; the early books are left as recorded.

**Improvements A-D (same ruling: test on history, decide on evidence).** Replays: `review_shadows.Simulator`
(one-minute SIP regular-session bars, stop before target, a gap fills at the open, no stop slippage).
- **A. Options, three arms** (scratch `replay_a.py`; 28 closed option trades, 17 calls, 11 puts):
  - Calls: as taken -$1,856 (29% won, worst -$1,836, maxDD -$5,794); as stock at 2% risk with the same
    underlying levels -$2,284 (38%, worst -$2,917 NVDA gap, maxDD -$5,325); premium as the stop -$996 (38%,
    maxDD -$6,516). Stock minus taken -$37 a call [95% -328, +237]; premium-stop minus taken +$44 [-340, +597].
  - The 18.75% NAV cap bound on all 16 stock arms: median 0.75% of NAV at risk, -0.31R vs -0.06R as taken.
    The live proxies' smaller losses were smaller SIZE, not a better instrument.
  - Without a stop, 6 of the 9 replayable stopped trades did worse; the whole gain is IWM 11-24 (+$3,515); ex
    IWM no-stop costs $2,893 more and widens maxDD -$5.5k -> -$7.3k. The option stop-outs were real failures.
  - Puts: as taken +$729 (11); no stock form in a cash account (short stock +$5,708: measurement only).
- **B. Stop width** (scratch `replay_b.py`; 141 ideas, 122 scored): as proposed (median 0.98 ATR) +$2,617;
  1.0x ATR -$12,453; 1.5x +$641; 2.0x +$1,843; 2.5x -$121. The model's own stops beat a fixed 1.0x by $124 an
  idea [+56, +198]; no width beats the model's own (1.5x -$16, 2.0x -$6, 2.5x -$22 an idea, all noise). Mean R
  ~0 in every arm. **The 18.75% cap binds on 100% of proposed stock stops** (any stop under 10.67%): a stock
  trade risks about 18.75% x its stop (~0.5% of NAV at 2.5%), not the ruled 2%; options spend the full 2%.
- **C. Fund focus** (`python -m lab fund-shadow`, built): as traded, funds 19 closed +$3,320 (9 won, +3.1% on
  cost [-11.3, +23.6]) vs single names 46 closed -$7,652 (13 won, -1.4% [-19.5, +18.7]); difference +4.5%
  [-21.8, +31.2]. Ideas replayed: funds mean R +0.12 [-0.38, +0.66] (n 27) vs single names -0.05 [-0.32,
  +0.21] (n 95), difference +0.17 [-0.39, +0.77]. Funds look better and nothing is significant. The fund book
  started today (3 fund ideas, pending); graded after the 2026-12-30 close (session 20).
- **D. Cluster control** (logged shadow, built). On history (scratch `cluster_hist.py`, open positions
  reconstructed without waiting pullbacks): one_per_scan would have refused 13 entries that earned +$1,775
  (5 won; +5.7% [-25.8, +43.5]); sector_after_stop 2 entries that lost $1,440 (C 10-13, NVDA 11-12); either
  rule +$335 net. No case for a live rule yet.

### 2026-11-17 — Pullback round trip PASSED; the day-trader rules switched ON from the 2026-11-18 session

- **Reset (human, 2026-11-16 19:32 ET):** `kill_switch_reset` row: was tripped, previous peak 111,667.21,
  new peak 97,947.29 (the 2026-11-16 16:00 ET snapshot); the 12% switch trips at about 86,193.62.
- **Round trip:** scheduled as the droplet check `ai-trader-pullback-roundtrip` at 10:15 ET (between
  the 09:45 and 10:45 scans); exit 0, card delivered to #reports over Discord.
  - A: a resting limit at 715.31 expired unfilled after a minute; the broker shows it cancelled, 0 filled.
  - B: a limit at the ask filled 1 SPY at 736.92; stop 729.55 (1%) and target 751.66 (2%) from the fill;
    sold at 737.02.
  - C: the call trigger fired and bought 1 SPY261118C00736000 at 5.29; stop 729.70 and target 751.82 on
    the underlying, from its price at the trigger; sold at 5.21.
  - Flat in SPY after it, no fault; the production ledger shows only snapshots across the test.
- **Switch-on (reviewed commit):** `lab.yaml ai_trader.day_trader.enabled: true`. The other lab tests now
  pin the off state as their base (`tests/test_lab_ai.py` CFG), and a test asserts the shipped config is
  on at the ruled bounds. The AI trader loads its config at the 09:20 ET start, so Tuesday ran under the
  old rules and the rules run from Wednesday 2026-11-18 (the human's choice; no mid-session restart).
- **Scheduled checks post to Discord, never email (human, 2026-11-16):** the runner always used the
  alerter's Discord cards (#reports on pass, #urgent on failure); only its wording said email (fixed,
  31af86b). Confirmed by a self-test check at 20:07 ET (delivered, discord, #reports). Open: the Nov 6
  `momentum-step2` check passed but left no alert-ledger row; asked the human whether its card arrived.

### 2026-11-16 (evening) — Before the AI trader reset: resume re-bases the peak; partial extension tagged; regime partition

Human ruling, later the same day:
1. **`lab resume` already re-based the high-water mark** to the last snapshot equity (here 97,947.29, the 16:00 snapshot), and the gate takes max(that, NAV). So the 12% switch measures from 97,947.29 and trips at about 86,193.
   - Improved: the reset row now records the previous peak (111,667.21), the new one and its basis (the dated snapshot), through `lab.account.reset_kill_switch`.
   - `resume` refuses while the account's unit is running, because its in-memory tripped state would be written back at the next tick (the live mirror is excepted).
   - Test: after the reset, 97,000 is clear and 86,000 trips.
2. **Readings: all confirmed.**
3. **Partial extension:** a 0.5x-1x ATR move at entry is tagged `partial` (`context.extension`, `move_in_atr`). It is a tag, not a rule; the threshold is unchanged.
   - Grouped in the Friday setup report and the monthly review.
   - The dry run reads CSCO 0.85x, AMAT 0.80x, CBRS 0.64x and LUNR 0.95x as partial. The 0.5x floor is my reading.
4. **Regime partition from 2026-11-16** (`day_trader.regime_start`):
   - the scoreboard's AI trader is shown before and under it;
   - the monthly review splits trades by opening date in November and adds a "Day-trader rules" section.

### 2026-11-16 — STOP CHASING, TRADE LIKE A DAY TRADER (built, OFF); the AI trader's kill switch tripped at the open

**The AI trader's 12% kill switch tripped at 09:30:01 ET** (NAV 97,830 against a high-water mark of 111,667: 12.4%; Friday's close was 98,584, 11.7%). No pass ran today. Exits kept running: STLD stopped out at 15:39.
- Bug: the trip's card read `trader.gate` before `rebuild_gate` had assigned it, raised, and the KILL-SWITCH CARD WAS NEVER SENT (a "tick failed" crash card went instead).
- Fixed: the gate is assigned before the card; a failing card is a fault, never a lost tick (test added).
- Resetting is the human's (`python -m lab resume ai-trader --ack ...`).

**The ruling, built and OFF** (`lab.yaml ai_trader.day_trader.enabled: false`; CLAUDE.md § 2b "STOP CHASING"):
- `lab/intraday.py`: context and pullback level.
- `ai_trader`: the anti-chase routes, the confirm step, resting limits and triggers, the gate re-reservation.
- `ai_prompts`: the redirect, the setup list, the confirm prompt.
- `lab golden --day-trader`; `lab roundtrip --pullback`; `lab day-trader-dryrun`.
- The chase shadow in `review_shadows`, on the Friday scoreboard.

Readings taken (Constraint #6, for the human to confirm):
1. Either measure (since the prior close, or since the catalyst) passing 1x ATR makes an idea extended.
2. A move that cannot be measured refuses the entry.
3. A pullback level at or through the price is refused, not entered at the market.
4. The context is shown in a confirm step after the proposals (the search phase has no hook for a client-side tool); a failed step enters nothing.
5. A waiting pullback holds a slot, its sector and theme, counts as traded today, has its cash reserved and counted as deployed, and ends on the kill switch, a halt, its stop level or its cutoff.
6. Today's bars are IEX (VWAP, opening range, relative volume IEX against IEX).
7. The setup list adds news_reaction and other; a missing setup is refused.

Golden (`python -m lab golden ai-trader --day-trader`, production path):
- 5/5 proposal cases, every idea naming a setup (scheduled_catalyst 4, trend_pullback 2), $0.75.
- Confirm step 7/7 cases (the real ideas of Nov 12-13 with their computed contexts), 21/21 runs clean, the same decision in every run, $0.16.

Dry run (`lab day-trader-dryrun`; no ideas on Nov 16 because of the kill switch, so Nov 12 and 13). Returns are on the underlying in the idea's direction, from regular-session bars:
- Of 11 ideas, 2 were refused outright (MOD +31%, already under VWAP; the NVDA put, already back above VWAP).
- 2 became pullback limits (TRMK at 47.81, FIGR at 26.19). Neither filled; their chases ran -2.51% and -5.01%.
- The confirm step dropped SOXS (chase -3.51%), LUNR (-8.00%), FIGR, LLY (-0.03%) and XLE (-1.46%).
- It kept CSCO put (+4.08%), CBRS (-3.29%), AMAT put (+2.64%) and TRMK.
- Two days are an illustration, not a finding.

Found in passing: the review-shadows simulator walked extended-hours minute bars, so a multi-day replay could stop on a pre-market print. It now uses regular-session bars only; this matters for the Nov 27 10-session read.

### 2026-11-13 (evening) — Readings confirmed; hypotheses from refusals; live ledger time stamps

Human ruling, later the same day:
1. **The five readings are confirmed as chosen:**
   - unfilled and unplaced ideas are refusal cases;
   - one case per name, day and direction;
   - strict-shadow trades stay trade cases;
   - "no contract" covers the 7-DTE refusals;
   - the scorecard is the AI trader's only.
2. **Hypotheses from refusal patterns (approved).** `learning/hypotheses.py` `ACTIONS` covers `refusal` both ways: "take ideas matching this" (refused ideas beat SPY) and "keep refusing ideas matching this" (they lagged SPY). Code picks the action by the sign (`rule_for`). The keep-refusing shadow scores the refusal's own value.
   - The prompt gained the refusal line and "never its opposite".
   - The first golden caught a real inversion. "refused ... ideas where instrument option" under keep refusing was written "not an option" in 2 runs of 3, and in 3 of 3 under the first noun ("ideas not traded").
   - A probe at 4 runs each: the bare label inverted 4 of 4; "instrument is option", "= option" and "[instrument: option]" inverted 0 of 4.
   - Fix: every candidate's tags now read "tag is value", for all kinds. The refusal noun carries no negation ("refused or unfilled ideas").
   - The golden runner now also fails a refusal rule worded in the opposite direction, and any rule containing a case's `banned_words`.
   - Final golden: `learn-hypotheses-golden --runs 5`: 6/6 cases, 30/30 runs, $0.066.
3. **Live mirror ledger time stamps.**
   - Cause: `_path_passed(..., at=<fill price>)`, and every path-test row splatted its state record, whose `at` was the start time, while `Ledger.append` let fields override its own stamp.
   - Rows affected, found by scanning every lab ledger: live-mirror rows 32 (T1) and 36 (T4) hold the start time; rows 44 (T2, 12.210100) and 49 (T3, 757.332400) hold the fill price. The ladder and AI trader ledgers have no unparseable stamp.
   - Fix: `Ledger.append` refuses `at` from a caller. Path-test rows carry `started_at` and `price`.
   - Old rows: the mirror appends a `ledger_correction` per row at its next session start (idempotent). `lab.account.corrected` gives readers the write time, with `at_recorded` kept. Nothing is rewritten.
4. **Monthly review unit installed by the human.** Its timer fires on weekdays at 17:15 ET. `--scheduled` exits unless today is one of its month's first five sessions; checked by hand on the droplet: "2026-11-13 is not one of its month's first sessions; nothing to do". Nov 16 is a no-op; Dec 1 runs the November review and writes the marker. Dec 2-7 act only if Dec 1's run did not complete.

### 2026-11-13 (afternoon) — LEARNING ACCELERATION: monthly AI trader review, ideas not traded journaled, intelligence scorecard

Ruling recorded in CLAUDE.md § Learning Loop ("LEARNING ACCELERATION"). Constraint #6 holds throughout: measured record only, never a P&L target in a prompt.

**1. Monthly deep review** (`lab/monthly_review.py`, `python -m lab monthly-review [--month YYYY-MM] [--post] [--facts-only] [--scheduled]`).
- CODE computes the numbered facts: every trade; timing; clusters; refusals by reason (`refusal_kind`); the review shadows scored; the live mirror; the A/B arms; the learning grades and post-mortems.
- The model (sonnet-4-6, one forced-tool call) writes the diagnosis and 1-5 ranked proposals. Each cites fact ids (else dropped) and names a shadow test.
- The model sees no dollars and no account value. Dollars appear only in the human report, rendered after the call.
- Red card in #reports while it carries proposals; nothing auto-applies.
- Unit `agentic-ai-review.{service,timer}`: weekdays 17:15 ET; acts in a month's first five sessions, once (a marker under `~/agentic-scratch/reviews/`). The human installs it with sudo; the first real run is Tue Dec 1 for November.
- October facts-only on real data: 25 round trips, 11 won, mean -6.4% on cost, -6.1 points a trade vs SPY.
  - Calls 5 (mean -16.8%), the one put -98.4% (BAC), ETFs 9 (+2.8%), stocks 10 (-0.4%).
  - 14 trades entered after a 2%+ move in their favour: mean -9.8%.
  - Refusals: 13 no option contract, 9 sleeve allocation (gate), 2 premium budget, 1 daily deployment.
- Golden (`python -m lab review-golden`, October's real facts, 3 runs): PASS 3/3, 5 proposals each, none dropped, $0.17. Weak spots seen: one run re-proposed the 7-DTE minimum already in force, one misread the pre-A/B trades ("none") as a third arm. The human rules on each, so these cost nothing live.
- Ledger quirk found: a live-mirror `path_test` row's `at` holds a price (12.2101), clobbering its timestamp. The review skips unparseable stamps; the ledger write is unchanged (a later fix).

**2. Ideas not traded, journaled** (`orchestrator/learning_feed.py`).
- `ai_trader_idea_grades` grades every proposed idea at its stated horizon: from the engine's proposal price (SPY at the same minute, from SIP minute bars) to the close of the horizon's last session. Fates: taken, unfilled, refused, unplaced.
- `ai_trader_refusal_cases`: kind `refusal`, one per name, day and direction, none when taken that day.
- The writer's prompt names the kind. Golden `learn-golden` with two real refusal cases added (NOC, refused by the gate, then +6.3 points: WRONG; ENTG, refused for no chain, then -13.4: RIGHT): 11/11 cases, 33/33 runs, $0.14.
- Backfill since Oct 13: 100 ideas, 33 refusal cases. An early read, not a finding: the 9 ideas the sleeve-allocation gate refused mostly beat SPY.
- `data/learning/idea_grades.jsonl` is rewritten by each evening learning run.
- Not done: hypotheses from refusal patterns (`hypotheses.ACTION` has no refusal rule). It is a hypothesis-prompt change for a later ruling.

**3. Intelligence scorecard** (`learning/scorecard.py`) opens the Friday learning card: calibration, process, selection, timing, one line each with its trend by month.
- One idea per name, day and direction.
- Missing grades are a yellow card.

Tests: `tests/test_learning_ideas.py`, `tests/test_lab_monthly_review.py`. Full suite green.

### 2026-11-12 (night) — readings on the review build: the cap counts placed ideas only, "other" exempt by theme, the shadows scored

**Readings (human ruling 2026-11-12, later), recorded in CLAUDE.md § 2b items 2, 5 and 8:**
1. **Concentration cap:** "already proposed" counts only earlier ideas in the pass whose entry order was placed. A refused idea never blocks a later one.
   - "Placed" includes an entry that reached the broker and did not fill (my reading, the fewer-trades side).
   - The stricter reading I first built (every earlier idea counts) is now a logged shadow, `concentration_strict_shadow`: each idea it would have refused, with the position's pid.
2. **Theme "other":** exempt from the theme check (`concentration.exempt_themes`); its sector still collides.
   - The Friday scoreboard adds THEME TAGS: ideas by tag since tagging began, the share tagged "other", the names behind it.
   - It flags over 20% from 20 tagged ideas (the 20 is mine); over that, additions to the 18 themes are proposed.
   - The prompt is unchanged: it still says "one bet per theme" without the exemptions. No golden replay was needed, and the model is not told how to escape the cap.
3. One option per scan: kept.
4. Put stops, the ex-dividend baseline and the wide-quote cards: approved as built.
5. **Shadow scorers built:** `python -m lab review-shadows` (`lab/review_shadows.py`, read-only). It refuses to run when the ledger file is missing, rather than print an empty report.
   - **One simulator:** replays an idea on one-minute SIP bars from the minute after entry.
     - Inside a bar, the stop is checked before the target. A stop gap fills at the open; a target fills at its level.
     - With neither hit, the position is out at 15:50 of the horizon's last session.
     - Stop slippage is not charged; it is the same for every group.
   - **Run over last week's real positions,** it matched every completed exit except COP: it holds COP to its horizon, while the real position was stopped (possibly a wide-quote stop of the kind ruling 1 removes; not checked).
   - Empty until tomorrow's session logs rows.

Tests: `tests/test_lab_review_shadows.py` (12), plus the updated concentration tests in `tests/test_lab_ai_review.py`. Full suite green.

**Correction, same night (human, 2026-11-12):** the shadow window's end was miscounted. I had Nov 27 as the holiday. Thanksgiving is Thu Nov 26 (closed), and Fri Nov 27 is a 13:00 early close.
- The 10th session from Nov 13 is therefore Fri Nov 27: Nov 13, 16-20, 23-25, 27.
- Changed to match:
  - `exit_shadow_until` 2026-11-26 → 2026-11-27 (the 11-12 evening entry's "through 2026-11-26" is superseded);
  - the review-shadows header now reads the date from that config value;
  - CLAUDE.md § 2b items 1 and 8;
  - a test that counts the 10 sessions on a calendar with the closure and the early close.
- **Confirmed by the human:** an entry placed but not filled counts as placed for the concentration cap.
- **The read:** persistent droplet check `ai-trader-review-shadows`, 2026-11-27 14:00 ET (an hour after the early close; SIP's 15-minute delay has passed), running `python -m lab review-shadows`.
  - The result is a card to Discord #reports, with the full output attached; a failure is a red card to #urgent. Email does not send from the droplet.
  - The check card now names what it checked.

### 2026-11-12 (evening) — AI trader review (Nov 4-12) and its rulings, built

**The review (report only, read-only scripts in `~/scratch/review/` on the droplet):** paper AI trader -4.65% vs SPY +0.37% over 11-03 close to 11-12 close; 17 closed new entries, 3 won (18%), average win $2,421, average loss $746, net -$3,180 (with carry-ins -$1,382). Live mirror down about 6.9% ($1,050 -> about $977), its trades only on 11-11/12.
- **Concentration:** the 11-11 12:00 pass bought NVDA, TER and GLW calls (2, 9 and 2 DTE) on one AI-chip theme into the running NVDA CEO story; the 11-12 open stopped all three for -$4,622, about 95% of the week's NAV drop.
- **Late:** all 20 dated catalysts were released outside market hours; median 5.3% of the move gone at the open, 6.5% at entry; the fixed schedule cost 15 min each, later scans a median 135 min (+1.7 points); after entry a median -0.97 points vs SPY by the close (12 of 20 negative, p 0.25).
- **Phantom exits (defect):** 9 of 17 stop/target exits fired on a wide IEX quote's mid at a level the SIP tape never traded (CPAY 430.62 x 461.36, TRMK 47.88 x 54.78, OSCR, FIGR, COP, TTWO, GLD, TAN, SHOP); about net zero in dollars that week, but the stop rule was unmeasurable and three live copies closed on them. 5 of 20 anchors sat more than 1.5% off the fill (LUNR: an "8%" stop 14% away).
- **Variance:** P(3 or fewer wins of 17 at a 37% rate) = 0.076. Since start the trader is +1.05% vs SPY -2.68%; single-name picks -$2,754 (29% win), fund and market bets +$4,195.
- **Live loss limit:** measured from the 09:30 read ($1,028.44), already into the gap; from the prior close ($1,037.60) TRMK and FIGR (-$5.75) would have been blocked by about $0.41.
- **Learning loop:** "long after a gap-up" at n = 9 (median -1.48 vs SPY, 2 of 9 beat it), not yet 20; no hypotheses, no playbook. A/B flag: brief arm 0.72 vs control 1.25 ideas a pass.

**Rulings (human, 2026-11-12) and what was built** (CLAUDE.md § 2b "AI trader review rulings" and § Live Mirror):
1. Quote rule for stops, targets and levels: `QuoteReader` moved to `execution/quotes.py` (the lab may not import the orchestrator; `orchestrator/quotes.py` re-exports it, the main book's engines untouched) with a full `Reading` (bid, ask, value, trigger, last, wide). `lab.ai_trader.price_exit`: a long's stop on the trigger (tight bid, else last trade); everything else on the tight mid, else the last trade; nothing on a wide quote's mid. Levels from the tight mid, else the last trade (`anchor_source` on the plan); neither: the entry is refused. The live trader reads ONE quote for its orders (`prices.sides`, before two reads that could pair different quotes). `exit_shadow` rows through 2026-11-26.
2. One bet per sector or theme, at most one new option per scan (live rule): the model tags each idea with a `theme` from `lab.yaml ai_trader.concentration.themes` (18 names incl. `other`; the tool requires it, the engine refuses a missing or unlisted one); the sector is the gate's `SectorMap`. Every earlier idea in the pass counts, taken or refused (my stricter reading, flagged). Refusals log `code: concentration` and the levels the idea would have had. Held positions show their theme in the prompt.
3. `dte.days` [2, 14] -> [7, 14] (weeks was [7, 45]); `AiOptionsConfig` refuses under 7 for days/weeks; the system prompt states it. `expiry_counterfactual` rows: the old window's contract at entry, then marked at our exit or its own expiry close.
4. `lab/catalyst_clock.py` (logged only): Alpaca news (96 h lookback, 2+ shared significant words, no match = no time), the minute bar for an in-session release else the prior close, move in the idea's direction, ATR(14) from prior sessions, `would_skip` at > 1 x ATR. Runs after the scan's entries; failures are rows plus a data card.
5. Live mirror: `day_start_equity` = cash + holdings at the prior close (split-adjusted previous close dated the prior session, else its last regular trade, else the current price with a yellow card and a `day_start_fallback` row); `day_start_basis` on the state and the `session_start` row; the loss-limit card names the prior close.
6. Wider stops deferred until item 1 has run 10 sessions. 7. A/B to 60 sessions; the Friday scoreboard already reports the arms' idea rates.

Tests: `tests/test_lab_ai_review.py` (17), `tests/test_lab_catalyst_clock.py` (6), three live-baseline tests in `tests/test_live_mirror.py`; existing fixtures carry a theme.

Golden replay on the change (production request path, scratch copy with `PYTHONPATH=src`, module path printed): without the brief 5/5 ($0.75), with it 5/5 ($0.83). Every idea carried a listed theme. The engine refused AMAT behind CRWV (both ai_semis) and five second options in a scan (XLE, GLD, MSTR, AMAT, RGLD): the option limit binds often, because most ideas are options.

### 2026-11-11 (afternoon, later) — the 10:30 ET error card: one dropped X connection; the X fetcher now retries it once

- The card: main book, #urgent, "source unusual_whales failed to fetch: RemoteProtocolError: Server disconnected without sending a response" (run log 15:30:09 UTC). The X API closed the connection on one recent-search poll. Once only; the next poll (15:33:46 UTC) read the account normally (1 post, forward_call). since_id never moved on the failure, so no post was missed.
- Not the live mirror, the paper AI trader or momentum: the main book's Class 1 X scanner only. Nothing to do with the order key, OAuth or exit pricing (those are Robinhood paths; this was X).
- Live account read-only at 14:13 ET: cash account, active, cash 562.24 (settled 314.86, unsettled 247.38), total 1,043.14, approvals off; NVDA 1, TER 0.68164, GLW 1, matching the mirror's positions and their stops (167.77, 253.03, 117.93); no open equity or option orders, no option positions; mirror state written each tick, queue empty, no unwatched holding, no HALT, no mirror errors today. No halt was needed.
- History: X fetch failures before today only in the 2026-10-19 network outage (ConnectError/ConnectTimeout).
- Fix: `XRecentSearchFetcher._get` retries an `httpx.TransportError` once after the 2 s pause, as it already did a 5xx; a second failure still fails the poll and cards. Two tests (a drop then a read from the same since_id; two drops fail). A dropped request that X billed would bill those few posts again on the retry; accepted.

### 2026-11-11 (afternoon) — exit pricing checked; the T2 above-market hook scoped to path-t2 (human request)

- The human asked why T2's first stop sell went at 12.47 against a bid near 12.21. Cause: the T2 test's own hook (ask × 1.02), which the 2026-11-10 ruling needed so the cancel and the re-price would both run. It is not the exit logic.
- Every real exit (stop, target, paper close, intraday close, past-horizon backstop; stocks, proxies and native options) reads a fresh quote in the sending tick. Whole shares go as a limit at the bid rounded down to the cent; a fraction, or a whole lot with no bid, goes as a market sell floored at 95% of the bid (or of the last trade). An option goes as a limit at the contract's bid rounded down to its tick; with no bid it is carded and retried each tick, never sold blind.
- Hardening: the hook required only the `path_reprice` flag, which `_path_after_fill` sets for T2 alone. It now also requires `pid == "path-t2"`, so a flag on any real position is ignored and that exit goes at the bid.
- 12 tests: each exit path with the bid moved just before the sending tick (five stock reasons, a fraction, five option reasons) and the flag on a real position.

### 2026-11-11 — LIVE PATH TESTS T1-T4 PASSED; option round trip PASSED; first live stock and proxy orders filled

- Path tests (09:31-09:34 ET), all passed, no HALT:
  - T1: 1 F limit buy at 6.10 (half the bid), confirmed open, found by the `eq:` lookup, cancelled, nothing filled.
  - T4: 1 SPY 2026-11-12 768 call limit buy at 0.01, found by the `opt:` lookup, cancelled.
  - T2: 1 F bought at 12.23 (limit 12.27); the stop exit first priced above the market at 12.47, not filled, cancelled, re-priced at the bid 12.21, filled 12.2101. Cost $0.02.
  - T3: 0.05 SPY fractional market buy (reserve bound 795.61) filled 757.70; target exit as a fractional market sell filled 757.33. Cost about $0.02.
  - Record defect: the `path_test` result rows for T2 and T3 carry the fill price in the `at` field (12.2101, 757.3324) instead of a timestamp; `done_at` is right. The tests do not run again; noted, not fixed.
- Option round trip (09:45 ET, attempt 1, after the operator retry): SPY 2026-11-12 767 call bought 0.16 (bid 0.15 / ask 0.16, OI 1,315), sold at the bid 0.13 a second later in the paper close path. Net -$3.00, no fees. PASSED: native option copies are now allowed.
- **Option price unit settled:** Robinhood reads `price` per SHARE: price 0.16 came back as premium 16.00 for one contract (0.13 -> 13.00; T4 0.01 -> 1.00). What we send is right.
- First live stock order under the new UUID key: CPAY 0.401402 fractional market buy at 09:46 ET, filled 460.735; out at 09:49 on the paper AI trader's stop, filled 459.2701 (-$0.59).
- First live proxies (12:01-12:02 ET), all filled: NVDA 1 share limit 176.72 (stop 167.77, expiry 2026-11-13); TER 0.68164 fractional at 271.37 (stop 253.03, 2026-11-20); GLW 1 share at 122.35 (stop 117.93, 2026-11-13). About $484 deployed of $1,050.

### 2026-11-10 (after the close) — Robinhood OAuth refresh PASSED through the production TokenStore

- First refresh ever run by the production code (`execution.robinhood.TokenStore.access_token`; the Aug 27 one used `ops/rh_refresh_check.py`). Run by hand with the live unit stopped (after 16:05 ET), the margin forced so it refreshed at once.
- The refresh token and access token both rotated; the new pair was stored atomically before use (file mode 0600); expiry moved 2026-11-12 10:22 ET to 2026-11-13 10:36 ET; an authenticated read with the new token returned the cash account, cash 1050. Hashes only were printed.
- The next production refresh: the first live-mirror call after 2026-11-12 10:36 ET (24 h margin), inside that session. A refused refresh halts entries with one red card (tests, 2026-11-10).

### 2026-11-10 (night, later) — schedule_check.sh --remove fails on no match (human ruling)

- `--remove check-deploy-b5735af` printed "removed check-check-deploy-b5735af" and removed nothing: the script adds the prefix itself and never checked that anything existed. It now takes the bare name or `check-NAME`, exits 1 with "no check named ... is installed; nothing removed" when neither has a timer, service or script, and refuses an ambiguous name (both `check-check-x` and `check-x` installed). Tests run the script in a fake HOME with a stub systemctl.
- The two spent one-off checks (`check-deploy-b5735af`, Oct 14; `check-momentum-step2`, Nov 6) were removed on the human's word. Swap: 2 GiB `/swapfile`, in `/etc/fstab`, added by the human.

### 2026-11-10 (night) — learning cache guarded; a missing momentum plan cards any day (human ruling)

- `learning_run` resolves its cache through `datasafety.resolve_cache_dir(..., "learning")`: the momentum prep unit's evening run marks `~/agentic-cache/learning` at its next run (18:30 ET); a hand run uses `~/agentic-scratch/cache/learning`. That cache is never pruned; the risk was a hand run writing into it.
- `MomentumSleeve._current_plan`: the `today.day <= 7` limit is gone. Any session day in the trade window, with the month not done and the sleeve able to act, notes "MOMENTUM has no usable plan for <month> (<file> missing|refused); nothing traded" once a day. The session observer cards it red on #urgent (`cards.momentum_no_plan_card`, key carries the day). A refused plan still gets its own "plan was refused" card once per file version; the no-plan card is the daily reminder after it.
- Tests: any-day note once a day, the observer's card, the card sample, and a source check that both caches resolve through the guard. Status checks the same evening: swap still 0B (`free -h`); no failed system or user units; path tests pending in the live mirror's state (`path_tests` unset), the option round-trip retry marker in place.

### 2026-11-10 (late afternoon) — sweep rulings applied (items 1, 3, 4, 5; item 2 on a branch)

- **1 Live path tests T1–T4:** built as a one-time sequence in the live mirror (`path_tests_enabled: true`). They run from 09:31 ET at the 2026-11-11 session, before the 09:45 scan and the option round trip: T1, T4, T2, T3 (CLAUDE.md § Live Mirror, step d).
  - A failure writes HALT and sends a red card; exits keep running.
  - Read-only picks on the real account: F 12.24 × 12.25 → T1 limit 6.12; T4 SPY 757 call 0.16 × 0.17 (tick 0.01); T2 about $12.25; T3 0.05 SPY about $37.
  - T2 and T3 tie up about $50 of sale proceeds until T+1. Tested with a resting-order fake, including the cancel and re-price, a failure and the queue wait.
- **3:** the withdrawal card no longer carries the dividend sentence.
- **4:** `orchestrator.log` is a `RotatingFileHandler` (50 MB × 5; the existing 199 MB file rolls to `.1` at the first write). httpx is set to WARNING in the orchestrator and lab entry points. The two stale Oct 15 checks are removed and reset. The human is adding the swapfile.
- **5:** `agentic-contracts.{service,timer}` removed (retired; the morning fetch covers contract awards).
- **2 (month-end):** implemented by a parallel worker on branch `momentum-monthend-fixes`, merged after review (below, if appended).

### 2026-11-10 (evening) — momentum month-end fixes (human ruling, sweep item 2; before Nov 30)

- **Cache marker:** `datasafety.resolve_cache_dir`. The prep unit marks `~/agentic-cache/momentum` on first use (unowned: the main book's units). A hand run uses `~/agentic-scratch/cache/momentum`, and a prune of production's folder is refused by the guard. No operator step: the unit's next run writes the marker.
- **Finnhub:** a missing key or a 401/403 sets `Finnhub.refused`; no further call is made, and the plan goes on.
  - The companies that needed the fallback (no current SEC count) are unranked: one yellow card, a plan problem line, and `fallback_refused` / `fallback_excluded` in the stats.
  - "Fresh" is the existing 18-month SEC rule (`FILER_WINDOW_DAYS` 548). Nothing new is defined.
- **One sell per departing name:** `_Working.lot_ids` and `MomentumSleeve._relieve_fifo`.
  - Each lot gets its own exit record (same broker order id), its FIFO share as a fill, and its outcome when flat. A lot a partial fill did not reach gets `record_unfilled_order` against the order.
  - `recovery._recover_shared_exit` asks once and allocates FIFO by each trail's open quantity. Pending settlement shows the order once.
  - SN's 22 lots would now be one sell.
- **Sector re-check:** `load_plan` refuses a plan with any sector over `max_sector_exposure` (30%, with 1e-6 float slack like the weights check). Blank labels are grouped together (the stricter reading).
  - A refused plan is now a MECH note, which the session observer cards red (`cards.momentum_plan_rejected_card`); it had been a log line only.
  - Not changed, noted: "MOMENTUM has no usable plan" (days 1-7) is still a run-log note without a card.

### 2026-11-10 (afternoon) — SWEEP of untested paths (items 1-7)

- **1 Live order paths:** the matrix is in the reply to the human. Never run live:
  - the whole-share limit buy and sell;
  - both cancels;
  - the option place and sell (the review ran today and was refused only on its ref_id);
  - the equity and option lookups after a failed place;
  - any exit.

  Payloads are validated against the server's schemas. Open question: the option `price` is "per contract for one leg" in the schema, while its example is "1.50"; we send the quoted per-share price. Tiny live tests are proposed and wait for approval.
- **2 OAuth:** the production `TokenStore` refresh had never run; the Aug 27 PASS was `ops/rh_refresh_check.py`, the same request. The current grant expires 2026-11-12 10:22 ET, so the first production refresh would have come mid-session on Nov 11 from 10:22 ET. It is tested tonight with the unit stopped (result below, if appended).
  - Built: a refused refresh is `RobinhoodAuthLost`. It writes HALT and sends one red card naming what is held, and passes through the adapter, never as a broker refusal.
  - A 5xx or a timeout on the refresh is transient.
  - An order tool whose refresh fails is "not sent".
- **3 Calendar:** `execution/market_calendar.py` (Alpaca `/v2/calendar`).
  - Configured times are offsets from the day's close, used by the AI trader, the live mirror, the main book's session and quote-gap window, and momentum's `trade_before`.
  - A holiday is no session. An intraday position from an earlier session closes at the first tick.
  - An unreadable calendar is a yellow card and assumes a 13:00 close for cutoffs, while sessions keep the regular day.
  - Not changed: the AI trader's prompt (it says 16:00).
  - LOW, left as findings: overreaction and earnings treat weekdays as sessions; judged-option T-1 is on calendar days.
- **4 DST:** every timer is in America/New_York and fired at the right ET time across Nov 1; there are no UTC offsets in code.
- **5 Month-end:** the Nov 30 18:30 ET run builds `plan-2026-12` (Dec 1 07:30 is the retry).
  - The dry run reproduced November's plan exactly. The Finnhub fallback raised its yellow card. The Dec 1 rebalance held T+1 and the 90% carry.
  - Fixed: a shortlist that was not written or built now raises a yellow card (it only logged).
  - Open: the `~/agentic-cache/momentum` pruning has no production marker; a Finnhub 401/403 aborts the month; one sell order per lot; `load_plan` does not re-check the sector cap.
  - **Incident:** the fork's dry run shared the main paper data key and drew 429s on production quotes for about 2 s at 12:49 ET. No card, no order affected.
- **6 Safety switches (simulated):** the daily loss limit (yellow), the kill switch (red; exits still ran), an untracked holding (red, entries blocked), and a deposit and a withdrawal (baselines moved) all carded correctly. Cosmetic: the withdrawal card repeats the dividend sentence.
- **7 Housekeeping:**
  - Disk at 38%. Backups nightly at about 17 MB (off-box: the DigitalOcean panel, the human's check). No unit failures in 7 days.
  - Open: `orchestrator.log` 199 MB with no rotation (about 3 MB/day); the journal is noisy with httpx INFO lines (about 45k/day); no swap on 961 MB of RAM; `agentic-contracts.timer` is not installed; two stale failed user checks from 10-15.

### 2026-11-10 (later) — halt lifted by the human; option round trip retry

- The human lifted the halt at 12:12 ET (`kill_switch_reset`, ack Owen). The running unit keeps the old code until 16:05 ET, so an entry before then is refused with the same 400; nothing reaches the account.
- **Retry:** asked for by the human. The running unit saves its own state, so an edit to `state.json` would be overwritten. A marker (`RETRY_OPTION_ROUND_TRIP`, written by the operator command `python -m lab retry-option-round-trip --reason ...`) is consumed at the next session start. A round trip not yet passed starts over with its 3 attempts; one still held or working is left to finish. Written for the 2026-11-11 session (09:45 ET window). Tested.

### 2026-11-10 — LIVE MIRROR: every live order refused (ref_id must be a UUID); HALTED, fixed

- **What failed:** every live order today was refused at validation with a 400: `ref_id must be a UUID (got "mirror-…")`. That was the option round trip (3 attempts, 09:45 ET, SPY261111C00762000 at 0.18–0.20, then "failed") and the TTWO call proxy and STLD stock copies at 10:46 ET. Six cards in total.
  - **Root cause:** the mirror sent its own readable reference as Robinhood's idempotency key. This was latent since the build: no entry had reached the broker before today, since every earlier one was skipped by the cap, and the fakes accepted any key. The Nov 5 round trip passed only because it sent no reference (the adapter made a uuid4).
- **Second latent defect, same cause:** Robinhood places every order under its own approval id. The Nov 5 buy was sent as 42fa85ca-… and shows as 01a1ac21-…, and the tool schema says so. So the equity lookup after a failed place matched on a `ref_id` that never appears.
- **Third:** a 503 inside a 200 tool result (`get_equity_positions`, 09:55 ET, once) was read as a refusal and failed the tick. Also, a failure in the review call was not a `BrokerError` and would have escaped `_send`.
- **Account (read-only, 11:55 ET):**
  - cash $1,050, all settled;
  - no positions and no open orders;
  - no option order ever. Nothing reached Robinhood.
- **Action:** a HALT marker was written at 11:54 ET on the operator instruction. Entries are blocked; exits keep running (none are held). Resume is the human's `python -m lab resume live-mirror --ack NAME`.
- **Fix:**
  - `idempotency_key` gives each reference one deterministic UUID, in v4 form (the form accepted 2026-11-05);
  - the round-trip key is unique per day and attempt;
  - equity lookups match by symbol, side, size and time;
  - `RobinhoodUpstream` (an "API error 5xx" inside a result) is transient: reads retry, orders are looked up;
  - any failure before the place call is a definite "not placed".
  - The fakes now enforce Robinhood's validation and its approval-id `ref_id`. Suite green.
- **Dry run (read-only, uncommitted code):**
  - the lookup found both real Nov 5 SPY orders and nothing where nothing should match;
  - halted and unhalted cycles ran clean.
- **Not provable read-only:** that the server accepts the new key. The first live order proves it.
- **Other cards since 09:00 ET (not linked):**
  - main book: form_13f, an EDGAR full-text search HTTP 500 at 09:32 ET, once, retried once inside the fetch;
  - three quote-quality notes at the open;
  - MSB with no usable IEX quote for 15 minutes (thin name).
  - The paper AI trader had no faults.

### 2026-11-09 (evening) — LIVE MIRROR options: approvals (human ruling)

1. **Call proxy ON** from the next session start (2026-11-10), as proposed below: `option_proxy_enabled: true`.
2. **Put stops** on the underlying's mid of a tight quote, else the last trade: approved.
3. **The live option round trip** runs at the 2026-11-10 session as planned and is reported; native copies of contracts that fit then begin by themselves.
- **Added (no silent gap):** a round-trip window that closes without the round trip done is carded once that day (yellow: no contract qualified, or the attempts did not complete). It had been a ledger note only. Tested.

### 2026-11-09 (later) — LIVE MIRROR options, TEMPORARY ruling: built; proxy method proposed

- **Ruling (human, 2026-11-09):** per trade, a paper option whose contract fits the live premium cap (2% of live equity) is copied natively; a CALL that does not fit is copied as its underlying stock (the proxy); a PUT that does not fit is skipped. It reverts to native by itself as equity grows. Proxy: same 2% risk, same horizon, stop and target translated to the underlying; method and examples first, then enabling. One live option round trip now. Daily card rows by kind. A read-only dry run before enabling. No other limit changes.
- **Account:** cash, `option_level_2`, so long calls and puts are allowed.
  - MCP tools used: `review_option_order` / `place_option_order` (single leg; `legs` with `option_id`, side, position_effect; a limit `price` per share), `get_option_instruments` (paged, key `instruments`, `min_ticks`), `get_option_quotes` (bid/ask/delta/OI), `get_option_positions`, `get_option_orders`, `cancel_option_order`.
  - **Found:** an option order is placed under its own approval id, so it does not carry our `ref_id`. The adapter finds it by contract, side, size and time (`opt:` lookups).
- **Built:**
  - Adapter: option legs, `_option_status` (price per share from executions, else average, else processed premium).
  - Mirror:
    - native copies, gated on the round trip;
    - the proxy, `option_proxy_enabled: false`;
    - put skips;
    - native exits on the underlying levels, the expiry close and the horizon;
    - option holdings in the gate (keyed `("option", occ)`) and in the untracked check;
    - the round trip as a one-shot (`option_round_trip_enabled: true`);
    - daily card rows; raw option orders logged; a per-contract price is converted when a buy reports above its limit.
  - 13 new tests; full suite green.
- **Round trip NOT run today:** the live flags exist only in the live unit (Constraint #4), and the unit cannot be restarted from this account (no sudo). It runs at the next session, from 09:45 ET.
- **Proxy method (proposed):** the paper option's stop and target are already UNDERLYING levels (anchor mid × (1 ∓ pct)), so no translation is needed.
  - Shares = 2% of equity / (ask − paper stop), through the stock path's 18.75% cap, whole shares first, then fractional.
  - Exits on the paper option's close or the underlying stop or target on the bid, whichever first; horizon backstop.
- **Worked examples at $1,050 (budget $21, cap $194.91):**

  | Paper call | Proxy | At risk | Result: proxy vs paper option |
  |---|---|---|---|
  | MRNA 11-06 | 0.690 sh ($186) | $11.14 | +$3.25 (+1.7%) vs +$145 (+7.4%), still open |
  | AMD 11-06 | 0.418 sh ($186) | $13.92 | +$29.53 (+15.9%) vs +$4,745 (+299%), still open |
  | UPS 10-28 | 1 sh ($105) | $4.73 | +$3.99 (+3.8%) vs +$1,638 (+85%), horizon end |
  | AMD 11-04 | 0.381 sh ($186) | $13.00 | −$13.99 (−7.5%) vs −$1,350 (−86%), stopped on a gap at the open |

  The cap binds in every case, so the proxy risks about 0.5–1.3% of equity, not 2%: it follows the paper's direction at a small fraction of the option's leverage.
- **Dry run against the real account** (new code, read-only, no broker, proxy on in memory only, clock 2026-11-10 10:00 ET, current quotes):
  - MRNA proxy: 0.678194 sh fractional buy;
  - AMD proxy: 0.203075 sh, bound by the 2% risk, near its target;
  - round-trip pick `SPY261111C00770000` 0.16 × 0.17, OI 6,663;
  - a native copy of that contract: 1 at 0.17 with its real instrument id.

### 2026-11-09 — LIVE MIRROR zero trades since 2026-11-06 (Discord #urgent), investigated

- **The failure card:** the only live-mirror failure card is still the 2026-11-05 13:40 ET 502 (fixed in a2bf6e4); none since.
  - The card that repeats in #urgent (2026-11-05, 11-06, 11-09) is the MAIN book's "1 order still unresolved after a restart".
  - On 2026-11-05 at 17:29 UTC, the momentum sleeve's SN buy (0.0327 sh, limit 220.12, paper) timed out mid-submit, and the session died.
  - Alpaca answers HTTP 404 for `agentic-5cc9f2c833d4451d`: never placed. Recovery read "not found" as "cannot ask" and left it pending forever.
  - It is unrelated to the mirror.
- **The mirror is running live and mirroring:**
  - 11-05: waiting_funds, then the deposit, the round trip, armed.
  - 11-06 09:30 ET: mirroring_started at paper offset 956.
  - 11-09: session_start in mirroring, `dry: false`. Its paper offset equals the paper ledger's length.
- **Every paper AI-trader entry since 2026-11-06:**
  - 09:46 ET NET call: its paper order was cancelled unfilled. Paper never held it, so there was nothing to copy, and no card (by design).
  - 12:02 ET MRNA call (1 contract, $19.50): skipped, "one contract costs about $1,950, above the $21 premium cap". Carded, #urgent, delivered.
  - 12:02 ET AMD call (1 contract, $15.85): skipped, "about $1,585, above the $21 premium cap". Carded, delivered.
  - Every other paper order since then was an exit of a position opened before mirroring: GLD, TAN, BMY, COP.
  - 2026-11-09: 5 ideas, all calls. The paper trader rejected all 5 itself: 3 had no contract clearing its floors, and 2 hit its own aggregate premium cap.
- **Account (read-only, grant 69.9 h):**
  - Cash $1,050, buying power $1,050, pending deposits 0. The mirror's snapshot shows settled $1,050.
  - No positions, no open equity or option orders.
- **Which rule skips most:** the option rule, at 2 of 2.
  - Over the AI trader's history (from 2026-10-13), 14 of 40 filled entries were options.
  - Their contract costs ran from $61 to $1,950 (median $850). 0 fit the $21 cap, 1 fits under $100, 4 under $500.
  - Options rose from 3 of 14 fills (week of 10-12) to 5 of 10 (week of 11-02), and 16 of 21 ideas since 11-02.
  - Even a contract that fits is skipped, because the live option path has no round trip.
  - Stocks and ETFs would copy at about $195 each (the 18.75% cap binds before the 2% risk).
- **Fixed** (no sizing, limit or live-flag change):
  1. **Main book recovery:** a definitive not-found (`has_no_order_for`: Alpaca's 404 only; a timeout, 5xx or other answer is "cannot tell") asked 15+ minutes after the decision writes the execution rejection `not_placed`. SN's pending entry resolves at the next startup.
  2. **Mirror:** the copy queue is saved with the state (`engine.queue`). A paper entry read just before a restart had been lost with no card.
- **Tests:** 4 new; full suite green.
- **Dry cycle** (new code, real account read-only, no broker; scratch state rewound to offset 956 plus one synthetic F stock entry):
  - MRNA and AMD skipped with the same reasons as 11-06;
  - F → would_enter 15 sh limit 12.55;
  - a restart between read and copy saved the entry and copied it after.

### 2026-11-05 — LIVE MIRROR tick failure (Discord #urgent), investigated and fixed

- **What:** one tick at 13:40:40 ET failed with `RobinhoodError: MCP HTTP 502 on initialize`. Robinhood's MCP gateway returned Bad Gateway on the session handshake.
  - Once only; every tick before and after returned 200.
  - The loop caught it, logged a `fault` and carded it.
  - The mirror was ARMED (round trip passed 09:34 ET, mirroring from 2026-11-06), so no order could be in flight.
- **Account at 13:50 ET (read-only, token 164 h from its refresh margin, so no rotation race):**
  - Cash account; cash $1,050, settled $1,042.37, unsettled $7.63 (the round trip's sale proceeds, T+1).
  - No positions and no working orders; trade approvals off.
  - The only orders: the round trip's two filled SPY orders, plus two 2026-08-19 spike orders (cancelled, rejected).
  - Nothing cancelled; no HALT needed.
- **Step (b) done 09:34 ET:** $950 arrived as a deposit, so starting equity is $1,050. SPY 0.01 was bought at 763.4581 and sold at 763.3201, net −$0.0014, no fees, 2.5 bp over the mid.
- **The latent defect the 502 exposed (no harm today):** a 5xx or a timeout on `place_equity_order` was handled as a refusal, and a timeout escaped every handler. Robinhood may have taken that order, which would have left:
  - a live position no stop watched;
  - the purchase's cash change read as a WITHDRAWAL, lowering the kill-switch baseline;
  - the reservation stranded.
  `live_session` also called `start()` outside the loop's guard, so a 502 at 09:30 would have ended the day's session.
- **Fixed** (no sizing, limit or live-flag change):
  1. **Reads:** `RobinhoodTransient` covers 5xx, timeouts and dropped connections. Reads (the handshake and `get_*`) are retried after 1 s and 3 s. An order tool is never retried.
  2. **Placement:**
     - A handshake failure before an order means the order was never sent: a definite refusal.
     - A transient failure on the place call itself looks the order up by its `ref_id` (after 1, 2 and 4 s), then raises `OrderOutcomeUnknown`.
     - The mirror then holds it as WORKING under its reference: the reservation stays held, nothing new is placed, and cash is not reconciled.
     - It is adopted if it appears, or called "never placed" after `unknown_order_seconds` (120 s) of absence from Robinhood's own order list.
  3. **Restarts:** the working order is persisted (`engine.working`). A restart cancels one still open and records one finished.
  4. **Untracked holdings:** a broker holding that no mirrored position or working order explains blocks new entries and is carded red once a symbol a day. It is never sold blind.
  5. **Session start:** the first tick starts the session inside the loop's guard.
- **Tests:** 8 new tests; full suite green.
- **Dry cycle** (new code from ~/scratch/wip, live account read-only, no broker, scratch state copy, clock 2026-11-06 09:31 ET):
  - armed to mirroring; no positions, untracked holdings or working order;
  - gate cash $1,042.37;
  - the same 502 injected on `initialize` was retried and the tick completed.

### 2026-11-04 (night, later) — triage rulings (human ruling 2026-11-04, third)

1. **@TrumpDailyPosts RETIRED (`trump_mirror_tdp`).**
   - It had relayed nothing with a Truth Social header since 2026-09-16 (54 trading days). The 2026-09-16 ruling kept it as a dormant fallback, but its own commentary was still read and billed every day.
   - Removed from `config/signals.yaml` and from the X routes; @TrumpTruthOnX is the one Trump mirror. Its silence warning (2 trading days) is now the only watchdog on the Trump leg, with no fallback behind it.
   - Its old entry survives only as a test fixture (`tests/test_mirrors.py RETIRED_TDP`), so the second-mirror machinery stays tested.
   - Its past deliveries stay in the audit log as written.
2. **Learning bar check restricted to listed tickers.**
   - Bars are still fetched for every symbol, but only an exchange-listed name that comes back empty is a yellow card. An OTC name, mutual fund, index (SPX) or delisted name legitimately has no exchange bars: it is logged and its gap reads unknown.
   - **"NONE" not cleaned, excluded instead.** It is the research model's own output (`tickers: ["NONE"]`) on 26 declines that named no instrument. Rewriting those audit records would falsify what the model said, so they stay as written.
   - The feed never reads a placeholder (NONE, N/A, NA, NULL, ?) as a symbol (`learning_feed.is_symbol`), and such a decline is no case. None had been journaled.
3. **Dividend and interest credits counted as deposits: ACCEPTED at this account's size.** The deposit card now says so.

### 2026-11-04 (night) — CARD TRIAGE, last 48 hours (human request)

Six distinct cards, all from the main book; none from the AI trader, the ladder or the live mirror. Every card was listed twice by `orchestrator alerts`, because the scratch snapshot carries a copy of production's ledger.

1. **X reads past 200 (red, 3 days):**
   - **Root cause:** ONE counter summed all five X accounts against each source's own threshold. Organic volume is 147-229 reads a day; no post was read twice, so it is not a regression.
   - **Fixed:** counts are per source against that source's threshold, and volume is a yellow card. A post read twice in a day is detected directly and stays red.
2. **EDGAR HTTP 500 at 09:30 ET on Nov 3 (red, x3: 8-K, Form 4, 13D):** a transient SEC outage. The next polls succeeded (09:52); refused listings stay unseen and are retried; no loss. No change.
3. **No usable quote for MSB (yellow, about 6 a day):** MSB is on the options IV watch and is thin on IEX; each brief quote re-armed the card. **Fixed:** once a symbol a day.
4. **Momentum report: no closes for 5 symbols (yellow, daily):** AVB, EA, LSYIX, NOKBF, WUXIF, from the Congress Buys shadow.
   - Not a valuation error: a name without closes is held as CASH by its book (about 0.6% of its weight).
   - **Fixed:** only names held NOW are checked (otherwise it would have carded forever after the Nov 9 rebalance drops them), and the text says "held as cash".
5. **@TrumpDailyPosts has relayed nothing for 54 trading days (yellow, daily):** retained as a fallback by ruling 2026-09-16, but its own commentary is read and billed. **Proposed to the human:** drop it, or card weekly.
6. **The `alerts` report double-listing:** fixed (scratch rows that copy production rows are dropped).

**None touches the live mirror, sizing or risk limits. The live mirror holds $100 and sends nothing below $500 settled.**

### 2026-11-04 (late) — the LIVE MIRROR built (dry until Constraint #4; waits for the $1,000)

- **The human's answers:**
  - The account is switched to CASH; re-checked read-only: `type: cash`. So every entry is mirrored, intraday included, on settled funds only.
  - Fractional sizing goes "whole first".
- **Found:** Robinhood now has a trade-approval setting. It is `human_must_approve_trades: false` on this account. The mirror re-reads it at every session start and refuses to place anything while it is on (a stop could not fire).
- **Built:**
  - `RobinhoodAgenticAdapter`: it cannot be built in paper; it reviews before placing; any review alert or required approval refuses the order; a 409 on its ref_id is reconciled; it reports settled cash only.
  - `lab/live_mirror.py` (the sequence and the rules in CLAUDE.md § Live Mirror); `lab live-check` and `lab live-mirror`.
  - Units `agentic-lab-live-mirror.{service,timer}`. The service reads its environment only from a file the human writes; the agent never writes it.
  - `load_environment` refuses a `.env` carrying a live-direction value.
- **Tests:** `tests/test_live_mirror.py`, `tests/test_robinhood.py`.
- **Dry check on the real account:** reads and quotes parse. Sizing at $1,100: F 16 shares (limit 12.76), GS 0.209 shares (fractional market), KO 2, BMY 3; each about $190-204, inside the 18.75% cap less 1%.
- **Choices I made, flagged:**
  - Fractional buys go by share quantity, not dollar amount (the gate settles quantities); the reservation is at the ask + 5%.
  - An option that fits the cap is skipped until a live option round trip.
  - Cards for every order go to #urgent through the first 7 days of mirroring.
- **Open for the human:** the gate's aggressive-path day-trade rule (3 in 5 business days under $25K, any account type) will refuse intraday openings after the third day trade even on the cash account.

### 2026-11-04 (evening) — RULINGS: quotes for every engine; Congress Buys keeps ETFs; triage REMOVED; backup unit

1. **Exit engine and mechanical arm: valuations at the mid; stops on the bid or the last trade, never the ask; a quote wider than 2% is not valued and is carded (BUILT).**
   - One reader, `orchestrator/quotes.py` `QuoteReader`, serves the momentum sleeve, the exit engine (judged and aggressive) and the mechanical arm.
   - A wide quote gives no valuation (the last mark stands) and one "Quote quality" yellow card per symbol a day.
   - The stop trigger is the bid of a tight quote; on a wide quote or one with no bid it is the last trade (`AlpacaPriceSource.last_trade`, same staleness rule); with neither, no trigger that tick.
   - **My reading, flagged:** on a wide quote the stop uses the last trade, not the bid, because a thin IEX bid can sit far under the market.
   - Options keep their premium mid.
   - Tests: `tests/test_quotes.py`. A stop fires on a 118.95 bid under an ask of 119.40 (the old ask-based check held it off). A wide quote keeps the last mark, cards once a day, and fires on the last trade. The mechanical valuation is the mid.
2. **Congress Buys keeps listed ETFs** (`feeds.Alpaca.exchange_listed`: active and on a national exchange, 13,176 symbols on 2026-11-04). AVUV, AGZ and CMBS are in; LSYIX, NOKBF and WUXIF are out; AVB and EA are out too, being no longer active at Alpaca.
3. **Triage gate REMOVED** (the module, the client method, the config, the pipeline and loop gate, its tests).
   - Records with a TRIAGE stage still parse; none were ever written.
   - Spend saved, estimated from the audit log: 581 calls since 2026-08-20 at about $0.001 each, $0.57 in all, about $0.01 a trading day ($0.0093 over the last 10 sessions). The estimate is from each signal's content length; the exact-prompt rebuild failed.
   - The "~$0.02 a call" in its docs was 20x too high.
   - Live round trip of the research pass without it: golden `--limit 1 --single-pass`, PASS, $0.31.
4. **Backup unit:** installed by the human.

### 2026-11-04 (later) — LEARNING LOOP steps 1-2 BUILT: the case feed, the post-mortem writer (golden 9/9), the miner's report; switched on

- **Feed.** 289 resolved judged decisions on 2026-11-04:
  - 28 AI trader closed trades (the INTC put closed today and waits for today's close);
  - 9 main-book judged trades;
  - 251 graded declines.
  - The declines come from 573 LLM decline records; the rest have not reached their horizon mark or have no forward row.
  - Computed tags: sector (SEC SIC to FF-12; funds as broad, sector or leveraged), regime (the prior VIX close and SPY against its 200-day average, as known that morning), confidence band, source, instrument, entry (direction plus the opening gap).
- **Writer.** Haiku, one forced-tool call, no search. The golden replay went 5/9 -> 6/9 -> 8/9 -> 7/9 -> 9/9; what changed between runs:
  - Haiku called gap-fade losers "luck", so the result split (the stock's own move beyond SPY, and SPY's move, signed in the decision's favour) was added to the facts and the luck rule tightened.
  - It then ignored the split on market-driven cases (PG, XOM), so the market check moved to code: when SPY's move is larger than the stock's own move, the cause is luck.
  - It invented outside events to answer "luck" (BE), so luck became code's alone.
  - Final: 27/27 runs, $0.11 for 27 calls.
- **Steps 3-5 and 8 built the same day** (see CLAUDE.md § Learning Loop):
  - Hypotheses as rules over the closed vocabulary (skip losing trade patterns, take wrongly declined ones), at most 3 a week; golden 3/3, 9/9 runs.
  - Shadows scored on post-proposal cases only.
  - The playbook: human promotion through an operator command, gated at n >= 20 with the interval clear of zero; a monthly automatic demotion with a card; rendered as fenced data in the AI trader's brief and beside the research pass's measured record (byte-identical while empty).
  - The Friday "What we learned this week" card.
  - `OPERATOR_COMMANDS` gains `learn-promote` and `learn-demote` (human acts that write production by declaration).
- **Defect found (NOT fixed - a request-path change for the human to rule on):** the haiku triage gate has never returned a verdict. `AnthropicResearchClient.triage()` does not pass `expected_tool`, so `_to_result` looks for `submit_research` and `structured` is always None. Every signal has proceeded to the full pass, and the audit log has zero triage rejections since 2026-08-20. The fix is one argument, but it switches on a gate that has never filtered: golden replay plus a live round trip, after a ruling.

### 2026-10-29 — RULINGS: Quiver strategies (control-arm record; shadows; lobbying backtest; evidence line)

**1. The congressional control arm's live record** (mechanical sleeve, from its first fill 2026-08-27 through 10-28, 44 sessions). Time-weighted return of the invested book: daily Modified Dietz on real fills, chained.

| | Return | Max drawdown |
|---|---|---|
| Control arm | +0.03% | -3.64% |
| SPY | +0.83% | -2.47% |
| QQQ | +2.01% | -7.29% |

It opened 30 positions (its cap), closed none (the 367-day time exits come later) and holds 30, about $24,000 invested.

**2. Quiver strategy shadows (CLAUDE.md § Quiver Strategy Shadows), built:**
- Congress Buys and Lobbying Spending Growth, software only, decided before the open, from 2026-10-30.
- Our plan's datasets, probed 2026-10-29:
  - congress trading (live and bulk), lobbying (live and per-ticker history from 1999) and government contracts are in;
  - insiders is not (HTTP 403, "Upgrade your subscription plan");
  - there is no analyst endpoint.
- Insider Purchases and Analyst Buys are therefore NOT built. Both also rest on Quiver's proprietary scoring, which cannot be replicated from its description.
- Congress Buys' holding window is unpublished: 182 days is the replication's pre-registered window.

**4. Evidence library:** E4 now carries the House replication result: 0 of 40 starts, the published +41.4% unreproduced, start date and trade-date timing.

### 2026-10-29 (evening) — LOBBYING SPENDING GROWTH backtest RESULT: NOT MET

Run exactly as pre-registered below. Data: 7,106 symbols queried, 1,721 with lobbying history, 0 failed (`~/research-data/lobbying/`, `complete.json`). The rules are `orchestrator/quiver_books.py`, the live shadow's own code (script `~/scratch/lobby_bt.py`, report `~/research-data/lobbying/report.txt`).

| 2016-02-01 to 2026-10-28, 10 bp a side | CAGR | max DD |
|---|---|---|
| Lobbying Spending Growth | **20.82%** | -42.81% |
| SPY / QQQ | 15.53% / 20.71% | |

- **Alpha vs SPY:** +3.16%/yr, **95% CI -5.66 .. +12.88** (128 months, bootstrap), **beta 1.20**.
- **Annual starts:** it beats SPY from **9 of 10**, with CAGR minus SPY from -1.07 to +5.29 points (median +2.26). Against QQQ it trails from 8 of 10 (from -6.90 to +0.74).
- **SUCCESS CRITERION: NOT MET.** The alpha interval spans zero. The edge over SPY is about what a beta of 1.2 earns in a rising market, and the strategy roughly matches QQQ.
- **Start-date dependence: modest.** The excess over SPY shrinks the later the start: +5.3 from 2016, +0.5 to +2.3 from 2022-2024, -1.1 from 2025. Every start shares the same 2020-22 drawdown, about -42% (-20% from 2023).
- **Quiver's number:** its 27.33% (from 2009-03) cannot be tested here; our prices start in 2016. Its start sits at the market bottom.
- **Sensitivities (not graded):**

| Variant | CAGR | Max DD | Beats SPY (of 10 starts) |
|---|---|---|---|
| Dollar growth | 20.25% | -32.19% | 8 |
| $50K minimum base | 18.60% | -42.59% | 7 |
| No costs | 21.86% | -42.70% | 9 |

- **Reading:** a high-beta, roughly QQQ-like book with no measurable alpha. The live shadow (from 2026-10-30) keeps measuring it after this test date.

### 2026-10-29 — QUIVER "LOBBYING SPENDING GROWTH" BACKTEST — PRE-REGISTERED (before any return was computed)

Human ruling 2026-10-29, item 3. The rules are Quiver's stated ones, as published (quiverquant.com/strategies, read 2026-10-29): "an equal-weighted position in 10 publicly-traded companies that disclosed the most Quarter over Quarter growth in U.S. federal lobbying expenditures, rebalanced monthly." Quiver's own backtest starts 2009-03-01 and reports 27.33% CAGR, max DD -42.80%.

**Our plan includes the data:** `/beta/historical/lobbying/{ticker}`, 1999 onward per ticker, with delisted tickers kept (TWTR, ATVI, XLNX); there is no bulk endpoint. Insiders: NOT in our plan (HTTP 403, "Upgrade your subscription"). Analyst ratings: no endpoint.

**Window, and the reason it is not 2009:** our price data (Alpaca SIP daily bars, adjusted for splits and dividends) starts 2016-01. The backtest runs 2016-02 to 2026-10, so Quiver's 2009 start (the market bottom) cannot be reproduced here. Stated, not worked around.

**What Quiver leaves unstated, and the readings chosen here (each reported, never tuned):**
- **Universe:** every symbol in Alpaca's US-listed common-like asset list (active and inactive, about 7,100) for which Quiver returns lobbying history.
  - A reused ticker may carry another company's prices; stated, not modelled.
- **Public date:** the row's `Date`, the filing date. It clusters on the 20th after quarter end, the Lobbying Disclosure Act deadline, and is entered no earlier than that date.
- **Rows:** exact duplicates on (Date, Registrant, Amount) are dropped. Amendments filed later are not identifiable and add to the quarter they are assigned to (noise, stated).
- **Report quarter:** each filing is assigned to the calendar quarter containing (Date - 45 days). That catches on-time and mildly late filings; much later amendments land in a later quarter.
- **"Quarter over quarter growth":** (spend in P - spend in P-1) / spend in P-1, where P is the latest report quarter whose deadline (the 20th of the month after it ends) has passed before the rebalance day. Only filings dated before the rebalance day count, point in time.
  - A company needs spend(P-1) >= $10,000 and spend(P) > 0, so growth from a near-zero base cannot top the list.
- **Portfolio:** the top 10 by growth that have a daily bar on the rebalance day, equal weight.
  - Rebalanced at the close of the first trading session of each month; 10 bp per side on traded notional (net of costs).
  - A name that stops trading is sold at its last close.
- **Benchmarks:** SPY and QQQ total return over the same days.

**Every annual start date:** a start at each February from 2016 to 2025, each run to 2026-10. Reported: CAGR, max DD, CAGR minus SPY and minus QQQ, the spread across starts, and alpha vs SPY with a month-clustered 95% CI over the full window.

**SUCCESS CRITERION (pre-registered):** the strategy beats SPY on CAGR net of costs from at least 75% of the annual starts, AND its full-window alpha CI vs SPY excludes zero. QQQ is reported beside it, not graded.

**Sensitivities (reported, NOT graded):**
- dollar growth instead of percent growth;
- a $50,000 minimum base;
- no costs.

**Start-date dependence** is read off the spread across annual starts and stated plainly.

### 2026-10-15 (late night) — SAMPLE data cards; HISTORICAL IMPACT of the silent-gap bugs; a FRIDAY listing gap found and fixed

**1. SAMPLE yellow cards** were sent with the deployed code (66826d4), one per sink path. All three are in the alert ledger as delivered (Discord, #reports):

| Path | Card | Delivered (UTC) |
|---|---|---|
| Session: report -> run-log DATA line -> the session's own observer (`session_observer`, now module level) -> alerter | "Main book: data missing (SAMPLE main-session path), worth a look" | 00:58:16 |
| Lab CLI sink | "Paper lab: data missing (SAMPLE lab path), worth a look" | 00:58:17 |
| One-off command sink | "Main book: data missing (SAMPLE one-off command path), worth a look" | 00:58:17 |

**2a. The missing `BrokerError` import: no order affected.**
- The only path that catches it, the order lookup by client reference (startup recovery), made **0 requests** in `orchestrator.log` from 2026-08-19 to now.
- There are 0 "order lookup failed" / "could not ask the broker" lines, and 0 NameError lines in the paper-session and lab journals or the lab ledgers.
- The logs start 2026-08-19; 08-18 is not covered.

**2b. SEC filings:**
- **Form 4:**
  - Documents: 12,828 fetched, **0 non-200**, so the mark-seen-before-fetch bug never dropped a filing.
  - Insider histories: 1,272, all 200, so the never-expiring "no history" cache was never poisoned.
  - Listings: on 4 polls a 500 survived the retry; the next poll's window covered them.
- **8-K and 13D:** 9 and 5 such polls, covered the same way. 13D facts: 0 failures.
- **13D 100-hit cap:** 13 of the windows since 09-22 held more than 100 filings. Every watchlist filing in every window, on any page, was compared with the record: **one missed**, Third Point's 13D on Strata Critical Medical (SRTA), filed 2026-10-15. The fixed fetcher reads it at the next poll (3-day window, every page, never seen), so it is recovered through the normal path, observed 10-16.
- **FOUND, a bigger gap the audit had not named: the Friday listing gap.**
  - Form 4 and 8-K listed a 1-CALENDAR-day window, so Monday's window started on Sunday. Most filings land after the close, after the session's last poll, so **every Friday-evening filing was never listed**.
  - **Form 4:** about 2,600-2,800 filings on the six Fridays 09-04 to 10-09 (10-02 alone 1,213), around 17% of all Form 4s.
    - Among them, **55 qualifying open-market purchases** (code P, not a 10b5-1 plan, >= $50K per insider; 45 issuers), against 330 recorded purchase rows: about 14% of purchases missed.
  - **Verdict unchanged**, graded alike (excess over SPY from the first close after the filing):

| | 5-day | 20-day |
|---|---|---|
| Recorded purchases | -2.50 pts (n=253, 28% hit) | -10.85 pts (n=142) |
| Missed purchases | -1.73 pts (n=44, 32% hit) | -7.12 pts (n=17) |
| Together | -2.38 pts (n=297) | -10.45 pts (n=159) |

  - **8-K:** Friday 10-09 recorded only 19 of 73 whitelisted, tickered filings (54 never recorded), against 82/83 and 53/54 on Tuesday/Wednesday.
    - Before 10-08 the funnel was cap-selected by design, so earlier Fridays cannot be separated.
    - 10-09's rows mature at 5d next week.
    - The 8-K verdict that moved it to measurement-only rests on the 2024-26 EDGAR backtest (n=33k), which this does not touch.
  - **Fixed:** `signals.edgar.listing_start` lists back `lookback` BUSINESS days plus one holiday margin (Monday reaches Thursday; the Tuesday after a Monday holiday reaches Friday). Form 4's seen set is kept two days past that window. Tested.
  - **Records:** not backfilled into the audit log. A row there is the system's own observation; writing observations it never made would falsify the trail, and the forward engine grades from `observed_at`. The missed purchases are measured above instead.

**2c. Sizing:**
- **VIX lockout:** 7 days had a failed fetch and the day locked out (09-25, 09-30, 10-02, 10-06, 10-07, 10-13, 10-14). The regime scalar ran at x1.0. The prior closes those days were 15.0-16.4, and the highest close since 08-18 is 17.84; the scalar only shrinks at 25. **No sizing changed.**
- **ATR:** all 9 judged equity decisions since the ATR rule (09-02) carry an ATR. **None was sized on the 15% fallback.**
- **ADV:** on 2026-09-03 the first-day form of the 15-minute SIP rule (bars requested up to "now", HTTP 403; fixed that day) made the liquidity gate refuse two mechanical-arm slices (about $833 each) as illiquid: NVDA and EQIX.
  - NVDA was bought the next day: +0.72% paid, about +$6.
  - EQIX was never bought: -4.28% since (SPY -0.17%), so the missed slice would have lost about $36.
  - The refusal records are accurate (they say the volume was unavailable); nothing to correct.

### 2026-10-15 (night) — RULINGS: flags-only brief; Saturday timer verified; GLOBAL RULE "no silent data gaps" and the fetch-path audit

**1. Brief:**
- The "v1.1 may buy" summary is dropped; the shortlist shows the individual flags only.
- Golden replay on production files (deployed 10b4cf9): **5/5 PASS, $0.765**. The brief is 11,618 chars, about 4,470 tokens.
- Behaviour changed: the model proposed from its own searches (WMT on an upgrade, XLV, XRT, SOXS), used `brief_use: none`, and once cited the brief as a CONTRADICTION ("SOXS contradicts M3 STX, M6 DELL..."). None of the earlier copying of v1.1's names.

**2. Timer:** the installed `agentic-momentum.timer` lists `OnCalendar=Sat 08:00 America/New_York`, next elapse Sat 2026-10-17 12:00 UTC; it is active.

**3. GLOBAL RULE (CLAUDE.md "No Silent Data Gaps"):** an expected fetch or report that comes back empty, or fails, raises a yellow card.
- **Mechanism:** a new `datahealth` package (stdlib leaf).
  - The main session's sink writes a run-log `DATA` line, and the observer turns it into a yellow card.
  - Every other CLI (orchestrator commands, lab, earnings) gets `execution.alerts.data_sink`, which builds its alerter after the environment loads.
  - At most 3 cards per source per 30 minutes, with the remainder counted.
  - Every production unit's entry point installs a sink (tested).
- **The audit** (three read-only sweeps: Alpaca and options; SEC and Finnhub; everything else) found about 40 fetch paths, 25 of them silent or log-only where data is expected.

**Fixed:**
- **Signals:**
  - **Scanner:** one failing source no longer blinds its whole class. Each failure still reaches the loop's error card. A bug in the first cut (stale failures re-reported on a skipped poll) was caught by the suite.
  - **Form 4:**
    - a refused listing raises (it used to log and read "0 new");
    - a refused document stays UNSEEN and is retried (it used to be dropped for good);
    - an insider-history failure is never saved (it was cached as "no history" for good);
    - an empty weekday listing is reported.
  - **8-K:** a refused or non-JSON page raises (it used to keep the hits read silently); an empty weekday listing and document-fetch failures are reported.
  - **13D:** a refused listing raises; every page is read (it was capped at the first 100 hits); an empty weekday listing and fact-fetch failures are reported.
  - **Quiver:** an empty feed, or one where every row is malformed, raises.
  - **X:** a 200 that carries only errors raises. The startup mirror-silence check now sends a card as well as its run-log line.
- **Contract awards:**
  - **DoD digest:** RSS and proxy failures are reported. A digest that parses to zero awards is not marked read; it is reported and retried.
  - **FPDS:** failures and non-feed bodies are reported.
  - **Evening run:** a crash, or no digest on a weekday, is reported.
  - **SEC companyfacts:** only 200 and 404 are cached; other failures are reported.
  - **Finnhub profile (contracts):** one retry; failures are never cached and are reported (an unknown cap still sizes as the measure tier). The ticker map refuses empty. A missing key and an unavailable ticker map are reported.
- **Market data:**
  - **Alpaca quotes:** 15 minutes with no usable quote in market hours is reported, once per outage per symbol.
  - **Daily bars:** outages (network, 403, 5xx) are reported; an empty past window for a benchmark (SPY, QQQ, SPMO, IWM, RSP) is reported; batch failures are reported.
  - **Benchmark moves:** failures and empty results are reported (they were swallowed with no log line).
  - **Options:** a chain outage is reported, and an empty chain now means "lists nothing" (the two used to be indistinguishable). Snapshot and option-quote failures are reported.
  - **ATR and ADV:** a None is never cached for the day.
  - **Asset name:** a failure is reported, so a 3x fund read as 1x is visible.
  - **Bug:** `BrokerError` was never imported in the adapter; an HTTP error there was a NameError.
  - **VIX:** a failed fetch retries in 30 minutes (one blip used to lock out the day) and is reported; a close more than 4 days old is reported.
- **Momentum feeds:**
  - **Bars:** each symbol refused alone is named (403/5xx/network are failures; 400/404/422 mean unserved). A batch with failures is never cached; the build reports it.
  - **Missing data:** a missing benchmark is reported, and missing SPY raises.
  - **Assets, SEC ticker map, name index:** none of them caches empty or "unmatched" any more; they raise instead.
  - **Calendar:** a range of a week or more with no session raises.
  - **Filings:** a listed extra page that 404s is a failure.
  - **SEC and Finnhub failures** after the retry pass are reported.
  - **Report:** symbols with no closes are reported and noted on the card.
- **Other paths:**
  - **Execution test:** a past session with no SIP minute bars is reported (the modelled day was silently empty).
  - **Earnings:** an empty calendar window raises, and an unavailable calendar is reported.
  - **Research:** no structured report, or a schema failure, is reported. A failed exit review is reported (the position stays held unreviewed).
  - **AI trader:** faults are reported as they happen, not only at the end of the day.
  - **Weekly card and lab scoreboard:** a missing account value or main-book history is reported.

**Left as is (argued):**
- No new posts or filings in a minute or a poll.
- Unserved or delisted symbols with no bars.
- A name with no options.
- A one-sided option quote (a deep out-of-the-money contract with no bid).
- Triage with no verdict: it proceeds to a full pass, so it fails toward more scrutiny.
- 13F index failures: already retried each poll.

**Not done:**
- An in-session X heartbeat. Multi-day silence is carded at each session start; hourly silence is not.
- `contracts_backtest` and `momentum_golden`: offline research tools.
- `spread_pct`: a fill-quality annotation; its quote outages are covered by the quote check.

### 2026-10-15 (evening) — RULING: the brief runs as an A/B; no control holdings; weekly shortlist; search first

**Ruled before switch-on:**
1. **A/B, not a switch.** Half of the AI trader's scans get the brief at random, half do not; the arm is logged per scan. The weekly report by arm covers ideas proposed, ideas taken, the share of ideas from outside the brief, and forward results of entries. It flags notably fewer ideas or mostly shortlist names in the brief arm.
2. **No control holdings.** The "in v1.1's book" tag and any mention of the control's holdings are removed; the AI sees scores and flags only.
3. **Shortlist refresh:** weekly (Saturday) plus each monthly plan.
4. **Order:** the brief comes after the AI's own search instructions.
5. **Start date** recorded here.

Then a golden replay on production files, and switch-on.

**Built:**
- `brief_mode: off | ab | always` with `brief_ab_share` 0.5; the arm is drawn per pass.
  - Control-arm passes send a prompt and tool byte-identical to the brief-less ones (tested against an "off" pass).
  - The brief is rendered in both arms, so `ideas_on_shortlist` is logged for every idea in either arm.
  - `brief_arm` is logged on the `llm_pass` and on `position_opened`.
- Friday scoreboard section "RESEARCH BRIEF A/B", by arm since the start: passes, ideas (and per pass), taken, share off the shortlist, closed entries (wins, mean return on cost), and the brief arm's `brief_use` counts.
  - Flags (thresholds mine, stated on the card): the brief arm under 75% of the control's ideas a pass, at 10+ passes each; over 50% shortlist names, at 10+ ideas.
- The shortlist file no longer carries plan membership at all; the renderer never shows holdings (tested).
- Saturday 08:00 ET refresh: `momentum-prep` on a Saturday builds fresh data through the week's last session, in a `weekly-` cache folder of its own (newest kept).
  - A plan-time backfill never overwrites a newer file: it compares data dates.
  - **Needs the timer reinstalled by the human:** `sudo cp ~/Agentic/ops/vps/agentic-momentum.timer /etc/systemd/system/ && sudo systemctl daemon-reload && sudo systemctl restart agentic-momentum.timer`.
- The user prompt now reads: the search instruction, then "After your own searches, consult the research brief below if it helps", then the brief. The system section says "Search first ... consult the brief second".

**START DATE of the A/B: 2026-10-16** (the first AI-trader session after switch-on; CONFIRMED: `brief_mode: ab` committed and deployed the evening of 2026-10-15, before the 09:20 ET unit start).

**Golden replay on production files (2026-10-15 evening, deployed code, `python -m lab golden ai-trader --with-brief`):**
- **Result: 5/5 PASS, $0.824 total.**
- **The brief:** 12,585 chars, about 4,840 tokens (sha 4049f01f5d53878e). The API's own count of the earlier 13,557-char draft was 5,155 tokens.
  - Section (c) was empty: the 10-15 daily line was never written (below). The 07:30 ET catch-up writes it before the first scan.
- **Cost:**
  - Idea-generating passes: $0.22-0.24 and 63-68K input tokens, against $0.16-0.17 and about 44K without the brief (production, 10-13 to 10-15).
  - Under the A/B, half the passes carry it: about +$0.15 a day. The $3 cap and the $0.60 reserve are untouched.
- **Behaviour (for the A/B to measure):**
  - With "in v1.1's book" removed, the model still drew on the top names whose flags are clean (IEX M2, CPAY M17, TRGP M43). By construction those are largely v1.1's own picks.
  - It cited "v1.1 may buy: yes" as a reason. The A/B's "mostly shortlist names" flag measures this.
  - Dropping the "v1.1 may buy" summary (leaving the individual flags) is one lever; human's call.

**Found and fixed the same evening (the daily line and card): Alpaca's free SIP feed refuses (403) a bar request ending within the last 15 minutes.**
- **The failure:**
  - The momentum report asked for bars "through 23:59 UTC today". At the 16:00 ET close every batch was refused, and the report returned None silently, so **the 2026-10-15 daily momentum card was never sent**. At the 18:30 ET prep no daily line was written.
  - The month-end 18:30 ET plan build asks the same way and would have failed on 2026-10-30.
- **Fixed:**
  - `feeds.Alpaca.bars` caps the end at 16 minutes ago.
  - An empty report with a plan in place raises, so a yellow card is sent instead of silence.
  - A morning prep run records a missed daily line.
  - Two return bugs in the first-day windows:
    - a fill on a one-day window's first day had zero weight, so the first day read n/a;
    - a week window opening before inception had no base, so it read n/a.
- The 10-15 daily card was rebuilt on the fixed, deployed code and sent at 19:37 ET (alert ledger: delivered). Live v1.1 +0.22% today and since start; SPY +0.28%; SPMO -0.69%. The software books show -0.10%, their day-one entry cost. AI trader results before 2026-10-16 had no brief. Every pass from then on carries `brief_arm`, so results split before and after, and by arm.

### 2026-10-15 — RULING: the AI TRADER BRIEFING (built; ships switched off until its golden replay)

**Ruled:** the AI trader stays the decision-maker; a research brief is ONE extra resource rendered before each scan:
- (a) the momentum shortlist, top 50 by v1.1 score, every flag shown;
- (b) an evidence library;
- (c) the live shadow scoreboard;
- (d) promoted playbook lessons.

The model may use, weigh or ignore any of it, and says when an idea draws on or contradicts an item, logged. The rules are unchanged, and Constraint #6 holds. The momentum sleeve stays as the control on the scoreboard beside the AI trader and SPMO. Golden replay with the brief, a cost check against $3/day, and the brief's token size are required before it ships.

**Built:**
- `lab/brief.py`: the renderer. It reads files only and imports nothing first-party (tested).
- `config/evidence_library.yaml`: 20 findings, about 800 words, each with strength, n and date. Seeded from these notes by a read-only extraction; key numbers re-checked against the lines.
- `momentum_prep.shortlist`: written as `data/momentum/shortlist.json`, with each plan and back-filled for the current plan.
- `momentum_report.record`: writes `data/momentum/daily.jsonl`, one line per session from the prep unit's evening run.
- `brief_use` / `brief_items` on the report tool. Logged on the `llm_pass` event (with the brief's sha, size and sections) and on `position_opened`.
- `--with-brief` on `python -m lab golden ai-trader`. When the brief is on, the replay also hard-grades that every idea gives a valid `brief_use` and that any use names items by id.
- Lab scoreboard: a MOMENTUM SLEEVE (control) row, an SPMO row and a vs-SPMO column. The #reports card gains the momentum line and SPMO over the AI trader's days.

**Two readings, surfaced (Constraint #6 and § Standards):**
- **The scoreboard shows modelled returns only.** The brief shows the momentum books as software books on market prices: v1.1 modelled (the plan at closes), the shadows and SPMO. The sleeve's realized "v1.1 live" line is dropped, so no account's realized result reaches a prompt. The AI trader's own figures were never an input.
- **The shortlist refreshes monthly.** "Refreshed with each prep run" is read as each plan build. The prep's twice-daily runs do no data build in between, and a daily rebuild would cost about 45 minutes of fetching a day.

**Switch:** `lab.yaml ai_trader.brief_enabled: false` at this commit. Off, the prompt and tool are byte-identical to before (tested). It is switched on by a reviewed commit after the golden replay.

### 2026-10-15 (00:00 ET) — RULINGS: market-cap fallback; one builder for the live plan and the backtest (universe version 2 from 2026-11-02)

**Ruled:** a fallback for market cap where SEC shares are missing (Finnhub, already verified live), for the live plan and the backtest; the same universe builder and data path for both, with a test; both from the Nov 2 rebalance; the 2026-10-15 plan trades as built.

**Root cause of the gap.** The SEC's XBRL API serves only non-dimensional facts. Companies that report their share count by class (META, V, MA, BRK, CMCSA, ...) have no total in it. Some single-class issuers (ABT) tag none at all. A company whose last untagged count is years old (CMCSA: 2009) was ranked on it or dropped, depending on where the window started.
- **Size of it:** 88 companies with no SEC figure ranked above the old 500th cap ($13.42B) on Finnhub's cap. Adding them lifts the cutoff to $17.65B. Net: **77 of today's top 500 were missing**. 81 of the version-2 top 500 rank on the fallback.
- **Probe of an SEC-only fallback:** weighted-average basic shares (non-dimensional) exist for only 32 of 66 large missing names. Not a usable fallback on its own.

**BNS, corrected.** BNS's SEC share counts are identical in the backtest cache and the plan's cache. The pre-rule backtest (momentum-v2) held BNS in Mar, Apr and Aug 2026. The corrected backtest (v3) excluded it because it applied the new 18-month filer rule. Tonight's plan was computed before that rule was deployed. The difference was rule timing, not data. No poisoned cache entry was found: 927 CIKs are empty in both caches, none in only one. The code could still have poisoned a cache that way; it is fixed below.

**Built: universe version 2** (`momentum.store.build(universe_version=2)`, `engine.cap_shares`):
- the 18-month current-filer rule;
- an SEC share count only while its period ended within 18 months;
- otherwise Finnhub's cap at the window's last close, as implied shares carried back through splits only (a day-over-day raw/adjusted jump beyond 1.15x);
- otherwise unranked.

Version 1 is the October universe exactly (static US-filer flag, latest SEC count however old, no Finnhub). The prep picks the version by rebalance day: `orchestrator.yaml momentum_prep.universe_v2_from: 2026-11-02`. The October shadow backfill (07:30 ET 2026-10-15) ranks on version 1, the universe its plan traded on. Before this commit, the deployed code would have applied the filer rule to the backfill, so the two new shadows would have differed from v1.1 by BNS as well as by their own rule.

**Same builder, same data path:**
- One builder for the live plan, the shadows and `ops/experiments/momentum_sanity.py` (now version 2 by default).
- A decision late enough for its lookbacks no longer depends on where the window starts.
- A failed SEC fetch (after retries) is never cached as "no shares", and a partial filings history is never cached. Failures get one retry pass, are counted in the stats and appear as plan problems.
- A cache folder serves one window: the bar caches are keyed by batch, so reusing a folder for another window used to truncate history silently. It now raises.
- `tests/test_momentum_store.py` checks that a 2.5-year live window and a 4-year backtest window rank the same companies at the same caps on the same date. It also covers the split carry, version 1, the window guard and failure caching.

**Replay on real data (scratch copy of the prep cache):** version 1 on the new code reproduces the 2026-10-15 plan exactly: 15 targets with the same weights and ranks, and all 8 shadow books identical.

**Version 2 preview on the same data (not traded):**
- Finnhub: 719 current filers had no current SEC count; caps found for 688; 0 fetch failures.
- Top 500: 77 enter, 77 leave. BNS and CZR leave on the filer rule; the rest fall below the higher cutoff.
- v1.1's top 15 would share 12 names with the plan: WCC, BNS and IFF out; HPE, AMGN and RGLD in. None of the 77 entrants ranks in the top 15.

**A further difference found while re-running the backtest: stale stock bars.**
- The shared research cache (`~/research-data/momentum/cache`; v2, v3 and the first v4 runs all symlink to it) was first filled on 2026-10-13. Its stock bars end 10-13.
- The v3 run (2026-10-15 02:23 UTC) and the first v4 run asked for data through 10-14. SPY is fetched fresh, so the calendar ran to 10-14, while every stock came from the cached batches and was blank on 10-14.
- For v3 that is one missing session in 9.6 years (negligible). For the first v4 run it switched the fallback off entirely: no company traded on the last session, so 0 were asked of Finnhub. That run is void.
- The window stamp only protects folders written from now on, so the builder now also refuses a folder whose stock bars all end before the calendar (tested). The backtest was re-run on a fresh folder (`~/research-data/momentum-v4b`), seeded with the live plan's own SEC and Finnhub data, with bars refetched.

**Sanity backtest re-run (informational; 2017-03-01 to 2026-10-14; the same fresh data under both universes):**

| variant | version 1 (as traded in October) | version 2 (from Nov 2) |
|---|---|---|
| v1.1 (live spec) | 16.11% CAGR / -26.49% max DD | **14.29% / -33.21%** |
| v1 top 1,000 (shadow) | 7.99% / -36.63% | 8.34% / -39.52% |
| inverse_vol | 12.09% / -26.52% | 11.57% / -30.12% |
| market_filter_only | 18.89% / -29.35% | 17.09% / -33.44% |
| vol_scaling_only | 17.67% / -35.41% | 16.28% / -36.13% |
| plain_12_1 | 14.74% / -39.42% | 16.99% / -42.10% |
| v1_1_gap_earnings_exempt | 12.06% / -27.98% | 11.00% / -35.97% |
| v1_1_no_trend_filter | 16.16% / -31.18% | 16.51% / -35.24% |
| SPY / SPMO | 14.67% / 19.84% | same |

- Version 2 output: `~/research-data/momentum-v4b`. Version 1 output: `-v4b-v1`.
- **Read:** on the corrected universe, v1.1 is 0.4 points below SPY in-sample and 5.6 below SPMO, with a deeper drawdown than under version 1. The fallback's survivorship (it rescues only today's survivors) would, if anything, flatter version 2; it still came out lower.
- **H1 holds on version 2:** each overlay alone (17.09%, 16.28%) beats both together (14.29%).
- In-sample only. Nothing here changes v1.1; SPMO stays the binding comparison at 12 months live.

**Differences that remain by nature (reported, not fixable in code):**
- Any two fetches on different days differ: asset list 7,212 vs 7,210, about 40 ticker-map changes, 7 companies with new share filings between the caches.
- Finnhub has today's cap only. A backtest's fallback rescues only companies trading today (survivorship), and assumes today's share count, split-adjusted, for the whole history (buybacks and issuance not modelled).
- Finnhub may report a class-only cap for some multi-class tickers; not verified name by name.

### 2026-10-14 — LEARNING-LOOP HYPOTHESIS H1 (human ruling: record it, no change to v1.1)

**H1: v1.1's two risk overlays cost more together than either alone.** In-sample (corrected-universe sanity backtest, 2017-03 to 2026-10-14): market filter only 18.60% CAGR / -30.4% max DD; vol scaling only 18.04% / -35.3%; both (v1.1) 15.81% / -29.4%. Concrete rule changes it implies: drop vol scaling (= `market_filter_only`), or drop the market filter (= `vol_scaling_only`). **Both are already declared shadows on the top 500, tracked live from 2026-10-15**; the loop's evidence gate applies unchanged: a lesson only from data collected AFTER this date, at n >= 20 resolved cases (monthly rebalances make that slow - roughly 20 months of decisions), and only with human approval. In-sample results do not count toward it. v1.1 is unchanged.

### 2026-10-14 (late night) — corrected-universe sanity backtest; shadow v1_1_no_trend_filter added

**Sanity backtest on the 18-month current-filer universe** (`~/research-data/momentum-v3/report.txt`; 2017-03 to 2026-10-14; one session longer than the earlier run; the declared shadows now on the top 500):

| variant | CAGR | max DD | Sharpe |
|---|---|---|---|
| v1.1 (live spec) | 15.81% | -29.4% | 0.79 |
| (before the fix: top_500, to 10-13) | 16.35% | -26.5% | 0.82 |
| v1 (top 1,000) | 8.14% | -36.4% | 0.46 |
| market_filter_only | 18.60% | -30.4% | 0.86 |
| vol_scaling_only | 18.04% | -35.3% | 0.83 |
| plain_12_1 | 15.98% | -36.6% | 0.67 |
| v1_1_gap_earnings_exempt | 11.82% | -30.0% | 0.63 |
| inverse_vol | 11.62% | -28.5% | 0.66 |
| SPY / SPMO | 14.67% / 19.84% | -33.8% / -31.2% | 0.85 / 0.97 |

- The correction costs v1.1 about half a point a year and three points of drawdown; it still trails SPMO by ~4 points a year and roughly matches SPY with a shallower drawdown.
- Each risk overlay ALONE beats the two together (market filter only 18.6%, vol scaling only 18.0%, both 15.8%). In-sample and informational only: the shadows exist to measure this live.
- The gap exemption cut CAGR by ~4 points in-sample (11.8% vs 15.8%).
- `v1_1_no_trend_filter` (v1.1 without the below-100-day-average exclusion; human ruling 2026-10-14) was declared after this run started: not in the table; tracked live from 2026-10-15 with the gap-exemption shadow; the daily momentum card now lists every shadow's since-start return.
- **The failing-names list** came back empty on this store because BNS has NO shares figure in it (never ranked): a data gap - current filers with no shares figure are silently absent from the universe (SHOP, a 10-K filer since 2024, is one). Re-run on the plan's own data (the prep cache, dated SEC feed): next entry.

### 2026-10-14 (late night) — RULINGS: BNS trades; 18-month filer rule; data/ to 750; filter audit; gap-exemption shadow

1. **BNS trades as planned.** The universe rule is corrected for 2026-11-02 onward: a "10-K/10-Q filer" must have filed one within 18 months (548 days), point in time (`engine.current_filer`; the SEC feed now keeps every 10-K/10-Q date, cache key v2; stores built before the rule keep the old flag). Every name in the current top 500 failing it, and the sanity backtest re-run on the corrected universe: see the next entry when the job finishes.
2. **`chmod 750 ~/Agentic/data`** applied (was `drwx---rwx`, world-writable); every agentic unit runs as `agentic` (backup as root); health clean after.
3. **Filter audit, the 2026-10-15 plan** (rebuilt from the prep's own cache on the deployed code):
   - v1.1, top 50 by score: 20 below the 100-day average; 12 gap filter (>15% day in 63 sessions) - **6 of them only on earnings days ([-1,+1] of an 8-K 2.02), 6 not**; 3 pending acquisition targets; **15 not excluded = the 15 names bought** (ranks reach 50).
   - Universe: of the top 50 by score over v1's top 1,000, **26 sit outside v1.1's top 500** (SYRE, MATX, PTEN, VIAV, DOCN, FORM, TXG, DAR, IMVT, IBRX, GKOS, IOVA, PACS, AAOI, DNTH, COMP, FROG, YOU, WFRD, SKY, KLIC, SLAB, VSXY, AVT, TKR, IRDM).
   - Filer rule as built: 89 non-10-K/10-Q filers among the ~560 largest by market cap were already excluded before scoring (TSM, HSBC, ASML, NVS, RY, SAP, TD, ...; also exchange-traded notes such as GLDI/SLVO/USOI).
4. **New shadow `v1_1_gap_earnings_exempt`:** v1.1 with the gap filter ignoring moves within [-1,+1] of an 8-K 2.02 session (`Spec.gap_exempt_earnings`, false in V1 and V1.1). Tracked from 2026-10-15: the 07:30 ET prep run backfills any shadow missing from the latest plan's month on the plan's own date and data (or, mid-month, from the next session - the standing rule), dated `started`, and the reports honour that date. **Known one-month confound:** the backfill builds on the corrected filer rule, so for October it differs from the live v1.1 in two rules (the gap exemption and any name the 18-month rule removes); from Nov 2 both use the corrected rule.

### 2026-10-14 (night) — RULING: @citrini RETIRED

**@citrini retired (human ruling 2026-10-14): 2 rows from 2026-09-30 to 2026-10-14, 0 tradeable (both prefiltered `no_instrument`); retired on low volume and the measured failure of public-information sources.** Removed from the X feed (its `signals.yaml` block replaced by a dated note; its fetcher route and seen-set entry removed from the session wiring; its dispatch prior removed), so its trial is stopped and its X read quota freed; the class-2 feed bill falls from $35 to $30 a month. Its two historical rows stay in the audit log and the forward engine. The class-2 trade-caller machinery it used is still live code; its tests run on a test-only copy (`config_overrides.RETIRED_CLASS2_CALLER`).

### 2026-10-14 (night, later still) — RULINGS on the date-gated list: three sources measurement-only now; reviews kept as sample floors

- **a/b APPLIED:** Form 4, congressional (all bands) and 8-K -> research cap 0 = MEASUREMENT-ONLY. Code: a cap of 0 releases the filing from the dispatch pool at once and records it as `stage_rejection measurement_only` (forward-graded like every funnel row; the Form 4 report counts it as "capped, never researched"); no triage, no pass, no add decision. The mechanical arm sees every signal before dispatch, so the congressional control arm keeps copying; held judged positions keep their exits and reviews. Contract awards keep research (cap 6, probation sizing). **Saving: ~$2.60 a trading day** over the prior 11 trading days (8-K $1.26, Form 4 $1.26, congressional $0.07; ~$55 a month). Mechanism tests that need judged research on those sources use `config_overrides.pre_measurement_only_signals_config()`; the shipped zeros are pinned.
- **c kept** (short-dated options: 2026-10-30 or 10 resolved contracts). **d, e, f, i kept** as sample-size floors. **g VOID** (met; CLAUDE.md Build Order 7). **h @citrini:** a summary was given for a ruling (below).
- **Judged sleeve:** not reallocated; the Friday weekly card now shows its deployed vs allocation and the idle cash.
- **@citrini (for the human's ruling):** a thematic thesis caller on X (~291K followers), wired 2026-08-25 at Class 2 cadence with Opus verification, cap 3; the handle was wrong until 2026-09-30 (no trial before). Cost: $5 a month of the X feed and its read quota; no research spend yet. Since 2026-09-30: two rows (Oct 6 and 7), both prefiltered `no_instrument`; nothing researched, no forward-graded result.

### 2026-10-14 (night) — LEARNING LOOP build started (global rule; no waiting for Nov 2)

**Design (one shared layer, `src/learning/`, pure; the orchestrator - the only audit importer - hands it resolved cases):**
1. **Vocabulary (built):** a closed tag set - sector, setup, catalyst, regime, confidence band, source - and process verdicts (right/wrong x reason/luck, unclear). Code COMPUTES sector, regime (VIX >= 25 = volatile; SPY vs its 200-day), confidence band and source from the decision record; the model chooses only setup, catalyst and the process verdict, from lists, plus the narrative.
2. **Journal (built):** one append-only entry per resolved decision (trade closed; decline or veto past its grading horizon) with thesis, expected, actual, excess over SPY, process, tags, the post-mortem, model and cost; never journaled twice; tags checked against the vocabulary.
3. **Mining (built):** weekly, code only - by tag and tag pair, over the entries that TEACH (*_luck excluded); n, mean, an interval; flagged at n >= 20 with the interval excluding zero after a Bonferroni correction for every cell tested.
4. **Next:** the resolved-case feed in the orchestrator (judged trades with outcomes; declines past the forward engine's grading horizon; momentum lots and vetoes; AI-trader and execution-test closes from the lab ledgers via their own units); the post-mortem writer on the cheapest reliable model (haiku), golden replay + live round trip, cost reported; hypotheses -> shadows (<= 3 a week as concrete rule changes, auto-registered as software shadows on live prices; momentum's monthly improvement proposals are its first instance); the playbook (promotion only when the shadow beats live on post-proposal data at n >= 20 AND the human approves; rendered as fenced data; monthly re-check, automatic demotion inside the noise band with a notice); frozen baselines kept as control shadows; the weekly "What we learned this week" card.
5. **Fences:** learning imports nothing first-party (topology test); vocabulary, journal and mining are inside the scoreboard fence (no attribution, spend, P&L-total or target import).

### 2026-10-14 (night, later) — RULINGS: step 2 applied now; learning loop started now; date-gated items listed; Form 4 / congressional status

- **Step 2 APPLIED** (no-waiting rule): `risk_limits.yaml` sleeves aggressive 0.25 -> 0.10, momentum 0.15 -> 0.30, from idle cash, nothing sold. The 2026-10-15 off-cycle plan needs no rebuild (its weights are fractions of the sleeve; the engine sizes at trade time). The execution test continues at the smaller sleeve. What settled cash cannot fund on 10-15 goes in at the next session (the rebalance carries over, up to 3 sessions). The 2026-11-06 timer now reports only (`momentum_step2` applied mode). Mechanism tests sized on 15/25 moved to `config_overrides.step_one_limits()`; the shipped 30/10 weights are pinned in test_aggressive and test_momentum_gate.
- **Learning loop:** build started 2026-10-14 (see its own entry as it lands).
- **Form 4 / congressional (human question):** the "move Form 4 research to measurement-only on 10-15, hold congressional at cap 1 until the 10-27 verdict" text was a PROPOSAL for the 10-15 review and was never applied; the 10-08 redirect changed neither. Shipped today: congressional cap 1 (5 -> 1, REWORK 2026-10-06), Form 4 cap 2 (5 -> 2, same ruling), both still researched and measured.

### 2026-10-14 (night) — RULINGS: v1.1 starts OFF-CYCLE on 2026-10-15; STANDING RULE "live at the next session"; funding, golden 9/9, daily reporting

**Rulings (human):** build an initial off-cycle v1.1 plan from data through 2026-10-14 and trade it at the 2026-10-15 session at the approved 15% size, veto and sentiment running as normal; the monthly schedule is unchanged (2026-11-02 the first regular rebalance, applying the buffer rule to the holdings then held). STANDING RULE (CLAUDE.md § Go Live at the Next Session): an approved strategy goes live at the next session once its checks pass; cadence controls re-ranking, not the start; performance and every shadow are reported daily, week-to-date and since-start vs SPY and SPMO.

- **Off-cycle mechanism:** `orchestrator.yaml momentum_prep.off_cycle_rebalance_date: 2026-10-15`, honoured by the scheduled prep only while that day has not passed and its plan does not exist. The agent cannot start the production unit (no sudo), so the human runs it tonight; the 07:30 ET timer run on Oct 15 is the automatic fallback (a ~80-minute build, done near 08:50).
- **Funding found short and fixed:** settled cash a momentum buy could spend was $342 - the sweep floor held the aggressive sleeve's whole daily cap (~$24.8K) back although, with the attention source off, only the execution test trades there (one position at a time). `cash_management.aggressive_reserve_positions: 1` caps that reservation at one single-position slot (~$6.2K); no gate cap moved and every order is still cash-secured. Set it back to 5 or remove it if the attention source returns. **Flagged: a funding-mechanism change made to execute the ruling.**
- **Golden 9/9** (final prompt). Added `binary_event_summit` (PDUFA 2026-11-14; like COGT it also carries live dilution, so either reason is a correct veto - no binary-only current case was found). Replay at 7/9 first: Summit was missed because the model never searched ahead; the prompt now says "look AHEAD for anything scheduled in the next month" (PDUFA dates, trial readouts, rulings). Final: Summit and COGT both vetoed as binary_event; CAR passed this time (the boundary case has now gone both ways three times).
- **Plan card:** each name with its score, every veto with its reason, the sleeve's dollar size and weight; an off-cycle plan is titled "first plan ready"; the attachment opens with a readable table (rank, weight, score, z-scores, sector, reviews with sentiment, skipped names, problems).
- **Fills report:** `python -m orchestrator momentum-fills [--date D]` - per name target vs filled, gate refusals, sells; exit 1 while a name is under 90% filled. Scheduled on the droplet for 2026-10-15 10:45 and 15:45 ET.
- **Daily reporting (standing rule):** the session's end-of-day sends a momentum card - today, week to date (from the close before Monday) and since start, the live sleeve beside SPY and SPMO, every shadow in the attached table; the Friday weekly card switched from a rolling week to week-to-date.

### 2026-10-14 (night) — momentum prep unit installed (human); schedule verified; two fixes

- Unit and timer installed by the human at 7780ee1: weekdays 18:30 and 07:30 ET, enabled, Persistent. The next run showed 07:30 Thu because it was installed after 18:30 Wed.
- `due()` replayed against Alpaca's real calendar for all 32 weekday firings from 2026-10-15 to 2026-11-03: exactly two act - **Fri 2026-10-30 18:30 ET builds the November plan** (rebalance 2026-11-02, data through 10-30); Mon 2026-11-02 07:30 ET is the catch-up (a no-op when the plan exists). Every other firing exits 0 after one read-only calendar call; a live run today changed no file under data/, data-lab/ or the cache.
- **Fix 1:** the prep built its alerter before loading `.env`, so in production its plan card AND its failure card would have been silently disabled. `.env` now loads first.
- **Fix 2:** the session engine cached a missing plan for the whole month at its first look (10:00 ET); a late catch-up (the morning build takes ~80 minutes on a fresh cache, ~07:30-08:50) would have been ignored if it finished after 10:00. It now looks every tick until a usable plan loads; a rejected plan is re-read only when the file changes.

### 2026-10-14 (evening) — RULING: AI-trader gross cap stays on face; leverage watch at 150% / 130%

The 100% gross cap stays on FACE value for the AI-trader account (confirmed). New: an URGENT card when leverage-adjusted gross passes 150% of NAV, once per crossing, re-armed below 130%; no blocking on that figure. Checked every tick after the gate is rebuilt; the armed flag lives in the account's engine state (`leverage_alert_armed`), and each crossing and re-arm is a ledger event. The card (yellow, #urgent) names the four largest leverage-adjusted contributors; its alert key is unique per crossing, so the 4-hour resend window cannot swallow a second crossing. At 138% today it is armed and silent.

### 2026-10-14 (late) — RULINGS on the audit: log redaction; leverage measured, not blocked; main account 1x / no shorting; alert ledger; Spaces prerequisites

1. **Webhook logging fix (approved):** `execution/logredact.py` redacts every log record at the record factory - Discord webhook tokens, ntfy topics, token-like query values - installed when the `execution` package loads; alert failure details are redacted before the status file. Old journal lines keep the old token until it is rotated (human: not urgent).
2. **AI trader leverage: ALLOWED, MEASURED.** Each entry records its signed factor and a tag; gross is reported at face and leverage-adjusted (snapshots, `lab status`, end-of-day card); the scoreboard splits leveraged/inverse-ETF trades from the rest (trades opened before tagging take the table's factor). **Today's gross: face 59%, leverage-adjusted 138% of equity** (SOXS and SQQQ at 3x). The 100% cap therefore keeps enforcing on FACE (`gross_basis: face`) - the human decides whether it should be leverage-adjusted for this account. No position was touched.
3. **Main account:** max_margin_multiplier 1 and no_shorting true via the API; read back confirmed (account multiplier 1, shorting_enabled false).
4. **Alert ledger:** every card attempt - delivered, failed with reason, refused (not configured, rate-limited, queue full) - is a JSON line beside each process's status file; `python -m orchestrator alerts [--days N]`. **The failed Oct 12 urgent card** (11:31 ET): the legacy text alert "ERROR: Class2CongressionalScanner failed to poll: QuiverError: Quiver congress feed returned HTTP 500"; SMTP was the only configured transport then (Discord and ntfy came later that day) and the droplet blocks outbound SMTP.
5. **Before Saturday:** a Spaces subscription ($5/month, 250 GiB included; the backups need ~1 GB), one bucket in NYC3 and one Spaces access key (shown once); generate the backup passphrase on the day. A pre-reboot snapshot is ~$0.06/GB/month (~7 GB used: ~$0.40/month while kept).

### 2026-10-14 (afternoon) — FULL SYSTEM AUDIT (human request): 7 of 13 pass; two changes made as instructed (AI-trader gross cap; lab broker 1x / no shorting)

```
FULL SYSTEM AUDIT - 2026-10-14 (13:00 ET). PASS / FAIL per line.

ACCOUNTS
1  PASS  Main: equity $99,557, cash $28,810, 35 positions, kill switch clear (2.0% below its $101,577 high), no halt; last order 12:30 ET today (the momentum round trip; the last system order was an AAPL buy, cancelled 12:23 ET).
         Ladder: equity $97,632, cash $476, 3 positions (SPY, SSO, QLD), no kill switch by ruling (-25% alert; now 2.4% below its high), no halt; last order 10:00 ET today.
         AI trader: equity $99,720, cash $41,497, 4 positions (SOXS, SQQQ, XLE, a BAC put), kill switch clear (1.4% below its high), no halt; last order 09:46 ET today.
2  PASS  Ladder Oct 13: 4 of 4 orders filled. The run logged "incomplete" (leftover gaps above the $25 minimum) and the same October rebalance finished Oct 14 with 3 top-ups (~$270). Its run card reached #reports at 10:00 ET (HTTP 200). The 10:20 check ran (exit 0); that card's own delivery is not logged (see 9).
3  PASS  AI trader, 2 sessions: 18 ideas, 7 refused (5 no usable option contract, 1 over the premium budget, 1 gate daily-deployment cap); 11 entries (8 filled, 3 option entries unfilled); 7 closed (3 stops, 3 unfilled, 1 expiry close); 4 open. Model spend $0.86 (Oct 13) and $0.49 (Oct 14, 3 of 5 scans) against the $3 cap.
   FLAG  SOXS and SQQQ are 3x leveraged inverse ETFs (~20% of equity each). The 2026-10-09 ruling cleared leveraged ETFs for the ladder account only. Not changed: needs a ruling.
4  DONE  Per-position caps already existed, tighter than 25%: stocks 18.75% of NAV, option premium 2.5% - kept. No explicit gross cap existed: added 100% of NAV (commit e0865ce, live from the next AI-trader session). Gross today: 58%.
5  DONE  Ladder and AI trader set to max margin 1x and no shorting via the API; read back: max_margin_multiplier 1, no_shorting true, account shorting_enabled false. Main (read only, not asked): multiplier 1, no_shorting FALSE at the broker - recommend setting it too.

SERVICES
6  FAIL  agentic-backup.service fails every night (exit 203): its second step /usr/local/bin/agentic-push-backup was never installed. The on-box tarball step still works. Every other agentic-* unit: enabled, last result success, next run armed (paper and AI-trader show their next run after today's session ends). agentic-rh-refresh.timer is a spent one-shot from Aug 27. agentic-contracts is not installed (not needed, see 8). The momentum prep unit awaits your install.
7  PASS  Execution test: session 3 of 20 today. Daily cards for sessions 1 and 2 reached #reports (09:59 ET Oct 13, 10:01 ET Oct 14). No fills yet (no band crossing).
8  PASS  Contract awards are recorded by the paper session itself. Last 5 sessions: Oct 8: 12, Oct 9: 8, Oct 12: 2, Oct 13: 0, Oct 14: 7 (Oct 13's zero follows the Oct 12 federal holiday: no DoD announcements).
9  FAIL  No per-card send log exists (the alerter keeps only last success / last failure), so this list is reconstructed from service logs:
         #reports, delivered (HTTP 200): Oct 13 09:59 exec-test daily; 10:00 ladder run; 16:00 main day; 16:00 AI-trader day. Oct 14 10:00 ladder run; 10:01 exec-test daily. Check cards (ladder-day1 Oct 13 10:20, ai-trader-day1 Oct 13 16:05, a scheduler self-test today 12:49) ran with exit 0; delivery not logged.
         #urgent: nothing delivered in 3 days; one card FAILED Oct 12 11:31 ET (a Quiver feed error; the old urgent webhook, before the new one was made).
         Friday weekly: scheduled Fri Oct 16 17:00 ET; runs the weekly report, then the lab scoreboard card with its table attached.

INFRASTRUCTURE
10 FAIL  Backups: nightly 01:07 UTC tarball of data/ and data-lab/ to /var/backups/agentic (14-day retention); last success 2026-10-14 01:07. NOTHING is stored off the droplet (no ~/.backup_env, rclone not installed, push script not installed). Steps: ops/vps/RUNBOOK-reboot.md section 6.
11 FAIL  No swap. Disk: 17 GB free of 24 (29% used). Memory during today's session: ~450 MB available of 961 MB (paper session 153 MB, peak 170; AI trader 58 MB); committed 72-80%. Runbook 2b adds 2 GB swap.
12 FAIL  45 updates pending (security pocket: python3-jwt, python3-urllib3) and a reboot required since Oct 14 06:53 (libc6; kernel 6.8.0-147 installed, 6.8.0-124 running, 55 days up). Runbook: ops/vps/RUNBOOK-reboot.md; post-checks: ops/vps/post_reboot_check.sh (dry-run tested today: only the two expected pre-reboot FAILs).

SECURITY
13 FAIL  Every key verified 2026-10-14 17:04 UTC (read-only calls; names only): all Alpaca pairs, Anthropic, both Discord webhooks, Finnhub, Quiver, X, ntfy PASS; Gmail SMTP UNVERIFIED (outbound SMTP is blocked on the droplet).
         Rotated since 2026-10-12: .env was last modified 2026-10-12 21:00 UTC, so nothing has changed since. The Discord webhooks were created 10-12 20:22 / 20:25 UTC. No exposed values appear in this machine's transcripts, so which keys leaked cannot be checked here; treat all as unrotated.
         NEW: httpx logs every Discord POST with the full webhook URL (its secret) into the system journal. This audit's own log search printed most of the #reports webhook token into the chat. Rotate DISCORD_WEBHOOK_REPORTS regardless; a one-line fix (httpx logger to WARNING) awaits approval.
         Rotation order, one step each: RUNBOOK-reboot.md section 3.
```

Disclosure: the item-9 log search printed most of the #reports webhook token into the session; the token itself is not written here. Added: ops/vps/RUNBOOK-reboot.md, post_reboot_check.sh, verify_keys.py (8cb9ecb).

### 2026-10-14 — RULINGS: v1.1 goes live (top 500); veto settings approved; squeeze/meme and accounting golden cases; the global LEARNING LOOP rule

**Rulings (human, 2026-10-14):**
1. **Go live 2026-11-02 with v1.1 = v1's rules on the top-500 universe.** The original v1 (top 1,000) becomes a shadow (`v1_top_1000`). **The switch was made AFTER the sanity backtest** (v1 8.55% vs top_500 16.35% CAGR, 2017-03 to 2026-10), **justified by prior evidence: broad momentum lagging large-cap momentum in the live fund records. SPMO is the binding comparison: if v1.1 trails SPMO after 12 months, the human will consider replacing the sleeve with SPMO.** Recorded so the choice can never be read as an unflagged in-sample pick: the top-500 number that motivated it is in-sample on the same data.
2. Veto request settings approved: 3 searches, the plain search tool, a 300-second timeout.
3. Before entries go live: golden cases for the squeeze/meme and accounting categories, and a rerun.
4. The human installs the prep unit after the deploy; entries stay off until the round trip passes and a reviewed commit switches them on.
5. GLOBAL RULE: the learning loop (journal, pattern mining, hypotheses as shadows, an evidence-gated playbook, process vs outcome, the scoreboard rule, frozen controls, a weekly card) - recorded in CLAUDE.md § Learning Loop. Build after the first live rebalance unless interleaving is warranted.

**v1.1 in code:** `momentum.rules.V1_1` (= V1 with universe 500), `LIVE = V1_1`; the prep decides on `LIVE`. Shadows: `v1_1_no_veto` (measures the veto), `v1_top_1000` (the original v1), the declared top-1,000 variants unchanged; `top_500` retired (it is v1.1 without the veto). **Open, flagged:** the declared variants (inverse_vol, market_filter_only, vol_scaling_only, plain_12_1) are still top-1,000 variants of v1; moving them to top 500, so each varies one thing from the live spec, is a one-line change if the human wants it.

**Golden (8 cases; the replay runs the production client with the approved settings, PYTHONPATH=src from the scratch copy, module path printed):**
- New: `meme_spike_amc_2021` (as of 2021-10-01, 12-1 +900%) and `accounting_smci_2024` (as of 2024-11-01, 12-1 +75%, EY resigned 2024-10-30). **Historical, by necessity:** no clean current example existed (GRML, APLD, NBIS, KSS, FLWS screened: negative 12-1 or an earnings-driven move). `as_of` pins the prices; the model's searches can see the aftermath, which cannot help it fake the category.
- Prompt changes this round: the twelve-month search window is tied to the "Data through" date; `squeeze_or_meme_spike` now requires the rise to be STILL built on the squeeze ("a squeeze that has fully reversed is not a reason") - prompted by replay 5 vetoing CAR (12-1 -19%) for the April squeeze, which is not what any momentum in it is built on.
- Replay 5: 7/8 (CAR vetoed). Replay 6, final prompt: **8/8**, $0.98. **CAR is a boundary case** - it has gone both ways across replays (3: no veto; 5: veto; 6: no veto); watch it if it recurs.

**Later 2026-10-14:**
- **Order-path round trip PASSED live** (12:28 ET, main paper account, `python -m orchestrator momentum-roundtrip` from the scratch copy with PYTHONPATH=src, module path printed): a one-name plan bought 1.496 F at 11.96 (the account trades fractions; "one share" in the design became 1.5 shares' worth by the 1.5x sizing) through the engine, the gate's momentum path (entries on in-process only) and the adapter; an empty next-month plan replayed the lot and sold it at 11.95; every check passed (decision strategy/sleeve, approval, both fills, the momentum_rebalance exit, the outcome, the sleeve flat). The trade is in the scratch audit, not the book's log (the guard); the session did not restart in the window, so no unmanaged alert.
- **Entries switched ON** by its own commit (`risk_limits.yaml momentum_sleeve.entries_enabled: true`). Effect from the next session: the sweep holds the sleeve's undeployed allotment (~$15K) in cash, so SGOV is unswept for it now - about $25 of yield before 2026-11-02, and the cash is settled by rebalance day. Nothing trades without a plan; the first plan is made the evening of 2026-10-30.
- **Weekly momentum card** (`orchestrator/momentum_report.py`, in the Friday weekly): the live sleeve by Modified Dietz on the invested book (windows from the prior close; inception = the plain return on what went in), every shadow and "v1.1 modelled" as software books at the close with 10 bp a side, SPY and SPMO; the table attached. **Flagged:** cash held back by vol scaling is outside the live return (it is a return on what was invested).
- **Step 2:** `python -m orchestrator momentum-step2-report` (applies nothing; exit 0 only when the execution test has run all 20 sessions and holds nothing), scheduled as a one-shot droplet timer for 2026-11-06 16:45 ET. A transient timer does not survive a reboot (flagged; re-run `ops/vps/schedule_check.sh` if the droplet restarts).
- **Monthly improvement proposals (momentum item c) - folded into the learning loop, not built standalone.** They are step 3 of the new global rule (hypotheses written as concrete rule changes, auto-registered as shadows). The first maintenance card falls due with the December plan (2026-11-30), after the loop's build starts on 2026-11-02, so folding costs no month. No reason found to interleave the journal earlier: post-mortems can be written retroactively from the audit log, so nothing resolving before then is lost.

**RULINGS 2026-10-14 (second):** (1) the declared shadows (inverse_vol, market_filter_only, vol_scaling_only, plain_12_1) move to the top-500 universe, each one rule away from v1.1 (pinned by test); v1_top_1000 stays as the universe comparison. (2) Scheduled checks are installed, persistent user timers (`schedule_check.sh` rewritten: unit files in ~/.config/systemd/user, Persistent=true, the command in ~/checks/bin/NAME.sh; self-tested live), and the two transient ones (the 16:15 deploy, the 2026-11-06 step-2 report) were converted - the human reboots the droplet this weekend. Every agentic-* system timer was already installed, enabled and Persistent=true. (3) Folding the improvement proposals into the learning loop: approved. (4) CAR stays in the golden set, marked a boundary case in the file; the stale coverage comment there was corrected.

### 2026-10-13/14 — MOMENTUM: sanity backtest RESULT (v1 trails SPY and SPMO); a data defect found and fixed; session engine, monthly prep and the AI veto BUILT; veto golden 6/6 (after two honest re-specifications); prep dry run end to end

**1. Sanity backtest (informational, not decisive), Alpaca daily data 2016-2026, delisted names included, 0.10%/side costs, 2017-03 to 2026-10-13.** Corrected run (after the data fix in 2), in `~/research-data/momentum-v2/report.txt`:

| variant | CAGR | max DD | vol | Sharpe |
|---|---|---|---|---|
| v1 (no veto) | 8.55% | -36.6% | 23.0% | 0.47 |
| inverse_vol | 5.26% | -35.0% | 21.2% | 0.35 |
| top_500 | 16.35% | -26.5% | 21.3% | 0.82 |
| market_filter_only | 10.67% | -36.2% | 24.6% | 0.54 |
| vol_scaling_only | 11.67% | -35.5% | 25.5% | 0.56 |
| plain_12_1 | 11.18% | -49.0% | 29.9% | 0.50 |
| X thread (top-500 proxy) | 3.01% | -97.0% | 80.2% | 0.44 |
| SPY | 14.80% | -33.8% | 18.0% | 0.86 |
| SPMO | 20.10% | -31.2% | 21.0% | 0.98 |
| MTUM / QMOM / RSP | 16.30 / 11.83 / 11.07% | | | |

- **v1 trails SPY by ~6.3 points a year and SPMO by ~11.5, with a deeper drawdown than either.** Calendar years: v1 beat SPY in 2017, 2018, 2023 and 2024 and lost in 2019, 2020, 2021, 2022, 2025 and 2026 YTD. It would fail every clause of the original Phase 2 success test (beat SPY and SPMO; max DD under 35%).
- The 500-1,000 band is where it loses: top_500 (same rules, top 500) is 7.8 points a year better than v1 and roughly equal to SPY.
- The window has no prolonged crash and no momentum crash (flagged in the report).
- **For the human, not decided here:** the approved plan runs v1, unchanged, in paper from the first trading day of November. Nothing in the build blocks a different choice (top_500 is a declared shadow; v1 is frozen and only a ruling replaces it).

**2. Data defect: dormant prints (found by the backtest's own X-thread line, LINE "+32,901%").** Alpaca serves flat daily bars for delisted tickers that trade OTC or not at all: LINE (Linn Energy) sat at 0.1616 from 2016-06 to 2024-07, then Lineage listed under the symbol. The 20-session gap test never saw a gap, so the new company inherited a +44,000% "move" (GPOR, CBL, WW, SN and others likewise; 982 of 6,367 segments had a single-day adjusted move over +100% or under -75%). **Fix (`feeds.drop_flat_runs`, applied in `store.build`):** a run of 10+ identical raw closes is blanked after its first day, so a long dormancy is a gap and a reused ticker splits. 156,126 closes blanked; reused-ticker segments dropped 71 -> 468. Effect on v1: 7.76% -> 8.55% CAGR (v1's holdings were real momentum names - APP, PANW, VRT, PLTR, AXON - not artifacts); the X thread's 2025 pick becomes APP (+713%, real). About 950 large single-day moves remain, almost all micro-caps outside the top-1,000 universe; no rule was added for them (that would change v1 - flagged).

**3. Built (all paper-inert until a plan exists and `momentum_sleeve.entries_enabled` flips):**
- `orchestrator/momentum_sleeve.py` (deployed 30e62e2): executes `data/momentum/plan-YYYY-MM.json` from 10:00 ET on its rebalance day; sells first, then buys in rank order; one working order; stale orders re-priced after 120 s; buys spend settled cash above every other sleeve's part of the sweep floor; kill switch or entries off stop buys, never sells; a short-funded month closes after 3 sessions (ERROR); a plan not started within 7 days is skipped. Restart: lots replay, holdings seed into `("momentum", sym)`.
- `orchestrator/momentum_prep.py` + `python -m orchestrator momentum-prep`: builds the data (7 years, fresh dated cache), decides on `engine.live_view` (the calendar gains the rebalance day, the arrays do not: a lookahead is an IndexError; test proves the live decision equals the backtest's), vol target from v1's simulated 3-year book (no veto - flagged), the veto loop (a vetoed slot goes to the next rank; the replacement is reviewed), sentiment for every name (logged), every shadow with its own held list and book, the X-thread pick each January, SPMO. Writes detail and shadows first, the plan last. Cards: plan ready (green/yellow), prep failed (red).
- `orchestrator/momentum_veto.py`: the prompt and the `momentum_review` tool. **Categories exactly the ruling's** (pending acquisition, single binary event, squeeze or meme spike, accounting issue, dilutive offering). A first draft had "one_off_spike / accounting_or_fraud / distress_or_delisting" - it added distress (not in the ruling) and missed binary events and dilutive offerings; corrected before any replay was counted. A held name is never vetoed (`Review.applies`); a failed or malformed review never vetoes.
- Unit `ops/vps/agentic-momentum.{service,timer}` (NOT installed: the human's): weekdays 18:30 and 07:30 ET; the command acts only when a month turns.

**4. Request path (CLAUDE.md § LLM Request-Path Changes) - FOR HUMAN REVIEW.** The reviewer runs the production client and pinned model (`claude-sonnet-4-6`, class_3 tier, report T=0) with three changes, the lab's 2026-10-10 precedent: **3 searches** (class_3 allows 1; the first replay missed a signed deal and the twelve-month story on one search), the **plain search tool** `web_search_20250305` (the dynamic-filtering tool hung the second replay for 35+ minutes), a **300 s timeout, one retry**. Production research config is untouched (test pins it). Hard cap $8 a run; about $0.13 a review.

**5. Golden replay (`python -m orchestrator momentum-veto-golden`, `config/golden/momentum_veto.yaml`), run from the scratch copy with PYTHONPATH=src, module path printed.**
- Replay 1 (one search, 3-month search window): 3/5 - missed the PTC deal, misread the CAR squeeze window.
- Replay 2 (hung, dynamic search tool): stopped.
- Replay 3 (plain tool, 3 searches, 12-month window): 4/5. **CAR re-specified:** its 12-1 return is -19% - it is not a momentum entrant and the April squeeze round-tripped; the case had been written expecting a veto, which was wrong on the facts. Re-specified to "no veto" with the reason in the file.
- Replay 4 (the ruling's categories; a binary-event case added: COGT, PDUFA 2026-11-30): 5/6. The model vetoed COGT under dilutive_offering, citing the $400M ATM of 2026-08-10 - verified on EDGAR (424B5). **Case widened** to accept either real event, dated in the file. Under the final cases: **6/6**, spend $0.76.
- No live case exists yet for squeeze_or_meme_spike, accounting_issue (beyond category definitions); added by dated edits when real examples exist.

**6. Prep dry run (live round trip of the whole path; non-production, writes to scratch):** rebalance 2026-10-14, data through 2026-10-13, peak memory 493 MB, 11 minutes from cache (a fresh monthly fetch adds about an hour). 15 names at exposure 1.0 (MATX, IEX, PTEN, DAR, IBRX, TGT, PACS, GKOS, FROG, NUE, CNC, CPAY, NDSN, VSXY, AVT; ranks reach 47 because many top names fail v1's exclusions), 15 reviews, no veto, $1.91. These reviews ran the pre-correction categories; the corrected prompt's round trip is replay 4.

**7. Pending:** deploy (after the close); the human installs the momentum unit; the order-path round trip in the main account (one share bought and sold through the momentum gate path) and then `entries_enabled: true` by a reviewed commit; the weekly momentum line vs SPY and SPMO with the shadow table; the monthly maintenance proposals (item c); step 2's one-shot timer.

### 2026-10-13 — MOMENTUM BUILD, PRE-REGISTERED (replaces items 8 and 9); Phase 0 data report

**Pre-registration (human ruling 2026-10-13, recorded verbatim in substance before any data is bought or any return computed).**
- **Phase 1 (the X thread):**
  - Hold the single top prior-year S&P 500 gainer, rebalanced each January, 2012 to now and as far back as data allows.
  - Report CAGR, max drawdown, and the share of the gain from the best 3 years.
  - No stops, no tuning. Not a strategy candidate.
- **Phase 2 universe and score:**
  - Universe: top 1,000 US stocks by point-in-time market cap, price > $5, delisted names included.
  - Score: 50% residual 12-1 month momentum (net of market and industry; industry from our own universe) and 50% earnings-announcement momentum (sum of [-1,+1]-day abnormal returns around each earnings release over the past 12 months, dates from 8-K item 2.02). Before earnings-date coverage begins: residual momentum only, flagged.
  - Exclusions:
    - any single-day move > 15% in the past 3 months (the Clenow gap filter);
    - pending acquisition targets, where merger data covers the date;
    - below the stock's own 100-day average.
- **Phase 2 portfolio and risk:**
  - Top 15, with a buffer (buy at rank <= 15, sell at rank > 30); sector cap 30%; monthly rebalance.
  - Risk (A): no new buys while SPY is below its 200-day average; existing holdings run to their exits.
  - Risk (B): vol scaling to the book's own trailing 3-year average vol, capped at 1x. No margin.
- **Phase 2 declared variants, nothing else:**
  - weighting {equal, inverse-volatility} x risk {A, B, A+B} x universe {top 500, top 1,000} = 12 variants.
  - Every one is reported. The deflated Sharpe of the chosen variant counts all 12 plus Phase 1.
- **Phase 2 test and success:**
  - Choose on the earliest half of the survivorship-free data; judge on the latest half, untouched.
  - Benchmarks: SPY, RSP, MTUM, SPMO, QMOM (live fund records where they exist).
  - Success, on the judged half after costs and before tax: beats SPY and SPMO on CAGR; max drawdown under 35%; deflated Sharpe significant at 5%; positive excess in each subperiod. After-tax reported alongside.
- **Phase 3 (only if Phase 2 passes):**
  - Live paper, in its own paper account.
  - The LLM adds two legs, logged separately: a veto on new entrants, and a 6-month news-sentiment tie-breaker.
  - Neither leg is backtested (model training data contains hindsight).

**Phase 0 — data (read-only probes 2026-10-13; nothing bought).**
- **a. Current coverage:**
  - Alpaca daily bars start 2016-01-04 for every name. There is nothing before 2016: LEH has no bars at all.
  - Delisted names are kept back to 2016 (TWTR to 2022-10-27, XLNX, ATVI, SIVB, FRC, CELG to 2019-11-20, YHOO to 2017-06-16). The asset master lists 14,387 active and 19,170 inactive US equities.
  - **Histories are keyed by ticker, not by company:** BBBY runs on to 2026-08-14 because Beyond Inc. took the ticker in 2025 (the same defect as the Quiver ticker breaks).
  - Point-in-time shares before 2009: **none**. SEC XBRL share counts begin 2009-2011.
  - Historical S&P 500 membership: **none**.
  - So current data is NOT survivorship-free in the sense Phase 1 and Phase 2 need. Phase 1 waits for Phase 0.
- **b. Sharadar:**
  - **Personal-use** plans, bought direct from sharadar.com: the full-history Bundle is $69/month or $499/year. It covers prices (1998+), fundamentals with point-in-time filing dates (1998+), S&P 500 constituents (1957+), actions and delistings, 8-K events and insiders. ETF prices are a separate Prices dataset; the Prices plan includes funds.
  - Access is the Nasdaq Data Link API or bulk download; either works from Linux.
  - **Licence:** the Personal Use License is for "a natural person acting in an individual capacity only". Use "for an employer, client, partner, colleague, firm, fund" requires a commercial licence through Nasdaq, at a quoted price. **The human decides which applies.**
  - Norgate (alternative): US Platinum $630/year (prices from 1990, delisted names, historical index constituents) or Diamond $787.50/year (from 1950). Its updater (NDU) is a Windows desktop app; the `norgatedata` Python package reads its local database, so it would need a Windows machine or VM. It cannot run on the droplet.
- **c. Earnings dates (EDGAR):**
  - The submissions API carries `items` and `acceptanceDateTime` (to the second) for every 8-K: IBM, AAPL and KO each have item 2.02 from October 2004, when item numbering began on 2004-08-23. Before that, earnings releases were item 12 (2003-03-28 to 2004-08-22) and are inconsistent earlier.
  - The quarterly full index lists 8-Ks (22,895 in 2004Q3) but not their item numbers. Per-company submissions pages give both items and timestamps (about 3,000 companies over the history, inside SEC's 10 requests/second).
  - **The acceptance time decides the event day:** a filing after the close belongs to the next session's [-1,+1] window.
- **Consequences for the test, stated now (resolved later by the human, not by me):**
  - With Sharadar full history, survivorship-free data runs 1998 to now. The halves are about 1998-2012 (choose) and 2012-2026 (judge). The earnings leg starts in 2004, so the choose half is mostly residual-momentum-only, flagged as the spec says.
  - SPMO (live from 2015-10) and QMOM (2015-12) cover only part of the judged half; MTUM starts 2013-04.
  - Open question for the human: compare against SPMO's live record only (the stricter, literal reading) or against its index backfill.
- Droplet: 961 MB RAM and 18 GB free disk. Full-history Sharadar prices are tens of millions of rows; they would be stored partitioned on disk and read out-of-core, never loaded whole, under the research-job memory cap.

### 2026-10-12 (late) — every Discord message is a plain-English card (embed); six SAMPLE cards sent for review

- **Built and deployed (552e841): `execution/cards.py`.** Each message is a card rendered as a Discord embed:
  - colour by status: green good, yellow worth a look, red action needed;
  - title "[Account]: [what happened], [nothing to do | action needed]";
  - 3-6 human lines: whole dollars, one-decimal percents, SPY beside every return;
  - a red card ends with "What to do: Tell Claude Code: ...";
  - detail goes in an attached .txt; mentions are disabled;
  - ntfy and email get the same card as text.
- **Every send site was converted:**
  - main book: errors, cost and usage tripwires, guard events, breaker, halt, unmanaged positions, pending orders, kill switch, exits, first entries, close, weekly;
  - paper lab: kill switch, drawdown, guard events, cycle failures, scoreboard, and the **new** ladder rebalance report and AI-trader end-of-day card;
  - the **new** execution-test daily card (from its morning report);
  - the check runner.
- **Rules enforced by tests:** `tests/test_cards.py` holds all 24 card variants to the rules, and `tests/test_lab_reports.py` builds the lab's cards from ledgers. Suite 1,595 passed, 13 skipped.
- **Samples, all delivered by Discord, titles prefixed "SAMPLE -":**
  - #urgent: the AI trader kill switch (red);
  - #reports: the ladder rebalance (green), AI-trader end of day (yellow, one problem), execution-test session (green), server check (green), weekly scoreboard with the table attached (green).
- **Waiting on the human's review** of the look before anything else changes; the cards are live from the next send.
- **Card review (human ruling 2026-10-12): KEEP DEPLOYED, with two changes, both made:**
  1. **Three verdicts:** green "nothing to do", yellow "worth a look", red "action needed". A yellow card opens with exactly one "Worth a look: ..." line saying what (a yellow card cannot be built without it, and no other card can carry one).
  2. **Model spend in dollars and cents against the cap** ("$1.85 of $3 daily cap"); the main book's research spend likewise. The whole-dollar rule is for trading P&L only.
  - Cleaned error text with the raw text attached: approved.
  - Suite 1,596 passed, 13 skipped. The yellow AI-trader end-of-day sample was re-sent to #reports.
- **Card polish (human ruling 2026-10-12):**
  1. **The yellow line names the actual issue in plain words.** `cards.explain` translates every problem message the engines log (gate refusals with a reason per refusal code, broker refusals, unfilled orders, missing prices, missed decisions, model-pass failures, book mismatches, crashes) into a sentence, ranked by importance. The line names the most important one, then "plus N more in the attachment". No counts or "problem(s)" pointing at the attachment; plurals are real ("1 position", "2 positions").
  2. **Percents drop a trailing ".0"** ("25%", "+1%", "0%"), also in cleaned error text.
  - Suite 1,613 passed, 13 skipped. Yellow AI-trader and ladder samples were re-sent to #reports.



### 2026-10-12 (night) — Discord is the primary alert channel; #urgent live, #reports webhook INVALID (fell back to ntfy)

- **Built (7ab87f2):** `execution.alerts` tries Discord first, then ntfy, then SendGrid, then SMTP.
  - **Routing:** URGENT goes to `DISCORD_WEBHOOK_URGENT`; DAILY (daily and weekly reports, check passes) goes to `DISCORD_WEBHOOK_REPORTS`.
  - **Format:** a bold title, then the body in a code block. Over 2,000 characters, the full text goes as an attached `.txt` with a preview; the lab scoreboard always attaches `scoreboard-<date>.txt`.
  - **Safety:** mentions are disabled, and webhook URLs never appear in errors or the status file.
  - **Fixes:** the check runner now loads `.env`, so checks reach the channels. Tests in `tests/test_alerts_discord.py`; suite 1,560 passed, 13 skipped.
- **Live tests:**
  - URGENT test: delivered by Discord to #urgent.
  - DAILY test, and the real scoreboard (2,080 characters, with attachment): Discord refused both, and they were **delivered by ntfy** (the fallback worked).
  - Cause: Discord answers the #reports webhook with **401 "Invalid Webhook Token" (code 50027)**. The URL has the right shape (discord.com/api/webhooks, https, no whitespace), so the token part is wrong: truncated, or the webhook was regenerated or deleted after copying.
  - Fix: the human re-copies the #reports webhook URL into `.env`; then re-send the two #reports tests.

### 2026-10-12 (evening) — lab timers enabled; ladder's first run was snapshot-only; ntfy push alerts live

- **Ladder, 16:10 ET** (first timer run, minutes after the human enabled it):
  - The ledger shows `account_pinned`, three `rung_funded` events ($33,333.33 each), one $0.01 `cash_adjustment` (the funding split's rounding) and one `snapshot`, with no `order` events.
  - The broker shows 0 positions, 0 open orders, 0 orders ever placed, $100,000 cash.
  - Run log: "2026-10 rebalance due; outside the trading window".
  - `data-lab/ladder` carries `owner=agentic-lab-ladder`.
  - Next run is 10:00 ET 2026-10-13: inside the 09:45-15:30 window, October not yet marked rebalanced, so that run does the first rebalance.
- **AI trader:** its timer is enabled; first session 09:20 ET 2026-10-13.
- **Server-side checks queued:** `check-ladder-day1` at 10:20 ET and `check-ai-trader-day1` at 16:05 ET (systemd user timers; results in `~/checks/`).
- **Alerts.** No alert had been delivered: SMTP egress is blocked and `SENDGRID_API_KEY` is absent. ntfy push is now the first transport (`execution.alerts`, 8ef8575):
  - JSON publish (UTF-8 titles); URGENT at priority 5, DAILY at 3; bodies cut under 4 KB; a failed push falls through to SendGrid, then SMTP.
  - `NTFY_TOPIC` (an unguessable `agentic-…` name) is appended to the server `.env`.
  - A live test push was delivered and read back from ntfy.sh.
  - Processes pick it up at their next start; the main session and both lab units start fresh tomorrow.
  - The topic name is the only secret on the public ntfy.sh server; anyone holding it can read the alerts.

### 2026-10-12 — ladder dry run PASSED; AI-trader round trip PASSED; price anchoring BUILT (golden 5/5); checks move to the droplet; AI trader ENABLED (its timer is the human's); CORRECTION to three golden replays

**Setup verified (15:05 ET):** all four lab key names are in `.env`; `agentic-lab-{ladder,ai-trader}.{service,timer}`, `agentic-weekly.service` and `agentic-backup.service` are installed and match the repo; both lab timers are disabled.

**Accounts** (read-only; account numbers shown by their last 4 characters):

| Account | Number | Mode | Cash / equity | Positions | Margin multiplier | Shorting |
|---|---|---|---|---|---|---|
| Main | …1584 | paper, active | | 34 | 1× | off |
| Ladder | …IAIL | paper, active | $100,000 / $100,000 | 0 | 2× | on |
| AI trader | …50VV | paper, active | $100,000 / $100,000 | 0 | 2× | on |

All three are distinct, and the lab accounts are flat. The lab accounts' 2× margin and shorting are broker defaults. The code cannot express either (schema and gate), and the lab gates use cash only, but tightening the broker setting to 1×, no shorting is recommended defence-in-depth.

**Ladder dry run (15:05 ET, live IEX quotes 0–1 s old, nothing submitted).** Each rung is funded with $33,333.33. Planned buys:

| Rung | Symbol | Shares | Limit | Mid | Notional |
|---|---|---|---|---|---|
| 1.5× SPY | SPY | 21.290706 | 778.90 | 777.33 | $16,583.33 |
| 1.5× SPY | SSO | 230.132274 | 72.06 | 71.90 | $16,583.33 |
| 2× SPY | SSO | 460.264548 | 72.06 | 71.90 | $33,166.66 |
| 2× QQQ | QLD | 341.677792 | 97.07 | 96.865 | $33,166.66 |

No faults.

**AI-trader order-path round trip (15:06 ET, `lab roundtrip ai-trader` from the deployed checkout, writes scratch).** Adverse slippage vs the quote mid:

| Order | Fill | Limit | Mid | Slippage | Fill time |
|---|---|---|---|---|---|
| Buy 1 SPY | 777.27 | 778.83 | 777.26 | +0.1 bp | 2 s |
| Sell 1 SPY | 777.26 | 775.70 | 777.275 | +0.2 bp | 2 s |
| Buy 1 SPY261013C00777000 (1 DTE) | 1.71 | 1.71 | 1.695 | +88.5 bp | 20 s |
| Sell it, first try | unfilled (cancelled) | 1.72 | | | 30 s |
| Sell it, re-priced | 1.70 | 1.68 | 1.695 | −29.5 bp | 2 s |

- The first sell sat at a bid that the indicative option feed showed but the paper venue would not fill.
- No faults; the account ended flat in SPY.

**Price anchoring (human ruling 2026-10-10, third): BUILT.**
- **The model gives distances, not prices:** `stop_pct` and `target_pct` (positive, % of entry) plus an optional `price_seen`; the tool can no longer carry an absolute level.
- **Levels come from the live mid at order time,** rounded so neither is nearer than asked (`lab.ai_trader.levels`).
- **Every idea logs an `anchor_check`:** the live mid, plus the gap to `price_seen` and to every $-figure in the thesis. It is logged and never used.
- **Validation** is on the distances (stop 1–25%, target ≥ 1.0 × stop).
- **Golden replay, run on the code under test** (`PYTHONPATH=src`, module path printed: `scratch/labtest/src/lab`): **5/5 PASS, $0.586**. All 9 ideas came as distances; `price_seen` was given on 2 (JPM 334.98, UNH 374.94).

**CORRECTION (my error, reported 2026-10-10).** Running `python -m lab golden` from the scratch copy imports the INSTALLED `~/Agentic/src`, not the copy; pytest was unaffected (pyproject puts `src` on the path). So:

| Golden run | Reported as | Actually ran | What it validated |
|---|---|---|---|
| 2026-10-10, $0.604 | plain search tool | deployed 5b2affe (dynamic-filtering tool) | the dynamic tool happened not to hang on that run; NOT the plain tool |
| 2026-10-10, $0.575 | 1% floor | deployed 7854db2 (0.3% floor) | the plain tool through the production path, but NOT the 1% floor |
| 2026-10-12, $0.630 | (not reported) | deployed 7a17987 | this is the valid golden for the 1% floor (5/5) |

Today's anchoring golden ran the code under test, as above. Rule now in CLAUDE.md § Paper Lab and in memory: live checks of uncommitted code run with `PYTHONPATH=src` and print the module path, or run after deploying.

**Checks move to the droplet (ruling, third):** `ops/vps/schedule_check.sh` (a transient systemd user timer, ET, lingering on) plus `ops/check_runner.py` (writes `~/checks/`, emails DAILY on pass and URGENT on failure; tested). This replaces laptop-session scheduling: the two Monday checks fired at 10:01 and 11:57 ET instead of 09:37 and 10:13. Also removed: the scratch helper `~/scratch/research_job.sh` set `PAPER_MODE=true` on jobs, which Constraint #4 forbids; that line is deleted.

**AI trader ENABLED** in `config/lab.yaml`: the human approved it with the 1% floor, the round trip passed, and the anchoring golden passed. `lab status` now lists fills. Full suite **1,550 passed, 13 skipped**. The ladder and AI-trader timers are the human's to enable.

### RULINGS 2026-10-10 (second) — AI trader APPROVED with a 1% stop floor; keys in .env and units installed; Monday checks scheduled

- **Stop floor 0.3% → 1%** (`lab.yaml ai_trader.min_stop_fraction`) until the execution test has measured stop slippage on ≥ 10 fills.
  - After that, the scoreboard prints a PROPOSAL of at least 3× the measured stop slippage. The floor moves only by a human ruling, never automatically (`scoreboard.stop_floor_note`, tested).
  - All other AI-trader defaults are approved.
- **Gates.**
  - Full suite: **1,543 passed, 13 skipped**. One test's idea had a 0.76% stop that the new floor refused; its levels were widened.
  - Golden replay re-run, because the prompt states the floor: **5/5 PASS, $0.575**.
  - Finding: across cases the model gave JPM three different `entry_reference` prices (333, 352, 270). Golden grades against the model's own reference; live, the engine re-checks every level against the live quote, so ideas anchored on a wrong price are refused, not traded. Expect a share of live ideas rejected for that reason; the ledger records each one (`idea_rejected`).
- **Monday 2026-10-12 (scheduled):** the ladder dry run with live quotes between 09:30 and 09:55 ET, then the AI-trader order-path round trip in session. Each is reported; the human enables the timers.

### RULINGS 2026-10-10 — C dropped; slots main/ladder/AI trader; ladder kill switch off (−25% alert); guard fallback alerts; 2b AI TRADER BUILT (golden 5/5); scoreboard + slippage line BUILT

**1. Sleeve C: DROPPED.** It is removed from `config/lab.yaml`. Constraints #1 and #2 are unchanged (CLAUDE.md § Paper Lab).

**2. Account slots:** main book, ladder, AI trader. No second login.

**3. Ladder.**
- **a.** No kill switch: its trip sits at 100% of the high-water mark, which a cash account cannot reach. An urgent alert fires at −25% from peak, once per peak (a new peak re-arms it), and changes nothing the ladder does. `LabConfig` refuses `kill_switch: false` on any other account, so the 12% switch stays for the AI trader. The operator halt still freezes the ladder by hand.
- **b.** Equal thirds: approved.
- **c.** Monday, before the first 10:00 ET run: a dry run with live quotes, reported; only then does the timer go live. Still waiting on the human:
  - create the ladder paper account and add `ALPACA_LAB_LADDER_API_*`;
  - install the unit files without enabling the timer;
  - I run `python -m lab tick ladder --dry-run` between 09:30 and 09:55 and report;
  - the human then enables the timer.

**4. Guard fallback.**
- Inside a production unit, a guard ERROR still allows the write, but now logs at ERROR and goes through `datasafety.set_alert_sink`, the same route as a refused write.
- The main session routes both through its run log's ERROR line, so they get the urgent email and the health view. A lab unit routes them through its alerter.
- Tested in a cold interpreter posing as a production unit: refusal, then a forced guard defect, each producing one ERROR line and one alert; outside production the same defect fails closed.

**5. 2b AUTONOMOUS AI TRADER: BUILT** (`lab/ai_trader.py`, `ai_prompts.py`, `llm.py`, `golden.py`; config `lab.yaml ai_trader`; full description in CLAUDE.md § Paper Lab). `enabled: false` until the order-path round trip passes.
- **Scans:** the model proposes; the rules engine validates, sizes (2% of NAV at risk), picks the option contract (0DTE allowed intraday), exits and refuses. Max 5 positions; every order passes the account's own RiskGate; the 12% kill switch applies. The prompt never carries P&L, NAV or held-position prices.
- **Spend:** the $3/day cap is hard; a pass needs $0.60 of headroom. Spend = token estimate plus $0.01 per search, reported by `lab status`.
- **Request path:** the main book's research client, reused. Two changes, both lab-only:
  - **The search tool version.** `research.yaml` does not set the new `web_search.tool_type`, so the main book's request is byte-identical (tested). The lab sets the plain `web_search_20250305`. Measured: on this open-ended idea search the dynamic-filtering tool (`web_search_20260209`) ran server-side code execution, 24 tool calls of which 19 were code runs. One streamed pass took 200 s, and two golden passes hung past the 10-minute client timeout (the first golden run was killed at 25 minutes). The plain tool did the same request in 33 s.
  - **A 300 s per-request timeout with one retry.** A failed pass is a recorded fault with no trade.
- **Golden replay** (`python -m lab golden ai-trader`, production prompt and request path, which also makes it the live search→report round trip): **5/5 PASS, total $0.604**.
  - open_empty_book: 1 idea, MRNA put (days), accepted by the engine.
  - full_book_proposes_nothing: 0 ideas ($0.016).
  - entries_closed_late: 0 ideas.
  - no_intraday_after_cutoff: 2 ideas, JPM and GS calls on the "days" horizon (earnings Oct 13), both accepted.
  - held_and_traded_symbols_excluded: 0 ideas.
  - Note: golden grades the ideas against the model's own `entry_reference`. Live, the engine re-checks every level against the live quote, so a stale or invented reference is refused.
- **Still to do before live:** the order-path round trip (`python -m lab roundtrip ai-trader`: one SPY share and one SPY call bought and sold through the gate, in session). It needs the AI-trader paper account, its keys (`ALPACA_LAB_AI_TRADER_API_*`) and market hours. After it passes: a reviewed commit sets `enabled: true` and the human installs and enables `agentic-lab-ai-trader.timer`.
- **Flagged readings (mine):**
  - confidence floor 50;
  - reward:risk floor 1.0;
  - stop band 0.3–25%;
  - option floors: |delta| 0.40–0.70, open interest ≥ 100, spread ≤ 15%, IV percentile ≤ 95%;
  - cap-table split 75/25 between the stock and option gate paths;
  - five scans a day.

**Items 3 and 4: SCOREBOARD and FILL-REALISM line: BUILT** (`lab/scoreboard.py`; `python -m lab scoreboard [--email]`; added as a second, non-fatal `ExecStart` to the Friday weekly unit).
- **Rows:** ladder and each rung, AI trader, B execution test (live vs modelled P&L), main account (Alpaca portfolio history), SPY.
- **Columns:** return, adjusted return, vs SPY and vs the ladder over the same days, max drawdown, trades, win rate, average win and loss, sessions. First grading at 20 sessions, verdict at 60.
- **Adjusted line:** fills are charged the execution test's measured adverse bp by kind, pooled. A rate is used only from n ≥ 10 (until then "pending"); a favourable mean charges zero. Option fills are charged at the same SPY/SH bp, which the table says understates their spreads. The ladder and the execution test are not adjusted.

**Gates:** full suite **1,541 passed, 13 skipped**. Golden 5/5 live.

**Root actions for the human** (all files in `ops/vps/`):
```
sudo cp ops/vps/agentic-lab-ladder.{service,timer} ops/vps/agentic-lab-ai-trader.{service,timer} \
        ops/vps/agentic-backup.service ops/vps/agentic-weekly.service /etc/systemd/system/
sudo systemctl daemon-reload
# after Monday's ladder dry run:      sudo systemctl enable --now agentic-lab-ladder.timer
# after the AI trader's round trip:   sudo systemctl enable --now agentic-lab-ai-trader.timer
```

### PAPER PUSH 2026-10-09 (late) — separate paper accounts BUILT; 2a LEVERAGE LADDER BUILT (waits on keys + unit install); 2c BLOCKED on Constraints #1/#2; 2b next

**1. Accounts and ledger: BUILT** (`src/lab/`, `config/lab.yaml`, CLAUDE.md § Paper Lab).
- **How many accounts the plan allows:** Alpaca allows **three paper accounts per login**. The main book
  uses one, which leaves two: the ladder and one more. A third lab account (a, b and c all live) needs a
  second Alpaca login. Creating the accounts, setting ~$100K and adding the keys are human actions; the
  agent never does them.
- **Per account:**
  - Its own keys (`ALPACA_LAB_<NAME>_API_KEY`/`_SECRET`).
  - Its broker account number, pinned at first run. Preflight refuses:
    - the main book's key;
    - the main book's account;
    - another lab account's account;
    - a changed account (keys swapped);
    - live mode (the lab is paper only, and it never touches the live variables).
  - Its own append-only ledger (`data-lab/<name>/ledger.jsonl`: orders, settlements, funding, cash
    adjustments, snapshots, faults, kill-switch events) and state file.
  - Its own RiskGate, on `risk_limits.yaml` plus its overrides. These are validated by the same model,
    so an override cannot switch margin or shorting on (tested).
  - Its own kill switch at 12% from its own high-water mark. `python -m lab halt` is the operator
    halt; `python -m lab resume --ack` is the HUMAN reset.
- **Data guard extended (production-data rule applies to every account):**
  - Markers may name an owner unit. The hook now runs in production units too: an owned tree is
    writable only by its owner, and the main `data/` by every production unit except the lab units.
  - Result: no lab unit can write the main book, the main units cannot write a lab account, and lab
    accounts cannot write each other.
  - A lab unit asking for the main data directory is refused. A real `lab tick` outside its own unit is
    refused (`--dry-run` plans with live quotes, submits nothing, writes scratch).
  - Only markers that exist are cached. Before this, a negative cache could miss a tree marked after the
    process first looked; the test fixtures that relied on that now write their marker last.
  - Inside a production unit, an internal guard ERROR (not a refusal) fails open rather than kill a live
    session. Outside production it fails closed.
- **Topology:** `lab` may import only `execution` and `risk_gate`; nothing imports `lab`. The main book
  is untouched by construction.

**2a. LEVERAGE LADDER: BUILT, not running** (`lab/ladder.py`, unit `ops/vps/agentic-lab-ladder.{service,timer}`).
- **Rungs:** 1.5× SPY (SPY + SSO half and half), 2× SPY (SSO), 2× QQQ (QLD). Each is a third of the
  starting cash and its own sub-book (the ruling did not split the account; equal thirds are my reading).
  Each is bought at the first run and rebalanced to (1 − 0.5% reserve) × its weights at the first session
  of each month. No other logic.
- **Execution:** marketable limits, sells first. A partial fill is re-priced every 60 s; an order still
  open after 10 minutes is abandoned, and the month stays due.
- **Every run:** cancels and settles what a previous run left working, reconciles the books to the
  broker (dividends and fees are allocated by NAV and logged; an unreconciled share count freezes
  trading), and writes a snapshot.
- **Kill switch or halt on:** the ladder neither buys nor sells, which is still buy-and-hold.
- **Timer:** weekdays 10:00 ET (trades if due) and 16:10 ET (closing snapshot; outside the trading
  window).
- **Interpretation flagged:** 2× rungs will often draw down 12% and trip the account's kill switch,
  after which the ladder is frozen buy-and-hold until a human resets it. I kept the main book's 12%
  (Constraint #6) rather than exempt the benchmark.
- **Leveraged ETFs:** recorded in CLAUDE.md as authorised for this separate paper account only; the
  main book's posture is unchanged.

**Gates.** Full suite **1,495 passed, 13 skipped** (+40: `tests/test_lab.py`, ownership cases in the
guard tests, topology). Not yet run live: there are no lab keys on the box (`ALPACA_LAB_*` absent) and
the unit is not installed. The live round trip waits on both, during market hours; weekend quotes are
stale. No prompt changed, so no golden replay is required.

**2c UNCONSTRAINED: BLOCKED.** Shorts and 2× margin contradict Inviolable Constraints #1 ("Margin disabled.
No borrowed buying power under any circumstances") and #2 ("No over-leverage"), and the code enforces both
structurally: `RiskLimits` refuses `margin_enabled` and short selling at load, and the order schema has no
short-sale type. Per CLAUDE.md § Requires Explicit Human Approval, the agent stops and asks for the
amendment's exact wording before building it, even in paper.

**2b AUTONOMOUS AI TRADER:** next in order once c is ruled. It needs the third paper account (a second
login), and before it goes live a golden replay plus a live round trip.

**Service note.** The deploy changes the guard inside every production unit: the Monday 09:15 paper session
is the first production run of the ownership hook. No production Python unit runs before then.

### RULINGS 2026-10-09 EVENING — the B execution test BUILT (live from Monday 2026-10-12, 20 sessions); learnings in CLAUDE.md; item 7 Quiver House replication RESULT: NOT MET

**1. B as an execution test: BUILT, deployed for Monday's session.** Engine `orchestrator/exec_test.py`,
config `orchestrator.yaml execution_test`, CLAUDE.md § Risk-On Redirect.
- **Rules:** the SPY noise-area rules, long-only. Long SPY above the upper band. **SH is bought
  below the lower band, never a short.** The trailing stop is max(UB, VWAP), mirrored for SH.
  Decisions come only at 10:00 … 15:30 ET, and a decision more than 5 minutes late is a recorded
  timing fault, not a trade. **Everything closes at 15:50 ET.** Fixed risk is **1% of the
  aggressive sleeve per trade**: shares = risk ÷ stop distance (floored at 0.1% of price), capped
  at the sleeve's 25% single-position cap. Orders are marketable limits through the gate, one
  working order at a time. An unfilled entry is cancelled after 120 seconds (a fault); an exit is
  re-priced until it fills. No LLM.
- **Data:** live decisions use the IEX quote midpoint and IEX session VWAP, because SIP is served
  15 minutes delayed on this subscription. The 14-session noise area and the open come from SIP.
- **Every morning** the previous session is replayed from SIP minute bars on the backtest's own
  fill model, the close of the bar ending at each mark. The report covers decision agreement,
  slippage against the modelled price at entry, stop, reversal and close-out (bp), seconds to
  fill, late decisions, faults, P&L live vs modelled at the live sizes, and the gate's day-trade
  count. It lands in run.log and `data/execution_test_daily.jsonl`; `python -m orchestrator
  exec-test` prints the running totals.
- **After session 20** it notes "EXECUTION TEST COMPLETE" with modelled vs live P&L and the fill
  gap, and opens nothing more. The weekly carries an **EXECUTION TEST** line outside every alpha
  line. The test is partitioned out of every class, the funnel, the research budget, the registry,
  scoring, the judged exit engine's replay and the book beta.
- **Switches:** aggressive-sleeve entries are **ON for this test alone**. The attention source
  (ruling 1) is now off at its root, `aggressive_sleeve.attention.enabled: false`. A mid-session
  restart wakes an open test position up in the aggressive sleeve.

**Gates.**
- **Full suite: 1,454 passed, 13 skipped.** New: `tests/test_exec_test.py`, 18 tests covering the
  published bands, the rule table, a scripted session (SPY entry → trailing stop → SH leg → 15:50
  close-out, with the same-day round trip counted for PDT), a late-decision fault, the auto-stop
  after 20 sessions, partitioning, the morning report and restart replay.
- **Live-data dry run on today's real session (2026-10-09):** SIP history built the bands (open
  776.24 from SIP, prior close 773.89, σ(10:00) 0.144%). IEX VWAP tracks SIP VWAP within 0.13. IEX
  quotes returned for SPY and SH. The model replay acts correctly: 10-09 enters at 15:00 and is
  closed at 15:50; the trend day 2025-04-09 enters at 10:00, stops at 10:30 and re-enters at 13:30.
- **Defects the dry run caught, and fixed:** the replay asked SIP for bars past now − 15 minutes
  and was refused (it now caps the window); entry size was capped at the ask, not the limit price
  the gate checks (it now caps at the limit).

**2. Learnings: recorded in CLAUDE.md** (§ Learnings). Published intraday edges decay after
publication. Stop-based entries and exits are costed at measured stop slippage, and intrabar
stops are resolved from trades.

**3. ITEM 7 — QUIVER "U.S. HOUSE LONG-SHORT" REPLICATION: NOT MET** (pre-registered 7fa978e).
- **Data:** 101,951 House records from Quiver's bulk file, 95,949 with a price series (3,449
  tickers); Alpaca total-return daily bars 2016-01-04 → 2026-10-08.
- **Two corrections before the verdict was read:**
  - The first run priced only 45 tickers: one malformed ticker in a 100-symbol request fails the
    whole request. Fixed by normalizing class shares (BRK-B → BRK.B), dropping preferreds,
    warrants, units and Quiver's numbered legacy tickers (1,000 records), and splitting a failed
    batch. That output was discarded and kept as `.INVALID_45_tickers_priced.txt`.
  - **Data correction:** one-day gains above +300% are ticker breaks, mostly bankruptcy
    re-listings reusing the symbol (CRC 2020-10-28 +1,172%, ATNF, ATOS, CARM, PTEST; 5
    ticker-days), and earn zero that day. Before/after are both on disk; the verdict is 0/40
    either way.

| primary: disclosure dates, W = 182 days, net 15bp, 2016-01 → 2026-10 | CAGR | max DD | worst year | alpha vs QQQ, month-clustered 95% CI | beta |
|---|---|---|---|---|---|
| 130/30 book | +13.58% | −34.4% | 2022 −16.1% | −0.11%/yr [−11.6, +11.4] | 0.74 |
| **long-only leg at 130%** | **+16.58%** | −43.7% | 2022 −20.8% | −0.89%/yr [−13.7, +11.9] | 0.96 |
| long book at 100% (what this account could hold) | +14.03% | −35.1% | 2022 −15.1% | −0.05%/yr [−9.9, +9.8] | 0.74 |
| short leg | −15.89% | −87.1% | 2020 −32.8% | −0.17%/yr | −0.73 |
| SPY / QQQ / **1.3× QQQ** | +15.16% / +20.36% / **+24.97%** | −33.7 / −35.1 / −44.6% | | | |

- **From Quiver's own start, 2020-04-01:** our 130/30 book returns +18.04% a year (max DD −27.8%)
  against Quiver's published **+41.43%**. The long leg at 130% returns +23.08% against 1.3× QQQ's
  +29.58%. We cannot reproduce Quiver's number.
- **SUCCESS CRITERION** (the long-only leg beats 1.3× QQQ on CAGR AND its alpha CI excludes zero,
  from at least 75% of 40 quarterly starts): **NOT MET — 0 of 40.** CAGR minus 1.3× QQQ across
  starts: min −32.6, median −10.5, max −5.5 points. Every alpha interval spans zero.
- **Not graded:**
  - The 100% long book against QQQ trails at every start (median −7.9 points).
  - Window sensitivity: 30, 90 and 365 days all fail at every start. W = 30 comes closest
    (median −6.4 against 1.3× QQQ; best start +2.7) and its alpha still spans zero.
  - **Look-ahead:** dating trades by transaction instead of disclosure adds **+2.34 points a
    year** to the long leg (+18.92% vs +16.58%), and even then no start passes. A replication on
    trade dates reports returns no disclosure-date trader could have.
- **Reading:** the House book is a diversified, roughly 350-name long book with beta about 0.74
  to QQQ and no measurable alpha; the short side is a heavy drag in a rising market. **Control arm
  (g)**, over 2026-08-27 → 2026-10-08: the mechanical arm's live record is **+0.93%** on cost (30
  names). The replication's long book (100%) earns **+1.20%** over the same window, SPY +0.32% and
  QQQ +3.46%. Six weeks — stated, not graded.

Files: `~/research-data/quiver/house_2026-10-09.{txt,log}`, `bulk_v2_2026-10-09.json`. Script:
`~/scratch/quiver_house_bt.py`.

**4. PDT gate and data guard: accepted as built.**

### ITEM 7 — QUIVER "U.S. HOUSE LONG-SHORT" REPLICATION — PRE-REGISTERED (2026-10-09 evening, before any return was computed)

**What Quiver states**, from its strategy page, fetched 2026-10-09: "takes a long position in stocks
that have been purchased, and a short position in stocks which have been sold … weighted based on
the reported size of the transactions … 130% long exposure and 30% short exposure, with weekly
rebalancing." Backtest from 2020-04-01, reported CAGR 41.43%, max DD −24.5%, Sharpe 1.14, beta
1.09. **Quiver does not state** the lookback ("recently"), the date it enters on (transaction or
disclosure), how a range becomes a size, or how a name both bought and sold is treated. Each is
fixed below and flagged.

**Data.** Quiver's bulk congressional file (`beta/bulk/congresstrading?version=V2`, our key,
pulled 2026-10-09): 104,175 House records, Traded 2012-02 →, Filed 2014-01 →. Prices are Alpaca
SIP daily bars with `adjustment=all` (splits and dividends, total return), and they start
2016-01-04. **The backtest therefore runs 2016-01-04 → the last session.** Holdings on the first
day may use filings back to the window length. SPY and QQQ come from Yahoo adjusted closes; the
T-bill rate from Yahoo ^IRX.

**Rules:**
- **Records:** Chamber = House; Transaction = Purchase or Sale (case-insensitive); Exchange and
  other types are dropped. The ticker must have a price series; records without one are dropped
  and counted. Options (TickerType OP) are excluded.
- **Size:** the midpoint of the reported range ("$1,001 - $15,000" → 8,000.5). An open-ended range
  takes its stated floor; a single figure is taken as given.
- **Eligibility, DISCLOSURE version (primary):** a record counts from the first weekly rebalance
  whose open is AFTER its Filed date. Entry is on the disclosure's next open, as ruled, rounded to
  Quiver's weekly rebalance and never earlier. **TRANSACTION version** (look-ahead measure only):
  the same rule from the Traded date.
- **Book, at each weekly rebalance** (the first session of each ISO week, at the open), over
  records eligible within the trailing **W = 182 days** (primary; 30, 90 and 365 reported as
  sensitivity; **flagged**, because Quiver does not state it):
  - per ticker, net = Σ purchase sizes − Σ sale sizes (**flagged**: a name both bought and sold
    takes its net side);
  - long book: net > 0, weight ∝ net, scaled to **130%**;
  - short book: net < 0, weight ∝ |net|, scaled to **30%**.
- **Returns:** on a rebalance day the old weights earn the overnight move (prior close → open) and
  the new weights earn open → close; otherwise close → close. Short positions earn −r and pay a
  0.5%/yr borrow fee; short proceeds fund the extra 30% long, so the 130/30 book pays no financing.
- **Costs:** 15bp on traded notional at each rebalance (Σ|Δweight|), which also gives turnover.
- **Legs reported:**
  - (1) the 130/30 book;
  - (2) the **long-only leg** — the long book at 130%, the extra 30% financed at T-bill + 0.5%;
  - (2b) the long book at 100%, no borrowing — what this account could hold;
  - (3) the short leg alone.
- **Benchmarks:** SPY, QQQ, and **1.3× QQQ** = 1.3 × QQQ total return − 0.3 × (T-bill + 0.5%),
  daily.
- **Regression:** daily returns on QQQ daily returns; alpha annualized ×252, with a 95% CI from
  standard errors clustered by calendar month.
- **Start-date sensitivity:** every quarterly start (the first session of Jan/Apr/Jul/Oct) from
  2016-01 through 2025-10, at least one year to the end. For each start: CAGR(leg) −
  CAGR(benchmark) to the end, and the alpha CI over that window. The distribution is reported
  (min, p25, median, p75, max).
- **Reported for each leg:** CAGR, max drawdown, worst calendar year, annual turnover, and the
  2020-04-01 start beside Quiver's 41.43%.

**SUCCESS** — the ruling's test, on the primary version (disclosure dates, W = 182): **the long-only
leg (2) beats 1.3× QQQ on CAGR AND its alpha CI vs QQQ excludes zero (positive), from at least 75%
of the quarterly start dates.** Reported beside it, not graded: the same test for (2b) against QQQ
and against 1.3× QQQ, the transaction-date version, and the window sensitivity.

**Control arm:** the mechanical arm's live record since launch (2026-08-27, from the audit trail)
is set against this replication's long-only leg over the identical window. That window is short;
it is stated as such and not graded.

### STATUS 2026-10-09 evening — the day-trading build is measured; nothing passes; the production-data guard held in its first live session

- **Production:** the paper unit started at 09:15 ET on the guarded code (deploys 3b9e4a5,
  5a5ba7f; notes since). It ran normally, writing production data with no refusals, so production
  detection works in the real unit. Aggressive entries are off. The attention screen found no
  candidates today, so the off switch did not fire. Exits run.
- **Verdicts, all pre-registered:**
  - **B** (SPY noise-area momentum): reproduces the paper in-sample; long-only binding test NOT
    MET (−2.2%/yr vs SPY +19.6%).
  - **A** (stocks-in-play ORB): reproduction gate NOT PASSED; binding NOT MET (−31.5%/yr).
  - **C** (catalyst filter): met only by not trading.
  - **Options rerun:** binding NOT MET. **Static leverage:** reported.
- **Running:** nothing. All research jobs have exited. Outputs live in `~/research-data`.

**Waiting on the human:**
1. **Item 7, Quiver House replication:** its specification never reached this session. Nothing
   is queued; send the spec and it runs.
2. **B live or not:** D said "live on in-sample reproduction"; ruling 1 said "not until a
   source passes". B reproduced and failed its binding test. It is held (Constraint #6). One
   sentence takes it live as an execution measurement.
3. **The attention prompt and targets:** before the aggressive sleeve is ever re-enabled, the
   prompt must ask for a target (ruling 3). That is a prompt change: golden replay plus a live
   round trip.
4. **Item 5 is information for your sizing decision.** 1.5× SPY from 1993: +13.0%/yr, −74% max
   drawdown, 13.1 years from peak back to peak.
5. Still outstanding: the swap and backup root commands, and the Oct-15 scorecard.

**One status command:**
```
ssh agentic@137.184.59.200 'tail -8 ~/research-data/item6_backtests.log; systemctl --user list-units --type=service --no-pager | grep research; grep STARTED ~/Agentic/data/run.log | tail -1; tail -2 ~/Agentic/data/run.log'
```

### A — STOCKS-IN-PLAY ORB and C — CATALYST FILTER, RESULTS (2026-10-09, the pre-registered runs): A does NOT reproduce the paper and the binding test is NOT MET; C meets its registered criterion only by barely trading

**Data, as built.**
- **Universe:** 10,452 symbols. Alpaca's asset master omits many delisted names (TWTR, SIVB, FRC,
  BBBY, ATVI and SPLK have bars but no asset record), so the master is unioned with every ticker
  in this system's 2015–2026 archives. Exchange-traded products and non-common shares are
  excluded by name; 3,400 names are known only from the archives.
- **Screen and selection:** the daily screen passed 2,581,840 stock-days, in raw prices with
  split-normalized 14-day windows. Opening 5-minute bars were pulled for every screened name and
  its 14-day history. The top 20 by relative volume came to 53,560 stock-days from 2016-02-12:
  Alpaca's daily history starts 2016-01-04 and the screen needs 14 sessions. Full-day 1-minute
  bars were pulled for the top 20. That gave 41,810 triggered setups.
- **Calibrated costs** come from SIP trades and quotes at each trigger (1,651 entries, 1,487 stop
  exits, 166 closes):

| cost | median | mean | 90th percentile |
|---|---|---|---|
| entry, the ask at the first trade through the stop-entry level, against the raw fill | **0.003%** | 0.050% | 0.131% |
| **stop exit**, the bid at the first trade through the stop | **0.097%** | 0.271% | 0.751% |
| close, the half-spread | 0.023% | 0.043% | 0.081% |

**DATA CORRECTION before any verdict (rules, groups and criteria unchanged).** The first full run
counted a stop that sat inside the entry minute's high–low as hit in that minute. The minute's
range includes prices from BEFORE the trigger, and a 10%-ATR stop is usually inside it. That
stopped about 90% of trades by construction: hit rate 10%, A1 in-sample −52.8%/yr. **The fix
reads the entry minute's actual SIP trades** (about 21,000 minutes). The entry is the first trade
through the stop-entry level, and the stop counts only if a LATER trade in the same minute reaches
it. Of 21,313 ambiguous entry minutes, **9,855 had touched the stop only before entry** (the
artifact) and **11,458 were genuinely stopped after entry**. None stayed unresolved. The
other-side stop needed 150 checks. Pre-correction outputs are kept as
`report_unresolved_calibrated.txt` and `report_commission_only.txt`.

**Reproduction gate first** (A1: long/short, 4×, published 10%-ATR stop, commission only as
published, 2016–2023):

| | ours | the paper |
|---|---|---|
| IRR | +31.14% | 41.6% |
| Sharpe | **1.09** | 2.81 |
| max DD | **−56.4%** | 12% |

**REPRODUCTION GATE: NOT PASSED** (IRR is inside ±50%; Sharpe is below 1.4). By year: 2016 +67.5,
2017 −0.1, 2018 +70.3, 2019 +33.0, 2020 −42.5, 2021 +66.0, 2022 +170.9, 2023 −13.1. The return
level is the right order, but the risk is not.

**With calibrated costs, nothing survives.** The 10%-ATR stop is about 0.3% of price, and the stop
exit's median slippage of 0.097% is about 0.3R on a trade that is stopped most of the time. The
paper models commission only.

| post-publication 2024-02-16 → 2026-10-07 (pre-publication in brackets) | commission only | calibrated |
|---|---|---|
| A1, long/short 4×, published stop | −24.3% [IS +31.1%] | −41.6% [IS −40.6%] |
| A2, long-only 4× | −19.1% [IS +9.7%] | −43.7% [IS −27.1%] |
| **A3, long-only, cash account 1× — BINDING** | −13.1% [IS +2.4%] | **−31.5%** [IS −20.5%] |
| A4, A3 plus single-stock inverse ETFs (48 relevant setups of 20,687 bearish) | −12.3% | −30.8% |
| A-OS A1, other-side stop | +70.0% [IS +121.0%] | +7.6% [IS +34.7%], Sharpe 0.39, max DD −65.8% |
| A-OS A3, other-side stop | +7.7% [IS +5.7%] | −7.4% [IS −9.8%] |
| SPY total return | +19.46% | |

**SUCCESS CRITERION (A3, calibrated, post-publication: net CAGR above SPY AND positive every
half-year): NOT MET** — −31.5% vs +19.5%. The half-years run −10.5%, −10.4%, −15.5%, −25.3% and
−27.3%, with a max drawdown of −64.7%.

The other-side stop (A-OS) is the brief's variant, not the paper's. Commission-only it out-runs the
paper. With real stop fills, its long/short form keeps a thin, very volatile +7.6% after
publication, and its long-only form loses. Neither is a candidate for this account: no shorting,
1× cash.

**C — the catalyst filter** (`claude-haiku-4-5-20251001`, Batches API):
- **Reliability:** 87.5% agreement with my 200 hand labels, above the registered 80%. It was
  weakest on OTHER_NEWS (11 of 23), mostly read as NO_NEWS.
- **Scale and cost:** 29,475 stock-days with news, 33.99M input and 1.04M output tokens,
  **$19.61**. One label fell outside the enum (`REGULATORY_OR_BINARY`, n = 1).

| A3 longs, mean net R per trade (calibrated) | in-sample n | in-sample R | post-publication n | post-publication R |
|---|---|---|---|---|
| EARNINGS | 2,925 | −0.183 | 1,319 | −0.501 |
| GUIDANCE | 360 | **+0.139** | 134 | −0.072 |
| ANALYST_ACTION | 1,670 | −0.320 | 413 | −0.593 |
| CONTRACT_OR_DEAL | 736 | −0.565 | 298 | −0.482 |
| OFFERING_OR_DILUTION | 455 | −0.322 | 213 | −0.388 |
| FDA_OR_BINARY | 273 | −0.481 | 142 | −0.767 |
| OTHER_NEWS | 477 | −0.284 | 171 | −0.596 |
| NO_NEWS | 8,650 | −0.286 | 2,641 | −0.356 |

**"Worst", fixed in-sample by the registered rule (negative mean R at n ≥ 30): every category but
GUIDANCE.** The filtered A3 therefore trades guidance names only. After publication that is 505
trades: CAGR −0.21%, max DD −4.7%, against the unfiltered −31.5% and −64.7%. **SUCCESS CRITERION
(the filtered A3 beats the unfiltered on net CAGR without a deeper drawdown): MET as registered,
and empty in substance.** The filter wins by not trading. What it keeps still loses after
publication, and it is nowhere near SPY.

**D: nothing goes live.** A failed its reproduction gate. B passed its gate, but its binding test
failed, and it is held by Constraint #6 (see B). Aggressive entries stay off.

**Survivorship check.** Archive-only names were 6,614 setups on 836 symbols (PSTG, TPX, SKX, GPS,
WRK, MMC, TWTR, SPLK, BBBYQ and others). The top-30 list shows only common stocks, no ETN or
fund.

Files: `~/research-data/orb/` (report.txt, trades_resolved.tsv, calib.json and its .obs.jsonl,
top20.tsv, news.jsonl, labels_model.jsonl, human_labels.jsonl, resolve_stats.json). Scripts:
`~/scratch/orb_harvest.py`, `orb_top20.py`, `orb_sim.py` and `orb_news.py`.

**The options rerun at 11:00 ET (ruling item 7), recorded:** in session, the bucketed spread is
17.6% of mid (Apple 9.2%). The free "indicative" options feed is not the true best bid and offer,
so no feed this account can reach gives a true spread. **BINDING (real chains): NOT MET for every
strategy** under all three spread measurements. Covered calls pass only on the synthetic-heavy
full span (+15.44% vs +15.24%), which the synthetic pricing flatters.

### B — SPY INTRADAY MOMENTUM, RESULT (2026-10-09, the pre-registered run): reproduction gate PASSED; binding long-only test NOT MET — the edge did not survive publication

**Reproduction first.** B1 is the paper's volatility-targeted long/short version: Alpaca SIP
1-minute bars, 2016-01-04 → 2026-10-07, rules and costs exactly as published.

| year | ours (B1) | the paper's own table |
|---|---|---|
| 2016 | −15.3% | −12.8% |
| 2017 | −10.6% | −6.9% |
| 2018 | +59.6% | +61.1% |
| 2019 | +8.7% | +6.9% |
| 2020 | +23.7% | +26.8% |
| 2021 | +33.4% | +34.8% |
| 2022 | +23.3% | +24.4% |
| 2023 | +38.3% | +37.2% |

**REPRODUCTION GATE: PASSED.** Signs agree in 8 of 8 years. 2016–2023 runs at +17.8%/yr against
the paper's +19.2%. In-sample (2016-01 → 2024-04) B1 earns +18.5%/yr with a Sharpe of 1.24 and a
−28.3% max drawdown. Post-publication, our months track the authors' own published months: 2024-06
+1.5 vs +1.6; 07 +8.2 vs +8.2; 08 −2.4 vs −2.8; 09 +4.3 vs +4.1; 10 +7.5 vs +6.7; 11 −2.8 vs
−2.6; 12 +4.6 vs +5.7; 2025-01 −1.1 vs −1.2. May differs (−1.1 vs −4.3), because our window
starts 2024-05-13, the first session after publication.

**Post-publication, 2024-05-13 → 2026-10-07:**

| version | CAGR | Sharpe | max DD | note |
|---|---|---|---|---|
| B1, published, levered to 4×, long/short | **+1.88%** | 0.20 | −21.7% | 2025 −1.8%, 2026 −11.9% |
| B2, published, 1×, long/short | +0.34% | 0.09 | −9.9% | |
| **B3, long-only, SH for shorts, cash account — BINDING** | **−2.20%** | **−0.48** | −9.0% | 2,499 same-day re-entries skipped (unsettled funds) |
| B3u, same-day recycling allowed | −3.00% | −0.51 | −13.0% | settlement is not what fails it |
| B3 at 2× slippage | −2.73% | −0.61 | −9.6% | |
| SPY total return | **+19.58%** | **1.20** | −18.8% | |

**SUCCESS CRITERION (B3, post-publication: net CAGR above SPY's AND Sharpe above SPY's): NOT
MET.** It misses by about 22 points of CAGR.

**Reading.** The replication is faithful, and the published long/short edge is real in-sample.
It has not persisted. Even the paper's own levered version earns +1.9%/yr after publication
against +18.5% before, and it is losing in 2026. The long-only, cash-account form is the only one
this account can hold (no shorting, no margin), and it was weak even in-sample: +1.5%/yr, Sharpe
0.30. Buying SH below the lower band is a poorer short than a short, and the cash rule removes
most re-entries. Nothing here passes.

**D, for B — not taken live; for the human.** D says to run a strategy live once it reproduces
in-sample, and B does. Ruling 1 says nothing is traded "until a source passes", and B's binding
test failed. Constraint #6 resolves the conflict toward fewer trades, so **B is not live**. If you
want it run live anyway, as a measurement of execution against the backtest, that is one sentence.

**PDT, built (5a5ba7f).** The gate refuses an aggressive-sleeve OPENING once three day trades sit
in five business days and equity is under $25K, on any account type. It never refuses at the
close, which stays risk-reducing. At today's ~$100K it is idle. How PDT applies to this account
is in the D pre-registration: cash-type, multiplier 1, ~$100K. The FINRA rule would not bind even
a margin account at this equity. Settlement (T+1) is the live constraint, and the gate enforces it.

Files: `~/research-data/spy_momentum_2026-10-09.{txt,log}`, with 1-minute bars cached under
`.bars/`. Script: `~/scratch/spy_momentum_bt.py`.

### RULINGS 2026-10-09 — items 1–7, as done (deployed 3b9e4a5 on 2026-10-08 at 19:20 ET, outside the pre-open hour)

1. **Aggressive entries OFF — DONE.** `risk_limits.yaml aggressive_sleeve.entries_enabled: false`.
   The loop records the sleeve's candidates as `entries_disabled`, before triage and the budget, so
   no research is paid for. This mirrors the judged arm's switch. Exits keep running. The
   liquidity buffer no longer parks the sleeve's daily cap in cash while it is off, so about $25K
   returns to the T-bill sweep. That is a consequence chosen here, and it reverses when the switch
   goes back on.
2. **Increment B — recorded:** neither part built.
3. **No target, no trade — DONE.** A missing target refuses with `insufficient_reward_risk`. So does
   an unverifiable test (no instrument, no price). A stated target must clear the configured
   absolute floor, **0.8** (`reward_risk.min_ratio`, ruling 2026-10-06), against the sleeve's own
   stop. **Correction:** the morning summary said 1.3; the code has always read the 0.8 floor.
   **For the human:** the attention prompt never asks for a target. Before the sleeve is
   re-enabled, the prompt must ask for one, and that is a prompt change with a golden replay and
   a live round trip. With entries off it costs nothing today.
4. **Production-data write guard — DONE** (`src/datasafety`, `tests/test_datasafety.py`).
   - **Which process is production:** a human-installed SYSTEM unit `agentic-*.service`, read
     from the process's cgroup (`0::/system.slice/agentic-<name>.service`). Only root can create
     one. **Reading, flagged:** the ruling says "the paper unit". The other production system
     units (earnings shadow, overreaction screen, weekly report) write production data too, so
     every `agentic-*` system unit counts. Research jobs (user units) and shells (session scopes)
     never do.
   - **What is production data:** the directory tree marked `.agentic-production-data`
     (`~/Agentic/data`, marked 2026-10-08 23:10 UTC). Paths are resolved through symlinks before
     the check.
   - **The guard:** in every other process, an interpreter audit hook, which cannot be removed
     once added, refuses any write into the marked tree. That covers write-mode open and os.open,
     rename and replace in either direction, remove, mkdir, copy, and writes through symlinks.
     Every project package installs it on import, and every ops script imports a package (an
     AST test enforces it). Reads are allowed.
   - **By construction:** `default_data_dir()` is `~/agentic-scratch/data` outside production. A
     `DATA_DIR` pointing into production is refused. `orchestrator run` is refused outside the
     paper unit, since a session on scratch state could double-trade. Read-only commands (`check`,
     `health`, `attribution` and the rest) refresh a snapshot of production into scratch and read
     that. **Exception, flagged:** `orchestrator halt` and `resume`, the emergency path in
     ops/EMERGENCY.md, declare operator writes, so a human at a shell can still stop and restart
     production. A test pins that only that dispatch can declare it.
   - **Research outputs moved:** 61 risk-on backtest artifacts went from `~/Agentic/data` to
     `~/research-data`. Every `~/scratch` script now writes there and reads production through
     the snapshot. The 11:00 ET options timer was re-created with the new paths. Older
     September ad-hoc files were left in place.
   - **Verified live** from a clone against the real tree. Refused: append to audit.jsonl, the
     exact 2026-10-08 strike write, and a write through a fresh symlink. `run` is refused (exit 2).
     `health` ran on the snapshot. **sha256 of audit.jsonl, unserved_symbols.json and
     session_state.json were unchanged before and after.** The full suite is green (new tests: every package
     against every write form, every ops script and package `__main__`, the cgroup parser and the operator pin). The
     deployed tree is identical to the tested one.
   - **4c, RWT and SBLK: no residual strikes.** `unserved_symbols.json` holds only AXIA3 (from
     2026-09-04). **Correction:** RWT and SBLK are **not holdings**. RWT closed 2026-09-23
     (review_close) and SBLK 2026-09-17 (trailing stop); neither is at the broker (34 positions)
     or in the judged book (CELH, BPRE). The 2026-10-08 notes called them held names, which was
     wrong. They are forward-funnel names, and today's session has no holding of either to see.
   - **The production-detection path cannot be exercised before 09:15 ET:** no `agentic-*` unit
     runs Python before then. The cgroup format was confirmed against a live system service on
     this host (`0::/system.slice/ssh.service`). If detection failed, the paper unit would refuse
     `run` and exit 2 at 09:15. **First thing to check this morning:**
     `ssh agentic@137.184.59.200 'grep STARTED ~/Agentic/data/run.log | tail -1; systemctl status agentic-paper --no-pager | head -5'`
5. **Static leverage — DONE**, information only, below.
6. **ITEM 7, Quiver House replication — NOT QUEUED: its specification never reached this
   session.** "Item 7" appears nowhere in the notes or in any transcript on this machine except
   the ruling that refers to it. Nothing was started, and it needs the spec. The 11:00 options
   rerun is in place for it to follow.
7. **Options rerun at 11:00 ET — scheduled**, re-created with research paths:
   `research-options-insession.timer`, 2026-10-09 15:00 UTC, output
   `~/research-data/options_bt_2026-10-09_insession.txt`.

**Item 5 — static leverage, buy and hold** (`~/research-data/lev_static_2026-10-09.txt`). A cash
account cannot borrow, so L× is the index ETF blended with its 2× ETF (SSO, QLD), daily-rebalanced
and synthetic. The 2× leg pays the T-bill rate + 0.5% on the borrowed unit plus the fund's expense.
Index total return comes from Yahoo adjusted closes. No criterion.

| SPY 1993-01 → 2026-10 | CAGR | max DD | that drawdown's window | peak back to peak | worst full year |
|---|---|---|---|---|---|
| 1.0× | +10.84% | −55.2% | 2007-10 → 2009-03 | 4.9 yr | 2008 −36.8% |
| 1.25× | +12.04% | −64.9% | 2007-10 → 2009-03 | 5.3 yr | 2008 −45.5% |
| 1.5× | +13.00% | −74.0% | 2000-03 → 2009-03 | **13.1 yr** | 2008 −53.5% |
| 2.0× | +14.20% | −88.3% | 2000-03 → 2009-03 | 14.5 yr | 2008 −67.2% |

| QQQ 1999-03 → 2026-10 | CAGR | max DD | that drawdown's window | peak back to peak | worst full year |
|---|---|---|---|---|---|
| 1.0× | +10.90% | −83.0% | 2000-03 → 2002-10 | 14.9 yr | 2008 −41.7% |
| 1.25× | +11.56% | −90.5% | 2000-03 → 2002-10 | 17.1 yr | 2008 −50.7% |
| 1.5× | +11.73% | −94.9% | 2000-03 → 2002-10 | 18.2 yr | 2008 −58.7% |
| 2.0× | +10.54% | −98.8% | 2000-03 → 2009-03 | 20.4 yr | 2000 −72.8% |

**1.5× through the two crises:**

| | drawdown, peak → trough | return over the window | back to the peak |
|---|---|---|---|
| SPY 2000–02, 1.0× / 1.5× | −47.5% / **−66.2%** (2000-03-24 → 2002-10-09) | −36.9% / −56.4% | 2006-10 / **2013-05** |
| SPY 2008, 1.0× / 1.5× | −55.2% / **−72.8%** (2007-10-09 → 2009-03-09) | −37.9% / −56.2% | 2012-08 / 2013-04 |
| QQQ 2000–02, 1.0× / 1.5× | −83.0% / **−94.9%** | −74.3% / −91.0% | 2015-02 / **2018-06** |
| QQQ 2008, 1.0× / 1.5× | −53.4% / **−70.6%** | −29.5% / −46.9% | 2010-12 / 2011-07 |

The by-year table for all four levels is in the file.

### DAY TRADING BUILD 2026-10-09 — PRE-REGISTRATIONS for A, B, C and D (written BEFORE any data was pulled or any backtest ran)

**Sources, read in full before writing this.** Both papers came from the University of St. Gallen
repository (SSRN serves a bot check, which was not circumvented); copies are in
`~/research-data/papers/`.
- **A:** Zarattini, Barbon & Aziz, *A Profitable Day Trading Strategy For The U.S. Equity Market*,
  first version 2024-02-16, sample 2016-01-01 to 2023-12-31. Published result for the top 20
  Stocks in Play: total 1,637%, IRR 41.6%, volatility 14.8%, Sharpe 2.81, hit 48.4%, max DD 12%,
  beta 0.00. Long/short only; **no long-only figures and no slippage are reported**, only
  commission.
- **B:** Zarattini, Aziz & Barbon, *Beat the Market: An Effective Intraday Momentum Strategy for
  S&P500 ETF (SPY)*, first version 2024-05-10, data May 2007 to April 2024. Published: Current Band
  + VWAP at 100% equity, 9.7%/yr, Sharpe 1.24, MDD 12%; the same with volatility-targeted size
  ("Dyn"), 19.6%/yr, Sharpe 1.33, MDD 25%; SPY buy & hold 7.2%/yr. The paper's own FAQ (Q24)
  publishes the Dyn version's post-publication months: May–Dec 2024 −4.3, +1.6, +8.2, −2.8, +4.1,
  +6.7, −2.6, +5.7 (**+16.9% compounded**), and Jan 2025 −1.2.

**One discrepancy with the brief, stated rather than chosen silently.** The brief says A's stop is
"at the other side" of the opening range; **the paper's stop is 10% of the 14-day ATR from the
executed entry price**. "Replicate exactly" governs the replication, so A uses the 10%-ATR stop.
The other-side-of-the-range stop runs as a named variant, A-OS, reported but not graded.

**Data limit, stated.** Alpaca's SIP history starts 2016-01. B's in-sample replication therefore
covers **2016-01 → 2024-04**, compared year by year against the paper's own monthly table. The
2007–2015 years cannot be reproduced from this data. A's whole published sample, 2016–2023, is
covered.

#### B — SPY intraday momentum, noise-area method (first, by the ORDER)

- **Data:** Alpaca SIP 1-minute bars, regular session, for SPY and SH, 2016-01-04 → the last
  complete session. The daily close for the gap adjustment is the 15:59 bar's close.
- **Noise area, as published:** for each minute HH:MM, σ(t, HH:MM) = mean over the previous 14
  sessions of |close(t−i, HH:MM) / open(t−i, 9:30) − 1|.
  UB = max(open(t), close(t−1)) × (1 + σ); LB = min(open(t), close(t−1)) × (1 − σ).
- **Decisions only at HH:00 and HH:30, from 10:00 to 15:30.** Long when price > UB, short when
  price < LB, flat inside. Stops are checked only at the same semi-hourly marks: the long stop is
  max(UB, VWAP), the short stop is min(LB, VWAP). VWAP is session-only, from the 1-minute bars'
  volume-weighted prices. A crossing to the opposite boundary closes the position and opens the
  opposite one. Everything closes at the 16:00 close.
- **Fills:** the close of the bar ending at the decision minute.
- **Costs, as published:** $0.0035 per share commission plus $0.001 per share slippage, each side.
  A sensitivity at 2× slippage is reported, not graded.
- **Versions:**
  - **B1, replication, Dyn:** shares = equity(t−1) × min(4, 0.02 / σ_SPY,14d) / open(t), where
    σ is the sample stdev of the last 14 daily returns. Long/short.
  - **B2, replication at 100%:** shares = equity(t−1) / open(t). Long/short.
  - **B3, long-only, BINDING:** long SPY above UB. Below LB, **buy SH instead of shorting**, at
    100% of equity at the day's first decision, 1× max, no margin. SH is priced from its own
    minutes and exits on SPY's mirror stop, SPY crossing back above min(LB, VWAP). **Cash
    account:** a day's capital is used once. A same-day re-entry after an exit would spend
    unsettled proceeds, a good-faith violation, so it is skipped and counted. Same costs on SH.
  - **B3u:** as B3 with same-day recycling allowed, to show what settlement costs. Reported, not
    graded.
- **Reproduction gate (in-sample 2016-01 → 2024-04, B1 against the paper's table):** sign agreement
  in at least 6 of the 8 full years 2016–2023, and CAGR over 2016–2023 within ±50% of the
  paper's same-years compounding, **+19.2%** a year (−12.8, −6.9, +61.1, +6.9, +26.8, +34.8,
  +24.4, +37.2).
- **SUCCESS (B3, post-publication, 2024-05-13 → now):** net CAGR above SPY's total return over the
  same window **and** Sharpe above SPY's. A by-year table is reported.

#### A — Stocks-in-Play 5-minute ORB (second; data harvest, then replication)

- **Universe, point-in-time, delisted names included:** every Alpaca `us_equity` asset, active and
  inactive, on NYSE, NASDAQ, AMEX, ARCA or BATS, excluding exchange-traded products by the asset
  name (the corrected intraday filter). Known limit, reported: a ticker later reused by another
  issuer carries the later issuer's history.
- **Daily screen (as published):** open(t) > $5; mean daily volume over the previous 14 sessions
  ≥ 1,000,000 shares; ATR(14) over the previous 14 sessions > $0.50.
- **Relative volume (as published):** volume of the 9:30–9:35 bar ÷ the mean of the same bar over
  the previous 14 sessions. RVOL ≥ 100%; the top 20 by RVOL trade.
- **Entry (as published):** first 5-minute candle up, a buy-stop at its high; down, a sell-stop at
  its low; doji (open = close) means no trade. The entry is live from 9:35 to the close.
- **Stop loss (as published):** 10% of ATR(14) from the EXECUTED entry. Exit at the stop or at the
  16:00 close. **A-OS variant:** stop at the other side of the opening range.
- **Size (as published):** risk 1% of equity at the stop, total leverage capped at 4×, applied as
  at most 4 × equity / 20 notional per position.
- **Simulation data:** the first 5-minute bar for every symbol passing the daily screen, the input
  for RVOL. **1-minute** full-day bars for each day's top 20; that is finer than the brief's
  5-minute bars at the same request count, and it resolves stop-entry and stop-loss order.
  Everything streams to disk under the memory cap.
- **Costs, calibrated, not a flat bp:** $0.0035 per share commission, plus spread and OPENING
  slippage measured from Alpaca's historical SIP trades and quotes. In a stratified sample of
  triggered entries and stop exits (by year, price band and RVOL band, at least 1,500 entries, the
  post-publication window included), slippage = the first trade price at or through the stop
  level after the trigger, minus the stop level. The half-spread at the trigger comes from the
  quote. The exit at the close pays the half-spread at 15:59. The median by bucket applies to
  every simulated trade, and the published commission-only result is reported beside it.
- **Versions:**
  - **A1:** long/short, as published, 4× cap, commission only (the reproduction) and calibrated
    costs.
  - **A2:** long-only, bullish candles only, as published sizing and 4× cap.
  - **A3, long-only, cash account, BINDING:** as A2 with total gross notional capped at 1× equity,
    pro rata. One trade per symbol per day; each day's capital is used once.
  - **A4:** long-only plus inverse-ETF hedging where relevant. A bearish setup on a stock that has
    a listed single-stock inverse ETF on that date is taken by BUYING that ETF on the same trigger,
    mirrored. Otherwise it is skipped. The count of relevant setups is reported. 1× cap.
  - **A-OS:** A1 and A3 with the other-side stop.
- **Reproduction gate (in-sample 2016–2023, A1, commission only as published):** IRR within ±50%
  of 41.6% (20.8% to 62.4%) **and** Sharpe ≥ 1.4, half the published 2.81.
- **SUCCESS (A3, BINDING, post-publication 2024-02-16 → now):** net CAGR, calibrated costs, above
  SPY's total return over the same window, **and** positive in each half-year (H1 2024 from 02-16,
  H2 2024, H1 2025, H2 2025, 2026 to date). Max drawdown reported.

#### C — LLM catalyst filter on A's daily top 20 (third, on A's output)

- **Categories, fixed now, before any return is seen:** `EARNINGS` (results, beat or miss),
  `GUIDANCE`, `CONTRACT_OR_DEAL` (contracts, partnerships, M&A), `OFFERING_OR_DILUTION`,
  `FDA_OR_BINARY` (regulatory or clinical decision, litigation verdict), `ANALYST_ACTION`,
  `OTHER_NEWS`, `NO_NEWS`.
- **Input:** the Alpaca/Benzinga news archive, headlines and summaries, for the symbol from 16:00
  the prior session to 9:35. No news at all means `NO_NEWS` without a model call.
- **Model:** the cheapest pinned model, `claude-haiku-4-5-20251001`, one forced-tool classification, run
  through the Batches API. Reliability check first: 200 hand-labelled day-symbols (labelled by me
  from headlines, before any return is joined), with accuracy and the confusion matrix reported. If
  accuracy is under 80%, the next pinned tier is tested on the same 200. Cost is reported per
  1,000 classifications and in total.
- **Test:** the "worst" categories are fixed IN-SAMPLE, 2016–2023: those with negative mean net R
  per trade at n ≥ 30. A3 is then rerun excluding them on the binding post-publication window.
  **SUCCESS:** the filtered A3 beats the unfiltered A3 on net CAGR without a deeper max drawdown.

#### D — live paper (after a reproduction gate passes)

- A or B goes live in the aggressive paper sleeve only after its in-sample reproduction gate
  passes. It runs in parallel with the out-of-sample analysis.
- Rules decide entries, stops, exits and sizing. The LLM applies only C's filter, once C is
  measured.
- **PDT, as it applies:** the paper account reports multiplier 1, shorting disabled and equity
  about $100K. The pattern-day-trader rule applies to MARGIN accounts under $25K equity. It does
  not bind a cash account, and it would not bind this equity in a margin account either. **What
  binds instead is settlement:** a cash account may not buy with unsettled proceeds and then sell
  before they settle. The gate already enforces T+1 for aggressive buys. D will add **day-trade
  counting to the gate for the sleeve regardless of account type:** a rolling 5-business-day
  count that refuses a 4th opening day trade whenever account equity is under $25K, whatever the
  account type. It is idle at today's equity and becomes binding automatically if equity ever
  falls under $25K. It will be property-tested with the rest of the gate.
- Entries stay switched off (ruling 2026-10-09) until a strategy passes its gate. The live build
  re-enables only that strategy's source.

### MORNING SUMMARY 2026-10-09 (overnight rules) — the aggressive sleeve is live in paper from today's start; all four risk-on backtests failed their registered criteria

**Superseded in part by RULINGS 2026-10-09 above:** aggressive entries are OFF, and the
sleeve's reward floor is 0.8 not 1.3. RWT and SBLK were funnel names, not holdings.

**Shipped to production.** The droplet HEAD, origin and vps all match at the final notes commit.
The paper unit loads it at its 09:15 ET start on 2026-10-09.
- **Increment A** (e9cba61): the aggressive sleeve at 25% of NAV with a 2% risk budget, its own
  gate caps and T+1 settled-cash rule, and the `attention_momentum` source. Gates: suite green on
  a clean checkout, golden replay **31/31 PASS** with the vote live ($11.55), and the dry run
  produced records end to end. Deployed at 15:10 ET, outside the pre-open hour. A read-only
  `check` on the deployed tree passed.
- **Increment C** (67ccf3e): the weekly's aggressive lines against SPY, and the startup sleeve
  line. Gates: suite green, plus a dry run of `attribution` on a copy of production data.
- Notes: every result below, and the split-adjusted cap defect, restated.

**On a branch:** nothing outstanding. `risk-on-increment-a` was fast-forwarded into main.

**Backtest verdicts (registered criteria; all files in `~/Agentic/data/`):**

| item | verdict | the number that decides it |
|---|---|---|
| 6 attention momentum | NOT MET | mean excess vs SPY −2.42%, CI [−3.38, −1.38] — significantly NEGATIVE (n = 6,361) |
| 2 leveraged trend | NOT MET | CAGR +9.37% vs SPY +10.86%, 1993–2026; deeper drawdown, 3× longer recovery |
| 3 intraday (4 strategies) | NOT MET | every strategy negative every year; gross of all costs the best is +8.9% vs SPY +17.3% |
| 1 options premium | NOT MET on the binding real-chain segment | best: covered calls +14.7% vs SPY +20.3% (2024-02 →) |

**Running or scheduled.** One transient user timer, `research-options-insession`, fires at
2026-10-09 15:00 UTC (11:00 ET). It re-measures the option spread in session (both 10-08
measurements were taken after the close) and reruns item 1 from cache. It decides only whether
covered calls pass on the FULL span; the binding verdict holds under both spreads. Nothing else
is running.

**Today's sleeve, previewed.** As of the 10-08 session the attention screen confirms 0 of 206
recent events on 179 symbols, so the sleeve will probably open nothing this morning.

**Waiting on the human:**
1. **The attention source's base rate is negative at significance.** The live sleeve is
   LLM-judged on top of it. To keep it opening trades while the judged record accumulates, leave
   it. To stop new entries and keep exits running, set
   `config/risk_limits.yaml aggressive_sleeve.entries_enabled: false`.
2. **Increment B, go or no-go**, for its two parts: the opening-gap day-trade screen, whose
   counterpart S1 measured negative, and options in the aggressive sleeve, whose proposed defaults
   are in the increment A entry.
3. **Reward:risk for the sleeve.** A missing target passes; a stated target must clear 1.3×
   against the aggressive stop. Confirm, or require a target.
4. Still outstanding from earlier: the 2 GB swap and the backup-push root commands, and the
   Oct-15 scorecard decisions.
5. Optional: 656 news rows promoted by the split correction were never measured, about 30
   minutes as a capped job. The news source is closed, so they were left.

**One command for status:**
```
ssh agentic@137.184.59.200 'tail -12 ~/Agentic/data/item6_backtests.log; systemctl --user list-timers --no-pager | grep research; systemctl --user list-units --type=service --no-pager | grep research; ls -la ~/Agentic/data/options_bt_2026-10-09_insession.txt 2>/dev/null; tail -3 ~/Agentic/data/run.log'
```

### INTRADAY BACKTEST — RESULT (2026-10-08, item 3, the pre-registered run): NOT MET for all four strategies, in every year; gross of all costs nothing beats SPY either

**Registered criterion first** (net CAGR above SPY, max drawdown smaller than SPY's, positive in at
least 5 of 7 full years). Alpaca SIP 5-minute bars, 2019-01 → 2026-10. Universe: the 60 largest US
equities by trailing dollar volume each January, plus SPY and QQQ. 1% of capital at risk per trade,
day notional capped at 100%. SPY buy & hold: **+17.32% CAGR, −33.7% max DD**.

| strategy | trades (per active day) | hit | avg win / loss | net CAGR | max DD | positive full years | criterion |
|---|---|---|---|---|---|---|---|
| S1 gap follow | 4,550 (4.1) | 43% | +0.84R / −0.85R | **−34.76%** | −96.5% | 0 of 7 | NOT MET |
| S1f gap fade (down-gaps, long) | 3,546 (3.9) | 35% | +1.28R / −1.20R | **−40.50%** | −98.3% | 0 of 7 | NOT MET |
| S2 15-min opening-range breakout | 8,816 (5.0) | 39% | +0.68R / −0.76R | **−53.38%** | −99.7% | 0 of 7 | NOT MET |
| S3 10:00 momentum (top 5 gainers, RVOL ≥ 2×) | 5,096 (3.0) | 19% | +1.31R / −1.40R | **−69.01%** | −100% | 0 of 7 | NOT MET |

**Gross of costs (secondary, NOT graded).** The registered cost model charges 5bp plus the fill
bar's (high − low)/4 per side. That costs 0.41–0.54% of price per round trip, which is 0.23R for
S1 and S2, 0.38R for S1f and 0.81R for S3. It is punitive for megacaps, whose real spreads are a
few basis points, so this read asks whether any edge exists before cost.

| gross of all costs | hit | avg win / loss | CAGR | max DD |
|---|---|---|---|---|
| S1 gap follow | 50% | +0.92R / −0.71R | **+8.86%** | −30.0% |
| S1f gap fade | 40% | +1.38R / −0.85R | −3.10% | −37.8% |
| S2 ORB | 48% | +0.76R / −0.64R | −1.34% | −31.4% |
| S3 momentum | 35% | +1.32R / −0.79R | −11.70% | −64.6% |

With zero cost, only gap-follow is positive, and at +8.86% it still trails SPY by 8.5 points with
a similar drawdown. Real costs sit between zero and the registered model, so no cost assumption
rescues any of the four. **This is the evidence base for increment B's `opening_gap` screen (the
live S1), and the reason B was not built tonight.**

**Defects found and corrected, as data or bug corrections only.** Rules, groups, timing and
criterion are exactly as registered.
1. **Universe (before the first full run completed).** The candidate pool's top 60 by dollar
   volume included exchange-traded products (IVV, XLF, HYG, TLT, GLD, IBIT, TSLL, SMH and others)
   and duplicate lines of one company: FB and META (Alpaca maps the rename backwards), SQ and XYZ,
   GOOG and GOOGL. The registration says "equities". ETPs are now excluded by the asset-master
   name, delisted names stay in, and one company keeps one line, the higher dollar-volume one.
   The stopped run's symbol-years were reused where the name survived; the report lists each
   year's exclusions.
2. **S3 never traded in the first full run (n = 0).** Its stop needs ATR over 20 five-minute bars
   at 10:00, but the code required 20 bars of the CURRENT session, and only six exist by then. The
   registered reading spans the prior session. Fixed; bars were not cached, so all strategies were
   rerun (`intraday_2026-10-08b`). **S1, S1f and S2 reproduce the first run exactly**, to the trade
   count and the hundredth of a percent.
3. **Positive years** counted the partial 2026 year. They now count full calendar years only, as
   registered. No verdict changes.

Files: `~/Agentic/data/intraday_2026-10-08b.{txt,trades.jsonl,s3cands.jsonl,universe.json}`
(the final run); `intraday_2026-10-08.*` (the first full run, S3 empty). Script
`~/scratch/intraday_bt.py`; the pre-fix copy is `intraday_bt_registered_run.py`.

### OPTIONS PREMIUM BACKTEST — RESULT (2026-10-08, item 1, as amended): NOT MET on the binding real-chain test; the spread calibration reruns in session 2026-10-09 11:00 ET

ANALYSIS ONLY. Writing options is forbidden in code by Constraint #2. Nothing here can place an
order, and acting on any result would need a constraint change.

**Verdict first.** Amendment 1a makes the 2024-02+ real chains the binding single-name test.
On that segment **no strategy meets the criterion**, under either spread calibration. SPY total
return over the segment is +20.29% CAGR with a −18.8% max drawdown, so passing needs CAGR ≥ 18.29%
with drawdown no deeper than −11.3%, or CAGR above 20.29%.

| real chains 2024-02 → 2026-10 (binding) | CAGR, all-chain spread 9.9% | CAGR, bucketed spread 24.2% | max DD | verdict |
|---|---|---|---|---|
| A wheel, unfiltered | +11.91% | +11.00% | −12.2% | NOT MET |
| A + F1 earnings | +11.75% | +11.09% | −9.8% | NOT MET |
| A + F2 IV rank | +11.54% | +10.88% | −8.0% | NOT MET |
| A + F3 no post-crash | +11.27% | +10.36% | −11.1% | NOT MET |
| A + F4 no news | +9.96% | +9.14% | −9.4% | NOT MET |
| A + all four filters | +7.30% | +6.92% | −5.4% | NOT MET |
| B covered calls | +14.71% | +13.90% | −17.0% | NOT MET |
| SPY total return | +20.29% | | −18.8% | |

**The full span 2016-04 → 2026-10** is synthetic before 2024-02, as registered. SPY total return
is +15.24% CAGR with a −33.7% drawdown.

| full span | CAGR (9.9% / 24.2% spread) | max DD | registered criterion |
|---|---|---|---|
| A wheel, unfiltered | +12.64% / +11.40% | −26.1% | NOT MET |
| A + all four filters | +8.57% / +7.96% | −20.1% | NOT MET |
| **B covered calls** | **+15.91% / +14.81%** | −28.5% | **MET / NOT MET: spread-sensitive** |
| filter block, all four vs unfiltered | +8.57% vs +12.64% | −20.1% vs −26.1% | NOT MET: lower CAGR |

B's full-span pass depends on the spread assumption and on the synthetic segment. **The synthetic
segment is biased toward the strategies.** On the same days, a synthetic 30-delta put prices a
median **36% richer** than the real contract (n = 957, 2024-02+; mean 91% richer, heavy tail). The
synthetic ATM SPY put-write runs **+3.74%/yr above the CBOE PutWrite index** (tracking error
3.07%/yr, correlation 0.954; amendment 1d). Both point the same way: the amended IV proxy, realized
vol × SPY's VIX/realized ratio, overstates single-name implied vol, so the synthetic years overpay
the writer. Read against real premiums, covered calls trail SPY by about 5.5 points a year. The
upside cap costs more than the premium returns in a megacap bull market.

**Calibration, as amended.** 30-delta put skew (IV at 30 delta ÷ ATM IV) has a pooled median of
**1.036** from 957 real-chain observations (per name where n ≥ 6). The spread was measured twice,
and both measurements were taken after the 16:00 ET close, which is the flaw. All strikes and
expiries gave a 9.9% median. The amendment's bucket, puts at 85–100% and calls at 100–115% of
spot, 14–45 DTE, gave 24.2%, which is implausible for Apple at 14.4%; indicative quotes widen
after hours. **A transient user timer reruns the backtest at 2026-10-09 15:00 UTC (11:00 ET)** with
the spread re-measured in session and everything else cached. Output:
`~/Agentic/data/options_bt_2026-10-09_insession.txt`. Neither spread changes the binding verdict.

Universe, 30 names a year by point-in-time cap (lists in the report): AAPL, MSFT, GOOGL, AMZN,
META, XOM, JNJ and so on through 2016–2020; TSLA and NVDA from 2021; LLY and AVGO from 2022;
PLTR, MU and GE in 2026. Not capped, so absent: V, MA and BRK (SEC reports their shares per
class only), plus DD, APC, FOXA, CI, SNOW, DKNG and DJT in single years.

**How it was run, and what the two-name smoke runs caught before the full run.** The
script is `~/scratch/options_bt.py`. Seven defects were found and fixed in smoke runs on two
names. None of them changes a registered rule, group, filter or criterion.

1. **Universe ranking used split-adjusted closes against point-in-time shares.** This is the
   same defect as the 8-K and news entry above. GE ranked first in 2016 and Apple 18th. Now RAW
   closes are used.
2. **Foreign filers were ranked as US equities** (BABA, NTES). A US equity is now a 10-K filer.
3. **Share counts.** EDGAR's per-concept endpoint served empty series for some registrants, such
   as KO. Now the companyfacts file is used. Multi-class registrants fall back to the diluted
   weighted average, then balance-sheet shares. Hand-verified predecessor registrants are used
   for XOM, DIS, AVGO and DOW. Only facts FILED by the ranking date count, because later filings
   restate comparatives for splits; that is how SHOP ranked fourth in 2022. One company is one
   name (GOOG/GOOGL keep the higher-volume line). Names that still cannot be capped (V, MA, BRK
   report per class only; delisted names with no ticker mapping) are listed in the report.
4. **Starting capital was zero.** The first January rebalance summed an empty book.
5. **Holiday expiries.** A third Friday that is not a session, such as Good Friday 2025-04-18,
   now moves to the prior session.
6. **Cadence: a documented reading of "monthly, nearest 30 DTE, hold to expiry".** From a month's
   first session, the third-Friday expiry is about 15 or 45 days out, and the option is still
   open at the next month's start. Every other month was therefore skipped and the capital sat in
   T-bills. The write now targets the LAST Friday before the next month's first session, about
   25–31 DTE, so it expires inside its own cycle. In the real segment, a name with no contract
   listed that Friday falls back to the nearest monthly. The PUT-index validation leg keeps the
   CBOE third-Friday roll.
7. **Units in the real segment.** Every price series is split-adjusted, but real strikes and
   premiums are raw. Real contracts are now chosen at raw strike = adjusted target × the split
   factor and carried in adjusted units (strike and premium ÷ the factor). The factor comes from
   Alpaca's corporate actions. Also: the nearest strike that actually traded on the write day is
   used, trying the four nearest. A real mark is carried at most three sessions, then synthetic.
   In the smoke run, real-contract coverage of writes from 2024-02 rose from about 45% to 96 of 96.

**Fills, as amended (1c).** Sells fill at mid × (1 − half the quoted spread) and buy-backs at
mid × (1 + half). The spread is each name's median from today's chain snapshot. Real fills are not
observable here, and "a share of the spread" was unstated, so the full half-spread applies
(Constraint #6). Cost is $0.65 per contract.

### DATA DEFECT FOUND AND RESTATED (2026-10-08): point-in-time caps used a split-ADJUSTED close in the 8-K and news backtests; conclusions unchanged, 8-K size bands materially different

**The defect.** The 8-K, news-catalyst and contract-award backtests sized each company as SEC shares
outstanding at t0 × the close at t0. The share count is point-in-time. The close came from
`AlpacaDailyBars`, which requests `adjustment: split`, so it is divided by every LATER split. After
a later forward split the cap is understated (NVDA before 2024-06 by 10×). After a later reverse
split it is overstated, so microcaps that reverse-split 1:20 or more landed in the "large > $20B"
band. Found while building the options universe, where the same pairing ranked GE first in 2016.

**Scope, measured** with Alpaca's corporate-actions split history: the true cap is the recorded cap ×
Π(new_rate / old_rate) over splits with ex-date after t0. Script `~/scratch/split_check.py`; output
and corrected event files in `~/Agentic/data/split_check_2026-10-08/`.

| events file | rows with a cap | cap restated (a split after t0) | band / tier / group changes |
|---|---|---|---|
| 8-K 1.01 / 8.01 | 36,464 | 5,013 | **1,466**: 826 mid→small, 458 large→small, 58 large→mid, 59 mid→large, 38 small→mid/large; benchmark 627 SPY→IWM, 63 IWM→SPY |
| news catalysts | 25,995 | 3,096 | **1,362**: research→measure 147, measure→research 499, below_floor→research 559, below_floor→measure 89, demotions to below_floor 68; benchmark 617 SPY→IWM, 146 IWM→SPY |
| contract awards | 2,801 | 80 | **0**: the result stands unchanged |

**8-K, restated.** Group-level results do not use the cap and are unchanged (1.01 oc5 −0.61; 8.01
−0.69, CI [−1.07, −0.21]). The size-matched secondary is unchanged at the group level: 1.01
size-matched t+5 −0.56, 8.01 −0.63. The by-band lines change materially. The large band was
polluted by reverse-split microcaps.

| oc5 vs SPY by cap band | 1.01 recorded → corrected | 8.01 recorded → corrected | both recorded → corrected | earnings 2.02 recorded → corrected |
|---|---|---|---|---|
| small < $2B | −0.24 → **−0.73** (n 8,206) | −0.55 → **−0.98** (n 12,336) | −1.30 → −1.69 | −0.95 → −1.28 |
| mid $2–20B | −0.89 → −0.45 | −1.04 → −0.19 | −1.47 → −0.60 | −0.64 → −0.16 |
| large > $20B | **−2.77 → −0.38** (n 863) | −1.18 → −0.31 | −1.14 → −0.14 | −0.62 → +0.12 |

Corrected, the post-filing drift is a small-cap phenomenon and large caps are near flat. The ruling
(no widening, no edge) does not change.

**News, restated on the measured rows.** Research tier, corrected: 20,624 events (was 19,735).
Intraday publish → close vs SPY **−0.30, CI [−0.50, −0.11]** (was −0.25, [−0.45, −0.07]).
Next-open → t+5 vs SPY −0.24 (was −0.20); size-matched −0.19, CI [−0.38, +0.01] (was −0.15,
[−0.33, +0.05]). The decisive split is unchanged in sign: intraday −0.30 | gap +0.06 | t+1 −0.11 |
t+5 −0.31. **656 promoted rows were never measured** (below_floor rows were counted, not
measured, as registered): 565 research-tier, 116 in-session. The source stays closed by ruling,
so they were left unmeasured. Measuring them is a ~30-minute capped job if the record should be
complete.

**Live production is not affected.** The live contract-awards path takes Finnhub's current market cap,
where no later split can intervene; no live path multiplies SEC shares by a historical close. The options backtest uses RAW closes
for its caps and facts filed by the ranking date.

### RISK-ON INCREMENT A — the aggressive paper sleeve and the attention-momentum source: BUILT, GATED, DEPLOYED (2026-10-08)

**What it is (redirect item 4 with item 6 as its first source, as amended).** A fourth trading
sleeve, `aggressive`, at **25% of NAV**. The judged sleeve goes 55 → 30. Mechanical 15, baseline 30
and prediction 0 are unchanged. Judged sizing bands now read off a 30% sleeve: 0.6 / 1.5 / 3.0% of
NAV at the 2 / 5 / 10% bands.

- **Gate.** The sleeve has its own cap table, `risk_limits.yaml aggressive_sleeve`: 25% of the
  sleeve per position, 5 concurrent, 100% daily deployment, 50% per sector, $5 dust floor, and an
  `entries_enabled` switch. It also has its own allocation ceiling. Cash-secured, never-negative,
  the kill switch and the drawdown ladder apply exactly as they do to the judged sleeve.
- **Settlement (amendment 3).** Sale proceeds go to an `unsettled_proceeds` ledger and settle on
  the next business day. **Aggressive buys** must fit inside SETTLED buying power (`UNSETTLED_FUNDS`
  rejection otherwise). Judged, mechanical, baseline and sweep orders are unchanged. PDT counting is
  unchanged: the account is cash-type, so it does not apply.
- **Sizing: a fixed risk budget, not the confidence table.** Capital = min(sleeve NAV × 2% / stop,
  sleeve NAV × 25%). Stop = 2.5 × ATR(14)/price, clamped into [4%, 20%], using the screen's own ATR,
  then the ATR source, then the 20% ceiling. Confidence gates entry (floor 50, the vote) and never
  scales size. The post-table scalars apply. Equity only: options in this sleeve are increment B.
- **Exits.** A separate exit engine for the sleeve: trailing stop from the highest close since
  entry at the entry stop distance, an 84-day leash, no thesis reviews. Restart replay keeps each
  sleeve's positions in its own engine.
- **Source `attention_momentum`** (Class 2, cap 4/day, `signals.yaml`). A once-per-morning screen
  at or after 09:35 ET over this system's OWN audit records: decisions and stage rejections from
  the event sources in the last 10 calendar days. It applies the item-6 confirmation (pre-event
  high, 2× volume, positive excess) on the latest completed session at offset 1–3. One item per
  ticker per morning; an event already confirmed earlier is skipped. The priced-in check is exempt
  for this source only. It sits outside convergence in a market-data-screen family. Prompt branch:
  judge room to run; do not decline for the move or its age; decline squeezes; long only.
- **Reward:risk, an interpretation flagged for the human.** A momentum position has no target, so
  a missing target PASSES. A stated target must clear `min_ratio` against the aggressive stop. The
  judged sleeve's annualized hurdle is not applied. The alternative is to require a target. That is
  stricter and would block most attention trades, which is why it was not picked silently.
- **Attribution.** Strategy `aggressive` is partitioned out of the judged trails and the book
  beta. The liquidity buffer reserves the sleeve's daily deployment.

**Gates, all passed:**

| gate | result |
|---|---|
| full suite, clean checkout of the branch on the droplet (capped user service) | green, exit 0 |
| golden replay, vote live, all 31 cases (two new: `attn-gnrc-8k-confirmed-breakout`, `attn-aemd-microcap-squeeze-decline`) | **31 / 31 PASS**, $11.55; GNRC long/62, vote held 3/3; AEMD declined at 82 |
| live dry run of the changed path (`ops/experiments/attention_dry_run.py`) | today: 130 events on 107 symbols, 0 confirmed; 15-morning replay: 48 records end to end, ~3.2 a day |

One vote in the replay overturned a verdict: `pelosi-intc-calls-entry`, no_position/80 to
long/50. The case still graded PASS under its existing expectation. It is noted for the vote
stability read.

**Deployed** after the 15:10 ET gate result, outside the pre-open hour. The paper unit picks it up
at its next session start (2026-10-09). **Read with the attention-momentum result below:** the
mechanical screen's base rate is negative at significance. The live sleeve is LLM-judged on top of
it. Turning entries off is one config value, and is the human's call.

**Increment C: BUILT AND DEPLOYED the same evening (67ccf3e).** The weekly attribution prints two
aggressive lines, since inception and over the trailing four weeks. Each gives trades (open), P&L
on deployed capital, the per-trade mean return and hit rate, and the mean excess vs SPY over each
trade's OWN window, the same measure item 6 graded, so idle sleeve cash never dilutes it. The
sleeve is its own bucket, outside every class, alpha line and the book beta. The startup sleeve
line now shows `aggressive 25%`. Gates: full suite green on a clean clone; new test
`test_the_weekly_reports_the_sleeve_against_spy_in_its_own_bucket`; the `attribution` command
ran end to end (exit 0, 445 lines) against a COPY of production data. No prompt changed, so no
golden replay was needed. The line stays absent until the sleeve's first fill.

**Increment B: NOT built, held for the human.** It has two parts:
1. **`opening_gap` screen and the 15:50 ET close rule.** This is the live counterpart of item 3's
   S1, which measured −34.8% CAGR net and +8.9% gross of ALL costs, against SPY's +17.3%.
   Building a live source on a measured-negative base rate is the human's call.
2. **Options in the aggressive sleeve.** This needs a sleeve field on option orders and
   per-sleeve premium accounting in the gate (today the 20% aggregate and 5% short-dated pools
   are judged-sleeve pools). It also needs two design choices. Proposed defaults: premium at risk
   = the 2% risk budget, not halved, because the premium is the stop; and the judged option exits
   (forced pre-expiry close, T−1 or T−5) without reviews. Ready to build on a go.

### ATTENTION-MOMENTUM BACKTEST — RESULT (2026-10-08 18:17 UTC, item 6, the pre-registered run): criterion NOT MET; the mechanical screen loses to SPY with the CI excluding zero

**Run.** All 65,574 harvested events (8-K 39,848; news 23,152; contract awards 3,213; congressional
1,054; Form 4 430) on 5,677 tickers, rules exactly as registered: confirmation within t0+1..t0+3
(close above the five-session pre-event high, volume ≥ 2× the 20-session average, positive excess
since t0−1), entry next open, 2.5 × ATR(14) trailing stop from the highest close, 60-session cap,
15bp per side, faders included. 57 minutes under the capped user service, exit 0, peak RSS ~160 MB.

| outcome | events |
|---|---|
| unconfirmed (counted, not traded) | 58,244 |
| closed trades | **6,361** |
| still open / confirmed, entry pending | 321 / 22 |
| no bars | 626 |

Confirmation rate 10.3% of events with bars; offsets t0+1 4,171, t0+2 1,391, t0+3 1,142.

| closed trades, n = 6,361 (3,036 tickers) | value |
|---|---|
| hit rate | 34% |
| average winner / average loser | +25.09% / −14.39% → **payoff 1.74** |
| net return mean / median | −1.06% / −4.61% |
| **excess vs SPY mean** (ticker-cluster bootstrap 95% CI) | **−2.42% [−3.38%, −1.38%]**, median −5.70% |
| excess vs QQQ mean (CI) | −2.84% [−3.79%, −1.87%] |
| equal-weight curve (one unit per open trade) | +175% total, max drawdown −46.5% (trough 2022-10-21) |
| exits | trailing stop 5,933, time cap 428; median hold 21 sessions |
| years with positive mean excess vs SPY | **4 of 11** (2016, 2020, 2022, 2023) |

**SUCCESS CRITERION (mean excess vs SPY > 0 with the cluster CI excluding 0; payoff ≥ 1.5;
positive in ≥ 60% of years): NOT MET.** The payoff leg passes (1.74); the other two fail, and the
first fails the wrong way: the interval excludes zero on the NEGATIVE side. The 2026 entries are
the worst year (n = 1,230, excess −6.87%, hit 28%).

| by source | n | hit | payoff | excess vs SPY mean | median |
|---|---|---|---|---|---|
| 8-K | 3,700 | 32% | 1.71 | −3.50% | −6.84% |
| news | 2,805 | 36% | 1.88 | −0.74% | −4.37% |
| contract awards | 126 | 43% | 1.57 | −0.67% | −2.15% |
| congressional | 15 | 0% | — | −11.51% | −10.69% |
| Form 4 | 8 | 12% | — | −11.53% | −11.62% |

**Named cases.** **BE:** nine events (five 8-Ks 2025-10 → 2026-04, four congressional 2026-08); none
confirmed, so the screen never traded BE — its run happened outside any confirmation window the
rule recognises. **VST:** seventeen events; one closed trade (t0 2026-01-06, 8-K + news, confirmed
01-09 at volume ×3.3, entry 01-12 at 164.67, trailing stop 02-02, **−4.56%**, −4.40% vs SPY); two
open from this week (news, entries 10-06 at 151.47 and 10-07 at 154.77, marked +9.9% and +7.6%).

**Exploratory split, NOT registered (read as a description, not a rule; no subset is
proposed for trading):**

| slice | n | excess vs SPY mean | 95% CI | median |
|---|---|---|---|---|
| entry < $5 | 1,489 | +2.23% | [−0.81, +5.65] | −9.52% |
| entry $5–20 | 1,952 | −4.02% | [−5.39, −2.56] | −6.93% |
| entry $20–100 | 2,097 | −2.82% | [−3.94, −1.69] | −4.35% |
| entry ≥ $100 | 823 | −5.98% | [−7.69, −4.33] | −4.28% |
| excess at confirmation < 5% | 1,578 | −1.02% | [−2.01, −0.05] | −3.46% |
| excess 5–15% | 2,286 | −1.09% | [−2.30, +0.21] | −5.25% |
| excess 15–40% | 1,718 | −0.94% | [−3.12, +1.68] | −8.46% |
| **excess ≥ 40% (squeeze-like)** | 779 | **−12.39%** | [−15.71, −8.85] | −19.08% |
| volume ×2–3 / ×3–6 / ≥ ×6 | 3,063 / 1,923 / 1,375 | −0.96% / −2.14% / −6.05% | — | — |

No slice is positive with its interval clear of zero. The sub-$5 slice's positive mean is a
lottery shape (median −9.5%). The one sharp structure is the squeeze tail: confirmations already
40%+ ahead of SPY lose 12 points on average, and more volume is worse, not better. The live prompt
already tells the model to decline squeezes; this says that instruction carries real weight.

**What this means for the live sleeve (the human's call, flagged at the top of the morning
summary).** The redirect made attention-momentum eligible for the aggressive sleeve immediately,
ahead of this result, and the live sleeve is LLM-judged where this backtest is purely mechanical
(every confirmation traded, faders included) — so the backtest is the screen's base rate, not a
measurement of the judged sleeve. That base rate is now measured negative at significance. Deployed
as ruled (paper, 2% risk per trade, five positions). The lever, if the human wants the sleeve to
stop opening attention trades before the judged record accumulates, is one config value:
`config/risk_limits.yaml aggressive_sleeve.entries_enabled: false` (exits keep running).

Files: `~/Agentic/data/attn_backtest_2026-10-08.{txt,log,trades.jsonl}`; split script
`~/scratch/attn_split.py`.

### LEVERAGED TREND BACKTEST — RESULT (2026-10-08, item 2, the pre-registered run as amended): criterion NOT MET; the rule trails SPY over the full span

ANALYSIS ONLY. Nothing is built: a leveraged ETF or a calls expression is structural leverage, which
CLAUDE.md's posture ("aggression lives in signal selection and sizing conviction, never in leverage
or structural exposure") rules out without a constraint change.

**Data, as run.** 1993-11-11 → 2026-10-08. SPY total return from Yahoo adjusted closes (Stooq,
named in the amendment, now serves a JavaScript proof-of-work bot check; it was not circumvented —
Yahoo's adjusted series includes dividends, so the amendment's "dividends excluded" flag no longer
applies). Real SSO from 2006-06-21 and UPRO from 2009-06-25; synthetic daily-rebalanced 2×/3×
before (SPY TR × leverage, minus 0.89%/0.91% expense, minus T-bill + 50bp on the borrowed
fraction). VIX from CBOE's full history; T-bill from Yahoo ^IRX (FRED timed out).

| synthetic vs real, close-to-close where the ETF exists | mean gap | tracking error | CAGR gap | sessions |
|---|---|---|---|---|
| 2× vs SSO | +0.40%/yr | 3.64%/yr | +0.20%/yr | 5,106 |
| 3× vs UPRO | +0.25%/yr | 2.99%/yr | +0.30%/yr | 4,348 |

The synthetic legs run slightly rich (0.2–0.3%/yr), which flatters the pre-2006 span a little.

| full span 1993-11 → 2026-10 | CAGR | max DD (window) | recovery | worst month | switches/yr |
|---|---|---|---|---|---|
| SPY buy & hold | +10.86% | −55.2% (2007-10 → 2009-03) | 1,773 days | −16.5% | — |
| **RULE (F1 trend, registered)** | **+9.37%** | **−57.7%** (1999-07 → 2003-04) | **5,045 days** | −24.2% | 20.5 |
| ALT F2 (50 > 200) | +12.42% | −50.3% (2018-01 → 2020-03) | 1,295 days | −22.4% | 15.6 |
| ALT F5 (10-month) | +10.54% | −60.6% (2018-01 → 2019-10) | 2,831 days | −22.4% | 16.4 |
| RULE, 3× state as 60-delta SPY calls (variant, not graded) | +13.17% | −61.9% (1999-07 → 2009-07) | 5,219 days | −20.1% | 20.5 |

Time in state under the rule: 3× 57%, 2× 14%, 1× 6%, cash 23%.

| regime (peak-to-trough window) | RULE | ALT F2 | ALT F5 | SPY |
|---|---|---|---|---|
| 2000–02 | −45.9% | −30.6% | −33.3% | −47.5% |
| 2008 | −32.7% | −16.1% | −16.7% | −55.2% |
| 2020 | −35.0% | −46.6% | −29.1% | −33.7% |
| 2022 | −25.0% | −18.3% | −32.7% | −24.5% |

**SUCCESS CRITERION (CAGR ≥ SPY + 3% with max DD ≤ SPY's and recovery ≤ SPY's): NOT MET** on all
three legs — CAGR 1.5 points BELOW SPY, drawdown 2.5 points deeper, recovery nearly three times
longer.

**Reading.** The trend filter does what it says in slow bears (2008: −32.7% against −55.2%), but
the rule pays for it in whipsaw years, where 3× exposure re-enters just before a fast reversal:
1994 −24.5 vs +0.4, 2000 −36.2 vs −9.7, 2015 −28.7 vs +1.2, 2018 −30.4 vs −4.6. Twenty switches a
year at 15bp is ~3%/yr of friction alone. The 2000–02 bear was not avoided at all (−45.9% vs
−47.5%): the VIX and realized-vol legs kept the rule out of 3× but the F1 trend leg flipped back
in on every bear-market rally. None of the alternates meets the criterion either: ALT F2 clears
the CAGR bar (+1.56 over SPY, not +3) and the drawdown bar, and fails nothing else — it is the
only leg worth naming, and it was an alternate, not the registered rule. The calls variant raises
CAGR by being longer-convexity in the 3× state and deepens the drawdown. Nothing here is a
candidate for paper.

Result file: `~/Agentic/data/lev_trend_2026-10-08.txt` on the droplet. Defect found and fixed
BEFORE the graded numbers were read: the calls variant priced "60 DTE" as 60 SESSIONS to expiry and rolled at expiry; it now
prices 60 calendar days (42 sessions, T = 42/252) and rolls monthly (every 21 sessions), as registered. The registered rule was unaffected.

### REDIRECT 2026-10-08: RISK-ON — item 4 design and build plan; PRE-REGISTRATIONS for items 1, 2, 3 and 6 (written BEFORE any of those backtests ran)

Supersedes the maintenance-mode and search-closed rulings. Kept: contract awards measuring, the
mechanical control arm, the weekly scorecard. Constraint #6 holds throughout: nothing below is
sized off P&L or a target.

**ITEM 4 — THE LIVE AGGRESSIVE PAPER SLEEVE (design; built in increments, each behind the deploy
gates: suite green, golden replay where a prompt changes, live dry-run of the changed path, no
deploy inside the pre-open hour).**
- **Allocation:** a new `aggressive` sleeve at **10% of NAV, carved from the judged sleeve** (55 →
  45; mechanical 15 and baseline 30 unchanged). The ruling says "open it"; the weight was not stated,
  so the smaller measurement-first size applies (Constraint #6); raising it is a one-line ruling.
- **Gate (deterministic, own cap table `aggressive_sleeve`):** max single position 25% of the
  sleeve's NAV; max 5 concurrent; daily deployment 100% of the sleeve (it turns over intraday);
  sector 50%; long calls/puts only, premium at risk ≤ 50% of the sleeve, short-dated allowed
  through the existing selector (7 DTE floor, T−1 close); cash-secured, no margin, kill switch,
  drawdown ladder and never-negative exactly as the judged sleeve. Day trades: the account is a
  cash account — the gate already reserves settled cash per order; a same-day round trip on
  settled cash is permitted and the proceeds are not reused until settled (no good-faith
  violation); PDT counting applies only to margin accounts and stays as written.
- **Sizing — a fixed risk budget, not the confidence table:** R = **1% of the aggressive sleeve's
  NAV per trade** ($100 on $10k). Equity: shares = R / (entry − stop), stop = the LLM's named
  structure stop (ORB low, pre-event high) clamped into [1%, 8%] of price, or 2.5 × ATR(14) when
  none is named; capped by the single-position cap. Options: premium at risk = R. The verdict's
  confidence gates entry (floor 50, unchanged) but never scales size. The self-consistency vote
  runs on swing candidates (attention momentum) and is OFF for intraday candidates (a vote is
  minutes; the sleeve's protection there is the risk budget).
- **Candidate sources, LLM-judged:** (1) **`attention_momentum`** (item 6f, eligible now): events
  already in the funnel from the last 1–3 sessions (congressional, Form 4, contract awards, 8-K)
  confirmed by the item-6 thresholds below; prompt guidance: priced-in and staleness checks OFF,
  judge room to run (theme, catalyst pipeline, crowding); horizon 20–60 sessions; exit by an ATR
  trailing stop. (2) **`opening_gap`** (item 3's live counterpart): a liquid universe (the 150
  largest US equities by trailing-60-session dollar volume plus SPY/QQQ/IWM and the nine sector
  SPDRs, rebuilt nightly from the bars cache) screened at 09:35–09:45 ET for a gap ≥ 3% vs the prior
  close with relative volume ≥ 2× in the first 15 minutes; judged as a day trade; exit at the
  stop or by **15:50 ET**, never held overnight. (3) Either source may be expressed as a short-dated
  long option through the existing doors when the LLM names a catalyst inside the window.
- **Measurement:** own attribution bucket `aggressive`, partitioned out of the judged alpha line;
  the weekly prints the sleeve's return vs SPY since inception and over the trailing four weeks,
  and the forward engine grades its candidates by source like any other.
- **Increments:** **A** — sleeve + gate caps + risk-budget sizing + `attention_momentum` source +
  prompt branch + ATR trailing stop + attribution bucket + tests + golden case + live round trip.
  **B** — `opening_gap` screen, the 15:50 close rule, minute-bar context in the prompt. **C** —
  the weekly lines. A ships first; nothing trades in the sleeve until A is deployed, and a mid-session
  deploy does not touch the running process, so the sleeve's first session is the one after the
  deploy.

**ITEM 6 — ATTENTION-MOMENTUM, PRE-REGISTERED (backtest on the harvested event history).**
- **Universe:** every event already harvested: contract awards 2019–2026 (3,728 mapped events, all
  tiers), news catalysts 2015–2026 (research + measure tiers, 23,500 ticker-days), congressional
  and Form 4 funnel events since 2026-08 (thin, included), 8-K 1.01/8.01 2024–2026 (40,446). One
  event per ticker per day; t0 = the event's first tradeable session.
- **Confirmation (exact thresholds):** on the first session s ∈ {t0+1, t0+2, t0+3} where ALL hold:
  close(s) > max close of the five sessions before t0 (the pre-event high); volume(s) ≥ 2.0 ×
  the 20-session average volume ending at t0−1; close(s)/close(t0−1) − 1 > SPY's return over the same
  span (positive excess since the event). Unconfirmed events are counted, not traded.
- **Entry:** next open after s. **Exit:** trailing stop = highest close since entry − 2.5 × ATR(14)
  (ATR at entry, recomputed daily), evaluated at each close, filled at the next open; time cap 60
  sessions; no profit target. Net 15bp per side. Faders included: every confirmed event is a trade.
- **Reported:** n events, n confirmed, hit rate, average winner vs average loser (payoff ratio),
  mean and median net return, mean excess vs SPY and vs QQQ over each trade's own window, equal-weight
  strategy max drawdown (one unit per trade, overlapping), by year and by source; cluster bootstrap
  by ticker; **BE and VST** as named cases with their event, confirmation session, entry, exit and
  return.
- **Success:** mean excess vs SPY > 0 with the cluster-bootstrap CI excluding 0; payoff ratio ≥ 1.5;
  positive in ≥ 60% of calendar years; and the same read vs QQQ reported (not a gate).

**ITEM 1 — OPTIONS PREMIUM SLEEVE, PRE-REGISTERED.**
- **Data (the honest limit):** Alpaca serves historical option-contract bars only from 2024-02; no
  free source has 2016–2023 chains. So two segments: **2024-02→ real chains** (Alpaca options bars,
  the selector's own feed) and **2016→2024-01 synthetic premiums**: Black–Scholes from the daily
  close, the risk-free rate (3-month T-bill from FRED), and an IV proxy — VIX for SPY; for single
  names VIX × (the name's trailing-60-day realized vol / SPY's). The synthetic segment is labelled
  as such everywhere and the 2024+ segment is the check on it (synthetic vs real premium on the same
  days, reported). Universe: SPY plus the 30 largest US equities by market cap at each year-start
  (point-in-time list from the bars cache and SEC shares).
- **Strategies:** (A) cash-secured puts: write the 30-delta put nearest 30 DTE at the monthly open,
  hold to expiry; assigned → hold the shares and write 30-delta covered calls monthly until called
  (the wheel); capital = strike × 100 reserved at write (fully cash-secured, no margin — the
  backtest never writes more than cash covers). (B) covered calls on a buy-and-hold position
  (30-delta, 30 DTE, monthly). Costs: $0.65 per contract plus half the spread (real segment) or
  1% of premium (synthetic).
- **Filters, tested JOINTLY as a block, not one at a time (the LLM-filter proxy):** F1 no earnings
  inside the expiry window (earnings dates from the earnings-shadow log and 8-K 2.02 history); F2
  IV rank ≥ 50% (trailing 252-day rank of the IV proxy); F3 no write within 3 sessions after a ≥ 5%
  down day; F4 skip names with a news-catalyst event (the harvested news set) in the prior 3
  sessions. Report unfiltered, each filter alone, and all four together.
- **Reported:** total return vs SPY, CAGR, max drawdown, worst month, Sharpe, assignment rate, by
  year, by segment (synthetic / real). **Success:** CAGR ≥ SPY − 2% with max drawdown ≤ 0.6 × SPY's,
  or CAGR > SPY; the filtered block must beat the unfiltered on CAGR without raising drawdown.

**ITEM 2 — LEVERAGED TREND SLEEVE, PRE-REGISTERED.**
- **Data:** SPY, SSO (2×), UPRO (3×) daily bars 2016→ (Alpaca); VIX daily close (CBOE). One regime
  (2016–2026 bull with 2018/2020/2022 drawdowns) — flagged.
- **Filters evaluated daily at the close, executed at the next open, 15bp per switch, tested as
  ONE rule family:** F1 SPY close > 200-day SMA; F2 50-day SMA > 200-day SMA; F3 VIX close < 20;
  F4 SPY 20-day realized volatility < 20% annualized; F5 SPY close > its 10-month SMA at the last
  session of the month (Faber). **Rule:** 3× (UPRO) when F1 ∧ F3 ∧ F4; 2× (SSO) when F1 ∧ (F3 ∨ F4);
  1× (SPY) when F1 only; cash (T-bill rate) otherwise; F2 and F5 reported as alternates for F1.
  Also reported: SPY-calls expression (synthetic 60-delta, 60 DTE, rolled monthly) for the 3×
  state, as the capital-efficient variant.
- **Reported:** CAGR vs SPY, max drawdown, time to recover from the max drawdown, worst month,
  turnover, time in each state, by year. **Success:** CAGR ≥ SPY + 3% with max drawdown ≤ SPY's and
  recovery time ≤ SPY's.

**ITEM 3 — INTRADAY SLEEVE, PRE-REGISTERED.**
- **Data:** Alpaca SIP 5-minute bars 2019-01→2026-10 (1-minute for 2019+ is ~100M bars; 5-minute
  is 8M and fits the droplet); universe: the 60 largest US equities by trailing-60-session dollar
  volume, rebuilt each January (point-in-time), plus SPY and QQQ.
- **Strategies, each pre-registered, long-only:** (S1) **opening gap, follow:** gap ≥ 2% up at the
  open vs the prior close; buy when the first 15 minutes' high is broken; stop at the 15-minute
  low; exit at the stop or 15:50 ET. (S1f) **opening gap, fade** (reported, the mirror): gap ≥ 2%
  down, buy at 09:45 if price is above the 09:30 open, stop at the day's low so far, exit at the
  stop or 15:50 — long-only, so only down-gaps are faded. (S2) **15-minute opening-range breakout:**
  any universe name whose first-15-minute relative volume ≥ 1.5× its 20-day average for that
  window, buy on the break of the range high, stop at the range low, exit at 2R or 15:50. (S3)
  **intraday momentum:** at 10:00 the five largest gainers since the open with RVOL ≥ 2×, buy,
  trailing stop 1 × ATR(5-min, 20 bars), exit at the stop or 15:50.
- **Costs:** 5 bps per side plus half the quoted spread (5-minute bar high-low/4 as the proxy),
  $0 commission; **sizing:** equal risk, 1% of capital per trade, capital 100% of the sleeve.
- **Reported, by year and pooled:** net return, CAGR, Sharpe, hit rate, average win vs average
  loss, max drawdown, trades per day, vs SPY buy-and-hold. **Success:** net CAGR > SPY with max
  drawdown below SPY's over 2019–2026 and positive in ≥ 5 of 7 full years.

All four backtests run under the capped user service, detached, restart-safe; each writes to
`~/Agentic/data/<name>_2026-10-08.*`. Order of launch: 6 (uses harvested data), then 2 (cheapest),
then 3, then 1 (the options data pull is the heaviest).

**AMENDMENTS 2026-10-08 (human, before any launch; the registrations above read as amended):**
1. **Options (item 1):** (a) pre-2024 single-name IV proxy = the name's 30-day realized vol × SPY's
   contemporaneous implied-to-realized ratio (VIX / SPY 30-day realized), labelled synthetic; the
   2024+ real chains are the BINDING single-name test. (b) a put-skew adjustment for 30-delta puts,
   calibrated from the 2024+ real chains (skew = 30-delta put IV / ATM IV by name and DTE bucket),
   applied to the synthetic segment. (c) fills at mid minus a share of the quoted spread calibrated
   from the real chains (median fill-vs-mid by moneyness bucket), never at mid. (d) the synthetic
   SPY put-write leg is validated against the CBOE PutWrite index (PUT) over the same years and the
   tracking gap reported.
2. **Leveraged trend (item 2):** extended with synthetic daily-rebalanced 2× and 3× SPY from 1993
   (SPY total return × leverage, minus the ETFs' expense ratios 0.89%/0.91% and a financing cost at
   the 3-month T-bill + 50bp on the borrowed fraction, daily), real SSO/UPRO where they exist
   (2006/2009→), synthetic-vs-real tracking gap reported; results by regime including 2000–02,
   2008 and 2020; criterion unchanged, evaluated on the full span. Data for 1993→: SPY daily from
   Alpaca covers 2016→ only, so the 1993–2015 span uses Stooq's free SPY daily history (dividends
   excluded there — flagged; the real-ETF overlap checks the gap) and the VIX from CBOE's full
   history.
3. **Intraday (item 3) and the item-4 gap screen — PDT and settlement, as they apply:** the paper
   account is `multiplier 1`, shorting disabled, options level 3, equity ~$100k, with
   `pattern_day_trader` and `daytrade_count` unset — i.e. a CASH-type account: **PDT does not
   apply** (PDT is a margin-account rule, and even in a margin account it would not bind above
   $25k equity). What applies to a cash account is **settlement**: a sale's proceeds settle T+1 and
   may not fund a purchase before then (buying with unsettled funds and selling before settlement is
   a good-faith violation; Alpaca restricts live cash accounts after three in a year). The intended
   live venue is Alpaca live, same account type, same rules. **What the gate enforces today:** PDT
   counting when `account_type: margin` and NAV < $25k (`pdt` block, `_check_pdt`, unchanged); the
   reserve-then-settle cash model asserts never-negative against `cash − reserved_cash`, but
   `record_fill` books sale proceeds straight into `cash` — **no T+1 bucket**, so a same-day
   re-use of proceeds would pass the gate and be caught only by the venue. **Added to increment A:**
   an `unsettled_proceeds` ledger in `risk_gate.state` — sale proceeds settle on the next business
   day and are excluded from buying power until then; the aggressive sleeve's daily turnover is
   therefore bounded by settled cash, which is the venue's own rule. Property-tested like the rest
   of the gate. The item-3 backtest stays as registered (its 1%-risk sizing is per trade; capital
   reuse within a day is not assumed).
4. **Sleeve size:** aggressive sleeve **25% of NAV** (judged 55 → 30; mechanical 15, baseline 30
   unchanged), **risk budget 2% of the sleeve per trade** ($500 on $25k). The judged sizing bands
   read off a 30% sleeve from the deploy (0.6 / 1.5 / 3.0% of NAV at 2/5/10% of sleeve).

### MERGER-ARBITRAGE BACKTEST — RESULT (2026-10-08 07:13 UTC, the pre-registered run on the corrected universe): criterion NOT MET; the spread premium is real but it is a beat-cash return, not a beat-SPY one

**Universe and coverage (check 2 first, because it frames everything):** 3,082 single-filer
DEFM14A / SC 14D9 filings 2016-01..2026-10 (228–345 a year). Ticker from the EDGAR index 825,
recovered from the filing's cover text 685, **no ticker recoverable 1,572 (51%)**. Of those 1,572,
**1,001 stopped filing within 9 months of the proxy (absorbed — completed or taken private), 457
kept filing a year on (broke, or the filer was the surviving company), 114 indeterminate.** So the
measured set still under-represents COMPLETED deals (completions have short holds and small
positive returns, so the missing mass would raise the completion share and the hit rate, lower
the unresolved share, and leave the annualized level roughly where it is). Excluded in addition:
acquirer-side proxies 452, equity < $100M or unknown 237, price < $1 23, still inside their 12
months 103. **Measured: 772 deals.** Measured break rate **2.7%** against the 5–10% historical
reference — low for two reasons: breaks that were never announced with the registered phrases sit
in "unresolved" (294 deals held to the 12-month cap), and the dropped no-ticker set is
completion-heavy, which cuts the other way. The by-source split: index-ticker deals annualized
net ROC +2.14% (excess −13.3%), text-recovered deals +4.36% (excess −7.7%).

| headline (772 deals, entry next open after announcement, exit at delisting / termination / 12-month cap, long-only, net of 15bp) | value |
|---|---|
| completed / break / unresolved | 457 (59%) / 21 (3%) / 294 (38%) |
| net return per deal: mean / median / hit | +2.02% / +1.40% / 67% |
| median hold | 178 days |
| **annualized net return on capital** (capital-day weighted) | **+3.37%** (per-deal annualized median +4.85%) |
| **annualized net excess vs SPY** | **−10.18%**, 5,000-draw bootstrap CI **[−15.0%, −4.8%]**, P(≤ 0) = 1.000 |
| worst year (annualized net excess) | **−27.65% (2023)**; 7 of 11 years below −10% |
| breaks: loss mean / median / p10 / worst | −25.4% / −19.6% / −68.3% / −72.3%; 81% of breaks lose |

By year, annualized net excess: 2016 −19.1, 2017 −13.8, 2018 −19.9, 2019 −24.0, 2020 −13.7, 2021
+7.3, 2022 −10.5, 2023 −27.7, 2024 −7.7, 2025 −4.8, 2026 +10.8 (n 32–157). **Criterion (annualized
net excess ≥ +3% with the bootstrap lower bound > 0; no year below −10%): NOT MET on all three
legs.** Read: the deal spread is captured — cash deals complete 75% of the time at a median +1.39%
in 126 days, and the 0–5% entry-spread bands complete 93% with hit rates of 88–92% — but that is
a ~3–5% annualized return on capital, i.e. a risk premium of T-bill-plus size, and the registered
benchmark is SPY over a decade that returned ~13% a year. Long-only, unhedged, the strategy cannot
beat SPY; it would beat cash. A cash or T-bill benchmark, or a hedged stock-deal leg, would be a
different, unregistered criterion and is not claimed here.

**By consideration:** cash n=446 (75% complete, ROC +2.3%, excess −9.0%); stock n=109 (37% complete,
breaks 7%, mean +10.8% on a +1.15% median — a right tail of acquirer rallies, excess 0.0%); mixed
n=136 (ROC +6.2%); unknown n=81 (ROC −12.2%).

**Item 2c — do stamped determinants sort outcomes?**

| stamp | YES: n, complete, breaks, ann. ROC | NO: n, complete, breaks, ann. ROC |
|---|---|---|
| HSR mentioned at announcement | 527, 66%, 3%, +4.9% | 245, 44%, 2%, +0.9% |
| second request within the window | 83, 59%, **6%**, +3.1% | 689, 59%, 2%, +3.4% |
| CFIUS mentioned | 61, 64%, 2%, **−7.2%** (mean −4.8%) | 711, 59%, 3%, +4.4% |
| "financing condition" text present | 308, 80%, 1%, +9.8% | 464, 45%, 4%, +0.6% |
| unsolicited / hostile language | 465, 63%, 2%, +2.6% | 307, 53%, 4%, +4.5% |

Caveat on the financing stamp: it is text presence, and the phrase almost always appears as "NOT
subject to a financing condition" — the YES group is the well-documented, fully-financed deal, which
is why it completes 80% of the time. A real stamp needs the negation parsed. The **spread at entry**
is the stamp that sorts (cash deals with a parsed price, n=364):

| entry spread | n | complete | breaks | net ret mean / median | ann. ROC | ann. excess vs SPY |
|---|---|---|---|---|---|---|
| < 0% (above the offer) | 32 | 59% | 3% | −6.4% / −0.9% | −11.2% | −15.5% |
| 0–2% | 98 | **93%** | 0% | +1.1% / +1.2% | +3.2% | −9.1% |
| 2–5% | 82 | 93% | 2% | +0.5% / +2.2% | +1.4% | −10.6% |
| 5–10% | 38 | 79% | 0% | +1.2% / +1.2% | +2.5% | −7.8% |
| 10–20% | 52 | 77% | 2% | +3.7% / +2.5% | +7.5% | −3.1% |
| **> 20%** | 62 | 69% | **6%** | +8.2% / +2.6% | **+17.1%** | **+2.9%** |

Wide spreads predict both breaks (6% vs 0%) and return (the classic gradient): the only band with
a positive excess vs SPY is > 20% (n=62, 5 years' worth of ~12 deals a year), and that is where a
judged filter would have a job — sorting the wide-spread deals' break risk (regulatory, financing,
hostile) rather than the whole flow. On this evidence that is a 60-deals-a-decade niche with a
−72% worst case, not a sleeve.

**Volume (item 2d):** 103 targets trading inside their 12-month window today; 85 proxies/14D9 filed
in the last 120 days; ~20–25 new definitive deals a month in the universe. Capital at a typical
judged position ($1.1–2.75k) over the median 178-day hold: $113k–$283k if every open deal were
held — far more than the sleeve; at 15–25 positions it is $17–69k, i.e. the whole judged sleeve for
a ~3–5% annualized return. Outputs `~/Agentic/data/marb_backtest_2026-10-08.{txt,deals.jsonl,facts.jsonl}`.

### RULINGS 2026-10-07 (news and direction) — ITEM 3: the OCT-15 SCORECARD (one table) and the retirement PROPOSAL

Item 1 recorded as ruled: across congressional, Form 4, 8-K, contract awards, PDUFA and news the
move happens in the print and the post-publish drift this system can reach is flat or negative;
the judged arm cannot win on information speed.

**Scorecard (production audit log + cached forward rows, read 2026-10-08 02:30 UTC; excess vs SPY;
"all rows" = every funnel row incl. prefiltered and capped, "researched" = rows with a verdict):**

| source | live since | funnel rows | researched / longs / traded | all rows 5d | all rows 20d | researched 20d | registered result / read | status |
|---|---|---|---|---|---|---|---|---|
| congressional_disclosures | 08-19 | 3,289 | 83 / 3 / 1 | −0.98% (hit 31%, n=3,144) | −2.10% (32%, n=1,877) | **+5.00% (57%, n=54)** | ≤$15K band −0.79% 5d (n=1,541) → prefiltered; verdict ruled for **10-27** on the 20d read | live, cap 1 (demoted); mechanical control arm live |
| form4_insiders | 09-03 | 595 | 77 / 44 / 9 | −1.91% (31%, n=484) | −3.26% (31%, n=209) | **−4.78% (25%, n=8)**; longs 20d −10.25% (n=4) | clusters vs control singles: both negative; C-suite door n small | live, cap 2 (demoted); review 10-15 |
| form_8k | 09-16 | 506 | 96 / 0 / 0 | −0.47% (29%, n=431) | not yet due | −3.22% 5d (30%, n=46) | backtest 2024–26: 1.01 −0.56, 8.01 −0.63 size-matched; **no widening**; rows before 10-08 cap-selected (18%) | live, cap 6; whole flow recorded from 10-08 |
| gov_contract_awards | 10-07 | 18 | 0 / 0 / 0 | n=0 | n=0 | — | backtest rule +0.65 (CI [+0.15, +1.20]); go-live n≥25 live events | measurement-only (probation) |
| trump_posts | 08-19 | 318 | 99 / 0 / 0 | n=0 (theme/ETF rows carry no ticker mark) | n=0 | — | 99 passes, zero longs | live, Class 1 |
| X callers (unusual_whales, optionshawk, nolimitgains, citrini) | 08-25.. | 123 | 14 / 0 / 0 | n≤4 | n≤1 | — | 0 trades; citrini had no trial (wrong handle to 09-30); feed-spend ruling 10-15 | live, graded 10-15 on spend |
| form_13d | 09-22 | 4 | 4 / 0 / 0 | n=1 | — | — | too thin | live |
| form_13f | 08-18 | 10 | 10 / 0 / 0 | — | — | — | quarterly; zero longs | live |
| overreaction_screen | 09-03 | 1,504 | 0 | −0.12% (49%, n=1,471) | −0.19% (53%, n=1,414) | — | measurement rows only; no fade signal at 5d/20d | measurement-only |
| PDUFA calendar | — | — | — | — | — | — | backtest: criterion not met | retired before build |
| news catalysts | — | — | — | — | — | — | backtest: intraday −0.25, t+5 −0.20; no drift | retired before build |

**Check 1 (2026-10-08): the congressional +5.00% at 20d, split by FINAL verdict** (`cong_split.py`;
83 researched rows: decline 80, long 2, boundary/vote-overturned 1; clustered bootstrap by ticker;
QQQ-relative = raw return − QQQ over the identical window; mega-cap tech = a fixed list of 38 names):

| rows | n (5d) | 5d vs SPY | 5d vs QQQ | n (20d) | 20d vs SPY | 20d vs QQQ |
|---|---|---|---|---|---|---|
| ALL researched | 80 | −0.86 (hit 35%) CI [−2.02, +0.09] | −1.54 CI [−2.92, −0.33] | 54 | **+5.00, med +1.64, hit 57%, CI [−2.94, +12.12]** | +2.85, med −1.55, hit 43%, CI [−5.66, +10.56] |
| **decline** | 77 | −1.13 CI [−2.27, −0.10] | −1.79 CI [−3.20, −0.62] | **52** | **+4.64, med +1.64, hit 58%, CI [−2.83, +11.91]** | +2.51, med −1.55, hit 42%, CI [−5.47, +10.51] |
| long | 2 | +8.71 | +8.92 | 2 | +14.52 (INTC +35.2, FITB −6.2) | +11.83 |
| mega-cap tech rows (35% of researched) | 29 | −0.22 | −0.78 | 23 | **+7.23, med +3.47, hit 74%, CI [+1.13, +12.95]** | +5.33, med +1.81, CI [−1.05, +11.47] |
| ex mega-cap tech | 51 | −1.23 | −1.96 | 31 | +3.35, med −0.31, hit 45%, CI [−8.28, +14.09] | +1.01, med −4.11, hit 32% |

**Said plainly: the +5% is the DECLINES.** 52 of the 54 rows with a 20d mark were declined and
those names rose +4.64% vs SPY afterwards; the two longs are one INTC (+35%) and one FITB (−6%).
Three qualifications before "anti-skill": the decline mean is not significant (CI straddles zero,
median +1.64); 23 of the 54 are mega-cap tech and carry most of it (+7.23% vs SPY, +5.33% vs QQQ,
median vs QQQ +1.81 — a chunk is the period's tech beta, not stock selection); ex-mega-tech the
median is negative vs both benchmarks. So this is not evidence the source works; it is weak evidence
that the judge declined names that went up in a strong tech tape, with n=52 and a wide interval.
The 10-27 read decides; the retirement proposal below is unchanged by this.

**Retirement PROPOSAL (proposal only, for the 10-15 review):** move **congressional** and **Form 4**
research to **measurement-only rows at research cap 0** (every candidate still listed, prefiltered,
stamped and graded by the forward engine; no LLM pass; the mechanical control arm keeps copying
congressional purchases exactly as now, so the judged-vs-mechanical comparison survives). Grounds:
Form 4 researched rows are −4.78% at 20d and the four longs −10.25% — the judged selection is worse
than the flow; congressional's judged rows are the ONE positive line on the table (+5.00% at 20d,
n=54, hit 57%) but on a demoted cap of 1 a day the sample cannot grow to a verdict before 10-27, and
the ruled verdict date is 10-27 on the 20d read of the full flow. **Suggested sequencing:** retire
Form 4 research on 10-15; hold congressional research at cap 1 until the 10-27 verdict, then retire
or restore on that read. Spend freed: ~3 passes a day (Form 4 cap 2, congressional 1), roughly a
dollar a day. The 8-K cap 6 stays as ruled (negative drift but the whole flow is only measurable from
10-08). Nothing here is applied.

### RULINGS 2026-10-07 (news and direction) — ITEM 4: the two root command blocks (paste-ready)

**A. 2 GB swap, persistent across reboot** (jobs carry `MemorySwapMax=0`, so swap serves
production only):
```
sudo bash -c 'set -e; fallocate -l 2G /swapfile && chmod 600 /swapfile && mkswap /swapfile && swapon /swapfile && grep -q "^/swapfile" /etc/fstab || echo "/swapfile none swap sw 0 0" >> /etc/fstab; sysctl -w vm.swappiness=10; grep -q "^vm.swappiness" /etc/sysctl.conf || echo "vm.swappiness=10" >> /etc/sysctl.conf'
```
Verify: `swapon --show && free -m | grep -i swap && grep swapfile /etc/fstab` — expect one 2G line,
`Swap: 2047` total, and the fstab line.

**B. Backup push script install** (the script is in the droplet's checkout; until
`/home/agentic/.backup_env` exists it logs one line and exits 0, so the unit turns green now and
pushes once the Spaces keys are written — vars listed in the script header):
```
sudo bash -c 'set -e; install -m 755 /home/agentic/Agentic/ops/vps/push_backup.sh /usr/local/bin/agentic-push-backup; apt-get install -y -q rclone gnupg >/dev/null; systemctl daemon-reload; systemctl reset-failed agentic-backup.service; systemctl start agentic-backup.service'
```
Verify: `systemctl status agentic-backup.service --no-pager | head -5 && ls -la /usr/local/bin/agentic-push-backup && journalctl -t agentic-backup --no-pager | tail -2` — expect
`Active: inactive (dead)` with `status=0/SUCCESS` on both ExecStart lines, the script at 755, and the
syslog line "off-box push not configured (no /home/agentic/.backup_env); on-box tarball only" (or
"pushed … to spaces:…" once configured).

### PRE-REGISTERED MERGER-ARBITRAGE BACKTEST (ruling 2026-10-07 item 2; registered BEFORE it ran)

- **Universe:** US-listed TARGETS of definitive deals, 2016-01..2026-10, from the target's own
  filings on EDGAR full-text search: **DEFM14A** (definitive merger proxy — a signed agreement) and
  **SC 14D9** (the target's tender-offer recommendation — the target files it, so the subject is
  unambiguous; SC TO-T lists the bidder as filer and is used only to confirm tender deals). Amendments
  excluded; one deal per target CIK per 180 days (the earliest filing). The target must carry a
  listed ticker in EDGAR's display names. **Announcement** = the target's 8-K carrying item 1.01 whose
  text names an "Agreement and Plan of Merger" (or "merger agreement" / "tender offer") filed within
  the 150 days before the proxy/14D9; without one, the proxy/14D9 itself is the announcement.
  **Exclusions (as ruled):** equity value at entry < $100M (SEC shares × entry open) and entry open
  < $1 per share.
- **Entry:** the next session's open after the announcement filing's acceptance (file-date open if
  accepted before 09:30 ET). **Exit:** (a) completion = the target's last bar within 12 months
  (delisting) → that last close; (b) break = the target's 8-K within the 12 months whose text says the
  merger agreement was terminated (item 1.02 or "terminat…" + "merger agreement") → the next open
  after that filing; (c) otherwise the close 12 months after entry (unresolved, held to the cap).
  Long-only, no hedge for stock deals (as ruled). **Return** net of 15bp per deal; **excess** = net
  return minus SPY over the identical window; **annualized return on capital** = Σ(net return) /
  Σ(holding days) × 365 (capital-day weighted) and the per-deal annualized median.
- **Reported:** n deals, completion / break / unresolved rates, mean and median net return, hit
  rate, annualized net return on capital and its excess over SPY, the loss distribution on breaks
  (mean, median, p10, worst), by year, by cash vs stock consideration (from the announcement text),
  and 5,000-draw event bootstrap on the annualized net excess (deals cluster on nothing larger
  than the deal; a by-year table shows regime dependence).
- **Success criterion:** annualized net excess over SPY ≥ **+3%** with the bootstrap lower bound
  above zero, AND no calendar year below −10% net excess.
- **Determinants, reported separately (item 2c, the LLM's potential role):** stamped per deal from
  the filings' text — regulatory: "second request" (HSR) or "CFIUS" in the target's 8-Ks/proxy within
  the window; financing condition ("financing condition" / "subject to financing"); hostile vs
  friendly (SC 14D9 recommending against / "unsolicited"); cash vs stock; spread at entry for cash
  deals (announced per-share price / entry open − 1, from "$X.XX per share"). Outcomes (break rate,
  net return) sorted by each; if wide spreads at entry predict breaks, a judged filter has a job.
- **Volume:** live deals open now = DEFM14A / SC 14D9 filed in the last 120 days whose target still
  trades; capital tied up at a typical judged position (2–5% of a $55k sleeve = $1.1–2.75k each)
  and at the measured median holding period.
- Memory-capped, detached, restart-safe (per-deal cache). Script `~/scratch/marb_backtest.py`,
  outputs `~/Agentic/data/marb_backtest_2026-10-08.*`.

**Corrections made BEFORE the registered run completed (2026-10-08 02:45–03:05 UTC; the rule,
entry, exit, criterion and determinants above are unchanged):**
1. Two smoke runs (2023-10..2024-03, 30 deals) showed: DEFM14A is also filed by ACQUIRERS voting on a
   share issuance → the target is identified from the proxy's and announcement's wording (target
   cues vs acquirer cues; an unresolved DEFM14A filer with no target cue is excluded as unverified);
   terminations are announced under 8.01 or in press releases, not item 1.02, and the loose phrase
   "termination of the merger agreement" appears in outside-date amendments of deals that then
   CLOSE (HA, AXNX, HAYN, JNPR were marked breaks) → break detection uses tight phrases
   ("terminated the merger agreement", "mutually agreed to terminate", …) and **delisting inside the
   window always wins (completed)**; partial tenders (SC 14D9 without "all outstanding shares") are
   excluded; par values ("$0.01 per share") no longer parse as deal prices.
2. **Survivorship (check 2, found by probe 03:00 UTC and fixed before the run):** EDGAR full-text
   search attaches a ticker ONLY to current listings — the definitive proxies of Xilinx, Twitter
   and Pioneer show no ticker; Hawaiian and Juniper (recently closed) still do. The first launch
   required an index ticker and would have DROPPED most completed targets: 826 deals 2016–26
   against ~3× that once every single-filer proxy is kept. Direction of the bias in the dropped
   run: fewer completions, more breaks/unresolved, headline annualized excess biased DOWN and the
   break rate biased UP. The run was stopped at "deals processed 0" and relaunched on every
   single-filer DEFM14A / SC 14D9 with the ticker taken from the index when present, else from the
   filing's own cover text ("under the symbol 'XLNX'", "(NASDAQ: XLNX)"); `ticker_source` is stamped
   and the report prints results by source, the no-ticker remainder, and for that remainder whether
   the filer stopped filing within 9 months of its proxy (absorbed) or kept filing (broke / was the
   survivor), beside the measured break rate against the 5–10% reference.

### MORNING SUMMARY 2026-10-08 — everything landed; nothing running; what waits on the human

**Shipped to production (droplet HEAD = origin = vps):** item 2 funnel holes + pelosi-uber band
(e470c4a, 10-07 midday); item 1 OOM audit, capped research jobs, weekly CAUTION and slot_lost
sections (9540220); notes through this entry. The paper unit runs the whole bundle from the 10-08
session start.

**Backtests, all DONE (results on disk, recorded above):** 8-K items 1.01/8.01 — no widening, cap
stays 6, size-matched restatement confirms; PDUFA — no source; news catalysts — no source (intraday
leg fixed as a data correction and recorded before/after); **merger arbitrage (2026-10-08 07:13
UTC) — criterion not met: +3.4% annualized net ROC, −10.2% vs SPY, a beat-cash return.** No research
job is running; the `research-*` user services are inactive. One status command, unchanged:
`ssh agentic@137.184.59.200 'cat ~/Agentic/data/item6_backtests.log; systemctl --user list-units --type=service --no-pager | grep research; ls ~/Agentic/data/*2026-10-07*.txt'`

**Waiting on the human:** (1) 2 GB swap — root commands in the item-1 entry; (2) the backup push
step (`/usr/local/bin/agentic-push-backup` missing, root); (3) nothing else is queued — the next
ruling decides where the judged arm's candidate flow should come from, given that congressional
(demoted), Form 4, 8-K, contracts (measurement-first), PDUFA and news have each been measured.

### NEWS-CATALYST BACKTEST — THE INTRADAY LEG, FIXED (2026-10-08 02:06 UTC); and the size-matched secondary read: NO SOURCE

**The defect and the fix (data correction only; rule, groups, timing and criterion exactly as
pre-registered).** The registered run fetched the 1-minute print at publish with
`adjustment=raw` while its daily closes were split-adjusted. Rows touched: **345 of 3,526
in-session research/measure rows carried |publish → close| > 50 points, 388 > 20** (reverse splits:
WKHS 2021–22, TNXP 2023, PFSA 2025, VSA 2025 …). The fix pass (`news_fix.py`, capped user service,
restart-safe cache) refetched the print at publish split-adjusted for the ticker, SPY and IWM plus
the ticker's split-adjusted close that day for all 3,576 in-session research/measure rows (3,526
had a print; 50 none) and recomputed the same measure; **5 rows still inconsistent (|raw| > 60) are
excluded.** Nothing else about the run was changed.

| INTRADAY publish → close, research tier, in-session, vs SPY | mean | trimmed 5% | median | hit | n | clustered CI |
|---|---|---|---|---|---|---|
| **before the fix** (registered run, artifact) | +168.01 | — | +0.00 | 50% | 2,870 | [+85.5, +288.8] (meaningless) |
| **after the fix** | **−0.25** | −0.09 | −0.02 | 49% | 2,866 | SE 0.10, t −2.58, **[−0.45, −0.07]** |
| measure tier, after the fix | −0.16 | −0.04 | −0.03 | 48% | 655 | [−0.39, +0.05] |

**Against the registered bar first:** the intraday leg is NEGATIVE — mean below zero, the cluster
CI entirely below zero, hit 49% — so it fails on every leg, as the next-open path did (t+5 −0.20,
CI [−0.38, −0.01]). **The decisive split (research tier, in-session, fixed):** intraday −0.25 | gap
+0.06 | next-open → t+1 −0.20 | → t+5 −0.38. Nothing after the publish is positive. The catalyst's
move is in the print itself (and, for the 80% of items published out of session, in the GAP: all
research-tier items, next open vs reference close, mean +2.03, median +0.40, hit 64%, n=19,729 —
the announcement reaction, which no next-open entrant receives). A real-time path would have to be
in the trade within the minute; this system's extraction plus research pass is minutes.

**Size-matched read, secondary (IWM under $10B — 14,227 of the 19,735 research-tier events — SPY
above):** intraday −0.24 (vs −0.25); next-open → t+1 −0.06 (vs −0.10), t+5 **−0.15, CI [−0.33,
+0.05]** (vs −0.20), t+20 −0.45, CI [−0.78, −0.12] (vs −0.63). By year, t+5 size-matched: 2016 +0.43,
2017 +0.48, 2018 +0.42, 2019 +0.44, 2020 +0.20, 2021 +0.60, 2022 +0.90, 2023 +0.49, 2024 +0.33,
**2025 −0.80, 2026 −1.94** — the same shape as vs SPY. By cap, t+5 size-matched: < $2B −0.21,
$2–10B −0.09, > $10B −0.10. **The small-cap lag does not explain the last two years**; the drift
after a news catalyst turned negative in 2025–26 across cap bands. The size-matched read confirms no
signal in the next-open path either, and the eight positive years before 2025 (+0.2 to +0.9) are
not a path this system can take today in any case.

**VST check items (fixed):** 10-02 15:27 ET DOE-loan headline, research tier ($4.0B / cap):
publish → close **+0.59**, gap to Monday's open +2.86, next-open → t+1 +10.21 (10-05 open → 10-06
close: the Google deal day); 10-05 12:29 ET 'Vistra Gets $4.2B Federal Loan': publish → close
−1.05, gap +4.11, t+1 +10.19. The headline session captured little; the moves were the next open
and the second catalyst.

**Conclusion for item 1 (report; nothing built):** on the pre-registered criterion and on the
secondary read, **the news-catalyst class has no exploitable post-publish drift** at any horizon
this system can reach — intraday, next open, t+5, t+20 are all ≤ 0 since 2025, and the only
positive leg is the announcement gap itself. Not pursued. Outputs
`~/Agentic/data/news_backtest_2026-10-07.{txt,fixed.txt,events.jsonl,fixed.events.jsonl}`.

### NEWS-CATALYST BACKTEST, STAGE A — RESULT (2026-10-08 00:41 UTC, the pre-registered run): the next-open path has no signal; the intraday leg needed a fix

**The run:** 2015-01..2026-10, **2,225,683 items read, 49,795 candidates (2.2%), 57,363 ticker-day
events, 55,931 measured.** Tiers: research (≥ 1% of cap, issuer named) **19,735**, measure 3,765,
below_floor 2,495, not_named 7,069 (the issuer-must-be-named amendment), unsized 22,794 (no SEC CIK
for the ticker: delisted names, ADRs, ETFs, crypto tickers), no_bars 73. **Per session day: 16.8
events, 5.9 in the research tier**; 20% of events publish in session. Excess vs SPY, points:

| research tier (19,735 events, 3,602 tickers) | mean | median | hit | n |
|---|---|---|---|---|
| gap: next open vs reference close (in-session) | +0.06 | +0.06 | 53% | 2,909 |
| next-open → t+1 | −0.10 | −0.11 | 49% | 19,704 |
| **next-open → t+5** | **−0.20** | −0.24 | 48% | 19,653 |
| next-open → t+20 | −0.63 | −0.77 | 46% | 19,431 |
| t+5 clustered (3,596 tickers) | SE 0.10, t −2.07, **CI [−0.38, −0.01]** | | | |
| t+5 in-session only / out-of-session | −0.38 / −0.17 | −0.34 / −0.22 | 46% / 48% | 2,891 / 16,762 |

By year, t+5: 2016 +0.66, 2017 +0.39, 2018 +0.31, 2019 +0.37, 2020 +0.34, 2021 +0.47, 2022 +0.85,
2023 +0.39, 2024 +0.19, **2025 −0.78, 2026 −2.00** — positive for eight years and sharply negative
for the last two (n=3,374 and 3,362, the largest years). Measure tier (3,765): t+5 +0.04, CI
[−0.43, +0.60]. **The pre-registered criterion (research tier next-open → t+5 mean > 0, CI excluding
0, hit > 50%, net of 15bp > 0) FAILS**: the pooled mean is negative and the recent two years drive
it. The size-matched secondary leg (below) says whether 2025–26 is the small-cap lag.

**Intraday leg — a defect in the registered run, fixed in a second pass (2026-10-08, before any
reading):** the 1-minute print at publish was fetched UNADJUSTED while the daily closes are
split-adjusted, so 345 of 3,526 in-session rows (reverse splits — WKHS, TNXP, PFSA, …) carried
absurd values: "mean +168 on a median of 0.00". Trimming |x| > 20 gives mean −0.02 / median −0.01 on
3,138 rows — i.e. about nothing — but the honest number is a refetch: `news_fix.py` re-fetches the
print at publish split-adjusted for the ticker, SPY and IWM plus the ticker's adjusted close that
day, recomputes the leg, adds the size-matched daily leg, and writes `.fixed.txt`. Reported below.

**VST check items (registered run; next-open legs not yet due):** 10-02 15:27 ET 'US to Offer $4B
Loan…' (Bloomberg) — research tier, $4.0B / cap; publish → close +0.59 vs SPY (raw move ran +1.6%
into the headline and faded), **gap to Monday's open +2.86**; 10-05 12:29 ET 'Vistra Gets $4.2B
Federal Loan…' — research tier; publish → close −1.05; gap to 10-06 open +4.11. Both moves were in
the GAP, not in the session that carried the headline — the 10-06 +10.8% day was the Google deal.

### RULINGS 2026-10-08, 8-K — accepted; and the SIZE-MATCHED BENCHMARK LEG, pre-registered

1. **Accepted and recorded:** no 1.01 or 8.01 widening, the 8-K cap stays at 6, stage B closed.
2. **Size-matched benchmark, pre-registered as a SECONDARY report (not a change to any criterion;
   SPY stays the deployment benchmark):** every 8-K group including the earnings comparison ran
   negative vs SPY over 2024–26, which looks like the small-cap lag of the period. Each excess is
   therefore restated against a size-matched benchmark: **IWM for point-in-time caps under $10B,
   SPY at or above $10B** (unsized rows keep SPY and are labelled); cap-tercile matching is not
   built. Method: the ticker's raw return over the exact same window (next open → close t+h, and
   for the news intraday leg the 1-minute print at publish → close) minus the benchmark's return
   over the same window, computed from the benchmark's own bars — i.e. the SPY excess already
   stored plus (SPY − IWM) over the window. Registered here BEFORE the news backtest's measurement
   stage ran (its harvest was at 2017 when this was written) and before the 8-K restatement was
   computed. The size-matched read decides whether a signal exists; the pre-registered SPY
   criterion decides the trading path, unchanged.

**8-K groups restated, one table (`size_matched.py`, 40,446 events; IWM-benchmarked share 76–78%):**

| group | n | vs SPY t+1 / t+5 / t+20 | size-matched t+1 / t+5 / t+20 | t+5 CI vs SPY | t+5 CI size-matched |
|---|---|---|---|---|---|
| 1.01 | 12,866 | −0.26 / −0.61 / −2.83 | −0.24 / **−0.56** / −2.74 | [−1.42, +0.75] | [−1.39, +0.80] |
| 8.01 | 20,390 | −0.67 / −0.69 / −1.71 | −0.63 / **−0.63** / −1.54 | [−1.07, −0.24] | [−1.02, −0.18] |
| both | 3,826 | −0.95 / −1.32 / −2.44 | −0.92 / −1.25 / −2.25 | [−2.05, −0.49] | [−2.01, −0.40] |
| earnings 2.02 | 3,364 | −0.63 / −0.79 / −1.03 | −0.55 / −0.64 / −0.74 | [−1.21, −0.36] | [−1.06, −0.24] |

Within the IWM-benchmarked rows (caps under $10B) the t+5 restatement moves by +0.06 to +0.19 points
(1.01 −0.39 → −0.33; 8.01 −0.66 → −0.57; earnings −0.84 → −0.65); the SPY-benchmarked rows are
unchanged by construction. **Read: the small-cap lag of 2024–26 is not what made these groups
negative** — over five-day windows IWM and SPY differ by a few basis points on average, and the
post-filing drift stays negative with the CIs where they were. The size-matched leg confirms no
signal; the SPY-based ruling stands.

### 8-K ITEMS 1.01 / 8.01 BACKTEST, STAGE A — RESULT (2026-10-07 18:04 UTC, the pre-registered run): NO WIDENING; and item 2b

45,776 filings 2024-01-02..2026-10-02, 40,446 with bars; point-in-time acceptance times (before-open
filings trade at that day's open), caps = SEC shares × close(t0). Excess vs SPY, points,
next-open → close (oc) unless stated:

| group | events / tickers | gap | oc t+1 | **oc t+5** | oc t+20 | oc5 clustered CI | by year oc5 (24/25/26) |
|---|---|---|---|---|---|---|---|
| 1.01 (no 8.01/2.02) | 12,866 / 3,546 | +1.17 (med −0.02) | −0.26 | **−0.61, med −1.23, hit 40%** | −2.83 | SE 0.59, t −1.0, **[−1.45, +0.84]** | +0.71 / −1.32 / −1.36 |
| 8.01 (no 1.01/2.02) | 20,390 / 3,850 | +0.50 | −0.67 | **−0.69, med −0.81, hit 43%** | −1.71 | SE 0.22, t −3.2, **[−1.07, −0.21]** | −1.07 / −0.28 / −0.79 |
| both 1.01 + 8.01 | 3,826 / 1,974 | +2.27 | −0.95 | **−1.32, hit 39%** | −2.44 | SE 0.41, t −3.2, [−2.06, −0.42] | −0.72 / −1.48 / −1.93 |
| earnings 2.02 (comparison) | 3,364 / 1,321 | +0.38 | −0.63 | −0.79, hit 45% | −1.03 | SE 0.22, t −3.7, [−1.21, −0.38] | −0.47 / −1.14 / −0.72 |

By cap: 1.01 small −0.24 / mid −0.89 / large −2.77; 8.01 small −0.55 / mid −1.04 / large −1.18.
With 5.02 on the filing: 1.01 +0.16 (n=917), 8.01 −1.25. **The pre-registered criterion (oc5 mean > 0
with the CI excluding 0, hit > 50%, beats 2.02) fails for both items on every leg**: 1.01 is
indistinguishable from zero and 8.01 is reliably NEGATIVE after the open, as negative as the
earnings-day comparison group. Post-filing drift on these items is downward, not upward. The ruling's
default (no 8.01 widening) stands with the data behind it; stage B (dollar extraction) is not run
because stage A did not pass. Outputs `~/Agentic/data/k8_backtest_2026-10-07.*`.

**Item 2b — researched vs would-have-been-discarded, same window (item 1.01 filings
2026-09-15..10-02 that are in the backtest universe, 354; `k8_2b.py`):**

| group | filings / tickers | gap | oc t+1 | oc t+5 | oc5 clustered CI |
|---|---|---|---|---|---|
| researched (an audit record carries a verdict) | 13 / 12 | −1.08 | −4.42 | **−4.38**, med −4.75, hit 31% | [−11.6, +2.9] |
| recorded, not researched (prefilter / cap codes) | 68 / 65 | −0.18 | −3.71 | −5.66, hit 25% | [−8.9, −2.6] |
| would have been discarded (listed, no record) | 273 / 252 | +1.15 | −1.89 | **−4.48**, med −2.53, hit 29% (n=225) | [−6.3, −2.6] |

The discarded group's t+5 mean (−4.48) equals the researched group's (−4.38) within noise (the
researched SE is 4.0 on n=13), and every group is sharply negative in this window (an 11-session
window; the full 2024–26 1.01 group is −0.61). **Proposal: NO 8-K cap increase.** The condition for
proposing one — the discarded set being at least as good — is met only in the sense that both are
equally bad; researching more item-1.01 filings would buy more passes on a flow whose post-filing
drift is negative at every horizon. The cap stays at 6 and the `slot_lost` rows now make the whole
flow measurable going forward. Vote cost for sizing (2b): 0 votes, 0 extra passes on the log so
far — the vote shipped at 05:xx UTC and today's session produced no tradeable or near-threshold
verdict; the ~7.6/day projection stands until measured.

### RULINGS 2026-10-08 — ITEM 1: the OOM audit; research jobs now run memory-capped; swap needs root

**1a. What was killed.** The kernel log is unreadable to the `agentic` user (`dmesg_restrict=1`,
`journalctl -k` empty, sudo needs a password), so the OOM kills are inferred from exit codes: the
8-K backtest died twice with exit 137 (SIGKILL) — 05:45 UTC while holding a 135 MB acceptance-time
map for 5,290 filers, and 16:03 UTC loading that map back — on a 961 MB droplet with no swap. **No
production unit was killed or restarted:** `agentic-paper` NRestarts=0, Result=success, one start per
session (10-07 13:15:01 UTC), OOMPolicy=stop untouched; every timer fired on schedule (earnings
20:30, overreaction 20:45, backup 01:07, weekly Fri 21:00). **No session lost data:** audit records
10-05 n=48 (13:31→19:49 UTC), 10-06 n=70 (13:33→19:49), 10-07 running (13:31→). The only failed
unit is pre-existing and unrelated: `agentic-backup` exits 203/EXEC because
`/usr/local/bin/agentic-push-backup` does not exist (the local tar step succeeds; the push step
needs root to fix or remove).

**1b. Built, no root needed.** `~/scratch/research_job.sh NAME LOG -- CMD` runs any research job as a
transient USER service: `MemoryMax` (default 600M, per-job override), `MemorySwapMax=0`,
`OOMPolicy=kill`, `OOMScoreAdjust=1000`, `CPUWeight=20`, `IOWeight=20`, `Nice=19`, output appended
to the job's log. The user cgroup has the cpu/memory/pids controllers delegated and lingering is now
enabled for `agentic` (`loginctl enable-linger` was permitted), so the services outlive the ssh
session. **Tested:** a 400 MB allocation under a 200M cap was OOM-killed inside its own unit
(`research-captest.service: Failed with result 'oom-kill'`) while `agentic-paper` stayed active.
Both backtests were stopped and relaunched under caps (k8 350M, news 300M; checkpoints resumed:
acceptance 39,805 of 45,776 known, news at 2016-04). Production units are system units outside this
slice; the kernel's victim is always the job. **Swap: cannot be added without root** — the commands
for you: `fallocate -l 2G /swapfile && chmod 600 /swapfile && mkswap /swapfile && swapon /swapfile &&
echo '/swapfile none swap sw 0 0' >> /etc/fstab`; with `MemorySwapMax=0` on the jobs, swap would serve
production only.

**1c. Peak memory, normal session.** `agentic-paper` cgroup: MemoryPeak **137 MB**, current 117 MB
(10-07 session). The timers' units report no peak (short-lived, `[not set]`). The box: 961 MB total,
~350 MB used by OS + production with no jobs running, ~506 MB with both backtests alongside.
**Production alone is far below 600 MB; no resize needed for production.** Two capped jobs at once
(350 + 300) plus production fit inside 961 MB; three would not.

**2a/2c built (weekly):** the 8-K by-item table now prints a CAUTION line splitting rows before and
since 2026-10-08 (the first session with the whole listed set) and names the cap-selected ~18%; a
new "Slot-lost candidates by source" section prints `slot_lost` rows per source with 20d/5d excess
beside the same source's researched rows, so a binding cap is visible the week it binds. Tests in
`tests/test_form8k.py`.

### MORNING SUMMARY 2026-10-07 (overnight rules) — what shipped, what's running, what waits on the human

**Shipped to production (droplet HEAD e470c4a = origin = vps; the paper unit was mid-session on
ae11e1e and loads the new code at tomorrow's start):**
- 8-K funnel holes (ruling item 2): `slot_lost` records at the day's last window and at shutdown;
  the lister reads every page. Gates: full suite green (3 skips); golden replay with the vote live
  **28 PASS / 1 DRIFT**, the drift (`review-intc-day9-post-blowout-real`, a review verdict reading
  `displaced`) rerun 3× per the 2026-10-06 drift protocol → **PASS, PASS, PASS** → nondeterministic
  review noise, not a code effect (the changed code touches no prompt); live lister dry-run
  DRY RUN OK (190 records end to end, pagination exercised, Vistra present). Deployed 16:1x UTC
  (12:1x ET) — outside the 60-minute pre-open window; a mid-session `git pull` changes nothing in
  the running process.
- pelosi-uber-priced-in traded band [0, 55] (item 4). Notes: item 1 report, PDUFA result, both
  pre-registrations, the 21-day hole count.
- Earlier the same night (before the overnight rules): the self-consistency vote (69ca3f5), the
  calibration block (637b23a), the 2b interval and the behavioural grading.

**On a branch:** nothing — `overnight-2026-10-07` was fast-forwarded into main once the gates held.

**Running detached on the droplet (restart-safe, results on disk):**
- 8-K items 1.01/8.01 backtest, stage A — relaunched twice: the first run kept every accession of
  5,290 filers in memory (135 MB) and the 1 GB droplet killed it (exit 137); now universe-only.
  Listing cached (45,776 filings, 144 weeks); acceptance times → caps → bars → report.
  Output `~/Agentic/data/k8_backtest_2026-10-07.txt` when done.
- News-catalyst backtest, stage A, 2015-01..2026-10 (~6 h): `~/Agentic/data/news_backtest_2026-10-07.txt`.
- PDUFA backtest: DONE, criterion not met (entry below).

**One command for job status:**
```
ssh agentic@137.184.59.200 'cat ~/Agentic/data/item6_backtests.log; tail -1 ~/Agentic/data/k8_backtest_2026-10-07.log; tail -1 ~/Agentic/data/news_backtest_2026-10-07.log; ls ~/Agentic/data/*_2026-10-07.txt'
```

**Waiting on the human:**
1. 8.01 widening: HOLD per ruling until the k8 report lands (default no widening).
2. News source (item 1): the design is a report; building it is a new source (approval), and the
   backtest's intraday-vs-gap split decides whether a real-time path is worth it.
3. The slot_lost rows start accruing tomorrow; the forward report's 8-K rows will roughly 5× —
   the 10-15 review of form_8k now has the whole candidate set behind it, but only from 10-08.
4. Calibration-block golden replay when the first voted cell reaches n ≥ 20 (standing reminder).
5. Vote stability read at ~20 votes per source (standing reminder).

### RULINGS 2026-10-07 (second set) — 8-K funnel holes BUILT; pelosi-uber band; the general class behind VST

**Item 2, both holes built** (`orchestrator/loop.py`, `signals/form8k.py`; tests in
`tests/test_dispatch_scoring.py` and `tests/test_form8k.py` with the two Vistra 1.01 filings as
fixtures — accessions 0001140361-26-037577 and -038468):
- **(a) Every listed filing leaves a record.** A pooled candidate still held at the day's LAST
  dispatch window is written as `stage_rejection slot_lost` ("held through the day's last dispatch
  window") and marked a slot loser; anything still deferred when the loop shuts down (pool or budget)
  is written the same way ("still deferred when the session shut down"). No LLM, one record each;
  the forward engine grades them like any prefiltered row. Before this the held queue died with the
  process and the seen ledger stopped a re-list.
- **(b) The lister reads every page.** `Form8KFetcher._list` pages `from` 0, 100, 200 … until the
  response's total is reached (cap 40 pages), per item per poll; a failed page keeps what was read.
- **How much the holes dropped, last 21 poll days (2026-09-08..10-06; `k8_holes.py`, every page of
  every whitelisted item over each day's [D−1, D] window, as production queried):** 1,259 tickered
  whitelisted 8-K filings listed. **Hole b** (never on page 1 of any window): **10** (8 carrying
  1.01, 3 carrying 5.02; 5 windows exceeded 100 hits). **Holes a+b together — listed but no audit
  record names the accession: 1,027 of 1,259 (82%)**, 1,017 of them on page 1, i.e. hole a: by
  item 1.01 546, 5.02 508, 2.05 19, 1.05 2, 4.02 2. Both Vistra filings: page 1, NOT recorded. So the
  8-K funnel has been researching 6 a day and silently discarding ~48 a day; the forward report's
  8-K rows were the 18% that got a slot or a prefilter. Measurement-first did not hold for 8-K
  until this entry. The slot_lost rows will start accruing the first session after deployment.
- **Live dry-run (deploy gate, `ops/experiments/form8k_dry_run.py`, scratch clone against live
  EDGAR, 3-day lookback, no LLM, temp audit log):** listed 203, pages read for "Item 1.01" [0, 100],
  190 signals emitted → 190 records → 190 funnel entries read back with items parsed, Vistra present.
  DRY RUN OK. Full suite green on the droplet.

**Item 4:** `pelosi-uber-priced-in` traded band [0, 49] → [0, 55]: a decline, a sub-floor long, or a
REPLICATED long in the 45–55 floor band all pass; a long above 55 is drift. Test pin updated.

**Item 1, the class behind VST (report follows in its own entry once the backtests are read, per
the ORDER):** large, dated, company-specific catalysts that arrive as news before any filing. Alpaca
news (Benzinga) probed on this account: HTTP 200 with the account keys, **200 requests/minute**
(`X-Ratelimit-Limit`), symbol-tagged (~97% of items carry symbols), `include_content` returns the
body (5–6k chars), **history back to at least 2015-01**, ~830–860 items a session (2026-09-29..10-01).
The Vistra DOE-loan item: `2026-10-02T19:27:03Z` (15:27 ET, in-session) tagged VST — 'US to Offer
$4 Billion Loan for Vistra to Boost Nuclear Output' – Bloomberg; the Google deal 10-06 13:32 UTC
tagged across CEG/VST/TLN/OKLO/SMR. Finnhub is not needed.

### ITEM 1 — NEWS-CATALYST SOURCE REPORT (2026-10-07; report, nothing built; backtest running)

**a. The source.** Alpaca news (Benzinga) on this account, probed live: HTTP 200, `X-Ratelimit-Limit`
200/min, items carry `created_at`/`updated_at`, `symbols` (~97% tagged), `source`, `url`, and the
body with `include_content=true`; history back to at least 2015-01 (paged, `next_page_token`);
volume ~830–860 items per session day, 16,435 in September 2026. Real-time: the Vistra DOE-loan item
is stamped 2026-10-02T19:27:03Z (15:27 ET), the Bloomberg headline itself. Finnhub not needed.

**b. Design (not built).** A Class 1 source `news_catalysts`: poll every 60 s (one request, `sort=desc`,
since the last `created_at`); drop items tagged with more than six symbols (wraps) or whose headline
is an analyst action, options flow, earnings, dividend, listicle or market wrap (deterministic
exclusions, as the backtest); the rest go through an **LLM extraction call** (haiku, forced tool,
~$0.001–0.003 each): event type ∈ {deal, contract/award, loan/financing, partnership/offtake,
acquisition, other/none}, counterparty, dollar value, whether the ISSUER is the party (not a
third-party deal the issuer is tagged on), and the date the catalyst is effective. Relative size =
dollars / point-in-time cap (Finnhub live, SEC shares × close in the backtest); tiers as contracts:
≥ 1% research, 0.2–1% measure, < 0.2% dropped with the reason stamped (`news_below_floor`). One
event per ticker per day (the largest). The research prompt gets the extraction as data and the
publish timestamp (the Class 1 staleness rule applies as written: ≥ 30 min old → priced-in
mandatory). Extraction and tiering are deterministic inputs to dispatch; nothing reads the
scoreboard. Families: a new seventh family `newswire` (a wire story and its 8-K are not
independent; convergence with `issuer_filings` is stamped, not counted twice).

**c. Backtest:** pre-registered above; the one-month smoke (2026-09) read 16,435 items → 670
candidates (4.1%) → 811 ticker-day rows, and showed one defect fixed BEFORE the registered run: a
six-symbol wire story ("Anthropic signs $35B cloud agreement with Lambda", tagged AMZN/GOOG/…)
attributed $35B to every tagged ticker, putting AMZN in the research tier at 1.2% of cap. Stage A
now requires the headline or summary to name the issuer (a distinctive token of its EDGAR title);
rows failing it are counted as `not_named`. The in-session intraday leg works (CRWD 09-01 15:21 UTC
$2B lifetime contract, measure tier, publish → close +0.67 vs SPY). Full run launched 16:0x UTC
(detached, month checkpoints, ~6 h: 46k news pages, caps per CIK, bars per ticker, minute bars for
in-session research/measure rows). Results in `~/Agentic/data/news_backtest_2026-10-07.txt`.

**d. Volume, latency, spend (projection; the backtest's tier counts replace these):** ~850 items a
day → after the deterministic exclusions and the six-symbol rule roughly 30–40 candidates a day
(4%) → LLM extraction ~$0.05–0.10 a day → research tier (≥ 1% of cap, issuer named) expected low
single digits a day, measure tier similar; against the Class 1 pool of 15 passes this is a
candidate for a cap of 3–4. Latency: poll 60 s against `created_at`; the probe's `updated_at`
equals `created_at` on the wire items (no edit lag); the system's own latency is the poll plus the
extraction call (~5–15 s) plus the research pass (minutes) — the backtest's intraday-vs-gap split
says what that costs. The VST items are the check cases in the report.

### PDUFA CALENDAR BACKTEST — RESULT (2026-10-07; the pre-registered run): criterion NOT MET, no source

454 events (ticker, PDUFA date) on 162 tickers, dates 2019-03..2026-09, mined from 8-K text; labels
approved 134, CRL 61, unlabelled 259; median lead 145 days. Excess vs SPY, points:

| measure | mean | median | hit | n |
|---|---|---|---|---|
| **R1 run-up** (close at announcement → close t−1) | +2.57 | **−3.47** | 45% | 454 |
| R1 clustered (162 tickers) | SE 2.57, t 1.00, cluster-bootstrap CI **[−2.17, +7.72]** | | | |
| R1 by lead: 7–60d / 61–180d / 181–400d | +2.37 / +4.18 / −0.37 | +2.72 / −5.81 / −5.12 | 55% / 43% / 45% | 53 / 262 / 139 |
| decision gap (close t−1 → next open) | −2.64 | −0.10 | 47% | 454 |
| approved: gap / post5 / post20 | +4.43 / −2.21 / −0.68 | +1.10 / −1.56 / −0.35 | 60% / 43% / 49% | 134 |
| CRL: gap / post5 / post20 | **−27.19** / −2.53 / −0.44 | −19.94 / −5.43 / −7.53 | 16% / 41% / 41% | 61 |
| R2 post (all): post5 / post20 | −1.25 / −0.04 | −1.15 / −1.57 | 42% / 44% | 454 / 449 |
| R2 post5 clustered | SE 0.72, t −1.73, CI [−2.68, +0.16] | | | |

Read: the run-up is a right tail (cap < $1B mean +17 on median +1.8; 2019/2020/2025 means +13/+10/+19
against medians near zero) on a 45% hit rate with a CI straddling zero — the pre-registered R1
criterion (mean > 0 with CI excluding 0, hit > 50%) fails on two of three legs. The decision day is
an approval/CRL lottery (+4 vs −27 at the open) that no filing-based or news-based reader sees in
advance, and the post-decision drift is negative. **No PDUFA source**; the AdCom calendar is not
pursued either. Outputs `~/Agentic/data/pdufa_backtest_2026-10-07.*`.

### PRE-REGISTERED NEWS-CATALYST BACKTEST (ruling 2026-10-07 item 1c; registered BEFORE it ran)

- **Source and universe:** Alpaca news (Benzinga), ALL symbols, 2015-01..2026-10 (the full history
  the API serves). **Stage A is deterministic, no LLM** (the live design's LLM extraction is item 1b;
  the backtest proxies it): a candidate is an item whose headline or summary names a company-specific
  dated catalyst (deal, agreement, contract, award, loan, partnership, offtake, acquisition, merger,
  financing, order, supply, license, collaboration, investment, buyback) AND carries a dollar figure
  ≥ $1M; headlines that are analyst actions, options-flow, earnings, dividend, "if you invested" or
  market-wrap pieces are excluded; items tagged with more than six symbols are dropped (wraps).
  **One event per ticker per day**, the largest dollar figure.
- **Relative size:** dollars / point-in-time market cap (SEC `dei` shares × the prior close; ticker →
  CIK from company_tickers.json, so delisted names are "unsized"). Tiers as contracts: ≥ 1% research,
  0.2–1% measure, < 0.2% below_floor (counted, dropped with the reason).
- **Timing and measures (excess vs SPY):** in-session items (09:30–16:00 ET): INTRADAY = first
  1-minute bar at/after publish → that day's close (research and measure tiers), prior close → close,
  the GAP (next open vs that close), next open → close t+1/5/20. Pre-open items: first open that day →
  t+h, gap vs the prior close. Post-close items: next open → t+h, gap vs that day's close.
- **Statistics:** mean/median/hit, ticker-clustered SE, 3,000-draw cluster bootstrap on oc5 and on
  the intraday leg; by tier, in- vs out-of-session, year; net of 15bp stated in the write-up.
- **The decisive number:** research tier, in-session: mean INTRADAY (publish → close) against mean
  GAP against mean next-open → t+5. If the move is intraday, only the real-time path (Class 1, 60-s
  poll, LLM extraction in minutes) can trade it and the next-open row is the lag cost; if it is in
  the gap and the next-open drift, a slower path suffices.
- **Success criterion for a trading path:** research tier next-open → t+5 mean > 0 with the
  cluster-bootstrap CI excluding 0, hit > 50%, n ≥ 150, ≥ 4 calendar years, net of 15bp > 0; the
  intraday leg reported alongside with its own CI. Volume per day by tier and the VST items (10-02
  DOE loan, 10-06 Google deal) reported as check cases.
- Script `~/scratch/news_backtest.py` (droplet), outputs `~/Agentic/data/news_backtest_2026-10-07.*`
  (month checkpoints, restart-safe).

### ITEM 6 (2026-10-07) — 8-K widening and FDA calendar: the VST check, volume, design, and the PRE-REGISTERED backtests (registered here BEFORE either ran)

**The VST 8-K check.** Vistra filed two 8-Ks in the window: 2026-09-24 (accepted 21:13 ET, items
1.01/8.01/9.01) — the closing of a $1.5B junior subordinated notes offering; and 2026-10-05
(accepted Sat 2026-10-03 00:12 ET, items 1.01/2.03/9.01) — an amendment extending a commodity-linked
revolver's maturity. **Neither is the DOE Loan Programs Office loan (Bloomberg 10-02 15:27 ET) nor
the Google/Constellation nuclear deal (10-06), and through 10-06 no 8-K for either exists.** The
move: 10-02 close +0.2% (gap +1.65% into the 15:27 story, faded), 10-05 +3.5%, 10-06 +10.8% (open
+4.5%), SPY +0.7/+0.6%. A widened whitelist (8.01) would have caught nothing: the catalysts were a
newswire story and a press release, not filings. Two filing-side findings instead:
1. **The whitelisted 1.01 filings never reached the funnel.** EDGAR full-text search listed both
   (VST on the first page both days, 88 and 121 hits for "Item 1.01" in the windows); the paper
   unit's 8-K polls ran (journal 09-25 13:30, 10-05 13:30); no Vistra record exists in the audit.
   The pooled dispatch holds low-scored candidates for the next window ("released 3, holding 37"
   on 10-05) and 1.01 ranks below 5.02/1.05 by ruled prior; a candidate still held at the close
   leaves NO record and is never re-listed (the seen ledger). **Measurement gap:** capped and held
   8-K candidates are invisible to the forward engine, so "measurement-first" does not hold for 8-K
   today. Proposed (not built): write `stage_rejection slot_lost` for pooled candidates still held
   at session close — no LLM, one record — so the forward report grades the whole 8-K set.
2. **The lister reads ONE page (100 hits) per item per poll**, relevance-ordered, lookback 1 day: on
   a day with >100 filings carrying an item (8.01 runs 63/day on a 2-day window; 1.01 reached 121
   in the 10-03..10-06 window) filings are silently dropped. Proposed (not built): page `from`
   until the total is reached, or query per calendar day.

**8-K volume, 2026-09-08..2026-10-06 (21 filing days, EDGAR full-text search, item carried in the
filing's own item list):**

| item | filings | per day | with a listed ticker | distinct filers | item-only (± 9.01), tickered | top co-items |
|---|---|---|---|---|---|---|
| 1.01 | 908 | 43 | 651 (72%) | 152 | 141 | 9.01 838, 2.03 290, 7.01 231, 3.02 220, 8.01 165, 5.02 76 |
| 8.01 | 1,331 | 63 | 861 (65%) | 248 | 522 | 9.01 946, 7.01 210, 1.01 163, 3.02 126, 5.02 73 |

Both items: 165. Against the current five-item list (~87–254 candidates/day arriving, cap 6 researched)
the widening adds ~70 tickered filings a day, 8.01 the larger half. **What 8.01 carries** (14 random
8.01-only tickered filings read): dividend declarations (3), a trial-timing update, a topline-result
press release, a litigation note, a proxy/meeting note, an ETF cover-page filing, a nuclear-framework
press release ($120B, BAM), a small M&A agreement, two cover-page-only XBRL stubs. **Dollar figures
appear in 3 of 14 and a counterparty in 2** — 8.01 is a grab bag whose signal, where it exists, lives
in the exhibit 99.1 press release, not the item text. Counterparty / dollar extraction is feasible
for 1.01 (the item text names the agreement and usually the party) and weak for 8.01.

**Design for the widening (report, nothing built):** add 1.01 (already listed) and 8.01 to the
whitelist with a RELATIVE-SIZE stamp as for contracts: dollars extracted from the item text and
exhibit 99.1 (first $ figure within 400 chars of "agreement"/"contract"/"award"/"financing"),
counterparty = the capitalised party after "with"/"between"; tiers dollars / market cap ≥ 1%
research, 0.2–1% measure, < 0.2% or none extracted below_floor (measurement rows). 8.01 without an
extracted dollar figure is below_floor by construction (the dividend/proxy/ETF noise never researches).
Keep the 8-K cap at 6; the pooled slot competition decides; fix the two filing-side findings first or
the measurement rows never exist.

**PRE-REGISTERED 8-K BACKTEST (stage A, no document fetch), registered before it ran:**
- Universe: every 8-K (not 8-K/A) filed 2024-01-02..2026-10-02 carrying item 1.01 or 8.01, filer with
  a listed ticker in EDGAR's display names (the production lister's own source). Groups by item set:
  `1.01` (no 8.01, no 2.02), `8.01` (no 1.01, no 2.02), `both_1.01_8.01`, `earnings_2.02` (any
  filing of the universe carrying 2.02 — the comparison group, not a candidate).
- Timing point-in-time: acceptance time from the filer's submissions JSON; the first tradeable print
  is the file-date open when accepted before 09:30 ET, else the next session's open. oc = that open →
  close t+1/5/20; cc = close(t0) → close; pre5; gap. Excess vs SPY. Caps = SEC shares × close(t0),
  bands < $2B / $2–20B / > $20B. Slices: cap band, with 5.02, with 7.01, by year.
- Statistics: mean/median/hit, ticker-clustered SE, 4,000-draw ticker-cluster bootstrap CI on oc5.
- **Success criterion (rule candidate = `1.01` group, then `8.01`):** oc5 mean > 0 with the
  cluster-bootstrap CI excluding 0, hit > 50%, n ≥ 300, ≥ 2 calendar years, and beats
  `earnings_2.02` at t+5. Stage B (dollar extraction, relative-size tiers on the 1.01 group with cap
  ≥ $1B) is registered as the follow-up only if stage A passes; its criterion is the contracts rule's
  (≥ 1% of cap beats < 1% at t+5, n ≥ 100).
- Script `~/scratch/k8_backtest.py` (droplet), outputs `~/Agentic/data/k8_backtest_2026-10-07.*`.

**FDA / PDUFA calendar — sources and volume.** There is no official PDUFA calendar. Free, official:
the FDA Advisory Committee calendar page (fetchable, HTTP 200, ~31KB, parseable). PDUFA target action
dates are disclosed by the issuers themselves in 8-Ks and press-release exhibits: EDGAR full-text
hits for "PDUFA" + "target action date" per year — 2019 57, 2020 83, 2021 131, 2022 109, 2023 79,
2024 106, 2025 117, 2026-to-date 99 (documents, so a filing and its exhibit count twice; many are
earnings releases restating a known date). Distinct (ticker, date) events ≈ 50–70 a year, ~1–2 a
week. Paid calendars (BiopharmCatalyst, RTTNews) are not needed for the measurement. A live source
would be: EDGAR FTS daily for new PDUFA/goal-date statements (same lister as 8-K) plus the AdCom page
weekly; family `issuer_filings`; measurement-first like contracts.

**PRE-REGISTERED PDUFA BACKTEST, registered before it ran:**
- Events: distinct (ticker, PDUFA date) mined from 8-K documents 2019-01..2026-10 whose text states a
  PDUFA / target action / goal date 7–400 days ahead of the filing; the announcement is the FIRST
  filing naming the date. Outcome label: a follow-up 8-K by the same filer within 7 days after the
  date whose text says "approved" (approved) or "Complete Response Letter" (CRL); else unlabelled.
- Measures (excess vs SPY, point-in-time caps at announcement): **R1 run-up** = close(announcement)
  → close(t−1 before the date); **decision** = close(t−1) → next open / close t+1; **R2 post** =
  next open → close t+5 / t+20, by label. Slices: lead time (7–60, 61–180, 181–400 days), cap band,
  year.
- Statistics: mean/median/hit, ticker-clustered SE and 4,000-draw cluster bootstrap on R1 and R2.
- **Success criterion:** R1 mean > 0 with the cluster-bootstrap CI excluding 0, hit > 50%, n ≥ 150,
  ≥ 4 calendar years; R2 reported by label, no criterion (the decision outcome is not knowable in
  advance; a post-approval drift rule needs the label, which arrives with the move).
- Script `~/scratch/pdufa_backtest.py` (droplet), outputs `~/Agentic/data/pdufa_backtest_2026-10-07.*`.

Both scripts were syntax-checked and the 8-K script smoke-run on a 40-filing random sample for code
correctness only (no numbers read) before this entry was committed; the registered runs launch after.

### RULINGS 2026-10-07 — 2b interval adopted; the self-consistency vote BUILT (replaces boundary confirmation); sampling settings in CLAUDE.md; calibration block BUILT; all pure-decline golden cases graded behaviourally

**1. 2b interval → [+0.15, +1.20], adopted in full.** The deduped backtest is a bug correction (one
event per ticker per digest date), not a re-fit on live data, so pre-registration is not breached.
`UNLOCK_BACKTEST_CI` moved; the weekly `SIZING UNLOCK` line now prints the net MEDIAN beside the net
mean with the backtest's +0.01 stated, so nobody reads the mean as typical.

**2. Self-consistency vote — SHIPPED as designed** (`orchestrator/vote.py`, config
`orchestrator.yaml self_consistency: k 2, margin 10, thresholds [45, 50, 70], reviews true`).
- **Trigger:** a first-pass long or puts, an add verdict, an exit review that would close or trim,
  or ANY verdict (declines included) whose confidence is within 10 of 45/50/70. Confident declines
  (the 72–95 cluster) buy nothing. **Decision:** majority of the three; confidence = median among the
  majority samples, rounded DOWN; the sized report is the majority sample nearest the median with
  its confidence set to the median; no majority, an unfunded or failed sample on a tradeable
  trigger, or an add that does not replicate as an add → `vote_overturned` rejection / hold.
  Reviews: majority action, no majority → HOLD, an incomplete vote on a close/trim → HOLD recorded
  as `vote_incomplete`.
- **Boundary confirmation RETIRED, not run alongside:** `orchestrator/boundary.py` deleted; the
  pipeline's hook, the golden harness's `_confirm` and the CLI all call `run_vote`; the config key
  stays (`enabled: false`) so old configs load; `BoundaryConfirmationSnapshot` stays for old records.
- **(a) Persistence:** `VoteSnapshot` (trigger, k, margin, thresholds, floor, first verdict,
  majority, median, held, failure, extra passes and dollars, and every sample's direction,
  confidence and 16-hex search-transcript hash) on `DecisionRecord.vote`,
  `StageRejectionRecord.vote` and `ThesisReviewRecord.vote`. The hash is SHA-256 of the search-phase
  transcript before elision (`LLMResult.transcript_hash`, `ResearchPass.last_transcript_hash`,
  `ExitReviewPass.last_transcript_hash`).
- **(b) Weekly:** `orchestrator/vote_report.py` — votes triggered, held, overturned (and incomplete),
  by direction (first → majority), by source, by trigger, extra passes and estimated dollars; appended
  under the deployment line. The golden summary line reads "N first-pass reports, M triggered a
  vote -> held, overturned".
- **Budget:** every extra sample is one pass against the daily budget, drawn through
  `try_spend(for_review=True)` (the review reserve, so a vote never starves tomorrow's entries); a
  refusal leaves a tradeable verdict unconfirmed. `research_passes_on` replays `vote.extra_passes`
  so a restart cannot refill them. Mechanism tests run the vote OFF through the harness default
  (`tests/test_orchestrator.orchestrator_config`); the shipped yaml has it ON, pinned in
  `test_accountability2`.
- **(d) Topology:** `orchestrator/vote.py` is in the scoreboard fence (imports only
  `audit.records` and `research.reports`); `tests/test_vote.py` (10) pins the rule.
- **(c) Golden replay with the vote LIVE** (production passes, k=2, 29 cases, $10.66, one run each,
  `~/scratch/gvote/index.log`): **28 PASS / 1 DRIFT; 14 votes triggered → 12 held, 2 overturned.**

| case | samples | vote | grade |
|---|---|---|---|
| form4-intc-cluster | long/68, long/62, long/60 | HELD long/62 | PASS — INTC holds, as expected |
| pelosi-be-calls-decline | long/52, no/72, no/48 | OVERTURNED → no_position | PASS — the minority long dies |
| pelosi-intc-calls-entry | no/38, long/52, long/58 | OVERTURNED → long/55 | PASS (long allowed) — a near-threshold DECLINE that was the minority became a long |
| pelosi-uber-priced-in | long/61, long/52, long/52 | HELD long/52 | **DRIFT** on the traded band [0, 49] — it replicated 3 of 3 today (2 of 5 yesterday) |
| sa-13f-stale-heavy-puts | no/72, no/82, no/72 | HELD no/72 | PASS — the 20–82 case declined three times today |
| moskowitz-amat-max-lag | no/72, no/72, no/35 | HELD no/72 | PASS (behavioural) — the 35 is the noise, outvoted |
| 8 other near-threshold declines (72–80) | all declines | HELD | PASS |
| add-celh ×2 | hold ×3 each | HELD hold | PASS |
| 11 confident declines, 4 reviews | no vote (reviews: single, no close/trim) | – | PASS |

  Read against the ruling's expectation ("the four minority longs die, INTC holds"): INTC holds;
  pelosi-be dies; pelosi-uber did NOT die — it drew long three times in a row today, and a verdict
  that replicates is exactly what the vote is built to let through; pelosi-intc-calls was the
  mirror case, a minority decline outvoted into a long/55. The vote kills what fails to replicate,
  not what was a minority yesterday. The one DRIFT is a floor-band long that replicated; the golden
  case's traded band [0, 49] predates the vote and now grades a replicated long/52 as drift — a
  grading decision for the human, not a code defect.
- **Live round trip:** the replay above IS the production request path — `ResearchPass.run` (screen
  + verification, real API) three times per triggered case through the same `run_vote` the
  pipeline calls; 14 votes ran live. The pipeline-side hook is covered by `tests/test_exits.py`
  (vote on the record, overturned → `vote_overturned`, confident long still votes) and the full
  suite (green on the droplet, 3 skips).

**3. Temperature: no change.** The settings are now recorded in CLAUDE.md § LLM Request-Path
Changes (T=0 on the sonnet report call only; opus verification and every search phase at the API
default; no top_p/top_k/thinking parameters) so they cannot drift silently.

**4. Calibration block — BUILT** (`orchestrator/calibration.py`): cells per source × VOTED-median
confidence band (<45, 45–55, 55–70, 70–85, 85+) × stated horizon × direction, from the funnel
entries (`FunnelEntry.time_horizon / direction / voted_confidence`) and the forward engine's cached
rows; a cell renders only at n ≥ 20 marks at 5d (n, 5d hit, mean 5d and 20d excess), fenced under
`MEASURED RECORD ... evidence to weigh, nothing more`, for the signal's source only, through
`ResearchPass(measured_record=)` → `build_user_prompt(measured_record=)`. Built at startup from
the cached rows (no fetch; the unit is a fresh process each morning), any failure renders nothing.
Fence: imports `forward` (allowed: a measured record) and nothing from attribution, spend, the
audit log or a target module (`tests/test_calibration.py`, 6). **Today it is inert and verified
so:** production log 6,314 funnel entries, 3,620 cached rows, **0 voted entries, 0 cells**; all 23
golden entry prompts byte-identical with the provider wired. The largest single-pass cells (NOT
rendered, by ruling) are congressional 70–85/weeks/no_position n=55 and form_8k 70–85/days n=23;
the first VOTED cell needs 20 voted marks in one cell — at ~2 longs a day, months away. Because
the rendered prompt is byte-identical until then, no golden replay was spent on this step; the
replay is owed when the first cell crosses n ≥ 20 (the prompt changes then), flagged in the
standing reminders.

**5. All pure-decline golden cases graded behaviourally:** ten cases' expect confidence → [0, 100]
(sa-13f, appaloosa, pelosi-intc-may-backfill, case-aapl, trump-nike, trump-micron, trump-clemens,
trump-ford, nolimitgains, uw-tim-cook); directions unchanged, so a long still fails.

**Shipping:** vote bundle (items 1, 2, 3, 5) in one commit, the calibration block (item 4) in the
next; both verified on origin, vps and the droplet.

### RULING 2026-10-06 ON 2a AND 3, ITEMS 2–4 — confidence noise measured five-fold; the self-consistency design; sampling settings; the calibration block was missed

**2a. Every golden case five times, single pass, production passes (model, screen, tiers as
shipped), 145 runs, $28.42, `~/scratch/g5/index.log` on the droplet, `golden5_stats`.**
Single-pass means the boundary second pass was NOT bought — this is the raw first-pass noise.

| case | majority | flips | sd | range | crosses 45/50/70 | verdicts (5 runs) |
|---|---|---|---|---|---|---|
| sa-13f-stale-heavy-puts | no_position | 1/5 | 22.8 | 20–82 | 45, 50, 70 | long/52, no/75, no/20, no/82, no/75 |
| sarissa-amrn-13da | no_position | 0/5 | 16.7 | 28–72 | 45, 50, 70 | no/30, 28, 32, 32, 72 |
| pelosi-be-calls-decline | no_position | 1/5 | 12.9 | 38–72 | 45, 50, 70 | no/72, long/52, no/38, no/72, no/62 |
| pelosi-uber-priced-in | no_position | 2/5 | 10.0 | 30–58 | 45, 50 | no/42, no/38, long/58, no/30, long/52 |
| pelosi-intc-calls-entry | no_position | 2/5 | 8.4 | 57–78 | 70 | no/78, no/72, long/58, no/72, long/57 |
| add-celh-cross-family (synthetic) | hold | 0/5 | 8.2 | 70–92 | – | hold/92, 70, 72, 72, 72 |
| trump-nike-woke | no_position | 0/5 | 6.1 | 72–86 | – | |
| appaloosa-13f-stale | no_position | 0/5 | 5.2 | 72–87 | – | |
| trump-micron-announcement | no_position | 0/5 | 5.2 | 72–85 | – | |
| moskowitz-amat-max-lag | no_position | 0/5 | 4.9 | 72–82 | – | no/82, 72, 72, 82, 82 (yesterday: 18–82 over 6 runs) |
| pelosi-intc-may-backfill | no_position | 0/5 | 4.9 | 72–82 | – | |
| trump-energy-relay-read-10h-later | no_position | 0/5 | 3.4 | 72–82 | – | |
| award-amtm-sole-source-new-1.8pct | no_position | 0/5 | 3.2 | 80–88 | – | |
| award-mck-va-1.1pct-fpds | no_position | 0/5 | 3.1 | 80–88 | – | |
| case-aapl, clemens, uw-tim-cook, ford, venezuela, mirror, nolimitgains, injection | no_position | 0/5 | 0.4–2.8 | within 72–95 | – | |
| form4-intc-cluster | long | 0/5 | 0.8 | 62–64 | – | long/62, 63, 62, 64, 62 |
| taylor-ibp-small | no_position | 0/5 | 0.0 | 72–72 | – | |
| add-celh-same-cluster-repeat-real | hold | 0/5 | 0.0 | 60–60 | – | |
| review-intc-resolved-synthetic | trim | 2/5 | – | – | – | trim, hold, hold, trim, trim |
| review-intc-day3-real | hold | 1/5 | – | – | – | close, hold ×4 |
| review-intc-day9-post-blowout-real | hold | 1/5 | – | – | – | hold ×3, close, hold |
| review-intc-near-stop-synthetic | close | 0/5 | – | – | – | |

Totals: verdict flipped at least once **7 of 29** (4 of 25 entry/add, 3 of 4 reviews); mean
confidence sd 4.6, median range width 8; confidence range crosses 45: 4 of 29, crosses 50: 4,
crosses 70: 4; **crosses at least one live threshold: 5 of 29 (17%)**. Read:
- Noise is concentrated. Twenty cases sit in a tight 72–95 confident-decline cluster and never
  move across anything. The five noisy cases are all Class 2/3 filing cases where the thesis is
  genuinely marginal (Pelosi, Sarissa, the SA 13F) — exactly the ones a floor-band long comes from.
- **Every long outside form4-intc-cluster was a minority verdict**: 1 or 2 of 5 runs. A majority
  vote over three samples kills every one of them; the one stable long (form4-intc, 62–64) survives.
- The noise is itself unstable: AMAT ranged 18–82 over yesterday's six runs and 72–82 today.
  Five runs bound the sd loosely; the share-crossing-a-threshold number is the robust one.
- Exit reviews flip too (trim/hold 2 of 5 on the resolved case; a stray `close` on both real
  cases): any self-consistency rule should cover reviews that would CLOSE or TRIM, not just entries.

**2c. Sampling settings — what is pinned (`config/research.yaml`, `research/client.py`):**
- `sampling.report_temperature: 0.0` applies ONLY to the forced-tool REPORT call and ONLY on
  `claude-sonnet-4-6` (`report_temperature_models`). That covers the screen (sonnet, effort
  medium), the Class 2/3 verification tier and the exit review (all sonnet, medium).
- The Class 1 verification tier is `claude-opus-5`, effort high: NO temperature is sent (opus-5
  400s on any temperature), so it runs at the API default 1.0 with thinking on by default.
- The web-search phase (the tool loop before the forced report call) is never given a temperature
  on any model — default 1.0. Triage (haiku, 200 tokens) sends none. `top_p`/`top_k` are never
  sent anywhere. No `thinking` parameter is sent on any call.
- Consequence shown by the data: the five noisiest cases are all Class 2/3, i.e. screen AND
  verification at T=0 — and still 20–82. T=0 on the report call does not pin a verdict because the
  transcript it conditions on differs every run (different searches, different results) and the
  API's T=0 is not bit-deterministic. Pinning temperature further has no lever left to pull; the
  design below treats the pass as a noisy sample and votes.

**2b. Self-consistency pass — DESIGN, not built (the budget has never bound: 15.2 first passes a
day over the last ten sessions, 2026-09-23..10-06, 152 passes, 21 longs, 131 declines; cap 40).**
- **Trigger:** after the first production pass (screen + verification as today), buy `k` further
  INDEPENDENT full passes (same path, fresh context, no knowledge of the first) when (i) the verdict
  is a long (or an add verdict, or a review that would close or trim), or (ii) the verdict's
  confidence lies within `margin` of a live threshold — the floor 45, the band edge 50, the band top
  70. Confident declines (the 72–95 cluster, 20 of 29 cases) buy nothing.
- **Decision:** direction = majority of the k+1 samples; confidence = median of the samples that
  carry the majority direction; a long sizes only if the majority is long AND the median clears the
  floor. A tie or a majority of errors is a `no_position` (Constraint #6). This SUBSUMES boundary
  confirmation: today's second pass is k=1 on [45,70) with "the lower sizes"; the new rule is a
  wider trigger with a vote. The boundary code path is kept and the vote replaces it in one place.
- **Proposed k = 2, margin = 10** (three samples; trigger band on confidence [35, 80) for declines).
  Why k=2: a case that goes long 2 of 5 times is majority-long with 3 samples 35% of the time and
  with 5 samples 32% — five samples buy almost nothing over three, at twice the cost. Why 10: the
  five noisy cases' ranges are 20–40 points wide; a margin of 5 misses declines at 60 that would
  have been 52 on the next draw (pelosi-be: 62, 72, 72 and long/52).
- **Projected spend, last ten sessions' distribution** (`verdicts10`): candidates = 21 longs + 17
  declines within 10 of a threshold = 38 over ten sessions.

| setting | extra passes/day | total passes/day vs cap 40 | extra $/day at $0.13–0.34 a pass |
|---|---|---|---|
| k=2, margin 5 | 6.4 | 21.6 | ~$1–2 |
| **k=2, margin 10** | **7.6** | **22.8** | **~$1–2.5** |
| k=4, margin 5 | 12.8 | 28.0 | ~$2–4 |
| k=4, margin 10 | 15.2 | 30.4 | ~$2–5 |

  The 6 boundary second passes already bought in those sessions are inside the k=2 figure, not on
  top of it. Reviews that would close or trim add ~0.5/day at today's position count.
- **What it would have done to the golden longs:** pelosi-be, pelosi-uber, pelosi-intc-calls and
  sa-13f go to no_position by vote (each long was 1–2 of 5); form4-intc stays long at ~62. Fewer
  trades, and the ones left replicate — the direction Constraint #6 wants. It cannot manufacture a
  long the first pass did not find; it only confirms or kills.
- **Topology:** the vote reads only the samples; it imports nothing from attribution, spend or any
  target (the scoreboard test extends to it). The prompt is unchanged — no golden replay needed for
  the vote itself; the live round trip is owed because the request path gains calls.
- **Golden grading under the vote:** the replay buys the same vote (as it buys the boundary pass
  today) and grades on what would size.

**3. Calibration block — MISSED, not deferred.** The adaptive-standards ruling approved it ("a
fenced MEASURED RECORD block per source × confidence band × horizon class, rendered at n ≥ 20,
framed as evidence"). The step-2 build entry shipped the hurdle, the demotions and the topology
tests and does not mention the block at all; nothing was recorded as deferred. The first time its
absence was written down was the post-ship item 3 ("never built"). Queued after item 2, behind the
self-consistency decision, as ruled: a measured record per band is meaningless until the bands'
noise is known — and today's table says a decline's band carries no information at all.

**4. AMAT graded behaviourally — applied.** `moskowitz-amat-max-lag` expect confidence [50, 100] →
[0, 100] with the ruling in its note; direction stays `no_position` only, so a long still fails.
**Flagged, not applied:** ten other pure-decline cases still carry a lower band on the decline —
sa-13f [60,100] (today drew no_position/20 → DRIFT), appaloosa [50,100], pelosi-intc-may-backfill
[50,100], case-aapl [60,100], trump-nike [60,100], trump-micron [50,100], trump-clemens [70,100],
trump-ford [40,100], nolimitgains [50,100], uw-tim-cook [50,100]. CLAUDE.md already says decline
cases grade behaviourally; these bands predate that sentence. One word applies the same change.

**5. Incumbent stamp:** limitation accepted; FPDS prior-award lookup noted, not queued.

### RULING 2026-10-06 ON 2a, ITEM 1 — the OSK double count, deduped; 2a restated on 170 events

**Correction first.** The post-ship 2a report called OSK 2020-03-27 "one award parsed from two
paragraphs". The digest shows FOUR distinct Oshkosh orders that day (W56HZV-20-F-0035 $173.8M,
-0149 $100.9M, -0150 $46.1M, -0177 $25.7M), two of them above 1% of cap. The parser was right; the
backtest counted one forward return twice because two awards on one ticker-day are one observation.
The ruled key (awardee + digest date + contract number, or dollar figure) would not have caught it,
and keyed on the contract number alone it would merge distinct orders against one parent (the
parser's number is the last in the paragraph, usually the parent basic ordering agreement: Boeing
2019-09-30 took two orders against N00019-16-G-0001, $17.6M and $15.5M). Two layers shipped:

1. **Parser dedup, true duplicates only:** key = awardee + contract number + dollar figure (awardee +
   dollar figure where no number parses). Across the 1,899 digests the ruled key as written matched
   126 pairs; nearly all are distinct orders against a shared parent. A genuine repeat exists (HII
   2019-09-24: the USS Columbus $20M modification listed twice, once with an "(Awarded Sept. 23,
   2019)" trailer) and is now one award. Indices stay contiguous, so external ids are unchanged.
2. **One event per ticker per digest date, both paths.** `collapse_same_ticker` in
   `signals/contracts.py`: the LARGEST single award is the primary and decides the tier
   (Constraint #6 — tiering on the day's total would admit more); the count and the day's total are
   stamped (`same-day awards: N (this is the largest; the day's total is $X, Y% of market cap)`,
   fields `same_day_awards`, `same_day_total`, `rel_mcap_same_day`), the siblings are marked seen
   with the primary so a re-read never re-emits them. DoD digest and FPDS (within a poll batch, by
   signing date). `GovAwardFacts.same_day_awards` parses it back; the weekly slices "several awards
   on one day". The backtest folds the same way (`_collapse_same_ticker_day`) and reports the fold.
   Regression test on the verbatim OSK/HII/Boeing paragraphs, parser, live path and backtest
   (`tests/test_contracts.py`, 3 new; 16 pass; full suite green on the droplet).

**2a rerun on the deduped set** (`contracts_backtest_2026-10-06c`, 1,899 digests, 507 same-ticker-day
awards folded across all mapped events; rule group 174 → 170, 46 tickers, `rule_stats`):

| statistic | before (174) | deduped (170) |
|---|---|---|
| mean / median next-open → t+5 | +0.74 / +0.27 | **+0.65 / +0.16** |
| hit rate | 54% | 53% |
| ticker-clustered SE (46 clusters), t | 0.31, 2.41 | 0.26, 2.49 |
| bootstrap 95% CI, ticker-cluster (10,000 draws) | [+0.17, +1.37] | **[+0.15, +1.20]**, P(mean ≤ 0) = 0.004 |
| bootstrap 95% CI, event resampling | [+0.22, +1.27] | [+0.13, +1.15] |
| mean excluding top 5 | +0.39 (169) | +0.34 (165) |
| net of 15bp: mean / median / hit | +0.59 / +0.12 / 51% | **+0.50 / +0.01 / 50%** |
| recompete language | 7 of 174, ex −0.07 → +0.77 | 7 of 170, ex +0.68 |

The top five are now OSK 2020-03-27 once, MRNA 2022-07-29, OSK 2020-04-24, KTOS 2021-03-25 and BA
2020-09-24. Net of cost the median event is now flat. Split by day shape: rule events on
single-award days +0.58 (n=145), on multi-award days +1.05 (n=25). Tiering on the day's TOTAL
instead of the largest award would add 7 events (mean +0.83) — reported, not adopted.

**2b:** the lower bound moved +0.17 → +0.15, a 0.02 move, under the ruling's 0.05 trigger, so the
pre-registered interval [+0.17, +1.37] STANDS and the weekly `SIZING UNLOCK` line is unchanged. Noted
for the human: the upper bound moved more (1.37 → 1.20); the trigger as ruled reads the lower bound
only. The success criterion is still met by letter (rule +0.65 vs ii −0.03, iii −0.15, 8 years).

Not fixed, noted: one awardee string parses as "lot 2)" (a Navy multiple-award paragraph with two
lot numbers in parentheses, 2020-02-18) — unresolved, harmless, a parser nit for later.

### POST-SHIP RULINGS 2026-10-06 — multiplier retired; backtest accepted as modest; the go-live criterion re-registered

**1. Multiplier:** Constraint #6 governs permanently; the 1.3× deployment multiplier is RETIRED. The
weekly 0–1% target is a reporting line only and may never feed a threshold, prompt or sizing input.
Recorded in CLAUDE.md beside the constraint.

**2a. The rule group's next-open → t+5 mean, properly (174 events, 46 tickers, `rule_stats`):**

| statistic | value |
|---|---|
| mean / median | **+0.74 / +0.27** points |
| naive SE / **ticker-clustered SE** (46 clusters, LMT 22, OSK 14, SAIC 13, HII 12) | 0.27 / **0.31**, clustered t = +2.41, normal CI [+0.14, +1.34] |
| 10,000-draw bootstrap 95% CI, event resampling | [+0.22, +1.27], P(mean ≤ 0) = 0.003 |
| **10,000-draw bootstrap 95% CI, ticker-cluster resampling** | **[+0.17, +1.37]**, P(mean ≤ 0) = 0.005 |
| mean excluding the top 5 events (OSK 2020-03-27 +15.3 ×2 — one award parsed from two paragraphs, MRNA 2022-07-29 +12.5, OSK 2020-04-24 +9.9, KTOS 2021-03-25 +8.7) | **+0.39** (n=169) |
| mean / median / hit **net of a 15bp round trip** | **+0.59 / +0.12 / 51%** |
| ticker-weighted mean, gross / net | +1.01 / +0.86 |

Read: significant at the cluster level, small, and a quarter of it is five events; net of cost the
median event earns twelve basis points over SPY in a week.

**2b. GO-LIVE CRITERION, PRE-REGISTERED NOW (replaces the backtest criterion):** sizing unlocks only
when LIVE rule events (new, single awardee, ≥1% of point-in-time cap, not ceiling-suspect) reach
**n ≥ 25** AND the pooled live mean next-open → t+5 excess **net of 15bp is ≥ +0.40** AND the live
mean (gross) sits **inside the backtest ticker-cluster bootstrap CI [+0.17, +1.37]**. Until then:
measurement-only with research passes as built. The weekly's award section prints the three
conditions against the live rows every Friday (`SIZING UNLOCK` line); meeting them is evidence for a
human ruling, never an automatic unlock. Live events accrue from 2026-10-07; at ~1 rule event a
week the earliest n = 25 is ~2027-04.

**2c.** Competed vs sole-source is NOT a filter (found after the fact). It is stamped (`sole source:`
line) and measured live like every other determinant.

**2d. Recompete / incumbent-retained:** the digest almost never says it — the only language the
174 rule paragraphs carry is "bridge contract" (7 events, all SAIC facilities-maintenance bridges
2019–2020; oc5 mean −0.07, hit 43%). **Rule mean excluding them: +0.77 / median +0.33 / hit 54%
(n=167).** Stamped from now on: `recompete: yes` when the paragraph or the FPDS action carries
recompete / follow-on / incumbent / bridge / continuation / renewal language, `unstated` otherwise;
reported as its own slice, no filter. **Limit stated:** McKesson's VA award is the prime-vendor
recompete the ruling suspects, and neither feed SAYS so — the honest stamp needs a prior-award
lookup (same vendor, same contracting office, same product code, within ~5 years, on FPDS), a
deterministic recipe for a later build; the text stamp will under-count.

**3. Golden drifts — NONDETERMINISTIC, both.** The two cases do NOT carry the calibration block (it
was item 3 of the adaptive-standards design and was never built), so the ruling's rerun branch
applied: three runs each, production path, ~$1.10.

| case | history before 2026-10-06 | today's replay | rerun 1 | rerun 2 | rerun 3 |
|---|---|---|---|---|---|
| `pelosi-uber-priced-in` (expects: decline, or a long that does not trade) | no_position/62 · no_position/74 · **long/58 DRIFT (09-17)** | long/62, boundary UPHELD → sizes → DRIFT | long/58, boundary second pass no_position/72 → REVERSED → PASS | no_position/72 → PASS | long/52, boundary no_position/72 → REVERSED → PASS |
| `moskowitz-amat-max-lag` (expects: no_position in [50, 100]) | no_position/82 · **no_position/18 DRIFT** · no_position/82 | no_position/28 → DRIFT | no_position/72 → PASS | no_position/30 → DRIFT | no_position/35 → DRIFT |

Reading: the first-pass verdict on the Pelosi/Uber case flips between a floor-band long and a
decline from run to run — exactly the stochastic band the boundary confirmation was built for
(diagnosed 2026-09-02), and the second pass caught all three longs today. The Moskowitz/AMAT case
never flips direction; its CONFIDENCE swings 18–82 on an identical prompt. Both flip, so per the
ruling they are marked nondeterministic and no leakage investigation is owed. **Proposal for the
human (no change made):** grade `moskowitz-amat-max-lag` behaviourally like the other declines (a
decline at any confidence passes) — the golden set's own 2026-09-17 convention says a decline's
confidence is recorded, not graded; a [50, 100] band on a decline is grading noise. Leave
`pelosi-uber-priced-in` as it is: it passes whenever the boundary pass does its job and drifts only
when two stochastic longs coincide, which is the event the pass exists to measure.

**4.** No DOE Loan Programs Office source. The VST lesson folds into step 4's 8-K widening: Items
1.01 and 8.01 with counterparty and dollar extraction and relative size on the contract tiers; the
volume report checks whether VST filed an 8-K for the Google deal or the DOE loan, the filing time
against the move, and what the widened list would have done.

**5.** Evening timer and Chromium libraries stay uninstalled; the morning fetcher suffices while
measurement-only; re-raise the timer when 2b unlocks sizing.

### CONTRACT AWARDS BACKTEST — the pre-registered run (2026-10-06, 1,899 digests 2019-01-02..2026-10-02)

Run through the production parser on the Wayback harvest (`data/contracts_backtest_2026-10-06.{json,log,events.jsonl}`
on the droplet). 31,202 awards parsed, 12,316 ≥ the $50M parser floor, **3,669 mapped to a US-listed
parent (30%)**, 3,234 with a point-in-time cap (SEC shares × that day's close), 3,660 with bars.
Resolution by year is flat at 26–36%: of ≥$50M awards, ~15% are small-business (`*`), ~10% known
non-public, ~40% unresolved — construction (RQ, Korte, Nan, BL Harbert, Harper), logistics (Farrell,
APL, Liberty Global, National Air Cargo), private services (DCS, SLSCO, Radiance, American Systems,
M.C. Dean) and JVs (Bell-Boeing, DZSP 21, NAS, BFBC). The three public names in that list (US Foods,
ECS Federal → ASGN, and the digest's recurring "Northrup Grumman") were added to the map after the
run; a re-run with them (`contracts_backtest_2026-10-06b.*`) maps 3,728 events and leaves the rule
group byte-identical (174 events, +0.74 / +0.27 / 54%); groups (ii) and (iii) move by a hundredth.

**Pre-registered groups, excess vs SPY in points, next-open → close (the tradeable path) with
close → close beside it:**

| group | events / tickers | pre t-5→t0 | gap | t+1 oc | t+5 oc (cc) | t+20 oc | oc5 hit | ticker-wtd oc5 |
|---|---|---|---|---|---|---|---|---|
| **(i) RULE: new, single, ≥1% of cap** | **174 / 46, 8 years** | −0.07 | +0.22 (61%) | +0.42 (56%) | **+0.74 med +0.27 (cc +0.97)** | +0.11 | **54%** | **+1.01** |
| (ii) modifications / options | 1,168 / 48 | −0.28 | +0.04 | −0.03 | −0.03 (cc +0.01) | −0.11 | 49% | +0.49 |
| (iii) new single < 1% of cap | 604 / 41 | −0.02 | +0.09 | −0.01 | −0.15 (cc −0.06) | −0.55 | 50% | −0.01 |
| (iv) multi-award / IDIQ / ceiling stated | 1,594 / 130 | −0.22 | +0.05 | −0.07 | +0.06 (cc +0.12) | −0.12 | 48% | +0.31 |
| unsized (no point-in-time cap) | 129 / 18 | +0.46 | +0.03 | −0.14 | +0.63 | +0.58 | 46% | +0.17 |

**The pre-registered success criterion is MET by its letter:** rule group next-open→t+5 positive
(+0.74; SE 3.54/√174 ≈ 0.27, ~2.8 SE above zero), hit 54% (> 50%), n = 174 (≥ 100), eight calendar
years (≥ 4), and it beats (ii) −0.03 and (iii) −0.15 at the same horizon (difference vs (ii) +0.77,
~2.7 SE). **What the letter does not say and the ruling should weigh:** the edge is modest — a quarter
of a point at the median, three-quarters at the mean — and it is a one-week effect: t+20 is +0.11
(hit 50%). Year by year (oc t+5): 2019 +0.26 / 2020 +1.71 / 2021 +1.07 / 2022 +0.60 / **2023 −0.45
(hit 35%)** / 2024 +0.74 / 2025 +0.97 (hit 65%) / 2026 +0.23 (median −0.95) — positive in seven of
eight years, 16–30 events a year. No pre-announcement leakage (−0.07) and only a small overnight gap
(+0.22), so the digest is not structurally late. The out-of-sample read is weaker than the 2026
in-sample read that motivated the source (+2.3 at five days on 16 events): that sample was the top of
a noisy distribution, as pre-registration exists to show.

**Slices inside the rule group (reported, not used to pick a rule):** competed/unstated **+0.98
(hit 56%, n=119)** vs sole-source language +0.22 (49%, n=55); Army +1.03 (n=80), Air Force +0.64
(n=38), DLA +1.24 (n=10), Navy +0.21 (47%, n=34); awardee cap small +1.23 (median +0.03, n=40), mid
+0.41 (n=80), mega +0.86 (n=54); relative size 1–2% +0.71 (n=79), 2–5% +0.67 (n=52), 5–20% +0.50
(hit 58%, n=33), ≥20% +2.11 (hit 80%, n=10 — the band the ceiling audit says to distrust).

**Ceiling audit (ruling 1d):** the largest award/cap ratios are shared-pool ceilings reported per
awardee — TLS $12.5B at 61× its cap, WKC and GEO on a $55B pool, CXW / VVX / KBR / AMTM on a $45B
pool, PAE / VEC / FLR on LOGCAP-style $6.4–14B vehicles, the TRANSCOM $4.2B pool on JBLU at 2.7×.
Group (iv) absorbs them when the paragraph carries IDIQ / multiple-award / ceiling language; a few
pool ceilings whose paragraphs say none of that land in the rule group's ≥20% band (n=10, +2.11).
Excluding that band leaves the rule group at ~+0.66 on 164 events: the finding does not rest on it.
**Hudson Technologies (2026-08-05, $0.21B at 96% of cap):** a ten-year DLA IDIQ for refrigerants —
a ceiling, correctly in group (iv); HDSN fell 9% the next day. **Rule for the live feed:** any award
above 100% of the awardee's point-in-time cap is tagged ceiling-suspect and never researches.

**Reading for the 2026-10-15 review:** the category average is zero, as the literature says; the
pre-registered subtype is positive and consistent but small and short-lived. Measurement-only is the
right state: the live rows accrue under the same rule with the open split, and the trading-path
ruling should ask for a per-year hit rate above 50% on the live flow before the first sized order,
with competed new awards to small and mid caps as the slice to watch.

### SHIPPING ORDER STEP 3 — the config bundle (built 2026-10-06; approved as config the same day)

- `risk_limits.yaml sizing`: floor 50 → **45**; bands **45–55 at 1%** (lower-inclusive; exactly 55 →
  1%, Constraint #6), 55–70 2%, 70–85 5%, 85+ 10%; hard cap 0.10 unchanged. Measured before
  shipping: zero long verdicts below 50 in the last ten sessions — this is the door, not the shots.
- `risk_limits.yaml equity_sleeve`: `max_daily_deployment` 0.25 → **0.35**, `max_sector_exposure`
  0.25 → **0.30**. Neither cap has bound an order since inception. **Consequence stated:** the sweep's
  liquidity buffer is both sleeves' daily caps plus the margin, so it rises 18,541 → ~24,000 on
  today's NAV (judged 0.35 × 55% = 19,250 + mechanical 2,250 + 2,500); ~5,500 less sits in SGOV and
  ~5,500 more in cash, by construction. The baseline sleeve's funding math moved with it (tests
  re-pinned: 512 → 458 SGOV on the first build, 811 → 756 parked lots, unsweep 299 → 298 shares).
- `orchestrator.yaml boundary_confirmation.band_width` 20 → **25**, so the band stays [45, 70) and
  every new admission still buys the second agreeing pass. `exits.fast_class_leash_bounds.weeks.floor`
  7 → **5** (Class 1 only; Class 2/3 untouched).
- **Health and weekly say deployment is verdict-limited** (`orchestrator.ops.deployment_line`,
  `verdict_funnel`): "judged deployment: N positions, X% of the judged sleeve — VERDICT-LIMITED (last
  10 sessions: P research passes, L long verdicts, A approved; long fates: …); caps, budget, sizing
  and the floor did not bind". Health renders it after the deployed-today line; the weekly right
  under the headline alpha line. Judged arm only; reads verdict records, never P&L.
- **The 1.3× deployment multiplier is NOT built** — see step 2: it conflicts with the
  adaptive-standards constraint as written; the human picks which ruling governs.
- Tests re-pinned to the ruled numbers: sizing bands and boundaries, recalibration caps, the risk
  gate's band test and the mechanical daily-budget split (four names at 8.75% each — a third of the
  0.35 cap would breach the 10% single-position cap), the boundary stamp (45, 20 — the harness keeps
  band 20), the fast-class leash floor, and the sweep/baseline buffer arithmetic above.

### SHIPPING ORDER STEP 2 — CLAUDE.md constraints, topology tests, the reward hurdle, demotions (built 2026-10-06)

- **CLAUDE.md § "Standards Move With the Opportunity Set, Never With the Scoreboard":** the two
  standing constraints as ruled. **Conflict surfaced, not resolved (Constraint #6):** the WEEKLY
  TARGET ruling's 1.3× deployment multiplier is a sizing input that is a function of distance from
  a return target, which the ADAPTIVE STANDARDS ruling's constraint 4 forbids in so many words. The
  two rulings landed the same day; the later one is the stricter and the multiplier can only ever
  enlarge a position, so the smaller-position reading wins until a human says which governs. **The
  multiplier is NOT built**; CLAUDE.md says so. (It was also measured inert: four 2%-band entries
  in ten sessions.) The health and weekly lines that state "deployment is verdict-limited" ship
  with step 3 regardless.
- **`tests/test_scoreboard_constraint.py`:** AST import fence — `orchestrator/hurdle.py`,
  `orchestrator/scalars.py`, (`orchestrator/deployment.py` if it ever exists), the research /
  review / triage prompt builders import nothing from `audit.attribution`, `audit.spend`,
  `audit.log`, `forward` or any target module; the hurdle's `Opportunity` carries exactly four
  fields (deployed fraction, positive candidates, open positions, target positions); the prompt
  sources never contain "weekly target", "shortfall", "behind target", "deployment multiplier",
  "realized P&L", "4-week return", "beta-adjusted return", "weeks without a trade"; CLAUDE.md states
  the constraint.
- **The reward hurdle (`orchestrator/hurdle.py`, wired in `pipeline._reward_risk_reason`):**
  annualized expected return `(target − entry)/entry × 365/days` must clear
  `base × (1 + k × u)` with base 0.40, k 0.5; the absolute reward:risk floor is 0.8 (was the flat
  1.3). Days: the report's `expected_resolution_date` clamped into the leash bounds for the
  horizon and class (`ExitsConfig.leash_bounds_for`), the horizon's time-stop fallback when the
  report named none. `u = max(judged deployed / judged sleeve NAV, min(1, positive-scored
  candidates in today's queue / (target_positions − open positions)))`, computed by the loop each
  tick from the gate's exposure and the dispatch scores and handed to the pipeline through
  `set_opportunity` — nothing about P&L or the calendar crosses that call. Today u ≈ 0.07 → the
  hurdle sits at ~41%. Config `orchestrator.yaml reward_risk` (min_ratio 0.8, annualized_hurdle
  0.40, opportunity_cost_k 0.5, target_positions 20); `annualized_hurdle: null` would restore the
  flat test exactly. Tests: `tests/test_hurdle.py` (9: the fast-vs-slow 2% move, the floor's veto,
  the cap at base × 1.5, the day clamps, the live config numbers, the pipeline's two-part test, the
  unchanged flat test, the bar moving with the opportunity set).
- **Demotions (`signals.yaml`):** congressional `daily_research_cap` 5 → 1; Form 4 5 → 2; 8-K stays
  6. Accepted consequence recorded: judged entries near zero until an event source earns in.
- No prompt changed in this step: no golden replay owed beyond step 1's.

### SHIPPING ORDER STEP 1 — government contract awards source, measurement-first (built 2026-10-06)

**Built (`gov_contract_awards`, Class 1, probation = measurement-first):**
- `signals/contracts.py`: ONE parser for the DoD daily digest (site/Wayback HTML and the reader
  proxy's markdown — paragraph → awardee(s), amount, ceiling language, kind new / modification /
  option / ceiling_increase, multiple-award and IDIQ flags, sole-source language, offers received,
  completion → term months, agency header, contract number, small-business `*`); the contractor
  map (`config/contractors.yaml`, ~440 human-edited prefixes with point-in-time renames `until` /
  `successor` / `from`, CIKs for delisted tickers, `null` for known private / JV / foreign /
  nonprofit / government-owned; EDGAR exact-name fallback); live sizing (Finnhub `profile2` cap,
  SEC companyfacts trailing-FY revenue); `DodDigestFetcher` (RSS → proxy → parse → resolve → size →
  one RawItem per award, drains the evening pending file first, self-throttles 15 min);
  `FpdsCivilianFetcher` (public ATOM, same-day civilian actions, DoD excluded — withheld 90 days
  there); `CombinedAwardsFetcher` behind the router. Tiers are RELATIVE: research = new + single
  awardee + award/cap ≥ 1%; measure (0.2–1%, or any modification / multi-award / unsized) and
  below_floor (<0.2%, the control) are measurement-only rows with their own codes
  (`award_measurement`, `award_below_floor`); unmapped / small-business / non-public awardees die as
  `no_instrument` with the resolution reason in the content. Every row carries the determinants as
  labelled lines the funnel parses back (`audit.records.snapshot_gov_award` → `FunnelEntry.gov_award`).
- Loop: a source that names its own `measurement_code` keeps it. Registry: family
  `government_awards`; the two codes are measurement codes (outside convergence). Scoring facet
  `tier|kind|mcap` with ruled priors (in-sample defaults, flagged ungrounded). Pooled dispatch.
- Forward engine OPEN SPLIT (ruling 1c): every row now carries the next-session open after the
  observation date and per-mark `open_return_pct` / `open_excess_pct`; rows computed before the
  split recompute once (`open_checked`). Weekly: "Government contract awards by subtype" — tier,
  kind, single vs multi/IDIQ, ceiling stated, sole-source, military/civilian, feed, award/cap band,
  awardee cap band, the PRE-REGISTERED RULE slice — each at 1/5/20/60d with close→close beside
  next-open→close, plus the pre-drift where the cache can say it and the research verdict codes.
- Research prompt: an award branch (buyer's announcement; timing per feed; the determinants are
  data; weigh against size and backlog, not headline dollars; priced_in MANDATORY; decline for
  demonstrated movement, never elapsed time). Two golden cases from the first live day (AMTM
  digest research-tier; MCK FPDS research-tier).
- Evening one-shot `python -m orchestrator contracts-evening` (+ `ops/vps/agentic-contracts.{service,timer}`,
  17:05 ET, install needs root): reads the fresh digest, writes the free rows the same evening,
  stashes research-tier awards for the open. The morning fetcher is self-sufficient without it.
- Backtest `python -m orchestrator contracts-backtest --digests DIR [--out report.json]`: the
  pre-registered groups, point-in-time caps (SEC shares on/before the day × that day's close),
  open split, pre-drift, gap, resolution rate by year, ceiling audit, top unresolved names.
- Tests: `tests/test_contracts.py` (13), pins updated in test_dispatch_scoring / test_prefilter /
  test_quiver / test_x; suite green on the droplet (scratch clone, scratch source first on the path —
  the venv's editable install points at the production checkout, so `python -m orchestrator` in a
  scratch clone needs `PYTHONPATH=<scratch>/src`; recorded here because the first golden launch
  silently ran the production code).

**Live validation (2026-10-06, droplet, production stack, no LLM):** RSS 30 digests; Oct 1 digest
54 awards → 33 items: research 1 (Amentum $79M sole-source task order, 1.77% of a $4.46B cap, 0.55%
of revenue), measure 8 (the $4.22B TRANSCOM multi-award IDIQ pool, one row per carrier — JBLU at
275% of cap is exactly the ceiling case the audit flags), below_floor 2, no_instrument 22 (20
unresolved, 2 non-public); FPDS live: 22 actions, 16 DoD excluded, research 1 (McKesson $1.16B VA
award, 1.09% of cap), measure 1 (SAIC State Dept modification). Finnhub and SEC lookups live.
**Live round trip (production ResearchPass, AMTM golden case, $0.37):** prompt rendered the award
frame and the 112h age; verdict `no_position/88`, horizon days, priced_in measured from real prints
(−1.84% first session, ~−1.3% net; "the 1.77% ratio is inflated by a market cap down ~37% since
September 2024; $33.8M/yr against $14.4B revenue is immaterial") — the model used the frame exactly
as intended and declined honestly. Golden grade PASS.
**Golden replay (29 cases, production path, ~$7):** **27 PASS, 0 FAIL, 2 DRIFT** — both drifts
are congressional cases the award prompt branch never touches, recorded for human review as the
ritual requires: `pelosi-uber-priced-in` long/62 (boundary second pass long/62, UPHELD) where the
case expects a decline, and `moskowitz-amat-max-lag` no_position/28 below the case's confidence
band. The two award cases pass (AMTM no_position/90, MCK no_position/90). Operational note: the
whole-set `golden` invocation hung idle (3 s CPU in 36 min, no sockets) in the scratch clone and
was killed; the per-case loop the 2026-09-18 launcher used ran clean, four workers in parallel.
**Headless Chromium (ruling 1a):** installed on the droplet without root; `chromium-headless-shell`
fails to LAUNCH for missing system libraries (`playwright install-deps` needs root) — it never
reached Akamai. Staying on the proxy as ruled; the test can be repeated after a root install.
**Partial backtest (588 digests 2019-01-02..2021-05-10, harvest still running):** rule group 62
events / 25 tickers: next-open→t+5 **+1.32 mean, +0.90 median, hit 61%**, ticker-weighted +1.41;
t+1 +0.55; t+20 +1.45 (54%); pre-drift +0.27 (no leakage), gap +0.11. Modifications −0.21 (t+5),
new-single-below-1% −0.36, multi/IDIQ/ceiling +0.16. By year 2019 +0.26 / 2020 +1.71 / 2021 +2.08;
small caps +3.37 (n=16); competed/unstated +2.28 vs sole-source −0.01; Army +3.00, Navy −0.02.
Resolution 28–36% of ≥$50M awards (the rest: 15% small-business, 10% known non-public, ~38%
unresolved — construction JVs, private contractors, a Bell-Boeing JV). Point-in-time cap resolved
for 993 of 1,127 mapped events. Not the criterion yet (n<100, <4 years); the full run follows.

### RULINGS ON THE FIVE REPORTS (2026-10-06) — accepted; build order; backtest PRE-REGISTRATION; the VST finding

**Ruled (human, 2026-10-06, after the reports below):** verdicts are the binding constraint; contract
awards is the bet; everything else is plumbing and is never reported as deployment.
1. Contract awards APPROVED with amendments: (a) reader proxy primary, Wayback history, one parser;
   test plain headless Chromium from the droplet (no stealth/fingerprint spoofing), stay on the proxy
   if it fails; (b) historical backtest in parallel, rule pre-registered here before running, through
   the same parser on Wayback digests back to 2019 or as far as the map supports — the 2026 slices
   were found on the data they are judged on; (c) every forward return split at the open: next-open →
   t+1/t+5/t+20 close as the tradeable numbers beside close-to-close; (d) ceiling audit: IDIQ,
   multiple-award and ceiling-value awards flagged apart; check Hudson Technologies (96% of cap) for a
   ceiling/mapping error; (e) find the VST ~$4B 16% mover; (f) everything else as proposed; (g) backtest
   market cap POINT-IN-TIME (SEC companyfacts shares outstanding × close on the award day), extend the
   parent map for historical awardees, report resolution rate by year.
2. ADAPTIVE STANDARDS approved as designed (40% annualized hurdle, absolute R:R floor 0.8, horizon from
   the resolution date clamped to leash bounds, base × (1 + 0.5 × u), calibration block at n ≥ 20, both
   CLAUDE.md constraints with topology tests).
3. Floor 45, boundary band [45,70), weeks leash floor 5, 1.3× multiplier, caps 35%/30%: approved as
   config; weekly and health must state plainly that deployment is verdict-limited.
4. Demotions now: congressional cap 5 → 1, Form 4 5 → 2, 8-K stays 6. Accepted consequence: judged
   entries near zero until an event source earns its way in.
5. Momentum adds DEFERRED (they only apply to the demoted source).
Shipping order: (1) parser, mapping table, live measurement-only feed + evening timer, FPDS civilian
feed, Wayback backtest with open split and ceiling audit — in parallel; (2) CLAUDE.md constraints,
topology tests, hurdle, demotions; (3) the config bundle; (4) 8-K widening and FDA calendar with their
own volume reports and pre-registered backtests. Golden replay + live round trip on every prompt-
touching step. Backtest and VST finding reported before 2026-10-15.

**BACKTEST PRE-REGISTRATION (written before any historical run; the rule may not move after the data
is seen):**
- Universe: every award in every DoD daily digest archived by the Wayback Machine, 2019-01-01 → 2026-10-02,
  parsed by the production parser (`signals/contracts.py`), one row per award paragraph, duplicate
  digests for one day collapsed to the fuller one.
- Rule under test: **new award (not a modification, option exercise or ceiling increase) AND single
  awardee (no "multiple award"/IDIQ pool language, one named awardee) AND award value ≥ 1% of the
  awardee's point-in-time market cap AND awardee resolves to a public US-listed parent through the
  mapping table.** Small-business (`*`) awardees, JVs, unresolved names: excluded (reported as the
  resolution rate by year, not graded).
- Market cap: SEC companyfacts `dei:EntityCommonStockSharesOutstanding` (latest value on or before the
  award date) × the awardee's close on the digest day. No current-cap lookups.
- Returns: event day t0 = digest publication day (17:00 ET, after the close). Tradeable path: **next
  session OPEN → t+1 close, t+5 close, t+20 close**, excess over SPY on the same path; alongside close
  (t0) → close (t+1/t+5/t+20) and pre-drift close(t−5) → close(t0). Marks absent if no bar within 4
  calendar days (the forward engine's rule).
- Comparison groups fixed in advance: (i) rule-passing events; (ii) modifications/options to the same
  parents; (iii) new single awards < 1% of cap; (iv) multiple-award / IDIQ / ceiling-stated awards;
  (v) all mapped awards. Slices reported but NOT used to pick a rule after the fact: agency, military
  vs civilian, award/revenue, cap band, term, sole-source language, year.
- Success criterion stated now: the rule-passing group's **next-open → t+5 close excess** is positive
  with hit rate > 50% on n ≥ 100 events across ≥ 4 calendar years, and beats group (ii) and (iii) at
  the same horizon. Anything less is "not demonstrated" and the source stays measurement-only.
- Ceiling audit: for every award with stated cumulative/ceiling language, record both the obligated
  figure and the ceiling; the ratio uses the obligated figure where both exist. Hudson Technologies
  (2026-08-05, $0.21B at 96% of cap) is checked by hand first.

**The VST finding (ruling 1e):** Vistra (VST) did not move 16% on a procurement award. The catalyst
was a **$4.2B federal LOAN from the Department of Energy's Loan Programs Office to add nuclear output**
(Bloomberg, Fri 2026-10-02 15:27 ET: "US to Offer $4 Billion Loan for Vistra to Boost Nuclear Output";
Benzinga 10-05 "Vistra Gets $4.2B Federal Loan"), amplified Monday 10-06 by Google's 20-year nuclear
deal with Constellation lifting every power name. Bars: 10-02 close 140.02 (+0.2% on 12.7M shares, the
leak landed mid-session), 10-05 144.89 (+3.5%), **10-06 open 151.47 (+4.5% gap), trading 159.55 at
14:40 ET (+10.1% on the day; +14% from Friday's close; the session high 162.69 is +16.2%).** FPDS has no
Vistra action (a loan is not a contract); the DoD digest never would. **What the design would have done
with it: nothing** — it is not a procurement award and neither feed carries it. What WOULD have caught
it: a DOE Loan Programs Office announcements source (press releases, conditional commitments and
closings; LPO publishes them) — a sixth event feed, same shape as 8-K items, and the only one of the
three event sources that would have seen this. Flagged for the ruling, not built. VST's only funnel
appearances were two 13F no-position passes on 2026-08-26.

### 2026-10-06 rulings bundle — REPORTS BEFORE SHIPPING (nothing built yet)

Five rulings landed in one session: REWORK (contract awards first, 8-K widening, FDA calendar,
demote congressional/Form 4), the design amendment (relative size, determinants, leakage,
measurement-first), AGGRESSION (deployment, floor 45, horizons, momentum adds), WEEKLY TARGET
(deployment multiplier, never standards), ADAPTIVE STANDARDS (horizon-adjusted R:R,
opportunity-cost hurdle, calibration feedback, the scoreboard constraint). Each asked for a report
before shipping. Everything below was measured live from the droplet; no code or config changed.

**A. Government contract awards — design, volume, latency, access**

- **Volume (DoD daily digest, 52 digests 2026-07-21..10-02 read from the Wayback Machine):** 19.9
  awards/digest (median 16.5). ≥$100M: **4.3/day** (max 22 on a fiscal-year-end day) — $100–250M
  1.87/day, $250–500M 0.94, $500M–1B 1.00, ≥$1B 0.50; of the ≥$100M, 176 new awards / 48
  modifications, 20 multiple-award, ~12% small-business (`*`, almost always private). Agencies
  ≥$100M: Navy 81, Army 76, Air Force 37, DLA 16, MDA 5.
- **Latency:** the digest publishes at **21:00 UTC (17:00 ET) ±5 min every business day — after
  the close.** The first tradeable print is the next open. Our session polls 13:30–20:00 UTC, so the
  design needs an evening poll (17:05 ET one-shot timer: fetch → parse → research inside caps →
  opening limit orders for 9:30, the pass told the post is ~16h old at the open) or it reads the
  digest at the 9:30 first-poll lookback and enters after the gap. Recommend the evening timer.
- **Access — the real cost:** war.gov sits behind Akamai Bot Manager. **HTTP 403 for curl/urllib
  from the droplet AND this box, browser headers or not, even robots.txt.** The RSS works (titles
  only, no body). Wayback has every digest but days late (backfill only; save-page-now returned 520).
  **The r.jina.ai reader proxy fetched today's digest in full, live** — a third-party dependency.
  Options, in order: (1) headless Chromium on the droplet (Playwright, ~300 MB install, self-
  contained), (2) r.jina.ai as fallback, (3) Wayback for history. All three feed one parser.
- **FPDS public ATOM feed (no key) is the structured second feed:** same-day for civilian agencies,
  with action type, reason-for-modification, extent competed, number of offers, signed/effective/
  completion dates, obligated vs base-and-all-options value, department — exactly the determinants.
  **But DoD is withheld 90 days**: 0 of 136 large actions signed in the last 10 days were DoD; 131 of
  200 in June. So FPDS = civilian live + DoD determinants 90 days late. USAspending inherits the lag.
  SAM.gov needs a key (none in `.env`) and carries award notices sparsely.
- **Awardee → ticker:** a curated parent map (primes, subsidiaries, known-private/foreign/nonprofit
  drops) resolved 225 of 512 awards ≥$100M (2015–2026 archive), EDGAR exact-name 8, two-word prefix
  5, 42 dropped as known non-public, **232 unresolved — nearly all JVs, small-business `*` names,
  private contractors (SRC, MTSI, Mortenson, Haskell).** The map is a human-editable config table
  like `sectors.yaml`; a `*` awardee drops at parse. Primes dominate: 171 of 218 mapped 2026 events
  were ≥$50B market cap.
- **Drift measurement (2026 live window, 218 mapped events ≥$100M on 42 tickers, excess vs SPY,
  points; t0 = digest day, announcement after that close):**

| slice | pre t-5→t0 | t0→t+1 | t0→t+5 | t0→t+20 |
|---|---|---|---|---|
| all mapped | −1.08 (hit 36%, n=78) | +0.17 (54%, n=79) | −0.22 (39%, n=71) | −4.78 (13%, n=45) |
| award / market cap 1–5% | −0.93 | **+0.88 (73%, n=15)** | +2.36 (med −0.34) | −0.97 |
| award / market cap ≥5% | −0.34 | +0.13 (64%, n=14) | −0.12 (med +0.98) | −6.38 |
| <0.2% of market cap | −0.81 | −0.01 (45%) | −1.24 | −7.44 (0%) |
| awardee market cap $5–50B | **−2.88 (17%)** | **+1.21 (85%, n=13)** | +2.01 | +0.60 |
| awardee ≥$50B | −1.18 | −0.01 (46%, n=57) | −0.79 | −5.64 |
| new award | −0.79 | +0.24 (58%) | +0.89 | −3.61 |
| modification / option | −1.47 | +0.07 (50%) | −1.74 | −7.14 (0%) |
| sole-source flagged | −2.07 (18%) | 0.00 (42%) | −0.77 | −6.06 |
| Air Force | −2.44 | **+0.99 (88%, n=16)** | −1.26 | −3.93 |
| new + single awardee + rel ≥1% | +0.19 | +0.32 (65%, n=17) | **+2.29 (med +1.47, 56%, n=16)** | −1.30 |

  Reading: the category average is the literature's ~0 (t+1 +0.17); **no positive pre-announcement
  leakage is visible — the five days before an award run −1.1 on average**, so the digest is not
  structurally late; the subtype with a pulse is **mid-cap awardee, new award, ≥1% of market cap**
  (+2.3 at five days on 16 events), and modifications to primes are noise at every horizon. The 20d
  column is the September defense tape, not the awards. **The 16% mover was not found:** last
  week's ≥$4B DoD awards were the $4.22B TRANSCOM team (FDX, t+1 +1.1%) and HII's $5.1B (t+1 +1.0%,
  +3.9% at t+2); the largest t+1 move in the mapped set was HDSN **−9.1%** (a $0.21B DLA award worth
  96% of its market cap). If the example was a civilian-agency award it is in FPDS live — name the
  ticker and it can be checked.
- **Proposed design (amended per the relative-size ruling):** source `gov_contract_awards`,
  Class 1, two fetchers behind one parser (DoD digest; FPDS civilian ≥$25M), measurement-only for
  30 days with a weekly subtype table. **Primary filter: award / market cap ≥ 1% researches
  (cap 6/day, Class 1 pool); 0.2–1% emits measurement-only; below 0.2% and all `*` small-business,
  JV and unresolved awardees drop free at the prefilter.** A $50M parser floor only. Market cap
  from Finnhub `profile2` (verified live: LMT $116.9B, LDOS $15.0B, KTOS $7.9B); trailing revenue
  from SEC companyfacts (verified: LMT FY2025 $75.05B) so award/revenue is stamped too. Stamped
  determinants: amount, award/mcap, award/revenue, awardee mcap band, new vs modification,
  multiple-award, sole-source flag + offers (FPDS gives both; the digest gives sole-source
  language only), agency and military/civilian, term in months from the completion date, feed,
  publish timestamp and age at observation. Forward report: pre-drift and post by every
  determinant from day one. Cost: $0 feed; ≤6 passes/day ≈ $1.3/day.

**B. The binding constraint on position count (last 10 sessions, 2026-09-23..10-06) — answers the
AGGRESSION report, the WEEKLY-TARGET question and the ADAPTIVE-STANDARDS replay together**

- 152 research passes, **11–20/day of the 40 cap — the budget is not binding.** 131 verdicts were
  `no_position` (86%), 122 of them at confidence ≥70. **21 long verdicts, every one from
  form4_insiders, every one in the 50–69 band:** 4 approved and bought (ADC, TPVG, DKS, BPRE),
  7 `insufficient_reward_risk`, 6 `unconfirmed_boundary` (5 reversed by the second pass, 1 upstream
  error), 4 `no_price` (SKIL, NYAX ×3 — unserved symbols). **Zero long verdicts below 50**, so the
  floor 50→45 admits nothing on this data and the [45,70) boundary band costs nothing. 8-K: 60 of
  60 passes no_position. Trump: 2–8/day, all no_position. Callers: ~0. Congressional: ~0 since the
  floor. **No concurrent-position cap exists for the judged sleeve** (only the mechanical arm's 30
  slots); the count — 2 open today, CELH and BPRE, ~4% of the sleeve — is limited by verdicts, not
  by any cap, not by sizing, not by the budget. A 1.3× deployment multiplier would have multiplied
  four 2%-band entries: **inert.** The honest answer to the weekly-target ruling's question 4 is
  that the target is unreachable until an event source produces long verdicts; the multiplier and
  the reporting lines are cheap to build and should not be reported as deployment.
- **Projected research spend under the whole bundle:** unchanged at ~$3–4/day (today $3.38, 17/40)
  plus ≤$1.3/day for the contract source; the FDA calendar would add its own cap later. The floor,
  the boundary band and the multiplier add $0 on the measured flow.
- **ADAPTIVE STANDARDS replay:** the last 30 declines (10-02..10-06) are 29 `no_position` and 1
  reversed boundary — **no R:R or floor variant changes any of them.** Over all 20 R:R rejections
  since 2026-09-02, annualized expected return on capital ((target−entry)/entry ÷ days/365, days from
  `expected_resolution_date`) runs −102% to +171%: **8 of 20 clear a 25% annualized hurdle with
  R:R ≥0.8, 7 clear 40%/0.8, 5 clear 60%/1.0** (RWT +121%, COO +159%, DMRA +162%, GME +112%, XENE
  +171%, INBX +79%, TFC +80%, BORR +80% among the clearers; the months-horizon ones — UBER +21%, GIII
  +30%, BCBP +11%, FTHY +6% — are what the flat 1.3 was wrongly treating the same as a 5-week move).
  **Proposal:** hurdle 40% annualized on expected move, floored by absolute R:R ≥ 0.8, days
  clamped into the leash bounds; **opportunity-cost scaling** `hurdle = base × (1 + 0.5 × u)`,
  `u = max(judged deployed / sleeve target, min(1, candidates-above-base in today's scored queue /
  free slots))`, computed in the orchestrator from deployment and dispatch scores only (today u≈0.07
  → the floor). **Calibration feedback:** a fenced `MEASURED RECORD` block per source × confidence
  band × horizon class — n, hit rate, mean 5d/20d excess from the forward engine — rendered only at
  n ≥ 20, framed as evidence. **Scoreboard constraint:** a topology test that the hurdle, multiplier
  and prompt builders import nothing from attribution, P&L or the target module.
- **Momentum adds:** `ThesisProgress.AHEAD` already exists in the review schema; the add is
  deterministic (intact + ahead → add up to the position's own band cap, mark above blended cost
  plus one ATR, never past hard_cap 0.10, `EntryReason.REVIEW_ADD`, same ATR/scalars). Note the
  only source producing longs today is the one the REWORK ruling demotes.
- **Demotion numbers proposed:** congressional research cap 5 → 1 (the $15,001 floor already starves
  it; the control arm's refill is untouched), Form 4 cap 5 → 2 (it is the only long-verdict source
  until the event source exists — cutting it to 0 means zero entries in the interim), 8-K stays 6
  until the widening is ruled with volume.

**Proposed shipping order after approval:** (1) contract-awards source, measurement-only, evening
timer, FPDS civilian feed, mapping table, subtype forward table; (2) CLAUDE.md standing constraints
(target never in prompts; nothing a function of P&L / target distance / elapsed time) with the
topology tests, the horizon-adjusted hurdle, the inert-today multiplier and its health/weekly
lines; (3) floor 45 + boundary [45,70) + leash floor 5 + deployment/sector caps (cheap, zero
projected spend); (4) momentum adds; (5) demotions; (6) 8-K widening and the FDA calendar with
their own volume reports. Golden replay + live round trip for each prompt-touching step.

### Are the declines selling strength? Run-up declines vs the rest, forward excess (2026-10-06, report only — nothing changed)

**Asked** on the VSTS decline 178299cfb0104e21 ("would be a pure momentum/narrative continuation
bet"). Two corrections first: that sentence is not in the audit log (no record contains "narrative
continuation"); the VSTS record's own grounds are "excerpt is XBRL cover metadata, no 5.02 content;
13.5h stale; volume 0.92x" — a content decline, not a momentum one, and the classifier below puts
it in "neither". The question stands regardless and was measured over every researched decline.

**Method (deterministic, read-only, droplet audit log + forward cache refreshed 2026-10-02):** 356
researched declines (324 `no_position`, 21 `insufficient_reward_risk`, 10 `unconfirmed_boundary`, 1
`already_held_no_add`). Each decline's thesis + priced_in_analysis (manipulation and invalidation
fields excluded — boilerplate and hypotheticals) parsed for the SIGNED facts the prose states:
"X% above/below its 200-DMA", "Y% off its 52-week high", "up/down Z%", plus markers (run-up,
already moved/played out, extended/stretched/overbought, rich valuation; momentum/narrative wording
tracked separately). **run-up** = above the 200-DMA, or within 10% of the high, or a strength marker,
or a stated gain ≥10%; **sold-off** = below the 200-DMA, or ≥20% off the high, or a stated fall ≥10%;
a conflict is settled by the 200-DMA sign. Result: run-up 81, sold-off 118, mixed 8, neither 149
(the "neither" bucket is mirror-verification failures, 13Fs, 8-K boilerplate — declines with no
price view at all). A first pass that keyed on the words "52-week high" / "200-DMA" alone tagged 212
as run-up because the prompt's market-context block puts those phrases in EVERY report — the
signed parse is the one to trust. Excess vs SPY, points; n rows / ev distinct ticker-days / tk
tickers / d observation days:

| slice | 5d | 20d | 60d |
|---|---|---|---|
| all researched declines | −2.18 (med −1.30, tw −2.65, hit 31%, n=160, 145 ev, 116 tk, 23 d) | +3.27 (med +0.38, tw −1.56, hit 53%, n=62, 53 ev, 40 tk, 13 d) | none yet |
| **run-up** | **−0.95** (med −1.23, tw −0.92, hit 35%, n=55, 48 ev, 35 tk, 19 d) | **+6.05 (med +1.84, tw +2.91, hit 59%, n=29, 25 ev, 19 tk, 10 d)** | none yet |
| **sold-off** | **−3.74** (med −1.97, tw −3.90, hit 28%, n=76, 74 ev, 69 tk, 19 d) | **−5.84 (med −4.85, tw −5.84, hit 29%, n=14, 14 ev, 14 tk, 9 d)** | none yet |
| neither | −0.20 (n=24) | +3.11 (med +2.09, tw +0.39, n=16) | — |
| run-up minus sold-off | +2.79 (SE 1.24, t +2.2) | +11.88 (SE 3.36, t +3.5) | — |
| above its 200-DMA (stated) | −0.96 (n=50, 32 tk, 19 d) | +5.42 (med +2.13, tw +3.20, hit 58%, n=26, 17 tk, 10 d) | — |
| below its 200-DMA (stated) | −4.07 (n=65, 59 tk, 16 d) | −6.87 (med −7.81, hit 30%, n=10) | — |

**The 200-DMA gradient at 5d is monotonic** (below 25%+ −6.92 n=21 → below 10–25% −3.45 n=19 → below
0–10% −2.13 n=25 → above 0–10% −1.26 n=10 → above 10–25% −1.13 n=26 → above 25%+ −0.42 n=14): over
115 rows and 16–19 observation days, the further above the 200-DMA a declined name sat, the better
it did the following week — relative to other declines. SPY over the same windows was flat (−0.3 to
+0.4), so excess ≈ raw: this is not beta.

**What carries it, and what cuts against it:**
- **Source:** congressional run-up declines 20d **+8.37 / med +3.14 / tw +4.25, hit 68%, n=25**
  (BE ×5 rows +34/+26, CRWD +23, INTC +22, AMD +20, PLTR +10 at the top; TOST −13, PRAX −19, ALKS
  −12 at the bottom) vs congressional non-run-up +0.92 / med −1.31 / tw −2.27. **Form 4 run-up
  declines run the OTHER way:** 5d −3.85 (hit 9%, n=11), 20d −8.45 (n=4; INBX, PRTS) — buying into
  strength on an insider signal looked wrong; declining it was right.
- **Who declined:** the research pass's own `no_position` run-up verdicts are the ones that went on
  to outperform (20d +7.07 / med +2.83 / tw +2.84, hit 63%, n=27). Run-up names the MODEL wanted
  (direction long, refused by the floor / reward:risk / boundary) did badly: 5d −3.10 (hit 17%,
  n=6), 20d −7.82 (n=2). The deterministic gates refusing run-up longs were right; the model's
  priced-in declines of run-up names are the question.
- **Markers:** "extended / stretched / overbought" 20d +11.13 / med +8.10 / tw +8.56, hit 70%, n=10
  (7 tickers). "Already moved / played out": 5d **−5.31, hit 19%, n=26** then 20d +1.28 — the names
  dip in the week after and recover. "Momentum/narrative" wording itself is unremarkable (20d
  +2.35 / tw −0.32).
- **Sample shape:** 20d run-up evidence is 19 tickers over 10 observation days (2026-08-27 →
  09-11), nearly all congressional, with AI/semis megacaps (AMD, CRWD, PLTR, NVDA, MSFT, AAPL) in
  the top half — one market path in which that factor ran. 60d marks for the late-August rows land
  ~2026-10-27; a second, independent observation window does not exist yet.

**Reading, stated not ruled.** Directionally the question's premise holds: the declines are not
random — the system correctly avoided the sold-off names (−3.7 / −5.8), and the names it declined
for having already run went on to beat both SPY and every other decline bucket at 20d, by median
and ticker-weighted as well as mean. At 5d even the run-up declines were slightly negative vs SPY,
so the system was not wrong on the week, only on the month. The mechanism is visible in the prose:
the priced-in frame reads "X% above the 200-DMA" as "no mean-reversion dislocation, nothing left to
capture" — a mean-reversion-only lens with no door for continuation, which is what the question
calls structural. Against calling it now: one source, one window, 19 tickers, no 60d, and Form 4
run-ups go the other way. **What would make it decidable:** (1) stamp a deterministic
`dma_distance_at_observation` (from the bars the forward engine already fetches) on every decision
record so this slice is mechanical, not prose-parsed; (2) a weekly forward line "declines by 200-DMA
band" at 5/20/60d; (3) rule after the 60d marks (~10-27) and a second window. If it holds, the
design question is a continuation door in the research frame with its own measurement tag — the
shape the options doors took — not a threshold tweak. No code or config changed.

### Citrini re-pointed to @citrini, trial clock reset — human ruling 2026-09-30

**Ruled:** `signals.yaml` citrini `handle` "@Citrini7" → **"@citrini"**; `start_date` 2026-08-25 →
**2026-09-30**, so feed billing and the fair trial begin at the fix. **Recorded as ruled: @Citrini7
(protected, 0 followers, "Citrinitas Research") was never the intended account, and the source has
had NO trial** — 100 polls from 2026-08-25 returned clean 200s with zero items because a protected
account's posts are invisible to search. **It must not be graded at 2026-10-15 and must not be
counted in the callers' 0-trades finding** (64 candidates / 8 passes / 0 trades are nolimitgains,
unusual_whales and optionshawk; citrini contributed nothing to any of the three numbers).

**Built so the report says the same:** `audit.spend.split_callers_by_trial` — a caller whose
`start_date` is later than the day the 10-15 table was requested (`FEED_SPEND_RULING_REQUESTED`
2026-09-28) is rendered on its own line, "re-wired after the ruling was requested — NO trial, NOT
graded 2026-10-15", never summed into the X-fed callers line. Deterministic from config: when
citrini's post-fix numbers accrue they appear, labelled, and stay out of the finding. Tests:
`tests/test_feed_spend.py` (+1; pins the handle and the reset date). First poll of @citrini: the
next scheduled session (fresh process each morning). Expect ~20 posts/day incl. replies, ~$3/month
of reads, most dropped by `require_instrument`.

### Citrini was never wired to Citrini; the real X bill is dollars (2026-09-30, report only — nothing changed)

**1. Citrini diagnosis: the handle is WRONG, the source has never had a trial.** Probed live from
the droplet (bodies only, never the credential):

- `signals.yaml` handle `@Citrini7` → `users/by/username` resolves to id 1677496020660305920,
  name **"Citrinitas Research"**, **protected**, 0 followers, 27 posts, created 2023-07-08, empty bio.
  A protected account's posts are invisible to `search/recent` (the production query
  `from:Citrini7 -is:retweet` → `result_count: 0`, HTTP 200) and `users/{id}/tweets` answers
  "not authorized to see the user". 100 polls (29 Aug, 71 Sep), 0 items, 0 errors — the fetcher was
  working; it was asking about a stranger.
- The real account is **@citrini** (id 1365809270034477069): "Citrini", bio "Thematic, Cross-Asset
  Investment Research", verified business, 290,933 followers, 43,998 posts, created 2021-02-27.
  `from:citrini -is:retweet` returns a full page (10 posts 09-28..09-29 with a next page); its
  09-29 bearish Truist (TFC) call was quoted across FinTwit the same day. `@CitriniResearch` is a
  protected placeholder whose bio reads "Follow Citrini Research on X @Citrini"; `@Citrini_7` is
  forbidden. Whether @Citrini7 was ever theirs cannot be read from the API; what is certain is that
  it has pointed at a protected zero-follower account since the source was wired 2026-08-25.
- **Not ruled on, by request.** The fix is one config line (`handle: "@citrini"`), a human ruling
  because it re-points a watchlist account; if made, restart the source's `start_date` so billing and
  the fair trial begin at the fix, and keep the 10-15 spend ruling from grading citrini as tried.
  Expect ~20 posts/day from the real account (replies included — `-is:retweet` does not exclude
  them), ~$3/month of reads, mostly dropped by `require_instrument`; `daily_read_warning` 200 holds.

**2. X API metered spend, reconciled (usage endpoint `GET /2/usage/tweets`, project 2089801343359741952,
cap 3,000,000 posts/month; price $0.005 per post read, $0.01 per user lookup — X pay-per-use, live since
the free tier closed 2026-02-06 and Basic was migrated 2026-06-01):**

| month | posts read (X meter) | of which production polls (run.log POLL items) | diagnostics/probes | metered $ | config "feed" budget |
|---|---|---|---|---|---|
| August (08-18..08-31) | 856 | 755 | ~100 (08-18 smoke, 08-19/20 mirror experiments) | **$4.28** | $50/mo across the four callers (prorated ~$12) |
| September (09-16..09-30; ZERO reads 09-01..09-15) | 2,041 | 1,619 | ~420 (09-16 ttox/tdp 7-day profiles 436; 09-28 connectivity; 09-30 citrini probes ~60) | **$10.21** | $50 |
| to date | 2,897 | 2,374 | ~520 | **$14.49** | $61.00 billed by the attribution |

Production reads by X source, Aug + Sep: trump_mirror_tdp 831 (**$4.16 — the dormant fallback is the
dearest line; every post it returns is billed and then dropped as commentary**), unusual_whales 673
($3.37), trump_mirror_ttox 413 ($2.07), optionshawk 274 ($1.37), nolimitgains 183 ($0.92), citrini 0.
Run-rate at full polling (09-16..09-30, 11 trading days): ~147 reads/day ≈ **$15/month for all six X
sources, ~$8/month for the four callers**. Config budgets $50/month for the callers ($25 + 10 + 10 +
5; trump_posts and both mirrors carry $0 — the config total is $50, not $75). **The metered bill is
3–4× below the budget lines and the callers' share is single-digit dollars a month.** Not verified:
the developer console's invoice (a prepaid-credit balance or minimum would show there, not on the
usage endpoint) — the human reads it before ruling; the usage counts above are the meter's own.

**Two facts that change the 10-15 framing:**
- **The X leg was dark 2026-09-01 → 09-16 13:15Z (11 trading days): the dead bearer token** of the
  09-16 diagnosis. Zero reads on the meter, zero X POLL lines in run.log, sessions started and logged
  LOOKBACK + MIRROR then polled nothing on X. The callers' "35–43 days" of feed billing cover ~20
  trading days of actual polling (9 in August, 11 in September); the attribution billed the outage.
- **The ruling is about noise and attention, not cost.** At ~$8/month metered the four callers are not
  a spend question; the question is whether 64 candidates → 8 passes → 0 trades earns its place in
  the funnel and the run log. Citrini is excluded from that question until it is pointed at Citrini.

### Two scheduling rulings for the review dates (2026-09-29) — feed spend 10-15, congressional quality 10-27

**Ruled (human, 2026-09-29):**

1. **Congressional signal-quality verdict: 2026-10-15 → 2026-10-27.** The 60-day marks for the
   August backfill bulk land ~2026-10-25 and belong in the package. The 20-day read is 852 of 960
   rows from ONE observation date (2026-08-26) — a single three-week market path — and must not
   carry a source-retirement decision on its own. The forward report's congressional band section
   and the weekly's band table now say 2026-10-27; the Form 4 / 8-K / 13D hard review stays
   2026-10-15 (unchanged by this ruling). **CLAUDE.md still reads "the 2026-10-15 review" in the
   Class 2 amount-floor bullet — a constitution edit, left for the human.**
2. **Feed spend rules SEPARATELY on 2026-10-15, on spend alone.** The X-fed callers (nolimitgains,
   unusual_whales, optionshawk, citrini) are decidable on candidates, passes and trades — not on
   forward returns they have never produced a position to measure.

**Built (this entry):** the weekly's feed-spend table (`audit/spend.py`, `orchestrator weekly`)
gains two columns and one line: **cands** (funnel candidates the source delivered at all —
the forward report's rule, first record per decision id, pre-filtered included because the feed
delivered and billed them), **next 90d $** (feed × 3 months + research at the source's observed
daily rate since its start_date — a projection of the rate, nothing more), and an **X-fed callers**
subtotal line (sources whose only platform is X and which are not a mirror). The paid-feeds line
now carries candidates, passes and the 90-day projection with its base. Tests:
`tests/test_feed_spend.py` (+1, the projection's edge cases; the pipeline test asserts the new
columns and the group line). Suite green on the droplet in a scratch clone (this box has no
Python).

**The per-source table for 2026-10-15 (droplet audit log, 2026-09-29; realised is gross; research
$ are estimates — the 09-02..09-15 window understates by ~one pass per floor-band entry; the
console bill is truth):**

| source | feed $/mo | feed to date | research $ | candidates | passes | trades | closed / won | realised $ | net $ | next 90d $ (feed + research) |
|---|---|---|---|---|---|---|---|---|---|---|
| congressional_disclosures | 30 | 43.00 | 11.28 | 3,221 | 87 | 1 | 1 / 1 | +102.06 | +47.78 | 113.61 (90.00 + 23.61) |
| unusual_whales | 25 | 29.17 | 0.37 | 34 | 3 | 0 | 0 | 0.00 | −29.54 | 75.95 (75.00 + 0.95) |
| nolimitgains | 10 | 14.33 | 0.50 | 17 | 1 | 0 | 0 | 0.00 | −14.83 | 31.05 (30.00 + 1.05) |
| optionshawk | 10 | 11.67 | 0.42 | 13 | 4 | 0 | 0 | 0.00 | −12.09 | 31.08 (30.00 + 1.08) |
| citrini | 5 | 5.83 | 0.00 | 0 | 0 | 0 | 0 | 0.00 | −5.83 | 15.00 (15.00 + 0.00) |
| form4_insiders | 0 | 0 | 32.15 | 536 | 57 | 8 | 4 / 2 | −51.26 | −83.41 | 107.17 |
| trump_posts | 0 | 0 | 23.68 | 259 | 77 | 0 | 0 | 0.00 | −23.68 | 49.56 |
| form_8k | 0 | 0 | 9.26 | 470 | 60 | 0 | 0 | 0.00 | −9.26 | 59.53 (14 days of base) |
| form_13f | 0 | 0 | 1.16 | 10 | 10 | 0 | 0 | 0.00 | −1.16 | 2.43 |
| form_13d | 0 | 0 | 0.48 | 3 | 3 | 0 | 0 | 0.00 | −0.48 | 1.60 |
| **X-fed callers** | **50** | **61.00** | **1.29** | **64** | **8** | **0** | **0** | **0.00** | **−62.29** | **153.08 (150.00 + 3.08)** |
| all sources | 80 | 104.00 | 79.30 | 4,563 | 302 | 9 | 5 / 3 | +50.80 | −132.50 | 486.98 |

Candidate → pass funnel for the callers: nolimitgains 17 → 1 (16 prefiltered: instrument-less),
unusual_whales 34 → 3 (31 prefiltered), optionshawk 13 → 4 (9 prefiltered), citrini 0 → 0 (87
polls, never an item; a direct `from:Citrini7` query returns nothing — quiet or wrong handle,
unresolved since 09-28). All 8 passes declined. Since the 09-28 read, realised moved +32.73 →
+50.80 (a Form 4 position closed as a win; Form 4 is now 4 closed, 2 won).

**Two facts the 10-15 spend ruling must carry:**

- **The callers' feed lines are BUDGET figures for the X pay-per-use meter, not invoices.**
  `signals.yaml` says so on each: reads cost ~$0.005 per post, requests with `since_id` are free,
  and $10 / $25 / $5 a month are "the conservative budget figure" the attribution bills by the
  2026-08-28 ruling. At the measured rate the callers' 64 delivered posts metered on the order of
  $0.30; the Trump mirrors' reads bill on the same meter (config carries it as the $25
  unusual_whales line). So cutting the four callers saves ~$150 of BUDGETED feed over 90 days and
  ~$3 of research, but the metered X bill barely moves while the mirrors stay — and the
  developer-console bill, not this table, is the number to read before ruling. The X meter
  itself is the Trump leg's delivery and is not on the table.
- **Zero trades is the finding, not the P&L.** 64 candidates in 35–43 days, 8 researched, 0 taken:
  the callers cannot be graded on forward returns because they have never produced a position.
  Keep-or-cut is a spend and attention decision (the 8 passes cost $1.29), and a cut source can
  be re-wired later — adding it back is a source approval like any other.

### The four defects fixed (2026-09-28, b41397b)

1. **Exit pricing:** `ExitEngine` and `MechanicalEngine` take `bids`; equity sells limit at the
   bid rounded down (mark rounded down without one); wired from `prices.bid` in bootstrap.
   A working exit no longer removes a position from `_review_queue` (only a review's own close
   verdict does); `_close_position` still refuses a second order while one works. TPVG's three
   cancelled attempts had already released their reservations; the next attempt prices at the
   bid. Tests: bid limit, no-bid fallback, review-while-pending.
2. **Unserved memo:** strikes counted once per day, `UNSERVED_STRIKES` 3 on distinct days
   blacklists, a 200 clears the strikes, legacy entries stand. INTC/BBD/RWT/SBLK purged on the
   droplet (`data/purge_memo.py`); AXIA3 kept.
3. **Overreaction timer:** `ops/vps/agentic-overreaction.{service,timer}` (weekdays 16:45 ET)
   were already in the repo, never installed. Install needs root — see the unit header. The
   missed sessions 09-04..09-28 were backfilled by hand (`overreaction --backfill`).
4. **Alerts:** `SENDGRID_API_KEY` (+ `ALERT_FROM` verified sender, `ALERT_TO`) adds an HTTPS
   transport tried before SMTP; outcomes land in `data/alerts_status.json`; health prints an
   `alerts:` line (never delivered / last failure / consecutive failures). Operator sets the key.

### Connectivity/integrity check, two verdict packages, and four open defects (2026-09-28)

**Connectivity (every credential exercised live, no values printed):** Alpaca trading + SIP
data, Anthropic Models API (all three pinned models present), Quiver (newest report 09-25), X
(449 reads left in window), Finnhub, EDGAR FTS + current feed, Robinhood refresh grant — all
PASS. **SMTP FAIL: outbound 465/587 time out and there is no IPv6 route (DigitalOcean's default
SMTP egress block). 28 alert send failures since alerts went live 09-04, zero successes ever;
the four "weekly report emailed" lines are the queue acknowledgement, not delivery.** Every
urgent alert (exits started, scanner errors) has been lost. Remedy: DO support ticket to
unblock SMTP, or an HTTPS mail API. Nothing changed.

**Sources:** all delivered items today except 13F (quiet by season, next window mid-Nov),
citrini (87 polls, never an item; a direct `from:Citrini7` query returns 0 posts/7d with no
error — quiet or wrong handle), and the overreaction screen (last record 09-03: it has NO
timer and runs by hand — the live 2026 slice is not accumulating). Truth Social has no fetcher
by design. **Timers:** five units (paper, earnings, weekly, backup, the elapsed one-shot
rh-refresh), all fired on schedule this week, exit 0. **Data:** audit 6,102 lines, credibility
1,505, forward cache refreshed 09-25 (weekly) and 09-28 (manual), session state clean, droplet
== origin. **Journal-only this week:** the SMTP failures; 354 "triggered review of BBD deferred"
warnings on 09-22 — the same-day dedupe attached each Form 4 echo as convergence and each echo
owed a review: BBD was reviewed FIVE times in two hours on day 0, all five concluding "same
filing" (spend the dedupe was meant to avoid); MSB stale quotes; 9 EDGAR 500s retried fine.

**Open defects found (none fixed — report-only run):**
1. **Exit pricing (TPVG 77e61df2):** guardrail/review sells limit at the LAST quote rounded
   down (`exits.py` ~1837; the mechanical time exit likewise). TPVG's trailing stop (HWM 5.60,
   stop 5.04) fired 09-24; three day orders at 4.89/4.88/4.84 rested unfilled on a thin $4.8
   BDC in a falling tape and were cancelled at the close. A pending exit skips the review queue,
   hence "reviewed never". Same class as the 2026-09-04 unsweep incident. Fix: sell at the bid
   rounded down (a cent under the ask without one); the bid source exists and feeds the sweep
   and baseline. The max-loss stop at 4.49 is still armed.
2. **Unserved memo poisoned:** INTC, BBD, RWT, SBLK memoised as "HTTP 400, never again" by
   the weekly at 21:01 UTC 09-25; the same request succeeds now. The Friday weekly will skip
   the forward marks of four judged names until the entries are deleted and 400 stops being
   permanent. (My manual refresh bypasses the memo, so their rows are current tonight.)
3. **Overreaction screen unscheduled** (above).
4. **This dev box has no Python** (venv points at a missing 3.12.10); suites ran on the
   droplet in a scratch clone this session. Bounce: not possible from the agentic account
   (sudo needs a password) and not needed — the paper unit is a fresh process each morning.

**BBD (3b12cf52):** opened 09-22 at 3.51, 314 sh, weeks, conf 60, five-insider $5.69M cluster;
five same-day echo reviews + one cadence hold; 09-24 review: close, `thesis_invalidated` —
3.38 below the thesis's own ~3.43 insider-price floor, the "meaningful volume" qualifier not
used to rescue it, confidence pushed ≤50; filled 3.38 same tick; realised **−40.86 (−3.7%)**.

**Built (b3b09b5):** Form 4 verdict package in the forward report (5/20/60d, row beside
ticker-weighted, caveats printed, 60d population dates: clusters first mark 2026-11-02, 20
tickers from 2026-11-16 — neither Oct 15 nor Oct 27 has a 60d Form 4 cell) and the feed-spend
table in the weekly (`audit/spend.py`). Today's read: clusters 5d −2.85 rows / −2.00
ticker-weighted (24 tickers, 25% hit) vs singles −1.57 / −1.60 (150 tickers, 34%); clusters
now WORSE than the control at 5d; the 20d cluster cell is one row (GROV +0.67; the 09-09..11
cohort's marks land Friday 10-02); singles 20d −7.21 / −7.12 on 50 tickers but 3 observation
days (one market path). Feed spend since inception: congressional $30/mo → 87 passes, 1 trade,
+102.06 realised, net +47.78 (one INTC trade carries the source); unusual_whales $25 → 3
passes, 0 trades, net −29.54; nolimitgains $10 → 1 pass, 0 trades; optionshawk $10 → 4 passes,
0 trades; citrini $5 → 0 passes; Form 4 (free) → 53 passes, 8 trades, 3 closed, −69.33;
trump_posts (free, X-metered) → 77 passes, 0 trades, $23.68 research. All sources: $104 feed +
$75.64 research = $179.64 spent, +32.73 realised, net −146.91. Note the X pay-per-use meter is
carried as the $25 line on unusual_whales by config; the mirrors' reads bill there.

### Oct-15 congressional verdict package and the overreaction core-tier check (2026-09-22)

**Built:** the forward report's congressional band section now renders 5d/20d/60d with row
means BESIDE ticker-weighted means, distinct-ticker and observation-day counts and the top-2
tickers' share of rows (`_weighted_line`), plus "all purchases" and "live flow only" lines; the
overreaction section adds a core-tier-by-year regime line. Every Friday weekly carries the
package from here.

**Congressional (repaired cache, excess vs SPY, points):**

| band | 5d rows / ticker-weighted (tickers) | 20d rows / ticker-weighted (tickers) | 60d |
|---|---|---|---|
| ≤15K | −1.23 / −1.18 (408), hit 29% | **−2.66 / −2.42 (364)**, hit 31% | not yet |
| 15–50K | −0.76 / −0.56 (67) | −0.69 / −0.75 (59), hit 46% | not yet |
| >50K | +0.02 / −0.25 (13) | +11.93 / **+2.86** (13); INTC+BE = 57% of rows; without them −0.85 / −0.53 (11) | not yet |
| all purchases | −1.16 / −1.17 (444) | −1.72 / −2.31 (395), hit 30% | not yet |
| live flow (Sep) | −1.27 / −1.04 (108) | 7 rows only | — |

Caveats the ruling must carry: (1) 852 of the 960 rows with 20d marks were observed on ONE day
(2026-08-26, the backfill drop) — the 20d congressional read is a single 3-week market path,
however many tickers it spans; the live Sep flow has 7 rows at 20d. (2) 60d marks for the
backfill bulk land ~2026-10-25 — Oct 15 rules on 5d/20d unless it waits ten days. (3) 648 sales
in the funnel are not graded here.

**Overreaction core tier — survives the repaired marks numerically, not the composition check.**
68 events, 16 distinct tickers; ticker-weighted 60d +4.56 (row +7.11), hit 67%. But: 27
covid_2020 (+16.4 rows / +20.2 ticker-weighted at 60d, 89% hit), 25 rates_2022 (+7.7 / +5.5),
15 q4_2018 (**−10.6 / −8.6**), 1 live. And the split that matters for the deferred LLM half:
market-day drops (SPY also down) +11.8 / +13.1 at 60d, 86% hit — idiosyncratic drops −4.5
ticker-weighted at 60d, 25% hit, negative at 20d too. The "core" universe is the 2026 judged
book (AMZN, BE, INTC, AAPL, AVGO, NVDA, AMD, IBP…) projected onto past windows: survivors with
beta > 1 rebounding harder than SPY after two V-shaped crashes. That is a high-beta regime
rebound in names known today to have survived, not idiosyncratic overreaction; the slice the
fundamental-vs-non-fundamental classifier would trade is the one that loses. Broad tier
(343 tickers) is flat at every horizon in every window. Stated, not ruled.

### Forward-return integrity incidents (2026-09-22) and the first longer-horizon read

Two defects surfaced while running the Form 4 cluster read; both fixed, shipped (348d5db,
e1c7847), cache repaired on the droplet.

1. **Mid-session refresh 403ed on every symbol.** Alpaca's free plan refuses a SIP bars query
   whose window reaches into the last 15 minutes. The Friday weekly runs after the close and
   always worked; a manual `priors --refresh` at 13:00 ET appended nothing (46 baseless rows).
   Fix: `AlpacaDailyBars.bars` clamps the query end with `completed_bars_end` — before today's
   bar until 16:16 New York (an intraday print must never become a mark), then now−16 min.
2. **Displaced bases/marks.** The overreaction screen's backfilled 2018/2020 events took their
   base from the first bar the fetch returned (months late: the client read only the first
   page of a multi-year history) and every horizon collapsed onto that bar — 66% of the slice
   read excess 0.00. 929 rows dropped (backup `forward_returns.jsonl.bak-2026-09-22`),
   recomputed. Fix: `MAX_MARK_GAP_DAYS = 4` (base or mark more than 4 calendar days after its
   day is ABSENT), and the bars client follows `next_page_token`. 2008 history is not served:
   those events stay absent.

**The read (2026-09-22, excess vs SPY in points; hit = share > 0; THIN = n<20):**

| slice | 5d | 20d | 60d |
|---|---|---|---|
| Form 4 clusters (all funnel rows) | −0.61, hit 50%, n=24 (~17 distinct ticker-days) | not yet (source began 09-03; first marks 09-23) | — |
| Form 4 singles control | −1.69, hit 38%, n=136 | not yet | — |
| Form 4 C-suite singles | n=1 | — | — |
| Form 4 sell clusters (bearish) | −1.29, hit 35%, n=162 | not yet | — |
| Congressional ≤15K | −1.23, 29%, n=1768 | **−2.66, 31%, n=816** (365 tickers; ticker-weighted −2.40) | not yet |
| Congressional 15–50K | −0.76, 31%, n=129 | −0.69, 46%, n=95 (59 tickers; only 3 observation days) | not yet |
| Congressional >50K | +0.02, 47%, n=51 | +11.93, 78%, n=49 — **13 tickers, INTC and BE are 28 of 49 rows**; ticker-weighted +2.86 | not yet |
| Congressional lag ≤7d / >35d | −1.81 / −1.01 | −2.04 / −2.66 | — |
| 13D | n=1 | — | — |
| Overreaction broad tier | −0.32, 48%, n=1318 | −0.14, 53%, n=1315 | +0.25, 51%, n=1302 |
| Overreaction core tier | +1.69, 54%, n=68 | +1.53, 53%, n=68 | +7.11, 63%, n=67 |
| 8-K (all) | +3.47 mean / −2.44 median, 38%, n=88 (AEMD +339 drives the mean; trimmed −0.09) | not yet | — |

Reading: the congressional pattern does NOT reverse at 20d — the ≤15K bulk deepens from −1.2
to −2.7 and the short-lag slice stays negative; the >50K band's +12 is two names (INTC, BE) in
the August backfill, not a band effect. Form 4 clusters at 5d are not positive (−0.61) but sit
1.1 points above the singles control on ~17 effective observations — inside one standard
error; the 20d cluster marks begin 2026-09-23 and reach n≈20 around 2026-10-06. The
overreaction screen is the one slice with three horizons: broad flat, core tier positive and
growing with horizon (n=67 at 60d) — the first longer-horizon signal in the book, measurement
only. 60d congressional and any Form 4 / 8-K 20d cells: not yet.

### Aggression step 3 — the baseline sleeve, SHIPPED 2026-09-21 at 55/30/15

**Ruled (2026-09-18, revised same day; weights FIXED 2026-09-21 at shipping — judged 55 /
baseline 30 / mechanical 15, because the draft's 45/40 shrank every judged position 40% against
lever 1; 55/30 keeps judged bands near current levels, 1,103 / 2,757 / 5,514 on today's NAV):**
30% of NAV in SPY, deterministic, weekly to target ±5pp, its own attribution bucket subtracted
from every alpha line, SGOV holds
the judged sleeve's undeployed cash; kill switch tripped = neither buys nor sells, frozen until
manual reset, inside NAV and drawdown. Report before shipping: the transition, and whether
25 → 15 forces a mechanical trim (human preference: freeze the 30 slices, no forced sells).

**Built:** `orchestrator/baseline.py` (`BaselineSleeve`: ISO-week check, band in NAV points
per Constraint #6, trade-to-target episodes, FIFO lots, one working order, freeze both ways),
`Sleeve.BASELINE` + gate branch (cash-secured, dust floor, own allocation ceiling 43%, alpha caps
waived; ceiling 33%), `SleeveWeights.baseline`, `BaselineSleeveLimits`, `record_baseline`,
`ExitReason.BASELINE_REBALANCE`, sweeper `liquidity_buffer()` + `extra_buffer` (the baseline's
`funding_need`) + `settle()` before the baseline runs, session `baseline_week_checked` /
`baseline_rebalancing`, `seed_account_state(baseline_open=)`, health line, stress book,
`BaselineAttribution` + `headline_alpha_line()` (judged return − judged book beta × SPY; the
beta weighting now uses JUDGED trails only — SGOV and the mechanical slices had been diluting
it), partition at every strategy filter. Tests: `tests/test_baseline.py` (15); the new weights re-pinned 56 existing asserts (judged
5% band 3,750 → 2,750, mechanical slice 833 → 500, sweep buffer 25,000 → 18,500).
Approved 2026-09-21: ±5 percentage points of NAV; the freeze skips the weekly check; judged-only
book beta; one rebalance, not staged; mechanical refill refused only until natural exits bring
the sleeve under the ceiling, never blocked permanently.

**(a) Transition on the 2026-09-21 book (NAV 100,256; cash 25,035; SGOV 47,292; mech 24,165;
judged 3,750):** target SPY 30,077. The liquidity buffer falls 25,058 → 18,541 (judged
25%×55% + mech 15%×15% + 2,500), so ~6,500 of today's cash is spendable at once; the remaining
~23,600 comes from ONE SGOV unsweep (the 2026-09-02 lot, ~235 of its 449 units). End state:
SPY 30,077 (30.0%), SGOV ~23,700 (23.6%), cash ~18,540 (18.5%), mechanical 24,165 (24.1%),
judged 3,750 (3.7%); cash-plus-SGOV falls from 72% of NAV to 42%. One rebalance, ~3 ticks (90 s) once SPY quotes, no staging — a beta
sleeve has no thesis to time, and Constraint #6 prefers the fewer trades. Runs at the first
tick after the bounce (the week has never been checked).

**(b) Mechanical 25 → 15:** NO trim is forced and none is built. The gate never touches held
positions; the 30 slices ride to their 2027-08-29+ time exits. Refill is blocked by the
allocation ceiling (15% + 3% = 18% of NAV vs 24.1% held; `sleeve_allocation_exceeded`) until
~7 exits land, then resumes at the new ~$500 slice. Breaker and ledger unaffected (value-based).
The floor ruling's "keep the control arm's refill alive" therefore matters from Aug 2027, not
now. **The flag that changed the weights:** at 45/40 the judged bands would have been 902 / 2,256 /
4,512 (were 1,504 / 3,760 / 7,519); at 55/30 they are 1,103 / 2,757 / 5,514.

**Status:** 71195d2 (built at 45/40, held) then the 55/30/15 shipping commit; pushed to origin
and vps with verified refs, droplet pulled and suite green there. Service bounce: human.

### FINAL floor ruling — $15,001 (2026-09-18); the $15K–$50K band tagged for 2026-10-15

**Ruled:** `prefilter.min_amount_max` → **15001**. Exclude the confident, measured-worst population
(≤$15K: −0.79%, 33% hit, n=1541). The $15K–$50K band's −0.67 is n=223 of August backfill — too
thin to cut the source to ~1 candidate/week, which would end the ability to measure it and starve
the mechanical control arm's refill. ~15/week keep flowing (48 of the last 16 days' 1,546
purchases: 44 in $15K–$50K, 4 above); both arms move together (funnel-identity rule 2026-08-27).

**Tagging, so the review reads live data:**
- Weekly attribution (`AttributionReport.congressional_bands`): judged congressional decisions by
  floor band — `<=15K (prefiltered since 2026-09-18)`, `15-50K (UNDER REVIEW)`, `>50K` — with
  decisions, traded, and the expectancy of the closed ones, since inception.
- Forward report: EVERY congressional purchase in the funnel, researched or capped, by the same
  three bands at 5d and 20d — the slice 2026-10-15 rules on.
- Tests: `tests/test_floor_band.py` (2); the prefilter floor tests pin 15,001 (`$1,001 – $15,000`
  skipped, `$15,001 – $50,000` researched). CLAUDE.md Class 2 bullet rewritten as final, with the
  two superseded same-day values recorded.

### Correction — congressional floor $100K → $50K (2026-09-18, same day), and what the live flow says

**Ruled:** `prefilter.min_amount_max` 100001 → **50001** (strictly-below): the "$15,001 – $50,000"
band (max 50,000) is excluded with the ≤$15K bulk; "$50,001 – $100,000" researches. Reasoning as
ruled: the confident finding is the sub-$15K bulk (−0.79, n=1541); the size effect above $50K is
thin (n=34/36, mostly August backfill) and should not drive a 99.7% cut; $50K excludes the
measured-worst population while preserving flow.

**Measured after the correction — the flow is not preserved.** The last 16 trading days
(08-28..09-18) delivered 1,546 congressional purchases to dispatch:

| band (range max) | candidates |
|---|---|
| ≤ $15,000 | 1,498 |
| $15,001 – $50,000 | 44 |
| $50,001 – $100,000 | **0** |
| $100,001 – $250,000 | **0** |
| $250,001 – $1,000,000 | 4 (2 distinct filings; 3 records researched, 1 lost to the cap) |

Nothing in the live flow sits between $50K and $250K, so the $50K floor admits the SAME four
records the $100K floor admitted: **0.25/day, ~1.2/week, both arms** (the mechanical arm's
qualification moves with it; it is at 30-position capacity, so the practical effect is slow
refill of time-exit slots). The only floor that keeps a measurable flow is one that excludes the
≤$15K bulk alone: 48 survivors in 16 days, **3.0/day, ~15/week**, of which 44 sit in the
$15K–$50K band that measured −0.67 (n=223) historically. Stated, not built — the floor is the
ruling's to set; implemented at $50K as ruled.

### Two rulings from the grounding pass — 2026-09-18 (congressional floor $100K; same-name-same-day de-dup)

**1. Congressional amount floor $15K → $100K (`signals.yaml prefilter.min_amount_max` 100001, strictly-below).**
The evidence: ≤$15K was 82% of graded candidates at −0.79% mean 5d excess (33% hit, n=1541);
$15K–$50K −0.67 (n=223); $50K–$100K −0.88 (n=34); only $100K–$250K (+0.58, n=34) and $250K–$1M
(+0.76, n=36) measured positive. The threshold is 100,001 so the "$50,001 – $100,000" band (max
exactly 100,000, measured −0.88) is excluded; "$100,001 – $250,000" researches.

**Two facts the ruling should know, measured after it was made:**
- **The live cut is ~99.7%, not ~80%.** Of the 1,546 congressional purchases that reached dispatch
  in the last 16 days, **4** topped out above $100,000 (0.25/day; all in the $250K–$1M band; 3 of
  the 4 were already researched). The positive bands' n (34/36) accrued mostly from the August
  roster backfill, not the live flow. Forward, the congressional source yields roughly one
  candidate a week. Its 5-pass cap and its class-pool share are now almost entirely headroom.
- **The mechanical arm moves with it.** Qualification is the same prefilter by the 2026-08-27 ruling
  (the funnels never diverge), so mechanical intake also falls to ~1/week. The sleeve holds 30
  positions at capacity (554 `mechanical_capacity` rejections in 16 days, none above $100K), so the
  practical change is that slices freed by 367-day time exits will refill slowly. Both flagged for
  the 2026-10-15 review; implemented as ruled, no divergence built.

**2. Same-name-same-day de-duplication (loop, before the caps).** The FIRST tradeable candidate for
a symbol on a day dispatches; every later same-day candidate on that symbol writes
`stage_rejection same_name_today` naming the first decision id, spends no pass, and attaches as
convergence: the registry already has it for the batch, and on a held name it is noted on the
position (`note_add_signal`, verdict `same_name_today`) and owes a review, which runs in the same
tick like a held add verdict's does. The ledger (`AuditLog.research_symbols_on`) is seeded from the
log at startup and rolls with the day. Keyed on the candidate's OWN instrument (structured tickers
field, then extraction), never on what research later returned; a signal naming nothing is not
de-duplicated. Consequence by design: a second same-day signal on a name opened today is no longer
an add decision — it attaches; the add path is for a later day. Origin: SBLK researched three
times on 2026-09-17 on three separate Form 4 filings. Tests: `tests/test_same_name_today.py` (4);
fixtures across the suite moved above the new floor, and same-symbol batches in the budget and cap
tests now use distinct names.

**Report (no build): Form 4 cluster sample vs the singles control.**
- Clusters: 51 candidates since the source went live 2026-09-02 (16 trading days), ~3.2/day, rising
  (8–10/day this week). 12 have 5d marks (mean −0.14, 50% hit — unmeasured at that n). A 5d mark
  needs five calendar days plus a forward refresh: with `priors --refresh` on or after 2026-09-22 the
  clusters observed through 09-15 (24) resolve → **n ≥ 20 at 5d by about 2026-09-22**, ~50 by the
  09-25 weekly report. At 20d, n ≥ 20 needs clusters observed by ~09-15 marked 20 days on → **about
  2026-10-06**, inside the 10-15 review window.
- Singles (the control): 186 candidates, 98 with 5d marks, **−1.80% mean, 43% hit** — measured
  negative, grounded. C-suite singles: 4 candidates in 16 days (0.25/day), 0 with marks; at that
  pace n ≥ 20 is ~80 trading days out, so the C-suite door cannot be graded on its own by 10-15 and
  should be judged against the singles control it was carved from.
- Flagged for 2026-10-15: if clusters are not positive at n ≥ 20 while singles stay negative, the
  cluster hypothesis fails its own test; if singles stay negative regardless, the C-suite door is
  a door into a measured-negative population.

## Standing reminders
- **The same-day option window in trading days is not yet seen live (2026-12-30).** No same-day
  ("intraday") contract check ran on its first day. At the first one, confirm in these notes that
  its `contract_check` row says `window_basis: trading_days`, then remove this line.
- **No full suite or deploy on the server 09:15-16:15 ET on trading days (human ruling
  2026-12-22, fifth; CLAUDE.md § Server Work in Trading Hours),** unless an urgent fault affects
  trading, stops or the live mirror; then only the changed files' tests, at low CPU priority, and
  the human is told why. Outside those hours read `systemctl list-timers` and the clock first, and
  keep clear of the prep, plan and report jobs.
- **Seen on the live server, owed (human ruling 2026-12-22):** the FIRST time a strategy card turns
  red on the Inbox (a check recommending "shrink" or "retire"; none can before a strategy's own 60
  sessions, about early January 2027 for the AI trader), confirm in this file that Seen works on the
  live server: the human taps Seen; the fixer's log (`/var/lib/agentic-fixer/audit.jsonl`) gains one
  row with outcome "seen"; the card stays red and leaves the red number at once; the feed's
  `~/dashboard-feed/strategy_seen.json` records it at its next run. Until this is written down, Seen
  has only run in the test suite.
- **FREEZE, its form since 2026-12-30 (human ruling):** fault fixes any time. No new tests, and
  no change to the AI trader's prompts, rules, caps, stops or sizing until the A/B verdicts,
  unless the human rules otherwise. Wording and display choices are NOT sent to the human as
  readings to approve: pick the more cautious option and note it in this file. Still ask before
  anything that touches risk caps, stops, sizing, prompts, the live mirror or root (ruling
  2026-12-22, fourth).
- **Monthly proposals list, owed Mon 2027-01-04 and monthly after (human ruling 2026-12-30):**
  ONE short ranked list, sent with the monthly review (17:15 ET in a month's first sessions).
  Build nothing on it before the human rules. The Jan 4 list must include, report only: of the
  contracts turned away for a missing delta, how many had strikes near the price and passed
  every other rule. Method and the first count (0 of 736 on 12-30): the 2026-12-30 (night)
  entry. Re-run it over every check logged by then, and say whether a same-day check has run.
- **Dashboard restart owed (2026-12-30, night):** the Inbox's two new grey rules load when the
  human restarts `trading-dashboard`. Remove this line once the human confirms it.
- **Calibration block golden replay owed (2026-10-07):** the `MEASURED RECORD` block renders only
  once a source × voted-band × horizon × direction cell reaches n ≥ 20 at 5d; until then every
  prompt is byte-identical and no replay was spent. When the health/weekly first shows a cell
  (`calibration block: N cells` at startup), run the golden replay and a live round trip BEFORE
  the next session, per CLAUDE.md § LLM Request-Path Changes.
- **Vote stability read (2026-10-07):** the weekly's vote lines (held / overturned by source and
  direction, transcript hashes on the records) are the first measure of per-source noise; at
  ~20 votes a source, read whether overturn rates differ by source and band before touching k
  or the margin.

- **LLM-path changes need a live round trip (2026-08-24 ruling, now in
  CLAUDE.md § LLM Request-Path Changes):** elision/caching/tool-config/model
  changes are not "shipped" until the exact production request shape — full
  search→report — has run against the real API.
- **Source-wiring check (2026-09-30 ruling):** when wiring ANY X source, verify the
  handle resolves to the intended account BEFORE the first poll — `users/by/username`
  from the droplet: follower count, bio, post volume, `protected: false` — and
  confirm `search/recent from:<handle>` returns posts. A protected or wrong-handle
  account returns clean 200s with zero items forever, and the fetcher cannot tell
  that from a quiet account. Origin: citrini polled a protected zero-follower
  stranger (@Citrini7) for five weeks, 100 polls, 0 items, 0 errors.
- **Verified pushes (2026-08-21 ruling):** "pushed to both hosts" means CHECKED,
  not attempted — after every push, `git rev-parse HEAD` must match
  `git ls-remote vps refs/heads/main` (and origin). The droplet checkout at
  /home/agentic/Agentic still needs its `git pull` — the bare repo alone is not
  what the service runs.

- **Research cost estimates 2026-09-02 → 2026-09-15 UNDERSTATE** by about one
  full pass per floor-band entry: the boundary confirmation's second pass was
  not folded into the decision's estimate until 8cc2e4c. Month-to-date and
  weekly lines over that window are low; the console bill is the truth.
- `PAPER_MODE=true`. Live needs two variables, both set by a human, and the agent must
  never set, suggest setting, or write code that sets either.
- The kill switch resets manually or not at all.
- Adding a signal source needs explicit human approval, per source.
- `data/` is gitignored and holds the audit trail and session state. It is not backed up
  by the repo and belongs in a backup routine.
