"""Stage E3-B TLS hardening tests (ephemeral temp certs ONLY — never reads prod keys).

Covers:
1. Failed initial SSLContext creation binds no socket (zero ResourceWarning leak).
2. Successful reload_tls() swaps SSLContext atomically for new connections.
3. Failed reload_tls() (corrupt PEM, mismatched key, 0644 key) retains prior SSLContext.
4. Existing long-lived wss:// connection continues uninterrupted across cert reload.
5. Real subprocess SIGHUP reload via server.main.
6. NexusHostClient non-loopback plain HTTP refusal.
7. common/ws.py IPv6 Host header bracket formatting.
"""

from __future__ import annotations

import os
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
import warnings
from pathlib import Path
from unittest import mock

from common.security import generate_self_signed_tls_cert
from common.ws import compute_accept_key, connect_ws, format_host_header
from host.client import NexusHostClient
from server.app import NexusServer
from server.db import CentralStore

REPO_ROOT = Path(__file__).resolve().parent.parent


def _fetch_server_cert_serial(port: int, ca_file: Path) -> str:
    ctx = ssl.create_default_context(cafile=str(ca_file))
    with socket.create_connection(("127.0.0.1", port), timeout=5) as raw:
        with ctx.wrap_socket(raw, server_hostname="127.0.0.1") as ss:
            der = ss.getpeercert(binary_form=True)
    from cryptography import x509
    return str(x509.load_der_x509_certificate(der).serial_number)


