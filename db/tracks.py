"""
db/tracks.py - The state job: runs the port-call state machine on positions the collector stored.

Usage:  python -m db.tracks        (reads DATABASE_URL from the environment or from .env)

For every ship with positions newer than its saved track, it loads the track and its Hamburg calls
(vessel_tracks, hamburg_calls), feeds the new positions through state/job.advance() with the destination
the ship was broadcasting at each moment, and saves the result. The saved track is where the next run
starts, so old positions can be deleted later without losing a ship's history (ADR 0002).

One run is one transaction under an advisory lock: two runs can't overlap, and a failed run changes nothing.
If another run holds the lock, this one stops at once instead of waiting; every statement times out after
STATEMENT_TIMEOUT, so a slow database can't hold up the collect job (and the JSON file it commits).
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

from geo.geofences import load_geofences
from state.job import CallKey, Progress, advance
from state.port_calls import HamburgCall, Sighting, TimeWindow, Track

LOCK_KEY = 2_026_120_201     # any fixed number: only state job runs take this advisory lock
STATEMENT_TIMEOUT = "30s"

SHIPS_WITH_NEW_POSITIONS = """
SELECT p.mmsi FROM ais_positions p LEFT JOIN vessel_tracks t ON t.mmsi = p.mmsi
WHERE t.last_seen IS NULL OR p.ts > t.last_seen
GROUP BY p.mmsi ORDER BY p.mmsi
"""

TRACK = """
SELECT state, area, last_seen, destination, destination_stale, open_call_id, last_call_id
FROM vessel_tracks WHERE mmsi = %s
"""

CALL = """
SELECT berth_earliest, berth_latest, last_berthed, left_berth, depart_earliest, depart_latest
FROM hamburg_calls WHERE id = %s
"""

# Each position with the destination the ship was broadcasting at that moment (its latest voyage-data
# report at or before the position). NULL = no report yet, which the state machine reads as "unknown";
# a report with no destination (stored as NULL) becomes "", so a destination the crew cleared counts.
NEW_SIGHTINGS = """
SELECT p.ts, p.lat, p.lon, p.sog, p.nav_status,
       (SELECT COALESCE(s.destination, '') FROM ais_static s WHERE s.mmsi = p.mmsi AND s.ts <= p.ts
        ORDER BY s.ts DESC LIMIT 1) AS destination
FROM ais_positions p
WHERE p.mmsi = %(mmsi)s AND (%(since)s::timestamptz IS NULL OR p.ts > %(since)s::timestamptz)
ORDER BY p.ts
"""

INSERT_CALL = """
INSERT INTO hamburg_calls (mmsi, berth_earliest, berth_latest, last_berthed, left_berth, depart_earliest, depart_latest)
VALUES (%(mmsi)s, %(berth_earliest)s, %(berth_latest)s, %(last_berthed)s, %(left_berth)s,
        %(depart_earliest)s, %(depart_latest)s)
RETURNING id
"""

UPDATE_CALL = """
UPDATE hamburg_calls SET berth_earliest = %(berth_earliest)s, berth_latest = %(berth_latest)s,
    last_berthed = %(last_berthed)s, left_berth = %(left_berth)s,
    depart_earliest = %(depart_earliest)s, depart_latest = %(depart_latest)s
WHERE id = %(id)s AND mmsi = %(mmsi)s
"""

UPSERT_TRACK = """
INSERT INTO vessel_tracks (mmsi, state, area, last_seen, destination, destination_stale, open_call_id, last_call_id)
VALUES (%(mmsi)s, %(state)s, %(area)s, %(last_seen)s, %(destination)s, %(destination_stale)s,
        %(open_call_id)s, %(last_call_id)s)
ON CONFLICT (mmsi) DO UPDATE SET
    state = EXCLUDED.state, area = EXCLUDED.area, last_seen = EXCLUDED.last_seen,
    destination = EXCLUDED.destination, destination_stale = EXCLUDED.destination_stale,
    open_call_id = EXCLUDED.open_call_id, last_call_id = EXCLUDED.last_call_id
