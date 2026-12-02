"""
db/store.py - Writes what the collector hears into Postgres (tables: db/migrations).

The collector keeps one dictionary per ship (collector.handle_message), already cleaned by safety.py.
Every few seconds DatabaseSink.flush() writes the Hamburg-relevant ships that changed:
- the ship's row in vessels (latest name, size and type),
- at most one position per ship per minute (ADR 0002: Neon's free storage limit): the position the
  ship had at the first flush in that minute, filed under the start of the minute,
- a voyage-data row only when the destination, reported ETA or draught changed.

A database problem must never stop the collector or cost the JSON file the dashboard still reads.
DatabaseSink reports errors, drops the connection, and leaves the database alone for a minute before
trying again. Connects and statements time out after 10 seconds, so a hanging database can't freeze
the collector for long either.
"""

from __future__ import annotations

import time
from datetime import datetime

from risk import is_bound_for_hamburg, parse_ais_eta

# Why a listening session ended (ingest_sessions.end_reason; tests check the database allows exactly these).
TIME_UP = "time up"
CONNECTION_LOST = "connection lost"
STOPPED = "stopped"
REFUSED = "refused"
END_REASONS = (TIME_UP, CONNECTION_LOST, STOPPED, REFUSED)

TIMEOUT_S = 10               # connect and statement timeout
RETRY_AFTER_ERROR_S = 60     # leave a failing database alone this long

UPSERT_VESSEL = """
INSERT INTO vessels (mmsi, imo, name, callsign, ship_type, length_m, first_seen, last_seen)
VALUES (%(mmsi)s, %(imo)s, %(name)s, %(callsign)s, %(ship_type)s, %(length_m)s, %(first_seen)s, %(last_seen)s)
ON CONFLICT (mmsi) DO UPDATE SET
    imo       = COALESCE(EXCLUDED.imo, vessels.imo),
    name      = COALESCE(EXCLUDED.name, vessels.name),
    callsign  = COALESCE(EXCLUDED.callsign, vessels.callsign),
    ship_type = COALESCE(EXCLUDED.ship_type, vessels.ship_type),
    length_m  = COALESCE(EXCLUDED.length_m, vessels.length_m),
    last_seen = GREATEST(vessels.last_seen, EXCLUDED.last_seen)
"""

INSERT_POSITION = """
INSERT INTO ais_positions (mmsi, ts, lat, lon, sog, cog, nav_status)
VALUES (%(mmsi)s, %(ts)s, %(lat)s, %(lon)s, %(sog)s, %(cog)s, %(nav_status)s)
ON CONFLICT (mmsi, ts) DO NOTHING
"""

# Casts: compare as the column types (a float draught must be compared as real, or 12.3 never equals 12.3).
# A second change within the same minute is kept by the next report a few minutes later (the "latest"
# row still holds the old values then).
INSERT_STATIC_IF_CHANGED = """
INSERT INTO ais_static (mmsi, ts, destination, eta_reported, draught_m)
SELECT %(mmsi)s::integer, %(ts)s::timestamptz, %(destination)s::text, %(eta)s::timestamptz, %(draught)s::real
WHERE NOT EXISTS (
    SELECT 1 FROM (SELECT destination, eta_reported, draught_m FROM ais_static
                   WHERE mmsi = %(mmsi)s::integer ORDER BY ts DESC LIMIT 1) AS latest
    WHERE latest.destination  IS NOT DISTINCT FROM %(destination)s::text
      AND latest.eta_reported IS NOT DISTINCT FROM %(eta)s::timestamptz
      AND latest.draught_m    IS NOT DISTINCT FROM %(draught)s::real)
ON CONFLICT (mmsi, ts) DO NOTHING
"""


def _time(value) -> datetime | None:
    """A timezone-aware time from the collector's ISO text, or None if missing or unreadable."""
    try:
        ts = datetime.fromisoformat(value) if value else None
    except (TypeError, ValueError):
        return None
    return ts if ts is not None and ts.tzinfo is not None else None


def last_heard(ship: dict) -> datetime | None:
    """When we last heard anything from this ship: its latest position or voyage-data report."""
    return max(filter(None, (_time(ship.get("last_position_utc")), _time(ship.get("last_static_utc")))),
               default=None)


def _heard_at(ship: dict) -> tuple:
    """What identifies the reports we last wrote for a ship: unchanged means nothing new to write."""
    return ship.get("last_position_utc"), ship.get("last_static_utc")


def _to_minute(ts: datetime) -> datetime:
    return ts.replace(second=0, microsecond=0)


def _text(value) -> str | None:
    return value or None      # the collector stores "" for "not sent"; the database stores NULL


def vessel_row(ship: dict) -> dict | None:
    """The vessels row for one ship dictionary, or None if it has no time we could file it under."""
    last_seen = last_heard(ship)
    if last_seen is None:
        return None
    first_seen = _time(ship.get("first_seen_utc")) or last_seen
    return {"mmsi": int(ship["mmsi"]), "imo": ship.get("imo"), "name": _text(ship.get("name")),
            "callsign": _text(ship.get("callsign")), "ship_type": ship.get("ship_type"),
            "length_m": ship.get("length_m"), "first_seen": min(first_seen, last_seen), "last_seen": last_seen}


def position_row(ship: dict) -> dict | None:
    ts = _time(ship.get("last_position_utc"))
    if ship.get("lat") is None or ship.get("lon") is None or ts is None:
        return None
    return {"mmsi": int(ship["mmsi"]), "ts": _to_minute(ts), "lat": ship["lat"], "lon": ship["lon"],
            "sog": ship.get("sog"), "cog": ship.get("cog"), "nav_status": ship.get("nav_status")}


