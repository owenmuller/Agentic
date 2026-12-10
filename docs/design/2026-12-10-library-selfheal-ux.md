# Design: trade library, self-healing and action inbox, dashboard UX pass

Status: DESIGN ONLY, 2026-12-10. Nothing here is built. Each part waits for the human's approval; the decisions needed are listed at the end of each part and gathered in section 4.

---

## 1. Trade library and active management

### 1.1 What already exists (reused, not rebuilt)

- AI trader ledger (`data-lab/ai-trader/ledger.jsonl`): every pass, idea, refusal (with its code), trigger, entry, exit and settlement. 83 entries since 2026-10-13, about 2 a session.
- Learning journal (`data/learning/journal.jsonl`): the haiku post-mortem per resolved case (cause, setup, catalyst, expected, actual, post_mortem). Code decides skill vs luck.
- Idea grades (`data/learning/idea_grades.jsonl`): every idea, including refusals, graded at its stated horizon.
- Live twins (`lab/twins.py`): each live copy beside its paper trade, in R, with the skip reason.
- R-multiples (`lab/rmultiple.py`).
- Main book: decision records, the audit trail and the exit review stream.

The library is mostly a **joined view** over these records. New writes are only the parts nothing records today:
- the pre-trade snapshot of what the model saw;
- the daily thesis check;
- the one-sentence lesson.

### 1.2 Storage: one case folder, written by its own owner

The data guard decides where each part can be written:
- each lab unit writes only its own tree;
- the learning run writes only `data/`.

A case therefore lives in more than one tree under ONE case id, and the dashboard feed assembles it. Every file is append-only JSONL. Nothing is rewritten.

| Part | Written by | Where |
|---|---|---|
| Pre-trade snapshot, thesis checks, exit facts (AI trader) | AI trader unit | `data-lab/ai-trader/library/<case>/events.jsonl` |
| Live copy, skip, fills, live R | live mirror unit | `data-lab/live-mirror/library/<case>/events.jsonl` (same case id as the paper trade) |
| Post-mortem, lesson | evening learning run | `data/learning/library/<case>.jsonl` |
| Main-book judged trades | main session (checks only) | `data/library/<case>/events.jsonl`. The pre-trade part is read from the decision record, which already holds the thesis, verdict, vote, sizing and invalidation. |
| Index | each writer appends one line at open and one at close | `library/index.jsonl` in each tree; the feed merges them |

**Case id:** the AI trader's position id, the main book's decision id, or for an idea not taken `idea-<pass>-<n>`.

**(a) Pre-trade event**, written at the entry (or at the refusal):
- regime call;
- scenario or trigger (setup, level, origin);
- intraday context line;
- catalyst and the move since it went public;
- the news the model cited (the search result titles and URLs from its own response);
- thesis, target and why, entry, stop, exit rule, horizon, invalidation;
- confidence, setup, theme and tags;
- the brief items it drew on;
- the prompt's SHA-256 and the rendered facts block (not the whole prompt; about 3-6 KB a case).

Pre-trade facts are recorded as the engine computed them, never re-derived later.

**(d) Refused and passed ideas** get the same pre-trade event, plus:
- the refusal code and the levels it would have had;
- its grade from `idea_grades.jsonl` when the evening run reaches its horizon.

No new model call.

### 1.3 (b) Daily thesis check

