"""Mã hóa bí mật người dùng bằng Windows DPAPI phạm vi CurrentUser (Giá trị `dpapi:`).

Chuỗi `dpapi:<base64>` chỉ đúng user Windows đó trên đúng máy đó giải được; dùng cho bí mật
người dùng nhập và lưu trong `QSettings`. Khác `enc:` (Fernet, khóa nằm trong exe, dùng cho `.env`).

Gọi `crypt32.dll` qua `ctypes`, không thêm phụ thuộc. Import được trên mọi nền; gọi ngoài
Windows thì ném `DpapiError` ngay lúc gọi.
"""

import base64
import binascii
import ctypes
import sys
from ctypes import c_uint32, c_void_p

# Tiền tố nhận diện Giá trị `dpapi:`
DPAPI_PREFIX: str = "dpapi:"

# Không bao giờ hiện hộp thoại hỏi người dùng (app chạy nền / service vẫn an toàn)
_CRYPTPROTECT_UI_FORBIDDEN = 0x01


class DpapiError(RuntimeError):
    """Lỗi mã hóa / giải mã DPAPI. Thông điệp không bao giờ chứa giá trị đầu vào."""


class _DataBlob(ctypes.Structure):
    """Cấu trúc `DATA_BLOB` của Win32."""

    _fields_ = [("cbData", c_uint32), ("pbData", c_void_p)]


def _crypt(fn_name: str, action: str, data: bytes) -> bytes:
    """Gọi hàm `crypt32` tên `fn_name`, giải phóng bộ nhớ trả về bằng `LocalFree`.

    `CryptProtectData` và `CryptUnprotectData` cùng chữ ký; `action` chỉ dùng trong thông điệp lỗi.
    Ngoài Windows ném `DpapiError` ngay lúc gọi (import module vẫn được trên mọi nền).
    """
    if sys.platform != "win32":
        raise DpapiError(
            f"DPAPI chỉ có trên Windows, không dùng được trên nền '{sys.platform}'."
        )

    crypt32 = ctypes.WinDLL("crypt32", use_last_error=True)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    blob_p = ctypes.POINTER(_DataBlob)
    fn = getattr(crypt32, fn_name)
    # (pDataIn, szDataDescr, pOptionalEntropy, pvReserved, pPromptStruct, dwFlags, pDataOut)
    fn.argtypes = [blob_p, c_void_p, blob_p, c_void_p, c_void_p, c_uint32, blob_p]
    fn.restype = ctypes.c_int
    kernel32.LocalFree.argtypes = [c_void_p]
    kernel32.LocalFree.restype = c_void_p

    buffer = ctypes.create_string_buffer(data, len(data))
    blob_in = _DataBlob(len(data), ctypes.cast(buffer, c_void_p))
    blob_out = _DataBlob()
    flags = _CRYPTPROTECT_UI_FORBIDDEN
    if not fn(
        ctypes.byref(blob_in), None, None, None, None, flags, ctypes.byref(blob_out)
    ):
        code = ctypes.get_last_error()
        raise DpapiError(f"DPAPI từ chối {action} (mã lỗi Windows {code}).")
    try:
        return ctypes.string_at(blob_out.pbData, blob_out.cbData)
    finally:
        kernel32.LocalFree(blob_out.pbData)


def _protect(data: bytes) -> bytes:
    """`CryptProtectData` phạm vi CurrentUser."""
    return _crypt("CryptProtectData", "mã hóa", data)


def _unprotect(data: bytes) -> bytes:
    """`CryptUnprotectData`; dữ liệu khác user / máy hoặc bị sửa → `DpapiError`."""
    return _crypt("CryptUnprotectData", "giải mã", data)


def is_dpapi(value: object) -> bool:
    """`True` nếu `value` là chuỗi có tiền tố `dpapi:`."""
    return isinstance(value, str) and value.startswith(DPAPI_PREFIX)


def dpapi_encrypt(text: str) -> str:
    """Mã hóa `text` bằng DPAPI CurrentUser, trả `dpapi:<base64>`."""
    protected = _protect(text.encode("utf-8"))
    return DPAPI_PREFIX + base64.b64encode(protected).decode("ascii")


def dpapi_decrypt(value: str) -> str:
    """Giải mã Giá trị `dpapi:` về chuỗi gốc.

    Tiền tố sai, base64 hỏng hoặc DPAPI từ chối (khác user, khác máy, dữ liệu sửa tay)
    → `DpapiError`, thông điệp không chứa giá trị.
    """
    if not is_dpapi(value):
        raise DpapiError(f"Giá trị không có tiền tố '{DPAPI_PREFIX}'.")
    try:
        protected = base64.b64decode(value[len(DPAPI_PREFIX) :], validate=True)
    except (binascii.Error, ValueError):
        raise DpapiError("Giá trị dpapi: không phải base64 hợp lệ.") from None
    if not protected:
        raise DpapiError("Giá trị dpapi: rỗng.")
    plain = _unprotect(protected)
    try:
        return plain.decode("utf-8")
    except UnicodeDecodeError:
        raise DpapiError("Dữ liệu giải mã DPAPI không phải UTF-8.") from None