def static_row(ship: dict) -> dict | None:
    ts = _time(ship.get("last_static_utc"))
    if ts is None:
        return None
    return {"mmsi": int(ship["mmsi"]), "ts": _to_minute(ts), "destination": _text(ship.get("destination")),
            "eta": parse_ais_eta(ship.get("eta"), ts), "draught": ship.get("draught_m")}


def _limit_statements(conn) -> None:
    """Statement timeout for the current transaction only (works through Neon's connection pooler)."""
    conn.execute("SELECT set_config('statement_timeout', %s, true)", (f"{TIMEOUT_S}s",))


def save_ships(conn, ships: list[dict]) -> int:
    """Write these ships in one transaction. Returns how many new positions were saved."""
    vessels = [row for row in map(vessel_row, ships) if row]
    filed = {row["mmsi"] for row in vessels}
    positions = [row for row in map(position_row, ships) if row and row["mmsi"] in filed]
    statics = [row for row in map(static_row, ships) if row and row["mmsi"] in filed]
    with conn.transaction(), conn.cursor() as cur:
        _limit_statements(conn)
        if vessels:
            cur.executemany(UPSERT_VESSEL, vessels)
        saved = 0
        if positions:
            cur.executemany(INSERT_POSITION, positions)
            saved = cur.rowcount          # summed over all rows; a second one in the same minute counts 0
        if statics:
            cur.executemany(INSERT_STATIC_IF_CHANGED, statics)
    return saved


def start_session(conn, now: datetime) -> int:
    with conn.transaction():
        _limit_statements(conn)
        return conn.execute("INSERT INTO ingest_sessions (started_at, listened_until) VALUES (%s, %s) RETURNING id",
                            (now, now)).fetchone()[0]


def update_session(conn, session_id: int, now: datetime, messages: int, positions: int,
                   end_reason: str | None = None) -> None:
    with conn.transaction():
        _limit_statements(conn)
        conn.execute("UPDATE ingest_sessions SET listened_until = %s, messages_received = %s,"
                     " positions_saved = %s, end_reason = %s WHERE id = %s",
                     (now, messages, positions, end_reason, session_id))


class DatabaseSink:
    """
    Keeps the database up to date while the collector runs. Every method swallows database errors
    (printing them), so the collector and its JSON file carry on whatever happens to the database.
    """

    def __init__(self, connect, clock=time.monotonic):
        self._connect = connect        # function returning a new psycopg connection
        self._clock = clock
        self._conn = None
        self._retry_at = 0.0           # clock time before which a failed database is left alone
        self._known: set[str] = set()  # ships already in the database: keep following them
        self._known_loaded = False
        self._written: dict[str, tuple] = {}  # mmsi -> _heard_at() of what was last written
        self._session: int | None = None
        self._listening = False        # between start_session and end_session
        self._started: datetime | None = None
        self._messages = 0
        self._positions = 0

    def _db(self):
        if self._conn is None or self._conn.closed:
            self._conn = self._connect()
            if not self._known_loaded:
                self._known = {str(m) for (m,) in self._conn.execute("SELECT mmsi FROM vessels")}
                self._known_loaded = True
        return self._conn

    def _safely(self, what: str, action):
        """Run action(connection); on any failure report it, drop the connection and pause the database."""
        if self._clock() < self._retry_at:
            return None
        try:
            return action(self._db())
        except Exception as error:     # noqa: BLE001 - any database failure must not stop the collector
            print(f"  Database: could not {what} ({type(error).__name__}: {str(error)[:200]}). "
                  f"Will retry in {RETRY_AFTER_ERROR_S} s.")
            if self._conn is not None:
                self._conn.close()
            self._conn = None
            self._retry_at = self._clock() + RETRY_AFTER_ERROR_S
            return None

    def already_written(self, ships: dict) -> None:
        """Ships loaded from the JSON file were written by the run that heard them: don't file them again."""
        for mmsi, ship in ships.items():
            self._written[mmsi] = _heard_at(ship)

    def relevant(self, ship: dict) -> bool:
        """Hamburg-bound now, or followed before (so a ship that has left Hamburg is still seen leaving)."""
        return is_bound_for_hamburg(ship.get("destination")) or ship["mmsi"] in self._known

    def start_session(self, now: datetime) -> None:
        self._messages = self._positions = 0
        self._listening, self._started = True, now
        self._session = self._safely("start a session", lambda conn: start_session(conn, now))

    def flush(self, ships: dict, messages: int, now: datetime) -> None:
        """Write every relevant ship that changed since the last flush, then move the session forward."""
        self._messages = messages
        if self._safely("connect", lambda conn: conn) is None:
            return
        if self._listening and self._session is None:   # the database was down when the session began
            self._session = self._safely("start a session", lambda conn: start_session(conn, self._started))
        changed = [ship for ship in ships.values()
                   if self.relevant(ship) and self._written.get(ship["mmsi"]) != _heard_at(ship)]
        if changed:
            saved = self._safely("save ships", lambda conn: save_ships(conn, changed))
            if saved is None:
                return
            self._positions += saved
            for ship in changed:
                self._written[ship["mmsi"]] = _heard_at(ship)
                self._known.add(ship["mmsi"])
        self._update(now)

    def end_session(self, reason: str, now: datetime) -> None:
        self._update(now, reason)
        self._session, self._listening = None, False

    def _update(self, now: datetime, reason: str | None = None) -> None:
        if self._session is not None:
            self._safely("update the session", lambda conn: update_session(
                conn, self._session, now, self._messages, self._positions, reason))

    def close(self) -> None:
        if self._conn is not None:
            self._conn.close()
