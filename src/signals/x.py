"""X (Twitter) fetcher for Class 1 — recent search under pay-per-use billing.

The billing model shapes the design. X's pay-per-use meter charges per POST RETURNED
(about half a cent each), not per request, with a 24-hour dedup window — so requests
are effectively free and the whole cost discipline is "never make the API repeat
itself". That is what ``since_id`` is for: after the first poll of a session, every
request asks only for posts newer than the newest one already seen, and a quiet
minute returns zero posts and costs zero. The first poll of a session has no
``since_id`` and uses a short ``start_time`` lookback instead, so a morning restart
reads minutes of history, not seven days of it.

Because the bill is usage-shaped, a bug is billing-shaped too: a ``since_id``
regression would quietly re-read the same posts every 60 seconds all day. The
defensive layer is a daily read counter — cumulative posts read per UTC day, logged,
with a warning (and a ``warn_sink`` callback the run loop wires into ``run.log``)
once past a configured threshold. The bill's dashboard alert is the human's backstop;
this is the one that fires first.

Fields: ``note_tweet`` is requested explicitly because the plain ``text`` field
truncates posts over 280 characters — a clipped trade call is a corrupted signal.
``entities`` carries cashtags, and ``referenced_tweets`` distinguishes originals from
quotes and replies (retweets never arrive at all: the query carries ``-is:retweet``,
because a retweet is someone else's words).

One source may read further back (human ruling 2026-12-29: the Trump mirror only).
A source that sets ``first_poll_lookback_hours`` starts its first read at its own LAST
SUCCESSFUL READ, at most that many hours back, and pages through the window up to
``first_poll_max_posts``, the spending cap of one read. A cap that is hit, and a last
read older than the window, are each reported: the posts left unread are a data gap,
never a silent one. Every other account keeps the shared session-gap look-back.

The query is built from the source's configured ``handle``. Routing a second Class 1
account (the Trump leg, pending the Truth API decision) is one route line in the
orchestrator plus the handle already sitting in ``signals.yaml``.
"""

from __future__ import annotations

import logging
import os
import time
from datetime import date, datetime, timedelta, timezone
from typing import Callable, Mapping, Optional, Sequence

import httpx

import datahealth
from signals.config import SourceConfig
from signals.scanners import RawItem

X_SEARCH_URL = "https://api.x.com/2/tweets/search/recent"

#: created_at for the timestamp; note_tweet for full long-post text; entities for
#: cashtags; referenced_tweets to tell originals from quotes/replies.
TWEET_FIELDS = "created_at,note_tweet,entities,referenced_tweets,author_id"

#: What X bills for one post returned, in dollars (pay-per-use, about half a cent).
POST_COST_USD = 0.005

#: A long look-back never starts later than this before now: a relay posted just
#: before the last successful read may not have been indexed yet. Re-read posts are
#: dropped as seen and fall inside X's 24-hour billing dedup window.
FIRST_POLL_FLOOR = timedelta(seconds=900)

#: The most any other account's first read goes back (ruling 2026-08-26).
SHARED_LOOKBACK_CEILING = timedelta(hours=24)

#: The API's page size limits.
_PAGE_MAX = 100
_PAGE_MIN = 10

logger = logging.getLogger("signals.x")


class XError(RuntimeError):
    """A poll that could not be completed. The loop logs it and skips the cycle."""


