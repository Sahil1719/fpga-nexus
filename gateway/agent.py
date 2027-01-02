"""FPGA Nexus Gateway Agent CLI entrypoint.

Backward compatible: running ``python3 -m gateway.agent`` with no arguments
performs the standard hardware scan banner + JSON output from Milestones 1-2.
Supports ``--data-dir``, ``--boards-config``, ``--token-file`` (preferred),
systemd ``LoadCredential=gateway_token``, ``FPGA_NEXUS_GATEWAY_TOKEN``,
``list-usb``, and deterministic ``SIGTERM``/``SIGINT`` shutdown.
"""

from __future__ import annotations

import argparse
import getpass
import json
import os
import re
import signal
import sys
import threading
import uuid
from pathlib import Path
from typing import List, Optional, Sequence

from common.bitstream import BitstreamValidationError
from common.boards import UnsupportedBoardError, list_supported_boards
from common.security import load_secret_file, redact_secret
from gateway.config import GatewayConfig
from gateway.hardware.detector import detect_usb, scan_hardware
from gateway.hardware.inventory import list_inventory_dicts
from gateway.services.board_manager import BoardManager, BoardStateError
from gateway.services.job_manager import (
    GatewayJobManager,
    JobManagerError,
    JobNotFoundError,
    JobValidationError,
)
from gateway.services.programmer import FPGAProgrammer, ProgrammingRequest
from gateway.services.remote_client import GatewayRemoteClient


def _print_banner() -> None:
    print("=" * 50)
    print("       FPGA NEXUS GATEWAY AGENT")
    print("=" * 50)


def _build_config(args: argparse.Namespace) -> GatewayConfig:
    return GatewayConfig.from_data_dir(
        getattr(args, "data_dir", None),
        boards_config_path=getattr(args, "boards_config", None),
        gateway_id=getattr(args, "gateway_id", None) or "gw-local-01",
        include_projects_dir=True,
    )


def resolve_gateway_token(args: argparse.Namespace) -> str:
    """Resolve gateway bearer token securely without printing or logging it.

    Precedence:
      1. ``--token-file <PATH>`` (enforces regular file, mode 0600/0400/0640)
      2. systemd credential ``$CREDENTIALS_DIRECTORY/gateway_token``
      3. Environment variable ``FPGA_NEXUS_GATEWAY_TOKEN``
      4. Deprecated ``--token`` (rejected when ``--strict-security`` is set)
      5. Interactive ``getpass`` prompt (only when stdin is a TTY)
    """
    token_file = getattr(args, "token_file", None)
    if token_file:
        return load_secret_file(Path(token_file), label="gateway token")

    creds_dir = os.environ.get("CREDENTIALS_DIRECTORY")
    if creds_dir:
        cred_path = Path(creds_dir) / "gateway_token"
        if cred_path.exists():
            return load_secret_file(cred_path, label="systemd credential gateway_token")

    env_tok = (os.environ.get("FPGA_NEXUS_GATEWAY_TOKEN") or "").strip()
    if env_tok:
        return env_tok

    cli_tok = getattr(args, "token", None)
    if cli_tok:
        if getattr(args, "strict_security", False):
            raise ValueError(
                "--token on argv is forbidden under --strict-security; "
                "use --token-file, systemd LoadCredential, or FPGA_NEXUS_GATEWAY_TOKEN."
            )
        print(
            "WARNING: --token on argv is deprecated and visible via ps; "
            "use --token-file or LoadCredential instead.",
            file=sys.stderr,
        )
        return str(cli_tok).strip()

    if sys.stdin.isatty():
        entered = getpass.getpass("Gateway Bearer token: ").strip()
        if entered:
            return entered

    raise ValueError(
        "No gateway token supplied. Use --token-file <PATH>, systemd LoadCredential, "
        "or FPGA_NEXUS_GATEWAY_TOKEN."
    )


def cmd_scan() -> int:
    _print_banner()
    result = scan_hardware()
    print(json.dumps(result, indent=4))
    print("\nHardware status:", result["hardware_status"])
    return 0


def cmd_list_usb() -> int:
    print(json.dumps(detect_usb(), indent=4))
    return 0


def cmd_boards(args: argparse.Namespace) -> int:
    cfg = _build_config(args)
    if cfg.boards_config_path is not None:
        mgr = BoardManager(config=cfg)
        try:
            print(json.dumps({"boards": list_inventory_dicts(mgr.inventory), "supported_profiles": list_supported_boards()}, indent=4))
        finally:
            mgr.close()
        return 0
    print(json.dumps({"supported_boards": list_supported_boards()}, indent=4))
    return 0


