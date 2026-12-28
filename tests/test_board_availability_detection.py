"""Tests for live FPGA board availability, gateway staleness, and reservation/job gating."""

from __future__ import annotations

import tempfile
import threading
import time
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from common.security import generate_self_signed_tls_cert
from gateway.config import GatewayConfig
from gateway.services.board_manager import BoardManager
from gateway.services.job_manager import GatewayJobManager
from gateway.services.programmer import FPGAProgrammer
from gateway.services.remote_client import GatewayRemoteClient
from host.client import HostClientError, NexusHostClient
from server.app import NexusServer
from server.db import CentralStore, ServerStoreError
from tests.test_m3_programmer import make_synthetic_bit


def _scan_ok() -> dict:
    return {
        "usb": {
            "detected": True,
            "devices": [{
                "vendor_id": "0403",
                "product_id": "6010",
                "busdev_num": "001:010",
                "usb_path": "pci-0000:00:14.0-usb-0:10",
                "ftdi_serial": "1234-tul",
                "shared_factory_serial": True,
            }],
        },
        "jtag": {"detected": True, "fpga_model": "xc7z020", "manufacturer": "xilinx", "family": "zynq"},
        "hardware_status": "ready",
    }


def _scan_powered_off() -> dict:
    # FTDI USB bridge visible (e.g. USB bus-powered) but Zynq JTAG target missing (powered off / JP4).
    return {
        "usb": {
            "detected": True,
            "devices": [{
                "vendor_id": "0403",
                "product_id": "6010",
                "busdev_num": "001:010",
                "usb_path": "pci-0000:00:14.0-usb-0:10",
                "ftdi_serial": "1234-tul",
                "shared_factory_serial": True,
            }],
        },
        "jtag": {"detected": False, "fpga_model": None, "error": "No target detected"},
        "hardware_status": "not_ready",
    }


def _scan_disconnected() -> dict:
    return {
        "usb": {"detected": False, "devices": []},
        "jtag": {"detected": False, "fpga_model": None, "error": "No FTDI device"},
        "hardware_status": "not_ready",
    }


