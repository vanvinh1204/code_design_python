"""`corekit build`: build từng target bằng Nuitka ra `build/<chế độ>/<name>/`, bấm exe là chạy."""

from __future__ import annotations

import os
import re
import shutil
import time
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence

from core_kit.cli.ports import CorekitError, Ports
from core_kit.cli.project import NUITKA_TABLE, BuildTarget, Project, rel_path

FAST = "fast"
RELEASE = "release"
MODE_LABELS = {FAST: "Nhanh", RELEASE: "Giao khách"}
# Thư mục runtime theo chuẩn dự án: app tự tạo khi chạy, không bao giờ đóng gói.
RUNTIME_FOLDERS = ("data", "logs", "secrets")
# The build machine's real configuration: corekit decides where it goes, never `datas`/`copy`.
ENV_FILE = ".env"


def output_dir(project: Project, target: BuildTarget, mode: str) -> Path:
    return project.root / "build" / mode / target.name


def _staging_dir(project: Project, target: BuildTarget, mode: str) -> Path:
    return project.root / "build" / mode / ".staging" / target.name


def _resolve(project: Project, path: str) -> Path:
    """A declared path: absolute as written, relative to the app folder otherwise."""
    candidate = Path(path)
    return Path(os.path.normpath(candidate if candidate.is_absolute() else project.root / candidate))


def report_path(project: Project, target: BuildTarget, mode: str) -> Optional[Path]:
    """Where Nuitka writes the build report of `target`, or None when no report is declared."""
    template = project.report_for(target)
    if template is None:
        return None
    return _resolve(project, template.format_map({"target": target.name, "mode": mode}))


def numeric_version(version: str) -> str:
    """Nuitka chỉ nhận tối đa 4 số: `0.3.0rc1` → `0.3.0`."""
    match = re.match(r"^\d+(?:\.\d+){0,3}", version.strip())
    if not match:
        raise CorekitError(f"[project].version '{version}' không bắt đầu bằng số (X.Y.Z).")
    return match.group(0)


def _existing(project: Project, declared: str, what: str) -> Path:
    path = project.root / declared
    if not path.exists():
        raise CorekitError(f"{what}: không tìm thấy '{declared}' trong {project.root}.")
    return path


def _inside(path: Path, folder: Path) -> bool:
    try:
        path.resolve().relative_to(folder.resolve())
        return True
    except ValueError:
        return False


def validate_target(project: Project, target: BuildTarget) -> None:
    """Kiểm mọi đường dẫn khai báo trước khi gọi Nuitka (build lâu, lỗi cấu hình phải báo sớm)."""
    where = f"Target '{target.name}'"
    entry = _existing(project, target.entry, f"{where}: entry")
    if not entry.is_file():
        raise CorekitError(f"{where}: entry '{target.entry}' không phải file.")
    if target.icon:
        _existing(project, target.icon, f"{where}: icon")
    for field, items in (("datas", target.datas), ("copy", target.copy)):
        for item in items:
            for side in (item.src, item.dest):
                parts = rel_path(side).split("/")
                if parts[0].lower() in RUNTIME_FOLDERS:
                    raise CorekitError(
                        f"{where}: {field} không được chứa '{side}' — {', '.join(RUNTIME_FOLDERS)} là thư mục "
                        "runtime (app tự tạo khi chạy), không đóng gói để tránh lộ dữ liệu/bí mật."
                    )
                if parts[-1].lower() == ENV_FILE:
                    raise CorekitError(
                        f"{where}: {field} không được chứa '{side}' — {ENV_FILE} là cấu hình thật của máy; "
                        "corekit tự xử lý .env/.env.example cạnh exe."
                    )
            _existing(project, item.src, f"{where}: {field}")
    for mode in (FAST, RELEASE):
        report = report_path(project, target, mode)
        if report is not None and (
            _inside(report, output_dir(project, target, mode))
            or _inside(report, _staging_dir(project, target, mode).parent)
        ):
            raise CorekitError(
                f"{where}: báo cáo build '{report}' không được nằm trong thư mục kết quả "
                f"'{output_dir(project, target, mode)}' hay thư mục tạm .staging (thư mục kết quả là thứ "
                "đem giao, báo cáo chứa đường dẫn của máy build)."
            )


