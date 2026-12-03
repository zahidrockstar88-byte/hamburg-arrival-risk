"""
Checks for db/read.py. Run with:  python -m pytest
The split runs anywhere; the query needs TEST_DATABASE_URL (see tests/conftest.py).
"""

from datetime import datetime, timezone

import pytest

from conftest import TEST_DATABASE_URL, empty_tables
from db.read import ships_that_left_hamburg, split_left_hamburg


def test_ships_that_left_hamburg_are_split_off_while_their_destination_is_unchanged():
    ships = [{"mmsi": "477157800", "destination": "DE HAM"}, {"mmsi": "211000001", "destination": "DEHAM"},
             {"mmsi": "211000002", "destination": "DEHAM"}]
    left = {"477157800": "DE HAM", "211000002": "HAMBURG"}        # 211000002 has typed a new destination since
    still, gone = split_left_hamburg(ships, left)
    assert [s["mmsi"] for s in gone] == ["477157800"]
    assert [s["mmsi"] for s in still] == ["211000001", "211000002"]


def test_without_a_database_nothing_is_split_off():
    ships = [{"mmsi": "477157800", "destination": "DE HAM"}]
    assert split_left_hamburg(ships, {}) == (ships, [])


@pytest.mark.skipif(not TEST_DATABASE_URL, reason="TEST_DATABASE_URL not set (runs in GitHub Actions)")
def test_the_query_returns_only_stale_destinations(schema_connect):
    t = datetime(2026, 12, 1, tzinfo=timezone.utc)
    with schema_connect() as conn:
        empty_tables(conn)
        for mmsi in (477157800, 211000001):
            conn.execute("INSERT INTO vessels (mmsi, first_seen, last_seen) VALUES (%s, %s, %s)", (mmsi, t, t))
        conn.execute("INSERT INTO vessel_tracks (mmsi, state, last_seen, destination, destination_stale)"
                     " VALUES (477157800, 'at sea', %s, 'DE HAM', true), (211000001, 'river', %s, 'DEHAM', false)",
                     (t, t))
        assert ships_that_left_hamburg(conn) == {"477157800": "DE HAM"}
