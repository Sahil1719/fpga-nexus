"""M24 P2.1 unit & mocked integration tests: job state machines, durable ACK, idempotency, timeout & reconciliation."""

from __future__ import annotations

import queue
import sqlite3
import tempfile
import threading
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Mapping, Optional

from common.baselines import (
    GoldenBaselineSpec,
    PhysicalValidationStatus,
    get_baseline_for_board,
    load_baseline_registry,
)
from common.jobs import (
    CLEANUP_JOB_TRANSITIONS,
    DEFAULT_DISPATCH_ACK_TIMEOUT_SECONDS,
    DEFAULT_MOCK_CLEANUP_TIMEOUT_SECONDS,
    PROGRAM_JOB_TRANSITIONS,
    JobType,
    build_idempotency_key,
    is_valid_job_transition,
)
from gateway.config import GatewayConfig
from gateway.services.board_manager import BoardManager
from gateway.services.cleanup import (
    BaseCleanupAdapter,
    CleanupDispatcher,
    CleanupRequest,
    CleanupResult,
    CleanupStatus,
    CleanupVerification,
)
from gateway.services.job_manager import GatewayJobManager
from gateway.services.remote_client import GatewayRemoteClient
from server.app import NexusServer
from server.db import CentralStore, ServerStoreError


class _MockVerifiedCleanupAdapter(BaseCleanupAdapter):
    strategy = get_baseline_for_board("lattice_ice40up5k_mdp", "mdp_u3_rgb_led").cleanup_strategy
    adapter_name = "mock_verified_cram"

    def __init__(self, *, verified: object = True, status: CleanupStatus = CleanupStatus.CLEANED) -> None:
        self.verified = verified
        self.status = status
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
        return CleanupResult(
            job_id=request.job_id,
            board_id=request.board_id,
            baseline_id=spec.baseline_id,
            cleanup_strategy=spec.cleanup_strategy.value,
            status=self.status,
            dirty_flag_cleared=(self.status == CleanupStatus.CLEANED and self.verified is True),
            quarantine_required=(self.status != CleanupStatus.CLEANED or self.verified is not True),
            adapter=self.adapter_name,
            verification=CleanupVerification(
                verified=self.verified,  # type: ignore[arg-type]
                method="mock_verify",
                checks={"exit_zero": True},
            ),
            board_identity={
                "ftdi_serial": str(resolved_device.get("ftdi_serial") or "") or None,
                "usb_path": str(resolved_device.get("usb_path") or "") or None,
                "busdev_num": str(resolved_device.get("busdev_num") or "") or None,
            },
        )


def _drain_outbox(q: "queue.Queue[Dict[str, object]]") -> List[Dict[str, object]]:
    out: List[Dict[str, object]] = []
    while True:
        try:
            out.append(q.get_nowait())
        except queue.Empty:
            break
    return out


