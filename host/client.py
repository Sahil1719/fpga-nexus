"""Milestone 7: Host-to-Server Python API & CLI client.

Runs on the user's host workstation — where Verilog simulation, Yosys synthesis,
nextpnr place-and-route, and bitstream assembly are executed. Performs local
``.bit`` validation and SHA-256 calculation BEFORE uploading to the central server.
"""

from __future__ import annotations

import argparse
import json
import platform
import socket
import ssl
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Dict, List, Optional
from urllib.parse import urlparse

from common.bitstream import validate_bitstream_for_board
from common.boards import SUPPORTED_BOARDS, get_board_profile
from common.security import is_loopback_host


class HostClientError(RuntimeError):
    """Raised when the central server returns an HTTP error."""

    def __init__(self, status: int, code: str, message: str) -> None:
        super().__init__(f"[{status}] {code}: {message}")
        self.status = status
        self.code = code
        self.message = message


class NexusHostClient:
    """Lightweight HTTPS client for submitting host-built bitstreams to FPGA Nexus."""

    def __init__(
        self,
        server_url: str,
        *,
        ca_cert: Optional[Path] = None,
        token: Optional[str] = None,
        allow_insecure_http: bool = False,
    ) -> None:
        parsed = urlparse(server_url.rstrip("/"))
        if parsed.scheme == "http" and not is_loopback_host(parsed.hostname or "") and not allow_insecure_http:
            raise ValueError(
                f"Refusing insecure http:// connection to non-loopback host '{parsed.hostname}'. "
                "Use https:// with a trusted CA certificate (or pass allow_insecure_http=True for dev)."
            )
        self.server_url = server_url.rstrip("/")
        self.token = token
        self.ssl_context: Optional[ssl.SSLContext] = None
        if self.server_url.startswith("https://") or ca_cert is not None:
            ctx = ssl.create_default_context(cafile=str(ca_cert) if ca_cert else None)
            ctx.minimum_version = ssl.TLSVersion.TLSv1_2
            self.ssl_context = ctx

    def _request_json(
        self,
        method: str,
        path: str,
        *,
        body: Optional[Dict[str, object]] = None,
        auth: bool = True,
    ) -> Dict[str, object]:
        headers = {"Accept": "application/json"}
        data = None
        if body is not None:
            data = json.dumps(body).encode("utf-8")
            headers["Content-Type"] = "application/json"
        if auth and self.token:
            headers["Authorization"] = f"Bearer {self.token}"

        req = urllib.request.Request(
            f"{self.server_url}{path}", data=data, headers=headers, method=method
        )
        try:
            with urllib.request.urlopen(req, context=self.ssl_context, timeout=30) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", errors="replace")
            try:
                err = json.loads(raw).get("error", {})
                raise HostClientError(exc.code, err.get("code", "http_error"), err.get("message", raw)) from None
            except json.JSONDecodeError:
                raise HostClientError(exc.code, "http_error", raw) from None

    def register_user(self, username: str, password: str) -> Dict[str, object]:
        return self._request_json(
            "POST", "/api/v1/auth/register", body={"username": username, "password": password}, auth=False
        )

    def login(self, username: str, password: str, *, ttl_seconds: int = 3600) -> Dict[str, object]:
        res = self._request_json(
            "POST",
            "/api/v1/auth/login",
            body={"username": username, "password": password, "ttl_seconds": ttl_seconds},
            auth=False,
        )
        self.token = str(res["token"])
        return res

    def logout(self) -> Dict[str, object]:
        res = self._request_json("POST", "/api/v1/auth/logout")
        self.token = None
        return res

    def register_host(
        self,
        *,
        hostname: Optional[str] = None,
        os_info: Optional[str] = None,
        toolchain_info: str = "yosys+nextpnr-himbaechel+fpga-as",
    ) -> Dict[str, object]:
        return self._request_json(
            "POST",
            "/api/v1/hosts/register",
            body={
                "hostname": hostname or socket.gethostname(),
                "os_info": os_info or f"{platform.system()} {platform.release()}",
                "toolchain_info": toolchain_info,
            },
        )

    def list_boards(self) -> List[Dict[str, object]]:
        return list(self._request_json("GET", "/api/v1/boards")["boards"])

    def reserve_board(self, board_id: str, *, ttl_seconds: int = 1800) -> Dict[str, object]:
        return self._request_json(
            "POST", f"/api/v1/boards/{board_id}/reserve", body={"ttl_seconds": ttl_seconds}
        )["board"]

    def release_board(self, board_id: str) -> Dict[str, object]:
        return self._request_json("POST", f"/api/v1/boards/{board_id}/release")["board"]

    def submit_bitstream(
        self,
        board_id: str,
        bitstream_path: Path,
        *,
        expected_fpga_part: Optional[str] = None,
        host_id: Optional[str] = None,
    ) -> Dict[str, object]:
        bit_path = Path(bitstream_path).resolve()
        profile = SUPPORTED_BOARDS.get(board_id.strip().lower())
        if profile is None and expected_fpga_part:
            part_l = expected_fpga_part.strip().lower()
            profile = next((p for p in SUPPORTED_BOARDS.values() if p.enabled and p.fpga_part.lower() == part_l), None)
        if profile is not None and not profile.enabled:
            profile = get_board_profile(board_id)
        meta = validate_bitstream_for_board(
            bit_path,
            allowed_dirs=(bit_path.parent,),
            board_profile=profile,
            expected_fpga_part=expected_fpga_part,
        )
        payload = bit_path.read_bytes()
        headers = {
            "Content-Type": "application/octet-stream",
            "Content-Length": str(len(payload)),
            "X-Board-Id": board_id,
            "X-Filename": meta.filename,
            "X-Bitstream-SHA256": meta.sha256,
        }
        if host_id:
            headers["X-Host-Id"] = host_id
        if self.token:
            headers["Authorization"] = f"Bearer {self.token}"

        req = urllib.request.Request(
            f"{self.server_url}/api/v1/jobs",
            data=payload,
            headers=headers,
            method="POST",
        )
        try:
            with urllib.request.urlopen(req, context=self.ssl_context, timeout=60) as resp:
                return json.loads(resp.read().decode("utf-8"))
        except urllib.error.HTTPError as exc:
            raw = exc.read().decode("utf-8", errors="replace")
            try:
                err = json.loads(raw).get("error", {})
                raise HostClientError(exc.code, err.get("code", "http_error"), err.get("message", raw)) from None
            except json.JSONDecodeError:
                raise HostClientError(exc.code, "http_error", raw) from None

    def get_job(self, job_id: str) -> Dict[str, object]:
        return self._request_json("GET", f"/api/v1/jobs/{job_id}")["job"]

    def list_jobs(self) -> List[Dict[str, object]]:
        return list(self._request_json("GET", "/api/v1/jobs")["jobs"])

    def wait_for_job(self, job_id: str, *, timeout: float = 30.0, poll_interval: float = 0.1) -> Dict[str, object]:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            job = self.get_job(job_id)
            if job["status"] in ("programmed", "failed", "cancelled"):
                return job
            time.sleep(poll_interval)
        raise TimeoutError(f"Timed out waiting for job '{job_id}'")


