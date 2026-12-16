"""Controls and Guide in plain words (DASHBOARD OVERHAUL, stage 6, human
ruling 2026-12-16).

Controls: every action keeps its command word (halt, resume, tighten,
restart), shown as a key (``<kbd>``) exactly as the system names it, and
beside it in plain English what it does, what could go wrong and when you
would use it. A high-risk action still opens its preview first, where you
type the account's name (also shown as a key), a reason and your code;
nothing here changes what the web, the fixer or the commands accept.

Guide: the three experiments, what each page answers and the glossary, each
term under its plain name, with the name the detailed pages use behind
"Details".

The plain-words check skips ``<kbd>`` (``plain.visible_text``); a test
holds every key on these pages to the command words and account names.
"""
from __future__ import annotations

from datetime import datetime
from typing import Optional

from dashboard import actions, explain, more, shell, views
from dashboard import digest as dg

#: an account as people say it
ACCOUNT_NAMES = {
    "main": "Main paper account",
    "ai-trader": "AI trader (paper)",
    "live-mirror": "Live account (Robinhood, real money)",
    "ladder": "Leverage ladder (paper)",
}
#: (action, account) -> (what it does, what could go wrong, when you'd use it)
ACTION_WORDS = {
    ("halt", "main"): (
        "Stops the main paper account opening anything new and cancels every order it has waiting at the broker. "
        "Selling to reduce risk is still allowed.",
        "Waiting sells are cancelled too, so the monthly momentum rebalance or a planned exit waits until the next "
        "session places it again.",
        "Something is clearly wrong with the main account's trading and you want it to stop buying now."),
    ("resume", "main"): (
        "Lets the main paper account buy again and resets its safety stop, measured from today's value.",
        "It is refused while a trading session is running. After it, the 12% line is measured from today's value, "
        "not the old peak.",
        "After you have found and fixed whatever made you pause it, or after its safety stop was reached and you "
        "know why."),
    ("halt", "ai-trader"): (
        "The AI trader buys nothing new from its next check, a few seconds later. What it holds keeps its planned "
        "exits.",
        "Planned setups are not bought while it is paused, and the live account, which copies it, gets nothing new "
        "either.",
        "The AI trader is doing something you don't trust, or a data problem makes its trades unreliable."),
    ("resume", "ai-trader"): (
        "Lets the AI trader buy again. If its safety stop was reached, the 12% line is measured again from its value "
        "now; if you only paused it, the old peak stays.",
        "It is refused while the AI trader's program is running; try again after the trading day ends.",
        "Once you know what went wrong and it is fixed."),
    ("halt", "live-mirror"): (
        "The live account (real money) copies no new trades. Its exits keep running, so what it holds still closes "
        "by plan.",
        "Trades the paper AI trader makes while it is paused are never copied later.",
        "Anything looks wrong with real-money orders, fills or the balance."),
    ("resume", "live-mirror"): (
        "Lets the live account copy new trades again.",
        "If its safety stop was reached, it is refused while its program is running; try again after the trading "
        "day ends.",
        "Once the real-money problem is understood and fixed."),
    ("halt", "ladder"): (
        "The leverage ladder, the yardstick the other paper accounts are measured against, neither buys nor sells "
        "until you resume it.",
        "It drifts from its set mix while paused, so it reads slightly off as a yardstick.",
        "Rarely: only if its own orders are going wrong. It has no safety stop by design."),
    ("resume", "ladder"): (
        "Lets the ladder trade again at its usual times.",
        "It is refused while its program is running; try again after the trading day ends.",
        "Once whatever made you pause it is fixed."),
}
#: a program the fixer may restart, as people say it: (name, what it does)
PROGRAMS = {
    "trading-dashboard.service": ("This website", "Shows these pages. It holds no keys and places no orders."),
    "agentic-momentum.service": (
        "Momentum and learning prep",
        "Builds the momentum rules' monthly plan and daily figures, and runs the evening learning review."),
    "agentic-lab-ai-prep.service": (
        "The AI trader's evening plan",
        "Writes the draft plan for the next session in the evening and checks the news overnight."),
    "agentic-earnings.service": (
        "Earnings observer", "Records company earnings results after the close for a practice test. No orders."),
    "agentic-ai-review.service": (
        "Monthly AI trader review", "Writes the AI trader's review in the first days of each month."),
    "agentic-weekly.service": ("Friday reports", "Sends the weekly reports after Friday's close."),
}
RESTART_WORDS = (
    "Starts the program again, once.",
    "If the fault is in the program itself it stops again, and the Inbox says so. Restarting never touches orders.",
    "It shows as stopped with a fault and the Inbox has no better advice.")
