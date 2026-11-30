"""Gộp Giá trị ghi đè (nhóm `config/` của `QSettings`) vào lớp `Settings` của app desktop.

Thứ tự ưu tiên: Giá trị ghi đè > `.env` / biến môi trường > mặc định của field. Thứ tự này
dựa vào mặc định của pydantic-settings (tham số khởi tạo thắng `.env`), nên app chỉ cần::

    result = resolve_overrides(Settings, raw)   # raw: nhóm config/ đọc thành dict
    settings = Settings(**result.values)

Chỉ field đánh dấu `user_editable` (`Field(..., json_schema_extra=USER_EDITABLE)`) nhận
Giá trị ghi đè. Field kiểu `SecretStr` là bí mật: chỉ nhận Giá trị `dpapi:` (DPAPI CurrentUser).

Module thuần: không import PySide6, không tự log. App tự log `warnings` qua `core_kit.logger`.
"""

import types
from collections.abc import Callable, Iterator, Mapping
from dataclasses import dataclass, field
from typing import Any, Union, get_args, get_origin

from pydantic import AliasChoices, AliasPath, SecretStr
from pydantic.fields import FieldInfo
from pydantic_settings import BaseSettings

from core_kit.utils.dpapi import DpapiError, dpapi_decrypt, dpapi_encrypt, is_dpapi

# Khóa đánh dấu trong `json_schema_extra` của field
_USER_EDITABLE_KEY: str = "user_editable"

# Dùng: `Field(default=..., json_schema_extra=USER_EDITABLE)`
USER_EDITABLE: dict[str, Any] = {_USER_EDITABLE_KEY: True}

# Field `user_editable` có tên field (tách theo `_`) chứa một đoạn đúng bằng các từ này
# phải là `SecretStr`: `api_key` bị bắt, `keyboard_layout` / `hotkey` thì không
_SECRET_NAME_PARTS: frozenset[str] = frozenset({"secret", "password", "token", "key"})


class OverrideError(ValueError):
    """Lớp `Settings` khai báo field `user_editable` sai, hoặc ghi Giá trị ghi đè cho khóa không được phép."""


@dataclass
class OverrideResult:
    """Kết quả gộp Giá trị ghi đè.

    - `values`: truyền thẳng `Settings(**values)`; bí mật đã giải mã về chuỗi thường.
    - `warnings`: khóa bị bỏ và lý do; không bao giờ chứa giá trị.
    - `unreadable_secrets`: tên field bí mật có Giá trị `dpapi:` không giải mã được
      (UI hiện "Bí mật đã lưu không đọc được, hãy nhập lại").
    """

    values: dict[str, Any] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    unreadable_secrets: list[str] = field(default_factory=list)


@dataclass(frozen=True)
class _FieldSpec:
    name: str
    init_key: str  # khóa truyền vào `Settings(**...)`
    env_names: tuple[str, ...]  # tên biến môi trường gốc (chưa chuẩn hóa hoa thường)
    user_editable: bool
    secret: bool


def is_user_editable(info: FieldInfo) -> bool:
    """`True` nếu field được đánh dấu `user_editable` qua `json_schema_extra`."""
    extra = info.json_schema_extra
    return isinstance(extra, dict) and extra.get(_USER_EDITABLE_KEY) is True


def _is_secret(annotation: Any) -> bool:
    """`SecretStr` hoặc lớp con, kể cả `SecretStr | None` / `Optional[SecretStr]`."""
    origin = get_origin(annotation)
    if origin in (Union, types.UnionType):
        return any(_is_secret(arg) for arg in get_args(annotation))
    # `origin is None` loại kiểu generic như `list[int]` (Python 3.10 coi là `type`)
    return (
        origin is None
        and isinstance(annotation, type)
        and issubclass(annotation, SecretStr)
    )


