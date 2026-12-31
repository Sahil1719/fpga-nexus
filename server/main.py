"""CLI entrypoint to launch and manage the FPGA Nexus Central Server."""

from __future__ import annotations

import argparse
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path
from typing import Optional, Sequence

from common.security import (
    check_private_key_permissions,
    generate_self_signed_tls_cert,
    inspect_cert_expiry,
    is_loopback_host,
    write_secret_file,
)
from server.app import NexusServer
from server.db import CentralStore


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="python3 -m server.main", description="FPGA Nexus Central Server")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8443)
    parser.add_argument("--data-dir", default="data/server")
    parser.add_argument("--tls-cert", default=None)
    parser.add_argument("--tls-key", default=None)
    parser.add_argument("--dev-self-signed", action="store_true", help="Generate a local self-signed TLS cert if missing")
    parser.add_argument("--allow-insecure-http-dev", action="store_true", help="Allow plain HTTP bind on non-loopback host (dev only)")
    parser.add_argument("--provision-gateway", default=None, help="Provision a gateway ID (requires --token-out; never prints token)")
    parser.add_argument("--token-out", default=None, help="Output file path (created 0600, O_EXCL) for provisioned gateway token")
    parser.add_argument("--revoke-gateway", default=None, help="Revoke a gateway ID token immediately")
    parser.add_argument("--create-admin", nargs=2, metavar=("USERNAME", "PASSWORD"), default=None)
    parser.add_argument("--set-user-role", nargs=2, metavar=("USERNAME", "ROLE"), default=None, help="Promote/demote an existing user ('user' or 'admin')")
    parser.add_argument("--bitstream-retention-hours", type=float, default=168.0, help="Terminal bitstream TTL in hours (default: 168; 0 disables)")
    parser.add_argument("--bitstream-max-gib", type=float, default=2.0, help="Terminal bitstream disk quota in GiB (default: 2.0; 0 disables)")
    parser.add_argument("--upload-temp-max-age-seconds", type=float, default=3600.0, help="Orphan .uploading.bit cleanup age in seconds (default: 3600)")
    parser.add_argument("--with-local-gateway", action="store_true", help="Also start and supervise a co-located gateway.agent subprocess (stopped automatically on server shutdown)")
    parser.add_argument("--gateway-id", default="gw-local-01", help="Gateway ID for --with-local-gateway (default: gw-local-01)")
    parser.add_argument("--gateway-token-file", default="data/gateway.token", help="Token file path for --with-local-gateway (default: data/gateway.token)")
    parser.add_argument("--gateway-data-dir", default="data", help="Gateway data dir for --with-local-gateway (default: data)")
    parser.add_argument("--gateway-boards-config", default=None, help="Optional boards.json path forwarded to --with-local-gateway")
    parser.add_argument("--gateway-ca-cert", default=None, help="CA cert for --with-local-gateway (defaults to --tls-cert)")
    parser.add_argument("--gateway-heartbeat-interval", type=float, default=5.0, help="Heartbeat interval seconds for --with-local-gateway (default: 5.0)")
    return parser


def _build_gateway_cmd(
    *,
    scheme: str,
    host: str,
    port: int,
    gateway_id: str,
    token_file: Path,
    gw_data_dir: Path,
    ca_cert: Optional[Path],
    heartbeat_interval: float,
    boards_config: Optional[Path] = None,
) -> list[str]:
    """Build subprocess argv for an opt-in co-located gateway agent."""
    ws_scheme = "wss" if scheme == "https" else "ws"
    connect_host = "127.0.0.1" if host == "0.0.0.0" else ("::1" if host == "::" else host)
    ws_host = f"[{connect_host}]" if ":" in connect_host and not connect_host.startswith("[") else connect_host
    ws_url = f"{ws_scheme}://{ws_host}:{port}/ws/gateway"
    cmd = [
        sys.executable,
        "-m",
        "gateway.agent",
        "run-agent",
        "--server-ws",
        ws_url,
        "--gateway-id",
        gateway_id,
        "--token-file",
        str(token_file),
        "--data-dir",
        str(gw_data_dir),
        "--heartbeat-interval",
        str(heartbeat_interval),
    ]
    if ca_cert is not None:
        cmd.extend(["--ca-cert", str(ca_cert)])
    if boards_config is not None:
        cmd.extend(["--boards-config", str(boards_config)])
    return cmd


