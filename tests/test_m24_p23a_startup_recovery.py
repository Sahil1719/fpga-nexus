"""M24 P2.3a tests: central server startup recovery, global 503 gate, Option B recovery_blocked & strict CLEANED."""

from __future__ import annotations

import dataclasses
import json
import queue
import sqlite3
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Optional

from common.baselines import DEFAULT_BASELINE_REGISTRY, CleanupState, GoldenBaselineSpec, PhysicalValidationStatus, load_baseline_registry
from common.jobs import JobType, build_idempotency_key
from common.ws import connect_ws
from server import main as server_main
from server.app import NexusServer
from server.db import CentralStore, ServerStoreError


def _mock_registry(*, enabled_ids: Optional[set[str]] = None) -> Dict[str, GoldenBaselineSpec]:
    en = enabled_ids or set()
    return {
        s.baseline_id: dataclasses.replace(
            s,
            auto_cleanup_supported=s.baseline_id in en,
            physical_validation_status=PhysicalValidationStatus.PASSED if s.baseline_id in en else PhysicalValidationStatus.PENDING,
        )
        for s in DEFAULT_BASELINE_REGISTRY
    }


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
            raw = resp.read().decode("utf-8")
            return resp.status, json.loads(raw)
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8")
        exc.close()
        return exc.code, json.loads(raw)


