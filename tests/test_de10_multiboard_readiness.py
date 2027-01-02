"""Comprehensive offline/mocked tests for multi-family physical_slots and 4-board DE10-Standard readiness."""

from __future__ import annotations

import hashlib
import json
import os
import sqlite3
import stat
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from dataclasses import replace
from pathlib import Path
from unittest import mock

import common.boards as boards_mod
import server.db as db_mod
from common.bitstream import (
    INTEL_SOF_MAGIC,
    BitstreamValidationError,
    validate_intel_cyclonev_bitstream,
)
from common.boards import get_board_profile_any
from common.mdp_configs import list_mdp_configs
from common.slot_configs import (
    DE10_STANDARD_CONFIG_ID,
    DE10_STANDARD_SLOT_IDS,
    build_de10_standard_slot_definitions,
    default_slot_config_for_family,
    get_slot_config,
    list_slot_configs,
)
from gateway.config import GatewayConfig
from gateway.hardware import detector
from gateway.hardware.inventory import (
    list_unassigned_devices,
    load_slot_registry_with_meta,
    match_device_to_slot,
    validate_slot_entries,
)
from gateway.services.board_manager import BoardManager
from gateway.services.programmer import (
    CommandResult,
    FPGAProgrammer,
    ProgrammingRequest,
    build_quartus_pgm_command,
)
from server.app import NexusServer
from server.db import CentralStore, ServerStoreError


def _make_sof(part: str = "5CSXFC6D6F31C6", payload_len: int = 256) -> bytes:
    return INTEL_SOF_MAGIC + b"\x00\x01" + part.encode("ascii") + b"\x00" + b"\x5A" * payload_len


def _make_rbf(byte_val: int = 0xA5, length: int = 2048) -> bytes:
    return bytes([byte_val]) * length


def _blaster_dev(busdev: str, usb_path: str, serial: str | None = None, *, initialized: bool = True) -> dict:
    bus, dev = busdev.split(":", 1)
    return {
        "vendor_id": "09fb",
        "product_id": "6010" if initialized else "6810",
        "bus": bus,
        "device": dev,
        "busdev_num": busdev,
        "usb_path": usb_path,
        "ftdi_serial": serial,
        "vendor_string": "Altera",
        "model_string": "USB-Blaster II" if initialized else "USB-Blaster",
        "blaster_initialized": initialized,
        "description": f"Bus {bus} Device {dev}: ID 09fb:{'6010' if initialized else '6810'} Altera",
    }


def _de10_paths() -> dict[str, str]:
    return {
        "de10_standard_01": "pci-0000:00:14.0-usb-0:5.1",
        "de10_standard_02": "pci-0000:00:14.0-usb-0:5.2",
        "de10_standard_03": "pci-0000:00:14.0-usb-0:5.3",
        "de10_standard_04": "pci-0000:00:14.0-usb-0:5.4",
    }