class TestBoardAvailabilityDetection(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.cert = self.root / "server.crt"
        self.key = self.root / "server.key"
        generate_self_signed_tls_cert(self.cert, self.key, hostname="127.0.0.1")

        self.store = CentralStore(
            self.root / "central.db",
            self.root / "bits",
            gateway_stale_seconds=2.0,
        )
        _, self.gw_token = self.store.provision_gateway("gw-avail", "Availability GW")
        self.server = NexusServer(("127.0.0.1", 0), self.store, tls_cert=self.cert, tls_key=self.key)
        self.port = self.server.server_address[1]
        self.url = f"https://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

        self.store.create_user("admin1", "AdminPass!123", role="admin")
        self.admin = NexusHostClient(self.url, ca_cert=self.cert)
        self.admin.login("admin1", "AdminPass!123")
        self.alice = NexusHostClient(self.url, ca_cert=self.cert)
        self.bob = NexusHostClient(self.url, ca_cert=self.cert)
        self.alice.register_user("alice", "AlicePass!123")
        self.bob.register_user("bob", "BobPass!1234")
        self.alice.login("alice", "AlicePass!123")
        self.bob.login("bob", "BobPass!1234")

        self.bit = self.root / "blink.bit"
        self.bit.write_bytes(make_synthetic_bit())

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)
        self.store.close()
        self.tmp.cleanup()

    def _seed_board(
        self,
        *,
        gw_online: bool = True,
        usb_detected: bool = True,
        jtag_detected: bool = True,
        hardware_detected: bool = True,
        detected_fpga_model: str | None = "xc7z020",
        operational_status: str = "operational",
        last_scan_at: str | None = "now",
    ) -> None:
        if gw_online:
            self.store.mark_gateway_online("gw-avail")
        else:
            self.store.mark_gateway_offline("gw-avail")
        ts = datetime.now(timezone.utc).isoformat() if last_scan_at == "now" else last_scan_at
        self.store.upsert_board_status(
            "gw-avail",
            {
                "board_id": "pynq_z2",
                "display_name": "PYNQ-Z2",
                "fpga_part": "xc7z020clg400-1",
                "usb_detected": usb_detected,
                "jtag_detected": jtag_detected,
                "hardware_detected": hardware_detected,
                "detected_fpga_model": detected_fpga_model,
                "operational_status": operational_status,
                "programming_state": "idle",
                "last_scan_at": ts,
            },
        )

    def test_1_board_powered_off_is_offline_and_blocks_reserve_and_job(self) -> None:
        self._seed_board(usb_detected=True, jtag_detected=False, hardware_detected=False, detected_fpga_model=None, operational_status="offline")
        board = self.alice.list_boards()[0]
        self.assertEqual(board["availability"], "offline")
        self.assertEqual(board["display_status"], "NOT AVAILABLE")
        self.assertFalse(board["detected"])
        self.assertTrue(board["configured"])
        with self.assertRaises(HostClientError) as ctx:
            self.alice.reserve_board("pynq_z2")
        self.assertEqual(ctx.exception.status, 409)

    def test_2_usb_device_disconnected_heartbeat_updates_stale_gateway_db(self) -> None:
        # Simulate stale gateway DB row claiming operational from an earlier session,
        # then verify GatewayRemoteClient re-probes on heartbeat and marks it offline.
        gw_cfg = GatewayConfig.from_data_dir(self.root / "gw_data", gateway_id="gw-avail")
        gw_cfg.ensure_dirs()
        scan_state = {"fn": _scan_ok}
        board_mgr = BoardManager(config=gw_cfg, hardware_scanner=lambda: scan_state["fn"]())
        job_mgr = GatewayJobManager(config=gw_cfg, programmer=FPGAProgrammer(config=gw_cfg))
        client = GatewayRemoteClient(
            server_ws_url=f"wss://127.0.0.1:{self.port}/ws/gateway",
            gateway_id="gw-avail",
            gateway_token=self.gw_token,
            board_manager=board_mgr,
            job_manager=job_mgr,
            config=gw_cfg,
            ca_cert=self.cert,
            heartbeat_interval=0.15,
            reconnect_initial=0.1,
        )
        client.start()
        try:
            self.assertTrue(client.connected_event.wait(timeout=3.0))
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline:
                b = [x for x in self.alice.list_boards() if x["board_id"] == "pynq_z2"]
                if b and b[0]["availability"] == "available":
                    break
                time.sleep(0.05)
            pynq_now = next(x for x in self.alice.list_boards() if x["board_id"] == "pynq_z2")
            self.assertEqual(pynq_now["display_status"], "AVAILABLE")

            # Physically unplug USB cable (or power off board completely) after connection.
            scan_state["fn"] = _scan_disconnected
            deadline = time.monotonic() + 3.0
            while time.monotonic() < deadline:
                b = next(x for x in self.alice.list_boards() if x["board_id"] == "pynq_z2")
                if b["availability"] == "offline":
                    break
                time.sleep(0.05)
            after = next(x for x in self.alice.list_boards() if x["board_id"] == "pynq_z2")
            self.assertEqual(after["availability"], "offline")
            self.assertEqual(after["display_status"], "NOT AVAILABLE")
            self.assertFalse(after["detected"])
            self.assertNotIn("usb_detected", after)
            self.assertNotIn("gateway_id", after)
            after_adm = next(x for x in self.admin.list_boards() if x["board_id"] == "pynq_z2")
            self.assertFalse(after_adm["usb_detected"])
            self.assertFalse(after_adm["jtag_detected"])
            self.assertFalse(after_adm["detected"])

            # Also verify powered-off (USB visible, JTAG gone) stays offline.
            scan_state["fn"] = _scan_powered_off
            time.sleep(0.35)
            poff = next(x for x in self.alice.list_boards() if x["board_id"] == "pynq_z2")
            self.assertEqual(poff["availability"], "offline")
            self.assertFalse(poff["detected"])
            poff_adm = next(x for x in self.admin.list_boards() if x["board_id"] == "pynq_z2")
            self.assertTrue(poff_adm["usb_detected"])
            self.assertFalse(poff_adm["jtag_detected"])
            self.assertFalse(poff_adm["detected"])
        finally:
            client.stop()
            job_mgr.close()
            board_mgr.close()

    def test_3_gateway_agent_disconnected_marks_board_offline(self) -> None:
        self._seed_board(gw_online=True)
        self.assertEqual(self.alice.list_boards()[0]["availability"], "available")

        # Simulate gateway disconnecting without updating board row directly.
        self.store.mark_gateway_offline("gw-avail")
        board = self.alice.list_boards()[0]
        self.assertEqual(board["gateway_status"], "offline")
        self.assertNotIn("gateway_healthy", board)
        self.assertFalse(board["detected"])
        self.assertEqual(board["availability"], "offline")
        self.assertEqual(board["display_status"], "NOT AVAILABLE")
        adm_board = self.admin.list_boards()[0]
        self.assertFalse(adm_board["gateway_healthy"])

        with self.assertRaises(HostClientError) as ctx:
            self.alice.reserve_board("pynq_z2")
        self.assertEqual(ctx.exception.status, 409)

    def test_4_board_detected_and_healthy_is_available(self) -> None:
        self._seed_board(gw_online=True, usb_detected=True, jtag_detected=True, hardware_detected=True, detected_fpga_model="xc7z020")
        board = self.alice.list_boards()[0]
        self.assertEqual(board["availability"], "available")
        self.assertEqual(board["display_status"], "AVAILABLE")
        self.assertTrue(board["configured"])
        self.assertTrue(board["detected"])
        adm_board = self.admin.list_boards()[0]
        self.assertTrue(adm_board["gateway_healthy"])
        self.assertTrue(adm_board["jtag_identity_verified"])

    def test_5_board_reserved_blocks_second_user(self) -> None:
        self._seed_board(gw_online=True)
        res = self.alice.reserve_board("pynq_z2", ttl_seconds=300)
        self.assertEqual(res["availability"], "reserved")
        self.assertEqual(res["display_status"], "RESERVED")
        with self.assertRaises(HostClientError) as ctx:
            self.bob.reserve_board("pynq_z2")
        self.assertEqual(ctx.exception.status, 409)

    def test_6_stale_gateway_heartbeat_expires_gateway_and_board_offline(self) -> None:
        self._seed_board(gw_online=True)
        self.assertEqual(self.alice.list_boards()[0]["availability"], "available")

        stale_ts = (datetime.now(timezone.utc) - timedelta(seconds=10)).isoformat()
        with self.store._lock:
            self.store._conn.execute(
                "UPDATE gateways SET last_heartbeat_at = ? WHERE gateway_id = 'gw-avail'",
                (stale_ts,),
            )
            self.store._conn.commit()

        board = self.alice.list_boards()[0]
        self.assertEqual(board["availability"], "offline")
        self.assertEqual(board["display_status"], "NOT AVAILABLE")
        self.assertFalse(board["detected"])
        self.assertEqual(board["gateway_status"], "offline")
        adm_board = self.admin.list_boards()[0]
        self.assertFalse(adm_board["gateway_healthy"])
        self.assertIn("stale", adm_board["status_reason"].lower())

        with self.assertRaises(ServerStoreError) as ctx:
            self.store.reserve_board("pynq_z2", {"user_id": "u1", "username": "alice", "role": "user"})
        self.assertEqual(ctx.exception.status, 409)

    def test_7_reservation_and_job_rejected_for_offline_and_unscanned_board(self) -> None:
        # Never scanned yet (last_scan_at is None) with online gateway -> UNKNOWN, cannot reserve.
        self._seed_board(gw_online=True, usb_detected=True, jtag_detected=True, hardware_detected=True, detected_fpga_model="xc7z020", last_scan_at=None)
        unk = self.alice.list_boards()[0]
        self.assertEqual(unk["availability"], "unknown")
        self.assertEqual(unk["display_status"], "UNKNOWN")
        self.assertFalse(unk["detected"])
        with self.assertRaises(HostClientError) as ctx_unk:
            self.alice.reserve_board("pynq_z2")
        self.assertEqual(ctx_unk.exception.status, 409)

        # JTAG identity mismatch -> cannot reserve.
        self._seed_board(gw_online=True, detected_fpga_model="xc7a100t")
        mismatch = self.alice.list_boards()[0]
        self.assertFalse(mismatch["detected"])
        self.assertNotEqual(mismatch["availability"], "available")
        adm_mismatch = self.admin.list_boards()[0]
        self.assertFalse(adm_mismatch["jtag_identity_verified"])
        with self.assertRaises(HostClientError) as ctx_mm:
            self.alice.reserve_board("pynq_z2")
        self.assertEqual(ctx_mm.exception.status, 409)

        # Reserve while healthy, then power off / disconnect before submitting a job -> 409 rejected.
        self._seed_board(gw_online=True)
        self.alice.reserve_board("pynq_z2", ttl_seconds=300)
        self._seed_board(gw_online=True, usb_detected=False, jtag_detected=False, hardware_detected=False, detected_fpga_model=None, operational_status="offline")
        with self.assertRaises(HostClientError) as ctx_job:
            self.alice.submit_bitstream("pynq_z2", self.bit)
        self.assertEqual(ctx_job.exception.status, 409)

        # Also verify direct store call rejects job submission when board is offline.
        alice_user = self.store._conn.execute("SELECT user_id, username, role FROM users WHERE username = 'alice'").fetchone()
        with self.assertRaises(ServerStoreError) as ctx_store:
            self.store.create_remote_job(
                job_id="offline-job-1",
                user=dict(alice_user),
                board_id="pynq_z2",
                filename="blink.bit",
                bitstream_path=str(self.bit),
                size_bytes=self.bit.stat().st_size,
                sha256="a" * 64,
                fpga_part="xc7z020clg400-1",
            )
        self.assertEqual(ctx_store.exception.status, 409)

        # Verify Gateway offline after reservation also blocks job submission.
        self._seed_board(gw_online=False)
        with self.assertRaises(HostClientError) as ctx_gw_off:
            self.alice.submit_bitstream("pynq_z2", self.bit)
        self.assertEqual(ctx_gw_off.exception.status, 409)


if __name__ == "__main__":
    unittest.main()
