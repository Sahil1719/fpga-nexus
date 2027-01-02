"""Board profile registry and allowlist for FPGA Nexus.

Only hardware-verified boards are enabled in SUPPORTED_BOARDS. Future boards
such as Intel DE10-Standard and Vicharak Shrike Lite remain disabled
(``enabled=False``) until their FPGA part, constraints, USB/JTAG identifiers,
validator, and programming command have been independently tested on hardware.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Dict, List, Optional, Tuple


@dataclass(frozen=True)
class BoardProfile:
    """Immutable hardware, validation, and programming config for one FPGA board model."""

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
    # Multi-board extension fields (all defaulted for backward compatibility).
    vendor: str = ""
    fpga_vendor: str = ""
    mcu_part: Optional[str] = None
    transport: str = "usb_jtag"
    jtag_required: bool = True
    jtag_idcode: Optional[str] = None
    programming_interface: str = "FTDI USB-JTAG"
    bitstream_validator: str = "xilinx_7series_bit"
    allowed_extensions: Tuple[str, ...] = (".bit",)
    programmer_kind: str = "openfpgaloader"
    programmer_executable: Optional[str] = None
    jtag_executable: Optional[str] = None
    programmer_cable: Optional[str] = None
    ftdi_channel: Optional[int] = None
    programmer_freq_hz: Optional[int] = None
    programmer_file_type: Optional[str] = None
    jtag_misc_devices: Tuple[str, ...] = ()
    jtag_index_chain: Optional[int] = None
    default_timeout_seconds: int = 120
    usb_vendor_match: Optional[str] = None
    usb_model_match: Optional[str] = None
    require_usb_strings: bool = False
    toolchain_requirements: Tuple[str, ...] = ()
    jtag_hint: str = "Verify board power and JTAG interface configuration."

    def to_dict(self) -> Dict[str, object]:
        d = asdict(self)
        d["access_modes"] = list(self.access_modes)
        d["allowed_extensions"] = list(self.allowed_extensions)
        d["jtag_misc_devices"] = list(self.jtag_misc_devices)
        d["toolchain_requirements"] = list(self.toolchain_requirements)
        return d


# Operationally approved board allowlist (plus disabled future-family placeholders).
SUPPORTED_BOARDS: Dict[str, BoardProfile] = {
    "pynq_z2": BoardProfile(
        board_id="pynq_z2",
        display_name="Digilent / TUL PYNQ-Z2",
        vendor="Xilinx / Digilent / TUL",
        fpga_vendor="Xilinx",
        fpga_part="xc7z020clg400-1",
        jtag_model="xc7z020",
        jtag_idcode="0x03727093",
        family="zynq",
        manufacturer="xilinx",
        usb_vid="0403",
        usb_pid="6010",
        usb_vendor_match=r"(?i)^xilinx$",
        usb_model_match=r"(?i)^tul$",
        require_usb_strings=False,
        programming_interface="FTDI USB-JTAG",
        bitstream_validator="xilinx_7series_bit",
        allowed_extensions=(".bit",),
        programmer="openFPGALoader",
        programmer_board_id="pynq_z2",
        programming_mode="sram",
        default_timeout_seconds=120,
        enabled=True,
        toolchain_requirements=("vivado or openxc7 (yosys + nextpnr-xilinx)", "openFPGALoader"),
        jtag_hint="powered off or JP4 not set to JTAG",
        notes=(
            "Volatile SRAM loading via FTDI FT2232H Channel A USB-JTAG (port J14). "
            "Hardware detection includes ARM Cortex-A9 DAP (0x4ba00477) "
            "and XC7Z020 PL TAP (0x3727093). No microSD, PYNQ Linux, or board Ethernet required."
        ),
        access_modes=("jtag_sram",),
    ),
    "lattice_ecp5_versa_01": BoardProfile(
        board_id="lattice_ecp5_versa_01",
        display_name="Lattice ECP5-5G Versa",
        vendor="Lattice Semiconductor",
        fpga_vendor="Lattice Semiconductor",
        fpga_part="LFE5UM5G-45F",
        jtag_model="LFE5UM5G-45",
        jtag_idcode="0x81112043",
        family="ECP5",
        manufacturer="lattice",
        usb_vid="0403",
        usb_pid="6010",
        usb_vendor_match=r"(?i)^ftdi$",
        usb_model_match=r"(?i)lattice.*ecp5.*5g.*versa",
        require_usb_strings=True,
        programming_interface="FTDI USB-JTAG",
        bitstream_validator="lattice_ecp5_bit",
        allowed_extensions=(".bit",),
        programmer="openFPGALoader",
        programmer_board_id="",
        programmer_cable="ft2232",
        programmer_file_type="bit",
        # Factory-default J50 jumper on ECP5-5G Versa includes ispClock 5406D (0x00191043, irlen 8)
        # alongside the LFE5UM5G-45 FPGA (index 0). Still works cleanly when J50 bypasses ispClock.
        jtag_misc_devices=("0x00191043,8,ispclock",),
        jtag_index_chain=0,
        programming_mode="sram",
        default_timeout_seconds=120,
        enabled=True,
        toolchain_requirements=("yosys (synth_ecp5)", "nextpnr-ecp5", "prjtrellis (ecppack)", "openFPGALoader"),
        jtag_hint="powered off or FTDI USB-JTAG interface unavailable",
        notes=(
            "Volatile SRAM loading via FTDI FT2232 USB-JTAG (LFE5UM5G-45F, CABGA381, "
            "IDCODE 0x81112043). Shares VID:PID 0403:6010 with PYNQ-Z2; always matched "
            "by FTDI/Lattice USB identity plus physical usb_path/serial pin."
        ),
        access_modes=("jtag_sram",),
    ),
    # Future board placeholders (disabled until independently verified on physical hardware).
    "intel_de10_standard": BoardProfile(
        board_id="intel_de10_standard",
        display_name="Terasic DE10-Standard (Software Ready — Pending HW Validation)",
        vendor="Terasic / Intel",
        fpga_vendor="Intel / Altera",
        fpga_part="5CSXFC6D6F31C6",
        jtag_model="5CSXFC6D6",
        jtag_idcode="0x02D020DD",
        family="cyclonev",
        manufacturer="altera",
        usb_vid="09fb",
        usb_pid="6810",
        usb_vendor_match=r"(?i)altera|intel",
        usb_model_match=r"(?i)blaster|de.?soc|cv.?soc",
        require_usb_strings=False,
        transport="usb_blaster2",
        jtag_required=True,
        programming_interface="USB-Blaster II (JTAG, J13)",
        bitstream_validator="intel_cyclonev_sof",
        allowed_extensions=(".sof", ".rbf"),
        programmer="quartus_pgm",
        programmer_kind="intel_quartus_pgm",
        programmer_executable="/home/sahiln/opt/quartus/qprogrammer/bin/quartus_pgm",
        jtag_executable="/home/sahiln/opt/quartus/qprogrammer/bin/jtagconfig",
        programmer_board_id="",
        # JTAG chain order on Cyclone V SoC: @1 SOCVHPS (0x4BA00477), @2 5CSXFC6D6 (0x02D020DD).
        jtag_misc_devices=("0x4ba00477,4,socvhps",),
        jtag_index_chain=2,
        programming_mode="sram",
        default_timeout_seconds=120,
        enabled=False,
        toolchain_requirements=(
            "Quartus Prime Lite/Standard (quartus_pgm, jtagconfig)",
            "Optional: openFPGALoader -c usb-blasterII (uncompressed .rbf)",
        ),
        jtag_hint="ensure 12V DC power is ON, USB-Blaster II J13 is connected, and SW10 MSEL[4:0] matches approved mode (AS 10010 or FPPx32 01010)",
        notes=(
            "Software profile and offline adapter implemented (M25 Phase F); remains disabled "
            "(enabled=False) pending physical validation. USB-Blaster II enumerates as 09fb:6810 "
            "(uninitialized FX2) or 09fb:6010 (initialized). Volatile SRAM JTAG @2 only; "
            "SOCVHPS @1, EPCS128, and HPS microSD must never be modified."
        ),
        access_modes=("jtag_sram",),
    ),
    "vicharak_shrike_lite_01": BoardProfile(
        board_id="vicharak_shrike_lite_01",
        display_name="Vicharak Shrike-lite",
        vendor="Vicharak",
        fpga_vendor="Renesas",
        mcu_part="RP2040",
        fpga_part="SLG47910V",
        jtag_model="SLG47910V",
        family="ForgeFPGA",
        manufacturer="renesas",
        usb_vid="2e8a",
        usb_pid="0005",
        usb_vendor_match=r"(?i)micropython|raspberry|vicharak|shrike",
        usb_model_match=r"(?i)board[ _]in[ _]fs[ _]mode|shrike|pico|rp2",
        require_usb_strings=False,
        transport="usb_cdc",
        jtag_required=False,
        programming_interface="USB-CDC (RP2040 MicroPython -> SPI)",
        bitstream_validator="forgefpga_slg47910_bin",
        allowed_extensions=(".bin",),
        programmer="mpremote",
        programmer_kind="shrike_mpremote",
        programmer_executable="/home/sahiln/opt/shrike/venv/bin/mpremote",
        programmer_board_id="",
        programming_mode="sram",
        default_timeout_seconds=60,
        enabled=True,
        toolchain_requirements=(
            "Renesas Go Configure Software Hub (ForgeFPGA Workshop)",
            "mpremote (isolated ~/opt/shrike/venv)",
            "shrike-lite-micropython.uf2",
        ),
        jtag_hint="ensure USB-C is connected and Shrike MicroPython firmware is running (not BOOTSEL mode)",
        notes=(
            "Shrike-lite v1.0 pairs an RP2040 host MCU with a Renesas ForgeFPGA SLG47910V "
            "(1120 x 5-input LUTs, 24-pin STQFN). No USB-JTAG: gateway transfers the 46,408-byte "
            ".bin bitstream via mpremote over USB-CDC and triggers shrike.flash() over internal SPI0."
        ),
        access_modes=("usb_spi_sram",),
    ),
    "lattice_ice40up5k_mdp": BoardProfile(
        board_id="lattice_ice40up5k_mdp",
        display_name="Lattice iCE40UP5K MDP (U3)",
        vendor="Lattice Semiconductor / Pactron",
        fpga_vendor="Lattice Semiconductor",
        fpga_part="iCE40UP5K-UWG30",
        jtag_model="iCE40UP5K",
        jtag_idcode=None,
        family="iCE40UP",
        manufacturer="lattice",
        usb_vid="0403",
        usb_pid="6010",
        usb_vendor_match=r"(?i)^ftdi$",
        usb_model_match=r"(?i)^dual[ _]rs232-hs$",
        require_usb_strings=True,
        transport="usb_spi",
        jtag_required=False,
        programming_interface="FTDI USB-SPI (CRAM)",
        bitstream_validator="lattice_ice40up5k_bin",
        allowed_extensions=(".bin",),
        programmer="iceprog",
        programmer_kind="ice40_iceprog",
        programmer_executable="/home/sahiln/opt/ecp5/bin/iceprog",
        programmer_board_id="",
        programmer_cable="ft2232",
        ftdi_channel=0,
        programming_mode="sram",
        default_timeout_seconds=60,
        enabled=True,
        toolchain_requirements=(
            "yosys (synth_ice40)",
            "nextpnr-ice40 (--up5k --package uwg30)",
            "icestorm (icepack, iceprog)",
        ),
        jtag_hint="ensure SW2 is ON, J19 horizontal (PROG iCE), J28 open, SW5=ON/OFF (U3), and USB is connected",
        notes=(
            "Pactron 305-PD-17-0802 / Lattice iCE40UP5K-MDP-EVN Rev D (4x iCE40UP5K-UWG30, "
            "27 MHz oscillator U14 via J23 2-3). Volatile CRAM programming only via iceprog -S "
            "on FT2232H Channel A (no SPI flash writes to M25P80 U37). Shares VID:PID 0403:6010 "
            "with PYNQ-Z2 and ECP5-5G Versa; matched by FTDI/Dual_RS232-HS and usb_path (no iSerial)."
        ),
        access_modes=("usb_spi_sram",),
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


def get_board_profile_any(board_id: str) -> BoardProfile:
    """Return a BoardProfile even if ``enabled=False`` (for offline validation/admin inspection)."""
    if not isinstance(board_id, str) or not board_id.strip():
        raise UnsupportedBoardError("board_id must be a non-empty string")
    key = board_id.strip().lower()
    profile = SUPPORTED_BOARDS.get(key)
    if profile is None:
        known = ", ".join(sorted(SUPPORTED_BOARDS))
        raise UnsupportedBoardError(f"Unknown board '{board_id}'. Known boards: {known}")
    return profile


def list_all_board_profiles() -> List[Dict[str, object]]:
    """Return serializable dicts for all registered board profiles, including disabled ones."""
    return [p.to_dict() for _, p in sorted(SUPPORTED_BOARDS.items())]
