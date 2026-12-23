"""Milestone 5: Board state & availability management.

Maintains strict semantic separation between:
- ``hardware_detected``: USB VID:PID and JTAG FPGA model matched the profile.
- ``operational_status``: ``operational`` | ``offline`` | ``fault``.
- ``availability``: ``available`` | ``reserved`` | ``busy`` | ``unavailable``.
- ``reservation_state``: ``unreserved`` | ``reserved`` (with owner & TTL expiry).
- ``programming_state``: ``idle`` | ``programming`` (with active job ID).
- ``error_state``: explicit last fault dict or ``None``.

USB detection alone NEVER marks a board as available or unreserved.
"""

from __future__ import annotations

import inspect
import json
import sqlite3
import threading
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Callable, Dict, List, Optional

from common.boards import BoardProfile, UnsupportedBoardError, get_board_profile
from gateway.config import GatewayConfig
from gateway.hardware.detector import scan_hardware
from gateway.hardware.inventory import (
    BoardInstance,
    default_board_inventory,
    load_board_inventory,
)


def _utc_now_dt() -> datetime:
    return datetime.now(timezone.utc)


def _iso(dt: Optional[datetime]) -> Optional[str]:
    return dt.isoformat() if dt is not None else None


def _parse_iso(raw: Optional[str]) -> Optional[datetime]:
    if not raw:
        return None
    return datetime.fromisoformat(raw)


