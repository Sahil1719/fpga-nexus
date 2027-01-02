"""M24 P2.3b Step 5 adversarial safety-hardening tests and read-only audit probes."""

from __future__ import annotations

import dataclasses
import json
import sqlite3
import tempfile
import threading
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional
from unittest import mock

from common.baselines import (
    DEFAULT_BASELINE_REGISTRY,
    CleanupStrategy,
    GoldenBaselineSpec,
    PhysicalValidationStatus,
)
from common.boards import get_board_profile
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
    CleanupVerification,
)
from gateway.services.job_manager import GatewayJobManager
from gateway.services.programmer import FPGAProgrammer
from gateway.services.remote_client import GatewayRemoteClient
from server.app import NexusServer
from server.db import CentralStore


def _mock_registry(enabled_ids: Optional[set[str]] = None) -> Dict[str, GoldenBaselineSpec]:
    en = enabled_ids or {"mdp_u3_rgb_led_idle", "pynq_z2_idle"}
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


def _caps() -> dict:
    return {
        "build_location": "host_pc_only",
        "modes": ["sram"],
        "features": ["fifo_per_board", "job_cancel", "board_scan", "usb_selector", "slot_registry", "job_ack", "idempotency", "continuity_mirror"],
    }


def _passive_board(board_id: str = "pynq_z2", *, usb_path: str = "pci-0000:00:14.0-usb-0:1.1", ftdi_serial: Optional[str] = None) -> dict:
    return {
        "board_id": board_id,
        "display_name": board_id,
        "fpga_part": "xc7z020clg400-1",
        "usb_detected": True,
        "jtag_detected": False,
        "hardware_detected": False,
        "operational_status": "offline",
        "programming_state": "idle",
        "error_state": None,
        "scan_mode": "passive",
        "passive_usb_verified": True,
        "usb_identity": {"ftdi_serial": ftdi_serial, "usb_path": usb_path, "busdev_num": "001:010"},
        "last_scan_at": _now_iso(),
    }


def _mirror(
    *,
    boot_id: str = "boot-h1",
    cycle_id: str = "cyc-h1",
    job_id: str = "cln-h1",
    cleaned_at: str = "2026-12-31T10:00:00+00:00",
    usb_path: Optional[str] = "pci-0000:00:14.0-usb-0:1.1",
    ftdi_serial: Optional[str] = None,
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
        "observed_ftdi_serial": ftdi_serial,
        "observed_usb_path": usb_path,
        "usb_detected": True,
        "ambiguous_usb": False,
        "mirror_updated_at": cleaned_at,
    }


class _SpyCramAdapter(BaseCleanupAdapter):
    strategy = CleanupStrategy.LOAD_GOLDEN_IDLE_CRAM
    adapter_name = "spy_cram"

    def __init__(self) -> None:
        self.calls = 0

    def cleanup(
        self,
        request: CleanupRequest,
        spec: GoldenBaselineSpec,
        *,
        resolved_device: dict,
        baselines_root: Optional[Path] = None,
    ) -> CleanupResult:
        self.calls += 1
        raise AssertionError("Adapter must not execute when dirty persistence fails")


