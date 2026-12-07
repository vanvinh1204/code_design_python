"""The database password never reaches a log line (any level), an exception or a message.

Covers the v0.6.1 entry points (``apply_migrations``, ``DatabaseManager``) and the
``MigrationSet`` added in v0.7.0. The database is SQLite reached through a URL that
carries a password (``db_fakes.password_url``).
"""

from __future__ import annotations

from urllib.parse import quote, quote_plus

import pytest
from db_fakes import (
    PASSWORD,
    capture_all_logs,
    exception_texts,
    password_url,
    write_revision,
)
from sqlalchemy import text
from sqlalchemy.engine import URL

from core_kit.database import (
    DatabaseManager,
    MigrationSet,
    RedactedDatabaseError,
    apply_migrations,
    init_migration_scaffold,
    mask_database_url,
)
from core_kit.database import migration as migration_module

FORMS = (PASSWORD, quote(PASSWORD, safe=""), quote_plus(PASSWORD))


def assert_no_password(text_: str) -> None:
    for form in FORMS:
        assert form not in text_


def _scaffold(tmp_path):
    init_migration_scaffold(project_dir=tmp_path, script_location="migrations")
    write_revision(
        tmp_path / "migrations" / "versions",
        "001",
        None,
        "op.create_table('items', sa.Column('id', sa.Integer(), primary_key=True))",
    )
    return tmp_path / "migrations"


# -- mask_database_url -----------------------------------------------------------------


def test_mask_database_url_hides_password_and_secret_query_values():
    url = f"postgresql+psycopg://app:{quote(PASSWORD, safe='')}@db.local:5432/parking?sslmode=require&password=q-{quote(PASSWORD, safe='')}"
    masked = mask_database_url(url)

    assert_no_password(masked)
    assert "app:***@db.local:5432/parking" in masked
    assert "sslmode=require" in masked


def test_mask_database_url_never_echoes_an_unparseable_string():
    masked = mask_database_url(f"::not a url {PASSWORD}::")

    assert_no_password(masked)


# -- apply_migrations (v0.6.1 call) ---------------------------------------------------------


def test_apply_migrations_success_logs_masked_url_only(tmp_path, capfd):
    migrations = _scaffold(tmp_path)
    url = password_url(tmp_path / "ok.db")

    with capture_all_logs() as logs:
        apply_migrations(url, script_location=str(migrations), ini_path=str(tmp_path / "alembic.ini"))

    assert "dbuser:***@" in logs.text
    assert_no_password(logs.text)
    out, err = capfd.readouterr()
    assert_no_password(out + err)
    db = DatabaseManager(password_url(tmp_path / "ok.db"))
    with db.session() as session:
        assert session.execute(text("SELECT version_num FROM alembic_version")).scalar() == "001"


def test_apply_migrations_accepts_percent_in_encoded_password(tmp_path):
    # v0.6.1 crashed here: ConfigParser rejected the "%" and quoted the full URL in its error.
    migrations = _scaffold(tmp_path)
    url = password_url(tmp_path / "pct.db", password="100%sure%")

    apply_migrations(url, script_location=str(migrations), ini_path=str(tmp_path / "alembic.ini"))


def test_apply_migrations_driver_failure_keeps_password_out(tmp_path, capfd):
    migrations = _scaffold(tmp_path)
    url = password_url(tmp_path / "missing-dir" / "nowhere" / "x.db")

    with capture_all_logs() as logs, pytest.raises(Exception) as caught:
        apply_migrations(url, script_location=str(migrations), ini_path=str(tmp_path / "alembic.ini"))

    assert "unable to open database file" in str(caught.value)
    assert_no_password(exception_texts(caught.value))
    assert_no_password(logs.text)
    out, err = capfd.readouterr()
    assert_no_password(out + err)


def test_apply_migrations_error_quoting_the_url_is_redacted(tmp_path, monkeypatch, capfd):
    migrations = _scaffold(tmp_path)
    url = password_url(tmp_path / "leak.db")

    def leaking_upgrade(config, revision):
        try:
            raise ConnectionError(f"driver said: cannot reach {url}")
        except ConnectionError as inner:
            raise RuntimeError(f"upgrade failed for {config.get_main_option('sqlalchemy.url')}") from inner

    monkeypatch.setattr(migration_module.command, "upgrade", leaking_upgrade)

    with capture_all_logs() as logs, pytest.raises(RedactedDatabaseError) as caught:
        apply_migrations(url, script_location=str(migrations), ini_path=str(tmp_path / "alembic.ini"))

    assert caught.value.original_type == "RuntimeError"
    assert "upgrade failed for" in str(caught.value) and "***" in str(caught.value)
    assert caught.value.__cause__ is None and caught.value.__context__ is None
    assert_no_password(exception_texts(caught.value))
    assert_no_password(logs.text)
    out, err = capfd.readouterr()
    assert_no_password(out + err)


def test_apply_migrations_error_without_password_keeps_its_type(tmp_path, monkeypatch):
    migrations = _scaffold(tmp_path)

    def failing_upgrade(config, revision):
        raise KeyError("no password here")

    monkeypatch.setattr(migration_module.command, "upgrade", failing_upgrade)

    with pytest.raises(KeyError):
        apply_migrations(
            password_url(tmp_path / "k.db"),
            script_location=str(migrations),
            ini_path=str(tmp_path / "alembic.ini"),
        )


