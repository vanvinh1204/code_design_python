"""Kiểm thử router đăng nhập API và hàm dựng response đăng nhập chuẩn (`core_kit.web.login`).

App FastAPI dựng trong test với hàm kiểm thông tin đăng nhập và Hàm nạp người dùng giả.
Thời gian luôn qua đồng hồ giả (giờ UTC cho `AuthManager`, giây `float` cho `LoginThrottle`),
không `sleep`.
"""

import importlib
import sys
import threading
from contextlib import ExitStack
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

import core_kit.auth
import core_kit.web
from core_kit.auth import AuthManager, LoginThrottle
from core_kit.auth.throttle import BUSY_RETRY_AFTER
from core_kit.web.auth import UNAUTHORIZED_MESSAGE, WebAuth, install_auth_handlers
from core_kit.web.login import (
    LOGIN_FAILED_MESSAGE,
    REQUIRED_USER_KEYS,
    UserPayloadError,
    build_login_response,
    make_auth_router,
)

KEY = "k3Yq9-vZ2pLr8sXw4tBn6mHc1dJf0gAe"  # 32 ký tự ngẫu nhiên
T0 = datetime(2026, 12, 3, 8, 0, 0, tzinfo=timezone.utc)
LOGIN = "/api/v1/auth/login"
ME = "/api/v1/auth/me"


class UtcClock:
    """Đồng hồ giả cho `AuthManager` (datetime UTC)."""

    def __init__(self) -> None:
        self.now = T0

    def __call__(self) -> datetime:
        return self.now


class SecondsClock:
    """Đồng hồ giả cho `LoginThrottle` (giây dạng `float`)."""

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
    full_name: str
    password: str
    department: str = "Kho"


class UserStore:
    """Kho người dùng giả: hàm kiểm thông tin đăng nhập, Hàm nạp người dùng, hàm dựng `user`."""

    def __init__(self) -> None:
        self.users = {
            1: User(1, "an", "Nguyễn Văn An", "mat-khau-an"),
            2: User(2, "binh", "Trần Thị Bình", "mat-khau-binh"),
        }
        self.check_calls: list[tuple[str, str]] = []

    def check(self, username: str, password: str) -> User | None:
        self.check_calls.append((username, password))
        for user in self.users.values():
            if user.username == username.strip().lower() and user.password == password:
                return user
        return None

    async def check_async(self, username: str, password: str) -> User | None:
        return self.check(username, password)

    def load(self, sub: str) -> User | None:
        return self.users.get(int(sub))

    @staticmethod
    def to_dict(user: User) -> dict[str, Any]:
        return {
            "id": user.id,
            "username": user.username,
            "full_name": user.full_name,
            "department": user.department,
            "permissions": ["scan", "export"],
        }

    @staticmethod
    async def to_dict_async(user: User) -> dict[str, Any]:
        return UserStore.to_dict(user)


@pytest.fixture
def utc_clock() -> UtcClock:
    return UtcClock()


@pytest.fixture
def throttle_clock() -> SecondsClock:
    return SecondsClock()


@pytest.fixture
def manager(utc_clock: UtcClock) -> AuthManager:
    return AuthManager(KEY, clock=utc_clock)


@pytest.fixture
def store() -> UserStore:
    return UserStore()


@pytest.fixture
def web_auth(manager: AuthManager, store: UserStore) -> WebAuth:
    return WebAuth(manager, store.load)


@pytest.fixture
def throttle(throttle_clock: SecondsClock) -> LoginThrottle:
    return LoginThrottle(clock=throttle_clock)


def make_client(
    web_auth: WebAuth,
    store: UserStore,
    *,
    check: Any = None,
    to_dict: Any = None,
    **kwargs: Any,
) -> TestClient:
    app = FastAPI()
    install_auth_handlers(app)
    app.include_router(
        make_auth_router(
            web_auth, check or store.check, to_dict or store.to_dict, **kwargs
        )
    )
    return TestClient(app)


@pytest.fixture
def client(web_auth, store, throttle) -> TestClient:
    return make_client(web_auth, store, throttle=throttle)


def login(client: TestClient, username: str, password: str):
    return client.post(LOGIN, json={"username": username, "password": password})


# ---- Đăng nhập thành công ----


