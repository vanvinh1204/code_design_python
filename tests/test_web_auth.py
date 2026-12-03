"""Kiểm thử phần nối FastAPI cho xác thực (`core_kit.web.auth`) qua `TestClient`.

App FastAPI dựng trong test với Hàm nạp người dùng giả. Thời gian luôn qua đồng hồ giả
(giờ UTC cho `AuthManager`, giây `float` cho nhớ tạm), không `sleep`.
"""

import asyncio
import importlib
import logging
import sys
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Annotated, Any

import jwt
import pytest
from fastapi import Depends, FastAPI, HTTPException
from fastapi.testclient import TestClient

import core_kit.auth
import core_kit.web
from core_kit.auth import AuthConfigError, AuthManager
from core_kit.web.auth import (
    UNAUTHORIZED_MESSAGE,
    NotAuthenticatedError,
    WebAuth,
    install_auth_handlers,
    is_api_path,
)

KEY = "k3Yq9-vZ2pLr8sXw4tBn6mHc1dJf0gAe"  # 32 ký tự ngẫu nhiên
OTHER_KEY = "Zx8-Qw7Er6Ty5Ui4Op3As2Df1Gh0JkLm"
T0 = datetime(2026, 12, 3, 8, 0, 0, tzinfo=timezone.utc)
UNAUTHORIZED_BODY = {"detail": UNAUTHORIZED_MESSAGE}


class UtcClock:
    """Đồng hồ giả cho `AuthManager` (datetime UTC)."""

    def __init__(self) -> None:
        self.now = T0

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kwargs: float) -> None:
        self.now += timedelta(**kwargs)


