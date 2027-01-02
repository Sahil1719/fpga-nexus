"""Xilinx 7-series bitstream (.bit) validation, header parsing, and safe path checks.

Uses pure Python stdlib. Does not invoke external tools or shell commands.
Validates:
- Path containment inside explicitly approved base directories (anti-traversal)
- Regular file check (rejects directories, missing files, symlinks escaping base)
- Allowed file extension (.bit) and configurable byte-size limits
- SHA-256 digest calculation and optional constant-time expected digest check
- Xilinx .bit header magic bytes, metadata tags ('a'..'e'), target part string,
  declared payload length consistency, and sync word (0xAA995566) presence
"""

from __future__ import annotations

import hashlib
import hmac
import os
import struct
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional, Sequence

XILINX_BIT_HEADER_PREFIX = bytes.fromhex("00090ff00ff00ff00ff0000001")
XILINX_SYNC_WORD = b"\xaa\x99\x55\x66"
ECP5_PREAMBLE = b"\xbd\xb3"
ECP5_VERIFY_ID_CMD = b"\xe2\x00\x00\x00"
ECP5_PROG_DONE_CMD = b"\x5e\x00\x00\x00"
ECP5_RESET_CRC_CMD = b"\x3b\x00\x00\x00"
ECP5_MIN_BITSTREAM_BYTES = 1024
# Verified across 5 official vicharak-in/shrike SLG47910V ForgeFPGA .bin bitstreams.
FORGEFPGA_SLG47910_SIZE_BYTES = 46408
FORGEFPGA_SLG47910_ZERO_PREFIX_LEN = 1280
FORGEFPGA_SLG47910_SYNC_MAGIC = b"\xaa\x22\xff\x11"
FORGEFPGA_SLG47910_TAIL_OFFSET = 46349
FORGEFPGA_SLG47910_TAIL_MAGIC = b"\x55\x00\xd5\x00\xff\x00\xff\x00\xaa\x00\x2a"
# Verified IDCODEs from openFPGALoader --list-fpga for ECP5 / ECP5-5G devices.
ECP5_IDCODE_TO_PART: Dict[int, str] = {
    0x41111043: "LFE5U-25F",
    0x41112043: "LFE5U-45F",
    0x41113043: "LFE5U-85F",
    0x01111043: "LFE5UM-25F",
    0x01112043: "LFE5UM-45F",
    0x01113043: "LFE5UM-85F",
    0x81111043: "LFE5UM5G-25F",
    0x81112043: "LFE5UM5G-45F",
    0x81113043: "LFE5UM5G-85F",
}
INTEL_SOF_MAGIC = b"SOF\x00"
INTEL_MIN_SOF_BYTES = 64
INTEL_MIN_RBF_BYTES = 1024
INTEL_FORBIDDEN_FLASH_EXTENSIONS = frozenset({".pof", ".jic", ".ekp", ".jam", ".jbc"})
DEFAULT_MAX_BITSTREAM_BYTES = 64 * 1024 * 1024  # 64 MiB generous upper bound
DEFAULT_ALLOWED_EXTENSIONS = (".bit",)


class BitstreamValidationError(ValueError):
    """Raised when bitstream path, format, size, hash, or target part is invalid."""

    def __init__(self, code: str, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True)
class BitstreamMetadata:
    """Parsed metadata and integrity digest for a validated Xilinx .bit file."""

    path: str
    filename: str
    size_bytes: int
    sha256: str
    design_info: Optional[str]
    target_part: Optional[str]
    build_date: Optional[str]
    build_time: Optional[str]
    data_length_bytes: Optional[int]
    sync_word_offset: int
    bitstream_format: str = "xilinx_7series_bit"
    jtag_idcode: Optional[str] = None
    compressed: Optional[bool] = None

    def to_dict(self) -> Dict[str, object]:
        return asdict(self)


def compute_sha256_file(path: Path, chunk_size: int = 1024 * 1024) -> str:
    """Stream-compute the lowercase hex SHA-256 digest of ``path``."""
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        while True:
            chunk = fh.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def compute_sha256_bytes(data: bytes) -> str:
    """Compute lowercase hex SHA-256 digest of an in-memory buffer."""
    return hashlib.sha256(data).hexdigest()


def validate_safe_path(
    raw_path: str | Path,
    allowed_dirs: Sequence[Path],
    *,
    allowed_extensions: Iterable[str] = DEFAULT_ALLOWED_EXTENSIONS,
    must_exist: bool = True,
) -> Path:
    """Resolve ``raw_path`` and verify it resides inside one of ``allowed_dirs``.

    Rejects null bytes, empty paths, traversal attempts (e.g. ``../../etc/passwd``),
    symlinks escaping approved directories, directories, and unapproved extensions.
    """
    if not raw_path or not str(raw_path).strip():
        raise BitstreamValidationError("invalid_path", "Bitstream path must not be empty")

    raw_str = str(raw_path)
    if "\x00" in raw_str:
        raise BitstreamValidationError("invalid_path", "Bitstream path contains null byte")

    if not allowed_dirs:
        raise BitstreamValidationError("config_error", "No allowed bitstream directories configured")

    candidate = Path(raw_str)
    if not candidate.is_absolute():
        candidate = Path.cwd() / candidate

    try:
        resolved = candidate.resolve(strict=must_exist)
    except FileNotFoundError:
        raise BitstreamValidationError(
            "file_not_found", f"Bitstream file does not exist: {raw_str}"
        ) from None
    except OSError as exc:
        raise BitstreamValidationError(
            "invalid_path", f"Unable to resolve bitstream path '{raw_str}': {exc}"
        ) from exc

    allowed_resolved: List[Path] = []
    for base in allowed_dirs:
        try:
            allowed_resolved.append(Path(base).resolve(strict=False))
        except OSError:
            continue

    in_allowed = False
    for base_res in allowed_resolved:
        try:
            resolved.relative_to(base_res)
            in_allowed = True
            break
        except ValueError:
            continue

    if not in_allowed:
        raise BitstreamValidationError(
            "path_not_allowed",
            f"Path '{raw_str}' resolves outside approved project/job directories",
        )

    if must_exist:
        if resolved.is_dir():
            raise BitstreamValidationError(
                "is_directory", f"Bitstream path is a directory, not a file: {resolved.name}"
            )
        if not resolved.is_file():
            raise BitstreamValidationError(
                "not_regular_file", f"Bitstream path is not a regular file: {resolved.name}"
            )

    ext_set = {e.lower() for e in allowed_extensions}
    if ext_set and resolved.suffix.lower() not in ext_set:
        raise BitstreamValidationError(
            "invalid_extension",
            f"Unsupported bitstream extension '{resolved.suffix}'. Allowed: {sorted(ext_set)}",
        )

    return resolved


