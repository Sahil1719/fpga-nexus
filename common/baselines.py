"""Immutable golden baseline registry and cleanup validation helpers (M24 Phase 1).

Defines declarative, board-specific cleanup specifications for every hardware
family and configuration profile in FPGA Nexus without executing any hardware
operations. All entries start with ``auto_cleanup_supported=False`` and
``physical_validation_status="pending"`` until each board passes its own
physical validation gate.
"""

from __future__ import annotations

import hmac
import json
import re
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from typing import Dict, Mapping, Optional, Sequence, Tuple

from common.bitstream import (
    BITSTREAM_VALIDATORS,
    BitstreamValidationError,
    compute_sha256_file,
    parse_ice40_bin_header,
    validate_bitstream_file,
    validate_ecp5_bitstream_file,
    validate_forgefpga_bitstream_file,
    validate_ice40_bitstream_file,
)

HEX_ADDR_RE = re.compile(r"^0x[0-9a-fA-F]+$")
SHA256_HEX_RE = re.compile(r"^[0-9a-fA-F]{64}$")
JEDEC_BYTE_RE = re.compile(r"^0x[0-9a-fA-F]{2}$")
SAFE_BASELINE_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_.-]{1,63}$")

BASELINE_SCHEMA_VERSION = 1
MDP01_USER_ERASE_START = 0x000000
MDP01_USER_ERASE_END_EXCL = 0x020000
MDP01_USER_ERASE_BYTES = 131_072
MDP01_SECTOR_SIZE_KB = 64
MDP01_PROTECTED_REGION_SHA256 = "5055d2b94e61fef9bbe615f64b36c2dde4e5b24f4649f7cf513849a50a095db4"
DEFAULT_DISCONNECT_CLEANUP_GRACE_SECONDS = 300


class CleanupStrategy(str, Enum):
    """Board-specific cleanup mechanisms (no universal erase command)."""

    FLASH_ERASE_RANGE = "flash_erase_range"
    LOAD_GOLDEN_IDLE_CRAM = "load_golden_idle_cram"
    MCU_FS_DELETE_PLUS_IDLE = "mcu_fs_delete_plus_idle"
    MANUAL_MAINTENANCE = "manual_maintenance"


class BaselineType(str, Enum):
    """Classification of clean release baseline."""

    ERASED_USER_SECTORS = "erased_user_sectors"
    GOLDEN_IDLE_BITSTREAM = "golden_idle_bitstream"
    NONE = "none"


class CleanupState(str, Enum):
    """Universal lifecycle cleanup states persisted on board records."""

    IDLE = "idle"
    UNKNOWN_DIRTY = "unknown_dirty"
    RELEASE_REQUESTED = "release_requested"
    CLEANING = "cleaning"
    VERIFYING_CLEAN = "verifying_clean"
    CLEANUP_FAILED = "cleanup_failed"
    QUARANTINED = "quarantined"


class PhysicalValidationStatus(str, Enum):
    """Physical verification gate required before enabling automatic cleanup."""

    PENDING = "pending"
    PASSED = "passed"
    FAILED = "failed"


