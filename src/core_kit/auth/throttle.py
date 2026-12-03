"""
Khóa đăng nhập tạm: từ chối đăng nhập một username trong một khoảng thời gian
sau một số lần sai liên tiếp (mặc định 5 lần sai, khóa 300 giây).

Phần thuần, không import FastAPI. Trạng thái nằm trong bộ nhớ của một tiến trình;
chạy nhiều worker thì mỗi worker có bộ đếm riêng.
"""

import math
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass

Clock = Callable[[], float]
"""Đồng hồ trả về số giây dạng `float` (mốc tùy ý, chỉ cần không đi lùi), như `time.monotonic`."""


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
    - Lần sai ghi nhận trong lúc đang khóa bị bỏ qua (không kéo dài khóa).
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
    """

    def __init__(
        self,
        max_failures: int = 5,
        lockout_seconds: float = 300,
        clock: Clock = time.monotonic,
    ) -> None:
        if max_failures < 1:
            raise ValueError("max_failures phải lớn hơn hoặc bằng 1.")
        if lockout_seconds <= 0:
            raise ValueError("lockout_seconds phải lớn hơn 0.")
        self.max_failures = max_failures
        self.lockout_seconds = lockout_seconds
        self._clock = clock
        self._lock = threading.Lock()
        # Thứ tự chèn theo lần sai gần nhất: mục cũ nhất ở đầu, nên dọn từ đầu là đủ.
        self._entries: OrderedDict[str, _Entry] = OrderedDict()

    def retry_after(self, username: str) -> int:
        """Số giây còn bị khóa (làm tròn lên, dùng được cho header `Retry-After`); 0 khi không khóa."""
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

    def record_success(self, username: str) -> None:
        """Ghi một lần đăng nhập đúng: xóa bộ đếm của username."""
        key = _normalize(username)
        with self._lock:
            self._entries.pop(key, None)
            self._purge(self._clock())

    def __len__(self) -> int:
        """Số username đang được theo dõi (còn bộ đếm hoặc còn bị khóa)."""
        with self._lock:
            self._purge(self._clock())
            return len(self._entries)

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
