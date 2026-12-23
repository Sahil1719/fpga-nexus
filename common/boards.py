"""Board profile registry and allowlist for FPGA Nexus.

Only hardware-verified boards are enabled in SUPPORTED_BOARDS. Future boards
such as the Numato Mimas A7 must NOT be added as operationally supported until
their FPGA part, constraints, USB/JTAG identifiers, and programming command
have been independently tested on physical hardware.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Dict, List, Tuple


@dataclass(frozen=True)
class BoardProfile:
    """Immutable hardware and programming configuration for one FPGA board model."""

    board_id: str
    display_name: str
    fpga_part: str
    jtag_model: str
    family: str
    manufacturer: str
    usb_vid: str
    usb_pid: str
    programmer: str
    programmer_board_id: str
    programming_mode: str = "sram"
    enabled: bool = True
    notes: str = ""
    access_modes: Tuple[str, ...] = ("jtag_sram",)

    def to_dict(self) -> Dict[str, object]:
        d = asdict(self)
        d["access_modes"] = list(self.access_modes)
        return d


# Operationally approved board allowlist.
SUPPORTED_BOARDS: Dict[str, BoardProfile] = {
    "pynq_z2": BoardProfile(
        board_id="pynq_z2",
        display_name="Digilent / TUL PYNQ-Z2",
        fpga_part="xc7z020clg400-1",
        jtag_model="xc7z020",
        family="zynq",
        manufacturer="xilinx",
        usb_vid="0403",
        usb_pid="6010",
        programmer="openFPGALoader",
        programmer_board_id="pynq_z2",
        programming_mode="sram",
        enabled=True,
        notes=(
            "Volatile SRAM loading via FTDI FT2232H Channel A USB-JTAG (port J14). "
            "Hardware detection includes ARM Cortex-A9 DAP (0x4ba00477) "
            "and XC7Z020 PL TAP (0x3727093). No microSD, PYNQ Linux, or board Ethernet required."
        ),
        access_modes=("jtag_sram",),
    ),
}


class UnsupportedBoardError(ValueError):
    """Raised when a requested board_id is not in the approved allowlist."""


def get_board_profile(board_id: str) -> BoardProfile:
    """Return the approved BoardProfile for ``board_id`` or raise."""
    if not isinstance(board_id, str) or not board_id.strip():
        raise UnsupportedBoardError("board_id must be a non-empty string")
    key = board_id.strip().lower()
    profile = SUPPORTED_BOARDS.get(key)
    if profile is None or not profile.enabled:
        supported = ", ".join(sorted(k for k, v in SUPPORTED_BOARDS.items() if v.enabled))
        raise UnsupportedBoardError(
            f"Unsupported board '{board_id}'. Supported boards: {supported}"
        )
    return profile


def list_supported_boards() -> List[Dict[str, object]]:
    """Return serializable dicts for all enabled board profiles."""
    return [p.to_dict() for _, p in sorted(SUPPORTED_BOARDS.items()) if p.enabled]
