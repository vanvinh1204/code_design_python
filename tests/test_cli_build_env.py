"""`corekit build` v0.9.0: Nuitka environment from `[tool.corekit.build.nuitka]`, downloads switch, build report.

Driven through the CLI entry point `main(argv, ports)` with fake ports, like `test_cli_build.py`.
"""

import os
import sys

import pytest

from core_kit.cli import main
from core_kit.cli.ports import Ports, ProcessResult, _run
from corekit_fakes import PYTHON, FakeEnv, write_app

TARGET = """
[[tool.corekit.build.targets]]
name = "MyApp"
windowed = true
"""


def _app(tmp_path, monkeypatch, body: str):
    root = write_app(tmp_path / "apps" / "my_app", body)
    monkeypatch.chdir(root)
    return root


def _toml_path(path) -> str:
    return str(path).replace("\\", "/")


# ---- defaults unchanged ----


def test_without_nuitka_table_environment_and_downloads_are_unchanged(tmp_path, monkeypatch):
    _app(tmp_path, monkeypatch, TARGET)
    env = FakeEnv()
    assert main(["build", "--fast"], env.ports) == 0

    (cmd,) = env.nuitka_calls
    assert "--assume-yes-for-downloads" in cmd
    assert not any(a.startswith("--report") for a in cmd)
    assert env.nuitka_envs == [None]
    assert env.nuitka_no_inputs == [False]
    assert "Môi trường cho Nuitka" not in env.output


def test_ports_run_written_for_older_versions_still_works(tmp_path, monkeypatch):
    """A Ports.run that only knows (cmd, cwd, capture) keeps working when nothing new is declared."""
    _app(tmp_path, monkeypatch, TARGET)
    fake = FakeEnv()

    def old_run(cmd, cwd, capture=False):
        return fake.run(cmd, cwd, capture)

    ports = Ports(
        ask=fake.ask, is_interactive=lambda: False, echo=fake.echo, run=old_run,
        which=fake.which, python=PYTHON,
    )
    assert main(["build", "--release"], ports) == 0
    assert len(fake.nuitka_calls) == 1


# ---- environment declared in pyproject.toml ----


def test_declared_environment_is_passed_to_nuitka(tmp_path, monkeypatch):
    downloads = tmp_path / "nuitka" / "downloads"
    downloads.mkdir(parents=True)
    temp = tmp_path / "nuitka" / "tmp"
    root = _app(
        tmp_path,
        monkeypatch,
        TARGET
        + f"""
[tool.corekit.build.nuitka]
cache_dir = "../../nuitka/cache"
downloads_dir = "{_toml_path(downloads)}"
temp_dir = "{_toml_path(temp)}"
update_check = false
python_path = ["src", "lib"]
env = {{ YOLO_AUTOINSTALL = "False", HTTP_PROXY = "http://user:pw@127.0.0.1:9" }}
""",
    )
    (root / "src").mkdir()
    (root / "lib").mkdir()
    env = FakeEnv()
    assert main(["build", "--fast"], env.ports) == 0

    cache = tmp_path / "nuitka" / "cache"  # "../../nuitka/cache" from the app folder
    assert cache.is_dir() and temp.is_dir()  # created before Nuitka runs
    (nuitka_env,) = env.nuitka_envs
    assert nuitka_env == {
        "NUITKA_CACHE_DIR": str(cache),
        "NUITKA_CACHE_DIR_DOWNLOADS": str(downloads),
        "TMP": str(temp),
        "TEMP": str(temp),
        "NUITKA_UPDATE_CHECK": "never",
        "PYTHONPATH": os.pathsep.join([str(root / "src"), str(root / "lib")]),
        "YOLO_AUTOINSTALL": "False",
        "HTTP_PROXY": "http://user:pw@127.0.0.1:9",
    }
    # Names are shown, values are not.
    assert "NUITKA_CACHE_DIR" in env.output and "HTTP_PROXY" in env.output
    assert "user:pw" not in env.output


def test_update_check_left_alone_unless_switched_off(tmp_path, monkeypatch):
    _app(tmp_path, monkeypatch, TARGET + '\n[tool.corekit.build.nuitka]\nenv = { A = "1" }\n')
    env = FakeEnv()
    assert main(["build", "--fast"], env.ports) == 0
    assert env.nuitka_envs == [{"A": "1"}]


