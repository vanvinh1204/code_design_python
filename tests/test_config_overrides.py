"""Kiểm thử gộp Giá trị ghi đè (`core_kit.config.resolve_overrides` / `encode_override`).

DPAPI được thay bằng hàm giả qua tham số `encrypt` / `decrypt` để chạy mọi nền; các test
đánh dấu `windows_only` dùng DPAPI thật.
"""

import base64
from pathlib import Path

import pytest
from corekit_fakes import windows_only
from pydantic import AliasChoices, Field, SecretStr
from pydantic_settings import SettingsConfigDict

from core_kit.config import (
    USER_EDITABLE,
    BaseAppSettings,
    OverrideError,
    encode_override,
    is_user_editable,
    resolve_overrides,
)
from core_kit.utils import DPAPI_PREFIX, DpapiError

SECRET = "Mật khẩu bí mật 123"


def fake_encrypt(text: str) -> str:
    return DPAPI_PREFIX + base64.b64encode(text.encode("utf-8")).decode("ascii")


def fake_decrypt(value: str) -> str:
    if value == DPAPI_PREFIX + "HONG":
        raise DpapiError("DPAPI từ chối giải mã.")
    return base64.b64decode(value[len(DPAPI_PREFIX) :]).decode("utf-8")


class DemoSettings(BaseAppSettings):
    server_url: str = Field(default="http://mac-dinh", json_schema_extra=USER_EDITABLE)
    login_password: SecretStr | None = Field(
        default=None, json_schema_extra=USER_EDITABLE
    )
    install_path: str = "C:/app"


def make_settings(tmp_path: Path, env_text: str = "", **values) -> DemoSettings:
    env_file = tmp_path / ".env"
    env_file.write_text(env_text, encoding="utf-8")
    return DemoSettings(_env_file=env_file, **values)  # type: ignore[call-arg]


# ---------- resolve_overrides ----------


def test_user_editable_marker():
    assert is_user_editable(DemoSettings.model_fields["server_url"])
    assert not is_user_editable(DemoSettings.model_fields["install_path"])


@pytest.mark.parametrize("key", ["SERVER_URL", "server_url", "Server_Url"])
def test_env_name_key_matches_field_case_insensitive(key):
    result = resolve_overrides(DemoSettings, {key: "http://moi"}, decrypt=fake_decrypt)

    assert result.values == {"server_url": "http://moi"}
    assert result.warnings == []
    assert result.unreadable_secrets == []


def test_unmarked_and_unknown_keys_are_dropped_with_warning():
    raw = {
        "INSTALL_PATH": "D:/khac",
        "KHONG_CO": "gia-tri-la",
        "DATABASE_URL": "sqlite://",
    }
    result = resolve_overrides(DemoSettings, raw, decrypt=fake_decrypt)

    assert result.values == {}
    assert len(result.warnings) == 3
    for key, warning in zip(raw, result.warnings):
        assert key in warning
        assert raw[key] not in warning


def test_secret_dpapi_value_is_decrypted():
    raw = {"LOGIN_PASSWORD": fake_encrypt(SECRET)}
    result = resolve_overrides(DemoSettings, raw, decrypt=fake_decrypt)

    assert result.values == {"login_password": SECRET}
    assert result.warnings == []


def test_plain_secret_is_dropped_with_warning():
    result = resolve_overrides(
        DemoSettings, {"LOGIN_PASSWORD": SECRET}, decrypt=fake_decrypt
    )

    assert result.values == {}
    assert result.unreadable_secrets == []
    assert len(result.warnings) == 1
    assert "LOGIN_PASSWORD" in result.warnings[0]
    assert SECRET not in result.warnings[0]