class BaselineValidationError(ValueError):
    """Raised when a baseline spec, registry file, or golden artifact is invalid."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


def _parse_addr(value: object, field_name: str) -> int:
    if isinstance(value, bool):
        raise BaselineValidationError("invalid_flash_range", f"{field_name} cannot be a boolean")
    if isinstance(value, int):
        addr = value
    elif isinstance(value, str) and HEX_ADDR_RE.match(value.strip()):
        addr = int(value.strip(), 16)
    else:
        raise BaselineValidationError(
            "invalid_flash_range",
            f"{field_name} must be an integer or 0x-prefixed hex address (got {value!r})",
        )
    if addr < 0:
        raise BaselineValidationError("invalid_flash_range", f"{field_name} must be non-negative")
    return addr


def _validate_sha256_or_none(value: Optional[str], field_name: str) -> Optional[str]:
    if value is None:
        return None
    s = str(value).strip().lower()
    if not SHA256_HEX_RE.match(s):
        raise BaselineValidationError(
            "invalid_sha256",
            f"{field_name} must be a 64-character hex SHA-256 digest",
        )
    return s


@dataclass(frozen=True)
class FlashRange:
    """Half-open SPI Flash byte range ``[start, end_exclusive)``."""

    start: int
    end_exclusive: int
    sector_size_kb: Optional[int] = None
    label: str = ""
    expected_sha256: Optional[str] = None

    @property
    def size_bytes(self) -> int:
        return self.end_exclusive - self.start

    def overlaps(self, other: "FlashRange") -> bool:
        return self.start < other.end_exclusive and other.start < self.end_exclusive

    def validate(self, field_name: str) -> None:
        if isinstance(self.start, bool) or isinstance(self.end_exclusive, bool):
            raise BaselineValidationError("invalid_flash_range", f"{field_name} bounds must be integers")
        if self.start < 0 or self.end_exclusive <= self.start:
            raise BaselineValidationError(
                "invalid_flash_range",
                f"{field_name} must satisfy 0 <= start < end_exclusive (got 0x{self.start:06x}..0x{self.end_exclusive:06x})",
            )
        if self.sector_size_kb is not None:
            if isinstance(self.sector_size_kb, bool) or self.sector_size_kb not in (4, 32, 64):
                raise BaselineValidationError(
                    "invalid_sector_size",
                    f"{field_name}.sector_size_kb must be 4, 32, or 64 (got {self.sector_size_kb!r})",
                )
            block = self.sector_size_kb * 1024
            if (self.start % block) != 0 or (self.end_exclusive % block) != 0:
                raise BaselineValidationError(
                    "unaligned_flash_range",
                    f"{field_name} (0x{self.start:06x}..0x{self.end_exclusive:06x}) is not aligned to {self.sector_size_kb} KiB sectors",
                )
        _validate_sha256_or_none(self.expected_sha256, f"{field_name}.expected_sha256")

    def to_dict(self) -> Dict[str, object]:
        out: Dict[str, object] = {
            "start": f"0x{self.start:06x}",
            "end_exclusive": f"0x{self.end_exclusive:06x}",
            "size_bytes": self.size_bytes,
        }
        if self.sector_size_kb is not None:
            out["sector_size_kb"] = self.sector_size_kb
        if self.label:
            out["label"] = self.label
        if self.expected_sha256 is not None:
            out["expected_sha256"] = self.expected_sha256.lower()
        return out

    @classmethod
    def from_dict(cls, data: Mapping[str, object], field_name: str) -> "FlashRange":
        if not isinstance(data, Mapping):
            raise BaselineValidationError("invalid_flash_range", f"{field_name} must be an object")
        start = _parse_addr(data.get("start"), f"{field_name}.start")
        end_excl = _parse_addr(data.get("end_exclusive"), f"{field_name}.end_exclusive")
        raw_sec = data.get("sector_size_kb")
        sec_kb = int(raw_sec) if (raw_sec is not None and not isinstance(raw_sec, bool)) else (
            raw_sec if isinstance(raw_sec, bool) else None
        )
        raw_sha = data.get("expected_sha256")
        sha = _validate_sha256_or_none(str(raw_sha) if raw_sha is not None else None, f"{field_name}.expected_sha256")
        rng = cls(
            start=start,
            end_exclusive=end_excl,
            sector_size_kb=sec_kb,  # type: ignore[arg-type]
            label=str(data.get("label") or ""),
            expected_sha256=sha,
        )
        rng.validate(field_name)
        return rng


@dataclass(frozen=True)
class GoldenBaselineSpec:
    """Immutable cleanup baseline specification for one board family or configuration profile."""

    baseline_id: str
    version: int
    board_family: str
    configuration_profile: Optional[str]
    programming_method: str
    cleanup_strategy: CleanupStrategy
    baseline_type: BaselineType
    auto_cleanup_supported: bool = False
    physical_validation_status: PhysicalValidationStatus = PhysicalValidationStatus.PENDING
    golden_artifact_path: Optional[str] = None
    golden_artifact_sha256: Optional[str] = None
    crc_validation_required: bool = False
    bitstream_validator: Optional[str] = None
    expected_fpga_part: Optional[str] = None
    expected_jtag_idcode: Optional[str] = None
    max_flash_size_bytes: Optional[int] = None
    permitted_erase_ranges: Tuple[FlashRange, ...] = ()
    protected_flash_regions: Tuple[FlashRange, ...] = ()
    expected_jedec_id: Optional[Tuple[str, ...]] = None
    require_unique_serial: bool = True
    verification_method: str = ""
    required_reset_procedure: str = ""
    cleanup_timeout_seconds: int = 0
    recovery_procedure: str = ""
    validated_at: Optional[str] = None
    validation_ref: Optional[str] = None

    @property
    def registry_key(self) -> Tuple[str, Optional[str]]:
        prof = self.configuration_profile.strip().lower() if self.configuration_profile else None
        return (self.board_family.strip().lower(), prof)

    def to_dict(self) -> Dict[str, object]:
        return {
            "baseline_id": self.baseline_id,
            "version": self.version,
            "board_family": self.board_family,
            "configuration_profile": self.configuration_profile,
            "programming_method": self.programming_method,
            "cleanup_strategy": self.cleanup_strategy.value,
            "baseline_type": self.baseline_type.value,
            "auto_cleanup_supported": self.auto_cleanup_supported,
            "physical_validation_status": self.physical_validation_status.value,
            "golden_artifact_path": self.golden_artifact_path,
            "golden_artifact_sha256": self.golden_artifact_sha256,
            "crc_validation_required": self.crc_validation_required,
            "bitstream_validator": self.bitstream_validator,
            "expected_fpga_part": self.expected_fpga_part,
            "expected_jtag_idcode": self.expected_jtag_idcode,
            "max_flash_size_bytes": self.max_flash_size_bytes,
            "permitted_erase_ranges": [r.to_dict() for r in self.permitted_erase_ranges],
            "protected_flash_regions": [r.to_dict() for r in self.protected_flash_regions],
            "expected_jedec_id": list(self.expected_jedec_id) if self.expected_jedec_id is not None else None,
            "require_unique_serial": self.require_unique_serial,
            "verification_method": self.verification_method,
            "required_reset_procedure": self.required_reset_procedure,
            "cleanup_timeout_seconds": self.cleanup_timeout_seconds,
            "recovery_procedure": self.recovery_procedure,
            "validated_at": self.validated_at,
            "validation_ref": self.validation_ref,
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, object]) -> "GoldenBaselineSpec":
        if not isinstance(data, Mapping):
            raise BaselineValidationError("invalid_baseline", "Baseline entry must be a JSON object")
        try:
            strategy = CleanupStrategy(str(data.get("cleanup_strategy") or ""))
        except ValueError as exc:
            raise BaselineValidationError(
                "invalid_cleanup_strategy",
                f"Unknown cleanup_strategy: {data.get('cleanup_strategy')!r}",
            ) from exc
        try:
            btype = BaselineType(str(data.get("baseline_type") or ""))
        except ValueError as exc:
            raise BaselineValidationError(
                "invalid_baseline_type",
                f"Unknown baseline_type: {data.get('baseline_type')!r}",
            ) from exc
        try:
            vstatus = PhysicalValidationStatus(str(data.get("physical_validation_status") or "pending"))
        except ValueError as exc:
            raise BaselineValidationError(
                "invalid_validation_status",
                f"Unknown physical_validation_status: {data.get('physical_validation_status')!r}",
            ) from exc

        auto_sup = data.get("auto_cleanup_supported", False)
        if not isinstance(auto_sup, bool):
            raise BaselineValidationError("invalid_baseline", "auto_cleanup_supported must be a boolean")
        crc_req = data.get("crc_validation_required", False)
        if not isinstance(crc_req, bool):
            raise BaselineValidationError("invalid_baseline", "crc_validation_required must be a boolean")
        uniq_ser = data.get("require_unique_serial", True)
        if not isinstance(uniq_ser, bool):
            raise BaselineValidationError("invalid_baseline", "require_unique_serial must be a boolean")

        raw_ver = data.get("version", 1)
        if isinstance(raw_ver, bool) or not isinstance(raw_ver, int) or raw_ver < 1:
            raise BaselineValidationError("invalid_baseline", "version must be a positive integer")
        raw_timeout = data.get("cleanup_timeout_seconds", 0)
        if isinstance(raw_timeout, bool) or not isinstance(raw_timeout, int):
            raise BaselineValidationError("invalid_timeout", "cleanup_timeout_seconds must be an integer")
        raw_max_flash = data.get("max_flash_size_bytes")
        if raw_max_flash is not None and (isinstance(raw_max_flash, bool) or not isinstance(raw_max_flash, int)):
            raise BaselineValidationError("invalid_flash_size", "max_flash_size_bytes must be a positive integer or null")

        raw_erase = data.get("permitted_erase_ranges") or []
        raw_prot = data.get("protected_flash_regions") or []
        if not isinstance(raw_erase, list) or not isinstance(raw_prot, list):
            raise BaselineValidationError("invalid_flash_range", "Erase/protected regions must be lists")

        raw_jedec = data.get("expected_jedec_id")
        jedec: Optional[Tuple[str, ...]] = None
        if raw_jedec is not None:
            if not isinstance(raw_jedec, list) or not raw_jedec:
                raise BaselineValidationError("invalid_jedec_id", "expected_jedec_id must be a non-empty list or null")
            jedec = tuple(str(b).strip().lower() for b in raw_jedec)

        raw_cfg = data.get("configuration_profile")
        cfg_prof = str(raw_cfg).strip().lower() if raw_cfg is not None and str(raw_cfg).strip() else None
        raw_art = data.get("golden_artifact_path")
        art_path = str(raw_art).strip() if raw_art is not None and str(raw_art).strip() else None
        raw_sha = data.get("golden_artifact_sha256")
        art_sha = _validate_sha256_or_none(str(raw_sha) if raw_sha is not None else None, "golden_artifact_sha256")
        raw_val = data.get("bitstream_validator")
        b_validator = str(raw_val).strip() if raw_val is not None and str(raw_val).strip() else None
        raw_part = data.get("expected_fpga_part")
        exp_part = str(raw_part).strip() if raw_part is not None and str(raw_part).strip() else None
        raw_idcode = data.get("expected_jtag_idcode")
        exp_idcode = str(raw_idcode).strip() if raw_idcode is not None and str(raw_idcode).strip() else None

        spec = cls(
            baseline_id=str(data.get("baseline_id") or "").strip(),
            version=raw_ver,
            board_family=str(data.get("board_family") or "").strip().lower(),
            configuration_profile=cfg_prof,
            programming_method=str(data.get("programming_method") or "").strip(),
            cleanup_strategy=strategy,
            baseline_type=btype,
            auto_cleanup_supported=auto_sup,
            physical_validation_status=vstatus,
            golden_artifact_path=art_path,
            golden_artifact_sha256=art_sha,
            crc_validation_required=crc_req,
            bitstream_validator=b_validator,
            expected_fpga_part=exp_part,
            expected_jtag_idcode=exp_idcode,
            max_flash_size_bytes=raw_max_flash,
            permitted_erase_ranges=tuple(
                FlashRange.from_dict(r, f"permitted_erase_ranges[{i}]") for i, r in enumerate(raw_erase)
            ),
            protected_flash_regions=tuple(
                FlashRange.from_dict(r, f"protected_flash_regions[{i}]") for i, r in enumerate(raw_prot)
            ),
            expected_jedec_id=jedec,
            require_unique_serial=uniq_ser,
            verification_method=str(data.get("verification_method") or "").strip(),
            required_reset_procedure=str(data.get("required_reset_procedure") or "").strip(),
            cleanup_timeout_seconds=raw_timeout,
            recovery_procedure=str(data.get("recovery_procedure") or "").strip(),
            validated_at=str(data["validated_at"]).strip() if data.get("validated_at") else None,
            validation_ref=str(data["validation_ref"]).strip() if data.get("validation_ref") else None,
        )
        validate_baseline_spec(spec)
        return spec


def _validate_relative_artifact_path(rel_path: str) -> None:
    p = Path(rel_path)
    if not rel_path or p.is_absolute() or ".." in p.parts or "\x00" in rel_path or "\\" in rel_path:
        raise BaselineValidationError(
            "invalid_artifact_path",
            f"golden_artifact_path must be a safe relative path without traversal (got {rel_path!r})",
        )


def validate_baseline_spec(spec: GoldenBaselineSpec) -> None:
    """Validate structural, safety, and fail-closed invariants on ``spec``."""
    if not SAFE_BASELINE_ID_RE.match(spec.baseline_id or ""):
        raise BaselineValidationError("invalid_baseline_id", f"Invalid baseline_id: {spec.baseline_id!r}")
    if not spec.board_family or not SAFE_BASELINE_ID_RE.match(spec.board_family):
        raise BaselineValidationError("invalid_board_family", f"Invalid board_family: {spec.board_family!r}")
    if spec.configuration_profile is not None and not SAFE_BASELINE_ID_RE.match(spec.configuration_profile):
        raise BaselineValidationError(
            "invalid_configuration_profile",
            f"Invalid configuration_profile: {spec.configuration_profile!r}",
        )
    if not spec.programming_method:
        raise BaselineValidationError("invalid_baseline", f"Baseline '{spec.baseline_id}' missing programming_method")
    if not spec.verification_method:
        raise BaselineValidationError("invalid_baseline", f"Baseline '{spec.baseline_id}' missing verification_method")

    if isinstance(spec.cleanup_timeout_seconds, bool) or not (0 <= spec.cleanup_timeout_seconds <= 600):
        raise BaselineValidationError(
            "invalid_timeout",
            f"cleanup_timeout_seconds must be between 0 and 600 (got {spec.cleanup_timeout_seconds!r})",
        )
    if spec.cleanup_strategy == CleanupStrategy.MANUAL_MAINTENANCE:
        if spec.auto_cleanup_supported:
            raise BaselineValidationError(
                "invalid_auto_cleanup",
                f"Baseline '{spec.baseline_id}' uses manual_maintenance and cannot enable auto_cleanup_supported",
            )
    else:
        if spec.cleanup_timeout_seconds <= 0:
            raise BaselineValidationError(
                "invalid_timeout",
                f"Baseline '{spec.baseline_id}' requires positive cleanup_timeout_seconds",
            )

    if spec.auto_cleanup_supported and spec.physical_validation_status != PhysicalValidationStatus.PASSED:
        raise BaselineValidationError(
            "unvalidated_auto_cleanup",
            f"Baseline '{spec.baseline_id}' cannot set auto_cleanup_supported=True before physical_validation_status='passed'",
        )

    if spec.max_flash_size_bytes is not None:
        if isinstance(spec.max_flash_size_bytes, bool) or not isinstance(spec.max_flash_size_bytes, int) or spec.max_flash_size_bytes <= 0:
            raise BaselineValidationError(
                "invalid_flash_size",
                f"Baseline '{spec.baseline_id}' max_flash_size_bytes must be a positive integer",
            )

    for i, rng in enumerate(spec.permitted_erase_ranges):
        rng.validate(f"permitted_erase_ranges[{i}]")
        if spec.max_flash_size_bytes is not None and rng.end_exclusive > spec.max_flash_size_bytes:
            raise BaselineValidationError(
                "flash_range_exceeds_capacity",
                f"Baseline '{spec.baseline_id}' permitted_erase_ranges[{i}] end 0x{rng.end_exclusive:06x} "
                f"exceeds max_flash_size_bytes 0x{spec.max_flash_size_bytes:06x}",
            )
    for i, rng in enumerate(spec.protected_flash_regions):
        rng.validate(f"protected_flash_regions[{i}]")
        if spec.max_flash_size_bytes is not None and rng.end_exclusive > spec.max_flash_size_bytes:
            raise BaselineValidationError(
                "flash_range_exceeds_capacity",
                f"Baseline '{spec.baseline_id}' protected_flash_regions[{i}] end 0x{rng.end_exclusive:06x} "
                f"exceeds max_flash_size_bytes 0x{spec.max_flash_size_bytes:06x}",
            )
    for e_rng in spec.permitted_erase_ranges:
        for p_rng in spec.protected_flash_regions:
            if e_rng.overlaps(p_rng):
                raise BaselineValidationError(
                    "erase_overlaps_protected",
                    f"Baseline '{spec.baseline_id}' permitted erase range 0x{e_rng.start:06x}..0x{e_rng.end_exclusive:06x} "
                    f"overlaps protected region 0x{p_rng.start:06x}..0x{p_rng.end_exclusive:06x}",
                )

    if spec.expected_jedec_id is not None:
        if not spec.expected_jedec_id or any(not JEDEC_BYTE_RE.match(b.lower()) for b in spec.expected_jedec_id):
            raise BaselineValidationError(
                "invalid_jedec_id",
                f"Baseline '{spec.baseline_id}' has invalid expected_jedec_id bytes: {spec.expected_jedec_id!r}",
            )

    _validate_sha256_or_none(spec.golden_artifact_sha256, "golden_artifact_sha256")
    if spec.golden_artifact_path is not None:
        _validate_relative_artifact_path(spec.golden_artifact_path)

    if spec.cleanup_strategy == CleanupStrategy.FLASH_ERASE_RANGE:
        if spec.baseline_type != BaselineType.ERASED_USER_SECTORS:
            raise BaselineValidationError(
                "invalid_baseline_type",
                f"Baseline '{spec.baseline_id}' with flash_erase_range must use baseline_type='erased_user_sectors'",
            )
        if not spec.permitted_erase_ranges:
            raise BaselineValidationError(
                "missing_erase_range",
                f"Baseline '{spec.baseline_id}' with flash_erase_range requires at least one permitted_erase_range",
            )
        if not spec.expected_jedec_id:
            raise BaselineValidationError(
                "missing_jedec_id",
                f"Baseline '{spec.baseline_id}' with flash_erase_range requires expected_jedec_id",
            )
        # M24 hard guard for MDP-01 U37 M25P80: exactly 131,072 bytes (sectors 0 and 1, 64 KiB each).
        if spec.configuration_profile == "mdp_spi_flash":
            if len(spec.permitted_erase_ranges) != 1:
                raise BaselineValidationError(
                    "invalid_mdp01_erase_range",
                    "MDP-01 baseline must define exactly one permitted erase range (0x000000..0x020000)",
                )
            r0 = spec.permitted_erase_ranges[0]
            if (
                r0.start != MDP01_USER_ERASE_START
                or r0.end_exclusive != MDP01_USER_ERASE_END_EXCL
                or r0.size_bytes != MDP01_USER_ERASE_BYTES
                or r0.sector_size_kb != MDP01_SECTOR_SIZE_KB
            ):
                raise BaselineValidationError(
                    "invalid_mdp01_erase_range",
                    f"MDP-01 erase range must be exactly 0x000000..0x020000 (131072 B, 64 KiB sectors), got "
                    f"0x{r0.start:06x}..0x{r0.end_exclusive:06x} ({r0.size_bytes} B, sector={r0.sector_size_kb} KiB)",
                )
            if not any(
                pr.start == MDP01_USER_ERASE_END_EXCL
                and pr.end_exclusive == 0x100000
                and pr.expected_sha256 == MDP01_PROTECTED_REGION_SHA256
                for pr in spec.protected_flash_regions
            ):
                raise BaselineValidationError(
                    "missing_mdp01_protected_region",
                    "MDP-01 baseline must protect 0x020000..0x100000 with verified baseline SHA-256",
                )

    elif spec.cleanup_strategy == CleanupStrategy.LOAD_GOLDEN_IDLE_CRAM:
        if spec.baseline_type != BaselineType.GOLDEN_IDLE_BITSTREAM:
            raise BaselineValidationError(
                "invalid_baseline_type",
                f"Baseline '{spec.baseline_id}' with load_golden_idle_cram must use baseline_type='golden_idle_bitstream'",
            )
        if not spec.golden_artifact_path:
            raise BaselineValidationError(
                "missing_artifact_path",
                f"Baseline '{spec.baseline_id}' requires golden_artifact_path",
            )
        if not spec.bitstream_validator:
            raise BaselineValidationError(
                "missing_bitstream_validator",
                f"Baseline '{spec.baseline_id}' with load_golden_idle_cram requires bitstream_validator",
            )
        if spec.auto_cleanup_supported and spec.bitstream_validator not in BITSTREAM_VALIDATORS:
            raise BaselineValidationError(
                "unsupported_bitstream_validator",
                f"Baseline '{spec.baseline_id}' cannot enable auto_cleanup_supported with unsupported validator '{spec.bitstream_validator}'",
            )
        if spec.auto_cleanup_supported and not spec.golden_artifact_sha256:
            raise BaselineValidationError(
                "missing_artifact_sha256",
                f"Baseline '{spec.baseline_id}' cannot enable auto_cleanup_supported without golden_artifact_sha256",
            )


def verify_baseline_artifact(spec: GoldenBaselineSpec, baselines_root: Path) -> Dict[str, object]:
    """Read-only verification of a golden baseline artifact file under ``baselines_root``."""
    validate_baseline_spec(spec)
    if not spec.golden_artifact_path:
        raise BaselineValidationError(
            "missing_artifact_path",
            f"Baseline '{spec.baseline_id}' does not define golden_artifact_path",
        )
    if not spec.golden_artifact_sha256:
        raise BaselineValidationError(
            "missing_artifact_sha256",
            f"Baseline '{spec.baseline_id}' does not define golden_artifact_sha256",
        )
    root = baselines_root.resolve()
    rel = Path(spec.golden_artifact_path)
    # Reject symlinks in EVERY path component between baselines_root and the leaf artifact.
    cur = root
    for part in rel.parts:
        cur = cur / part
        if cur.is_symlink():
            raise BaselineValidationError(
                "invalid_artifact_path",
                f"Golden baseline artifact path must not traverse symlink '{part}'",
            )
    resolved = cur.resolve()
    try:
        resolved.relative_to(root)
    except ValueError as exc:
        raise BaselineValidationError("invalid_artifact_path", "Golden baseline artifact escapes baselines_root") from exc
    if not resolved.is_file():
        raise BaselineValidationError("artifact_not_found", f"Golden baseline artifact not found: {spec.golden_artifact_path}")

    actual_sha = compute_sha256_file(resolved)
    if not hmac.compare_digest(actual_sha.lower(), spec.golden_artifact_sha256.lower()):
        raise BaselineValidationError(
            "artifact_sha256_mismatch",
            f"Golden baseline SHA-256 mismatch for '{spec.baseline_id}' "
            f"(expected {spec.golden_artifact_sha256.lower()}, got {actual_sha.lower()})",
        )

    crc_val: Optional[int] = None
    bitstream_fmt: Optional[str] = None
    target_part: Optional[str] = None
    if spec.bitstream_validator is not None:
        if spec.bitstream_validator not in BITSTREAM_VALIDATORS:
            raise BaselineValidationError(
                "unsupported_bitstream_validator",
                f"No baseline bitstream validator implemented for '{spec.bitstream_validator}'",
            )
        try:
            if spec.bitstream_validator == "lattice_ice40up5k_bin":
                meta = validate_ice40_bitstream_file(
                    resolved, (root,),
                    expected_fpga_part=spec.expected_fpga_part,
                    expected_sha256=spec.golden_artifact_sha256,
                )
            elif spec.bitstream_validator == "lattice_ecp5_bit":
                meta = validate_ecp5_bitstream_file(
                    resolved, (root,),
                    expected_fpga_part=spec.expected_fpga_part,
                    expected_jtag_idcode=spec.expected_jtag_idcode,
                    expected_sha256=spec.golden_artifact_sha256,
                )
            elif spec.bitstream_validator == "forgefpga_slg47910_bin":
                meta = validate_forgefpga_bitstream_file(
                    resolved, (root,),
                    expected_fpga_part=spec.expected_fpga_part,
                    expected_sha256=spec.golden_artifact_sha256,
                )
            else:
                meta = validate_bitstream_file(
                    resolved, (root,),
                    expected_fpga_part=spec.expected_fpga_part,
                    expected_sha256=spec.golden_artifact_sha256,
                )
        except BitstreamValidationError as exc:
            raise BaselineValidationError(exc.code, f"Golden baseline format/part invalid: {exc.message}") from exc
        bitstream_fmt = meta.bitstream_format
        target_part = meta.target_part

    if spec.crc_validation_required:
        try:
            hdr = parse_ice40_bin_header(resolved.read_bytes())
        except BitstreamValidationError as exc:
            raise BaselineValidationError(exc.code, f"Golden baseline CRC/header invalid: {exc.message}") from exc
        raw_crc = hdr.get("crc16_ccitt")
        if isinstance(raw_crc, int):
            crc_val = raw_crc

    return {
        "baseline_id": spec.baseline_id,
        "path": str(resolved),
        "sha256": actual_sha.lower(),
        "size_bytes": resolved.stat().st_size,
        "bitstream_format": bitstream_fmt,
        "target_part": target_part,
        "crc16_ccitt": f"0x{crc_val:04x}" if crc_val is not None else None,
        "verified": True,
    }


DEFAULT_BASELINE_REGISTRY: Tuple[GoldenBaselineSpec, ...] = (
    GoldenBaselineSpec(
        baseline_id="mdp_spi_flash_u37_erase_s0_s1",
        version=1,
        board_family="lattice_ice40up5k_mdp",
        configuration_profile="mdp_spi_flash",
        programming_method="iceprog_spi_flash_64k",
        cleanup_strategy=CleanupStrategy.FLASH_ERASE_RANGE,
        baseline_type=BaselineType.ERASED_USER_SECTORS,
        auto_cleanup_supported=False,
        physical_validation_status=PhysicalValidationStatus.PENDING,
        max_flash_size_bytes=0x100000,
        permitted_erase_ranges=(
            FlashRange(
                start=MDP01_USER_ERASE_START,
                end_exclusive=MDP01_USER_ERASE_END_EXCL,
                sector_size_kb=MDP01_SECTOR_SIZE_KB,
                label="user_sectors_0_1",
            ),
        ),
        protected_flash_regions=(
            FlashRange(
                start=MDP01_USER_ERASE_END_EXCL,
                end_exclusive=0x100000,
                label="original_region1_and_tail",
                expected_sha256=MDP01_PROTECTED_REGION_SHA256,
            ),
        ),
        expected_jedec_id=("0x20", "0x20", "0x14"),
        require_unique_serial=True,
        verification_method="jedec_plus_full_1m_readback_ff_and_protected_sha256",
        required_reset_procedure="SW2 OFF 2s -> ON if cold-boot check desired (iceprog sends 0xB9 DPD on exit)",
        cleanup_timeout_seconds=120,
        recovery_procedure="Admin restore from verified per-job pre_write_1m.bin or archival orig_read1.bin",
    ),
    GoldenBaselineSpec(
        baseline_id="mdp_u3_rgb_led_idle",
        version=1,
        board_family="lattice_ice40up5k_mdp",
        configuration_profile="mdp_u3_rgb_led",
        programming_method="iceprog_cram_s",
        cleanup_strategy=CleanupStrategy.LOAD_GOLDEN_IDLE_CRAM,
        baseline_type=BaselineType.GOLDEN_IDLE_BITSTREAM,
        auto_cleanup_supported=False,
        physical_validation_status=PhysicalValidationStatus.PENDING,
        golden_artifact_path="ice40_mdp/u3_idle_v1.bin",
        golden_artifact_sha256=None,
        crc_validation_required=True,
        bitstream_validator="lattice_ice40up5k_bin",
        expected_fpga_part="iCE40UP5K-UWG30",
        require_unique_serial=True,
        verification_method="iceprog_cram_s_exit_zero_and_serial_present",
        required_reset_procedure="none_volatile_cram",
        cleanup_timeout_seconds=45,
        recovery_procedure="Admin re-run cleanup or move slot to maintenance",
    ),
    GoldenBaselineSpec(
        baseline_id="mdp_u1_display_idle",
        version=1,
        board_family="lattice_ice40up5k_mdp",
        configuration_profile="mdp_u1_display",
        programming_method="iceprog_cram_s",
        cleanup_strategy=CleanupStrategy.LOAD_GOLDEN_IDLE_CRAM,
        baseline_type=BaselineType.GOLDEN_IDLE_BITSTREAM,
        auto_cleanup_supported=False,
        physical_validation_status=PhysicalValidationStatus.PENDING,
        golden_artifact_path="ice40_mdp/u1_idle_v1.bin",
        golden_artifact_sha256=None,
        crc_validation_required=True,
        bitstream_validator="lattice_ice40up5k_bin",
        expected_fpga_part="iCE40UP5K-UWG30",
        require_unique_serial=True,
        verification_method="iceprog_cram_s_exit_zero_and_serial_present",
        required_reset_procedure="none_volatile_cram_audit_lh154q01_lp11_vs_hiz",
        cleanup_timeout_seconds=45,
        recovery_procedure="Admin re-run cleanup or move slot to maintenance",
    ),
    GoldenBaselineSpec(
        baseline_id="pynq_z2_idle",
        version=1,
        board_family="pynq_z2",
        configuration_profile=None,
        programming_method="openfpgaloader_jtag_sram",
        cleanup_strategy=CleanupStrategy.LOAD_GOLDEN_IDLE_CRAM,
        baseline_type=BaselineType.GOLDEN_IDLE_BITSTREAM,
        auto_cleanup_supported=False,
        physical_validation_status=PhysicalValidationStatus.PENDING,
        golden_artifact_path="pynq_z2/pynq_z2_idle_v1.bit",
        golden_artifact_sha256=None,
        crc_validation_required=False,
        bitstream_validator="xilinx_7series_bit",
        expected_fpga_part="xc7z020clg400-1",
        require_unique_serial=False,
        verification_method="openfpgaloader_exit_zero_and_jtag_detect_0x03727093",
        required_reset_procedure="none_preserve_ps_linux",
        cleanup_timeout_seconds=60,
        recovery_procedure="Admin re-run cleanup or move board to maintenance (do not power-cycle PS/Linux)",
    ),
    GoldenBaselineSpec(
        baseline_id="lattice_ecp5_versa_idle",
        version=1,
        board_family="lattice_ecp5_versa_01",
        configuration_profile=None,
        programming_method="openfpgaloader_jtag_sram",
        cleanup_strategy=CleanupStrategy.LOAD_GOLDEN_IDLE_CRAM,
        baseline_type=BaselineType.GOLDEN_IDLE_BITSTREAM,
        auto_cleanup_supported=False,
        physical_validation_status=PhysicalValidationStatus.PENDING,
        golden_artifact_path="ecp5_versa/ecp5_versa_idle_v1.bit",
        golden_artifact_sha256=None,
        crc_validation_required=False,
        bitstream_validator="lattice_ecp5_bit",
        expected_fpga_part="LFE5UM5G-45F",
        expected_jtag_idcode="0x81112043",
        require_unique_serial=True,
        verification_method="openfpgaloader_exit_zero_and_jtag_detect_0x81112043",
        required_reset_procedure="none_avoid_refresh_to_prevent_spi_flash_reload",
        cleanup_timeout_seconds=60,
        recovery_procedure="Admin re-run cleanup or move board to maintenance",
    ),
    GoldenBaselineSpec(
        baseline_id="vicharak_shrike_lite_manual",
        version=1,
        board_family="vicharak_shrike_lite_01",
        configuration_profile=None,
        programming_method="shrike_mpremote_sram",
        cleanup_strategy=CleanupStrategy.MANUAL_MAINTENANCE,
        baseline_type=BaselineType.NONE,
        auto_cleanup_supported=False,
        physical_validation_status=PhysicalValidationStatus.PENDING,
        require_unique_serial=False,
        verification_method="manual_admin_attestation_pending_phase6_audit",
        required_reset_procedure="manual_only_do_not_modify_otp_nvm",
        cleanup_timeout_seconds=0,
        recovery_procedure="Board stays in maintenance until Phase 6 read-only audit and admin review",
    ),
    GoldenBaselineSpec(
        baseline_id="intel_de10_standard_manual",
        version=1,
        board_family="intel_de10_standard",
        configuration_profile=None,
        programming_method="quartus_pgm_unimplemented",
        cleanup_strategy=CleanupStrategy.MANUAL_MAINTENANCE,
        baseline_type=BaselineType.NONE,
        auto_cleanup_supported=False,
        physical_validation_status=PhysicalValidationStatus.PENDING,
        bitstream_validator="intel_sof_unimplemented",
        expected_fpga_part="5CSXFC6D6F31C6",
        require_unique_serial=True,
        verification_method="manual_admin_attestation",
        required_reset_procedure="manual_only_do_not_power_cycle_hps",
        cleanup_timeout_seconds=0,
        recovery_procedure="Board stays in maintenance until DE10 integration and HPS-safe cleanup complete",
    ),
)


def _index_registry(specs: Sequence[GoldenBaselineSpec]) -> Dict[str, GoldenBaselineSpec]:
    indexed: Dict[str, GoldenBaselineSpec] = {}
    seen_targets: Dict[Tuple[str, Optional[str]], str] = {}
    for spec in specs:
        validate_baseline_spec(spec)
        if spec.baseline_id in indexed:
            raise BaselineValidationError(
                "duplicate_baseline_id",
                f"Duplicate baseline_id '{spec.baseline_id}' in registry",
            )
        if spec.registry_key in seen_targets:
            raise BaselineValidationError(
                "duplicate_baseline_target",
                f"Duplicate baseline target {spec.registry_key!r} ({seen_targets[spec.registry_key]} vs {spec.baseline_id})",
            )
        indexed[spec.baseline_id] = spec
        seen_targets[spec.registry_key] = spec.baseline_id
    return indexed


def load_baseline_registry(path: Optional[Path] = None) -> Dict[str, GoldenBaselineSpec]:
    """Load and validate the default baseline registry or a JSON registry file."""
    if path is None:
        return _index_registry(DEFAULT_BASELINE_REGISTRY)
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise BaselineValidationError("invalid_registry_file", f"Failed to load baseline registry '{path}': {exc}") from exc
    if not isinstance(raw, Mapping):
        raise BaselineValidationError("invalid_registry_file", "Baseline registry root must be a JSON object")
    if raw.get("schema_version") != BASELINE_SCHEMA_VERSION:
        raise BaselineValidationError(
            "unsupported_schema_version",
            f"Unsupported baseline registry schema_version: {raw.get('schema_version')!r}",
        )
    entries = raw.get("baselines")
    if not isinstance(entries, list) or not entries:
        raise BaselineValidationError("invalid_registry_file", "Baseline registry 'baselines' must be a non-empty list")
    specs = [GoldenBaselineSpec.from_dict(item) for item in entries]
    return _index_registry(specs)


def get_baseline_for_board(
    board_family: str,
    configuration_profile: Optional[str] = None,
    *,
    registry: Optional[Mapping[str, GoldenBaselineSpec]] = None,
) -> GoldenBaselineSpec:
    """Lookup the exact baseline spec for ``(board_family, configuration_profile)`` (fail-closed)."""
    fam = (board_family or "").strip().lower()
    prof = configuration_profile.strip().lower() if configuration_profile and configuration_profile.strip() else None
    reg = registry if registry is not None else load_baseline_registry()
    for spec in reg.values():
        if spec.registry_key == (fam, prof):
            return spec
    raise BaselineValidationError(
        "baseline_not_found",
        f"No cleanup baseline registered for board_family={fam!r}, configuration_profile={prof!r}",
    )


def list_baselines(registry: Optional[Mapping[str, GoldenBaselineSpec]] = None) -> list[Dict[str, object]]:
    """Return sorted serializable baseline dicts."""
    reg = registry if registry is not None else load_baseline_registry()
    return [reg[k].to_dict() for k in sorted(reg.keys())]
