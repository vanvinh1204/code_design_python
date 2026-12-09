"""Đồ dùng chung cho test: cổng giả CLI `corekit` (menu, console, Nuitka, git, uv, gh) và marker `windows_only`."""

from __future__ import annotations

import sys
from collections.abc import Callable, Sequence
from pathlib import Path

import pytest

from core_kit.cli.ports import Ports, ProcessResult

# Test gọi DPAPI thật (`crypt32.dll`)
windows_only = pytest.mark.skipif(
    sys.platform != "win32", reason="DPAPI chỉ có trên Windows"
)

Handler = ProcessResult | Callable[[list[str]], ProcessResult]

PYTHON = "C:/app/.venv/Scripts/python.exe"


def _opt(cmd: Sequence[str], name: str) -> str | None:
    prefix = f"{name}="
    for arg in cmd:
        if arg.startswith(prefix):
            return arg[len(prefix) :]
    return None


class FakeEnv:
    def __init__(
        self,
        answers: Sequence[str] = (),
        interactive: bool = True,
        nuitka_rc: int | dict[str, int] = 0,
        installed: Sequence[str] = ("gh", "git", "uv"),
        handlers: dict[tuple[str, ...], Handler] | None = None,
    ) -> None:
        self.answers = list(answers)
        self.interactive = interactive
        self.nuitka_rc = nuitka_rc
        self.installed = set(installed)
        self.handlers = dict(handlers or {})
        self.lines: list[str] = []
        self.prompts: list[str] = []
        self.commands: list[list[str]] = []
        # Per command, parallel to `commands`: the `env` keyword (None when not passed) and `no_input`.
        self.envs: list[dict[str, str] | None] = []
        self.no_inputs: list[bool] = []

    # ---- cổng ----
    def ask(self, prompt: str) -> str:
        self.prompts.append(prompt)
        if not self.answers:
            raise EOFError
        return self.answers.pop(0)

    def echo(self, message: str = "") -> None:
        self.lines.append(message)

    def which(self, program: str) -> str | None:
        return f"C:/bin/{program}.exe" if program in self.installed else None

    def run(
        self,
        cmd: Sequence[str],
        cwd: Path,
        capture: bool = False,
        env: dict[str, str] | None = None,
        no_input: bool = False,
    ) -> ProcessResult:
        cmd = list(cmd)
        self.commands.append(cmd)
        self.envs.append(None if env is None else dict(env))
        self.no_inputs.append(no_input)
        if cmd[:3] == [PYTHON, "-m", "nuitka"]:
            return self._nuitka(cmd)
        best: tuple[str, ...] | None = None
        for prefix in self.handlers:
            if tuple(cmd[: len(prefix)]) == prefix and (
                best is None or len(prefix) > len(best)
            ):
                best = prefix
        if best is None:
            return ProcessResult(0, "", "")
        handler = self.handlers[best]
        return handler(cmd) if callable(handler) else handler

    @property
    def ports(self) -> Ports:
        return Ports(
            ask=self.ask,
            is_interactive=lambda: self.interactive,
            echo=self.echo,
            run=self.run,
            which=self.which,
            python=PYTHON,
        )

    # ---- giả lập Nuitka ----
    def _nuitka(self, cmd: list[str]) -> ProcessResult:
        filename = _opt(cmd, "--output-filename") or "main.exe"
        name = filename.removesuffix(".exe")
        rc = (
            self.nuitka_rc.get(name, 0)
            if isinstance(self.nuitka_rc, dict)
            else self.nuitka_rc
        )
        if rc != 0:
            return ProcessResult(rc, "", "nuitka failed")
        out = Path(_opt(cmd, "--output-dir") or ".")
        out.mkdir(parents=True, exist_ok=True)
        if _opt(cmd, "--mode") == "onefile":
            (out / filename).write_bytes(b"MZ onefile")
        else:
            dist = out / f"{Path(cmd[-1]).stem}.dist"
            dist.mkdir(parents=True, exist_ok=True)
            (dist / filename).write_bytes(b"MZ standalone")
            (dist / "python312.dll").write_bytes(b"dll")
        report = _opt(cmd, "--report")
        if report:
            Path(report).write_text("<nuitka-compilation-report/>\n", encoding="utf-8")
        return ProcessResult(0, "", "")

    # ---- tiện ích cho test ----
    @property
    def nuitka_calls(self) -> list[list[str]]:
        return [c for c in self.commands if c[:3] == [PYTHON, "-m", "nuitka"]]

    @property
    def nuitka_envs(self) -> list[dict[str, str] | None]:
        """The `env` keyword of each Nuitka call (None: inherited environment unchanged)."""
        return [e for c, e in zip(self.commands, self.envs, strict=True) if c[:3] == [PYTHON, "-m", "nuitka"]]

    @property
    def nuitka_no_inputs(self) -> list[bool]:
        return [n for c, n in zip(self.commands, self.no_inputs, strict=True) if c[:3] == [PYTHON, "-m", "nuitka"]]

    def commands_starting(self, *prefix: str) -> list[list[str]]:
        return [c for c in self.commands if tuple(c[: len(prefix)]) == prefix]

    @property
    def output(self) -> str:
        return "\n".join(self.lines)


def write_app(
    root: Path, toml_body: str, *, version: str = "0.3.0", name: str = "my-app"
) -> Path:
    """Dựng một app giả theo chuẩn: pyproject.toml + main.py + .env + .env.example."""
    root.mkdir(parents=True, exist_ok=True)
    (root / "pyproject.toml").write_text(
        f'[project]\nname = "{name}"\nversion = "{version}"\n\n{toml_body}',
        encoding="utf-8",
    )
    (root / "main.py").write_text("print('hello')\n", encoding="utf-8")
    (root / ".env").write_text("SECRET=real\n", encoding="utf-8")
    (root / ".env.example").write_text("SECRET=\n", encoding="utf-8")
    return root
