"""Kiểm thử AuthManager: kiểm Khóa ký lúc khởi tạo, phát và kiểm Access Token, cấu hình settings.

Thời gian luôn đi qua đồng hồ giả tiêm vào `AuthManager`, không `sleep`.
"""

from datetime import datetime, timedelta, timezone

import jwt
import pytest

from core_kit.auth import (
    AuthConfigError,
    AuthManager,
    InvalidTokenError,
    IssuedToken,
    TokenErrorReason,
)
from core_kit.config.settings import BaseAppSettings

KEY = "k3Yq9-vZ2pLr8sXw4tBn6mHc1dJf0gAe"  # 32 ký tự ngẫu nhiên
OTHER_KEY = "Zx8-Qw7Er6Ty5Ui4Op3As2Df1Gh0JkLm"
T0 = datetime(2026, 12, 3, 8, 0, 0, tzinfo=timezone.utc)

PLACEHOLDERS = [
    "change-me",
    "changeme",
    "replace-with-strong-secret",
    "default-fallback-secret-key-32bytes",
    "change-this-in-production-secret-key-32bytes",
    "yevscanner-dev-jwt-secret-32chars!!",
]


class FakeClock:
    """Đồng hồ giả: trả `now`, test tự dời bằng `advance`."""

    def __init__(self, now: datetime = T0) -> None:
        self.now = now

    def __call__(self) -> datetime:
        return self.now

    def advance(self, **kwargs: float) -> None:
        self.now += timedelta(**kwargs)


def make_auth(clock: FakeClock | None = None, **kwargs) -> AuthManager:
    return AuthManager(KEY, clock=clock or FakeClock(), **kwargs)


def encode(payload: dict, key: str = KEY, algorithm: str = "HS256") -> str:
    return jwt.encode(payload, key, algorithm=algorithm)


def valid_claims(**overrides) -> dict:
    claims = {
        "sub": "42",
        "iat": int(T0.timestamp()),
        "exp": int((T0 + timedelta(hours=1)).timestamp()),
        "typ": "access",
    }
    claims.update(overrides)
    return {k: v for k, v in claims.items() if v is not None}


def reason_of(auth: AuthManager, token) -> TokenErrorReason:
    with pytest.raises(InvalidTokenError) as exc_info:
        auth.verify_token(token)
    return exc_info.value.reason


# --- Khóa ký ---------------------------------------------------------------


@pytest.mark.parametrize("secret", ["", "   ", None])
def test_empty_secret_key_rejected(secret):
    with pytest.raises(AuthConfigError) as exc_info:
        AuthManager(secret)
    message = str(exc_info.value)
    assert "SECRET_KEY" in message
    assert "secrets" in message  # có lệnh sinh khóa


def test_secret_key_shorter_than_32_chars_rejected_without_leaking_value():
    short = "a1B2c3D4e5F6g7H8i9J0k1L2m3N4o5P"  # 31 ký tự
    assert len(short) == 31
    with pytest.raises(AuthConfigError) as exc_info:
        AuthManager(short)
    message = str(exc_info.value)
    assert "32" in message
    assert short not in message
    assert "secrets" in message


@pytest.mark.parametrize("secret", ["x" + " " * 31, " " * 16 + "abc" + " " * 16])
def test_secret_key_length_is_measured_without_surrounding_whitespace(secret):
    assert len(secret) >= 32
    with pytest.raises(AuthConfigError) as exc_info:
        AuthManager(secret)
    assert "32" in str(exc_info.value)


@pytest.mark.parametrize(
    "secret", PLACEHOLDERS + [p.upper() for p in PLACEHOLDERS] + ["  Change-Me  "]
)
def test_placeholder_secret_key_rejected_case_insensitively(secret):
    with pytest.raises(AuthConfigError) as exc_info:
        AuthManager(secret)
    message = str(exc_info.value)
    assert secret.strip() not in message
    assert secret.strip().lower() not in message
    assert "secrets" in message


def test_random_32_char_secret_key_accepted():
    assert len(KEY) == 32
    AuthManager(KEY)


@pytest.mark.parametrize("minutes", [0, -5, 1441])
def test_expire_minutes_out_of_range_rejected(minutes):
    with pytest.raises(AuthConfigError):
        AuthManager(KEY, expire_minutes=minutes)


@pytest.mark.parametrize("minutes", [1, 1440])
def test_expire_minutes_bounds_accepted(minutes):
    AuthManager(KEY, expire_minutes=minutes)


def test_default_expire_is_720_minutes():
    issued = make_auth().issue_token("1")
    assert issued.expires_at == T0 + timedelta(minutes=720)


