"""
Phần nối FastAPI cho xác thực: lấy người dùng hiện tại từ Access Token và trả 401 / 403 đúng chuẩn.

Cần hai extra `web` (FastAPI) và `auth` (PyJWT, bcrypt): `pip install core_kit[web,auth]`.
Thiếu extra nào thì import module này ném `ImportError` nêu tên extra đó; `import core_kit.web`
(router `/health`) vẫn chạy được khi không có extra `auth`.

Lắp ráp tối thiểu (trong `entrypoints/api/` hoặc `app.py`):

    auth = WebAuth(AuthManager.from_settings(settings), load_user,
                   cookie_secure=settings.cookie_secure)
    install_auth_handlers(app)

    @router.get("/api/v1/items")
    def items(user: Annotated[User, Depends(auth.bearer_user)]): ...

Mọi lý do từ chối (không có token, sai chữ ký, hết hạn, sai `typ`, người dùng bị khóa...) cho
cùng một 401 với thông báo cố định; lý do cụ thể chỉ ghi log mức WARNING, không bao giờ kèm token.
"""

from __future__ import annotations

import inspect
import logging
import math
import threading
import time
from collections.abc import Awaitable, Callable
from typing import Any, NoReturn

try:
    import bcrypt  # noqa: F401
    import jwt  # noqa: F401
except ImportError:
    raise ImportError(
        "Phần xác thực của core_kit.web cần thư viện 'pyjwt' và 'bcrypt'. Vui lòng cài đặt qua "
        "'pip install core_kit[auth]' (cùng với 'core_kit[web]')."
    ) from None

from fastapi import FastAPI, HTTPException, Request
from fastapi.exception_handlers import http_exception_handler
from fastapi.responses import JSONResponse, Response
from starlette.concurrency import run_in_threadpool
from starlette.exceptions import HTTPException as StarletteHTTPException

from core_kit.auth import AuthConfigError, AuthManager, InvalidTokenError

__all__ = [
    "MAX_CACHE_SECONDS",
    "UNAUTHORIZED_MESSAGE",
    "NotAuthenticatedError",
    "UserLoader",
    "WebAuth",
    "install_auth_handlers",
    "is_api_path",
]

logger = logging.getLogger(__name__)

UNAUTHORIZED_MESSAGE = (
    "Chưa đăng nhập hoặc phiên đăng nhập đã hết hạn. Vui lòng đăng nhập lại."
)
"""Thông báo cố định cho mọi 401 của dependency lấy người dùng, bất kể lý do."""

MAX_CACHE_SECONDS = 60
"""Trần của khoảng nhớ tạm kết quả Hàm nạp người dùng (quy tắc thu hồi của chuẩn)."""

API_PREFIX = "/api"

UserLoader = Callable[[str], "Any | Awaitable[Any]"]
"""Hàm nạp người dùng: nhận `sub` (chuỗi), trả người dùng còn hiệu lực hoặc `None`. Đồng bộ hoặc `async`."""

SecondsClock = Callable[[], float]
"""Đồng hồ trả số giây dạng `float` (mốc tùy ý, không đi lùi), như `time.monotonic`."""

# Lý do từ chối ngoài `TokenErrorReason`, chỉ dùng để ghi log.
REASON_MALFORMED_HEADER = "malformed_header"
REASON_USER_NOT_FOUND = "user_not_found"


class NotAuthenticatedError(HTTPException):
    """
    Lỗi xác thực: 401, `{"detail": UNAUTHORIZED_MESSAGE}`, header `WWW-Authenticate: Bearer`.

    Là `HTTPException` nên app quên gọi `install_auth_handlers` vẫn nhận đúng 401 JSON;
    `install_auth_handlers` quyết định cách trả theo đường dẫn (API hay trang web).
    """

    def __init__(self) -> None:
        super().__init__(
            status_code=401,
            detail=UNAUTHORIZED_MESSAGE,
            headers={"WWW-Authenticate": "Bearer"},
        )


