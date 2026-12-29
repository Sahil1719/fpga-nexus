"""Stage E2 tests: persistent usb_path multi-board inventory, ambiguity guard, and TLS policy."""

from __future__ import annotations

import ipaddress
import json
import os
import struct
import tempfile
import threading
import unittest
import urllib.request
import ssl
from datetime import datetime, timedelta, timezone
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID

from common.security import (
    check_private_key_permissions,
    generate_self_signed_tls_cert,
    inspect_cert_expiry,
    is_loopback_host,
)
from gateway.config import GatewayConfig
from gateway.hardware import detector as gw_detector
from gateway.hardware.inventory import load_board_inventory, validate_usb_path
from gateway.services.board_manager import BoardManager
from gateway.services.job_manager import GatewayJobManager
from gateway.services.programmer import CommandResult, FPGAProgrammer, ProgrammingRequest
from gateway.services.remote_client import GatewayRemoteClient
from host.client import NexusHostClient
from server.app import NexusServer
from server.db import CentralStore
from unittest.mock import patch


def _make_fake_bit() -> bytes:
    header = bytes.fromhex("00090ff00ff00ff00ff0000001")
    def _tag(k: str, v: str) -> bytes:
        b = v.encode("ascii") + b"\x00"
        return k.encode("ascii") + struct.pack(">H", len(b)) + b
    payload = b"\xff" * 16 + b"\xaa\x99\x55\x66" + b"\x00" * 108
    return header + _tag("a", "inv") + _tag("b", "xc7z020clg400-1") + _tag("c", "2026/12/22") + _tag("d", "11:00:00") + b"e" + struct.pack(">I", len(payload)) + payload


def _two_boards_scanner(busdev_a: str = "001:035", busdev_b: str = "001:036"):
    def _scan(*, busdev_num=None, ftdi_serial=None, usb_path=None):
        all_devs = [
            {
                "vendor_id": "0403", "product_id": "6010",
                "bus": "001", "device": busdev_a.split(":")[1],
                "busdev_num": busdev_a,
                "usb_path": "pci-0000:00:14.0-usb-0:10",
                "ftdi_serial": "1234-tul",
                "shared_factory_serial": True,
            },
            {
                "vendor_id": "0403", "product_id": "6010",
                "bus": "001", "device": busdev_b.split(":")[1],
                "busdev_num": busdev_b,
                "usb_path": "pci-0000:00:14.0-usb-0:11",
                "ftdi_serial": "1234-tul",
                "shared_factory_serial": True,
            },
        ]
        devs = [
            d for d in all_devs
            if (not usb_path or d["usb_path"] == usb_path)
            and (not busdev_num or d["busdev_num"] == busdev_num)
            and (not ftdi_serial or d["ftdi_serial"] == ftdi_serial)
        ]
        return {
            "usb": {"detected": bool(devs), "devices": devs},
            "jtag": {"detected": len(devs) == 1, "fpga_model": "xc7z020" if len(devs) == 1 else None},
            "hardware_status": "ready" if len(devs) == 1 else "not_ready",
        }
    return _scan


