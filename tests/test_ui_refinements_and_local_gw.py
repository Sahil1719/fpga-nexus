"""Regression tests for cache-busted static assets, last-submission UI wiring, and --with-local-gateway."""

from __future__ import annotations

import re
import signal
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.request
from pathlib import Path

from common.security import generate_self_signed_tls_cert, write_secret_file
from server.app import NexusServer
from server.db import CentralStore
from server.main import _build_gateway_cmd, main as server_main

REPO_ROOT = Path(__file__).resolve().parent.parent


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


class TestCacheBustingAndLastSubmissionUI(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.cert = self.root / "server.crt"
        self.key = self.root / "server.key"
        generate_self_signed_tls_cert(self.cert, self.key, hostname="127.0.0.1")
        self.store = CentralStore(self.root / "central.db", self.root / "bits")
        self.server = NexusServer(("127.0.0.1", 0), self.store, tls_cert=self.cert, tls_key=self.key)
        self.port = self.server.server_address[1]
        self.base = f"https://127.0.0.1:{self.port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)
        self.store.close()
        self.tmp.cleanup()

    def test_versioned_static_assets_consistent_and_cache_headers_preserved(self) -> None:
        html = (REPO_ROOT / "web" / "index.html").read_text(encoding="utf-8")
        asset_urls = re.findall(r'(?:href|src)="(/static/[^"]+)"', html)
        self.assertGreaterEqual(len(asset_urls), 4)
        versions = set()
        for url in asset_urls:
            m = re.search(r"\?v=([A-Za-z0-9._-]+)$", url)
            self.assertIsNotNone(m, f"Missing version query param on {url}")
            versions.add(m.group(1))
        self.assertEqual(len(versions), 1, f"Inconsistent asset versions: {versions}")

        ctx = ssl.create_default_context(cafile=str(self.cert))
        with urllib.request.urlopen(f"{self.base}/", context=ctx, timeout=5) as resp:
            self.assertEqual(resp.status, 200)
            self.assertEqual(resp.headers.get("Cache-Control"), "no-cache")
            self.assertIn("default-src 'self'", resp.headers.get("Content-Security-Policy", ""))

        for url in asset_urls:
            with urllib.request.urlopen(f"{self.base}{url}", context=ctx, timeout=5) as resp:
                self.assertEqual(resp.status, 200, url)
                self.assertEqual(resp.headers.get("Cache-Control"), "public, max-age=300", url)
                self.assertIn("default-src 'self'", resp.headers.get("Content-Security-Policy", ""), url)

    def test_last_submission_panel_wiring_and_per_user_isolation(self) -> None:
        html = (REPO_ROOT / "web" / "index.html").read_text(encoding="utf-8")
        app_js = (REPO_ROOT / "web" / "static" / "js" / "app.js").read_text(encoding="utf-8")
        for el_id in (
            "last-submission-card",
            "last-sub-badge",
            "last-sub-id",
            "last-sub-board",
            "last-sub-file",
            "last-sub-time",
            "last-sub-alert",
            "btn-dismiss-failed-attempt",
            "btn-inspect-last-job",
        ):
            self.assertIn(f'id="{el_id}"', html)
        self.assertIn("fpga_nexus_last_job_", app_js)
        self.assertIn("saveLastSubmittedJobId(null)", app_js)
        self.assertIn("state.pollError", app_js)
        self.assertIn("state.failedAttempt", app_js)
        self.assertNotIn("innerHTML", app_js)


class TestWithLocalGatewayCLI(unittest.TestCase):
    def test_build_gateway_cmd_address_mapping(self) -> None:
        tok = Path("/tmp/fake.token")
        gw_dir = Path("/tmp/gw")
        c4 = _build_gateway_cmd(scheme="https", host="0.0.0.0", port=8443, gateway_id="gw1", token_file=tok, gw_data_dir=gw_dir, ca_cert=None, heartbeat_interval=2.0)
        self.assertIn("wss://127.0.0.1:8443/ws/gateway", c4)
        c6 = _build_gateway_cmd(scheme="https", host="::", port=8443, gateway_id="gw1", token_file=tok, gw_data_dir=gw_dir, ca_cert=Path("/tmp/ca.crt"), heartbeat_interval=2.0)
        self.assertIn("wss://[::1]:8443/ws/gateway", c6)
        self.assertIn("--ca-cert", c6)

    def test_missing_token_file_returns_2(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            port = _free_port()
            rc = server_main([
                "--host", "127.0.0.1",
                "--port", str(port),
                "--data-dir", str(root / "server"),
                "--dev-self-signed",
                "--with-local-gateway",
                "--gateway-token-file", str(root / "nonexistent.token"),
            ])
            self.assertEqual(rc, 2)

    def test_local_gateway_starts_connects_and_stops_cleanly_on_sigterm(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            root = Path(td)
            srv_dir = root / "server"
            gw_dir = root / "gw"
            tok_file = root / "gw.token"
            cert = srv_dir / "tls" / "server.crt"
            key = srv_dir / "tls" / "server.key"
            generate_self_signed_tls_cert(cert, key, hostname="127.0.0.1")

            store = CentralStore(srv_dir / "central.db", srv_dir / "bitstreams")
            _, token = store.provision_gateway("gw-test-local", "Local Test GW")
            store.close()
            write_secret_file(tok_file, token + "\n")

            port = _free_port()
            proc = subprocess.Popen(
                [
                    sys.executable, "-m", "server.main",
                    "--host", "127.0.0.1",
                    "--port", str(port),
                    "--data-dir", str(srv_dir),
                    "--tls-cert", str(cert),
                    "--tls-key", str(key),
                    "--with-local-gateway",
                    "--gateway-id", "gw-test-local",
                    "--gateway-token-file", str(tok_file),
                    "--gateway-data-dir", str(gw_dir),
                    "--gateway-heartbeat-interval", "0.5",
                ],
                cwd=str(REPO_ROOT),
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
            )
            try:
                ctx = ssl.create_default_context(cafile=str(cert))
                deadline = time.monotonic() + 8.0
                online = False
                while time.monotonic() < deadline:
                    if proc.poll() is not None:
                        break
                    try:
                        with urllib.request.urlopen(f"https://127.0.0.1:{port}/health", context=ctx, timeout=1.0) as resp:
                            if resp.status == 200:
                                ro = CentralStore(srv_dir / "central.db", srv_dir / "bitstreams")
                                try:
                                    gws = ro.list_gateways()
                                    if gws and gws[0]["status"] == "online":
                                        online = True
                                        break
                                finally:
                                    ro.close()
                    except Exception:
                        pass
                    time.sleep(0.15)
                self.assertTrue(online, f"Co-located gateway never came online; proc.poll()={proc.poll()}")
            finally:
                if proc.poll() is None:
                    proc.send_signal(signal.SIGTERM)
                    proc.wait(timeout=8)
                out, err = proc.communicate(timeout=3)
            self.assertEqual(proc.returncode, 0, f"stdout={out}\nstderr={err}")


if __name__ == "__main__":
    unittest.main()
