"""SQL injection, input validation, rate limiting, PRAGMA & security header tests."""

from __future__ import annotations

import hashlib
import json
import ssl
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from common.security import generate_self_signed_tls_cert
from host.client import HostClientError, NexusHostClient
from server.app import NexusServer
from server.db import CentralStore
from tests.test_m3_programmer import make_synthetic_bit


class TestSecurityAndSQLiHardening(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.cert = self.root / "server.crt"
        self.key = self.root / "server.key"
        generate_self_signed_tls_cert(self.cert, self.key, hostname="127.0.0.1")

        self.store = CentralStore(self.root / "central.db", self.root / "bits")
        self.store.provision_gateway("gw-sec-01", "Sec GW")
        self.store.mark_gateway_online("gw-sec-01")
        self.store.upsert_board_status(
            "gw-sec-01",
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
        self.url = f"https://127.0.0.1:{self.server.server_address[1]}"
        self.ctx = ssl.create_default_context(cafile=str(self.cert))
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.store.close()
        self.tmp.cleanup()

    def _raw_req(self, method: str, path: str, *, headers: dict | None = None, data: bytes | None = None) -> tuple[int, dict, dict]:
        req = urllib.request.Request(f"{self.url}{path}", data=data, headers=headers or {}, method=method)
        try:
            with urllib.request.urlopen(req, context=self.ctx, timeout=5) as resp:
                return resp.status, dict(resp.headers), json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return exc.code, dict(exc.headers), json.loads(exc.read().decode("utf-8"))

    def test_sqlite_security_pragmas_enabled(self) -> None:
        with self.store._lock:
            self.assertEqual(self.store._conn.execute("PRAGMA trusted_schema;").fetchone()[0], 0)
            self.assertEqual(self.store._conn.execute("PRAGMA secure_delete;").fetchone()[0], 1)
            self.assertEqual(self.store._conn.execute("PRAGMA foreign_keys;").fetchone()[0], 1)
            self.assertEqual(self.store._conn.execute("PRAGMA journal_mode;").fetchone()[0].lower(), "wal")
            self.assertEqual(self.store._conn.execute("PRAGMA busy_timeout;").fetchone()[0], 5000)

    def test_sqli_payloads_rejected_or_safely_parameterized(self) -> None:
        alice = NexusHostClient(self.url, ca_cert=self.cert)
        alice.register_user("alice", "AlicePass!99")
        alice.login("alice", "AlicePass!99")
        alice.reserve_board("pynq_z2", ttl_seconds=300)

        # Register SQLi / NUL / homoglyph usernames -> 400
        for bad_user in ("admin' OR '1'='1", "bob'; DROP TABLE users;--", "ali\x00ce", "αlice"):
            with self.assertRaises(HostClientError) as err:
                alice.register_user(bad_user, "StrongPass!99")
            self.assertEqual(err.exception.status, 400)

        # Login SQLi -> 401 (never bypasses auth)
        for bad_login in ("' OR 1=1 --", "alice'--", "admin' UNION SELECT 1,2,3,4,5--"):
            with self.assertRaises(HostClientError) as err:
                alice.login(bad_login, "anything")
            self.assertEqual(err.exception.status, 401)

        # Re-login alice after testing failed logins on other strings
        alice.login("alice", "AlicePass!99")

        # Project with SQLi text is stored strictly as literal string; NUL byte rejected
        sqli_name = "Blink'); DROP TABLE users;--"
        proj = alice._request_json(
            "POST",
            "/api/v1/projects",
            body={"name": sqli_name, "board_id": "pynq_z2", "description": "' OR '1'='1"},
        )["project"]
        self.assertEqual(proj["name"], sqli_name)
        self.assertEqual(proj["description"], "' OR '1'='1")
        with self.assertRaises(HostClientError) as nul_p:
            alice._request_json("POST", "/api/v1/projects", body={"name": "Bad\x00Proj", "board_id": "pynq_z2"})
        self.assertEqual(nul_p.exception.status, 400)

        # Bad host_id / reserve bool ttl / deprecated /api/v1/sessions -> 400/404
        with self.assertRaises(HostClientError) as bad_host:
            alice._request_json("POST", "/api/v1/hosts/register", body={"hostname": "dev", "host_id": "h'; DROP TABLE hosts;--"})
        self.assertEqual(bad_host.exception.status, 400)

        with self.assertRaises(HostClientError) as gone_ssh:
            alice._request_json("POST", "/api/v1/sessions", body={"board_id": "pynq_z2"})
        self.assertEqual(gone_ssh.exception.status, 404)

        with self.assertRaises(HostClientError) as bad_hw:
            alice._request_json("POST", "/api/v1/jobs/nonexistent'OR'1/hardware-confirm", body={"status": "passed_user_visual_confirmation"})
        self.assertEqual(bad_hw.exception.status, 404)

        # Job upload headers with SQLi -> 400 before writing to disk
        payload = make_synthetic_bit()
        good_sha = hashlib.sha256(payload).hexdigest()
        for hdr_override in (
            {"X-Board-Id": "pynq_z2' OR '1'='1"},
            {"X-Host-Id": "h'; DROP TABLE hosts;--"},
            {"X-Bitstream-SHA256": "' OR 1=1--"},
            {"X-Project-Id": "p' OR 1=1--"},
        ):
            headers = {
                "Authorization": f"Bearer {alice.token}",
                "Content-Type": "application/octet-stream",
                "Content-Length": str(len(payload)),
                "X-Board-Id": "pynq_z2",
                "X-Filename": "test.bit",
                "X-Bitstream-SHA256": good_sha,
                **hdr_override,
            }
            st, _, _ = self._raw_req("POST", "/api/v1/jobs", headers=headers, data=payload)
            self.assertEqual(st, 400, f"expected 400 for {hdr_override}, got {st}")
        self.assertEqual(list(self.store.bitstreams_dir.iterdir()), [])

        # Admin audit limit SQLi -> clean 400 (not 500)
        self.store.create_user("secadmin", "AdminPass!99", role="admin")
        adm = NexusHostClient(self.url, ca_cert=self.cert)
        adm.login("secadmin", "AdminPass!99")
        st_lim, _, body_lim = self._raw_req(
            "GET",
            "/api/v1/audit?limit=1%27%20OR%201=1--",
            headers={"Authorization": f"Bearer {adm.token}"},
        )
        self.assertEqual(st_lim, 400)
        self.assertEqual(body_lim["error"]["code"], "invalid_limit")

        # Null byte in path -> 400
        st_nul, _, _ = self._raw_req("GET", "/api/v1/boards%00")
        self.assertEqual(st_nul, 400)

        # Confirm users table is intact
        with self.store._lock:
            count = self.store._conn.execute("SELECT COUNT(*) FROM users").fetchone()[0]
        self.assertEqual(count, 2)

    def test_login_rate_limiting_and_security_headers(self) -> None:
        self.store.create_user("target_u", "CorrectPass!99", role="user")
        for i in range(10):
            st, hdrs, _ = self._raw_req(
                "POST",
                "/api/v1/auth/login",
                headers={"Content-Type": "application/json"},
                data=json.dumps({"username": "target_u", "password": f"WrongPass!{i}"}).encode("utf-8"),
            )
            self.assertEqual(st, 401)
            self.assertEqual(hdrs.get("Permissions-Policy"), "camera=(), microphone=(), geolocation=()")
            self.assertEqual(hdrs.get("Cross-Origin-Opener-Policy"), "same-origin")

        st_429, hdrs_429, body_429 = self._raw_req(
            "POST",
            "/api/v1/auth/login",
            headers={"Content-Type": "application/json"},
            data=json.dumps({"username": "target_u", "password": "WrongPass!99"}).encode("utf-8"),
        )
        self.assertEqual(st_429, 429)
        self.assertEqual(body_429["error"]["code"], "rate_limited")
        self.assertIn("Retry-After", hdrs_429)


if __name__ == "__main__":
    unittest.main()
