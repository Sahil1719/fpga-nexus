"""Stage E3-A isolated TLS validation suite (ephemeral temp CAs/certs ONLY).

Never reads, generates, or modifies any production certificate or private key.
Tests fullchain Root->Intermediate->Leaf trust, missing intermediate rejection,
untrusted CA rejection, hostname mismatch, expired/not-yet-valid certs,
corrupt PEM, cert/key mismatch, TLS >=1.2 enforcement, and dev self-signed TLS.
"""

from __future__ import annotations

import ipaddress
import os
import ssl
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path

from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import ExtendedKeyUsageOID, NameOID

from common.security import (
    generate_self_signed_tls_cert,
    inspect_cert_expiry,
)
from common.ws import WebSocketError, connect_ws
from server.app import NexusServer
from server.db import CentralStore

REPO_ROOT = Path(__file__).resolve().parent.parent


def _gen_key():
    return rsa.generate_private_key(public_exponent=65537, key_size=2048)


def _write_key(path: Path, key) -> None:
    path.write_bytes(
        key.private_bytes(
            encoding=serialization.Encoding.PEM,
            format=serialization.PrivateFormat.TraditionalOpenSSL,
            encryption_algorithm=serialization.NoEncryption(),
        )
    )
    os.chmod(path, 0o600)


def _write_cert(path: Path, *certs) -> None:
    path.write_bytes(b"".join(c.public_bytes(serialization.Encoding.PEM) for c in certs))


def _make_ca(cn: str, *, issuer_cert=None, issuer_key=None, valid_days: int = 365):
    key = _gen_key()
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])
    issuer = issuer_cert.subject if issuer_cert else subject
    signer = issuer_key or key
    now = datetime.now(timezone.utc)
    builder = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(minutes=5))
        .not_valid_after(now + timedelta(days=valid_days))
        .add_extension(x509.BasicConstraints(ca=True, path_length=None), critical=True)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
        .add_extension(
            x509.AuthorityKeyIdentifier.from_issuer_public_key((issuer_cert.public_key() if issuer_cert else key.public_key())),
            critical=False,
        )
        .add_extension(
            x509.KeyUsage(
                digital_signature=True, key_cert_sign=True, crl_sign=True,
                content_commitment=False, key_encipherment=False,
                data_encipherment=False, key_agreement=False,
                encipher_only=False, decipher_only=False,
            ),
            critical=True,
        )
    )
    cert = builder.sign(signer, hashes.SHA256())
    return cert, key


def _make_leaf(
    cn: str,
    issuer_cert,
    issuer_key,
    *,
    dns_sans: list[str] | None = None,
    ip_sans: list[str] | None = None,
    not_before_offset_days: float = -0.01,
    not_after_offset_days: float = 365.0,
):
    key = _gen_key()
    subject = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, cn)])
    sans = [x509.DNSName(d) for d in (dns_sans or [])]
    sans.extend(x509.IPAddress(ipaddress.ip_address(i)) for i in (ip_sans or []))
    now = datetime.now(timezone.utc)
    cert = (
        x509.CertificateBuilder()
        .subject_name(subject)
        .issuer_name(issuer_cert.subject)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now + timedelta(days=not_before_offset_days))
        .not_valid_after(now + timedelta(days=not_after_offset_days))
        .add_extension(x509.BasicConstraints(ca=False, path_length=None), critical=True)
        .add_extension(x509.SubjectKeyIdentifier.from_public_key(key.public_key()), critical=False)
        .add_extension(x509.AuthorityKeyIdentifier.from_issuer_public_key(issuer_cert.public_key()), critical=False)
        .add_extension(x509.SubjectAlternativeName(sans), critical=False)
        .add_extension(x509.ExtendedKeyUsage([ExtendedKeyUsageOID.SERVER_AUTH]), critical=False)
        .sign(issuer_key, hashes.SHA256())
    )
    return cert, key


