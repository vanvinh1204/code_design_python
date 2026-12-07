from contextlib import contextmanager
from typing import Any, Generator, Optional
from sqlalchemy import create_engine
from sqlalchemy.engine import URL
from sqlalchemy.orm import Session, sessionmaker

from core_kit.database._redact import call_redacted, parse_url, url_secrets


class DatabaseManager:
    """
    Quản lý vòng đời kết nối cơ sở dữ liệu và phiên làm việc (Session).
    Cung cấp Seam quản lý phiên chuẩn hóa duy nhất dùng cho cả FastAPI và PySide6.

    ``db_url`` is a URL string or a ``sqlalchemy.engine.URL`` built in memory (its
    ``str``/``repr`` mask the password). ``pool_size``, ``max_overflow`` and
    ``pool_timeout`` (seconds a caller waits for a free connection before
    ``sqlalchemy.exc.TimeoutError``) go to the connection pool; left as None they keep
    SQLAlchemy's defaults. The engine (``self.engine``) is thread-safe and can be used
    without ORM sessions (``with db.engine.connect() as conn``); ``self.engine.dispose()``
    closes its pooled connections, e.g. before building a new manager with new settings.
    """

    def __init__(
        self,
        db_url: str | URL,
        echo: bool = False,
        pool_pre_ping: bool = True,
        *,
        pool_size: int | None = None,
        max_overflow: int | None = None,
        pool_timeout: float | None = None,
    ):
        self.db_url = db_url

        connect_args = {}
        parsed = parse_url(db_url)
        if parsed is not None and parsed.get_backend_name() == "sqlite":
            # Cần thiết cho SQLite khi dùng đa luồng (Multi-threading trong PySide6 / FastAPI)
            connect_args["check_same_thread"] = False

        # Only the options the caller set: some pools (SQLite in-memory) reject the others.
        pool_options: dict[str, Any] = {
            name: value
            for name, value in (
                ("pool_size", pool_size),
                ("max_overflow", max_overflow),
                ("pool_timeout", pool_timeout),
            )
            if value is not None
        }

        # An invalid URL must not put the password into the exception message.
        self.engine = call_redacted(
            url_secrets(db_url),
            create_engine,
            db_url,
            echo=echo,
            pool_pre_ping=pool_pre_ping,
            connect_args=connect_args,
            **pool_options,
        )
        self.session_factory = sessionmaker(
            autocommit=False,
            autoflush=False,
            bind=self.engine
        )

    def create_tables(self, base_metadata):
        """
        Khởi tạo toàn bộ các bảng nếu chưa tồn tại.
        Khuyến cáo: Đối với ứng dụng production, ưu tiên dùng 'migrate()' để đồng bộ Alembic revision.
        """
        base_metadata.create_all(bind=self.engine)

    def migrate(
        self,
        script_location: str = "migrations",
        revision: str = "head",
        ini_path: Optional[str] = None,
    ) -> None:
        """
        Thực thi tự động database migration lên phiên bản chỉ định (mặc định 'head').
        Hữu ích cho Desktop App (PySide6) tự động nâng cấp schema khi khởi chạy theo ADR-0001.
        """
        from core_kit.database.migration import apply_migrations

        # apply_migrations takes a string; the rendered URL stays in memory and its
        # password is masked in every log line and error (see _redact).
        db_url = (
            self.db_url.render_as_string(hide_password=False)
            if isinstance(self.db_url, URL)
            else self.db_url
        )
        apply_migrations(
            db_url=db_url,
            script_location=script_location,
            revision=revision,
            ini_path=ini_path,
        )

    def _session_generator(self) -> Generator[Session, None, None]:
        """
        Generator nội bộ duy nhất nắm logic giao dịch:
        commit khi hoàn tất, rollback và ném lại khi có lỗi, luôn đóng session.
        """
        sess: Session = self.session_factory()
        try:
            yield sess
            sess.commit()
        except Exception:
            sess.rollback()
            raise
        finally:
            sess.close()

    @contextmanager
    def session(self) -> Generator[Session, None, None]:
        """
        Context Manager cho PySide6 / Background Workers:
            with db_manager.session() as session:
                items = session.query(Product).all()
        Tự động commit khi hoàn tất, rollback khi có lỗi và đóng session.
        Với FastAPI, dùng Depends(db_manager.get_db) thay vì session().
        """
        yield from self._session_generator()

    def session_scope(self):
        """[Alias tương thích ngược] Chuyển tiếp tới context manager session()."""
        return self.session()

    def get_db(self) -> Generator[Session, None, None]:
        """
        Generator thuần dùng cho FastAPI Dependency Injection:
            def my_endpoint(db: Session = Depends(db_manager.get_db)):
                ...
        Commit khi endpoint thành công, rollback khi endpoint ném lỗi, luôn đóng session.
        Không dùng get_db() trong khối with; hãy dùng db_manager.session().
        """
        return self._session_generator()
