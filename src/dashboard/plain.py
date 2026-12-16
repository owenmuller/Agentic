"""Plain language for the dashboard (DASHBOARD OVERHAUL, human request
2026-12-15): the ONE glossary, the number and time formats, and the
code-speak check every main tab is tested against.

The main tabs (Today, Trades, Progress, Inbox, More) never show a unit name,
a file path, a commit hash, an id, JSON, a log line, a UTC time, a variable
name or "R". Technical detail lives behind a "Details" disclosure at the
bottom of a sheet (``<details class="details">``), which the check skips.

Words:
- R is "per $1 risked" (``per_dollar``): +0.20R is "made 20¢ per $1 risked".
- A kill switch is a "safety stop"; a daily loss limit stays a daily loss limit.
- Regimes are plain words (``market_words``).
- A proxy is "bought the stock instead of the option"; a stand-in is "bought
  the inverse fund instead of the put".
- SPY on a main screen is "the S&P 500".

Numbers: $1,234 (cents under $100, or where cents are the point), +2.3%,
"3 of 5". Times: Pacific, "Today 7:31 AM", "Yesterday 4:50 PM", "Mon Dec 14".
Standard library only.
"""
from __future__ import annotations

import re
from datetime import date, datetime, timedelta, timezone
from html import unescape
from typing import Any, Optional
from zoneinfo import ZoneInfo

PT = ZoneInfo("America/Los_Angeles")
MINUS = "−"          # a real minus sign, so -$12 never reads as a dash

# -- numbers ---------------------------------------------------------------------------------


def money(value: Optional[float], sign: bool = False, cents: Optional[bool] = None) -> str:
    """$1,234 or $12.34 (cents when under $100 unless told). ``sign`` puts
    + or - in front; a negative always carries its minus."""
    if value is None:
        return "n/a"
    a = abs(value)
    cents = a < 100 if cents is None else cents
    text = f"${a:,.2f}" if cents else f"${a:,.0f}"
    if text in ("$0", "$0.00"):
        return text
    if value < 0:
        return MINUS + text
    return ("+" + text) if sign and value > 0 else text


def pct(value: Optional[float], digits: int = 1, sign: bool = True) -> str:
    """+2.3%, -0.8%, 0.0% (flat is unsigned). ``sign`` False drops the plus
    (a minus stays)."""
    if value is None:
        return "n/a"
    if round(abs(value) * 100, digits) == 0:
        return f"{0:.{digits}f}%"
    text = f"{abs(value) * 100:.{digits}f}%"
    if value < 0:
        return MINUS + text
    return ("+" + text) if sign else text


def points(diff: Optional[float]) -> str:
    """A gap between two returns: "3.9 points"."""
    if diff is None:
        return "n/a"
    p = abs(diff) * 100
    return f"{p:.1f} point{'' if round(p, 1) == 1 else 's'}"


def per_dollar(r: Optional[float], verb: bool = True) -> str:
    """R in words: +0.20 is "made 20¢ per $1 risked", -0.61 "lost 61¢ per $1
    risked", 2.5 "made $2.50 per $1 risked". ``verb`` False gives the bare
    amount, signed: "+20¢ per $1 risked"."""
    if r is None:
        return "n/a"
    a = abs(r)
    amount = f"{round(a * 100)}¢" if a < 0.995 else f"${a:,.2f}"
    if not verb:
        return ("" if round(a * 100) == 0 else "+" if r > 0 else MINUS) + f"{amount} per $1 risked"
    if round(a * 100) == 0:
        return "broke even per $1 risked"
    return f"{'made' if r > 0 else 'lost'} {amount} per $1 risked"


def count(n: int, word: str, plural: Optional[str] = None) -> str:
    return f"{n} {word if n == 1 else plural or word + 's'}"


def of(n: int, total: int) -> str:
    return f"{n} of {total}"


def listing(items: list[str]) -> str:
    """"a", "a and b", "a, b and c"."""
    items = [i for i in items if i]
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " and " + items[-1]


def tone(value: Optional[float]) -> str:
    """up, down or flat (flat inside half a basis point)."""
    if value is None or abs(value) < 5e-5:
        return "flat"
    return "up" if value > 0 else "down"


# -- times -----------------------------------------------------------------------------------


def _dt(stamp: Any) -> Optional[datetime]:
    if isinstance(stamp, datetime):
        at = stamp
    else:
        try:
            at = datetime.fromisoformat(re.sub(r"Z$", "+00:00", str(stamp)))
        except ValueError:
            return None
    return at if at.tzinfo else datetime.combine(at.date(), at.time(), timezone.utc)


def clock(stamp: Any) -> str:
    """7:31 AM, Pacific."""
    at = _dt(stamp)
    if at is None:
        return ""
    at = at.astimezone(PT)
    return f"{at.hour % 12 or 12}:{at:%M} {'AM' if at.hour < 12 else 'PM'}"


