"""Client HTTP chuẩn cho app desktop gọi FastAPI backend.

Giữ **Phiên đăng nhập** (Access Token và `expires_at`) trong bộ nhớ và là chỗ duy nhất
biết phiên đã kết thúc: quá `expires_at` theo đồng hồ tiêm vào, hoặc server trả 401 cho
request đã gửi kèm token. Khi đó client xóa phiên, gọi callback `on_session_end` (nếu có)
và ném `UnauthorizedError`. Không tự gửi lại request, không giữ mật khẩu, không phụ thuộc
Qt hay `core_kit.auth`; app tự nối callback vào signal của mình.
"""

from __future__ import annotations

import threading
import warnings
from collections.abc import Callable
from datetime import datetime, timezone
from enum import Enum
from typing import Any

import httpx


class SessionEndReason(str, Enum):
    """Lý do Phiên đăng nhập kết thúc, truyền vào callback `on_session_end`."""

    EXPIRED = "expired"
    """Đã tới `expires_at` theo đồng hồ của client; request không được gửi."""

    REJECTED = "rejected"
    """Server trả 401 cho request đã gửi kèm token."""


_MESSAGES = {
    SessionEndReason.EXPIRED: "Phiên đăng nhập đã hết hạn. Vui lòng đăng nhập lại.",
    SessionEndReason.REJECTED: "Phiên đăng nhập không còn hiệu lực. Vui lòng đăng nhập lại.",
}


class UnauthorizedError(Exception):
    """Phiên đăng nhập đã kết thúc (hết hạn hoặc bị server từ chối).

    `reason` cho biết lý do; `response` là response 401 khi lý do là bị từ chối, `None` khi
    hết hạn (không có request nào được gửi). Thông điệp bằng tiếng Việt, không chứa token.
    """

    def __init__(
        self, reason: SessionEndReason, response: httpx.Response | None = None
    ):
        super().__init__(_MESSAGES[reason])
        self.reason = reason
        self.response = response


SessionEndCallback = Callable[[SessionEndReason], None]
Clock = Callable[[], datetime]


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _parse_expires_at(value: datetime | str) -> datetime:
    if isinstance(value, str):
        text = value.strip()
        if text.endswith(("Z", "z")):
            text = text[:-1] + "+00:00"
        value = datetime.fromisoformat(text)
    if value.tzinfo is None or value.utcoffset() is None:
        raise ValueError(
            "expires_at phải có múi giờ (ví dụ UTC), không nhận datetime naive."
        )
    return value.astimezone(timezone.utc)


def _warn_set_token_deprecated(what: str) -> None:
    # stacklevel=3: cảnh báo chỉ vào dòng code của app gọi `set_token` / gán `token`.
    warnings.warn(
        f"{what} ngừng khuyến nghị: phiên không có expires_at nên bỏ qua hết hạn phía client. "
        "Dùng `set_session(token, expires_at)`.",
        DeprecationWarning,
        stacklevel=3,
    )