def check_environment(project: Project) -> None:
    """Stop before Nuitka when something `[tool.corekit.build.nuitka]` declares is missing.

    `downloads_dir`, every `python_path` folder and every `required_paths` entry must exist;
    `cache_dir` and `temp_dir` are created by `nuitka_environment` when missing, but must not be files.
    """
    nuitka = project.nuitka
    for field in ("cache_dir", "temp_dir"):
        declared = getattr(nuitka, field)
        if declared is not None:
            path = _resolve(project, declared)
            if path.exists() and not path.is_dir():
                raise CorekitError(f"{NUITKA_TABLE}.{field}: '{path}' không phải thư mục.")
    if nuitka.downloads_dir is not None:
        path = _resolve(project, nuitka.downloads_dir)
        if not path.is_dir():
            raise CorekitError(
                f"{NUITKA_TABLE}.downloads_dir: không tìm thấy thư mục '{path}' (thư mục công cụ Nuitka "
                "tải sẵn). Build dừng trước khi gọi Nuitka."
            )
    for item in nuitka.python_path:
        path = _resolve(project, item)
        if not path.is_dir():
            raise CorekitError(
                f"{NUITKA_TABLE}.python_path: không tìm thấy thư mục '{path}'. Build dừng trước khi gọi Nuitka."
            )
    dirs = {
        field: str(_resolve(project, getattr(nuitka, field)))
        for field in ("cache_dir", "downloads_dir", "temp_dir")
        if getattr(nuitka, field) is not None
    }
    for item in nuitka.required_paths:
        path = _resolve(project, item.format_map(dirs))
        if not path.exists():
            raise CorekitError(
                f"{NUITKA_TABLE}.required_paths: thiếu '{path}' (khai là '{item}'). "
                "Build dừng trước khi gọi Nuitka."
            )


def nuitka_environment(project: Project) -> Dict[str, str]:
    """Variables laid over the inherited environment when Nuitka runs; creates cache and temp folders.

    Call `check_environment` first.
    """
    nuitka = project.nuitka
    env: Dict[str, str] = {}
    for field, names in (
        ("cache_dir", ("NUITKA_CACHE_DIR",)),
        ("downloads_dir", ("NUITKA_CACHE_DIR_DOWNLOADS",)),
        ("temp_dir", ("TMP", "TEMP")),
    ):
        declared = getattr(nuitka, field)
        if declared is None:
            continue
        path = _resolve(project, declared)
        if field != "downloads_dir":
            try:
                path.mkdir(parents=True, exist_ok=True)
            except OSError as exc:
                raise CorekitError(f"{NUITKA_TABLE}.{field}: không tạo được thư mục '{path}': {exc}") from exc
        for name in names:
            env[name] = str(path)
    if not nuitka.update_check:
        env["NUITKA_UPDATE_CHECK"] = "never"
    if nuitka.python_path:
        env["PYTHONPATH"] = os.pathsep.join(str(_resolve(project, p)) for p in nuitka.python_path)
    env.update(dict(nuitka.env))
    return env


def nuitka_command(
    project: Project, target: BuildTarget, mode: str, staging: Path, python: str
) -> List[str]:
    version = numeric_version(project.version)
    if mode == FAST:
        mode_args = ["--lto=no", "--windows-console-mode=attach"]
    else:
        console = "disable" if target.windowed else "force"
        mode_args = ["--lto=yes", "--deployment", f"--windows-console-mode={console}"]

    cmd = [
        python, "-m", "nuitka",
        f"--mode={'onefile' if target.onefile else 'standalone'}",
        *(["--assume-yes-for-downloads"] if project.nuitka.downloads else []),
        "--remove-output",
        f"--jobs={os.cpu_count() or 1}",
        f"--output-dir={staging}",
        f"--output-filename={target.name}.exe",
        f"--product-name={target.name}",
        f"--product-version={version}",
        f"--file-version={version}",
        *mode_args,
    ]
    if project.company:
        cmd.append(f"--company-name={project.company}")
    if target.icon:
        cmd.append(f"--windows-icon-from-ico={project.root / target.icon}")
    for plugin in target.plugins:
        cmd.append(f"--enable-plugins={plugin}")
    for item in target.datas:
        src = project.root / item.src
        flag = "--include-data-dir" if src.is_dir() else "--include-data-files"
        cmd.append(f"{flag}={src}={item.dest}")
    report = report_path(project, target, mode)
    if report is not None:
        cmd.append(f"--report={report}")
    cmd.extend(target.extra_args)
    cmd.append(str(project.root / target.entry))
    return cmd


