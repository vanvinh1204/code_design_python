"""setup_logger in a windowed exe (PyInstaller windowed, Nuitka without console), where sys.stdout / sys.stderr are None."""

import logging
import sys

import pytest

from core_kit.logger import setup_logger


def _flush(logger) -> None:
    if hasattr(logger, "complete"):  # loguru writes the file through a queue
        logger.complete()
    else:
        for handler in logger.handlers:
            handler.flush()


def _teardown(logger) -> None:
    if hasattr(logger, "remove"):
        logger.remove()
    else:
        for handler in list(logger.handlers):
            handler.close()
            logger.removeHandler(handler)


def _read_log(log_dir, app_name: str) -> str:
    files = list(log_dir.glob(f"{app_name}*.log"))
    assert files, f"no log file for {app_name} in {log_dir}"
    return files[0].read_text(encoding="utf-8")


@pytest.fixture
def no_loguru(monkeypatch):
    """Make `from loguru import logger` raise ImportError so setup_logger takes the standard logging fallback."""
    monkeypatch.setitem(sys.modules, "loguru", None)


@pytest.mark.parametrize("missing", [("stdout",), ("stderr",), ("stdout", "stderr")])
def test_loguru_without_console_writes_file(monkeypatch, tmp_path, missing):
    for name in missing:
        monkeypatch.setattr(sys, name, None)

    logger = setup_logger(log_dir=str(tmp_path), app_name="noconsole")
    try:
        logger.info("windowed start")
        _flush(logger)
    finally:
        _teardown(logger)

    assert "windowed start" in _read_log(tmp_path, "noconsole")


def test_loguru_with_console_still_logs_to_stdout(capsys, tmp_path):
    logger = setup_logger(log_dir=str(tmp_path), app_name="console")
    try:
        logger.info("console start")
        _flush(logger)
    finally:
        _teardown(logger)

    assert "console start" in capsys.readouterr().out
    assert "console start" in _read_log(tmp_path, "console")


@pytest.mark.parametrize("missing", [("stdout",), ("stderr",), ("stdout", "stderr")])
def test_std_logging_fallback_without_console_writes_file(no_loguru, monkeypatch, tmp_path, missing):
    for name in missing:
        monkeypatch.setattr(sys, name, None)
    app_name = "fallback_noconsole_" + "_".join(missing)

    logger = setup_logger(log_dir=str(tmp_path), app_name=app_name)
    try:
        assert isinstance(logger, logging.Logger)
        console = [h for h in logger.handlers if not isinstance(h, logging.FileHandler)]
        if sys.stdout is None:
            # StreamHandler(None) silently falls back to sys.stderr (or to nothing), so none is added.
            assert console == []
        else:
            assert [h.stream for h in console] == [sys.stdout]
        logger.info("windowed start")
        _flush(logger)
    finally:
        _teardown(logger)

    assert "windowed start" in _read_log(tmp_path, app_name)


def test_std_logging_fallback_with_console_still_logs_to_stdout(no_loguru, capsys, tmp_path):
    logger = setup_logger(log_dir=str(tmp_path), app_name="fallback_console")
    try:
        assert isinstance(logger, logging.Logger)
        logger.info("console start")
        _flush(logger)
    finally:
        _teardown(logger)

    assert "console start" in capsys.readouterr().out
    assert "console start" in _read_log(tmp_path, "fallback_console")
