"""Milestone 8 tests: Auth, scrypt, session expiry/logout, multi-user reservation & ownership isolation."""

from __future__ import annotations

import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from common.security import generate_self_signed_tls_cert, hash_token
from host.client import HostClientError, NexusHostClient
from server.app import NexusServer
from server.db import CentralStore
from tests.test_m3_programmer import make_synthetic_bit


class TestMilestone8AuthReservation(unittest.TestCase):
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
        self.url = f"https://127.0.0.1:{self.server.server_address[1]}"
        self.srv_thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.srv_thread.start()

        self.alice = NexusHostClient(self.url, ca_cert=self.cert)
        self.bob = NexusHostClient(self.url, ca_cert=self.cert)
        self.alice.register_user("alice", "AlicePass!99")
        self.bob.register_user("bob", "BobPass!99")
        self.alice.login("alice", "AlicePass!99")
        self.bob.login("bob", "BobPass!99")
        self.bit = self.root / "ok.bit"
        self.bit.write_bytes(make_synthetic_bit())

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.store.close()
        self.tmp.cleanup()

    def test_unauthenticated_and_bad_password_and_hashed_storage(self) -> None:
        anon = NexusHostClient(self.url, ca_cert=self.cert)
        with self.assertRaises(HostClientError) as c1:
            anon.list_boards()
        self.assertEqual(c1.exception.status, 401)
        with self.assertRaises(HostClientError) as c2:
            anon.login("alice", "WrongPassword")
        self.assertEqual(c2.exception.status, 401)

        # Confirm raw password and raw session token are NOT stored in SQLite
        raw_tok = self.alice.token
        with self.store._lock:
            row = self.store._conn.execute(
                "SELECT user_id, password_hash FROM users WHERE username = 'alice'"
            ).fetchone()
            alice_id, pw_hash = row[0], row[1]
            stored_tok = self.store._conn.execute(
                "SELECT token_hash FROM sessions WHERE user_id = ? LIMIT 1",
                (alice_id,),
            ).fetchone()[0]
        self.assertTrue(pw_hash.startswith("scrypt$"))
        self.assertNotIn("AlicePass", pw_hash)
        self.assertNotEqual(stored_tok, raw_tok)
        self.assertEqual(stored_tok, hash_token(raw_tok))

    def test_cross_user_reservation_job_isolation_and_audit(self) -> None:
        # Bob cannot submit without reservation
        with self.assertRaises(HostClientError) as no_res:
            self.bob.submit_bitstream("pynq_z2", self.bit)
        self.assertEqual(no_res.exception.status, 403)
        self.assertEqual(no_res.exception.code, "reservation_required")

        # Alice reserves -> Bob blocked from reserving, releasing, or programming
        self.alice.reserve_board("pynq_z2", ttl_seconds=300)
        with self.assertRaises(HostClientError) as bob_res:
            self.bob.reserve_board("pynq_z2")
        self.assertEqual(bob_res.exception.status, 409)

        with self.assertRaises(HostClientError) as bob_rel:
            self.bob.release_board("pynq_z2")
        self.assertEqual(bob_rel.exception.status, 403)

        with self.assertRaises(HostClientError) as bob_sub:
            self.bob.submit_bitstream("pynq_z2", self.bit)
        self.assertEqual(bob_sub.exception.status, 403)

        # Alice submits -> Bob cannot read Alice's job or list it
        sub = self.alice.submit_bitstream("pynq_z2", self.bit)
        jid = sub["job"]["job_id"]
        with self.assertRaises(HostClientError) as bob_get:
            self.bob.get_job(jid)
        self.assertEqual(bob_get.exception.status, 403)
        self.assertEqual(len(self.bob.list_jobs()), 0)

        # Alice cannot release board while job is queued/active
        with self.assertRaises(HostClientError) as busy_rel:
            self.alice.release_board("pynq_z2")
        self.assertEqual(busy_rel.exception.status, 409)

        # Regular user cannot view audit log
        with self.assertRaises(HostClientError) as no_adm:
            self.alice._request_json("GET", "/api/v1/audit")
        self.assertEqual(no_adm.exception.status, 403)

        # Admin can inspect audit trail showing denied actions
        self.store.create_user("admin1", "AdminPass!99", role="admin")
        adm = NexusHostClient(self.url, ca_cert=self.cert)
        adm.login("admin1", "AdminPass!99")
        logs = adm._request_json("GET", "/api/v1/audit")["audit_log"]
        self.assertTrue(any(l["outcome"] == "denied" and l["action"] == "job_submit" for l in logs))

    def test_logout_revocation_and_reservation_expiry(self) -> None:
        self.alice.reserve_board("pynq_z2", ttl_seconds=60)
        past = (datetime.now(timezone.utc) - timedelta(seconds=5)).isoformat()
        with self.store._lock:
            self.store._conn.execute("UPDATE reservations SET expires_at = ?", (past,))
            self.store._conn.commit()

        # After expiry sweep, Bob can now reserve cleanly!
        b_res = self.bob.reserve_board("pynq_z2", ttl_seconds=60)
        self.assertEqual(b_res["reservation"]["username"], "bob")

        # Logout revokes session immediately
        old_tok = self.alice.token
        self.alice.logout()
        self.alice.token = old_tok
        with self.assertRaises(HostClientError) as rev:
            self.alice.list_boards()
        self.assertEqual(rev.exception.status, 401)


if __name__ == "__main__":
    unittest.main()