class XRecentSearchFetcher:
    """Polls one account's new posts via recent search, since_id-disciplined."""

    _RETRY_STATUSES = frozenset({429, 500, 502, 503, 504})
    _RETRY_PAUSE_SECONDS = 2.0

    def __init__(
        self,
        client: Optional[httpx.Client] = None,
        *,
        bearer_token: Optional[str] = None,
        max_results: int = 25,
        first_poll_lookback_seconds: int = 900,
        min_request_interval: float = 0.5,
        timeout: float = 15.0,
        clock: Optional[Callable[[], datetime]] = None,
        sleeper: Optional[Callable[[float], None]] = None,
        monotonic: Optional[Callable[[], float]] = None,
        seen: Optional[Sequence[str]] = None,
        read_warning_threshold: int = 200,
        warn_sink: Optional[Callable[[str], None]] = None,
        last_read: Optional[Mapping[str, datetime]] = None,
    ) -> None:
        self._client = client or httpx.Client(timeout=timeout)
        self._bearer = bearer_token
        self._max_results = max_results
        self._lookback = timedelta(seconds=first_poll_lookback_seconds)
        self._interval = min_request_interval
        self._clock = clock or (lambda: datetime.now(timezone.utc))
        self._sleep = sleeper or time.sleep
        self._monotonic = monotonic or time.monotonic
        self._last_request: Optional[float] = None
        #: Newest post id seen per handle. The next poll asks only for newer.
        self._since: dict[str, str] = {}
        #: Post ids already emitted. Seeded from the audit log across restarts.
        self._seen: set[str] = set(seen or ())
        #: The billing tripwire.
        self._read_threshold = read_warning_threshold
        self._warn_sink = warn_sink
        self._reads_today = 0
        self._read_day: Optional[date] = None
        #: When each source was last read successfully, by source id (ruling
        #: 2026-12-29). A source with ``first_poll_lookback_hours`` starts there;
        #: every other account only uses it to avoid starting later than it.
        self._last_read: dict[str, datetime] = dict(last_read or {})
        #: Sources whose too-short window was already reported this session.
        self._window_reported: set[str] = set()

    @property
    def posts_read_today(self) -> int:
        """Posts the API returned (and billed) so far this UTC day."""
        self._roll_read_day()
        return self._reads_today

    # -- the Fetcher protocol ------------------------------------------------------

    def __call__(self, source: SourceConfig) -> Sequence[RawItem]:
        handle = (source.handle or "").lstrip("@").strip()
        if not handle:
            raise XError(
                f"source {source.id!r} was routed to the X fetcher but has no handle "
                f"in signals.yaml; a query cannot be built without one"
            )

        params: dict[str, object] = {
            "query": f"from:{handle} -is:retweet",
            "max_results": self._max_results,
            "tweet.fields": TWEET_FIELDS,
        }
        since = self._since.get(handle)
        #: The spending cap of this read, in posts; None for a one-request read.
        cap: Optional[int] = None
        if since is not None:
            params["since_id"] = since
        else:
            # First poll of the session: minutes of history, not seven days of it.
            start = self._first_poll_start(source)
            params["start_time"] = start.isoformat(timespec="seconds").replace(
                "+00:00", "Z"
            )
            if source.first_poll_lookback_hours:
                cap = source.first_poll_max_posts
                params["max_results"] = max(_PAGE_MIN, min(_PAGE_MAX, cap or _PAGE_MAX))

        payload = self._page(params, handle)
        posts = list(payload.get("data") or [])
        self._count_reads(posts, source)
        newest = (payload.get("meta") or {}).get("newest_id")
        token = (payload.get("meta") or {}).get("next_token")
        # A long first read pages back through its window, newest first, until the
        # window is read or its spending cap is reached (ruling 2026-12-29). A
        # failed page fails the whole read: since_id has not moved, so the next
        # poll starts the window again and nothing is skipped.
        while cap is not None and token and len(posts) < cap:
            page_params = dict(params)
            page_params["next_token"] = token
            page_params["max_results"] = max(_PAGE_MIN, min(_PAGE_MAX, cap - len(posts)))
            payload = self._page(page_params, handle)
            more = list(payload.get("data") or [])
            if not more:
                token = None
                break
            self._count_reads(more, source)
            posts.extend(more)
            token = (payload.get("meta") or {}).get("next_token")
        if cap is not None and token and len(posts) >= cap:
            self._cap_reached(source, posts, cap)

        if newest:
            self._since[handle] = str(newest)

        items: list[RawItem] = []
        for post in posts:
            post_id = str(post.get("id", ""))
            if not post_id or post_id in self._seen:
                continue
            self._seen.add(post_id)
            items.append(self._item(post, handle))
        return items

    # -- the first read of a session ------------------------------------------------

    def _first_poll_start(self, source: SourceConfig) -> datetime:
        """Where the first read of a session starts.

        Every account: the shared session-gap look-back (ruling 2026-08-26, 24
        hours at most), or its own last successful read when that is earlier,
        inside the same 24 hours. A source with ``first_poll_lookback_hours`` (ruling
        2026-12-29, the Trump mirror only): its own last successful read, never
        later than 15 minutes ago, never earlier than its window. With no last
        read on record the whole window is read: the spending cap bounds it.
        """
        now = self._clock()
        hours = source.first_poll_lookback_hours
        if not hours:
            start = now - self._lookback
            # The shared look-back is measured from the newest audit record. Rows
            # written after the close make that later than this account's last
            # read (2026-12-29: a late backfill at 17:14 ET), so the read goes
            # back to the account's own last successful read when that is
            # earlier. The 24-hour cap of 2026-08-26 is unchanged.
            last = self._last_read.get(source.id)
            if last is not None and last < start:
                start = max(last, now - SHARED_LOOKBACK_CEILING)
            return start
        earliest = now - timedelta(hours=hours)
        last = self._last_read.get(source.id)
        if last is None:
            return earliest
        if last < earliest:
            if source.id not in self._window_reported:
                self._window_reported.add(source.id)
                gap = (now - last).total_seconds() / 3600
                datahealth.report("X reads", (
                    f"{source.id} was last read {gap:.0f} hours ago, longer than its {hours}-hour look-back: "
                    f"posts made before {earliest:%Y-%m-%d %H:%M} UTC were not read"))
            return earliest
        return min(last, now - FIRST_POLL_FLOOR)

    def _cap_reached(self, source: SourceConfig, posts: Sequence[dict], cap: int) -> None:
        """The spending cap of one read was hit: say so, with what was left unread."""
        stamps = sorted(str(p.get("created_at") or "") for p in posts if p.get("created_at"))
        oldest = stamps[0] if stamps else "unknown"
        message = (
            f"{source.id}: the first read stopped at its spending cap of {cap} posts "
            f"(about ${cap * POST_COST_USD:.2f}). {len(posts)} posts were read, back to {oldest}; "
            f"older posts in the {source.first_poll_lookback_hours}-hour window were not read")
        logger.warning("%s", message)
        datahealth.report("X reads", message)

    def _page(self, params: dict, handle: str) -> dict:
        payload = self._fetch(params)
        if not payload.get("data") and payload.get("errors"):
            # a 200 that carries only errors is a failure, never "no new posts" (rule 2026-10-15)
            first = (payload.get("errors") or [{}])[0]
            raise XError(f"X search for {handle} returned errors and no posts: "
                         f"{first.get('title') or first.get('detail') or first}")
        return payload

    # -- one request ------------------------------------------------------------------

    def _fetch(self, params: dict) -> dict:
        response = self._get(X_SEARCH_URL, params)
        if response.status_code in (401, 403):
            raise XError(self._auth_failure_message(response))
        if response.status_code != 200:
            raise XError(f"X recent search returned HTTP {response.status_code}")
        payload = response.json()
        if not isinstance(payload, dict):
            raise XError(
                f"X recent search returned {type(payload).__name__}, not an object"
            )
        return payload

    @staticmethod
    def _auth_failure_message(response: httpx.Response) -> str:
        """X's 401/403 bodies carry the actual reason — surface it, because "check
        your token" is the wrong advice for most of them. The one seen in practice:
        ``client-not-enrolled``, a valid token whose App is not attached to a
        Project (v2 access, pay-per-use included, attaches at the Project level)."""
        try:
            body = response.json()
        except ValueError:
            body = {}
        reason = body.get("reason", "")
        detail = body.get("detail", "") or body.get("title", "")
        if reason == "client-not-enrolled":
            return (
                "X rejected the request (403 client-not-enrolled): the bearer token "
                "is valid but its developer App is not attached to a Project. Fix in "
                "the X developer portal — attach the App to a Project (pay-per-use "
                "enrolls at the Project level) or regenerate the token from an app "
                "inside one, then update X_BEARER_TOKEN in .env."
            )
        suffix = f": {reason} — {detail}" if (reason or detail) else ""
        return (
            f"X refused the request (HTTP {response.status_code}){suffix}. "
            f"Check X_BEARER_TOKEN in .env."
        )

    def _item(self, post: dict, handle: str) -> RawItem:
        # note_tweet carries the FULL text of a long post; plain text truncates it.
        note = post.get("note_tweet") or {}
        full_text = str(note.get("text") or post.get("text") or "")

        cashtags = ",".join(
            str(tag.get("tag", "")).upper()
            for tag in (post.get("entities") or {}).get("cashtags", [])
            if tag.get("tag")
        )
        references = post.get("referenced_tweets") or []
        if any(ref.get("type") == "quoted" for ref in references):
            post_type = "quoted"
        elif any(ref.get("type") == "replied_to" for ref in references):
            post_type = "reply"
        else:
            post_type = "original"

        return RawItem(
            external_id=str(post["id"]),
            content=full_text,
            published_at=self._parse_timestamp(post.get("created_at")),
            fields={
                "handle": f"@{handle}",
                "post_id": str(post["id"]),
                "post_type": post_type,
                "cashtags": cashtags,
                "created_at": str(post.get("created_at", "")),
                "was_long_post": "true" if note.get("text") else "false",
            },
        )

    def _parse_timestamp(self, raw: object) -> datetime:
        if isinstance(raw, str) and raw:
            try:
                return datetime.fromisoformat(raw.replace("Z", "+00:00"))
            except ValueError:
                logger.warning("unparseable created_at from X: %r", raw)
        return self._clock()

    # -- the billing tripwire -------------------------------------------------------------

    def _roll_read_day(self) -> None:
        today = self._clock().date()
        if today != self._read_day:
            self._read_day = today
            self._reads_today = 0
            self._reads_by_source: dict[str, int] = {}
            self._read_ids: set[str] = set()
            self._warned: set[tuple[str, str]] = set()

    def _count_reads(self, posts: Sequence[dict], source: SourceConfig) -> None:
        """Every post the API returns is a post billed. Count, log, and trip loudly.

        Two tripwires (2026-11-04 triage: one counter summed every X source
        against each source's own threshold, so organic volume across five
        accounts tripped a "regression" card nearly every day):
          * a REGRESSION is a post read twice in a day - a healthy since_id run
            never returns a post again - and is carded at once;
          * VOLUME is this source's own reads past its own threshold, carded
            once a source a day as volume, not as a bug.
        """
        self._roll_read_day()
        if not posts:
            return
        ids = [str(p.get("id", "")) for p in posts if p.get("id") is not None]
        again = [i for i in ids if i in self._read_ids]
        self._read_ids.update(ids)
        self._reads_today += len(posts)
        count = self._reads_by_source.get(source.id, 0) + len(posts)
        self._reads_by_source[source.id] = count
        threshold = source.daily_read_warning or self._read_threshold
        logger.info(
            "X posts read today: %d in all, %d for %s (+%d this poll, its warning threshold %d)",
            self._reads_today, count, source.id, len(posts), threshold,
        )
        if again:
            self._warn("regression", source.id, (
                f"X re-read {len(again)} post(s) already read today for {source.id} - a since_id regression; "
                f"every post read is billed"))
        if count > threshold:
            self._warn("volume", source.id, (
                f"X reads today for {source.id}={count}, past its {threshold} warning threshold (volume: no post "
                f"was read twice); every post read is billed"))

    def _warn(self, kind: str, source_id: str, message: str) -> None:
        if (kind, source_id) in self._warned:
            return
        self._warned.add((kind, source_id))
        logger.warning("%s", message)
        if self._warn_sink is not None:
            self._warn_sink(message)

    # -- plumbing --------------------------------------------------------------------------

    def _get(self, url: str, params: dict) -> httpx.Response:
        try:
            response = self._request_once(url, params)
        except httpx.TransportError as exc:
            # a dropped connection is a blip like a 5xx: one retry, then the poll
            # fails loudly (2026-11-11: "Server disconnected" carded an error the
            # next poll had already healed). since_id has not moved, so a retry
            # reads the same posts, never past them.
            logger.warning(
                "X request failed (%s: %s); retrying once after %.0fs",
                type(exc).__name__, exc, self._RETRY_PAUSE_SECONDS,
            )
            self._sleep(self._RETRY_PAUSE_SECONDS)
            return self._request_once(url, params)
        if response.status_code in self._RETRY_STATUSES:
            logger.warning(
                "X returned HTTP %d; retrying once after %.0fs",
                response.status_code,
                self._RETRY_PAUSE_SECONDS,
            )
            self._sleep(self._RETRY_PAUSE_SECONDS)
            response = self._request_once(url, params)
        return response

    def _request_once(self, url: str, params: dict) -> httpx.Response:
        if self._last_request is not None:
            elapsed = self._monotonic() - self._last_request
            remaining = self._interval - elapsed
            if remaining > 0:
                self._sleep(remaining)
        self._last_request = self._monotonic()
        return self._client.get(
            url,
            params=params,
            headers={"Authorization": f"Bearer {self._resolve_token()}"},
        )

    def _resolve_token(self) -> str:
        token = (self._bearer or os.environ.get("X_BEARER_TOKEN") or "").strip()
        if not token:
            raise XError(
                "X_BEARER_TOKEN is not set. Put it in .env (gitignored); the Class 1 "
                "X feed cannot be polled without it."
            )
        return token

    def close(self) -> None:
        self._client.close()
