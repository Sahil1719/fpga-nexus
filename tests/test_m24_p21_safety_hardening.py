"""M24 P2.1 safety-hardening regression tests covering audit findings HIGH-1..LOW-2."""

from __future__ import annotations

import json
import queue
import threading
import unittest
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Dict, List, Optional

from common.jobs import JobType, build_idempotency_key
from common.ws import connect_ws
from gateway.config import GatewayConfig
from gateway.services.board_manager import BoardManager
from gateway.services.job_manager import GatewayJobManager, JobValidationError
from gateway.services.remote_client import GatewayRemoteClient
from server.app import NexusServer
from server.db import CentralStore


def _drain(q: "queue.Queue[Dict[str, object]]") -> List[Dict[str, object]]:
    items: List[Dict[str, object]] = []
    while True:
        try:
            items.append(q.get_nowait())
        except queue.Empty:
            break
    return items


class TestM24P21SafetyHardening(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self.tmp = Path(self._tmp.name)
        self.store = CentralStore(self.tmp / "central.db", bitstreams_dir=self.tmp / "bs")
        self.server = NexusServer(("127.0.0.1", 0), self.store, sweep_interval_seconds=60.0)
        self.gw_cfg = GatewayConfig.from_data_dir(self.tmp / "gw", gateway_id="gw-1")
        self.gw_cfg.ensure_dirs()
        self.board_mgr = BoardManager(
            config=self.gw_cfg,
            db_path=self.gw_cfg.data_dir / "gateway.db",
            hardware_scanner=lambda: {"usb": {"devices": []}},
            auto_discover_usb=False,
        )
        self.job_mgr = GatewayJobManager(config=self.gw_cfg, db_path=self.gw_cfg.data_dir / "gateway.db")
        self.user = self.store.create_user("hard_p21", "S3cur3!Passw0rd1", role="user")
        _, self.gw1_tok = self.store.provision_gateway("gw-1", "Gateway 1")
        self.store.provision_gateway("gw-legacy", "Legacy Gateway")
        self.store.mark_gateway_online(
            "gw-1",
            capabilities={"features": ["fifo_per_board", "job_ack", "idempotency"]},
            gateway_boot_id="boot-1",
        )
        self.store.mark_gateway_online("gw-legacy", capabilities={"features": ["fifo_per_board"]}, gateway_boot_id="boot-leg")
        for gw_id, bid, part, model in (
            ("gw-1", "pynq_z2", "xc7z020clg400-1", "xc7z020"),
            ("gw-legacy", "lattice_ecp5_versa_01", "LFE5UM5G-45F", "LFE5UM5G-45"),
        ):
            self.store.upsert_board_status(
                gw_id,
                {
                    "board_id": bid,
                    "display_name": bid,
                    "fpga_part": part,
                    "usb_detected": True,
                    "jtag_detected": True,
                    "hardware_detected": True,
                    "detected_fpga_model": model,
                    "operational_status": "operational",
                    "last_scan_at": datetime.now(timezone.utc).isoformat(),
                },
            )
        self.store.reserve_board("pynq_z2", self.user, ttl_seconds=600)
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

    def _new_prog(self, jid: str, *, board_id: str = "pynq_z2", part: str = "xc7z020clg400-1", sha: str = "a" * 64) -> Dict[str, object]:
        return self.store.create_remote_job(
            job_id=jid,
            user=self.user,
            board_id=board_id,
            filename="d.bit",
            bitstream_path=str(self.tmp / "bs" / f"{jid}.bit"),
            size_bytes=128,
            sha256=sha,
            fpga_part=part,
        )

    def _new_cleanup(self, jid: str) -> Dict[str, object]:
        b = self.store.get_board("pynq_z2")
        return self.store.create_cleanup_job(
            job_id=jid,
            user_id=str(self.user["user_id"]),
            board_id="pynq_z2",
            reservation_id=str(b["reservation"]["reservation_id"]),
            baseline_id="pynq_z2_idle",
            cleanup_strategy="load_golden_idle_cram",
            cleanup_cycle_id=str(b["cleanup_cycle_id"]),
        )

    def _client(self, boot_id: str = "boot-1", *, complete_v2_handshake: bool = False) -> GatewayRemoteClient:
        client = GatewayRemoteClient(
            server_ws_url="ws://127.0.0.1:1/ws/gateway",
            gateway_id="gw-1",
            gateway_token="tok-dummy",
            board_manager=self.board_mgr,
            job_manager=self.job_mgr,
            config=self.gw_cfg,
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

                def send_json(self, p: dict) -> None:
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
                fake_ws._q.put(None)
                client.stop(timeout=2.0)
            client._stop.clear()
            with client._state_lock:
                client._registered = True
                client._recovery_mode = False
        return client

    def _start_ws_server(self) -> int:
        t = threading.Thread(target=self.server.serve_forever, daemon=True)
        t.start()
        return self.server.server_address[1]

    def test_1_2_3_conflicting_duplicate_job_identity_rejected(self) -> None:
        client = self._client(complete_v2_handshake=True)
        try:
            # 1. Duplicate program job_id with conflicting board_id
            base_msg = {
                "type": "job_assign",
                "job_id": "dup-p-1",
                "board_id": "pynq_z2",
                "idempotency_key": build_idempotency_key(JobType.PROGRAM.value, "pynq_z2", job_id="dup-p-1"),
                "sha256": "1" * 64,
                "download_path": "/api/v1/gateway/jobs/dup-p-1/bitstream",
            }
            self.job_mgr.record_remote_ack(
                job_id="dup-p-1",
                idempotency_key=str(base_msg["idempotency_key"]),
                board_id="pynq_z2",
                expected_sha256="1" * 64,
            )
            with self.assertRaises(JobValidationError) as c_board:
                self.job_mgr.record_remote_ack(
                    job_id="dup-p-1",
                    idempotency_key=str(base_msg["idempotency_key"]),
                    board_id="lattice_ecp5_versa_01",
                    expected_sha256="1" * 64,
                )
            self.assertEqual(c_board.exception.code, "idempotency_conflict")

            # 2. Duplicate program job_id with conflicting SHA-256 (also via handler: NO accepted=True ACK!)
            bad_sha_msg = dict(base_msg, sha256="2" * 64)
            client._handle_job_assign(bad_sha_msg)
            emitted = _drain(client._outbox)
            self.assertEqual(len(emitted), 1)
            self.assertEqual(emitted[0]["type"], "job_ack")
            self.assertFalse(emitted[0]["accepted"])
            self.assertFalse(emitted[0]["duplicate"])
            self.assertEqual(emitted[0]["error"]["code"], "idempotency_conflict")
            self.assertEqual(self.job_mgr.get_job("dup-p-1")["expected_sha256"], "1" * 64)

            # 3. Duplicate cleanup job with conflicting cleanup_cycle_id and baseline_id
            ckey = build_idempotency_key(JobType.CLEANUP.value, "pynq_z2", cleanup_cycle_id="cyc-a")
            self.job_mgr.record_remote_ack(
                job_id="dup-c-1",
                idempotency_key=ckey,
                board_id="pynq_z2",
                job_type="cleanup",
                cleanup_cycle_id="cyc-a",
                baseline_id="pynq_z2_idle",
            )
            with self.assertRaises(JobValidationError) as c_cyc:
                self.job_mgr.record_remote_ack(
                    job_id="dup-c-1",
                    idempotency_key=ckey,
                    board_id="pynq_z2",
                    job_type="cleanup",
                    cleanup_cycle_id="cyc-b",
                    baseline_id="pynq_z2_idle",
                )
            self.assertEqual(c_cyc.exception.code, "idempotency_conflict")
            with self.assertRaises(JobValidationError) as c_bl:
                self.job_mgr.record_remote_ack(
                    job_id="dup-c-1",
                    idempotency_key=ckey,
                    board_id="pynq_z2",
                    job_type="cleanup",
                    cleanup_cycle_id="cyc-a",
                    baseline_id="other_idle",
                )
            self.assertEqual(c_bl.exception.code, "idempotency_conflict")
        finally:
            client.stop(timeout=1.0)

    def test_4_5_server_crash_after_dispatched_and_queue_full(self) -> None:
        # 5. Full outbox -> interrupted with dispatch_enqueue_failed (run before simulated startup crash).
        full_q: "queue.Queue[Dict[str, object]]" = queue.Queue(maxsize=1)
        full_q.put_nowait({"type": "heartbeat_ack"})
        with self.server._gw_lock:
            self.server.gateway_outboxes["gw-1"] = full_q
        j_full = self._new_prog("srv-full-1")
        self.assertFalse(self.server.dispatch_job_if_connected(j_full))
        row_full = self.store.get_remote_job("srv-full-1", viewer=self.user)
        self.assertEqual(row_full["status"], "interrupted")
        self.assertEqual(row_full["error_code"], "dispatch_enqueue_failed")

        # 4. Simulated crash after mark_job_dispatched() before outbox enqueue -> interrupted on startup recovery.
        with self.server._gw_lock:
            self.server.gateway_outboxes["gw-1"] = self.outbox
        j_crash = self._new_prog("srv-crash-1")
        tx = self.store.mark_job_dispatched("srv-crash-1", "gw-1", gateway_boot_id="boot-1")
        self.assertTrue(tx["transitioned"])
        self.assertEqual(self.outbox.qsize(), 0)
        rec = self.store.recover_interrupted_jobs_on_startup()
        self.assertIn("srv-crash-1", rec["interrupted"])
        self.assertEqual(self.store.get_remote_job("srv-crash-1", viewer=self.user)["error_code"], "server_restarted_uncertain")
        self.assertEqual(self.store.list_safe_queued_jobs_for_gateway("gw-1"), [])

    def test_6_gateway_intake_failure_after_ack_never_sticks_acknowledged(self) -> None:
        client = self._client(complete_v2_handshake=True)

        def boom(_bid: str) -> None:
            raise RuntimeError("intake queue unavailable")

        client._ensure_board_pipeline = boom  # type: ignore[method-assign]
        try:
            msg = {
                "type": "job_assign",
                "job_id": "ack-fail-1",
                "board_id": "pynq_z2",
                "idempotency_key": build_idempotency_key(JobType.PROGRAM.value, "pynq_z2", job_id="ack-fail-1"),
                "sha256": "3" * 64,
                "download_path": "/api/v1/gateway/jobs/ack-fail-1/bitstream",
            }
            client._handle_job_assign(msg)
            stored = self.job_mgr.get_job("ack-fail-1")
            self.assertEqual(stored["status"], "interrupted")
            self.assertEqual(stored["error_code"], "intake_enqueue_failed")
            emitted = _drain(client._outbox)
            self.assertEqual([m["type"] for m in emitted], ["job_ack", "job_result"])
            self.assertEqual(emitted[1]["result"]["status"], "interrupted")
            unacked = self.job_mgr.list_unacked_results()
            self.assertIn("ack-fail-1", [u["job_id"] for u in unacked])
        finally:
            client.stop(timeout=1.0)

    def test_7_8_concurrent_ack_vs_timeout_and_boundary(self) -> None:
        # 8a. ACK immediately before timeout (14s elapsed) succeeds.
        j_pre = self._new_prog("race-pre")
        self.assertTrue(self.server.dispatch_job_if_connected(j_pre))
        self.assertEqual(self.store.expire_unacked_dispatches(now_dt=datetime.now(timezone.utc) + timedelta(seconds=14)), [])
        pre_ack = self.store.acknowledge_job_from_gateway("gw-1", "race-pre", idempotency_key=str(j_pre["idempotency_key"]), board_id="pynq_z2")
        self.assertTrue(pre_ack["transitioned"])
        self.assertEqual(self.store.get_remote_job("race-pre", viewer=self.user)["status"], "acknowledged")

        # 8b. ACK immediately after timeout (15s+ elapsed) stays interrupted.
        j_post = self._new_prog("race-post")
        self.assertTrue(self.server.dispatch_job_if_connected(j_post))
        self.assertEqual(self.store.expire_unacked_dispatches(now_dt=datetime.now(timezone.utc) + timedelta(seconds=16)), ["race-post"])
        post_ack = self.store.acknowledge_job_from_gateway("gw-1", "race-post", idempotency_key=str(j_post["idempotency_key"]), board_id="pynq_z2")
        self.assertFalse(post_ack["accepted"])
        self.assertEqual(self.store.get_remote_job("race-post", viewer=self.user)["status"], "interrupted")

        # 7. Concurrent ACK and 15s timeout race using synchronization barrier -> strictly one outcome!
        j_race = self._new_prog("race-bar")
        self.assertTrue(self.server.dispatch_job_if_connected(j_race))
        barrier = threading.Barrier(2)
        outcomes: Dict[str, object] = {}
        past_dt = datetime.now(timezone.utc) + timedelta(seconds=20)

        def run_ack() -> None:
            barrier.wait()
            outcomes["ack"] = self.store.acknowledge_job_from_gateway(
                "gw-1", "race-bar", idempotency_key=str(j_race["idempotency_key"]), board_id="pynq_z2"
            )

        def run_timeout() -> None:
            barrier.wait()
            outcomes["timeout"] = self.store.expire_unacked_dispatches(now_dt=past_dt)

        t1 = threading.Thread(target=run_ack)
        t2 = threading.Thread(target=run_timeout)
        t1.start()
        t2.start()
        t1.join(timeout=5.0)
        t2.join(timeout=5.0)
        ack_won = bool(outcomes["ack"]["transitioned"])  # type: ignore[index]
        tmo_won = outcomes["timeout"] == ["race-bar"]
        self.assertNotEqual(ack_won, tmo_won, f"Expected strictly one winner, got ack={ack_won} tmo={tmo_won}")
        final_st = self.store.get_remote_job("race-bar", viewer=self.user)["status"]
        self.assertEqual(final_st, "acknowledged" if ack_won else "interrupted")

    def test_9_10_ws_duplicate_result_and_mismatched_metadata_no_ack(self) -> None:
        port = self._start_ws_server()
        ws = connect_ws(f"ws://127.0.0.1:{port}/ws/gateway", headers={"Authorization": f"Bearer {self.gw1_tok}"}, timeout=5.0)
        try:
            ws.send_json({
                "type": "register",
                "gateway_id": "gw-1",
                "gateway_boot_id": "boot-ws-1",
                "capabilities": {"features": ["fifo_per_board", "job_ack", "idempotency"]},
                "boards": [],
            })
            self.assertEqual(ws.recv_json(timeout=2.0)["type"], "registered")

            j = self._new_prog("ws-dup-1")
            self.assertTrue(self.server.dispatch_job_if_connected(j))
            assign = ws.recv_json(timeout=2.0)
            self.assertEqual(assign["type"], "job_assign")
            ws.send_json({
                "type": "job_ack",
                "job_id": "ws-dup-1",
                "idempotency_key": j["idempotency_key"],
                "board_id": "pynq_z2",
                "gateway_boot_id": "boot-ws-1",
                "accepted": True,
                "duplicate": False,
            })
            ws.send_json({"type": "job_update", "job_id": "ws-dup-1", "job_type": "program", "idempotency_key": j["idempotency_key"], "board_id": "pynq_z2", "status": "validating"})
            ws.send_json({"type": "job_update", "job_id": "ws-dup-1", "job_type": "program", "idempotency_key": j["idempotency_key"], "board_id": "pynq_z2", "status": "programming"})
            # First terminal result -> applied + job_result_ack
            ws.send_json({
                "type": "job_result",
                "job_id": "ws-dup-1",
                "job_type": "program",
                "idempotency_key": j["idempotency_key"],
                "board_id": "pynq_z2",
                "result": {"job_id": "ws-dup-1", "board_id": "pynq_z2", "status": "programmed", "programming": {"return_code": 0}},
            })
            ack1 = ws.recv_json(timeout=2.0)
            self.assertEqual(ack1, {
                "type": "job_result_ack",
                "job_id": "ws-dup-1",
                "idempotency_key": j["idempotency_key"],
                "status": "programmed",
            })
            fin1 = self.store.get_remote_job("ws-dup-1", viewer=self.user)

            # 10. Mismatched duplicate terminal metadata -> NO job_result_ack!
            ws.send_json({
                "type": "job_result",
                "job_id": "ws-dup-1",
                "job_type": "program",
                "idempotency_key": "prog:pynq_z2:WRONG",
                "board_id": "pynq_z2",
                "result": {"job_id": "ws-dup-1", "board_id": "pynq_z2", "status": "programmed", "programming": {"return_code": 1}},
            })
            # Send heartbeat to flush the loop and prove no job_result_ack preceded heartbeat_ack.
            ws.send_json({"type": "heartbeat"})
            resp_bad = ws.recv_json(timeout=2.0)
            self.assertEqual(resp_bad["type"], "heartbeat_ack")

            # 9. Exact matching duplicate terminal result -> job_result_ack sent, stored finished_at/return_code unchanged!
            ws.send_json({
                "type": "job_result",
                "job_id": "ws-dup-1",
                "job_type": "program",
                "idempotency_key": j["idempotency_key"],
                "board_id": "pynq_z2",
                "result": {"job_id": "ws-dup-1", "board_id": "pynq_z2", "status": "programmed", "programming": {"return_code": 9}},
            })
            ack2 = ws.recv_json(timeout=2.0)
            self.assertEqual(ack2, {
                "type": "job_result_ack",
                "job_id": "ws-dup-1",
                "idempotency_key": j["idempotency_key"],
                "status": "programmed",
            })
            fin2 = self.store.get_remote_job("ws-dup-1", viewer=self.user)
            self.assertEqual(fin2["finished_at"], fin1["finished_at"])
            self.assertEqual(fin2["return_code"], 0)
        finally:
            ws.close()

    def test_11_12_reconciliation_boot_mismatch_and_metadata_mismatches(self) -> None:
        # 11. Active job present on reconnect with mismatched gateway_boot_id -> interrupted!
        j_boot = self._new_prog("rec-boot-1")
        self.assertTrue(self.server.dispatch_job_if_connected(j_boot))
        r_boot = self.store.reconcile_gateway_jobs(
            "gw-1",
            gateway_boot_id="boot-DIFFERENT",
            active_jobs=[{
                "job_id": "rec-boot-1",
                "job_type": "program",
                "board_id": "pynq_z2",
                "idempotency_key": j_boot["idempotency_key"],
                "gateway_boot_id": "boot-DIFFERENT",
            }],
        )
        self.assertIn("rec-boot-1", r_boot["interrupted"])
        self.assertEqual(self.store.get_remote_job("rec-boot-1", viewer=self.user)["error_code"], "execution_unknown_after_reconnect")

        # 12A. unacked_results mismatch on terminal job -> NO ACK, NO mutation, error recorded.
        j_ua = self._new_prog("rec-ua-1")
        self.assertTrue(self.server.dispatch_job_if_connected(j_ua))
        self.store.acknowledge_job_from_gateway("gw-1", "rec-ua-1", idempotency_key=str(j_ua["idempotency_key"]), board_id="pynq_z2")
        self.store.update_job_from_gateway("gw-1", "rec-ua-1", status="validating", idempotency_key=str(j_ua["idempotency_key"]), board_id="pynq_z2", expected_job_type="program")
        self.store.update_job_from_gateway("gw-1", "rec-ua-1", status="programming", idempotency_key=str(j_ua["idempotency_key"]), board_id="pynq_z2", expected_job_type="program")
        self.store.update_job_from_gateway("gw-1", "rec-ua-1", status="programmed", idempotency_key=str(j_ua["idempotency_key"]), board_id="pynq_z2", expected_job_type="program")
        # 12B. recovered_jobs mismatch -> NOT interrupted, NOT ACKed!
        j_rc = self._new_prog("rec-rc-1")
        self.assertTrue(self.server.dispatch_job_if_connected(j_rc))
        # 12C. active_jobs mismatch (cleanup missing/wrong cycle) -> NOT promoted, NOT mutated!
        cj = self._new_cleanup("rec-aj-c1")
        self.assertTrue(self.server.dispatch_job_if_connected(cj))

        res = self.store.reconcile_gateway_jobs(
            "gw-1",
            gateway_boot_id="boot-1",
            unacked_results=[{
                "job_id": "rec-ua-1",
                "job_type": "program",
                "board_id": "WRONG_BOARD",
                "idempotency_key": j_ua["idempotency_key"],
                "status": "programmed",
                "result": {"status": "programmed"},
            }],
            recovered_jobs=[{
                "job_id": "rec-rc-1",
                "job_type": "program",
                "board_id": "pynq_z2",
                "idempotency_key": "prog:pynq_z2:WRONG",
            }],
            active_jobs=[{
                "job_id": "rec-aj-c1",
                "job_type": "cleanup",
                "board_id": "pynq_z2",
                "idempotency_key": cj["idempotency_key"],
                "cleanup_cycle_id": "WRONG_CYCLE",
                "gateway_boot_id": "boot-1",
            }],
        )
        self.assertEqual(res["ack_job_ids"], [])
        self.assertEqual(res["replayed"], [])
        self.assertEqual(res["kept_active"], [])
        self.assertEqual(res["interrupted"], [])
        self.assertEqual({e["path"] for e in res["errors"]}, {"unacked_results", "recovered_jobs", "active_jobs"})
        self.assertEqual(self.store.get_remote_job("rec-rc-1", viewer=self.user)["status"], "dispatched")
        self.assertEqual(self.store.get_remote_job("rec-aj-c1", viewer=self.user)["status"], "dispatched")

    def test_medium4_required_identity_metadata_and_legacy_negotiation(self) -> None:
        # Idempotency-capable gw-1 MUST supply idempotency_key and board_id.
        j1 = self._new_prog("m4-cap-1")
        self.assertTrue(self.server.dispatch_job_if_connected(j1))
        self.store.acknowledge_job_from_gateway("gw-1", "m4-cap-1", idempotency_key=str(j1["idempotency_key"]), board_id="pynq_z2")
        self.assertFalse(self.store.update_job_from_gateway("gw-1", "m4-cap-1", status="validating"))
        self.assertTrue(
            self.store.update_job_from_gateway(
                "gw-1", "m4-cap-1", status="validating",
                idempotency_key=str(j1["idempotency_key"]), board_id="pynq_z2", expected_job_type="program",
            )
        )

        # Cleanup ALWAYS requires idempotency_key, board_id, and cleanup_cycle_id.
        cj = self._new_cleanup("m4-cln-1")
        self.assertTrue(self.server.dispatch_job_if_connected(cj))
        self.store.acknowledge_job_from_gateway(
            "gw-1", "m4-cln-1", idempotency_key=str(cj["idempotency_key"]),
            board_id="pynq_z2", cleanup_cycle_id=str(cj["cleanup_cycle_id"]),
        )
        self.assertFalse(self.store.update_job_from_gateway("gw-1", "m4-cln-1", status="cleaning", cleanup_cycle_id=str(cj["cleanup_cycle_id"])))
        self.assertTrue(
            self.store.update_job_from_gateway(
                "gw-1", "m4-cln-1", status="cleaning",
                idempotency_key=str(cj["idempotency_key"]), board_id="pynq_z2",
                cleanup_cycle_id=str(cj["cleanup_cycle_id"]), expected_job_type="cleanup",
            )
        )

        # Explicit legacy gateway (without 'idempotency' feature) retains program backward compatibility.
        leg_user = self.store.create_user("hard_p21_leg", "S3cur3!Passw0rd2", role="user")
        self.store.reserve_board("lattice_ecp5_versa_01", leg_user, ttl_seconds=600)
        j_leg = self.store.create_remote_job(
            job_id="m4-leg-1",
            user=leg_user,
            board_id="lattice_ecp5_versa_01",
            filename="d.bit",
            bitstream_path=str(self.tmp / "bs" / "m4-leg-1.bit"),
            size_bytes=128,
            sha256="a" * 64,
            fpga_part="LFE5UM5G-45F",
        )
        self.assertTrue(self.store.mark_job_dispatched("m4-leg-1", "gw-legacy")["transitioned"])
        self.store.acknowledge_job_from_gateway("gw-legacy", "m4-leg-1", idempotency_key=str(j_leg["idempotency_key"]), board_id="lattice_ecp5_versa_01")
        self.assertTrue(self.store.update_job_from_gateway("gw-legacy", "m4-leg-1", status="validating"))

    def test_13_cleanup_terminal_result_immutability(self) -> None:
        self.job_mgr.record_remote_ack(
            job_id="cln-imm-1",
            idempotency_key="cleanup:pynq_z2:cyc-imm",
            board_id="pynq_z2",
            job_type="cleanup",
            cleanup_cycle_id="cyc-imm",
            baseline_id="pynq_z2_idle",
        )
        self.job_mgr.update_cleanup_job_status("cln-imm-1", "cleaning")
        self.job_mgr.update_cleanup_job_status("cln-imm-1", "verifying_clean")
        first = self.job_mgr.record_cleanup_result(
            "cln-imm-1",
            {"status": "cleaned", "finished_at": "2026-12-31T09:00:00+00:00", "verification": {"verified": True}},
        )
        self.assertEqual(first["status"], "cleaned")
        second = self.job_mgr.record_cleanup_result(
            "cln-imm-1",
            {"status": "failed", "finished_at": "2026-12-31T09:05:00+00:00", "error": {"code": "spoof", "message": "overwrite"}},
        )
        self.assertEqual(second["status"], "cleaned")
        self.assertEqual(second["finished_at"], "2026-12-31T09:00:00+00:00")
        self.assertTrue(second["result"]["verification"]["verified"])

    def test_14_gateway_disconnect_during_dispatch_outbox_swap(self) -> None:
        # Simulate outbox removed/swapped while mark_job_dispatched executes -> interrupted safely!
        j = self._new_prog("dc-swap-1")
        orig_mark = self.store.mark_job_dispatched

        def disconnecting_mark(job_id: str, gw_id: str, *, gateway_boot_id: Optional[str] = None):
            tx = orig_mark(job_id, gw_id, gateway_boot_id=gateway_boot_id)
            self.server.gateway_outboxes.pop(gw_id, None)
            return tx

        self.store.mark_job_dispatched = disconnecting_mark  # type: ignore[method-assign]
        try:
            self.assertFalse(self.server.dispatch_job_if_connected(j))
        finally:
            self.store.mark_job_dispatched = orig_mark  # type: ignore[method-assign]

        row = self.store.get_remote_job("dc-swap-1", viewer=self.user)
        self.assertEqual(row["status"], "interrupted")
        self.assertEqual(row["error_code"], "gateway_disconnected")
        self.assertEqual(self.outbox.qsize(), 0)


if __name__ == "__main__":
    unittest.main()
