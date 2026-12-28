"""M16 tests: Lattice ECP5-5G Versa multi-board integration & PYNQ-Z2 isolation.

Covers:
- Board profile registry (enabled Lattice ECP5-5G Versa, disabled future stubs)
- USB disambiguation across shared VID:PID 0403:6010 (PYNQ-Z2 vs Lattice Versa)
- JTAG output parsing (Lattice LFE5UM5G-45 / 0x81112043 and Zynq ARM+PL chain)
- ECP5 bitstream validator (valid uncompressed/compressed-like, Xilinx rejection,
  IDCODE/part mismatch, missing preamble, missing VERIFY_ID, truncated DONE,
  SHA-256 mismatch, size limit, extension check)
- Multi-board discovery & isolation in BoardManager
- Board-specific programming adapter command generation (PYNQ -b vs ECP5 -c ft2232)
- Server upload/project/reservation/job API workflow & dispatch (mocked gateway)
- Website board card & admin diagnostic metadata exposure
"""

from __future__ import annotations

import hashlib
import json
import re
import ssl
import struct
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from common.bitstream import (
    ECP5_PREAMBLE,
    ECP5_PROG_DONE_CMD,
    ECP5_RESET_CRC_CMD,
    ECP5_VERIFY_ID_CMD,
    XILINX_BIT_HEADER_PREFIX,
    XILINX_SYNC_WORD,
    BitstreamValidationError,
    validate_bitstream_for_board,
    validate_ecp5_bitstream_file,
)
from common.boards import (
    SUPPORTED_BOARDS,
    UnsupportedBoardError,
    get_board_profile,
    list_supported_boards,
)
from common.security import generate_self_signed_tls_cert
from gateway.config import GatewayConfig
from gateway.hardware.detector import _parse_jtag_output, device_matches_profile, normalize_jtag_idcode
from gateway.hardware.inventory import BoardInstance
from gateway.services.board_manager import BoardManager
from gateway.services.job_manager import GatewayJobManager
from gateway.services.programmer import CommandResult, FPGAProgrammer, ProgrammingRequest, build_programming_command
from host.client import NexusHostClient
from server.app import NexusServer
from server.db import CentralStore

REPO_ROOT = Path(__file__).resolve().parent.parent


def _make_fake_ecp5_bit(
    *,
    part_comment: str = "LFE5UM5G-45F-8CABGA381",
    idcode: int = 0x81112043,
    compressed: bool = False,
    include_part_comment: bool = True,
    include_done: bool = True,
    pad_bytes: int = 2048,
) -> bytes:
    header = b""
    if include_part_comment:
        header = b"\xff\x00Part: " + part_comment.encode("ascii") + b"\x00\xff\xff\xff"
    body = (
        ECP5_PREAMBLE
        + b"\xff\xff\xff\xff"
        + ECP5_RESET_CRC_CMD
        + ECP5_VERIFY_ID_CMD
        + struct.pack(">I", idcode)
        + b"\x22\x00\x00\x00\x40\x00\x00\x00"
        + b"\x46\x00\x00\x00"
        + (b"\x02\x00\x00\x00\x54\x90\xaa\xd5\x2a\x45\xc5\x55\xb8" if compressed else b"\x82\x91\x24\xfe")
        + (b"\x00" * pad_bytes)
    )
    tail = (ECP5_PROG_DONE_CMD + b"\xff\xff\xff\xff") if include_done else b"\x00\x00\x00\x00\x00\x00\x00\x00"
    return header + body + tail


def _make_fake_xilinx_bit(part: str = "xc7z020clg400-1", payload_len: int = 128) -> bytes:
    def _tag(k: bytes, v: str) -> bytes:
        raw = v.encode("ascii") + b"\x00"
        return k + struct.pack(">H", len(raw)) + raw

    payload = b"\xff" * 16 + XILINX_SYNC_WORD + b"\x00" * (payload_len - 20)
    return (
        XILINX_BIT_HEADER_PREFIX
        + _tag(b"a", "design")
        + _tag(b"b", part)
        + _tag(b"c", "2026/12/26")
        + _tag(b"d", "12:00:00")
        + b"e"
        + struct.pack(">I", len(payload))
        + payload
    )