class TestM24P23bSafetyHardening(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.store = CentralStore(self.tmp / "central.db", self.tmp / "bs", baseline_registry=_mock_registry())
        self.server = NexusServer(("127.0.0.1", 0), self.store, sweep_interval_seconds=60.0, startup_reconciling=False)
        self._ws_thread: Optional[threading.Thread] = None
        self.admin = self.store.create_user("adm_h", "S3cur3!Passw0rd1", role="admin")
        self.user = self.store.create_user("usr_h", "S3cur3!Passw0rd1", role="user")
        _, self.tok = self.store.provision_gateway("gw-1", "GW 1")
        self.store.mark_gateway_online("gw-1", capabilities=_caps(), gateway_boot_id="boot-h1")
        self.store.upsert_board_status("gw-1", {
            "board_id": "pynq_z2", "display_name": "PYNQ-Z2", "fpga_part": "xc7z020clg400-1",
            "usb_detected": True, "jtag_detected": True, "hardware_detected": True,
            "detected_fpga_model": "xc7z020", "operational_status": "operational", "last_scan_at": _now_iso(),
        })

    def tearDown(self) -> None:
        if self._ws_thread is not None:
            self.server.shutdown()
            self._ws_thread.join(timeout=2.0)
            self._ws_thread = None
        self.server.server_close()
        self.store.close()
        self._tmp.cleanup()

    def _start_ws(self) -> int:
        th = threading.Thread(target=self.server.serve_forever, daemon=True)
        th.start()
        self._ws_thread = th
        return self.server.server_address[1]

    def _seed_clean(self, board_id: str = "pynq_z2", *, boot_id: str = "boot-h1", job_id: str = "cln-h1", cycle_id: str = "cyc-h1", cleaned_at: str = "2026-12-31T10:00:00+00:00", state: str = "pending") -> None:
        with self.store._lock:
            self.store._conn.execute(
                """
                UPDATE boards
                SET cleanup_state='idle', dirty_flag=0, recovery_blocked=0, recovery_reason=NULL,
                    cleanup_cycle_id=?, last_cleaned_at=?, last_cleanup_job_id=?,
                    last_clean_boot_id=?, last_clean_serial=NULL, last_clean_usb_path='pci-0000:00:14.0-usb-0:1.1',
                    maintenance_mode=0, maintenance_note=NULL, cleanup_error_json=NULL,
                    reconciliation_state=?
                WHERE board_id=?
                """,
                (cycle_id, cleaned_at, job_id, boot_id, state, board_id),
            )
            self.store._conn.execute(
                """
                INSERT OR REPLACE INTO remote_jobs (
                    job_id, user_id, host_id, gateway_id, board_id, reservation_id,
                    filename, bitstream_path, size_bytes, sha256, fpga_part,
                    status, job_type, cleanup_baseline_id, cleanup_strategy,
                    cleanup_cycle_id, idempotency_key, gateway_boot_id, result_json,
                    created_at, updated_at, finished_at
                ) VALUES (?, ?, NULL, 'gw-1', ?, 'r1', 'cleanup', 'n/a', 0, ?, 'xc7z020clg400-1',
                          'cleaned', 'cleanup', 'pynq_z2_idle', 'load_golden_idle_cram',
                          ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    job_id, self.user["user_id"], board_id, "0" * 64, cycle_id,
                    build_idempotency_key(JobType.CLEANUP.value, board_id, cleanup_cycle_id=cycle_id),
                    boot_id, json.dumps({"status": "cleaned", "verification": {"verified": True}}),
                    cleaned_at, cleaned_at, cleaned_at,
                ),
            )
            self.store._conn.commit()

    def test_central_dirty_vs_local_clean_disagreement_fails_closed(self) -> None:
        self._seed_clean(state="done")
        # User submits a programming job -> central atomically marks board dirty BEFORE gateway runs.
        self.store.reserve_board("pynq_z2", self.user, ttl_seconds=600)
        self.store.create_remote_job(
            job_id="prog-disagree-1", user=self.user, board_id="pynq_z2",
            filename="bad.bit", bitstream_path="/tmp/bad.bit", size_bytes=16,
            sha256="b" * 64, fpga_part="xc7z020clg400-1",
        )
        self.store.update_job_from_gateway("gw-1", "prog-disagree-1", status="failed", error_code="invalid_bitstream_header")
        with self.store._lock:
            self.store._conn.execute("UPDATE boards SET reconciliation_state='pending' WHERE board_id='pynq_z2'")
            self.store._conn.commit()
        # Gateway mirror still claims clean (failed validation before before_mutate_callback).
        rec = self.store.reconcile_boards_for_gateway(
            "gw-1", gateway_boot_id="boot-h1",
            reported_boards=[_passive_board("pynq_z2")],
            board_continuity={"pynq_z2": _mirror()},
            job_reconcile={"recovered_board_ids": [], "active_board_ids": [], "job_continuity_issues": {}},
        )
        entry = rec["results"]["pynq_z2"]
        self.assertEqual(entry["outcome"], "marked_dirty")
        self.assertFalse(entry["checks"]["state_consistency"])
        self.assertFalse(entry["checks"]["job_continuity"])
        self.assertTrue(self.store.get_board("pynq_z2")["recovery_blocked"])

    def test_reconcile_boards_for_gateway_rolls_back_on_sqlite_error(self) -> None:
        self._seed_clean("pynq_z2", job_id="cln-rb-1", cycle_id="cyc-rb-1", state="pending")
        self.store.upsert_board_status("gw-1", {
            "board_id": "lattice_ecp5_versa_01", "display_name": "ECP5", "fpga_part": "LFE5UM5G-45F",
            "usb_detected": True, "jtag_detected": True, "hardware_detected": True,
            "detected_fpga_model": "LFE5UM5G-45F", "operational_status": "operational", "last_scan_at": _now_iso(),
        })
        self._seed_clean("lattice_ecp5_versa_01", job_id="cln-rb-2", cycle_id="cyc-rb-2", state="pending")
        before_pynq = self.store.get_board("pynq_z2")
        before_ecp = self.store.get_board("lattice_ecp5_versa_01")
        aud_before = self.store._conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0]

        orig_mark = self.store._mark_recovery_blocked_locked

        def _boom(bid, **kw):
            if bid == "lattice_ecp5_versa_01":
                raise sqlite3.OperationalError("injected_reconcile_failure")
            return orig_mark(bid, **kw)

        with mock.patch.object(self.store, "_mark_recovery_blocked_locked", side_effect=_boom):
            with self.assertRaises(sqlite3.OperationalError):
                self.store.reconcile_boards_for_gateway(
                    "gw-1", gateway_boot_id="boot-h1",
                    reported_boards=[], board_continuity={},
                )
        self.assertFalse(self.store._conn.in_transaction)
        self.assertEqual(self.store.get_board("pynq_z2")["reconciliation_state"], before_pynq["reconciliation_state"])
        self.assertEqual(self.store.get_board("lattice_ecp5_versa_01")["reconciliation_state"], before_ecp["reconciliation_state"])
        self.assertEqual(self.store.get_board("pynq_z2")["recovery_blocked"], before_pynq["recovery_blocked"])
        self.assertEqual(self.store._conn.execute("SELECT COUNT(*) FROM audit_log").fetchone()[0], aud_before)

    def test_audit_questions_q1_to_q4_documented_behavior(self) -> None:
        # M25.1 Finding D (Q1): missing mirror.observed_usb_path fails closed on Check #2.
        self._seed_clean(state="pending")
        m_q1 = _mirror()
        m_q1["observed_usb_path"] = None
        r_q1 = self.store.reconcile_boards_for_gateway(
            "gw-1", gateway_boot_id="boot-h1",
            reported_boards=[_passive_board("pynq_z2")],
            board_continuity={"pynq_z2": m_q1},
        )
        self.assertEqual(r_q1["results"]["pynq_z2"]["outcome"], "marked_dirty")
        self.assertFalse(r_q1["results"]["pynq_z2"]["checks"]["board_identity"])

        # M25.1 Finding E (Q2): post-clean terminal failed cleanup row fails closed on Check #4.
        self._seed_clean(job_id="cln-q2", cycle_id="cyc-q2", state="pending")
        with self.store._lock:
            self.store._conn.execute(
                """
                INSERT INTO remote_jobs (
                    job_id, user_id, host_id, gateway_id, board_id, reservation_id,
                    filename, bitstream_path, size_bytes, sha256, fpga_part,
                    status, job_type, cleanup_cycle_id, idempotency_key,
                    created_at, updated_at, finished_at
                ) VALUES ('cln-q2-fail', ?, NULL, 'gw-1', 'pynq_z2', 'r', 'cleanup', 'n/a', 0, ?, 'xc7z020clg400-1',
                          'failed', 'cleanup', 'cyc-q2-other', 'cleanup:pynq_z2:cyc-q2-other',
                          '2026-12-31T10:05:00+00:00', '2026-12-31T10:05:00+00:00', '2026-12-31T10:05:00+00:00')
                """,
                (self.user["user_id"], "0" * 64),
            )
            self.store._conn.commit()
        r_q2 = self.store.reconcile_boards_for_gateway(
            "gw-1", gateway_boot_id="boot-h1",
            reported_boards=[_passive_board("pynq_z2")],
            board_continuity={"pynq_z2": _mirror(job_id="cln-q2", cycle_id="cyc-q2")},
        )
        self.assertFalse(r_q2["results"]["pynq_z2"]["checks"]["job_continuity"])

        # M25.1 Finding C (Q3): Check #5 rejects non-ISO, non-string, naive ISO, and >300s clock skew.
        for bad_lca in ("not-a-date", 12345, None, "", "2026-12-31T10:00:00", "2026-12-31T10:05:01+00:00"):
            self._seed_clean(job_id="cln-q3", cycle_id="cyc-q3", state="pending")
            m_q3 = _mirror(job_id="cln-q3", cycle_id="cyc-q3", cleaned_at=bad_lca)  # type: ignore[arg-type]
            r_q3 = self.store.reconcile_boards_for_gateway(
                "gw-1", gateway_boot_id="boot-h1",
                reported_boards=[_passive_board("pynq_z2")],
                board_continuity={"pynq_z2": m_q3},
            )
            self.assertFalse(r_q3["results"]["pynq_z2"]["checks"]["state_consistency"], f"expected fail for {bad_lca!r}")
        # Within 300s skew (aware ISO) passes cleanly.
        self._seed_clean(job_id="cln-q3ok", cycle_id="cyc-q3ok", state="pending")
        r_q3_ok = self.store.reconcile_boards_for_gateway(
            "gw-1", gateway_boot_id="boot-h1",
            reported_boards=[_passive_board("pynq_z2")],
            board_continuity={"pynq_z2": _mirror(job_id="cln-q3ok", cycle_id="cyc-q3ok", cleaned_at="2026-12-31T10:04:00+00:00")},
        )
        self.assertTrue(r_q3_ok["results"]["pynq_z2"]["checks"]["state_consistency"])

        # Q4 (Finding F): Check #1 permits omitted gateway_id in mirror (authenticated socket) but rejects foreign gateway_id.
        self._seed_clean(job_id="cln-q4", cycle_id="cyc-q4", state="pending")
        m_foreign = _mirror(job_id="cln-q4", cycle_id="cyc-q4")
        m_foreign["gateway_id"] = "gw-other"
        r_q4 = self.store.reconcile_boards_for_gateway(
            "gw-1", gateway_boot_id="boot-h1",
            reported_boards=[_passive_board("pynq_z2")],
            board_continuity={"pynq_z2": m_foreign},
        )
        self.assertFalse(r_q4["results"]["pynq_z2"]["checks"]["gateway_identity"])

    def test_malformed_ws_continuity_payloads_and_boot_id_change_rejected(self) -> None:
        port = self._start_ws()
        ws = connect_ws(f"ws://127.0.0.1:{port}/ws/gateway", headers={"Authorization": f"Bearer {self.tok}"}, timeout=3.0)
        try:
            # Oversized (>256) board_continuity rejected.
            too_many = {f"b{i}": {} for i in range(257)}
            ws.send_json({
                "type": "register", "protocol_version": 2, "gateway_boot_id": "boot-ws-h",
                "gateway_started_at": _now_iso(), "capabilities": _caps(), "boards": [], "board_continuity": too_many,
            })
            self.assertIs(ws.recv_json(timeout=2.0)["ok"], False)

            # M25.1 Finding G: malformed board_continuity key or non-dict entry rejects the entire frame.
            self._seed_clean(boot_id="boot-ws-h", state="pending")
            ws.send_json({
                "type": "register", "protocol_version": 2, "gateway_boot_id": "boot-ws-h",
                "gateway_started_at": _now_iso(), "capabilities": _caps(),
                "boards": [_passive_board("pynq_z2")],
                "board_continuity": {
                    "pynq_z2": _mirror(boot_id="boot-ws-h"),
                    "bad\nkey": _mirror(boot_id="boot-ws-h"),
                },
            })
            bad_k = ws.recv_json(timeout=2.0)
            self.assertIs(bad_k["ok"], False)
            self.assertEqual(bad_k["error"], "invalid_board_continuity")

            ws.send_json({
                "type": "register", "protocol_version": 2, "gateway_boot_id": "boot-ws-h",
                "gateway_started_at": _now_iso(), "capabilities": _caps(),
                "boards": [_passive_board("pynq_z2")],
                "board_continuity": {"pynq_z2": "not-a-dict"},
            })
            bad_v = ws.recv_json(timeout=2.0)
            self.assertIs(bad_v["ok"], False)
            self.assertEqual(bad_v["error"], "invalid_board_continuity")

            # Naive gateway_started_at rejected (Finding C consistency).
            ws.send_json({
                "type": "register", "protocol_version": 2, "gateway_boot_id": "boot-ws-h",
                "gateway_started_at": "2026-12-31T10:00:00", "capabilities": _caps(),
                "boards": [], "board_continuity": {},
            })
            bad_ts = ws.recv_json(timeout=2.0)
            self.assertIs(bad_ts["ok"], False)
            self.assertEqual(bad_ts["error"], "invalid_gateway_started_at")

            # Corrupt int-for-bool clean_confirmed_by_server=1 fails closed on pynq_z2.
            ws.send_json({
                "type": "register", "protocol_version": 2, "gateway_boot_id": "boot-ws-h",
                "gateway_started_at": _now_iso(), "capabilities": _caps(),
                "boards": [_passive_board("pynq_z2")],
                "board_continuity": {
                    "pynq_z2": {**_mirror(boot_id="boot-ws-h"), "clean_confirmed_by_server": 1},
                },
            })
            reg = ws.recv_json(timeout=2.0)
            self.assertIs(reg["ok"], True)
            self.assertEqual(reg["board_reconcile_results"]["pynq_z2"]["outcome"], "marked_dirty")
            self.assertTrue(self.store.get_board("pynq_z2")["recovery_blocked"])

            # Attempt silent boot_id replacement on the same active connection -> rejected.
            ws.send_json({
                "type": "register", "protocol_version": 2, "gateway_boot_id": "boot-ws-HIJACK",
                "gateway_started_at": _now_iso(), "capabilities": _caps(),
                "boards": [], "board_continuity": {},
            })
            rej = ws.recv_json(timeout=2.0)
            self.assertIs(rej["ok"], False)
            self.assertEqual(rej["error"], "boot_id_change_on_active_connection")
            self.assertEqual(self.store.get_gateway_active_boot_id("gw-1"), "boot-ws-h")
        finally:
            ws.close()

    def test_dirty_state_persist_failed_over_live_ws_quarantines_without_adapter_call(self) -> None:
        self.store.create_physical_slot(
            self.admin,
            {
                "slot_id": "mdp-02", "gateway_id": "gw-1",
                "board_family": "lattice_ice40up5k_mdp",
                "configuration_profile": "mdp_u3_rgb_led",
                "display_name": "MDP-02", "ftdi_serial": "MDP02RGB", "enabled": True,
            },
        )
        port = self._start_ws()
        gw_cfg = GatewayConfig.from_data_dir(self.tmp / "gw_dbfail")
        gw_cfg.ensure_dirs()
        prof = get_board_profile("lattice_ice40up5k_mdp")
        devs = [{
            "vendor_id": "0403", "product_id": "6010", "busdev_num": "001:012",
            "usb_path": "pci-0000:00:14.0-usb-0:8.3", "ftdi_serial": "MDP02RGB",
            "vendor_string": "FTDI", "model_string": "Dual_RS232-HS",
        }]
        bm = BoardManager(
            config=gw_cfg,
            board_inventory={"mdp-02": BoardInstance("mdp-02", prof.board_id, "MDP-02", prof, ftdi_serial="MDP02RGB", configuration_profile="mdp_u3_rgb_led", enabled=True, programming_enabled=True)},
            hardware_scanner=lambda **_kw: {"usb": {"detected": True, "devices": devs}, "jtag": {"detected": True, "fpga_model": "iCE40UP5K", "idcode": None}, "hardware_status": "ready"},
            usb_detector=lambda: {"detected": True, "devices": devs},
            auto_discover_usb=False,
        )
        jm = GatewayJobManager(config=gw_cfg, programmer=FPGAProgrammer(config=gw_cfg, hardware_scanner=lambda **_kw: {"usb": {"detected": False, "devices": []}, "jtag": {"detected": False}}))
        spy = _SpyCramAdapter()
        client = GatewayRemoteClient(
            server_ws_url=f"ws://127.0.0.1:{port}/ws/gateway",
            gateway_id="gw-1", gateway_token=self.tok, board_manager=bm, job_manager=jm, config=gw_cfg,
            cleanup_dispatcher=CleanupDispatcher(adapters=(spy,)),
            baseline_registry=_mock_registry(),
            gateway_boot_id="boot-dbfail-ws", heartbeat_interval=60.0,
        )
        try:
            client.start()
            self.assertTrue(client.connected_event.wait(timeout=3.0))
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline and self.store.get_board("mdp-02")["operational_status"] != "operational":
                time.sleep(0.02)
            res = self.store.reserve_board("mdp-02", self.user, ttl_seconds=600)
            b = self.store.get_board("mdp-02")
            cj = self.store.create_cleanup_job(
                job_id="cln-dbfail-ws", user_id=str(self.user["user_id"]), board_id="mdp-02",
                reservation_id=str(res["reservation"]["reservation_id"]),
                baseline_id="mdp_u3_rgb_led_idle", cleanup_strategy="load_golden_idle_cram",
                cleanup_cycle_id=str(b["cleanup_cycle_id"]),
            )
            with mock.patch.object(bm, "mark_board_dirty_local", side_effect=sqlite3.OperationalError("disk_full")):
                self.assertTrue(self.server.dispatch_job_if_connected(cj))
                deadline = time.monotonic() + 3.0
                while time.monotonic() < deadline:
                    jrow = self.store.get_remote_job("cln-dbfail-ws", viewer=self.user)
                    if jrow["status"] in ("quarantined", "failed"):
                        break
                    time.sleep(0.02)
            self.assertEqual(spy.calls, 0)
            jrow = self.store.get_remote_job("cln-dbfail-ws", viewer=self.user)
            # CleanupDispatcher returns status='failed' with quarantine_required=True on dirty_state_persist_failed;
            # server quarantines the board with maintenance_mode=True.
            self.assertEqual(jrow["status"], "failed")
            self.assertEqual(jrow["error_code"], "dirty_state_persist_failed")
            self.assertIs(jrow["result"]["dirty_flag_cleared"], False)
            self.assertIs(jrow["result"]["quarantine_required"], True)
            b_after = self.store.get_board("mdp-02")
            self.assertEqual(b_after["cleanup_state"], "quarantined")
            self.assertTrue(b_after["maintenance_mode"])
        finally:
            client.stop(timeout=2.0)
            jm.close()
            bm.close()

    def test_audit_local_boot_invalidation_overwrites_local_quarantine_label_while_server_stays_locked(self) -> None:
        # M25.1 Finding B: local quarantined and cleanup_failed labels now survive gateway restarts
        # while dirty_flag remains True and all clean markers are cleared.
        gw_cfg = GatewayConfig.from_data_dir(self.tmp / "gw_qfind")
        gw_cfg.ensure_dirs()
        bm = BoardManager(config=gw_cfg, auto_discover_usb=False)
        try:
            bm.invalidate_continuity_for_boot("boot-qf-1")
            bm.mark_board_dirty_local("pynq_z2", cleanup_state="quarantined", mirror_boot_id="boot-qf-1", reason="lock")
            self.assertEqual(bm.get_continuity_snapshot("pynq_z2")["pynq_z2"]["cleanup_state"], "quarantined")
            bm.invalidate_continuity_for_boot("boot-qf-2")
            snap_q = bm.get_continuity_snapshot("pynq_z2")["pynq_z2"]
            self.assertEqual(snap_q["cleanup_state"], "quarantined")
            self.assertIs(snap_q["dirty_flag"], True)
            self.assertIs(snap_q["clean_confirmed_by_server"], False)

            with bm._lock:
                bm._conn.execute("UPDATE board_states SET cleanup_state = 'cleanup_failed' WHERE board_id = 'pynq_z2'")
                bm._conn.commit()
            bm.invalidate_continuity_for_boot("boot-qf-3")
            snap_f = bm.get_continuity_snapshot("pynq_z2")["pynq_z2"]
            self.assertEqual(snap_f["cleanup_state"], "cleanup_failed")
            self.assertIs(snap_f["dirty_flag"], True)
        finally:
            bm.close()


if __name__ == "__main__":
    unittest.main()