# -- DatabaseManager ---------------------------------------------------------------------------


def test_database_manager_invalid_url_error_has_no_password():
    with pytest.raises(Exception) as caught:
        DatabaseManager(f"postgresql+nosuchdriver://app:{PASSWORD}@db.local/parking")

    assert_no_password(exception_texts(caught.value))


def _password_url_object(db_file, password: str = PASSWORD) -> URL:
    return URL.create("sqlite+pwtest", username="dbuser", password=password, database=str(db_file))


def test_database_manager_url_object_keeps_password_out_of_echo_and_repr(tmp_path, capfd):
    with capture_all_logs() as logs:
        db = DatabaseManager(_password_url_object(tmp_path / "echo.db"), echo=True, pool_size=1)
        try:
            with db.engine.connect() as conn:
                conn.execute(text("SELECT 1"))
            shown = "\n".join([repr(db.engine), str(db.engine.url), repr(db.engine.url), str(db.db_url)])
        finally:
            db.engine.dispose()

    assert "SELECT 1" in logs.text  # echo did log
    assert_no_password(logs.text)
    assert_no_password(shown)
    out, err = capfd.readouterr()
    assert_no_password(out + err)


def test_database_manager_invalid_url_object_error_has_no_password():
    with pytest.raises(Exception) as caught:
        DatabaseManager(URL.create("postgresql+nosuchdriver", username="app", password=PASSWORD, host="db.local"))

    assert_no_password(exception_texts(caught.value))


def test_database_manager_migrate_with_url_object(tmp_path, capfd):
    migrations = _scaffold(tmp_path)
    db = DatabaseManager(_password_url_object(tmp_path / "dmurl.db"))

    with capture_all_logs() as logs:
        db.migrate(script_location=str(migrations), ini_path=str(tmp_path / "alembic.ini"))

    assert "dbuser:***@" in logs.text
    assert_no_password(logs.text)
    out, err = capfd.readouterr()
    assert_no_password(out + err)
    with db.engine.connect() as conn:
        assert conn.execute(text("SELECT version_num FROM alembic_version")).scalar() == "001"
    db.engine.dispose()


def test_database_manager_migrate_with_password_url(tmp_path):
    migrations = _scaffold(tmp_path)
    db = DatabaseManager(password_url(tmp_path / "dm.db"))

    with capture_all_logs() as logs:
        db.migrate(script_location=str(migrations), ini_path=str(tmp_path / "alembic.ini"))

    assert_no_password(logs.text)


# -- MigrationSet ----------------------------------------------------------------------------------


def _bare_set(tmp_path, body: str) -> MigrationSet:
    folder = tmp_path / "bare"
    write_revision(folder / "versions", "a1", None, body)
    return MigrationSet(folder)


def test_migration_set_logs_no_password(tmp_path, capfd):
    migrations = _bare_set(tmp_path, "op.create_table('t', sa.Column('id', sa.Integer(), primary_key=True))")
    url = password_url(tmp_path / "ms.db")

    with capture_all_logs() as logs:
        migrations.status(url)
        migrations.stamp(url, "base")
        migrations.upgrade(url)
        assert migrations.current(url) == "a1"

    assert "a1" in logs.text
    assert_no_password(logs.text)
    out, err = capfd.readouterr()
    assert_no_password(out + err)


def test_migration_set_failure_quoting_the_url_is_redacted(tmp_path, capfd):
    # A revision whose failure message contains the full URL, as a driver error might.
    migrations = _bare_set(
        tmp_path,
        "raise RuntimeError('cannot apply on ' + op.get_bind().engine.url.render_as_string(hide_password=False))",
    )
    url = password_url(tmp_path / "msfail.db")

    with capture_all_logs() as logs, pytest.raises(RedactedDatabaseError) as caught:
        migrations.upgrade(url)

    assert caught.value.original_type == "RuntimeError"
    assert "cannot apply on" in str(caught.value)
    assert_no_password(exception_texts(caught.value))
    assert_no_password(logs.text)
    out, err = capfd.readouterr()
    assert_no_password(out + err)
    # The failed upgrade left nothing behind.
    assert migrations.current(url) is None


def test_migration_set_failure_on_app_connection_is_redacted(tmp_path):
    from sqlalchemy import create_engine

    migrations = _bare_set(
        tmp_path,
        "raise RuntimeError('cannot apply on ' + op.get_bind().engine.url.render_as_string(hide_password=False))",
    )
    engine = create_engine(password_url(tmp_path / "conn.db"))
    try:
        with engine.connect() as conn, pytest.raises(RedactedDatabaseError) as caught:
            migrations.upgrade(conn)
    finally:
        engine.dispose()

    assert_no_password(exception_texts(caught.value))


def test_migration_set_invalid_url_error_has_no_password(tmp_path):
    migrations = _bare_set(tmp_path, "pass")

    with pytest.raises(Exception) as caught:
        migrations.status(f"postgresql+nosuchdriver://app:{PASSWORD}@db.local/parking")

    assert_no_password(exception_texts(caught.value))
