"""Automated tests for Project-Based Bitstream Library & 5-Step Upload & Program Workflow."""

from __future__ import annotations

import hashlib
import json
import re
import ssl
import struct
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timezone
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

REPO_ROOT = Path(__file__).resolve().parent.parent


def _make_bit(part: str = "xc7z020clg400-1", design: str = "libtest", tag_byte: bytes = b"\x01") -> bytes:
    header = bytes.fromhex("00090ff00ff00ff00ff0000001")

    def _tag(k: str, v: str) -> bytes:
        b = v.encode("ascii") + b"\x00"
        return k.encode("ascii") + struct.pack(">H", len(b)) + b

    payload = b"\xff" * 16 + b"\xaa\x99\x55\x66" + tag_byte * 48
    return (
        header
        + _tag("a", design)
        + _tag("b", part)
        + _tag("c", "2026/12/23")
        + _tag("d", "12:00:00")
        + b"e"
        + struct.pack(">I", len(payload))
        + payload
    )


def _fake_scanner() -> dict:
    return {
        "usb": {
            "detected": True,
            "devices": [{
                "vendor_id": "0403",
                "product_id": "6010",
                "bus": "001",
                "device": "041",
                "busdev_num": "001:041",
                "usb_path": "pci-0000:00:14.0-usb-0:10:1.0",
                "ftdi_serial": "1234-tul",
                "shared_factory_serial": True,
            }],
        },
        "jtag": {"detected": True, "fpga_model": "xc7z020", "manufacturer": "xilinx", "family": "zynq"},
        "hardware_status": "ready",
    }


