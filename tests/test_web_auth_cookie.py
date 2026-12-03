"""Kiểm thử phần cookie cho trang web của `core_kit.web.auth` qua `TestClient`.

Dependency cookie, hàm đặt / xóa cookie `access_token`, và exception handler cho đường dẫn
ngoài `/api/` (303 tới trang đăng nhập, trang 403 của app). Thời gian qua đồng hồ giả, không `sleep`.
"""

import logging
from datetime import datetime, timedelta, timezone
from http.cookies import SimpleCookie
from typing import Annotated, Any

import pytest
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, Response
from fastapi.testclient import TestClient

from core_kit.auth import AuthManager
from core_kit.web.auth import (
    ACCESS_TOKEN_COOKIE,
    UNAUTHORIZED_MESSAGE,
    WebAuth,
    install_auth_handlers,
)

KEY = "k3Yq9-vZ2pLr8sXw4tBn6mHc1dJf0gAe"  # 32 ký tự ngẫu nhiên
T0 = datetime(2026, 12, 3, 8, 0, 0, tzinfo=timezone.utc)
FORBIDDEN_DETAIL = "Bạn không có quyền quản trị."


class UtcClock:
    """Đồng hồ giả cho `AuthManager` (datetime UTC)."""

    def __init__(self) -> None:
        self.now = T0

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kwargs: float) -> None:
        self.now += timedelta(**kwargs)


class User:
    def __init__(self, id: int, is_admin: bool = False) -> None:
        self.id = id
        self.is_admin = is_admin


class UserStore:
    def __init__(self) -> None:
        self.users = {"1": User(1), "2": User(2, is_admin=True)}
        self.locked: set[str] = set()
        self.calls: list[str] = []

    def load(self, sub: str) -> User | None:
        self.calls.append(sub)
        if sub in self.locked:
            return None
        return self.users.get(sub)


@pytest.fixture
def utc_clock() -> UtcClock:
    return UtcClock()


@pytest.fixture
def manager(utc_clock: UtcClock) -> AuthManager:
    return AuthManager(KEY, clock=utc_clock)


@pytest.fixture
def store() -> UserStore:
    return UserStore()


def build_app(web_auth: WebAuth, **install_kwargs: Any) -> FastAPI:
    """App thử có cả trang web (cookie) lẫn API (Bearer), mỗi bên một route kiểm quyền."""
    app = FastAPI()
    install_auth_handlers(app, **install_kwargs)

    CookieUser = Annotated[Any, Depends(web_auth.cookie_user)]
    BearerUser = Annotated[Any, Depends(web_auth.bearer_user)]

    def require_admin_page(user: CookieUser) -> Any:
        if not user.is_admin:
            raise HTTPException(status_code=403, detail=FORBIDDEN_DETAIL)
        return user

    def require_admin_api(user: BearerUser) -> Any:
        if not user.is_admin:
            raise HTTPException(status_code=403, detail=FORBIDDEN_DETAIL)
        return user

    @app.get("/")
    def home(user: CookieUser) -> dict:
        return {"id": user.id}

    @app.get("/admin")
    def admin_page(user: Annotated[Any, Depends(require_admin_page)]) -> dict:
        return {"id": user.id}

    @app.post("/items")
    def create_item(user: CookieUser) -> dict:
        return {"id": user.id}

    @app.get("/api/me")
    def api_me(user: BearerUser) -> dict:
        return {"id": user.id}

    @app.get("/api/admin")
    def api_admin(user: Annotated[Any, Depends(require_admin_api)]) -> dict:
        return {"id": user.id}

    @app.get("/api/page-user")
    def api_with_cookie(user: CookieUser) -> dict:
        """Route `/api/` dùng dependency cookie: lỗi vẫn trả JSON 401 theo đường dẫn."""
        return {"id": user.id}

    @app.post("/login-as/{user_id}")
    def login_as(user_id: int) -> Response:
        response = Response(status_code=303, headers={"Location": "/"})
        web_auth.set_login_cookie(response, web_auth.manager.issue_token(user_id))
        return response

    @app.post("/logout")
    def logout() -> Response:
        response = Response(status_code=303, headers={"Location": "/login"})
        web_auth.clear_login_cookie(response)
        return response

    return app


def client_for(
    manager: AuthManager,
    store: UserStore,
    *,
    cookie_secure: bool = False,
    **install_kwargs: Any,
) -> TestClient:
    web_auth = WebAuth(manager, store.load, cookie_secure=cookie_secure)
    return TestClient(build_app(web_auth, **install_kwargs), follow_redirects=False)


def set_cookie_header(response) -> str:
    headers = response.headers.get_list("set-cookie")
    assert len(headers) == 1
    return headers[0]


