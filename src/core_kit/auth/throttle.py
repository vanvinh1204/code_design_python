"""
Khóa đăng nhập tạm: từ chối đăng nhập một username trong một khoảng thời gian
sau một số lần sai liên tiếp (mặc định 5 lần sai, khóa 300 giây).

Phần thuần, không import FastAPI. Trạng thái nằm trong bộ nhớ của một tiến trình;
chạy nhiều worker thì mỗi worker có bộ đếm riêng.

Đường đăng nhập (router API hay form web do app viết) nhận lượt qua `LoginThrottle.attempt`,
để kiểm khóa và giữ chỗ là một thao tác nguyên tử:

    with throttle.attempt(username) as attempt:
        if not attempt.admitted:
            ...  # trả 429 / báo khóa, kèm attempt.retry_after giây
        user = check_credentials(username, password)
        if user is None:
            attempt.record_failure()
            ...  # trả 401 / báo sai
        else:
            attempt.record_success()
"""

import math
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass

from core_kit.auth.manager import AuthConfigError

SecondsClock = Callable[[], float]
"""Đồng hồ trả về số giây dạng `float` (mốc tùy ý, chỉ cần không đi lùi), như `time.monotonic`.

Dùng chung cho `LoginThrottle` và nhớ tạm của `core_kit.web.auth.WebAuth`; khác với `Clock` của
`core_kit.auth.manager` (trả `datetime`)."""

BUSY_RETRY_AFTER = 1
"""`retry_after` của lượt bị từ chối vì mọi chỗ còn lại đang bị các lượt dở dang giữ (chưa khóa)."""


@dataclass
class _Entry:
    failures: int
    last_failure_at: float
    locked_until: float | None = None


