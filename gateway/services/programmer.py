"""Milestone 3: Safe, locked, structured FPGA programming service.

Wraps ``openFPGALoader`` with strict security and correctness guarantees:
- Board profile allowlisting (only verified hardware profiles accepted)
- Controlled path containment (no traversal outside approved directories)
- Regular-file, extension, non-empty, and maximum size enforcement
- SHA-256 calculation and optional constant-time digest verification
- Xilinx .bit header parsing, sync-word check, and exact FPGA part match
- Hardware detection check (USB VID:PID + JTAG target model match)
- Per-board mutual exclusion (in-process threading.Lock + cross-process flock)
- Fixed approved executable and argument list with ``shell=False``
- Configurable execution timeout and full stdout/stderr capture
- Structured JSONL audit logging
- Distinct ``programmed`` status vs separate ``hardware_test_status``
"""

from __future__ import annotations

import fcntl
import inspect
import json
import os
import shutil
import signal
import subprocess
import threading
import time
import uuid
from contextlib import contextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from pathlib import Path
from typing import Callable, Dict, Iterator, List, Optional, Sequence, Tuple

from common.bitstream import (
    DEFAULT_MAX_BITSTREAM_BYTES,
    BitstreamMetadata,
    BitstreamValidationError,
    validate_bitstream_file,
)
from common.boards import BoardProfile, UnsupportedBoardError, get_board_profile
from gateway.config import GatewayConfig
from gateway.hardware.detector import (
    scan_hardware,
    validate_busdev_num,
    validate_ftdi_serial,
)
from gateway.hardware.inventory import (
    BoardInstance,
    default_board_inventory,
    load_board_inventory,
    validate_usb_path,
)

APPLICATION_NAME = "FPGA Nexus Gateway Agent"

# User/request errors that MUST NOT poison board operational_status into 'fault'.
NON_FAULT_ERROR_CODES = frozenset({
    "unsupported_board",
    "invalid_timeout",
    "invalid_usb_selector",
    "invalid_extension",
    "invalid_path",
    "path_not_allowed",
    "file_not_found",
    "is_directory",
    "not_regular_file",
    "empty_bitstream",
    "file_too_large",
    "invalid_expected_sha256",
    "sha256_mismatch",
    "invalid_bitstream_header",
    "bitstream_length_mismatch",
    "empty_payload",
    "missing_sync_word",
    "missing_target_part",
    "fpga_part_mismatch",
    "board_busy",
    "cancelled",
    "job_cancelled",
})


class JobStatus(str, Enum):
    """Canonical lifecycle statuses for programming jobs."""

    QUEUED = "queued"
    VALIDATING = "validating"
    PROGRAMMING = "programming"
    PROGRAMMED = "programmed"
    FAILED = "failed"


class HardwareTestStatus(str, Enum):
    """Hardware functional test status — strictly separate from programming success."""

    NOT_RUN = "not_run"
    REQUIRES_CONFIRMATION = "requires_user_confirmation"
    PASSED = "hardware_test_passed"
    FAILED = "hardware_test_failed"


class BoardBusyError(RuntimeError):
    """Raised when a board lock is already held by another programming operation."""


@dataclass(frozen=True)
class ProgrammingRequest:
    """Structured request accepted by :class:`FPGAProgrammer`."""

    board_id: str
    bitstream_path: str
    job_id: str = field(default_factory=lambda: str(uuid.uuid4()))
    expected_sha256: Optional[str] = None
    timeout_seconds: Optional[int] = None
    requested_by: str = "local-cli"
    busdev_num: Optional[str] = None
    ftdi_serial: Optional[str] = None
    usb_path: Optional[str] = None
    metadata: Dict[str, object] = field(default_factory=dict)


@dataclass
class CommandResult:
    returncode: int
    stdout: str
    stderr: str
    timed_out: bool = False


