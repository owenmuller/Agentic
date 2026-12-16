"""Plain-English help for the dashboard (human request 2026-12-09, later):
the "?" on every section of every tab, and the Guide tab's text.

Each help text is two or three sentences: what the section is, why it
matters, and what good looks like, with any term it uses defined in it. The
Guide's glossary gives each term one sentence and a "good looks like".

Static text only: nothing here reads a ledger, a result or the feed, so no
explanation can move with the numbers it explains. For the human only:
nothing outside ``src/dashboard/`` imports it (``tests/test_dashboard.py``).
"""
from __future__ import annotations

#: section key -> 2-3 plain sentences (what it is; why it matters; what good looks like)
HELP: dict[str, str] = {
    # -- Digest --
    "digest_status": (
        "The inbox: everything that needs you, one line each, and \"All clear\" when nothing does. It lists only "
        "what you must act on (a safety switch that stopped trading or is close to it, an urgent alert, a failed "
        "program, or missing data that blocks a trade); grey notes beneath are things the rules already handle. "
        "Good looks like \"All clear\", with at most a few grey notes."),
    "digest_tiles": (
        "Where the money stands: the live account in dollars, and the paper AI trader and SPY (the S&P 500 index "
        "fund, the market) as percentage changes, each with a small line of its path since its start (the end dot "
        "is green when up since the start, red when down). Today runs from yesterday's close; since start runs from "
        "each account's first day. Good looks like the accounts ahead of SPY since their start, not on any single day."),
    "digest_today": (
        "The latest session as a timeline, each event told once: the plans, each entry with its one-line reason, "
        "what the live account copied or skipped, and each exit with its result per unit of risk (the gain or "
        "loss divided by what the trade stood to lose at its stop), green for a win and red for a loss. Good "
        "looks like losses near one unit of risk or less, and some wins "
        "of two or more."),
    "digest_tomorrow": (
        "The plan written the evening before the next session: the market call and the top setups the AI trader "
        "will wait for (a setup is a named pattern, such as a break above the opening range). Planning ahead means "
        "it trades its own levels instead of chasing the news. Good looks like a few clear setups, or none on a "
        "day with nothing worth trading."),
    "digest_report": (
        "The rings: the paper AI trader's goals met this month (green), and how far the nearest experiments are "
        "toward their decision (blue); below them the five goals in words: beat SPY, a positive average result per "
        "unit of risk, little chasing (buying after the move already happened), no broken rules, and a drawdown "
        "(fall from its peak) under 8%. A month is short and noisy, so judge the goals by the quarter. Good looks "
        "like all five met over three months."),
    "digest_chart": (
        "Growth of 100 since each account started, against SPY. SPY starts at 100 on the earliest start, and each "
        "account joins SPY's line on its own first day, so the gap between a line and SPY is how it has done "
        "against the market since it began. Good looks like lines that end above SPY's."),
    "digest_lesson": (
        "The newest thing the learning loop found this week: a lesson you approved, a new pattern in the record, or "
        "a new rule being tested in software. Lessons need at least 20 cases and your approval before they reach "
        "a decision. Good looks like a steady trickle of tested lessons, not one per week."),
    "digest_letter": (
        "A five-sentence summary of the week, built from the week's records by fixed templates (no AI writes it): "
        "what happened, what we learned, what changed, and what is next. It is sent to #reports on Friday after "
        "the close. Good looks like a week you could explain to someone else from these lines alone."),
    # -- Home --
    "home_accounts": (
        "Every account's return today, this month and since it started, each beside SPY over the same days, with "
        "its maximum drawdown (the largest fall from a peak). These are the Friday scoreboard's own numbers. Good "
        "looks like positive 'vs SPY' since start with drawdowns well inside the safety switches."),
    "home_kill": (
        "Each account's safety switches: a kill switch stops all new buying when the account falls a set share "
        "(12% for most) from its peak, and the live account also stops for the day after a 4% daily loss. The bar "
        "shows how far equity sits above the trip. Good looks like every switch clear with a long bar."),
    "home_today": (
        "Today's market call by the AI trader (trend up, down or range; risk on or off) and the triggers it has "
        "armed: price levels where it will act automatically, with no new AI call at that moment. Good looks like "
        "a call that matches the market and a few triggers that fire or expire cleanly."),
    "home_urgent": (
        "Every urgent alert and every failed alert delivery of the last 72 hours. Urgent alerts go to #urgent and "
        "mean something may need you. Good looks like an empty table."),
    "home_memo": (
        "A weekly note on what the three accounts hold, written on Friday evenings: code computes every figure as a "
        "percentage of its own account's value (no dollars, no returns), and the model writes the paragraphs from "
        "them after up to 3 web searches. It is for you only, and no trading decision ever reads it. Good looks "
        "like no surprises: you can see where the money sits and what would hurt it most."),
    # -- Report card --
    "report_goals": (
        "The goals scorecard for one window: each goal met, missed, or not judged (n/a) when there is nothing to "
        "judge. It is for you only: no AI prompt or sizing rule ever sees it, so the system cannot chase its own "
        "grades. Good looks like goals met over the rolling three months; one month is mostly noise."),
    # -- Plan --
    "plan_draft": (
        "The plan written at 18:30 ET for the next session: a review of the day, the next day's scheduled events "
        "(earnings, economic data), and if-then scenarios for a gap up, a gap down or a flat open. Good looks like "
        "scenarios tied to named events and levels, and refusals that are rare."),
    "plan_watch": (
        "The overnight check at 21:00 and 06:30 ET: it flags a scenario when its stock moved a lot after hours, "
        "reported earnings, or has news. No AI and no orders run overnight. Good looks like flags that lead the "
        "morning update to drop or adjust the scenario."),
    "plan_pass": (
        "One AI planning pass: the morning update before the open or a re-plan at 12:00 or 14:30 ET. It reads the "
        "news and prices, makes the market call and keeps, changes or adds triggers. Good looks like changes "
        "explained by news, not by triggers being re-armed after the move."),
    "plan_triggers": (
        "Every trigger of the day and what became of it: fired (a trade), expired, cancelled, skipped (the price "
        "was already too far past the level), or refused by a rule. Good looks like most outcomes clean and few "
        "refusals."),
    "plan_refusals": (
        "Triggers the rules refused when the plan was written, by reason and week, such as a contrarian trade with "
        "no reason given or a stock outside the allowed list. It shows whether the AI's habits are improving. Good "
        "looks like counts that fall week by week."),
    # -- Trades --
    "trades": (
        "Every paper AI-trader trade as a short story: why it was bought, the plan, how it ended, the lesson the "
        "post-mortem drew and the live account's copy or why it was not copied. R is the result per unit of risk: "
        "the gain or loss divided by what the trade stood to lose at its stop. Good looks like an average R above "
        "+0.2, lessons that name a setup or timing, and live copies close to their paper twins."),
    "trades_ideas": (
        "Ideas the AI trader proposed but did not trade: refused by a rule, or placed and never filled. Each is "
        "graded at its own stated horizon against SPY, as if it had been taken without its stop or target. Good "
        "looks like refused ideas that mostly lag SPY, which means the rules that refused them are earning their "
        "keep."),
    "trades_main": (
        "The main book's judged trades that have closed and been reviewed: the thesis, how it did against SPY over "
        "its life, and the post-mortem's verdict and lesson. Good looks like wins that were right for the right "
        "reason, not by luck."),
    "case_summary": (
        "One decision's case file: every record kept about it, in the order it was written, and never changed "
        "afterwards. Good looks like a case you can follow from the idea to the lesson without opening a log."),
    "case_before": (
        "What the AI trader had when it acted, as recorded at the time: the thesis, the plan's stop and target, "
        "the market call, the intraday context and the news clock. Nothing here is filled in later. Good looks "
        "like a thesis with a named reason and a plan whose target is at least twice its stop."),
    "case_news": (
        "The web search results the AI's pass read before this idea, with the ones its own text cited marked "
        "'cited'; recorded from 2026-12-15 (earlier passes kept only a fingerprint of their searches). Good looks "
        "like cited sources that are recent and actually about the thesis's catalyst."),
    "case_fills": (
        "Each order that filled, with its price and quantity. Good looks like fills close to the plan's entry and "
        "exit levels."),
    "case_thesis": (
        "Once a session a small model re-reads the trade's thesis against today's price levels and headlines, never "
        "told the entry price or the profit, and calls it intact, weakened or broken. Nothing is sold on it yet: a "
        "broken verdict records the exit a rule would make. Good looks like verdicts that match what later happened "
        "to the thesis, whatever the trade's result."),
    "case_exit": (
        "How the paper trade ended and its result per unit of risk (R: the gain or loss divided by what it stood "
        "to lose at its stop). A stop hit where planned ends near -1R. Good looks like small losses and some wins "
        "of +2R or more."),
    "case_live": (
        "The live account's copy of this trade and its own result per unit of risk, or why it was not copied. "
        "Good looks like a live result close to the paper one."),
    "case_grade": (
        "The idea graded at its own stated horizon: its return and SPY's over the same sessions, and the "
        "difference in points. Good looks like taken ideas that beat SPY and refused ones that lag it."),
    "case_review": (
        "The post-mortem written once the outcome was known, with a one-sentence lesson to act on next time. "
        "Code decides whether the market or the decision decided the result, and luck teaches nothing. Good "
        "looks like right for the right reason, and lessons that name a setup or timing."),
    "case_raw": (
        "Every part of the case file exactly as written, for checking a figure. Good looks like nothing missing."),
    # -- Returns --
    "returns_equity": (
        "Each account's return since its first day in the range, against SPY, QQQ (the Nasdaq-100 fund) and SPMO "
        "(a momentum fund), all from the same close. Good looks like a line above SPY's over months, not days."),
    "returns_drawdowns": (
        "How far each account sat below its own previous peak, day by day. Drawdown is what it feels like to hold "
        "the strategy. Good looks like shallow dips that recover, well above the 12% kill switch."),
    "returns_r": (
        "How many closed trades ended at each result per unit of risk (R), paper and live. A trade stopped out "
        "where planned ends near -1R; a target hit at twice the risk ends near +2R. Good looks like few trades "
        "below -1R and a right-hand tail that pays for the losses."),
    # -- Momentum --
    "momentum_books": (
        "The live momentum sleeve (v1.1: the 15 strongest large US stocks by its score, re-ranked each month) "
        "against SPMO, SPY and its shadows: software copies with one rule changed each. Good looks like v1.1 "
        "ahead of SPMO over a year, and no shadow far ahead of it."),
    "momentum_since": (
        "v1.1 as traded, v1.1 as modelled at closing prices, and SPMO since the sleeve began on 2026-10-15. The "
        "gap between traded and modelled is the cost of real fills. Good looks like the two v1.1 lines close "
        "together and above SPMO."),
    "momentum_holdings": (
        "The stocks the sleeve holds now, from its own fills, with cost, value and weight. Up to 15 names at "
        "about equal weight. Good looks like weights near equal and no name far above its share."),
    "momentum_plan": (
        "This month's ranking and orders: the target names and weights, the names sold and why, and the names the "
        "AI vetoed (for a pending takeover, a meme spike or an accounting issue). Good looks like a plan executed "
        "in full on its rebalance day, with each veto explained."),
    # -- Learning --
    "learning_scorecard": (
        "How well the AI trader judges, in four measures: calibration (do higher-confidence ideas do better), "
        "process (right for the right reason, not luck), selection (do the ideas it takes beat the ones it "
        "passes on) and timing (how much of the move had already happened at entry). Good looks like each one "
        "improving by the month."),
    "learning_flagged": (
        "Patterns in the record that pass the statistics bar: at least 20 cases, and a difference from SPY too "
        "large to be chance even after counting how many patterns were tested. Good looks like a short list that "
        "makes sense to a trader."),
    "learning_hypotheses": (
        "Rules the learning loop proposed from flagged patterns, each tracked as a shadow (a software-only copy "
        "that follows the rule) on cases after the proposal. 'Eligible' means it is ahead at 20 cases with the "
        "interval clear of zero, so you may promote it. Good looks like shadows that stay ahead on new data."),
    "learning_playbook": (
        "Lessons you approved, each with its evidence. AI-trader lessons appear in its reference brief; a lesson "
        "that would loosen a rule is a proposal for your ruling instead. Good looks like few lessons, each still "
        "ahead when re-checked each month."),
    "learning_mining": (
        "The full tally behind the flagged patterns: every tag and pair of tags with its case count and its "
        "average against SPY. It is the raw material, not a finding. Good looks like large counts in the cells "
        "that matter."),
    "learning_reviews": (
        "The monthly deep review of the AI trader: computed facts, the AI's diagnosis, and up to five ranked "
        "proposals, each with a test. Nothing applies until you rule. Good looks like proposals that cite the "
        "facts and can be tested in software first."),
    # -- Health --
    "health_errors": (
        "Parts of the dashboard's data that failed to compute on the last run, each also sent as a yellow card. "
        "Good looks like this box absent."),
    "health_units": (
        "Every program and timer on the server: its state, its last result and its next run. A failed unit stops "
        "its part of the system until it is fixed. Good looks like every result 'success' and every next run in "
        "the future."),
    "health_alerts": (
        "Every alert card of the last 14 days, from every program, with whether it was delivered. Filter by "
        "channel: urgent, reports, data gaps or failed deliveries. Good looks like no failed deliveries and few "
        "urgent cards."),
    "health_gaps": (
        "Alerts for missing or failed data, such as a price or a filing that did not arrive. The rules raise one "
        "whenever data is expected and absent, so nothing fails silently. Good looks like a few a week, each "
        "explained."),
    "health_selfheal": (
        "What the system fixed on its own: a data source that came back after a gap, a failed background program "
        "restarted once, a scheduled check that errored and was run once more. It never touches trading, orders, "
        "limits, kill switches or keys. Good looks like few rows, each 'fixed'; 'failed again' needs you."),
    # -- Experiments --
    "experiment": (
        "One open question with its start date, what is measured, the rule that decides it and how close the "
        "decision is. The bar fills toward the decision point (sessions, trades, cases or a date). Good looks like "
        "the bar filling on schedule and the decision made when it is full."),
    "experiments_closed": (
        "Experiments that have ended, with their verdicts. A failed experiment is a result too: it is why the "
        "system no longer does that. Good looks like each verdict short, dated and acted on."),
    # -- Guide --
    "guide_experiments": (
        "The three questions this whole system is asking. Every account and report exists to answer one of them. "
        "Good looks like knowing which question a number answers before reading it."),
    "controls_accounts": (
        "Halt stops an account opening anything; resume clears a halt or a tripped kill switch (a trip also "
        "re-bases the high-water mark; lifting a halt alone keeps it). Both are high risk: each asks for the account name, a reason and a code from your "
        "authenticator, and runs the same command you would type on the server. Good looks like every account "
        "clear, and this page rarely used."),
    "controls_units": (
        "The background programs the fixer may restart, and their state. It restarts a failed one once a day by "
        "itself; after that a restart waits for your approval here. Good looks like every program active or "
        "inactive with a clean result, and nothing to approve."),
    "controls_limits": (
        "The risk limits the phone may lower: risk per trade, position caps, kill switches and the daily loss "
        "limit. Each change is a dated commit that takes effect when the program next starts; raising a limit "
        "again is a laptop ruling. Good looks like rarely needing it, and every change written down."),
    "action_tighten": (
        "The first step of lowering a limit: its value now and the new one you want, in percent. The next page "
        "shows what it changes and asks for the account name, a reason and a code. Good looks like a value below "
        "today's and not past the floor shown."),
    "actions_log": (
        "Every request a button sent, and what the fixer decided: taken, or refused with the reason. A refused "
        "high-risk request also turns the Digest red, because it may not have been you. Good looks like only "
        "requests you remember sending."),
    "actions_request": (
        "One request's whole trail: queued, the fixer's decision, and for a high-risk action the command's own "
        "output. A command can still refuse after the fixer accepts it, for example a resume while the account's "
        "program is running. Good looks like a green decision followed by the command's own confirmation."),
    "action_investigate": (
        "Asks the investigator about this one item: a separate program with its own Claude key, capped at $5 a "
        "day, that can only read logs, the system journal and the code. Its diagnosis appears under the item on "
        "the Digest, and it cannot change a file, run a program, trade or reach anything but the Claude API. Good "
        "looks like a diagnosis you can check against the evidence it quotes."),
    "action_dismiss": (
        "Clears this one item from the red list, and nothing else: no program, order, limit or account is "
        "touched. The same problem on another day shows red again, and a safety stop cannot be dismissed. Good "
        "looks like a red list that holds only what needs you."),
    "trades_list": (
        "The AI trader's trades, newest first, each with its result in dollars or Open while it is held. The "
        "chips narrow the list: winners, losers, the ones the live account copied. Good looks like winners that "
        "are bigger than the losers, not just more of them."),
    "trades_ideas": (
        "Ideas the AI proposed that the rules or the market kept it from buying, each scored when its time was up "
        "against the S&P 500. A minus means not buying was right. Good looks like mostly minuses: the rules "
        "turning down ideas that would have lagged the market."),
    "trades_main": (
        "The main book's trades that the AI judged before the judged sources were paused, each scored against "
        "the S&P 500 over its life with the lesson drawn from it. Good looks like reasoning that held up, "
        "whatever the result."),
    "trade_why": (
        "Why the AI bought or proposed it, in plain words; the AI's own words are under Details. The kind of setup comes "
        "from a fixed list, and the confidence is the AI's own, out of 100. Good looks like a reason you could "
        "check against what happened next."),
    "trade_plan": (
        "The plan at entry: what was bought, where it would be sold if wrong, and where it would take profit. "
        "The odds are the profit hoped for against the loss risked. Good looks like at least $2 to make for each "
        "$1 risked."),
    "trade_happened": (
        "When it was bought and how it ended, in Pacific time, and the latest daily check of whether its reason "
        "still held. Good looks like trades that end at their plan, not by drifting past it."),
    "trade_lesson": (
        "The lesson the AI drew once the trade was over, and whether it was right for the right reason or by "
        "luck. A lucky win teaches nothing. Good looks like right for the right reason, win or lose."),
    "trade_live": (
        "What the live account did with this trade: copied it, bought the stock instead of the option, or "
        "skipped it and why. Good looks like copies that track the paper trade closely."),
    "idea_why_not": (
        "The rule or the market reason that kept the AI from buying this idea. Refusals are the rules working, "
        "not faults. Good looks like refusals that turn down ideas which go on to lag the market."),
    "idea_outcome": (
        "How the idea would have done if bought, from the price when it was proposed to the end of its stated "
        "time, against the S&P 500. Good looks like an idea that lagged, so not buying it was right."),
    "trade_none": (
        "This trade or idea could not be found: the link may be old or mistyped. Good looks like choosing one "
        "from the Trades list."),
    "action_reply": (
        "Sends the investigator a message about its report: a correction, a question, or something it could not "
        "see. It reads its report again with your message and writes a new one, and nothing else changes. Good "
        "looks like a revised diagnosis that takes your point into account."),
    "investigation_report": (
        "The investigator's diagnosis of one red item: what happened, the likely cause, how sure it is, and what "
        "it recommends. It only reads, so a restart is still your button and a code change is reviewed on the "
        "laptop; its text comes from logs that can hold outside content, so it is shown, never acted on. Good "
        "looks like a cause you can confirm from the evidence below."),
    "investigation_fix": (
        "When the diagnosis is a code bug, the investigator writes the fix and a test as a branch in its own "
        "repository, and the full test suite then runs on exactly that change, with no network and no keys, "
        "between 16:30 and 08:00 ET. Nothing is installed until you read the change here and press Install with your "
        "code; a fix that touches the risk gate, the brokers, a prompt or the server's own setup is the laptop's. "
        "Good looks like a small change, a test that covers it, and the tests passed."),
    "investigation_evidence": (
        "The lines the investigator quoted from logs, the journal or the code to support its diagnosis, with where "
        "each came from, secret-shaped text (webhook tokens, keys) blanked before the model saw it. Good looks "
        "like evidence that shows the cause, not just the symptom."),
    "investigation_list": (
        "Every diagnosis the investigator wrote in the last 14 days, newest first, with what each cost. It looks "
        "by itself at failed programs, data gaps and fault cards red for 20 minutes (at most 6 a day), and at "
        "anything you ask about. Good looks like few rows, each one a real problem it explained."),
    "action_restart": (
        "Restarts one background program that has failed, through the fixer, which may restart only the programs "
        "on its list and never a trading program. Nothing else changes. Good looks like the program running "
        "again a minute later on the Health tab."),
    "action_high_risk": (
        "This changes whether an account may trade, one of its limits, or the code the programs run. The fixer "
        "checks the name you type, your reason and the 6-digit code from your authenticator before the server "
        "runs the same command a human would type; an urgent card reports the result. Good looks like a "
        "deliberate press, with a reason you would be happy to read later."),
    "action_refused": (
        "The request was not queued, so nothing happened. The reason says what to fix, usually opening the action "
        "again because its form expired after 5 minutes. Good looks like no refusals you did not cause yourself."),
    "whoami": (
        "The Tailscale identity this request carried, exactly as the dashboard received it, and whether it is "
        "the owner pinned on the server. The buttons will act only for that owner, through Tailscale. Good looks "
        "like one login, yours, reached through the Unix socket."),
    "whoami_test": (
        "Tailscale adds your login to every request, and it must remove any login header your device sent "
        "itself, or anyone on the tailnet could claim to be you. This page shows every value that arrived. Good "
        "looks like a request carrying a made-up login still showing only yours."),
    "more": (
        "Every tab the phone's bottom bar does not carry, each with the question it answers. The bottom bar keeps "
        "the three you need most: the Digest, the trades and the experiments. Good looks like finding any figure "
        "in two taps."),
    "guide_tabs": (
        "What each tab of the dashboard is for, in one line. Good looks like finding any number in one tap."),
    "guide_glossary": (
        "The terms the dashboard uses, each in one sentence with what a good reading looks like. Good looks like "
        "never needing a term explained twice."),
    # -- Today (the overhaul, stage 1): plain words only, no codes or abbreviations --
    "today_highlights": (
        "The day in a few sentences: how the market moved, what was bought or why nothing was, what was sold "
        "and how it ended, and what is still held. A green dot is a gain and a red dot a loss; grey is just news. "
        "Good looks like small losses, some bigger wins, and no trades on days when nothing sets up."),
    "today_goals": (
        "The five goals this month, as rings: a full green ring is met, a short red ring is missed. Tap them for "
        "the details on the Progress tab. Good looks like more rings green each month, judged over three months."),
    "today_safety": (
        "Safety stops pause new buying when the account falls too far, so a bad run cannot keep going; selling "
        "still works, and only you can turn one back on. The bar shows how much room is left before one trips. "
        "Good looks like a long bar that never runs out."),
    "today_accounts": (
        "Every account on one screen: its value, today's change and its path over the past month. The main book is "
        "updated after each close. Good looks like the accounts ahead of the S&P 500 over months, not on any one day."),
    "inbox_cards": (
        "Each card is one thing that needs you: what happened, what we recommend, and its buttons. Dismiss clears "
        "it for the day; Investigate asks the investigator, whose answer appears on the card. Good looks like an "
        "empty Inbox most days."),
    "progress_goals": (
        "The five goals for this month, each in words, with last month's figure below it and an arrow saying whether "
        "it got better or worse. A green ring is met and a red one missed. Good looks like more of them green each "
        "month, judged over three months rather than one."),
    "progress_highlights": (
        "The few changes from last month worth knowing: buying late, beating the market, the average trade and how "
        "often the AI's reasoning held up in its own reviews. Green arrows are better and red worse. Good looks like "
        "more green than red, month after month."),
    "progress_experiments": (
        "Each running test as a plain question, with a bar showing how close it is to an answer and when you will "
        "be asked to decide. Nothing changes until you decide. Good looks like each one reaching a clear answer."),
    "today_since": (
        "How far each account is up or down since it started, and how that compares with simply holding the S&P "
        "500 over the same days. Good looks like being ahead of the S&P 500, with the gap growing."),
}

