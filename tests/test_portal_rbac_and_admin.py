"""Regression tests for Separated User/Admin Portals, RBAC, Account Mgmt, Maintenance, Settings & CSV."""

from __future__ import annotations

import tempfile
import threading
import unittest
import urllib.error
import urllib.request
import ssl
from datetime import datetime, timezone
from pathlib import Path

from common.security import generate_self_signed_tls_cert
from host.client import HostClientError, NexusHostClient
from server.app import NexusServer
from server.db import CentralStore
from tests.test_m3_programmer import make_synthetic_bit


class TestPortalRbacAndAdmin(unittest.TestCase):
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
        self.store.provision_gateway("gw-rbac", "RBAC Gateway")
        self.store.mark_gateway_online("gw-rbac")
        self.store.upsert_board_status(
            "gw-rbac",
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
                "usb_identity": {"busdev_num": "001:021", "ftdi_serial": "1234-tul"},
            },
        )
        self.admin_rec = self.store.create_user("admin1", "AdminPass!123", role="admin", full_name="Lab Admin", email="admin@example.edu")
        self.alice_rec = self.store.create_user("alice", "AlicePass!123", role="user", full_name="Alice User", email="alice@example.edu")
        self.bob_rec = self.store.create_user("bob", "BobPass!1234", role="user", full_name="=SUM(1+1)", email="bob@example.edu")

        self.server = NexusServer(("127.0.0.1", 0), self.store, tls_cert=self.cert, tls_key=self.key)
        self.port = self.server.server_address[1]
        self.url = f"https://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

        self.admin = NexusHostClient(self.url, ca_cert=self.cert)
        self.admin.login("admin1", "AdminPass!123")
        self.alice = NexusHostClient(self.url, ca_cert=self.cert)
        self.alice.login("alice", "AlicePass!123")
        self.bob = NexusHostClient(self.url, ca_cert=self.cert)
        self.bob.login("bob", "BobPass!1234")

        self.bit = self.root / "demo.bit"
        self.bit.write_bytes(make_synthetic_bit())

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)
        self.store.close()
        self.tmp.cleanup()

    def _raw_get(self, path: str, token: str) -> tuple[int, str]:
        ctx = ssl.create_default_context(cafile=str(self.cert))
        req = urllib.request.Request(
            f"{self.url}{path}",
            headers={"Authorization": f"Bearer {token}"},
            method="GET",
        )
        try:
            with urllib.request.urlopen(req, context=ctx, timeout=5) as resp:
                return resp.status, resp.read().decode("utf-8")
        except urllib.error.HTTPError as err:
            return err.code, err.read().decode("utf-8")

    def test_1_user_and_admin_login_role_identification(self) -> None:
        me_u = self.alice._request_json("GET", "/api/v1/auth/me")
        self.assertEqual(me_u["user"]["role"], "user")
        self.assertEqual(me_u["user"]["status"], "active")
        self.assertIn("policy", me_u)
        me_a = self.admin._request_json("GET", "/api/v1/auth/me")
        self.assertEqual(me_a["user"]["role"], "admin")

    def test_2_user_blocked_from_all_admin_endpoints(self) -> None:
        uid = self.bob_rec["user_id"]
        for method, path, body in (
            ("GET", "/api/v1/admin/dashboard", None),
            ("GET", "/api/v1/admin/analytics", None),
            ("GET", "/api/v1/admin/users", None),
            ("GET", f"/api/v1/admin/users/{uid}", None),
            ("POST", f"/api/v1/admin/users/{uid}/suspend", {}),
            ("POST", f"/api/v1/admin/users/{uid}/role", {"role": "admin"}),
            ("GET", "/api/v1/admin/reservations", None),
            ("GET", "/api/v1/admin/boards", None),
            ("POST", "/api/v1/admin/boards/pynq_z2/maintenance", {"enabled": True}),
            ("GET", "/api/v1/admin/jobs", None),
            ("GET", "/api/v1/admin/projects", None),
            ("GET", "/api/v1/admin/settings", None),
            ("PATCH", "/api/v1/admin/settings", {"maintenance_mode": True}),
            ("GET", "/api/v1/admin/audit", None),
            ("GET", "/api/v1/gateways", None),
            ("GET", "/api/v1/audit", None),
            ("POST", "/api/v1/boards/pynq_z2/scan", {}),
        ):
            with self.assertRaises(HostClientError) as ctx:
                self.alice._request_json(method, path, body=body)
            self.assertEqual(ctx.exception.status, 403, f"Expected 403 for {method} {path}")

        for kind in ("users", "jobs", "reservations", "audit"):
            st, _ = self._raw_get(f"/api/v1/admin/reports/{kind}.csv", self.alice.token)
            self.assertEqual(st, 403)

    def test_3_non_admin_board_redaction_vs_admin_diagnostics(self) -> None:
        ub = self.alice.list_boards()[0]
        for secret_field in (
            "gateway_id",
            "gateway_heartbeat_age_seconds",
            "gateway_last_heartbeat_at",
            "usb_identity",
            "usb_detected",
            "jtag_detected",
            "jtag_identity_verified",
            "last_scan_at",
        ):
            self.assertNotIn(secret_field, ub)
        self.assertEqual(ub["availability"], "available")

        ab = self.admin.list_boards()[0]
        self.assertEqual(ab["gateway_id"], "gw-rbac")
        self.assertEqual(ab["usb_identity"]["busdev_num"], "001:021")
        self.assertTrue(ab["jtag_identity_verified"])

    def test_4_cross_user_project_and_job_isolation(self) -> None:
        proj = self.alice._request_json(
            "POST",
            "/api/v1/projects",
            body={"name": "Alice Blink", "board_id": "pynq_z2", "description": "secret"},
        )["project"]
        pid = proj["project_id"]

        for method, path, body in (
            ("GET", f"/api/v1/projects/{pid}", None),
            ("PATCH", f"/api/v1/projects/{pid}", {"name": "Hacked"}),
            ("DELETE", f"/api/v1/projects/{pid}", None),
        ):
            with self.assertRaises(HostClientError) as ctx:
                self.bob._request_json(method, path, body=body)
            self.assertEqual(ctx.exception.status, 403)

        # Alice edits her own project cleanly.
        updated = self.alice._request_json(
            "PATCH", f"/api/v1/projects/{pid}", body={"name": "Alice Blink v2", "description": "updated"}
        )["project"]
        self.assertEqual(updated["name"], "Alice Blink v2")

        # Bob cannot access Alice's job.
        self.alice.reserve_board("pynq_z2")
        job = self.alice.submit_bitstream("pynq_z2", self.bit)["job"]
        jid = job["job_id"]
        for method, path, body in (
            ("GET", f"/api/v1/jobs/{jid}", None),
            ("GET", f"/api/v1/jobs/{jid}/logs", None),
            ("POST", f"/api/v1/jobs/{jid}/cancel", {}),
        ):
            with self.assertRaises(HostClientError) as ctx:
                self.bob._request_json(method, path, body=body)
            self.assertEqual(ctx.exception.status, 403)

    def test_5_account_suspension_pending_approval_and_last_admin_protection(self) -> None:
        bob_id = self.bob_rec["user_id"]
        admin_id = self.admin_rec["user_id"]

        # Suspend bob -> immediately revokes bob's active session & blocks login.
        self.admin._request_json("POST", f"/api/v1/admin/users/{bob_id}/suspend", body={})
        with self.assertRaises(HostClientError) as ctx:
            self.bob.list_boards()
        self.assertEqual(ctx.exception.status, 401)
        with self.assertRaises(HostClientError) as ctx_l:
            self.bob.login("bob", "BobPass!1234")
        self.assertEqual(ctx_l.exception.status, 403)

        # Reactivate bob -> login works again.
        self.admin._request_json("POST", f"/api/v1/admin/users/{bob_id}/reactivate", body={})
        self.bob.login("bob", "BobPass!1234")

        # Self-suspend & self-role-change blocked.
        with self.assertRaises(HostClientError) as ctx_s:
            self.admin._request_json("POST", f"/api/v1/admin/users/{admin_id}/suspend", body={})
        self.assertEqual(ctx_s.exception.status, 409)
        with self.assertRaises(HostClientError) as ctx_r:
            self.admin._request_json("POST", f"/api/v1/admin/users/{admin_id}/role", body={"role": "user"})
        self.assertEqual(ctx_r.exception.status, 409)

        # CLI last-admin demotion blocked.
        with self.assertRaises(Exception):
            self.store.set_user_role_cli("admin1", "user")

        # Approval-required registration policy keeps new user pending until approved.
        self.admin._request_json("PATCH", "/api/v1/admin/settings", body={"registration_policy": "approval_required"})
        anon = NexusHostClient(self.url, ca_cert=self.cert)
        reg = anon._request_json(
            "POST",
            "/api/v1/auth/register",
            body={"username": "carol", "password": "CarolPassword!123", "full_name": "Carol", "email": "carol@example.edu"},
        )
        self.assertTrue(reg["pending_approval"])
        with self.assertRaises(HostClientError) as ctx_p:
            anon.login("carol", "CarolPassword!123")
        self.assertEqual(ctx_p.exception.status, 403)

        self.admin._request_json("POST", f"/api/v1/admin/users/{reg['user']['user_id']}/approve", body={})
        anon.login("carol", "CarolPassword!123")

    def test_6_admin_dashboard_filters_maintenance_reservations_csv_and_audit(self) -> None:
        # Reserve, submit job, check admin jobs filtering & reservation cancel rules.
        self.alice.reserve_board("pynq_z2", ttl_seconds=600)
        job = self.alice.submit_bitstream("pynq_z2", self.bit)["job"]
        res_rows = self.admin._request_json("GET", "/api/v1/admin/reservations?status=active")["reservations"]
        self.assertEqual(len(res_rows), 1)
        rid = res_rows[0]["reservation_id"]

        # Cancel blocked while job is queued.
        with self.assertRaises(HostClientError) as ctx_b:
            self.admin._request_json("POST", f"/api/v1/admin/reservations/{rid}/cancel", body={})
        self.assertEqual(ctx_b.exception.status, 409)

        # Cancel job, then admin cancels reservation cleanly.
        self.alice._request_json("POST", f"/api/v1/jobs/{job['job_id']}/cancel", body={})
        self.admin._request_json("POST", f"/api/v1/admin/reservations/{rid}/cancel", body={})
        self.assertEqual(self.alice.list_boards()[0]["availability"], "available")

        # Mark board maintenance -> user sees MAINTENANCE and cannot reserve.
        self.admin._request_json("POST", "/api/v1/admin/boards/pynq_z2/maintenance", body={"enabled": True, "note": "Cable check"})
        ub = self.alice.list_boards()[0]
        self.assertEqual(ub["availability"], "maintenance")
        self.assertEqual(ub["display_status"], "MAINTENANCE")
        with self.assertRaises(HostClientError) as ctx_m:
            self.alice.reserve_board("pynq_z2")
        self.assertEqual(ctx_m.exception.status, 409)

        # Restore board & test global maintenance mode.
        self.admin._request_json("POST", "/api/v1/admin/boards/pynq_z2/maintenance", body={"enabled": False})
        self.admin._request_json("PATCH", "/api/v1/admin/settings", body={"maintenance_mode": True})
        with self.assertRaises(HostClientError) as ctx_gm:
            self.alice.reserve_board("pynq_z2")
        self.assertEqual(ctx_gm.exception.status, 503)
        self.admin._request_json("PATCH", "/api/v1/admin/settings", body={"maintenance_mode": False})

        # Admin dashboard returns real DB counts + trends.
        dash = self.admin._request_json("GET", "/api/v1/admin/dashboard")
        self.assertEqual(dash["users"]["total"], 3)
        self.assertEqual(dash["jobs"]["total"], 1)
        self.assertEqual(len(dash["trends"]["days"]), 14)

        # Admin job filtering by user & status.
        f_jobs = self.admin._request_json("GET", "/api/v1/admin/jobs?user=alice&status=cancelled")["jobs"]
        self.assertEqual(len(f_jobs), 1)
        self.assertEqual(len(self.admin._request_json("GET", "/api/v1/admin/jobs?failed_only=1")["jobs"]), 0)

        # CSV export succeeds & neutralizes formula injection (=SUM(1+1) -> '=SUM(1+1)).
        st, csv_body = self._raw_get("/api/v1/admin/reports/users.csv", self.admin.token)
        self.assertEqual(st, 200)
        self.assertIn("'=SUM(1+1)", csv_body)

        # Audit log contains admin actions and never leaks passwords/tokens.
        audit = self.admin._request_json("GET", "/api/v1/admin/audit")["audit_log"]
        actions = {a["action"] for a in audit}
        self.assertIn("board_maintenance", actions)
        self.assertIn("admin_reservation_cancel", actions)
        self.assertIn("report_export", actions)
        raw_audit = str(audit)
        self.assertNotIn("AlicePass!123", raw_audit)
        self.assertNotIn("AdminPass!123", raw_audit)

    def test_7_account_profile_and_password_change_revokes_other_session(self) -> None:
        other = NexusHostClient(self.url, ca_cert=self.cert)
        other.login("alice", "AlicePass!123")

        prof = self.alice._request_json("PATCH", "/api/v1/account", body={"full_name": "Alice Renamed", "email": "a2@example.edu"})
        self.assertEqual(prof["user"]["full_name"], "Alice Renamed")

        # Wrong current password rejected.
        with self.assertRaises(HostClientError) as ctx_w:
            self.alice._request_json("POST", "/api/v1/account/password", body={"current_password": "WrongPassword!1", "new_password": "NewAlicePass!456"})
        self.assertEqual(ctx_w.exception.status, 401)

        # Valid change keeps current token, revokes other session.
        self.alice._request_json("POST", "/api/v1/account/password", body={"current_password": "AlicePass!123", "new_password": "NewAlicePass!456"})
        self.assertEqual(self.alice._request_json("GET", "/api/v1/auth/me")["user"]["username"], "alice")
        with self.assertRaises(HostClientError) as ctx_rev:
            other._request_json("GET", "/api/v1/auth/me")
        self.assertEqual(ctx_rev.exception.status, 401)

    def test_8_portal_assets_served_with_csp_headers(self) -> None:
        ctx = ssl.create_default_context(cafile=str(self.cert))
        for path in ("/", "/static/js/api.js", "/static/js/admin.js", "/static/js/app.js", "/static/css/styles.css"):
            with urllib.request.urlopen(f"{self.url}{path}", context=ctx, timeout=5) as resp:
                self.assertEqual(resp.status, 200)
                self.assertIn("default-src 'self'", resp.headers.get("Content-Security-Policy", ""))


if __name__ == "__main__":
    unittest.main()