def parse_xilinx_bit_header(data: bytes) -> Dict[str, object]:
    """Parse a Xilinx ``.bit`` header and verify sync word and payload length.

    Expected layout (UG470 / Xilinx BIT format):
      - 13-byte fixed prefix: 00 09 0f f0 0f f0 0f f0 0f f0 00 00 01
      - Tagged sections 'a' (design), 'b' (part), 'c' (date), 'd' (time):
          1-byte key + 2-byte big-endian length + NUL-terminated ASCII value
      - Section 'e' (bitstream payload):
          1-byte key 'e' + 4-byte big-endian length + raw configuration bytes
    """
    if len(data) < len(XILINX_BIT_HEADER_PREFIX) + 5:
        raise BitstreamValidationError(
            "invalid_bitstream_header",
            "File is too short to be a valid Xilinx .bit file",
        )

    if not data.startswith(XILINX_BIT_HEADER_PREFIX):
        raise BitstreamValidationError(
            "invalid_bitstream_header",
            "Missing Xilinx .bit header signature",
        )

    pos = len(XILINX_BIT_HEADER_PREFIX)
    tags: Dict[str, str] = {}
    data_length: Optional[int] = None
    payload_offset: Optional[int] = None

    while pos < len(data):
        key = chr(data[pos])
        pos += 1
        if key in ("a", "b", "c", "d"):
            if pos + 2 > len(data):
                raise BitstreamValidationError(
                    "invalid_bitstream_header", f"Truncated length for header field '{key}'"
                )
            field_len = struct.unpack(">H", data[pos : pos + 2])[0]
            pos += 2
            if pos + field_len > len(data):
                raise BitstreamValidationError(
                    "invalid_bitstream_header", f"Truncated value for header field '{key}'"
                )
            raw_val = data[pos : pos + field_len]
            pos += field_len
            tags[key] = raw_val.rstrip(b"\x00").decode("ascii", errors="replace").strip()
        elif key == "e":
            if pos + 4 > len(data):
                raise BitstreamValidationError(
                    "invalid_bitstream_header", "Truncated length for bitstream payload field 'e'"
                )
            data_length = struct.unpack(">I", data[pos : pos + 4])[0]
            pos += 4
            payload_offset = pos
            break
        else:
            raise BitstreamValidationError(
                "invalid_bitstream_header", f"Unexpected Xilinx .bit header field key '{key}'"
            )

    if data_length is None or payload_offset is None:
        raise BitstreamValidationError(
            "invalid_bitstream_header", "Missing bitstream payload field 'e'"
        )

    remaining = len(data) - payload_offset
    if remaining != data_length:
        raise BitstreamValidationError(
            "bitstream_length_mismatch",
            f"Header declares {data_length} payload bytes, but file contains {remaining} payload bytes",
        )

    if data_length == 0:
        raise BitstreamValidationError("empty_payload", "Bitstream payload length is zero")

    # Search for Xilinx sync word inside the first 512 bytes of payload (standard preamble)
    sync_rel = data[payload_offset : payload_offset + 512].find(XILINX_SYNC_WORD)
    if sync_rel == -1:
        raise BitstreamValidationError(
            "missing_sync_word",
            "Xilinx configuration sync word (0xAA995566) not found in bitstream preamble",
        )

    return {
        "design_info": tags.get("a"),
        "target_part": tags.get("b"),
        "build_date": tags.get("c"),
        "build_time": tags.get("d"),
        "data_length_bytes": data_length,
        "sync_word_offset": payload_offset + sync_rel,
    }


def validate_bitstream_file(
    raw_path: str | Path,
    allowed_dirs: Sequence[Path],
    *,
    expected_fpga_part: Optional[str] = None,
    expected_sha256: Optional[str] = None,
    max_bytes: int = DEFAULT_MAX_BITSTREAM_BYTES,
) -> BitstreamMetadata:
    """Validate path, size, SHA-256, Xilinx .bit header, sync word, and target part."""
    resolved = validate_safe_path(raw_path, allowed_dirs, must_exist=True)

    try:
        st = os.stat(resolved)
    except OSError as exc:
        raise BitstreamValidationError(
            "stat_failed", f"Unable to inspect bitstream file '{resolved.name}': {exc}"
        ) from exc

    if st.st_size <= 0:
        raise BitstreamValidationError(
            "empty_bitstream", f"Bitstream file is empty: {resolved.name}"
        )
    if st.st_size > max_bytes:
        raise BitstreamValidationError(
            "file_too_large",
            f"Bitstream size {st.st_size} bytes exceeds limit of {max_bytes} bytes",
        )

    sha256 = compute_sha256_file(resolved)
    if expected_sha256 is not None:
        exp = expected_sha256.strip().lower()
        if len(exp) != 64 or any(c not in "0123456789abcdef" for c in exp):
            raise BitstreamValidationError(
                "invalid_expected_sha256", "expected_sha256 must be a 64-character hex digest"
            )
        if not hmac.compare_digest(sha256, exp):
            raise BitstreamValidationError(
                "sha256_mismatch",
                f"SHA-256 mismatch: expected {exp}, computed {sha256}",
            )

    # Read header prefix + payload preamble for format check, verifying size consistency
    # against header field 'e' without unnecessarily duplicating huge payloads in memory.
    with resolved.open("rb") as fh:
        prefix = fh.read(min(st.st_size, 4096))

    header_info = _parse_xilinx_bit_header_from_prefix(prefix, total_size=st.st_size)

    target_part = header_info["target_part"]
    if expected_fpga_part is not None:
        if not target_part:
            raise BitstreamValidationError(
                "missing_target_part",
                f"Bitstream header omits target FPGA part; expected '{expected_fpga_part}'",
            )
        if target_part.lower() != expected_fpga_part.strip().lower():
            raise BitstreamValidationError(
                "fpga_part_mismatch",
                f"Bitstream targets '{target_part}', incompatible with board part '{expected_fpga_part}'",
            )

    return BitstreamMetadata(
        path=str(resolved),
        filename=resolved.name,
        size_bytes=st.st_size,
        sha256=sha256,
        design_info=header_info["design_info"],
        target_part=target_part,
        build_date=header_info["build_date"],
        build_time=header_info["build_time"],
        data_length_bytes=header_info["data_length_bytes"],
        sync_word_offset=header_info["sync_word_offset"],
    )


