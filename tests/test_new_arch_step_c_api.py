"""Step C regression tests: New REST endpoints, WSS cancel/scan, job logs, HW confirmation, gateways."""

from __future__ import annotations

import hashlib
import struct
import tempfile
import threading
import time
import unittest
from pathlib import Path

from common.security import generate_self_signed_tls_cert
from gateway.config import GatewayConfig
from gateway.services.board_manager import BoardManager
from gateway.services.job_manager import GatewayJobManager
from gateway.services.programmer import CommandResult, FPGAProgrammer
from gateway.services.remote_client import GatewayRemoteClient
from host.client import HostClientError, NexusHostClient
from server.app import NexusServer
from server.db import CentralStore


def _make_fake_bit(part: str = "xc7z020clg400-1", payload_len: int = 128) -> bytes:
    header = bytes.fromhex("00090ff00ff00ff00ff0000001")
    def _tag(k: str, v: str) -> bytes:
        b = v.encode("ascii") + b"\x00"
        return k.encode("ascii") + struct.pack(">H", len(b)) + b
    payload = b"\xff" * 16 + b"\xaa\x99\x55\x66" + b"\x00" * (payload_len - 20)
    return header + _tag("a", "stepc") + _tag("b", part) + _tag("c", "2026/12/22") + _tag("d", "11:00:00") + b"e" + struct.pack(">I", len(payload)) + payload


def _fake_scanner():
    return {
        "usb": {
            "detected": True,
            "devices": [{
                "vendor_id": "0403",
                "product_id": "6010",
                "bus": "001",
                "device": "035",
                "busdev_num": "001:035",
                "usb_path": "pci-0000:00:14.0-usb-0:10:1.0",
                "ftdi_serial": "1234-tul",
                "shared_factory_serial": True,
            }],
        },
        "jtag": {"detected": True, "fpga_model": "xc7z020", "manufacturer": "xilinx", "family": "zynq"},
        "hardware_status": "ready",
    }


