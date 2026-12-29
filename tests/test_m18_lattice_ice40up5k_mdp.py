"""M18 tests for Pactron / Lattice iCE40UP5K-MDP-EVN Rev D (U3) integration."""

from __future__ import annotations

import hashlib
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from common.bitstream import (
    BitstreamValidationError,
    validate_bitstream_for_board,
    validate_ice40_bitstream_file,
)
from common.boards import get_board_profile, list_supported_boards
from gateway.config import GatewayConfig
from gateway.hardware.detector import (
    build_iceprog_device_arg,
    device_matches_profile,
    scan_hardware,
)
from gateway.services.board_manager import BoardManager
from gateway.services.programmer import (
    CommandResult,
    FPGAProgrammer,
    ProgrammingRequest,
    build_iceprog_command,
)

REPO_ROOT = Path(__file__).resolve().parent.parent
ICE40_BLINK_BIN = REPO_ROOT / "projects" / "ice40up5k_mdp_blink" / "u3_led_blink.bin"
SHRIKE_BLINK_BIN = REPO_ROOT / "projects" / "shrike_lite_blink" / "led_blink.bin"
ECP5_BLINK_BIT = REPO_ROOT / "projects" / "ecp5_versa_blink" / "versa_blink.bit"
PYNQ_BLINK_BIT = REPO_ROOT / "projects" / "pynq_blink" / "nexus_blink.bit"


def _fake_mdp_usb():
    return {
        "detected": True,
        "devices": [
            {
                "vendor_id": "0403",
                "product_id": "6010",
                "bus": "001",
                "device": "079",
                "busdev_num": "001:079",
                "usb_path": "pci-0000:00:14.0-usb-0:8.1",
                "ftdi_serial": None,
                "vendor_string": "FTDI",
                "model_string": "Dual_RS232-HS",
                "shared_factory_serial": False,
                "description": "Bus 001 Device 079: ID 0403:6010 FTDI Dual RS232-HS",
            }
        ],
        "selector": None,
    }


def _fake_mixed_usb():
    return {
        "detected": True,
        "devices": [
            *_fake_mdp_usb()["devices"],
            {
                "vendor_id": "0403",
                "product_id": "6010",
                "bus": "001",
                "device": "030",
                "busdev_num": "001:030",
                "usb_path": "pci-0000:00:14.0-usb-0:10.3",
                "ftdi_serial": "1234-tul",
                "vendor_string": "Xilinx",
                "model_string": "TUL",
                "shared_factory_serial": True,
            },
            {
                "vendor_id": "0403",
                "product_id": "6010",
                "bus": "001",
                "device": "031",
                "busdev_num": "001:031",
                "usb_path": "pci-0000:00:14.0-usb-0:8.2",
                "ftdi_serial": "FT1V73S6",
                "vendor_string": "FTDI",
                "model_string": "Lattice_ECP5_5G_VERSA_Board",
                "shared_factory_serial": False,
            },
        ],
        "selector": None,
    }