def test_broken_dpapi_secret_is_dropped_and_reported():
    broken = DPAPI_PREFIX + "HONG"
    result = resolve_overrides(
        DemoSettings,
        {"LOGIN_PASSWORD": broken, "SERVER_URL": "http://moi"},
        decrypt=fake_decrypt,
    )

    assert result.values == {"server_url": "http://moi"}
    assert result.unreadable_secrets == ["login_password"]
    assert len(result.warnings) == 1
    assert "HONG" not in result.warnings[0]
    assert broken not in result.warnings[0]


def test_override_beats_env_file(tmp_path):
    env_text = (
        "SERVER_URL=http://tu-env\nLOGIN_PASSWORD=mat-khau-env\nINSTALL_PATH=C:/env\n"
    )
    raw = {
        "SERVER_URL": "http://ghi-de",
        "LOGIN_PASSWORD": fake_encrypt(SECRET),
        "INSTALL_PATH": "D:/ghi-de",
    }
    result = resolve_overrides(DemoSettings, raw, decrypt=fake_decrypt)
    settings = make_settings(tmp_path, env_text, **result.values)

    assert settings.server_url == "http://ghi-de"
    assert settings.login_password is not None
    assert settings.login_password.get_secret_value() == SECRET
    assert settings.install_path == "C:/env"  # không user_editable: luôn từ .env


def test_unreadable_secret_falls_back_to_env(tmp_path):
    raw = {"LOGIN_PASSWORD": DPAPI_PREFIX + "HONG"}
    result = resolve_overrides(DemoSettings, raw, decrypt=fake_decrypt)
    settings = make_settings(tmp_path, "LOGIN_PASSWORD=mat-khau-env\n", **result.values)

    assert settings.login_password is not None
    assert settings.login_password.get_secret_value() == "mat-khau-env"


def test_optional_field_absent_everywhere_is_none(tmp_path):
    result = resolve_overrides(DemoSettings, {}, decrypt=fake_decrypt)
    settings = make_settings(tmp_path, "", **result.values)

    assert settings.login_password is None
    assert settings.server_url == "http://mac-dinh"


def test_env_prefix_and_alias_are_respected():
    class Prefixed(BaseAppSettings):
        model_config = SettingsConfigDict(env_prefix="APP_")
        port: int = Field(default=0, json_schema_extra=USER_EDITABLE)
        url: str = Field(
            default="d",
            validation_alias=AliasChoices("SERVER_URL", "URL_CU"),
            json_schema_extra=USER_EDITABLE,
        )

    result = resolve_overrides(Prefixed, {"app_port": "9", "URL_CU": "http://x"})
    assert result.values == {"port": "9", "SERVER_URL": "http://x"}

    dropped = resolve_overrides(Prefixed, {"PORT": "9", "APP_URL": "y"})
    assert dropped.values == {}
    assert len(dropped.warnings) == 2

    settings = Prefixed(_env_file=None, **result.values)
    assert settings.port == 9
    assert settings.url == "http://x"


# ---------- encode_override ----------


def test_encode_plain_field_returns_str():
    assert encode_override(DemoSettings, "SERVER_URL", "http://moi") == "http://moi"


def test_encode_secret_uses_dpapi():
    encoded = encode_override(
        DemoSettings, "LOGIN_PASSWORD", SecretStr(SECRET), encrypt=fake_encrypt
    )

    assert encoded.startswith(DPAPI_PREFIX)
    assert fake_decrypt(encoded) == SECRET


@pytest.mark.parametrize("key", ["INSTALL_PATH", "SECRET_KEY", "KHONG_CO"])
def test_encode_rejects_non_editable_or_unknown_key(key):
    with pytest.raises(OverrideError):
        encode_override(DemoSettings, key, "x", encrypt=fake_encrypt)


def test_encode_rejects_none():
    with pytest.raises(OverrideError):
        encode_override(DemoSettings, "SERVER_URL", None)


# ---------- lớp Settings khai báo sai ----------


class PlainSecretSettings(BaseAppSettings):
    api_token: str = Field(default="", json_schema_extra=USER_EDITABLE)


class RequiredEditableSettings(BaseAppSettings):
    printer_name: str = Field(json_schema_extra=USER_EDITABLE)