class TestStepCNewArchAPI(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.cert = self.root / "server.crt"
        self.key = self.root / "server.key"
        generate_self_signed_tls_cert(self.cert, self.key, hostname="127.0.0.1")

        self.store = CentralStore(
            db_path=self.root / "central.db",
            bitstreams_dir=self.root / "bitstreams",
        )
        _, self.gw_token = self.store.provision_gateway("gw-stepc", "Lab Gateway")
        self.store.mark_gateway_online("gw-stepc")
        from datetime import datetime, timezone
        self.store.upsert_board_status(
            "gw-stepc",
            {
                "board_id": "pynq_z2",
                "display_name": "PYNQ-Z2",
                "fpga_part": "xc7z020clg400-1",
                "usb_detected": True,
                "jtag_detected": True,
                "hardware_detected": True,
                "detected_fpga_model": "xc7z020",
                "operational_status": "operational",
                "programming_state": "idle",
                "last_scan_at": datetime.now(timezone.utc).isoformat(),
                "usb_identity": {"busdev_num": "001:035", "ftdi_serial": "1234-tul", "shared_factory_serial": True},
            },
        )
        self.store.create_user("admin1", "AdminPass!123", role="admin")
        self.store.create_user("alice", "AlicePass!123", role="user")
        self.store.create_user("bob", "BobPass!1234", role="user")

        self.server = NexusServer(("127.0.0.1", 0), self.store, tls_cert=self.cert, tls_key=self.key)
        self.port = self.server.server_address[1]
        self.base = f"https://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

        self.admin = NexusHostClient(self.base, ca_cert=self.cert)
        self.admin.login("admin1", "AdminPass!123")
        self.alice = NexusHostClient(self.base, ca_cert=self.cert)
        self.alice.login("alice", "AlicePass!123")
        self.bob = NexusHostClient(self.base, ca_cert=self.cert)
        self.bob.login("bob", "BobPass!1234")

        self.bit_path = self.root / "sample.bit"
        self.bit_bytes = _make_fake_bit()
        self.bit_path.write_bytes(self.bit_bytes)

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)
        self.store.close()
        self.tmp.cleanup()

    def test_cancel_queued_job_and_cross_user_isolation(self) -> None:
        self.alice.reserve_board("pynq_z2")
        sub = self.alice.submit_bitstream("pynq_z2", self.bit_path)
        jid = sub["job"]["job_id"]
        self.assertEqual(sub["job"]["status"], "queued")

        # Bob cannot cancel Alice's job or read her logs.
        with self.assertRaises(HostClientError) as ctx:
            self.bob._request_json("POST", f"/api/v1/jobs/{jid}/cancel", body={})
        self.assertEqual(ctx.exception.status, 403)
        with self.assertRaises(HostClientError) as ctx2:
            self.bob._request_json("GET", f"/api/v1/jobs/{jid}/logs")
        self.assertEqual(ctx2.exception.status, 403)

        # Alice cannot confirm HW before job is programmed.
        with self.assertRaises(HostClientError) as ctx3:
            self.alice._request_json(
                "POST", f"/api/v1/jobs/{jid}/hardware-confirm",
                body={"status": "passed_user_visual_confirmation"},
            )
        self.assertEqual(ctx3.exception.status, 409)

        # Alice cancels queued job cleanly.
        res = self.alice._request_json("POST", f"/api/v1/jobs/{jid}/cancel", body={"reason": "wrong file"})
        self.assertEqual(res["job"]["status"], "cancelled")
        self.assertFalse(res["gateway_notified"])

        # Cancelling again returns 409.
        with self.assertRaises(HostClientError) as ctx4:
            self.alice._request_json("POST", f"/api/v1/jobs/{jid}/cancel", body={})
        self.assertEqual(ctx4.exception.status, 409)

        # Logs show queued + cancelled events.
        logs = self.alice._request_json("GET", f"/api/v1/jobs/{jid}/logs")
        self.assertEqual([e["event"] for e in logs["events"]], ["queued", "cancelled"])

    def test_gateways_and_board_scan_admin_only_and_offline_409(self) -> None:
        # Non-admin denied.
        with self.assertRaises(HostClientError) as ctx:
            self.alice._request_json("GET", "/api/v1/gateways")
        self.assertEqual(ctx.exception.status, 403)
        with self.assertRaises(HostClientError) as ctx2:
            self.alice._request_json("POST", "/api/v1/boards/pynq_z2/scan", body={})
        self.assertEqual(ctx2.exception.status, 403)

        # Admin gets safe gateway list without token_hash.
        gws = self.admin._request_json("GET", "/api/v1/gateways")["gateways"]
        self.assertEqual(len(gws), 1)
        self.assertEqual(gws[0]["gateway_id"], "gw-stepc")
        self.assertNotIn("token_hash", gws[0])
        self.assertFalse(gws[0]["connected"])

        # Offline gateway scan returns 409.
        with self.assertRaises(HostClientError) as ctx3:
            self.admin._request_json("POST", "/api/v1/boards/pynq_z2/scan", body={})
        self.assertEqual(ctx3.exception.status, 409)

        # Admin board view exposes usb_identity safely; standard user view redacts internal diagnostics.
        admin_boards = self.admin.list_boards()
        self.assertEqual(admin_boards[0]["usb_identity"]["busdev_num"], "001:035")
        user_boards = self.alice.list_boards()
        self.assertNotIn("usb_identity", user_boards[0])
        self.assertNotIn("gateway_id", user_boards[0])

    def test_full_tls_wss_programming_logs_confirm_and_live_scan(self) -> None:
        gw_root = self.root / "gw"
        gw_cfg = GatewayConfig(
            repo_root=gw_root,
            data_dir=gw_root,
            jobs_dir=gw_root / "jobs",
            locks_dir=gw_root / "locks",
            logs_dir=gw_root / "logs",
            db_path=gw_root / "gateway.db",
            allowed_bitstream_dirs=(gw_root / "jobs",),
            cleanup_job_artifacts=True,
        )
        gw_cfg.ensure_dirs()
        prog = FPGAProgrammer(
            config=gw_cfg,
            hardware_scanner=_fake_scanner,
            executable_finder=lambda _n: "/usr/bin/openFPGALoader",
            command_runner=lambda _c, _t: CommandResult(0, "Load SRAM: 100.00%\nDone", ""),
        )
        bm = BoardManager(config=gw_cfg, hardware_scanner=_fake_scanner)
        jm = GatewayJobManager(config=gw_cfg, programmer=prog)
        rc = GatewayRemoteClient(
            server_ws_url=f"wss://127.0.0.1:{self.port}/ws/gateway",
            gateway_id="gw-stepc",
            gateway_token=self.gw_token,
            board_manager=bm,
            job_manager=jm,
            config=gw_cfg,
            ca_cert=self.cert,
        )
        rc.start()
        try:
            self.assertTrue(rc.connected_event.wait(timeout=5.0))
            time.sleep(0.2)

            # Admin sees gateway connected + triggers live scan.
            gws = self.admin._request_json("GET", "/api/v1/gateways")["gateways"]
            self.assertTrue(gws[0]["connected"])
            scan_res = self.admin._request_json("POST", "/api/v1/boards/pynq_z2/scan", body={})
            self.assertTrue(scan_res["dispatched"])

            # Alice reserves & uploads bitstream.
            self.alice.reserve_board("pynq_z2")
            sub = self.alice.submit_bitstream("pynq_z2", self.bit_path)
            jid = sub["job"]["job_id"]
            final = self.alice.wait_for_job(jid, timeout=10.0)
            self.assertEqual(final["status"], "programmed")
            self.assertEqual(final["hardware_test_status"], "requires_user_confirmation")

            # Structured logs contain stdout, duration_ms, and full timeline.
            logs = self.alice._request_json("GET", f"/api/v1/jobs/{jid}/logs")
            self.assertIn("Load SRAM: 100.00%", logs["stdout"])
            self.assertIsNotNone(logs["duration_ms"])
            ev_names = [e["event"] for e in logs["events"]]
            self.assertIn("queued", ev_names)
            self.assertIn("programming", ev_names)
            self.assertIn("programmed", ev_names)

            # Invalid confirmation status rejected (400).
            with self.assertRaises(HostClientError) as ctx_bad:
                self.alice._request_json("POST", f"/api/v1/jobs/{jid}/hardware-confirm", body={"status": "magic"})
            self.assertEqual(ctx_bad.exception.status, 400)

            # Bob cannot confirm Alice's job (403).
            with self.assertRaises(HostClientError) as ctx_bob:
                self.bob._request_json(
                    "POST", f"/api/v1/jobs/{jid}/hardware-confirm",
                    body={"status": "passed_user_visual_confirmation"},
                )
            self.assertEqual(ctx_bob.exception.status, 403)

            # Alice records visual LED0 confirmation cleanly without altering return_code.
            conf = self.alice._request_json(
                "POST", f"/api/v1/jobs/{jid}/hardware-confirm",
                body={"status": "passed_user_visual_confirmation", "note": "LED0 ~1 Hz"},
            )["job"]
            self.assertEqual(conf["status"], "programmed")
            self.assertEqual(conf["return_code"], 0)
            self.assertEqual(conf["hardware_test_status"], "passed_user_visual_confirmation")

            # Staged gateway artifact was cleaned up.
            self.assertFalse((gw_cfg.jobs_dir / f"{jid}.bit").exists())
        finally:
            rc.stop()
            jm.close()
            bm.close()

    def test_frontend_wires_step_c_endpoints_safely(self) -> None:
        api_js = (Path(__file__).resolve().parent.parent / "web/static/js/api.js").read_text()
        app_js = (Path(__file__).resolve().parent.parent / "web/static/js/app.js").read_text()
        idx_html = (Path(__file__).resolve().parent.parent / "web/index.html").read_text()
        for ep in ("/logs", "/cancel", "/hardware-confirm", "/scan", "/api/v1/gateways"):
            self.assertIn(ep, api_js)
        for el_id in ("gateways-panel", "btn-cancel-job", "hw-confirm-bar", "job-logs-view"):
            self.assertIn(el_id, idx_html)
        self.assertNotIn("innerHTML", app_js)
        self.assertNotIn("eval(", app_js)


if __name__ == "__main__":
    unittest.main()