def cmd_validate(args: argparse.Namespace) -> int:
    cfg = _build_config(args)
    programmer = FPGAProgrammer(config=cfg)
    req = ProgrammingRequest(
        board_id=args.board,
        bitstream_path=args.bitstream,
        expected_sha256=args.expected_sha256,
    )
    try:
        res = programmer.validate_only(req)
    except (UnsupportedBoardError, BitstreamValidationError) as exc:
        err = {
            "application": "FPGA Nexus Gateway Agent",
            "valid": False,
            "error": {
                "code": getattr(exc, "code", "unsupported_board"),
                "message": str(exc),
            },
        }
        print(json.dumps(err, indent=4))
        return 1
    print(json.dumps(res, indent=4))
    return 0


def cmd_program(args: argparse.Namespace) -> int:
    cfg = _build_config(args)
    programmer = FPGAProgrammer(config=cfg)
    kwargs = {
        "board_id": args.board,
        "bitstream_path": args.bitstream,
        "expected_sha256": args.expected_sha256,
        "timeout_seconds": args.timeout,
        "requested_by": args.requested_by,
    }
    if args.job_id:
        kwargs["job_id"] = args.job_id
    req = ProgrammingRequest(**kwargs)
    result = programmer.program(req)
    print(json.dumps(result, indent=4))
    return 0 if result["status"] == "programmed" else 1


def cmd_jobs(args: argparse.Namespace) -> int:
    cfg = _build_config(args)
    mgr = GatewayJobManager(config=cfg)
    try:
        if args.jobs_command == "submit":
            job = mgr.submit_job(
                args.board,
                args.bitstream,
                job_id=args.job_id,
                expected_sha256=args.expected_sha256,
                timeout_seconds=args.timeout,
                requested_by=args.requested_by,
            )
            if args.run:
                job = mgr.process_next(args.board) or job
            print(json.dumps(job, indent=4))
            return 0 if job["status"] in ("queued", "programmed") else 1
        if args.jobs_command == "list":
            jobs = mgr.list_jobs(board_id=args.board, status=args.status, limit=args.limit)
            print(json.dumps({"jobs": jobs, "count": len(jobs)}, indent=4))
            return 0
        if args.jobs_command == "status":
            print(json.dumps(mgr.get_job(args.job_id), indent=4))
            return 0
        if args.jobs_command == "logs":
            logs = mgr.get_job_logs(args.job_id)
            print(json.dumps({"job_id": args.job_id, "logs": logs}, indent=4))
            return 0
        if args.jobs_command == "cancel":
            print(json.dumps(mgr.cancel_job(args.job_id), indent=4))
            return 0
        if args.jobs_command == "run-next":
            job = mgr.process_next(args.board)
            print(json.dumps({"job": job}, indent=4))
            return 0 if (job is None or job["status"] == "programmed") else 1
    except (JobValidationError, JobNotFoundError, JobManagerError) as exc:
        print(
            json.dumps(
                {
                    "error": {
                        "code": getattr(exc, "code", "job_error"),
                        "message": str(exc),
                    }
                },
                indent=4,
            )
        )
        return 1
    finally:
        mgr.close()
    return 2


def cmd_board_status(args: argparse.Namespace) -> int:
    cfg = _build_config(args)
    mgr = BoardManager(config=cfg)
    try:
        if args.refresh:
            res = mgr.refresh_hardware(args.board)
        else:
            res = mgr.get_board_status(args.board)
        print(json.dumps(res, indent=4))
        return 0
    except (UnsupportedBoardError, BoardStateError) as exc:
        print(json.dumps({"error": {"code": getattr(exc, "code", "board_error"), "message": str(exc)}}, indent=4))
        return 1
    finally:
        mgr.close()


SAFE_BOOT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$")
CTRL_CHARS_RE = re.compile(r"[\x00-\x1f\x7f]")


def _resolve_process_boot_id(raw_boot_id: Optional[str] = None) -> str:
    """Return one ephemeral, raw-validated boot ID per gateway process (never persisted for reuse)."""
    cand = uuid.uuid4().hex if raw_boot_id is None else raw_boot_id
    if (
        not isinstance(cand, str)
        or not cand
        or cand != cand.strip()
        or CTRL_CHARS_RE.search(cand)
        or not SAFE_BOOT_ID_RE.match(cand)
    ):
        raise ValueError("Invalid gateway_boot_id format")
    return cand


