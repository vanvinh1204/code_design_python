"""Kiểm thử DatabaseManager: unified session seam, rollback on error, và timezone-aware timestamps;
pool options, URL object and plain Connection use from many threads (v0.8.0)."""

import threading
import time

import pytest
from sqlalchemy import String, text
from sqlalchemy.engine import URL
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from sqlalchemy.orm import Mapped, mapped_column

from core_kit.database import DatabaseManager, CommonModel, Base


class SampleProduct(CommonModel):
    __tablename__ = "test_products"

    name: Mapped[str] = mapped_column(String(50), nullable=False)
    price: Mapped[int] = mapped_column(default=0)


@pytest.fixture
def in_memory_db():
    db = DatabaseManager(db_url="sqlite:///:memory:")
    # Khởi tạo bảng cho test in-memory
    Base.metadata.create_all(bind=db.engine)
    return db


def test_database_manager_session_commit(in_memory_db):
    # Test seam 1: with db.session() as session
    with in_memory_db.session() as session:
        product = SampleProduct(name="Sản phẩm A", price=100)
        session.add(product)

    # Kiểm tra trong phiên mới dữ liệu đã được commit thành công
    with in_memory_db.session() as session:
        saved = session.query(SampleProduct).filter_by(name="Sản phẩm A").first()
        assert saved is not None
        assert saved.price == 100
        assert saved.created_at is not None
        assert saved.updated_at is not None


def test_database_manager_session_rollback_on_exception(in_memory_db):
    # Khi gặp ngoại lệ trong block with, session phải tự động rollback
    with pytest.raises(RuntimeError, match="Cố ý ném lỗi để kiểm tra rollback"):
        with in_memory_db.session() as session:
            product = SampleProduct(name="Sản phẩm Lỗi", price=500)
            session.add(product)
            raise RuntimeError("Cố ý ném lỗi để kiểm tra rollback")

    # Kiểm tra bản ghi chưa từng được lưu vào database
    with in_memory_db.session() as session:
        saved = session.query(SampleProduct).filter_by(name="Sản phẩm Lỗi").first()
        assert saved is None


def test_database_manager_backward_compatibility_aliases(in_memory_db):
    # session_scope và get_db phải hoạt động tương đương session()
    with in_memory_db.session_scope() as session:
        p = SampleProduct(name="Sản phẩm Alias", price=200)
        session.add(p)

    with in_memory_db.session() as session:
        saved = session.query(SampleProduct).filter_by(name="Sản phẩm Alias").first()
        assert saved is not None
        assert saved.name == "Sản phẩm Alias"


def test_get_db_generator_commits_on_success(in_memory_db):
    # Mô phỏng FastAPI Depends(): next() lấy session, kết thúc generator khi endpoint thành công
    gen = in_memory_db.get_db()
    session = next(gen)
    session.add(SampleProduct(name="Sản phẩm DI", price=300))
    with pytest.raises(StopIteration):
        next(gen)

    with in_memory_db.session() as session:
        saved = session.query(SampleProduct).filter_by(name="Sản phẩm DI").first()
        assert saved is not None
        assert saved.price == 300


def _file_db(tmp_path, **options) -> DatabaseManager:
    return DatabaseManager(f"sqlite:///{tmp_path / 'pool.db'}", **options)


def test_pool_size_and_overflow_bound_the_open_connections(tmp_path):
    db = _file_db(tmp_path, pool_size=2, max_overflow=1, pool_timeout=0.2)
    held = [db.engine.connect() for _ in range(3)]
    try:
        started = time.monotonic()
        with pytest.raises(PoolTimeoutError):
            db.engine.connect()
        waited = time.monotonic() - started
    finally:
        for conn in held:
            conn.close()
        db.engine.dispose()

    assert 0.1 <= waited < 2


def test_pool_timeout_lets_a_waiting_caller_through_once_a_connection_returns(tmp_path):
    db = _file_db(tmp_path, pool_size=1, max_overflow=0, pool_timeout=5)
    first = db.engine.connect()
    threading.Timer(0.2, first.close).start()
    try:
        with db.engine.connect() as conn:
            assert conn.execute(text("SELECT 1")).scalar() == 1
    finally:
        db.engine.dispose()


