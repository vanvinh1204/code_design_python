"""
Phát và kiểm Access Token bằng Khóa ký của app.

Access Token là JWT ký HS256 chứa đúng bốn claim `sub`, `exp`, `iat`, `typ=access`.
Thuật toán cố định, không cấu hình được. Khóa ký được kiểm ngay lúc khởi tạo để app
thiếu hoặc đặt sai `SECRET_KEY` không khởi động được.
"""

from __future__ import annotations

import math
from collections.abc import Callable
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum
from typing import Any

import jwt

ALGORITHM = "HS256"
TOKEN_TYPE = "access"
MIN_SECRET_KEY_LENGTH = 32
MIN_EXPIRE_MINUTES = 1
MAX_EXPIRE_MINUTES = 1440
DEFAULT_EXPIRE_MINUTES = 720
REQUIRED_CLAIMS = ("sub", "exp", "iat", "typ")

# Giá trị mẫu đã biết (so sánh không phân biệt hoa thường, bỏ khoảng trắng hai đầu).
PLACEHOLDER_SECRET_KEYS = frozenset(
    {
        "change-me",
        "changeme",
        "replace-with-strong-secret",
        "default-fallback-secret-key-32bytes",
        "change-this-in-production-secret-key-32bytes",
        "yevscanner-dev-jwt-secret-32chars!!",
    }
)

KEYGEN_COMMAND = 'python -c "import secrets; print(secrets.token_urlsafe(48))"'

Clock = Callable[[], datetime]


class AuthConfigError(ValueError):
    """Cấu hình xác thực sai (Khóa ký, thời hạn token...). Thông điệp không bao giờ chứa giá trị khóa."""


class TokenErrorReason(str, Enum):
    """Mã lý do cố định khi Access Token bị từ chối; dùng để ghi log, không trả cho client."""

    MISSING = "missing"
    """Không có token (None hoặc chuỗi rỗng)."""
    INVALID = "invalid"
    """Sai định dạng, sai chữ ký, sai thuật toán hoặc claim sai kiểu (kể cả `exp` / `iat` là NaN, vô cực)."""
    EXPIRED = "expired"
    """Đã quá `exp` theo đồng hồ của `AuthManager`."""
    WRONG_TYPE = "wrong_type"
    """Claim `typ` khác `access`."""
    MISSING_CLAIM = "missing_claim"
    """Thiếu một trong bốn claim bắt buộc."""


class InvalidTokenError(Exception):
    """Access Token bị từ chối. `reason` là một `TokenErrorReason`; thông điệp không chứa token."""

    def __init__(self, reason: TokenErrorReason) -> None:
        self.reason = reason
        super().__init__(f"Access Token bị từ chối: {reason.value}")


@dataclass(frozen=True)
class IssuedToken:
    """Kết quả phát token: chuỗi Access Token và thời điểm hết hạn (datetime UTC)."""

    token: str
    expires_at: datetime


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _check_secret_key(secret_key: Any) -> str:
    """Trả về Khóa ký nếu hợp lệ; ngược lại ném `AuthConfigError` nêu lý do và lệnh sinh khóa."""
    if hasattr(secret_key, "get_secret_value"):  # pydantic SecretStr
        secret_key = secret_key.get_secret_value()

    if secret_key is None or (isinstance(secret_key, str) and not secret_key.strip()):
        reason = "SECRET_KEY đang trống"
    elif not isinstance(secret_key, str):
        reason = "SECRET_KEY phải là chuỗi"
    elif secret_key.strip().lower() in PLACEHOLDER_SECRET_KEYS:
        reason = "SECRET_KEY đang là giá trị mẫu, chưa được thay"
    elif len(secret_key.strip()) < MIN_SECRET_KEY_LENGTH:
        reason = f"SECRET_KEY ngắn hơn {MIN_SECRET_KEY_LENGTH} ký tự"
    else:
        return secret_key

    raise AuthConfigError(
        f"Khóa ký không hợp lệ: {reason}. Đặt SECRET_KEY trong .env bằng một chuỗi ngẫu nhiên "
        f"tối thiểu {MIN_SECRET_KEY_LENGTH} ký tự, sinh bằng lệnh: {KEYGEN_COMMAND}"
    )


def _check_expire_minutes(expire_minutes: Any) -> int:
    if (
        isinstance(expire_minutes, bool)
        or not isinstance(expire_minutes, int)
        or not MIN_EXPIRE_MINUTES <= expire_minutes <= MAX_EXPIRE_MINUTES
    ):
        raise AuthConfigError(
            f"ACCESS_TOKEN_EXPIRE_MINUTES phải là số nguyên từ {MIN_EXPIRE_MINUTES} tới "
            f"{MAX_EXPIRE_MINUTES} phút (nhận: {expire_minutes!r})."
        )
    return expire_minutes


