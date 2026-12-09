"""Đọc và kiểm tra cấu hình `corekit` trong `pyproject.toml` của app."""

from __future__ import annotations

import re
import sys
from dataclasses import dataclass
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import Any, Dict, Optional, Tuple

from core_kit.cli.ports import CorekitError

if sys.version_info >= (3, 11):
    import tomllib
else:  # pragma: no cover - Python 3.10
    import tomli as tomllib

BUILD_TABLE = "[tool.corekit.build]"
TARGETS_TABLE = "[[tool.corekit.build.targets]]"
NUITKA_TABLE = "[tool.corekit.build.nuitka]"
RELEASE_TABLE = "[tool.corekit.release]"
DEFAULT_HEALTH_PATH = "/health"

_TARGET_KEYS = {
    "name", "entry", "icon", "windowed", "onefile", "datas", "plugins", "copy", "extra_args",
    "report",
}
_MAPPING_KEYS = {"src", "dest"}
_NUITKA_KEYS = {
    "cache_dir", "downloads_dir", "temp_dir", "update_check", "downloads", "python_path",
    "required_paths", "env",
}
# Environment variables that have a dedicated field: setting them through `env` is refused so a
# value is never declared twice.
_RESERVED_ENV = {
    "NUITKA_CACHE_DIR": "cache_dir",
    "NUITKA_CACHE_DIR_DOWNLOADS": "downloads_dir",
    "TMP": "temp_dir",
    "TEMP": "temp_dir",
    "NUITKA_UPDATE_CHECK": "update_check",
    "PYTHONPATH": "python_path",
}
# Placeholders allowed in `required_paths`: the declared directory fields.
_DIR_FIELDS = ("cache_dir", "downloads_dir", "temp_dir")
# Placeholders allowed in `report`.
REPORT_FIELDS = ("target", "mode")
_ENV_NAME = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*$")


@dataclass(frozen=True)
class PathMapping:
    """A `datas`/`copy` item: `src` relative to the app root, `dest` relative to the output folder."""

    src: str
    dest: str


@dataclass(frozen=True)
class NuitkaEnv:
    """`[tool.corekit.build.nuitka]`: the build machine environment Nuitka runs in.

    Every field left out keeps the behaviour of earlier versions (inherit the shell environment,
    allow downloads).
    """

    cache_dir: Optional[str] = None
    downloads_dir: Optional[str] = None
    temp_dir: Optional[str] = None
    update_check: bool = True
    downloads: bool = True
    python_path: Tuple[str, ...] = ()
    required_paths: Tuple[str, ...] = ()
    env: Tuple[Tuple[str, str], ...] = ()


@dataclass(frozen=True)
class BuildTarget:
    name: str
    entry: str = "main.py"
    icon: Optional[str] = None
    windowed: bool = False
    onefile: bool = False
    datas: Tuple[PathMapping, ...] = ()
    plugins: Tuple[str, ...] = ()
    copy: Tuple[PathMapping, ...] = ()
    extra_args: Tuple[str, ...] = ()
    # Nuitka report file for this target; None falls back to `[tool.corekit.build].report`.
    report: Optional[str] = None


@dataclass(frozen=True)
class Project:
    root: Path
    name: str
    version: str
    company: Optional[str]
    targets: Tuple[BuildTarget, ...]
    release_include: Tuple[str, ...]
    # Đường dẫn health ghi vào Manifest phát hành (`release.json`); công cụ cài ghép với port thành Health URL.
    health_path: str = DEFAULT_HEALTH_PATH
    nuitka: NuitkaEnv = NuitkaEnv()
    # Default Nuitka report path for every target (placeholders `{target}`, `{mode}`); None: no report.
    report: Optional[str] = None

    @property
    def pyproject(self) -> Path:
        return self.root / "pyproject.toml"

    def report_for(self, target: BuildTarget) -> Optional[str]:
        return target.report if target.report is not None else self.report


def rel_path(path: str) -> str:
    """Normalise a declared relative path: forward slashes, no leading or trailing slash."""
    return path.replace("\\", "/").strip("/")


def _str_list(value: Any, where: str) -> Tuple[str, ...]:
    if value is None:
        return ()
    if not isinstance(value, list) or not all(isinstance(v, str) for v in value):
        raise CorekitError(f"{where} phải là danh sách chuỗi.")
    return tuple(value)


def _opt_str(value: Any, where: str) -> Optional[str]:
    if value is None:
        return None
    if not isinstance(value, str) or not value.strip():
        raise CorekitError(f"{where} phải là chuỗi khác rỗng.")
    return value


def _health_path(value: Any, where: str) -> str:
    path = _opt_str(value, where)
    if path is None:
        return DEFAULT_HEALTH_PATH
    if not path.startswith("/"):
        raise CorekitError(f"{where} phải là chuỗi bắt đầu bằng '/' (ví dụ '{DEFAULT_HEALTH_PATH}').")
    return path


