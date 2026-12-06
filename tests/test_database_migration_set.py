"""MigrationSet (v0.7.0): stamp, per-app Version Table, status without running anything,
app-owned connection/transaction, no env.py / no core_kit Base, packaged-exe folder lookup.

Runs on SQLite files, like test_database_migration.py.
"""

from __future__ import annotations

import sys

import pytest
from db_fakes import transactional_ddl, write_revision
from sqlalchemy import create_engine, inspect, text
from sqlalchemy.engine import make_url

from core_kit.database import DEFAULT_VERSION_TABLE, MigrationSet, MigrationStatus
from core_kit.utils import paths

CREATE_ITEMS = "op.create_table('items', sa.Column('id', sa.Integer(), primary_key=True))"
ADD_NAME = "op.add_column('items', sa.Column('name', sa.String(50), nullable=True))"


def make_set(folder, *, version_table: str = DEFAULT_VERSION_TABLE) -> MigrationSet:
    versions = folder / "versions"
    write_revision(versions, "001", None, CREATE_ITEMS, downgrade_body="op.drop_table('items')")
    write_revision(versions, "002", "001", ADD_NAME)
    # Present on purpose: MigrationSet must not load env.py (it would need core_kit's Base).
    (folder / "env.py").write_text("raise RuntimeError('env.py must not be loaded')\n", encoding="utf-8")
    return MigrationSet(folder, version_table=version_table)


def tables(url: str) -> set[str]:
    engine = create_engine(url)
    try:
        return set(inspect(engine).get_table_names())
    finally:
        engine.dispose()


def columns(url: str, table: str) -> set[str]:
    engine = create_engine(url)
    try:
        return {c["name"] for c in inspect(engine).get_columns(table)}
    finally:
        engine.dispose()


@pytest.fixture
def url(tmp_path) -> str:
    return f"sqlite:///{tmp_path / 'app.db'}"


# -- head / status / current: nothing runs, nothing is written -----------------------------------


def test_head_reads_revision_files_only(tmp_path):
    assert make_set(tmp_path / "m").head() == "002"


def test_head_of_empty_set_is_none(tmp_path):
    (tmp_path / "empty" / "versions").mkdir(parents=True)

    assert MigrationSet(tmp_path / "empty").head() is None


def test_status_of_empty_database_writes_nothing(tmp_path, url):
    migrations = make_set(tmp_path / "m")

    status = migrations.status(url)

    assert status == MigrationStatus(current=None, head="002", has_version_table=False, current_is_known=True)
    assert status.needs_upgrade and not status.is_up_to_date and not status.is_ahead
    assert migrations.current(url) is None
    assert tables(url) == set()


def test_status_after_upgrade_is_up_to_date(tmp_path, url):
    migrations = make_set(tmp_path / "m")

    migrations.upgrade(url)
    status = migrations.status(url)

    assert status.current == "002" and status.head == "002" and status.has_version_table
    assert status.is_up_to_date and not status.needs_upgrade
    assert {"items", "alembic_version"} <= tables(url)
    assert "name" in columns(url, "items")


def test_status_reports_revision_unknown_to_the_set(tmp_path, url):
    # An older app opening a database that a newer app has upgraded.
    migrations = make_set(tmp_path / "m")
    migrations.upgrade(url)
    engine = create_engine(url)
    with engine.begin() as conn:
        conn.execute(text("UPDATE alembic_version SET version_num = '999'"))
    engine.dispose()

    status = migrations.status(url)

    assert status.current == "999" and not status.current_is_known
    assert status.is_ahead and not status.needs_upgrade and not status.is_up_to_date


def test_upgrade_to_a_given_revision(tmp_path, url):
    migrations = make_set(tmp_path / "m")

    migrations.upgrade(url, "001")

    assert migrations.current(url) == "001"
    assert "name" not in columns(url, "items")
    assert migrations.status(url).needs_upgrade


# -- stamp ----------------------------------------------------------------------------------------


def test_stamp_existing_tables_runs_no_migration(tmp_path, url):
    migrations = make_set(tmp_path / "m")
    engine = create_engine(url)
    with engine.begin() as conn:
        # A database created before Alembic: items exists, so running 001 would fail.
        conn.execute(text("CREATE TABLE items (id INTEGER PRIMARY KEY, legacy TEXT)"))
    engine.dispose()

    migrations.stamp(url, "001")

    assert migrations.current(url) == "001"
    assert columns(url, "items") == {"id", "legacy"}

    migrations.upgrade(url)

    assert migrations.current(url) == "002"
    assert columns(url, "items") == {"id", "legacy", "name"}


def test_stamp_head(tmp_path, url):
    migrations = make_set(tmp_path / "m")

    migrations.stamp(url)

    assert migrations.status(url).is_up_to_date
    assert tables(url) == {"alembic_version"}


# -- Version Table per app --------------------------------------------------------------------------