def cookie_attributes(header: str) -> tuple[SimpleCookie, dict[str, str]]:
    """Tách header `Set-Cookie` thành morsel và tập thuộc tính (tên viết thường)."""
    parsed = SimpleCookie()
    parsed.load(header)
    attrs = {}
    for part in header.split(";")[1:]:
        name, _, value = part.strip().partition("=")
        attrs[name.lower()] = value
    return parsed, attrs


def assert_redirects_to(response, location: str) -> None:
    assert response.status_code == 303
    assert response.headers["location"] == location
    assert "www-authenticate" not in response.headers


# ---- Dependency cookie ----


def test_valid_cookie_lets_page_through(manager, store):
    client = client_for(manager, store)
    client.cookies.set(ACCESS_TOKEN_COOKIE, manager.issue_token(1).token)

    response = client.get("/")

    assert response.status_code == 200
    assert response.json() == {"id": 1}


def test_cookie_name_is_access_token():
    assert ACCESS_TOKEN_COOKIE == "access_token"


def test_missing_cookie_on_page_redirects_to_login(manager, store):
    client = client_for(manager, store)

    assert_redirects_to(client.get("/"), "/login")


def test_valid_bearer_header_without_cookie_is_still_redirected(manager, store):
    client = client_for(manager, store)
    headers = {"Authorization": f"Bearer {manager.issue_token(1).token}"}

    assert_redirects_to(client.get("/", headers=headers), "/login")
    assert store.calls == []


def test_cookie_dependency_shares_the_check_path(manager, store, utc_clock):
    """Token hết hạn, token hỏng, người dùng bị khóa: cùng đường kiểm với Bearer."""
    client = client_for(manager, store)
    token = manager.issue_token(1).token

    client.cookies.set(ACCESS_TOKEN_COOKIE, "not.a.jwt")
    assert_redirects_to(client.get("/"), "/login")

    client.cookies.set(ACCESS_TOKEN_COOKIE, token)
    store.locked.add("1")
    assert_redirects_to(client.get("/"), "/login")
    assert store.calls == ["1"]

    store.locked.clear()
    assert client.get("/").status_code == 200

    utc_clock.advance(minutes=720)
    assert_redirects_to(client.get("/"), "/login")


def test_cookie_dependency_uses_user_cache(manager, store):
    web_auth = WebAuth(manager, store.load, cache_seconds=60, clock=lambda: 0.0)
    client = TestClient(build_app(web_auth), follow_redirects=False)
    client.cookies.set(ACCESS_TOKEN_COOKIE, manager.issue_token(1).token)

    client.get("/")
    client.get("/")

    assert store.calls == ["1"]


def test_cookie_rejection_is_logged_with_cookie_source(
    manager, store, caplog, monkeypatch
):
    monkeypatch.setattr(logging.getLogger("core_kit.web.auth"), "disabled", False)
    client = client_for(manager, store)

    with caplog.at_level(logging.WARNING, logger="core_kit.web.auth"):
        client.get("/")

    assert "cookie" in caplog.text
    assert "missing" in caplog.text


def test_post_page_without_cookie_redirects_with_303(manager, store):
    client = client_for(manager, store)

    assert_redirects_to(client.post("/items"), "/login")


# ---- Đường dẫn trang đăng nhập ----


def test_login_path_can_be_changed(manager, store):
    client = client_for(manager, store, login_path="/dang-nhap")

    assert_redirects_to(client.get("/"), "/dang-nhap")


# ---- 403 trên trang web ----


def test_page_403_without_renderer_is_plain_text(manager, store):
    client = client_for(manager, store)
    client.cookies.set(ACCESS_TOKEN_COOKIE, manager.issue_token(1).token)

    response = client.get("/admin")

    assert response.status_code == 403
    assert response.headers["content-type"].startswith("text/plain")
    assert FORBIDDEN_DETAIL in response.text


def test_page_403_admin_passes(manager, store):
    client = client_for(manager, store)
    client.cookies.set(ACCESS_TOKEN_COOKIE, manager.issue_token(2).token)

    assert client.get("/admin").json() == {"id": 2}


@pytest.mark.parametrize("is_async", [False, True])
def test_page_403_calls_app_renderer(manager, store, is_async):
    calls: list[tuple[str, Any]] = []

    def render(request: Request, exc: HTTPException) -> Response:
        calls.append((request.url.path, exc.detail))
        return HTMLResponse(f"<h1>{exc.detail}</h1>", status_code=403)

    async def render_async(request: Request, exc: HTTPException) -> Response:
        return render(request, exc)

    client = client_for(
        manager, store, render_forbidden=render_async if is_async else render
    )
    client.cookies.set(ACCESS_TOKEN_COOKIE, manager.issue_token(1).token)

    response = client.get("/admin")

    assert response.status_code == 403
    assert response.headers["content-type"].startswith("text/html")
    assert response.text == f"<h1>{FORBIDDEN_DETAIL}</h1>"
    assert calls == [("/admin", FORBIDDEN_DETAIL)]


