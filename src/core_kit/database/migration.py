from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterator, Optional, TypeVar, Union

from alembic import command
from alembic.config import Config
from alembic.runtime.environment import EnvironmentContext
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from alembic.util import to_tuple
from loguru import logger
from sqlalchemy import create_engine, inspect
from sqlalchemy.engine import URL, Connection, Engine, make_url
from sqlalchemy.pool import NullPool

from core_kit.database._redact import (
    call_redacted,
    mask_database_url,
    safe_error_text,
    url_secrets,
)
from core_kit.utils.paths import app_dir, bundle_dir, is_packaged

DEFAULT_VERSION_TABLE = "alembic_version"

_T = TypeVar("_T")


ALEMBIC_INI_TEMPLATE = """# A generic, single database configuration.

[alembic]
script_location = {script_location}
prepend_sys_path = .
version_path_separator = os
path_separator = os

[loggers]
keys = root,sqlalchemy,alembic

[handlers]
keys = console

[formatters]
keys = generic

[logger_root]
level = WARN
handlers = console
qualname =

[logger_sqlalchemy]
level = WARN
handlers =
qualname = sqlalchemy.engine

[logger_alembic]
level = INFO
handlers =
qualname = alembic

[handler_console]
class = StreamHandler
args = (sys.stderr,)
level = NOTSET
formatter = generic

[formatter_generic]
format = %(levelname)-5.5s [%(name)s] %(message)s
datefmt = %H:%M:%S
"""

ENV_PY_TEMPLATE = '''import sys
from logging.config import fileConfig
from pathlib import Path

from alembic import context
from sqlalchemy import engine_from_config, pool

# Đảm bảo đường dẫn gốc của project có thể import được core_kit và models
project_root = Path(__file__).resolve().parent.parent
if str(project_root) not in sys.path:
    sys.path.insert(0, str(project_root))

from core_kit.database import Base

config = context.config

if config.config_file_name is not None:
    # Giữ các logger đã có của app (mặc định fileConfig tắt hết khi chạy migration trong tiến trình).
    fileConfig(config.config_file_name, disable_existing_loggers=False)

target_metadata = Base.metadata


def run_migrations_offline() -> None:
    """Chạy migration ở chế độ offline (sinh SQL script)."""
    url = config.get_main_option("sqlalchemy.url")
    context.configure(
        url=url,
        target_metadata=target_metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        render_as_batch=True,
    )

    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    """Chạy migration trực tiếp kết nối tới cơ sở dữ liệu."""
    connectable = config.attributes.get("connection", None)

    if connectable is None:
        connectable = engine_from_config(
            config.get_section(config.config_ini_section, {}),
            prefix="sqlalchemy.",
            poolclass=pool.NullPool,
        )

    with connectable.connect() as connection:
        # SQLite cần bật render_as_batch=True để hỗ trợ ALTER TABLE / DROP COLUMN
        is_sqlite = connection.dialect.name == "sqlite"
        context.configure(
            connection=connection,
            target_metadata=target_metadata,
            render_as_batch=is_sqlite,
        )

        with context.begin_transaction():
            context.run_migrations()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
'''

SCRIPT_MAKO_TEMPLATE = '''"""${message}

Revision ID: ${up_revision}
Revises: ${down_revision}
Create Date: ${create_date}

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
${imports if imports else ""}

# revision identifiers, used by Alembic.
revision: str = ${repr(up_revision)}
down_revision: Union[str, None] = ${repr(down_revision)}
branch_labels: Union[str, Sequence[str], None] = ${repr(branch_labels)}
depends_on: Union[str, Sequence[str], None] = ${repr(depends_on)}


def upgrade() -> None:
    ${upgrades if upgrades else "pass"}


def downgrade() -> None:
    ${downgrades if downgrades else "pass"}
'''


def resolve_script_location(script_location: Union[str, Path] = "migrations") -> Path:
    """
    Phân giải đường dẫn thư mục migration script.
    Hỗ trợ cả môi trường phát triển lẫn bản đóng gói (Nuitka standalone/onefile, PyInstaller).
    """
    path_obj = Path(script_location)
    if path_obj.is_absolute() and path_obj.exists():
        return path_obj

    # 1. Bản đóng gói: ưu tiên dữ liệu gom kèm (datas), sau đó tới thư mục chứa exe
    if is_packaged():
        for base in (bundle_dir(), app_dir()):
            candidate = base / path_obj
            if candidate.exists():
                return candidate

    # 2. Kiểm tra đường dẫn tương đối so với thư mục hiện tại (CWD)
    cwd_path = Path.cwd() / path_obj
    if cwd_path.exists():
        return cwd_path.resolve()

    return path_obj.resolve()


