"""FPGA Nexus Central Server (HTTPS REST + outbound-authenticated WSS gateway hub).

Implemented using Python stdlib ``http.server.ThreadingHTTPServer``, ``ssl``,
and ``common.ws`` (RFC 6455) with zero third-party web framework dependencies.
Synthesis, place-and-route, and bitstream generation are NEVER performed here.
"""

from __future__ import annotations

import base64
import json
import mimetypes
import queue
import re
import shutil
import socket
import ssl
import threading
import time
import uuid
from collections import defaultdict, deque
from datetime import datetime, timezone
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Deque, Dict, Optional, Tuple
from urllib.parse import parse_qs, urlparse

from common.bitstream import (
    DEFAULT_MAX_BITSTREAM_BYTES,
    BitstreamValidationError,
    validate_bitstream_for_board,
)
from common.baselines import list_baselines
from common.boards import SUPPORTED_BOARDS, list_supported_boards
from common.manual_checklists import list_manual_checklists
from common.jobs import (
    ALLOWED_GATEWAY_JOB_STATUSES,
    ALL_TERMINAL_JOB_STATUSES,
    JobType,
    build_idempotency_key,
    is_terminal_job_status,
)
from common.mdp_configs import list_mdp_configs
from common.slot_configs import list_slot_configs
from common.security import check_private_key_permissions
from common.ws import WebSocketConnection, WebSocketError, compute_accept_key
from server.db import CTRL_CHARS_RE, SAFE_BOOT_ID_RE, SAFE_ID_RE, CentralStore, ServerStoreError

SAFE_JOB_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_-]{0,63}$")
SAFE_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
DEFAULT_WEB_DIR = Path(__file__).resolve().parent.parent / "web"
CSP_HEADER = (
    "default-src 'self'; "
    "script-src 'self'; "
    "style-src 'self'; "
    "img-src 'self' data:; "
    "connect-src 'self' ws: wss:; "
    "frame-ancestors 'none'; "
    "base-uri 'self';"
)


class SlidingWindowLimiter:
    """Bounded in-memory sliding-window rate limiter protecting auth and upload endpoints."""

    def __init__(self, max_attempts: int, window_seconds: float, *, max_keys: int = 4096) -> None:
        self.max_attempts = max_attempts
        self.window_seconds = window_seconds
        self.max_keys = max_keys
        self._lock = threading.Lock()
        self._hits: Dict[str, Deque[float]] = defaultdict(deque)

    def _prune_locked(self, now: float) -> None:
        cutoff = now - self.window_seconds
        stale = [k for k, dq in self._hits.items() if not dq or dq[-1] <= cutoff]
        for k in stale:
            self._hits.pop(k, None)
        if len(self._hits) >= self.max_keys:
            # Evict oldest-active keys first so memory stays strictly bounded under flood attacks.
            oldest = sorted(self._hits.items(), key=lambda kv: kv[1][-1] if kv[1] else 0.0)
            for k, _ in oldest[: max(1, len(self._hits) - self.max_keys + 1)]:
                self._hits.pop(k, None)

    def check_and_record(self, key: str) -> Tuple[bool, int]:
        now = time.monotonic()
        cutoff = now - self.window_seconds
        with self._lock:
            if len(self._hits) >= self.max_keys and key not in self._hits:
                self._prune_locked(now)
            q = self._hits[key]
            while q and q[0] <= cutoff:
                q.popleft()
            if len(q) >= self.max_attempts:
                retry_after = max(1, int(q[0] + self.window_seconds - now))
                return False, retry_after
            q.append(now)
            return True, 0

    def reset(self, key: str) -> None:
        with self._lock:
            self._hits.pop(key, None)


def _extract_bearer(header_val: Optional[str]) -> str:
    if not header_val:
        return ""
    parts = header_val.strip().split(None, 1)
    if len(parts) == 2 and parts[0].lower() == "bearer":
        return parts[1].strip()
    return ""


class NexusServer(ThreadingHTTPServer):
    """Stateful threaded HTTP(S) + WebSocket server for FPGA Nexus."""

    allow_reuse_address = True
    daemon_threads = True

    def __init__(
        self,
        server_address: Tuple[str, int],
        store: CentralStore,
        *,
        max_bitstream_bytes: int = DEFAULT_MAX_BITSTREAM_BYTES,
        allow_self_register: bool = True,
        tls_cert: Optional[Path] = None,
        tls_key: Optional[Path] = None,
        sweep_interval_seconds: float = 30.0,
        web_dir: Optional[Path] = None,
        bitstream_retention_hours: float = 168.0,
        bitstream_max_bytes_quota: int = 2 * 1024 ** 3,
        upload_temp_max_age_seconds: float = 3600.0,
        retention_sweep_interval_seconds: float = 600.0,
        startup_reconciling: bool = False,
    ) -> None:
        self.store = store
        self.max_bitstream_bytes = max_bitstream_bytes
        self.allow_self_register = allow_self_register
        self.web_dir = Path(web_dir).resolve() if web_dir is not None else DEFAULT_WEB_DIR.resolve()
        self._tls_cert = Path(tls_cert) if tls_cert is not None else None
        self._tls_key = Path(tls_key) if tls_key is not None else None
        self.tls_enabled = bool(self._tls_cert is not None and self._tls_key is not None)
        self._ssl_lock = threading.Lock()
        self._ssl_ctx: Optional[ssl.SSLContext] = None
        # Validate and build SSLContext BEFORE binding the listening TCP socket (prevents FD leak on error).
        if self._tls_cert is not None and self._tls_key is not None:
            self._ssl_ctx = self._build_ssl_context(self._tls_cert, self._tls_key)

        self.bitstream_retention_hours = bitstream_retention_hours
        self.bitstream_max_bytes_quota = bitstream_max_bytes_quota
        self.upload_temp_max_age_seconds = upload_temp_max_age_seconds
        self.retention_sweep_interval_seconds = retention_sweep_interval_seconds
        self._last_retention_sweep = 0.0
        self._gw_lock = threading.RLock()
        self.gateway_sockets: Dict[str, WebSocketConnection] = {}
        self.gateway_outboxes: Dict[str, "queue.Queue[Dict[str, object]]"] = {}
        self.gateway_boot_ids: Dict[str, str] = {}
        self.login_ip_limiter = SlidingWindowLimiter(max_attempts=30, window_seconds=60.0)
        self.login_user_limiter = SlidingWindowLimiter(max_attempts=10, window_seconds=60.0)
        self.register_ip_limiter = SlidingWindowLimiter(max_attempts=20, window_seconds=60.0)
        self.upload_user_limiter = SlidingWindowLimiter(max_attempts=30, window_seconds=60.0)
        self._stop_sweep = threading.Event()
        self._reconcile_lock = threading.RLock()
        self.reconciling = bool(startup_reconciling)
        self._reconcile_deadline: Optional[float] = None
        self._reconcile_failed = False
        self.store.set_reconciling_checker(self.is_reconciling)
        super().__init__(server_address, NexusRequestHandler)

        self._sweep_thread = threading.Thread(
            target=self._sweep_loop,
            args=(sweep_interval_seconds,),
            name="nexus-expiry-sweep",
            daemon=True,
        )
        self._sweep_thread.start()

    @staticmethod
    def _build_ssl_context(cert_path: Path, key_path: Path) -> ssl.SSLContext:
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        ctx.load_cert_chain(certfile=str(cert_path), keyfile=str(key_path))
        return ctx

    def process_request_thread(self, request, client_address) -> None:
        # Per-connection TLS wrap using atomically swapped SSLContext:
        # avoids accept-loop stalls and leaves existing connections uninterrupted on SIGHUP reload.
        with self._ssl_lock:
            ctx = self._ssl_ctx
        if ctx is not None:
            try:
                request = ctx.wrap_socket(request, server_side=True)
            except (ssl.SSLError, OSError):
                self.shutdown_request(request)
                return
        super().process_request_thread(request, client_address)

    def reload_tls(
        self,
        cert_path: Optional[Path] = None,
        key_path: Optional[Path] = None,
    ) -> bool:
        """Atomically reload TLS cert/key for new connections; keep previous context on any error."""
        cp = Path(cert_path) if cert_path is not None else self._tls_cert
        kp = Path(key_path) if key_path is not None else self._tls_key
        if cp is None or kp is None:
            self.store.audit("system", "tls-reload", "tls_reload", "failed", details={"reason": "tls_not_configured"})
            return False
        try:
            check_private_key_permissions(kp)
            new_ctx = self._build_ssl_context(cp, kp)
        except Exception as exc:
            self.store.audit("system", "tls-reload", "tls_reload", "failed", details={"reason": type(exc).__name__})
            return False
        with self._ssl_lock:
            self._ssl_ctx = new_ctx
            self._tls_cert = cp
            self._tls_key = kp
            self.tls_enabled = True
        self.store.audit("system", "tls-reload", "tls_reload", "ok", details={"cert": str(cp.name)})
        return True

    def is_reconciling(self) -> bool:
        with self._reconcile_lock:
            return bool(self.reconciling)

    def check_reconciliation_gate(self) -> None:
        if self.is_reconciling():
            raise ServerStoreError(
                503,
                "startup_reconciling",
                "Server is completing startup reconciliation. Please retry shortly.",
            )

    def begin_startup_reconciliation(self, *, timeout_seconds: Optional[float] = None) -> Dict[str, object]:
        """Enter reconciliation gate and run atomic P2.3a startup recovery (fail-closed on error)."""
        try:
            with self._reconcile_lock:
                self.reconciling = True
                self._reconcile_failed = False
                if timeout_seconds is None:
                    settings = self.store.get_platform_settings()
                    timeout = float(settings.get("startup_reconcile_timeout_seconds", 30))
                else:
                    timeout = max(0.01, float(timeout_seconds))
                self._reconcile_deadline = time.monotonic() + timeout
            self.store.audit("system", "startup-recovery", "startup_reconciliation_started", "ok", details={"timeout_seconds": timeout})
            summary = self.store.recover_interrupted_jobs_on_startup()
        except Exception as exc:
            with self._reconcile_lock:
                self._reconcile_failed = True
                self.reconciling = True
            try:
                self.store.audit("system", "startup-recovery", "startup_reconciliation_failed", "error", details={"error": type(exc).__name__})
            except Exception:
                pass
            raise
        self.settle_reconciliation_if_ready()
        return summary

    def settle_reconciliation_if_ready(self) -> bool:
        """Clear global reconciliation gate when all boards settle or timeout expires."""
        with self._reconcile_lock:
            if not self.reconciling or self._reconcile_failed:
                return False
            deadline = self._reconcile_deadline
            if deadline is None:
                return False
        pending = self.store.count_pending_reconciliation_boards()
        timed_out = bool(deadline is not None and time.monotonic() >= deadline)
        if pending > 0 and not timed_out:
            return False
        timeout_summary: Optional[Dict[str, object]] = None
        if pending > 0 and timed_out:
            timeout_summary = self.store.finalize_timed_out_reconciliation()
        with self._reconcile_lock:
            if not self.reconciling or self._reconcile_failed:
                return False
            self.reconciling = False
        self.store.audit(
            "system",
            "startup-recovery",
            "startup_reconciliation_complete",
            "ok",
            details={
                "timed_out": bool(timeout_summary and timeout_summary.get("timed_out_boards")),
                "timed_out_boards": len(timeout_summary.get("timed_out_boards", [])) if timeout_summary else 0,
            },
        )
        return True

    def dispatch_pending_cleanups(self) -> int:
        """Dispatch any queued cleanup jobs and cancel notifications outside ``store._lock``."""
        if self.is_reconciling():
            return 0
        for gw_id, jid in self.store.drain_pending_program_cancels():
            self.request_job_cancel(gw_id, jid)
        dispatched = 0
        for cln_job in self.store.drain_pending_cleanup_jobs():
            if self.dispatch_job_if_connected(cln_job):
                dispatched += 1
        return dispatched

    def _sweep_loop(self, interval: float) -> None:
        while True:
            wait_s = min(interval, 0.25) if self.is_reconciling() else interval
            if self._stop_sweep.wait(timeout=wait_s):
                break
            try:
                if self.is_reconciling():
                    self.settle_reconciliation_if_ready()
                    continue
                self.store.expire_stale_gateways()
                self.store.expire_unacked_dispatches()
                self.store.expire_mock_cleanup_timeouts()
                self.store.expire_disconnected_reservations()
                self.store.expire_reservations()
                self.dispatch_pending_cleanups()
                self.store.cleanup_expired_sessions()
                now_m = time.monotonic()
                if now_m - self._last_retention_sweep >= self.retention_sweep_interval_seconds:
                    self._last_retention_sweep = now_m
                    self.store.cleanup_expired_bitstreams(
                        retention_hours=self.bitstream_retention_hours,
                        max_bytes=self.bitstream_max_bytes_quota,
                        temp_max_age_seconds=self.upload_temp_max_age_seconds,
                    )
            except Exception:
                pass

    def register_gateway_socket(self, gateway_id: str, ws: WebSocketConnection, outbox: "queue.Queue[Dict[str, object]]") -> None:
        with self._gw_lock:
            old = self.gateway_sockets.get(gateway_id)
            if old is not None and old is not ws:
                old.close()
            self.gateway_sockets[gateway_id] = ws
            self.gateway_outboxes[gateway_id] = outbox

    def unregister_gateway_socket(self, gateway_id: str, ws: WebSocketConnection) -> bool:
        with self._gw_lock:
            if self.gateway_sockets.get(gateway_id) is ws:
                self.gateway_sockets.pop(gateway_id, None)
                self.gateway_outboxes.pop(gateway_id, None)
                self.gateway_boot_ids.pop(gateway_id, None)
                self.store.mark_gateway_offline(gateway_id)
                return True
            return False

    def dispatch_job_if_connected(self, job: Dict[str, object]) -> bool:
        if self.is_reconciling():
            return False
        gw_id = str(job["gateway_id"])
        jid = str(job["job_id"])
        jt = str(job.get("job_type") or JobType.PROGRAM.value)
        # Strict lock order: self._gw_lock BEFORE self._reconcile_lock / self.store._lock.
        with self._gw_lock:
            if self.is_reconciling():
                return False
            outbox = self.gateway_outboxes.get(gw_id)
            gw_boot_id = self.gateway_boot_ids.get(gw_id)
            if outbox is None:
                return False
            # Atomic CAS queued -> dispatched BEFORE placing command on outbox (prevents double dispatch & ACK race).
            tx = self.store.mark_job_dispatched(jid, gw_id, gateway_boot_id=gw_boot_id)
            if not tx.get("transitioned"):
                return False
            djob = tx.get("job") if isinstance(tx.get("job"), dict) else job
            idem_key = str(djob.get("idempotency_key") or "") or build_idempotency_key(
                jt,
                str(djob["board_id"]),
                job_id=jid if jt == JobType.PROGRAM.value else None,
                cleanup_cycle_id=str(djob.get("cleanup_cycle_id") or "") or None,
            )
            if jt == JobType.CLEANUP.value:
                selectors = self.store.get_registered_board_selectors(str(djob["board_id"]))
                msg: Dict[str, object] = {
                    "type": "cleanup_assign",
                    "job_id": jid,
                    "job_type": JobType.CLEANUP.value,
                    "idempotency_key": idem_key,
                    "board_id": djob["board_id"],
                    "cleanup_cycle_id": djob.get("cleanup_cycle_id"),
                    "baseline_id": djob.get("cleanup_baseline_id"),
                    "cleanup_strategy": djob.get("cleanup_strategy"),
                }
                if selectors.get("ftdi_serial"):
                    msg["ftdi_serial"] = selectors["ftdi_serial"]
                if selectors.get("usb_path"):
                    msg["usb_path"] = selectors["usb_path"]
            else:
                msg = {
                    "type": "job_assign",
                    "job_id": jid,
                    "job_type": JobType.PROGRAM.value,
                    "idempotency_key": idem_key,
                    "board_id": djob["board_id"],
                    "filename": djob["filename"],
                    "sha256": djob["sha256"],
                    "size_bytes": djob["size_bytes"],
                    "fpga_part": djob["fpga_part"],
                    "download_path": f"/api/v1/gateway/jobs/{jid}/bitstream",
                }
            # Re-verify the exact active outbox immediately before enqueue (prevents orphaned send on disconnect/swap).
            if self.gateway_outboxes.get(gw_id) is not outbox:
                self.store.interrupt_job(
                    jid,
                    error_code="gateway_disconnected",
                    error_message="Gateway disconnected before dispatch enqueue",
                    actor_id="dispatcher",
                )
                return False
            try:
                outbox.put_nowait(msg)
            except queue.Full:
                self.store.interrupt_job(
                    jid,
                    error_code="dispatch_enqueue_failed",
                    error_message="Gateway outbound queue full while dispatching job",
                    actor_id="dispatcher",
                )
                return False
        return True

    def request_job_cancel(self, gateway_id: str, job_id: str) -> bool:
        with self._gw_lock:
            outbox = self.gateway_outboxes.get(gateway_id)
        if outbox is None:
            return False
        outbox.put({"type": "job_cancel", "job_id": job_id})
        return True

    def request_board_scan(self, board_id: str) -> Tuple[bool, str]:
        board = self.store.get_board(board_id)
        gw_id = str(board["gateway_id"])
        with self._gw_lock:
            outbox = self.gateway_outboxes.get(gw_id)
        if outbox is None:
            return False, gw_id
        outbox.put({"type": "board_scan", "board_id": board_id})
        return True, gw_id

    def push_slot_registry_if_connected(self, gateway_id: str) -> bool:
        with self._gw_lock:
            outbox = self.gateway_outboxes.get(gateway_id)
        if outbox is None:
            return False
        slots = self.store.export_slots_for_gateway(gateway_id)
        outbox.put({"type": "slot_registry_sync", "slots": slots})
        return True

    def connected_gateway_ids(self) -> set:
        with self._gw_lock:
            return set(self.gateway_outboxes.keys())

    def dispatch_queued_for_gateway(self, gateway_id: str) -> int:
        """Dispatch ONLY provably-unsent ``queued`` jobs safe after reconciliation (never blind redispatch)."""
        sent = 0
        for job in self.store.list_safe_queued_jobs_for_gateway(gateway_id):
            if self.dispatch_job_if_connected(job):
                sent += 1
        return sent

    def server_close(self) -> None:
        self._stop_sweep.set()
        with self._gw_lock:
            sockets = list(self.gateway_sockets.values())
            self.gateway_sockets.clear()
        for ws in sockets:
            ws.close()
        super().server_close()