def _alias_names(alias: str | AliasPath | AliasChoices) -> list[str]:
    """Tên biến môi trường lấy từ `validation_alias`, như pydantic-settings làm.

    Chỉ lấy alias dạng chuỗi và `AliasPath` một phần tử chuỗi; `AliasPath` nhiều cấp
    (giá trị lồng trong biến môi trường JSON) không ghi đè được.
    """
    choices = alias.choices if isinstance(alias, AliasChoices) else [alias]
    names: list[str] = []
    for choice in choices:
        if isinstance(choice, str):
            names.append(choice)
        elif len(choice.path) == 1 and isinstance(choice.path[0], str):
            names.append(choice.path[0])
    return names


def _field_specs(settings_cls: type[BaseSettings]) -> Iterator[_FieldSpec]:
    prefix = settings_cls.model_config.get("env_prefix") or ""
    for name, info in settings_cls.model_fields.items():
        alias = info.validation_alias
        if alias is None:
            env_names: list[str] = [prefix + name]
            init_key = name
        else:
            env_names = _alias_names(alias)
            # Có alias thì `Settings(**...)` chỉ nhận alias (trừ khi populate_by_name)
            init_key = env_names[0] if env_names else name
        yield _FieldSpec(
            name=name,
            init_key=init_key,
            env_names=tuple(env_names),
            user_editable=is_user_editable(info),
            secret=_is_secret(info.annotation),
        )


def _looks_secret(name: str) -> bool:
    """Tên field có một đoạn (tách theo `_`, chữ thường) đúng bằng từ trong `_SECRET_NAME_PARTS`."""
    return not _SECRET_NAME_PARTS.isdisjoint(name.lower().split("_"))


def _check_settings_cls(settings_cls: type[BaseSettings]) -> list[_FieldSpec]:
    """Từ chối lớp `Settings` khai báo field `user_editable` sai."""
    specs = list(_field_specs(settings_cls))
    infos = settings_cls.model_fields
    for spec in specs:
        if not spec.user_editable:
            continue
        if infos[spec.name].is_required():
            raise OverrideError(
                f"Field user_editable '{settings_cls.__name__}.{spec.name}' phải có mặc định "
                "(chưa có giá trị hợp lý thì để None)."
            )
        if not spec.secret and _looks_secret(spec.name):
            raise OverrideError(
                f"Field user_editable '{settings_cls.__name__}.{spec.name}' có tên giống bí mật "
                "nhưng không phải SecretStr; khai báo lại kiểu SecretStr."
            )
    return specs


def _field_lookup(
    settings_cls: type[BaseSettings],
) -> Callable[[str], _FieldSpec | None]:
    """Kiểm lớp `Settings` rồi trả hàm tra khóa `raw` → field.

    Gọi ở cả hai hàm công khai, nên lớp khai báo sai bị từ chối kể cả khi `raw` rỗng. Khóa so
    như pydantic-settings so tên biến môi trường (mặc định không phân biệt hoa thường).
    """
    specs = _check_settings_cls(settings_cls)
    case_sensitive = bool(settings_cls.model_config.get("case_sensitive", False))

    def norm(key: str) -> str:
        return key if case_sensitive else key.lower()

    index: dict[str, _FieldSpec] = {}
    for spec in specs:
        for env_name in spec.env_names:
            index.setdefault(norm(env_name), spec)
    return lambda key: index.get(norm(key))


