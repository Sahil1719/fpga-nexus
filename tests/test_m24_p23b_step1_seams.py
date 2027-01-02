"""M24 P2.3b Step 1 tests: passive-only discovery & before_mutate_callback seams (mocked only)."""

from __future__ import annotations

import dataclasses
import struct
import tempfile
import unittest
from pathlib import Path
from typing import List, Mapping, Optional
from unittest import mock

from common.baselines import (
    DEFAULT_BASELINE_REGISTRY,
    CleanupStrategy,
    GoldenBaselineSpec,
    PhysicalValidationStatus,
)
from common.bitstream import XILINX_BIT_HEADER_PREFIX, XILINX_SYNC_WORD, compute_sha256_bytes
from common.boards import get_board_profile
from gateway.config import GatewayConfig
from gateway.hardware import detector
from gateway.services.cleanup import (
    BaseCleanupAdapter,
    CleanupDispatcher,
    CleanupRequest,
    CleanupResult,
    CleanupStatus,
    CleanupTrigger,
    CleanupVerification,
)
from gateway.services.programmer import (
    NON_FAULT_ERROR_CODES,
    CommandResult,
    FPGAProgrammer,
    JobStatus,
    ProgrammingRequest,
)


def _synthetic_pynq_bit(part: str = "xc7z020clg400-1") -> bytes:
    def tag(key: bytes, val: str) -> bytes:
        raw = val.encode("ascii") + b"\x00"
        return key + struct.pack(">H", len(raw)) + raw

    body = b"\xff" * 32 + b"\x00\x00\x00\xbb\x11\x22\x00\x44" + b"\xff" * 16 + XILINX_SYNC_WORD + b"\x20\x00\x00\x00" * 4
    return (
        XILINX_BIT_HEADER_PREFIX
        + tag(b"a", "step1;Generator=unit-test")
        + tag(b"b", part)
        + tag(b"c", "2026/12/31")
        + tag(b"d", "12:00:00")
        + b"e"
        + struct.pack(">I", len(body))
        + body
    )


def _ready_pynq_scan() -> dict:
    return {
        "application": "FPGA Nexus Gateway Agent",
        "timestamp": "2026-12-31T13:30:00+00:00",
        "gateway_status": "online",
        "usb": {
            "detected": True,
            "devices": [
                {
                    "vendor_id": "0403",
                    "product_id": "6010",
                    "busdev_num": "001:010",
                    "usb_path": "pci-0000:00:14.0-usb-0:1.1",
                    "vendor_string": "Xilinx",
                    "model_string": "TUL",
                    "description": "Bus 001 Device 010: ID 0403:6010 FTDI",
                }
            ],
        },
        "jtag": {
            "detected": True,
            "manufacturer": "Xilinx",
            "family": "zynq",
            "fpga_model": "xc7z020",
            "idcode": "0x03727093",
            "raw_output": "index 1:\n  idcode 0x03727093\n  model xc7z020",
            "error": None,
        },
        "hardware_status": "ready",
    }


def _baseline_spec(baseline_id: str, *, auto_supported: bool = True) -> GoldenBaselineSpec:
    for spec in DEFAULT_BASELINE_REGISTRY:
        if spec.baseline_id == baseline_id:
            return dataclasses.replace(
                spec,
                auto_cleanup_supported=auto_supported,
                physical_validation_status=PhysicalValidationStatus.PASSED if auto_supported else PhysicalValidationStatus.PENDING,
                golden_artifact_sha256=("a" * 64) if auto_supported and not spec.golden_artifact_sha256 else spec.golden_artifact_sha256,
            )
    raise AssertionError(f"Baseline '{baseline_id}' not found")


class _RecordingCramAdapter(BaseCleanupAdapter):
    strategy = CleanupStrategy.LOAD_GOLDEN_IDLE_CRAM
    adapter_name = "recording_cram_adapter"

    def __init__(self, events: List[str]) -> None:
        self.events = events
        self.calls = 0

    def cleanup(
        self,
        request: CleanupRequest,
        spec: GoldenBaselineSpec,
        *,
        resolved_device: Mapping[str, object],
        baselines_root: Optional[Path] = None,
    ) -> CleanupResult:
        self.calls += 1
        self.events.append("adapter_cleanup")
        return CleanupResult(
            job_id=request.job_id,
            board_id=request.board_id,
            baseline_id=spec.baseline_id,
            cleanup_strategy=spec.cleanup_strategy.value,
            status=CleanupStatus.CLEANED,
            dirty_flag_cleared=True,
            quarantine_required=False,
            adapter=self.adapter_name,
            verification=CleanupVerification(verified=True, method="mock_verify"),
            board_identity={
                "ftdi_serial": str(resolved_device.get("ftdi_serial") or "") or None,
                "usb_path": str(resolved_device.get("usb_path") or "") or None,
                "busdev_num": str(resolved_device.get("busdev_num") or "") or None,
            },
        )