class BoardStateError(RuntimeError):
    """Raised on illegal board reservation, release, or state transitions."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


class BoardManager:
    """SQLite-backed board lifecycle, health probe, reservation, and release manager."""

    def __init__(
        self,
        config: Optional[GatewayConfig] = None,
        *,
        db_path: Optional[Path] = None,
        hardware_scanner: Callable[[], Dict[str, object]] = scan_hardware,
        board_inventory: Optional[Dict[str, BoardInstance]] = None,
    ) -> None:
        self.config = config or GatewayConfig()
        if board_inventory is not None:
            self.inventory = dict(board_inventory)
        elif self.config.boards_config_path is not None:
            self.inventory = load_board_inventory(self.config.boards_config_path)
        else:
            self.inventory = default_board_inventory()
        self.db_path = Path(db_path) if db_path is not None else self.config.db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._scanner = hardware_scanner
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()
        self._sync_profiles()

    def _get_instance(self, board_id: str) -> BoardInstance:
        key = (board_id or "").strip().lower()
        inst = self.inventory.get(key)
        if inst is not None:
            return inst
        profile = get_board_profile(board_id)
        return BoardInstance(
            board_id=profile.board_id,
            profile_id=profile.board_id,
            display_name=profile.display_name,
            profile=profile,
        )

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.execute("PRAGMA journal_mode=WAL;")
            self._conn.execute("PRAGMA trusted_schema=OFF;")
            self._conn.execute("PRAGMA busy_timeout=5000;")
            self._conn.execute("PRAGMA secure_delete=ON;")
            self._conn.execute(
                """
                CREATE TABLE IF NOT EXISTS board_states (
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
                """
            )
            self._conn.commit()

    def _sync_profiles(self) -> None:
        now = _iso(_utc_now_dt())
        with self._lock:
            for board_id in self.inventory:
                self._conn.execute(
                    """
                    INSERT OR IGNORE INTO board_states (board_id, updated_at)
                    VALUES (?, ?)
                    """,
                    (board_id, now),
                )
            self._conn.commit()

    def close(self) -> None:
        with self._lock:
            self._conn.close()

    def _compute_availability(self, row: Dict[str, object]) -> str:
        if row["programming_state"] == "programming":
            return "busy"
        if not row.get("last_scan_at"):
            return "unavailable"
        if (
            row["operational_status"] != "operational"
            or not row.get("usb_detected")
            or not row.get("jtag_detected")
            or not row.get("hardware_detected")
            or not row.get("jtag_identity_verified")
        ):
            return "unavailable"
        if row["error_state"] is not None:
            return "unavailable"
        if row["reservation_state"] == "reserved":
            return "reserved"
        return "available"

    def _row_to_status(self, row: sqlite3.Row) -> Dict[str, object]:
        inst = self._get_instance(row["board_id"])
        profile: BoardProfile = inst.profile
        error_state = None
        if row["error_code"]:
            error_state = {
                "code": row["error_code"],
                "message": row["error_message"],
                "timestamp": row["error_timestamp"],
            }
        usb_identity = None
        raw_jtag = row["detected_jtag_json"]
        if raw_jtag:
            try:
                parsed_jtag = json.loads(raw_jtag)
                if isinstance(parsed_jtag, dict) and isinstance(parsed_jtag.get("_usb_identity"), dict):
                    usb_identity = parsed_jtag["_usb_identity"]
            except json.JSONDecodeError:
                pass
        usb_ok = bool(row["usb_detected"])
        jtag_ok = bool(row["jtag_detected"])
        hw_ok = bool(row["hardware_detected"])
        has_scan = bool(row["last_scan_at"])
        det_model = str(row["detected_fpga_model"] or "").strip().lower() or None
        exp_model = profile.jtag_model.lower()
        id_verified = bool(jtag_ok and det_model == exp_model)
        live_detected = bool(has_scan and usb_ok and jtag_ok and hw_ok and id_verified)
        if not has_scan:
            display_status = "UNKNOWN"
            status_reason = "No hardware scan completed yet"
            scan_state = "not_scanned"
        elif error_state and error_state.get("code") == "ambiguous_usb_device":
            display_status = "NOT AVAILABLE"
            status_reason = str(error_state.get("message") or "Ambiguous USB device")
            scan_state = "not_detected"
        elif not usb_ok:
            display_status = "NOT AVAILABLE"
            status_reason = "USB-JTAG device not detected (powered off or unplugged)"
            scan_state = "not_detected"
        elif not jtag_ok:
            display_status = "NOT AVAILABLE"
            status_reason = "USB interface detected, but JTAG target missing"
            scan_state = "not_detected"
        elif not id_verified:
            display_status = "NOT AVAILABLE"
            status_reason = f"JTAG FPGA model mismatch (expected '{exp_model}', detected '{det_model or 'none'}')"
            scan_state = "identity_mismatch"
        elif not hw_ok or row["operational_status"] == "offline":
            display_status = "NOT AVAILABLE"
            status_reason = "Board hardware is offline"
            scan_state = "not_detected"
        elif error_state is not None or row["operational_status"] == "fault":
            display_status = "FAULT"
            status_reason = str((error_state or {}).get("message") or "Board reported a fault")
            scan_state = "detected"
        elif row["programming_state"] == "programming":
            display_status = "BUSY"
            status_reason = "Programming job in progress"
            scan_state = "detected"
        elif row["reservation_state"] == "reserved":
            display_status = "RESERVED"
            status_reason = f"Reserved by {row['reserved_by']}"
            scan_state = "detected"
        else:
            display_status = "AVAILABLE"
            status_reason = "USB-JTAG detected and FPGA identity verified"
            scan_state = "detected"

        data: Dict[str, object] = {
            "board_id": row["board_id"],
            "profile_id": inst.profile_id,
            "display_name": inst.display_name,
            "fpga_part": profile.fpga_part,
            "jtag_model": profile.jtag_model,
            "programming_mode": profile.programming_mode,
            "pinned_usb_path": inst.usb_path,
            "configured": True,
            "detected": live_detected,
            "usb_detected": usb_ok,
            "jtag_detected": jtag_ok,
            "hardware_detected": hw_ok,
            "detected_fpga_model": det_model,
            "expected_jtag_model": exp_model,
            "jtag_identity_verified": id_verified,
            "scan_state": scan_state,
            "usb_identity": usb_identity,
            "operational_status": row["operational_status"],
            "reservation_state": row["reservation_state"],
            "reservation": (
                {
                    "reservation_id": row["reservation_id"],
                    "reserved_by": row["reserved_by"],
                    "reserved_at": row["reserved_at"],
                    "expires_at": row["reservation_expires_at"],
                }
                if row["reservation_state"] == "reserved"
                else None
            ),
            "programming_state": row["programming_state"],
            "active_job_id": row["active_job_id"],
            "error_state": error_state,
            "display_status": display_status,
            "status_reason": status_reason,
            "last_scan_at": row["last_scan_at"],
            "last_programmed_at": row["last_programmed_at"],
            "last_job_id": row["last_job_id"],
            "updated_at": row["updated_at"],
        }
        data["availability"] = self._compute_availability(data)
        return data

    def expire_reservations(self) -> List[str]:
        """Release any reservations whose TTL has passed."""
        now_dt = _utc_now_dt()
        now_s = _iso(now_dt)
        expired: List[str] = []
        with self._lock:
            rows = self._conn.execute(
                "SELECT board_id, reservation_expires_at FROM board_states WHERE reservation_state = 'reserved'"
            ).fetchall()
            for row in rows:
                exp = _parse_iso(row["reservation_expires_at"])
                if exp is not None and exp <= now_dt:
                    self._conn.execute(
                        """
                        UPDATE board_states
                        SET reservation_state = 'unreserved',
                            reservation_id = NULL,
                            reserved_by = NULL,
                            reserved_at = NULL,
                            reservation_expires_at = NULL,
                            updated_at = ?
                        WHERE board_id = ?
                        """,
                        (now_s, row["board_id"]),
                    )
                    expired.append(row["board_id"])
            if expired:
                self._conn.commit()
        return expired

    def _invoke_scanner(
        self,
        *,
        busdev_num: Optional[str] = None,
        ftdi_serial: Optional[str] = None,
        usb_path: Optional[str] = None,
    ) -> Dict[str, object]:
        if not (busdev_num or ftdi_serial or usb_path):
            return self._scanner()
        try:
            params = inspect.signature(self._scanner).parameters
            kwargs: Dict[str, object] = {}
            if "busdev_num" in params:
                kwargs["busdev_num"] = busdev_num
            if "ftdi_serial" in params:
                kwargs["ftdi_serial"] = ftdi_serial
            if "usb_path" in params:
                kwargs["usb_path"] = usb_path
            if kwargs:
                return self._scanner(**kwargs)  # type: ignore[call-arg]
        except (TypeError, ValueError):
            pass
        return self._scanner()

    def refresh_hardware(
        self,
        board_id: str = "pynq_z2",
        *,
        busdev_num: Optional[str] = None,
        ftdi_serial: Optional[str] = None,
        usb_path: Optional[str] = None,
    ) -> Dict[str, object]:
        """Probe physical USB/JTAG for ``board_id`` and update detection/operational state."""
        inst = self._get_instance(board_id)
        profile = inst.profile
        eff_usb_path = usb_path if usb_path is not None else inst.usb_path
        eff_serial = ftdi_serial if ftdi_serial is not None else inst.ftdi_serial
        self.expire_reservations()
        scan = self._invoke_scanner(busdev_num=busdev_num, ftdi_serial=eff_serial, usb_path=eff_usb_path)
        now_s = _iso(_utc_now_dt())

        usb = scan.get("usb") if isinstance(scan.get("usb"), dict) else {}
        jtag = scan.get("jtag") if isinstance(scan.get("jtag"), dict) else {}

        devices = usb.get("devices") if isinstance(usb.get("devices"), list) else []
        matching_devices = [
            d for d in devices
            if isinstance(d, dict)
            and str(d.get("vendor_id", "")).lower() == profile.usb_vid.lower()
            and str(d.get("product_id", "")).lower() == profile.usb_pid.lower()
            and (not eff_usb_path or d.get("usb_path") == eff_usb_path)
            and (not eff_serial or d.get("ftdi_serial") == eff_serial)
            and (not busdev_num or d.get("busdev_num") == busdev_num)
        ]
        # Fail closed on ambiguous unpinned multi-board USB detection (shared 1234-tul serial).
        ambiguous = len(matching_devices) > 1
        usb_ok = bool(usb.get("detected")) and len(matching_devices) == 1
        detected_model = str(jtag.get("fpga_model") or "").strip().lower() or None
        jtag_ok = (not ambiguous) and bool(jtag.get("detected")) and detected_model == profile.jtag_model.lower()
        hw_detected = usb_ok and jtag_ok

        jtag_record = dict(jtag)
        if len(matching_devices) == 1:
            primary = matching_devices[0]
            jtag_record["_usb_identity"] = {
                "busdev_num": primary.get("busdev_num"),
                "usb_path": primary.get("usb_path"),
                "ftdi_serial": primary.get("ftdi_serial"),
                "shared_factory_serial": bool(primary.get("shared_factory_serial")),
            }

        with self._lock:
            row = self._conn.execute(
                "SELECT error_code FROM board_states WHERE board_id = ?", (inst.board_id,)
            ).fetchone()
            existing_err = row["error_code"] if row else None
            # Persist explicit ambiguity error; clear it automatically once disambiguated.
            if ambiguous:
                err_code_out = "ambiguous_usb_device"
                err_msg_out = (
                    f"{len(matching_devices)} matching USB devices ({profile.usb_vid}:{profile.usb_pid}) "
                    "found without unique usb_path/serial pin; refusing to guess board."
                )
                err_ts_out = now_s
                op_status = "offline"
            else:
                if existing_err == "ambiguous_usb_device":
                    err_code_out = None
                    err_msg_out = None
                    err_ts_out = None
                    has_fault = False
                else:
                    err_code_out = existing_err
                    err_msg_out = None
                    err_ts_out = None
                    has_fault = bool(existing_err)
                op_status = "fault" if has_fault else ("operational" if hw_detected else "offline")

            if ambiguous or existing_err == "ambiguous_usb_device":
                self._conn.execute(
                    """
                    UPDATE board_states
                    SET usb_detected = ?,
                        jtag_detected = ?,
                        hardware_detected = ?,
                        detected_fpga_model = ?,
                        detected_jtag_json = ?,
                        operational_status = ?,
                        error_code = ?,
                        error_message = ?,
                        error_timestamp = ?,
                        last_scan_at = ?,
                        updated_at = ?
                    WHERE board_id = ?
                    """,
                    (
                        1 if usb_ok else 0,
                        1 if jtag_ok else 0,
                        1 if hw_detected else 0,
                        detected_model,
                        json.dumps(jtag_record),
                        op_status,
                        err_code_out,
                        err_msg_out,
                        err_ts_out,
                        now_s,
                        now_s,
                        inst.board_id,
                    ),
                )
            else:
                self._conn.execute(
                    """
                    UPDATE board_states
                    SET usb_detected = ?,
                        jtag_detected = ?,
                        hardware_detected = ?,
                        detected_fpga_model = ?,
                        detected_jtag_json = ?,
                        operational_status = ?,
                        last_scan_at = ?,
                        updated_at = ?
                    WHERE board_id = ?
                    """,
                    (
                        1 if usb_ok else 0,
                        1 if jtag_ok else 0,
                        1 if hw_detected else 0,
                        detected_model,
                        json.dumps(jtag_record),
                        op_status,
                        now_s,
                        now_s,
                        inst.board_id,
                    ),
                )
            self._conn.commit()
        return self.get_board_status(inst.board_id)

    def get_board_status(self, board_id: str) -> Dict[str, object]:
        inst = self._get_instance(board_id)
        self.expire_reservations()
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM board_states WHERE board_id = ?", (inst.board_id,)
            ).fetchone()
        if row is None:
            raise BoardStateError("board_not_found", f"Board '{inst.board_id}' not initialized")
        return self._row_to_status(row)

    def list_boards(self) -> List[Dict[str, object]]:
        self.expire_reservations()
        with self._lock:
            rows = self._conn.execute("SELECT * FROM board_states ORDER BY board_id ASC").fetchall()
        return [self._row_to_status(r) for r in rows if r["board_id"] in self.inventory]

    def _resolve_board_id(self, board_id: str) -> str:
        return self._get_instance(board_id).board_id

    def reserve_board(
        self,
        board_id: str,
        user_id: str,
        *,
        ttl_seconds: int = 1800,
    ) -> Dict[str, object]:
        bid = self._resolve_board_id(board_id)
        if not user_id or not user_id.strip():
            raise BoardStateError("invalid_user", "user_id must be non-empty")
        if ttl_seconds <= 0 or ttl_seconds > 86400:
            raise BoardStateError("invalid_ttl", "ttl_seconds must be between 1 and 86400")
        self.expire_reservations()

        now_dt = _utc_now_dt()
        exp_dt = now_dt + timedelta(seconds=ttl_seconds)
        res_id = str(uuid.uuid4())
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM board_states WHERE board_id = ?", (bid,)
            ).fetchone()
            cur = self._row_to_status(row)
            if cur["availability"] == "reserved":
                owner = cur["reservation"]["reserved_by"]
                raise BoardStateError(
                    "already_reserved",
                    f"Board '{bid}' is already reserved by '{owner}'",
                )
            if cur["availability"] != "available":
                raise BoardStateError(
                    "board_unavailable",
                    f"Board '{bid}' cannot be reserved (availability={cur['availability']}, "
                    f"operational={cur['operational_status']}, programming={cur['programming_state']})",
                )
            self._conn.execute(
                """
                UPDATE board_states
                SET reservation_state = 'reserved',
                    reservation_id = ?,
                    reserved_by = ?,
                    reserved_at = ?,
                    reservation_expires_at = ?,
                    updated_at = ?
                WHERE board_id = ?
                """,
                (res_id, user_id.strip(), _iso(now_dt), _iso(exp_dt), _iso(now_dt), bid),
            )
            self._conn.commit()
        return self.get_board_status(bid)

    def release_board(
        self,
        board_id: str,
        user_id: str,
        *,
        force: bool = False,
    ) -> Dict[str, object]:
        bid = self._resolve_board_id(board_id)
        self.expire_reservations()
        now_s = _iso(_utc_now_dt())
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM board_states WHERE board_id = ?", (bid,)
            ).fetchone()
            if row["reservation_state"] != "reserved":
                return self._row_to_status(row)
            if not force and row["reserved_by"] != user_id.strip():
                raise BoardStateError(
                    "not_reservation_owner",
                    f"User '{user_id}' cannot release reservation owned by '{row['reserved_by']}'",
                )
            if row["programming_state"] == "programming":
                raise BoardStateError(
                    "board_busy",
                    f"Board '{bid}' is actively programming job '{row['active_job_id']}'",
                )
            self._conn.execute(
                """
                UPDATE board_states
                SET reservation_state = 'unreserved',
                    reservation_id = NULL,
                    reserved_by = NULL,
                    reserved_at = NULL,
                    reservation_expires_at = NULL,
                    updated_at = ?
                WHERE board_id = ?
                """,
                (now_s, bid),
            )
            self._conn.commit()
        return self.get_board_status(bid)

    def mark_programming_started(self, board_id: str, job_id: str) -> Dict[str, object]:
        bid = self._resolve_board_id(board_id)
        now_s = _iso(_utc_now_dt())
        with self._lock:
            cur = self._conn.execute(
                "SELECT programming_state, active_job_id FROM board_states WHERE board_id = ?",
                (bid,),
            ).fetchone()
            if cur["programming_state"] == "programming":
                raise BoardStateError(
                    "board_busy",
                    f"Board '{bid}' is already programming '{cur['active_job_id']}'",
                )
            self._conn.execute(
                """
                UPDATE board_states
                SET programming_state = 'programming', active_job_id = ?, updated_at = ?
                WHERE board_id = ?
                """,
                (job_id, now_s, bid),
            )
            self._conn.commit()
        return self.get_board_status(bid)

    def mark_programming_finished(
        self,
        board_id: str,
        job_id: str,
        *,
        succeeded: bool,
        fault: bool = True,
        error_code: Optional[str] = None,
        error_message: Optional[str] = None,
    ) -> Dict[str, object]:
        bid = self._resolve_board_id(board_id)
        now_s = _iso(_utc_now_dt())
        with self._lock:
            if succeeded:
                self._conn.execute(
                    """
                    UPDATE board_states
                    SET programming_state = 'idle',
                        active_job_id = NULL,
                        last_programmed_at = ?,
                        last_job_id = ?,
                        error_code = NULL,
                        error_message = NULL,
                        error_timestamp = NULL,
                        operational_status = CASE WHEN hardware_detected = 1 THEN 'operational' ELSE operational_status END,
                        updated_at = ?
                    WHERE board_id = ?
                    """,
                    (now_s, job_id, now_s, bid),
                )
            elif not fault:
                # Non-hardware/user-request failure: release busy state WITHOUT poisoning board into 'fault'.
                self._conn.execute(
                    """
                    UPDATE board_states
                    SET programming_state = 'idle',
                        active_job_id = NULL,
                        last_job_id = ?,
                        updated_at = ?
                    WHERE board_id = ?
                    """,
                    (job_id, now_s, bid),
                )
            else:
                self._conn.execute(
                    """
                    UPDATE board_states
                    SET programming_state = 'idle',
                        active_job_id = NULL,
                        last_job_id = ?,
                        error_code = ?,
                        error_message = ?,
                        error_timestamp = ?,
                        operational_status = 'fault',
                        updated_at = ?
                    WHERE board_id = ?
                    """,
                    (job_id, error_code or "programming_failed", error_message or "Programming failed", now_s, now_s, bid),
                )
            self._conn.commit()
        return self.get_board_status(bid)

    def clear_error(self, board_id: str) -> Dict[str, object]:
        bid = self._resolve_board_id(board_id)
        now_s = _iso(_utc_now_dt())
        with self._lock:
            self._conn.execute(
                """
                UPDATE board_states
                SET error_code = NULL,
                    error_message = NULL,
                    error_timestamp = NULL,
                    operational_status = CASE WHEN hardware_detected = 1 THEN 'operational' ELSE 'offline' END,
                    updated_at = ?
                WHERE board_id = ?
                """,
                (now_s, bid),
            )
            self._conn.commit()
        return self.get_board_status(bid)
