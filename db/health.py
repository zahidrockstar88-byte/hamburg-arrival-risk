"""
db/health.py - Weekly pipeline health check: is the collection still working?

Usage:  python -m db.health        (reads DATABASE_URL from the environment or from .env)

Read-only: it opens the database in read-only mode, gathers a few facts, judges them against the limits in
config.py (HEALTH_*) and prints a short Markdown report. On GitHub Actions the report also goes to the run's
summary page, which keeps an audit trail. It exits with 1 on FAIL (broken now) or WARN (act soon), so GitHub
sends its failed-run email; INFO never fails the run. It changes nothing.

It also reads risk_zones.json (a file, not the database) and warns when the hand-written chokepoint notes were
last reviewed more than HEALTH_NOTES_MAX_AGE_DAYS ago, so the weekly review does not get forgotten.

An AISStream outage where the websocket never opens leaves no session row at all (collector.py starts a session
only once connected), so it shows up as a long gap; "Messages received" catches connections that stay silent.
"""

from __future__ import annotations

import os
import sys
from dataclasses import dataclass
import json
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import NamedTuple

import config
from risk import age_text

OK, WARN, FAIL, INFO = "OK", "WARN", "FAIL", "INFO"
STILL_RUNNING_HOURS = 1     # a session without an end reason that moved forward this recently may still be running


class Session(NamedTuple):
    started_at: datetime
    listened_until: datetime
    end_reason: str | None
    messages_received: int


@dataclass(frozen=True)
class Facts:
    sessions: list[Session]               # sessions that started in the window, oldest first
    before_window: datetime | None        # start of the newest session before the window (for the first gap)
    last_session: datetime | None         # newest session ever
    newest_position: datetime | None
    newest_track: datetime | None
    positions_in_window: int
    old_open_calls: int            # Hamburg calls open longer than HEALTH_OPEN_CALL_DAYS
    impossible_calls: int          # departure window starting before the last berthing (no CHECK prevents it)
    database_bytes: int


@dataclass(frozen=True)
class Check:
    name: str
    level: str
    detail: str


def gather(conn, now: datetime) -> Facts:
    """Read everything the checks need, in one read-only transaction (works through Neon's pooler too)."""
    since = now - timedelta(days=config.HEALTH_WINDOW_DAYS)

    def one(sql, params=()):
        return conn.execute(sql, params).fetchone()[0]

    conn.read_only = True
    with conn.transaction():
        conn.execute("SELECT set_config('statement_timeout', '30s', true)")
        return Facts(
            sessions=[Session(*row) for row in conn.execute(
                "SELECT started_at, listened_until, end_reason, messages_received FROM ingest_sessions"
                " WHERE started_at >= %s ORDER BY started_at", (since,))],
            before_window=one("SELECT max(started_at) FROM ingest_sessions WHERE started_at < %s", (since,)),
            last_session=one("SELECT max(started_at) FROM ingest_sessions"),
            newest_position=one("SELECT max(ts) FROM ais_positions"),
            newest_track=one("SELECT max(last_seen) FROM vessel_tracks"),
            positions_in_window=one("SELECT count(*) FROM ais_positions WHERE ts >= %s", (since,)),
            old_open_calls=one("SELECT count(*) FROM hamburg_calls WHERE depart_latest IS NULL AND last_berthed < %s",
                               (now - timedelta(days=config.HEALTH_OPEN_CALL_DAYS),)),
            impossible_calls=one("SELECT count(*) FROM hamburg_calls WHERE depart_earliest < last_berthed"),
            database_bytes=one("SELECT pg_database_size(current_database())"),
        )


def _hours(later: datetime, earlier: datetime) -> float:
    return (later - earlier).total_seconds() / 3600


def _running(s: Session, now: datetime) -> bool:
    return s.end_reason is None and _hours(now, s.listened_until) <= STILL_RUNNING_HOURS


