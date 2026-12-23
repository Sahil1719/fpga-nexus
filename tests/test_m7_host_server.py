"""Milestone 7 tests: Host registration, metadata/SHA-256 upload, build-location invariant."""

from __future__ import annotations

import tempfile
import threading
import unittest
from datetime import datetime, timezone
from pathlib import Path

from common.bitstream import compute_sha256_bytes
from common.security import generate_self_signed_tls_cert
from host.client import HostClientError, NexusHostClient
from server.app import NexusServer
from server.db import CentralStore
from tests.test_m3_programmer import make_synthetic_bit


class TestMilestone7HostServer(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.cert = self.root / "server.crt"
        self.key = self.root / "server.key"
        generate_self_signed_tls_cert(self.cert, self.key, hostname="127.0.0.1")

        self.store = CentralStore(self.root / "central.db", self.root / "server_bits")
        self.store.provision_gateway("gw-01", "GW 1")
        self.store.mark_gateway_online("gw-01")
        self.store.upsert_board_status(
            "gw-01",
            {
                "board_id": "pynq_z2",
                "display_name": "PYNQ-Z2",
                "fpga_part": "xc7z020clg400-1",
                "usb_detected": True,
                "jtag_detected": True,
                "hardware_detected": True,
                "operational_status": "operational",
                "programming_state": "idle",
                "detected_fpga_model": "xc7z020",
                "last_scan_at": datetime.now(timezone.utc).isoformat(),
            },
        )
        self.server = NexusServer(("127.0.0.1", 0), self.store, tls_cert=self.cert, tls_key=self.key)
        self.port = self.server.server_address[1]
        self.url = f"https://127.0.0.1:{self.port}"
        self.srv_thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.srv_thread.start()

        self.client = NexusHostClient(self.url, ca_cert=self.cert)
        self.client.register_user("alice", "StrongPass!123")
        self.client.login("alice", "StrongPass!123")

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.store.close()
        self.tmp.cleanup()

    def test_host_register_and_valid_upload_stays_queued_offline_gw(self) -> None:
        reg = self.client.register_host(hostname="alice-workstation", os_info="Ubuntu 24.04")
        self.assertEqual(reg["host"]["build_location"], "host_pc_only")
        hid = reg["host"]["host_id"]

        self.client.reserve_board("pynq_z2", ttl_seconds=300)
        bit = self.root / "local_design.bit"
        raw = make_synthetic_bit(part="xc7z020clg400-1")
        bit.write_bytes(raw)
        sha = compute_sha256_bytes(raw)

        res = self.client.submit_bitstream("pynq_z2", bit, expected_fpga_part="xc7z020clg400-1", host_id=hid)
        self.assertEqual(res["job"]["status"], "queued")
        self.assertEqual(res["job"]["sha256"], sha)
        self.assertEqual(res["job"]["host_id"], hid)
        self.assertFalse(res["dispatched"])

        fetched = self.client.get_job(res["job"]["job_id"])
        self.assertEqual(fetched["sha256"], sha)
        self.assertEqual(len(self.client.list_jobs()), 1)

    def test_server_rejects_bad_sha256_and_wrong_part(self) -> None:
        import urllib.error
        import urllib.request

        self.client.reserve_board("pynq_z2")
        bad_part = make_synthetic_bit(part="xc7a50tcsg324-1")
        req = urllib.request.Request(
            f"{self.url}/api/v1/jobs",
            data=bad_part,
            headers={
                "Authorization": f"Bearer {self.client.token}",
                "Content-Type": "application/octet-stream",
                "Content-Length": str(len(bad_part)),
                "X-Board-Id": "pynq_z2",
                "X-Filename": "mimas.bit",
                "X-Bitstream-SHA256": compute_sha256_bytes(bad_part),
            },
            method="POST",
        )
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(req, context=self.client.ssl_context)
        self.assertEqual(ctx.exception.code, 400)
        ctx.exception.close()

        good_part = make_synthetic_bit(part="xc7z020clg400-1")
        req2 = urllib.request.Request(
            f"{self.url}/api/v1/jobs",
            data=good_part,
            headers={
                "Authorization": f"Bearer {self.client.token}",
                "Content-Type": "application/octet-stream",
                "Content-Length": str(len(good_part)),
                "X-Board-Id": "pynq_z2",
                "X-Filename": "blink.bit",
                "X-Bitstream-SHA256": "f" * 64,
            },
            method="POST",
        )
        with self.assertRaises(urllib.error.HTTPError) as ctx2:
            urllib.request.urlopen(req2, context=self.client.ssl_context)
        self.assertEqual(ctx2.exception.code, 400)
        ctx2.exception.close()

    def test_no_synthesis_endpoint_on_server(self) -> None:
        with self.assertRaises(HostClientError) as ctx:
            self.client._request_json("POST", "/api/v1/synthesize", body={"verilog": "module x; endmodule"})
        self.assertEqual(ctx.exception.status, 404)


if __name__ == "__main__":
    unittest.main()
