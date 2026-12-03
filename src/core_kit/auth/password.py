"""
Mật khẩu: băm, kiểm và chính sách độ dài theo chuẩn xác thực.

Chính sách: mật khẩu tối thiểu `MIN_PASSWORD_LENGTH` ký tự và tối đa `MAX_PASSWORD_BYTES`
byte UTF-8 (giới hạn của bcrypt). Mật khẩu quá dài bị từ chối rõ ràng thay vì để bcrypt cắt
bớt âm thầm; chữ có dấu tiếng Việt chiếm 2-3 byte nên giới hạn trên tính theo byte.
"""

from functools import cache

import bcrypt

MIN_PASSWORD_LENGTH = 8
MAX_PASSWORD_BYTES = 72

_TOO_SHORT_MESSAGE = f"Mật khẩu phải có ít nhất {MIN_PASSWORD_LENGTH} ký tự."
_TOO_LONG_MESSAGE = (
    f"Mật khẩu quá dài: tối đa {MAX_PASSWORD_BYTES} byte "
    "(chữ có dấu tính 2-3 byte mỗi ký tự). Hãy dùng mật khẩu ngắn hơn."
)


class PasswordPolicyError(ValueError):
    """
    Mật khẩu không đạt chính sách độ dài. Thông điệp bằng tiếng Việt, không chứa mật khẩu,
    hiển thị thẳng được cho người dùng.
    """


def _encode(password: str) -> bytes:
    return password.encode("utf-8")


def validate_password(password: str) -> None:
    """
    Kiểm chính sách mật khẩu, dùng ở màn hình đặt và đổi mật khẩu.

    Ném `PasswordPolicyError` khi mật khẩu ngắn hơn `MIN_PASSWORD_LENGTH` ký tự hoặc dài
    hơn `MAX_PASSWORD_BYTES` byte UTF-8.
    """
    if len(password) < MIN_PASSWORD_LENGTH:
        raise PasswordPolicyError(_TOO_SHORT_MESSAGE)
    if len(_encode(password)) > MAX_PASSWORD_BYTES:
        raise PasswordPolicyError(_TOO_LONG_MESSAGE)


def hash_password(password: str) -> str:
    """
    Băm mật khẩu bằng bcrypt trước khi lưu.

    Ném `PasswordPolicyError` khi mật khẩu dài hơn `MAX_PASSWORD_BYTES` byte UTF-8, thay vì
    để bcrypt cắt bớt. Không kiểm độ dài tối thiểu; gọi `validate_password` trước khi băm
    mật khẩu người dùng vừa đặt.
    """
    encoded = _encode(password)
    if len(encoded) > MAX_PASSWORD_BYTES:
        raise PasswordPolicyError(_TOO_LONG_MESSAGE)
    return bcrypt.hashpw(encoded, bcrypt.gensalt()).decode("utf-8")


def verify_password(plain_password: str, hashed_password: str) -> bool:
    """
    So khớp mật khẩu với chuỗi băm đã lưu. Không bao giờ ném lỗi.

    Trả `False` khi mật khẩu dài hơn `MAX_PASSWORD_BYTES` byte (vẫn chạy một phép kiểm giả
    để thời gian phản hồi không khác) hoặc khi chuỗi băm hỏng.
    """
    encoded = _encode(plain_password)
    if len(encoded) > MAX_PASSWORD_BYTES:
        dummy_verify(plain_password)
        return False
    try:
        return bcrypt.checkpw(encoded, hashed_password.encode("utf-8"))
    except (ValueError, TypeError):
        return False


@cache
def _dummy_hash() -> bytes:
    """Chuỗi băm giả, cùng độ khó với `hash_password`, tạo một lần khi cần lần đầu."""
    return bcrypt.hashpw(b"core_kit-dummy-password", bcrypt.gensalt())


def dummy_verify(password: str) -> None:
    """
    Chạy một phép kiểm bcrypt giả, kết quả bị bỏ.

    Hàm kiểm thông tin đăng nhập của app gọi hàm này khi username không tồn tại, để thời
    gian phản hồi gần bằng trường hợp username đúng mà sai mật khẩu.
    """
    bcrypt.checkpw(_encode(password)[:MAX_PASSWORD_BYTES], _dummy_hash())