def judge(facts: Facts, now: datetime) -> list[Check]:
    """The checks, in the order they appear in the report. Pure: no database, no clock."""
    checks = []
    days = config.HEALTH_WINDOW_DAYS
    starts = [s.started_at for s in facts.sessions]

    # 1. Collections happening: no gap between sessions longer than the limit, counting from the last session
    #    before the window (so an outage across the window's start is seen) up to now.
    if not starts:
        last = f"; the last one was {age_text(_hours(now, facts.last_session))} ago" if facts.last_session else ""
        checks.append(Check("Collections happening", FAIL, f"No collection session in the last {days} days{last}."))
    else:
        points = ([facts.before_window] if facts.before_window else []) + starts
        gaps = [_hours(b, a) for a, b in zip(points, points[1:])] + [_hours(now, starts[-1])]
        longest, since_last = max(gaps), gaps[-1]
        level = FAIL if longest > config.HEALTH_MAX_GAP_HOURS else OK
        checks.append(Check("Collections happening", level,
                            f"{len(starts)} sessions in {days} days; longest gap {age_text(longest)} "
                            f"(limit {config.HEALTH_MAX_GAP_HOURS} h); last session {age_text(since_last)} ago."))

    # 2. Silent connections: the newest finished sessions all heard nothing (a session still running is skipped,
    #    because its message count is only saved as it goes).
    finished = [s for s in facts.sessions if not _running(s, now)]
    run = config.HEALTH_EMPTY_SESSIONS_IN_A_ROW
    empty = sum(1 for s in finished if s.messages_received == 0)
    newest = finished[-run:]
    level = FAIL if len(newest) == run and all(s.messages_received == 0 for s in newest) else OK
    checks.append(Check("Messages received", level,
                        f"{empty} of {len(finished)} finished sessions received nothing; "
                        f"{facts.positions_in_window:,} positions saved in {days} days."))

    # 3. State job running: positions keep arriving but ship tracks stopped moving forward.
    if facts.newest_position is None:
        checks.append(Check("State job running", INFO, "No positions stored yet, so nothing to process."))
    else:
        lag = _hours(facts.newest_position, facts.newest_track) if facts.newest_track else None
        stuck = lag is None or lag > config.HEALTH_STATE_JOB_LAG_HOURS
        if lag is None:
            detail = "No ship tracks yet although positions exist."
        elif lag < 1 / 60:
            detail = "Tracks are up to date with the newest position."
        else:
            detail = (f"Newest track is {age_text(lag)} behind the newest position "
                      f"(limit {config.HEALTH_STATE_JOB_LAG_HOURS} h).")
        checks.append(Check("State job running", FAIL if stuck else OK, detail))

    # 4. Hamburg call windows: the database checks each window on its own, but not that a departure comes after
    #    the last berthing; the state job never stores that, so any such row means a bug.
    checks.append(Check("Hamburg call windows", FAIL if facts.impossible_calls else OK,
                        f"{facts.impossible_calls} calls depart before their last berthing."))

    # 5. Storage against Neon's free limit.
    share = facts.database_bytes / config.NEON_STORAGE_BYTES
    level = FAIL if share >= config.HEALTH_DB_FAIL_SHARE else WARN if share >= config.HEALTH_DB_WARN_SHARE else OK
    checks.append(Check("Database size", level,
                        f"{facts.database_bytes / 1e6:,.0f} MB of {config.NEON_STORAGE_BYTES / 1e9:.0f} GB "
                        f"({share:.0%}; Neon also counts history, so its own figure is higher)."))

    # 6. For information: collectors stopped mid-run, and Hamburg calls open suspiciously long.
    killed = sum(1 for s in facts.sessions if s.end_reason is None and not _running(s, now))
    checks.append(Check("Sessions stopped without a reason", INFO,
                        f"{killed} in {days} days (the collector was killed before it could say why)."))
    checks.append(Check("Long-open Hamburg calls", INFO,
                        f"{facts.old_open_calls} calls still open after {config.HEALTH_OPEN_CALL_DAYS} days "
                        f"(may be missed departures)."))
    return checks


def notes_check(last_reviewed: date | None, now: datetime) -> Check:
    """Are the hand-written chokepoint notes still fresh? None means the file could not be read."""
    name = "Chokepoint notes reviewed"
    if last_reviewed is None:
        return Check(name, WARN, "Could not read last_reviewed from risk_zones.json.")
    age = (now.date() - last_reviewed).days
    limit = config.HEALTH_NOTES_MAX_AGE_DAYS
    if age < 0:      # most likely a typo (e.g. 2027), which would otherwise silence this reminder
        return Check(name, WARN, f"last_reviewed {last_reviewed:%d %b %Y} is in the future; check risk_zones.json.")
    days = "day" if age == 1 else "days"
    detail = f"Last reviewed {last_reviewed:%d %b %Y}, {age} {days} ago (limit {limit} days)"
    if age > limit:
        return Check(name, WARN, detail + "; update risk_zones.json.")
    return Check(name, OK, detail + ".")


def read_last_reviewed(path: Path = config.RISK_ZONES_FILE) -> date | None:
    """The notes file's last_reviewed date, or None if the file is missing or not as expected."""
    try:
        return date.fromisoformat(json.loads(path.read_text(encoding="utf-8"))["last_reviewed"])
    except (OSError, ValueError, KeyError, TypeError):
        return None


def report(checks: list[Check], now: datetime) -> str:
    """A short Markdown table. Only our own words and numbers go in here."""
    rows = "\n".join(f"| {c.name} | **{c.level}** | {c.detail} |" for c in checks)
    return (f"## Pipeline health, {now:%d %b %Y %H:%M} UTC\n\n| Check | Result | Details |\n|---|---|---|\n{rows}\n\n"
            f"Read-only check (db/health.py). FAIL or WARN fails this run, so GitHub sends its failed-run email; "
            f"INFO does not.\n")


def publish(text: str) -> None:
    """Print the report, and add it to the GitHub Actions run summary when running there."""
    print(text)
    summary = os.getenv("GITHUB_STEP_SUMMARY")
    if summary:
        with open(summary, "a", encoding="utf-8") as f:
            f.write(text)


def main() -> None:
    import psycopg
    from dotenv import load_dotenv

    load_dotenv(Path(__file__).parent.parent / ".env")
    url = os.getenv("DATABASE_URL", "").strip()
    if not url:
        sys.exit("DATABASE_URL is not set: add it to .env (see .env.example) or to the environment.")
    now = datetime.now(timezone.utc)
    try:
        with psycopg.connect(url, prepare_threshold=None, connect_timeout=10) as conn:
            facts = gather(conn, now)
    except Exception as error:     # noqa: BLE001 - any failure to read is itself the finding
        # Only the error's type: the repository is public, and a database message can name the server.
        checks = [Check("Database reachable", FAIL, f"Could not read the database ({type(error).__name__}).")]
    else:
        checks = judge(facts, now)   # outside the try: a bug here must not look like an unreachable database
    checks.append(notes_check(read_last_reviewed(), now))      # a file check, so it runs whether or not the database does
    publish(report(checks, now))
    if any(c.level in (FAIL, WARN) for c in checks):
        sys.exit(1)


if __name__ == "__main__":
    main()