class BaseApiClient:
    """
    Client HTTP chuẩn dùng trong PySide6 Desktop App để giao tiếp với FastAPI Backend.
    Giữ Phiên đăng nhập, tự gắn header `Authorization: Bearer` và tự kết thúc phiên khi
    hết hạn hoặc bị server trả 401.

    Tham số chỉ-từ-khóa:
        on_session_end: callback gọi đúng một lần khi phiên kết thúc ngoài ý app (hết hạn
            hoặc 401), nhận `SessionEndReason`. Không gọi khi app tự xóa phiên.
        clock: hàm trả thời điểm hiện tại có múi giờ; mặc định giờ UTC hệ thống.
        transport: transport `httpx` thay thế (dùng trong test, ví dụ `httpx.MockTransport`).
    """

    def __init__(
        self,
        base_url: str,
        timeout: float = 10.0,
        *,
        on_session_end: SessionEndCallback | None = None,
        clock: Clock | None = None,
        transport: httpx.BaseTransport | None = None,
    ):
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.on_session_end = on_session_end
        self._clock: Clock = clock or _utc_now
        self._lock = threading.Lock()
        self._token: str | None = None
        self._expires_at: datetime | None = None
        self._client = httpx.Client(
            base_url=self.base_url, timeout=self.timeout, transport=transport
        )

    # --- Phiên đăng nhập ---------------------------------------------------

    @property
    def token(self) -> str | None:
        """Access Token của phiên hiện tại; `None` khi chưa đăng nhập hoặc phiên đã kết thúc."""
        return self._token

    @token.setter
    def token(self, value: str | None) -> None:
        """Gán token (API cũ, ngừng khuyến nghị): như `set_token`; gán `None` / chuỗi rỗng thì xóa phiên."""
        # Giữ tương thích với code cũ gán thẳng `client.token = ...`.
        if value:
            _warn_set_token_deprecated("Gán `client.token = ...`")
            self._set_token_without_expiry(value)
        else:
            self.clear_session()

    @property
    def expires_at(self) -> datetime | None:
        """Thời điểm hết hạn (UTC) của phiên; `None` khi không có phiên hoặc phiên đặt bằng `set_token`."""
        return self._expires_at

    def set_session(self, token: str, expires_at: datetime | str) -> None:
        """Lưu Phiên đăng nhập sau khi đăng nhập thành công.

        `expires_at` là datetime có múi giờ hoặc chuỗi ISO 8601 (nhận hậu tố `Z`), đúng như
        field `expires_at` của response đăng nhập chuẩn. Datetime naive thì ném `ValueError`.
        """
        parsed = _parse_expires_at(expires_at)
        with self._lock:
            self._token = token
            self._expires_at = parsed

    def clear_session(self) -> None:
        """Xóa Phiên đăng nhập khi người dùng đăng xuất. Không gọi `on_session_end`."""
        with self._lock:
            self._token = None
            self._expires_at = None

    def set_token(self, token: str) -> None:
        """Lưu Access Token không kèm `expires_at` (API cũ, ngừng khuyến nghị; ném `DeprecationWarning`).

        Phiên đặt kiểu này bỏ qua hết hạn phía client, chỉ kết thúc khi server trả 401.
        Dùng `set_session(token, expires_at)` với `expires_at` của response đăng nhập.
        """
        _warn_set_token_deprecated("`set_token`")
        self._set_token_without_expiry(token)

    def _set_token_without_expiry(self, token: str) -> None:
        with self._lock:
            self._token = token
            self._expires_at = None

    def clear_token(self) -> None:
        """Xóa token khi người dùng đăng xuất (tên cũ của `clear_session`)."""
        self.clear_session()

    def _token_for_request(self) -> str | None:
        """Lấy token gửi kèm request; phiên đã tới `expires_at` thì kết thúc và ném `UnauthorizedError`."""
        with self._lock:
            token, expires_at = self._token, self._expires_at
            if token is None or expires_at is None or self._clock() < expires_at:
                return token
            self._token = None
            self._expires_at = None
        self._notify(SessionEndReason.EXPIRED)
        raise UnauthorizedError(SessionEndReason.EXPIRED)

    def _end_session_if_current(self, token: str) -> bool:
        """Xóa phiên nếu `token` vẫn là token hiện tại; trả `True` khi đã xóa.

        Nhờ vậy nhiều request cùng nhận 401 chỉ gọi callback một lần, và 401 của token cũ
        về muộn không xóa phiên mới mà app vừa đặt.
        """
        with self._lock:
            if self._token != token:
                return False
            self._token = None
            self._expires_at = None
            return True

    def _notify(self, reason: SessionEndReason) -> None:
        if self.on_session_end is not None:
            self.on_session_end(reason)

    # --- Request -----------------------------------------------------------

    @staticmethod
    def _get_headers(token: str | None) -> dict[str, str]:
        headers = {
            "Accept": "application/json",
            "Content-Type": "application/json",
        }
        if token:
            headers["Authorization"] = f"Bearer {token}"
        return headers

    def _request(self, method: str, endpoint: str, **kwargs: Any) -> Any:
        token = self._token_for_request()
        response = self._client.request(
            method, endpoint, headers=self._get_headers(token), **kwargs
        )
        if response.status_code == 401 and token:
            if self._end_session_if_current(token):
                self._notify(SessionEndReason.REJECTED)
            raise UnauthorizedError(SessionEndReason.REJECTED, response)
        response.raise_for_status()
        return response.json()

    def get(
        self, endpoint: str, params: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """Gửi request GET và trả về dữ liệu JSON."""
        return self._request("GET", endpoint, params=params)

    def post(
        self, endpoint: str, json_data: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """Gửi request POST và trả về dữ liệu JSON."""
        return self._request("POST", endpoint, json=json_data)

    def put(
        self, endpoint: str, json_data: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """Gửi request PUT và trả về dữ liệu JSON."""
        return self._request("PUT", endpoint, json=json_data)

    def delete(self, endpoint: str) -> dict[str, Any]:
        """Gửi request DELETE và trả về dữ liệu JSON."""
        return self._request("DELETE", endpoint)

    def close(self):
        """Đóng kết nối client HTTP."""
        self._client.close()
