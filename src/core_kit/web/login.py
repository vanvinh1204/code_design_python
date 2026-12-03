"""
Đăng nhập API chuẩn: router `POST /api/v1/auth/login`, `GET /api/v1/auth/me` và hàm dựng
response đăng nhập chuẩn.

Cần hai extra `web` và `auth` (như `core_kit.web.auth`): `pip install core_kit[web,auth]`.

App chỉ đưa vào hai hàm của mình (đồng bộ hoặc `async`):

- Hàm kiểm thông tin đăng nhập `check_credentials(username, password)`: trả người dùng hoặc `None`.
  Username không tồn tại thì gọi `core_kit.auth.dummy_verify(password)` trước khi trả `None`.
- Hàm dựng object `user` `user_to_dict(user)`: trả `dict` có ít nhất `id`, `username`, `full_name`;
  field app thêm (quyền, phòng ban, menu) được giữ nguyên. `sub` của Access Token là `str(user["id"])`,
  nên `id` phải là khóa chính mà Hàm nạp người dùng nhận lại.

Lắp ráp tối thiểu:

    auth = WebAuth(AuthManager.from_settings(settings), load_user)
    install_auth_handlers(app)
    app.include_router(make_auth_router(auth, check_credentials, user_to_dict))

Endpoint đăng nhập bằng QR hay khuôn mặt do app viết dùng lại `build_login_response` để response
giống hệt đăng nhập bằng mật khẩu. Không có route logout: client tự bỏ token.
"""

# Không dùng `from __future__ import annotations`: FastAPI phải đọc được annotation của route
# lồng trong `make_auth_router` (tham chiếu biến cục bộ `web_auth`).
import inspect
from collections.abc import Awaitable, Callable, Mapping
from datetime import timezone
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool

# `core_kit.web.auth` đứng trước: nó kiểm extra `auth` và báo `ImportError` nêu tên extra.
from core_kit.web.auth import WebAuth

# isort: split
from core_kit.auth import AuthManager, LoginThrottle

__all__ = [
    "LOGIN_FAILED_MESSAGE",
    "LOGIN_LOCKED_MESSAGE",
    "REQUIRED_USER_KEYS",
    "CredentialChecker",
    "LoginRequest",
    "UserPayloadError",
    "UserToDict",
    "build_login_response",
    "make_auth_router",
]

LOGIN_FAILED_MESSAGE = "Tên đăng nhập hoặc mật khẩu không đúng."
"""Thông báo cố định của 401 khi đăng nhập sai, giống nhau cho sai username và sai mật khẩu."""

LOGIN_LOCKED_MESSAGE = (
    "Đăng nhập sai quá nhiều lần. Vui lòng thử lại sau {seconds} giây."
)
"""Thông báo của 429 khi đang bị Khóa đăng nhập tạm; `{seconds}` là số giây còn phải chờ."""

REQUIRED_USER_KEYS = ("id", "username", "full_name")
"""Khóa bắt buộc của object `user` trong response đăng nhập chuẩn."""

TOKEN_TYPE = "bearer"
AUTH_PREFIX = "/api/v1/auth"

CredentialChecker = Callable[[str, str], "Any | Awaitable[Any]"]
"""Hàm kiểm thông tin đăng nhập: nhận username và mật khẩu, trả người dùng hoặc `None`."""

UserToDict = Callable[[Any], "Mapping[str, Any] | Awaitable[Mapping[str, Any]]"]
"""Hàm dựng object `user` từ đối tượng người dùng của app; phải có `REQUIRED_USER_KEYS`."""


class UserPayloadError(ValueError):
    """Object `user` do app dựng sai hình dạng (không phải `dict`, thiếu khóa bắt buộc, `id` rỗng).

    Là lỗi lập trình của app: lộ ra ngay lần gọi đầu (500 nếu xảy ra trong request).
    """


class LoginRequest(BaseModel):
    """Body JSON của `POST /api/v1/auth/login`."""

    username: str
    password: str


def _check_user_payload(user: Any) -> dict[str, Any]:
    """Trả bản sao `dict` của object `user` nếu đủ khóa bắt buộc; ngược lại ném `UserPayloadError`."""
    if not isinstance(user, Mapping):
        raise UserPayloadError(
            f"Hàm dựng object user phải trả về dict, nhận {type(user).__name__}."
        )
    missing = [key for key in REQUIRED_USER_KEYS if key not in user]
    if missing:
        raise UserPayloadError(
            "Object user của response đăng nhập thiếu khóa bắt buộc: "
            + ", ".join(missing)
            + f" (cần đủ {', '.join(REQUIRED_USER_KEYS)})."
        )
    if user["id"] is None or str(user["id"]) == "":
        raise UserPayloadError(
            "Object user có 'id' rỗng; 'id' là khóa chính dùng làm 'sub' của Access Token."
        )
    return dict(user)