class TestStepEUSBInventoryAndTLS(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.jobs_dir = self.root / "jobs"
        self.jobs_dir.mkdir()
        self.bit = self.jobs_dir / "test.bit"
        self.bit.write_bytes(_make_fake_bit())

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_inventory_validation_and_duplicate_checks(self) -> None:
        with self.assertRaises(ValueError):
            validate_usb_path("pci-0000:00:14.0; id")
        good = self.root / "boards.json"
        good.write_text(json.dumps({"boards": [
            {"board_id": "pynq_z2_slot1", "profile_id": "pynq_z2", "usb_path": "pci-0000:00:14.0-usb-0:10"},
            {"board_id": "pynq_z2_slot2", "profile_id": "pynq_z2", "usb_path": "pci-0000:00:14.0-usb-0:11"},
        ]}))
        inv = load_board_inventory(good)
        self.assertEqual(set(inv.keys()), {"pynq_z2_slot1", "pynq_z2_slot2"})

        dup = self.root / "dup.json"
        dup.write_text(json.dumps({"boards": [
            {"board_id": "slot1", "profile_id": "pynq_z2", "usb_path": "pci-0000:00:14.0-usb-0:10"},
            {"board_id": "slot2", "profile_id": "pynq_z2", "usb_path": "pci-0000:00:14.0-usb-0:10"},
        ]}))
        with self.assertRaises(ValueError):
            load_board_inventory(dup)

    def test_two_shared_serial_boards_unpinned_fail_closed_pinned_succeed_across_reenum(self) -> None:
        # 1. Unpinned default pynq_z2 MUST fail closed on 2 identical 1234-tul boards!
        cfg_def = GatewayConfig.from_data_dir(self.root / "gw_def")
        cfg_def.ensure_dirs()
        bit_def = cfg_def.jobs_dir / "def.bit"
        bit_def.write_bytes(_make_fake_bit())
        bm_def = BoardManager(config=cfg_def, hardware_scanner=_two_boards_scanner())
        prog_def = FPGAProgrammer(
            config=cfg_def,
            hardware_scanner=_two_boards_scanner(),
            executable_finder=lambda _n: "/usr/bin/openFPGALoader",
            command_runner=lambda _c, _t: CommandResult(0, "ok", ""),
        )
        try:
            st = bm_def.refresh_hardware("pynq_z2")
            self.assertEqual(st["availability"], "unavailable")
            self.assertEqual(st["error_state"]["code"], "ambiguous_usb_device")
            res = prog_def.program(ProgrammingRequest("pynq_z2", str(bit_def)))
            self.assertEqual(res["status"], "failed")
            self.assertEqual(res["error"]["code"], "ambiguous_usb_device")
        finally:
            bm_def.close()

        # 2. Pinned boards.json resolves each board to exact current busdev_num even after re-enumeration!
        bjson = self.root / "boards.json"
        bjson.write_text(json.dumps({"boards": [
            {"board_id": "pynq_z2_slot1", "profile_id": "pynq_z2", "usb_path": "pci-0000:00:14.0-usb-0:10"},
            {"board_id": "pynq_z2_slot2", "profile_id": "pynq_z2", "usb_path": "pci-0000:00:14.0-usb-0:11"},
        ]}))
        cfg_pin = GatewayConfig.from_data_dir(self.root / "gw_pin", boards_config_path=bjson)
        cfg_pin.ensure_dirs()
        bit_pin = cfg_pin.jobs_dir / "slot.bit"
        bit_pin.write_bytes(_make_fake_bit())
        seen_cmds = []
        scanner = _two_boards_scanner(busdev_a="001:040", busdev_b="001:041")
        bm_pin = BoardManager(config=cfg_pin, hardware_scanner=scanner)
        prog_pin = FPGAProgrammer(
            config=cfg_pin,
            hardware_scanner=scanner,
            executable_finder=lambda _n: "/usr/bin/openFPGALoader",
            command_runner=lambda cmd, _t: (seen_cmds.append(list(cmd)), CommandResult(0, "ok", ""))[1],
            board_inventory=bm_pin.inventory,
        )
        try:
            st1 = bm_pin.refresh_hardware("pynq_z2_slot1")
            st2 = bm_pin.refresh_hardware("pynq_z2_slot2")
            self.assertEqual(st1["usb_identity"]["busdev_num"], "001:040")
            self.assertEqual(st2["usb_identity"]["busdev_num"], "001:041")
            self.assertEqual(st1["availability"], "available")
            self.assertEqual(st2["availability"], "available")

            r1 = prog_pin.program(ProgrammingRequest("pynq_z2_slot1", str(bit_pin)))
            r2 = prog_pin.program(ProgrammingRequest("pynq_z2_slot2", str(bit_pin)))
            self.assertEqual(r1["status"], "programmed")
            self.assertEqual(r2["status"], "programmed")
            self.assertIn("001:040", seen_cmds[0])
            self.assertIn("001:041", seen_cmds[1])
        finally:
            bm_pin.close()

    def test_tls_policy_guards_and_hsts(self) -> None:
        self.assertTrue(is_loopback_host("127.0.0.1"))
        self.assertTrue(is_loopback_host("localhost"))
        self.assertTrue(is_loopback_host("::1"))
        self.assertFalse(is_loopback_host("10.240.158.21"))
        self.assertFalse(is_loopback_host("fpga-nexus.iitdh.ac.in"))

        # GatewayRemoteClient rejects plain ws:// on non-loopback host!
        cfg = GatewayConfig.from_data_dir(self.root / "gw_tls")
        bm = BoardManager(config=cfg)
        jm = GatewayJobManager(config=cfg)
        try:
            with self.assertRaises(ValueError):
                GatewayRemoteClient(
                    server_ws_url="ws://10.240.158.99:8443/ws/gateway",
                    gateway_id="gw-1", gateway_token="tok",
                    board_manager=bm, job_manager=jm, config=cfg,
                )
        finally:
            jm.close()
            bm.close()

        # Key perm check rejects 0644, passes 0600 (without reading contents)
        fake_key = self.root / "dummy.key"
        fake_key.write_text("placeholder", encoding="utf-8")
        os.chmod(fake_key, 0o644)
        with self.assertRaises(PermissionError):
            check_private_key_permissions(fake_key)
        os.chmod(fake_key, 0o600)
        check_private_key_permissions(fake_key)

        # Public cert expiry inspection on ephemeral test cert
        cert, key = self.root / "ephem.crt", self.root / "ephem.key"
        generate_self_signed_tls_cert(cert, key, hostname="127.0.0.1", valid_days=10)
        info = inspect_cert_expiry(cert, warn_days=30)
        self.assertFalse(info["expired"])
        self.assertTrue(info["expiring_soon"])

        # Expired cert check + HSTS header on live TLS loopback server
        store = CentralStore(self.root / "central.db", self.root / "bs")
        srv = NexusServer(("127.0.0.1", 0), store, tls_cert=cert, tls_key=key)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            ctx = ssl.create_default_context(cafile=str(cert))
            with urllib.request.urlopen(f"https://127.0.0.1:{srv.server_address[1]}/health", context=ctx, timeout=5) as resp:
                self.assertEqual(resp.status, 200)
                self.assertIn("max-age=31536000", resp.headers.get("Strict-Transport-Security", ""))
        finally:
            srv.shutdown()
            srv.server_close()
            t.join(timeout=3)
            store.close()

    def test_scan_hardware_does_not_probe_jtag_unscoped_on_selector_miss(self) -> None:
        jtag_calls = []
        with patch.object(
            gw_detector,
            "detect_usb",
            return_value={
                "detected": False,
                "devices": [],
                "selector": {"usb_path": "pci-0000:00:14.0-usb-0:8"},
            },
        ), patch.object(
            gw_detector,
            "detect_jtag",
            side_effect=lambda **kw: (jtag_calls.append(kw), {"detected": True, "fpga_model": "xc7z020"})[1],
        ):
            res = gw_detector.scan_hardware(usb_path="pci-0000:00:14.0-usb-0:8")
        self.assertEqual(jtag_calls, [])
        self.assertFalse(res["jtag"]["detected"])
        self.assertEqual(res["hardware_status"], "not_ready")

        # Ambiguous unpinned multi-device scan also skips unscoped JTAG probing.
        with patch.object(
            gw_detector,
            "detect_usb",
            return_value={
                "detected": True,
                "devices": [
                    {"vendor_id": "0403", "product_id": "6010", "busdev_num": "001:010", "usb_path": "pci-0000:00:14.0-usb-0:8"},
                    {"vendor_id": "0403", "product_id": "6010", "busdev_num": "001:011", "usb_path": "pci-0000:00:14.0-usb-0:10"},
                ],
                "selector": None,
            },
        ), patch.object(
            gw_detector,
            "detect_jtag",
            side_effect=lambda **kw: (jtag_calls.append(kw), {"detected": True, "fpga_model": "xc7z020"})[1],
        ):
            res_amb = gw_detector.scan_hardware()
        self.assertEqual(jtag_calls, [])
        self.assertFalse(res_amb["jtag"]["detected"])

    def test_auto_discover_two_shared_serial_boards_and_project_programming(self) -> None:
        dev_a = {
            "vendor_id": "0403", "product_id": "6010",
            "bus": "001", "device": "010", "busdev_num": "001:010",
            "usb_path": "pci-0000:00:14.0-usb-0:8",
            "ftdi_serial": "1234-tul", "shared_factory_serial": True,
        }
        dev_b = {
            "vendor_id": "0403", "product_id": "6010",
            "bus": "001", "device": "011", "busdev_num": "001:011",
            "usb_path": "pci-0000:00:14.0-usb-0:10",
            "ftdi_serial": "1234-tul", "shared_factory_serial": True,
        }
        active = {"devs": [dev_a]}

        def _dyn_scan(*, busdev_num=None, ftdi_serial=None, usb_path=None):
            devs = [
                d for d in active["devs"]
                if (not usb_path or d["usb_path"] == usb_path)
                and (not busdev_num or d["busdev_num"] == busdev_num)
                and (not ftdi_serial or d["ftdi_serial"] == ftdi_serial)
            ]
            return {
                "usb": {"detected": bool(devs), "devices": devs},
                "jtag": {"detected": len(devs) == 1, "fpga_model": "xc7z020" if len(devs) == 1 else None},
                "hardware_status": "ready" if len(devs) == 1 else "not_ready",
            }

        cfg = GatewayConfig.from_data_dir(self.root / "gw_auto", gateway_id="gw-auto")
        cfg.ensure_dirs()
        seen_cmds = []
        bm = BoardManager(
            config=cfg,
            hardware_scanner=_dyn_scan,
            usb_detector=lambda: {"detected": bool(active["devs"]), "devices": list(active["devs"])},
        )
        prog = FPGAProgrammer(
            config=cfg,
            hardware_scanner=_dyn_scan,
            executable_finder=lambda _n: "/usr/bin/openFPGALoader",
            command_runner=lambda cmd, _t: (seen_cmds.append(list(cmd)), CommandResult(0, "ok", ""))[1],
            board_inventory=bm.inventory,
            board_resolver=bm.get_instance,
        )
        jm = GatewayJobManager(config=cfg, programmer=prog)
        try:
            # 1. Start with one PYNQ board powered on (Lattice stays unattached).
            self.assertEqual(bm.discover_usb_boards(), ["lattice_ecp5_versa_01", "lattice_ice40up5k_mdp", "pynq_z2", "vicharak_shrike_lite_01"])
            st1 = bm.refresh_hardware("pynq_z2")
            self.assertEqual(st1["availability"], "available")
            self.assertEqual(st1["usb_identity"]["usb_path"], dev_a["usb_path"])

            # Reserve board 1 before board 2 turns on.
            bm.reserve_board("pynq_z2", "alice", ttl_seconds=300)

            # 2. Turn on second identical PYNQ-Z2 (same 1234-tul serial, different USB port).
            active["devs"] = [dev_a, dev_b]
            self.assertEqual(bm.discover_usb_boards(), ["lattice_ecp5_versa_01", "lattice_ice40up5k_mdp", "pynq_z2", "pynq_z2_slot2", "vicharak_shrike_lite_01"])
            s_a = bm.refresh_hardware("pynq_z2")
            s_b = bm.refresh_hardware("pynq_z2_slot2")
            self.assertEqual(s_a["availability"], "reserved")
            self.assertEqual(s_a["usb_identity"]["usb_path"], dev_a["usb_path"])
            self.assertEqual(s_b["availability"], "available")
            self.assertEqual(s_b["usb_identity"]["usb_path"], dev_b["usb_path"])

            # 3. JobManager must accept pynq_z2_slot2 and target dev_b's busdev_num.
            bit_slot2 = cfg.jobs_dir / "slot2.bit"
            bit_slot2.write_bytes(_make_fake_bit())
            job = jm.submit_job(
                "pynq_z2_slot2",
                str(bit_slot2),
                metadata={"usb_path": dev_b["usb_path"]},
            )
            self.assertEqual(job["board_id"], "pynq_z2_slot2")
            self.assertEqual(job["status"], "queued")
            done = jm.process_next("pynq_z2_slot2")
            self.assertEqual(done["status"], "programmed")
            self.assertIn("--busdev-num", seen_cmds[0])
            self.assertIn("001:011", seen_cmds[0])

            # 4. Turning board 1 off keeps board 2 available on its own slot.
            active["devs"] = [dev_b]
            bm.discover_usb_boards()
            self.assertEqual(bm.refresh_hardware("pynq_z2")["availability"], "unavailable")
            self.assertEqual(bm.refresh_hardware("pynq_z2_slot2")["availability"], "available")
        finally:
            jm.close()
            bm.close()

        # 5. Server allows programming a pynq_z2 project onto pynq_z2_slot2 (matching profile_id & fpga_part).
        cert, key = self.root / "srv.crt", self.root / "srv.key"
        generate_self_signed_tls_cert(cert, key, hostname="127.0.0.1")
        store = CentralStore(self.root / "srv.db", self.root / "srv_bs")
        store.provision_gateway("gw-multi", "Multi GW")
        store.mark_gateway_online("gw-multi")
        store.upsert_board_status(
            "gw-multi",
            {
                "board_id": "pynq_z2_slot2",
                "display_name": "Digilent / TUL PYNQ-Z2 #2",
                "fpga_part": "xc7z020clg400-1",
                "usb_detected": True,
                "jtag_detected": True,
                "hardware_detected": True,
                "detected_fpga_model": "xc7z020",
                "operational_status": "operational",
                "programming_state": "idle",
                "last_scan_at": datetime.now(timezone.utc).isoformat(),
                "usb_identity": dev_b,
            },
        )
        srv = NexusServer(("127.0.0.1", 0), store, tls_cert=cert, tls_key=key)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            cli = NexusHostClient(f"https://127.0.0.1:{srv.server_address[1]}", ca_cert=cert)
            cli.register_user("alice", "AlicePass!123")
            cli.login("alice", "AlicePass!123")
            boards = cli.list_boards()
            self.assertEqual(boards[0]["board_id"], "pynq_z2_slot2")
            self.assertEqual(boards[0]["profile_id"], "pynq_z2")
            self.assertEqual(boards[0]["availability"], "available")
            cli.reserve_board("pynq_z2_slot2", ttl_seconds=300)
            proj = cli._request_json(
                "POST",
                "/api/v1/projects",
                body={"name": "Blink", "board_id": "pynq_z2"},
            )["project"]
            import hashlib
            bit_bytes = _make_fake_bit()
            sha = hashlib.sha256(bit_bytes).hexdigest()
            ctx = ssl.create_default_context(cafile=str(cert))
            req = urllib.request.Request(
                f"https://127.0.0.1:{srv.server_address[1]}/api/v1/jobs",
                data=bit_bytes,
                method="POST",
                headers={
                    "Authorization": f"Bearer {cli.token}",
                    "X-Board-Id": "pynq_z2_slot2",
                    "X-Project-Id": proj["project_id"],
                    "X-Filename": "blink.bit",
                    "X-Bitstream-SHA256": sha,
                    "Content-Type": "application/octet-stream",
                },
            )
            with urllib.request.urlopen(req, context=ctx, timeout=5) as resp:
                self.assertEqual(resp.status, 202)
                body = json.loads(resp.read().decode("utf-8"))
                self.assertEqual(body["job"]["board_id"], "pynq_z2_slot2")
        finally:
            srv.shutdown()
            srv.server_close()
            t.join(timeout=3)
            store.close()

    def test_auto_discover_missing_or_duplicate_usb_path_still_fails_closed(self) -> None:
        dup_devs = [
            {"vendor_id": "0403", "product_id": "6010", "busdev_num": "001:010", "usb_path": "pci-0000:00:14.0-usb-0:8"},
            {"vendor_id": "0403", "product_id": "6010", "busdev_num": "001:011", "usb_path": "pci-0000:00:14.0-usb-0:8"},
        ]
        cfg = GatewayConfig.from_data_dir(self.root / "gw_dup", gateway_id="gw-dup")
        bm = BoardManager(
            config=cfg,
            hardware_scanner=lambda: {"usb": {"detected": True, "devices": dup_devs}, "jtag": {"detected": False}},
            usb_detector=lambda: {"detected": True, "devices": dup_devs},
        )
        try:
            self.assertEqual(bm.discover_usb_boards(), ["lattice_ecp5_versa_01", "lattice_ice40up5k_mdp", "pynq_z2", "vicharak_shrike_lite_01"])
            st = bm.refresh_hardware("pynq_z2")
            self.assertEqual(st["availability"], "unavailable")
            self.assertEqual(st["error_state"]["code"], "ambiguous_usb_device")
        finally:
            bm.close()


if __name__ == "__main__":
    unittest.main()