def _stop_gateway_proc(proc: Optional[subprocess.Popen]) -> None:
    if proc is None or proc.poll() is not None:
        return
    try:
        proc.terminate()
        proc.wait(timeout=5)
    except subprocess.TimeoutExpired:
        proc.kill()
        try:
            proc.wait(timeout=2)
        except Exception:
            pass
    except Exception:
        pass


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = build_parser().parse_args(argv)
    data_dir = Path(args.data_dir)
    store = CentralStore(data_dir / "central.db", data_dir / "bitstreams")

    if args.revoke_gateway:
        try:
            store.revoke_gateway(args.revoke_gateway)
            print(f"Revoked gateway credentials for '{args.revoke_gateway}'.")
        finally:
            store.close()
        return 0

    if args.provision_gateway:
        if not args.token_out:
            store.close()
            print(
                "Error: --token-out <PATH> is required with --provision-gateway "
                "(raw tokens are never printed to stdout or logs).",
                file=sys.stderr,
            )
            return 2
        tok_path = Path(args.token_out)
        gw, tok = store.provision_gateway(args.provision_gateway, f"Gateway {args.provision_gateway}")
        try:
            write_secret_file(tok_path, tok)
        except OSError as exc:
            store.revoke_gateway(args.provision_gateway)
            store.close()
            print(f"Error: failed to write token file '{tok_path}': {exc}", file=sys.stderr)
            return 1
        print(f"Provisioned gateway '{gw['gateway_id']}'. Token saved securely to '{tok_path}' (mode 0600).")
        if not args.tls_cert and not args.dev_self_signed:
            store.close()
            return 0

    if args.set_user_role:
        try:
            u = store.set_user_role_cli(args.set_user_role[0], args.set_user_role[1])
            print(f"Updated role for '{u['username']}' -> '{u['role']}'.")
        finally:
            store.close()
        return 0

    if args.create_admin:
        u = store.create_user(args.create_admin[0], args.create_admin[1], role="admin", status="active")
        print(f"Created admin user {u['username']} ({u['user_id']})")

    cert_path = Path(args.tls_cert) if args.tls_cert else None
    key_path = Path(args.tls_key) if args.tls_key else None
    if args.dev_self_signed and (cert_path is None or key_path is None):
        cert_path = data_dir / "tls" / "server.crt"
        key_path = data_dir / "tls" / "server.key"
        if not cert_path.is_file() or not key_path.is_file():
            generate_self_signed_tls_cert(cert_path, key_path, hostname=args.host)

    if cert_path is None or key_path is None:
        if not is_loopback_host(args.host) and not args.allow_insecure_http_dev:
            store.close()
            print(
                f"Error: refusing plain HTTP bind on non-loopback host '{args.host}'. "
                "Provide --tls-cert and --tls-key (or --allow-insecure-http-dev for testing).",
                file=sys.stderr,
            )
            return 2
    else:
        check_private_key_permissions(key_path)
        exp_info = inspect_cert_expiry(cert_path)
        if exp_info["expired"]:
            print(f"WARNING: TLS certificate '{cert_path}' EXPIRED on {exp_info['not_after']}", file=sys.stderr)
        elif exp_info["expiring_soon"]:
            print(
                f"WARNING: TLS certificate '{cert_path}' expires in {exp_info['days_remaining']} days ({exp_info['not_after']})",
                file=sys.stderr,
            )

    max_quota = int(max(0.0, args.bitstream_max_gib) * (1024 ** 3))
    server = NexusServer(
        (args.host, args.port),
        store,
        tls_cert=cert_path,
        tls_key=key_path,
        bitstream_retention_hours=max(0.0, args.bitstream_retention_hours),
        bitstream_max_bytes_quota=max_quota,
        upload_temp_max_age_seconds=max(0.0, args.upload_temp_max_age_seconds),
        startup_reconciling=True,
    )
    try:
        server.begin_startup_reconciliation()
    except Exception as exc:
        print(f"Error: startup reconciliation failed ({type(exc).__name__}: {exc}); aborting startup.", file=sys.stderr)
        server.server_close()
        store.close()
        return 1

    def _on_signal(_signum, _frame) -> None:
        threading.Thread(target=server.shutdown, daemon=True).start()

    def _on_hup(_signum, _frame) -> None:
        def _do_reload() -> None:
            ok = server.reload_tls()
            if ok:
                print("TLS certificate reloaded successfully (applies to new connections).", flush=True)
            else:
                print("WARNING: TLS certificate reload failed; previous active SSLContext retained.", file=sys.stderr, flush=True)

        threading.Thread(target=_do_reload, name="tls-reload", daemon=True).start()

    if threading.current_thread() is threading.main_thread():
        signal.signal(signal.SIGTERM, _on_signal)
        signal.signal(signal.SIGINT, _on_signal)
        if hasattr(signal, "SIGHUP") and cert_path is not None:
            signal.signal(signal.SIGHUP, _on_hup)

    scheme = "https" if cert_path else "http"
    gw_proc: Optional[subprocess.Popen] = None
    if args.with_local_gateway:
        tok_file = Path(args.gateway_token_file)
        if not tok_file.is_file():
            server.server_close()
            store.close()
            print(
                f"Error: --with-local-gateway requires token file '{tok_file}' "
                "(provision first with --provision-gateway ... --token-out ...).",
                file=sys.stderr,
            )
            return 2
        gw_ca = Path(args.gateway_ca_cert) if args.gateway_ca_cert else cert_path
        gw_cmd = _build_gateway_cmd(
            scheme=scheme,
            host=args.host,
            port=args.port,
            gateway_id=args.gateway_id,
            token_file=tok_file,
            gw_data_dir=Path(args.gateway_data_dir),
            ca_cert=gw_ca,
            heartbeat_interval=args.gateway_heartbeat_interval,
            boards_config=Path(args.gateway_boards_config) if args.gateway_boards_config else None,
        )
        print(f"Starting co-located gateway agent '{args.gateway_id}'...")
        gw_proc = subprocess.Popen(gw_cmd)
        time.sleep(0.15)
        if gw_proc.poll() is not None:
            print(f"WARNING: gateway agent exited early with code {gw_proc.returncode}.", file=sys.stderr)

    print(f"FPGA Nexus Central Server listening on {scheme}://{args.host}:{args.port}")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        _stop_gateway_proc(gw_proc)
        server.server_close()
        store.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