def _parse_xilinx_bit_header_from_prefix(prefix: bytes, total_size: int) -> Dict[str, object]:
    """Memory-efficient Xilinx .bit header check using the leading prefix and total file size."""
    if len(prefix) < len(XILINX_BIT_HEADER_PREFIX) + 5:
        raise BitstreamValidationError(
            "invalid_bitstream_header",
            "File is too short to be a valid Xilinx .bit file",
        )
    if not prefix.startswith(XILINX_BIT_HEADER_PREFIX):
        raise BitstreamValidationError(
            "invalid_bitstream_header",
            "Missing Xilinx .bit header signature",
        )

    pos = len(XILINX_BIT_HEADER_PREFIX)
    tags: Dict[str, str] = {}
    data_length: Optional[int] = None
    payload_offset: Optional[int] = None

    while pos < len(prefix):
        key = chr(prefix[pos])
        pos += 1
        if key in ("a", "b", "c", "d"):
            if pos + 2 > len(prefix):
                raise BitstreamValidationError(
                    "invalid_bitstream_header", f"Truncated length for header field '{key}'"
                )
            field_len = struct.unpack(">H", prefix[pos : pos + 2])[0]
            pos += 2
            if pos + field_len > len(prefix):
                raise BitstreamValidationError(
                    "invalid_bitstream_header", f"Truncated value for header field '{key}'"
                )
            tags[key] = prefix[pos : pos + field_len].rstrip(b"\x00").decode("ascii", errors="replace").strip()
            pos += field_len
        elif key == "e":
            if pos + 4 > len(prefix):
                raise BitstreamValidationError(
                    "invalid_bitstream_header", "Truncated length for bitstream payload field 'e'"
                )
            data_length = struct.unpack(">I", prefix[pos : pos + 4])[0]
            pos += 4
            payload_offset = pos
            break
        else:
            raise BitstreamValidationError(
                "invalid_bitstream_header", f"Unexpected Xilinx .bit header field key '{key}'"
            )

    if data_length is None or payload_offset is None:
        raise BitstreamValidationError(
            "invalid_bitstream_header", "Missing bitstream payload field 'e'"
        )

    remaining = total_size - payload_offset
    if remaining != data_length:
        raise BitstreamValidationError(
            "bitstream_length_mismatch",
            f"Header declares {data_length} payload bytes, but file contains {remaining} payload bytes",
        )
    if data_length == 0:
        raise BitstreamValidationError("empty_payload", "Bitstream payload length is zero")

    sync_rel = prefix[payload_offset : payload_offset + 512].find(XILINX_SYNC_WORD)
    if sync_rel == -1:
        raise BitstreamValidationError(
            "missing_sync_word",
            "Xilinx configuration sync word (0xAA995566) not found in bitstream preamble",
        )

    return {
        "design_info": tags.get("a"),
        "target_part": tags.get("b"),
        "build_date": tags.get("c"),
        "build_time": tags.get("d"),
        "data_length_bytes": data_length,
        "sync_word_offset": payload_offset + sync_rel,
    }


def _normalize_idcode_int(raw: Optional[str]) -> Optional[int]:
    if not raw or not str(raw).strip():
        return None
    s = str(raw).strip().lower()
    if s.startswith("0x"):
        s = s[2:]
    try:
        return int(s, 16)
    except ValueError:
        return None


def parse_ecp5_bit_header(prefix: bytes, tail: bytes, total_size: int) -> Dict[str, object]:
    """Parse Lattice ECP5 ``ecppack`` / Diamond ``.bit`` preamble, IDCODE, and termination.

    Verified against real ``ecppack 1.4-94-g8e1feb3`` outputs (both uncompressed and
    ``--compress``) for ``LFE5UM5G-45F-8CABGA381``:
      - Optional comment block: ``0xFF 0x00`` + NUL-separated ASCII metadata (e.g.
        ``Part: LFE5UM5G-45F-8CABGA381\\x00``) + ``0xFF`` padding
      - 2-byte preamble: ``0xBD 0xB3``
      - Dummy bytes (typically ``0xFF 0xFF 0xFF 0xFF``) + ``0x3B 00 00 00`` (``LSC_RESET_CRC``)
      - ``0xE2 00 00 00`` (``VERIFY_ID``) + 4-byte big-endian JTAG IDCODE (e.g. ``0x81112043``)
      - Trailing ``0x5E 00 00 00`` (``LSC_PROG_DONE``) before final ``0xFF`` padding
    """
    if prefix.startswith(XILINX_BIT_HEADER_PREFIX):
        raise BitstreamValidationError(
            "invalid_bitstream_header",
            "File has a Xilinx .bit header and is not compatible with Lattice ECP5 boards",
        )
    if total_size < ECP5_MIN_BITSTREAM_BYTES:
        raise BitstreamValidationError(
            "invalid_bitstream_header",
            f"File is too short ({total_size} bytes) to be a valid Lattice ECP5 .bit bitstream",
        )

    part_comment: Optional[str] = None
    comments: List[str] = []
    if prefix.startswith(b"\xff\x00"):
        end_hdr = prefix.find(b"\x00\xff", 2)
        if end_hdr != -1:
            raw_hdr = prefix[2:end_hdr]
            for chunk in raw_hdr.split(b"\x00"):
                txt = chunk.decode("ascii", errors="replace").strip()
                if not txt:
                    continue
                comments.append(txt)
                if txt.lower().startswith("part:"):
                    part_comment = txt.split(":", 1)[1].strip() or None

    preamble_offset = prefix.find(ECP5_PREAMBLE, 0, min(len(prefix), 4096))
    if preamble_offset == -1:
        raise BitstreamValidationError(
            "missing_sync_word",
            "Lattice ECP5 preamble (0xBDB3) not found in bitstream header",
        )

    cmd_window = prefix[preamble_offset + 2 : preamble_offset + 514]
    verify_idx = cmd_window.find(ECP5_VERIFY_ID_CMD)
    if verify_idx == -1 or verify_idx + 8 > len(cmd_window):
        raise BitstreamValidationError(
            "invalid_bitstream_header",
            "Lattice ECP5 VERIFY_ID (0xE2000000) command and IDCODE not found after preamble",
        )
    idcode_int = struct.unpack(">I", cmd_window[verify_idx + 4 : verify_idx + 8])[0]
    idcode_hex = f"0x{idcode_int:08x}"
    if idcode_int == 0 or idcode_int == 0xFFFFFFFF:
        raise BitstreamValidationError(
            "invalid_bitstream_header",
            f"Invalid Lattice ECP5 IDCODE '{idcode_hex}' in VERIFY_ID command",
        )

    # Confirm an expected ECP5 bitstream programming command appears right after VERIFY_ID
    # (0x46 LSC_INIT_ADDRESS, 0x82 LSC_PROG_INCR_RTI, 0xB8 LSC_PROG_INCR_CMP, 0x02 COMP_DIC).
    after_id = cmd_window[verify_idx + 8 : verify_idx + 128]
    has_init = b"\x46\x00\x00\x00" in after_id
    has_comp = b"\x02\x00\x00\x00" in after_id or b"\xb8" in after_id
    has_incr = b"\x82" in after_id
    if not (has_init or has_comp or has_incr):
        raise BitstreamValidationError(
            "invalid_bitstream_header",
            "Malformed Lattice ECP5 command stream after VERIFY_ID",
        )

    if ECP5_PROG_DONE_CMD not in tail:
        raise BitstreamValidationError(
            "invalid_bitstream_header",
            "Lattice ECP5 bitstream is missing trailing LSC_PROG_DONE (0x5E000000) command (file may be truncated)",
        )

    inferred_part = ECP5_IDCODE_TO_PART.get(idcode_int)
    target_part = part_comment or inferred_part
    return {
        "design_info": "; ".join(comments) if comments else None,
        "target_part": target_part,
        "idcode_int": idcode_int,
        "idcode_hex": idcode_hex,
        "inferred_part": inferred_part,
        "part_comment": part_comment,
        "compressed": bool(b"\x02\x00\x00\x00" in after_id),
        "sync_word_offset": preamble_offset,
    }


