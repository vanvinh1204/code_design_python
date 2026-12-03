"""Kiểm thử xử lý 401 và hết hạn của `BaseApiClient` qua transport giả của `httpx`.

Không gửi request thật, không `sleep`: thời gian đi qua đồng hồ tiêm vào.
"""

from __future__ import annotations

import subprocess
import sys
import warnings
from datetime import datetime, timedelta, timezone

import httpx
import pytest

from core_kit.api_client import BaseApiClient, SessionEndReason, UnauthorizedError

T0 = datetime(2026, 12, 3, 8, 0, 0, tzinfo=timezone.utc)
BASE_URL = "http://server.test"


class FakeClock:
    """Đồng hồ giả: trả thời điểm đặt sẵn, tua tới bằng `advance`."""

    def __init__(self, now: datetime = T0):
        self.now = now

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kwargs: float) -> None:
        self.now += timedelta(**kwargs)


class FakeServer:
    """Transport giả: ghi lại mọi request, trả mã trạng thái theo đường dẫn."""

    def __init__(self, status_by_path: dict[str, int] | None = None):
        self.status_by_path = status_by_path or {}
        self.requests: list[httpx.Request] = []

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        status = self.status_by_path.get(request.url.path, 200)
        if status == 401:
            return httpx.Response(401, json={"detail": "Phiên đăng nhập không hợp lệ"})
        return httpx.Response(
            status,
            json={
                "method": request.method,
                "path": request.url.path,
                "authorization": request.headers.get("Authorization"),
            },
        )

    @property
    def transport(self) -> httpx.MockTransport:
        return httpx.MockTransport(self.handler)


class Recorder:
    """Callback giả ghi lại các lý do kết thúc phiên."""

    def __init__(self):
        self.reasons: list[SessionEndReason] = []

    def __call__(self, reason: SessionEndReason) -> None:
        self.reasons.append(reason)


def make_client(
    server: FakeServer, clock: FakeClock | None = None, recorder: Recorder | None = None
):
    return BaseApiClient(
        BASE_URL,
        on_session_end=recorder,
        clock=clock or FakeClock(),
        transport=server.transport,
    )


# --- Phiên hợp lệ: hành vi cũ giữ nguyên ---------------------------------


def test_valid_session_sends_bearer_token_on_all_verbs():
    server = FakeServer()
    client = make_client(server)
    client.set_session("tok-123", T0 + timedelta(hours=12))

    assert client.get("/api/v1/items", params={"q": "a"})["method"] == "GET"
    assert client.post("/api/v1/items", json_data={"x": 1})["method"] == "POST"
    assert client.put("/api/v1/items/1", json_data={"x": 2})["method"] == "PUT"
    assert client.delete("/api/v1/items/1")["method"] == "DELETE"

    assert [r.headers["Authorization"] for r in server.requests] == [
        "Bearer tok-123"
    ] * 4
    assert server.requests[0].url.params["q"] == "a"
    assert server.requests[1].read() == b'{"x":1}'


def test_without_session_no_authorization_header():
    server = FakeServer()
    client = make_client(server)

    assert client.get("/api/v1/public")["authorization"] is None


def test_non_401_http_error_still_raises_http_status_error_and_keeps_session():
    server = FakeServer({"/api/v1/items": 500})
    recorder = Recorder()
    client = make_client(server, recorder=recorder)
    client.set_session("tok", T0 + timedelta(hours=1))

    with pytest.raises(httpx.HTTPStatusError):
        client.get("/api/v1/items")

    assert client.token == "tok"
    assert recorder.reasons == []


def test_403_does_not_end_session():
    server = FakeServer({"/api/v1/admin": 403})
    recorder = Recorder()
    client = make_client(server, recorder=recorder)
    client.set_session("tok", T0 + timedelta(hours=1))

    with pytest.raises(httpx.HTTPStatusError):
        client.get("/api/v1/admin")

    assert client.token == "tok"
    assert recorder.reasons == []


# --- 401 -----------------------------------------------------------------


def test_401_with_token_clears_session_calls_callback_once_and_raises():
    server = FakeServer({"/api/v1/items": 401})
    recorder = Recorder()
    client = make_client(server, recorder=recorder)
    client.set_session("tok", T0 + timedelta(hours=1))

    with pytest.raises(UnauthorizedError) as excinfo:
        client.get("/api/v1/items")

    assert excinfo.value.reason is SessionEndReason.REJECTED
    assert client.token is None
    assert client.expires_at is None
    assert recorder.reasons == [SessionEndReason.REJECTED]
    assert len(server.requests) == 1


