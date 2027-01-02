"""M25.3 tests: Admin recovery & manual governance REST APIs, RBAC, 503 gate & sanitization."""

from __future__ import annotations

import json
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional, Tuple

from server.app import NexusServer
from server.db import CentralStore


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


class TestM25AdminRecoveryAPI(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.store = CentralStore(self.tmp / "central.db", self.tmp / "bs")
        self.server = NexusServer(("127.0.0.1", 0), self.store, sweep_interval_seconds=60.0)
        self.th = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.th.start()
        self.base = f"http://127.0.0.1:{self.server.server_address[1]}"
        self.op = self.store.create_user("adm_api1", "S3cur3!Passw0rd1", role="admin")
        self.appr = self.store.create_user("adm_api2", "S3cur3!Passw0rd1", role="admin")
        self.user = self.store.create_user("std_api1", "S3cur3!Passw0rd1", role="user")
        self.op_tok = self.store.login("adm_api1", "S3cur3!Passw0rd1")["token"]
        self.appr_tok = self.store.login("adm_api2", "S3cur3!Passw0rd1")["token"]
        self.user_tok = self.store.login("std_api1", "S3cur3!Passw0rd1")["token"]
        self.store.provision_gateway("gw-1", "GW 1")
        self.store.mark_gateway_online("gw-1", gateway_boot_id="boot-api1")
        self.store.upsert_board_status("gw-1", {
            "board_id": "pynq_z2", "display_name": "PYNQ-Z2", "fpga_part": "xc7z020clg400-1",
            "usb_detected": True, "jtag_detected": True, "hardware_detected": True,
            "detected_fpga_model": "xc7z020", "operational_status": "operational", "last_scan_at": _now_iso(),
        })

    def tearDown(self) -> None:
        self.server.shutdown()
        self.th.join(timeout=2.0)
        self.server.server_close()
        self.store.close()
        self._tmp.cleanup()

    def _req(self, method: str, path: str, *, token: Optional[str] = None, body: Optional[dict] = None) -> Tuple[int, dict]:
        headers = {"Accept": "application/json"}
        data = None
        if token:
            headers["Authorization"] = f"Bearer {token}"
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        req = urllib.request.Request(f"{self.base}{path}", data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=5) as resp:
                return resp.status, json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            try:
                payload = json.loads(exc.read().decode("utf-8"))
            except Exception:
                payload = {}
            exc.close()
            return exc.code, payload

    def test_rbac_unauthenticated_and_standard_user_denied(self) -> None:
        endpoints = [
            ("GET", "/api/v1/admin/baselines", None),
            ("GET", "/api/v1/admin/manual-checklists", None),
            ("GET", "/api/v1/admin/quarantine-resolutions", None),
            ("GET", "/api/v1/admin/manual-cleanup-verifications", None),
            ("POST", "/api/v1/admin/boards/pynq_z2/cleanup", {}),
            ("POST", "/api/v1/admin/boards/pynq_z2/quarantine/resolve", {"target_state": "unknown_dirty", "manual_attestation_ref": "r1"}),
            ("POST", "/api/v1/admin/boards/pynq_z2/manual-cleanup-verify", {}),
            ("POST", "/api/v1/manual-cleanup-verifications/mcv-missing/approve", {}),
        ]
        for method, path, body in endpoints:
            with self.subTest(path=path):
                st_no, _ = self._req(method, path, body=body)
                self.assertEqual(st_no, 401)
                st_u, _ = self._req(method, path, token=self.user_tok, body=body)
                self.assertEqual(st_u, 403)

    def test_baselines_checklists_and_reconcile_gate(self) -> None:
        st, bl = self._req("GET", "/api/v1/admin/baselines", token=self.op_tok)
        self.assertEqual(st, 200)
        self.assertEqual(len(bl["baselines"]), 7)
        self.assertTrue(all(b["auto_cleanup_supported"] is False for b in bl["baselines"]))

        st_c, cl = self._req("GET", "/api/v1/admin/manual-checklists?board_family=intel_de10_standard", token=self.op_tok)
        self.assertEqual(st_c, 200)
        self.assertEqual(len(cl["checklists"]), 1)
        self.assertEqual(cl["checklists"][0]["checklist_id"], "de10_standard_manual_cleanup")

        # Cleanup endpoint rejects disabled baseline cleanly.
        st_cln, err_cln = self._req("POST", "/api/v1/admin/boards/pynq_z2/cleanup", token=self.op_tok, body={"reason": "test"})
        self.assertEqual(st_cln, 409)
        self.assertEqual(err_cln["error"]["code"], "auto_cleanup_disabled")

        # Startup reconciling gates mutating recovery endpoints with 503.
        with self.server._reconcile_lock:
            self.server.reconciling = True
        try:
            st_503, e_503 = self._req("POST", "/api/v1/admin/boards/pynq_z2/quarantine/resolve", token=self.op_tok, body={"target_state": "unknown_dirty", "manual_attestation_ref": "INC-503"})
            self.assertEqual(st_503, 503)
            self.assertEqual(e_503["error"]["code"], "startup_reconciling")
        finally:
            with self.server._reconcile_lock:
                self.server.reconciling = False

    def test_full_http_workflow_a_and_b_dual_control_and_viewer_sanitization(self) -> None:
        with self.store._lock:
            self.store._quarantine_board_locked("pynq_z2", error_code="err", error_message="USB_SECRET_DETAIL", now_s=_now_iso(), close_reservation=False)
            self.store._conn.commit()

        # Standard user never sees USB/internal quarantine details.
        st_b, b_user = self._req("GET", "/api/v1/boards", token=self.user_tok)
        self.assertEqual(st_b, 200)
        pynq_u = next(b for b in b_user["boards"] if b["board_id"] == "pynq_z2")
        self.assertEqual(pynq_u["display_status"], "QUARANTINED")
        self.assertNotIn("USB_SECRET_DETAIL", json.dumps(pynq_u))
        self.assertNotIn("usb_identity", pynq_u)
        self.assertNotIn("last_manual_verification_id", pynq_u)

        # Workflow A: admin resolves quarantine -> unknown_dirty (never available).
        st_a, res_a = self._req(
            "POST", "/api/v1/admin/boards/pynq_z2/quarantine/resolve",
            token=self.op_tok,
            body={"target_state": "unknown_dirty", "manual_attestation_ref": "INC-HTTP-1", "notes": "Checked"},
        )
        self.assertEqual(st_a, 200)
        self.assertEqual(res_a["board"]["cleanup_state"], "unknown_dirty")
        self.assertTrue(res_a["board"]["recovery_blocked"])
        cyc = res_a["board"]["cleanup_cycle_id"]

        # Workflow B step 1: malformed revision (bool) rejected 400; valid submit returns 201.
        st_bad, _ = self._req(
            "POST", "/api/v1/admin/boards/pynq_z2/manual-cleanup-verify",
            token=self.op_tok,
            body={
                "checklist_id": "pynq_z2_manual_cleanup", "checklist_revision": True,
                "cleanup_cycle_id": cyc, "board_identity_ref": "pci-0000:00:14.0-usb-0:1.1",
                "evidence_refs": ["log://1"], "evidence_sha256": "a" * 64,
            },
        )
        self.assertEqual(st_bad, 400)

        st_sub, res_sub = self._req(
            "POST", "/api/v1/admin/boards/pynq_z2/manual-cleanup-verify",
            token=self.op_tok,
            body={
                "checklist_id": "pynq_z2_manual_cleanup", "checklist_revision": 1,
                "cleanup_cycle_id": cyc, "board_identity_ref": "pci-0000:00:14.0-usb-0:1.1",
                "evidence_refs": ["log://http-1/ok.txt"], "evidence_sha256": "f" * 64,
                "notes": "Verified dark idle",
            },
        )
        self.assertEqual(st_sub, 201)
        vid = res_sub["verification"]["verification_id"]

        # Self-approval rejected 403.
        st_self, err_self = self._req(
            "POST", f"/api/v1/manual-cleanup-verifications/{vid}/approve",
            token=self.op_tok, body={"decision": "approve"},
        )
        self.assertEqual(st_self, 403)
        self.assertEqual(err_self["error"]["code"], "self_approval_forbidden")

        # Distinct approver succeeds -> board AVAILABLE with manual_verification source.
        st_app, res_app = self._req(
            "POST", f"/api/v1/manual-cleanup-verifications/{vid}/approve",
            token=self.appr_tok, body={"decision": "approve"},
        )
        self.assertEqual(st_app, 200)
        self.assertEqual(res_app["board"]["availability"], "available")
        self.assertEqual(res_app["board"]["last_clean_source"], "manual_verification")

        # Admin list endpoints show recorded history.
        st_qr, qr_out = self._req("GET", "/api/v1/admin/quarantine-resolutions?board_id=pynq_z2", token=self.op_tok)
        self.assertEqual(st_qr, 200)
        self.assertEqual(len(qr_out["resolutions"]), 1)
        st_mv, mv_out = self._req("GET", "/api/v1/admin/manual-cleanup-verifications?status=approved", token=self.op_tok)
        self.assertEqual(st_mv, 200)
        self.assertEqual(len(mv_out["verifications"]), 1)


if __name__ == "__main__":
    unittest.main()