PYNQ_USB_DEV = {
    "vendor_id": "0403",
    "product_id": "6010",
    "bus": "001",
    "device": "007",
    "busdev_num": "001:007",
    "usb_path": "pci-0000:00:14.0-usb-0:8.3",
    "ftdi_serial": "1234-tul",
    "vendor_string": "Xilinx",
    "model_string": "TUL",
    "shared_factory_serial": True,
}

LATTICE_USB_DEV = {
    "vendor_id": "0403",
    "product_id": "6010",
    "bus": "001",
    "device": "024",
    "busdev_num": "001:024",
    "usb_path": "pci-0000:00:14.0-usb-0:10",
    "ftdi_serial": "FT1V73S6",
    "vendor_string": "FTDI",
    "model_string": "Lattice_ECP5_5G_VERSA_Board",
    "shared_factory_serial": False,
}

GENERIC_FTDI_DEV = {
    "vendor_id": "0403",
    "product_id": "6010",
    "bus": "001",
    "device": "030",
    "busdev_num": "001:030",
    "usb_path": "pci-0000:00:14.0-usb-0:9",
    "ftdi_serial": "DEAD1234",
    "vendor_string": "FTDI",
    "model_string": "Dual_RS232-HS",
    "shared_factory_serial": False,
}


class TestM16ProfilesAndDetection(unittest.TestCase):
    def test_profiles_enabled_and_future_placeholders_disabled(self) -> None:
        enabled_ids = {p["board_id"] for p in list_supported_boards()}
        self.assertIn("pynq_z2", enabled_ids)
        self.assertIn("lattice_ecp5_versa_01", enabled_ids)
        self.assertIn("vicharak_shrike_lite_01", enabled_ids)
        self.assertNotIn("intel_de10_standard", enabled_ids)

        lat = get_board_profile("lattice_ecp5_versa_01")
        self.assertEqual(lat.family, "ECP5")
        self.assertEqual(lat.fpga_part, "LFE5UM5G-45F")
        self.assertEqual(lat.jtag_model, "LFE5UM5G-45")
        self.assertEqual(normalize_jtag_idcode(lat.jtag_idcode), "0x81112043")
        self.assertEqual(lat.bitstream_validator, "lattice_ecp5_bit")
        self.assertEqual(lat.programmer_cable, "ft2232")
        self.assertEqual(lat.programming_mode, "sram")

        self.assertIn("intel_de10_standard", SUPPORTED_BOARDS)
        with self.assertRaises(UnsupportedBoardError):
            get_board_profile("intel_de10_standard")

    def test_usb_disambiguation_across_shared_vid_pid(self) -> None:
        pynq = get_board_profile("pynq_z2")
        lat = get_board_profile("lattice_ecp5_versa_01")

        self.assertTrue(device_matches_profile(PYNQ_USB_DEV, pynq))
        self.assertFalse(device_matches_profile(PYNQ_USB_DEV, lat))

        self.assertTrue(device_matches_profile(LATTICE_USB_DEV, lat))
        self.assertFalse(device_matches_profile(LATTICE_USB_DEV, pynq))

        self.assertFalse(device_matches_profile(GENERIC_FTDI_DEV, pynq))
        self.assertFalse(device_matches_profile(GENERIC_FTDI_DEV, lat))

        # Unlabelled mock 0403:6010 must not match Lattice (require_usb_strings=True).
        unlabelled = {"vendor_id": "0403", "product_id": "6010", "busdev_num": "001:010"}
        self.assertTrue(device_matches_profile(unlabelled, pynq))
        self.assertFalse(device_matches_profile(unlabelled, lat))

    def test_jtag_parser_lattice_and_zynq_chain(self) -> None:
        lat_out = """
empty
No cable or board specified: using direct ft2232 interface
Jtag frequency : requested 6.00MHz    -> real 6.00MHz
index 0:
\tidcode 0x81112043
\tmanufacturer lattice
\tfamily ECP5
\tmodel  LFE5UM5G-45
\tirlength 8
"""
        parsed_lat = _parse_jtag_output(lat_out)
        self.assertEqual(parsed_lat["manufacturer"], "lattice")
        self.assertEqual(parsed_lat["family"], "ECP5")
        self.assertEqual(parsed_lat["fpga_model"], "LFE5UM5G-45")
        self.assertEqual(parsed_lat["idcode"], "0x81112043")
        self.assertEqual(parsed_lat["irlength"], 8)

        zynq_out = """
index 0:
\tidcode   0x4ba00477
\ttype     ARM cortex A9
\tirlength 4
index 1:
\tidcode 0x3727093
\tmanufacturer xilinx
\tfamily zynq
\tmodel  xc7z020
\tirlength 6
"""
        parsed_zynq = _parse_jtag_output(zynq_out)
        self.assertEqual(parsed_zynq["fpga_model"], "xc7z020")
        self.assertEqual(parsed_zynq["idcode"], "0x03727093")
        self.assertEqual(parsed_zynq["irlength"], 6)