class TestDE10MultiBoardReadiness(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.gw_dir = self.tmp / "gw"
        self.cfg = GatewayConfig(
            repo_root=self.tmp,
            data_dir=self.gw_dir,
            jobs_dir=self.gw_dir / "jobs",
            locks_dir=self.gw_dir / "locks",
            logs_dir=self.gw_dir / "logs",
            db_path=self.gw_dir / "gateway.db",
            allowed_bitstream_dirs=(self.gw_dir / "jobs",),
        )
        self.cfg.ensure_dirs()
        self.store = CentralStore(self.tmp / "central.db", self.tmp / "bitstreams")
        self.admin = self.store.create_user("adm_de10", "StrongPass!1234", role="admin")
        self.users = [
            self.store.create_user(f"usr_de10_{i}", "StrongPass!1234", role="user")
            for i in range(1, 5)
        ]
        self.gw = self.store.provision_gateway("gw-de10", "DE10 Test Gateway")[0]
        self.de10_prof = get_board_profile_any("intel_de10_standard")

    def tearDown(self) -> None:
        self.store.close()
        self._tmp.cleanup()

    def _register_four_de10_slots(self, *, usb_paths=None, usb_serials=None):
        defs = build_de10_standard_slot_definitions(
            gateway_id="gw-de10",
            usb_paths=usb_paths,
            usb_serials=usb_serials,
        )
        created = [self.store.create_physical_slot(self.admin, d) for d in defs]
        return defs, created

    def test_slot_configs_generalize_all_five_families_preserving_mdp(self) -> None:
        self.assertEqual(len(list_mdp_configs()), 3)
        all_cfgs = {c["config_id"]: c for c in list_slot_configs()}
        self.assertEqual(
            set(all_cfgs.keys()),
            {
                "mdp_spi_flash",
                "mdp_u3_rgb_led",
                "mdp_u1_display",
                "pynq_z2_jtag_sram",
                "ecp5_versa_jtag_sram",
                "shrike_lite_cdc_sram",
                DE10_STANDARD_CONFIG_ID,
            },
        )
        self.assertIsNone(default_slot_config_for_family("lattice_ice40up5k_mdp"))
        self.assertEqual(default_slot_config_for_family("intel_de10_standard").config_id, DE10_STANDARD_CONFIG_ID)
        de10_cfg = get_slot_config(DE10_STANDARD_CONFIG_ID)
        self.assertFalse(de10_cfg.programming_enabled)
        self.assertEqual(de10_cfg.allowed_extensions, (".sof",))
        self.assertEqual(de10_cfg.supported_targets, ("5csxfc6d6",))
        self.assertEqual(de10_cfg.supported_programming_methods, ("quartus_pgm_sof_at2",))
        self.assertFalse(de10_cfg.electronic_jumper_sense)

    def test_four_de10_registration_stays_disabled_and_rejects_enabling(self) -> None:
        defs, created = self._register_four_de10_slots(usb_paths=_de10_paths())
        self.assertEqual([s["slot_id"] for s in created], list(DE10_STANDARD_SLOT_IDS))
        for s in created:
            self.assertEqual(s["board_family"], "intel_de10_standard")
            self.assertEqual(s["configuration_profile"], DE10_STANDARD_CONFIG_ID)
            self.assertFalse(s["enabled"])
            self.assertFalse(s["programming_enabled"])
            self.assertFalse(s["electronic_jumper_sense"])
            b = self.store.get_board(s["slot_id"])
            self.assertEqual(b["fpga_part"], "5CSXFC6D6F31C6")
            self.assertEqual(b["display_status"], "DISABLED")
            with self.assertRaises(ServerStoreError) as ctx_res:
                self.store.reserve_board(s["slot_id"], self.users[0])
            self.assertIn(ctx_res.exception.code, ("slot_disabled", "board_dirty", "programming_method_unavailable"))

        # Explicitly attempting to enable a disabled board family must fail closed (409).
        with self.assertRaises(ServerStoreError) as ctx_en:
            self.store.update_physical_slot(self.admin, "de10_standard_01", {"enabled": True})
        self.assertEqual(ctx_en.exception.code, "board_family_disabled")

        with self.assertRaises(ServerStoreError) as ctx_cr:
            self.store.create_physical_slot(
                self.admin,
                {**defs[0], "slot_id": "de10_standard_05", "usb_path": "pci-0000:00:14.0-usb-0:5.5", "enabled": True},
            )
        self.assertEqual(ctx_cr.exception.code, "board_family_disabled")

        # Gateway-side validator must also refuse enabled=True for disabled DE10 profile.
        with self.assertRaises(ValueError):
            validate_slot_entries([{**defs[0], "enabled": True}])

        # Gateway sync persists four disabled DE10 slots atomically with 0600 permissions.
        exported = self.store.export_slots_for_gateway("gw-de10")
        bm = BoardManager(config=self.cfg, auto_discover_usb=False)
        try:
            bm.apply_slot_registry(exported)
            mode = stat.S_IMODE(bm.slots_config_path.stat().st_mode)
            self.assertEqual(mode, 0o600)
            loaded, fams = load_slot_registry_with_meta(bm.slots_config_path)
            self.assertEqual(set(loaded.keys()), set(DE10_STANDARD_SLOT_IDS))
            self.assertIn("intel_de10_standard", fams)
            self.assertTrue(all((not inst.enabled) and (not inst.programming_enabled) for inst in loaded.values()))
        finally:
            bm.close()

    def test_usb_identity_collisions_cable_derivation_and_no_serial_stealing(self) -> None:
        paths = _de10_paths()
        # Duplicate pins rejected by template helper, server DB, and gateway validator (case-insensitive).
        with self.assertRaises(ValueError):
            build_de10_standard_slot_definitions(usb_paths={**paths, "de10_standard_02": paths["de10_standard_01"].upper()})
        with self.assertRaises(ValueError):
            build_de10_standard_slot_definitions(usb_serials={"de10_standard_01": "BLASTER1", "de10_standard_02": "blaster1"})

        defs, _ = self._register_four_de10_slots(usb_paths=paths)
        with self.assertRaises(ServerStoreError) as ctx_dup_p:
            self.store.create_physical_slot(
                self.admin,
                {**defs[0], "slot_id": "de10_standard_09", "usb_path": paths["de10_standard_03"]},
            )
        self.assertEqual(ctx_dup_p.exception.code, "duplicate_usb_path")
        # Uppercase hex BDF segment collides case-insensitively with lowercase pin.
        self.store.create_physical_slot(
            self.admin,
            {**defs[0], "slot_id": "de10_hex_a", "usb_path": "pci-0000:00:1a.0-usb-0:1.1"},
        )
        with self.assertRaises(ServerStoreError) as ctx_dup_hex:
            self.store.create_physical_slot(
                self.admin,
                {**defs[0], "slot_id": "de10_hex_b", "usb_path": "pci-0000:00:1A.0-usb-0:1.1"},
            )
        self.assertEqual(ctx_dup_hex.exception.code, "duplicate_usb_path")
        with self.assertRaises(ServerStoreError) as ctx_bad_case:
            self.store.create_physical_slot(
                self.admin,
                {**defs[0], "slot_id": "de10_bad_case", "usb_path": paths["de10_standard_03"].upper()},
            )
        self.assertEqual(ctx_bad_case.exception.code, "invalid_usb_path")

        # Registering a serial-pinned slot then colliding case-insensitively fails closed.
        self.store.update_physical_slot(self.admin, "de10_standard_01", {"ftdi_serial": "DE10SER1"})
        with self.assertRaises(ServerStoreError) as ctx_dup_s:
            self.store.update_physical_slot(self.admin, "de10_standard_02", {"ftdi_serial": "de10ser1"})
        self.assertEqual(ctx_dup_s.exception.code, "duplicate_serial")

        # Unassigned/collision detection across 4 USB-Blaster II devices (mix of 6810 uninit + 6010 init).
        inv = validate_slot_entries(defs)
        devs = [
            _blaster_dev("001:020", paths["de10_standard_01"], None, initialized=False),
            _blaster_dev("001:021", paths["de10_standard_02"], None, initialized=True),
            _blaster_dev("001:022", paths["de10_standard_02"], None, initialized=True),  # live path collision!
            _blaster_dev("001:023", paths["de10_standard_03"], "UNREG_SER", initialized=True),  # must NOT be stolen!
            _blaster_dev("001:024", "pci-0000:00:14.0-usb-0:9.9", None, initialized=False),
        ]
        hits_1, err_1 = match_device_to_slot(devs, inv["de10_standard_01"])
        self.assertIsNone(err_1)
        self.assertEqual(len(hits_1), 1)
        hits_2, err_2 = match_device_to_slot(devs, inv["de10_standard_02"])
        self.assertEqual(err_2, "ambiguous_usb_device")
        self.assertEqual(len(hits_2), 2)
        hits_3, err_3 = match_device_to_slot(devs, inv["de10_standard_03"])
        self.assertIsNone(err_3)
        self.assertEqual(hits_3, [])  # serialized device cannot be stolen by usb_path fallback slot

        unassigned = list_unassigned_devices(devs, inv, managed_families=("intel_de10_standard",))
        reasons = {d["busdev_num"]: d["reason"] for d in unassigned}
        self.assertEqual(reasons["001:021"], "duplicate_usb_path")
        self.assertEqual(reasons["001:022"], "duplicate_usb_path")
        self.assertEqual(reasons["001:023"], "unregistered_serial")
        self.assertEqual(reasons["001:024"], "unregistered_usb_path")
        self.assertNotIn("001:020", reasons)

        # Deterministic cable selector derivation (4 unique cables; refuses ambiguous/invalid).
        for idx, sid in enumerate(DE10_STANDARD_SLOT_IDS, start=1):
            dev = _blaster_dev(f"001:0{20 + idx}", paths[sid], None)
            self.assertEqual(detector.derive_quartus_cable_selector(usb_dev=dev), f"DE-SoC [1-5.{idx}]")
        for bad in ("DE-SoC", "USB-Blaster II", "USB-BlasterII", "DE-SoC [1];id"):
            with self.assertRaises(ValueError):
                detector.derive_quartus_cable_selector(explicit_cable=bad)
        with self.assertRaises(ValueError):
            detector.derive_quartus_cable_selector(usb_path="pci-0000:00:14.0-usb-0:5.1")  # missing bus
        with self.assertRaises(ValueError):
            detector.derive_quartus_cable_selector(busdev_num="001:020")  # missing usb_path

        # BoardManager routes usb_blaster2 discovery & list_local_usb_devices via detect_usb_blaster2 (mocked).
        bm = BoardManager(config=self.cfg, auto_discover_usb=False)
        try:
            bm.apply_slot_registry(defs)
            with mock.patch(
                "gateway.services.board_manager.detect_usb_blaster2",
                return_value={"detected": True, "devices": [devs[0], devs[4]]},
            ) as mock_b2:
                local_devs = bm.list_local_usb_devices("de10_standard_01", passive_only=True)
                self.assertEqual(len(local_devs), 2)
                self.assertTrue(mock_b2.called)
        finally:
            bm.close()

    def test_sof_validation_and_quartus_at_injection_guard(self) -> None:
        # Wrong Cyclone V family (DE1-SoC 5CSEMA5F31C6) and 5CEBA4F23C7 rejected.
        for bad_part in ("5CSEMA5F31C6", "5CEBA4F23C7"):
            p = self.cfg.jobs_dir / f"{bad_part}.sof"
            p.write_bytes(_make_sof(bad_part))
            with self.assertRaises(BitstreamValidationError) as ctx:
                validate_intel_cyclonev_bitstream(p, (self.cfg.jobs_dir,))
            self.assertEqual(ctx.exception.code, "part_mismatch")

        # '@' in path refused by build_quartus_pgm_command to prevent overriding @2 with @1.
        with self.assertRaises(ValueError):
            build_quartus_pgm_command(
                "/opt/quartus_pgm",
                self.de10_prof,
                str(self.cfg.jobs_dir / "evil@1.sof"),
                cable_selector="DE-SoC [1-5.1]",
                chain_index=2,
            )
        # Profile chain index != 2 refused.
        bad_prof = replace(self.de10_prof, jtag_index_chain=1)
        with self.assertRaises(ValueError):
            build_quartus_pgm_command(
                "/opt/quartus_pgm",
                bad_prof,
                str(self.cfg.jobs_dir / "ok.sof"),
                cable_selector="DE-SoC [1-5.1]",
                chain_index=2,
            )

        # Production disabled DE10 slot is refused by FPGAProgrammer.program() with board_disabled.
        sof_p = self.cfg.jobs_dir / "valid.sof"
        sof_p.write_bytes(_make_sof())
        prog = FPGAProgrammer(
            config=self.cfg,
            command_runner=lambda _c, _t: self.fail("quartus_pgm must never execute on disabled DE10 profile"),
            executable_finder=lambda _n: "/mock/quartus_pgm",
            board_inventory=validate_slot_entries(build_de10_standard_slot_definitions(usb_paths=_de10_paths())),
        )
        res = prog.program(ProgrammingRequest(
            job_id="j-dis",
            board_id="de10_standard_01",
            bitstream_path=str(sof_p),
            requested_by="tester",
        ))
        self.assertEqual(res["status"], "failed")
        self.assertEqual(res["error"]["code"], "board_disabled")

    def test_four_board_concurrent_reservation_job_isolation_and_recovery_isolation(self) -> None:
        paths = _de10_paths()
        # Use a test-only cloned enabled DE10 profile strictly inside this test scope
        # (production common/boards.py stays enabled=False).
        enabled_de10 = replace(self.de10_prof, enabled=True)
        enabled_cfg = replace(get_slot_config(DE10_STANDARD_CONFIG_ID), programming_enabled=True)
        with (
            mock.patch.dict(boards_mod.SUPPORTED_BOARDS, {"intel_de10_standard": enabled_de10}),
            mock.patch.dict(db_mod.SUPPORTED_BOARDS, {"intel_de10_standard": enabled_de10}),
            mock.patch("common.slot_configs._NON_MDP_SLOT_CONFIGS", {**__import__("common.slot_configs", fromlist=["_NON_MDP_SLOT_CONFIGS"])._NON_MDP_SLOT_CONFIGS, DE10_STANDARD_CONFIG_ID: enabled_cfg}),
            mock.patch.dict("common.slot_configs.SLOT_CONFIG_PROFILES", {DE10_STANDARD_CONFIG_ID: enabled_cfg}),
        ):
            defs = build_de10_standard_slot_definitions(gateway_id="gw-de10", usb_paths=paths)
            for d in defs:
                d["enabled"] = True
                self.store.create_physical_slot(self.admin, d)
            self.store.mark_gateway_online("gw-de10")
            self.store.record_gateway_heartbeat("gw-de10")
            for idx, sid in enumerate(DE10_STANDARD_SLOT_IDS, start=1):
                self.store.upsert_board_status("gw-de10", {
                    "board_id": sid,
                    "fpga_part": "5CSXFC6D6F31C6",
                    "display_name": f"DE10-Standard #{idx}",
                    "usb_detected": True,
                    "jtag_detected": True,
                    "hardware_detected": True,
                    "detected_fpga_model": "5csxfc6d6",
                    "operational_status": "operational",
                    "programming_state": "idle",
                    "configuration_profile": DE10_STANDARD_CONFIG_ID,
                    "usb_identity": {"vendor_id": "09fb", "product_id": "6010", "busdev_num": f"001:0{20 + idx}", "usb_path": paths[sid]},
                    "last_scan_at": "2027-01-02T06:00:00+00:00",
                })

            # 1. Four threads racing for de10_standard_01 -> strictly 1 winner, 3 already_reserved.
            barrier = threading.Barrier(4)
            outcomes: list[str] = []
            olock = threading.Lock()

            def _race(u):
                barrier.wait()
                try:
                    self.store.reserve_board("de10_standard_01", u)
                    res = "ok"
                except ServerStoreError as exc:
                    res = exc.code
                with olock:
                    outcomes.append(res)

            threads = [threading.Thread(target=_race, args=(u,)) for u in self.users]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=5.0)
            self.assertEqual(outcomes.count("ok"), 1)
            self.assertEqual(outcomes.count("already_reserved"), 3)

            # Release winner, then verify all 4 users reserve all 4 distinct DE10 slots concurrently.
            winner_view = self.store.get_board("de10_standard_01")
            winner_uid = winner_view["reservation"]["user_id"]
            winner = next(u for u in self.users if u["user_id"] == winner_uid)
            self.store.release_board_with_cleanup("de10_standard_01", winner)
            b4 = threading.Barrier(4)
            ok4: list[tuple[str, str]] = []

            def _res_each(sid, u):
                b4.wait()
                self.store.reserve_board(sid, u)
                with olock:
                    ok4.append((sid, u["user_id"]))

            t4 = [threading.Thread(target=_res_each, args=(sid, u)) for sid, u in zip(DE10_STANDARD_SLOT_IDS, self.users)]
            for t in t4:
                t.start()
            for t in t4:
                t.join(timeout=5.0)
            self.assertEqual(len(ok4), 4)

            # 2. Job isolation across all 4 slots + mocked quartus_pgm cable/chain targeting.
            sof_bytes = _make_sof()
            sof_p = self.cfg.jobs_dir / "design.sof"
            sof_p.write_bytes(sof_bytes)
            sof_sha = hashlib.sha256(sof_bytes).hexdigest()
            for idx, (sid, u) in enumerate(zip(DE10_STANDARD_SLOT_IDS, self.users), start=1):
                job = self.store.create_remote_job(
                    user=u,
                    job_id=f"job-de10-{idx}",
                    board_id=sid,
                    filename="design.sof",
                    bitstream_path=str(sof_p),
                    size_bytes=len(sof_bytes),
                    sha256=sof_sha,
                    fpga_part="5CSXFC6D6F31C6",
                )
                self.assertEqual(job["board_id"], sid)
                self.assertEqual(job["gateway_id"], "gw-de10")

            inv = validate_slot_entries(self.store.export_slots_for_gateway("gw-de10"))
            all_devs = [_blaster_dev(f"001:0{20 + i}", paths[sid]) for i, sid in enumerate(DE10_STANDARD_SLOT_IDS, start=1)]
            cmds: list[list[str]] = []
            cmd_lock = threading.Lock()

            def _mock_scan(busdev_num=None, ftdi_serial=None, usb_path=None, profile=None):
                hits = [d for d in all_devs if d["usb_path"] == usb_path] if usb_path else list(all_devs)
                ok = len(hits) == 1
                return {
                    "usb": {"detected": bool(hits), "devices": hits},
                    "jtag": {"detected": ok, "fpga_model": "5CSXFC6D6", "idcode": "0x02D020DD"},
                    "hardware_status": "ready" if ok else "not_ready",
                }

            def _mock_run(cmd, _timeout):
                with cmd_lock:
                    cmds.append(list(cmd))
                return CommandResult(0, "Info: Successful", "", False)

            prog = FPGAProgrammer(
                config=self.cfg,
                hardware_scanner=_mock_scan,
                command_runner=_mock_run,
                executable_finder=lambda _n: "/mock/quartus_pgm",
                board_inventory=inv,
            )
            p_results = {}

            def _run_prog(idx, sid):
                p_results[sid] = prog.program(ProgrammingRequest(
                    job_id=f"job-de10-{idx}",
                    board_id=sid,
                    bitstream_path=str(sof_p),
                    requested_by="tester",
                    expected_sha256=sof_sha,
                ))

            tp = [threading.Thread(target=_run_prog, args=(i, sid)) for i, sid in enumerate(DE10_STANDARD_SLOT_IDS, start=1)]
            for t in tp:
                t.start()
            for t in tp:
                t.join(timeout=5.0)
            for idx, sid in enumerate(DE10_STANDARD_SLOT_IDS, start=1):
                self.assertEqual(p_results[sid]["status"], "programmed")
            self.assertEqual(
                sorted(cmds),
                sorted([
                    ["/mock/quartus_pgm", "-c", f"DE-SoC [1-5.{i}]", "-o", f"p;{sof_p}@2"]
                    for i in range(1, 5)
                ]),
            )

            # .rbf refused cleanly by quartus_pgm adapter (no uncaught exception).
            rbf_p = self.cfg.jobs_dir / "design.rbf"
            rbf_p.write_bytes(_make_rbf())
            r_rbf = prog.program(ProgrammingRequest(
                job_id="job-rbf",
                board_id="de10_standard_01",
                bitstream_path=str(rbf_p),
                requested_by="tester",
            ))
            self.assertEqual(r_rbf["status"], "failed")
            self.assertEqual(r_rbf["error"]["code"], "unsupported_quartus_format")

            # 3. Recovery isolation: mark active jobs terminal, then quarantine #1, recovery_block #2,
            #    leave #3/#4 clean; slot identity change preserves quarantine and invalidates only changed slot.
            self.store._conn.execute(
                "UPDATE remote_jobs SET status = 'programmed' WHERE job_id LIKE 'job-de10-%'"
            )
            self.store._conn.execute(
                "UPDATE boards SET cleanup_state = 'quarantined', dirty_flag = 1 WHERE board_id = 'de10_standard_01'"
            )
            self.store._conn.execute(
                "UPDATE boards SET cleanup_state = 'unknown_dirty', dirty_flag = 1, recovery_blocked = 1, recovery_reason = 'boot_change' WHERE board_id = 'de10_standard_02'"
            )
            self.store._conn.execute(
                "UPDATE boards SET cleanup_state = 'idle', dirty_flag = 0, last_cleaned_at = '2027-01-02T06:00:00+00:00', last_cleanup_job_id = 'c3' WHERE board_id IN ('de10_standard_03', 'de10_standard_04')"
            )
            self.store._conn.commit()
            rel_q = self.store.release_board_with_cleanup("de10_standard_01", self.users[0])
            self.assertTrue(rel_q["cleanup_required"])
            self.assertIsNone(rel_q["cleanup_job"])
            self.assertEqual(self.store.get_board("de10_standard_01")["cleanup_state"], "quarantined")
            self.store.release_board_with_cleanup("de10_standard_03", self.users[2])
            self.store.update_physical_slot(self.admin, "de10_standard_03", {"usb_path": "pci-0000:00:14.0-usb-0:6.3"})
            self.store._conn.execute("UPDATE reservations SET status = 'released' WHERE board_id = 'de10_standard_01'")
            self.store._conn.commit()
            self.store.update_physical_slot(self.admin, "de10_standard_01", {"usb_path": "pci-0000:00:14.0-usb-0:6.1"})
            b1 = self.store.get_board("de10_standard_01")
            b2 = self.store.get_board("de10_standard_02")
            b3 = self.store.get_board("de10_standard_03")
            b4_v = self.store.get_board("de10_standard_04")
            self.assertEqual(b1["cleanup_state"], "quarantined")
            self.assertTrue(b2["recovery_blocked"])
            self.assertEqual(b3["cleanup_state"], "unknown_dirty")
            self.assertTrue(b3["dirty_flag"])
            self.assertIsNone(b3["last_cleaned_at"])
            self.assertEqual(b4_v["cleanup_state"], "idle")
            self.assertFalse(b4_v["dirty_flag"])

    def test_migration_preserves_legacy_mdp_slots_and_adds_all_five_families(self) -> None:
        mig_path = self.tmp / "legacy_central.db"
        conn = sqlite3.connect(str(mig_path))
        conn.executescript(
            """
            CREATE TABLE gateways (
                gateway_id TEXT PRIMARY KEY,
                token_hash TEXT NOT NULL,
                name TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'offline',
                capabilities_json TEXT,
                last_heartbeat_at TEXT,
                connected_at TEXT,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE physical_slots (
                slot_id TEXT PRIMARY KEY,
                gateway_id TEXT NOT NULL,
                display_name TEXT NOT NULL,
                board_family TEXT NOT NULL,
                configuration_profile TEXT NOT NULL,
                ftdi_serial TEXT,
                usb_path TEXT,
                supported_targets_json TEXT NOT NULL,
                capabilities_json TEXT NOT NULL,
                supported_programming_methods_json TEXT NOT NULL,
                enabled INTEGER NOT NULL DEFAULT 1,
                configuration_verified INTEGER NOT NULL DEFAULT 0,
                electronic_jumper_sense INTEGER NOT NULL DEFAULT 0,
                programming_enabled INTEGER NOT NULL DEFAULT 0,
                last_seen_busdev TEXT,
                last_seen_usb_path TEXT,
                last_seen_at TEXT,
                notes TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL,
                FOREIGN KEY (gateway_id) REFERENCES gateways(gateway_id) ON DELETE CASCADE
            );
            INSERT INTO gateways VALUES ('gw-1', 'hash', 'GW1', 'offline', NULL, NULL, NULL, '2026-12-30T00:00:00+00:00');
            INSERT INTO physical_slots VALUES
              ('mdp-01', 'gw-1', 'MDP-01', 'lattice_ice40up5k_mdp', 'mdp_spi_flash', 'MDP01SPI', 'pci-0000:00:14.0-usb-0:10.1', '["u37_m25p80"]', '["spi_flash_pending"]', '[]', 0, 0, 0, 0, NULL, NULL, NULL, '', '2026-12-30T00:00:00+00:00'),
              ('mdp-02', 'gw-1', 'MDP-02', 'lattice_ice40up5k_mdp', 'mdp_u3_rgb_led', 'MDP02RGB', 'pci-0000:00:14.0-usb-0:8.3', '["u3"]', '["u3_cram"]', '["iceprog_cram_s"]', 1, 1, 0, 1, NULL, NULL, NULL, '', '2026-12-30T00:00:00+00:00'),
              ('mdp-03', 'gw-1', 'MDP-03', 'lattice_ice40up5k_mdp', 'mdp_u1_display', 'MDP03DSP', 'pci-0000:00:14.0-usb-0:8.1', '["u1"]', '["u1_cram"]', '["iceprog_cram_s"]', 1, 1, 0, 1, NULL, NULL, NULL, '', '2026-12-30T00:00:00+00:00');
            """
        )
        conn.commit()
        conn.close()

        # Open twice to prove idempotent migration preserves all 3 legacy MDP records.
        adm = None
        for idx in range(2):
            st = CentralStore(mig_path, self.tmp / "mig_bs")
            if adm is None:
                adm = st.create_user("adm_mig", "StrongPass!1234", role="admin")
            slots = {s["slot_id"]: s for s in st.list_physical_slots()}
            self.assertEqual(slots["mdp-01"]["ftdi_serial"], "MDP01SPI")
            self.assertFalse(slots["mdp-01"]["enabled"])
            self.assertEqual(slots["mdp-02"]["ftdi_serial"], "MDP02RGB")
            self.assertTrue(slots["mdp-02"]["programming_enabled"])
            self.assertEqual(slots["mdp-03"]["ftdi_serial"], "MDP03DSP")
            if idx == 1:
                for d in build_de10_standard_slot_definitions(gateway_id="gw-1", usb_paths=_de10_paths()):
                    st.create_physical_slot(adm, d)
                st.create_physical_slot(adm, {"slot_id": "pynq_z2_01", "gateway_id": "gw-1", "board_family": "pynq_z2", "usb_path": "pci-0000:00:14.0-usb-0:2.1"})
                st.create_physical_slot(adm, {"slot_id": "ecp5_01", "gateway_id": "gw-1", "board_family": "lattice_ecp5_versa_01", "ftdi_serial": "ECP5001"})
                st.create_physical_slot(adm, {"slot_id": "shrike_01", "gateway_id": "gw-1", "board_family": "vicharak_shrike_lite_01", "usb_path": "pci-0000:00:14.0-usb-0:3.1"})
            st.close()

        st_final = CentralStore(mig_path, self.tmp / "mig_bs")
        try:
            all_ids = {s["slot_id"] for s in st_final.list_physical_slots()}
            self.assertTrue(set(DE10_STANDARD_SLOT_IDS).issubset(all_ids))
            self.assertTrue({"mdp-01", "mdp-02", "mdp-03", "pynq_z2_01", "ecp5_01", "shrike_01"}.issubset(all_ids))
        finally:
            st_final.close()

    def test_admin_slots_api_exposes_slot_configs_and_preserves_mdp_configs(self) -> None:
        srv = NexusServer(("127.0.0.1", 0), self.store, allow_self_register=False)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        try:
            adm_tok = self.store.login("adm_de10", "StrongPass!1234")["token"]
            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/v1/admin/slots",
                headers={"Authorization": f"Bearer {adm_tok}"},
            )
            with urllib.request.urlopen(req, timeout=5) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            self.assertEqual(len(data["mdp_configs"]), 3)
            self.assertEqual(len(data["slot_configs"]), 7)
            self.assertIn(DE10_STANDARD_CONFIG_ID, {c["config_id"] for c in data["slot_configs"]})
        finally:
            srv.shutdown()
            srv.server_close()
            t.join(timeout=2.0)

    def test_apply_slot_registry_preserves_quarantined_state_on_identity_change(self) -> None:
        defs = build_de10_standard_slot_definitions(gateway_id="gw-de10", usb_paths=_de10_paths())
        bm = BoardManager(config=self.cfg, auto_discover_usb=False)
        try:
            bm.apply_slot_registry(defs)
            bm.mark_board_dirty_local("de10_standard_01", cleanup_state="quarantined", reason="fault")
            bm.mark_board_dirty_local("de10_standard_02", cleanup_state="cleanup_failed", reason="fail")
            moved = [dict(d) for d in defs]
            moved[0]["usb_path"] = "pci-0000:00:14.0-usb-0:7.1"
            moved[1]["usb_path"] = "pci-0000:00:14.0-usb-0:7.2"
            bm.apply_slot_registry(moved)
            snap = bm.get_continuity_snapshot()
            self.assertEqual(snap["de10_standard_01"]["cleanup_state"], "quarantined")
            self.assertEqual(snap["de10_standard_02"]["cleanup_state"], "cleanup_failed")
            self.assertEqual(snap["de10_standard_03"]["cleanup_state"], "unknown_dirty")
        finally:
            bm.close()

    def test_low1_strict_boolean_enabled_validation(self) -> None:
        defs = build_de10_standard_slot_definitions(gateway_id="gw-de10", usb_paths=_de10_paths())
        # Non-boolean values rejected explicitly on create (both disabled DE10 and enabled PYNQ).
        for bad_val in (1, 0, "true", "false", None):
            with self.assertRaises(ServerStoreError) as ctx_de10:
                self.store.create_physical_slot(
                    self.admin,
                    {**defs[0], "enabled": bad_val},
                )
            self.assertEqual(ctx_de10.exception.status, 400)
            self.assertEqual(ctx_de10.exception.code, "invalid_enabled")
            with self.assertRaises(ServerStoreError) as ctx_pynq:
                self.store.create_physical_slot(
                    self.admin,
                    {
                        "slot_id": "pynq_bool_bad",
                        "gateway_id": "gw-de10",
                        "board_family": "pynq_z2",
                        "usb_path": "pci-0000:00:14.0-usb-0:2.9",
                        "enabled": bad_val,
                    },
                )
            self.assertEqual(ctx_pynq.exception.status, 400)
            self.assertEqual(ctx_pynq.exception.code, "invalid_enabled")
            with self.assertRaises(ValueError):
                validate_slot_entries([{**defs[0], "enabled": bad_val}])

        # Valid booleans accepted (False on disabled DE10; True/False on enabled PYNQ);
        # True on disabled DE10 stays blocked (409 board_family_disabled); omitted defaults safely.
        created_de10 = self.store.create_physical_slot(self.admin, {k: v for k, v in defs[0].items() if k != "enabled"})
        self.assertFalse(created_de10["enabled"])
        self.assertFalse(created_de10["programming_enabled"])
        upd_de10_f = self.store.update_physical_slot(self.admin, "de10_standard_01", {"enabled": False})
        self.assertFalse(upd_de10_f["enabled"])
        with self.assertRaises(ServerStoreError) as ctx_en_t:
            self.store.update_physical_slot(self.admin, "de10_standard_01", {"enabled": True})
        self.assertEqual(ctx_en_t.exception.code, "board_family_disabled")

        pynq_slot = self.store.create_physical_slot(
            self.admin,
            {
                "slot_id": "pynq_bool_ok",
                "gateway_id": "gw-de10",
                "board_family": "pynq_z2",
                "usb_path": "pci-0000:00:14.0-usb-0:2.8",
                "enabled": True,
            },
        )
        self.assertTrue(pynq_slot["enabled"])
        self.assertFalse(self.store.update_physical_slot(self.admin, "pynq_bool_ok", {"enabled": False})["enabled"])
        self.assertTrue(self.store.update_physical_slot(self.admin, "pynq_bool_ok", {"enabled": True})["enabled"])

        # Non-boolean values rejected explicitly on update for both families.
        for bad_val in (1, 0, "true", "false", None):
            with self.assertRaises(ServerStoreError) as ctx_ud:
                self.store.update_physical_slot(self.admin, "de10_standard_01", {"enabled": bad_val})
            self.assertEqual(ctx_ud.exception.code, "invalid_enabled")
            with self.assertRaises(ServerStoreError) as ctx_up:
                self.store.update_physical_slot(self.admin, "pynq_bool_ok", {"enabled": bad_val})
            self.assertEqual(ctx_up.exception.code, "invalid_enabled")

    def test_low2_non_fault_error_codes_include_de10_request_codes(self) -> None:
        from gateway.services.programmer import NON_FAULT_ERROR_CODES

        for code in (
            "board_disabled",
            "unsupported_quartus_format",
            "missing_usb_selector",
            "invalid_quartus_target",
        ):
            self.assertIn(code, NON_FAULT_ERROR_CODES)
        self.assertNotIn("dirty_state_persist_failed", NON_FAULT_ERROR_CODES)

    def test_low3_board_view_fpga_part_fallback_keeps_unregistered_de10_alias_disabled(self) -> None:
        self.store.mark_gateway_online("gw-de10")
        self.store.record_gateway_heartbeat("gw-de10")
        # Unregistered alias with no physical_slots row reporting DE10 fpga_part (mixed case).
        self.store.upsert_board_status("gw-de10", {
            "board_id": "de10_unreg_alias",
            "fpga_part": "5csxfc6d6F31C6",
            "display_name": "Unregistered DE10 Alias",
            "usb_detected": True,
            "jtag_detected": True,
            "hardware_detected": True,
            "detected_fpga_model": "5csxfc6d6",
            "operational_status": "operational",
            "programming_state": "idle",
            "last_scan_at": "2027-01-02T06:00:00+00:00",
        })
        view = self.store.get_board("de10_unreg_alias")
        self.assertFalse(view["enabled"])
        self.assertFalse(view["programming_enabled"])
        self.assertEqual(view["availability"], "unavailable")
        self.assertEqual(view["display_status"], "DISABLED")
        self.assertEqual(view["baseline_id"], "intel_de10_standard_manual")
        with self.assertRaises(ServerStoreError) as ctx_res:
            self.store.reserve_board("de10_unreg_alias", self.users[0])
        self.assertEqual(ctx_res.exception.code, "slot_disabled")

    def test_quartus_executable_helpers_and_fallback(self) -> None:
        from gateway.services.programmer import (
            find_jtagconfig_executable,
            find_quartus_pgm_executable,
        )

        # Configured absolute paths resolve directly when present & executable.
        self.assertEqual(
            find_quartus_pgm_executable(self.de10_prof),
            "/home/sahiln/opt/quartus/qprogrammer/bin/quartus_pgm",
        )
        self.assertEqual(
            find_jtagconfig_executable(self.de10_prof),
            "/home/sahiln/opt/quartus/qprogrammer/bin/jtagconfig",
        )

        # Missing configured path falls back to PATH lookup, or None when absent.
        missing_prof = replace(
            self.de10_prof,
            programmer_executable="/nonexistent/quartus_pgm",
            jtag_executable="/nonexistent/jtagconfig",
        )
        with mock.patch("gateway.services.programmer.shutil.which", return_value="/usr/local/bin/quartus_pgm") as mw:
            self.assertEqual(find_quartus_pgm_executable(missing_prof), "/usr/local/bin/quartus_pgm")
            mw.assert_called_once_with("quartus_pgm")
        with mock.patch("gateway.services.programmer.shutil.which", return_value="/usr/local/bin/jtagconfig") as mw2:
            self.assertEqual(find_jtagconfig_executable(missing_prof), "/usr/local/bin/jtagconfig")
            mw2.assert_called_once_with("jtagconfig")
        with mock.patch("gateway.services.programmer.shutil.which", return_value=None):
            self.assertIsNone(find_quartus_pgm_executable(missing_prof))
            self.assertIsNone(find_jtagconfig_executable(missing_prof))

        # FPGAProgrammer.program() uses find_quartus_pgm_executable() when using default finder.
        sof_p = self.cfg.jobs_dir / "lookup.sof"
        sof_p.write_bytes(_make_sof())
        enabled_prof = replace(self.de10_prof, enabled=True)
        inv = {
            "de10_standard_01": replace(
                validate_slot_entries(build_de10_standard_slot_definitions(usb_paths=_de10_paths()))["de10_standard_01"],
                profile=enabled_prof,
                enabled=True,
                programming_enabled=True,
            )
        }
        seen_cmds = []
        prog = FPGAProgrammer(
            config=self.cfg,
            hardware_scanner=lambda **_kw: {
                "usb": {"detected": True, "devices": [_blaster_dev("001:021", _de10_paths()["de10_standard_01"])]},
                "jtag": {"detected": True, "fpga_model": "5CSXFC6D6", "idcode": "0x02D020DD"},
            },
            command_runner=lambda cmd, _t: (seen_cmds.append(list(cmd)), CommandResult(0, "ok", "", False))[1],
            board_inventory=inv,
        )
        res = prog.program(ProgrammingRequest(
            job_id="j-lookup",
            board_id="de10_standard_01",
            bitstream_path=str(sof_p),
            requested_by="tester",
        ))
        self.assertEqual(res["status"], "programmed")
        self.assertEqual(seen_cmds[0][0], "/home/sahiln/opt/quartus/qprogrammer/bin/quartus_pgm")


if __name__ == "__main__":
    unittest.main()
