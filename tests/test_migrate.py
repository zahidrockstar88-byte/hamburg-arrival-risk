"""
Checks for db/migrate.py that need no database. Run with:  python -m pytest
The runner must refuse to continue whenever the migration files no longer match what already ran.
"""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).parent.parent))

from db.migrate import Migration, MigrationError, discover, pending  # noqa: E402


def mig(version, sql="SELECT 1;"):
    return Migration(version, f"{version}_test.sql", sql)


def test_the_real_migration_files_are_well_formed():
    migrations = discover()
    assert migrations[0].name == "0001_init.sql"
    assert [m.version for m in migrations] == sorted(m.version for m in migrations)


def test_files_run_in_number_order(tmp_path):
    for name in ("0002_second.sql", "0001_first.sql", "0010_tenth.sql"):
        (tmp_path / name).write_text("SELECT 1;", encoding="utf-8")
    assert [m.name for m in discover(tmp_path)] == ["0001_first.sql", "0002_second.sql", "0010_tenth.sql"]


@pytest.mark.parametrize("names, message", [
    (["1_init.sql"], "NNNN_description"),
    (["0001_Init.sql"], "NNNN_description"),
    (["0001_a.sql", "0001_b.sql"], "share a number"),
])
def test_badly_named_files_are_refused(tmp_path, names, message):
    for name in names:
        (tmp_path / name).write_text("SELECT 1;", encoding="utf-8")
    with pytest.raises(MigrationError, match=message):
        discover(tmp_path)


def test_a_new_database_gets_every_migration():
    files = [mig("0001"), mig("0002")]
    assert pending(files, {}) == files


def test_only_new_files_run_on_an_existing_database():
    files = [mig("0001"), mig("0002")]
    assert pending(files, {"0001": files[0].checksum}) == [files[1]]
    assert pending(files, {m.version: m.checksum for m in files}) == []


def test_editing_a_file_that_already_ran_is_refused():
    ran = mig("0001", "CREATE TABLE a (x int);")
    edited = mig("0001", "CREATE TABLE a (x bigint);")
    with pytest.raises(MigrationError, match="edited after it ran"):
        pending([edited], {"0001": ran.checksum})


def test_a_missing_file_that_already_ran_is_refused():
    with pytest.raises(MigrationError, match="file is missing"):
        pending([mig("0002")], {"0001": mig("0001").checksum, "0002": mig("0002").checksum})


def test_a_new_file_numbered_before_applied_ones_is_refused():
    files = [mig("0001"), mig("0002"), mig("0003")]
    applied = {"0001": files[0].checksum, "0003": files[2].checksum}
    with pytest.raises(MigrationError, match="renumber"):
        pending(files, applied)
