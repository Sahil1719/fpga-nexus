"""Milestone 4 automated tests for GatewayJobManager."""

from __future__ import annotations

import tempfile
import threading
import time
import unittest
from pathlib import Path

from gateway.services.job_manager import (
    CANCELLED_STATUS,
    GatewayJobManager,
    JobManagerError,
    JobNotFoundError,
    JobValidationError,
)
from gateway.services.programmer import CommandResult, FPGAProgrammer
from tests.test_m3_programmer import make_synthetic_bit, ready_scan


class TestMilestone4JobManager(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.allowed = self.root / "jobs"
        self.allowed.mkdir()
        self.db_path = self.root / "gateway.db"
        self.locks = self.root / "locks"
        self.audit = self.root / "logs" / "programming.log"
        self.bit = self.allowed / "design.bit"
        self.bit.write_bytes(make_synthetic_bit())
        self.exec_order: list[str] = []
        self.active_count = 0
        self.max_concurrent = 0
        self._guard = threading.Lock()

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _make_manager(self, *, runner=None, auto_start: bool = False) -> GatewayJobManager:
        def default_runner(cmd, timeout):
            with self._guard:
                self.active_count += 1
                self.max_concurrent = max(self.max_concurrent, self.active_count)
            time.sleep(0.03)
            with self._guard:
                self.active_count -= 1
            return CommandResult(0, "Load SRAM: 100.00%\nDone\n", "")

        prog = FPGAProgrammer(
            allowed_dirs=(self.allowed,),
            locks_dir=self.locks,
            audit_log_path=self.audit,
            hardware_scanner=ready_scan,
            command_runner=runner or default_runner,
            executable_finder=lambda name: f"/usr/bin/{name}",
        )
        return GatewayJobManager(
            db_path=self.db_path,
            programmer=prog,
            auto_start_workers=auto_start,
        )

    def test_fifo_queue_and_logs_and_persistence(self) -> None:
        events: list[tuple[str, str]] = []
        mgr = self._make_manager()
        mgr._on_job_event = lambda j: events.append((j["job_id"], j["status"]))

        j1 = mgr.submit_job("pynq_z2", str(self.bit), job_id="job-a", requested_by="alice")
        j2 = mgr.submit_job("pynq_z2", str(self.bit), job_id="job-b", requested_by="bob")
        self.assertEqual(j1["status"], "queued")
        self.assertEqual(j2["status"], "queued")
        self.assertEqual(mgr.queue_depth("pynq_z2"), 2)

        order = []
        res1 = mgr.process_next("pynq_z2")
        res2 = mgr.process_next("pynq_z2")
        res3 = mgr.process_next("pynq_z2")
        order.extend([res1["job_id"], res2["job_id"]])
        self.assertEqual(order, ["job-a", "job-b"])
        self.assertIsNone(res3)
        self.assertEqual(res1["status"], "programmed")
        self.assertEqual(res1["hardware_test_status"], "requires_user_confirmation")
        self.assertEqual(mgr.queue_depth("pynq_z2"), 0)

        logs = mgr.get_job_logs("job-a")
        self.assertGreaterEqual(len(logs), 4)
        self.assertEqual(logs[0]["event"], "queued")
        self.assertEqual(logs[-1]["event"], "finished")

        # Persistence across re-open
        mgr.close()
        mgr2 = self._make_manager()
        try:
            loaded = mgr2.get_job("job-b")
            self.assertEqual(loaded["status"], "programmed")
            self.assertEqual(loaded["requested_by"], "bob")
            self.assertEqual(len(mgr2.list_jobs(board_id="pynq_z2")), 2)
            self.assertEqual(len(mgr2.list_jobs(requested_by="alice")), 1)
        finally:
            mgr2.close()

    def test_background_worker_serializes_concurrent_submissions(self) -> None:
        mgr = self._make_manager(auto_start=True)
        try:
            for i in range(4):
                mgr.submit_job("pynq_z2", str(self.bit), job_id=f"seq-{i}")

            deadline = time.monotonic() + 5.0
            while time.monotonic() < deadline:
                if mgr.queue_depth("pynq_z2") == 0 and all(
                    mgr.get_job(f"seq-{i}")["status"] == "programmed" for i in range(4)
                ):
                    break
                time.sleep(0.05)

            self.assertEqual(self.max_concurrent, 1)
            for i in range(4):
                self.assertEqual(mgr.get_job(f"seq-{i}")["status"], "programmed")
        finally:
            mgr.close()

    def test_validation_rejection_recorded_and_raises(self) -> None:
        mgr = self._make_manager()
        try:
            with self.assertRaises(JobValidationError) as ctx:
                mgr.submit_job("mimas_a7", str(self.bit), job_id="bad-board")
            self.assertEqual(ctx.exception.code, "unsupported_board")
            rec = mgr.get_job("bad-board")
            self.assertEqual(rec["status"], "failed")
            self.assertEqual(rec["error_code"], "unsupported_board")
            self.assertEqual(mgr.queue_depth(), 0)
        finally:
            mgr.close()

    def test_duplicate_and_invalid_job_id(self) -> None:
        mgr = self._make_manager()
        try:
            mgr.submit_job("pynq_z2", str(self.bit), job_id="dup-1")
            with self.assertRaises(JobValidationError) as ctx:
                mgr.submit_job("pynq_z2", str(self.bit), job_id="dup-1")
            self.assertEqual(ctx.exception.code, "duplicate_job_id")
            with self.assertRaises(JobValidationError) as ctx2:
                mgr.submit_job("pynq_z2", str(self.bit), job_id="../evil")
            self.assertEqual(ctx2.exception.code, "invalid_job_id")
        finally:
            mgr.close()

    def test_cancel_queued_and_reject_cancel_completed(self) -> None:
        mgr = self._make_manager()
        try:
            mgr.submit_job("pynq_z2", str(self.bit), job_id="cancel-me")
            c = mgr.cancel_job("cancel-me")
            self.assertEqual(c["status"], CANCELLED_STATUS)
            self.assertIsNone(mgr.process_next("pynq_z2"))
            with self.assertRaises(JobManagerError):
                mgr.cancel_job("cancel-me")
            with self.assertRaises(JobNotFoundError):
                mgr.get_job("nonexistent")
        finally:
            mgr.close()

    def test_failure_status_and_logs(self) -> None:
        mgr = self._make_manager(runner=lambda cmd, t: CommandResult(1, "", "JTAG error"))
        try:
            mgr.submit_job("pynq_z2", str(self.bit), job_id="fail-1")
            res = mgr.process_next("pynq_z2")
            self.assertEqual(res["status"], "failed")
            self.assertEqual(res["error_code"], "programming_failed")
            self.assertEqual(res["return_code"], 1)
            logs = mgr.get_job_logs("fail-1")
            self.assertEqual(logs[-1]["level"], "ERROR")
        finally:
            mgr.close()

    def test_recover_interrupted_jobs(self) -> None:
        mgr = self._make_manager()
        try:
            mgr.submit_job("pynq_z2", str(self.bit), job_id="stale-1")
            # Simulate crash mid-programming
            with mgr._db_lock:
                mgr._conn.execute(
                    "UPDATE jobs SET status = 'programming' WHERE job_id = 'stale-1'"
                )
                mgr._conn.commit()
            recovered = mgr.recover_interrupted_jobs()
            self.assertEqual(recovered, 1)
            rec = mgr.get_job("stale-1")
            self.assertEqual(rec["status"], "failed")
            self.assertEqual(rec["error_code"], "gateway_restarted")
        finally:
            mgr.close()


if __name__ == "__main__":
    unittest.main()