def test_401_does_not_retry_request():
    server = FakeServer({"/api/v1/items": 401})
    client = make_client(server, recorder=Recorder())
    client.set_session("tok", T0 + timedelta(hours=1))

    with pytest.raises(UnauthorizedError):
        client.post("/api/v1/items", json_data={"x": 1})

    assert len(server.requests) == 1


def test_after_401_next_request_goes_without_token_and_callback_not_called_again():
    server = FakeServer({"/api/v1/items": 401})
    recorder = Recorder()
    client = make_client(server, recorder=recorder)
    client.set_session("tok", T0 + timedelta(hours=1))

    with pytest.raises(UnauthorizedError):
        client.get("/api/v1/items")
    with pytest.raises(httpx.HTTPStatusError) as excinfo:
        client.get("/api/v1/items")

    assert not isinstance(excinfo.value, UnauthorizedError)
    assert "Authorization" not in server.requests[1].headers
    assert recorder.reasons == [SessionEndReason.REJECTED]


def test_401_without_token_raises_http_error_and_does_not_call_callback():
    server = FakeServer({"/api/v1/auth/login": 401})
    recorder = Recorder()
    client = make_client(server, recorder=recorder)

    with pytest.raises(httpx.HTTPStatusError) as excinfo:
        client.post(
            "/api/v1/auth/login", json_data={"username": "an", "password": "sai"}
        )

    assert excinfo.value.response.status_code == 401
    assert not isinstance(excinfo.value, UnauthorizedError)
    assert recorder.reasons == []


def test_401_without_callback_still_clears_session_and_raises():
    server = FakeServer({"/api/v1/items": 401})
    client = make_client(server)
    client.set_session("tok", T0 + timedelta(hours=1))

    with pytest.raises(UnauthorizedError):
        client.get("/api/v1/items")

    assert client.token is None


def test_stale_401_does_not_end_newer_session():
    """401 của token cũ về sau khi app đã đặt phiên mới thì không xóa phiên mới."""
    recorder = Recorder()
    client_holder: list[BaseApiClient] = []

    def handler(request: httpx.Request) -> httpx.Response:
        # Trong lúc request của phiên cũ đang bay, app đăng nhập lại.
        client_holder[0].set_session("new-tok", T0 + timedelta(hours=1))
        return httpx.Response(401, json={"detail": "x"})

    client = BaseApiClient(
        BASE_URL,
        on_session_end=recorder,
        clock=FakeClock(),
        transport=httpx.MockTransport(handler),
    )
    client_holder.append(client)
    client.set_session("old-tok", T0 + timedelta(hours=1))

    with pytest.raises(UnauthorizedError):
        client.get("/api/v1/items")

    assert client.token == "new-tok"
    assert recorder.reasons == []


# --- Hết hạn theo expires_at ----------------------------------------------


def test_expired_session_sends_no_request_clears_session_and_reports_expired():
    server = FakeServer()
    clock = FakeClock()
    recorder = Recorder()
    client = make_client(server, clock=clock, recorder=recorder)
    client.set_session("tok", T0 + timedelta(hours=12))

    clock.advance(hours=12, seconds=1)
    with pytest.raises(UnauthorizedError) as excinfo:
        client.get("/api/v1/items")

    assert excinfo.value.reason is SessionEndReason.EXPIRED
    assert server.requests == []
    assert client.token is None
    assert recorder.reasons == [SessionEndReason.EXPIRED]


def test_session_ends_exactly_at_expires_at():
    server = FakeServer()
    clock = FakeClock()
    recorder = Recorder()
    client = make_client(server, clock=clock, recorder=recorder)
    client.set_session("tok", T0 + timedelta(minutes=5))

    clock.advance(minutes=5)
    with pytest.raises(UnauthorizedError):
        client.delete("/api/v1/items/1")

    assert server.requests == []
    assert recorder.reasons == [SessionEndReason.EXPIRED]


def test_just_before_expires_at_request_is_sent():
    server = FakeServer()
    clock = FakeClock()
    client = make_client(server, clock=clock, recorder=Recorder())
    client.set_session("tok", T0 + timedelta(minutes=5))

    clock.advance(minutes=4, seconds=59)
    assert client.get("/api/v1/items")["authorization"] == "Bearer tok"