def build_login_response(
    auth: AuthManager | WebAuth, user: Mapping[str, Any]
) -> dict[str, Any]:
    """
    Dựng response đăng nhập chuẩn cho một người dùng đã được xác minh.

    Phát Access Token với `sub = str(user["id"])` và trả đúng bốn khóa: `access_token`,
    `token_type` (`bearer`), `expires_at` (ISO 8601 UTC, hậu tố `Z`), `user` (bản sao của `user`).
    Dùng cho endpoint đăng nhập bằng mật khẩu, QR hay khuôn mặt, để mọi cách đăng nhập trả cùng một
    hình dạng.

    Args:
        auth: `AuthManager` dùng phát token, hoặc `WebAuth` (dùng `auth.manager`).
        user: Object `user` do app dựng, phải có `id`, `username`, `full_name`.

    Raises:
        UserPayloadError: `user` không phải `dict`, thiếu khóa bắt buộc hoặc `id` rỗng.
    """
    payload = _check_user_payload(user)
    manager = auth.manager if isinstance(auth, WebAuth) else auth
    issued = manager.issue_token(str(payload["id"]))
    expires_at = issued.expires_at.astimezone(timezone.utc)
    return {
        "access_token": issued.token,
        "token_type": TOKEN_TYPE,
        "expires_at": expires_at.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "user": payload,
    }


async def _call(fn: Callable[..., Any], *args: Any) -> Any:
    """Gọi hàm của app: `async` thì `await`, đồng bộ thì chạy trong threadpool (bcrypt chậm)."""
    if inspect.iscoroutinefunction(fn) or inspect.iscoroutinefunction(
        type(fn).__call__
    ):
        return await fn(*args)
    result = await run_in_threadpool(fn, *args)
    if inspect.isawaitable(result):
        result = await result
    return result


def make_auth_router(
    web_auth: WebAuth,
    check_credentials: CredentialChecker,
    user_to_dict: UserToDict,
    *,
    throttle: LoginThrottle | None = None,
) -> APIRouter:
    """
    Tạo router đăng nhập API chuẩn; app gắn bằng `app.include_router(...)`.

    - `POST /api/v1/auth/login`, body `{"username", "password"}`:
      - Đang bị Khóa đăng nhập tạm: 429, header `Retry-After` (giây), không gọi `check_credentials`.
        Lượt được nhận qua `throttle.attempt` (nguyên tử), nên request song song cho cùng username
        gọi `check_credentials` tối đa `max_failures` lần; lượt vượt quá cũng nhận 429.
      - `check_credentials` trả `None`: ghi một lần sai, 401 `{"detail": LOGIN_FAILED_MESSAGE}`.
      - Thành công: xóa bộ đếm lần sai, 200 với response đăng nhập chuẩn (`build_login_response`).
    - `GET /api/v1/auth/me` (dependency Bearer): object `user` của người dùng hiện tại.
    - Không có route logout.

    Args:
        web_auth: Đối tượng xác thực; dùng `web_auth.manager` phát token và `web_auth.bearer_user`.
        check_credentials: Hàm kiểm thông tin đăng nhập của app (đồng bộ hoặc `async`).
        user_to_dict: Hàm dựng object `user` của app (đồng bộ hoặc `async`).
        throttle: `LoginThrottle` dùng chung với form đăng nhập web của app (form đó cũng nhận
            lượt qua `throttle.attempt`); `None` thì tạo một `LoginThrottle()` mặc định
            (5 lần sai, khóa 300 giây) riêng cho router.
    """
    login_throttle = throttle if throttle is not None else LoginThrottle()
    router = APIRouter(prefix=AUTH_PREFIX, tags=["auth"])

    async def user_payload(user: Any) -> dict[str, Any]:
        return _check_user_payload(await _call(user_to_dict, user))

    @router.post("/login", response_model=None)
    async def login(body: LoginRequest) -> dict[str, Any] | JSONResponse:
        # Kiểm khóa và giữ chỗ là một thao tác nguyên tử: request song song cho cùng username
        # không thể cùng lọt qua để gọi `check_credentials` quá `max_failures` lần.
        with login_throttle.attempt(body.username) as attempt:
            if not attempt.admitted:
                return JSONResponse(
                    {
                        "detail": LOGIN_LOCKED_MESSAGE.format(
                            seconds=attempt.retry_after
                        )
                    },
                    status_code=429,
                    headers={"Retry-After": str(attempt.retry_after)},
                )

            user = await _call(check_credentials, body.username, body.password)
            if user is None:
                attempt.record_failure()
                return JSONResponse({"detail": LOGIN_FAILED_MESSAGE}, status_code=401)

            attempt.record_success()
        return build_login_response(web_auth, await user_payload(user))

    @router.get("/me", response_model=None)
    async def me(
        user: Annotated[Any, Depends(web_auth.bearer_user)],
    ) -> dict[str, Any]:
        return await user_payload(user)

    return router