def main() -> int:
    parser = argparse.ArgumentParser(prog="python3 -m host.client", description="FPGA Nexus Host CLI")
    parser.add_argument("--server", required=True, help="Central server HTTPS URL")
    parser.add_argument("--ca-cert", default=None, help="Optional CA certificate path")
    parser.add_argument("--token", default=None, help="Session bearer token")
    parser.add_argument("--allow-insecure-http-dev", action="store_true", help="Allow http:// on non-loopback host (dev only)")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("boards")
    p_res = sub.add_parser("reserve")
    p_res.add_argument("board_id")
    p_res.add_argument("--ttl", type=int, default=1800)
    p_rel = sub.add_parser("release")
    p_rel.add_argument("board_id")
    p_sub = sub.add_parser("submit")
    p_sub.add_argument("--board", required=True)
    p_sub.add_argument("--bitstream", required=True)
    p_sub.add_argument("--wait", action="store_true")
    p_st = sub.add_parser("status")
    p_st.add_argument("job_id")
    args = parser.parse_args()

    client = NexusHostClient(
        args.server,
        ca_cert=Path(args.ca_cert) if args.ca_cert else None,
        token=args.token,
        allow_insecure_http=bool(args.allow_insecure_http_dev),
    )
    if args.cmd == "boards":
        print(json.dumps(client.list_boards(), indent=4))
    elif args.cmd == "reserve":
        print(json.dumps(client.reserve_board(args.board_id, ttl_seconds=args.ttl), indent=4))
    elif args.cmd == "release":
        print(json.dumps(client.release_board(args.board_id), indent=4))
    elif args.cmd == "submit":
        res = client.submit_bitstream(args.board, Path(args.bitstream))
        if args.wait:
            res = client.wait_for_job(str(res["job"]["job_id"]))
        print(json.dumps(res, indent=4))
    elif args.cmd == "status":
        print(json.dumps(client.get_job(args.job_id), indent=4))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
