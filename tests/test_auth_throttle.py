"""Kiểm thử Khóa đăng nhập tạm (`LoginThrottle`): đếm lần sai, khóa, mở khóa theo đồng hồ giả."""

import subprocess
import sys
import threading
from contextlib import ExitStack

import pytest

from core_kit.auth import AuthConfigError, LoginThrottle
from core_kit.auth.throttle import BUSY_RETRY_AFTER


class FakeClock:
    """Đồng hồ giả trả về số giây; test tự đẩy thời gian, không `sleep`."""

    def __init__(self, start: float = 1000.0) -> None:
        self.now = start

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


def _fail(throttle: LoginThrottle, username: str, times: int) -> None:
    for _ in range(times):
        throttle.record_failure(username)


@pytest.fixture
def clock() -> FakeClock:
    return FakeClock()


@pytest.fixture
def throttle(clock: FakeClock) -> LoginThrottle:
    return LoginThrottle(clock=clock)


def test_unknown_username_is_not_locked(throttle):
    assert throttle.retry_after("alice") == 0


def test_four_failures_do_not_lock(throttle):
    _fail(throttle, "alice", 4)
    assert throttle.retry_after("alice") == 0


def test_fifth_failure_locks_for_300_seconds(throttle):
    _fail(throttle, "alice", 5)
    assert throttle.retry_after("alice") == 300


def test_retry_after_counts_down_and_rounds_up(throttle, clock):
    _fail(throttle, "alice", 5)
    clock.advance(100.5)
    assert throttle.retry_after("alice") == 200
    clock.advance(199)
    assert throttle.retry_after("alice") == 1


def test_lock_ends_after_300_seconds(throttle, clock):
    _fail(throttle, "alice", 5)
    clock.advance(299.9)
    assert throttle.retry_after("alice") > 0
    clock.advance(0.1)
    assert throttle.retry_after("alice") == 0


def test_counter_starts_fresh_after_lock_ends(throttle, clock):
    _fail(throttle, "alice", 5)
    clock.advance(300)
    _fail(throttle, "alice", 4)
    assert throttle.retry_after("alice") == 0
    throttle.record_failure("alice")
    assert throttle.retry_after("alice") == 300


def test_failures_while_locked_do_not_extend_lock(throttle, clock):
    _fail(throttle, "alice", 5)
    clock.advance(200)
    _fail(throttle, "alice", 3)
    assert throttle.retry_after("alice") == 100


def test_success_clears_counter(throttle):
    _fail(throttle, "alice", 4)
    throttle.record_success("alice")
    _fail(throttle, "alice", 4)
    assert throttle.retry_after("alice") == 0


def test_success_on_unknown_username_is_harmless(throttle):
    throttle.record_success("nobody")
    assert throttle.retry_after("nobody") == 0


def test_failure_streak_broken_by_gap_over_300_seconds_restarts(throttle, clock):
    _fail(throttle, "alice", 4)
    clock.advance(300.1)
    throttle.record_failure("alice")
    assert throttle.retry_after("alice") == 0
    _fail(throttle, "alice", 3)
    assert throttle.retry_after("alice") == 0
    throttle.record_failure("alice")
    assert throttle.retry_after("alice") == 300


def test_gap_of_exactly_300_seconds_keeps_streak(throttle, clock):
    _fail(throttle, "alice", 4)
    clock.advance(300)
    throttle.record_failure("alice")
    assert throttle.retry_after("alice") == 300


def test_gap_is_measured_from_the_latest_failure(throttle, clock):
    for _ in range(4):
        throttle.record_failure("alice")
        clock.advance(200)
    throttle.record_failure("alice")
    assert throttle.retry_after("alice") == 300


@pytest.mark.parametrize("variant", ["Alice", "ALICE", "  alice", "alice \t", " AlIcE "])
def test_username_is_normalized(throttle, variant):
    _fail(throttle, "alice", 4)
    throttle.record_failure(variant)
    assert throttle.retry_after("alice") == 300
    assert throttle.retry_after(variant) == 300


def test_success_with_differently_cased_username_clears_counter(throttle):
    _fail(throttle, "alice", 4)
    throttle.record_success(" ALICE ")
    throttle.record_failure("alice")
    assert throttle.retry_after("alice") == 0


def test_vietnamese_username_case_insensitive(throttle):
    _fail(throttle, "Đức", 4)
    throttle.record_failure("đỨC")
    assert throttle.retry_after("ĐỨC") == 300


