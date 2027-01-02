"""Multi-family physical slot configuration catalog for FPGA Nexus.

Generalizes the M19 ``physical_slots`` configuration layer across all five lab
board families while delegating all MDP-specific definitions verbatim to
``common.mdp_configs`` (preserving backward compatibility with M19/M22/M23).

Safety invariants:
- No board family with ``BoardProfile.enabled=False`` (e.g. ``intel_de10_standard``)
  may be marked ``programming_enabled=True`` in a slot configuration.
- ``electronic_jumper_sense`` is always ``False`` (no live jumper telemetry exists).
- Declarative 4-board DE10-Standard slot definitions are NOT auto-seeded into live
  databases; physical USB paths/serials must be measured and pinned explicitly.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Dict, List, Mapping, Optional, Tuple

from common.mdp_configs import MDP_CONFIG_PROFILES, MDPConfigProfile

DE10_STANDARD_BOARD_FAMILY = "intel_de10_standard"
DE10_STANDARD_CONFIG_ID = "de10_standard_jtag_sram"
DE10_STANDARD_SLOT_IDS: Tuple[str, ...] = (
    "de10_standard_01",
    "de10_standard_02",
    "de10_standard_03",
    "de10_standard_04",
)


@dataclass(frozen=True)
class SlotConfigProfile:
    """Immutable slot capability/programming profile for any FPGA Nexus board family."""

    config_id: str
    display_name: str
    board_family: str
    supported_targets: Tuple[str, ...]
    capabilities: Tuple[str, ...]
    supported_programming_methods: Tuple[str, ...]
    programming_enabled: bool
    allowed_extensions: Tuple[str, ...]
    jumper_summary: str
    jumper_verification_status: str = "physical_verification_required"
    unavailable_reason: str = ""
    electronic_jumper_sense: bool = False
    flash_device: str = ""
    intended_boot_target: str = ""
    sw5_orientation: str = ""
    config_verification_basis: str = "physical_verification_required"

    def to_dict(self) -> Dict[str, object]:
        d = asdict(self)
        d["supported_targets"] = list(self.supported_targets)
        d["capabilities"] = list(self.capabilities)
        d["supported_programming_methods"] = list(self.supported_programming_methods)
        d["allowed_extensions"] = list(self.allowed_extensions)
        return d


def _from_mdp(cfg: MDPConfigProfile) -> SlotConfigProfile:
    return SlotConfigProfile(
        config_id=cfg.config_id,
        display_name=cfg.display_name,
        board_family=cfg.board_family,
        supported_targets=cfg.supported_targets,
        capabilities=cfg.capabilities,
        supported_programming_methods=cfg.supported_programming_methods,
        programming_enabled=cfg.programming_enabled,
        allowed_extensions=cfg.allowed_extensions,
        jumper_summary=cfg.jumper_summary,
        jumper_verification_status=cfg.jumper_verification_status,
        unavailable_reason=cfg.unavailable_reason,
        electronic_jumper_sense=False,
        flash_device=cfg.flash_device,
        intended_boot_target=cfg.intended_boot_target,
        sw5_orientation=cfg.sw5_orientation,
        config_verification_basis=cfg.config_verification_basis,
    )


_NON_MDP_SLOT_CONFIGS: Dict[str, SlotConfigProfile] = {
    "pynq_z2_jtag_sram": SlotConfigProfile(
        config_id="pynq_z2_jtag_sram",
        display_name="PYNQ-Z2: Volatile JTAG SRAM",
        board_family="pynq_z2",
        supported_targets=("xc7z020",),
        capabilities=("jtag_sram", "ps_linux_preserved"),
        supported_programming_methods=("openfpgaloader_sram",),
        programming_enabled=True,
        allowed_extensions=(".bit",),
        jumper_summary="Verify JP4=JTAG. Factory FTDI serial '1234-tul' is shared; pin physical usb_path.",
        jumper_verification_status="physical_verification_required",
        config_verification_basis="standard_family_profile",
    ),
    "ecp5_versa_jtag_sram": SlotConfigProfile(
        config_id="ecp5_versa_jtag_sram",
        display_name="Lattice ECP5-5G Versa: Volatile JTAG SRAM",
        board_family="lattice_ecp5_versa_01",
        supported_targets=("lfe5um5g_45f",),
        capabilities=("jtag_sram",),
        supported_programming_methods=("openfpgaloader_sram",),
        programming_enabled=True,
        allowed_extensions=(".bit",),
        jumper_summary="Verify J50 (ispClock 0x00191043) and unique serial or usb_path across all 4 Versa boards.",
        jumper_verification_status="physical_verification_required",
        config_verification_basis="standard_family_profile",
    ),
    "shrike_lite_cdc_sram": SlotConfigProfile(
        config_id="shrike_lite_cdc_sram",
        display_name="Vicharak Shrike-lite: USB-CDC MicroPython SRAM",
        board_family="vicharak_shrike_lite_01",
        supported_targets=("slg47910v",),
        capabilities=("usb_cdc_sram",),
        supported_programming_methods=("shrike_mpremote_sram",),
        programming_enabled=True,
        allowed_extensions=(".bin",),
        jumper_summary="Confirm MicroPython mode (not BOOTSEL) and /dev/ttyACMx mapping; no OTP NVM writes.",
        jumper_verification_status="physical_verification_required",
        config_verification_basis="standard_family_profile",
    ),
    DE10_STANDARD_CONFIG_ID: SlotConfigProfile(
        config_id=DE10_STANDARD_CONFIG_ID,
        display_name="Terasic DE10-Standard: Volatile JTAG SRAM (@2, Pending HW Validation)",
        board_family=DE10_STANDARD_BOARD_FAMILY,
        supported_targets=("5csxfc6d6",),
        capabilities=("jtag_sram_at2", "socvhps_protected", "epcs128_protected"),
        supported_programming_methods=("quartus_pgm_sof_at2",),
        programming_enabled=False,
        allowed_extensions=(".sof",),
        jumper_summary=(
            "Connect 12V DC (OFF while wiring) and micro-USB J13 (USB-Blaster II). "
            "Record SW10 MSEL[4:0] (10010=AS EPCS128, 01010=FPPx32 HPS/SD). "
            "Volatile .sof @2 only; SOCVHPS @1, EPCS128, and HPS microSD are never written. "
            "Pin each of the 4 boards by unique USB serial (if present) or physical usb_path."
        ),
        jumper_verification_status="physical_verification_required",
        unavailable_reason=(
            "intel_de10_standard remains disabled pending supervised physical validation "
            "(SW10 MSEL check, USB-Blaster II enumeration, and read-only jtagconfig @1/@2 verification)."
        ),
        config_verification_basis="software_ready_pending_hardware_validation",
    ),
}

SLOT_CONFIG_PROFILES: Dict[str, SlotConfigProfile] = {
    **{k: _from_mdp(v) for k, v in MDP_CONFIG_PROFILES.items()},
    **_NON_MDP_SLOT_CONFIGS,
}

DEFAULT_CONFIG_BY_FAMILY: Dict[str, str] = {
    "pynq_z2": "pynq_z2_jtag_sram",
    "lattice_ecp5_versa_01": "ecp5_versa_jtag_sram",
    "vicharak_shrike_lite_01": "shrike_lite_cdc_sram",
    DE10_STANDARD_BOARD_FAMILY: DE10_STANDARD_CONFIG_ID,
}


def get_slot_config(config_id: str) -> SlotConfigProfile:
    """Return the immutable ``SlotConfigProfile`` for ``config_id`` or raise ValueError."""
    key = (config_id or "").strip().lower()
    cfg = SLOT_CONFIG_PROFILES.get(key)
    if cfg is None:
        valid = ", ".join(sorted(SLOT_CONFIG_PROFILES.keys()))
        raise ValueError(f"Unknown configuration_profile '{config_id}'. Valid values: {valid}")
    return cfg


def default_slot_config_for_family(board_family: str) -> Optional[SlotConfigProfile]:
    """Return the default single-profile config for non-MDP families, or None if explicit selection is required."""
    fam = (board_family or "").strip().lower()
    cid = DEFAULT_CONFIG_BY_FAMILY.get(fam)
    return SLOT_CONFIG_PROFILES[cid] if cid is not None else None


def list_slot_configs(*, board_family: Optional[str] = None) -> List[Dict[str, object]]:
    fam_l = board_family.strip().lower() if board_family and board_family.strip() else None
    out: List[Dict[str, object]] = []
    for k in sorted(SLOT_CONFIG_PROFILES.keys()):
        cfg = SLOT_CONFIG_PROFILES[k]
        if fam_l is not None and cfg.board_family.lower() != fam_l:
            continue
        out.append(cfg.to_dict())
    return out


def build_de10_standard_slot_definitions(
    *,
    gateway_id: str = "gw-01",
    usb_paths: Optional[Mapping[str, Optional[str]]] = None,
    usb_serials: Optional[Mapping[str, Optional[str]]] = None,
) -> List[Dict[str, object]]:
    """Build four disabled, independently identifiable DE10-Standard slot definitions.

    Templates start unpinned unless explicit physical ``usb_paths`` / ``usb_serials``
    are supplied. Rejects duplicate pins immediately. Does NOT touch any database.
    """
    gw = (gateway_id or "").strip()
    if not gw:
        raise ValueError("gateway_id must be non-empty")
    path_map = dict(usb_paths or {})
    ser_map = dict(usb_serials or {})
    seen_paths: Dict[str, str] = {}
    seen_serials: Dict[str, str] = {}
    defs: List[Dict[str, object]] = []
    for idx, slot_id in enumerate(DE10_STANDARD_SLOT_IDS, start=1):
        up = (str(path_map[slot_id]).strip() or None) if slot_id in path_map and path_map[slot_id] is not None else None
        ser = (str(ser_map[slot_id]).strip() or None) if slot_id in ser_map and ser_map[slot_id] is not None else None
        if up is not None:
            up_k = up.lower()
            if up_k in seen_paths:
                raise ValueError(f"Duplicate usb_path '{up}' assigned to '{seen_paths[up_k]}' and '{slot_id}'")
            seen_paths[up_k] = slot_id
        if ser is not None:
            ser_k = ser.lower()
            if ser_k in seen_serials:
                raise ValueError(f"Duplicate ftdi_serial '{ser}' assigned to '{seen_serials[ser_k]}' and '{slot_id}'")
            seen_serials[ser_k] = slot_id
        defs.append({
            "slot_id": slot_id,
            "gateway_id": gw,
            "display_name": f"DE10-Standard #{idx}",
            "board_family": DE10_STANDARD_BOARD_FAMILY,
            "configuration_profile": DE10_STANDARD_CONFIG_ID,
            "ftdi_serial": ser,
            "usb_path": up,
            "enabled": False,
            "configuration_verified": False,
            "electronic_jumper_sense": False,
            "programming_enabled": False,
            "notes": (
                f"DE10-Standard unit #{idx} (pending physical validation: "
                "SW10 MSEL check, J13 USB-Blaster II pinning, jtagconfig @1/@2 verification)."
            ),
        })
    return defs
