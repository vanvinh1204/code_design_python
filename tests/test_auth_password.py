"""Kiểm thử chính sách mật khẩu của `core_kit.auth`: băm, kiểm, kiểm chính sách và phép kiểm giả."""

import pytest

from core_kit.auth import (
    MAX_PASSWORD_BYTES,
    MIN_PASSWORD_LENGTH,
    PasswordPolicyError,
    dummy_verify,
    hash_password,
    validate_password,
    verify_password,
)

# "ộ" (U+1ED9) chiếm 3 byte UTF-8: 24 ký tự = 72 byte, 25 ký tự = 75 byte.
VIET_72_BYTES = "ộ" * 24
VIET_75_BYTES = "ộ" * 25


def test_policy_constants():
    assert MIN_PASSWORD_LENGTH == 8
    assert MAX_PASSWORD_BYTES == 72


def test_hash_then_verify():
    hashed = hash_password("MatKhau123")
    assert verify_password("MatKhau123", hashed) is True
    assert verify_password("MatKhau124", hashed) is False


def test_vietnamese_password_hash_then_verify():
    plain = "Mật khẩu có dấu đầy đủ"
    hashed = hash_password(plain)
    assert verify_password(plain, hashed) is True
    assert verify_password("Mat khau co dau day du", hashed) is False


def test_hash_password_rejects_73_bytes():
    with pytest.raises(PasswordPolicyError):
        hash_password("a" * 73)


def test_hash_password_accepts_exactly_72_bytes():
    hashed = hash_password("a" * 72)
    assert verify_password("a" * 72, hashed) is True


def test_hash_password_limit_counts_bytes_not_characters():
    # 25 ký tự nhưng 75 byte: phải bị từ chối dù chưa tới 72 ký tự.
    with pytest.raises(PasswordPolicyError):
        hash_password(VIET_75_BYTES)
    hashed = hash_password(VIET_72_BYTES)
    assert verify_password(VIET_72_BYTES, hashed) is True


def test_verify_password_returns_false_for_too_long_password():
    hashed = hash_password("a" * 72)
    # Không bị cắt về 72 byte đầu rồi khớp; cũng không ném lỗi.
    assert verify_password("a" * 73, hashed) is False
    assert verify_password(VIET_75_BYTES, hashed) is False


@pytest.mark.parametrize("bad_hash", ["", "not-a-bcrypt-hash", "$2b$12$short", "$2b$99$" + "a" * 53])
def test_verify_password_returns_false_for_malformed_hash(bad_hash):
    assert verify_password("MatKhau123", bad_hash) is False


def test_validate_password_accepts_valid_lengths():
    validate_password("a" * 8)
    validate_password("a" * 72)
    validate_password("Mật khẩu")  # 8 ký tự, nhiều hơn 8 byte
    validate_password(VIET_72_BYTES)


def test_validate_password_rejects_7_characters_with_vietnamese_message():
    with pytest.raises(PasswordPolicyError) as exc:
        validate_password("a" * 7)
    message = str(exc.value)
    assert "Mật khẩu" in message
    assert "8" in message


def test_validate_password_short_limit_counts_characters_not_bytes():
    # 7 ký tự có dấu vượt 8 byte nhưng vẫn là quá ngắn.
    with pytest.raises(PasswordPolicyError):
        validate_password("ộ" * 7)


def test_validate_password_rejects_more_than_72_bytes_with_vietnamese_message():
    with pytest.raises(PasswordPolicyError) as exc:
        validate_password(VIET_75_BYTES)
    message = str(exc.value)
    assert "Mật khẩu" in message
    assert "72" in message


def test_validate_password_message_does_not_contain_password():
    secret = "bimat12"
    with pytest.raises(PasswordPolicyError) as exc:
        validate_password(secret)
    assert secret not in str(exc.value)


def test_password_policy_error_is_value_error():
    assert issubclass(PasswordPolicyError, ValueError)


@pytest.mark.parametrize("password", ["", "MatKhau123", "a" * 72, "a" * 200, VIET_75_BYTES])
def test_dummy_verify_runs_without_error_for_any_password(password):
    assert dummy_verify(password) is None