def init_migration_scaffold(
    project_dir: Union[str, Path] = ".",
    script_location: str = "migrations",
    overwrite: bool = False,
) -> None:
    """
    Khởi tạo template cấu hình Alembic chuẩn cho dự án.
    Tạo sẵn alembic.ini, env.py (kết nối Base metadata và SQLite batch mode), script.py.mako.
    """
    root = Path(project_dir).resolve()
    migrations_dir = root / script_location
    versions_dir = migrations_dir / "versions"

    migrations_dir.mkdir(parents=True, exist_ok=True)
    versions_dir.mkdir(parents=True, exist_ok=True)

    # 1. Tạo file alembic.ini
    ini_file = root / "alembic.ini"
    if not ini_file.exists() or overwrite:
        ini_content = ALEMBIC_INI_TEMPLATE.format(script_location=script_location)
        ini_file.write_text(ini_content, encoding="utf-8")
        logger.info(f"Đã tạo file cấu hình: {ini_file}")

    # 2. Tạo file env.py
    env_file = migrations_dir / "env.py"
    if not env_file.exists() or overwrite:
        env_file.write_text(ENV_PY_TEMPLATE, encoding="utf-8")
        logger.info(f"Đã tạo file cấu hình môi trường: {env_file}")

    # 3. Tạo file script.py.mako
    mako_file = migrations_dir / "script.py.mako"
    if not mako_file.exists() or overwrite:
        mako_file.write_text(SCRIPT_MAKO_TEMPLATE, encoding="utf-8")
        logger.info(f"Đã tạo file template script: {mako_file}")


def get_alembic_config(
    db_url: Optional[str] = None,
    script_location: Union[str, Path] = "migrations",
    ini_path: Optional[Union[str, Path]] = None,
) -> Config:
    """
    Khởi tạo đối tượng Alembic Config.
    Nếu không có file alembic.ini vật lý, tự động thiết lập cấu hình bộ nhớ để chạy programmatic.
    """
    resolved_script_path = resolve_script_location(script_location)

    if ini_path and Path(ini_path).exists():
        config = Config(str(ini_path))
    else:
        # Tìm file alembic.ini trong thư mục hiện tại hoặc cùng cấp thư mục migrations
        default_ini = resolved_script_path.parent / "alembic.ini"
        if default_ini.exists():
            config = Config(str(default_ini))
        else:
            config = Config()

    # Luôn gán đường dẫn script tuyệt đối đã phân giải
    config.set_main_option("script_location", str(resolved_script_path))

    if db_url:
        # ConfigParser interpolation: a raw "%" (URL-encoded password) must be doubled,
        # otherwise ConfigParser raises an error whose message quotes the whole URL.
        config.set_main_option("sqlalchemy.url", db_url.replace("%", "%%"))

    return config


def apply_migrations(
    db_url: str,
    script_location: Union[str, Path] = "migrations",
    revision: str = "head",
    ini_path: Optional[Union[str, Path]] = None,
) -> None:
    """
    Thực thi migration tự động lên bản revision chỉ định (mặc định 'head').
    Phù hợp gọi khi khởi động ứng dụng Desktop (PySide6) hoặc Web Backend (FastAPI).
    """
    resolved_script_path = resolve_script_location(script_location)
    if not resolved_script_path.exists():
        raise FileNotFoundError(
            f"Không tìm thấy thư mục migration tại: '{resolved_script_path}'. "
            f"Vui lòng chạy 'init_migration_scaffold()' để tạo cấu trúc ban đầu."
        )

    secrets = url_secrets(db_url)
    logger.info(
        f"Đang thực thi database migration [{revision}] cho CSDL: {mask_database_url(db_url)}"
    )

    def _upgrade() -> None:
        config = get_alembic_config(
            db_url=db_url,
            script_location=resolved_script_path,
            ini_path=ini_path,
        )
        command.upgrade(config, revision)

    try:
        call_redacted(secrets, _upgrade)
        logger.info(f"Database migration [{revision}] hoàn tất thành công.")
    except Exception as e:
        logger.error(f"Lỗi khi thực thi database migration: {safe_error_text(e, secrets)}")
        raise


