"""Milestone 4: Persistent local gateway job management with per-board FIFO queues.

Storage choice: SQLite (stdlib ``sqlite3`` in WAL mode) stored at ``data/gateway.db``.
Why SQLite over flat JSON files:
- ACID transactions prevent corrupted history under crashes or concurrent reads.
- Indexed queries by ``board_id``, ``status``, and ``created_at`` remain fast.
- Zero external daemon or package dependency, keeping the gateway lightweight.
"""

from __future__ import annotations

import json
import re
import sqlite3
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Dict, List, Optional, Sequence

from common.bitstream import BitstreamValidationError, validate_bitstream_for_board
from common.boards import UnsupportedBoardError, get_board_profile
from gateway.config import GatewayConfig
from gateway.services.programmer import FPGAProgrammer, JobStatus, ProgrammingRequest

CANCELLED_STATUS = "cancelled"
JOB_ID_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class JobManagerError(RuntimeError):
    """Base error for job store operations."""


class JobNotFoundError(JobManagerError):
    """Raised when a job_id does not exist in the local store."""


class JobValidationError(JobManagerError):
    """Raised when a job submission fails validation."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class GatewayJobManager:
    """Manages job persistence, validation, FIFO per-board queues, logs, and recovery."""

    def __init__(
        self,
        config: Optional[GatewayConfig] = None,
        *,
        db_path: Optional[Path] = None,
        programmer: Optional[FPGAProgrammer] = None,
        auto_start_workers: bool = False,
        on_job_event: Optional[Callable[[Dict[str, object]], None]] = None,
    ) -> None:
        self.config = config or GatewayConfig()
        self.db_path = Path(db_path) if db_path is not None else self.config.db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.programmer = programmer or FPGAProgrammer(config=self.config)
        self._on_job_event = on_job_event

        self._db_lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()
        try:
            import os as _os
            if self.db_path.is_file() and not self.db_path.is_symlink() and self.db_path.lstat().st_uid == _os.getuid():
                self.db_path.chmod(0o600)
        except OSError:
            pass

        self._worker_guard = threading.Lock()
        self._workers: Dict[str, threading.Thread] = {}
        self._wake_events: Dict[str, threading.Event] = {}
        self._stop_event = threading.Event()
        self._auto_start_workers = auto_start_workers

    def _init_schema(self) -> None:
        with self._db_lock:
            self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.execute("PRAGMA foreign_keys=ON;")
            self._conn.execute("PRAGMA trusted_schema=OFF;")
            self._conn.execute("PRAGMA busy_timeout=5000;")
            self._conn.execute("PRAGMA secure_delete=ON;")
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS jobs (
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
                CREATE INDEX IF NOT EXISTS idx_jobs_board_status
                    ON jobs(board_id, status, created_at);
                CREATE TABLE IF NOT EXISTS job_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    job_id TEXT NOT NULL,
                    timestamp TEXT NOT NULL,
                    level TEXT NOT NULL,
                    event TEXT NOT NULL,
                    message TEXT NOT NULL,
                    details_json TEXT,
                    FOREIGN KEY (job_id) REFERENCES jobs(job_id) ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_job_logs_job_id ON job_logs(job_id, id);
                """
            )
            self._conn.commit()

    def close(self) -> None:
        self.stop_workers()
        with self._db_lock:
            self._conn.close()

    def _log_event(
        self,
        job_id: str,
        level: str,
        event: str,
        message: str,
        details: Optional[Dict[str, object]] = None,
    ) -> None:
        ts = _utc_now()
        with self._db_lock:
            self._conn.execute(
                """
                INSERT INTO job_logs (job_id, timestamp, level, event, message, details_json)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (job_id, ts, level, event, message, json.dumps(details) if details else None),
            )
            self._conn.commit()

    def _emit(self, job: Dict[str, object]) -> None:
        if self._on_job_event is not None:
            try:
                self._on_job_event(job)
            except Exception:
                pass

    def _row_to_dict(self, row: sqlite3.Row) -> Dict[str, object]:
        d = dict(row)
        raw_result = d.pop("result_json", None)
        raw_meta = d.pop("metadata_json", None)
        d["result"] = json.loads(raw_result) if raw_result else None
        d["metadata"] = json.loads(raw_meta) if raw_meta else {}
        return d

    def recover_interrupted_jobs(self) -> int:
        """Mark stale in-flight jobs left by an unexpected restart as ``failed``."""
        now = _utc_now()
        with self._db_lock:
            rows = self._conn.execute(
                "SELECT job_id, status FROM jobs WHERE status IN (?, ?)",
                (JobStatus.VALIDATING.value, JobStatus.PROGRAMMING.value),
            ).fetchall()
            for row in rows:
                self._conn.execute(
                    """
                    UPDATE jobs
                    SET status = ?, error_code = ?, error_message = ?,
                        finished_at = ?, updated_at = ?
                    WHERE job_id = ?
                    """,
                    (
                        JobStatus.FAILED.value,
                        "gateway_restarted",
                        f"Job interrupted during '{row['status']}' by gateway restart",
                        now,
                        now,
                        row["job_id"],
                    ),
                )
            self._conn.commit()
        for row in rows:
            self._log_event(
                row["job_id"],
                "ERROR",
                "recovered_interrupted",
                f"Marked stale '{row['status']}' job as failed after restart",
            )
        return len(rows)

    def submit_job(
        self,
        board_id: str,
        bitstream_path: str,
        *,
        job_id: Optional[str] = None,
        expected_sha256: Optional[str] = None,
        timeout_seconds: Optional[int] = None,
        requested_by: str = "local-cli",
        metadata: Optional[Dict[str, object]] = None,
        validate_immediately: bool = True,
        record_rejected: bool = True,
    ) -> Dict[str, object]:
        """Validate and enqueue a programming job in FIFO order for ``board_id``."""
        jid = job_id.strip() if job_id else str(uuid.uuid4())
        if not JOB_ID_PATTERN.match(jid):
            raise JobValidationError(
                "invalid_job_id",
                "job_id must be 1-64 characters matching [A-Za-z0-9][A-Za-z0-9_-]*",
            )

        timeout = (
            timeout_seconds
            if timeout_seconds is not None
            else self.programmer.default_timeout_seconds
        )
        if not isinstance(timeout, int) or timeout <= 0 or timeout > 600:
            raise JobValidationError(
                "invalid_timeout",
                f"timeout_seconds must be an integer between 1 and 600 (got {timeout!r})",
            )

        now = _utc_now()
        bit_meta = None
        profile = None
        err_code: Optional[str] = None
        err_msg: Optional[str] = None

        resolved_bid: Optional[str] = None
        try:
            resolved_bid, profile, _inst_usb_path, _inst_serial = self.programmer._resolve_board(board_id)
            if validate_immediately:
                bit_meta = validate_bitstream_for_board(
                    bitstream_path,
                    self.programmer.allowed_dirs,
                    board_profile=profile,
                    expected_fpga_part=profile.fpga_part,
                    expected_sha256=expected_sha256,
                    max_bytes=self.programmer.max_bitstream_bytes,
                )
        except UnsupportedBoardError as exc:
            err_code, err_msg = "unsupported_board", str(exc)
        except BitstreamValidationError as exc:
            err_code, err_msg = exc.code, exc.message

        status = JobStatus.FAILED.value if err_code else JobStatus.QUEUED.value
        canonical_board = resolved_bid if resolved_bid is not None else str(board_id)
        canonical_path = bit_meta.path if bit_meta else str(bitstream_path)

        if err_code and not record_rejected:
            raise JobValidationError(err_code, err_msg or "Validation failed")

        with self._db_lock:
            try:
                self._conn.execute(
                    """
                    INSERT INTO jobs (
                        job_id, board_id, bitstream_path, bitstream_filename,
                        bitstream_sha256, expected_sha256, size_bytes, fpga_part,
                        requested_by, status, hardware_test_status, error_code,
                        error_message, timeout_seconds, metadata_json,
                        created_at, finished_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        jid,
                        canonical_board,
                        canonical_path,
                        bit_meta.filename if bit_meta else Path(str(bitstream_path)).name,
                        bit_meta.sha256 if bit_meta else None,
                        expected_sha256,
                        bit_meta.size_bytes if bit_meta else None,
                        profile.fpga_part if profile else None,
                        requested_by,
                        status,
                        "not_run",
                        err_code,
                        err_msg,
                        timeout,
                        json.dumps(metadata or {}),
                        now,
                        now if err_code else None,
                        now,
                    ),
                )
                self._conn.commit()
            except sqlite3.IntegrityError as exc:
                raise JobValidationError(
                    "duplicate_job_id", f"Job ID '{jid}' already exists"
                ) from exc

        if err_code:
            self._log_event(jid, "ERROR", "validation_failed", err_msg or err_code, {"code": err_code})
            job = self.get_job(jid)
            self._emit(job)
            raise JobValidationError(err_code, err_msg or "Validation failed")

        self._log_event(
            jid,
            "INFO",
            "queued",
            f"Queued for board '{canonical_board}' ({bit_meta.filename if bit_meta else bitstream_path})",
            {"sha256": bit_meta.sha256 if bit_meta else None},
        )
        job = self.get_job(jid)
        self._emit(job)

        if self._auto_start_workers:
            self.start_worker(canonical_board)
            self._signal_worker(canonical_board)
        return job

    def get_job(self, job_id: str) -> Dict[str, object]:
        with self._db_lock:
            row = self._conn.execute("SELECT * FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
        if row is None:
            raise JobNotFoundError(f"Job '{job_id}' not found")
        return self._row_to_dict(row)

    def list_jobs(
        self,
        *,
        board_id: Optional[str] = None,
        status: Optional[str] = None,
        requested_by: Optional[str] = None,
        limit: int = 50,
    ) -> List[Dict[str, object]]:
        clauses: List[str] = []
        params: List[object] = []
        if board_id:
            clauses.append("board_id = ?")
            params.append(board_id)
        if status:
            clauses.append("status = ?")
            params.append(status)
        if requested_by:
            clauses.append("requested_by = ?")
            params.append(requested_by)
        where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
        lim = max(1, min(int(limit), 500))
        params.append(lim)
        with self._db_lock:
            rows = self._conn.execute(
                f"SELECT * FROM jobs {where} ORDER BY rowid DESC LIMIT ?",
                params,
            ).fetchall()
        return [self._row_to_dict(r) for r in rows]

    def get_job_logs(self, job_id: str) -> List[Dict[str, object]]:
        # Ensure job exists
        self.get_job(job_id)
        with self._db_lock:
            rows = self._conn.execute(
                "SELECT timestamp, level, event, message, details_json FROM job_logs WHERE job_id = ? ORDER BY id ASC",
                (job_id,),
            ).fetchall()
        out = []
        for r in rows:
            out.append(
                {
                    "timestamp": r["timestamp"],
                    "level": r["level"],
                    "event": r["event"],
                    "message": r["message"],
                    "details": json.loads(r["details_json"]) if r["details_json"] else None,
                }
            )
        return out

    def cancel_job(self, job_id: str) -> Dict[str, object]:
        """Cancel a job only while it is still ``queued``."""
        now = _utc_now()
        with self._db_lock:
            row = self._conn.execute("SELECT status FROM jobs WHERE job_id = ?", (job_id,)).fetchone()
            if row is None:
                raise JobNotFoundError(f"Job '{job_id}' not found")
            if row["status"] != JobStatus.QUEUED.value:
                raise JobManagerError(
                    f"Cannot cancel job '{job_id}' in status '{row['status']}'; only queued jobs may be cancelled"
                )
            self._conn.execute(
                "UPDATE jobs SET status = ?, finished_at = ?, updated_at = ? WHERE job_id = ?",
                (CANCELLED_STATUS, now, now, job_id),
            )
            self._conn.commit()
        self._log_event(job_id, "INFO", "cancelled", "Job cancelled before execution")
        job = self.get_job(job_id)
        self._emit(job)
        return job

    def queue_depth(self, board_id: Optional[str] = None) -> int:
        with self._db_lock:
            if board_id:
                row = self._conn.execute(
                    "SELECT COUNT(*) FROM jobs WHERE board_id = ? AND status = ?",
                    (board_id, JobStatus.QUEUED.value),
                ).fetchone()
            else:
                row = self._conn.execute(
                    "SELECT COUNT(*) FROM jobs WHERE status = ?",
                    (JobStatus.QUEUED.value,),
                ).fetchone()
        return int(row[0]) if row else 0

    def _claim_next_queued(self, board_id: str) -> Optional[Dict[str, object]]:
        """Atomically pop the oldest queued job for ``board_id`` and transition to ``validating``."""
        now = _utc_now()
        with self._db_lock:
            row = self._conn.execute(
                """
                SELECT * FROM jobs
                WHERE board_id = ? AND status = ?
                ORDER BY rowid ASC
                LIMIT 1
                """,
                (board_id, JobStatus.QUEUED.value),
            ).fetchone()
            if row is None:
                return None
            cur = self._conn.execute(
                """
                UPDATE jobs
                SET status = ?, started_at = ?, updated_at = ?
                WHERE job_id = ? AND status = ?
                """,
                (
                    JobStatus.VALIDATING.value,
                    now,
                    now,
                    row["job_id"],
                    JobStatus.QUEUED.value,
                ),
            )
            self._conn.commit()
            if cur.rowcount != 1:
                return None
            updated = self._conn.execute(
                "SELECT * FROM jobs WHERE job_id = ?", (row["job_id"],)
            ).fetchone()
        return self._row_to_dict(updated) if updated else None

    def process_next(
        self,
        board_id: str,
        *,
        on_status_update: Optional[Callable[[str, str, str], None]] = None,
    ) -> Optional[Dict[str, object]]:
        """Execute the next queued job for ``board_id`` synchronously; return None if queue is empty."""
        job = self._claim_next_queued(board_id)
        if job is None:
            return None

        jid = str(job["job_id"])
        self._log_event(jid, "INFO", "started", f"Claimed job from queue for board '{board_id}'")
        self._emit(job)
        if on_status_update is not None:
            try:
                on_status_update(jid, JobStatus.VALIDATING.value, "Claimed from FIFO queue")
            except Exception:
                pass

        def on_status(status: str, note: str) -> None:
            now = _utc_now()
            with self._db_lock:
                self._conn.execute(
                    "UPDATE jobs SET status = ?, updated_at = ? WHERE job_id = ?",
                    (status, now, jid),
                )
                self._conn.commit()
            self._log_event(jid, "INFO", f"status:{status}", note or f"Transitioned to {status}")
            if on_status_update is not None:
                try:
                    on_status_update(jid, status, note)
                except Exception:
                    pass

        meta = job.get("metadata") if isinstance(job.get("metadata"), dict) else {}
        req = ProgrammingRequest(
            job_id=jid,
            board_id=str(job["board_id"]),
            bitstream_path=str(job["bitstream_path"]),
            expected_sha256=job["expected_sha256"] if isinstance(job.get("expected_sha256"), str) else None,
            timeout_seconds=int(job["timeout_seconds"]),
            requested_by=str(job["requested_by"]),
            busdev_num=str(meta["busdev_num"]) if meta.get("busdev_num") else None,
            ftdi_serial=str(meta["ftdi_serial"]) if meta.get("ftdi_serial") else None,
            usb_path=str(meta["usb_path"]) if meta.get("usb_path") else None,
            metadata=meta,
        )
        result = self.programmer.program(req, status_callback=on_status)

        now = _utc_now()
        err = result.get("error") if isinstance(result.get("error"), dict) else None
        prog = result.get("programming") if isinstance(result.get("programming"), dict) else None
        bit = result.get("bitstream") if isinstance(result.get("bitstream"), dict) else None

        with self._db_lock:
            self._conn.execute(
                """
                UPDATE jobs
                SET status = ?,
                    hardware_test_status = ?,
                    bitstream_sha256 = COALESCE(?, bitstream_sha256),
                    bitstream_filename = COALESCE(?, bitstream_filename),
                    size_bytes = COALESCE(?, size_bytes),
                    return_code = ?,
                    error_code = ?,
                    error_message = ?,
                    result_json = ?,
                    finished_at = ?,
                    duration_ms = ?,
                    updated_at = ?
                WHERE job_id = ?
                """,
                (
                    result["status"],
                    result["hardware_test_status"],
                    bit.get("sha256") if bit else None,
                    bit.get("filename") if bit else None,
                    bit.get("size_bytes") if bit else None,
                    prog.get("return_code") if prog else None,
                    err.get("code") if err else None,
                    err.get("message") if err else None,
                    json.dumps(result),
                    result.get("finished_at") or now,
                    result.get("duration_ms"),
                    now,
                    jid,
                ),
            )
            self._conn.commit()

        level = "INFO" if result["status"] == JobStatus.PROGRAMMED.value else "ERROR"
        self._log_event(
            jid,
            level,
            "finished",
            f"Completed with status '{result['status']}'"
            + (f" ({err.get('code')}: {err.get('message')})" if err else ""),
            {"return_code": prog.get("return_code") if prog else None},
        )
        final_job = self.get_job(jid)
        self._emit(final_job)
        return final_job

    def drain_board(self, board_id: str) -> List[Dict[str, object]]:
        """Process all currently queued jobs for ``board_id`` in strict FIFO order."""
        completed: List[Dict[str, object]] = []
        while True:
            job = self.process_next(board_id)
            if job is None:
                break
            completed.append(job)
        return completed

    def _signal_worker(self, board_id: str) -> None:
        with self._worker_guard:
            ev = self._wake_events.get(board_id)
            if ev is not None:
                ev.set()

    def start_worker(self, board_id: str) -> None:
        """Start a single dedicated FIFO worker thread for ``board_id`` if not running."""
        with self._worker_guard:
            existing = self._workers.get(board_id)
            if existing is not None and existing.is_alive():
                return
            wake = threading.Event()
            self._wake_events[board_id] = wake
            self._stop_event.clear()

            def loop() -> None:
                while not self._stop_event.is_set():
                    processed = self.process_next(board_id)
                    if processed is None:
                        wake.wait(timeout=0.5)
                        wake.clear()

            t = threading.Thread(target=loop, name=f"fpga-worker-{board_id}", daemon=True)
            self._workers[board_id] = t
            t.start()

    def stop_workers(self, timeout: float = 5.0) -> None:
        self._stop_event.set()
        with self._worker_guard:
            events = list(self._wake_events.values())
            threads = list(self._workers.values())
            self._workers.clear()
        for ev in events:
            ev.set()
        for t in threads:
            t.join(timeout=timeout)
