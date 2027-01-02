"""Central SQLite WAL store backing FPGA Nexus Server (Milestones 6, 7, 8).

Stores:
- ``users`` (scrypt password hashes, roles: ``user`` | ``admin``)
- ``sessions`` (SHA-256 hashed bearer tokens, expiry, revocation)
- ``hosts`` (registered host PCs performing local synthesis/PnR/bitstream build)
- ``gateways`` (SHA-256 hashed gateway auth tokens, online status, heartbeat)
- ``boards`` (board state reported by gateways + centralized availability view)
- ``reservations`` (active/released/expired reservations, TTL, unique active/board)
- ``remote_jobs`` (submitted jobs, ownership, bitstream metadata, lifecycle & results)
- ``audit_log`` (security and operational audit trail)
"""

from __future__ import annotations

import csv
import io
import json
import re
import sqlite3
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

from common.baselines import (
    DEFAULT_DISCONNECT_CLEANUP_GRACE_SECONDS,
    BaselineValidationError,
    CleanupState,
    GoldenBaselineSpec,
    get_baseline_for_board,
)
from common.boards import SUPPORTED_BOARDS, get_board_profile_any
from common.manual_checklists import ManualChecklistError, validate_checklist_reference
from common.slot_configs import default_slot_config_for_family, get_slot_config
from common.jobs import (
    ALL_ACTIVE_JOB_STATUSES,
    ALL_INFLIGHT_JOB_STATUSES,
    ALL_JOB_STATUSES,
    ALL_TERMINAL_JOB_STATUSES,
    ALLOWED_GATEWAY_JOB_STATUSES,
    CLEANUP_ACTIVE_STATUSES,
    CLEANUP_TERMINAL_STATUSES,
    DEFAULT_DISPATCH_ACK_TIMEOUT_SECONDS,
    DEFAULT_MOCK_CLEANUP_TIMEOUT_SECONDS,
    PROGRAM_CANCELLABLE_STATUSES,
    PROGRAM_TERMINAL_STATUSES,
    CleanupJobStatus,
    JobType,
    ProgramJobStatus,
    build_idempotency_key,
    is_allowed_gateway_status,
    is_terminal_job_status,
    is_valid_job_transition,
    normalize_job_type,
)
from common.mdp_configs import get_mdp_config, list_mdp_configs
from common.security import (
    dummy_verify_password,
    generate_token,
    hash_password,
    hash_token,
    verify_password,
)

SAFE_ASCII_USERNAME_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{2,47}$")
SAFE_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
SAFE_EMAIL_RE = re.compile(r"^[^@\s]{1,64}@[^@\s]{1,190}\.[^@\s]{2,24}$")
CTRL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")

DEFAULT_STARTUP_RECONCILE_TIMEOUT_SECONDS = 30

DEFAULT_PLATFORM_SETTINGS: Dict[str, object] = {
    "min_reservation_ttl_seconds": 60,
    "max_reservation_ttl_seconds": 3600,
    "max_concurrent_reservations_per_user": 1,
    "registration_policy": "open",  # open | approval_required | disabled
    "maintenance_mode": False,
    "bitstream_retention_hours": 168.0,
    "bitstream_max_mib": 2048,
    "disconnect_cleanup_grace_seconds": DEFAULT_DISCONNECT_CLEANUP_GRACE_SECONDS,
    "dispatch_ack_timeout_seconds": DEFAULT_DISPATCH_ACK_TIMEOUT_SECONDS,
    "mock_cleanup_timeout_seconds": DEFAULT_MOCK_CLEANUP_TIMEOUT_SECONDS,
    "startup_reconcile_timeout_seconds": DEFAULT_STARTUP_RECONCILE_TIMEOUT_SECONDS,
    # Explicit Phase 1/2 progressive gate: global enforce_dirty_state stays False until
    # every reservable board completes physical validation or approved manual checklist.
    "enforce_dirty_state": False,
    "enforce_dirty_state_targets": [],
}

# Valid universal cleanup state-machine transitions (M24 Phase 1 hardening).
# Direct jumps such as QUARANTINED -> IDLE or CLEANUP_FAILED -> IDLE are forbidden.
ALLOWED_CLEANUP_TRANSITIONS: Dict[CleanupState, frozenset[CleanupState]] = {
    CleanupState.UNKNOWN_DIRTY: frozenset({
        CleanupState.RELEASE_REQUESTED,
        CleanupState.CLEANING,
        CleanupState.QUARANTINED,
    }),
    CleanupState.IDLE: frozenset({
        CleanupState.UNKNOWN_DIRTY,
        CleanupState.RELEASE_REQUESTED,
        CleanupState.CLEANING,
        CleanupState.QUARANTINED,
    }),
    CleanupState.RELEASE_REQUESTED: frozenset({
        CleanupState.CLEANING,
        CleanupState.CLEANUP_FAILED,
        CleanupState.QUARANTINED,
        CleanupState.UNKNOWN_DIRTY,
    }),
    CleanupState.CLEANING: frozenset({
        CleanupState.VERIFYING_CLEAN,
        CleanupState.CLEANUP_FAILED,
        CleanupState.QUARANTINED,
    }),
    CleanupState.VERIFYING_CLEAN: frozenset({
        CleanupState.IDLE,
        CleanupState.CLEANUP_FAILED,
        CleanupState.QUARANTINED,
    }),
    CleanupState.CLEANUP_FAILED: frozenset({
        CleanupState.QUARANTINED,
        CleanupState.RELEASE_REQUESTED,
    }),
    CleanupState.QUARANTINED: frozenset({
        CleanupState.RELEASE_REQUESTED,
    }),
}


def _csv_safe(val: object) -> str:
    s = "" if val is None else str(val)
    if s and (s[0] in ("=", "+", "-", "@", "\t", "\r") or s.lstrip()[:1] in ("=", "+", "-", "@")):
        return "'" + s
    return s


def _strip_ctrl(val: str, max_len: int) -> str:
    return CTRL_CHARS_RE.sub("", val or "").strip()[:max_len]


def _reject_nul(val: str, field_name: str) -> None:
    if "\x00" in (val or ""):
        raise ServerStoreError(400, f"invalid_{field_name}", f"{field_name} must not contain NUL bytes")


def _now_dt() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: datetime) -> str:
    return dt.isoformat()


def _parse_iso(val: Optional[str]) -> Optional[datetime]:
    return datetime.fromisoformat(val) if val else None


ALLOWED_STORED_EXTENSIONS = (".bit", ".bin")


class ServerStoreError(RuntimeError):
    """Domain error mapped to HTTP status codes by ``server/app.py``."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(message)
        self.status = status
        self.code = code
        self.message = message


DEFAULT_GATEWAY_HEARTBEAT_TIMEOUT_SECONDS = 45.0
MAX_ARTIFACTS_PER_PROJECT = 100
MAX_BYTES_PER_PROJECT = 512 * 1024 * 1024  # 512 MiB per project library
ALLOWED_HW_TEST_STATUSES = frozenset({"not_run", "requires_user_confirmation", "hardware_test_failed", "passed_user_visual_confirmation"})
ALLOWED_BOARD_OPS = frozenset({"operational", "offline", "fault"})
ALLOWED_BOARD_PROG = frozenset({"idle", "programming"})
SAFE_USB_PATH_RE = re.compile(r"^pci-[0-9a-fA-F:.]+-usb-[0-9.:-]+$")
SAFE_FTDI_SERIAL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
SAFE_BOOT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$")
MAX_CONTINUITY_CLOCK_SKEW_SECONDS = 300


def _parse_aware_utc(raw: object, max_len: int = 64) -> Optional[datetime]:
    """Parse a raw timezone-aware ISO-8601 timestamp into UTC; reject naive/malformed values."""
    if not _is_valid_raw_token(raw, max_len=max_len):
        return None
    try:
        dt = datetime.fromisoformat(str(raw))
    except ValueError:
        return None
    if dt.tzinfo is None or dt.utcoffset() is None:
        return None
    return dt.astimezone(timezone.utc)


def _is_valid_raw_boot_id(raw: object) -> bool:
    return (
        isinstance(raw, str)
        and bool(raw)
        and raw == raw.strip()
        and not CTRL_CHARS_RE.search(raw)
        and bool(SAFE_BOOT_ID_RE.match(raw))
    )


def _is_valid_raw_token(raw: object, max_len: int = 256) -> bool:
    return (
        isinstance(raw, str)
        and bool(raw)
        and len(raw) <= max_len
        and raw == raw.strip()
        and not CTRL_CHARS_RE.search(raw)
    )


def _is_valid_raw_opt(raw: object, max_len: int = 256) -> bool:
    if raw is None or raw == "":
        return True
    return _is_valid_raw_token(raw, max_len=max_len)


def _sql_in(values) -> str:
    return ", ".join(f"'{v}'" for v in sorted(values))


def _tighten_mode(path: Path, mode: int) -> None:
    """Restrict permissions on files/dirs owned by the current process user."""
    try:
        st = path.lstat()
        if st.st_uid == __import__("os").getuid() and not path.is_symlink():
            path.chmod(mode)
    except OSError:
        pass


class CentralStore:
    """Thread-safe SQLite store for authentication, reservations, gateways, hosts, and jobs."""

    def __init__(
        self,
        db_path: Path,
        bitstreams_dir: Path,
        *,
        gateway_stale_seconds: float = DEFAULT_GATEWAY_HEARTBEAT_TIMEOUT_SECONDS,
        baseline_registry: Optional[Dict[str, GoldenBaselineSpec]] = None,
    ) -> None:
        self.db_path = Path(db_path)
        self.bitstreams_dir = Path(bitstreams_dir)
        self.project_artifacts_dir = self.bitstreams_dir.parent / "project_artifacts"
        self.gateway_stale_seconds = float(gateway_stale_seconds)
        self._baseline_registry = baseline_registry
        self._pending_cleanup_jobs: List[Dict[str, object]] = []
        self._pending_program_cancels: List[Tuple[str, str]] = []
        self._is_reconciling_fn: Optional[Callable[[], bool]] = None
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self.bitstreams_dir.mkdir(parents=True, exist_ok=True)
        self.project_artifacts_dir.mkdir(parents=True, exist_ok=True)
        _tighten_mode(self.bitstreams_dir, 0o700)
        _tighten_mode(self.project_artifacts_dir, 0o700)
        self._lock = threading.RLock()
        self._unassigned_by_gw: Dict[str, List[Dict[str, object]]] = {}
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()
        _tighten_mode(self.db_path, 0o600)

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.execute("PRAGMA foreign_keys=ON;")
            self._conn.execute("PRAGMA trusted_schema=OFF;")
            self._conn.execute("PRAGMA busy_timeout=5000;")
            self._conn.execute("PRAGMA secure_delete=ON;")
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS users (
                    user_id TEXT PRIMARY KEY,
                    username TEXT NOT NULL UNIQUE,
                    password_hash TEXT NOT NULL,
                    role TEXT NOT NULL DEFAULT 'user',
                    created_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS sessions (
                    token_hash TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    revoked INTEGER NOT NULL DEFAULT 0,
                    FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE
                );
                CREATE TABLE IF NOT EXISTS hosts (
                    host_id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    hostname TEXT NOT NULL,
                    os_info TEXT,
                    toolchain_info TEXT,
                    created_at TEXT NOT NULL,
                    last_seen_at TEXT NOT NULL,
                    FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE
                );
                CREATE TABLE IF NOT EXISTS gateways (
                    gateway_id TEXT PRIMARY KEY,
                    token_hash TEXT NOT NULL,
                    name TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'offline',
                    capabilities_json TEXT,
                    last_heartbeat_at TEXT,
                    connected_at TEXT,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS boards (
                    board_id TEXT PRIMARY KEY,
                    gateway_id TEXT NOT NULL,
                    display_name TEXT,
                    fpga_part TEXT NOT NULL,
                    usb_detected INTEGER NOT NULL DEFAULT 0,
                    jtag_detected INTEGER NOT NULL DEFAULT 0,
                    hardware_detected INTEGER NOT NULL DEFAULT 0,
                    operational_status TEXT NOT NULL DEFAULT 'offline',
                    programming_state TEXT NOT NULL DEFAULT 'idle',
                    error_json TEXT,
                    last_scan_at TEXT,
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY (gateway_id) REFERENCES gateways(gateway_id) ON DELETE CASCADE
                );
                CREATE TABLE IF NOT EXISTS reservations (
                    reservation_id TEXT PRIMARY KEY,
                    board_id TEXT NOT NULL,
                    user_id TEXT NOT NULL,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    released_at TEXT,
                    FOREIGN KEY (board_id) REFERENCES boards(board_id) ON DELETE CASCADE,
                    FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE
                );
                CREATE UNIQUE INDEX IF NOT EXISTS idx_one_active_reservation_per_board
                    ON reservations(board_id) WHERE status IN ('active', 'releasing');
                CREATE TABLE IF NOT EXISTS remote_jobs (
                    job_id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    host_id TEXT,
                    gateway_id TEXT NOT NULL,
                    board_id TEXT NOT NULL,
                    reservation_id TEXT NOT NULL,
                    filename TEXT NOT NULL,
                    bitstream_path TEXT NOT NULL,
                    size_bytes INTEGER NOT NULL,
                    sha256 TEXT NOT NULL,
                    fpga_part TEXT NOT NULL,
                    status TEXT NOT NULL,
                    hardware_test_status TEXT NOT NULL DEFAULT 'not_run',
                    return_code INTEGER,
                    error_code TEXT,
                    error_message TEXT,
                    result_json TEXT,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    finished_at TEXT,
                    FOREIGN KEY (user_id) REFERENCES users(user_id),
                    FOREIGN KEY (board_id) REFERENCES boards(board_id),
                    FOREIGN KEY (gateway_id) REFERENCES gateways(gateway_id)
                );
                CREATE TABLE IF NOT EXISTS audit_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    timestamp TEXT NOT NULL,
                    actor_type TEXT NOT NULL,
                    actor_id TEXT NOT NULL,
                    action TEXT NOT NULL,
                    resource_type TEXT,
                    resource_id TEXT,
                    outcome TEXT NOT NULL,
                    details_json TEXT
                );
                CREATE TABLE IF NOT EXISTS projects (
                    project_id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    name TEXT NOT NULL,
                    board_id TEXT NOT NULL,
                    fpga_part TEXT NOT NULL,
                    description TEXT NOT NULL DEFAULT '',
                    last_bitstream_name TEXT,
                    last_bitstream_sha256 TEXT,
                    last_bitstream_size INTEGER,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE
                );
                CREATE TABLE IF NOT EXISTS ssh_sessions (
                    session_id TEXT PRIMARY KEY,
                    user_id TEXT NOT NULL,
                    board_id TEXT NOT NULL,
                    reservation_id TEXT NOT NULL,
                    gateway_id TEXT NOT NULL,
                    mode TEXT NOT NULL,
                    ssh_user TEXT NOT NULL,
                    status TEXT NOT NULL,
                    ticket_hash TEXT,
                    ticket_expires_at TEXT,
                    ticket_used INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    expires_at TEXT NOT NULL,
                    connected_at TEXT,
                    terminated_at TEXT,
                    terminated_reason TEXT,
                    FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE,
                    FOREIGN KEY (board_id) REFERENCES boards(board_id) ON DELETE CASCADE
                );
                CREATE TABLE IF NOT EXISTS job_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    job_id TEXT NOT NULL,
                    timestamp TEXT NOT NULL,
                    actor_type TEXT NOT NULL,
                    event TEXT NOT NULL,
                    message TEXT NOT NULL,
                    FOREIGN KEY (job_id) REFERENCES remote_jobs(job_id) ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_job_events_job_id ON job_events(job_id, id);
                CREATE TABLE IF NOT EXISTS project_artifacts (
                    artifact_id TEXT PRIMARY KEY,
                    project_id TEXT NOT NULL,
                    user_id TEXT NOT NULL,
                    filename TEXT NOT NULL,
                    file_type TEXT NOT NULL DEFAULT 'bitstream',
                    storage_relpath TEXT NOT NULL,
                    size_bytes INTEGER NOT NULL,
                    sha256 TEXT NOT NULL,
                    target_part TEXT,
                    status TEXT NOT NULL DEFAULT 'stored',
                    error_message TEXT,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (project_id) REFERENCES projects(project_id) ON DELETE CASCADE,
                    FOREIGN KEY (user_id) REFERENCES users(user_id) ON DELETE CASCADE
                );
                CREATE INDEX IF NOT EXISTS idx_project_artifacts_project_id ON project_artifacts(project_id, created_at DESC);
                """
            )
            # Additive, non-destructive column migrations for board identity & maintenance metadata.
            bcols = {r[1] for r in self._conn.execute("PRAGMA table_info(boards)").fetchall()}
            if "usb_identity_json" not in bcols:
                self._conn.execute("ALTER TABLE boards ADD COLUMN usb_identity_json TEXT;")
            if "detected_fpga_model" not in bcols:
                self._conn.execute("ALTER TABLE boards ADD COLUMN detected_fpga_model TEXT;")
            if "maintenance_mode" not in bcols:
                self._conn.execute("ALTER TABLE boards ADD COLUMN maintenance_mode INTEGER NOT NULL DEFAULT 0;")
            if "maintenance_note" not in bcols:
                self._conn.execute("ALTER TABLE boards ADD COLUMN maintenance_note TEXT;")
            if "configuration_profile" not in bcols:
                self._conn.execute("ALTER TABLE boards ADD COLUMN configuration_profile TEXT;")
            if "slot_meta_json" not in bcols:
                self._conn.execute("ALTER TABLE boards ADD COLUMN slot_meta_json TEXT;")
            # Additive M24 Phase 1 cleanup lifecycle columns (new/unverified boards default to unknown_dirty).
            if "cleanup_state" not in bcols:
                self._conn.execute("ALTER TABLE boards ADD COLUMN cleanup_state TEXT NOT NULL DEFAULT 'unknown_dirty';")
            if "dirty_flag" not in bcols:
                self._conn.execute("ALTER TABLE boards ADD COLUMN dirty_flag INTEGER NOT NULL DEFAULT 1;")
            if "last_cleaned_at" not in bcols:
                self._conn.execute("ALTER TABLE boards ADD COLUMN last_cleaned_at TEXT;")
            if "last_cleanup_job_id" not in bcols:
                self._conn.execute("ALTER TABLE boards ADD COLUMN last_cleanup_job_id TEXT;")
            if "cleanup_error_json" not in bcols:
                self._conn.execute("ALTER TABLE boards ADD COLUMN cleanup_error_json TEXT;")
            if "cleanup_cycle_id" not in bcols:
                self._conn.execute("ALTER TABLE boards ADD COLUMN cleanup_cycle_id TEXT;")
            # Additive M24 P2.3a startup recovery & continuity columns (Option B: recovery_blocked).
            if "recovery_blocked" not in bcols:
                self._conn.execute("ALTER TABLE boards ADD COLUMN recovery_blocked INTEGER NOT NULL DEFAULT 0;")
            if "recovery_reason" not in bcols:
                self._conn.execute("ALTER TABLE boards ADD COLUMN recovery_reason TEXT;")
            if "last_clean_boot_id" not in bcols:
                self._conn.execute("ALTER TABLE boards ADD COLUMN last_clean_boot_id TEXT;")
            if "last_clean_serial" not in bcols:
                self._conn.execute("ALTER TABLE boards ADD COLUMN last_clean_serial TEXT;")
            if "last_clean_usb_path" not in bcols:
                self._conn.execute("ALTER TABLE boards ADD COLUMN last_clean_usb_path TEXT;")
            if "reconciliation_state" not in bcols:
                self._conn.execute("ALTER TABLE boards ADD COLUMN reconciliation_state TEXT NOT NULL DEFAULT 'done';")
            # Additive M25.2 manual governance provenance columns on boards.
            if "last_clean_source" not in bcols:
                self._conn.execute("ALTER TABLE boards ADD COLUMN last_clean_source TEXT;")
            if "last_manual_verification_id" not in bcols:
                self._conn.execute("ALTER TABLE boards ADD COLUMN last_manual_verification_id TEXT;")
            # Ensure every board row has a unique non-empty cleanup_cycle_id for cycle-bound evidence.
            missing_cycles = self._conn.execute(
                "SELECT board_id FROM boards WHERE cleanup_cycle_id IS NULL OR TRIM(cleanup_cycle_id) = ''"
            ).fetchall()
            for mc_row in missing_cycles:
                self._conn.execute(
                    "UPDATE boards SET cleanup_cycle_id = ? WHERE board_id = ?",
                    (uuid.uuid4().hex, mc_row["board_id"]),
                )
            # Normalize legacy/unverified rows where cleanup_state='idle' without verified clean evidence.
            self._conn.execute(
                """
                UPDATE boards
                SET cleanup_state = 'unknown_dirty'
                WHERE cleanup_state = 'idle'
                  AND (dirty_flag = 1 OR last_cleanup_job_id IS NULL OR last_cleaned_at IS NULL)
                """
            )
            # Additive M19 administrator-managed physical slot registry (serial-first, usb_path fallback).
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS physical_slots (
                    slot_id TEXT PRIMARY KEY,
                    gateway_id TEXT NOT NULL,
                    display_name TEXT NOT NULL,
                    board_family TEXT NOT NULL,
                    configuration_profile TEXT NOT NULL,
                    ftdi_serial TEXT,
                    usb_path TEXT,
                    supported_targets_json TEXT NOT NULL,
                    capabilities_json TEXT NOT NULL,
                    supported_programming_methods_json TEXT NOT NULL,
                    enabled INTEGER NOT NULL DEFAULT 1,
                    configuration_verified INTEGER NOT NULL DEFAULT 0,
                    electronic_jumper_sense INTEGER NOT NULL DEFAULT 0,
                    programming_enabled INTEGER NOT NULL DEFAULT 0,
                    last_seen_busdev TEXT,
                    last_seen_usb_path TEXT,
                    last_seen_at TEXT,
                    notes TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL,
                    FOREIGN KEY (gateway_id) REFERENCES gateways(gateway_id) ON DELETE CASCADE
                );
                CREATE UNIQUE INDEX IF NOT EXISTS idx_physical_slots_gw_serial
                    ON physical_slots(gateway_id, LOWER(ftdi_serial))
                    WHERE ftdi_serial IS NOT NULL;
                CREATE UNIQUE INDEX IF NOT EXISTS idx_physical_slots_gw_usb_path
                    ON physical_slots(gateway_id, LOWER(usb_path))
                    WHERE usb_path IS NOT NULL;
                """
            )
            # Additive, non-destructive column migrations for user profile & lifecycle status.
            ucols = {r[1] for r in self._conn.execute("PRAGMA table_info(users)").fetchall()}
            if "full_name" not in ucols:
                self._conn.execute("ALTER TABLE users ADD COLUMN full_name TEXT NOT NULL DEFAULT '';")
            if "email" not in ucols:
                self._conn.execute("ALTER TABLE users ADD COLUMN email TEXT NOT NULL DEFAULT '';")
            if "status" not in ucols:
                self._conn.execute("ALTER TABLE users ADD COLUMN status TEXT NOT NULL DEFAULT 'active';")
            if "updated_at" not in ucols:
                self._conn.execute("ALTER TABLE users ADD COLUMN updated_at TEXT;")
            # Additive column migration for server-side bitstream retention lifecycle & project artifact links.
            jcols = {r[1] for r in self._conn.execute("PRAGMA table_info(remote_jobs)").fetchall()}
            if "bitstream_purged_at" not in jcols:
                self._conn.execute("ALTER TABLE remote_jobs ADD COLUMN bitstream_purged_at TEXT;")
            if "project_id" not in jcols:
                self._conn.execute("ALTER TABLE remote_jobs ADD COLUMN project_id TEXT;")
            if "artifact_id" not in jcols:
                self._conn.execute("ALTER TABLE remote_jobs ADD COLUMN artifact_id TEXT;")
            if "job_type" not in jcols:
                self._conn.execute("ALTER TABLE remote_jobs ADD COLUMN job_type TEXT NOT NULL DEFAULT 'program';")
            if "cleanup_baseline_id" not in jcols:
                self._conn.execute("ALTER TABLE remote_jobs ADD COLUMN cleanup_baseline_id TEXT;")
            if "cleanup_strategy" not in jcols:
                self._conn.execute("ALTER TABLE remote_jobs ADD COLUMN cleanup_strategy TEXT;")
            if "cleanup_cycle_id" not in jcols:
                self._conn.execute("ALTER TABLE remote_jobs ADD COLUMN cleanup_cycle_id TEXT;")
            # Additive M24 P2.1 durable dispatch, ACK, and idempotency columns on remote_jobs.
            if "idempotency_key" not in jcols:
                self._conn.execute("ALTER TABLE remote_jobs ADD COLUMN idempotency_key TEXT;")
            if "dispatched_at" not in jcols:
                self._conn.execute("ALTER TABLE remote_jobs ADD COLUMN dispatched_at TEXT;")
            if "acknowledged_at" not in jcols:
                self._conn.execute("ALTER TABLE remote_jobs ADD COLUMN acknowledged_at TEXT;")
            if "started_at" not in jcols:
                self._conn.execute("ALTER TABLE remote_jobs ADD COLUMN started_at TEXT;")
            if "gateway_boot_id" not in jcols:
                self._conn.execute("ALTER TABLE remote_jobs ADD COLUMN gateway_boot_id TEXT;")
            if "dispatch_attempt_count" not in jcols:
                self._conn.execute("ALTER TABLE remote_jobs ADD COLUMN dispatch_attempt_count INTEGER NOT NULL DEFAULT 0;")
            # Backfill idempotency_key for historical rows safely without inventing cleanup cycles.
            missing_idem = self._conn.execute(
                "SELECT job_id, board_id, job_type, cleanup_cycle_id FROM remote_jobs WHERE idempotency_key IS NULL OR TRIM(idempotency_key) = ''"
            ).fetchall()
            for mr in missing_idem:
                jt = str(mr["job_type"] or JobType.PROGRAM.value).strip().lower()
                bid = str(mr["board_id"] or "").strip().lower()
                jid = str(mr["job_id"] or "").strip()
                if jt == JobType.CLEANUP.value:
                    cid = str(mr["cleanup_cycle_id"] or "").strip() or jid
                    ikey = f"cleanup:{bid}:{cid}"
                else:
                    ikey = f"prog:{bid}:{jid}"
                self._conn.execute(
                    "UPDATE remote_jobs SET idempotency_key = ? WHERE job_id = ?",
                    (ikey, jid),
                )
            self._conn.execute(
                """
                CREATE UNIQUE INDEX IF NOT EXISTS idx_remote_jobs_idempotency_key
                    ON remote_jobs(idempotency_key)
                    WHERE idempotency_key IS NOT NULL
                """
            )
            # Additive M24 P2.1 gateway boot session identifier.
            gwcols = {r[1] for r in self._conn.execute("PRAGMA table_info(gateways)").fetchall()}
            if "active_boot_id" not in gwcols:
                self._conn.execute("ALTER TABLE gateways ADD COLUMN active_boot_id TEXT;")
            # Additive M24 P2.2 multi-session ownership & unexpected-disconnect columns (legacy rows stay NULL!).
            scols = {r[1] for r in self._conn.execute("PRAGMA table_info(sessions)").fetchall()}
            if "session_id" not in scols:
                self._conn.execute("ALTER TABLE sessions ADD COLUMN session_id TEXT;")
            if "last_seen_at" not in scols:
                self._conn.execute("ALTER TABLE sessions ADD COLUMN last_seen_at TEXT;")
            missing_sids = self._conn.execute(
                "SELECT token_hash, created_at FROM sessions WHERE session_id IS NULL OR TRIM(session_id) = ''"
            ).fetchall()
            for ms in missing_sids:
                self._conn.execute(
                    "UPDATE sessions SET session_id = ?, last_seen_at = COALESCE(last_seen_at, ?) WHERE token_hash = ?",
                    (uuid.uuid4().hex, ms["created_at"], ms["token_hash"]),
                )
            self._conn.execute(
                "UPDATE sessions SET last_seen_at = created_at WHERE last_seen_at IS NULL OR TRIM(last_seen_at) = ''"
            )
            self._conn.execute(
                """
                CREATE UNIQUE INDEX IF NOT EXISTS idx_sessions_session_id
                    ON sessions(session_id)
                    WHERE session_id IS NOT NULL
                """
            )
            # Additive M24 P2.2 reservation lifecycle columns (owner_session_id MUST remain NULL on legacy rows!).
            rcols = {r[1] for r in self._conn.execute("PRAGMA table_info(reservations)").fetchall()}
            if "owner_session_id" not in rcols:
                self._conn.execute("ALTER TABLE reservations ADD COLUMN owner_session_id TEXT;")
            if "pending_cleanup_after_job" not in rcols:
                self._conn.execute("ALTER TABLE reservations ADD COLUMN pending_cleanup_after_job INTEGER NOT NULL DEFAULT 0;")
            if "close_reason" not in rcols:
                self._conn.execute("ALTER TABLE reservations ADD COLUMN close_reason TEXT;")
            idx_row = self._conn.execute(
                "SELECT sql FROM sqlite_master WHERE type = 'index' AND name = 'idx_one_active_reservation_per_board'"
            ).fetchone()
            idx_sql = str(idx_row["sql"] or "") if idx_row else ""
            if "releasing" not in idx_sql.lower():
                self._conn.execute("DROP INDEX IF EXISTS idx_one_active_reservation_per_board")
                self._conn.execute(
                    """
                    CREATE UNIQUE INDEX idx_one_active_reservation_per_board
                        ON reservations(board_id) WHERE status IN ('active', 'releasing')
                    """
                )
            # At most one active cleanup job per physical board (M24 P2.2 duplicate-release guard).
            self._conn.execute(
                """
                CREATE UNIQUE INDEX IF NOT EXISTS idx_one_active_cleanup_per_board
                    ON remote_jobs(board_id)
                    WHERE job_type = 'cleanup'
                      AND status IN ('queued', 'dispatched', 'acknowledged', 'cleaning', 'verifying_clean')
                """
            )
            # Additive M25.2 manual governance tables (Workflow A & Workflow B; never touch remote_jobs).
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS manual_quarantine_resolutions (
                    resolution_id TEXT PRIMARY KEY,
                    board_id TEXT NOT NULL,
                    admin_user_id TEXT NOT NULL,
                    previous_cleanup_state TEXT NOT NULL,
                    target_cleanup_state TEXT NOT NULL
                        CHECK (target_cleanup_state IN ('manual_maintenance', 'unknown_dirty')),
                    manual_attestation_ref TEXT NOT NULL,
                    investigation_notes TEXT NOT NULL DEFAULT '',
                    cleanup_cycle_id TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    FOREIGN KEY (board_id) REFERENCES boards(board_id) ON DELETE CASCADE,
                    FOREIGN KEY (admin_user_id) REFERENCES users(user_id)
                );
                CREATE INDEX IF NOT EXISTS idx_mqr_board_created
                    ON manual_quarantine_resolutions(board_id, created_at DESC);

                CREATE TABLE IF NOT EXISTS manual_cleanup_verifications (
                    verification_id TEXT PRIMARY KEY,
                    board_id TEXT NOT NULL,
                    cleanup_cycle_id TEXT NOT NULL,
                    checklist_id TEXT NOT NULL,
                    checklist_revision INTEGER NOT NULL CHECK (checklist_revision >= 1),
                    operator_id TEXT NOT NULL,
                    operator_performed_at TEXT NOT NULL,
                    board_identity_ref TEXT NOT NULL,
                    evidence_refs_json TEXT NOT NULL,
                    evidence_sha256 TEXT NOT NULL,
                    notes TEXT NOT NULL DEFAULT '',
                    status TEXT NOT NULL
                        CHECK (status IN ('pending_approval', 'approved', 'rejected')),
                    approver_id TEXT,
                    approved_at TEXT,
                    rejection_reason TEXT,
                    created_at TEXT NOT NULL,
                    CHECK (approver_id IS NULL OR approver_id != operator_id),
                    FOREIGN KEY (board_id) REFERENCES boards(board_id) ON DELETE CASCADE,
                    FOREIGN KEY (operator_id) REFERENCES users(user_id),
                    FOREIGN KEY (approver_id) REFERENCES users(user_id)
                );
                CREATE INDEX IF NOT EXISTS idx_mcv_board_status
                    ON manual_cleanup_verifications(board_id, status, created_at DESC);
                """
            )
            # Platform settings table (seeded non-destructively).
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS platform_settings (
                    key TEXT PRIMARY KEY,
                    value_json TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    updated_by TEXT
                );
                """
            )
            now_seed = _iso(_now_dt())
            for sk, sv in DEFAULT_PLATFORM_SETTINGS.items():
                self._conn.execute(
                    "INSERT OR IGNORE INTO platform_settings (key, value_json, updated_at, updated_by) VALUES (?, ?, ?, 'system')",
                    (sk, json.dumps(sv), now_seed),
                )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def audit(
        self,
        actor_type: str,
        actor_id: str,
        action: str,
        outcome: str,
        *,
        resource_type: Optional[str] = None,
        resource_id: Optional[str] = None,
        details: Optional[Dict[str, object]] = None,
    ) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO audit_log
                    (timestamp, actor_type, actor_id, action, resource_type, resource_id, outcome, details_json)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    _iso(_now_dt()),
                    _strip_ctrl(actor_type, 32),
                    _strip_ctrl(actor_id, 64),
                    _strip_ctrl(action, 64),
                    _strip_ctrl(resource_type, 32) if resource_type else None,
                    _strip_ctrl(resource_id, 64) if resource_id else None,
                    _strip_ctrl(outcome, 32),
                    json.dumps(details) if details else None,
                ),
            )
            self._conn.commit()

    def list_audit_logs(self, limit: int = 100) -> List[Dict[str, object]]:
        lim = max(1, min(int(limit), 500))
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM audit_log ORDER BY id DESC LIMIT ?", (lim,)
            ).fetchall()
        return [
            {
                **dict(r),
                "details": json.loads(r["details_json"]) if r["details_json"] else None,
            }
            for r in rows
        ]

    # ---- Platform Settings ----
    def get_platform_settings(self) -> Dict[str, object]:
        out = dict(DEFAULT_PLATFORM_SETTINGS)
        with self._lock:
            rows = self._conn.execute("SELECT key, value_json FROM platform_settings").fetchall()
        for r in rows:
            if r["key"] in out:
                try:
                    out[r["key"]] = json.loads(r["value_json"])
                except json.JSONDecodeError:
                    pass
        return out

    def get_public_policy(self) -> Dict[str, object]:
        s = self.get_platform_settings()
        return {
            "registration_policy": s["registration_policy"],
            "min_reservation_ttl_seconds": s["min_reservation_ttl_seconds"],
            "max_reservation_ttl_seconds": s["max_reservation_ttl_seconds"],
            "max_concurrent_reservations_per_user": s["max_concurrent_reservations_per_user"],
            "maintenance_mode": bool(s["maintenance_mode"]),
        }

    def update_platform_settings(self, admin_user: Dict[str, object], patch: Dict[str, object]) -> Dict[str, object]:
        cur = self.get_platform_settings()
        allowed = set(DEFAULT_PLATFORM_SETTINGS.keys())
        unknown = [k for k in patch.keys() if k not in allowed]
        if unknown:
            raise ServerStoreError(400, "unknown_setting", f"Unknown setting(s): {', '.join(sorted(unknown))}")
        updated = dict(cur)
        for k, v in patch.items():
            if k in ("min_reservation_ttl_seconds", "max_reservation_ttl_seconds"):
                if isinstance(v, bool) or not isinstance(v, int) or v < 30 or v > 86400:
                    raise ServerStoreError(400, "invalid_setting", f"{k} must be an integer between 30 and 86400")
                updated[k] = v
            elif k == "max_concurrent_reservations_per_user":
                if isinstance(v, bool) or not isinstance(v, int) or v < 1 or v > 20:
                    raise ServerStoreError(400, "invalid_setting", f"{k} must be an integer between 1 and 20")
                updated[k] = v
            elif k == "registration_policy":
                if v not in ("open", "approval_required", "disabled"):
                    raise ServerStoreError(400, "invalid_setting", "registration_policy must be open, approval_required, or disabled")
                updated[k] = v
            elif k == "maintenance_mode":
                if not isinstance(v, bool):
                    raise ServerStoreError(400, "invalid_setting", "maintenance_mode must be a boolean")
                updated[k] = v
            elif k == "bitstream_retention_hours":
                if isinstance(v, bool) or not isinstance(v, (int, float)) or v < 0 or v > 8760:
                    raise ServerStoreError(400, "invalid_setting", "bitstream_retention_hours must be 0 to 8760")
                updated[k] = float(v)
            elif k == "bitstream_max_mib":
                if isinstance(v, bool) or not isinstance(v, int) or v < 0 or v > 102400:
                    raise ServerStoreError(400, "invalid_setting", "bitstream_max_mib must be 0 to 102400")
                updated[k] = v
            elif k == "disconnect_cleanup_grace_seconds":
                if isinstance(v, bool) or not isinstance(v, int) or v < 0 or v > 86400:
                    raise ServerStoreError(
                        400,
                        "invalid_setting",
                        "disconnect_cleanup_grace_seconds must be an integer between 0 and 86400",
                    )
                updated[k] = v
            elif k == "enforce_dirty_state":
                if not isinstance(v, bool):
                    raise ServerStoreError(400, "invalid_setting", "enforce_dirty_state must be a boolean")
                updated[k] = v
            elif k == "enforce_dirty_state_targets":
                if not isinstance(v, list) or not all(isinstance(x, str) and SAFE_ID_RE.match(x.strip()) for x in v):
                    raise ServerStoreError(
                        400,
                        "invalid_setting",
                        "enforce_dirty_state_targets must be a list of valid board IDs or families",
                    )
                updated[k] = sorted({x.strip().lower() for x in v})
            elif k == "dispatch_ack_timeout_seconds":
                if isinstance(v, bool) or not isinstance(v, int) or v < 1 or v > 300:
                    raise ServerStoreError(400, "invalid_setting", "dispatch_ack_timeout_seconds must be an integer between 1 and 300")
                updated[k] = v
            elif k == "mock_cleanup_timeout_seconds":
                if isinstance(v, bool) or not isinstance(v, int) or v < 1 or v > 600:
                    raise ServerStoreError(400, "invalid_setting", "mock_cleanup_timeout_seconds must be an integer between 1 and 600")
                updated[k] = v
            elif k == "startup_reconcile_timeout_seconds":
                if isinstance(v, bool) or not isinstance(v, int) or v < 1 or v > 300:
                    raise ServerStoreError(400, "invalid_setting", "startup_reconcile_timeout_seconds must be an integer between 1 and 300")
                updated[k] = v
        if int(updated["min_reservation_ttl_seconds"]) > int(updated["max_reservation_ttl_seconds"]):
            raise ServerStoreError(400, "invalid_setting", "min_reservation_ttl_seconds cannot exceed max_reservation_ttl_seconds")
        now = _iso(_now_dt())
        with self._lock:
            for k in patch.keys():
                self._conn.execute(
                    """
                    INSERT INTO platform_settings (key, value_json, updated_at, updated_by)
                    VALUES (?, ?, ?, ?)
                    ON CONFLICT(key) DO UPDATE SET
                        value_json = excluded.value_json,
                        updated_at = excluded.updated_at,
                        updated_by = excluded.updated_by
                    """,
                    (k, json.dumps(updated[k]), now, admin_user["user_id"]),
                )
            self._conn.commit()
        self.audit("admin", admin_user["user_id"], "settings_update", "ok", resource_type="settings", resource_id="platform", details=dict(patch))
        return updated

    # ---- Users & Sessions (Milestone 8 + Portal RBAC) ----
    @staticmethod
    def _user_public_dict(row: sqlite3.Row) -> Dict[str, object]:
        keys = set(row.keys())
        return {
            "user_id": row["user_id"],
            "username": row["username"],
            "role": row["role"],
            "full_name": row["full_name"] if "full_name" in keys else "",
            "email": row["email"] if "email" in keys else "",
            "status": (row["status"] if "status" in keys else "active") or "active",
            "created_at": row["created_at"],
            "updated_at": row["updated_at"] if "updated_at" in keys else None,
        }

    def create_user(
        self,
        username: str,
        password: str,
        *,
        role: str = "user",
        full_name: str = "",
        email: str = "",
        status: Optional[str] = None,
    ) -> Dict[str, object]:
        _reject_nul(username, "username")
        _reject_nul(full_name, "full_name")
        _reject_nul(email, "email")
        uname = (username or "").strip().lower()
        if not SAFE_ASCII_USERNAME_RE.match(uname):
            raise ServerStoreError(
                400,
                "invalid_username",
                "Username must be 3-48 ASCII alphanumeric, '_', '-', or '.' chars starting with alphanumeric",
            )
        if role not in ("user", "admin"):
            raise ServerStoreError(400, "invalid_role", "Role must be 'user' or 'admin'")
        clean_name = _strip_ctrl(full_name, 100)
        clean_email = _strip_ctrl(email, 254).lower()
        if clean_email and not SAFE_EMAIL_RE.match(clean_email):
            raise ServerStoreError(400, "invalid_email", "Invalid email address format")
        eff_status = status if status is not None else "active"
        if eff_status not in ("active", "pending", "suspended"):
            raise ServerStoreError(400, "invalid_status", "Status must be active, pending, or suspended")
        try:
            pw_hash = hash_password(password)
        except ValueError as exc:
            raise ServerStoreError(400, "weak_password", str(exc)) from exc

        uid = str(uuid.uuid4())
        now = _iso(_now_dt())
        with self._lock:
            try:
                self._conn.execute(
                    """
                    INSERT INTO users (user_id, username, password_hash, role, full_name, email, status, created_at, updated_at)
                    VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (uid, uname, pw_hash, role, clean_name, clean_email, eff_status, now, now),
                )
                self._conn.commit()
            except sqlite3.IntegrityError:
                raise ServerStoreError(409, "username_exists", f"Username '{uname}' already exists") from None
        self.audit(
            "user",
            uid,
            "user_register",
            "ok",
            resource_type="user",
            resource_id=uid,
            details={"username": uname, "role": role, "status": eff_status},
        )
        return {
            "user_id": uid,
            "username": uname,
            "role": role,
            "full_name": clean_name,
            "email": clean_email,
            "status": eff_status,
            "created_at": now,
            "updated_at": now,
        }

    def login(self, username: str, password: str, *, ttl_seconds: int = 3600) -> Dict[str, object]:
        _reject_nul(username, "username")
        uname = (username or "").strip().lower()
        if not SAFE_ASCII_USERNAME_RE.match(uname):
            self.audit("anonymous", _strip_ctrl(uname, 48) or "unknown", "login", "denied")
            raise ServerStoreError(401, "invalid_credentials", "Invalid username or password")
        with self._lock:
            row = self._conn.execute("SELECT * FROM users WHERE username = ?", (uname,)).fetchone()
        if row is None:
            # Equalize timing for non-existent usernames (mitigates username enumeration side-channel).
            dummy_verify_password(password or "")
            self.audit("anonymous", uname or "unknown", "login", "denied")
            raise ServerStoreError(401, "invalid_credentials", "Invalid username or password")
        if not verify_password(password or "", row["password_hash"]):
            self.audit("anonymous", uname or "unknown", "login", "denied")
            raise ServerStoreError(401, "invalid_credentials", "Invalid username or password")
        acct_status = (row["status"] if "status" in set(row.keys()) else "active") or "active"
        if acct_status == "pending":
            self.audit("user", row["user_id"], "login", "denied", details={"reason": "pending_approval"})
            raise ServerStoreError(403, "account_pending_approval", "Your account is pending administrator approval.")
        if acct_status == "suspended":
            self.audit("user", row["user_id"], "login", "denied", details={"reason": "suspended"})
            raise ServerStoreError(403, "account_suspended", "Your account has been suspended. Contact an administrator.")

        token = generate_token(32)
        session_id = uuid.uuid4().hex
        now_dt = _now_dt()
        now_s = _iso(now_dt)
        exp_dt = now_dt + timedelta(seconds=ttl_seconds)
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO sessions (token_hash, user_id, session_id, created_at, last_seen_at, expires_at, revoked)
                VALUES (?, ?, ?, ?, ?, ?, 0)
                """,
                (hash_token(token), row["user_id"], session_id, now_s, now_s, _iso(exp_dt)),
            )
            self._conn.commit()
        self.audit("user", row["user_id"], "login", "ok", resource_type="session")
        return {
            "token": token,
            "session_id": session_id,
            "expires_at": _iso(exp_dt),
            "user": self._user_public_dict(row),
        }

    def authenticate_session_with_id(self, token: str) -> Tuple[Dict[str, object], Optional[str]]:
        if not token:
            raise ServerStoreError(401, "missing_token", "Authorization Bearer token required")
        th = hash_token(token)
        now_dt = _now_dt()
        now_s = _iso(now_dt)
        with self._lock:
            row = self._conn.execute(
                """
                SELECT s.token_hash, s.session_id, s.last_seen_at, s.expires_at, s.revoked,
                       u.user_id, u.username, u.role, u.full_name, u.email, u.status, u.created_at, u.updated_at
                FROM sessions s JOIN users u ON u.user_id = s.user_id
                WHERE s.token_hash = ?
                """,
                (th,),
            ).fetchone()
        if row is None or row["revoked"]:
            raise ServerStoreError(401, "invalid_session", "Session token is invalid or revoked")
        exp = _parse_iso(row["expires_at"])
        if exp is None or exp <= now_dt:
            raise ServerStoreError(401, "session_expired", "Session token has expired")
        acct_status = (row["status"] or "active")
        if acct_status == "suspended":
            raise ServerStoreError(403, "account_suspended", "Account has been suspended")
        if acct_status == "pending":
            raise ServerStoreError(403, "account_pending_approval", "Account is pending approval")
        ls = _parse_iso(row["last_seen_at"])
        if ls is not None and ls.tzinfo is None:
            ls = ls.replace(tzinfo=timezone.utc)
        if ls is None or (now_dt - ls).total_seconds() >= 15.0:
            with self._lock:
                self._conn.execute(
                    "UPDATE sessions SET last_seen_at = ? WHERE token_hash = ? AND revoked = 0",
                    (now_s, th),
                )
                self._conn.commit()
        sid = str(row["session_id"]).strip() if row["session_id"] else None
        return self._user_public_dict(row), sid

    def authenticate_session(self, token: str) -> Dict[str, object]:
        user, _sid = self.authenticate_session_with_id(token)
        return user

    def touch_session(self, token: str) -> Dict[str, object]:
        """Explicitly refresh ``sessions.last_seen_at`` (used by optional heartbeat endpoint)."""
        user, _sid = self.authenticate_session_with_id(token)
        now_s = _iso(_now_dt())
        with self._lock:
            self._conn.execute(
                "UPDATE sessions SET last_seen_at = ? WHERE token_hash = ? AND revoked = 0",
                (now_s, hash_token(token)),
            )
            self._conn.commit()
        grace = int(self.get_platform_settings().get("disconnect_cleanup_grace_seconds", DEFAULT_DISCONNECT_CLEANUP_GRACE_SECONDS))
        return {"ok": True, "user_id": user["user_id"], "grace_seconds": grace}

    def update_account_profile(self, user: Dict[str, object], *, full_name: Optional[str] = None, email: Optional[str] = None) -> Dict[str, object]:
        with self._lock:
            row = self._conn.execute("SELECT * FROM users WHERE user_id = ?", (user["user_id"],)).fetchone()
            if row is None:
                raise ServerStoreError(404, "user_not_found", "Account not found")
            new_name = row["full_name"] if full_name is None else _strip_ctrl(full_name, 100)
            new_email = row["email"] if email is None else _strip_ctrl(email, 254).lower()
            if new_email and not SAFE_EMAIL_RE.match(new_email):
                raise ServerStoreError(400, "invalid_email", "Invalid email address format")
            now = _iso(_now_dt())
            self._conn.execute(
                "UPDATE users SET full_name = ?, email = ?, updated_at = ? WHERE user_id = ?",
                (new_name, new_email, now, user["user_id"]),
            )
            self._conn.commit()
            updated = self._conn.execute("SELECT * FROM users WHERE user_id = ?", (user["user_id"],)).fetchone()
        self.audit("user", user["user_id"], "account_update", "ok", resource_type="user", resource_id=user["user_id"])
        return self._user_public_dict(updated)

    def change_password(self, user: Dict[str, object], current_password: str, new_password: str, *, keep_token: str = "") -> None:
        with self._lock:
            row = self._conn.execute("SELECT user_id, password_hash FROM users WHERE user_id = ?", (user["user_id"],)).fetchone()
            if row is None:
                raise ServerStoreError(404, "user_not_found", "Account not found")
            if not verify_password(current_password or "", row["password_hash"]):
                self.audit("user", user["user_id"], "password_change", "denied", resource_type="user", resource_id=user["user_id"])
                raise ServerStoreError(401, "invalid_credentials", "Current password is incorrect")
            try:
                new_hash = hash_password(new_password)
            except ValueError as exc:
                raise ServerStoreError(400, "weak_password", str(exc)) from exc
            now = _iso(_now_dt())
            self._conn.execute(
                "UPDATE users SET password_hash = ?, updated_at = ? WHERE user_id = ?",
                (new_hash, now, user["user_id"]),
            )
            if keep_token:
                self._conn.execute(
                    "UPDATE sessions SET revoked = 1 WHERE user_id = ? AND token_hash != ?",
                    (user["user_id"], hash_token(keep_token)),
                )
            else:
                self._conn.execute("UPDATE sessions SET revoked = 1 WHERE user_id = ?", (user["user_id"],))
            self._conn.commit()
        self.audit("user", user["user_id"], "password_change", "ok", resource_type="user", resource_id=user["user_id"])

    def set_user_role_cli(self, username: str, role: str) -> Dict[str, object]:
        uname = (username or "").strip().lower()
        if role not in ("user", "admin"):
            raise ServerStoreError(400, "invalid_role", "Role must be 'user' or 'admin'")
        with self._lock:
            row = self._conn.execute("SELECT * FROM users WHERE username = ?", (uname,)).fetchone()
            if row is None:
                raise ServerStoreError(404, "user_not_found", f"User '{uname}' not found")
            if row["role"] == "admin" and role != "admin":
                cnt = self._conn.execute("SELECT COUNT(*) FROM users WHERE role = 'admin' AND status = 'active'").fetchone()[0]
                if cnt <= 1:
                    raise ServerStoreError(409, "last_admin_protected", "Cannot demote the last active administrator")
            now = _iso(_now_dt())
            self._conn.execute("UPDATE users SET role = ?, updated_at = ? WHERE user_id = ?", (role, now, row["user_id"]))
            self._conn.commit()
            updated = self._conn.execute("SELECT * FROM users WHERE user_id = ?", (row["user_id"],)).fetchone()
        self.audit("admin", "cli", "user_role_change", "ok", resource_type="user", resource_id=row["user_id"], details={"username": uname, "new_role": role})
        return self._user_public_dict(updated)

    def drain_pending_cleanup_jobs(self) -> List[Dict[str, object]]:
        """Pop newly queued cleanup jobs so ``server/app.py`` can dispatch outside ``store._lock``."""
        with self._lock:
            out = list(self._pending_cleanup_jobs)
            self._pending_cleanup_jobs.clear()
        return out

    def drain_pending_program_cancels(self) -> List[Tuple[str, str]]:
        """Pop ``(gateway_id, job_id)`` cancel notifications emitted during logout/expiry."""
        with self._lock:
            out = list(self._pending_program_cancels)
            self._pending_program_cancels.clear()
        return out

    def _effective_enforce_dirty_state(
        self,
        settings: Dict[str, object],
        board_id: str,
        *,
        profile_id: Optional[str] = None,
        family: Optional[str] = None,
    ) -> bool:
        if bool(settings.get("enforce_dirty_state", False)):
            return True
        raw_targets = settings.get("enforce_dirty_state_targets")
        if not isinstance(raw_targets, list) or not raw_targets:
            return False
        targets = {str(x).strip().lower() for x in raw_targets if isinstance(x, str)}
        for cand in (board_id, profile_id or "", family or ""):
            if cand and cand.strip().lower() in targets:
                return True
        return False

    def _resolve_baseline_for_board(self, profile_id: str, config_profile: Optional[str]) -> Optional[GoldenBaselineSpec]:
        reg = self._baseline_registry
        if reg is not None:
            for spec in reg.values():
                if spec.board_family.lower() == profile_id.lower() and (
                    (config_profile and spec.configuration_profile and spec.configuration_profile.lower() == config_profile.lower())
                    or (not config_profile and not spec.configuration_profile)
                ):
                    return spec
            return None
        try:
            return get_baseline_for_board(profile_id, config_profile)
        except BaselineValidationError:
            return None

    def _close_releasing_reservation_locked(self, board_id: str, now_s: str, *, default_status: str = "released") -> None:
        rrow = self._conn.execute(
            "SELECT reservation_id, close_reason FROM reservations WHERE board_id = ? AND status = 'releasing'",
            (board_id,),
        ).fetchone()
        if rrow is None:
            return
        cr = str(rrow["close_reason"] or default_status).strip().lower()
        final_st = cr if cr in ("released", "expired", "cancelled") else default_status
        self._conn.execute(
            """
            UPDATE reservations
            SET status = ?, released_at = ?, pending_cleanup_after_job = 0
            WHERE reservation_id = ? AND status = 'releasing'
            """,
            (final_st, now_s, rrow["reservation_id"]),
        )

    def set_reconciling_checker(self, fn: Optional[Callable[[], bool]]) -> None:
        """Attach server-level reconciliation gate predicate for startup isolation (F3)."""
        self._is_reconciling_fn = fn

    def is_startup_reconciling(self) -> bool:
        """Return True while server gate is active or any board has ``reconciliation_state='pending'``."""
        fn = self._is_reconciling_fn
        if fn is not None and bool(fn()):
            return True
        return self.count_pending_reconciliation_boards() > 0

    def _quarantine_board_locked(
        self,
        board_id: str,
        *,
        error_code: str,
        error_message: str,
        now_s: str,
        close_reservation: bool = True,
        set_reconciled_done: bool = False,
    ) -> None:
        clean_code = _strip_ctrl(error_code, 64)
        clean_msg = _strip_ctrl(error_message, 250)
        err_json = json.dumps({"code": clean_code, "message": clean_msg})
        # F2: always rotate cleanup_cycle_id on quarantine so any outstanding cleanup result is invalidated.
        new_cycle_id = uuid.uuid4().hex
        if set_reconciled_done:
            self._conn.execute(
                """
                UPDATE boards
                SET cleanup_state = ?,
                    dirty_flag = 1,
                    cleanup_cycle_id = ?,
                    maintenance_mode = 1,
                    maintenance_note = ?,
                    cleanup_error_json = ?,
                    last_cleaned_at = NULL,
                    last_cleanup_job_id = NULL,
                    last_clean_boot_id = NULL,
                    last_clean_serial = NULL,
                    last_clean_usb_path = NULL,
                    last_clean_source = NULL,
                    last_manual_verification_id = NULL,
                    reconciliation_state = 'done',
                    updated_at = ?
                WHERE board_id = ?
                """,
                (CleanupState.QUARANTINED.value, new_cycle_id, clean_msg[:200], err_json, now_s, board_id),
            )
        else:
            self._conn.execute(
                """
                UPDATE boards
                SET cleanup_state = ?,
                    dirty_flag = 1,
                    cleanup_cycle_id = ?,
                    maintenance_mode = 1,
                    maintenance_note = ?,
                    cleanup_error_json = ?,
                    last_cleaned_at = NULL,
                    last_cleanup_job_id = NULL,
                    last_clean_boot_id = NULL,
                    last_clean_serial = NULL,
                    last_clean_usb_path = NULL,
                    last_clean_source = NULL,
                    last_manual_verification_id = NULL,
                    updated_at = ?
                WHERE board_id = ?
                """,
                (CleanupState.QUARANTINED.value, new_cycle_id, clean_msg[:200], err_json, now_s, board_id),
            )
        if close_reservation:
            self._close_releasing_reservation_locked(board_id, now_s)

    def _is_spi_flash_board_locked(self, board_row: sqlite3.Row) -> bool:
        bid = str(board_row["board_id"])
        slot_row = self._conn.execute(
            "SELECT board_family, configuration_profile FROM physical_slots WHERE slot_id = ?",
            (bid,),
        ).fetchone()
        bkeys = set(board_row.keys())
        cfg_prof = (
            str(slot_row["configuration_profile"]).lower()
            if slot_row is not None and slot_row["configuration_profile"]
            else (str(board_row["configuration_profile"]).lower() if ("configuration_profile" in bkeys and board_row["configuration_profile"]) else None)
        )
        if cfg_prof == "mdp_spi_flash":
            return True
        profile = SUPPORTED_BOARDS.get(bid.lower())
        if profile is None and slot_row is not None:
            cand = SUPPORTED_BOARDS.get(str(slot_row["board_family"]).lower())
            if cand is not None and cand.enabled:
                profile = cand
        if profile is None:
            part_l = str(board_row["fpga_part"] or "").lower()
            profile = next((p for p in SUPPORTED_BOARDS.values() if p.enabled and p.fpga_part.lower() == part_l), None)
        if profile is None:
            return False
        bl = self._resolve_baseline_for_board(profile.board_id, cfg_prof)
        return bool(bl is not None and bl.cleanup_strategy.value == "flash_erase_range")

    def _mark_recovery_blocked_locked(
        self,
        board_id: str,
        *,
        reason: str,
        now_s: str,
        set_done: bool = True,
    ) -> None:
        clean_reason = _strip_ctrl(reason, 200)
        new_cycle_id = uuid.uuid4().hex
        if set_done:
            self._conn.execute(
                """
                UPDATE boards
                SET dirty_flag = 1,
                    cleanup_state = ?,
                    cleanup_cycle_id = ?,
                    recovery_blocked = 1,
                    recovery_reason = ?,
                    last_cleaned_at = NULL,
                    last_cleanup_job_id = NULL,
                    last_clean_boot_id = NULL,
                    last_clean_serial = NULL,
                    last_clean_usb_path = NULL,
                    last_clean_source = NULL,
                    last_manual_verification_id = NULL,
                    reconciliation_state = 'done',
                    updated_at = ?
                WHERE board_id = ?
                """,
                (CleanupState.UNKNOWN_DIRTY.value, new_cycle_id, clean_reason, now_s, board_id),
            )
        else:
            self._conn.execute(
                """
                UPDATE boards
                SET dirty_flag = 1,
                    cleanup_state = ?,
                    cleanup_cycle_id = ?,
                    recovery_blocked = 1,
                    recovery_reason = ?,
                    last_cleaned_at = NULL,
                    last_cleanup_job_id = NULL,
                    last_clean_boot_id = NULL,
                    last_clean_serial = NULL,
                    last_clean_usb_path = NULL,
                    last_clean_source = NULL,
                    last_manual_verification_id = NULL,
                    updated_at = ?
                WHERE board_id = ?
                """,
                (CleanupState.UNKNOWN_DIRTY.value, new_cycle_id, clean_reason, now_s, board_id),
            )

    def _can_skip_cleanup_locked(self, board_row: sqlite3.Row) -> bool:
        keys = set(board_row.keys())
        dirty = bool(board_row["dirty_flag"]) if "dirty_flag" in keys else True
        recovery_blocked = bool(board_row["recovery_blocked"]) if "recovery_blocked" in keys else False
        cstate = str(board_row["cleanup_state"] or CleanupState.UNKNOWN_DIRTY.value).strip().lower()
        lca = board_row["last_cleaned_at"] if "last_cleaned_at" in keys else None
        lcj = board_row["last_cleanup_job_id"] if "last_cleanup_job_id" in keys else None
        if dirty or recovery_blocked or cstate != CleanupState.IDLE.value or not lca or not lcj:
            return False
        lrow = self._conn.execute(
            "SELECT rowid FROM remote_jobs WHERE job_id = ?",
            (lcj,),
        ).fetchone()
        if lrow is None:
            return False
        mut = self._conn.execute(
            """
            SELECT 1 FROM remote_jobs
            WHERE board_id = ? AND job_type = 'program' AND (rowid > ? OR created_at >= ?)
            LIMIT 1
            """,
            (board_row["board_id"], lrow[0], lca),
        ).fetchone()
        return mut is None

    def _initiate_cleanup_for_reservation_locked(
        self,
        res_row: sqlite3.Row,
        *,
        close_status: str,
        trigger: str,
        actor_id: str,
        now_s: str,
        reject_active_program: bool = False,
        pending_cleanups: Optional[List[Dict[str, object]]] = None,
        pending_cancels: Optional[List[Tuple[str, str]]] = None,
    ) -> Dict[str, object]:
        """Single atomic entry point for release/logout/logout-all/expiry/disconnect/admin-cancel.

        Callers MUST pass transaction-local ``pending_cleanups`` / ``pending_cancels`` lists
        and publish them to ``self._pending_*`` only after ``self._conn.commit()`` succeeds.
        """
        bid = str(res_row["board_id"])
        rid = str(res_row["reservation_id"])
        uid = str(res_row["user_id"])
        board = self._conn.execute("SELECT * FROM boards WHERE board_id = ?", (bid,)).fetchone()
        if board is None:
            self._conn.execute(
                "UPDATE reservations SET status = ?, released_at = ?, pending_cleanup_after_job = 0 WHERE reservation_id = ?",
                (close_status, now_s, rid),
            )
            return {"cleanup_required": False, "cleanup_job": None, "idempotent": False, "waiting_for_program_job": False, "reservation_status": close_status}

        # Idempotent return if this reservation is already releasing with an active cleanup job.
        active_cln = self._conn.execute(
            """
            SELECT * FROM remote_jobs
            WHERE board_id = ? AND job_type = 'cleanup'
              AND status IN ('queued', 'dispatched', 'acknowledged', 'cleaning', 'verifying_clean')
            LIMIT 1
            """,
            (bid,),
        ).fetchone()
        if active_cln is not None:
            return {
                "cleanup_required": True,
                "cleanup_job": self._job_dict(active_cln),
                "idempotent": True,
                "waiting_for_program_job": False,
                "reservation_status": "releasing",
            }

        # S3: never create another cleanup job or close a releasing reservation on quarantined/cleanup_failed boards.
        cur_cstate = str(board["cleanup_state"] or CleanupState.UNKNOWN_DIRTY.value).strip().lower()
        if cur_cstate in (CleanupState.QUARANTINED.value, CleanupState.CLEANUP_FAILED.value):
            return {
                "cleanup_required": True,
                "cleanup_job": None,
                "idempotent": True,
                "waiting_for_program_job": False,
                "reservation_status": str(res_row["status"]),
                "quarantined": True,
            }

        # Check active programming jobs — NEVER run cleanup concurrently with programming!
        active_prog_sql = _sql_in(("queued", "dispatched", "acknowledged", "validating", "programming"))
        active_progs = self._conn.execute(
            f"""
            SELECT job_id, gateway_id, status, dispatched_at FROM remote_jobs
            WHERE board_id = ? AND job_type = 'program' AND status IN ({active_prog_sql})
            ORDER BY rowid ASC
            """,
            (bid,),
        ).fetchall()
        if active_progs:
            if reject_active_program:
                raise ServerStoreError(409, "board_busy", f"Cannot release board while job '{active_progs[0]['job_id']}' is active")
            waiting = False
            for pj in active_progs:
                pjid = str(pj["job_id"])
                pst = str(pj["status"])
                if pst == "queued" and pj["dispatched_at"] is None:
                    self._conn.execute(
                        """
                        UPDATE remote_jobs
                        SET status = 'cancelled', error_code = 'cancelled',
                            error_message = ?, finished_at = ?, updated_at = ?
                        WHERE job_id = ? AND status = 'queued' AND dispatched_at IS NULL
                        """,
                        (f"Cancelled due to {trigger}", now_s, now_s, pjid),
                    )
                else:
                    waiting = True
                    if pst in ("dispatched", "acknowledged") and pending_cancels is not None:
                        pending_cancels.append((str(pj["gateway_id"]), pjid))
            if waiting:
                self._conn.execute(
                    """
                    UPDATE reservations
                    SET status = 'releasing', pending_cleanup_after_job = 1, close_reason = ?
                    WHERE reservation_id = ?
                    """,
                    (close_status, rid),
                )
                return {
                    "cleanup_required": True,
                    "cleanup_job": None,
                    "idempotent": False,
                    "waiting_for_program_job": True,
                    "reservation_status": "releasing",
                }

        # Check progressive enforcement policy.
        settings = self.get_platform_settings()
        slot_row = self._conn.execute("SELECT board_family, configuration_profile FROM physical_slots WHERE slot_id = ?", (bid,)).fetchone()
        bkeys = set(board.keys())
        cfg_prof = (
            str(slot_row["configuration_profile"]).lower()
            if slot_row is not None and slot_row["configuration_profile"]
            else (str(board["configuration_profile"]).lower() if ("configuration_profile" in bkeys and board["configuration_profile"]) else None)
        )
        profile = SUPPORTED_BOARDS.get(bid.lower())
        if profile is None and slot_row is not None:
            cand = SUPPORTED_BOARDS.get(str(slot_row["board_family"]).lower())
            if cand is not None and cand.enabled:
                profile = cand
        if profile is None:
            part_l = str(board["fpga_part"] or "").lower()
            profile = next((p for p in SUPPORTED_BOARDS.values() if p.enabled and p.fpga_part.lower() == part_l), None)
        profile_id = profile.board_id if profile is not None else bid
        family = profile.family if profile is not None else ""
        eff_enforce = self._effective_enforce_dirty_state(settings, bid, profile_id=profile_id, family=family)

        # Already clean & verified with zero mutations since clean -> safe to release immediately.
        if self._can_skip_cleanup_locked(board):
            self._conn.execute(
                """
                UPDATE reservations
                SET status = ?, released_at = ?, pending_cleanup_after_job = 0, close_reason = ?
                WHERE reservation_id = ?
                """,
                (close_status, now_s, close_status, rid),
            )
            return {"cleanup_required": False, "cleanup_job": None, "idempotent": False, "waiting_for_program_job": False, "reservation_status": close_status}

        # When progressive enforcement is OFF for this board, preserve legacy direct release
        # (WITHOUT ever clearing dirty_flag or fabricating clean evidence!).
        if not eff_enforce:
            self._conn.execute(
                """
                UPDATE reservations
                SET status = ?, released_at = ?, pending_cleanup_after_job = 0, close_reason = ?
                WHERE reservation_id = ?
                """,
                (close_status, now_s, close_status, rid),
            )
            return {"cleanup_required": False, "cleanup_job": None, "idempotent": False, "waiting_for_program_job": False, "reservation_status": close_status}

        # Strict M24 P2.2 lifecycle: enter RELEASE_REQUESTED and create one cycle-bound cleanup job.
        new_cycle_id = uuid.uuid4().hex
        self._conn.execute(
            """
            UPDATE reservations
            SET status = 'releasing', pending_cleanup_after_job = 0, close_reason = ?
            WHERE reservation_id = ?
            """,
            (close_status, rid),
        )
        self._conn.execute(
            """
            UPDATE boards
            SET dirty_flag = 1,
                cleanup_state = ?,
                cleanup_cycle_id = ?,
                last_cleaned_at = NULL,
                last_cleanup_job_id = NULL,
                cleanup_error_json = NULL,
                updated_at = ?
            WHERE board_id = ?
            """,
            (CleanupState.RELEASE_REQUESTED.value, new_cycle_id, now_s, bid),
        )
        baseline = self._resolve_baseline_for_board(profile_id, cfg_prof)
        if baseline is None:
            self._quarantine_board_locked(
                bid,
                error_code="baseline_not_found",
                error_message=f"No cleanup baseline configured for '{bid}'",
                now_s=now_s,
                close_reservation=True,
            )
            return {"cleanup_required": True, "cleanup_job": None, "idempotent": False, "waiting_for_program_job": False, "reservation_status": close_status}

        cln_jid = f"cln-{uuid.uuid4().hex[:16]}"
        idem_key = build_idempotency_key(JobType.CLEANUP.value, bid, cleanup_cycle_id=new_cycle_id)
        gw_row = self._conn.execute(
            "SELECT status, last_heartbeat_at FROM gateways WHERE gateway_id = ?",
            (board["gateway_id"],),
        ).fetchone()
        gw_healthy, _, _ = self._gateway_heartbeat_health(
            gw_row["status"] if gw_row else "offline",
            gw_row["last_heartbeat_at"] if gw_row else None,
        )
        self._conn.execute(
            """
            INSERT INTO remote_jobs (
                job_id, user_id, host_id, gateway_id, board_id, reservation_id,
                filename, bitstream_path, size_bytes, sha256, fpga_part,
                status, job_type, cleanup_baseline_id, cleanup_strategy,
                cleanup_cycle_id, idempotency_key, created_at, updated_at
            ) VALUES (?, ?, NULL, ?, ?, ?, 'cleanup', 'n/a', 0, ?, ?, 'queued', 'cleanup', ?, ?, ?, ?, ?, ?)
            """,
            (
                cln_jid,
                uid,
                board["gateway_id"],
                bid,
                rid,
                "0" * 64,
                str(board["fpga_part"]),
                baseline.baseline_id,
                baseline.cleanup_strategy.value,
                new_cycle_id,
                idem_key,
                now_s,
                now_s,
            ),
        )
        if not gw_healthy:
            self._conn.execute(
                """
                UPDATE remote_jobs
                SET status = 'failed', error_code = 'gateway_offline',
                    error_message = 'Gateway offline when cleanup was requested',
                    finished_at = ?, updated_at = ?
                WHERE job_id = ?
                """,
                (now_s, now_s, cln_jid),
            )
            self._quarantine_board_locked(
                bid,
                error_code="gateway_offline",
                error_message="Gateway offline when cleanup was requested",
                now_s=now_s,
                close_reservation=True,
            )
            cln_row = self._conn.execute("SELECT * FROM remote_jobs WHERE job_id = ?", (cln_jid,)).fetchone()
            return {"cleanup_required": True, "cleanup_job": self._job_dict(cln_row), "idempotent": False, "waiting_for_program_job": False, "reservation_status": close_status}
        if not baseline.auto_cleanup_supported:
            self._conn.execute(
                """
                UPDATE remote_jobs
                SET status = 'not_supported', error_code = 'auto_cleanup_disabled',
                    error_message = 'Automatic cleanup adapter is disabled pending physical validation',
                    finished_at = ?, updated_at = ?
                WHERE job_id = ?
                """,
                (now_s, now_s, cln_jid),
            )
            self._quarantine_board_locked(
                bid,
                error_code="auto_cleanup_disabled",
                error_message="Automatic cleanup adapter is disabled pending physical validation",
                now_s=now_s,
                close_reservation=True,
            )
            cln_row = self._conn.execute("SELECT * FROM remote_jobs WHERE job_id = ?", (cln_jid,)).fetchone()
            return {"cleanup_required": True, "cleanup_job": self._job_dict(cln_row), "idempotent": False, "waiting_for_program_job": False, "reservation_status": close_status}
        cln_row = self._conn.execute("SELECT * FROM remote_jobs WHERE job_id = ?", (cln_jid,)).fetchone()
        cln_dict = self._job_dict(cln_row)
        if pending_cleanups is not None:
            pending_cleanups.append(cln_dict)
        return {"cleanup_required": True, "cleanup_job": cln_dict, "idempotent": False, "waiting_for_program_job": False, "reservation_status": "releasing"}

    def _publish_pending_locked(
        self,
        pending_cleanups: List[Dict[str, object]],
        pending_cancels: List[Tuple[str, str]],
    ) -> None:
        if pending_cleanups:
            self._pending_cleanup_jobs.extend(pending_cleanups)
        if pending_cancels:
            self._pending_program_cancels.extend(pending_cancels)

    def logout(self, token: str) -> Dict[str, object]:
        """Single-session explicit logout: revokes only caller's session and releases only its bound reservations."""
        th = hash_token(token)
        now_s = _iso(_now_dt())
        reconciling = self.is_startup_reconciling()
        releasing_boards: List[str] = []
        cleanup_jobs: List[Dict[str, object]] = []
        untouched_other: List[str] = []
        p_cln: List[Dict[str, object]] = []
        p_can: List[Tuple[str, str]] = []
        with self._lock:
            try:
                srow = self._conn.execute(
                    "SELECT user_id, session_id, revoked FROM sessions WHERE token_hash = ?",
                    (th,),
                ).fetchone()
                if srow is None or int(srow["revoked"] or 0) == 1:
                    return {"status": "logged_out", "releasing_boards": [], "cleanup_jobs": [], "untouched_other_session_boards": [], "reconciling_deferred": False}
                uid = str(srow["user_id"])
                sid = str(srow["session_id"]).strip() if srow["session_id"] else ""
                self._conn.execute("UPDATE sessions SET revoked = 1 WHERE token_hash = ?", (th,))
                active_res = self._conn.execute(
                    "SELECT * FROM reservations WHERE user_id = ? AND status = 'active'",
                    (uid,),
                ).fetchall()
                if reconciling:
                    # F3: revoke authentication session cleanly, but defer reservation/cleanup mutations during startup recovery.
                    untouched_other.extend(str(r["board_id"]) for r in active_res)
                else:
                    for r in active_res:
                        owner_sid = str(r["owner_session_id"]).strip() if r["owner_session_id"] else ""
                        # Legacy NULL session ownership and other active sessions MUST remain untouched!
                        if not sid or not owner_sid or owner_sid != sid:
                            untouched_other.append(str(r["board_id"]))
                            continue
                        res_out = self._initiate_cleanup_for_reservation_locked(
                            r,
                            close_status="released",
                            trigger="logout",
                            actor_id=uid,
                            now_s=now_s,
                            reject_active_program=False,
                            pending_cleanups=p_cln,
                            pending_cancels=p_can,
                        )
                        if not res_out.get("idempotent"):
                            releasing_boards.append(str(r["board_id"]))
                            if res_out.get("cleanup_job") and res_out["cleanup_job"]["status"] == "queued":
                                cleanup_jobs.append(res_out["cleanup_job"])  # type: ignore[arg-type]
                self._conn.commit()
                self._publish_pending_locked(p_cln, p_can)
            except Exception:
                self._conn.rollback()
                raise
        if releasing_boards:
            self.audit("user", uid, "logout_release", "ok", details={"releasing_boards": releasing_boards, "untouched": untouched_other})
        return {
            "status": "logged_out",
            "releasing_boards": releasing_boards,
            "cleanup_jobs": cleanup_jobs,
            "untouched_other_session_boards": untouched_other,
            "reconciling_deferred": reconciling,
        }

    def logout_all(self, user_id: str) -> Dict[str, object]:
        """Global explicit logout: revokes all user sessions and releases all reservations incl. legacy NULL rows."""
        now_s = _iso(_now_dt())
        reconciling = self.is_startup_reconciling()
        releasing_boards: List[str] = []
        cleanup_jobs: List[Dict[str, object]] = []
        p_cln: List[Dict[str, object]] = []
        p_can: List[Tuple[str, str]] = []
        with self._lock:
            try:
                cur = self._conn.execute(
                    "UPDATE sessions SET revoked = 1 WHERE user_id = ? AND revoked = 0",
                    (user_id,),
                )
                revoked_cnt = int(cur.rowcount)
                if not reconciling:
                    active_res = self._conn.execute(
                        "SELECT * FROM reservations WHERE user_id = ? AND status = 'active'",
                        (user_id,),
                    ).fetchall()
                    for r in active_res:
                        res_out = self._initiate_cleanup_for_reservation_locked(
                            r,
                            close_status="released",
                            trigger="logout_all",
                            actor_id=user_id,
                            now_s=now_s,
                            reject_active_program=False,
                            pending_cleanups=p_cln,
                            pending_cancels=p_can,
                        )
                        if not res_out.get("idempotent"):
                            releasing_boards.append(str(r["board_id"]))
                            if res_out.get("cleanup_job") and res_out["cleanup_job"]["status"] == "queued":
                                cleanup_jobs.append(res_out["cleanup_job"])  # type: ignore[arg-type]
                self._conn.commit()
                self._publish_pending_locked(p_cln, p_can)
            except Exception:
                self._conn.rollback()
                raise
        self.audit("user", user_id, "logout_all", "ok", details={"revoked_sessions": revoked_cnt, "releasing_boards": releasing_boards, "reconciling_deferred": reconciling})
        return {
            "status": "logged_out_all",
            "revoked_sessions": revoked_cnt,
            "releasing_boards": releasing_boards,
            "cleanup_jobs": cleanup_jobs,
            "reconciling_deferred": reconciling,
        }

    def cleanup_expired_sessions(self) -> int:
        now_s = _iso(_now_dt())
        with self._lock:
            cur = self._conn.execute(
                "DELETE FROM sessions WHERE revoked = 1 OR expires_at <= ?", (now_s,)
            )
            self._conn.commit()
            return int(cur.rowcount)

    # ---- Hosts (Milestone 7) ----
    def register_host(
        self,
        user_id: str,
        hostname: str,
        *,
        host_id: Optional[str] = None,
        os_info: str = "",
        toolchain_info: str = "",
    ) -> Dict[str, object]:
        if not hostname or not hostname.strip():
            raise ServerStoreError(400, "invalid_hostname", "hostname is required")
        _reject_nul(hostname, "hostname")
        _reject_nul(os_info, "os_info")
        _reject_nul(toolchain_info, "toolchain_info")
        hid = (host_id or str(uuid.uuid4())).strip()
        if not SAFE_ID_RE.match(hid):
            raise ServerStoreError(400, "invalid_host_id", "Invalid host_id format")
        now = _iso(_now_dt())
        with self._lock:
            existing = self._conn.execute("SELECT user_id FROM hosts WHERE host_id = ?", (hid,)).fetchone()
            if existing is not None and existing["user_id"] != user_id:
                raise ServerStoreError(403, "host_owned_by_other", "Host ID belongs to another user")
            self._conn.execute(
                """
                INSERT INTO hosts (host_id, user_id, hostname, os_info, toolchain_info, created_at, last_seen_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(host_id) DO UPDATE SET
                    hostname = excluded.hostname,
                    os_info = excluded.os_info,
                    toolchain_info = excluded.toolchain_info,
                    last_seen_at = excluded.last_seen_at
                """,
                (hid, user_id, hostname.strip()[:120], os_info[:200], toolchain_info[:300], now, now),
            )
            self._conn.commit()
        self.audit("user", user_id, "host_register", "ok", resource_type="host", resource_id=hid)
        return {
            "host_id": hid,
            "user_id": user_id,
            "hostname": hostname.strip()[:120],
            "os_info": os_info[:200],
            "toolchain_info": toolchain_info[:300],
            "last_seen_at": now,
            "build_location": "host_pc_only",
        }

    # ---- Gateways & Boards (Milestone 6) ----
    def provision_gateway(self, gateway_id: str, name: str, *, token: Optional[str] = None) -> Tuple[Dict[str, object], str]:
        raw_token = token or generate_token(32)
        now = _iso(_now_dt())
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO gateways (gateway_id, token_hash, name, status, updated_at)
                VALUES (?, ?, ?, 'offline', ?)
                ON CONFLICT(gateway_id) DO UPDATE SET
                    token_hash = excluded.token_hash,
                    name = excluded.name,
                    updated_at = excluded.updated_at
                """,
                (gateway_id, hash_token(raw_token), name, now),
            )
            self._conn.commit()
        return {"gateway_id": gateway_id, "name": name, "status": "offline"}, raw_token

    def authenticate_gateway(self, token: str) -> Dict[str, object]:
        if not token:
            raise ServerStoreError(401, "missing_gateway_token", "Gateway Bearer token required")
        th = hash_token(token)
        with self._lock:
            row = self._conn.execute(
                "SELECT gateway_id, name, status FROM gateways WHERE token_hash = ?", (th,)
            ).fetchone()
        if row is None:
            raise ServerStoreError(401, "invalid_gateway_token", "Invalid gateway credentials")
        return dict(row)

    def mark_gateway_online(
        self,
        gateway_id: str,
        capabilities: Optional[Dict[str, object]] = None,
        *,
        gateway_boot_id: Optional[str] = None,
    ) -> None:
        now = _iso(_now_dt())
        clean_boot: Optional[str] = None
        if gateway_boot_id is not None:
            # S6: validate raw input before any normalization (reject trailing \n/\r/\t, spaces, null/ctrl chars).
            if (
                not isinstance(gateway_boot_id, str)
                or not gateway_boot_id
                or gateway_boot_id != gateway_boot_id.strip()
                or CTRL_CHARS_RE.search(gateway_boot_id)
                or not SAFE_BOOT_ID_RE.match(gateway_boot_id)
            ):
                raise ServerStoreError(400, "invalid_gateway_boot_id", "gateway_boot_id contains invalid characters or length")
            clean_boot = gateway_boot_id
        with self._lock:
            self._conn.execute(
                """
                UPDATE gateways
                SET status = 'online', capabilities_json = COALESCE(?, capabilities_json),
                    active_boot_id = COALESCE(?, active_boot_id),
                    connected_at = ?, last_heartbeat_at = ?, updated_at = ?
                WHERE gateway_id = ?
                """,
                (json.dumps(capabilities) if capabilities else None, clean_boot, now, now, now, gateway_id),
            )
            self._conn.commit()

    def get_gateway_active_boot_id(self, gateway_id: str) -> Optional[str]:
        with self._lock:
            row = self._conn.execute(
                "SELECT active_boot_id FROM gateways WHERE gateway_id = ?",
                (gateway_id,),
            ).fetchone()
            return str(row["active_boot_id"]) if row is not None and row["active_boot_id"] else None

    def record_gateway_heartbeat(self, gateway_id: str) -> None:
        now = _iso(_now_dt())
        with self._lock:
            self._conn.execute(
                "UPDATE gateways SET status = 'online', last_heartbeat_at = ?, updated_at = ? WHERE gateway_id = ?",
                (now, now, gateway_id),
            )
            self._conn.commit()

    def _interrupt_inflight_jobs_for_gateway(
        self,
        gateway_id: str,
        *,
        error_code: str,
        error_message: str,
        now_s: str,
        pending_cleanups: Optional[List[Dict[str, object]]] = None,
        pending_cancels: Optional[List[Tuple[str, str]]] = None,
    ) -> List[Tuple[str, str]]:
        """Transition dispatched/in-flight jobs and queued cleanups for ``gateway_id`` to ``interrupted``."""
        inflight_sql = _sql_in(ALL_INFLIGHT_JOB_STATUSES)
        rows = self._conn.execute(
            f"""
            SELECT job_id, board_id, job_type FROM remote_jobs
            WHERE gateway_id = ?
              AND (status IN ({inflight_sql}) OR (job_type = 'cleanup' AND status = 'queued'))
            """,
            (gateway_id,),
        ).fetchall()
        interrupted: List[Tuple[str, str]] = []
        affected_prog_boards: List[str] = []
        for r in rows:
            jid = str(r["job_id"])
            bid = str(r["board_id"])
            jt = str(r["job_type"] or JobType.PROGRAM.value)
            self._conn.execute(
                """
                UPDATE remote_jobs
                SET status = 'interrupted', error_code = ?, error_message = ?,
                    finished_at = ?, updated_at = ?
                WHERE job_id = ?
                """,
                (error_code, error_message, now_s, now_s, jid),
            )
            if jt == JobType.PROGRAM.value:
                self._conn.execute(
                    "UPDATE boards SET programming_state = 'idle', updated_at = ? WHERE board_id = ?",
                    (now_s, bid),
                )
                if bid not in affected_prog_boards:
                    affected_prog_boards.append(bid)
            elif jt == JobType.CLEANUP.value:
                self._quarantine_board_locked(
                    bid,
                    error_code=error_code,
                    error_message=error_message,
                    now_s=now_s,
                    close_reservation=True,
                )
            interrupted.append((jid, bid))
        # H1: never leave a releasing reservation orphaned when gateway drops mid-programming.
        for bid in affected_prog_boards:
            rel_res = self._conn.execute(
                "SELECT * FROM reservations WHERE board_id = ? AND status = 'releasing' AND pending_cleanup_after_job = 1",
                (bid,),
            ).fetchone()
            if rel_res is not None:
                self._initiate_cleanup_for_reservation_locked(
                    rel_res,
                    close_status=str(rel_res["close_reason"] or "released"),
                    trigger="post_program_gateway_disconnect",
                    actor_id="gateway-disconnect",
                    now_s=now_s,
                    reject_active_program=False,
                    pending_cleanups=pending_cleanups,
                    pending_cancels=pending_cancels,
                )
        return interrupted

    def mark_gateway_offline(self, gateway_id: str) -> None:
        now = _iso(_now_dt())
        p_cln: List[Dict[str, object]] = []
        p_can: List[Tuple[str, str]] = []
        with self._lock:
            try:
                self._conn.execute(
                    "UPDATE gateways SET status = 'offline', updated_at = ? WHERE gateway_id = ?",
                    (now, gateway_id),
                )
                self._conn.execute(
                    "UPDATE boards SET operational_status = 'offline', updated_at = ? WHERE gateway_id = ?",
                    (now, gateway_id),
                )
                interrupted = self._interrupt_inflight_jobs_for_gateway(
                    gateway_id,
                    error_code="gateway_disconnected",
                    error_message="Gateway disconnected while job execution state was uncertain",
                    now_s=now,
                    pending_cleanups=p_cln,
                    pending_cancels=p_can,
                )
                self._conn.commit()
                self._publish_pending_locked(p_cln, p_can)
            except Exception:
                self._conn.rollback()
                raise
        for jid, _bid in interrupted:
            self.record_job_event(jid, "system", "interrupted", "Gateway disconnected while job was in flight; execution uncertain")
            self.audit("system", "gateway-disconnect", "job_interrupted", "error", resource_type="job", resource_id=jid, details={"gateway_id": gateway_id, "reason": "gateway_disconnected"})

    def _gateway_heartbeat_health(
        self,
        status: Optional[str],
        last_heartbeat_at: Optional[str],
        *,
        now_dt: Optional[datetime] = None,
        max_age_seconds: Optional[float] = None,
    ) -> Tuple[bool, Optional[float], Optional[str]]:
        """Evaluate whether a gateway is online with a fresh heartbeat."""
        now = now_dt or _now_dt()
        ttl = float(self.gateway_stale_seconds if max_age_seconds is None else max_age_seconds)
        hb_age: Optional[float] = None
        if last_heartbeat_at:
            try:
                hb_dt = datetime.fromisoformat(last_heartbeat_at)
                if hb_dt.tzinfo is None:
                    hb_dt = hb_dt.replace(tzinfo=timezone.utc)
                hb_age = round(max(0.0, (now - hb_dt).total_seconds()), 2)
            except ValueError:
                hb_age = None
        if status != "online":
            if hb_age is not None and hb_age > ttl:
                return False, hb_age, f"Gateway agent offline — heartbeat stale ({int(hb_age)}s > {int(ttl)}s)"
            return False, hb_age, "Gateway agent disconnected"
        if hb_age is None:
            return False, None, "Gateway heartbeat missing"
        if hb_age > ttl:
            return False, hb_age, f"Gateway heartbeat stale ({int(hb_age)}s > {int(ttl)}s)"
        return True, hb_age, None

    def expire_stale_gateways(self, max_age_seconds: Optional[float] = None) -> List[str]:
        """Mark online gateways with stale/missing heartbeats (and their boards) offline."""
        now_dt = _now_dt()
        now_s = _iso(now_dt)
        stale_ids: List[str] = []
        all_interrupted: List[Tuple[str, str]] = []
        p_cln: List[Dict[str, object]] = []
        p_can: List[Tuple[str, str]] = []
        with self._lock:
            try:
                rows = self._conn.execute(
                    "SELECT gateway_id, status, last_heartbeat_at FROM gateways WHERE status = 'online'"
                ).fetchall()
                for row in rows:
                    healthy, _, _ = self._gateway_heartbeat_health(
                        row["status"],
                        row["last_heartbeat_at"],
                        now_dt=now_dt,
                        max_age_seconds=max_age_seconds,
                    )
                    if not healthy:
                        gid = row["gateway_id"]
                        self._conn.execute(
                            "UPDATE gateways SET status = 'offline', updated_at = ? WHERE gateway_id = ?",
                            (now_s, gid),
                        )
                        self._conn.execute(
                            "UPDATE boards SET operational_status = 'offline', updated_at = ? WHERE gateway_id = ?",
                            (now_s, gid),
                        )
                        interrupted = self._interrupt_inflight_jobs_for_gateway(
                            gid,
                            error_code="gateway_heartbeat_stale",
                            error_message="Gateway heartbeat expired while job execution state was uncertain",
                            now_s=now_s,
                            pending_cleanups=p_cln,
                            pending_cancels=p_can,
                        )
                        all_interrupted.extend((jid, gid) for jid, _bid in interrupted)
                        stale_ids.append(gid)
                if stale_ids:
                    self._conn.commit()
                    self._publish_pending_locked(p_cln, p_can)
            except Exception:
                self._conn.rollback()
                raise
        for gid in stale_ids:
            self.audit("system", "expiry-sweep", "gateway_heartbeat_stale", "ok", resource_type="gateway", resource_id=gid)
        for jid, gid in all_interrupted:
            self.record_job_event(jid, "system", "interrupted", "Gateway heartbeat stale while job was in flight; execution uncertain")
            self.audit("system", "expiry-sweep", "job_interrupted", "error", resource_type="job", resource_id=jid, details={"gateway_id": gid, "reason": "gateway_heartbeat_stale"})
        return stale_ids

    def upsert_board_status(self, gateway_id: str, payload: Dict[str, object]) -> None:
        board_id = str(payload.get("board_id") or "").strip()
        fpga_part = str(payload.get("fpga_part") or "").strip()
        if not board_id or not fpga_part or not SAFE_ID_RE.match(board_id):
            return
        op_st = str(payload.get("operational_status") or "offline").strip().lower()
        if op_st not in ALLOWED_BOARD_OPS:
            op_st = "offline"
        prog_st = str(payload.get("programming_state") or "idle").strip().lower()
        if prog_st not in ALLOWED_BOARD_PROG:
            prog_st = "idle"
        now = _iso(_now_dt())
        err = payload.get("error_state")
        scan_mode_raw = payload.get("scan_mode")
        is_passive_scan = isinstance(scan_mode_raw, str) and scan_mode_raw == "passive"
        usb_ok_in = bool(payload.get("usb_detected"))
        usb_id = (payload.get("usb_identity") if isinstance(payload.get("usb_identity"), dict) else None) if usb_ok_in else None
        if is_passive_scan:
            # Never fabricate JTAG readiness or mark a board operational from passive discovery.
            jtag_ok_in = False
            hw_ok_in = False
            detected_model = None
            err_code = str(err.get("code") or "") if isinstance(err, dict) else ""
            op_st = "fault" if (isinstance(err, dict) and err_code not in ("", "ambiguous_usb_device")) else "offline"
        else:
            jtag_ok_in = bool(payload.get("jtag_detected"))
            hw_ok_in = bool(payload.get("hardware_detected"))
            detected_model = str(payload.get("detected_fpga_model") or "").strip().lower() or None
        cfg_prof = str(payload.get("configuration_profile") or "").strip().lower() or None
        slot_meta = {
            k: payload[k]
            for k in (
                "supported_targets",
                "capabilities",
                "supported_programming_methods",
                "enabled",
                "configuration_verified",
                "electronic_jumper_sense",
                "programming_enabled",
                "last_seen_busdev",
                "last_seen_usb_path",
            )
            if k in payload
        }
        if is_passive_scan:
            slot_meta["scan_mode"] = "passive"
            slot_meta["passive_usb_verified"] = bool(payload.get("passive_usb_verified") is True)
        elif scan_mode_raw == "active":
            slot_meta["scan_mode"] = "active"
            slot_meta["passive_usb_verified"] = False
        slot_meta_json = json.dumps(slot_meta) if slot_meta else None
        with self._lock:
            existing = self._conn.execute(
                "SELECT b.gateway_id, g.status AS gw_status FROM boards b LEFT JOIN gateways g ON g.gateway_id = b.gateway_id WHERE b.board_id = ?",
                (board_id,),
            ).fetchone()
            slot_owner = self._conn.execute(
                "SELECT gateway_id FROM physical_slots WHERE slot_id = ?",
                (board_id,),
            ).fetchone()
            owner_gw = (
                str(existing["gateway_id"])
                if existing is not None
                else (str(slot_owner["gateway_id"]) if slot_owner is not None else None)
            )
            if owner_gw is not None and owner_gw != gateway_id:
                # F5: never allow cross-gateway ownership takeover implicitly (even when owning gateway is offline/reconciling).
                self.audit(
                    "gateway",
                    gateway_id,
                    "board_hijack_blocked",
                    "denied",
                    resource_type="board",
                    resource_id=board_id,
                    details={
                        "owning_gateway": owner_gw,
                        "owning_gateway_status": str(existing["gw_status"]) if existing is not None and existing["gw_status"] else "offline",
                    },
                )
                return
            self._conn.execute(
                """
                INSERT INTO boards (
                    board_id, gateway_id, display_name, fpga_part,
                    usb_detected, jtag_detected, hardware_detected,
                    detected_fpga_model, operational_status, programming_state,
                    error_json, usb_identity_json, configuration_profile, slot_meta_json,
                    cleanup_cycle_id, last_scan_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(board_id) DO UPDATE SET
                    gateway_id = excluded.gateway_id,
                    display_name = excluded.display_name,
                    fpga_part = excluded.fpga_part,
                    usb_detected = excluded.usb_detected,
                    jtag_detected = excluded.jtag_detected,
                    hardware_detected = excluded.hardware_detected,
                    detected_fpga_model = excluded.detected_fpga_model,
                    operational_status = excluded.operational_status,
                    programming_state = excluded.programming_state,
                    error_json = excluded.error_json,
                    usb_identity_json = excluded.usb_identity_json,
                    configuration_profile = COALESCE(excluded.configuration_profile, boards.configuration_profile),
                    slot_meta_json = COALESCE(excluded.slot_meta_json, boards.slot_meta_json),
                    cleanup_cycle_id = COALESCE(boards.cleanup_cycle_id, excluded.cleanup_cycle_id),
                    last_scan_at = excluded.last_scan_at,
                    updated_at = excluded.updated_at
                """,
                (
                    board_id,
                    gateway_id,
                    _strip_ctrl(str(payload.get("display_name") or board_id), 100),
                    _strip_ctrl(fpga_part, 64),
                    1 if usb_ok_in else 0,
                    1 if jtag_ok_in else 0,
                    1 if hw_ok_in else 0,
                    detected_model[:64] if detected_model else None,
                    op_st,
                    prog_st,
                    json.dumps(err) if err else None,
                    json.dumps(usb_id) if usb_id else None,
                    cfg_prof,
                    slot_meta_json,
                    uuid.uuid4().hex,
                    payload.get("last_scan_at"),
                    now,
                ),
            )
            if usb_ok_in and isinstance(usb_id, dict):
                self._conn.execute(
                    """
                    UPDATE physical_slots
                    SET last_seen_busdev = COALESCE(?, last_seen_busdev),
                        last_seen_usb_path = COALESCE(?, last_seen_usb_path),
                        last_seen_at = ?,
                        updated_at = ?
                    WHERE slot_id = ? AND gateway_id = ?
                    """,
                    (
                        str(usb_id.get("busdev_num") or "") or None,
                        str(usb_id.get("usb_path") or "") or None,
                        payload.get("last_scan_at") or now,
                        now,
                        board_id,
                        gateway_id,
                    ),
                )
            self._conn.commit()

    # ---- M19 Unassigned Devices & Admin-Managed Physical Slot Registry ----
    def set_unassigned_devices(self, gateway_id: str, devices: object) -> None:
        cleaned: List[Dict[str, object]] = []
        if isinstance(devices, list):
            for d in devices[:64]:
                if not isinstance(d, dict):
                    continue
                cleaned.append({
                    "gateway_id": gateway_id,
                    "board_family": _strip_ctrl(str(d.get("board_family") or ""), 64),
                    "vendor_id": _strip_ctrl(str(d.get("vendor_id") or ""), 8),
                    "product_id": _strip_ctrl(str(d.get("product_id") or ""), 8),
                    "busdev_num": _strip_ctrl(str(d.get("busdev_num") or ""), 16) or None,
                    "usb_path": _strip_ctrl(str(d.get("usb_path") or ""), 128) or None,
                    "ftdi_serial": _strip_ctrl(str(d.get("ftdi_serial") or ""), 64) or None,
                    "vendor_string": _strip_ctrl(str(d.get("vendor_string") or ""), 64) or None,
                    "model_string": _strip_ctrl(str(d.get("model_string") or ""), 64) or None,
                    "reason": _strip_ctrl(str(d.get("reason") or "unassigned"), 64),
                })
        with self._lock:
            self._unassigned_by_gw[gateway_id] = cleaned

    def list_unassigned_devices(self, *, gateway_id: Optional[str] = None) -> List[Dict[str, object]]:
        with self._lock:
            if gateway_id:
                return [dict(d) for d in self._unassigned_by_gw.get(gateway_id, ())]
            out: List[Dict[str, object]] = []
            for gid in sorted(self._unassigned_by_gw):
                out.extend(dict(d) for d in self._unassigned_by_gw[gid])
            return out

    def _slot_row_to_dict(self, row: sqlite3.Row) -> Dict[str, object]:
        board_row = self._conn.execute(
            "SELECT usb_detected, jtag_detected, hardware_detected, operational_status, last_scan_at FROM boards WHERE board_id = ?",
            (row["slot_id"],),
        ).fetchone()
        gw_row = self._conn.execute(
            "SELECT status, last_heartbeat_at FROM gateways WHERE gateway_id = ?",
            (row["gateway_id"],),
        ).fetchone()
        gw_healthy = False
        if gw_row is not None:
            gw_healthy, _, _ = self._gateway_heartbeat_health(gw_row["status"], gw_row["last_heartbeat_at"])
        detected = bool(gw_healthy and board_row is not None and board_row["usb_detected"])
        return {
            "slot_id": row["slot_id"],
            "gateway_id": row["gateway_id"],
            "display_name": row["display_name"],
            "board_family": row["board_family"],
            "configuration_profile": row["configuration_profile"],
            "ftdi_serial": row["ftdi_serial"],
            "usb_path": row["usb_path"],
            "supported_targets": json.loads(row["supported_targets_json"]),
            "capabilities": json.loads(row["capabilities_json"]),
            "supported_programming_methods": json.loads(row["supported_programming_methods_json"]),
            "enabled": bool(row["enabled"]),
            "detected": detected,
            "configuration_verified": bool(row["configuration_verified"]),
            "electronic_jumper_sense": False,
            "programming_enabled": bool(row["programming_enabled"]),
            "last_seen_busdev": row["last_seen_busdev"],
            "last_seen_usb_path": row["last_seen_usb_path"],
            "last_seen_at": row["last_seen_at"],
            "notes": row["notes"],
            "updated_at": row["updated_at"],
        }

    def export_slots_for_gateway(self, gateway_id: str) -> List[Dict[str, object]]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM physical_slots WHERE gateway_id = ? ORDER BY slot_id ASC",
                (gateway_id,),
            ).fetchall()
            return [self._slot_row_to_dict(r) for r in rows]

    def list_physical_slots(self, *, gateway_id: Optional[str] = None) -> List[Dict[str, object]]:
        with self._lock:
            if gateway_id:
                rows = self._conn.execute(
                    "SELECT * FROM physical_slots WHERE gateway_id = ? ORDER BY slot_id ASC",
                    (gateway_id,),
                ).fetchall()
            else:
                rows = self._conn.execute("SELECT * FROM physical_slots ORDER BY slot_id ASC").fetchall()
            return [self._slot_row_to_dict(r) for r in rows]

    def get_registered_board_selectors(self, board_id: str) -> Dict[str, Optional[str]]:
        """Return authoritative registered USB selectors for ``board_id`` without expiry side effects."""
        with self._lock:
            row = self._conn.execute(
                "SELECT ftdi_serial, usb_path FROM physical_slots WHERE slot_id = ?",
                (board_id,),
            ).fetchone()
            if row is None:
                return {"ftdi_serial": None, "usb_path": None}
            ser = str(row["ftdi_serial"]).strip() if row["ftdi_serial"] else None
            up = str(row["usb_path"]).strip() if row["usb_path"] else None
            return {"ftdi_serial": ser or None, "usb_path": up or None}

    def _validate_slot_identity_fields(self, raw_serial: object, raw_usb_path: object) -> Tuple[Optional[str], Optional[str]]:
        ser = str(raw_serial).strip() if raw_serial is not None and str(raw_serial).strip() else None
        if ser is not None and not SAFE_FTDI_SERIAL_RE.match(ser):
            raise ServerStoreError(400, "invalid_serial", f"Invalid ftdi_serial '{ser}'")
        up = str(raw_usb_path).strip() if raw_usb_path is not None and str(raw_usb_path).strip() else None
        if up is not None and not SAFE_USB_PATH_RE.match(up):
            raise ServerStoreError(400, "invalid_usb_path", f"Invalid usb_path '{up}'")
        return ser, up

    def create_physical_slot(self, admin: Dict[str, object], payload: Dict[str, object]) -> Dict[str, object]:
        slot_id = str(payload.get("slot_id") or "").strip().lower()
        if not slot_id or not SAFE_ID_RE.match(slot_id):
            raise ServerStoreError(400, "invalid_slot_id", "A valid slot_id (e.g. mdp-01) is required")
        gateway_id = str(payload.get("gateway_id") or "").strip()
        if not gateway_id:
            raise ServerStoreError(400, "invalid_gateway_id", "gateway_id is required")
        raw_family = str(payload.get("board_family") or "").strip().lower()
        raw_cfg = str(payload.get("configuration_profile") or "").strip().lower()
        if raw_cfg:
            try:
                cfg = get_slot_config(raw_cfg)
            except ValueError as exc:
                raise ServerStoreError(400, "invalid_configuration_profile", str(exc)) from exc
        elif raw_family:
            cfg = default_slot_config_for_family(raw_family)
            if cfg is None:
                raise ServerStoreError(
                    400,
                    "invalid_configuration_profile",
                    f"configuration_profile is required for board_family '{raw_family}'",
                )
        else:
            raise ServerStoreError(400, "invalid_configuration_profile", "configuration_profile is required")
        board_family = raw_family or cfg.board_family
        if board_family != cfg.board_family:
            raise ServerStoreError(400, "configuration_family_mismatch", f"'{cfg.config_id}' requires board_family '{cfg.board_family}'")
        try:
            prof = get_board_profile_any(board_family)
        except ValueError as exc:
            raise ServerStoreError(400, "invalid_board_family", str(exc)) from exc
        if "enabled" in payload:
            raw_enabled = payload["enabled"]
            if not isinstance(raw_enabled, bool):
                raise ServerStoreError(400, "invalid_enabled", "'enabled' must be a JSON boolean (true or false)")
            if not prof.enabled and raw_enabled is True:
                raise ServerStoreError(
                    409,
                    "board_family_disabled",
                    f"Board family '{board_family}' is disabled pending physical hardware validation",
                )
            enabled = (1 if raw_enabled else 0) if prof.enabled else 0
        else:
            enabled = 1 if prof.enabled else 0
        ser, up = self._validate_slot_identity_fields(payload.get("ftdi_serial"), payload.get("usb_path"))
        display_name = _strip_ctrl(str(payload.get("display_name") or cfg.display_name), 100)
        prog_enabled_val = 1 if (cfg.programming_enabled and prof.enabled) else 0
        cfg_verified = 1 if payload.get("configuration_verified", False) else 0
        notes = _strip_ctrl(str(payload.get("notes") or ""), 500)
        now = _iso(_now_dt())
        fpga_part = prof.fpga_part
        with self._lock:
            gw = self._conn.execute("SELECT 1 FROM gateways WHERE gateway_id = ?", (gateway_id,)).fetchone()
            if gw is None:
                raise ServerStoreError(404, "gateway_not_found", f"Gateway '{gateway_id}' not found")
            if self._conn.execute("SELECT 1 FROM physical_slots WHERE slot_id = ?", (slot_id,)).fetchone():
                raise ServerStoreError(409, "duplicate_slot_id", f"Slot '{slot_id}' already exists")
            # S5: never allow slot creation to silently re-point an existing board's gateway ownership.
            existing_board = self._conn.execute("SELECT gateway_id FROM boards WHERE board_id = ?", (slot_id,)).fetchone()
            if existing_board is not None and str(existing_board["gateway_id"]) != gateway_id:
                raise ServerStoreError(
                    409,
                    "board_gateway_mismatch",
                    f"Board '{slot_id}' is already owned by gateway '{existing_board['gateway_id']}'; use explicit admin reassignment",
                )
            try:
                self._conn.execute(
                    """
                    INSERT INTO physical_slots (
                        slot_id, gateway_id, display_name, board_family, configuration_profile,
                        ftdi_serial, usb_path, supported_targets_json, capabilities_json,
                        supported_programming_methods_json, enabled, configuration_verified,
                        electronic_jumper_sense, programming_enabled, notes, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?)
                    """,
                    (
                        slot_id,
                        gateway_id,
                        display_name,
                        board_family,
                        cfg.config_id,
                        ser,
                        up,
                        json.dumps(list(cfg.supported_targets)),
                        json.dumps(list(cfg.capabilities)),
                        json.dumps(list(cfg.supported_programming_methods)),
                        enabled,
                        cfg_verified,
                        prog_enabled_val,
                        notes,
                        now,
                    ),
                )
            except sqlite3.IntegrityError as exc:
                msg = str(exc).lower()
                if "serial" in msg:
                    raise ServerStoreError(409, "duplicate_serial", f"FTDI serial '{ser}' is already assigned to another slot") from exc
                if "usb_path" in msg:
                    raise ServerStoreError(409, "duplicate_usb_path", f"USB path '{up}' is already assigned to another slot") from exc
                raise ServerStoreError(409, "slot_conflict", str(exc)) from exc
            self._conn.execute(
                """
                INSERT INTO boards (
                    board_id, gateway_id, display_name, fpga_part,
                    operational_status, programming_state, configuration_profile,
                    cleanup_cycle_id, updated_at
                ) VALUES (?, ?, ?, ?, 'offline', 'idle', ?, ?, ?)
                ON CONFLICT(board_id) DO UPDATE SET
                    gateway_id = excluded.gateway_id,
                    display_name = excluded.display_name,
                    fpga_part = excluded.fpga_part,
                    configuration_profile = excluded.configuration_profile,
                    cleanup_cycle_id = COALESCE(boards.cleanup_cycle_id, excluded.cleanup_cycle_id),
                    updated_at = excluded.updated_at
                """,
                (slot_id, gateway_id, display_name, fpga_part, cfg.config_id, uuid.uuid4().hex, now),
            )
            self._conn.commit()
            row = self._conn.execute("SELECT * FROM physical_slots WHERE slot_id = ?", (slot_id,)).fetchone()
            out = self._slot_row_to_dict(row)
        self.audit("admin", admin["user_id"], "slot_create", "ok", resource_type="slot", resource_id=slot_id, details={"configuration_profile": cfg.config_id, "ftdi_serial": ser, "usb_path": up})
        return out

    def update_physical_slot(self, admin: Dict[str, object], slot_id: str, payload: Dict[str, object]) -> Dict[str, object]:
        sid = (slot_id or "").strip().lower()
        now = _iso(_now_dt())
        with self._lock:
            row = self._conn.execute("SELECT * FROM physical_slots WHERE slot_id = ?", (sid,)).fetchone()
            if row is None:
                raise ServerStoreError(404, "slot_not_found", f"Slot '{sid}' not found")
            cfg_id = str(payload.get("configuration_profile") if "configuration_profile" in payload else row["configuration_profile"]).strip().lower()
            try:
                cfg = get_slot_config(cfg_id)
            except ValueError as exc:
                raise ServerStoreError(400, "invalid_configuration_profile", str(exc)) from exc
            if cfg.board_family != row["board_family"]:
                raise ServerStoreError(400, "configuration_family_mismatch", f"'{cfg_id}' does not match '{row['board_family']}'")
            prof = SUPPORTED_BOARDS.get(str(row["board_family"]).lower())
            prof_enabled = bool(prof.enabled) if prof is not None else False
            if "enabled" in payload:
                raw_enabled = payload["enabled"]
                if not isinstance(raw_enabled, bool):
                    raise ServerStoreError(400, "invalid_enabled", "'enabled' must be a JSON boolean (true or false)")
                if not prof_enabled and raw_enabled is True:
                    raise ServerStoreError(
                        409,
                        "board_family_disabled",
                        f"Board family '{row['board_family']}' is disabled pending physical hardware validation",
                    )
                enabled = (1 if raw_enabled else 0) if prof_enabled else 0
            else:
                enabled = int(row["enabled"]) if prof_enabled else 0
            raw_ser = payload["ftdi_serial"] if "ftdi_serial" in payload else row["ftdi_serial"]
            raw_up = payload["usb_path"] if "usb_path" in payload else row["usb_path"]
            ser, up = self._validate_slot_identity_fields(raw_ser, raw_up)
            display_name = _strip_ctrl(str(payload.get("display_name") if "display_name" in payload else row["display_name"]), 100)
            prog_enabled_val = 1 if (cfg.programming_enabled and prof_enabled) else 0
            cfg_verified = (1 if payload["configuration_verified"] else 0) if "configuration_verified" in payload else int(row["configuration_verified"])
            notes = _strip_ctrl(str(payload.get("notes") if "notes" in payload else row["notes"]), 500)
            identity_or_cfg_changed = (
                cfg.config_id != str(row["configuration_profile"]).lower()
                or (ser or None) != (row["ftdi_serial"] or None)
                or (up or None) != (row["usb_path"] or None)
            )
            disabling = bool(row["enabled"]) and not bool(enabled)
            if identity_or_cfg_changed or disabling:
                active_sql = _sql_in(ALL_ACTIVE_JOB_STATUSES)
                if self._conn.execute(
                    f"SELECT 1 FROM remote_jobs WHERE board_id = ? AND status IN ({active_sql})",
                    (sid,),
                ).fetchone():
                    raise ServerStoreError(409, "board_busy", f"Cannot modify slot '{sid}' while a programming job is active")
            if identity_or_cfg_changed:
                if self._conn.execute(
                    "SELECT 1 FROM reservations WHERE board_id = ? AND status = 'active'",
                    (sid,),
                ).fetchone():
                    raise ServerStoreError(409, "board_reserved", f"Release reservation on '{sid}' before changing configuration or USB identity")
            try:
                self._conn.execute(
                    """
                    UPDATE physical_slots
                    SET display_name = ?,
                        configuration_profile = ?,
                        ftdi_serial = ?,
                        usb_path = ?,
                        supported_targets_json = ?,
                        capabilities_json = ?,
                        supported_programming_methods_json = ?,
                        enabled = ?,
                        configuration_verified = ?,
                        electronic_jumper_sense = 0,
                        programming_enabled = ?,
                        notes = ?,
                        updated_at = ?
                    WHERE slot_id = ?
                    """,
                    (
                        display_name,
                        cfg.config_id,
                        ser,
                        up,
                        json.dumps(list(cfg.supported_targets)),
                        json.dumps(list(cfg.capabilities)),
                        json.dumps(list(cfg.supported_programming_methods)),
                        enabled,
                        cfg_verified,
                        prog_enabled_val,
                        notes,
                        now,
                        sid,
                    ),
                )
            except sqlite3.IntegrityError as exc:
                msg = str(exc).lower()
                if "serial" in msg:
                    raise ServerStoreError(409, "duplicate_serial", f"FTDI serial '{ser}' is already assigned to another slot") from exc
                if "usb_path" in msg:
                    raise ServerStoreError(409, "duplicate_usb_path", f"USB path '{up}' is already assigned to another slot") from exc
                raise ServerStoreError(409, "slot_conflict", str(exc)) from exc
            if identity_or_cfg_changed:
                self._conn.execute(
                    """
                    UPDATE boards
                    SET display_name = ?,
                        configuration_profile = ?,
                        dirty_flag = 1,
                        cleanup_state = CASE
                            WHEN cleanup_state IN ('quarantined', 'cleanup_failed') THEN cleanup_state
                            ELSE 'unknown_dirty'
                        END,
                        cleanup_cycle_id = ?,
                        last_cleaned_at = NULL,
                        last_cleanup_job_id = NULL,
                        last_clean_boot_id = NULL,
                        last_clean_serial = NULL,
                        last_clean_usb_path = NULL,
                        last_clean_source = NULL,
                        last_manual_verification_id = NULL,
                        updated_at = ?
                    WHERE board_id = ?
                    """,
                    (display_name, cfg.config_id, uuid.uuid4().hex, now, sid),
                )
            else:
                self._conn.execute(
                    "UPDATE boards SET display_name = ?, configuration_profile = ?, updated_at = ? WHERE board_id = ?",
                    (display_name, cfg.config_id, now, sid),
                )
            self._conn.commit()
            updated = self._conn.execute("SELECT * FROM physical_slots WHERE slot_id = ?", (sid,)).fetchone()
            out = self._slot_row_to_dict(updated)
        self.audit("admin", admin["user_id"], "slot_update", "ok", resource_type="slot", resource_id=sid, details={"configuration_profile": cfg.config_id, "ftdi_serial": ser, "usb_path": up, "enabled": bool(enabled), "configuration_verified": bool(cfg_verified)})
        return out

    def delete_physical_slot(self, admin: Dict[str, object], slot_id: str) -> str:
        sid = (slot_id or "").strip().lower()
        with self._lock:
            row = self._conn.execute("SELECT gateway_id FROM physical_slots WHERE slot_id = ?", (sid,)).fetchone()
            if row is None:
                raise ServerStoreError(404, "slot_not_found", f"Slot '{sid}' not found")
            gw_id = str(row["gateway_id"])
            if self._conn.execute("SELECT 1 FROM reservations WHERE board_id = ? AND status = 'active'", (sid,)).fetchone():
                raise ServerStoreError(409, "board_reserved", f"Release reservation on '{sid}' before deleting slot")
            active_sql = _sql_in(ALL_ACTIVE_JOB_STATUSES)
            if self._conn.execute(
                f"SELECT 1 FROM remote_jobs WHERE board_id = ? AND status IN ({active_sql})",
                (sid,),
            ).fetchone():
                raise ServerStoreError(409, "board_busy", f"Cannot delete slot '{sid}' while a job is active")
            self._conn.execute("DELETE FROM physical_slots WHERE slot_id = ?", (sid,))
            self._conn.execute("DELETE FROM boards WHERE board_id = ?", (sid,))
            self._conn.commit()
        self.audit("admin", admin["user_id"], "slot_delete", "ok", resource_type="slot", resource_id=sid)
        return gw_id

    def list_gateways(self, *, connected_ids: Optional[set] = None) -> List[Dict[str, object]]:
        """List registered gateways with safe health metadata (never returns token hashes)."""
        if not self.is_startup_reconciling():
            self.expire_stale_gateways()
        now_dt = _now_dt()
        conn_set = connected_ids or set()
        with self._lock:
            gw_rows = self._conn.execute(
                """
                SELECT gateway_id, name, status, capabilities_json,
                       last_heartbeat_at, connected_at, updated_at
                FROM gateways
                ORDER BY gateway_id ASC
                """
            ).fetchall()
            board_rows = self._conn.execute(
                "SELECT gateway_id, board_id FROM boards ORDER BY board_id ASC"
            ).fetchall()
        boards_by_gw: Dict[str, List[str]] = {}
        for br in board_rows:
            boards_by_gw.setdefault(br["gateway_id"], []).append(br["board_id"])
        out: List[Dict[str, object]] = []
        for gr in gw_rows:
            healthy, hb_age, _ = self._gateway_heartbeat_health(
                gr["status"], gr["last_heartbeat_at"], now_dt=now_dt
            )
            caps = json.loads(gr["capabilities_json"]) if gr["capabilities_json"] else {}
            b_ids = boards_by_gw.get(gr["gateway_id"], [])
            out.append({
                "gateway_id": gr["gateway_id"],
                "name": gr["name"],
                "status": gr["status"],
                "healthy": healthy,
                "stale_seconds": self.gateway_stale_seconds,
                "connected": gr["gateway_id"] in conn_set,
                "capabilities": caps,
                "last_heartbeat_at": gr["last_heartbeat_at"],
                "heartbeat_age_seconds": hb_age,
                "connected_at": gr["connected_at"],
                "updated_at": gr["updated_at"],
                "board_count": len(b_ids),
                "board_ids": b_ids,
            })
        return out

    def admin_reassign_board_gateway(
        self,
        admin_user: Dict[str, object],
        board_id: str,
        new_gateway_id: str,
        *,
        reason: str = "",
    ) -> Dict[str, object]:
        """Explicit authorized board-to-gateway ownership reassignment (F5)."""
        if str(admin_user.get("role") or "") != "admin":
            raise ServerStoreError(403, "admin_required", "Admin privileges required to reassign board ownership")
        if self.is_startup_reconciling():
            raise ServerStoreError(503, "startup_reconciling", "Server is completing startup reconciliation. Please retry shortly.")
        bid = (board_id or "").strip()
        target_gw = (new_gateway_id or "").strip()
        now_s = _iso(_now_dt())
        with self._lock:
            try:
                board = self._conn.execute("SELECT board_id, gateway_id, cleanup_state FROM boards WHERE board_id = ?", (bid,)).fetchone()
                if board is None:
                    raise ServerStoreError(404, "board_not_found", f"Board '{bid}' not found")
                gw = self._conn.execute("SELECT gateway_id FROM gateways WHERE gateway_id = ?", (target_gw,)).fetchone()
                if gw is None:
                    raise ServerStoreError(404, "gateway_not_found", f"Gateway '{target_gw}' not found")
                if self._conn.execute(
                    "SELECT 1 FROM reservations WHERE board_id = ? AND status IN ('active', 'releasing')",
                    (bid,),
                ).fetchone():
                    raise ServerStoreError(409, "board_reserved", f"Release reservation on '{bid}' before reassigning gateway")
                active_sql = _sql_in(ALL_ACTIVE_JOB_STATUSES)
                if self._conn.execute(
                    f"SELECT 1 FROM remote_jobs WHERE board_id = ? AND status IN ({active_sql})",
                    (bid,),
                ).fetchone():
                    raise ServerStoreError(409, "board_busy", f"Cannot reassign '{bid}' while a job is active")
                old_gw = str(board["gateway_id"])
                b_cstate = str(board["cleanup_state"] or CleanupState.UNKNOWN_DIRTY.value).strip().lower()
                self._conn.execute(
                    "UPDATE boards SET gateway_id = ?, operational_status = 'offline', updated_at = ? WHERE board_id = ?",
                    (target_gw, now_s, bid),
                )
                self._conn.execute(
                    "UPDATE physical_slots SET gateway_id = ?, updated_at = ? WHERE slot_id = ?",
                    (target_gw, now_s, bid),
                )
                if b_cstate in (CleanupState.QUARANTINED.value, CleanupState.CLEANUP_FAILED.value):
                    # S2: preserve quarantined/cleanup_failed status, maintenance, and recovery_blocked while rotating cycle.
                    self._conn.execute(
                        """
                        UPDATE boards
                        SET dirty_flag = 1,
                            cleanup_cycle_id = ?,
                            recovery_blocked = 1,
                            recovery_reason = ?,
                            last_cleaned_at = NULL,
                            last_cleanup_job_id = NULL,
                            last_clean_boot_id = NULL,
                            last_clean_serial = NULL,
                            last_clean_usb_path = NULL,
                            reconciliation_state = 'done',
                            updated_at = ?
                        WHERE board_id = ?
                        """,
                        (uuid.uuid4().hex, "Board reassigned to a different gateway; quarantine preserved", now_s, bid),
                    )
                else:
                    self._mark_recovery_blocked_locked(
                        bid,
                        reason="Board reassigned to a different gateway; verified cleanup required",
                        now_s=now_s,
                        set_done=True,
                    )
                self._conn.commit()
            except ServerStoreError:
                self._conn.rollback()
                raise
            except Exception:
                self._conn.rollback()
                raise
        self.audit(
            "admin",
            str(admin_user["user_id"]),
            "board_gateway_reassigned",
            "ok",
            resource_type="board",
            resource_id=bid,
            details={"old_gateway_id": old_gw, "new_gateway_id": target_gw, "reason": _strip_ctrl(reason, 200)},
        )
        return self.get_board(bid)

    def revoke_gateway(self, gateway_id: str) -> None:
        """Immediately revoke a gateway token (sets unmatchable token_hash & marks offline)."""
        now = _iso(_now_dt())
        with self._lock:
            row = self._conn.execute("SELECT gateway_id FROM gateways WHERE gateway_id = ?", (gateway_id,)).fetchone()
            if row is None:
                raise ServerStoreError(404, "gateway_not_found", f"Gateway '{gateway_id}' not found")
            revoked_marker = f"revoked${uuid.uuid4().hex}"
            self._conn.execute(
                "UPDATE gateways SET token_hash = ?, status = 'offline', updated_at = ? WHERE gateway_id = ?",
                (revoked_marker, now, gateway_id),
            )
            self._conn.execute(
                "UPDATE boards SET operational_status = 'offline', updated_at = ? WHERE gateway_id = ?",
                (now, gateway_id),
            )
            self._conn.commit()
        self.audit("admin", "cli", "gateway_revoke", "ok", resource_type="gateway", resource_id=gateway_id)

    def _safe_unlink_in_dir(self, base_dir: Path, raw_path: str) -> bool:
        """Unlink a regular .bit/.bin file strictly contained inside ``base_dir``."""
        root_res = base_dir.resolve()
        p = Path(raw_path)
        try:
            if p.is_symlink():
                return False
            resolved = p.resolve(strict=False)
            resolved.relative_to(root_res)
        except (OSError, ValueError):
            return False
        if not resolved.exists():
            return False
        if not resolved.is_file() or resolved.suffix.lower() not in ALLOWED_STORED_EXTENSIONS:
            return False
        try:
            resolved.unlink()
            return True
        except OSError:
            return False

    def _safe_unlink_bitstream(self, raw_path: str) -> bool:
        """Unlink a regular .bit file strictly contained inside ``self.bitstreams_dir`` (never projects/)."""
        if not self._safe_unlink_in_dir(self.bitstreams_dir, raw_path):
            return False
        return True

    def cleanup_expired_bitstreams(
        self,
        *,
        retention_hours: float = 168.0,
        max_bytes: int = 2 * 1024 ** 3,
        temp_max_age_seconds: float = 3600.0,
    ) -> Dict[str, int]:
        """Prune orphan .uploading.bit temps and terminal .bit artifacts (never active jobs/DB rows)."""
        now_dt = _now_dt()
        now_s = _iso(now_dt)
        stats = {"temp_purged": 0, "ttl_purged": 0, "quota_purged": 0}
        root_res = self.bitstreams_dir.resolve()

        # 1. Orphaned upload temp files (*.uploading.bit / *.uploading.bin) in staging & artifact dirs.
        if temp_max_age_seconds > 0:
            for d in (self.bitstreams_dir, self.project_artifacts_dir):
                if not d.is_dir():
                    continue
                d_res = d.resolve()
                entries = list(d.glob("*.uploading.bit")) + list(d.glob("*.uploading.bin"))
                for entry in entries:
                    try:
                        if entry.is_symlink() or not entry.is_file():
                            continue
                        entry.resolve().relative_to(d_res)
                        age = now_dt.timestamp() - entry.stat().st_mtime
                        if age >= temp_max_age_seconds:
                            entry.unlink()
                            stats["temp_purged"] += 1
                    except (OSError, ValueError):
                        continue

        # 2. TTL purge for terminal jobs only
        if retention_hours > 0:
            cutoff_s = _iso(now_dt - timedelta(hours=retention_hours))
            with self._lock:
                rows = self._conn.execute(
                    """
                    SELECT job_id, bitstream_path FROM remote_jobs
                    WHERE job_type = 'program'
                      AND status IN ('programmed', 'failed', 'cancelled', 'interrupted')
                      AND bitstream_purged_at IS NULL
                      AND finished_at IS NOT NULL
                      AND finished_at <= ?
                    """,
                    (cutoff_s,),
                ).fetchall()
            purged_ids: List[str] = []
            for r in rows:
                bpath = str(r["bitstream_path"] or "")
                existed = Path(bpath).exists() if bpath else False
                removed = self._safe_unlink_bitstream(bpath) if bpath else False
                if removed or not existed:
                    purged_ids.append(r["job_id"])
                    if removed:
                        stats["ttl_purged"] += 1
            if purged_ids:
                with self._lock:
                    for jid in purged_ids:
                        self._conn.execute(
                            "UPDATE remote_jobs SET bitstream_purged_at = ? WHERE job_id = ? AND bitstream_purged_at IS NULL",
                            (now_s, jid),
                        )
                    self._conn.commit()

        # 3. Disk quota LRU purge (oldest terminal jobs first; active jobs untouched)
        if max_bytes > 0:
            with self._lock:
                rows = self._conn.execute(
                    """
                    SELECT job_id, bitstream_path, size_bytes FROM remote_jobs
                    WHERE job_type = 'program'
                      AND status IN ('programmed', 'failed', 'cancelled', 'interrupted')
                      AND bitstream_purged_at IS NULL
                    ORDER BY COALESCE(finished_at, updated_at) ASC, rowid ASC
                    """
                ).fetchall()
            total_term = 0
            sized_rows: List[Tuple[str, str, int]] = []
            for r in rows:
                bpath = str(r["bitstream_path"] or "")
                try:
                    sz = Path(bpath).stat().st_size if (bpath and Path(bpath).is_file() and not Path(bpath).is_symlink()) else 0
                except OSError:
                    sz = 0
                total_term += sz
                sized_rows.append((r["job_id"], bpath, sz))
            quota_ids: List[str] = []
            for jid, bpath, sz in sized_rows:
                if total_term <= max_bytes:
                    break
                if bpath and self._safe_unlink_bitstream(bpath):
                    total_term = max(0, total_term - sz)
                    quota_ids.append(jid)
                    stats["quota_purged"] += 1
                elif not bpath or not Path(bpath).exists():
                    quota_ids.append(jid)
            if quota_ids:
                with self._lock:
                    for jid in quota_ids:
                        self._conn.execute(
                            "UPDATE remote_jobs SET bitstream_purged_at = ? WHERE job_id = ? AND bitstream_purged_at IS NULL",
                            (now_s, jid),
                        )
                    self._conn.commit()

        if any(stats.values()):
            self.audit("system", "retention-sweep", "bitstream_purged", "ok", resource_type="storage", details=stats)
        return stats

    def bitstream_storage_stats(self) -> Dict[str, int]:
        """Return non-sensitive disk usage statistics for server bitstream storage."""
        active_files = 0
        terminal_files = 0
        temp_files = 0
        total_bytes = 0
        with self._lock:
            rows = self._conn.execute(
                "SELECT status, bitstream_path, bitstream_purged_at FROM remote_jobs WHERE bitstream_purged_at IS NULL"
            ).fetchall()
        for r in rows:
            p = Path(str(r["bitstream_path"] or ""))
            if not p.is_file() or p.is_symlink():
                continue
            try:
                total_bytes += p.stat().st_size
            except OSError:
                continue
            if r["status"] in ALL_ACTIVE_JOB_STATUSES:
                active_files += 1
            else:
                terminal_files += 1
        if self.bitstreams_dir.is_dir():
            for tmp in list(self.bitstreams_dir.glob("*.uploading.bit")) + list(self.bitstreams_dir.glob("*.uploading.bin")):
                if tmp.is_file() and not tmp.is_symlink():
                    temp_files += 1
                    try:
                        total_bytes += tmp.stat().st_size
                    except OSError:
                        pass
        project_artifact_files = 0
        project_artifact_bytes = 0
        with self._lock:
            a_rows = self._conn.execute(
                "SELECT storage_relpath FROM project_artifacts WHERE status = 'stored'"
            ).fetchall()
        for ar in a_rows:
            try:
                ap = self.resolve_artifact_path(str(ar["storage_relpath"]))
                if ap.is_file() and not ap.is_symlink():
                    sz = ap.stat().st_size
                    project_artifact_files += 1
                    project_artifact_bytes += sz
                    total_bytes += sz
            except (OSError, ServerStoreError):
                continue
        if self.project_artifacts_dir.is_dir():
            for tmp in list(self.project_artifacts_dir.glob("*.uploading.bit")) + list(self.project_artifacts_dir.glob("*.uploading.bin")):
                if tmp.is_file() and not tmp.is_symlink():
                    temp_files += 1
                    try:
                        total_bytes += tmp.stat().st_size
                    except OSError:
                        pass
        return {
            "active_files": active_files,
            "terminal_files": terminal_files,
            "temp_files": temp_files,
            "project_artifact_files": project_artifact_files,
            "project_artifact_bytes": project_artifact_bytes,
            "total_bytes": total_bytes,
        }

    # ---- Reservations (Milestone 8) ----
    def expire_reservations(self, *, now_dt: Optional[datetime] = None) -> List[str]:
        now = now_dt or _now_dt()
        now_s = _iso(now)
        expired_ids: List[str] = []
        expired_boards: List[str] = []
        p_cln: List[Dict[str, object]] = []
        p_can: List[Tuple[str, str]] = []
        with self._lock:
            try:
                rows = self._conn.execute(
                    "SELECT * FROM reservations WHERE status = 'active' AND expires_at <= ?",
                    (now_s,),
                ).fetchall()
                for r in rows:
                    self._initiate_cleanup_for_reservation_locked(
                        r,
                        close_status="expired",
                        trigger="reservation_expiry",
                        actor_id="expiry-sweep",
                        now_s=now_s,
                        reject_active_program=False,
                        pending_cleanups=p_cln,
                        pending_cancels=p_can,
                    )
                    expired_ids.append(str(r["reservation_id"]))
                    expired_boards.append(str(r["board_id"]))
                if rows:
                    self._conn.commit()
                    self._publish_pending_locked(p_cln, p_can)
            except Exception:
                self._conn.rollback()
                raise
        for bid in expired_boards:
            self.audit("system", "expiry-sweep", "reservation_expired", "ok", resource_type="board", resource_id=bid)
        return expired_ids

    def expire_disconnected_reservations(self, *, now_dt: Optional[datetime] = None) -> List[str]:
        """Trigger cleanup for abandoned session-bound reservations past ``disconnect_cleanup_grace_seconds``.

        Legacy ``owner_session_id IS NULL`` reservations are strictly skipped (zero attribution).
        """
        now = now_dt or _now_dt()
        now_s = _iso(now)
        grace = int(self.get_platform_settings().get("disconnect_cleanup_grace_seconds", DEFAULT_DISCONNECT_CLEANUP_GRACE_SECONDS))
        cutoff = now - timedelta(seconds=grace)
        triggered: List[str] = []
        p_cln: List[Dict[str, object]] = []
        p_can: List[Tuple[str, str]] = []
        with self._lock:
            try:
                rows = self._conn.execute(
                    """
                    SELECT r.*, s.revoked AS s_revoked, s.last_seen_at AS s_last_seen
                    FROM reservations r
                    LEFT JOIN sessions s ON s.session_id = r.owner_session_id
                    WHERE r.status = 'active'
                      AND r.owner_session_id IS NOT NULL
                      AND TRIM(r.owner_session_id) != ''
                    """
                ).fetchall()
                for r in rows:
                    revoked = bool(r["s_revoked"]) if r["s_revoked"] is not None else True
                    ls = _parse_iso(r["s_last_seen"]) if r["s_last_seen"] else None
                    if ls is not None and ls.tzinfo is None:
                        ls = ls.replace(tzinfo=timezone.utc)
                    stale = (ls is None) or (ls <= cutoff)
                    if not revoked and not stale:
                        continue
                    self._initiate_cleanup_for_reservation_locked(
                        r,
                        close_status="expired",
                        trigger="session_disconnect",
                        actor_id="disconnect-grace-sweep",
                        now_s=now_s,
                        reject_active_program=False,
                        pending_cleanups=p_cln,
                        pending_cancels=p_can,
                    )
                    triggered.append(str(r["reservation_id"]))
                if triggered:
                    self._conn.commit()
                    self._publish_pending_locked(p_cln, p_can)
            except Exception:
                self._conn.rollback()
                raise
        for rid in triggered:
            self.audit("system", "disconnect-grace-sweep", "reservation_disconnect_cleanup", "ok", resource_type="reservation", resource_id=rid)
        return triggered

    def expire_mock_cleanup_timeouts(
        self,
        timeout_seconds: Optional[int] = None,
        *,
        now_dt: Optional[datetime] = None,
    ) -> List[str]:
        """Fail closed and quarantine cleanup jobs stuck past ``mock_cleanup_timeout_seconds`` (default 30s)."""
        now = now_dt or _now_dt()
        if timeout_seconds is None:
            timeout = int(self.get_platform_settings().get("mock_cleanup_timeout_seconds", DEFAULT_MOCK_CLEANUP_TIMEOUT_SECONDS))
        else:
            timeout = int(timeout_seconds)
        cutoff = now - timedelta(seconds=timeout)
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT job_id, acknowledged_at, started_at, dispatched_at, created_at FROM remote_jobs
                WHERE job_type = 'cleanup' AND status IN ('queued', 'acknowledged', 'cleaning', 'verifying_clean')
                """
            ).fetchall()
        timed_out: List[str] = []
        for r in rows:
            ref = r["started_at"] or r["acknowledged_at"] or r["dispatched_at"] or r["created_at"]
            dt = _parse_iso(ref) if ref else None
            if dt is None:
                continue
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            if dt <= cutoff:
                if self.interrupt_job(
                    str(r["job_id"]),
                    error_code="cleanup_timeout",
                    error_message=f"Cleanup job exceeded timeout ({timeout}s); board quarantined",
                    actor_id="cleanup-timeout-sweep",
                ):
                    timed_out.append(str(r["job_id"]))
        return timed_out

    def _board_view(self, row: sqlite3.Row) -> Dict[str, object]:
        res_row = self._conn.execute(
            """
            SELECT r.reservation_id, r.user_id, u.username, r.status AS res_status,
                   r.pending_cleanup_after_job AS res_pending_cleanup, r.created_at, r.expires_at
            FROM reservations r JOIN users u ON u.user_id = r.user_id
            WHERE r.board_id = ? AND r.status IN ('active', 'releasing')
            ORDER BY CASE WHEN r.status = 'active' THEN 0 ELSE 1 END ASC
            LIMIT 1
            """,
            (row["board_id"],),
        ).fetchone()
        gw_row = self._conn.execute(
            "SELECT status, last_heartbeat_at FROM gateways WHERE gateway_id = ?",
            (row["gateway_id"],),
        ).fetchone()
        gw_status_raw = gw_row["status"] if gw_row else "offline"
        gw_hb_raw = gw_row["last_heartbeat_at"] if gw_row else None
        gw_healthy, gw_hb_age, gw_reason = self._gateway_heartbeat_health(gw_status_raw, gw_hb_raw)

        profile = SUPPORTED_BOARDS.get(str(row["board_id"]).lower())
        if profile is not None and not profile.enabled:
            profile = None
        slot_row = self._conn.execute(
            "SELECT * FROM physical_slots WHERE slot_id = ?",
            (row["board_id"],),
        ).fetchone()
        err = json.loads(row["error_json"]) if row["error_json"] else None
        if profile is None and slot_row is not None:
            cand = SUPPORTED_BOARDS.get(str(slot_row["board_family"]).lower())
            if cand is not None and cand.enabled:
                profile = cand
        if profile is None:
            # Support multi-board instance IDs (e.g. pynq_z2_slot1) by matching fpga_part.
            part_l = str(row["fpga_part"] or "").lower()
            profile = next((p for p in SUPPORTED_BOARDS.values() if p.enabled and p.fpga_part.lower() == part_l), None)

        row_keys = set(row.keys())
        cfg_prof_id = (
            str(slot_row["configuration_profile"]).lower()
            if slot_row is not None
            else (str(row["configuration_profile"]).lower() if ("configuration_profile" in row_keys and row["configuration_profile"]) else None)
        )
        cfg_obj = None
        if cfg_prof_id:
            try:
                cfg_obj = get_slot_config(cfg_prof_id)
            except ValueError:
                cfg_obj = None
        prof_any = (
            SUPPORTED_BOARDS.get(str(slot_row["board_family"]).lower())
            if slot_row is not None
            else SUPPORTED_BOARDS.get(str(row["board_id"]).lower())
        )
        if prof_any is None:
            part_l = str(row["fpga_part"] or "").strip().lower()
            if part_l:
                prof_any = next(
                    (p for p in SUPPORTED_BOARDS.values() if p.fpga_part.lower() == part_l),
                    None,
                )
        family_enabled = bool(prof_any.enabled) if prof_any is not None else True
        slot_enabled = (bool(slot_row["enabled"]) if slot_row is not None else True) and family_enabled
        prog_enabled = (
            (bool(slot_row["programming_enabled"]) if slot_row is not None else (bool(cfg_obj.programming_enabled) if cfg_obj is not None else True))
            and family_enabled
        )
        supported_targets = (
            json.loads(slot_row["supported_targets_json"])
            if slot_row is not None
            else (list(cfg_obj.supported_targets) if cfg_obj is not None else [])
        )
        capabilities = (
            json.loads(slot_row["capabilities_json"])
            if slot_row is not None
            else (list(cfg_obj.capabilities) if cfg_obj is not None else [])
        )
        supported_methods = (
            json.loads(slot_row["supported_programming_methods_json"])
            if slot_row is not None
            else (list(cfg_obj.supported_programming_methods) if cfg_obj is not None else [])
        )
        cfg_verified = bool(slot_row["configuration_verified"]) if slot_row is not None else False
        expected_jtag = profile.jtag_model.lower() if profile is not None else None
        raw_det_model = (
            str(row["detected_fpga_model"] or "").strip().lower() or None
            if "detected_fpga_model" in row_keys
            else None
        )
        usb_ok = bool(row["usb_detected"])
        jtag_ok = bool(row["jtag_detected"])
        hw_ok = bool(row["hardware_detected"])
        has_scan = bool(row["last_scan_at"])
        jtag_identity_verified = bool(
            jtag_ok and (raw_det_model == expected_jtag if expected_jtag else bool(raw_det_model))
        )
        live_detected = bool(
            gw_healthy and has_scan and usb_ok and (
                (not prog_enabled) or (jtag_ok and hw_ok and jtag_identity_verified)
            )
        )
        op_status = str(row["operational_status"] or "offline") if gw_healthy else "offline"

        maint_mode = bool(row["maintenance_mode"]) if "maintenance_mode" in row_keys else False
        maint_note = (row["maintenance_note"] if "maintenance_note" in row_keys else None) or None
        cleanup_state = (
            str(row["cleanup_state"] or CleanupState.UNKNOWN_DIRTY.value).strip().lower()
            if "cleanup_state" in row_keys
            else CleanupState.UNKNOWN_DIRTY.value
        )
        dirty_flag = bool(row["dirty_flag"]) if "dirty_flag" in row_keys else True
        last_cleaned_at = row["last_cleaned_at"] if "last_cleaned_at" in row_keys else None
        last_cleanup_job_id = row["last_cleanup_job_id"] if "last_cleanup_job_id" in row_keys else None
        cleanup_cycle_id = row["cleanup_cycle_id"] if "cleanup_cycle_id" in row_keys else None
        cleanup_error = (
            json.loads(row["cleanup_error_json"])
            if ("cleanup_error_json" in row_keys and row["cleanup_error_json"])
            else None
        )
        settings = self.get_platform_settings()
        enforce_dirty_state = self._effective_enforce_dirty_state(
            settings,
            str(row["board_id"]),
            profile_id=(profile.board_id if profile is not None else str(row["board_id"])),
            family=(profile.family if profile is not None else ""),
        )
        baseline_auto_cleanup = False
        baseline_id = None
        bl_prof_id = profile.board_id if profile is not None else (prof_any.board_id if prof_any is not None else None)
        if bl_prof_id is not None:
            bl = self._resolve_baseline_for_board(bl_prof_id, cfg_prof_id)
            if bl is not None:
                baseline_auto_cleanup = bool(bl.auto_cleanup_supported)
                baseline_id = bl.baseline_id
        last_clean_source = (row["last_clean_source"] if "last_clean_source" in row_keys else None) or None
        last_manual_verification_id = (
            (row["last_manual_verification_id"] if "last_manual_verification_id" in row_keys else None) or None
        )
        has_verified_clean = bool(
            (not dirty_flag)
            and cleanup_state == CleanupState.IDLE.value
            and bool(last_cleaned_at)
            and (
                bool(last_cleanup_job_id)
                or (last_clean_source == "manual_verification" and bool(last_manual_verification_id))
            )
        )
        recovery_blocked = bool(row["recovery_blocked"]) if "recovery_blocked" in row_keys else False
        recovery_reason = (row["recovery_reason"] if "recovery_reason" in row_keys else None) or None
        reconciliation_state = (
            str(row["reconciliation_state"] or "done").strip().lower()
            if "reconciliation_state" in row_keys
            else "done"
        )
        last_clean_boot_id = row["last_clean_boot_id"] if "last_clean_boot_id" in row_keys else None
        last_clean_serial = row["last_clean_serial"] if "last_clean_serial" in row_keys else None
        last_clean_usb_path = row["last_clean_usb_path"] if "last_clean_usb_path" in row_keys else None
        res_releasing = bool(res_row is not None and str(res_row["res_status"]) == "releasing")
        res_waiting_prog = bool(res_releasing and int(res_row["res_pending_cleanup"] or 0) == 1)

        if reconciliation_state == "pending":
            avail = "unavailable"
            scan_state = "reconciling"
            display_status = "RECONCILING"
            status_reason = "Server startup reconciliation is in progress"
        elif cleanup_state in (CleanupState.CLEANUP_FAILED.value, CleanupState.QUARANTINED.value):
            avail = "maintenance"
            scan_state = "quarantined"
            display_status = "QUARANTINED"
            status_reason = (
                str(cleanup_error.get("message"))
                if isinstance(cleanup_error, dict) and cleanup_error.get("message")
                else "Board cleanup failed and requires administrator maintenance"
            )
        elif maint_mode:
            avail = "maintenance"
            scan_state = "maintenance"
            display_status = "MAINTENANCE"
            status_reason = maint_note or "Board is under administrator maintenance"
        elif res_waiting_prog and row["programming_state"] == "programming":
            avail = "busy"
            scan_state = "detected"
            display_status = "PROGRAMMING"
            status_reason = "Programming job completing before automatic cleanup starts"
        elif res_waiting_prog:
            avail = "cleaning"
            scan_state = "waiting_for_job"
            display_status = "WAITING FOR JOB"
            status_reason = "Waiting for active programming job to finish before automatic cleanup starts"
        elif res_releasing or cleanup_state in (
            CleanupState.RELEASE_REQUESTED.value,
            CleanupState.CLEANING.value,
            CleanupState.VERIFYING_CLEAN.value,
        ):
            avail = "cleaning"
            scan_state = cleanup_state
            display_status = "VERIFYING CLEAN" if cleanup_state == CleanupState.VERIFYING_CLEAN.value else "CLEANING"
            status_reason = "Automatic board cleanup is in progress"
        elif recovery_blocked:
            if not baseline_auto_cleanup:
                avail = "maintenance"
                scan_state = "dirty_manual_required"
                display_status = "MAINTENANCE"
                status_reason = recovery_reason or "Board requires verified cleanup after server restart"
            else:
                avail = "unavailable"
                scan_state = "recovery_blocked"
                display_status = "CLEANUP REQUIRED"
                status_reason = recovery_reason or "Board requires verified cleanup after server restart"
        elif not slot_enabled:
            avail = "unavailable"
            scan_state = "disabled"
            display_status = "DISABLED"
            status_reason = "Slot is disabled by administrator"
        elif not prog_enabled:
            avail = "unavailable"
            scan_state = "detected" if (gw_healthy and usb_ok) else "not_detected"
            display_status = "NOT IMPLEMENTED"
            status_reason = (
                cfg_obj.unavailable_reason
                if cfg_obj is not None and cfg_obj.unavailable_reason
                else "Programming adapter for this configuration is not yet implemented"
            )
        elif enforce_dirty_state and not has_verified_clean and res_row is None:
            if not baseline_auto_cleanup:
                avail = "maintenance"
                scan_state = "dirty_manual_required"
                display_status = "MAINTENANCE"
                status_reason = "Board is dirty or unverified and requires manual cleanup before reservation"
            else:
                avail = "unavailable"
                scan_state = cleanup_state
                display_status = "CLEANUP REQUIRED"
                status_reason = "Board is dirty or unverified and requires verified cleanup before reservation"
        elif not gw_healthy:
            avail = "offline"
            scan_state = "gateway_offline"
            display_status = "NOT AVAILABLE"
            status_reason = gw_reason or "Gateway agent disconnected"
        elif not has_scan:
            avail = "unknown"
            scan_state = "not_scanned"
            display_status = "UNKNOWN"
            status_reason = "No hardware scan completed yet"
        elif isinstance(err, dict) and err.get("code") == "ambiguous_usb_device":
            avail = "unavailable"
            scan_state = "not_detected"
            display_status = "NOT AVAILABLE"
            status_reason = str(err.get("message") or "Ambiguous USB device detected")
        elif not usb_ok:
            avail = "offline"
            scan_state = "not_detected"
            display_status = "NOT AVAILABLE"
            status_reason = "USB-JTAG device not detected (powered off or unplugged)"
        elif not jtag_ok:
            avail = "offline"
            scan_state = "not_detected"
            display_status = "NOT AVAILABLE"
            if profile is not None and profile.transport == "usb_spi":
                status_reason = f"USB-SPI device detected, awaiting ready programmer ({profile.jtag_hint})"
            elif profile is not None and not profile.jtag_required:
                status_reason = f"USB-CDC device detected, awaiting ready firmware ({profile.jtag_hint})"
            else:
                jtag_hint = profile.jtag_hint if profile is not None else "board powered off or JTAG interface missing"
                status_reason = f"USB interface detected, but JTAG target missing ({jtag_hint})"
        elif not jtag_identity_verified:
            avail = "unavailable"
            scan_state = "identity_mismatch"
            display_status = "NOT AVAILABLE"
            status_reason = (
                f"JTAG FPGA model mismatch (expected '{expected_jtag or 'unknown'}', "
                f"detected '{raw_det_model or 'none'}')"
            )
        elif not hw_ok or op_status == "offline":
            avail = "offline"
            scan_state = "not_detected"
            display_status = "NOT AVAILABLE"
            status_reason = "Board hardware is offline"
        elif err is not None or op_status == "fault":
            avail = "unavailable"
            scan_state = "detected"
            display_status = "FAULT"
            status_reason = str((err.get("message") if isinstance(err, dict) else None) or "Board reported a fault")
        elif row["programming_state"] == "programming":
            avail = "busy"
            scan_state = "detected"
            display_status = "PROGRAMMING"
            status_reason = "Programming job in progress"
        elif res_row is not None:
            avail = "reserved"
            scan_state = "detected"
            display_status = "RESERVED"
            status_reason = f"Reserved by {res_row['username']}"
        elif op_status == "operational":
            avail = "available"
            scan_state = "detected"
            display_status = "AVAILABLE"
            status_reason = "Gateway healthy, USB-JTAG detected, identity verified"
        else:
            avail = "unknown"
            scan_state = "not_scanned"
            display_status = "UNKNOWN"
            status_reason = f"Unexpected operational status '{op_status}'"

        return {
            "board_id": row["board_id"],
            "profile_id": profile.board_id if profile is not None else row["board_id"],
            "gateway_id": row["gateway_id"],
            "gateway_status": "online" if gw_healthy else "offline",
            "gateway_healthy": gw_healthy,
            "gateway_heartbeat_age_seconds": gw_hb_age,
            "gateway_last_heartbeat_at": gw_hb_raw,
            "display_name": row["display_name"],
            "vendor": (profile.vendor or profile.manufacturer) if profile is not None else "",
            "fpga_vendor": (profile.fpga_vendor or profile.vendor or profile.manufacturer) if profile is not None else "",
            "family": profile.family if profile is not None else "",
            "mcu_part": profile.mcu_part if profile is not None else None,
            "transport": profile.transport if profile is not None else "usb_jtag",
            "jtag_required": profile.jtag_required if profile is not None else True,
            "fpga_part": row["fpga_part"],
            "jtag_idcode": profile.jtag_idcode if profile is not None else None,
            "programming_interface": profile.programming_interface if profile is not None else "FTDI USB-JTAG",
            "allowed_extensions": (list(profile.allowed_extensions) if profile is not None else [".bit"]) if prog_enabled else [],
            "toolchain_requirements": list(profile.toolchain_requirements) if profile is not None else [],
            "configuration_profile": cfg_prof_id,
            "supported_targets": supported_targets,
            "capabilities": capabilities,
            "supported_programming_methods": supported_methods,
            "enabled": slot_enabled,
            "configuration_verified": cfg_verified,
            "electronic_jumper_sense": False,
            "programming_enabled": prog_enabled,
            "registered_ftdi_serial": slot_row["ftdi_serial"] if slot_row is not None else None,
            "registered_usb_path": slot_row["usb_path"] if slot_row is not None else None,
            "last_seen_busdev": slot_row["last_seen_busdev"] if slot_row is not None else None,
            "last_seen_usb_path": slot_row["last_seen_usb_path"] if slot_row is not None else None,
            "last_seen_at": slot_row["last_seen_at"] if slot_row is not None else None,
            "configured": True,
            "detected": live_detected,
            "usb_detected": usb_ok,
            "jtag_detected": jtag_ok,
            "hardware_detected": hw_ok,
            "detected_fpga_model": raw_det_model,
            "expected_jtag_model": expected_jtag,
            "jtag_identity_verified": jtag_identity_verified,
            "scan_state": scan_state,
            "maintenance_mode": maint_mode,
            "maintenance_note": maint_note,
            "cleanup_state": cleanup_state,
            "dirty_flag": dirty_flag,
            "recovery_blocked": recovery_blocked,
            "recovery_reason": recovery_reason,
            "reconciliation_state": reconciliation_state,
            "last_cleaned_at": last_cleaned_at,
            "last_cleanup_job_id": last_cleanup_job_id,
            "last_clean_boot_id": last_clean_boot_id,
            "last_clean_serial": last_clean_serial,
            "last_clean_usb_path": last_clean_usb_path,
            "last_clean_source": last_clean_source,
            "last_manual_verification_id": last_manual_verification_id,
            "cleanup_cycle_id": cleanup_cycle_id,
            "cleanup_error": cleanup_error,
            "baseline_id": baseline_id,
            "auto_cleanup_supported": baseline_auto_cleanup,
            "operational_status": op_status,
            "programming_state": row["programming_state"],
            "error_state": err,
            "usb_identity": json.loads(row["usb_identity_json"]) if row["usb_identity_json"] else None,
            "access_modes": list(profile.access_modes) if profile else ["jtag_sram"],
            "reservation_state": "reserved" if res_row else "unreserved",
            "reservation": (
                {
                    "reservation_id": res_row["reservation_id"],
                    "user_id": res_row["user_id"],
                    "username": res_row["username"],
                    "created_at": res_row["created_at"],
                    "expires_at": res_row["expires_at"],
                }
                if res_row
                else None
            ),
            "availability": avail,
            "display_status": display_status,
            "status_reason": status_reason,
            "last_scan_at": row["last_scan_at"],
            "updated_at": row["updated_at"],
        }

    @staticmethod
    def sanitize_board_for_viewer(view: Dict[str, object], viewer: Dict[str, object]) -> Dict[str, object]:
        """Strip internal gateway/USB diagnostics when returning board data to standard users."""
        if viewer.get("role") == "admin":
            return view
        res = view.get("reservation")
        safe_res = None
        if isinstance(res, dict):
            is_mine = res.get("user_id") == viewer.get("user_id")
            safe_res = {
                "is_mine": is_mine,
                "user_id": viewer.get("user_id") if is_mine else None,
                "username": res.get("username") if is_mine else "Reserved",
                "created_at": res.get("created_at") if is_mine else None,
                "expires_at": res.get("expires_at"),
            }
        # Map internal reasons to clean user-facing explanations without exposing gateway/USB topology.
        av = view.get("availability")
        ds = view.get("display_status")
        if ds == "RECONCILING":
            user_reason = "Server startup reconciliation is in progress. Please retry shortly."
        elif ds == "QUARANTINED":
            user_reason = "Board is quarantined pending administrator investigation."
        elif av == "cleaning":
            user_reason = "Automatic cleanup is in progress. Please check back shortly."
        elif av == "maintenance":
            if view.get("scan_state") == "dirty_manual_required":
                user_reason = "Board requires manual maintenance before it can be reserved."
            else:
                user_reason = view.get("maintenance_note") or "Temporarily unavailable for maintenance."
        elif view.get("recovery_blocked"):
            user_reason = "Board requires cleanup verification after server restart."
        elif ds == "CLEANUP REQUIRED":
            user_reason = "Board requires cleanup verification before reservation."
        elif not view.get("enabled", True):
            user_reason = "This slot is currently disabled."
        elif not view.get("programming_enabled", True):
            user_reason = str(view.get("status_reason") or "Programming adapter is not yet implemented for this configuration.")
        elif av == "available":
            user_reason = "Ready to reserve."
        elif av == "reserved":
            user_reason = "Reserved by you." if (safe_res and safe_res["is_mine"]) else "Currently reserved by another user."
        elif av == "busy":
            user_reason = "Programming job in progress."
        elif av == "unknown":
            user_reason = "Hardware readiness is not yet verified."
        else:
            user_reason = "Board is currently offline or unavailable."
        return {
            "board_id": view["board_id"],
            "profile_id": view.get("profile_id") or view["board_id"],
            "display_name": view["display_name"],
            "vendor": view.get("vendor") or "",
            "fpga_vendor": view.get("fpga_vendor") or view.get("vendor") or "",
            "family": view.get("family") or "",
            "mcu_part": view.get("mcu_part"),
            "transport": view.get("transport") or "usb_jtag",
            "jtag_required": view.get("jtag_required", True),
            "fpga_part": view["fpga_part"],
            "jtag_idcode": view.get("jtag_idcode"),
            "programming_interface": view.get("programming_interface") or "FTDI USB-JTAG",
            "allowed_extensions": view.get("allowed_extensions") if view.get("allowed_extensions") is not None else ([".bit"] if view.get("programming_enabled", True) else []),
            "configuration_profile": view.get("configuration_profile"),
            "supported_targets": view.get("supported_targets") or [],
            "capabilities": view.get("capabilities") or [],
            "supported_programming_methods": view.get("supported_programming_methods") or [],
            "enabled": bool(view.get("enabled", True)),
            "configuration_verified": bool(view.get("configuration_verified", False)),
            "electronic_jumper_sense": False,
            "programming_enabled": bool(view.get("programming_enabled", True)),
            "gateway_status": view["gateway_status"],
            "configured": view["configured"],
            "detected": view["detected"],
            "maintenance_mode": view["maintenance_mode"],
            "maintenance_note": None if ds == "QUARANTINED" else view["maintenance_note"],
            "cleanup_state": view.get("cleanup_state") or CleanupState.UNKNOWN_DIRTY.value,
            "dirty_flag": bool(view.get("dirty_flag", True)),
            "recovery_blocked": bool(view.get("recovery_blocked", False)),
            "recovery_reason": "Board requires cleanup verification after server restart." if view.get("recovery_blocked") else None,
            "reconciliation_state": view.get("reconciliation_state") or "done",
            "last_cleaned_at": view.get("last_cleaned_at"),
            "last_clean_source": view.get("last_clean_source"),
            "auto_cleanup_supported": bool(view.get("auto_cleanup_supported", False)),
            "operational_status": view["operational_status"],
            "programming_state": view["programming_state"],
            "access_modes": view["access_modes"],
            "reservation_state": view["reservation_state"],
            "reservation": safe_res,
            "availability": av,
            "display_status": view["display_status"],
            "status_reason": user_reason,
            "updated_at": view["updated_at"],
        }

    def set_board_maintenance(self, admin_user: Dict[str, object], board_id: str, *, enabled: bool, note: str = "") -> Dict[str, object]:
        clean_note = _strip_ctrl(note or "", 200) if enabled else None
        now = _iso(_now_dt())
        with self._lock:
            row = self._conn.execute("SELECT board_id, cleanup_state FROM boards WHERE board_id = ?", (board_id,)).fetchone()
            if row is None:
                raise ServerStoreError(404, "board_not_found", f"Board '{board_id}' not found")
            self._conn.execute(
                "UPDATE boards SET maintenance_mode = ?, maintenance_note = ?, updated_at = ? WHERE board_id = ?",
                (1 if enabled else 0, clean_note, now, board_id),
            )
            if not enabled:
                # S4: reconcile stale release_requested/cleaning/verifying_clean & orphaned releasing rows
                # when maintenance is lifted with no active cleanup job; fail closed (never make board available).
                b_cs = str(row["cleanup_state"] or CleanupState.UNKNOWN_DIRTY.value).strip().lower()
                active_cln = self._conn.execute(
                    """
                    SELECT 1 FROM remote_jobs
                    WHERE board_id = ? AND job_type = 'cleanup'
                      AND status IN ('queued', 'dispatched', 'acknowledged', 'cleaning', 'verifying_clean')
                    LIMIT 1
                    """,
                    (board_id,),
                ).fetchone()
                if active_cln is None and b_cs in (
                    CleanupState.RELEASE_REQUESTED.value,
                    CleanupState.CLEANING.value,
                    CleanupState.VERIFYING_CLEAN.value,
                ):
                    self._mark_recovery_blocked_locked(
                        board_id,
                        reason="Maintenance lifted after cleanup did not complete; verified cleanup required",
                        now_s=now,
                        set_done=False,
                    )
                    self._conn.execute(
                        """
                        UPDATE reservations
                        SET status = 'cancelled', released_at = ?, pending_cleanup_after_job = 0
                        WHERE board_id = ? AND status = 'releasing' AND pending_cleanup_after_job = 0
                        """,
                        (now, board_id),
                    )
            self._conn.commit()
        self.audit(
            "admin",
            admin_user["user_id"],
            "board_maintenance",
            "ok",
            resource_type="board",
            resource_id=board_id,
            details={"enabled": bool(enabled), "note": clean_note or ""},
        )
        return self.get_board(board_id)

    def mark_board_dirty(self, board_id: str, *, actor_type: str = "system", actor_id: str = "system", reason: str = "") -> Dict[str, object]:
        """Persist ``dirty_flag=1``, ``cleanup_state='unknown_dirty'``, clear prior clean evidence,
        and rotate ``cleanup_cycle_id`` before any mutating op.

        Phase 2 contract: callers MUST invoke this before dispatching any mutating
        programming job and on unsafe restarts or lost gateway state.
        """
        now = _iso(_now_dt())
        new_cycle_id = uuid.uuid4().hex
        with self._lock:
            row = self._conn.execute("SELECT board_id FROM boards WHERE board_id = ?", (board_id,)).fetchone()
            if row is None:
                raise ServerStoreError(404, "board_not_found", f"Board '{board_id}' not found")
            self._conn.execute(
                """
                UPDATE boards
                SET dirty_flag = 1,
                    cleanup_state = ?,
                    cleanup_cycle_id = ?,
                    last_cleaned_at = NULL,
                    last_cleanup_job_id = NULL,
                    last_clean_boot_id = NULL,
                    last_clean_serial = NULL,
                    last_clean_usb_path = NULL,
                    last_clean_source = NULL,
                    last_manual_verification_id = NULL,
                    updated_at = ?
                WHERE board_id = ?
                """,
                (CleanupState.UNKNOWN_DIRTY.value, new_cycle_id, now, board_id),
            )
            self._conn.commit()
        self.audit(
            actor_type,
            actor_id,
            "board_mark_dirty",
            "ok",
            resource_type="board",
            resource_id=board_id,
            details={"reason": _strip_ctrl(reason, 200), "cleanup_cycle_id": new_cycle_id},
        )
        return self.get_board(board_id)

    def set_board_cleanup_state(
        self,
        board_id: str,
        state: str | CleanupState,
        *,
        actor_type: str = "system",
        actor_id: str = "system",
        verified_clean: bool = False,
        cleanup_job_id: Optional[str] = None,
        error: Optional[Dict[str, object]] = None,
    ) -> Dict[str, object]:
        """Fail-closed cleanup state-machine transition helper (M24 Phase 1 hardened).

        Enforces ``ALLOWED_CLEANUP_TRANSITIONS`` (no direct ``QUARANTINED -> IDLE`` or
        ``CLEANUP_FAILED -> IDLE``). Transitioning to ``IDLE`` additionally requires
        ``verified_clean=True`` and a real ``remote_jobs`` record for the same board with
        ``job_type='cleanup'``, ``status='cleaned'``, and ``verification.verified == True``.
        Manual administrator attestation must remain a separate, explicitly audited path.
        """
        try:
            target = state if isinstance(state, CleanupState) else CleanupState(str(state).strip().lower())
        except ValueError as exc:
            raise ServerStoreError(400, "invalid_cleanup_state", f"Unknown cleanup_state: {state!r}") from exc

        now = _iso(_now_dt())
        if target == CleanupState.IDLE and not verified_clean:
            raise ServerStoreError(400, "cleanup_not_verified", "Transition to idle requires verified_clean=True")
        if target == CleanupState.IDLE and not (cleanup_job_id and str(cleanup_job_id).strip()):
            raise ServerStoreError(400, "missing_cleanup_evidence", "Clearing dirty_flag requires cleanup_job_id evidence")

        with self._lock:
            row = self._conn.execute(
                "SELECT board_id, cleanup_state, dirty_flag, cleanup_cycle_id, recovery_blocked, maintenance_mode, maintenance_note FROM boards WHERE board_id = ?",
                (board_id,),
            ).fetchone()
            if row is None:
                raise ServerStoreError(404, "board_not_found", f"Board '{board_id}' not found")
            if target == CleanupState.IDLE and bool(row["recovery_blocked"]):
                raise ServerStoreError(
                    409,
                    "recovery_blocked",
                    f"Board '{board_id}' is recovery-blocked; verified identity-bound cleanup job completion required before returning to idle",
                )

            raw_cur = str(row["cleanup_state"] or CleanupState.UNKNOWN_DIRTY.value).strip().lower()
            try:
                current = CleanupState(raw_cur)
            except ValueError:
                current = CleanupState.UNKNOWN_DIRTY
            allowed = ALLOWED_CLEANUP_TRANSITIONS.get(current, frozenset())
            if target not in allowed:
                raise ServerStoreError(
                    409,
                    "invalid_cleanup_transition",
                    f"Invalid cleanup state transition '{current.value}' -> '{target.value}' for board '{board_id}'",
                )

            board_cycle_id = str(row["cleanup_cycle_id"] or "").strip()
            active_cycle_id = board_cycle_id
            err_json = json.dumps(error) if error is not None else None
            if target == CleanupState.IDLE:
                if not board_cycle_id:
                    raise ServerStoreError(
                        409,
                        "missing_cleanup_cycle",
                        f"Board '{board_id}' has no active cleanup_cycle_id",
                    )
                jid = str(cleanup_job_id).strip()
                jrow = self._conn.execute(
                    "SELECT job_id, board_id, job_type, status, result_json, cleanup_cycle_id FROM remote_jobs WHERE job_id = ?",
                    (jid,),
                ).fetchone()
                if jrow is None:
                    raise ServerStoreError(400, "cleanup_job_not_found", f"Cleanup job '{jid}' does not exist")
                if str(jrow["board_id"]) != board_id:
                    raise ServerStoreError(
                        409,
                        "cleanup_job_board_mismatch",
                        f"Cleanup job '{jid}' belongs to board '{jrow['board_id']}', not '{board_id}'",
                    )
                if str(jrow["job_type"] or "") != "cleanup":
                    raise ServerStoreError(
                        409,
                        "cleanup_job_type_mismatch",
                        f"Job '{jid}' is not a cleanup job (job_type='{jrow['job_type']}')",
                    )
                if str(jrow["status"] or "") != "cleaned":
                    raise ServerStoreError(
                        409,
                        "cleanup_job_not_verified",
                        f"Cleanup job '{jid}' has non-clean status '{jrow['status']}'",
                    )
                job_cycle_id = str(jrow["cleanup_cycle_id"] or "").strip()
                if not job_cycle_id or job_cycle_id != board_cycle_id:
                    raise ServerStoreError(
                        409,
                        "cleanup_job_cycle_mismatch",
                        f"Cleanup job '{jid}' does not belong to active cleanup cycle for board '{board_id}'",
                    )
                try:
                    jres = json.loads(jrow["result_json"]) if jrow["result_json"] else {}
                except json.JSONDecodeError:
                    jres = {}
                ver = jres.get("verification") if isinstance(jres, dict) else None
                if not (isinstance(ver, dict) and ver.get("verified") is True):
                    raise ServerStoreError(
                        409,
                        "cleanup_job_not_verified",
                        f"Cleanup job '{jid}' lacks passing verification evidence (verification.verified != True)",
                    )
                self._conn.execute(
                    """
                    UPDATE boards
                    SET cleanup_state = ?, dirty_flag = 0, last_cleaned_at = ?,
                        last_cleanup_job_id = ?, cleanup_error_json = NULL, updated_at = ?
                    WHERE board_id = ?
                    """,
                    (target.value, now, jid, now, board_id),
                )
            elif target in (CleanupState.CLEANUP_FAILED, CleanupState.QUARANTINED):
                note = (
                    _strip_ctrl(str(error.get("message") or ""), 200)
                    if isinstance(error, dict) and error.get("message")
                    else "Quarantined pending cleanup verification"
                )
                self._conn.execute(
                    """
                    UPDATE boards
                    SET cleanup_state = ?, dirty_flag = 1, maintenance_mode = 1,
                        maintenance_note = ?, cleanup_error_json = ?, updated_at = ?
                    WHERE board_id = ?
                    """,
                    (target.value, note, err_json, now, board_id),
                )
            elif current in (
                CleanupState.IDLE,
                CleanupState.CLEANUP_FAILED,
                CleanupState.QUARANTINED,
            ) and target in (
                CleanupState.UNKNOWN_DIRTY,
                CleanupState.RELEASE_REQUESTED,
                CleanupState.CLEANING,
            ):
                # Start a fresh cleanup cycle and invalidate prior clean evidence.
                active_cycle_id = uuid.uuid4().hex
                self._conn.execute(
                    """
                    UPDATE boards
                    SET cleanup_state = ?, dirty_flag = 1, cleanup_cycle_id = ?,
                        last_cleaned_at = NULL, last_cleanup_job_id = NULL,
                        cleanup_error_json = ?, updated_at = ?
                    WHERE board_id = ?
                    """,
                    (target.value, active_cycle_id, err_json, now, board_id),
                )
            else:
                if not active_cycle_id:
                    active_cycle_id = uuid.uuid4().hex
                self._conn.execute(
                    """
                    UPDATE boards
                    SET cleanup_state = ?, dirty_flag = 1, cleanup_cycle_id = ?,
                        cleanup_error_json = ?, updated_at = ?
                    WHERE board_id = ?
                    """,
                    (target.value, active_cycle_id, err_json, now, board_id),
                )
            self._conn.commit()
        self.audit(
            actor_type,
            actor_id,
            "board_cleanup_state",
            "ok",
            resource_type="board",
            resource_id=board_id,
            details={
                "from": current.value,
                "to": target.value,
                "verified_clean": bool(verified_clean),
                "cleanup_job_id": cleanup_job_id,
                "cleanup_cycle_id": active_cycle_id,
            },
        )
        return self.get_board(board_id)

    def list_boards(self) -> List[Dict[str, object]]:
        if not self.is_startup_reconciling():
            self.expire_stale_gateways()
            self.expire_reservations()
        with self._lock:
            rows = self._conn.execute("SELECT * FROM boards ORDER BY board_id ASC").fetchall()
            return [self._board_view(r) for r in rows]

    def get_board(self, board_id: str) -> Dict[str, object]:
        if not self.is_startup_reconciling():
            self.expire_stale_gateways()
            self.expire_reservations()
        with self._lock:
            row = self._conn.execute("SELECT * FROM boards WHERE board_id = ?", (board_id,)).fetchone()
            if row is None:
                raise ServerStoreError(404, "board_not_found", f"Board '{board_id}' not found")
            return self._board_view(row)

    def reserve_board(
        self,
        board_id: str,
        user: Dict[str, object],
        *,
        ttl_seconds: int = 1800,
        session_id: Optional[str] = None,
    ) -> Dict[str, object]:
        settings = self.get_platform_settings()
        if bool(settings["maintenance_mode"]) and user.get("role") != "admin":
            raise ServerStoreError(503, "platform_maintenance", "The platform is currently in maintenance mode. Reservations are paused.")
        min_ttl = int(settings["min_reservation_ttl_seconds"])
        max_ttl = int(settings["max_reservation_ttl_seconds"])
        max_conc = int(settings["max_concurrent_reservations_per_user"])
        if isinstance(ttl_seconds, bool) or not isinstance(ttl_seconds, int) or ttl_seconds < min_ttl or ttl_seconds > max_ttl:
            raise ServerStoreError(400, "invalid_ttl", f"ttl_seconds must be between {min_ttl} and {max_ttl}")
        if not self.is_startup_reconciling():
            self.expire_stale_gateways()
            self.expire_reservations()
        now_dt = _now_dt()
        exp_dt = now_dt + timedelta(seconds=ttl_seconds)
        rid = str(uuid.uuid4())
        with self._lock:
            row = self._conn.execute("SELECT * FROM boards WHERE board_id = ?", (board_id,)).fetchone()
            if row is None:
                raise ServerStoreError(404, "board_not_found", f"Board '{board_id}' not found")
            view = self._board_view(row)
            eff_enforce = self._effective_enforce_dirty_state(
                settings,
                board_id,
                profile_id=str(view.get("profile_id") or board_id),
                family=str(view.get("family") or ""),
            )
            if view.get("reconciliation_state") == "pending":
                raise ServerStoreError(503, "startup_reconciling", "Server is completing startup reconciliation. Please retry shortly.")
            if view.get("cleanup_state") in (CleanupState.CLEANUP_FAILED.value, CleanupState.QUARANTINED.value) or view.get("display_status") == "QUARANTINED":
                raise ServerStoreError(409, "board_quarantined", "Board is quarantined pending administrator investigation.")
            if view["availability"] == "cleaning" or view.get("cleanup_state") in (
                CleanupState.RELEASE_REQUESTED.value,
                CleanupState.CLEANING.value,
                CleanupState.VERIFYING_CLEAN.value,
            ):
                raise ServerStoreError(409, "board_cleaning", "Automatic cleanup is in progress. Please check back shortly.")
            if view["availability"] == "maintenance":
                raise ServerStoreError(409, "board_maintenance", "Board requires manual maintenance before it can be reserved.")
            if bool(view.get("recovery_blocked", False)):
                raise ServerStoreError(409, "board_dirty", "Board requires cleanup verification after server restart.")
            if view["availability"] == "reserved":
                owner = view["reservation"]["username"]
                raise ServerStoreError(409, "already_reserved", f"Board '{board_id}' is reserved by '{owner}'")
            if eff_enforce and (
                bool(view.get("dirty_flag", True))
                or view.get("cleanup_state") == CleanupState.UNKNOWN_DIRTY.value
            ):
                raise ServerStoreError(
                    409,
                    "board_dirty",
                    "Board requires cleanup verification before reservation.",
                )
            if not view.get("enabled", True):
                raise ServerStoreError(409, "slot_disabled", f"Slot '{board_id}' is disabled by administrator")
            if not view.get("programming_enabled", True):
                raise ServerStoreError(409, "programming_method_unavailable", str(view["status_reason"]))
            if view["availability"] == "offline":
                raise ServerStoreError(409, "board_offline", f"Board '{board_id}' is offline: {view['status_reason']}")
            if view["availability"] == "unknown":
                raise ServerStoreError(409, "board_unknown", f"Board '{board_id}' status is unknown: {view['status_reason']}")
            if view["availability"] != "available":
                raise ServerStoreError(409, "board_unavailable", f"Board '{board_id}' is {view['availability']}: {view['status_reason']}")
            if user.get("role") != "admin":
                active_cnt = self._conn.execute(
                    "SELECT COUNT(*) FROM reservations WHERE user_id = ? AND status = 'active'",
                    (user["user_id"],),
                ).fetchone()[0]
                if active_cnt >= max_conc:
                    raise ServerStoreError(
                        409,
                        "reservation_limit_reached",
                        f"Maximum concurrent reservations reached ({max_conc}). Release an existing reservation first.",
                    )
            try:
                self._conn.execute(
                    """
                    INSERT INTO reservations (reservation_id, board_id, user_id, owner_session_id, status, created_at, expires_at)
                    VALUES (?, ?, ?, ?, 'active', ?, ?)
                    """,
                    (rid, board_id, user["user_id"], session_id, _iso(now_dt), _iso(exp_dt)),
                )
                self._conn.commit()
            except sqlite3.IntegrityError:
                raise ServerStoreError(409, "already_reserved", f"Board '{board_id}' was just reserved") from None
        self.audit("user", user["user_id"], "board_reserve", "ok", resource_type="board", resource_id=board_id, details={"reservation_id": rid})
        return self.get_board(board_id)

    def release_board_with_cleanup(self, board_id: str, user: Dict[str, object]) -> Dict[str, object]:
        """Idempotent release integrating M24 P2.2 cleanup lifecycle and returning HTTP status intent."""
        if not self.is_startup_reconciling():
            self.expire_reservations()
        now_s = _iso(_now_dt())
        p_cln: List[Dict[str, object]] = []
        p_can: List[Tuple[str, str]] = []
        with self._lock:
            try:
                board = self._conn.execute("SELECT * FROM boards WHERE board_id = ?", (board_id,)).fetchone()
                if board is None:
                    raise ServerStoreError(404, "board_not_found", f"Board '{board_id}' not found")
                res = self._conn.execute(
                    "SELECT * FROM reservations WHERE board_id = ? AND status IN ('active', 'releasing') ORDER BY CASE WHEN status='active' THEN 0 ELSE 1 END ASC LIMIT 1",
                    (board_id,),
                ).fetchone()
                if res is None:
                    view = self._board_view(board)
                    return {"board": view, "cleanup_required": False, "cleanup_job": None, "idempotent": True, "status_code": 200}
                if user["role"] != "admin" and res["user_id"] != user["user_id"]:
                    self.audit("user", user["user_id"], "board_release", "denied", resource_type="board", resource_id=board_id)
                    raise ServerStoreError(403, "not_reservation_owner", "Cannot release another user's reservation")
                out = self._initiate_cleanup_for_reservation_locked(
                    res,
                    close_status="released",
                    trigger="user_release",
                    actor_id=str(user["user_id"]),
                    now_s=now_s,
                    reject_active_program=True,
                    pending_cleanups=p_cln,
                    pending_cancels=p_can,
                )
                self._conn.commit()
                self._publish_pending_locked(p_cln, p_can)
            except Exception:
                self._conn.rollback()
                raise
        self.audit("user", user["user_id"], "board_release", "ok", resource_type="board", resource_id=board_id, details={"cleanup_required": out["cleanup_required"], "idempotent": out["idempotent"]})
        refreshed = self.get_board(board_id)
        cln_job = out.get("cleanup_job")
        code = 202 if out.get("cleanup_required") and isinstance(cln_job, dict) and cln_job.get("status") in ("queued", "dispatched", "acknowledged", "cleaning", "verifying_clean") else (202 if out.get("cleanup_required") and refreshed.get("availability") == "cleaning" else 200)
        return {
            "board": refreshed,
            "cleanup_required": bool(out["cleanup_required"]),
            "cleanup_job": cln_job,
            "idempotent": bool(out["idempotent"]),
            "status_code": code,
        }

    def release_board(self, board_id: str, user: Dict[str, object]) -> Dict[str, object]:
        return self.release_board_with_cleanup(board_id, user)["board"]  # type: ignore[return-value]

    # ---- Remote Jobs (Milestones 6-8) ----
    def create_remote_job(
        self,
        *,
        job_id: str,
        user: Dict[str, object],
        board_id: str,
        filename: str,
        bitstream_path: str,
        size_bytes: int,
        sha256: str,
        fpga_part: str,
        host_id: Optional[str] = None,
        project_id: Optional[str] = None,
        artifact_id: Optional[str] = None,
    ) -> Dict[str, object]:
        if not self.is_startup_reconciling():
            self.expire_stale_gateways()
            self.expire_reservations()
        now = _iso(_now_dt())
        with self._lock:
            board = self._conn.execute("SELECT * FROM boards WHERE board_id = ?", (board_id,)).fetchone()
            if board is None:
                raise ServerStoreError(404, "board_not_found", f"Board '{board_id}' not found")
            board_part_l = str(board["fpga_part"]).lower()
            job_part_l = fpga_part.lower()
            b_prof = SUPPORTED_BOARDS.get(str(board_id).lower())
            if b_prof is None or not b_prof.enabled:
                b_prof = next(
                    (p for p in SUPPORTED_BOARDS.values() if p.enabled and p.fpga_part.lower() == board_part_l),
                    None,
                )
            ecp5_pkg_suffix = (
                b_prof is not None
                and b_prof.family.lower() == "ecp5"
                and job_part_l.startswith(board_part_l + "-")
            )
            if job_part_l != board_part_l and not ecp5_pkg_suffix:
                raise ServerStoreError(400, "fpga_part_mismatch", f"Bitstream part '{fpga_part}' incompatible with '{board['fpga_part']}'")
            res = self._conn.execute(
                "SELECT * FROM reservations WHERE board_id = ? AND status = 'active'", (board_id,)
            ).fetchone()
            if res is None:
                raise ServerStoreError(403, "reservation_required", f"Reserve board '{board_id}' before submitting jobs")
            if res["user_id"] != user["user_id"]:
                self.audit("user", user["user_id"], "job_submit", "denied", resource_type="board", resource_id=board_id)
                raise ServerStoreError(403, "not_reservation_owner", f"Board '{board_id}' is reserved by another user")
            view = self._board_view(board)
            if view.get("reconciliation_state") == "pending":
                raise ServerStoreError(503, "startup_reconciling", "Server is completing startup reconciliation. Please retry shortly.")
            if bool(self.get_platform_settings()["maintenance_mode"]) and user.get("role") != "admin":
                raise ServerStoreError(503, "platform_maintenance", "The platform is in maintenance mode. Job submissions are paused.")
            if view["availability"] == "cleaning" or view.get("cleanup_state") in (
                CleanupState.RELEASE_REQUESTED.value,
                CleanupState.CLEANING.value,
                CleanupState.VERIFYING_CLEAN.value,
            ):
                raise ServerStoreError(409, "board_cleaning", "Automatic cleanup is in progress. Please check back shortly.")
            if view["availability"] == "maintenance":
                if view.get("display_status") == "QUARANTINED":
                    raise ServerStoreError(409, "board_quarantined", "Board is quarantined pending administrator investigation.")
                raise ServerStoreError(409, "board_maintenance", f"Board '{board_id}' is under maintenance.")
            if bool(view.get("recovery_blocked", False)):
                raise ServerStoreError(409, "board_dirty", "Board requires cleanup verification after server restart.")
            if not view.get("enabled", True):
                raise ServerStoreError(409, "slot_disabled", f"Slot '{board_id}' is disabled by administrator")
            if not view.get("programming_enabled", True):
                raise ServerStoreError(409, "programming_method_unavailable", str(view["status_reason"]))
            if not view["gateway_healthy"] or not view["detected"] or view["availability"] not in ("reserved", "busy"):
                err_code = "board_offline" if view["availability"] == "offline" else "board_unavailable"
                raise ServerStoreError(
                    409,
                    err_code,
                    f"Board '{board_id}' cannot accept programming jobs: {view['status_reason']}",
                )
            idem_key = build_idempotency_key(JobType.PROGRAM.value, board_id, job_id=job_id)
            new_cycle_id = uuid.uuid4().hex
            try:
                try:
                    self._conn.execute(
                        """
                        INSERT INTO remote_jobs (
                            job_id, user_id, host_id, gateway_id, board_id, reservation_id,
                            project_id, artifact_id,
                            filename, bitstream_path, size_bytes, sha256, fpga_part,
                            status, job_type, idempotency_key, created_at, updated_at
                        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'queued', 'program', ?, ?, ?)
                        """,
                        (
                            job_id,
                            user["user_id"],
                            host_id,
                            board["gateway_id"],
                            board_id,
                            res["reservation_id"],
                            project_id,
                            artifact_id,
                            filename,
                            bitstream_path,
                            size_bytes,
                            sha256,
                            fpga_part,
                            idem_key,
                            now,
                            now,
                        ),
                    )
                except sqlite3.IntegrityError as exc:
                    self._conn.rollback()
                    raise ServerStoreError(409, "duplicate_job_id", f"Job '{job_id}' already exists") from exc
                # M24 P2.2 atomic dirty-before-dispatch: same SQLite transaction as job creation.
                self._conn.execute(
                    """
                    UPDATE boards
                    SET dirty_flag = 1,
                        cleanup_state = ?,
                        cleanup_cycle_id = ?,
                        last_cleaned_at = NULL,
                        last_cleanup_job_id = NULL,
                        last_clean_boot_id = NULL,
                        last_clean_serial = NULL,
                        last_clean_usb_path = NULL,
                        last_clean_source = NULL,
                        last_manual_verification_id = NULL,
                        cleanup_error_json = NULL,
                        updated_at = ?
                    WHERE board_id = ?
                    """,
                    (CleanupState.UNKNOWN_DIRTY.value, new_cycle_id, now, board_id),
                )
                self._conn.commit()
            except ServerStoreError:
                raise
            except Exception:
                self._conn.rollback()
                raise
        self.record_job_event(job_id, "user", "queued", f"Queued for board '{board_id}' ({filename})")
        self.audit("user", user["user_id"], "job_submit", "ok", resource_type="job", resource_id=job_id, details={"board_id": board_id, "sha256": sha256, "idempotency_key": idem_key})
        return self.get_remote_job(job_id, viewer=user)

    def create_cleanup_job(
        self,
        *,
        job_id: str,
        user_id: str,
        board_id: str,
        reservation_id: str,
        baseline_id: str,
        cleanup_strategy: str,
        cleanup_cycle_id: str,
        fpga_part: str = "",
    ) -> Dict[str, object]:
        """Create a queued ``job_type='cleanup'`` record bound to ``cleanup_cycle_id`` (M24 P2.1).

        Does not execute hardware cleanup or alter reservation/release flows.
        """
        cid = str(cleanup_cycle_id or "").strip()
        if not cid:
            raise ServerStoreError(400, "missing_cleanup_cycle", "cleanup_cycle_id is required")
        now = _iso(_now_dt())
        idem_key = build_idempotency_key(JobType.CLEANUP.value, board_id, cleanup_cycle_id=cid)
        with self._lock:
            board = self._conn.execute(
                "SELECT board_id, gateway_id, fpga_part, cleanup_cycle_id FROM boards WHERE board_id = ?",
                (board_id,),
            ).fetchone()
            if board is None:
                raise ServerStoreError(404, "board_not_found", f"Board '{board_id}' not found")
            board_cycle = str(board["cleanup_cycle_id"] or "").strip()
            if not board_cycle or board_cycle != cid:
                raise ServerStoreError(
                    409,
                    "cleanup_job_cycle_mismatch",
                    f"Requested cleanup_cycle_id does not match active cycle for board '{board_id}'",
                )
            try:
                self._conn.execute(
                    """
                    INSERT INTO remote_jobs (
                        job_id, user_id, host_id, gateway_id, board_id, reservation_id,
                        filename, bitstream_path, size_bytes, sha256, fpga_part,
                        status, job_type, cleanup_baseline_id, cleanup_strategy,
                        cleanup_cycle_id, idempotency_key, created_at, updated_at
                    ) VALUES (?, ?, NULL, ?, ?, ?, 'cleanup', 'n/a', 0, ?, ?, 'queued', 'cleanup', ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        job_id,
                        user_id,
                        board["gateway_id"],
                        board_id,
                        reservation_id,
                        "0" * 64,
                        fpga_part or str(board["fpga_part"]),
                        baseline_id,
                        cleanup_strategy,
                        cid,
                        idem_key,
                        now,
                        now,
                    ),
                )
                self._conn.commit()
            except sqlite3.IntegrityError as exc:
                raise ServerStoreError(
                    409,
                    "duplicate_cleanup_job",
                    f"A cleanup job already exists for board '{board_id}' cycle '{cid}'",
                ) from exc
        self.record_job_event(job_id, "system", "queued", f"Queued cleanup job ({baseline_id}) for board '{board_id}'")
        self.audit("system", "cleanup-orchestrator", "cleanup_job_create", "ok", resource_type="job", resource_id=job_id, details={"board_id": board_id, "cleanup_cycle_id": cid, "idempotency_key": idem_key})
        with self._lock:
            row = self._conn.execute("SELECT * FROM remote_jobs WHERE job_id = ?", (job_id,)).fetchone()
        return self._job_dict(row)

    def record_job_event(self, job_id: str, actor_type: str, event: str, message: str) -> None:
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO job_events (job_id, timestamp, actor_type, event, message)
                VALUES (?, ?, ?, ?, ?)
                """,
                (job_id, _iso(_now_dt()), _strip_ctrl(actor_type, 32), _strip_ctrl(event, 48), _strip_ctrl(message, 400)),
            )
            self._conn.commit()

    def cancel_remote_job(
        self,
        job_id: str,
        user: Dict[str, object],
        *,
        reason: str = "user_cancelled",
    ) -> Dict[str, object]:
        job = self.get_remote_job(job_id, viewer=user)
        if str(job.get("job_type") or JobType.PROGRAM.value) != JobType.PROGRAM.value:
            raise ServerStoreError(409, "job_not_cancellable", "Cleanup jobs cannot be cancelled via user job cancellation")
        if job["status"] not in PROGRAM_CANCELLABLE_STATUSES:
            raise ServerStoreError(
                409,
                "job_not_cancellable",
                f"Cannot cancel job in status '{job['status']}'; only queued/dispatched/acknowledged jobs may be cancelled",
            )
        clean_reason = _strip_ctrl(reason or "user_cancelled", 120)
        now = _iso(_now_dt())
        cancel_sql = _sql_in(PROGRAM_CANCELLABLE_STATUSES)
        p_cln: List[Dict[str, object]] = []
        p_can: List[Tuple[str, str]] = []
        with self._lock:
            try:
                cur = self._conn.execute(
                    f"""
                    UPDATE remote_jobs
                    SET status = 'cancelled',
                        error_code = 'cancelled',
                        error_message = ?,
                        finished_at = ?,
                        updated_at = ?
                    WHERE job_id = ? AND job_type = 'program' AND status IN ({cancel_sql})
                    """,
                    (clean_reason, now, now, job_id),
                )
                if cur.rowcount != 1:
                    self._conn.rollback()
                    raise ServerStoreError(409, "job_not_cancellable", "Job state changed before cancellation completed")
                # H2: if a reservation was waiting on this dispatched/acknowledged program job, start cleanup now.
                rel_res = self._conn.execute(
                    "SELECT * FROM reservations WHERE board_id = ? AND status = 'releasing' AND pending_cleanup_after_job = 1",
                    (job["board_id"],),
                ).fetchone()
                if rel_res is not None:
                    self._initiate_cleanup_for_reservation_locked(
                        rel_res,
                        close_status=str(rel_res["close_reason"] or "released"),
                        trigger="post_program_cancel",
                        actor_id=str(user["user_id"]),
                        now_s=now,
                        reject_active_program=False,
                        pending_cleanups=p_cln,
                        pending_cancels=p_can,
                    )
                self._conn.commit()
                self._publish_pending_locked(p_cln, p_can)
            except Exception:
                self._conn.rollback()
                raise
        self.record_job_event(job_id, "user", "cancelled", f"Cancelled: {clean_reason}")
        self.audit("user", user["user_id"], "job_cancel", "ok", resource_type="job", resource_id=job_id, details={"reason": clean_reason})
        return self.get_remote_job(job_id, viewer=user)

    def get_remote_job_logs(self, job_id: str, *, viewer: Dict[str, object]) -> Dict[str, object]:
        job = self.get_remote_job(job_id, viewer=viewer)
        with self._lock:
            rows = self._conn.execute(
                "SELECT timestamp, actor_type, event, message FROM job_events WHERE job_id = ? ORDER BY id ASC",
                (job_id,),
            ).fetchall()
        res = job.get("result") if isinstance(job.get("result"), dict) else {}
        prog = res.get("programming") if isinstance(res.get("programming"), dict) else {}
        err = res.get("error") if isinstance(res.get("error"), dict) else None
        return {
            "job_id": job["job_id"],
            "board_id": job["board_id"],
            "status": job["status"],
            "hardware_test_status": job["hardware_test_status"],
            "return_code": job["return_code"],
            "duration_ms": res.get("duration_ms"),
            "verification_scope": res.get("verification_scope"),
            "stdout": prog.get("stdout", ""),
            "stderr": prog.get("stderr", ""),
            "timed_out": bool(prog.get("timed_out", False)),
            "error": err or ({"code": job["error_code"], "message": job["error_message"]} if job["error_code"] else None),
            "events": [dict(r) for r in rows],
        }

    def record_hardware_confirmation(
        self,
        job_id: str,
        user: Dict[str, object],
        *,
        hw_status: str,
        note: str = "",
    ) -> Dict[str, object]:
        job = self.get_remote_job(job_id, viewer=user)
        if job["status"] != "programmed":
            raise ServerStoreError(
                409,
                "job_not_programmed",
                f"Hardware confirmation requires job status 'programmed' (current: '{job['status']}')",
            )
        clean_status = (hw_status or "").strip()
        if clean_status not in ("passed_user_visual_confirmation", "hardware_test_failed"):
            raise ServerStoreError(
                400,
                "invalid_hardware_status",
                "status must be 'passed_user_visual_confirmation' or 'hardware_test_failed'",
            )
        clean_note = _strip_ctrl(note or "", 200)
        now = _iso(_now_dt())
        with self._lock:
            self._conn.execute(
                "UPDATE remote_jobs SET hardware_test_status = ?, updated_at = ? WHERE job_id = ?",
                (clean_status, now, job_id),
            )
            self._conn.commit()
        msg = f"Operator marked hardware status '{clean_status}'" + (f": {clean_note}" if clean_note else "")
        self.record_job_event(job_id, "user", "hardware_confirm", msg)
        self.audit(
            "user",
            user["user_id"],
            "job_hardware_confirm",
            "ok",
            resource_type="job",
            resource_id=job_id,
            details={"hardware_test_status": clean_status, "note": clean_note},
        )
        return self.get_remote_job(job_id, viewer=user)

    def _job_dict(self, row: sqlite3.Row, *, include_path: bool = False) -> Dict[str, object]:
        keys = set(row.keys())
        d = {
            "job_id": row["job_id"],
            "user_id": row["user_id"],
            "host_id": row["host_id"],
            "gateway_id": row["gateway_id"],
            "board_id": row["board_id"],
            "reservation_id": row["reservation_id"],
            "filename": row["filename"],
            "size_bytes": row["size_bytes"],
            "sha256": row["sha256"],
            "fpga_part": row["fpga_part"],
            "status": row["status"],
            "job_type": row["job_type"] if "job_type" in keys else JobType.PROGRAM.value,
            "idempotency_key": row["idempotency_key"] if "idempotency_key" in keys else None,
            "cleanup_baseline_id": row["cleanup_baseline_id"] if "cleanup_baseline_id" in keys else None,
            "cleanup_strategy": row["cleanup_strategy"] if "cleanup_strategy" in keys else None,
            "cleanup_cycle_id": row["cleanup_cycle_id"] if "cleanup_cycle_id" in keys else None,
            "dispatched_at": row["dispatched_at"] if "dispatched_at" in keys else None,
            "acknowledged_at": row["acknowledged_at"] if "acknowledged_at" in keys else None,
            "started_at": row["started_at"] if "started_at" in keys else None,
            "gateway_boot_id": row["gateway_boot_id"] if "gateway_boot_id" in keys else None,
            "dispatch_attempt_count": int(row["dispatch_attempt_count"] or 0) if "dispatch_attempt_count" in keys else 0,
            "hardware_test_status": row["hardware_test_status"],
            "return_code": row["return_code"],
            "error_code": row["error_code"],
            "error_message": row["error_message"],
            "result": json.loads(row["result_json"]) if row["result_json"] else None,
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
            "finished_at": row["finished_at"],
            "bitstream_purged_at": row["bitstream_purged_at"] if "bitstream_purged_at" in keys else None,
            "project_id": row["project_id"] if "project_id" in keys else None,
            "artifact_id": row["artifact_id"] if "artifact_id" in keys else None,
        }
        if include_path:
            d["bitstream_path"] = row["bitstream_path"]
        return d

    def get_remote_job(self, job_id: str, *, viewer: Dict[str, object]) -> Dict[str, object]:
        with self._lock:
            row = self._conn.execute("SELECT * FROM remote_jobs WHERE job_id = ?", (job_id,)).fetchone()
        if row is None:
            raise ServerStoreError(404, "job_not_found", f"Job '{job_id}' not found")
        if viewer["role"] != "admin" and row["user_id"] != viewer["user_id"]:
            raise ServerStoreError(403, "forbidden", "You do not have access to this job")
        return self._job_dict(row)

    def get_job_for_gateway(self, job_id: str, gateway_id: str) -> Dict[str, object]:
        with self._lock:
            row = self._conn.execute("SELECT * FROM remote_jobs WHERE job_id = ?", (job_id,)).fetchone()
        if row is None or row["gateway_id"] != gateway_id:
            raise ServerStoreError(404, "job_not_found", f"Assigned job '{job_id}' not found for gateway")
        return self._job_dict(row, include_path=True)

    def list_remote_jobs(self, viewer: Dict[str, object], *, limit: int = 50) -> List[Dict[str, object]]:
        lim = max(1, min(int(limit), 200))
        with self._lock:
            if viewer["role"] == "admin":
                rows = self._conn.execute("SELECT * FROM remote_jobs ORDER BY rowid DESC LIMIT ?", (lim,)).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM remote_jobs WHERE user_id = ? ORDER BY rowid DESC LIMIT ?",
                    (viewer["user_id"], lim),
                ).fetchall()
        return [self._job_dict(r) for r in rows]

    def mark_job_dispatched(
        self,
        job_id: str,
        gateway_id: str,
        *,
        gateway_boot_id: Optional[str] = None,
    ) -> Dict[str, object]:
        """Atomically transition ``queued -> dispatched`` before putting a command on the wire.

        Prevents concurrent/duplicate dispatches for the same ``job_id``.
        """
        now = _iso(_now_dt())
        if gateway_boot_id is not None and not _is_valid_raw_boot_id(gateway_boot_id):
            return {"transitioned": False, "reason": "invalid_gateway_boot_id", "status": None, "job": None}
        clean_boot = gateway_boot_id if gateway_boot_id is not None else None
        with self._lock:
            row = self._conn.execute("SELECT * FROM remote_jobs WHERE job_id = ?", (job_id,)).fetchone()
            if row is None or row["gateway_id"] != gateway_id:
                return {"transitioned": False, "reason": "job_not_found", "status": None, "job": None}
            jt = str(row["job_type"] or JobType.PROGRAM.value)
            cur_st = str(row["status"])
            if cur_st != "queued" or not is_valid_job_transition(jt, cur_st, "dispatched"):
                return {
                    "transitioned": False,
                    "reason": "already_dispatched" if cur_st != "queued" else "invalid_transition",
                    "status": cur_st,
                    "job": self._job_dict(row),
                }
            # F7: DB-layer guard preventing dispatch while startup-reconciling, recovery-blocked (program),
            # or locked in quarantined/cleanup_failed (cleanup).
            brow = self._conn.execute(
                "SELECT cleanup_cycle_id, cleanup_state, reconciliation_state, recovery_blocked FROM boards WHERE board_id = ?",
                (row["board_id"],),
            ).fetchone()
            if brow is not None and str(brow["reconciliation_state"] or "done").strip().lower() == "pending":
                return {
                    "transitioned": False,
                    "reason": "startup_reconciling",
                    "status": cur_st,
                    "job": self._job_dict(row),
                }
            if jt == JobType.PROGRAM.value and brow is not None and bool(brow["recovery_blocked"]):
                return {
                    "transitioned": False,
                    "reason": "recovery_blocked",
                    "status": cur_st,
                    "job": self._job_dict(row),
                }
            # Ensure cleanup job still matches its board's active cleanup_cycle_id and is not locked before dispatch.
            if jt == JobType.CLEANUP.value:
                b_state = str(brow["cleanup_state"] or CleanupState.UNKNOWN_DIRTY.value).strip().lower() if brow else ""
                if b_state in (CleanupState.QUARANTINED.value, CleanupState.CLEANUP_FAILED.value):
                    return {
                        "transitioned": False,
                        "reason": "board_locked",
                        "status": cur_st,
                        "job": self._job_dict(row),
                    }
                b_cyc = str(brow["cleanup_cycle_id"] or "").strip() if brow else ""
                j_cyc = str(row["cleanup_cycle_id"] or "").strip()
                if not b_cyc or not j_cyc or b_cyc != j_cyc:
                    return {
                        "transitioned": False,
                        "reason": "cleanup_cycle_mismatch",
                        "status": cur_st,
                        "job": self._job_dict(row),
                    }
            if clean_boot is None:
                gw_row = self._conn.execute(
                    "SELECT active_boot_id FROM gateways WHERE gateway_id = ?",
                    (gateway_id,),
                ).fetchone()
                if gw_row and gw_row["active_boot_id"] is not None:
                    cand_boot = gw_row["active_boot_id"]
                    if not _is_valid_raw_boot_id(cand_boot):
                        return {"transitioned": False, "reason": "invalid_gateway_boot_id", "status": cur_st, "job": self._job_dict(row)}
                    clean_boot = cand_boot
            cur = self._conn.execute(
                """
                UPDATE remote_jobs
                SET status = 'dispatched',
                    dispatched_at = ?,
                    gateway_boot_id = ?,
                    dispatch_attempt_count = COALESCE(dispatch_attempt_count, 0) + 1,
                    updated_at = ?
                WHERE job_id = ? AND gateway_id = ? AND status = 'queued'
                """,
                (now, clean_boot, now, job_id, gateway_id),
            )
            self._conn.commit()
            updated = self._conn.execute("SELECT * FROM remote_jobs WHERE job_id = ?", (job_id,)).fetchone()
        if cur.rowcount != 1:
            return {
                "transitioned": False,
                "reason": "concurrent_dispatch",
                "status": str(updated["status"]) if updated else None,
                "job": self._job_dict(updated) if updated else None,
            }
        self.record_job_event(job_id, "server", "dispatched", f"Dispatched to gateway '{gateway_id}'")
        return {"transitioned": True, "reason": "ok", "status": "dispatched", "job": self._job_dict(updated)}

    def interrupt_job(
        self,
        job_id: str,
        *,
        error_code: str,
        error_message: str,
        actor_id: str = "system",
    ) -> bool:
        """Transition any non-terminal job to ``interrupted`` (never back to ``queued``)."""
        now = _iso(_now_dt())
        clean_code = _strip_ctrl(error_code, 64)
        clean_msg = _strip_ctrl(error_message, 300)
        p_cln: List[Dict[str, object]] = []
        p_can: List[Tuple[str, str]] = []
        with self._lock:
            try:
                row = self._conn.execute(
                    "SELECT job_id, board_id, job_type, status FROM remote_jobs WHERE job_id = ?",
                    (job_id,),
                ).fetchone()
                if row is None:
                    return False
                jt = str(row["job_type"] or JobType.PROGRAM.value)
                cur_st = str(row["status"])
                if not is_valid_job_transition(jt, cur_st, "interrupted"):
                    return False
                self._conn.execute(
                    """
                    UPDATE remote_jobs
                    SET status = 'interrupted', error_code = ?, error_message = ?,
                        finished_at = ?, updated_at = ?
                    WHERE job_id = ? AND status = ?
                    """,
                    (clean_code, clean_msg, now, now, job_id, cur_st),
                )
                if jt == JobType.PROGRAM.value:
                    self._conn.execute(
                        "UPDATE boards SET programming_state = 'idle', updated_at = ? WHERE board_id = ?",
                        (now, row["board_id"]),
                    )
                    rel_res = self._conn.execute(
                        "SELECT * FROM reservations WHERE board_id = ? AND status = 'releasing' AND pending_cleanup_after_job = 1",
                        (row["board_id"],),
                    ).fetchone()
                    if rel_res is not None:
                        self._initiate_cleanup_for_reservation_locked(
                            rel_res,
                            close_status=str(rel_res["close_reason"] or "released"),
                            trigger="post_program_interrupt",
                            actor_id=actor_id,
                            now_s=now,
                            reject_active_program=False,
                            pending_cleanups=p_cln,
                            pending_cancels=p_can,
                        )
                elif jt == JobType.CLEANUP.value:
                    self._quarantine_board_locked(
                        str(row["board_id"]),
                        error_code=clean_code,
                        error_message=clean_msg,
                        now_s=now,
                        close_reservation=True,
                    )
                self._conn.commit()
                self._publish_pending_locked(p_cln, p_can)
            except Exception:
                self._conn.rollback()
                raise
        self.record_job_event(job_id, "system", "interrupted", f"{clean_code}: {clean_msg}")
        self.audit("system", actor_id, "job_interrupted", "error", resource_type="job", resource_id=job_id, details={"code": clean_code})
        return True

    def acknowledge_job_from_gateway(
        self,
        gateway_id: str,
        job_id: str,
        *,
        idempotency_key: str,
        board_id: Optional[str] = None,
        cleanup_cycle_id: Optional[str] = None,
        gateway_boot_id: Optional[str] = None,
        duplicate: bool = False,
    ) -> Dict[str, object]:
        """Validate and durably record gateway ``job_ack`` without re-executing or regressing state."""
        now = _iso(_now_dt())
        clean_key = str(idempotency_key or "").strip()
        clean_boot = _strip_ctrl(str(gateway_boot_id), 64) if gateway_boot_id else None
        with self._lock:
            row = self._conn.execute("SELECT * FROM remote_jobs WHERE job_id = ?", (job_id,)).fetchone()
            if row is None or row["gateway_id"] != gateway_id:
                self.audit("gateway", gateway_id, "job_ack_rejected", "denied", resource_type="job", resource_id=job_id, details={"reason": "gateway_or_job_mismatch"})
                return {"accepted": False, "transitioned": False, "reason": "gateway_or_job_mismatch", "status": None}
            jt = str(row["job_type"] or JobType.PROGRAM.value)
            cur_st = str(row["status"])
            expected_key = str(row["idempotency_key"] or "").strip()
            if not clean_key or clean_key != expected_key:
                self.audit("gateway", gateway_id, "job_ack_rejected", "denied", resource_type="job", resource_id=job_id, details={"reason": "idempotency_key_mismatch"})
                return {"accepted": False, "transitioned": False, "reason": "idempotency_key_mismatch", "status": cur_st}
            if board_id is not None and str(board_id).strip() != str(row["board_id"]):
                self.audit("gateway", gateway_id, "job_ack_rejected", "denied", resource_type="job", resource_id=job_id, details={"reason": "board_mismatch"})
                return {"accepted": False, "transitioned": False, "reason": "board_mismatch", "status": cur_st}
            if jt == JobType.CLEANUP.value:
                expected_cyc = str(row["cleanup_cycle_id"] or "").strip()
                got_cyc = str(cleanup_cycle_id or "").strip()
                if not expected_cyc or got_cyc != expected_cyc:
                    self.audit("gateway", gateway_id, "job_ack_rejected", "denied", resource_type="job", resource_id=job_id, details={"reason": "cleanup_cycle_mismatch"})
                    return {"accepted": False, "transitioned": False, "reason": "cleanup_cycle_mismatch", "status": cur_st}
            if cur_st == "dispatched" and is_valid_job_transition(jt, cur_st, "acknowledged"):
                self._conn.execute(
                    """
                    UPDATE remote_jobs
                    SET status = 'acknowledged',
                        acknowledged_at = ?,
                        gateway_boot_id = COALESCE(gateway_boot_id, ?),
                        updated_at = ?
                    WHERE job_id = ? AND status = 'dispatched'
                    """,
                    (now, clean_boot, now, job_id),
                )
                self._conn.commit()
                self.record_job_event(job_id, "gateway", "acknowledged", "Gateway durably acknowledged job")
                return {"accepted": True, "transitioned": True, "reason": "ok", "status": "acknowledged"}
            if is_terminal_job_status(jt, cur_st):
                self.audit("gateway", gateway_id, "job_ack_late_after_terminal", "ok", resource_type="job", resource_id=job_id, details={"status": cur_st, "duplicate": bool(duplicate)})
                return {"accepted": False, "transitioned": False, "reason": "late_ack_after_terminal", "status": cur_st}
            # Duplicate ACK while already acknowledged/running — idempotent no-op.
            self.audit("gateway", gateway_id, "job_ack_duplicate", "ok", resource_type="job", resource_id=job_id, details={"status": cur_st, "duplicate": bool(duplicate)})
            return {"accepted": True, "transitioned": False, "reason": "duplicate_ack", "status": cur_st}

    def expire_unacked_dispatches(
        self,
        timeout_seconds: Optional[int] = None,
        *,
        now_dt: Optional[datetime] = None,
    ) -> List[str]:
        """Interrupt ``dispatched`` jobs missing ``job_ack`` past ``dispatch_ack_timeout_seconds`` (default 15s)."""
        now = now_dt or _now_dt()
        if timeout_seconds is None:
            settings = self.get_platform_settings()
            timeout = int(settings.get("dispatch_ack_timeout_seconds", DEFAULT_DISPATCH_ACK_TIMEOUT_SECONDS))
        else:
            timeout = int(timeout_seconds)
        cutoff = now - timedelta(seconds=timeout)
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT job_id, dispatched_at FROM remote_jobs
                WHERE status = 'dispatched' AND acknowledged_at IS NULL AND dispatched_at IS NOT NULL
                """
            ).fetchall()
        expired_ids: List[str] = []
        for r in rows:
            dt = _parse_iso(r["dispatched_at"])
            if dt is None:
                continue
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            if dt <= cutoff:
                if self.interrupt_job(
                    str(r["job_id"]),
                    error_code="dispatch_ack_timeout",
                    error_message=f"No gateway job_ack received within {timeout}s; execution state uncertain",
                    actor_id="ack-timeout-sweep",
                ):
                    expired_ids.append(str(r["job_id"]))
        return expired_ids

    def recover_interrupted_jobs_on_startup(self) -> Dict[str, object]:
        """Atomic M24 P2.3a central-server startup recovery (fail-closed, zero dispatch)."""
        now = _iso(_now_dt())
        inflight_sql = _sql_in(ALL_INFLIGHT_JOB_STATUSES)
        cancelled_queued: List[str] = []
        failed_queued_cleanup: List[str] = []
        anomalous_queued: List[str] = []
        interrupted_jobs: List[str] = []
        quarantined_boards: List[str] = []
        pending_boards: List[str] = []
        done_boards: List[str] = []
        recovery_blocked_boards: List[str] = []
        orphan_programming_boards: List[str] = []
        with self._lock:
            try:
                q_rows = self._conn.execute(
                    "SELECT job_id, board_id, job_type FROM remote_jobs WHERE status = 'queued' AND dispatched_at IS NULL"
                ).fetchall()
                for r in q_rows:
                    jid = str(r["job_id"])
                    bid = str(r["board_id"])
                    jt = str(r["job_type"] or JobType.PROGRAM.value)
                    if jt == JobType.CLEANUP.value:
                        self._conn.execute(
                            """
                            UPDATE remote_jobs
                            SET status = 'failed', error_code = 'server_restarted_before_dispatch',
                                error_message = 'Server restarted before cleanup job was dispatched',
                                finished_at = ?, updated_at = ?
                            WHERE job_id = ?
                            """,
                            (now, now, jid),
                        )
                        self._quarantine_board_locked(
                            bid,
                            error_code="server_restarted_before_dispatch",
                            error_message="Server restarted before cleanup job was dispatched",
                            now_s=now,
                            close_reservation=True,
                            set_reconciled_done=True,
                        )
                        if bid not in quarantined_boards:
                            quarantined_boards.append(bid)
                        failed_queued_cleanup.append(jid)
                    else:
                        self._conn.execute(
                            """
                            UPDATE remote_jobs
                            SET status = 'cancelled', error_code = 'server_restarted_before_dispatch',
                                error_message = 'Server restarted before job was dispatched',
                                finished_at = ?, updated_at = ?
                            WHERE job_id = ?
                            """,
                            (now, now, jid),
                        )
                        cancelled_queued.append(jid)

                # F6: also interrupt anomalous status='queued' rows that already have dispatched_at set.
                inf_rows = self._conn.execute(
                    f"""
                    SELECT job_id, board_id, job_type, status FROM remote_jobs
                    WHERE status IN ({inflight_sql}) OR (status = 'queued' AND dispatched_at IS NOT NULL)
                    """
                ).fetchall()
                for r in inf_rows:
                    jid = str(r["job_id"])
                    bid = str(r["board_id"])
                    jt = str(r["job_type"] or JobType.PROGRAM.value)
                    is_anom_q = str(r["status"]) == "queued"
                    if is_anom_q:
                        err_code = "server_restarted_anomalous_queued"
                        err_msg = "Server restarted with anomalous queued job that already had dispatched_at set"
                        anomalous_queued.append(jid)
                    elif jt == JobType.CLEANUP.value:
                        err_code = "server_restarted_during_cleanup"
                        err_msg = "Server restarted while job was dispatched or executing; state uncertain"
                    else:
                        err_code = "server_restarted_uncertain"
                        err_msg = "Server restarted while job was dispatched or executing; state uncertain"
                    self._conn.execute(
                        """
                        UPDATE remote_jobs
                        SET status = 'interrupted', error_code = ?,
                            error_message = ?,
                            finished_at = ?, updated_at = ?
                        WHERE job_id = ?
                        """,
                        (err_code, err_msg, now, now, jid),
                    )
                    if jt == JobType.PROGRAM.value:
                        self._conn.execute(
                            "UPDATE boards SET programming_state = 'idle', updated_at = ? WHERE board_id = ?",
                            (now, bid),
                        )
                        brow = self._conn.execute("SELECT * FROM boards WHERE board_id = ?", (bid,)).fetchone()
                        rel_wait = self._conn.execute(
                            "SELECT 1 FROM reservations WHERE board_id = ? AND status = 'releasing' AND pending_cleanup_after_job = 1",
                            (bid,),
                        ).fetchone()
                        if brow is not None and (self._is_spi_flash_board_locked(brow) or rel_wait is not None):
                            self._quarantine_board_locked(
                                bid,
                                error_code=err_code,
                                error_message="Server restarted during non-volatile or deferred-cleanup programming job",
                                now_s=now,
                                close_reservation=True,
                                set_reconciled_done=True,
                            )
                            if bid not in quarantined_boards:
                                quarantined_boards.append(bid)
                        elif brow is not None and str(brow["cleanup_state"] or "").lower() not in (
                            CleanupState.QUARANTINED.value,
                            CleanupState.CLEANUP_FAILED.value,
                        ) and not bool(brow["maintenance_mode"]):
                            self._mark_recovery_blocked_locked(
                                bid,
                                reason="Server restarted while programming job execution was uncertain",
                                now_s=now,
                                set_done=False,
                            )
                            if bid not in recovery_blocked_boards:
                                recovery_blocked_boards.append(bid)
                    else:
                        self._quarantine_board_locked(
                            bid,
                            error_code=err_code,
                            error_message="Server restarted while cleanup job was dispatched or executing",
                            now_s=now,
                            close_reservation=True,
                            set_reconciled_done=True,
                        )
                        if bid not in quarantined_boards:
                            quarantined_boards.append(bid)
                    interrupted_jobs.append(jid)

                # F6: clear and fail-close orphaned boards left with programming_state='programming'.
                orphan_rows = self._conn.execute(
                    "SELECT * FROM boards WHERE programming_state = 'programming'"
                ).fetchall()
                for ob in orphan_rows:
                    bid = str(ob["board_id"])
                    self._conn.execute(
                        "UPDATE boards SET programming_state = 'idle', updated_at = ? WHERE board_id = ?",
                        (now, bid),
                    )
                    rel_wait = self._conn.execute(
                        "SELECT 1 FROM reservations WHERE board_id = ? AND status = 'releasing' AND pending_cleanup_after_job = 1",
                        (bid,),
                    ).fetchone()
                    if self._is_spi_flash_board_locked(ob) or rel_wait is not None:
                        self._quarantine_board_locked(
                            bid,
                            error_code="server_restarted_orphan_programming",
                            error_message="Server restarted with orphaned programming_state='programming'",
                            now_s=now,
                            close_reservation=True,
                            set_reconciled_done=True,
                        )
                        if bid not in quarantined_boards:
                            quarantined_boards.append(bid)
                    elif str(ob["cleanup_state"] or "").lower() not in (
                        CleanupState.QUARANTINED.value,
                        CleanupState.CLEANUP_FAILED.value,
                    ) and not bool(ob["maintenance_mode"]):
                        self._mark_recovery_blocked_locked(
                            bid,
                            reason="Server restarted with orphaned programming_state='programming'",
                            now_s=now,
                            set_done=False,
                        )
                        if bid not in recovery_blocked_boards:
                            recovery_blocked_boards.append(bid)
                    orphan_programming_boards.append(bid)

                # Settle any remaining releasing reservations waiting on vanished/terminal jobs.
                stale_rel = self._conn.execute(
                    "SELECT board_id FROM reservations WHERE status = 'releasing' AND pending_cleanup_after_job = 1"
                ).fetchall()
                for sr in stale_rel:
                    bid = str(sr["board_id"])
                    self._quarantine_board_locked(
                        bid,
                        error_code="server_restarted_releasing",
                        error_message="Server restarted while reservation awaited deferred cleanup",
                        now_s=now,
                        close_reservation=True,
                        set_reconciled_done=True,
                    )
                    if bid not in quarantined_boards:
                        quarantined_boards.append(bid)

                # Immediate settlement of quarantined, failed, and maintenance-locked boards;
                # only eligible boards enter reconciliation_state='pending'.
                all_boards = self._conn.execute(
                    "SELECT board_id, cleanup_state, maintenance_mode FROM boards"
                ).fetchall()
                for br in all_boards:
                    bid = str(br["board_id"])
                    cs = str(br["cleanup_state"] or CleanupState.UNKNOWN_DIRTY.value).strip().lower()
                    mm = bool(br["maintenance_mode"])
                    if cs in (CleanupState.QUARANTINED.value, CleanupState.CLEANUP_FAILED.value) or mm or bid in quarantined_boards:
                        self._conn.execute(
                            "UPDATE boards SET reconciliation_state = 'done', updated_at = ? WHERE board_id = ?",
                            (now, bid),
                        )
                        done_boards.append(bid)
                    else:
                        self._conn.execute(
                            "UPDATE boards SET reconciliation_state = 'pending', updated_at = ? WHERE board_id = ?",
                            (now, bid),
                        )
                        pending_boards.append(bid)

                self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise

        for jid in interrupted_jobs:
            self.record_job_event(jid, "system", "interrupted", "Server restarted while job execution was uncertain")
            self.audit("system", "startup-recovery", "job_interrupted", "error", resource_type="job", resource_id=jid, details={"reason": "server_restarted"})
        for jid in anomalous_queued:
            self.audit("system", "startup-recovery", "job_anomalous_queued_interrupted", "error", resource_type="job", resource_id=jid)
        for bid in orphan_programming_boards:
            self.audit("system", "startup-recovery", "orphan_programming_state_recovered", "warn", resource_type="board", resource_id=bid)
        for bid in quarantined_boards:
            self.audit("system", "startup-recovery", "board_quarantined_on_startup", "error", resource_type="board", resource_id=bid)
        for bid in recovery_blocked_boards:
            self.audit("system", "startup-recovery", "board_marked_recovery_blocked", "warn", resource_type="board", resource_id=bid, details={"phase": "startup_recovery"})
        self.audit(
            "system",
            "startup-recovery",
            "jobs_reconciled",
            "ok",
            details={
                "cancelled_queued": len(cancelled_queued),
                "failed_queued_cleanup": len(failed_queued_cleanup),
                "anomalous_queued": len(anomalous_queued),
                "orphan_programming_boards": len(orphan_programming_boards),
                "interrupted": len(interrupted_jobs),
                "quarantined_boards": len(quarantined_boards),
                "pending_boards": len(pending_boards),
                "done_boards": len(done_boards),
            },
        )
        return {
            "cancelled_queued": cancelled_queued,
            "failed_queued_cleanup": failed_queued_cleanup,
            "anomalous_queued": anomalous_queued,
            "orphan_programming_boards": orphan_programming_boards,
            "interrupted": interrupted_jobs,
            "quarantined_boards": quarantined_boards,
            "pending_boards": pending_boards,
            "done_boards": done_boards,
        }

    def count_pending_reconciliation_boards(self) -> int:
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) FROM boards WHERE reconciliation_state = 'pending'"
            ).fetchone()
            return int(row[0]) if row else 0

    def _gateway_supports_continuity_mirror(self, gateway_id: str) -> bool:
        """Return True iff the gateway explicitly advertised exact string ``'continuity_mirror'``."""
        with self._lock:
            row = self._conn.execute(
                "SELECT capabilities_json FROM gateways WHERE gateway_id = ?",
                (gateway_id,),
            ).fetchone()
        if row is None or not row["capabilities_json"]:
            return False
        try:
            caps = json.loads(row["capabilities_json"])
        except (TypeError, json.JSONDecodeError):
            return False
        feats = caps.get("features") if isinstance(caps, dict) else None
        return isinstance(feats, list) and any(isinstance(x, str) and x == "continuity_mirror" for x in feats)

    def get_job_ack_metadata(self, gateway_id: str, job_id: str) -> Optional[Dict[str, object]]:
        """Build authoritative enriched ``job_result_ack`` strictly for owned terminal jobs."""
        with self._lock:
            row = self._conn.execute(
                """
                SELECT job_id, gateway_id, job_type, status, idempotency_key, cleanup_cycle_id
                FROM remote_jobs WHERE job_id = ?
                """,
                (job_id,),
            ).fetchone()
        if row is None or str(row["gateway_id"]) != str(gateway_id):
            return None
        jt = str(row["job_type"] or JobType.PROGRAM.value)
        st = str(row["status"] or "")
        if not is_terminal_job_status(jt, st):
            return None
        ikey = str(row["idempotency_key"] or "")
        if not ikey:
            return None
        msg: Dict[str, object] = {
            "type": "job_result_ack",
            "job_id": str(row["job_id"]),
            "idempotency_key": ikey,
            "status": st,
        }
        if jt == JobType.CLEANUP.value and row["cleanup_cycle_id"]:
            msg["cleanup_cycle_id"] = str(row["cleanup_cycle_id"])
        return msg

    def reconcile_boards_for_gateway(
        self,
        gateway_id: str,
        *,
        gateway_boot_id: Optional[str] = None,
        reported_boards: Optional[List[Dict[str, object]]] = None,
        board_continuity: Optional[Dict[str, object]] = None,
        job_reconcile: Optional[Dict[str, object]] = None,
    ) -> Dict[str, object]:
        """M24 P2.3b five-check continuity reconciliation (falls back to P2.3a without capability).

        Evaluates both ``reconciliation_state='pending'`` boards (server restart) and
        previously-clean boards (gateway-only restart) owned by ``gateway_id``.
        """
        supports_mirror = self._gateway_supports_continuity_mirror(gateway_id)
        if not supports_mirror:
            return self.reconcile_boards_for_gateway_p23a(gateway_id)

        now_s = _iso(_now_dt())
        rep_by_id: Dict[str, Dict[str, object]] = {}
        for rb in reported_boards or []:
            if isinstance(rb, dict) and isinstance(rb.get("board_id"), str) and SAFE_ID_RE.match(rb["board_id"]):
                rep_by_id[rb["board_id"]] = rb
        cont_map = board_continuity if isinstance(board_continuity, dict) else {}
        jr = job_reconcile if isinstance(job_reconcile, dict) else {}
        job_issues_raw = jr.get("job_continuity_issues")
        job_issues: Dict[str, List[str]] = job_issues_raw if isinstance(job_issues_raw, dict) else {}
        rec_boards = set(jr.get("recovered_board_ids") or ())
        act_boards = set(jr.get("active_board_ids") or ())
        replayed_clean_raw = jr.get("replayed_clean_job_ids")
        replayed_clean_jobs: Dict[str, str] = (
            replayed_clean_raw if isinstance(replayed_clean_raw, dict) else {}
        )
        ack_job_id_set = set(jr.get("ack_job_ids") or ())
        boot_param_valid = _is_valid_raw_boot_id(gateway_boot_id)
        term_sql = _sql_in(ALL_TERMINAL_JOB_STATUSES)

        results: Dict[str, object] = {}
        preserved_ids: List[str] = []
        failed_entries: List[Tuple[str, List[str]]] = []

        with self._lock:
            try:
                rows = self._conn.execute(
                    """
                    SELECT * FROM boards
                    WHERE gateway_id = ?
                      AND (
                          reconciliation_state = 'pending'
                          OR cleanup_state = 'idle'
                          OR dirty_flag = 0
                          OR last_clean_boot_id IS NOT NULL
                      )
                    """,
                    (gateway_id,),
                ).fetchall()
                for br in rows:
                    bid = str(br["board_id"])
                    cs = str(br["cleanup_state"] or CleanupState.UNKNOWN_DIRTY.value).strip().lower()
                    mm = bool(br["maintenance_mode"])
                    # Locked boards stay strictly untouched (never cleared by reconciliation).
                    if cs in (CleanupState.QUARANTINED.value, CleanupState.CLEANUP_FAILED.value) or mm:
                        self._conn.execute(
                            "UPDATE boards SET reconciliation_state = 'done', updated_at = ? WHERE board_id = ? AND reconciliation_state = 'pending'",
                            (now_s, bid),
                        )
                        results[bid] = {
                            "outcome": "quarantined" if cs in (CleanupState.QUARANTINED.value, CleanupState.CLEANUP_FAILED.value) else "maintenance",
                            "checks": None,
                        }
                        continue

                    mirror = cont_map.get(bid)
                    mirror_dict = mirror if isinstance(mirror, dict) else None
                    slot_row = self._conn.execute(
                        "SELECT gateway_id, ftdi_serial, usb_path FROM physical_slots WHERE slot_id = ?",
                        (bid,),
                    ).fetchone()

                    # Check 1: Gateway identity & mirror integrity.
                    gw_id_ok = (
                        str(br["gateway_id"]) == str(gateway_id)
                        and (slot_row is None or str(slot_row["gateway_id"]) == str(gateway_id))
                        and supports_mirror is True
                        and mirror_dict is not None
                        and mirror_dict.get("mirror_present") is True
                        and mirror_dict.get("mirror_valid") is True
                        and type(mirror_dict.get("mirror_version")) is int
                        and mirror_dict.get("mirror_version") == 1
                        and (
                            "gateway_id" not in mirror_dict
                            or mirror_dict.get("gateway_id") == gateway_id
                        )
                    )

                    # Check 2: Board identity (serial-primary, usb_path fallback; no ambiguity).
                    rep = rep_by_id.get(bid)
                    board_id_ok = False
                    if gw_id_ok and rep is not None and mirror_dict is not None:
                        rep_err = rep.get("error_state")
                        rep_ambig = isinstance(rep_err, dict) and rep_err.get("code") == "ambiguous_usb_device"
                        usb_id = rep.get("usb_identity") if isinstance(rep.get("usb_identity"), dict) else {}
                        obs_ser = usb_id.get("ftdi_serial")
                        obs_path = usb_id.get("usb_path")
                        m_obs_ser = mirror_dict.get("observed_ftdi_serial")
                        m_obs_path = mirror_dict.get("observed_usb_path")
                        c_ser = br["last_clean_serial"]
                        c_path = br["last_clean_usb_path"]
                        m_ser = mirror_dict.get("last_clean_serial")
                        m_path = mirror_dict.get("last_clean_usb_path")
                        raw_ids_ok = all(
                            _is_valid_raw_opt(v, 256)
                            for v in (obs_ser, obs_path, m_obs_ser, m_obs_path, c_ser, c_path, m_ser, m_path)
                        )
                        if (
                            rep.get("usb_detected") is True
                            and mirror_dict.get("usb_detected") is True
                            and mirror_dict.get("ambiguous_usb") is False
                            and not rep_ambig
                            and raw_ids_ok
                            and (bool(c_ser) or bool(c_path))
                        ):
                            c_ser_l = str(c_ser).lower() if c_ser else None
                            c_path_l = str(c_path).lower() if c_path else None
                            m_ser_l = str(m_ser).lower() if m_ser else None
                            m_path_l = str(m_path).lower() if m_path else None
                            obs_ser_l = str(obs_ser).lower() if obs_ser else None
                            obs_path_l = str(obs_path).lower() if obs_path else None
                            m_obs_ser_l = str(m_obs_ser).lower() if m_obs_ser else None
                            m_obs_path_l = str(m_obs_path).lower() if m_obs_path else None
                            if c_ser_l:
                                sel_ok = (
                                    m_ser_l == c_ser_l
                                    and obs_ser_l == c_ser_l
                                    and m_obs_ser_l == c_ser_l
                                )
                            else:
                                sel_ok = (
                                    (not m_ser_l)
                                    and m_path_l == c_path_l
                                    and obs_path_l == c_path_l
                                    and m_obs_path_l == c_path_l
                                )
                            pin_ok = True
                            if slot_row is not None:
                                pin_ser = str(slot_row["ftdi_serial"] or "").strip().lower() or None
                                pin_path = str(slot_row["usb_path"] or "").strip().lower() or None
                                if pin_ser:
                                    pin_ok = obs_ser_l == pin_ser
                                elif pin_path:
                                    pin_ok = obs_path_l == pin_path
                            board_id_ok = bool(sel_ok and pin_ok)

                    # Lookup central clean job row for Checks 3 & 4.
                    lcj = br["last_cleanup_job_id"]
                    clean_job_row = (
                        self._conn.execute(
                            """
                            SELECT rowid, job_id, board_id, gateway_id, job_type, status,
                                   cleanup_cycle_id, gateway_boot_id, result_json
                            FROM remote_jobs WHERE job_id = ?
                            """,
                            (str(lcj),),
                        ).fetchone()
                        if _is_valid_raw_token(lcj, 128)
                        else None
                    )

                    # Check 3: Boot continuity (all 5 boot IDs raw-valid and identical).
                    c_boot = br["last_clean_boot_id"]
                    m_clean_boot = mirror_dict.get("last_clean_boot_id") if mirror_dict is not None else None
                    m_boot = mirror_dict.get("mirror_boot_id") if mirror_dict is not None else None
                    j_boot = clean_job_row["gateway_boot_id"] if clean_job_row is not None else None
                    boot_ok = bool(
                        boot_param_valid
                        and _is_valid_raw_boot_id(c_boot)
                        and _is_valid_raw_boot_id(m_clean_boot)
                        and _is_valid_raw_boot_id(m_boot)
                        and _is_valid_raw_boot_id(j_boot)
                        and gateway_boot_id == c_boot == m_clean_boot == m_boot == j_boot
                    )

                    # Check 4: Job continuity (zero active/recovered/post-clean mutating jobs; valid verified clean job).
                    job_ok = False
                    if (
                        mirror_dict is not None
                        and bid not in rec_boards
                        and bid not in act_boards
                        and not job_issues.get(bid)
                        and mirror_dict.get("active_job_id") is None
                        and clean_job_row is not None
                        and _is_valid_raw_token(br["cleanup_cycle_id"], 128)
                        and _is_valid_raw_token(br["last_cleaned_at"], 64)
                    ):
                        cj_ver_ok = False
                        try:
                            cj_res = json.loads(clean_job_row["result_json"]) if clean_job_row["result_json"] else None
                            cj_ver = cj_res.get("verification") if isinstance(cj_res, dict) else None
                            cj_ver_ok = isinstance(cj_ver, dict) and cj_ver.get("verified") is True
                        except (TypeError, json.JSONDecodeError):
                            cj_ver_ok = False
                        cj_matches = (
                            str(clean_job_row["board_id"]) == bid
                            and str(clean_job_row["gateway_id"]) == str(gateway_id)
                            and str(clean_job_row["job_type"] or "") == JobType.CLEANUP.value
                            and str(clean_job_row["status"] or "") == CleanupJobStatus.CLEANED.value
                            and str(clean_job_row["cleanup_cycle_id"] or "") == str(br["cleanup_cycle_id"] or "")
                            and cj_ver_ok
                        )
                        if cj_matches:
                            non_term = self._conn.execute(
                                f"SELECT 1 FROM remote_jobs WHERE board_id = ? AND status NOT IN ({term_sql}) LIMIT 1",
                                (bid,),
                            ).fetchone()
                            post_mut = self._conn.execute(
                                """
                                SELECT 1 FROM remote_jobs
                                WHERE board_id = ? AND job_type = 'program' AND (rowid > ? OR created_at >= ?)
                                LIMIT 1
                                """,
                                (bid, clean_job_row["rowid"], br["last_cleaned_at"]),
                            ).fetchone()
                            post_clean_fail = self._conn.execute(
                                """
                                SELECT 1 FROM remote_jobs
                                WHERE board_id = ?
                                  AND job_type = 'cleanup'
                                  AND job_id != ?
                                  AND status != 'cleaned'
                                  AND (rowid > ? OR created_at >= ?)
                                LIMIT 1
                                """,
                                (bid, clean_job_row["job_id"], clean_job_row["rowid"], br["last_cleaned_at"]),
                            ).fetchone()
                            job_ok = non_term is None and post_mut is None and post_clean_fail is None

                    # Check 5: State consistency (strict literal types; server + mirror agree; passive-safe).
                    state_ok = False
                    if mirror_dict is not None and rep is not None:
                        m_lca = mirror_dict.get("last_cleaned_at")
                        c_lca = br["last_cleaned_at"]
                        m_dt = _parse_aware_utc(m_lca, max_len=64)
                        c_dt = _parse_aware_utc(c_lca, max_len=64)
                        lca_iso_ok = (
                            m_dt is not None
                            and c_dt is not None
                            and abs((m_dt - c_dt).total_seconds()) <= MAX_CONTINUITY_CLOCK_SKEW_SECONDS
                        )
                        rep_err = rep.get("error_state")
                        rep_scan_mode = rep.get("scan_mode")
                        live_ok = (
                            rep.get("programming_state") == "idle"
                            and rep_err is None
                            and (
                                (
                                    rep_scan_mode == "passive"
                                    and rep.get("usb_detected") is True
                                    and rep.get("passive_usb_verified") is True
                                    and mirror_dict.get("ambiguous_usb") is False
                                )
                                or (
                                    rep_scan_mode != "passive"
                                    and rep.get("operational_status") == "operational"
                                    and rep.get("usb_detected") is True
                                )
                            )
                        )
                        state_ok = bool(
                            cs == CleanupState.IDLE.value
                            and br["dirty_flag"] == 0
                            and not bool(br["recovery_blocked"])
                            and not mm
                            and lca_iso_ok
                            and _is_valid_raw_token(br["last_cleanup_job_id"], 128)
                            and _is_valid_raw_token(br["cleanup_cycle_id"], 128)
                            and mirror_dict.get("dirty_flag") is False
                            and mirror_dict.get("cleanup_state") == CleanupState.IDLE.value
                            and (
                                mirror_dict.get("clean_confirmed_by_server") is True
                                or (
                                    mirror_dict.get("clean_confirmed_by_server") is False
                                    and replayed_clean_jobs.get(bid) == br["last_cleanup_job_id"]
                                    and br["last_cleanup_job_id"] in ack_job_id_set
                                )
                            )
                            and mirror_dict.get("cleanup_cycle_id") == br["cleanup_cycle_id"]
                            and mirror_dict.get("last_clean_job_id") == br["last_cleanup_job_id"]
                            and live_ok
                        )

                    checks = {
                        "gateway_identity": gw_id_ok,
                        "board_identity": board_id_ok,
                        "boot_continuity": boot_ok,
                        "job_continuity": job_ok,
                        "state_consistency": state_ok,
                    }
                    if all(checks.values()):
                        self._conn.execute(
                            "UPDATE boards SET reconciliation_state = 'done', updated_at = ? WHERE board_id = ?",
                            (now_s, bid),
                        )
                        results[bid] = {"outcome": "preserved_clean", "checks": checks}
                        preserved_ids.append(bid)
                    else:
                        failed_names = [k for k, v in checks.items() if not v]
                        self._mark_recovery_blocked_locked(
                            bid,
                            reason=f"Continuity check failed: {','.join(failed_names)}",
                            now_s=now_s,
                            set_done=True,
                        )
                        results[bid] = {"outcome": "marked_dirty", "checks": checks, "failed_checks": failed_names}
                        failed_entries.append((bid, failed_names))

                if rows:
                    self._conn.commit()
                rem_row = self._conn.execute(
                    "SELECT COUNT(*) FROM boards WHERE reconciliation_state = 'pending'"
                ).fetchone()
                pending_remaining = int(rem_row[0]) if rem_row else 0
            except Exception:
                self._conn.rollback()
                raise

        for bid in preserved_ids:
            self.audit(
                "system",
                "startup-recovery",
                "board_continuity_preserved",
                "ok",
                resource_type="board",
                resource_id=bid,
                details={"gateway_id": gateway_id},
            )
        for bid, failed_names in failed_entries:
            self.audit(
                "system",
                "startup-recovery",
                "board_continuity_failed",
                "warn",
                resource_type="board",
                resource_id=bid,
                details={"gateway_id": gateway_id, "failed_checks": failed_names},
            )
            self.audit(
                "system",
                "startup-recovery",
                "board_marked_recovery_blocked",
                "warn",
                resource_type="board",
                resource_id=bid,
                details={"phase": "gateway_register_p23b", "gateway_id": gateway_id, "failed_checks": failed_names},
            )
        return {"results": results, "pending_remaining": pending_remaining}

    def reconcile_boards_for_gateway_p23a(self, gateway_id: str) -> Dict[str, object]:
        """P2.3a idempotent CAS board settlement on gateway register.

        Never preserves clean state in P2.3a (gateway continuity mirror is P2.3b).
        """
        now_s = _iso(_now_dt())
        results: Dict[str, str] = {}
        blocked_ids: List[str] = []
        with self._lock:
            try:
                rows = self._conn.execute(
                    """
                    SELECT board_id, cleanup_state, maintenance_mode
                    FROM boards
                    WHERE gateway_id = ? AND reconciliation_state = 'pending'
                    """,
                    (gateway_id,),
                ).fetchall()
                for br in rows:
                    bid = str(br["board_id"])
                    cs = str(br["cleanup_state"] or CleanupState.UNKNOWN_DIRTY.value).strip().lower()
                    mm = bool(br["maintenance_mode"])
                    if cs in (CleanupState.QUARANTINED.value, CleanupState.CLEANUP_FAILED.value) or mm:
                        self._conn.execute(
                            "UPDATE boards SET reconciliation_state = 'done', updated_at = ? WHERE board_id = ? AND reconciliation_state = 'pending'",
                            (now_s, bid),
                        )
                        results[bid] = "quarantined" if cs in (CleanupState.QUARANTINED.value, CleanupState.CLEANUP_FAILED.value) else "maintenance"
                    else:
                        self._mark_recovery_blocked_locked(
                            bid,
                            reason="Server restarted; continuity evidence requires P2.3b verification",
                            now_s=now_s,
                            set_done=True,
                        )
                        results[bid] = "marked_dirty"
                        blocked_ids.append(bid)
                if rows:
                    self._conn.commit()
                rem_row = self._conn.execute(
                    "SELECT COUNT(*) FROM boards WHERE reconciliation_state = 'pending'"
                ).fetchone()
                pending_remaining = int(rem_row[0]) if rem_row else 0
            except Exception:
                self._conn.rollback()
                raise
        for bid in blocked_ids:
            self.audit("system", "startup-recovery", "board_marked_recovery_blocked", "warn", resource_type="board", resource_id=bid, details={"phase": "gateway_register_p23a", "gateway_id": gateway_id})
        return {"results": results, "pending_remaining": pending_remaining}

    def finalize_timed_out_reconciliation(self) -> Dict[str, object]:
        """Atomically settle all remaining ``pending`` boards to recovery-blocked UNKNOWN_DIRTY at timeout."""
        now_s = _iso(_now_dt())
        timed_out_boards: List[str] = []
        preserved_locked: List[str] = []
        with self._lock:
            try:
                rows = self._conn.execute(
                    "SELECT board_id, cleanup_state, maintenance_mode FROM boards WHERE reconciliation_state = 'pending'"
                ).fetchall()
                for br in rows:
                    bid = str(br["board_id"])
                    cs = str(br["cleanup_state"] or CleanupState.UNKNOWN_DIRTY.value).strip().lower()
                    mm = bool(br["maintenance_mode"])
                    if cs in (CleanupState.QUARANTINED.value, CleanupState.CLEANUP_FAILED.value) or mm:
                        self._conn.execute(
                            "UPDATE boards SET reconciliation_state = 'done', updated_at = ? WHERE board_id = ? AND reconciliation_state = 'pending'",
                            (now_s, bid),
                        )
                        preserved_locked.append(bid)
                    else:
                        self._mark_recovery_blocked_locked(
                            bid,
                            reason="Startup reconciliation timed out; board marked recovery-blocked",
                            now_s=now_s,
                            set_done=True,
                        )
                        timed_out_boards.append(bid)
                if rows:
                    self._conn.commit()
            except Exception:
                self._conn.rollback()
                raise
        if timed_out_boards or preserved_locked:
            self.audit(
                "system",
                "startup-recovery",
                "startup_reconciliation_timeout",
                "warn",
                details={"timed_out_boards": timed_out_boards, "preserved_locked": preserved_locked},
            )
        return {"timed_out_boards": timed_out_boards, "preserved_locked": preserved_locked}

    def list_safe_queued_jobs_for_gateway(self, gateway_id: str) -> List[Dict[str, object]]:
        """Return ONLY provably-unsent ``queued`` jobs safe to dispatch on gateway reconnect."""
        with self._lock:
            pend = self._conn.execute(
                "SELECT 1 FROM boards WHERE reconciliation_state = 'pending' LIMIT 1"
            ).fetchone()
            if pend is not None:
                return []
            rows = self._conn.execute(
                """
                SELECT j.*, b.cleanup_cycle_id AS board_cycle_id,
                       b.cleanup_state AS board_cleanup_state,
                       b.recovery_blocked AS board_recovery_blocked,
                       b.reconciliation_state AS board_reconciliation_state
                FROM remote_jobs j
                JOIN boards b ON b.board_id = j.board_id
                WHERE j.gateway_id = ?
                  AND j.status = 'queued'
                  AND j.dispatched_at IS NULL
                ORDER BY j.rowid ASC
                """,
                (gateway_id,),
            ).fetchall()
        safe: List[Dict[str, object]] = []
        for r in rows:
            jt = str(r["job_type"] or JobType.PROGRAM.value)
            b_state = str(r["board_cleanup_state"] or CleanupState.UNKNOWN_DIRTY.value).strip().lower()
            b_rec = str(r["board_reconciliation_state"] or "done").strip().lower()
            b_blk = bool(r["board_recovery_blocked"])
            if b_rec == "pending":
                continue
            if jt == JobType.CLEANUP.value:
                j_cyc = str(r["cleanup_cycle_id"] or "").strip()
                b_cyc = str(r["board_cycle_id"] or "").strip()
                if not j_cyc or not b_cyc or j_cyc != b_cyc or b_state != CleanupState.RELEASE_REQUESTED.value:
                    continue
            else:
                if b_blk or b_state in (
                    CleanupState.RELEASE_REQUESTED.value,
                    CleanupState.CLEANING.value,
                    CleanupState.VERIFYING_CLEAN.value,
                    CleanupState.CLEANUP_FAILED.value,
                    CleanupState.QUARANTINED.value,
                ):
                    continue
            safe.append(self._job_dict(r))
        return safe

    def _gateway_supports_idempotency(self, gateway_id: str) -> bool:
        """Return True iff the gateway explicitly advertised ``features: ['idempotency']``."""
        row = self._conn.execute(
            "SELECT capabilities_json FROM gateways WHERE gateway_id = ?",
            (gateway_id,),
        ).fetchone()
        if row is None or not row["capabilities_json"]:
            return False
        try:
            caps = json.loads(row["capabilities_json"])
        except (TypeError, json.JSONDecodeError):
            return False
        feats = caps.get("features") if isinstance(caps, dict) else None
        return isinstance(feats, list) and ("idempotency" in feats)

    def _validate_job_metadata(
        self,
        row: sqlite3.Row,
        *,
        gateway_id: str,
        idempotency_key: Optional[str],
        board_id: Optional[str],
        cleanup_cycle_id: Optional[str],
        expected_job_type: Optional[str],
        require_identity: bool,
    ) -> Optional[str]:
        """Validate immutable job metadata; return error reason string or ``None`` if valid."""
        if str(row["gateway_id"]) != str(gateway_id):
            return "gateway_mismatch"
        jt = str(row["job_type"] or JobType.PROGRAM.value).strip().lower()
        got_jt = str(expected_job_type or "").strip().lower() if expected_job_type is not None else ""
        if got_jt:
            if got_jt != jt:
                return "job_type_mismatch"
        elif require_identity and jt == JobType.CLEANUP.value:
            return "missing_job_type"
        must_have_id = require_identity or (jt == JobType.CLEANUP.value)
        got_key = str(idempotency_key or "").strip()
        exp_key = str(row["idempotency_key"] or "").strip()
        if must_have_id and not got_key:
            return "missing_idempotency_key"
        if got_key and got_key != exp_key:
            return "idempotency_key_mismatch"
        got_board = str(board_id or "").strip()
        exp_board = str(row["board_id"] or "").strip()
        if must_have_id and not got_board:
            return "missing_board_id"
        if got_board and got_board != exp_board:
            return "board_mismatch"
        if jt == JobType.CLEANUP.value:
            exp_cyc = str(row["cleanup_cycle_id"] or "").strip()
            got_cyc = str(cleanup_cycle_id or "").strip()
            if not exp_cyc or not got_cyc or got_cyc != exp_cyc:
                return "cleanup_cycle_mismatch"
        return None

    def job_terminal_status_and_metadata(
        self,
        gateway_id: str,
        job_id: str,
        *,
        idempotency_key: Optional[str] = None,
        board_id: Optional[str] = None,
        cleanup_cycle_id: Optional[str] = None,
        expected_job_type: Optional[str] = None,
    ) -> Tuple[bool, bool, Optional[str]]:
        """Return ``(is_terminal_owned, metadata_matches, stored_status)`` for strict ``job_result_ack`` checks (F10)."""
        with self._lock:
            row = self._conn.execute(
                "SELECT gateway_id, board_id, job_type, status, idempotency_key, cleanup_cycle_id FROM remote_jobs WHERE job_id = ?",
                (job_id,),
            ).fetchone()
            if row is None or str(row["gateway_id"]) != str(gateway_id):
                return False, False, None
            jt = str(row["job_type"] or JobType.PROGRAM.value)
            stored_st = str(row["status"])
            term = is_terminal_job_status(jt, stored_st)
            req_id = (jt == JobType.CLEANUP.value) or self._gateway_supports_idempotency(gateway_id)
            err = self._validate_job_metadata(
                row,
                gateway_id=gateway_id,
                idempotency_key=idempotency_key,
                board_id=board_id,
                cleanup_cycle_id=cleanup_cycle_id,
                expected_job_type=expected_job_type,
                require_identity=req_id,
            )
            return term, (err is None), stored_st

    def job_matches_immutable_metadata(
        self,
        gateway_id: str,
        job_id: str,
        *,
        idempotency_key: Optional[str] = None,
        board_id: Optional[str] = None,
        cleanup_cycle_id: Optional[str] = None,
        expected_job_type: Optional[str] = None,
    ) -> Tuple[bool, bool]:
        """Return ``(is_terminal_owned, metadata_matches)`` for strict ``job_result_ack`` checks."""
        term, meta_ok, _ = self.job_terminal_status_and_metadata(
            gateway_id,
            job_id,
            idempotency_key=idempotency_key,
            board_id=board_id,
            cleanup_cycle_id=cleanup_cycle_id,
            expected_job_type=expected_job_type,
        )
        return term, meta_ok

    def reconcile_gateway_jobs(
        self,
        gateway_id: str,
        *,
        gateway_boot_id: Optional[str] = None,
        active_jobs: Optional[List[Dict[str, object]]] = None,
        unacked_results: Optional[List[Dict[str, object]]] = None,
        recovered_jobs: Optional[List[Dict[str, object]]] = None,
    ) -> Dict[str, object]:
        """Idempotently reconcile central-server and gateway durable job records on reconnect."""
        boot_invalid = gateway_boot_id is not None and not _is_valid_raw_boot_id(gateway_boot_id)
        clean_boot = gateway_boot_id if (gateway_boot_id is not None and not boot_invalid) else None
        ack_job_ids: List[str] = []
        replayed: List[str] = []
        replayed_clean_job_ids: Dict[str, str] = {}
        kept_active: List[str] = []
        interrupted: List[str] = []
        errors: List[Dict[str, str]] = []
        rejected_job_ids: set[str] = set()
        job_continuity_issues: Dict[str, List[str]] = {}
        recovered_board_ids: set[str] = set()
        active_board_ids: set[str] = set()

        def _note_issue(bid: Optional[str], reason: str) -> None:
            if bid:
                lst = job_continuity_issues.setdefault(str(bid), [])
                if reason not in lst:
                    lst.append(reason)

        if boot_invalid:
            errors.append({"path": "gateway_boot_id", "job_id": "", "reason": "invalid_gateway_boot_id"})
            self.audit("gateway", gateway_id, "reconcile_invalid_boot_id", "denied", details={"reason": "invalid_gateway_boot_id"})

        # 1. Replay unacked terminal results idempotently with strict metadata validation.
        for item in unacked_results or []:
            if not isinstance(item, dict):
                continue
            jid = str(item.get("job_id") or "").strip()
            res = item.get("result") if isinstance(item.get("result"), dict) else {}
            if not jid:
                continue
            got_key = str(item.get("idempotency_key") or res.get("idempotency_key") or "").strip() or None
            got_board = str(item.get("board_id") or res.get("board_id") or "").strip() or None
            got_cyc = str(item.get("cleanup_cycle_id") or res.get("cleanup_cycle_id") or "").strip() or None
            got_jt = str(item.get("job_type") or res.get("job_type") or "").strip() or None
            with self._lock:
                jrow = self._conn.execute(
                    "SELECT gateway_id, board_id, job_type, status, idempotency_key, cleanup_cycle_id FROM remote_jobs WHERE job_id = ?",
                    (jid,),
                ).fetchone()
                if jrow is None or str(jrow["gateway_id"]) != str(gateway_id):
                    errors.append({"path": "unacked_results", "job_id": jid, "reason": "gateway_or_job_mismatch"})
                    self.audit("gateway", gateway_id, "reconcile_metadata_mismatch", "denied", resource_type="job", resource_id=jid, details={"path": "unacked_results", "reason": "gateway_or_job_mismatch"})
                    continue
                jbid = str(jrow["board_id"])
                meta_err = self._validate_job_metadata(
                    jrow,
                    gateway_id=gateway_id,
                    idempotency_key=got_key,
                    board_id=got_board,
                    cleanup_cycle_id=got_cyc,
                    expected_job_type=got_jt,
                    require_identity=True,
                )
            if meta_err is not None:
                rejected_job_ids.add(jid)
                _note_issue(jbid, f"unacked_metadata_mismatch:{meta_err}")
                errors.append({"path": "unacked_results", "job_id": jid, "reason": meta_err})
                self.audit("gateway", gateway_id, "reconcile_metadata_mismatch", "denied", resource_type="job", resource_id=jid, details={"path": "unacked_results", "reason": meta_err})
                continue
            raw_st = str(item.get("status") or res.get("status") or "failed").strip().lower()
            err = res.get("error") if isinstance(res.get("error"), dict) else None
            prog = res.get("programming") if isinstance(res.get("programming"), dict) else None
            raw_rc = prog.get("return_code") if prog else None
            safe_rc = raw_rc if (isinstance(raw_rc, int) and not isinstance(raw_rc, bool)) else None
            applied = self.update_job_from_gateway(
                gateway_id,
                jid,
                status=raw_st,
                hardware_test_status=str(res.get("hardware_test_status") or "not_run"),
                return_code=safe_rc,
                error_code=str(err.get("code") or "")[:64] if err else None,
                error_message=str(err.get("message") or "")[:500] if err else None,
                result=res,
                idempotency_key=got_key,
                board_id=got_board,
                cleanup_cycle_id=got_cyc,
                expected_job_type=got_jt,
            )
            with self._lock:
                jrow_after = self._conn.execute(
                    "SELECT gateway_id, status, job_type FROM remote_jobs WHERE job_id = ?",
                    (jid,),
                ).fetchone()
            if applied:
                replayed.append(jid)
            if jrow_after is not None and is_terminal_job_status(str(jrow_after["job_type"] or JobType.PROGRAM.value), jrow_after["status"]):
                # F10: only ack when stored terminal outcome matches the reported status (do not ack rejected CLEANED as accepted).
                if str(jrow_after["status"]) == raw_st:
                    ack_job_ids.append(jid)
                    if (
                        str(jrow_after["job_type"] or "") == JobType.CLEANUP.value
                        and raw_st == CleanupJobStatus.CLEANED.value
                    ):
                        replayed_clean_job_ids[jbid] = jid
                else:
                    _note_issue(jbid, "unacked_result_rejected")
                    errors.append({"path": "unacked_results", "job_id": jid, "reason": "result_rejected_status_mismatch"})
            else:
                _note_issue(jbid, "unacked_result_not_terminal")

        # 2. Mark jobs reported as interrupted during gateway restart (strict metadata check).
        for rec in recovered_jobs or []:
            if not isinstance(rec, dict):
                continue
            jid = str(rec.get("job_id") or "").strip()
            if not jid:
                continue
            with self._lock:
                jrow = self._conn.execute(
                    "SELECT gateway_id, board_id, job_type, status, idempotency_key, cleanup_cycle_id FROM remote_jobs WHERE job_id = ?",
                    (jid,),
                ).fetchone()
                if jrow is None or str(jrow["gateway_id"]) != str(gateway_id):
                    errors.append({"path": "recovered_jobs", "job_id": jid, "reason": "gateway_or_job_mismatch"})
                    self.audit("gateway", gateway_id, "reconcile_metadata_mismatch", "denied", resource_type="job", resource_id=jid, details={"path": "recovered_jobs", "reason": "gateway_or_job_mismatch"})
                    continue
                jbid = str(jrow["board_id"])
                meta_err = self._validate_job_metadata(
                    jrow,
                    gateway_id=gateway_id,
                    idempotency_key=str(rec.get("idempotency_key") or "").strip() or None,
                    board_id=str(rec.get("board_id") or "").strip() or None,
                    cleanup_cycle_id=str(rec.get("cleanup_cycle_id") or "").strip() or None,
                    expected_job_type=str(rec.get("job_type") or "").strip() or None,
                    require_identity=True,
                )
            if meta_err is not None:
                rejected_job_ids.add(jid)
                _note_issue(jbid, f"recovered_metadata_mismatch:{meta_err}")
                errors.append({"path": "recovered_jobs", "job_id": jid, "reason": meta_err})
                self.audit("gateway", gateway_id, "reconcile_metadata_mismatch", "denied", resource_type="job", resource_id=jid, details={"path": "recovered_jobs", "reason": meta_err})
                continue
            recovered_board_ids.add(jbid)
            _note_issue(jbid, "recovered_job")
            if self.interrupt_job(
                jid,
                error_code="gateway_restarted",
                error_message="Gateway restarted while job was pending or executing",
                actor_id="gw-reconcile",
            ):
                interrupted.append(jid)
            ack_job_ids.append(jid)

        # 3. Reconcile remaining in-flight server jobs against gateway's live active_jobs.
        active_by_id: Dict[str, Dict[str, object]] = {}
        for aj in active_jobs or []:
            if isinstance(aj, dict) and aj.get("job_id"):
                active_by_id[str(aj["job_id"])] = aj
                aj_bid = aj.get("board_id")
                if _is_valid_raw_token(aj_bid, 64):
                    active_board_ids.add(str(aj_bid))
                    _note_issue(str(aj_bid), "active_job")

        inflight_sql = _sql_in(ALL_INFLIGHT_JOB_STATUSES)
        with self._lock:
            inf_rows = self._conn.execute(
                f"""
                SELECT gateway_id, job_id, board_id, job_type, status, idempotency_key, cleanup_cycle_id, gateway_boot_id
                FROM remote_jobs
                WHERE gateway_id = ? AND status IN ({inflight_sql})
                """,
                (gateway_id,),
            ).fetchall()

        for r in inf_rows:
            jid = str(r["job_id"])
            jbid = str(r["board_id"])
            active_board_ids.add(jbid)
            _note_issue(jbid, "inflight_job")
            if jid in rejected_job_ids:
                continue
            aj = active_by_id.get(jid)
            if aj is None:
                if self.interrupt_job(
                    jid,
                    error_code="execution_unknown_after_reconnect",
                    error_message="Job not confirmed active on matching gateway boot session after reconnect",
                    actor_id="gw-reconcile",
                ):
                    interrupted.append(jid)
                continue
            meta_err = self._validate_job_metadata(
                r,
                gateway_id=gateway_id,
                idempotency_key=str(aj.get("idempotency_key") or "").strip() or None,
                board_id=str(aj.get("board_id") or "").strip() or None,
                cleanup_cycle_id=str(aj.get("cleanup_cycle_id") or "").strip() or None,
                expected_job_type=str(aj.get("job_type") or "").strip() or None,
                require_identity=True,
            )
            if meta_err is not None:
                # Metadata mismatch must NOT mutate the server job or promote it.
                _note_issue(jbid, f"active_metadata_mismatch:{meta_err}")
                errors.append({"path": "active_jobs", "job_id": jid, "reason": meta_err})
                self.audit("gateway", gateway_id, "reconcile_metadata_mismatch", "denied", resource_type="job", resource_id=jid, details={"path": "active_jobs", "reason": meta_err})
                continue
            job_boot = r["gateway_boot_id"]
            aj_boot_raw = aj.get("gateway_boot_id") if aj.get("gateway_boot_id") is not None else clean_boot
            same_boot = bool(
                clean_boot is not None
                and _is_valid_raw_boot_id(job_boot)
                and _is_valid_raw_boot_id(aj_boot_raw)
                and clean_boot == job_boot == aj_boot_raw
            )
            if same_boot:
                if str(r["status"]) == "dispatched":
                    self.acknowledge_job_from_gateway(
                        gateway_id,
                        jid,
                        idempotency_key=str(r["idempotency_key"]),
                        board_id=jbid,
                        cleanup_cycle_id=str(r["cleanup_cycle_id"]) if r["cleanup_cycle_id"] else None,
                        gateway_boot_id=clean_boot,
                    )
                kept_active.append(jid)
            else:
                if self.interrupt_job(
                    jid,
                    error_code="execution_unknown_after_reconnect",
                    error_message="Job not confirmed active on matching gateway boot session after reconnect",
                    actor_id="gw-reconcile",
                ):
                    interrupted.append(jid)

        unique_acks = sorted(set(ack_job_ids))
        ack_items = [
            item
            for item in (self.get_job_ack_metadata(gateway_id, aid) for aid in unique_acks)
            if item is not None
        ]
        return {
            "ack_job_ids": unique_acks,
            "ack_items": ack_items,
            "replayed": replayed,
            "replayed_clean_job_ids": replayed_clean_job_ids,
            "kept_active": kept_active,
            "interrupted": interrupted,
            "errors": errors,
            "recovered_board_ids": sorted(recovered_board_ids),
            "active_board_ids": sorted(active_board_ids),
            "job_continuity_issues": job_continuity_issues,
            "safe_queued_to_dispatch": self.list_safe_queued_jobs_for_gateway(gateway_id),
        }

    def update_job_from_gateway(
        self,
        gateway_id: str,
        job_id: str,
        *,
        status: str,
        note: str = "",
        hardware_test_status: Optional[str] = None,
        return_code: Optional[int] = None,
        error_code: Optional[str] = None,
        error_message: Optional[str] = None,
        result: Optional[Dict[str, object]] = None,
        idempotency_key: Optional[str] = None,
        board_id: Optional[str] = None,
        cleanup_cycle_id: Optional[str] = None,
        expected_job_type: Optional[str] = None,
    ) -> bool:
        """Apply a strictly validated forward-only job status update from ``gateway_id``."""
        target_status = str(status or "").strip().lower()
        if target_status not in ALLOWED_GATEWAY_JOB_STATUSES:
            return False
        if hardware_test_status is not None and hardware_test_status not in ALLOWED_HW_TEST_STATUSES:
            hardware_test_status = None
        if return_code is not None and (isinstance(return_code, bool) or not isinstance(return_code, int)):
            return_code = None
        now = _iso(_now_dt())
        p_cln: List[Dict[str, object]] = []
        p_can: List[Tuple[str, str]] = []
        stale_cycle_details: Optional[Dict[str, object]] = None
        locked_board_details: Optional[Dict[str, object]] = None
        missing_evidence_details: Optional[Dict[str, object]] = None
        rejected_cleaned = False
        with self._lock:
            try:
                row = self._conn.execute(
                    """
                    SELECT gateway_id, board_id, job_type, status, idempotency_key, cleanup_cycle_id, gateway_boot_id
                    FROM remote_jobs WHERE job_id = ?
                    """,
                    (job_id,),
                ).fetchone()
                if row is None or row["gateway_id"] != gateway_id:
                    return False
                jt = str(row["job_type"] or JobType.PROGRAM.value)
                cur_st = str(row["status"])
                req_id = (jt == JobType.CLEANUP.value) or self._gateway_supports_idempotency(gateway_id)
                meta_err = self._validate_job_metadata(
                    row,
                    gateway_id=gateway_id,
                    idempotency_key=idempotency_key,
                    board_id=board_id,
                    cleanup_cycle_id=cleanup_cycle_id,
                    expected_job_type=expected_job_type,
                    require_identity=req_id,
                )
                if meta_err is not None:
                    self.audit("gateway", gateway_id, "job_update_rejected", "denied", resource_type="job", resource_id=job_id, details={"reason": meta_err})
                    return False
                if not is_allowed_gateway_status(jt, target_status):
                    self.audit("gateway", gateway_id, "invalid_job_transition", "denied", resource_type="job", resource_id=job_id, details={"job_type": jt, "from": cur_st, "to": target_status, "reason": "disallowed_for_job_type"})
                    return False
                if is_terminal_job_status(jt, cur_st):
                    if target_status == cur_st:
                        self.audit("gateway", gateway_id, "duplicate_job_result", "ok", resource_type="job", resource_id=job_id, details={"status": cur_st})
                    else:
                        self.audit("gateway", gateway_id, "late_job_result_after_terminal", "denied", resource_type="job", resource_id=job_id, details={"from": cur_st, "to": target_status})
                    return False
                if jt == JobType.CLEANUP.value and target_status == CleanupJobStatus.CLEANED.value:
                    ver = result.get("verification") if isinstance(result, dict) else None
                    raw_v = ver.get("verified") if isinstance(ver, dict) else None
                    if raw_v is not True:
                        target_status = CleanupJobStatus.FAILED.value
                        error_code = "cleanup_unverified"
                        error_message = "Cleanup completion rejected: verification.verified is not literal True"
                if not is_valid_job_transition(jt, cur_st, target_status):
                    self.audit("gateway", gateway_id, "invalid_job_transition", "denied", resource_type="job", resource_id=job_id, details={"job_type": jt, "from": cur_st, "to": target_status})
                    return False

                # F1 / F2 / F10: validate CLEANED cycle, quarantine/maintenance locks, and boot/identity evidence
                # BEFORE persisting 'cleaned' or mutating the board row.
                brow: Optional[sqlite3.Row] = None
                same_cycle = False
                cleaned_valid_boot: Optional[str] = None
                cleaned_valid_ser: Optional[str] = None
                cleaned_valid_path: Optional[str] = None
                if jt == JobType.CLEANUP.value:
                    brow = self._conn.execute(
                        "SELECT cleanup_cycle_id, cleanup_state, maintenance_mode FROM boards WHERE board_id = ?",
                        (row["board_id"],),
                    ).fetchone()
                    same_cycle = bool(
                        brow is not None
                        and str(brow["cleanup_cycle_id"] or "").strip()
                        and str(brow["cleanup_cycle_id"] or "").strip() == str(row["cleanup_cycle_id"] or "").strip()
                    )
                    if target_status == CleanupJobStatus.CLEANED.value:
                        if not same_cycle:
                            rejected_cleaned = True
                            target_status = CleanupJobStatus.FAILED.value
                            error_code = "cleanup_cycle_mismatch"
                            error_message = "Cleanup result rejected: cleanup_cycle_id does not match active board cycle"
                            stale_cycle_details = {
                                "board_id": row["board_id"],
                                "job_cycle_id": row["cleanup_cycle_id"],
                                "board_cycle_id": brow["cleanup_cycle_id"] if brow is not None else None,
                                "status": CleanupJobStatus.CLEANED.value,
                            }
                        else:
                            b_state_now = str(brow["cleanup_state"] or CleanupState.UNKNOWN_DIRTY.value).strip().lower()
                            b_maint_now = bool(brow["maintenance_mode"])
                            if b_state_now in (CleanupState.QUARANTINED.value, CleanupState.CLEANUP_FAILED.value) or b_maint_now:
                                rejected_cleaned = True
                                target_status = CleanupJobStatus.FAILED.value
                                error_code = "cleanup_board_locked"
                                error_message = "Cleanup result rejected: board is quarantined, cleanup-failed, or under maintenance"
                                locked_board_details = {
                                    "board_id": row["board_id"],
                                    "cleanup_state": b_state_now,
                                    "maintenance_mode": b_maint_now,
                                }
                            else:
                                gw_row = self._conn.execute(
                                    "SELECT active_boot_id FROM gateways WHERE gateway_id = ?",
                                    (gateway_id,),
                                ).fetchone()
                                # S6: validate raw boot ID and identity inputs BEFORE any normalization.
                                raw_gw_boot_val = gw_row["active_boot_id"] if gw_row is not None else None
                                raw_job_boot_val = row["gateway_boot_id"]
                                res_boot_val = result.get("gateway_boot_id") if isinstance(result, dict) else None
                                gw_boot_ok = (
                                    isinstance(raw_gw_boot_val, str)
                                    and bool(raw_gw_boot_val)
                                    and raw_gw_boot_val == raw_gw_boot_val.strip()
                                    and not CTRL_CHARS_RE.search(raw_gw_boot_val)
                                    and bool(SAFE_BOOT_ID_RE.match(raw_gw_boot_val))
                                )
                                job_boot_ok = (
                                    isinstance(raw_job_boot_val, str)
                                    and bool(raw_job_boot_val)
                                    and raw_job_boot_val == raw_job_boot_val.strip()
                                    and not CTRL_CHARS_RE.search(raw_job_boot_val)
                                    and bool(SAFE_BOOT_ID_RE.match(raw_job_boot_val))
                                )
                                res_boot_ok = True
                                if res_boot_val is not None:
                                    res_boot_ok = (
                                        isinstance(res_boot_val, str)
                                        and bool(res_boot_val)
                                        and res_boot_val == res_boot_val.strip()
                                        and not CTRL_CHARS_RE.search(res_boot_val)
                                        and bool(SAFE_BOOT_ID_RE.match(res_boot_val))
                                        and res_boot_val == raw_job_boot_val
                                    )
                                boot_ok = bool(gw_boot_ok and job_boot_ok and raw_job_boot_val == raw_gw_boot_val and res_boot_ok)
                                ident = result.get("board_identity") if isinstance(result, dict) else None
                                raw_ser = ident.get("ftdi_serial") if isinstance(ident, dict) else None
                                raw_path = ident.get("usb_path") if isinstance(ident, dict) else None

                                def _valid_raw_id(val: object, max_len: int) -> Tuple[bool, str]:
                                    if val is None or val == "":
                                        return True, ""
                                    if (
                                        not isinstance(val, str)
                                        or len(val) > max_len
                                        or val != val.strip()
                                        or CTRL_CHARS_RE.search(val)
                                    ):
                                        return False, ""
                                    return True, val

                                ser_valid, got_ser = _valid_raw_id(raw_ser, 128)
                                path_valid, got_path = _valid_raw_id(raw_path, 256)
                                ident_ok = bool(ser_valid and path_valid and (got_ser or got_path))
                                slot_row = self._conn.execute(
                                    "SELECT ftdi_serial, usb_path FROM physical_slots WHERE slot_id = ?",
                                    (row["board_id"],),
                                ).fetchone()
                                pin_ok = True
                                if slot_row is not None:
                                    pin_ser = str(slot_row["ftdi_serial"] or "").strip()
                                    pin_path = str(slot_row["usb_path"] or "").strip()
                                    if pin_ser:
                                        pin_ok = bool(got_ser and got_ser.lower() == pin_ser.lower())
                                    elif pin_path:
                                        pin_ok = bool(got_path and got_path.lower() == pin_path.lower())
                                if boot_ok and ident_ok and pin_ok:
                                    cleaned_valid_boot = str(raw_job_boot_val)
                                    cleaned_valid_ser = got_ser or None
                                    cleaned_valid_path = got_path or None
                                else:
                                    rejected_cleaned = True
                                    target_status = CleanupJobStatus.FAILED.value
                                    error_code = "cleanup_identity_invalid"
                                    reason = (
                                        "boot_id_invalid_or_stale"
                                        if not boot_ok
                                        else ("missing_board_identity" if not ident_ok else "pinned_identity_mismatch")
                                    )
                                    error_message = f"Cleanup completion rejected ({reason})"
                                    missing_evidence_details = {
                                        "board_id": row["board_id"],
                                        "reason": reason,
                                        "boot_ok": boot_ok,
                                        "ident_ok": ident_ok,
                                        "pin_ok": pin_ok,
                                    }

                terminal = is_terminal_job_status(jt, target_status)
                mark_started = target_status in ("validating", "programming", "cleaning", "verifying_clean")
                self._conn.execute(
                    """
                    UPDATE remote_jobs
                    SET status = ?,
                        hardware_test_status = COALESCE(?, hardware_test_status),
                        return_code = COALESCE(?, return_code),
                        error_code = COALESCE(?, error_code),
                        error_message = COALESCE(?, error_message),
                        result_json = COALESCE(?, result_json),
                        started_at = CASE WHEN ? THEN COALESCE(started_at, ?) ELSE started_at END,
                        finished_at = CASE WHEN ? THEN ? ELSE finished_at END,
                        updated_at = ?
                    WHERE job_id = ? AND status = ?
                    """,
                    (
                        target_status,
                        hardware_test_status,
                        return_code,
                        error_code,
                        error_message,
                        json.dumps(result) if result else None,
                        1 if mark_started else 0,
                        now,
                        1 if terminal else 0,
                        now,
                        now,
                        job_id,
                        cur_st,
                    ),
                )
                if jt == JobType.PROGRAM.value:
                    prog_state = "programming" if target_status == "programming" else ("idle" if terminal else None)
                    if prog_state is not None:
                        self._conn.execute(
                            "UPDATE boards SET programming_state = ?, updated_at = ? WHERE board_id = ?",
                            (prog_state, now, row["board_id"]),
                        )
                    if terminal:
                        rel_res = self._conn.execute(
                            "SELECT * FROM reservations WHERE board_id = ? AND status = 'releasing' AND pending_cleanup_after_job = 1",
                            (row["board_id"],),
                        ).fetchone()
                        if rel_res is not None:
                            self._initiate_cleanup_for_reservation_locked(
                                rel_res,
                                close_status=str(rel_res["close_reason"] or "released"),
                                trigger="post_program_terminal",
                                actor_id="cleanup-orchestrator",
                                now_s=now,
                                reject_active_program=False,
                                pending_cleanups=p_cln,
                                pending_cancels=p_can,
                            )
                elif jt == JobType.CLEANUP.value:
                    if missing_evidence_details is not None:
                        # F1: fail closed — never set idle, never clear dirty_flag/recovery_blocked, never write last_clean_*,
                        # never close the releasing reservation as cleaned. Quarantine board and rotate cycle.
                        self._quarantine_board_locked(
                            str(row["board_id"]),
                            error_code="cleanup_identity_invalid",
                            error_message=error_message or "Cleanup identity/boot validation failed",
                            now_s=now,
                            close_reservation=False,
                        )
                    elif locked_board_details is not None:
                        # F2: leave quarantined/cleanup_failed/maintenance board and reservation untouched.
                        pass
                    elif same_cycle:
                        if target_status == CleanupJobStatus.CLEANING.value:
                            self._conn.execute(
                                "UPDATE boards SET cleanup_state = ?, dirty_flag = 1, updated_at = ? WHERE board_id = ?",
                                (CleanupState.CLEANING.value, now, row["board_id"]),
                            )
                        elif target_status == CleanupJobStatus.VERIFYING_CLEAN.value:
                            self._conn.execute(
                                "UPDATE boards SET cleanup_state = ?, dirty_flag = 1, updated_at = ? WHERE board_id = ?",
                                (CleanupState.VERIFYING_CLEAN.value, now, row["board_id"]),
                            )
                        elif target_status == CleanupJobStatus.CLEANED.value:
                            self._conn.execute(
                                """
                                UPDATE boards
                                SET cleanup_state = ?, dirty_flag = 0, last_cleaned_at = ?,
                                    last_cleanup_job_id = ?, last_clean_boot_id = ?,
                                    last_clean_serial = ?, last_clean_usb_path = ?,
                                    last_clean_source = 'automated_job',
                                    last_manual_verification_id = NULL,
                                    recovery_blocked = 0, recovery_reason = NULL,
                                    cleanup_error_json = NULL, updated_at = ?
                                WHERE board_id = ?
                                """,
                                (
                                    CleanupState.IDLE.value,
                                    now,
                                    job_id,
                                    cleaned_valid_boot,
                                    cleaned_valid_ser,
                                    cleaned_valid_path,
                                    now,
                                    row["board_id"],
                                ),
                            )
                            self._close_releasing_reservation_locked(str(row["board_id"]), now)
                        elif target_status in (
                            CleanupJobStatus.FAILED.value,
                            CleanupJobStatus.NOT_SUPPORTED.value,
                            CleanupJobStatus.QUARANTINED.value,
                            CleanupJobStatus.INTERRUPTED.value,
                        ):
                            self._quarantine_board_locked(
                                str(row["board_id"]),
                                error_code=error_code or target_status,
                                error_message=error_message or f"Cleanup ended with status '{target_status}'",
                                now_s=now,
                                close_reservation=True,
                            )
                    elif stale_cycle_details is None:
                        stale_cycle_details = {
                            "board_id": row["board_id"],
                            "job_cycle_id": row["cleanup_cycle_id"],
                            "board_cycle_id": brow["cleanup_cycle_id"] if brow is not None else None,
                            "status": target_status,
                        }
                self._conn.commit()
                self._publish_pending_locked(p_cln, p_can)
            except Exception:
                self._conn.rollback()
                raise
        if stale_cycle_details is not None:
            self.audit("gateway", gateway_id, "cleanup_cycle_mismatch_ignored", "denied", resource_type="job", resource_id=job_id, details=stale_cycle_details)
        if locked_board_details is not None:
            self.audit("gateway", gateway_id, "cleanup_rejected_board_locked", "denied", resource_type="job", resource_id=job_id, details=locked_board_details)
        if missing_evidence_details is not None:
            self.audit("gateway", gateway_id, "cleanup_missing_identity_evidence", "denied", resource_type="job", resource_id=job_id, details=missing_evidence_details)
        ev_msg = _strip_ctrl(note, 300) if note else (
            f"Completed with status '{target_status}'" + (f" ({error_code})" if error_code else "") if terminal else f"Transitioned to {target_status}"
        )
        self.record_job_event(job_id, "gateway", target_status, ev_msg)
        if terminal:
            self.audit("gateway", gateway_id, "job_complete", target_status, resource_type="job", resource_id=job_id)
        return not rejected_cleaned

    # ---- Projects Metadata (Milestone 12 - no synthesis on server) ----
    def create_project(
        self,
        user: Dict[str, object],
        *,
        name: str,
        board_id: str,
        description: str = "",
        last_bitstream_name: Optional[str] = None,
        last_bitstream_sha256: Optional[str] = None,
        last_bitstream_size: Optional[int] = None,
    ) -> Dict[str, object]:
        _reject_nul(name, "project_name")
        _reject_nul(description, "description")
        clean_name = CTRL_CHARS_RE.sub("", name or "").strip()
        if len(clean_name) < 2 or len(clean_name) > 80:
            raise ServerStoreError(400, "invalid_project_name", "Project name must be 2-80 characters")
        bid = (board_id or "").strip().lower()
        profile = SUPPORTED_BOARDS.get(bid)
        if profile is None or not profile.enabled:
            raise ServerStoreError(400, "unsupported_board", f"Board '{board_id}' is not in the supported allowlist")
        pid = str(uuid.uuid4())
        now = _iso(_now_dt())
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO projects (
                    project_id, user_id, name, board_id, fpga_part, description,
                    last_bitstream_name, last_bitstream_sha256, last_bitstream_size,
                    created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    pid,
                    user["user_id"],
                    clean_name,
                    profile.board_id,
                    profile.fpga_part,
                    (description or "").strip()[:400],
                    last_bitstream_name,
                    last_bitstream_sha256,
                    last_bitstream_size,
                    now,
                    now,
                ),
            )
            self._conn.commit()
        self.audit("user", user["user_id"], "project_create", "ok", resource_type="project", resource_id=pid, details={"name": clean_name, "board_id": profile.board_id})
        return self.get_project(pid, viewer=user)

    def get_project(self, project_id: str, *, viewer: Dict[str, object]) -> Dict[str, object]:
        with self._lock:
            row = self._conn.execute(
                """
                SELECT p.*,
                       (SELECT COUNT(*) FROM project_artifacts a WHERE a.project_id = p.project_id AND a.status = 'stored') AS artifact_count
                FROM projects p
                WHERE p.project_id = ?
                """,
                (project_id,),
            ).fetchone()
        if row is None:
            raise ServerStoreError(404, "project_not_found", f"Project '{project_id}' not found")
        if viewer["role"] != "admin" and row["user_id"] != viewer["user_id"]:
            raise ServerStoreError(403, "forbidden", "You do not have access to this project")
        return dict(row)

    def list_projects(self, viewer: Dict[str, object]) -> List[Dict[str, object]]:
        with self._lock:
            if viewer["role"] == "admin":
                rows = self._conn.execute(
                    """
                    SELECT p.*,
                           (SELECT COUNT(*) FROM project_artifacts a WHERE a.project_id = p.project_id AND a.status = 'stored') AS artifact_count
                    FROM projects p
                    ORDER BY p.updated_at DESC
                    """
                ).fetchall()
            else:
                rows = self._conn.execute(
                    """
                    SELECT p.*,
                           (SELECT COUNT(*) FROM project_artifacts a WHERE a.project_id = p.project_id AND a.status = 'stored') AS artifact_count
                    FROM projects p
                    WHERE p.user_id = ?
                    ORDER BY p.updated_at DESC
                    """,
                    (viewer["user_id"],),
                ).fetchall()
        return [dict(r) for r in rows]

    def update_project(
        self,
        project_id: str,
        viewer: Dict[str, object],
        *,
        name: Optional[str] = None,
        board_id: Optional[str] = None,
        description: Optional[str] = None,
    ) -> Dict[str, object]:
        proj = self.get_project(project_id, viewer=viewer)
        new_name = proj["name"]
        if name is not None:
            _reject_nul(name, "project_name")
            new_name = CTRL_CHARS_RE.sub("", name).strip()
            if len(new_name) < 2 or len(new_name) > 80:
                raise ServerStoreError(400, "invalid_project_name", "Project name must be 2-80 characters")
        new_board_id = proj["board_id"]
        new_fpga_part = proj["fpga_part"]
        if board_id is not None:
            bid = board_id.strip().lower()
            profile = SUPPORTED_BOARDS.get(bid)
            if profile is None or not profile.enabled:
                raise ServerStoreError(400, "unsupported_board", f"Board '{board_id}' is not in the supported allowlist")
            new_board_id = profile.board_id
            new_fpga_part = profile.fpga_part
        new_desc = proj["description"]
        if description is not None:
            _reject_nul(description, "description")
            new_desc = description.strip()[:400]
        now = _iso(_now_dt())
        with self._lock:
            self._conn.execute(
                """
                UPDATE projects
                SET name = ?, board_id = ?, fpga_part = ?, description = ?, updated_at = ?
                WHERE project_id = ?
                """,
                (new_name, new_board_id, new_fpga_part, new_desc, now, proj["project_id"]),
            )
            self._conn.commit()
        self.audit("user", viewer["user_id"], "project_update", "ok", resource_type="project", resource_id=proj["project_id"], details={"name": new_name, "board_id": new_board_id})
        return self.get_project(proj["project_id"], viewer=viewer)

    def delete_project(self, project_id: str, viewer: Dict[str, object]) -> None:
        proj = self.get_project(project_id, viewer=viewer)
        with self._lock:
            art_rows = self._conn.execute(
                "SELECT storage_relpath FROM project_artifacts WHERE project_id = ?",
                (proj["project_id"],),
            ).fetchall()
            self._conn.execute("DELETE FROM projects WHERE project_id = ?", (proj["project_id"],))
            self._conn.commit()
        for ar in art_rows:
            try:
                self._safe_unlink_in_dir(self.project_artifacts_dir, str(self.project_artifacts_dir / str(ar["storage_relpath"])))
            except Exception:
                pass
        self.audit("user", viewer["user_id"], "project_delete", "ok", resource_type="project", resource_id=project_id)

    # ---- Persistent Project Bitstream Artifacts ----
    def resolve_artifact_path(self, storage_relpath: str) -> Path:
        """Resolve a stored artifact relative path strictly inside ``project_artifacts_dir``."""
        rel = (storage_relpath or "").strip()
        if not rel or "/" in rel or "\\" in rel or ".." in rel or "\x00" in rel:
            raise ServerStoreError(400, "invalid_artifact_path", "Invalid artifact storage reference")
        root_res = self.project_artifacts_dir.resolve()
        candidate = (root_res / rel)
        if candidate.is_symlink():
            raise ServerStoreError(400, "invalid_artifact_path", "Symlink artifacts are disallowed")
        resolved = candidate.resolve(strict=False)
        try:
            resolved.relative_to(root_res)
        except ValueError:
            raise ServerStoreError(400, "invalid_artifact_path", "Artifact path escapes storage directory") from None
        if resolved.suffix.lower() not in ALLOWED_STORED_EXTENSIONS:
            raise ServerStoreError(400, "invalid_artifact_path", "Artifact reference must point to a .bit or .bin file")
        return resolved

    @staticmethod
    def _artifact_dict(row: sqlite3.Row) -> Dict[str, object]:
        """Serialize a project artifact WITHOUT exposing any server filesystem path."""
        return {
            "artifact_id": row["artifact_id"],
            "project_id": row["project_id"],
            "filename": row["filename"],
            "file_type": row["file_type"],
            "size_bytes": int(row["size_bytes"]),
            "sha256": row["sha256"],
            "target_part": row["target_part"],
            "status": row["status"],
            "error_message": row["error_message"],
            "created_at": row["created_at"],
        }

    def create_project_artifact(
        self,
        project_id: str,
        viewer: Dict[str, object],
        *,
        artifact_id: str,
        filename: str,
        storage_relpath: str,
        size_bytes: int,
        sha256: str,
        target_part: Optional[str] = None,
    ) -> Dict[str, object]:
        proj = self.get_project(project_id, viewer=viewer)
        clean_name = CTRL_CHARS_RE.sub("", filename or "").strip()
        if not clean_name or not any(clean_name.lower().endswith(ext) for ext in ALLOWED_STORED_EXTENSIONS):
            raise ServerStoreError(400, "invalid_extension", "Artifact filename must end with .bit or .bin")
        self.resolve_artifact_path(storage_relpath)
        now = _iso(_now_dt())
        with self._lock:
            q_row = self._conn.execute(
                "SELECT COUNT(*) AS cnt, COALESCE(SUM(size_bytes), 0) AS total_sz FROM project_artifacts WHERE project_id = ? AND status = 'stored'",
                (proj["project_id"],),
            ).fetchone()
            if int(q_row["cnt"]) >= MAX_ARTIFACTS_PER_PROJECT:
                raise ServerStoreError(413, "project_artifact_limit", f"Project already contains the maximum of {MAX_ARTIFACTS_PER_PROJECT} saved bitstream files")
            if int(q_row["total_sz"]) + int(size_bytes) > MAX_BYTES_PER_PROJECT:
                raise ServerStoreError(413, "project_storage_quota", f"Project storage quota ({MAX_BYTES_PER_PROJECT // (1024 * 1024)} MiB) exceeded")
            self._conn.execute(
                """
                INSERT INTO project_artifacts (
                    artifact_id, project_id, user_id, filename, file_type,
                    storage_relpath, size_bytes, sha256, target_part, status,
                    error_message, created_at
                ) VALUES (?, ?, ?, ?, 'bitstream', ?, ?, ?, ?, 'stored', NULL, ?)
                """,
                (
                    artifact_id,
                    proj["project_id"],
                    proj["user_id"],
                    clean_name[:180],
                    storage_relpath,
                    int(size_bytes),
                    sha256.lower(),
                    target_part,
                    now,
                ),
            )
            self._conn.execute(
                """
                UPDATE projects
                SET last_bitstream_name = ?,
                    last_bitstream_sha256 = ?,
                    last_bitstream_size = ?,
                    updated_at = ?
                WHERE project_id = ?
                """,
                (clean_name[:180], sha256.lower(), int(size_bytes), now, proj["project_id"]),
            )
            self._conn.commit()
            row = self._conn.execute(
                "SELECT * FROM project_artifacts WHERE artifact_id = ?",
                (artifact_id,),
            ).fetchone()
        self.audit(
            "user",
            viewer["user_id"],
            "project_artifact_upload",
            "ok",
            resource_type="artifact",
            resource_id=artifact_id,
            details={"project_id": proj["project_id"], "filename": clean_name[:180], "size_bytes": int(size_bytes), "sha256": sha256.lower()},
        )
        return self._artifact_dict(row)

    def list_project_artifacts(
        self,
        project_id: str,
        *,
        viewer: Dict[str, object],
        only_stored: bool = True,
    ) -> List[Dict[str, object]]:
        proj = self.get_project(project_id, viewer=viewer)
        with self._lock:
            if only_stored:
                rows = self._conn.execute(
                    "SELECT * FROM project_artifacts WHERE project_id = ? AND status = 'stored' ORDER BY rowid DESC",
                    (proj["project_id"],),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM project_artifacts WHERE project_id = ? ORDER BY rowid DESC",
                    (proj["project_id"],),
                ).fetchall()
        return [self._artifact_dict(r) for r in rows]

    def get_project_artifact(self, project_id: str, artifact_id: str, *, viewer: Dict[str, object]) -> Dict[str, object]:
        art, _ = self.get_project_artifact_internal(project_id, artifact_id, viewer=viewer)
        return art

    def get_project_artifact_internal(
        self,
        project_id: str,
        artifact_id: str,
        *,
        viewer: Dict[str, object],
    ) -> Tuple[Dict[str, object], Path]:
        proj = self.get_project(project_id, viewer=viewer)
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM project_artifacts WHERE artifact_id = ?",
                (artifact_id,),
            ).fetchone()
        if row is None:
            raise ServerStoreError(404, "artifact_not_found", f"Artifact '{artifact_id}' not found")
        if viewer["role"] != "admin" and row["user_id"] != viewer["user_id"]:
            self.audit("user", viewer["user_id"], "artifact_access", "denied", resource_type="artifact", resource_id=artifact_id)
            raise ServerStoreError(403, "forbidden", "You do not have access to this bitstream artifact")
        if row["project_id"] != proj["project_id"]:
            raise ServerStoreError(400, "artifact_project_mismatch", "Selected bitstream does not belong to the chosen project")
        if row["status"] != "stored":
            raise ServerStoreError(409, "artifact_unavailable", f"Artifact status is '{row['status']}'")
        path = self.resolve_artifact_path(str(row["storage_relpath"]))
        if not path.is_file() or path.is_symlink():
            raise ServerStoreError(410, "artifact_missing", "Stored bitstream file is missing from server storage")
        return self._artifact_dict(row), path

    def delete_project_artifact(self, project_id: str, artifact_id: str, viewer: Dict[str, object]) -> None:
        proj = self.get_project(project_id, viewer=viewer)
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM project_artifacts WHERE artifact_id = ?",
                (artifact_id,),
            ).fetchone()
            if row is None:
                raise ServerStoreError(404, "artifact_not_found", f"Artifact '{artifact_id}' not found")
            if viewer["role"] != "admin" and row["user_id"] != viewer["user_id"]:
                self.audit("user", viewer["user_id"], "artifact_delete", "denied", resource_type="artifact", resource_id=artifact_id)
                raise ServerStoreError(403, "forbidden", "You do not have access to this bitstream artifact")
            if row["project_id"] != proj["project_id"]:
                raise ServerStoreError(400, "artifact_project_mismatch", "Artifact does not belong to this project")
            rel = str(row["storage_relpath"])
            self._conn.execute("DELETE FROM project_artifacts WHERE artifact_id = ?", (artifact_id,))
            # Keep project's last_bitstream metadata aligned with newest remaining stored artifact.
            latest = self._conn.execute(
                "SELECT filename, sha256, size_bytes FROM project_artifacts WHERE project_id = ? AND status = 'stored' ORDER BY rowid DESC LIMIT 1",
                (proj["project_id"],),
            ).fetchone()
            now = _iso(_now_dt())
            if latest is not None:
                self._conn.execute(
                    "UPDATE projects SET last_bitstream_name = ?, last_bitstream_sha256 = ?, last_bitstream_size = ?, updated_at = ? WHERE project_id = ?",
                    (latest["filename"], latest["sha256"], int(latest["size_bytes"]), now, proj["project_id"]),
                )
            else:
                self._conn.execute(
                    "UPDATE projects SET last_bitstream_name = NULL, last_bitstream_sha256 = NULL, last_bitstream_size = NULL, updated_at = ? WHERE project_id = ?",
                    (now, proj["project_id"]),
                )
            self._conn.commit()
        self._safe_unlink_in_dir(self.project_artifacts_dir, str(self.project_artifacts_dir / rel))
        self.audit(
            "user",
            viewer["user_id"],
            "project_artifact_delete",
            "ok",
            resource_type="artifact",
            resource_id=artifact_id,
            details={"project_id": proj["project_id"], "filename": row["filename"]},
        )

    def update_project_last_bitstream(
        self,
        project_id: str,
        viewer: Dict[str, object],
        *,
        filename: str,
        sha256: str,
        size_bytes: int,
        job_id: Optional[str] = None,
    ) -> Dict[str, object]:
        proj = self.get_project(project_id, viewer=viewer)
        now = _iso(_now_dt())
        with self._lock:
            self._conn.execute(
                """
                UPDATE projects
                SET last_bitstream_name = ?,
                    last_bitstream_sha256 = ?,
                    last_bitstream_size = ?,
                    updated_at = ?
                WHERE project_id = ?
                """,
                (filename, sha256, int(size_bytes), now, proj["project_id"]),
            )
            self._conn.commit()
        details: Dict[str, object] = {"filename": filename, "sha256": sha256, "size_bytes": int(size_bytes)}
        if job_id:
            details["job_id"] = job_id
        self.audit(
            "user",
            viewer["user_id"],
            "project_bitstream_linked",
            "ok",
            resource_type="project",
            resource_id=proj["project_id"],
            details=details,
        )
        return self.get_project(proj["project_id"], viewer=viewer)

    # ---- Admin Portal Management, Analytics & Exports ----
    def admin_list_users(self, *, search: str = "", status: str = "", role: str = "") -> List[Dict[str, object]]:
        clauses = ["1=1"]
        params: List[object] = []
        if status in ("active", "pending", "suspended"):
            clauses.append("u.status = ?")
            params.append(status)
        if role in ("user", "admin"):
            clauses.append("u.role = ?")
            params.append(role)
        q = (search or "").strip().lower()
        if q:
            like = f"%{q}%"
            clauses.append("(LOWER(u.username) LIKE ? OR LOWER(COALESCE(u.full_name,'')) LIKE ? OR LOWER(COALESCE(u.email,'')) LIKE ?)")
            params.extend([like, like, like])
        sql = f"""
            SELECT u.user_id, u.username, u.role, u.full_name, u.email, u.status, u.created_at, u.updated_at,
                   (SELECT COUNT(*) FROM projects p WHERE p.user_id = u.user_id) AS project_count,
                   (SELECT COUNT(*) FROM reservations r WHERE r.user_id = u.user_id AND r.status = 'active') AS active_reservations,
                   (SELECT COUNT(*) FROM remote_jobs j WHERE j.user_id = u.user_id) AS job_count
            FROM users u
            WHERE {' AND '.join(clauses)}
            ORDER BY u.created_at DESC
        """
        with self._lock:
            rows = self._conn.execute(sql, params).fetchall()
        return [
            {
                **self._user_public_dict(r),
                "project_count": int(r["project_count"]),
                "active_reservations": int(r["active_reservations"]),
                "job_count": int(r["job_count"]),
            }
            for r in rows
        ]

    def admin_get_user_detail(self, user_id: str) -> Dict[str, object]:
        with self._lock:
            u = self._conn.execute("SELECT * FROM users WHERE user_id = ?", (user_id,)).fetchone()
            if u is None:
                raise ServerStoreError(404, "user_not_found", f"User '{user_id}' not found")
            res_rows = self._conn.execute(
                "SELECT reservation_id, board_id, status, created_at, expires_at, released_at FROM reservations WHERE user_id = ? ORDER BY created_at DESC LIMIT 30",
                (user_id,),
            ).fetchall()
            job_rows = self._conn.execute(
                "SELECT job_id, board_id, filename, status, hardware_test_status, return_code, created_at, finished_at FROM remote_jobs WHERE user_id = ? ORDER BY rowid DESC LIMIT 30",
                (user_id,),
            ).fetchall()
            proj_cnt = self._conn.execute("SELECT COUNT(*) FROM projects WHERE user_id = ?", (user_id,)).fetchone()[0]
        return {
            "user": self._user_public_dict(u),
            "project_count": int(proj_cnt),
            "reservations": [dict(r) for r in res_rows],
            "jobs": [dict(r) for r in job_rows],
        }

    def admin_set_user_status(self, admin_user: Dict[str, object], target_user_id: str, new_status: str) -> Dict[str, object]:
        if new_status not in ("active", "pending", "suspended"):
            raise ServerStoreError(400, "invalid_status", "Status must be active, pending, or suspended")
        now = _iso(_now_dt())
        with self._lock:
            target = self._conn.execute("SELECT * FROM users WHERE user_id = ?", (target_user_id,)).fetchone()
            if target is None:
                raise ServerStoreError(404, "user_not_found", f"User '{target_user_id}' not found")
            if new_status != "active" and target["user_id"] == admin_user["user_id"]:
                raise ServerStoreError(409, "self_lockout_blocked", "Administrators cannot suspend or deactivate their own account.")
            if new_status != "active" and target["role"] == "admin" and (target["status"] or "active") == "active":
                active_admins = self._conn.execute("SELECT COUNT(*) FROM users WHERE role = 'admin' AND status = 'active'").fetchone()[0]
                if active_admins <= 1:
                    raise ServerStoreError(409, "last_admin_protected", "Cannot suspend the last active administrator.")
            self._conn.execute(
                "UPDATE users SET status = ?, updated_at = ? WHERE user_id = ?",
                (new_status, now, target_user_id),
            )
            if new_status != "active":
                self._conn.execute("UPDATE sessions SET revoked = 1 WHERE user_id = ?", (target_user_id,))
            self._conn.commit()
            updated = self._conn.execute("SELECT * FROM users WHERE user_id = ?", (target_user_id,)).fetchone()
        self.audit(
            "admin",
            admin_user["user_id"],
            f"user_status_{new_status}",
            "ok",
            resource_type="user",
            resource_id=target_user_id,
            details={"username": target["username"], "previous_status": target["status"], "new_status": new_status},
        )
        return self._user_public_dict(updated)

    def admin_set_user_role(self, admin_user: Dict[str, object], target_user_id: str, new_role: str) -> Dict[str, object]:
        if new_role not in ("user", "admin"):
            raise ServerStoreError(400, "invalid_role", "Role must be 'user' or 'admin'")
        now = _iso(_now_dt())
        with self._lock:
            target = self._conn.execute("SELECT * FROM users WHERE user_id = ?", (target_user_id,)).fetchone()
            if target is None:
                raise ServerStoreError(404, "user_not_found", f"User '{target_user_id}' not found")
            if target["user_id"] == admin_user["user_id"]:
                raise ServerStoreError(409, "self_lockout_blocked", "Administrators cannot modify their own role.")
            if target["role"] == "admin" and new_role != "admin" and (target["status"] or "active") == "active":
                active_admins = self._conn.execute("SELECT COUNT(*) FROM users WHERE role = 'admin' AND status = 'active'").fetchone()[0]
                if active_admins <= 1:
                    raise ServerStoreError(409, "last_admin_protected", "Cannot demote the last active administrator.")
            self._conn.execute(
                "UPDATE users SET role = ?, updated_at = ? WHERE user_id = ?",
                (new_role, now, target_user_id),
            )
            self._conn.commit()
            updated = self._conn.execute("SELECT * FROM users WHERE user_id = ?", (target_user_id,)).fetchone()
        self.audit(
            "admin",
            admin_user["user_id"],
            "user_role_change",
            "ok",
            resource_type="user",
            resource_id=target_user_id,
            details={"username": target["username"], "previous_role": target["role"], "new_role": new_role},
        )
        return self._user_public_dict(updated)

    def admin_list_reservations(
        self,
        *,
        status: str = "",
        board_id: str = "",
        user_query: str = "",
        limit: int = 100,
    ) -> List[Dict[str, object]]:
        self.expire_reservations()
        lim = max(1, min(int(limit), 300))
        clauses = ["1=1"]
        params: List[object] = []
        if status in ("active", "released", "expired", "cancelled"):
            clauses.append("r.status = ?")
            params.append(status)
        if board_id:
            clauses.append("r.board_id = ?")
            params.append(board_id)
        uq = (user_query or "").strip().lower()
        if uq:
            clauses.append("LOWER(u.username) LIKE ?")
            params.append(f"%{uq}%")
        params.append(lim)
        with self._lock:
            rows = self._conn.execute(
                f"""
                SELECT r.reservation_id, r.board_id, r.user_id, u.username, r.status,
                       r.created_at, r.expires_at, r.released_at,
                       (SELECT COUNT(*) FROM remote_jobs j WHERE j.reservation_id = r.reservation_id) AS job_count
                FROM reservations r JOIN users u ON u.user_id = r.user_id
                WHERE {' AND '.join(clauses)}
                ORDER BY r.created_at DESC
                LIMIT ?
                """,
                params,
            ).fetchall()
        return [dict(r) for r in rows]

    def admin_cancel_reservation(self, admin_user: Dict[str, object], reservation_id: str) -> Dict[str, object]:
        now = _iso(_now_dt())
        p_cln: List[Dict[str, object]] = []
        p_can: List[Tuple[str, str]] = []
        with self._lock:
            try:
                res = self._conn.execute("SELECT * FROM reservations WHERE reservation_id = ?", (reservation_id,)).fetchone()
                if res is None:
                    raise ServerStoreError(404, "reservation_not_found", f"Reservation '{reservation_id}' not found")
                if res["status"] not in ("active", "releasing"):
                    raise ServerStoreError(409, "reservation_not_active", f"Reservation is already '{res['status']}'")
                out = self._initiate_cleanup_for_reservation_locked(
                    res,
                    close_status="cancelled",
                    trigger="admin_cancel",
                    actor_id=str(admin_user["user_id"]),
                    now_s=now,
                    reject_active_program=True,
                    pending_cleanups=p_cln,
                    pending_cancels=p_can,
                )
                self._conn.commit()
                self._publish_pending_locked(p_cln, p_can)
            except Exception:
                self._conn.rollback()
                raise
            updated = self._conn.execute(
                """
                SELECT r.reservation_id, r.board_id, r.user_id, u.username, r.status, r.created_at, r.expires_at, r.released_at
                FROM reservations r JOIN users u ON u.user_id = r.user_id
                WHERE r.reservation_id = ?
                """,
                (reservation_id,),
            ).fetchone()
        self.audit(
            "admin",
            admin_user["user_id"],
            "admin_reservation_cancel",
            "ok",
            resource_type="reservation",
            resource_id=reservation_id,
            details={"board_id": res["board_id"], "owner_user_id": res["user_id"], "cleanup_required": out["cleanup_required"]},
        )
        d = dict(updated)
        if out.get("cleanup_job"):
            d["cleanup_job_id"] = out["cleanup_job"]["job_id"]  # type: ignore[index]
        d["cleanup_required"] = bool(out["cleanup_required"])
        return d

    def admin_list_jobs(
        self,
        *,
        user_query: str = "",
        board_id: str = "",
        status: str = "",
        date_from: str = "",
        date_to: str = "",
        failed_only: bool = False,
        limit: int = 100,
    ) -> List[Dict[str, object]]:
        lim = max(1, min(int(limit), 300))
        clauses = ["1=1"]
        params: List[object] = []
        if failed_only:
            clauses.append("j.status = 'failed'")
        elif status in ALL_JOB_STATUSES:
            clauses.append("j.status = ?")
            params.append(status)
        if board_id:
            clauses.append("j.board_id = ?")
            params.append(board_id)
        uq = (user_query or "").strip().lower()
        if uq:
            clauses.append("LOWER(u.username) LIKE ?")
            params.append(f"%{uq}%")
        if date_from:
            clauses.append("j.created_at >= ?")
            params.append(date_from)
        if date_to:
            clauses.append("j.created_at <= ?")
            params.append(date_to + "T23:59:59+00:00" if len(date_to) == 10 else date_to)
        params.append(lim)
        with self._lock:
            rows = self._conn.execute(
                f"""
                SELECT j.*, u.username
                FROM remote_jobs j JOIN users u ON u.user_id = j.user_id
                WHERE {' AND '.join(clauses)}
                ORDER BY j.rowid DESC
                LIMIT ?
                """,
                params,
            ).fetchall()
        out = []
        for r in rows:
            d = self._job_dict(r)
            d["username"] = r["username"]
            out.append(d)
        return out

    def admin_list_projects_and_files(self) -> Dict[str, object]:
        with self._lock:
            proj_rows = self._conn.execute(
                """
                SELECT p.*, u.username,
                       (SELECT COUNT(*) FROM project_artifacts a WHERE a.project_id = p.project_id AND a.status = 'stored') AS artifact_count
                FROM projects p JOIN users u ON u.user_id = p.user_id
                ORDER BY p.updated_at DESC
                """
            ).fetchall()
            art_rows = self._conn.execute(
                """
                SELECT j.job_id, j.filename, j.board_id, j.size_bytes, j.sha256,
                       j.status, j.created_at, j.bitstream_purged_at, u.username
                FROM remote_jobs j JOIN users u ON u.user_id = j.user_id
                ORDER BY j.rowid DESC LIMIT 200
                """
            ).fetchall()
            lib_rows = self._conn.execute(
                """
                SELECT a.artifact_id, a.project_id, a.filename, a.file_type,
                       a.size_bytes, a.sha256, a.target_part, a.status,
                       a.created_at, p.name AS project_name, u.username
                FROM project_artifacts a
                JOIN projects p ON p.project_id = a.project_id
                JOIN users u ON u.user_id = a.user_id
                ORDER BY a.rowid DESC LIMIT 200
                """
            ).fetchall()
        return {
            "projects": [dict(r) for r in proj_rows],
            "artifacts": [dict(r) for r in art_rows],
            "project_artifacts": [dict(r) for r in lib_rows],
            "storage": self.bitstream_storage_stats(),
        }

    def _job_duration_ms(self, row: sqlite3.Row) -> Optional[float]:
        raw = row["result_json"]
        if raw:
            try:
                ms = json.loads(raw).get("duration_ms")
                if isinstance(ms, (int, float)) and ms >= 0:
                    return float(ms)
            except (json.JSONDecodeError, AttributeError):
                pass
        if row["created_at"] and row["finished_at"]:
            try:
                t0 = datetime.fromisoformat(row["created_at"])
                t1 = datetime.fromisoformat(row["finished_at"])
                diff = (t1 - t0).total_seconds() * 1000.0
                if diff >= 0:
                    return diff
            except ValueError:
                pass
        return None

    def admin_analytics(self, *, connected_ids: Optional[set] = None) -> Dict[str, object]:
        self.expire_stale_gateways()
        self.expire_reservations()
        now_dt = _now_dt()
        days_14 = [(now_dt - timedelta(days=i)).strftime("%Y-%m-%d") for i in range(13, -1, -1)]
        reg_by_day: Dict[str, int] = {d: 0 for d in days_14}
        jobs_ok_by_day: Dict[str, int] = {d: 0 for d in days_14}
        jobs_fail_by_day: Dict[str, int] = {d: 0 for d in days_14}
        cut_1d = (now_dt - timedelta(days=1)).isoformat()
        cut_7d = (now_dt - timedelta(days=7)).isoformat()
        cut_30d = (now_dt - timedelta(days=30)).isoformat()

        with self._lock:
            u_rows = self._conn.execute("SELECT status, created_at FROM users").fetchall()
            r_rows = self._conn.execute("SELECT board_id, status, created_at, expires_at, released_at FROM reservations").fetchall()
            j_rows = self._conn.execute("SELECT job_id, board_id, filename, status, created_at, finished_at, result_json, error_message, user_id FROM remote_jobs ORDER BY rowid DESC").fetchall()
            audit_rows = self._conn.execute("SELECT id, timestamp, actor_type, actor_id, action, resource_type, resource_id, outcome FROM audit_log ORDER BY id DESC LIMIT 12").fetchall()

        boards = self.list_boards()
        gateways = self.list_gateways(connected_ids=connected_ids)
        storage = self.bitstream_storage_stats()

        user_counts = {"total": len(u_rows), "active": 0, "pending": 0, "suspended": 0}
        for ur in u_rows:
            st = (ur["status"] or "active")
            if st in user_counts:
                user_counts[st] += 1
            day = str(ur["created_at"] or "")[:10]
            if day in reg_by_day:
                reg_by_day[day] += 1

        board_counts = {"total": len(boards), "available": 0, "reserved": 0, "programming": 0, "maintenance": 0, "offline": 0}
        for b in boards:
            av = b["availability"]
            if av == "available":
                board_counts["available"] += 1
            elif av == "reserved":
                board_counts["reserved"] += 1
            elif av == "busy":
                board_counts["programming"] += 1
            elif av == "maintenance":
                board_counts["maintenance"] += 1
            else:
                board_counts["offline"] += 1

        res_durations: List[float] = []
        res_counts = {"total": len(r_rows), "active": 0, "released": 0, "expired": 0, "cancelled": 0}
        for rr in r_rows:
            st = rr["status"]
            if st in res_counts:
                res_counts[st] += 1
            end_s = rr["released_at"] or (rr["expires_at"] if st == "expired" else None)
            if rr["created_at"] and end_s:
                try:
                    dur_s = (datetime.fromisoformat(end_s) - datetime.fromisoformat(rr["created_at"])).total_seconds()
                    if dur_s >= 0:
                        res_durations.append(dur_s)
                except ValueError:
                    pass

        job_counts = {"total": len(j_rows), "succeeded": 0, "failed": 0, "cancelled": 0, "active": 0, "daily": 0, "weekly": 0, "monthly": 0}
        job_durs_ms: List[float] = []
        jobs_per_board: Dict[str, int] = {}
        failed_recent: List[Dict[str, object]] = []
        for jr in j_rows:
            st = jr["status"]
            if st == "programmed":
                job_counts["succeeded"] += 1
            elif st == "failed":
                job_counts["failed"] += 1
                if len(failed_recent) < 8:
                    failed_recent.append({"job_id": jr["job_id"], "board_id": jr["board_id"], "filename": jr["filename"], "error_message": jr["error_message"], "created_at": jr["created_at"]})
            elif st == "cancelled":
                job_counts["cancelled"] += 1
            else:
                job_counts["active"] += 1
            c_at = str(jr["created_at"] or "")
            if c_at >= cut_1d:
                job_counts["daily"] += 1
            if c_at >= cut_7d:
                job_counts["weekly"] += 1
            if c_at >= cut_30d:
                job_counts["monthly"] += 1
            day = c_at[:10]
            if day in jobs_ok_by_day:
                if st == "programmed":
                    jobs_ok_by_day[day] += 1
                elif st == "failed":
                    jobs_fail_by_day[day] += 1
            dur = self._job_duration_ms(jr)
            if dur is not None:
                job_durs_ms.append(dur)
            jobs_per_board[jr["board_id"]] = jobs_per_board.get(jr["board_id"], 0) + 1

        avg_prog_ms = round(sum(job_durs_ms) / len(job_durs_ms), 1) if job_durs_ms else None
        avg_res_s = round(sum(res_durations) / len(res_durations), 1) if res_durations else None
        board_util = sorted(
            [{"board_id": bid, "job_count": cnt} for bid, cnt in jobs_per_board.items()],
            key=lambda x: (-x["job_count"], x["board_id"]),
        )
        return {
            "users": user_counts,
            "boards": board_counts,
            "reservations": res_counts,
            "jobs": job_counts,
            "avg_programming_duration_ms": avg_prog_ms,
            "avg_reservation_duration_seconds": avg_res_s,
            "storage": storage,
            "trends": {
                "days": days_14,
                "registrations": [reg_by_day[d] for d in days_14],
                "jobs_succeeded": [jobs_ok_by_day[d] for d in days_14],
                "jobs_failed": [jobs_fail_by_day[d] for d in days_14],
            },
            "board_utilization": board_util,
            "recent_failed_jobs": failed_recent,
            "recent_activity": [dict(a) for a in audit_rows],
            "gateways": gateways,
        }

    def admin_export_csv(self, kind: str) -> str:
        buf = io.StringIO()
        writer = csv.writer(buf)
        if kind == "users":
            writer.writerow(["user_id", "username", "full_name", "email", "role", "status", "created_at", "project_count", "job_count"])
            for u in self.admin_list_users():
                writer.writerow([_csv_safe(u[k]) for k in ("user_id", "username", "full_name", "email", "role", "status", "created_at", "project_count", "job_count")])
        elif kind == "jobs":
            writer.writerow(["job_id", "username", "board_id", "filename", "size_bytes", "sha256", "status", "hardware_test_status", "return_code", "created_at", "finished_at"])
            for j in self.admin_list_jobs(limit=300):
                writer.writerow([_csv_safe(j[k]) for k in ("job_id", "username", "board_id", "filename", "size_bytes", "sha256", "status", "hardware_test_status", "return_code", "created_at", "finished_at")])
        elif kind == "reservations":
            writer.writerow(["reservation_id", "username", "board_id", "status", "created_at", "expires_at", "released_at", "job_count"])
            for r in self.admin_list_reservations(limit=300):
                writer.writerow([_csv_safe(r[k]) for k in ("reservation_id", "username", "board_id", "status", "created_at", "expires_at", "released_at", "job_count")])
        elif kind == "audit":
            writer.writerow(["id", "timestamp", "actor_type", "actor_id", "action", "resource_type", "resource_id", "outcome"])
            for a in self.list_audit_logs(limit=500):
                writer.writerow([_csv_safe(a[k]) for k in ("id", "timestamp", "actor_type", "actor_id", "action", "resource_type", "resource_id", "outcome")])
        else:
            raise ServerStoreError(400, "invalid_report_kind", "Report kind must be users, jobs, reservations, or audit")
        return buf.getvalue()

    # ------------------------------------------------------------------
    # M25.2 Manual Governance: Workflow A (Quarantine) & Workflow B (Dual-Control)
    # ------------------------------------------------------------------

    def _resolve_board_family_and_profile_locked(self, board_row: sqlite3.Row) -> Tuple[str, Optional[str]]:
        bid = str(board_row["board_id"])
        keys = set(board_row.keys())
        slot_row = self._conn.execute(
            "SELECT board_family, configuration_profile FROM physical_slots WHERE slot_id = ?",
            (bid,),
        ).fetchone()
        if slot_row is not None:
            fam = str(slot_row["board_family"] or bid).strip().lower()
            cfg = str(slot_row["configuration_profile"]).strip().lower() if slot_row["configuration_profile"] else None
            return fam, cfg
        cfg = (
            str(board_row["configuration_profile"]).strip().lower()
            if ("configuration_profile" in keys and board_row["configuration_profile"])
            else None
        )
        prof = SUPPORTED_BOARDS.get(bid.lower())
        if prof is not None:
            return prof.board_id, cfg
        part_l = str(board_row["fpga_part"] or "").strip().lower()
        match = next((p for p in SUPPORTED_BOARDS.values() if p.fpga_part.lower() == part_l), None)
        return (match.board_id if match is not None else bid.lower()), cfg

    def resolve_quarantine(
        self,
        admin_user: Dict[str, object],
        board_id: str,
        *,
        target_state: str,
        manual_attestation_ref: str,
        notes: str = "",
    ) -> Dict[str, object]:
        """Workflow A: single-admin quarantine resolution (strictly manual_maintenance or unknown_dirty).

        Never transitions a board to IDLE/AVAILABLE and never creates/modifies remote_jobs.
        """
        if str(admin_user.get("role") or "") != "admin":
            raise ServerStoreError(403, "admin_required", "Admin privileges required to resolve quarantine")
        if self.is_startup_reconciling():
            raise ServerStoreError(503, "startup_reconciling", "Server is completing startup reconciliation. Please retry shortly.")
        bid = str(board_id or "").strip()
        if not bid or not SAFE_ID_RE.match(bid):
            raise ServerStoreError(400, "invalid_board_id", "Invalid board_id")
        tgt = str(target_state or "").strip().lower()
        if tgt not in ("manual_maintenance", CleanupState.UNKNOWN_DIRTY.value):
            raise ServerStoreError(
                400,
                "invalid_target_state",
                "Quarantine resolution target_state must be 'manual_maintenance' or 'unknown_dirty' (never 'idle')",
            )
        if not _is_valid_raw_token(manual_attestation_ref, max_len=128):
            raise ServerStoreError(
                400,
                "invalid_attestation_ref",
                "A non-empty manual_attestation_ref (<=128 chars, no control characters) is required",
            )
        clean_notes = _strip_ctrl(notes or "", 500)
        res_id = f"mqr-{uuid.uuid4().hex}"
        new_cycle_id = uuid.uuid4().hex
        now_s = _iso(_now_dt())

        with self._lock:
            try:
                board = self._conn.execute("SELECT * FROM boards WHERE board_id = ?", (bid,)).fetchone()
                if board is None:
                    raise ServerStoreError(404, "board_not_found", f"Board '{bid}' not found")
                prev_state = str(board["cleanup_state"] or CleanupState.UNKNOWN_DIRTY.value).strip().lower()
                if prev_state not in (CleanupState.QUARANTINED.value, CleanupState.CLEANUP_FAILED.value):
                    raise ServerStoreError(
                        409,
                        "not_quarantined",
                        f"Board '{bid}' is in state '{prev_state}', not quarantined or cleanup_failed",
                    )
                if self._conn.execute(
                    "SELECT 1 FROM reservations WHERE board_id = ? AND status IN ('active', 'releasing')",
                    (bid,),
                ).fetchone():
                    raise ServerStoreError(409, "board_reserved", f"Board '{bid}' has an active or releasing reservation")
                active_sql = _sql_in(ALL_ACTIVE_JOB_STATUSES)
                if self._conn.execute(
                    f"SELECT 1 FROM remote_jobs WHERE board_id = ? AND status IN ({active_sql})",
                    (bid,),
                ).fetchone():
                    raise ServerStoreError(409, "board_busy", f"Board '{bid}' has an active job in progress")

                maint_flag = 1 if tgt == "manual_maintenance" else 0
                maint_note = f"Manual maintenance ({manual_attestation_ref})"[:200] if maint_flag else None
                self._conn.execute(
                    """
                    UPDATE boards
                    SET cleanup_state = ?,
                        dirty_flag = 1,
                        recovery_blocked = 1,
                        recovery_reason = ?,
                        cleanup_cycle_id = ?,
                        maintenance_mode = ?,
                        maintenance_note = ?,
                        cleanup_error_json = NULL,
                        last_cleaned_at = NULL,
                        last_cleanup_job_id = NULL,
                        last_clean_boot_id = NULL,
                        last_clean_serial = NULL,
                        last_clean_usb_path = NULL,
                        last_clean_source = NULL,
                        last_manual_verification_id = NULL,
                        updated_at = ?
                    WHERE board_id = ?
                    """,
                    (
                        tgt,
                        f"Quarantine resolved to {tgt}; verified cleanup required",
                        new_cycle_id,
                        maint_flag,
                        maint_note,
                        now_s,
                        bid,
                    ),
                )
                self._conn.execute(
                    """
                    INSERT INTO manual_quarantine_resolutions (
                        resolution_id, board_id, admin_user_id, previous_cleanup_state,
                        target_cleanup_state, manual_attestation_ref, investigation_notes,
                        cleanup_cycle_id, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        res_id, bid, str(admin_user["user_id"]), prev_state,
                        tgt, manual_attestation_ref, clean_notes, new_cycle_id, now_s,
                    ),
                )
                self._conn.commit()
            except ServerStoreError:
                self._conn.rollback()
                raise
            except Exception:
                self._conn.rollback()
                raise

        self.audit(
            "admin",
            str(admin_user["user_id"]),
            "quarantine_resolved",
            "ok",
            resource_type="board",
            resource_id=bid,
            details={
                "resolution_id": res_id,
                "previous_state": prev_state,
                "target_state": tgt,
                "manual_attestation_ref": manual_attestation_ref,
                "cleanup_cycle_id": new_cycle_id,
            },
        )
        return {
            "resolution": {
                "resolution_id": res_id,
                "board_id": bid,
                "admin_user_id": str(admin_user["user_id"]),
                "previous_cleanup_state": prev_state,
                "target_cleanup_state": tgt,
                "manual_attestation_ref": manual_attestation_ref,
                "investigation_notes": clean_notes,
                "cleanup_cycle_id": new_cycle_id,
                "created_at": now_s,
            },
            "board": self.get_board(bid),
        }

    def submit_manual_cleanup_verification(
        self,
        operator_user: Dict[str, object],
        board_id: str,
        *,
        checklist_id: str,
        checklist_revision: int,
        cleanup_cycle_id: str,
        board_identity_ref: str,
        evidence_refs: List[str],
        evidence_sha256: str,
        notes: str = "",
    ) -> Dict[str, object]:
        """Workflow B Step 1: operator submits manual cleanup evidence bound to current cycle."""
        if str(operator_user.get("role") or "") != "admin":
            raise ServerStoreError(403, "admin_required", "Authorized operator/admin privileges required")
        if self.is_startup_reconciling():
            raise ServerStoreError(503, "startup_reconciling", "Server is completing startup reconciliation. Please retry shortly.")
        bid = str(board_id or "").strip()
        if not bid or not SAFE_ID_RE.match(bid):
            raise ServerStoreError(400, "invalid_board_id", "Invalid board_id")
        if not _is_valid_raw_token(cleanup_cycle_id, max_len=128):
            raise ServerStoreError(400, "invalid_cleanup_cycle", "cleanup_cycle_id is required")
        if not _is_valid_raw_token(board_identity_ref, max_len=128):
            raise ServerStoreError(400, "invalid_board_identity", "board_identity_ref is required")
        if not isinstance(evidence_refs, list) or not evidence_refs or len(evidence_refs) > 20:
            raise ServerStoreError(400, "invalid_evidence_refs", "evidence_refs must be a non-empty list of 1..20 items")
        clean_refs: List[str] = []
        for er in evidence_refs:
            if not _is_valid_raw_token(er, max_len=256):
                raise ServerStoreError(400, "invalid_evidence_refs", "Each evidence reference must be a valid non-empty string")
            clean_refs.append(er)
        if not isinstance(evidence_sha256, str) or not re.fullmatch(r"[0-9a-f]{64}", evidence_sha256):
            raise ServerStoreError(400, "invalid_evidence_sha256", "evidence_sha256 must be a 64-character lowercase hex digest")
        clean_notes = _strip_ctrl(notes or "", 500)
        ver_id = f"mcv-{uuid.uuid4().hex}"
        now_s = _iso(_now_dt())

        with self._lock:
            try:
                board = self._conn.execute("SELECT * FROM boards WHERE board_id = ?", (bid,)).fetchone()
                if board is None:
                    raise ServerStoreError(404, "board_not_found", f"Board '{bid}' not found")
                cstate = str(board["cleanup_state"] or CleanupState.UNKNOWN_DIRTY.value).strip().lower()
                if cstate in (CleanupState.QUARANTINED.value, CleanupState.CLEANUP_FAILED.value):
                    raise ServerStoreError(
                        409,
                        "board_quarantined",
                        f"Board '{bid}' is quarantined; resolve quarantine via Workflow A before submitting manual cleanup verification",
                    )
                if self._conn.execute(
                    "SELECT 1 FROM reservations WHERE board_id = ? AND status IN ('active', 'releasing')",
                    (bid,),
                ).fetchone():
                    raise ServerStoreError(409, "board_reserved", f"Board '{bid}' has an active or releasing reservation")
                active_sql = _sql_in(ALL_ACTIVE_JOB_STATUSES)
                if self._conn.execute(
                    f"SELECT 1 FROM remote_jobs WHERE board_id = ? AND status IN ({active_sql})",
                    (bid,),
                ).fetchone():
                    raise ServerStoreError(409, "board_busy", f"Board '{bid}' has an active job in progress")
                b_cycle = str(board["cleanup_cycle_id"] or "").strip()
                if not b_cycle or b_cycle != cleanup_cycle_id:
                    raise ServerStoreError(
                        409,
                        "cleanup_cycle_mismatch",
                        "Submitted cleanup_cycle_id does not match the board's active cleanup_cycle_id",
                    )
                fam, cfg_prof = self._resolve_board_family_and_profile_locked(board)
                try:
                    spec = validate_checklist_reference(
                        checklist_id, checklist_revision,
                        board_family=fam, configuration_profile=cfg_prof,
                    )
                except ManualChecklistError as exc:
                    raise ServerStoreError(400, exc.code, exc.message) from exc
                slot_row = self._conn.execute(
                    "SELECT ftdi_serial, usb_path FROM physical_slots WHERE slot_id = ?",
                    (bid,),
                ).fetchone()
                if slot_row is not None:
                    pin_ser = str(slot_row["ftdi_serial"] or "").strip().lower() or None
                    pin_path = str(slot_row["usb_path"] or "").strip().lower() or None
                    got_ref = board_identity_ref.lower()
                    if pin_ser and got_ref != pin_ser:
                        raise ServerStoreError(409, "board_identity_mismatch", f"board_identity_ref must match pinned serial for '{bid}'")
                    if (not pin_ser) and pin_path and got_ref != pin_path:
                        raise ServerStoreError(409, "board_identity_mismatch", f"board_identity_ref must match pinned usb_path for '{bid}'")

                self._conn.execute(
                    """
                    INSERT INTO manual_cleanup_verifications (
                        verification_id, board_id, cleanup_cycle_id, checklist_id,
                        checklist_revision, operator_id, operator_performed_at,
                        board_identity_ref, evidence_refs_json, evidence_sha256,
                        notes, status, approver_id, approved_at, rejection_reason, created_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 'pending_approval', NULL, NULL, NULL, ?)
                    """,
                    (
                        ver_id, bid, cleanup_cycle_id, spec.checklist_id,
                        spec.revision, str(operator_user["user_id"]), now_s,
                        board_identity_ref, json.dumps(clean_refs), evidence_sha256,
                        clean_notes, now_s,
                    ),
                )
                self._conn.commit()
            except ServerStoreError:
                self._conn.rollback()
                raise
            except Exception:
                self._conn.rollback()
                raise

        self.audit(
            "admin",
            str(operator_user["user_id"]),
            "manual_cleanup_submitted",
            "ok",
            resource_type="board",
            resource_id=bid,
            details={
                "verification_id": ver_id,
                "checklist_id": spec.checklist_id,
                "checklist_revision": spec.revision,
                "cleanup_cycle_id": cleanup_cycle_id,
                "evidence_sha256": evidence_sha256,
            },
        )
        return self.get_manual_cleanup_verification(ver_id)

    def _mcv_row_to_dict(self, row: sqlite3.Row) -> Dict[str, object]:
        try:
            refs = json.loads(row["evidence_refs_json"]) if row["evidence_refs_json"] else []
        except (TypeError, json.JSONDecodeError):
            refs = []
        return {
            "verification_id": row["verification_id"],
            "board_id": row["board_id"],
            "cleanup_cycle_id": row["cleanup_cycle_id"],
            "checklist_id": row["checklist_id"],
            "checklist_revision": row["checklist_revision"],
            "operator_id": row["operator_id"],
            "operator_performed_at": row["operator_performed_at"],
            "board_identity_ref": row["board_identity_ref"],
            "evidence_refs": refs if isinstance(refs, list) else [],
            "evidence_sha256": row["evidence_sha256"],
            "notes": row["notes"],
            "status": row["status"],
            "approver_id": row["approver_id"],
            "approved_at": row["approved_at"],
            "rejection_reason": row["rejection_reason"],
            "created_at": row["created_at"],
        }

    def get_manual_cleanup_verification(self, verification_id: str) -> Dict[str, object]:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM manual_cleanup_verifications WHERE verification_id = ?",
                (verification_id,),
            ).fetchone()
            if row is None:
                raise ServerStoreError(404, "verification_not_found", f"Verification '{verification_id}' not found")
            return self._mcv_row_to_dict(row)

    def approve_manual_cleanup_verification(
        self,
        approver_user: Dict[str, object],
        verification_id: str,
        *,
        decision: str = "approve",
        reason: str = "",
    ) -> Dict[str, object]:
        """Workflow B Step 2: distinct authorized approver approves or rejects pending verification."""
        if str(approver_user.get("role") or "") != "admin":
            raise ServerStoreError(403, "admin_required", "Authorized approver/admin privileges required")
        if self.is_startup_reconciling():
            raise ServerStoreError(503, "startup_reconciling", "Server is completing startup reconciliation. Please retry shortly.")
        vid = str(verification_id or "").strip()
        dec = str(decision or "approve").strip().lower()
        if dec not in ("approve", "reject"):
            raise ServerStoreError(400, "invalid_decision", "decision must be 'approve' or 'reject'")
        clean_reason = _strip_ctrl(reason or "", 300)
        approver_id = str(approver_user["user_id"])
        now_s = _iso(_now_dt())

        with self._lock:
            try:
                vrow = self._conn.execute(
                    "SELECT * FROM manual_cleanup_verifications WHERE verification_id = ?",
                    (vid,),
                ).fetchone()
                if vrow is None:
                    raise ServerStoreError(404, "verification_not_found", f"Verification '{vid}' not found")
                if str(vrow["status"]) != "pending_approval":
                    raise ServerStoreError(409, "verification_not_pending", f"Verification '{vid}' is already '{vrow['status']}'")
                if approver_id == str(vrow["operator_id"]):
                    raise ServerStoreError(
                        403,
                        "self_approval_forbidden",
                        "Operator cannot approve or reject their own manual cleanup verification",
                    )
                bid = str(vrow["board_id"])
                if dec == "reject":
                    self._conn.execute(
                        """
                        UPDATE manual_cleanup_verifications
                        SET status = 'rejected', approver_id = ?, approved_at = ?, rejection_reason = ?
                        WHERE verification_id = ? AND status = 'pending_approval'
                        """,
                        (approver_id, now_s, clean_reason, vid),
                    )
                    self._conn.commit()
                else:
                    board = self._conn.execute("SELECT * FROM boards WHERE board_id = ?", (bid,)).fetchone()
                    if board is None:
                        raise ServerStoreError(404, "board_not_found", f"Board '{bid}' not found")
                    cstate = str(board["cleanup_state"] or CleanupState.UNKNOWN_DIRTY.value).strip().lower()
                    if cstate in (CleanupState.QUARANTINED.value, CleanupState.CLEANUP_FAILED.value):
                        raise ServerStoreError(409, "board_quarantined", f"Board '{bid}' is quarantined; cannot approve manual cleanup")
                    if self._conn.execute(
                        "SELECT 1 FROM reservations WHERE board_id = ? AND status IN ('active', 'releasing')",
                        (bid,),
                    ).fetchone():
                        raise ServerStoreError(409, "board_reserved", f"Board '{bid}' has an active or releasing reservation")
                    active_sql = _sql_in(ALL_ACTIVE_JOB_STATUSES)
                    if self._conn.execute(
                        f"SELECT 1 FROM remote_jobs WHERE board_id = ? AND status IN ({active_sql})",
                        (bid,),
                    ).fetchone():
                        raise ServerStoreError(409, "board_busy", f"Board '{bid}' has an active job in progress")
                    if str(board["cleanup_cycle_id"] or "") != str(vrow["cleanup_cycle_id"] or ""):
                        raise ServerStoreError(
                            409,
                            "stale_verification_cycle",
                            "Board cleanup_cycle_id rotated since submission; submit a fresh manual cleanup verification",
                        )
                    fam, cfg_prof = self._resolve_board_family_and_profile_locked(board)
                    try:
                        validate_checklist_reference(
                            str(vrow["checklist_id"]),
                            int(vrow["checklist_revision"]),
                            board_family=fam,
                            configuration_profile=cfg_prof,
                        )
                    except ManualChecklistError as exc:
                        raise ServerStoreError(409, exc.code, exc.message) from exc
                    cur = self._conn.execute(
                        """
                        UPDATE manual_cleanup_verifications
                        SET status = 'approved', approver_id = ?, approved_at = ?, rejection_reason = NULL
                        WHERE verification_id = ? AND status = 'pending_approval' AND operator_id != ?
                        """,
                        (approver_id, now_s, vid, approver_id),
                    )
                    if cur.rowcount != 1:
                        raise ServerStoreError(409, "verification_race", "Verification state changed concurrently")
                    self._conn.execute(
                        """
                        UPDATE boards
                        SET cleanup_state = ?,
                            dirty_flag = 0,
                            recovery_blocked = 0,
                            recovery_reason = NULL,
                            maintenance_mode = 0,
                            maintenance_note = NULL,
                            cleanup_error_json = NULL,
                            last_cleaned_at = ?,
                            last_cleanup_job_id = NULL,
                            last_clean_boot_id = NULL,
                            last_clean_serial = NULL,
                            last_clean_usb_path = NULL,
                            last_clean_source = 'manual_verification',
                            last_manual_verification_id = ?,
                            updated_at = ?
                        WHERE board_id = ?
                        """,
                        (CleanupState.IDLE.value, now_s, vid, now_s, bid),
                    )
                    self._conn.commit()
            except ServerStoreError as exc:
                self._conn.rollback()
                if exc.code == "self_approval_forbidden":
                    self.audit(
                        "admin",
                        approver_id,
                        "manual_cleanup_self_approval_denied",
                        "denied",
                        resource_type="verification",
                        resource_id=vid,
                    )
                raise
            except Exception:
                self._conn.rollback()
                raise

        self.audit(
            "admin",
            approver_id,
            "manual_cleanup_approved" if dec == "approve" else "manual_cleanup_rejected",
            "ok",
            resource_type="board",
            resource_id=bid,
            details={"verification_id": vid, "decision": dec, "reason": clean_reason},
        )
        return {
            "verification": self.get_manual_cleanup_verification(vid),
            "board": self.get_board(bid),
        }

    def list_manual_quarantine_resolutions(self, *, board_id: Optional[str] = None, limit: int = 100) -> List[Dict[str, object]]:
        lim = max(1, min(int(limit), 500))
        with self._lock:
            if board_id:
                rows = self._conn.execute(
                    "SELECT * FROM manual_quarantine_resolutions WHERE board_id = ? ORDER BY created_at DESC LIMIT ?",
                    (board_id, lim),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM manual_quarantine_resolutions ORDER BY created_at DESC LIMIT ?",
                    (lim,),
                ).fetchall()
            return [dict(r) for r in rows]

    def list_manual_cleanup_verifications(
        self,
        *,
        board_id: Optional[str] = None,
        status: Optional[str] = None,
        limit: int = 100,
    ) -> List[Dict[str, object]]:
        lim = max(1, min(int(limit), 500))
        clauses: List[str] = []
        params: List[object] = []
        if board_id:
            clauses.append("board_id = ?")
            params.append(board_id)
        if status:
            clauses.append("status = ?")
            params.append(str(status).strip().lower())
        where_sql = ("WHERE " + " AND ".join(clauses)) if clauses else ""
        params.append(lim)
        with self._lock:
            rows = self._conn.execute(
                f"SELECT * FROM manual_cleanup_verifications {where_sql} ORDER BY created_at DESC LIMIT ?",
                tuple(params),
            ).fetchall()
            return [self._mcv_row_to_dict(r) for r in rows]

    def trigger_admin_cleanup(self, admin_user: Dict[str, object], board_id: str, *, reason: str = "") -> Dict[str, object]:
        """Queue a fresh automated cleanup job for an admin-requested board (respects all safety gates)."""
        if str(admin_user.get("role") or "") != "admin":
            raise ServerStoreError(403, "admin_required", "Admin privileges required to trigger cleanup")
        if self.is_startup_reconciling():
            raise ServerStoreError(503, "startup_reconciling", "Server is completing startup reconciliation. Please retry shortly.")
        bid = str(board_id or "").strip()
        if not bid or not SAFE_ID_RE.match(bid):
            raise ServerStoreError(400, "invalid_board_id", "Invalid board_id")
        now_s = _iso(_now_dt())
        new_cycle_id = uuid.uuid4().hex
        jid = f"cln-{uuid.uuid4().hex[:16]}"
        clean_reason = _strip_ctrl(reason or "admin_cleanup", 200)

        with self._lock:
            try:
                board = self._conn.execute("SELECT * FROM boards WHERE board_id = ?", (bid,)).fetchone()
                if board is None:
                    raise ServerStoreError(404, "board_not_found", f"Board '{bid}' not found")
                cstate = str(board["cleanup_state"] or CleanupState.UNKNOWN_DIRTY.value).strip().lower()
                if cstate in (CleanupState.QUARANTINED.value, CleanupState.CLEANUP_FAILED.value):
                    raise ServerStoreError(
                        409,
                        "board_quarantined",
                        f"Board '{bid}' is quarantined; resolve quarantine via Workflow A before queuing cleanup",
                    )
                if self._conn.execute(
                    "SELECT 1 FROM reservations WHERE board_id = ? AND status IN ('active', 'releasing')",
                    (bid,),
                ).fetchone():
                    raise ServerStoreError(409, "board_reserved", f"Board '{bid}' has an active or releasing reservation")
                active_sql = _sql_in(ALL_ACTIVE_JOB_STATUSES)
                if self._conn.execute(
                    f"SELECT 1 FROM remote_jobs WHERE board_id = ? AND status IN ({active_sql})",
                    (bid,),
                ).fetchone():
                    raise ServerStoreError(409, "board_busy", f"Board '{bid}' has an active job in progress")
                fam, cfg_prof = self._resolve_board_family_and_profile_locked(board)
                bl = self._resolve_baseline_for_board(fam, cfg_prof)
                if bl is None:
                    raise ServerStoreError(404, "baseline_not_found", f"No cleanup baseline registered for board '{bid}'")
                if not bl.auto_cleanup_supported:
                    raise ServerStoreError(
                        409,
                        "auto_cleanup_disabled",
                        f"Automatic cleanup is disabled for baseline '{bl.baseline_id}' pending physical validation",
                    )
                idem_key = build_idempotency_key(JobType.CLEANUP.value, bid, cleanup_cycle_id=new_cycle_id)
                self._conn.execute(
                    """
                    UPDATE boards
                    SET cleanup_state = ?,
                        dirty_flag = 1,
                        cleanup_cycle_id = ?,
                        last_cleaned_at = NULL,
                        last_cleanup_job_id = NULL,
                        last_clean_boot_id = NULL,
                        last_clean_serial = NULL,
                        last_clean_usb_path = NULL,
                        last_clean_source = NULL,
                        last_manual_verification_id = NULL,
                        cleanup_error_json = NULL,
                        updated_at = ?
                    WHERE board_id = ?
                    """,
                    (CleanupState.RELEASE_REQUESTED.value, new_cycle_id, now_s, bid),
                )
                self._conn.execute(
                    """
                    INSERT INTO remote_jobs (
                        job_id, user_id, host_id, gateway_id, board_id, reservation_id,
                        filename, bitstream_path, size_bytes, sha256, fpga_part,
                        status, job_type, cleanup_baseline_id, cleanup_strategy,
                        cleanup_cycle_id, idempotency_key, created_at, updated_at
                    ) VALUES (?, ?, NULL, ?, ?, ?, 'cleanup', 'n/a', 0, ?, ?, 'queued', 'cleanup', ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        jid, str(admin_user["user_id"]), str(board["gateway_id"]), bid,
                        f"admin:{new_cycle_id}",
                        "0" * 64, str(board["fpga_part"] or ""), bl.baseline_id,
                        bl.cleanup_strategy.value, new_cycle_id, idem_key, now_s, now_s,
                    ),
                )
                self._pending_cleanup_jobs.append(jid)
                self._conn.commit()
            except ServerStoreError:
                self._conn.rollback()
                raise
            except Exception:
                self._conn.rollback()
                raise

        self.audit(
            "admin",
            str(admin_user["user_id"]),
            "admin_cleanup_requested",
            "ok",
            resource_type="board",
            resource_id=bid,
            details={"job_id": jid, "baseline_id": bl.baseline_id, "cleanup_cycle_id": new_cycle_id, "reason": clean_reason},
        )
        return {
            "cleanup_job_id": jid,
            "cleanup_cycle_id": new_cycle_id,
            "baseline_id": bl.baseline_id,
            "board": self.get_board(bid),
        }

