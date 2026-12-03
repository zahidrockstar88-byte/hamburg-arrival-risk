"""
Shared test setup. Database tests need TEST_DATABASE_URL (GitHub Actions starts a throwaway Postgres 16);
without it they are skipped, because this Mac has no Postgres.
"""

import os
import sys
import uuid
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

TEST_DATABASE_URL = os.getenv("TEST_DATABASE_URL", "").strip()


def empty_tables(conn) -> None:
    """Remove every row the app writes, so a database test starts from nothing."""
    conn.execute("TRUNCATE ingest_sessions, ais_static, ais_positions, vessel_tracks, hamburg_calls, vessels")


@pytest.fixture(scope="module")
def schema_connect():
    """
    A new schema in the test database with every migration applied, dropped after the test module.
    Yields a function that opens an autocommit connection to it: statements outside conn.transaction()
    commit at once, so no hidden transaction stays open between tests.
    """
    if not TEST_DATABASE_URL:
        pytest.skip("TEST_DATABASE_URL not set (runs in GitHub Actions)")
    psycopg = pytest.importorskip("psycopg")
    from db.migrate import discover, migrate

    schema = f"test_{uuid.uuid4().hex[:12]}"

    def connect():
        return psycopg.connect(TEST_DATABASE_URL, autocommit=True, options=f"-c search_path={schema}")

    with psycopg.connect(TEST_DATABASE_URL, autocommit=True) as admin:
        admin.execute(f'CREATE SCHEMA "{schema}"')
    try:
        with connect() as conn:
            assert migrate(conn, discover()) == [m.name for m in discover()]
        yield connect
    finally:
        with psycopg.connect(TEST_DATABASE_URL, autocommit=True) as admin:
            admin.execute(f'DROP SCHEMA "{schema}" CASCADE')
