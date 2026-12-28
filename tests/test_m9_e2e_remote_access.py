"""Milestone 9 end-to-end test: Host -> HTTPS -> Central Server -> WSS -> Gateway -> Programmer.

Uses the REAL ``projects/pynq_blink/nexus_blink.bit`` (4,045,667 bytes) across real TLS
loopback sockets with mocked ``openFPGALoader`` execution so unit tests remain safe.
"""

from __future__ import annotations

import tempfile
import threading
import unittest
from pathlib import Path

from common.security import generate_self_signed_tls_cert
from gateway.config import GatewayConfig
from gateway.services.board_manager import BoardManager
from gateway.services.job_manager import GatewayJobManager
from gateway.services.programmer import CommandResult, FPGAProgrammer
from gateway.services.remote_client import GatewayRemoteClient
from host.client import NexusHostClient
from server.app import NexusServer
from server.db import CentralStore
from tests.test_m3_programmer import BLINK_BIT, BLINK_EXPECTED_SHA256, ready_scan


class TestMilestone9EndToEnd(unittest.TestCase):
    def test_full_remote_workflow_real_blink_bitstream_tls(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            cert = root / "server.crt"
            key = root / "server.key"
            generate_self_signed_tls_cert(cert, key, hostname="127.0.0.1")

            # 1. Central Server
            store = CentralStore(root / "central.db", root / "server_bits")
            _, gw_token = store.provision_gateway("gw-lab-01", "HP 280 Pro Gateway")
            server = NexusServer(("127.0.0.1", 0), store, tls_cert=cert, tls_key=key)
            port = server.server_address[1]
            srv_thread = threading.Thread(target=server.serve_forever, daemon=True)
            srv_thread.start()

            # 2. Gateway PC (outbound-only WSS + HTTPS)
            gw_cfg = GatewayConfig(
                repo_root=root,
                data_dir=root / "gw",
                jobs_dir=root / "gw" / "jobs",
                locks_dir=root / "gw" / "locks",
                logs_dir=root / "gw" / "logs",
                db_path=root / "gw" / "gateway.db",
                allowed_bitstream_dirs=(root / "gw" / "jobs",),
            )
            gw_cfg.ensure_dirs()
            executed_commands = []

            def fake_loader(cmd, timeout):
                executed_commands.append(list(cmd))
                return CommandResult(
                    0,
                    "empty\nJtag frequency : requested 6.00MHz -> real 6.00MHz\n"
                    "Open file DONE\nParse file DONE\nLoad SRAM: 100.00%\nDone\n",
                    "",
                )

            board_mgr = BoardManager(config=gw_cfg, hardware_scanner=ready_scan)
            prog = FPGAProgrammer(
                config=gw_cfg,
                hardware_scanner=ready_scan,
                command_runner=fake_loader,
                executable_finder=lambda name: f"/usr/bin/{name}",
            )
            job_mgr = GatewayJobManager(config=gw_cfg, programmer=prog)
            remote = GatewayRemoteClient(
                server_ws_url=f"wss://127.0.0.1:{port}/ws/gateway",
                gateway_id="gw-lab-01",
                gateway_token=gw_token,
                board_manager=board_mgr,
                job_manager=job_mgr,
                config=gw_cfg,
                ca_cert=cert,
                heartbeat_interval=5.0,
            )
            remote.start()

            try:
                self.assertTrue(remote.connected_event.wait(timeout=3.0))

                # 3. Host Application (user registers, logs in, registers host, reserves, submits real .bit)
                host = NexusHostClient(f"https://127.0.0.1:{port}", ca_cert=cert)
                host.register_user("sahil", "NexusSecure!2026")
                host.login("sahil", "NexusSecure!2026")
                h_reg = host.register_host(hostname="host-dev-pc", os_info="Linux")
                self.assertEqual(h_reg["host"]["build_location"], "host_pc_only")

                # Wait until gateway publishes pynq_z2 board status
                import time

                deadline = time.monotonic() + 3.0
                while time.monotonic() < deadline:
                    boards = host.list_boards()
                    pynq_list = [b for b in boards if b["board_id"] == "pynq_z2"]
                    if pynq_list and pynq_list[0]["availability"] == "available":
                        break
                    time.sleep(0.05)
                self.assertIn("pynq_z2", {b["board_id"] for b in boards})

                res_board = host.reserve_board("pynq_z2", ttl_seconds=600)
                self.assertEqual(res_board["availability"], "reserved")

                submit = host.submit_bitstream(
                    "pynq_z2",
                    BLINK_BIT,
                    expected_fpga_part="xc7z020clg400-1",
                    host_id=h_reg["host"]["host_id"],
                )
                self.assertTrue(submit["dispatched"])
                job_id = submit["job"]["job_id"]

                # 4. Wait for gateway execution + result callback over WSS
                final_job = host.wait_for_job(job_id, timeout=10.0)
                self.assertEqual(final_job["status"], "programmed")
                self.assertEqual(final_job["hardware_test_status"], "requires_user_confirmation")
                self.assertEqual(final_job["return_code"], 0)
                self.assertEqual(final_job["sha256"], BLINK_EXPECTED_SHA256)
                self.assertEqual(final_job["size_bytes"], 4045667)
                self.assertEqual(len(executed_commands), 1)
                self.assertEqual(executed_commands[0][:3], ["/usr/bin/openFPGALoader", "-b", "pynq_z2"])

                # 5. Release board cleanly after experiment
                rel = host.release_board("pynq_z2")
                self.assertEqual(rel["availability"], "available")
            finally:
                remote.stop()
                job_mgr.close()
                board_mgr.close()
                server.shutdown()
                server.server_close()
                store.close()


if __name__ == "__main__":
    unittest.main()
