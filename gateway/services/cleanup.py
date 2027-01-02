"""Universal board release-cleanup interfaces and dispatcher (M24 Phase 1).

Phase 1 provides strictly non-executing contracts, identity/capability gates,
fail-closed dirty-state skip logic, result/verification structures, and stub
adapters. No physical Flash erases, CRAM loads, resets, or subprocess calls
are performed in this module.
"""

from __future__ import annotations

import time
import uuid
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Callable, Dict, Mapping, Optional, Sequence, Tuple

from common.baselines import (
    BaselineValidationError,
    CleanupStrategy,
    GoldenBaselineSpec,
    validate_baseline_spec,
)


class CleanupStatus(str, Enum):
    """Canonical lifecycle outcomes for a cleanup job."""

    PENDING = "pending"
    CLEANING = "cleaning"
    VERIFYING_CLEAN = "verifying_clean"
    CLEANED = "cleaned"
    FAILED = "failed"
    NOT_SUPPORTED = "not_supported"
    QUARANTINED = "quarantined"


class CleanupTrigger(str, Enum):
    """Authorized triggers that can initiate board cleanup."""

    USER_RELEASE = "user_release"
    RESERVATION_EXPIRY = "reservation_expiry"
    SESSION_DISCONNECT = "session_disconnect"
    PROGRAMMING_FAILURE = "programming_failure"
    JOB_TIMEOUT = "job_timeout"
    ADMIN_MANUAL = "admin_manual"
    STARTUP_RECOVERY = "startup_recovery"


@dataclass(frozen=True)
class CleanupRequest:
    """Structured request passed to :class:`CleanupDispatcher`."""

    board_id: str
    baseline_id: str
    trigger: CleanupTrigger
    job_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    requested_by: str = "system"
    ftdi_serial: Optional[str] = None
    usb_path: Optional[str] = None
    busdev_num: Optional[str] = None
    timeout_seconds: Optional[int] = None
    metadata: Dict[str, object] = field(default_factory=dict)


@dataclass(frozen=True)
class CleanupVerification:
    """Structured verification evidence produced during ``VERIFYING_CLEAN``."""

    verified: bool
    method: str
    checks: Dict[str, bool] = field(default_factory=dict)
    jedec_id: Optional[str] = None
    erased_sectors: Tuple[str, ...] = ()
    protected_region_sha256: Optional[str] = None
    readback_sha256: Optional[str] = None
    artifact_sha256: Optional[str] = None
    detail: str = ""

    def to_dict(self) -> Dict[str, object]:
        return {
            "verified": self.verified,
            "method": self.method,
            "checks": dict(self.checks),
            "jedec_id": self.jedec_id,
            "erased_sectors": list(self.erased_sectors),
            "protected_region_sha256": self.protected_region_sha256,
            "readback_sha256": self.readback_sha256,
            "artifact_sha256": self.artifact_sha256,
            "detail": self.detail,
        }


@dataclass(frozen=True)
class CleanupResult:
    """Terminal result emitted by a cleanup adapter and enforced by the dispatcher."""

    job_id: str
    board_id: str
    baseline_id: str
    cleanup_strategy: str
    status: CleanupStatus
    dirty_flag_cleared: bool
    quarantine_required: bool
    adapter: str
    verification: Optional[CleanupVerification] = None
    board_identity: Dict[str, Optional[str]] = field(default_factory=dict)
    error_code: Optional[str] = None
    error_message: Optional[str] = None
    started_at: str = ""
    finished_at: str = ""
    duration_ms: float = 0.0

    def to_dict(self) -> Dict[str, object]:
        return {
            "job_id": self.job_id,
            "board_id": self.board_id,
            "baseline_id": self.baseline_id,
            "cleanup_strategy": self.cleanup_strategy,
            "status": self.status.value,
            "dirty_flag_cleared": self.dirty_flag_cleared,
            "quarantine_required": self.quarantine_required,
            "adapter": self.adapter,
            "verification": self.verification.to_dict() if self.verification else None,
            "board_identity": dict(self.board_identity),
            "error": (
                {"code": self.error_code or "cleanup_error", "message": self.error_message or "Cleanup failed"}
                if (self.error_code or self.error_message)
                else None
            ),
            "started_at": self.started_at,
            "finished_at": self.finished_at,
            "duration_ms": self.duration_ms,
        }