@pytest.mark.parametrize(
    ("check_name", "to_dict_name"),
    [("check", "to_dict"), ("check_async", "to_dict_async")],
)
def test_login_success_returns_standard_body(
    web_auth, store, manager, check_name, to_dict_name
):
    client = make_client(
        web_auth,
        store,
        check=getattr(store, check_name),
        to_dict=getattr(store, to_dict_name),
    )

    response = login(client, "an", "mat-khau-an")

    assert response.status_code == 200
    body = response.json()
    assert set(body) == {"access_token", "token_type", "expires_at", "user"}
    assert body["token_type"] == "bearer"
    assert body["user"] == {
        "id": 1,
        "username": "an",
        "full_name": "Nguyễn Văn An",
        "department": "Kho",
        "permissions": ["scan", "export"],
    }
    assert manager.verify_token(body["access_token"]) == "1"
    assert store.check_calls == [("an", "mat-khau-an")]


def test_expires_at_is_iso_utc_with_z_suffix(client):
    body = login(client, "an", "mat-khau-an").json()

    assert body["expires_at"] == "2026-12-03T20:00:00Z"
    parsed = datetime.fromisoformat(body["expires_at"].replace("Z", "+00:00"))
    assert parsed == T0 + timedelta(minutes=720)


def test_token_from_login_opens_me(client):
    token = login(client, "binh", "mat-khau-binh").json()["access_token"]

    response = client.get(ME, headers={"Authorization": f"Bearer {token}"})

    assert response.status_code == 200
    assert response.json() == UserStore.to_dict(UserStore().users[2])


# ---- Đăng nhập sai ----


def test_wrong_password_and_wrong_username_give_same_401_body(client):
    wrong_password = login(client, "an", "sai-mat-khau")
    wrong_username = login(client, "khong-co", "mat-khau-an")

    assert wrong_password.status_code == 401
    assert wrong_username.status_code == 401
    assert (
        wrong_password.json()
        == wrong_username.json()
        == {"detail": LOGIN_FAILED_MESSAGE}
    )


def test_login_failed_message_differs_from_token_rejection_message():
    assert LOGIN_FAILED_MESSAGE != UNAUTHORIZED_MESSAGE


def test_login_body_requires_username_and_password(client, store):
    response = client.post(LOGIN, json={"username": "an"})

    assert response.status_code == 422
    assert store.check_calls == []


# ---- Khóa đăng nhập tạm ----


def test_fifth_failure_is_401_sixth_is_429_without_calling_checker(client, store):
    for _ in range(5):
        assert login(client, "an", "sai").status_code == 401
    assert len(store.check_calls) == 5

    response = login(client, "an", "mat-khau-an")

    assert response.status_code == 429
    assert response.headers["Retry-After"] == "300"
    assert "300" in response.json()["detail"]
    assert len(store.check_calls) == 5


def test_lockout_ends_after_300_seconds(client, throttle_clock):
    for _ in range(5):
        login(client, "an", "sai")

    throttle_clock.advance(120)
    locked = login(client, "an", "mat-khau-an")
    assert locked.status_code == 429
    assert locked.headers["Retry-After"] == "180"

    throttle_clock.advance(180)
    assert login(client, "an", "mat-khau-an").status_code == 200


def test_successful_login_resets_failure_counter(client):
    for _ in range(4):
        login(client, "an", "sai")
    assert login(client, "an", "mat-khau-an").status_code == 200

    for _ in range(4):
        assert login(client, "an", "sai").status_code == 401
    assert login(client, "an", "mat-khau-an").status_code == 200


def test_username_case_variants_share_one_counter(client):
    for name in ["an", "AN", " An ", "aN", "An"]:
        login(client, name, "sai")

    assert login(client, "an", "mat-khau-an").status_code == 429


def test_unknown_usernames_are_counted_too(client):
    for _ in range(5):
        login(client, "khong-co", "sai")

    assert login(client, "khong-co", "sai").status_code == 429


def test_different_usernames_do_not_affect_each_other(client):
    for _ in range(5):
        login(client, "an", "sai")

    assert login(client, "binh", "mat-khau-binh").status_code == 200


def test_app_can_share_its_throttle_with_the_router(client, throttle):
    for _ in range(5):
        throttle.record_failure("an")  # ví dụ: 5 lần sai ở form đăng nhập web của app

    assert login(client, "an", "mat-khau-an").status_code == 429


