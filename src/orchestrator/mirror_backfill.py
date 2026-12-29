"""A late, record-only backfill of a mirror's posts that no session recorded
(human ruling 2026-12-29, the Trump mirror fault: "Backfill what was missed
since Dec 24 for the record only, marked late, so nothing trades on old posts").

Two kinds of post went unrecorded:

  never read   posted while no session ran and older than the first poll's
               look-back at the next start (the ruled 24-hour cap): the
               Christmas closure, and every weekend from Friday's close to
               Sunday morning;
  dropped      a relay with no text of its own ("New media post from Donald J.
               Trump"), whose content key matched a record from August, so the
               queue dropped it as already seen (fixed the same day:
               ``signals.records.mirror_external_id``).

What this writes, and nothing else:

  a relay      one ``stage_rejection`` row, stage ``pre_filter``, code
               ``late_backfill``, built by the production scanner so its ids
               are the ones a session would have given it. The row seals the
               post: the queue's seen-set is seeded from the audit log at
               every start, so a late post can never be queued, researched or
               traded.
  commentary   (no relay marker) one credibility row for the MIRROR, its
               reason marked late.

No model is called, no order is built, no gate is touched. Idempotent: a post
already in the audit log or the credibility log is skipped, so a second run
writes nothing. The posts are data (Constraint #5): stored, never interpreted.

The caller chooses the directory. A dry run gets the scratch snapshot of
production data (the data guard's rule for every non-production command), so
its rows can be read before ``mirror-backfill-write`` puts them in production.
"""
from __future__ import annotations

import json
import re
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional
from zoneinfo import ZoneInfo

from audit.log import AuditLog
from audit.records import RejectedStage
from signals import SignalQueue, SignalsConfig, mirror_content_key
from signals.records import CredibilityLog, CredibilityRecord
from signals.scanners import Class1RealtimeScanner, RawItem
from signals.x import XRecentSearchFetcher

CODE = "late_backfill"
RULING = "human ruling 2026-12-29"
NY = ZoneInfo("America/New_York")
_NO_NETWORK = object()   # the fetcher is used for its post-to-item mapping only


@dataclass
class Result:
    relays: list[tuple[str, str, str]] = field(default_factory=list)       # (posted, kind, first words)
    commentary: list[tuple[str, str]] = field(default_factory=list)        # (posted, first words)
    already_recorded: int = 0
    already_logged: int = 0
    retweets: int = 0
    before_since: int = 0

    def render(self) -> str:
        lines = [f"relays recorded late: {len(self.relays)} "
                 f"(never read {sum(k == 'never read' for _, k, _ in self.relays)}, "
                 f"dropped as seen {sum(k == 'dropped' for _, k, _ in self.relays)})",
                 *[f"  {posted} ET | {kind} | {words}" for posted, kind, words in self.relays],
                 f"commentary logged late: {len(self.commentary)}",
                 *[f"  {posted} ET | {words}" for posted, words in self.commentary],
                 f"skipped: {self.already_recorded} relays already in the audit log, {self.already_logged} commentary "
                 f"posts already logged, {self.retweets} retweets (the live query never returns them), "
                 f"{self.before_since} before the start date"]
        return "\n".join(lines)


def _words(text: str, limit: int = 70) -> str:
    return " ".join(text.split())[:limit].encode("ascii", "replace").decode()


def _logged(path: Path, source_id: str) -> set[str]:
    ids: set[str] = set()
    if not path.exists():
        return ids
    with open(path, encoding="utf-8") as handle:
        for line in handle:
            try:
                row = json.loads(line)
            except ValueError:
                continue          # a torn line is not a logged post
            if row.get("source_id") == source_id and row.get("external_id"):
                ids.add(str(row["external_id"]))
    return ids


def backfill(posts: list[dict], signals_config: SignalsConfig, source_id: str, audit: AuditLog,
             credibility_path: Path, now: datetime, since: Optional[datetime] = None,
             id_factory: Optional[Callable[[], str]] = None) -> Result:
    """Record ``posts`` (X API v2 post objects, as the fetcher receives them)
    late. ``since``: posts published before it are left alone."""
    id_factory = id_factory or (lambda: uuid.uuid4().hex[:16])
    klass = next((k for k in signals_config.classes.values() if any(s.id == source_id for s in k.sources)), None)
    if klass is None:
        raise ValueError(f"no source {source_id!r} in signals.yaml")
    source = next(s for s in klass.sources if s.id == source_id)
    if not source.mirror_of or not source.required_marker:
        raise ValueError(f"{source_id!r} is not a mirror with a required marker; this backfill is for mirrors only")
    handle = (source.handle or "").lstrip("@").strip()
    to_item = XRecentSearchFetcher(client=_NO_NETWORK, clock=lambda: now)._item
    marker = re.compile(source.required_marker, re.IGNORECASE)
    result = Result()

    relays: list[RawItem] = []
    commentary: list[RawItem] = []
    for post in sorted(posts, key=lambda p: str(p.get("created_at", ""))):
        if any(ref.get("type") == "retweeted" for ref in post.get("referenced_tweets") or []):
            result.retweets += 1
            continue
        item = to_item(post, handle)
        if since is not None and item.published_at < since:
            result.before_since += 1
            continue
        (relays if marker.search(item.content) else commentary).append(item)

    # Relays: through the production scanner, on a queue seeded as a session's is,
    # so identity and dedup are the session's own. What it emits is what no
    # record holds.
    seen = audit.researched_external_ids()
    only = klass.model_copy(update={"sources": type(klass.sources)([source])})
    scanner = Class1RealtimeScanner(only, lambda asked: relays if asked.id == source_id else (),
                                    SignalQueue(seen=seen), clock=lambda: now)
    emitted = scanner.poll(force=True)
    if scanner.last_failures:
        raise RuntimeError(f"the scanner could not read the posts: {scanner.last_failures}")
    result.already_recorded = len(relays) - len(emitted)
    posted_at = {item.external_id: item.published_at for item in relays}
    day = now.astimezone(NY).strftime("%Y-%m-%d")
    for signal in emitted:
        posted = posted_at[signal.metadata["delivered_post_id"]].astimezone(NY).strftime("%Y-%m-%d %H:%M")
        dropped = (signal.source_id, mirror_content_key(signal.raw_content)) in seen
        how = ("dropped at the queue as already seen, because a relay with no text of its own shared one content "
               "key with an earlier post's record" if dropped else "never read by a poll")
        audit.record_stage_rejection(
            id_factory(), RejectedStage.PRE_FILTER, CODE,
            f"late backfill ({RULING}): posted {posted} ET and {how}; recorded {day} for the record only. "
            f"Never researched, never traded.",
            signal,
        )
        result.relays.append((posted, "dropped" if dropped else "never read", _words(signal.raw_content)))

    # Commentary: the mirror's own record, as the scanner writes it, marked late.
    logged = _logged(credibility_path, source.id)
    log = CredibilityLog(path=credibility_path)
    for item in commentary:
        if item.external_id in logged:
            result.already_logged += 1
            continue
        posted = item.published_at.astimezone(NY).strftime("%Y-%m-%d %H:%M")
        log.record(CredibilityRecord(
            source_id=source.id, observed_at=now, content=item.content, external_id=item.external_id,
            reason=("mirror commentary: required marker absent; classified other, never a principal signal "
                    f"(late backfill, {RULING}: posted {posted} ET, never read by a poll)"),
        ))
        result.commentary.append((posted, _words(item.content)))
    return result