def can_skip_cleanup(
    *,
    dirty_flag: bool,
    last_cleaned_at: Optional[str],
    last_cleanup_job_id: Optional[str],
    identity_unchanged: bool,
    mutating_activity_since_clean: bool,
) -> bool:
    """Fail-closed rule governing whether redundant hardware cleanup may be skipped."""
    return bool(
        (not dirty_flag)
        and bool((last_cleaned_at or "").strip())
        and bool((last_cleanup_job_id or "").strip())
        and identity_unchanged
        and (not mutating_activity_since_clean)
    )


class BaseCleanupAdapter(ABC):
    """Abstract interface implemented by every board-family cleanup adapter."""

    strategy: CleanupStrategy
    adapter_name: str

    def supports(self, spec: GoldenBaselineSpec) -> bool:
        return spec.cleanup_strategy == self.strategy

    @abstractmethod
    def cleanup(
        self,
        request: CleanupRequest,
        spec: GoldenBaselineSpec,
        *,
        resolved_device: Mapping[str, object],
        baselines_root: Optional[Path] = None,
    ) -> CleanupResult:
        """Execute board-specific cleanup and verification (no-op stub in Phase 1)."""


def _stub_not_implemented_result(
    adapter_name: str,
    request: CleanupRequest,
    spec: GoldenBaselineSpec,
    *,
    status: CleanupStatus,
    error_code: str,
    error_message: str,
    resolved_device: Mapping[str, object],
) -> CleanupResult:
    now = datetime.now(timezone.utc).isoformat()
    return CleanupResult(
        job_id=request.job_id,
        board_id=request.board_id,
        baseline_id=spec.baseline_id,
        cleanup_strategy=spec.cleanup_strategy.value,
        status=status,
        dirty_flag_cleared=False,
        quarantine_required=True,
        adapter=adapter_name,
        verification=None,
        board_identity={
            "ftdi_serial": str(resolved_device.get("ftdi_serial") or request.ftdi_serial or "") or None,
            "usb_path": str(resolved_device.get("usb_path") or request.usb_path or "") or None,
            "busdev_num": str(resolved_device.get("busdev_num") or request.busdev_num or "") or None,
        },
        error_code=error_code,
        error_message=error_message,
        started_at=now,
        finished_at=now,
        duration_ms=0.0,
    )


class ManualMaintenanceCleanupAdapter(BaseCleanupAdapter):
    """Adapter for boards that require manual administrator maintenance."""

    strategy = CleanupStrategy.MANUAL_MAINTENANCE
    adapter_name = "manual_maintenance"

    def cleanup(
        self,
        request: CleanupRequest,
        spec: GoldenBaselineSpec,
        *,
        resolved_device: Mapping[str, object],
        baselines_root: Optional[Path] = None,
    ) -> CleanupResult:
        return _stub_not_implemented_result(
            self.adapter_name,
            request,
            spec,
            status=CleanupStatus.NOT_SUPPORTED,
            error_code="manual_maintenance_required",
            error_message=f"Baseline '{spec.baseline_id}' requires manual administrator maintenance",
            resolved_device=resolved_device,
        )


class SpiFlashRangeCleanupAdapter(BaseCleanupAdapter):
    """Phase 1 interface stub for bounded SPI Flash erase cleanup (implemented in Phase 3)."""

    strategy = CleanupStrategy.FLASH_ERASE_RANGE
    adapter_name = "spi_flash_range_stub"

    def cleanup(
        self,
        request: CleanupRequest,
        spec: GoldenBaselineSpec,
        *,
        resolved_device: Mapping[str, object],
        baselines_root: Optional[Path] = None,
    ) -> CleanupResult:
        return _stub_not_implemented_result(
            self.adapter_name,
            request,
            spec,
            status=CleanupStatus.NOT_SUPPORTED,
            error_code="cleanup_adapter_not_implemented",
            error_message=(
                f"SPI Flash range cleanup adapter for '{spec.baseline_id}' is not implemented yet "
                "(scheduled for M24 Phase 3)"
            ),
            resolved_device=resolved_device,
        )