def test_different_usernames_are_independent(throttle):
    _fail(throttle, "alice", 5)
    assert throttle.retry_after("bob") == 0
    _fail(throttle, "bob", 4)
    assert throttle.retry_after("bob") == 0
    throttle.record_success("bob")
    assert throttle.retry_after("alice") == 300


def test_any_username_is_counted_without_a_user_store(throttle):
    # Đối tượng không biết username nào tồn tại; username bịa vẫn bị khóa như thật.
    _fail(throttle, "khong-ton-tai-123", 5)
    assert throttle.retry_after("khong-ton-tai-123") == 300


def test_custom_limits(clock):
    throttle = LoginThrottle(max_failures=3, lockout_seconds=60, clock=clock)
    _fail(throttle, "alice", 2)
    assert throttle.retry_after("alice") == 0
    throttle.record_failure("alice")
    assert throttle.retry_after("alice") == 60
    clock.advance(60)
    assert throttle.retry_after("alice") == 0


def test_custom_lockout_also_sets_streak_gap(clock):
    throttle = LoginThrottle(max_failures=2, lockout_seconds=60, clock=clock)
    throttle.record_failure("alice")
    clock.advance(60.5)
    throttle.record_failure("alice")
    assert throttle.retry_after("alice") == 0


def test_defaults_are_five_failures_and_300_seconds():
    throttle = LoginThrottle()
    assert throttle.max_failures == 5
    assert throttle.lockout_seconds == 300


@pytest.mark.parametrize(
    "kwargs",
    [
        {"max_failures": 0},
        {"max_failures": -1},
        {"lockout_seconds": 0},
        {"lockout_seconds": -5},
        {"lockout_seconds": float("nan")},
        {"lockout_seconds": float("inf")},
    ],
)
def test_invalid_limits_are_rejected(kwargs):
    with pytest.raises(AuthConfigError):
        LoginThrottle(**kwargs)


def test_default_clock_works_without_injection():
    throttle = LoginThrottle()
    _fail(throttle, "alice", 5)
    assert 299 <= throttle.retry_after("alice") <= 300


def test_expired_entries_are_purged(throttle, clock):
    _fail(throttle, "alice", 2)
    _fail(throttle, "bob", 5)
    assert len(throttle) == 2
    clock.advance(301)
    throttle.retry_after("someone-else")
    assert len(throttle) == 0


def test_success_removes_entry(throttle):
    _fail(throttle, "alice", 2)
    throttle.record_success("alice")
    assert len(throttle) == 0


def test_probing_many_usernames_does_not_grow_unbounded(throttle, clock):
    # Kẻ dò gửi 1 lần sai mỗi giây, mỗi lần một username mới, trong 1 giờ.
    for i in range(3600):
        throttle.record_failure(f"user-{i}")
        clock.advance(1)
    # Chỉ các username còn trong cửa sổ 300 giây được giữ lại.
    assert len(throttle) <= 301


def test_concurrent_failures_are_all_counted(clock):
    threads_count, per_thread = 8, 250
    total = threads_count * per_thread
    exact = LoginThrottle(max_failures=total, clock=clock)
    one_more = LoginThrottle(max_failures=total + 1, clock=clock)
    barrier = threading.Barrier(threads_count)

    def worker() -> None:
        barrier.wait()
        for _ in range(per_thread):
            exact.record_failure("alice")
            one_more.record_failure("alice")
            exact.retry_after("alice")

    threads = [threading.Thread(target=worker) for _ in range(threads_count)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert exact.retry_after("alice") == 300
    assert one_more.retry_after("alice") == 0


def test_importing_throttle_does_not_load_fastapi():
    code = (
        "import sys\n"
        "from core_kit.auth import LoginThrottle\n"
        "assert 'fastapi' not in sys.modules, 'fastapi was imported'\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", code], check=False, capture_output=True, text=True
    )
    assert result.returncode == 0, result.stderr


# ---- Đăng nhập đúng trong lúc đang khóa ----


def test_success_while_locked_keeps_lock(throttle, clock):
    _fail(throttle, "alice", 5)
    clock.advance(10)
    throttle.record_success("alice")
    assert throttle.retry_after("alice") == 290