# --- from_settings -------------------------------------------------------------


class _Settings:
    def __init__(self, **attrs) -> None:
        self.__dict__.update(attrs)


def test_from_settings_reads_secret_and_expire():
    clock = FakeClock()
    auth = AuthManager.from_settings(
        _Settings(secret_key=KEY, access_token_expire_minutes=60), clock=clock
    )
    issued = auth.issue_token("u1")
    assert issued.expires_at == T0 + timedelta(minutes=60)
    assert auth.verify_token(issued.token) == "u1"


def test_from_settings_without_secret_key_attribute_rejected():
    with pytest.raises(AuthConfigError):
        AuthManager.from_settings(_Settings(access_token_expire_minutes=60))


def test_from_settings_without_expire_attribute_rejected():
    with pytest.raises(AuthConfigError):
        AuthManager.from_settings(_Settings(secret_key=KEY))


def test_from_settings_with_default_base_settings_rejected(monkeypatch):
    monkeypatch.delenv("SECRET_KEY", raising=False)
    settings = BaseAppSettings(_env_file=None)
    with pytest.raises(AuthConfigError):
        AuthManager.from_settings(settings)


def test_from_settings_with_base_settings_subclass(monkeypatch):
    monkeypatch.setenv("SECRET_KEY", KEY)
    monkeypatch.setenv("ACCESS_TOKEN_EXPIRE_MINUTES", "90")
    clock = FakeClock()
    auth = AuthManager.from_settings(BaseAppSettings(_env_file=None), clock=clock)
    issued = auth.issue_token(7)
    assert issued.expires_at == T0 + timedelta(minutes=90)
    assert auth.verify_token(issued.token) == "7"


# --- BaseAppSettings -----------------------------------------------------------


def test_base_settings_auth_defaults(monkeypatch):
    for name in ("SECRET_KEY", "ACCESS_TOKEN_EXPIRE_MINUTES", "COOKIE_SECURE"):
        monkeypatch.delenv(name, raising=False)
    settings = BaseAppSettings(_env_file=None)
    assert settings.secret_key is None
    assert settings.access_token_expire_minutes == 720
    assert settings.cookie_secure is False
    assert "jwt_algorithm" not in BaseAppSettings.model_fields


def test_base_settings_cookie_secure_from_env(monkeypatch):
    monkeypatch.setenv("COOKIE_SECURE", "true")
    assert BaseAppSettings(_env_file=None).cookie_secure is True


# --- Phát token ---------------------------------------------------------------


def test_issue_returns_token_and_utc_expires_at():
    issued = make_auth(expire_minutes=30).issue_token("user-1")
    assert isinstance(issued, IssuedToken)
    assert isinstance(issued.token, str)
    assert issued.expires_at == T0 + timedelta(minutes=30)
    assert issued.expires_at.utcoffset() == timedelta(0)


def test_issued_payload_has_exactly_four_claims():
    issued = make_auth(expire_minutes=30).issue_token(123)
    payload = jwt.decode(
        issued.token,
        KEY,
        algorithms=["HS256"],
        options={"verify_exp": False, "verify_iat": False},
    )
    assert payload == {
        "sub": "123",
        "iat": int(T0.timestamp()),
        "exp": int((T0 + timedelta(minutes=30)).timestamp()),
        "typ": "access",
    }
    assert jwt.get_unverified_header(issued.token)["alg"] == "HS256"


def test_issue_token_takes_no_extra_claims():
    auth = make_auth()
    with pytest.raises(TypeError):
        auth.issue_token("1", claims={"role": "admin"})  # type: ignore[call-arg]


# --- Kiểm token ---------------------------------------------------------------


def test_verify_returns_sub():
    auth = make_auth()
    assert auth.verify_token(auth.issue_token("user_123").token) == "user_123"


def test_token_valid_until_just_before_expiry_then_expired():
    clock = FakeClock()
    auth = make_auth(clock, expire_minutes=10)
    token = auth.issue_token("u").token

    clock.advance(minutes=10, seconds=-1)
    assert auth.verify_token(token) == "u"

    clock.advance(seconds=1)
    assert reason_of(auth, token) == TokenErrorReason.EXPIRED


def test_token_issued_by_future_clock_verifies_without_system_time():
    """Đồng hồ tiêm vào ở tương lai xa: PyJWT không được so `iat` / `exp` với giờ hệ thống."""
    clock = FakeClock(datetime(2099, 1, 1, tzinfo=timezone.utc))
    auth = make_auth(clock)
    assert auth.verify_token(auth.issue_token("u").token) == "u"


