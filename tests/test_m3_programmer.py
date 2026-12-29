"""Milestone 3 automated tests for board profiles, bitstream validation, and FPGAProgrammer."""

from __future__ import annotations

import json
import os
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from common.bitstream import (
    XILINX_BIT_HEADER_PREFIX,
    XILINX_SYNC_WORD,
    BitstreamValidationError,
    compute_sha256_bytes,
    parse_xilinx_bit_header,
    validate_bitstream_file,
)
from common.boards import UnsupportedBoardError, get_board_profile, list_supported_boards
from gateway.services.programmer import (
    CommandResult,
    FPGAProgrammer,
    HardwareTestStatus,
    JobStatus,
    ProgrammingRequest,
    _default_command_runner,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
BLINK_BIT = REPO_ROOT / "projects" / "pynq_blink" / "nexus_blink.bit"
BLINK_EXPECTED_SHA256 = "7047fd14d0ec37206b3f7a20fd0d16c9b2aa09f4eafdcedf03586e4034356747"


def make_synthetic_bit(
    part: str = "xc7z020clg400-1",
    design: str = "test;Generator=unit-test",
    payload: bytes | None = None,
    include_sync: bool = True,
    declared_len: int | None = None,
) -> bytes:
    """Build a minimal structurally valid Xilinx .bit byte sequence for unit testing."""
    def tag(key: bytes, val: str) -> bytes:
        raw = val.encode("ascii") + b"\x00"
        return key + struct.pack(">H", len(raw)) + raw

    body = payload if payload is not None else (
        (b"\xff" * 32 + b"\x00\x00\x00\xbb\x11\x22\x00\x44" + b"\xff" * 16 + XILINX_SYNC_WORD + b"\x20\x00\x00\x00" * 4)
        if include_sync
        else (b"\xff" * 64)
    )
    length = len(body) if declared_len is None else declared_len
    return (
        XILINX_BIT_HEADER_PREFIX
        + tag(b"a", design)
        + tag(b"b", part)
        + tag(b"c", "2026/12/19")
        + tag(b"d", "12:00:00")
        + b"e"
        + struct.pack(">I", length)
        + body
    )


def ready_scan(model: str = "xc7z020", vid: str = "0403", pid: str = "6010") -> dict:
    return {
        "application": "FPGA Nexus Gateway Agent",
        "timestamp": "2026-12-19T11:00:00+00:00",
        "gateway_status": "online",
        "usb": {
            "detected": True,
            "devices": [
                {
                    "vendor_id": vid,
                    "product_id": pid,
                    "description": f"Bus 001 Device 009: ID {vid}:{pid} Future Technology Devices International, Ltd FT2232C/D/H Dual UART/FIFO IC",
                }
            ],
        },
        "jtag": {
            "detected": True,
            "manufacturer": "Xilinx",
            "family": "zynq",
            "fpga_model": model,
            "raw_output": f"index 0:\n  idcode 0x4ba00477\nindex 1:\n  idcode 0x3727093\n  manufacturer Xilinx\n  family zynq\n  model {model}",
            "error": None,
        },
        "hardware_status": "ready",
    }


class TestMilestone3Programmer(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.allowed = self.root / "jobs"
        self.allowed.mkdir()
        self.locks = self.root / "locks"
        self.audit = self.root / "logs" / "programming.log"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _make_programmer(
        self,
        *,
        allowed_dirs=None,
        scanner=None,
        runner=None,
        finder=None,
        max_bytes: int = 64 * 1024 * 1024,
    ) -> FPGAProgrammer:
        return FPGAProgrammer(
            allowed_dirs=allowed_dirs if allowed_dirs is not None else (self.allowed,),
            max_bitstream_bytes=max_bytes,
            locks_dir=self.locks,
            audit_log_path=self.audit,
            hardware_scanner=scanner or ready_scan,
            command_runner=runner or (lambda cmd, t: CommandResult(0, "Load SRAM: 100.00%\nDone\n", "")),
            executable_finder=finder or (lambda name: f"/usr/bin/{name}"),
        )

    # ---- Positive tests ----
    def test_board_profile_allowlist(self) -> None:
        profile = get_board_profile("pynq_z2")
        self.assertEqual(profile.fpga_part, "xc7z020clg400-1")
        self.assertEqual(profile.programmer, "openFPGALoader")
        self.assertEqual(profile.programmer_board_id, "pynq_z2")
        self.assertEqual([b["board_id"] for b in list_supported_boards()], ["lattice_ecp5_versa_01", "lattice_ice40up5k_mdp", "pynq_z2", "vicharak_shrike_lite_01"])

    def test_validate_real_blink_bitstream_and_sha256(self) -> None:
        self.assertTrue(BLINK_BIT.is_file(), f"Missing real bitstream: {BLINK_BIT}")
        meta = validate_bitstream_file(
            BLINK_BIT,
            allowed_dirs=(REPO_ROOT / "projects",),
            expected_fpga_part="xc7z020clg400-1",
            expected_sha256=BLINK_EXPECTED_SHA256,
        )
        self.assertEqual(meta.size_bytes, 4045667)
        self.assertEqual(meta.sha256, BLINK_EXPECTED_SHA256)
        self.assertEqual(meta.target_part, "xc7z020clg400-1")
        self.assertEqual(meta.data_length_bytes, 0x3DBAFC)
        self.assertEqual(meta.sync_word_offset, 151)

    def test_program_success_real_bitstream_mocked_hardware(self) -> None:
        captured = {}

        def fake_runner(cmd, timeout):
            captured["cmd"] = list(cmd)
            captured["timeout"] = timeout
            return CommandResult(0, "Open file DONE\nParse file DONE\nLoad SRAM: 100.00%\nDone\n", "")

        prog = self._make_programmer(
            allowed_dirs=(REPO_ROOT / "projects",),
            runner=fake_runner,
        )
        req = ProgrammingRequest(
            board_id="pynq_z2",
            bitstream_path=str(BLINK_BIT),
            job_id="m3-unit-001",
            expected_sha256=BLINK_EXPECTED_SHA256,
            timeout_seconds=45,
        )
        res = prog.program(req)

        self.assertEqual(res["status"], JobStatus.PROGRAMMED.value)
        self.assertEqual(
            res["hardware_test_status"], HardwareTestStatus.REQUIRES_CONFIRMATION.value
        )
        self.assertEqual(res["job_id"], "m3-unit-001")
        self.assertEqual(res["board_id"], "pynq_z2")
        self.assertEqual(res["fpga_part"], "xc7z020clg400-1")
        self.assertEqual(res["bitstream"]["sha256"], BLINK_EXPECTED_SHA256)
        self.assertEqual(res["bitstream"]["size_bytes"], 4045667)
        self.assertEqual(res["programming"]["return_code"], 0)
        self.assertIn("Done", res["programming"]["stdout"])
        self.assertEqual(
            captured["cmd"],
            ["/usr/bin/openFPGALoader", "-b", "pynq_z2", str(BLINK_BIT.resolve())],
        )
        self.assertEqual(captured["timeout"], 45)
        self.assertEqual(
            [s["status"] for s in res["status_history"]],
            ["queued", "validating", "programming", "programmed"],
        )
        self.assertIsNone(res["error"])

        # Audit log entry written
        lines = self.audit.read_text(encoding="utf-8").strip().splitlines()
        self.assertEqual(len(lines), 1)
        entry = json.loads(lines[0])
        self.assertEqual(entry["job_id"], "m3-unit-001")
        self.assertEqual(entry["status"], "programmed")
        self.assertEqual(entry["bitstream_sha256"], BLINK_EXPECTED_SHA256)

    def test_default_command_runner_uses_shell_false(self) -> None:
        with mock.patch("gateway.services.programmer.subprocess.Popen") as mpopen:
            fake_proc = mock.MagicMock()
            fake_proc.returncode = 0
            fake_proc.communicate.return_value = ("ok", "")
            mpopen.return_value = fake_proc
            res = _default_command_runner(["/usr/bin/openFPGALoader", "-b", "pynq_z2", "a.bit"], 30)
            self.assertEqual(res.returncode, 0)
            _, kwargs = mpopen.call_args
            self.assertIs(kwargs["shell"], False)
            self.assertIs(kwargs["start_new_session"], True)
            fake_proc.communicate.assert_called_once_with(timeout=30)

    # ---- Negative tests ----
    def test_missing_bitstream(self) -> None:
        prog = self._make_programmer()
        res = prog.program(ProgrammingRequest("pynq_z2", str(self.allowed / "absent.bit")))
        self.assertEqual(res["status"], "failed")
        self.assertEqual(res["error"]["code"], "file_not_found")

    def test_empty_bitstream(self) -> None:
        empty = self.allowed / "empty.bit"
        empty.write_bytes(b"")
        prog = self._make_programmer()
        res = prog.program(ProgrammingRequest("pynq_z2", str(empty)))
        self.assertEqual(res["status"], "failed")
        self.assertEqual(res["error"]["code"], "empty_bitstream")

    def test_directory_instead_of_file(self) -> None:
        d = self.allowed / "folder.bit"
        d.mkdir()
        prog = self._make_programmer()
        res = prog.program(ProgrammingRequest("pynq_z2", str(d)))
        self.assertEqual(res["status"], "failed")
        self.assertEqual(res["error"]["code"], "is_directory")

    def test_invalid_extension_rejected(self) -> None:
        bad = self.allowed / "payload.sh"
        bad.write_bytes(make_synthetic_bit())
        prog = self._make_programmer()
        res = prog.program(ProgrammingRequest("pynq_z2", str(bad)))
        self.assertEqual(res["status"], "failed")
        self.assertEqual(res["error"]["code"], "invalid_extension")

    def test_directory_traversal_rejected(self) -> None:
        outside = self.root / "outside.bit"
        outside.write_bytes(make_synthetic_bit())
        traversal = f"{self.allowed}/../outside.bit"
        prog = self._make_programmer()
        res = prog.program(ProgrammingRequest("pynq_z2", traversal))
        self.assertEqual(res["status"], "failed")
        self.assertEqual(res["error"]["code"], "path_not_allowed")

    def test_symlink_escape_rejected(self) -> None:
        outside = self.root / "outside.bit"
        outside.write_bytes(make_synthetic_bit())
        link = self.allowed / "escape.bit"
        os.symlink(outside, link)
        prog = self._make_programmer()
        res = prog.program(ProgrammingRequest("pynq_z2", str(link)))
        self.assertEqual(res["status"], "failed")
        self.assertEqual(res["error"]["code"], "path_not_allowed")

    def test_unsupported_board_rejected(self) -> None:
        bit = self.allowed / "ok.bit"
        bit.write_bytes(make_synthetic_bit())
        prog = self._make_programmer()
        for bad_board in ("mimas_a7", "nexys_a7", "", "pynq_z2; rm -rf /"):
            res = prog.program(ProgrammingRequest(bad_board, str(bit)))
            self.assertEqual(res["status"], "failed")
            self.assertEqual(res["error"]["code"], "unsupported_board")
        with self.assertRaises(UnsupportedBoardError):
            get_board_profile("mimas_a7")

    def test_incorrect_fpga_target_rejected(self) -> None:
        wrong = self.allowed / "mimas.bit"
        wrong.write_bytes(make_synthetic_bit(part="xc7a50tcsg324-1"))
        prog = self._make_programmer()
        res = prog.program(ProgrammingRequest("pynq_z2", str(wrong)))
        self.assertEqual(res["status"], "failed")
        self.assertEqual(res["error"]["code"], "fpga_part_mismatch")

    def test_corrupt_header_length_mismatch_and_missing_sync(self) -> None:
        with self.assertRaises(BitstreamValidationError):
            parse_xilinx_bit_header(b"not a bitstream at all")
        with self.assertRaises(BitstreamValidationError) as ctx1:
            parse_xilinx_bit_header(make_synthetic_bit(declared_len=99999))
        self.assertEqual(ctx1.exception.code, "bitstream_length_mismatch")
        with self.assertRaises(BitstreamValidationError) as ctx2:
            parse_xilinx_bit_header(make_synthetic_bit(include_sync=False))
        self.assertEqual(ctx2.exception.code, "missing_sync_word")

    def test_expected_sha256_mismatch_rejected(self) -> None:
        bit = self.allowed / "ok.bit"
        data = make_synthetic_bit()
        bit.write_bytes(data)
        prog = self._make_programmer()
        res = prog.program(ProgrammingRequest("pynq_z2", str(bit), expected_sha256="0" * 64))
        self.assertEqual(res["status"], "failed")
        self.assertEqual(res["error"]["code"], "sha256_mismatch")
        self.assertNotEqual(compute_sha256_bytes(data), "0" * 64)

    def test_oversized_bitstream_rejected(self) -> None:
        bit = self.allowed / "big.bit"
        bit.write_bytes(make_synthetic_bit())
        prog = self._make_programmer(max_bytes=32)
        res = prog.program(ProgrammingRequest("pynq_z2", str(bit)))
        self.assertEqual(res["status"], "failed")
        self.assertEqual(res["error"]["code"], "file_too_large")

    def test_missing_openfpgaloader_executable(self) -> None:
        bit = self.allowed / "ok.bit"
        bit.write_bytes(make_synthetic_bit())
        prog = self._make_programmer(finder=lambda name: None)
        res = prog.program(ProgrammingRequest("pynq_z2", str(bit)))
        self.assertEqual(res["status"], "failed")
        self.assertEqual(res["error"]["code"], "programmer_not_found")

    def test_usb_not_detected(self) -> None:
        bit = self.allowed / "ok.bit"
        bit.write_bytes(make_synthetic_bit())
        scan = ready_scan()
        scan["usb"] = {"detected": False, "devices": []}
        prog = self._make_programmer(scanner=lambda: scan)
        res = prog.program(ProgrammingRequest("pynq_z2", str(bit)))
        self.assertEqual(res["status"], "failed")
        self.assertEqual(res["error"]["code"], "usb_not_detected")

    def test_jtag_detection_failure(self) -> None:
        bit = self.allowed / "ok.bit"
        bit.write_bytes(make_synthetic_bit())
        scan = ready_scan()
        scan["jtag"] = {"detected": False, "error": "JTAG init failed", "fpga_model": None}
        prog = self._make_programmer(scanner=lambda: scan)
        res = prog.program(ProgrammingRequest("pynq_z2", str(bit)))
        self.assertEqual(res["status"], "failed")
        self.assertEqual(res["error"]["code"], "jtag_not_detected")

    def test_jtag_model_mismatch(self) -> None:
        bit = self.allowed / "ok.bit"
        bit.write_bytes(make_synthetic_bit())
        prog = self._make_programmer(scanner=lambda: ready_scan(model="xc7a50t"))
        res = prog.program(ProgrammingRequest("pynq_z2", str(bit)))
        self.assertEqual(res["status"], "failed")
        self.assertEqual(res["error"]["code"], "jtag_model_mismatch")

    def test_programmer_nonzero_exit_code(self) -> None:
        bit = self.allowed / "ok.bit"
        bit.write_bytes(make_synthetic_bit())
        prog = self._make_programmer(runner=lambda cmd, t: CommandResult(2, "", "Cable unplugged"))
        res = prog.program(ProgrammingRequest("pynq_z2", str(bit)))
        self.assertEqual(res["status"], "failed")
        self.assertEqual(res["error"]["code"], "programming_failed")
        self.assertEqual(res["programming"]["return_code"], 2)
        self.assertEqual(res["hardware_test_status"], HardwareTestStatus.NOT_RUN.value)

    def test_programmer_timeout(self) -> None:
        bit = self.allowed / "ok.bit"
        bit.write_bytes(make_synthetic_bit())
        prog = self._make_programmer(
            runner=lambda cmd, t: CommandResult(-1, "", "Command timed out after 5s", timed_out=True)
        )
        res = prog.program(ProgrammingRequest("pynq_z2", str(bit), timeout_seconds=5))
        self.assertEqual(res["status"], "failed")
        self.assertEqual(res["error"]["code"], "programming_timeout")
        self.assertTrue(res["programming"]["timed_out"])

    def test_invalid_timeout_rejected(self) -> None:
        bit = self.allowed / "ok.bit"
        bit.write_bytes(make_synthetic_bit())
        prog = self._make_programmer()
        for bad_t in (0, -1, 601):
            res = prog.program(ProgrammingRequest("pynq_z2", str(bit), timeout_seconds=bad_t))
            self.assertEqual(res["status"], "failed")
            self.assertEqual(res["error"]["code"], "invalid_timeout")

    def test_concurrent_programming_request_blocked_in_process(self) -> None:
        bit = self.allowed / "ok.bit"
        bit.write_bytes(make_synthetic_bit())
        entered = threading.Event()
        release = threading.Event()

        def slow_runner(cmd, t):
            entered.set()
            release.wait(timeout=5)
            return CommandResult(0, "Done\n", "")

        prog = self._make_programmer(runner=slow_runner)
        results = {}

        t1 = threading.Thread(
            target=lambda: results.__setitem__("first", prog.program(ProgrammingRequest("pynq_z2", str(bit), job_id="j1")))
        )
        t1.start()
        self.assertTrue(entered.wait(timeout=3), "First programming job did not start in time")
        results["second"] = prog.program(ProgrammingRequest("pynq_z2", str(bit), job_id="j2"))
        release.set()
        t1.join(timeout=5)

        self.assertEqual(results["first"]["status"], "programmed")
        self.assertEqual(results["second"]["status"], "failed")
        self.assertEqual(results["second"]["error"]["code"], "board_busy")

    def test_concurrent_programming_blocked_cross_process_flock(self) -> None:
        bit = self.allowed / "ok.bit"
        bit.write_bytes(make_synthetic_bit())
        self.locks.mkdir(parents=True, exist_ok=True)
        lock_file = self.locks / "pynq_z2.lock"
        # Hold flock in a child process.
        code = (
            "import fcntl, sys, time; "
            f"f = open({str(lock_file)!r}, 'a+'); "
            "fcntl.flock(f.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB); "
            "print('LOCKED', flush=True); "
            "time.sleep(2.5)"
        )
        holder = subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE, text=True)
        try:
            assert holder.stdout is not None
            line = holder.stdout.readline().strip()
            self.assertEqual(line, "LOCKED")
            prog = self._make_programmer()
            res = prog.program(ProgrammingRequest("pynq_z2", str(bit), job_id="cross-proc"))
            self.assertEqual(res["status"], "failed")
            self.assertEqual(res["error"]["code"], "board_busy")
        finally:
            holder.terminate()
            holder.wait(timeout=5)
            if holder.stdout is not None:
                holder.stdout.close()


if __name__ == "__main__":
    unittest.main()