@pytest.mark.parametrize(
    "settings_cls", [PlainSecretSettings, RequiredEditableSettings]
)
def test_bad_settings_class_rejected_by_both_functions(settings_cls):
    with pytest.raises(OverrideError):
        resolve_overrides(settings_cls, {})
    key = next(
        iter(settings_cls.model_fields.keys() - BaseAppSettings.model_fields.keys())
    )
    with pytest.raises(OverrideError):
        encode_override(settings_cls, key.upper(), "x", encrypt=fake_encrypt)


def test_secret_name_check_uses_field_name_segments():
    class ApiKeySettings(BaseAppSettings):
        api_key: str = Field(default="", json_schema_extra=USER_EDITABLE)

    with pytest.raises(OverrideError):
        resolve_overrides(ApiKeySettings, {})

    class NotSecretSettings(BaseAppSettings):
        keyboard_layout: str = Field(default="vi", json_schema_extra=USER_EDITABLE)
        hotkey: str = Field(default="F9", json_schema_extra=USER_EDITABLE)
        monkey_count: int = Field(default=0, json_schema_extra=USER_EDITABLE)

    result = resolve_overrides(NotSecretSettings, {"HOTKEY": "F10"})
    assert result.values == {"hotkey": "F10"}
    assert encode_override(NotSecretSettings, "MONKEY_COUNT", 3) == "3"


def test_secret_name_check_ignores_env_prefix():
    class KeypadSettings(BaseAppSettings):
        model_config = SettingsConfigDict(env_prefix="KEYPAD_")
        server_url: str = Field(default="d", json_schema_extra=USER_EDITABLE)

    result = resolve_overrides(KeypadSettings, {})
    assert result.values == {}
    assert result.warnings == []


# ---------- lớp con của SecretStr ----------


class MySecretStr(SecretStr):
    pass


class SubclassSecretSettings(BaseAppSettings):
    db_password: MySecretStr | None = Field(
        default=None, json_schema_extra=USER_EDITABLE
    )


def test_secretstr_subclass_is_treated_as_secret():
    encoded = encode_override(
        SubclassSecretSettings,
        "DB_PASSWORD",
        MySecretStr(SECRET),
        encrypt=fake_encrypt,
    )
    assert encoded.startswith(DPAPI_PREFIX)
    assert "**********" not in fake_decrypt(encoded)
    assert fake_decrypt(encoded) == SECRET

    plain = resolve_overrides(
        SubclassSecretSettings, {"DB_PASSWORD": SECRET}, decrypt=fake_decrypt
    )
    assert plain.values == {}

    result = resolve_overrides(
        SubclassSecretSettings, {"DB_PASSWORD": encoded}, decrypt=fake_decrypt
    )
    assert result.values == {"db_password": SECRET}
    assert result.warnings == []


# ---------- DPAPI thật ----------


@windows_only
def test_real_dpapi_roundtrip_through_settings(tmp_path):
    encoded = encode_override(DemoSettings, "LOGIN_PASSWORD", SECRET)
    assert encoded.startswith(DPAPI_PREFIX)
    assert SECRET not in encoded

    raw = {"LOGIN_PASSWORD": encoded, "BROKEN": "x"}
    result = resolve_overrides(DemoSettings, raw)
    settings = make_settings(tmp_path, "LOGIN_PASSWORD=mat-khau-env\n", **result.values)

    assert settings.login_password is not None
    assert settings.login_password.get_secret_value() == SECRET


@windows_only
def test_real_dpapi_broken_value_is_unreadable():
    broken = DPAPI_PREFIX + base64.b64encode(b"khong phai dpapi").decode("ascii")
    result = resolve_overrides(DemoSettings, {"LOGIN_PASSWORD": broken})

    assert result.values == {}
    assert result.unreadable_secrets == ["login_password"]
    assert all(broken not in w for w in result.warnings)
