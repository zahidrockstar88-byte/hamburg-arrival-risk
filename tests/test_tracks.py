"""
Checks the state job (db/tracks.py) against a real Postgres. Run with:  python -m pytest
Needs TEST_DATABASE_URL (see tests/conftest.py); skipped otherwise, because this Mac has no Postgres.
"""

import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from conftest import TEST_DATABASE_URL

pytestmark = pytest.mark.skipif(not TEST_DATABASE_URL, reason="TEST_DATABASE_URL not set (runs in GitHub Actions)")

from db.tracks import LOCK_KEY, run  # noqa: E402

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "cosco_shipping_leo.json").read_text(encoding="utf-8"))
MMSI = int(FIXTURE["mmsi"])
COSCO = [{**r, "ts": datetime.fromisoformat(r["ts"])} for r in FIXTURE["sightings"]]
T0 = datetime(2026, 12, 1, tzinfo=timezone.utc)
RIVER, BERTH, BIGHT = (53.86, 9.04), (53.5308, 9.9528), (54.20, 6.97)


def at(hours, where, sog=12.0, nav=0):
    return {"ts": T0 + timedelta(hours=hours), "lat": where[0], "lon": where[1], "sog": sog, "nav_status": nav}


def moored(hours):
    return at(hours, BERTH, sog=0.0, nav=5)


@pytest.fixture
def conn(schema_connect):
    with schema_connect() as c:
        empty(c)
        yield c


def empty(conn):
    conn.execute("TRUNCATE ingest_sessions, ais_static, ais_positions, vessel_tracks, hamburg_calls, vessels")
    conn.execute("INSERT INTO vessels (mmsi, name, first_seen, last_seen) VALUES (%s, 'COSCO SHIPPING LEO', %s, %s)",
                 (MMSI, datetime(2026, 11, 1, tzinfo=timezone.utc), datetime(2026, 12, 31, tzinfo=timezone.utc)))


def destination(conn, ts, text):
    conn.execute("INSERT INTO ais_static (mmsi, ts, destination) VALUES (%s, %s, %s)", (MMSI, ts, text))


def store(conn, sightings):
    with conn.cursor() as cur:
        cur.executemany("INSERT INTO ais_positions (mmsi, ts, lat, lon, sog, nav_status)"
                        " VALUES (%(mmsi)s, %(ts)s, %(lat)s, %(lon)s, %(sog)s, %(nav_status)s)",
                        [{**s, "mmsi": MMSI} for s in sightings])


def snapshot(conn):
    """Everything the job saved, with call ids replaced by their order, so two databases can be compared."""
    calls = conn.execute("SELECT id, berth_earliest, berth_latest, berth_precision_h, last_berthed, left_berth,"
                         " depart_earliest, depart_latest, depart_precision_h FROM hamburg_calls ORDER BY id").fetchall()
    order = {row[0]: n for n, row in enumerate(calls)}
    track = conn.execute("SELECT state, area, last_seen, destination, destination_stale, open_call_id, last_call_id"
                         " FROM vessel_tracks WHERE mmsi = %s", (MMSI,)).fetchone()
    return [row[1:] for row in calls], (*track[:5], order.get(track[5]), order.get(track[6]))


def test_cosco_ends_with_one_finished_call_and_a_stale_destination(conn):
    destination(conn, COSCO[0]["ts"], "DE HAM")
    store(conn, COSCO)
    assert run(conn) == {"ships": 1, "sightings": len(COSCO), "calls": 1}
    calls, track = snapshot(conn)
    assert [(float(c[2]), float(c[7])) for c in calls] == [(9.16, 20.47)]
    assert track == ("at sea", None, COSCO[-1]["ts"], "DE HAM", True, None, 0)


def test_running_again_with_nothing_new_changes_nothing(conn):
    destination(conn, COSCO[0]["ts"], "DE HAM")
    store(conn, COSCO)
    run(conn)
    before = snapshot(conn)
    assert run(conn) == {"ships": 0, "sightings": 0, "calls": 0}
    assert snapshot(conn) == before


def test_split_across_two_runs_saves_exactly_what_one_run_saves(conn):
    destination(conn, COSCO[0]["ts"], "DE HAM")
    store(conn, COSCO)
    run(conn)
    one_run = snapshot(conn)

    empty(conn)
    destination(conn, COSCO[0]["ts"], "DE HAM")
    store(conn, COSCO[:6])                      # the first run stops while COSCO is berthed in Hamburg
    run(conn)
    assert snapshot(conn)[1][0] == "berthed"
    store(conn, COSCO[6:])
    run(conn)
    assert snapshot(conn) == one_run


def test_a_saved_call_can_close_and_a_new_one_open_in_the_same_run(conn):
    destination(conn, T0, "DEHAM")
    store(conn, [at(0, RIVER), moored(3)])
    run(conn)                                   # saved: one open call
    store(conn, [at(30, BIGHT), at(60, RIVER), moored(64)])
    run(conn)                                   # closes the saved call, opens a second one
    calls, track = snapshot(conn)
    assert len(calls) == 2
    assert calls[0][6] is not None and calls[1][6] is None      # first departed, second still open
    assert track[0] == "berthed" and track[5:] == (1, 0)          # open = second call, last = first


def test_a_ship_already_berthed_when_first_seen_has_no_berthing_window(conn):
    destination(conn, T0, "DEHAM")
    store(conn, [moored(0), moored(5), at(20, BIGHT)])
    run(conn)
    calls, track = snapshot(conn)
    assert calls[0][:3] == (None, None, None) and calls[0][6] is not None
    assert track[4] is True                     # left Hamburg still saying Hamburg


def test_each_position_gets_the_destination_broadcast_at_that_moment(conn):
    destination(conn, T0, "DEHAM")
    destination(conn, T0 + timedelta(hours=25), "NLRTM")          # new destination after leaving
    store(conn, [at(0, RIVER), moored(3), at(20, BIGHT)])
    run(conn)
    assert snapshot(conn)[1][3:5] == ("DEHAM", True)              # stale: left, still says Hamburg
    store(conn, [at(30, BIGHT)])
    run(conn)
    assert snapshot(conn)[1][3:5] == ("NLRTM", False)


def test_a_destination_the_crew_cleared_is_not_kept(conn):
    destination(conn, T0, "DEHAM")
    destination(conn, T0 + timedelta(hours=25), None)            # report with an empty destination
    store(conn, [at(0, RIVER), moored(3), at(20, BIGHT), at(30, BIGHT)])
    run(conn)
    assert snapshot(conn)[1][3:5] == ("", False)


def test_a_second_run_while_one_is_busy_stops_at_once(conn, schema_connect):
    store(conn, [at(0, RIVER)])
    with schema_connect() as other, other.transaction():
        other.execute("SELECT pg_advisory_xact_lock(%s)", (LOCK_KEY,))
        assert run(conn) is None
    assert run(conn) == {"ships": 1, "sightings": 1, "calls": 0}