def test_success_after_lock_ends_is_harmless(throttle, clock):
    _fail(throttle, "alice", 5)
    clock.advance(300)
    throttle.record_success("alice")
    _fail(throttle, "alice", 4)
    assert throttle.retry_after("alice") == 0


# ---- Nhận lượt đăng nhập (`attempt`) ----


def test_attempt_on_free_username_is_admitted(throttle):
    with throttle.attempt("alice") as attempt:
        assert attempt.admitted
        assert attempt.retry_after == 0


def test_attempt_on_locked_username_is_refused_with_retry_after(throttle, clock):
    _fail(throttle, "alice", 5)
    clock.advance(100.5)
    with throttle.attempt("alice") as attempt:
        assert not attempt.admitted
        assert attempt.retry_after == 200


def test_attempt_failures_count_and_lock(throttle):
    for _ in range(5):
        with throttle.attempt("alice") as attempt:
            assert attempt.admitted
            attempt.record_failure()
    assert throttle.retry_after("alice") == 300
    with throttle.attempt("alice") as attempt:
        assert not attempt.admitted


def test_attempt_success_clears_counter(throttle):
    _fail(throttle, "alice", 4)
    with throttle.attempt("alice") as attempt:
        attempt.record_success()
    _fail(throttle, "alice", 4)
    assert throttle.retry_after("alice") == 0


def test_in_flight_attempts_take_the_remaining_slots(throttle):
    _fail(throttle, "alice", 2)
    with ExitStack() as stack:
        in_flight = [stack.enter_context(throttle.attempt("alice")) for _ in range(3)]
        assert all(a.admitted for a in in_flight)
        with throttle.attempt(" ALICE ") as extra:
            assert not extra.admitted
            assert extra.retry_after == BUSY_RETRY_AFTER
        # Username khác không bị ảnh hưởng.
        with throttle.attempt("bob") as other:
            assert other.admitted


def test_slot_is_returned_when_in_flight_attempt_succeeds(throttle):
    with ExitStack() as stack:
        in_flight = [stack.enter_context(throttle.attempt("alice")) for _ in range(5)]
        in_flight[0].record_success()
        with throttle.attempt("alice") as again:
            assert again.admitted


def test_unresolved_attempt_releases_its_slot_on_exception(throttle):
    for _ in range(10):
        with pytest.raises(RuntimeError, match="db down"), throttle.attempt("alice"):
            raise RuntimeError("db down")
    with throttle.attempt("alice") as attempt:
        assert attempt.admitted
    assert throttle.retry_after("alice") == 0


def test_unresolved_attempt_releases_its_slot_without_exception(throttle):
    for _ in range(10):
        with throttle.attempt("alice"):
            pass
    with throttle.attempt("alice") as attempt:
        assert attempt.admitted


def test_refused_attempt_cannot_be_resolved(throttle):
    _fail(throttle, "alice", 5)
    with throttle.attempt("alice") as attempt:
        with pytest.raises(RuntimeError):
            attempt.record_failure()
        with pytest.raises(RuntimeError):
            attempt.record_success()


def test_attempt_is_resolved_only_once(throttle):
    with throttle.attempt("alice") as attempt:
        attempt.record_failure()
        with pytest.raises(RuntimeError):
            attempt.record_failure()
        with pytest.raises(RuntimeError):
            attempt.record_success()
    _fail(throttle, "alice", 3)
    assert throttle.retry_after("alice") == 0


def test_attempt_must_be_entered_before_use(throttle):
    attempt = throttle.attempt("alice")
    with pytest.raises(RuntimeError):
        _ = attempt.admitted
    with pytest.raises(RuntimeError):
        attempt.record_failure()


def test_concurrent_attempts_admit_at_most_max_failures(clock):
    throttle = LoginThrottle(clock=clock)
    threads_count = 20
    barrier = threading.Barrier(threads_count)
    admitted: list[bool] = []
    admitted_lock = threading.Lock()
    all_decided = threading.Barrier(threads_count)

    def worker() -> None:
        barrier.wait()
        with throttle.attempt("alice") as attempt:
            with admitted_lock:
                admitted.append(attempt.admitted)
            # Giữ lượt cho tới khi mọi luồng đã được nhận hoặc từ chối.
            all_decided.wait()
            if attempt.admitted:
                attempt.record_failure()

    threads = [threading.Thread(target=worker) for _ in range(threads_count)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()

    assert admitted.count(True) == 5
    assert throttle.retry_after("alice") == 300
