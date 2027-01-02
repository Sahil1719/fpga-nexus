"""Persistent physical USB-path board inventory mapping (Stage E2).

Separates immutable FPGA *model* profiles (``common.boards.SUPPORTED_BOARDS``)
from physical lab *instances* (e.g. ``pynq_z2_slot1`` pinned to a stable PCI/USB
port path such as ``pci-0000:00:14.0-usb-0:10``).

Why physical ``usb_path`` pinning matters:
- Real TUL PYNQ-Z2 boards share the factory FTDI serial ``1234-tul``.
- Linux ``busdev_num`` (e.g. ``001:035`` -> ``001:036``) changes across replugs/reboots.
- Sysfs ``ID_PATH`` (``usb_path``) remains bound to the physical hub/root port.
"""

from __future__ import annotations

import json
import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional, Sequence, Tuple

from common.boards import BoardProfile, SUPPORTED_BOARDS, get_board_profile, get_board_profile_any
from common.slot_configs import get_slot_config
from gateway.hardware.detector import device_matches_profile, validate_ftdi_serial

BOARD_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
USB_PATH_RE = re.compile(r"^pci-[0-9a-fA-F:.]+-usb-[0-9.:-]+$")


@dataclass(frozen=True)
class BoardInstance:
    """One physical FPGA board attached to a gateway PC."""

    board_id: str
    profile_id: str
    display_name: str
    profile: BoardProfile
    usb_path: Optional[str] = None
    ftdi_serial: Optional[str] = None
    # M19 configuration-aware slot registry metadata (all defaulted for backward compatibility).
    configuration_profile: Optional[str] = None
    supported_targets: Tuple[str, ...] = ()
    capabilities: Tuple[str, ...] = ()
    supported_programming_methods: Tuple[str, ...] = ()
    enabled: bool = True
    configuration_verified: bool = False
    electronic_jumper_sense: bool = False
    programming_enabled: bool = True
    notes: str = ""
    unavailable_reason: str = ""

    def to_slot_dict(self) -> Dict[str, object]:
        return {
            "slot_id": self.board_id,
            "board_family": self.profile_id,
            "display_name": self.display_name,
            "usb_path": self.usb_path,
            "ftdi_serial": self.ftdi_serial,
            "configuration_profile": self.configuration_profile,
            "supported_targets": list(self.supported_targets),
            "capabilities": list(self.capabilities),
            "supported_programming_methods": list(self.supported_programming_methods),
            "enabled": bool(self.enabled),
            "configuration_verified": bool(self.configuration_verified),
            "electronic_jumper_sense": False,
            "programming_enabled": bool(self.programming_enabled),
            "notes": self.notes,
        }


def validate_usb_path(usb_path: Optional[str]) -> Optional[str]:
    if usb_path is None or not str(usb_path).strip():
        return None
    val = str(usb_path).strip()
    if not USB_PATH_RE.match(val):
        raise ValueError(
            f"Invalid usb_path '{usb_path}'; expected PCI/USB path like 'pci-0000:00:14.0-usb-0:10'"
        )
    return val


def default_board_inventory() -> Dict[str, BoardInstance]:
    """Single-board backward-compatible default inventory matching SUPPORTED_BOARDS."""
    out: Dict[str, BoardInstance] = {}
    for bid, profile in SUPPORTED_BOARDS.items():
        if not profile.enabled:
            continue
        out[bid] = BoardInstance(
            board_id=bid,
            profile_id=bid,
            display_name=profile.display_name,
            profile=profile,
            usb_path=None,
            ftdi_serial=None,
        )
    return out