def test_expired_callback_called_once_across_several_calls():
    server = FakeServer()
    clock = FakeClock()
    recorder = Recorder()
    client = make_client(server, clock=clock, recorder=recorder)
    client.set_session("tok", T0 + timedelta(minutes=1))
    clock.advance(minutes=2)

    with pytest.raises(UnauthorizedError):
        client.get("/api/v1/items")
    client.get("/api/v1/public")

    assert recorder.reasons == [SessionEndReason.EXPIRED]
    assert len(server.requests) == 1
    assert "Authorization" not in server.requests[0].headers


def test_set_session_accepts_iso_string_with_z_suffix():
    server = FakeServer()
    clock = FakeClock()
    client = make_client(server, clock=clock, recorder=Recorder())
    client.set_session("tok", "2026-12-03T20:00:00Z")

    assert client.expires_at == T0 + timedelta(hours=12)
    clock.advance(hours=12)
    with pytest.raises(UnauthorizedError):
        client.get("/api/v1/items")


def test_set_session_rejects_naive_datetime():
    client = make_client(FakeServer())

    with pytest.raises(ValueError):
        client.set_session("tok", datetime(2026, 12, 3, 20, 0, 0))


# --- API cũ và đăng xuất ---------------------------------------------------


def test_set_token_still_works_without_expiry():
    server = FakeServer()
    clock = FakeClock()
    client = make_client(server, clock=clock, recorder=Recorder())
    with pytest.warns(DeprecationWarning, match="set_session"):
        client.set_token("legacy")

    clock.advance(days=365)
    assert client.get("/api/v1/items")["authorization"] == "Bearer legacy"
    assert client.expires_at is None


def test_assigning_token_attribute_still_works():
    server = FakeServer()
    client = make_client(server, recorder=Recorder())

    with pytest.warns(DeprecationWarning, match="set_session"):
        client.token = "assigned"
    assert client.get("/a")["authorization"] == "Bearer assigned"

    with warnings.catch_warnings():
        warnings.simplefilter("error")
        client.token = None
    assert client.get("/b")["authorization"] is None


def test_set_token_warning_points_at_the_caller():
    client = make_client(FakeServer(), recorder=Recorder())
    with pytest.warns(DeprecationWarning) as by_method:
        client.set_token("legacy")
    with pytest.warns(DeprecationWarning) as by_setter:
        client.token = "assigned"
    assert [w.filename for w in [*by_method, *by_setter]] == [__file__, __file__]


def test_clear_token_is_a_quiet_alias():
    client = make_client(FakeServer(), recorder=Recorder())
    client.set_session("tok", "2099-01-01T00:00:00Z")
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        client.clear_token()
    assert client.token is None


def test_set_token_session_still_ends_on_401():
    server = FakeServer({"/api/v1/items": 401})
    recorder = Recorder()
    client = make_client(server, recorder=recorder)
    with pytest.warns(DeprecationWarning):
        client.set_token("legacy")

    with pytest.raises(UnauthorizedError):
        client.get("/api/v1/items")

    assert recorder.reasons == [SessionEndReason.REJECTED]


def test_clear_session_and_clear_token_do_not_call_callback():
    server = FakeServer()
    recorder = Recorder()
    client = make_client(server, recorder=recorder)

    client.set_session("tok", T0 + timedelta(hours=1))
    client.clear_session()
    assert client.token is None and client.expires_at is None

    client.set_session("tok", T0 + timedelta(hours=1))
    client.clear_token()
    assert client.token is None and client.expires_at is None

    assert recorder.reasons == []
    assert client.get("/x")["authorization"] is None


def test_unauthorized_error_message_is_vietnamese_and_has_no_token():
    server = FakeServer({"/api/v1/items": 401})
    client = make_client(server)
    client.set_session("secret-token-value", T0 + timedelta(hours=1))

    with pytest.raises(UnauthorizedError) as excinfo:
        client.get("/api/v1/items")

    assert "Phiên đăng nhập" in str(excinfo.value)
    assert "secret-token-value" not in str(excinfo.value)


def test_api_client_does_not_import_qt_or_auth():
    """Import `core_kit.api_client` trong tiến trình sạch: không kéo Qt, `core_kit.auth` hay PyJWT."""
    code = (
        "import sys, core_kit.api_client\n"
        "bad = [n for n in sys.modules if n.split('.')[0] in ('PySide6', 'PyQt5', 'PyQt6', 'jwt')"
        " or n.startswith('core_kit.auth')]\n"
        "print(','.join(bad))\n"
    )
    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    )

    assert result.stdout.strip() == ""