def is_api_path(path: str) -> bool:
    """`True` khi `path` là `/api` hoặc bắt đầu bằng `/api/` (lỗi trả JSON); ngược lại là trang web."""
    return path == API_PREFIX or path.startswith(API_PREFIX + "/")


def _is_async_callable(fn: Any) -> bool:
    """`True` với hàm `async def` và với đối tượng có `async def __call__`."""
    return inspect.iscoroutinefunction(fn) or inspect.iscoroutinefunction(
        type(fn).__call__
    )


def _check_cache_seconds(cache_seconds: Any) -> float:
    if (
        isinstance(cache_seconds, bool)
        or not isinstance(cache_seconds, (int, float))
        or not math.isfinite(cache_seconds)
        or not 0 <= cache_seconds <= MAX_CACHE_SECONDS
    ):
        raise AuthConfigError(
            f"Số giây nhớ tạm người dùng phải từ 0 tới {MAX_CACHE_SECONDS} (nhận: {cache_seconds!r})."
        )
    return cache_seconds


class WebAuth:
    """
    Đối tượng xác thực của app FastAPI: kiểm Access Token rồi gọi Hàm nạp người dùng.

    Server không giữ trạng thái phiên: mỗi request đều gọi Hàm nạp người dùng (hoặc lấy từ nhớ
    tạm), nên Người dùng bị khóa mất quyền ở request kế tiếp (chậm nhất `cache_seconds` giây).

    Args:
        manager: `AuthManager` dùng kiểm Access Token.
        load_user: Hàm nạp người dùng, nhận `sub` (chuỗi) và trả đối tượng người dùng của app
            hoặc `None` khi không tồn tại / bị khóa. Đồng bộ (chạy trong threadpool) hoặc `async`.
            Đối tượng trả ra được đưa nguyên vẹn cho route; `core_kit` không soi vào.
        cookie_secure: Bật cờ `Secure` cho cookie `access_token` (`settings.cookie_secure`).
        cache_seconds: Số giây nhớ tạm kết quả khác `None` của Hàm nạp người dùng, theo `sub`
            (mặc định 0 = không nhớ, tối đa 60; ngoài khoảng thì ném `AuthConfigError`).
        clock: Đồng hồ cho nhớ tạm, trả số giây `float` (mặc định `time.monotonic`).
    """

    def __init__(
        self,
        manager: AuthManager,
        load_user: UserLoader,
        *,
        cookie_secure: bool = False,
        cache_seconds: float = 0,
        clock: SecondsClock = time.monotonic,
    ) -> None:
        self._manager = manager
        self._load_user = load_user
        self._load_is_async = _is_async_callable(load_user)
        self._cookie_secure = bool(cookie_secure)
        self._cache_seconds = _check_cache_seconds(cache_seconds)
        self._clock = clock
        self._cache: dict[str, tuple[float, Any]] = {}
        self._cache_lock = threading.Lock()

    @property
    def manager(self) -> AuthManager:
        """`AuthManager` dùng để kiểm (và phát) Access Token."""
        return self._manager

    @property
    def cookie_secure(self) -> bool:
        """Cookie `access_token` có cờ `Secure` hay không."""
        return self._cookie_secure

    @property
    def cache_seconds(self) -> float:
        """Số giây nhớ tạm kết quả Hàm nạp người dùng (0 = không nhớ)."""
        return self._cache_seconds

    async def bearer_user(self, request: Request) -> Any:
        """
        Dependency lấy người dùng hiện tại từ header `Authorization: Bearer <token>`.

        Chỉ đọc header, bỏ qua cookie. Lỗi thì ném `NotAuthenticatedError` (401).
        Dùng: `user: Annotated[User, Depends(auth.bearer_user)]`.
        """
        header = request.headers.get("authorization")
        if header is None:
            return await self.authenticate(None, source="bearer", path=request.url.path)
        parts = header.split()
        if len(parts) != 2 or parts[0].lower() != "bearer":
            self._reject(
                REASON_MALFORMED_HEADER, source="bearer", path=request.url.path
            )
        return await self.authenticate(parts[1], source="bearer", path=request.url.path)

    async def authenticate(
        self, token: str | None, *, source: str = "token", path: str = ""
    ) -> Any:
        """
        Đường kiểm dùng chung cho mọi cách gửi token: kiểm Access Token, nạp người dùng (qua nhớ
        tạm), trả đối tượng người dùng. Lỗi thì ghi log lý do và ném `NotAuthenticatedError`.

        Args:
            token: Chuỗi Access Token thô (đã bỏ tiền tố `Bearer`), hoặc `None` khi không có.
            source: Nguồn token, chỉ dùng cho log (`bearer`, `cookie`...).
            path: Đường dẫn request, chỉ dùng cho log.
        """
        try:
            sub = self._manager.verify_token(token)
        except InvalidTokenError as exc:
            self._reject(exc.reason.value, source=source, path=path)

        user = await self._load_cached(sub)
        if user is None:
            self._reject(REASON_USER_NOT_FOUND, source=source, path=path, sub=sub)
        return user

    async def _load_cached(self, sub: str) -> Any:
        if self._cache_seconds > 0:
            now = self._clock()
            with self._cache_lock:
                hit = self._cache.get(sub)
                if hit is not None and now < hit[0]:
                    return hit[1]

        user = await self._call_loader(sub)

        if self._cache_seconds > 0 and user is not None:
            now = self._clock()
            with self._cache_lock:
                # Dọn mục hết hạn để bộ nhớ không phình theo số người dùng từng đăng nhập.
                for key in [k for k, (until, _) in self._cache.items() if until <= now]:
                    del self._cache[key]
                self._cache[sub] = (now + self._cache_seconds, user)
        return user

    async def _call_loader(self, sub: str) -> Any:
        if self._load_is_async:
            return await self._load_user(sub)
        result = await run_in_threadpool(self._load_user, sub)
        if inspect.isawaitable(result):
            result = await result
        return result

    def _reject(
        self, reason: str, *, source: str, path: str, sub: str | None = None
    ) -> NoReturn:
        """Ghi log lý do (không kèm token) rồi ném `NotAuthenticatedError`."""
        detail = f" sub={sub}" if sub is not None else ""
        logger.warning(
            "Từ chối xác thực qua %s tại %s: %s%s", source, path or "-", reason, detail
        )
        raise NotAuthenticatedError()


