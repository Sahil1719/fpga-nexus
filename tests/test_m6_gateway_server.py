"""Milestone 6 tests: Outbound TLS WSS gateway registration, heartbeat, status, reconnect, auth."""

from __future__ import annotations

import ssl
import tempfile
import threading
import time
import unittest
from pathlib import Path

from common.security import generate_self_signed_tls_cert
from common.ws import WebSocketError, connect_ws
from gateway.config import GatewayConfig
from gateway.services.board_manager import BoardManager
from gateway.services.job_manager import GatewayJobManager
from gateway.services.programmer import CommandResult, FPGAProgrammer
from gateway.services.remote_client import GatewayRemoteClient
from server.app import NexusServer
from server.db import CentralStore
from tests.test_m3_programmer import ready_scan


class TestMilestone6GatewayServer(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.cert = self.root / "server.crt"
        self.key = self.root / "server.key"
        generate_self_signed_tls_cert(self.cert, self.key, hostname="127.0.0.1")

        self.store = CentralStore(self.root / "central.db", self.root / "server_bits")
        _, self.gw_token = self.store.provision_gateway("gw-test-01", "Lab Gateway 1")
        self.server = NexusServer(
            ("127.0.0.1", 0), self.store, tls_cert=self.cert, tls_key=self.key, sweep_interval_seconds=60
        )
        self.port = self.server.server_address[1]
        self.srv_thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.srv_thread.start()

        self.gw_cfg = GatewayConfig(
            repo_root=self.root,
            data_dir=self.root / "gw_data",
            jobs_dir=self.root / "gw_data" / "jobs",
            locks_dir=self.root / "gw_data" / "locks",
            logs_dir=self.root / "gw_data" / "logs",
            db_path=self.root / "gw_data" / "gateway.db",
            allowed_bitstream_dirs=(self.root / "gw_data" / "jobs",),
        )
        self.gw_cfg.ensure_dirs()
        self.board_mgr = BoardManager(config=self.gw_cfg, hardware_scanner=ready_scan)
        self.prog = FPGAProgrammer(
            config=self.gw_cfg,
            hardware_scanner=ready_scan,
            command_runner=lambda cmd, t: CommandResult(0, "Load SRAM: 100.00%\nDone\n", ""),
            executable_finder=lambda n: f"/usr/bin/{n}",
        )
        self.job_mgr = GatewayJobManager(config=self.gw_cfg, programmer=self.prog)

    def tearDown(self) -> None:
        self.job_mgr.close()
        self.board_mgr.close()
        self.server.shutdown()
        self.server.server_close()
        self.store.close()
        self.tmp.cleanup()

    def test_unauthenticated_gateway_ws_rejected(self) -> None:
        ctx = ssl.create_default_context(cafile=str(self.cert))
        with self.assertRaises(WebSocketError) as exc:
            connect_ws(
                f"wss://127.0.0.1:{self.port}/ws/gateway",
                headers={"Authorization": "Bearer wrong-token"},
                ssl_context=ctx,
            )
        self.assertIn("401", str(exc.exception))

    def test_outbound_wss_register_heartbeat_status_and_reconnect(self) -> None:
        client = GatewayRemoteClient(
            server_ws_url=f"wss://127.0.0.1:{self.port}/ws/gateway",
            gateway_id="gw-test-01",
            gateway_token=self.gw_token,
            board_manager=self.board_mgr,
            job_manager=self.job_mgr,
            config=self.gw_cfg,
            ca_cert=self.cert,
            heartbeat_interval=0.15,
            reconnect_initial=0.1,
            reconnect_max=0.3,
        )
        client.start()
        try:
            self.assertTrue(client.connected_event.wait(timeout=3.0))
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline:
                boards = self.store.list_boards()
                pynq_list = [b for b in boards if b["board_id"] == "pynq_z2"]
                if pynq_list and pynq_list[0]["availability"] == "available":
                    break
                time.sleep(0.05)

            boards = self.store.list_boards()
            self.assertEqual({b["board_id"] for b in boards}, {"lattice_ecp5_versa_01", "lattice_ice40up5k_mdp", "pynq_z2", "vicharak_shrike_lite_01"})
            pynq_b = next(b for b in boards if b["board_id"] == "pynq_z2")
            self.assertTrue(pynq_b["hardware_detected"])
            self.assertEqual(pynq_b["availability"], "available")

            # Verify heartbeat updates
            with self.store._lock:
                gw_row = dict(
                    self.store._conn.execute(
                        "SELECT status, last_heartbeat_at FROM gateways WHERE gateway_id = 'gw-test-01'"
                    ).fetchone()
                )
            self.assertEqual(gw_row["status"], "online")
            hb1 = gw_row["last_heartbeat_at"]
            time.sleep(0.3)
            with self.store._lock:
                hb2 = self.store._conn.execute(
                    "SELECT last_heartbeat_at FROM gateways WHERE gateway_id = 'gw-test-01'"
                ).fetchone()[0]
            self.assertGreaterEqual(hb2, hb1)

            # Force server-side socket drop -> verify automatic reconnect!
            with self.server._gw_lock:
                ws = self.server.gateway_sockets.get("gw-test-01")
            self.assertIsNotNone(ws)
            ws.close()

            deadline = time.monotonic() + 4.0
            while time.monotonic() < deadline and client.connection_count < 2:
                time.sleep(0.05)
            self.assertGreaterEqual(client.connection_count, 2)
        finally:
            client.stop()

        # After graceful stop, board is marked offline once server detects disconnect.
        deadline = time.monotonic() + 2.0
        b = self.store.get_board("pynq_z2")
        while time.monotonic() < deadline and b["operational_status"] != "offline":
            time.sleep(0.05)
            b = self.store.get_board("pynq_z2")
        self.assertEqual(b["operational_status"], "offline")


if __name__ == "__main__":
    unittest.main()