class CramIdleCleanupAdapter(BaseCleanupAdapter):
    """Phase 1 interface stub for volatile CRAM idle bitstream cleanup (Phases 4-5)."""

    strategy = CleanupStrategy.LOAD_GOLDEN_IDLE_CRAM
    adapter_name = "cram_idle_stub"

    def cleanup(
        self,
        request: CleanupRequest,
        spec: GoldenBaselineSpec,
        *,
        resolved_device: Mapping[str, object],
        baselines_root: Optional[Path] = None,
    ) -> CleanupResult:
        return _stub_not_implemented_result(
            self.adapter_name,
            request,
            spec,
            status=CleanupStatus.NOT_SUPPORTED,
            error_code="cleanup_adapter_not_implemented",
            error_message=(
                f"CRAM idle cleanup adapter for '{spec.baseline_id}' is not implemented yet "
                "(scheduled for M24 Phases 4-5)"
            ),
            resolved_device=resolved_device,
        )


class McuFsPlusIdleCleanupAdapter(BaseCleanupAdapter):
    """Phase 1 interface stub for MCU filesystem + idle FPGA cleanup (Phase 6)."""

    strategy = CleanupStrategy.MCU_FS_DELETE_PLUS_IDLE
    adapter_name = "mcu_fs_idle_stub"

    def cleanup(
        self,
        request: CleanupRequest,
        spec: GoldenBaselineSpec,
        *,
        resolved_device: Mapping[str, object],
        baselines_root: Optional[Path] = None,
    ) -> CleanupResult:
        return _stub_not_implemented_result(
            self.adapter_name,
            request,
            spec,
            status=CleanupStatus.NOT_SUPPORTED,
            error_code="cleanup_adapter_not_implemented",
            error_message=(
                f"MCU filesystem cleanup adapter for '{spec.baseline_id}' is not implemented yet "
                "(scheduled for M24 Phase 6)"
            ),
            resolved_device=resolved_device,
        )


def default_cleanup_adapters() -> Tuple[BaseCleanupAdapter, ...]:
    return (
        ManualMaintenanceCleanupAdapter(),
        SpiFlashRangeCleanupAdapter(),
        CramIdleCleanupAdapter(),
        McuFsPlusIdleCleanupAdapter(),
    )