def test_token_expired_by_clock_even_if_system_time_is_earlier():
    clock = FakeClock(datetime(2000, 1, 1, tzinfo=timezone.utc))
    auth = make_auth(clock, expire_minutes=1)
    token = auth.issue_token("u").token
    clock.advance(minutes=2)
    assert reason_of(auth, token) == TokenErrorReason.EXPIRED


@pytest.mark.parametrize("token", [None, ""])
def test_missing_token(token):
    assert reason_of(make_auth(), token) == TokenErrorReason.MISSING


@pytest.mark.parametrize("token", ["invalid.token.payload", "abc", "a.b"])
def test_malformed_token(token):
    assert reason_of(make_auth(), token) == TokenErrorReason.INVALID


def test_token_signed_with_other_key_rejected():
    other = AuthManager(OTHER_KEY, clock=FakeClock())
    token = other.issue_token("u").token
    assert reason_of(make_auth(), token) == TokenErrorReason.INVALID


def test_tampered_payload_rejected():
    auth = make_auth()
    header, _, signature = auth.issue_token("u").token.split(".")
    _, forged_payload, _ = encode(valid_claims(sub="admin"), key=OTHER_KEY).split(".")
    assert reason_of(auth, f"{header}.{forged_payload}.{signature}") == TokenErrorReason.INVALID


@pytest.mark.filterwarnings("ignore::jwt.warnings.InsecureKeyLengthWarning")
def test_hs512_token_rejected():
    token = encode(valid_claims(), algorithm="HS512")
    assert reason_of(make_auth(), token) == TokenErrorReason.INVALID


def test_alg_none_token_rejected():
    token = jwt.encode(valid_claims(), None, algorithm="none")
    assert reason_of(make_auth(), token) == TokenErrorReason.INVALID


@pytest.mark.parametrize("claim", ["sub", "exp", "iat", "typ"])
def test_missing_claim_rejected(claim):
    token = encode(valid_claims(**{claim: None}))
    assert reason_of(make_auth(), token) == TokenErrorReason.MISSING_CLAIM


@pytest.mark.parametrize("typ", ["refresh", "ACCESS", ""])
def test_wrong_typ_rejected(typ):
    token = encode(valid_claims(typ=typ))
    assert reason_of(make_auth(), token) == TokenErrorReason.WRONG_TYPE


def test_non_string_sub_rejected():
    token = encode(valid_claims(sub=42))
    assert reason_of(make_auth(), token) == TokenErrorReason.INVALID


def test_non_numeric_exp_rejected():
    token = encode(valid_claims(exp="tomorrow"))
    assert reason_of(make_auth(), token) == TokenErrorReason.INVALID


@pytest.mark.parametrize("claim", ["exp", "iat"])
@pytest.mark.parametrize("value", [float("nan"), float("inf"), float("-inf")])
def test_non_finite_exp_or_iat_rejected(claim, value):
    token = encode(valid_claims(**{claim: value}))
    assert reason_of(make_auth(), token) == TokenErrorReason.INVALID


def test_invalid_token_error_message_does_not_contain_token():
    token = make_auth().issue_token("u").token
    other = AuthManager(OTHER_KEY, clock=FakeClock())
    with pytest.raises(InvalidTokenError) as exc_info:
        other.verify_token(token)
    assert token not in str(exc_info.value)


def test_reason_codes_are_fixed_set():
    assert {r.value for r in TokenErrorReason} == {
        "missing",
        "invalid",
        "expired",
        "wrong_type",
        "missing_claim",
    }


# --- API đã bỏ ------------------------------------------------------------------


def test_removed_api_is_gone():
    import core_kit.auth as auth_pkg

    assert not hasattr(auth_pkg, "create_access_token")
    assert not hasattr(auth_pkg, "decode_access_token")
    assert not hasattr(AuthManager, "hash_password")
    assert not hasattr(AuthManager, "verify_password")


# --- Đồng hồ ---------------------------------------------------------------------


def test_now_reads_the_injected_clock_as_utc():
    clock = FakeClock()
    auth = make_auth(clock)
    clock.advance(minutes=5)
    assert auth.now() == T0 + timedelta(minutes=5)
    assert auth.now().tzinfo == timezone.utc


def test_now_treats_naive_clock_values_as_utc():
    auth = AuthManager(KEY, clock=lambda: datetime(2026, 12, 3, 8, 0, 0))
    assert auth.now() == T0


def test_now_converts_other_timezones_to_utc():
    ict = timezone(timedelta(hours=7))
    auth = AuthManager(KEY, clock=lambda: datetime(2026, 12, 3, 15, 0, 0, tzinfo=ict))
    assert auth.now() == T0
    assert auth.now().tzinfo == timezone.utc