def validate_ecp5_bitstream_file(
    raw_path: str | Path,
    allowed_dirs: Sequence[Path],
    *,
    expected_fpga_part: Optional[str] = None,
    expected_jtag_idcode: Optional[str] = None,
    expected_sha256: Optional[str] = None,
    max_bytes: int = DEFAULT_MAX_BITSTREAM_BYTES,
    allowed_extensions: Iterable[str] = (".bit",),
) -> BitstreamMetadata:
    """Validate path, size, SHA-256, ECP5 preamble/IDCODE/DONE marker, and device compatibility."""
    resolved = validate_safe_path(
        raw_path,
        allowed_dirs,
        allowed_extensions=allowed_extensions,
        must_exist=True,
    )

    try:
        st = os.stat(resolved)
    except OSError as exc:
        raise BitstreamValidationError(
            "stat_failed", f"Unable to inspect bitstream file '{resolved.name}': {exc}"
        ) from exc

    if st.st_size <= 0:
        raise BitstreamValidationError(
            "empty_bitstream", f"Bitstream file is empty: {resolved.name}"
        )
    if st.st_size > max_bytes:
        raise BitstreamValidationError(
            "file_too_large",
            f"Bitstream size {st.st_size} bytes exceeds limit of {max_bytes} bytes",
        )

    sha256 = compute_sha256_file(resolved)
    if expected_sha256 is not None:
        exp = expected_sha256.strip().lower()
        if len(exp) != 64 or any(c not in "0123456789abcdef" for c in exp):
            raise BitstreamValidationError(
                "invalid_expected_sha256", "expected_sha256 must be a 64-character hex digest"
            )
        if not hmac.compare_digest(sha256, exp):
            raise BitstreamValidationError(
                "sha256_mismatch",
                f"SHA-256 mismatch: expected {exp}, computed {sha256}",
            )

    with resolved.open("rb") as fh:
        prefix = fh.read(min(st.st_size, 4096))
        if st.st_size > 128:
            fh.seek(st.st_size - 128)
            tail = fh.read(128)
        else:
            tail = prefix

    hdr = parse_ecp5_bit_header(prefix, tail, total_size=st.st_size)

    exp_id_int = _normalize_idcode_int(expected_jtag_idcode)
    if exp_id_int is not None and hdr["idcode_int"] != exp_id_int:
        det_part = hdr["inferred_part"] or hdr["idcode_hex"]
        raise BitstreamValidationError(
            "fpga_part_mismatch",
            f"ECP5 bitstream IDCODE {hdr['idcode_hex']} ({det_part}) does not match "
            f"expected board IDCODE 0x{exp_id_int:08x} ({expected_fpga_part or 'target'})",
        )

    if expected_fpga_part is not None:
        exp_part_l = expected_fpga_part.strip().lower()
        part_comment = hdr["part_comment"]
        inferred_part = hdr["inferred_part"]
        if part_comment:
            pc_l = part_comment.lower()
            if pc_l != exp_part_l and not pc_l.startswith(exp_part_l + "-"):
                raise BitstreamValidationError(
                    "fpga_part_mismatch",
                    f"Bitstream header Part '{part_comment}' is incompatible with board part '{expected_fpga_part}'",
                )
        if exp_id_int is None:
            if inferred_part and inferred_part.lower() != exp_part_l:
                raise BitstreamValidationError(
                    "fpga_part_mismatch",
                    f"Bitstream IDCODE {hdr['idcode_hex']} targets '{inferred_part}', "
                    f"incompatible with board part '{expected_fpga_part}'",
                )
            if not part_comment and not inferred_part:
                raise BitstreamValidationError(
                    "missing_target_part",
                    f"ECP5 bitstream omits recognizable Part/IDCODE for '{expected_fpga_part}'",
                )

    return BitstreamMetadata(
        path=str(resolved),
        filename=resolved.name,
        size_bytes=st.st_size,
        sha256=sha256,
        design_info=hdr["design_info"],
        target_part=hdr["target_part"] or expected_fpga_part,
        build_date=None,
        build_time=None,
        data_length_bytes=st.st_size,
        sync_word_offset=int(hdr["sync_word_offset"]),
        bitstream_format="lattice_ecp5_bit",
        jtag_idcode=str(hdr["idcode_hex"]),
        compressed=bool(hdr["compressed"]),
    )


