"""Comprehensive security regression tests for the FPGA Nexus Security Audit & Hardening."""

from __future__ import annotations

import hashlib
import json
import os
import socket
import ssl
import stat
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from common.security import generate_self_signed_tls_cert, hash_password, verify_password
from common.ws import connect_ws
from gateway.config import GatewayConfig
from gateway.hardware.detector import validate_busdev_num, validate_ftdi_serial
from gateway.hardware.inventory import validate_usb_path
from gateway.services.board_manager import BoardManager
from gateway.services.job_manager import GatewayJobManager
from gateway.services.programmer import FPGAProgrammer, build_openfpgaloader_command
from gateway.services.remote_client import GatewayRemoteClient, SAFE_DOWNLOAD_PATH_RE
from common.boards import get_board_profile
from server.app import NexusServer, SlidingWindowLimiter
from server.db import CentralStore, ServerStoreError, _csv_safe
from tests.test_m3_programmer import make_synthetic_bit


class TestSecurityAuditHardening(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.cert = self.root / "server.crt"
        self.key = self.root / "server.key"
        generate_self_signed_tls_cert(self.cert, self.key, hostname="127.0.0.1")

        self.store = CentralStore(self.root / "central.db", self.root / "bitstreams")
        _, self.gw1_tok = self.store.provision_gateway("gw-1", "Primary GW")
        _, self.gw2_tok = self.store.provision_gateway("gw-2", "Secondary GW")
        self.store.mark_gateway_online("gw-1")
        self.store.mark_gateway_online("gw-2")
        self.store.upsert_board_status(
            "gw-1",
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
        self.alice = self.store.create_user("alice", "AliceStrongPass!1", role="user")
        self.bob = self.store.create_user("bob", "BobStrongPass!2", role="user")
        self.admin = self.store.create_user("admin1", "AdminStrongPass!3", role="admin")

        self.server = NexusServer(("127.0.0.1", 0), self.store, tls_cert=self.cert, tls_key=self.key)
        self.port = self.server.server_address[1]
        self.url = f"https://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.ctx = ssl.create_default_context(cafile=str(self.cert))

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)
        self.store.close()
        self.tmp.cleanup()

    def _http(self, method: str, path: str, *, token: str = "", body: bytes | None = None, headers: dict | None = None):
        hdrs = dict(headers or {})
        if token:
            hdrs["Authorization"] = f"Bearer {token}"
        req = urllib.request.Request(f"{self.url}{path}", data=body, headers=hdrs, method=method)
        try:
            with urllib.request.urlopen(req, context=self.ctx, timeout=5) as resp:
                return resp.status, dict(resp.headers), resp.read()
        except urllib.error.HTTPError as err:
            return err.code, dict(err.headers), err.read()

    def _login(self, u: str, p: str) -> str:
        st, _, raw = self._http(
            "POST", "/api/v1/auth/login",
            body=json.dumps({"username": u, "password": p}).encode(),
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(st, 200)
        return json.loads(raw)["token"]

    def test_sec01_scrypt_cost_bounds_and_key_file_mode(self) -> None:
        self.assertEqual(stat.S_IMODE(self.key.lstat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.store.db_path.lstat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(self.store.bitstreams_dir.lstat().st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(self.store.project_artifacts_dir.lstat().st_mode), 0o700)

        good = hash_password("StrongPass!123")
        self.assertTrue(verify_password("StrongPass!123", good))
        # Absurd N (CPU/RAM DoS), non-power-of-2 N, absurd r/p, short salt all fail closed fast.
        for bad_hash in (
            f"scrypt${1 << 24}$8$1$AAAAAAAAAAAAAAAAAAAAAA==$AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
            "scrypt$15000$8$1$AAAAAAAAAAAAAAAAAAAAAA==$AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
            "scrypt$16384$99$1$AAAAAAAAAAAAAAAAAAAAAA==$AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
            "scrypt$16384$8$99$AAAAAAAAAAAAAAAAAAAAAA==$AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
            "scrypt$16384$8$1$AAAA$AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA=",
        ):
            self.assertFalse(verify_password("StrongPass!123", bad_hash))

    def test_sec02_gateway_status_allowlist_and_terminal_immutability(self) -> None:
        tok = self._login("alice", "AliceStrongPass!1")
        self.store.reserve_board("pynq_z2", self.alice)
        bit = make_synthetic_bit()
        sha = hashlib.sha256(bit).hexdigest()
        st, _, raw = self._http(
            "POST", "/api/v1/jobs", token=tok, body=bit,
            headers={"Content-Type": "application/octet-stream", "X-Board-Id": "pynq_z2", "X-Filename": "a.bit", "X-Bitstream-SHA256": sha},
        )
        self.assertEqual(st, 202)
        jid = json.loads(raw)["job"]["job_id"]

        # Cancel job, then attempt spoofed gateway overwrite -> must remain cancelled!
        self.store.cancel_remote_job(jid, self.alice, reason="stop")
        self.store.update_job_from_gateway("gw-1", jid, status="programmed", return_code=0, hardware_test_status="passed_user_visual_confirmation")
        after = self.store.get_remote_job(jid, viewer=self.alice)
        self.assertEqual(after["status"], "cancelled")

        # Invalid status / hardware_test_status strings rejected silently.
        self.store.reserve_board("pynq_z2", self.alice) if not self.store.get_board("pynq_z2")["reservation"] else None
        st2, _, raw2 = self._http(
            "POST", "/api/v1/jobs", token=tok, body=bit,
            headers={"Content-Type": "application/octet-stream", "X-Board-Id": "pynq_z2", "X-Filename": "b.bit", "X-Bitstream-SHA256": sha},
        )
        jid2 = json.loads(raw2)["job"]["job_id"]
        self.store.update_job_from_gateway("gw-1", jid2, status="pwned_status", hardware_test_status="fake_hw")
        self.assertEqual(self.store.get_remote_job(jid2, viewer=self.alice)["status"], "queued")

        # Gateway 2 cannot mutate Gateway 1's job!
        self.store.update_job_from_gateway("gw-2", jid2, status="failed", error_code="spoof")
        self.assertEqual(self.store.get_remote_job(jid2, viewer=self.alice)["status"], "queued")

    def test_sec03_symlink_download_blocked_and_gateway_download_path_regex(self) -> None:
        # Strict download_path regex blocks traversal/query/fragment SSRF to gateway token leak.
        self.assertIsNotNone(SAFE_DOWNLOAD_PATH_RE.match("/api/v1/gateway/jobs/abc-123_def/bitstream"))
        for bad_path in (
            "/api/v1/gateway/jobs/../audit",
            "/api/v1/gateway/jobs/abc/bitstream?x=1",
            "/api/v1/gateway/jobs/abc/bitstream#frag",
            "/api/v1/gateway/jobs/../../etc/passwd/bitstream",
            "https://evil.example/api/v1/gateway/jobs/abc/bitstream",
        ):
            self.assertIsNone(SAFE_DOWNLOAD_PATH_RE.match(bad_path), bad_path)

        # Symlink inside bitstreams_dir pointing to /etc/hostname must never be served to gateway.
        tok = self._login("alice", "AliceStrongPass!1")
        self.store.reserve_board("pynq_z2", self.alice)
        bit = make_synthetic_bit()
        sha = hashlib.sha256(bit).hexdigest()
        st, _, raw = self._http(
            "POST", "/api/v1/jobs", token=tok, body=bit,
            headers={"Content-Type": "application/octet-stream", "X-Board-Id": "pynq_z2", "X-Filename": "s.bit", "X-Bitstream-SHA256": sha},
        )
        jid = json.loads(raw)["job"]["job_id"]
        target = self.store.bitstreams_dir / f"{jid}.bit"
        target.unlink()
        secret_file = self.root / "outside.secret"
        secret_file.write_text("TOP_SECRET")
        target.symlink_to(secret_file)
        st_dl, _, body_dl = self._http("GET", f"/api/v1/gateway/jobs/{jid}/bitstream", token=self.gw1_tok)
        self.assertEqual(st_dl, 404)
        self.assertNotIn(b"TOP_SECRET", body_dl)

    def test_sec04_limiter_memory_bound_server_banner_and_invalid_limits(self) -> None:
        lim = SlidingWindowLimiter(max_attempts=5, window_seconds=60.0, max_keys=50)
        for i in range(500):
            lim.check_and_record(f"attacker-user-{i}")
        self.assertLessEqual(len(lim._hits), 50)

        # Server banner must not leak Python version; bad Content-Type -> 415; bad limit -> 400; null DELETE -> 400.
        st, hdrs, _ = self._http("GET", "/health")
        self.assertEqual(st, 200)
        self.assertNotIn("Python", hdrs.get("Server", ""))

        st_ct, _, _ = self._http("POST", "/api/v1/auth/login", body=b"abc=1", headers={"Content-Type": "text/plain"})
        self.assertEqual(st_ct, 415)

        adm_tok = self._login("admin1", "AdminStrongPass!3")
        for path in ("/api/v1/admin/jobs?limit=abc", "/api/v1/admin/reservations?limit=xyz", "/api/v1/admin/audit?limit=nope"):
            st_bad, _, _ = self._http("GET", path, token=adm_tok)
            self.assertEqual(st_bad, 400, path)

        # Raw DELETE containing %00 must return 400 cleanly.
        st_nul, _, _ = self._http("DELETE", "/api/v1/projects/abc%00def", token=adm_tok)
        self.assertEqual(st_nul, 400)

    def test_sec05_cross_gateway_board_hijack_blocked_and_ws_key_validated(self) -> None:
        # Online gw-1 owns pynq_z2; gw-2 attempting to claim pynq_z2 must be blocked & audited.
        self.store.upsert_board_status(
            "gw-2",
            {
                "board_id": "pynq_z2",
                "display_name": "Evil Board",
                "fpga_part": "xc7z020clg400-1",
                "usb_detected": True,
                "jtag_detected": True,
                "hardware_detected": True,
                "detected_fpga_model": "xc7z020",
                "operational_status": "operational",
                "last_scan_at": datetime.now(timezone.utc).isoformat(),
            },
        )
        self.assertEqual(self.store.get_board("pynq_z2")["gateway_id"], "gw-1")
        actions = [r["action"] for r in self.store.list_audit_logs(20)]
        self.assertIn("board_hijack_blocked", actions)

        # Malformed Sec-WebSocket-Key rejected during handshake.
        raw_sock = socket.create_connection(("127.0.0.1", self.port), timeout=5)
        with self.ctx.wrap_socket(raw_sock, server_hostname="127.0.0.1") as tls:
            tls.sendall(
                f"GET /ws/gateway HTTP/1.1\r\nHost: 127.0.0.1:{self.port}\r\n"
                f"Authorization: Bearer {self.gw1_tok}\r\n"
                "Upgrade: websocket\r\nConnection: Upgrade\r\n"
                "Sec-WebSocket-Key: not-a-16-byte-key\r\n"
                "Sec-WebSocket-Version: 13\r\n\r\n".encode("ascii")
            )
            resp = tls.recv(2048).decode("utf-8", errors="ignore")
        self.assertIn("400", resp.splitlines()[0])

        # Unauthenticated WS rejected 401.
        with self.assertRaises(Exception):
            connect_ws(f"wss://127.0.0.1:{self.port}/ws/gateway", ssl_context=self.ctx, timeout=2.0)

    def test_sec06_filename_traversal_on_jobs_and_csv_leading_space_formula(self) -> None:
        tok = self._login("alice", "AliceStrongPass!1")
        self.store.reserve_board("pynq_z2", self.alice)
        bit = make_synthetic_bit()
        sha = hashlib.sha256(bit).hexdigest()
        for bad_name in ("../evil.bit", "dir/evil.bit", "dir\\evil.bit"):
            st, _, _ = self._http(
                "POST", "/api/v1/jobs", token=tok, body=bit,
                headers={"Content-Type": "application/octet-stream", "X-Board-Id": "pynq_z2", "X-Filename": bad_name, "X-Bitstream-SHA256": sha},
            )
            self.assertEqual(st, 400, bad_name)

        self.assertEqual(_csv_safe("  =CMD()"), "'  =CMD()")
        self.assertEqual(_csv_safe("+1234"), "'+1234")
        self.assertEqual(_csv_safe("\t@evil"), "'\t@evil")
        self.assertEqual(_csv_safe("normal"), "normal")

    def test_sec07_command_injection_selectors_and_xss_payload_safety(self) -> None:
        for bad_bd in ("001:002;id", "001:002$(whoami)", "../1:2"):
            with self.assertRaises(ValueError):
                validate_busdev_num(bad_bd)
        for bad_ser in ("1234;rm -rf /", "`id`", "a/b"):
            with self.assertRaises(ValueError):
                validate_ftdi_serial(bad_ser)
        for bad_up in ("pci-0000:00:14.0-usb-0:1;id", "../../etc/passwd"):
            with self.assertRaises(ValueError):
                validate_usb_path(bad_up)

        cmd = build_openfpgaloader_command("/usr/bin/openFPGALoader", get_board_profile("pynq_z2"), "/tmp/safe.bit", busdev_num="001:005")
        self.assertEqual(cmd, ["/usr/bin/openFPGALoader", "-b", "pynq_z2", "--busdev-num", "001:005", "/tmp/safe.bit"])

        # XSS payload stored as project name is returned purely as JSON (never rendered via innerHTML).
        tok = self._login("alice", "AliceStrongPass!1")
        xss = "<script>alert(1)</script>"
        st, hdrs, raw = self._http(
            "POST", "/api/v1/projects", token=tok,
            body=json.dumps({"name": xss, "board_id": "pynq_z2", "description": xss}).encode(),
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(st, 201)
        self.assertEqual(hdrs.get("X-Content-Type-Options"), "nosniff")
        self.assertEqual(json.loads(raw)["project"]["name"], xss)

    def test_sec08_unauthenticated_and_privilege_escalation_blocked(self) -> None:
        for path in ("/api/v1/boards", "/api/v1/projects", "/api/v1/jobs", "/api/v1/admin/dashboard", "/api/v1/gateways"):
            st, _, _ = self._http("GET", path)
            self.assertEqual(st, 401, path)

        # Self-registration with role=admin in JSON body must still yield role=user.
        st_reg, _, raw_reg = self._http(
            "POST", "/api/v1/auth/register",
            body=json.dumps({"username": "mallory", "password": "MalloryPassword!9", "role": "admin"}).encode(),
            headers={"Content-Type": "application/json"},
        )
        self.assertEqual(st_reg, 201)
        self.assertEqual(json.loads(raw_reg)["user"]["role"], "user")


if __name__ == "__main__":
    unittest.main()