"""


def _window(earliest, latest) -> TimeWindow | None:
    return TimeWindow(earliest, latest) if earliest is not None else None


def load_call(conn, call_id: int | None) -> HamburgCall | None:
    if call_id is None:
        return None
    berth_earliest, berth_latest, last_berthed, left_berth, depart_earliest, depart_latest = (
        conn.execute(CALL, (call_id,)).fetchone())
    return HamburgCall(berthing_window=_window(berth_earliest, berth_latest), last_berthed=last_berthed,
                       left_berth=left_berth, departure_window=_window(depart_earliest, depart_latest))


def load_track(conn, mmsi: int) -> tuple[Track | None, int | None, int | None]:
    """The ship's saved track, with the ids of its open and last call; (None, None, None) if it has none."""
    row = conn.execute(TRACK, (mmsi,)).fetchone()
    if row is None:
        return None, None, None
    state, area, last_seen, destination, stale, open_id, last_id = row
    track = Track(state=state, area=area, last_seen=last_seen, destination=destination,
                  open_call=load_call(conn, open_id), last_call=load_call(conn, last_id), destination_stale=stale)
    return track, open_id, last_id


def load_sightings(conn, mmsi: int, since) -> list[Sighting]:
    rows = conn.execute(NEW_SIGHTINGS, {"mmsi": mmsi, "since": since}).fetchall()
    return [Sighting(ts=ts, lat=lat, lon=lon, sog=sog, nav_status=nav, destination=destination)
            for ts, lat, lon, sog, nav, destination in rows]


def _call_columns(call: HamburgCall) -> dict:
    berth, depart = call.berthing_window, call.departure_window
    return {"berth_earliest": berth.earliest if berth else None, "berth_latest": berth.latest if berth else None,
            "last_berthed": call.last_berthed, "left_berth": call.left_berth,
            "depart_earliest": depart.earliest if depart else None,
            "depart_latest": depart.latest if depart else None}


def save(conn, mmsi: int, progress: Progress) -> None:
    """Write the changed calls and the new track. Saved calls are updated before new ones are inserted,
    so a call that ended in this run is closed before the next one opens (one open call per ship)."""
    ids: dict[CallKey, int] = {}
    def order(key: CallKey) -> tuple[bool, int]:     # saved ids first, then "new-1", "new-2" ... by number
        return (True, int(key.removeprefix("new-"))) if isinstance(key, str) else (False, key)
    saved_first = sorted(progress.calls, key=order)
    for key in saved_first:
        columns = {"mmsi": mmsi, **_call_columns(progress.calls[key])}
        if isinstance(key, int):
            if conn.execute(UPDATE_CALL, {**columns, "id": key}).rowcount != 1:
                raise RuntimeError(f"Hamburg call {key} of ship {mmsi} is missing")
            ids[key] = key
        else:
            ids[key] = conn.execute(INSERT_CALL, columns).fetchone()[0]
    track = progress.track
    conn.execute(UPSERT_TRACK, {
        "mmsi": mmsi, "state": track.state, "area": track.area, "last_seen": track.last_seen,
        "destination": track.destination, "destination_stale": track.destination_stale,
        "open_call_id": ids.get(progress.open_key, progress.open_key),
        "last_call_id": ids.get(progress.last_key, progress.last_key)})


def run(conn, fences=None) -> dict | None:
    """Bring every ship's track up to date. Returns counts for the log, or None if another run is busy."""
    fences = fences if fences is not None else load_geofences()
    counts = {"ships": 0, "sightings": 0, "calls": 0}
    with conn.transaction():
        if not conn.execute("SELECT pg_try_advisory_xact_lock(%s)", (LOCK_KEY,)).fetchone()[0]:
            return None
        conn.execute("SELECT set_config('statement_timeout', %s, true)", (STATEMENT_TIMEOUT,))
        for (mmsi,) in conn.execute(SHIPS_WITH_NEW_POSITIONS).fetchall():
            track, open_id, last_id = load_track(conn, mmsi)
            sightings = load_sightings(conn, mmsi, track.last_seen if track else None)
            progress = advance(track, open_id, last_id, sightings, fences)
            if progress.track is None:
                continue
            save(conn, mmsi, progress)
            counts["ships"] += 1
            counts["sightings"] += len(sightings)
            counts["calls"] += len(progress.calls)
    return counts


def main() -> None:
    import psycopg
    from dotenv import load_dotenv

    load_dotenv(Path(__file__).parent.parent / ".env")
    url = os.getenv("DATABASE_URL", "").strip()
    if not url:
        sys.exit("DATABASE_URL is not set: add it to .env (see .env.example) or to the environment.")
    with psycopg.connect(url, autocommit=True, prepare_threshold=None, connect_timeout=10) as conn:
        counts = run(conn)
    if counts is None:
        print("State job: another run is busy; skipping this one (the next run catches up).")
        return
    print(f"State job: {counts['ships']} ships brought up to date from {counts['sightings']} new positions; "
          f"{counts['calls']} Hamburg calls created or changed.")


if __name__ == "__main__":
    main()