class LoginThrottle:
    """
    Khóa đăng nhập tạm theo username, an toàn với nhiều luồng.

    - Lần sai thứ `max_failures` liên tiếp kích hoạt khóa trong `lockout_seconds` giây.
      Hết khóa thì bộ đếm tính lại từ đầu.
    - Hai lần sai cách nhau quá `lockout_seconds` giây thì chuỗi lần sai tính lại từ đầu.
    - Lần sai ghi nhận trong lúc đang khóa bị bỏ qua (không kéo dài khóa); lần đúng ghi nhận
      trong lúc đang khóa cũng bị bỏ qua (không mở khóa).
    - `attempt(username)` nhận lượt đăng nhập nguyên tử: lượt sai đã ghi cộng lượt đang kiểm
      dở không vượt quá `max_failures`, dù bao nhiêu request song song. Xem `LoginAttempt`.
    - Username được chuẩn hóa: bỏ khoảng trắng hai đầu, không phân biệt hoa thường.
    - Không biết gì về kho người dùng: username không tồn tại cũng được đếm,
      để phản hồi không lộ username nào có thật.
    - Mục đã hết hạn tự được dọn, bộ nhớ không phình khi bị dò bằng nhiều username.

    Args:
        max_failures: Số lần sai liên tiếp để kích hoạt khóa (mặc định 5, tối thiểu 1).
        lockout_seconds: Thời gian khóa, cũng là khoảng cách tối đa giữa hai lần sai
            trong một chuỗi (mặc định 300, phải dương).
        clock: Hàm trả về thời điểm hiện tại tính bằng giây dạng `float`
            (mặc định `time.monotonic`). Test tiêm đồng hồ giả để không phải chờ thật.

    Raises:
        AuthConfigError: `max_failures` nhỏ hơn 1 hoặc `lockout_seconds` không dương.
    """

    def __init__(
        self,
        max_failures: int = 5,
        lockout_seconds: float = 300,
        clock: SecondsClock = time.monotonic,
    ) -> None:
        if max_failures < 1:
            raise AuthConfigError("max_failures phải lớn hơn hoặc bằng 1.")
        if not math.isfinite(lockout_seconds) or lockout_seconds <= 0:
            raise AuthConfigError("lockout_seconds phải lớn hơn 0.")
        self.max_failures = max_failures
        self.lockout_seconds = lockout_seconds
        self._clock = clock
        self._lock = threading.Lock()
        # Thứ tự chèn theo lần sai gần nhất: mục cũ nhất ở đầu, nên dọn từ đầu là đủ.
        self._entries: OrderedDict[str, _Entry] = OrderedDict()
        # Số lượt đã nhận qua `attempt` mà chưa có kết quả, theo username đã chuẩn hóa.
        # Mỗi lượt dở dang ứng với một request đang chạy, nên bộ nhớ bị chặn theo số request.
        self._pending: dict[str, int] = {}

    def attempt(self, username: str) -> "LoginAttempt":
        """
        Tạo một lượt đăng nhập cho `username`; chỉ dùng trong khối `with`.

        Vào khối `with`, dưới khóa của đối tượng: đang khóa thì lượt bị từ chối
        (`retry_after` = số giây còn khóa); số lần sai đã ghi cộng số lượt đang dở đã bằng
        `max_failures` thì lượt bị từ chối với `retry_after = BUSY_RETRY_AFTER`; còn lại thì
        lượt được nhận và giữ một chỗ. Lượt được nhận phải kết thúc bằng `record_failure()` hoặc
        `record_success()`; ra khỏi khối mà chưa kết thúc (kể cả do ngoại lệ) thì chỗ được trả
        lại, không tính là lần sai.
        """
        return LoginAttempt(self, _normalize(username))

    def retry_after(self, username: str) -> int:
        """
        Số giây còn bị khóa (làm tròn lên, dùng được cho header `Retry-After`); 0 khi không khóa.

        Chỉ để đọc trạng thái. Đường đăng nhập dùng `attempt`: ghép `retry_after` với
        `record_failure` không nguyên tử, request song song lọt qua được.
        """
        key = _normalize(username)
        with self._lock:
            now = self._clock()
            self._purge(now)
            entry = self._entries.get(key)
            if entry is None or entry.locked_until is None or now >= entry.locked_until:
                return 0
            return math.ceil(entry.locked_until - now)

    def record_failure(self, username: str) -> None:
        """Ghi một lần đăng nhập sai; lần sai thứ `max_failures` liên tiếp kích hoạt khóa."""
        key = _normalize(username)
        with self._lock:
            self._record_failure_locked(key)

    def record_success(self, username: str) -> None:
        """Ghi một lần đăng nhập đúng: xóa bộ đếm của username, trừ khi username đang bị khóa."""
        key = _normalize(username)
        with self._lock:
            self._record_success_locked(key)

    def __len__(self) -> int:
        """Số username đang được theo dõi (còn bộ đếm hoặc còn bị khóa)."""
        with self._lock:
            self._purge(self._clock())
            return len(self._entries)

    def _admit(self, key: str) -> int:
        """Nhận một lượt cho `key`: trả 0 và giữ một chỗ, hoặc trả số giây phải chờ."""
        with self._lock:
            now = self._clock()
            self._purge(now)
            entry = self._entries.get(key)
            if (
                entry is not None
                and entry.locked_until is not None
                and now < entry.locked_until
            ):
                return math.ceil(entry.locked_until - now)
            failures = (
                0 if entry is None or self._is_expired(entry, now) else entry.failures
            )
            pending = self._pending.get(key, 0)
            if failures + pending >= self.max_failures:
                return BUSY_RETRY_AFTER
            self._pending[key] = pending + 1
            return 0

    def _resolve(self, key: str, outcome: bool | None) -> None:
        """Trả chỗ của một lượt đã nhận; `False` ghi lần sai, `True` ghi lần đúng, `None` chỉ trả chỗ."""
        with self._lock:
            pending = self._pending.get(key, 0) - 1
            if pending > 0:
                self._pending[key] = pending
            else:
                self._pending.pop(key, None)
            if outcome is False:
                self._record_failure_locked(key)
            elif outcome is True:
                self._record_success_locked(key)

    def _record_failure_locked(self, key: str) -> None:
        now = self._clock()
        self._purge(now)
        entry = self._entries.get(key)
        if entry is not None and self._is_locked(entry, now):
            return
        if entry is None or self._is_expired(entry, now):
            entry = _Entry(failures=0, last_failure_at=now)
        entry.failures += 1
        entry.last_failure_at = now
        if entry.failures >= self.max_failures:
            entry.locked_until = now + self.lockout_seconds
        self._entries[key] = entry
        self._entries.move_to_end(key)

    def _record_success_locked(self, key: str) -> None:
        now = self._clock()
        entry = self._entries.get(key)
        if entry is not None and not self._is_locked(entry, now):
            del self._entries[key]
        self._purge(now)

    def _is_locked(self, entry: _Entry, now: float) -> bool:
        return entry.locked_until is not None and now < entry.locked_until

    def _is_expired(self, entry: _Entry, now: float) -> bool:
        """Mục không còn tác dụng: đã hết khóa, hoặc chuỗi lần sai bị ngắt quá `lockout_seconds`."""
        if entry.locked_until is not None:
            return now >= entry.locked_until
        return now - entry.last_failure_at > self.lockout_seconds

    def _purge(self, now: float) -> None:
        # Mục ở đầu có lần sai gần nhất sớm nhất; dừng ở mục đầu tiên còn hiệu lực.
        while self._entries:
            key, entry = next(iter(self._entries.items()))
            if not self._is_expired(entry, now):
                break
            del self._entries[key]


