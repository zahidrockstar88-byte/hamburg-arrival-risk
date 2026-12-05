"""
Checks for db/health.py. Run with:  python -m pytest
The judging rules run anywhere; the database queries need TEST_DATABASE_URL (see tests/conftest.py).
"""

from datetime import datetime, timedelta, timezone

import pytest

from conftest import TEST_DATABASE_URL, empty_tables
from db.health import FAIL, INFO, OK, WARN, Facts, Session, gather, judge, report

NOW = datetime(2026, 12, 7, 7, 23, tzinfo=timezone.utc)


def session(hours_ago, messages=30000, reason="time up"):
    start = NOW - timedelta(hours=hours_ago)
    return Session(start, start + timedelta(minutes=15), reason, messages)


def facts(**changes):
    base = dict(sessions=[session(h) for h in (150, 140, 120, 100, 80, 60, 40, 20, 5)],
                before_window=NOW - timedelta(hours=175), last_session=NOW - timedelta(hours=5),
                newest_position=NOW - timedelta(hours=5), newest_track=NOW - timedelta(hours=5), positions_in_window=200_000,
                old_open_calls=0, impossible_calls=0, database_bytes=120_000_000)
    return Facts(**{**base, **changes})


def level(checks, name):
    return next(c.level for c in checks if c.name == name)


def test_a_healthy_week_passes():
    checks = judge(facts(), NOW)
    assert all(c.level in (OK, INFO) for c in checks)


def test_a_long_gap_or_no_recent_session_fails():
    gap = facts(sessions=[session(150), session(100), session(50)])                  # 50 h since the last one
    assert level(judge(gap, NOW), "Collections happening") == FAIL
    inside = facts(sessions=[session(150), session(110), session(70), session(20)])  # a 40 h gap in the middle
    assert level(judge(inside, NOW), "Collections happening") == FAIL


def test_an_outage_across_the_start_of_the_window_is_seen():
    # Last session 8 days ago, the next one 5.5 days ago: a 60 h hole that starts before the window.
    crossing = facts(before_window=NOW - timedelta(days=8), sessions=[session(132), session(100), session(70),
                                                                       session(40), session(10)])
    assert level(judge(crossing, NOW), "Collections happening") == FAIL


def test_no_session_in_the_window_fails_and_says_when_the_last_was():
    checks = judge(facts(sessions=[], last_session=NOW - timedelta(days=9)), NOW)
    found = next(c for c in checks if c.name == "Collections happening")
    assert found.level == FAIL and "9 days ago" in found.detail


def test_three_empty_sessions_in_a_row_is_an_outage():
    outage = facts(sessions=[session(60), session(40, messages=0), session(20, messages=0), session(5, messages=0)])
    assert level(judge(outage, NOW), "Messages received") == FAIL
    one_bad_run = facts(sessions=[session(60), session(40, messages=0), session(20), session(5)])
    assert level(judge(one_bad_run, NOW), "Messages received") == OK


def test_a_session_still_running_does_not_count_as_empty():
    running = Session(NOW - timedelta(minutes=10), NOW - timedelta(minutes=2), None, 0)
    checks = judge(facts(sessions=[session(60, messages=0), session(40, messages=0), running]), NOW)
    assert level(checks, "Messages received") == OK
    assert "0 in 7 days" in next(c.detail for c in checks if c.name == "Sessions stopped without a reason")


def test_a_departure_before_the_last_berthing_fails():
    assert level(judge(facts(impossible_calls=1), NOW), "Hamburg call windows") == FAIL
    assert level(judge(facts(), NOW), "Hamburg call windows") == OK


def test_a_stuck_state_job_fails():
    stuck = facts(newest_track=NOW - timedelta(hours=40))
    assert level(judge(stuck, NOW), "State job running") == FAIL
    assert level(judge(facts(newest_track=None), NOW), "State job running") == FAIL
    assert level(judge(facts(newest_position=None, newest_track=None), NOW), "State job running") == INFO


def test_database_size_warns_then_fails():
    assert level(judge(facts(database_bytes=750_000_000), NOW), "Database size") == WARN
    assert level(judge(facts(database_bytes=920_000_000), NOW), "Database size") == FAIL


def test_information_lines_never_fail_the_run():
    checks = judge(facts(sessions=[session(30), session(20, reason=None), session(5, reason=None)], old_open_calls=4), NOW)
    assert level(checks, "Sessions stopped without a reason") == INFO
    assert "2 in 7 days" in next(c.detail for c in checks if c.name == "Sessions stopped without a reason")
    assert level(checks, "Long-open Hamburg calls") == INFO


def test_the_report_is_a_markdown_table():
    text = report(judge(facts(), NOW), NOW)
    assert text.startswith("## Pipeline health, 07 Dec 2026 07:23 UTC") and "| Check | Result | Details |" in text


@pytest.mark.skipif(not TEST_DATABASE_URL, reason="TEST_DATABASE_URL not set (runs in GitHub Actions)")
def test_gather_reads_the_real_tables(schema_connect):
    with schema_connect() as conn:
        empty_tables(conn)
        t = NOW - timedelta(hours=5)
        conn.execute("INSERT INTO vessels (mmsi, first_seen, last_seen) VALUES (211000001, %s, %s)", (t, t))
        conn.execute("INSERT INTO ais_positions (mmsi, ts, lat, lon) VALUES (211000001, %s, 54.1, 7.4)", (t,))
        conn.execute("INSERT INTO vessel_tracks (mmsi, state, last_seen) VALUES (211000001, 'at sea', %s)", (t,))
        conn.execute("INSERT INTO hamburg_calls (mmsi, last_berthed) VALUES (211000001, %s)", (NOW - timedelta(days=12),))
        old = NOW - timedelta(days=9)
        conn.execute("INSERT INTO ingest_sessions (started_at, listened_until, end_reason, messages_received)"
                     " VALUES (%s, %s, 'time up', 31000), (%s, %s, 'time up', 29000)",
                     (t, t + timedelta(minutes=15), old, old + timedelta(minutes=15)))
        found = gather(conn, NOW)
    assert found.sessions == [Session(t, t + timedelta(minutes=15), "time up", 31000)]
    assert found.before_window == old and found.last_session == t
    assert found.newest_position == t and found.newest_track == t
    assert found.positions_in_window == 1 and found.old_open_calls == 1 and found.impossible_calls == 0
    assert found.database_bytes > 0
    assert level(judge(found, NOW), "State job running") == OK