def parse_forgefpga_bin_header(data: bytes) -> Dict[str, object]:
    """Validate a Renesas ForgeFPGA SLG47910V ``.bin`` configuration image.

    Verified byte-for-byte across 5 official ``vicharak-in/shrike`` SLG47910V
    bitstreams (``led_blink.bin``, ``v1_4/led_blink.bin``, ``v1_4/blink_all.bin``,
    ``breathing_led.bin``, ``counter_4bit.bin``):
      - Fixed total length: ``46,408`` bytes
      - Leading ``1,280`` bytes (``0x0000..0x04FF``): ``0x00`` padding
      - Sync header at offset ``1,280``: ``0xAA 0x22 0xFF 0x11``
      - Footer signature at offset ``46,349``: ``0x55 0x00 0xD5 0x00 0xFF 0x00 0xFF 0x00 0xAA 0x00 0x2A``
      - Non-empty configuration payload between offsets ``1,320`` and ``46,349``
    """
    if data.startswith(XILINX_BIT_HEADER_PREFIX):
        raise BitstreamValidationError(
            "invalid_bitstream_header",
            "File has a Xilinx .bit header and is not compatible with Renesas ForgeFPGA (Shrike-lite)",
        )
    if ECP5_PREAMBLE in data[:4096] and ECP5_VERIFY_ID_CMD in data[:4096]:
        raise BitstreamValidationError(
            "invalid_bitstream_header",
            "File appears to be a Lattice ECP5 bitstream and is not compatible with Renesas ForgeFPGA (Shrike-lite)",
        )
    if len(data) != FORGEFPGA_SLG47910_SIZE_BYTES:
        raise BitstreamValidationError(
            "invalid_bitstream_size",
            f"ForgeFPGA SLG47910V bitstream must be exactly {FORGEFPGA_SLG47910_SIZE_BYTES} bytes (got {len(data)} bytes)",
        )
    if data[:FORGEFPGA_SLG47910_ZERO_PREFIX_LEN] != b"\x00" * FORGEFPGA_SLG47910_ZERO_PREFIX_LEN:
        raise BitstreamValidationError(
            "invalid_bitstream_header",
            "ForgeFPGA SLG47910V bitstream is missing expected 1,280-byte zero preamble",
        )
    sync_end = FORGEFPGA_SLG47910_ZERO_PREFIX_LEN + len(FORGEFPGA_SLG47910_SYNC_MAGIC)
    if data[FORGEFPGA_SLG47910_ZERO_PREFIX_LEN:sync_end] != FORGEFPGA_SLG47910_SYNC_MAGIC:
        raise BitstreamValidationError(
            "missing_sync_word",
            "ForgeFPGA SLG47910V sync word (0xAA22FF11) not found at offset 1280",
        )
    tail_end = FORGEFPGA_SLG47910_TAIL_OFFSET + len(FORGEFPGA_SLG47910_TAIL_MAGIC)
    if data[FORGEFPGA_SLG47910_TAIL_OFFSET:tail_end] != FORGEFPGA_SLG47910_TAIL_MAGIC:
        raise BitstreamValidationError(
            "invalid_bitstream_header",
            "ForgeFPGA SLG47910V bitstream is missing expected termination signature (file may be corrupted or truncated)",
        )
    payload_region = data[1320:FORGEFPGA_SLG47910_TAIL_OFFSET]
    if not any(payload_region):
        raise BitstreamValidationError(
            "empty_payload",
            "ForgeFPGA SLG47910V bitstream configuration payload is all zeros",
        )
    return {
        "target_part": "SLG47910V",
        "data_length_bytes": len(data),
        "sync_word_offset": FORGEFPGA_SLG47910_ZERO_PREFIX_LEN,
    }


def validate_forgefpga_bitstream_file(
    raw_path: str | Path,
    allowed_dirs: Sequence[Path],
    *,
    expected_fpga_part: Optional[str] = "SLG47910V",
    expected_sha256: Optional[str] = None,
    max_bytes: int = DEFAULT_MAX_BITSTREAM_BYTES,
    allowed_extensions: Iterable[str] = (".bin",),
) -> BitstreamMetadata:
    """Validate path, extension, size, SHA-256, and SLG47910V ForgeFPGA .bin structure."""
    resolved = validate_safe_path(
        raw_path,
        allowed_dirs,
        allowed_extensions=allowed_extensions,
        must_exist=True,
    )
    try:
        st = os.stat(resolved)
    except OSError as exc:
        raise BitstreamValidationError(
            "stat_failed", f"Unable to inspect bitstream file '{resolved.name}': {exc}"
        ) from exc
    if st.st_size <= 0:
        raise BitstreamValidationError(
            "empty_bitstream", f"Bitstream file is empty: {resolved.name}"
        )
    if st.st_size > max_bytes:
        raise BitstreamValidationError(
            "file_too_large",
            f"Bitstream size {st.st_size} bytes exceeds limit of {max_bytes} bytes",
        )
    sha256 = compute_sha256_file(resolved)
    if expected_sha256 is not None:
        exp = expected_sha256.strip().lower()
        if len(exp) != 64 or any(c not in "0123456789abcdef" for c in exp):
            raise BitstreamValidationError(
                "invalid_expected_sha256", "expected_sha256 must be a 64-character hex digest"
            )
        if not hmac.compare_digest(sha256, exp):
            raise BitstreamValidationError(
                "sha256_mismatch",
                f"SHA-256 mismatch: expected {exp}, computed {sha256}",
            )
    if st.st_size != FORGEFPGA_SLG47910_SIZE_BYTES:
        raise BitstreamValidationError(
            "invalid_bitstream_size",
            f"ForgeFPGA SLG47910V bitstream must be exactly {FORGEFPGA_SLG47910_SIZE_BYTES} bytes (got {st.st_size} bytes)",
        )
    data = resolved.read_bytes()
    hdr = parse_forgefpga_bin_header(data)
    if expected_fpga_part and expected_fpga_part.strip().lower() not in ("slg47910v", "slg47910"):
        raise BitstreamValidationError(
            "fpga_part_mismatch",
            f"ForgeFPGA SLG47910V bitstream is incompatible with board part '{expected_fpga_part}'",
        )
    return BitstreamMetadata(
        path=str(resolved),
        filename=resolved.name,
        size_bytes=st.st_size,
        sha256=sha256,
        design_info="Renesas ForgeFPGA SLG47910V (Shrike-lite)",
        target_part=expected_fpga_part or "SLG47910V",
        build_date=None,
        build_time=None,
        data_length_bytes=int(hdr["data_length_bytes"]),
        sync_word_offset=int(hdr["sync_word_offset"]),
        bitstream_format="forgefpga_slg47910_bin",
        jtag_idcode=None,
        compressed=None,
    )


ICE40_SYNC_WORD = b"\x7e\xaa\x99\x7e"
ICE40_WAKEUP_TAIL = b"\x01\x06\x00"
ICE40_SPECIAL_CMD = 0x01
ICE40_SUBCMD_CRAM_DATA = 0x01
ICE40_SUBCMD_BRAM_DATA = 0x03
ICE40_SUBCMD_CRC_RESET = 0x05
ICE40_SUBCMD_WAKEUP = 0x06
ICE40_SUBCMD_REBOOT = 0x08
ICE40_FREQ_CMD = 0x51
ICE40_CRC_CMD = 0x22
ICE40_PREAMBLE_MAX_BYTES = 64
ICE40_UP5K_MIN_BYTES = 100_000
ICE40_UP5K_MAX_BYTES = 120_000