#: the Guide tab, part (a): the three experiments
EXPERIMENTS = (
    ("AI trader (paper): can AI planning beat the market?",
     "A paper account of about $100,000 where an AI plans each session the evening before, arms price triggers, "
     "and trades stocks, funds and options within fixed rules: 2% of the account at risk a trade, a stop on every "
     "trade, at most five positions, and a 12% kill switch. It is graded against SPY and per unit of risk.",
     "Report card, Plan, Trades and Learning."),
    ("Momentum sleeve: can rules beat SPMO?",
     "Part of the main paper book holds the 15 strongest large US stocks by a fixed score, re-ranked monthly. No "
     "AI decides the trades (an AI may only veto a name for a specific reason). The binding test is SPMO, a "
     "momentum fund anyone can buy: if the sleeve trails it after 12 months, replacing it with SPMO is considered.",
     "Momentum and Returns."),
    ("Live mirror: does it work with real money?",
     "A small live Robinhood account (about $1,000) copies the paper AI trader's trades at its own size, with the "
     "same risk rules, cash only. It tests fills, fees, skipped trades and the plumbing with real money, trade by "
     "trade against the same paper trades.",
     "Digest, Trades and Home."),
)

#: the Guide tab, part (b): what each tab answers
TABS = (
    ("Today", "How are the accounts doing, and how did today go? The 30-second read."),
    ("Inbox", "Does anything need me? What happened, and what to do about it."),
    ("Digest", "The old landing page: the day as a timeline, tomorrow's plan, one chart and the Friday letter."),
    ("Guide", "What does all this mean? The three experiments, what each tab answers, and every term defined."),
    ("Experiments", "What are we testing, how close is each decision, and what has already been decided?"),
    ("Home", "How is every account doing against SPY, and how close is each safety switch?"),
    ("Report card", "Is the AI trader meeting its five goals this month and over three months?"),
    ("Plan", "What did the AI plan for each session, and what happened to each trigger?"),
    ("Trades", "Every trade, its reasoning, its result, and what the live account did with it."),
    ("Returns", "How have the accounts grown and fallen over time, and how are trade results spread?"),
    ("Momentum", "How is the momentum sleeve doing against SPMO and its own variants, and what does it hold?"),
    ("Learning", "What has the system learned from its own record, and what is being tested?"),
    ("Health", "Are all the programs running, and did every alert arrive?"),
    ("Controls", "Halt or resume an account, restart a failed program, or tighten a risk limit: each checked "
                 "before it runs."),
    ("Actions", "Everything asked from this dashboard: what the fixer decided and what the command did."),
    ("Investigations", "What the investigator found behind a red item, and any fix it proposed with its tests."),
)