def _copy_into(src: Path, dest: Path) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    if src.is_dir():
        shutil.copytree(src, dest, dirs_exist_ok=True)
    else:
        shutil.copy2(src, dest)


def _folder_size(folder: Path) -> int:
    return sum(p.stat().st_size for p in folder.rglob("*") if p.is_file())


def _copy_env_files(project: Project, out: Path, mode: str, ports: Ports) -> None:
    env_file = project.root / ENV_FILE
    env_example = project.root / ".env.example"
    if mode == RELEASE:
        # A Giao khách folder may be handed out: never carry the build machine's real .env.
        if env_example.is_file():
            shutil.copy2(env_example, out / ".env.example")
            ports.echo(
                "    Giao khách: không chép .env của máy build; đã chép .env.example — tạo .env cạnh exe "
                "trước khi chạy."
            )
        else:
            ports.echo("    Cảnh báo: app không có .env.example; bản Giao khách không có file mẫu cấu hình.")
        return
    if env_file.is_file():
        shutil.copy2(env_file, out / ENV_FILE)
    elif env_example.is_file():
        shutil.copy2(env_example, out / ".env.example")
        ports.echo("    Cảnh báo: app chưa có .env, đã chép .env.example — sửa cấu hình trước khi chạy.")
    else:
        ports.echo("    Cảnh báo: app không có .env lẫn .env.example.")


def build_target(
    project: Project,
    target: BuildTarget,
    mode: str,
    ports: Ports,
    env: Optional[Mapping[str, str]] = None,
) -> Path:
    out = output_dir(project, target, mode)
    staging = _staging_dir(project, target, mode)
    for folder in (out, staging):
        if folder.exists():
            shutil.rmtree(folder)
    report = report_path(project, target, mode)
    if report is not None:
        # A failed build must not leave the previous report looking current.
        report.unlink(missing_ok=True)
        report.parent.mkdir(parents=True, exist_ok=True)

    ports.echo(f"==> Build '{target.name}' (chế độ {MODE_LABELS[mode]})")
    started = time.monotonic()
    cmd = nuitka_command(project, target, mode, staging, ports.python)
    # New keywords only when declared, so a Ports.run written for earlier versions keeps working.
    extra: Dict[str, Any] = {}
    if env:
        extra["env"] = dict(env)
    if not project.nuitka.downloads:
        extra["no_input"] = True
    result = ports.run(cmd, project.root, capture=False, **extra)
    if result.returncode != 0:
        raise CorekitError(f"Nuitka lỗi khi build target '{target.name}' (mã {result.returncode}).")

    if target.onefile:
        produced = staging / f"{target.name}.exe"
        if not produced.is_file():
            raise CorekitError(f"Không thấy kết quả Nuitka: {produced}")
        out.mkdir(parents=True)
        shutil.move(str(produced), str(out / produced.name))
    else:
        produced = staging / f"{Path(target.entry).stem}.dist"
        if not produced.is_dir():
            raise CorekitError(f"Không thấy kết quả Nuitka: {produced}")
        out.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(produced), str(out))
    shutil.rmtree(staging, ignore_errors=True)
    staging_root = staging.parent
    if staging_root.is_dir() and not any(staging_root.iterdir()):
        staging_root.rmdir()

    _copy_env_files(project, out, mode, ports)

    for item in target.copy:
        _copy_into(project.root / item.src, out / item.dest)

    elapsed = time.monotonic() - started
    size_mb = _folder_size(out) / (1024 * 1024)
    ports.echo(f"    Xong: {out}  ({size_mb:.1f} MB, {elapsed:.0f} giây)")
    if report is not None:
        if report.is_file():
            ports.echo(f"    Báo cáo build: {report}")
        else:
            ports.echo(f"    Cảnh báo: Nuitka không ghi báo cáo build '{report}'.")
    return out


def build_all(project: Project, targets: Sequence[BuildTarget], mode: str, ports: Ports) -> List[Path]:
    check_environment(project)
    for target in targets:
        validate_target(project, target)
    env = nuitka_environment(project)
    if env:
        # Names only: values may hold paths or proxy settings that do not belong in a log.
        ports.echo(f"Môi trường cho Nuitka (khai trong {NUITKA_TABLE}): {', '.join(sorted(env))}")
    if not project.nuitka.downloads:
        ports.echo("Nuitka không được tự tải công cụ (downloads = false).")
    return [build_target(project, target, mode, ports, env) for target in targets]