def _bool(value: Any, where: str, default: bool = False) -> bool:
    if value is None:
        return default
    if not isinstance(value, bool):
        raise CorekitError(f"{where} phải là true/false.")
    return value


def _dest(value: Any, where: str) -> str:
    """A destination inside the output folder: relative, no `..`, not the folder itself."""
    if not isinstance(value, str) or not value.strip():
        raise CorekitError(f"{where}: 'dest' phải là chuỗi khác rỗng.")
    raw = value.strip()
    absolute = PureWindowsPath(raw).anchor or PurePosixPath(raw).is_absolute()
    parts = [p for p in rel_path(raw).split("/") if p not in ("", ".")]
    if absolute or not parts or ".." in parts:
        raise CorekitError(
            f"{where}: 'dest' = '{value}' phải là đường dẫn tương đối nằm trong thư mục kết quả "
            "(không tuyệt đối, không '..', không phải chính thư mục kết quả)."
        )
    return "/".join(parts)


def _mapping_list(value: Any, where: str) -> Tuple[PathMapping, ...]:
    """`datas`/`copy`: each item is "path" (same place in the output) or { src = "...", dest = "..." }."""
    if value is None:
        return ()
    if not isinstance(value, list):
        raise CorekitError(f"{where} phải là danh sách chuỗi hoặc bảng {{ src = \"...\", dest = \"...\" }}.")
    items = []
    for raw in value:
        if isinstance(raw, str):
            if not raw.strip():
                raise CorekitError(f"{where} có phần tử rỗng.")
            items.append(PathMapping(src=raw, dest=rel_path(raw)))
        elif isinstance(raw, dict):
            unknown = sorted(set(raw) - _MAPPING_KEYS)
            if unknown:
                raise CorekitError(
                    f"{where} có khóa không hỗ trợ: {', '.join(unknown)}. Khóa hợp lệ: dest, src."
                )
            src = raw.get("src")
            if not isinstance(src, str) or not src.strip():
                raise CorekitError(f"{where}: 'src' phải là chuỗi khác rỗng.")
            items.append(PathMapping(src=src, dest=_dest(raw.get("dest"), where)))
        else:
            raise CorekitError(
                f"{where} phải là danh sách chuỗi hoặc bảng {{ src = \"...\", dest = \"...\" }}."
            )
    return tuple(items)


def _report(value: Any, where: str) -> Optional[str]:
    path = _opt_str(value, where)
    if path is None:
        return None
    try:
        path.format_map({field: "x" for field in REPORT_FIELDS})
    except (KeyError, ValueError, IndexError) as exc:
        raise CorekitError(
            f"{where} = '{path}' có chỗ thay thế không hợp lệ ({exc}); chỉ dùng được "
            f"{', '.join('{' + f + '}' for f in REPORT_FIELDS)}."
        ) from exc
    return path


def _env_table(value: Any, where: str) -> Tuple[Tuple[str, str], ...]:
    if value is None:
        return ()
    if not isinstance(value, dict):
        raise CorekitError(f"{where} phải là bảng TÊN = \"giá trị\".")
    items = []
    for name, val in value.items():
        if not _ENV_NAME.match(name):
            raise CorekitError(f"{where}: tên biến '{name}' không hợp lệ.")
        field = _RESERVED_ENV.get(name.upper())
        if field is not None:
            raise CorekitError(
                f"{where}: không khai {name} ở đây, dùng khóa '{field}' của {NUITKA_TABLE}."
            )
        if not isinstance(val, str):
            raise CorekitError(f"{where}: giá trị của {name} phải là chuỗi.")
        items.append((name, val))
    return tuple(items)


def _parse_nuitka(raw: Any) -> NuitkaEnv:
    if raw is None:
        return NuitkaEnv()
    if not isinstance(raw, dict):
        raise CorekitError(f"{NUITKA_TABLE} phải là một bảng.")
    unknown = sorted(set(raw) - _NUITKA_KEYS)
    if unknown:
        raise CorekitError(
            f"{NUITKA_TABLE} có khóa không hỗ trợ: {', '.join(unknown)}. "
            f"Khóa hợp lệ: {', '.join(sorted(_NUITKA_KEYS))}."
        )
    dirs = {field: _opt_str(raw.get(field), f"{NUITKA_TABLE}.{field}") for field in _DIR_FIELDS}
    required = _str_list(raw.get("required_paths"), f"{NUITKA_TABLE}.required_paths")
    declared = {field: "x" for field, value in dirs.items() if value is not None}
    for item in required:
        if not item.strip():
            raise CorekitError(f"{NUITKA_TABLE}.required_paths có phần tử rỗng.")
        where = f"{NUITKA_TABLE}.required_paths: '{item}'"
        try:
            item.format_map(declared)
        except KeyError as exc:
            field = str(exc.args[0]) if exc.args else ""
            if field in _DIR_FIELDS:
                raise CorekitError(
                    f"{where} dùng {{{field}}} nhưng {NUITKA_TABLE}.{field} chưa được khai."
                ) from exc
            raise CorekitError(
                f"{where} có chỗ thay thế không hợp lệ; chỉ dùng được "
                f"{', '.join('{' + f + '}' for f in _DIR_FIELDS)}."
            ) from exc
        except (ValueError, IndexError) as exc:
            raise CorekitError(f"{where} có chỗ thay thế không hợp lệ ({exc}).") from exc
    python_path = _str_list(raw.get("python_path"), f"{NUITKA_TABLE}.python_path")
    if any(not p.strip() for p in python_path):
        raise CorekitError(f"{NUITKA_TABLE}.python_path có phần tử rỗng.")
    return NuitkaEnv(
        cache_dir=dirs["cache_dir"],
        downloads_dir=dirs["downloads_dir"],
        temp_dir=dirs["temp_dir"],
        update_check=_bool(raw.get("update_check"), f"{NUITKA_TABLE}.update_check", default=True),
        downloads=_bool(raw.get("downloads"), f"{NUITKA_TABLE}.downloads", default=True),
        python_path=python_path,
        required_paths=required,
        env=_env_table(raw.get("env"), f"{NUITKA_TABLE}.env"),
    )


