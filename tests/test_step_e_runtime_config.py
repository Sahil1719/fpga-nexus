"""Stage E1 tests: --data-dir isolation, SIGTERM graceful shutdown, systemd template lint."""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path

from gateway.agent import run_agent_loop
from gateway.config import GatewayConfig

REPO_ROOT = Path(__file__).resolve().parent.parent


class TestStepERuntimeConfig(unittest.TestCase):
    def test_from_data_dir_isolates_paths(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td) / "state"
            cfg = GatewayConfig.from_data_dir(d, gateway_id="gw-iso")
            self.assertEqual(cfg.data_dir, d)
            self.assertEqual(cfg.jobs_dir, d / "jobs")
            self.assertEqual(cfg.locks_dir, d / "locks")
            self.assertEqual(cfg.logs_dir, d / "logs")
            self.assertEqual(cfg.db_path, d / "gateway.db")
            self.assertEqual(cfg.allowed_bitstream_dirs, (d / "jobs",))
            cfg.ensure_dirs()
            self.assertTrue(cfg.jobs_dir.is_dir())
            self.assertTrue(cfg.locks_dir.is_dir())
            self.assertTrue(cfg.logs_dir.is_dir())

    def test_default_config_backward_compatible(self) -> None:
        env = dict(os.environ)
        env.pop("FPGA_NEXUS_DATA_DIR", None)
        cfg = GatewayConfig()
        self.assertEqual(cfg.db_path, REPO_ROOT / "data" / "gateway.db")
        self.assertIsNone(cfg.boards_config_path)

    def test_sigterm_shuts_down_agent_cleanly(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            tok_file = Path(td) / "gw.token"
            tok_file.write_text("secret-token-value-123456\n", encoding="utf-8")
            os.chmod(tok_file, 0o600)
            data_dir = Path(td) / "gw_data"
            proc = subprocess.Popen(
                [
                    sys.executable, "-m", "gateway.agent", "run-agent",
                    "--server-ws", "wss://127.0.0.1:1/ws/gateway",
                    "--gateway-id", "gw-sigterm",
                    "--token-file", str(tok_file),
                    "--data-dir", str(data_dir),
                ],
                cwd=str(REPO_ROOT),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            time.sleep(0.8)
            self.assertIsNone(proc.poll(), "Agent exited prematurely before SIGTERM")
            proc.send_signal(signal.SIGTERM)
            out, err = proc.communicate(timeout=8)
            self.assertEqual(proc.returncode, 0, f"stdout={out!r} stderr={err!r}")
            self.assertIn("Shutting down gateway agent gracefully", out)
            self.assertNotIn("secret-token-value-123456", out + err)
            self.assertTrue((data_dir / "gateway.db").is_file())

    def test_run_agent_loop_stop_event(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            cfg = GatewayConfig.from_data_dir(Path(td) / "gw")
            ev = threading.Event()
            timer = threading.Timer(0.25, ev.set)
            timer.start()
            try:
                rc = run_agent_loop(
                    cfg=cfg,
                    server_ws_url="wss://127.0.0.1:1/ws/gateway",
                    gateway_id="gw-ev",
                    gateway_token="dummy-tok-12345",
                    stop_event=ev,
                )
            finally:
                timer.cancel()
            self.assertEqual(rc, 0)

    def test_systemd_unit_templates_security_lint(self) -> None:
        gw_unit = (REPO_ROOT / "deploy/systemd/fpga-nexus-gateway.service").read_text()
        srv_unit = (REPO_ROOT / "deploy/systemd/fpga-nexus-server.service").read_text()
        for unit, is_gw in ((gw_unit, True), (srv_unit, False)):
            self.assertIn("User=fpga-nexus", unit)
            self.assertIn("WorkingDirectory=/opt/fpga-nexus", unit)
            self.assertIn("NoNewPrivileges=true", unit)
            self.assertIn("ProtectSystem=strict", unit)
            self.assertIn("ProtectHome=true", unit)
            self.assertIn("Restart=on-failure", unit)
            self.assertIn("TimeoutStopSec=30s", unit)
            self.assertNotIn("--token ", unit)
            if is_gw:
                self.assertIn("SupplementaryGroups=plugdev", unit)
                self.assertIn("LoadCredential=gateway_token:", unit)
                self.assertIn("--strict-security", unit)


if __name__ == "__main__":
    unittest.main()