class TestPassiveOnlyDiscovery(unittest.TestCase):
    def test_jtag_passive_only_never_calls_detect_jtag_and_allows_path_fallback(self) -> None:
        profile = get_board_profile("pynq_z2")
        usb_only_path = {
            "detected": True,
            "devices": [
                {
                    "vendor_id": "0403",
                    "product_id": "6010",
                    "busdev_num": "001:012",
                    "usb_path": "pci-0000:00:14.0-usb-0:1.2",
                    "ftdi_serial": None,
                    "vendor_string": "Xilinx",
                    "model_string": "TUL",
                }
            ],
        }
        with (
            mock.patch.object(detector, "detect_usb", return_value=usb_only_path),
            mock.patch.object(detector, "detect_jtag", side_effect=AssertionError("detect_jtag must not run in passive_only mode")),
            mock.patch.object(detector, "probe_shrike_micropython", side_effect=AssertionError("mpremote must not run")),
            mock.patch.object(detector, "find_iceprog_executable", side_effect=AssertionError("iceprog lookup must not run")),
        ):
            res = detector.scan_hardware(profile=profile, usb_path="pci-0000:00:14.0-usb-0:1.2", passive_only=True)
        self.assertEqual(res["scan_mode"], "passive")
        self.assertTrue(res["passive_usb_verified"])
        self.assertFalse(res["jtag"]["detected"])
        self.assertEqual(res["hardware_status"], "not_ready")

    def test_jtag_passive_only_accepts_serial_without_usb_path(self) -> None:
        profile = get_board_profile("lattice_ecp5_versa_01")
        usb_only_serial = {
            "detected": True,
            "devices": [
                {
                    "vendor_id": "0403",
                    "product_id": "6010",
                    "busdev_num": "001:014",
                    "usb_path": None,
                    "ftdi_serial": "ECP5TEST01",
                    "vendor_string": "FTDI",
                    "model_string": "Lattice_ECP5_5G_VERSA_Board",
                }
            ],
        }
        with (
            mock.patch.object(detector, "detect_usb", return_value=usb_only_serial),
            mock.patch.object(detector, "detect_jtag", side_effect=AssertionError("detect_jtag must not run in passive_only mode")),
        ):
            res = detector.scan_hardware(profile=profile, ftdi_serial="ECP5TEST01", passive_only=True)
        self.assertEqual(res["scan_mode"], "passive")
        self.assertTrue(res["passive_usb_verified"])
        self.assertFalse(res["jtag"]["detected"])
        self.assertEqual(res["hardware_status"], "not_ready")

    def test_cdc_passive_only_never_calls_mpremote(self) -> None:
        profile = get_board_profile("vicharak_shrike_lite_01")
        cdc_usb = {
            "detected": True,
            "devices": [
                {
                    "vendor_id": profile.usb_vid,
                    "product_id": profile.usb_pid,
                    "busdev_num": "001:015",
                    "usb_path": "pci-0000:00:14.0-usb-0:2.1",
                    "serial_port": "/dev/ttyACM0",
                    "ftdi_serial": "SHRIKE01",
                    "vendor_string": "MicroPython",
                    "model_string": "Board_in_FS_mode",
                    "transport": "usb_cdc",
                }
            ],
        }
        with (
            mock.patch.object(detector, "detect_usb_serial", return_value=cdc_usb),
            mock.patch.object(detector, "probe_shrike_micropython", side_effect=AssertionError("mpremote exec must not run in passive_only mode")),
            mock.patch.object(detector, "detect_jtag", side_effect=AssertionError("detect_jtag must not run")),
        ):
            res = detector.scan_hardware(profile=profile, passive_only=True)
        self.assertEqual(res["scan_mode"], "passive")
        self.assertTrue(res["passive_usb_verified"])
        self.assertFalse(res["jtag"]["detected"])
        self.assertEqual(res["hardware_status"], "not_ready")

    def test_spi_passive_only_never_calls_iceprog_or_jtag(self) -> None:
        profile = get_board_profile("lattice_ice40up5k_mdp")
        spi_usb = {
            "detected": True,
            "devices": [
                {
                    "vendor_id": "0403",
                    "product_id": "6010",
                    "busdev_num": "001:022",
                    "usb_path": "pci-0000:00:14.0-usb-0:8.3",
                    "ftdi_serial": "MDP01SPI",
                    "vendor_string": "FTDI",
                    "model_string": "Dual_RS232-HS",
                }
            ],
        }
        with (
            mock.patch.object(detector, "detect_usb", return_value=spi_usb),
            mock.patch.object(detector, "find_iceprog_executable", side_effect=AssertionError("iceprog lookup must not run in passive_only mode")),
            mock.patch.object(detector, "detect_jtag", side_effect=AssertionError("detect_jtag must not run")),
            mock.patch.object(detector, "run_command", side_effect=AssertionError("no subprocess allowed during mocked passive scan")),
        ):
            res = detector.scan_hardware(profile=profile, ftdi_serial="MDP01SPI", passive_only=True)
        self.assertEqual(res["scan_mode"], "passive")
        self.assertTrue(res["passive_usb_verified"])
        self.assertFalse(res["jtag"]["detected"])
        self.assertEqual(res["hardware_status"], "not_ready")

    def test_passive_only_fails_closed_when_missing_ambiguous_or_no_identity(self) -> None:
        profile = get_board_profile("pynq_z2")
        cases = [
            ("missing_tool", {"detected": False, "error": "lsusb is not installed", "devices": []}),
            ("no_match", {"detected": True, "devices": [{"vendor_id": "0403", "product_id": "6010", "usb_path": "pci-0000:00:14.0-usb-0:9", "vendor_string": "Other", "model_string": "Other"}]}),
            (
                "ambiguous",
                {
                    "detected": True,
                    "devices": [
                        {"vendor_id": "0403", "product_id": "6010", "usb_path": "pci-0000:00:14.0-usb-0:1", "vendor_string": "Xilinx", "model_string": "TUL"},
                        {"vendor_id": "0403", "product_id": "6010", "usb_path": "pci-0000:00:14.0-usb-0:2", "vendor_string": "Xilinx", "model_string": "TUL"},
                    ],
                },
            ),
            (
                "missing_both_selectors",
                {
                    "detected": True,
                    "devices": [
                        {"vendor_id": "0403", "product_id": "6010", "usb_path": None, "ftdi_serial": None, "vendor_string": "Xilinx", "model_string": "TUL"},
                    ],
                },
            ),
        ]
        for label, usb_res in cases:
            with self.subTest(case=label):
                with (
                    mock.patch.object(detector, "detect_usb", return_value=usb_res),
                    mock.patch.object(detector, "detect_jtag", side_effect=AssertionError("detect_jtag must not run")),
                ):
                    res = detector.scan_hardware(profile=profile, passive_only=True)
                self.assertEqual(res["scan_mode"], "passive")
                self.assertFalse(res["passive_usb_verified"])
                self.assertFalse(res["jtag"]["detected"])
                self.assertEqual(res["hardware_status"], "not_ready")
                err_s = str(res["jtag"]["error"] or "")
                self.assertTrue(bool(err_s))
                if label == "ambiguous":
                    self.assertIn("Ambiguous", err_s)
                elif label == "missing_both_selectors":
                    self.assertIn("Missing passive USB identity", err_s)
                elif label == "missing_tool":
                    self.assertIn("lsusb", err_s)

    def test_non_bool_passive_only_fails_closed_as_passive(self) -> None:
        profile = get_board_profile("pynq_z2")
        usb_res = {
            "detected": True,
            "devices": [{"vendor_id": "0403", "product_id": "6010", "ftdi_serial": "SER1", "vendor_string": "Xilinx", "model_string": "TUL"}],
        }
        for bad in ("false", 1, "true", None):
            with self.subTest(passive_only=bad):
                with (
                    mock.patch.object(detector, "detect_usb", return_value=usb_res),
                    mock.patch.object(detector, "detect_jtag", side_effect=AssertionError("must stay passive on non-False passive_only")),
                ):
                    res = detector.scan_hardware(profile=profile, passive_only=bad)  # type: ignore[arg-type]
                self.assertEqual(res["scan_mode"], "passive")

    def test_normal_mode_passive_false_preserves_active_probes(self) -> None:
        pynq = get_board_profile("pynq_z2")
        pynq_usb = {
            "detected": True,
            "devices": [{"vendor_id": "0403", "product_id": "6010", "busdev_num": "001:010", "vendor_string": "Xilinx", "model_string": "TUL"}],
        }
        with (
            mock.patch.object(detector, "detect_usb", return_value=pynq_usb),
            mock.patch.object(detector, "detect_jtag", return_value={"detected": True, "fpga_model": "xc7z020", "idcode": "0x03727093"}) as m_jtag,
        ):
            res = detector.scan_hardware(profile=pynq, passive_only=False)
        m_jtag.assert_called_once()
        self.assertNotIn("scan_mode", res)
        self.assertEqual(res["hardware_status"], "ready")

        shrike = get_board_profile("vicharak_shrike_lite_01")
        cdc_usb = {
            "detected": True,
            "devices": [{"vendor_id": shrike.usb_vid, "product_id": shrike.usb_pid, "serial_port": "/dev/ttyACM0", "vendor_string": "MicroPython", "model_string": "Board_in_FS_mode"}],
        }
        with (
            mock.patch.object(detector, "detect_usb_serial", return_value=cdc_usb),
            mock.patch.object(detector, "probe_shrike_micropython", return_value={"detected": True, "fpga_model": "SLG47910V"}) as m_cdc,
        ):
            res_cdc = detector.scan_hardware(profile=shrike, passive_only=False)
        m_cdc.assert_called_once()
        self.assertEqual(res_cdc["hardware_status"], "ready")

        mdp = get_board_profile("lattice_ice40up5k_mdp")
        spi_usb = {
            "detected": True,
            "devices": [{"vendor_id": "0403", "product_id": "6010", "ftdi_serial": "MDP02RGB", "vendor_string": "FTDI", "model_string": "Dual_RS232-HS"}],
        }
        with (
            mock.patch.object(detector, "detect_usb", return_value=spi_usb),
            mock.patch.object(detector, "find_iceprog_executable", return_value="/usr/bin/iceprog") as m_ice,
        ):
            res_spi = detector.scan_hardware(profile=mdp, ftdi_serial="MDP02RGB", passive_only=False)
        m_ice.assert_called_once()
        self.assertEqual(res_spi["hardware_status"], "ready")