#: a risk limit as people say it: (name, what it does)
LIMIT_WORDS = {
    "ai-trader.risk_per_trade": ("AI trader: risk per trade",
                                 "How much of the paper account each new trade may lose if it hits its planned exit."),
    "live-mirror.risk_per_trade": ("Live account: risk per trade",
                                   "How much of the live account each copied trade may lose at its planned exit."),
    "live-mirror.position_cap": ("Live account: largest position",
                                 "The most of the live account one stock may take up."),
    "live-mirror.kill_switch": ("Live account: safety stop",
                                "How far the live account may fall below what you put in before all buying stops."),
    "live-mirror.daily_loss": ("Live account: daily loss limit",
                               "How much the live account may lose in one day before buying stops until tomorrow."),
    "main.kill_switch": ("Main account: safety stop",
                         "How far the main paper account may fall from its best value before all buying stops. "
                         "Every other paper account's safety stop starts from this same number."),
    "main.position_cap": ("Main account: largest judged position",
                          "The most of the AI-judged part of the main account one stock may take up."),
}
TIGHTEN_WORDS = (
    "Lowers the limit. It takes effect when that program next starts, and is written down with the date and your "
    "reason.",
    "Trades get smaller, or buying stops sooner. Raising it again can only be done on the laptop.",
    "You want less risk for a while, for example while something is being looked into.")


def _kbd(word: str) -> str:
    return f"<kbd>{shell.e(word)}</kbd>"


def _explain(does: str, wrong: str, when: str) -> str:
    return (f'<dl class="why"><dt>What it does</dt><dd>{shell.e(does)}</dd>'
            f'<dt>What could go wrong</dt><dd>{shell.e(wrong)}</dd>'
            f"<dt>When you'd use it</dt><dd>{shell.e(when)}</dd></dl>")


def _action(word: str, href: Optional[str], words: tuple[str, str, str], off: str = "") -> str:
    button = (f'<a class="btn sec" href="{shell.e(href)}">{_kbd(word)}</a>' if href
              else f'<span class="btn off">{_kbd(word)}</span>')
    note = f'<p class="off">{shell.e(off)}</p>' if off else ""
    return f'<div class="ctl-act">{button}{note}{_explain(*words)}</div>'


def _account_state(s: Optional[dict]) -> tuple[str, str]:
    if not s:
        return "No reading yet", ""
    if s["halted"]:
        return "Paused by you", "bad"
    if s["tripped"]:
        return "Stopped by its safety stop", "bad"
    return "Trading normally", "good"


def _unit_state(u: Optional[dict]) -> tuple[str, str, bool]:
    """(the state in words, its tone, may it be restarted)"""
    if not u or u.get("LoadState") == "not-found":
        return "No reading yet", "", False
    if u.get("ActiveState") == "failed":
        return "Stopped with a fault", "bad", True
    if u.get("ActiveState") == "active":
        return "Running now", "good", False
    return "Waiting for its next run", "good", False


def _state(text: str, tone: str) -> str:
    return f'<span class="st {tone}">{shell.e(text)}</span>'


