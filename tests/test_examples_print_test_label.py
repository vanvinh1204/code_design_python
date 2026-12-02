"""Kiểm thử kịch bản kiểm chuẩn examples/print_test_label.py (seam: parse_simple_args(argv), build_payload(config))."""

import importlib.util
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parent.parent / "examples" / "print_test_label.py"


def _load_script():
    spec = importlib.util.spec_from_file_location("print_test_label", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.fixture
def script():
    return _load_script()


def test_defaults_apply_no_compensation_no_tray_and_rotate_90(script):
    config = script.parse_simple_args([])

    assert config["scale"] == (1.0, 1.0)
    assert config["shift_x"] == 0.0
    assert config["shift_y"] == 0.0
    assert config["tray"] is None
    assert config["rotate"] == 90
    assert config["dry_run"] is False


def test_default_payload_is_pclxl_without_tray_selection(script):
    payload = script.build_payload(script.parse_simple_args([]))

    assert b"@PJL ENTER LANGUAGE = PCLXL\r\n" in payload
    assert b"MEDIASOURCE" not in payload
    assert b"PCL5" not in payload.split(b"@PJL ENTER")[0]


def test_tray_and_host_from_argv_reach_the_payload_verbatim(script):
    config = script.parse_simple_args(["10.45.1.191", "--tray", "tray2", "--dry-run"])

    assert config["host"] == "10.45.1.191"
    assert config["tray"] == "tray2"
    assert config["dry_run"] is True
    assert b"@PJL SET MEDIASOURCE = tray2\r\n" in script.build_payload(config)


def test_scale_and_shift_flags_override_defaults(script):
    config = script.parse_simple_args(
        ["--scale", "0.9", "--scale-y", "0.95", "--shift-x", "1.5", "--shift-y", "-2", "--rotate", "0"]
    )

    assert config["scale"] == (0.9, 0.95)
    assert (config["shift_x"], config["shift_y"]) == (1.5, -2.0)
    assert config["rotate"] == 0


@pytest.mark.parametrize("rotate", [0, 90, 180, 270])
def test_label_rotation_line_reflects_actual_rotate(script, rotate):
    lines = script.calibration_info_lines(rotate=rotate)

    rotation_lines = [line for line in lines if "Hướng xoay" in line]
    assert rotation_lines == [f"• Hướng xoay: {rotate}° CW"]


class _RecordingTransport:
    def __init__(self):
        self.calls = []

    def send(self, host, port, payload, timeout):
        self.calls.append((host, port, payload))
        return True


def test_golden_flag_sends_the_committed_fixture_byte_for_byte(script):
    config = script.parse_simple_args(["10.45.1.193", "--golden"])
    transport = _RecordingTransport()

    assert script.send_prebuilt_file(config, transport) is True

    assert transport.calls == [("10.45.1.193", 9100, script.GOLDEN_FIXTURE.read_bytes())]


def test_send_file_takes_a_path_and_dry_run_sends_nothing(script, tmp_path):
    job = tmp_path / "job.prn"
    job.write_bytes(b"\x1b%-12345X@PJL")
    config = script.parse_simple_args(["10.45.1.193", "--send-file", str(job), "--dry-run"])
    transport = _RecordingTransport()

    assert config["host"] == "10.45.1.193"
    assert config["send_file"] == str(job)
    assert script.send_prebuilt_file(config, transport) is True
    assert transport.calls == []


def test_send_file_reports_failure_when_the_file_is_missing(script, tmp_path):
    config = script.parse_simple_args(["--send-file", str(tmp_path / "missing.prn")])
    transport = _RecordingTransport()

    assert script.send_prebuilt_file(config, transport) is False
    assert transport.calls == []
