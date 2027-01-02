"""M24 P2.3b Step 2 tests: gateway durable continuity mirror, recovery, ACK matching & agent boot ID."""

from __future__ import annotations

import json
import os
import sqlite3
import stat
import struct
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

from common.bitstream import XILINX_BIT_HEADER_PREFIX, XILINX_SYNC_WORD
from common.boards import get_board_profile
from gateway import agent as gw_agent
from gateway.config import GatewayConfig
from gateway.hardware.inventory import BoardInstance
from gateway.services.board_manager import BoardManager, BoardStateError
from gateway.services.job_manager import GatewayJobManager
from gateway.services.programmer import FPGAProgrammer


def _make_pre_p23b_db(db_path: Path) -> None:
    """Create a realistic pre-P2.3b gateway.db (temp copy only) with existing rows."""
    conn = sqlite3.connect(str(db_path))
    conn.executescript(
        """
        CREATE TABLE board_states (
            board_id TEXT PRIMARY KEY,
            usb_detected INTEGER NOT NULL DEFAULT 0,
            jtag_detected INTEGER NOT NULL DEFAULT 0,
            hardware_detected INTEGER NOT NULL DEFAULT 0,
            detected_fpga_model TEXT,
            detected_jtag_json TEXT,
            operational_status TEXT NOT NULL DEFAULT 'offline',
            reservation_state TEXT NOT NULL DEFAULT 'unreserved',
            reservation_id TEXT,
            reserved_by TEXT,
            reserved_at TEXT,
            reservation_expires_at TEXT,
            programming_state TEXT NOT NULL DEFAULT 'idle',
            active_job_id TEXT,
            error_code TEXT,
            error_message TEXT,
            error_timestamp TEXT,
            last_scan_at TEXT,
            last_programmed_at TEXT,
            last_job_id TEXT,
            updated_at TEXT NOT NULL
        );
        INSERT INTO board_states (
            board_id, usb_detected, jtag_detected, hardware_detected,
            operational_status, last_job_id, updated_at
        ) VALUES ('pynq_z2', 1, 1, 1, 'operational', 'legacy-job-1', '2026-12-30T00:00:00+00:00');
        CREATE TABLE jobs (
            job_id TEXT PRIMARY KEY,
            board_id TEXT NOT NULL,
            bitstream_path TEXT NOT NULL,
            bitstream_filename TEXT,
            bitstream_sha256 TEXT,
            expected_sha256 TEXT,
            size_bytes INTEGER,
            fpga_part TEXT,
            requested_by TEXT NOT NULL,
            status TEXT NOT NULL,
            hardware_test_status TEXT NOT NULL DEFAULT 'not_run',
            return_code INTEGER,
            error_code TEXT,
            error_message TEXT,
            timeout_seconds INTEGER NOT NULL,
            result_json TEXT,
            metadata_json TEXT,
            created_at TEXT NOT NULL,
            started_at TEXT,
            finished_at TEXT,
            duration_ms REAL,
            updated_at TEXT NOT NULL
        );
        INSERT INTO jobs (
            job_id, board_id, bitstream_path, requested_by, status,
            timeout_seconds, created_at, updated_at
        ) VALUES ('legacy-job-1', 'pynq_z2', '/tmp/a.bit', 'alice', 'programmed', 60, '2026-12-30T00:00:00+00:00', '2026-12-30T00:00:00+00:00');
        """
    )
    conn.commit()
    conn.close()
    db_path.chmod(0o644)


def _synthetic_bit() -> bytes:
    def tag(key: bytes, val: str) -> bytes:
        raw = val.encode("ascii") + b"\x00"
        return key + struct.pack(">H", len(raw)) + raw

    body = b"\xff" * 32 + b"\x00\x00\x00\xbb\x11\x22\x00\x44" + b"\xff" * 16 + XILINX_SYNC_WORD + b"\x20\x00\x00\x00" * 4
    return (
        XILINX_BIT_HEADER_PREFIX
        + tag(b"a", "step2;Generator=unit-test")
        + tag(b"b", "xc7z020clg400-1")
        + tag(b"c", "2026/12/31")
        + tag(b"d", "12:00:00")
        + b"e"
        + struct.pack(">I", len(body))
        + body
    )


def _no_op_scan() -> dict:
    return {"usb": {"detected": False, "devices": []}, "jtag": {"detected": False}}


