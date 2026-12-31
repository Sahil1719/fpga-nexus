"""M24 P2.3a post-audit safety hardening regression tests (findings F1-F10)."""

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
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, Optional

from common.baselines import DEFAULT_BASELINE_REGISTRY, CleanupState, GoldenBaselineSpec, PhysicalValidationStatus
from common.jobs import JobType, build_idempotency_key
from common.ws import connect_ws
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
            return resp.status, json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        raw = exc.read().decode("utf-8")
        exc.close()
        return exc.code, json.loads(raw)


class TestM24P23ASafetyHardening(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.reg = _mock_registry(enabled_ids={"pynq_z2_idle", "lattice_ecp5_versa_idle", "ice40up5k_mdp_u3_idle"})
        self.store = CentralStore(self.tmp / "central.db", bitstreams_dir=self.tmp / "bs", baseline_registry=self.reg)
        self.server = NexusServer(("127.0.0.1", 0), self.store, sweep_interval_seconds=60.0, startup_reconciling=False)
        self.admin = self.store.create_user("adm_h", "S3cur3!Passw0rd1", role="admin")
        self.user = self.store.create_user("alice_h", "S3cur3!Passw0rd1", role="user")
        self.adm_tok = self.store.login("adm_h", "S3cur3!Passw0rd1")["token"]
        usr_login = self.store.login("alice_h", "S3cur3!Passw0rd1")
        self.usr_tok = usr_login["token"]
        self.usr_sid = str(usr_login["session_id"])
        _, self.gw1_tok = self.store.provision_gateway("gw-1", "GW 1")
        _, self.gw2_tok = self.store.provision_gateway("gw-2", "GW 2")
        self.store.mark_gateway_online("gw-1", capabilities={"features": ["fifo_per_board", "job_ack", "idempotency"]}, gateway_boot_id="boot-1")
        self.store.mark_gateway_online("gw-2", capabilities={"features": ["fifo_per_board", "job_ack", "idempotency"]}, gateway_boot_id="boot-2")
        self._add_board("gw-1", "pynq_z2", "xc7z020clg400-1", "xc7z020")
        self.store.create_physical_slot(
            self.admin,
            {
                "slot_id": "mdp_ser",
                "gateway_id": "gw-1",
                "board_family": "lattice_ice40up5k_mdp",
                "display_name": "MDP Ser",
                "configuration_profile": "mdp_u3_rgb_led",
                "ftdi_serial": "MDP02RGB",
                "usb_path": "pci-0000:00:14.0-usb-0:8.3",
                "enabled": True,
                "configuration_verified": True,
            },
        )
        self._add_board("gw-1", "mdp_ser", "ice40up5k-sg48", "ice40up5k", cfg="mdp_u3_rgb_led")
        self.store.create_physical_slot(
            self.admin,
            {
                "slot_id": "mdp_path",
                "gateway_id": "gw-1",
                "board_family": "lattice_ice40up5k_mdp",
                "display_name": "MDP Path",
                "configuration_profile": "mdp_u3_rgb_led",
                "ftdi_serial": None,
                "usb_path": "pci-0000:00:14.0-usb-0:10.1",
                "enabled": True,
                "configuration_verified": True,
            },
        )
        self._add_board("gw-1", "mdp_path", "ice40up5k-sg48", "ice40up5k", cfg="mdp_u3_rgb_led")

    def tearDown(self) -> None:
        self.server.server_close()
        self.store.close()
        self._tmp.cleanup()

    def _add_board(self, gw_id: str, bid: str, part: str, model: str, cfg: Optional[str] = None) -> None:
        payload = {
            "board_id": bid,
            "display_name": bid,
            "fpga_part": part,
            "usb_detected": True,
            "jtag_detected": True,
            "hardware_detected": True,
            "detected_fpga_model": model,
            "operational_status": "operational",
            "last_scan_at": datetime.now(timezone.utc).isoformat(),
        }
        if cfg:
            payload["configuration_profile"] = cfg
        self.store.upsert_board_status(gw_id, payload)

    def _new_verifying_cleanup(
        self,
        jid: str,
        bid: str,
        *,
        gw_id: str = "gw-1",
        boot_id: Optional[str] = "boot-1",
        recovery_blocked: int = 0,
        part: str = "xc7z020clg400-1",
    ) -> tuple[str, str, str]:
        now = datetime.now(timezone.utc).isoformat()
        cid = f"cyc-{jid}-{time.monotonic_ns()}"
        rid = f"res-{jid}-{time.monotonic_ns()}"
        with self.store._lock:
            self.store._conn.execute(
                "UPDATE reservations SET status='released' WHERE board_id=? AND status IN ('active','releasing')",
                (bid,),
            )
            self.store._conn.execute(
                "INSERT INTO reservations (reservation_id, board_id, user_id, status, created_at, expires_at) VALUES (?, ?, ?, 'releasing', ?, ?)",
                (rid, bid, self.user["user_id"], now, now),
            )
            self.store._conn.execute(
                """UPDATE boards SET cleanup_cycle_id=?, cleanup_state='release_requested', dirty_flag=1,
                   recovery_blocked=?, maintenance_mode=0, maintenance_note=NULL,
                   last_cleaned_at=NULL, last_cleanup_job_id=NULL, last_clean_boot_id=NULL,
                   last_clean_serial=NULL, last_clean_usb_path=NULL, reconciliation_state='done'
                   WHERE board_id=?""",
                (cid, recovery_blocked, bid),
            )
            self.store._conn.commit()
        self.store.create_cleanup_job(
            job_id=jid,
            user_id=str(self.user["user_id"]),
            board_id=bid,
            reservation_id=rid,
            baseline_id="pynq_z2_idle",
            cleanup_strategy="cram_idle",
            cleanup_cycle_id=cid,
            fpga_part=part,
        )
        tx = self.store.mark_job_dispatched(jid, gw_id, gateway_boot_id=boot_id)
        if boot_id is None:
            with self.store._lock:
                self.store._conn.execute("UPDATE remote_jobs SET gateway_boot_id=NULL WHERE job_id=?", (jid,))
                self.store._conn.commit()
        self.assertTrue(tx["transitioned"], tx)
        ik = build_idempotency_key(JobType.CLEANUP.value, bid, cleanup_cycle_id=cid)
        self.assertTrue(self.store.acknowledge_job_from_gateway(gw_id, jid, idempotency_key=ik, board_id=bid, cleanup_cycle_id=cid, gateway_boot_id=boot_id)["accepted"])
        self.assertTrue(self.store.update_job_from_gateway(gw_id, jid, status="cleaning", idempotency_key=ik, board_id=bid, cleanup_cycle_id=cid, expected_job_type="cleanup"))
        self.assertTrue(self.store.update_job_from_gateway(gw_id, jid, status="verifying_clean", idempotency_key=ik, board_id=bid, cleanup_cycle_id=cid, expected_job_type="cleanup"))
        return cid, ik, rid

    def _assert_cleaned_rejected_fail_closed(self, jid: str, bid: str, rid: str, *, rb_expected: bool) -> None:
        b = self.store.get_board(bid)
        self.assertNotEqual(b["cleanup_state"], "idle", jid)
        self.assertTrue(b["dirty_flag"], jid)
        self.assertEqual(b["cleanup_state"], "quarantined", jid)
        self.assertIsNone(b["last_cleaned_at"], jid)
        self.assertIsNone(b["last_cleanup_job_id"], jid)
        self.assertIsNone(b["last_clean_boot_id"], jid)
        self.assertIsNone(b["last_clean_serial"], jid)
        self.assertIsNone(b["last_clean_usb_path"], jid)
        self.assertEqual(bool(b["recovery_blocked"]), rb_expected, jid)
        res_st = self.store._conn.execute("SELECT status FROM reservations WHERE reservation_id=?", (rid,)).fetchone()[0]
        self.assertEqual(res_st, "releasing", jid)
        j = self.store.get_remote_job(jid, viewer=self.admin)
        self.assertEqual(j["status"], "failed", jid)
        self.assertEqual(j["error_code"], "cleanup_identity_invalid", jid)
        aud = self.store._conn.execute(
            "SELECT details_json FROM audit_log WHERE action='cleanup_missing_identity_evidence' AND resource_id=?",
            (jid,),
        ).fetchone()
        self.assertIsNotNone(aud, jid)

    def test_f1_invalid_cleaned_evidence_matrix(self) -> None:
        self.store.update_platform_settings(self.admin, {"enforce_dirty_state": True})
        cases = [
            # (jid, bid, rb, job_boot, result, override_gw, override_bid, override_cyc)
            ("f1-bad-ser-0", "mdp_ser", 0, "boot-1", {"verification": {"verified": True}, "board_identity": {"ftdi_serial": "WRONG_999"}}, None, None, None),
            ("f1-bad-ser-1", "mdp_ser", 1, "boot-1", {"verification": {"verified": True}, "board_identity": {"ftdi_serial": "WRONG_999"}}, None, None, None),
            ("f1-bad-path-0", "mdp_path", 0, "boot-1", {"verification": {"verified": True}, "board_identity": {"usb_path": "pci-0000:00:14.0-usb-0:9.9"}}, None, None, None),
            ("f1-stale-boot-0", "pynq_z2", 0, "boot-old", {"verification": {"verified": True}, "board_identity": {"usb_path": "pci-0000:00:14.0-usb-0:1.1"}}, None, None, None),
            ("f1-miss-ident-0", "pynq_z2", 0, "boot-1", {"verification": {"verified": True}}, None, None, None),
            ("f1-miss-boot-1", "pynq_z2", 1, None, {"verification": {"verified": True}, "board_identity": {"usb_path": "pci-0000:00:14.0-usb-0:1.1"}}, None, None, None),
            ("f1-ctrl-ident-0", "mdp_ser", 0, "boot-1", {"verification": {"verified": True}, "board_identity": {"ftdi_serial": "MDP02RGB\x00"}}, None, None, None),
        ]
        for jid, bid, rb, jboot, res, _, _, _ in cases:
            cid, ik, rid = self._new_verifying_cleanup(jid, bid, boot_id=jboot, recovery_blocked=rb)
            ok = self.store.update_job_from_gateway(
                "gw-1", jid, status="cleaned", result=res, idempotency_key=ik,
                board_id=bid, cleanup_cycle_id=cid, expected_job_type="cleanup",
            )
            self.assertFalse(ok, jid)
            self._assert_cleaned_rejected_fail_closed(jid, bid, rid, rb_expected=bool(rb))

        # Wrong gateway / wrong board / wrong cycle rejected without mutating board.
        cid, ik, rid = self._new_verifying_cleanup("f1-meta", "mdp_ser", boot_id="boot-1", recovery_blocked=1)
        valid_res = {"verification": {"verified": True}, "gateway_boot_id": "boot-1", "board_identity": {"ftdi_serial": "MDP02RGB"}}
        self.assertFalse(self.store.update_job_from_gateway("gw-2", "f1-meta", status="cleaned", result=valid_res, idempotency_key=ik, board_id="mdp_ser", cleanup_cycle_id=cid, expected_job_type="cleanup"))
        self.assertFalse(self.store.update_job_from_gateway("gw-1", "f1-meta", status="cleaned", result=valid_res, idempotency_key=ik, board_id="pynq_z2", cleanup_cycle_id=cid, expected_job_type="cleanup"))
        self.assertFalse(self.store.update_job_from_gateway("gw-1", "f1-meta", status="cleaned", result=valid_res, idempotency_key=ik, board_id="mdp_ser", cleanup_cycle_id="wrong-cyc", expected_job_type="cleanup"))
        self.assertTrue(self.store.get_board("mdp_ser")["recovery_blocked"])

    def test_f2_quarantine_rotates_cycle_and_locks_out_cleaned(self) -> None:
        # 1. _quarantine_board_locked rotates cleanup_cycle_id and preserves recovery_blocked.
        cid1, ik1, rid1 = self._new_verifying_cleanup("f2-q1", "pynq_z2", boot_id="boot-1", recovery_blocked=1)
        now = datetime.now(timezone.utc).isoformat()
        with self.store._lock:
            self.store._quarantine_board_locked("pynq_z2", error_code="err_q", error_message="quarantined", now_s=now, close_reservation=False)
            self.store._conn.commit()
        cid_after = str(self.store.get_board("pynq_z2")["cleanup_cycle_id"])
        self.assertNotEqual(cid1, cid_after)
        ok = self.store.update_job_from_gateway(
            "gw-1", "f2-q1", status="cleaned",
            result={"verification": {"verified": True}, "gateway_boot_id": "boot-1", "board_identity": {"usb_path": "pci-0000:00:14.0-usb-0:1.1"}},
            idempotency_key=ik1, board_id="pynq_z2", cleanup_cycle_id=cid1, expected_job_type="cleanup",
        )
        self.assertFalse(ok)
        b = self.store.get_board("pynq_z2")
        self.assertEqual(b["cleanup_state"], "quarantined")
        self.assertTrue(b["dirty_flag"])
        self.assertTrue(b["recovery_blocked"])
        self.assertTrue(b["maintenance_mode"])
        self.assertEqual(self.store._conn.execute("SELECT status FROM reservations WHERE reservation_id=?", (rid1,)).fetchone()[0], "releasing")

        # 2. Same-cycle quarantined / cleanup_failed / maintenance_mode=1 reject CLEANED even if cycle matches.
        for label, cstate, maint in (("quar", "quarantined", 0), ("cfailed", "cleanup_failed", 0), ("maint", "verifying_clean", 1)):
            cid2, ik2, rid2 = self._new_verifying_cleanup(f"f2-{label}", "pynq_z2", boot_id="boot-1", recovery_blocked=1)
            with self.store._lock:
                self.store._conn.execute(
                    "UPDATE boards SET cleanup_state=?, maintenance_mode=?, maintenance_note='Hold' WHERE board_id='pynq_z2'",
                    (cstate, maint),
                )
                self.store._conn.commit()
            ok2 = self.store.update_job_from_gateway(
                "gw-1", f"f2-{label}", status="cleaned",
                result={"verification": {"verified": True}, "gateway_boot_id": "boot-1", "board_identity": {"usb_path": "pci-0000:00:14.0-usb-0:1.1"}},
                idempotency_key=ik2, board_id="pynq_z2", cleanup_cycle_id=cid2, expected_job_type="cleanup",
            )
            self.assertFalse(ok2, label)
            b2 = self.store.get_board("pynq_z2")
            self.assertEqual(b2["cleanup_state"], cstate, label)
            self.assertTrue(b2["dirty_flag"], label)
            self.assertTrue(b2["recovery_blocked"], label)
            self.assertEqual(self.store.get_remote_job(f"f2-{label}", viewer=self.admin)["error_code"], "cleanup_board_locked", label)
            self.assertEqual(self.store._conn.execute("SELECT status FROM reservations WHERE reservation_id=?", (rid2,)).fetchone()[0], "releasing", label)
            self.assertIsNotNone(self.store._conn.execute("SELECT 1 FROM audit_log WHERE action='cleanup_rejected_board_locked' AND resource_id=?", (f"f2-{label}",)).fetchone())

        # Disabling explicit maintenance after rejected CLEANED still cannot make board available (S4).
        self.store.set_board_maintenance(self.admin, "pynq_z2", enabled=False)
        bf = self.store.get_board("pynq_z2")
        self.assertEqual(bf["cleanup_state"], "unknown_dirty")
        self.assertTrue(bf["dirty_flag"])
        self.assertTrue(bf["recovery_blocked"])
        self.assertEqual(bf["availability"], "unavailable")
        self.assertEqual(bf["display_status"], "CLEANUP REQUIRED")
        self.assertEqual(self.store._conn.execute("SELECT status FROM reservations WHERE reservation_id=?", (rid2,)).fetchone()[0], "cancelled")

    def test_f3_startup_isolation_http_ws_and_store(self) -> None:
        self.store.update_platform_settings(self.admin, {"enforce_dirty_state": True})
        now = datetime.now(timezone.utc).isoformat()
        with self.store._lock:
            self.store._conn.execute(
                "INSERT INTO reservations (reservation_id, board_id, user_id, owner_session_id, status, created_at, expires_at) VALUES ('res-iso','pynq_z2',?,?,'active',?,?)",
                (self.user["user_id"], self.usr_sid, (datetime.now(timezone.utc) - timedelta(minutes=20)).isoformat(), (datetime.now(timezone.utc) - timedelta(minutes=5)).isoformat()),
            )
            self.store._conn.execute("UPDATE gateways SET status='online', last_heartbeat_at=? WHERE gateway_id='gw-1'", ((datetime.now(timezone.utc) - timedelta(seconds=999)).isoformat(),))
            self.store._conn.commit()
        t = threading.Thread(target=self.server.serve_forever, daemon=True)
        t.start()
        try:
            base = f"http://127.0.0.1:{self.server.server_address[1]}"
            self.server.begin_startup_reconciliation(timeout_seconds=30.0)

            # Read-only endpoints stay usable and DO NOT expire gateways/reservations or create cleanup jobs.
            st_h, body_h = _http_json(f"{base}/health")
            self.assertEqual(st_h, 200)
            self.assertTrue(body_h["reconciling"])
            st_b, _ = _http_json(f"{base}/api/v1/boards", token=self.usr_tok)
            st_g, _ = _http_json(f"{base}/api/v1/gateways", token=self.adm_tok)
            self.assertEqual(st_b, 200)
            self.assertEqual(st_g, 200)
            self.assertEqual(self.store._conn.execute("SELECT status FROM gateways WHERE gateway_id='gw-1'").fetchone()[0], "online")
            self.assertEqual(self.store._conn.execute("SELECT status FROM reservations WHERE reservation_id='res-iso'").fetchone()[0], "active")
            self.assertEqual(self.store._conn.execute("SELECT COUNT(*) FROM remote_jobs WHERE job_type='cleanup'").fetchone()[0], 0)

            # Mutating endpoints return 503 startup_reconciling.
            for method, path, body, tok in (
                ("POST", "/api/v1/boards/pynq_z2/scan", {}, self.adm_tok),
                ("POST", "/api/v1/jobs/fakejob/cancel", {}, self.adm_tok),
                ("POST", "/api/v1/admin/reservations/res-iso/cancel", {}, self.adm_tok),
                ("POST", "/api/v1/admin/boards/pynq_z2/maintenance", {"enabled": True}, self.adm_tok),
                ("POST", "/api/v1/admin/slots", {"slot_id": "s1"}, self.adm_tok),
                ("PATCH", "/api/v1/admin/slots/mdp_ser", {"enabled": False}, self.adm_tok),
                ("DELETE", "/api/v1/admin/slots/mdp_ser", None, self.adm_tok),
            ):
                code, payload = _http_json(f"{base}{path}", method, body, tok)
                self.assertEqual(code, 503, f"{method} {path}")
                self.assertEqual(payload["error"]["code"], "startup_reconciling", f"{method} {path}")

            # Pre-register heartbeat & board_status do NOT flip gateway online or alter boards.
            with self.store._lock:
                self.store._conn.execute("UPDATE gateways SET status='offline', active_boot_id=NULL WHERE gateway_id='gw-1'")
                self.store._conn.commit()
            ws = connect_ws(f"ws://127.0.0.1:{self.server.server_address[1]}/ws/gateway", headers={"Authorization": f"Bearer {self.gw1_tok}"}, timeout=5.0)
            try:
                ws.send_json({"type": "heartbeat"})
                hb = ws.recv_json(timeout=2.0)
                self.assertEqual(hb["type"], "heartbeat_ack")
                self.assertFalse(hb["registered"])
                self.assertEqual(self.store._conn.execute("SELECT status FROM gateways WHERE gateway_id='gw-1'").fetchone()[0], "offline")
                ws.send_json({"type": "board_status", "board": {"board_id": "pynq_z2", "fpga_part": "xc7z020clg400-1", "operational_status": "operational", "usb_detected": True}})
                time.sleep(0.05)
                self.assertEqual(self.store._conn.execute("SELECT operational_status FROM boards WHERE board_id='pynq_z2'").fetchone()[0], "operational")
            finally:
                ws.close()

            # logout & logout_all revoke auth sessions but defer reservation release and cleanup creation.
            st_lo, b_lo = _http_json(f"{base}/api/v1/auth/logout", "POST", {}, self.usr_tok)
            self.assertEqual(st_lo, 200)
            self.assertEqual(b_lo["releasing_boards"], [])
            self.assertEqual(self.store._conn.execute("SELECT status FROM reservations WHERE reservation_id='res-iso'").fetchone()[0], "active")
            self.assertEqual(self.store._conn.execute("SELECT COUNT(*) FROM remote_jobs WHERE job_type='cleanup'").fetchone()[0], 0)

            out_all = self.store.logout_all(str(self.user["user_id"]))
            self.assertTrue(out_all["reconciling_deferred"])
            self.assertEqual(out_all["releasing_boards"], [])
            self.assertEqual(self.store._conn.execute("SELECT status FROM reservations WHERE reservation_id='res-iso'").fetchone()[0], "active")
        finally:
            self.server.shutdown()
            t.join(timeout=2.0)

    def test_f4_boot_id_validation_and_no_silent_replacement(self) -> None:
        # Direct DB check rejects invalid boot_id.
        for bad in ("", "\x01\x02", "bad boot", "a" * 65):
            with self.assertRaises(ServerStoreError) as ctx:
                self.store.mark_gateway_online("gw-1", gateway_boot_id=bad)
            self.assertEqual(ctx.exception.code, "invalid_gateway_boot_id")

        t = threading.Thread(target=self.server.serve_forever, daemon=True)
        t.start()
        try:
            port = self.server.server_address[1]
            ws = connect_ws(f"ws://127.0.0.1:{port}/ws/gateway", headers={"Authorization": f"Bearer {self.gw1_tok}"}, timeout=5.0)
            try:
                for bad, exp in (
                    ("   ", "missing_gateway_boot_id"),
                    ("\x01\x02\x03", "invalid_gateway_boot_id"),
                    ("boot with spaces", "invalid_gateway_boot_id"),
                    ("b" * 65, "invalid_gateway_boot_id"),
                    (12345, "missing_gateway_boot_id"),
                ):
                    ws.send_json({"type": "register", "gateway_boot_id": bad, "boards": []})
                    r = ws.recv_json(timeout=2.0)
                    self.assertFalse(r.get("ok", True), repr(bad))
                    self.assertEqual(r.get("error"), exp, repr(bad))

                # Valid register on new socket with new boot_id succeeds and audits change.
                ws.send_json({"type": "register", "gateway_boot_id": "boot-conn-1", "boards": []})
                ok = ws.recv_json(timeout=2.0)
                self.assertEqual(ok["type"], "registered")
                self.assertEqual(self.store.get_gateway_active_boot_id("gw-1"), "boot-conn-1")
                self.assertIsNotNone(self.store._conn.execute("SELECT 1 FROM audit_log WHERE action='gateway_boot_id_changed' AND actor_id='gw-1'").fetchone())

                # Silent boot_id change on the same active socket MUST be rejected (drain slot_registry_sync if queued).
                ws.send_json({"type": "register", "gateway_boot_id": "boot-hijack", "boards": []})
                rep = ws.recv_json(timeout=2.0)
                while rep.get("type") == "slot_registry_sync":
                    rep = ws.recv_json(timeout=2.0)
                self.assertEqual(rep.get("ok"), False)
                self.assertEqual(rep.get("error"), "boot_id_change_on_active_connection")
                self.assertEqual(self.store.get_gateway_active_boot_id("gw-1"), "boot-conn-1")
                self.assertIsNotNone(self.store._conn.execute("SELECT 1 FROM audit_log WHERE action='register_boot_id_change_rejected'").fetchone())
            finally:
                ws.close()

            # Legitimate reconnect on a brand new connection accepts a new boot_id.
            ws2 = connect_ws(f"ws://127.0.0.1:{port}/ws/gateway", headers={"Authorization": f"Bearer {self.gw1_tok}"}, timeout=5.0)
            try:
                ws2.send_json({"type": "register", "gateway_boot_id": "boot-conn-2", "boards": []})
                ok2 = ws2.recv_json(timeout=2.0)
                self.assertEqual(ok2["type"], "registered")
                self.assertEqual(self.store.get_gateway_active_boot_id("gw-1"), "boot-conn-2")
            finally:
                ws2.close()
        finally:
            self.server.shutdown()
            t.join(timeout=2.0)

    def test_f5_cross_gateway_ownership_blocked_offline_and_explicit_reassign(self) -> None:
        with self.store._lock:
            self.store._conn.execute("UPDATE gateways SET status='offline' WHERE gateway_id='gw-1'")
            self.store._conn.execute("UPDATE boards SET reconciliation_state='pending', recovery_blocked=0 WHERE board_id='pynq_z2'")
            self.store._conn.commit()
        # gw-2 tries to hijack gw-1's offline pending board during register/upsert.
        self.store.upsert_board_status(
            "gw-2",
            {"board_id": "pynq_z2", "fpga_part": "xc7z020clg400-1", "operational_status": "operational", "usb_detected": True},
        )
        res2 = self.store.reconcile_boards_for_gateway_p23a("gw-2")
        self.assertEqual(res2["results"], {})
        b_row = self.store._conn.execute("SELECT gateway_id, reconciliation_state FROM boards WHERE board_id='pynq_z2'").fetchone()
        self.assertEqual(b_row["gateway_id"], "gw-1")
        self.assertEqual(b_row["reconciliation_state"], "pending")
        self.assertIsNotNone(self.store._conn.execute("SELECT 1 FROM audit_log WHERE action='board_hijack_blocked' AND resource_id='pynq_z2'").fetchone())

        # Reassignment blocked during reconciliation and for non-admins.
        with self.assertRaises(ServerStoreError) as c_na:
            self.store.admin_reassign_board_gateway(self.user, "pynq_z2", "gw-2")
        self.assertEqual(c_na.exception.status, 403)
        with self.assertRaises(ServerStoreError) as c_rec:
            self.store.admin_reassign_board_gateway(self.admin, "pynq_z2", "gw-2")
        self.assertEqual(c_rec.exception.code, "startup_reconciling")

        # After settling, explicit admin reassignment succeeds and marks recovery_blocked=1.
        self.store.finalize_timed_out_reconciliation()
        reassigned = self.store.admin_reassign_board_gateway(self.admin, "pynq_z2", "gw-2", reason="bench move")
        self.assertEqual(reassigned["gateway_id"], "gw-2")
        self.assertTrue(reassigned["recovery_blocked"])
        self.assertIsNotNone(self.store._conn.execute("SELECT 1 FROM audit_log WHERE action='board_gateway_reassigned' AND resource_id='pynq_z2'").fetchone())

    def test_f6_f7_f8_f9_recovery_dispatch_lock_and_state_guards(self) -> None:
        now = datetime.now(timezone.utc).isoformat()
        with self.store._lock:
            self.store._conn.execute("INSERT INTO reservations (reservation_id, board_id, user_id, status, created_at, expires_at) VALUES ('r-f6','pynq_z2',?,'active',?,?)", (self.user["user_id"], now, now))
            self.store._conn.execute(
                """INSERT INTO remote_jobs (
                    job_id, user_id, gateway_id, board_id, reservation_id, filename, bitstream_path,
                    size_bytes, sha256, fpga_part, status, job_type, idempotency_key,
                    dispatched_at, created_at, updated_at
                ) VALUES ('anom-f6', ?, 'gw-1', 'pynq_z2', 'r-f6', 'a.bit', '/tmp/a.bit',
                          10, ?, 'xc7z020clg400-1', 'queued', 'program', 'ik-anom-f6', ?, ?, ?)""",
                (self.user["user_id"], "1" * 64, now, now, now),
            )
            self.store._conn.execute("UPDATE boards SET programming_state='programming', maintenance_mode=0 WHERE board_id='mdp_path'")
            self.store._conn.commit()
        rec = self.store.recover_interrupted_jobs_on_startup()
        self.assertIn("anom-f6", rec["anomalous_queued"])
        self.assertIn("mdp_path", rec["orphan_programming_boards"])
        self.assertEqual(self.store.get_remote_job("anom-f6", viewer=self.admin)["error_code"], "server_restarted_anomalous_queued")
        self.assertEqual(self.store.get_board("mdp_path")["programming_state"], "idle")

        # F7: mark_job_dispatched rejects pending and (for program) recovery_blocked boards.
        with self.store._lock:
            self.store._conn.execute("UPDATE reservations SET status='released' WHERE board_id='pynq_z2'")
            self.store._conn.execute("INSERT INTO reservations (reservation_id, board_id, user_id, status, created_at, expires_at) VALUES ('r-f7','pynq_z2',?,'active',?,?)", (self.user["user_id"], now, now))
            self.store._conn.execute(
                """INSERT INTO remote_jobs (
                    job_id, user_id, gateway_id, board_id, reservation_id, filename, bitstream_path,
                    size_bytes, sha256, fpga_part, status, job_type, idempotency_key, created_at, updated_at
                ) VALUES ('p-f7', ?, 'gw-1', 'pynq_z2', 'r-f7', 'a.bit', '/tmp/a.bit',
                          10, ?, 'xc7z020clg400-1', 'queued', 'program', 'ik-p-f7', ?, ?)""",
                (self.user["user_id"], "2" * 64, now, now),
            )
            self.store._conn.commit()
        tx_pend = self.store.mark_job_dispatched("p-f7", "gw-1", gateway_boot_id="boot-1")
        self.assertFalse(tx_pend["transitioned"])
        self.assertEqual(tx_pend["reason"], "startup_reconciling")

        self.store.finalize_timed_out_reconciliation()
        tx_blk = self.store.mark_job_dispatched("p-f7", "gw-1", gateway_boot_id="boot-1")
        self.assertFalse(tx_blk["transitioned"])
        self.assertEqual(tx_blk["reason"], "recovery_blocked")

        # Cleanup job CAN still dispatch on a settled recovery_blocked=1 board.
        c_cid = str(self.store.get_board("pynq_z2")["cleanup_cycle_id"])
        self.store.create_cleanup_job(
            job_id="c-f7", user_id=str(self.user["user_id"]), board_id="pynq_z2",
            reservation_id="r-f7", baseline_id="pynq_z2_idle", cleanup_strategy="cram_idle",
            cleanup_cycle_id=c_cid, fpga_part="xc7z020clg400-1",
        )
        tx_cln = self.store.mark_job_dispatched("c-f7", "gw-1", gateway_boot_id="boot-1")
        self.assertTrue(tx_cln["transitioned"])

        # F9: set_board_cleanup_state IDLE rejected when recovery_blocked=1.
        with self.store._lock:
            self.store._conn.execute("UPDATE boards SET cleanup_state='verifying_clean' WHERE board_id='pynq_z2'")
            self.store._conn.commit()
        with self.assertRaises(ServerStoreError) as c_f9:
            self.store.set_board_cleanup_state("pynq_z2", CleanupState.IDLE, verified_clean=True, cleanup_job_id="c-f7")
        self.assertEqual(c_f9.exception.code, "recovery_blocked")

        # F8: pre-recovery audit failure still sets _reconcile_failed=True and keeps reconciling=True.
        orig_audit = self.store.audit

        def fail_start(at, ai, action, *a, **kw):
            if action == "startup_reconciliation_started":
                raise sqlite3.OperationalError("audit failed before recovery")
            return orig_audit(at, ai, action, *a, **kw)

        self.store.audit = fail_start  # type: ignore[method-assign]
        try:
            with self.assertRaises(sqlite3.OperationalError):
                self.server.begin_startup_reconciliation(timeout_seconds=10.0)
            self.assertTrue(self.server._reconcile_failed)
            self.assertTrue(self.server.is_reconciling())
        finally:
            self.store.audit = orig_audit  # type: ignore[method-assign]

    def test_f10_stale_cycle_cleaned_no_ack_no_dispatch_and_reconcile(self) -> None:
        cid, ik, _ = self._new_verifying_cleanup("f10-stale", "pynq_z2", boot_id="boot-1", recovery_blocked=1)
        self.store.mark_board_dirty("pynq_z2", reason="rotated")
        # Also test reconnect unacked_results path does NOT emit ack_job_ids for rejected stale CLEANED.
        rec = self.store.reconcile_gateway_jobs(
            "gw-1",
            gateway_boot_id="boot-1",
            unacked_results=[
                {
                    "job_id": "f10-stale",
                    "board_id": "pynq_z2",
                    "job_type": "cleanup",
                    "cleanup_cycle_id": cid,
                    "idempotency_key": ik,
                    "status": "cleaned",
                    "result": {"status": "cleaned", "gateway_boot_id": "boot-1", "verification": {"verified": True}, "board_identity": {"usb_path": "pci-0000:00:14.0-usb-0:1.1"}},
                }
            ],
        )
        self.assertNotIn("f10-stale", rec["ack_job_ids"])
        self.assertEqual(self.store.get_remote_job("f10-stale", viewer=self.admin)["status"], "failed")
        self.assertEqual(self.store.get_remote_job("f10-stale", viewer=self.admin)["error_code"], "cleanup_cycle_mismatch")
        self.assertTrue(self.store.get_board("pynq_z2")["recovery_blocked"])

        # Live WS path: stale CLEANED emits NO job_result_ack and calls dispatch_pending_cleanups 0 times.
        cid2, ik2, _ = self._new_verifying_cleanup("f10-ws", "pynq_z2", boot_id="boot-1", recovery_blocked=1)
        self.store.mark_board_dirty("pynq_z2", reason="rotated-ws")
        dispatch_calls = {"n": 0}
        orig_disp = self.server.dispatch_pending_cleanups

        def spy_disp() -> int:
            dispatch_calls["n"] += 1
            return orig_disp()

        self.server.dispatch_pending_cleanups = spy_disp  # type: ignore[method-assign]
        t = threading.Thread(target=self.server.serve_forever, daemon=True)
        t.start()
        try:
            ws = connect_ws(f"ws://127.0.0.1:{self.server.server_address[1]}/ws/gateway", headers={"Authorization": f"Bearer {self.gw1_tok}"}, timeout=5.0)
            try:
                ws.send_json({"type": "register", "gateway_boot_id": "boot-1", "boards": []})
                reg = ws.recv_json(timeout=2.0)
                while reg.get("type") != "registered":
                    reg = ws.recv_json(timeout=2.0)
                ws.send_json(
                    {
                        "type": "job_result",
                        "job_id": "f10-ws",
                        "board_id": "pynq_z2",
                        "job_type": "cleanup",
                        "cleanup_cycle_id": cid2,
                        "idempotency_key": ik2,
                        "result": {"status": "cleaned", "gateway_boot_id": "boot-1", "verification": {"verified": True}, "board_identity": {"usb_path": "pci-0000:00:14.0-usb-0:1.1"}},
                    }
                )
                ws.send_json({"type": "heartbeat"})
                msg = ws.recv_json(timeout=2.0)
                while msg.get("type") == "slot_registry_sync":
                    msg = ws.recv_json(timeout=2.0)
                self.assertEqual(msg["type"], "heartbeat_ack")  # Proves no job_result_ack preceded it!
                self.assertEqual(dispatch_calls["n"], 0)
            finally:
                ws.close()
        finally:
            self.server.dispatch_pending_cleanups = orig_disp  # type: ignore[method-assign]
            self.server.shutdown()
            t.join(timeout=2.0)

    def test_s1_unregistered_ws_blocked_and_disconnect_preserves_active_gw(self) -> None:
        t = threading.Thread(target=self.server.serve_forever, daemon=True)
        t.start()
        try:
            port = self.server.server_address[1]
            # Establish legitimate registered gateway session first, then create active verifying_clean job.
            ws_good = connect_ws(f"ws://127.0.0.1:{port}/ws/gateway", headers={"Authorization": f"Bearer {self.gw1_tok}"}, timeout=5.0)
            try:
                ws_good.send_json({"type": "register", "gateway_boot_id": "boot-1", "boards": []})
                reg = ws_good.recv_json(timeout=2.0)
                while reg.get("type") != "registered":
                    reg = ws_good.recv_json(timeout=2.0)
                cid, ik, rid = self._new_verifying_cleanup("s1-cln", "pynq_z2", boot_id="boot-1", recovery_blocked=0)

                # Unregistered second socket sends all 5 privileged message types then disconnects.
                ws_bad = connect_ws(f"ws://127.0.0.1:{port}/ws/gateway", headers={"Authorization": f"Bearer {self.gw1_tok}"}, timeout=5.0)
                try:
                    ws_bad.send_json({"type": "job_ack", "job_id": "s1-cln", "idempotency_key": ik, "board_id": "pynq_z2", "cleanup_cycle_id": cid})
                    ws_bad.send_json({"type": "job_update", "job_id": "s1-cln", "status": "cleaning", "idempotency_key": ik, "board_id": "pynq_z2", "cleanup_cycle_id": cid, "job_type": "cleanup"})
                    ws_bad.send_json({"type": "job_result", "job_id": "s1-cln", "idempotency_key": ik, "board_id": "pynq_z2", "cleanup_cycle_id": cid, "job_type": "cleanup", "result": {"status": "cleaned", "gateway_boot_id": "boot-1", "verification": {"verified": True}, "board_identity": {"usb_path": "pci-0000:00:14.0-usb-0:1.1"}}})
                    ws_bad.send_json({"type": "unassigned_devices", "devices": [{"board_family": "evil"}]})
                    ws_bad.send_json({"type": "slot_registry_ack", "ok": True, "slot_count": 99})
                    ws_bad.send_json({"type": "heartbeat"})
                    hb = ws_bad.recv_json(timeout=2.0)
                    self.assertEqual(hb["type"], "heartbeat_ack")
                    self.assertFalse(hb["registered"])
                finally:
                    ws_bad.close()
                time.sleep(0.1)

                # Board, job, reservation, and active registered gateway remain completely unaffected.
                b = self.store.get_board("pynq_z2")
                self.assertEqual(b["cleanup_state"], "verifying_clean")
                self.assertTrue(b["dirty_flag"])
                self.assertEqual(self.store.get_remote_job("s1-cln", viewer=self.admin)["status"], "verifying_clean")
                self.assertEqual(self.store._conn.execute("SELECT status FROM reservations WHERE reservation_id=?", (rid,)).fetchone()[0], "releasing")
                self.assertEqual(self.store._conn.execute("SELECT status FROM gateways WHERE gateway_id='gw-1'").fetchone()[0], "online")
                ws_good.send_json({"type": "heartbeat"})
                hb_good = ws_good.recv_json(timeout=2.0)
                while hb_good.get("type") == "slot_registry_sync":
                    hb_good = ws_good.recv_json(timeout=2.0)
                self.assertEqual(hb_good["type"], "heartbeat_ack")
                self.assertNotIn("registered", hb_good)
                denied = self.store._conn.execute("SELECT COUNT(*) FROM audit_log WHERE action='ws_message_before_register'").fetchone()[0]
                self.assertGreaterEqual(denied, 5)
            finally:
                ws_good.close()
        finally:
            self.server.shutdown()
            t.join(timeout=2.0)

    def test_s2_s3_s4_quarantine_and_maintenance_consistency(self) -> None:
        # S2: admin_reassign_board_gateway preserves quarantined and cleanup_failed status, maintenance & recovery_blocked.
        for cstate in ("quarantined", "cleanup_failed"):
            with self.store._lock:
                self.store._conn.execute("UPDATE reservations SET status='released' WHERE board_id='pynq_z2' AND status IN ('active','releasing')")
                self.store._conn.execute(
                    "UPDATE boards SET gateway_id='gw-1', cleanup_state=?, dirty_flag=1, maintenance_mode=1, maintenance_note='Q', recovery_blocked=1, cleanup_error_json='{\"code\":\"q\"}' WHERE board_id='pynq_z2'",
                    (cstate,),
                )
                self.store._conn.commit()
            old_cyc = str(self.store.get_board("pynq_z2")["cleanup_cycle_id"])
            reassigned = self.store.admin_reassign_board_gateway(self.admin, "pynq_z2", "gw-2", reason="bench move")
            self.assertEqual(reassigned["gateway_id"], "gw-2")
            self.assertEqual(reassigned["cleanup_state"], cstate)
            self.assertTrue(reassigned["maintenance_mode"])
            self.assertTrue(reassigned["recovery_blocked"])
            self.assertNotEqual(reassigned["cleanup_cycle_id"], old_cyc)
            self.store.admin_reassign_board_gateway(self.admin, "pynq_z2", "gw-1", reason="back")

        # S3: release_board_with_cleanup on F1-quarantined board does NOT create a second cleanup job or close reservation as released.
        cid, ik, rid = self._new_verifying_cleanup("s3-f1", "mdp_ser", boot_id="boot-1", recovery_blocked=1)
        self.assertFalse(
            self.store.update_job_from_gateway(
                "gw-1", "s3-f1", status="cleaned",
                result={"verification": {"verified": True}, "board_identity": {"ftdi_serial": "WRONG"}},
                idempotency_key=ik, board_id="mdp_ser", cleanup_cycle_id=cid, expected_job_type="cleanup",
            )
        )
        cnt_before = self.store._conn.execute("SELECT COUNT(*) FROM remote_jobs WHERE board_id='mdp_ser' AND job_type='cleanup'").fetchone()[0]
        rel = self.store.release_board_with_cleanup("mdp_ser", self.user)
        cnt_after = self.store._conn.execute("SELECT COUNT(*) FROM remote_jobs WHERE board_id='mdp_ser' AND job_type='cleanup'").fetchone()[0]
        self.assertEqual(cnt_after, cnt_before)
        self.assertTrue(rel["idempotent"])
        self.assertIsNone(rel["cleanup_job"])
        self.assertEqual(self.store._conn.execute("SELECT status FROM reservations WHERE reservation_id=?", (rid,)).fetchone()[0], "releasing")
        bm = self.store.get_board("mdp_ser")
        self.assertEqual(bm["cleanup_state"], "quarantined")
        self.assertTrue(bm["maintenance_mode"])
        self.assertTrue(bm["recovery_blocked"])
        # Lifting maintenance on an already-quarantined board preserves quarantine & releasing reservation.
        self.store.set_board_maintenance(self.admin, "mdp_ser", enabled=False)
        bm2 = self.store.get_board("mdp_ser")
        self.assertEqual(bm2["cleanup_state"], "quarantined")
        self.assertEqual(self.store._conn.execute("SELECT status FROM reservations WHERE reservation_id=?", (rid,)).fetchone()[0], "releasing")

        # S4: maintenance lifted with stale verifying_clean/cleaning & no active job -> unknown_dirty, recovery_blocked, reservation cancelled, never available.
        for stale_st in ("release_requested", "cleaning", "verifying_clean"):
            now = datetime.now(timezone.utc).isoformat()
            rid_s4 = f"res-s4-{stale_st}"
            with self.store._lock:
                self.store._conn.execute("UPDATE reservations SET status='released' WHERE board_id='pynq_z2' AND status IN ('active','releasing')")
                self.store._conn.execute("INSERT INTO reservations (reservation_id, board_id, user_id, status, created_at, expires_at) VALUES (?, 'pynq_z2', ?, 'releasing', ?, ?)", (rid_s4, self.user["user_id"], now, now))
                self.store._conn.execute("UPDATE boards SET cleanup_state=?, dirty_flag=1, recovery_blocked=0, maintenance_mode=1, maintenance_note='Hold' WHERE board_id='pynq_z2'", (stale_st,))
                self.store._conn.commit()
            self.store.set_board_maintenance(self.admin, "pynq_z2", enabled=False)
            bs4 = self.store.get_board("pynq_z2")
            self.assertEqual(bs4["cleanup_state"], "unknown_dirty", stale_st)
            self.assertTrue(bs4["dirty_flag"], stale_st)
            self.assertTrue(bs4["recovery_blocked"], stale_st)
            self.assertNotEqual(bs4["availability"], "available", stale_st)
            self.assertEqual(bs4["display_status"], "CLEANUP REQUIRED", stale_st)
            self.assertEqual(self.store._conn.execute("SELECT status FROM reservations WHERE reservation_id=?", (rid_s4,)).fetchone()[0], "cancelled", stale_st)

    def test_s5_settings_gated_and_create_slot_blocks_gw_takeover(self) -> None:
        t = threading.Thread(target=self.server.serve_forever, daemon=True)
        t.start()
        try:
            base = f"http://127.0.0.1:{self.server.server_address[1]}"
            self.server.begin_startup_reconciliation(timeout_seconds=30.0)
            st, body = _http_json(f"{base}/api/v1/admin/settings", "PATCH", {"startup_reconcile_timeout_seconds": 10}, self.adm_tok)
            self.assertEqual(st, 503)
            self.assertEqual(body["error"]["code"], "startup_reconciling")
            self.assertEqual(self.store.get_platform_settings()["startup_reconcile_timeout_seconds"], 30)
        finally:
            self.server.shutdown()
            t.join(timeout=2.0)

        # Outside reconciliation, legitimate admin settings update works normally.
        self.store.finalize_timed_out_reconciliation()
        updated = self.store.update_platform_settings(self.admin, {"startup_reconcile_timeout_seconds": 45})
        self.assertEqual(updated["startup_reconcile_timeout_seconds"], 45)
        self.store.update_platform_settings(self.admin, {"startup_reconcile_timeout_seconds": 30})

        # create_physical_slot MUST reject overwriting an existing board's gateway ownership.
        self._add_board("gw-1", "existing_b", "ice40up5k-sg48", "ice40up5k")
        with self.assertRaises(ServerStoreError) as ctx:
            self.store.create_physical_slot(
                self.admin,
                {
                    "slot_id": "existing_b",
                    "gateway_id": "gw-2",
                    "board_family": "lattice_ice40up5k_mdp",
                    "display_name": "Takeover",
                    "configuration_profile": "mdp_u3_rgb_led",
                    "ftdi_serial": "MDP88TST",
                    "usb_path": "pci-0000:00:14.0-usb-0:9.8",
                    "enabled": False,
                },
            )
        self.assertEqual(ctx.exception.status, 409)
        self.assertEqual(ctx.exception.code, "board_gateway_mismatch")
        self.assertEqual(self.store.get_board("existing_b")["gateway_id"], "gw-1")

    def test_s6_raw_identity_validated_before_normalization(self) -> None:
        # Direct mark_gateway_online rejects trailing newline, CR, tab, null, leading space, non-str.
        for bad_boot in ("boot-1\n", "boot-1\r", "boot-1\t", "boot\x001", " boot-1", "\x01", 123, ["boot-1"]):
            with self.assertRaises(ServerStoreError) as ctx:
                self.store.mark_gateway_online("gw-1", gateway_boot_id=bad_boot)  # type: ignore[arg-type]
            self.assertEqual(ctx.exception.code, "invalid_gateway_boot_id", repr(bad_boot))

        # WS register rejects trailing newline/CR/tab/null/spaces/non-str BEFORE stripping.
        t = threading.Thread(target=self.server.serve_forever, daemon=True)
        t.start()
        try:
            ws = connect_ws(f"ws://127.0.0.1:{self.server.server_address[1]}/ws/gateway", headers={"Authorization": f"Bearer {self.gw1_tok}"}, timeout=5.0)
            try:
                for bad_boot in ("boot-1\n", "boot-1\r", "\tboot-1", "boot\x001", " boot-1", "boot-1 "):
                    ws.send_json({"type": "register", "gateway_boot_id": bad_boot, "boards": []})
                    resp = ws.recv_json(timeout=2.0)
                    self.assertFalse(resp.get("ok", True), repr(bad_boot))
                    self.assertEqual(resp.get("error"), "invalid_gateway_boot_id", repr(bad_boot))
            finally:
                ws.close()
        finally:
            self.server.shutdown()
            t.join(timeout=2.0)

        # CLEANED identity/boot fields reject trailing \n, \r, \t, \x00, spaces, non-strings BEFORE stripping.
        for label, bad_res in (
            ("nl_serial", {"verification": {"verified": True}, "gateway_boot_id": "boot-1", "board_identity": {"ftdi_serial": "MDP02RGB\n"}}),
            ("cr_serial", {"verification": {"verified": True}, "gateway_boot_id": "boot-1", "board_identity": {"ftdi_serial": "MDP02RGB\r"}}),
            ("tab_serial", {"verification": {"verified": True}, "gateway_boot_id": "boot-1", "board_identity": {"ftdi_serial": "\tMDP02RGB"}}),
            ("nul_serial", {"verification": {"verified": True}, "gateway_boot_id": "boot-1", "board_identity": {"ftdi_serial": "MDP02RGB\x00"}}),
            ("sp_serial", {"verification": {"verified": True}, "gateway_boot_id": "boot-1", "board_identity": {"ftdi_serial": "MDP02RGB "}}),
            ("nl_path", {"verification": {"verified": True}, "gateway_boot_id": "boot-1", "board_identity": {"ftdi_serial": "MDP02RGB", "usb_path": "pci-0000:00:14.0-usb-0:8.3\n"}}),
            ("nl_res_boot", {"verification": {"verified": True}, "gateway_boot_id": "boot-1\n", "board_identity": {"ftdi_serial": "MDP02RGB"}}),
            ("int_path", {"verification": {"verified": True}, "gateway_boot_id": "boot-1", "board_identity": {"ftdi_serial": "MDP02RGB", "usb_path": 99}}),
        ):
            cid, ik, rid = self._new_verifying_cleanup(f"s6-{label}", "mdp_ser", boot_id="boot-1", recovery_blocked=1)
            ok = self.store.update_job_from_gateway(
                "gw-1", f"s6-{label}", status="cleaned", result=bad_res,
                idempotency_key=ik, board_id="mdp_ser", cleanup_cycle_id=cid, expected_job_type="cleanup",
            )
            self.assertFalse(ok, label)
            self._assert_cleaned_rejected_fail_closed(f"s6-{label}", "mdp_ser", rid, rb_expected=True)

        # Valid exact formats still pass.
        cid_ok, ik_ok, _ = self._new_verifying_cleanup("s6-valid", "mdp_ser", boot_id="boot-1", recovery_blocked=1)
        self.assertTrue(
            self.store.update_job_from_gateway(
                "gw-1", "s6-valid", status="cleaned",
                result={"verification": {"verified": True}, "gateway_boot_id": "boot-1", "board_identity": {"ftdi_serial": "MDP02RGB", "usb_path": "pci-0000:00:14.0-usb-0:8.3"}},
                idempotency_key=ik_ok, board_id="mdp_ser", cleanup_cycle_id=cid_ok, expected_job_type="cleanup",
            )
        )
        self.assertFalse(self.store.get_board("mdp_ser")["recovery_blocked"])


if __name__ == "__main__":
    unittest.main()