# ---- `/api/` không đổi ----


def test_api_401_is_unchanged_even_with_login_path_and_renderer(manager, store):
    client = client_for(
        manager,
        store,
        login_path="/dang-nhap",
        render_forbidden=lambda request, exc: HTMLResponse("x", status_code=403),
    )

    for path in ("/api/me", "/api/page-user"):
        response = client.get(path)
        assert response.status_code == 401
        assert response.json() == {"detail": UNAUTHORIZED_MESSAGE}
        assert response.headers["WWW-Authenticate"] == "Bearer"


def test_api_403_is_unchanged_with_renderer(manager, store):
    renderer_calls: list[Any] = []

    def render(request: Request, exc: HTTPException) -> Response:
        renderer_calls.append(exc)
        return HTMLResponse("x", status_code=403)

    client = client_for(manager, store, render_forbidden=render)

    response = client.get(
        "/api/admin",
        headers={"Authorization": f"Bearer {manager.issue_token(1).token}"},
    )

    assert response.status_code == 403
    assert response.json() == {"detail": FORBIDDEN_DETAIL}
    assert renderer_calls == []


# ---- Hàm đặt và xóa cookie ----


@pytest.mark.parametrize("secure", [False, True])
def test_set_login_cookie_has_standard_attributes(manager, store, secure):
    client = client_for(manager, store, cookie_secure=secure)
    issued_token = manager.issue_token(1).token

    response = client.post("/login-as/1")

    parsed, attrs = cookie_attributes(set_cookie_header(response))
    assert parsed[ACCESS_TOKEN_COOKIE].value == issued_token
    assert "httponly" in attrs
    assert attrs["samesite"].lower() == "lax"
    assert attrs["path"] == "/"
    assert attrs["max-age"] == str(720 * 60)
    assert ("secure" in attrs) is secure
    assert "domain" not in attrs


def test_set_login_cookie_max_age_counts_down_to_expires_at(manager, store, utc_clock):
    web_auth = WebAuth(manager, store.load)
    issued = manager.issue_token(1)
    utc_clock.advance(hours=2, seconds=30)

    response = Response()
    web_auth.set_login_cookie(response, issued)

    _, attrs = cookie_attributes(response.headers["set-cookie"])
    expected = int((issued.expires_at - utc_clock.now).total_seconds())
    assert attrs["max-age"] == str(expected) == str(10 * 3600 - 30)


def test_set_login_cookie_rounds_partial_seconds_down(manager, store, utc_clock):
    web_auth = WebAuth(manager, store.load)
    issued = manager.issue_token(1)
    utc_clock.advance(milliseconds=400)

    response = Response()
    web_auth.set_login_cookie(response, issued)

    _, attrs = cookie_attributes(response.headers["set-cookie"])
    assert attrs["max-age"] == str(720 * 60 - 1)


def test_set_login_cookie_for_already_expired_token_has_zero_max_age(
    manager, store, utc_clock
):
    web_auth = WebAuth(manager, store.load)
    issued = manager.issue_token(1)
    utc_clock.advance(minutes=721)

    response = Response()
    web_auth.set_login_cookie(response, issued)

    _, attrs = cookie_attributes(response.headers["set-cookie"])
    assert attrs["max-age"] == "0"


def test_login_cookie_then_page_works_through_browser_client(manager, store):
    client = client_for(manager, store)

    client.post("/login-as/1")

    assert client.get("/").json() == {"id": 1}


@pytest.mark.parametrize("secure", [False, True])
def test_clear_login_cookie_expires_it(manager, store, secure):
    client = client_for(manager, store, cookie_secure=secure)

    response = client.post("/logout")

    parsed, attrs = cookie_attributes(set_cookie_header(response))
    assert ACCESS_TOKEN_COOKIE in parsed
    assert parsed[ACCESS_TOKEN_COOKIE].value == ""
    assert attrs["max-age"] == "0"
    assert attrs["path"] == "/"
    assert "httponly" in attrs
    assert attrs["samesite"].lower() == "lax"
    assert ("secure" in attrs) is secure


def test_logout_removes_cookie_from_browser_client(manager, store):
    client = client_for(manager, store)
    client.post("/login-as/1")
    assert client.get("/").status_code == 200

    client.post("/logout")

    assert ACCESS_TOKEN_COOKIE not in client.cookies
    assert_redirects_to(client.get("/"), "/login")