class TestGatewayDbMigrationAndDurability(unittest.TestCase):
    def test_repeatable_migration_preserves_rows_and_sets_perms_and_pragmas(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = GatewayConfig.from_data_dir(td)
            cfg.ensure_dirs()
            _make_pre_p23b_db(cfg.db_path)

            # Run migration twice (simulating repeated startup).
            for _ in range(2):
                bm = BoardManager(config=cfg, hardware_scanner=_no_op_scan)
                jm = GatewayJobManager(config=cfg, programmer=FPGAProgrammer(config=cfg, hardware_scanner=_no_op_scan))
                try:
                    # SQLite durability settings on BOTH connections.
                    for conn in (bm._conn, jm._conn):
                        self.assertEqual(conn.execute("PRAGMA journal_mode;").fetchone()[0].lower(), "wal")
                        self.assertEqual(conn.execute("PRAGMA foreign_keys;").fetchone()[0], 1)
                        self.assertEqual(conn.execute("PRAGMA trusted_schema;").fetchone()[0], 0)
                        self.assertEqual(conn.execute("PRAGMA busy_timeout;").fetchone()[0], 5000)
                        self.assertEqual(conn.execute("PRAGMA secure_delete;").fetchone()[0], 1)
                        self.assertEqual(conn.execute("PRAGMA synchronous;").fetchone()[0], 2)  # FULL = 2

                    # Existing rows preserved.
                    b_row = bm._conn.execute("SELECT * FROM board_states WHERE board_id = 'pynq_z2'").fetchone()
                    self.assertEqual(b_row["last_job_id"], "legacy-job-1")
                    self.assertEqual(b_row["dirty_flag"], 1)
                    self.assertEqual(b_row["cleanup_state"], "unknown_dirty")
                    self.assertEqual(b_row["clean_confirmed_by_server"], 0)
                    self.assertEqual(b_row["mirror_version"], 1)
                    self.assertIsNone(b_row["last_clean_job_id"])
                    self.assertIsNone(b_row["last_clean_boot_id"])
                    self.assertIsNone(b_row["last_clean_serial"])
                    self.assertIsNone(b_row["last_clean_usb_path"])

                    j_row = jm.get_job("legacy-job-1")
                    self.assertEqual(j_row["status"], "programmed")
                    self.assertEqual(j_row["idempotency_key"], "prog:pynq_z2:legacy-job-1")

                    meta = bm._conn.execute("SELECT value FROM gateway_meta WHERE key = 'mirror_schema_version'").fetchone()
                    self.assertEqual(meta["value"], "1")
                finally:
                    jm.close()
                    bm.close()

            mode = stat.S_IMODE(os.lstat(cfg.db_path).st_mode)
            self.assertEqual(mode, 0o600)


class TestBoardManagerContinuityMirror(unittest.TestCase):
    def _mdp_inventory(self, *, serial: str | None = "MDP02RGB", usb_path: str | None = "pci-0000:00:14.0-usb-0:8.3") -> dict[str, BoardInstance]:
        prof = get_board_profile("lattice_ice40up5k_mdp")
        return {
            "mdp-02": BoardInstance(
                board_id="mdp-02",
                profile_id=prof.board_id,
                display_name="MDP-02",
                profile=prof,
                ftdi_serial=serial,
                usb_path=usb_path,
                configuration_profile="mdp_u3_rgb_led",
                enabled=True,
                programming_enabled=True,
            )
        }

    def test_dirty_clean_confirm_lifecycle_and_serial_primary_port_swap(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = GatewayConfig.from_data_dir(td)
            cfg.ensure_dirs()
            usb_state = {
                "detected": True,
                "devices": [
                    {
                        "vendor_id": "0403",
                        "product_id": "6010",
                        "busdev_num": "001:020",
                        "usb_path": "pci-0000:00:14.0-usb-0:8.3",
                        "ftdi_serial": "MDP02RGB",
                        "vendor_string": "FTDI",
                        "model_string": "Dual_RS232-HS",
                    }
                ],
            }
            bm = BoardManager(
                config=cfg,
                board_inventory=self._mdp_inventory(),
                hardware_scanner=lambda **_kw: (_ for _ in ()).throw(AssertionError("active scanner forbidden in passive_only")),
                usb_detector=lambda: usb_state,
            )
            try:
                # Non-literal verified rejected.
                for bad_v in (False, None, 1, "true"):
                    with self.assertRaises(BoardStateError):
                        bm.record_verified_clean_mirror(
                            "mdp-02",
                            cleanup_job_id="cln-1",
                            cleanup_cycle_id="cyc-1",
                            gateway_boot_id="boot-1",
                            ftdi_serial="MDP02RGB",
                            verified=bad_v,
                        )
                # Dirty helper rejects 'idle'.
                with self.assertRaises(BoardStateError):
                    bm.mark_board_dirty_local("mdp-02", cleanup_state="idle")

                # Record verified clean mirror -> clean_confirmed_by_server MUST stay 0 until matching ACK.
                bm.record_verified_clean_mirror(
                    "mdp-02",
                    cleanup_job_id="cln-1",
                    cleanup_cycle_id="cyc-1",
                    gateway_boot_id="boot-1",
                    ftdi_serial="MDP02RGB",
                    usb_path="pci-0000:00:14.0-usb-0:8.3",
                    verified=True,
                )
                snap = bm.get_continuity_snapshot("mdp-02")["mdp-02"]
                self.assertTrue(snap["mirror_valid"])
                self.assertIs(snap["dirty_flag"], False)
                self.assertEqual(snap["cleanup_state"], "idle")
                self.assertIs(snap["clean_confirmed_by_server"], False)

                # Mismatched ACK rejected.
                self.assertFalse(bm.confirm_clean_mirror_by_server("mdp-02", cleanup_job_id="cln-wrong", cleanup_cycle_id="cyc-1", gateway_boot_id="boot-1"))
                self.assertFalse(bm.confirm_clean_mirror_by_server("mdp-02", cleanup_job_id="cln-1", cleanup_cycle_id="cyc-wrong", gateway_boot_id="boot-1"))
                self.assertFalse(bm.confirm_clean_mirror_by_server("mdp-02", cleanup_job_id="cln-1", cleanup_cycle_id="cyc-1", gateway_boot_id="boot-2"))
                self.assertFalse(bm.confirm_clean_mirror_by_server("mdp-02", cleanup_job_id="cln-1", cleanup_cycle_id="cyc-1", gateway_boot_id="boot-1", status="failed"))
                # Exact match confirms.
                self.assertTrue(bm.confirm_clean_mirror_by_server("mdp-02", cleanup_job_id="cln-1", cleanup_cycle_id="cyc-1", gateway_boot_id="boot-1"))
                self.assertIs(bm.get_continuity_snapshot("mdp-02")["mdp-02"]["clean_confirmed_by_server"], True)

                # Serial-primary: moving same serial MDP02RGB to a different USB port preserves clean mirror in passive scan.
                usb_state["devices"][0]["usb_path"] = "pci-0000:00:14.0-usb-0:8.1"
                st_moved = bm.refresh_hardware("mdp-02", passive_only=True)
                self.assertEqual(st_moved["scan_mode"], "passive")
                self.assertTrue(st_moved["passive_usb_verified"])
                self.assertFalse(st_moved["jtag_detected"])
                self.assertEqual(st_moved["operational_status"], "offline")
                self.assertIs(st_moved["continuity"]["dirty_flag"], False)

                # Losing USB invalidates clean mirror immediately.
                usb_state["detected"] = False
                usb_state["devices"] = []
                bm.refresh_hardware("mdp-02", passive_only=True)
                snap_lost = bm.get_continuity_snapshot("mdp-02")["mdp-02"]
                self.assertIs(snap_lost["dirty_flag"], True)
                self.assertEqual(snap_lost["cleanup_state"], "unknown_dirty")
                self.assertIs(snap_lost["clean_confirmed_by_server"], False)
                self.assertIsNone(snap_lost["last_clean_job_id"])
            finally:
                bm.close()

    def test_usb_path_fallback_without_serial_and_port_change_invalidates(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = GatewayConfig.from_data_dir(td)
            cfg.ensure_dirs()
            pynq_prof = get_board_profile("pynq_z2")
            inv = {
                "pynq_z2": BoardInstance(
                    board_id="pynq_z2",
                    profile_id="pynq_z2",
                    display_name="PYNQ-Z2",
                    profile=pynq_prof,
                    ftdi_serial=None,
                    usb_path="pci-0000:00:14.0-usb-0:1.1",
                )
            }
            usb_state = {
                "detected": True,
                "devices": [
                    {
                        "vendor_id": "0403",
                        "product_id": "6010",
                        "busdev_num": "001:010",
                        "usb_path": "pci-0000:00:14.0-usb-0:1.1",
                        "ftdi_serial": None,
                        "vendor_string": "Xilinx",
                        "model_string": "TUL",
                    }
                ],
            }
            bm = BoardManager(config=cfg, board_inventory=inv, hardware_scanner=_no_op_scan, usb_detector=lambda: usb_state)
            try:
                bm.record_verified_clean_mirror(
                    "pynq_z2",
                    cleanup_job_id="cln-p",
                    cleanup_cycle_id="cyc-p",
                    gateway_boot_id="boot-p",
                    usb_path="pci-0000:00:14.0-usb-0:1.1",
                    verified=True,
                )
                # Same pinned usb_path passes passive check.
                bm.refresh_hardware("pynq_z2", passive_only=True)
                self.assertIs(bm.get_continuity_snapshot("pynq_z2")["pynq_z2"]["dirty_flag"], False)
                # Changed usb_path invalidates mirror.
                usb_state["devices"][0]["usb_path"] = "pci-0000:00:14.0-usb-0:1.9"
                bm.refresh_hardware("pynq_z2", passive_only=True)
                self.assertIs(bm.get_continuity_snapshot("pynq_z2")["pynq_z2"]["dirty_flag"], True)
            finally:
                bm.close()

    def test_slot_registry_identity_change_invalidates_mirror_and_ambiguous_invalidates(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = GatewayConfig.from_data_dir(td)
            cfg.ensure_dirs()
            bm = BoardManager(config=cfg, board_inventory=self._mdp_inventory(), hardware_scanner=_no_op_scan)
            try:
                bm.apply_slot_registry([
                    {
                        "slot_id": "mdp-02",
                        "board_family": "lattice_ice40up5k_mdp",
                        "configuration_profile": "mdp_u3_rgb_led",
                        "ftdi_serial": "MDP02RGB",
                        "usb_path": "pci-0000:00:14.0-usb-0:8.3",
                        "enabled": True,
                    }
                ])
                bm.record_verified_clean_mirror(
                    "mdp-02",
                    cleanup_job_id="cln-s",
                    cleanup_cycle_id="cyc-s",
                    gateway_boot_id="boot-s",
                    ftdi_serial="MDP02RGB",
                    verified=True,
                )
                self.assertIs(bm.get_continuity_snapshot("mdp-02")["mdp-02"]["dirty_flag"], False)
                # Updating slot identity invalidates mirror.
                bm.apply_slot_registry([
                    {
                        "slot_id": "mdp-02",
                        "board_family": "lattice_ice40up5k_mdp",
                        "configuration_profile": "mdp_u3_rgb_led",
                        "ftdi_serial": "MDP02NEW",
                        "usb_path": "pci-0000:00:14.0-usb-0:8.3",
                        "enabled": True,
                    }
                ])
                snap = bm.get_continuity_snapshot("mdp-02")["mdp-02"]
                self.assertIs(snap["dirty_flag"], True)
                self.assertIsNone(snap["last_clean_job_id"])
            finally:
                bm.close()

    def test_corrupt_or_missing_mirror_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = GatewayConfig.from_data_dir(td)
            cfg.ensure_dirs()
            bm = BoardManager(config=cfg, hardware_scanner=_no_op_scan)
            try:
                # Corrupt mirror row: dirty_flag=0 without clean evidence.
                with bm._lock:
                    bm._conn.execute("UPDATE board_states SET dirty_flag = 0, cleanup_state = 'idle', mirror_version = 1 WHERE board_id = 'pynq_z2'")
                    bm._conn.commit()
                snap = bm.get_continuity_snapshot("pynq_z2")["pynq_z2"]
                self.assertFalse(snap["mirror_valid"])
                self.assertIs(snap["dirty_flag"], True)
                self.assertEqual(snap["cleanup_state"], "unknown_dirty")
                self.assertIs(snap["clean_confirmed_by_server"], False)

                # Corrupt detected_jtag_json fails closed.
                bm.record_verified_clean_mirror(
                    "pynq_z2",
                    cleanup_job_id="cln-c",
                    cleanup_cycle_id="cyc-c",
                    gateway_boot_id="boot-c",
                    usb_path="pci-0000:00:14.0-usb-0:1.1",
                    verified=True,
                )
                with bm._lock:
                    bm._conn.execute("UPDATE board_states SET detected_jtag_json = '{not-json' WHERE board_id = 'pynq_z2'")
                    bm._conn.commit()
                snap_bad_json = bm.get_continuity_snapshot("pynq_z2")["pynq_z2"]
                self.assertFalse(snap_bad_json["mirror_valid"])
                self.assertIs(snap_bad_json["dirty_flag"], True)

                # Missing row fails closed.
                with bm._lock:
                    bm._conn.execute("DELETE FROM board_states WHERE board_id = 'pynq_z2'")
                    bm._conn.commit()
                snap_missing = bm.get_continuity_snapshot("pynq_z2")["pynq_z2"]
                self.assertFalse(snap_missing["mirror_present"])
                self.assertFalse(snap_missing["mirror_valid"])
                self.assertIs(snap_missing["dirty_flag"], True)
            finally:
                bm.close()

    def test_clean_idle_board_transitions_to_dirty_and_active_job_conflict(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = GatewayConfig.from_data_dir(td)
            cfg.ensure_dirs()
            bm = BoardManager(config=cfg, board_inventory=self._mdp_inventory(), hardware_scanner=_no_op_scan)
            try:
                # Seed verified clean, server-confirmed, idle board.
                bm.record_verified_clean_mirror(
                    "mdp-02",
                    cleanup_job_id="cln-idle-1",
                    cleanup_cycle_id="cyc-idle-1",
                    gateway_boot_id="boot-idle-1",
                    ftdi_serial="MDP02RGB",
                    usb_path="pci-0000:00:14.0-usb-0:8.3",
                    verified=True,
                )
                self.assertTrue(
                    bm.confirm_clean_mirror_by_server(
                        "mdp-02",
                        cleanup_job_id="cln-idle-1",
                        cleanup_cycle_id="cyc-idle-1",
                        gateway_boot_id="boot-idle-1",
                    )
                )
                pre = bm.get_board_status("mdp-02")
                self.assertEqual(pre["programming_state"], "idle")
                self.assertIs(pre["continuity"]["dirty_flag"], False)
                self.assertEqual(pre["continuity"]["cleanup_state"], "idle")
                self.assertIs(pre["continuity"]["clean_confirmed_by_server"], True)

                # Transitioning a clean idle board to dirty MUST succeed and invalidate all clean evidence.
                post = bm.mark_board_dirty_local("mdp-02", job_id="prog-next-1", reason="pre_program_mutation")
                c_post = post["continuity"]
                self.assertIs(c_post["dirty_flag"], True)
                self.assertEqual(c_post["cleanup_state"], "unknown_dirty")
                self.assertIsNone(c_post["last_cleaned_at"])
                self.assertIsNone(c_post["last_clean_job_id"])
                self.assertIsNone(c_post["last_clean_boot_id"])
                self.assertIsNone(c_post["last_clean_serial"])
                self.assertIsNone(c_post["last_clean_usb_path"])
                self.assertIs(c_post["clean_confirmed_by_server"], False)

                # Target cleanup_state='idle' passed as input to mark_board_dirty_local() is still rejected.
                with self.assertRaises(BoardStateError) as ctx:
                    bm.mark_board_dirty_local("mdp-02", cleanup_state="idle")
                self.assertEqual(ctx.exception.code, "invalid_cleanup_state")

                # Conflicting active job protection remains intact.
                bm.mark_programming_started("mdp-02", "prog-active-1")
                with self.assertRaises(BoardStateError) as ctx_busy:
                    bm.mark_programming_started("mdp-02", "prog-conflict-2")
                self.assertEqual(ctx_busy.exception.code, "board_busy")
                self.assertEqual(bm.get_board_status("mdp-02")["active_job_id"], "prog-active-1")
                # mark_programming_started() does not itself flip dirty_flag, and finishing keeps dirty_flag=1.
                bm.mark_programming_finished("mdp-02", "prog-active-1", succeeded=True)
                self.assertIs(bm.get_continuity_snapshot("mdp-02")["mdp-02"]["dirty_flag"], True)

                # confirm_clean_mirror_by_server() cannot confirm a quarantined row.
                bm.mark_board_dirty_local("mdp-02", cleanup_state="quarantined", reason="test_quarantine")
                self.assertFalse(
                    bm.confirm_clean_mirror_by_server(
                        "mdp-02",
                        cleanup_job_id="cln-idle-1",
                        cleanup_cycle_id="cyc-idle-1",
                        gateway_boot_id="boot-idle-1",
                    )
                )
                self.assertEqual(bm.get_continuity_snapshot("mdp-02")["mdp-02"]["cleanup_state"], "quarantined")
            finally:
                bm.close()

    def test_locked_state_and_active_job_identity_guards(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = GatewayConfig.from_data_dir(td)
            cfg.ensure_dirs()
            bm = BoardManager(config=cfg, board_inventory=self._mdp_inventory(), hardware_scanner=_no_op_scan)
            try:
                # 1. Seed clean idle board and confirm supported no-active-job path.
                bm.record_verified_clean_mirror(
                    "mdp-02",
                    cleanup_job_id="cln-g1",
                    cleanup_cycle_id="cyc-g1",
                    gateway_boot_id="boot-g1",
                    ftdi_serial="MDP02RGB",
                    usb_path="pci-0000:00:14.0-usb-0:8.3",
                    verified=True,
                )
                self.assertTrue(
                    bm.confirm_clean_mirror_by_server(
                        "mdp-02",
                        cleanup_job_id="cln-g1",
                        cleanup_cycle_id="cyc-g1",
                        gateway_boot_id="boot-g1",
                    )
                )
                # No active job recorded: job_id=None succeeds cleanly.
                bm.mark_board_dirty_local("mdp-02", reason="passive_loss")
                self.assertIs(bm.get_continuity_snapshot("mdp-02")["mdp-02"]["dirty_flag"], True)
                self.assertIsNone(bm.get_board_status("mdp-02")["active_job_id"])

                # 2. Active job identity protection: mismatch rejected, matching succeeds.
                bm.record_verified_clean_mirror(
                    "mdp-02",
                    cleanup_job_id="cln-g2",
                    cleanup_cycle_id="cyc-g2",
                    gateway_boot_id="boot-g1",
                    ftdi_serial="MDP02RGB",
                    verified=True,
                )
                bm.mark_programming_started("mdp-02", "prog-active-A")
                for bad_jid in (None, "prog-other-B"):
                    with self.assertRaises(BoardStateError) as ctx_mm:
                        bm.mark_board_dirty_local("mdp-02", job_id=bad_jid, reason="wrong_job")
                    self.assertEqual(ctx_mm.exception.code, "active_job_mismatch")
                # Clean mirror untouched after rejected dirty calls.
                self.assertIs(bm.get_continuity_snapshot("mdp-02")["mdp-02"]["dirty_flag"], False)
                self.assertEqual(bm.get_continuity_snapshot("mdp-02")["mdp-02"]["last_clean_job_id"], "cln-g2")

                # Matching active job ID succeeds and invalidates clean evidence.
                bm.mark_board_dirty_local("mdp-02", job_id="prog-active-A", reason="pre_program_mutation")
                snap_m = bm.get_continuity_snapshot("mdp-02")["mdp-02"]
                self.assertIs(snap_m["dirty_flag"], True)
                self.assertEqual(snap_m["cleanup_state"], "unknown_dirty")
                self.assertIsNone(snap_m["last_clean_job_id"])
                self.assertEqual(snap_m["active_job_id"], "prog-active-A")
                bm.mark_programming_finished("mdp-02", "prog-active-A", succeeded=True)

                # 3. cleanup_failed protection: refuse downgrade and refuse verified-clean overwrite; allow escalation to quarantined.
                bm.mark_board_dirty_local("mdp-02", cleanup_state="cleanup_failed", cleanup_cycle_id="cyc-cf-1", reason="fail")
                for bad_tgt in ("unknown_dirty", "cleaning", "verifying_clean", "release_requested", "cleanup_failed"):
                    with self.assertRaises(BoardStateError) as ctx_cf:
                        bm.mark_board_dirty_local("mdp-02", cleanup_state=bad_tgt, cleanup_cycle_id="cyc-new")
                    self.assertEqual(ctx_cf.exception.code, "board_cleanup_failed")
                with self.assertRaises(BoardStateError) as ctx_cf_clean:
                    bm.record_verified_clean_mirror(
                        "mdp-02",
                        cleanup_job_id="cln-bypass",
                        cleanup_cycle_id="cyc-cf-1",
                        gateway_boot_id="boot-g1",
                        ftdi_serial="MDP02RGB",
                        verified=True,
                    )
                self.assertEqual(ctx_cf_clean.exception.code, "board_cleanup_failed")
                snap_cf = bm.get_continuity_snapshot("mdp-02")["mdp-02"]
                self.assertEqual(snap_cf["cleanup_state"], "cleanup_failed")
                self.assertEqual(snap_cf["cleanup_cycle_id"], "cyc-cf-1")
                self.assertIs(snap_cf["dirty_flag"], True)
                self.assertIsNone(snap_cf["last_clean_job_id"])

                # Escalating cleanup_failed -> quarantined is permitted (strictly stronger protection).
                bm.mark_board_dirty_local("mdp-02", cleanup_state="quarantined", cleanup_cycle_id="cyc-q-1", reason="escalate")
                snap_q = bm.get_continuity_snapshot("mdp-02")["mdp-02"]
                self.assertEqual(snap_q["cleanup_state"], "quarantined")
                self.assertEqual(snap_q["cleanup_cycle_id"], "cyc-q-1")

                # 4. quarantined protection: refuse any mark_board_dirty_local overwrite and refuse verified-clean overwrite.
                for bad_tgt in ("unknown_dirty", "cleaning", "cleanup_failed", "quarantined"):
                    with self.assertRaises(BoardStateError) as ctx_q:
                        bm.mark_board_dirty_local("mdp-02", cleanup_state=bad_tgt, cleanup_cycle_id="cyc-overwrite")
                    self.assertEqual(ctx_q.exception.code, "board_quarantined")
                with self.assertRaises(BoardStateError) as ctx_q_clean:
                    bm.record_verified_clean_mirror(
                        "mdp-02",
                        cleanup_job_id="cln-bypass-q",
                        cleanup_cycle_id="cyc-q-1",
                        gateway_boot_id="boot-g1",
                        ftdi_serial="MDP02RGB",
                        verified=True,
                    )
                self.assertEqual(ctx_q_clean.exception.code, "board_quarantined")
                snap_q2 = bm.get_continuity_snapshot("mdp-02")["mdp-02"]
                self.assertEqual(snap_q2["cleanup_state"], "quarantined")
                self.assertEqual(snap_q2["cleanup_cycle_id"], "cyc-q-1")
                self.assertIs(snap_q2["dirty_flag"], True)
                self.assertIsNone(snap_q2["last_clean_job_id"])
                self.assertIs(snap_q2["clean_confirmed_by_server"], False)
            finally:
                bm.close()


class TestJobManagerRecoveryAndAckMatching(unittest.TestCase):
    def test_recover_queued_and_running_jobs_and_dedup(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = GatewayConfig.from_data_dir(td)
            cfg.ensure_dirs()
            bit = cfg.jobs_dir / "t.bit"
            bit.write_bytes(_synthetic_bit())
            jm = GatewayJobManager(config=cfg, programmer=FPGAProgrammer(config=cfg, hardware_scanner=_no_op_scan))
            try:
                jm.submit_job("pynq_z2", str(bit), job_id="q-1")
                jm.record_remote_ack(job_id="ack-1", idempotency_key="prog:pynq_z2:ack-1", board_id="pynq_z2", gateway_boot_id="boot-old")
                jm.record_remote_ack(
                    job_id="cln-run-1",
                    idempotency_key="cleanup:pynq_z2:cyc-1",
                    board_id="pynq_z2",
                    job_type="cleanup",
                    cleanup_cycle_id="cyc-1",
                    baseline_id="pynq_z2_idle",
                    gateway_boot_id="boot-old",
                )
                jm.update_cleanup_job_status("cln-run-1", "cleaning")

                det = jm.recover_interrupted_jobs_detailed()
                self.assertEqual(det["count"], 3)
                self.assertEqual(set(det["job_ids"]), {"q-1", "ack-1", "cln-run-1"})
                self.assertEqual(det["board_ids"], ["pynq_z2"])
                for jid in ("q-1", "ack-1", "cln-run-1"):
                    row = jm.get_job(jid)
                    self.assertEqual(row["status"], "failed")
                    self.assertEqual(row["error_code"], "gateway_restarted")
                # Repeated call is a no-op (deduplicated).
                self.assertEqual(jm.recover_interrupted_jobs(), 0)
            finally:
                jm.close()

    def test_result_ack_matching_and_cleanup_metadata_validation(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = GatewayConfig.from_data_dir(td)
            cfg.ensure_dirs()
            jm = GatewayJobManager(config=cfg, programmer=FPGAProgrammer(config=cfg, hardware_scanner=_no_op_scan))
            try:
                jm.record_remote_ack(
                    job_id="cln-m1",
                    idempotency_key="cleanup:pynq_z2:cyc-m1",
                    board_id="pynq_z2",
                    job_type="cleanup",
                    cleanup_cycle_id="cyc-m1",
                    baseline_id="pynq_z2_idle",
                    gateway_boot_id="boot-1",
                )
                jm.update_cleanup_job_status("cln-m1", "cleaning")
                jm.update_cleanup_job_status("cln-m1", "verifying_clean")
                # Non-terminal ACK rejected.
                self.assertFalse(jm.mark_result_acked("cln-m1"))

                # Wrong cleanup_cycle_id rejected -> recorded as failed (never cleaned).
                bad = jm.record_cleanup_result(
                    "cln-m1",
                    {
                        "status": "cleaned",
                        "idempotency_key": "cleanup:pynq_z2:cyc-m1",
                        "board_id": "pynq_z2",
                        "cleanup_cycle_id": "cyc-WRONG",
                        "gateway_boot_id": "boot-1",
                        "verification": {"verified": True},
                    },
                    require_metadata=True,
                )
                self.assertEqual(bad["status"], "failed")
                self.assertEqual(bad["error_code"], "cleanup_cycle_mismatch")

                # ACK mismatch tests on terminal row.
                self.assertFalse(jm.mark_result_acked("cln-m1", idempotency_key="wrong", cleanup_cycle_id="cyc-m1", status="failed", require_match=True))
                self.assertFalse(jm.mark_result_acked("cln-m1", idempotency_key="cleanup:pynq_z2:cyc-m1", cleanup_cycle_id="cyc-wrong", status="failed", require_match=True))
                self.assertFalse(jm.mark_result_acked("cln-m1", idempotency_key="cleanup:pynq_z2:cyc-m1", cleanup_cycle_id="cyc-m1", status="cleaned", require_match=True))
                # Exact match succeeds.
                self.assertTrue(jm.mark_result_acked("cln-m1", idempotency_key="cleanup:pynq_z2:cyc-m1", cleanup_cycle_id="cyc-m1", status="failed", require_match=True))
                self.assertEqual(jm.get_job("cln-m1")["result_acked"], 1)

                # Boot ID mismatch rejected on a fresh cleanup job.
                jm.record_remote_ack(
                    job_id="cln-m2",
                    idempotency_key="cleanup:pynq_z2:cyc-m2",
                    board_id="pynq_z2",
                    job_type="cleanup",
                    cleanup_cycle_id="cyc-m2",
                    baseline_id="pynq_z2_idle",
                    gateway_boot_id="boot-1",
                )
                jm.update_cleanup_job_status("cln-m2", "cleaning")
                jm.update_cleanup_job_status("cln-m2", "verifying_clean")
                bad_boot = jm.record_cleanup_result(
                    "cln-m2",
                    {
                        "status": "cleaned",
                        "idempotency_key": "cleanup:pynq_z2:cyc-m2",
                        "board_id": "pynq_z2",
                        "cleanup_cycle_id": "cyc-m2",
                        "gateway_boot_id": "boot-WRONG",
                        "verification": {"verified": True},
                    },
                    require_metadata=True,
                )
                self.assertEqual(bad_boot["status"], "failed")
                self.assertEqual(bad_boot["error_code"], "gateway_boot_id_mismatch")
            finally:
                jm.close()


class TestAgentBootIdAndStartupInvalidation(unittest.TestCase):
    def test_ephemeral_boot_id_invalidation_and_reuse_rejection(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = GatewayConfig.from_data_dir(td)
            cfg.ensure_dirs()
            # Pre-seed clean mirror on pynq_z2.
            bm_pre = BoardManager(config=cfg, hardware_scanner=_no_op_scan)
            bm_pre.record_verified_clean_mirror(
                "pynq_z2",
                cleanup_job_id="cln-old",
                cleanup_cycle_id="cyc-old",
                gateway_boot_id="boot-prev",
                usb_path="pci-0000:00:14.0-usb-0:1.1",
                verified=True,
            )
            bm_pre.close()

            # Invalid raw boot ID rejected before starting.
            for bad in ("", " boot-1", "boot-1\n", "bad\x00id"):
                with self.assertRaises(ValueError):
                    gw_agent.run_agent_loop(
                        cfg=cfg,
                        server_ws_url="ws://127.0.0.1:9/ws/gateway",
                        gateway_id="gw-1",
                        gateway_token="tok",
                        gateway_boot_id=bad,
                    )

            captured_boots: list[str] = []

            class _FakeClient:
                def __init__(self, **kwargs):
                    captured_boots.append(str(kwargs.get("gateway_boot_id")))

                def start(self):
                    pass

                def stop(self):
                    pass

            with mock.patch.object(gw_agent, "GatewayRemoteClient", _FakeClient):
                ev1 = threading.Event()
                ev1.set()
                rc1 = gw_agent.run_agent_loop(
                    cfg=cfg,
                    server_ws_url="ws://127.0.0.1:9/ws/gateway",
                    gateway_id="gw-1",
                    gateway_token="tok",
                    stop_event=ev1,
                )
                self.assertEqual(rc1, 0)
                first_boot = captured_boots[0]

                # Reusing previous boot ID is strictly refused.
                with self.assertRaises(BoardStateError):
                    ev_bad = threading.Event()
                    ev_bad.set()
                    gw_agent.run_agent_loop(
                        cfg=cfg,
                        server_ws_url="ws://127.0.0.1:9/ws/gateway",
                        gateway_id="gw-1",
                        gateway_token="tok",
                        stop_event=ev_bad,
                        gateway_boot_id=first_boot,
                    )

                # Second process gets a distinct boot ID.
                ev2 = threading.Event()
                ev2.set()
                rc2 = gw_agent.run_agent_loop(
                    cfg=cfg,
                    server_ws_url="ws://127.0.0.1:9/ws/gateway",
                    gateway_id="gw-1",
                    gateway_token="tok",
                    stop_event=ev2,
                )
                self.assertEqual(rc2, 0)
                self.assertNotEqual(captured_boots[0], captured_boots[1])

            bm_after = BoardManager(config=cfg, hardware_scanner=_no_op_scan)
            try:
                snap = bm_after.get_continuity_snapshot("pynq_z2")["pynq_z2"]
                self.assertIs(snap["dirty_flag"], True)
                self.assertEqual(snap["cleanup_state"], "unknown_dirty")
                self.assertIsNone(snap["last_clean_job_id"])
                self.assertEqual(snap["mirror_boot_id"], captured_boots[1])
                meta = dict(bm_after._conn.execute("SELECT key, value FROM gateway_meta").fetchall())
                self.assertEqual(meta["last_boot_id"], captured_boots[1])
                self.assertEqual(meta["last_clean_shutdown"], "1")
            finally:
                bm_after.close()


if __name__ == "__main__":
    unittest.main()
