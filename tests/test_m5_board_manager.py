"""Milestone 5 automated tests for BoardManager."""

from __future__ import annotations

import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from gateway.services.board_manager import BoardManager, BoardStateError
from tests.test_m3_programmer import ready_scan


class TestMilestone5BoardManager(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp.name) / "gateway.db"

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_distinct_states_and_offline_default(self) -> None:
        mgr = BoardManager(db_path=self.db_path, hardware_scanner=ready_scan)
        try:
            # Before any hardware scan, board must NOT claim available.
            st0 = mgr.get_board_status("pynq_z2")
            self.assertFalse(st0["hardware_detected"])
            self.assertEqual(st0["operational_status"], "offline")
            self.assertEqual(st0["availability"], "unavailable")
            self.assertEqual(st0["reservation_state"], "unreserved")
            self.assertEqual(st0["programming_state"], "idle")

            # After scan succeeds, operational & available become distinct fields.
            st1 = mgr.refresh_hardware("pynq_z2")
            self.assertTrue(st1["usb_detected"])
            self.assertTrue(st1["jtag_detected"])
            self.assertTrue(st1["hardware_detected"])
            self.assertEqual(st1["operational_status"], "operational")
            self.assertEqual(st1["availability"], "available")
        finally:
            mgr.close()

    def test_usb_only_without_jtag_is_not_available(self) -> None:
        def usb_only_scan():
            s = ready_scan()
            s["jtag"] = {"detected": False, "fpga_model": None, "error": "no chain"}
            return s

        mgr = BoardManager(db_path=self.db_path, hardware_scanner=usb_only_scan)
        try:
            st = mgr.refresh_hardware("pynq_z2")
            self.assertTrue(st["usb_detected"])
            self.assertFalse(st["jtag_detected"])
            self.assertFalse(st["hardware_detected"])
            self.assertEqual(st["operational_status"], "offline")
            self.assertEqual(st["availability"], "unavailable")
            with self.assertRaises(BoardStateError) as ctx:
                mgr.reserve_board("pynq_z2", "alice")
            self.assertEqual(ctx.exception.code, "board_unavailable")
        finally:
            mgr.close()

    def test_reserve_protect_release_and_expiry(self) -> None:
        mgr = BoardManager(db_path=self.db_path, hardware_scanner=ready_scan)
        try:
            mgr.refresh_hardware("pynq_z2")
            r = mgr.reserve_board("pynq_z2", "alice", ttl_seconds=60)
            self.assertTrue(r["hardware_detected"])
            self.assertEqual(r["reservation_state"], "reserved")
            self.assertEqual(r["availability"], "reserved")
            self.assertEqual(r["reservation"]["reserved_by"], "alice")

            with self.assertRaises(BoardStateError) as ctx:
                mgr.reserve_board("pynq_z2", "bob")
            self.assertEqual(ctx.exception.code, "already_reserved")

            with self.assertRaises(BoardStateError) as ctx2:
                mgr.release_board("pynq_z2", "bob")
            self.assertEqual(ctx2.exception.code, "not_reservation_owner")

            # Force expiry
            past = (datetime.now(timezone.utc) - timedelta(seconds=5)).isoformat()
            with mgr._lock:
                mgr._conn.execute(
                    "UPDATE board_states SET reservation_expires_at = ? WHERE board_id = 'pynq_z2'",
                    (past,),
                )
                mgr._conn.commit()
            st_after = mgr.get_board_status("pynq_z2")
            self.assertEqual(st_after["reservation_state"], "unreserved")
            self.assertEqual(st_after["availability"], "available")

            # Owner release succeeds
            mgr.reserve_board("pynq_z2", "bob", ttl_seconds=60)
            rel = mgr.release_board("pynq_z2", "bob")
            self.assertEqual(rel["availability"], "available")
        finally:
            mgr.close()

    def test_programming_state_and_fault_override_hardware_detection(self) -> None:
        mgr = BoardManager(db_path=self.db_path, hardware_scanner=ready_scan)
        try:
            mgr.refresh_hardware("pynq_z2")
            mgr.reserve_board("pynq_z2", "alice")
            busy = mgr.mark_programming_started("pynq_z2", "job-42")
            self.assertEqual(busy["programming_state"], "programming")
            self.assertEqual(busy["availability"], "busy")
            with self.assertRaises(BoardStateError) as ctx:
                mgr.release_board("pynq_z2", "alice")
            self.assertEqual(ctx.exception.code, "board_busy")

            fault = mgr.mark_programming_finished(
                "pynq_z2", "job-42", succeeded=False, error_code="jtag_fail", error_message="Cable dropped"
            )
            self.assertEqual(fault["operational_status"], "fault")
            self.assertEqual(fault["availability"], "unavailable")
            self.assertEqual(fault["error_state"]["code"], "jtag_fail")

            # Even if USB/JTAG re-scans cleanly, fault remains until explicitly cleared.
            still_fault = mgr.refresh_hardware("pynq_z2")
            self.assertEqual(still_fault["operational_status"], "fault")
            self.assertEqual(still_fault["availability"], "unavailable")

            cleared = mgr.clear_error("pynq_z2")
            self.assertEqual(cleared["operational_status"], "operational")
            self.assertEqual(cleared["availability"], "reserved")
        finally:
            mgr.close()


if __name__ == "__main__":
    unittest.main()
