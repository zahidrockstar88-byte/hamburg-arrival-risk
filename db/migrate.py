"""
db/migrate.py - Apply the SQL files in db/migrations to a Postgres database, in order, once each.

Usage:  python -m db.migrate        (reads DATABASE_URL from the environment or from .env)

Rules (docs/adr/0002):
- Files are named NNNN_description.sql and run in number order.
- Forward only: once a file has run, never edit it; change the schema with a new file. The runner
  stores each file's SHA-256 and stops if an applied file has changed, gone missing, or a new file
  has a lower number than one that already ran.
- The whole run is one transaction under a transaction-level advisory lock. A failing file or two runs
  at the same time leave the database as it was, and this works through Neon's pooled connections.
  Consequence: CREATE INDEX CONCURRENTLY can't be used in a migration file.
- A migration that waits more than LOCK_TIMEOUT for a table lock fails instead of blocking the collector.
- The runner's own ledger table (schema_migrations) is the one schema object created here, not in a file.
"""

from __future__ import annotations

import hashlib
import os
import re
import sys
from dataclasses import dataclass
from pathlib import Path

MIGRATIONS_DIR = Path(__file__).parent / "migrations"
FILE_NAME = re.compile(r"^(\d{4})_[a-z0-9_]+\.sql$")
LOCK_KEY = 2_026_112_501     # any fixed number: only migration runs take this advisory lock
LOCK_TIMEOUT = "10s"

CREATE_LEDGER = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    version     text PRIMARY KEY,
    checksum    text NOT NULL,
    applied_at  timestamptz NOT NULL DEFAULT now()
)
"""


class MigrationError(RuntimeError):
    """The migration files and the database disagree: the message says how."""


@dataclass(frozen=True)
class Migration:
    version: str      # "0001"
    name: str         # "0001_init.sql"
    sql: str

    @property
    def checksum(self) -> str:
        return hashlib.sha256(self.sql.encode("utf-8")).hexdigest()


def discover(directory: Path = MIGRATIONS_DIR) -> list[Migration]:
    """All migration files in number order. Raises MigrationError for a badly named or duplicate file."""
    migrations = []
    for path in sorted(directory.glob("*.sql")):
        match = FILE_NAME.match(path.name)
        if not match:
            raise MigrationError(f"{path.name}: migration files must be named NNNN_description.sql")
        migrations.append(Migration(match.group(1), path.name, path.read_text(encoding="utf-8")))
    versions = [m.version for m in migrations]
    if len(set(versions)) != len(versions):
        raise MigrationError(f"two migration files share a number: {versions}")
    return migrations


def pending(migrations: list[Migration], applied: dict[str, str]) -> list[Migration]:
    """
    The migrations still to run, given {version: checksum} of those already applied.
    Raises MigrationError if the files no longer match what ran.
    """
    files = {m.version: m for m in migrations}
    for version, checksum in applied.items():
        if version not in files:
            raise MigrationError(f"migration {version} ran on this database but its file is missing")
        if files[version].checksum != checksum:
            raise MigrationError(f"{files[version].name} was edited after it ran: add a new migration instead")
    todo = [m for m in migrations if m.version not in applied]
    if todo and applied and todo[0].version < max(applied):
        raise MigrationError(f"{todo[0].name} is numbered before migrations that already ran: renumber it")
    return todo


def migrate(conn, migrations: list[Migration]) -> list[str]:
    """Apply every pending migration in one transaction. Returns the names of the files applied."""
    with conn.transaction():
        conn.execute("SELECT pg_advisory_xact_lock(%s)", (LOCK_KEY,))
        conn.execute("SELECT set_config('lock_timeout', %s, true)", (LOCK_TIMEOUT,))   # true = this transaction only
        conn.execute(CREATE_LEDGER)
        applied = dict(conn.execute("SELECT version, checksum FROM schema_migrations").fetchall())
        todo = pending(migrations, applied)
        for m in todo:
            conn.execute(m.sql)     # no parameters, so a file may hold several statements
            conn.execute("INSERT INTO schema_migrations (version, checksum) VALUES (%s, %s)",
                         (m.version, m.checksum))
    return [m.name for m in todo]


def main() -> None:
    import psycopg
    from dotenv import load_dotenv

    load_dotenv(Path(__file__).parent.parent / ".env")
    url = os.getenv("DATABASE_URL", "").strip()
    if not url:
        sys.exit("DATABASE_URL is not set: add it to .env (see .env.example) or to the environment.")
    with psycopg.connect(url) as conn:
        done = migrate(conn, discover())
    print("Applied: " + ", ".join(done) if done else "Database already up to date.")


if __name__ == "__main__":
    main()