# Process-wide per-board locks (covers multi-threaded concurrent calls in one process).
_PROCESS_LOCKS_GUARD = threading.Lock()
_PROCESS_LOCKS: Dict[str, threading.Lock] = {}


def _get_process_lock(board_id: str) -> threading.Lock:
    with _PROCESS_LOCKS_GUARD:
        lock = _PROCESS_LOCKS.get(board_id)
        if lock is None:
            lock = threading.Lock()
            _PROCESS_LOCKS[board_id] = lock
        return lock


@contextmanager
def acquire_board_lock(board_id: str, locks_dir: Path) -> Iterator[None]:
    """Acquire non-blocking in-process + cross-process exclusive lock for ``board_id``."""
    locks_dir.mkdir(parents=True, exist_ok=True)
    proc_lock = _get_process_lock(board_id)
    if not proc_lock.acquire(blocking=False):
        raise BoardBusyError(f"Board '{board_id}' is currently locked by another programming job")

    lock_file = locks_dir / f"{board_id}.lock"
    fh = None
    flock_acquired = False
    try:
        fh = lock_file.open("a+")
        try:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            flock_acquired = True
        except BlockingIOError as exc:
            raise BoardBusyError(
                f"Board '{board_id}' is currently locked by another gateway process"
            ) from exc
        fh.seek(0)
        fh.truncate()
        fh.write(f"pid={os.getpid()} acquired={datetime.now(timezone.utc).isoformat()}\n")
        fh.flush()
        yield
    finally:
        if fh is not None:
            if flock_acquired:
                try:
                    fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
                except OSError:
                    pass
            fh.close()
        proc_lock.release()


def _terminate_process_group(proc: subprocess.Popen, grace_seconds: float = 2.0) -> Tuple[str, str]:
    """Terminate a spawned subprocess group cleanly (SIGTERM -> SIGKILL escalation)."""
    out, err = "", ""
    try:
        os.killpg(proc.pid, signal.SIGTERM)
    except ProcessLookupError:
        return out, err
    except OSError:
        try:
            proc.terminate()
        except OSError:
            pass
    try:
        raw_out, raw_err = proc.communicate(timeout=grace_seconds)
        return raw_out or "", raw_err or ""
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        except OSError:
            try:
                proc.kill()
            except OSError:
                pass
        try:
            raw_out, raw_err = proc.communicate(timeout=2.0)
            return raw_out or "", raw_err or ""
        except Exception:
            return out, err


def _default_command_runner(command: Sequence[str], timeout: int) -> CommandResult:
    """Execute an approved command vector with ``shell=False``, new session, and process-group kill on timeout."""
    proc: Optional[subprocess.Popen] = None
    try:
        proc = subprocess.Popen(
            list(command),
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            shell=False,
            start_new_session=True,
        )
        stdout, stderr = proc.communicate(timeout=timeout)
        return CommandResult(
            returncode=proc.returncode,
            stdout=(stdout or "").replace("\x00", ""),
            stderr=(stderr or "").replace("\x00", ""),
            timed_out=False,
        )
    except subprocess.TimeoutExpired:
        out, err = _terminate_process_group(proc) if proc is not None else ("", "")
        out = out.replace("\x00", "")
        err = err.replace("\x00", "")
        return CommandResult(
            returncode=-1,
            stdout=out,
            stderr=(err + "\n" if err else "") + f"Command timed out after {timeout}s (process group terminated)",
            timed_out=True,
        )
    except OSError as exc:
        return CommandResult(
            returncode=-1,
            stdout="",
            stderr=str(exc),
            timed_out=False,
        )


def build_openfpgaloader_command(
    executable: str,
    profile: BoardProfile,
    resolved_bitstream_path: str,
    *,
    busdev_num: Optional[str] = None,
    ftdi_serial: Optional[str] = None,
) -> List[str]:
    """Build the fixed, approved argument list for ``openFPGALoader``."""
    sel_busdev = validate_busdev_num(busdev_num)
    sel_serial = validate_ftdi_serial(ftdi_serial)
    cmd = [
        executable,
        "-b",
        profile.programmer_board_id,
    ]
    if sel_busdev:
        cmd.extend(["--busdev-num", sel_busdev])
    elif sel_serial:
        cmd.extend(["--ftdi-serial", sel_serial])
    cmd.append(resolved_bitstream_path)
    return cmd


