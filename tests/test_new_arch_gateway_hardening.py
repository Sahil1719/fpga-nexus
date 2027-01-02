"""Step B regression tests: Gateway hardening (FIFO, killpg, USB selectors, non-fault errors, cleanup)."""

from __future__ import annotations

import hashlib
import os
import queue
import struct
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from common.boards import get_board_profile
from gateway.config import GatewayConfig
from gateway.hardware import detector
from gateway.services.board_manager import BoardManager
from gateway.services.job_manager import GatewayJobManager
from gateway.services.programmer import (
    CommandResult,
    FPGAProgrammer,
    ProgrammingRequest,
    _default_command_runner,
    build_openfpgaloader_command,
)
from gateway.services.remote_client import GatewayRemoteClient
from gateway.services import remote_client as remote_client_mod
import socket


def _complete_v2_handshake(rc: GatewayRemoteClient, test: unittest.TestCase) -> None:
    """Perform a real protocol-v2 registration handshake before direct handler assertions."""
    sent: list[dict] = []

    class _FakeHandshakerWS:
        def __init__(self) -> None:
            self._q: "queue.Queue[dict | None]" = queue.Queue()

        def send_json(self, payload: dict) -> None:
            sent.append(payload)
            if payload.get("type") == "register":
                self._q.put({
                    "type": "registered",
                    "ok": True,
                    "protocol_version": 2,
                    "gateway_id": rc.gateway_id,
                    "gateway_boot_id": payload.get("gateway_boot_id"),
                    "server_reconciling": False,
                    "board_reconcile_results": {},
                })

        def recv_json(self, timeout: float = 0.1):
            try:
                return self._q.get(timeout=timeout)
            except queue.Empty as exc:
                raise socket.timeout() from exc

        def close(self) -> None:
            pass

    fake_ws = _FakeHandshakerWS()
    with mock.patch.object(remote_client_mod, "connect_ws", return_value=fake_ws):
        rc.start()
        test.assertTrue(rc.connected_event.wait(timeout=2.0))
        reg = next(m for m in sent if m.get("type") == "register")
        test.assertEqual(reg["protocol_version"], 2)
        test.assertEqual(reg["gateway_boot_id"], rc.gateway_boot_id)
        test.assertIn("continuity_mirror", reg["capabilities"]["features"])
        fake_ws._q.put(None)
        rc.stop(timeout=2.0)
    # Restore running state so subsequent direct _handle_* calls exercise active mode and _outbox.
    rc._stop.clear()
    with rc._state_lock:
        rc._registered = True
        rc._recovery_mode = False


def _make_fake_bit(part: str = "xc7z020clg400-1", payload_len: int = 128) -> bytes:
    header = bytes.fromhex("00090ff00ff00ff00ff0000001")
    def _tag(k: str, v: str) -> bytes:
        b = v.encode("ascii") + b"\x00"
        return k.encode("ascii") + struct.pack(">H", len(b)) + b
    payload = b"\xff" * 16 + b"\xaa\x99\x55\x66" + b"\x00" * (payload_len - 20)
    return header + _tag("a", "test_design") + _tag("b", part) + _tag("c", "2026/12/22") + _tag("d", "10:00:00") + b"e" + struct.pack(">I", len(payload)) + payload


def _fake_scanner(*, busdev_num=None, ftdi_serial=None, usb_path=None):
    return {
        "usb": {
            "detected": True,
            "devices": [{
                "vendor_id": "0403",
                "product_id": "6010",
                "bus": "001",
                "device": "035",
                "busdev_num": busdev_num or "001:035",
                "usb_path": usb_path or "pci-0000:00:14.0-usb-0:10:1.0",
                "ftdi_serial": ftdi_serial or "1234-tul",
                "shared_factory_serial": True,
            }],
        },
        "jtag": {"detected": True, "fpga_model": "xc7z020", "manufacturer": "xilinx", "family": "zynq"},
        "hardware_status": "ready",
    }