def day_words(day: date, today: date) -> str:
    if day == today:
        return "Today"
    if day == today - timedelta(days=1):
        return "Yesterday"
    if 0 < (today - day).days < 7:
        return f"{day:%A}"
    return f"{day:%a %b} {day.day}" + (f", {day.year}" if day.year != today.year else "")


def short_day(day: date, today: Optional[date] = None) -> str:
    """Dec 14 (with the year only when it is not this one)."""
    text = f"{day:%b} {day.day}"
    return text + (f", {day.year}" if today and day.year != today.year else "")


def when(stamp: Any, now: datetime) -> str:
    """"Today 7:31 AM", "Yesterday 4:50 PM", "Mon Dec 14 9:00 AM": Pacific."""
    at = _dt(stamp)
    if at is None:
        return ""
    local = at.astimezone(PT)
    return f"{day_words(local.date(), now.astimezone(PT).date())} {clock(at)}"


# -- the glossary ----------------------------------------------------------------------------

#: a setup in words, by direction where the direction changes the picture
SETUP = {
    ("trend_pullback", "up"): "Dip in an uptrend",
    ("trend_pullback", "down"): "Bounce in a downtrend",
    ("vwap_gap", "up"): "Opening drop recovered",
    ("vwap_gap", "down"): "Opening jump faded",
    ("orb", "up"): "Broke above the opening range",
    ("orb", "down"): "Broke below the opening range",
    ("failed_breakout", None): "Breakout that failed",
    ("catalyst_positioning", None): "Ahead of a scheduled event",
    ("scheduled_catalyst", None): "Ahead of scheduled news",
    ("consolidation_continuation", None): "Breakout after a pause",
    ("extended_negative_put", None): "Bet against a stretched stock with bad news",
    ("news_reaction", None): "Reaction to news",
}

INSTRUMENT = {"call": "Call option", "put": "Put option", "etf": "Fund", "stock": "Stock"}
#: what the bet is, for a sentence
BET = {"call": "a bet it rises", "put": "a bet it falls"}

#: why a position closed
EXIT = {"stop": "hit its stop", "target": "reached its profit target", "horizon_end": "ran out of time",
        "option_expiry_close": "closed before the option expired", "intraday_close": "closed at the end of the day",
        "paper_close": "closed with the paper trade", "thesis": "closed when its reason no longer held"}

#: why the live account did not copy a trade (lab.twins' skip classes)
SKIP = {
    "before mirroring began": "it came before the live account started copying",
    "kill switch": "the live account's safety stop was on",
    "daily loss limit": "the live account had hit its daily loss limit",
    "operator halt": "the live account was paused by hand",
    "path tests not finished": "the live account's start-up checks were not finished",
    "an untracked holding": "the live account held something it did not recognise",
    "copy too late": "the copy would have been more than 5 minutes late",
    "leveraged or inverse fund": "leveraged and inverse funds are not allowed with real money",
    "put over the premium cap, no stand-in": "the option cost too much for the live account",
    "option over the premium cap": "the option cost too much for the live account",
    "refused by the broker": "Robinhood refused the order",
    "live order not filled": "the live order did not fill",
    "no skip recorded": "no reason was recorded",
}

#: how the live account copied a trade (lab.twins.copy_kind)
COPY = {"stock": "copied", "option": "copied", "native": "copied", "proxy": "bought the stock instead of the option",
        "stand_in": "bought the inverse fund instead of the put", "inverse": "bought the inverse fund instead of the put"}

TREND = {"trend_up": "Market rising", "trend_down": "Market falling", "range": "Market moving sideways"}
RISK = {"risk_on": "investors confident", "risk_off": "investors cautious"}
VERDICT = {"intact": "still on track", "weakened": "weaker but still holding", "broken": "no longer holds"}

LEVEL = {"sma20": "its 20-day average", "sma50": "its 50-day average", "vwap": "the day's average price",
         "prior_high": "yesterday's high", "prior_low": "yesterday's low", "or_high": "its opening-range high",
         "or_low": "its opening-range low"}

#: the five goals, as people say them
GOALS = {"return vs SPY": "Beat the S&P 500", "mean R": "Make 20¢ per $1 risked",
         "chasing": "Don't buy after the move", "rule breaches": "Follow every rule",
         "max drawdown": "Keep the worst drop under 8%"}
GOAL_SHORT = {"return vs SPY": "Beat S&P", "mean R": "Per $1", "chasing": "Not late", "rule breaches": "Rules",
              "max drawdown": "Worst drop"}

ACCOUNTS = {"live": "Live account", "ai": "AI trader", "momentum": "Momentum rules", "main": "Main book",
            "ladder": "Leverage ladder"}

