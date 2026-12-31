"""M24 Phase 1 hardened unit tests: registry, artifact validation, identity guards, transitions, dirty policy."""

from __future__ import annotations

import hashlib
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from typing import Mapping, Optional

from common.baselines import (
    DEFAULT_BASELINE_REGISTRY,
    DEFAULT_DISCONNECT_CLEANUP_GRACE_SECONDS,
    MDP01_PROTECTED_REGION_SHA256,
    BaselineType,
    BaselineValidationError,
    CleanupState,
    CleanupStrategy,
    FlashRange,
    GoldenBaselineSpec,
    PhysicalValidationStatus,
    get_baseline_for_board,
    list_baselines,
    load_baseline_registry,
    validate_baseline_spec,
    verify_baseline_artifact,
)
from gateway.services.cleanup import (
    BaseCleanupAdapter,
    CleanupDispatcher,
    CleanupRequest,
    CleanupResult,
    CleanupStatus,
    CleanupTrigger,
    CleanupVerification,
    can_skip_cleanup,
)
from server.db import ALLOWED_CLEANUP_TRANSITIONS, CentralStore, ServerStoreError

REPO_ROOT = Path(__file__).resolve().parent.parent
BLINK_BIN = REPO_ROOT / "projects" / "ice40up5k_mdp_blink" / "u3_led_blink.bin"
PYNQ_BIT = REPO_ROOT / "projects" / "pynq_blink" / "nexus_blink.bit"
ECP5_BIT = REPO_ROOT / "projects" / "ecp5_versa_blink" / "versa_blink.bit"


class _FakeOkAdapter(BaseCleanupAdapter):
    strategy = CleanupStrategy.LOAD_GOLDEN_IDLE_CRAM
    adapter_name = "fake_cram_ok"

    def __init__(self, *, verified: bool = True) -> None:
        self.verified = verified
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
        return CleanupResult(
            job_id=request.job_id,
            board_id=request.board_id,
            baseline_id=spec.baseline_id,
            cleanup_strategy=spec.cleanup_strategy.value,
            status=CleanupStatus.CLEANED,
            dirty_flag_cleared=True,
            quarantine_required=False,
            adapter=self.adapter_name,
            verification=CleanupVerification(
                verified=self.verified,
                method="mock_verify",
                checks={"exit_zero": True, "verify": self.verified},
            ),
            board_identity={
                "ftdi_serial": str(resolved_device.get("ftdi_serial") or "") or None,
                "usb_path": str(resolved_device.get("usb_path") or "") or None,
                "busdev_num": str(resolved_device.get("busdev_num") or "") or None,
            },
        )


def _insert_remote_job(
    store: CentralStore,
    *,
    job_id: str,
    user_id: str,
    board_id: str,
    job_type: str = "cleanup",
    status: str = "cleaned",
    verified: bool = True,
    cleanup_cycle_id: Optional[str] = None,
) -> None:
    now = "2026-12-31T06:00:00+00:00"
    res = {"verification": {"verified": verified}}
    with store._lock:
        store._conn.execute(
            """
            INSERT INTO remote_jobs
                (job_id, user_id, gateway_id, board_id, reservation_id, filename,
                 bitstream_path, size_bytes, sha256, fpga_part, status,
                 result_json, created_at, updated_at, job_type, cleanup_cycle_id)
            VALUES (?, ?, 'gw-1', ?, 'res-1', 'cleanup', 'n/a', 0, '0', 'xc7z020clg400-1', ?, ?, ?, ?, ?, ?)
            """,
            (job_id, user_id, board_id, status, json.dumps(res), now, now, job_type, cleanup_cycle_id),
        )
        store._conn.commit()