class AuthManager:
    """
    Phát và kiểm Access Token bằng một Khóa ký.

    Args:
        secret_key: Khóa ký (`SECRET_KEY`). Trống, ngắn hơn 32 ký tự (không tính khoảng trắng
            hai đầu) hoặc là giá trị mẫu thì ném `AuthConfigError` ngay lúc khởi tạo.
        expire_minutes: Thời hạn token tính bằng phút, từ 1 tới 1440 (mặc định 720).
        clock: Hàm trả giờ hiện tại (datetime có múi giờ; không có thì coi là UTC); mặc định
            giờ UTC hệ thống. Cả việc phát lẫn việc kiểm hết hạn đều dùng đồng hồ này.
    """

    def __init__(
        self,
        secret_key: str,
        *,
        expire_minutes: int = DEFAULT_EXPIRE_MINUTES,
        clock: Clock | None = None,
    ) -> None:
        self._secret_key = _check_secret_key(secret_key)
        self._expire = timedelta(minutes=_check_expire_minutes(expire_minutes))
        self._clock: Clock = clock or _utc_now

    @classmethod
    def from_settings(cls, settings: Any, *, clock: Clock | None = None) -> AuthManager:
        """
        Dựng `AuthManager` từ `BaseAppSettings` (hoặc đối tượng tương tự): đọc `secret_key`
        và `access_token_expire_minutes`, không có giá trị dự phòng nào.
        """
        missing = [
            name
            for name in ("secret_key", "access_token_expire_minutes")
            if not hasattr(settings, name)
        ]
        if missing:
            raise AuthConfigError(
                f"Settings thiếu field {', '.join(missing)}; "
                "kế thừa BaseAppSettings hoặc khai báo field này."
            )
        return cls(
            settings.secret_key,
            expire_minutes=settings.access_token_expire_minutes,
            clock=clock,
        )

    def now(self) -> datetime:
        """
        Giờ hiện tại theo đồng hồ của `AuthManager` (datetime UTC có múi giờ).

        Là đồng hồ dùng để phát token và kiểm hết hạn; code ngoài (như `Max-Age` của cookie)
        tính thời gian còn lại của token bằng `issued.expires_at - manager.now()`.
        """
        now = self._clock()
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        return now.astimezone(timezone.utc)

    def issue_token(self, subject: str | int) -> IssuedToken:
        """
        Phát Access Token cho người dùng có định danh `subject` (khóa chính, lưu dạng chuỗi ở `sub`).

        Giờ phát được làm tròn xuống giây (JWT lưu giây nguyên), nên `expires_at` khớp đúng claim `exp`.
        """
        now = self.now().replace(microsecond=0)
        expires_at = now + self._expire
        payload = {
            "sub": str(subject),
            "exp": int(expires_at.timestamp()),
            "iat": int(now.timestamp()),
            "typ": TOKEN_TYPE,
        }
        token = jwt.encode(payload, self._secret_key, algorithm=ALGORITHM)
        return IssuedToken(token=token, expires_at=expires_at)

    def verify_token(self, token: str | None) -> str:
        """
        Kiểm Access Token và trả về giá trị `sub`.

        Ném `InvalidTokenError` với `reason` thuộc `TokenErrorReason` khi token thiếu, sai định
        dạng / chữ ký / thuật toán, thiếu claim, sai `typ` hoặc đã hết hạn theo đồng hồ tiêm vào.
        """
        if token is None or token == "":
            raise InvalidTokenError(TokenErrorReason.MISSING)
        if not isinstance(token, str):
            raise InvalidTokenError(TokenErrorReason.INVALID)

        try:
            # Hết hạn và `iat` so với đồng hồ tiêm vào bên dưới, không theo giờ hệ thống của PyJWT.
            payload = jwt.decode(
                token,
                self._secret_key,
                algorithms=[ALGORITHM],
                options={"verify_exp": False, "verify_iat": False, "verify_nbf": False},
            )
        except jwt.PyJWTError:
            raise InvalidTokenError(TokenErrorReason.INVALID) from None

        if any(claim not in payload for claim in REQUIRED_CLAIMS):
            raise InvalidTokenError(TokenErrorReason.MISSING_CLAIM)

        sub, exp, iat = payload["sub"], payload["exp"], payload["iat"]
        if not isinstance(sub, str) or not _is_number(exp) or not _is_number(iat):
            raise InvalidTokenError(TokenErrorReason.INVALID)

        if payload["typ"] != TOKEN_TYPE:
            raise InvalidTokenError(TokenErrorReason.WRONG_TYPE)

        if self.now().timestamp() >= exp:
            raise InvalidTokenError(TokenErrorReason.EXPIRED)

        return sub


def _is_number(value: Any) -> bool:
    """`True` với `int` / `float` hữu hạn (không phải `bool`, NaN hay vô cực)."""
    return (
        isinstance(value, (int, float))
        and not isinstance(value, bool)
        and math.isfinite(value)
    )