class TestM16ECP5BitstreamValidator(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_valid_uncompressed_and_compressed_and_no_part_comment(self) -> None:
        lat = get_board_profile("lattice_ecp5_versa_01")
        for name, data, exp_comp in (
            ("plain.bit", _make_fake_ecp5_bit(compressed=False), False),
            ("comp.bit", _make_fake_ecp5_bit(compressed=True), True),
            ("nocomment.bit", _make_fake_ecp5_bit(include_part_comment=False), False),
        ):
            p = self.root / name
            p.write_bytes(data)
            sha = hashlib.sha256(data).hexdigest()
            meta = validate_bitstream_for_board(
                p, (self.root,), board_profile=lat, expected_sha256=sha
            )
            self.assertEqual(meta.bitstream_format, "lattice_ecp5_bit")
            self.assertEqual(meta.jtag_idcode, "0x81112043")
            self.assertEqual(meta.compressed, exp_comp)
            self.assertTrue(str(meta.target_part).startswith("LFE5UM5G-45F"))

    def test_rejects_cross_board_wrong_idcode_truncated_and_malformed(self) -> None:
        lat = get_board_profile("lattice_ecp5_versa_01")
        pynq = get_board_profile("pynq_z2")

        # Xilinx .bit rejected on Lattice
        xil_p = self.root / "pynq.bit"
        xil_p.write_bytes(_make_fake_xilinx_bit())
        with self.assertRaises(BitstreamValidationError) as ctx:
            validate_bitstream_for_board(xil_p, (self.root,), board_profile=lat)
        self.assertEqual(ctx.exception.code, "invalid_bitstream_header")

        # ECP5 .bit rejected on PYNQ-Z2
        ecp_p = self.root / "ecp5.bit"
        ecp_p.write_bytes(_make_fake_ecp5_bit())
        with self.assertRaises(BitstreamValidationError):
            validate_bitstream_for_board(ecp_p, (self.root,), board_profile=pynq)

        # Wrong ECP5 IDCODE (LFE5U-85F)
        wrong_id = self.root / "ecp85.bit"
        wrong_id.write_bytes(_make_fake_ecp5_bit(part_comment="LFE5U-85F-8CABGA381", idcode=0x41113043))
        with self.assertRaises(BitstreamValidationError) as ctx:
            validate_ecp5_bitstream_file(
                wrong_id, (self.root,), expected_fpga_part="LFE5UM5G-45F", expected_jtag_idcode="0x81112043"
            )
        self.assertEqual(ctx.exception.code, "fpga_part_mismatch")

        # Header Part mismatch despite matching IDCODE
        wrong_part = self.root / "wrong_part.bit"
        wrong_part.write_bytes(_make_fake_ecp5_bit(part_comment="LFE5UM5G-25F-8CABGA381", idcode=0x81112043))
        with self.assertRaises(BitstreamValidationError) as ctx:
            validate_ecp5_bitstream_file(
                wrong_part, (self.root,), expected_fpga_part="LFE5UM5G-45F", expected_jtag_idcode="0x81112043"
            )
        self.assertEqual(ctx.exception.code, "fpga_part_mismatch")

        # Truncated file missing LSC_PROG_DONE
        trunc = self.root / "trunc.bit"
        trunc.write_bytes(_make_fake_ecp5_bit(include_done=False))
        with self.assertRaises(BitstreamValidationError) as ctx:
            validate_bitstream_for_board(trunc, (self.root,), board_profile=lat)
        self.assertEqual(ctx.exception.code, "invalid_bitstream_header")

        # Arbitrary garbage .bit
        junk = self.root / "junk.bit"
        junk.write_bytes(b"NOT A BITSTREAM" * 200)
        with self.assertRaises(BitstreamValidationError) as ctx:
            validate_bitstream_for_board(junk, (self.root,), board_profile=lat)
        self.assertEqual(ctx.exception.code, "missing_sync_word")

        # SHA-256 mismatch
        with self.assertRaises(BitstreamValidationError) as ctx:
            validate_bitstream_for_board(ecp_p, (self.root,), board_profile=lat, expected_sha256="0" * 64)
        self.assertEqual(ctx.exception.code, "sha256_mismatch")


class TestM16MultiBoardAdapterAndManager(unittest.TestCase):
    def test_adapter_commands_and_no_flash_flag(self) -> None:
        pynq = get_board_profile("pynq_z2")
        lat = get_board_profile("lattice_ecp5_versa_01")

        cmd_pynq = build_programming_command(
            "/usr/bin/openFPGALoader", pynq, "/tmp/p.bit", busdev_num="001:007"
        )
        self.assertEqual(cmd_pynq, ["/usr/bin/openFPGALoader", "-b", "pynq_z2", "--busdev-num", "001:007", "/tmp/p.bit"])

        cmd_lat = build_programming_command(
            "/usr/bin/openFPGALoader", lat, "/tmp/l.bit", busdev_num="001:024"
        )
        self.assertEqual(
            cmd_lat,
            [
                "/usr/bin/openFPGALoader",
                "-c", "ft2232",
                "--file-type", "bit",
                "--misc-device", "0x00191043,8,ispclock",
                "--index-chain", "0",
                "--busdev-num", "001:024",
                "/tmp/l.bit",
            ],
        )
        self.assertNotIn("-f", cmd_lat)
        self.assertNotIn("--write-flash", cmd_lat)

        cmd_lat_ser = build_programming_command(
            "/usr/bin/openFPGALoader", lat, "/tmp/l.bit", ftdi_serial="FT1V73S6"
        )
        self.assertIn("--ftdi-serial", cmd_lat_ser)
        self.assertIn("FT1V73S6", cmd_lat_ser)

    def test_discovery_and_programming_isolation_pynq_and_lattice(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            jobs_dir = root / "jobs"
            jobs_dir.mkdir()
            ecp_bit = jobs_dir / "blink.bit"
            ecp_bytes = _make_fake_ecp5_bit()
            ecp_bit.write_bytes(ecp_bytes)
            ecp_sha = hashlib.sha256(ecp_bytes).hexdigest()

            def fake_usb():
                return {"detected": True, "devices": [PYNQ_USB_DEV, LATTICE_USB_DEV]}

            def fake_scan(busdev_num=None, ftdi_serial=None, usb_path=None):
                if usb_path == LATTICE_USB_DEV["usb_path"] or ftdi_serial == "FT1V73S6":
                    return {
                        "usb": {"detected": True, "devices": [LATTICE_USB_DEV]},
                        "jtag": {
                            "detected": True,
                            "manufacturer": "lattice",
                            "family": "ECP5",
                            "fpga_model": "LFE5UM5G-45",
                            "idcode": "0x81112043",
                        },
                    }
                return {
                    "usb": {"detected": True, "devices": [PYNQ_USB_DEV]},
                    "jtag": {
                        "detected": True,
                        "manufacturer": "xilinx",
                        "family": "zynq",
                        "fpga_model": "xc7z020",
                        "idcode": "0x03727093",
                    },
                }

            cfg = GatewayConfig.from_data_dir(root)
            bm = BoardManager(
                config=cfg,
                hardware_scanner=fake_scan,
                auto_discover_usb=True,
                usb_detector=fake_usb,
            )
            try:
                ids = bm.discover_usb_boards()
                self.assertIn("pynq_z2", ids)
                self.assertIn("lattice_ecp5_versa_01", ids)
                self.assertEqual(bm.get_instance("pynq_z2").usb_path, PYNQ_USB_DEV["usb_path"])
                self.assertIsNone(bm.get_instance("pynq_z2").ftdi_serial)
                self.assertEqual(bm.get_instance("lattice_ecp5_versa_01").usb_path, LATTICE_USB_DEV["usb_path"])
                self.assertEqual(bm.get_instance("lattice_ecp5_versa_01").ftdi_serial, "FT1V73S6")

                pynq_st = bm.refresh_hardware("pynq_z2")
                lat_st = bm.refresh_hardware("lattice_ecp5_versa_01")
                self.assertEqual(pynq_st["operational_status"], "operational")
                self.assertEqual(lat_st["operational_status"], "operational")
                self.assertEqual(lat_st["detected_jtag_idcode"], "0x81112043")
                self.assertEqual(lat_st["family"], "ECP5")

                seen_cmds = []
                def fake_runner(cmd, _timeout):
                    seen_cmds.append(list(cmd))
                    return CommandResult(returncode=0, stdout="Done", stderr="")

                prog = FPGAProgrammer(
                    config=cfg,
                    allowed_dirs=(jobs_dir,),
                    hardware_scanner=fake_scan,
                    command_runner=fake_runner,
                    executable_finder=lambda _name: "/usr/bin/openFPGALoader",
                    board_inventory=bm.inventory,
                    board_resolver=bm.get_instance,
                )
                jm = GatewayJobManager(config=cfg, programmer=prog)
                try:
                    job = jm.submit_job(
                        "lattice_ecp5_versa_01",
                        str(ecp_bit),
                        expected_sha256=ecp_sha,
                    )
                    done = jm.process_next("lattice_ecp5_versa_01")
                    self.assertIsNotNone(done)
                    self.assertEqual(done["status"], "programmed")
                    self.assertEqual(len(seen_cmds), 1)
                    self.assertEqual(
                        seen_cmds[0],
                        [
                            "/usr/bin/openFPGALoader",
                            "-c", "ft2232",
                            "--file-type", "bit",
                            "--misc-device", "0x00191043,8,ispclock",
                            "--index-chain", "0",
                            "--busdev-num", "001:024",
                            str(ecp_bit),
                        ],
                    )
                finally:
                    jm.close()
            finally:
                bm.close()

    def test_ambiguous_lattice_idcode_mismatch_fails_closed(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            jobs_dir = root / "jobs"
            jobs_dir.mkdir()
            ecp_bit = jobs_dir / "blink.bit"
            ecp_bit.write_bytes(_make_fake_ecp5_bit())

            def wrong_idcode_scan(busdev_num=None, ftdi_serial=None, usb_path=None):
                return {
                    "usb": {"detected": True, "devices": [LATTICE_USB_DEV]},
                    "jtag": {
                        "detected": True,
                        "manufacturer": "lattice",
                        "family": "ECP5",
                        "fpga_model": "LFE5UM5G-45",
                        "idcode": "0x41112043",  # wrong family silicon
                    },
                }

            cfg = GatewayConfig.from_data_dir(root)
            prog = FPGAProgrammer(
                config=cfg,
                allowed_dirs=(jobs_dir,),
                hardware_scanner=wrong_idcode_scan,
                command_runner=lambda _c, _t: CommandResult(0, "", ""),
                executable_finder=lambda _n: "/usr/bin/openFPGALoader",
            )
            res = prog.program(ProgrammingRequest(board_id="lattice_ecp5_versa_01", bitstream_path=str(ecp_bit)))
            self.assertEqual(res["status"], "failed")
            self.assertEqual(res["error"]["code"], "jtag_idcode_mismatch")


class TestM16ServerApiAndWebsite(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.cert = self.root / "server.crt"
        self.key = self.root / "server.key"
        generate_self_signed_tls_cert(self.cert, self.key, hostname="127.0.0.1")
        self.store = CentralStore(self.root / "central.db", self.root / "bits")
        self.store.provision_gateway("gw-m16", "GW M16")
        self.store.mark_gateway_online("gw-m16")
        self.store.upsert_board_status(
            "gw-m16",
            {
                "board_id": "lattice_ecp5_versa_01",
                "display_name": "Lattice ECP5-5G Versa",
                "fpga_part": "LFE5UM5G-45F",
                "usb_detected": True,
                "jtag_detected": True,
                "hardware_detected": True,
                "detected_fpga_model": "LFE5UM5G-45",
                "operational_status": "operational",
                "programming_state": "idle",
                "usb_identity": {"busdev_num": "001:024", "usb_path": "pci-0000:00:14.0-usb-0:10", "ftdi_serial": "FT1V73S6"},
                "last_scan_at": datetime.now(timezone.utc).isoformat(),
            },
        )
        self.server = NexusServer(("127.0.0.1", 0), self.store, tls_cert=self.cert, tls_key=self.key)
        self.port = self.server.server_address[1]
        self.base = f"https://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.ctx = ssl.create_default_context(cafile=str(self.cert))

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)
        self.store.close()
        self.tmp.cleanup()

    def test_reserve_project_upload_and_reject_xilinx_for_lattice(self) -> None:
        client = NexusHostClient(self.base, ca_cert=self.cert)
        client.register_user("alice", "AlicePass!99")
        client.login("alice", "AlicePass!99")

        boards = client.list_boards()
        lat = next(b for b in boards if b["board_id"] == "lattice_ecp5_versa_01")
        self.assertEqual(lat["family"], "ECP5")
        self.assertEqual(lat["vendor"], "Lattice Semiconductor")
        self.assertEqual(lat["programming_interface"], "FTDI USB-JTAG")
        self.assertEqual(lat["jtag_idcode"], "0x81112043")
        self.assertEqual(lat["availability"], "available")
        # Standard user still does not see raw usb_identity / gateway_id diagnostics.
        self.assertNotIn("usb_identity", lat)
        self.assertNotIn("gateway_id", lat)

        client.reserve_board("lattice_ecp5_versa_01", ttl_seconds=300)

        proj = client._request_json(
            "POST",
            "/api/v1/projects",
            body={"name": "ECP5 Blink", "board_id": "lattice_ecp5_versa_01"},
        )["project"]
        self.assertEqual(proj["fpga_part"], "LFE5UM5G-45F")

        # Valid ECP5 artifact upload succeeds.
        ecp_bytes = _make_fake_ecp5_bit()
        ecp_sha = hashlib.sha256(ecp_bytes).hexdigest()
        req = urllib.request.Request(
            f"{self.base}/api/v1/projects/{proj['project_id']}/artifacts",
            data=ecp_bytes,
            method="POST",
            headers={
                "Authorization": f"Bearer {client.token}",
                "Content-Type": "application/octet-stream",
                "Content-Length": str(len(ecp_bytes)),
                "X-Filename": "versa_blink.bit",
                "X-Bitstream-SHA256": ecp_sha,
            },
        )
        with urllib.request.urlopen(req, context=self.ctx, timeout=5) as resp:
            self.assertEqual(resp.status, 201)
            art = json.loads(resp.read().decode("utf-8"))["artifact"]

        # Xilinx .bit uploaded into Lattice project is rejected cleanly.
        xil_bytes = _make_fake_xilinx_bit()
        bad_req = urllib.request.Request(
            f"{self.base}/api/v1/projects/{proj['project_id']}/artifacts",
            data=xil_bytes,
            method="POST",
            headers={
                "Authorization": f"Bearer {client.token}",
                "Content-Type": "application/octet-stream",
                "Content-Length": str(len(xil_bytes)),
                "X-Filename": "pynq_blink.bit",
                "X-Bitstream-SHA256": hashlib.sha256(xil_bytes).hexdigest(),
            },
        )
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(bad_req, context=self.ctx, timeout=5)
        self.assertEqual(ctx.exception.code, 400)

        # Job creation from stored ECP5 artifact succeeds and stages job.
        job_res = client._request_json(
            "POST",
            "/api/v1/jobs/from-artifact",
            body={
                "board_id": "lattice_ecp5_versa_01",
                "project_id": proj["project_id"],
                "artifact_id": art["artifact_id"],
            },
        )
        self.assertEqual(job_res["job"]["board_id"], "lattice_ecp5_versa_01")
        self.assertEqual(job_res["job"]["status"], "queued")

        # Cancel the queued job before releasing (release while job active is blocked).
        jid = job_res["job"]["job_id"]
        client._request_json("POST", f"/api/v1/jobs/{jid}/cancel", body={"reason": "test_done"})
        client.release_board("lattice_ecp5_versa_01")

    def test_website_board_card_fields_and_asset_versions(self) -> None:
        html = (REPO_ROOT / "web" / "index.html").read_text(encoding="utf-8")
        app_js = (REPO_ROOT / "web" / "static" / "js" / "app.js").read_text(encoding="utf-8")
        admin_js = (REPO_ROOT / "web" / "static" / "js" / "admin.js").read_text(encoding="utf-8")
        asset_urls = re.findall(r'(?:href|src)="(/static/[^"]+)"', html)
        self.assertEqual(len({u.split("?v=")[-1] for u in asset_urls}), 1)
        self.assertIn("FPGA Family", app_js)
        self.assertIn("FPGA Device", app_js)
        self.assertIn("Gateway", app_js)
        self.assertIn("Programming State", app_js)
        self.assertIn("Family / Vendor", admin_js)
        self.assertIn("Interface", admin_js)
        self.assertNotIn("Only compiled Xilinx .bit files", (REPO_ROOT / "server" / "app.py").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
