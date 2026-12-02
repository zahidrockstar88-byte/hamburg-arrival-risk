"""
Checks for db/store.py. Run with:  python -m pytest
The row builders run anywhere; the database checks need TEST_DATABASE_URL (see tests/conftest.py).
"""

from datetime import datetime, timezone

import pytest

from conftest import TEST_DATABASE_URL
from db.store import (RETRY_AFTER_ERROR_S, DatabaseSink, last_heard, position_row, save_ships, start_session,
                      static_row, update_session, vessel_row)

NOW = datetime(2026, 12, 2, 12, 0, tzinfo=timezone.utc)
needs_db = pytest.mark.skipif(not TEST_DATABASE_URL, reason="TEST_DATABASE_URL not set (runs in GitHub Actions)")


def ship(mmsi="211000001", at="2026-12-02T11:58:41+00:00", destination="DEHAM", **extra):
    """One ship as collector.handle_message stores it."""
    base = {"mmsi": mmsi, "name": "TEST SHIP", "lat": 54.10, "lon": 7.43, "sog": 0.2, "cog": 90.0,
            "nav_status": 1, "last_position_utc": at, "first_seen_utc": "2026-12-02T11:30:00+00:00",
            "destination": destination, "eta": {"Month": 12, "Day": 3, "Hour": 6, "Minute": 0},
            "ship_type": 71, "imo": 9800001, "callsign": "", "draught_m": 12.3, "length_m": 366,
            "last_static_utc": "2026-12-02T11:50:12+00:00"}
    return {**base, **extra}


# ---------------------------------------------------------------------------
# Row builders (no database)
# ---------------------------------------------------------------------------
def test_positions_are_filed_by_the_minute():
    row = position_row(ship())
    assert row["ts"] == datetime(2026, 12, 2, 11, 58, tzinfo=timezone.utc) and row["mmsi"] == 211000001


def test_a_ship_without_a_position_has_no_position_row_but_still_a_vessel_row():
    no_position = ship(lat=None, last_position_utc=None)
    assert position_row(no_position) is None
    assert vessel_row(no_position)["last_seen"] == datetime(2026, 12, 2, 11, 50, 12, tzinfo=timezone.utc)


def test_empty_text_is_stored_as_null_and_first_seen_never_after_last_seen():
    row = vessel_row(ship(first_seen_utc="2026-12-02T12:30:00+00:00"))
    assert row["callsign"] is None
    assert row["first_seen"] <= row["last_seen"]


def test_unreadable_or_timezone_less_times_count_as_unknown():
    assert last_heard(ship(last_position_utc="garbage", last_static_utc="2026-12-02T11:50:12")) is None


def test_the_reported_eta_gets_its_year_when_the_message_arrived():
    assert static_row(ship())["eta"] == datetime(2026, 12, 3, 6, 0, tzinfo=timezone.utc)
    assert static_row(ship(eta=None))["eta"] is None


# ---------------------------------------------------------------------------
# Database
# ---------------------------------------------------------------------------
@pytest.fixture
def conn(schema_connect):
    with schema_connect() as c:
        c.execute("TRUNCATE ingest_sessions, ais_static, ais_positions, vessel_tracks, hamburg_calls, vessels")
        yield c


def count(conn, table):
    return conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0]


@needs_db
def test_one_position_per_ship_per_minute(conn):
    assert save_ships(conn, [ship()]) == 1
    assert save_ships(conn, [ship(at="2026-12-02T11:58:59+00:00")]) == 0      # same minute
    assert save_ships(conn, [ship(at="2026-12-02T11:59:02+00:00")]) == 1
    assert count(conn, "ais_positions") == 2 and count(conn, "vessels") == 1


@needs_db
def test_voyage_data_is_stored_only_when_it_changes(conn):
    save_ships(conn, [ship()])
    save_ships(conn, [ship(last_static_utc="2026-12-02T11:56:12+00:00")])            # same values, 12.3 m
    assert count(conn, "ais_static") == 1
    save_ships(conn, [ship(last_static_utc="2026-12-02T11:57:12+00:00", draught_m=12.5)])
    save_ships(conn, [ship(last_static_utc="2026-12-02T11:58:12+00:00", destination="NLRTM")])
    assert count(conn, "ais_static") == 3


@needs_db
def test_the_latest_static_details_win_but_missing_ones_keep_the_old_value(conn):
    save_ships(conn, [ship()])
    save_ships(conn, [ship(at="2026-12-02T12:05:00+00:00", name="NEW NAME", imo=None)])
    assert conn.execute("SELECT name, imo, last_seen FROM vessels").fetchone() == (
        "NEW NAME", 9800001, datetime(2026, 12, 2, 12, 5, tzinfo=timezone.utc))


@needs_db
def test_a_session_records_when_and_how_much_was_heard(conn):
    session = start_session(conn, NOW)
    update_session(conn, session, NOW.replace(minute=15), 1200, 30, "time up")
    assert conn.execute("SELECT listened_until, messages_received, positions_saved, end_reason"
                        " FROM ingest_sessions").fetchone() == (NOW.replace(minute=15), 1200, 30, "time up")


@needs_db
def test_the_sink_follows_hamburg_ships_and_keeps_following_them_after_they_leave(conn, schema_connect):
    sink = DatabaseSink(schema_connect)
    sink.start_session(NOW)
    ships = {"211000001": ship(), "211000002": ship(mmsi="211000002", destination="NLRTM")}
    sink.flush(ships, 10, NOW)
    assert count(conn, "vessels") == 1                    # only the Hamburg-bound ship

    # It leaves Hamburg and the crew types a new destination: still followed, to see it go.
    ships["211000001"] = ship(at="2026-12-02T12:10:00+00:00", destination="NLRTM")
    sink.flush(ships, 20, NOW)
    sink.end_session("time up", NOW.replace(minute=15))
    sink.close()
    assert count(conn, "ais_positions") == 2
    assert conn.execute("SELECT messages_received, positions_saved, end_reason FROM ingest_sessions"
                        ).fetchone() == (20, 2, "time up")


@needs_db
def test_ships_loaded_from_the_json_file_are_not_filed_again(conn, schema_connect):
    sink = DatabaseSink(schema_connect)
    ships = {"211000001": ship()}
    sink.already_written(ships)
    sink.flush(ships, 0, NOW)
    sink.close()
    assert count(conn, "vessels") == 0


def test_a_database_that_is_down_never_stops_the_collector_and_is_left_alone_for_a_while(capsys):
    attempts, clock = [], [0.0]

    def no_database():
        attempts.append(clock[0])
        raise OSError("connection refused")
    sink = DatabaseSink(no_database, clock=lambda: clock[0])
    sink.start_session(NOW)
    for second in (5, 10, 30):
        clock[0] = second
        sink.flush({"211000001": ship()}, 5, NOW)
    clock[0] = RETRY_AFTER_ERROR_S + 1
    sink.flush({"211000001": ship()}, 5, NOW)
    sink.end_session("time up", NOW)
    assert attempts == [0.0, RETRY_AFTER_ERROR_S + 1]       # not every 5 seconds
    assert "Will retry" in capsys.readouterr().out
