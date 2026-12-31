"""M24 P2.2 mocked lifecycle tests: dirty-state enforcement, release/cleanup, sessions, expiry & legacy migration."""

from __future__ import annotations

import dataclasses
import queue
import sqlite3
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
import json
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional

from common.baselines import (
    DEFAULT_BASELINE_REGISTRY,
    CleanupState,
    GoldenBaselineSpec,
    PhysicalValidationStatus,
    load_baseline_registry,
)
from common.jobs import JobType, build_idempotency_key
from gateway.services.cleanup import (
    BaseCleanupAdapter,
    CleanupDispatcher,
    CleanupRequest,
    CleanupResult,
    CleanupStatus,
    CleanupVerification,
    default_cleanup_adapters,
)
from server.app import NexusServer
from server.db import CentralStore, ServerStoreError


def _mock_registry(*, enabled_ids: Optional[set[str]] = None) -> Dict[str, GoldenBaselineSpec]:
    """Build a test-only baseline registry copy; production DEFAULT_BASELINE_REGISTRY stays disabled."""
    en = enabled_ids or set()
    out: Dict[str, GoldenBaselineSpec] = {}
    for spec in DEFAULT_BASELINE_REGISTRY:
        is_en = spec.baseline_id in en
        out[spec.baseline_id] = dataclasses.replace(
            spec,
            auto_cleanup_supported=is_en,
            physical_validation_status=PhysicalValidationStatus.PASSED if is_en else PhysicalValidationStatus.PENDING,
        )
    return out


class _MockAdapter(BaseCleanupAdapter):
    def __init__(self, spec: GoldenBaselineSpec, *, status: CleanupStatus = CleanupStatus.CLEANED, verified: object = True) -> None:
        self.strategy = spec.cleanup_strategy
        self.adapter_name = f"mock_{spec.baseline_id}"
        self._status = status
        self._verified = verified
        self.calls = 0

    def cleanup(self, request: CleanupRequest, spec: GoldenBaselineSpec, *, resolved_device, baselines_root=None) -> CleanupResult:
        self.calls += 1
        ok = self._status == CleanupStatus.CLEANED and self._verified is True
        return CleanupResult(
            job_id=request.job_id,
            board_id=request.board_id,
            baseline_id=spec.baseline_id,
            cleanup_strategy=spec.cleanup_strategy.value,
            status=self._status,
            dirty_flag_cleared=ok,
            quarantine_required=not ok,
            adapter=self.adapter_name,
            verification=CleanupVerification(verified=self._verified, method="mock_verify", checks={"ok": ok}) if self._status == CleanupStatus.CLEANED else None,  # type: ignore[arg-type]
            board_identity={"usb_path": str(resolved_device.get("usb_path") or "") or None, "ftdi_serial": str(resolved_device.get("ftdi_serial") or "") or None},
        )


def _http_json(url: str, method: str = "GET", body: Optional[dict] = None, token: Optional[str] = None):
    data = json.dumps(body).encode("utf-8") if body is not None else None
    headers = {"Accept": "application/json"}
    if data is not None:
        headers["Content-Type"] = "application/json"
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=5) as resp:
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        return exc.code, json.loads(exc.read().decode("utf-8"))


