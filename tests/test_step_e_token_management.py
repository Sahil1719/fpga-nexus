"""Stage E1 tests: token file perms, precedence, redaction, --token-out, revocation."""

from __future__ import annotations

import argparse
import io
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr
from pathlib import Path
from unittest import mock

from common.security import load_secret_file, redact_secret, write_secret_file
from gateway.agent import resolve_gateway_token
from server.db import CentralStore

REPO_ROOT = Path(__file__).resolve().parent.parent


class TestStepETokenManagement(unittest.TestCase):
    def test_load_secret_file_permissions(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            tok = "tok_abcdef1234567890"
            for mode in (0o600, 0o400, 0o640):
                p = d / f"ok_{oct(mode)}.token"
                p.write_text(tok + "\n", encoding="utf-8")
                os.chmod(p, mode)
                self.assertEqual(load_secret_file(p), tok)

            for bad_mode in (0o644, 0o660, 0o666, 0o755):
                p = d / f"bad_{oct(bad_mode)}.token"
                p.write_text(tok + "\n", encoding="utf-8")
                os.chmod(p, bad_mode)
                with self.assertRaises(PermissionError):
                    load_secret_file(p)

            sym = d / "link.token"
            sym.symlink_to(d / "ok_0o600.token")
            with self.assertRaises(PermissionError):
                load_secret_file(sym)

            empty = d / "empty.token"
            empty.write_text("   \n", encoding="utf-8")
            os.chmod(empty, 0o600)
            with self.assertRaises(ValueError):
                load_secret_file(empty)

            nul = d / "nul.token"
            nul.write_bytes(b"abc\x00def")
            os.chmod(nul, 0o600)
            with self.assertRaises(ValueError):
                load_secret_file(nul)

    def test_token_resolution_precedence_and_strict_mode(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            tf = d / "cli.token"
            tf.write_text("from-token-file\n", encoding="utf-8")
            os.chmod(tf, 0o600)

            cred_dir = d / "creds"
            cred_dir.mkdir()
            cf = cred_dir / "gateway_token"
            cf.write_text("from-systemd-cred\n", encoding="utf-8")
            os.chmod(cf, 0o400)

            # 1. --token-file wins over everything
            args = argparse.Namespace(token_file=str(tf), token="from-argv", strict_security=True)
            with mock.patch.dict(os.environ, {"CREDENTIALS_DIRECTORY": str(cred_dir), "FPGA_NEXUS_GATEWAY_TOKEN": "from-env"}):
                self.assertEqual(resolve_gateway_token(args), "from-token-file")

            # 2. CREDENTIALS_DIRECTORY wins over env
            args2 = argparse.Namespace(token_file=None, token=None, strict_security=True)
            with mock.patch.dict(os.environ, {"CREDENTIALS_DIRECTORY": str(cred_dir), "FPGA_NEXUS_GATEWAY_TOKEN": "from-env"}):
                self.assertEqual(resolve_gateway_token(args2), "from-systemd-cred")

            # 3. env wins over deprecated argv
            with mock.patch.dict(os.environ, {"CREDENTIALS_DIRECTORY": "", "FPGA_NEXUS_GATEWAY_TOKEN": "from-env"}):
                self.assertEqual(resolve_gateway_token(args2), "from-env")

            # 4. --token rejected in --strict-security mode
            args3 = argparse.Namespace(token_file=None, token="secret-on-argv", strict_security=True)
            with mock.patch.dict(os.environ, {"CREDENTIALS_DIRECTORY": "", "FPGA_NEXUS_GATEWAY_TOKEN": ""}):
                with self.assertRaises(ValueError):
                    resolve_gateway_token(args3)

            # 5. Deprecated --token warns WITHOUT echoing secret
            args4 = argparse.Namespace(token_file=None, token="super-secret-xyz", strict_security=False)
            buf = io.StringIO()
            with mock.patch.dict(os.environ, {"CREDENTIALS_DIRECTORY": "", "FPGA_NEXUS_GATEWAY_TOKEN": ""}), redirect_stderr(buf):
                got = resolve_gateway_token(args4)
            self.assertEqual(got, "super-secret-xyz")
            self.assertIn("WARNING", buf.getvalue())
            self.assertNotIn("super-secret-xyz", buf.getvalue())

    def test_write_secret_file_exclusive_0600(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "sub" / "gw.token"
            write_secret_file(p, "my-secret-token")
            self.assertEqual(stat.S_IMODE(p.stat().st_mode), 0o600)
            self.assertEqual(p.read_text().strip(), "my-secret-token")
            with self.assertRaises(FileExistsError):
                write_secret_file(p, "overwrite-attempt")

    def test_server_main_provision_never_prints_token_and_revokes(self) -> None:
        with tempfile.TemporaryDirectory() as td:
            d = Path(td)
            tok_out = d / "gw.token"

            # Without --token-out: fails cleanly
            bad = subprocess.run(
                [sys.executable, "-m", "server.main", "--data-dir", str(d / "srv"), "--provision-gateway", "gw-1"],
                cwd=str(REPO_ROOT), capture_output=True, text=True, check=False,
            )
            self.assertEqual(bad.returncode, 2)
            self.assertIn("--token-out", bad.stderr)

            # With --token-out: succeeds, 0600, raw token NEVER in stdout/stderr
            ok = subprocess.run(
                [
                    sys.executable, "-m", "server.main", "--data-dir", str(d / "srv"),
                    "--provision-gateway", "gw-1", "--token-out", str(tok_out),
                ],
                cwd=str(REPO_ROOT), capture_output=True, text=True, check=False,
            )
            self.assertEqual(ok.returncode, 0, ok.stderr)
            self.assertEqual(stat.S_IMODE(tok_out.stat().st_mode), 0o600)
            raw_tok = tok_out.read_text().strip()
            self.assertGreater(len(raw_tok), 20)
            self.assertNotIn(raw_tok, ok.stdout + ok.stderr)

            # Authenticates before revocation
            store = CentralStore(d / "srv" / "central.db", d / "srv" / "bitstreams")
            try:
                gw = store.authenticate_gateway(raw_tok)
                self.assertEqual(gw["gateway_id"], "gw-1")
            finally:
                store.close()

            # Revoke via CLI
            rev = subprocess.run(
                [sys.executable, "-m", "server.main", "--data-dir", str(d / "srv"), "--revoke-gateway", "gw-1"],
                cwd=str(REPO_ROOT), capture_output=True, text=True, check=False,
            )
            self.assertEqual(rev.returncode, 0)
            store2 = CentralStore(d / "srv" / "central.db", d / "srv" / "bitstreams")
            try:
                with self.assertRaises(Exception):
                    store2.authenticate_gateway(raw_tok)
            finally:
                store2.close()

    def test_redact_secret(self) -> None:
        self.assertEqual(
            redact_secret("failed auth Bearer tok_secret999", "tok_secret999"),
            "failed auth Bearer [REDACTED]",
        )


if __name__ == "__main__":
    unittest.main()