def test_parallel_wrong_logins_call_checker_at_most_max_failures_times(
    web_auth, store, throttle
):
    # Hàm kiểm giữ mọi lượt được nhận cho tới khi cả loạt request đã có kết quả
    # (được nhận và đang kiểm, hoặc đã bị từ chối), rồi mới cho chúng trả `None`.
    burst = 12
    state = threading.Condition()
    in_check = 0
    refused = 0
    release = threading.Event()

    def slow_check(username: str, password: str) -> None:
        nonlocal in_check
        with state:
            in_check += 1
            state.notify_all()
        assert release.wait(timeout=10)

    client = make_client(web_auth, store, check=slow_check, throttle=throttle)
    statuses: list[int] = []

    def worker() -> None:
        nonlocal refused
        status = login(client, "an", "sai").status_code
        with state:
            statuses.append(status)
            if status != 401:
                refused += 1
            state.notify_all()

    threads = [threading.Thread(target=worker) for _ in range(burst)]
    for t in threads:
        t.start()
    with state:
        assert state.wait_for(lambda: in_check + refused >= burst, timeout=10)
    release.set()
    for t in threads:
        t.join()

    assert in_check <= throttle.max_failures
    assert statuses.count(401) == in_check
    assert statuses.count(429) == burst - in_check
    assert throttle.retry_after("an") == 300


def test_checker_exception_does_not_use_up_attempts(web_auth, store, throttle):
    def broken_check(username: str, password: str) -> None:
        raise RuntimeError("db down")

    broken = make_client(web_auth, store, check=broken_check, throttle=throttle)
    broken_no_raise = TestClient(broken.app, raise_server_exceptions=False)
    for _ in range(10):
        assert login(broken_no_raise, "an", "sai").status_code == 500

    client = make_client(web_auth, store, throttle=throttle)
    for _ in range(5):
        assert login(client, "an", "sai").status_code == 401
    assert login(client, "an", "sai").status_code == 429


def test_login_refused_while_remaining_slots_are_in_flight(client, throttle):
    with ExitStack() as stack:
        for _ in range(5):
            stack.enter_context(throttle.attempt("an"))

        response = login(client, "an", "mat-khau-an")

    assert response.status_code == 429
    assert response.headers["Retry-After"] == str(BUSY_RETRY_AFTER)
    assert login(client, "an", "mat-khau-an").status_code == 200


def test_router_creates_a_default_throttle(web_auth, store):
    client = make_client(web_auth, store)

    for _ in range(5):
        assert login(client, "an", "sai").status_code == 401
    assert login(client, "an", "mat-khau-an").status_code == 429


# ---- GET /api/v1/auth/me và các route khác ----


def test_me_without_token_is_401(client):
    response = client.get(ME)

    assert response.status_code == 401
    assert response.json() == {"detail": UNAUTHORIZED_MESSAGE}
    assert response.headers["WWW-Authenticate"] == "Bearer"


def test_me_ignores_cookie(client, manager):
    client.cookies.set("access_token", manager.issue_token(1).token)

    assert client.get(ME).status_code == 401


@pytest.mark.parametrize("method", ["post", "get", "delete"])
def test_there_is_no_logout_route(client, method):
    response = getattr(client, method)("/api/v1/auth/logout")

    assert response.status_code in (404, 405)


# ---- Object `user` thiếu khóa bắt buộc ----


@pytest.mark.parametrize("missing", REQUIRED_USER_KEYS)
def test_login_with_user_payload_missing_key_fails_loudly(web_auth, store, missing):
    def to_dict(user: User) -> dict[str, Any]:
        payload = UserStore.to_dict(user)
        del payload[missing]
        return payload

    client = make_client(web_auth, store, to_dict=to_dict)

    with pytest.raises(UserPayloadError, match=missing):
        login(client, "an", "mat-khau-an")


def test_login_with_broken_user_payload_does_not_reset_failure_count(
    web_auth, store, throttle
):
    client = make_client(
        web_auth, store, to_dict=lambda user: {"id": user.id}, throttle=throttle
    )
    for _ in range(4):
        assert login(client, "an", "sai-mat-khau").status_code == 401

    with pytest.raises(UserPayloadError):
        login(client, "an", "mat-khau-an")

    # Lần sai thứ 5 vẫn kích hoạt khóa: lần đăng nhập lỗi 500 ở trên không xóa bộ đếm.
    assert login(client, "an", "sai-mat-khau").status_code == 401
    assert throttle.retry_after("an") > 0