def load_board_inventory(path: Path) -> Dict[str, BoardInstance]:
    """Load and strictly validate a gateway ``boards.json`` physical instance config."""
    p = Path(path)
    raw = json.loads(p.read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or not isinstance(raw.get("boards"), list):
        raise ValueError(f"Board inventory '{p}' must be a JSON object with a 'boards' list")
    entries = raw["boards"]
    if not entries:
        raise ValueError(f"Board inventory '{p}' must contain at least one board entry")

    inventory: Dict[str, BoardInstance] = {}
    seen_usb_paths: Dict[str, str] = {}
    seen_serials: Dict[str, str] = {}

    for idx, item in enumerate(entries):
        if not isinstance(item, dict):
            raise ValueError(f"boards[{idx}] must be a JSON object")
        board_id = str(item.get("board_id") or "").strip().lower()
        if not BOARD_ID_RE.match(board_id):
            raise ValueError(f"boards[{idx}].board_id '{board_id}' is invalid")
        if board_id in inventory:
            raise ValueError(f"Duplicate board_id '{board_id}' in '{p}'")

        profile_id = str(item.get("profile_id") or board_id).strip().lower()
        profile = get_board_profile(profile_id)
        usb_path = validate_usb_path(item.get("usb_path"))
        ftdi_serial = validate_ftdi_serial(item.get("ftdi_serial"))

        if usb_path:
            if usb_path in seen_usb_paths:
                raise ValueError(
                    f"Duplicate usb_path '{usb_path}' bound to both '{seen_usb_paths[usb_path]}' and '{board_id}'"
                )
            seen_usb_paths[usb_path] = board_id
        if ftdi_serial:
            if ftdi_serial in seen_serials:
                raise ValueError(
                    f"Duplicate ftdi_serial '{ftdi_serial}' bound to both '{seen_serials[ftdi_serial]}' and '{board_id}'"
                )
            seen_serials[ftdi_serial] = board_id

        display_name = str(item.get("display_name") or profile.display_name).strip()[:100]
        inventory[board_id] = BoardInstance(
            board_id=board_id,
            profile_id=profile_id,
            display_name=display_name,
            profile=profile,
            usb_path=usb_path,
            ftdi_serial=ftdi_serial,
        )

    return inventory


def validate_slot_entries(entries: Sequence[object], *, source: str = "slot_registry") -> Dict[str, BoardInstance]:
    """Validate M19 physical slot records (unique slot_id, ftdi_serial, usb_path)."""
    if not isinstance(entries, (list, tuple)):
        raise ValueError(f"{source}: slots must be a list")

    slots: Dict[str, BoardInstance] = {}
    seen_serials: Dict[str, str] = {}
    seen_usb_paths: Dict[str, str] = {}

    for idx, item in enumerate(entries):
        if not isinstance(item, dict):
            raise ValueError(f"{source}[{idx}] must be a JSON object")
        slot_id = str(item.get("slot_id") or item.get("board_id") or "").strip().lower()
        if not BOARD_ID_RE.match(slot_id):
            raise ValueError(f"{source}[{idx}].slot_id '{slot_id}' is invalid")
        if slot_id in slots:
            raise ValueError(f"Duplicate slot_id '{slot_id}' in {source}")

        board_family = str(item.get("board_family") or item.get("profile_id") or "lattice_ice40up5k_mdp").strip().lower()
        profile = get_board_profile_any(board_family)
        usb_path = validate_usb_path(item.get("usb_path"))
        ftdi_serial = validate_ftdi_serial(item.get("ftdi_serial"))

        if ftdi_serial:
            ser_key = ftdi_serial.lower()
            if ser_key in seen_serials:
                raise ValueError(
                    f"Duplicate ftdi_serial '{ftdi_serial}' bound to both '{seen_serials[ser_key]}' and '{slot_id}'"
                )
            seen_serials[ser_key] = slot_id
        if usb_path:
            path_key = usb_path.lower()
            if path_key in seen_usb_paths:
                raise ValueError(
                    f"Duplicate usb_path '{usb_path}' bound to both '{seen_usb_paths[path_key]}' and '{slot_id}'"
                )
            seen_usb_paths[path_key] = slot_id

        raw_cfg = str(item.get("configuration_profile") or "").strip().lower() or None
        if raw_cfg is not None:
            cfg = get_slot_config(raw_cfg)
            if cfg.board_family != board_family:
                raise ValueError(
                    f"configuration_profile '{raw_cfg}' belongs to '{cfg.board_family}', not '{board_family}'"
                )
            display_name = str(item.get("display_name") or cfg.display_name).strip()[:100]
            supported_targets = cfg.supported_targets
            capabilities = cfg.capabilities
            supported_methods = cfg.supported_programming_methods
            prog_enabled = bool(cfg.programming_enabled and profile.enabled)
            unavailable_reason = cfg.unavailable_reason
        else:
            display_name = str(item.get("display_name") or profile.display_name).strip()[:100]
            supported_targets = tuple(str(x) for x in (item.get("supported_targets") or ()))
            capabilities = tuple(str(x) for x in (item.get("capabilities") or ()))
            supported_methods = tuple(str(x) for x in (item.get("supported_programming_methods") or ()))
            prog_enabled = bool(item.get("programming_enabled", True) and profile.enabled)
            unavailable_reason = (
                f"Board family '{board_family}' is disabled pending physical validation"
                if not profile.enabled
                else ""
            )

        if "enabled" in item:
            raw_enabled = item["enabled"]
            if not isinstance(raw_enabled, bool):
                raise ValueError(f"{source}[{idx}].enabled must be a boolean (true or false)")
            if not profile.enabled and raw_enabled is True:
                raise ValueError(
                    f"Board family '{board_family}' is disabled pending physical validation; "
                    f"slot '{slot_id}' must set enabled=False"
                )
            slot_enabled = False if not profile.enabled else raw_enabled
        else:
            slot_enabled = False if not profile.enabled else True

        slots[slot_id] = BoardInstance(
            board_id=slot_id,
            profile_id=board_family,
            display_name=display_name,
            profile=profile,
            usb_path=usb_path,
            ftdi_serial=ftdi_serial,
            configuration_profile=raw_cfg,
            supported_targets=supported_targets,
            capabilities=capabilities,
            supported_programming_methods=supported_methods,
            enabled=slot_enabled,
            configuration_verified=bool(item.get("configuration_verified", False)),
            electronic_jumper_sense=False,
            programming_enabled=prog_enabled,
            notes=str(item.get("notes") or "")[:500],
            unavailable_reason=unavailable_reason,
        )
    return slots


def load_slot_registry_with_meta(path: Path) -> Tuple[Dict[str, BoardInstance], Tuple[str, ...]]:
    """Load an M19 ``slots.json`` file returning ``(slots, managed_families)``."""
    p = Path(path)
    raw = json.loads(p.read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or not isinstance(raw.get("slots"), list):
        raise ValueError(f"Slot registry '{p}' must be a JSON object with a 'slots' list")
    slots = validate_slot_entries(raw["slots"], source=str(p))
    raw_fams = raw.get("managed_families")
    fams: set[str] = set()
    if isinstance(raw_fams, list):
        for f in raw_fams:
            fs = str(f or "").strip().lower()
            if fs:
                fams.add(fs)
    for inst in slots.values():
        if inst.configuration_profile is not None:
            fams.add(inst.profile_id.lower())
    if not fams:
        fams.add("lattice_ice40up5k_mdp")
    return slots, tuple(sorted(fams))


def load_slot_registry(path: Path) -> Dict[str, BoardInstance]:
    """Load and validate an M19 ``slots.json`` physical slot registry."""
    slots, _fams = load_slot_registry_with_meta(path)
    return slots


def save_slot_registry_atomic(
    path: Path,
    slots: Dict[str, BoardInstance],
    *,
    managed_families: Optional[Sequence[str]] = None,
) -> None:
    """Atomically persist ``slots.json`` with owner-only permissions (0600)."""
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    fams = {str(f).strip().lower() for f in (managed_families or ()) if str(f).strip()}
    for inst in slots.values():
        if inst.configuration_profile is not None:
            fams.add(inst.profile_id.lower())
    if not fams:
        fams.add("lattice_ice40up5k_mdp")
    payload = {
        "version": 1,
        "managed_families": sorted(fams),
        "slots": [inst.to_slot_dict() for _, inst in sorted(slots.items())],
    }
    data = json.dumps(payload, indent=2, sort_keys=True) + "\n"
    fd, tmp_name = tempfile.mkstemp(prefix=f".{p.name}.", suffix=".tmp", dir=str(p.parent))
    try:
        os.fchmod(fd, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(data)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp_name, p)
    except Exception:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def match_device_to_slot(
    devices: Sequence[Dict[str, object]],
    inst: BoardInstance,
) -> Tuple[List[Dict[str, object]], Optional[str]]:
    """Match detected USB devices to a slot: serial-first, usb_path fallback only.

    Returns ``(matched_devices, error_code)``:
    - If ``inst.ftdi_serial`` is configured: matches strictly by ``ftdi_serial``
      (ignoring ``usb_path`` so the board follows any USB port/hub). Fails closed
      with ``ambiguous_usb_device`` if more than one live device shares that serial.
    - Else if ``inst.usb_path`` is configured: matches strictly by ``usb_path`` and
      ignores devices that already carry a non-empty ``ftdi_serial`` so a serialized
      board can never be stolen by an unserialized fallback slot. Fails closed with
      ``ambiguous_usb_device`` on duplicate live ``usb_path`` matches.
    - Else: returns ``([], None)`` (unpinned slot; never guesses).
    """
    profile_devs = [d for d in devices if isinstance(d, dict) and device_matches_profile(d, inst.profile)]
    if inst.ftdi_serial:
        want_ser = inst.ftdi_serial.lower()
        hits = [d for d in profile_devs if str(d.get("ftdi_serial") or "").strip().lower() == want_ser]
        if len(hits) > 1:
            return hits, "ambiguous_usb_device"
        return hits, None
    if inst.usb_path:
        want_path = inst.usb_path.lower()
        hits = [
            d for d in profile_devs
            if str(d.get("usb_path") or "").strip().lower() == want_path
            and (
                not str(d.get("ftdi_serial") or "").strip()
                or bool(d.get("shared_factory_serial"))
            )
        ]
        if len(hits) > 1:
            return hits, "ambiguous_usb_device"
        return hits, None
    return [], None


def list_unassigned_devices(
    devices: Sequence[Dict[str, object]],
    inventory: Dict[str, BoardInstance],
    *,
    managed_families: Sequence[str] = ("lattice_ice40up5k_mdp",),
) -> List[Dict[str, object]]:
    """Report live devices in ``managed_families`` that did not uniquely match a registered slot."""
    fam_set = {f.strip().lower() for f in managed_families if f}
    if not fam_set:
        return []
    # Include disabled registered slots (e.g. MDP-01 discovery-only, DE10-01..04 pending HW)
    # so they are not surfaced as unassigned and accidentally re-assigned to another slot.
    managed_slots = [
        inst for inst in inventory.values()
        if inst.profile_id.lower() in fam_set
    ]

    out: List[Dict[str, object]] = []
    # Pre-compute serial and usb_path counts per managed family to detect live collisions.
    for fam in sorted(fam_set):
        prof = SUPPORTED_BOARDS.get(fam)
        if prof is None:
            continue
        fam_devs = [d for d in devices if isinstance(d, dict) and device_matches_profile(d, prof)]
        fam_slots = [s for s in managed_slots if s.profile_id.lower() == fam]
        ser_counts: Dict[str, int] = {}
        path_counts: Dict[str, int] = {}
        for d in fam_devs:
            ser = str(d.get("ftdi_serial") or "").strip().lower()
            if ser:
                ser_counts[ser] = ser_counts.get(ser, 0) + 1
            up = str(d.get("usb_path") or "").strip().lower()
            if up:
                path_counts[up] = path_counts.get(up, 0) + 1

        matched_ids: set[int] = set()
        for slot in fam_slots:
            hits, err = match_device_to_slot(fam_devs, slot)
            if err is None and len(hits) == 1:
                matched_ids.add(id(hits[0]))

        for d in fam_devs:
            if id(d) in matched_ids:
                continue
            ser_raw = str(d.get("ftdi_serial") or "").strip() or None
            up_raw = str(d.get("usb_path") or "").strip() or None
            if ser_raw and ser_counts.get(ser_raw.lower(), 0) > 1:
                reason = "duplicate_serial"
            elif up_raw and path_counts.get(up_raw.lower(), 0) > 1:
                reason = "duplicate_usb_path"
            elif ser_raw:
                reason = "unregistered_serial"
            elif not up_raw:
                reason = "missing_usb_path"
            else:
                reason = "unregistered_usb_path"
            out.append({
                "board_family": fam,
                "vendor_id": d.get("vendor_id"),
                "product_id": d.get("product_id"),
                "busdev_num": d.get("busdev_num"),
                "usb_path": up_raw,
                "ftdi_serial": ser_raw,
                "vendor_string": d.get("vendor_string"),
                "model_string": d.get("model_string"),
                "reason": reason,
            })
    return out


def list_inventory_dicts(inventory: Dict[str, BoardInstance]) -> List[Dict[str, object]]:
    return [
        {
            "board_id": inst.board_id,
            "profile_id": inst.profile_id,
            "display_name": inst.display_name,
            "fpga_part": inst.profile.fpga_part,
            "usb_path": inst.usb_path,
            "ftdi_serial": inst.ftdi_serial,
            "configuration_profile": inst.configuration_profile,
            "supported_targets": list(inst.supported_targets),
            "capabilities": list(inst.capabilities),
            "supported_programming_methods": list(inst.supported_programming_methods),
            "enabled": bool(inst.enabled),
            "configuration_verified": bool(inst.configuration_verified),
            "electronic_jumper_sense": False,
            "programming_enabled": bool(inst.programming_enabled),
        }
        for _, inst in sorted(inventory.items())
    ]