def run_agent_loop(
    *,
    cfg: GatewayConfig,
    server_ws_url: str,
    gateway_id: str,
    gateway_token: str,
    ca_cert: Optional[Path] = None,
    heartbeat_interval: float = 10.0,
    allow_insecure_ws: bool = False,
    stop_event: Optional[threading.Event] = None,
    gateway_boot_id: Optional[str] = None,
) -> int:
    """Run the gateway agent until ``SIGTERM``, ``SIGINT``, or ``stop_event`` fires."""
    cfg.ensure_dirs()
    boot_id = _resolve_process_boot_id(gateway_boot_id)
    stop_ev = stop_event or threading.Event()
    board_mgr = BoardManager(config=cfg)
    job_mgr = GatewayJobManager(
        config=cfg,
        programmer=FPGAProgrammer(
            config=cfg,
            board_inventory=board_mgr.inventory,
            board_resolver=board_mgr.get_instance,
        ),
    )
    try:
        recovered = job_mgr.recover_interrupted_jobs_detailed()
        board_mgr.invalidate_continuity_for_boot(
            boot_id,
            affected_board_ids=recovered["board_ids"],  # type: ignore[arg-type]
        )
    except Exception:
        job_mgr.close()
        board_mgr.close()
        raise
    client = GatewayRemoteClient(
        server_ws_url=server_ws_url,
        gateway_id=gateway_id,
        gateway_token=gateway_token,
        board_manager=board_mgr,
        job_manager=job_mgr,
        config=cfg,
        ca_cert=ca_cert,
        heartbeat_interval=heartbeat_interval,
        allow_insecure_ws=allow_insecure_ws,
        gateway_boot_id=boot_id,
    )

    def _on_signal(_signum, _frame) -> None:
        stop_ev.set()

    prev_term = prev_int = None
    if threading.current_thread() is threading.main_thread():
        prev_term = signal.signal(signal.SIGTERM, _on_signal)
        prev_int = signal.signal(signal.SIGINT, _on_signal)

    print(f"Starting FPGA Nexus Gateway Agent ({gateway_id}) -> {server_ws_url}")
    client.start()
    try:
        while not stop_ev.is_set():
            stop_ev.wait(timeout=0.5)
        print("Shutting down gateway agent gracefully...")
    finally:
        client.stop()
        try:
            board_mgr.mark_clean_shutdown()
        except Exception:
            pass
        job_mgr.close()
        board_mgr.close()
        if prev_term is not None:
            signal.signal(signal.SIGTERM, prev_term)
        if prev_int is not None:
            signal.signal(signal.SIGINT, prev_int)
    return 0