@pytest.mark.parametrize(
    "body, missing",
    [
        ('downloads_dir = "D:/__corekit_missing__/downloads"', "downloads_dir"),
        ('python_path = ["src"]', "python_path"),
        ('required_paths = ["tools/depends.exe"]', "tools/depends.exe"),
    ],
)
def test_missing_required_item_stops_before_nuitka(tmp_path, monkeypatch, body, missing):
    _app(
        tmp_path,
        monkeypatch,
        TARGET + '\n[[tool.corekit.build.targets]]\nname = "Second"\n'
        + f"\n[tool.corekit.build.nuitka]\n{body}\n",
    )
    env = FakeEnv(interactive=False)
    assert main(["build", "--fast"], env.ports) == 1
    assert missing in env.output
    assert "Build dừng trước khi gọi Nuitka" in env.output
    assert env.nuitka_calls == []


def test_required_paths_expand_declared_directories(tmp_path, monkeypatch):
    downloads = tmp_path / "dl"
    body = (
        TARGET
        + f'\n[tool.corekit.build.nuitka]\ndownloads_dir = "{_toml_path(downloads)}"\n'
        + 'required_paths = ["{downloads_dir}/depends/x86_64/depends.exe"]\n'
    )
    _app(tmp_path, monkeypatch, body)
    (downloads / "depends" / "x86_64").mkdir(parents=True)

    env = FakeEnv()
    assert main(["build", "--fast"], env.ports) == 1
    assert "depends.exe" in env.output and "required_paths" in env.output
    assert env.nuitka_calls == []

    (downloads / "depends" / "x86_64" / "depends.exe").write_bytes(b"MZ")
    env = FakeEnv()
    assert main(["build", "--fast"], env.ports) == 0
    assert len(env.nuitka_calls) == 1


def test_missing_required_item_stops_release_before_version_change(tmp_path, monkeypatch):
    root = _app(
        tmp_path,
        monkeypatch,
        TARGET + '\n[tool.corekit.build.nuitka]\nrequired_paths = ["tools/depends.exe"]\n',
    )
    before = (root / "pyproject.toml").read_bytes()
    env = FakeEnv(
        interactive=False, handlers={("git", "status", "--porcelain"): ProcessResult(0, "")}
    )
    assert main(["release", "--bump", "patch", "--no-publish"], env.ports) == 1
    assert "tools/depends.exe" in env.output
    assert (root / "pyproject.toml").read_bytes() == before
    assert env.nuitka_calls == []


@pytest.mark.parametrize(
    "body, expected",
    [
        ('required_paths = ["{cache_dir}/x"]', "cache_dir"),
        ('required_paths = ["{home}/x"]', "required_paths"),
        ('env = { PYTHONPATH = "src" }', "python_path"),
        ('env = { temp = "D:/t" }', "temp_dir"),
        ('env = { A = 1 }', "A"),
        ("cache-dir = 'D:/c'", "cache-dir"),
        ('downloads = "no"', "downloads"),
        ('python_path = "src"', "python_path"),
    ],
)
def test_invalid_nuitka_table_is_error(tmp_path, monkeypatch, body, expected):
    _app(tmp_path, monkeypatch, TARGET + f"\n[tool.corekit.build.nuitka]\n{body}\n")
    env = FakeEnv()
    assert main(["build", "--fast"], env.ports) == 1
    assert expected in env.output
    assert "[tool.corekit.build.nuitka]" in env.output
    assert env.nuitka_calls == []


def test_cache_dir_that_is_a_file_is_error(tmp_path, monkeypatch):
    root = _app(tmp_path, monkeypatch, TARGET + '\n[tool.corekit.build.nuitka]\ncache_dir = "cache"\n')
    (root / "cache").write_text("not a folder", encoding="utf-8")
    env = FakeEnv()
    assert main(["build", "--fast"], env.ports) == 1
    assert "cache_dir" in env.output
    assert env.nuitka_calls == []


# ---- downloads switch ----


