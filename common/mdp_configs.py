"""Immutable hardware configuration catalog for Lattice iCE40UP5K-MDP-EVN Rev D (M19).

Separates physical board *configuration profiles* (jumper/switch layouts) from:
- FPGA model profiles (``common.boards.SUPPORTED_BOARDS``)
- Registered physical board slots (``physical_slots`` DB / ``slots.json``)

Note: The MDP Rev D board provides NO electronic jumper-state feedback over USB.
``configuration_verified`` always reflects manual attestation, never live jumper sensing.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Dict, List, Tuple


@dataclass(frozen=True)
class MDPConfigProfile:
    """Capabilities and programming rules for one physical MDP jumper configuration."""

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
    sw5_orientation: str = (
        "SW5 is mounted horizontally (rotated 90 deg): LEFT=OFF (toward 1/2 and U30 BLE antenna), "
        "RIGHT=ON (toward ON silkscreen)."
    )
    config_verification_basis: str = "physical_verification_required"

    def to_dict(self) -> Dict[str, object]:
        d = asdict(self)
        d["supported_targets"] = list(self.supported_targets)
        d["capabilities"] = list(self.capabilities)
        d["supported_programming_methods"] = list(self.supported_programming_methods)
        d["allowed_extensions"] = list(self.allowed_extensions)
        return d


MDP_CONFIG_PROFILES: Dict[str, MDPConfigProfile] = {
    "mdp_spi_flash": MDPConfigProfile(
        config_id="mdp_spi_flash",
        display_name="MDP-01: SPI Flash configuration",
        board_family="lattice_ice40up5k_mdp",
        supported_targets=("u37_m25p80",),
        capabilities=("spi_flash_pending",),
        supported_programming_methods=(),
        programming_enabled=False,
        allowed_extensions=(),
        flash_device="U37 Micron M25P80 (8 Mb)",
        intended_boot_target="u3",
        config_verification_basis="operator_decided_boot_target_pending_alignment_and_verification",
        jumper_summary=(
            "Discovery-only (U37 Micron M25P80, 8 Mb; intended boot target: U3). "
            "SW5 orientation: LEFT=OFF, RIGHT=ON (rotated 90 deg). "
            "Expected ref for U37 + U3 boot: SW2=ON (UP), SW5=(2=ON [RIGHT], 1=OFF [LEFT]), "
            "SW9 all OFF (DOWN), J19 vertical (1-3, 2-4 PROG FLASH), J28=1-2 "
            "(M25P80_CSn -> iCE_SS), J23=2-3 (27 MHz), J17=9-10, J25=11-12, "
            "J26=1-2 & 3-4, J27=9-10. "
            "M19.4 audit observed SW5=(OFF,OFF) (selects U1, not U3) and J17/J25/J26/J27 "
            "all at 1-2 (all four FPGAs leave reset together after CRSTb release); "
            "J26=3-4 was open. Flash programming remains disabled; "
            "REQUIRES PHYSICAL VERIFICATION."
        ),
        jumper_verification_status="physical_verification_required",
        unavailable_reason=(
            "Hardware role is SPI Flash discovery-only (U37 Micron M25P80, intended boot "
            "target U3); SPI flash programming adapter is not implemented and remains disabled."
        ),
    ),
    "mdp_u3_rgb_led": MDPConfigProfile(
        config_id="mdp_u3_rgb_led",
        display_name="MDP-02: RGB + LED configuration",
        board_family="lattice_ice40up5k_mdp",
        supported_targets=("u3",),
        capabilities=("u3_cram", "discrete_leds_d7_d2", "rgb_led_d13"),
        supported_programming_methods=("iceprog_cram_s",),
        programming_enabled=True,
        allowed_extensions=(".bin",),
        config_verification_basis="operator_reported_corrections_pending_hw_verification",
        jumper_summary=(
            "SW5 orientation: LEFT=OFF, RIGHT=ON (rotated 90 deg). "
            "Schematic ref (U3 CRAM + D13 RGB): SW2=ON (UP), SW5=(2=ON [RIGHT], 1=OFF [LEFT]), "
            "SW9 all OFF (DOWN), J19 horizontal (== PROG iCE), J28 open, J23=2-3 (27 MHz), "
            "J17=9-10, J25=11-12, J26=1-2 & 3-4 simultaneously shorted (independent pairs: "
            "CRSTb_C and RGB_Anode), J27=9-10 (J27=3-4 camera rail optional/not needed). "
            "Operator-reported corrections applied post-M19.4; NOT independently hardware-verified. "
            "Discrepancy history: M18 D13 SOS test reported J17=1-2, J25=1-2, J26=3-4, "
            "J27=1-2, J28=open (J26=1-2 omitted), and M19.4 observed SW5=(OFF,OFF) with "
            "J17/J25/J27=1-2. REQUIRES PHYSICAL VERIFICATION before attesting."
        ),
        jumper_verification_status="physical_verification_required",
    ),
    "mdp_u1_display": MDPConfigProfile(
        config_id="mdp_u1_display",
        display_name="MDP-03: Display configuration",
        board_family="lattice_ice40up5k_mdp",
        supported_targets=("u1",),
        capabilities=("u1_cram", "mipi_dsi_lcd_lh154q01"),
        supported_programming_methods=("iceprog_cram_s",),
        programming_enabled=True,
        allowed_extensions=(".bin",),
        config_verification_basis="schematic_and_m18_verified_pending_sw5_and_slot_check",
        jumper_summary=(
            "SW5 orientation: LEFT=OFF, RIGHT=ON (rotated 90 deg). "
            "Schematic & M18 U1 LCD verified ref: SW2=ON (UP), "
            "SW5=(2=OFF [LEFT], 1=OFF [LEFT]), SW9 all OFF (DOWN), "
            "J19 horizontal (== PROG iCE), J28 open, J23=2-3 (27 MHz), "
            "J17=1-2, J25=11-12, J26=9-10, J27=9-10. "
            "Confirm both SW5 sliders are pushed LEFT and port-to-slot correlation is known; "
            "not electronically sensed; REQUIRES PHYSICAL VERIFICATION per unit before attesting."
        ),
        jumper_verification_status="physical_verification_required",
    ),
}


def get_mdp_config(config_id: str) -> MDPConfigProfile:
    """Return the immutable ``MDPConfigProfile`` for ``config_id`` or raise ValueError."""
    key = (config_id or "").strip().lower()
    cfg = MDP_CONFIG_PROFILES.get(key)
    if cfg is None:
        valid = ", ".join(sorted(MDP_CONFIG_PROFILES.keys()))
        raise ValueError(f"Unknown MDP configuration_profile '{config_id}'. Valid values: {valid}")
    return cfg


def list_mdp_configs() -> List[Dict[str, object]]:
    return [MDP_CONFIG_PROFILES[k].to_dict() for k in sorted(MDP_CONFIG_PROFILES.keys())]
