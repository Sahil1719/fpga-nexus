"""M19 tests for configuration-aware MDP physical slot registry (serial-first, usb_path fallback)."""

from __future__ import annotations

import hashlib
import json
import os
import stat
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from pathlib import Path
from unittest import mock

from common.mdp_configs import get_mdp_config, list_mdp_configs
from gateway.config import GatewayConfig
from gateway.hardware.inventory import (
    list_unassigned_devices,
    load_slot_registry,
    validate_slot_entries,
)
from gateway.services.board_manager import BoardManager, BoardStateError
from gateway.services.programmer import CommandResult, FPGAProgrammer, ProgrammingRequest
from server.app import NexusServer
from server.db import CentralStore, ServerStoreError

REPO_ROOT = Path(__file__).resolve().parent.parent
ICE40_BLINK_BIN = REPO_ROOT / "projects" / "ice40up5k_mdp_blink" / "u3_led_blink.bin"


def _mdp_dev(busdev: str, usb_path: str, serial: str | None) -> dict:
    bus, dev = busdev.split(":", 1)
    return {
        "vendor_id": "0403",
        "product_id": "6010",
        "bus": bus,
        "device": dev,
        "busdev_num": busdev,
        "usb_path": usb_path,
        "ftdi_serial": serial,
        "vendor_string": "FTDI",
        "model_string": "Dual_RS232-HS",
        "shared_factory_serial": False,
        "transport": "usb_spi",
    }


def _scan_from_devs(devs_fn):
    def _scanner(busdev_num=None, ftdi_serial=None, usb_path=None, profile=None):
        devs = list(devs_fn())
        if ftdi_serial:
            hits = [d for d in devs if str(d.get("ftdi_serial") or "").lower() == ftdi_serial.lower()]
        elif usb_path:
            hits = [d for d in devs if d.get("usb_path") == usb_path]
        else:
            hits = devs
        ok = len(hits) == 1
        return {
            "usb": {"detected": bool(hits), "devices": hits},
            "jtag": {
                "detected": ok,
                "manufacturer": "lattice" if ok else None,
                "family": "iCE40UP" if ok else None,
                "fpga_model": "iCE40UP5K" if ok else None,
                "idcode": None,
                "error": None if ok else ("Ambiguous USB-SPI devices" if len(hits) > 1 else "No device"),
            },
            "hardware_status": "ready" if ok else "not_ready",
        }
    return _scanner


def _three_slots(with_serials: bool = True):
    return [
        {
            "slot_id": "mdp-01",
            "board_family": "lattice_ice40up5k_mdp",
            "configuration_profile": "mdp_spi_flash",
            "ftdi_serial": "MDP01SPI" if with_serials else None,
            "usb_path": "pci-0000:00:14.0-usb-0:8.3",
            "enabled": True,
            "configuration_verified": True,
        },
        {
            "slot_id": "mdp-02",
            "board_family": "lattice_ice40up5k_mdp",
            "configuration_profile": "mdp_u3_rgb_led",
            "ftdi_serial": "MDP02RGB" if with_serials else None,
            "usb_path": "pci-0000:00:14.0-usb-0:8.1",
            "enabled": True,
            "configuration_verified": True,
        },
        {
            "slot_id": "mdp-03",
            "board_family": "lattice_ice40up5k_mdp",
            "configuration_profile": "mdp_u1_display",
            "ftdi_serial": "MDP03DSP" if with_serials else None,
            "usb_path": "pci-0000:00:14.0-usb-0:10.1",
            "enabled": True,
            "configuration_verified": True,
        },
    ]