def crc16_ccitt_ice40(data: bytes, init: int = 0xFFFF) -> int:
    """Compute big-endian CRC-16-CCITT (poly 0x1021, init 0xFFFF) used by iCE40 bitstreams."""
    crc = init & 0xFFFF
    for byte in data:
        crc ^= byte << 8
        for _ in range(8):
            if crc & 0x8000:
                crc = ((crc << 1) ^ 0x1021) & 0xFFFF
            else:
                crc = (crc << 1) & 0xFFFF
    return crc


def _parse_ice40_preamble(data: bytes, sync_off: int) -> Tuple[bool, Optional[int]]:
    """Token-parse iCE40 preamble commands after the sync word using lower-nibble payload lengths.

    Stops at the start of bulk CRAM/BRAM data (0x01 0x01 / 0x01 0x03), CRC check (0x22),
    wakeup (0x01 0x06), reboot (0x01 0x08), or the preamble scan limit.
    Rejects duplicate CRC-reset (0x01 0x05) commands fail-closed.
    """
    pos = sync_off + len(ICE40_SYNC_WORD)
    trailer_limit = len(data) - 6
    preamble_limit = min(trailer_limit, pos + ICE40_PREAMBLE_MAX_BYTES)
    saw_cram_header = False
    crc_reset_offsets: list[int] = []

    while pos < preamble_limit:
        cmd = data[pos]
        payload_len = cmd & 0x0F
        payload_start = pos + 1
        payload_end = payload_start + payload_len
        if payload_end > trailer_limit:
            raise BitstreamValidationError(
                "invalid_bitstream_header",
                f"Truncated iCE40 preamble command 0x{cmd:02x} at offset 0x{pos:x}",
            )
        if cmd == ICE40_FREQ_CMD and payload_len == 1 and data[payload_start] == 0x00:
            saw_cram_header = True
        elif cmd == ICE40_CRC_CMD:
            break
        elif cmd == ICE40_SPECIAL_CMD and payload_len == 1:
            subcmd = data[payload_start]
            if subcmd == ICE40_SUBCMD_CRC_RESET:
                crc_reset_offsets.append(pos)
                if len(crc_reset_offsets) > 1:
                    raise BitstreamValidationError(
                        "invalid_bitstream_crc",
                        "iCE40 .bin contains duplicate CRC reset command (0x0105) in preamble",
                    )
            elif subcmd in (
                ICE40_SUBCMD_CRAM_DATA,
                ICE40_SUBCMD_BRAM_DATA,
                ICE40_SUBCMD_WAKEUP,
                ICE40_SUBCMD_REBOOT,
            ):
                break
        pos = payload_end

    return saw_cram_header, (crc_reset_offsets[0] if crc_reset_offsets else None)


def parse_ice40_bin_header(data: bytes) -> Dict[str, object]:
    """Validate structure and CRC-16-CCITT of an icepack-generated iCE40UP5K ``.bin`` bitstream."""
    total_size = len(data)
    if total_size == 0:
        raise BitstreamValidationError("empty_bitstream", "Bitstream file is empty")
    if data[:4] == b"\x00\x00\x00\x00" and total_size == 46408:
        raise BitstreamValidationError(
            "invalid_bitstream_header",
            "File appears to be a Renesas ForgeFPGA SLG47910V bitstream, not an iCE40UP5K .bin",
        )
    if data[:2] == b"\xff\x00" and b"Part:" in data[:128]:
        raise BitstreamValidationError(
            "invalid_bitstream_header",
            "File appears to be a Lattice ECP5 .bit bitstream, not an iCE40UP5K .bin",
        )
    if b"\xaa\x99\x55\x66" in data[:256]:
        raise BitstreamValidationError(
            "invalid_bitstream_header",
            "File appears to be a Xilinx bitstream, not an iCE40UP5K .bin",
        )
    if total_size < ICE40_UP5K_MIN_BYTES or total_size > ICE40_UP5K_MAX_BYTES:
        raise BitstreamValidationError(
            "invalid_bitstream_size",
            f"iCE40UP5K .bin size must be between {ICE40_UP5K_MIN_BYTES} and {ICE40_UP5K_MAX_BYTES} bytes (got {total_size})",
        )
    sync_off = data.find(ICE40_SYNC_WORD, 0, min(total_size, 4096))
    if sync_off < 0:
        raise BitstreamValidationError(
            "missing_sync_word",
            "iCE40 preamble sync word (0x7EAA997E) not found in bitstream header",
        )
    if not data.endswith(ICE40_WAKEUP_TAIL):
        raise BitstreamValidationError(
            "invalid_bitstream_header",
            "iCE40 .bin is missing expected wakeup trailer (0x010600)",
        )
    saw_cram_header, rst_off = _parse_ice40_preamble(data, sync_off)
    if not saw_cram_header:
        raise BitstreamValidationError(
            "invalid_bitstream_header",
            "Missing iCE40 CRAM command header after sync word",
        )
    if rst_off is None:
        raise BitstreamValidationError(
            "invalid_bitstream_crc",
            "iCE40 .bin is missing CRC reset command (0x0105) in preamble",
        )
    if total_size < rst_off + 8 or data[-6] != ICE40_CRC_CMD:
        raise BitstreamValidationError(
            "invalid_bitstream_crc",
            "iCE40 .bin is missing CRC-16 check command (0x22) before wakeup trailer",
        )
    stored_crc = int.from_bytes(data[-5:-3], "big")
    # Include payload and 0x22 command byte; exclude the 2 stored CRC bytes and 0x010600 tail.
    calc_crc = crc16_ccitt_ice40(data[rst_off + 2 : -5])
    if calc_crc != stored_crc:
        raise BitstreamValidationError(
            "bitstream_crc_mismatch",
            f"iCE40 .bin CRC-16-CCITT mismatch (stored 0x{stored_crc:04x}, calculated 0x{calc_crc:04x})",
        )
    return {
        "sync_word_offset": sync_off,
        "data_length_bytes": total_size - sync_off,
        "crc_reset_offset": rst_off,
        "crc16_ccitt": stored_crc,
    }