class FPGAProgrammer:
    """Validates and executes safe SRAM programming requests against approved boards."""

    def __init__(
        self,
        config: Optional[GatewayConfig] = None,
        *,
        allowed_dirs: Optional[Sequence[Path]] = None,
        max_bitstream_bytes: Optional[int] = None,
        default_timeout_seconds: Optional[int] = None,
        locks_dir: Optional[Path] = None,
        audit_log_path: Optional[Path] = None,
        hardware_scanner: Callable[[], Dict[str, object]] = scan_hardware,
        command_runner: Callable[[Sequence[str], int], CommandResult] = _default_command_runner,
        executable_finder: Callable[[str], Optional[str]] = shutil.which,
        board_inventory: Optional[Dict[str, BoardInstance]] = None,
    ) -> None:
        cfg = config or GatewayConfig()
        if board_inventory is not None:
            self.inventory = dict(board_inventory)
        elif cfg.boards_config_path is not None:
            self.inventory = load_board_inventory(cfg.boards_config_path)
        else:
            self.inventory = default_board_inventory()
        self.allowed_dirs = tuple(allowed_dirs) if allowed_dirs is not None else cfg.allowed_bitstream_dirs
        self.max_bitstream_bytes = (
            max_bitstream_bytes if max_bitstream_bytes is not None else cfg.max_bitstream_bytes
        )
        self.default_timeout_seconds = (
            default_timeout_seconds
            if default_timeout_seconds is not None
            else cfg.programming_timeout_seconds
        )
        self.locks_dir = Path(locks_dir) if locks_dir is not None else cfg.locks_dir
        self.audit_log_path = (
            Path(audit_log_path) if audit_log_path is not None else (cfg.logs_dir / "programming.log")
        )
        self._hardware_scanner = hardware_scanner
        self._command_runner = command_runner
        self._executable_finder = executable_finder

    def _write_audit_log(self, record: Dict[str, object]) -> None:
        try:
            self.audit_log_path.parent.mkdir(parents=True, exist_ok=True)
            entry = {
                "timestamp": datetime.now(timezone.utc).isoformat(),
                "job_id": record.get("job_id"),
                "board_id": record.get("board_id"),
                "status": record.get("status"),
                "requested_by": record.get("requested_by"),
                "fpga_part": record.get("fpga_part"),
                "bitstream_filename": (record.get("bitstream") or {}).get("filename")
                if isinstance(record.get("bitstream"), dict)
                else None,
                "bitstream_sha256": (record.get("bitstream") or {}).get("sha256")
                if isinstance(record.get("bitstream"), dict)
                else None,
                "return_code": (record.get("programming") or {}).get("return_code")
                if isinstance(record.get("programming"), dict)
                else None,
                "error_code": (record.get("error") or {}).get("code")
                if isinstance(record.get("error"), dict)
                else None,
                "duration_ms": record.get("duration_ms"),
            }
            with self.audit_log_path.open("a", encoding="utf-8") as fh:
                fh.write(json.dumps(entry, sort_keys=True) + "\n")
        except OSError:
            # Do not mask primary programming outcome if log sink is unavailable.
            pass

    def _resolve_board(self, board_id: str) -> Tuple[str, BoardProfile, Optional[str], Optional[str]]:
        key = (board_id or "").strip().lower()
        inst = self.inventory.get(key)
        if inst is not None:
            return inst.board_id, inst.profile, inst.usb_path, inst.ftdi_serial
        prof = get_board_profile(board_id)
        return prof.board_id, prof, None, None

    def _check_hardware_compatibility(
        self,
        profile: BoardProfile,
        scan_result: Dict[str, object],
        *,
        busdev_num: Optional[str] = None,
        ftdi_serial: Optional[str] = None,
        usb_path: Optional[str] = None,
        board_id_label: Optional[str] = None,
    ) -> Tuple[bool, Optional[str], Optional[str]]:
        label = board_id_label or profile.board_id
        usb = scan_result.get("usb") if isinstance(scan_result.get("usb"), dict) else {}
        jtag = scan_result.get("jtag") if isinstance(scan_result.get("jtag"), dict) else {}

        if not usb.get("detected"):
            return (
                False,
                "usb_not_detected",
                f"USB/JTAG adapter ({profile.usb_vid}:{profile.usb_pid}) not detected",
            )

        devices = usb.get("devices") if isinstance(usb.get("devices"), list) else []
        matching_usb = [
            d for d in devices
            if isinstance(d, dict)
            and str(d.get("vendor_id", "")).lower() == profile.usb_vid.lower()
            and str(d.get("product_id", "")).lower() == profile.usb_pid.lower()
            and (not usb_path or d.get("usb_path") == usb_path)
            and (not ftdi_serial or d.get("ftdi_serial") == ftdi_serial)
            and (not busdev_num or d.get("busdev_num") == busdev_num)
        ]
        if not matching_usb:
            return (
                False,
                "usb_mismatch",
                f"Detected USB devices do not match expected {profile.usb_vid}:{profile.usb_pid} selector for {label}",
            )
        if len(matching_usb) > 1:
            return (
                False,
                "ambiguous_usb_device",
                f"Found {len(matching_usb)} matching USB devices ({profile.usb_vid}:{profile.usb_pid}) for '{label}'; pin usb_path in boards.json",
            )

        if not jtag.get("detected"):
            err = jtag.get("error") or "JTAG scan failed"
            return (False, "jtag_not_detected", f"JTAG detection failed: {err}")

        detected_model = str(jtag.get("fpga_model") or "").strip().lower()
        if not detected_model or detected_model != profile.jtag_model.lower():
            return (
                False,
                "jtag_model_mismatch",
                f"Detected JTAG FPGA '{detected_model or 'unknown'}' does not match "
                f"expected '{profile.jtag_model}' for board '{label}'",
            )

        return (True, None, None)

    def _base_response(
        self,
        request: ProgrammingRequest,
        *,
        started_at: str,
        profile: Optional[BoardProfile] = None,
        bitstream_meta: Optional[BitstreamMetadata] = None,
    ) -> Dict[str, object]:
        return {
            "application": APPLICATION_NAME,
            "job_id": request.job_id,
            "board_id": profile.board_id if profile else request.board_id,
            "status": JobStatus.VALIDATING.value,
            "hardware_test_status": HardwareTestStatus.NOT_RUN.value,
            "verification_scope": (
                "openFPGALoader SRAM load exit status only; "
                "volatile configuration is not read back from FPGA SRAM"
            ),
            "fpga_part": profile.fpga_part if profile else None,
            "programming_mode": profile.programming_mode if profile else None,
            "requested_by": request.requested_by,
            "bitstream": bitstream_meta.to_dict() if bitstream_meta else None,
            "programming": None,
            "hardware_detection": None,
            "status_history": [
                {"status": JobStatus.QUEUED.value, "timestamp": started_at},
            ],
            "started_at": started_at,
            "finished_at": None,
            "duration_ms": None,
            "error": None,
        }

    def validate_only(self, request: ProgrammingRequest) -> Dict[str, object]:
        """Validate board profile, path safety, SHA-256, and Xilinx .bit header without programming."""
        started = datetime.now(timezone.utc).isoformat()
        profile = get_board_profile(request.board_id)
        meta = validate_bitstream_file(
            request.bitstream_path,
            self.allowed_dirs,
            expected_fpga_part=profile.fpga_part,
            expected_sha256=request.expected_sha256,
            max_bytes=self.max_bitstream_bytes,
        )
        return {
            "application": APPLICATION_NAME,
            "timestamp": started,
            "valid": True,
            "board_id": profile.board_id,
            "fpga_part": profile.fpga_part,
            "bitstream": meta.to_dict(),
        }

    def program(
        self,
        request: ProgrammingRequest,
        *,
        status_callback: Optional[Callable[[str, str], None]] = None,
    ) -> Dict[str, object]:
        """Execute a validated, mutually exclusive FPGA programming operation."""
        t0 = time.monotonic()
        started_at = datetime.now(timezone.utc).isoformat()
        response = self._base_response(request, started_at=started_at)

        def record_state(status: JobStatus, note: str = "") -> None:
            response["status"] = status.value
            ts = datetime.now(timezone.utc).isoformat()
            history = response["status_history"]
            assert isinstance(history, list)
            entry = {"status": status.value, "timestamp": ts}
            if note:
                entry["note"] = note
            history.append(entry)
            if status_callback is not None:
                status_callback(status.value, note)

        def finalize(status: JobStatus, error_code: Optional[str] = None, error_msg: Optional[str] = None) -> Dict[str, object]:
            if error_code or error_msg:
                response["error"] = {"code": error_code or "programming_error", "message": error_msg or "Programming failed"}
            record_state(status, error_msg or "")
            response["finished_at"] = datetime.now(timezone.utc).isoformat()
            response["duration_ms"] = round((time.monotonic() - t0) * 1000.0, 2)
            self._write_audit_log(response)
            return response

        # 1. Board profile validation (instance inventory + model allowlist).
        record_state(JobStatus.VALIDATING, "Validating board profile and bitstream")
        try:
            resolved_bid, profile, inst_usb_path, inst_serial = self._resolve_board(request.board_id)
        except UnsupportedBoardError as exc:
            return finalize(JobStatus.FAILED, "unsupported_board", str(exc))

        response["board_id"] = resolved_bid
        response["fpga_part"] = profile.fpga_part
        response["programming_mode"] = profile.programming_mode

        # 2. Timeout sanity check.
        timeout = (
            request.timeout_seconds
            if request.timeout_seconds is not None
            else self.default_timeout_seconds
        )
        if not isinstance(timeout, int) or timeout <= 0 or timeout > 600:
            return finalize(
                JobStatus.FAILED,
                "invalid_timeout",
                f"timeout_seconds must be an integer between 1 and 600 (got {timeout!r})",
            )

        # 3. Bitstream path, size, SHA-256, header, sync word, and target part validation.
        try:
            bit_meta = validate_bitstream_file(
                request.bitstream_path,
                self.allowed_dirs,
                expected_fpga_part=profile.fpga_part,
                expected_sha256=request.expected_sha256,
                max_bytes=self.max_bitstream_bytes,
            )
        except BitstreamValidationError as exc:
            return finalize(JobStatus.FAILED, exc.code, exc.message)

        response["bitstream"] = bit_meta.to_dict()

        # 3b. Validate optional USB device selector before locking/probing.
        try:
            sel_busdev = validate_busdev_num(request.busdev_num)
            sel_serial = validate_ftdi_serial(request.ftdi_serial if request.ftdi_serial is not None else inst_serial)
            sel_usb_path = validate_usb_path(request.usb_path if request.usb_path is not None else inst_usb_path)
        except ValueError as exc:
            return finalize(JobStatus.FAILED, "invalid_usb_selector", str(exc))

        # 4. Acquire per-board lock before touching USB/JTAG or invoking programmer.
        try:
            with acquire_board_lock(resolved_bid, self.locks_dir):
                # 5. Locate approved programmer executable.
                executable = self._executable_finder(profile.programmer)
                if not executable:
                    return finalize(
                        JobStatus.FAILED,
                        "programmer_not_found",
                        f"Approved programmer executable '{profile.programmer}' not found in PATH",
                    )

                # 6. Check live hardware detection (USB + JTAG + FPGA model match).
                scan_result = self._invoke_scanner(sel_busdev, sel_serial, sel_usb_path)
                response["hardware_detection"] = scan_result
                hw_ok, hw_code, hw_msg = self._check_hardware_compatibility(
                    profile,
                    scan_result,
                    busdev_num=sel_busdev,
                    ftdi_serial=sel_serial,
                    usb_path=sel_usb_path,
                    board_id_label=resolved_bid,
                )
                if not hw_ok:
                    return finalize(JobStatus.FAILED, hw_code, hw_msg)

                # Resolve physical usb_path to current BBB:DDD when pinning by port path.
                prog_busdev = sel_busdev
                if sel_usb_path and not prog_busdev:
                    usb_devs = (scan_result.get("usb") or {}).get("devices") if isinstance(scan_result.get("usb"), dict) else []
                    if isinstance(usb_devs, list):
                        matched = [
                            d for d in usb_devs
                            if isinstance(d, dict) and d.get("usb_path") == sel_usb_path and d.get("busdev_num")
                        ]
                        if len(matched) == 1:
                            prog_busdev = str(matched[0]["busdev_num"])

                # 7. Invoke approved command vector with shell=False.
                cmd = build_openfpgaloader_command(
                    executable,
                    profile,
                    bit_meta.path,
                    busdev_num=prog_busdev,
                    ftdi_serial=None if prog_busdev else sel_serial,
                )
                record_state(JobStatus.PROGRAMMING, f"Executing {profile.programmer} ({profile.programming_mode})")
                proc_result = self._command_runner(cmd, timeout)
                response["programming"] = {
                    "tool": profile.programmer,
                    "executable": executable,
                    "board_arg": profile.programmer_board_id,
                    "busdev_num": prog_busdev,
                    "ftdi_serial": None if prog_busdev else sel_serial,
                    "usb_path": sel_usb_path,
                    "return_code": proc_result.returncode,
                    "timed_out": proc_result.timed_out,
                    "timeout_seconds": timeout,
                    "stdout": proc_result.stdout,
                    "stderr": proc_result.stderr,
                }

                if proc_result.timed_out:
                    return finalize(
                        JobStatus.FAILED,
                        "programming_timeout",
                        f"{profile.programmer} timed out after {timeout} seconds",
                    )

                if proc_result.returncode != 0:
                    err_detail = proc_result.stderr.strip() or proc_result.stdout.strip() or "nonzero exit code"
                    return finalize(
                        JobStatus.FAILED,
                        "programming_failed",
                        f"{profile.programmer} exited with code {proc_result.returncode}: {err_detail}",
                    )

                response["hardware_test_status"] = HardwareTestStatus.REQUIRES_CONFIRMATION.value
                return finalize(JobStatus.PROGRAMMED)

        except BoardBusyError as exc:
            return finalize(JobStatus.FAILED, "board_busy", str(exc))

    def _invoke_scanner(
        self,
        busdev_num: Optional[str],
        ftdi_serial: Optional[str],
        usb_path: Optional[str],
    ) -> Dict[str, object]:
        if not (busdev_num or ftdi_serial or usb_path):
            return self._hardware_scanner()
        try:
            sig = inspect.signature(self._hardware_scanner)
            params = sig.parameters
            kwargs: Dict[str, object] = {}
            if "busdev_num" in params:
                kwargs["busdev_num"] = busdev_num
            if "ftdi_serial" in params:
                kwargs["ftdi_serial"] = ftdi_serial
            if "usb_path" in params:
                kwargs["usb_path"] = usb_path
            if kwargs:
                return self._hardware_scanner(**kwargs)  # type: ignore[call-arg]
        except (TypeError, ValueError):
            pass
        return self._hardware_scanner()
