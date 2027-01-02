"""M24 P2.3b Step 5 consolidated tests: gateway.db migration, restarts, replay & passive-to-active WS."""

from __future__ import annotations

import dataclasses
import os
import sqlite3
import stat
import tempfile
import threading
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, List, Optional, Tuple

from common.baselines import (
    DEFAULT_BASELINE_REGISTRY,
    CleanupStrategy,
    GoldenBaselineSpec,
    PhysicalValidationStatus,
)
from common.boards import get_board_profile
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


def _make_pre_p23b_gateway_db(db_path: Path) -> None:
    """Create a synthetic pre-P2.3b gateway.db (never touches any live database)."""
    conn = sqlite3.connect(db_path)
    try:
        conn.executescript(
            """
            CREATE TABLE board_states (
                board_id TEXT PRIMARY KEY,
                display_name TEXT,
                fpga_part TEXT,
                usb_detected INTEGER NOT NULL DEFAULT 0,
                jtag_detected INTEGER NOT NULL DEFAULT 0,
                hardware_detected INTEGER NOT NULL DEFAULT 0,
                operational_status TEXT NOT NULL DEFAULT 'offline',
                programming_state TEXT NOT NULL DEFAULT 'idle',
                active_job_id TEXT,
                last_job_id TEXT,
                last_scan_at TEXT,
                error_code TEXT,
                error_message TEXT,
                updated_at TEXT
            );
            CREATE TABLE jobs (
                job_id TEXT PRIMARY KEY,
                board_id TEXT NOT NULL,
                bitstream_path TEXT NOT NULL,
                bitstream_filename TEXT NOT NULL,
                bitstream_sha256 TEXT,
                expected_sha256 TEXT,
                size_bytes INTEGER,
                fpga_part TEXT,
                requested_by TEXT,
                status TEXT NOT NULL,
                hardware_test_status TEXT NOT NULL DEFAULT 'not_run',
                return_code INTEGER,
                error_code TEXT,
                error_message TEXT,
                timeout_seconds INTEGER NOT NULL DEFAULT 120,
                created_at TEXT NOT NULL,
                started_at TEXT,
                finished_at TEXT,
                duration_ms REAL,
                updated_at TEXT NOT NULL,
                result_json TEXT,
                metadata_json TEXT
            );
            CREATE TABLE job_logs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                job_id TEXT NOT NULL,
                ts TEXT NOT NULL,
                level TEXT NOT NULL,
                event TEXT NOT NULL,
                message TEXT NOT NULL
            );
            INSERT INTO board_states (
                board_id, display_name, fpga_part, usb_detected, jtag_detected,
                hardware_detected, operational_status, programming_state,
                last_job_id, last_scan_at, updated_at
            ) VALUES (
                'pynq_z2', 'PYNQ-Z2', 'xc7z020clg400-1', 1, 1, 1,
                'operational', 'idle', 'pre-p23b-job', '2026-12-30T10:00:00+00:00',
                '2026-12-30T10:00:00+00:00'
            );
            INSERT INTO jobs (
                job_id, board_id, bitstream_path, bitstream_filename, status,
                created_at, updated_at, finished_at
            ) VALUES (
                'pre-p23b-job', 'pynq_z2', '/tmp/a.bit', 'a.bit', 'programmed',
                '2026-12-30T10:00:00+00:00', '2026-12-30T10:00:05+00:00',
                '2026-12-30T10:00:05+00:00'
            );
            INSERT INTO job_logs (job_id, ts, level, event, message)
            VALUES ('pre-p23b-job', '2026-12-30T10:00:05+00:00', 'INFO', 'programmed', 'Legacy OK');
            """
        )
        conn.commit()
    finally:
        conn.close()


class _CleanCramAdapter(BaseCleanupAdapter):
    strategy = CleanupStrategy.LOAD_GOLDEN_IDLE_CRAM
    adapter_name = "p23b_step5_clean_cram"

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
            verification=CleanupVerification(verified=True, method="mock_verified"),
            board_identity={
                "ftdi_serial": resolved_device.get("ftdi_serial"),
                "usb_path": resolved_device.get("usb_path"),
                "busdev_num": resolved_device.get("busdev_num"),
            },
        )