def validate_ice40_bitstream_file(
    raw_path: str | Path,
    allowed_dirs: Sequence[Path],
    *,
    expected_fpga_part: Optional[str] = None,
    expected_sha256: Optional[str] = None,
    max_bytes: int = DEFAULT_MAX_BITSTREAM_BYTES,
    allowed_extensions: Sequence[str] = (".bin",),
) -> BitstreamMetadata:
    """Validate an iCE40UP5K ``.bin`` bitstream safely before volatile CRAM loading."""
    resolved = validate_safe_path(raw_path, allowed_dirs, allowed_extensions=allowed_extensions)
    exts = tuple(e.lower() for e in allowed_extensions)
    if resolved.suffix.lower() not in exts:
        raise BitstreamValidationError(
            "invalid_extension",
            f"Unsupported bitstream extension '{resolved.suffix}'. Allowed: {', '.join(exts)}",
        )
    st = resolved.stat()
    if st.st_size == 0:
        raise BitstreamValidationError("empty_bitstream", "Bitstream file is empty")
    if st.st_size > max_bytes:
        raise BitstreamValidationError(
            "bitstream_too_large",
            f"Bitstream exceeds maximum allowed size ({st.st_size} > {max_bytes} bytes)",
        )
    sha256 = compute_sha256_file(resolved)
    if expected_sha256 is not None:
        exp = expected_sha256.strip().lower()
        if not exp or sha256 != exp:
            raise BitstreamValidationError(
                "sha256_mismatch",
                f"Bitstream SHA-256 mismatch (expected {exp or 'empty'}, got {sha256})",
            )
    data = resolved.read_bytes()
    hdr = parse_ice40_bin_header(data)
    if expected_fpga_part and expected_fpga_part.strip().lower() not in (
        "ice40up5k",
        "ice40up5k-uwg30",
        "ice5up5k-wlcsp30",
        "up5k",
    ):
        raise BitstreamValidationError(
            "fpga_part_mismatch",
            f"iCE40UP5K bitstream is incompatible with board part '{expected_fpga_part}'",
        )
    return BitstreamMetadata(
        path=str(resolved),
        filename=resolved.name,
        size_bytes=st.st_size,
        sha256=sha256,
        design_info="Lattice iCE40UP5K (icepack CRAM .bin)",
        target_part=expected_fpga_part or "iCE40UP5K-UWG30",
        build_date=None,
        build_time=None,
        data_length_bytes=int(hdr["data_length_bytes"]),
        sync_word_offset=int(hdr["sync_word_offset"]),
        bitstream_format="lattice_ice40up5k_bin",
        jtag_idcode=None,
        compressed=False,
    )


def _extract_ascii_part_match(data: bytes, expected_part: str) -> Optional[str]:
    """Scan a binary header slice for a Cyclone V part string (e.g. '5CSXFC6D6')."""
    head = data[:65536].upper()
    exp_u = expected_part.strip().upper()
    exp_short = exp_u.split("F")[0] + "F" if "F" in exp_u and len(exp_u) > 9 else exp_u
    # Match exact base part (e.g. 5CSXFC6D6) first.
    import re as _re
    m_parts = _re.findall(rb"5C[A-Z0-9]{6,10}", head)
    if not m_parts:
        return None
    found_strs = [p.decode("ascii", errors="ignore") for p in m_parts]
    if any(exp_u.startswith(fs[:9]) or fs.startswith(exp_u[:9]) or fs.startswith(exp_short[:9]) for fs in found_strs):
        return found_strs[0]
    return found_strs[0]


def validate_intel_cyclonev_sof(
    raw_path: str | Path,
    allowed_dirs: Sequence[Path],
    *,
    expected_fpga_part: Optional[str] = "5CSXFC6D6F31C6",
    expected_jtag_idcode: Optional[str] = "0x02D020DD",
    expected_sha256: Optional[str] = None,
    max_bytes: int = DEFAULT_MAX_BITSTREAM_BYTES,
) -> BitstreamMetadata:
    """Validate an Intel/Altera Cyclone V SRAM Object File (.sof) without executing Quartus."""
    safe_path = validate_safe_path(raw_path, allowed_dirs, allowed_extensions=(".sof",))
    size = safe_path.stat().st_size
    if size < INTEL_MIN_SOF_BYTES:
        raise BitstreamValidationError("invalid_sof_size", f"SOF file too small ({size} bytes)")
    if size > max_bytes:
        raise BitstreamValidationError("bitstream_too_large", f"SOF file exceeds maximum allowed size ({max_bytes} bytes)")
    data = safe_path.read_bytes()
    if not data.startswith(INTEL_SOF_MAGIC):
        raise BitstreamValidationError("invalid_sof_header", "Missing Intel/Altera SOF magic header ('SOF\\x00')")
    sha = compute_sha256_bytes(data)
    if expected_sha256:
        exp_sha = expected_sha256.strip().lower()
        if not hmac.compare_digest(sha, exp_sha):
            raise BitstreamValidationError("sha256_mismatch", f"SHA-256 mismatch: expected {exp_sha}, got {sha}")
    found_part = _extract_ascii_part_match(data, expected_fpga_part or "5CSXFC6D6F31C6")
    if expected_fpga_part and found_part is not None:
        exp_prefix = expected_fpga_part.strip().upper()[:9]
        if not found_part.upper().startswith(exp_prefix):
            raise BitstreamValidationError(
                "part_mismatch",
                f"SOF target part '{found_part}' does not match expected '{expected_fpga_part}'",
            )
    return BitstreamMetadata(
        path=str(safe_path),
        filename=safe_path.name,
        size_bytes=size,
        sha256=sha,
        design_info=None,
        target_part=found_part or expected_fpga_part,
        build_date=None,
        build_time=None,
        data_length_bytes=size - 4,
        sync_word_offset=0,
        bitstream_format="intel_cyclonev_sof",
        jtag_idcode=expected_jtag_idcode,
        compressed=None,
    )


