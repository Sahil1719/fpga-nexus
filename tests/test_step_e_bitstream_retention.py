"""Stage E1 tests: server-side bitstream retention, LRU quota, orphan cleanup, and 410 Gone."""

from __future__ import annotations

import os
import struct
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
import ssl
from datetime import datetime, timedelta, timezone
from pathlib import Path

from common.security import generate_self_signed_tls_cert
from server.app import NexusServer
from server.db import CentralStore


def _make_bit(payload_len: int = 2048) -> bytes:
    header = bytes.fromhex("00090ff00ff00ff00ff0000001")
    def _tag(k: str, v: str) -> bytes:
        b = v.encode("ascii") + b"\x00"
        return k.encode("ascii") + struct.pack(">H", len(b)) + b
    payload = b"\xff" * 16 + b"\xaa\x99\x55\x66" + b"\x00" * (payload_len - 20)
    return header + _tag("a", "ret") + _tag("b", "xc7z020clg400-1") + _tag("c", "2026/12/22") + _tag("d", "11:00:00") + b"e" + struct.pack(">I", len(payload)) + payload


class TestStepEBitstreamRetention(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.bs_dir = self.root / "bitstreams"
        self.store = CentralStore(self.root / "central.db", self.bs_dir)
        _, self.gw_tok = self.store.provision_gateway("gw-ret", "Retention GW")
        self.store.mark_gateway_online("gw-ret")
        self.store.upsert_board_status("gw-ret", {
            "board_id": "pynq_z2", "fpga_part": "xc7z020clg400-1",
            "usb_detected": True, "jtag_detected": True, "hardware_detected": True,
            "detected_fpga_model": "xc7z020",
            "operational_status": "operational", "programming_state": "idle",
            "last_scan_at": datetime.now(timezone.utc).isoformat(),
        })
        self.user = self.store.create_user("alice", "AlicePass!123")
        self.store.reserve_board("pynq_z2", self.user)
        self.bit = _make_bit(2048)

    def tearDown(self) -> None:
        self.store.close()
        self.tmp.cleanup()

    def _create_job(self, jid: str, *, finish_hours_ago: float | None = None, status: str = "queued") -> Path:
        p = self.bs_dir / f"{jid}.bit"
        p.write_bytes(self.bit)
        self.store.create_remote_job(
            job_id=jid, user=self.user, board_id="pynq_z2", filename=f"{jid}.bit",
            bitstream_path=str(p), size_bytes=len(self.bit), sha256="a" * 64, fpga_part="xc7z020clg400-1",
        )
        if finish_hours_ago is not None:
            ts = (datetime.now(timezone.utc) - timedelta(hours=finish_hours_ago)).isoformat()
            with self.store._lock:
                self.store._conn.execute(
                    "UPDATE remote_jobs SET status = ?, finished_at = ?, updated_at = ? WHERE job_id = ?",
                    (status, ts, ts, jid),
                )
                self.store._conn.commit()
        return p

    def test_ttl_quota_temp_cleanup_and_active_protection(self) -> None:
        p_active = self._create_job("active-1", finish_hours_ago=None, status="queued")
        p_old = self._create_job("old-term", finish_hours_ago=200.0, status="programmed")
        p_mid = self._create_job("mid-term", finish_hours_ago=20.0, status="failed")
        p_new = self._create_job("new-term", finish_hours_ago=1.0, status="programmed")

        # Orphan temp files: one old (2 h), one fresh (5 s)
        t_old = self.bs_dir / ".orphan1.uploading.bit"
        t_old.write_bytes(b"partial")
        old_mtime = time.time() - 7200
        os.utime(t_old, (old_mtime, old_mtime))
        t_fresh = self.bs_dir / ".fresh1.uploading.bit"
        t_fresh.write_bytes(b"inflight")

        # Outside-dir protection check
        outside = self.root / "outside.bit"
        outside.write_bytes(b"keep-me")
        self.assertFalse(self.store._safe_unlink_bitstream(str(outside)))
        self.assertTrue(outside.exists())

        # Symlink escape check
        sym = self.bs_dir / "escape.bit"
        sym.symlink_to(outside)
        self.assertFalse(self.store._safe_unlink_bitstream(str(sym)))
        self.assertTrue(outside.exists())

        # Quota holds only 1 terminal bitstream (~len(self.bit) + 10 bytes)
        stats = self.store.cleanup_expired_bitstreams(
            retention_hours=168.0,
            max_bytes=len(self.bit) + 10,
            temp_max_age_seconds=3600.0,
        )
        self.assertEqual(stats["temp_purged"], 1)
        self.assertEqual(stats["ttl_purged"], 1)
        self.assertEqual(stats["quota_purged"], 1)

        self.assertTrue(p_active.exists(), "Active job artifact must NEVER be purged")
        self.assertFalse(p_old.exists(), "Expired terminal job artifact should be purged")
        self.assertFalse(p_mid.exists(), "Oldest remaining terminal artifact should be quota-purged")
        self.assertTrue(p_new.exists(), "Newest terminal artifact should fit inside quota")
        self.assertFalse(t_old.exists())
        self.assertTrue(t_fresh.exists())

        # DB row & SHA-256 preserved!
        rec = self.store.get_remote_job("old-term", viewer=self.user)
        self.assertEqual(rec["sha256"], "a" * 64)
        self.assertIsNotNone(rec["bitstream_purged_at"])

        st = self.store.bitstream_storage_stats()
        self.assertEqual(st["active_files"], 1)
        self.assertEqual(st["terminal_files"], 1)
        self.assertEqual(st["temp_files"], 1)

    def test_gateway_download_returns_410_after_purge(self) -> None:
        cert, key = self.root / "s.crt", self.root / "s.key"
        generate_self_signed_tls_cert(cert, key, hostname="127.0.0.1")
        self._create_job("purged-dl", finish_hours_ago=200.0, status="programmed")
        self.store.cleanup_expired_bitstreams(retention_hours=168.0, max_bytes=0)

        srv = NexusServer(("127.0.0.1", 0), self.store, tls_cert=cert, tls_key=key)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            ctx = ssl.create_default_context(cafile=str(cert))
            req = urllib.request.Request(
                f"https://127.0.0.1:{srv.server_address[1]}/api/v1/gateway/jobs/purged-dl/bitstream",
                headers={"Authorization": f"Bearer {self.gw_tok}"},
            )
            with self.assertRaises(urllib.error.HTTPError) as err:
                urllib.request.urlopen(req, context=ctx, timeout=5)
            self.assertEqual(err.exception.code, 410)
        finally:
            srv.shutdown()
            srv.server_close()
            t.join(timeout=3)


if __name__ == "__main__":
    unittest.main()