def create_migration(
    message: str,
    db_url: Optional[str] = None,
    script_location: Union[str, Path] = "migrations",
    autogenerate: bool = True,
    ini_path: Optional[Union[str, Path]] = None,
) -> None:
    """
    Tạo một revision migration mới (tự động so sánh model hoặc migration rỗng).
    """
    resolved_script_path = resolve_script_location(script_location)

    def _revision() -> None:
        config = get_alembic_config(
            db_url=db_url,
            script_location=resolved_script_path,
            ini_path=ini_path,
        )
        command.revision(config, message=message, autogenerate=autogenerate)

    logger.info(f"Đang tạo revision migration mới: '{message}'...")
    call_redacted(url_secrets(db_url), _revision)
    logger.info(f"Đã tạo revision '{message}' thành công.")


# ---------------------------------------------------------------------------
# Migration Set: run, stamp and inspect one app's migrations on a connection
# ---------------------------------------------------------------------------

#: What ``MigrationSet`` accepts as a database: a connection the app opened (its open
#: transaction, if any, is joined and never committed), an engine, or a URL.
Bind = Union[Connection, Engine, str, URL]


@dataclass(frozen=True)
class MigrationStatus:
    """Revision of a database compared with the head of a Migration Set.

    ``current`` is None when the Version Table is missing or empty; ``head`` is None
    when the Migration Set has no revision yet.
    """

    current: Optional[str]
    head: Optional[str]
    has_version_table: bool
    current_is_known: bool

    @property
    def is_up_to_date(self) -> bool:
        """The database is exactly at the head of the Migration Set."""
        return self.current == self.head

    @property
    def needs_upgrade(self) -> bool:
        """The database is at a known revision (or none) below the head."""
        return self.current_is_known and self.current != self.head

    @property
    def is_ahead(self) -> bool:
        """The database carries a revision this Migration Set does not know (a newer app wrote it)."""
        return not self.current_is_known


