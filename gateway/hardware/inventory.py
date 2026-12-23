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
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, List, Optional

from common.boards import BoardProfile, SUPPORTED_BOARDS, get_board_profile
from gateway.hardware.detector import validate_ftdi_serial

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


def list_inventory_dicts(inventory: Dict[str, BoardInstance]) -> List[Dict[str, object]]:
    return [
        {
            "board_id": inst.board_id,
            "profile_id": inst.profile_id,
            "display_name": inst.display_name,
            "fpga_part": inst.profile.fpga_part,
            "usb_path": inst.usb_path,
            "ftdi_serial": inst.ftdi_serial,
        }
        for _, inst in sorted(inventory.items())
    ]
