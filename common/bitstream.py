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
from typing import Dict, Iterable, List, Optional, Sequence

XILINX_BIT_HEADER_PREFIX = bytes.fromhex("00090ff00ff00ff00ff0000001")
XILINX_SYNC_WORD = b"\xaa\x99\x55\x66"
DEFAULT_MAX_BITSTREAM_BYTES = 64 * 1024 * 1024  # 64 MiB generous upper bound for 7-series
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
