"""Test helpers for the database migration tests: a SQLite URL that carries a password,
revision files written on the fly, and capture of every log line.

SQLite has no password, and its URL rejects ``user:password@``. The ``sqlite+pwtest``
dialect is pysqlite that accepts and ignores the user and password, so a real SQLite
database can be reached through a URL that contains a password, like a PostgreSQL URL.
"""

from __future__ import annotations

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Optional

from loguru import logger
from sqlalchemy import event
from sqlalchemy.dialects import registry
from sqlalchemy.dialects.sqlite.pysqlite import SQLiteDialect_pysqlite
from sqlalchemy.engine import URL, Engine


class PasswordSQLiteDialect(SQLiteDialect_pysqlite):
    """pysqlite that accepts ``user:password@`` in the URL and ignores it."""

    supports_statement_cache = True

    def create_connect_args(self, url):  # type: ignore[override]
        return super().create_connect_args(url._replace(username=None, password=None))


registry.register("sqlite.pwtest", __name__, "PasswordSQLiteDialect")

# Characters that need URL encoding and ConfigParser escaping (%), plus a word that
# appears nowhere else.
PASSWORD = "Zq9%Pw:d@/x#Secret"


def password_url(db_file: Path, password: str = PASSWORD) -> str:
    """A ``sqlite+pwtest`` URL string for ``db_file`` with ``password`` URL-encoded in it."""
    url = URL.create("sqlite+pwtest", username="dbuser", password=password, database=str(db_file))
    return url.render_as_string(hide_password=False)


def transactional_ddl(engine: Engine) -> Engine:
    """Make pysqlite run DDL inside the transaction (SQLAlchemy's documented recipe).

    By default pysqlite commits before DDL, so a rollback would not undo CREATE TABLE.
    """

    @event.listens_for(engine, "connect")
    def _no_implicit_transactions(dbapi_connection, _record):
        dbapi_connection.isolation_level = None

    @event.listens_for(engine, "begin")
    def _explicit_begin(conn):
        conn.exec_driver_sql("BEGIN")

    return engine


def write_revision(
    versions_dir: Path,
    revision: str,
    down_revision: Optional[str],
    upgrade_body: str,
    *,
    downgrade_body: str = "pass",
) -> None:
    """Write one revision file that uses only ``alembic.op`` and ``sqlalchemy``."""
    versions_dir.mkdir(parents=True, exist_ok=True)
    body = "\n".join("    " + line for line in upgrade_body.strip().splitlines())
    down = "\n".join("    " + line for line in downgrade_body.strip().splitlines())
    (versions_dir / f"{revision}_rev.py").write_text(
        f'''"""revision {revision}"""
from alembic import op
import sqlalchemy as sa

revision = {revision!r}
down_revision = {down_revision!r}
branch_labels = None
depends_on = None


def upgrade() -> None:
{body}


def downgrade() -> None:
{down}
''',
        encoding="utf-8",
    )


class LogCapture:
    """Every line written through loguru and the standard ``logging`` module."""

    def __init__(self) -> None:
        self.loguru: list[str] = []
        self.std: list[str] = []

    @property
    def text(self) -> str:
        return "\n".join(self.loguru + self.std)


class _ListHandler(logging.Handler):
    def __init__(self, sink: list[str]) -> None:
        super().__init__(level=logging.DEBUG)
        self.sink = sink

    def emit(self, record: logging.LogRecord) -> None:
        text = record.getMessage()
        if record.exc_info:
            text += "\n" + logging.Formatter().formatException(record.exc_info)
        self.sink.append(text)


@contextmanager
def capture_all_logs() -> Iterator[LogCapture]:
    """Capture loguru at TRACE (with tracebacks) and the standard root logger at DEBUG."""
    capture = LogCapture()
    sink_id = logger.add(
        lambda message: capture.loguru.append(str(message)),
        level="TRACE",
        format="{level} {message}\n{exception}",
        backtrace=True,
        diagnose=False,
    )
    root = logging.getLogger()
    handler = _ListHandler(capture.std)
    old_level = root.level
    root.addHandler(handler)
    root.setLevel(logging.DEBUG)
    # Alembic's fileConfig may raise these loggers' levels; open them for the capture.
    watched = {name: logging.getLogger(name).level for name in ("alembic", "sqlalchemy", "sqlalchemy.engine")}
    for name in watched:
        logging.getLogger(name).setLevel(logging.DEBUG)
    try:
        yield capture
    finally:
        logger.remove(sink_id)
        root.removeHandler(handler)
        root.setLevel(old_level)
        for name, level in watched.items():
            logging.getLogger(name).setLevel(level)


def exception_texts(exc: BaseException) -> str:
    """str/repr of ``exc`` and of every exception reachable through its cause/context chain,
    plus the formatted traceback as Python would print it."""
    import traceback

    parts: list[str] = []
    seen: set[int] = set()
    pending: list[Optional[BaseException]] = [exc]
    while pending:
        item = pending.pop()
        if item is None or id(item) in seen:
            continue
        seen.add(id(item))
        parts.extend([str(item), repr(item), repr(getattr(item, "args", ()))])
        pending.extend([item.__cause__, item.__context__])
    parts.append("".join(traceback.format_exception(exc)))
    return "\n".join(parts)