def test_custom_version_table_leaves_default_alone(tmp_path, url):
    migrations = make_set(tmp_path / "m", version_table="alembic_version_invoice")

    migrations.upgrade(url)

    assert "alembic_version_invoice" in tables(url)
    assert "alembic_version" not in tables(url)
    assert migrations.status(url).is_up_to_date


def test_two_sets_share_one_database(tmp_path, url):
    parking = make_set(tmp_path / "parking")
    invoice_folder = tmp_path / "invoice"
    write_revision(
        invoice_folder / "versions",
        "inv1",
        None,
        "op.create_table('queue', sa.Column('id', sa.Integer(), primary_key=True))",
    )
    invoice = MigrationSet(invoice_folder, version_table="alembic_version_invoice")

    parking.upgrade(url)
    assert invoice.status(url) == MigrationStatus(
        current=None, head="inv1", has_version_table=False, current_is_known=True
    )
    invoice.upgrade(url)
    parking.upgrade(url)  # nothing left for parking; must not touch invoice's table

    assert parking.current(url) == "002"
    assert invoice.current(url) == "inv1"
    assert {"items", "queue", "alembic_version", "alembic_version_invoice"} <= tables(url)


def test_version_table_must_be_named(tmp_path):
    (tmp_path / "m" / "versions").mkdir(parents=True)

    with pytest.raises(ValueError):
        MigrationSet(tmp_path / "m", version_table=" ")


# -- binds: URL string, URL object, Engine, Connection ----------------------------------------------


@pytest.mark.parametrize("kind", ["str", "url", "engine", "connection"])
def test_every_bind_kind_upgrades_and_commits(tmp_path, url, kind):
    migrations = make_set(tmp_path / "m")
    engine = create_engine(url)
    try:
        if kind == "connection":
            with engine.connect() as conn:
                migrations.upgrade(conn)
                assert not conn.in_transaction()
                assert migrations.current(conn) == "002"
                assert not conn.in_transaction()
        else:
            bind = {"str": url, "url": make_url(url), "engine": engine}[kind]
            migrations.upgrade(bind)
            assert migrations.current(bind) == "002"
    finally:
        engine.dispose()

    assert tables(url) >= {"items", "alembic_version"}


# -- app-owned transaction ----------------------------------------------------------------------------


def test_app_transaction_groups_steps_and_commits_once(tmp_path, url):
    migrations = make_set(tmp_path / "m")
    engine = transactional_ddl(create_engine(url))
    try:
        with engine.begin() as conn:
            conn.execute(text("CREATE TABLE items (id INTEGER PRIMARY KEY)"))  # the app's own step
            migrations.stamp(conn, "001")
            migrations.upgrade(conn)
            assert conn.in_transaction()  # still the app's transaction
    finally:
        engine.dispose()

    assert migrations.current(url) == "002"
    assert "name" in columns(url, "items")


def test_app_transaction_rolls_back_every_step(tmp_path, url):
    migrations = make_set(tmp_path / "m")
    engine = transactional_ddl(create_engine(url))
    try:
        with pytest.raises(RuntimeError, match="app step failed"), engine.begin() as conn:
            conn.execute(text("CREATE TABLE items (id INTEGER PRIMARY KEY)"))
            migrations.stamp(conn, "001")
            migrations.upgrade(conn)
            raise RuntimeError("app step failed")
    finally:
        engine.dispose()

    # Not even the Version Table is left.
    assert tables(url) == set()


def test_failing_revision_rolls_back_the_whole_upgrade(tmp_path, url):
    folder = tmp_path / "m"
    write_revision(folder / "versions", "001", None, CREATE_ITEMS)
    write_revision(folder / "versions", "002", "001", "raise RuntimeError('revision 002 broken')")
    migrations = MigrationSet(folder)
    engine = transactional_ddl(create_engine(url))
    try:
        with pytest.raises(RuntimeError, match="revision 002 broken"):
            migrations.upgrade(engine)
    finally:
        engine.dispose()

    assert tables(url) == set()


# -- folder lookup and independence from core_kit's Base ----------------------------------------------


def test_missing_folder_is_reported(tmp_path):
    with pytest.raises(FileNotFoundError):
        MigrationSet(tmp_path / "nope")


def test_folder_next_to_packaged_exe_is_found(tmp_path, monkeypatch, url):
    exe_dir = tmp_path / "dist" / "App"
    make_set(exe_dir / "migrations")
    work_dir = tmp_path / "elsewhere"
    work_dir.mkdir()
    monkeypatch.chdir(work_dir)
    monkeypatch.setattr(paths, "_nuitka_compiled", lambda: None)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.delattr(sys, "_MEIPASS", raising=False)
    monkeypatch.setattr(sys, "executable", str(exe_dir / "App.exe"))

    migrations = MigrationSet("migrations")

    assert migrations.script_location == exe_dir / "migrations"
    migrations.upgrade(url)
    assert migrations.current(url) == "002"


def test_does_not_touch_core_kit_base_metadata(tmp_path, url):
    from core_kit.database import Base

    before = set(Base.metadata.tables)
    make_set(tmp_path / "m").upgrade(url)

    assert set(Base.metadata.tables) == before