#: the post-mortem's verdict, and whether it is good news: (words, tone)
PROCESS = {"right_reason": ("Right, for the right reason", "up"), "right_luck": ("Right, but by luck", "flat"),
           "wrong_reason": ("The reasoning didn't hold up", "down"), "wrong_luck": ("Wrong, by bad luck", "flat"),
           "unclear": ("Unclear why", "flat")}
HORIZON = {"intraday": "The same day", "days": "A few days", "weeks": "A few weeks", "months": "A few months"}
#: when the trade was planned (the planner's origin) or how it was found
ORIGIN = {"evening_scenario": "Planned the evening before", "morning_change": "Planned before the open",
          "premarket": "Planned before the open", "intraday_replan": "Planned during the day"}
ENTRY = {"pullback": "Bought on a planned dip", "trigger": "Bought when its planned price was reached",
         "at_market": "Bought at the market price"}

#: why an idea was not taken, by the start of the engine's reason (first match wins)
REFUSAL = (
    ("dropped after the intraday context", "the AI dropped it after a second look at the day's trading"),
    ("no contract", "no option was cheap and busy enough to buy"),
    ("gate", "it would have gone over the account's limits"),
    ("concentration", "a similar bet was already held"),
    ("anti-chase", "the price had already moved too far"),
    ("one contract costs", "one option contract cost more than the trade could risk"),
    ("pullback entry", "the price never came back to the planned buying level"),
    ("never filled", "the order never filled"),
    ("unfilled", "the order never filled"),
)


def refusal(reason: Any) -> str:
    text = str(reason or "").strip().lower()
    for start, words in REFUSAL:
        if text.startswith(start) or start in text[:40]:
            return words
    return "the rules said no" if text else "no reason was recorded"


#: where a main-book judged trade's signal came from
SOURCE = {"congressional": "a Congress member's disclosed trade", "form4_insiders": "insiders buying their own stock",
          "form_8k": "a company filing", "form_13d": "an activist investor's stake", "form_13f": "a fund's holdings",
          "trump_posts": "a Trump post", "government_contracts": "a government contract award",
          "attention_momentum": "a stock moving on news"}


def source(name: Any) -> str:
    key = str(name or "")
    if key in SOURCE:
        return SOURCE[key]
    if key.startswith("x_") or key.startswith("x-"):
        return "a post on X"
    return "a signal"


def setup(name: Any, direction: Any = None) -> str:
    key = str(name or "")
    d = "down" if str(direction) in ("down", "put", "short", "bearish") else "up"
    words = SETUP.get((key, d)) or SETUP.get((key, None))
    return words or (" ".join(key.split("_")).capitalize() if key else "Other")


def market_words(regime: Any) -> str:
    """"Market falling, investors cautious"."""
    if not isinstance(regime, dict):
        return ""
    trend, risk = TREND.get(str(regime.get("trend"))), RISK.get(str(regime.get("risk")))
    if not trend:
        return ""
    return trend + (f", {risk}" if risk else "")


_SUFFIXES = re.compile(r"(?:,?\s+(?:Inc|Incorporated|Corporation|Corp|Company|Co|Holdings?|Ltd|plc|N\.V|"
                       r"S\.A|Class [A-C](?: Common Stock| Ordinary Shares)?|Common Stock(?: \(DE\))?|Ordinary Shares|"
                       r"American Depositary Shares|Platforms|ETF|Trust|Shares|Fund)\.?(?!\w))+$", re.I)
#: names the broker spells as no person would
NAMES = {"SPY": "S&P 500 fund", "QQQ": "Nasdaq 100 fund", "IWM": "Small companies fund", "DIA": "Dow Jones fund",
         "TLT": "Long-term Treasuries fund", "IEF": "Medium-term Treasuries fund", "SHY": "Short-term Treasuries fund",
         "GLD": "Gold fund", "IAU": "Gold fund", "SLV": "Silver fund", "SMH": "Chip stocks fund",
         "SOXX": "Chip stocks fund", "XLE": "Energy stocks fund", "XLF": "Bank stocks fund",
         "XLK": "Tech stocks fund", "XLV": "Health stocks fund", "XLI": "Industrial stocks fund",
         "XLY": "Consumer stocks fund", "XLP": "Household staples fund", "XLU": "Utilities fund",
         "XLB": "Materials stocks fund", "XLRE": "Real estate fund", "XLC": "Communications stocks fund",
         "SH": "Inverse S&P 500 fund", "PSQ": "Inverse Nasdaq 100 fund", "RWM": "Inverse small companies fund",
         "DOG": "Inverse Dow Jones fund", "SGOV": "Treasury bills fund", "BIL": "Treasury bills fund",
         "SPMO": "Momentum fund", "NVDA": "Nvidia", "META": "Meta", "GOOGL": "Alphabet", "GOOG": "Alphabet",
         "AMZN": "Amazon", "AAPL": "Apple", "MSFT": "Microsoft", "AVGO": "Broadcom", "AMD": "AMD",
         "V": "Visa", "MA": "Mastercard", "JPM": "JPMorgan", "BAC": "Bank of America", "WMT": "Walmart",
         "COST": "Costco", "LLY": "Eli Lilly", "UNH": "UnitedHealth", "XOM": "Exxon", "TSLA": "Tesla",
         "ORCL": "Oracle", "PANW": "Palo Alto Networks", "CSCO": "Cisco", "NFLX": "Netflix"}