class TestProjectBitstreamLibrary(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.cert = self.root / "server.crt"
        self.key = self.root / "server.key"
        generate_self_signed_tls_cert(self.cert, self.key, hostname="127.0.0.1")
        self.db_path = self.root / "central.db"
        self.bits_dir = self.root / "bitstreams"
        self._start_server()
        _, self.gw_token = self.store.provision_gateway("gw-lib", "Library GW")
        self.store.mark_gateway_online("gw-lib")
        self.store.upsert_board_status(
            "gw-lib",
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
            },
        )
        self.store.create_user("alice", "AlicePass!123", role="user")
        self.store.create_user("bob", "BobPass!1234", role="user")
        self.store.create_user("admin1", "AdminPass!123", role="admin")
        self.alice = NexusHostClient(self.url, ca_cert=self.cert)
        self.bob = NexusHostClient(self.url, ca_cert=self.cert)
        self.alice.login("alice", "AlicePass!123")
        self.bob.login("bob", "BobPass!1234")

    def _start_server(self) -> None:
        self.store = CentralStore(self.db_path, self.bits_dir)
        self.server = NexusServer(("127.0.0.1", 0), self.store, tls_cert=self.cert, tls_key=self.key)
        self.port = self.server.server_address[1]
        self.url = f"https://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def _stop_server(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)
        self.store.close()

    def tearDown(self) -> None:
        self._stop_server()
        self.tmp.cleanup()

    def _upload_artifact(
        self,
        token: str,
        project_id: str,
        filename: str,
        data: bytes,
        sha256: str | None = None,
    ) -> tuple[int, dict]:
        ctx = ssl.create_default_context(cafile=str(self.cert))
        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/octet-stream",
            "X-Filename": filename,
        }
        if sha256 is not None:
            headers["X-Bitstream-SHA256"] = sha256
        req = urllib.request.Request(
            f"{self.url}/api/v1/projects/{project_id}/artifacts",
            data=data,
            headers=headers,
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, context=ctx, timeout=5) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as err:
            return err.code, json.loads(err.read().decode("utf-8"))

    def _create_project(self, client: NexusHostClient, name: str = "LED Blink") -> dict:
        return client._request_json(
            "POST",
            "/api/v1/projects",
            body={"name": name, "board_id": "pynq_z2", "description": "Persistent lib test"},
        )["project"]

    def test_1_to_5_create_multi_upload_append_list_and_restart_persistence(self) -> None:
        # 1. Create project without bitstreams
        proj = self._create_project(self.alice, "Empty First")
        pid = proj["project_id"]
        self.assertEqual(proj["artifact_count"], 0)
        arts0 = self.alice._request_json("GET", f"/api/v1/projects/{pid}/artifacts")["artifacts"]
        self.assertEqual(arts0, [])

        # 2. Upload multiple bitstreams into the same project
        b1 = _make_bit(design="v1", tag_byte=b"\x11")
        b2 = _make_bit(design="v2", tag_byte=b"\x22")
        st1, r1 = self._upload_artifact(self.alice.token, pid, "rev1.bit", b1, hashlib.sha256(b1).hexdigest())
        st2, r2 = self._upload_artifact(self.alice.token, pid, "rev2.bit", b2, hashlib.sha256(b2).hexdigest())
        self.assertEqual(st1, 201)
        self.assertEqual(st2, 201)
        self.assertNotEqual(r1["artifact"]["artifact_id"], r2["artifact"]["artifact_id"])

        # 3. Upload additional file later without replacing earlier ones
        b3 = _make_bit(design="v3", tag_byte=b"\x33")
        st3, r3 = self._upload_artifact(self.alice.token, pid, "rev3.bit", b3)
        self.assertEqual(st3, 201)

        # 4. Restart server & CentralStore completely; verify persistence
        self._stop_server()
        self._start_server()
        self.alice = NexusHostClient(self.url, ca_cert=self.cert)
        self.alice.login("alice", "AlicePass!123")
        self.bob = NexusHostClient(self.url, ca_cert=self.cert)
        self.bob.login("bob", "BobPass!1234")

        # 5. List files & verify safe metadata (no filesystem path exposed!)
        arts = self.alice._request_json("GET", f"/api/v1/projects/{pid}/artifacts")["artifacts"]
        self.assertEqual(len(arts), 3)
        self.assertEqual([a["filename"] for a in arts], ["rev3.bit", "rev2.bit", "rev1.bit"])
        for a in arts:
            self.assertEqual(a["status"], "stored")
            self.assertEqual(a["file_type"], "bitstream")
            self.assertNotIn("storage_relpath", a)
            self.assertNotIn("bitstream_path", a)
            self.assertNotIn(str(self.root), json.dumps(a))
        self.assertEqual(self.alice._request_json("GET", f"/api/v1/projects/{pid}")["project"]["artifact_count"], 3)

    def test_6_7_11_program_from_artifact_cross_user_rejected_and_retention_safe(self) -> None:
        proj = self._create_project(self.alice, "Reuse Demo")
        pid = proj["project_id"]
        bit = _make_bit(design="saved", tag_byte=b"\x55")
        expected_sha = hashlib.sha256(bit).hexdigest()
        st, up = self._upload_artifact(self.alice.token, pid, "saved_demo.bit", bit, expected_sha)
        self.assertEqual(st, 201)
        aid = up["artifact"]["artifact_id"]

        # 7. Cross-user artifact access/delete/program strictly blocked
        for method, path, body in (
            ("GET", f"/api/v1/projects/{pid}/artifacts", None),
            ("GET", f"/api/v1/projects/{pid}/artifacts/{aid}", None),
            ("DELETE", f"/api/v1/projects/{pid}/artifacts/{aid}", None),
        ):
            with self.assertRaises(HostClientError) as ctx:
                self.bob._request_json(method, path, body=body)
            self.assertEqual(ctx.exception.status, 403)
        bob_st, _ = self._upload_artifact(self.bob.token, pid, "hijack.bit", bit, expected_sha)
        self.assertEqual(bob_st, 403)

        self.bob.reserve_board("pynq_z2")
        with self.assertRaises(HostClientError) as ctx_prog:
            self.bob._request_json(
                "POST",
                "/api/v1/jobs/from-artifact",
                body={"board_id": "pynq_z2", "project_id": pid, "artifact_id": aid},
            )
        self.assertEqual(ctx_prog.exception.status, 403)
        self.bob.release_board("pynq_z2")

        # 6 & 11. Alice reserves board and submits job using saved artifact ID (no re-upload)
        self.alice.reserve_board("pynq_z2")
        sub = self.alice._request_json(
            "POST",
            "/api/v1/jobs/from-artifact",
            body={"board_id": "pynq_z2", "project_id": pid, "artifact_id": aid},
        )
        job = sub["job"]
        self.assertEqual(job["status"], "queued")
        self.assertEqual(job["project_id"], pid)
        self.assertEqual(job["artifact_id"], aid)
        self.assertEqual(job["filename"], "saved_demo.bit")
        self.assertEqual(job["sha256"], expected_sha)
        self.assertEqual(job["size_bytes"], len(bit))

        # Cancelling job + running retention sweep with TTL=0 purges job copy, NOT project library artifact!
        self.alice._request_json("POST", f"/api/v1/jobs/{job['job_id']}/cancel", body={})
        with self.store._lock:
            self.store._conn.execute(
                "UPDATE remote_jobs SET finished_at = '2020-01-01T00:00:00+00:00' WHERE job_id = ?",
                (job["job_id"],),
            )
            self.store._conn.commit()
        stats = self.store.cleanup_expired_bitstreams(retention_hours=1.0, max_bytes=1, temp_max_age_seconds=0)
        self.assertEqual(stats["ttl_purged"], 1)
        art_file = self.store.project_artifacts_dir / f"{aid}.bit"
        self.assertTrue(art_file.is_file())
        self.assertEqual(art_file.read_bytes(), bit)

    def test_8_9_10_invalid_ext_duplicates_and_incomplete_uploads(self) -> None:
        proj = self._create_project(self.alice, "Validation Proj")
        pid = proj["project_id"]

        # 8. Invalid extension, traversal filename, empty, wrong FPGA part
        for fname, payload in (
            ("notes.txt", b"hello"),
            ("firmware.bin", _make_bit()),
            ("../evil.bit", _make_bit()),
            ("empty.bit", b""),
            ("wrongpart.bit", _make_bit(part="xc7a100tcsg324-1")),
        ):
            st, _ = self._upload_artifact(self.alice.token, pid, fname, payload)
            self.assertEqual(st, 400, f"Expected 400 for {fname}")

        # 10. SHA mismatch rejected & leaves no DB row or orphan temp files
        good = _make_bit(design="dup1", tag_byte=b"\x77")
        st_bad_sha, _ = self._upload_artifact(self.alice.token, pid, "badsha.bit", good, "0" * 64)
        self.assertEqual(st_bad_sha, 400)
        self.assertEqual(list(self.store.project_artifacts_dir.glob("*.uploading.bit")), [])
        self.assertEqual(self.alice._request_json("GET", f"/api/v1/projects/{pid}/artifacts")["artifacts"], [])

        # Truncated upload dropped mid-stream over real TLS leaves zero temp files and zero DB rows.
        import socket as _sock
        ctx = ssl.create_default_context(cafile=str(self.cert))
        with _sock.create_connection(("127.0.0.1", self.port), timeout=5) as raw:
            with ctx.wrap_socket(raw, server_hostname="127.0.0.1") as tls:
                req_bytes = (
                    f"POST /api/v1/projects/{pid}/artifacts HTTP/1.1\r\n"
                    f"Host: 127.0.0.1:{self.port}\r\n"
                    f"Authorization: Bearer {self.alice.token}\r\n"
                    "Content-Type: application/octet-stream\r\n"
                    "X-Filename: partial.bit\r\n"
                    "Content-Length: 500\r\n"
                    "Connection: close\r\n\r\n"
                    "PARTIAL"
                ).encode("ascii")
                tls.sendall(req_bytes)
        time.sleep(0.25)
        self.assertEqual(list(self.store.project_artifacts_dir.glob("*.uploading.bit")), [])
        self.assertEqual(self.alice._request_json("GET", f"/api/v1/projects/{pid}/artifacts")["artifacts"], [])

        # 9. Duplicate filenames safely preserved under unique internal IDs
        d1 = _make_bit(design="same_name_v1", tag_byte=b"\x01")
        d2 = _make_bit(design="same_name_v2", tag_byte=b"\x02")
        s1, a1 = self._upload_artifact(self.alice.token, pid, "blink.bit", d1, hashlib.sha256(d1).hexdigest())
        s2, a2 = self._upload_artifact(self.alice.token, pid, "blink.bit", d2, hashlib.sha256(d2).hexdigest())
        self.assertEqual(s1, 201)
        self.assertEqual(s2, 201)
        self.assertNotEqual(a1["artifact"]["artifact_id"], a2["artifact"]["artifact_id"])
        self.assertEqual(a1["artifact"]["filename"], "blink.bit")
        self.assertEqual(a2["artifact"]["filename"], "blink.bit")
        self.assertNotEqual(a1["artifact"]["sha256"], a2["artifact"]["sha256"])
        arts = self.alice._request_json("GET", f"/api/v1/projects/{pid}/artifacts")["artifacts"]
        self.assertEqual(len(arts), 2)

    def test_12_gateway_pipeline_programs_saved_artifact_end_to_end(self) -> None:
        proj = self._create_project(self.alice, "GW E2E Lib")
        pid = proj["project_id"]
        bit = _make_bit(design="e2e_lib", tag_byte=b"\x99")
        st, up = self._upload_artifact(self.alice.token, pid, "e2e_blink.bit", bit, hashlib.sha256(bit).hexdigest())
        self.assertEqual(st, 201)
        aid = up["artifact"]["artifact_id"]

        gw_root = self.root / "gw"
        gw_cfg = GatewayConfig.from_data_dir(gw_root, gateway_id="gw-lib")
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
            gateway_id="gw-lib",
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
            self.alice.reserve_board("pynq_z2")
            sub = self.alice._request_json(
                "POST",
                "/api/v1/jobs/from-artifact",
                body={"board_id": "pynq_z2", "project_id": pid, "artifact_id": aid},
            )
            jid = sub["job"]["job_id"]
            deadline = time.monotonic() + 8.0
            final = None
            while time.monotonic() < deadline:
                cur = self.alice._request_json("GET", f"/api/v1/jobs/{jid}")["job"]
                if cur["status"] in ("programmed", "failed", "cancelled"):
                    final = cur
                    break
                time.sleep(0.1)
            self.assertIsNotNone(final)
            self.assertEqual(final["status"], "programmed")
            self.assertEqual(final["return_code"], 0)
            self.assertEqual(final["artifact_id"], aid)
            # Project artifact remains permanently stored after gateway finishes & cleans its job temp.
            self.assertTrue((self.store.project_artifacts_dir / f"{aid}.bit").is_file())
            self.assertFalse((gw_cfg.jobs_dir / f"{jid}.bit").exists())
        finally:
            rc.stop()
            jm.close()
            bm.close()

    def test_13_user_portal_removes_usb_jtag_badge_while_admin_keeps_diagnostics(self) -> None:
        html = (REPO_ROOT / "web" / "index.html").read_text(encoding="utf-8")
        admin_js = (REPO_ROOT / "web" / "static" / "js" / "admin.js").read_text(encoding="utf-8")
        u_start = html.index('id="user-portal"')
        a_start = html.index('id="admin-portal"')
        user_html = html[u_start:a_start]
        admin_html = html[a_start:]
        self.assertNotIn("USB-JTAG", user_html)
        self.assertIn("USB-JTAG", admin_html)
        self.assertIn("JTAG", admin_js)
        self.assertIn("jtag_identity_verified", admin_js)
        # Asset version query param bumped consistently.
        asset_urls = re.findall(r'(?:href|src)="(/static/[^"]+)"', html)
        self.assertEqual(len({u.split("?v=")[-1] for u in asset_urls}), 1)


if __name__ == "__main__":
    unittest.main()