def controls(src: views.Sources, q: dict, now: datetime) -> str:
    """Pause or resume an account, tighten a limit, restart a stopped program:
    each opens a preview first. Plain words, the command word as a key."""
    from dashboard import pages               # the account states are read once, there

    feed = src.feed()
    states = pages.account_states(feed)
    accounts = []
    for account in actions.ACCOUNTS:
        state, tone = _account_state(states.get(account))
        accounts.append(
            f'<div class="card ctl"><div class="ctl-top"><b>{shell.e(ACCOUNT_NAMES[account])}</b>'
            f"{_state(state, tone)}</div>"
            + _action("halt", f"/action?do=halt&account={account}", ACTION_WORDS[("halt", account)])
            + _action("resume", f"/action?do=resume&account={account}", ACTION_WORDS[("resume", account)])
            + f'<p class="type">To confirm either one, the next screen asks you to type {_kbd(account)}, a short '
              "reason and the 6-digit code from your authenticator app.</p></div>")
    limits = []
    for lid, spec in actions.LIMITS.items():
        name, does = LIMIT_WORDS[lid]
        current = actions.current_pct(lid)
        now_words = f"Now {current}%" if current is not None else "Could not be read"
        words = (f"{does} {TIGHTEN_WORDS[0]}", TIGHTEN_WORDS[1], TIGHTEN_WORDS[2])
        limits.append(f'<div class="card ctl"><div class="ctl-top"><b>{shell.e(name)}</b>{_state(now_words, "")}</div>'
                      + _action("tighten", f"/action?do=tighten&limit={lid}", words)
                      + f'<p class="type">To confirm, you type {_kbd(spec.account)}, a reason and your code.</p></div>')
    programs = []
    for unit in actions.UNITS:
        name, does = PROGRAMS[unit]
        state, tone, failed = _unit_state(pages._unit_row(feed, unit))
        words = (f"{does} {RESTART_WORDS[0]}", RESTART_WORDS[1], RESTART_WORDS[2])
        off = "" if failed else "Restart is offered only when it has stopped with a fault."
        if unit == "agentic-lab-ai-prep.service":
            off = (off + " Never between 6:20 AM and 1:05 PM Pacific, while the AI trader works.").strip()
        programs.append(f'<div class="card ctl"><div class="ctl-top"><b>{shell.e(name)}</b>{_state(state, tone)}</div>'
                        + _action("restart", f"/action?do=restart&unit={unit}" if failed else None, words, off)
                        + "</div>")
    body = ('<p class="lead">Every button here opens a preview first, which shows what will happen. Nothing '
            "changes until you confirm it there.</p>"
            + shell.section("Accounts", "".join(accounts), "controls_accounts")
            + shell.section("Limits you can tighten", "".join(limits), "controls_limits")
            + shell.section("Programs you can restart", "".join(programs), "controls_units")
            + '<ul class="card list"><li><a href="/actions"><span class="nm"><b>Everything asked from here</b>'
              f"<small>What happened to each request</small></span>{shell.chev()}</a></li>"
              '<li><a href="/investigation"><span class="nm"><b>The investigator&#x27;s reports</b>'
              f"<small>What it found behind each problem</small></span>{shell.chev()}</a></li></ul>")
    count = sum(i.count for i in dg.live_status(feed, now).red)
    return shell.app("/controls", "Controls", body, feed, now, count=count, live=False)


# -- Guide ------------------------------------------------------------------------------------

def guide(src: views.Sources, q: dict, now: datetime) -> str:
    """The three experiments, what each page answers, and the glossary under
    plain names (the detailed pages' names behind Details)."""
    feed = src.feed()
    exps = "".join(f'<div class="card plain"><p><b>{shell.e(title)}</b></p><p>{shell.e(what)}</p>'
                   f'<p class="sub">Where to look: {shell.e(where)}</p></div>'
                   for title, what, where in explain.EXPERIMENTS)
    answers = dict(explain.TABS)
    pages_list = [(href, label) for href, label, _ in shell.TABS] + [(href, label) for href, label, _, _ in more.ROWS]
    rows = "".join(f'<li><a href="{href}"><span class="nm"><b>{shell.e(label)}</b>'
                   f"<small>{shell.e(answers[label])}</small></span>{shell.chev()}</a></li>"
                   for href, label in pages_list)
    terms = "".join(f'<div class="card plain term"><p><b>{shell.e(term)}</b></p><p>{shell.e(what)}</p>'
                    f'<p class="sub">Good looks like: {shell.e(good)}</p>'
                    f'<details class="details"><summary>Details</summary><div class="det">'
                    f"<p>On the detailed pages: {shell.e(tech)}</p></div></details></div>"
                    for term, tech, what, good in explain.GLOSSARY)
    body = (shell.section("The three experiments", exps, "guide_experiments")
            + shell.section("What each page answers", f'<ul class="card list">{rows}</ul>', "guide_tabs")
            + shell.section("Words you will see", terms, "guide_glossary"))
    count = sum(i.count for i in dg.live_status(feed, now).red)
    return shell.app("/guide", "Guide", body, feed, now, count=count, live=False)


def keys_allowed() -> set[str]:
    """Every word a ``<kbd>`` on these pages may show: the command words and
    the account names typed to confirm (tested)."""
    return {"halt", "resume", "tighten", "restart"} | set(actions.ACCOUNTS)
