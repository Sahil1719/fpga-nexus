"""M24 P2.3b Step 4 tests: server 5-check continuity reconciliation, strict v2 WS & carryover DB guards."""

from __future__ import annotations

import dataclasses
import json
import queue
import tempfile
import threading
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional

from common.baselines import (
    DEFAULT_BASELINE_REGISTRY,
    CleanupState,
    CleanupStrategy,
    GoldenBaselineSpec,
    PhysicalValidationStatus,
)
from common.jobs import JobType, build_idempotency_key
from common.ws import connect_ws
from gateway.config import GatewayConfig
from gateway.hardware.inventory import BoardInstance
from gateway.services.board_manager import BoardManager
from gateway.services.cleanup import (
    BaseCleanupAdapter,
    CleanupDispatcher,
    CleanupRequest,
    CleanupResult,
    CleanupStatus,
    CleanupTrigger,
    CleanupVerification,
)
from gateway.services.job_manager import GatewayJobManager
from gateway.services.programmer import FPGAProgrammer
from gateway.services.remote_client import GatewayRemoteClient
from common.boards import get_board_profile
from server.app import NexusServer
from server.db import CentralStore


def _mock_registry(enabled_ids: Optional[set[str]] = None) -> Dict[str, GoldenBaselineSpec]:
    en = enabled_ids or {"pynq_z2_idle", "mdp_u3_rgb_led_idle"}
    return {
        s.baseline_id: dataclasses.replace(
            s,
            auto_cleanup_supported=s.baseline_id in en,
            physical_validation_status=PhysicalValidationStatus.PASSED if s.baseline_id in en else PhysicalValidationStatus.PENDING,
            golden_artifact_sha256=("a" * 64) if (s.baseline_id in en and not s.golden_artifact_sha256) else s.golden_artifact_sha256,
        )
        for s in DEFAULT_BASELINE_REGISTRY
    }


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _caps(*, continuity: bool = True) -> dict:
    feats = ["fifo_per_board", "job_cancel", "board_scan", "usb_selector", "slot_registry", "job_ack", "idempotency"]
    if continuity:
        feats.append("continuity_mirror")
    return {"build_location": "host_pc_only", "modes": ["sram"], "features": feats}


def _passive_board(
    board_id: str = "pynq_z2",
    *,
    ftdi_serial: Optional[str] = None,
    usb_path: Optional[str] = "pci-0000:00:14.0-usb-0:1.1",
    fpga_part: str = "xc7z020clg400-1",
    usb_detected: bool = True,
    passive_usb_verified: bool = True,
    programming_state: str = "idle",
    error_state: Optional[dict] = None,
    scan_mode: str = "passive",
    operational_status: str = "offline",
) -> dict:
    return {
        "board_id": board_id,
        "display_name": board_id,
        "fpga_part": fpga_part,
        "usb_detected": usb_detected,
        "jtag_detected": True if scan_mode == "passive" else True,  # verify server strips on passive!
        "hardware_detected": True if scan_mode == "passive" else True,
        "detected_fpga_model": "xc7z020",
        "operational_status": operational_status,
        "programming_state": programming_state,
        "error_state": error_state,
        "scan_mode": scan_mode,
        "passive_usb_verified": passive_usb_verified,
        "usb_identity": {"ftdi_serial": ftdi_serial, "usb_path": usb_path, "busdev_num": "001:010"} if usb_detected else None,
        "last_scan_at": _now_iso(),
    }


def _clean_mirror(
    *,
    boot_id: str = "boot-1",
    cycle_id: str = "cyc-pynq",
    job_id: str = "cln-seed-pynq",
    cleaned_at: str = "2026-12-31T10:00:00+00:00",
    ftdi_serial: Optional[str] = None,
    usb_path: Optional[str] = "pci-0000:00:14.0-usb-0:1.1",
    obs_serial: Optional[str] = None,
    obs_path: Optional[str] = "pci-0000:00:14.0-usb-0:1.1",
) -> dict:
    return {
        "mirror_version": 1,
        "mirror_present": True,
        "mirror_valid": True,
        "mirror_boot_id": boot_id,
        "dirty_flag": False,
        "cleanup_state": "idle",
        "cleanup_cycle_id": cycle_id,
        "active_job_id": None,
        "last_cleaned_at": cleaned_at,
        "last_clean_job_id": job_id,
        "last_clean_boot_id": boot_id,
        "last_clean_serial": ftdi_serial,
        "last_clean_usb_path": usb_path,
        "clean_confirmed_by_server": True,
        "observed_ftdi_serial": obs_serial if obs_serial is not None else ftdi_serial,
        "observed_usb_path": obs_path if obs_path is not None else usb_path,
        "usb_detected": True,
        "ambiguous_usb": False,
        "mirror_updated_at": cleaned_at,
    }


