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
    validate_bitstream_for_board,
)
from common.boards import BoardProfile, UnsupportedBoardError, get_board_profile
from gateway.config import GatewayConfig
from gateway.hardware.detector import (
    build_iceprog_device_arg,
    derive_quartus_cable_selector,
    device_matches_profile,
    find_iceprog_executable,
    find_mpremote_executable,
    normalize_jtag_idcode,
    scan_hardware,
    validate_busdev_num,
    validate_ftdi_serial,
    validate_misc_devices,
    validate_quartus_cable,
    validate_serial_port,
)
from gateway.hardware.inventory import (
    BoardInstance,
    default_board_inventory,
    load_board_inventory,
    match_device_to_slot,
    validate_usb_path,
)

APPLICATION_NAME = "FPGA Nexus Gateway Agent"

# User/request errors that MUST NOT poison board operational_status into 'fault'.
NON_FAULT_ERROR_CODES = frozenset({
    "unsupported_board",
    "board_disabled",
    "slot_disabled",
    "programming_method_unavailable",
    "unsupported_quartus_format",
    "missing_usb_selector",
    "invalid_quartus_target",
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
    "invalid_bitstream_size",
    "unsupported_bitstream_validator",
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


def build_programming_command(
    executable: str,
    profile: BoardProfile,
    resolved_bitstream_path: str,
    *,
    busdev_num: Optional[str] = None,
    ftdi_serial: Optional[str] = None,
) -> List[str]:
    """Build the fixed, approved SRAM programming command vector for ``profile``.

    Board-specific adapters:
      - Xilinx PYNQ-Z2 (``programmer_board_id='pynq_z2'``):
        ``openFPGALoader -b pynq_z2 [--busdev-num ...|--ftdi-serial ...] <file>``
      - Lattice ECP5-5G Versa (``programmer_cable='ft2232'``, no built-in alias):
        ``openFPGALoader -c ft2232 [--ftdi-channel N] [--freq Hz] [--file-type bit]
        [--busdev-num ...|--ftdi-serial ...] <file>``
    Flash flags (``-f``) are never emitted.
    """
    if profile.programming_mode != "sram":
        raise ValueError(
            f"Unsupported programming_mode '{profile.programming_mode}' for '{profile.board_id}'; only 'sram' is approved"
        )
    sel_busdev = validate_busdev_num(busdev_num)
    sel_serial = validate_ftdi_serial(ftdi_serial)

    cmd = [executable]
    if profile.programmer_board_id:
        cmd.extend(["-b", profile.programmer_board_id])
    elif profile.programmer_cable:
        cmd.extend(["-c", profile.programmer_cable])
        if profile.ftdi_channel is not None:
            cmd.extend(["--ftdi-channel", str(int(profile.ftdi_channel))])
        if profile.programmer_freq_hz is not None:
            cmd.extend(["--freq", str(int(profile.programmer_freq_hz))])
        if profile.programmer_file_type:
            cmd.extend(["--file-type", profile.programmer_file_type])
    else:
        raise ValueError(
            f"Board profile '{profile.board_id}' defines neither programmer_board_id nor programmer_cable"
        )

    for spec in validate_misc_devices(getattr(profile, "jtag_misc_devices", ())):
        cmd.extend(["--misc-device", spec])
    if profile.jtag_index_chain is not None:
        idx = int(profile.jtag_index_chain)
        if idx < 0 or idx > 31:
            raise ValueError(f"Invalid jtag_index_chain {idx} for '{profile.board_id}'")
        cmd.extend(["--index-chain", str(idx)])

    if sel_busdev:
        cmd.extend(["--busdev-num", sel_busdev])
    elif sel_serial:
        cmd.extend(["--ftdi-serial", sel_serial])
    cmd.append(resolved_bitstream_path)
    return cmd


def build_openfpgaloader_command(
    executable: str,
    profile: BoardProfile,
    resolved_bitstream_path: str,
    *,
    busdev_num: Optional[str] = None,
    ftdi_serial: Optional[str] = None,
) -> List[str]:
    """Backward-compatible wrapper around :func:`build_programming_command`."""
    return build_programming_command(
        executable,
        profile,
        resolved_bitstream_path,
        busdev_num=busdev_num,
        ftdi_serial=ftdi_serial,
    )


def build_shrike_mpremote_commands(
    executable: str,
    serial_port: str,
    resolved_bitstream_path: str,
    *,
    remote_filename: str = "nexus_active.bin",
) -> List[List[str]]:
    """Build the two fixed, shell-free ``mpremote`` commands for Shrike-lite flashing."""
    port = validate_serial_port(serial_port)
    if not port:
        raise ValueError("Shrike-lite programming requires a verified /dev/ttyACMx serial port")
    if not remote_filename.endswith(".bin") or "/" in remote_filename or "\\" in remote_filename:
        raise ValueError(f"Unsafe remote bitstream filename '{remote_filename}'")
    return [
        [executable, "connect", port, "cp", resolved_bitstream_path, f":{remote_filename}"],
        [
            executable,
            "connect",
            port,
            "exec",
            f"import shrike; shrike.flash('{remote_filename}'); print('SHRIKE_FLASH_OK')",
        ],
    ]


class XilinxOpenFPGALoaderAdapter:
    """Programming adapter for Xilinx 7-series boards via openFPGALoader."""

    def execute(self, programmer: "FPGAProgrammer", executable: str, profile: BoardProfile, bit_path: str, *, prog_busdev: Optional[str], sel_serial: Optional[str], timeout: int) -> Tuple[CommandResult, Dict[str, object]]:
        cmd = build_programming_command(
            executable, profile, bit_path,
            busdev_num=prog_busdev,
            ftdi_serial=None if prog_busdev else sel_serial,
        )
        res = programmer._command_runner(cmd, timeout)
        meta: Dict[str, object] = {
            "tool": profile.programmer,
            "adapter": "xilinx_openfpgaloader",
            "executable": executable,
            "board_arg": profile.programmer_board_id or None,
            "cable_arg": None,
            "busdev_num": prog_busdev,
            "ftdi_serial": None if prog_busdev else sel_serial,
        }
        return res, meta


class LatticeECP5OpenFPGALoaderAdapter:
    """Programming adapter for Lattice ECP5 boards via openFPGALoader (ft2232)."""

    def execute(self, programmer: "FPGAProgrammer", executable: str, profile: BoardProfile, bit_path: str, *, prog_busdev: Optional[str], sel_serial: Optional[str], timeout: int) -> Tuple[CommandResult, Dict[str, object]]:
        cmd = build_programming_command(
            executable, profile, bit_path,
            busdev_num=prog_busdev,
            ftdi_serial=None if prog_busdev else sel_serial,
        )
        res = programmer._command_runner(cmd, timeout)
        meta: Dict[str, object] = {
            "tool": profile.programmer,
            "adapter": "lattice_ecp5_openfpgaloader",
            "executable": executable,
            "board_arg": None,
            "cable_arg": profile.programmer_cable,
            "busdev_num": prog_busdev,
            "ftdi_serial": None if prog_busdev else sel_serial,
        }
        return res, meta


class ShrikeMpremoteAdapter:
    """Programming adapter for Vicharak Shrike-lite (RP2040 MicroPython -> SLG47910V SPI)."""

    def execute(self, programmer: "FPGAProgrammer", executable: str, profile: BoardProfile, bit_path: str, *, serial_port: Optional[str], timeout: int) -> Tuple[CommandResult, Dict[str, object]]:
        if not serial_port:
            return (
                CommandResult(returncode=-1, stdout="", stderr="No verified /dev/ttyACMx serial port for Shrike-lite"),
                {"tool": profile.programmer, "adapter": "shrike_mpremote", "executable": executable, "serial_port": None},
            )
        cmds = build_shrike_mpremote_commands(executable, serial_port, bit_path)
        t_start = time.monotonic()
        step1 = programmer._command_runner(cmds[0], timeout)
        if step1.timed_out or step1.returncode != 0:
            return step1, {
                "tool": profile.programmer,
                "adapter": "shrike_mpremote",
                "executable": executable,
                "serial_port": serial_port,
                "stage": "copy_bitstream",
            }
        elapsed = time.monotonic() - t_start
        rem_timeout = max(1, int(timeout - elapsed))
        step2 = programmer._command_runner(cmds[1], rem_timeout)
        combined_out = "\n".join(p for p in (f"[cp] {step1.stdout.strip()}".strip(), f"[flash] {step2.stdout.strip()}".strip()) if p and p not in ("[cp]", "[flash]"))
        combined_err = "\n".join(p for p in (step1.stderr.strip(), step2.stderr.strip()) if p)
        rc = step2.returncode
        if not step2.timed_out and rc == 0 and "SHRIKE_FLASH_OK" not in (step2.stdout or ""):
            rc = -2
            combined_err = (combined_err + "\n" if combined_err else "") + "shrike.flash() did not emit completion marker"
        return (
            CommandResult(returncode=rc, stdout=combined_out, stderr=combined_err, timed_out=step2.timed_out),
            {
                "tool": profile.programmer,
                "adapter": "shrike_mpremote",
                "executable": executable,
                "serial_port": serial_port,
                "stage": "flash_fpga",
            },
        )


def build_iceprog_command(
    executable: str,
    profile: BoardProfile,
    bitstream_path: str,
    *,
    busdev_num: Optional[str] = None,
    ftdi_serial: Optional[str] = None,
) -> List[str]:
    """Construct a fixed argv list for volatile iCE40 CRAM programming via ``iceprog -S``."""
    if profile.programming_mode != "sram":
        raise ValueError(
            f"Unsupported programming mode '{profile.programming_mode}' for iCE40; only 'sram' (CRAM) is permitted"
        )
    cmd = [executable]
    dev_arg = build_iceprog_device_arg(busdev_num=busdev_num, ftdi_serial=ftdi_serial)
    if dev_arg:
        cmd.extend(["-d", dev_arg])
    if profile.ftdi_channel is not None:
        channels = ("A", "B", "C", "D")
        ch = int(profile.ftdi_channel)
        if ch < 0 or ch >= len(channels):
            raise ValueError(f"Invalid FTDI channel index: {profile.ftdi_channel}")
        cmd.extend(["-I", channels[ch]])
    # Strictly volatile CRAM (-S); never writes/erases SPI flash.
    cmd.extend(["-S", bitstream_path])
    return cmd


class Ice40IceprogAdapter:
    """Programming adapter for Lattice iCE40UP5K MDP volatile CRAM via ``iceprog -S``."""

    def execute(
        self,
        programmer: "FPGAProgrammer",
        executable: str,
        profile: BoardProfile,
        bit_path: str,
        *,
        prog_busdev: Optional[str],
        sel_serial: Optional[str],
        timeout: int,
    ) -> Tuple[CommandResult, Dict[str, object]]:
        cmd = build_iceprog_command(
            executable,
            profile,
            bit_path,
            busdev_num=prog_busdev,
            ftdi_serial=None if prog_busdev else sel_serial,
        )
        res = programmer._command_runner(cmd, timeout)
        meta: Dict[str, object] = {
            "tool": profile.programmer,
            "adapter": "ice40_iceprog",
            "executable": executable,
            "board_arg": None,
            "cable_arg": profile.programmer_cable,
            "busdev_num": prog_busdev,
            "ftdi_serial": None if prog_busdev else sel_serial,
            "ftdi_channel": profile.ftdi_channel,
        }
        return res, meta


def find_quartus_pgm_executable(profile: BoardProfile) -> Optional[str]:
    """Resolve ``quartus_pgm`` from ``profile.programmer_executable`` or ``PATH``."""
    cand = getattr(profile, "programmer_executable", None)
    if isinstance(cand, str) and cand.strip() and os.path.isfile(cand) and os.access(cand, os.X_OK):
        return cand
    return shutil.which("quartus_pgm")


def find_jtagconfig_executable(profile: BoardProfile) -> Optional[str]:
    """Resolve ``jtagconfig`` from ``profile.jtag_executable`` or ``PATH``."""
    cand = getattr(profile, "jtag_executable", None)
    if isinstance(cand, str) and cand.strip() and os.path.isfile(cand) and os.access(cand, os.X_OK):
        return cand
    return shutil.which("jtagconfig")


def build_quartus_pgm_command(
    executable: str,
    profile: BoardProfile,
    bitstream_path: str,
    *,
    cable_selector: str,
    chain_index: int = 2,
) -> List[str]:
    """Build a strict ``shell=False`` ``quartus_pgm`` command for DE10-Standard SRAM (.sof @2)."""
    if not executable or not str(executable).strip():
        raise ValueError("quartus_pgm executable path must not be empty")
    if Path(bitstream_path).suffix.lower() != ".sof":
        raise ValueError("quartus_pgm SRAM adapter accepts .sof files only (flash formats/.rbf refused)")
    if profile.jtag_index_chain is not None and int(profile.jtag_index_chain) != 2:
        raise ValueError(
            f"Profile '{profile.board_id}' JTAG chain index must be 2 for DE10-Standard FPGA fabric; got {profile.jtag_index_chain}"
        )
    if chain_index != 2:
        raise ValueError(
            f"DE10-Standard FPGA fabric resides at JTAG chain index @2 (SOCVHPS occupies @1); got @{chain_index}"
        )
    if any(ch in str(bitstream_path) for ch in (";", "@", "\x00", "\n", "\r")):
        raise ValueError("Disallowed characters in bitstream path for quartus_pgm")
    safe_cable = validate_quartus_cable(cable_selector)
    return [str(executable), "-c", safe_cable, "-o", f"p;{bitstream_path}@{chain_index}"]


class IntelQuartusPgmAdapter:
    """Programming adapter for Terasic DE10-Standard Cyclone V volatile SRAM via ``quartus_pgm``."""

    def execute(
        self,
        programmer: "FPGAProgrammer",
        executable: str,
        profile: BoardProfile,
        bit_path: str,
        *,
        cable_selector: Optional[str],
        chain_index: int = 2,
        timeout: int,
    ) -> Tuple[CommandResult, Dict[str, object]]:
        cmd = build_quartus_pgm_command(
            executable,
            profile,
            bit_path,
            cable_selector=cable_selector or "",
            chain_index=chain_index,
        )
        res = programmer._command_runner(cmd, timeout)
        meta: Dict[str, object] = {
            "tool": profile.programmer,
            "adapter": "intel_quartus_pgm",
            "executable": executable,
            "cable_arg": cable_selector,
            "chain_index": chain_index,
        }
        return res, meta


_XILINX_ADAPTER = XilinxOpenFPGALoaderAdapter()
_ECP5_ADAPTER = LatticeECP5OpenFPGALoaderAdapter()
_SHRIKE_ADAPTER = ShrikeMpremoteAdapter()
_ICE40_ADAPTER = Ice40IceprogAdapter()
_DE10_ADAPTER = IntelQuartusPgmAdapter()


def _verification_scope_for_profile(profile: Optional[BoardProfile]) -> str:
    """Return adapter-accurate verification scope metadata for a job response."""
    if profile is None:
        return "Programming tool exit status only; configuration is not read back from device"
    if profile.programmer_kind == "intel_quartus_pgm":
        return (
            "quartus_pgm volatile SRAM (.sof @2) exit status only; "
            "SOCVHPS @1, EPCS128, and HPS microSD are never written"
        )
    if profile.programmer_kind == "ice40_iceprog":
        return (
            "iceprog -S volatile CRAM load exit status only; "
            "CRAM is not read back, and FTDI CDONE reflects U3 CDONE_C only when J26 7-8 are bridged"
        )
    if profile.programmer_kind == "shrike_mpremote":
        return (
            "mpremote copy and shrike.flash() SHRIKE_FLASH_OK completion marker only; "
            "FPGA configuration is not read back"
        )
    return (
        "openFPGALoader SRAM load exit status only; "
        "volatile configuration is not read back from FPGA SRAM"
    )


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
        board_resolver: Optional[Callable[[str], Optional[BoardInstance]]] = None,
    ) -> None:
        cfg = config or GatewayConfig()
        if board_inventory is not None:
            self.inventory = dict(board_inventory)
        elif cfg.boards_config_path is not None:
            self.inventory = load_board_inventory(cfg.boards_config_path)
        else:
            self.inventory = default_board_inventory()
        self._board_resolver = board_resolver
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

    def _resolve_board_instance(self, board_id: str) -> Tuple[str, BoardProfile, Optional[str], Optional[str], Optional[BoardInstance]]:
        key = (board_id or "").strip().lower()
        inst = self._board_resolver(key) if self._board_resolver is not None else None
        if inst is None:
            inst = self.inventory.get(key)
        if inst is not None:
            return inst.board_id, inst.profile, inst.usb_path, inst.ftdi_serial, inst
        prof = get_board_profile(board_id)
        return prof.board_id, prof, None, None, None

    def _resolve_board(self, board_id: str) -> Tuple[str, BoardProfile, Optional[str], Optional[str]]:
        bid, prof, upath, ser, _inst = self._resolve_board_instance(board_id)
        return bid, prof, upath, ser

    def _check_hardware_compatibility(
        self,
        profile: BoardProfile,
        scan_result: Dict[str, object],
        *,
        busdev_num: Optional[str] = None,
        ftdi_serial: Optional[str] = None,
        usb_path: Optional[str] = None,
        board_id_label: Optional[str] = None,
        slot_inst: Optional[BoardInstance] = None,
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
        if slot_inst is not None and (slot_inst.configuration_profile is not None or slot_inst.ftdi_serial or slot_inst.usb_path):
            matching_usb, slot_err = match_device_to_slot(devices, slot_inst)
            if busdev_num:
                matching_usb = [d for d in matching_usb if d.get("busdev_num") == busdev_num]
            if usb_path:
                matching_usb = [d for d in matching_usb if d.get("usb_path") == usb_path]
            if slot_err == "ambiguous_usb_device" or len(matching_usb) > 1:
                return (
                    False,
                    "ambiguous_usb_device",
                    f"Found {len(matching_usb)} matching USB devices for slot '{label}'; refusing to guess",
                )
        else:
            matching_usb = [
                d for d in devices
                if device_matches_profile(d, profile)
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

        exp_idcode = normalize_jtag_idcode(profile.jtag_idcode)
        det_idcode = normalize_jtag_idcode(jtag.get("idcode")) if jtag.get("idcode") else None
        if exp_idcode and det_idcode and det_idcode != exp_idcode:
            return (
                False,
                "jtag_idcode_mismatch",
                f"Detected JTAG IDCODE '{det_idcode}' does not match expected '{exp_idcode}' for board '{label}'",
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
            "verification_scope": _verification_scope_for_profile(profile),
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
        """Validate board profile, path safety, SHA-256, and board-family bitstream format."""
        started = datetime.now(timezone.utc).isoformat()
        resolved_bid, profile, _usb_path, _serial = self._resolve_board(request.board_id)
        meta = validate_bitstream_for_board(
            request.bitstream_path,
            self.allowed_dirs,
            board_profile=profile,
            expected_fpga_part=profile.fpga_part,
            expected_sha256=request.expected_sha256,
            max_bytes=self.max_bitstream_bytes,
        )
        return {
            "application": APPLICATION_NAME,
            "timestamp": started,
            "valid": True,
            "board_id": resolved_bid,
            "fpga_part": profile.fpga_part,
            "bitstream": meta.to_dict(),
        }

    def program(
        self,
        request: ProgrammingRequest,
        *,
        status_callback: Optional[Callable[[str, str], None]] = None,
        before_mutate_callback: Optional[Callable[[], None]] = None,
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

        # 1. Board profile & slot capability validation (instance inventory + model allowlist).
        record_state(JobStatus.VALIDATING, "Validating board profile and bitstream")
        try:
            resolved_bid, profile, inst_usb_path, inst_serial, slot_inst = self._resolve_board_instance(request.board_id)
        except UnsupportedBoardError as exc:
            return finalize(JobStatus.FAILED, "unsupported_board", str(exc))

        response["board_id"] = resolved_bid
        response["fpga_part"] = profile.fpga_part
        response["programming_mode"] = profile.programming_mode
        response["verification_scope"] = _verification_scope_for_profile(profile)
        if slot_inst is not None:
            if slot_inst.configuration_profile is not None:
                response["configuration_profile"] = slot_inst.configuration_profile
            if not profile.enabled:
                return finalize(
                    JobStatus.FAILED,
                    "board_disabled",
                    f"Board family '{profile.board_id}' is disabled pending physical hardware validation",
                )
            if not slot_inst.enabled:
                return finalize(JobStatus.FAILED, "slot_disabled", f"Slot '{resolved_bid}' is disabled")
            if not slot_inst.programming_enabled or (
                profile.programmer_kind == "ice40_iceprog"
                and slot_inst.configuration_profile is not None
                and "iceprog_cram_s" not in slot_inst.supported_programming_methods
            ) or (
                profile.programmer_kind == "intel_quartus_pgm"
                and slot_inst.supported_programming_methods
                and "quartus_pgm_sof_at2" not in slot_inst.supported_programming_methods
            ):
                return finalize(
                    JobStatus.FAILED,
                    "programming_method_unavailable",
                    slot_inst.unavailable_reason
                    or f"Programming is not enabled for slot '{resolved_bid}'",
                )
        elif not profile.enabled:
            return finalize(
                JobStatus.FAILED,
                "board_disabled",
                f"Board family '{profile.board_id}' is disabled pending physical hardware validation",
            )

        # 2. Timeout sanity check.
        timeout = (
            request.timeout_seconds
            if request.timeout_seconds is not None
            else (profile.default_timeout_seconds or self.default_timeout_seconds)
        )
        if not isinstance(timeout, int) or timeout <= 0 or timeout > 600:
            return finalize(
                JobStatus.FAILED,
                "invalid_timeout",
                f"timeout_seconds must be an integer between 1 and 600 (got {timeout!r})",
            )

        # 3. Bitstream path, size, SHA-256, board-family header/IDCODE, and target part validation.
        try:
            bit_meta = validate_bitstream_for_board(
                request.bitstream_path,
                self.allowed_dirs,
                board_profile=profile,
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
            if (
                slot_inst is not None
                and inst_serial
                and request.ftdi_serial is not None
                and str(request.ftdi_serial).strip().lower() != inst_serial.lower()
            ):
                raise ValueError(
                    f"Requested ftdi_serial '{request.ftdi_serial}' conflicts with slot '{resolved_bid}' registered serial '{inst_serial}'"
                )
            sel_serial = validate_ftdi_serial(request.ftdi_serial if request.ftdi_serial is not None else inst_serial)
            # Serial-first rule: ignore registered usb_path pin when a slot serial is assigned.
            if (
                slot_inst is not None
                and (slot_inst.configuration_profile is not None or inst_serial)
                and sel_serial
                and request.usb_path is None
            ):
                sel_usb_path = None
            else:
                sel_usb_path = validate_usb_path(request.usb_path if request.usb_path is not None else inst_usb_path)
        except ValueError as exc:
            return finalize(JobStatus.FAILED, "invalid_usb_selector", str(exc))

        if profile.programmer_kind == "intel_quartus_pgm":
            if Path(bit_meta.path).suffix.lower() != ".sof":
                return finalize(
                    JobStatus.FAILED,
                    "unsupported_quartus_format",
                    "quartus_pgm SRAM adapter accepts .sof files only (.rbf requires openFPGALoader validation)",
                )
            if not sel_serial and not sel_usb_path:
                return finalize(
                    JobStatus.FAILED,
                    "missing_usb_selector",
                    f"DE10-Standard slot '{resolved_bid}' must be pinned by unique serial or usb_path",
                )

        # 4. Acquire per-board lock before touching USB/JTAG or invoking programmer.
        try:
            with acquire_board_lock(resolved_bid, self.locks_dir):
                # 5. Locate approved programmer executable.
                if profile.programmer_kind == "shrike_mpremote":
                    executable = (
                        self._executable_finder(profile.programmer)
                        if self._executable_finder is not shutil.which
                        else find_mpremote_executable(profile.programmer_executable)
                    )
                elif profile.programmer_kind == "ice40_iceprog":
                    executable = (
                        self._executable_finder(profile.programmer)
                        if self._executable_finder is not shutil.which
                        else find_iceprog_executable(profile.programmer_executable)
                    )
                elif profile.programmer_kind == "intel_quartus_pgm":
                    executable = (
                        self._executable_finder(profile.programmer)
                        if self._executable_finder is not shutil.which
                        else find_quartus_pgm_executable(profile)
                    )
                else:
                    executable = self._executable_finder(profile.programmer)
                if not executable:
                    return finalize(
                        JobStatus.FAILED,
                        "programmer_not_found",
                        f"Approved programmer executable '{profile.programmer}' not found",
                    )

                # 6. Check live hardware detection (USB + JTAG or USB-CDC MicroPython probe).
                scan_result = self._invoke_scanner(sel_busdev, sel_serial, sel_usb_path, profile=profile)
                response["hardware_detection"] = scan_result
                hw_ok, hw_code, hw_msg = self._check_hardware_compatibility(
                    profile,
                    scan_result,
                    busdev_num=sel_busdev,
                    ftdi_serial=sel_serial,
                    usb_path=sel_usb_path,
                    board_id_label=resolved_bid,
                    slot_inst=slot_inst,
                )
                if not hw_ok:
                    return finalize(JobStatus.FAILED, hw_code, hw_msg)

                # Resolve single verified USB device's live busdev_num / serial_port.
                prog_busdev = sel_busdev
                prog_serial_port: Optional[str] = None
                usb_devs = (scan_result.get("usb") or {}).get("devices") if isinstance(scan_result.get("usb"), dict) else []
                if isinstance(usb_devs, list):
                    if slot_inst is not None and (slot_inst.configuration_profile is not None or slot_inst.ftdi_serial or slot_inst.usb_path):
                        matched, _m_err = match_device_to_slot(usb_devs, slot_inst)
                        if sel_busdev:
                            matched = [d for d in matched if d.get("busdev_num") == sel_busdev]
                        if sel_usb_path:
                            matched = [d for d in matched if d.get("usb_path") == sel_usb_path]
                    else:
                        matched = [
                            d for d in usb_devs
                            if device_matches_profile(d, profile)
                            and (not sel_usb_path or d.get("usb_path") == sel_usb_path)
                            and (not sel_serial or d.get("ftdi_serial") == sel_serial)
                            and (not sel_busdev or d.get("busdev_num") == sel_busdev)
                        ]
                    if len(matched) == 1:
                        if not prog_busdev and matched[0].get("busdev_num"):
                            prog_busdev = str(matched[0]["busdev_num"])
                        if matched[0].get("serial_port"):
                            prog_serial_port = str(matched[0]["serial_port"])

                # 6b. Persist dirty state strictly BEFORE entering PROGRAMMING or launching subprocess.
                if before_mutate_callback is not None:
                    try:
                        before_mutate_callback()
                    except Exception as exc:
                        response["fault"] = True
                        return finalize(
                            JobStatus.FAILED,
                            "dirty_state_persist_failed",
                            f"Failed to persist dirty state before mutation: {type(exc).__name__}: {exc}",
                        )

                # 7. Dispatch to board-family programming adapter (shell=False).
                record_state(JobStatus.PROGRAMMING, f"Executing {profile.programmer} ({profile.programming_mode})")
                if profile.programmer_kind == "shrike_mpremote":
                    proc_result, adapter_meta = _SHRIKE_ADAPTER.execute(
                        self, executable, profile, bit_meta.path,
                        serial_port=prog_serial_port, timeout=timeout,
                    )
                elif profile.programmer_kind == "ice40_iceprog":
                    # Prefer serial selector (s:0x0403:0x6010:<serial>) when slot carries a unique ftdi_serial.
                    ice_busdev = None if (slot_inst is not None and slot_inst.ftdi_serial and not sel_busdev) else prog_busdev
                    proc_result, adapter_meta = _ICE40_ADAPTER.execute(
                        self, executable, profile, bit_meta.path,
                        prog_busdev=ice_busdev, sel_serial=sel_serial, timeout=timeout,
                    )
                elif profile.programmer_kind == "intel_quartus_pgm":
                    matched_dev = matched[0] if isinstance(usb_devs, list) and len(matched) == 1 else None
                    try:
                        cable_sel = derive_quartus_cable_selector(
                            usb_dev=matched_dev,
                            usb_path=sel_usb_path,
                            busdev_num=prog_busdev,
                        )
                        proc_result, adapter_meta = _DE10_ADAPTER.execute(
                            self, executable, profile, bit_meta.path,
                            cable_selector=cable_sel,
                            chain_index=int(profile.jtag_index_chain or 2),
                            timeout=timeout,
                        )
                    except ValueError as exc:
                        return finalize(JobStatus.FAILED, "invalid_quartus_target", str(exc))
                elif profile.family.lower() == "ecp5":
                    proc_result, adapter_meta = _ECP5_ADAPTER.execute(
                        self, executable, profile, bit_meta.path,
                        prog_busdev=prog_busdev, sel_serial=sel_serial, timeout=timeout,
                    )
                else:
                    proc_result, adapter_meta = _XILINX_ADAPTER.execute(
                        self, executable, profile, bit_meta.path,
                        prog_busdev=prog_busdev, sel_serial=sel_serial, timeout=timeout,
                    )
                response["programming"] = {
                    **adapter_meta,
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
        profile: Optional[BoardProfile] = None,
    ) -> Dict[str, object]:
        if not (busdev_num or ftdi_serial or usb_path or profile is not None):
            return self._hardware_scanner()
        try:
            sig = inspect.signature(self._hardware_scanner)
            params = sig.parameters
            kwargs: Dict[str, object] = {}
            if busdev_num and "busdev_num" in params:
                kwargs["busdev_num"] = busdev_num
            if ftdi_serial and "ftdi_serial" in params:
                kwargs["ftdi_serial"] = ftdi_serial
            if usb_path and "usb_path" in params:
                kwargs["usb_path"] = usb_path
            if profile is not None and "profile" in params:
                kwargs["profile"] = profile
            if kwargs:
                return self._hardware_scanner(**kwargs)  # type: ignore[call-arg]
        except (TypeError, ValueError):
            pass
        return self._hardware_scanner()
