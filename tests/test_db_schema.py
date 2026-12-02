"""
Checks the real schema against a real Postgres. Run with:  python -m pytest
Needs TEST_DATABASE_URL (GitHub Actions starts a throwaway Postgres 16 for it); skipped otherwise,
because this Mac has no Postgres. Each run works in its own new schema and drops it afterwards.
"""

import os
import re
import sys
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

URL = os.getenv("TEST_DATABASE_URL", "").strip()
pytestmark = pytest.mark.skipif(not URL, reason="TEST_DATABASE_URL not set (runs in GitHub Actions)")

psycopg = pytest.importorskip("psycopg")
from psycopg import errors  # noqa: E402

from db.migrate import discover, migrate  # noqa: E402
from geo.geofences import KIND_PRIORITY  # noqa: E402
from state import port_calls  # noqa: E402

T = datetime(2026, 11, 14, 1, 43, 51, tzinfo=timezone.utc)
STATES = (port_calls.AT_SEA, port_calls.WAITING, port_calls.IN_ANOTHER_PORT, port_calls.RIVER,
          port_calls.PORT_AREA, port_calls.BERTHED)


@pytest.fixture(scope="module")
def conn():
    schema = f"test_{uuid.uuid4().hex[:12]}"
    with psycopg.connect(URL, autocommit=True) as admin:
        admin.execute(f'CREATE SCHEMA "{schema}"')
    try:
        # autocommit: every statement outside conn.transaction() commits at once, so no hidden
        # transaction stays open between tests and each test's transaction() is a real one.
        with psycopg.connect(URL, autocommit=True, options=f"-c search_path={schema}") as c:
            assert migrate(c, discover()) == [m.name for m in discover()]
            yield c
    finally:
        with psycopg.connect(URL, autocommit=True) as admin:
            admin.execute(f'DROP SCHEMA "{schema}" CASCADE')


def assert_rejected(conn, error, sql, params=()):
    """The statement must fail with the given error. It is rolled back, so later checks start clean."""
    with pytest.raises(error):
        with conn.transaction():
            conn.execute(sql, params)


def allowed_words(conn, table, column):
    """The words a CHECK (column IN (...)) constraint allows, read back from the database."""
    rows = conn.execute("SELECT pg_get_constraintdef(oid) FROM pg_constraint"
                        " WHERE conrelid = %s::regclass AND contype = 'c'", (table,)).fetchall()
    definition = next(d for (d,) in rows if re.search(rf"\b{column}\b", d) and "ANY" in d)
    return set(re.findall(r"'([^']*)'", definition))


@pytest.fixture(scope="module")
def ship(conn):
    with conn.transaction():
        conn.execute("INSERT INTO vessels (mmsi, name, first_seen, last_seen) VALUES (477157800, %s, %s, %s)",
                     ("COSCO SHIPPING LEO", T, T))
    return 477157800


def test_running_again_applies_nothing(conn):
    assert migrate(conn, discover()) == []


def test_every_table_exists(conn):
    rows = conn.execute("SELECT table_name FROM information_schema.tables WHERE table_schema = current_schema()")
    assert {r[0] for r in rows} == {"schema_migrations", "vessels", "ais_positions", "ais_static",
                                     "hamburg_calls", "vessel_tracks"}


def test_track_states_and_areas_match_the_python_code(conn):
    assert allowed_words(conn, "vessel_tracks", "state") == set(STATES)
    assert allowed_words(conn, "vessel_tracks", "area") == set(KIND_PRIORITY)


def test_a_track_can_only_point_at_its_own_ships_calls(conn, ship):
    with conn.transaction():
        conn.execute("INSERT INTO vessels (mmsi, first_seen, last_seen) VALUES (211000002, %s, %s)", (T, T))
        other_call = conn.execute("INSERT INTO hamburg_calls (mmsi, last_berthed) VALUES (211000002, %s)"
                                  " RETURNING id", (T,)).fetchone()[0]
    assert_rejected(conn, errors.ForeignKeyViolation,
                    "INSERT INTO vessel_tracks (mmsi, state, last_seen, open_call_id) VALUES (%s, 'berthed', %s, %s)",
                    (ship, T, other_call))


@pytest.mark.parametrize("latest", [
    datetime(2026, 11, 14, 10, 53, 10, tzinfo=timezone.utc),    # COSCO SHIPPING LEO's berthing window, 9.16 h
    T + timedelta(hours=9, seconds=18),                          # exactly 9.005 h: a half must round the same way
])
def test_berthing_precision_matches_the_state_machine(conn, ship, latest):
    window = port_calls.TimeWindow(T, latest)
    with conn.transaction():
        row = conn.execute(
            "INSERT INTO hamburg_calls (mmsi, berth_earliest, berth_latest, last_berthed) VALUES (%s, %s, %s, %s)"
            " RETURNING id, berth_precision_h, depart_precision_h",
            (ship, window.earliest, window.latest, window.latest)).fetchone()
        assert float(row[1]) == window.precision_h and row[2] is None
        conn.execute("DELETE FROM hamburg_calls WHERE id = %s", (row[0],))


def test_a_ship_has_at_most_one_open_hamburg_call(conn, ship):
    sql = "INSERT INTO hamburg_calls (mmsi, last_berthed) VALUES (%s, %s)"
    with pytest.raises(errors.UniqueViolation):
        with conn.transaction():
            conn.execute(sql, (ship, T))
            conn.execute(sql, (ship, T))


@pytest.mark.parametrize("sql, params", [
    ("INSERT INTO ais_positions (mmsi, ts, lat, lon) VALUES (477157800, %s, 95, 9.9)", (T,)),         # latitude
    ("INSERT INTO ais_positions (mmsi, ts, lat, lon, sog) VALUES (477157800, %s, 53.5, 9.9, 102.3)", (T,)),  # 102.3 = n/a
    ("INSERT INTO ais_positions (mmsi, ts, lat, lon, nav_status) VALUES (477157800, %s, 53.5, 9.9, 16)", (T,)),
    ("INSERT INTO hamburg_calls (mmsi, berth_earliest, berth_latest, last_berthed)"
     " VALUES (477157800, %s, %s, %s)", (T, T.replace(hour=0), T)),                                     # window reversed
    ("INSERT INTO hamburg_calls (mmsi, berth_earliest, last_berthed) VALUES (477157800, %s, %s)", (T, T)),  # half a window
])
def test_impossible_values_are_rejected(conn, ship, sql, params):
    assert_rejected(conn, errors.CheckViolation, sql, params)


def test_reports_need_a_known_ship(conn):
    assert_rejected(conn, errors.ForeignKeyViolation,
                    "INSERT INTO ais_positions (mmsi, ts, lat, lon) VALUES (211000001, %s, 53.5, 9.9)", (T,))
