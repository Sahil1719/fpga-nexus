"""M23 unit tests for iCE40UP5K token-aware preamble parsing and CRC-16-CCITT validation."""

from __future__ import annotations

import hashlib
import tempfile
import unittest
from pathlib import Path

from common.bitstream import (
    BitstreamValidationError,
    crc16_ccitt_ice40,
    parse_ice40_bin_header,
    validate_bitstream_for_board,
    validate_ice40_bitstream_file,
)
from common.boards import get_board_profile

REPO_ROOT = Path(__file__).resolve().parent.parent
MDP_BLINK_DIR = REPO_ROOT / "projects" / "ice40up5k_mdp_blink"
KNOWN_GOOD_BINS = (
    ("u3_led_blink.bin", 0xB01A),
    ("u3_d13_sos_v2.bin", 0x8B45),
    ("u1_dsi_hello.bin", 0x4D4A),
)
ECP5_BLINK_BIT = REPO_ROOT / "projects" / "ecp5_versa_blink" / "versa_blink.bit"
PYNQ_BLINK_BIT = REPO_ROOT / "projects" / "pynq_blink" / "nexus_blink.bit"
SHRIKE_BLINK_BIN = REPO_ROOT / "projects" / "shrike_lite_blink" / "led_blink.bin"


def _resign_ice40_crc(buf: bytearray, rst_off: int) -> bytes:
    crc = crc16_ccitt_ice40(bytes(buf[rst_off + 2 : -5]))
    buf[-5:-3] = crc.to_bytes(2, "big")
    return bytes(buf)