def test_me_with_user_payload_missing_key_fails_loudly(web_auth, store, manager):
    client = make_client(web_auth, store, to_dict=lambda user: {"id": user.id})
    token = manager.issue_token(1).token

    with pytest.raises(UserPayloadError, match="full_name"):
        client.get(ME, headers={"Authorization": f"Bearer {token}"})


# ---- Hàm dựng response đăng nhập chuẩn, dùng độc lập với router ----


def test_build_login_response_standalone(manager):
    payload = {"id": 7, "username": "qr-user", "full_name": "Lê Văn C", "badge": "Q7"}

    body = build_login_response(manager, payload)

    assert body == {
        "access_token": body["access_token"],
        "token_type": "bearer",
        "expires_at": "2026-12-03T20:00:00Z",
        "user": payload,
    }
    assert manager.verify_token(body["access_token"]) == "7"


def test_build_login_response_accepts_web_auth(web_auth, manager):
    body = build_login_response(
        web_auth, {"id": "u-1", "username": "a", "full_name": "A"}
    )

    assert manager.verify_token(body["access_token"]) == "u-1"


def test_build_login_response_in_custom_endpoint(web_auth, store):
    """Endpoint đăng nhập bằng QR do app viết trả cùng hình dạng với đăng nhập mật khẩu."""
    app = FastAPI()
    app.include_router(make_auth_router(web_auth, store.check, store.to_dict))

    @app.post("/api/v1/auth/login-qr")
    def login_qr(code: str) -> dict:
        user = store.users[int(code)]
        return build_login_response(web_auth, store.to_dict(user))

    client = TestClient(app)
    by_qr = client.post("/api/v1/auth/login-qr", params={"code": "2"}).json()
    by_password = login(client, "binh", "mat-khau-binh").json()

    assert set(by_qr) == set(by_password)
    assert by_qr["user"] == by_password["user"]


def test_build_login_response_copies_user_payload(manager):
    payload = {"id": 1, "username": "an", "full_name": "An"}

    body = build_login_response(manager, payload)
    body["user"]["extra"] = True

    assert "extra" not in payload


@pytest.mark.parametrize(
    "payload",
    [
        {"username": "an", "full_name": "An"},
        {"id": 1, "full_name": "An"},
        {"id": 1, "username": "an"},
        {"id": None, "username": "an", "full_name": "An"},
        {"id": "", "username": "an", "full_name": "An"},
    ],
)
def test_build_login_response_rejects_incomplete_payload(manager, payload):
    with pytest.raises(UserPayloadError):
        build_login_response(manager, payload)


def test_build_login_response_rejects_non_mapping(manager):
    with pytest.raises(UserPayloadError, match="dict"):
        build_login_response(manager, ["id", "username", "full_name"])  # type: ignore[arg-type]


def test_user_payload_error_names_every_missing_key(manager):
    with pytest.raises(UserPayloadError) as info:
        build_login_response(manager, {"id": 1})

    assert "username" in str(info.value)
    assert "full_name" in str(info.value)


# ---- Thiếu extra ----


def _forget_modules(monkeypatch, *prefixes: str) -> None:
    """Bỏ module khỏi `sys.modules` để import lại; `undo` khôi phục cả module lẫn thuộc tính trên package cha."""
    for name in list(sys.modules):
        if any(name == p or name.startswith(p + ".") for p in prefixes):
            parent, _, leaf = name.rpartition(".")
            if parent in sys.modules and hasattr(sys.modules[parent], leaf):
                monkeypatch.setattr(sys.modules[parent], leaf, sys.modules[name])
            monkeypatch.delitem(sys.modules, name)


def test_import_without_auth_extra_names_auth_extra(monkeypatch):
    _forget_modules(monkeypatch, "core_kit.web", "core_kit.auth")
    monkeypatch.setitem(sys.modules, "jwt", None)

    with pytest.raises(ImportError, match=r"core_kit\[auth\]"):
        importlib.import_module("core_kit.web.login")

    monkeypatch.undo()
    assert sys.modules["core_kit.web"] is core_kit.web
    assert sys.modules["core_kit.auth"] is core_kit.auth