class TestProgrammerBeforeMutateCallback(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.cfg = GatewayConfig.from_data_dir(self.tmp, include_projects_dir=False)
        self.cfg.ensure_dirs()
        self.bit_path = self.cfg.jobs_dir / "valid.bit"
        raw = _synthetic_pynq_bit()
        self.bit_path.write_bytes(raw)
        self.bit_sha = compute_sha256_bytes(raw)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def _make_programmer(self, events: List[str], *, scan_fn=_ready_pynq_scan, exe: Optional[str] = "/usr/bin/openFPGALoader") -> FPGAProgrammer:
        def runner(cmd, timeout):
            events.append("command_runner")
            return CommandResult(returncode=0, stdout="ok", stderr="")

        return FPGAProgrammer(
            config=self.cfg,
            hardware_scanner=scan_fn,
            command_runner=runner,
            executable_finder=lambda _name: exe,
        )

    def test_callback_ordering_and_backward_compatibility(self) -> None:
        events: List[str] = []
        prog = self._make_programmer(events)
        req = ProgrammingRequest(board_id="pynq_z2", bitstream_path=str(self.bit_path), expected_sha256=self.bit_sha, job_id="j-order")
        res = prog.program(
            req,
            status_callback=lambda st, _n: events.append(f"status:{st}"),
            before_mutate_callback=lambda: events.append("before_mutate"),
        )
        self.assertEqual(res["status"], JobStatus.PROGRAMMED.value)
        self.assertEqual(
            events,
            ["status:validating", "before_mutate", "status:programming", "command_runner", "status:programmed"],
        )

        # Without callback (backward compatibility)
        events2: List[str] = []
        prog2 = self._make_programmer(events2)
        res2 = prog2.program(ProgrammingRequest(board_id="pynq_z2", bitstream_path=str(self.bit_path), expected_sha256=self.bit_sha, job_id="j-compat"))
        self.assertEqual(res2["status"], JobStatus.PROGRAMMED.value)
        self.assertEqual(events2, ["command_runner"])

    def test_callback_failure_blocks_subprocess_and_marks_fault(self) -> None:
        self.assertNotIn("dirty_state_persist_failed", NON_FAULT_ERROR_CODES)
        events: List[str] = []
        prog = self._make_programmer(events)

        def boom() -> None:
            events.append("before_mutate_fail")
            raise RuntimeError("sqlite disk full")

        req = ProgrammingRequest(board_id="pynq_z2", bitstream_path=str(self.bit_path), expected_sha256=self.bit_sha, job_id="j-db-fail")
        res = prog.program(
            req,
            status_callback=lambda st, _n: events.append(f"status:{st}"),
            before_mutate_callback=boom,
        )
        self.assertEqual(res["status"], JobStatus.FAILED.value)
        self.assertEqual(res["error"]["code"], "dirty_state_persist_failed")
        self.assertIs(res["fault"], True)
        self.assertIsNone(res["programming"])
        self.assertNotIn("command_runner", events)
        self.assertNotIn("status:programming", events)
        self.assertEqual(events, ["status:validating", "before_mutate_fail", "status:failed"])

    def test_pre_mutation_validation_failures_never_invoke_callback(self) -> None:
        bad_bit = self.cfg.jobs_dir / "bad.bit"
        bad_bit.write_bytes(b"not-a-valid-bitstream")
        cases = [
            ("sha256_mismatch", ProgrammingRequest(board_id="pynq_z2", bitstream_path=str(self.bit_path), expected_sha256="0" * 64, job_id="j-sha"), _ready_pynq_scan, "/usr/bin/openFPGALoader"),
            ("invalid_header", ProgrammingRequest(board_id="pynq_z2", bitstream_path=str(bad_bit), job_id="j-hdr"), _ready_pynq_scan, "/usr/bin/openFPGALoader"),
            ("usb_not_detected", ProgrammingRequest(board_id="pynq_z2", bitstream_path=str(self.bit_path), job_id="j-nousb"), lambda: {"usb": {"detected": False, "devices": []}, "jtag": {"detected": False}}, "/usr/bin/openFPGALoader"),
            ("programmer_not_found", ProgrammingRequest(board_id="pynq_z2", bitstream_path=str(self.bit_path), job_id="j-noexe"), _ready_pynq_scan, None),
        ]
        for label, req, scan_fn, exe in cases:
            with self.subTest(case=label):
                events: List[str] = []
                prog = self._make_programmer(events, scan_fn=scan_fn, exe=exe)
                res = prog.program(
                    req,
                    before_mutate_callback=lambda: events.append("before_mutate"),
                )
                self.assertEqual(res["status"], JobStatus.FAILED.value)
                self.assertEqual(events, [])


class TestCleanupBeforeMutateCallback(unittest.TestCase):
    def _dev(self, serial: str = "SER-OK", path: str = "pci-0000:00:14.0-usb-0:1.1", busdev: str = "001:010") -> dict:
        return {"ftdi_serial": serial, "usb_path": path, "busdev_num": busdev}

    def test_callback_ordering_and_backward_compatibility(self) -> None:
        events: List[str] = []
        adapter = _RecordingCramAdapter(events)
        disp = CleanupDispatcher(adapters=(adapter,))
        spec = _baseline_spec("pynq_z2_idle", auto_supported=True)
        req = CleanupRequest(board_id="pynq_z2", baseline_id="pynq_z2_idle", trigger=CleanupTrigger.USER_RELEASE, usb_path="pci-0000:00:14.0-usb-0:1.1")
        dev = self._dev(serial="", path="pci-0000:00:14.0-usb-0:1.1")
        seen: List[Mapping[str, object]] = []

        res = disp.dispatch(
            req,
            spec,
            candidate_devices=(dev,),
            before_mutate_callback=lambda d: (events.append("before_mutate"), seen.append(d)),
        )
        self.assertEqual(res.status, CleanupStatus.CLEANED)
        self.assertTrue(res.dirty_flag_cleared)
        self.assertFalse(res.quarantine_required)
        self.assertEqual(events, ["before_mutate", "adapter_cleanup"])
        self.assertEqual(seen, [dev])

        # Without callback (backward compatibility)
        events2: List[str] = []
        adapter2 = _RecordingCramAdapter(events2)
        disp2 = CleanupDispatcher(adapters=(adapter2,))
        res2 = disp2.dispatch(req, spec, candidate_devices=(dev,))
        self.assertEqual(res2.status, CleanupStatus.CLEANED)
        self.assertEqual(events2, ["adapter_cleanup"])

    def test_callback_failure_blocks_adapter_and_requires_quarantine(self) -> None:
        events: List[str] = []
        adapter = _RecordingCramAdapter(events)
        disp = CleanupDispatcher(adapters=(adapter,))
        spec = _baseline_spec("pynq_z2_idle", auto_supported=True)
        req = CleanupRequest(board_id="pynq_z2", baseline_id="pynq_z2_idle", trigger=CleanupTrigger.USER_RELEASE, ftdi_serial="SER-OK")
        dev = self._dev(serial="SER-OK", path="pci-0000:00:14.0-usb-0:3.1", busdev="001:021")

        def boom(_dev: Mapping[str, object]) -> None:
            events.append("before_mutate_fail")
            raise RuntimeError("gateway.db locked")

        res = disp.dispatch(req, spec, candidate_devices=(dev,), before_mutate_callback=boom)
        self.assertEqual(res.status, CleanupStatus.FAILED)
        self.assertFalse(res.dirty_flag_cleared)
        self.assertTrue(res.quarantine_required)
        self.assertIsNone(res.verification)
        self.assertEqual(res.error_code, "dirty_state_persist_failed")
        self.assertEqual(res.board_identity["ftdi_serial"], "SER-OK")
        self.assertEqual(res.board_identity["usb_path"], "pci-0000:00:14.0-usb-0:3.1")
        self.assertEqual(res.board_identity["busdev_num"], "001:021")
        self.assertEqual(adapter.calls, 0)
        self.assertEqual(events, ["before_mutate_fail"])

    def test_pre_mutation_failures_never_invoke_callback(self) -> None:
        spec_enabled = _baseline_spec("pynq_z2_idle", auto_supported=True)
        spec_disabled = _baseline_spec("pynq_z2_idle", auto_supported=False)
        cases = [
            ("auto_cleanup_disabled", spec_disabled, CleanupRequest(board_id="pynq_z2", baseline_id="pynq_z2_idle", trigger=CleanupTrigger.USER_RELEASE, ftdi_serial="SER-OK"), (self._dev(),)),
            ("missing_usb_selector", spec_enabled, CleanupRequest(board_id="pynq_z2", baseline_id="pynq_z2_idle", trigger=CleanupTrigger.USER_RELEASE), (self._dev(),)),
            ("usb_mismatch", spec_enabled, CleanupRequest(board_id="pynq_z2", baseline_id="pynq_z2_idle", trigger=CleanupTrigger.USER_RELEASE, ftdi_serial="OTHER"), (self._dev(serial="SER-OK"),)),
            ("usb_identity_conflict", spec_enabled, CleanupRequest(board_id="pynq_z2", baseline_id="pynq_z2_idle", trigger=CleanupTrigger.USER_RELEASE, ftdi_serial="SER-A", usb_path="pci-0000:00:14.0-usb-0:2.2"), (self._dev(serial="SER-A", path="pci-0000:00:14.0-usb-0:1.1"), self._dev(serial="SER-B", path="pci-0000:00:14.0-usb-0:2.2"))),
            ("ambiguous_usb_device", spec_enabled, CleanupRequest(board_id="pynq_z2", baseline_id="pynq_z2_idle", trigger=CleanupTrigger.USER_RELEASE, ftdi_serial="DUP"), (self._dev(serial="DUP", busdev="001:010"), self._dev(serial="DUP", busdev="001:011"))),
        ]
        for label, spec, req, devs in cases:
            with self.subTest(case=label):
                events: List[str] = []
                adapter = _RecordingCramAdapter(events)
                disp = CleanupDispatcher(adapters=(adapter,))
                res = disp.dispatch(req, spec, candidate_devices=devs, before_mutate_callback=lambda _d: events.append("before_mutate"))
                self.assertNotEqual(res.status, CleanupStatus.CLEANED)
                self.assertFalse(res.dirty_flag_cleared)
                self.assertTrue(res.quarantine_required)
                self.assertEqual(adapter.calls, 0)
                self.assertEqual(events, [])


if __name__ == "__main__":
    unittest.main()