def validate_intel_cyclonev_rbf(
    raw_path: str | Path,
    allowed_dirs: Sequence[Path],
    *,
    expected_fpga_part: Optional[str] = "5CSXFC6D6F31C6",
    expected_jtag_idcode: Optional[str] = "0x02D020DD",
    expected_sha256: Optional[str] = None,
    max_bytes: int = DEFAULT_MAX_BITSTREAM_BYTES,
) -> BitstreamMetadata:
    """Validate an Intel/Altera Cyclone V Raw Binary File (.rbf) offline."""
    safe_path = validate_safe_path(raw_path, allowed_dirs, allowed_extensions=(".rbf",))
    size = safe_path.stat().st_size
    if size < INTEL_MIN_RBF_BYTES:
        raise BitstreamValidationError("invalid_rbf_size", f"RBF file too small ({size} bytes)")
    if size > max_bytes:
        raise BitstreamValidationError("bitstream_too_large", f"RBF file exceeds maximum allowed size ({max_bytes} bytes)")
    data = safe_path.read_bytes()
    if all(b == 0x00 for b in data[:512]) or all(b == 0xFF for b in data[:512]):
        raise BitstreamValidationError("invalid_rbf_content", "RBF header is blank/all-zero or all-0xFF")
    sha = compute_sha256_bytes(data)
    if expected_sha256:
        exp_sha = expected_sha256.strip().lower()
        if not hmac.compare_digest(sha, exp_sha):
            raise BitstreamValidationError("sha256_mismatch", f"SHA-256 mismatch: expected {exp_sha}, got {sha}")
    return BitstreamMetadata(
        path=str(safe_path),
        filename=safe_path.name,
        size_bytes=size,
        sha256=sha,
        design_info=None,
        target_part=expected_fpga_part,
        build_date=None,
        build_time=None,
        data_length_bytes=size,
        sync_word_offset=0,
        bitstream_format="intel_cyclonev_rbf",
        jtag_idcode=expected_jtag_idcode,
        compressed=None,
    )


def validate_intel_cyclonev_bitstream(
    raw_path: str | Path,
    allowed_dirs: Sequence[Path],
    *,
    expected_fpga_part: Optional[str] = "5CSXFC6D6F31C6",
    expected_jtag_idcode: Optional[str] = "0x02D020DD",
    expected_sha256: Optional[str] = None,
    max_bytes: int = DEFAULT_MAX_BITSTREAM_BYTES,
    allowed_extensions: Iterable[str] = (".sof", ".rbf"),
) -> BitstreamMetadata:
    """Validate Intel Cyclone V volatile SRAM images (.sof / .rbf); reject flash formats."""
    ext = Path(str(raw_path)).suffix.lower()
    if ext in INTEL_FORBIDDEN_FLASH_EXTENSIONS:
        raise BitstreamValidationError(
            "forbidden_flash_format",
            f"Non-volatile Intel flash format '{ext}' is forbidden; only volatile .sof/.rbf SRAM images are allowed",
        )
    allowed_l = {e.lower() for e in allowed_extensions}
    if ext not in allowed_l:
        raise BitstreamValidationError(
            "invalid_extension",
            f"Disallowed extension '{ext}'; expected one of {sorted(allowed_l)}",
        )
    if ext == ".sof":
        return validate_intel_cyclonev_sof(
            raw_path, allowed_dirs,
            expected_fpga_part=expected_fpga_part,
            expected_jtag_idcode=expected_jtag_idcode,
            expected_sha256=expected_sha256,
            max_bytes=max_bytes,
        )
    return validate_intel_cyclonev_rbf(
        raw_path, allowed_dirs,
        expected_fpga_part=expected_fpga_part,
        expected_jtag_idcode=expected_jtag_idcode,
        expected_sha256=expected_sha256,
        max_bytes=max_bytes,
    )


BITSTREAM_VALIDATORS: Dict[str, Callable[..., BitstreamMetadata]] = {
    "xilinx_7series_bit": validate_bitstream_file,
    "lattice_ecp5_bit": validate_ecp5_bitstream_file,
    "forgefpga_slg47910_bin": validate_forgefpga_bitstream_file,
    "lattice_ice40up5k_bin": validate_ice40_bitstream_file,
    "intel_cyclonev_sof": validate_intel_cyclonev_bitstream,
}


def primary_bitstream_extension(board_profile=None) -> str:
    exts = getattr(board_profile, "allowed_extensions", None) or DEFAULT_ALLOWED_EXTENSIONS
    return str(exts[0]).lower()


def validate_bitstream_for_board(
    raw_path: str | Path,
    allowed_dirs: Sequence[Path],
    *,
    board_profile=None,
    expected_fpga_part: Optional[str] = None,
    expected_sha256: Optional[str] = None,
    max_bytes: int = DEFAULT_MAX_BITSTREAM_BYTES,
) -> BitstreamMetadata:
    """Dispatch bitstream validation to the board-family validator for ``board_profile``."""
    validator_key = getattr(board_profile, "bitstream_validator", "xilinx_7series_bit") if board_profile else "xilinx_7series_bit"
    validator = BITSTREAM_VALIDATORS.get(validator_key)
    if validator is None:
        raise BitstreamValidationError(
            "unsupported_bitstream_validator",
            f"No bitstream validator implemented for format '{validator_key}'",
        )
    part = expected_fpga_part if expected_fpga_part is not None else (getattr(board_profile, "fpga_part", None) if board_profile else None)
    if validator_key == "lattice_ecp5_bit":
        return validate_ecp5_bitstream_file(
            raw_path,
            allowed_dirs,
            expected_fpga_part=part,
            expected_jtag_idcode=getattr(board_profile, "jtag_idcode", None),
            expected_sha256=expected_sha256,
            max_bytes=max_bytes,
            allowed_extensions=getattr(board_profile, "allowed_extensions", (".bit",)),
        )
    if validator_key == "forgefpga_slg47910_bin":
        return validate_forgefpga_bitstream_file(
            raw_path,
            allowed_dirs,
            expected_fpga_part=part,
            expected_sha256=expected_sha256,
            max_bytes=max_bytes,
            allowed_extensions=getattr(board_profile, "allowed_extensions", (".bin",)),
        )
    if validator_key == "lattice_ice40up5k_bin":
        return validate_ice40_bitstream_file(
            raw_path,
            allowed_dirs,
            expected_fpga_part=part,
            expected_sha256=expected_sha256,
            max_bytes=max_bytes,
            allowed_extensions=getattr(board_profile, "allowed_extensions", (".bin",)),
        )
    if validator_key == "intel_cyclonev_sof":
        return validate_intel_cyclonev_bitstream(
            raw_path,
            allowed_dirs,
            expected_fpga_part=part,
            expected_jtag_idcode=getattr(board_profile, "jtag_idcode", "0x02D020DD"),
            expected_sha256=expected_sha256,
            max_bytes=max_bytes,
            allowed_extensions=getattr(board_profile, "allowed_extensions", (".sof", ".rbf")),
        )
    return validate_bitstream_file(
        raw_path,
        allowed_dirs,
        expected_fpga_part=part,
        expected_sha256=expected_sha256,
        max_bytes=max_bytes,
    )