class TestStepE3BTLSHardening(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def test_failed_initial_sslcontext_binds_no_socket(self) -> None:
        c1, k1 = self.root / "c1.crt", self.root / "c1.key"
        _, k2 = self.root / "c2.crt", self.root / "c2.key"
        generate_self_signed_tls_cert(c1, k1, hostname="127.0.0.1")
        generate_self_signed_tls_cert(self.root / "c2.crt", k2, hostname="127.0.0.1")
        store = CentralStore(self.root / "init.db", self.root / "bs")
        try:
            with warnings.catch_warnings(record=True) as caught:
                warnings.simplefilter("always", ResourceWarning)
                with self.assertRaises(ssl.SSLError):
                    NexusServer(("127.0.0.1", 0), store, tls_cert=c1, tls_key=k2)
                res_warns = [w for w in caught if issubclass(w.category, ResourceWarning)]
                self.assertEqual(res_warns, [], f"Leaked socket warnings: {res_warns}")
        finally:
            store.close()

    def test_reload_tls_atomic_rollback_and_existing_ws_continuity(self) -> None:
        c_a, k_a = self.root / "a.crt", self.root / "a.key"
        c_b, k_b = self.root / "b.crt", self.root / "b.key"
        generate_self_signed_tls_cert(c_a, k_a, hostname="127.0.0.1")
        generate_self_signed_tls_cert(c_b, k_b, hostname="127.0.0.1")

        # Prepare active cert/key paths that will be swapped atomically
        live_c, live_k = self.root / "live.crt", self.root / "live.key"
        live_c.write_bytes(c_a.read_bytes())
        live_k.write_bytes(k_a.read_bytes())
        os.chmod(live_k, 0o600)

        store = CentralStore(self.root / "rel.db", self.root / "bs")
        _, gw_tok = store.provision_gateway("gw-reload", "Reload GW")
        srv = NexusServer(("127.0.0.1", 0), store, tls_cert=live_c, tls_key=live_k)
        port = srv.server_address[1]
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        ws = None
        try:
            serial_a = _fetch_server_cert_serial(port, c_a)

            # Open long-lived wss:// connection on Cert A
            ctx_a = ssl.create_default_context(cafile=str(c_a))
            ws = connect_ws(
                f"wss://127.0.0.1:{port}/ws/gateway",
                headers={"Authorization": f"Bearer {gw_tok}"},
                ssl_context=ctx_a,
                timeout=5,
            )
            ws.send_json({"type": "heartbeat"})
            self.assertEqual(ws.recv_json(timeout=3)["type"], "heartbeat_ack")

            # 1. Failed reload (corrupt cert) -> False, Cert A stays active
            bad_c = self.root / "bad.crt"
            bad_c.write_text("CORRUPT")
            self.assertFalse(srv.reload_tls(bad_c, k_b))
            self.assertEqual(_fetch_server_cert_serial(port, c_a), serial_a)

            # 2. Failed reload (mismatched key) -> False, Cert A stays active
            self.assertFalse(srv.reload_tls(c_b, k_a))
            self.assertEqual(_fetch_server_cert_serial(port, c_a), serial_a)

            # 3. Failed reload (0644 key perms) -> False, Cert A stays active
            bad_k = self.root / "perm.key"
            bad_k.write_bytes(k_b.read_bytes())
            os.chmod(bad_k, 0o644)
            self.assertFalse(srv.reload_tls(c_b, bad_k))
            self.assertEqual(_fetch_server_cert_serial(port, c_a), serial_a)

            # 4. Successful reload to Cert B -> new connections get Cert B
            live_c.write_bytes(c_b.read_bytes())
            live_k.write_bytes(k_b.read_bytes())
            os.chmod(live_k, 0o600)
            self.assertTrue(srv.reload_tls())
            serial_b = _fetch_server_cert_serial(port, c_b)
            self.assertNotEqual(serial_a, serial_b)

            # 5. Existing wss:// socket opened on Cert A continues uninterrupted!
            ws.send_json({"type": "heartbeat"})
            self.assertEqual(ws.recv_json(timeout=3)["type"], "heartbeat_ack")
        finally:
            if ws is not None:
                ws.close()
            srv.shutdown()
            srv.server_close()
            t.join(timeout=3)
            store.close()

    def test_subprocess_sighup_triggers_reload(self) -> None:
        c_a, k_a = self.root / "ha.crt", self.root / "ha.key"
        c_b, k_b = self.root / "hb.crt", self.root / "hb.key"
        generate_self_signed_tls_cert(c_a, k_a, hostname="127.0.0.1")
        generate_self_signed_tls_cert(c_b, k_b, hostname="127.0.0.1")
        live_c, live_k = self.root / "srv.crt", self.root / "srv.key"
        live_c.write_bytes(c_a.read_bytes())
        live_k.write_bytes(k_a.read_bytes())
        os.chmod(live_k, 0o600)

        # Pick an ephemeral free port
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]

        proc = subprocess.Popen(
            [
                sys.executable, "-m", "server.main",
                "--host", "127.0.0.1", "--port", str(port),
                "--data-dir", str(self.root / "sdata"),
                "--tls-cert", str(live_c), "--tls-key", str(live_k),
            ],
            cwd=str(REPO_ROOT), stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
        )
        try:
            # Wait for listen
            deadline = time.monotonic() + 5.0
            serial_a = None
            while time.monotonic() < deadline:
                try:
                    serial_a = _fetch_server_cert_serial(port, c_a)
                    break
                except OSError:
                    time.sleep(0.1)
            self.assertIsNotNone(serial_a)

            # Atomically replace with Cert B and send SIGHUP
            tmp_c, tmp_k = self.root / "srv.crt.new", self.root / "srv.key.new"
            tmp_c.write_bytes(c_b.read_bytes())
            tmp_k.write_bytes(k_b.read_bytes())
            os.chmod(tmp_k, 0o600)
            os.replace(tmp_c, live_c)
            os.replace(tmp_k, live_k)
            proc.send_signal(signal.SIGHUP)

            deadline2 = time.monotonic() + 5.0
            serial_b = None
            while time.monotonic() < deadline2:
                try:
                    cand = _fetch_server_cert_serial(port, c_b)
                    if cand != serial_a:
                        serial_b = cand
                        break
                except (ssl.SSLError, OSError):
                    time.sleep(0.1)
            self.assertIsNotNone(serial_b, "SIGHUP did not switch server to Cert B")
            proc.send_signal(signal.SIGTERM)
            out, err = proc.communicate(timeout=5)
            self.assertEqual(proc.returncode, 0, err)
            self.assertIn("TLS certificate reloaded successfully", out)
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=3)

    def test_host_client_refuses_non_loopback_plain_http(self) -> None:
        with self.assertRaises(ValueError):
            NexusHostClient("http://10.240.158.21:8443")
        with self.assertRaises(ValueError):
            NexusHostClient("http://fpga-nexus.example.invalid:8443")
        # Allowed cases
        NexusHostClient("http://127.0.0.1:8443")
        NexusHostClient("http://localhost:8443")
        NexusHostClient("http://[::1]:8443")
        NexusHostClient("https://10.240.158.21:8443")
        NexusHostClient("http://10.240.158.21:8443", allow_insecure_http=True)

    def test_ipv6_host_header_formatting_and_upgrade_request(self) -> None:
        self.assertEqual(format_host_header("::1", 8443), "[::1]:8443")
        self.assertEqual(format_host_header("[::1]", 8443), "[::1]:8443")
        self.assertEqual(format_host_header("127.0.0.1", 8443), "127.0.0.1:8443")
        self.assertEqual(format_host_header("server.example.edu", 443), "server.example.edu:443")

        # Verify connect_ws actually transmits Host: [::1]:8443 over the socket
        sent = bytearray()

        class _FakeSock:
            def __init__(self):
                self._resp = b""
            def sendall(self, data: bytes) -> None:
                sent.extend(data)
                import re
                m = re.search(rb"Sec-WebSocket-Key: (.+?)\r\n", data)
                if m:
                    key = m.group(1).decode("ascii")
                    accept = compute_accept_key(key)
                    self._resp = (
                        f"HTTP/1.1 101 Switching Protocols\r\n"
                        f"Upgrade: websocket\r\nConnection: Upgrade\r\n"
                        f"Sec-WebSocket-Accept: {accept}\r\n\r\n"
                    ).encode("ascii")
            def recv(self, n: int) -> bytes:
                out, self._resp = self._resp[:n], self._resp[n:]
                return out
            def close(self) -> None:
                pass

        with mock.patch("common.ws.socket.create_connection", return_value=_FakeSock()):
            conn = connect_ws("ws://[::1]:8443/ws/gateway")
            conn.close()
        self.assertIn(b"Host: [::1]:8443\r\n", bytes(sent))


if __name__ == "__main__":
    unittest.main()