def _parse_target(raw: Any, index: int) -> BuildTarget:
    where = f"{TARGETS_TABLE} thứ {index + 1}"
    if not isinstance(raw, dict):
        raise CorekitError(f"{where} không hợp lệ.")
    unknown = sorted(set(raw) - _TARGET_KEYS)
    if unknown:
        raise CorekitError(
            f"{where} có khóa không hỗ trợ: {', '.join(unknown)}. "
            f"Khóa hợp lệ: {', '.join(sorted(_TARGET_KEYS))}."
        )
    name = _opt_str(raw.get("name"), f"{where}: 'name'")
    if name is None:
        raise CorekitError(f"{where} thiếu 'name'.")
    where = f"Target '{name}'"
    return BuildTarget(
        name=name,
        entry=_opt_str(raw.get("entry"), f"{where}: 'entry'") or "main.py",
        icon=_opt_str(raw.get("icon"), f"{where}: 'icon'"),
        windowed=_bool(raw.get("windowed"), f"{where}: 'windowed'"),
        onefile=_bool(raw.get("onefile"), f"{where}: 'onefile'"),
        datas=_mapping_list(raw.get("datas"), f"{where}: 'datas'"),
        plugins=_str_list(raw.get("plugins"), f"{where}: 'plugins'"),
        copy=_mapping_list(raw.get("copy"), f"{where}: 'copy'"),
        extra_args=_str_list(raw.get("extra_args"), f"{where}: 'extra_args'"),
        report=_report(raw.get("report"), f"{where}: 'report'"),
    )


def _table(data: Dict[str, Any], *keys: str) -> Dict[str, Any]:
    node: Any = data
    for key in keys:
        node = node.get(key, {}) if isinstance(node, dict) else {}
    return node if isinstance(node, dict) else {}


def load_project(root: Path) -> Project:
    pyproject = root / "pyproject.toml"
    if not pyproject.is_file():
        raise CorekitError(
            f"Không tìm thấy pyproject.toml trong {root}. Hãy chạy lệnh trong thư mục app (apps/<tên>/)."
        )
    try:
        data = tomllib.loads(pyproject.read_text(encoding="utf-8"))
    except tomllib.TOMLDecodeError as exc:
        raise CorekitError(f"pyproject.toml không hợp lệ: {exc}") from exc

    project = _table(data, "project")
    name = project.get("name")
    version = project.get("version")
    if not isinstance(name, str) or not isinstance(version, str):
        raise CorekitError("pyproject.toml thiếu [project].name hoặc [project].version.")

    build = _table(data, "tool", "corekit", "build")
    raw_targets = build.get("targets")
    if not raw_targets:
        raise CorekitError(f"Chưa khai báo {TARGETS_TABLE} trong pyproject.toml.")
    if not isinstance(raw_targets, list):
        raise CorekitError(f"{TARGETS_TABLE} phải là mảng bảng (dùng [[...]]).")
    targets = tuple(_parse_target(raw, i) for i, raw in enumerate(raw_targets))
    names = [t.name for t in targets]
    duplicated = sorted({n for n in names if names.count(n) > 1})
    if duplicated:
        raise CorekitError(f"Tên target bị trùng: {', '.join(duplicated)}.")

    release = _table(data, "tool", "corekit", "release")
    return Project(
        root=root,
        name=name,
        version=version,
        company=_opt_str(build.get("company"), f"{BUILD_TABLE}.company"),
        targets=targets,
        release_include=_str_list(release.get("include"), f"{RELEASE_TABLE}.include"),
        health_path=_health_path(release.get("health_path"), f"{RELEASE_TABLE}.health_path"),
        nuitka=_parse_nuitka(build.get("nuitka")),
        report=_report(build.get("report"), f"{BUILD_TABLE}.report"),
    )