class TestStepE3ATLSValidation(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.root_ca, self.root_key = _make_ca("Temp Root CA")
        self.inter_ca, self.inter_key = _make_ca(
            "Temp Intermediate CA", issuer_cert=self.root_ca, issuer_key=self.root_key
        )
        self.other_ca, _ = _make_ca("Untrusted Other CA")

        self.root_ca_p = self.root / "root_ca.crt"
        self.other_ca_p = self.root / "other_ca.crt"
        _write_cert(self.root_ca_p, self.root_ca)
        _write_cert(self.other_ca_p, self.other_ca)

    def tearDown(self) -> None:
        self.tmp.cleanup()

    def _start_server(self, cert_p: Path, key_p: Path):
        store = CentralStore(self.root / f"c_{cert_p.stem}.db", self.root / f"bs_{cert_p.stem}")
        srv = NexusServer(("127.0.0.1", 0), store, tls_cert=cert_p, tls_key=key_p)
        t = threading.Thread(target=srv.serve_forever, daemon=True)
        t.start()
        return srv, store, t

    def _stop_server(self, srv, store, t) -> None:
        srv.shutdown()
        srv.server_close()
        t.join(timeout=3)
        store.close()

    def test_fullchain_accepted_and_missing_intermediate_rejected(self) -> None:
        leaf, lkey = _make_leaf(
            "fpga-nexus.test", self.inter_ca, self.inter_key,
            dns_sans=["localhost"], ip_sans=["127.0.0.1"],
        )
        fullchain_p = self.root / "fullchain.crt"
        leaf_only_p = self.root / "leaf_only.crt"
        lkey_p = self.root / "leaf.key"
        _write_cert(fullchain_p, leaf, self.inter_ca)
        _write_cert(leaf_only_p, leaf)
        _write_key(lkey_p, lkey)

        ctx_good = ssl.create_default_context(cafile=str(self.root_ca_p))
        ctx_good.minimum_version = ssl.TLSVersion.TLSv1_2

        # 1. Fullchain succeeds for HTTPS & WSS + negotiates TLS >= 1.2
        srv, store, t = self._start_server(fullchain_p, lkey_p)
        try:
            port = srv.server_address[1]
            with urllib.request.urlopen(f"https://127.0.0.1:{port}/health", context=ctx_good, timeout=5) as r:
                self.assertEqual(r.status, 200)
                self.assertIn("max-age=31536000", r.headers.get("Strict-Transport-Security", ""))
            # Inspect negotiated TLS version and test TLS 1.1 rejection
            with ssl.create_default_context(cafile=str(self.root_ca_p)).wrap_socket(
                __import__("socket").create_connection(("127.0.0.1", port), timeout=5),
                server_hostname="127.0.0.1",
            ) as ss:
                self.assertIn(ss.version(), ("TLSv1.2", "TLSv1.3"))
            # Untrusted CA rejected on HTTPS and WSS
            ctx_bad = ssl.create_default_context(cafile=str(self.other_ca_p))
            with self.assertRaises(urllib.error.URLError):
                urllib.request.urlopen(f"https://127.0.0.1:{port}/health", context=ctx_bad, timeout=5)
            with self.assertRaises((ssl.SSLError, WebSocketError)):
                connect_ws(f"wss://127.0.0.1:{port}/ws/gateway", ssl_context=ctx_bad, timeout=5)
            # Valid CA reaches HTTP upgrade (rejected 401 without bearer token, NOT SSL error)
            with self.assertRaises(WebSocketError) as ws_err:
                connect_ws(f"wss://127.0.0.1:{port}/ws/gateway", ssl_context=ctx_good, timeout=5)
            self.assertIn("401", str(ws_err.exception))
            # TLS 1.1 client rejected by server minimum_version=TLSv1_2
            ctx_old = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            ctx_old.check_hostname = False
            ctx_old.verify_mode = ssl.CERT_NONE
            ctx_old.maximum_version = ssl.TLSVersion.TLSv1_1
            with self.assertRaises((ssl.SSLError, OSError)):
                with ctx_old.wrap_socket(
                    __import__("socket").create_connection(("127.0.0.1", port), timeout=5),
                    server_hostname="127.0.0.1",
                ):
                    pass
        finally:
            self._stop_server(srv, store, t)

        # 2. Missing intermediate CA in server chain fails strict client verification
        srv2, store2, t2 = self._start_server(leaf_only_p, lkey_p)
        try:
            with self.assertRaises(urllib.error.URLError):
                urllib.request.urlopen(f"https://127.0.0.1:{srv2.server_address[1]}/health", context=ctx_good, timeout=5)
        finally:
            self._stop_server(srv2, store2, t2)

    def test_hostname_mismatch_rejected_https_and_wss(self) -> None:
        leaf, lkey = _make_leaf(
            "wrong-host.example.test", self.root_ca, self.root_key,
            dns_sans=["wrong-host.example.test"],
        )
        cp, kp = self.root / "mismatch.crt", self.root / "mismatch.key"
        _write_cert(cp, leaf)
        _write_key(kp, lkey)
        ctx = ssl.create_default_context(cafile=str(self.root_ca_p))

        srv, store, t = self._start_server(cp, kp)
        try:
            port = srv.server_address[1]
            with self.assertRaises(urllib.error.URLError):
                urllib.request.urlopen(f"https://127.0.0.1:{port}/health", context=ctx, timeout=5)
            with self.assertRaises((ssl.SSLError, WebSocketError)):
                connect_ws(f"wss://127.0.0.1:{port}/ws/gateway", ssl_context=ctx, timeout=5)
        finally:
            self._stop_server(srv, store, t)

    def test_expired_and_not_yet_valid_certs_rejected(self) -> None:
        exp_leaf, exp_key = _make_leaf(
            "127.0.0.1", self.root_ca, self.root_key,
            ip_sans=["127.0.0.1"], not_before_offset_days=-30, not_after_offset_days=-1,
        )
        ecp, ekp = self.root / "expired.crt", self.root / "expired.key"
        _write_cert(ecp, exp_leaf)
        _write_key(ekp, exp_key)
        info = inspect_cert_expiry(ecp)
        self.assertTrue(info["expired"])
        self.assertLess(info["days_remaining"], 0)

        ctx = ssl.create_default_context(cafile=str(self.root_ca_p))
        srv, store, t = self._start_server(ecp, ekp)
        try:
            with self.assertRaises(urllib.error.URLError):
                urllib.request.urlopen(f"https://127.0.0.1:{srv.server_address[1]}/health", context=ctx, timeout=5)
        finally:
            self._stop_server(srv, store, t)

        fut_leaf, fut_key = _make_leaf(
            "127.0.0.1", self.root_ca, self.root_key,
            ip_sans=["127.0.0.1"], not_before_offset_days=5, not_after_offset_days=60,
        )
        fcp, fkp = self.root / "future.crt", self.root / "future.key"
        _write_cert(fcp, fut_leaf)
        _write_key(fkp, fut_key)
        srv2, store2, t2 = self._start_server(fcp, fkp)
        try:
            with self.assertRaises(urllib.error.URLError):
                urllib.request.urlopen(f"https://127.0.0.1:{srv2.server_address[1]}/health", context=ctx, timeout=5)
        finally:
            self._stop_server(srv2, store2, t2)

    def test_corrupt_pem_and_mismatched_key_rejected(self) -> None:
        bad_pem = self.root / "corrupt.crt"
        bad_pem.write_text("-----BEGIN CERTIFICATE-----\nNOT_VALID\n-----END CERTIFICATE-----\n")
        with self.assertRaises(ValueError):
            inspect_cert_expiry(bad_pem)

        leaf, _ = _make_leaf("127.0.0.1", self.root_ca, self.root_key, ip_sans=["127.0.0.1"])
        wrong_key = _gen_key()
        cp, kp = self.root / "mm.crt", self.root / "mm.key"
        _write_cert(cp, leaf)
        _write_key(kp, wrong_key)
        store = CentralStore(self.root / "mm.db", self.root / "mm_bs")
        try:
            with self.assertRaises(ssl.SSLError):
                NexusServer(("127.0.0.1", 0), store, tls_cert=cp, tls_key=kp)
        finally:
            store.close()

    def test_dev_self_signed_tls_still_operational_and_public_dev_cert_inspected(self) -> None:
        dc, dk = self.root / "dev.crt", self.root / "dev.key"
        generate_self_signed_tls_cert(dc, dk, hostname="127.0.0.1", valid_days=30)
        srv, store, t = self._start_server(dc, dk)
        try:
            ctx = ssl.create_default_context(cafile=str(dc))
            with urllib.request.urlopen(f"https://127.0.0.1:{srv.server_address[1]}/health", context=ctx, timeout=5) as r:
                self.assertEqual(r.status, 200)
        finally:
            self._stop_server(srv, store, t)

        # Public metadata check ONLY (never opens server.key!)
        existing_pub = REPO_ROOT / "data" / "server" / "tls" / "server.crt"
        if existing_pub.is_file():
            meta = inspect_cert_expiry(existing_pub, warn_days=30)
            self.assertIn("not_after", meta)
            self.assertIn("days_remaining", meta)


if __name__ == "__main__":
    unittest.main()