def _normalize(username: str) -> str:
    return username.strip().casefold()


class LoginAttempt:
    """
    Một lượt đăng nhập do `LoginThrottle.attempt(username)` tạo; chỉ dùng trong khối `with`.

    - `admitted`: `True` khi lượt được nhận (được gọi hàm kiểm thông tin đăng nhập).
    - `retry_after`: số giây phải chờ khi bị từ chối (dùng cho header `Retry-After`); 0 khi được nhận.
    - `record_failure()` / `record_success()`: kết thúc lượt được nhận, đúng một lần.
    - Ra khỏi khối `with` mà lượt được nhận chưa kết thúc thì chỗ được trả lại.

    Dùng sai (đọc trước khi vào `with`, kết thúc lượt bị từ chối, kết thúc hai lần) ném `RuntimeError`.
    """

    def __init__(self, throttle: LoginThrottle, key: str) -> None:
        self._throttle = throttle
        self._key = key
        self._entered = False
        self._retry_after = 0
        self._pending = False

    def __enter__(self) -> "LoginAttempt":  # noqa: PYI034 (typing.Self cần Python 3.11)
        if self._entered:
            raise RuntimeError("Mỗi lượt đăng nhập chỉ dùng trong một khối `with`.")
        self._entered = True
        self._retry_after = self._throttle._admit(self._key)
        self._pending = self._retry_after == 0
        return self

    def __exit__(self, *exc_info: object) -> None:
        if self._pending:
            self._pending = False
            self._throttle._resolve(self._key, None)

    @property
    def admitted(self) -> bool:
        """`True` khi lượt được nhận."""
        self._require_entered()
        return self._retry_after == 0

    @property
    def retry_after(self) -> int:
        """Số giây phải chờ khi lượt bị từ chối; 0 khi lượt được nhận."""
        self._require_entered()
        return self._retry_after

    def record_failure(self) -> None:
        """Kết thúc lượt: đăng nhập sai (tính vào bộ đếm, có thể kích hoạt khóa)."""
        self._finish(False)

    def record_success(self) -> None:
        """Kết thúc lượt: đăng nhập đúng (xóa bộ đếm nếu username không đang bị khóa)."""
        self._finish(True)

    def _require_entered(self) -> None:
        if not self._entered:
            raise RuntimeError(
                "Lượt đăng nhập phải được dùng trong khối `with throttle.attempt(...)`."
            )

    def _finish(self, success: bool) -> None:
        self._require_entered()
        if not self._pending:
            raise RuntimeError(
                "Lượt đăng nhập này không được nhận hoặc đã kết thúc; không ghi kết quả được."
            )
        self._pending = False
        self._throttle._resolve(self._key, success)
