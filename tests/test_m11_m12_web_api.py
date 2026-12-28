"""Milestones 11-12 tests: Static web SPA serving, CSP/headers, traversal guards, Projects CRUD."""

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
from unittest.mock import patch

from common.boards import BoardProfile, SUPPORTED_BOARDS
from common.security import generate_self_signed_tls_cert
from host.client import HostClientError, NexusHostClient
from server.app import NexusServer
from server.db import CentralStore
from tests.test_m3_programmer import make_synthetic_bit


class TestMilestone11And12WebAPI(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.cert = self.root / "server.crt"
        self.key = self.root / "server.key"
        generate_self_signed_tls_cert(self.cert, self.key, hostname="127.0.0.1")
        self.store = CentralStore(self.root / "central.db", self.root / "bits")
        self.store.provision_gateway("gw-web-01", "Web Test GW")
        self.store.mark_gateway_online("gw-web-01")
        self.store.upsert_board_status(
            "gw-web-01",
            {
                "board_id": "pynq_z2",
                "display_name": "Digilent / TUL PYNQ-Z2",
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

    def test_static_frontend_and_security_headers(self) -> None:
        for path, expected_ct in (
            ("/", "text/html"),
            ("/static/css/styles.css", "text/css"),
            ("/static/js/api.js", "application/javascript"),
            ("/static/js/app.js", "application/javascript"),
        ):
            with urllib.request.urlopen(f"{self.url}{path}", context=self.ctx, timeout=5) as resp:
                self.assertEqual(resp.status, 200)
                self.assertIn(expected_ct, resp.headers.get("Content-Type", ""))
                self.assertIn("default-src 'self'", resp.headers.get("Content-Security-Policy", ""))
                self.assertEqual(resp.headers.get("X-Frame-Options"), "DENY")
                self.assertEqual(resp.headers.get("X-Content-Type-Options"), "nosniff")
                self.assertEqual(resp.headers.get("Referrer-Policy"), "no-referrer")
                body = resp.read().decode("utf-8")
                self.assertGreater(len(body), 100)

    def test_static_path_traversal_blocked(self) -> None:
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(f"{self.url}/static/../server/app.py", context=self.ctx, timeout=5)
        self.assertIn(ctx.exception.code, (400, 403, 404))

    def test_board_profiles_and_enriched_board_view(self) -> None:
        alice = NexusHostClient(self.url, ca_cert=self.cert)
        alice.register_user("alice", "AlicePass!99")
        alice.login("alice", "AlicePass!99")

        profiles = alice._request_json("GET", "/api/v1/board-profiles")["board_profiles"]
        pynq_prof = next(p for p in profiles if p["board_id"] == "pynq_z2")
        self.assertEqual(pynq_prof["access_modes"], ["jtag_sram"])
        self.assertNotIn("ssh_supported", pynq_prof)

        boards = alice.list_boards()
        pynq_board = next(b for b in boards if b["board_id"] == "pynq_z2")
        self.assertEqual(pynq_board["gateway_status"], "online")
        self.assertEqual(pynq_board["access_modes"], ["jtag_sram"])
        self.assertNotIn("ssh_status", pynq_board)

    def test_projects_crud_and_cross_user_isolation(self) -> None:
        alice = NexusHostClient(self.url, ca_cert=self.cert)
        bob = NexusHostClient(self.url, ca_cert=self.cert)
        alice.register_user("alice", "AlicePass!99")
        bob.register_user("bob", "BobPass!99")
        alice.login("alice", "AlicePass!99")
        bob.login("bob", "BobPass!99")

        created = alice._request_json(
            "POST",
            "/api/v1/projects",
            body={"name": "LED Blink v2", "board_id": "pynq_z2", "description": "1 Hz blink"},
        )["project"]
        pid = created["project_id"]
        self.assertEqual(created["fpga_part"], "xc7z020clg400-1")

        # Bob cannot see or delete Alice's project
        self.assertEqual(len(bob._request_json("GET", "/api/v1/projects")["projects"]), 0)
        with self.assertRaises(HostClientError) as del_err:
            bob._request_json("DELETE", f"/api/v1/projects/{pid}")
        self.assertEqual(del_err.exception.status, 403)

        # Alice can delete her own project
        alice._request_json("DELETE", f"/api/v1/projects/{pid}")
        self.assertEqual(len(alice._request_json("GET", "/api/v1/projects")["projects"]), 0)

    def _upload_raw(
        self,
        token: str,
        board_id: str,
        filename: str,
        payload: bytes,
        sha256: str,
        project_id: str | None = None,
    ) -> tuple[int, dict]:
        headers = {
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/octet-stream",
            "Content-Length": str(len(payload)),
            "X-Board-Id": board_id,
            "X-Filename": filename,
            "X-Bitstream-SHA256": sha256,
        }
        if project_id is not None:
            headers["X-Project-Id"] = project_id
        req = urllib.request.Request(f"{self.url}/api/v1/jobs", data=payload, headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, context=self.ctx, timeout=10) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            return exc.code, json.loads(exc.read().decode("utf-8"))

    def test_upload_with_selected_project_updates_only_that_project(self) -> None:
        alice = NexusHostClient(self.url, ca_cert=self.cert)
        alice.register_user("alice", "AlicePass!99")
        alice.login("alice", "AlicePass!99")
        alice.reserve_board("pynq_z2", ttl_seconds=300)

        p1 = alice._request_json("POST", "/api/v1/projects", body={"name": "Blink A", "board_id": "pynq_z2"})["project"]
        p2 = alice._request_json("POST", "/api/v1/projects", body={"name": "Blink B", "board_id": "pynq_z2"})["project"]

        payload = make_synthetic_bit()
        sha = hashlib.sha256(payload).hexdigest()
        status, body = self._upload_raw(alice.token, "pynq_z2", "blink_a.bit", payload, sha, project_id=p1["project_id"])
        self.assertEqual(status, 202)
        self.assertEqual(body["project"]["project_id"], p1["project_id"])
        self.assertEqual(body["project"]["last_bitstream_name"], "blink_a.bit")
        self.assertEqual(body["project"]["last_bitstream_sha256"], sha)
        self.assertEqual(body["project"]["last_bitstream_size"], len(payload))

        # Re-read projects from DB: only p1 is updated, p2 remains untouched.
        projects = {p["project_id"]: p for p in alice._request_json("GET", "/api/v1/projects")["projects"]}
        self.assertEqual(projects[p1["project_id"]]["last_bitstream_name"], "blink_a.bit")
        self.assertEqual(projects[p1["project_id"]]["last_bitstream_sha256"], sha)
        self.assertEqual(projects[p1["project_id"]]["last_bitstream_size"], len(payload))
        self.assertIsNone(projects[p2["project_id"]]["last_bitstream_name"])
        self.assertIsNone(projects[p2["project_id"]]["last_bitstream_sha256"])
        self.assertIsNone(projects[p2["project_id"]]["last_bitstream_size"])

    def test_upload_without_project_still_works(self) -> None:
        alice = NexusHostClient(self.url, ca_cert=self.cert)
        alice.register_user("alice", "AlicePass!99")
        alice.login("alice", "AlicePass!99")
        alice.reserve_board("pynq_z2", ttl_seconds=300)

        p1 = alice._request_json("POST", "/api/v1/projects", body={"name": "Unlinked", "board_id": "pynq_z2"})["project"]
        payload = make_synthetic_bit()
        sha = hashlib.sha256(payload).hexdigest()
        status, body = self._upload_raw(alice.token, "pynq_z2", "standalone.bit", payload, sha)
        self.assertEqual(status, 202)
        self.assertNotIn("project", body)
        self.assertEqual(body["job"]["filename"], "standalone.bit")

        after = alice._request_json("GET", "/api/v1/projects")["projects"][0]
        self.assertEqual(after["project_id"], p1["project_id"])
        self.assertIsNone(after["last_bitstream_name"])

    def test_upload_invalid_unauthorized_and_mismatched_project_rejected(self) -> None:
        alice = NexusHostClient(self.url, ca_cert=self.cert)
        bob = NexusHostClient(self.url, ca_cert=self.cert)
        alice.register_user("alice", "AlicePass!99")
        bob.register_user("bob", "BobPass!99")
        alice.login("alice", "AlicePass!99")
        bob.login("bob", "BobPass!99")
        alice.reserve_board("pynq_z2", ttl_seconds=300)

        bob_proj = bob._request_json("POST", "/api/v1/projects", body={"name": "Bob Private", "board_id": "pynq_z2"})["project"]
        payload = make_synthetic_bit()
        sha = hashlib.sha256(payload).hexdigest()
        bits_dir = self.store.bitstreams_dir

        # Malformed project ID
        st_bad, err_bad = self._upload_raw(alice.token, "pynq_z2", "a.bit", payload, sha, project_id="../escape")
        self.assertEqual(st_bad, 400)
        self.assertEqual(err_bad["error"]["code"], "invalid_project_id")

        # Nonexistent project ID
        st_404, err_404 = self._upload_raw(alice.token, "pynq_z2", "a.bit", payload, sha, project_id="does-not-exist-001")
        self.assertEqual(st_404, 404)
        self.assertEqual(err_404["error"]["code"], "project_not_found")

        # Unauthorized project owned by Bob
        st_403, err_403 = self._upload_raw(alice.token, "pynq_z2", "a.bit", payload, sha, project_id=bob_proj["project_id"])
        self.assertEqual(st_403, 403)
        self.assertEqual(err_403["error"]["code"], "forbidden")
        bob_after = bob._request_json("GET", "/api/v1/projects")["projects"][0]
        self.assertIsNone(bob_after["last_bitstream_name"])

        # Project targeting a different board ID
        other_board = BoardProfile(
            board_id="mock_other",
            display_name="Mock Other",
            fpga_part="xc7a100tcsg324-1",
            jtag_model="xc7a100t",
            family="artix7",
            manufacturer="xilinx",
            usb_vid="0403",
            usb_pid="6010",
            programmer="openFPGALoader",
            programmer_board_id="mock_other",
        )
        with patch.dict(SUPPORTED_BOARDS, {"mock_other": other_board}):
            alice_other = alice._request_json(
                "POST", "/api/v1/projects", body={"name": "Other Board Proj", "board_id": "mock_other"}
            )["project"]
            st_mm, err_mm = self._upload_raw(
                alice.token, "pynq_z2", "a.bit", payload, sha, project_id=alice_other["project_id"]
            )
            self.assertEqual(st_mm, 400)
            self.assertEqual(err_mm["error"]["code"], "project_board_mismatch")

        # None of the rejected uploads may leave stored bitstreams behind.
        self.assertEqual(list(bits_dir.iterdir()), [])

    def test_failed_uploads_do_not_update_project_metadata(self) -> None:
        alice = NexusHostClient(self.url, ca_cert=self.cert)
        alice.register_user("alice", "AlicePass!99")
        alice.login("alice", "AlicePass!99")
        alice.reserve_board("pynq_z2", ttl_seconds=300)

        proj = alice._request_json("POST", "/api/v1/projects", body={"name": "Guard Test", "board_id": "pynq_z2"})["project"]
        pid = proj["project_id"]
        orig_updated = proj["updated_at"]

        # 1. Wrong SHA-256
        payload = make_synthetic_bit()
        st1, _ = self._upload_raw(alice.token, "pynq_z2", "bad_sha.bit", payload, "0" * 64, project_id=pid)
        self.assertEqual(st1, 400)

        # 2. Wrong FPGA part in .bit header
        wrong_part = make_synthetic_bit(part="xc7a100tcsg324-1")
        st2, _ = self._upload_raw(
            alice.token, "pynq_z2", "wrong_part.bit", wrong_part, hashlib.sha256(wrong_part).hexdigest(), project_id=pid
        )
        self.assertEqual(st2, 400)

        # 3. Invalid extension
        st3, _ = self._upload_raw(
            alice.token, "pynq_z2", "not_a_bit.txt", payload, hashlib.sha256(payload).hexdigest(), project_id=pid
        )
        self.assertEqual(st3, 400)

        # 4. Empty upload
        st4, _ = self._upload_raw(alice.token, "pynq_z2", "empty.bit", b"", hashlib.sha256(b"").hexdigest(), project_id=pid)
        self.assertEqual(st4, 400)

        after = alice._request_json("GET", "/api/v1/projects")["projects"][0]
        self.assertIsNone(after["last_bitstream_name"])
        self.assertIsNone(after["last_bitstream_sha256"])
        self.assertIsNone(after["last_bitstream_size"])
        self.assertEqual(after["updated_at"], orig_updated)
        self.assertEqual(list(self.store.bitstreams_dir.iterdir()), [])

    def test_frontend_wires_upload_project_header(self) -> None:
        api_js = Path("/home/sahiln/fpga-nexus/web/static/js/api.js").read_text(encoding="utf-8")
        app_js = Path("/home/sahiln/fpga-nexus/web/static/js/app.js").read_text(encoding="utf-8")
        index_html = Path("/home/sahiln/fpga-nexus/web/index.html").read_text(encoding="utf-8")
        self.assertIn("X-Project-Id", api_js)
        self.assertIn("submitJobFromArtifact(boardId, projectId, artifactId)", app_js)
        self.assertIn('$("upload-project").value', app_js)
        self.assertIn("Last Bitstream", index_html)


if __name__ == "__main__":
    unittest.main()