class MigrationSet:
    """One app's Alembic migrations, run on a connection the app controls.

    Only the ``versions/`` folder (and the revision files in it) is used: ``env.py`` and
    ``alembic.ini`` are not loaded, so the set needs no SQLAlchemy model and no
    ``core_kit`` ``Base``. Each app sharing a database picks its own Version Table.

    ``script_location`` is resolved like ``apply_migrations`` does: an absolute path is
    used as is; a relative one is looked up in the Bundle Dir, then the App Dir (next to
    the exe) of a packaged app, then the current directory.

    Every method takes a ``bind``:

    - ``Connection``: used as is. If it is in a transaction (``conn.begin()``,
      ``engine.begin()`` or SQLAlchemy's autobegin), the work joins that transaction and
      nothing is committed or rolled back here, so the app can group several steps (its
      own SQL, ``stamp``, ``upgrade``) and commit or roll back once. Without an open
      transaction, ``upgrade``/``stamp`` begin and commit their own, and the read-only
      methods leave the connection outside any transaction.
    - ``Engine``, URL string or ``sqlalchemy.engine.URL``: one connection is opened;
      ``upgrade``/``stamp`` run in one transaction committed at the end.

    The database password never appears in log lines or exception messages: an error
    whose text would contain it is raised as ``RedactedDatabaseError`` instead.
    """

    def __init__(
        self,
        script_location: Union[str, Path] = "migrations",
        *,
        version_table: str = DEFAULT_VERSION_TABLE,
    ) -> None:
        if not isinstance(version_table, str) or not version_table.strip():
            raise ValueError("version_table phải là tên bảng không rỗng.")
        resolved = resolve_script_location(script_location)
        if not resolved.is_dir():
            raise FileNotFoundError(f"Không tìm thấy thư mục migration tại: '{resolved}'.")
        self.script_location: Path = resolved
        self.version_table: str = version_table
        self._config = Config()
        self._config.set_main_option("script_location", str(resolved).replace("%", "%%"))
        self._config.set_main_option("path_separator", "os")

    def __repr__(self) -> str:
        return f"MigrationSet({str(self.script_location)!r}, version_table={self.version_table!r})"

    # -- read-only -----------------------------------------------------------------

    def head(self) -> Optional[str]:
        """Head revision of the Migration Set; reads the revision files only, no database."""
        return self._script().get_current_head()

    def current(self, bind: Bind) -> Optional[str]:
        """Revision recorded in this set's Version Table; None when missing or empty. Writes nothing."""
        return self._execute(bind, False, self._read_current)

    def status(self, bind: Bind) -> MigrationStatus:
        """Current revision of the database against the head of the set. Runs no migration, writes nothing."""

        def _status(conn: Connection) -> MigrationStatus:
            script = self._script()
            current = self._read_current(conn)
            return MigrationStatus(
                current=current,
                head=script.get_current_head(),
                has_version_table=inspect(conn).has_table(self.version_table),
                current_is_known=current is None or _is_known_revision(script, current),
            )

        return self._execute(bind, False, _status)

    # -- writes --------------------------------------------------------------------

    def upgrade(self, bind: Bind, revision: str = "head") -> None:
        """Run the revisions between the database's current revision and ``revision``."""
        self._execute(bind, True, lambda conn: self._run(conn, "upgrade", revision))

    def stamp(self, bind: Bind, revision: str = "head") -> None:
        """Record ``revision`` in the Version Table without running any migration.

        Used to bring a database whose tables already exist under this Migration Set.
        """
        self._execute(bind, True, lambda conn: self._run(conn, "stamp", revision))

    # -- internals -----------------------------------------------------------------

    def _script(self) -> ScriptDirectory:
        return ScriptDirectory.from_config(self._config)

    def _read_current(self, conn: Connection) -> Optional[str]:
        context = MigrationContext.configure(conn, opts={"version_table": self.version_table})
        return context.get_current_revision()

    def _execute(self, bind: Bind, write: bool, work: Callable[[Connection], _T]) -> _T:
        """Run ``work`` on a connection for ``bind``, keeping the password out of any error."""

        def _with_connection() -> _T:
            with _open_connection(bind, write) as conn:
                return work(conn)

        return call_redacted(_bind_secrets(bind), _with_connection)

    def _run(self, conn: Connection, action: str, revision: str) -> None:
        """Run Alembic's ``upgrade`` or ``stamp`` step on ``conn`` without loading ``env.py``."""
        script = self._script()

        # Same step builders as alembic.command.upgrade / alembic.command.stamp.
        def _upgrade_steps(heads: Any, _context: MigrationContext) -> Any:
            return script._upgrade_revs(revision, heads)

        def _stamp_steps(heads: Any, _context: MigrationContext) -> Any:
            return script._stamp_revs(to_tuple(revision), heads)

        before = self._read_current(conn)
        with EnvironmentContext(
            self._config,
            script,
            fn=_upgrade_steps if action == "upgrade" else _stamp_steps,
            as_sql=False,
            destination_rev=revision,
        ) as env:
            env.configure(
                connection=conn,
                target_metadata=None,
                version_table=self.version_table,
                # SQLite needs batch mode for ALTER/DROP COLUMN.
                render_as_batch=conn.dialect.name == "sqlite",
            )
            with env.begin_transaction():
                env.run_migrations()
        after = self._read_current(conn)
        label = "Migration" if action == "upgrade" else "Ghi nhận phiên bản"
        logger.info(
            f"{label} [{self.version_table}]: {before or '(chưa ghi phiên bản)'} -> {after or '(trống)'}"
        )


def _bind_secrets(bind: Bind) -> tuple[str, ...]:
    if isinstance(bind, Connection):
        return url_secrets(bind.engine.url)
    if isinstance(bind, Engine):
        return url_secrets(bind.url)
    return url_secrets(bind)


@contextmanager
def _open_connection(bind: Bind, write: bool) -> Iterator[Connection]:
    """Yield a connection for ``bind``; writes run in one transaction.

    An app-owned connection that is already in a transaction is used as is: the work
    joins that transaction and is neither committed nor rolled back here. Otherwise a
    write gets its own transaction (committed on success), and a read leaves the
    connection out of any transaction it had to begin.
    """
    if isinstance(bind, Connection):
        if bind.in_transaction():
            yield bind
        elif write:
            with bind.begin():
                yield bind
        else:
            try:
                yield bind
            finally:
                if bind.in_transaction():
                    bind.rollback()
        return
    if isinstance(bind, Engine):
        engine, owned = bind, False
    else:
        engine, owned = create_engine(make_url(bind), poolclass=NullPool), True
    try:
        with (engine.begin() if write else engine.connect()) as conn:
            yield conn
    finally:
        if owned:
            engine.dispose()


def _is_known_revision(script: ScriptDirectory, revision: str) -> bool:
    try:
        return script.get_revision(revision) is not None
    except Exception:
        return False