def cmd_run_agent(args: argparse.Namespace) -> int:
    token = ""
    try:
        token = resolve_gateway_token(args)
        cfg = GatewayConfig.from_data_dir(
            args.data_dir,
            boards_config_path=args.boards_config,
            gateway_id=args.gateway_id,
            include_projects_dir=False,
        )
        return run_agent_loop(
            cfg=cfg,
            server_ws_url=args.server_ws,
            gateway_id=args.gateway_id,
            gateway_token=token,
            ca_cert=Path(args.ca_cert) if args.ca_cert else None,
            heartbeat_interval=args.heartbeat_interval,
            allow_insecure_ws=bool(args.allow_insecure_ws_dev),
        )
    except Exception as exc:
        print(f"Error: {redact_secret(str(exc), token)}", file=sys.stderr)
        return 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="python3 -m gateway.agent",
        description="FPGA Nexus Gateway Agent (hardware detection and safe programming)",
    )
    sub = parser.add_subparsers(dest="command")

    sub.add_parser("scan", help="Scan USB and JTAG hardware (default if no command given)")
    sub.add_parser("list-usb", help="List detected FTDI USB devices with stable usb_path & serial")

    p_boards = sub.add_parser("boards", help="List operationally supported board profiles / configured instances")
    p_boards.add_argument("--data-dir", default=None)
    p_boards.add_argument("--boards-config", default=None)

    p_val = sub.add_parser("validate", help="Validate a bitstream against a board profile")
    p_val.add_argument("--board", required=True, help="Approved board ID (e.g. pynq_z2)")
    p_val.add_argument("--bitstream", required=True, help="Path to .bit file in approved dir")
    p_val.add_argument("--expected-sha256", default=None, help="Optional expected SHA-256 hex digest")
    p_val.add_argument("--data-dir", default=None)
    p_val.add_argument("--boards-config", default=None)

    p_prog = sub.add_parser("program", help="Validate and program a board with a bitstream")
    p_prog.add_argument("--board", required=True, help="Approved board ID (e.g. pynq_z2)")
    p_prog.add_argument("--bitstream", required=True, help="Path to .bit file in approved dir")
    p_prog.add_argument("--job-id", default=None, help="Optional explicit job ID")
    p_prog.add_argument("--expected-sha256", default=None, help="Optional expected SHA-256 hex digest")
    p_prog.add_argument("--timeout", type=int, default=None, help="Programming timeout in seconds (1-600)")
    p_prog.add_argument("--requested-by", default="local-cli", help="Requester label for audit logs")
    p_prog.add_argument("--data-dir", default=None)
    p_prog.add_argument("--boards-config", default=None)

    p_jobs = sub.add_parser("jobs", help="Manage persistent local FPGA programming jobs")
    p_jobs.add_argument("--data-dir", default=None)
    p_jobs.add_argument("--boards-config", default=None)
    j_sub = p_jobs.add_subparsers(dest="jobs_command", required=True)

    j_submit = j_sub.add_parser("submit", help="Validate and enqueue a programming job")
    j_submit.add_argument("--board", required=True)
    j_submit.add_argument("--bitstream", required=True)
    j_submit.add_argument("--job-id", default=None)
    j_submit.add_argument("--expected-sha256", default=None)
    j_submit.add_argument("--timeout", type=int, default=None)
    j_submit.add_argument("--requested-by", default="local-cli")
    j_submit.add_argument("--run", action="store_true", help="Execute immediately after queueing")

    j_list = j_sub.add_parser("list", help="List job history")
    j_list.add_argument("--board", default=None)
    j_list.add_argument("--status", default=None)
    j_list.add_argument("--limit", type=int, default=50)

    j_status = j_sub.add_parser("status", help="Show a job record")
    j_status.add_argument("job_id")

    j_logs = j_sub.add_parser("logs", help="Show job lifecycle log events")
    j_logs.add_argument("job_id")

    j_cancel = j_sub.add_parser("cancel", help="Cancel a queued job")
    j_cancel.add_argument("job_id")

    j_next = j_sub.add_parser("run-next", help="Process next queued job for a board")
    j_next.add_argument("--board", required=True)

    p_bs = sub.add_parser("board-status", help="Inspect separated board detection/availability/reservation state")
    p_bs.add_argument("--board", default="pynq_z2")
    p_bs.add_argument("--refresh", action="store_true", help="Probe live USB/JTAG before returning status")
    p_bs.add_argument("--data-dir", default=None)
    p_bs.add_argument("--boards-config", default=None)

    p_run = sub.add_parser("run-agent", help="Connect outbound to the central server over WSS/HTTPS")
    p_run.add_argument("--server-ws", required=True, help="Central server WebSocket URL (e.g. wss://host:8443/ws/gateway)")
    p_run.add_argument("--gateway-id", required=True)
    p_run.add_argument("--token-file", default=None, help="Path to 0600/0400/0640 file containing gateway Bearer token (recommended)")
    p_run.add_argument("--token", default=None, help="DEPRECATED: avoid passing tokens on argv; use --token-file")
    p_run.add_argument("--strict-security", action="store_true", help="Reject deprecated --token argv flag")
    p_run.add_argument("--ca-cert", default=None, help="CA certificate bundle path for TLS verification")
    p_run.add_argument("--data-dir", default=None, help="Runtime state dir (or FPGA_NEXUS_DATA_DIR)")
    p_run.add_argument("--boards-config", default=None, help="Optional boards.json instance mapping file")
    p_run.add_argument("--heartbeat-interval", type=float, default=10.0)
    p_run.add_argument("--allow-insecure-ws-dev", action="store_true", help="Allow ws:// on non-loopback host (dev only)")

    return parser


def main(argv: Optional[Sequence[str]] = None) -> int:
    args_list: List[str] = list(sys.argv[1:] if argv is None else argv)
    if not args_list:
        return cmd_scan()

    parser = build_parser()
    args = parser.parse_args(args_list)

    if args.command in (None, "scan"):
        return cmd_scan()
    if args.command == "list-usb":
        return cmd_list_usb()
    if args.command == "boards":
        return cmd_boards(args)
    if args.command == "validate":
        return cmd_validate(args)
    if args.command == "program":
        return cmd_program(args)
    if args.command == "jobs":
        return cmd_jobs(args)
    if args.command == "board-status":
        return cmd_board_status(args)
    if args.command == "run-agent":
        return cmd_run_agent(args)

    parser.print_help()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
