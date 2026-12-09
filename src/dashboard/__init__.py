"""The read-only dashboard (human ruling 2026-12-09).

Two processes, split by privilege:

* ``dashboard.feed`` runs as the agentic account (a user timer, never an
  ``agentic-*`` system unit, so the data guard treats it as non-production
  and refuses any write into a marked tree). It computes what needs the
  broker keys - the Friday scoreboard's rows through ``lab.scoreboard_run``
  (the same code the Friday card runs), the goals scorecards, SPY / QQQ /
  SPMO closes, the main book's positions, the learning loop's read-only
  figures, the units' status - scrubs every secret value out of the text and
  writes ONE file, ``feed.json``, in its own unmarked directory.
* ``dashboard.web`` runs as its own user in its own system unit (not named
  ``agentic-*``), holds no keys, binds to 127.0.0.1 only and serves GET pages
  built from that file and the ledgers, read-only. It has no route that
  writes, places, halts, resumes or edits anything.
"""
import datasafety  # noqa: F401 - production-data write guard, installed on import (ruling 2026-10-09)