def resolve_overrides(
    settings_cls: type[BaseSettings],
    raw: Mapping[str, Any],
    *,
    decrypt: Callable[[str], str] = dpapi_decrypt,
) -> OverrideResult:
    """Chuyển nội dung nhóm `config/` của `QSettings` thành tham số khởi tạo `Settings`.

    `raw`: khóa là tên biến `.env` (ví dụ `SERVER_URL`), so với field như pydantic-settings so
    tên biến môi trường: tôn trọng `env_prefix`, `validation_alias` / `alias` (chuỗi,
    `AliasChoices`, `AliasPath` một cấp) và `case_sensitive` (mặc định không phân biệt hoa thường).
    Không hỗ trợ khóa của model lồng (`env_nested_delimiter`).

    - Khóa không khớp field, hoặc khớp field không `user_editable` → bỏ, cảnh báo.
    - Field `SecretStr`: Giá trị `dpapi:` → giải mã; không có tiền tố → bỏ, cảnh báo;
      giải mã lỗi → bỏ, cảnh báo, tên field vào `unreadable_secrets`.
    - Field thường: giữ nguyên văn để pydantic tự ép kiểu.

    `decrypt` mặc định là `dpapi_decrypt`; test truyền hàm giả để chạy ngoài Windows. Hàm giả
    báo hỏng bằng `DpapiError`.

    Ném `OverrideError` nếu lớp có field `user_editable` bắt buộc, hoặc có tên field giống bí mật
    mà không phải `SecretStr`, kể cả khi `raw` rỗng. Tên field (không xét `env_prefix`, alias)
    tách theo `_` giống bí mật khi có một đoạn đúng bằng `secret`, `password`, `token` hoặc
    `key`: `api_key` bị từ chối, `keyboard_layout` / `hotkey` thì không.
    Không tự log; cảnh báo không bao giờ chứa giá trị.
    """
    lookup = _field_lookup(settings_cls)
    result = OverrideResult()
    seen: dict[str, str] = {}

    for key, value in raw.items():
        spec = lookup(key)
        if spec is None:
            result.warnings.append(
                f"Bỏ Giá trị ghi đè '{key}': không khớp field nào của cấu hình."
            )
            continue
        if not spec.user_editable:
            result.warnings.append(
                f"Bỏ Giá trị ghi đè '{key}': field '{spec.name}' không cho phép ghi đè (không user_editable)."
            )
            continue
        if spec.name in seen:
            result.warnings.append(
                f"Bỏ Giá trị ghi đè '{key}': trùng field '{spec.name}' với khóa '{seen[spec.name]}'."
            )
            continue
        seen[spec.name] = key

        if not spec.secret:
            result.values[spec.init_key] = value
            continue
        if not is_dpapi(value):
            result.warnings.append(
                f"Bỏ Giá trị ghi đè '{key}': bí mật không ở dạng dpapi:, dùng giá trị từ .env."
            )
            continue
        try:
            result.values[spec.init_key] = decrypt(value)
        except DpapiError:
            result.warnings.append(
                f"Bỏ Giá trị ghi đè '{key}': không giải mã được bí mật dpapi: "
                "(khác user/máy hoặc bị sửa), dùng giá trị từ .env."
            )
            result.unreadable_secrets.append(spec.name)

    return result


def encode_override(
    settings_cls: type[BaseSettings],
    key: str,
    value: Any,
    *,
    encrypt: Callable[[str], str] = dpapi_encrypt,
) -> str:
    """Mã hóa một Giá trị ghi đè trước khi adapter ghi vào `config/<key>` của `QSettings`.

    `key` so với field như `resolve_overrides`. Field `SecretStr` → `encrypt` (mặc định
    `dpapi_encrypt`, nhận cả `SecretStr` lẫn `str`); field thường → `str(value)`.

    Ném `OverrideError` khi `key` không khớp field `user_editable`, khi `value` là `None`
    (muốn về mặc định thì xóa khóa khỏi `config/`), hoặc khi lớp khai báo field `user_editable`
    sai như mô tả ở `resolve_overrides`.
    """
    spec = _field_lookup(settings_cls)(key)
    if spec is None:
        raise OverrideError(
            f"Khóa '{key}' không khớp field nào của {settings_cls.__name__}."
        )
    if not spec.user_editable:
        raise OverrideError(
            f"Field '{spec.name}' không cho phép ghi đè (không user_editable)."
        )
    if value is None:
        raise OverrideError(
            f"Không ghi None cho '{key}'; muốn khôi phục mặc định thì xóa khóa khỏi config/."
        )
    if spec.secret:
        plain = value.get_secret_value() if isinstance(value, SecretStr) else str(value)
        return encrypt(plain)
    return str(value)
