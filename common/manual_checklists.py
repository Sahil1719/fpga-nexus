"""Versioned manual cleanup verification checklists (M25.2 Workflow B).

Pure Python stdlib, immutable catalog. Manual cleanup verification MUST cite an
approved ``checklist_id`` and exact ``revision`` matching the target board family
(and configuration profile, if applicable). This never enables automated cleanup.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Dict, List, Optional, Tuple


@dataclass(frozen=True)
class ManualChecklistSpec:
    """Immutable definition of one versioned manual cleanup checklist."""

    checklist_id: str
    revision: int
    board_family: str
    title: str
    items: Tuple[str, ...]
    configuration_profile: Optional[str] = None
    requires_identity_attestation: bool = True
    requires_evidence_sha256: bool = True

    def to_dict(self) -> Dict[str, object]:
        d = asdict(self)
        d["items"] = list(self.items)
        return d


DEFAULT_MANUAL_CHECKLISTS: Tuple[ManualChecklistSpec, ...] = (
    ManualChecklistSpec(
        checklist_id="pynq_z2_manual_cleanup",
        revision=1,
        board_family="pynq_z2",
        title="PYNQ-Z2 Manual Idle Cleanup Verification",
        items=(
            "Confirm physical board label and pinned USB port path match slot inventory.",
            "Confirm board power and JP4 JTAG boot jumper position.",
            "Confirm safe idle PL state (or approved power cycle) without modifying PS/microSD.",
            "Record evidence reference and SHA-256 of operator verification log/photo.",
        ),
    ),
    ManualChecklistSpec(
        checklist_id="ecp5_versa_manual_cleanup",
        revision=1,
        board_family="lattice_ecp5_versa_01",
        title="Lattice ECP5-5G Versa Manual Idle Cleanup Verification",
        items=(
            "Confirm physical board label, FTDI serial, and USB port match target slot.",
            "Confirm J50 jumper state and volatile SRAM-only configuration (no Flash write).",
            "Confirm LEDs and 7-segment display are in safe dark/idle state.",
            "Record evidence reference and SHA-256 of verification log/photo.",
        ),
    ),
    ManualChecklistSpec(
        checklist_id="mdp_u3_manual_cleanup",
        revision=1,
        board_family="lattice_ice40up5k_mdp",
        configuration_profile="mdp_u3_rgb_led",
        title="MDP-02 (U3 CRAM) Manual Idle Cleanup Verification",
        items=(
            "Confirm physical label MDP-02 and FTDI EEPROM serial MDP02RGB.",
            "Confirm SW2=ON, SW5=(1=OFF,2=ON), J19 horizontal (PROG iCE), J28 open.",
            "Confirm volatile CRAM is cleared/idle (D13 RGB and D7/D2 dark).",
            "Record evidence reference and SHA-256 of verification log/photo.",
        ),
    ),
    ManualChecklistSpec(
        checklist_id="mdp_u1_manual_cleanup",
        revision=1,
        board_family="lattice_ice40up5k_mdp",
        configuration_profile="mdp_u1_display",
        title="MDP-03 (U1 Display CRAM) Manual Idle Cleanup Verification",
        items=(
            "Confirm physical label MDP-03 and FTDI EEPROM serial MDP03DSP.",
            "Confirm SW2=ON, J19 horizontal (PROG iCE), and display target jumper configuration.",
            "Confirm LH154Q01 panel and user LEDs are in safe idle state.",
            "Record evidence reference and SHA-256 of verification log/photo.",
        ),
    ),
    ManualChecklistSpec(
        checklist_id="mdp_spi_flash_manual_cleanup",
        revision=1,
        board_family="lattice_ice40up5k_mdp",
        configuration_profile="mdp_spi_flash",
        title="MDP-01 (U37 SPI Flash) Manual Recovery Verification",
        items=(
            "Confirm physical label MDP-01 and FTDI EEPROM serial MDP01SPI.",
            "Confirm immutable archival backup (f2fd2fa7...050b) remains untouched.",
            "Verify U37 sectors 0-1 (0x000000-0x01FFFF) state and protected sectors 2-15 SHA-256 (5055d2b9...db4).",
            "Record full readback SHA-256 and cold-boot LED observation evidence.",
        ),
    ),
    ManualChecklistSpec(
        checklist_id="shrike_lite_manual_cleanup",
        revision=1,
        board_family="vicharak_shrike_lite_01",
        title="Vicharak Shrike-lite Manual Idle Cleanup Verification",
        items=(
            "Confirm physical board label and USB-CDC /dev/ttyACM port (not BOOTSEL).",
            "Confirm no residual user MicroPython scripts or LittleFS artifacts remain.",
            "Confirm RP2040 + SLG47910V are in safe idle state (no OTP NVM changes).",
            "Record evidence reference and SHA-256 of verification transcript.",
        ),
    ),
    ManualChecklistSpec(
        checklist_id="de10_standard_manual_cleanup",
        revision=1,
        board_family="intel_de10_standard",
        title="Terasic DE10-Standard Manual Idle Cleanup Verification",
        items=(
            "Confirm physical board label, USB-Blaster II bus/port/serial, and HPS isolation.",
            "Confirm MSEL[4:0] dip-switch configuration matches approved lab setting.",
            "Confirm Cyclone V SRAM is in safe idle state (no EPCQ/QSPI or HPS SD modification).",
            "Record evidence reference and SHA-256 of verification log/photo.",
        ),
    ),
)

_CHECKLIST_BY_KEY: Dict[Tuple[str, int], ManualChecklistSpec] = {
    (c.checklist_id, c.revision): c for c in DEFAULT_MANUAL_CHECKLISTS
}


class ManualChecklistError(ValueError):
    """Raised when a checklist reference or revision is missing or incompatible."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def list_manual_checklists(*, board_family: Optional[str] = None) -> List[Dict[str, object]]:
    fam = board_family.strip().lower() if isinstance(board_family, str) and board_family.strip() else None
    out = [
        c.to_dict()
        for c in DEFAULT_MANUAL_CHECKLISTS
        if (fam is None or c.board_family.lower() == fam)
    ]
    return out


