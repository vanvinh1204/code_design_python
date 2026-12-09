"""
Cổng ra ngoài của CLI `corekit`: menu, console, chạy tiến trình (Nuitka, git, uv, gh), tìm chương trình.

Mặc định dùng bản thật (`real_ports()`); test truyền bản giả vào `main(argv, ports)`.
"""

from __future__ import annotations

import os
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Callable, Dict, Mapping, Optional, Sequence


class CorekitError(Exception):
    """Lỗi người dùng/cấu hình: CLI in thông điệp và thoát mã 1, không in traceback."""


@dataclass(frozen=True)
class ProcessResult:
    returncode: int
    stdout: str = ""
    stderr: str = ""


@dataclass(frozen=True)
class Ports:
    ask: Callable[[str], str]
    is_interactive: Callable[[], bool]
    echo: Callable[[str], None]
    # capture=False: in thẳng ra console (Nuitka build lâu); capture=True: thu stdout/stderr (git, gh).
    # Keyword `env` (variables laid over the inherited environment) and `no_input` (stdin from the
    # null device) are passed only when a build declares them, so older fakes keep working.
    run: Callable[..., ProcessResult]
    which: Callable[[str], Optional[str]]
    python: str


def _child_env(env: Optional[Mapping[str, str]]) -> Optional[Dict[str, str]]:
    """The inherited environment with `env` laid over it; None (inherit unchanged) when `env` is empty."""
    if not env:
        return None
    merged = os.environ.copy()
    for name, value in env.items():
        # Windows names are case-insensitive and os.environ keeps them upper case.
        merged[name.upper() if os.name == "nt" else name] = value
    return merged


def _run(
    cmd: Sequence[str],
    cwd: Path,
    capture: bool = False,
    env: Optional[Mapping[str, str]] = None,
    no_input: bool = False,
) -> ProcessResult:
    """Run a program. `env`: variables laid over the inherited environment.
    `no_input`: stdin from the null device, so a prompt (e.g. Nuitka's download question) gets its
    non-interactive answer instead of waiting for the user."""
    stdin = subprocess.DEVNULL if no_input else None
    child_env = _child_env(env)
    try:
        if capture:
            done = subprocess.run(
                list(cmd), cwd=cwd, env=child_env, stdin=stdin,
                capture_output=True, text=True, encoding="utf-8", errors="replace",
            )
            return ProcessResult(done.returncode, done.stdout or "", done.stderr or "")
        return ProcessResult(subprocess.run(list(cmd), cwd=cwd, env=child_env, stdin=stdin).returncode)
    except FileNotFoundError as exc:
        raise CorekitError(f"Không chạy được '{cmd[0]}': {exc}") from exc


def _is_interactive() -> bool:
    try:
        return sys.stdin is not None and sys.stdin.isatty()
    except (AttributeError, ValueError):
        return False


def _echo(message: str = "") -> None:
    print(message, flush=True)


def real_ports() -> Ports:
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except Exception:
                pass
    return Ports(
        ask=input,
        is_interactive=_is_interactive,
        echo=_echo,
        run=_run,
        which=shutil.which,
        python=sys.executable,
    )
