"""M25 Phase F offline/mocked tests for Terasic DE10-Standard (4-board Cyclone V SoC)."""

from __future__ import annotations

import hashlib
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from common.baselines import get_baseline_for_board
from common.bitstream import (
    INTEL_SOF_MAGIC,
    BitstreamValidationError,
    validate_bitstream_for_board,
    validate_intel_cyclonev_bitstream,
)
from common.boards import (
    UnsupportedBoardError,
    get_board_profile,
    get_board_profile_any,
    list_all_board_profiles,
)
from gateway.config import GatewayConfig
from gateway.hardware import detector
from gateway.hardware.inventory import BoardInstance
from gateway.services.board_manager import BoardManager
from gateway.services.programmer import (
    BoardBusyError,
    CommandResult,
    FPGAProgrammer,
    IntelQuartusPgmAdapter,
    acquire_board_lock,
    build_quartus_pgm_command,
)


def _make_sof(part: str = "5CSXFC6D6F31C6", payload_len: int = 256) -> bytes:
    return INTEL_SOF_MAGIC + b"\x00\x01" + part.encode("ascii") + b"\x00" + b"\x55" * payload_len


def _make_rbf(byte_val: int = 0xA5, length: int = 2048) -> bytes:
    return bytes([byte_val]) * length


class TestM25DE10StandardSoftwareIntegration(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.jobs_dir = self.tmp / "jobs"
        self.locks_dir = self.tmp / "locks"
        self.jobs_dir.mkdir()
        self.locks_dir.mkdir()
        self.prof = get_board_profile_any("intel_de10_standard")
        self.cfg = GatewayConfig(
            repo_root=self.tmp,
            data_dir=self.tmp,
            jobs_dir=self.jobs_dir,
            locks_dir=self.locks_dir,
            logs_dir=self.tmp / "logs",
            db_path=self.tmp / "gateway.db",
            allowed_bitstream_dirs=(self.jobs_dir,),
        )

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_board_registration_stays_disabled_and_baseline_pending(self) -> None:
        # Live allowlist MUST still reject intel_de10_standard until physical validation passes.
        with self.assertRaises(UnsupportedBoardError):
            get_board_profile("intel_de10_standard")
        all_ids = {p["board_id"] for p in list_all_board_profiles()}
        self.assertIn("intel_de10_standard", all_ids)
        self.assertFalse(self.prof.enabled)
        self.assertEqual(self.prof.fpga_part, "5CSXFC6D6F31C6")
        self.assertEqual(self.prof.jtag_idcode, "0x02D020DD")
        self.assertEqual(self.prof.jtag_index_chain, 2)
        self.assertEqual(self.prof.programmer_kind, "intel_quartus_pgm")
        self.assertEqual(self.prof.transport, "usb_blaster2")
        self.assertIn("0x4ba00477,4,socvhps", self.prof.jtag_misc_devices)
        bl = get_baseline_for_board("intel_de10_standard")
        self.assertIsNotNone(bl)
        self.assertFalse(bl.auto_cleanup_supported)
        self.assertEqual(bl.physical_validation_status.value, "pending")

    def test_bitstream_validation_sof_rbf_and_forbidden_flash_formats(self) -> None:
        sof_bytes = _make_sof()
        sof_p = self.jobs_dir / "blink.sof"
        sof_p.write_bytes(sof_bytes)
        sof_sha = hashlib.sha256(sof_bytes).hexdigest()
        meta = validate_bitstream_for_board(sof_p, (self.jobs_dir,), board_profile=self.prof, expected_sha256=sof_sha)
        self.assertEqual(meta.bitstream_format, "intel_cyclonev_sof")
        self.assertEqual(meta.sha256, sof_sha)

        # Bad magic rejected.
        bad_sof = self.jobs_dir / "bad.sof"
        bad_sof.write_bytes(b"NOPE" + b"\x00" * 128)
        with self.assertRaises(BitstreamValidationError) as ctx_m:
            validate_intel_cyclonev_bitstream(bad_sof, (self.jobs_dir,))
        self.assertEqual(ctx_m.exception.code, "invalid_sof_header")

        # Wrong Cyclone V part rejected.
        wrong_sof = self.jobs_dir / "wrong.sof"
        wrong_sof.write_bytes(_make_sof("5CEBA4F23C7"))
        with self.assertRaises(BitstreamValidationError) as ctx_p:
            validate_intel_cyclonev_bitstream(wrong_sof, (self.jobs_dir,))
        self.assertEqual(ctx_p.exception.code, "part_mismatch")

        # Valid RBF passes; blank RBF rejected.
        rbf_p = self.jobs_dir / "blink.rbf"
        rbf_p.write_bytes(_make_rbf(0xA5))
        rbf_meta = validate_bitstream_for_board(rbf_p, (self.jobs_dir,), board_profile=self.prof)
        self.assertEqual(rbf_meta.bitstream_format, "intel_cyclonev_rbf")
        blank_rbf = self.jobs_dir / "blank.rbf"
        blank_rbf.write_bytes(_make_rbf(0xFF))
        with self.assertRaises(BitstreamValidationError) as ctx_b:
            validate_intel_cyclonev_bitstream(blank_rbf, (self.jobs_dir,))
        self.assertEqual(ctx_b.exception.code, "invalid_rbf_content")

        # Non-volatile Intel flash formats (.pof/.jic/.ekp) strictly refused.
        for ext in (".pof", ".jic", ".ekp"):
            fp = self.jobs_dir / f"flash{ext}"
            fp.write_bytes(b"\x01" * 2048)
            with self.assertRaises(BitstreamValidationError) as ctx_f:
                validate_intel_cyclonev_bitstream(fp, (self.jobs_dir,))
            self.assertEqual(ctx_f.exception.code, "forbidden_flash_format")

    def test_quartus_pgm_command_builder_and_adapter_guards(self) -> None:
        sof_p = str(self.jobs_dir / "design.sof")
        cmd = build_quartus_pgm_command(
            "/opt/intel/quartus_pgm",
            self.prof,
            sof_p,
            cable_selector="DE-SoC [1-8.1]",
            chain_index=2,
        )
        self.assertEqual(cmd, ["/opt/intel/quartus_pgm", "-c", "DE-SoC [1-8.1]", "-o", f"p;{sof_p}@2"])

        # Refuse @1 (SOCVHPS), ambiguous generic cable, injection chars, and non-.sof.
        with self.assertRaises(ValueError):
            build_quartus_pgm_command("/opt/quartus_pgm", self.prof, sof_p, cable_selector="DE-SoC [1-8.1]", chain_index=1)
        for bad_cable in ("", "DE-SoC", "USB-BlasterII", "DE-SoC [1]; id", "bad\ncable"):
            with self.assertRaises(ValueError):
                build_quartus_pgm_command("/opt/quartus_pgm", self.prof, sof_p, cable_selector=bad_cable)
        for bad_file in ("/tmp/a.rbf", "/tmp/a.pof", "/tmp/a.jic", "/tmp/a;id.sof"):
            with self.assertRaises(ValueError):
                build_quartus_pgm_command("/opt/quartus_pgm", self.prof, bad_file, cable_selector="DE-SoC [1-8.1]")

        # Mocked adapter execution verifies timeout / nonzero exit metadata.
        prog = FPGAProgrammer(
            config=self.cfg,
            command_runner=lambda _cmd, _to: CommandResult(0, "Successful", "", False),
            board_inventory={},
        )
        res, meta = IntelQuartusPgmAdapter().execute(
            prog, "/opt/quartus_pgm", self.prof, sof_p,
            cable_selector="DE-SoC [1-8.2]", chain_index=2, timeout=30,
        )
        self.assertEqual(res.returncode, 0)
        self.assertEqual(meta["adapter"], "intel_quartus_pgm")
        self.assertEqual(meta["chain_index"], 2)

        prog_to = FPGAProgrammer(
            config=self.cfg,
            command_runner=lambda _cmd, _to: CommandResult(-1, "", "timeout", True),
            board_inventory={},
        )
        res_to, _ = IntelQuartusPgmAdapter().execute(
            prog_to, "/opt/quartus_pgm", self.prof, sof_p,
            cable_selector="DE-SoC [1-8.2]", chain_index=2, timeout=1,
        )
        self.assertTrue(res_to.timed_out)

    def test_four_board_usb_blaster2_discovery_passive_mode_and_isolation(self) -> None:
        lsusb_out = "\n".join([
            "Bus 001 Device 020: ID 09fb:6810 Altera",
            "Bus 001 Device 021: ID 09fb:6010 Altera USB-Blaster II",
            "Bus 001 Device 022: ID 09fb:6010 Altera USB-Blaster II",
            "Bus 001 Device 023: ID 09fb:6810 Altera",
        ])
        udev_map = {
            "020": {"usb_path": "pci-0000:00:14.0-usb-0:5.1", "ftdi_serial": None, "vendor_string": "Altera", "model_string": "USB-Blaster"},
            "021": {"usb_path": "pci-0000:00:14.0-usb-0:5.2", "ftdi_serial": "DE10-002", "vendor_string": "Altera", "model_string": "USB-Blaster II"},
            "022": {"usb_path": "pci-0000:00:14.0-usb-0:5.3", "ftdi_serial": "DE10-003", "vendor_string": "Altera", "model_string": "USB-Blaster II"},
            "023": {"usb_path": "pci-0000:00:14.0-usb-0:5.4", "ftdi_serial": None, "vendor_string": "Altera", "model_string": "USB-Blaster"},
        }
        with (
            mock.patch.object(detector.shutil, "which", return_value="/usr/bin/lsusb"),
            mock.patch.object(detector, "run_command", return_value={"returncode": 0, "stdout": lsusb_out, "stderr": ""}),
            mock.patch.object(detector, "_read_udev_usb_props", side_effect=lambda _b, d: udev_map[d]),
            mock.patch.object(detector, "detect_jtag", side_effect=AssertionError("Must never invoke openFPGALoader for DE10")),
        ):
            all_usb = detector.detect_usb_blaster2()
            self.assertEqual(len(all_usb["devices"]), 4)
            # Both uninit (6810) and init (6010) match profile, with initialized flag accurate.
            self.assertTrue(all(detector.device_matches_profile(d, self.prof) for d in all_usb["devices"]))
            self.assertEqual(sum(1 for d in all_usb["devices"] if d["blaster_initialized"]), 2)

            # Unscoped passive scan across 4 identical boards MUST fail closed (ambiguous).
            p_amb = detector.scan_hardware(profile=self.prof, passive_only=True)
            self.assertEqual(p_amb["scan_mode"], "passive")
            self.assertIs(p_amb["passive_usb_verified"], False)
            self.assertFalse(p_amb["jtag"]["detected"])

            # Pinned by usb_path isolates board 1 uniquely without active probing.
            p_one = detector.scan_hardware(profile=self.prof, usb_path="pci-0000:00:14.0-usb-0:5.1", passive_only=True)
            self.assertIs(p_one["passive_usb_verified"], True)
            self.assertFalse(p_one["jtag"]["detected"])

            # Active scan stays safely not_ready until physical validation.
            p_act = detector.scan_hardware(profile=self.prof, usb_path="pci-0000:00:14.0-usb-0:5.2", passive_only=False)
            self.assertEqual(p_act["hardware_status"], "not_ready")

    def test_four_board_concurrency_locks_and_recovery_isolation(self) -> None:
        # Four independent BoardInstances acquire separate locks concurrently without blocking each other.
        held = threading.Event()
        release = threading.Event()

        def _hold(bid: str) -> None:
            with acquire_board_lock(bid, self.locks_dir):
                held.set()
                release.wait(timeout=2.0)

        t1 = threading.Thread(target=_hold, args=("de10_standard_01",))
        t1.start()
        self.assertTrue(held.wait(timeout=2.0))
        try:
            # Same board rejects concurrent acquisition.
            with self.assertRaises(BoardBusyError):
                with acquire_board_lock("de10_standard_01", self.locks_dir):
                    pass
            # Distinct sibling boards acquire cleanly.
            for sib in ("de10_standard_02", "de10_standard_03", "de10_standard_04"):
                with acquire_board_lock(sib, self.locks_dir):
                    pass
        finally:
            release.set()
            t1.join(timeout=2.0)

        # BoardManager recovery state is isolated per DE10 slot.
        inv = {
            f"de10_standard_0{i}": BoardInstance(
                f"de10_standard_0{i}", "intel_de10_standard", f"DE10-Standard #{i}",
                self.prof, usb_path=f"pci-0000:00:14.0-usb-0:5.{i}", enabled=False, programming_enabled=False,
            )
            for i in range(1, 5)
        }
        bm = BoardManager(config=self.cfg, board_inventory=inv, auto_discover_usb=False)
        try:
            bm.invalidate_continuity_for_boot("boot-de10-1")
            bm.mark_board_dirty_local("de10_standard_01", cleanup_state="quarantined", mirror_boot_id="boot-de10-1", reason="test")
            snap = bm.get_continuity_snapshot()
            self.assertEqual(snap["de10_standard_01"]["cleanup_state"], "quarantined")
            for i in (2, 3, 4):
                self.assertEqual(snap[f"de10_standard_0{i}"]["cleanup_state"], "unknown_dirty")
        finally:
            bm.close()


if __name__ == "__main__":
    unittest.main()
