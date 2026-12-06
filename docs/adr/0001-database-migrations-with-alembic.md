# Database Migrations with Alembic

Status: accepted

## Context & Decision

Core applications built with `core_kit` span both web backends (FastAPI) and desktop applications (PySide6). Previously, the database layer relied solely on SQLAlchemy's `create_tables()`, which cannot alter or migrate existing tables without schema recreation.

We decided to adopt **Alembic** as the official database migration engine, providing both standard CLI configuration templates and a programmatic execution API (`apply_migrations` and `DatabaseManager.migrate()`). The environment configuration explicitly enables SQLite batch mode (`render_as_batch=True`) and dynamically resolves asset locations for packaged desktop executables (`sys.frozen`).

## Considered Options

- **SQLAlchemy `create_tables` only**: Simple and zero extra dependencies, but impossible to evolve schemas or add/alter columns without data loss.
- **Custom SQL migration script runner**: Lightweight, but requires manual tracking of revision graphs, fails to autogenerate schema diffs from ORM models, and reinvents transaction rollbacks.
- **Alembic CLI only**: Industry standard, but unusable inside packaged desktop applications (PySide6 executables) where end-users cannot and should not run terminal commands.

## Consequences

- Applications can automatically upgrade their schema to `head` during startup with a single call to `db_manager.migrate()`.
- Desktop SQLite databases can safely alter, add, and drop columns through Alembic's batch mode.
- Each downstream application maintains its own version history under its own repository, avoiding shared-library migration conflicts.

## Update (2026-11-07)

Packaged-executable detection is no longer tied to `sys.frozen` (PyInstaller). `resolve_script_location` now uses `core_kit.utils.paths`: it looks in the **Bundle Dir**, then the **App Dir**, then the CWD, and recognises Nuitka standalone/onefile builds (produced by `corekit build`) as well as PyInstaller.

## Update (2026-12-06): `MigrationSet`, Version Table per app, no password in logs

Two Smart Parking apps share one PostgreSQL database, have no SQLAlchemy models, must bring running databases under Alembic, and must group their own adoption SQL with Alembic's steps in one transaction. The `env.py`-based path (`apply_migrations`) cannot do this: the scaffolded `env.py` imports `core_kit`'s `Base`, opens its own connection from a URL, and always uses `alembic_version`.

`core_kit` 0.7.0 adds `MigrationSet`, which drives Alembic's `EnvironmentContext` directly (the same step builders `alembic.command.upgrade`/`stamp` use) instead of loading `env.py`. Consequences:

- A Migration Set is only its `versions/` folder; `env.py`/`alembic.ini` are ignored, so it needs no model and no `Base`. Autogenerate stays available through the `env.py` path (`create_migration`).
- Each app names its Version Table (`version_table=`, default `alembic_version`).
- Every operation takes a bind (`Connection`, `Engine` or URL). A connection already in a transaction is joined and never committed, so the app owns the transaction boundary.
- `status()` / `current()` / `head()` read the revision without running anything; `stamp()` records a revision without running migrations.
- The folder is resolved with `resolve_script_location` (Bundle Dir, App Dir, CWD), as before.
- `MigrationSet` relies on two private `ScriptDirectory` methods (`_upgrade_revs`, `_stamp_revs`), the same ones `alembic.command` uses; the tests cover them, so an Alembic upgrade that changes them fails the suite.

The database password must never reach a log line or an exception message: `apply_migrations` logged the full URL in 0.6.x. All migration entry points now log the URL masked (or not at all, in `MigrationSet`), escape `%` for Alembic's ConfigParser, and replace any exception whose text contains the password with `RedactedDatabaseError`, which drops the original exception so no traceback printer can show it.