def test_eight_threads_share_a_small_pool_without_leaking(tmp_path):
    # Desktop app pattern: each call borrows one connection, runs one statement,
    # commits or not, and returns it.
    db = _file_db(tmp_path, pool_size=2, max_overflow=1, pool_timeout=10)
    with db.engine.begin() as conn:
        conn.execute(text("CREATE TABLE hits (thread INTEGER, n INTEGER)"))
    errors: list[BaseException] = []

    def work(thread_no: int) -> None:
        try:
            for n in range(25):
                with db.engine.connect() as conn:
                    conn.execute(text("INSERT INTO hits VALUES (:t, :n)"), {"t": thread_no, "n": n})
                    conn.commit()
                with db.engine.connect() as conn:
                    conn.execute(text("SELECT COUNT(*) FROM hits")).scalar()
        except BaseException as exc:  # noqa: BLE001 - collected and asserted below
            errors.append(exc)

    threads = [threading.Thread(target=work, args=(i,)) for i in range(8)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(timeout=60)

    try:
        assert errors == []
        assert db.engine.pool.checkedout() == 0
        with db.engine.connect() as conn:
            assert conn.execute(text("SELECT COUNT(*) FROM hits")).scalar() == 8 * 25
    finally:
        db.engine.dispose()


def test_connection_returned_without_commit_leaves_no_open_transaction(tmp_path):
    db = _file_db(tmp_path, pool_size=1, max_overflow=0)
    with db.engine.begin() as conn:
        conn.execute(text("CREATE TABLE notes (body TEXT)"))
    try:
        with db.engine.connect() as conn:
            conn.execute(text("INSERT INTO notes VALUES ('not committed')"))
        # Same pooled connection: the uncommitted insert was rolled back on return.
        with db.engine.connect() as conn:
            assert not conn.in_transaction()
            assert conn.execute(text("SELECT COUNT(*) FROM notes")).scalar() == 0
    finally:
        db.engine.dispose()


def test_without_pool_options_the_defaults_are_kept(tmp_path):
    # v0.7.0 calls pass no pool option; SQLite in-memory has a pool that rejects them.
    DatabaseManager("sqlite:///:memory:").engine.dispose()
    db = _file_db(tmp_path)
    try:
        assert db.engine.pool.size() == 5
        assert db.engine.pool.timeout() == 30
    finally:
        db.engine.dispose()


def test_url_object_is_accepted(tmp_path):
    url = URL.create("sqlite", database=str(tmp_path / "url.db"))
    db = DatabaseManager(url, pool_size=2, max_overflow=0)
    try:
        Base.metadata.create_all(bind=db.engine)
        with db.session() as session:
            session.add(SampleProduct(name="Sản phẩm URL", price=1))
        with db.engine.connect() as conn:
            assert conn.execute(text("SELECT name FROM test_products")).scalar() == "Sản phẩm URL"
        assert db.db_url is url
    finally:
        db.engine.dispose()


def test_dispose_then_new_manager_with_new_settings(tmp_path):
    # Desktop app pattern: the user changes the connection settings.
    old = DatabaseManager(URL.create("sqlite", database=str(tmp_path / "a.db")), pool_size=1)
    with old.engine.connect() as conn:
        conn.execute(text("SELECT 1"))
    old.engine.dispose()
    assert old.engine.pool.checkedin() == 0

    new = DatabaseManager(URL.create("sqlite", database=str(tmp_path / "b.db")), pool_size=1)
    try:
        with new.engine.connect() as conn:
            assert conn.execute(text("SELECT 1")).scalar() == 1
    finally:
        new.engine.dispose()


def test_get_db_generator_rolls_back_and_reraises_on_error(in_memory_db):
    # Mô phỏng FastAPI Depends(): endpoint ném lỗi -> lỗi được throw() vào generator
    gen = in_memory_db.get_db()
    session = next(gen)
    session.add(SampleProduct(name="Sản phẩm DI Lỗi", price=900))
    with pytest.raises(RuntimeError, match="Endpoint lỗi"):
        gen.throw(RuntimeError("Endpoint lỗi"))

    with in_memory_db.session() as session:
        saved = session.query(SampleProduct).filter_by(name="Sản phẩm DI Lỗi").first()
        assert saved is None