- **When:** once a session at 12:30 ET (after the 12:00 re-plan, with time left to act) for every position open then. Positions held overnight get a second check at 09:50 ET. Intraday positions opened after 12:30 are not checked; they close by 15:50.
- **Model:** `claude-haiku-4-5-20251001`, one forced-tool call, no search (the post-mortem writer's path).
- **Inputs, all computed by code:**
  - the thesis, the invalidation and the catalyst from the pre-trade event;
  - the headlines since entry (Alpaca news, the overnight watch's source);
  - whether the invalidation condition is met, where code can test it (a named level, a date passed, a catalyst reported);
  - the underlying against its 20- and 50-day averages and VWAP;
  - the market regime line.
- **Never shown (proposed, a decision):** the entry price, P&L, the return since entry or account value. This matches the AI trader's existing rule ("the model never sees P&L, NAV or a held position's price") and Constraint #6.
  - It also keeps the verdict about the thesis, not about the mark.
  - Cost: a price-based invalidation must be tested by code, which then states "invalidation met: yes / no / not testable".
- **Output:** verdict `intact` / `weakened` / `broken`, a one-sentence reason, and a recommended action of hold, trim or exit.
- **Effect: log-only until ruled.**
  - Each `broken` verdict writes a shadow row: the price at the next tick, which is the exit the proposed rule would have made.
  - The scorer compares it with the position's actual exit, in R.
  - After n >= 20 `broken` verdicts, the scoreboard shows "exit on broken vs as held" with a 95% interval, and the human rules on the live rule (exit at the next tick through the normal exit path).
  - `weakened` and `trim` are logged only; there is no trim path for these positions.
- **Main-book judged positions:** the same check, log-only. They already have event-triggered LLM exit reviews, which can close, so a `broken` here does NOT trigger a review until ruled. Triggering one would spend the review reserve.
- **Momentum, mechanical, baseline, sweep:** not checked. They are rules-based and learn through shadows.
- **Golden replay:** about 8 cases from real positions:
  - invalidation met → broken;
  - a catalyst passed as expected → intact;
  - an adverse headline with no thesis impact → intact or weakened;
  - the reverse of the expected catalyst → broken;
  - and others.
  Graded on the verdict.

### 1.4 (c) Post-trade

- The existing post-mortem plus outcome and R (from `rmultiple`), and for a live copy its live R (from `twins`).
- **New field `lesson`:** one sentence, saying what to repeat or avoid next time.
  - It is added to the writer's tool schema, so this is a prompt change: `learn-golden` is re-run (9/9 today) and a live round trip is needed.
  - When the code sets the cause to `luck`, the lesson is fixed to "Luck: nothing to learn from this one" by code. The user's rule: a winning trade with a wrong thesis teaches nothing.

### 1.5 Retrieval before each plan and re-plan

**Selection is done by code, not the model.** Candidates are closed or graded cases from both the AI trader and the ideas not taken, ranked:
1. same setup and same regime call (trend and risk);
2. then the same setup only;
3. then the same instrument type and direction.

Within a rank, the most recent first. The top 5 are taken, one per symbol.

**Rendered** as a fenced data block, for example:

```
SIMILAR PAST CASES (anecdotes, not a measured record; n is small)
orb, trend_down/risk_off: 6 similar cases, 4 lost (taken 4: 1 won; refused 2)
1. COST put, 2026-12-10, orb: thesis "lost its opening range before earnings" / stopped, -1.0 per unit of risk / lesson: range breaks before earnings failed in a falling market
...
```

- **Never shown:**
  - dollars, account value or P&L totals;
  - anything from the live account;
  - month-to-date figures.

  The outcomes are per-decision R and against-SPY points only. These are decision outcomes, which the learning loop's rule 6 allows.
- **The conflict (a decision):** CLAUDE.md § Standards rule 2 allows a measured record in a prompt only at n >= 20, and the playbook admits a lesson only at n >= 20 with human approval. Five anecdotes with "4 of 6 lost" are below that bar by design.
  - **My recommendation:** allow it as labelled anecdotes, because the A/B measures whether they help.
  - The alternative: render the case texts but no counts below n = 20.
- **A/B:** like the brief, the arm is drawn per SESSION DAY, not per pass (a decision).
  - The evening draft, the morning update and both re-plans share the day's arm, so a plan is never half-informed.
  - The arm is drawn at the evening draft for the session it prepares, recorded on every pass, trigger and position, and seeded by date.
  - Under the planner that is about 1 plan and 2 re-plans a day, about 1 trade a day per arm. A verdict on R needs roughly 60 sessions per arm (about 6 months at 50/50).
  - The scoreboard reports by arm what the brief A/B reported, plus mean R.
- **Golden:** `planner-golden` and `prep-golden` with the cases arm on, plus a live round trip on the production request path. This is a request-path change under the 2026-08-24 rule.

### 1.6 Weekly portfolio memo (Fridays)

- **Runs** in the Friday weekly unit. It reads the lab ledgers as files and writes `data/memo/<week>.md`.
  - Posted to #reports as one card with a link line.
  - Shown on the dashboard (a memo section on Home; the feed reads the file).
- **Inputs, computed by code:**
  - every holding across the main book's sleeves, the AI trader and the live mirror, as % of each account's NAV;
  - sector (`config/sectors.yaml`), direction, instrument, leverage factor;
  - the leverage-adjusted gross exposure (the AI trader's measure, applied to every account);
  - the top overlaps by sector and theme across accounts;
  - each position's beta to SPY over 60 sessions where it has the history;
  - the open theses and invalidations from the library.
- **Model:** the pinned `claude-sonnet-4-6`, one forced-tool call with 3 searches for "what would change our view". It writes:
  - the holdings in a paragraph;
  - how they relate;
  - total exposure in words;
  - the biggest single risk;
  - 2-3 observable things that would change the view.
- **For the human only:**
  - It is never an input to a prompt, a plan or sizing. It is fenced like the goals scorecard, with topology tests both ways.
  - It shows no P&L or dollar totals. It does not need them, and percentages of NAV say more across a $1K and a $100K account.
- **Golden:** structural, run on 3 real Fridays. Every holding is named; the exposure figures match code; no figure appears that code did not supply; no dollars.

### 1.7 Cost against the $3/day cap

Haiku: about $1/M in and $5/M out. Sonnet: $3/M in and $15/M out.

| Item | Estimate | Charged to |
|---|---|---|
| Thesis checks, AI trader (0-5 open at 12:30, a few overnight at 09:50; about 3K in, 250 out each) | about $0.005 each, under $0.04 a day | AI trader's $3 cap |
| Thesis checks, main-book judged (a handful still open) | under $0.03 a day | a new library meter, hard cap $0.25 a day |
| Retrieval block in plans (about 500 tokens × 4 passes, cases arm only) | about $0.006 a day | AI trader's $3 cap |
| Lesson field (a few dozen tokens on an existing call) | about $0 | learning spend |
| Weekly memo (sonnet, 3 searches) | about $0.15 a week | the weekly's own meter |

- The AI trader runs at about $0.81-0.93 a day under the planner. The additions bring that to about $0.90-1.00.
- **No new cap is needed:** the $3 cap stays, and the library meter's $0.25 a day covers the main-book checks.

### 1.8 Build order (on approval)

1. Case files assembled from existing records, the pre-trade event and the index (no model).
2. The `lesson` field (its golden replay and live round trip first).
3. Thesis checks, log-only, with the broken-exit shadow.
4. Retrieval A/B (goldens and live round trip first).
5. Weekly memo.

The Trades story cards (section 3) read the case files from step 1.

### 1.9 Decisions needed

1. Retrieval below n = 20: (a) allowed as labelled anecdotes with counts (recommended), or (b) case texts without counts.
2. The A/B arm drawn per session day (recommended) or per pass.
3. The thesis check never sees the entry price, P&L or the return since entry (recommended), so code tests price-based invalidations.
4. `broken → exit at the next tick`: log-only with a shadow, a live rule proposed after n >= 20 broken verdicts. Main-book `broken` triggers no review until ruled.
5. The `lesson` field added to the post-mortem writer, with luck lessons fixed by code.
6. The memo shows % of NAV only, no dollars, and is never an input.

---

## 2. Self-healing and the action inbox

### 2.1 What this reverses

The 2026-12-09 ruling made the dashboard strictly read-only:
- GET and HEAD only;
- no route writes;
- the web holds no keys and cannot write.

The inbox's buttons need POST routes and one writable directory for the web. That is a reversal of the ruling and needs the human's explicit approval. The design keeps the ruling's intent: **the web still writes nothing that executes; a separate service decides**.

### 2.2 Tier 1: the auto-fix catalog (no approval)

Every action is allowlisted by id with fixed parameters, logged to the fixer's audit log, and shown on the Digest as a grey "Fixed itself" line. None of them touches:
- orders, the brokers, limits, kill switches or halts;
- the live flag, keys or config;
- the AI trader or live mirror units, the main session (`agentic-paper`) or the ladder.

| Id | Action | Trigger | Bound | Test |
|---|---|---|---|---|
| T1-retry | Retry a failed read with backoff (1 s, 4 s, 16 s; reads only) | in-process, before a data-gap card | 3 tries; an order is never re-sent (existing rule) | a fetch failing twice then succeeding raises no card; failing 3 times raises one |
| T1-restart | Restart a failed non-trading unit ONCE: `dashboard-feed` (user unit), `trading-dashboard`, `agentic-momentum` (prep), `agentic-lab-ai-prep`, `agentic-earnings`, `agentic-ai-review`, `agentic-weekly` | the unit is in `failed` state | once per unit per day; never 09:20-16:05 ET for `agentic-lab-ai-prep` (its morning hand-off belongs to the AI trader unit); a second failure goes to Tier 2 | a fake systemctl: failed → one restart, failed again → no restart, inbox item |
| T1-recheck | Re-run a scheduled check (`check-*`) whose run FAILED, once | `~/checks/NAME-*.txt` result is a failure from an error, not from the check's own verdict | once; checks are already read-only by the data guard | a check that errored re-runs once; one that failed on its verdict does not |
| T1-resolve | Clear an alert once its cause clears | data-gap cards: the source succeeds on 2 consecutive fetches; failed-unit cards: the unit is active | never for kill-switch, loss-limit, halt or live-account cards, which only a human clears | a gap then two successes clears the Digest item; a kill-switch card never clears |

Two findings:
- **T1-retry is a code change, not a runtime action.** The fetchers each handle errors their own way today. It becomes one helper (`execution/retry.py`) adopted source by source, each with a test. Some already retry; those keep their own.
- **T1-resolve needs a new `datahealth.recovered(source)`.** Today `datahealth` only reports. The alert ledger gets a `resolved` row, and the Digest's red/grey rule reads it.

**Restart permission:** the system units run as `agentic` but restarting them needs root. The human installs ONE polkit rule letting the `fixer` user run `restart` on exactly the listed unit names and nothing else.

### 2.3 Tier 2: the investigating agent

- **Trigger:** a red Digest item that no Tier-1 action covers, or one a Tier-1 action failed to fix.
- **Runs** as a new Unix user `investigator`, with no login shell and no sudo.
  - **Code:** its own clone of `~/agentic.git` in `~investigator/work`.
  - **Data:** read-only through a group on the log, ledger and alert files it needs. It has NO access to:
    - `~agentic/Agentic/.env` (0600, owner agentic);
    - `~/.config/agentic/` (the OAuth grant, 0700);
    - any other key file.

    A test run as `investigator` proves each is refused before it goes live.
  - **Its own Anthropic API key:** a separate key in a separate workspace with a spend limit set in the console by the human. Proposed $5 a day; an investigation costs about $0.20-1.00.
  - **Network:** egress allowed only to api.anthropic.com, by an nftables owner-uid rule the human installs.
  - **Tools:** the Claude Agent SDK with Read, Grep and Glob, plus a Bash allowlist: `git` inside its clone, and `pytest` inside its clone with no network and no keys. Nothing else.
- **Output:**
  - a plain-English diagnosis and a recommended fix, written to the queue as an inbox item;
  - when the fix is code, a branch `fix/<id>` pushed to ITS OWN bare repo `~investigator/proposals.git`, never to `~/agentic.git`;
  - the full suite run on its clone, with the result attached.
- **Goldens after diff approval only.**
  - Goldens need the production API key. Running agent-written code with that key in the environment is an exfiltration path.
  - So a branch touching a prompt shows "golden replay pending" in the inbox.
  - After the human approves the DIFF, the fixer runs the goldens as `agentic` in a scratch copy, which is a non-production process under the data guard, and attaches the result.
  - Deploy is a second approval.
- **Branches never deployable from the phone:** anything touching
  - `src/risk_gate/` or `config/risk_limits.yaml`;
  - `CLAUDE.md`;
  - `src/execution/` (broker adapters);
  - `src/lab/live_mirror.py`;
  - the data guard.

  These show "review on the laptop".
- **Deploy on approval:**
  - the fixer fetches the branch from the proposals repo;
  - checks that the suite result belongs to that exact commit;
  - merges it fast-forward into `~/agentic.git` main and pulls into `~/Agentic`.
- **Deploy timing:** only 16:30-08:00 ET, never within 60 minutes of the open (the deploy rule). Approved inside market hours, it waits for the window. Units pick up the code at their next start; the fixer restarts none of the trading units.
- **Note:** the droplet has no GitHub credentials, so a phone deploy leaves GitHub behind. The laptop's next session pulls from `vps` and pushes to GitHub, and the Digest shows "GitHub behind by N" until then.

### 2.4 Action inbox on the Digest

- Each red item shows:
  - what happened;
  - the diagnosis;
  - the recommended fix: a catalog action, or a branch with its diff stat and suite result;
  - **Approve** and **Reply**.
- **Approve** writes a request. The fixer runs the catalog action, or deploys the branch inside the window.
- **Reply** writes a message the agent reads. It revises the diagnosis or the branch, and the item updates.
- **Empty:** "All clear", with the day's "Fixed itself" lines beneath it in grey.

### 2.5 High-risk buttons

The actions:
- resume the live mirror after a kill-switch trip;
- reset any kill switch;
- halt or resume any account;
- change a risk limit (per-trade risk, position cap, kill-switch level, daily loss limit).

Each one has:
- a red HIGH RISK panel: what it does, what could go wrong, the current value and the new value;
- typing the account name and a reason;
- **a second factor (proposed): a 6-digit TOTP code.** The fixer holds the TOTP secret and the web cannot read it, so a compromised web process cannot forge a high-risk action.
- execution through the same CLI and the same safety checks: `python -m lab halt|resume <name>`, `python -m orchestrator halt|resume`;
- a record of who, when and why in the fixer's audit log and the account's own ledger (the CLI already writes `kill_switch_reset`);
- an #urgent card.

`lab resume live-mirror` keeps its existing refusal while the unit runs with its kill switch tripped. The button shows that refusal; it does not work around it.

**Risk-limit changes (a decision): tighten-only from the phone.**
- From the phone, a limit may only move toward less risk: smaller per-trade risk, a lower position cap, a tighter kill switch, a lower daily loss limit.
- Loosening stays a laptop commit with a dated ruling in CLAUDE.md. Position caps and the kill switch are under "Requires Explicit Human Approval", and a ruling needs its CLAUDE.md line.
- A tightening is a dated commit by the fixer ("Ruling YYYY-MM-DD (dashboard): ..."), touching the config value and a line in `docs/dashboard-rulings.md`. The next laptop session folds that line into CLAUDE.md.
- It takes effect at the unit's next start.
- The fixer validates the new value with the same pydantic model, so margin, shorting or written options cannot be switched on. Those are not offered at all.

### 2.6 Manual only (shown, never actionable)

- **Entering or rotating keys:** the page shows the steps. Edit `~/Agentic/.env` as `agentic` over SSH (or the lab account's key names), then restart the named unit. The OAuth re-consent follows the existing runbook.
- **The real-money switch:** the page says "Manual only: set on the server by a human under Constraint #4, see your runbook" and links the existing runbook section.
  - I do not write the steps that set those variables on the page. Constraint #4 forbids the agent to write or suggest them, and that includes a page that displays them.

### 2.7 Security model

- **The web stays non-executing.** Its only new write is one directory, `/var/lib/dashboard-queue/requests/`. It is writable by `dashboard`, readable by `fixer`, and the only path added to `ReadWritePaths=`.
  - A request is a JSON file: action id, parameters, the Tailscale login, a nonce, an expiry of 5 minutes, and the CSRF-bound session.
  - It is HMAC-signed with a key held by the web. The signature only proves the request came through the web and not another local writer.
  - **The fixer re-validates everything:** the allowlist, the parameters, the identity, the nonce (not reused), the expiry, and for HIGH RISK the TOTP.
- **Authentication by Tailscale identity. Finding: the current bind is forgeable.**
  - The web binds 127.0.0.1:8050. Any local process on the droplet can connect and send a fake `Tailscale-User-Login` header.
  - **Proposed:** the web listens on a Unix socket, `/run/dashboard/web.sock`, mode 0660, group `tailscale-serve`, readable only by tailscaled and dashboard. It is served with `tailscale serve unix:/run/dashboard/web.sock`; verified 2026-12-10 that 1.106.4 supports a Unix socket target.
  - **To verify before build:** that `tailscale serve` strips a `Tailscale-User-Login` header sent by the client. The test is a forged header sent from another tailnet device.
  - Requests are allowed only when the login is exactly `owenmuller97@…` (the full login pinned in config). Requests from a tagged device carry no identity and are refused.
- **CSRF:**
  - a per-session token in every form;
  - a `SameSite=Strict`, `Secure`, `HttpOnly` cookie;
  - an `Origin` check against the exact ts.net host.
- **Confirm step on every action:** POST `/action/preview` renders what will happen, then POST `/action/confirm` with the preview's token.
- **Audit:**
  - the web logs each request;
  - the fixer logs each validation and each result to `~fixer/audit.jsonl`, append-only;
  - every high-risk action and every deploy cards #urgent.
- **Tests:**
  - the web still opens nothing for writing except the queue (the AST fence is narrowed to that one path);
  - every catalog action refuses a parameter outside its allowlist;
  - a replayed nonce is refused;
  - an expired request is refused;
  - a wrong identity is refused;
  - a missing TOTP is refused;
  - an action outside the allowlist is refused.

### 2.8 Build order (on approval)

1. T1-retry helper, `datahealth.recovered`, and alert resolution, all read-side.
2. The inbox, display only: diagnoses shown, no buttons. The Unix-socket move and the identity check.
3. The fixer service with the Tier-1 catalog. The human installs the polkit rule and the `fixer` user.
4. Approve and Reply for Tier-1 items. The queue, CSRF, the confirm step.
5. High-risk buttons with TOTP.
6. The Tier-2 agent. The human installs the `investigator` user, its key and the nftables rule.

### 2.9 Decisions needed

1. Approve reversing the read-only ruling: POST routes plus one queue directory, the web still non-executing.
2. The Unix socket plus `tailscale serve unix:` (recommended), replacing the localhost port.
3. TOTP as the second factor on high-risk actions.
4. Risk limits tighten-only from the phone; loosening stays a laptop ruling.
5. Goldens on agent-written branches only after the human approves the diff.
6. Phone deploys only 16:30-08:00 ET, and never for the protected paths listed in 2.3.
7. The investigator's daily spend cap (proposed $5) on its own key.

---

## 3. Dashboard UX pass

### 3.1 The three directions (390 px, sample data, labelled MOCKUP)

Screenshots: `C:\Users\Public\dashshots\mock-{a,b,c}-844.png` (first screen) and `-1900.png` (the full page). Sources: `mock-{a,b,c}.html` in the same folder.

- **A. Calm cards.** Light system font, white cards on a warm grey page.
  - The inbox is the first card.
  - The live account tile is full width with a sparkline; the AI trader and SPY sit side by side.
  - Then the Today timeline, rings for goals and the nearest experiments, and the latest trade as a story card.
  - Icon bottom nav with a badge on Digest.
- **B. The day as a story.** Editorial serif.
  - A one-line headline written by template.
  - KPI chips that scroll sideways (SPY is half off-screen by design).
  - "All clear" inbox.
  - A vertical timeline with the trade's story card opened inline at its event.
  - Rings under "Where we stand". Pill nav.
- **C. Dark cockpit.**
  - A red inbox banner.
  - A 2×2 grid: live account, AI trader, SPY, and a goals ring.
  - Compact Today rows with R at the right edge.
  - The latest trade, and the 3 nearest experiments. Dark icon nav.
  - The densest: the most fits on the first screen.

**Recommendation:** A for the Digest, with two borrowings:
- B's inline story card, used on the Trades tab, where the timeline is the story;
- C's palette as an automatic dark mode (`prefers-color-scheme`), not a separate design.

### 3.2 The rest of the request, as designed

- **Bottom nav on phone:** Digest, Trades, Experiments, More (Home, Report card, Plan, Returns, Momentum, Learning, Health, Guide). The desktop keeps the top nav.
- **Inbox at the top of the Digest.** "All clear" when empty. Until section 2 ships it shows the red items the Digest already computes, with no buttons.
- **Trades as story cards:**
  - thesis, plan, what happened, lesson, R, the live copy or skip reason;
  - tap for the full case file (`/trades/<case>`), read from section 1's case files;
  - before the library ships, the cards show what the ledger and journal already hold.
- **Today timeline:** the evening draft, morning update, fires, live copies and skips, exits, re-plans, expiries, from the AI trader's and mirror's ledgers.
- **Sparklines and rings:**
  - sparklines from the feed's existing daily series, as inline SVG;
  - rings for the goals and the Experiments progress;
  - colours: green good, red bad, grey neutral;
  - blue only for links and progress-in-motion, never as good or bad (a decision: the user's rule names three colours).
- **Pull-to-refresh and live updates:**
  - **Finding:** pull-to-refresh works natively in a browser tab but NOT in home-screen (standalone) mode. It needs a small JavaScript handler (under 3 KB).
  - Live updates need one new read-only GET route, `/api/digest`, returning the same figures as JSON. It is polled every 60 s in market hours (the feed itself refreshes every 5 minutes) and not at all outside them.
  - Both are progressive: with JavaScript off, the page is complete as served.
- **Fast first load:** server-rendered, CSS inlined, no framework, no web fonts (B's serif is the system's Georgia), SVG inline. Target under 50 KB for the first screen.

### 3.3 Decisions needed

1. A direction: A with B's inline story and C as auto dark (recommended), or A, B or C as drawn.
2. Blue reserved for links and progress, or grey only.
3. Approve the small JavaScript (pull-to-refresh, 60 s polling) and the `/api/digest` GET route.

---

## 4. All decisions in one list

**Library**
1. Retrieval below n = 20, as labelled anecdotes with counts.
2. The A/B arm per session day.
3. The thesis check never sees the entry price or P&L.
4. `broken → exit` log-only with a shadow, a live rule proposed at n >= 20.
5. The `lesson` field.
6. The memo shows % of NAV only and is never an input.

**Self-healing**

7. Reverse the read-only ruling (queue plus POST, web non-executing).
8. Unix-socket auth.
9. TOTP for high-risk actions.
10. Tighten-only limits from the phone.
11. Goldens after diff approval.
12. The deploy window and the protected paths.
13. The investigator's $5-a-day cap.

**UX**

14. The direction.
15. The blue accent.
16. The JavaScript and `/api/digest`.

**Suggested overall order**
1. UX shell (nav, inbox display, timeline, sparklines).
2. Library steps 1-2, which also feed the Trades cards.
3. Self-heal Tier 1.
4. Library steps 3-5.
5. Buttons and the fixer.
6. The Tier-2 agent.

The reversal of the read-only ruling comes last, because it is the largest risk.