class TestM18Ice40Up5kMdp(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.cfg = GatewayConfig(
            data_dir=self.tmp / "data",
            jobs_dir=self.tmp / "jobs",
            locks_dir=self.tmp / "locks",
            logs_dir=self.tmp / "logs",
            db_path=self.tmp / "gateway.db",
            allowed_bitstream_dirs=(self.tmp, REPO_ROOT / "projects"),
        )
        self.cfg.ensure_dirs()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_profile_registered_and_isolated(self) -> None:
        enabled = {p["board_id"] for p in list_supported_boards()}
        self.assertIn("lattice_ice40up5k_mdp", enabled)
        self.assertIn("pynq_z2", enabled)
        self.assertIn("lattice_ecp5_versa_01", enabled)
        self.assertIn("vicharak_shrike_lite_01", enabled)

        prof = get_board_profile("lattice_ice40up5k_mdp")
        self.assertEqual(prof.fpga_part, "iCE40UP5K-UWG30")
        self.assertEqual(prof.family, "iCE40UP")
        self.assertEqual(prof.transport, "usb_spi")
        self.assertFalse(prof.jtag_required)
        self.assertEqual(prof.programming_mode, "sram")
        self.assertEqual(prof.programmer_kind, "ice40_iceprog")
        self.assertEqual(prof.allowed_extensions, (".bin",))

    def test_shared_0403_6010_usb_disambiguation(self) -> None:
        mdp_dev, pynq_dev, ecp5_dev = _fake_mixed_usb()["devices"]
        p_mdp = get_board_profile("lattice_ice40up5k_mdp")
        p_pynq = get_board_profile("pynq_z2")
        p_ecp5 = get_board_profile("lattice_ecp5_versa_01")
        p_shrike = get_board_profile("vicharak_shrike_lite_01")

        self.assertTrue(device_matches_profile(mdp_dev, p_mdp))
        self.assertFalse(device_matches_profile(mdp_dev, p_pynq))
        self.assertFalse(device_matches_profile(mdp_dev, p_ecp5))
        self.assertFalse(device_matches_profile(mdp_dev, p_shrike))

        self.assertFalse(device_matches_profile(pynq_dev, p_mdp))
        self.assertFalse(device_matches_profile(ecp5_dev, p_mdp))

    def test_ice40_bitstream_validator_accepts_real_and_rejects_cross_format(self) -> None:
        prof = get_board_profile("lattice_ice40up5k_mdp")
        real_bytes = ICE40_BLINK_BIN.read_bytes()
        sha = hashlib.sha256(real_bytes).hexdigest()

        meta = validate_bitstream_for_board(
            ICE40_BLINK_BIN,
            (REPO_ROOT / "projects",),
            board_profile=prof,
            expected_sha256=sha,
        )
        self.assertEqual(meta.bitstream_format, "lattice_ice40up5k_bin")
        self.assertEqual(meta.size_bytes, 104090)
        self.assertEqual(meta.sync_word_offset, 4)

        # Reject Shrike .bin on iCE40 validator
        with self.assertRaises(BitstreamValidationError):
            validate_ice40_bitstream_file(SHRIKE_BLINK_BIN, (REPO_ROOT / "projects",))

        # Reject iCE40 .bin on Shrike validator
        shrike_prof = get_board_profile("vicharak_shrike_lite_01")
        with self.assertRaises(BitstreamValidationError):
            validate_bitstream_for_board(ICE40_BLINK_BIN, (REPO_ROOT / "projects",), board_profile=shrike_prof)

        # Reject Xilinx/ECP5 .bit extensions & contents
        for bad_path in (ECP5_BLINK_BIT, PYNQ_BLINK_BIT):
            with self.assertRaises(BitstreamValidationError):
                validate_bitstream_for_board(bad_path, (REPO_ROOT / "projects",), board_profile=prof)

        # Reject truncated .bin and corrupted tail
        trunc = self.tmp / "trunc.bin"
        trunc.write_bytes(real_bytes[:5000])
        with self.assertRaises(BitstreamValidationError):
            validate_ice40_bitstream_file(trunc, (self.tmp,))

        bad_tail = self.tmp / "bad_tail.bin"
        bad_tail.write_bytes(real_bytes[:-3] + b"\xff\xff\xff")
        with self.assertRaises(BitstreamValidationError):
            validate_ice40_bitstream_file(bad_tail, (self.tmp,))

        # Reject SHA-256 mismatch
        with self.assertRaises(BitstreamValidationError):
            validate_ice40_bitstream_file(ICE40_BLINK_BIN, (REPO_ROOT / "projects",), expected_sha256="0" * 64)

    def test_iceprog_command_generation_and_injection_guard(self) -> None:
        prof = get_board_profile("lattice_ice40up5k_mdp")
        self.assertEqual(build_iceprog_device_arg("001:079"), "d:001/079")
        self.assertEqual(build_iceprog_device_arg(ftdi_serial="ABC123"), "s:0x0403:0x6010:ABC123")
        with self.assertRaises(ValueError):
            build_iceprog_device_arg("001;rm -rf /")

        cmd = build_iceprog_command(
            "/home/sahiln/opt/ecp5/bin/iceprog",
            prof,
            str(ICE40_BLINK_BIN),
            busdev_num="001:079",
        )
        self.assertEqual(
            cmd,
            ["/home/sahiln/opt/ecp5/bin/iceprog", "-d", "d:001/079", "-I", "A", "-S", str(ICE40_BLINK_BIN)],
        )
        self.assertIn("-S", cmd)
        self.assertNotIn("-b", cmd)
        self.assertNotIn("-X", cmd)

    def test_scan_hardware_usb_spi_skips_openfpgaloader(self) -> None:
        prof = get_board_profile("lattice_ice40up5k_mdp")
        with (
            mock.patch("gateway.hardware.detector.detect_usb", return_value=_fake_mdp_usb()),
            mock.patch("gateway.hardware.detector.detect_jtag", side_effect=AssertionError("must not call detect_jtag")),
            mock.patch("gateway.hardware.detector.find_iceprog_executable", return_value="/usr/bin/true"),
        ):
            res = scan_hardware(profile=prof)
        self.assertEqual(res["hardware_status"], "ready")
        self.assertTrue(res["usb"]["detected"])
        self.assertTrue(res["jtag"]["detected"])
        self.assertEqual(res["jtag"]["fpga_model"], "iCE40UP5K")
        self.assertIsNone(res["jtag"]["idcode"])

    def test_programmer_ice40_adapter_mocked_success_and_failure(self) -> None:
        captured = []
        next_result = {"res": CommandResult(0, "init..\nprogramming..\nBye.\n", "")}

        def fake_runner(cmd, _timeout):
            captured.append(list(cmd))
            return next_result["res"]

        def fake_scanner(busdev_num=None, ftdi_serial=None, usb_path=None, profile=None):
            return {
                "usb": _fake_mdp_usb(),
                "jtag": {
                    "detected": True,
                    "manufacturer": "lattice",
                    "family": "iCE40UP",
                    "fpga_model": "iCE40UP5K",
                    "idcode": None,
                    "error": None,
                },
                "hardware_status": "ready",
            }

        prog = FPGAProgrammer(
            config=self.cfg,
            hardware_scanner=fake_scanner,
            command_runner=fake_runner,
            executable_finder=lambda name: f"/mock/{name}",
        )
        expected_sha = hashlib.sha256(ICE40_BLINK_BIN.read_bytes()).hexdigest()

        # 1. Successful volatile CRAM load
        res = prog.program(
            ProgrammingRequest(
                board_id="lattice_ice40up5k_mdp",
                bitstream_path=str(ICE40_BLINK_BIN),
                expected_sha256=expected_sha,
                job_id="m18-mock-001",
            )
        )
        self.assertEqual(res["status"], "programmed")
        self.assertIsNone(res["error"])
        self.assertEqual(res["hardware_test_status"], "requires_user_confirmation")
        self.assertIn("iceprog -S", res["verification_scope"])
        self.assertNotIn("openFPGALoader", res["verification_scope"])
        self.assertEqual(res["programming"]["adapter"], "ice40_iceprog")
        self.assertEqual(res["programming"]["return_code"], 0)
        self.assertFalse(res["programming"]["timed_out"])
        self.assertEqual(
            captured[0],
            ["/mock/iceprog", "-d", "d:001/079", "-I", "A", "-S", str(ICE40_BLINK_BIN)],
        )

        # 2. Nonzero iceprog exit status must fail and propagate stderr
        next_result["res"] = CommandResult(2, "", "Can't find iCE FTDI USB device")
        res_fail = prog.program(
            ProgrammingRequest(
                board_id="lattice_ice40up5k_mdp",
                bitstream_path=str(ICE40_BLINK_BIN),
                expected_sha256=expected_sha,
                job_id="m18-mock-002",
            )
        )
        self.assertEqual(res_fail["status"], "failed")
        self.assertEqual(res_fail["hardware_test_status"], "not_run")
        self.assertEqual(res_fail["error"]["code"], "programming_failed")
        self.assertIn("exited with code 2", res_fail["error"]["message"])
        self.assertIn("Can't find iCE FTDI USB device", res_fail["error"]["message"])
        self.assertEqual(res_fail["programming"]["return_code"], 2)
        self.assertFalse(res_fail["programming"]["timed_out"])
        self.assertIn("iceprog -S", res_fail["verification_scope"])

        # 3. Timeout must fail cleanly with programming_timeout without false success
        next_result["res"] = CommandResult(-1, "", "Command timed out after 5s", timed_out=True)
        res_timeout = prog.program(
            ProgrammingRequest(
                board_id="lattice_ice40up5k_mdp",
                bitstream_path=str(ICE40_BLINK_BIN),
                expected_sha256=expected_sha,
                timeout_seconds=5,
                job_id="m18-mock-003",
            )
        )
        self.assertEqual(res_timeout["status"], "failed")
        self.assertEqual(res_timeout["hardware_test_status"], "not_run")
        self.assertEqual(res_timeout["error"]["code"], "programming_timeout")
        self.assertIn("timed out after 5 seconds", res_timeout["error"]["message"])
        self.assertTrue(res_timeout["programming"]["timed_out"])
        self.assertIn("iceprog -S", res_timeout["verification_scope"])

        # Board manager recognizes USB-SPI honestly alongside PYNQ/ECP5
        bm = BoardManager(config=self.cfg, hardware_scanner=fake_scanner, usb_detector=_fake_mixed_usb)
        try:
            ids = bm.discover_usb_boards()
            self.assertIn("lattice_ice40up5k_mdp", ids)
            self.assertIn("pynq_z2", ids)
            self.assertIn("lattice_ecp5_versa_01", ids)
            st = bm.refresh_hardware("lattice_ice40up5k_mdp")
            self.assertEqual(st["availability"], "available")
            self.assertIn("iceprog", st["status_reason"])
        finally:
            bm.close()

    def test_verification_scope_matches_adapter(self) -> None:
        from gateway.services.programmer import _verification_scope_for_profile

        ice_scope = _verification_scope_for_profile(get_board_profile("lattice_ice40up5k_mdp"))
        shrike_scope = _verification_scope_for_profile(get_board_profile("vicharak_shrike_lite_01"))
        ecp5_scope = _verification_scope_for_profile(get_board_profile("lattice_ecp5_versa_01"))
        pynq_scope = _verification_scope_for_profile(get_board_profile("pynq_z2"))
        none_scope = _verification_scope_for_profile(None)

        self.assertIn("iceprog -S", ice_scope)
        self.assertNotIn("openFPGALoader", ice_scope)
        self.assertIn("mpremote", shrike_scope)
        self.assertIn("shrike.flash()", shrike_scope)
        self.assertNotIn("openFPGALoader", shrike_scope)
        self.assertIn("openFPGALoader", ecp5_scope)
        self.assertIn("openFPGALoader", pynq_scope)
        self.assertNotIn("openFPGALoader", none_scope)

    def test_ambiguous_multiple_mdp_usb_devices_fail_closed(self) -> None:
        two_mdp = {
            "detected": True,
            "devices": [
                {
                    "vendor_id": "0403",
                    "product_id": "6010",
                    "bus": "001",
                    "device": "079",
                    "busdev_num": "001:079",
                    "usb_path": "pci-0000:00:14.0-usb-0:8.1",
                    "ftdi_serial": None,
                    "vendor_string": "FTDI",
                    "model_string": "Dual_RS232-HS",
                    "shared_factory_serial": False,
                },
                {
                    "vendor_id": "0403",
                    "product_id": "6010",
                    "bus": "001",
                    "device": "080",
                    "busdev_num": "001:080",
                    "usb_path": "pci-0000:00:14.0-usb-0:8.2",
                    "ftdi_serial": None,
                    "vendor_string": "FTDI",
                    "model_string": "Dual_RS232-HS",
                    "shared_factory_serial": False,
                },
            ],
            "selector": None,
        }
        dup_path_mdp = {
            "detected": True,
            "devices": [
                dict(two_mdp["devices"][0]),
                {**two_mdp["devices"][1], "usb_path": two_mdp["devices"][0]["usb_path"]},
            ],
            "selector": None,
        }
        prof = get_board_profile("lattice_ice40up5k_mdp")

        # 1. Detector fails closed rather than picking an arbitrary MDP device
        with (
            mock.patch("gateway.hardware.detector.detect_usb", return_value=two_mdp),
            mock.patch("gateway.hardware.detector.detect_jtag", side_effect=AssertionError("must not call detect_jtag")),
            mock.patch("gateway.hardware.detector.find_iceprog_executable", return_value="/mock/iceprog"),
        ):
            scan = scan_hardware(profile=prof)
        self.assertEqual(scan["hardware_status"], "not_ready")
        self.assertFalse(scan["jtag"]["detected"])
        self.assertIn("Ambiguous", scan["jtag"]["error"])

        # 2. Programmer refuses to invoke iceprog when unpinned discovery is ambiguous
        captured = []

        def fail_if_called(cmd, _timeout):
            captured.append(list(cmd))
            raise AssertionError("iceprog must not run on ambiguous USB devices")

        prog = FPGAProgrammer(
            config=self.cfg,
            hardware_scanner=lambda busdev_num=None, ftdi_serial=None, usb_path=None, profile=None: scan,
            command_runner=fail_if_called,
            executable_finder=lambda name: f"/mock/{name}",
        )
        res = prog.program(
            ProgrammingRequest(
                board_id="lattice_ice40up5k_mdp",
                bitstream_path=str(ICE40_BLINK_BIN),
                expected_sha256=hashlib.sha256(ICE40_BLINK_BIN.read_bytes()).hexdigest(),
                job_id="m18-ambig-001",
            )
        )
        self.assertEqual(res["status"], "failed")
        self.assertEqual(res["hardware_test_status"], "not_run")
        self.assertEqual(res["error"]["code"], "ambiguous_usb_device")
        self.assertEqual(captured, [])

        # 3. BoardManager discovery skips missing or duplicate usb_path and refresh_hardware fails closed
        bm_missing = BoardManager(
            config=self.cfg,
            hardware_scanner=lambda busdev_num=None, ftdi_serial=None, usb_path=None, profile=None: scan,
            usb_detector=lambda: {
                "detected": True,
                "devices": [{**two_mdp["devices"][0], "usb_path": None}],
                "selector": None,
            },
        )
        try:
            ids_missing = bm_missing.discover_usb_boards()
            self.assertEqual(
                [bid for bid in ids_missing if bid.startswith("lattice_ice40up5k_mdp")],
                ["lattice_ice40up5k_mdp"],
            )
            self.assertIsNone(bm_missing.inventory["lattice_ice40up5k_mdp"].usb_path)
        finally:
            bm_missing.close()

        bm = BoardManager(
            config=self.cfg,
            hardware_scanner=lambda busdev_num=None, ftdi_serial=None, usb_path=None, profile=None: scan,
            usb_detector=lambda: dup_path_mdp,
        )
        try:
            ids = bm.discover_usb_boards()
            self.assertEqual(
                [bid for bid in ids if bid.startswith("lattice_ice40up5k_mdp")],
                ["lattice_ice40up5k_mdp"],
            )
            self.assertIsNone(bm.inventory["lattice_ice40up5k_mdp"].usb_path)
            st = bm.refresh_hardware("lattice_ice40up5k_mdp")
            self.assertFalse(st["detected"])
            self.assertEqual(st["display_status"], "NOT AVAILABLE")
            self.assertEqual(st["error_state"]["code"], "ambiguous_usb_device")
        finally:
            bm.close()


if __name__ == "__main__":
    unittest.main()
