"""setup_logger must not write the values of local variables when it logs an exception traceback.

loguru's default ``diagnose=True`` annotates every traceback line with the values of the
names on it, so a DB or device password held in a local variable ended up in the log file.
"""

import re

import pytest

from core_kit.logger import setup_logger

# Kept at module level: a traceback prints the source line of each frame, so the secret
# must never be written on a line that ends up in the traceback.
DB_SECRET = "synthetic-db-secret-7Q2x"
DEVICE_SECRET = "synthetic-device-secret-K9vd"

_ANSI = re.compile(r"\x1b\[[0-9;]*m")


def _open_connection(password: str) -> None:
    if password:
        raise ConnectionRefusedError("connection refused by db host")


def _connect_db(log_failure, device_password: str) -> None:
    # Frame below the catch point: the failing call names the secret-holding local.
    db_password = DB_SECRET
    try:
        _open_connection(db_password)
    except ConnectionRefusedError:
        log_failure()


def _start_device(log_failure) -> None:
    # Frame above the catch point: only shown because of loguru's backtrace=True.
    device_password = DEVICE_SECRET
    _connect_db(log_failure, device_password)


def _log_with_exception_method(logger) -> None:
    logger.exception("db connect failed")


def _log_with_opt_exception(logger) -> None:
    # The path a stdlib record with exc_info takes when it is bridged into loguru.
    import sys

    logger.opt(exception=sys.exc_info()).error("db connect failed")


def _log_failure_and_read(tmp_path, capsys, log_call, **setup_kwargs) -> tuple[str, str]:
    logger = setup_logger(log_dir=str(tmp_path), app_name="nolocals", **setup_kwargs)
    try:
        _start_device(lambda: log_call(logger))
        logger.complete()  # loguru writes the file through a queue
    finally:
        logger.remove()

    files = list(tmp_path.glob("nolocals*.log"))
    assert files, f"no log file in {tmp_path}"
    # The console sink is colorized; drop the color codes so they cannot split a value.
    return files[0].read_text(encoding="utf-8"), _ANSI.sub("", capsys.readouterr().out)


@pytest.mark.parametrize("log_call", [_log_with_exception_method, _log_with_opt_exception])
def test_exception_traceback_omits_local_values(tmp_path, capsys, log_call):
    log_file, console = _log_failure_and_read(tmp_path, capsys, log_call)

    for sink in (log_file, console):
        assert DB_SECRET not in sink
        assert DEVICE_SECRET not in sink
        # The traceback itself is still there.
        assert "db connect failed" in sink
        assert "Traceback" in sink
        assert "ConnectionRefusedError: connection refused by db host" in sink
        assert "_open_connection(db_password)" in sink


def test_diagnose_opt_in_shows_local_values(tmp_path, capsys):
    """Guards the test above against passing for the wrong reason: with diagnose on, the secrets do show."""
    log_file, _ = _log_failure_and_read(tmp_path, capsys, _log_with_exception_method, diagnose=True)

    assert DB_SECRET in log_file
    assert DEVICE_SECRET in log_file