class TestM24P23AStartupRecovery(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.reg = _mock_registry(enabled_ids={"pynq_z2_idle", "lattice_ecp5_versa_idle"})
        self.store = CentralStore(self.tmp / "central.db", bitstreams_dir=self.tmp / "bs", baseline_registry=self.reg)
        self.server = NexusServer(("127.0.0.1", 0), self.store, sweep_interval_seconds=0.1, startup_reconciling=False)
        self.admin = self.store.create_user("adm_p23a", "S3cur3!Passw0rd1", role="admin")
        self.user = self.store.create_user("alice_p23a", "S3cur3!Passw0rd1", role="user")
        _, self.gw1_tok = self.store.provision_gateway("gw-1", "GW 1")
        _, self.gw2_tok = self.store.provision_gateway("gw-2", "GW 2")
        self.store.mark_gateway_online("gw-1", capabilities={"features": ["fifo_per_board", "job_ack", "idempotency"]}, gateway_boot_id="boot-1")
        self.store.mark_gateway_online("gw-2", capabilities={"features": ["fifo_per_board", "job_ack", "idempotency"]}, gateway_boot_id="boot-2")
        self._add_board("gw-1", "pynq_z2", "xc7z020clg400-1", "xc7z020")
        self._add_board("gw-2", "lattice_ecp5_versa_01", "LFE5UM5G-45F", "LFE5UM5G-45")

    def tearDown(self) -> None:
        self.server.server_close()
        self.store.close()
        self._tmp.cleanup()

    def _add_board(self, gw_id: str, bid: str, part: str, model: str) -> None:
        self.store.upsert_board_status(
            gw_id,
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

    def _seed_verified_clean(self, board_id: str, gw_id: str = "gw-1", boot_id: str = "boot-1") -> str:
        now = datetime.now(timezone.utc).isoformat()
        cid = f"cyc-{board_id}"
        jid = f"cln-seed-{board_id}"
        with self.store._lock:
            self.store._conn.execute(
                """
                UPDATE boards
                SET cleanup_state='idle', dirty_flag=0, recovery_blocked=0, recovery_reason=NULL,
                    cleanup_cycle_id=?, last_cleaned_at=?, last_cleanup_job_id=?,
                    last_clean_boot_id=?, last_clean_serial='SER1', last_clean_usb_path='usb-0:1.1',
                    maintenance_mode=0, maintenance_note=NULL, cleanup_error_json=NULL,
                    reconciliation_state='done'
                WHERE board_id=?
                """,
                (cid, now, jid, boot_id, board_id),
            )
            self.store._conn.execute(
                """
                INSERT INTO remote_jobs (
                    job_id, user_id, host_id, gateway_id, board_id, reservation_id,
                    filename, bitstream_path, size_bytes, sha256, fpga_part,
                    status, job_type, cleanup_baseline_id, cleanup_strategy,
                    cleanup_cycle_id, idempotency_key, gateway_boot_id, result_json,
                    created_at, updated_at, finished_at
                ) VALUES (?, ?, NULL, ?, ?, 'sr', 'cleanup', 'n/a', 0, ?, 'p', 'cleaned', 'cleanup', 'b', 'load_golden_idle_cram', ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    jid,
                    str(self.admin["user_id"]),
                    gw_id,
                    board_id,
                    "0" * 64,
                    cid,
                    build_idempotency_key(JobType.CLEANUP.value, board_id, cleanup_cycle_id=cid),
                    boot_id,
                    json.dumps({"status": "cleaned", "verification": {"verified": True}, "board_identity": {"ftdi_serial": "SER1"}}),
                    now,
                    now,
                    now,
                ),
            )
            self.store._conn.commit()
        return cid

    def _insert_job(self, jid: str, bid: str, gw_id: str, *, jtype: str = "program", status: str = "queued", dispatched: bool = False, cycle_id: Optional[str] = None, boot_id: Optional[str] = None) -> str:
        now = datetime.now(timezone.utc).isoformat()
        cid = cycle_id or f"cyc-{jid}"
        ikey = build_idempotency_key(jtype, bid, job_id=jid if jtype == "program" else None, cleanup_cycle_id=cid if jtype == "cleanup" else None)
        with self.store._lock:
            self.store._conn.execute(
                """
                INSERT INTO remote_jobs (
                    job_id, user_id, host_id, gateway_id, board_id, reservation_id,
                    filename, bitstream_path, size_bytes, sha256, fpga_part,
                    status, job_type, cleanup_baseline_id, cleanup_strategy,
                    cleanup_cycle_id, idempotency_key, dispatched_at, gateway_boot_id,
                    created_at, updated_at
                ) VALUES (?, ?, NULL, ?, ?, 'r-1', 'f.bit', 'n/a', 1, ?, 'p', ?, ?, 'b', 's', ?, ?, ?, ?, ?, ?)
                """,
                (jid, str(self.user["user_id"]), gw_id, bid, "a" * 64, status, jtype, cid if jtype == "cleanup" else None, ikey, now if dispatched else None, boot_id, now, now),
            )
            self.store._conn.commit()
        return ikey

    def test_1_2_3_p22_migration_idempotent_and_preserves_ownership(self) -> None:
        dbp = self.tmp / "p22_mig.db"
        conn = sqlite3.connect(dbp)
        conn.executescript(
            """
            CREATE TABLE users (user_id TEXT PRIMARY KEY, username TEXT UNIQUE, password_hash TEXT, role TEXT, created_at TEXT);
            CREATE TABLE sessions (token_hash TEXT PRIMARY KEY, user_id TEXT, session_id TEXT, last_seen_at TEXT, created_at TEXT, expires_at TEXT, revoked INTEGER DEFAULT 0);
            CREATE TABLE hosts (host_id TEXT PRIMARY KEY, user_id TEXT, hostname TEXT, os_info TEXT, toolchain_info TEXT, created_at TEXT, last_seen_at TEXT);
            CREATE TABLE gateways (gateway_id TEXT PRIMARY KEY, token_hash TEXT, name TEXT, status TEXT, capabilities_json TEXT, active_boot_id TEXT, last_heartbeat_at TEXT, connected_at TEXT, updated_at TEXT);
            CREATE TABLE boards (board_id TEXT PRIMARY KEY, gateway_id TEXT, display_name TEXT, fpga_part TEXT, usb_detected INTEGER DEFAULT 0, jtag_detected INTEGER DEFAULT 0, hardware_detected INTEGER DEFAULT 0, operational_status TEXT DEFAULT 'offline', programming_state TEXT DEFAULT 'idle', cleanup_state TEXT DEFAULT 'unknown_dirty', dirty_flag INTEGER DEFAULT 1, error_json TEXT, last_scan_at TEXT, updated_at TEXT);
            CREATE TABLE reservations (reservation_id TEXT PRIMARY KEY, board_id TEXT, user_id TEXT, owner_session_id TEXT, pending_cleanup_after_job INTEGER DEFAULT 0, close_reason TEXT, status TEXT, created_at TEXT, expires_at TEXT, released_at TEXT);
            CREATE TABLE remote_jobs (job_id TEXT PRIMARY KEY, user_id TEXT, host_id TEXT, gateway_id TEXT, board_id TEXT, reservation_id TEXT, filename TEXT, bitstream_path TEXT, size_bytes INTEGER, sha256 TEXT, fpga_part TEXT, status TEXT, job_type TEXT DEFAULT 'program', idempotency_key TEXT, hardware_test_status TEXT DEFAULT 'not_run', return_code INTEGER, error_code TEXT, error_message TEXT, result_json TEXT, created_at TEXT, updated_at TEXT, finished_at TEXT);
            INSERT INTO users VALUES ('u1','alice','h','user','2026-01-01T00:00:00+00:00');
            INSERT INTO sessions VALUES ('th1','u1','sid-1','2026-01-01T00:00:00+00:00','2026-01-01T00:00:00+00:00','2030-01-01T00:00:00+00:00',0);
            INSERT INTO gateways VALUES ('gw-1','t','GW','offline',NULL,'b1',NULL,NULL,'2026-01-01T00:00:00+00:00');
            INSERT INTO boards VALUES ('pynq_z2','gw-1','PYNQ','xc7z020clg400-1',0,0,0,'offline','idle','unknown_dirty',1,NULL,NULL,'2026-01-01T00:00:00+00:00');
            INSERT INTO reservations VALUES ('r-null','pynq_z2','u1',NULL,0,NULL,'active','2026-01-01T00:00:00+00:00','2030-01-01T00:00:00+00:00',NULL);
            """
        )
        conn.commit()
        conn.close()
        for _ in range(2):
            s = CentralStore(dbp, bitstreams_dir=self.tmp / "mbs")
            try:
                cols = {r[1] for r in s._conn.execute("PRAGMA table_info(boards)").fetchall()}
                for c in ("recovery_blocked", "recovery_reason", "last_clean_boot_id", "last_clean_serial", "last_clean_usb_path", "reconciliation_state"):
                    self.assertIn(c, cols)
                brow = s._conn.execute("SELECT recovery_blocked, reconciliation_state, cleanup_state, dirty_flag FROM boards WHERE board_id='pynq_z2'").fetchone()
                self.assertEqual(tuple(brow), (0, "done", "unknown_dirty", 1))
                rrow = s._conn.execute("SELECT owner_session_id, user_id, status FROM reservations WHERE reservation_id='r-null'").fetchone()
                self.assertIsNone(rrow[0])
                self.assertEqual((rrow[1], rrow[2]), ("u1", "active"))
                st = s.get_platform_settings()
                self.assertEqual(st["startup_reconcile_timeout_seconds"], 30)
                self.assertFalse(st["enforce_dirty_state"])
                self.assertEqual(st["enforce_dirty_state_targets"], [])
            finally:
                s.close()
        # Setting bounds validation (1..300)
        with self.assertRaises(ServerStoreError):
            self.store.update_platform_settings(self.admin, {"startup_reconcile_timeout_seconds": 0})
        with self.assertRaises(ServerStoreError):
            self.store.update_platform_settings(self.admin, {"startup_reconcile_timeout_seconds": 301})

    def test_4_startup_503_gate_health_and_no_blind_dispatch(self) -> None:
        self._insert_job("q-prog", "pynq_z2", "gw-1", jtype="program", status="queued", dispatched=False)
        t = threading.Thread(target=self.server.serve_forever, daemon=True)
        t.start()
        try:
            base = f"http://127.0.0.1:{self.server.server_address[1]}"
            self.server.begin_startup_reconciliation(timeout_seconds=10.0)
            self.assertTrue(self.server.is_reconciling())

            st_h, h = _http_json(f"{base}/health")
            self.assertEqual(st_h, 200)
            self.assertTrue(h["reconciling"])
            self.assertEqual(h["pending_boards"], 2)

            _, lg = _http_json(f"{base}/api/v1/auth/login", "POST", {"username": "alice_p23a", "password": "S3cur3!Passw0rd1"})
            tok = lg["token"]
            for path in ("/api/v1/boards/pynq_z2/reserve", "/api/v1/boards/pynq_z2/release", "/api/v1/jobs"):
                st_x, bx = _http_json(f"{base}{path}", "POST", {}, token=tok)
                self.assertEqual(st_x, 503)
                self.assertEqual(bx["error"]["code"], "startup_reconciling")

            # Read-only queries stay available and safe queued dispatch returns empty.
            st_b, _ = _http_json(f"{base}/api/v1/boards", "GET", token=tok)
            self.assertEqual(st_b, 200)
            self.assertEqual(self.store.list_safe_queued_jobs_for_gateway("gw-1"), [])
            self.assertEqual(self.store.get_remote_job("q-prog", viewer=self.admin)["status"], "cancelled")
        finally:
            self.server.shutdown()
            t.join(timeout=2.0)

    def test_5_6_7_8_mixed_recovery_mdp01_deferred_and_locks_preserved(self) -> None:
        # Boards: pynq_z2 (inflight prog), lattice (inflight cln + releasing), mdp-01 (SPI Flash inflight prog),
        #         q_pre (already QUARANTINED), m_pre (already maintenance_mode=1), q_cln (unsent queued cleanup).
        self._add_board("gw-1", "mdp-01", "iCE40UP5K", "ice40up5k")
        with self.store._lock:
            self.store._conn.execute("UPDATE boards SET configuration_profile = 'mdp_spi_flash' WHERE board_id = 'mdp-01'")
            self.store._conn.commit()
        self._add_board("gw-1", "q_pre", "xc7z020clg400-1", "xc7z020")
        self._add_board("gw-1", "m_pre", "xc7z020clg400-1", "xc7z020")
        self._add_board("gw-1", "q_cln", "xc7z020clg400-1", "xc7z020")
        self._add_board("gw-1", "clean_b", "xc7z020clg400-1", "xc7z020")
        self._seed_verified_clean("clean_b")
        with self.store._lock:
            self.store._quarantine_board_locked("q_pre", error_code="prev_err", error_message="Already quarantined", now_s=datetime.now(timezone.utc).isoformat(), close_reservation=False)
            self.store._conn.execute("UPDATE boards SET maintenance_mode=1, maintenance_note='Cable swap' WHERE board_id='m_pre'")
            self.store._conn.execute("INSERT INTO reservations (reservation_id, board_id, user_id, status, pending_cleanup_after_job, close_reason, created_at, expires_at) VALUES ('res-lat','lattice_ecp5_versa_01',?,'releasing',0,'released','2026-01-01','2030-01-01')", (str(self.user["user_id"]),))
            self.store._conn.commit()

        self._insert_job("j-qp", "pynq_z2", "gw-1", jtype="program", status="queued", dispatched=False)
        self._insert_job("j-ip", "pynq_z2", "gw-1", jtype="program", status="programming", dispatched=True, boot_id="boot-1")
        self._insert_job("j-ic", "lattice_ecp5_versa_01", "gw-2", jtype="cleanup", status="cleaning", dispatched=True, boot_id="boot-2")
        self._insert_job("j-mdp", "mdp-01", "gw-1", jtype="program", status="validating", dispatched=True, boot_id="boot-1")
        self._insert_job("j-qc", "q_cln", "gw-1", jtype="cleanup", status="queued", dispatched=False)

        summary = self.store.recover_interrupted_jobs_on_startup()
        self.assertEqual(summary["cancelled_queued"], ["j-qp"])
        self.assertEqual(summary["failed_queued_cleanup"], ["j-qc"])
        self.assertEqual(set(summary["interrupted"]), {"j-ip", "j-ic", "j-mdp"})

        # pynq_z2: UNKNOWN_DIRTY + recovery_blocked=1, pending until register/timeout.
        bp = self.store.get_board("pynq_z2")
        self.assertEqual(bp["cleanup_state"], CleanupState.UNKNOWN_DIRTY.value)
        self.assertTrue(bp["recovery_blocked"])
        self.assertEqual(bp["reconciliation_state"], "pending")

        # Quarantined/failed/maintenance/SPI-Flash boards settle IMMEDIATELY to reconciliation_state='done'.
        for bid in ("lattice_ecp5_versa_01", "mdp-01", "q_cln", "q_pre"):
            bx = self.store.get_board(bid)
            self.assertEqual(bx["display_status"], "QUARANTINED", bid)
            self.assertEqual(bx["reconciliation_state"], "done", bid)
        self.assertIsNone(self.store.get_board("lattice_ecp5_versa_01")["reservation"])
        bm = self.store.get_board("m_pre")
        self.assertTrue(bm["maintenance_mode"])
        self.assertEqual(bm["maintenance_note"], "Cable swap")
        self.assertEqual(bm["reconciliation_state"], "done")

        # Previously clean board enters 'pending' (NOT preserved clean yet in P2.3a!).
        self.assertEqual(self.store.get_board("clean_b")["reconciliation_state"], "pending")

        # Idempotent repeated recovery changes nothing further.
        summary2 = self.store.recover_interrupted_jobs_on_startup()
        self.assertEqual((summary2["cancelled_queued"], summary2["failed_queued_cleanup"], summary2["interrupted"]), ([], [], []))
        self.assertEqual(self.store.get_board("m_pre")["reconciliation_state"], "done")

    def test_9_10_legacy_vs_recovery_blocked_even_when_enforce_false(self) -> None:
        self.assertFalse(self.store.get_platform_settings()["enforce_dirty_state"])
        # Legacy UNKNOWN_DIRTY (recovery_blocked=0) remains reservable under enforce_dirty_state=False.
        self.assertEqual(self.store.get_board("pynq_z2")["cleanup_state"], "unknown_dirty")
        self.assertFalse(self.store.get_board("pynq_z2")["recovery_blocked"])
        self.store.reserve_board("pynq_z2", self.user)

        # Once recovery_blocked=1 is set, existing reservation CANNOT submit programming jobs!
        with self.store._lock:
            self.store._mark_recovery_blocked_locked("pynq_z2", reason="Restart uncertainty", now_s=datetime.now(timezone.utc).isoformat(), set_done=True)
            self.store._conn.commit()
        with self.assertRaises(ServerStoreError) as c_prog:
            self.store.create_remote_job(job_id="blk-prog", user=self.user, board_id="pynq_z2", filename="a.bit", bitstream_path="n/a", size_bytes=1, sha256="a" * 64, fpga_part="xc7z020clg400-1")
        self.assertEqual(c_prog.exception.code, "board_dirty")

        # New reservation on a recovery_blocked board is unconditionally rejected with enforce_dirty_state=False!
        self.store.release_board("pynq_z2", self.user)
        with self.assertRaises(ServerStoreError) as c_res:
            self.store.reserve_board("pynq_z2", self.user)
        self.assertEqual(c_res.exception.code, "board_dirty")
        self.assertEqual(self.store.get_board("pynq_z2")["display_status"], "CLEANUP REQUIRED")

    def test_11_12_17_18_19_register_never_preserves_clean_and_timeout_settles_offline_gw(self) -> None:
        self._seed_verified_clean("pynq_z2", gw_id="gw-1", boot_id="boot-1")
        self._seed_verified_clean("lattice_ecp5_versa_01", gw_id="gw-2", boot_id="boot-2")
        t = threading.Thread(target=self.server.serve_forever, daemon=True)
        t.start()
        try:
            port = self.server.server_address[1]
            self.server.begin_startup_reconciliation(timeout_seconds=0.35)
            # gw-1 connects & registers WITH matching boot_id -> P2.3a still marks pynq_z2 recovery_blocked=1!
            ws = connect_ws(f"ws://127.0.0.1:{port}/ws/gateway", headers={"Authorization": f"Bearer {self.gw1_tok}"}, timeout=5.0)
            try:
                # Missing boot_id rejected cleanly.
                ws.send_json({"type": "register", "gateway_id": "gw-1", "boards": []})
                bad = ws.recv_json(timeout=2.0)
                self.assertEqual(bad.get("error"), "missing_gateway_boot_id")

                ws.send_json({"type": "register", "gateway_id": "gw-1", "gateway_boot_id": "boot-1", "boards": []})
                reg = ws.recv_json(timeout=2.0)
                self.assertEqual(reg["type"], "registered")
                self.assertEqual(reg["board_reconcile_results"]["pynq_z2"], "marked_dirty")
                self.assertTrue(reg["server_reconciling"])  # gw-2 still pending!
                bp = self.store.get_board("pynq_z2")
                self.assertTrue(bp["recovery_blocked"])
                self.assertEqual(bp["reconciliation_state"], "done")
                self.assertIsNone(bp["last_clean_boot_id"])

                # Duplicate register does not regress settled board.
                ws.send_json({"type": "register", "gateway_id": "gw-1", "gateway_boot_id": "boot-1", "boards": []})
                reg2 = ws.recv_json(timeout=2.0)
                self.assertEqual(reg2["board_reconcile_results"], {})
            finally:
                ws.close()

            # gw-2 stays offline -> 0.35s timeout settles lattice and clears global gate!
            time.sleep(0.6)
            self.assertFalse(self.server.is_reconciling())
            bl = self.store.get_board("lattice_ecp5_versa_01")
            self.assertTrue(bl["recovery_blocked"])
            self.assertEqual(bl["reconciliation_state"], "done")
            self.assertEqual(self.store.count_pending_reconciliation_boards(), 0)
            aud = self.store._conn.execute("SELECT action FROM audit_log WHERE action='startup_reconciliation_timeout'").fetchone()
            self.assertIsNotNone(aud)
        finally:
            self.server.shutdown()
            t.join(timeout=2.0)

    def test_13_14_15_strict_cleaned_validation_for_recovery_blocked(self) -> None:
        # Pin a serial in physical_slots so check (5) is exercised.
        now = datetime.now(timezone.utc).isoformat()
        with self.store._lock:
            self.store._conn.execute(
                """
                INSERT INTO physical_slots (slot_id, gateway_id, display_name, board_family, configuration_profile, ftdi_serial, supported_targets_json, capabilities_json, supported_programming_methods_json, enabled, programming_enabled, updated_at)
                VALUES ('pynq_z2','gw-1','PYNQ','pynq_z2','pynq_z2','PYNQSER1','[]','[]','[]',1,1,?)
                """,
                (now,),
            )
            self.store._mark_recovery_blocked_locked("pynq_z2", reason="test_block", now_s=now, set_done=True)
            self.store._conn.commit()
        cid = str(self.store.get_board("pynq_z2")["cleanup_cycle_id"])

        def run_cln(jid: str, *, boot_id: Optional[str], result: dict, expect_ok: bool) -> dict:
            with self.store._lock:
                self.store._conn.execute(
                    "UPDATE boards SET maintenance_mode=0, maintenance_note=NULL WHERE board_id='pynq_z2'"
                )
                self.store._mark_recovery_blocked_locked("pynq_z2", reason=f"blk-{jid}", now_s=now, set_done=True)
                self.store._conn.commit()
            case_cid = str(self.store.get_board("pynq_z2")["cleanup_cycle_id"])
            ikey = self._insert_job(jid, "pynq_z2", "gw-1", jtype="cleanup", status="verifying_clean", dispatched=True, cycle_id=case_cid, boot_id=boot_id)
            got = self.store.update_job_from_gateway(
                "gw-1", jid, status="cleaned", idempotency_key=ikey, board_id="pynq_z2",
                cleanup_cycle_id=case_cid, expected_job_type="cleanup", result=result,
            )
            self.assertEqual(got, expect_ok, jid)
            return self.store.get_board("pynq_z2")

        # 13a. Missing boot_id & missing board_identity -> rejected (False), quarantined, never idle, recovery_blocked STAYS 1!
        b1 = run_cln("c-miss-1", boot_id=None, result={"status": "cleaned", "verification": {"verified": True}}, expect_ok=False)
        self.assertTrue(b1["recovery_blocked"])
        self.assertTrue(b1["dirty_flag"])
        self.assertEqual(b1["cleanup_state"], "quarantined")
        self.assertIsNone(b1["last_cleaned_at"])
        self.assertIsNone(b1["last_cleanup_job_id"])
        self.assertIsNone(b1["last_clean_boot_id"])
        self.assertEqual(self.store.get_remote_job("c-miss-1", viewer=self.admin)["error_code"], "cleanup_identity_invalid")
        self.assertIsNotNone(self.store._conn.execute("SELECT 1 FROM audit_log WHERE action='cleanup_missing_identity_evidence' AND resource_id='c-miss-1'").fetchone())

        # 15a. Wrong serial -> rejected (False), quarantined, recovery_blocked STAYS 1!
        b2 = run_cln("c-bad-ser", boot_id="boot-1", result={"status": "cleaned", "verification": {"verified": True}, "board_identity": {"ftdi_serial": "WRONG"}}, expect_ok=False)
        self.assertTrue(b2["recovery_blocked"])
        self.assertEqual(b2["cleanup_state"], "quarantined")
        self.assertIsNone(b2["last_cleaned_at"])

        # 15b. Mismatched result gateway_boot_id -> rejected (False), quarantined, recovery_blocked STAYS 1!
        b3 = run_cln("c-bad-boot", boot_id="boot-1", result={"status": "cleaned", "gateway_boot_id": "boot-other", "verification": {"verified": True}, "board_identity": {"ftdi_serial": "PYNQSER1"}}, expect_ok=False)
        self.assertTrue(b3["recovery_blocked"])
        self.assertEqual(b3["cleanup_state"], "quarantined")

        # 14. Complete valid evidence -> clears recovery_blocked=0 and persists last_clean_*!
        b4 = run_cln("c-valid", boot_id="boot-1", result={"status": "cleaned", "gateway_boot_id": "boot-1", "verification": {"verified": True}, "board_identity": {"ftdi_serial": "PYNQSER1", "usb_path": "usb-0:1.1"}}, expect_ok=True)
        self.assertFalse(b4["recovery_blocked"])
        self.assertIsNone(b4["recovery_reason"])
        self.assertEqual(b4["last_clean_boot_id"], "boot-1")
        self.assertEqual(b4["last_clean_serial"], "PYNQSER1")
        self.assertEqual(b4["last_clean_usb_path"], "usb-0:1.1")

        # 15c. Wrong gateway / board / cycle rejected outright.
        with self.store._lock:
            self.store._mark_recovery_blocked_locked("pynq_z2", reason="test_block2", now_s=now, set_done=True)
            self.store._conn.commit()
        cid2 = str(self.store.get_board("pynq_z2")["cleanup_cycle_id"])
        ik2 = self._insert_job("c-bad-gw", "pynq_z2", "gw-1", jtype="cleanup", status="verifying_clean", dispatched=True, cycle_id=cid2, boot_id="boot-1")
        self.assertFalse(self.store.update_job_from_gateway("gw-2", "c-bad-gw", status="cleaned", idempotency_key=ik2, board_id="pynq_z2", cleanup_cycle_id=cid2, expected_job_type="cleanup", result={"status": "cleaned", "verification": {"verified": True}, "board_identity": {"ftdi_serial": "PYNQSER1"}}))
        self.assertTrue(self.store.get_board("pynq_z2")["recovery_blocked"])

    def test_16_fault_injection_rollback_and_nonzero_startup_exit(self) -> None:
        self._insert_job("fj-1", "pynq_z2", "gw-1", jtype="program", status="programming", dispatched=True, boot_id="boot-1")

        def _boom() -> int:
            raise RuntimeError("p23a_fault")

        with self.store._lock:
            self.store._conn.create_function("boom_p23a", 0, _boom)
            self.store._conn.execute("CREATE TRIGGER fail_p23a BEFORE UPDATE ON boards WHEN NEW.reconciliation_state='pending' BEGIN SELECT boom_p23a(); END;")
            self.store._conn.commit()
        with self.assertRaises(sqlite3.OperationalError):
            self.server.begin_startup_reconciliation(timeout_seconds=5.0)
        self.assertFalse(self.store._conn.in_transaction)
        self.assertTrue(self.server.is_reconciling())
        self.assertEqual(self.store.drain_pending_cleanup_jobs(), [])
        self.assertEqual(self.store.drain_pending_program_cancels(), [])
        self.assertEqual(self.store.get_remote_job("fj-1", viewer=self.admin)["status"], "programming")

        # Verify server.main exits non-zero when startup reconciliation raises.
        ddir = self.tmp / "main_fail"
        s2 = CentralStore(ddir / "central.db", bitstreams_dir=ddir / "bs")
        s2.provision_gateway("gw-1", "G")
        s2._conn.execute("INSERT INTO boards (board_id, gateway_id, display_name, fpga_part, operational_status, programming_state, updated_at) VALUES ('b1','gw-1','B1','xc7z020clg400-1','offline','idle','2026-01-01')")
        s2._conn.execute("CREATE TRIGGER fail_main BEFORE UPDATE ON boards WHEN NEW.reconciliation_state='pending' BEGIN SELECT RAISE(FAIL, 'boom'); END;")
        s2._conn.commit()
        s2.close()
        rc = server_main.main(["--host", "127.0.0.1", "--port", "0", "--data-dir", str(ddir)])
        self.assertEqual(rc, 1)

    def test_production_defaults_unchanged(self) -> None:
        reg = load_baseline_registry()
        self.assertEqual(len(reg), 7)
        for spec in reg.values():
            self.assertFalse(spec.auto_cleanup_supported)
            self.assertEqual(spec.physical_validation_status, PhysicalValidationStatus.PENDING)
        s = self.store.get_platform_settings()
        self.assertFalse(s["enforce_dirty_state"])
        self.assertEqual(s["enforce_dirty_state_targets"], [])
        self.assertEqual(s["startup_reconcile_timeout_seconds"], 30)


if __name__ == "__main__":
    unittest.main()