def name(symbol: Any, names: Optional[dict] = None) -> str:
    """A company or fund the way people say it: the fixed list first, else the
    broker's asset name trimmed of its legal suffixes, else the symbol."""
    sym = str(symbol or "?")
    if sym in NAMES:
        return NAMES[sym]
    raw = str((names or {}).get(sym) or "").strip()
    if not raw:
        return sym
    cleaned = _SUFFIXES.sub("", raw).strip(" ,")
    if cleaned.isupper() and len(cleaned) > 4:
        cleaned = cleaned.title()
    return cleaned or sym


# -- the code-speak check --------------------------------------------------------------------

#: what a main screen may never show, by what it is
CODE_SPEAK = (
    ("unit name", re.compile(r"\b(agentic|trading|dashboard|investigator)-[a-z][\w@.-]*|\.service\b|\.timer\b")),
    ("file path", re.compile(r"(?<![\w<])/(?:home|var|etc|srv|opt|tmp|run)/|\b[\w-]+\.(py|jsonl?|ya?ml|md|sh|txt)\b")),
    ("commit hash or id", re.compile(r"\b(?=[0-9a-f]*\d)(?=[0-9a-f]*[a-f])[0-9a-f]{7,64}\b")),
    ("JSON", re.compile(r"[{\[]\s*\"[\w-]+\"\s*:")),
    ("UTC time", re.compile(r"\bUTC\b|\d{2}:\d{2}:\d{2}|\d{4}-\d{2}-\d{2}T\d{2}|\+00:00|\bET\b|\bEST\b|\bEDT\b")),
    ("variable name", re.compile(r"\b[a-z]+(?:_[a-z0-9]+)+\b")),
    ("R", re.compile(r"(?<![\w$])[+\-−]?\d+(?:\.\d+)?\s?R\b|\bR\b(?!&)|\bR-multiple|\bmean R\b|\bavg R\b")),
    ("log line", re.compile(r"\b(Traceback|ERROR|WARNING|DEBUG|INFO)\b|\bexit (code )?\d+\b")),
    ("jargon", re.compile(r"\b(kill switch|proxy|stand-in|regime|drawdown|sleeve|SPY|trigger|halt(ed)?|"
                          r"high-water mark|Modified Dietz|NAV|ATR|VWAP|trend_\w+|risk_o(n|ff))\b", re.I)),
)

#: never checked: code, and a <kbd> key, which shows a command word or an account name exactly as the system
#: names it (stage 6: Controls keeps the words you type; a test holds each key to that list)
_SKIP_BLOCKS = re.compile(r"<(script|style|head|kbd)\b.*?</\1>", re.S | re.I)
_TAGS = re.compile(r"<[^>]+>")


_DETAILS_TAG = re.compile(r"<(/?)details\b[^>]*>", re.I)


def _strip_details(html: str) -> str:
    """Remove each "Details" disclosure whole, with any disclosure nested in it
    (a case file's own help and JSON disclosures sit inside its Details)."""
    out, pos = [], 0
    while True:
        start = html.find('<details class="details"', pos)
        if start < 0:
            return "".join(out) + html[pos:]
        out.append(html[pos:start] + " ")
        depth, end = 0, len(html)
        for m in _DETAILS_TAG.finditer(html, start):
            depth += -1 if m.group(1) else 1
            if depth == 0:
                end = m.end()
                break
        pos = end


def visible_text(html: str) -> str:
    """The words a person sees on a main screen: no tags or attributes, no
    script or style, and not what sits behind a "Details" disclosure."""
    text = _SKIP_BLOCKS.sub(" ", _strip_details(html))
    return re.sub(r"\s+", " ", unescape(_TAGS.sub(" ", text))).strip()


def code_speak(html_or_text: str) -> list[tuple[str, str]]:
    """Every code-speak finding on a page as (kind, the text found)."""
    text = visible_text(html_or_text) if "<" in html_or_text else html_or_text
    found = []
    for kind, pattern in CODE_SPEAK:
        for m in pattern.finditer(text):
            found.append((kind, m.group(0)))
    return found