def _unauthorized_json(exc: NotAuthenticatedError) -> Response:
    return JSONResponse(
        {"detail": exc.detail}, status_code=exc.status_code, headers=exc.headers
    )


def install_auth_handlers(app: FastAPI) -> None:
    """
    Gắn exception handler xác thực vào app; gọi một lần sau khi tạo `FastAPI()`.

    - Lỗi xác thực (`NotAuthenticatedError`): 401, `{"detail": UNAUTHORIZED_MESSAGE}`,
      header `WWW-Authenticate: Bearer`.
    - 403 (`HTTPException(status_code=403, detail=...)` do dependency kiểm quyền của app ném):
      `{"detail": ...}`.

    Hiện mọi đường dẫn trả như `/api/`; `is_api_path` là chỗ phân nhánh API với trang web.
    Chỉ chiếm handler của `NotAuthenticatedError` và của mã 403; các lỗi HTTP khác giữ cách xử lý
    mặc định của FastAPI.
    """

    async def on_not_authenticated(request: Request, exc: Exception) -> Response:
        assert isinstance(exc, NotAuthenticatedError)
        return _unauthorized_json(exc)

    async def on_forbidden(request: Request, exc: Exception) -> Response:
        assert isinstance(exc, StarletteHTTPException)
        return await http_exception_handler(request, exc)

    app.add_exception_handler(NotAuthenticatedError, on_not_authenticated)
    app.add_exception_handler(403, on_forbidden)
