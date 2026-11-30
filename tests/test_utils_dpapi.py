"""Kiểm thử mã hóa DPAPI CurrentUser (`core_kit.utils`): Giá trị `dpapi:`, lỗi không lộ giá trị, lỗi ngoài Windows."""

import base64
import sys

import pytest

from core_kit.utils import (
    DPAPI_PREFIX,
    DpapiError,
    dpapi_decrypt,
    dpapi_encrypt,
    is_dpapi,
)

windows_only = pytest.mark.skipif(
    sys.platform != "win32", reason="DPAPI chỉ có trên Windows"
)


def test_is_dpapi_checks_prefix():
    assert DPAPI_PREFIX == "dpapi:"
    assert is_dpapi("dpapi:AAAA")
    assert not is_dpapi("enc:gAAAA")
    assert not is_dpapi("mật khẩu thường")
    assert not is_dpapi(None)
    assert not is_dpapi(123)


@windows_only
@pytest.mark.parametrize(
    "text", ["MySecretDbPassword", "Mật khẩu có dấu: Đường Phố Hà Nội ữ ỹ", ""]
)
def test_encrypt_then_decrypt_roundtrip(text):
    value = dpapi_encrypt(text)

    assert value.startswith(DPAPI_PREFIX)
    assert is_dpapi(value)
    if text:
        assert text not in value
    assert dpapi_decrypt(value) == text


@windows_only
def test_encrypt_is_not_deterministic_but_both_decrypt():
    a, b = dpapi_encrypt("cùng một chuỗi"), dpapi_encrypt("cùng một chuỗi")
    assert a != b
    assert dpapi_decrypt(a) == dpapi_decrypt(b) == "cùng một chuỗi"


def _tampered(value: str) -> str:
    raw = bytearray(base64.b64decode(value[len(DPAPI_PREFIX) :]))
    raw[-1] ^= 0xFF
    return DPAPI_PREFIX + base64.b64encode(bytes(raw)).decode("ascii")


@windows_only
@pytest.mark.parametrize(
    "bad",
    [
        "mat-khau-bi-mat-123",  # thiếu tiền tố
        "enc:mat-khau-bi-mat-123",  # tiền tố khác
        "dpapi:mat-khau-bi-mat-123!!",  # base64 hỏng
        "dpapi:",  # rỗng
        # base64 đúng nhưng không phải blob DPAPI
        "dpapi:" + base64.b64encode(b"mat-khau-bi-mat-123").decode(),
        "tampered",  # blob DPAPI thật bị sửa
    ],
)
def test_decrypt_invalid_raises_without_leaking_value(bad):
    if bad == "tampered":
        bad = _tampered(dpapi_encrypt("mat-khau-bi-mat-123"))

    with pytest.raises(DpapiError) as excinfo:
        dpapi_decrypt(bad)

    message = str(excinfo.value)
    assert "mat-khau-bi-mat-123" not in message
    payload = bad[len(DPAPI_PREFIX) :] if is_dpapi(bad) else bad
    assert not payload or payload not in message
    assert excinfo.value.__cause__ is None


def test_calling_outside_windows_raises_clear_error(monkeypatch):
    monkeypatch.setattr(sys, "platform", "linux")

    with pytest.raises(DpapiError, match="chỉ có trên Windows"):
        dpapi_encrypt("bí mật")
    with pytest.raises(DpapiError, match="chỉ có trên Windows"):
        dpapi_decrypt("dpapi:AAAA")