def get_manual_checklist(checklist_id: str, revision: int) -> ManualChecklistSpec:
    if not isinstance(checklist_id, str) or not checklist_id.strip():
        raise ManualChecklistError("invalid_checklist", "checklist_id must be a non-empty string")
    if not isinstance(revision, int) or isinstance(revision, bool) or revision < 1:
        raise ManualChecklistError("invalid_checklist_revision", "checklist_revision must be a positive integer")
    spec = _CHECKLIST_BY_KEY.get((checklist_id.strip(), revision))
    if spec is None:
        raise ManualChecklistError(
            "checklist_not_found",
            f"Unknown manual checklist '{checklist_id}' revision {revision}",
        )
    return spec


def validate_checklist_reference(
    checklist_id: str,
    revision: int,
    *,
    board_family: str,
    configuration_profile: Optional[str] = None,
) -> ManualChecklistSpec:
    spec = get_manual_checklist(checklist_id, revision)
    if spec.board_family.lower() != str(board_family or "").strip().lower():
        raise ManualChecklistError(
            "checklist_family_mismatch",
            f"Checklist '{spec.checklist_id}' rev {spec.revision} targets '{spec.board_family}', not '{board_family}'",
        )
    if spec.configuration_profile is not None:
        got_prof = str(configuration_profile or "").strip().lower() or None
        if got_prof != spec.configuration_profile.lower():
            raise ManualChecklistError(
                "checklist_profile_mismatch",
                f"Checklist '{spec.checklist_id}' rev {spec.revision} requires configuration_profile '{spec.configuration_profile}'",
            )
    return spec
