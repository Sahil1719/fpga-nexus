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

from common.boards import BoardProfile, SUPPORTED_BOARDS, UnsupportedBoardError, get_board_profile
from gateway.config import GatewayConfig
from gateway.hardware.detector import (
    detect_usb,
    detect_usb_serial,
    device_matches_profile,
    normalize_jtag_idcode,
    scan_hardware,
    validate_ftdi_serial,
)
from gateway.hardware.inventory import (
    BoardInstance,
    default_board_inventory,
    list_unassigned_devices,
    load_board_inventory,
    load_slot_registry_with_meta,
    match_device_to_slot,
    save_slot_registry_atomic,
    validate_slot_entries,
    validate_usb_path,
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
        auto_discover_usb: Optional[bool] = None,
        usb_detector: Optional[Callable[[], Dict[str, object]]] = None,
    ) -> None:
        self.config = config or GatewayConfig()
        if board_inventory is not None:
            self.inventory = dict(board_inventory)
        elif self.config.boards_config_path is not None:
            self.inventory = load_board_inventory(self.config.boards_config_path)
        else:
            self.inventory = default_board_inventory()
        # M19 slot registry path (persists serial-first/usb_path bindings across restarts).
        self.slots_config_path = (
            Path(self.config.slots_config_path)
            if self.config.slots_config_path is not None
            else (self.config.data_dir / "slots.json")
        )
        self._slot_managed_families: set[str] = {
            inst.profile_id.lower()
            for inst in self.inventory.values()
            if inst.configuration_profile is not None
        }
        self._unassigned_devices: List[Dict[str, object]] = []
        if board_inventory is None and self.slots_config_path.is_file():
            loaded_slots, managed_fams = load_slot_registry_with_meta(self.slots_config_path)
            managed = set(managed_fams)
            for bid in [k for k, v in self.inventory.items() if v.profile_id.lower() in managed]:
                self.inventory.pop(bid, None)
            self.inventory.update(loaded_slots)
            self._slot_managed_families.update(managed)
        # Only auto-discover multi-board USB ports when no explicit static inventory/config is provided.
        if auto_discover_usb is None:
            self.dynamic_discovery_enabled = (
                board_inventory is None and self.config.boards_config_path is None
            )
        else:
            self.dynamic_discovery_enabled = bool(auto_discover_usb)
        self._usb_detector = (
            usb_detector
            if usb_detector is not None
            else (detect_usb if hardware_scanner is scan_hardware else None)
        )
        self.db_path = Path(db_path) if db_path is not None else self.config.db_path
        self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._scanner = hardware_scanner
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._init_schema()
        self._sync_profiles()

    def get_instance(self, board_id: str) -> Optional[BoardInstance]:
        key = (board_id or "").strip().lower()
        with self._lock:
            return self.inventory.get(key)

    def _get_instance(self, board_id: str) -> BoardInstance:
        key = (board_id or "").strip().lower()
        with self._lock:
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

    def _safe_usb_path(self, raw: object) -> Optional[str]:
        if raw is None:
            return None
        try:
            return validate_usb_path(str(raw))
        except ValueError:
            return None

    def _allocate_dynamic_slot_id(self, profile: BoardProfile) -> tuple[str, str]:
        if profile.board_id not in self.inventory:
            return profile.board_id, profile.display_name
        idx = 2
        while f"{profile.board_id}_slot{idx}" in self.inventory:
            idx += 1
        return f"{profile.board_id}_slot{idx}", f"{profile.display_name} #{idx}"

    def has_slot_registry(self) -> bool:
        with self._lock:
            return bool(self._slot_managed_families)

    def get_unassigned_devices(self) -> List[Dict[str, object]]:
        with self._lock:
            return [dict(d) for d in self._unassigned_devices]

    def apply_slot_registry(self, entries: List[Dict[str, object]]) -> Dict[str, object]:
        """Validate, atomically persist ``slots.json``, and hot-swap idle managed slots."""
        validated = validate_slot_entries(entries, source="slot_registry_sync")
        now_s = _iso(_utc_now_dt())
        with self._lock:
            # Refuse removing or mutating a slot that is currently programming.
            busy_rows = self._conn.execute(
                "SELECT board_id FROM board_states WHERE programming_state = 'programming'"
            ).fetchall()
            busy_ids = {str(r["board_id"]) for r in busy_rows}
            for bid in busy_ids:
                if bid in self.inventory and self.inventory[bid].configuration_profile is not None:
                    if bid not in validated or validated[bid] != self.inventory[bid]:
                        raise BoardStateError("board_busy", f"Slot '{bid}' is actively programming; deferring registry sync")

            new_managed = {
                inst.profile_id.lower()
                for inst in validated.values()
                if inst.configuration_profile is not None
            }
            all_managed = self._slot_managed_families | new_managed
            if not all_managed:
                all_managed.add("lattice_ice40up5k_mdp")
            # Persist slots.json atomically BEFORE mutating in-memory state.
            save_slot_registry_atomic(self.slots_config_path, validated, managed_families=sorted(all_managed))
            for bid in [k for k, v in self.inventory.items() if v.profile_id.lower() in all_managed]:
                self.inventory.pop(bid, None)
            self.inventory.update(validated)
            self._slot_managed_families = all_managed
            for bid, inst in validated.items():
                self._conn.execute(
                    """
                    INSERT OR IGNORE INTO board_states (board_id, updated_at)
                    VALUES (?, ?)
                    """,
                    (bid, now_s),
                )
                self._conn.execute(
                    """
                    UPDATE board_states
                    SET ftdi_serial = ?, usb_path = ?, configuration_profile = ?, updated_at = ?
                    WHERE board_id = ?
                    """,
                    (inst.ftdi_serial, inst.usb_path, inst.configuration_profile, now_s, bid),
                )
            self._conn.commit()
        return {"ok": True, "slots": [inst.to_slot_dict() for _, inst in sorted(validated.items())]}

    def discover_usb_boards(self) -> List[str]:
        """Auto-pin identical boards attached to distinct physical USB ports.

        Runs dynamic auto-discovery only for non-slot-managed families when
        ``dynamic_discovery_enabled`` is True. For families managed by M19's
        ``slots.json`` registry, never guesses or auto-allocates slots; unmatched
        or ambiguous live devices are placed in ``self._unassigned_devices``.
        """
        with self._lock:
            has_managed = bool(self._slot_managed_families)
        if not self.dynamic_discovery_enabled and not has_managed:
            with self._lock:
                return sorted(self.inventory.keys())

        if self._usb_detector is not None:
            usb = self._usb_detector()
            raw_devs = usb.get("devices") if isinstance(usb, dict) and isinstance(usb.get("devices"), list) else []
        else:
            # Avoid invoking a custom full scanner while any board is actively programming.
            with self._lock:
                busy = self._conn.execute(
                    "SELECT 1 FROM board_states WHERE programming_state = 'programming' LIMIT 1"
                ).fetchone()
            if busy is not None:
                with self._lock:
                    return sorted(self.inventory.keys())
            scan = self._scanner()
            usb = scan.get("usb") if isinstance(scan, dict) and isinstance(scan.get("usb"), dict) else {}
            raw_devs = usb.get("devices") if isinstance(usb, dict) and isinstance(usb.get("devices"), list) else []

        # Also enumerate USB-CDC serial boards (e.g. Shrike-lite RP2040) when using real detector.
        raw_cdc_devs: List[Dict[str, object]] = []
        if self._usb_detector is detect_usb:
            cdc_scan = detect_usb_serial()
            if isinstance(cdc_scan, dict) and isinstance(cdc_scan.get("devices"), list):
                raw_cdc_devs = [d for d in cdc_scan["devices"] if isinstance(d, dict)]
        combined_devs = list(raw_devs) + raw_cdc_devs
        now_s = _iso(_utc_now_dt())

        with self._lock:
            self.expire_reservations()
            rows = self._conn.execute(
                "SELECT board_id, reservation_state, programming_state FROM board_states"
            ).fetchall()
            state_by_id = {
                str(r["board_id"]): (str(r["reservation_state"]), str(r["programming_state"]))
                for r in rows
            }
            new_board_ids: List[str] = []

            if self._slot_managed_families:
                self._unassigned_devices = list_unassigned_devices(
                    combined_devs,
                    self.inventory,
                    managed_families=sorted(self._slot_managed_families),
                )
            else:
                self._unassigned_devices = []

            for profile_id, profile in sorted(SUPPORTED_BOARDS.items()):
                if not profile.enabled:
                    continue
                if not self.dynamic_discovery_enabled:
                    continue
                if profile_id.lower() in self._slot_managed_families:
                    # M19 strict slot-registry mode: never auto-allocate or reassign slots.
                    continue
                pool = raw_cdc_devs if (profile.transport == "usb_cdc" and self._usb_detector is detect_usb) else combined_devs
                profile_devs = [
                    d for d in pool
                    if device_matches_profile(d, profile)
                ]
                if not profile_devs:
                    continue

                paths = [self._safe_usb_path(d.get("usb_path")) for d in profile_devs]
                # Multiple identical boards must all have valid, distinct physical usb_paths.
                if len(profile_devs) > 1 and (any(p is None for p in paths) or len(set(paths)) != len(paths)):
                    continue
                if len(profile_devs) == 1 and paths[0] is None:
                    continue

                # Determine whether each device has a unique, non-shared FTDI serial.
                raw_serials: List[Optional[str]] = []
                for d in profile_devs:
                    ser = None
                    if not d.get("shared_factory_serial") and d.get("ftdi_serial"):
                        try:
                            ser = validate_ftdi_serial(str(d["ftdi_serial"]))
                        except ValueError:
                            ser = None
                    raw_serials.append(ser)
                serial_counts: Dict[str, int] = {}
                for s in raw_serials:
                    if s:
                        serial_counts[s] = serial_counts.get(s, 0) + 1

                dev_entries: List[tuple[str, Optional[str]]] = []
                for upath, ser in zip(paths, raw_serials):
                    assert upath is not None
                    unique_ser = ser if (ser and serial_counts.get(ser, 0) == 1) else None
                    dev_entries.append((upath, unique_ser))
                dev_entries.sort(key=lambda item: item[0])

                existing_ids = sorted(
                    (bid for bid, inst in self.inventory.items() if inst.profile_id == profile_id),
                    key=lambda bid: (0 if bid == profile.board_id else 1, bid),
                )
                matched_bids: set[str] = set()
                unmatched_entries: List[tuple[str, Optional[str]]] = []

                # Pass 1: preserve existing board_id <-> (usb_path or unique serial) bindings.
                for upath, unique_ser in dev_entries:
                    owner = next(
                        (
                            bid for bid in existing_ids
                            if bid not in matched_bids and self.inventory[bid].usb_path == upath
                        ),
                        None,
                    )
                    if owner is None and unique_ser is not None:
                        owner = next(
                            (
                                bid for bid in existing_ids
                                if bid not in matched_bids and self.inventory[bid].ftdi_serial == unique_ser
                            ),
                            None,
                        )
                    if owner is not None:
                        cur = self.inventory[owner]
                        if cur.usb_path != upath or cur.ftdi_serial != unique_ser:
                            self.inventory[owner] = BoardInstance(
                                board_id=cur.board_id,
                                profile_id=cur.profile_id,
                                display_name=cur.display_name,
                                profile=cur.profile,
                                usb_path=upath,
                                ftdi_serial=unique_ser,
                            )
                        matched_bids.add(owner)
                    else:
                        unmatched_entries.append((upath, unique_ser))

                # Pass 2: reuse idle, unreserved, absent slots (prefer canonical ID), else allocate _slotN.
                for upath, unique_ser in unmatched_entries:
                    reusable = next(
                        (
                            bid for bid in existing_ids
                            if bid not in matched_bids
                            and state_by_id.get(bid, ("unreserved", "idle")) == ("unreserved", "idle")
                        ),
                        None,
                    )
                    if reusable is not None:
                        cur = self.inventory[reusable]
                        self.inventory[reusable] = BoardInstance(
                            board_id=cur.board_id,
                            profile_id=cur.profile_id,
                            display_name=cur.display_name,
                            profile=cur.profile,
                            usb_path=upath,
                            ftdi_serial=unique_ser,
                        )
                        matched_bids.add(reusable)
                    else:
                        new_bid, new_name = self._allocate_dynamic_slot_id(profile)
                        self.inventory[new_bid] = BoardInstance(
                            board_id=new_bid,
                            profile_id=profile.board_id,
                            display_name=new_name,
                            profile=profile,
                            usb_path=upath,
                            ftdi_serial=unique_ser,
                        )
                        existing_ids.append(new_bid)
                        matched_bids.add(new_bid)
                        new_board_ids.append(new_bid)

            for bid in new_board_ids:
                self._conn.execute(
                    """
                    INSERT OR IGNORE INTO board_states (board_id, updated_at)
                    VALUES (?, ?)
                    """,
                    (bid, now_s),
                )
            if new_board_ids:
                self._conn.commit()
            return sorted(self.inventory.keys())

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
            # Additive M19 migrations for slot-registry identity & last-seen diagnostics.
            cols = {r[1] for r in self._conn.execute("PRAGMA table_info(board_states)").fetchall()}
            for col_name in ("ftdi_serial", "usb_path", "configuration_profile", "last_seen_busdev", "last_seen_usb_path"):
                if col_name not in cols:
                    self._conn.execute(f"ALTER TABLE board_states ADD COLUMN {col_name} TEXT;")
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
        if row.get("enabled") is False:
            return "unavailable"
        if row.get("programming_enabled") is False:
            return "unavailable"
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
        detected_jtag_idcode = None
        raw_jtag = row["detected_jtag_json"]
        if raw_jtag:
            try:
                parsed_jtag = json.loads(raw_jtag)
                if isinstance(parsed_jtag, dict):
                    if isinstance(parsed_jtag.get("_usb_identity"), dict):
                        usb_identity = parsed_jtag["_usb_identity"]
                    if parsed_jtag.get("idcode"):
                        detected_jtag_idcode = normalize_jtag_idcode(str(parsed_jtag["idcode"]))
            except json.JSONDecodeError:
                pass
        usb_ok = bool(row["usb_detected"])
        jtag_ok = bool(row["jtag_detected"])
        hw_ok = bool(row["hardware_detected"])
        has_scan = bool(row["last_scan_at"])
        det_model = str(row["detected_fpga_model"] or "").strip().lower() or None
        exp_model = profile.jtag_model.lower()
        exp_idcode = normalize_jtag_idcode(profile.jtag_idcode)
        idcode_ok = (exp_idcode is None or detected_jtag_idcode is None or detected_jtag_idcode == exp_idcode)
        id_verified = bool(jtag_ok and det_model == exp_model and idcode_ok)
        live_detected = bool(has_scan and usb_ok and jtag_ok and hw_ok and id_verified)
        if not inst.enabled:
            display_status = "DISABLED"
            status_reason = "Slot is disabled by administrator"
            scan_state = "detected" if (usb_ok and jtag_ok and id_verified) else "not_detected"
        elif not inst.programming_enabled:
            display_status = "NOT IMPLEMENTED"
            status_reason = inst.unavailable_reason or "Programming adapter not yet implemented"
            scan_state = "detected" if usb_ok else "not_detected"
        elif not has_scan:
            display_status = "UNKNOWN"
            status_reason = "No hardware scan completed yet"
            scan_state = "not_scanned"
        elif error_state and error_state.get("code") == "ambiguous_usb_device":
            display_status = "NOT AVAILABLE"
            status_reason = str(error_state.get("message") or "Ambiguous USB device")
            scan_state = "not_detected"
        elif not usb_ok:
            display_status = "NOT AVAILABLE"
            if profile.transport == "usb_cdc":
                status_reason = "USB-CDC device not detected (unplugged or in BOOTSEL mode)"
            elif profile.transport == "usb_spi":
                status_reason = "USB-SPI device not detected (powered off or unplugged)"
            else:
                status_reason = "USB-JTAG device not detected (powered off or unplugged)"
            scan_state = "not_detected"
        elif not jtag_ok:
            display_status = "NOT AVAILABLE"
            if profile.transport == "usb_spi":
                status_reason = f"USB-SPI device detected, awaiting ready programmer ({profile.jtag_hint})"
            elif not profile.jtag_required:
                status_reason = f"USB-CDC device detected, awaiting ready firmware ({profile.jtag_hint})"
            else:
                status_reason = f"USB interface detected, but JTAG target missing ({profile.jtag_hint})"
            scan_state = "not_detected"
        elif not id_verified:
            display_status = "NOT AVAILABLE"
            if det_model == exp_model and not idcode_ok:
                status_reason = f"JTAG IDCODE mismatch (expected '{exp_idcode}', detected '{detected_jtag_idcode}')"
            else:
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
            if profile.transport == "usb_spi":
                status_reason = "FTDI USB-SPI bridge detected and iceprog ready (CRAM mode)"
            elif not profile.jtag_required:
                status_reason = "USB-CDC device detected and Shrike MicroPython ready"
            else:
                status_reason = "USB-JTAG detected and FPGA identity verified"
            scan_state = "detected"

        data: Dict[str, object] = {
            "board_id": row["board_id"],
            "profile_id": inst.profile_id,
            "display_name": inst.display_name,
            "vendor": profile.vendor or profile.manufacturer,
            "fpga_vendor": profile.fpga_vendor or profile.vendor or profile.manufacturer,
            "family": profile.family,
            "mcu_part": profile.mcu_part,
            "transport": profile.transport,
            "jtag_required": profile.jtag_required,
            "fpga_part": profile.fpga_part,
            "jtag_model": profile.jtag_model,
            "jtag_idcode": exp_idcode,
            "detected_jtag_idcode": detected_jtag_idcode,
            "programming_interface": profile.programming_interface,
            "programming_mode": profile.programming_mode,
            "allowed_extensions": list(profile.allowed_extensions) if inst.programming_enabled else [],
            "toolchain_requirements": list(profile.toolchain_requirements),
            "pinned_usb_path": inst.usb_path,
            "registered_ftdi_serial": inst.ftdi_serial,
            "registered_usb_path": inst.usb_path,
            "configuration_profile": inst.configuration_profile,
            "supported_targets": list(inst.supported_targets),
            "capabilities": list(inst.capabilities),
            "supported_programming_methods": list(inst.supported_programming_methods),
            "enabled": bool(inst.enabled),
            "configuration_verified": bool(inst.configuration_verified),
            "electronic_jumper_sense": False,
            "programming_enabled": bool(inst.programming_enabled),
            "last_seen_busdev": row["last_seen_busdev"] if "last_seen_busdev" in row.keys() else None,
            "last_seen_usb_path": row["last_seen_usb_path"] if "last_seen_usb_path" in row.keys() else None,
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
        profile: Optional[BoardProfile] = None,
    ) -> Dict[str, object]:
        if not (busdev_num or ftdi_serial or usb_path or profile is not None):
            return self._scanner()
        try:
            params = inspect.signature(self._scanner).parameters
            kwargs: Dict[str, object] = {}
            if busdev_num and "busdev_num" in params:
                kwargs["busdev_num"] = busdev_num
            if ftdi_serial and "ftdi_serial" in params:
                kwargs["ftdi_serial"] = ftdi_serial
            if usb_path and "usb_path" in params:
                kwargs["usb_path"] = usb_path
            if profile is not None and "profile" in params:
                kwargs["profile"] = profile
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
        eff_serial = ftdi_serial if ftdi_serial is not None else inst.ftdi_serial
        # M19 serial-first rule: when a slot has an assigned ftdi_serial, do NOT restrict
        # USB scans by usb_path so the board moves freely across USB ports/hubs.
        if inst.configuration_profile is not None and eff_serial and usb_path is None:
            eff_usb_path = None
        else:
            eff_usb_path = usb_path if usb_path is not None else inst.usb_path
        self.expire_reservations()
        # M19 fail-closed guard: unpinned slot-managed boards never scan/match by enumeration order.
        if (
            inst.configuration_profile is not None
            and not eff_serial
            and not eff_usb_path
            and not busdev_num
        ):
            scan = {"usb": {"detected": False, "devices": []}, "jtag": {"detected": False, "error": "Slot has no assigned ftdi_serial or usb_path"}}
        else:
            scan = self._invoke_scanner(busdev_num=busdev_num, ftdi_serial=eff_serial, usb_path=eff_usb_path, profile=profile)
        now_s = _iso(_utc_now_dt())

        usb = scan.get("usb") if isinstance(scan.get("usb"), dict) else {}
        jtag = scan.get("jtag") if isinstance(scan.get("jtag"), dict) else {}

        devices = usb.get("devices") if isinstance(usb.get("devices"), list) else []
        if inst.configuration_profile is not None:
            matching_devices, slot_match_err = match_device_to_slot(devices, inst)
            if busdev_num:
                matching_devices = [d for d in matching_devices if d.get("busdev_num") == busdev_num]
            ambiguous = slot_match_err == "ambiguous_usb_device" or len(matching_devices) > 1
        else:
            matching_devices = [
                d for d in devices
                if device_matches_profile(d, profile)
                and (not eff_usb_path or d.get("usb_path") == eff_usb_path)
                and (not eff_serial or d.get("ftdi_serial") == eff_serial)
                and (not busdev_num or d.get("busdev_num") == busdev_num)
            ]
            # Fail closed on ambiguous unpinned multi-board USB detection (shared 1234-tul serial).
            ambiguous = len(matching_devices) > 1
        usb_ok = bool(usb.get("detected")) and len(matching_devices) == 1
        detected_model = (str(jtag.get("fpga_model") or "").strip().lower() or None) if usb_ok else None
        det_idcode = normalize_jtag_idcode(jtag.get("idcode")) if jtag.get("idcode") else None
        exp_idcode = normalize_jtag_idcode(profile.jtag_idcode)
        idcode_ok = (exp_idcode is None or det_idcode is None or det_idcode == exp_idcode)
        jtag_ok = (
            (not ambiguous)
            and bool(jtag.get("detected"))
            and detected_model == profile.jtag_model.lower()
            and idcode_ok
        )
        hw_detected = usb_ok and jtag_ok and bool(inst.enabled) and bool(inst.programming_enabled)

        jtag_record = dict(jtag)
        seen_busdev = None
        seen_usb_path = None
        if len(matching_devices) == 1:
            primary = matching_devices[0]
            seen_busdev = str(primary.get("busdev_num") or "") or None
            seen_usb_path = str(primary.get("usb_path") or "") or None
            jtag_record["_usb_identity"] = {
                "busdev_num": primary.get("busdev_num"),
                "usb_path": primary.get("usb_path"),
                "serial_port": primary.get("serial_port"),
                "ftdi_serial": primary.get("ftdi_serial"),
                "vendor_string": primary.get("vendor_string"),
                "model_string": primary.get("model_string"),
                "transport": primary.get("transport") or profile.transport,
                "shared_factory_serial": bool(primary.get("shared_factory_serial")),
            }

        with self._lock:
            row = self._conn.execute(
                "SELECT error_code, last_seen_busdev, last_seen_usb_path FROM board_states WHERE board_id = ?",
                (inst.board_id,),
            ).fetchone()
            existing_err = row["error_code"] if row else None
            eff_seen_bd = seen_busdev if seen_busdev is not None else (row["last_seen_busdev"] if row else None)
            eff_seen_up = seen_usb_path if seen_usb_path is not None else (row["last_seen_usb_path"] if row else None)
            # Persist explicit ambiguity error; clear it automatically once disambiguated.
            if ambiguous:
                err_code_out = "ambiguous_usb_device"
                err_msg_out = (
                    f"{len(matching_devices)} matching USB devices ({profile.usb_vid}:{profile.usb_pid}) "
                    "found without unique serial/usb_path identity; refusing to guess board."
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
                        last_seen_busdev = ?,
                        last_seen_usb_path = ?,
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
                        eff_seen_bd,
                        eff_seen_up,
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
                        last_seen_busdev = ?,
                        last_seen_usb_path = ?,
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
                        eff_seen_bd,
                        eff_seen_up,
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
