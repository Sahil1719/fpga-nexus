"""M24 P2.3b Step 3 tests: strict v2 WS handshake, passive-to-active discovery, callbacks & ACK matching."""

from __future__ import annotations

import dataclasses
import queue
import socket
import struct
import tempfile
import threading
import time
import unittest
from pathlib import Path
from typing import Dict, List, Mapping, Optional, Tuple
from unittest import mock

from common.baselines import (
    DEFAULT_BASELINE_REGISTRY,
    CleanupStrategy,
    GoldenBaselineSpec,
    PhysicalValidationStatus,
)
from common.bitstream import XILINX_BIT_HEADER_PREFIX, XILINX_SYNC_WORD, compute_sha256_bytes
from common.boards import get_board_profile
from gateway.config import GatewayConfig
from gateway.hardware.inventory import BoardInstance
from gateway.services import remote_client as rc_mod
from gateway.services.board_manager import BoardManager
from gateway.services.cleanup import (
    BaseCleanupAdapter,
    CleanupDispatcher,
    CleanupRequest,
    CleanupResult,
    CleanupStatus,
    CleanupTrigger,
    CleanupVerification,
)
from gateway.services.job_manager import GatewayJobManager
from gateway.services.programmer import CommandResult, FPGAProgrammer
from gateway.services.remote_client import GatewayRemoteClient


def _synthetic_pynq_bit() -> bytes:
    def tag(key: bytes, val: str) -> bytes:
        raw = val.encode("ascii") + b"\x00"
        return key + struct.pack(">H", len(raw)) + raw

    body = b"\xff" * 32 + b"\x00\x00\x00\xbb\x11\x22\x00\x44" + b"\xff" * 16 + XILINX_SYNC_WORD + b"\x20\x00\x00\x00" * 4
    return (
        XILINX_BIT_HEADER_PREFIX
        + tag(b"a", "step3;Generator=unit-test")
        + tag(b"b", "xc7z020clg400-1")
        + tag(b"c", "2026/12/31")
        + tag(b"d", "12:00:00")
        + b"e"
        + struct.pack(">I", len(body))
        + body
    )


def _baseline_map(enabled_ids: set[str]) -> Dict[str, GoldenBaselineSpec]:
    out: Dict[str, GoldenBaselineSpec] = {}
    for s in DEFAULT_BASELINE_REGISTRY:
        en = s.baseline_id in enabled_ids
        out[s.baseline_id] = dataclasses.replace(
            s,
            auto_cleanup_supported=en,
            physical_validation_status=PhysicalValidationStatus.PASSED if en else PhysicalValidationStatus.PENDING,
            golden_artifact_sha256=("a" * 64) if en and not s.golden_artifact_sha256 else s.golden_artifact_sha256,
        )
    return out


class _FakeWS:
    def __init__(self, inbound: Optional[List[Optional[dict]]] = None) -> None:
        self.sent: List[dict] = []
        self.closed = False
        self._in: "queue.Queue[Optional[dict]]" = queue.Queue()
        for item in inbound or []:
            self._in.put(item)

    def push_in(self, item: Optional[dict]) -> None:
        self._in.put(item)

    def send_json(self, payload: dict) -> None:
        self.sent.append(payload)

    def recv_json(self, timeout: float = 0.1):
        try:
            return self._in.get(timeout=timeout)
        except queue.Empty as exc:
            raise socket.timeout() from exc

    def close(self) -> None:
        self.closed = True


class _RecordingCramAdapter(BaseCleanupAdapter):
    strategy = CleanupStrategy.LOAD_GOLDEN_IDLE_CRAM
    adapter_name = "step3_mock_cram"

    def __init__(self, events: List[str], *, verified: object = True) -> None:
        self.events = events
        self.verified = verified
        self.calls = 0

    def cleanup(
        self,
        request: CleanupRequest,
        spec: GoldenBaselineSpec,
        *,
        resolved_device: Mapping[str, object],
        baselines_root: Optional[Path] = None,
    ) -> CleanupResult:
        self.calls += 1
        self.events.append("adapter_cleanup")
        return CleanupResult(
            job_id=request.job_id,
            board_id=request.board_id,
            baseline_id=spec.baseline_id,
            cleanup_strategy=spec.cleanup_strategy.value,
            status=CleanupStatus.CLEANED,
            dirty_flag_cleared=self.verified is True,
            quarantine_required=self.verified is not True,
            adapter=self.adapter_name,
            verification=CleanupVerification(verified=self.verified, method="mock_verify"),  # type: ignore[arg-type]
            board_identity={
                "ftdi_serial": str(resolved_device.get("ftdi_serial") or "") or None,
                "usb_path": str(resolved_device.get("usb_path") or "") or None,
                "busdev_num": str(resolved_device.get("busdev_num") or "") or None,
            },
        )