class CleanupDispatcher:
    """Validates eligibility, board identity, and adapter dispatch for cleanup requests."""

    def __init__(self, adapters: Optional[Sequence[BaseCleanupAdapter]] = None) -> None:
        self._adapters: Dict[CleanupStrategy, BaseCleanupAdapter] = {}
        for adapter in (adapters if adapters is not None else default_cleanup_adapters()):
            if adapter.strategy in self._adapters:
                raise ValueError(f"Duplicate cleanup adapter registered for strategy '{adapter.strategy.value}'")
            self._adapters[adapter.strategy] = adapter

    def get_adapter(self, spec: GoldenBaselineSpec) -> Optional[BaseCleanupAdapter]:
        adapter = self._adapters.get(spec.cleanup_strategy)
        if adapter is None or not adapter.supports(spec):
            return None
        return adapter

    def check_cleanup_eligibility(
        self,
        request: CleanupRequest,
        spec: GoldenBaselineSpec,
        *,
        slot_configuration_profile: Optional[str] = None,
        slot_ftdi_serial: Optional[str] = None,
        allow_unvalidated_for_test: bool = False,
    ) -> Tuple[bool, Optional[str], Optional[str]]:
        try:
            validate_baseline_spec(spec)
        except BaselineValidationError as exc:
            return False, exc.code, exc.message

        if spec.baseline_id != request.baseline_id:
            return (
                False,
                "baseline_id_mismatch",
                f"Request baseline_id '{request.baseline_id}' does not match spec '{spec.baseline_id}'",
            )

        if slot_configuration_profile is not None:
            slot_prof = slot_configuration_profile.strip().lower() or None
            if slot_prof != spec.configuration_profile:
                return (
                    False,
                    "baseline_profile_mismatch",
                    f"Slot profile '{slot_prof}' does not match baseline profile '{spec.configuration_profile}'",
                )

        if spec.cleanup_strategy == CleanupStrategy.MANUAL_MAINTENANCE:
            return (
                False,
                "manual_maintenance_required",
                f"Board '{request.board_id}' baseline '{spec.baseline_id}' requires manual administrator maintenance",
            )

        if not spec.auto_cleanup_supported and not allow_unvalidated_for_test:
            return (
                False,
                "auto_cleanup_disabled",
                f"Automatic cleanup is disabled for '{spec.baseline_id}' pending physical validation",
            )

        effective_serial = (request.ftdi_serial or slot_ftdi_serial or "").strip()
        if spec.require_unique_serial and not effective_serial:
            return (
                False,
                "unique_serial_required",
                f"Baseline '{spec.baseline_id}' requires a unique FTDI serial before cleanup",
            )
        if slot_ftdi_serial and request.ftdi_serial and slot_ftdi_serial.strip().lower() != request.ftdi_serial.strip().lower():
            return (
                False,
                "usb_identity_conflict",
                f"Request ftdi_serial '{request.ftdi_serial}' conflicts with registered serial '{slot_ftdi_serial}'",
            )

        return True, None, None

    def dispatch(
        self,
        request: CleanupRequest,
        spec: GoldenBaselineSpec,
        *,
        candidate_devices: Sequence[Mapping[str, object]] = (),
        slot_configuration_profile: Optional[str] = None,
        slot_ftdi_serial: Optional[str] = None,
        baselines_root: Optional[Path] = None,
        allow_unvalidated_for_test: bool = False,
        before_mutate_callback: Optional[Callable[[Mapping[str, object]], None]] = None,
    ) -> CleanupResult:
        """Gate and dispatch one cleanup request without ever releasing an unverified board."""
        t0 = time.monotonic()
        started_at = datetime.now(timezone.utc).isoformat()

        def fail_result(
            status: CleanupStatus,
            code: str,
            msg: str,
            adapter_name: str = "dispatcher",
            resolved_device: Optional[Mapping[str, object]] = None,
        ) -> CleanupResult:
            return CleanupResult(
                job_id=request.job_id,
                board_id=request.board_id,
                baseline_id=spec.baseline_id,
                cleanup_strategy=spec.cleanup_strategy.value,
                status=status,
                dirty_flag_cleared=False,
                quarantine_required=True,
                adapter=adapter_name,
                verification=None,
                board_identity={
                    "ftdi_serial": (
                        str(resolved_device.get("ftdi_serial") or request.ftdi_serial or slot_ftdi_serial or "") or None
                        if resolved_device is not None
                        else (request.ftdi_serial or slot_ftdi_serial)
                    ),
                    "usb_path": (
                        str(resolved_device.get("usb_path") or request.usb_path or "") or None
                        if resolved_device is not None
                        else request.usb_path
                    ),
                    "busdev_num": (
                        str(resolved_device.get("busdev_num") or request.busdev_num or "") or None
                        if resolved_device is not None
                        else request.busdev_num
                    ),
                },
                error_code=code,
                error_message=msg,
                started_at=started_at,
                finished_at=datetime.now(timezone.utc).isoformat(),
                duration_ms=round((time.monotonic() - t0) * 1000.0, 2),
            )

        ok, err_code, err_msg = self.check_cleanup_eligibility(
            request,
            spec,
            slot_configuration_profile=slot_configuration_profile,
            slot_ftdi_serial=slot_ftdi_serial,
            allow_unvalidated_for_test=allow_unvalidated_for_test,
        )
        if not ok:
            st = (
                CleanupStatus.NOT_SUPPORTED
                if err_code in ("manual_maintenance_required", "auto_cleanup_disabled")
                else CleanupStatus.FAILED
            )
            return fail_result(st, err_code or "cleanup_ineligible", err_msg or "Cleanup not allowed")

        adapter = self.get_adapter(spec)
        if adapter is None:
            return fail_result(
                CleanupStatus.NOT_SUPPORTED,
                "cleanup_adapter_missing",
                f"No cleanup adapter registered for strategy '{spec.cleanup_strategy.value}'",
            )

        # Enforce explicit identity selector and exact single-device match before invoking adapter.
        req_serial = (request.ftdi_serial or slot_ftdi_serial or "").strip().lower() or None
        req_path = (request.usb_path or "").strip() or None
        req_busdev = (request.busdev_num or "").strip() or None
        if not req_serial and not req_path:
            return fail_result(
                CleanupStatus.QUARANTINED,
                "missing_usb_selector",
                f"Board '{request.board_id}' cleanup requires an explicit ftdi_serial or usb_path selector",
                adapter.adapter_name,
            )

        matched = []
        serial_hits = 0
        path_hits = 0
        for dev in candidate_devices:
            dev_ser = str(dev.get("ftdi_serial") or "").strip().lower() or None
            dev_path = str(dev.get("usb_path") or "").strip() or None
            dev_busdev = str(dev.get("busdev_num") or "").strip() or None
            s_ok = (dev_ser == req_serial) if req_serial else True
            p_ok = (dev_path == req_path) if req_path else True
            b_ok = (dev_busdev == req_busdev) if req_busdev else True
            if req_serial and s_ok:
                serial_hits += 1
            if req_path and p_ok:
                path_hits += 1
            if s_ok and p_ok and b_ok:
                matched.append(dev)
        if len(matched) == 0:
            if (req_serial and req_path and serial_hits > 0 and path_hits > 0) or (
                req_busdev and ((req_serial and serial_hits > 0) or (req_path and path_hits > 0))
            ):
                return fail_result(
                    CleanupStatus.QUARANTINED,
                    "usb_identity_conflict",
                    f"Provided USB selectors for board '{request.board_id}' do not resolve to the same physical device",
                    adapter.adapter_name,
                )
            return fail_result(
                CleanupStatus.QUARANTINED,
                "usb_mismatch",
                f"No matching physical device found for board '{request.board_id}' cleanup",
                adapter.adapter_name,
            )
        if len(matched) > 1:
            return fail_result(
                CleanupStatus.QUARANTINED,
                "ambiguous_usb_device",
                f"Found {len(matched)} matching devices for board '{request.board_id}'; refusing to clean",
                adapter.adapter_name,
            )

        if before_mutate_callback is not None:
            try:
                before_mutate_callback(matched[0])
            except Exception as exc:
                return fail_result(
                    CleanupStatus.FAILED,
                    "dirty_state_persist_failed",
                    f"Failed to persist dirty state before cleanup mutation: {type(exc).__name__}: {exc}",
                    adapter.adapter_name,
                    resolved_device=matched[0],
                )

        raw = adapter.cleanup(request, spec, resolved_device=matched[0], baselines_root=baselines_root)
        # Hard dispatcher invariant: dirty_flag may clear ONLY on CLEANED + literal verified is True.
        raw_verified = getattr(raw.verification, "verified", None) if raw.verification is not None else None
        verified_ok = raw.status == CleanupStatus.CLEANED and raw_verified is True
        if raw.status == CleanupStatus.CLEANED and not verified_ok:
            return CleanupResult(
                job_id=raw.job_id,
                board_id=raw.board_id,
                baseline_id=raw.baseline_id,
                cleanup_strategy=raw.cleanup_strategy,
                status=CleanupStatus.FAILED,
                dirty_flag_cleared=False,
                quarantine_required=True,
                adapter=raw.adapter,
                verification=raw.verification,
                board_identity=raw.board_identity,
                error_code="cleanup_unverified",
                error_message="Adapter returned cleaned without passing verification evidence",
                started_at=raw.started_at or started_at,
                finished_at=datetime.now(timezone.utc).isoformat(),
                duration_ms=round((time.monotonic() - t0) * 1000.0, 2),
            )
        return CleanupResult(
            job_id=raw.job_id,
            board_id=raw.board_id,
            baseline_id=raw.baseline_id,
            cleanup_strategy=raw.cleanup_strategy,
            status=raw.status,
            dirty_flag_cleared=verified_ok,
            quarantine_required=not verified_ok,
            adapter=raw.adapter,
            verification=raw.verification,
            board_identity=raw.board_identity,
            error_code=raw.error_code,
            error_message=raw.error_message,
            started_at=raw.started_at or started_at,
            finished_at=raw.finished_at or datetime.now(timezone.utc).isoformat(),
            duration_ms=raw.duration_ms if raw.duration_ms > 0 else round((time.monotonic() - t0) * 1000.0, 2),
        )