class TestM24Phase1CleanupFoundation(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_default_registry_covers_all_boards_and_starts_disabled(self) -> None:
        reg = load_baseline_registry()
        self.assertEqual(len(reg), len(DEFAULT_BASELINE_REGISTRY))
        self.assertEqual(len(list_baselines(reg)), 7)
        for spec in reg.values():
            validate_baseline_spec(spec)
            self.assertFalse(spec.auto_cleanup_supported)
            self.assertEqual(spec.physical_validation_status, PhysicalValidationStatus.PENDING)

        mdp01 = get_baseline_for_board("lattice_ice40up5k_mdp", "mdp_spi_flash", registry=reg)
        self.assertEqual(mdp01.cleanup_strategy, CleanupStrategy.FLASH_ERASE_RANGE)
        self.assertEqual(mdp01.max_flash_size_bytes, 0x100000)
        self.assertEqual(mdp01.permitted_erase_ranges[0].size_bytes, 131_072)
        self.assertEqual(mdp01.protected_flash_regions[0].expected_sha256, MDP01_PROTECTED_REGION_SHA256)
        self.assertEqual(mdp01.expected_jedec_id, ("0x20", "0x20", "0x14"))

        self.assertEqual(
            get_baseline_for_board("pynq_z2", registry=reg).bitstream_validator,
            "xilinx_7series_bit",
        )
        self.assertEqual(
            get_baseline_for_board("lattice_ecp5_versa_01", registry=reg).bitstream_validator,
            "lattice_ecp5_bit",
        )
        self.assertEqual(
            get_baseline_for_board("vicharak_shrike_lite_01", registry=reg).cleanup_strategy,
            CleanupStrategy.MANUAL_MAINTENANCE,
        )
        self.assertEqual(
            get_baseline_for_board("intel_de10_standard", registry=reg).cleanup_strategy,
            CleanupStrategy.MANUAL_MAINTENANCE,
        )
        self.assertEqual(
            get_baseline_for_board("intel_de10_standard", registry=reg).bitstream_validator,
            "intel_sof_unimplemented",
        )

    def test_mdp01_exact_erase_capacity_and_auto_cleanup_guards(self) -> None:
        base = get_baseline_for_board("lattice_ice40up5k_mdp", "mdp_spi_flash").to_dict()

        bad_off = json.loads(json.dumps(base))
        bad_off["permitted_erase_ranges"][0]["end_exclusive"] = "0x020001"
        with self.assertRaises(BaselineValidationError):
            GoldenBaselineSpec.from_dict(bad_off)

        bad_bulk = json.loads(json.dumps(base))
        bad_bulk["permitted_erase_ranges"][0]["end_exclusive"] = "0x100000"
        with self.assertRaises(BaselineValidationError):
            GoldenBaselineSpec.from_dict(bad_bulk)

        # Generic max_flash_size_bytes enforcement for future Flash specs.
        over_cap = GoldenBaselineSpec(
            baseline_id="future_flash",
            version=1,
            board_family="future_board",
            configuration_profile=None,
            programming_method="spi",
            cleanup_strategy=CleanupStrategy.FLASH_ERASE_RANGE,
            baseline_type=BaselineType.ERASED_USER_SECTORS,
            max_flash_size_bytes=0x100000,
            permitted_erase_ranges=(FlashRange(0x000000, 0x110000, sector_size_kb=64),),
            expected_jedec_id=("0x20", "0x20", "0x14"),
            verification_method="readback",
            cleanup_timeout_seconds=60,
        )
        with self.assertRaises(BaselineValidationError) as ctx_cap:
            validate_baseline_spec(over_cap)
        self.assertEqual(ctx_cap.exception.code, "flash_range_exceeds_capacity")

        bad_auto = json.loads(json.dumps(base))
        bad_auto["auto_cleanup_supported"] = True
        with self.assertRaises(BaselineValidationError) as ctx:
            GoldenBaselineSpec.from_dict(bad_auto)
        self.assertEqual(ctx.exception.code, "unvalidated_auto_cleanup")

        bad_manual = get_baseline_for_board("intel_de10_standard").to_dict()
        bad_manual["auto_cleanup_supported"] = True
        bad_manual["physical_validation_status"] = "passed"
        with self.assertRaises(BaselineValidationError) as ctx_m:
            GoldenBaselineSpec.from_dict(bad_manual)
        self.assertEqual(ctx_m.exception.code, "invalid_auto_cleanup")

    def test_registry_json_loading_and_rejections(self) -> None:
        reg_path = self.tmp / "baselines.json"
        payload = {"schema_version": 1, "baselines": list_baselines()}
        reg_path.write_text(json.dumps(payload), encoding="utf-8")
        loaded = load_baseline_registry(reg_path)
        self.assertEqual(len(loaded), 7)

        payload["schema_version"] = 99
        reg_path.write_text(json.dumps(payload), encoding="utf-8")
        with self.assertRaises(BaselineValidationError) as ctx_v:
            load_baseline_registry(reg_path)
        self.assertEqual(ctx_v.exception.code, "unsupported_schema_version")

        dup_payload = {"schema_version": 1, "baselines": [list_baselines()[0], list_baselines()[0]]}
        reg_path.write_text(json.dumps(dup_payload), encoding="utf-8")
        with self.assertRaises(BaselineValidationError) as ctx_d:
            load_baseline_registry(reg_path)
        self.assertEqual(ctx_d.exception.code, "duplicate_baseline_id")

    def test_verify_baseline_artifact_symlinks_traversal_and_family_validators(self) -> None:
        bl_root = self.tmp / "baselines"
        ice_dir = bl_root / "ice40_mdp"
        pynq_dir = bl_root / "pynq_z2"
        ecp5_dir = bl_root / "ecp5_versa"
        for d in (ice_dir, pynq_dir, ecp5_dir):
            d.mkdir(parents=True)

        ice_raw = BLINK_BIN.read_bytes()
        pynq_raw = PYNQ_BIT.read_bytes()
        ecp5_raw = ECP5_BIT.read_bytes()

        (ice_dir / "u3_idle_v1.bin").write_bytes(ice_raw)
        (pynq_dir / "pynq_z2_idle_v1.bit").write_bytes(pynq_raw)
        (ecp5_dir / "ecp5_versa_idle_v1.bit").write_bytes(ecp5_raw)

        # Valid family-specific artifacts pass.
        for fam, prof, raw_b in (
            ("lattice_ice40up5k_mdp", "mdp_u3_rgb_led", ice_raw),
            ("pynq_z2", None, pynq_raw),
            ("lattice_ecp5_versa_01", None, ecp5_raw),
        ):
            base_spec = get_baseline_for_board(fam, prof)
            spec = GoldenBaselineSpec(**{**base_spec.__dict__, "golden_artifact_sha256": hashlib.sha256(raw_b).hexdigest()})
            res = verify_baseline_artifact(spec, bl_root)
            self.assertTrue(res["verified"])
            self.assertIsNotNone(res["bitstream_format"])

        # Cross-family mismatch fails even when SHA-256 matches!
        wrong_pynq = pynq_dir / "wrong_ecp5.bit"
        wrong_pynq.write_bytes(ecp5_raw)
        pynq_base = get_baseline_for_board("pynq_z2")
        bad_pynq_spec = GoldenBaselineSpec(
            **{
                **pynq_base.__dict__,
                "golden_artifact_path": "pynq_z2/wrong_ecp5.bit",
                "golden_artifact_sha256": hashlib.sha256(ecp5_raw).hexdigest(),
            }
        )
        with self.assertRaises(BaselineValidationError):
            verify_baseline_artifact(bad_pynq_spec, bl_root)

        # Unsupported validator fails closed even when SHA-256 matches.
        de10_file = bl_root / "de10.sof"
        de10_file.write_bytes(b"fake")
        de10_spec = GoldenBaselineSpec(
            baseline_id="de10_test",
            version=1,
            board_family="intel_de10_standard",
            configuration_profile=None,
            programming_method="quartus_pgm",
            cleanup_strategy=CleanupStrategy.LOAD_GOLDEN_IDLE_CRAM,
            baseline_type=BaselineType.GOLDEN_IDLE_BITSTREAM,
            golden_artifact_path="de10.sof",
            golden_artifact_sha256=hashlib.sha256(b"fake").hexdigest(),
            bitstream_validator="intel_sof_unimplemented",
            verification_method="manual",
            cleanup_timeout_seconds=60,
        )
        with self.assertRaises(BaselineValidationError) as ctx_unsup:
            verify_baseline_artifact(de10_spec, bl_root)
        self.assertEqual(ctx_unsup.exception.code, "unsupported_bitstream_validator")

        # Tampered iCE40 CRC with updated SHA-256 fails.
        corrupt = bytearray(ice_raw)
        corrupt[0x0100] ^= 0x05
        (ice_dir / "u3_bad_crc.bin").write_bytes(corrupt)
        ice_base = get_baseline_for_board("lattice_ice40up5k_mdp", "mdp_u3_rgb_led")
        bad_crc_spec = GoldenBaselineSpec(
            **{
                **ice_base.__dict__,
                "golden_artifact_path": "ice40_mdp/u3_bad_crc.bin",
                "golden_artifact_sha256": hashlib.sha256(corrupt).hexdigest(),
            }
        )
        with self.assertRaises(BaselineValidationError) as ctx_crc:
            verify_baseline_artifact(bad_crc_spec, bl_root)
        self.assertEqual(ctx_crc.exception.code, "bitstream_crc_mismatch")

        # Leaf symlink rejected.
        leaf_link = ice_dir / "u3_leaf_link.bin"
        leaf_link.symlink_to(ice_dir / "u3_idle_v1.bin")
        leaf_spec = GoldenBaselineSpec(
            **{**ice_base.__dict__, "golden_artifact_path": "ice40_mdp/u3_leaf_link.bin", "golden_artifact_sha256": hashlib.sha256(ice_raw).hexdigest()}
        )
        with self.assertRaises(BaselineValidationError) as ctx_leaf:
            verify_baseline_artifact(leaf_spec, bl_root)
        self.assertEqual(ctx_leaf.exception.code, "invalid_artifact_path")

        # Intermediate-directory symlink pointing INSIDE baselines_root MUST still be rejected!
        mid_link = bl_root / "alias_dir"
        mid_link.symlink_to(ice_dir)
        mid_spec = GoldenBaselineSpec(
            **{**ice_base.__dict__, "golden_artifact_path": "alias_dir/u3_idle_v1.bin", "golden_artifact_sha256": hashlib.sha256(ice_raw).hexdigest()}
        )
        with self.assertRaises(BaselineValidationError) as ctx_mid:
            verify_baseline_artifact(mid_spec, bl_root)
        self.assertEqual(ctx_mid.exception.code, "invalid_artifact_path")

        # Path traversal rejected.
        trav_spec = GoldenBaselineSpec(
            **{**ice_base.__dict__, "golden_artifact_path": "../baselines/ice40_mdp/u3_idle_v1.bin", "golden_artifact_sha256": hashlib.sha256(ice_raw).hexdigest()}
        )
        with self.assertRaises(BaselineValidationError) as ctx_tr:
            verify_baseline_artifact(trav_spec, bl_root)
        self.assertEqual(ctx_tr.exception.code, "invalid_artifact_path")

    def test_can_skip_cleanup_fail_closed_truth_table(self) -> None:
        self.assertTrue(
            can_skip_cleanup(
                dirty_flag=False,
                last_cleaned_at="2026-12-31T06:00:00+00:00",
                last_cleanup_job_id="clean-1",
                identity_unchanged=True,
                mutating_activity_since_clean=False,
            )
        )
        for kwargs in (
            dict(dirty_flag=True, last_cleaned_at="t", last_cleanup_job_id="j", identity_unchanged=True, mutating_activity_since_clean=False),
            dict(dirty_flag=False, last_cleaned_at=None, last_cleanup_job_id="j", identity_unchanged=True, mutating_activity_since_clean=False),
            dict(dirty_flag=False, last_cleaned_at="t", last_cleanup_job_id=None, identity_unchanged=True, mutating_activity_since_clean=False),
            dict(dirty_flag=False, last_cleaned_at="t", last_cleanup_job_id="j", identity_unchanged=False, mutating_activity_since_clean=False),
            dict(dirty_flag=False, last_cleaned_at="t", last_cleanup_job_id="j", identity_unchanged=True, mutating_activity_since_clean=True),
        ):
            self.assertFalse(can_skip_cleanup(**kwargs))

    def test_dispatcher_usb_identity_matching_and_failure_paths(self) -> None:
        ok_ad = _FakeOkAdapter(verified=True)
        d = CleanupDispatcher(adapters=(ok_ad,))
        pynq = get_baseline_for_board("pynq_z2")
        mdp01 = get_baseline_for_board("lattice_ice40up5k_mdp", "mdp_spi_flash")
        mdp02 = get_baseline_for_board("lattice_ice40up5k_mdp", "mdp_u3_rgb_led")

        # 1. PYNQ-Z2 with NO serial and NO usb_path must FAIL CLOSED even with 1 candidate device!
        r_no_sel = d.dispatch(
            CleanupRequest(board_id="pynq_z2", baseline_id=pynq.baseline_id, trigger=CleanupTrigger.USER_RELEASE),
            pynq,
            candidate_devices=[{"ftdi_serial": "1234-tul", "usb_path": "1-10.3", "busdev_num": "001/030"}],
            allow_unvalidated_for_test=True,
        )
        self.assertEqual(r_no_sel.status, CleanupStatus.QUARANTINED)
        self.assertEqual(r_no_sel.error_code, "missing_usb_selector")
        self.assertEqual(ok_ad.calls, 0)

        # 2. PYNQ-Z2 with explicit usb_path matching single device passes.
        r_path = d.dispatch(
            CleanupRequest(board_id="pynq_z2", baseline_id=pynq.baseline_id, trigger=CleanupTrigger.USER_RELEASE, usb_path="1-10.3"),
            pynq,
            candidate_devices=[{"ftdi_serial": "1234-tul", "usb_path": "1-10.3", "busdev_num": "001/030"}],
            allow_unvalidated_for_test=True,
        )
        self.assertEqual(r_path.status, CleanupStatus.CLEANED)
        self.assertTrue(r_path.dirty_flag_cleared)

        # 3. Both serial AND usb_path supplied pointing to DIFFERENT devices -> usb_identity_conflict!
        r_conflict = d.dispatch(
            CleanupRequest(
                board_id="mdp-02",
                baseline_id=mdp02.baseline_id,
                trigger=CleanupTrigger.USER_RELEASE,
                ftdi_serial="MDP02RGB",
                usb_path="1-8.3",
            ),
            mdp02,
            candidate_devices=[
                {"ftdi_serial": "MDP02RGB", "usb_path": "1-10.1", "busdev_num": "001/020"},
                {"ftdi_serial": "MDP03DSP", "usb_path": "1-8.3", "busdev_num": "001/021"},
            ],
            allow_unvalidated_for_test=True,
        )
        self.assertEqual(r_conflict.status, CleanupStatus.QUARANTINED)
        self.assertEqual(r_conflict.error_code, "usb_identity_conflict")

        # 4. Zero matching devices -> usb_mismatch.
        r_miss = d.dispatch(
            CleanupRequest(board_id="mdp-02", baseline_id=mdp02.baseline_id, trigger=CleanupTrigger.USER_RELEASE, ftdi_serial="MDP02RGB"),
            mdp02,
            candidate_devices=[{"ftdi_serial": "MDP03DSP", "usb_path": "1-8.3", "busdev_num": "001/021"}],
            allow_unvalidated_for_test=True,
        )
        self.assertEqual(r_miss.status, CleanupStatus.QUARANTINED)
        self.assertEqual(r_miss.error_code, "usb_mismatch")

        # 5. Multiple matching devices -> ambiguous_usb_device.
        r_amb = d.dispatch(
            CleanupRequest(board_id="mdp-02", baseline_id=mdp02.baseline_id, trigger=CleanupTrigger.USER_RELEASE, ftdi_serial="MDP02RGB"),
            mdp02,
            candidate_devices=[
                {"ftdi_serial": "MDP02RGB", "usb_path": "1-10.1", "busdev_num": "001/020"},
                {"ftdi_serial": "MDP02RGB", "usb_path": "1-10.2", "busdev_num": "001/025"},
            ],
            allow_unvalidated_for_test=True,
        )
        self.assertEqual(r_amb.status, CleanupStatus.QUARANTINED)
        self.assertEqual(r_amb.error_code, "ambiguous_usb_device")

        # 6. Conflicting busdev_num -> usb_identity_conflict.
        r_bd = d.dispatch(
            CleanupRequest(
                board_id="mdp-02",
                baseline_id=mdp02.baseline_id,
                trigger=CleanupTrigger.USER_RELEASE,
                ftdi_serial="MDP02RGB",
                busdev_num="001/099",
            ),
            mdp02,
            candidate_devices=[{"ftdi_serial": "MDP02RGB", "usb_path": "1-10.1", "busdev_num": "001/020"}],
            allow_unvalidated_for_test=True,
        )
        self.assertEqual(r_bd.status, CleanupStatus.QUARANTINED)
        self.assertEqual(r_bd.error_code, "usb_identity_conflict")

        # 7. Default dispatcher blocks unvalidated MDP-01 and stub adapters never execute.
        d_def = CleanupDispatcher()
        r_dis = d_def.dispatch(
            CleanupRequest(board_id="mdp-01", baseline_id=mdp01.baseline_id, trigger=CleanupTrigger.USER_RELEASE, ftdi_serial="MDP01SPI"),
            mdp01,
            candidate_devices=[{"ftdi_serial": "MDP01SPI", "usb_path": "1-8.1", "busdev_num": "001/025"}],
        )
        self.assertEqual(r_dis.error_code, "auto_cleanup_disabled")
        r_stub = d_def.dispatch(
            CleanupRequest(board_id="mdp-01", baseline_id=mdp01.baseline_id, trigger=CleanupTrigger.USER_RELEASE, ftdi_serial="MDP01SPI"),
            mdp01,
            candidate_devices=[{"ftdi_serial": "MDP01SPI", "usb_path": "1-8.1", "busdev_num": "001/025"}],
            allow_unvalidated_for_test=True,
        )
        self.assertEqual(r_stub.error_code, "cleanup_adapter_not_implemented")

        # 8. Unverified CLEANED rejected by dispatcher.
        d_unv = CleanupDispatcher(adapters=(_FakeOkAdapter(verified=False),))
        r_unv = d_unv.dispatch(
            CleanupRequest(board_id="mdp-02", baseline_id=mdp02.baseline_id, trigger=CleanupTrigger.USER_RELEASE, ftdi_serial="MDP02RGB"),
            mdp02,
            candidate_devices=[{"ftdi_serial": "MDP02RGB", "usb_path": "1-10.1", "busdev_num": "001/020"}],
            allow_unvalidated_for_test=True,
        )
        self.assertEqual(r_unv.status, CleanupStatus.FAILED)
        self.assertEqual(r_unv.error_code, "cleanup_unverified")
        self.assertFalse(r_unv.dirty_flag_cleared)

    def test_db_dirty_state_policy_transitions_and_job_evidence(self) -> None:
        store = CentralStore(self.tmp / "central.db", bitstreams_dir=self.tmp / "bs")
        try:
            s = store.get_platform_settings()
            self.assertEqual(s["disconnect_cleanup_grace_seconds"], DEFAULT_DISCONNECT_CLEANUP_GRACE_SECONDS)
            self.assertFalse(s["enforce_dirty_state"])

            admin = store.create_user("admin_m24", "S3cur3!Passw0rd1", role="admin")
            user = store.create_user("student_m24", "S3cur3!Passw0rd2", role="user")
            store.provision_gateway("gw-1", "Gateway 1")
            store.mark_gateway_online("gw-1")
            store.upsert_board_status(
                "gw-1",
                {
                    "board_id": "pynq_z2",
                    "display_name": "PYNQ-Z2",
                    "fpga_part": "xc7z020clg400-1",
                    "usb_detected": True,
                    "jtag_detected": True,
                    "hardware_detected": True,
                    "detected_fpga_model": "xc7z020",
                    "operational_status": "operational",
                    "last_scan_at": "2026-12-31T06:00:00+00:00",
                },
            )

            # New board defaults to unknown_dirty, dirty_flag=1, and a non-empty cleanup_cycle_id.
            b = store.get_board("pynq_z2")
            self.assertEqual(b["cleanup_state"], "unknown_dirty")
            self.assertTrue(b["dirty_flag"])
            cycle1 = b["cleanup_cycle_id"]
            self.assertTrue(bool(cycle1))

            # With enforce_dirty_state=False (default), legacy runtime behavior stays unchanged.
            self.assertEqual(b["availability"], "available")

            # With enforce_dirty_state=True, dirty unverified board is NOT AVAILABLE and NOT reservable!
            store.update_platform_settings(admin, {"enforce_dirty_state": True})
            b_enf = store.get_board("pynq_z2")
            self.assertEqual(b_enf["availability"], "maintenance")
            self.assertEqual(b_enf["display_status"], "MAINTENANCE")
            with self.assertRaises(ServerStoreError) as ctx_dirty:
                store.reserve_board("pynq_z2", user, ttl_seconds=300)
            self.assertEqual(ctx_dirty.exception.code, "board_maintenance")

            # Direct jump UNKNOWN_DIRTY -> IDLE is rejected.
            self.assertNotIn(CleanupState.IDLE, ALLOWED_CLEANUP_TRANSITIONS[CleanupState.QUARANTINED])
            with self.assertRaises(ServerStoreError) as ctx_bad_tr:
                store.set_board_cleanup_state("pynq_z2", CleanupState.IDLE, verified_clean=True, cleanup_job_id="fake")
            self.assertEqual(ctx_bad_tr.exception.code, "invalid_cleanup_transition")

            # Walk valid transitions: UNKNOWN_DIRTY -> CLEANING -> VERIFYING_CLEAN.
            store.set_board_cleanup_state("pynq_z2", CleanupState.CLEANING)
            store.set_board_cleanup_state("pynq_z2", CleanupState.VERIFYING_CLEAN)

            # Fake cleanup_job_id, wrong job_type, wrong board, missing cycle, or unverified job MUST fail!
            with self.assertRaises(ServerStoreError) as ctx_nf:
                store.set_board_cleanup_state("pynq_z2", CleanupState.IDLE, verified_clean=True, cleanup_job_id="missing")
            self.assertEqual(ctx_nf.exception.code, "cleanup_job_not_found")

            _insert_remote_job(store, job_id="j-prog", user_id=user["user_id"], board_id="pynq_z2", job_type="program", status="cleaned", cleanup_cycle_id=cycle1)
            with self.assertRaises(ServerStoreError) as ctx_jt:
                store.set_board_cleanup_state("pynq_z2", CleanupState.IDLE, verified_clean=True, cleanup_job_id="j-prog")
            self.assertEqual(ctx_jt.exception.code, "cleanup_job_type_mismatch")

            store.upsert_board_status(
                "gw-1",
                {
                    "board_id": "other_board",
                    "display_name": "Other",
                    "fpga_part": "LFE5UM5G-45F",
                    "operational_status": "offline",
                },
            )
            _insert_remote_job(store, job_id="j-other", user_id=user["user_id"], board_id="other_board", job_type="cleanup", status="cleaned", cleanup_cycle_id=cycle1)
            with self.assertRaises(ServerStoreError) as ctx_bd:
                store.set_board_cleanup_state("pynq_z2", CleanupState.IDLE, verified_clean=True, cleanup_job_id="j-other")
            self.assertEqual(ctx_bd.exception.code, "cleanup_job_board_mismatch")

            _insert_remote_job(store, job_id="j-nocyc", user_id=user["user_id"], board_id="pynq_z2", job_type="cleanup", status="cleaned", verified=True, cleanup_cycle_id=None)
            with self.assertRaises(ServerStoreError) as ctx_nc:
                store.set_board_cleanup_state("pynq_z2", CleanupState.IDLE, verified_clean=True, cleanup_job_id="j-nocyc")
            self.assertEqual(ctx_nc.exception.code, "cleanup_job_cycle_mismatch")

            _insert_remote_job(store, job_id="j-unv", user_id=user["user_id"], board_id="pynq_z2", job_type="cleanup", status="cleaned", verified=False, cleanup_cycle_id=cycle1)
            with self.assertRaises(ServerStoreError) as ctx_uv:
                store.set_board_cleanup_state("pynq_z2", CleanupState.IDLE, verified_clean=True, cleanup_job_id="j-unv")
            self.assertEqual(ctx_uv.exception.code, "cleanup_job_not_verified")

            # Valid verified cleanup job bound to cycle1 clears dirty_flag -> AVAILABLE even with enforce_dirty_state=True!
            _insert_remote_job(store, job_id="j-ok", user_id=user["user_id"], board_id="pynq_z2", job_type="cleanup", status="cleaned", verified=True, cleanup_cycle_id=cycle1)
            b_clean = store.set_board_cleanup_state("pynq_z2", CleanupState.IDLE, verified_clean=True, cleanup_job_id="j-ok")
            self.assertFalse(b_clean["dirty_flag"])
            self.assertEqual(b_clean["cleanup_state"], "idle")
            self.assertEqual(b_clean["last_cleanup_job_id"], "j-ok")
            self.assertIsNotNone(b_clean["last_cleaned_at"])
            self.assertEqual(b_clean["availability"], "available")

            # mark_board_dirty restores dirty_flag=1, unknown_dirty, clears prior clean evidence, and rotates cycle ID!
            b_re = store.mark_board_dirty("pynq_z2", reason="pre_program")
            self.assertTrue(b_re["dirty_flag"])
            self.assertEqual(b_re["cleanup_state"], "unknown_dirty")
            self.assertIsNone(b_re["last_cleaned_at"])
            self.assertIsNone(b_re["last_cleanup_job_id"])
            cycle2 = b_re["cleanup_cycle_id"]
            self.assertTrue(bool(cycle2))
            self.assertNotEqual(cycle2, cycle1)
            self.assertNotEqual(b_re["availability"], "available")

            # Reusing earlier cleanup job j-ok (cycle1) in dirty cycle2 MUST be rejected!
            store.set_board_cleanup_state("pynq_z2", CleanupState.CLEANING)
            store.set_board_cleanup_state("pynq_z2", CleanupState.VERIFYING_CLEAN)
            with self.assertRaises(ServerStoreError) as ctx_reuse:
                store.set_board_cleanup_state("pynq_z2", CleanupState.IDLE, verified_clean=True, cleanup_job_id="j-ok")
            self.assertEqual(ctx_reuse.exception.code, "cleanup_job_cycle_mismatch")
            b_still_dirty = store.get_board("pynq_z2")
            self.assertTrue(b_still_dirty["dirty_flag"])
            self.assertEqual(b_still_dirty["cleanup_state"], "verifying_clean")

            # A new cleanup job bound to cycle2 succeeds.
            _insert_remote_job(store, job_id="j-ok-2", user_id=user["user_id"], board_id="pynq_z2", job_type="cleanup", status="cleaned", verified=True, cleanup_cycle_id=cycle2)
            b_clean2 = store.set_board_cleanup_state("pynq_z2", CleanupState.IDLE, verified_clean=True, cleanup_job_id="j-ok-2")
            self.assertFalse(b_clean2["dirty_flag"])
            self.assertEqual(b_clean2["cleanup_state"], "idle")

            # Leaving IDLE directly into CLEANING also rotates cleanup_cycle_id and blocks replay of j-ok-2.
            b_next = store.set_board_cleanup_state("pynq_z2", CleanupState.CLEANING)
            self.assertNotEqual(b_next["cleanup_cycle_id"], cycle2)
            self.assertIsNone(b_next["last_cleaned_at"])
            self.assertIsNone(b_next["last_cleanup_job_id"])
            store.set_board_cleanup_state("pynq_z2", CleanupState.VERIFYING_CLEAN)
            with self.assertRaises(ServerStoreError) as ctx_replay:
                store.set_board_cleanup_state("pynq_z2", CleanupState.IDLE, verified_clean=True, cleanup_job_id="j-ok-2")
            self.assertEqual(ctx_replay.exception.code, "cleanup_job_cycle_mismatch")

            # Failure -> CLEANUP_FAILED cannot jump directly to IDLE!
            b_q = store.set_board_cleanup_state("pynq_z2", CleanupState.CLEANUP_FAILED, error={"code": "err", "message": "boom"})
            self.assertTrue(b_q["maintenance_mode"])
            with self.assertRaises(ServerStoreError) as ctx_q:
                store.set_board_cleanup_state("pynq_z2", CleanupState.IDLE, verified_clean=True, cleanup_job_id="j-ok-2")
            self.assertEqual(ctx_q.exception.code, "invalid_cleanup_transition")

            # Standard user view hides internal cleanup error, job ID, and cycle ID.
            san = store.sanitize_board_for_viewer(b_q, user)
            self.assertNotIn("cleanup_error", san)
            self.assertNotIn("last_cleanup_job_id", san)
            self.assertNotIn("cleanup_cycle_id", san)
        finally:
            store.close()

    def test_db_migration_normalizes_unverified_idle_rows_to_unknown_dirty(self) -> None:
        db_path = self.tmp / "legacy.db"
        store1 = CentralStore(db_path, bitstreams_dir=self.tmp / "bs")
        store1.provision_gateway("gw-1", "Gateway 1")
        store1.upsert_board_status(
            "gw-1",
            {
                "board_id": "pynq_z2",
                "display_name": "PYNQ-Z2",
                "fpga_part": "xc7z020clg400-1",
                "operational_status": "offline",
            },
        )
        store1.close()

        # Simulate pre-hardening row with cleanup_state='idle', dirty_flag=1, no evidence.
        conn = sqlite3.connect(db_path)
        conn.execute("UPDATE boards SET cleanup_state='idle', dirty_flag=1, last_cleanup_job_id=NULL WHERE board_id='pynq_z2'")
        conn.commit()
        conn.close()

        store2 = CentralStore(db_path, bitstreams_dir=self.tmp / "bs")
        try:
            b = store2.get_board("pynq_z2")
            self.assertEqual(b["cleanup_state"], "unknown_dirty")
            self.assertTrue(b["dirty_flag"])
        finally:
            store2.close()

    def test_sanitize_board_without_cleanup_state_fails_closed(self) -> None:
        store = CentralStore(self.tmp / "sanitize.db", bitstreams_dir=self.tmp / "bs")
        try:
            user = store.create_user("viewer_m24", "S3cur3!Passw0rd3", role="user")
            minimal_view = {
                "board_id": "pynq_z2",
                "display_name": "PYNQ-Z2",
                "fpga_part": "xc7z020clg400-1",
                "gateway_status": "online",
                "configured": True,
                "detected": True,
                "maintenance_mode": False,
                "maintenance_note": None,
                "operational_status": "operational",
                "programming_state": "idle",
                "access_modes": ["bitstream"],
                "reservation_state": "free",
                "reservation": None,
                "availability": "available",
                "display_status": "AVAILABLE",
                "status_reason": "ready",
                "updated_at": "2026-12-31T06:00:00+00:00",
                "cleanup_error": {"code": "secret", "message": "internal detail"},
                "last_cleanup_job_id": "job-internal-123",
            }
            san = store.sanitize_board_for_viewer(minimal_view, user)
            self.assertEqual(san["cleanup_state"], "unknown_dirty")
            self.assertNotEqual(san["cleanup_state"], "idle")
            self.assertTrue(san["dirty_flag"])
            self.assertIsNone(san["last_cleaned_at"])
            self.assertNotIn("cleanup_error", san)
            self.assertNotIn("last_cleanup_job_id", san)

            none_view = dict(minimal_view, cleanup_state=None)
            san_none = store.sanitize_board_for_viewer(none_view, user)
            self.assertEqual(san_none["cleanup_state"], "unknown_dirty")
            self.assertTrue(san_none["dirty_flag"])
        finally:
            store.close()

    def test_dispatcher_requires_strict_boolean_true_verification(self) -> None:
        mdp02 = get_baseline_for_board("lattice_ice40up5k_mdp", "mdp_u3_rgb_led")

        class _RawVerAdapter(BaseCleanupAdapter):
            strategy = CleanupStrategy.LOAD_GOLDEN_IDLE_CRAM
            adapter_name = "raw_ver_test"

            def __init__(self, verification: object) -> None:
                self._verification = verification

            def cleanup(
                self,
                request: CleanupRequest,
                spec: GoldenBaselineSpec,
                *,
                resolved_device: Mapping[str, object],
                baselines_root: Optional[Path] = None,
            ) -> CleanupResult:
                return CleanupResult(
                    job_id=request.job_id,
                    board_id=request.board_id,
                    baseline_id=spec.baseline_id,
                    cleanup_strategy=spec.cleanup_strategy.value,
                    status=CleanupStatus.CLEANED,
                    dirty_flag_cleared=True,
                    quarantine_required=False,
                    adapter=self.adapter_name,
                    verification=self._verification,  # type: ignore[arg-type]
                )

        bad_verifications: list[object] = [
            None,
            object(),
            {"verified": True},
            CleanupVerification(verified=False, method="mock"),
            CleanupVerification(verified="true", method="mock"),  # type: ignore[arg-type]
            CleanupVerification(verified="false", method="mock"),  # type: ignore[arg-type]
            CleanupVerification(verified=1, method="mock"),  # type: ignore[arg-type]
            CleanupVerification(verified=0, method="mock"),  # type: ignore[arg-type]
            CleanupVerification(verified=[True], method="mock"),  # type: ignore[arg-type]
        ]
        for bad_ver in bad_verifications:
            with self.subTest(verification=bad_ver):
                disp = CleanupDispatcher(adapters=(_RawVerAdapter(bad_ver),))
                res = disp.dispatch(
                    CleanupRequest(
                        board_id="mdp-02",
                        baseline_id=mdp02.baseline_id,
                        trigger=CleanupTrigger.USER_RELEASE,
                        ftdi_serial="MDP02RGB",
                    ),
                    mdp02,
                    candidate_devices=[{"ftdi_serial": "MDP02RGB", "usb_path": "1-10.1", "busdev_num": "001/020"}],
                    allow_unvalidated_for_test=True,
                )
                self.assertEqual(res.status, CleanupStatus.FAILED)
                self.assertEqual(res.error_code, "cleanup_unverified")
                self.assertFalse(res.dirty_flag_cleared)
                self.assertTrue(res.quarantine_required)

        disp_ok = CleanupDispatcher(adapters=(_RawVerAdapter(CleanupVerification(verified=True, method="mock")),))
        res_ok = disp_ok.dispatch(
            CleanupRequest(
                board_id="mdp-02",
                baseline_id=mdp02.baseline_id,
                trigger=CleanupTrigger.USER_RELEASE,
                ftdi_serial="MDP02RGB",
            ),
            mdp02,
            candidate_devices=[{"ftdi_serial": "MDP02RGB", "usb_path": "1-10.1", "busdev_num": "001/020"}],
            allow_unvalidated_for_test=True,
        )
        self.assertEqual(res_ok.status, CleanupStatus.CLEANED)
        self.assertTrue(res_ok.dirty_flag_cleared)
        self.assertFalse(res_ok.quarantine_required)


if __name__ == "__main__":
    unittest.main()