def _inventory_pynq_and_mdp01() -> Dict[str, BoardInstance]:
    pynq = get_board_profile("pynq_z2")
    mdp = get_board_profile("lattice_ice40up5k_mdp")
    return {
        "pynq_z2": BoardInstance(
            board_id="pynq_z2",
            profile_id="pynq_z2",
            display_name="PYNQ-Z2",
            profile=pynq,
            usb_path="pci-0000:00:14.0-usb-0:1.1",
        ),
        "mdp-01": BoardInstance(
            board_id="mdp-01",
            profile_id=mdp.board_id,
            display_name="MDP-01",
            profile=mdp,
            ftdi_serial="MDP01SPI",
            usb_path="pci-0000:00:14.0-usb-0:8.3",
            configuration_profile="mdp_spi_flash",
            enabled=False,
            programming_enabled=False,
        ),
    }


def _wait_until(pred, timeout: float = 2.0) -> bool:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if pred():
            return True
        time.sleep(0.01)
    return pred()


class TestStep3HandshakeAndRecovery(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.cfg = GatewayConfig.from_data_dir(self.tmp)
        self.cfg.ensure_dirs()
        self.scan_calls: List[tuple[str, bool]] = []
        self.usb_devices: List[dict] = [
            {
                "vendor_id": "0403",
                "product_id": "6010",
                "busdev_num": "001:010",
                "usb_path": "pci-0000:00:14.0-usb-0:1.1",
                "ftdi_serial": None,
                "vendor_string": "Xilinx",
                "model_string": "TUL",
            },
            {
                "vendor_id": "0403",
                "product_id": "6010",
                "busdev_num": "001:022",
                "usb_path": "pci-0000:00:14.0-usb-0:8.3",
                "ftdi_serial": "MDP01SPI",
                "vendor_string": "FTDI",
                "model_string": "Dual_RS232-HS",
            },
        ]

        def fake_active_scan(**kw):
            prof = kw.get("profile")
            bid = prof.board_id if prof else "unknown"
            self.scan_calls.append((bid, False))
            if bid == "lattice_ice40up5k_mdp":
                raise AssertionError("MDP-01 must remain passive-only")
            return {
                "usb": {"detected": True, "devices": [self.usb_devices[0]]},
                "jtag": {"detected": True, "fpga_model": "xc7z020", "idcode": "0x03727093"},
                "hardware_status": "ready",
            }

        self.bm = BoardManager(
            config=self.cfg,
            board_inventory=_inventory_pynq_and_mdp01(),
            hardware_scanner=fake_active_scan,
            usb_detector=lambda: {"detected": bool(self.usb_devices), "devices": list(self.usb_devices)},
            auto_discover_usb=False,
        )
        self.jm = GatewayJobManager(
            config=self.cfg,
            programmer=FPGAProgrammer(config=self.cfg, hardware_scanner=fake_active_scan),
        )

    def tearDown(self) -> None:
        self.jm.close()
        self.bm.close()
        self._tmp.cleanup()

    def test_v2_handshake_passive_recovery_and_transition_to_active(self) -> None:
        ws = _FakeWS()
        client = GatewayRemoteClient(
            server_ws_url="ws://127.0.0.1:1/ws/gateway",
            gateway_id="gw-1",
            gateway_token="tok",
            board_manager=self.bm,
            job_manager=self.jm,
            config=self.cfg,
            heartbeat_interval=60.0,
            reconnect_initial=0.05,
            gateway_boot_id="boot-step3-1",
        )
        real_refresh = self.bm.refresh_hardware

        def spy_refresh(bid: str = "pynq_z2", **kw):
            self.scan_calls.append((bid, bool(kw.get("passive_only", False))))
            return real_refresh(bid, **kw)

        with (
            mock.patch.object(rc_mod, "connect_ws", return_value=ws),
            mock.patch.object(self.bm, "refresh_hardware", side_effect=spy_refresh),
        ):
            client.start()
            self.assertTrue(_wait_until(lambda: any(m.get("type") == "register" for m in ws.sent)))
            # Before registered ACK arrives, gateway MUST NOT mark connected.
            self.assertFalse(client.connected_event.is_set())
            reg = next(m for m in ws.sent if m.get("type") == "register")
            self.assertEqual(reg["protocol_version"], 2)
            self.assertEqual(reg["gateway_boot_id"], "boot-step3-1")
            self.assertTrue(bool(reg["gateway_started_at"]))
            self.assertIn("continuity_mirror", reg["capabilities"]["features"])
            self.assertIn("pynq_z2", reg["board_continuity"])
            self.assertIn("mdp-01", reg["board_continuity"])
            # Initial registration scans were passive-only and never fabricated JTAG readiness.
            self.assertTrue(all(passive for _bid, passive in self.scan_calls if _bid in ("pynq_z2", "mdp-01")))
            for b in reg["boards"]:
                self.assertEqual(b["scan_mode"], "passive")
                self.assertFalse(b["jtag_detected"])
                self.assertEqual(b["operational_status"], "offline")

            # Server accepts registration while STILL reconciling.
            ws.push_in({
                "type": "registered",
                "ok": True,
                "protocol_version": 2,
                "gateway_id": "gw-1",
                "gateway_boot_id": "boot-step3-1",
                "server_reconciling": True,
                "board_reconcile_results": {"pynq_z2": {"outcome": "marked_dirty"}},
            })
            self.assertTrue(client.connected_event.wait(timeout=2.0))
            self.assertTrue(client._is_in_recovery())
            # Job assignment during recovery MUST be refused.
            client._handle_job_assign({"type": "job_assign", "job_id": "j-rec-blk", "board_id": "pynq_z2", "idempotency_key": "prog:pynq_z2:j-rec-blk"})
            self.assertTrue(_wait_until(lambda: any(m.get("type") == "job_ack" for m in ws.sent)))
            ack = next(m for m in ws.sent if m.get("type") == "job_ack")
            self.assertIs(ack["accepted"], False)
            self.assertEqual(ack["error"]["code"], "server_reconciling")

            # Server finishes reconciliation via heartbeat_ack -> active scan runs for pynq_z2, MDP-01 stays passive-only!
            pre_len = len(self.scan_calls)
            ws.push_in({"type": "heartbeat_ack", "server_reconciling": False})
            self.assertTrue(_wait_until(lambda: any(b == "pynq_z2" and not p for b, p in self.scan_calls[pre_len:])))
            self.assertFalse(client._is_in_recovery())
            self.assertTrue(all(p for b, p in self.scan_calls if b == "mdp-01"))
            ws.push_in(None)
            client.stop(timeout=2.0)

    def test_strict_handshake_rejections_and_stable_boot_id_on_reconnect(self) -> None:
        bad_responses = [
            {"type": "registered", "protocol_version": 2, "gateway_id": "gw-1", "gateway_boot_id": "boot-rej", "server_reconciling": False},  # missing ok
            {"type": "registered", "ok": False, "protocol_version": 2, "gateway_id": "gw-1", "gateway_boot_id": "boot-rej", "server_reconciling": False},
            {"type": "registered", "ok": 1, "protocol_version": 2, "gateway_id": "gw-1", "gateway_boot_id": "boot-rej", "server_reconciling": False},
            {"type": "registered", "ok": True, "protocol_version": 1, "gateway_id": "gw-1", "gateway_boot_id": "boot-rej", "server_reconciling": False},
            {"type": "registered", "ok": True, "protocol_version": 2, "gateway_id": "gw-other", "gateway_boot_id": "boot-rej", "server_reconciling": False},
            {"type": "registered", "ok": True, "protocol_version": 2, "gateway_id": "gw-1", "gateway_boot_id": "boot-WRONG", "server_reconciling": False},
            {"type": "registered", "ok": True, "protocol_version": 2, "gateway_id": "gw-1", "gateway_boot_id": "boot-rej", "server_reconciling": "false"},
        ]
        # Seed one recovered job & one unacked result to confirm they are sent on reconnect.
        self.jm.record_remote_ack(job_id="rec-1", idempotency_key="prog:pynq_z2:rec-1", board_id="pynq_z2", gateway_boot_id="boot-old")
        self.assertEqual(self.jm.recover_interrupted_jobs(), 1)

        sockets: List[_FakeWS] = []

        def fake_connect(*_a, **_kw):
            idx = len(sockets)
            if idx < len(bad_responses):
                w = _FakeWS([bad_responses[idx]])
            else:
                w = _FakeWS([{
                    "type": "registered",
                    "ok": True,
                    "protocol_version": 2,
                    "gateway_id": "gw-1",
                    "gateway_boot_id": "boot-rej",
                    "server_reconciling": False,
                }])
            sockets.append(w)
            return w

        client = GatewayRemoteClient(
            server_ws_url="ws://127.0.0.1:1/ws/gateway",
            gateway_id="gw-1",
            gateway_token="tok",
            board_manager=self.bm,
            job_manager=self.jm,
            config=self.cfg,
            heartbeat_interval=60.0,
            reconnect_initial=0.02,
            reconnect_max=0.02,
            gateway_boot_id="boot-rej",
        )
        with mock.patch.object(rc_mod, "connect_ws", side_effect=fake_connect):
            client.start()
            self.assertTrue(client.connected_event.wait(timeout=3.0))
            self.assertEqual(client.connection_count, 1)
            self.assertEqual(len(sockets), len(bad_responses) + 1)
            seen_boots = [next(m["gateway_boot_id"] for m in s.sent if m.get("type") == "register") for s in sockets]
            self.assertEqual(set(seen_boots), {"boot-rej"})
            first_reg = next(m for m in sockets[-1].sent if m.get("type") == "register")
            self.assertEqual(len(first_reg["recovered_jobs"]), 1)
            self.assertEqual(first_reg["recovered_jobs"][0]["status"], "failed")
            self.assertEqual(first_reg["recovered_jobs"][0]["gateway_boot_id"], "boot-old")
            sockets[-1].push_in(None)
            client.stop(timeout=2.0)

    def test_continuity_snapshot_is_bounded(self) -> None:
        huge = {f"b-{i:03d}": {"mirror_valid": True} for i in range(300)}
        client = GatewayRemoteClient(
            server_ws_url="ws://127.0.0.1:1/ws/gateway",
            gateway_id="gw-1",
            gateway_token="tok",
            board_manager=self.bm,
            job_manager=self.jm,
            config=self.cfg,
            gateway_boot_id="boot-cap",
        )
        with mock.patch.object(self.bm, "get_continuity_snapshot", return_value=huge):
            snap = client._collect_bounded_continuity()
        self.assertEqual(len(snap), 256)


class TestStep3ExecutionCallbacksAndAcks(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.cfg = GatewayConfig.from_data_dir(self.tmp)
        self.cfg.ensure_dirs()
        self.events: List[str] = []
        self.bit = self.cfg.jobs_dir / "valid.bit"
        raw = _synthetic_pynq_bit()
        self.bit.write_bytes(raw)
        self.bit_sha = compute_sha256_bytes(raw)
        self.local_devs: List[dict] = [
            {
                "vendor_id": "0403",
                "product_id": "6010",
                "busdev_num": "001:010",
                "usb_path": "pci-0000:00:14.0-usb-0:1.1",
                "ftdi_serial": None,
                "vendor_string": "Xilinx",
                "model_string": "TUL",
            }
        ]
        pynq = get_board_profile("pynq_z2")
        inv = {
            "pynq_z2": BoardInstance(
                board_id="pynq_z2",
                profile_id="pynq_z2",
                display_name="PYNQ-Z2",
                profile=pynq,
                usb_path="pci-0000:00:14.0-usb-0:1.1",
            )
        }
        self.bm = BoardManager(
            config=self.cfg,
            board_inventory=inv,
            hardware_scanner=lambda **_kw: {
                "usb": {"detected": bool(self.local_devs), "devices": list(self.local_devs)},
                "jtag": {"detected": True, "fpga_model": "xc7z020", "idcode": "0x03727093"},
                "hardware_status": "ready",
            },
            usb_detector=lambda: {"detected": bool(self.local_devs), "devices": list(self.local_devs)},
            auto_discover_usb=False,
        )
        self.prog_runner_calls = 0

        def runner(_cmd, _timeout):
            self.prog_runner_calls += 1
            self.events.append("command_runner")
            return CommandResult(returncode=0, stdout="ok", stderr="")

        self.jm = GatewayJobManager(
            config=self.cfg,
            programmer=FPGAProgrammer(
                config=self.cfg,
                board_inventory=self.bm.inventory,
                board_resolver=self.bm.get_instance,
                hardware_scanner=lambda **_kw: {
                    "usb": {"detected": bool(self.local_devs), "devices": list(self.local_devs)},
                    "jtag": {"detected": True, "fpga_model": "xc7z020", "idcode": "0x03727093"},
                    "hardware_status": "ready",
                },
                command_runner=runner,
                executable_finder=lambda _n: "/usr/bin/openFPGALoader",
            ),
        )
        self.adapter = _RecordingCramAdapter(self.events)
        self.client = GatewayRemoteClient(
            server_ws_url="ws://127.0.0.1:1/ws/gateway",
            gateway_id="gw-1",
            gateway_token="tok",
            board_manager=self.bm,
            job_manager=self.jm,
            config=self.cfg,
            cleanup_dispatcher=CleanupDispatcher(adapters=(self.adapter,)),
            baseline_registry=_baseline_map({"pynq_z2_idle"}),
            gateway_boot_id="boot-exec-1",
        )
        with self.client._state_lock:
            self.client._registered = True
            self.client._recovery_mode = False

    def tearDown(self) -> None:
        self.client.stop(timeout=1.0)
        self.jm.close()
        self.bm.close()
        self._tmp.cleanup()

    def _seed_clean(self) -> None:
        self.bm.record_verified_clean_mirror(
            "pynq_z2",
            cleanup_job_id="cln-seed",
            cleanup_cycle_id="cyc-seed",
            gateway_boot_id="boot-exec-1",
            usb_path="pci-0000:00:14.0-usb-0:1.1",
            verified=True,
        )
        self.assertTrue(
            self.bm.confirm_clean_mirror_by_server(
                "pynq_z2",
                cleanup_job_id="cln-seed",
                cleanup_cycle_id="cyc-seed",
                gateway_boot_id="boot-exec-1",
            )
        )

    def _drain_outbox(self) -> List[dict]:
        out: List[dict] = []
        while True:
            try:
                out.append(self.client._outbox.get_nowait())
            except queue.Empty:
                break
        return out

    def test_programming_dirty_before_mutate_and_db_failure_blocks_exec(self) -> None:
        self._seed_clean()
        orig_dirty = self.bm.mark_board_dirty_local

        def spy_dirty(*args, **kwargs):
            self.events.append("mark_dirty")
            return orig_dirty(*args, **kwargs)

        self.jm.submit_job("pynq_z2", str(self.bit), job_id="p-ord-1", expected_sha256=self.bit_sha, gateway_boot_id="boot-exec-1")
        with mock.patch.object(self.bm, "mark_board_dirty_local", side_effect=spy_dirty):
            self.assertTrue(self.client._run_one_queued("pynq_z2"))
        self.assertEqual(self.events, ["mark_dirty", "command_runner"])
        # Stays dirty after successful programming.
        self.assertIs(self.bm.get_continuity_snapshot("pynq_z2")["pynq_z2"]["dirty_flag"], True)

        # DB failure inside before_mutate_callback prevents subprocess launch.
        self._seed_clean()
        self.events.clear()
        self.prog_runner_calls = 0
        self.jm.submit_job("pynq_z2", str(self.bit), job_id="p-fail-db", expected_sha256=self.bit_sha, gateway_boot_id="boot-exec-1")
        with mock.patch.object(self.bm, "mark_board_dirty_local", side_effect=RuntimeError("db locked")):
            self.assertTrue(self.client._run_one_queued("pynq_z2"))
        self.assertEqual(self.prog_runner_calls, 0)
        out = self._drain_outbox()
        res_msg = next(m for m in out if m.get("type") == "job_result" and m.get("job_id") == "p-fail-db")
        self.assertEqual(res_msg["result"]["status"], "failed")
        self.assertEqual(res_msg["result"]["error"]["code"], "dirty_state_persist_failed")
        self.assertIs(res_msg["result"]["fault"], True)
        self.assertEqual(self.bm.get_board_status("pynq_z2")["operational_status"], "fault")

    def test_cleanup_dirty_before_mutate_db_fail_verified_mirror_and_strict_ack(self) -> None:
        self._seed_clean()
        orig_dirty = self.bm.mark_board_dirty_local

        def spy_dirty(*args, **kwargs):
            self.events.append("mark_dirty_cleaning")
            return orig_dirty(*args, **kwargs)

        # Successful cleanup sequence + two-step clean confirmation.
        self.jm.record_remote_ack(
            job_id="cln-ok-1",
            idempotency_key="cleanup:pynq_z2:cyc-ok-1",
            board_id="pynq_z2",
            job_type="cleanup",
            cleanup_cycle_id="cyc-ok-1",
            gateway_boot_id="boot-exec-1",
            baseline_id="pynq_z2_idle",
            metadata={"baseline_id": "pynq_z2_idle", "usb_path": "pci-0000:00:14.0-usb-0:1.1"},
        )
        with mock.patch.object(self.bm, "mark_board_dirty_local", side_effect=spy_dirty):
            self.assertTrue(self.client._run_one_queued("pynq_z2"))
        self.assertEqual(self.events, ["mark_dirty_cleaning", "adapter_cleanup"])
        snap = self.bm.get_continuity_snapshot("pynq_z2")["pynq_z2"]
        self.assertIs(snap["dirty_flag"], False)
        self.assertEqual(snap["cleanup_state"], "idle")
        self.assertEqual(snap["last_clean_job_id"], "cln-ok-1")
        self.assertIs(snap["clean_confirmed_by_server"], False)

        # Stale/mismatched ACKs MUST be rejected.
        self.assertFalse(self.client._handle_job_result_ack({"type": "job_result_ack", "job_id": "cln-ok-1"}))
        self.assertFalse(self.client._handle_job_result_ack({"type": "job_result_ack", "job_id": "cln-ok-1", "idempotency_key": "wrong", "cleanup_cycle_id": "cyc-ok-1", "status": "cleaned"}))
        self.assertFalse(self.client._handle_job_result_ack({"type": "job_result_ack", "job_id": "cln-ok-1", "idempotency_key": "cleanup:pynq_z2:cyc-ok-1", "cleanup_cycle_id": "cyc-wrong", "status": "cleaned"}))
        self.assertFalse(self.client._handle_job_result_ack({"type": "job_result_ack", "job_id": "cln-ok-1", "idempotency_key": "cleanup:pynq_z2:cyc-ok-1", "cleanup_cycle_id": "cyc-ok-1", "status": "failed"}))
        self.assertFalse(self.client._handle_job_result_ack({"type": "job_result_ack", "job_id": "cln-ok-1", "idempotency_key": "cleanup:pynq_z2:cyc-ok-1", "status": "cleaned"}))
        self.assertEqual(self.jm.get_job("cln-ok-1")["result_acked"], 0)
        self.assertIs(self.bm.get_continuity_snapshot("pynq_z2")["pynq_z2"]["clean_confirmed_by_server"], False)

        # Exact matching ACK confirms both job and mirror.
        self.assertTrue(self.client._handle_job_result_ack({
            "type": "job_result_ack",
            "job_id": "cln-ok-1",
            "idempotency_key": "cleanup:pynq_z2:cyc-ok-1",
            "cleanup_cycle_id": "cyc-ok-1",
            "status": "cleaned",
        }))
        self.assertEqual(self.jm.get_job("cln-ok-1")["result_acked"], 1)
        self.assertIs(self.bm.get_continuity_snapshot("pynq_z2")["pynq_z2"]["clean_confirmed_by_server"], True)

        # Failed dirty persistence prevents cleanup adapter invocation.
        self.adapter.calls = 0
        self.jm.record_remote_ack(
            job_id="cln-dbfail",
            idempotency_key="cleanup:pynq_z2:cyc-dbfail",
            board_id="pynq_z2",
            job_type="cleanup",
            cleanup_cycle_id="cyc-dbfail",
            gateway_boot_id="boot-exec-1",
            baseline_id="pynq_z2_idle",
            metadata={"baseline_id": "pynq_z2_idle", "usb_path": "pci-0000:00:14.0-usb-0:1.1"},
        )
        self._drain_outbox()
        with mock.patch.object(self.bm, "mark_board_dirty_local", side_effect=RuntimeError("readonly db")):
            self.assertTrue(self.client._run_one_queued("pynq_z2"))
        self.assertEqual(self.adapter.calls, 0)
        msg = next(m for m in self._drain_outbox() if m.get("type") == "job_result" and m.get("job_id") == "cln-dbfail")
        self.assertEqual(msg["result"]["error"]["code"], "dirty_state_persist_failed")
        self.assertFalse(msg["result"]["dirty_flag_cleared"])
        self.assertTrue(msg["result"]["quarantine_required"])

    def test_ignores_server_candidate_devices_and_detects_local_ambiguity(self) -> None:
        # Server tries to spoof candidate_devices while local USB is empty -> usb_mismatch.
        self.local_devs = []
        with mock.patch.object(self.client, "_ensure_board_pipeline"):
            with self.client._pipeline_lock:
                self.client._exec_wake["pynq_z2"] = threading.Event()
            self.client._handle_cleanup_assign({
                "type": "cleanup_assign",
                "job_id": "cln-spoof",
                "board_id": "pynq_z2",
                "idempotency_key": "cleanup:pynq_z2:cyc-spoof",
                "cleanup_cycle_id": "cyc-spoof",
                "baseline_id": "pynq_z2_idle",
                "usb_path": "pci-0000:00:14.0-usb-0:1.1",
                "candidate_devices": [{"usb_path": "pci-0000:00:14.0-usb-0:1.1", "busdev_num": "001:099"}],
            })
        self.assertTrue(self.client._run_one_queued("pynq_z2"))
        self.assertEqual(self.adapter.calls, 0)
        self.assertEqual(self.jm.get_job("cln-spoof")["error_code"], "usb_mismatch")

        # Reset quarantined mirror for next sub-case.
        with self.bm._lock:
            self.bm._conn.execute("UPDATE board_states SET cleanup_state = 'unknown_dirty' WHERE board_id = 'pynq_z2'")
            self.bm._conn.commit()
        # Local discovery has 2 ambiguous devices matching the same selector -> ambiguous_usb_device.
        self.local_devs = [
            {"vendor_id": "0403", "product_id": "6010", "busdev_num": "001:010", "usb_path": "pci-0000:00:14.0-usb-0:1.1", "vendor_string": "Xilinx", "model_string": "TUL"},
            {"vendor_id": "0403", "product_id": "6010", "busdev_num": "001:011", "usb_path": "pci-0000:00:14.0-usb-0:1.1", "vendor_string": "Xilinx", "model_string": "TUL"},
        ]
        self.jm.record_remote_ack(
            job_id="cln-ambig",
            idempotency_key="cleanup:pynq_z2:cyc-ambig",
            board_id="pynq_z2",
            job_type="cleanup",
            cleanup_cycle_id="cyc-ambig",
            gateway_boot_id="boot-exec-1",
            baseline_id="pynq_z2_idle",
            metadata={"baseline_id": "pynq_z2_idle", "usb_path": "pci-0000:00:14.0-usb-0:1.1"},
        )
        self.assertTrue(self.client._run_one_queued("pynq_z2"))
        self.assertEqual(self.adapter.calls, 0)
        self.assertEqual(self.jm.get_job("cln-ambig")["error_code"], "ambiguous_usb_device")

    def test_cancellation_emits_full_metadata(self) -> None:
        self.jm.submit_job("pynq_z2", str(self.bit), job_id="p-can-1", expected_sha256=self.bit_sha, idempotency_key="prog:pynq_z2:p-can-1")
        self.client._handle_job_cancel({"type": "job_cancel", "job_id": "p-can-1"})
        msgs = self._drain_outbox()
        p_msg = next(m for m in msgs if m.get("type") == "job_result" and m.get("job_id") == "p-can-1")
        self.assertEqual(p_msg["job_type"], "program")
        self.assertEqual(p_msg["idempotency_key"], "prog:pynq_z2:p-can-1")
        self.assertEqual(p_msg["result"]["status"], "cancelled")

        self.jm.record_remote_ack(
            job_id="c-can-1",
            idempotency_key="cleanup:pynq_z2:cyc-can-1",
            board_id="pynq_z2",
            job_type="cleanup",
            cleanup_cycle_id="cyc-can-1",
            gateway_boot_id="boot-exec-1",
            baseline_id="pynq_z2_idle",
        )
        self.client._handle_job_cancel({"type": "job_cancel", "job_id": "c-can-1"})
        msgs2 = self._drain_outbox()
        c_msg = next(m for m in msgs2 if m.get("type") == "job_result" and m.get("job_id") == "c-can-1")
        self.assertEqual(c_msg["job_type"], "cleanup")
        self.assertEqual(c_msg["idempotency_key"], "cleanup:pynq_z2:cyc-can-1")
        self.assertEqual(c_msg["cleanup_cycle_id"], "cyc-can-1")
        self.assertEqual(c_msg["result"]["status"], "cancelled")

    def _run_non_mdp_cleanup_case(
        self,
        *,
        board_id: str,
        baseline_id: str,
        instance: BoardInstance,
        local_devs: List[dict],
        assign_extra: Optional[dict] = None,
        job_id: str = "cln-nm-1",
        cycle_id: str = "cyc-nm-1",
    ) -> Tuple[dict, List[dict], int]:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        cfg = GatewayConfig.from_data_dir(Path(tmp.name) / "gw")
        cfg.ensure_dirs()
        bm = BoardManager(
            config=cfg,
            board_inventory={board_id: instance},
            hardware_scanner=lambda **_kw: {"usb": {"detected": bool(local_devs), "devices": list(local_devs)}, "jtag": {"detected": False}},
            usb_detector=lambda: {"detected": bool(local_devs), "devices": list(local_devs)},
            auto_discover_usb=False,
        )
        self.addCleanup(bm.close)
        jm = GatewayJobManager(config=cfg, programmer=FPGAProgrammer(config=cfg, hardware_scanner=lambda **_kw: {"usb": {"detected": False, "devices": []}, "jtag": {"detected": False}}))
        self.addCleanup(jm.close)
        events: List[str] = []
        adapter = _RecordingCramAdapter(events)
        client = GatewayRemoteClient(
            server_ws_url="ws://127.0.0.1:1/ws/gateway",
            gateway_id="gw-1",
            gateway_token="tok",
            board_manager=bm,
            job_manager=jm,
            config=cfg,
            cleanup_dispatcher=CleanupDispatcher(adapters=(adapter,)),
            baseline_registry=_baseline_map({baseline_id}),
            gateway_boot_id="boot-nm-1",
        )
        self.addCleanup(lambda: client.stop(timeout=1.0))
        with client._state_lock:
            client._registered = True
            client._recovery_mode = False
        msg = {
            "type": "cleanup_assign",
            "job_id": job_id,
            "board_id": board_id,
            "idempotency_key": f"cleanup:{board_id}:{cycle_id}",
            "cleanup_cycle_id": cycle_id,
            "baseline_id": baseline_id,
            "cleanup_strategy": "load_golden_idle_cram",
        }
        if assign_extra:
            msg.update(assign_extra)
        with mock.patch.object(client, "_ensure_board_pipeline"):
            with client._pipeline_lock:
                client._exec_wake[board_id] = threading.Event()
            client._handle_cleanup_assign(msg)
        self.assertTrue(client._run_one_queued(board_id))
        out: List[dict] = []
        while True:
            try:
                out.append(client._outbox.get_nowait())
            except queue.Empty:
                break
        return jm.get_job(job_id), out, adapter.calls

    def test_non_mdp_cleanup_uses_local_serial_primary_and_usb_path_fallback(self) -> None:
        ecp5_prof = get_board_profile("lattice_ecp5_versa_01")
        # 1. Non-MDP with local pinned FTDI serial succeeds even on rotated USB port when server omits selectors.
        ecp5_inst = BoardInstance(
            "lattice_ecp5_versa_01",
            "lattice_ecp5_versa_01",
            "ECP5 Versa 01",
            ecp5_prof,
            ftdi_serial="ECP5-UNIQ-01",
            usb_path="pci-0000:00:14.0-usb-0:2.1",
        )
        ecp5_devs = [{
            "vendor_id": "0403", "product_id": "6010", "busdev_num": "001:040",
            "usb_path": "pci-0000:00:14.0-usb-0:9.9", "ftdi_serial": "ECP5-UNIQ-01",
            "vendor_string": "FTDI", "model_string": "Lattice_ECP5_5G_VERSA_Board",
        }]
        job_s, msgs_s, calls_s = self._run_non_mdp_cleanup_case(
            board_id="lattice_ecp5_versa_01",
            baseline_id="lattice_ecp5_versa_idle",
            instance=ecp5_inst,
            local_devs=ecp5_devs,
            job_id="cln-nm-ser",
            cycle_id="cyc-nm-ser",
        )
        self.assertEqual(calls_s, 1)
        self.assertEqual(job_s["status"], "cleaned")
        res_s = next(m for m in msgs_s if m.get("type") == "job_result")
        self.assertEqual(res_s["result"]["board_identity"]["ftdi_serial"], "ECP5-UNIQ-01")

        # 2. Non-MDP with no FTDI serial falls back to locally pinned usb_path.
        pynq_prof = get_board_profile("pynq_z2")
        pynq_inst = BoardInstance(
            "pynq_z2", "pynq_z2", "PYNQ-Z2", pynq_prof,
            ftdi_serial=None, usb_path="pci-0000:00:14.0-usb-0:1.1",
        )
        pynq_devs = [{
            "vendor_id": "0403", "product_id": "6010", "busdev_num": "001:010",
            "usb_path": "pci-0000:00:14.0-usb-0:1.1", "ftdi_serial": None,
            "vendor_string": "Xilinx", "model_string": "TUL",
        }]
        job_p, msgs_p, calls_p = self._run_non_mdp_cleanup_case(
            board_id="pynq_z2",
            baseline_id="pynq_z2_idle",
            instance=pynq_inst,
            local_devs=pynq_devs,
            job_id="cln-nm-path",
            cycle_id="cyc-nm-path",
        )
        self.assertEqual(calls_p, 1)
        self.assertEqual(job_p["status"], "cleaned")
        res_p = next(m for m in msgs_p if m.get("type") == "job_result")
        self.assertEqual(res_p["result"]["board_identity"]["usb_path"], "pci-0000:00:14.0-usb-0:1.1")

        # 3. Valid server-supplied selector is preferred over local usb_path (port rotation).
        job_srv, _msgs_srv, calls_srv = self._run_non_mdp_cleanup_case(
            board_id="lattice_ecp5_versa_01",
            baseline_id="lattice_ecp5_versa_idle",
            instance=ecp5_inst,
            local_devs=ecp5_devs,
            assign_extra={"ftdi_serial": "ECP5-UNIQ-01"},
            job_id="cln-nm-srvpref",
            cycle_id="cyc-nm-srvpref",
        )
        self.assertEqual(calls_srv, 1)
        self.assertEqual(job_srv["status"], "cleaned")

    def test_non_mdp_cleanup_selector_failures_fail_closed_without_mutation(self) -> None:
        pynq_prof = get_board_profile("pynq_z2")
        ecp5_prof = get_board_profile("lattice_ecp5_versa_01")
        pynq_dev = {
            "vendor_id": "0403", "product_id": "6010", "busdev_num": "001:010",
            "usb_path": "pci-0000:00:14.0-usb-0:1.1", "ftdi_serial": None,
            "vendor_string": "Xilinx", "model_string": "TUL",
        }
        cases = [
            # (name, bid, baseline, inst, local_devs, assign_extra, expected_code)
            (
                "missing_local_selector",
                "pynq_z2", "pynq_z2_idle",
                BoardInstance("pynq_z2", "pynq_z2", "PYNQ-Z2", pynq_prof, ftdi_serial=None, usb_path=None),
                [pynq_dev], None, "missing_usb_selector",
            ),
            (
                "multiple_matching_devices",
                "pynq_z2", "pynq_z2_idle",
                BoardInstance("pynq_z2", "pynq_z2", "PYNQ-Z2", pynq_prof, ftdi_serial=None, usb_path="pci-0000:00:14.0-usb-0:1.1"),
                [pynq_dev, {**pynq_dev, "busdev_num": "001:011"}], None, "ambiguous_usb_device",
            ),
            (
                "spoofed_candidate_devices_ignored",
                "pynq_z2", "pynq_z2_idle",
                BoardInstance("pynq_z2", "pynq_z2", "PYNQ-Z2", pynq_prof, ftdi_serial=None, usb_path="pci-0000:00:14.0-usb-0:1.1"),
                [],
                {"candidate_devices": [{**pynq_dev, "busdev_num": "001:099"}]},
                "usb_mismatch",
            ),
            (
                "wrong_serial_same_port_rejected",
                "lattice_ecp5_versa_01", "lattice_ecp5_versa_idle",
                BoardInstance("lattice_ecp5_versa_01", "lattice_ecp5_versa_01", "ECP5 Versa 01", ecp5_prof, ftdi_serial="ECP5-UNIQ-01", usb_path="pci-0000:00:14.0-usb-0:2.1"),
                [{
                    "vendor_id": "0403", "product_id": "6010", "busdev_num": "001:040",
                    "usb_path": "pci-0000:00:14.0-usb-0:2.1", "ftdi_serial": "ECP5-WRONG-99",
                    "vendor_string": "FTDI", "model_string": "Lattice_ECP5_5G_VERSA_Board",
                }],
                None, "usb_mismatch",
            ),
            (
                "server_serial_conflicts_with_local_serial",
                "lattice_ecp5_versa_01", "lattice_ecp5_versa_idle",
                BoardInstance("lattice_ecp5_versa_01", "lattice_ecp5_versa_01", "ECP5 Versa 01", ecp5_prof, ftdi_serial="ECP5-UNIQ-01", usb_path="pci-0000:00:14.0-usb-0:2.1"),
                [{
                    "vendor_id": "0403", "product_id": "6010", "busdev_num": "001:040",
                    "usb_path": "pci-0000:00:14.0-usb-0:2.1", "ftdi_serial": "ECP5-OTHER-02",
                    "vendor_string": "FTDI", "model_string": "Lattice_ECP5_5G_VERSA_Board",
                }],
                {"ftdi_serial": "ECP5-OTHER-02"}, "usb_identity_conflict",
            ),
            (
                "malformed_server_selector_rejected",
                "pynq_z2", "pynq_z2_idle",
                BoardInstance("pynq_z2", "pynq_z2", "PYNQ-Z2", pynq_prof, ftdi_serial=None, usb_path="pci-0000:00:14.0-usb-0:1.1"),
                [pynq_dev],
                {"usb_path": "pci-0000:00:14.0-usb-0:1.1\nbad"},
                "invalid_usb_selector",
            ),
        ]
        for idx, (name, bid, base_id, inst, devs, extra, exp_code) in enumerate(cases):
            with self.subTest(case=name):
                job, msgs, calls = self._run_non_mdp_cleanup_case(
                    board_id=bid,
                    baseline_id=base_id,
                    instance=inst,
                    local_devs=devs,
                    assign_extra=extra,
                    job_id=f"cln-nmf-{idx}",
                    cycle_id=f"cyc-nmf-{idx}",
                )
                self.assertEqual(calls, 0)
                self.assertEqual(job["error_code"], exp_code)
                self.assertEqual([m["status"] for m in msgs if m.get("type") == "job_update"], [])
                res = next(m for m in msgs if m.get("type") == "job_result")
                self.assertIs(res["result"]["dirty_flag_cleared"], False)
                self.assertIs(res["result"]["quarantine_required"], True)
                self.assertNotEqual(res["result"]["status"], "cleaned")


if __name__ == "__main__":
    unittest.main()