class _AlwaysCleanCramAdapter(BaseCleanupAdapter):
    strategy = CleanupStrategy.LOAD_GOLDEN_IDLE_CRAM
    adapter_name = "e2e_clean_cram"

    def cleanup(
        self,
        request: CleanupRequest,
        spec: GoldenBaselineSpec,
        *,
        resolved_device: dict,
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
            verification=CleanupVerification(verified=True, method="mock_ok"),
            board_identity={
                "ftdi_serial": resolved_device.get("ftdi_serial"),
                "usb_path": resolved_device.get("usb_path"),
                "busdev_num": resolved_device.get("busdev_num"),
            },
        )


class TestStep4ServerContinuityAndV2WS(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.store = CentralStore(self.tmp / "central.db", self.tmp / "bs", baseline_registry=_mock_registry())
        self.server = NexusServer(("127.0.0.1", 0), self.store, sweep_interval_seconds=0.1, startup_reconciling=False)
        self._ws_thread: Optional[threading.Thread] = None
        self.admin = self.store.create_user("adm_s4", "S3cur3!Passw0rd1", role="admin")
        self.user = self.store.create_user("usr_s4", "S3cur3!Passw0rd1", role="user")
        _, self.gw1_tok = self.store.provision_gateway("gw-1", "GW 1")
        _, self.gw2_tok = self.store.provision_gateway("gw-2", "GW 2")
        self.store.mark_gateway_online("gw-1", capabilities=_caps(continuity=True), gateway_boot_id="boot-1")
        self.store.mark_gateway_online("gw-2", capabilities=_caps(continuity=False), gateway_boot_id="boot-2")
        self.store.upsert_board_status("gw-1", _passive_board("pynq_z2", scan_mode="active", operational_status="operational"))
        self.store.upsert_board_status("gw-2", _passive_board("lattice_ecp5_versa_01", fpga_part="LFE5UM5G-45F", scan_mode="active", operational_status="operational"))

    def tearDown(self) -> None:
        if self._ws_thread is not None:
            self.server.shutdown()
            self._ws_thread.join(timeout=2.0)
            self._ws_thread = None
        self.server.server_close()
        self.store.close()
        self._tmp.cleanup()

    def _start_ws(self) -> int:
        t = threading.Thread(target=self.server.serve_forever, daemon=True)
        t.start()
        self._ws_thread = t
        return self.server.server_address[1]

    def _seed_clean_board(
        self,
        board_id: str = "pynq_z2",
        *,
        gw_id: str = "gw-1",
        boot_id: str = "boot-1",
        cycle_id: str = "cyc-pynq",
        job_id: str = "cln-seed-pynq",
        cleaned_at: str = "2026-12-31T10:00:00+00:00",
        ftdi_serial: Optional[str] = None,
        usb_path: Optional[str] = "pci-0000:00:14.0-usb-0:1.1",
        reconcile_state: str = "pending",
        verified: object = True,
    ) -> None:
        with self.store._lock:
            self.store._conn.execute(
                """
                UPDATE boards
                SET cleanup_state='idle', dirty_flag=0, recovery_blocked=0, recovery_reason=NULL,
                    cleanup_cycle_id=?, last_cleaned_at=?, last_cleanup_job_id=?,
                    last_clean_boot_id=?, last_clean_serial=?, last_clean_usb_path=?,
                    maintenance_mode=0, maintenance_note=NULL, cleanup_error_json=NULL,
                    reconciliation_state=?
                WHERE board_id=?
                """,
                (cycle_id, cleaned_at, job_id, boot_id, ftdi_serial, usb_path, reconcile_state, board_id),
            )
            self.store._conn.execute(
                """
                INSERT OR REPLACE INTO remote_jobs (
                    job_id, user_id, host_id, gateway_id, board_id, reservation_id,
                    filename, bitstream_path, size_bytes, sha256, fpga_part,
                    status, job_type, cleanup_baseline_id, cleanup_strategy,
                    cleanup_cycle_id, idempotency_key, gateway_boot_id, result_json,
                    created_at, updated_at, finished_at
                ) VALUES (?, ?, NULL, ?, ?, 'sr', 'cleanup', 'n/a', 0, ?, 'xc7z020clg400-1',
                          'cleaned', 'cleanup', 'pynq_z2_idle', 'load_golden_idle_cram',
                          ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    job_id,
                    self.user["user_id"],
                    gw_id,
                    board_id,
                    "0" * 64,
                    cycle_id,
                    build_idempotency_key(JobType.CLEANUP.value, board_id, cleanup_cycle_id=cycle_id),
                    boot_id,
                    json.dumps({"status": "cleaned", "verification": {"verified": verified}}),
                    cleaned_at,
                    cleaned_at,
                    cleaned_at,
                ),
            )
            self.store._conn.commit()

    def test_all_five_checks_pass_on_server_only_restart_with_passive_scan_and_clock_skew(self) -> None:
        self._seed_clean_board(cleaned_at="2026-12-31T10:00:05+00:00", reconcile_state="pending")
        # Mirror has slightly different cleaned_at (gateway clock skew) but exact same job/cycle/boot.
        mirror = _clean_mirror(cleaned_at="2026-12-31T10:00:04+00:00")
        rec = self.store.reconcile_boards_for_gateway(
            "gw-1",
            gateway_boot_id="boot-1",
            reported_boards=[_passive_board("pynq_z2")],
            board_continuity={"pynq_z2": mirror},
            job_reconcile={"recovered_board_ids": [], "active_board_ids": [], "job_continuity_issues": {}},
        )
        entry = rec["results"]["pynq_z2"]
        self.assertEqual(entry["outcome"], "preserved_clean")
        self.assertTrue(all(entry["checks"].values()))
        b = self.store.get_board("pynq_z2")
        self.assertEqual(b["cleanup_state"], "idle")
        self.assertFalse(b["dirty_flag"])
        self.assertFalse(b["recovery_blocked"])
        self.assertEqual(b["reconciliation_state"], "done")

    def test_each_of_five_checks_independently_fails_closed(self) -> None:
        cases = [
            "check1_corrupt_mirror",
            "check1_foreign_gw_in_mirror",
            "check1_wrong_version",
            "check2_usb_path_changed",
            "check2_ambiguous_usb",
            "check2_usb_absent",
            "check3_boot_mismatch",
            "check3_mirror_boot_mismatch",
            "check4_recovered_job",
            "check4_active_job_in_mirror",
            "check4_post_clean_program_job",
            "check4_non_bool_verified",
            "check5_mirror_dirty",
            "check5_dirty_int_instead_of_bool",
            "check5_unconfirmed_by_server",
            "check5_cycle_mismatch",
            "check5_passive_not_verified",
            "check5_programming_busy",
        ]
        for idx, case in enumerate(cases):
            with self.subTest(case=case):
                jid = f"cln-chk-{idx}"
                cid = f"cyc-chk-{idx}"
                self._seed_clean_board(job_id=jid, cycle_id=cid, reconcile_state="pending")
                mirror = _clean_mirror(job_id=jid, cycle_id=cid)
                rep = _passive_board("pynq_z2")
                jr = {"recovered_board_ids": [], "active_board_ids": [], "job_continuity_issues": {}}
                boot = "boot-1"
                want_failed = ""
                if case == "check1_corrupt_mirror":
                    mirror = {"mirror_valid": False}
                    want_failed = "gateway_identity"
                elif case == "check1_foreign_gw_in_mirror":
                    mirror["gateway_id"] = "gw-2"
                    want_failed = "gateway_identity"
                elif case == "check1_wrong_version":
                    mirror["mirror_version"] = 2
                    want_failed = "gateway_identity"
                elif case == "check2_usb_path_changed":
                    rep["usb_identity"]["usb_path"] = "pci-0000:00:14.0-usb-0:9.9"
                    want_failed = "board_identity"
                elif case == "check2_ambiguous_usb":
                    mirror["ambiguous_usb"] = True
                    want_failed = "board_identity"
                elif case == "check2_usb_absent":
                    rep["usb_detected"] = False
                    rep["usb_identity"] = None
                    want_failed = "board_identity"
                elif case == "check3_boot_mismatch":
                    boot = "boot-NEW"
                    want_failed = "boot_continuity"
                elif case == "check3_mirror_boot_mismatch":
                    mirror["mirror_boot_id"] = "boot-OLD"
                    want_failed = "boot_continuity"
                elif case == "check4_recovered_job":
                    jr["recovered_board_ids"] = ["pynq_z2"]
                    want_failed = "job_continuity"
                elif case == "check4_active_job_in_mirror":
                    mirror["active_job_id"] = "j-still-running"
                    want_failed = "job_continuity"
                elif case == "check4_post_clean_program_job":
                    with self.store._lock:
                        self.store._conn.execute(
                            """
                            INSERT INTO remote_jobs (
                                job_id, user_id, host_id, gateway_id, board_id, reservation_id,
                                filename, bitstream_path, size_bytes, sha256, fpga_part,
                                status, job_type, idempotency_key, created_at, updated_at
                            ) VALUES (?, ?, NULL, 'gw-1', 'pynq_z2', 'r', 'a.bit', '/tmp/a.bit', 10, ?, 'xc7z020clg400-1',
                                      'failed', 'program', ?, '2026-12-31T10:05:00+00:00', '2026-12-31T10:05:00+00:00')
                            """,
                            (f"post-mut-{idx}", self.user["user_id"], "1" * 64, f"prog:pynq_z2:post-mut-{idx}"),
                        )
                        self.store._conn.commit()
                    want_failed = "job_continuity"
                elif case == "check4_non_bool_verified":
                    self._seed_clean_board(job_id=jid, cycle_id=cid, reconcile_state="pending", verified=1)
                    want_failed = "job_continuity"
                elif case == "check5_mirror_dirty":
                    mirror["dirty_flag"] = True
                    want_failed = "state_consistency"
                elif case == "check5_dirty_int_instead_of_bool":
                    mirror["dirty_flag"] = 0
                    want_failed = "state_consistency"
                elif case == "check5_unconfirmed_by_server":
                    mirror["clean_confirmed_by_server"] = False
                    want_failed = "state_consistency"
                elif case == "check5_cycle_mismatch":
                    mirror["cleanup_cycle_id"] = "cyc-WRONG"
                    want_failed = "state_consistency"
                elif case == "check5_passive_not_verified":
                    rep["passive_usb_verified"] = False
                    want_failed = "state_consistency"
                elif case == "check5_programming_busy":
                    rep["programming_state"] = "programming"
                    want_failed = "state_consistency"

                rec = self.store.reconcile_boards_for_gateway(
                    "gw-1",
                    gateway_boot_id=boot,
                    reported_boards=[rep],
                    board_continuity={"pynq_z2": mirror},
                    job_reconcile=jr,
                )
                entry = rec["results"]["pynq_z2"]
                self.assertEqual(entry["outcome"], "marked_dirty")
                self.assertFalse(entry["checks"][want_failed])
                b = self.store.get_board("pynq_z2")
                self.assertEqual(b["cleanup_state"], "unknown_dirty")
                self.assertTrue(b["dirty_flag"])
                self.assertTrue(b["recovery_blocked"])
                self.assertIsNone(b["last_cleanup_job_id"])
                self.assertNotEqual(b["cleanup_cycle_id"], cid)

    def test_gateway_only_restart_invalidates_already_done_clean_board(self) -> None:
        # Server did NOT restart (reconciliation_state='done'), gateway restarts boot-1 -> boot-2!
        self._seed_clean_board(boot_id="boot-1", reconcile_state="done")
        rec = self.store.reconcile_boards_for_gateway(
            "gw-1",
            gateway_boot_id="boot-2",
            reported_boards=[_passive_board("pynq_z2")],
            board_continuity={"pynq_z2": _clean_mirror(boot_id="boot-2")},
            job_reconcile={"recovered_board_ids": [], "active_board_ids": [], "job_continuity_issues": {}},
        )
        self.assertEqual(rec["results"]["pynq_z2"]["outcome"], "marked_dirty")
        self.assertFalse(rec["results"]["pynq_z2"]["checks"]["boot_continuity"])
        b = self.store.get_board("pynq_z2")
        self.assertTrue(b["dirty_flag"])
        self.assertTrue(b["recovery_blocked"])

    def test_no_continuity_capability_falls_back_to_p23a_and_locked_boards_preserved(self) -> None:
        # gw-2 has NO continuity_mirror capability -> P2.3a fail-closed plain string result.
        self._seed_clean_board("lattice_ecp5_versa_01", gw_id="gw-2", boot_id="boot-2", job_id="cln-ecp", cycle_id="cyc-ecp", reconcile_state="pending")
        self.assertFalse(self.store._gateway_supports_continuity_mirror("gw-2"))
        rec = self.store.reconcile_boards_for_gateway("gw-2", gateway_boot_id="boot-2", reported_boards=[], board_continuity={})
        self.assertEqual(rec["results"]["lattice_ecp5_versa_01"], "marked_dirty")
        self.assertTrue(self.store.get_board("lattice_ecp5_versa_01")["recovery_blocked"])

        # Quarantined board on gw-1 stays locked even when gateway sends clean mirror.
        with self.store._lock:
            self.store._quarantine_board_locked("pynq_z2", error_code="err", error_message="locked", now_s=_now_iso(), close_reservation=False, set_reconciled_done=False)
            self.store._conn.execute("UPDATE boards SET reconciliation_state='pending' WHERE board_id='pynq_z2'")
            self.store._conn.commit()
        rec_q = self.store.reconcile_boards_for_gateway(
            "gw-1",
            gateway_boot_id="boot-1",
            reported_boards=[_passive_board("pynq_z2")],
            board_continuity={"pynq_z2": _clean_mirror()},
        )
        self.assertEqual(rec_q["results"]["pynq_z2"]["outcome"], "quarantined")
        bq = self.store.get_board("pynq_z2")
        self.assertEqual(bq["cleanup_state"], "quarantined")
        self.assertTrue(bq["maintenance_mode"])
        self.assertEqual(bq["reconciliation_state"], "done")

    def test_carryover_guards_raw_boot_id_locked_cleanup_dispatch_and_passive_upsert(self) -> None:
        # Raw boot ID rejected in mark_job_dispatched and reconcile_gateway_jobs.
        self._seed_clean_board(reconcile_state="done")
        res = self.store.reserve_board("pynq_z2", self.user, ttl_seconds=600)
        j = self.store.create_remote_job(
            job_id="j-boot-guard",
            user=self.user,
            board_id="pynq_z2",
            filename="a.bit",
            bitstream_path="/tmp/a.bit",
            size_bytes=10,
            sha256="a" * 64,
            fpga_part="xc7z020clg400-1",
        )
        self.assertEqual(self.store.mark_job_dispatched("j-boot-guard", "gw-1", gateway_boot_id="boot-1\n")["reason"], "invalid_gateway_boot_id")
        rj = self.store.reconcile_gateway_jobs("gw-1", gateway_boot_id="boot-1\x00bad")
        self.assertTrue(any(e["reason"] == "invalid_gateway_boot_id" for e in rj["errors"]))

        # Cleanup dispatch blocked when board is quarantined.
        cj = self.store.create_cleanup_job(
            job_id="cln-lock-disp",
            user_id=str(self.user["user_id"]),
            board_id="pynq_z2",
            reservation_id=str(res["reservation"]["reservation_id"]),
            baseline_id="pynq_z2_idle",
            cleanup_strategy="load_golden_idle_cram",
            cleanup_cycle_id=str(self.store.get_board("pynq_z2")["cleanup_cycle_id"]),
        )
        with self.store._lock:
            self.store._quarantine_board_locked("pynq_z2", error_code="err", error_message="locked", now_s=_now_iso(), close_reservation=False)
            self.store._conn.commit()
        self.assertEqual(self.store.mark_job_dispatched(str(cj["job_id"]), "gw-1", gateway_boot_id="boot-1")["reason"], "board_locked")

        # _can_skip_cleanup_locked requires recovery_blocked == 0.
        self._seed_clean_board(reconcile_state="done")
        with self.store._lock:
            self.store._conn.execute("UPDATE boards SET recovery_blocked = 1 WHERE board_id = 'pynq_z2'")
            self.store._conn.commit()
            brow = self.store._conn.execute("SELECT * FROM boards WHERE board_id = 'pynq_z2'").fetchone()
            self.assertFalse(self.store._can_skip_cleanup_locked(brow))

        # Passive upsert never fabricates JTAG readiness or operational status and never clears recovery_blocked.
        self.store.upsert_board_status("gw-1", _passive_board("pynq_z2", scan_mode="passive", operational_status="operational"))
        bp = self.store.get_board("pynq_z2")
        self.assertFalse(bp["jtag_detected"])
        self.assertFalse(bp["hardware_detected"])
        self.assertEqual(bp["operational_status"], "offline")
        self.assertTrue(bp["recovery_blocked"])

    def test_ws_v2_validation_heartbeat_reconciling_and_enriched_ack(self) -> None:
        port = self._start_ws()
        ws = connect_ws(f"ws://127.0.0.1:{port}/ws/gateway", headers={"Authorization": f"Bearer {self.gw1_tok}"}, timeout=3.0)
        try:
            # Unsupported protocol_version, invalid started_at, invalid board_continuity rejected.
            bad_regs = [
                {"type": "register", "protocol_version": 1, "gateway_boot_id": "boot-ws-s4", "capabilities": _caps(), "gateway_started_at": _now_iso(), "board_continuity": {}, "boards": []},
                {"type": "register", "protocol_version": 2, "gateway_boot_id": "boot-ws-s4", "capabilities": _caps(), "gateway_started_at": "not-iso", "board_continuity": {}, "boards": []},
                {"type": "register", "protocol_version": 2, "gateway_boot_id": "boot-ws-s4", "capabilities": _caps(), "gateway_started_at": _now_iso(), "board_continuity": [], "boards": []},
            ]
            for breg in bad_regs:
                ws.send_json(breg)
                resp = ws.recv_json(timeout=2.0)
                self.assertIs(resp["ok"], False)

            # Valid v2 register succeeds with echoed gateway_boot_id, ok=True, protocol_version=2, server_reconciling.
            self._seed_clean_board(boot_id="boot-ws-s4", reconcile_state="pending")
            with self.server._reconcile_lock:
                self.server.reconciling = True
                self.server._reconcile_deadline = time.monotonic() + 30.0
            ws.send_json({
                "type": "register",
                "protocol_version": 2,
                "gateway_id": "gw-1",
                "gateway_boot_id": "boot-ws-s4",
                "gateway_started_at": _now_iso(),
                "capabilities": _caps(),
                "boards": [_passive_board("pynq_z2")],
                "board_continuity": {"pynq_z2": _clean_mirror(boot_id="boot-ws-s4")},
            })
            reg_ok = ws.recv_json(timeout=2.0)
            self.assertIs(reg_ok["ok"], True)
            self.assertEqual(reg_ok["protocol_version"], 2)
            self.assertEqual(reg_ok["gateway_boot_id"], "boot-ws-s4")
            self.assertIs(reg_ok["server_reconciling"], False)
            self.assertEqual(reg_ok["board_reconcile_results"]["pynq_z2"]["outcome"], "preserved_clean")

            # heartbeat_ack includes server_reconciling.
            ws.send_json({"type": "heartbeat"})
            hb = ws.recv_json(timeout=2.0)
            self.assertEqual(hb["type"], "heartbeat_ack")
            self.assertIs(hb["server_reconciling"], False)

            # Timeout settlement keeps unreconciled boards recovery_blocked.
            self._seed_clean_board(boot_id="boot-ws-s4", reconcile_state="pending")
            self.store.finalize_timed_out_reconciliation()
            bt = self.store.get_board("pynq_z2")
            self.assertTrue(bt["recovery_blocked"])
            self.assertEqual(bt["cleanup_state"], "unknown_dirty")
        finally:
            ws.close()

    def test_end_to_end_step3_client_with_step4_server(self) -> None:
        # Unregistered board must never synthesize selectors from live telemetry.
        self.assertEqual(
            self.store.get_registered_board_selectors("pynq_z2"),
            {"ftdi_serial": None, "usb_path": None},
        )
        # Register an MDP-02 slot with authoritative ftdi_serial selector so dispatch_job_if_connected()
        # forwards ftdi_serial on cleanup_assign end-to-end.
        self.store.create_physical_slot(
            self.admin,
            {
                "slot_id": "mdp-02",
                "gateway_id": "gw-1",
                "board_family": "lattice_ice40up5k_mdp",
                "configuration_profile": "mdp_u3_rgb_led",
                "display_name": "MDP-02",
                "ftdi_serial": "MDP02RGB",
                "enabled": True,
            },
        )
        self.assertEqual(
            self.store.get_registered_board_selectors("mdp-02"),
            {"ftdi_serial": "MDP02RGB", "usb_path": None},
        )
        port = self._start_ws()
        gw_cfg = GatewayConfig.from_data_dir(self.tmp / "gw_e2e")
        gw_cfg.ensure_dirs()
        mdp_prof = get_board_profile("lattice_ice40up5k_mdp")
        devs = [{"vendor_id": "0403", "product_id": "6010", "busdev_num": "001:012", "usb_path": "pci-0000:00:14.0-usb-0:8.3", "ftdi_serial": "MDP02RGB", "vendor_string": "FTDI", "model_string": "Dual_RS232-HS"}]
        bm = BoardManager(
            config=gw_cfg,
            board_inventory={
                "mdp-02": BoardInstance(
                    "mdp-02",
                    "lattice_ice40up5k_mdp",
                    "MDP-02",
                    mdp_prof,
                    ftdi_serial="MDP02RGB",
                    configuration_profile="mdp_u3_rgb_led",
                    supported_targets=("u3",),
                    capabilities=("u3_cram",),
                    supported_programming_methods=("iceprog_cram_s",),
                    enabled=True,
                    programming_enabled=True,
                ),
            },
            hardware_scanner=lambda **_kw: {"usb": {"detected": True, "devices": devs}, "jtag": {"detected": True, "fpga_model": "iCE40UP5K", "idcode": None}, "hardware_status": "ready"},
            usb_detector=lambda: {"detected": True, "devices": devs},
            auto_discover_usb=False,
        )
        jm = GatewayJobManager(config=gw_cfg, programmer=FPGAProgrammer(config=gw_cfg, hardware_scanner=lambda **_kw: {"usb": {"detected": False, "devices": []}, "jtag": {"detected": False}}))
        client = GatewayRemoteClient(
            server_ws_url=f"ws://127.0.0.1:{port}/ws/gateway",
            gateway_id="gw-1",
            gateway_token=self.gw1_tok,
            board_manager=bm,
            job_manager=jm,
            config=gw_cfg,
            cleanup_dispatcher=CleanupDispatcher(adapters=(_AlwaysCleanCramAdapter(),)),
            baseline_registry=_mock_registry(),
            gateway_boot_id="boot-e2e-v2",
            heartbeat_interval=60.0,
        )
        try:
            client.start()
            self.assertTrue(client.connected_event.wait(timeout=3.0))
            self.assertFalse(client._is_in_recovery())
            # Wait for post-recovery active scan to report operational status to the server.
            op_deadline = time.monotonic() + 3.0
            while time.monotonic() < op_deadline:
                if self.store.get_board("mdp-02")["operational_status"] == "operational":
                    break
                time.sleep(0.02)
            self.assertEqual(self.store.get_board("mdp-02")["operational_status"], "operational")
            # Trigger real cleanup job end-to-end over v2 WS and verify enriched ACK sets clean_confirmed_by_server=True!
            res = self.store.reserve_board("mdp-02", self.user, ttl_seconds=600)
            b = self.store.get_board("mdp-02")
            cj = self.store.create_cleanup_job(
                job_id="cln-e2e-1",
                user_id=str(self.user["user_id"]),
                board_id="mdp-02",
                reservation_id=str(res["reservation"]["reservation_id"]),
                baseline_id="mdp_u3_rgb_led_idle",
                cleanup_strategy="load_golden_idle_cram",
                cleanup_cycle_id=str(b["cleanup_cycle_id"]),
            )
            self.assertTrue(self.server.dispatch_job_if_connected(cj))
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline:
                snap = bm.get_continuity_snapshot("mdp-02")["mdp-02"]
                if snap["clean_confirmed_by_server"] is True:
                    break
                time.sleep(0.02)
            snap = bm.get_continuity_snapshot("mdp-02")["mdp-02"]
            self.assertIs(snap["dirty_flag"], False)
            self.assertIs(snap["clean_confirmed_by_server"], True)
            self.assertEqual(self.store.get_remote_job("cln-e2e-1", viewer=self.user)["status"], "cleaned")
        finally:
            client.stop(timeout=2.0)
            jm.close()
            bm.close()


if __name__ == "__main__":
    unittest.main()