class SecondsClock:
    """Đồng hồ giả cho nhớ tạm (giây dạng `float`)."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now

    def advance(self, seconds: float) -> None:
        self.now += seconds


@dataclass
class User:
    id: int
    username: str
    is_admin: bool = False


class UserStore:
    """Kho người dùng giả: Hàm nạp người dùng trả `None` khi người dùng không có hoặc bị khóa."""

    def __init__(self) -> None:
        self.users = {"1": User(1, "an"), "2": User(2, "binh", is_admin=True)}
        self.locked: set[str] = set()
        self.calls: list[str] = []

    def load(self, sub: str) -> User | None:
        self.calls.append(sub)
        if sub in self.locked:
            return None
        return self.users.get(sub)

    async def load_async(self, sub: str) -> User | None:
        return self.load(sub)


@pytest.fixture
def utc_clock() -> UtcClock:
    return UtcClock()


@pytest.fixture
def cache_clock() -> SecondsClock:
    return SecondsClock()


@pytest.fixture
def manager(utc_clock: UtcClock) -> AuthManager:
    return AuthManager(KEY, clock=utc_clock)


@pytest.fixture
def store() -> UserStore:
    return UserStore()


def build_app(web_auth: WebAuth, *, install: bool = True) -> tuple[FastAPI, list[Any]]:
    """App thử: `/api/me` cần Bearer, `/api/admin` xếp chồng kiểm quyền, `/pages/me` cũng dùng Bearer."""
    app = FastAPI()
    if install:
        install_auth_handlers(app)
    received: list[Any] = []

    CurrentUser = Annotated[Any, Depends(web_auth.bearer_user)]

    def require_admin(user: CurrentUser) -> Any:
        if not user.is_admin:
            raise HTTPException(status_code=403, detail="Bạn không có quyền quản trị.")
        return user

    @app.get("/api/me")
    def me(user: CurrentUser) -> dict:
        received.append(user)
        return {"id": user.id}

    @app.get("/api/admin")
    def admin(user: Annotated[Any, Depends(require_admin)]) -> dict:
        return {"id": user.id}

    @app.get("/api/missing")
    def missing() -> dict:
        raise HTTPException(status_code=404, detail="Không tìm thấy.")

    return app, received


def bearer(token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {token}"}


def client_for(
    manager: AuthManager, store: UserStore, **kwargs: Any
) -> tuple[TestClient, list[Any]]:
    app, received = build_app(WebAuth(manager, store.load, **kwargs))
    return TestClient(app), received


def assert_unauthorized(response) -> None:
    assert response.status_code == 401
    assert response.json() == UNAUTHORIZED_BODY
    assert response.headers["WWW-Authenticate"] == "Bearer"


# ---- Dựng đối tượng xác thực ----


def test_cache_seconds_defaults_to_zero_and_accepts_up_to_60(manager, store):
    assert WebAuth(manager, store.load).cache_seconds == 0
    assert WebAuth(manager, store.load, cache_seconds=60).cache_seconds == 60


@pytest.mark.parametrize("seconds", [61, 60.5, -1, 3600])
def test_cache_seconds_out_of_range_is_rejected(manager, store, seconds):
    with pytest.raises(AuthConfigError, match="60"):
        WebAuth(manager, store.load, cache_seconds=seconds)


def test_cookie_secure_flag_is_kept(manager, store):
    assert WebAuth(manager, store.load).cookie_secure is False
    assert WebAuth(manager, store.load, cookie_secure=True).cookie_secure is True


def test_manager_is_exposed(manager, store):
    assert WebAuth(manager, store.load).manager is manager


# ---- Dependency Bearer ----


@pytest.mark.parametrize("loader_name", ["load", "load_async"])
def test_valid_bearer_token_gives_route_the_loaded_user_object(
    manager, store, loader_name
):
    app, received = build_app(WebAuth(manager, getattr(store, loader_name)))
    token = manager.issue_token(1).token

    response = TestClient(app).get("/api/me", headers=bearer(token))

    assert response.status_code == 200
    assert response.json() == {"id": 1}
    assert received == [store.users["1"]]
    assert received[0] is store.users["1"]
    assert store.calls == ["1"]


def test_bearer_scheme_is_case_insensitive(manager, store):
    client, _ = client_for(manager, store)
    token = manager.issue_token(1).token

    assert (
        client.get("/api/me", headers={"Authorization": f"bearer {token}"}).status_code
        == 200
    )


def test_missing_header_is_401(manager, store):
    client, _ = client_for(manager, store)

    assert_unauthorized(client.get("/api/me"))


@pytest.mark.parametrize(
    "header",
    ["Basic YW46cGFzcw==", "Token abc", "Bearer", "Bearer ", "Bearer a b", "abc"],
)
def test_malformed_authorization_header_is_401(manager, store, header):
    client, _ = client_for(manager, store)

    assert_unauthorized(client.get("/api/me", headers={"Authorization": header}))
    assert store.calls == []


def test_broken_token_is_401(manager, store):
    client, _ = client_for(manager, store)

    assert_unauthorized(client.get("/api/me", headers=bearer("not.a.jwt")))


def test_token_signed_with_other_key_is_401(manager, store, utc_clock):
    other = AuthManager(OTHER_KEY, clock=utc_clock).issue_token(1).token
    client, _ = client_for(manager, store)

    assert_unauthorized(client.get("/api/me", headers=bearer(other)))


def test_expired_token_is_401(manager, store, utc_clock):
    client, _ = client_for(manager, store)
    token = manager.issue_token(1).token

    utc_clock.advance(minutes=720)

    assert_unauthorized(client.get("/api/me", headers=bearer(token)))
    assert store.calls == []


def test_wrong_typ_is_401(manager, store):
    payload = {
        "sub": "1",
        "iat": int(T0.timestamp()),
        "exp": int((T0 + timedelta(hours=1)).timestamp()),
        "typ": "refresh",
    }
    client, _ = client_for(manager, store)

    assert_unauthorized(
        client.get(
            "/api/me", headers=bearer(jwt.encode(payload, KEY, algorithm="HS256"))
        )
    )


def test_unknown_user_is_401(manager, store):
    client, _ = client_for(manager, store)

    assert_unauthorized(
        client.get("/api/me", headers=bearer(manager.issue_token(99).token))
    )


def test_valid_cookie_without_header_is_401(manager, store):
    client, _ = client_for(manager, store)
    client.cookies.set("access_token", manager.issue_token(1).token)

    assert_unauthorized(client.get("/api/me"))


def test_401_without_installed_handlers_is_still_json_with_www_authenticate(
    manager, store
):
    app, _ = build_app(WebAuth(manager, store.load), install=False)

    assert_unauthorized(TestClient(app).get("/api/me"))


# ---- Ghi log lý do ----


@pytest.fixture(autouse=True)
def _auth_logger_enabled(monkeypatch):
    """`fileConfig` của Alembic (test migration chạy trước) tắt các logger đã tồn tại; bật lại cho test."""
    monkeypatch.setattr(logging.getLogger("core_kit.web.auth"), "disabled", False)


@pytest.mark.parametrize(
    ("make_header", "reason"),
    [
        (lambda m, c: {}, "missing"),
        (lambda m, c: {"Authorization": "Basic abc"}, "malformed_header"),
        (lambda m, c: bearer("not.a.jwt"), "invalid"),
        (lambda m, c: bearer(m.issue_token(99).token), "user_not_found"),
    ],
)
def test_rejection_reason_is_logged_as_warning(
    manager, store, caplog, make_header, reason
):
    client, _ = client_for(manager, store)
    headers = make_header(manager, client)

    with caplog.at_level(logging.WARNING, logger="core_kit.web.auth"):
        client.get("/api/me", headers=headers)

    records = [r for r in caplog.records if r.name == "core_kit.web.auth"]
    assert len(records) == 1
    assert records[0].levelno == logging.WARNING
    assert reason in records[0].getMessage()


def test_expired_reason_is_logged_without_the_token(manager, store, utc_clock, caplog):
    client, _ = client_for(manager, store)
    token = manager.issue_token(1).token
    utc_clock.advance(hours=13)

    with caplog.at_level(logging.WARNING, logger="core_kit.web.auth"):
        client.get("/api/me", headers=bearer(token))

    message = caplog.records[-1].getMessage()
    assert "expired" in message
    assert token not in caplog.text
    assert token.split(".")[2] not in caplog.text


def test_locked_user_log_names_reason_and_sub_but_not_token(manager, store, caplog):
    client, _ = client_for(manager, store)
    token = manager.issue_token(1).token
    store.locked.add("1")

    with caplog.at_level(logging.WARNING, logger="core_kit.web.auth"):
        client.get("/api/me", headers=bearer(token))

    assert "user_not_found" in caplog.text
    assert "sub=1" in caplog.text
    assert token not in caplog.text


# ---- Thu hồi và nhớ tạm ----


def test_locked_user_is_rejected_on_next_request_without_cache(manager, store):
    client, _ = client_for(manager, store)
    headers = bearer(manager.issue_token(1).token)

    assert client.get("/api/me", headers=headers).status_code == 200
    store.locked.add("1")

    assert_unauthorized(client.get("/api/me", headers=headers))


def test_without_cache_loader_runs_every_request(manager, store):
    client, _ = client_for(manager, store)
    headers = bearer(manager.issue_token(1).token)

    client.get("/api/me", headers=headers)
    client.get("/api/me", headers=headers)

    assert store.calls == ["1", "1"]


def test_cache_skips_loader_within_window_and_reloads_after(
    manager, store, cache_clock
):
    client, _ = client_for(manager, store, cache_seconds=60, clock=cache_clock)
    headers = bearer(manager.issue_token(1).token)

    assert client.get("/api/me", headers=headers).status_code == 200
    cache_clock.advance(59)
    assert client.get("/api/me", headers=headers).status_code == 200
    assert store.calls == ["1"]

    cache_clock.advance(1)
    assert client.get("/api/me", headers=headers).status_code == 200
    assert store.calls == ["1", "1"]


def test_cached_user_keeps_access_until_window_ends_then_401(
    manager, store, cache_clock
):
    client, _ = client_for(manager, store, cache_seconds=60, clock=cache_clock)
    headers = bearer(manager.issue_token(1).token)
    assert client.get("/api/me", headers=headers).status_code == 200

    store.locked.add("1")
    cache_clock.advance(30)
    assert client.get("/api/me", headers=headers).status_code == 200

    cache_clock.advance(30)
    assert_unauthorized(client.get("/api/me", headers=headers))


def test_cache_window_starts_when_the_load_begins(manager, store, cache_clock):
    # Hàm nạp chậm 30 giây: khoảng nhớ tạm vẫn tính từ lúc bắt đầu nạp,
    # nên người dùng bị khóa mất quyền chậm nhất `cache_seconds` giây sau lần nạp đó.
    def slow_load(sub: str) -> User | None:
        user = store.load(sub)
        cache_clock.advance(30)
        return user

    app, _ = build_app(
        WebAuth(manager, slow_load, cache_seconds=60, clock=cache_clock)
    )
    client = TestClient(app)
    headers = bearer(manager.issue_token(1).token)
    assert client.get("/api/me", headers=headers).status_code == 200

    store.locked.add("1")
    cache_clock.advance(30)  # 60 giây kể từ lúc bắt đầu nạp

    assert_unauthorized(client.get("/api/me", headers=headers))


def test_cache_does_not_remember_none(manager, store, cache_clock):
    client, _ = client_for(manager, store, cache_seconds=60, clock=cache_clock)
    headers = bearer(manager.issue_token(1).token)
    store.locked.add("1")

    assert_unauthorized(client.get("/api/me", headers=headers))
    store.locked.clear()

    assert client.get("/api/me", headers=headers).status_code == 200
    assert store.calls == ["1", "1"]


def test_cache_is_keyed_by_sub(manager, store, cache_clock):
    client, received = client_for(manager, store, cache_seconds=60, clock=cache_clock)

    client.get("/api/me", headers=bearer(manager.issue_token(1).token))
    client.get("/api/me", headers=bearer(manager.issue_token(2).token))
    client.get("/api/me", headers=bearer(manager.issue_token(1).token))

    assert [u.id for u in received] == [1, 2, 1]
    assert store.calls == ["1", "2"]


def test_cache_does_not_outlive_token_expiry(manager, store, utc_clock, cache_clock):
    client, _ = client_for(manager, store, cache_seconds=60, clock=cache_clock)
    token = manager.issue_token(1).token
    assert client.get("/api/me", headers=bearer(token)).status_code == 200

    utc_clock.advance(minutes=720)

    assert_unauthorized(client.get("/api/me", headers=bearer(token)))


# ---- Gọi thẳng đường kiểm dùng chung ----


def test_authenticate_returns_loaded_user(manager, store):
    web_auth = WebAuth(manager, store.load_async)

    assert (
        asyncio.run(web_auth.authenticate(manager.issue_token(2).token))
        is store.users["2"]
    )


def test_authenticate_raises_not_authenticated(manager, store):
    web_auth = WebAuth(manager, store.load)

    with pytest.raises(NotAuthenticatedError) as info:
        asyncio.run(web_auth.authenticate(None))

    assert info.value.status_code == 401
    assert info.value.detail == UNAUTHORIZED_MESSAGE


# ---- 403 và các lỗi HTTP khác ----


def test_permission_dependency_stacked_on_bearer_returns_403_json(manager, store):
    client, _ = client_for(manager, store)

    response = client.get("/api/admin", headers=bearer(manager.issue_token(1).token))

    assert response.status_code == 403
    assert response.json() == {"detail": "Bạn không có quyền quản trị."}


def test_permission_dependency_lets_admin_through(manager, store):
    client, _ = client_for(manager, store)

    assert client.get(
        "/api/admin", headers=bearer(manager.issue_token(2).token)
    ).json() == {"id": 2}


def test_permission_dependency_still_401_without_token(manager, store):
    client, _ = client_for(manager, store)

    assert_unauthorized(client.get("/api/admin"))


def test_other_http_errors_keep_default_handling(manager, store):
    client, _ = client_for(manager, store)

    response = client.get("/api/missing")

    assert response.status_code == 404
    assert response.json() == {"detail": "Không tìm thấy."}


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("/api", True),
        ("/api/", True),
        ("/api/v1/auth/me", True),
        ("/apix", False),
        ("/", False),
        ("/login", False),
    ],
)
def test_is_api_path(path, expected):
    assert is_api_path(path) is expected


# ---- Thiếu extra ----


def _forget_modules(monkeypatch, *prefixes: str) -> None:
    """Bỏ module khỏi `sys.modules` để import lại; `undo` khôi phục cả module lẫn thuộc tính trên package cha."""
    for name in list(sys.modules):
        if any(name == p or name.startswith(p + ".") for p in prefixes):
            parent, _, leaf = name.rpartition(".")
            if parent in sys.modules and hasattr(sys.modules[parent], leaf):
                monkeypatch.setattr(sys.modules[parent], leaf, sys.modules[name])
            monkeypatch.delitem(sys.modules, name)


def test_import_without_fastapi_names_web_extra(monkeypatch):
    _forget_modules(monkeypatch, "core_kit.web")
    monkeypatch.setitem(sys.modules, "fastapi", None)

    with pytest.raises(ImportError, match=r"core_kit\[web\]"):
        importlib.import_module("core_kit.web.auth")

    monkeypatch.undo()
    assert importlib.import_module("core_kit.web.auth").WebAuth is WebAuth


@pytest.mark.parametrize("missing", ["jwt", "bcrypt"])
def test_import_without_auth_extra_names_auth_extra(monkeypatch, missing):
    _forget_modules(monkeypatch, "core_kit.web", "core_kit.auth")
    monkeypatch.setitem(sys.modules, missing, None)

    with pytest.raises(ImportError, match=r"core_kit\[auth\]"):
        importlib.import_module("core_kit.web.auth")

    monkeypatch.undo()
    assert importlib.import_module("core_kit.web.auth").WebAuth is WebAuth


def test_health_router_still_imports_without_auth_extra(monkeypatch):
    """App chỉ dùng router `/health` không cần extra `auth`."""
    _forget_modules(monkeypatch, "core_kit.web", "core_kit.auth")
    monkeypatch.setitem(sys.modules, "jwt", None)
    monkeypatch.setitem(sys.modules, "bcrypt", None)

    web = importlib.import_module("core_kit.web")

    app = FastAPI()
    app.include_router(web.make_health_router("1.0.0"))
    assert TestClient(app).get("/health").json() == {"status": "ok", "version": "1.0.0"}

    monkeypatch.undo()
    assert sys.modules["core_kit.web"] is core_kit.web
    assert sys.modules["core_kit.auth"] is core_kit.auth