class TestM24P21JobOrchestration(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.store = CentralStore(self.tmp / "central.db", bitstreams_dir=self.tmp / "bs")
        self.server = NexusServer(
            ("127.0.0.1", 0),
            self.store,
            sweep_interval_seconds=60.0,
        )
        self.gw_cfg = GatewayConfig.from_data_dir(self.tmp / "gw_data", gateway_id="gw-1")
        self.gw_cfg.ensure_dirs()
        self.board_mgr = BoardManager(
            config=self.gw_cfg,
            db_path=self.gw_cfg.data_dir / "gateway.db",
            hardware_scanner=lambda: {"usb": {"devices": []}},
            auto_discover_usb=False,
        )
        self.job_mgr = GatewayJobManager(config=self.gw_cfg, db_path=self.gw_cfg.data_dir / "gateway.db")
        self.user = self.store.create_user("dev_p21", "S3cur3!Passw0rd1", role="user")
        self.store.provision_gateway("gw-1", "Gateway 1")
        self.store.provision_gateway("gw-2", "Gateway 2")
        self.store.mark_gateway_online("gw-1", gateway_boot_id="boot-1")
        self.store.mark_gateway_online("gw-2", gateway_boot_id="boot-2")
        self.store.upsert_board_status(
            "gw-1",
            {
                "board_id": "pynq_z2",
                "display_name": "PYNQ-Z2",
                "fpga_part": "xc7z020clg400-1",
                "usb_detected": True,
                "jtag_detected": True,
                "hardware_detected": True,
                "detected_fpga_model": "xc7z020",
                "operational_status": "operational",
                "last_scan_at": datetime.now(timezone.utc).isoformat(),
            },
        )
        self.res = self.store.reserve_board("pynq_z2", self.user, ttl_seconds=600)
        self.outbox: "queue.Queue[Dict[str, object]]" = queue.Queue(maxsize=64)
        with self.server._gw_lock:
            self.server.gateway_outboxes["gw-1"] = self.outbox
            self.server.gateway_boot_ids["gw-1"] = "boot-1"

    def tearDown(self) -> None:
        self.server.server_close()
        self.job_mgr.close()
        self.board_mgr.close()
        self.store.close()
        self._tmp.cleanup()

    def _new_prog_job(self, job_id: str) -> Dict[str, object]:
        return self.store.create_remote_job(
            job_id=job_id,
            user=self.user,
            board_id="pynq_z2",
            filename="design.bit",
            bitstream_path=str(self.tmp / "bs" / f"{job_id}.bit"),
            size_bytes=128,
            sha256="a" * 64,
            fpga_part="xc7z020clg400-1",
        )

    def _new_cleanup_job(self, job_id: str, *, cycle_id: Optional[str] = None) -> Dict[str, object]:
        b = self.store.get_board("pynq_z2")
        cid = cycle_id or str(b["cleanup_cycle_id"])
        return self.store.create_cleanup_job(
            job_id=job_id,
            user_id=str(self.user["user_id"]),
            board_id="pynq_z2",
            reservation_id=str(b["reservation"]["reservation_id"]),
            baseline_id="pynq_z2_idle",
            cleanup_strategy="load_golden_idle_cram",
            cleanup_cycle_id=cid,
        )

    def _make_remote_client(
        self,
        *,
        boot_id: str = "boot-1",
        dispatcher: Optional[CleanupDispatcher] = None,
        registry: Optional[Mapping[str, GoldenBaselineSpec]] = None,
        complete_v2_handshake: bool = False,
    ) -> GatewayRemoteClient:
        client = GatewayRemoteClient(
            server_ws_url="ws://127.0.0.1:1/ws/gateway",
            gateway_id="gw-1",
            gateway_token="tok-dummy",
            board_manager=self.board_mgr,
            job_manager=self.job_mgr,
            config=self.gw_cfg,
            cleanup_dispatcher=dispatcher,
            baseline_registry=registry,
            gateway_boot_id=boot_id,
            heartbeat_interval=60.0,
        )
        if complete_v2_handshake:
            import socket as _sock
            from unittest import mock as _mock
            from gateway.services import remote_client as _rc_mod

            class _HandshakerWS:
                def __init__(self) -> None:
                    self._q: "queue.Queue[Optional[dict]]" = queue.Queue()
                    self.sent: List[dict] = []

                def send_json(self, p: dict) -> None:
                    self.sent.append(p)
                    if p.get("type") == "register":
                        self._q.put({
                            "type": "registered",
                            "ok": True,
                            "protocol_version": 2,
                            "gateway_id": "gw-1",
                            "gateway_boot_id": boot_id,
                            "server_reconciling": False,
                            "board_reconcile_results": {},
                        })

                def recv_json(self, timeout: float = 0.1):
                    try:
                        return self._q.get(timeout=timeout)
                    except queue.Empty as exc:
                        raise _sock.timeout() from exc

                def close(self) -> None:
                    pass

            fake_ws = _HandshakerWS()
            with _mock.patch.object(_rc_mod, "connect_ws", return_value=fake_ws):
                client.start()
                self.assertTrue(client.connected_event.wait(timeout=2.0))
                # Stop background WS loop cleanly? Keep _registered=True/_recovery_mode=False for direct handler calls.
                fake_ws._q.put(None)
                client.stop(timeout=2.0)
            # Reset _stop so callers that exercise the real per-board FIFO workers after
            # the simulated handshake do not see an immediately exiting _exec_loop.
            client._stop.clear()
            with client._state_lock:
                client._registered = True
                client._recovery_mode = False
        return client

    def test_defaults_and_state_machine_tables(self) -> None:
        s = self.store.get_platform_settings()
        self.assertFalse(s["enforce_dirty_state"])
        self.assertEqual(s["dispatch_ack_timeout_seconds"], DEFAULT_DISPATCH_ACK_TIMEOUT_SECONDS)
        self.assertEqual(s["dispatch_ack_timeout_seconds"], 15)
        self.assertEqual(s["mock_cleanup_timeout_seconds"], DEFAULT_MOCK_CLEANUP_TIMEOUT_SECONDS)
        self.assertEqual(s["mock_cleanup_timeout_seconds"], 30)
        for spec in load_baseline_registry().values():
            self.assertFalse(spec.auto_cleanup_supported)
            self.assertEqual(spec.physical_validation_status, PhysicalValidationStatus.PENDING)
        self.assertTrue(is_valid_job_transition("program", "queued", "dispatched"))
        self.assertTrue(is_valid_job_transition("program", "dispatched", "acknowledged"))
        self.assertFalse(is_valid_job_transition("program", "programming", "validating"))
        self.assertFalse(is_valid_job_transition("program", "queued", "programmed"))
        self.assertFalse(is_valid_job_transition("program", "acknowledged", "cleaned"))
        self.assertFalse(is_valid_job_transition("cleanup", "acknowledged", "programmed"))
        self.assertFalse(is_valid_job_transition("cleanup", "verifying_clean", "not_supported"))
        self.assertEqual(PROGRAM_JOB_TRANSITIONS["programmed"], frozenset())
        self.assertEqual(CLEANUP_JOB_TRANSITIONS["cleaned"], frozenset())

    def test_1_normal_dispatch_ack_and_execution_program_and_cleanup(self) -> None:
        j = self._new_prog_job("p-norm-1")
        self.assertEqual(j["status"], "queued")
        self.assertEqual(j["idempotency_key"], "prog:pynq_z2:p-norm-1")

        self.assertTrue(self.server.dispatch_job_if_connected(j))
        msgs = _drain_outbox(self.outbox)
        self.assertEqual(len(msgs), 1)
        self.assertEqual(msgs[0]["type"], "job_assign")
        self.assertEqual(msgs[0]["idempotency_key"], "prog:pynq_z2:p-norm-1")
        self.assertEqual(self.store.get_remote_job("p-norm-1", viewer=self.user)["status"], "dispatched")

        # Gateway durable ACK.
        client = self._make_remote_client()
        client._handle_job_assign(msgs[0])
        gw_msgs = _drain_outbox(client._outbox)
        self.assertEqual(gw_msgs[0]["type"], "job_ack")
        self.assertFalse(gw_msgs[0]["duplicate"])
        ack_res = self.store.acknowledge_job_from_gateway(
            "gw-1",
            "p-norm-1",
            idempotency_key=str(gw_msgs[0]["idempotency_key"]),
            board_id="pynq_z2",
            gateway_boot_id="boot-1",
        )
        self.assertTrue(ack_res["accepted"])
        self.assertTrue(ack_res["transitioned"])
        self.assertEqual(self.store.get_remote_job("p-norm-1", viewer=self.user)["status"], "acknowledged")
        client.stop(timeout=1.0)

        # Forward-only execution through terminal programmed.
        self.assertTrue(self.store.update_job_from_gateway("gw-1", "p-norm-1", status="validating"))
        self.assertTrue(self.store.update_job_from_gateway("gw-1", "p-norm-1", status="programming"))
        self.assertTrue(self.store.update_job_from_gateway("gw-1", "p-norm-1", status="programmed", return_code=0))
        self.assertEqual(self.store.get_remote_job("p-norm-1", viewer=self.user)["status"], "programmed")

        # Mocked cleanup lifecycle: queued -> dispatched -> acknowledged -> cleaning -> verifying_clean -> cleaned.
        cj = self._new_cleanup_job("c-norm-1")
        cid = str(cj["cleanup_cycle_id"])
        self.assertTrue(self.server.dispatch_job_if_connected(cj))
        cmsgs = _drain_outbox(self.outbox)
        self.assertEqual(cmsgs[0]["type"], "cleanup_assign")
        self.assertEqual(cmsgs[0]["cleanup_cycle_id"], cid)

        # Duplicate cleanup job creation for same cycle fails closed.
        with self.assertRaises(ServerStoreError) as ctx_dup:
            self._new_cleanup_job("c-norm-dup", cycle_id=cid)
        self.assertEqual(ctx_dup.exception.code, "duplicate_cleanup_job")

        self.assertTrue(
            self.store.acknowledge_job_from_gateway(
                "gw-1", "c-norm-1", idempotency_key=str(cj["idempotency_key"]),
                board_id="pynq_z2", cleanup_cycle_id=cid, gateway_boot_id="boot-1",
            )["accepted"]
        )
        self.assertTrue(
            self.store.update_job_from_gateway(
                "gw-1", "c-norm-1", status="cleaning",
                idempotency_key=str(cj["idempotency_key"]), board_id="pynq_z2",
                cleanup_cycle_id=cid, expected_job_type="cleanup",
            )
        )
        self.assertTrue(
            self.store.update_job_from_gateway(
                "gw-1", "c-norm-1", status="verifying_clean",
                idempotency_key=str(cj["idempotency_key"]), board_id="pynq_z2",
                cleanup_cycle_id=cid, expected_job_type="cleanup",
            )
        )
        self.assertTrue(
            self.store.update_job_from_gateway(
                "gw-1", "c-norm-1", status="cleaned",
                idempotency_key=str(cj["idempotency_key"]), board_id="pynq_z2",
                cleanup_cycle_id=cid, expected_job_type="cleanup",
                result={"status": "cleaned", "gateway_boot_id": "boot-1", "verification": {"verified": True}, "board_identity": {"usb_path": "pci-0000:00:14.0-usb-0:1.1"}},
            )
        )
        self.assertEqual(self.store.get_remote_job("c-norm-1", viewer=self.user)["status"], "cleaned")

    def test_2_3_duplicate_dispatch_and_duplicate_ack_suppressed(self) -> None:
        j = self._new_prog_job("p-dup-1")
        self.assertTrue(self.server.dispatch_job_if_connected(j))
        self.assertFalse(self.server.dispatch_job_if_connected(j))
        msgs = _drain_outbox(self.outbox)
        self.assertEqual(len(msgs), 1)

        # Gateway suppresses duplicate job_assign using durable SQLite idempotency_key (after valid v2 handshake).
        client = self._make_remote_client(complete_v2_handshake=True)
        client._handle_job_assign(msgs[0])
        client._handle_job_assign(msgs[0])
        gw_msgs = _drain_outbox(client._outbox)
        acks = [m for m in gw_msgs if m["type"] == "job_ack"]
        self.assertEqual(len(acks), 2)
        self.assertFalse(acks[0]["duplicate"])
        self.assertTrue(acks[1]["duplicate"])
        client.stop(timeout=1.0)

        a1 = self.store.acknowledge_job_from_gateway("gw-1", "p-dup-1", idempotency_key=str(j["idempotency_key"]), board_id="pynq_z2")
        a2 = self.store.acknowledge_job_from_gateway("gw-1", "p-dup-1", idempotency_key=str(j["idempotency_key"]), board_id="pynq_z2", duplicate=True)
        self.assertTrue(a1["transitioned"])
        self.assertFalse(a2["transitioned"])
        self.assertEqual(a2["reason"], "duplicate_ack")

    def test_4_ack_arriving_after_15s_timeout_stays_interrupted(self) -> None:
        j = self._new_prog_job("p-tmo-1")
        self.assertTrue(self.server.dispatch_job_if_connected(j))
        future = datetime.now(timezone.utc) + timedelta(seconds=16)
        expired = self.store.expire_unacked_dispatches(now_dt=future)
        self.assertEqual(expired, ["p-tmo-1"])
        row = self.store.get_remote_job("p-tmo-1", viewer=self.user)
        self.assertEqual(row["status"], "interrupted")
        self.assertEqual(row["error_code"], "dispatch_ack_timeout")

        # Late ACK must NOT revive or re-execute the job.
        late = self.store.acknowledge_job_from_gateway(
            "gw-1", "p-tmo-1", idempotency_key=str(j["idempotency_key"]), board_id="pynq_z2"
        )
        self.assertFalse(late["accepted"])
        self.assertEqual(late["reason"], "late_ack_after_terminal")
        self.assertEqual(self.store.get_remote_job("p-tmo-1", viewer=self.user)["status"], "interrupted")

    def test_5_6_gateway_disconnect_before_and_after_ack(self) -> None:
        j_before = self._new_prog_job("p-dc-pre")
        self.assertTrue(self.server.dispatch_job_if_connected(j_before))
        self.store.mark_gateway_offline("gw-1")
        r_pre = self.store.get_remote_job("p-dc-pre", viewer=self.user)
        self.assertEqual(r_pre["status"], "interrupted")
        self.assertEqual(r_pre["error_code"], "gateway_disconnected")

        # Bring gateway back online with fresh board scan and test disconnect AFTER ACK.
        self.store.mark_gateway_online("gw-1", gateway_boot_id="boot-1")
        self.store.upsert_board_status(
            "gw-1",
            {
                "board_id": "pynq_z2",
                "display_name": "PYNQ-Z2",
                "fpga_part": "xc7z020clg400-1",
                "usb_detected": True,
                "jtag_detected": True,
                "hardware_detected": True,
                "detected_fpga_model": "xc7z020",
                "operational_status": "operational",
                "last_scan_at": datetime.now(timezone.utc).isoformat(),
            },
        )
        j_after = self._new_prog_job("p-dc-post")
        self.assertTrue(self.server.dispatch_job_if_connected(j_after))
        self.store.acknowledge_job_from_gateway("gw-1", "p-dc-post", idempotency_key=str(j_after["idempotency_key"]), board_id="pynq_z2")
        self.store.mark_gateway_offline("gw-1")
        r_post = self.store.get_remote_job("p-dc-post", viewer=self.user)
        self.assertEqual(r_post["status"], "interrupted")
        self.assertEqual(r_post["error_code"], "gateway_disconnected")

    def test_7_gateway_restart_with_pending_jobs(self) -> None:
        self.job_mgr.record_remote_ack(
            job_id="gw-rec-1",
            idempotency_key="prog:pynq_z2:gw-rec-1",
            board_id="pynq_z2",
            gateway_boot_id="boot-old",
        )
        self.assertEqual(self.job_mgr.recover_interrupted_jobs(), 1)
        recovered = self.job_mgr.list_recovered_interrupted_jobs()
        self.assertEqual(len(recovered), 1)
        self.assertEqual(recovered[0]["job_id"], "gw-rec-1")

        # Seed matching server job under boot-old; reconnect under boot-new interrupts it.
        j = self._new_prog_job("gw-rec-1")
        self.assertTrue(self.server.dispatch_job_if_connected(j))
        rec = self.store.reconcile_gateway_jobs(
            "gw-1",
            gateway_boot_id="boot-new",
            recovered_jobs=[{"job_id": "gw-rec-1", "job_type": "program", "board_id": "pynq_z2", "idempotency_key": str(j["idempotency_key"])}],
        )
        self.assertIn("gw-rec-1", rec["interrupted"])
        self.assertIn("gw-rec-1", rec["ack_job_ids"])
        self.assertEqual(self.store.get_remote_job("gw-rec-1", viewer=self.user)["status"], "interrupted")
        self.assertEqual(self.store.get_remote_job("gw-rec-1", viewer=self.user)["error_code"], "gateway_restarted")

    def test_8_central_server_restart_with_pending_jobs(self) -> None:
        j_q = self._new_prog_job("p-srv-q")
        j_d = self._new_prog_job("p-srv-d")
        c_q = self._new_cleanup_job("c-srv-q")
        self.assertEqual(j_q["status"], "queued")
        self.assertTrue(self.server.dispatch_job_if_connected(j_d))
        self.assertEqual(c_q["status"], "queued")

        summary = self.store.recover_interrupted_jobs_on_startup()
        self.assertIn("p-srv-q", summary["cancelled_queued"])
        self.assertIn("c-srv-q", summary["failed_queued_cleanup"])
        self.assertIn("p-srv-d", summary["interrupted"])
        self.assertEqual(self.store.get_remote_job("p-srv-d", viewer=self.user)["status"], "interrupted")
        self.assertEqual(self.store.get_remote_job("p-srv-d", viewer=self.user)["error_code"], "server_restarted_uncertain")
        # Safe reconnect queue is now empty — nothing blind-redispatched.
        self.assertEqual(self.store.list_safe_queued_jobs_for_gateway("gw-1"), [])

    def test_9_10_duplicate_completion_and_out_of_order_transitions(self) -> None:
        j = self._new_prog_job("p-order-1")
        self.assertTrue(self.server.dispatch_job_if_connected(j))
        # Out-of-order: skipping acknowledged or regressing programming -> validating must fail.
        self.assertFalse(self.store.update_job_from_gateway("gw-1", "p-order-1", status="programmed"))
        self.assertTrue(self.store.acknowledge_job_from_gateway("gw-1", "p-order-1", idempotency_key=str(j["idempotency_key"]))["accepted"])
        self.assertTrue(self.store.update_job_from_gateway("gw-1", "p-order-1", status="validating"))
        self.assertTrue(self.store.update_job_from_gateway("gw-1", "p-order-1", status="programming"))
        self.assertFalse(self.store.update_job_from_gateway("gw-1", "p-order-1", status="validating"))
        self.assertTrue(self.store.update_job_from_gateway("gw-1", "p-order-1", status="programmed", return_code=0))
        first_fin = self.store.get_remote_job("p-order-1", viewer=self.user)["finished_at"]
        # Duplicate completion received twice is a no-op and does not mutate finished_at.
        self.assertFalse(self.store.update_job_from_gateway("gw-1", "p-order-1", status="programmed", return_code=1))
        self.assertEqual(self.store.get_remote_job("p-order-1", viewer=self.user)["finished_at"], first_fin)
        self.assertEqual(self.store.get_remote_job("p-order-1", viewer=self.user)["return_code"], 0)

    def test_11_12_wrong_gateway_board_and_mismatched_cleanup_cycle(self) -> None:
        cj = self._new_cleanup_job("c-sec-1")
        cid = str(cj["cleanup_cycle_id"])
        self.assertTrue(self.server.dispatch_job_if_connected(cj))

        # Wrong gateway / wrong board / wrong cycle rejected on ACK.
        self.assertFalse(self.store.acknowledge_job_from_gateway("gw-2", "c-sec-1", idempotency_key=str(cj["idempotency_key"]), cleanup_cycle_id=cid)["accepted"])
        self.assertFalse(self.store.acknowledge_job_from_gateway("gw-1", "c-sec-1", idempotency_key=str(cj["idempotency_key"]), board_id="other", cleanup_cycle_id=cid)["accepted"])
        self.assertFalse(self.store.acknowledge_job_from_gateway("gw-1", "c-sec-1", idempotency_key=str(cj["idempotency_key"]), cleanup_cycle_id="wrong-cycle")["accepted"])

        # Valid ACK, then spoofed update with mismatched cycle or wrong board or non-bool verified rejected/downgraded.
        self.assertTrue(self.store.acknowledge_job_from_gateway("gw-1", "c-sec-1", idempotency_key=str(cj["idempotency_key"]), board_id="pynq_z2", cleanup_cycle_id=cid)["accepted"])
        self.assertFalse(self.store.update_job_from_gateway("gw-1", "c-sec-1", status="cleaning", idempotency_key=str(cj["idempotency_key"]), board_id="pynq_z2", cleanup_cycle_id="wrong", expected_job_type="cleanup"))
        self.assertFalse(self.store.update_job_from_gateway("gw-1", "c-sec-1", status="cleaning", idempotency_key=str(cj["idempotency_key"]), board_id="other", cleanup_cycle_id=cid, expected_job_type="cleanup"))
        self.assertTrue(self.store.update_job_from_gateway("gw-1", "c-sec-1", status="cleaning", idempotency_key=str(cj["idempotency_key"]), board_id="pynq_z2", cleanup_cycle_id=cid, expected_job_type="cleanup"))
        self.assertTrue(self.store.update_job_from_gateway("gw-1", "c-sec-1", status="verifying_clean", idempotency_key=str(cj["idempotency_key"]), board_id="pynq_z2", cleanup_cycle_id=cid, expected_job_type="cleanup"))
        self.assertTrue(
            self.store.update_job_from_gateway(
                "gw-1", "c-sec-1", status="cleaned",
                idempotency_key=str(cj["idempotency_key"]), board_id="pynq_z2",
                cleanup_cycle_id=cid, expected_job_type="cleanup",
                result={"status": "cleaned", "verification": {"verified": "true"}},
            )
        )
        fin = self.store.get_remote_job("c-sec-1", viewer=self.user)
        self.assertEqual(fin["status"], "failed")
        self.assertEqual(fin["error_code"], "cleanup_unverified")

    def test_13_14_reconnect_already_executed_and_uncertain_execution(self) -> None:
        j_done = self._new_prog_job("p-rec-done")
        j_unc = self._new_prog_job("p-rec-unc")
        j_keep = self._new_prog_job("p-rec-keep")
        j_unsent = self._new_prog_job("p-rec-q")
        self.assertTrue(self.server.dispatch_job_if_connected(j_done))
        self.assertTrue(self.server.dispatch_job_if_connected(j_unc))
        self.assertTrue(self.server.dispatch_job_if_connected(j_keep))
        # Walk j_done to acknowledged so unacked terminal replay is legal.
        self.store.acknowledge_job_from_gateway("gw-1", "p-rec-done", idempotency_key=str(j_done["idempotency_key"]))
        self.store.update_job_from_gateway("gw-1", "p-rec-done", status="validating")
        self.store.update_job_from_gateway("gw-1", "p-rec-done", status="programming")

        rec = self.store.reconcile_gateway_jobs(
            "gw-1",
            gateway_boot_id="boot-1",
            active_jobs=[{"job_id": "p-rec-keep", "job_type": "program", "board_id": "pynq_z2", "idempotency_key": str(j_keep["idempotency_key"]), "gateway_boot_id": "boot-1"}],
            unacked_results=[{
                "job_id": "p-rec-done",
                "board_id": "pynq_z2",
                "job_type": "program",
                "idempotency_key": str(j_done["idempotency_key"]),
                "status": "programmed",
                "result": {"status": "programmed", "programming": {"return_code": 0}},
            }],
        )
        self.assertIn("p-rec-done", rec["replayed"])
        self.assertIn("p-rec-done", rec["ack_job_ids"])
        self.assertEqual(self.store.get_remote_job("p-rec-done", viewer=self.user)["status"], "programmed")
        self.assertIn("p-rec-keep", rec["kept_active"])
        self.assertEqual(self.store.get_remote_job("p-rec-keep", viewer=self.user)["status"], "acknowledged")
        self.assertIn("p-rec-unc", rec["interrupted"])
        self.assertEqual(self.store.get_remote_job("p-rec-unc", viewer=self.user)["error_code"], "execution_unknown_after_reconnect")
        # Only provably-unsent p-rec-q is eligible for dispatch.
        safe_ids = [x["job_id"] for x in rec["safe_queued_to_dispatch"]]
        self.assertEqual(safe_ids, ["p-rec-q"])

        # Re-running reconcile is strictly idempotent.
        rec2 = self.store.reconcile_gateway_jobs(
            "gw-1",
            gateway_boot_id="boot-1",
            active_jobs=[{"job_id": "p-rec-keep", "job_type": "program", "board_id": "pynq_z2", "idempotency_key": str(j_keep["idempotency_key"]), "gateway_boot_id": "boot-1"}],
            unacked_results=[{
                "job_id": "p-rec-done",
                "board_id": "pynq_z2",
                "job_type": "program",
                "idempotency_key": str(j_done["idempotency_key"]),
                "status": "programmed",
                "result": {"status": "programmed", "programming": {"return_code": 0}},
            }],
        )
        self.assertEqual(rec2["replayed"], [])
        self.assertIn("p-rec-done", rec2["ack_job_ids"])
        self.assertEqual(rec2["interrupted"], [])

    def test_15_concurrent_dispatch_attempts_send_once(self) -> None:
        j = self._new_prog_job("p-race-1")
        barrier = threading.Barrier(8)
        results: List[bool] = []
        lock = threading.Lock()

        def worker() -> None:
            barrier.wait()
            ok = self.server.dispatch_job_if_connected(j)
            with lock:
                results.append(ok)

        threads = [threading.Thread(target=worker) for _ in range(8)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=5.0)
        self.assertEqual(sum(1 for x in results if x), 1)
        self.assertEqual(len(_drain_outbox(self.outbox)), 1)
        self.assertEqual(self.store.get_remote_job("p-race-1", viewer=self.user)["dispatch_attempt_count"], 1)

    def test_gateway_cleanup_assign_stub_and_dedup(self) -> None:
        # Default production stub dispatcher never executes hardware and returns not_supported.
        client = self._make_remote_client(boot_id="boot-clean", complete_v2_handshake=True)
        msg = {
            "type": "cleanup_assign",
            "job_id": "c-stub-1",
            "board_id": "pynq_z2",
            "idempotency_key": build_idempotency_key(JobType.CLEANUP.value, "pynq_z2", cleanup_cycle_id="cyc-1"),
            "cleanup_cycle_id": "cyc-1",
            "baseline_id": "pynq_z2_idle",
            "cleanup_strategy": "load_golden_idle_cram",
        }
        client._handle_cleanup_assign(msg)
        client._handle_cleanup_assign(msg)  # duplicate suppressed!
        # Wait deterministically for the real per-board FIFO executor thread to finish c-stub-1.
        deadline = datetime.now(timezone.utc) + timedelta(seconds=3)
        while datetime.now(timezone.utc) < deadline:
            if client.job_manager.get_job("c-stub-1")["status"] == "not_supported":
                break
            threading.Event().wait(0.01)
        client.stop(timeout=2.0)
        emitted = _drain_outbox(client._outbox)
        acks = [m for m in emitted if m["type"] == "job_ack"]
        res = [m for m in emitted if m["type"] == "job_result"]
        self.assertEqual(len(acks), 2)
        self.assertFalse(acks[0]["duplicate"])
        self.assertTrue(acks[1]["duplicate"])
        # Duplicate assign may re-emit an unacked terminal result, NEVER re-execute cleanup.
        self.assertIn(len(res), (1, 2))
        self.assertEqual(res[0]["result"]["status"], "not_supported")
        self.assertFalse(res[0]["result"]["dirty_flag_cleared"])
        # Decision 2: pre-mutation auto_cleanup_disabled emits neither 'cleaning' nor 'verifying_clean'.
        updates = [m["status"] for m in emitted if m["type"] == "job_update"]
        self.assertEqual(updates, [])
        # Once result_acked=1, a further duplicate assign emits duplicate ACK and zero extra job_result.
        client.job_manager.mark_result_acked("c-stub-1")
        client._handle_cleanup_assign(msg)
        after_ack = _drain_outbox(client._outbox)
        self.assertEqual([m["type"] for m in after_ack], ["job_ack"])
        self.assertTrue(after_ack[0]["duplicate"])

    def test_legacy_db_migration_preserves_historical_jobs(self) -> None:
        legacy_db = self.tmp / "legacy_central.db"
        conn = sqlite3.connect(legacy_db)
        conn.executescript(
            """
            CREATE TABLE users (user_id TEXT PRIMARY KEY, username TEXT UNIQUE, password_hash TEXT, role TEXT, created_at TEXT);
            CREATE TABLE sessions (token_hash TEXT PRIMARY KEY, user_id TEXT, created_at TEXT, expires_at TEXT, revoked INTEGER DEFAULT 0);
            CREATE TABLE hosts (host_id TEXT PRIMARY KEY, user_id TEXT, hostname TEXT, os_info TEXT, toolchain_info TEXT, created_at TEXT, last_seen_at TEXT);
            CREATE TABLE gateways (gateway_id TEXT PRIMARY KEY, token_hash TEXT, name TEXT, status TEXT, capabilities_json TEXT, last_heartbeat_at TEXT, connected_at TEXT, updated_at TEXT);
            CREATE TABLE boards (board_id TEXT PRIMARY KEY, gateway_id TEXT, display_name TEXT, fpga_part TEXT, usb_detected INTEGER DEFAULT 0, jtag_detected INTEGER DEFAULT 0, hardware_detected INTEGER DEFAULT 0, operational_status TEXT DEFAULT 'offline', programming_state TEXT DEFAULT 'idle', error_json TEXT, last_scan_at TEXT, updated_at TEXT);
            CREATE TABLE reservations (reservation_id TEXT PRIMARY KEY, board_id TEXT, user_id TEXT, status TEXT, created_at TEXT, expires_at TEXT, released_at TEXT);
            CREATE TABLE remote_jobs (job_id TEXT PRIMARY KEY, user_id TEXT, host_id TEXT, gateway_id TEXT, board_id TEXT, reservation_id TEXT, filename TEXT, bitstream_path TEXT, size_bytes INTEGER, sha256 TEXT, fpga_part TEXT, status TEXT, hardware_test_status TEXT DEFAULT 'not_run', return_code INTEGER, error_code TEXT, error_message TEXT, result_json TEXT, created_at TEXT, updated_at TEXT, finished_at TEXT);
            INSERT INTO users VALUES ('u1','alice','h','user','2026-01-01T00:00:00+00:00');
            INSERT INTO gateways VALUES ('gw-1','t','GW','offline',NULL,NULL,NULL,'2026-01-01T00:00:00+00:00');
            INSERT INTO boards VALUES ('pynq_z2','gw-1','PYNQ','xc7z020clg400-1',0,0,0,'offline','idle',NULL,NULL,'2026-01-01T00:00:00+00:00');
            INSERT INTO remote_jobs VALUES ('hist-1','u1',NULL,'gw-1','pynq_z2','r1','old.bit','/x',10,'abc','xc7z020clg400-1','programmed','not_run',0,NULL,NULL,NULL,'2026-01-01T00:00:00+00:00','2026-01-01T00:00:00+00:00','2026-01-01T00:00:00+00:00');
            """
        )
        conn.commit()
        conn.close()

        migrated = CentralStore(legacy_db, bitstreams_dir=self.tmp / "mbs")
        try:
            admin = migrated.create_user("adm_m", "S3cur3!Passw0rd9", role="admin")
            job = migrated.get_remote_job("hist-1", viewer=admin)
            self.assertEqual(job["status"], "programmed")
            self.assertEqual(job["job_type"], "program")
            self.assertEqual(job["idempotency_key"], "prog:pynq_z2:hist-1")
            self.assertEqual(job["dispatch_attempt_count"], 0)
            self.assertFalse(migrated.get_platform_settings()["enforce_dirty_state"])
        finally:
            migrated.close()


if __name__ == "__main__":
    unittest.main()
