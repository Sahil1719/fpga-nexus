"""M25.2 tests: manual_checklists catalog, Workflow A/B governance, dual control & migrations."""

from __future__ import annotations

import dataclasses
import os
import sqlite3
import stat
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict

from common.baselines import (
    DEFAULT_BASELINE_REGISTRY,
    GoldenBaselineSpec,
    PhysicalValidationStatus,
)
from common.manual_checklists import (
    DEFAULT_MANUAL_CHECKLISTS,
    ManualChecklistError,
    list_manual_checklists,
    validate_checklist_reference,
)
from server.db import CentralStore, ServerStoreError


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _enabled_registry() -> Dict[str, GoldenBaselineSpec]:
    return {
        s.baseline_id: dataclasses.replace(
            s,
            auto_cleanup_supported=(s.baseline_id == "pynq_z2_idle"),
            physical_validation_status=(
                PhysicalValidationStatus.PASSED if s.baseline_id == "pynq_z2_idle" else PhysicalValidationStatus.PENDING
            ),
            golden_artifact_sha256=("a" * 64) if s.baseline_id == "pynq_z2_idle" else s.golden_artifact_sha256,
        )
        for s in DEFAULT_BASELINE_REGISTRY
    }


class TestM25ManualGovernance(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.db_path = self.tmp / "central.db"
        self.store = CentralStore(self.db_path, self.tmp / "bs")
        self.op = self.store.create_user("admin_op", "S3cur3!Passw0rd1", role="admin")
        self.appr = self.store.create_user("admin_appr", "S3cur3!Passw0rd1", role="admin")
        self.user = self.store.create_user("std_user", "S3cur3!Passw0rd1", role="user")
        self.store.provision_gateway("gw-1", "GW 1")
        self.store.mark_gateway_online("gw-1", gateway_boot_id="boot-g1")
        self.store.upsert_board_status("gw-1", {
            "board_id": "pynq_z2", "display_name": "PYNQ-Z2", "fpga_part": "xc7z020clg400-1",
            "usb_detected": True, "jtag_detected": True, "hardware_detected": True,
            "detected_fpga_model": "xc7z020", "operational_status": "operational", "last_scan_at": _now_iso(),
        })

    def tearDown(self) -> None:
        self.store.close()
        self._tmp.cleanup()

    def _quarantine(self, bid: str = "pynq_z2") -> None:
        with self.store._lock:
            self.store._quarantine_board_locked(bid, error_code="err", error_message="quarantined test", now_s=_now_iso(), close_reservation=False)
            self.store._conn.commit()

    def test_manual_checklists_catalog_and_validation(self) -> None:
        self.assertGreaterEqual(len(DEFAULT_MANUAL_CHECKLISTS), 7)
        self.assertTrue(list_manual_checklists(board_family="intel_de10_standard"))
        spec = validate_checklist_reference("pynq_z2_manual_cleanup", 1, board_family="pynq_z2")
        self.assertEqual(spec.revision, 1)
        with self.assertRaises(ManualChecklistError) as ctx_f:
            validate_checklist_reference("pynq_z2_manual_cleanup", 1, board_family="intel_de10_standard")
        self.assertEqual(ctx_f.exception.code, "checklist_family_mismatch")
        with self.assertRaises(ManualChecklistError) as ctx_r:
            validate_checklist_reference("pynq_z2_manual_cleanup", 99, board_family="pynq_z2")
        self.assertEqual(ctx_r.exception.code, "checklist_not_found")
        with self.assertRaises(ManualChecklistError) as ctx_b:
            validate_checklist_reference("pynq_z2_manual_cleanup", True, board_family="pynq_z2")  # type: ignore[arg-type]
        self.assertEqual(ctx_b.exception.code, "invalid_checklist_revision")

    def test_idempotent_migration_preserves_records_and_enforces_db_invariants(self) -> None:
        self.store.close()
        # Re-open twice to confirm additive migrations are idempotent and preserve permissions.
        for _ in range(2):
            st = CentralStore(self.db_path, self.tmp / "bs")
            try:
                self.assertEqual(st.get_board("pynq_z2")["board_id"], "pynq_z2")
                # SQLite CHECK constraint independently blocks self-approval even bypassing Python.
                with self.assertRaises(sqlite3.IntegrityError):
                    st._conn.execute(
                        """
                        INSERT INTO manual_cleanup_verifications (
                            verification_id, board_id, cleanup_cycle_id, checklist_id,
                            checklist_revision, operator_id, operator_performed_at,
                            board_identity_ref, evidence_refs_json, evidence_sha256,
                            notes, status, approver_id, approved_at, rejection_reason, created_at
                        ) VALUES ('mcv-chk', 'pynq_z2', 'c1', 'pynq_z2_manual_cleanup', 1, ?, ?, 'id', '["log"]', ?, '', 'approved', ?, ?, NULL, ?)
                        """,
                        (self.op["user_id"], _now_iso(), "a" * 64, self.op["user_id"], _now_iso(), _now_iso()),
                    )
                st._conn.rollback()
                # Foreign key constraint blocks unknown board_id.
                with self.assertRaises(sqlite3.IntegrityError):
                    st._conn.execute(
                        """
                        INSERT INTO manual_quarantine_resolutions (
                            resolution_id, board_id, admin_user_id, previous_cleanup_state,
                            target_cleanup_state, manual_attestation_ref, investigation_notes,
                            cleanup_cycle_id, created_at
                        ) VALUES ('mqr-fk', 'no_such_board', ?, 'quarantined', 'manual_maintenance', 'ref-1', '', 'c1', ?)
                        """,
                        (self.op["user_id"], _now_iso()),
                    )
                st._conn.rollback()
            finally:
                st.close()
        self.assertEqual(stat.S_IMODE(os.lstat(self.db_path).st_mode), 0o600)
        self.store = CentralStore(self.db_path, self.tmp / "bs")

    def test_workflow_a_quarantine_resolution_never_makes_available_or_writes_remote_jobs(self) -> None:
        self._quarantine()
        jobs_before = self.store._conn.execute("SELECT COUNT(*) FROM remote_jobs").fetchone()[0]
        # Reject idle target, non-admin, missing ref.
        with self.assertRaises(ServerStoreError) as ctx_u:
            self.store.resolve_quarantine(self.user, "pynq_z2", target_state="unknown_dirty", manual_attestation_ref="INC-1")
        self.assertEqual(ctx_u.exception.status, 403)
        with self.assertRaises(ServerStoreError) as ctx_idle:
            self.store.resolve_quarantine(self.op, "pynq_z2", target_state="idle", manual_attestation_ref="INC-1")
        self.assertEqual(ctx_idle.exception.code, "invalid_target_state")

        # Valid single-admin resolution -> manual_maintenance, dirty=1, recovery_blocked=1.
        out = self.store.resolve_quarantine(
            self.op, "pynq_z2", target_state="manual_maintenance",
            manual_attestation_ref="INC-2027-001", notes="Inspected power rail",
        )
        b = out["board"]
        self.assertEqual(b["cleanup_state"], "manual_maintenance")
        self.assertTrue(b["dirty_flag"])
        self.assertTrue(b["recovery_blocked"])
        self.assertTrue(b["maintenance_mode"])
        self.assertNotEqual(b["availability"], "available")
        self.assertEqual(self.store._conn.execute("SELECT COUNT(*) FROM remote_jobs").fetchone()[0], jobs_before)
        self.assertEqual(len(self.store.list_manual_quarantine_resolutions(board_id="pynq_z2")), 1)

        # Cannot resolve again once out of quarantine.
        with self.assertRaises(ServerStoreError) as ctx_nq:
            self.store.resolve_quarantine(self.op, "pynq_z2", target_state="unknown_dirty", manual_attestation_ref="INC-2")
        self.assertEqual(ctx_nq.exception.code, "not_quarantined")

    def test_workflow_b_dual_control_approval_rejection_and_stale_cycle_guards(self) -> None:
        self._quarantine()
        # Cannot submit Workflow B while quarantined.
        with self.assertRaises(ServerStoreError) as ctx_q:
            self.store.submit_manual_cleanup_verification(
                self.op, "pynq_z2",
                checklist_id="pynq_z2_manual_cleanup", checklist_revision=1,
                cleanup_cycle_id=str(self.store.get_board("pynq_z2")["cleanup_cycle_id"]),
                board_identity_ref="pci-0000:00:14.0-usb-0:1.1",
                evidence_refs=["log://inc1"], evidence_sha256="b" * 64,
            )
        self.assertEqual(ctx_q.exception.code, "board_quarantined")

        # Move out of quarantine via Workflow A -> unknown_dirty.
        res = self.store.resolve_quarantine(
            self.op, "pynq_z2", target_state="unknown_dirty",
            manual_attestation_ref="INC-2027-002",
        )
        cyc = str(res["board"]["cleanup_cycle_id"])
        jobs_before = self.store._conn.execute("SELECT COUNT(*) FROM remote_jobs").fetchone()[0]

        # Reject invalid sha256 & wrong cycle.
        with self.assertRaises(ServerStoreError):
            self.store.submit_manual_cleanup_verification(
                self.op, "pynq_z2", checklist_id="pynq_z2_manual_cleanup", checklist_revision=1,
                cleanup_cycle_id=cyc, board_identity_ref="pci-0000:00:14.0-usb-0:1.1",
                evidence_refs=["log://inc2"], evidence_sha256="BADSHA",
            )

        # Operator submits verification -> pending_approval.
        sub1 = self.store.submit_manual_cleanup_verification(
            self.op, "pynq_z2", checklist_id="pynq_z2_manual_cleanup", checklist_revision=1,
            cleanup_cycle_id=cyc, board_identity_ref="pci-0000:00:14.0-usb-0:1.1",
            evidence_refs=["log://inc2/check.txt"], evidence_sha256="c" * 64, notes="Cleared OK",
        )
        self.assertEqual(sub1["status"], "pending_approval")

        # Self-approval MUST fail with 403.
        with self.assertRaises(ServerStoreError) as ctx_self:
            self.store.approve_manual_cleanup_verification(self.op, str(sub1["verification_id"]))
        self.assertEqual(ctx_self.exception.status, 403)
        self.assertEqual(ctx_self.exception.code, "self_approval_forbidden")

        # Stale cycle invalidates approval.
        self.store.mark_board_dirty("pynq_z2", reason="new_activity")
        with self.assertRaises(ServerStoreError) as ctx_stale:
            self.store.approve_manual_cleanup_verification(self.appr, str(sub1["verification_id"]))
        self.assertEqual(ctx_stale.exception.code, "stale_verification_cycle")

        # Fresh submission approved by distinct approver -> AVAILABLE with manual_verification provenance.
        cyc2 = str(self.store.get_board("pynq_z2")["cleanup_cycle_id"])
        sub2 = self.store.submit_manual_cleanup_verification(
            self.op, "pynq_z2", checklist_id="pynq_z2_manual_cleanup", checklist_revision=1,
            cleanup_cycle_id=cyc2, board_identity_ref="pci-0000:00:14.0-usb-0:1.1",
            evidence_refs=["log://inc3/check.txt"], evidence_sha256="d" * 64,
        )
        app = self.store.approve_manual_cleanup_verification(self.appr, str(sub2["verification_id"]))
        b_ok = app["board"]
        self.assertEqual(b_ok["cleanup_state"], "idle")
        self.assertFalse(b_ok["dirty_flag"])
        self.assertFalse(b_ok["recovery_blocked"])
        self.assertEqual(b_ok["last_clean_source"], "manual_verification")
        self.assertEqual(b_ok["last_manual_verification_id"], sub2["verification_id"])
        self.assertEqual(b_ok["availability"], "available")
        # Never creates remote_jobs entries.
        self.assertEqual(self.store._conn.execute("SELECT COUNT(*) FROM remote_jobs").fetchone()[0], jobs_before)
        # Standard viewer must not receive internal last_manual_verification_id.
        san = CentralStore.sanitize_board_for_viewer(b_ok, self.user)
        self.assertNotIn("last_manual_verification_id", san)
        self.assertEqual(san["last_clean_source"], "manual_verification")

        # Reject path works and leaves board unchanged.
        self.store.mark_board_dirty("pynq_z2", reason="again")
        cyc3 = str(self.store.get_board("pynq_z2")["cleanup_cycle_id"])
        sub3 = self.store.submit_manual_cleanup_verification(
            self.op, "pynq_z2", checklist_id="pynq_z2_manual_cleanup", checklist_revision=1,
            cleanup_cycle_id=cyc3, board_identity_ref="pci-0000:00:14.0-usb-0:1.1",
            evidence_refs=["log://inc4"], evidence_sha256="e" * 64,
        )
        rej = self.store.approve_manual_cleanup_verification(self.appr, str(sub3["verification_id"]), decision="reject", reason="Photo blurry")
        self.assertEqual(rej["verification"]["status"], "rejected")
        self.assertTrue(rej["board"]["dirty_flag"])

    def test_trigger_admin_cleanup_respects_disabled_baseline_and_quarantine(self) -> None:
        # Default disabled registry rejects automated cleanup.
        with self.assertRaises(ServerStoreError) as ctx_dis:
            self.store.trigger_admin_cleanup(self.op, "pynq_z2", reason="test")
        self.assertEqual(ctx_dis.exception.code, "auto_cleanup_disabled")

        # Test-only enabled registry queues cleanup, while quarantined board stays blocked.
        st2 = CentralStore(self.tmp / "c2.db", self.tmp / "bs2", baseline_registry=_enabled_registry())
        try:
            adm = st2.create_user("adm2", "S3cur3!Passw0rd1", role="admin")
            st2.provision_gateway("gw-1", "GW 1")
            st2.upsert_board_status("gw-1", {
                "board_id": "pynq_z2", "display_name": "PYNQ-Z2", "fpga_part": "xc7z020clg400-1",
                "usb_detected": True, "jtag_detected": True, "hardware_detected": True,
                "detected_fpga_model": "xc7z020", "operational_status": "operational", "last_scan_at": _now_iso(),
            })
            out = st2.trigger_admin_cleanup(adm, "pynq_z2", reason="scheduled")
            self.assertEqual(out["board"]["cleanup_state"], "release_requested")
            self.assertTrue(out["cleanup_job_id"].startswith("cln-"))
            with st2._lock:
                st2._quarantine_board_locked("pynq_z2", error_code="e", error_message="q", now_s=_now_iso(), close_reservation=False)
                st2._conn.commit()
            with self.assertRaises(ServerStoreError) as ctx_q:
                st2.trigger_admin_cleanup(adm, "pynq_z2")
            self.assertEqual(ctx_q.exception.code, "board_quarantined")
        finally:
            st2.close()


if __name__ == "__main__":
    unittest.main()