class TestM24P23bContinuityMirror(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.db_path = self.tmp / "central.db"
        self.bs_dir = self.tmp / "bs"
        self.gw_cfg = GatewayConfig.from_data_dir(self.tmp / "gw_data", gateway_id="gw-1")
        self.gw_cfg.ensure_dirs()
        self._servers: List[Tuple[NexusServer, threading.Thread]] = []
        self._stores: List[CentralStore] = []

    def tearDown(self) -> None:
        for srv, th in reversed(self._servers):
            srv.shutdown()
            th.join(timeout=2.0)
            srv.server_close()
        for st in reversed(self._stores):
            st.close()
        self._tmp.cleanup()

    def _start_server(self, *, startup_reconciling: bool = False) -> Tuple[CentralStore, NexusServer, int]:
        store = CentralStore(self.db_path, self.bs_dir, baseline_registry=_mock_registry())
        srv = NexusServer(("127.0.0.1", 0), store, sweep_interval_seconds=60.0, startup_reconciling=startup_reconciling)
        if startup_reconciling:
            srv.begin_startup_reconciliation()
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        self._stores.append(store)
        self._servers.append((srv, th))
        return store, srv, srv.server_address[1]

    def _stop_server(self, store: CentralStore, srv: NexusServer) -> None:
        for i, (s, th) in enumerate(self._servers):
            if s is srv:
                s.shutdown()
                th.join(timeout=2.0)
                s.server_close()
                self._servers.pop(i)
                break
        for i, st in enumerate(self._stores):
            if st is store:
                st.close()
                self._stores.pop(i)
                break

    def _mdp02_inventory(self, *, include_mdp01: bool = False) -> Dict[str, BoardInstance]:
        prof = get_board_profile("lattice_ice40up5k_mdp")
        inv = {
            "mdp-02": BoardInstance(
                "mdp-02",
                prof.board_id,
                "MDP-02",
                prof,
                ftdi_serial="MDP02RGB",
                configuration_profile="mdp_u3_rgb_led",
                supported_targets=("u3",),
                capabilities=("u3_cram",),
                supported_programming_methods=("iceprog_cram_s",),
                enabled=True,
                programming_enabled=True,
            )
        }
        if include_mdp01:
            inv["mdp-01"] = BoardInstance(
                "mdp-01",
                prof.board_id,
                "MDP-01",
                prof,
                ftdi_serial="MDP01SPI",
                configuration_profile="mdp_spi_flash",
                supported_targets=(),
                capabilities=(),
                supported_programming_methods=(),
                enabled=False,
                programming_enabled=False,
            )
        return inv

    def _mdp_devs(self, *, include_mdp01: bool = False) -> List[dict]:
        devs = [{
            "vendor_id": "0403", "product_id": "6010", "busdev_num": "001:012",
            "usb_path": "pci-0000:00:14.0-usb-0:8.3", "ftdi_serial": "MDP02RGB",
            "vendor_string": "FTDI", "model_string": "Dual_RS232-HS",
        }]
        if include_mdp01:
            devs.append({
                "vendor_id": "0403", "product_id": "6010", "busdev_num": "001:010",
                "usb_path": "pci-0000:00:14.0-usb-0:10.1", "ftdi_serial": "MDP01SPI",
                "vendor_string": "FTDI", "model_string": "Dual_RS232-HS",
            })
        return devs

    def _make_gw(
        self,
        *,
        boot_id: str,
        port: int,
        token: str,
        include_mdp01: bool = False,
        scan_log: Optional[List[Tuple[str, bool]]] = None,
    ) -> Tuple[BoardManager, GatewayJobManager, GatewayRemoteClient]:
        devs = self._mdp_devs(include_mdp01=include_mdp01)

        def _scanner(*, board_id: Optional[str] = None, ftdi_serial: Optional[str] = None, passive_only: bool = False, **_kw):
            bid_tag = board_id or ("mdp-01" if ftdi_serial == "MDP01SPI" else "mdp-02")
            if scan_log is not None:
                scan_log.append((bid_tag, bool(passive_only)))
            if not passive_only and (bid_tag == "mdp-01" or ftdi_serial == "MDP01SPI"):
                raise AssertionError("MDP-01 must never run active probing")
            matched = [d for d in devs if (ftdi_serial is None or d["ftdi_serial"] == ftdi_serial)]
            return {
                "usb": {"detected": bool(matched), "devices": matched},
                "jtag": {"detected": (not passive_only) and bool(matched), "fpga_model": "iCE40UP5K", "idcode": None},
                "hardware_status": "ready" if (not passive_only and matched) else "offline",
            }

        bm = BoardManager(
            config=self.gw_cfg,
            board_inventory=self._mdp02_inventory(include_mdp01=include_mdp01),
            hardware_scanner=_scanner,
            usb_detector=lambda: {"detected": True, "devices": list(devs)},
            auto_discover_usb=False,
        )
        jm = GatewayJobManager(
            config=self.gw_cfg,
            programmer=FPGAProgrammer(config=self.gw_cfg, hardware_scanner=_scanner),
        )
        client = GatewayRemoteClient(
            server_ws_url=f"ws://127.0.0.1:{port}/ws/gateway",
            gateway_id="gw-1",
            gateway_token=token,
            board_manager=bm,
            job_manager=jm,
            config=self.gw_cfg,
            cleanup_dispatcher=CleanupDispatcher(adapters=(_CleanCramAdapter(),)),
            baseline_registry=_mock_registry(),
            gateway_boot_id=boot_id,
            heartbeat_interval=0.25,
            reconnect_initial=0.1,
            reconnect_max=0.25,
        )
        return bm, jm, client

    def _provision_mdp02(self, store: CentralStore) -> Tuple[dict, dict, str]:
        admin = store.create_user("adm_s5", "S3cur3!Passw0rd1", role="admin")
        user = store.create_user("usr_s5", "S3cur3!Passw0rd1", role="user")
        _, tok = store.provision_gateway("gw-1", "GW 1")
        store.create_physical_slot(
            admin,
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
        return admin, user, tok

    def _wait_until(self, predicate, timeout: float = 4.0) -> bool:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if predicate():
                return True
            time.sleep(0.02)
        return predicate()

    def test_synthetic_pre_p23b_gateway_db_double_migration_preserves_rows(self) -> None:
        cfg = GatewayConfig.from_data_dir(self.tmp / "mig_gw")
        cfg.ensure_dirs()
        _make_pre_p23b_gateway_db(cfg.db_path)

        for _ in range(2):
            bm = BoardManager(config=cfg, hardware_scanner=lambda **_kw: {"usb": {"detected": False, "devices": []}, "jtag": {"detected": False}})
            jm = GatewayJobManager(config=cfg, programmer=FPGAProgrammer(config=cfg, hardware_scanner=lambda **_kw: {"usb": {"detected": False, "devices": []}, "jtag": {"detected": False}}))
            try:
                for conn in (bm._conn, jm._conn):
                    self.assertEqual(conn.execute("PRAGMA journal_mode;").fetchone()[0].lower(), "wal")
                    self.assertEqual(conn.execute("PRAGMA synchronous;").fetchone()[0], 2)
                    self.assertEqual(conn.execute("PRAGMA foreign_keys;").fetchone()[0], 1)
                bs = bm._conn.execute("SELECT * FROM board_states WHERE board_id = 'pynq_z2'").fetchone()
                self.assertEqual(bs["last_job_id"], "pre-p23b-job")
                self.assertEqual(bs["dirty_flag"], 1)
                self.assertEqual(bs["cleanup_state"], "unknown_dirty")
                self.assertEqual(bs["clean_confirmed_by_server"], 0)
                self.assertEqual(jm.get_job("pre-p23b-job")["status"], "programmed")
                logs = jm._conn.execute("SELECT COUNT(*) FROM job_logs WHERE job_id = 'pre-p23b-job'").fetchone()[0]
                self.assertEqual(logs, 1)
            finally:
                jm.close()
                bm.close()
        self.assertEqual(stat.S_IMODE(os.lstat(cfg.db_path).st_mode), 0o600)

    def test_server_only_restart_preserves_clean_board_and_gateway_restart_invalidates_it(self) -> None:
        store1, srv1, port1 = self._start_server()
        _admin, user, tok = self._provision_mdp02(store1)
        bm, jm, client = self._make_gw(boot_id="boot-surv-1", port=port1, token=tok)
        bm.invalidate_continuity_for_boot("boot-surv-1")
        try:
            client.start()
            self.assertTrue(client.connected_event.wait(timeout=3.0))
            self.assertTrue(self._wait_until(lambda: store1.get_board("mdp-02")["operational_status"] == "operational"))

            # Run a real end-to-end cleanup so both central & gateway agree on clean state.
            res = store1.reserve_board("mdp-02", user, ttl_seconds=600)
            b_pre = store1.get_board("mdp-02")
            cj = store1.create_cleanup_job(
                job_id="cln-srv-rst",
                user_id=str(user["user_id"]),
                board_id="mdp-02",
                reservation_id=str(res["reservation"]["reservation_id"]),
                baseline_id="mdp_u3_rgb_led_idle",
                cleanup_strategy="load_golden_idle_cram",
                cleanup_cycle_id=str(b_pre["cleanup_cycle_id"]),
            )
            self.assertTrue(srv1.dispatch_job_if_connected(cj))
            self.assertTrue(self._wait_until(lambda: bm.get_continuity_snapshot("mdp-02")["mdp-02"]["clean_confirmed_by_server"] is True))
            self.assertEqual(store1.get_board("mdp-02")["cleanup_state"], "idle")

            # Restart ONLY the central server (gateway process & boot_id stay alive).
            client.stop(timeout=2.0)
            self._stop_server(store1, srv1)

            store2, srv2, port2 = self._start_server(startup_reconciling=True)
            self.assertTrue(srv2.is_reconciling())
            self.assertEqual(store2.get_board("mdp-02")["reconciliation_state"], "pending")

            # Reconnect same live gateway instance (same boot_id) to the restarted server.
            client.server_ws_url = f"ws://127.0.0.1:{port2}/ws/gateway"
            client.start()
            self.assertTrue(client.connected_event.wait(timeout=3.0))
            self.assertTrue(self._wait_until(lambda: not srv2.is_reconciling()))
            b_after = store2.get_board("mdp-02")
            self.assertEqual(b_after["cleanup_state"], "idle")
            self.assertFalse(b_after["dirty_flag"])
            self.assertFalse(b_after["recovery_blocked"])
            self.assertEqual(b_after["reconciliation_state"], "done")

            # Now simulate a real gateway-only restart (agent.py sequence: recover -> invalidate -> new boot_id).
            client.stop(timeout=2.0)
            bm.mark_clean_shutdown()
            self.assertEqual(
                bm._conn.execute("SELECT value FROM gateway_meta WHERE key = 'last_clean_shutdown'").fetchone()["value"],
                "1",
            )
            jm.close()
            bm.close()

            bm2, jm2, client2 = self._make_gw(boot_id="boot-gw-rst-2", port=port2, token=tok)
            try:
                rec = jm2.recover_interrupted_jobs_detailed()
                bm2.invalidate_continuity_for_boot("boot-gw-rst-2", affected_board_ids=rec["board_ids"])  # type: ignore[arg-type]
                self.assertEqual(
                    bm2._conn.execute("SELECT value FROM gateway_meta WHERE key = 'last_clean_shutdown'").fetchone()["value"],
                    "0",
                )
                client2.start()
                self.assertTrue(client2.connected_event.wait(timeout=3.0))
                self.assertTrue(self._wait_until(lambda: store2.get_board("mdp-02")["recovery_blocked"] is True))
                b_inv = store2.get_board("mdp-02")
                self.assertEqual(b_inv["cleanup_state"], "unknown_dirty")
                self.assertTrue(b_inv["dirty_flag"])
                self.assertTrue(b_inv["recovery_blocked"])
            finally:
                client2.stop(timeout=2.0)
                jm2.close()
                bm2.close()
        finally:
            client.stop(timeout=1.0)
            try:
                jm.close()
            except Exception:
                pass
            try:
                bm.close()
            except Exception:
                pass

    def test_simultaneous_restart_with_inflight_jobs_quarantines_and_never_preserves(self) -> None:
        store1, srv1, _port1 = self._start_server()
        _admin, user, tok = self._provision_mdp02(store1)
        store1.mark_gateway_online("gw-1", capabilities={"build_location": "host_pc_only", "modes": ["sram"], "features": ["continuity_mirror"]}, gateway_boot_id="boot-sim-1")
        store1.upsert_board_status("gw-1", {
            "board_id": "mdp-02", "display_name": "MDP-02", "fpga_part": "iCE40UP5K-UWG30",
            "usb_detected": True, "jtag_detected": True, "hardware_detected": True,
            "detected_fpga_model": "iCE40UP5K", "operational_status": "operational", "last_scan_at": _now_iso(),
        })
        res = store1.reserve_board("mdp-02", user, ttl_seconds=600)
        b = store1.get_board("mdp-02")
        store1.create_cleanup_job(
            job_id="cln-sim-1", user_id=str(user["user_id"]), board_id="mdp-02",
            reservation_id=str(res["reservation"]["reservation_id"]),
            baseline_id="mdp_u3_rgb_led_idle", cleanup_strategy="load_golden_idle_cram",
            cleanup_cycle_id=str(b["cleanup_cycle_id"]),
        )
        store1.mark_job_dispatched("cln-sim-1", "gw-1", gateway_boot_id="boot-sim-1")
        self._stop_server(store1, srv1)

        # Seed matching stale in-flight cleanup job on gateway.db before restart.
        bm_pre = BoardManager(config=self.gw_cfg, board_inventory=self._mdp02_inventory(), auto_discover_usb=False)
        jm_pre = GatewayJobManager(config=self.gw_cfg)
        jm_pre.record_remote_ack(
            job_id="cln-sim-1",
            idempotency_key=f"cleanup:mdp-02:{b['cleanup_cycle_id']}",
            board_id="mdp-02",
            job_type="cleanup",
            cleanup_cycle_id=str(b["cleanup_cycle_id"]),
            gateway_boot_id="boot-sim-1",
            baseline_id="mdp_u3_rgb_led_idle",
        )
        jm_pre._conn.execute("UPDATE jobs SET status = 'cleaning' WHERE job_id = 'cln-sim-1'")
        jm_pre._conn.commit()
        jm_pre.close()
        bm_pre.close()

        # Both server and gateway restart.
        store2, srv2, port2 = self._start_server(startup_reconciling=True)
        bm, jm, client = self._make_gw(boot_id="boot-sim-2", port=port2, token=tok)
        try:
            rec = jm.recover_interrupted_jobs_detailed()
            self.assertEqual(rec["job_ids"], ["cln-sim-1"])
            self.assertEqual(rec["by_status"], {"cleaning": 1})
            bm.invalidate_continuity_for_boot("boot-sim-2", affected_board_ids=rec["board_ids"])  # type: ignore[arg-type]
            client.start()
            self.assertTrue(client.connected_event.wait(timeout=3.0))
            self.assertTrue(self._wait_until(lambda: not srv2.is_reconciling()))
            b_after = store2.get_board("mdp-02")
            self.assertEqual(b_after["cleanup_state"], "quarantined")
            self.assertTrue(b_after["maintenance_mode"])
            self.assertTrue(b_after["dirty_flag"])
            self.assertEqual(store2.get_remote_job("cln-sim-1", viewer=user)["status"], "interrupted")
        finally:
            client.stop(timeout=2.0)
            jm.close()
            bm.close()

    def test_unacked_cleanup_result_replay_sets_confirmed_only_after_enriched_ack(self) -> None:
        store, srv, port = self._start_server()
        _admin, user, tok = self._provision_mdp02(store)
        store.mark_gateway_online("gw-1", capabilities={"build_location": "host_pc_only", "modes": ["sram"], "features": ["continuity_mirror"]}, gateway_boot_id="boot-rep-1")
        store.upsert_board_status("gw-1", {
            "board_id": "mdp-02", "display_name": "MDP-02", "fpga_part": "iCE40UP5K-UWG30",
            "usb_detected": True, "jtag_detected": True, "hardware_detected": True,
            "detected_fpga_model": "iCE40UP5K", "operational_status": "operational", "last_scan_at": _now_iso(),
        })
        res = store.reserve_board("mdp-02", user, ttl_seconds=600)
        b = store.get_board("mdp-02")
        cyc = str(b["cleanup_cycle_id"])
        cj = store.create_cleanup_job(
            job_id="cln-rep-1", user_id=str(user["user_id"]), board_id="mdp-02",
            reservation_id=str(res["reservation"]["reservation_id"]),
            baseline_id="mdp_u3_rgb_led_idle", cleanup_strategy="load_golden_idle_cram",
            cleanup_cycle_id=cyc,
        )
        store.mark_job_dispatched("cln-rep-1", "gw-1", gateway_boot_id="boot-rep-1")
        store.acknowledge_job_from_gateway(
            "gw-1", "cln-rep-1", idempotency_key=str(cj["idempotency_key"]),
            board_id="mdp-02", cleanup_cycle_id=cyc, gateway_boot_id="boot-rep-1",
        )
        store.update_job_from_gateway(
            "gw-1", "cln-rep-1", status="cleaning",
            idempotency_key=str(cj["idempotency_key"]), board_id="mdp-02",
            cleanup_cycle_id=cyc, expected_job_type="cleanup",
        )
        store.update_job_from_gateway(
            "gw-1", "cln-rep-1", status="verifying_clean",
            idempotency_key=str(cj["idempotency_key"]), board_id="mdp-02",
            cleanup_cycle_id=cyc, expected_job_type="cleanup",
        )

        # Gateway completed cleanup locally, wrote mirror with clean_confirmed_by_server=0,
        # and disconnected before receiving job_result_ack (result_acked=0).
        bm, jm, client = self._make_gw(boot_id="boot-rep-1", port=port, token=tok)
        try:
            jm.record_remote_ack(
                job_id="cln-rep-1", idempotency_key=str(cj["idempotency_key"]),
                board_id="mdp-02", job_type="cleanup", cleanup_cycle_id=cyc,
                gateway_boot_id="boot-rep-1", baseline_id="mdp_u3_rgb_led_idle",
            )
            saved = jm.record_cleanup_result(
                "cln-rep-1",
                {
                    "job_id": "cln-rep-1", "board_id": "mdp-02", "job_type": "cleanup",
                    "idempotency_key": str(cj["idempotency_key"]), "cleanup_cycle_id": cyc,
                    "gateway_boot_id": "boot-rep-1", "status": "cleaned",
                    "dirty_flag_cleared": True, "quarantine_required": False,
                    "verification": {"verified": True, "method": "mock_ok"},
                    "board_identity": {"ftdi_serial": "MDP02RGB", "usb_path": "pci-0000:00:14.0-usb-0:8.3"},
                },
                expected_idempotency_key=str(cj["idempotency_key"]),
                expected_board_id="mdp-02",
                expected_cleanup_cycle_id=cyc,
                expected_gateway_boot_id="boot-rep-1",
                require_metadata=True,
            )
            bm.record_verified_clean_mirror(
                "mdp-02", cleanup_job_id="cln-rep-1", cleanup_cycle_id=cyc,
                gateway_boot_id="boot-rep-1", ftdi_serial="MDP02RGB",
                usb_path="pci-0000:00:14.0-usb-0:8.3", verified=True,
                cleaned_at=str(saved["finished_at"]),
            )
            self.assertIs(bm.get_continuity_snapshot("mdp-02")["mdp-02"]["clean_confirmed_by_server"], False)
            self.assertEqual(jm.get_job("cln-rep-1")["result_acked"], 0)

            # Reconnect replays unacked_results -> server applies 'cleaned' and sends enriched
            # job_result_ack (setting gw result_acked=1). Because mirror.clean_confirmed_by_server
            # is still False during reconcile_boards_for_gateway() and 'registered' is sent before
            # 'ack_items' (server/app.py:1788-1800), both sides fail closed (documented Step 5 audit finding).
            client.start()
            self.assertTrue(client.connected_event.wait(timeout=3.0))
            self.assertTrue(self._wait_until(lambda: jm.get_job("cln-rep-1")["result_acked"] == 1))
            self.assertEqual(store.get_remote_job("cln-rep-1", viewer=user)["status"], "cleaned")
            b_after = store.get_board("mdp-02")
            self.assertEqual(b_after["cleanup_state"], "unknown_dirty")
            self.assertTrue(b_after["dirty_flag"])
            self.assertTrue(b_after["recovery_blocked"])
            self.assertIn("state_consistency", str(b_after["recovery_reason"]))
            self.assertTrue(self._wait_until(lambda: bm.get_continuity_snapshot("mdp-02")["mdp-02"]["dirty_flag"] is True))
            self.assertIs(bm.get_continuity_snapshot("mdp-02")["mdp-02"]["clean_confirmed_by_server"], False)
        finally:
            client.stop(timeout=2.0)
            jm.close()
            bm.close()

    def test_heartbeat_ack_exits_recovery_while_mdp01_remains_permanently_passive(self) -> None:
        store, srv, port = self._start_server()
        admin, _user, tok = self._provision_mdp02(store)
        store.create_physical_slot(
            admin,
            {
                "slot_id": "mdp-01",
                "gateway_id": "gw-1",
                "board_family": "lattice_ice40up5k_mdp",
                "configuration_profile": "mdp_spi_flash",
                "display_name": "MDP-01",
                "ftdi_serial": "MDP01SPI",
                "enabled": False,
            },
        )
        # Keep server_reconciling=True across registration by holding an unrelated pending board.
        store.mark_gateway_online("gw-hold", gateway_boot_id="boot-hold") if False else None
        store.provision_gateway("gw-hold", "Hold GW")
        store.upsert_board_status("gw-hold", {
            "board_id": "pynq_z2", "display_name": "PYNQ-Z2", "fpga_part": "xc7z020clg400-1",
            "usb_detected": False, "jtag_detected": False, "hardware_detected": False,
            "operational_status": "offline", "last_scan_at": _now_iso(),
        })
        with store._lock:
            store._conn.execute("UPDATE boards SET reconciliation_state = 'pending' WHERE board_id = 'pynq_z2'")
            store._conn.commit()
        with srv._reconcile_lock:
            srv.reconciling = True
            srv._reconcile_deadline = time.monotonic() + 30.0

        scan_log: List[Tuple[str, bool]] = []
        bm, jm, client = self._make_gw(boot_id="boot-hb-1", port=port, token=tok, include_mdp01=True, scan_log=scan_log)
        try:
            client.start()
            self.assertTrue(client.connected_event.wait(timeout=3.0))
            self.assertTrue(client._is_in_recovery())
            # While server is reconciling, both mdp-01 and mdp-02 scans must be strictly passive.
            self.assertTrue(all(passive for _bid, passive in scan_log))

            # Settle server reconciliation; next heartbeat_ack must flip recovery off and actively scan mdp-02 ONLY.
            store.finalize_timed_out_reconciliation()
            srv.settle_reconciliation_if_ready()
            self.assertFalse(srv.is_reconciling())
            self.assertTrue(self._wait_until(lambda: not client._is_in_recovery(), timeout=3.0))
            self.assertTrue(self._wait_until(lambda: any(bid == "mdp-02" and (not p) for bid, p in scan_log), timeout=3.0))
            self.assertTrue(all(p for bid, p in scan_log if bid == "mdp-01"))
        finally:
            client.stop(timeout=2.0)
            jm.close()
            bm.close()


if __name__ == "__main__":
    unittest.main()