class TestM24P22CleanupLifecycle(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.reg = _mock_registry(enabled_ids={"pynq_z2_idle", "lattice_ecp5_versa_idle"})
        self.store = CentralStore(
            self.tmp / "central.db",
            bitstreams_dir=self.tmp / "bs",
            baseline_registry=self.reg,
        )
        self.server = NexusServer(("127.0.0.1", 0), self.store, sweep_interval_seconds=60.0)
        self.admin = self.store.create_user("adm_p22", "S3cur3!Passw0rd1", role="admin")
        self.user1 = self.store.create_user("alice_p22", "S3cur3!Passw0rd1", role="user")
        self.user2 = self.store.create_user("bob_p22", "S3cur3!Passw0rd2", role="user")
        self.store.provision_gateway("gw-1", "GW 1")
        self.store.mark_gateway_online(
            "gw-1",
            capabilities={"features": ["fifo_per_board", "job_ack", "idempotency"]},
            gateway_boot_id="boot-p22",
        )
        for bid, part, model in (
            ("pynq_z2", "xc7z020clg400-1", "xc7z020"),
            ("lattice_ecp5_versa_01", "LFE5UM5G-45F", "LFE5UM5G-45"),
        ):
            self.store.upsert_board_status(
                "gw-1",
                {
                    "board_id": bid,
                    "display_name": bid,
                    "fpga_part": part,
                    "usb_detected": True,
                    "jtag_detected": True,
                    "hardware_detected": True,
                    "detected_fpga_model": model,
                    "operational_status": "operational",
                    "last_scan_at": datetime.now(timezone.utc).isoformat(),
                },
            )
        self.outbox: "queue.Queue[Dict[str, object]]" = queue.Queue(maxsize=64)
        with self.server._gw_lock:
            self.server.gateway_outboxes["gw-1"] = self.outbox
            self.server.gateway_boot_ids["gw-1"] = "boot-p22"

    def tearDown(self) -> None:
        self.server.server_close()
        self.store.close()
        self._tmp.cleanup()

    def _seed_verified_clean(self, board_id: str) -> str:
        """Seed a real completed cleanup cycle for ``board_id`` so tests start from a clean board."""
        now = datetime.now(timezone.utc).isoformat()
        nonce = uuid.uuid4().hex[:8]
        cid = f"seed-cyc-{board_id}-{nonce}"
        jid = f"seed-cln-{board_id}-{nonce}"
        with self.store._lock:
            self.store._conn.execute(
                "UPDATE boards SET cleanup_state='idle', dirty_flag=0, cleanup_cycle_id=?, last_cleaned_at=?, last_cleanup_job_id=?, maintenance_mode=0, maintenance_note=NULL, cleanup_error_json=NULL WHERE board_id=?",
                (cid, now, jid, board_id),
            )
            self.store._conn.execute(
                """
                INSERT INTO remote_jobs (
                    job_id, user_id, host_id, gateway_id, board_id, reservation_id,
                    filename, bitstream_path, size_bytes, sha256, fpga_part,
                    status, job_type, cleanup_baseline_id, cleanup_strategy,
                    cleanup_cycle_id, idempotency_key, result_json, created_at, updated_at, finished_at
                ) VALUES (?, ?, NULL, 'gw-1', ?, 'seed-res', 'cleanup', 'n/a', 0, ?, 'p', 'cleaned', 'cleanup', 'b', 'load_golden_idle_cram', ?, ?, ?, ?, ?, ?)
                """,
                (
                    jid,
                    str(self.admin["user_id"]),
                    board_id,
                    "0" * 64,
                    cid,
                    build_idempotency_key(JobType.CLEANUP.value, board_id, cleanup_cycle_id=cid),
                    json.dumps({"status": "cleaned", "verification": {"verified": True}}),
                    now,
                    now,
                    now,
                ),
            )
            self.store._conn.commit()
        return jid

    def _run_cleanup_to_status(
        self,
        cln_job: Dict[str, object],
        *,
        final_status: str = "cleaned",
        verified: object = True,
        cycle_override: Optional[str] = None,
    ) -> bool:
        jid = str(cln_job["job_id"])
        bid = str(cln_job["board_id"])
        ikey = str(cln_job["idempotency_key"])
        cid = cycle_override if cycle_override is not None else str(cln_job["cleanup_cycle_id"])
        self.assertTrue(self.server.dispatch_job_if_connected(cln_job))
        ack = self.store.acknowledge_job_from_gateway(
            "gw-1", jid, idempotency_key=ikey, board_id=bid, cleanup_cycle_id=cid, gateway_boot_id="boot-p22"
        )
        if not ack["accepted"]:
            return False
        if not self.store.update_job_from_gateway(
            "gw-1", jid, status="cleaning", idempotency_key=ikey, board_id=bid, cleanup_cycle_id=cid, expected_job_type="cleanup"
        ):
            return False
        if final_status == "cleaned":
            self.store.update_job_from_gateway(
                "gw-1", jid, status="verifying_clean", idempotency_key=ikey, board_id=bid, cleanup_cycle_id=cid, expected_job_type="cleanup"
            )
            return self.store.update_job_from_gateway(
                "gw-1",
                jid,
                status="cleaned",
                idempotency_key=ikey,
                board_id=bid,
                cleanup_cycle_id=cid,
                expected_job_type="cleanup",
                result={"status": "cleaned", "gateway_boot_id": "boot-p22", "verification": {"verified": verified}, "board_identity": {"usb_path": "pci-0000:00:14.0-usb-0:1.1"}},
            )
        return self.store.update_job_from_gateway(
            "gw-1",
            jid,
            status=final_status,
            idempotency_key=ikey,
            board_id=bid,
            cleanup_cycle_id=cid,
            expected_job_type="cleanup",
            error_code=final_status,
            error_message=f"Cleanup ended with {final_status}",
            result={"status": final_status},
        )

    def _new_prog(self, user: Dict[str, object], jid: str, board_id: str = "pynq_z2", part: str = "xc7z020clg400-1") -> Dict[str, object]:
        return self.store.create_remote_job(
            job_id=jid,
            user=user,
            board_id=board_id,
            filename="d.bit",
            bitstream_path=str(self.tmp / "bs" / f"{jid}.bit"),
            size_bytes=128,
            sha256="a" * 64,
            fpga_part=part,
        )

    def _complete_prog(self, job: Dict[str, object], *, final_status: str = "programmed") -> None:
        jid = str(job["job_id"])
        bid = str(job["board_id"])
        ikey = str(job["idempotency_key"])
        self.assertTrue(self.server.dispatch_job_if_connected(job))
        self.assertTrue(self.store.acknowledge_job_from_gateway("gw-1", jid, idempotency_key=ikey, board_id=bid)["accepted"])
        self.assertTrue(self.store.update_job_from_gateway("gw-1", jid, status="validating", idempotency_key=ikey, board_id=bid, expected_job_type="program"))
        self.assertTrue(self.store.update_job_from_gateway("gw-1", jid, status="programming", idempotency_key=ikey, board_id=bid, expected_job_type="program"))
        self.assertTrue(
            self.store.update_job_from_gateway(
                "gw-1",
                jid,
                status=final_status,
                idempotency_key=ikey,
                board_id=bid,
                expected_job_type="program",
                return_code=0 if final_status == "programmed" else 1,
            )
        )

    def test_production_defaults_remain_disabled(self) -> None:
        self.assertFalse(self.store.get_platform_settings()["enforce_dirty_state"])
        self.assertEqual(self.store.get_platform_settings()["enforce_dirty_state_targets"], [])
        prod_reg = load_baseline_registry()
        self.assertEqual(len(prod_reg), 7)
        for spec in prod_reg.values():
            self.assertFalse(spec.auto_cleanup_supported)
            self.assertEqual(spec.physical_validation_status, PhysicalValidationStatus.PENDING)
        # All 7 mocked adapters run strictly in-memory without touching hardware.
        disp = CleanupDispatcher(default_cleanup_adapters())
        for spec in prod_reg.values():
            mock_ad = _MockAdapter(spec, status=CleanupStatus.CLEANED, verified=True)
            mock_res = mock_ad.cleanup(
                CleanupRequest(board_id=spec.board_family, baseline_id=spec.baseline_id, trigger="user_release", job_id="mj"),  # type: ignore[arg-type]
                spec,
                resolved_device={"usb_path": "pci-0000:00:14.0-usb-0:1.1"},
            )
            self.assertEqual(mock_res.status, CleanupStatus.CLEANED)
            # Production dispatcher MUST refuse disabled baselines (never reports CLEANED!).
            prod_res = disp.dispatch(
                CleanupRequest(board_id=spec.board_family, baseline_id=spec.baseline_id, trigger="user_release", job_id="pj", usb_path="pci-0000:00:14.0-usb-0:1.1"),  # type: ignore[arg-type]
                spec,
                candidate_devices=[{"usb_path": "pci-0000:00:14.0-usb-0:1.1"}],
            )
            self.assertNotEqual(prod_res.status, CleanupStatus.CLEANED)
            self.assertFalse(prod_res.dirty_flag_cleared)

    def test_dirty_board_reservation_rejection_and_progressive_enforcement(self) -> None:
        # Scoped enforcement blocks ONLY pynq_z2, leaving lattice_ecp5_versa_01 unaffected.
        self.store.update_platform_settings(self.admin, {"enforce_dirty_state_targets": ["pynq_z2"]})
        with self.assertRaises(ServerStoreError) as c1:
            self.store.reserve_board("pynq_z2", self.user1)
        self.assertEqual(c1.exception.code, "board_dirty")
        self.assertTrue(self.store.reserve_board("lattice_ecp5_versa_01", self.user1)["reservation"])
        self.store.release_board("lattice_ecp5_versa_01", self.user1)

        # Manual-only (auto_cleanup_supported=False) under global enforcement -> board_maintenance.
        self.store.update_platform_settings(self.admin, {"enforce_dirty_state": True, "enforce_dirty_state_targets": []})
        manual_store = CentralStore(self.tmp / "manual.db", bitstreams_dir=self.tmp / "mbs")
        try:
            adm = manual_store.create_user("adm_m2", "S3cur3!Passw0rd1", role="admin")
            usr = manual_store.create_user("usr_m2", "S3cur3!Passw0rd1", role="user")
            manual_store.provision_gateway("gw-1", "GW 1")
            manual_store.mark_gateway_online("gw-1")
            manual_store.upsert_board_status("gw-1", {"board_id": "pynq_z2", "fpga_part": "xc7z020clg400-1", "usb_detected": True, "jtag_detected": True, "hardware_detected": True, "detected_fpga_model": "xc7z020", "operational_status": "operational", "last_scan_at": datetime.now(timezone.utc).isoformat()})
            manual_store.update_platform_settings(adm, {"enforce_dirty_state": True})
            with self.assertRaises(ServerStoreError) as c_m:
                manual_store.reserve_board("pynq_z2", usr)
            self.assertEqual(c_m.exception.code, "board_maintenance")
        finally:
            manual_store.close()

    def test_concurrent_reservations_and_programming_marks_dirty(self) -> None:
        self._seed_verified_clean("pynq_z2")
        self.store.update_platform_settings(self.admin, {"enforce_dirty_state": True})
        barrier = threading.Barrier(6)
        winners: List[str] = []
        errors: List[str] = []
        lock = threading.Lock()
        users = [self.store.create_user(f"conc_{i}", "S3cur3!Passw0rd1", role="user") for i in range(6)]

        def attempt(u):
            barrier.wait()
            try:
                self.store.reserve_board("pynq_z2", u)
                with lock:
                    winners.append(str(u["username"]))
            except ServerStoreError as exc:
                with lock:
                    errors.append(exc.code)

        threads = [threading.Thread(target=attempt, args=(u,)) for u in users]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=5.0)
        self.assertEqual(len(winners), 1)
        self.assertEqual(len(errors), 5)

        owner = next(u for u in users if u["username"] == winners[0])
        # Validation failure (wrong FPGA part) MUST NOT dirty the clean board.
        with self.assertRaises(ServerStoreError):
            self._new_prog(owner, "bad-part", part="WRONG")
        self.assertFalse(self.store.get_board("pynq_z2")["dirty_flag"])

        # Accepted program job atomically marks dirty BEFORE dispatch, and duplicate job_id fails cleanly.
        j = self._new_prog(owner, "prog-dirty-1")
        b = self.store.get_board("pynq_z2")
        self.assertTrue(b["dirty_flag"])
        self.assertEqual(b["cleanup_state"], CleanupState.UNKNOWN_DIRTY.value)
        with self.assertRaises(ServerStoreError) as c_dup:
            self._new_prog(owner, "prog-dirty-1")
        self.assertEqual(c_dup.exception.code, "duplicate_job_id")

        # Programming success MUST NOT clear dirty_flag!
        self.assertTrue(self.server.dispatch_job_if_connected(j))
        self.store.acknowledge_job_from_gateway("gw-1", "prog-dirty-1", idempotency_key=str(j["idempotency_key"]), board_id="pynq_z2")
        self.store.update_job_from_gateway("gw-1", "prog-dirty-1", status="validating", idempotency_key=str(j["idempotency_key"]), board_id="pynq_z2", expected_job_type="program")
        self.store.update_job_from_gateway("gw-1", "prog-dirty-1", status="programming", idempotency_key=str(j["idempotency_key"]), board_id="pynq_z2", expected_job_type="program")
        self.store.update_job_from_gateway("gw-1", "prog-dirty-1", status="programmed", idempotency_key=str(j["idempotency_key"]), board_id="pynq_z2", expected_job_type="program", return_code=0)
        b_after = self.store.get_board("pynq_z2")
        self.assertTrue(b_after["dirty_flag"])
        self.assertEqual(b_after["cleanup_state"], CleanupState.UNKNOWN_DIRTY.value)

    def test_failed_and_interrupted_programming_stay_dirty(self) -> None:
        self._seed_verified_clean("pynq_z2")
        self.store.update_platform_settings(self.admin, {"enforce_dirty_state": True})
        self.store.reserve_board("pynq_z2", self.user1)
        j = self._new_prog(self.user1, "prog-fail-1")
        self.server.dispatch_job_if_connected(j)
        self.store.interrupt_job("prog-fail-1", error_code="gateway_disconnected", error_message="lost gw")
        self.assertTrue(self.store.get_board("pynq_z2")["dirty_flag"])

    def test_full_release_cleanup_lifecycle_two_consecutive_users_and_idempotency(self) -> None:
        self._seed_verified_clean("pynq_z2")
        self.store.update_platform_settings(self.admin, {"enforce_dirty_state": True})
        self.store.reserve_board("pynq_z2", self.user1)
        j = self._new_prog(self.user1, "u1-prog")
        self.server.dispatch_job_if_connected(j)
        self.store.acknowledge_job_from_gateway("gw-1", "u1-prog", idempotency_key=str(j["idempotency_key"]), board_id="pynq_z2")
        self.store.update_job_from_gateway("gw-1", "u1-prog", status="validating", idempotency_key=str(j["idempotency_key"]), board_id="pynq_z2", expected_job_type="program")
        self.store.update_job_from_gateway("gw-1", "u1-prog", status="programming", idempotency_key=str(j["idempotency_key"]), board_id="pynq_z2", expected_job_type="program")
        self.store.update_job_from_gateway("gw-1", "u1-prog", status="programmed", idempotency_key=str(j["idempotency_key"]), board_id="pynq_z2", expected_job_type="program", return_code=0)

        # Release enters RELEASE_REQUESTED; duplicate release returns the exact same cleanup job.
        r1 = self.store.release_board_with_cleanup("pynq_z2", self.user1)
        r2 = self.store.release_board_with_cleanup("pynq_z2", self.user1)
        self.assertEqual(r1["status_code"], 202)
        self.assertFalse(r1["idempotent"])
        self.assertTrue(r2["idempotent"])
        self.assertEqual(r1["cleanup_job"]["job_id"], r2["cleanup_job"]["job_id"])  # type: ignore[index]

        # Reservation is blocked during RELEASE_REQUESTED, CLEANING, and VERIFYING_CLEAN.
        cln = r1["cleanup_job"]
        with self.assertRaises(ServerStoreError) as c_rel:
            self.store.reserve_board("pynq_z2", self.user2)
        self.assertEqual(c_rel.exception.code, "board_cleaning")

        # Cycle mismatch MUST NOT advance board or clear dirty_flag.
        self.assertFalse(self._run_cleanup_to_status(cln, final_status="cleaned", verified=True, cycle_override="wrong-cycle"))  # type: ignore[arg-type]
        self.assertTrue(self.store.get_board("pynq_z2")["dirty_flag"])

        # Complete valid CLEANING -> VERIFYING_CLEAN -> CLEANED.
        jid = str(cln["job_id"])  # type: ignore[index]
        ikey = str(cln["idempotency_key"])  # type: ignore[index]
        cid = str(cln["cleanup_cycle_id"])  # type: ignore[index]
        self.assertTrue(self.store.acknowledge_job_from_gateway("gw-1", jid, idempotency_key=ikey, board_id="pynq_z2", cleanup_cycle_id=cid, gateway_boot_id="boot-p22")["accepted"])
        self.assertTrue(self.store.update_job_from_gateway("gw-1", jid, status="cleaning", idempotency_key=ikey, board_id="pynq_z2", cleanup_cycle_id=cid, expected_job_type="cleanup"))
        with self.assertRaises(ServerStoreError) as c_cln:
            self.store.reserve_board("pynq_z2", self.user2)
        self.assertEqual(c_cln.exception.code, "board_cleaning")
        self.assertTrue(self.store.update_job_from_gateway("gw-1", jid, status="verifying_clean", idempotency_key=ikey, board_id="pynq_z2", cleanup_cycle_id=cid, expected_job_type="cleanup"))
        with self.assertRaises(ServerStoreError) as c_ver:
            self.store.reserve_board("pynq_z2", self.user2)
        self.assertEqual(c_ver.exception.code, "board_cleaning")
        self.assertTrue(
            self.store.update_job_from_gateway(
                "gw-1", jid, status="cleaned", idempotency_key=ikey, board_id="pynq_z2", cleanup_cycle_id=cid,
                expected_job_type="cleanup", result={"status": "cleaned", "gateway_boot_id": "boot-p22", "verification": {"verified": True}, "board_identity": {"usb_path": "pci-0000:00:14.0-usb-0:1.1"}},
            )
        )
        # Duplicate cleanup result is strictly idempotent.
        self.assertFalse(
            self.store.update_job_from_gateway(
                "gw-1", jid, status="cleaned", idempotency_key=ikey, board_id="pynq_z2", cleanup_cycle_id=cid,
                expected_job_type="cleanup", result={"status": "cleaned", "gateway_boot_id": "boot-p22", "verification": {"verified": True}, "board_identity": {"usb_path": "pci-0000:00:14.0-usb-0:1.1"}},
            )
        )

        # Now user2 can cleanly reserve the verified-clean board!
        b2 = self.store.reserve_board("pynq_z2", self.user2)
        self.assertEqual(b2["reservation"]["user_id"], self.user2["user_id"])
        self.assertFalse(b2["dirty_flag"])

    def test_failed_unsupported_disconnect_and_timeout_quarantine(self) -> None:
        self.store.update_platform_settings(self.admin, {"enforce_dirty_state": True})

        # 1. Active queued program job blocks explicit release (409 board_busy); after completion, failed cleanup -> QUARANTINED.
        self._seed_verified_clean("pynq_z2")
        self.store.reserve_board("pynq_z2", self.user1)
        pf1 = self._new_prog(self.user1, "pf-1")
        with self.assertRaises(ServerStoreError) as c_busy:
            self.store.release_board_with_cleanup("pynq_z2", self.user1)
        self.assertEqual(c_busy.exception.code, "board_busy")
        self._complete_prog(pf1)
        cln1 = self.store.release_board_with_cleanup("pynq_z2", self.user1)["cleanup_job"]
        self.assertTrue(self._run_cleanup_to_status(cln1, final_status="failed"))  # type: ignore[arg-type]
        self.assertEqual(self.store.get_board("pynq_z2")["display_status"], "QUARANTINED")
        with self.assertRaises(ServerStoreError) as cq:
            self.store.reserve_board("pynq_z2", self.user2)
        self.assertEqual(cq.exception.code, "board_quarantined")

        # 2. Unsupported adapter (not_supported) -> QUARANTINED (never treated as clean!).
        self._seed_verified_clean("pynq_z2")
        self.store.reserve_board("pynq_z2", self.user1)
        self._complete_prog(self._new_prog(self.user1, "pns-1"))
        cln2 = self.store.release_board_with_cleanup("pynq_z2", self.user1)["cleanup_job"]
        self.assertTrue(self._run_cleanup_to_status(cln2, final_status="not_supported"))  # type: ignore[arg-type]
        self.assertTrue(self.store.get_board("pynq_z2")["dirty_flag"])
        self.assertEqual(self.store.get_board("pynq_z2")["display_status"], "QUARANTINED")

        # 3. Gateway disconnect during cleanup -> QUARANTINED.
        self._seed_verified_clean("pynq_z2")
        self.store.reserve_board("pynq_z2", self.user1)
        self._complete_prog(self._new_prog(self.user1, "pdc-1"))
        cln3 = self.store.release_board_with_cleanup("pynq_z2", self.user1)["cleanup_job"]
        self.server.dispatch_job_if_connected(cln3)  # type: ignore[arg-type]
        self.store.mark_gateway_offline("gw-1")
        self.assertEqual(self.store.get_board("pynq_z2")["display_status"], "QUARANTINED")

        # 4. Mocked cleanup timeout (30s) -> QUARANTINED.
        self.store.mark_gateway_online("gw-1", gateway_boot_id="boot-p22")
        self.store.upsert_board_status("gw-1", {"board_id": "pynq_z2", "fpga_part": "xc7z020clg400-1", "usb_detected": True, "jtag_detected": True, "hardware_detected": True, "detected_fpga_model": "xc7z020", "operational_status": "operational", "last_scan_at": datetime.now(timezone.utc).isoformat()})
        self._seed_verified_clean("pynq_z2")
        self.store.reserve_board("pynq_z2", self.user1)
        self._complete_prog(self._new_prog(self.user1, "ptmo-1"))
        cln4 = self.store.release_board_with_cleanup("pynq_z2", self.user1)["cleanup_job"]
        self.server.dispatch_job_if_connected(cln4)  # type: ignore[arg-type]
        self.store.acknowledge_job_from_gateway("gw-1", str(cln4["job_id"]), idempotency_key=str(cln4["idempotency_key"]), board_id="pynq_z2", cleanup_cycle_id=str(cln4["cleanup_cycle_id"]))  # type: ignore[index]
        tmo = self.store.expire_mock_cleanup_timeouts(now_dt=datetime.now(timezone.utc) + timedelta(seconds=31))
        self.assertEqual(tmo, [str(cln4["job_id"])])  # type: ignore[index]
        self.assertEqual(self.store.get_board("pynq_z2")["display_status"], "QUARANTINED")

    def test_sessions_logout_logout_all_legacy_null_grace_expiry_and_admin_cancel(self) -> None:
        self.store.update_platform_settings(self.admin, {"enforce_dirty_state": True, "max_concurrent_reservations_per_user": 3})
        self._seed_verified_clean("pynq_z2")
        self._seed_verified_clean("lattice_ecp5_versa_01")

        s1 = self.store.login("alice_p22", "S3cur3!Passw0rd1")
        s2 = self.store.login("alice_p22", "S3cur3!Passw0rd1")

        # s1 reserves pynq_z2 (bound to s1), s2 reserves lattice (bound to s2).
        self.store.reserve_board("pynq_z2", self.user1, session_id=str(s1["session_id"]))
        self._new_prog(self.user1, "s1-prog")
        self.store.reserve_board("lattice_ecp5_versa_01", self.user1, session_id=str(s2["session_id"]))
        self._new_prog(self.user1, "s2-prog", board_id="lattice_ecp5_versa_01", part="LFE5UM5G-45F")

        # Explicit single-session logout(s1) releases ONLY pynq_z2; s2's reservation stays active!
        out1 = self.store.logout(str(s1["token"]))
        self.assertEqual(out1["releasing_boards"], ["pynq_z2"])
        self.assertIn("lattice_ecp5_versa_01", out1["untouched_other_session_boards"])
        self.assertEqual(self.store.get_board("pynq_z2")["availability"], "cleaning")
        self.assertEqual(self.store.get_board("lattice_ecp5_versa_01")["availability"], "reserved")
        # Repeated logout is idempotent.
        self.assertEqual(self.store.logout(str(s1["token"]))["releasing_boards"], [])

        # Complete pynq cleanup, then insert a legacy owner_session_id=NULL reservation on pynq_z2.
        self.assertEqual(len(self.store.drain_pending_cleanup_jobs()), 1)
        self._run_cleanup_to_status(out1["cleanup_jobs"][0], final_status="cleaned")
        self.store.reserve_board("pynq_z2", self.user1, session_id=None)
        self._new_prog(self.user1, "leg-prog")

        # Disconnect grace (300s): MUST skip legacy NULL row, MUST trigger stale s2!
        self.assertEqual(self.store.expire_disconnected_reservations(now_dt=datetime.now(timezone.utc) + timedelta(seconds=100)), [])
        trig = self.store.expire_disconnected_reservations(now_dt=datetime.now(timezone.utc) + timedelta(seconds=301))
        self.assertEqual(len(trig), 1)
        self.assertEqual(self.store.get_board("lattice_ecp5_versa_01")["availability"], "cleaning")
        self.assertEqual(self.store.get_board("pynq_z2")["availability"], "reserved")  # legacy NULL untouched!

        # Single-session logout of a new s3 MUST leave legacy NULL reservation untouched!
        s3 = self.store.login("alice_p22", "S3cur3!Passw0rd1")
        out3 = self.store.logout(str(s3["token"]))
        self.assertEqual(out3["releasing_boards"], [])
        self.assertIn("pynq_z2", out3["untouched_other_session_boards"])

        # Global logout_all releases legacy NULL row via verified user_id!
        g_out = self.store.logout_all(str(self.user1["user_id"]))
        self.assertIn("pynq_z2", g_out["releasing_boards"])
        self.assertEqual(self.store.get_board("pynq_z2")["availability"], "cleaning")

        # Clean up & verify expiry never makes dirty board AVAILABLE directly.
        pending = self.store.drain_pending_cleanup_jobs()
        self.assertEqual(len(pending), 2)
        for cj in pending:
            self._run_cleanup_to_status(cj, final_status="cleaned")
        self.store.reserve_board("pynq_z2", self.user2, ttl_seconds=60)
        self._new_prog(self.user2, "exp-prog")
        self.store.expire_reservations(now_dt=datetime.now(timezone.utc) + timedelta(seconds=61))
        self.assertEqual(self.store.get_board("pynq_z2")["availability"], "cleaning")
        for cj in self.store.drain_pending_cleanup_jobs():
            self._run_cleanup_to_status(cj, final_status="cleaned")

        # Admin cancellation blocks active queued job (409 board_busy), then follows the same safe cleanup lifecycle.
        self.store.reserve_board("pynq_z2", self.user2, ttl_seconds=600)
        adm_p = self._new_prog(self.user2, "adm-c-prog")
        rid = str(self.store.get_board("pynq_z2")["reservation"]["reservation_id"])
        with self.assertRaises(ServerStoreError) as c_adm_busy:
            self.store.admin_cancel_reservation(self.admin, rid)
        self.assertEqual(c_adm_busy.exception.code, "board_busy")
        self._complete_prog(adm_p)
        ares = self.store.admin_cancel_reservation(self.admin, rid)
        self.assertTrue(ares["cleanup_required"])
        self.assertEqual(self.store.get_board("pynq_z2")["availability"], "cleaning")

    def test_explicit_release_and_logout_with_active_or_queued_program_jobs_and_strict_verify(self) -> None:
        self.store.update_platform_settings(self.admin, {"enforce_dirty_state": True, "max_concurrent_reservations_per_user": 3})
        self._seed_verified_clean("pynq_z2")
        self._seed_verified_clean("lattice_ecp5_versa_01")

        # 1. Queued unsent program job: explicit logout cancels immediately and starts cleanup.
        s1 = self.store.login("alice_p22", "S3cur3!Passw0rd1")
        self.store.reserve_board("pynq_z2", self.user1, session_id=str(s1["session_id"]))
        self._new_prog(self.user1, "q-cancel-1")
        with self.assertRaises(ServerStoreError) as c_owner:
            self.store.release_board_with_cleanup("pynq_z2", self.user2)
        self.assertEqual(c_owner.exception.code, "not_reservation_owner")
        out_q = self.store.logout(str(s1["token"]))
        self.assertEqual(out_q["releasing_boards"], ["pynq_z2"])
        self.assertEqual(self.store.get_remote_job("q-cancel-1", viewer=self.admin)["status"], "cancelled")
        self.assertEqual(len(out_q["cleanup_jobs"]), 1)
        self.assertEqual(self.store.get_board("pynq_z2")["availability"], "cleaning")

        # Strict Boolean check: verified="true" (non-bool) fails cleanup and quarantines!
        cln_q = out_q["cleanup_jobs"][0]
        self.store.drain_pending_cleanup_jobs()
        self.assertTrue(self._run_cleanup_to_status(cln_q, final_status="cleaned", verified="true"))
        self.assertEqual(self.store.get_remote_job(str(cln_q["job_id"]), viewer=self.admin)["status"], "failed")
        self.assertTrue(self.store.get_board("pynq_z2")["dirty_flag"])
        self.assertEqual(self.store.get_board("pynq_z2")["display_status"], "QUARANTINED")

        # 2. Active programming job: logout MUST NOT run cleanup concurrently; waits for terminal result!
        s2 = self.store.login("alice_p22", "S3cur3!Passw0rd1")
        self.store.reserve_board("lattice_ecp5_versa_01", self.user1, session_id=str(s2["session_id"]))
        p_act = self._new_prog(self.user1, "act-run-1", board_id="lattice_ecp5_versa_01", part="LFE5UM5G-45F")
        self.assertTrue(self.server.dispatch_job_if_connected(p_act))
        self.assertTrue(self.store.acknowledge_job_from_gateway("gw-1", "act-run-1", idempotency_key=str(p_act["idempotency_key"]), board_id="lattice_ecp5_versa_01")["accepted"])
        self.assertTrue(self.store.update_job_from_gateway("gw-1", "act-run-1", status="validating", idempotency_key=str(p_act["idempotency_key"]), board_id="lattice_ecp5_versa_01", expected_job_type="program"))
        self.assertTrue(self.store.update_job_from_gateway("gw-1", "act-run-1", status="programming", idempotency_key=str(p_act["idempotency_key"]), board_id="lattice_ecp5_versa_01", expected_job_type="program"))

        with self.assertRaises(ServerStoreError) as c_act_rel:
            self.store.release_board_with_cleanup("lattice_ecp5_versa_01", self.user1)
        self.assertEqual(c_act_rel.exception.code, "board_busy")

        out_act = self.store.logout(str(s2["token"]))
        self.assertEqual(out_act["releasing_boards"], ["lattice_ecp5_versa_01"])
        self.assertEqual(out_act["cleanup_jobs"], [])
        self.assertEqual(self.store.drain_pending_program_cancels(), [])  # Do NOT abort mid-programming!
        self.assertEqual(self.store.drain_pending_cleanup_jobs(), [])
        self.assertEqual(self.store.get_board("lattice_ecp5_versa_01")["availability"], "busy")
        self.assertEqual(self.store.get_board("lattice_ecp5_versa_01")["display_status"], "PROGRAMMING")

        # Repeated logout_all and expire_reservations while waiting are idempotent.
        self.assertEqual(self.store.logout_all(str(self.user1["user_id"]))["releasing_boards"], [])
        self.assertEqual(self.store.expire_reservations(now_dt=datetime.now(timezone.utc) + timedelta(hours=2)), [])

        # Completing the active programming job triggers exactly one post-program cleanup job.
        self.assertTrue(
            self.store.update_job_from_gateway(
                "gw-1", "act-run-1", status="programmed", idempotency_key=str(p_act["idempotency_key"]),
                board_id="lattice_ecp5_versa_01", expected_job_type="program", return_code=0,
            )
        )
        post_clns = self.store.drain_pending_cleanup_jobs()
        self.assertEqual(len(post_clns), 1)
        self.assertEqual(post_clns[0]["board_id"], "lattice_ecp5_versa_01")
        self.assertTrue(self._run_cleanup_to_status(post_clns[0], final_status="cleaned", verified=True))
        self.assertFalse(self.store.get_board("lattice_ecp5_versa_01")["dirty_flag"])

    def test_h1_gateway_disconnect_with_pending_deferred_cleanup(self) -> None:
        self.store.update_platform_settings(self.admin, {"enforce_dirty_state": True})
        self._seed_verified_clean("pynq_z2")
        s1 = self.store.login("alice_p22", "S3cur3!Passw0rd1")
        self.store.reserve_board("pynq_z2", self.user1, session_id=str(s1["session_id"]))
        pj = self._new_prog(self.user1, "h1-prog")
        self.assertTrue(self.server.dispatch_job_if_connected(pj))
        self.assertTrue(self.store.acknowledge_job_from_gateway("gw-1", "h1-prog", idempotency_key=str(pj["idempotency_key"]), board_id="pynq_z2")["accepted"])
        self.assertTrue(self.store.update_job_from_gateway("gw-1", "h1-prog", status="validating", idempotency_key=str(pj["idempotency_key"]), board_id="pynq_z2", expected_job_type="program"))
        self.assertTrue(self.store.update_job_from_gateway("gw-1", "h1-prog", status="programming", idempotency_key=str(pj["idempotency_key"]), board_id="pynq_z2", expected_job_type="program"))

        self.store.logout(str(s1["token"]))
        # L4: active deferred programming shows PROGRAMMING (not CLEANING).
        b_mid = self.store.get_board("pynq_z2")
        self.assertEqual(b_mid["display_status"], "PROGRAMMING")
        self.assertEqual(b_mid["availability"], "busy")

        # Gateway disconnects mid-programming -> job interrupted, cleanup fails closed, board QUARANTINED, reservation closed.
        self.store.mark_gateway_offline("gw-1")
        self.assertEqual(self.store.get_remote_job("h1-prog", viewer=self.admin)["status"], "interrupted")
        b_after = self.store.get_board("pynq_z2")
        self.assertEqual(b_after["display_status"], "QUARANTINED")
        self.assertIsNone(b_after["reservation"])
        self.assertTrue(b_after["dirty_flag"])

    def test_h2_dispatched_program_cancel_triggers_deferred_cleanup_and_http_dispatch(self) -> None:
        self.store.update_platform_settings(self.admin, {"enforce_dirty_state": True})
        self._seed_verified_clean("pynq_z2")
        t = threading.Thread(target=self.server.serve_forever, daemon=True)
        t.start()
        try:
            base = f"http://127.0.0.1:{self.server.server_address[1]}"
            _, adm_login = _http_json(f"{base}/api/v1/auth/login", "POST", {"username": "adm_p22", "password": "S3cur3!Passw0rd1"})
            _, u_login = _http_json(f"{base}/api/v1/auth/login", "POST", {"username": "alice_p22", "password": "S3cur3!Passw0rd1"})
            self.store.reserve_board("pynq_z2", self.user1, session_id=str(u_login["session_id"]))
            pj = self._new_prog(self.user1, "h2-prog")
            self.assertTrue(self.server.dispatch_job_if_connected(pj))

            # User logs out while job is dispatched -> WAITING FOR JOB (pending_cleanup_after_job=1).
            self.store.logout(str(u_login["token"]))
            self.assertEqual(self.store.get_board("pynq_z2")["display_status"], "WAITING FOR JOB")
            self.assertEqual(self.store.drain_pending_cleanup_jobs(), [])
            self.assertEqual(len(self.store.drain_pending_program_cancels()), 1)

            # Admin cancels the dispatched job via HTTP -> triggers & dispatches deferred cleanup immediately!
            st_c, body_c = _http_json(f"{base}/api/v1/jobs/h2-prog/cancel", "POST", {"reason": "admin_abort"}, token=adm_login["token"])
            self.assertEqual(st_c, 200)
            self.assertEqual(body_c["job"]["status"], "cancelled")
            self.assertEqual(self.store.get_board("pynq_z2")["display_status"], "CLEANING")
            self.assertEqual(self.store.drain_pending_cleanup_jobs(), [])  # Already dispatched by HTTP handler!
            cln_row = self.store._conn.execute(
                "SELECT * FROM remote_jobs WHERE board_id = 'pynq_z2' AND job_type = 'cleanup' ORDER BY rowid DESC LIMIT 1"
            ).fetchone()
            self.assertIsNotNone(cln_row)
            self.assertEqual(cln_row["status"], "dispatched")
        finally:
            self.server.shutdown()
            t.join(timeout=2.0)

    def test_h3_sqlite_fault_injection_rollback_and_no_phantom_pending_queues(self) -> None:
        self.store.update_platform_settings(self.admin, {"enforce_dirty_state": True, "max_concurrent_reservations_per_user": 3})
        self._seed_verified_clean("pynq_z2")
        self._seed_verified_clean("lattice_ecp5_versa_01")

        # 1. Non-IntegrityError fault (OperationalError via UDF) on UPDATE boards inside create_remote_job() must roll back INSERT.
        def _boom() -> int:
            raise RuntimeError("injected_operational_error")

        self.store.reserve_board("pynq_z2", self.user1)
        with self.store._lock:
            self.store._conn.create_function("boom", 0, _boom)
            self.store._conn.execute(
                """
                CREATE TRIGGER fail_board_dirty_update BEFORE UPDATE ON boards
                WHEN NEW.board_id = 'pynq_z2' AND NEW.dirty_flag = 1
                BEGIN
                    SELECT boom();
                END;
                """
            )
            self.store._conn.commit()
        with self.assertRaises(sqlite3.OperationalError):
            self._new_prog(self.user1, "h3-rollback-job")
        # Unrelated write/commit must NOT persist the rolled-back job!
        self.store.audit("system", "test", "post_fault_commit", "ok")
        self.assertIsNone(self.store._conn.execute("SELECT 1 FROM remote_jobs WHERE job_id = 'h3-rollback-job'").fetchone())
        self.assertFalse(self.store.get_board("pynq_z2")["dirty_flag"])
        with self.store._lock:
            self.store._conn.execute("DROP TRIGGER fail_board_dirty_update")
            self.store._conn.commit()

        # 2. Fault on 2nd board cleanup INSERT inside logout_all() rolls back everything and emits zero pending entries.
        s1 = self.store.login("alice_p22", "S3cur3!Passw0rd1")
        self.store.release_board("pynq_z2", self.user1)
        self.store.reserve_board("pynq_z2", self.user1, session_id=str(s1["session_id"]))
        self.store.reserve_board("lattice_ecp5_versa_01", self.user1, session_id=str(s1["session_id"]))
        self._complete_prog(self._new_prog(self.user1, "h3-p1"))
        self._complete_prog(self._new_prog(self.user1, "h3-p2", board_id="lattice_ecp5_versa_01", part="LFE5UM5G-45F"))
        with self.store._lock:
            self.store._conn.execute(
                """
                CREATE TRIGGER fail_second_cleanup_insert BEFORE INSERT ON remote_jobs
                WHEN NEW.job_type = 'cleanup' AND NEW.board_id = 'lattice_ecp5_versa_01'
                BEGIN
                    SELECT boom();
                END;
                """
            )
            self.store._conn.commit()
        with self.assertRaises(sqlite3.OperationalError):
            self.store.logout_all(str(self.user1["user_id"]))
        self.assertEqual(self.store.drain_pending_cleanup_jobs(), [])
        self.assertEqual(self.store.drain_pending_program_cancels(), [])
        self.assertEqual(self.store._conn.execute("SELECT COUNT(*) FROM remote_jobs WHERE job_type = 'cleanup' AND status = 'queued'").fetchone()[0], 0)
        self.assertEqual(self.store._conn.execute("SELECT COUNT(*) FROM reservations WHERE status = 'active'").fetchone()[0], 2)
        self.assertEqual(self.store._conn.execute("SELECT revoked FROM sessions WHERE session_id = ?", (str(s1["session_id"]),)).fetchone()[0], 0)

        # 3. Same fault inside expire_reservations() leaves reservations active and pending queues empty.
        with self.assertRaises(sqlite3.OperationalError):
            self.store.expire_reservations(now_dt=datetime.now(timezone.utc) + timedelta(hours=2))
        self.assertEqual(self.store.drain_pending_cleanup_jobs(), [])
        self.assertEqual(self.store._conn.execute("SELECT COUNT(*) FROM reservations WHERE status = 'active'").fetchone()[0], 2)

    def test_n1_expire_stale_gateways_rollback_and_clean_connection(self) -> None:
        self.store.update_platform_settings(self.admin, {"enforce_dirty_state": True})
        self._seed_verified_clean("pynq_z2")
        self.store.reserve_board("pynq_z2", self.user1)
        old_hb = (datetime.now(timezone.utc) - timedelta(seconds=600)).isoformat()

        def _boom() -> int:
            raise RuntimeError("injected_stale_gw_board_update_err")

        with self.store._lock:
            self.store._conn.execute("UPDATE gateways SET last_heartbeat_at = ? WHERE gateway_id = 'gw-1'", (old_hb,))
            self.store._conn.create_function("boom_n1", 0, _boom)
            self.store._conn.execute(
                """
                CREATE TRIGGER fail_stale_gw_board_offline BEFORE UPDATE ON boards
                WHEN NEW.board_id = 'pynq_z2' AND NEW.operational_status = 'offline'
                BEGIN
                    SELECT boom_n1();
                END;
                """
            )
            self.store._conn.commit()
        with self.assertRaises(sqlite3.OperationalError):
            self.store.expire_stale_gateways()
        # Shared connection must NOT remain inside an uncommitted transaction, and partial updates must roll back.
        self.assertFalse(self.store._conn.in_transaction)
        self.assertEqual(self.store.drain_pending_cleanup_jobs(), [])
        self.assertEqual(self.store.drain_pending_program_cancels(), [])
        self.assertEqual(
            self.store._conn.execute("SELECT status FROM gateways WHERE gateway_id = 'gw-1'").fetchone()[0],
            "online",
        )
        # Subsequent unrelated DB write behaves normally and does NOT commit stale offline state.
        self.store.audit("system", "n1-test", "post_rollback_check", "ok")
        self.assertEqual(
            self.store._conn.execute("SELECT status FROM gateways WHERE gateway_id = 'gw-1'").fetchone()[0],
            "online",
        )
        self.assertEqual(
            self.store._conn.execute("SELECT operational_status FROM boards WHERE board_id = 'pynq_z2'").fetchone()[0],
            "operational",
        )

    def test_m4_queued_cleanup_offline_and_timeout_quarantine(self) -> None:
        self.store.update_platform_settings(self.admin, {"enforce_dirty_state": True})

        # 1. Gateway goes offline while cleanup job is still 'queued' -> immediate quarantine.
        self._seed_verified_clean("pynq_z2")
        self.store.reserve_board("pynq_z2", self.user1)
        self._complete_prog(self._new_prog(self.user1, "m4-p1"))
        cln1 = self.store.release_board_with_cleanup("pynq_z2", self.user1)["cleanup_job"]
        self.assertEqual(cln1["status"], "queued")  # type: ignore[index]
        self.store.mark_gateway_offline("gw-1")
        self.assertEqual(self.store.get_remote_job(str(cln1["job_id"]), viewer=self.admin)["status"], "interrupted")  # type: ignore[index]
        self.assertEqual(self.store.get_board("pynq_z2")["display_status"], "QUARANTINED")

        # 2. Queued cleanup never dispatched & gateway never marked offline -> times out at 30s (not 5s!).
        self.store.mark_gateway_online("gw-1", gateway_boot_id="boot-p22")
        self.store.upsert_board_status("gw-1", {"board_id": "pynq_z2", "fpga_part": "xc7z020clg400-1", "usb_detected": True, "jtag_detected": True, "hardware_detected": True, "detected_fpga_model": "xc7z020", "operational_status": "operational", "last_scan_at": datetime.now(timezone.utc).isoformat()})
        self._seed_verified_clean("pynq_z2")
        self.store.reserve_board("pynq_z2", self.user1)
        self._complete_prog(self._new_prog(self.user1, "m4-p2"))
        cln2 = self.store.release_board_with_cleanup("pynq_z2", self.user1)["cleanup_job"]
        self.assertEqual(self.store.expire_mock_cleanup_timeouts(now_dt=datetime.now(timezone.utc) + timedelta(seconds=5)), [])
        self.assertEqual(self.store.expire_mock_cleanup_timeouts(now_dt=datetime.now(timezone.utc) + timedelta(seconds=31)), [str(cln2["job_id"])])  # type: ignore[index]
        self.assertEqual(self.store.get_board("pynq_z2")["display_status"], "QUARANTINED")

    def test_m3_l1_l2_l3_maintenance_lock_and_stale_cycle_rejection(self) -> None:
        self.store.update_platform_settings(self.admin, {"enforce_dirty_state": True})

        # M3: equal timestamp mutation (program.created_at == last_cleaned_at) must NOT skip cleanup!
        self._seed_verified_clean("pynq_z2")
        lca = self.store.get_board("pynq_z2")["last_cleaned_at"]
        with self.store._lock:
            self.store._conn.execute(
                """
                INSERT INTO remote_jobs (
                    job_id, user_id, host_id, gateway_id, board_id, reservation_id,
                    filename, bitstream_path, size_bytes, sha256, fpga_part,
                    status, job_type, idempotency_key, created_at, updated_at
                ) VALUES ('m3-eq-ts', ?, NULL, 'gw-1', 'pynq_z2', 'r', 'd.bit', 'n/a', 1, ?, 'xc7z020clg400-1', 'programmed', 'program', 'program:pynq_z2:m3-eq-ts', ?, ?)
                """,
                (str(self.user1["user_id"]), "a" * 64, lca, lca),
            )
            self.store._conn.commit()
            brow = self.store._conn.execute("SELECT * FROM boards WHERE board_id = 'pynq_z2'").fetchone()
            self.assertFalse(self.store._can_skip_cleanup_locked(brow))
            # Missing last_cleanup_job_id record also fails closed.
            self.store._conn.execute("UPDATE boards SET last_cleanup_job_id = 'nonexistent-cln' WHERE board_id = 'pynq_z2'")
            self.store._conn.commit()
            brow2 = self.store._conn.execute("SELECT * FROM boards WHERE board_id = 'pynq_z2'").fetchone()
            self.assertFalse(self.store._can_skip_cleanup_locked(brow2))

        # L1: non-admin viewer must not receive raw maintenance_note on QUARANTINED boards.
        with self.store._lock:
            self.store._quarantine_board_locked(
                "pynq_z2",
                error_code="identity_mismatch",
                error_message="USB pci-0000:00:14.0-usb-0:8.1 serial BAD leaked",
                now_s=datetime.now(timezone.utc).isoformat(),
                close_reservation=False,
            )
            self.store._conn.commit()
        admin_b = self.store.get_board("pynq_z2")
        user_b = self.store.sanitize_board_for_viewer(admin_b, self.user1)
        self.assertIn("pci-0000", str(admin_b["maintenance_note"]))
        self.assertIsNone(user_b["maintenance_note"])
        self.assertNotIn("pci-0000", str(user_b["status_reason"]))

        # L2: suspended account auth failure must NOT refresh sessions.last_seen_at.
        susp = self.store.create_user("susp_p22", "S3cur3!Passw0rd1", role="user")
        s_susp = self.store.login("susp_p22", "S3cur3!Passw0rd1")
        old_ts = (datetime.now(timezone.utc) - timedelta(seconds=120)).isoformat()
        with self.store._lock:
            self.store._conn.execute("UPDATE sessions SET last_seen_at = ? WHERE session_id = ?", (old_ts, str(s_susp["session_id"])))
            self.store._conn.execute("UPDATE users SET status = 'suspended' WHERE user_id = ?", (str(susp["user_id"]),))
            self.store._conn.commit()
        with self.assertRaises(ServerStoreError) as c_s:
            self.store.authenticate_session_with_id(str(s_susp["token"]))
        self.assertEqual(c_s.exception.code, "account_suspended")
        self.assertEqual(
            self.store._conn.execute("SELECT last_seen_at FROM sessions WHERE session_id = ?", (str(s_susp["session_id"]),)).fetchone()[0],
            old_ts,
        )

        # Maintenance lock preservation (F2): CLEANED MUST be rejected while explicit admin maintenance hold is active.
        self._seed_verified_clean("lattice_ecp5_versa_01")
        self.store.reserve_board("lattice_ecp5_versa_01", self.user1)
        self._complete_prog(self._new_prog(self.user1, "mlock-p", board_id="lattice_ecp5_versa_01", part="LFE5UM5G-45F"))
        cln_m = self.store.release_board_with_cleanup("lattice_ecp5_versa_01", self.user1)["cleanup_job"]
        self.store.set_board_maintenance(self.admin, "lattice_ecp5_versa_01", enabled=True, note="Admin hold")
        self.assertFalse(self._run_cleanup_to_status(cln_m, final_status="cleaned", verified=True))  # type: ignore[arg-type]
        bm = self.store.get_board("lattice_ecp5_versa_01")
        self.assertTrue(bm["maintenance_mode"])
        self.assertTrue(bm["dirty_flag"])
        self.assertEqual(bm["maintenance_note"], "Admin hold")
        self.assertEqual(bm["display_status"], "MAINTENANCE")
        self.assertEqual(self.store.get_remote_job(str(cln_m["job_id"]), viewer=self.admin)["error_code"], "cleanup_board_locked")  # type: ignore[index]

        # L3 + F10 stale cycle rejection: rotated cleanup_cycle_id rejects CLEANED (returns False, status='failed') and logs audit event.
        self.store.set_board_maintenance(self.admin, "lattice_ecp5_versa_01", enabled=False)
        bm_after = self.store.get_board("lattice_ecp5_versa_01")
        self.assertTrue(bm_after["dirty_flag"])
        self.assertTrue(bm_after["recovery_blocked"])
        self.assertEqual(bm_after["cleanup_state"], "unknown_dirty")
        with self.store._lock:
            self.store._conn.execute("UPDATE reservations SET status='released' WHERE board_id='lattice_ecp5_versa_01' AND status='releasing'")
            self.store._conn.execute("UPDATE boards SET recovery_blocked=0, recovery_reason=NULL WHERE board_id='lattice_ecp5_versa_01'")
            self.store._conn.commit()
        self._seed_verified_clean("lattice_ecp5_versa_01")
        self.store.reserve_board("lattice_ecp5_versa_01", self.user1)
        self._complete_prog(self._new_prog(self.user1, "stcyc-p", board_id="lattice_ecp5_versa_01", part="LFE5UM5G-45F"))
        cln_old = self.store.release_board_with_cleanup("lattice_ecp5_versa_01", self.user1)["cleanup_job"]
        self.assertTrue(self.server.dispatch_job_if_connected(cln_old))  # type: ignore[arg-type]
        jid_old = str(cln_old["job_id"])  # type: ignore[index]
        ikey_old = str(cln_old["idempotency_key"])  # type: ignore[index]
        cid_old = str(cln_old["cleanup_cycle_id"])  # type: ignore[index]
        self.assertTrue(self.store.acknowledge_job_from_gateway("gw-1", jid_old, idempotency_key=ikey_old, board_id="lattice_ecp5_versa_01", cleanup_cycle_id=cid_old, gateway_boot_id="boot-p22")["accepted"])
        self.assertTrue(self.store.update_job_from_gateway("gw-1", jid_old, status="cleaning", idempotency_key=ikey_old, board_id="lattice_ecp5_versa_01", cleanup_cycle_id=cid_old, expected_job_type="cleanup"))
        self.assertTrue(self.store.update_job_from_gateway("gw-1", jid_old, status="verifying_clean", idempotency_key=ikey_old, board_id="lattice_ecp5_versa_01", cleanup_cycle_id=cid_old, expected_job_type="cleanup"))
        self.store.mark_board_dirty("lattice_ecp5_versa_01", reason="rotated_cycle")
        self.assertFalse(
            self.store.update_job_from_gateway(
                "gw-1", jid_old, status="cleaned", idempotency_key=ikey_old, board_id="lattice_ecp5_versa_01",
                cleanup_cycle_id=cid_old, expected_job_type="cleanup", result={"status": "cleaned", "gateway_boot_id": "boot-p22", "verification": {"verified": True}, "board_identity": {"usb_path": "pci-0000:00:14.0-usb-0:1.1"}},
            )
        )
        self.assertTrue(self.store.get_board("lattice_ecp5_versa_01")["dirty_flag"])
        self.assertEqual(self.store.get_remote_job(jid_old, viewer=self.admin)["status"], "failed")
        self.assertEqual(self.store.get_remote_job(jid_old, viewer=self.admin)["error_code"], "cleanup_cycle_mismatch")
        aud = self.store._conn.execute(
            "SELECT action FROM audit_log WHERE action = 'cleanup_cycle_mismatch_ignored' AND resource_id = ?",
            (jid_old,),
        ).fetchone()
        self.assertIsNotNone(aud)

    def test_http_api_release_202_and_logout_all_and_heartbeat(self) -> None:
        self.store.update_platform_settings(self.admin, {"enforce_dirty_state": True})
        self._seed_verified_clean("pynq_z2")
        t = threading.Thread(target=self.server.serve_forever, daemon=True)
        t.start()
        try:
            base = f"http://127.0.0.1:{self.server.server_address[1]}"
            st, login = _http_json(f"{base}/api/v1/auth/login", "POST", {"username": "alice_p22", "password": "S3cur3!Passw0rd1"})
            self.assertEqual(st, 200)
            tok = login["token"]
            st_hb, hb = _http_json(f"{base}/api/v1/auth/heartbeat", "POST", {}, token=tok)
            self.assertEqual(st_hb, 200)
            self.assertEqual(hb["grace_seconds"], 300)
            st_r, _ = _http_json(f"{base}/api/v1/boards/pynq_z2/reserve", "POST", {"ttl_seconds": 600}, token=tok)
            self.assertEqual(st_r, 200)
            hp = self._new_prog(self.user1, "http-prog")
            st_busy, busy = _http_json(f"{base}/api/v1/boards/pynq_z2/release", "POST", {}, token=tok)
            self.assertEqual(st_busy, 409)
            self.assertEqual(busy["error"]["code"], "board_busy")
            self._complete_prog(hp)
            st_rel, rel = _http_json(f"{base}/api/v1/boards/pynq_z2/release", "POST", {}, token=tok)
            self.assertEqual(st_rel, 202)
            self.assertTrue(rel["cleanup_required"])
            self.assertEqual(rel["board"]["availability"], "cleaning")
            st_la, la = _http_json(f"{base}/api/v1/auth/logout-all", "POST", {}, token=tok)
            self.assertEqual(st_la, 200)
            self.assertEqual(la["status"], "logged_out_all")
        finally:
            self.server.shutdown()
            t.join(timeout=2.0)

    def test_legacy_migration_preserves_null_owner_session_id(self) -> None:
        legacy_db = self.tmp / "legacy_p22.db"
        conn = sqlite3.connect(legacy_db)
        conn.executescript(
            """
            CREATE TABLE users (user_id TEXT PRIMARY KEY, username TEXT UNIQUE, password_hash TEXT, role TEXT, created_at TEXT);
            CREATE TABLE sessions (token_hash TEXT PRIMARY KEY, user_id TEXT, created_at TEXT, expires_at TEXT, revoked INTEGER DEFAULT 0);
            CREATE TABLE hosts (host_id TEXT PRIMARY KEY, user_id TEXT, hostname TEXT, os_info TEXT, toolchain_info TEXT, created_at TEXT, last_seen_at TEXT);
            CREATE TABLE gateways (gateway_id TEXT PRIMARY KEY, token_hash TEXT, name TEXT, status TEXT, capabilities_json TEXT, last_heartbeat_at TEXT, connected_at TEXT, updated_at TEXT);
            CREATE TABLE boards (board_id TEXT PRIMARY KEY, gateway_id TEXT, display_name TEXT, fpga_part TEXT, usb_detected INTEGER DEFAULT 0, jtag_detected INTEGER DEFAULT 0, hardware_detected INTEGER DEFAULT 0, operational_status TEXT DEFAULT 'offline', programming_state TEXT DEFAULT 'idle', error_json TEXT, last_scan_at TEXT, updated_at TEXT);
            CREATE TABLE reservations (reservation_id TEXT PRIMARY KEY, board_id TEXT, user_id TEXT, status TEXT, created_at TEXT, expires_at TEXT, released_at TEXT);
            CREATE TABLE remote_jobs (job_id TEXT PRIMARY KEY, user_id TEXT, host_id TEXT, gateway_id TEXT, board_id TEXT, reservation_id TEXT, filename TEXT, bitstream_path TEXT, size_bytes INTEGER, sha256 TEXT, fpga_part TEXT, status TEXT, hardware_test_status TEXT DEFAULT 'not_run', return_code INTEGER, error_code TEXT, error_message TEXT, result_json TEXT, created_at TEXT, updated_at TEXT, finished_at TEXT);
            INSERT INTO users VALUES ('u1','alice','h','user','2026-01-01T00:00:00+00:00');
            INSERT INTO sessions VALUES ('th1','u1','2026-01-01T00:00:00+00:00','2030-01-01T00:00:00+00:00',0);
            INSERT INTO gateways VALUES ('gw-1','t','GW','offline',NULL,NULL,NULL,'2026-01-01T00:00:00+00:00');
            INSERT INTO boards VALUES ('pynq_z2','gw-1','PYNQ','xc7z020clg400-1',0,0,0,'offline','idle',NULL,NULL,'2026-01-01T00:00:00+00:00');
            INSERT INTO reservations VALUES ('r-leg','pynq_z2','u1','active','2026-01-01T00:00:00+00:00','2030-01-01T00:00:00+00:00',NULL);
            """
        )
        conn.commit()
        conn.close()
        migrated = CentralStore(legacy_db, bitstreams_dir=self.tmp / "mbs_p22")
        try:
            row = migrated._conn.execute("SELECT owner_session_id FROM reservations WHERE reservation_id = 'r-leg'").fetchone()
            self.assertIsNone(row[0])
            srow = migrated._conn.execute("SELECT session_id, last_seen_at FROM sessions WHERE token_hash = 'th1'").fetchone()
            self.assertTrue(bool(srow[0]))
            self.assertEqual(srow[1], "2026-01-01T00:00:00+00:00")
            self.assertFalse(migrated.get_platform_settings()["enforce_dirty_state"])
        finally:
            migrated.close()


if __name__ == "__main__":
    unittest.main()