#: the Guide tab, part (c): the glossary (term, one sentence, good looks like)
GLOSSARY = (
    ("R (result per unit of risk)",
     "A trade's gain or loss divided by the amount it stood to lose at its stop when it was entered, so a trade "
     "stopped out as planned is about -1R and one that made twice its risk is +2R.",
     "An average above +0.2R over many trades, and few losses worse than -1R."),
    ("vs SPY",
     "The return minus SPY's return over the same days; SPY is the fund that tracks the S&P 500, the cost-free "
     "alternative of simply holding the market.",
     "Positive over months: the account earned more than holding the market would have."),
    ("Drawdown",
     "How far an account sits below its own highest value so far, as a percentage.",
     "Shallow and short: under 8% for the AI trader, with recoveries in weeks."),
    ("Kill switch",
     "A rule that stops all new buying when an account falls a set share from its peak (12% for most accounts); "
     "selling to reduce risk still works, and only you can reset it.",
     "Never tripped, with the account well above its trip level."),
    ("Regime",
     "The AI trader's call on the market each session: trend up, trend down or range, and risk on or risk off, "
     "from SPY's averages, the VIX (the market's fear gauge) and breadth.",
     "Calls that match what the market then did, and trades that follow them."),
    ("Trigger",
     "A price condition the AI trader sets in its plan, such as 'buy if the stock closes a minute above its "
     "opening range', which the engine then acts on automatically with no new AI call.",
     "Most triggers fire or expire cleanly; few are refused or missed."),
    ("Setup",
     "The named pattern a trade is based on, from a fixed list (for example an opening-range breakout, a "
     "pullback to an average, a failed breakout, positioning before a scheduled event).",
     "Each setup positive per unit of risk after 20 trades; a losing setup is flagged for retirement."),
    ("Contrarian",
     "A trade against the AI's own market call, such as a buy when it called the trend down; allowed only when "
     "tagged and explained.",
     "Rare, each with a stated reason, and graded as its own group."),
    ("Chasing",
     "Buying after the move has already happened: measured as how far the price had moved since the prior close, "
     "in units of the stock's normal daily range (ATR, the average true range of 14 days).",
     "Under 10% of entries more than one normal day's range after the move."),
    ("Shadow",
     "A software-only copy of a strategy with one rule changed, run on live prices with no orders, so a change "
     "can be tested before it touches money.",
     "A shadow replaces the live rule only after it stays ahead on new data, and only with your approval."),
    ("Proxy / stand-in",
     "What the live account buys when the paper trade's option is too expensive for it: the stock for a call "
     "(a proxy), or a 1x inverse index fund for an index put (a stand-in, such as SH for a SPY put).",
     "Results per unit of risk close to the paper option they replace."),
    ("Calibration",
     "Whether the AI's higher-confidence ideas actually do better than its lower-confidence ones.",
     "Hit rate and gain against SPY rising with each confidence band."),
    ("Process",
     "The share of closed trades judged right for the right reason (the thesis played out), rather than lucky "
     "(the market carried it).",
     "A rising share; a win with the wrong reason teaches nothing."),
    ("Selection",
     "Whether the ideas the AI trader takes beat the ideas it proposes but passes on or that the rules refuse.",
     "Taken ideas ahead of untaken ones, with the 95% interval above zero."),
    ("Timing",
     "How much of a move had already happened when a trade was entered, since the prior close and since the "
     "news became public.",
     "A small median: entries before the move, not after it."),
    ("Modified Dietz",
     "A way to measure return when money is deposited or withdrawn, so a deposit is never counted as profit; the "
     "live account's daily returns are chained with it into one time-weighted return.",
     "A return that moves only with trading results, never with deposits."),
)