class TestM23Ice40Crc16Validation(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.mdp_profile = get_board_profile("lattice_ice40up5k_mdp")

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_crc16_ccitt_standard_vector(self) -> None:
        self.assertEqual(crc16_ccitt_ice40(b"123456789"), 0x29B1)
        self.assertEqual(crc16_ccitt_ice40(b""), 0xFFFF)

    def test_all_three_known_good_mdp_bitstreams_pass(self) -> None:
        for filename, expected_crc in KNOWN_GOOD_BINS:
            path = MDP_BLINK_DIR / filename
            with self.subTest(bitstream=filename):
                raw = path.read_bytes()
                hdr = parse_ice40_bin_header(raw)
                self.assertEqual(hdr["sync_word_offset"], 4)
                self.assertEqual(hdr["crc_reset_offset"], 10)
                self.assertEqual(hdr["crc16_ccitt"], expected_crc)
                meta = validate_bitstream_for_board(
                    path,
                    (REPO_ROOT / "projects",),
                    board_profile=self.mdp_profile,
                    expected_sha256=hashlib.sha256(raw).hexdigest(),
                )
                self.assertEqual(meta.bitstream_format, "lattice_ice40up5k_bin")
                self.assertEqual(meta.size_bytes, 104090)

    def test_optional_presync_headers_remain_supported(self) -> None:
        raw = (MDP_BLINK_DIR / "u3_led_blink.bin").read_bytes()
        comment_hdr = b"\xff\x00Lattice iCE40UP5K-MDP comment header\x00\xff"
        with_comment = comment_hdr + raw[4:]
        padded_ff = (b"\xff" * 64) + raw

        for label, payload, exp_sync, exp_rst in (
            ("comment_header", with_comment, len(comment_hdr), len(comment_hdr) + 6),
            ("ff_padding", padded_ff, 68, 74),
        ):
            with self.subTest(header=label):
                hdr = parse_ice40_bin_header(payload)
                self.assertEqual(hdr["sync_word_offset"], exp_sync)
                self.assertEqual(hdr["crc_reset_offset"], exp_rst)
                self.assertEqual(hdr["crc16_ccitt"], 0xB01A)
                candidate = self.tmp / f"{label}.bin"
                candidate.write_bytes(payload)
                meta = validate_ice40_bitstream_file(candidate, (self.tmp,))
                self.assertEqual(meta.sync_word_offset, exp_sync)

    def test_0105_embedded_in_operand_is_not_treated_as_crc_reset(self) -> None:
        raw = (MDP_BLINK_DIR / "u3_led_blink.bin").read_bytes()
        # 1. Operand contains 0x01 0x05 BEFORE the real CRC reset command; must use real offset.
        buf_before = bytearray(raw[:10] + b"\x92\x01\x05" + raw[10:])
        real_rst_off = 13
        fake_crc = crc16_ccitt_ice40(bytes(buf_before[11 + 2 : -5]))
        signed_before = _resign_ice40_crc(buf_before, real_rst_off)
        hdr = parse_ice40_bin_header(signed_before)
        self.assertEqual(hdr["crc_reset_offset"], real_rst_off)
        self.assertNotEqual(hdr["crc16_ccitt"], fake_crc)

        # 2. Operand contains 0x01 0x05 and NO real reset command exists; must fail closed.
        buf_only_fake = bytearray(raw[:10] + b"\x92\x01\x05" + raw[12:])
        signed_only_fake = _resign_ice40_crc(buf_only_fake, 11)
        with self.assertRaises(BitstreamValidationError) as ctx_fake:
            parse_ice40_bin_header(signed_only_fake)
        self.assertEqual(ctx_fake.exception.code, "invalid_bitstream_crc")
        self.assertIn("missing CRC reset", str(ctx_fake.exception))

        # 3. Operand contains 0x01 0x05 AFTER the real reset command; must NOT look like duplicate reset.
        buf_after = bytearray(raw[:12] + b"\x92\x01\x05" + raw[12:])
        signed_after = _resign_ice40_crc(buf_after, 10)
        hdr_after = parse_ice40_bin_header(signed_after)
        self.assertEqual(hdr_after["crc_reset_offset"], 10)

    def test_duplicate_crc_reset_commands_fail_closed(self) -> None:
        raw = (MDP_BLINK_DIR / "u3_led_blink.bin").read_bytes()
        # Adjacent duplicate 0x01 0x05
        dup_adj = bytearray(raw[:12] + b"\x01\x05" + raw[12:])
        _resign_ice40_crc(dup_adj, 12)
        with self.assertRaises(BitstreamValidationError) as ctx_adj:
            parse_ice40_bin_header(bytes(dup_adj))
        self.assertEqual(ctx_adj.exception.code, "invalid_bitstream_crc")
        self.assertIn("duplicate CRC reset", str(ctx_adj.exception))

        # Non-adjacent duplicate 0x01 0x05 separated by another command (0x92 0x00 0x20)
        dup_sep = bytearray(raw[:15] + b"\x01\x05" + raw[15:])
        _resign_ice40_crc(dup_sep, 15)
        with self.assertRaises(BitstreamValidationError) as ctx_sep:
            parse_ice40_bin_header(bytes(dup_sep))
        self.assertEqual(ctx_sep.exception.code, "invalid_bitstream_crc")
        self.assertIn("duplicate CRC reset", str(ctx_sep.exception))

    def test_corrupted_crc_field_fails_explicitly(self) -> None:
        corrupted = bytearray((MDP_BLINK_DIR / "u3_led_blink.bin").read_bytes())
        corrupted[-4] ^= 0x01
        path = self.tmp / "corrupt_crc.bin"
        path.write_bytes(corrupted)
        with self.assertRaises(BitstreamValidationError) as ctx:
            validate_ice40_bitstream_file(path, (self.tmp,))
        self.assertEqual(ctx.exception.code, "bitstream_crc_mismatch")
        self.assertIn("0xb01b", str(ctx.exception))
        self.assertIn("0xb01a", str(ctx.exception))

    def test_corrupted_payload_with_original_crc_fails(self) -> None:
        corrupted = bytearray((MDP_BLINK_DIR / "u3_led_blink.bin").read_bytes())
        corrupted[0x0100] ^= 0x05
        path = self.tmp / "corrupt_payload.bin"
        path.write_bytes(corrupted)
        with self.assertRaises(BitstreamValidationError) as ctx:
            validate_ice40_bitstream_file(path, (self.tmp,))
        self.assertEqual(ctx.exception.code, "bitstream_crc_mismatch")

    def test_header_adjusted_invalid_payload_still_fails(self) -> None:
        raw = bytearray((MDP_BLINK_DIR / "u3_led_blink.bin").read_bytes())
        raw[0] = 0x05
        raw[0x0100] = 0x05
        raw[0x0101] = 0x00
        raw_path = self.tmp / "raw_corrupt.bin"
        raw_path.write_bytes(raw)
        with self.assertRaises(BitstreamValidationError) as ctx_raw:
            validate_ice40_bitstream_file(raw_path, (self.tmp,))
        self.assertEqual(ctx_raw.exception.code, "bitstream_crc_mismatch")

        raw[0] = 0xFF
        adj_path = self.tmp / "hdr_adjusted_corrupt.bin"
        adj_path.write_bytes(raw)
        with self.assertRaises(BitstreamValidationError) as ctx_adj:
            validate_ice40_bitstream_file(adj_path, (self.tmp,))
        self.assertEqual(ctx_adj.exception.code, "bitstream_crc_mismatch")

    def test_missing_crc_reset_or_crc_command_fails(self) -> None:
        raw = bytearray((MDP_BLINK_DIR / "u3_led_blink.bin").read_bytes())
        no_reset = bytearray(raw)
        no_reset[10:12] = b"\x00\x00"
        with self.assertRaises(BitstreamValidationError) as ctx_rst:
            parse_ice40_bin_header(bytes(no_reset))
        self.assertEqual(ctx_rst.exception.code, "invalid_bitstream_crc")
        self.assertIn("0x0105", str(ctx_rst.exception))

        no_crc_cmd = bytearray(raw)
        no_crc_cmd[-6] = 0x00
        with self.assertRaises(BitstreamValidationError) as ctx_cmd:
            parse_ice40_bin_header(bytes(no_crc_cmd))
        self.assertEqual(ctx_cmd.exception.code, "invalid_bitstream_crc")
        self.assertIn("0x22", str(ctx_cmd.exception))

    def test_non_ice40_board_validators_remain_unaffected(self) -> None:
        for board_id, path, expected_fmt in (
            ("lattice_ecp5_versa_01", ECP5_BLINK_BIT, "lattice_ecp5_bit"),
            ("pynq_z2", PYNQ_BLINK_BIT, "xilinx_7series_bit"),
            ("vicharak_shrike_lite_01", SHRIKE_BLINK_BIN, "forgefpga_slg47910_bin"),
        ):
            with self.subTest(board_id=board_id):
                meta = validate_bitstream_for_board(
                    path,
                    (REPO_ROOT / "projects",),
                    board_profile=get_board_profile(board_id),
                )
                self.assertEqual(meta.bitstream_format, expected_fmt)


if __name__ == "__main__":
    unittest.main()