class TestGatewayHardeningStepB(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.jobs_dir = self.root / "jobs"
        self.locks_dir = self.root / "locks"
        self.logs_dir = self.root / "logs"
        self.jobs_dir.mkdir()
        self.locks_dir.mkdir()
        self.logs_dir.mkdir()
        self.cfg = GatewayConfig(
            repo_root=self.root,
            data_dir=self.root,
            jobs_dir=self.jobs_dir,
            locks_dir=self.locks_dir,
            logs_dir=self.logs_dir,
            db_path=self.root / "gateway.db",
            allowed_bitstream_dirs=(self.jobs_dir,),
            cleanup_job_artifacts=True,
        )
        self.bit_bytes = _make_fake_bit()
        self.bit_sha = hashlib.sha256(self.bit_bytes).hexdigest()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_usb_selector_validation_rejects_injection(self) -> None:
        with self.assertRaises(ValueError):
            detector.validate_busdev_num("001:035; id")
        with self.assertRaises(ValueError):
            detector.validate_ftdi_serial("1234-tul && rm -rf /")
        self.assertEqual(detector.validate_busdev_num("001:035"), "001:035")
        self.assertEqual(detector.validate_ftdi_serial("FT-001_A"), "FT-001_A")

    def test_detect_usb_parses_busdev_and_shared_serial_warning(self) -> None:
        fake_lsusb = {
            "returncode": 0,
            "stdout": "Bus 001 Device 035: ID 0403:6010 Future Technology Devices International, Ltd FT2232C/D/H Dual UART/FIFO IC\n",
            "stderr": "",
        }
        fake_props = {
            "usb_path": "pci-0000:00:14.0-usb-0:10:1.0",
            "ftdi_serial": "1234-tul",
            "vendor_string": "Xilinx",
            "model_string": "TUL",
        }
        with mock.patch.object(detector.shutil, "which", return_value="/usr/bin/lsusb"), \
             mock.patch.object(detector, "run_command", return_value=fake_lsusb), \
             mock.patch.object(detector, "_read_udev_usb_props", return_value=fake_props), \
             mock.patch.object(detector, "detect_jtag", return_value={"detected": True, "fpga_model": "xc7z020"}):
            res = detector.scan_hardware(usb_path="pci-0000:00:14.0-usb-0:10:1.0")
        self.assertEqual(res["hardware_status"], "ready")
        dev = res["usb"]["devices"][0]
        self.assertEqual(dev["busdev_num"], "001:035")
        self.assertTrue(dev["shared_factory_serial"])
        self.assertIn("warnings", res)

    def test_build_openfpgaloader_command_prefers_busdev_over_serial(self) -> None:
        prof = get_board_profile("pynq_z2")
        cmd = build_openfpgaloader_command(
            "/usr/bin/openFPGALoader", prof, "/tmp/x.bit",
            busdev_num="001:035", ftdi_serial="1234-tul",
        )
        self.assertEqual(cmd, ["/usr/bin/openFPGALoader", "-b", "pynq_z2", "--busdev-num", "001:035", "/tmp/x.bit"])
        cmd_ser = build_openfpgaloader_command(
            "/usr/bin/openFPGALoader", prof, "/tmp/x.bit",
            ftdi_serial="UNIQUE-99",
        )
        self.assertEqual(cmd_ser, ["/usr/bin/openFPGALoader", "-b", "pynq_z2", "--ftdi-serial", "UNIQUE-99", "/tmp/x.bit"])

    def test_command_runner_kills_entire_process_group_on_timeout(self) -> None:
        pid_file = self.root / "child.pid"
        script = (
            f"import subprocess, time, pathlib; "
            f"p = subprocess.Popen([{sys.executable!r}, '-c', 'import time; time.sleep(30)']); "
            f"pathlib.Path({str(pid_file)!r}).write_text(str(p.pid)); "
            f"time.sleep(30)"
        )
        t0 = time.monotonic()
        res = _default_command_runner([sys.executable, "-c", script], timeout=1)
        elapsed = time.monotonic() - t0
        self.assertTrue(res.timed_out)
        self.assertEqual(res.returncode, -1)
        self.assertLess(elapsed, 5.0)
        self.assertIn("process group terminated", res.stderr)
        if pid_file.exists():
            child_pid = int(pid_file.read_text().strip())
            time.sleep(0.2)
            # Child process must no longer be alive.
            alive = True
            try:
                os.kill(child_pid, 0)
            except ProcessLookupError:
                alive = False
            self.assertFalse(alive, f"Orphan child PID {child_pid} survived process-group kill")

    def test_programmer_invalid_usb_selector_fails_safely(self) -> None:
        bit_file = self.jobs_dir / "sel.bit"
        bit_file.write_bytes(self.bit_bytes)
        prog = FPGAProgrammer(
            config=self.cfg,
            hardware_scanner=_fake_scanner,
            executable_finder=lambda _n: "/usr/bin/openFPGALoader",
            command_runner=lambda _c, _t: CommandResult(0, "ok", ""),
        )
        res = prog.program(ProgrammingRequest(board_id="pynq_z2", bitstream_path=str(bit_file), busdev_num="bad;cmd"))
        self.assertEqual(res["status"], "failed")
        self.assertEqual(res["error"]["code"], "invalid_usb_selector")

    def test_board_manager_non_fault_failure_keeps_board_operational(self) -> None:
        bm = BoardManager(config=self.cfg, hardware_scanner=_fake_scanner)
        try:
            bm.refresh_hardware("pynq_z2")
            st = bm.get_board_status("pynq_z2")
            self.assertEqual(st["operational_status"], "operational")
            self.assertEqual(st["usb_identity"]["busdev_num"], "001:035")
            bm.mark_programming_started("pynq_z2", "job-user-err")
            bm.mark_programming_finished("pynq_z2", "job-user-err", succeeded=False, fault=False)
            st2 = bm.get_board_status("pynq_z2")
            self.assertEqual(st2["operational_status"], "operational")
            self.assertEqual(st2["availability"], "available")
            self.assertIsNone(st2["error_state"])
            bm.mark_programming_started("pynq_z2", "job-hw-err")
            bm.mark_programming_finished("pynq_z2", "job-hw-err", succeeded=False, fault=True, error_code="programming_failed", error_message="USB dropped")
            st3 = bm.get_board_status("pynq_z2")
            self.assertEqual(st3["operational_status"], "fault")
            self.assertEqual(st3["error_state"]["code"], "programming_failed")
        finally:
            bm.close()

    def test_job_manager_pragmas_and_status_callback(self) -> None:
        bit_file = self.jobs_dir / "cb.bit"
        bit_file.write_bytes(self.bit_bytes)
        events = []
        prog = FPGAProgrammer(
            config=self.cfg,
            hardware_scanner=_fake_scanner,
            executable_finder=lambda _n: "/usr/bin/openFPGALoader",
            command_runner=lambda cmd, _t: CommandResult(0, " ".join(cmd), ""),
        )
        jm = GatewayJobManager(config=self.cfg, programmer=prog)
        try:
            ts = jm._conn.execute("PRAGMA trusted_schema;").fetchone()[0]
            sd = jm._conn.execute("PRAGMA secure_delete;").fetchone()[0]
            self.assertEqual(ts, 0)
            self.assertEqual(sd, 1)
            jm.submit_job("pynq_z2", str(bit_file), job_id="j-cb", metadata={"busdev_num": "001:035"})
            final = jm.process_next("pynq_z2", on_status_update=lambda jid, st, note: events.append((jid, st)))
            self.assertEqual(final["status"], "programmed")
            self.assertIn(("j-cb", "programming"), events)
            self.assertIn("--busdev-num 001:035", final["result"]["programming"]["stdout"])
        finally:
            jm.close()

    def test_remote_client_fifo_no_overlap_cleanup_and_no_fault_poisoning(self) -> None:
        order = []
        active_lock = threading.Lock()
        active_count = [0]
        max_concurrent = [0]

        def runner(cmd, _t):
            jid = Path(cmd[-1]).stem
            with active_lock:
                active_count[0] += 1
                max_concurrent[0] = max(max_concurrent[0], active_count[0])
                order.append(jid)
            time.sleep(0.15)
            with active_lock:
                active_count[0] -= 1
            return CommandResult(0, "Load SRAM 100%", "")

        prog = FPGAProgrammer(
            config=self.cfg,
            hardware_scanner=_fake_scanner,
            executable_finder=lambda _n: "/usr/bin/openFPGALoader",
            command_runner=runner,
        )
        bm = BoardManager(config=self.cfg, hardware_scanner=_fake_scanner)
        bm.refresh_hardware("pynq_z2")
        jm = GatewayJobManager(config=self.cfg, programmer=prog)
        rc = GatewayRemoteClient(
            server_ws_url="wss://127.0.0.1:9/ws/gateway",
            gateway_id="gw-test",
            gateway_token="tok",
            board_manager=bm,
            job_manager=jm,
            config=self.cfg,
        )
        _complete_v2_handshake(rc, self)

        # Mock download to write local bytes directly (valid for j1, j2; bad header for jbad).
        def fake_dl(job_id, _path, _sha, *, ext=".bit"):
            p = self.jobs_dir / f"{job_id}{ext}"
            if job_id == "jbad":
                p.write_bytes(b"NOT_A_XILINX_BIT")
            else:
                p.write_bytes(self.bit_bytes)
            return p

        rc._download_bitstream = fake_dl  # type: ignore[method-assign]
        try:
            rc._handle_job_assign({"job_id": "j1", "board_id": "pynq_z2", "sha256": self.bit_sha, "download_path": "/api/v1/gateway/jobs/j1/bitstream"})
            rc._handle_job_assign({"job_id": "j2", "board_id": "pynq_z2", "sha256": self.bit_sha, "download_path": "/api/v1/gateway/jobs/j2/bitstream"})
            rc._handle_job_assign({"job_id": "jbad", "board_id": "pynq_z2", "sha256": hashlib.sha256(b"NOT_A_XILINX_BIT").hexdigest(), "download_path": "/api/v1/gateway/jobs/jbad/bitstream"})
            rc._handle_job_assign({"job_id": "jcancel", "board_id": "pynq_z2", "sha256": self.bit_sha, "download_path": "/api/v1/gateway/jobs/jcancel/bitstream"})
            rc._handle_job_cancel({"job_id": "jcancel"})

            results = {}
            updates = []
            deadline = time.monotonic() + 8.0
            while len(results) < 4 and time.monotonic() < deadline:
                try:
                    msg = rc._outbox.get(timeout=0.1)
                except queue.Empty:
                    continue
                if msg["type"] == "job_result":
                    results[msg["job_id"]] = msg["result"]
                elif msg["type"] == "job_update":
                    updates.append((msg["job_id"], msg["status"]))

            self.assertEqual(set(results.keys()), {"j1", "j2", "jbad", "jcancel"})
            self.assertEqual(results["j1"]["status"], "programmed")
            self.assertEqual(results["j2"]["status"], "programmed")
            self.assertEqual(results["jbad"]["status"], "failed")
            self.assertEqual(results["jbad"]["error"]["code"], "invalid_bitstream_header")
            self.assertEqual(results["jcancel"]["status"], "cancelled")
            # Strict FIFO order and zero overlapping programming calls!
            self.assertEqual(order, ["j1", "j2"])
            self.assertEqual(max_concurrent[0], 1)
            # Mid-job status relayed over outbox.
            self.assertIn(("j1", "programming"), updates)
            # User validation failure did NOT poison board into 'fault'!
            b_st = bm.get_board_status("pynq_z2")
            self.assertEqual(b_st["operational_status"], "operational")
            self.assertEqual(b_st["availability"], "available")
            # Staged .bit artifacts cleaned up after completion!
            for jid in ("j1", "j2", "jbad", "jcancel"):
                self.assertFalse((self.jobs_dir / f"{jid}.bit").exists(), f"Artifact {jid}.bit was not cleaned up")
        finally:
            rc.stop()
            jm.close()
            bm.close()

    def test_remote_client_board_scan_emits_board_status(self) -> None:
        bm = BoardManager(config=self.cfg, hardware_scanner=_fake_scanner)
        jm = GatewayJobManager(config=self.cfg)
        rc = GatewayRemoteClient(
            server_ws_url="wss://127.0.0.1:9/ws/gateway",
            gateway_id="gw-scan",
            gateway_token="tok",
            board_manager=bm,
            job_manager=jm,
            config=self.cfg,
        )
        _complete_v2_handshake(rc, self)
        try:
            rc._handle_board_scan({"board_id": "pynq_z2"})
            msg = rc._outbox.get(timeout=3.0)
            self.assertEqual(msg["type"], "board_status")
            self.assertEqual(msg["board"]["operational_status"], "operational")
            self.assertEqual(msg["board"]["usb_identity"]["busdev_num"], "001:035")
        finally:
            rc.stop()
            jm.close()
            bm.close()


if __name__ == "__main__":
    unittest.main()