class NexusRequestHandler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"
    server_version = "FPGA-Nexus"
    sys_version = ""
    timeout = 30
    server: NexusServer

    def log_message(self, format: str, *args) -> None:  # noqa: A002
        # Quiet default stderr request spam; server relies on structured audit_log.
        return

    def _send_security_headers(self) -> None:
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
        self.send_header("Cross-Origin-Opener-Policy", "same-origin")
        if self.server.tls_enabled:
            self.send_header("Strict-Transport-Security", "max-age=31536000; includeSubDomains")

    def _send_json(self, status: int, payload: Dict[str, object], extra_headers: Optional[Dict[str, str]] = None) -> None:
        body = json.dumps(payload).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self._send_security_headers()
        self.send_header("Cache-Control", "no-store")
        if extra_headers:
            for hk, hv in extra_headers.items():
                self.send_header(hk, hv)
        self.end_headers()
        self.wfile.write(body)

    def _serve_static(self, rel_path: str) -> None:
        web_root = self.server.web_dir
        if not web_root.is_dir():
            self._send_error(404, "web_ui_missing", "Frontend static directory not found")
            return
        clean = rel_path.lstrip("/") or "index.html"
        # Explicit traversal defense before resolving
        if ".." in clean.split("/") or "\x00" in clean or "\\" in clean:
            self._send_error(400, "invalid_path", "Disallowed static path")
            return
        candidate = (web_root / clean).resolve()
        try:
            candidate.relative_to(web_root)
        except ValueError:
            self._send_error(403, "forbidden", "Access outside web root is forbidden")
            return
        if not candidate.is_file():
            self._send_error(404, "not_found", f"Static asset '{rel_path}' not found")
            return
        mime, _ = mimetypes.guess_type(str(candidate))
        if candidate.suffix == ".js":
            mime = "application/javascript; charset=utf-8"
        elif candidate.suffix == ".css":
            mime = "text/css; charset=utf-8"
        elif candidate.suffix == ".html":
            mime = "text/html; charset=utf-8"
        elif not mime:
            mime = "application/octet-stream"
        data = candidate.read_bytes()
        self.send_response(200)
        self.send_header("Content-Type", mime)
        self.send_header("Content-Length", str(len(data)))
        self._send_security_headers()
        self.send_header("Content-Security-Policy", CSP_HEADER)
        if candidate.suffix == ".html":
            self.send_header("Cache-Control", "no-cache")
        else:
            self.send_header("Cache-Control", "public, max-age=300")
        self.end_headers()
        self.wfile.write(data)

    def _send_error(self, status: int, code: str, message: str, extra_headers: Optional[Dict[str, str]] = None) -> None:
        self._send_json(status, {"error": {"code": code, "message": message}}, extra_headers=extra_headers)

    def _read_json(self, max_bytes: int = 256 * 1024) -> Dict[str, object]:
        raw_len = self.headers.get("Content-Length")
        if raw_len is None:
            return {}
        try:
            length = int(raw_len)
        except ValueError:
            raise ServerStoreError(400, "invalid_content_length", "Invalid Content-Length header") from None
        if length < 0 or length > max_bytes:
            raise ServerStoreError(413, "payload_too_large", f"JSON body exceeds {max_bytes} bytes")
        if length == 0:
            return {}
        ct = (self.headers.get("Content-Type") or "").split(";", 1)[0].strip().lower()
        if ct and ct != "application/json":
            raise ServerStoreError(415, "unsupported_media_type", "Content-Type must be application/json")
        raw = self.rfile.read(length)
        try:
            obj = json.loads(raw.decode("utf-8"))
        except (UnicodeDecodeError, json.JSONDecodeError):
            raise ServerStoreError(400, "invalid_json", "Request body must be valid JSON") from None
        if not isinstance(obj, dict):
            raise ServerStoreError(400, "invalid_json", "JSON payload must be an object")
        return obj

    def _require_user_and_session(self) -> Tuple[Dict[str, object], Optional[str]]:
        token = _extract_bearer(self.headers.get("Authorization"))
        return self.server.store.authenticate_session_with_id(token)

    def _require_user(self) -> Dict[str, object]:
        user, _sid = self._require_user_and_session()
        return user

    def _require_admin(self) -> Dict[str, object]:
        user = self._require_user()
        if user.get("role") != "admin":
            self.server.store.audit("user", str(user.get("user_id") or ""), "admin_access", "denied", resource_type="endpoint", resource_id=urlparse(self.path).path)
            raise ServerStoreError(403, "admin_required", "Administrator privileges required")
        return user

    def _send_csv(self, filename: str, content: str) -> None:
        data = content.encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "text/csv; charset=utf-8")
        self.send_header("Content-Disposition", f'attachment; filename="{filename}"')
        self.send_header("Content-Length", str(len(data)))
        self._send_security_headers()
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _require_gateway(self) -> Dict[str, object]:
        token = _extract_bearer(self.headers.get("Authorization"))
        return self.server.store.authenticate_gateway(token)

    def do_GET(self) -> None:  # noqa: N802
        if "\x00" in self.path or "%00" in self.path.lower():
            self._send_error(400, "invalid_path", "Null byte in request path")
            return
        parsed = urlparse(self.path)
        path = parsed.path
        try:
            if path == "/health":
                self._send_json(
                    200,
                    {
                        "service": "FPGA Nexus Central Server",
                        "status": "ok",
                        "timestamp": datetime.now(timezone.utc).isoformat(),
                        "build_location": "host_pc_only",
                        "reconciling": self.server.is_reconciling(),
                        "pending_boards": self.server.store.count_pending_reconciliation_boards(),
                    },
                )
                return

            if path == "/ws/gateway":
                self._handle_gateway_ws()
                return

            if path in ("/", "/index.html", "/favicon.ico"):
                if path == "/favicon.ico":
                    self.send_response(204)
                    self.end_headers()
                    return
                self._serve_static("index.html")
                return

            if path.startswith("/static/"):
                self._serve_static(path)
                return

            if path == "/api/v1/auth/me":
                user = self._require_user()
                self._send_json(200, {"user": user, "policy": self.server.store.get_public_policy()})
                return

            if path == "/api/v1/account/policy":
                self._require_user()
                self._send_json(200, {"policy": self.server.store.get_public_policy()})
                return

            if path == "/api/v1/board-profiles":
                self._require_user()
                self._send_json(200, {"board_profiles": list_supported_boards()})
                return

            if path == "/api/v1/boards":
                user = self._require_user()
                raw_boards = self.server.store.list_boards()
                boards = [self.server.store.sanitize_board_for_viewer(b, user) for b in raw_boards]
                self._send_json(200, {"boards": boards})
                return

            if path == "/api/v1/projects":
                user = self._require_user()
                self._send_json(200, {"projects": self.server.store.list_projects(user)})
                return

            m_proj_arts = re.fullmatch(r"/api/v1/projects/([A-Za-z0-9_-]{1,64})/artifacts", path)
            if m_proj_arts:
                user = self._require_user()
                arts = self.server.store.list_project_artifacts(m_proj_arts.group(1), viewer=user)
                self._send_json(200, {"project_id": m_proj_arts.group(1), "artifacts": arts})
                return

            m_proj_art = re.fullmatch(r"/api/v1/projects/([A-Za-z0-9_-]{1,64})/artifacts/([A-Za-z0-9_-]{1,64})", path)
            if m_proj_art:
                user = self._require_user()
                art = self.server.store.get_project_artifact(m_proj_art.group(1), m_proj_art.group(2), viewer=user)
                self._send_json(200, {"artifact": art})
                return

            m_proj_get = re.fullmatch(r"/api/v1/projects/([A-Za-z0-9_-]{1,64})", path)
            if m_proj_get:
                user = self._require_user()
                self._send_json(200, {"project": self.server.store.get_project(m_proj_get.group(1), viewer=user)})
                return

            if path == "/api/v1/jobs":
                user = self._require_user()
                jobs = self.server.store.list_remote_jobs(user)
                self._send_json(200, {"jobs": jobs})
                return

            m_job_logs = re.fullmatch(r"/api/v1/jobs/([A-Za-z0-9_-]{1,64})/logs", path)
            if m_job_logs:
                user = self._require_user()
                self._send_json(200, self.server.store.get_remote_job_logs(m_job_logs.group(1), viewer=user))
                return

            m_job = re.fullmatch(r"/api/v1/jobs/([A-Za-z0-9_-]{1,64})", path)
            if m_job:
                user = self._require_user()
                job = self.server.store.get_remote_job(m_job.group(1), viewer=user)
                self._send_json(200, {"job": job})
                return

            if path == "/api/v1/gateways":
                user = self._require_user()
                if user["role"] != "admin":
                    self._send_error(403, "admin_required", "Admin privileges required")
                    return
                gws = self.server.store.list_gateways(connected_ids=self.server.connected_gateway_ids())
                storage = self.server.store.bitstream_storage_stats()
                self._send_json(200, {"gateways": gws, "bitstream_storage": storage})
                return

            m_gw_bit = re.fullmatch(r"/api/v1/gateway/jobs/([A-Za-z0-9_-]{1,64})/bitstream", path)
            if m_gw_bit:
                gw = self._require_gateway()
                job = self.server.store.get_job_for_gateway(m_gw_bit.group(1), gw["gateway_id"])
                if job.get("bitstream_purged_at"):
                    self._send_error(410, "bitstream_expired", "Stored bitstream has been purged by retention policy")
                    return
                bit_path = Path(str(job["bitstream_path"]))
                allowed_root = self.server.store.bitstreams_dir.resolve()
                try:
                    if bit_path.is_symlink():
                        raise ValueError("symlink disallowed")
                    bit_resolved = bit_path.resolve(strict=True)
                    bit_resolved.relative_to(allowed_root)
                except (OSError, ValueError):
                    self._send_error(404, "bitstream_missing", "Stored bitstream file not found")
                    return
                if not bit_resolved.is_file():
                    self._send_error(404, "bitstream_missing", "Stored bitstream file not found")
                    return
                size = bit_resolved.stat().st_size
                self.send_response(200)
                self.send_header("Content-Type", "application/octet-stream")
                self.send_header("Content-Length", str(size))
                self.send_header("X-Bitstream-SHA256", str(job["sha256"]))
                self.send_header("X-FPGA-Part", str(job["fpga_part"]))
                self._send_security_headers()
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                with bit_resolved.open("rb") as fh:
                    while True:
                        chunk = fh.read(256 * 1024)
                        if not chunk:
                            break
                        self.wfile.write(chunk)
                return

            if path == "/api/v1/audit":
                self._require_admin()
                qs = parse_qs(parsed.query)
                try:
                    lim = int(qs.get("limit", ["100"])[0])
                except (ValueError, TypeError):
                    self._send_error(400, "invalid_limit", "Query parameter 'limit' must be an integer")
                    return
                self._send_json(200, {"audit_log": self.server.store.list_audit_logs(lim)})
                return

            if path in ("/api/v1/admin/dashboard", "/api/v1/admin/analytics"):
                self._require_admin()
                data = self.server.store.admin_analytics(connected_ids=self.server.connected_gateway_ids())
                self._send_json(200, data)
                return

            if path == "/api/v1/admin/users":
                self._require_admin()
                qs = parse_qs(parsed.query)
                users = self.server.store.admin_list_users(
                    search=qs.get("search", [""])[0],
                    status=qs.get("status", [""])[0],
                    role=qs.get("role", [""])[0],
                )
                self._send_json(200, {"users": users})
                return

            m_adm_u = re.fullmatch(r"/api/v1/admin/users/([A-Za-z0-9_-]{1,64})", path)
            if m_adm_u:
                self._require_admin()
                self._send_json(200, self.server.store.admin_get_user_detail(m_adm_u.group(1)))
                return

            if path == "/api/v1/admin/reservations":
                self._require_admin()
                qs = parse_qs(parsed.query)
                try:
                    lim = int(qs.get("limit", ["100"])[0])
                except (ValueError, TypeError):
                    self._send_error(400, "invalid_limit", "Query parameter 'limit' must be an integer")
                    return
                res_list = self.server.store.admin_list_reservations(
                    status=qs.get("status", [""])[0],
                    board_id=qs.get("board_id", [""])[0],
                    user_query=qs.get("user", [""])[0],
                    limit=lim,
                )
                self._send_json(200, {"reservations": res_list})
                return

            if path == "/api/v1/admin/boards":
                self._require_admin()
                boards = self.server.store.list_boards()
                gws = self.server.store.list_gateways(connected_ids=self.server.connected_gateway_ids())
                self._send_json(200, {
                    "boards": boards,
                    "gateways": gws,
                    "slots": self.server.store.list_physical_slots(),
                    "unassigned_devices": self.server.store.list_unassigned_devices(),
                    "mdp_configs": list_mdp_configs(),
                    "slot_configs": list_slot_configs(),
                })
                return

            if path == "/api/v1/admin/slots":
                self._require_admin()
                self._send_json(200, {
                    "slots": self.server.store.list_physical_slots(),
                    "unassigned_devices": self.server.store.list_unassigned_devices(),
                    "mdp_configs": list_mdp_configs(),
                    "slot_configs": list_slot_configs(),
                })
                return

            if path == "/api/v1/admin/jobs":
                self._require_admin()
                qs = parse_qs(parsed.query)
                try:
                    lim = int(qs.get("limit", ["100"])[0])
                except (ValueError, TypeError):
                    self._send_error(400, "invalid_limit", "Query parameter 'limit' must be an integer")
                    return
                jobs = self.server.store.admin_list_jobs(
                    user_query=qs.get("user", [""])[0],
                    board_id=qs.get("board_id", [""])[0],
                    status=qs.get("status", [""])[0],
                    date_from=qs.get("date_from", [""])[0],
                    date_to=qs.get("date_to", [""])[0],
                    failed_only=qs.get("failed_only", ["0"])[0] in ("1", "true"),
                    limit=lim,
                )
                self._send_json(200, {"jobs": jobs})
                return

            if path == "/api/v1/admin/projects":
                self._require_admin()
                self._send_json(200, self.server.store.admin_list_projects_and_files())
                return

            if path == "/api/v1/admin/settings":
                self._require_admin()
                self._send_json(200, {
                    "settings": self.server.store.get_platform_settings(),
                    "board_profiles": list_supported_boards(),
                })
                return

            if path == "/api/v1/admin/audit":
                self._require_admin()
                qs = parse_qs(parsed.query)
                try:
                    lim = int(qs.get("limit", ["200"])[0])
                except (ValueError, TypeError):
                    self._send_error(400, "invalid_limit", "Query parameter 'limit' must be an integer")
                    return
                outcome_f = qs.get("outcome", [""])[0].strip().lower()
                action_f = qs.get("action", [""])[0].strip().lower()
                rows = self.server.store.list_audit_logs(lim)
                if outcome_f:
                    rows = [r for r in rows if str(r.get("outcome") or "").lower() == outcome_f]
                if action_f:
                    rows = [r for r in rows if action_f in str(r.get("action") or "").lower()]
                self._send_json(200, {"audit_log": rows})
                return

            if path == "/api/v1/admin/baselines":
                self._require_admin()
                self._send_json(200, {"baselines": list_baselines()})
                return

            if path == "/api/v1/admin/manual-checklists":
                self._require_admin()
                qs = parse_qs(parsed.query)
                fam = qs.get("board_family", [""])[0].strip() or None
                self._send_json(200, {"checklists": list_manual_checklists(board_family=fam)})
                return

            if path == "/api/v1/admin/quarantine-resolutions":
                self._require_admin()
                qs = parse_qs(parsed.query)
                bid = qs.get("board_id", [""])[0].strip() or None
                try:
                    lim = int(qs.get("limit", ["100"])[0])
                except (ValueError, TypeError):
                    self._send_error(400, "invalid_limit", "Query parameter 'limit' must be an integer")
                    return
                self._send_json(200, {"resolutions": self.server.store.list_manual_quarantine_resolutions(board_id=bid, limit=lim)})
                return

            if path == "/api/v1/admin/manual-cleanup-verifications":
                self._require_admin()
                qs = parse_qs(parsed.query)
                bid = qs.get("board_id", [""])[0].strip() or None
                st = qs.get("status", [""])[0].strip() or None
                try:
                    lim = int(qs.get("limit", ["100"])[0])
                except (ValueError, TypeError):
                    self._send_error(400, "invalid_limit", "Query parameter 'limit' must be an integer")
                    return
                self._send_json(200, {"verifications": self.server.store.list_manual_cleanup_verifications(board_id=bid, status=st, limit=lim)})
                return

            m_csv = re.fullmatch(r"/api/v1/admin/reports/(users|jobs|reservations|audit)\.csv", path)
            if m_csv:
                admin = self._require_admin()
                kind = m_csv.group(1)
                csv_data = self.server.store.admin_export_csv(kind)
                self.server.store.audit("admin", admin["user_id"], "report_export", "ok", resource_type="report", resource_id=kind)
                self._send_csv(f"fpga-nexus-{kind}.csv", csv_data)
                return

            self._send_error(404, "not_found", f"Unknown endpoint '{path}'")
        except ServerStoreError as exc:
            self._send_error(exc.status, exc.code, exc.message)
        except ValueError as exc:
            self._send_error(400, "invalid_request", str(exc))

    def do_POST(self) -> None:  # noqa: N802
        if "\x00" in self.path or "%00" in self.path.lower():
            self._send_error(400, "invalid_path", "Null byte in request path")
            return
        parsed = urlparse(self.path)
        path = parsed.path
        try:
            if path == "/api/v1/auth/register":
                policy = self.server.store.get_public_policy()
                if not self.server.allow_self_register or policy["registration_policy"] == "disabled":
                    self._send_error(403, "registration_disabled", "Self-registration is disabled")
                    return
                client_ip = self.client_address[0] if self.client_address else "unknown"
                ok, retry = self.server.register_ip_limiter.check_and_record(client_ip)
                if not ok:
                    self._send_error(429, "rate_limited", "Too many registration attempts; retry later", extra_headers={"Retry-After": str(retry)})
                    return
                body = self._read_json()
                init_status = "pending" if policy["registration_policy"] == "approval_required" else "active"
                user = self.server.store.create_user(
                    str(body.get("username") or ""),
                    str(body.get("password") or ""),
                    role="user",
                    full_name=str(body.get("full_name") or ""),
                    email=str(body.get("email") or ""),
                    status=init_status,
                )
                self._send_json(201, {"user": user, "pending_approval": init_status == "pending"})
                return

            if path == "/api/v1/auth/login":
                client_ip = self.client_address[0] if self.client_address else "unknown"
                body = self._read_json()
                raw_uname = str(body.get("username") or "")
                user_key = f"{client_ip}:{raw_uname.strip().lower()[:48]}"
                ok_ip, retry_ip = self.server.login_ip_limiter.check_and_record(client_ip)
                if not ok_ip:
                    self._send_error(429, "rate_limited", "Too many login attempts; retry later", extra_headers={"Retry-After": str(retry_ip)})
                    return
                ok_u, retry_u = self.server.login_user_limiter.check_and_record(user_key)
                if not ok_u:
                    self._send_error(429, "rate_limited", "Too many failed login attempts for this account; retry later", extra_headers={"Retry-After": str(retry_u)})
                    return
                ttl = int(body.get("ttl_seconds", 3600))
                ttl = max(60, min(ttl, 86400))
                session = self.server.store.login(
                    raw_uname,
                    str(body.get("password") or ""),
                    ttl_seconds=ttl,
                )
                self.server.login_user_limiter.reset(user_key)
                self._send_json(200, session)
                return

            if path == "/api/v1/auth/logout":
                token = _extract_bearer(self.headers.get("Authorization"))
                self._require_user()
                out = self.server.store.logout(token)
                self.server.dispatch_pending_cleanups()
                self._send_json(
                    200,
                    {
                        "status": out["status"],
                        "releasing_boards": out["releasing_boards"],
                        "untouched_other_session_boards": out["untouched_other_session_boards"],
                    },
                )
                return

            if path == "/api/v1/auth/logout-all":
                user = self._require_user()
                out = self.server.store.logout_all(str(user["user_id"]))
                self.server.dispatch_pending_cleanups()
                self._send_json(
                    200,
                    {
                        "status": out["status"],
                        "revoked_sessions": out["revoked_sessions"],
                        "releasing_boards": out["releasing_boards"],
                    },
                )
                return

            if path == "/api/v1/auth/heartbeat":
                token = _extract_bearer(self.headers.get("Authorization"))
                hb = self.server.store.touch_session(token)
                self._send_json(200, {"ok": True, "grace_seconds": hb["grace_seconds"]})
                return

            if path == "/api/v1/hosts/register":
                user = self._require_user()
                body = self._read_json()
                host = self.server.store.register_host(
                    str(user["user_id"]),
                    str(body.get("hostname") or ""),
                    host_id=str(body["host_id"]) if body.get("host_id") else None,
                    os_info=str(body.get("os_info") or ""),
                    toolchain_info=str(body.get("toolchain_info") or ""),
                )
                self._send_json(200, {"host": host})
                return

            m_res = re.fullmatch(r"/api/v1/boards/([A-Za-z0-9_-]{1,64})/reserve", path)
            if m_res:
                user, sid = self._require_user_and_session()
                self.server.check_reconciliation_gate()
                body = self._read_json()
                ttl = int(body.get("ttl_seconds", 1800))
                raw_board = self.server.store.reserve_board(m_res.group(1), user, ttl_seconds=ttl, session_id=sid)
                board = self.server.store.sanitize_board_for_viewer(raw_board, user)
                self._send_json(200, {"board": board})
                return

            m_rel = re.fullmatch(r"/api/v1/boards/([A-Za-z0-9_-]{1,64})/release", path)
            if m_rel:
                user = self._require_user()
                self.server.check_reconciliation_gate()
                rel = self.server.store.release_board_with_cleanup(m_rel.group(1), user)
                self.server.dispatch_pending_cleanups()
                raw_board = self.server.store.get_board(m_rel.group(1))
                board = self.server.store.sanitize_board_for_viewer(raw_board, user)
                resp: Dict[str, object] = {
                    "board": board,
                    "cleanup_required": bool(rel["cleanup_required"]),
                    "idempotent": bool(rel["idempotent"]),
                }
                if user.get("role") == "admin" and isinstance(rel.get("cleanup_job"), dict):
                    resp["cleanup_job_id"] = rel["cleanup_job"]["job_id"]
                self._send_json(int(rel["status_code"]), resp)
                return

            if path == "/api/v1/projects":
                user = self._require_user()
                body = self._read_json()
                proj = self.server.store.create_project(
                    user,
                    name=str(body.get("name") or ""),
                    board_id=str(body.get("board_id") or ""),
                    description=str(body.get("description") or ""),
                    last_bitstream_name=str(body["last_bitstream_name"]) if body.get("last_bitstream_name") else None,
                    last_bitstream_sha256=str(body["last_bitstream_sha256"]) if body.get("last_bitstream_sha256") else None,
                    last_bitstream_size=int(body["last_bitstream_size"]) if body.get("last_bitstream_size") is not None else None,
                )
                self._send_json(201, {"project": proj})
                return

            m_scan = re.fullmatch(r"/api/v1/boards/([A-Za-z0-9_-]{1,64})/scan", path)
            if m_scan:
                user = self._require_user()
                if user["role"] != "admin":
                    self._send_error(403, "admin_required", "Admin privileges required")
                    return
                self.server.check_reconciliation_gate()
                dispatched, gw_id = self.server.request_board_scan(m_scan.group(1))
                if not dispatched:
                    self._send_error(409, "gateway_offline", f"Gateway '{gw_id}' is not connected")
                    return
                self.server.store.audit("admin", user["user_id"], "board_scan", "ok", resource_type="board", resource_id=m_scan.group(1))
                self._send_json(202, {"board_id": m_scan.group(1), "gateway_id": gw_id, "dispatched": True})
                return

            m_jcancel = re.fullmatch(r"/api/v1/jobs/([A-Za-z0-9_-]{1,64})/cancel", path)
            if m_jcancel:
                user = self._require_user()
                self.server.check_reconciliation_gate()
                body = self._read_json()
                reason = str(body.get("reason") or "user_cancelled")[:120]
                job = self.server.store.cancel_remote_job(m_jcancel.group(1), user, reason=reason)
                gw_notified = self.server.request_job_cancel(str(job["gateway_id"]), str(job["job_id"]))
                self.server.dispatch_pending_cleanups()
                self._send_json(200, {"job": job, "gateway_notified": gw_notified})
                return

            m_jhw = re.fullmatch(r"/api/v1/jobs/([A-Za-z0-9_-]{1,64})/hardware-confirm", path)
            if m_jhw:
                user = self._require_user()
                body = self._read_json()
                job = self.server.store.record_hardware_confirmation(
                    m_jhw.group(1),
                    user,
                    hw_status=str(body.get("status") or ""),
                    note=str(body.get("note") or ""),
                )
                self._send_json(200, {"job": job})
                return

            if path == "/api/v1/account/password":
                token = _extract_bearer(self.headers.get("Authorization"))
                user = self._require_user()
                body = self._read_json()
                self.server.store.change_password(
                    user,
                    str(body.get("current_password") or ""),
                    str(body.get("new_password") or ""),
                    keep_token=token,
                )
                self._send_json(200, {"status": "password_updated"})
                return

            m_adm_uact = re.fullmatch(r"/api/v1/admin/users/([A-Za-z0-9_-]{1,64})/(approve|reject|suspend|reactivate)", path)
            if m_adm_uact:
                admin = self._require_admin()
                uid, act = m_adm_uact.group(1), m_adm_uact.group(2)
                st_map = {"approve": "active", "reactivate": "active", "suspend": "suspended", "reject": "suspended"}
                updated = self.server.store.admin_set_user_status(admin, uid, st_map[act])
                self._send_json(200, {"user": updated})
                return

            m_adm_urole = re.fullmatch(r"/api/v1/admin/users/([A-Za-z0-9_-]{1,64})/role", path)
            if m_adm_urole:
                admin = self._require_admin()
                body = self._read_json()
                updated = self.server.store.admin_set_user_role(admin, m_adm_urole.group(1), str(body.get("role") or ""))
                self._send_json(200, {"user": updated})
                return

            m_adm_rcancel = re.fullmatch(r"/api/v1/admin/reservations/([A-Za-z0-9_-]{1,64})/cancel", path)
            if m_adm_rcancel:
                admin = self._require_admin()
                self.server.check_reconciliation_gate()
                res_obj = self.server.store.admin_cancel_reservation(admin, m_adm_rcancel.group(1))
                self.server.dispatch_pending_cleanups()
                self._send_json(200, {"reservation": res_obj})
                return

            if path == "/api/v1/admin/slots":
                admin = self._require_admin()
                self.server.check_reconciliation_gate()
                body = self._read_json()
                slot = self.server.store.create_physical_slot(admin, body)
                synced = self.server.push_slot_registry_if_connected(str(slot["gateway_id"]))
                self._send_json(201, {"slot": slot, "synced": synced})
                return

            m_adm_bmaint = re.fullmatch(r"/api/v1/admin/boards/([A-Za-z0-9_-]{1,64})/maintenance", path)
            if m_adm_bmaint:
                admin = self._require_admin()
                self.server.check_reconciliation_gate()
                body = self._read_json()
                enabled = bool(body.get("enabled"))
                note = str(body.get("note") or "")
                board = self.server.store.set_board_maintenance(admin, m_adm_bmaint.group(1), enabled=enabled, note=note)
                self._send_json(200, {"board": board})
                return

            m_adm_bclean = re.fullmatch(r"/api/v1/admin/boards/([A-Za-z0-9_-]{1,64})/cleanup", path)
            if m_adm_bclean:
                admin = self._require_admin()
                self.server.check_reconciliation_gate()
                body = self._read_json()
                reason = body.get("reason")
                if reason is not None and not isinstance(reason, str):
                    self._send_error(400, "invalid_reason", "reason must be a string")
                    return
                out = self.server.store.trigger_admin_cleanup(admin, m_adm_bclean.group(1), reason=reason or "")
                self.server.dispatch_pending_cleanups()
                self._send_json(202, out)
                return

            m_adm_bqres = re.fullmatch(r"/api/v1/admin/boards/([A-Za-z0-9_-]{1,64})/quarantine/resolve", path)
            if m_adm_bqres:
                admin = self._require_admin()
                self.server.check_reconciliation_gate()
                body = self._read_json()
                target_state = body.get("target_state")
                att_ref = body.get("manual_attestation_ref")
                notes = body.get("notes")
                if not isinstance(target_state, str) or not isinstance(att_ref, str) or (notes is not None and not isinstance(notes, str)):
                    self._send_error(400, "invalid_request", "target_state and manual_attestation_ref must be strings")
                    return
                out = self.server.store.resolve_quarantine(
                    admin,
                    m_adm_bqres.group(1),
                    target_state=target_state,
                    manual_attestation_ref=att_ref,
                    notes=notes or "",
                )
                self._send_json(200, out)
                return

            m_adm_bmcv = re.fullmatch(r"/api/v1/admin/boards/([A-Za-z0-9_-]{1,64})/manual-cleanup-verify", path)
            if m_adm_bmcv:
                admin = self._require_admin()
                self.server.check_reconciliation_gate()
                body = self._read_json()
                cid = body.get("checklist_id")
                crev = body.get("checklist_revision")
                cyc = body.get("cleanup_cycle_id")
                ident = body.get("board_identity_ref")
                refs = body.get("evidence_refs")
                sha = body.get("evidence_sha256")
                notes = body.get("notes")
                if (
                    not isinstance(cid, str)
                    or not isinstance(crev, int) or isinstance(crev, bool)
                    or not isinstance(cyc, str)
                    or not isinstance(ident, str)
                    or not isinstance(refs, list)
                    or not isinstance(sha, str)
                    or (notes is not None and not isinstance(notes, str))
                ):
                    self._send_error(400, "invalid_request", "Missing or malformed manual cleanup verification fields")
                    return
                ver = self.server.store.submit_manual_cleanup_verification(
                    admin,
                    m_adm_bmcv.group(1),
                    checklist_id=cid,
                    checklist_revision=crev,
                    cleanup_cycle_id=cyc,
                    board_identity_ref=ident,
                    evidence_refs=refs,
                    evidence_sha256=sha,
                    notes=notes or "",
                )
                self._send_json(201, {"verification": ver})
                return

            m_mcv_app = re.fullmatch(r"/api/v1/manual-cleanup-verifications/([A-Za-z0-9_-]{1,64})/approve", path)
            if m_mcv_app:
                admin = self._require_admin()
                self.server.check_reconciliation_gate()
                body = self._read_json()
                decision = body.get("decision", "approve")
                reason = body.get("reason")
                if not isinstance(decision, str) or (reason is not None and not isinstance(reason, str)):
                    self._send_error(400, "invalid_request", "decision and reason must be strings")
                    return
                out = self.server.store.approve_manual_cleanup_verification(
                    admin,
                    m_mcv_app.group(1),
                    decision=decision,
                    reason=reason or "",
                )
                self._send_json(200, out)
                return

            m_proj_art_up = re.fullmatch(r"/api/v1/projects/([A-Za-z0-9_-]{1,64})/artifacts", path)
            if m_proj_art_up:
                self._handle_project_artifact_upload(m_proj_art_up.group(1))
                return

            if path == "/api/v1/jobs/from-artifact":
                self.server.check_reconciliation_gate()
                self._handle_job_from_artifact()
                return

            if path == "/api/v1/jobs":
                self.server.check_reconciliation_gate()
                self._handle_job_submit()
                return

            self._send_error(404, "not_found", f"Unknown endpoint '{path}'")
        except ServerStoreError as exc:
            self._send_error(exc.status, exc.code, exc.message)
        except ValueError as exc:
            self._send_error(400, "invalid_request", str(exc))

    def do_PATCH(self) -> None:  # noqa: N802
        if "\x00" in self.path or "%00" in self.path.lower():
            self._send_error(400, "invalid_path", "Null byte in request path")
            return
        path = urlparse(self.path).path
        try:
            if path == "/api/v1/account":
                user = self._require_user()
                body = self._read_json()
                updated = self.server.store.update_account_profile(
                    user,
                    full_name=str(body["full_name"]) if "full_name" in body else None,
                    email=str(body["email"]) if "email" in body else None,
                )
                self._send_json(200, {"user": updated})
                return

            m_proj = re.fullmatch(r"/api/v1/projects/([A-Za-z0-9_-]{1,64})", path)
            if m_proj:
                user = self._require_user()
                body = self._read_json()
                proj = self.server.store.update_project(
                    m_proj.group(1),
                    user,
                    name=str(body["name"]) if "name" in body else None,
                    board_id=str(body["board_id"]) if "board_id" in body else None,
                    description=str(body["description"]) if "description" in body else None,
                )
                self._send_json(200, {"project": proj})
                return

            m_adm_slot = re.fullmatch(r"/api/v1/admin/slots/([A-Za-z0-9_-]{1,64})", path)
            if m_adm_slot:
                admin = self._require_admin()
                self.server.check_reconciliation_gate()
                body = self._read_json()
                slot = self.server.store.update_physical_slot(admin, m_adm_slot.group(1), body)
                synced = self.server.push_slot_registry_if_connected(str(slot["gateway_id"]))
                self._send_json(200, {"slot": slot, "synced": synced})
                return

            if path == "/api/v1/admin/settings":
                admin = self._require_admin()
                self.server.check_reconciliation_gate()
                body = self._read_json()
                updated = self.server.store.update_platform_settings(admin, body)
                self.server.bitstream_retention_hours = float(updated["bitstream_retention_hours"])
                self.server.bitstream_max_bytes_quota = int(updated["bitstream_max_mib"]) * 1024 * 1024
                self._send_json(200, {"settings": updated})
                return

            self._send_error(404, "not_found", f"Unknown endpoint '{path}'")
        except ServerStoreError as exc:
            self._send_error(exc.status, exc.code, exc.message)
        except ValueError as exc:
            self._send_error(400, "invalid_request", str(exc))

    def do_DELETE(self) -> None:  # noqa: N802
        if "\x00" in self.path or "%00" in self.path.lower():
            self._send_error(400, "invalid_path", "Null byte in request path")
            return
        parsed = urlparse(self.path)
        path = parsed.path
        try:
            m_adm_slot_del = re.fullmatch(r"/api/v1/admin/slots/([A-Za-z0-9_-]{1,64})", path)
            if m_adm_slot_del:
                admin = self._require_admin()
                self.server.check_reconciliation_gate()
                gw_id = self.server.store.delete_physical_slot(admin, m_adm_slot_del.group(1))
                synced = self.server.push_slot_registry_if_connected(gw_id)
                self._send_json(200, {"status": "deleted", "slot_id": m_adm_slot_del.group(1), "synced": synced})
                return

            m_proj_art_del = re.fullmatch(r"/api/v1/projects/([A-Za-z0-9_-]{1,64})/artifacts/([A-Za-z0-9_-]{1,64})", path)
            if m_proj_art_del:
                user = self._require_user()
                self.server.store.delete_project_artifact(m_proj_art_del.group(1), m_proj_art_del.group(2), user)
                self._send_json(200, {"status": "deleted", "artifact_id": m_proj_art_del.group(2)})
                return

            m_proj = re.fullmatch(r"/api/v1/projects/([A-Za-z0-9_-]{1,64})", path)
            if m_proj:
                user = self._require_user()
                self.server.store.delete_project(m_proj.group(1), user)
                self._send_json(200, {"status": "deleted", "project_id": m_proj.group(1)})
                return
            self._send_error(404, "not_found", f"Unknown endpoint '{path}'")
        except ServerStoreError as exc:
            self._send_error(exc.status, exc.code, exc.message)

    def _handle_job_submit(self) -> None:
        user = self._require_user()
        ok_up, retry_up = self.server.upload_user_limiter.check_and_record(str(user["user_id"]))
        if not ok_up:
            raise ServerStoreError(429, "rate_limited", f"Too many uploads; retry in {retry_up}s")
        board_id = (self.headers.get("X-Board-Id") or "").strip()
        expected_sha = (self.headers.get("X-Bitstream-SHA256") or "").strip().lower()
        host_id = (self.headers.get("X-Host-Id") or "").strip() or None
        project_id = (self.headers.get("X-Project-Id") or "").strip() or None
        raw_filename = (self.headers.get("X-Filename") or "upload.bit").strip()
        if "\x00" in raw_filename or "/" in raw_filename or "\\" in raw_filename:
            raise ServerStoreError(400, "invalid_filename", "Filename must not contain path separators or null bytes")
        safe_name = Path(raw_filename).name
        if not safe_name or not safe_name.lower().endswith((".bit", ".bin")):
            raise ServerStoreError(400, "invalid_extension", "Uploaded filename must end with .bit or .bin")
        if not board_id:
            raise ServerStoreError(400, "missing_board_id", "X-Board-Id header is required")
        if not SAFE_JOB_ID_RE.match(board_id):
            raise ServerStoreError(400, "invalid_board_id", "Invalid X-Board-Id header format")
        if host_id is not None and not SAFE_JOB_ID_RE.match(host_id):
            raise ServerStoreError(400, "invalid_host_id", "Invalid X-Host-Id header format")
        if not expected_sha:
            raise ServerStoreError(400, "missing_sha256", "X-Bitstream-SHA256 header is required")
        if not SAFE_SHA256_RE.match(expected_sha):
            raise ServerStoreError(400, "invalid_sha256", "X-Bitstream-SHA256 must be a 64-char hex digest")

        raw_len = self.headers.get("Content-Length")
        if raw_len is None:
            raise ServerStoreError(411, "length_required", "Content-Length header required")
        try:
            length = int(raw_len)
        except ValueError:
            raise ServerStoreError(400, "invalid_content_length", "Invalid Content-Length") from None
        if length <= 0:
            raise ServerStoreError(400, "empty_bitstream", "Uploaded bitstream must not be empty")
        if length > self.server.max_bitstream_bytes:
            raise ServerStoreError(
                413,
                "file_too_large",
                f"Bitstream exceeds maximum allowed size ({self.server.max_bitstream_bytes} bytes)",
            )

        # Verify reservation ownership and live board availability before saving file to disk.
        board = self.server.store.get_board(board_id)
        if bool(self.server.store.get_platform_settings()["maintenance_mode"]) and user.get("role") != "admin":
            raise ServerStoreError(503, "platform_maintenance", "Platform is in maintenance mode. Job submissions are paused.")
        if board.get("availability") == "maintenance":
            raise ServerStoreError(409, "board_maintenance", f"Board '{board_id}' is under maintenance.")
        res = board.get("reservation")
        if res is None:
            raise ServerStoreError(403, "reservation_required", f"Reserve board '{board_id}' before submitting jobs")
        if res["user_id"] != user["user_id"]:
            self.server.store.audit("user", user["user_id"], "job_submit", "denied", resource_type="board", resource_id=board_id)
            raise ServerStoreError(403, "not_reservation_owner", f"Board '{board_id}' is reserved by another user")
        req_cfg = (self.headers.get("X-Required-Configuration") or "").strip().lower() or None
        if req_cfg and str(board.get("configuration_profile") or "").lower() != req_cfg:
            raise ServerStoreError(
                400,
                "configuration_mismatch",
                f"Board '{board_id}' has configuration '{board.get('configuration_profile') or 'none'}', not '{req_cfg}'",
            )
        if not board.get("enabled", True):
            raise ServerStoreError(409, "slot_disabled", f"Slot '{board_id}' is disabled by administrator")
        if not board.get("programming_enabled", True):
            raise ServerStoreError(409, "programming_method_unavailable", str(board.get("status_reason") or "Programming not implemented for this configuration"))
        if not board.get("gateway_healthy") or not board.get("detected") or board.get("availability") not in ("reserved", "busy"):
            err_code = "board_offline" if board.get("availability") == "offline" else "board_unavailable"
            raise ServerStoreError(
                409,
                err_code,
                f"Board '{board_id}' cannot accept programming jobs: {board.get('status_reason') or board.get('availability')}",
            )

        # Validate optional linked project ownership & board compatibility before writing to disk.
        linked_project: Optional[Dict[str, object]] = None
        if project_id is not None:
            if not SAFE_JOB_ID_RE.match(project_id):
                raise ServerStoreError(400, "invalid_project_id", "Invalid X-Project-Id header format")
            linked_project = self.server.store.get_project(project_id, viewer=user)
            board_profile_id = str(board.get("profile_id") or board_id).lower()
            if (
                str(linked_project["board_id"]).lower() != board_profile_id
                or str(linked_project["fpga_part"]).lower() != str(board["fpga_part"]).lower()
            ):
                raise ServerStoreError(
                    400,
                    "project_board_mismatch",
                    f"Project '{linked_project['name']}' targets '{linked_project['board_id']}', not '{board_id}'",
                )

        board_profile = self._resolve_profile(
            str(board.get("profile_id") or board_id),
            str(board.get("fpga_part") or ""),
        )
        allowed_exts = tuple(e.lower() for e in (board_profile.allowed_extensions if board_profile else (".bit",)))
        if not any(safe_name.lower().endswith(ext) for ext in allowed_exts):
            raise ServerStoreError(
                400,
                "invalid_extension",
                f"Only compiled {'/'.join(allowed_exts)} bitstream files are accepted for '{board_profile.display_name if board_profile else board_id}'",
            )
        stage_ext = allowed_exts[0]
        job_id = str(uuid.uuid4())
        target_path = self.server.store.bitstreams_dir / f"{job_id}{stage_ext}"
        tmp_path = self.server.store.bitstreams_dir / f".{job_id}.uploading{stage_ext}"
        remaining = length
        try:
            with tmp_path.open("wb") as fh:
                while remaining > 0:
                    chunk = self.rfile.read(min(remaining, 256 * 1024))
                    if not chunk:
                        raise ServerStoreError(400, "truncated_upload", "Connection ended before Content-Length bytes received")
                    fh.write(chunk)
                    remaining -= len(chunk)
            # Validate board-family bitstream format, compatibility, and exact SHA-256 on server.
            meta = validate_bitstream_for_board(
                tmp_path,
                allowed_dirs=(self.server.store.bitstreams_dir,),
                board_profile=board_profile,
                expected_fpga_part=str(board["fpga_part"]),
                expected_sha256=expected_sha,
                max_bytes=self.server.max_bitstream_bytes,
            )
            tmp_path.replace(target_path)
        except BitstreamValidationError as exc:
            tmp_path.unlink(missing_ok=True)
            raise ServerStoreError(400, exc.code, exc.message) from exc
        except Exception:
            tmp_path.unlink(missing_ok=True)
            raise

        try:
            job = self.server.store.create_remote_job(
                job_id=job_id,
                user=user,
                board_id=board_id,
                filename=safe_name,
                bitstream_path=str(target_path),
                size_bytes=meta.size_bytes,
                sha256=meta.sha256,
                fpga_part=str(meta.target_part or board["fpga_part"]),
                host_id=host_id,
                project_id=str(linked_project["project_id"]) if linked_project is not None else None,
            )
        except ServerStoreError:
            target_path.unlink(missing_ok=True)
            raise

        updated_project: Optional[Dict[str, object]] = None
        if linked_project is not None:
            updated_project = self.server.store.update_project_last_bitstream(
                str(linked_project["project_id"]),
                user,
                filename=safe_name,
                sha256=meta.sha256,
                size_bytes=meta.size_bytes,
                job_id=job_id,
            )

        dispatched = self.server.dispatch_job_if_connected(job)
        refreshed = self.server.store.get_remote_job(job_id, viewer=user)
        payload: Dict[str, object] = {"job": refreshed, "dispatched": dispatched}
        if updated_project is not None:
            payload["project"] = updated_project
        self._send_json(202, payload)

    @staticmethod
    def _resolve_profile(board_or_profile_id: str, fpga_part: str = ""):
        prof = SUPPORTED_BOARDS.get((board_or_profile_id or "").strip().lower())
        if prof is not None and prof.enabled:
            return prof
        part_l = (fpga_part or "").strip().lower()
        if part_l:
            return next((p for p in SUPPORTED_BOARDS.values() if p.enabled and p.fpga_part.lower() == part_l), None)
        return None

    def _handle_project_artifact_upload(self, project_id: str) -> None:
        user = self._require_user()
        ok_up, retry_up = self.server.upload_user_limiter.check_and_record(str(user["user_id"]))
        if not ok_up:
            raise ServerStoreError(429, "rate_limited", f"Too many uploads; retry in {retry_up}s")
        proj = self.server.store.get_project(project_id, viewer=user)
        proj_profile = self._resolve_profile(str(proj.get("board_id") or ""), str(proj.get("fpga_part") or ""))
        allowed_exts = tuple(e.lower() for e in (proj_profile.allowed_extensions if proj_profile else (".bit",)))
        raw_filename = (self.headers.get("X-Filename") or "").strip()
        if "\x00" in raw_filename or "\\" in raw_filename or "/" in raw_filename:
            raise ServerStoreError(400, "invalid_filename", "Filename must not contain path separators or null bytes")
        safe_name = Path(raw_filename).name
        if not safe_name or not any(safe_name.lower().endswith(ext) for ext in allowed_exts):
            raise ServerStoreError(
                400,
                "invalid_extension",
                f"Only compiled {'/'.join(allowed_exts)} bitstream files are accepted for '{proj_profile.display_name if proj_profile else proj['board_id']}'",
            )
        expected_sha = (self.headers.get("X-Bitstream-SHA256") or "").strip().lower() or None
        if expected_sha is not None and not SAFE_SHA256_RE.match(expected_sha):
            raise ServerStoreError(400, "invalid_sha256", "X-Bitstream-SHA256 must be a 64-char hex digest")

        raw_len = self.headers.get("Content-Length")
        if raw_len is None:
            raise ServerStoreError(411, "length_required", "Content-Length header required")
        try:
            length = int(raw_len)
        except ValueError:
            raise ServerStoreError(400, "invalid_content_length", "Invalid Content-Length") from None
        if length <= 0:
            raise ServerStoreError(400, "empty_bitstream", "Uploaded bitstream must not be empty")
        if length > self.server.max_bitstream_bytes:
            raise ServerStoreError(
                413,
                "file_too_large",
                f"Bitstream exceeds maximum allowed size ({self.server.max_bitstream_bytes} bytes)",
            )

        artifact_id = str(uuid.uuid4())
        stage_ext = allowed_exts[0]
        rel_name = f"{artifact_id}{stage_ext}"
        target_path = self.server.store.project_artifacts_dir / rel_name
        tmp_path = self.server.store.project_artifacts_dir / f".{artifact_id}.uploading{stage_ext}"
        remaining = length
        try:
            with tmp_path.open("wb") as fh:
                while remaining > 0:
                    chunk = self.rfile.read(min(remaining, 256 * 1024))
                    if not chunk:
                        raise ServerStoreError(400, "truncated_upload", "Connection ended before Content-Length bytes received")
                    fh.write(chunk)
                    remaining -= len(chunk)
            meta = validate_bitstream_for_board(
                tmp_path,
                allowed_dirs=(self.server.store.project_artifacts_dir,),
                board_profile=proj_profile,
                expected_fpga_part=str(proj["fpga_part"]),
                expected_sha256=expected_sha,
                max_bytes=self.server.max_bitstream_bytes,
            )
            tmp_path.replace(target_path)
        except BitstreamValidationError as exc:
            tmp_path.unlink(missing_ok=True)
            raise ServerStoreError(400, exc.code, exc.message) from exc
        except Exception:
            tmp_path.unlink(missing_ok=True)
            raise

        try:
            art = self.server.store.create_project_artifact(
                str(proj["project_id"]),
                user,
                artifact_id=artifact_id,
                filename=safe_name,
                storage_relpath=rel_name,
                size_bytes=meta.size_bytes,
                sha256=meta.sha256,
                target_part=str(meta.target_part or proj["fpga_part"]),
            )
        except Exception:
            target_path.unlink(missing_ok=True)
            raise

        refreshed_proj = self.server.store.get_project(str(proj["project_id"]), viewer=user)
        self._send_json(201, {"artifact": art, "project": refreshed_proj})

    def _handle_job_from_artifact(self) -> None:
        user = self._require_user()
        ok_up, retry_up = self.server.upload_user_limiter.check_and_record(str(user["user_id"]))
        if not ok_up:
            raise ServerStoreError(429, "rate_limited", f"Too many job submissions; retry in {retry_up}s")
        body = self._read_json()
        board_id = str(body.get("board_id") or "").strip()
        project_id = str(body.get("project_id") or "").strip()
        artifact_id = str(body.get("artifact_id") or "").strip()
        if not board_id or not SAFE_JOB_ID_RE.match(board_id):
            raise ServerStoreError(400, "invalid_board_id", "A valid board_id is required")
        if not project_id or not SAFE_JOB_ID_RE.match(project_id):
            raise ServerStoreError(400, "invalid_project_id", "A valid project_id is required")
        if not artifact_id or not SAFE_JOB_ID_RE.match(artifact_id):
            raise ServerStoreError(400, "invalid_artifact_id", "A valid artifact_id is required")

        board = self.server.store.get_board(board_id)
        if bool(self.server.store.get_platform_settings()["maintenance_mode"]) and user.get("role") != "admin":
            raise ServerStoreError(503, "platform_maintenance", "Platform is in maintenance mode. Job submissions are paused.")
        if board.get("availability") == "maintenance":
            raise ServerStoreError(409, "board_maintenance", f"Board '{board_id}' is under maintenance.")
        res = board.get("reservation")
        if res is None:
            raise ServerStoreError(403, "reservation_required", f"Reserve board '{board_id}' before submitting jobs")
        if res["user_id"] != user["user_id"]:
            self.server.store.audit("user", user["user_id"], "job_submit", "denied", resource_type="board", resource_id=board_id)
            raise ServerStoreError(403, "not_reservation_owner", f"Board '{board_id}' is reserved by another user")
        req_cfg = (self.headers.get("X-Required-Configuration") or "").strip().lower() or None
        if req_cfg and str(board.get("configuration_profile") or "").lower() != req_cfg:
            raise ServerStoreError(
                400,
                "configuration_mismatch",
                f"Board '{board_id}' has configuration '{board.get('configuration_profile') or 'none'}', not '{req_cfg}'",
            )
        if not board.get("enabled", True):
            raise ServerStoreError(409, "slot_disabled", f"Slot '{board_id}' is disabled by administrator")
        if not board.get("programming_enabled", True):
            raise ServerStoreError(409, "programming_method_unavailable", str(board.get("status_reason") or "Programming not implemented for this configuration"))
        if not board.get("gateway_healthy") or not board.get("detected") or board.get("availability") not in ("reserved", "busy"):
            err_code = "board_offline" if board.get("availability") == "offline" else "board_unavailable"
            raise ServerStoreError(
                409,
                err_code,
                f"Board '{board_id}' cannot accept programming jobs: {board.get('status_reason') or board.get('availability')}",
            )

        proj = self.server.store.get_project(project_id, viewer=user)
        board_profile_id = str(board.get("profile_id") or board_id).lower()
        if (
            str(proj["board_id"]).lower() != board_profile_id
            or str(proj["fpga_part"]).lower() != str(board["fpga_part"]).lower()
        ):
            raise ServerStoreError(
                400,
                "project_board_mismatch",
                f"Project '{proj['name']}' targets '{proj['board_id']}', not '{board_id}'",
            )
        art, src_path = self.server.store.get_project_artifact_internal(project_id, artifact_id, viewer=user)

        board_profile = self._resolve_profile(
            str(board.get("profile_id") or board_id),
            str(board.get("fpga_part") or ""),
        )
        allowed_exts = tuple(e.lower() for e in (board_profile.allowed_extensions if board_profile else (".bit",)))
        stage_ext = Path(str(src_path)).suffix.lower()
        if stage_ext not in allowed_exts:
            stage_ext = allowed_exts[0]
        job_id = str(uuid.uuid4())
        target_path = self.server.store.bitstreams_dir / f"{job_id}{stage_ext}"
        tmp_path = self.server.store.bitstreams_dir / f".{job_id}.uploading{stage_ext}"
        try:
            shutil.copyfile(src_path, tmp_path)
            meta = validate_bitstream_for_board(
                tmp_path,
                allowed_dirs=(self.server.store.bitstreams_dir,),
                board_profile=board_profile,
                expected_fpga_part=str(board["fpga_part"]),
                expected_sha256=str(art["sha256"]),
                max_bytes=self.server.max_bitstream_bytes,
            )
            tmp_path.replace(target_path)
        except BitstreamValidationError as exc:
            tmp_path.unlink(missing_ok=True)
            raise ServerStoreError(400, exc.code, exc.message) from exc
        except Exception:
            tmp_path.unlink(missing_ok=True)
            raise

        try:
            job = self.server.store.create_remote_job(
                job_id=job_id,
                user=user,
                board_id=board_id,
                filename=str(art["filename"]),
                bitstream_path=str(target_path),
                size_bytes=meta.size_bytes,
                sha256=meta.sha256,
                fpga_part=str(meta.target_part or board["fpga_part"]),
                project_id=str(proj["project_id"]),
                artifact_id=str(art["artifact_id"]),
            )
        except ServerStoreError:
            target_path.unlink(missing_ok=True)
            raise

        updated_project = self.server.store.update_project_last_bitstream(
            str(proj["project_id"]),
            user,
            filename=str(art["filename"]),
            sha256=meta.sha256,
            size_bytes=meta.size_bytes,
            job_id=job_id,
        )
        dispatched = self.server.dispatch_job_if_connected(job)
        refreshed = self.server.store.get_remote_job(job_id, viewer=user)
        self._send_json(202, {"job": refreshed, "dispatched": dispatched, "artifact": art, "project": updated_project})

    def _handle_gateway_ws(self) -> None:
        gw = self._require_gateway()
        gw_id = str(gw["gateway_id"])
        if self.headers.get("Upgrade", "").lower() != "websocket":
            self._send_error(400, "bad_upgrade", "Expected Upgrade: websocket")
            return
        if (self.headers.get("Sec-WebSocket-Version") or "13").strip() != "13":
            self._send_error(400, "bad_ws_version", "Only Sec-WebSocket-Version: 13 is supported")
            return
        client_key = (self.headers.get("Sec-WebSocket-Key") or "").strip()
        if not client_key:
            self._send_error(400, "missing_ws_key", "Missing Sec-WebSocket-Key header")
            return
        try:
            if len(base64.b64decode(client_key.encode("ascii"), validate=True)) != 16:
                raise ValueError("wrong length")
        except (ValueError, UnicodeEncodeError):
            self._send_error(400, "invalid_ws_key", "Sec-WebSocket-Key must be a 16-byte base64 value")
            return

        accept = compute_accept_key(client_key)
        self.send_response(101, "Switching Protocols")
        self.send_header("Upgrade", "websocket")
        self.send_header("Connection", "Upgrade")
        self.send_header("Sec-WebSocket-Accept", accept)
        self.end_headers()
        self.wfile.flush()
        self.close_connection = True

        ws = WebSocketConnection(self.connection, is_client=False)
        outbox: "queue.Queue[Dict[str, object]]" = queue.Queue(maxsize=256)
        # S1: defer register_gateway_socket() until after valid register handshake so
        # unregistered sockets never displace or offline an active registered gateway.
        self.server.store.audit("gateway", gw_id, "ws_connect", "ok")
        ws_registered = False
        ws_boot_id: Optional[str] = None

        try:
            while True:
                # Single-thread SSL socket ownership: flush outbound queued messages before polling recv.
                while True:
                    try:
                        outbound = outbox.get_nowait()
                    except queue.Empty:
                        break
                    ws.send_json(outbound)
                try:
                    msg = ws.recv_json(timeout=0.1)
                except socket.timeout:
                    continue
                if msg is None:
                    break
                mtype = str(msg.get("type") or "")
                if mtype == "register":
                    raw_boot = msg.get("gateway_boot_id")
                    if not isinstance(raw_boot, str) or raw_boot == "":
                        self.server.store.audit("gateway", gw_id, "register_rejected", "denied", details={"reason": "missing_gateway_boot_id"})
                        ws.send_json({"type": "registered", "gateway_id": gw_id, "ok": False, "error": "missing_gateway_boot_id"})
                        continue
                    # S6: validate raw input BEFORE any stripping (reject trailing \n/\r/\t, spaces, null/ctrl chars).
                    if CTRL_CHARS_RE.search(raw_boot) or raw_boot != raw_boot.strip():
                        if raw_boot.strip() == "" and not CTRL_CHARS_RE.search(raw_boot):
                            self.server.store.audit("gateway", gw_id, "register_rejected", "denied", details={"reason": "missing_gateway_boot_id"})
                            ws.send_json({"type": "registered", "gateway_id": gw_id, "ok": False, "error": "missing_gateway_boot_id"})
                        else:
                            self.server.store.audit("gateway", gw_id, "register_rejected", "denied", details={"reason": "invalid_gateway_boot_id"})
                            ws.send_json({"type": "registered", "gateway_id": gw_id, "ok": False, "error": "invalid_gateway_boot_id"})
                        continue
                    gw_boot_id = raw_boot
                    if not SAFE_BOOT_ID_RE.match(gw_boot_id):
                        self.server.store.audit("gateway", gw_id, "register_rejected", "denied", details={"reason": "invalid_gateway_boot_id"})
                        ws.send_json({"type": "registered", "gateway_id": gw_id, "ok": False, "error": "invalid_gateway_boot_id"})
                        continue
                    # M24 P2.3b: validate protocol_version, gateway_started_at, and bounded board_continuity.
                    raw_caps = msg.get("capabilities")
                    cap_feats = raw_caps.get("features") if isinstance(raw_caps, dict) else None
                    claims_cont = isinstance(cap_feats, list) and any(isinstance(x, str) and x == "continuity_mirror" for x in cap_feats)
                    raw_pv = msg.get("protocol_version")
                    if raw_pv is not None or claims_cont:
                        if not isinstance(raw_pv, int) or isinstance(raw_pv, bool) or raw_pv != 2:
                            self.server.store.audit("gateway", gw_id, "register_rejected", "denied", details={"reason": "unsupported_protocol_version"})
                            ws.send_json({"type": "registered", "gateway_id": gw_id, "ok": False, "error": "unsupported_protocol_version"})
                            continue
                    safe_cont: Optional[Dict[str, object]] = None
                    if claims_cont:
                        raw_started = msg.get("gateway_started_at")
                        started_ok = False
                        if isinstance(raw_started, str) and raw_started and raw_started == raw_started.strip() and not CTRL_CHARS_RE.search(raw_started) and len(raw_started) <= 64:
                            try:
                                parsed_started = datetime.fromisoformat(raw_started)
                                started_ok = (parsed_started.tzinfo is not None and parsed_started.utcoffset() is not None)
                            except ValueError:
                                started_ok = False
                        if not started_ok:
                            self.server.store.audit("gateway", gw_id, "register_rejected", "denied", details={"reason": "invalid_gateway_started_at"})
                            ws.send_json({"type": "registered", "gateway_id": gw_id, "ok": False, "error": "invalid_gateway_started_at"})
                            continue
                        raw_cont = msg.get("board_continuity")
                        if not isinstance(raw_cont, dict) or len(raw_cont) > 256:
                            self.server.store.audit("gateway", gw_id, "register_rejected", "denied", details={"reason": "invalid_board_continuity"})
                            ws.send_json({"type": "registered", "gateway_id": gw_id, "ok": False, "error": "invalid_board_continuity"})
                            continue
                        safe_cont = {}
                        cont_bad_reason: Optional[str] = None
                        for c_bid, c_val in raw_cont.items():
                            if not isinstance(c_bid, str) or not c_bid or c_bid != c_bid.strip() or CTRL_CHARS_RE.search(c_bid) or not SAFE_ID_RE.match(c_bid):
                                cont_bad_reason = "invalid_board_continuity_key"
                                break
                            if not isinstance(c_val, dict):
                                cont_bad_reason = "invalid_board_continuity_entry"
                                break
                            safe_cont[c_bid] = c_val
                        if cont_bad_reason is not None:
                            self.server.store.audit("gateway", gw_id, "register_rejected", "denied", details={"reason": cont_bad_reason})
                            ws.send_json({"type": "registered", "gateway_id": gw_id, "ok": False, "error": "invalid_board_continuity"})
                            continue
                    # F4: prevent silent boot_id replacement on the same active connection.
                    if ws_registered and gw_boot_id != ws_boot_id:
                        self.server.store.audit(
                            "gateway",
                            gw_id,
                            "register_boot_id_change_rejected",
                            "denied",
                            details={"active_boot_id": ws_boot_id, "attempted_boot_id": gw_boot_id},
                        )
                        ws.send_json({"type": "registered", "gateway_id": gw_id, "ok": False, "error": "boot_id_change_on_active_connection"})
                        continue
                    if not ws_registered:
                        prev_boot = self.server.store.get_gateway_active_boot_id(gw_id)
                        if prev_boot and prev_boot != gw_boot_id:
                            self.server.store.audit(
                                "gateway",
                                gw_id,
                                "gateway_boot_id_changed",
                                "ok",
                                details={"previous_boot_id": prev_boot, "new_boot_id": gw_boot_id},
                            )
                        self.server.register_gateway_socket(gw_id, ws, outbox)
                        ws_registered = True
                        ws_boot_id = gw_boot_id
                    with self.server._gw_lock:
                        self.server.gateway_boot_ids[gw_id] = gw_boot_id
                    # Required ordering: 2. mark online -> 3. reconcile jobs -> 4. reconcile boards
                    # -> 5. apply operational telemetry -> 6. settle gate -> 7. send registered.
                    self.server.store.mark_gateway_online(
                        gw_id,
                        capabilities=raw_caps if isinstance(raw_caps, dict) else None,
                        gateway_boot_id=gw_boot_id,
                    )
                    raw_boards = [b for b in (msg.get("boards") or []) if isinstance(b, dict)]
                    reconcile = self.server.store.reconcile_gateway_jobs(
                        gw_id,
                        gateway_boot_id=gw_boot_id,
                        active_jobs=msg.get("active_jobs") if isinstance(msg.get("active_jobs"), list) else [],
                        unacked_results=msg.get("unacked_results") if isinstance(msg.get("unacked_results"), list) else [],
                        recovered_jobs=msg.get("recovered_jobs") if isinstance(msg.get("recovered_jobs"), list) else [],
                    )
                    board_rec = self.server.store.reconcile_boards_for_gateway(
                        gw_id,
                        gateway_boot_id=gw_boot_id,
                        reported_boards=raw_boards,
                        board_continuity=safe_cont,
                        job_reconcile=reconcile,
                    )
                    for b in raw_boards:
                        self.server.store.upsert_board_status(gw_id, b)
                    if "unassigned_devices" in msg:
                        self.server.store.set_unassigned_devices(gw_id, msg.get("unassigned_devices"))
                    self.server.settle_reconciliation_if_ready()
                    ws.send_json(
                        {
                            "type": "registered",
                            "ok": True,
                            "protocol_version": 2,
                            "gateway_id": gw_id,
                            "gateway_boot_id": gw_boot_id,
                            "server_reconciling": self.server.is_reconciling(),
                            "board_reconcile_results": board_rec["results"],
                        }
                    )
                    for ack_item in reconcile.get("ack_items", []):
                        ws.send_json(ack_item)
                    # Sync authoritative slot registry (if any) back to gateway on connect.
                    slots_for_gw = self.server.store.export_slots_for_gateway(gw_id)
                    if slots_for_gw:
                        ws.send_json({"type": "slot_registry_sync", "slots": slots_for_gw})
                    if not self.server.is_reconciling():
                        for safe_job in reconcile["safe_queued_to_dispatch"]:
                            self.server.dispatch_job_if_connected(safe_job)
                elif mtype == "job_ack":
                    if not ws_registered:
                        self.server.store.audit("gateway", gw_id, "ws_message_before_register", "denied", details={"type": mtype})
                        continue
                    jid = str(msg.get("job_id") or "")
                    if SAFE_JOB_ID_RE.match(jid):
                        if msg.get("accepted") is False:
                            err_obj = msg.get("error") if isinstance(msg.get("error"), dict) else {}
                            self.server.store.audit(
                                "gateway",
                                gw_id,
                                "job_ack_rejected",
                                "denied",
                                resource_type="job",
                                resource_id=jid,
                                details={"code": str(err_obj.get("code") or "rejected")[:64]},
                            )
                        else:
                            self.server.store.acknowledge_job_from_gateway(
                                gw_id,
                                jid,
                                idempotency_key=str(msg.get("idempotency_key") or ""),
                                board_id=str(msg.get("board_id")) if msg.get("board_id") is not None else None,
                                cleanup_cycle_id=str(msg.get("cleanup_cycle_id")) if msg.get("cleanup_cycle_id") is not None else None,
                                gateway_boot_id=str(msg.get("gateway_boot_id")) if msg.get("gateway_boot_id") is not None else None,
                                duplicate=bool(msg.get("duplicate", False)),
                            )
                elif mtype == "heartbeat":
                    if ws_registered:
                        self.server.store.record_gateway_heartbeat(gw_id)
                        ws.send_json(
                            {
                                "type": "heartbeat_ack",
                                "server_reconciling": self.server.is_reconciling(),
                                "timestamp": datetime.now(timezone.utc).isoformat(),
                            }
                        )
                    else:
                        # F3: do not mark gateway online before a valid register handshake completes.
                        ws.send_json(
                            {
                                "type": "heartbeat_ack",
                                "registered": False,
                                "server_reconciling": self.server.is_reconciling(),
                                "timestamp": datetime.now(timezone.utc).isoformat(),
                            }
                        )
                elif mtype == "board_status":
                    if not ws_registered:
                        self.server.store.audit("gateway", gw_id, "ws_message_before_register", "denied", details={"type": mtype})
                        continue
                    board = msg.get("board")
                    if isinstance(board, dict):
                        self.server.store.upsert_board_status(gw_id, board)
                elif mtype == "unassigned_devices":
                    if not ws_registered:
                        self.server.store.audit("gateway", gw_id, "ws_message_before_register", "denied", details={"type": mtype})
                        continue
                    self.server.store.set_unassigned_devices(gw_id, msg.get("devices"))
                elif mtype == "slot_registry_ack":
                    if not ws_registered:
                        self.server.store.audit("gateway", gw_id, "ws_message_before_register", "denied", details={"type": mtype})
                        continue
                    self.server.store.audit(
                        "gateway",
                        gw_id,
                        "slot_registry_sync",
                        "ok" if msg.get("ok") else "error",
                        details={"slot_count": msg.get("slot_count"), "error": msg.get("error")},
                    )
                elif mtype == "job_update":
                    if not ws_registered:
                        self.server.store.audit("gateway", gw_id, "ws_message_before_register", "denied", details={"type": mtype})
                        continue
                    jid = str(msg.get("job_id") or "")
                    st = str(msg.get("status") or "").strip().lower()
                    note = str(msg.get("note") or "")[:300]
                    if SAFE_JOB_ID_RE.match(jid) and st in ALLOWED_GATEWAY_JOB_STATUSES:
                        self.server.store.update_job_from_gateway(
                            gw_id,
                            jid,
                            status=st,
                            note=note,
                            idempotency_key=str(msg.get("idempotency_key")) if msg.get("idempotency_key") is not None else None,
                            board_id=str(msg.get("board_id")) if msg.get("board_id") is not None else None,
                            cleanup_cycle_id=str(msg.get("cleanup_cycle_id")) if msg.get("cleanup_cycle_id") is not None else None,
                            expected_job_type=str(msg.get("job_type")) if msg.get("job_type") is not None else None,
                        )
                elif mtype == "job_result":
                    if not ws_registered:
                        self.server.store.audit("gateway", gw_id, "ws_message_before_register", "denied", details={"type": mtype})
                        continue
                    jid = str(msg.get("job_id") or "")
                    res = msg.get("result") if isinstance(msg.get("result"), dict) else {}
                    err = res.get("error") if isinstance(res.get("error"), dict) else None
                    prog = res.get("programming") if isinstance(res.get("programming"), dict) else None
                    raw_status = str(res.get("status") or "failed").strip().lower()
                    safe_status = raw_status if raw_status in ALL_TERMINAL_JOB_STATUSES else "failed"
                    raw_hw = str(res.get("hardware_test_status") or "not_run")
                    safe_hw = raw_hw if raw_hw in ("not_run", "requires_user_confirmation", "hardware_test_failed", "passed_user_visual_confirmation") else "not_run"
                    raw_rc = prog.get("return_code") if prog else None
                    safe_rc = raw_rc if (isinstance(raw_rc, int) and not isinstance(raw_rc, bool)) else None
                    if SAFE_JOB_ID_RE.match(jid):
                        got_key = str(msg.get("idempotency_key") or res.get("idempotency_key") or "").strip() or None
                        got_board = str(msg.get("board_id") or res.get("board_id") or "").strip() or None
                        got_cyc = str(msg.get("cleanup_cycle_id") or res.get("cleanup_cycle_id") or "").strip() or None
                        got_jt = str(msg.get("job_type") or res.get("job_type") or "").strip() or None
                        applied = self.server.store.update_job_from_gateway(
                            gw_id,
                            jid,
                            status=safe_status,
                            hardware_test_status=safe_hw,
                            return_code=safe_rc,
                            error_code=str(err.get("code") or "")[:64] if err else None,
                            error_message=str(err.get("message") or "")[:500] if err else None,
                            result=res,
                            idempotency_key=got_key,
                            board_id=got_board,
                            cleanup_cycle_id=got_cyc,
                            expected_job_type=got_jt,
                        )
                        # F10: ACK ONLY when applied OR exact duplicate of an already-accepted terminal result with matching status & metadata.
                        if applied:
                            ack_msg = self.server.store.get_job_ack_metadata(gw_id, jid)
                            if ack_msg is not None:
                                ws.send_json(ack_msg)
                            self.server.dispatch_pending_cleanups()
                        else:
                            is_term, meta_ok, stored_st = self.server.store.job_terminal_status_and_metadata(
                                gw_id,
                                jid,
                                idempotency_key=got_key,
                                board_id=got_board,
                                cleanup_cycle_id=got_cyc,
                                expected_job_type=got_jt,
                            )
                            if is_term and meta_ok and stored_st == safe_status:
                                ack_msg = self.server.store.get_job_ack_metadata(gw_id, jid)
                                if ack_msg is not None:
                                    ws.send_json(ack_msg)
                # Unknown message types are safely ignored (never shell-executed).
        except (WebSocketError, OSError):
            pass
        finally:
            if self.server.unregister_gateway_socket(gw_id, ws):
                self.server.store.set_unassigned_devices(gw_id, [])
            self.server.store.audit("gateway", gw_id, "ws_disconnect", "ok")
            ws.close()