def test_downloads_off_drops_assume_yes_and_closes_stdin(tmp_path, monkeypatch):
    _app(tmp_path, monkeypatch, TARGET + "\n[tool.corekit.build.nuitka]\ndownloads = false\n")
    env = FakeEnv()
    assert main(["build", "--release"], env.ports) == 0

    (cmd,) = env.nuitka_calls
    assert "--assume-yes-for-downloads" not in cmd
    assert env.nuitka_no_inputs == [True]
    assert "downloads = false" in env.output


def test_downloads_true_keeps_assume_yes(tmp_path, monkeypatch):
    _app(tmp_path, monkeypatch, TARGET + "\n[tool.corekit.build.nuitka]\ndownloads = true\n")
    env = FakeEnv()
    assert main(["build", "--fast"], env.ports) == 0
    (cmd,) = env.nuitka_calls
    assert "--assume-yes-for-downloads" in cmd
    assert env.nuitka_no_inputs == [False]


def test_real_run_lays_env_over_inherited_and_feeds_empty_stdin(tmp_path, monkeypatch):
    monkeypatch.setenv("COREKIT_INHERITED", "kept")
    code = (
        "import os, sys; "
        "print(os.environ.get('COREKIT_INHERITED'), os.environ.get('COREKIT_SET'), repr(sys.stdin.read()))"
    )
    result = _run(
        [sys.executable, "-c", code], tmp_path, capture=True,
        env={"COREKIT_SET": "new"}, no_input=True,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.split() == ["kept", "new", "''"]


def test_real_run_without_env_inherits_unchanged(tmp_path, monkeypatch):
    monkeypatch.setenv("COREKIT_INHERITED", "kept")
    result = _run(
        [sys.executable, "-c", "import os; print(os.environ.get('COREKIT_INHERITED'))"],
        tmp_path, capture=True,
    )
    assert result.stdout.strip() == "kept"


# ---- build report ----


def test_project_report_with_placeholders_per_target_and_mode(tmp_path, monkeypatch):
    root = _app(
        tmp_path,
        monkeypatch,
        '[tool.corekit.build]\nreport = "build/reports/{target}-{mode}.xml"\n'
        + TARGET
        + '\n[[tool.corekit.build.targets]]\nname = "Probe"\nreport = "reports/probe.xml"\n',
    )
    env = FakeEnv(interactive=False)
    assert main(["build", "--release"], env.ports) == 0

    first, second = env.nuitka_calls
    app_report = root / "build" / "reports" / "MyApp-release.xml"
    probe_report = root / "reports" / "probe.xml"
    assert f"--report={app_report}" in first
    assert f"--report={probe_report}" in second
    # Before extra_args and the entry file.
    assert first[-1] == str(root / "main.py")
    assert app_report.is_file() and probe_report.is_file()
    assert str(app_report) in env.output
    assert not (root / "build" / "release" / "MyApp" / "MyApp-release.xml").exists()


def test_stale_report_removed_when_nuitka_fails(tmp_path, monkeypatch):
    root = _app(tmp_path, monkeypatch, '[tool.corekit.build]\nreport = "build/{target}.xml"\n' + TARGET)
    stale = root / "build" / "MyApp.xml"
    stale.parent.mkdir(parents=True)
    stale.write_text("old", encoding="utf-8")

    assert main(["build", "--fast"], FakeEnv(nuitka_rc=2).ports) == 1
    assert not stale.exists()


@pytest.mark.parametrize(
    "report", ["build/{mode}/{target}/report.xml", "build/{mode}/.staging/report.xml"]
)
def test_report_inside_output_folder_is_refused(tmp_path, monkeypatch, report):
    _app(tmp_path, monkeypatch, f'[tool.corekit.build]\nreport = "{report}"\n' + TARGET)
    env = FakeEnv()
    assert main(["build", "--fast"], env.ports) == 1
    assert "báo cáo build" in env.output
    assert env.nuitka_calls == []


def test_report_with_unknown_placeholder_is_error(tmp_path, monkeypatch):
    _app(tmp_path, monkeypatch, TARGET + 'report = "build/{name}.xml"\n')
    env = FakeEnv()
    assert main(["build", "--fast"], env.ports) == 1
    assert "report" in env.output and "{target}" in env.output
