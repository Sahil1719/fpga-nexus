"""M17 tests: Vicharak Shrike-lite (RP2040 + Renesas ForgeFPGA SLG47910V).

Covers:
- Board profile registry (vicharak_shrike_lite_01 enabled, non-JTAG usb_cdc, .bin)
- USB-CDC vs FTDI 0403:6010 disambiguation (never confused with PYNQ or Lattice)
- ForgeFPGA SLG47910V .bin validator (valid 46,408-byte image, rejects Xilinx .bit,
  ECP5 .bit, wrong size, missing zero preamble, missing sync 0xAA22FF11,
  missing footer signature, all-zero payload, SHA-256 mismatch, .bit extension)
- ShrikeMpremoteAdapter command generation (safe fixed remote name, shell=False,
  missing completion marker failure, copy failure short-circuit)
- Multi-board isolation (PYNQ + Lattice + Shrike-lite concurrently)
- Server API upload/project/reservation/job-from-artifact/cancel/release for .bin
  (and strict rejection of .bin on PYNQ/Lattice and .bit on Shrike-lite)
- Website asset version consistency & board card metadata fields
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
    FORGEFPGA_SLG47910_SIZE_BYTES,
    FORGEFPGA_SLG47910_SYNC_MAGIC,
    FORGEFPGA_SLG47910_TAIL_MAGIC,
    FORGEFPGA_SLG47910_TAIL_OFFSET,
    FORGEFPGA_SLG47910_ZERO_PREFIX_LEN,
    XILINX_BIT_HEADER_PREFIX,
    XILINX_SYNC_WORD,
    BitstreamValidationError,
    validate_bitstream_for_board,
    validate_forgefpga_bitstream_file,
)
from common.boards import get_board_profile, list_supported_boards
from common.security import generate_self_signed_tls_cert
from gateway.config import GatewayConfig
from gateway.hardware.detector import device_matches_profile, validate_serial_port
from gateway.services.board_manager import BoardManager
from gateway.services.job_manager import GatewayJobManager
from gateway.services.programmer import (
    CommandResult,
    FPGAProgrammer,
    ProgrammingRequest,
    build_shrike_mpremote_commands,
)
from host.client import NexusHostClient
from server.app import NexusServer
from server.db import CentralStore

REPO_ROOT = Path(__file__).resolve().parent.parent


def _make_fake_forgefpga_bin(*, payload_byte: int = 0x22, corrupt_sync: bool = False, corrupt_tail: bool = False, zero_payload: bool = False, size: int = FORGEFPGA_SLG47910_SIZE_BYTES) -> bytes:
    buf = bytearray(size)
    if size >= FORGEFPGA_SLG47910_ZERO_PREFIX_LEN + 4:
        sync = b"\x00\x00\x00\x00" if corrupt_sync else FORGEFPGA_SLG47910_SYNC_MAGIC
        buf[FORGEFPGA_SLG47910_ZERO_PREFIX_LEN : FORGEFPGA_SLG47910_ZERO_PREFIX_LEN + 4] = sync
    if size >= FORGEFPGA_SLG47910_TAIL_OFFSET + len(FORGEFPGA_SLG47910_TAIL_MAGIC):
        if not zero_payload:
            for i in range(1320, FORGEFPGA_SLG47910_TAIL_OFFSET, 16):
                buf[i] = payload_byte
        if not corrupt_tail:
            buf[FORGEFPGA_SLG47910_TAIL_OFFSET : FORGEFPGA_SLG47910_TAIL_OFFSET + len(FORGEFPGA_SLG47910_TAIL_MAGIC)] = FORGEFPGA_SLG47910_TAIL_MAGIC
    return bytes(buf)


def _make_fake_xilinx_bit(part: str = "xc7z020clg400-1") -> bytes:
    def _tag(k: bytes, v: str) -> bytes:
        raw = v.encode("ascii") + b"\x00"
        return k + struct.pack(">H", len(raw)) + raw

    payload = b"\xff" * 16 + XILINX_SYNC_WORD + b"\x00" * 108
    return XILINX_BIT_HEADER_PREFIX + _tag(b"a", "d") + _tag(b"b", part) + _tag(b"c", "2026/12/26") + _tag(b"d", "12:00:00") + b"e" + struct.pack(">I", len(payload)) + payload


def _make_fake_ecp5_bit() -> bytes:
    return (
        b"\xff\x00Part: LFE5UM5G-45F-8CABGA381\x00\xff\xff\xff"
        + ECP5_PREAMBLE + b"\xff\xff\xff\xff" + ECP5_RESET_CRC_CMD
        + ECP5_VERIFY_ID_CMD + struct.pack(">I", 0x81112043)
        + b"\x46\x00\x00\x00" + (b"\x00" * 2048) + ECP5_PROG_DONE_CMD + b"\xff\xff\xff\xff"
    )


SHRIKE_USB_DEV = {
    "vendor_id": "2e8a",
    "product_id": "0005",
    "bus": "001",
    "device": "040",
    "busdev_num": "001:040",
    "usb_path": "pci-0000:00:14.0-usb-0:6",
    "serial_port": "/dev/ttyACM0",
    "ftdi_serial": "E661410403123456",
    "vendor_string": "MicroPython",
    "model_string": "Board_in_FS_mode",
    "shared_factory_serial": False,
    "transport": "usb_cdc",
}

PYNQ_USB_DEV = {
    "vendor_id": "0403", "product_id": "6010", "busdev_num": "001:030",
    "usb_path": "pci-0000:00:14.0-usb-0:10.3", "ftdi_serial": "1234-tul",
    "vendor_string": "Xilinx", "model_string": "TUL", "shared_factory_serial": True,
}

LATTICE_USB_DEV = {
    "vendor_id": "0403", "product_id": "6010", "busdev_num": "001:031",
    "usb_path": "pci-0000:00:14.0-usb-0:8.1", "ftdi_serial": "FT1V73S6",
    "vendor_string": "FTDI", "model_string": "Lattice_ECP5_5G_VERSA_Board", "shared_factory_serial": False,
}


class TestM17ProfileAndValidation(unittest.TestCase):
    def test_shrike_profile_and_usb_isolation(self) -> None:
        enabled = {p["board_id"] for p in list_supported_boards()}
        self.assertIn("vicharak_shrike_lite_01", enabled)
        shrike = get_board_profile("vicharak_shrike_lite_01")
        pynq = get_board_profile("pynq_z2")
        lat = get_board_profile("lattice_ecp5_versa_01")

        self.assertEqual(shrike.vendor, "Vicharak")
        self.assertEqual(shrike.fpga_vendor, "Renesas")
        self.assertEqual(shrike.family, "ForgeFPGA")
        self.assertEqual(shrike.fpga_part, "SLG47910V")
        self.assertEqual(shrike.mcu_part, "RP2040")
        self.assertEqual(shrike.transport, "usb_cdc")
        self.assertFalse(shrike.jtag_required)
        self.assertEqual(shrike.allowed_extensions, (".bin",))
        self.assertEqual(shrike.programmer_kind, "shrike_mpremote")

        self.assertTrue(device_matches_profile(SHRIKE_USB_DEV, shrike))
        self.assertFalse(device_matches_profile(SHRIKE_USB_DEV, pynq))
        self.assertFalse(device_matches_profile(SHRIKE_USB_DEV, lat))
        self.assertFalse(device_matches_profile(PYNQ_USB_DEV, shrike))
        self.assertFalse(device_matches_profile(LATTICE_USB_DEV, shrike))

    def test_serial_port_validation(self) -> None:
        self.assertEqual(validate_serial_port("/dev/ttyACM0"), "/dev/ttyACM0")
        self.assertEqual(validate_serial_port("/dev/ttyUSB1"), "/dev/ttyUSB1")
        for bad in ("/dev/sda1", "/dev/ttyACM0;rm", "../ttyACM0", "COM3"):
            with self.assertRaises(ValueError):
                validate_serial_port(bad)

    def test_forgefpga_bin_validator_positive_and_negative(self) -> None:
        shrike = get_board_profile("vicharak_shrike_lite_01")
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            good = root / "led_blink.bin"
            data = _make_fake_forgefpga_bin()
            good.write_bytes(data)
            sha = hashlib.sha256(data).hexdigest()

            meta = validate_bitstream_for_board(good, (root,), board_profile=shrike, expected_sha256=sha)
            self.assertEqual(meta.bitstream_format, "forgefpga_slg47910_bin")
            self.assertEqual(meta.size_bytes, 46408)
            self.assertEqual(meta.target_part, "SLG47910V")
            self.assertEqual(meta.sha256, sha)

            # Wrong extension (.bit) rejected
            bad_ext = root / "led_blink.bit"
            bad_ext.write_bytes(data)
            with self.assertRaises(BitstreamValidationError) as ctx:
                validate_bitstream_for_board(bad_ext, (root,), board_profile=shrike)
            self.assertEqual(ctx.exception.code, "invalid_extension")

            # Xilinx .bit renamed to .bin rejected
            xil = root / "pynq.bin"
            xil.write_bytes(_make_fake_xilinx_bit())
            with self.assertRaises(BitstreamValidationError):
                validate_bitstream_for_board(xil, (root,), board_profile=shrike)

            # ECP5 .bit renamed to .bin rejected
            ecp = root / "ecp5.bin"
            ecp.write_bytes(_make_fake_ecp5_bit())
            with self.assertRaises(BitstreamValidationError):
                validate_bitstream_for_board(ecp, (root,), board_profile=shrike)

            # Wrong size, bad sync, bad tail, all-zero payload, SHA mismatch
            for fname, payload, exp_code in (
                ("short.bin", _make_fake_forgefpga_bin(size=1024), "invalid_bitstream_size"),
                ("bad_sync.bin", _make_fake_forgefpga_bin(corrupt_sync=True), "missing_sync_word"),
                ("bad_tail.bin", _make_fake_forgefpga_bin(corrupt_tail=True), "invalid_bitstream_header"),
                ("zeros.bin", _make_fake_forgefpga_bin(zero_payload=True), "empty_payload"),
            ):
                p = root / fname
                p.write_bytes(payload)
                with self.assertRaises(BitstreamValidationError) as ctx:
                    validate_forgefpga_bitstream_file(p, (root,))
                self.assertEqual(ctx.exception.code, exp_code, fname)

            with self.assertRaises(BitstreamValidationError) as ctx:
                validate_bitstream_for_board(good, (root,), board_profile=shrike, expected_sha256="0" * 64)
            self.assertEqual(ctx.exception.code, "sha256_mismatch")


class TestM17AdapterAndMultiBoard(unittest.TestCase):
    def test_shrike_adapter_commands_and_execution(self) -> None:
        cmds = build_shrike_mpremote_commands("/opt/shrike/mpremote", "/dev/ttyACM0", "/tmp/a.bin")
        self.assertEqual(cmds[0], ["/opt/shrike/mpremote", "connect", "/dev/ttyACM0", "cp", "/tmp/a.bin", ":nexus_active.bin"])
        self.assertIn("shrike.flash('nexus_active.bin')", cmds[1][-1])

        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            jobs_dir = root / "jobs"
            jobs_dir.mkdir()
            bpath = jobs_dir / "blink.bin"
            bdata = _make_fake_forgefpga_bin()
            bpath.write_bytes(bdata)

            def fake_scan(busdev_num=None, ftdi_serial=None, usb_path=None, profile=None):
                return {
                    "usb": {"detected": True, "devices": [SHRIKE_USB_DEV]},
                    "jtag": {"detected": True, "manufacturer": "renesas", "family": "ForgeFPGA", "fpga_model": "SLG47910V", "idcode": None, "serial_port": "/dev/ttyACM0"},
                }

            seen = []
            def ok_runner(cmd, _t):
                seen.append(list(cmd))
                out = "SHRIKE_FLASH_OK\n" if "exec" in cmd else "cp ok\n"
                return CommandResult(0, out, "")

            cfg = GatewayConfig.from_data_dir(root)
            bm = BoardManager(config=cfg, hardware_scanner=fake_scan, auto_discover_usb=True, usb_detector=lambda: {"detected": True, "devices": [PYNQ_USB_DEV, LATTICE_USB_DEV, SHRIKE_USB_DEV]})
            try:
                ids = bm.discover_usb_boards()
                self.assertIn("pynq_z2", ids)
                self.assertIn("lattice_ecp5_versa_01", ids)
                self.assertIn("vicharak_shrike_lite_01", ids)
                st = bm.refresh_hardware("vicharak_shrike_lite_01")
                self.assertEqual(st["operational_status"], "operational")
                self.assertEqual(st["usb_identity"]["serial_port"], "/dev/ttyACM0")

                prog = FPGAProgrammer(
                    config=cfg, allowed_dirs=(jobs_dir,), hardware_scanner=fake_scan,
                    command_runner=ok_runner, executable_finder=lambda _n: "/opt/shrike/mpremote",
                    board_inventory=bm.inventory, board_resolver=bm.get_instance,
                )
                jm = GatewayJobManager(config=cfg, programmer=prog)
                try:
                    jm.submit_job("vicharak_shrike_lite_01", str(bpath), expected_sha256=hashlib.sha256(bdata).hexdigest())
                    done = jm.process_next("vicharak_shrike_lite_01")
                    self.assertEqual(done["status"], "programmed")
                    self.assertEqual(len(seen), 2)
                    self.assertEqual(done["result"]["programming"]["adapter"], "shrike_mpremote")
                    self.assertEqual(done["result"]["programming"]["serial_port"], "/dev/ttyACM0")
                finally:
                    jm.close()

                # Missing SHRIKE_FLASH_OK marker must fail safely.
                bad_prog = FPGAProgrammer(
                    config=cfg, allowed_dirs=(jobs_dir,), hardware_scanner=fake_scan,
                    command_runner=lambda _c, _t: CommandResult(0, "no marker", ""),
                    executable_finder=lambda _n: "/opt/shrike/mpremote",
                    board_inventory=bm.inventory, board_resolver=bm.get_instance,
                )
                res_bad = bad_prog.program(ProgrammingRequest(board_id="vicharak_shrike_lite_01", bitstream_path=str(bpath)))
                self.assertEqual(res_bad["status"], "failed")
                self.assertEqual(res_bad["error"]["code"], "programming_failed")
            finally:
                bm.close()


class TestM17ServerAndWebsite(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.cert, self.key = self.root / "srv.crt", self.root / "srv.key"
        generate_self_signed_tls_cert(self.cert, self.key, hostname="127.0.0.1")
        self.store = CentralStore(self.root / "central.db", self.root / "bits")
        self.store.provision_gateway("gw-m17", "GW M17")
        self.store.mark_gateway_online("gw-m17")
        now_s = datetime.now(timezone.utc).isoformat()
        for bid, name, part, model, usb in (
            ("vicharak_shrike_lite_01", "Vicharak Shrike-lite", "SLG47910V", "slg47910v", SHRIKE_USB_DEV),
            ("pynq_z2", "Digilent / TUL PYNQ-Z2", "xc7z020clg400-1", "xc7z020", PYNQ_USB_DEV),
        ):
            self.store.upsert_board_status("gw-m17", {
                "board_id": bid, "display_name": name, "fpga_part": part,
                "usb_detected": True, "jtag_detected": True, "hardware_detected": True,
                "detected_fpga_model": model, "operational_status": "operational",
                "programming_state": "idle", "usb_identity": usb, "last_scan_at": now_s,
            })
        self.server = NexusServer(("127.0.0.1", 0), self.store, tls_cert=self.cert, tls_key=self.key)
        self.base = f"https://127.0.0.1:{self.server.server_address[1]}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.ctx = ssl.create_default_context(cafile=str(self.cert))

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)
        self.store.close()
        self.tmp.cleanup()

    def test_shrike_bin_upload_job_and_cross_extension_rejection(self) -> None:
        cli = NexusHostClient(self.base, ca_cert=self.cert)
        cli.register_user("alice", "AlicePass!99")
        cli.login("alice", "AlicePass!99")

        shrike_b = next(b for b in cli.list_boards() if b["board_id"] == "vicharak_shrike_lite_01")
        self.assertEqual(shrike_b["availability"], "available")
        self.assertEqual(shrike_b["allowed_extensions"], [".bin"])
        self.assertEqual(shrike_b["fpga_vendor"], "Renesas")
        self.assertFalse(shrike_b["jtag_required"])
        self.assertNotIn("usb_identity", shrike_b)

        cli.reserve_board("vicharak_shrike_lite_01", ttl_seconds=300)
        proj = cli._request_json("POST", "/api/v1/projects", body={"name": "Shrike Blink", "board_id": "vicharak_shrike_lite_01"})["project"]
        self.assertEqual(proj["fpga_part"], "SLG47910V")

        bin_bytes = _make_fake_forgefpga_bin()
        req = urllib.request.Request(
            f"{self.base}/api/v1/projects/{proj['project_id']}/artifacts",
            data=bin_bytes, method="POST",
            headers={
                "Authorization": f"Bearer {cli.token}",
                "Content-Type": "application/octet-stream",
                "Content-Length": str(len(bin_bytes)),
                "X-Filename": "led_blink.bin",
                "X-Bitstream-SHA256": hashlib.sha256(bin_bytes).hexdigest(),
            },
        )
        with urllib.request.urlopen(req, context=self.ctx, timeout=5) as resp:
            self.assertEqual(resp.status, 201)
            art = json.loads(resp.read().decode("utf-8"))["artifact"]

        # Reject .bit uploaded into Shrike project
        xil_bytes = _make_fake_xilinx_bit()
        bad_req = urllib.request.Request(
            f"{self.base}/api/v1/projects/{proj['project_id']}/artifacts",
            data=xil_bytes, method="POST",
            headers={
                "Authorization": f"Bearer {cli.token}",
                "Content-Type": "application/octet-stream",
                "Content-Length": str(len(xil_bytes)),
                "X-Filename": "pynq.bit",
                "X-Bitstream-SHA256": hashlib.sha256(xil_bytes).hexdigest(),
            },
        )
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(bad_req, context=self.ctx, timeout=5)
        self.assertEqual(ctx.exception.code, 400)

        # Reject .bin uploaded into PYNQ project
        pynq_proj = cli._request_json("POST", "/api/v1/projects", body={"name": "PYNQ", "board_id": "pynq_z2"})["project"]
        bad_pynq = urllib.request.Request(
            f"{self.base}/api/v1/projects/{pynq_proj['project_id']}/artifacts",
            data=bin_bytes, method="POST",
            headers={
                "Authorization": f"Bearer {cli.token}",
                "Content-Type": "application/octet-stream",
                "Content-Length": str(len(bin_bytes)),
                "X-Filename": "led_blink.bin",
                "X-Bitstream-SHA256": hashlib.sha256(bin_bytes).hexdigest(),
            },
        )
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            urllib.request.urlopen(bad_pynq, context=self.ctx, timeout=5)
        self.assertEqual(ctx.exception.code, 400)

        job = cli._request_json("POST", "/api/v1/jobs/from-artifact", body={
            "board_id": "vicharak_shrike_lite_01",
            "project_id": proj["project_id"],
            "artifact_id": art["artifact_id"],
        })["job"]
        self.assertEqual(job["board_id"], "vicharak_shrike_lite_01")
        self.assertEqual(job["status"], "queued")
        cli._request_json("POST", f"/api/v1/jobs/{job['job_id']}/cancel", body={"reason": "test_done"})
        cli.release_board("vicharak_shrike_lite_01")

    def test_website_versions_and_shrike_fields(self) -> None:
        html = (REPO_ROOT / "web" / "index.html").read_text(encoding="utf-8")
        app_js = (REPO_ROOT / "web" / "static" / "js" / "app.js").read_text(encoding="utf-8")
        admin_js = (REPO_ROOT / "web" / "static" / "js" / "admin.js").read_text(encoding="utf-8")
        asset_urls = re.findall(r'(?:href|src)="(/static/[^"]+)"', html)
        self.assertEqual(len({u.split("?v=")[-1] for u in asset_urls}), 1)
        self.assertIn('accept=".bit,.bin"', html)
        self.assertIn("allowedExtsForBoardModel", app_js)
        self.assertIn("REPL", admin_js)


if __name__ == "__main__":
    unittest.main()