class TestM19MdpSlotRegistry(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.cfg = GatewayConfig(
            data_dir=self.tmp / "gw",
            jobs_dir=self.tmp / "gw" / "jobs",
            locks_dir=self.tmp / "gw" / "locks",
            logs_dir=self.tmp / "gw" / "logs",
            db_path=self.tmp / "gw" / "gateway.db",
            allowed_bitstream_dirs=(self.tmp, REPO_ROOT / "projects"),
        )
        self.cfg.ensure_dirs()

    def tearDown(self) -> None:
        self._tmp.cleanup()

    def test_mdp_config_catalog_capabilities_and_spi_flash_locked(self) -> None:
        ids = {c["config_id"] for c in list_mdp_configs()}
        self.assertEqual(ids, {"mdp_spi_flash", "mdp_u3_rgb_led", "mdp_u1_display"})

        spi = get_mdp_config("mdp_spi_flash")
        self.assertFalse(spi.programming_enabled)
        self.assertEqual(spi.supported_programming_methods, ())
        self.assertEqual(spi.allowed_extensions, ())
        self.assertFalse(spi.electronic_jumper_sense)

        rgb = get_mdp_config("mdp_u3_rgb_led")
        self.assertTrue(rgb.programming_enabled)
        self.assertEqual(rgb.supported_targets, ("u3",))
        self.assertEqual(rgb.supported_programming_methods, ("iceprog_cram_s",))
        self.assertFalse(rgb.electronic_jumper_sense)

        disp = get_mdp_config("mdp_u1_display")
        self.assertTrue(disp.programming_enabled)
        self.assertEqual(disp.supported_targets, ("u1",))
        self.assertEqual(disp.supported_programming_methods, ("iceprog_cram_s",))
        self.assertFalse(disp.electronic_jumper_sense)

    def test_validate_slot_entries_rejects_duplicates_and_bad_profiles(self) -> None:
        base = _three_slots(with_serials=True)
        # Duplicate slot_id
        with self.assertRaises(ValueError):
            validate_slot_entries([base[0], {**base[1], "slot_id": "mdp-01"}])
        # Duplicate ftdi_serial
        with self.assertRaises(ValueError):
            validate_slot_entries([base[0], {**base[1], "ftdi_serial": "MDP01SPI"}])
        # Duplicate usb_path
        with self.assertRaises(ValueError):
            validate_slot_entries([base[0], {**base[1], "usb_path": base[0]["usb_path"]}])
        # Unknown configuration_profile
        with self.assertRaises(ValueError):
            validate_slot_entries([{**base[0], "configuration_profile": "mdp_magic"}])

    def test_serial_first_follows_board_across_changed_usb_ports(self) -> None:
        active = {"devs": [_mdp_dev("001:111", "pci-0000:00:14.0-usb-0:8.1", "MDP02RGB")]}
        bm = BoardManager(
            config=self.cfg,
            hardware_scanner=_scan_from_devs(lambda: active["devs"]),
            usb_detector=lambda: {"detected": bool(active["devs"]), "devices": list(active["devs"])},
        )
        try:
            bm.apply_slot_registry(_three_slots(with_serials=True))
            bm.discover_usb_boards()
            s1 = bm.refresh_hardware("mdp-02")
            self.assertEqual(s1["availability"], "available")
            self.assertEqual(s1["last_seen_usb_path"], "pci-0000:00:14.0-usb-0:8.1")
            self.assertFalse(s1["electronic_jumper_sense"])

            # Disconnect -> offline
            active["devs"] = []
            bm.discover_usb_boards()
            s_off = bm.refresh_hardware("mdp-02")
            self.assertEqual(s_off["availability"], "unavailable")
            self.assertFalse(s_off["detected"])
            self.assertIsNone(s_off["usb_identity"])

            # Reconnect on a DIFFERENT USB port & bus:dev -> still recognized automatically as mdp-02!
            active["devs"] = [_mdp_dev("001:145", "pci-0000:00:14.0-usb-0:10.4", "MDP02RGB")]
            bm.discover_usb_boards()
            self.assertEqual(bm.get_unassigned_devices(), [])
            s_moved = bm.refresh_hardware("mdp-02")
            self.assertEqual(s_moved["availability"], "available")
            self.assertEqual(s_moved["usb_identity"]["usb_path"], "pci-0000:00:14.0-usb-0:10.4")
            self.assertEqual(s_moved["usb_identity"]["ftdi_serial"], "MDP02RGB")
            self.assertEqual(s_moved["last_seen_busdev"], "001:145")

            # Programmer targets strictly by serial selector s:0x0403:0x6010:MDP02RGB
            captured = []
            prog = FPGAProgrammer(
                config=self.cfg,
                hardware_scanner=_scan_from_devs(lambda: active["devs"]),
                command_runner=lambda cmd, _t: (captured.append(list(cmd)), CommandResult(0, "Bye.\n", ""))[1],
                executable_finder=lambda name: f"/mock/{name}",
                board_inventory=bm.inventory,
                board_resolver=bm.get_instance,
            )
            res = prog.program(
                ProgrammingRequest(
                    board_id="mdp-02",
                    bitstream_path=str(ICE40_BLINK_BIN),
                    expected_sha256=hashlib.sha256(ICE40_BLINK_BIN.read_bytes()).hexdigest(),
                    job_id="m19-ser-001",
                )
            )
            self.assertEqual(res["status"], "programmed")
            self.assertEqual(
                captured[0],
                ["/mock/iceprog", "-d", "s:0x0403:0x6010:MDP02RGB", "-I", "A", "-S", str(ICE40_BLINK_BIN)],
            )
        finally:
            bm.close()

    def test_usb_path_fallback_port_change_and_no_serial_stealing(self) -> None:
        active = {"devs": [_mdp_dev("001:084", "pci-0000:00:14.0-usb-0:8.1", None)]}
        bm = BoardManager(
            config=self.cfg,
            hardware_scanner=_scan_from_devs(lambda: active["devs"]),
            usb_detector=lambda: {"detected": bool(active["devs"]), "devices": list(active["devs"])},
        )
        try:
            bm.apply_slot_registry(_three_slots(with_serials=False))
            bm.discover_usb_boards()
            self.assertEqual(bm.refresh_hardware("mdp-02")["availability"], "available")

            # Moved unserialized board to a new port -> old slot offline, new port unassigned!
            active["devs"] = [_mdp_dev("001:090", "pci-0000:00:14.0-usb-0:9.3", None)]
            bm.discover_usb_boards()
            self.assertFalse(bm.refresh_hardware("mdp-02")["detected"])
            un = bm.get_unassigned_devices()
            self.assertEqual(len(un), 1)
            self.assertEqual(un[0]["reason"], "unregistered_usb_path")
            self.assertEqual(un[0]["usb_path"], "pci-0000:00:14.0-usb-0:9.3")

            # Serialized unknown board plugged into mdp-02's old usb_path must NOT be stolen!
            active["devs"] = [_mdp_dev("001:091", "pci-0000:00:14.0-usb-0:8.1", "MDP99NEW")]
            bm.discover_usb_boards()
            self.assertFalse(bm.refresh_hardware("mdp-02")["detected"])
            un2 = bm.get_unassigned_devices()
            self.assertEqual(len(un2), 1)
            self.assertEqual(un2[0]["reason"], "unregistered_serial")
            self.assertEqual(un2[0]["ftdi_serial"], "MDP99NEW")
        finally:
            bm.close()

    def test_three_simultaneous_slots_spi_flash_blocked_and_duplicate_fail_closed(self) -> None:
        active = {
            "devs": [
                _mdp_dev("001:112", "pci-0000:00:14.0-usb-0:9.1", "MDP01SPI"),
                _mdp_dev("001:111", "pci-0000:00:14.0-usb-0:9.2", "MDP02RGB"),
                _mdp_dev("001:108", "pci-0000:00:14.0-usb-0:9.3", "MDP03DSP"),
            ]
        }
        bm = BoardManager(
            config=self.cfg,
            hardware_scanner=_scan_from_devs(lambda: active["devs"]),
            usb_detector=lambda: {"detected": True, "devices": list(active["devs"])},
        )
        try:
            bm.apply_slot_registry(_three_slots(with_serials=True))
            bm.discover_usb_boards()
            s1 = bm.refresh_hardware("mdp-01")
            s2 = bm.refresh_hardware("mdp-02")
            s3 = bm.refresh_hardware("mdp-03")
            # MDP-01 SPI Flash is detected over USB, but programming_enabled=False and Reserve unavailable
            self.assertTrue(s1["usb_detected"])
            self.assertFalse(s1["programming_enabled"])
            self.assertEqual(s1["availability"], "unavailable")
            self.assertEqual(s1["display_status"], "NOT IMPLEMENTED")
            # MDP-02 & MDP-03 are independently available
            self.assertEqual(s2["availability"], "available")
            self.assertEqual(s2["configuration_profile"], "mdp_u3_rgb_led")
            self.assertEqual(s3["availability"], "available")
            self.assertEqual(s3["configuration_profile"], "mdp_u1_display")
            self.assertEqual(bm.get_unassigned_devices(), [])

            # Programmer strictly refuses mdp-01 without invoking iceprog
            called = []
            prog = FPGAProgrammer(
                config=self.cfg,
                hardware_scanner=_scan_from_devs(lambda: active["devs"]),
                command_runner=lambda cmd, _t: (called.append(cmd), CommandResult(0, "", ""))[1],
                executable_finder=lambda name: f"/mock/{name}",
                board_inventory=bm.inventory,
                board_resolver=bm.get_instance,
            )
            res_spi = prog.program(
                ProgrammingRequest(
                    board_id="mdp-01",
                    bitstream_path=str(ICE40_BLINK_BIN),
                    expected_sha256=hashlib.sha256(ICE40_BLINK_BIN.read_bytes()).hexdigest(),
                    job_id="m19-spi-block",
                )
            )
            self.assertEqual(res_spi["status"], "failed")
            self.assertEqual(res_spi["error"]["code"], "programming_method_unavailable")
            self.assertEqual(called, [])

            # Duplicate live serial MUST fail closed!
            active["devs"] = [
                _mdp_dev("001:120", "pci-0000:00:14.0-usb-0:9.2", "MDP02RGB"),
                _mdp_dev("001:121", "pci-0000:00:14.0-usb-0:9.4", "MDP02RGB"),
            ]
            bm.discover_usb_boards()
            s_dup = bm.refresh_hardware("mdp-02")
            self.assertFalse(s_dup["detected"])
            self.assertEqual(s_dup["availability"], "unavailable")
            self.assertEqual(s_dup["error_state"]["code"], "ambiguous_usb_device")
            self.assertEqual(
                {u["reason"] for u in bm.get_unassigned_devices()},
                {"duplicate_serial"},
            )
            res_dup = prog.program(
                ProgrammingRequest(
                    board_id="mdp-02",
                    bitstream_path=str(ICE40_BLINK_BIN),
                    expected_sha256=hashlib.sha256(ICE40_BLINK_BIN.read_bytes()).hexdigest(),
                    job_id="m19-dup-block",
                )
            )
            self.assertEqual(res_dup["status"], "failed")
            self.assertEqual(res_dup["error"]["code"], "ambiguous_usb_device")
            self.assertEqual(called, [])
        finally:
            bm.close()

    def test_restart_persistence_preserves_slot_identities_with_subset_attached(self) -> None:
        bm1 = BoardManager(
            config=self.cfg,
            hardware_scanner=_scan_from_devs(lambda: []),
            usb_detector=lambda: {"detected": False, "devices": []},
        )
        bm1.apply_slot_registry(_three_slots(with_serials=True))
        slots_file = self.cfg.data_dir / "slots.json"
        self.assertTrue(slots_file.is_file())
        self.assertEqual(stat.S_IMODE(slots_file.stat().st_mode), 0o600)
        bm1.close()

        # Simulate gateway restart with ONLY mdp-03 plugged into a totally new port!
        only_disp = [_mdp_dev("001:200", "pci-0000:00:14.0-usb-0:4.2", "MDP03DSP")]
        bm2 = BoardManager(
            config=self.cfg,
            hardware_scanner=_scan_from_devs(lambda: only_disp),
            usb_detector=lambda: {"detected": True, "devices": only_disp},
        )
        try:
            bm2.discover_usb_boards()
            self.assertEqual(bm2.refresh_hardware("mdp-01")["availability"], "unavailable")
            self.assertFalse(bm2.refresh_hardware("mdp-01")["detected"])
            self.assertFalse(bm2.refresh_hardware("mdp-02")["detected"])
            s3 = bm2.refresh_hardware("mdp-03")
            self.assertEqual(s3["availability"], "available")
            self.assertEqual(s3["configuration_profile"], "mdp_u1_display")
            # Dynamic lattice_ice40up5k_mdp auto-slot was NOT recreated
            self.assertNotIn("lattice_ice40up5k_mdp", bm2.inventory)
        finally:
            bm2.close()

    def test_apply_slot_registry_refuses_mutating_busy_slot(self) -> None:
        bm = BoardManager(
            config=self.cfg,
            hardware_scanner=_scan_from_devs(lambda: []),
            usb_detector=lambda: {"detected": False, "devices": []},
        )
        try:
            bm.apply_slot_registry(_three_slots(with_serials=True))
            with bm._lock:
                bm._conn.execute("UPDATE board_states SET programming_state='programming' WHERE board_id='mdp-02'")
                bm._conn.commit()
            with self.assertRaises(BoardStateError) as ctx:
                bm.apply_slot_registry([_three_slots(with_serials=True)[0]])
            self.assertEqual(ctx.exception.code, "board_busy")
        finally:
            bm.close()

    def test_server_slot_crud_constraints_sanitization_and_guards(self) -> None:
        store = CentralStore(self.tmp / "srv" / "central.db", self.tmp / "srv" / "bitstreams")
        srv = NexusServer(("127.0.0.1", 0), store, allow_self_register=False)
        port = srv.server_address[1]
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            store.create_user("admin1", "AdminPass!12345", role="admin")
            store.create_user("alice", "AlicePass!12345", role="user")
            store.provision_gateway("gw-test-01", "Test Gateway")
            store.mark_gateway_online("gw-test-01")
            adm_tok = store.login("admin1", "AdminPass!12345")["token"]
            usr_tok = store.login("alice", "AlicePass!12345")["token"]

            def req(method: str, path: str, token: str, body=None, headers=None):
                hdrs = {"Authorization": f"Bearer {token}", **(headers or {})}
                data = None
                if body is not None:
                    data = json.dumps(body).encode()
                    hdrs["Content-Type"] = "application/json"
                r = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=data, headers=hdrs, method=method)
                try:
                    with urllib.request.urlopen(r, timeout=5) as resp:
                        return resp.status, json.loads(resp.read().decode())
                except urllib.error.HTTPError as e:
                    return e.code, json.loads(e.read().decode())

            # Non-admin denied on admin slots endpoint
            st, _ = req("GET", "/api/v1/admin/slots", usr_tok)
            self.assertEqual(st, 403)

            # Create all 3 slots
            for s in _three_slots(with_serials=True):
                st, payload = req("POST", "/api/v1/admin/slots", adm_tok, {**s, "gateway_id": "gw-test-01"})
                self.assertEqual(st, 201, payload)
                self.assertFalse(payload["slot"]["electronic_jumper_sense"])

            # Duplicate serial & duplicate usb_path rejected (409)
            st_dup_s, err_s = req("POST", "/api/v1/admin/slots", adm_tok, {
                "slot_id": "mdp-04", "gateway_id": "gw-test-01",
                "configuration_profile": "mdp_u3_rgb_led", "ftdi_serial": "mdp02rgb",
            })
            self.assertEqual(st_dup_s, 409)
            self.assertEqual(err_s["error"]["code"], "duplicate_serial")

            st_dup_p, err_p = req("POST", "/api/v1/admin/slots", adm_tok, {
                "slot_id": "mdp-05", "gateway_id": "gw-test-01",
                "configuration_profile": "mdp_u1_display", "usb_path": "pci-0000:00:14.0-usb-0:8.1",
            })
            self.assertEqual(st_dup_p, 409)
            self.assertEqual(err_p["error"]["code"], "duplicate_usb_path")

            # Report all 3 online from gateway
            for sid, ser, up, cfg, pe in [
                ("mdp-01", "MDP01SPI", "pci-0000:00:14.0-usb-0:8.3", "mdp_spi_flash", False),
                ("mdp-02", "MDP02RGB", "pci-0000:00:14.0-usb-0:8.1", "mdp_u3_rgb_led", True),
                ("mdp-03", "MDP03DSP", "pci-0000:00:14.0-usb-0:10.1", "mdp_u1_display", True),
            ]:
                store.upsert_board_status("gw-test-01", {
                    "board_id": sid,
                    "display_name": sid,
                    "fpga_part": "iCE40UP5K-UWG30",
                    "usb_detected": True,
                    "jtag_detected": True,
                    "hardware_detected": pe,
                    "detected_fpga_model": "ice40up5k",
                    "operational_status": "operational" if pe else "offline",
                    "programming_state": "idle",
                    "configuration_profile": cfg,
                    "usb_identity": {"busdev_num": "001:111", "usb_path": up, "ftdi_serial": ser},
                    "last_scan_at": "2026-12-30T07:00:00+00:00",
                })

            # Non-admin board list exposes capabilities, strips internal serial/usb_path
            st_b, b_data = req("GET", "/api/v1/boards", usr_tok)
            self.assertEqual(st_b, 200)
            by_id = {b["board_id"]: b for b in b_data["boards"]}
            self.assertEqual(by_id["mdp-01"]["display_status"], "NOT IMPLEMENTED")
            self.assertFalse(by_id["mdp-01"]["programming_enabled"])
            self.assertEqual(by_id["mdp-02"]["availability"], "available")
            self.assertEqual(by_id["mdp-02"]["configuration_profile"], "mdp_u3_rgb_led")
            self.assertFalse(by_id["mdp-02"]["electronic_jumper_sense"])
            self.assertNotIn("registered_ftdi_serial", by_id["mdp-02"])
            self.assertNotIn("registered_usb_path", by_id["mdp-02"])
            self.assertNotIn("usb_identity", by_id["mdp-02"])

            # Reserve mdp-01 (SPI Flash) MUST be rejected!
            st_r1, e_r1 = req("POST", "/api/v1/boards/mdp-01/reserve", usr_tok, {"ttl_seconds": 600})
            self.assertEqual(st_r1, 409)
            self.assertEqual(e_r1["error"]["code"], "programming_method_unavailable")

            # Reserve mdp-02 (RGB+LED) succeeds; incompatible X-Required-Configuration rejected!
            st_r2, _ = req("POST", "/api/v1/boards/mdp-02/reserve", usr_tok, {"ttl_seconds": 600})
            self.assertEqual(st_r2, 200)
            raw_bin = ICE40_BLINK_BIN.read_bytes()
            sha = hashlib.sha256(raw_bin).hexdigest()
            job_req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/v1/jobs",
                data=raw_bin,
                headers={
                    "Authorization": f"Bearer {usr_tok}",
                    "X-Board-Id": "mdp-02",
                    "X-Filename": "u3_led_blink.bin",
                    "X-Bitstream-SHA256": sha,
                    "X-Required-Configuration": "mdp_u1_display",
                    "Content-Length": str(len(raw_bin)),
                },
                method="POST",
            )
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(job_req, timeout=5)
            self.assertEqual(ctx.exception.code, 400)
            err_cfg = json.loads(ctx.exception.read().decode())
            self.assertEqual(err_cfg["error"]["code"], "configuration_mismatch")

            # Release & PATCH & DELETE work cleanly
            st_rel, _ = req("POST", "/api/v1/boards/mdp-02/release", usr_tok, {})
            self.assertEqual(st_rel, 200)
            st_pat, p_out = req("PATCH", "/api/v1/admin/slots/mdp-02", adm_tok, {"enabled": False})
            self.assertEqual(st_pat, 200)
            self.assertFalse(p_out["slot"]["enabled"])
            st_del, _ = req("DELETE", "/api/v1/admin/slots/mdp-01", adm_tok)
            self.assertEqual(st_del, 200)
        finally:
            srv.shutdown()
            srv.server_close()
            store.close()

    def test_empty_registry_unserialized_boards_and_no_enumeration_guessing(self) -> None:
        # Persist explicit empty strict-mode slots.json (no EEPROM serials programmed yet!)
        slots_file = self.cfg.data_dir / "slots.json"
        slots_file.write_text(
            json.dumps({"version": 1, "managed_families": ["lattice_ice40up5k_mdp"], "slots": []}),
            encoding="utf-8",
        )
        three_blank = [
            _mdp_dev("001:115", "pci-0000:00:14.0-usb-0:10.1", None),
            _mdp_dev("001:116", "pci-0000:00:14.0-usb-0:8.1", None),
            _mdp_dev("001:117", "pci-0000:00:14.0-usb-0:8.3", None),
            # Non-MDP 0403:6010 (PYNQ-Z2) must NEVER appear as an unassigned MDP device.
            {
                "vendor_id": "0403", "product_id": "6010", "bus": "001", "device": "040",
                "busdev_num": "001:040", "usb_path": "pci-0000:00:14.0-usb-0:3.1",
                "ftdi_serial": "1234-tul", "vendor_string": "Digilent",
                "model_string": "Digilent_Adept_USB_Device", "shared_factory_serial": True,
                "transport": "usb_jtag",
            },
        ]
        active = {"devs": list(three_blank)}
        bm = BoardManager(
            config=self.cfg,
            hardware_scanner=_scan_from_devs(lambda: active["devs"]),
            usb_detector=lambda: {"detected": bool(active["devs"]), "devices": list(active["devs"])},
        )
        try:
            # 3 unserialized MDP devices connected: ALL 3 unassigned, ZERO dynamic MDP slots!
            ids = bm.discover_usb_boards()
            self.assertFalse(any(b.startswith("lattice_ice40up5k_mdp") for b in ids))
            un3 = bm.get_unassigned_devices()
            self.assertEqual(len(un3), 3)
            self.assertEqual({u["reason"] for u in un3}, {"unregistered_usb_path"})
            self.assertEqual({u["usb_path"] for u in un3}, {
                "pci-0000:00:14.0-usb-0:10.1",
                "pci-0000:00:14.0-usb-0:8.1",
                "pci-0000:00:14.0-usb-0:8.3",
            })

            # 1 unserialized MDP device connected -> still unassigned, never guessed!
            active["devs"] = [three_blank[0]]
            bm.discover_usb_boards()
            self.assertEqual(len(bm.get_unassigned_devices()), 1)

            # 2 unserialized MDP devices sharing duplicate usb_path -> fail closed as duplicate_usb_path
            active["devs"] = [
                _mdp_dev("001:130", "pci-0000:00:14.0-usb-0:8.1", None),
                _mdp_dev("001:131", "pci-0000:00:14.0-usb-0:8.1", None),
            ]
            bm.discover_usb_boards()
            un_dup = bm.get_unassigned_devices()
            self.assertEqual(len(un_dup), 2)
            self.assertEqual({u["reason"] for u in un_dup}, {"duplicate_usb_path"})

            # Deleting all slots via apply_slot_registry([]) keeps MDP family strictly managed.
            bm.apply_slot_registry([_three_slots(with_serials=False)[0]])
            bm.apply_slot_registry([])
            active["devs"] = [three_blank[0]]
            ids_after_clear = bm.discover_usb_boards()
            self.assertFalse(any(b.startswith("lattice_ice40up5k_mdp") for b in ids_after_clear))
            self.assertEqual(len(bm.get_unassigned_devices()), 1)
        finally:
            bm.close()

    def test_unpinned_slot_skips_scan_and_serial_override_blocked(self) -> None:
        scan_calls = []
        active = {"devs": [_mdp_dev("001:111", "pci-0000:00:14.0-usb-0:8.1", "MDP02RGB")]}

        def _counting_scan(busdev_num=None, ftdi_serial=None, usb_path=None, profile=None):
            scan_calls.append((busdev_num, ftdi_serial, usb_path))
            return _scan_from_devs(lambda: active["devs"])(busdev_num, ftdi_serial, usb_path, profile)

        bm = BoardManager(
            config=self.cfg,
            hardware_scanner=_counting_scan,
            usb_detector=lambda: {"detected": True, "devices": list(active["devs"])},
        )
        try:
            unpinned = {
                "slot_id": "mdp-unpinned",
                "board_family": "lattice_ice40up5k_mdp",
                "configuration_profile": "mdp_u3_rgb_led",
                "ftdi_serial": None,
                "usb_path": None,
                "enabled": True,
                "configuration_verified": False,
            }
            pinned = _three_slots(with_serials=True)[1]
            bm.apply_slot_registry([unpinned, pinned])
            s_un = bm.refresh_hardware("mdp-unpinned")
            self.assertFalse(s_un["detected"])
            self.assertEqual(s_un["availability"], "unavailable")
            self.assertEqual(scan_calls, [])

            # Serialized slot rejects caller attempt to override ftdi_serial to a different board!
            prog = FPGAProgrammer(
                config=self.cfg,
                hardware_scanner=_counting_scan,
                command_runner=lambda cmd, _t: CommandResult(0, "Bye.\n", ""),
                executable_finder=lambda name: f"/mock/{name}",
                board_inventory=bm.inventory,
                board_resolver=bm.get_instance,
            )
            res = prog.program(
                ProgrammingRequest(
                    board_id="mdp-02",
                    bitstream_path=str(ICE40_BLINK_BIN),
                    expected_sha256=hashlib.sha256(ICE40_BLINK_BIN.read_bytes()).hexdigest(),
                    ftdi_serial="MDP03DSP",
                    job_id="m19-override-block",
                )
            )
            self.assertEqual(res["status"], "failed")
            self.assertEqual(res["error"]["code"], "invalid_usb_selector")
            self.assertEqual(scan_calls, [])
        finally:
            bm.close()

    def test_get_slot_does_not_mutate_and_reserved_slot_cannot_reconfigure(self) -> None:
        store = CentralStore(self.tmp / "srv2" / "central.db", self.tmp / "srv2" / "bitstreams")
        srv = NexusServer(("127.0.0.1", 0), store, allow_self_register=False)
        port = srv.server_address[1]
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            store.create_user("admin2", "AdminPass!12345", role="admin")
            bob_user = store.create_user("bob", "BobPass!123456", role="user")
            store.provision_gateway("gw-test-02", "Test Gateway 2")
            store.mark_gateway_online("gw-test-02")
            adm_tok = store.login("admin2", "AdminPass!12345")["token"]
            usr_tok = store.login("bob", "BobPass!123456")["token"]

            def req(method: str, path: str, token: str, body=None):
                hdrs = {"Authorization": f"Bearer {token}"}
                data = None
                if body is not None:
                    data = json.dumps(body).encode()
                    hdrs["Content-Type"] = "application/json"
                r = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=data, headers=hdrs, method=method)
                try:
                    with urllib.request.urlopen(r, timeout=5) as resp:
                        return resp.status, json.loads(resp.read().decode())
                except urllib.error.HTTPError as e:
                    return e.code, json.loads(e.read().decode())

            st, _ = req("POST", "/api/v1/admin/slots", adm_tok, {**_three_slots(with_serials=True)[1], "gateway_id": "gw-test-02"})
            self.assertEqual(st, 201)

            # GET /api/v1/admin/slots/<id> must NOT mutate (formerly leaked PATCH handler inside do_GET!).
            st_get, _ = req("GET", "/api/v1/admin/slots/mdp-02", adm_tok, {"enabled": False})
            self.assertEqual(st_get, 404)
            st_list, s_list = req("GET", "/api/v1/admin/slots", adm_tok)
            self.assertEqual(st_list, 200)
            self.assertTrue(s_list["slots"][0]["enabled"])

            # Reserve mdp-02, then verify configuration_profile / ftdi_serial mutation is blocked (409 board_reserved).
            store.upsert_board_status("gw-test-02", {
                "board_id": "mdp-02", "display_name": "mdp-02", "fpga_part": "iCE40UP5K-UWG30",
                "usb_detected": True, "jtag_detected": True, "hardware_detected": True,
                "detected_fpga_model": "ice40up5k", "operational_status": "operational",
                "programming_state": "idle", "configuration_profile": "mdp_u3_rgb_led",
                "usb_identity": {"busdev_num": "001:111", "usb_path": "pci-0000:00:14.0-usb-0:8.1", "ftdi_serial": "MDP02RGB"},
                "last_scan_at": "2026-12-30T07:00:00+00:00",
            })
            st_res, _ = req("POST", "/api/v1/boards/mdp-02/reserve", usr_tok, {"ttl_seconds": 600})
            self.assertEqual(st_res, 200)
            st_mut, e_mut = req("PATCH", "/api/v1/admin/slots/mdp-02", adm_tok, {"configuration_profile": "mdp_spi_flash"})
            self.assertEqual(st_mut, 409)
            self.assertEqual(e_mut["error"]["code"], "board_reserved")
            st_mut_s, e_mut_s = req("PATCH", "/api/v1/admin/slots/mdp-02", adm_tok, {"ftdi_serial": "MDP99ALT"})
            self.assertEqual(st_mut_s, 409)
            self.assertEqual(e_mut_s["error"]["code"], "board_reserved")
            # Active job check: disabling or mutating while job queued/programming is blocked (409 board_busy).
            store.create_remote_job(
                job_id="m19-busy-001", user=bob_user,
                board_id="mdp-02", filename="u3_led_blink.bin",
                bitstream_path=str(self.tmp / "srv2" / "bitstreams" / "m19-busy-001.bin"),
                size_bytes=104090, sha256="0" * 64, fpga_part="iCE40UP5K-UWG30",
            )
            st_dis, e_dis = req("PATCH", "/api/v1/admin/slots/mdp-02", adm_tok, {"enabled": False})
            self.assertEqual(st_dis, 409)
            self.assertEqual(e_dis["error"]["code"], "board_busy")
            # Delete blocked while reserved / active job exists
            st_del_busy, e_del_busy = req("DELETE", "/api/v1/admin/slots/mdp-02", adm_tok)
            self.assertEqual(st_del_busy, 409)
            self.assertIn(e_del_busy["error"]["code"], ("board_reserved", "board_busy"))
        finally:
            srv.shutdown()
            srv.server_close()
            store.close()

    def test_m19_1_admin_portal_workflows_jumper_status_and_ui_contract(self) -> None:
        # Jumper documentation honesty & discrepancy marker (Task 4)
        cfgs = {c["config_id"]: c for c in list_mdp_configs()}
        for cid in ("mdp_spi_flash", "mdp_u3_rgb_led", "mdp_u1_display"):
            self.assertEqual(cfgs[cid]["jumper_verification_status"], "physical_verification_required")
            self.assertIn("REQUIRES PHYSICAL VERIFICATION", cfgs[cid]["jumper_summary"])
        self.assertIn("Discrepancy", cfgs["mdp_u3_rgb_led"]["jumper_summary"])
        self.assertIn("J26=1-2 omitted", cfgs["mdp_u3_rgb_led"]["jumper_summary"])

        # Static Admin UI contract (Tasks 1, 2, 3, 5)
        html = (REPO_ROOT / "web" / "index.html").read_text(encoding="utf-8")
        admin_js = (REPO_ROOT / "web" / "static" / "js" / "admin.js").read_text(encoding="utf-8")
        api_js = (REPO_ROOT / "web" / "static" / "js" / "api.js").read_text(encoding="utf-8")
        app_js = (REPO_ROOT / "web" / "static" / "js" / "app.js").read_text(encoding="utf-8")
        for label, src in (("admin.js", admin_js), ("api.js", api_js), ("app.js", app_js)):
            self.assertNotIn("innerHTML", src, f"{label} must never use innerHTML")
        self.assertEqual(html.count("?v=20261230.3"), 4)
        required_ids = (
            "a-btn-create-slot", "a-slots-tbody", "a-unassigned-tbody",
            "slot-modal", "slot-modal-title", "slot-modal-desc", "slot-form",
            "slot-mode", "slot-orig-id", "slot-orig-cfg",
            "slot-assign-diag", "slot-assign-diag-grid",
            "slot-assign-mode-row", "slot-assign-target",
            "slot-existing-wrap", "slot-existing-select",
            "slot-new-id-wrap", "slot-id", "slot-gateway",
            "slot-display-name", "slot-config-profile", "slot-config-preview",
            "slot-ftdi-serial", "slot-usb-path", "slot-notes",
            "slot-enabled", "slot-cfg-verified",
            "slot-error", "slot-cancel", "slot-save",
        )
        for dom_id in required_ids:
            self.assertIn(f'id="{dom_id}"', html, f"Missing DOM id '{dom_id}' in web/index.html")
        for token in (
            "Ambiguous — blocked",
            "Delete Physical Slot",
            "Change Configuration Profile",
            'admin-portal',
            "adminCreateSlot",
            "adminUpdateSlot",
            "adminDeleteSlot",
        ):
            self.assertIn(token, admin_js)

        # Full REST workflow behind Admin Portal: RBAC, create, assign existing, edit, profile change, toggle, delete
        store = CentralStore(self.tmp / "srv3" / "central.db", self.tmp / "srv3" / "bitstreams")
        srv = NexusServer(("127.0.0.1", 0), store, allow_self_register=False)
        port = srv.server_address[1]
        th = threading.Thread(target=srv.serve_forever, daemon=True)
        th.start()
        try:
            store.create_user("adm3", "AdminPass!12345", role="admin")
            store.create_user("usr3", "UserPass!123456", role="user")
            store.provision_gateway("gw-test-03", "Test Gateway 3")
            store.mark_gateway_online("gw-test-03")
            adm_tok = store.login("adm3", "AdminPass!12345")["token"]
            usr_tok = store.login("usr3", "UserPass!123456")["token"]

            def req(method: str, path: str, token: str, body=None):
                hdrs = {"Authorization": f"Bearer {token}"}
                data = None
                if body is not None:
                    data = json.dumps(body).encode()
                    hdrs["Content-Type"] = "application/json"
                r = urllib.request.Request(f"http://127.0.0.1:{port}{path}", data=data, headers=hdrs, method=method)
                try:
                    with urllib.request.urlopen(r, timeout=5) as resp:
                        return resp.status, json.loads(resp.read().decode())
                except urllib.error.HTTPError as e:
                    return e.code, json.loads(e.read().decode())

            # Non-admin denied on every slot management method
            for m, p, b in (
                ("GET", "/api/v1/admin/slots", None),
                ("POST", "/api/v1/admin/slots", {"slot_id": "mdp-x", "gateway_id": "gw-test-03", "configuration_profile": "mdp_u3_rgb_led"}),
                ("PATCH", "/api/v1/admin/slots/mdp-x", {"enabled": False}),
                ("DELETE", "/api/v1/admin/slots/mdp-x", None),
            ):
                st_rbac, _ = req(m, p, usr_tok, b)
                self.assertEqual(st_rbac, 403, f"Expected 403 for user {m} {p}")

            # Seed unassigned devices & check admin board payload exposes mdp_configs + unassigned_devices
            store.set_unassigned_devices("gw-test-03", [{
                "board_family": "lattice_ice40up5k_mdp",
                "vendor_id": "0403", "product_id": "6010",
                "busdev_num": "001:116",
                "usb_path": "pci-0000:00:14.0-usb-0:8.1",
                "ftdi_serial": None,
                "vendor_string": "FTDI", "model_string": "Dual_RS232-HS",
                "reason": "unregistered_usb_path",
            }])
            st_ab, ab = req("GET", "/api/v1/admin/boards", adm_tok)
            self.assertEqual(st_ab, 200)
            self.assertEqual(len(ab["unassigned_devices"]), 1)
            self.assertEqual(len(ab["mdp_configs"]), 3)

            # Create slot with blank identity (unpinned) and unverified attestation
            st_c, c_res = req("POST", "/api/v1/admin/slots", adm_tok, {
                "slot_id": "mdp-02",
                "gateway_id": "gw-test-03",
                "display_name": "Bench RGB",
                "configuration_profile": "mdp_u3_rgb_led",
                "configuration_verified": False,
                "enabled": True,
            })
            self.assertEqual(st_c, 201, c_res)
            self.assertFalse(c_res["slot"]["configuration_verified"])

            # Assign unassigned device usb_path to existing slot via PATCH
            st_as, as_res = req("PATCH", "/api/v1/admin/slots/mdp-02", adm_tok, {
                "usb_path": "pci-0000:00:14.0-usb-0:8.1",
                "ftdi_serial": None,
                "display_name": "MDP-02 RGB Bench",
                "notes": "Verified J26 1-2 & 3-4",
                "configuration_verified": True,
            })
            self.assertEqual(st_as, 200, as_res)
            self.assertEqual(as_res["slot"]["usb_path"], "pci-0000:00:14.0-usb-0:8.1")
            self.assertTrue(as_res["slot"]["configuration_verified"])
            self.assertEqual(as_res["slot"]["notes"], "Verified J26 1-2 & 3-4")

            # Change configuration profile -> mdp_spi_flash disables programming & strips allowed_extensions
            st_sw, sw_res = req("PATCH", "/api/v1/admin/slots/mdp-02", adm_tok, {
                "configuration_profile": "mdp_spi_flash",
                "configuration_verified": False,
            })
            self.assertEqual(st_sw, 200, sw_res)
            self.assertFalse(sw_res["slot"]["programming_enabled"])
            self.assertFalse(sw_res["slot"]["configuration_verified"])
            _, ub = req("GET", "/api/v1/boards", usr_tok)
            row = next(b for b in ub["boards"] if b["board_id"] == "mdp-02")
            self.assertEqual(row["allowed_extensions"], [])
            self.assertEqual(row["display_status"], "NOT IMPLEMENTED")
            self.assertNotIn("registered_usb_path", row)
            self.assertNotIn("last_seen_busdev", row)

            # Audit log recorded configuration_verified cleanly
            aud = store.list_audit_logs(limit=30)
            upd_events = [a for a in aud if a["action"] == "slot_update" and a["resource_id"] == "mdp-02"]
            self.assertTrue(len(upd_events) >= 2)
            self.assertIn("configuration_verified", json.dumps(upd_events[0]["details"]))

            # Toggle disabled & delete cleanly
            st_dis, dis_res = req("PATCH", "/api/v1/admin/slots/mdp-02", adm_tok, {"enabled": False})
            self.assertEqual(st_dis, 200)
            self.assertFalse(dis_res["slot"]["enabled"])
            st_del, del_res = req("DELETE", "/api/v1/admin/slots/mdp-02", adm_tok)
            self.assertEqual(st_del, 200)
            self.assertEqual(del_res["status"], "deleted")
        finally:
            srv.shutdown()
            srv.server_close()
            store.close()

    def test_m21_registered_unserialized_slots_disabled_mdp01_and_exact_commands(self) -> None:
        """M21: disabled mdp-01 stays hidden from unassigned and blocked; mdp-02/03 pin exact usb_path."""
        slots = [
            {
                "slot_id": "mdp-01",
                "display_name": "MDP-01: SPI Flash (Discovery-Only)",
                "board_family": "lattice_ice40up5k_mdp",
                "configuration_profile": "mdp_spi_flash",
                "ftdi_serial": None,
                "usb_path": "pci-0000:00:14.0-usb-0:8.3",
                "enabled": False,
                "configuration_verified": False,
            },
            {
                "slot_id": "mdp-02",
                "display_name": "MDP-02: U3 RGB + Discrete LEDs",
                "board_family": "lattice_ice40up5k_mdp",
                "configuration_profile": "mdp_u3_rgb_led",
                "ftdi_serial": None,
                "usb_path": "pci-0000:00:14.0-usb-0:8.1",
                "enabled": True,
                "configuration_verified": False,
            },
            {
                "slot_id": "mdp-03",
                "display_name": "MDP-03: U1 Display / MIPI DSI",
                "board_family": "lattice_ice40up5k_mdp",
                "configuration_profile": "mdp_u1_display",
                "ftdi_serial": None,
                "usb_path": "pci-0000:00:14.0-usb-0:10.1",
                "enabled": True,
                "configuration_verified": True,
            },
        ]
        live_devs = [
            _mdp_dev("001:117", "pci-0000:00:14.0-usb-0:8.3", None),
            _mdp_dev("001:120", "pci-0000:00:14.0-usb-0:8.1", None),
            _mdp_dev("001:121", "pci-0000:00:14.0-usb-0:10.1", None),
        ]
        active = {"devs": list(live_devs)}

        bm = BoardManager(
            config=self.cfg,
            hardware_scanner=_scan_from_devs(lambda: active["devs"]),
            usb_detector=lambda: {"detected": True, "devices": list(active["devs"])},
        )
        try:
            bm.apply_slot_registry(slots)
            bm.discover_usb_boards()
            # Disabled mdp-01 matches its registered usb_path and must NOT appear as unassigned.
            self.assertEqual(bm.get_unassigned_devices(), [])
            s1 = bm.refresh_hardware("mdp-01")
            s2 = bm.refresh_hardware("mdp-02")
            s3 = bm.refresh_hardware("mdp-03")
            self.assertEqual(s1["availability"], "unavailable")
            self.assertFalse(s1["enabled"])
            self.assertFalse(s1["programming_enabled"])
            self.assertEqual(s2["availability"], "available")
            self.assertEqual(s2["last_seen_busdev"], "001:120")
            self.assertEqual(s3["availability"], "available")
            self.assertEqual(s3["last_seen_busdev"], "001:121")

            # Unknown extra unserialized FTDI device is reported unassigned and never substituted.
            active["devs"] = [*live_devs, _mdp_dev("001:125", "pci-0000:00:14.0-usb-0:9.2", None)]
            bm.discover_usb_boards()
            un = bm.get_unassigned_devices()
            self.assertEqual(len(un), 1)
            self.assertEqual(un[0]["usb_path"], "pci-0000:00:14.0-usb-0:9.2")
            self.assertEqual(un[0]["reason"], "unregistered_usb_path")

            # Restore exact 3 devices and verify programmer commands + mdp-01 rejection.
            active["devs"] = list(live_devs)
            called = []
            prog = FPGAProgrammer(
                config=self.cfg,
                hardware_scanner=_scan_from_devs(lambda: active["devs"]),
                command_runner=lambda cmd, _t: (called.append(list(cmd)), CommandResult(0, "Bye.\n", ""))[1],
                executable_finder=lambda name: f"/mock/{name}",
                board_resolver=lambda bid: bm.inventory.get(bid),
            )
            u3_bin = REPO_ROOT / "projects" / "ice40up5k_mdp_blink" / "u3_led_blink.bin"
            u3_sha = hashlib.sha256(u3_bin.read_bytes()).hexdigest()
            u1_bin = REPO_ROOT / "projects" / "ice40up5k_mdp_blink" / "u1_dsi_hello.bin"
            u1_sha = hashlib.sha256(u1_bin.read_bytes()).hexdigest()

            r1 = prog.program(ProgrammingRequest(board_id="mdp-01", bitstream_path=str(u3_bin), expected_sha256=u3_sha, job_id="m21-01"))
            self.assertEqual(r1["status"], "failed")
            self.assertEqual(r1["error"]["code"], "slot_disabled")
            self.assertEqual(called, [])

            r2 = prog.program(ProgrammingRequest(board_id="mdp-02", bitstream_path=str(u3_bin), expected_sha256=u3_sha, job_id="m21-02"))
            self.assertEqual(r2["status"], "programmed")
            self.assertEqual(called[-1], ["/mock/iceprog", "-d", "d:001/120", "-I", "A", "-S", str(u3_bin)])

            r3 = prog.program(ProgrammingRequest(board_id="mdp-03", bitstream_path=str(u1_bin), expected_sha256=u1_sha, job_id="m21-03"))
            self.assertEqual(r3["status"], "programmed")
            self.assertEqual(called[-1], ["/mock/iceprog", "-d", "d:001/121", "-I", "A", "-S", str(u1_bin)])

            # Duplicate usb_path on mdp-02 fails closed without invoking iceprog.
            before_cnt = len(called)
            active["devs"] = [
                live_devs[0],
                live_devs[1],
                _mdp_dev("001:130", "pci-0000:00:14.0-usb-0:8.1", None),
                live_devs[2],
            ]
            r_dup = prog.program(ProgrammingRequest(board_id="mdp-02", bitstream_path=str(u3_bin), expected_sha256=u3_sha, job_id="m21-dup"))
            self.assertEqual(r_dup["status"], "failed")
            self.assertEqual(r_dup["error"]["code"], "ambiguous_usb_device")
            self.assertEqual(len(called), before_cnt)
        finally:
            bm.close()

    def test_m22_simultaneous_swap_of_two_serialized_boards(self) -> None:
        """M22: swapping MDP02RGB and MDP03DSP between USB ports preserves true slot identity."""
        slots = [
            {
                "slot_id": "mdp-02",
                "display_name": "MDP-02",
                "board_family": "lattice_ice40up5k_mdp",
                "configuration_profile": "mdp_u3_rgb_led",
                "ftdi_serial": "MDP02RGB",
                "usb_path": "pci-0000:00:14.0-usb-0:8.1",
                "enabled": True,
                "configuration_verified": False,
            },
            {
                "slot_id": "mdp-03",
                "display_name": "MDP-03",
                "board_family": "lattice_ice40up5k_mdp",
                "configuration_profile": "mdp_u1_display",
                "ftdi_serial": "MDP03DSP",
                "usb_path": "pci-0000:00:14.0-usb-0:10.1",
                "enabled": True,
                "configuration_verified": True,
            },
        ]
        # Physically swapped: MDP02RGB now on 0:10.1, MDP03DSP now on 0:8.1.
        swapped = [
            _mdp_dev("001:050", "pci-0000:00:14.0-usb-0:10.1", "MDP02RGB"),
            _mdp_dev("001:051", "pci-0000:00:14.0-usb-0:8.1", "MDP03DSP"),
        ]
        bm = BoardManager(
            config=self.cfg,
            hardware_scanner=_scan_from_devs(lambda: swapped),
            usb_detector=lambda: {"detected": True, "devices": list(swapped)},
        )
        try:
            bm.apply_slot_registry(slots)
            bm.discover_usb_boards()
            self.assertEqual(bm.get_unassigned_devices(), [])
            s2 = bm.refresh_hardware("mdp-02")
            s3 = bm.refresh_hardware("mdp-03")
            self.assertEqual(s2["availability"], "available")
            self.assertEqual(s2["last_seen_busdev"], "001:050")
            self.assertEqual(s2["last_seen_usb_path"], "pci-0000:00:14.0-usb-0:10.1")
            self.assertEqual(s2["usb_identity"]["ftdi_serial"], "MDP02RGB")
            self.assertEqual(s3["availability"], "available")
            self.assertEqual(s3["last_seen_busdev"], "001:051")
            self.assertEqual(s3["last_seen_usb_path"], "pci-0000:00:14.0-usb-0:8.1")
            self.assertEqual(s3["usb_identity"]["ftdi_serial"], "MDP03DSP")

            called = []
            prog = FPGAProgrammer(
                config=self.cfg,
                hardware_scanner=_scan_from_devs(lambda: swapped),
                command_runner=lambda cmd, _t: (called.append(list(cmd)), CommandResult(0, "Bye.\n", ""))[1],
                executable_finder=lambda name: f"/mock/{name}",
                board_resolver=lambda bid: bm.inventory.get(bid),
            )
            u3_bin = REPO_ROOT / "projects" / "ice40up5k_mdp_blink" / "u3_led_blink.bin"
            u3_sha = hashlib.sha256(u3_bin.read_bytes()).hexdigest()
            u1_bin = REPO_ROOT / "projects" / "ice40up5k_mdp_blink" / "u1_dsi_hello.bin"
            u1_sha = hashlib.sha256(u1_bin.read_bytes()).hexdigest()

            r2 = prog.program(ProgrammingRequest(board_id="mdp-02", bitstream_path=str(u3_bin), expected_sha256=u3_sha, job_id="m22-swap-2"))
            r3 = prog.program(ProgrammingRequest(board_id="mdp-03", bitstream_path=str(u1_bin), expected_sha256=u1_sha, job_id="m22-swap-3"))
            self.assertEqual(r2["status"], "programmed")
            self.assertEqual(r3["status"], "programmed")
            self.assertEqual(called[0], ["/mock/iceprog", "-d", "s:0x0403:0x6010:MDP02RGB", "-I", "A", "-S", str(u3_bin)])
            self.assertEqual(called[1], ["/mock/iceprog", "-d", "s:0x0403:0x6010:MDP03DSP", "-I", "A", "-S", str(u1_bin)])
        finally:
            bm.close()

    def test_m22_conflicting_ftdi_serial_and_usb_path_mappings(self) -> None:
        """M22: serial wins over stale usb_path; conflicting explicit overrides fail closed."""
        slots = [
            {
                "slot_id": "mdp-02",
                "display_name": "MDP-02",
                "board_family": "lattice_ice40up5k_mdp",
                "configuration_profile": "mdp_u3_rgb_led",
                "ftdi_serial": "MDP02RGB",
                "usb_path": "pci-0000:00:14.0-usb-0:8.1",
                "enabled": True,
                "configuration_verified": False,
            },
        ]
        devs = [
            _mdp_dev("001:060", "pci-0000:00:14.0-usb-0:10.1", "MDP02RGB"),
            _mdp_dev("001:061", "pci-0000:00:14.0-usb-0:8.1", "MDP99OTH"),
        ]
        bm = BoardManager(
            config=self.cfg,
            hardware_scanner=_scan_from_devs(lambda: devs),
            usb_detector=lambda: {"detected": True, "devices": list(devs)},
        )
        try:
            bm.apply_slot_registry(slots)
            bm.discover_usb_boards()
            s2 = bm.refresh_hardware("mdp-02")
            self.assertEqual(s2["availability"], "available")
            self.assertEqual(s2["last_seen_busdev"], "001:060")
            self.assertEqual(s2["usb_identity"]["ftdi_serial"], "MDP02RGB")

            # Unknown device occupying mdp-02's old usb_path must stay unassigned (never stolen).
            un = bm.get_unassigned_devices()
            self.assertEqual(len(un), 1)
            self.assertEqual(un[0]["ftdi_serial"], "MDP99OTH")
            self.assertEqual(un[0]["reason"], "unregistered_serial")

            called = []
            prog = FPGAProgrammer(
                config=self.cfg,
                hardware_scanner=_scan_from_devs(lambda: devs),
                command_runner=lambda cmd, _t: (called.append(list(cmd)), CommandResult(0, "Bye.\n", ""))[1],
                executable_finder=lambda name: f"/mock/{name}",
                board_resolver=lambda bid: bm.inventory.get(bid),
            )
            u3_bin = REPO_ROOT / "projects" / "ice40up5k_mdp_blink" / "u3_led_blink.bin"
            u3_sha = hashlib.sha256(u3_bin.read_bytes()).hexdigest()

            # Explicit conflicting serial override rejected.
            r_bad_ser = prog.program(ProgrammingRequest(
                board_id="mdp-02", bitstream_path=str(u3_bin), expected_sha256=u3_sha,
                ftdi_serial="MDP99OTH", job_id="m22-conf-ser",
            ))
            self.assertEqual(r_bad_ser["status"], "failed")
            self.assertEqual(r_bad_ser["error"]["code"], "invalid_usb_selector")

            # Explicit conflicting usb_path pointing at MDP99OTH's port must fail closed.
            r_bad_path = prog.program(ProgrammingRequest(
                board_id="mdp-02", bitstream_path=str(u3_bin), expected_sha256=u3_sha,
                usb_path="pci-0000:00:14.0-usb-0:8.1", job_id="m22-conf-path",
            ))
            self.assertEqual(r_bad_path["status"], "failed")
            self.assertEqual(r_bad_path["error"]["code"], "usb_mismatch")
            self.assertEqual(called, [])
        finally:
            bm.close()

    def test_m22_mdp01_remains_disabled_with_unique_serial(self) -> None:
        """M22: recognizing MDP01SPI on any port must never enable programming for mdp-01."""
        live = [_mdp_dev("001:070", "pci-0000:00:14.0-usb-0:9.4", "MDP01SPI")]
        bm = BoardManager(
            config=self.cfg,
            hardware_scanner=_scan_from_devs(lambda: live),
            usb_detector=lambda: {"detected": True, "devices": list(live)},
        )
        try:
            for enabled_flag, expected_err in ((False, "slot_disabled"), (True, "programming_method_unavailable")):
                bm.apply_slot_registry([{
                    "slot_id": "mdp-01",
                    "display_name": "MDP-01: SPI Flash (Discovery-Only)",
                    "board_family": "lattice_ice40up5k_mdp",
                    "configuration_profile": "mdp_spi_flash",
                    "ftdi_serial": "MDP01SPI",
                    "usb_path": "pci-0000:00:14.0-usb-0:8.3",
                    "enabled": enabled_flag,
                    "configuration_verified": False,
                }])
                bm.discover_usb_boards()
                self.assertEqual(bm.get_unassigned_devices(), [])
                s1 = bm.refresh_hardware("mdp-01")
                self.assertEqual(s1["availability"], "unavailable")
                self.assertFalse(s1["programming_enabled"])
                self.assertEqual(s1["last_seen_busdev"], "001:070")

                called = []
                prog = FPGAProgrammer(
                    config=self.cfg,
                    hardware_scanner=_scan_from_devs(lambda: live),
                    command_runner=lambda cmd, _t: (called.append(list(cmd)), CommandResult(0, "Bye.\n", ""))[1],
                    executable_finder=lambda name: f"/mock/{name}",
                    board_resolver=lambda bid: bm.inventory.get(bid),
                )
                u3_bin = REPO_ROOT / "projects" / "ice40up5k_mdp_blink" / "u3_led_blink.bin"
                u3_sha = hashlib.sha256(u3_bin.read_bytes()).hexdigest()
                res = prog.program(ProgrammingRequest(
                    board_id="mdp-01", bitstream_path=str(u3_bin), expected_sha256=u3_sha, job_id=f"m22-01-{int(enabled_flag)}",
                ))
                self.assertEqual(res["status"], "failed")
                self.assertEqual(res["error"]["code"], expected_err)
                self.assertEqual(called, [])
        finally:
            bm.close()


if __name__ == "__main__":
    unittest.main()
